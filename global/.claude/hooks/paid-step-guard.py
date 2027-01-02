#!/usr/bin/env python3
"""PreToolUse hook: a paid step on a client's account stops at the amount the client OK'd.

Use when: a session may start something an account holder is billed for per use (a Session Manager
session, a server command, a Cost Explorer or metric-data request).

Reads the command before it runs. A paid step is allowed only while the client's own yes, on
record, still covers it; each one allowed is counted into that record first. No record, a record it
cannot read, or a yes in anyone's words but the client's: refused (exit 2). A command with a paid
step that cannot be checked, or not in time, is refused too.

From the second time a kind of paid step runs, on a client's account or our own, it also needs a
written answer to "is there a free way?" (exit 2 until then), in ~/.config/afa/paid-free-way.json:
  {"<account name, or own>": {"ssm:start-session": {"free": false, "why": "what was looked at"}}}
"free": true keeps it refused: use the free way.

Private config, ~/.config/afa/paid-guard.json (no client name or figure belongs in this file):
  {"accounts": [{"name": "...", "markers": ["text in the command, folder, script or AWS_PROFILE"],
                 "record": "~/.config/<x>/paid-yes.json"}],
   "own": ["markers of accounts that are not a client's"],
   "books_itself": ["text found in a script that counts its own use"],
   "prices": {"ssm:start-session": 0.05}}
The record:
  {"from": "client", "words": "<the client's own words, naming the amount>", "date": "...",
   "place": "...", "allowed_usd": 0.0, "used_usd": 0, "uses": []}

ONLY FOUR KINDS OF PAID STEP ARE STOPPED: Session Manager sessions, server commands, Cost Explorer
requests and metric-data requests. Every other billed action (a new server, a query, storage) passes.

It reads command text and the script files a command runs. It cannot see: a person's own terminal,
other engines that run no hooks, CI workflows and server timers, a web console, a call built from
pieces at run time, a script written and run inside one command, a script inside a container that
the command does not mount, a script already on another computer (ssh host ./x.sh), what a program
imports, a module run with -m, a task runner's tasks (make, npm run, uv run), a step in a script
called by one that already names a different paid step, a step deeper in scripts than it could read
in time, or a session that rewrites the record or the answers.

A paid call a script repeats (a loop, several calls) is counted once per kind for each run of the
script. A step is booked before it runs, so one that another check then stops is still on the record:
a person takes its entry out of "uses" and lowers "used_usd".
"""
import datetime
import fcntl
import importlib.util
import json
import os
import re
import signal
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
CONFIG = "~/.config/afa/paid-guard.json"
ANSWERS = "~/.config/afa/paid-free-way.json"
PRICES = {"ssm:start-session": 0.05, "ssm:send-command": 0.002, "ce": 0.01,
          "cloudwatch:get-metric-data": 0.01}
BUDGET = 6  # seconds. Claude Code stops a slow hook at its timeout (10) and then lets the command run.
LOG_BUDGET = 2
GAP = r"[\s\\'\",]+"
FLAGS = r"(?:--[\w-]+(?:=[^\s\\'\",]*|" + GAP + r"(?!-)[^\s\\'\",]+)?" + GAP + r")*"  # --region x, in between
PAID_TEXT = re.compile(
    r"\bssm\b" + GAP + FLAGS + r"(?P<ssm>start-session|send-command)\b"
    r"|\b(?P<ce>ce)\b" + GAP + FLAGS + r"get-[a-z-]+"
    r"|\bcloudwatch\b" + GAP + FLAGS + r"(?P<metric>get-metric-data)\b"
    r"|\b(?P<sdk>start_session|send_command|get_metric_data|get_cost_and_usage(?:_with_resources)?"
    r"|get_cost_forecast|get_usage_forecast|get_dimension_values|get_cost_categories)\s*\("
    r"|\b(?P<js>StartSession|SendCommand|GetMetricData|GetCostAndUsage(?:WithResources)?|GetCostForecast"
    r"|GetUsageForecast|GetDimensionValues|GetCostCategories)Command\b", re.I)
# Commands whose arguments are words to read, search or send, never a program to run.
TALK = frozenset("echo printf grep egrep fgrep rg ugrep cat head tail sed awk less git gh jq ls wc "
                 "diff shellcheck python-black ruff vi nano code man which type test [ [[ cp mv".split())
SHELLS = frozenset("sh bash zsh dash ksh".split())
INTERPRETERS = SHELLS | frozenset("python node source . pwsh powershell tsx".split())
VALUED = {"python": {"-W", "-X"}, "node": {"-r", "--require", "--import", "--loader", "--env-file"}}
REPEATERS = frozenset("watch parallel xargs".split())
REPEATER_VALUED = frozenset("-n --interval -I -P -j -L -d -a -E -s".split())
# docker run and exec options that take the next word as their value; every other option is a switch.
DOCKER_VALUED = frozenset(
    "--add-host --attach --cap-add --cap-drop --cgroup-parent --cgroupns --cidfile --cpu-shares --cpus "
    "--cpuset-cpus --detach-keys --device --dns --entrypoint --env --env-file --env-from-file --expose --gpus "
    "--group-add --health-cmd --hostname --index --ipc --label --link --log-driver --log-opt --memory "
    "--memory-swap --mount --name --net --network --pid --platform --publish --pull --restart --runtime "
    "--security-opt --shm-size --stop-signal --stop-timeout --tmpfs --ulimit --user --userns --uts --volume "
    "--workdir".split())
DOCKER_SHORT = "acehlmpuvw"  # the one-letter ones
LINTERS = frozenset("shellcheck shfmt ruff hadolint".split())  # images that only read what they are given
ALWAYS_FREE = frozenset("close help --help -h".split())  # closing ends the spending: never in its way
ON_OPEN_SESSION = frozenset("ssh send tunnel shut22 status watch".split())  # free if the script counts itself
WHOLE_ASSIGNMENT = re.compile(r"\s*(?:export\s+|local\s+)?[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|[^\s;&|]*)\s*;?\s*$")
LOOP = re.compile(r"(?:^|[;&|\n({]|\bdo\b|\bthen\b)\s*(?:for|while|until|watch)\s|\b(?:xargs|parallel)\b|-exec(?:dir)?\b"
                  # Just inside quotes (bash -c 'while ...') only a loop's own shape counts, not "for the client".
                  r"|['\"]\s*(?:for\s+(?:\w+\s+in\b|\(\()|(?:while|until)\s[\s\S]*?[;\n]\s*do\b|watch\s+(?:-|\S*aws\b))"
                  r"|(?:^|[;&|\n'\"])\s*(?:function\s+[\w-]+|[\w-]+\s*\(\s*\))\s*\{")
FUNCTION_BODY = re.compile(r"(\w\s*\(\s*\))\s*\{")
LOOKUP = re.compile(r"\$\(\s*(?:id|whoami|hostname|date)\b[^()`;&|\n]*\)")  # substitutions that cannot spend
# A shell, interpreter or ssh that takes what it runs from a pipe or a redirect.
_WRAPPED = r"(?:(?:sudo|env|nohup|timeout\s+\S+)\s+)*"
_PIPE = r"(?<!\|)\|(?!\|)\s*" + _WRAPPED
_SH = r"(?:ba|z|da|k)?sh"
_PROGRAM = r"(?:" + _SH + r"|python[\d.]*|node)"
_TAKES_STDIN = _SH + r"(?:\s+-[a-z]+)*?\s+-[a-z]*s\b"  # bash -s, whatever arguments follow
_REST = r"(?:>&\d+(?!\d)|[^\n;&|])*"  # one way only to read 2>&1
_IN = r"(?<!<)<(?!<(?!<))"  # < or <<<, not a heredoc
FED = re.compile("|".join((
    _PIPE + r"(?:\S*/)?" + _PROGRAM + r"(?:\s+-[a-z]+)*(?:\s+-)?(?:\s+--(?:\s+[^\s;&|]+)*)?"
    r"(?:\s+\d*>[^\s;|]*)*[ \t]*(?=$|[\n;&|)])",
    _PIPE + r"(?:\S*/)?" + _TAKES_STDIN,
    _PIPE + r"ssh\s",
    r"(?<![\w./-])" + _PROGRAM + r"(?:\s+-[a-z]+)*(?:\s+-)?\s*" + _IN,
    r"(?<![\w./-])" + _TAKES_STDIN + _REST + _IN,
    r"(?:^|[;&|\n(]|\b(?:do|then|else|if)\b)[ \t]*" + _WRAPPED + r"ssh\s" + _REST + _IN)))
ASSIGN = re.compile(r"(?:^|[;&|\n]|\bexport\s)\s*([A-Za-z_]\w*)=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|]*)")
VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
DEFAULTED = re.compile(r"\$\{([A-Za-z_]\w*):?[-=]([^{}]*)\}")  # ${NAME:-word}
EXTENSIONS = r"\.(?:sh|bash|py|mjs|cjs|js|ts|ps1)"
SCRIPT_EXT = re.compile(EXTENSIONS + "$", re.I)
SCRIPT_REF = re.compile(r"(?<![\w./${}~-])[\w./${}~-]+" + EXTENSIONS + r"\b(?:\"?[ \t]+([\w-]+))?")
MAX_SCRIPT = 400_000
MAX_VALUE = 1000  # a longer value is no path or server name, and x="$x$x" lines would grow without end
MAX_LINE = 4000  # a longer line names no script, and searching one for names can take minutes
DEPTH = 4


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), os.path.join(HERE, name + ".py"))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def text_kinds(text):
    """Every paid step named anywhere in a piece of text."""
    found = []
    for m in PAID_TEXT.finditer(text):
        if m.group("ssm"):
            found.append("ssm:" + m.group("ssm").lower())
        elif m.group("ce"):
            found.append("ce")
        elif m.group("metric"):
            found.append("cloudwatch:get-metric-data")
        else:
            name = (m.group("sdk") or m.group("js")).lower()
            found.append("ssm:start-session" if "session" in name else "ssm:send-command" if "send" in name
                         else "cloudwatch:get-metric-data" if "metric" in name else "ce")
    return found


def code_lines(text):
    return "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(("#", "//")))


def expand(word, names):
    def value(name, default):
        found = names.get(name)
        return found if found and len(found) <= MAX_VALUE else default

    for _ in range(3):
        if len(word) > MAX_LINE:
            break
        word = DEFAULTED.sub(lambda m: value(m.group(1), m.group(2)), word)
        word = VARIABLE.sub(lambda m: value(m.group(1), m.group(0)), word)
    return os.path.expanduser(word)


def interpreter_name(word):
    base = re.sub(r"\.exe$", "", os.path.basename(str(word))).lower() or str(word)
    if re.fullmatch(r"python[\d.]*", base):
        return "python"
    return "node" if base == "nodejs" else base


def closing(text, at):
    """The index past the ) that closes a $( opened just before at; brackets in quotes do not count."""
    level, quote = 1, ""
    while at < len(text) and level:
        char = text[at]
        if char == "\\" and quote != "'":
            at += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        else:
            level += {"(": 1, ")": -1}.get(char, 0)
        at += 1
    return at


def substitutions(text, body=False):
    """The commands bash runs from inside double quotes, or anywhere in an unquoted heredoc body."""
    found, double, at = [], body, 0
    while at < len(text):
        char = text[at]
        if char == "\\":
            at += 2
            continue
        if not body:
            if char == "'" and not double:
                end = text.find("'", at + 1)
                at = len(text) if end < 0 else end + 1
                continue
            if char == "#" and not double and (at == 0 or text[at - 1] in " \t\n;|&("):
                end = text.find("\n", at)
                at = len(text) if end < 0 else end
                continue
            if char == '"':
                double, at = not double, at + 1
                continue
        if double and char == "`":
            end = text.find("`", at + 1)
            if end < 0:
                break
            found.append(text[at + 1:end])
            at = end + 1
        elif double and text.startswith("$(", at):
            end = closing(text, at + 2)
            found.append(text[at + 2:end - 1])
            at = end
        else:
            at += 1
    return found


def ec2_only(words):
    """True when every server named is an EC2 instance (i-...), where Session Manager is free."""
    ids = []
    for at, word in enumerate(words):
        flag, _, value = word.partition("=")
        if flag in ("--target", "--instance-ids"):
            rest = [value] if value else []
            for later in words[at + 1:]:
                if value or later.startswith("-"):
                    break
                rest.append(later)
            ids += rest
    return bool(ids) and all(re.fullmatch(r"i-[0-9a-f]{8,}", i) for i in ids)


def aws_kinds(words):
    if words and words[-1] == "help":
        return []
    for at, word in enumerate(words):
        later = words[at + 1:]  # options may stand between the service and what it is asked to do
        if word == "ssm":
            for step in ("start-session", "send-command"):
                if step in later:
                    return [] if ec2_only(words) else ["ssm:" + step]
        if word == "ce" and any(w.startswith("get-") for w in later):
            return ["ce"]
        if word == "cloudwatch" and "get-metric-data" in later:
            return ["cloudwatch:get-metric-data"]
    return []


def docker_command(args):
    """(image, container or service; what it is told to run) for docker run and exec, else (None, [])."""
    start = next((i for i, a in enumerate(args) if a in ("run", "exec")), None)
    if start is None:
        return None, []
    entrypoint, at = [], start + 1
    while at < len(args) and args[at].startswith("-"):
        flag, equals, value = args[at].partition("=")
        if flag.startswith("--"):
            takes = not equals and flag in DOCKER_VALUED
        else:  # -it, -itu root, -uroot: only a value letter at the end takes the next word
            valued = next((i for i, c in enumerate(flag) if i and c in DOCKER_SHORT), None)
            takes = not equals and valued == len(flag) - 1
        if flag == "--entrypoint":
            entrypoint = [w for w in ([value] if equals else args[at + 1:at + 2]) if w]
        at += 2 if takes else 1
    if at >= len(args):
        return None, []
    return args[at], entrypoint + args[at + 1:]


def docker_mounts(args, cwd):
    """(folder inside, folder here) for each -v or --mount, and the working folder inside."""
    mounts, workdir = [], "/"
    for at, word in enumerate(args):
        flag, equals, value = word.partition("=")
        if not equals:
            value = args[at + 1] if at + 1 < len(args) else ""
        if flag in ("-w", "--workdir"):
            workdir = value
            continue
        if flag in ("-v", "--volume"):
            parts = value.split(":")
        elif flag == "--mount":
            spec = {}
            for pair in str(value).split(","):
                key, _, part = pair.partition("=")
                spec[key] = part
            parts = [spec.get("source") or spec.get("src") or "",
                     spec.get("target") or spec.get("dst") or spec.get("destination") or ""]
        else:
            continue
        if len(parts) >= 2 and parts[0].startswith(("/", ".", "~")) and parts[1]:
            here = os.path.normpath(os.path.join(cwd, os.path.expanduser(parts[0])))
            mounts.append((os.path.normpath(parts[1]), here))
    return mounts, workdir


class Reader:
    def __init__(self, config, cwd):
        self.parser = load("docker-first-guard")
        self.books = config.get("books_itself") or []
        self.cwd = cwd
        self.hits = []  # (kind, counted_by_the_script_itself)
        self.seen = []  # script paths read, for matching the account
        self.bodies = []  # and their text
        self.files = {}  # path -> (text, paid steps named in it)
        self.stack = set()  # scripts being read, so two that run each other stop
        self.walked = set()
        self.mounts, self.workdir = [], "/"
        self.names = dict(os.environ, PWD=cwd)

    def command(self, command, depth=0):
        if depth > DEPTH:
            return
        parser = self.parser
        text, heredocs = parser.strip_heredocs(command.replace("\\\n", " "))
        text = text.replace("$(pwd)", "$PWD")
        text = LOOKUP.sub("X", text)  # -u $(id -u):$(id -g) must not cut the command in two
        for name, value in ASSIGN.findall(text):
            self.names[name] = expand(value.strip("\"'"), self.names)
        for body, quoted, line, _head in heredocs:
            if self.reads_code(line):
                self.hits += [(k, False) for k in text_kinds(code_lines(body))]
            elif not quoted:  # bash still runs $( ) inside an unquoted heredoc
                for inner in substitutions(body, body=True):
                    self.command(inner, depth + 1)
        plain = parser.QUOTED.sub(lambda m: "Q" * len(m.group(0)), text)
        fed = FED.search(plain)
        # $( ) and backticks run too: break them out where they stand, so a cd before them still counts.
        parts = list(text)
        for m in re.finditer(r"\$\(|`", plain):
            parts[m.start():m.end()] = ["\n"] + [" "] * (m.end() - m.start() - 1)
        split = FUNCTION_BODY.sub(r"\1 {\n", "".join(parts))
        cwd = self.cwd
        for segment in parser.split_segments(split):
            for inner in substitutions(segment):
                self.command(inner, depth + 1)
            words = parser.get_tokens(segment)
            self.segment(words, depth)
            moved = [expand(str(w), self.names) for w in words[parser.command_start(words):]]
            self.cwd = parser.update_cwd(moved, self.cwd)
            self.names["PWD"] = self.cwd
        self.cwd = self.names["PWD"] = cwd
        if fed:  # what is piped or fed in may be any text or script this command names
            self.hits += [(k, False) for k in text_kinds(code_lines(text))]
            self.references(expand(text, self.names), self.cwd, depth)

    def reads_code(self, line):
        """True when the command a heredoc feeds runs it: an interpreter or ssh, there or further down the pipe."""
        segments = self.parser.split_segments(line)
        first = next((at for at, s in enumerate(segments) if "<<" in s), len(segments) - 1)
        for segment in segments[max(first, 0):]:
            words = self.parser.get_tokens(segment)
            start = self.parser.command_start(words)
            names = [interpreter_name(w) for w in words[start:]]
            if names and (names[0] in INTERPRETERS or "ssh" in names
                          or any(n in INTERPRETERS and n != "." for n in names)):
                return True
        return False

    def segment(self, words, depth):
        parser = self.parser
        start = parser.command_start(words)
        if start >= len(words) or depth > DEPTH * 2:
            return
        head = str(words[start])
        base = interpreter_name(head)
        args, at = [], start + 1
        while at < len(words):
            past = parser._past_redirections(words, at)  # a redirect and its target are no argument
            if past > at:
                at = past
            else:
                args.append(str(words[at]))
                at += 1
        if base == "find":
            for at, word in enumerate(args):
                if word in ("-exec", "-execdir"):
                    self.segment(args[at + 1:], depth + 1)
            return
        if base in TALK:
            return
        if base == "eval":
            return self.command(" ".join(args), depth + 1)
        if base == "ssh":  # every word may be part of what the far side runs
            self.hits += [(k, False) for k in text_kinds(" ".join(args))]
            return
        if base == "flock":  # not a wrapper the parser knows: skip its options and the lock file
            at = 0
            while at < len(args) and args[at].startswith("-"):
                at += 2 if args[at] in ("-w", "--timeout", "-E") else 1
            rest = args[at + 1:]
            if len(rest) > 1 and rest[0] == "-c":
                return self.command(rest[1], depth + 1)
            return self.segment(rest, depth + 1)
        if base in REPEATERS:
            at = 0
            while at < len(args) and args[at].startswith("-"):
                at += 2 if args[at] in REPEATER_VALUED else 1
            rest = args[at:]
            if len(rest) == 1 and " " in rest[0]:
                return self.command(rest[0], depth + 1)
            return self.segment(rest, depth + 1)
        if base in SHELLS:
            inner = parser.shell_inner_command(args)
            if inner is not None:
                return self.command(inner, depth + 1)
        if base in ("pwsh", "powershell", "cmd"):
            self.hits += [(k, False) for k in text_kinds(" ".join(args))]
            for at, word in enumerate(args[:-1]):
                if word.lower() in ("-file", "-f"):
                    self.script(args[at + 1].replace("\\", "/"), args[at + 2:], depth)
            return
        docker = base in ("docker", "podman", "docker-compose")
        if docker or base in ("aws", "aws.sh") or re.fullmatch(r"\$\{?\w*AWS\w*\}?|AWS", head, re.I):
            kinds = aws_kinds([expand(a, self.names) for a in args])
            self.hits += [(k, False) for k in kinds]
            if docker:
                return self.container(args, kinds, depth)
            if base != "aws.sh":
                return
        if base in INTERPRETERS:
            return self.interpreter(base, args, depth)
        path = expand(head, self.names)
        if "/" in path:
            self.script(path, args, depth)

    def container(self, args, kinds, depth):
        """What docker run or exec starts, read the way a command here is read. Docker's own options
        and the image, container or service name are never taken for part of it."""
        image, command = docker_command(args)
        if kinds or image is None:
            return  # a paid step in docker's own words is counted already
        name = interpreter_name(os.path.basename(image).split("@")[0].split(":")[0])
        if name in LINTERS:
            return
        if command and command[0].startswith("-") and name in INTERPRETERS:
            command = [name] + command  # the image is the interpreter: python:3 -c ...
        outer = self.mounts, self.workdir
        self.mounts, self.workdir = docker_mounts([expand(a, self.names) for a in args], self.cwd)
        if command and interpreter_name(command[0]) not in TALK and not os.path.isfile(self.resolve(command[0])):
            # gosu, tini, xvfb-run and the like stand in front of the shell
            runs = [interpreter_name(w) in INTERPRETERS - {"."} for w in command] + [False]
            at = next((i for i, run in enumerate(runs) if run), 0)
            while runs[at] and runs[at + 1]:
                at += 1  # gosu node bash: node is the user, bash is the program
            command = command[at:]
        self.segment(command, depth + 1)
        self.mounts, self.workdir = outer

    def interpreter(self, base, args, depth):
        at = 0
        while at < len(args) and len(args[at]) > 1 and args[at][0] in "-+":
            flag = args[at]
            if base in SHELLS:
                if not flag.startswith("--"):
                    if "n" in flag:
                        return  # -n only reads the syntax
                    at += flag[-1] in "oO"
            elif base == "node" and flag in ("-c", "--check"):
                return
            elif (flag in ("-e", "-p", "--eval", "--print")
                  or (base == "python" and not flag.startswith("--") and flag.endswith("c"))):
                self.hits += [(k, False) for k in text_kinds(" ".join(args[at + 1:at + 2]))]
                return
            elif flag == "-m" and base == "python":  # a module's arguments are data, except the AWS tool's
                if args[at + 1:at + 2] == ["awscli"]:
                    self.hits += [(k, False) for k in aws_kinds(args[at + 2:])]
                return
            elif flag in VALUED.get(base, ()):
                at += 1
            at += 1
        rest = args[at:]
        if not rest:
            return  # command() reads what is piped or fed in
        index = 0
        if not os.path.isfile(self.resolve(rest[0])):
            index = next((i for i, a in enumerate(rest) if SCRIPT_EXT.search(a)), 0)
        if os.path.basename(rest[index]) == "aws.sh":
            self.hits += [(k, False) for k in aws_kinds([expand(a, self.names) for a in rest[index + 1:]])]
        self.script(rest[index], rest[index + 1:], depth)

    def resolve(self, path):
        path = expand(path, self.names)
        here = os.path.normpath(os.path.join(self.cwd, path))
        # In a container: a cd inside it has moved self.cwd; without one its working folder counts.
        for inside in (here, os.path.normpath(os.path.join(self.workdir, path))):
            for there, source in self.mounts:
                if inside == there or inside.startswith(there.rstrip("/") + "/"):
                    return os.path.normpath(source + "/" + inside[len(there):])
        return here

    def read(self, full):
        if full not in self.files:
            try:
                if not os.path.isfile(full) or os.path.getsize(full) > MAX_SCRIPT:
                    return None
                with open(full, encoding="utf-8") as handle:
                    body = code_lines(handle.read())
            except (OSError, UnicodeDecodeError):
                return None
            self.files[full] = body, text_kinds(body)
            self.seen.append(full)
            self.bodies.append(body)
        return self.files[full]

    def script(self, path, args, depth):
        """Read a script that a command runs; one that names a paid step is a paid step."""
        if "--" in args:  # a wrapper that runs what follows: docker-heavy.sh --light -- docker run ...
            self.segment(args[args.index("--") + 1:], depth + 1)
        full = self.resolve(path)
        if os.path.basename(full) == "aws.sh" or (args and args[0] in ALWAYS_FREE):
            return
        if full in self.stack or depth > DEPTH:
            return
        found = self.read(full)
        if found is None:
            return
        body, kinds = found
        own_count = any(mark in body for mark in self.books)
        if own_count and args and args[0] in ON_OPEN_SESSION:
            return  # a script that counts its own use buys nothing on these
        if kinds:
            if own_count:  # it counts for itself: only ask whether the yes covers its dearest step
                self.hits.append((max(kinds, key=lambda k: PRICES.get(k, 0)), True))
            else:
                self.hits += [(k, False) for k in sorted(set(kinds))]
            return
        if not self.stack:
            self.walked = set()  # each run from the command line counts afresh
        names = dict(self.names)
        for name, value in ASSIGN.findall(body):
            self.names[name] = expand(value.strip("\"'"), self.names)
        self.stack.add(full)
        self.references(body, os.path.dirname(full), depth)
        self.stack.discard(full)
        self.names = names

    def references(self, body, folder, depth):
        """Follow the scripts named in a piece of text."""
        if not self.stack:
            self.walked = set()
        for line in body.split("\n"):
            if len(line) > MAX_LINE or WHOLE_ASSIGNMENT.match(line):
                continue
            resolved = expand(line, self.names)
            if len(resolved) > MAX_LINE:
                continue
            for m in SCRIPT_REF.finditer(resolved):
                ref = m.group(0).split()[0].strip("\"'")
                sub = [m.group(1)] if m.group(1) else []
                for root in (self.cwd, folder):
                    candidate = os.path.normpath(os.path.join(root, ref))
                    if os.path.isfile(candidate):
                        if (candidate, tuple(sub)) not in self.walked:
                            self.walked.add((candidate, tuple(sub)))
                            self.script(candidate, sub, depth + 1)
                        break


def amounts(words):
    """The sums of money named in the client's words, in dollars."""
    found = [float(a) for a in re.findall(r"\$\s?(\d+(?:\.\d+)?)", words)]
    found += [float(a) / 100 for a in re.findall(r"(\d+(?:\.\d+)?)\s*(?:cents?\b|¢)", words, re.I)]
    found += [float(a) for a in re.findall(r"(\d+(?:\.\d+)?)\s*(?:dollars?|usd)\b", words, re.I)]
    return found


def milli(value):
    return int(round(value * 1000))


def money(thousandths):
    return f"${thousandths / 1000:.3f}"


class Refused(Exception):
    pass


class Question(Refused):
    pass


def repeats(account, kinds, spent_before, book):
    """From a kind's second time on, refuse until "is there a free way?" is answered in writing."""
    path = os.path.expanduser(ANSWERS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            answers = {}
            if os.path.exists(path):
                with open(path, encoding="utf-8") as handle:
                    answers = json.load(handle)
            mine = answers.setdefault(account, {})
            untracked = not mine and spent_before  # money already spent before anything was counted here
            for kind in sorted(set(kinds)):
                entry = mine.setdefault(kind, {})
                times = entry.get("times", 1 if untracked else 0) + kinds.count(kind)
                if times > 1:
                    free, why = entry.get("free"), entry.get("why")
                    if not (isinstance(free, bool) and isinstance(why, str) and why.strip()):
                        raise Question(
                            f"{kind} costs money and this is not the first time: is there a free way? Look, "
                            f'then answer in writing in {ANSWERS}: {{"{account}": {{"{kind}": {{"free": false, '
                            f'"why": "what you looked at"}}}}}}. If there is one, write true and use it')
                    if free:
                        raise Refused(f"there is a free way for {kind}, on record: {why.strip()}. Use it")
                entry["times"] = times
        except (OSError, ValueError, AttributeError, TypeError):
            raise Refused(f"the free-way answers in {ANSWERS} cannot be read")
        if book:
            with open(path + ".new", "w", encoding="utf-8") as handle:
                os.chmod(path + ".new", 0o600)
                json.dump(answers, handle, indent=1)
            os.replace(path + ".new", path)


def spend(record_path, cost, what, book):
    """Refuse unless the client's yes covers cost (thousandths); when book, count it first.

    Returns what was used before this step."""
    path = os.path.expanduser(record_path)
    if not os.path.isfile(path):
        raise Refused("no client yes is on record")
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
            allowed, used = record["allowed_usd"], record["used_usd"]
            texts = [record["words"], record["date"], record["place"]]
            if not all(isinstance(t, str) and t.strip() for t in texts):
                raise ValueError
            if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n < 1e6
                       for n in (allowed, used)):
                raise ValueError
            if not isinstance(record.get("uses", []), list):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise Refused("the record of the client's yes cannot be read: it needs from, words, date, "
                          "place, allowed_usd and used_usd")
        if record.get("from") != "client":
            raise Refused("the yes on record is not the client's own")
        if "closed" in record:
            raise Refused("the record is marked closed")
        named = amounts(record["words"])
        if not named or milli(allowed) > milli(max(named)):
            raise Refused("the amount allowed is not in the client's quoted words")
        if milli(used) + cost > milli(allowed):
            raise Refused(f"the client's yes of {record['date']} allows {money(milli(allowed))}, "
                          f"{money(milli(used))} is used, and this costs {money(cost)}")
        if book:
            record["used_usd"] = (milli(used) + cost) / 1000
            record.setdefault("uses", []).append({
                "at": datetime.datetime.now().astimezone().strftime("%Y-%m-%d %I:%M %p %Z"),
                "what": what, "usd": cost / 1000, "by": "paid-step-guard"})
            with open(path + ".new", "w", encoding="utf-8") as handle:
                os.chmod(path + ".new", 0o600)
                json.dump(record, handle, indent=1)
            os.replace(path + ".new", path)
        return used


def judge(config, reader, command, cwd):
    """None to allow the paid steps the reader found, after counting them; else the reason not to."""
    PRICES.update(config.get("prices") or {})
    haystack = " ".join([command, cwd, os.environ.get("AWS_PROFILE", ""), *reader.seen, *reader.bodies])
    clients = [a for a in config.get("accounts", []) if any(m in haystack for m in a["markers"])]
    kinds = [kind for kind, _ in reader.hits]
    try:
        if not clients:
            if not any(m in haystack for m in config.get("own") or []):
                return ("this paid step matches no account on the private list, so no client yes is on "
                        "record for it")
            if LOOP.search(command):
                kinds += kinds  # a loop is a repeat
            repeats("own", kinds, False, False)
            repeats("own", kinds, False, True)
            return None
        if LOOP.search(command):
            return ("a paid step in a loop, xargs or a shell function cannot be counted: run each one as its "
                    "own command")
        cost = sum(milli(PRICES[kind]) for kind in kinds)
        booked = sum(milli(PRICES[kind]) for kind, own_count in reader.hits if not own_count)
        what = ", ".join(sorted(kinds))
        before = {}
        for account in clients:  # check every one before counting any
            before[account["name"]] = spend(account["record"], cost, what, False) > 0
            repeats(account["name"], kinds, before[account["name"]], False)
        for account in clients:
            repeats(account["name"], kinds, before[account["name"]], True)
            if booked:
                spend(account["record"], booked, what, True)
    except Refused as refusal:
        return refusal if isinstance(refusal, Question) else str(refusal)
    return None


def check(command, cwd, tool="Bash", found=None):
    """None to allow, or the reason this command may not run."""
    try:
        with open(os.path.expanduser(CONFIG), encoding="utf-8") as handle:
            config = json.load(handle)
        broken = not isinstance(config, dict)
    except (OSError, ValueError):
        config, broken = {}, True
    if broken:
        config = {}
    reader = Reader(config, cwd)
    if found is not None:
        found.append(reader)
    try:
        if tool == "Bash":
            reader.command(command)
        else:  # PowerShell: follow the scripts it runs, and count any step it names outright
            reader.command(command.replace("\\", "/"))
            if not reader.hits:
                reader.hits = [(k, False) for k in text_kinds(command)]
        if not reader.hits:
            return None
        if broken:
            return "the private list of client accounts is missing or unreadable, so no client yes can be found"
        return judge(config, reader, command, cwd)
    except Exception as error:
        if not (reader.hits or text_kinds(command)):
            print(f"paid-step-guard: allowed after an error ({type(error).__name__})", file=sys.stderr)
            return None
        return f"this command has a paid step and could not be checked ({type(error).__name__})"


def main():
    try:
        payload = json.loads(sys.stdin.read())
        tool = payload.get("tool_name")
        command = payload["tool_input"]["command"]
    except Exception:
        return 0
    if tool not in ("Bash", "PowerShell") or not isinstance(command, str):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    readers = []

    def out_of_time(*_):
        if any(r.hits for r in readers) or text_kinds(command):
            os.write(2, b"paid-step-guard: refused, this command has a paid step and could not be checked in "
                        b"time. Nothing ran.\n")
            os._exit(2)
        os._exit(0)

    signal.signal(signal.SIGALRM, out_of_time)
    signal.setitimer(signal.ITIMER_REAL, BUDGET)
    try:
        reason = check(command, cwd, tool, readers)
    except Exception as error:
        if not text_kinds(command):
            print(f"paid-step-guard: allowed after an error ({type(error).__name__})", file=sys.stderr)
            return 0
        reason = f"the command names a paid step and could not be checked ({type(error).__name__})"
    signal.setitimer(signal.ITIMER_REAL, 0)
    if not reason:
        return 0
    tail = ("Then run it again." if isinstance(reason, Question) else
            "Only the client's own quoted words raise the amount. Do not try another route: report BLOCKED "
            "with these words.")
    print(f"paid-step-guard: refused, {reason}. Nothing ran. {tail}", file=sys.stderr, flush=True)
    # The refusal is delivered first: writing the log can take long, and must never turn it into a pass.
    signal.signal(signal.SIGALRM, lambda *_: os._exit(2))
    signal.setitimer(signal.ITIMER_REAL, LOG_BUDGET)
    try:
        load("guard_log").record_hook("paid-step-guard", "paid-step", payload)
    except Exception:
        pass
    signal.setitimer(signal.ITIMER_REAL, 0)
    return 2


if __name__ == "__main__":
    sys.exit(main())

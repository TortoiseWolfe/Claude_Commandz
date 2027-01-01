#!/usr/bin/env python3
"""PreToolUse hook: a paid step on a client's account stops at the amount the client OK'd.

Use when: a session may start something an account holder is billed for per use (a Session Manager
session, a server command, a Cost Explorer or metric-data request).

Reads the command before it runs. A paid step is allowed only while the client's own yes, on
record, still covers it; each one allowed is counted into that record first. No record, a record it
cannot read, or a yes in anyone's words but the client's: refused (exit 2).

From the second time a kind of paid step runs, on a client's account or our own, it also needs a
written answer to "is there a free way?" (exit 2 until then), in ~/.config/afa/paid-free-way.json:
  {"<account name, or own>": {"ssm:start-session": {"free": false, "why": "what was looked at"}}}
"free": true keeps it refused: use the free way.

Private config, ~/.config/afa/paid-guard.json (no client name or figure belongs in this file):
  {"accounts": [{"name": "...", "markers": ["text in the command, folder or AWS_PROFILE"],
                 "record": "~/.config/<x>/paid-yes.json"}],
   "own": ["markers of accounts that are not a client's"],
   "books_itself": ["text found in a script that counts its own use"],
   "prices": {"ssm:start-session": 0.05}}
The record:
  {"from": "client", "words": "<the client's own words, naming the amount>", "date": "...",
   "place": "...", "allowed_usd": 0.0, "used_usd": 0, "uses": []}

It reads command text and the script files a command runs. It cannot see: a person's own terminal,
other engines that run no hooks, CI workflows and server timers, a web console, a call built from
pieces at run time, or a script written and run inside one command.
"""
import datetime
import fcntl
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
CONFIG = "~/.config/afa/paid-guard.json"
ANSWERS = "~/.config/afa/paid-free-way.json"
PRICES = {"ssm:start-session": 0.05, "ssm:send-command": 0.002, "ce": 0.01,
          "cloudwatch:get-metric-data": 0.01}
SDK = {"start_session": "ssm:start-session", "startsession": "ssm:start-session",
       "send_command": "ssm:send-command", "sendcommand": "ssm:send-command",
       "get_cost_and_usage": "ce", "getcostandusage": "ce",
       "get_metric_data": "cloudwatch:get-metric-data", "getmetricdata": "cloudwatch:get-metric-data"}
PAID_TEXT = re.compile(
    r"\bssm\b[\s\\'\",]+(?P<ssm>start-session|send-command)\b"
    r"|\b(?P<ce>ce)\b[\s\\'\",]+get-[a-z-]+"
    r"|\bcloudwatch\b[\s\\'\",]+(?P<metric>get-metric-data)\b"
    r"|\b(?P<sdk>start_session|send_command|get_cost_and_usage|get_metric_data)\s*\("
    r"|\b(?P<js>StartSession|SendCommand|GetCostAndUsage|GetMetricData)Command\b", re.I)
# Commands whose arguments are words to read, search or send, never a program to run.
TALK = frozenset("echo printf grep egrep fgrep rg ugrep cat head tail sed awk less git gh jq ls wc find "
                 "diff shellcheck python-black ruff vi nano code man which type test [ [[ cp mv".split())
SHELLS = frozenset("sh bash zsh dash ksh".split())
INTERPRETERS = SHELLS | frozenset("python python3 node source . pwsh powershell tsx".split())
FREE_SUBCOMMANDS = frozenset("close status help --help -h watch".split())
ON_OPEN_SESSION = frozenset("ssh send tunnel shut22".split())
WHOLE_ASSIGNMENT = re.compile(r"\s*(?:export\s+|local\s+)?[A-Za-z_]\w*=(?:\"[^\"]*\"|'[^']*'|[^\s;&|]*)\s*;?\s*$")
LOOP = re.compile(r"(?:^|[;&|\n({]|\bdo\b|\bthen\b)\s*(?:for|while|until)\s|\b(?:xargs|parallel)\b")
ASSIGN = re.compile(r"(?:^|[;&|\n]|\bexport\s)\s*([A-Za-z_]\w*)=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|]*)")
VARIABLE = re.compile(r"\$\{?([A-Za-z_]\w*)\}?")
DEFAULTED = re.compile(r"\$\{([A-Za-z_]\w*):?[-=]([^{}]*)\}")  # ${NAME:-word}
SCRIPT_REF = re.compile(r"[\w./${}~-]+\.(?:sh|py|mjs|ps1)\b(?:\"?[ \t]+([\w-]+))?")
MAX_SCRIPT = 400_000
MAX_VALUE = 1000  # a longer value is no path or server name, and x="$x$x" lines would grow without end
MAX_LINE = 4000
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
            found.append(SDK[(m.group("sdk") or m.group("js")).lower()])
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
    for at, word in enumerate(words):
        rest = [w for w in words[at + 1:] if not w.startswith("-")]
        if not rest:
            continue
        if word == "ssm" and rest[0] in ("start-session", "send-command"):
            return [] if ec2_only(words) else ["ssm:" + rest[0]]
        if word == "ce" and rest[0].startswith("get-"):
            return ["ce"]
        if word == "cloudwatch" and rest[0] == "get-metric-data":
            return ["cloudwatch:get-metric-data"]
    return []


class Reader:
    def __init__(self, config, cwd):
        self.parser = load("docker-first-guard")
        self.books = config.get("books_itself") or []
        self.cwd = cwd
        self.hits = []  # (kind, counted_by_the_script_itself)
        self.seen = []  # script paths read, for matching the account
        self.done = []  # (script, first argument) already read
        self.names = dict(os.environ)

    def command(self, command, depth=0):
        if depth > DEPTH:
            return
        parser = self.parser
        text, heredocs = parser.strip_heredocs(command.replace("\\\n", " "))
        for name, value in ASSIGN.findall(text):
            self.names[name] = expand(value.strip("\"'"), self.names)
        for body, _quoted, line, _head in heredocs:
            words = parser.get_tokens(parser.split_segments(line)[-1]) if line.strip() else []
            if any(os.path.basename(w) in INTERPRETERS or os.path.basename(w) == "ssh" for w in words):
                self.hits += [(k, False) for k in text_kinds(code_lines(body))]
        # $( ) and backticks run too: break them out where they stand, so a cd before them still counts.
        plain = parser.QUOTED.sub(lambda m: "Q" * len(m.group(0)), text)
        parts = list(text)
        for m in re.finditer(r"\$\(|`", plain):
            parts[m.start():m.end()] = ["\n"] + [" "] * (m.end() - m.start() - 1)
        text = "".join(parts)
        cwd = self.cwd
        for segment in parser.split_segments(text):
            words = parser.get_tokens(segment)
            self.segment(words, depth)
            moved = [expand(str(w), self.names) for w in words[parser.command_start(words):]]
            self.cwd = parser.update_cwd(moved, self.cwd)
        self.cwd = cwd

    def segment(self, words, depth):
        parser = self.parser
        for word in words:  # a substitution inside a quoted word
            for inner in re.findall(r"\$\(([^()]*)\)", str(word)):
                self.command(inner, depth + 1)
        start = parser.command_start(words)
        if start >= len(words):
            return
        head, args = words[start], [str(w) for w in words[start + 1:]]
        base = re.sub(r"\.exe$", "", os.path.basename(head)).lower()
        if base in TALK:
            return
        if base == "eval":
            return self.command(" ".join(args), depth + 1)
        if base == "ssh":  # the last word is the command the far side runs
            self.hits += [(k, False) for k in text_kinds(args[-1])] if args else []
            return
        if base == "flock":  # not a wrapper the parser knows: skip its options and the lock file
            at = 0
            while at < len(args) and args[at].startswith("-"):
                at += 2 if args[at] in ("-w", "--timeout", "-E") else 1
            rest = words[start + 2 + at:]
            if len(rest) > 1 and rest[0] == "-c":
                return self.command(str(rest[1]), depth + 1)
            return self.segment(rest, depth)
        if base in SHELLS:
            inner = parser.shell_inner_command(args)
            if inner is not None:
                return self.command(inner, depth + 1)
        if base in ("pwsh", "powershell", "cmd"):
            self.hits += [(k, False) for k in text_kinds(" ".join(args))]
            return
        if base in ("aws", "aws.sh", "docker", "podman") or re.fullmatch(r"\$\{?\w*AWS\w*\}?|AWS", head, re.I):
            self.hits += [(k, False) for k in aws_kinds([expand(a, self.names) for a in args])]
            inner = parser.shell_inner_command(args)
            if base in ("docker", "podman") and inner is not None:
                self.command(inner, depth + 1)
            if base != "aws.sh":
                return
        if base in INTERPRETERS:
            if "-n" in args and base in SHELLS:
                return
            if base.startswith(("python", "node")):
                for flag, value in zip(args, args[1:]):
                    if flag in ("-c", "-e", "-p"):
                        self.hits += [(k, False) for k in text_kinds(value)]
                        return
            rest = [a for a in args if not a.startswith("-")]
            if rest:
                self.script(rest[0], rest[1:], depth)
            return
        path = expand(head, self.names)
        if "/" in path:
            self.script(path, args, depth)

    def script(self, path, args, depth):
        """Read a script that a command runs; one that names a paid step is a paid step."""
        path = expand(path, self.names)
        full = os.path.normpath(os.path.join(self.cwd, path))
        if os.path.basename(full) == "aws.sh":
            return
        if args and args[0] in FREE_SUBCOMMANDS:
            return
        try:
            if not os.path.isfile(full) or os.path.getsize(full) > MAX_SCRIPT or (full, args[:1]) in self.done:
                return
            with open(full, encoding="utf-8") as handle:
                body = code_lines(handle.read())
        except (OSError, UnicodeDecodeError):
            return
        self.done.append((full, args[:1]))
        self.seen.append(full)
        own_count = any(mark in body for mark in self.books)
        if own_count and args and args[0] in ON_OPEN_SESSION:
            return  # a script that counts its own use buys nothing on these
        kinds = sorted(set(text_kinds(body)))
        if kinds:  # one step per run: how often a script repeats it cannot be read from its text
            dearest = max(kinds, key=lambda k: PRICES.get(k, 0))
            self.hits.append((dearest, own_count))
            return
        if depth >= DEPTH:
            return
        names = dict(self.names)
        for name, value in ASSIGN.findall(body):
            self.names[name] = expand(value.strip("\"'"), self.names)
        for line in body.split("\n"):
            if WHOLE_ASSIGNMENT.match(line):
                continue
            resolved = expand(line, self.names)
            for m in SCRIPT_REF.finditer(resolved):
                ref = m.group(0).split()[0].strip("\"'")
                sub = [m.group(1)] if m.group(1) else []
                for root in (self.cwd, os.path.dirname(full)):
                    candidate = os.path.normpath(os.path.join(root, ref))
                    if os.path.isfile(candidate):
                        self.script(candidate, sub, depth + 1)
                        break
        self.names = names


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
        except (OSError, ValueError, KeyError, TypeError):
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


def check(command, cwd, tool="Bash"):
    """None to allow, or the reason this command may not run."""
    try:
        with open(os.path.expanduser(CONFIG), encoding="utf-8") as handle:
            config = json.load(handle)
        broken = not isinstance(config, dict)
    except (OSError, ValueError):
        config, broken = {}, True
    if broken:
        config = {}
    PRICES.update(config.get("prices") or {})
    reader = Reader(config, cwd)
    if tool == "Bash":
        reader.command(command)
    else:
        reader.hits = [(k, False) for k in text_kinds(command)]
    if not reader.hits:
        return None
    if broken:
        return "the private list of client accounts is missing or unreadable, so no client yes can be found"
    haystack = " ".join([command, cwd, os.environ.get("AWS_PROFILE", ""), *reader.seen])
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
            return "a paid step inside a loop or xargs cannot be counted: run each one as its own command"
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
    try:
        reason = check(command, cwd, tool)
    except Exception as error:
        if not text_kinds(command):
            print(f"paid-step-guard: allowed after an error ({type(error).__name__})", file=sys.stderr)
            return 0
        reason = f"the command names a paid step and could not be checked ({type(error).__name__})"
    if not reason:
        return 0
    try:
        load("guard_log").record_hook("paid-step-guard", "paid-step", payload)
    except Exception:
        pass
    tail = ("Then run it again." if isinstance(reason, Question) else
            "Only the client's own quoted words raise the amount. Do not try another route: report BLOCKED "
            "with these words.")
    print(f"paid-step-guard: refused, {reason}. Nothing ran. {tail}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

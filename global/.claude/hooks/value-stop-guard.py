#!/usr/bin/env python3
"""Claude Code PreToolUse hook: a password, key or token is neither fetched by name nor sent out.

Use when: always on, for every tool (Jonathan, 23 Dec 2026: "a password, key or token never reaches a lane's screen, log, report, card
or message. The names of settings are fine, values are not").

stdin: {"tool_name": ..., "tool_input": {...}, "cwd": ...}
block: reason on stderr, exit 2.  allow: exit 0.  The reason names the setting or the line, never the value.

Rule C, before it runs: a command whose whole output is the value of ONE setting with a secret-looking name (occ config:system:get
  dbpassword, wp option get x_secret, printenv DB_PASSWORD, echo $API_KEY, kubectl get secret -o yaml, SELECT ... WHERE name='x_token').
  Such a value comes out bare, with no name beside it, so nothing could mask it afterwards. Also inside sh -c, ssh and docker exec.
  Also a file on this machine that holds a value, cut up so that a piece comes out without its name (cut -d= -f2 .env, tail -c 40, base64).
  Not refused: the same command inside X=$(...) or as an argument of a program, when X is not printed; a pipe into a program that
  shows nothing of it (wc, sha256sum, docker login --password-stdin).
Rule D: text on its way out that secret_scrubber.py would mask: Write, Edit, NotebookEdit, SendMessage, Agent, connector (mcp__)
  writes, and in Bash the bodies of gh, git commit, curl, the lane, board, card and chat scripts, every heredoc, and the files they name
  (--body-file, -F, -d @file). Lines that already stand in the file (or in old_string) are not judged again.
Rule F: the file that switches the Bash filter off (shell-scrub-off) is made by a person in a terminal, never by a call checked here.
  Looking at it and removing it pass.
  A missing output-scrubber.py (the hook that masks what a tool printed) refuses every call: its output would come back as it is.
Fails closed: a crash, a missing library or 8 seconds without an answer refuses the call and says why.
"""
import glob
import itertools
import json
import os
import pathlib
import re
import signal
import subprocess
import time
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (os.path.join(os.path.expanduser("~"), ".claude", "scripts"), os.path.join(HERE, "..", "scripts")):
    sys.path.insert(0, _p)                # the scripts folder beside this file comes first

SECONDS = 8
MOST = 4_000_000                          # characters of one text; more is refused, not skipped

# ---------------------------------------------------------------- rule C

SHELLS = {"sh", "bash", "zsh", "dash", "ash", "ksh"}
CARRIES = SHELLS | {"ssh", "docker", "podman", "docker-compose", "kubectl", "su", "sudo", "eval", "xargs", "timeout", "env", "nsenter", "chroot", "wsl", "wsl.exe"}
# what reads a value and prints nothing of it. Every other program after a | is taken to show what it reads.
SILENT = {"wc", "sha1sum", "sha224sum", "sha256sum", "sha384sum", "sha512sum", "md5sum", "b2sum", "cksum", "sum", "true", ":", "test", "[", "cmp", "mysql", "mariadb", "psql", "redis-cli",
          "passwd", "chpasswd", "ssh-add", "clip.exe", "wl-copy", "xclip", "xsel", "pbcopy"}
SILENT_WITH = re.compile(r"^(?:docker|podman)\b.*\slogin\b.*--password-stdin|^gh\s+secret\s+set\b|^gh\s+auth\s+login\b|^(?:npx\s+)?(?:wrangler|vercel|supabase|flyctl|fly)\b.*\bsecrets?\b.*\b(?:put|set|import)\b"
                         r"|^(?:pass|vault|op|secret-tool)\s+(?:insert|store|write|item\s+create)\b", re.S)
SHOWS = {"cat", "head", "tail", "tr", "rev", "base64", "base32", "xxd", "od", "hexdump", "sed", "awk", "gawk", "cut", "tee", "sort", "uniq", "nl", "fold", "less", "more",
         "grep", "egrep", "rg", "jq", "column", "strings", "paste", "xargs", "python3", "python", "node", "perl", "ruby", "php"}
SECRET_FILE = re.compile(r"^/(?:var/)?run/secrets/[^/]+$|^/etc/secrets/")
PRINTS = r"(?<![A-Za-z0-9_])(?:[fps]?print\w*|echo|log|write|puts|say|dump\w*|stdout\.write|var_dump|var_export|print_r|inspect|p)"
ENV_READ = r"(?:os\.environ(?:\.get)?|os\.getenv|getenv|process\.env|\$_ENV|\$_SERVER|\bENV|Deno\.env\.get)"
ONE_LINER = re.compile(PRINTS + r"\b[\s(]*(?P<between>[^;\n]{0,80}?)" + ENV_READ + r"\s*[\[(.{]?\s*\\?[\"']?(?P<name>[A-Za-z_]\w*)(?P<after>[^;\n]{0,60})")
ONLY_ASKS = re.compile(r"\b(?:len|bool|count|strlen|isset|empty|hash\w*|sha\d+|md5|type|any|all|defined)\s*\(\s*$|!!\s*$|!\s*$")
ONLY_ASKED = re.compile(r"^\W*\s*(?:is\s+(?:not\s+)?None|[!=]==?|\?(?![?:.])|\.length\b|\.size\b|\bin\b|if\b)")
NO_DATABASE = {"sed", "grep", "egrep", "rg", "awk", "git", "gh", "echo", "printf", "find", "cp", "mv", "rm", "ls", "test", "["}
SQL_STRING = re.compile(r"(?is)\bselect\b(?P<cols>.*?)\bfrom\b(?P<rest>.*)")
SQL_NAMED = re.compile(r"(?:=|\blike|\bin\s*\()\s*\\?[\"'](?P<name>[\w.%:-]{2,80})\\?[\"']", re.I)


# a setting about passwords that holds a yes, a number or a date: password_protected_status, enforce_links_password
ABOUT_ONE = re.compile(r"(?:enabled|disabled|required|status|expir\w*|ttl|timeout|policy|length|_update|_count)$|[\w-]\.(?:py|sh|js|jsx|ts|tsx|md|html)$|(?:^|[_.-])enforced?(?=[_.-])", re.I)
DEPENDS = re.compile(r"dependencies\b", re.I)       # .dependencies.jsonwebtoken is a package


def _secret(name):
    import secret_scrubber as ss
    name = name.strip("\"'\\{}[]()%,;")
    parts = [p for p in re.split(r"[./:\[\]\"']+", name) if p]
    if parts and (ABOUT_ONE.search(parts[-1]) or ABOUT_ONE.search(name)):
        return False
    return bool(name) and (ss.secret_name(name)[0] or bool(parts) and ss.secret_name(parts[-1])[0])


def _plain(words):
    return [w for w in words if not w.startswith("-")]


# print(json.load(f)["api_key"])   console.log(cfg.apiKey)
PICKED = re.compile(PRINTS + r"\b\s*\((?P<between>[^;\n]{0,200}?)(?:\[\s*[\"'](?P<a>[\w.-]+)[\"']\s*\]|\.get\(\s*[\"'](?P<b>[\w.-]+)[\"']\s*\)|\.(?P<c>[A-Za-z_]\w*))\s*\)+\s*(?:$|[;\n])")
VERDICT = re.compile(r"all_?pass|(?:\w+_?)?(?:review|check)_?pass", re.I)       # d["all_pass"] is a yes or a no; $CHECK_PASS may be a password
ASKS = re.compile(r"\b(?:len|bool|count|strlen|isset|empty|hash\w*|sha\d+|md5|type|any|all|defined|sorted|list|keys)\s*\(")


def _picked(code):
    """The secret setting that a script takes out of a file it has read and prints, or None."""
    for m in PICKED.finditer(code):
        name = m.group("a") or m.group("b") or m.group("c")
        if _secret(name) and not COMMON_WORDS.fullmatch(name) and not VERDICT.fullmatch(name) and not ASKS.search(m.group("between")) and not re.search(r"[!=]=\s*[\w.]+$", m.group("between")):
            return name                 # print(e["A_PASSWORD"] != e["B_PASSWORD"]) says yes or no
    return None


def _name_in(pattern):
    """The secret setting that a search pattern names, or None."""
    pattern = re.sub(r"\b(?:secrets|vars)\)?(?:\\\.|\[\.\])", "", pattern)            # secrets\.[A-Z_]+ in a workflow file: names
    return next((w for w in re.findall(r"[A-Za-z_][\w.-]{2,}", pattern) if not COMMON_WORDS.fullmatch(w) and _secret(w)), None)


def _cut_to_the_value(words, plain):
    """This cut, awk or sed leaves the value of NAME=value without its name. plain: the lines have no file name or line number in front."""
    head, line = os.path.basename(words[0]), " ".join(words[1:])
    if head == "cut":
        d, f = re.search(r"(?:-d|--delimiter[ =])\s*(\S)", line), re.search(r"(?:-f|--fields[ =])\s*([\d,-]+)", line)
        return bool(d and f and (d.group(1) == "=" or plain and d.group(1) == ":") and not re.match(r"1(?:$|[,-])", f.group(1)))
    if head in ("awk", "gawk", "mawk"):
        d = re.search(r"(?:-F|FS=)\s*[\"']?(?:\[[^\]]*)?([=:])", line)
        return bool(d and (d.group(1) == "=" or plain) and re.search(r"print[^;}]*\$(?:[2-9]|NF)", line) and not re.search(r"print[^;}]*\$[01]\b", line))
    if head == "sed":
        return any(_strips_the_name(w) for w in words[1:])
    return False


SED = re.compile(r"\bs(?P<d>[/|#,~@])(?P<old>(?:\\.|(?!(?P=d)).)*)(?P=d)(?P<new>(?:\\.|(?!(?P=d)).)*)(?P=d)", re.S)


def _strips_the_name(script):
    """s/^NAME=//  or  s/.*NAME="\\(.*\\)"/\\1/"""
    for m in SED.finditer(script):
        rest = re.search(r"[=:](?P<rest>[^=:]*)$", m.group("old"))
        if re.fullmatch(r"\^?(?:\[0-9\]|\\d)[*+]\\?\+?:", m.group("old")):
            continue                    # the line number that grep -n puts in front
        if rest and (not m.group("new") and re.fullmatch(r"[\s\"'\\)*?s]*", rest.group("rest")) or re.fullmatch(r"\\\d", m.group("new")) and "(" in rest.group("rest")):
            return True
    return False


def _one_value(words):
    """words is one command, its program first. The setting whose bare value it prints, or None."""
    head, rest = os.path.basename(words[0]), words[1:]
    args, line = _plain(rest), " ".join(words)
    if head in ("php", "python", "python3", "node", "ruby", "perl", "deno", "bun"):
        script = next((i for i, w in enumerate(rest) if not w.startswith("-")), None)
        if head == "php" and script is not None and os.path.basename(rest[script]) in ("occ", "wp", "drush", "artisan", "wp-cli.phar"):
            return _one_value(rest[script:])
        for m in ONE_LINER.finditer(line):
            if _secret(m.group("name")) and not ONLY_ASKS.search(m.group("between")) and not ONLY_ASKED.search(m.group("after")):
                return m.group("name")
        code = next((rest[i + 1] for i, w in enumerate(rest[:-1]) if re.fullmatch(r"-[A-Za-z]*[cer]|--eval|--print", w)), "")
        return _fed([head], code.replace(";", ";\n")) if code else None
    if head in ("awk", "gawk", "mawk", "sed"):
        script = next((w for w in _plain(rest) if re.search(r"\W", w)), "")
        return _name_in(script) if _cut_to_the_value(words, True) else None
    if head in ("grep", "rg"):          # grep -oP 'password=\\K.*'
        return next((_name_in(w) for w in rest if re.search(r"\\K|\(\?<=", w) and _name_in(w)), None)
    if head == "occ":
        k = next((i for i, w in enumerate(args) if w in ("config:system:get", "config:app:get", "user:setting")), None)
        return next((a for a in args[k + 1:] if _secret(a)), None) if k is not None else None
    if head in ("wp", "wp-cli.phar"):
        if len(args) > 2 and args[1] in ("get", "pluck") and args[0] in ("config", "option", "transient", "site-option") or args[1:3] == ["meta", "get"]:
            return next((a for a in args[2:] if _secret(a)), None)
        return None
    if head == "drush":
        return next((a for a in args[1:] if _secret(a)), None) if args and re.fullmatch(r"cget|config[:-]get|state[:-]get|sget|variable-get|vget|cv", args[0]) else None
    if head == "printenv":
        return next((a for a in args if _secret(a)), None)
    if head == "git":
        if "config" not in args or any(w in rest for w in ("--unset", "--add", "--replace-all", "--name-only")):
            return None
        names = [a for a in args[args.index("config") + 1:] if a != "get"]
        asked = "get" in args or any(w.startswith("--get") for w in rest)
        return names[0] if names and (asked or len(names) == 1) and _secret(names[0]) and not names[0].lower().endswith(".signingkey") else None        # which key signs, not the key
    if head == "redis-cli":
        low = [a.lower() for a in args]
        k = low.index("get") if "get" in low else -1
        return next((a for a in args[k + 1:] if _secret(a)), None) if k >= 0 else None
    if head in ("npm", "yarn", "pnpm", "pip", "pip3", "poetry", "composer", "gh"):
        if head == "gh" and args[:2] == ["auth", "token"]:
            return "gh auth token"
        return next((a for a in args if _secret(a)), None) if args[:2] in (["config", "get"], ["config", "list"]) and "get" in args[:2] else None
    if head in ("kubectl", "oc", "k3s", "microk8s"):
        if "get" in args and any(re.match(r"secrets?(?:/|$)", a) for a in args) and re.search(r"(?:^|\s)(?:-o|--output)[= ]?(?!name\b|wide\b)\S", line):
            return "a Kubernetes secret"
        return None
    if head == "aws":
        while len(rest) > 1 and rest[0].startswith("--"):       # aws --region us-east-1 --profile x ssm ...
            rest = rest[1:] if "=" in rest[0] or rest[0] in ("--debug", "--no-verify-ssl", "--no-paginate", "--no-sign-request", "--no-cli-pager") else rest[2:]
        args = _plain(rest)
        if "get-secret-value" in args or re.match(r"get-parameters?(?:-by-path)?$", args[1] if len(args) > 1 else "") and "--with-decryption" in rest:
            return "an AWS secret"
        return next((a for a in args[2:] if _secret(a)), None) if args[:2] == ["configure", "get"] else None
    if head == "gcloud":
        return "a Google Cloud secret" if "secrets" in args and "access" in args or args[:2] == ["auth", "print-access-token"] else None
    if head == "az":
        return "an Azure secret" if args[:3] == ["keyvault", "secret", "show"] or args[:2] == ["account", "get-access-token"] else None
    if head in ("vault", "bao"):
        return "a Vault secret" if args[:1] == ["read"] or args[:2] == ["kv", "get"] else None
    if head == "op":
        return "a 1Password item" if args[:1] == ["read"] or args[:2] == ["item", "get"] else None
    if head in ("pass", "gopass"):
        return "a password store entry" if args and args[0] not in ("ls", "list", "find", "search", "git", "init", "insert", "generate", "rm", "mv", "cp", "edit", "help", "version", "otp") else None
    if head == "secret-tool":
        return "a keyring entry" if args[:1] == ["lookup"] else None
    if head == "security":
        return "a keychain entry" if args and args[0].startswith("find-") and "-w" in rest else None
    if head in ("heroku", "doppler", "flyctl", "fly", "railway"):
        if args[:1] == ["config:get"] or args[:2] == ["secrets", "get"]:
            return next((a for a in args[1:] if _secret(a)), "a platform secret" if head == "doppler" else None)
        return None
    if head in ("jq", "yq"):
        if "-e" in rest and "-r" not in rest and any(w in line for w in ("!= null", "== null")):
            return None
        for a in args[:1] if head == "jq" else args:
            last = re.search(r"(?:\.|\[\\?[\"'])(?P<name>[\w-]+)(?:\\?[\"']\])?\??(?:\s*(?://[^|]*|\|\s*(?:tostring|@\w+|\.)))*\s*$", a)
            if last and _secret(last.group("name")) and not DEPENDS.search(a) and not (last.group("name") == "key" and head == "jq" and _names_things(args[1:])):
                return last.group("name")
        return None
    if head in ("cat", "head", "tail", "less", "more", "base64", "xxd", "od", "strings", "nl", "tac", "rev"):
        return next((a for a in args if SECRET_FILE.search(a)), None)
    if head in ("mysql", "mariadb", "psql", "sqlite3") or "db" in args[:1] or "sql" in line.lower() and head not in NO_DATABASE:
        m = SQL_STRING.search(line)
        return _sql_value(m) if m else None
    return None


def _names_things(files):
    """These files are here, and every "key" in them is a name or a ticket such as ABC-12."""
    import settings_names as sn
    paths = [p for f in files for p in sn._places(f, WHERE[0])[0]]
    if not files or any(sn._places(f, WHERE[0])[1] for f in files) or not all(os.path.isfile(p) and os.path.getsize(p) < 1_000_000 for p in paths):
        return False
    held = [v for p in paths for v in re.findall(r"\"key\"\s*:\s*(\"(?:\\.|[^\"\\])*\"|[^\s\",}\]]+|[\[{])", _read(p, None))]
    return all(re.fullmatch(r"\"(?:[a-z]+(?:[-_. ][a-z]+)*|[A-Z]{2,10}-\d{1,6}|)\"|null|\d{1,5}", v) for v in held)


def _sql_value(m):
    cols = re.sub(r"(?is)\b(?:count|length|char_length|octet_length|md5|sha\d*|isnull|bool)\s*\([^()]*\)", "", m.group("cols"))
    cols = re.sub(r"(?is)\b[\w.]+\s+is\s+(?:not\s+)?null\b", "", cols)
    if not cols.strip(" ,;"):
        return None
    if SQL_NAMED.search(m.group("rest")):
        cols = re.sub(r"(?i)(?<![\w.])[`\"]?key[`\"]?(?=\s*(?:,|$))", "", cols)         # select key, value ... where key='x': a name, and the value of x
    for w in re.findall(r"\b(?!(?:create|update|set|delete|has|check|verify)_\w+\s*\()[A-Za-z_]\w*", cols):
        if _secret(w):
            return w
    if not re.search(r"\*|val|data|text|content|\bset", cols, re.I):
        return None
    return next((n.group("name") for n in SQL_NAMED.finditer(m.group("rest")) if _secret(n.group("name"))), None)


def _inside(words):
    """Every command that stands inside this one: after sudo, docker exec NAME, ssh HOST, xargs, or as a quoted word of its own."""
    head = os.path.basename(words[0])
    if head not in CARRIES and not head.startswith("-"):           # sudo -u bob x: sudo itself is gone by now
        return
    traced = any(os.path.basename(a) in SHELLS and re.fullmatch(r"-[a-z]*x[a-z]*", b) for a, b in zip(words, words[1:]))
    for i, w in enumerate(words[1:], 1):
        if re.search(r"\s", w):
            yield "set -x\n" + w if traced else w
        elif not w.startswith("-") and "=" not in w:
            yield words[i:]


def _substitutions(command):
    """(the command with every $(...) and `...` outside single quotes taken out, [(what stood in it)]). Marks: \\x01N\\x01."""
    out, subs, i, single, double = [], [], 0, False, False
    while i < len(command):
        c = command[i]
        if c == "\\" and not single:
            out.append(command[i:i + 2])
            i += 2
            continue
        if c == "'" and not double:
            single = not single
        elif c == '"' and not single:
            double = not double
        elif not single and (command.startswith("$(", i) and not command.startswith("$((", i) or c == "`"):
            k, end = i + (1 if c == "`" else 2), len(command)
            if c == "`":
                end = command.find("`", k)
                end = len(command) if end < 0 else end
            else:
                depth, q, j = 1, "", k
                while j < len(command):
                    d = command[j]
                    if d == "\\" and q != "'":
                        j += 2
                        continue
                    if q:
                        q = "" if d == q else q
                    elif d in "'\"":
                        q = d
                    elif d in "()":
                        depth += 1 if d == "(" else -1
                        if not depth:
                            end = j
                            break
                    j += 1
            subs.append(command[k:end])
            out.append("\x01%d\x01" % (len(subs) - 1))
            i = end + 1
            continue
        out.append(c)
        i += 1
    return "".join(out), subs


VAR = re.compile(r"\$(?:\{(?P<a>[A-Za-z_]\w*)(?P<op>[^}]*)\}|(?P<b>[A-Za-z_]\w*))")
PLACE = re.compile(r"\$(?:\{(?P<a>[@*1-9])(?P<op>[^}]*)\}|(?P<b>[@*1-9]))")                # what set -- "$x" gave
GIVEN = re.compile(r"^\s*(?:(?:export|local|declare|readonly|typeset)\s+(?:-\w+\s+)*)?(?P<name>[A-Za-z_]\w*)=(?P<val>.*)$", re.S)


QUOTED = re.compile(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S)


def _arrows(text):
    """The command with every > that stands in quotes or after a backslash taken out: those send nothing to a file."""
    return QUOTED.sub(lambda m: m.group(0).replace(">", " "), text)


INTO_A_BOX = {"docker", "podman", "docker-compose", "podman-compose", "kubectl", "oc"}
BOX_TAKES = re.compile(r"--(?:user|workdir|env|env-file|index|namespace|container|context|file|project-name|project-directory|profile|host|detach-keys|kubeconfig|cluster|name|network|"
                       r"volume|mount|entrypoint|label|platform|publish|pod-running-timeout|filename|memory|cpus|hostname|add-host|cap-add|security-opt|restart|tmpfs)")
BOX_FLAG = re.compile(r"--(?:interactive|tty|detach|privileged|rm|init|no-TTY|no-deps|quiet|read-only|service-ports|build|stdin)|--[\w-]+=.*")


def _in_the_box(words):
    """The command that docker exec [options] NAME COMMAND, docker run, docker compose exec or kubectl exec NAME -- COMMAND runs; [] when it is none of these, or has an option nobody here knows."""
    k = next((i for i, w in enumerate(words) if i and w in ("exec", "run")), 0)
    if not k:
        return []

    def past(i):                        # the first word after the options
        while i < len(words) and words[i].startswith("-") and words[i] != "--":
            short = re.fullmatch(r"-[itdTPq]*(?:(?P<takes>[uwencfpvlhma])(?P<rest>.*))?", words[i])
            if BOX_TAKES.fullmatch(words[i]) or short and short.group("takes") and not short.group("rest"):
                i += 2
            elif BOX_FLAG.fullmatch(words[i]) or short and words[i] != "-":
                i += 1
            else:
                return len(words)
        return i

    i = past(k + 1)
    if words[i:i + 1] == ["--"]:
        i += 1
    i += 1
    if os.path.basename(words[0]) in ("kubectl", "oc"):
        i = past(i)
        i += words[i:i + 1] == ["--"]
    return words[i:]


OURS = {"~/repos/hub/scripts/seal-copy.sh": None, "~/.claude/scripts/otp_code.py": "--setup"}       # they say match, differ or done, never what they read


def _ours(words):
    """One of our own two scripts that take a value in and show nothing of it, by its full path: any file can have the same name."""
    if words and os.path.basename(words[0]) in SHELLS | {"python3", "python"}:
        words = words[2:] if words[1:2] == ["-I"] else words[1:]
    path = os.path.expanduser(os.path.expandvars(words[0])) if words else ""
    for ours, option in OURS.items():
        if os.path.isabs(path) and os.path.normpath(path) == os.path.expanduser(ours) and (option is None or option in words[1:2]):
            return True
    return False


def _silent(words, depth=0):
    """The program these words run reads its input and prints nothing of it. env, sudo, timeout, docker exec and sh -c are looked through."""
    if not words or depth > 6:
        return False
    head, line = os.path.basename(words[0]), " ".join(words)
    if head in ("grep", "egrep", "rg"):
        return any(w in ("--quiet", "--count", "--silent") or re.fullmatch(r"-[A-Za-z]*[qc][A-Za-z]*", w) for w in words[1:]) and not any(re.fullmatch(r"-[A-Za-z]*o[A-Za-z]*", w) and "q" not in w for w in words[1:])
    if head == "jq":
        return bool(re.search(r"\blength\b|\btype\b|\bhas\(|keys", line))
    if SILENT_WITH.search(" ".join([head] + words[1:])) or _ours(words):
        return True
    if head in SILENT:
        import settings_names as sn
        return not sn._loud(words)      # cmp -l prints the bytes
    if head in INTO_A_BOX:
        words = _in_the_box(words)
        if len(words) == 1 and re.search(r"\s", words[0]):
            return not re.search(r"[;&|`$<>\n]", words[0]) and _silent(_words(words[0]), depth + 1)
        return _silent(words, depth + 1)
    if head in SHELLS:
        i = next((i for i, w in enumerate(words[1:], 1) if re.fullmatch(r"-[a-z]*c", w)), 0)
        if not i or i + 1 >= len(words) or re.search(r"[;&|`$<>\n]", words[i + 1]):
            return False
        return _silent(_words(words[i + 1]), depth + 1)
    if head in CARRIES - {"eval", "xargs"} or head.startswith("-"):      # sudo -u bob x: sudo itself is gone by now
        i = 1
        while i < len(words):           # sudo -u bob, timeout 5, docker exec -i db: the first word that names a known program runs
            w = words[i]
            if re.search(r"\s", w):
                return not re.search(r"[;&|`$<>\n]", w) and _silent(_words(w), depth + 1)
            if os.path.basename(w) in SILENT | SHOWS | SHELLS | CARRIES | {"grep", "egrep", "rg", "jq"} or head in ("env", "sudo") and not w.startswith("-") and "=" not in w and words[i - 1] not in ("-u", "-g", "-S"):
                return _silent(words[i:], depth + 1)
            i += 1
    return False


TO_FILE = re.compile(r"(?<![0-9<=-])1?>{1,2}(?P<how>[|&]?)[ \t]*(?P<to>[^\s;|&<>]*)")
SCREEN = re.compile(r"/dev/(?:std(?:out|err)|tty\w*|console|fd/.*|pts/.*)|/proc/.*")


def _to_a_file(text, given=None):
    """The last > of the command sends its output to a file: not to the screen under another name, not into >( another program ), not to a name nobody here can read."""
    goes = False
    for m in TO_FILE.finditer(_arrows(text)):
        to = re.sub(r"[\"'\\]", "", _filled(m.group("to"), given or {}))
        last = to.rstrip("/})]").rsplit("/", 1)[-1]
        unread = re.search(r"[$`\x01*?\[{]", to) and (re.search(r"[$`\x01*?\[{]", last) or re.fullmatch(r"std(?:out|err)|tty\w*|console|\d+", last))      # $DIR/pw.txt is a file, $OUT may be /dev/stdout
        goes = bool(to) and m.group("how") != "&" and not to.startswith("(") and not unread and not SCREEN.fullmatch(os.path.normpath(re.sub(r"^/+", "/", to)))
    return goes


# What may stand before a command in the same piece of text: then x=1, { x=1, (x=1, f(){ x=1, b) x=1
LEAD = re.compile(r"""\s*(?:(?P<close>(?:fi|done|esac)\b|\}(?=[\s)]|$))|(?P<other>(?:else|elif)\b)|(?P<skip>(?:then|do|time)(?=\s|$)|!(?=\s))|(?P<open>(?:if|while|until)\b|\{(?=\s|$)|\((?!\())
    |(?P<case>case\s+(?:"[^"]*"|'[^']*'|[^\s"'])+\s+in(?=\s|$))|(?P<name>(?:function\s+[\w:.-]+(?:\s*\(\s*\))?|[\w:.-]+\s*\(\s*\))(?=\s*(?:[{(]|$)))
    |(?P<choice>(?:"[^"]*"|'[^']*'|[^\s"'()=])+\s*\)))""", re.X)


def _gives(text):
    return GIVEN.match(_start(text))


def _unmatched(text):
    """How many brackets this command closes that it did not open: 1 for the b) of (a; b)."""
    bare = QUOTED.sub("", text)
    return max(0, bare.count(")") - bare.count("("))


def _start(text):
    """A command without what opens or closes a block around it: x=1 for then x=1, (x=1) and f(){ x=1."""
    m = LEAD.match(text)
    while m:
        text = text[m.end():]
        m = LEAD.match(text)
    for _ in range(_unmatched(text)):
        text = text[:text.rindex(")")] + text[text.rindex(")") + 1:]
    return text


_BLOCKS = itertools.count(1)               # a block number is never used twice: commands of two texts are read as one list


def _parsed(command):
    """settings_names._parse, and for every command: path, the blocks it stands in (each branch of an if or a case is one of its own); ahead, those of the
    next command; sure, False when it may be left out or runs in a shell of its own (a && x=1, x=1 | b, x=1 &)."""
    import settings_names as sn
    segs, whole = sn._parse(command)
    stack = []                          # [what opened it, its number]
    for k, seg in enumerate(segs):
        rest = seg.text
        while True:
            m = LEAD.match(rest)
            if not m:
                break
            kind, fresh = m.lastgroup, next(_BLOCKS)
            if kind == "close" and stack:
                stack.pop()
            elif kind in ("other", "choice") and stack:
                stack[-1] = [stack[-1][0], fresh]
            elif kind in ("open", "case"):
                stack.append([m.group().strip()[:1], fresh])
            rest = rest[m.end():]
        if re.match(r"\s*(?:for|select)\s", rest):
            stack.append(["f", next(_BLOCKS)])
        seg.path = tuple(n for _, n in stack)
        after = segs[k + 1].sep if k + 1 < len(segs) else ""
        seg.sure = not re.match(r"&&|\|", seg.sep) and not re.match(r"\|(?!\|)|&(?!&)", after)
        for _ in range(_unmatched(rest)):
            if stack and stack[-1][0] == "(":
                stack.pop()
        seg.ahead = tuple(n for _, n in stack)
    for seg, after in zip(segs, segs[1:]):
        seg.ahead = after.path
    return segs, whole


class _Flow:
    """What is known at a command, when a block it does not stand in may have run or not. copy() gives what is known now; join(old) brings back what was
    known before the block."""

    def __init__(self, segs, copy, join):
        self.saved, self.copy, self.join = {}, copy, join
        self._enter(segs[0].path if segs else ())

    def _enter(self, blocks):
        for b in blocks:
            if b not in self.saved:
                self.saved[b] = self.copy()

    def after(self, seg):
        for b in reversed(seg.path):
            if b not in seg.ahead and b in self.saved:
                self.join(self.saved.pop(b))
        self._enter(seg.ahead)


def _given_flow(segs, given):
    def join(old):
        for name in set(given) | set(old):
            if given.get(name) != old.get(name) and (name in old or name in os.environ):      # else it has this value or none at all
                given[name] = "$" + name
    return _Flow(segs, lambda: dict(given), join)


def _given_by(segs):
    """The variables that these commands give a plain value, as the command after them finds them."""
    given = {}
    flow = _given_flow(segs, given)
    for seg in segs:
        _set_here(seg, given)
        flow.after(seg)
    return given


def _shown_to_the_screen(segs, k, given=None):
    """What command k prints reaches the screen: no > file, and every program after it in the pipe shows what it reads."""
    given = _given_by(segs[:k]) if given is None else given
    while True:
        if _to_a_file(re.sub(r"\s?2>(?:&1|[ \t]*/dev/null)", " ", segs[k].text), given):
            return False
        if k + 1 >= len(segs) or segs[k + 1].sep not in ("|", "|&"):
            return True
        k += 1
        if _silent(_words(_filled(segs[k].text, given))):
            return False


def _written_by_the_pipe(segs, k, given):
    """The names of the files that what command k prints ends up in: its own > file, and those of the programs after it in the pipe."""
    files = []
    while True:
        text = segs[k].text
        names = [m.group("to") for m in TO_FILE.finditer(_arrows(text))]
        words = _words(_filled(text, given))
        if words and os.path.basename(words[0]) == "tee":
            names += _operands(words)
        files += [os.path.basename(_filled(n, given).strip("\"'")) for n in names if n and not n.startswith("/dev/")]
        if names and _to_a_file(text, given) and not (words and os.path.basename(words[0]) == "tee") or k + 1 >= len(segs) or segs[k + 1].sep not in ("|", "|&"):
            return [f for f in files if f]
        k += 1
        if _silent(_words(_filled(segs[k].text, given))):
            return [f for f in files if f]


# f(){ ...   function f { ...   case x in x) ...   b|x) ...: the command starts after it
OPENER = re.compile(r"\s*(?:(?:function\s+[\w.:-]+\s*(?:\(\s*\))?|[\w.:-]+\s*\(\s*\))\s*[{(]\s*|case\s[^;]*?\sin\s+\(?[^\s()]+\)\s*|\(?[\w*?.|\"'\[\]-]+\)[ \t]+(?=[\w./~$\"'\[]))")


CURL_PLAIN = r"[0-9aBfgGiIjJklLnNOpqRsSvZ#]"         # the letters of curl that take no value


def _words(text):
    import settings_names as sn
    m = OPENER.match(text)
    words = sn._split((text[m.end():] if m else text).lstrip(" \t({"))[0]
    if words and any(os.path.basename(w) in ("sed", "gsed", "perl") for w in words[:4]):
        words = [x for w in words for x in _script_apart(w, any(os.path.basename(p) in ("sed", "gsed") for p in words[:4]))]
    elif words and any(os.path.basename(w) == "curl" for w in words[:4]):               # -sSd @f is -sS -d @f
        words = [x for w in words for x in re.sub(r"^(-%s+)([dFTHK])" % CURL_PLAIN, "\\1\0-\\2", w).split("\0")]
    elif "commit" in words:                                                             # -aF f is -a -F f
        words = [x for w in words for x in re.sub(r"^(-[aqsnveiopz]+)F", "\\1\0-F", w).split("\0")]
    return words


def _script_apart(word, sed):
    """-nes/a/b/ is -ne s/a/b/ , and --expr=X is --expression=X."""
    m = re.match(r"(-[A-HJ-Za-hj-z]*?e)((?:[\d,$]*|/[^/]*/)\s*[{]?\s*(?:s[^\w\s\\]|[pdwe]$).*)", word, re.S) or sed and re.match(r"(-[nErsuzb]*e)(.+)", word, re.S)
    return [m.group(1), m.group(2)] if m else [re.sub(r"^--e[a-z]*=", "--expression=", word)] if word.startswith("--e") else [word]


def _unwrapped(words):
    """The words from the program that runs: past builtin, command, env X=y, timeout 5."""
    while len(words) > 1 and os.path.basename(words[0]) in WRAPS - {"xargs", "parallel", "sudo"}:
        k = 1
        while k < len(words) - 1 and (words[k].startswith("-") or re.fullmatch(r"[A-Za-z_]\w*=.*|\d+[smhd]?", words[k], re.S)):
            k += 1
        words = words[k:]
    return words


QUOTED_HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(?:(?P<q>['\"])(?P<a>[\w.!-]+)(?P=q)|\\\\(?P<b>[\w.!-]+))")


def _literal_bodies(command, held):
    """The command with the body of every <<'EOF' heredoc set aside in held: the shell reads nothing in it. Marks: \\x02N\\x02."""
    out, at, m = [], 0, QUOTED_HEREDOC.search(command)
    while m:
        line_end = command.find("\n", m.end())
        if line_end < 0:
            break
        start = max(line_end + 1, at)
        end = re.compile(r"^\t*%s[ \t]*$" % re.escape(m.group("a") or m.group("b")), re.M).search(command, start)
        if end:
            held.append(command[start:end.start()])
            out.append(command[at:start] + "\x02%d\x02\n" % (len(held) - 1))
            at = end.start()
        following = QUOTED_HEREDOC.search(command, m.end())
        if end and following and following.start() > line_end:
            following = QUOTED_HEREDOC.search(command, end.end())
        m = following
    return "".join(out) + command[at:]


COMMON_WORDS = re.compile(r"(?:n_?)?(?:pass(?:es)?|keys?|pw|pwd)", re.I)              # also a counter, a table key, a folder
HARMLESS = re.compile(r"\s*(?:ls|find|date|wc|basename|dirname|realpath|readlink|pwd|mktemp|seq|nproc|whoami|hostname|uname)\b(?![^\n]*(?:-exec|;|&&|\|\|))")


def _harmless(value, subs, own):
    """A value the command gave a variable itself: words, sums and other harmless variables, or what ls, find or date said."""
    if not all(HARMLESS.match(subs[int(n)]) for n in re.findall("\x01(\\d+)\x01", value)):
        return False
    return all((v.group("a") or v.group("b")) in own or not _secret(v.group("a") or v.group("b")) for v in VAR.finditer(value))


def _fed(words, body):
    """The secret a script would print that is given to this program as a heredoc, or None. A shell's script is handled by fetched."""
    heads = {os.path.basename(w) for w in words}
    if heads & {"python", "python3", "node", "ruby", "perl", "php", "deno", "bun", "tsx"}:
        for m in ONE_LINER.finditer(body):
            if _secret(m.group("name")) and not ONLY_ASKS.search(m.group("between")) and not ONLY_ASKED.search(m.group("after")):
                return m.group("name")
        for m in re.finditer(r"(?m)^\s*(?:const |let |var |my )?\$?(?P<var>\w+)\s*=\s*" + ENV_READ + r"\s*[\[(.{]?\s*[\"']?(?P<name>[A-Za-z_]\w*)[\"']?\s*[\])}]?;?\s*$", body):
            if _secret(m.group("name")) and re.search(PRINTS + r"\b[\s(]*(?:[^;\n]*[\s,{+])?\$?" + m.group("var") + r"\s*[,)};\n]", body[m.end():] + "\n"):
                return m.group("name")
        hit = _picked(body)
        if hit:
            return hit
    if heads & {"mysql", "mariadb", "psql", "sqlite3"}:
        for m in re.finditer(r"(?is)\bselect\b(?P<cols>[^;]*?)\bfrom\b(?P<rest>[^;]*)", body):
            hit = _sql_value(m)
            if hit:
                return hit
    return None


def _runs_its_input(words):
    """True for bash, sh -s, ssh HOST, docker exec -i X sh: what they are fed is a script."""
    words = [w for w in words if not re.match(r"\d?[<>]", w)]
    k = max((i for i, w in enumerate(words) if os.path.basename(w) in SHELLS), default=-1)
    if k >= 0:
        return "-c" not in words[k + 1:] and ("-s" in words[k + 1:] or all(w.startswith("-") for w in words[k + 1:]))
    return os.path.basename(words[0]) == "ssh" and len(_plain(words[1:])) <= 1


WEB = {"curl", "wget", "http", "https", "xh"}
SIGNS_IN = re.compile(r"(?<!\S)(?:-H|--header|-u|--user|--oauth2-bearer|--token|--password|--cert|--key|--cookie|--with-token)[ =]?(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\S+)")
# text=...  "body": "...   up to here with no other field in between
MESSAGE = re.compile(r"(?i)(?<![\w-])(?:text|body|message|content|comment|title|description|subject|note|caption|html|markdown|value1)\\?[\"']?\s*[=:](?:(?![\w-]+\\?[\"']?\s*[=:]|&).)*$", re.S)
WRAPS = {"env", "sudo", "timeout", "nohup", "nice", "time", "command", "stdbuf", "setsid", "ionice", "exec", "builtin", "xargs", "parallel"}


def _program(words):
    """The words from the program that sends on: past env X=y, sudo -u bob, timeout 5, and bash or python3 in front of a script of ours."""
    known = SENDERS | {"git"}
    if words and (os.path.basename(words[0]) in WRAPS or words[0].startswith("-")):
        k = next((i for i, w in enumerate(words) if i and os.path.basename(w) in known), 0)
        words = words[k:]
    if len(words) > 1 and os.path.basename(words[0]) in SHELLS | {"python3", "python"} and os.path.basename(words[1]) in SENDERS:
        words = words[1:]
    return words


def _git_call(words):
    """(commit, tag, ..., the folder git -C names or None)"""
    i, folder = 1, None
    while i < len(words) and words[i].startswith("-"):
        folder = words[i + 1] if words[i] == "-C" and i + 1 < len(words) else folder
        i += 2 if words[i] in ("-c", "-C", "--git-dir", "--work-tree", "--namespace") else 1
    return (words[i] if i < len(words) else ""), folder


def _sends(words):
    head = os.path.basename(words[0]) if words else ""
    return head in SENDERS or head == "git" and _git_call(words)[0] in ("commit", "tag", "notes")


def _told(seg, words):
    """What this command tells other people, as the shell reads it: without what stands in single quotes and without the sign-in. '' when it sends nothing."""
    words = _program(words)
    if not _sends(words) or SILENT_WITH.search(" ".join([os.path.basename(words[0])] + words[1:])):
        return ""
    if os.path.basename(words[0]) == "tmux" and not any(w in ("send-keys", "send", "display-message", "display", "set-buffer") for w in words[1:4]):
        return ""
    text = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", lambda m: " " if m.group(0)[0] == "'" else m.group(0),
                  SIGNS_IN.sub(" ", re.sub(r"(?<!\S)-b(?=[ =\"'])", "--cookie", seg.text) if os.path.basename(words[0]) in WEB else seg.text), flags=re.S)
    return re.sub(r"\\[$`]", "  ", text + ("\n" + seg.body if seg.body else ""))


class Sent(Exception):
    """A command somewhere inside sends this secret setting to other people. Where its own output goes does not matter then."""


WHERE = [None]                                      # the folder that the call being judged starts in, or all the folders a command inside it may run in


def _all_folders(segs, start):
    """sn._folders for a start that may itself be several folders."""
    import settings_names as sn
    starts = start if isinstance(start, tuple) else (start,)
    each = [sn._folders(segs, one) for one in starts]
    return [tuple(dict.fromkeys(f for way in each for f in way[k])) for k in range(len(segs))]


def fetched(command, cwd=None):
    """The name of the one secret setting this command would print bare or send, or None."""
    WHERE[0] = cwd
    try:
        return _fetched(command)
    except Sent as e:
        return str(e)


def _fetched(command, depth=0, tainted=None, held=None, own=None):
    """A value fetched by its name, or else a piece of a value cut out of a file."""
    where = WHERE[0]
    try:
        name = _fetched_by_name(command, depth, tainted, held, own)
    finally:
        WHERE[0] = where
    if name:
        return name
    cut = nameless(command, where)
    return "%s, in a file that %s cuts up" % (cut[1], cut[0]) if cut else None


def _fetched_by_name(command, depth, tainted, held, own):
    import settings_names as sn
    if depth > 6:
        raise ValueError("commands inside commands, more than six deep")
    tainted = {} if tainted is None else tainted
    held, own = [] if held is None else held, set() if own is None else own
    command, subs = _substitutions(_literal_bodies(command, held))
    segs, _ = _parsed(command)
    inner, holds, given_here = {}, {}, {}               # holds: a file that this command line writes a value to

    def of(n):
        if n not in inner:
            inner[n] = _fetched(subs[n], depth + 1, dict(tainted), held, set(own))
        return inner[n]

    def back(text):                     # a command inside this one is read on its own, so what was taken out goes back in
        return re.sub("\x01(\\d+)\x01", lambda m: "$(" + subs[int(m.group(1))] + ")", text)

    lists, traced = {}, False

    def pointed(text):                  # ${!n} is the value of the variable whose name n holds
        def one(m):
            names = [m.group(1)] + lists.get(m.group(1), []) + [given_here.get(m.group(1), "")]
            return next(("${%s}" % n for n in names if re.fullmatch(r"\w+", n) and (n in tainted or _secret(n))), m.group(0))
        return re.sub(r"\$\{!(\w+)(?:\[[^\]]*\])?\}", one, text)

    def holds_one(text):
        """The secret setting whose value the shell puts into text, or None."""
        text = pointed(QUOTED.sub(lambda m: " " if m.group(0)[0] in "'\\" else m.group(0), text))
        for v in _variables(text):
            name, op = v.group("a") or v.group("b"), v.group("op") or ""
            if op[:2] != ":+" and op[:1] != "+" and (name in tainted or name not in own and name not in ("PWD", "OLDPWD") and _secret(name)):
                return tainted.get(name, name)
        return next((of(int(n)) for n in re.findall("\x01(\\d+)\x01", text) if of(int(n))), None)

    def copy(names, secret, sure):
        for name in names:
            if sure:                    # false && x=a leaves the old value in x
                tainted.pop(name, None)
            if secret:
                tainted[name] = secret
                own.discard(name)

    def join(old):
        for name, secret in old[0].items():
            tainted.setdefault(name, secret)
        own.intersection_update(old[1])

    ways = _all_folders(segs, WHERE[0])
    flow, given_flow = _Flow(segs, lambda: (dict(tainted), set(own)), join), _given_flow(segs, given_here)
    for k, seg in enumerate(segs):
        if k:
            flow.after(segs[k - 1])
            given_flow.after(segs[k - 1])
        WHERE[0] = ways[k]                  # what stands inside this command runs where this command runs
        marks = [int(n) for n in re.findall("\x01(\\d+)\x01", seg.whole)]
        _set_here(seg, given_here, back(seg.text))
        for n in marks:
            of(n)                       # X=$(gh pr comment 1 -b "$API_KEY"): it sends, whatever becomes of X
        does = _words(seg.text)
        if does[:1] == ["set"]:
            for a, b in zip(does[1:], does[2:] + [""]):
                if re.fullmatch(r"[-+][a-z]*x[a-z]*", a) or re.fullmatch(r"[-+][a-z]*o", a) and b == "xtrace":
                    traced = a[0] == "-"
        elif traced and holds_one(seg.text):
            return holds_one(seg.text)      # set -x: every command is printed with its values filled in
        if does[:1] == ["for"] and does[2:3] == ["in"]:
            lists[does[1]] = [w for x in does[3:] for w in (given_here.get(x.strip("${}"), x) if x.startswith("$") else x).split()]
        other = re.match(r"(?:declare|local|typeset)\s+-\w*n\w*\s+(\w+)=[\"']?(\w+)", _start(seg.text))
        if other and (other.group(2) in tainted or other.group(2) not in own and _secret(other.group(2))):         # declare -n r=API_KEY
            copy([other.group(1)], tainted.get(other.group(2), other.group(2)), True)
            continue
        kept = _keeps(segs, k)
        if kept:
            if re.search(r"\bread(?:array)?\b|\bmapfile\b", seg.text) and seg.sep in ("|", "|&"):
                fed = _fetched(_pipe_before(segs, k, back), depth + 1, dict(tainted), held, set(own))
                if fed:
                    copy(kept[0], fed, seg.sure)
                    kept = None
        if kept:
            filled = holds_one(kept[1])
            source = _pipe_before(segs, k, back) if seg.sep in ("|", "|&") else back(kept[1])
            own.difference_update(kept[0])                          # it holds something new
            if not filled and ONLY_NAMES.search(source):            # cut -d= -f1 .env | while read key; do ...: names, no values
                own.update(x for x in kept[0] if COMMON_WORDS.fullmatch(x))
            copy(kept[0], filled or next((holds[os.path.basename(f)] for f in re.findall(r"(?<!<)<(?![<(&])[ \t]*[\"']?([^\s<>|;&()\"']+)", kept[1]) if os.path.basename(f) in holds), None), seg.sure)
        given = _gives(seg.text)
        if given and not re.search(r"\s\S", re.sub(r"\"[^\"]*\"|'[^']*'|\x01\d+\x01", "", given.group("val"))):
            secret = next((of(n) for n in marks if of(n)), None) or holds_one(given.group("val"))
            if seg.sure:
                tainted.pop(given.group("name"), None)
            own.discard(given.group("name"))
            if seg.sure and not secret and COMMON_WORDS.fullmatch(given.group("name")) and _harmless(given.group("val"), subs, own):
                own.add(given.group("name"))
            if secret:
                tainted[given.group("name")] = secret         # X=$(occ config:system:get dbpassword): fine until X is printed
            continue
        words = _words(seg.text)
        if not words:
            continue
        head = os.path.basename(words[0])
        told = _told(seg, words)
        web = told and os.path.basename(_program(words)[0]) in WEB
        if told and holds:              # echo "$API_KEY" > a.md; gh issue comment 1 -F a.md
            hit = next((holds[n] for n in holds if re.search(r"(?<![\w.-])" + re.escape(n) + r"(?![\w-])", _filled(seg.text, given_here))), None)
            if hit:
                raise Sent(hit)
        told = pointed(told)
        for v in _variables(told):
            name = v.group("a") or v.group("b")
            if (v.group("op") or "")[:2] == ":+" or (v.group("op") or "")[:1] == "+" or web and not MESSAGE.search(told[max(0, v.start() - 400):v.start()]):
                continue
            if name in tainted or name not in own and name not in ("PWD", "OLDPWD") and _secret(name):
                raise Sent(tainted.get(name, name))
        for m in re.finditer("\x01(\\d+)\x01", told):
            if of(int(m.group(1))) and not (web and not MESSAGE.search(told[max(0, m.start() - 400):m.start()])):
                raise Sent(of(int(m.group(1))))
        pair = re.search(r"\bread\s+(?:-\w+\s+)*(?P<key>keys?|names?)\s+\w+", seg.text)
        if pair:                        # while read -r key value: the first of the two is the name
            own.add(pair.group("key"))
        named = words[1:2] if head == "for" and "in" in words[2:3] else [w for w in words[1:] if re.fullmatch(r"\w+", w)] if head == "read" and "<<<" in seg.text else []
        for name in named:
            if COMMON_WORDS.fullmatch(name) and _harmless(seg.text, subs, own):
                own.add(name)
        if seg.body:
            runs = k
            while os.path.basename(words[0]) in ("cat", "tee") and runs + 1 < len(segs) and segs[runs + 1].sep in ("|", "|&") and not re.search(r"(?<![0-9<])>", _arrows(segs[runs].text)):
                runs += 1
                words = _words(segs[runs].text) or words
            if _shown_to_the_screen(segs, runs, given_here):
                script = back(re.sub("\x02(\\d+)\x02\n?", lambda m: held[int(m.group(1))], seg.body))
                hit = _fetched(script, depth + 1, dict(tainted), None, set(own)) if _runs_its_input(words) else _fed(words, script)
                if hit:
                    return hit
            words = _words(seg.text)
        shown, files = _shown_to_the_screen(segs, k, given_here), _written_by_the_pipe(segs, k, given_here)
        if not shown and not files:
            for more in _inside(words):             # sudo bash -c 'gh pr comment 1 -b "$API_KEY"' > /dev/null: read for what it sends
                if isinstance(more, str):
                    _fetched(back(more), depth + 1, dict(tainted), held, set(own))
            continue
        if shown and head in PRINTS_FILES and holds:
            hit = next((holds[os.path.basename(w)] for w in [_filled(x, given_here) for x in _operands(words)] + re.findall(r"<\s*([^\s<>|;&()]+)", seg.text) if os.path.basename(w) in holds), None)
            if hit:
                return hit
        hit = _shows(seg, words, segs[k + 1:], tainted, own, marks, of, back, depth, held, pointed, holds_one)
        if hit and shown:
            return hit
        if hit and any(REPORT.search(f) for f in files):
            raise Sent(hit)             # echo "$DB_PASSWORD" >> report.md
        if hit:                         # echo "$DB_PASSWORD" > pw.txt: fine until pw.txt is printed
            holds.update(dict.fromkeys(files, hit))
    return None


def _keeps(segs, k):
    """(the variables, the text they get) for a command other than NAME=value that fills variables: for, read, mapfile, printf -v, export A=1 B=$C, B=(...)."""
    seg, words = segs[k], _words(_start(segs[k].text))
    head = os.path.basename(words[0]) if words else ""
    listed = re.match(r"\s*(?:(?:export|local|declare|readonly|typeset)\s+(?:-\w+\s+)*)?([A-Za-z_]\w*)\+?=\((.*)\)\s*$", _start(seg.text), re.S)
    if listed:
        return [listed.group(1)], listed.group(2)
    if head == "for" and words[2:3] == ["in"]:
        return [words[1]], seg.text
    if head in ("export", "local", "declare", "readonly", "typeset") and len([w for w in words[1:] if "=" in w]) > 1:
        text = re.sub(r"\s+(?=[A-Za-z_]\w*=)", "\n", seg.text)
        return [w.split("=")[0] for w in words[1:] if "=" in w], text
    if head == "printf" and words[1:2] == ["-v"] and len(words) > 3:
        return [words[2]], seg.text
    if head == "set" and "--" in words:         # set -- "$API_KEY"; echo "$1"
        return ["@", "*"] + [str(n) for n in range(1, 10)], seg.text
    if head in ("read", "mapfile", "readarray"):
        text = seg.text
        if re.match(r"\s*(?:while|until)\b", text):
            text += " " + segs[_loop_end(segs, k)].text         # while read x; do ...; done <<< "$API_KEY"
        return _filled_by(words), text
    return None


ONLY_NAMES = re.compile(r"""\bcut\s+(?:-d\s*(?:'[=:]'|"[=:]"|[=:])\s+-f\s*1|-f\s*1\s+-d\s*(?:'[=:]'|"[=:]"|[=:]))(?![\d,-])[^|;&]*\)?\s*$
    |\bjq\s+(?:-\w+\s+)*(?:'(?:\.[\w.]*\s*\|\s*)?keys(?:_unsorted)?(?:\[\])?'|"keys(?:_unsorted)?(?:\[\])?")[^|;&]*\)?\s*$""", re.X)


def _pipe_before(segs, k, back):
    """The commands whose output command k reads, as one line."""
    n = k
    while n and segs[n].sep in ("|", "|&"):
        n -= 1
    return " | ".join(back(_start(s.text)) for s in segs[n:k])


def _variables(text):
    return itertools.chain(VAR.finditer(text), PLACE.finditer(text))


def _filled_by(words):
    """The variables that this read, mapfile or readarray fills."""
    out, takes, i = [], "adinNptu" if os.path.basename(words[0]) == "read" else "dnOsucC", 1
    while i < len(words) and not re.match(r"\d?<", words[i]):
        w = words[i]
        if w.startswith("-") and len(w) > 1:
            at = next((n for n, c in enumerate(w) if n and c in takes), 0)
            if at and w[at] == "a":
                out.append(w[at + 1:] or (words[i + 1] if i + 1 < len(words) else ""))
            i += bool(at) and at == len(w) - 1
        elif re.fullmatch(r"[A-Za-z_]\w*", w):
            out.append(w)
        i += 1
    return [w for w in out if w] or ["REPLY" if os.path.basename(words[0]) == "read" else "MAPFILE"]


def _loop_end(segs, k):
    """The command that closes the loop which command k opens: done < FILE."""
    deep = 0
    for n in range(k, len(segs)):
        deep += bool(re.match(r"\s*(?:(?:do|then|else)\s+)*(?:for|while|until)\b", segs[n].text)) - bool(re.match(r"\s*done\b", segs[n].text))
        if deep <= 0:
            return n
    return len(segs) - 1


def _shows(seg, words, after, tainted, own, marks, of, back, depth, held, pointed, holds_one):
    """The secret setting whose bare value this one command prints, or None."""
    words = _unwrapped(words)
    head = os.path.basename(words[0])
    if head in ("awk", "gawk", "mawk") and re.search(r"print", " ".join(words)):
        asked = next((n for n in re.findall(r"ENVIRON\[\s*[\"'](\w+)[\"']\s*\]", " ".join(words)) if _secret(n)), None)
        if asked:
            return asked
        for w in words[1:]:
            m = re.match(r"(?:-v)?(\w+)=(.*)", w, re.S)
            if m and holds_one(m.group(2)) and re.search(r"print[^;}]*(?<![\w$\"])%s\b" % m.group(1), " ".join(x for x in words[1:] if x != w)):
                return holds_one(m.group(2))
    if head in ("grep", "egrep", "rg"):
        told = [w for w in words[1:] if not w.startswith("-")]
        name = _name_in(told[0]) if told else None
        plain = not any(re.fullmatch(r"-[A-Za-z]*[nrRH][A-Za-z]*|--(?:line-number|recursive|with-filename)", w) for w in words[1:]) and len(told) < 3 and head != "rg"
        for nxt in after if name else ():
            if nxt.sep not in ("|", "|&"):
                break
            if _words(nxt.text) and _cut_to_the_value(_words(nxt.text), plain):
                return name
    if head in ("echo", "printf", "cat", "tee", "print") or re.search(r"<<<", seg.text):
        said = re.sub(r"(?<!\\)'[^']*'", "", seg.text) if not re.search(r"\"[^\"]*'[^\"]*\"", seg.text) else seg.text
        if head not in ("cat", "tee") and "<<<" not in seg.text or head in SHOWS and "<<<" in seg.text or seg.body:
            for v in _variables(pointed(re.sub(r"\\[$`]", "  ", said + ("\n" + seg.body if head in ("cat", "tee") else "")))):
                name, op = v.group("a") or v.group("b"), v.group("op") or ""
                if op[:2] == ":+" or op[:1] == "+" or v.group(0).startswith("${#"):
                    continue
                if name in tainted or name not in own and name not in ("PWD", "OLDPWD") and _secret(name):
                    return tainted.get(name, name)
            hit = next((of(n) for n in marks if of(n)), None)
            if hit:
                return hit
    hit = _one_value(words)
    if hit:
        return hit
    for more in _inside(words):
        hit = _fetched(back(more), depth + 1, dict(tainted), held, set(own)) if isinstance(more, str) else _one_value(more)
        if hit:
            return hit
    return None


# ---------------------------------------------------------------- rule D

# tools whose input reaches nobody: they read, or they steer this session. Every other tool, a new one included, is taken to send what it is given.
STAYS_HERE = {"Read", "Grep", "Glob", "LS", "LSP", "ToolSearch", "TaskStop", "TaskGet", "TaskList", "TaskOutput", "BashOutput", "KillShell", "KillBash", "EnterPlanMode", "EnterWorktree",
              "ExitWorktree", "ListAgents", "NotebookRead", "ListMcpResourcesTool", "ReadMcpResourceTool", "McpTaskCheck", "CronList", "CronDelete"}
COMMANDS = {"Bash", "Monitor"}
SENDS_FILES = re.compile(r"(?i)send\w*file|artifact|saveplugin|upload|attach")
WRITES = re.compile(r"(?:^|_)(?:create|update|add|post|send|write|edit|set|put|insert|upload|comment|reply|draft|append|save|publish|submit|replace|modify|change|patch|merge|move|copy|rename|import|share|forward|commit|push|assign|invite|delete|remove|execute|run)(?:_|$)", re.I)
ONLY_READS = re.compile(r"(?:^|_)(?:get|list|search|read|fetch|find|query|view|show|download|authenticate|complete)(?:_|$)", re.I)
SENDERS = {"gh", "curl", "wget", "http", "https", "xh", "lane.sh", "lane_send.sh", "lane_note.py", "deck_write.py", "deck_write.sh", "deck_board.py", "talk_post.py", "gmail_api.py",
           "alert_issues.py", "tmux", "mail", "sendmail", "ntfy"}
BODY_FILE = re.compile(r"^(?P<opt>--(?:body-file|field|file|notes-file|input|data|data-binary|data-raw|data-urlencode|json|message-file|text-file|post-file|upload-file)(?![\w-])=?|-[FdT])(?P<rest>.*)$", re.S)
OWN_FILE = {"gh", "git", "deck_write.py", "talk_post.py", "gmail_api.py", "lane_note.py"}          # their -F FILE names a file; curl's -F and -d take @FILE
PRINTS_FILES = {"cat", "head", "tail", "sed", "grep", "egrep", "fgrep", "rg", "ugrep", "awk", "jq", "tac", "nl", "sort", "tr", "cut", "envsubst"}


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


class CannotRead(ValueError):
    """A file that a command sends and that this hook cannot look into."""


class CannotTell(ValueError):
    """A file that a command cuts up and that this hook cannot look into."""


def _filled(text, given):
    """text with the variables that this command line gives a plain value filled in."""
    return VAR.sub(lambda m: given.get(m.group("a") or m.group("b"), m.group(0)) if not m.group("op") else m.group(0), text)


class OfSettings(str):
    """The text of a file that holds settings and no prose or code: an ordinary word beside a secret's name is a password there."""


def _is_data(path):
    import settings_names as sn
    return bool(not sn.NO_SETTINGS.fullmatch(os.path.basename(path)) and DATA_FILE.search(path))


def _sent_file(name, folders, segs=()):
    """The text of a file a command sends. folders: where the command may run; segs: the commands that run before it.
    A file that is not found, or that one of those commands changes, refuses the call, for nobody could say what it holds."""
    import settings_names as sn
    given, made, more, changed = _files_before(segs)
    path = _filled(name, given)
    short = os.path.basename(os.path.normpath(path))
    paths, lost = sn._places(path, folders)
    if path in made:
        k, body = made[path]
        if lost and not path.startswith(("/", "~")) and any(os.path.basename((_words(s.text) or [""])[0]) in ("cd", "pushd", "popd") for s in segs[k + 1:]):
            raise CannotRead(short[:80])                    # cat > a.md; cd "$X"; gh -F a.md is another a.md
        old = [_read(p, None) for p in paths if os.path.isfile(p)]             # false && cat > a.md <<EOF leaves the old one
        return "\n".join([_as_lines(x) for x in old] + list(_text_in(body, segs[:k], [folders] * (k + 1))))
    if changed(path) or "$" in os.path.expandvars(path):
        raise CannotRead(short[:80])
    there = [p for p in paths if os.path.isfile(p)]
    if lost or not there and path not in more:
        raise CannotRead(short[:80])
    return (OfSettings if any(_is_data(p) for p in there) else str)("\n".join(_as_lines(_read(p, None)) for p in there))


def _text_in(text, segs, places):
    """What the shell puts into text for its variables and its $( ... ): the values that the commands before it give, and the files that a cat in there prints."""
    text = re.sub(r"\\[$`]", "  ", text)
    for j, value in _given_before(text, segs):
        yield value
        for sub in _substitutions(value)[1]:
            yield from _files_shown(sub, places[j], segs[:j])
    for sub in _substitutions(text)[1]:
        yield from _files_shown(sub, places[len(segs)], segs)


def _heredoc_targets(seg, given):
    """[(file, True for >> and tee -a)] that cat > FILE <<EOF or tee FILE <<EOF writes, when the heredoc is all it reads."""
    words = _words(seg.text)
    head = os.path.basename(words[0]) if words else ""
    if not seg.body or seg.sep in ("|", "|&") or head not in ("cat", "tee") or re.search(r"(?<!<)<(?!<)", _arrows(seg.text)):
        return []
    text = _arrows(re.sub(r"\s?2>(?:&1|[ \t]*/dev/null)", " ", seg.text))
    to = [(m.group("f"), m.group("op") == ">>") for m in re.finditer(r"(?<![0-9<=-])(?P<op>>{1,2})\|?[ \t]*(?P<f>[^\s<>|;&()]+)", text)]
    rest = [w for w in _words(re.sub(r"<<-?[ \t]*\S+", " ", re.sub(r"(?<![0-9<=-])>{1,2}\|?[ \t]*[^\s<>|;&()]+", " ", text)))[1:]]
    if head == "tee":
        to += [(w, any(re.fullmatch(r"-\w*a\w*|--append", x) for x in rest)) for w in rest if not w.startswith("-")]
    elif any(w != "-" for w in rest):
        return []                       # cat other.md - > FILE <<EOF
    return [(_filled(f.strip("\"'"), given), more) for f, more in to]


def _files_before(segs):
    """What the commands before a send do to files: (the variables they set, the files whose whole text stands in the command itself, the files it is added to,
    a test for any other file they may change)."""
    given, made, more, writers = {}, {}, set(), []
    flow = _given_flow(segs, given)
    for k, seg in enumerate(segs):
        if k:
            flow.after(segs[k - 1])
        _set_here(seg, given)
        targets = _heredoc_targets(seg, given)
        for name in [n for n in set(made) | more if n not in dict(targets) and _changed_before(n, [(seg, given)])]:
            made.pop(name, None)
            more.discard(name)
        for name, adds in targets:
            body = "" if QUOTED_HEREDOC.search(seg.text) else seg.body
            if not adds or name in made:
                made[name] = (k, body if not adds else made[name][1] + "\n" + body)
            else:
                more.add(name)
        if not targets:
            writers.append((seg, dict(given)))
    if segs:
        flow.after(segs[-1])
    return given, made, more, lambda name: _changed_before(name, writers)


LEAVES_ALONE = PRINTS_FILES | {"ls", "wc", "test", "[", "[[", "stat", "file", "echo", "printf", "git", "gh", "curl", "diff", "cmp", "sha256sum", "md5sum", "realpath", "basename", "dirname", "less"} - {"tr"}


def _changed_before(name, before):
    """One of these commands may write to the file of this name: it says the name and is not one that only looks at files, or it writes to a file whose name
    is in a variable that nobody here can fill in. before: [(command, the variables set by then)]."""
    short = os.path.basename(os.path.normpath(name))
    for seg, given in before:
        whole, text = _filled(seg.whole, given), _filled(seg.text, given)
        words = [w for w in _words(text) if w not in ("!", "if", "then", "do", "while", "until", "else", "elif", "{", "(")]
        head = os.path.basename(words[0]) if words else ""
        to = [m.group("to").strip("\"'") for m in TO_FILE.finditer(_arrows(text))] + (words[1:] if head in ("tee", "cp", "mv", "install", "ln", "rsync") else [])
        if any("$" in os.path.expandvars(os.path.basename(w)) and not w.startswith("-") for w in to):
            return True
        if short not in whole or _gives(seg.text) and " " not in seg.text.strip():
            continue
        if words and (head not in LEAVES_ALONE or head == "sed" and re.search(r"\s-\w*i|\s--in-place", text)):
            return True
        if any(short in part for part in re.split(r">{1,2}\|?", _arrows(text))[1:]):
            return True
    return False


def _set_here(seg, given, text=None):
    """NAME=/a/plain/path in this command goes into given; a value that cannot be read takes the name out."""
    m = _gives(seg.text if text is None else text)
    if m:
        before = given.get(m.group("name"))
        v = _filled(m.group("val").strip().strip("\"'"), given)
        if re.fullmatch(r"\$\(\s*mktemp\b[^;|&()`]*\)|`\s*mktemp\b[^;|&()`]*`", v):
            v = "/tmp/mktemp-of-" + m.group("name")
        given[m.group("name")] = v if not re.search(r"[`\s\x01]|\$\(", v) and (seg.sure or v == before or before is None and m.group("name") not in os.environ) else "$" + m.group("name")
    else:
        m = re.match(r"\s*(?:for|read)\s+(?:-\w+\s+)*(?P<names>\w+)", seg.text)
        if m:
            given[m.group("names")] = "$" + m.group("names")


def _operands(words):
    """The files that cat, sed, grep, jq and the like read: not their options, and not the pattern or the script that comes first."""
    import settings_names as sn
    head, words = os.path.basename(words[0]), [w for w in words if not re.match(r"\d?[<>]", w)]
    if head in sn._GREP_ARGS or head == "ugrep":
        return [x for w in sn._grep_words(["grep"] + words[1:] if head == "ugrep" else words)[0][1:] if not w.startswith("-") for x in sn._braces(w)]
    takes = {"head": "nc", "tail": "nc", "cut": "dfcb", "sort": "kto", "nl": "bdfhilnsvw", "sed": "ef", "awk": "Fvf", "jq": "fL"}.get(head, "")
    out, i, script = [], 1, head not in ("sed", "awk", "jq", "tr", "envsubst")
    while i < len(words):
        w = words[i]
        if w == "--":
            out += words[i + 1:]
            break
        if head == "jq" and w in ("--arg", "--argjson", "--slurpfile", "--rawfile"):
            out += words[i + 2:i + 3] if w in ("--slurpfile", "--rawfile") else []
            i += 2
        elif w.startswith("-") and len(w) > 1:
            at = next((n for n, c in enumerate(w) if n and c in takes), 0) if w[1] != "-" else 0      # the first letter that takes a value: the rest of the word is that value
            if at:
                script = script or w[at] in "ef" and head in ("sed", "awk", "jq")
                i += at == len(w) - 1
            elif w.startswith(("--expression", "--file")):
                script = True
                i += "=" not in w
        elif w != "-":
            out.append(w)
        i += 1
    return [] if head in ("tr", "envsubst") else [x for w in (out if script else out[1:]) for x in sn._braces(w)]        # {a,b}.env is two files


def _files_shown(command, folders, before=()):
    """The texts of the files that a command such as cat FILE prints, for what it prints is sent. before: the commands that run first."""
    import settings_names as sn
    segs = _parsed(command)[0]
    ways = [sn._folders(segs, f) for f in folders]
    for k, seg in enumerate(segs):
        words = _words(seg.text)
        places, earlier = tuple(dict.fromkeys(p for way in ways for p in way[k])), list(before) + segs[:k]
        m = re.match(r"\s*<\s*(?P<f>[^\s<>|;&()]+)\s*$", seg.text)
        if m:                           # $(<FILE)
            yield _sent_file(m.group("f").strip("\"'"), places, earlier)
        elif words and os.path.basename(words[0]) in PRINTS_FILES and not _to_a_file(seg.text):
            below = _found_below(segs, k, places)
            yield from (t for _, t in below or ())
            for w in _operands(words) if below is None else ():
                if not w.startswith("/dev/") and "\n" not in w and len(w) < 1000:
                    yield _sent_file(w, places, earlier)
            for m in re.finditer(r"(?<!<)<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", _arrows(QUOTED.sub(lambda q: q.group(0).replace("<", " "), seg.text))):
                if not m.group("f").strip("\"'").startswith("/dev/"):
                    yield _sent_file(m.group("f").strip("\"'"), places, earlier)


def _found_below(segs, k, places):
    """[(file, its lines that are found)] of a search that goes through folders (grep -rh X ., git grep X), and None for any other command."""
    import settings_names as sn
    words = _words(_ungrouped(segs[k].text))
    if not words or os.path.basename(words[0]) not in sn._GREP_ARGS or not sn._recursive(os.path.basename(words[0]), words):
        return None
    if not sn._grep_words(words)[1]:
        return []                       # names or numbers, and no line
    out = []
    for f in _files_named(segs, k, places):
        text = _as_lines(_read(f, None))
        if len(text) > MOST:
            raise CannotTell("%s is too long" % os.path.basename(f)[:80])
        left = _what_is_left(words, text)
        out.append((f, (OfSettings if _is_data(f) else str)(text if left is None else left)))
    return out


ENCODES = {"base64", "base32", "xxd", "od", "hexdump", "hd", "rev", "uuencode"}
AT_MOST = 150_000                                   # of the start and of the end of each file that a command cuts up, this much is read


def _drops_the_names(words):
    """This command prints pieces of its lines without what stands in front of them, or prints them in another writing: nothing could tell afterwards
    that a piece is a password."""
    head, line = os.path.basename(words[0]), " ".join(words[1:])
    if head in ENCODES:
        back = {"base64": r"-\w*[dD]\w*|--decode", "base32": r"-\w*[dD]\w*|--decode", "xxd": r"-\w*r\w*|-revert"}.get(head)
        return not (back and re.search(r"(?:^|\s)(?:%s)(?:\s|$)" % back, line))
    if head == "cut":
        ranges = _cut(words[1:], None)
        return not ranges or ranges[0][0] != 1 or any(b[0] > a[1] + 1 for a, b in zip(ranges, ranges[1:]))      # cut -c1-200 and -f1 keep the front of each line, and the name with it
    if head in ("awk", "gawk", "mawk"):
        if re.search(r"\$\d+\s*=(?!=)|\bg?sub\s*\(", line):
            return True
        ends = [m.group(1) or m.group(2) or "" for w in words[1:] for m in ([re.match(r"(?:-\w*v|--assign=)?RS=()(.*)", w, re.S)] if re.match(r"(?:-\w*v|--assign=)?RS=", w) else re.finditer(r"\bRS\s*=(?!=)\s*(?:\"([^\"]*)\"\s*(?=[;}\n]|$)|([^;}\n]*))", w))]
        if not all(re.fullmatch(r"(?:\\r\??)?(?:\\n)*\+?|\\0", e) for e in ends):
            return True                 # a line ends at another sign: the name on one, the value on the next
        return bool(re.search(r"print[^;}]*\$(?:[2-9]|\(?NF)|substr\(", line) and not re.search(r"print[^;}$]*\$[01]\b(?!\s*,\s*\d)", line))        # $1 first: the name stands in front
    if head in ("sed", "perl"):
        return bool(_sed_scripts(words))
    if head == "xargs":
        return bool(re.search(r"(?:^|\s)-(?:n|L)?\s*[12]\b", line))
    if head == "tr":
        return len(words) > 2 and bool(re.search(r"\n|\\n|\\0?12", words[-1])) and not re.search(r"(?:^|\s)-\w*d", line)
    if head == "tail":
        return bool(re.search(r"(?:^|\s)(?:-c|--bytes)", line))
    if head == "fold":
        return bool(re.search(r"-(?:\w*w|-width[ =])?\s*\d{1,2}(?:\s|$)", line))
    if head == "dd":
        return bool(re.search(r"\b(?:skip|iseek)=", line))
    if head in ("grep", "egrep", "rg", "ugrep"):
        return any(re.fullmatch(r"-[A-Za-z]*o[A-Za-z]*|--only-matching", w) for w in words[1:])
    return False


def _ranges(text):
    """2- or 1,3-5 of cut: [(first, last)], counted from 1."""
    out = []
    for part in text.split(","):
        m = re.fullmatch(r"(\d*)(-?)(\d*)", part)
        if not m or not part.strip("-"):
            return None
        first = int(m.group(1) or 1)
        out.append((first, int(m.group(3)) if m.group(3) else 10 ** 9 if m.group(2) else first))
    return out


def _sed_scripts(words):
    """The words of a sed or perl that are its script and hold an s command."""
    given = [words[i + 1] for i, w in enumerate(words[:-1]) if re.fullmatch(r"-[A-Za-z]*e|--expression", w)] + [w.split("=", 1)[1] for w in words if w.startswith("--expression=")]
    return [w for w in given or [w for w in words[1:] if not w.startswith("-")][:1] if SED.search(w) or re.match(r"(?:[\d,$]*|/[^/]*/)\s*[{]?\s*s[^\w\s\\]", w)]


def _extended(pattern):
    """A basic pattern (grep, sed) as an extended one: \\( is a group there and ( a bracket, and ^ and $ are signs like any other in the middle."""
    out, start = "", True
    parts = re.findall(r"\\.|\[\^?\]?[^\]]*\]|.", pattern, re.S)
    for k, x in enumerate(parts):
        after = parts[k + 1] if k + 1 < len(parts) else None
        if x[0] == "\\" and len(x) == 2 and x[1] in "(){}|+?":
            out += x[1]
        elif x in "(){}|+?" or x == "^" and not start or x == "$" and after not in (None, "\\)", "\\|"):
            out += "\\" + x
        else:
            out += x
        start = x in ("\\(", "\\|")
    return out


def _for_python(pattern, kind, pieces=False):
    """This extended pattern as Python has to write it to find the same, None when that is not sure. kind: posix (grep, sed), rg or perl (grep -P).
    pieces: what it finds is printed alone (-o). POSIX then takes the longest of the ways to match, and Python the first."""
    if "\n" in pattern or re.search(r"\[[:.=]", pattern):
        return None
    if kind == "perl":
        return pattern
    out, before = "", ""
    for x in re.findall(r"\\.|\[\^?\]?[^\]]*\]|\{[\d,]+\}|.", pattern, re.S):
        if x in (r"\<", r"\>"):
            x = r"\b(?=\w)" if x == r"\<" else r"\b(?<=\w)"
        elif kind == "rg":
            if x[0] == "[" and re.search(r"&&|--|~~|.\[", x):
                return None
        elif x[0] == "[" and len(x) > 1:
            if kind == "sed" and re.search(r"\\[a-z]", x):
                return None
            x = x.replace("\\", "\\\\")         # no escape there
        elif x[0] == "\\":
            if not re.fullmatch(r"\\(?:[wWbBsS1-9]|[^\w\s`'])", x) and not (kind == "sed" and x in (r"\n", r"\t", r"\r")):
                return None
        elif (x in "*+?" or re.fullmatch(r"\{[\d,]+\}", x)) and (re.fullmatch(r"[*+?(|]|\{[\d,]+\}|", before) or pieces and before == ")") or pieces and x == "|":
            return None
        before = x
        out += x
    return out


def _sed(words, lines):
    """What is left of the lines after a sed that holds only s commands. None: cannot tell."""
    one = re.compile(SED.pattern + r"(?P<how>\w*)", re.S)
    flags = [w for w in words[1:] if re.fullmatch(r"-[A-Za-z]+", w)]
    scripts = _sed_scripts(words)
    if len(scripts) != 1 or len(_sed_given(words)) != 1 or any(set(w[1:]) - set("nErse") for w in flags) or any(w.startswith("--") and not w.startswith("--expression") for w in words[1:]) \
            or re.sub(r"[;\s]", "", one.sub("", scripts[0])):
        return None
    quiet, extended = any("n" in w for w in flags), any(set("Er") & set(w[1:]) for w in flags)
    if quiet and len(one.findall(scripts[0])) > 1:
        return None
    out = lines
    for m in one.finditer(scripts[0]):
        old, new, how = m.group("old"), m.group("new"), m.group("how")
        old = _for_python(old if extended else _extended(old), "sed")
        if old is None or set(how) - set("gpI") or "p" in how and not quiet:         # s///p without -n prints a line twice
            return None
        if any("\n" in x for x in out) or re.search(r"\\(?:[^\W\d_tnr]|\n)|(?<!\\)\n", new) or m.group("d") == "|" and "\\|" in m.group("old"):          # \n, \x3d, \L and the like
            return None
        put = lambda x, new=new: re.sub(r"\\(\d)|\\(\D)|&", lambda y: {"t": "\t", "n": "\n", "r": "\r"}.get(y.group(2), y.group(2)) if y.group(2) else x.group(int(y.group(1) or 0)) or "", new)
        try:
            by = re.compile(old, re.I if "I" in how else 0)
            done = [by.subn(put, x, count=0 if "g" in how else 1) for x in out]
        except (re.error, IndexError):
            return None
        out = [x for x, n in done if n] if quiet and "p" in how else [] if quiet else [x for x, _ in done]
    return _joined(out)


def _joined(lines):
    """These lines as a program prints them, the last one ended like the others: what stands after it is not one more line."""
    return "".join(x + "\n" for x in lines)


ADDRESS = r"(?:\d+~\d+|[+~]?\d+|\$|/(?:\\.|\[\^?\]?[^\]]*\]|[^/\\\[])*/[IM]*)"
ONLY_LINES = re.compile(r"(?:[;\s{}]|(?:%s(?:\s*,\s*%s)?\s*!?\s*)?(?:[pd](?=[;\s}]|$)|[qQ]\s*\d*(?=[;\s}]|$)|\{))*" % (ADDRESS, ADDRESS))


def _in_place(words):
    """sed -i, and nothing in it that writes elsewhere as well (w /dev/stdout) or runs a command."""
    return os.path.basename(words[0]) == "sed" and any(re.match(r"-[nEruszb]*i|--in-place", w) for w in words[1:]) \
        and all(re.fullmatch(r"-[nEruszb]*(?:e|i.*)?|--(?:in-place(?:=.*)?|expression(?:=.*)?|quiet|silent|regexp-extended|separate|posix)?", w, re.S) for w in words[1:] if w.startswith("-")) \
        and all(_only_changes(w) for w in _sed_given(words))


_AT = r"(?:\d+(?:~\d+)?|\$|/(?:\\.|[^/\\\n])*/I?)"
SAFE_SED = re.compile(r"(?:%s(?:,(?:\+\d+|%s))?\s*!?[\s{]*)?(?:s(?P<d>[^\w\s\\])(?:\\.|(?!(?P=d))[^\\])*(?P=d)(?:\\.|(?!(?P=d))[^\\])*(?P=d)[gpIiMm\d]*|[dDpPqgGhHxnN=])(?=[ \t\r]*(?:[;}\n]|$))" % (_AT, _AT), re.S)


def _only_changes(script):
    """Every command of this sed is one that neither writes to another file nor runs anything (w, e). What is not known is not one of them."""
    at = 0
    while True:                         # one command at a time: a pattern for all of them at once can take minutes
        at = re.compile(r"[\s;{}]*").match(script, at).end()
        if at == len(script):
            return True
        one = SAFE_SED.match(script, at)
        if not one:
            return False
        at = one.end()


def _sed_given(words):
    """The words of a sed that hold its script."""
    given = [words[i + 1] for i, w in enumerate(words[:-1]) if re.fullmatch(r"-[A-Za-z]*e|--expression", w)] + [w.split("=", 1)[1] for w in words if w.startswith("--expression=")]
    return given or [w for w in words[1:] if not w.startswith("-")][:1]


QUIET = {"ls", "wc", "cd", "rm", "mkdir", "touch", "chmod", "stat", "file", "test", "[", "true", "sleep", "echo", "printf", "export", "exit", "set", "for"}
GIT_COUNTS = r"--(?:stat|numstat|shortstat|name-only|name-status|quiet)"
GIT_QUIET = {                           # the options with which each of these prints nothing of a file
    "add": r"-[Auf]+|--all", "rm": r"-[rfq]+|--cached", "restore": r"--staged|-q", "checkout": r"-[qbB]|--detach", "switch": r"-[qcC]|--detach",
    "branch": r"-[arDdmM]|--show-current", "fetch": r"-q|--all|--prune", "pull": r"-q|--ff-only|--rebase", "push": r"-[uq]|--set-upstream", "rev-parse": r"--[a-z-]+",
    "status": r"-[sb]+|--short|--porcelain|--branch", "commit": r"-[aqsm]+|--amend|--no-edit|--allow-empty",
    "stash": r"-[um]|--include-untracked", "remote": r"-v",
    "log": GIT_COUNTS + r"|--oneline|--all|-n?\d+|-n", "diff": GIT_COUNTS + r"|--cached|--staged"}


def _git_quiet(words):
    """This git command is known to print nothing of what stands in a file."""
    k = 1
    while words[k:k + 1] in (["-C"], ["--no-pager"]):
        k += 2 if words[k] == "-C" else 1
    sub, rest = "".join(words[k:k + 1]), words[k + 1:]
    if sub == "commit" and any(a == "-F" and b == "-" for a, b in zip(rest, rest[1:])):
        rest.remove("-F")               # its message comes from the pipe, not from a file
    options = [w for w in rest if w.startswith("-") and w != "--"]
    return sub in GIT_QUIET and all(re.fullmatch(GIT_QUIET[sub], w) for w in options) and (sub != "diff" or any(re.fullmatch(GIT_COUNTS, w) for w in options))


def _without_env_file(words):
    """docker compose reads its --env-file and, with these commands, prints nothing of it: the words without it. Any other command keeps all its words."""
    k = 1 if os.path.basename(words[0]) == "docker-compose" else 2 if [os.path.basename(words[0])] + words[1:2] == ["docker", "compose"] else 0
    kept = words[:k]
    while k and k < len(words):
        w = words[k]
        if not w.startswith("-"):
            return kept + words[k:] if w in ("up", "down", "build", "pull", "ps", "restart", "stop", "start") else words
        two = w in ("-f", "--file", "-p", "--project-name", "--env-file", "--profile", "--project-directory", "--ansi", "--progress", "--parallel")
        if not re.match(r"--env-file(?:=|$)", w):
            kept += words[k:k + 1 + two]
        k += 1 + two
    return words


def _read_again(path, later):
    """One of these commands may print the file at path: it names it, or a folder, a wildcard that fits it or a variable that may hold its name. Only a few
    are known not to print."""
    import fnmatch
    import itertools
    import settings_names as sn
    name = os.path.basename(path)
    fits = lambda w: w == name or re.search(r"[$`\x01]|\{[^{}]*(?:,|\.\.)", w) or re.search(r"[*?\[]", w) and fnmatch.fnmatch(name, w)
    for seg in later:
        words = list(itertools.dropwhile(lambda w: re.match(r"\w+=", w), _words(_ungrouped(seg.text))))
        words = _unwrapped(words)
        if re.match(r"\s*(?:\w+=\S*\s+)*(?:\S*/)?(?:%s)\s" % "|".join(sorted(WRAPS)), _ungrouped(seg.text)) and "git" in words[1:]:
            return True                 # timeout -s KILL 9 git diff: git runs, and with which options is not clear
        kept = _without_env_file(words) if words else words
        text, words = (seg.text, words) if kept == words else (" ".join(kept), kept)
        head = os.path.basename(words[0]) if words else ""
        if not words or head in QUIET and not re.search(r"<", text) or _in_place(words):
            continue
        if head == "git":
            if not _git_quiet(words):
                return True
        elif re.fullmatch(r"python[\d.]*", head) and (words[1:3] in (["-m", "unittest"], ["-m", "pytest"]) or len(words) > 1 and not words[1].startswith("-") and not any(name in w or fits(os.path.basename(w)) for w in words[2:])):
            continue                    # it runs the file
        elif name in text or head in WRAPS or head == "eval" or re.fullmatch(r"(?:ba|da|z|k)?sh", head) and any(re.match(r"-\w*c", w) for w in words[1:]) or head in sn._GREP_ARGS and sn._recursive(head, words) or any(fits(os.path.basename(w)) for w in words):
            return True
    return False


def _sed_picks_lines(words):
    """A sed that prints some of its lines and changes none: 1,20p, /X/d, 5q."""
    given, rest, bare = [], list(words[1:]), []
    while rest:
        w = rest.pop(0)
        if re.fullmatch(r"-[nsuEr]*e|--expression", w):
            given.append(rest.pop(0) if rest else "")
        elif w.startswith("--expression="):
            given.append(w.split("=", 1)[1])
        elif w.startswith("-") and len(w) > 1:
            if not re.fullmatch(r"-[nsuEr]+|--(?:quiet|silent|separate|unbuffered|regexp-extended|posix)", w):
                return False
        else:
            bare.append(w)
    given = given or bare[:1]
    return bool(given) and all(ONLY_LINES.fullmatch(x) for x in given)


def _awk(words, lines):
    """(what an awk of one print leaves, whether each line of it stands as awk prints it), or None. A print of all of the line: None."""
    line = " ".join(words[1:])
    m = re.fullmatch(r"(?:-F\s*(?P<d>\S+)\s+)?(?P<if>[^{}]*)\{\s*print(?P<what>\s[^{};]*);?\s*\}(?P<files>\s+[^{}]*)?", line, re.S)
    fields = re.findall(r"\$(\w+|\W)", m.group("what")) if m else []
    if not fields or any(not re.fullmatch(r"[1-9]\d*|NF", f) for f in fields) or re.search(r"(?<![=!<>])=(?!=)|sub\s*\(|getline|-v|^-", m.group("if")):
        return None
    d = (m.group("d") or "").replace("\\t", "\t") or None
    if d == "t":                        # a tab to some, the letter to others
        return None
    if d and len(d) > 1:
        plain = re.fullmatch(r"\(?(?:\\?[^\w\s]|\w|\[[^\]]*\])(?:\|(?:\\?[^\w\s]|\w|\[[^\]]*\]))*\)?", d)           # =|: finds the same whichever way is tried first
        d = None if re.search(r"\\[\w<>`']|\[[:.=]", d) else _for_python(d, "posix", not plain)
        if d is None:
            return None
    try:
        by = re.compile(d) if d and len(d) > 1 else None
    except re.error:
        return None
    what = re.findall(r"\$(?:NF|\d+)|\"(?:[^\"\\]|\\[t\"\\])*\"|,|\S", m.group("what"))
    exact = all(re.match(r"\$|\".|,", x) for x in what) 
    if re.search(r"\w=", m.group("files") or ""):
        return None                     # FS== FILE
    out = []
    for x in lines:
        if d is None:
            f = re.findall(r"[^ \t]+", x)
        elif by is None:
            f = x.split(d)
        else:
            f, at = [], 0
            for hit in by.finditer(x):
                if hit.end() > hit.start():
                    f.append(x[at:hit.start()])
                    at = hit.end()
            f.append(x[at:])
        value = lambda name: (f[-1] if f else "") if name == "NF" else f[int(name) - 1] if int(name) <= len(f) else ""
        if exact:
            out.append("".join(" " if w == "," else value(w[1:]) if w[0] == "$" else w[1:-1].replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\") for w in what))
        else:
            out += [value(name) for name in fields]
    return _joined(out), exact


def _cut(words, lines):
    """What cut leaves of the lines; without lines, which columns it keeps. None: an option that is not known here."""
    kind = ranges = None
    apart, between, only, rest = "\t", None, False, list(words)
    while rest:
        w = rest.pop(0)
        long = re.fullmatch(r"--(bytes|characters|fields|delimiter|output-delimiter)(?:=(.*))?", w, re.S)
        if long:
            what, value = long.group(1), long.group(2) if long.group(2) is not None else rest.pop(0) if rest else ""
        elif w == "--only-delimited":
            only = True
            continue
        elif w.startswith("--") and w != "--":
            return None
        elif w.startswith("-") and len(w) > 1 and w != "--":
            m = re.match(r"-([sn]*)([bcfd]?)(.*)", w, re.S)
            only = only or "s" in m.group(1)
            if not m.group(2):
                if m.group(3):
                    return None
                continue
            what, value = {"b": "bytes", "c": "characters", "f": "fields", "d": "delimiter"}[m.group(2)], m.group(3) or (rest.pop(0) if rest else "")
        else:
            continue
        if what == "delimiter":
            apart = value.lstrip("$") if value.startswith("$") else value
            apart = "\t" if apart == "\\t" else apart
        elif what == "output-delimiter":
            between = value
        else:
            kind, ranges = what, _ranges(value)
    if not ranges or not apart:
        return None
    if lines is None:
        return sorted(ranges)
    if kind != "fields":
        merged = []
        for a, b in sorted(ranges):
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(b, merged[-1][1])
            else:
                merged.append([a, b])
        raw = [x.encode("utf-8", "replace") for x in lines]                 # cut -c counts bytes too
        return _joined("".join(x[a - 1:b].decode("utf-8", "ignore") for a, b in merged) for x in raw)
    between = apart if between is None else between
    return _joined(between.join(y for n, y in enumerate(x.split(apart), 1) if any(a <= n <= b for a, b in ranges)) if apart in x else x for x in lines if apart in x or not only)


SIZES = {"": 1, "b": 512, "k": 1024, "kB": 1000, "K": 1024, "KiB": 1024, "KB": 1000, "M": 1 << 20, "MB": 10 ** 6, "MiB": 1 << 20, "G": 1 << 30, "GB": 10 ** 9, "GiB": 1 << 30}


def _how_much(words):
    """(n for lines or c for bytes, the sign, the number) that this head or tail asks for; None when that is not plain."""
    unit, amount, rest = "n", "10", list(words[1:])
    while rest:
        w = rest.pop(0)
        long, short = re.fullmatch(r"--(lines|bytes)(?:=(.*))?", w), re.fullmatch(r"-([qvfF]*)([nc])(.*)", w)
        if long:
            unit, amount = "n" if long.group(1) == "lines" else "c", long.group(2) if long.group(2) is not None else rest.pop(0) if rest else ""
        elif short:
            unit, amount = short.group(2), short.group(3) or (rest.pop(0) if rest else "")
        elif re.fullmatch(r"[-+]\d+[a-zA-Z]*", w):
            m = re.fullmatch(r"([-+])(\d+)([bkm]?)(c?)[lqvf]*", w)
            if not m or m.group(3):
                return None
            unit, amount = "c" if m.group(4) else "n", (m.group(1) if m.group(1) == "+" else "") + m.group(2)
        elif w.startswith("-") and w != "-" and not re.fullmatch(r"-[qvfF]+|--(?:quiet|silent|verbose|follow(?:=\w+)?|retry)", w):
            return None
    m = re.fullmatch(r"([-+]?)(\d+)([A-Za-z]*)", amount)
    return (unit, m.group(1), int(m.group(2)) * SIZES[m.group(3)]) if m and m.group(3) in SIZES else None


WHOLE, LINES, LOST = 0, 1, 2
LINE_BY_LINE = {"cut", "grep", "egrep", "rg", "ugrep", "sed"}
STILL_LINES = re.compile(r"-[ivwxEPFhsaABCme\d]+|--(?:invert-match|ignore-case|word-regexp|line-regexp|no-filename|text|color(?:=\w+)?|(?:after-|before-)?context(?:=\d+)?|max-count(?:=\d+)?)")


def _lines(text):
    """The lines of a text; a line break at its end begins no other one."""
    lines = text.split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _awk_condition(words):
    """What stands in front of { print } in an awk of one print, and decides which lines it prints."""
    m = re.match(r"(?:-F\s*\S+\s+)?([^{}]*)\{", " ".join(words[1:]))
    return m.group(1) if m else "?"


def _reads_several(words):
    """This command prints more than one file, or may: cat a b, cat a -, cat *.env, cat $F, grep -r X . What it prints of one of them stands anywhere in the stream."""
    import settings_names as sn
    head = os.path.basename(words[0])
    if head == "tee":
        return False                    # those are the files it writes
    if head in sn._GREP_ARGS and sn._recursive(head, words):
        return True
    named = _operands(words)
    return len(named) + ("-" in words[1:]) > 1 or any(re.search(r"[*?\[{$`\x01]", w) for w in named)


def _next(words, text, state=WHOLE, pieces=False):
    """(what this command of a pipe leaves of the text, None when it cannot be told; what is known after it). WHOLE: just this text comes out. LINES: some
    of its lines, in some order, so only what works on each line for itself can be worked out after it. LOST: nothing can."""
    several = _reads_several(words)
    if several and os.path.basename(words[0]) == "sed" and not any(re.fullmatch(r"-[nEr]*s[nEre]*|--separate", w) for w in words[1:]):
        state = max(state, LINES)       # it counts its lines through all of the files; head and tail begin again with each
    left, state = _after(words, text, state, pieces)
    return left, max(state, LINES) if several else state


def _after(words, text, state, pieces):
    head = os.path.basename(words[0])
    if head == "cat" and all(re.fullmatch(r"-u+", w) for w in words[1:] if w.startswith("-") and w != "-") \
            or head == "tee" and all(re.fullmatch(r"-[ai]+|--append|--ignore-interrupts", w) for w in words[1:] if w.startswith("-") and w != "-"):
        return text, state
    import settings_names as sn
    if head in sn._GREP_ARGS and not sn._grep_words(words)[1]:
        return "", WHOLE                # names of files or numbers, and no line
    if state == LOST:
        return None, LOST
    by_lines = head in ("head", "tail") and (_how_much(words) or "c")[0] == "n"
    if head == "sed" and _in_place(words):
        return "", WHOLE                # it writes into the file and prints nothing
    if head == "sed" and _sed_picks_lines(words):
        left = _what_is_left(words, text, pieces) if state == WHOLE else None
        return (text, LINES) if left is None else (left, state)
    if head in ("awk", "gawk", "mawk"):
        done = _awk(words, _lines(text))
        if done:                        # its condition is not looked at: any of these lines may be missing
            return done[0], LOST if not done[1] else max(state, LINES) if re.search(r"\S", _awk_condition(words)) else state
    elif state == WHOLE or head in LINE_BY_LINE:
        left = _what_is_left(words, text, pieces)
        if left is not None:
            flags = "".join(w[1:] for w in words[1:] if re.fullmatch(r"-[A-Za-z]+", w)) if head in sn._GREP_ARGS or head == "ugrep" else ""
            return left, LOST if "n" in flags and state != WHOLE or "H" in flags and not _operands(words) else state      # it puts a number or a name in front that is not known here
    options = [w for w in words[1:] if w.startswith("-") and len(w) > 1]
    if by_lines or head == "sort" and all(re.fullmatch(r"-[bdfghinMRrsuVkt\d,.]+", w) for w in options) or head in ("tac", "uniq") and not options \
            or head in ("grep", "egrep", "fgrep", "rg", "ugrep") and all(STILL_LINES.fullmatch(w) for w in options) \
            or head in ("awk", "gawk", "mawk") and not re.search(r"\{|sub\s*\(|(?<![=!<>])=(?!=)", " ".join(words[1:])):
        return None, LINES
    return None, LOST


def _what_is_left(words, text, pieces=False):
    """What this command of a pipe prints of text, for the few that are easy to tell. None: cannot tell. pieces: text is a long file without most of its middle."""
    head, lines = os.path.basename(words[0]), _lines(text)
    if head == "cut":
        return _cut(words[1:], lines)
    if head in ("head", "tail"):
        asked = _how_much(words)
        if not asked:
            return None
        unit, sign, n = asked
        if pieces:                      # its lines cannot be counted here: all of them, or none that is sure to keep its name
            return None if unit == "c" and head == "tail" else text
        whole = text.encode("utf-8", "replace") if unit == "c" else lines
        if head == "head":
            part = whole[:max(0, len(whole) - n)] if sign == "-" else whole[:n]
        else:
            part = whole[max(0, n - 1):] if sign == "+" else whole[max(0, len(whole) - n):]
        return part.decode("utf-8", "replace") if unit == "c" else _joined(part)
    if head == "sed":
        if len(words) in (3, 4) and words[1] == "-n" and re.fullmatch(r"[1-9]\d{0,8}(?:,[1-9]\d{0,8})?p", words[2]) and not words[-1].startswith("-") and not pieces and not _reads_several(words):
            first, _, last = words[2][:-1].partition(",")
            return _joined(lines[int(first) - 1:max(int(first), int(last or first))])
        return _sed(words, lines)
    if head in ("grep", "egrep", "rg", "ugrep"):
        import settings_names as sn
        flags = "".join(w[1:] for w in words[1:] if re.fullmatch(r"-[A-Za-z]+", w))
        kept = list(sn._grep_words(words)[0])
        pattern = next((w for w in words[1:] if w not in kept and not re.fullmatch(r"-[A-Za-z]+|--\S*", w)), "")
        extended = head != "grep" or "E" in flags or "P" in flags
        flags += "i" if head == "rg" and "S" in flags else ""
        if pattern and "F" not in flags and "\\K" not in pattern:
            pattern = _for_python(pattern if extended else _extended(pattern), "rg" if head == "rg" else "perl" if "P" in flags else "posix", "o" in flags)
        if set(flags) - set("oiNnIHSFv" if head == "rg" else "oiEPnhHasFrRv") or {"o", "v"} <= set(flags) or not pattern or "\n" in pattern or "\\K" in pattern or any(re.match(r"--(?!color|text|exclude-dir=)|-[ABCmef]", w) for w in words[1:]):
            return None
        try:
            found_by = re.compile(re.escape(pattern) if "F" in flags else pattern, re.I if "i" in flags else 0)
        except re.error:
            return None
        front = (lambda k: "%d:" % k) if "n" in flags else lambda k: ""
        if "o" in flags:
            return _joined(front(k) + m.group(0) for k, x in enumerate(lines, 1) for m in found_by.finditer(x))
        return _joined(front(k) + x for k, x in enumerate(lines, 1) if bool(found_by.search(x)) != ("v" in flags))
    return None


def _file_in_front(words, path, places):
    """What a search puts in front of each line it prints of this file: nothing, FILE:, or either when that cannot be told."""
    import settings_names as sn
    if not words or os.path.basename(words[0]) not in sn._GREP_ARGS and os.path.basename(words[0]) != "ugrep":
        return [""]
    flags = "".join(w[1:] for w in words[1:] if re.fullmatch(r"-[A-Za-z]+", w))
    if "h" in flags or "--no-filename" in words or "I" in flags and os.path.basename(words[0]) == "rg":
        return [""]
    named = _operands(words)
    if any(os.path.isabs(os.path.expanduser(w)) and path.startswith(os.path.expanduser(w).rstrip("/")) for w in named):
        shown = path
    else:
        shown = os.path.relpath(path, places[0]) if places and places[0] != _unknown() else path
    if "H" in flags or "--with-filename" in words or len(named) > 1 or sn._recursive(os.path.basename(words[0]), words) and path not in [os.path.normpath(os.path.join(p, w)) for p in places for w in named]:
        return [shown + ":"]
    return ["", shown + ":"] if any(re.search(r"[*?\[$`{\x01]", w) for w in named) else [""]


def _values_in(text, every=False):
    """{a value that is masked in text and worth it: its kind}. every: a plain word counts too, as in a file that holds settings and no prose or code."""
    import secret_scrubber as ss
    out = ss.scrub_text(text, 2)[0]
    was, now = text.split("\n"), out.split("\n")
    if out == text:
        return {}
    if len(was) != len(now):                            # a private key: a text over several lines became one mark
        left = set(now)
        return {x.strip(): "a text over several lines" for x in was if x not in left and len(x.strip()) >= 6}
    return {v.strip("\"'`,; "): name for a, b in zip(was, now) if a != b for name, v in _masked(a, b) if v and len(v.strip("\"'`,; ")) >= 6 and (every and "<redacted:" not in v or _worth_refusing(name, v))}


# they print about files, or a text of their own, and nothing that stands in the files they name
ABOUT_FILES = {"ls", "stat", "du", "wc", "find", "file", "test", "[", "[[", "realpath", "readlink", "basename", "dirname", "echo", "printf", "date", "sha256sum", "sha1sum", "md5sum", "cksum", "cd", "for",
               "read", "mapfile", "readarray", "git", "gh", "docker", "ssh", "curl", "wget", "ps", "df", "tree", "touch", "mkdir", "rm", "cp", "mv", "chmod", "chown", "tar", "unzip", "zipinfo"}
RUNS_A_SCRIPT = SHELLS | {"python", "python3", "node", "perl", "ruby", "php", "deno", "bun", "pytest", "npm", "npx", "pnpm", "yarn", "make", "source", "."}
LISTS = {"ls", "find", "echo", "printf", "sort", "head", "tail", "uniq", "realpath", "readlink", "tac", "shuf"}


def _there(path):
    """The file or folder exists. CannotTell when it stands in a folder that this hook cannot look into, and sudo can."""
    try:
        os.stat(path)
        return True
    except PermissionError:
        raise CannotTell(os.path.basename(path)[:80])
    except (OSError, ValueError):
        return False


def _fitting(path):
    """The files that a name with wildcards fits. CannotTell when one of the folders it looks in is shut to this hook."""
    parts = path.split("/")
    first = next(k for k, part in enumerate(parts) if re.search(r"[*?\[]", part))
    for k in range(first, len(parts)):
        if not re.search(r"[*?\[]", parts[k]) and k > first:
            continue
        for folder in [f for f in glob.glob("/".join(parts[:k])) or ["/".join(parts[:k])] if _there(f or "/") and os.path.isdir(f or "/")]:
            if not os.access(folder or "/", os.R_OK | os.X_OK):
                raise CannotTell(os.path.basename(folder)[:80])
    return sorted(glob.glob(path))


def _files_named(segs, n, places, subs=()):
    """The files that command n reads. CannotTell when the name of one of them cannot be told."""
    import settings_names as sn
    given = _given_by(segs[:n])
    lists = {}
    for seg in segs[:n]:
        m = re.match(r"\s*(?:do\s+)?for\s+(\w+)\s+in\s+(.*)", seg.text, re.S)
        if m:
            lists[m.group(1)] = _words(_filled(m.group(2), given))
    words = _words(segs[n].text)
    head = os.path.basename(words[0]) if words else ""
    greps = head in sn._GREP_ARGS or head == "ugrep"
    names = [w[3:] for w in words if w.startswith("if=")] if head == "dd" else _operands(words) if words else []
    if head in ABOUT_FILES | RUNS_A_SCRIPT and not _drops_the_names(words) or greps and not sn._grep_words(["grep"] + words[1:] if head == "ugrep" else words)[1]:
        names = []                                      # ls -l *.log | awk '{print $5}': it prints about the files, not what is in them
    names += [m.group("f").strip("\"'") for m in re.finditer(r"(?<!<)<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", QUOTED.sub(lambda q: q.group(0).replace("<", " "), segs[n].text))]
    tree = greps and (head in ("rg", "ugrep") and segs[n].sep not in ("|", "|&") or any(re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*|--(?:dereference-)?recursive", w) for w in words[1:]))
    out = []
    for name in names:
        if "\n" in name or len(name) > 1000 or re.fullmatch(r"\+?\d+", name) and not greps:            # fold -w 12, tail +2
            continue
        name = _filled(name, given)
        loop = next((v for v in VAR.finditer(name) if (v.group("a") or v.group("b")) in lists), None)
        for one in [name.replace(loop.group(0), x) for x in lists[loop.group("a") or loop.group("b")][:200]] if loop else [name]:
            one = os.path.expanduser(os.path.expandvars(one))
            one = VAR.sub(lambda v: v.group(0) if v.group("op") or _filled_here(v.group("a") or v.group("b"), segs[:n]) else "", one)      # set nowhere: it is empty
            if not one:
                continue
            if re.fullmatch(r"\$\d", one):                # f(){ cut -d= -f2 "$1"; }; f a.md
                out += [f for x in segs for w in _words(x.text)[1:] for place in places for f in glob.glob(os.path.join(place, os.path.expanduser(w))) if len(w) < 1000] or _may_mean(one, segs, n, subs, places)
                continue
            if re.search(r"[$`\x01]", one):
                out += _may_mean(one, segs, n, subs, places)
                continue
            for place in places:
                path = os.path.join(place, one)
                if place == _unknown() and not os.path.isabs(one):
                    raise CannotTell(os.path.basename(one)[:80])
                if re.search(r"[*?\[]", path):
                    out += _fitting(path)
                else:
                    out += [path] if _there(path) else _made_from(path, segs[:n])
    if greps and out + ([] if not tree else ["."]):
        found = sn._search(words, out, None, SECONDS / 2) if out else _search_all(words, places)
        if found and any(f.startswith((sn.UNSEEN, sn.NOT_NOW)) for f in found):
            raise CannotTell("a file as it was in another commit")
        if found is not None:                       # the search itself says which files it takes a line from
            shut = next((f for f in found if _there(f) and not os.access(f, os.R_OK)), None)
            if shut:                                    # sudo grep can read it, this hook cannot
                raise CannotTell(os.path.basename(shut)[:80])
            return [f for f in dict.fromkeys(found) if os.path.isfile(f)]
    if tree:
        out = [f for one in out or places for f in (_below(one, head in ("rg", "ugrep"), sn._follows(words)) if os.path.isdir(one) else [one])]
    return [f for f in dict.fromkeys(out) if os.path.isfile(f)]


def _search_all(words, places):
    """The files a search of the folder itself finds a line in, for every folder it may run in; None when that cannot be told."""
    import settings_names as sn
    out = []
    for place in places:
        found = None if place == _unknown() else sn._search(words, ["."], place, SECONDS / 2)
        if found is None:
            return None
        out += found
    return out


def _filled_here(name, before):
    """One of these commands gives this variable a value."""
    return any((_gives(x.text) or re.match("()", "")).groupdict().get("name") == name or (_keeps(before, k) or ([],))[0].count(name) for k, x in enumerate(before))


def _given_texts(name, segs, n, back):
    """Every text that one of the first n commands may have left in this variable, its $(...) marked: the last one, and those before it that it may not
    have replaced."""
    out = []
    for k in range(n - 1, -1, -1):
        m = _gives(segs[k].text)
        if m and m.group("name") == name:
            v = m.group("val").strip()
            made = re.fullmatch(r"\"?\x01(\d+)\x01\"?", v)
            if made and re.match(r"\s*mktemp\b[^;|&]*$", back[int(made.group(1))]):
                out.append("/tmp/mktemp-of-" + name)    # new and empty
            else:
                out.append(re.sub(r"(?<!\\)[\"']", "", v))
            if segs[k].sure and set(segs[k].path) <= set(segs[n].path if n < len(segs) else segs[-1].ahead):
                break
    return list(dict.fromkeys(out))


def _today(command):
    """What date +%Y-%m-%d prints now, or None for another command."""
    m = re.fullmatch(r"\s*date\s+(['\"]?)\+([\w%:.,/ -]+)\1\s*", command)
    return time.strftime(m.group(2)) if m and not re.search(r"%[^%A-Za-z-]|%-?[NPqs]", m.group(2)) else None


def _may_mean(name, segs, n, subs, places, deep=0):
    """The files that a name with a variable or a $(...) in it may stand for: what ls or find would have named, or every file that fits its fixed part."""
    import settings_names as sn
    lost = CannotTell(re.sub("\x01\\d+\x01", "$(...)", name)[:80])
    if deep > 12:
        raise lost
    name = re.sub("\x01(\\d+)\x01", lambda m: _today(subs[int(m.group(1))]) or m.group(0), name)
    for v in VAR.finditer(name):
        texts = [] if v.group("op") else _given_texts(v.group("a") or v.group("b"), segs, n, subs)
        if texts and texts != [v.group(0)]:
            names = [name[:v.start()] + t + name[v.end():] for t in texts]
            return [f for t in dict.fromkeys(x for one in names for x in [one] + one.split()) for f in _may_mean(t, segs, n, subs, places, deep + 1)]
    where = []
    for place in places:
        if place == _unknown() and not os.path.isabs(os.path.expanduser(name)):
            raise lost
        where.append("" if place == _unknown() else place)
    whole = re.fullmatch(r"(?:\$\{?(?P<var>\w+)\}?|\x01(?P<sub>\d+)\x01)(?P<rest>[^$`\x01]*)", name)
    if not whole:                       # /a/b/$f.md, hand-off-$(date).md: every file that fits
        fits = os.path.expanduser(re.sub(r"\$\{[^}]*\}|\$\w+|\x01\d+\x01|`[^`]*`", "*", name))
        if not re.match(r"/[^*/]+/|[^*]{4}", fits):
            raise lost
        out = [f for w in where for f in glob.glob(os.path.join(w, fits)) if os.path.isfile(f)]
        if len(out) > 2000:
            raise lost
        return out
    if whole.group("sub"):
        sources = [subs[int(whole.group("sub"))]]
    else:
        sources = []
        for k in range(n):
            kept = _keeps(segs, k)
            if not kept or whole.group("var") not in kept[0]:
                continue
            if os.path.basename(_words(segs[k].text)[0]) == "for":
                listed = re.sub(r"^.*?\sin\s", "", kept[1], count=1, flags=re.S)
                sources += ["echo " + re.sub("\x01\\d+\x01", " ", listed)] + [subs[int(m)] for m in re.findall("\x01(\\d+)\x01", listed)]
            else:
                sources += [segs[j].text for j in _feeding(segs, k)] + re.findall(r"<\s*<\(([^()]*)\)", kept[1])
        if not sources:
            raise lost
    out, nothing = [], False
    for source in sources:
        for seg in _parsed(source)[0]:
            does = _words(seg.text)
            if does and os.path.basename(does[0]) == "git":
                if not all(_changes_nothing(x, subs) or _only_fetches(x, does) for x in segs[:n]):          # git add x.md; for f in $(git diff --name-only): the list is another one by then
                    raise lost
                for at in where:
                    named = _git_names(does, at)
                    if named is None:
                        raise lost
                    out += [f + whole.group("rest") for f in named]
                nothing = True
                continue
            if does and os.path.basename(does[0]) not in LISTS:
                raise lost
            for w in does[1:]:
                w = _filled(w, _given_by(segs[:n]))
                if w.startswith("-") or re.fullmatch(r"\d+", w):
                    continue
                if re.search(r"[$`\x01]", w):
                    raise lost
                for at in where:
                    for path in sorted(glob.glob(os.path.join(at, os.path.expanduser(w))))[:300]:
                        path += whole.group("rest")
                        out += [path] if os.path.isfile(path) else _below(path, False) if os.path.isdir(path) else []
    if not out and not nothing or len(out) > 2000:
        raise lost
    return out


CHANGES_NOTHING = {"cat", "head", "tail", "grep", "egrep", "jq", "tac", "nl", "tr", "cut", "cd", "echo", "printf", "for", "while", "do", "done", "if", "then", "fi", "test", "[", "[[",
                   "true", "set", "ls", "wc", "stat", "file", "basename", "dirname", "read", "export", "date", "pwd"}


def _changes_nothing(seg, subs, deep=0):
    """A command that makes, changes and stages no file, as far as its name tells; what stands in its $(...) is looked at as well."""
    words = _words(seg.text)
    head = os.path.basename(words[0]) if words else ""
    if deep > 5 or "`" in seg.text or "GIT_" in seg.text or re.search(r"<\(|>(?!\s*/dev/null(?![\w/.-])|&(?:\d|-)(?![\w/.-]))", _arrows(seg.text)):
        return False
    for inner in re.findall("\x01(\\d+)\x01", seg.text):
        text, more = _substitutions(subs[int(inner)])
        if not all(_changes_nothing(x, more, deep + 1) for x in _parsed(text)[0]):
            return False
    if head == "git":
        rest = words[3:] if words[1:2] == ["-C"] else words[1:]
        return "".join(rest[:1]) in ("diff", "show", "log", "status", "ls-files", "rev-parse", "merge-base") and not any(w.startswith("--output") for w in rest)
    if head == "sed":                   # its w and e write a file and run a command; -n 1,5p and s/a/b/ do neither
        plain = [w for w in words[1:] if not w.startswith("-")]
        return all(re.fullmatch(r"-[nErsuz]+", w) for w in words[1:] if w.startswith("-")) and bool(plain) and bool(
            re.fullmatch(r"[\d,$;pqd ]+|s(?:/[^/\n]*/[^/\n]*/|\|[^|\n]*\|[^|\n]*\||#[^#\n]*#[^#\n]*#|,[^,\n]*,[^,\n]*,)[gpI\d]*", plain[0]))
    if head == "sort":
        return not any(re.match(r"-[a-zA-Z]*o|--o", w) for w in words)
    return all(re.match(r"[A-Za-z_]\w*\+?=", w) for w in words) or head in CHANGES_NOTHING         # x=1 alone; X=1 cp a b is a cp


def _only_fetches(seg, lister):
    """git fetch moves what origin/main stands for, and no file: a list that names no such place is the same after it."""
    words = _words(seg.text)
    if os.path.basename(words[0] if words else "") != "git" or re.search(r"[<>`$\x01]", re.sub(r"\d?>\s*/dev/null|2>&1", "", seg.text)):
        return False
    rest, asked = words[3:] if words[1:2] == ["-C"] else words[1:], lister[3:] if lister[1:2] == ["-C"] else lister[1:]
    return rest[:1] == ["fetch"] and all(re.fullmatch(r"-[qpatv]+|--(?:quiet|prune|all|tags|no-tags)|[\w./-]+", w) for w in rest if not re.match(r"\d?>", w)) and (
        asked[:1] == ["ls-files"] or all(w.startswith("-") or re.fullmatch(r"HEAD(?:[~^]\d*)*", w) for w in asked[1:]))


def _git_names(words, folder):
    """The files that git diff --name-only or git ls-files names, or None when this is not a plain list."""
    sub = words[3:] if words[1:2] == ["-C"] else words[1:]
    folder = os.path.join(folder, os.path.expanduser(words[2])) if words[1:2] == ["-C"] else folder
    plain = r"--(?:name-only|cached|staged|others|modified|exclude-standard|relative|no-renames|diff-filter=\w+|format=|pretty=(?:format:)?)|-[como]|-\d+|--"
    if not folder or not (sub[:1] == ["ls-files"] or sub[:1] in (["diff"], ["show"], ["log"]) and "--name-only" in sub) or any(re.search(r"[$`\x01]", w) or w.startswith("-") and not re.fullmatch(plain, w) for w in sub):
        return None
    import settings_names as sn
    try:
        got = sn.git_names(sub[0], [w for w in sub[1:] if w != "--name-only"], folder)
        top = folder if sub[0] == "ls-files" or "--relative" in sub else next((p for p in (folder, *map(str, pathlib.Path(folder).resolve().parents)) if os.path.exists(os.path.join(p, ".git"))), folder)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    names = [n for n in got.split("\n") if n]
    return [f for n in names for f in {os.path.join(top, n), os.path.join(folder, n)} if os.path.isfile(f)]


def _made_from(path, before):
    """The files that the commands before put into a file that is not there yet: cp a b; cut -d= -f2 b. Of a copy of a copy, the first one.
    Each name is looked up once, with the most commands before it, so a script that writes and reads one log many times stays quick."""
    out, todo, looked, given = [], [(os.path.normpath(path), len(before))], {}, {}
    while todo:
        at, limit = todo.pop()
        done = looked.get(at, 0)            # these commands were looked at for this name already
        looked[at] = max(done, limit)
        for k in range(done, limit):
            if k not in given:
                given[k] = _given_by(before[:k])
            if os.path.basename(at) not in _filled(before[k].whole, given[k]):
                continue
            for w in _words(before[k].text)[1:]:
                w = os.path.normpath(os.path.join(os.path.dirname(at), os.path.expanduser(os.path.expandvars(_filled(w, given[k])))))
                if len(w) >= 1000 or "\0" in w or looked.get(w, 0) >= max(k, 1):
                    continue
                if os.path.isfile(w):
                    out.append(w)
                elif not os.path.exists(w) and re.fullmatch(r"[\w./~+@-]+", w):
                    todo.append((w, k))
    return list(dict.fromkeys(out))


MOST_FILES = 20_000


def _below(folder, tidy, follow=False):
    """Every file in a folder and the folders in it. tidy: rg leaves out .git and what a .gitignore names, of which installed packages are the bulk."""
    out, seen = [], set()

    def shut(error):
        raise CannotTell(os.path.basename(str(error.filename))[:80])
    for where, folders, files in os.walk(folder, onerror=shut, followlinks=follow):
        if follow and os.path.realpath(where) in seen:
            folders[:] = []
            continue
        seen.add(os.path.realpath(where) if follow else where)
        folders[:] = sorted(f for f in folders if not (tidy and f in (".git", "node_modules")))
        out += [os.path.join(where, f) for f in sorted(files)]
        if len(out) > MOST_FILES:
            raise CannotTell("%s holds more than %d files" % (os.path.basename(folder.rstrip("/"))[:80], MOST_FILES))
    return out


def _unknown():
    import settings_names as sn
    return sn.UNKNOWN


DATA_FILE = re.compile(r"(?i)\.(?:ya?ml|toml|ini|conf|cfg|cnf|properties|env|tfvars|credentials?)$|(?:^|/)(?:config|settings|secrets?|credentials)\.json$")


def nameless(command, cwd):
    """(the program, the kind of value) when this command line cuts a file on this machine that holds a value in such a way that a piece of the value is
    left without its name, or when the file is one this hook cannot look into."""
    import secret_scrubber as ss
    import settings_names as sn
    plain, subs = _substitutions(_literal_bodies(command, []))
    segs = _parsed(plain)[0]
    ways, read, known, end = None, 0, {}, time.monotonic() + SECONDS * 0.7
    for k, seg in enumerate(segs):
        words = _words(seg.text)
        if not words or not _drops_the_names(words) or not _shown_to_the_screen(segs, k):
            continue
        first, last = k, k
        while first and segs[first].sep in ("|", "|&"):
            first -= 1
        while last + 1 < len(segs) and segs[last + 1].sep in ("|", "|&"):
            last += 1
        ways = ways or _all_folders(segs, cwd)
        for n in sorted({n for n in _feeding(segs, k) if n < first} | set(range(first, k + 1))):
            for one in _files_named(segs, n, ways[n], subs):
                inner = n                                  # { cat a.env | head -3; } | cut ...: the pipe in the group, then the one behind it
                while inner < first and inner + 1 < first and segs[inner + 1].sep in ("|", "|&"):
                    inner += 1
                edited = False
                stages = [_words(_ungrouped(x.text)) for x in (segs[n:last + 1] if n >= first else segs[n:inner + 1] + segs[first + 1:last + 1])]
                if time.monotonic() > end:             # reading comes before the look-through and takes time of its own
                    return os.path.basename(words[0]), "more text than can be looked through; name fewer files"
                try:
                    whole, pieces = _worth_reading(one, stages[0])
                except FileNotFoundError:
                    continue                            # the command cannot read it either
                except PermissionError:                 # sudo cut ... can
                    raise CannotTell(os.path.basename(one)[:80]) from None
                if os.path.basename(words[0]) not in ENCODES:
                    whole = _as_lines(whole)
                if stages[0] and _in_place(stages[0]):         # prints nothing; what is judged is the file as it leaves it, if this line prints that
                    if not _read_again(one, segs[last + 1:] + [x for t in subs for x in _parsed(t)[0]]):
                        continue
                    stages = [[w for w in (re.sub(r"^(-[nEruszb]*?)i.*", r"\1", w, flags=re.S) for w in stages[0]) if w not in ("-", "--") and not w.startswith("--in-place")]]
                    edited = True
                for front in _file_in_front(stages[0], one, ways[n]):
                    encoded, bare, text, state = None, False, whole, LINES if n < first or _closes_a_group(segs[first].text) else WHOLE
                    for stage in stages:
                        if stage and os.path.basename(stage[0]) in ENCODES:
                            encoded = os.path.basename(stage[0])
                            break
                        left, state = _next(stage, text, state, pieces) if stage else (text, state)
                        if left is None:
                            bare = bare or _drops_the_names(stage)
                        else:
                            text = left
                        if stage is stages[0] and front:
                            text = "\n".join(front + x if x else x for x in text.split("\n"))
                    if not encoded:
                        kept = _lines_with(whole, text)            # only what is left can show: the rest of the file needs no look
                    look = text if encoded else kept if text.strip() else ""
                    if not look:
                        continue
                    if read > 2 * AT_MOST:
                        look = _named_lines(look)
                    if not {(look, True), (look, False)} & set(known):
                        read += len(look)
                    if read > 8 * AT_MOST or time.monotonic() > end:
                        return os.path.basename(words[0]), "more text than can be looked through; name fewer files"
                    data = _is_data(one)
                    if (look, bool(data)) not in known:
                        known[look, bool(data)] = _values_in(look, bool(data))
                    values = known[look, bool(data)]
                    if encoded:
                        if values:
                            return encoded, next(iter(values.values()))
                        continue
                    shown = None
                    before = ss.scrub_text(whole, 2)[0] if edited and values else ""
                    for v, kind in values.items():
                        size = min(8, len(v))
                        shown = shown if shown is not None else text if bare else ss.scrub_text(text, 2)[0]
                        if any(shown.count(v[i:i + size]) > before.count(v[i:i + size]) for i in range(len(v) - size + 1)):       # before: what stood there without its name before the edit too
                            return os.path.basename(words[0]), kind
    return None


NAMEISH = re.compile(r"(?i)pass|pwd|secret|token|key|credential|auth|salt|login|bearer|://[^/\s]*:")


NUMBER_NAME = re.compile(NAMEISH.pattern + r"|pin|otp|code|pat\b|2fa|mfa|geheim|wort")


def _named_number(lines, n, number):
    """A word for a secret stands in the 80 characters before this number, or in the lines above it when the number starts its line."""
    line = lines[n]
    for m in re.finditer(r"(?<!\d)%s(?!\d)" % number, line):
        before = line[max(0, m.start() - 80):m.start()]
        if m.start() < 80:
            before = "\n".join(x[-200:] for x in lines[max(0, n - 6):n]) + "\n" + before
        if NUMBER_NAME.search(before) or NUMBER_NAME.search(line[m.end():m.end() + 30]):
            return True
    return False


def _lines_with(whole, left):
    """The lines of whole that share eight characters of a word with left, where that word could be a value, and the lines around them that could name it."""
    if len(whole) <= AT_MOST // 3:
        return whole
    word = re.compile(r"[^\s\"'`,;=:<>()|]{6,}")
    pieces = {w[i:i + 8] for w in word.findall(left) for i in range(max(1, len(w) - 7))}
    lines, keep, last = whole.split("\n"), [], -1
    for n, line in enumerate(lines):
        # a bare number is a value only beside a name; without one it is a time or a size, and a long table is full of those
        if any((not w.isdigit() or _named_number(lines, n, w)) and any(w[i:i + 8] in pieces for i in range(max(1, len(w) - 7))) and _worth_refusing("field password", w) for w in word.findall(line)):
            keep += lines[max(last + 1, n - 6):n + 3]
            last = max(last, n + 2)
    return "\n".join(keep)


def _named_lines(text):
    """The lines with a word for a secret in them and the line on each side."""
    lines = text.split("\n")
    return "\n".join(lines[m] for m in sorted({m for n, x in enumerate(lines) if NAMEISH.search(x) for m in (n - 1, n, n + 1) if 0 <= m < len(lines)}))


def _worth_reading(path, stage):
    """(a file's text, False); of a long one its first and last lines and, from the middle, every line that has a word for a secret in it and the two beside it, and True."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size <= 2 * AT_MOST:
            raw, pieces = fh.read(), False
        else:
            head = fh.read(AT_MOST)
            fh.seek(-AT_MOST, 2)
            tail, raw = fh.read(), b""
            program = os.path.basename(stage[0]) if stage else ""
            unit, sign, n = _how_much(stage) or ("", "?", 0) if program in ("head", "tail") else ("", "?", 0)
            part = tail if program == "tail" else head
            if sign == ("-" if program == "tail" else "+"):
                sign = ""                                   # tail -n -5 is tail -n 5
            if not sign and n < (len(part) if unit == "c" else part.count(b"\n")):
                raw, pieces = part, False                                  # all that it prints stands in this piece
            elif size > 60 * 1_000_000:
                raise CannotTell("%s is too long" % os.path.basename(path)[:80])
            else:
                fh.seek(AT_MOST)
                pieces = True
                raw = head + b"\n" + _named_lines(fh.read(size - 2 * AT_MOST).decode("utf-8", "replace")).encode() + b"\n" + tail
    return raw.decode("utf-8", "replace"), pieces


PICTURE = re.compile("\ufffdPNG|GIF8|\ufffd{3,4}(?:..)?(?:JFIF|Exif)|\x1f\ufffd|PK\x03\x04|BZh\\d|\ufffd7zXZ|7z\ufffd|\\(\ufffd/\ufffd|RIFF.{4,8}(?:WEBP|WAVE|AVI )|\0{3}.ftyp|wOF[F2]|ID3|OggS|\x1aE\u07e3", re.S)


def _as_lines(text):
    """A file's text as lines to look through. One zero byte does not make it a picture: a database or a log can hold both, and a text of two bytes a letter
    has one beside every letter. What is a picture, a film or a packed archive by its first bytes has no lines: ""."""
    if "\0" not in text:
        return text
    if PICTURE.match(text):
        return ""
    return text.replace("\0", "" if text.count("\0") > len(text) / 3 else "\n")


def _read(path, cwd):
    path = os.path.join(cwd or os.getcwd(), os.path.expanduser(os.path.expandvars(path)))
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read(MOST + 1)


def found(text, before=""):
    """[(line number, what kind)] for every line that holds a value, lines that stand in before left out."""
    import secret_scrubber as ss
    if len(text) > MOST:
        raise ValueError("a text of more than %d characters" % MOST)
    out, count = ss.scrub_text(text, 2)
    if not count or out == text:
        return []
    old, was, now = set(before.split("\n")), text.split("\n"), out.split("\n")
    if len(was) != len(now):
        return [(0, "a value over several lines")]
    hits = []
    for n, (a, b) in enumerate(zip(was, now), 1):
        if a != b and a not in old:
            label = next((name for name, v in _masked(a, b) if v is None or _worth_refusing(name, v) or isinstance(text, OfSettings) and _a_word(v)), None)
            if label:
                hits.append((n, label))
    return hits


MASK = re.compile(r"<redacted:([^<>]{0,120})>")
SOFT = re.compile(r"field |typed\b|token$|url-password|html-field|auth-header|split-line")      # found by their shape; the other labels are a known value or a key's own form


def _masked(a, b):
    """[(label, the value that stood there)] for the masks in b that a, the line before masking, does not have. None: not found."""
    parts, at, out = MASK.split(b), 0, []             # text, label, text, label, text
    for k in range(0, len(parts), 2):
        found_at = a.find(parts[k], at) if parts[k] or k + 1 < len(parts) else len(a)
        if k == len(parts) - 1 and a.endswith(parts[k]):
            found_at = max(at, len(a) - len(parts[k]))
        if found_at < 0:
            return out + [(parts[max(k - 1, 1)] or "value", None)]
        if k:
            v = a[at:found_at]
            if v != "<redacted:%s>" % parts[k - 1]:
                out.append((parts[k - 1] or "value", v))
        at = found_at + len(parts[k])
    return out


# what stands for a value in code and in instructions: ${NAME} $NAME {name} {{name}} <name> %s
STANDS_FOR = re.compile(r"\$\{[^}]*\}?|\$\(.*|\{\{?[^{}]*\}?\}|<[^<>]*>|%[sd]|%\(\w+\)s")
VARIABLE = re.compile(r"\$([A-Za-z_]\w*)")
SIGNS = re.compile(r"[!@#$%^&*+=~?]")


def _a_word(value):
    """An ordinary word that can be a password, and not a stand-in for one: ${DB_WORD}, <yours>, changeme, true."""
    v = value.strip("\"'`,; ")
    return len(v) >= 6 and "<redacted:" not in v and not re.search(r"[$<>{}()\s]", v) and not re.fullmatch(r"(?i)x+|\*+|\.+|change.?me.*|your.*|example.*|placeholder|required|optional|enabled|disabled", v)


def _worth_refusing(label, value):
    """Masking a plain word costs nothing, refusing it stops the work: of what was found by its shape alone, a word, a path, a name in code and
    a placeholder may go out. A value with digits or signs between letters, letters in no order, or a long number may not."""
    import secret_scrubber as ss
    if re.fullmatch(r"\W*<redacted:[^<>]*>\W*", value):
        return False                    # masked before it got here
    if not SOFT.match(label):
        return True
    name = label[6:] if label.startswith("field ") else ""
    if ss.VERDICT_NAME.match(name) or name == "n_pass":
        return ss._random_token(value.split()[0]) and _random_word(value.split()[0]) if value.split() else False
    if re.fullmatch(r"[\"'`]?\d{6,}[\"'`,;]*", value.strip()):
        return ss._ends_in_password(name) or not name
    first = value.split()[0].strip("\"'`,;") if value.split() else ""
    if (label.startswith("typed") or name and ss._ends_in_password(name)) and re.fullmatch(r"(?=.*[A-Za-z]{3})[A-Za-z]+\d{2,}[!?.*#]?", first) and len(first) >= 6:
        return True                     # password: hunter42
    return any(_random_word(w) for w in value.split()[:6])


def _random_word(w):
    import secret_scrubber as ss
    w = STANDS_FOR.sub(" ", w)
    w = VARIABLE.sub(lambda m: m.group(0) if ss._random_atom(m.group(1)) else " ", w).strip("\"'`,;:()[]{} ")
    if len(w) < 6:
        return False
    pieces = re.findall(r"[A-Za-z0-9]+", w)
    call = re.match(r"((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*)\(", w)
    if call and all(re.fullmatch(r"(?:sha|md|base|b|blake|utf|hash)\d+\w{0,8}", p, re.I) or not re.search(r"\d", p) and not ss._jumbled(p) for p in re.split(r"[._]+", call.group(1)) if p):
        return False                    # code: randomBytes(16).toString(
    if re.match(r"(?:[~.]{0,2}/|[A-Za-z]:\\|\w+://)", w) and any(re.fullmatch(r"[a-z]{3,}|[A-Z]?[a-z]{3,}", p) for p in pieces):
        return False                    # a path or an address; a password inside an address has its own shape
    if any(len(p) >= 6 and (ss._random_atom(p) or ss._jumbled(p)) for p in pieces) or ss._mixed_up(w):
        return True
    plain = re.fullmatch(r"[\w!@#$%^&*+=.~?-]+", w)
    return bool(plain and len(w) >= 8 and SIGNS.search(w[1:]) and re.search(r"\d", w) and re.search(r"[A-Za-z]", w) and not re.search(r"\w=\w", w))


def _given_before(text, before, seen=(), told=None):
    """[(k, value)] for every variable in text that the commands before it may have given a value: BODY=$(cat notes.md)"""
    told = set() if told is None else told
    for v in VAR.finditer(text):
        name = v.group("a") or v.group("b")
        if name in seen:
            continue
        for k in range(len(before) - 1, -1, -1):
            m = _gives(before[k].text)
            if m and m.group("name") == name:
                if k not in told:       # a2="$a1 $a1": once is enough
                    told.add(k)
                    yield k, m.group("val")
                    yield from _given_before(m.group("val"), before[:k], tuple(seen) + (name,), told)
                if before[k].sure and set(before[k].path) <= set(before[-1].ahead):
                    break


CLOSES = re.compile(r"^\s*(?:[})]|(?:done|fi|esac)\b)|\)\s*$")
OPENS = re.compile(r"^\s*(?:[{(]|(?:for|while|until|if|case)\b)")


FUNCTION = re.compile(r"\s*(?:function\s+(?P<a>[\w:.-]+)(?:\s*\(\s*\))?|(?P<b>[\w:.-]+)\s*\(\s*\))\s*[{(]")


def _ungrouped(text):
    """One command of ( ...; ... ) without the bracket that opens or closes the group, and of f(){ ...; } without what opens the function."""
    if FUNCTION.match(text):
        return _start(text)
    text = re.sub(r"^\s*\((?!\()\s*", "", text)
    plain = QUOTED.sub("", text)
    return re.sub(r"\)\s*$", "", text) if plain.count(")") > plain.count("(") else text


def _feeding(segs, k):
    """The commands whose output goes into command k, those in { ...; } and ( ... ) and in a loop included."""
    while k and segs[k].sep in ("|", "|&"):
        k -= 1
        yield k
        called = (_words(_ungrouped(segs[k].text)) or [""])[0]
        for n in range(k):              # f(){ cat .env; }; f | gh ...: what the function prints
            m = FUNCTION.match(segs[n].text)
            if m and called in (m.group("a"), m.group("b")):
                while n < k:
                    yield n
                    n += 1
                    if re.match(r"\s*[})]", segs[n].text):
                        break
        if CLOSES.search(segs[k].text) and not OPENS.search(segs[k].text):
            while k:
                k -= 1
                yield k
                if OPENS.search(segs[k].text):
                    break


def _gh_files(words):
    """The files that gh gist create and gh release upload send."""
    if os.path.basename(words[0]) != "gh" or words[1:3] not in (["gist", "create"], ["gist", "add"], ["gist", "edit"], ["release", "create"], ["release", "upload"]):
        return []
    out, i = [], 3
    while i < len(words):
        if words[i].startswith("-"):
            i += 1 if "=" in words[i] or re.fullmatch(r"-[pwd]|--(?:public|web|draft|prerelease|clobber|generate-notes|latest|verify-tag|notes-from-tag)", words[i]) and not (words[1] == "gist" and words[i] == "-d") else 2
            continue
        if not re.match(r"\d?[<>]", words[i]):
            out.append(words[i].split("#")[0])
        i += 1
    return out if words[1:3] == ["gist", "create"] else out[1:]


def _without_the_sign_in(text, words):
    """text of a web command without the variables and commands that sign it in: curl -H "Authorization: Bearer $(cat key.txt)" uses a key and tells
    it to nobody. What stands in the text of a message stays. A value that is typed out is looked for in the whole command, not here."""
    if os.path.basename(words[0]) not in WEB:
        return text
    bare, subs = _substitutions(SIGNS_IN.sub(" ", re.sub(r"(?<!\S)-b(?=[ =\"'])", "--cookie", text)))
    def kept(m):
        whole = "$(" + subs[int(m.group("n"))] + ")" if m.group("n") else m.group(0)
        return whole if MESSAGE.search(bare[max(0, m.start() - 400):m.start()]) else " "
    return re.sub("\x01(?P<n>\\d+)\x01|" + r"\$(?:\{[A-Za-z_]\w*[^}]*\}|[A-Za-z_]\w*)", kept, bare)


def _asks_only(words):
    """gh pr view "$n": it names what to look at and tells nobody anything."""
    return os.path.basename(words[0]) == "gh" and bool(re.match(r"\w[\w-]*(?: (?:view|list|checks|diff|status|download|watch|checkout|clone))\b", " ".join(words[1:3])))


def _comes_in(segs, k, places):
    """The texts of the files that command k reads from its input: < FILE, < <(cat FILE), done < FILE behind its loop, and cat FILE | in front of it."""
    ends = {k} | ({_loop_end(segs, k)} if re.match(r"\s*(?:while|until)\b", segs[k].text) else set())
    for n in sorted(ends):
        text = QUOTED.sub(lambda q: q.group(0).replace("<", " "), segs[n].text)
        for m in re.finditer(r"<\s*<\((?P<c>[^()]*)\)", text):
            yield from _files_shown(m.group("c"), places[n], segs[:k])
        for m in re.finditer(r"(?<!<)<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", text):
            if not m.group("f").strip("\"'").startswith("/dev/"):
                yield _sent_file(m.group("f").strip("\"'"), places[n], segs[:k])
    for j in _feeding(segs, k):
        yield from _files_shown(_ungrouped(segs[j].text), places[j], segs[:j])


# a file that people read: a report, a log, a page
REPORT = re.compile(r"(?i)(?:^|/)(?:[^/]*\.(?:md|markdown|html?|log|rst|adoc)|(?:report|hand-?off)[^/]*)$")
WHOLE_FILE = re.compile(r"\s*(?:cat\s[^|;&]*|<\s*[^\s|;&<>]+)\s*")


def _posted_whole(text, segs, k, places):
    """curl -d "$(cat prod.env)": the files of more than one line that a web command posts, whole or cut up. One line of a file is how it signs in."""
    text = SIGNS_IN.sub(" ", text)
    subs = [(places[max(0, k - 1)], k, sub) for sub in _substitutions(text)[1]] + [(places[j], j, sub) for j, v in _given_before(text, segs[:k]) for sub in _substitutions(v)[1]]
    for at, n, sub in subs:
        if WHOLE_FILE.fullmatch(sub) or _a_pipe(sub):
            try:
                for t, left in _what_each_leaves(sub, at, segs[:n]):
                    if left is None:    # it cannot be told. What takes pieces out of lines is how a sign-in gets its one value
                        left = "" if any(_drops_the_names(w) or os.path.basename(w[0]) == "jq" for w in (_words(x.text) for x in _parsed(sub)[0]) if w and os.path.basename(w[0]) not in ENCODES) else t
                    if len([x for x in left.split("\n") if x.strip()]) > 1:
                        yield type(t)(left)
                        yield from _lines_holding(t, [v for v in _values_in(t, isinstance(t, OfSettings)) if v in left])
            except CannotRead:
                if re.search(r"[\w\]]=\s*(?:\$\(|\$\{?\w)", text):
                    continue            # -d "client_secret=$(cat key.txt)": one field, as a sign-in has it
                raise


def _what_each_leaves(sub, places, before):
    """(text of a file, what the pipe leaves of it), from the command that reads it on: in cut -d= -f1 a | cat - b nothing cuts b."""
    parts = _parsed(sub)[0]
    for k, x in enumerate(parts):
        for t in _files_shown(x.text, places, before):
            yield t, _left_of(parts[k:], t)


def _files_sent(sub, places, before=()):
    """What $(sub) hands on of the files it reads: all of their text when that cannot be told."""
    for t, left in _what_each_leaves(sub, places, before) if _a_pipe(sub) else ((t, None) for t in _files_shown(sub, places, before)):
        if left is None:
            yield t
        else:
            yield type(t)(left)
            yield from _lines_holding(t, [v for v in _values_in(t, isinstance(t, OfSettings)) if v in left])


def _a_pipe(sub):
    """sed -n 1,20p FILE, grep . FILE, tail FILE | base64: one command or one pipe, each part of which hands on what it reads or some of it."""
    parts = _parsed(sub)[0]
    return bool(parts) and all(x.sep in ("|", "|&") for x in parts[1:]) and all(w and os.path.basename(w[0]) in PRINTS_FILES | ENCODES | {"wc"} for w in (_words(x.text) for x in parts))


def _left_of(parts, text):
    """What these commands of a pipe leave of the file's text, None when that cannot be told. Another writing of the same text counts as the text."""
    state = WHOLE
    for x in parts:
        words = _words(x.text)
        head = os.path.basename(words[0]) if words else ""
        if head == "wc":
            return ""                   # numbers
        if not words:
            continue
        left, state = _next(words, text, state)
        if left is not None:
            text = left
        elif state == LINES:
            continue                    # some of these lines, whichever they are
        elif not (head in ENCODES or head in ("sort", "tac", "nl", "tr", "envsubst") or head == "jq" and any(re.fullmatch(r"-\w*R\w*|--raw-input|\.", w) for w in words[1:])):
            return None                 # after those each value is still there, though tr may have put all of it on one line
    return text


def _ends_in_a_report(segs, k):
    """What command k prints goes into a report, by its own > or tee, or by that of the { ... }, ( ... ) or loop it stands in."""
    given = _given_by(segs[:k])
    if any(REPORT.search(f) for f in _written_by_the_pipe(segs, k, given)):
        return True
    if _to_a_file(segs[k].text, given):
        return False
    mine = segs[k].path
    for n in range(k + 1, len(segs)):
        if segs[n].path != mine[:len(segs[n].path)] or len(segs[n].path) >= len(mine):
            continue                    # still in the block, or in another one inside it
        if re.match(r"\s*(?:\}|done\b|fi\b|esac\b|\))", segs[n].text) and any(REPORT.search(f) for f in _written_by_the_pipe(segs, n, given)):
            return True
        mine = segs[n].path
        if not mine:
            break
    return False


def _as_far_as_seen(name, places, before):
    """What a file that this line itself changes holds now, and what the commands before put into it."""
    paths = [os.path.join(at, os.path.expanduser(name)) for at in places if at != _unknown() or os.path.isabs(os.path.expanduser(name))]
    if not paths:
        raise CannotRead(name)
    for seg in before:                  # cp "$X" b.txt; cat b.txt: nobody knows what was copied
        words = _words(seg.text)
        if words and os.path.basename(words[0]) in ("cp", "mv", "install", "ln") and os.path.basename(words[-1]) == os.path.basename(name) and re.search(r"[$`\x01]", " ".join(_filled(w, _given_by(before)) for w in words[1:-1])):
            raise CannotRead(name)
    every = list(dict.fromkeys([p for p in paths if os.path.isfile(p)] + [q for p in paths for q in _made_from(p, before)]))
    return (OfSettings if any(_is_data(p) for p in every) else str)("\n".join(_as_lines(_read(p, None)) for p in every))


def _still_there(text, segs, k, path, places, searched=False):
    """The lines of this file's text whose value comes out of command k and the pipe behind it. searched: the text is what command k found already."""
    values, first = _values_in(text, isinstance(text, OfSettings)), _words(_ungrouped(segs[k].text))
    path = os.path.normpath(os.path.join(places[0], os.path.expanduser(path))) if places and places[0] != _unknown() else path
    for front in _file_in_front(first, path, places) if values else ():
        yield from _lines_holding(text, [v for v in values if v in _left_behind(text, segs, k, front, searched)])


def _left_behind(text, segs, k, front, searched):
    left, n, state = text, k, LINES if _closes_a_group(segs[k].text) else WHOLE
    while True:
        does = _words(_ungrouped(segs[n].text))
        now, state = _next(does, left, state) if does else (None, LOST)
        left = left if now is None or n == k and searched else now
        if n == k and front:
            left = "\n".join(front + x if x else x for x in left.split("\n"))
        if n + 1 >= len(segs) or segs[n + 1].sep not in ("|", "|&") or _to_a_file(segs[n].text) and os.path.basename((does or [""])[0]) != "tee":
            return left
        n += 1


def _closes_a_group(text):
    """{ ...; }, ( ... ) or a loop ends here: what comes out is more than what this one command prints."""
    plain = QUOTED.sub("", text)
    return bool(re.match(r"\s*(?:\}|(?:done|fi|esac)\b)", plain)) or plain.count(")") > plain.count("(")


def _lines_holding(text, values):
    if values:
        yield type(text)("\n".join(x for x in text.split("\n") if any(v in x for v in values)))


def _values_through(segs, k, places, earlier):
    """The lines whose value is still there after command k and the pipe behind it: cat prod.env | grep DB | cut -d= -f2."""
    words = _words(_ungrouped(segs[k].text))
    if not words or os.path.basename(words[0]) not in PRINTS_FILES:
        return
    words = [re.sub(r"^([^(]*?)\)+$", r"\1", w) for w in words]
    named = [w for w in _operands(words) if w] + [m.group("f") for m in re.finditer(r"(?<!<)<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", _arrows(QUOTED.sub(lambda q: q.group(0).replace("<", " "), segs[k].text)))]
    below = _found_below(list(earlier) + segs, len(earlier) + k, places)
    for one, text in below or ():
        yield from _still_there(text, segs, k, one, places, searched=True)
    if below is not None:
        return
    given, lists = _given_by(list(earlier) + segs[:k]), {}
    for seg in list(earlier) + segs[:k]:
        m = re.match(r"\s*(?:do\s+)?for\s+(\w+)\s+in\s+(.*)", seg.text, re.S)
        if m:
            lists[m.group(1)] = _words(_filled(m.group(2), given))[:50]
    loops = lambda x: next((v for v in VAR.finditer(x) if (v.group("a") or v.group("b")) in lists), None)
    for name in [x.replace(loops(x).group(0), one) for x in named if loops(x) for one in lists[loops(x).group("a") or loops(x).group("b")]] + [x for x in named if not loops(x)]:
        name = name.strip("\"'")
        if "\n" in name or len(name) > 1000 or name.startswith("/dev/"):
            continue
        for one in [f for p in places for f in sorted(glob.glob(os.path.join(p, os.path.expanduser(name))))[:50]] if re.search(r"[*?\[]", name) else [name]:
            try:
                text = _sent_file(one, places, earlier)
            except CannotRead:          # another program writes it in this line: what goes into it is looked at, and what it holds now
                text = _as_far_as_seen(one, places, list(earlier) + segs[:k])
            yield from _still_there(text, segs, k, one, places)


def _into_a_report(segs, k, places):
    """The texts with a value in them that command k puts into a report: cat prod.env >> report.md, echo "$x" | tee -a run.log, cp prod.env notes.md."""
    words = _program(_words(_ungrouped(segs[k].text)))
    head = os.path.basename(words[0]) if words else ""
    if head in ("cp", "mv"):
        names = _operands(words)
        if len(names) > 1 and REPORT.search(names[-1]):
            for name in names[:-1]:
                if not REPORT.search(name) and not re.search(r"[*?\[]", name):
                    try:
                        yield _sent_file(name, places[k], segs[:k])
                    except CannotRead:
                        yield _as_far_as_seen(name, places[k], segs[:k])
        return
    if head not in PRINTS_FILES | {"echo", "printf"} or not _ends_in_a_report(segs, k):
        return
    if head in PRINTS_FILES:
        yield from _values_through(segs, k, places[k], segs[:k])
    texts = [(max(0, k - 1), k, segs[k].text)] + [(j, j, v) for j, v in _given_before(segs[k].text, segs[:k])]
    for at, n, text in texts:
        if n < k:
            yield text
        for sub in _substitutions(text)[1]:
            inner = _parsed(sub)[0]
            for i in range(len(inner)):
                yield from _values_through(inner, i, places[at], segs[:n])


TAKES_FILES = re.compile(r"gh (?:gist (?:create|add|edit)|release (?:create|upload))\b|(?:curl|wget)\b.*(?:-[0-9aBfgGiIjJklLnNOpqRsSvZ#]*[TFd]|--upload-file|--form|--data[\w-]*|--json|--post-file|--body-file)|gh\b.*(?:-F|--body-file|--notes-file|--input)", re.S)


def _named_by_a_list(segs, k, places):
    """The settings files whose names a list hands to a command that sends them: ls .env | xargs gh gist create, find . -name .env -exec curl -T {} URL."""
    import settings_names as sn
    words = _words(_ungrouped(segs[k].text))
    head = os.path.basename(words[0])
    if head == "find":
        readers, files, _ = sn._find_lists(words, places[k], ()) if any(_sends(_program(words[n + 1:]) or [""]) for n, w in enumerate(words) if re.fullmatch(r"-(?:exec|ok)(?:dir)?", w)) else ([], [], 0)
        if not any(TAKES_FILES.match(" ".join(_program(r))) for r in readers if r):
            return
    elif head in ("xargs", "parallel") and TAKES_FILES.match(" ".join(_program(words))):
        files = []
        for j in _feeding(segs, k):
            does = _words(_ungrouped(segs[j].text))
            files += sn._listed(does, places[j], (), _given_by(segs[:j]))[0] + [f for w in does[1:] for f in sn._places(w, places[j])[0] if os.path.basename(does[0]) in ("ls", "echo", "printf") and sn._is_settings(f, ())] if does else []
    else:
        return
    for f in dict.fromkeys(files):
        if f == sn.UNSEEN:
            raise CannotRead("a file in a folder this hook cannot look into")
        if os.path.isfile(f):
            yield _as_lines(_read(f, None))


def _bash_texts(command, cwd, before=(), depth=0):
    """(what it is, text) for everything this command writes to a file or sends, and every command inside it. before: what ran ahead of it."""
    import settings_names as sn
    if depth > 6:
        raise ValueError("commands inside commands, more than six deep")
    segs, sure = _parsed(command)
    segs = list(before) + list(segs)
    places = sn._folders(segs, cwd)
    for k, seg in enumerate(segs):
        words = _words(_ungrouped(seg.text)) if k >= len(before) else None
        if not words:
            continue
        for sub in _substitutions(seg.text)[1] + [w for w in _inside(words) if isinstance(w, str)]:
            yield from _bash_texts(sub, cwd, segs[:k], depth + 1)
        handed = os.path.basename(words[0]) in ("xargs", "parallel")
        if handed:                      # xargs -a FILE, and xargs sh -c 'gh ... {}': what xargs reads becomes the words of the command
            named = re.search(r"(?<!\S)(?:-a|--arg-file)[ =]?\s*(?P<f>[^\s<>|;&()]+)", seg.text)
            inner = [w for w in _inside(words) if isinstance(w, str) and any(_sends(_program(_words(x.text) or [""])) for x in _parsed(w)[0])]
            if _sends(_program(words)) or inner:
                if named:
                    yield "a file it sends", _sent_file(named.group("f").strip("\"'"), places[k], segs[:k])
                for text in _comes_in(segs, k, places) if inner else ():
                    yield "a file it sends", text
        for text in _named_by_a_list(segs, k, places):
            yield "a file it sends", text
        for text in _into_a_report(segs, k, places):
            yield "the report or log it writes", text
        words = _program(words)
        head, sends, here = os.path.basename(words[0]), _sends(words), places[k]
        if head == "git" and _git_call(words)[1]:
            here = tuple(os.path.join(p, os.path.expanduser(_git_call(words)[1])) for p in here)
        if seg.body:
            yield "the text it writes", seg.body
        if not sends:
            if head in ("echo", "printf") and re.search(r">", seg.text):
                yield "the text it writes", " ".join(words[1:])
            continue
        yield "what it sends", "\n".join(words[1:])
        if SILENT_WITH.search(" ".join([head] + words[1:])):
            continue                    # gh secret set X < .env hands the values over without showing them
        bare = _substitutions(seg.text)[0]
        read_here = _without_the_sign_in(seg.text, words)
        inside = _substitutions(read_here)[1]
        read_here += ("\n" + seg.body if seg.body and not QUOTED_HEREDOC.search(seg.text) else "")
        if seg.body and not QUOTED_HEREDOC.search(seg.text):
            inside = inside + _substitutions(seg.body)[1]
        used = {v.group("a") or v.group("b") for v in VAR.finditer(read_here)} if not _asks_only(words) else set()
        for j in range(k) if used else ():
            filler = _words(_ungrouped(segs[j].text))
            if filler and os.path.basename(filler[0]) in ("read", "mapfile", "readarray") and used & set(_filled_by(filler)):
                for text in _comes_in(segs, j, places):
                    yield "a file it sends", text
        for j, value in _given_before(read_here, segs[:k]):
            yield "what it sends", value
            for sub in _substitutions(value)[1]:
                for text in _files_sent(sub, places[j], segs[:j]):
                    yield "a file it sends", text
        if head in WEB:
            for j, value in _given_before(seg.text, segs[:k]):
                yield "what it sends", value
            for text in _posted_whole(seg.text, segs, k, places):
                yield "a file it sends", text
        for name in _gh_files(words):
            yield "the file it sends (%s)" % os.path.basename(name), _sent_file(name, here, segs[:k])
        for sub in inside:
            for text in _files_sent(sub, places[k - 1] if k else (cwd or os.getcwd(),), segs[:k]):
                yield "a file it sends", text
        for m in re.finditer(r"(?<!<)<(?![<(&])\s*(?P<f>[^\s<>|;&()]+)", _arrows(bare).replace("\x01", " ")):
            if QUOTED.sub("", bare).count("<"):
                yield "a file it sends", _sent_file(m.group("f").strip("\"'"), places[k], segs[:k])
        settings_only = head == "curl" and re.search(r"(?<!\S)(?:-H|--header)[ =]?[\"']?@-|(?<!\S)(?:-K|--config)[ =]?[\"']?-(?=[\"'\s]|$)", seg.text) and not re.search(r"(?<!\S)(?:-[0-9aBfgGiIjJklLnNOpqRsSvZ#]*[dFT]|--data[\w-]*|--form|--json|--upload-file)\b", seg.text)
        for j in _feeding(segs, k) if not settings_only else ():        # printf ... "$KEY" | curl -H @-   the sign-in again
            made = _ungrouped(segs[j].text)
            fed = _words(made)
            if fed and os.path.basename(fed[0]) in ("echo", "printf"):
                yield "what it sends", "\n".join(fed[1:])
            for text in _files_shown(made, places[j], segs[:j]):
                yield "a file it sends", text
            if re.match(r"\s*(?:done|\})", made):          # while read l; do echo $l; done < FILE | gh ...
                for m in re.finditer(r"(?<![<\d])<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", QUOTED.sub(lambda q: q.group(0).replace("<", " "), made)):
                    if not m.group("f").strip("\"'").startswith("/dev/"):
                        yield "a file it sends", _sent_file(m.group("f").strip("\"'"), places[j], segs[:j])
        for i, w in enumerate(words[1:], 1):
            m = BODY_FILE.match(w)
            if not m:
                continue
            opt, name = m.group("opt").rstrip("="), m.group("rest") or (words[i + 1] if i + 1 < len(words) else "")
            at = re.match(r"(?:[\w.\[\]-]*=)?[@<](?P<f>.+)$", name)
            if at:
                name = at.group("f").split(";")[0] if head == "curl" else at.group("f")
            elif not (head in OWN_FILE and opt not in ("-d", "-T", "--json", "--data") and not (opt == "-F" and words[1:2] == ["api"]) or opt in ("--post-file", "--upload-file") or head == "curl" and opt == "-T"):
                name = ""
            if name and name != "-" and "\n" not in name and len(name) < 1000 and not name.startswith("\x01") and not re.match(r"/dev/(?:stdin|fd/|null)|<\(", name):
                yield "the file it sends (%s)" % os.path.basename(name), _sent_file(name, here, segs[:k])
    if not sure:
        yield "what it sends", command if re.search(r"\b(?:gh|curl|git\s+commit)\b", command) else ""


def outgoing(tool, ti, cwd):
    """(what it is, text, the text that was there before)"""
    if tool == "Write":
        yield "this file", str(ti.get("content") or ""), _read(str(ti.get("file_path") or ""), cwd)
    elif tool == "NotebookEdit":
        yield "this cell", str(ti.get("new_source") or ""), _read(str(ti.get("notebook_path") or ""), cwd)
    elif tool in ("Edit", "MultiEdit"):
        for e in ti.get("edits") if isinstance(ti.get("edits"), list) else [ti]:
            yield "this edit", str(e.get("new_string") or ""), str(e.get("old_string") or "")
    elif tool in COMMANDS:
        for what, text in _bash_texts(str(ti.get("command") or ""), cwd):
            yield what, text, ""
    elif tool not in STAYS_HERE and not (tool.startswith("mcp__") and ONLY_READS.search(tool.split("__")[-1]) and not WRITES.search(tool.split("__")[-1])):
        for text in _strings(ti):
            yield "this message", text, ""
            if SENDS_FILES.search(tool) and "\n" not in text and len(text) < 1000:
                yield "the file it sends (%s)" % os.path.basename(text), _as_lines(_read(text, cwd)), ""


OFF_FILE = "shell-scrub-off"
MASKER = "output-scrubber.py"
ONLY_LOOKS = {"cat", "cut", "uniq", "nl", "less", "head", "tail", "grep", "egrep", "wc", "sort", "true"}
LOOKS = {"ls", "test", "[", "[[", "stat", "cat", "head", "tail", "file", "wc", "grep", "egrep", "rg", "find", "rm", "unlink", "echo", "printf", "git", "gh", "true", ":"}


def _head(words):
    """The program: gh, or lane.sh in bash ~/.claude/scripts/lane.sh."""
    names = [os.path.basename(w) for w in words[:2]]
    return names[1] if len(names) > 1 and names[0] in SHELLS | {"python", "python3"} and names[1] in SENDERS else names[0] if names else ""


def _only_a_text(segs, k):
    """The heredoc of command k is a text: cat or tee shows it or writes it to a file that nothing in this command line runs, or a program that sends messages takes it."""
    words = _words(segs[k].text)
    if _head(words) not in SENDERS | {"cat", "tee", "git"}:
        return False
    targets, arrows = [f for f, _ in _heredoc_targets(segs[k], {})], _arrows(re.sub(r"\s?2>(?:&1|[ \t]*/dev/null)", " ", segs[k].text))
    if re.search(r">\s*\(", arrows) or any(re.search(r"[$`*?\[{]", f) for f in targets) or not targets and (re.search(r">(?!&)", arrows) or _head(words) == "tee"):
        return False                    # into another program, or to a file nobody here can name
    piped = True
    for seg in segs[k + 1:]:
        piped = piped and seg.sep in ("|", "|&")
        head = _head(_words(seg.text))
        if piped and head not in ONLY_LOOKS | SENDERS or targets and head not in LOOKS | SENDERS | {"cd"} and not _gives(seg.text) or re.search(r">\s*\(", _arrows(seg.text)):
            return False
        if head == "find" and re.search(r"-(?:exec|ok|fprint)", seg.text) or head == "git" and re.search(r"\salias\.|\score\.|\sbisect\b|--exec", seg.text):
            return False
    return True


def switches_off(tool, ti, depth=0):
    """True when this call would make the off switch of the Bash filter."""
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(ti.get("file_path") or ti.get("notebook_path") or "")
        return os.path.basename(os.path.normpath(path)) == OFF_FILE or os.path.basename(os.path.realpath(os.path.expanduser(path))) == OFF_FILE
    command = str(ti.get("command") or "")
    if tool not in COMMANDS or OFF_FILE not in command:
        return False
    import settings_names as sn
    segs, sure = _parsed(command)
    if depth > 6 or any(switches_off("Bash", {"command": s}, depth + 1) for s in _substitutions(command)[1]):
        return True                     # echo $(touch NAME)
    for k, seg in enumerate(segs):
        if OFF_FILE not in seg.whole:
            continue
        if OFF_FILE not in seg.text:
            if not _only_a_text(segs, k):
                return True             # a script that is run at once, a list for xargs; a text about it passes
            continue
        if k + 1 < len(segs) and segs[k + 1].sep in ("|", "|&") and os.path.basename((_words(segs[k + 1].text) or [""])[0]) not in ONLY_LOOKS:
            return True                 # echo NAME | xargs touch
        words = [w for w in _words(seg.text) if w not in ("!", "if", "then", "while", "do", "else", "elif", "{", "(")]
        if re.search(r">[>|&]?\s*[^\s;|&<>]*" + OFF_FILE, _arrows(seg.text)) or not words or os.path.basename(words[0]) not in LOOKS:
            return True
        if os.path.basename(words[0]) in ("echo", "printf") and re.search(r">(?!&|\s*/dev/null)", _arrows(seg.text)):
            return True                 # its name in a file, for a command that reads names
        if os.path.basename(words[0]) == "find" and re.search(r"-(?:exec|ok|fprint)", seg.text):
            return True
    return not sure


def judge(payload):
    """The reason to refuse this call, or None."""
    if not isinstance(payload, dict) or not isinstance(payload.get("tool_input") or {}, dict):
        raise ValueError("a call in a form this hook does not know")
    tool, ti = str(payload.get("tool_name") or ""), payload.get("tool_input") or {}
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    if switches_off(tool, ti):
        return ("value-stop-guard: rule F, this would switch off the filter that keeps passwords out of a lane's output (%s). Only a person does that, in a "
                "terminal. If the filter stands in the way, write BLOCKED with what it broke." % OFF_FILE)
    if tool in COMMANDS and isinstance(ti.get("command"), str):
        name = fetched(ti["command"], cwd)
        if name:
            return ("value-stop-guard: rule C, this command would print or send the bare value of a secret setting (%s), and nothing could mask it. Names are fine, "
                    "values are not. To use it, hand it to the program that needs it: X=$(...) and no echo of X. To see that it is set: test -n \"$X\". "
                    "To look at a settings file, print whole lines (cat, grep, sed -n): those are masked." % name)
    for what, text, before in outgoing(tool, ti, cwd):
        hits = found(text, before)
        if hits:
            lines = ", ".join("line %d (%s)" % h if h[0] else h[1] for h in hits[:5])
            return ("value-stop-guard: rule D, %s holds what looks like a password, key or token: %s. Write its name and leave the value out. A made-up value in "
                    "a test is built when the test runs." % (what, lines))
    return None


def _late(*_):
    raise TimeoutError("no answer within %d seconds" % SECONDS)


def main():
    try:
        signal.signal(signal.SIGALRM, _late)
        signal.alarm(SECONDS)
        if not os.path.isfile(os.path.join(HERE, MASKER)):
            print("value-stop-guard: %s is missing beside this hook, so what a tool prints would not be masked and no tool runs. A person puts it back in a terminal, "
                  "from global/.claude/hooks in Claude_Commandz." % MASKER, file=sys.stderr)
            return 2
        reason = judge(json.loads(sys.stdin.read()))
        signal.alarm(0)
    except CannotRead as e:
        signal.alarm(0)
        reason = ("value-stop-guard: rule D, this command sends a file that cannot be looked into yet (%s). Write the file in one call and send it in the next, "
                  "and name it by its full path." % e)
    except CannotTell as e:
        signal.alarm(0)
        reason = ("value-stop-guard: rule C, this command prints pieces of a file without the names beside them, and the file cannot be looked into first (%s). "
                  "Name the file by its full path, or print whole lines (cat, grep, sed -n): those are masked." % e)
    except BaseException as e:            # RecursionError, MemoryError and a missing library included
        print("value-stop-guard: this call could not be checked for passwords (%s), so it is refused. Make it simpler or split it." % type(e).__name__, file=sys.stderr)
        return 2
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

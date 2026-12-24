#!/usr/bin/env python3
"""Claude Code PreToolUse hook: a password, key or token is neither fetched by name nor sent out.

Use when: always on, for every tool (Jonathan, 23 Dec 2026: "a password, key or token never reaches a lane's screen, log, report, card
or message. The names of settings are fine, values are not").

stdin: {"tool_name": ..., "tool_input": {...}, "cwd": ...}
block: reason on stderr, exit 2.  allow: exit 0.  The reason names the setting or the line, never the value.

Rule C, before it runs: a command whose whole output is the value of ONE setting with a secret-looking name (occ config:system:get
  dbpassword, wp option get x_secret, printenv DB_PASSWORD, echo $API_KEY, kubectl get secret -o yaml, SELECT ... WHERE name='x_token').
  Such a value comes out bare, with no name beside it, so nothing could mask it afterwards. Also inside sh -c, ssh and docker exec.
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
import json
import os
import re
import signal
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
SILENT_WITH = re.compile(r"^(?:docker|podman)\b.*\slogin\b.*--password-stdin|^gh\s+(?:secret|variable)\s+set\b|^gh\s+auth\s+login\b|^(?:npx\s+)?(?:wrangler|vercel|supabase|flyctl|fly)\b.*\bsecrets?\b.*\b(?:put|set|import)\b"
                         r"|^(?:pass|vault|op|secret-tool)\s+(?:insert|store|write|item\s+create)\b", re.S)
SHOWS = {"cat", "head", "tail", "tr", "rev", "base64", "base32", "xxd", "od", "hexdump", "sed", "awk", "gawk", "cut", "tee", "sort", "uniq", "nl", "fold", "less", "more",
         "grep", "egrep", "rg", "jq", "column", "strings", "paste", "xargs", "python3", "python", "node", "perl", "ruby", "php"}
SECRET_FILE = re.compile(r"^/(?:var/)?run/secrets/[^/]+$|^/etc/secrets/")
PRINTS = r"(?:print\w*|echo|log|write|puts|say|dump\w*|stdout\.write|var_dump|var_export|print_r|inspect|p)"
ENV_READ = r"(?:os\.environ(?:\.get)?|os\.getenv|getenv|process\.env|\$_ENV|\$_SERVER|\bENV|Deno\.env\.get)"
ONE_LINER = re.compile(PRINTS + r"\b[\s(]*(?P<between>[^;\n]{0,80}?)" + ENV_READ + r"\s*[\[(.{]?\s*\\?[\"']?(?P<name>[A-Za-z_]\w*)(?P<after>[^;\n]{0,60})")
ONLY_ASKS = re.compile(r"\b(?:len|bool|count|strlen|isset|empty|hash\w*|sha\d+|md5|type|any|all|defined)\s*\(\s*$|!!\s*$|!\s*$")
ONLY_ASKED = re.compile(r"^\W*\s*(?:is\s+(?:not\s+)?None|[!=]==?|\?(?![?:.])|\.length\b|\.size\b|\bin\b|if\b)")
NO_DATABASE = {"sed", "grep", "egrep", "rg", "awk", "git", "gh", "echo", "printf", "find", "cp", "mv", "rm", "ls", "test", "["}
SQL_STRING = re.compile(r"(?is)\bselect\b(?P<cols>.*?)\bfrom\b(?P<rest>.*)")
SQL_NAMED = re.compile(r"(?:=|\blike|\bin\s*\()\s*\\?[\"'](?P<name>[\w.%:-]{2,80})\\?[\"']", re.I)


def _secret(name):
    import secret_scrubber as ss
    name = name.strip("\"'\\{}[]()%,;")
    parts = [p for p in re.split(r"[./:\[\]\"']+", name) if p]
    return bool(name) and (ss.secret_name(name)[0] or bool(parts) and ss.secret_name(parts[-1])[0])


def _plain(words):
    return [w for w in words if not w.startswith("-")]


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
        return None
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
        return names[0] if names and (asked or len(names) == 1) and _secret(names[0]) else None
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
            if last and _secret(last.group("name")):
                return last.group("name")
        return None
    if head in ("cat", "head", "tail", "less", "more", "base64", "xxd", "od", "strings", "nl", "tac", "rev"):
        return next((a for a in args if SECRET_FILE.search(a)), None)
    if head in ("mysql", "mariadb", "psql", "sqlite3") or "db" in args[:1] or "sql" in line.lower() and head not in NO_DATABASE:
        m = SQL_STRING.search(line)
        return _sql_value(m) if m else None
    return None


def _sql_value(m):
    cols = re.sub(r"(?is)\b(?:count|length|char_length|octet_length|md5|sha\d*|isnull|bool)\s*\([^()]*\)", "", m.group("cols"))
    cols = re.sub(r"(?is)\b[\w.]+\s+is\s+(?:not\s+)?null\b", "", cols)
    if not cols.strip(" ,;"):
        return None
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
    for i, w in enumerate(words[1:], 1):
        if re.search(r"\s", w):
            yield w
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
GIVEN = re.compile(r"^\s*(?:(?:export|local|declare|readonly|typeset)\s+(?:-\w+\s+)*)?(?P<name>[A-Za-z_]\w*)=(?P<val>.*)$", re.S)


QUOTED = re.compile(r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S)


def _arrows(text):
    """The command with every > that stands in quotes or after a backslash taken out: those send nothing to a file."""
    return QUOTED.sub(lambda m: m.group(0).replace(">", " "), text)


INTO_A_BOX = {"docker", "podman", "docker-compose", "podman-compose", "kubectl", "oc"}
BOX_OPTION = re.compile(r"-[A-Za-z]*[uwencfpvl]|--(?:user|workdir|env|env-file|index|namespace|container|context|file|project-name|project-directory|profile|host|detach-keys|kubeconfig|cluster|name|network|"
                        r"volume|mount|entrypoint|label|platform|publish|pod-running-timeout|filename)")


def _in_the_box(words):
    """The command that docker exec [options] NAME COMMAND, docker run, docker compose exec or kubectl exec NAME -- COMMAND runs; [] when it is none of these."""
    k = next((i for i, w in enumerate(words) if i and w in ("exec", "run")), 0)
    if not k:
        return []
    if "--" in words[k:]:
        return words[words.index("--", k) + 1:]
    i = k + 1
    while i < len(words) and words[i].startswith("-"):
        i += 2 if BOX_OPTION.fullmatch(words[i]) else 1
    return words[i + 1:]


def _silent(words, depth=0):
    """The program these words run reads its input and prints nothing of it. env, sudo, timeout, docker exec and sh -c are looked through."""
    if not words or depth > 6:
        return False
    head, line = os.path.basename(words[0]), " ".join(words)
    if head in ("grep", "egrep", "rg"):
        return any(w in ("--quiet", "--count", "--silent") or re.fullmatch(r"-[A-Za-z]*[qc][A-Za-z]*", w) for w in words[1:]) and not any(re.fullmatch(r"-[A-Za-z]*o[A-Za-z]*", w) and "q" not in w for w in words[1:])
    if head == "jq":
        return bool(re.search(r"\blength\b|\btype\b|\bhas\(|keys", line))
    if SILENT_WITH.search(" ".join([head] + words[1:])):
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


def _to_a_file(text):
    """The last > of the command sends its output to a file: not to the screen under another name, not into >( another program )."""
    goes = False
    for m in TO_FILE.finditer(_arrows(text)):
        to = m.group("to").strip("\"'")
        goes = bool(to) and m.group("how") != "&" and not to.startswith("(") and not SCREEN.fullmatch(os.path.normpath(re.sub(r"^/+", "/", to)))
    return goes


def _shown_to_the_screen(segs, k):
    """What command k prints reaches the screen: no > file, and every program after it in the pipe shows what it reads."""
    while True:
        if _to_a_file(re.sub(r"\s?2>(?:&1|[ \t]*/dev/null)", " ", segs[k].text)):
            return False
        if k + 1 >= len(segs) or segs[k + 1].sep not in ("|", "|&"):
            return True
        k += 1
        if _silent(_words(segs[k].text)):
            return False


def _words(text):
    import settings_names as sn
    return sn._split(text.lstrip(" \t({"))[0]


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


def fetched(command, depth=0, tainted=None, held=None, own=None):
    """The name of the one secret setting this command would print bare, or None."""
    import settings_names as sn
    if depth > 6:
        raise ValueError("commands inside commands, more than six deep")
    tainted = {} if tainted is None else tainted
    held, own = [] if held is None else held, set() if own is None else own
    command, subs = _substitutions(_literal_bodies(command, held))
    segs, _ = sn._parse(command)
    inner = {}

    def of(n):
        if n not in inner:
            inner[n] = fetched(subs[n], depth + 1, dict(tainted), held, set(own))
        return inner[n]

    def back(text):                     # a command inside this one is read on its own, so what was taken out goes back in
        return re.sub("\x01(\\d+)\x01", lambda m: "$(" + subs[int(m.group(1))] + ")", text)

    for k, seg in enumerate(segs):
        marks = [int(n) for n in re.findall("\x01(\\d+)\x01", seg.whole)]
        given = GIVEN.match(seg.text)
        if given and not re.search(r"\s\S", re.sub(r"\"[^\"]*\"|'[^']*'|\x01\d+\x01", "", given.group("val"))):
            secret = next((of(n) for n in marks if of(n)), None) or next((tainted[v.group("a") or v.group("b")] for v in VAR.finditer(given.group("val")) if (v.group("a") or v.group("b")) in tainted), None)
            own.discard(given.group("name"))
            if not secret and COMMON_WORDS.fullmatch(given.group("name")) and _harmless(given.group("val"), subs, own):
                own.add(given.group("name"))
            if secret:
                tainted[given.group("name")] = secret         # X=$(occ config:system:get dbpassword): fine until X is printed
            continue
        words = _words(seg.text)
        if not words:
            continue
        head = os.path.basename(words[0])
        named = words[1:2] if head == "for" and "in" in words[2:3] else [w for w in words[1:] if re.fullmatch(r"\w+", w)] if head == "read" and "<<<" in seg.text else []
        for name in named:
            if COMMON_WORDS.fullmatch(name) and _harmless(seg.text, subs, own):
                own.add(name)
        if seg.body:
            runs = k
            while os.path.basename(words[0]) in ("cat", "tee") and runs + 1 < len(segs) and segs[runs + 1].sep in ("|", "|&") and not re.search(r"(?<![0-9<])>", _arrows(segs[runs].text)):
                runs += 1
                words = _words(segs[runs].text) or words
            if _shown_to_the_screen(segs, runs):
                script = back(re.sub("\x02(\\d+)\x02\n?", lambda m: held[int(m.group(1))], seg.body))
                hit = fetched(script, depth + 1, dict(tainted), None, set(own)) if _runs_its_input(words) else _fed(words, script)
                if hit:
                    return hit
            words = _words(seg.text)
        if not _shown_to_the_screen(segs, k):
            continue
        if head in ("echo", "printf", "cat", "print") or re.search(r"<<<", seg.text):
            said = re.sub(r"(?<!\\)'[^']*'", "", seg.text) if not re.search(r"\"[^\"]*'[^\"]*\"", seg.text) else seg.text
            if head != "cat" and "<<<" not in seg.text or head in SHOWS and "<<<" in seg.text or seg.body:
                for v in VAR.finditer(said + ("\n" + seg.body if head == "cat" else "")):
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
            hit = fetched(back(more), depth + 1, dict(tainted), held, set(own)) if isinstance(more, str) else _one_value(more)
            if hit:
                return hit
    return None


# ---------------------------------------------------------------- rule D

OUT_TOOLS = {"SendMessage", "SendToProject", "SendToProjectContext", "Agent", "Task", "Workflow", "RemoteTrigger", "CronCreate", "ScheduleWakeup", "PushNotification",
             "TaskCreate", "TaskUpdate", "AskUserQuestion", "ExitPlanMode", "ReportFindings", "WebFetch", "WebSearch", "Skill"}
ONLY_READS = re.compile(r"(?:^|_)(?:get|list|search|read|fetch|find|query|view|show|download|authenticate|complete)(?:_|$)", re.I)
SENDERS = {"gh", "curl", "wget", "http", "https", "xh", "lane.sh", "lane_send.sh", "lane_note.py", "deck_write.py", "deck_write.sh", "deck_board.py", "talk_post.py", "gmail_api.py",
           "alert_issues.py", "tmux", "mail", "sendmail", "ntfy"}
BODY_FILE = re.compile(r"^(?P<opt>--(?:body-file|file|notes-file|input|data|data-binary|data-raw|data-urlencode|json|message-file|text-file|post-file|upload-file)(?![\w-])=?|-[FdT])(?P<rest>.*)$", re.S)
OWN_FILE = {"gh", "git", "deck_write.py", "talk_post.py", "gmail_api.py", "lane_note.py"}          # their -F FILE names a file; curl's -F and -d take @FILE
PRINTS_FILES = {"cat", "head", "tail", "sed", "grep", "egrep", "awk", "jq", "tac", "nl", "sort", "tr", "cut", "envsubst"}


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


def _filled(text, given):
    """text with the variables that this command line gives a plain value filled in."""
    return VAR.sub(lambda m: given.get(m.group("a") or m.group("b"), m.group(0)) if not m.group("op") else m.group(0), text)


def _sent_file(name, folders, segs=()):
    """The text of a file a command sends. folders: where the command may run; segs: the commands that run before it.
    A file that is not found, or that one of those commands changes, refuses the call, for nobody could say what it holds."""
    import settings_names as sn
    given, made, more, changed = _files_before(segs)
    path = _filled(name, given)
    short = os.path.basename(os.path.normpath(path))
    if path in made:
        return ""
    if changed(path) or "$" in os.path.expandvars(path):
        raise CannotRead(short[:80])
    paths, lost = sn._places(path, folders)
    there = [p for p in paths if os.path.isfile(p)]
    if lost or not there and path not in more:
        raise CannotRead(short[:80])
    return "\n".join(t for t in (_read(p, None) for p in there) if "\0" not in t[:4096])          # a picture or an archive has no lines to judge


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
    given, made, more, writers = {}, set(), set(), []
    for seg in segs:
        _set_here(seg, given)
        targets = _heredoc_targets(seg, given)
        for name in [n for n in made | more if n not in dict(targets) and _changed_before(n, [(seg, given)])]:
            made.discard(name)
            more.discard(name)
        for name, adds in targets:
            (more if adds and name not in made else made).add(name)
        if not targets:
            writers.append((seg, dict(given)))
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
        if short not in whole or GIVEN.match(seg.text) and " " not in seg.text.strip():
            continue
        if words and (head not in LEAVES_ALONE or head == "sed" and re.search(r"\s-\w*i|\s--in-place", text)):
            return True
        if any(short in part for part in re.split(r">{1,2}\|?", _arrows(text))[1:]):
            return True
    return False


def _set_here(seg, given):
    """NAME=/a/plain/path in this command goes into given; a value that cannot be read takes the name out."""
    m = GIVEN.match(seg.text)
    if m:
        v = _filled(m.group("val").strip().strip("\"'"), given)
        given[m.group("name")] = v if not re.search(r"[`\s\x01]|\$\(", v) else "$" + m.group("name")
    else:
        m = re.match(r"\s*(?:for|read)\s+(?:-\w+\s+)*(?P<names>\w+)", seg.text)
        if m:
            given[m.group("names")] = "$" + m.group("names")


def _operands(words):
    """The files that cat, sed, grep, jq and the like read: not their options, and not the pattern or the script that comes first."""
    import settings_names as sn
    head, words = os.path.basename(words[0]), [w for w in words if not re.match(r"\d?[<>]", w)]
    if head in ("grep", "egrep"):
        return [w for w in sn._grep_words(words)[0][1:] if not w.startswith("-")]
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
            if w[1] != "-" and w[-1] in takes:
                script = script or w[-1] in "ef" and head in ("sed", "awk", "jq")
                i += 1
            elif w[1] != "-" and w[1] in takes or w.startswith(("--expression", "--file")):
                script = True
        elif w != "-":
            out.append(w)
        i += 1
    return [] if head in ("tr", "envsubst") else out if script else out[1:]


def _files_shown(command, folders, before=()):
    """The texts of the files that a command such as cat FILE prints, for what it prints is sent. before: the commands that run first."""
    import settings_names as sn
    segs = sn._parse(command)[0]
    ways = [sn._folders(segs, f) for f in folders]
    for k, seg in enumerate(segs):
        words = _words(seg.text)
        places, earlier = tuple(dict.fromkeys(p for way in ways for p in way[k])), list(before) + segs[:k]
        m = re.match(r"\s*<\s*(?P<f>[^\s<>|;&()]+)\s*$", seg.text)
        if m:                           # $(<FILE)
            yield _sent_file(m.group("f").strip("\"'"), places, earlier)
        elif words and os.path.basename(words[0]) in PRINTS_FILES and not _to_a_file(seg.text):
            for w in _operands(words):
                if not w.startswith("/dev/") and "\n" not in w and len(w) < 1000:
                    yield _sent_file(w, places, earlier)
            for m in re.finditer(r"(?<!<)<(?![<(&])[ \t]*(?P<f>[^\s<>|;&()]+)", _arrows(QUOTED.sub(lambda q: q.group(0).replace("<", " "), seg.text))):
                if not m.group("f").strip("\"'").startswith("/dev/"):
                    yield _sent_file(m.group("f").strip("\"'"), places, earlier)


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
            label = next((name for name, v in _masked(a, b) if v is None or _worth_refusing(name, v)), None)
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


def _bash_texts(command, cwd):
    """(what it is, text) for everything this command writes to a file or sends."""
    import settings_names as sn
    segs, sure = sn._parse(command)
    places = sn._folders(segs, cwd)
    for k, seg in enumerate(segs):
        words = _words(seg.text)
        if not words:
            continue
        head = os.path.basename(words[0])
        if head in SHELLS | {"python3", "python"} and len(words) > 1 and os.path.basename(words[1]) in SENDERS:
            words, head = words[1:], os.path.basename(words[1])
        sends = head in SENDERS or head == "git" and any(w in ("commit", "tag", "notes") for w in words[1:4])
        if seg.body:
            yield "the text it writes", seg.body
        if not sends:
            if head in ("echo", "printf") and re.search(r">", seg.text):
                yield "the text it writes", " ".join(words[1:])
            continue
        yield "what it sends", "\n".join(words[1:])
        bare, inside = _substitutions(seg.text)
        for sub in inside:
            for text in _files_shown(sub, places[k - 1] if k else (cwd or os.getcwd(),), segs[:k]):
                yield "a file it sends", text
        for m in re.finditer(r"(?<!<)<(?![<(&])\s*(?P<f>[^\s<>|;&()]+)", _arrows(bare).replace("\x01", " ")):
            if QUOTED.sub("", bare).count("<"):
                yield "a file it sends", _sent_file(m.group("f").strip("\"'"), places[k], segs[:k])
        j = k
        while segs[j].sep in ("|", "|&") and j:
            j -= 1
            for text in _files_shown(segs[j].text, places[j], segs[:j]):
                yield "a file it sends", text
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
                yield "the file it sends (%s)" % os.path.basename(name), _sent_file(name, places[k], segs[:k])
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
    elif tool == "Bash":
        for what, text in _bash_texts(str(ti.get("command") or ""), cwd):
            yield what, text, ""
    elif tool in OUT_TOOLS or tool.startswith("mcp__") and not ONLY_READS.search(tool.split("__")[-1]):
        for text in _strings(ti):
            yield "this message", text, ""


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
    files = [os.path.basename(f) for f, _ in _heredoc_targets(segs[k], {})]
    piped = True
    for seg in segs[k + 1:]:
        piped = piped and seg.sep in ("|", "|&")
        head = _head(_words(seg.text))
        if piped and head not in ONLY_LOOKS | SENDERS or any(f in seg.whole for f in files) and head not in LOOKS | SENDERS:
            return False
    return True


def switches_off(tool, ti, depth=0):
    """True when this call would make the off switch of the Bash filter."""
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(ti.get("file_path") or ti.get("notebook_path") or "")
        return os.path.basename(os.path.normpath(path)) == OFF_FILE or os.path.basename(os.path.realpath(os.path.expanduser(path))) == OFF_FILE
    command = str(ti.get("command") or "")
    if tool != "Bash" or OFF_FILE not in command:
        return False
    import settings_names as sn
    segs, sure = sn._parse(command)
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
    if tool == "Bash" and isinstance(ti.get("command"), str):
        name = fetched(ti["command"])
        if name:
            return ("value-stop-guard: rule C, this command would print the bare value of a secret setting (%s), and nothing could mask it. Names are fine, "
                    "values are not. To use it, hand it to the program that needs it: X=$(...) and no echo of X. To see that it is set: test -n \"$X\"." % name)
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
    except BaseException as e:            # RecursionError, MemoryError and a missing library included
        print("value-stop-guard: this call could not be checked for passwords (%s), so it is refused. Make it simpler or split it." % type(e).__name__, file=sys.stderr)
        return 2
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

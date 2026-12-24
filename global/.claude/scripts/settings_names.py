#!/usr/bin/env python3
"""Settings files are names only: hide every value when a command or a tool touches a settings file (library).

Use when: output that may come from a settings file (config.php, wp-config.php, settings.php, .env, a compose file, docker inspect,
printenv, occ config:list) is about to be shown to a model. secret_scrubber.py masks values whose NAME looks secret; this hides them all.

Jonathan, 23 Dec 2026: "When a lane reads a settings file, it prints only the names of the settings, never the values. Make that a
check, not just a line in the rules."

command_mode(command, cwd)     "full", "strict", "env" or None for a shell command
tool_mode(tool, tool_input)    the same for Read, Grep, Edit, Write, WebFetch and connector (MCP) calls
render(text, mode)             (new text, how many lines changed)
NamesOnly(mode, inner)         a stream filter with LineFilter's interface, for shell_scrub_wrapper.py

full    every line keeps its setting's name and loses the rest. A line with no name on it is hidden whole, so a value on a line of its
        own, a cut-off value or a base64 copy cannot get through. Built to hide what it does not understand.
strict  the command cuts lines apart (cut, awk, base64, head -c), so what looks like a name may be a piece of a value: every line is hidden.
env     compose files and docker inspect, where most of the text is not a value: only NAME=value and NAME: value lose the value.
None    not a settings read. Lines that start with a settings file's path (grep -rn over a folder) are still rendered as full, and a line
        that opens a known settings file (SIGNATURE) turns full on for the rest of the text.
To read one harmless value (a log level, a version) by its exact name: settings_value.py.
"""
import os
import re
import shlex

HIDDEN = "<value hidden>"
LINE_HIDDEN = "<line hidden>"
NOTICE = ("[settings file: names only, values are hidden. One harmless value by exact name: "
          "python3 ~/.claude/scripts/settings_value.py FILE NAME. Run other commands on their own to see their output.]")

# ---- which files are settings files
FULL_FILE = (r"(?:[\w.-]*config\.php(?:[.~-][\w.~-]*)?|(?:local|civicrm|default)?\.?settings(?:\.[\w-]+)?\.php|LocalSettings\.php|\.htconfig\.php"
             r"|[\w-]*\.env(?:\.[\w.-]+)?|\.envrc|\.?my\.cnf|\.pgpass|\.netrc|\.npmrc|\.htpasswd"
             r"|(?:database|secrets?|credentials|parameters)\.(?:ya?ml|json|toml|ini|php)|appsettings[\w.-]*\.json|[\w.-]*\.tfvars"
             r"|application[\w-]*\.properties)")
ENV_FILE = r"(?:(?:docker-)?(?:compose|stack)[\w.-]*\.ya?ml)"
_EDGE = r"(?<![\w.-])"
_END = r"(?![\w-]|\.\w)"
FULL_RE = re.compile(_EDGE + FULL_FILE + _END, re.I)
ENV_RE = re.compile(_EDGE + ENV_FILE + _END, re.I)
NOT_A_FILE = re.compile(r"(?:process|import\.meta|os|Deno|Bun)\.env\b", re.I)      # process.env.X is code, not a file

# ---- which commands print settings without naming a file
FULL_CMD = re.compile(r"""\bprintenv\b|\bexport\s+-p\b|\bdeclare\s+-[xp]+\b|/proc/(?:\d+|self|\$\w+|\*)/environ\b
    |\bconfig:(?:list|system:get|app:get|get)\b|\bwp\b[^|;&\n]*\s(?:config|option)\s+(?:list|get|pluck)\b
    |\bdrush\b[^|;&\n]*\s(?:cget|config[:-]get|config[:-]export|cex|sql[:-]conf\w*|vget|variable-get)\b|\bcv\b[^|;&\n]*\s(?:vars:show|setting)
    |\b(?:oc_)?(?:appconfig|preferences)\b|\b\w*wp_options\b|\bcivicrm_setting\b|\bpconfig\b
    |\bheroku\s+config\b|\bvercel\s+env\b|\bsupabase\s+(?:status|secrets)\b|\bkubectl\b[^|;&\n]*\b(?:secrets?|configmaps?|cm)\b
    |\bphp\d*\s+-i\b|\bphpinfo\b""", re.X)
ENV_ALONE = re.compile(r"(?:^|[;&|(\n'\"]|\b(?:exec|ssh|sudo|run)\b[^|;&\n]*?\s)\s*env\s*(?=$|[;&|)\n'\"<>])")            # env with nothing after it prints everything
ENV_CMD = re.compile(r"\binspect\b|\b(?:compose|stack)\b[^|;&\n]*\sconfig\b|/containers/[^\s'\"]*json|/api/(?:stacks|endpoints)\b|\bsystemctl\s+(?:show|cat)\b")

# ---- commands that name a file and print nothing out of it
QUIET = {"ls", "stat", "test", "[", "[[", "wc", "touch", "chmod", "chown", "mkdir", "rm", "rmdir", "cp", "mv", "ln", "file", "du", "basename", "dirname",
         "realpath", "readlink", "echo", "printf", "cd", "pushd", "popd", "sha256sum", "md5sum", "cmp", "true", ":", "exit", "scp", "rsync", "which", "command",
         "chattr", "shred", "mktemp", "install", "pytest"}
QUIET_GIT = {"add", "status", "commit", "push", "pull", "fetch", "check-ignore", "ls-files", "rm", "mv", "checkout", "switch", "branch", "restore", "ls-tree", "worktree"}
QUIET_GH = re.compile(r"^(?:pr|issue)\s+(?:create|edit|comment|close|merge|checks)\b")
QUIET_COMPOSE = re.compile(r"\bdocker(?:-|\s+)compose\b[^|;&\n]*\s(?:up|down|ps|build|pull|stop|start|restart|rm|logs)\b")
SLICES = re.compile(r"""(?<![\w./-])(?:cut|awk|gawk|mawk|tr|rev|base64|base32|xxd|od|hexdump|fold|dd|gzip|openssl|paste|split|strings|python3?\s+-m\s+base64)(?![\w-])
    |\b(?:head|tail)\s+(?:-\w+\s+)*(?:-c|--bytes)|\bsed\b[^|;&\n]*\bs[/|#,@]|\bgrep\s+(?:-\w+\s+)*-\w*o|\bcat\s+-\w*[vAe]""", re.X)
VALUE_TOOL = re.compile(r"(?:^|\s)(?:python3?\s+(?:-\w+\s+)*)?(?:~|\$HOME|/[\w./-]+)?/?\.claude/scripts/settings_value\.py\s")
LEAD_WORD = re.compile(r"^\s*(?:(?:sudo|command|nohup|nice|time|then|do|else|if|while|!|\(|\{)\s+|timeout\s+(?:-\w+\s+)*\S+\s+|[A-Za-z_]\w*=(?:'[^']*'|\"[^\"]*\"|\S*)\s+)*")

LEDGER = os.environ.get("SETTINGS_NAMES_LEDGER") or os.path.join(os.path.expanduser("~"), ".claude", "state", "settings-copies.txt")
SIGNATURE = re.compile(r"""\$CONFIG\s*=\s*(?:array\s*\(|\[)|^\W*(?:\d+\W+)?define\(\s*['"]DB_NAME['"]|\$databases\s*\[|\$wgDB(?:name|user)\b|\$db_(?:host|user)\s*=
    |['"](?:instanceid|passwordsalt|dbtableprefix)['"]\s*(?:=>|:)""", re.X)


def _ledger():
    try:
        with open(LEDGER, encoding="utf-8", errors="replace") as fh:
            return set(fh.read().split("\n")[-2000:]) - {""}
    except OSError:
        return set()


def remember_copies(command, cwd=None):
    """Write down where a settings file is being copied to, so a later read of the copy is names only too."""
    targets = []
    for seg in _segments(command):
        if not (FULL_RE.search(seg) or any(p in seg for p in _ledger())):
            continue
        targets += re.findall(r"(?<![0-9&])[0-9]?>{1,2}\|?\s*['\"]?([^\s'\"&|;<>()]+)", seg)
        words = _words(seg)
        head = os.path.basename(words[0]) if words else ""
        if head in ("cp", "mv", "scp", "rsync", "install", "ln") and len(words) > 2:
            targets.append(words[-1])
        if head == "docker" and "cp" in words[1:3]:
            targets.append(words[-1])
    for m in re.finditer(r"\btee\s+(?:-a\s+)?['\"]?([^\s'\"&|;<>()-][^\s'\"&|;<>()]*)", command):
        if FULL_RE.search(command):
            targets.append(m.group(1))
    keep = set()
    for t in targets:
        t = os.path.expanduser(os.path.expandvars(t))
        if "$" in t or t.startswith("/dev/") or t in ("-", ".") or FULL_RE.search(t):
            continue
        path = os.path.normpath(os.path.join(cwd or os.getcwd(), t))
        if not os.path.isdir(path):
            keep.add(path)
    keep -= _ledger()
    if keep:
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as fh:
            fh.write("".join(p + "\n" for p in sorted(keep)))


def _is_copy(word, cwd, ledger):
    if not ledger or not word or word.startswith("-"):
        return False
    return os.path.normpath(os.path.join(cwd or os.getcwd(), os.path.expanduser(os.path.expandvars(word)))) in ledger


def file_mode(path, cwd=None):
    """The mode for a file by its path."""
    name = os.path.basename(str(path or "").rstrip("/"))
    if FULL_RE.fullmatch(name) or _is_copy(str(path or ""), cwd, _ledger()):
        return "full"
    return "env" if ENV_RE.fullmatch(name) else None


def _segments(command):
    """The command cut at ; & | and line ends that are outside quotes."""
    out, cur, quote, i = [], [], "", 0
    while i < len(command):
        c = command[i]
        if c == "\\" and quote != "'":
            cur.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c in ";|&\n" and not (c == "&" and (command[i - 1:i] == ">" or command[i + 1:i + 2] == ">")) and not (c == "|" and command[i - 1:i] == ">"):
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return [s for s in out if s.strip()]


def _words(seg):
    lead = LEAD_WORD.match(seg)
    seg = seg[lead.end():] if lead else seg
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def _without_pattern(words):
    """A search command's words without its pattern: grep '\\.env' src looks FOR the name, it does not read the file."""
    out, skip, seen = [words[0]], False, False
    for w in words[1:]:
        if skip:
            skip, seen = False, True
            continue
        if w in ("-e", "--regexp"):
            skip = True
        elif w.startswith("-"):
            continue
        elif not seen:
            seen = True
        else:
            out.append(w)
    return out


def _segment_mode(seg, cwd, ledger):
    words = _words(seg)
    if not words:
        return None
    head = os.path.basename(words[0])
    runs_inside = "$(" in seg or "`" in seg or "<(" in seg
    if not runs_inside:
        if head in QUIET or QUIET_COMPOSE.search(seg):
            return None
        if head == "git" and len(words) > 1:
            sub = [w for w in words[1:] if not w.startswith("-")]
            if words[1] == "-C":
                sub = sub[1:]
            if sub and sub[0] in QUIET_GIT:
                return None
            if sub and sub[0] == "log" and not re.search(r"\s(?:-p|--patch|-u|-L|-G|-S)\b", seg):
                return None
        if head == "gh" and QUIET_GH.match(" ".join(words[1:])):
            return None
        if head == "find" and not re.search(r"-exec|-ok|-printf|-fprint", seg):
            return None
        if head in ("grep", "egrep", "fgrep", "rg", "ag"):
            if any(re.fullmatch(r"-[a-zA-Z]*[clLq]|--(?:count|files-with-matches|files-without-match|quiet)", w) for w in words[1:]):
                return None
            words = _without_pattern(words)
            seg = " ".join(words)
    text = NOT_A_FILE.sub("", seg)
    if FULL_RE.search(text) or FULL_CMD.search(text) or ENV_ALONE.search(text) or head == "env" and len(words) == 1 or any(_is_copy(w, cwd, ledger) for w in words):
        return "full"
    if ENV_RE.search(text) or ENV_CMD.search(text):
        return "env"
    return None


def typed_command(line):
    """What the model typed, out of the line Claude Code runs: source SNAPSHOT && eval '<command>' < /dev/null && pwd -P >| FILE."""
    try:
        words = shlex.split(line)
    except ValueError:
        return line
    k = words.index("eval") if "eval" in words[:-1] else -1
    return words[k + 1] if k >= 0 and "pwd -P >| " in line else line


def command_mode(command, cwd=None):
    """How the output of this shell command must be shown."""
    ledger = _ledger()
    # A heredoc body and a pipeline belong together, so one settings read anywhere decides for the whole output.
    modes, segs = [], _segments(command)
    for k, seg in enumerate(segs):
        m = _segment_mode(seg, cwd, ledger)
        if m and not VALUE_TOOL.search(seg) and not any(VALUE_TOOL.search(s) for s in segs[k + 1:k + 2]):
            modes.append(m)
    if "full" in modes:
        return "strict" if SLICES.search(command) else "full"
    return "env" if modes else None


def tool_mode(tool, tool_input, cwd=None):
    """How the result of this tool call must be shown."""
    ti = tool_input if isinstance(tool_input, dict) else {}
    if tool == "Bash":
        return command_mode(str(ti.get("command") or ""), cwd)
    for key in ("file_path", "path", "notebook_path"):
        m = file_mode(ti.get(key), cwd) if isinstance(ti.get(key), str) else None
        if m:
            return m
    if tool in ("Read", "Edit", "Write", "NotebookEdit", "Glob", "Grep", "MultiEdit"):
        return None
    text = NOT_A_FILE.sub("", " ".join(_strings(ti)))
    if tool in ("WebSearch", "Agent", "Task", "Skill", "TodoWrite", "SendMessage", "AskUserQuestion", "ToolSearch", "Workflow"):
        return None                         # prose that may mention a settings file, not a read of one
    if FULL_RE.search(text) or FULL_CMD.search(text):
        return "full"
    return "env" if ENV_RE.search(text) or ENV_CMD.search(text) else None


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


# ---------------------------------------------------------------------------------------------- one line
NUM_LEAD = re.compile(r"[ \t]*\d{1,7}(?:[:\t-]|→)")
LEAD_END = re.compile(r"[:-]\d{1,7}[:-]|[:-](?!\d)|[:-](?=\d)")       # path:12:  path-12-  path:
STRUCTURE = re.compile(r"""^(?:[\s()\[\]{},;]|<\?php|\?>|return\b|array\b|---|\.\.\.|null\b)*$""", re.I)
OPENER = re.compile(r"^\s*(?:array\s*\(|\[|\{|\()\s*$")
_N = r"[A-Za-z_][\w.\-]{0,63}"
_Q = r"\\?[\"']"
PAIR = re.compile(r"""^(?P<head>[\s{\[(,]*(?:(?:export|set|declare[ ]-x|readonly|[-+]|\#|//|;|\*)[ \t]*)*
        (?:(?:define|putenv|ini_set)\s*\(\s*)?)
        (?P<name>\$?(?:""" + _Q + _N + _Q + "|" + _N + r""")(?:\s*\[\s*(?:""" + _Q + _N + _Q + r"""|\d{0,4})\s*\])*)
        (?P<sep>\s*(?:=>|:=|=|:|,)\s*)(?P<rest>.*)$""", re.X | re.S)
TAG = re.compile(r"^(?P<head>\s*<(?P<name>" + _N + r")>)(?P<rest>.*)$", re.S)
JSON_PAIR = re.compile(r"(?P<key>\"" + _N + r"\")(?P<sep>\s*:\s*)(?P<val>\"(?:[^\"\\]|\\.)*\"|-?\d[\d.eE+-]*|true|false|null)")
JSON_LEFT = re.compile(r"(?:[\s{}\[\],]|\"" + _N + r"\"\s*:|" + re.escape(HIDDEN) + r")*")


def _odd_name(name):
    """True when what stands in a name's place looks like a value: a base64 line that ends in =, a random string before a colon."""
    for part in re.findall(r"[A-Za-z0-9]+", name):
        if len(part) >= 16 and re.search(r"\d", part) and re.search(r"[A-Z]", part) and re.search(r"[a-z]", part):
            return True
        if len(part) > 32 or (len(part) >= 20 and len(re.findall(r"\d", part)) >= 4):
            return True
        humps = re.findall(r"[A-Z]?[a-z]+|[A-Z]", part)
        if len(part) >= 12 and not part.isupper() and not part.islower() and len(part) / max(1, len(humps)) < 3:
            return True
    return False


def _full_line(line):
    if STRUCTURE.match(line):
        return line
    if HIDDEN in line or LINE_HIDDEN in line or line.strip() == NOTICE:
        clean = line.replace(HIDDEN, "").replace(LINE_HIDDEN, "")
        if line.strip() == NOTICE or STRUCTURE.match(clean) or _full_line(clean) in (clean, line):
            return line
    if '"' in line and line.lstrip()[:1] in '{["':
        new = JSON_PAIR.sub(lambda m: m.group(0) if _odd_name(m.group("key")) else m.group("key") + m.group("sep") + HIDDEN, line)
        if JSON_LEFT.fullmatch(new) and not any(_odd_name(k) for k in re.findall(r"\"(" + _N + r")\"\s*:", new)):
            return new
    m = TAG.match(line) or PAIR.match(line)
    if not m or _odd_name(m.group("name")):
        return line[:len(line) - len(line.lstrip())] + LINE_HIDDEN
    rest = m.group("rest")
    lead = line[:m.start("rest")]
    if not rest.strip():
        return line
    if OPENER.match(rest):
        return line
    return lead + HIDDEN


ENV_EQ = re.compile(r"(?<![\w$.{/-])(?P<name>[A-Z][A-Z0-9_]{1,63})=(?P<val>[^\n]*)")
ENV_COLON = re.compile(r"^(?P<lead>\s*(?:- +)?[\"']?(?P<name>[A-Z][A-Z0-9_]{1,63})[\"']?\s*:[ \t]+)(?P<val>\S[^\n]*)$")
REF = re.compile(r"\$\{\w+(?::?\?[^}]*)?\}")


def _env_line(line):
    m = ENV_COLON.match(line)
    if m:
        return line if REF.fullmatch(m.group("val").strip().strip("\"',")) else m.group("lead") + HIDDEN
    out, pos = [], 0
    for m in ENV_EQ.finditer(line):
        if m.start() < pos:
            continue
        before = line[m.start() - 1:m.start()]
        end = len(line)
        if before in ("\"", "'"):
            k = m.start("val")
            while k < len(line) and line[k] != before:
                k += 2 if line[k] == "\\" else 1
            end = min(k, len(line))
        val = line[m.start("val"):end]
        if not val or REF.fullmatch(val.strip().strip("\"'")) or val == HIDDEN:
            continue
        out += [line[pos:m.start("val")], HIDDEN]
        pos = end
    # name=value runs to the end of the line, so nothing after it is shown; inside quotes it runs to the closing quote.
    return "".join(out) + line[pos:] if out else line


def _split_lead(line, known=None):
    """(line prefix, the file it names or None, rest) for grep and cat -n prefixes. A path counts only when it is a settings file by name
    or a file that exists here: a value may hold a colon as well."""
    m = NUM_LEAD.match(line)
    if m:
        return line[:m.end()], None, line[m.end():]
    for m in LEAD_END.finditer(line[:400]):
        path = line[:m.start()]
        if not path or re.search(r"[\s'\"=<>|]", path):
            break
        name = os.path.basename(path)
        if FULL_RE.fullmatch(name):
            return line[:m.end()], "full", line[m.end():]
        if ENV_RE.fullmatch(name):
            return line[:m.end()], "env", line[m.end():]
        if "/" in path or "." in path:
            if known is None:
                known = {}
            if path not in known:
                known[path] = os.path.isfile(path)
            if known[path]:
                return line[:m.end()], "other", line[m.end():]
    return "", None, line


class Renderer:
    """Renders lines one after another; SIGNATURE can switch the mode on part way (not in source code, which may only quote one)."""

    def __init__(self, mode, signature=True):
        self.mode = mode
        self.signature = signature
        self.changed = 0
        self.known = {}

    def line(self, line):
        if len(line) > 200000 and self.mode in ("full", "strict"):
            self.changed += 1
            return LINE_HIDDEN
        body = line.rstrip("\r")
        tail = line[len(body):]
        if self.mode == "strict":
            new = body if STRUCTURE.match(body) or body.strip() == NOTICE else LINE_HIDDEN
        else:
            if self.signature and self.mode != "full" and SIGNATURE.search(body[:2000]):
                self.mode = "full"
            lead, by_path, rest = _split_lead(body, self.known)
            mode = {"full": "full", "env": "env", "other": None}.get(by_path, self.mode) if by_path else self.mode
            new = lead + _full_line(rest) if mode == "full" else lead + _env_line(rest) if mode == "env" else body
        if new != body:
            self.changed += 1
        return new + tail


def render(text, mode, signature=True):
    """(text with values hidden, number of lines changed)"""
    r = Renderer(mode, signature)
    new = "\n".join(r.line(x) for x in text.split("\n"))
    return new, r.changed


def render_obj(obj, mode, signature=True, skip=("filePath", "filenames", "type", "mode", "file_path")):
    """render() on every string of a tool result, keeping its shape. File names and the kind of result stay."""
    count = 0
    if isinstance(obj, str):
        return render(obj, mode, signature)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in skip:
                out[k] = v
                continue
            out[k], n = render_obj(v, mode, signature, skip)
            count += n
        return out, count
    if isinstance(obj, list):
        out = []
        for v in obj:
            new, n = render_obj(v, mode, signature, skip)
            out.append(new)
            count += n
        return out, count
    return obj, 0


class NamesOnly:
    """LineFilter's interface (feed, flush_partial, finish) in front of another filter: hide the values first, then mask what is left."""
    MAX_HELD = 1024 * 1024

    def __init__(self, mode, inner, notice=True):
        self.r = Renderer(mode)
        self.inner = inner
        self.buf = b""
        self.broken = False         # part of this line was already shown or dropped: the rest of it is hidden
        self.notice = notice

    def _render(self, raw):
        if self.broken and self.r.mode in ("full", "strict"):
            return LINE_HIDDEN.encode()
        return self.r.line(raw.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")

    def feed(self, data):
        self.buf += data
        if b"\n" not in self.buf:
            if len(self.buf) > self.MAX_HELD:
                out = self._render(self.buf)
                self.buf, self.broken = b"", True
                return self.inner.feed(out)
            return b""
        done, self.buf = self.buf.rsplit(b"\n", 1)
        out = []
        for raw in done.split(b"\n"):
            out.append(self._render(raw) + b"\n")
            self.broken = False
        return self.inner.feed(b"".join(out))

    def flush_partial(self):
        out = b""
        if self.buf:
            out = self.inner.feed(self._render(self.buf))
            self.buf, self.broken = b"", True
        return out + self.inner.flush_partial()

    def finish(self):
        out = b""
        if self.buf:
            out = self.inner.feed(self._render(self.buf))
            self.buf = b""
        out += self.inner.finish()
        if self.notice and self.r.changed and self.r.mode in ("full", "strict"):
            out += (b"" if not out or out.endswith(b"\n") else b"\n") + NOTICE.encode() + b"\n"
        return out

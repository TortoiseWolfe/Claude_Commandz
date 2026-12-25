#!/usr/bin/env python3
"""Settings files are names only: hide every value when a command or a tool touches a settings file (library).

Use when: output that may come from a settings file (config.php, wp-config.php, settings.php, .env, a compose file, docker inspect,
printenv, occ config:list) is about to be shown to a model. secret_scrubber.py masks values whose NAME looks secret; this hides them all.

Jonathan, 23 Dec 2026: "When a lane reads a settings file, it prints only the names of the settings, never the values. Make that a
check, not just a line in the rules."

command_mode(command, cwd)     "full", "strict", "env" or None for a shell command
tool_mode(tool, tool_input)    the same for Read, Grep, Edit, Write, WebFetch and connector (MCP) calls
secret_values(command, cwd)    the values beside secret names in the files a shell command can open, to be masked wherever they show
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
import fnmatch
import glob
import itertools
import os
import re
import shlex
import subprocess
import time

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
REMOTE_FILE = re.compile(_EDGE + r"config\.(?:ya?ml|json|toml|ini)" + _END, re.I)      # on a server or in a container nothing can look into it first
REMOTE = {"ssh", "docker", "podman", "docker-compose", "kubectl", "lxc", "nsenter"}
NOT_A_FILE = re.compile(r"(?:process|import\.meta|os|Deno|Bun)\.env\b", re.I)      # process.env.X is code, not a file

# ---- which commands print settings without naming a file
FULL_CMD = re.compile(r"""\bprintenv\b|\bexport\s+-p\b|\bdeclare\s+-[xp]+\b|/proc/(?:\d+|self|\$\w+|\*)/environ\b
    |\bconfig:(?:list|system:get|app:get|get)\b|\bwp\b[^|;&\n]*\s(?:config|option)\s+(?:list|get|pluck)\b
    |\bdrush\b[^|;&\n]*\s(?:cget|config[:-]get|config[:-]export|cex|sql[:-]conf\w*|vget|variable-get)\b|\bcv\b[^|;&\n]*\s(?:vars:show|setting)
    |\b(?:oc_)?(?:appconfig|preferences)\b|\b\w*wp_options\b|\bcivicrm_setting\b|\bpconfig\b
    |\bheroku\s+config\b|\bvercel\s+env\b|\bsupabase\s+(?:status|secrets)\b|\bkubectl\b[^|;&\n]*\b(?:secrets?|configmaps?|cm)\b
    |\bphp\d*\s+-i\b|\bphpinfo\b""", re.X)
ENV_ALONE = re.compile(r"(?:^|[;&|(\n'\"]|\b(?:exec|ssh|sudo|run)\b[^|;&\n]*?\s)\s*env\s*(?=$|[;&|)}\n'\"<>]|\d>)|(?:^|[;&|({\n])\s*(?:set|export)\s*(?=$|[;&|)}\n<>]|\d>)")            # env with nothing after it prints everything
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
VALUE_TOOL = "settings_value.py"
HERE = os.path.dirname(os.path.realpath(__file__))
# A command that takes file names from somewhere else: ls .env | xargs cat. Then naming a settings file is as good as reading it.
RUNS_NAMES = re.compile(r"(?<![\w./-])(?:xargs|parallel|mapfile|readarray)(?![\w-])|(?<![\w./-])read(?=\s|$)|--files0?-from|/dev/(?:stdout|stderr|tty|fd/|pts/)|/proc/self/fd")
# What may stand behind a quiet command in a pipeline without opening the names it reads.
FILTERS = {"grep", "egrep", "fgrep", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "tee", "cat", "column", "less", "more", "nl", "sed", "awk", "jq"}
OPENS_NAMES = re.compile(r"getline|system\s*\(|\bw?e\b|/[gip\d]*e[gip\d]*(?:['\";\s]|$)|\|\s*&?\s*\"")          # awk and sed can run or open what they read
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


ANYWHERE = "anywhere:"      # a ledger line "anywhere:NAME": a copy made in a folder that could not be worked out
UNKNOWN = "?"               # a folder that could not be worked out: cd "$X", cd inside sh -c "..."
CD_INSIDE = re.compile(r"(?<![\w./-])(?:cd|pushd|chdir)(?=[\s'\"(])|\s(?:-C|--chdir|--cwd)(?=[\s=])(?![\s=]+\d+(?:\s|$))|\s(?:-w|--workdir)[\s=]+['\"]?[/~$.]")


def _folders(segs, cwd):
    """For every command, the folders it may run in: the one the line starts in and every cd before it. All are kept, for
    (cd x); cat y and cd x || cat y run in the first one still."""
    now, out = [cwd or os.getcwd()], []
    for k, seg in enumerate(segs):
        words, sure = _split(seg.text.lstrip(" \t({"))         # (cd x; cat y)   { cd x; cat y; }
        words = words[1:] if words[:1] == ["builtin"] else words
        if words and words[0] in ("cd", "pushd"):
            to = [w.rstrip(")") for w in words[1:] if w == "-" or not w.startswith("-")]
            given = _given_names(segs[:k]) if to and "$" in to[0] else {}          # D=/x; cd "$D"
            to = re.sub(r"\$\{?(\w+)\}?", lambda m: given.get(m.group(1), m.group(0)), to[0]) if to else "~"
            to = os.path.expanduser(os.path.expandvars(to))
            if not sure or len(now) > 32 or re.search(r"[$`*?\[{]", to):
                now = now + [UNKNOWN]
            elif to != "-":
                now = now + [os.path.normpath(os.path.join(f, to)) for f in now if f != UNKNOWN or os.path.isabs(to)]
            now = list(dict.fromkeys(now))
            out.append(tuple(now))
        else:
            if CD_INSIDE.search(seg.whole):         # eval "cd x", ls && cd x inside a word: it may hold for what follows as well
                now = list(dict.fromkeys(now + [UNKNOWN]))
            out.append(tuple(now))
    return out


def _places(word, cwd):
    """(the paths this word can mean, True when it is a relative path in a folder nobody knows). cwd is a folder or what _folders gave."""
    folders = cwd if isinstance(cwd, tuple) else (cwd or os.getcwd(),)
    word = os.path.expanduser(os.path.expandvars(word))
    paths = [os.path.normpath(os.path.join(f, word)) for f in folders if f != UNKNOWN or os.path.isabs(word)]
    return paths, UNKNOWN in folders and not os.path.isabs(word)


def _in_ledger(word, cwd, ledger, kind=""):
    if not ledger or not word or word.startswith("-"):
        return False
    if word.endswith(")") and word.count(")") > word.count("("):      # (cd sub; cat copy.txt)
        word = word.rstrip(")") or word
    paths, lost = _places(word, cwd)
    name = os.path.basename(os.path.normpath(word))
    if any(kind + p in ledger or kind + os.path.realpath(p) in ledger for p in paths) or kind + ANYWHERE + name in ledger:
        return True
    return lost and any(p.startswith(kind) and p.endswith("/" + name) for p in ledger)


def remember_copies(command, cwd=None):
    """Write down where a settings file is being copied to, so a later read of the copy is names only too."""
    ledger, targets = _ledger(), []            # (where to, True when the source holds logins and nothing else)
    whole, copies = False, False
    segs = _parse(command)[0]
    folders = _folders(segs, cwd)
    every = tuple(dict.fromkeys(f for one in folders for f in one)) or (cwd or os.getcwd(),)
    for k, (part, here) in enumerate(zip(segs, folders)):
        seg = part.whole
        words = _words(seg.lstrip(" \t({"))          # (cp .env x)
        if words and ">" in seg or words and os.path.basename(words[0]) in ("cp", "mv", "install", "ln"):
            seen = _on_disk([w for w in words[1:] if not w.startswith("-")], here, ledger, _given_names(segs[:k]))[0]
            seg += "".join(" " + f for f in dict.fromkeys(seen))         # cp prod* x: the names the wildcard stands for
        pieces = [w for w in re.split(r"[\s'\"<>=:]+", seg) + words if w]
        copied = any(_is_copy(w, here, ledger) for w in pieces)
        copies = copies or copied
        if not (FULL_RE.search(seg) or copied):
            continue
        logins = any(NAMELESS.fullmatch(os.path.basename(w.rstrip("\"';)"))) or _logins(w, here, ledger) for w in pieces)
        whole = whole or logins
        targets += [(t, logins) for t in re.findall(r"(?<![0-9&])[0-9]?>{1,2}\|?\s*['\"]?([^\s'\"&|;<>()]+)", seg)]
        head = os.path.basename(words[0]) if words else ""
        if head in ("cp", "mv", "scp", "rsync", "install", "ln") and len(words) > 2:
            targets.append((words[-1], logins))
            targets += [(os.path.join(words[-1].rstrip(")"), os.path.basename(w)), logins) for w in words[1:-1] if _is_copy(w, here, ledger)]     # cp copy.txt folder/
        if head == "docker" and "cp" in words[1:3]:
            targets.append((words[-1], logins))
    if targets or FULL_RE.search(command) or copies:
        for m in re.finditer(r"\btee\s+(?:-a\s+)?['\"]?([^\s'\"&|;<>()-][^\s'\"&|;<>()]*)", command):
            targets.append((m.group(1), whole))
        if whole:                       # cat .netrc | sort > x: the redirect stands in a later part of the same command
            targets += [(t, True) for t in re.findall(r"(?<![0-9&])[0-9]?>{1,2}\|?\s*['\"]?([^\s'\"&|;<>()]+)", command)]
    keep = set()
    for t, logins in targets:
        t = os.path.expanduser(os.path.expandvars(t))
        t = t.rstrip(")") if t.count(")") > t.count("(") else t
        if "$" in t or t.startswith("/dev/") or t in ("-", ".") or FULL_RE.search(t) and not logins:
            continue
        paths, lost = _places(t, every)
        for path in [p for p in paths if not os.path.isdir(p)] + ([ANYWHERE + os.path.basename(os.path.normpath(t))] if lost else []):
            keep.add(path)
            if logins:
                keep.add(LOGINS + path)
    keep -= ledger
    if keep:
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8") as fh:
            fh.write("".join(p + "\n" for p in sorted(keep)))


LOGINS = "logins:"          # a ledger line "logins:PATH": that copy was made from a .pgpass, .netrc or .htpasswd


def _logins(word, cwd, ledger):
    """word is a copy of a file that holds logins and nothing else."""
    return _in_ledger(word, cwd, ledger, LOGINS)


def copy_of_logins(path):
    return _logins(path, None, _ledger())


def _is_copy(word, cwd, ledger):
    return _in_ledger(word, cwd, ledger)


def file_mode(path, cwd=None):
    """The mode for a file by its path."""
    name = os.path.basename(str(path or "").rstrip("/"))
    if FULL_RE.fullmatch(name) or _is_copy(str(path or ""), cwd, _ledger()):
        return "full"
    return "env" if ENV_RE.fullmatch(name) else None


class Segment:
    """One simple command: its text, what stands before it (";", "|", "&&", a line end, "") and the heredoc bodies it is fed."""

    def __init__(self, sep=""):
        self.text, self.sep, self.body = "", sep, ""

    @property
    def whole(self):
        return self.text + "\n" + self.body if self.body else self.text


HEREDOC = re.compile(r"<<(?P<dash>-?)[ \t]*(?P<q>['\"\\]?)(?P<word>[\w.!-]+)(?P=q)?")


def _parse(command):
    """(segments, sure): the command cut at ; & | and line ends outside quotes, comments left out, heredoc bodies kept with their command.
    sure is False when a quote or a heredoc is not closed: then nothing about the parts can be trusted."""
    segs, quote, i, n, sure = [Segment()], "", 0, len(command), True
    waiting = []            # heredocs opened on this line: (segment, end word, may be indented)
    while i < n:
        c, seg = command[i], segs[-1]
        if c == "\\" and quote != "'":
            seg.text += command[i:i + 2]
            i += 2
            continue
        if quote:
            quote = "" if c == quote[-1:] else quote
        elif c in "'\"":
            quote = "$'" if c == "'" and command[i - 1:i] == "$" else c        # $'it\'s' knows \', 'it' does not
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()") and "${" not in seg.text[seg.text.rfind("}") + 1:]:
            while i < n and command[i] != "\n":
                i += 1
            continue
        elif c == "<" and command[i:i + 3] == "<<<":
            seg.text += "<<<"
            i += 3
            continue
        elif c == "<" and HEREDOC.match(command, i) and "((" not in seg.text[seg.text.rfind("))") + 1:]:
            m = HEREDOC.match(command, i)
            waiting.append((seg, m.group("word"), bool(m.group("dash"))))
            seg.text += m.group(0)
            i = m.end()
            continue
        elif c == "\n" and waiting:
            i += 1
            for owner, word, dash in waiting:
                closed = False
                while i < n and not closed:
                    end = command.find("\n", i)
                    end = n if end < 0 else end
                    line = command[i:end]
                    i = end + 1
                    closed = (line.lstrip("\t") if dash else line) == word
                    if not closed:
                        owner.body += line + "\n"
                sure = sure and closed
            waiting = []
            segs.append(Segment("\n"))
            continue
        elif c in ";|&\n" and not (c == "&" and (command[i - 1:i] in ("<", ">") or command[i + 1:i + 2] == ">")) and not (c == "|" and command[i - 1:i] == ">"):
            k = i
            while k < n and command[k] in ";|&":
                k += 1
            k = max(k, i + 1)
            segs.append(Segment(command[i:k]))
            i = k
            continue
        seg.text += c
        i += 1
    # An empty part between two separators (a line end after a pipe) hands its separator on: "cat .env |<line end> tool" is a pipeline.
    out, carried = [], ""
    for seg in segs:
        if not seg.text.strip():
            carried = carried if carried.startswith("|") and carried != "||" and seg.sep == "\n" else carried + seg.sep
            continue
        if carried:
            seg.sep = carried if seg.sep == "\n" else carried + seg.sep
            carried = ""
        out.append(seg)
    for seg in out:
        if "git" in seg.text and "grep" in seg.text:
            seg.text = _git_grep(seg.text)
    return out, sure and not quote and not waiting


TOKEN = re.compile(r"(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\\.|\$\([^()]*\)|[^\s\"'\\])+", re.S)
GIT_WORD = r"(?:\"(?:\\.|[^\"\\])*\"|'[^']*'|\\.|[^\s\"'\\;|&<>])+"
GIT_GREP = re.compile(r"(?<![\w./=-])(?:[\w./-]*/)?git(?P<how>(?:\s+(?:-[Cc]\s+%s|--(?:git-dir|work-tree|namespace)[ =]%s|-[-\w]+(?:=%s)?))*)\s+grep(?=\s|$)" % (GIT_WORD, GIT_WORD, GIT_WORD))
# what only git's own search takes and what does not change which lines it finds; with a value of its own, and without
GIT_ONLY_VALUE = re.compile(r"--(?:max-depth|threads)")
GIT_ONLY = re.compile(r"--(?:cached|untracked|no-index|no-exclude-standard|exclude-standard|recurse-submodules|recursive|no-recursive|textconv|no-textconv|break|column|full-name|function-context"
                      r"|show-function|all-match|max-depth=.*|threads=.*)|-[pWr]")
GIT_OPENS = re.compile(r"-[A-Za-z]*O.*|--op.*", re.S)      # it hands the files to a program: never tried, and what that shows is not known
IN_GIT = "--exclude-dir=.searched-by-git"           # a mark for _search: plain grep takes it and leaves nothing out for it. @REVISION may follow
REVISION = re.compile(r"[\"']?((?:HEAD|FETCH_HEAD|ORIG_HEAD|main|master|origin/[\w./-]+|[0-9a-f]{7,40}|stash@.*)(?:[~^@{].*)?)[\"']?")


def _git_grep(text):
    """git -C DIR grep -h x a.md as the search it is: grep -r --exclude-dir=.searched-by-git -h x DIR/a.md. All that is known of grep then holds for it."""
    quotes = [m.span() for m in re.finditer(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", text)]
    at = next((m for m in GIT_GREP.finditer(text) if not any(a < m.start() < b for a, b in quotes)), None)
    if not at:
        return text
    top, was = "", "?" if re.search(r"\s--(?:git-dir|work-tree|namespace)\b", at.group("how")) else ""
    for m in re.finditer(r"\s-C\s+(%s)" % GIT_WORD, at.group("how")):
        top = m.group(1) if not top or re.match(r"[\"']?[/~$]", m.group(1)) else top + "/" + m.group(1)
    rest, tail = text[at.end():], ""
    bare = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'|\\.", lambda m: "_" * len(m.group(0)), rest)
    while bare.rstrip().endswith(")") and bare.count(")") > bare.count("("):          # ( cd x; git grep y )
        cut = len(bare.rstrip()) - 1
        rest, bare, tail = rest[:cut], bare[:cut], rest[cut:] + tail
    words, options, paths, k, pattern, closed, only, maybe = TOKEN.findall(rest), [], [], 0, "", False, [], []
    given = any(re.match(r"-[A-Za-z]*[ef]|--(?:regexp|file)\b", w) for w in words)
    while k < len(words):
        w = words[k]
        k += 1
        if re.match(r"\d?[<>]|&>", w):
            tail = " " + w + (" " + words[k] if re.fullmatch(r"(?:\d?[<>]+\|?|&>>?)", w) and k < len(words) else "") + tail
            k += bool(re.fullmatch(r"(?:\d?[<>]+\|?|&>>?)", w))
        elif w == "--" and not closed:
            closed, was, paths = True, was or " ".join(paths), []              # what stands before it are revisions
        elif closed or not w.startswith("-") or w == "-":
            if not given and not pattern:
                pattern = w
            else:
                paths.append(w)
        elif GIT_OPENS.fullmatch(w):
            was = "?"
        elif GIT_ONLY_VALUE.fullmatch(w):
            k += 1
        elif GIT_ONLY.fullmatch(w):
            was = was or w if w == "--cached" else was
        elif w == "--name-only":
            options.append("-l")
        elif re.fullmatch(r"-[A-Za-z]*[ABCmef]|--(?:regexp|file|after-context|before-context|context|max-count)", w) and k < len(words):
            options += [w, words[k]]
            k += 1
        else:
            options.append(re.sub(r"^(-[^-ABCmef]*?)[pWr]+", r"\1", w) if re.fullmatch(r"-[A-Za-z]+", w) else w)
    if not closed:                      # a word that can only be a revision is no file
        was = was or " ".join(p for p in paths if REVISION.fullmatch(p) or re.fullmatch(r"[\"']?[^\"':]+:.*", p))
        paths = [p for p in paths if not REVISION.fullmatch(p) and not re.fullmatch(r"[\"']?[^\"':]+:.*", p)]
        maybe = [p.strip("\"'") for p in paths if re.fullmatch(r"[\"']?[^\s$`\"'*?\[\]\\:,=./~-][^\s$`\"'*?\[\]\\:,=]*[\"']?", p)]       # a branch, or a file: _search looks
    paths = [p for p in paths if not re.match(r"[\"']?:[!^]", p)]
    for n, p in enumerate(paths):
        if re.match(r"[\"']?:", p):
            paths[n], only = ".", only + [""]
        elif re.search(r"[*?\[]", p):   # git's own wildcard: it goes into every folder below
            front, _, name = p.strip("\"'").rpartition("/")
            front = re.split(r"[*?\[]", front)[0].rpartition("/")[0] if re.search(r"[*?\[]", front) else front
            paths[n], only = shlex.quote(front or "."), only + [name]
    if only and len(only) == len(paths) and all(only):
        options += ["--include=" + shlex.quote(x) for x in only]
    paths = [p if not top or re.match(r"[\"']?[/~]", p) else top + "/" + p for p in dict.fromkeys(paths)] or [top or "."]
    mark = [] if re.search(r"--(?:no-index|no-exclude-standard|recurse-submodules)\b", bare) else [IN_GIT + ("@" + (was if PLAIN_REVISION.fullmatch(was) else "?") if was else "") + ("=" + shlex.quote(",".join(maybe)) if maybe else "")]
    return text[:at.start()] + " ".join(["grep", "-r"] + mark + options + ([pattern] if pattern else []) + paths) + tail


def _split(seg):
    """(words after sudo, VAR=x and the like, True when the quoting could be read)"""
    lead = LEAD_WORD.match(seg)
    seg = seg[lead.end():] if lead else seg
    try:
        return shlex.split(seg), True
    except ValueError:
        return seg.split(), False


def _words(seg):
    return _split(seg)[0]


# grep, rg: one-letter options that take a value, and long options that take none
_GREP_ARGS = {"grep": "ABCmdD", "egrep": "ABCmdD", "fgrep": "ABCmdD", "rg": "ABCmtTjMrEdg"}
_GREP_PLAIN = re.compile(r"--(?:recursive|dereference-recursive|line-number|ignore-case|no-ignore-case|no-messages|with-filename|no-filename|word-regexp"
                         r"|line-regexp|extended-regexp|fixed-strings|perl-regexp|basic-regexp|invert-match|text|binary|hidden|no-ignore(?:-\w+)*|follow"
                         r"|multiline|only-matching|line-buffered|no-heading|heading|pcre2|smart-case|null|color|colour|initial-tab|byte-offset)")
_GREP_QUIET = re.compile(r"--(?:count|files-with-matches|files-without-match|quiet|silent)")


def _grep_words(words):
    """(words, prints): a search command's words without its pattern (grep '\\.env' src looks FOR the name, it does not read the file), and
    False when it prints no line. When an option is not known every word is kept: a file taken for a pattern would be a leak."""
    head = os.path.basename(words[0])
    takes = _GREP_ARGS.get(head)
    if takes is None:
        return words, True
    out, prints, pattern, positional, rest = [words[0]], True, False, [], list(words[1:])

    def value(given):
        return given if given else rest.pop(0) if rest else ""
    while rest:
        w = rest.pop(0)
        if w == "--":
            positional += rest
            break
        if w.startswith("--"):
            name, eq, val = w.partition("=")
            if name == "--regexp":
                pattern = True
                value(val)
            elif name == "--file":
                pattern = True
                out.append(value(val))
            elif name in ("--include", "--glob", "--iglob"):
                val = value(val)
                out += [] if val.startswith("!") else [val]
            elif _GREP_QUIET.fullmatch(name):
                prints = False
            elif not (eq or _GREP_PLAIN.fullmatch(name)):
                return words, True
        elif w.startswith("-") and len(w) > 1:
            for k, ch in enumerate(w[1:], 2):
                if ch == "e":
                    pattern = True
                    value(w[k:])
                elif ch == "f":
                    pattern = True
                    out.append(value(w[k:]))
                elif ch == "g" and head == "rg":
                    val = value(w[k:])
                    out += [] if val.startswith("!") else [val]
                elif ch in takes:
                    value(w[k:])
                else:
                    if ch in "clq" or ch == "L" and head != "rg":
                        prints = False
                    continue
                break
        else:
            positional.append(w)
    return out + positional[0 if pattern else 1:], prints


# Quiet commands that do print what is in the file when asked to.
LOUD_OPTION = {"file": r"-\w*f|--files-from", "cmp": r"-\w*[lb]|--(?:verbose|print-bytes)", "rsync": r"--files-from", "sha256sum": r"-\w*c|--check",
               "md5sum": r"-\w*c|--check", "command": r"(?![-])", "pytest": r"-\w*[sv]"}


def _loud(words):
    rx = LOUD_OPTION.get(os.path.basename(words[0]))
    return bool(rx) and any(re.match(rx, w) for w in words[1:])


def _is_value_tool(seg):
    """The whole command is [python3] ~/.claude/scripts/settings_value.py FILE NAME: nothing else on it can print."""
    words, sure = _split(re.sub(r"\s2>(?:&1|/dev/null)(?=\s|$)", " ", seg.text))
    if not sure or seg.body or re.search(r"[<>`]|\$\(", " ".join(words)) or LEAD_WORD.match(seg.text).group(0).strip():
        return False
    if words and re.fullmatch(r"(?:/usr/bin/)?python3?", words[0]):
        words = words[1:]
    if len(words) != 3 or words[1].startswith("-") and words[1] != "-" or os.path.basename(words[0]) != VALUE_TOOL:
        return False
    folder = os.path.dirname(os.path.expanduser(os.path.expandvars(words[0])))
    live = os.path.join(os.path.expanduser("~"), ".claude", "scripts")
    return os.path.isabs(folder) and os.path.normpath(folder) in (live, HERE)


# The only commands that may hand a settings file to settings_value.py. Each prints the text to its output and nothing of it to its errors.
# No sed, awk, interpreter or sh -c: those can write to the screen past the pipe.
_WORD = r"[\w./:@+,~-]+"
FEEDERS = re.compile(r"(?:cat(?: (?!-)" + _WORD + r")+|docker (?:container )?inspect(?: (?!-)" + _WORD + r")+"
                     r"|(?:docker exec (?:(?:-i|-u (?!-)" + _WORD + r"|--user (?!-)" + _WORD + r") )*(?!-)" + _WORD + r" )?(?:php )?(?:(?!-)[\w./-]*/)?occ config:list(?: (?!-)" + _WORD + r")*)")
# files where a value has no name beside it, or a login name in its place
NAMELESS = re.compile(r"\.?(?:pgpass|netrc|htpasswd)(?:[.~-][\w.~-]*)?", re.I)
# What may stand on the same command line as the tool. Nothing here can set a variable, so ~ and $HOME still lead to the real tool. A list of
# what is allowed, not of what is not: read HOME, printf -v HOME, for HOME in, unset HOME and the next one nobody thought of all stay out.
BESIDE = {"cd", "ls", "pwd", "date", "true", "echo", "wc", "head", "tail", "grep", "sort", "uniq", "cat", "stat"}
SETS_A_NAME = re.compile(r"`|\$\(|\$\{|\$\[|<\(|>\(")
REDEFINES = re.compile(r"\(\s*\)|\b(?:function|alias|enable|hash|source|eval|trap)\b|(?:^|[\s;&|(])\.\s|\b(?:PATH|BASH_ENV|LD_PRELOAD|PYTHON\w*)=")


def _harmless_beside(seg):
    """This command cannot change what the word python3, ~ or $HOME means to the commands after it, and writes no file: echo x > the tool
    itself, sort -o, uniq IN OUT would put another program in its place."""
    text = re.sub(r"\s(?:2>&1|[12]?>\s?/dev/null)(?=\s|$)", " ", seg.text)
    words, sure = _split(text)
    if ">" in text or not sure or not words:
        return False
    if words[0] in ("sort", "uniq") and re.search(r"[{}*?\[\]$`~]", text):
        return False                    # sort {-o,FILE} a: the shell makes other words of it
    if words[0] == "sort" and not all(re.fullmatch(r"-[bdfghinMRrsuVz]+|-[kt]\S*|[^-].*", w) for w in words[1:]):
        return False                    # -o FILE writes, --compress-program runs one
    if words[0] == "uniq" and not all(re.fullmatch(r"-[cdiuDz]+|-[fsw]\d+", w) for w in words[1:]):
        return False
    return not LEAD_WORD.match(seg.text).group(0).strip() and words[0] in BESIDE and not SETS_A_NAME.search(seg.whole)


def _feeds_only(seg, cwd=None, ledger=()):
    """This command is on the short list above, so all it prints of the file goes into the pipe behind it."""
    text = re.sub(r"\s2>(?:&1|/dev/null)(?=\s|$)", " ", seg.text)
    if seg.body or re.search(r"[\\'\"$`<>*?\[\]{}()#=\n]", text):
        return False
    words = text.split()
    return bool(FEEDERS.fullmatch(" ".join(words))) and not any(
        NAMELESS.fullmatch(os.path.basename(w)) or _logins(w, cwd, ledger) or re.match(r"/(?:dev|proc)(?:/|$)", os.path.normpath(w)) for w in words[1:])


# A script that prints every setting it was started with: print(os.environ), console.log(process.env), node -p process.env
DUMPS_ENV = re.compile(r"""(?:print\w*|log|dir|dumps?|stringify|write|var_dump|print_r|inspect|str|repr|dict)\s*\(\s*(?:os\.environ|process\.env|\$_ENV|\$_SERVER|getenv\(\s*\))\s*[),]
    |os\.environ\.(?:items|values|copy)\(|Object\.(?:entries|values)\(\s*process\.env\s*\)|-p\s+['"]?process\.env['"]?\s*(?:$|[;&|)\n<>]|\d>)
    |Deno\.env\.toObject|\bENV\.(?:to_h|inspect|each)\b|%ENV\b""", re.X)
DOT_NAMES = (".env", ".env.local", ".env.production", ".netrc", ".pgpass")


def _glob_hits(word):
    """cat .en*  cat .e?v: a wildcard in a name that starts with a dot and fits a settings file."""
    name = os.path.basename(word)
    return name.startswith(".") and bool(re.search(r"[*?\[]", name)) and any(fnmatch.fnmatchcase(x, name) for x in DOT_NAMES)


def _reads_settings(text, words, cwd, ledger):
    text += "\n" + " ".join(words)         # and as the shell reads it: .e''nv and .\\env are .env
    dumps, text = DUMPS_ENV.search(text), NOT_A_FILE.sub("", text)
    inside = [p for w in words for p in re.split(r"[\s'\"<>=:;|&()]+", w)] if ledger else []      # sh -c 'cd x; cat copy.txt'
    if dumps or any(_glob_hits(w) for w in words):
        return "full"
    if "*" in text:
        text += "\n" + text.replace("*", "")         # docker-compose*.yml  *.env*
    if (FULL_RE.search(text) or FULL_CMD.search(text) or ENV_ALONE.search(text) or words and os.path.basename(words[0]) == "env" and len(words) == 1
            or any(_is_copy(w, cwd, ledger) for w in words + inside)):
        return "full"
    if words and os.path.basename(words[0]) in REMOTE and REMOTE_FILE.search(text):
        return "full"
    return "env" if ENV_RE.search(text) or ENV_CMD.search(text) else None


# ---- settings files a command opens without naming them: cat prod*, grep -rh X ., find . -exec cat {} +, cat $(ls)
SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "eval"}
GREPS = {"grep", "egrep", "fgrep", "rg", "ag"}
MOST_SECONDS = 2.0                      # for one look at the disk; what takes longer counts as holding a settings file
UNSEEN = "/could/not/look/.env"         # stands for the settings file that may be there
NOT_NOW = "/could/not/look/then/"       # and in front of the name of a file as it was in another commit
LISTED = re.compile(r"(?:\$\((?!\()|`)\s*((?:ls|find|fd|rg|grep|git\s+(?:-\S+\s+(?:\S+\s+)??){0,4}?(?:ls-files|grep))\b(?:\\.|[^`\\])*?)(?:\)|`)")
NO_PREFIX = re.compile(r"-[a-zA-Z]*h[a-zA-Z]*|--no-filename")
CUTS_PREFIX = re.compile(r"(?<![\w./-])(?:sed|perl|python3?|node|ruby)(?![\w-])")
FROM_THE_START = re.compile(r"\bcut\s+-[cb]\s*1?-\d+")         # cut -c1-200 leaves the file's name in front
NO_SETTINGS = re.compile(r"[^/]*\.(?:md|py|sh|tsx?|jsx?|mjs|cjs|html?|css|scss|rs|go|svg|png|jpe?g|pdf|vue|jsonl)")
CODE_GLOB = re.compile(r"glob\w*\(\s*[rfb]?['\"]([^'\"]+)['\"]")
XARGS_VALUE = re.compile(r"-[InPLsdaE]|--(?:max-args|max-procs|replace|delimiter|arg-file|max-lines)")


def _braces(word, most=64):
    """prod.{env,txt} as the shell opens it."""
    out = [word]
    while len(out) < most:
        k = next((k for k, w in enumerate(out) if re.search(r"(?<!\$)\{[^{}]*,[^{}]*\}", w)), None)
        if k is None:
            break
        m = re.search(r"(?<!\$)\{([^{}]*,[^{}]*)\}", out[k])
        out[k:k + 1] = [out[k][:m.start()] + one + out[k][m.end():] for one in m.group(1).split(",")]
    return out


_THEN = []                              # and here the texts of files as they were in another commit
_EVERY = False                          # True while secret_values looks for every file that could hold a password, not for settings files alone


def _is_settings(path, ledger):
    name = os.path.basename(path)
    if _EVERY:
        return not NO_SETTINGS.fullmatch(name)
    return bool(FULL_RE.fullmatch(name) or ENV_RE.fullmatch(name) or ledger and _in_ledger(path, "/", ledger))


def _on_disk(words, cwd, ledger, given=None):
    """(settings files that the wildcards in these words open, how many files they open in all)."""
    found, opens = [], {}
    for word in words:
        word = re.sub(r"\$\{?(\w+)\}?", lambda m: (given or {}).get(m.group(1), m.group(0)), word)
        for one in _braces(word):
            if one == word and not re.search(r"[*?\[]", one):
                continue
            for n, path in enumerate(_places(one, cwd)[0]):
                hits = list(itertools.islice(glob.iglob(path), 20000)) if len(path) < 1000 else []
                opens[n] = opens.get(n, 0) + len(hits)
                found += [h for h in hits if _is_settings(h, ledger) and not os.path.isdir(h)]
    return found, _fewest(opens.values())


def _fewest(counts):
    """How many files a command opens at the least, when it may run in more than one folder: one file alone is printed without its name."""
    return min((n for n in counts if n), default=0)


def _no_prefix(words):
    """This search leaves the file's name off its lines. rg says -I for it, which means something else to grep."""
    return any(NO_PREFIX.fullmatch(w) or os.path.basename(words[0]) == "rg" and re.fullmatch(r"-[a-zA-Z]*I[a-zA-Z]*", w) or w == "--nofilename" for w in words[1:])


def _follows(words):
    """This search also goes into folders that a link points to."""
    rg = os.path.basename(words[0]) == "rg"
    return any(re.fullmatch(r"-[a-zA-Z]*L[a-zA-Z]*|--follow" if rg else r"-[a-zA-Z]*R[a-zA-Z]*|--dereference-recursive", w) for w in words[1:])


def _never_settings(pattern, ledger):
    """No settings file, and no copy of one, has a name that fits this: *.md, chrome-headless-shell."""
    if any(fnmatch.fnmatchcase(os.path.basename(p), pattern) for p in ledger):
        return False
    return bool(NO_SETTINGS.fullmatch(pattern)) or not re.search(r"[*?\[$`]", pattern) and not _is_settings(pattern, ())


def _below(folder, ledger, deep=True, hidden=True, only=(), follow=False):
    """Settings files in a folder and below it, and UNSEEN when a part of it cannot be looked into. only: --include patterns."""
    if only and all(_never_settings(x, ledger) for x in only):
        return []
    end, out, todo, seen = time.time() + MOST_SECONDS, [], [folder], set()
    while todo:
        if time.time() > end:
            return out + [UNSEEN]
        here = todo.pop()
        if follow:
            real = os.path.realpath(here)
            if real in seen:
                continue
            seen.add(real)
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    if e.name.startswith(".") and not hidden:
                        continue
                    if e.is_dir(follow_symlinks=follow):
                        todo += [e.path] if deep else []
                    elif _is_settings(e.path, ledger):
                        out.append(e.path)
        except PermissionError:
            out.append(UNSEEN)          # sudo can
        except OSError:
            continue
    return out


def _dash_word_is_a_value(words):
    """grep -e -s, grep -- -s: the last word looks like an option and is a pattern or a file."""
    takes = _GREP_ARGS.get(os.path.basename(words[0])) or ""
    for k, w in enumerate(words[1:-1], 1):
        if w == "--":
            return any(x.startswith("-") for x in words[k + 1:])
        if re.fullmatch(r"-[A-Za-z]+", w) and w[-1] in takes + "ef" and not any(c in takes + "ef" for c in w[1:-1]) and words[k + 1].startswith("-"):
            return True
    return False


def _search(words, targets, cwd=None, seconds=None):
    """The files among or below these targets in which this grep or rg finds a line, or None when that cannot be tried. It runs the search itself, for names only."""
    head = os.path.basename(words[0])
    args = list(words[1:])
    if head not in ("grep", "egrep", "fgrep", "rg") or any(re.search(r"\$[A-Za-z_{(]|`|\x01", w) or w.startswith("--") and len(w) > 2 and not (
            _GREP_PLAIN.fullmatch(w) or _GREP_QUIET.fullmatch(w) or re.match(r"--(?:in|ex)clude(?:-dir)?=", w)) for w in args):
        return None
    if any(re.match(r"-[A-Za-z]*f", w) for w in args):
        return None                     # -f words.txt: a file it reads its patterns from, which is not one it searches
    if any(args.count(w) > 1 for w in _grep_words(words)[0][1:]) or _dash_word_is_a_value(words):
        return None
    if any(w == "--files-without-match" or head != "rg" and re.fullmatch(r"-[A-Za-z]*L[A-Za-z]*", w) for w in args):
        return None                     # the files it does NOT find a line in
    if head != "rg":                    # -s would hide which files it could not open
        args = [w for w in (re.sub(r"^(-[^-ABCmdDe]*?)s", r"\1", w) for w in args) if w != "-"]
    args = [w for w in args if w != "--no-messages"]
    keep = _includes(words)
    for w in reversed(_grep_words(words)[0][1:]):
        if w in keep:
            keep.remove(w)
        elif w in args:
            del args[len(args) - 1 - args[::-1].index(w)]
    args = [w for w in args if not _GREP_QUIET.fullmatch(w)]
    run, extra, only, was = [head], {}, [], ""
    if any(w.startswith(IN_GIT) for w in args):         # the files git keeps, and not what lies beside them
        only = [w.split("=", 1)[1] for w in args if w.startswith("--include=")]
        was, _, maybe = next(w for w in args if w.startswith(IN_GIT))[len(IN_GIT):].lstrip("@").partition("=")
        args = [w for w in args if w != "-r" and not w.startswith(("--include=", IN_GIT))]
        if not _only_searches(args):
            return None
        run, extra = ["git", "-c", "core.fsmonitor=false", "-c", "core.pager=cat", "grep", "--no-textconv", "--untracked"], {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"}
        if cwd is None and targets:
            cwd = targets[0] if os.path.isdir(targets[0]) else os.path.dirname(os.path.abspath(targets[0]))
        for w in maybe.split(",") if maybe else []:
            if not os.path.lexists(os.path.join(cwd or ".", w)) and not any("/" + w.strip("/") + "/" in t + "/" for t in targets):
                was = "?" if was else w         # no file of that name: a branch or a tag
    first = ["--no-config", "-l", "-0"] if head == "rg" else ["-l", "-z"] if run[0] == "git" else ["-l", "-Z"]
    out, end = [], time.time() + (MOST_SECONDS if seconds is None else seconds)
    for k in range(0, len(targets), 500):
        try:
            r = subprocess.run(run + first + args + (["--"] if run[0] == "git" else []) + targets[k:k + 500], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=max(0, end - time.time()),
                               env=dict(os.environ, LANGUAGE="C", LC_MESSAGES="C", **extra, **({"LC_ALL": "", "LC_CTYPE": os.environ["LC_ALL"]} if os.environ.get("LC_ALL") else {})))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if r.returncode > 1 and not r.stdout and not re.search(rb"No such file|Permission denied|Is a directory", r.stderr):
            return None                 # a pattern or an option it does not take
        names = r.stdout.split(b"\0") + re.findall(rb"^\w*(?:grep|rg): (.*?): (?:Permission denied|IO error[^\n]*Permission denied)", r.stderr, re.M)     # sudo grep finds a line there
        out += [os.path.normpath(os.path.join(cwd or os.getcwd(), os.fsdecode(n))) for n in names if n.strip()]
    if only:
        out = [n for n in out if any(fnmatch.fnmatchcase(os.path.basename(n), x) for x in only)]
    if was and not _as_it_was(was, targets, cwd):
        then = _as_they_were(was, first + args, targets, cwd) if was != "?" else None
        out += [UNSEEN] if then is None else [NOT_NOW + n for n in then]
    return out


def _only_searches(args):
    """These options of git grep choose what is found and how it is shown. -O names a program that git would start, also in the middle of -nOsh."""
    k = 0
    while k < len(args):
        if args[k].startswith("-") and not args[k].startswith("--"):
            m = re.fullmatch(r"-[hHinIwvEFGPaoclqz0-9]*([ABCme](.*))?", args[k], re.S)
            if not m:
                return False
            k += bool(m.group(1) and not m.group(2))
        k += 1
    return True


PLAIN_REVISION = re.compile(r"--cached|[A-Za-z0-9_@][\w./~^@{}:+-]*")        # never an option: git would take -Oprogram and start it


def _as_they_were(revision, args, targets, cwd):
    """The names of the files in which git grep finds a line in this commit, or in what is staged, and None when that cannot be told. For secret_values their
    texts go to _THEN."""
    if not PLAIN_REVISION.fullmatch(revision):
        return None
    staged = revision == "--cached"
    def git(*a):
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.pager=cat", *a], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=MOST_SECONDS, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1"))
    try:
        found = git("grep", "--no-textconv", "--full-name", *([revision] if staged else []), *args, *([] if staged else [revision]), "--", *targets[:500])
        names = [n for n in found.stdout.split(b"\0") if n]
        for name in names[:50] if _EVERY else ():
            text = git("cat-file", "blob", (b":" if staged else b"") + name).stdout.decode("utf-8", "replace")
            if len(text) <= MOST_TEXT and "\0" not in text:
                _THEN.append(text)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if found.returncode > 1:
        return None
    return [os.fsdecode(n if staged else n[len(revision) + 1:]) for n in names]


def _as_it_was(revision, targets, cwd):
    """These files and folders stand on the disk as they are in this revision, or in what is staged."""
    if not PLAIN_REVISION.fullmatch(revision):
        return False
    try:
        return not git_names("diff", ([] if revision == "--cached" else [revision]) + ["--"] + targets[:500], cwd).strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _grep_finds(words, files, cwd):
    """Those of the files in which this search finds a line; all of them when that cannot be tried."""
    found = _search(words, files, cwd) if files and not any(f.startswith((UNSEEN, NOT_NOW)) for f in files) else None
    return files if found is None else found


def _opened(reader, files, total, cwd, cut):
    """Which of these settings files the reader shows. reader: its words, or None when it is not known. cut: something later in the line
    takes the file's name off a search result."""
    if reader is None or not files:
        return files
    if not reader:
        return []                       # xargs with nothing after it prints the names
    head = os.path.basename(reader[0])
    if head in QUIET and not _loud(reader) or head == "git" and reader[1:2] and reader[1] in QUIET_GIT:
        return []
    if head in GREPS:
        if not _grep_words(reader)[1]:
            return []
        if total > 1 and not cut and not _EVERY and not _no_prefix(reader):
            return []                   # every line starts with its file, and is judged by that
        return _grep_finds(reader, files, cwd)
    return files


IN_GROUPS = re.compile(r"-[0rtpxo]*[nLlIis].*|--(?:max-args|max-lines|max-chars|replace)(?:=.*)?")


def _in_groups(words):
    """This xargs may start its command for one name alone: -n1, -I{}, and -n 50, whose last group may be one. parallel always does."""
    if os.path.basename(words[0]) == "parallel":
        return True
    options = words[:len(words) - len(_after_xargs(words))]
    return any(IN_GROUPS.fullmatch(w) for w in options[1:])


def _after_xargs(words):
    k = 1
    while k < len(words) and words[k].startswith("-"):
        k += 2 if XARGS_VALUE.fullmatch(words[k]) else 1
    return words[k:]


def _find_lists(words, cwd, ledger):
    """[(reader or [] for a file whose name is only printed, settings files, how many in all)] for a find command."""
    test, readers, k = ["find"], [], 1
    named = [words[j + 1] for j, w in enumerate(words[:-1]) if w in ("-name", "-iname")]
    none = named and "!" not in words and "-not" not in words and "\\!" not in words and ("-o" not in words or len(named) > words.count("-o")) and all(_never_settings(x, ledger) for x in named)
    while k < len(words):
        w = words[k]
        if w in ("-exec", "-execdir", "-ok", "-okdir"):
            end = next((j for j in range(k + 1, len(words)) if words[j] in (";", "\\;", "+")), len(words))
            readers.append(words[k + 1:end])
            test.append("-print0")
            k = end
        elif w in ("-print", "-print0", "-ls", "-delete", "-prune") or w in ("-printf", "-fprint", "-fls", "-fprintf", "-fprint0"):
            test.append({"-prune": "-prune", "-print": "-print0", "-print0": "-print0"}.get(w, "-true"))
            k += {"-printf": 1, "-fprint": 1, "-fls": 1, "-fprint0": 1, "-fprintf": 2}.get(w, 0)
        else:
            test.append({"\\(": "(", "\\)": ")", "\\!": "!"}.get(w, os.path.expanduser(w)))
        k += 1
    if "-print0" not in test:
        test.append("-print0")
    files, opens = [], []
    if none:
        return readers, files, 0
    for here in cwd if isinstance(cwd, tuple) else (cwd or os.getcwd(),):
        if here == UNKNOWN or not os.path.isdir(here):
            continue
        try:
            if any(re.search(r"\$[A-Za-z_{(]|`", w) for w in test):
                raise OSError
            got = subprocess.run(test, cwd=here, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=MOST_SECONDS, env=dict(os.environ, LC_ALL="C"))
        except (OSError, ValueError, subprocess.SubprocessError):
            files = files + [UNSEEN]
            continue
        names = [os.path.normpath(os.path.join(here, os.fsdecode(n))) for n in got.stdout.split(b"\0") if n]
        opens.append(len(names))
        files += [UNSEEN] if b"Permission denied" in got.stderr else []       # sudo find can
        files += [n for n in names if _is_settings(n, ledger) and not os.path.isdir(n)]
    return readers, files, _fewest(opens)


def _names_in(folder, hidden):
    try:
        return sum(1 for n in os.listdir(folder) if hidden or not n.startswith("."))
    except OSError:
        return 0


def _names_printed(words, cwd):
    """How many names git ls-files or rg --files prints: it is run to count them. 1 when that cannot be told, as one file alone is read without its name."""
    head, rest = os.path.basename(words[0]), words[3:] if words[1:2] == ["-C"] else words[1:]
    plain = r"-[a-zA-Z.]+|--(?:files|hidden|no-ignore|cached|others|modified|exclude-standard|glob=.*)"
    if any(re.search(r"[$`\x01]", w) for w in words) or not (head == "git" and rest[:1] == ["ls-files"] or head == "rg" and "--files" in rest) or any(w.startswith("-") and not re.fullmatch(plain, w) for w in rest):
        return 1                        # it runs before anyone allowed the command, so nothing but a list is run: no fd -x, no rg --pre
    words, counts = [head] + words[1:], []
    for here in cwd if isinstance(cwd, tuple) else (cwd,):
        try:
            if here == UNKNOWN:
                counts.append(1)
            elif head == "git":
                counts.append(len(git_names("ls-files", rest[1:], os.path.join(here or "", os.path.expanduser(words[2]) if words[1] == "-C" else "") or None).splitlines()))
            else:                       # --no-config: a settings file of rg could name a program to run
                counts.append(len(subprocess.run(["rg", "--no-config"] + rest, cwd=here, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=MOST_SECONDS).stdout.splitlines()))
        except (OSError, ValueError, subprocess.SubprocessError):
            return 1
    return min(counts, default=1)


def _listed(words, cwd, ledger, given):
    """(settings files whose names this command prints, how many names in all): ls, find, git ls-files, grep -l."""
    head, hits = os.path.basename(words[0]) if words else "", []
    if head == "find":
        return _find_lists(words, cwd, ledger)[1:]
    if head in GREPS and not ("--files" in words or _grep_words(words)[1]):
        kept = _grep_words(words)[0][1:]
        for here in (cwd if isinstance(cwd, tuple) else (cwd,)) if not any(re.search(r"[*?\[{$~]", w) for w in kept) else ():
            names = _search(words, kept or ["."], here) if here != UNKNOWN else None
            if names is None:
                break
            hits.append(names)
        else:
            if hits:                    # it ran: these are the names it prints
                shut = [UNSEEN] if any(os.path.isdir(n) or not os.access(n, os.R_OK) for names in hits for n in names) else []
                return shut + [n for names in hits for n in names if _is_settings(n, ledger)], _fewest(len(names) for names in hits)
        found, total = _on_disk(kept, cwd, ledger, given)
        if _recursive(head, words):
            found += [f for w in kept or ["."] for at in _places(w, cwd)[0] if os.path.isdir(at) for f in _below(at, ledger)]
        return _grep_finds(words, found, None), 1       # how many names it prints is not known here, and one alone goes without its name
    if head in ("ls", "fd", "rg") or head == "git" and "ls-files" in words:
        plain = [w for w in words[1:] if not w.startswith("-")]
        found, total = _on_disk(plain, cwd, ledger, given)
        if plain and head == "ls":
            tops = [at for w in plain for at in _places(w, cwd)[0] if os.path.isdir(at)]
        else:
            tops = [at for at in _places(".", cwd)[0]]
        if "-d" not in words:
            deep = head != "ls" or any(re.fullmatch(r"-\w*R\w*", w) for w in words)
            follow = any(re.fullmatch(r"-\w*L\w*|--follow|--dereference", w) for w in words) and head != "git"
            hidden = head == "git" or any(re.fullmatch(r"-\w*[aAHu]\w*|--(?:hidden|all|almost-all)", w) for w in words)
            below = [f for at in tops for f in _below(at, ledger, deep, hidden, (), follow)]
            asked = [w for w in plain[plain.index("ls-files") + 1:]] if "ls-files" in plain else []
            found += [f for f in below if not asked or f == UNSEEN or any(fnmatch.fnmatchcase(f, at.rstrip("/") + end) for w in asked for at in _places(w, cwd)[0] for end in ("", "/*"))]
            total = total + _fewest([_names_in(at, hidden) for at in tops]) if head == "ls" and not deep else _names_printed(words, cwd)
        return found, total
    return [], 0


def _recursive(head, words):
    return head in ("rg", "ag") or any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*|--(?:dereference-)?recursive|--directories=recurse", w) for w in words[1:])


def _includes(words):
    out = []
    for w, after in zip(words[1:], words[2:] + [""]):
        m = re.fullmatch(r"--(?:include|glob|iglob)(?:=(.*))?|-g(.*)", w, re.S)
        if m and (m.group(1) or m.group(2) or after):
            out.append(m.group(1) or m.group(2) or after)
    return [x for x in out if not x.startswith("!")]


def _given_names(segs):
    """{name: value} for the names that these commands set to plain text, and to one text only."""
    out = {}
    for seg in segs:
        words = _words(seg.text)
        if words and os.path.basename(words[0]) in ("for", "read", "mapfile", "readarray", "printf", "unset", "select", "local", "export", "declare", "eval", "source", "."):
            for w in words[1:]:
                out[w.partition("=")[0]] = None
            continue
        for m in re.finditer(r"(?:^|\s)(\w+)\+?=", seg.text) if words and re.match(r"\s*(?:(?:then|do|else|\{|\()\s+)*\w+\+?=", seg.text) else ():
            alone = re.fullmatch(r"(\w+)=([^$`]*)", words[0]) if len(words) == 1 else None
            value = alone.group(2) if alone and alone.group(1) == m.group(1) else None
            out[m.group(1)] = value if out.get(m.group(1), value) == value else None
    return {k: v for k, v in out.items() if v is not None}


def _all_quiet(segs):
    """Nothing in these commands prints what is in a file."""
    for seg in segs:
        words = _words(seg.text)
        if words and os.path.basename(words[0]) not in QUIET | {"for", "done", "fi", "esac", "sort", "uniq", "tr"} or words and _loud(words):
            return False
    return True


def _unnamed(segs, k, here, ledger):
    """Settings files that command k opens, or hands to the next one to open, though the line does not name them."""
    seg = segs[k]
    text = seg.text.lstrip(" \t({")                 # (cat prod*)
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1].rstrip()
    words = _words(text)
    if not words:
        return []
    head, given = os.path.basename(words[0]), _given_names(segs[:k])
    later = []
    for s in segs[k + 1:]:
        if s.sep not in ("|", "|&"):
            break
        later.append(s)
    cut = any(SLICES.search(t) or CUTS_PREFIX.search(t) for t in (FROM_THE_START.sub("", s.text) for s in later))
    at = next((f for f in (here if isinstance(here, tuple) else (here,)) if f and f != UNKNOWN), None)
    out = []
    # what a list hands on: find | xargs cat, ls | while read f; do cat $f
    for s in later:
        does = _words(s.text)
        name = os.path.basename(does[0]) if does else ""
        if name in ("xargs", "parallel", "read", "mapfile", "readarray"):
            files, total = _listed(words, here, ledger, given)
            rest = segs[segs.index(s) + 1:]
            reader = _after_xargs(does) if name in ("xargs", "parallel") else [":"] if _all_quiet(rest) else None
            out += _opened(reader, files, 1 if name in ("xargs", "parallel") and _in_groups(does) else total, at, cut)
            break
    if head == "find":
        if any(w in ("-exec", "-execdir", "-ok", "-okdir") for w in words):
            readers, files, total = _find_lists(words, here, ledger)
            for reader in readers:
                out += _opened([w for w in reader if w != "{}"], files, total if "+" in words else 1, at, cut)
        return out
    if head in QUIET and not _loud(words):
        return out
    bare = re.sub(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", "", text)
    if head in GREPS:
        kept, prints = _grep_words(words)
        if not prints:
            return out
        found, total = _on_disk(kept[1:], here, ledger, given)
        if _recursive(head, words) and (cut or _EVERY or _no_prefix(words)):
            only, paths = _includes(words), kept[1:]
            for x in only:
                if x in paths:
                    paths.remove(x)
            paths = paths or ([] if head in ("rg", "ag") and seg.sep in ("|", "|&") else ["."])
            hidden = head not in ("rg", "ag") or any(re.fullmatch(r"-\w*[.u]\w*|--hidden", w) for w in words)
            for w in paths:
                w = re.sub(r"\$\{?(\w+)\}?", lambda m: given.get(m.group(1), m.group(0)), w)
                tops = [t for one in _places(w, here)[0] for t in ([one] if not re.search(r"[*?\[]", one) else itertools.islice(glob.iglob(one), 200))]
                found += [f for top in tops if os.path.isdir(top) for f in _below(top, ledger, True, hidden, only, _follows(words))]
            total = 2
        if any(re.match(re.escape(IN_GIT) + "[@=]", w) for w in words):         # git grep X HEAD~1: also what is not on the disk any more
            for place in here if isinstance(here, tuple) else (here,):
                then = None if place == UNKNOWN else _search(words, [w for w in kept[1:] if os.path.lexists(os.path.join(place or "", w))] or ["."], place)
                out += [UNSEEN] if then is None else [n for n in then if n.startswith(NOT_NOW) and _is_settings(n, ledger)]
        return out + _opened(words, found, total, at, cut)
    if re.fullmatch(r"python[\d.]*|node|ruby|perl|php", head):
        words = CODE_GLOB.findall(seg.whole)
    elif head in SHELLS:
        words = [p for w in words for p in re.split(r"[\s'\"<>=:;|&()]+", w)]
    elif not re.search(r"[*?\[{]", bare):
        return out
    if head == "for" and _all_quiet(segs[k + 1:]):
        return out
    return out + _on_disk(words, here, ledger, given)[0]


def _substituted(command, segs, folders, ledger):
    """cat $(ls), f=$(find . -type f); cat $f: settings files among the names that a list inside $( ) gives."""
    out = []
    every = tuple(dict.fromkeys(f for one in folders for f in one))
    for m in LISTED.finditer(command):
        inner = _parse(m.group(1))[0]
        if os.path.basename((_words(inner[-1].text) or [""])[0]) == "wc":
            continue
        before = re.split(r"[;&|\n]", command[:m.start()])[-1]
        name = re.search(r"(?:^|\s)(\w+)=\"?$", before)
        reader = _words(before + " ") or None
        if name:
            users = [s for s in segs if re.search(r"\$\{?" + name.group(1) + r"\b", s.whole)]
            if _all_quiet(users):
                continue
            reader = None
        elif reader and os.path.basename(reader[0]) == "for":
            if _all_quiet(_parse(command[m.end():].lstrip('"'))[0]):
                continue
            reader = None
        files, total = _listed(_words(inner[0].text), every, ledger, _given_names(segs))
        out += _opened(reader, files, total, next((f for f in every if f != UNKNOWN), None), bool(SLICES.search(command)))
    return out


def _segment_mode(part, cwd, ledger, names_run=False):
    """names_run: something in this command opens files by names it reads, so a quiet command that prints a name is no longer quiet."""
    seg = part.text
    words, sure = _split(seg)
    if not words:
        return _reads_settings(part.whole, [], cwd, ledger)
    head = os.path.basename(words[0])
    if sure and not re.search(r"\$\(|`|<\(", part.whole):
        if not names_run:
            if head in QUIET and not _loud(words) or QUIET_COMPOSE.search(seg):
                return None
            if head == "git" and len(words) > 1 and not re.search(r"\s(?:-p|--patch|-i|--interactive|-v|--verbose)(?=\s|$)", seg):
                sub = [w for w in words[1:] if not w.startswith("-")]
                if words[1] == "-C":
                    sub = sub[1:]
                if sub and sub[0] in QUIET_GIT or sub and sub[0] == "log" and not re.search(r"\s-(?:u|L|G|S)", seg):
                    return None
            if head == "gh" and QUIET_GH.match(" ".join(words[1:])):
                return None
            if head == "find" and not re.search(r"-exec|-ok|-printf|-fprint", seg):
                return None
        if head in ("grep", "egrep", "fgrep", "rg", "ag"):
            kept, prints = _grep_words(words)
            if not prints and not names_run:
                return None
            words = words if names_run else kept        # ls -a | grep .env inside $( ): the pattern is the name that gets opened
            seg = " ".join(words)
    return _reads_settings(seg + "\n" + part.body, words, cwd, ledger)


def typed_command(line):
    """What the model typed, out of the line Claude Code runs: source SNAPSHOT && eval '<command>' < /dev/null && pwd -P >| FILE."""
    try:
        words = shlex.split(line)
    except ValueError:
        return line
    k = words.index("eval") if "eval" in words[:-1] else -1
    return words[k + 1] if k >= 0 and "pwd -P >| " in line else line


def _opens_names(seg):
    words, sure = _split(seg.text)
    head = os.path.basename(words[0]) if words else ""
    return not sure or head not in FILTERS or head in ("sed", "awk") and bool(OPENS_NAMES.search(seg.text)) or "$(" in seg.text or "`" in seg.text


OPENS_MORE = re.compile(r"\b(?:xargs|parallel|read|mapfile|readarray)\b|-exec|-ok|[$`*?\[{]")
MOST_FILES, MOST_TEXT = 200, 1_000_000


def secret_values(command, cwd=None):
    """The passwords, keys and tokens that stand beside their names in the files this command can open. Whatever then cuts the name off
    (awk, a variable, a loop, xargs), the filter knows the value itself: [(value, "file-secret")]."""
    global _EVERY, MOST_SECONDS
    import secret_scrubber as ss
    segs, sure = _parse(command)
    folders = _folders(segs, cwd) if sure else [(cwd or os.getcwd(),)] * len(segs)
    every = tuple(dict.fromkeys(f for one in folders for f in one)) or (cwd or os.getcwd(),)
    given, paths = _given_names(segs), []
    for word in dict.fromkeys(re.split(r"[\s'\"<>=:;|&(),]+", command)):
        word = re.sub(r"\$\{?(\w+)\}?", lambda m: given.get(m.group(1), m.group(0)), word)
        if word and len(word) < 1000 and not word.startswith("-") and not NO_SETTINGS.fullmatch(os.path.basename(word)):
            paths += _places(word, every)[0]
    if sure and OPENS_MORE.search(command):
        was = MOST_SECONDS
        _EVERY, MOST_SECONDS = True, 1.0
        _THEN.clear()
        try:
            for k, here in enumerate(folders):
                paths += _unnamed(segs, k, here, ())
            paths += _substituted(command, segs, folders, ())
            for m in LISTED.finditer(command):          # x=$(grep -rh DB_ .); echo "${x#*=}"
                inner = _parse(m.group(1))[0]
                paths += [f for k in range(len(inner)) for f in _unnamed(inner, k, every, ())]
        finally:
            _EVERY, MOST_SECONDS = False, was
    out, end, files = set(), time.time() + MOST_SECONDS, 0
    for path in dict.fromkeys(paths):
        if time.time() > end or files >= MOST_FILES:
            break
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > MOST_TEXT:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except (OSError, ValueError):
            continue
        files += 1
        if "\0" not in text:
            out |= _beside_names(ss, text)
    for text in _THEN:
        out |= _beside_names(ss, text)
    _THEN.clear()
    return [(v, "file-secret") for v in sorted(out, key=lambda v: -len(v))]


def _beside_names(ss, text):
    """The values that the scrubber masks in this text."""
    clean, out = ss.scrub_text(text, 2)[0], set()
    was, now = text.split("\n"), clean.split("\n")
    if len(was) != len(now):            # a private key became one mark
        left = set(now)
        return {x.strip() for x in was if x not in left and len(x.strip()) >= 16}
    for a, b in zip(was, now):
        if a != b:
            m = re.fullmatch("(.*?)".join(re.escape(x) for x in re.split(r"<redacted:[^<>]*>", b)), a, re.S)
            out |= {v.strip("\"'`,; ") for v in (m.groups() if m else ())}
    return {v for v in out if len(v) >= 6 and "<redacted:" not in v}


HISTORY = re.compile(r"\bgit\b[^|;&\n]*\s(?:diff|show|log|stash)\b")
EXAMPLE = re.compile(r"(?i)example|sample|template|dist\b")


def git_names(sub, rest, folder):
    """The names that git diff, show or log --name-only or git ls-files prints, as text. It runs before anyone allowed the command, so git starts no program
    that the settings of the repository name (a filter, a diff tool, a signature check, a file monitor), takes no lock and fetches nothing."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    def run(*args):
        return subprocess.run(["git", *args], cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=MOST_SECONDS)
    off = ["core.fsmonitor=false", "core.hooksPath=/dev/null", "log.showSignature=false"]
    for name in filter(None, os.fsdecode(run("config", "-z", "--name-only", "--get-regexp", r"^filter\..*\.(clean|smudge|process|required)$").stdout).split("\0")):
        if "=" in name:                 # -c could not switch this one off
            raise ValueError("a filter that cannot be switched off")
        off.append(name + ("=false" if name.endswith(".required") else "="))
    safe = [] if sub == "ls-files" else ["--name-only", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"]
    got = run(*[x for o in off for x in ("-c", o)], sub, *safe, *rest)
    if got.returncode:                  # git could not say: nobody may take that for an empty list
        raise subprocess.SubprocessError("git %s gave no list" % sub)
    return os.fsdecode(got.stdout)


def _history(seg, cwd, ledger):
    """A git diff, show or log -p whose changes are to a settings file, though the line does not name one."""
    words, sure = _split(seg.text)
    rest = words[3:] if words[1:2] == ["-C"] else words[1:]
    if not sure or not rest or os.path.basename(words[0]) != "git" or any(re.search(r"[$`]", w) for w in words):
        return False
    sub = rest[0]
    if sub not in ("diff", "show", "log", "stash") or sub in ("log", "stash") and not any(re.match(r"-(?:p|u|U\d|G|S|L)|--patch", w) for w in rest):
        return False
    keep = [w for w in rest[1:] if not w.startswith("-") or w in ("--", "--cached", "--staged", "--all") or re.match(r"-(?:\d|n)|--(?:since|until|author)=", w)]
    for here in cwd if isinstance(cwd, tuple) else (cwd or os.getcwd(),):
        try:
            folder = os.path.join("" if here == UNKNOWN else here, os.path.expanduser(words[2]) if words[1] == "-C" else "") or None
            if sub == "stash":          # stash list -p shows them all, stash show -p one
                one = [w for w in keep if not w.startswith("-") and w != "show"][:1] or ["stash@{0}"]
                one = "stash@{%s}" % one[0] if one[0].isdigit() else one[0]
                got = git_names("log", ["--format=", "-m", "--first-parent"] + (["-g", "refs/stash"] if "list" in keep else ["-1", one]), folder)
                if "list" not in keep and len(git_names("log", ["--format=%P", "-1", one], folder).split("\n")[0].split()) > 2:
                    got += "\n" + git_names("log", ["--format=", "--root", "-1", one + "^3"], folder)           # the files that git did not know yet stand in a commit of their own
            else:
                got = git_names(sub, ["--format="] * (sub != "diff") + keep, folder)
        except (OSError, ValueError, subprocess.SubprocessError):
            return True
        if any(_is_settings(n, ledger) and not EXAMPLE.search(os.path.basename(n)) for n in got.split("\n")):
            return True
    return False


def command_mode(command, cwd=None):
    """How the output of this shell command must be shown."""
    ledger = _ledger()
    segs, sure = _parse(command)
    if not sure:                    # an open quote or heredoc: where one command ends is a guess, so the text is judged as one read
        modes = [_reads_settings(command, _words(command), cwd, ledger)]
    else:
        folders = _folders(segs, cwd)
        # A heredoc body and a pipeline belong together, so one settings read anywhere decides for the whole output.
        modes, piped = [], [s.sep in ("|", "|&") for s in segs] + [False]
        # cat $(ls -a | grep .env), f=`ls .env`: what a quiet command prints becomes a name to open
        names_run = bool(RUNS_NAMES.search(command) or re.search(r"\$\((?!\()|`", command))
        # cat() { ... >&2; } makes another command of cat, and HOME=/x makes another file of ~/.claude/scripts/settings_value.py
        plain = not REDEFINES.search(command) and all(_is_value_tool(s) or _feeds_only(s, f, ledger) or _harmless_beside(s) for s, f in zip(segs, folders))
        for k, (seg, here) in enumerate(zip(segs, folders)):
            if plain and _is_value_tool(seg):
                continue
            if plain and piped[k + 1] and segs[k + 1].sep == "|" and _is_value_tool(segs[k + 1]) and _feeds_only(seg, here, ledger):
                continue
            j = k + 1
            while piped[j] and not _opens_names(segs[j]):
                j += 1
            modes.append(_segment_mode(seg, here, ledger, names_run or piped[j]))
            if modes[-1] != "full":
                modes += [_reads_settings(f, [f], here, ledger) for f in _unnamed(segs, k, here, ledger)]
        if "full" not in modes:
            modes += [_reads_settings(f, [f], None, ledger) for f in _substituted(command, segs, folders, ledger)]
        if "full" not in modes and HISTORY.search(command) and SLICES.search(command) and any(_history(s, f, ledger) for s, f in zip(segs, folders)):
            modes.append("full")
    if "full" in modes:
        return "strict" if SLICES.search(command) else "full"
    return "env" if "env" in modes else None


def tool_mode(tool, tool_input, cwd=None):
    """How the result of this tool call must be shown."""
    ti = tool_input if isinstance(tool_input, dict) else {}
    if tool == "Bash":
        return command_mode(str(ti.get("command") or ""), cwd)
    for key in ("file_path", "path", "notebook_path"):
        m = file_mode(ti.get(key), cwd) if isinstance(ti.get(key), str) else None
        if m:
            return m
    if tool == "Grep":
        glob = str(ti.get("glob") or "")
        for one in re.split(r"[\s,{}]+", glob):
            mode = None if one.startswith("!") else _reads_settings(one, [], cwd, set())
            if mode:
                return mode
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


ENV_EQ = re.compile(r"(?<![\w$.{/-])(?P<name>[A-Z][A-Z0-9_]{0,63}|(?:(?<=[\"'])|(?<=- ))[A-Za-z_][\w.-]{0,63})=(?P<val>[^\n]*)")
ENV_COLON = re.compile(r"^(?P<lead>\s*(?:- +)?[\"']?(?P<name>[A-Z][A-Z0-9_]{1,63})[\"']?\s*:[ \t]+)(?P<val>\S[^\n]*)$")
REF = re.compile(r"\$\{\w+(?::?\?[^}]*)?\}")


def _env_line(line):
    m = ENV_COLON.match(line)
    if m:
        return line if REF.fullmatch(m.group("val").strip().strip("\"',")) else m.group("lead") + HIDDEN
    out, pos, at = [], 0, 0
    while True:
        m = ENV_EQ.search(line, at)
        if not m:
            break
        before = line[m.start() - 1:m.start()]
        end = len(line)
        if before in ("\"", "'"):
            k = m.start("val")
            while k < len(line) and line[k] != before:
                k += 2 if line[k] == "\\" else 1
            end = min(k, len(line))
        at = max(end, m.start("val"))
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
        if not path:
            break
        name = os.path.basename(path)
        if re.search(r"[\s'\"=<>|]", path):     # app data/.env:12:  a real path when the file is there; if not, the whole line is a settings line
            if FULL_RE.fullmatch(name) or ENV_RE.fullmatch(name):
                kind = "full" if FULL_RE.fullmatch(name) else "env"
                return (line[:m.end()], kind, line[m.end():]) if os.path.isfile(path) else ("", kind, line)
            continue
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


DIFF_HEAD = re.compile(r"^diff --(?:git|cc|combined) (?P<path>.+)$")
TAIL_HEAD = re.compile(r"^==> (?P<path>.+) <==$")          # head and tail over several files


class Renderer:
    """Renders lines one after another; SIGNATURE can switch the mode on part way (not in source code, which may only quote one)."""

    def __init__(self, mode, signature=True):
        self.mode = mode
        self.signature = signature
        self.asked = mode           # what the command itself called for; a header below switches the mode for one file only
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
            head = DIFF_HEAD.match(body[:2000]) or TAIL_HEAD.match(body[:2000])
            if head and self.asked != "full":
                names = [os.path.basename(x) for x in head.group("path").strip("\"").split(" ")]
                self.mode = ("full" if any(FULL_RE.fullmatch(x) for x in names) else "env" if any(ENV_RE.fullmatch(x) for x in names) else self.asked)
                return line
            if self.signature and self.mode != "full" and SIGNATURE.search(body[:2000]):
                self.mode = "full"
            lead, by_path, rest = _split_lead(body, self.known)
            # The path in front of a line can only make the mode stricter: a value may look like a path as well.
            mode = "full" if "full" in (by_path, self.mode) else "env" if "env" in (by_path, self.mode) else None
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

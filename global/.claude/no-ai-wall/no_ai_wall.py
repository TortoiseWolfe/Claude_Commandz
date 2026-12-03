#!/usr/bin/env python3
"""The no-AI wall, tier 1: one private list of paths (member personal data) that no vendor model session may touch.

The co-op's rule (4 Nov 2026): members' personal data goes only to a model we run. The list is private
config and never lives in a repo:

  ~/.config/afa/no-ai-paths.txt     one path or glob per line. `*` stays inside one path segment, `**` crosses segments,
                                    `?` is one character, `~/` is the home folder. A match covers everything under it.
                                    Blank lines and lines starting with # are ignored.

A missing list means the wall is off (one warning line per run, from warn_missing). A list that exists but cannot be read
or parsed fails closed: every path then counts as listed. Symlinks are resolved before matching, and the lexical path is
matched too, so neither form gets around the wall. Paths under /mnt/ match without regard to case (Windows drives).

Everything here is a pure function of the one file, so the lane launcher and the tool hook decide the same way.
Command line (used by the bash helper no_ai_wall.sh):

  no_ai_wall.py status                       counts only
  no_ai_wall.py check-path [--cwd D] P...    exit 0 = none listed, 3 = one is listed (or the list is unreadable)
  no_ai_wall.py check-text FILE              exit 3 when the text names a listed path
Environment overrides (tests): NO_AI_PATHS_FILE, NO_AI_REFUSAL_LOG.

Where it lives: ~/.claude/no-ai-wall/ holds only the wall's own files (this module, no_ai_wall.sh, no-ai-wall-guard.py, wall_cleanup.py). The tamper
guard below covers that folder, the list, and the settings*.json files, and nothing else under ~/.claude, so ordinary tooling in
~/.claude/scripts and ~/.claude/hooks installs without anyone's hands. The hook loads this file by absolute path from its own folder.
"""
import ast
import datetime
import fnmatch
import glob as _glob
import os
import re
import shlex
import sys

UNREADABLE = "(unreadable no-AI list)"
GLOB_CHARS = set("*?[")
_warned = set()


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def paths_file():
    return os.environ.get("NO_AI_PATHS_FILE") or os.path.join(home(), ".config", "afa", "no-ai-paths.txt")


WALL_FOLDER = "no-ai-wall"
_WALL_FILES = ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "wall_cleanup.py")


def wall_dir():
    """The live folder that holds only the wall's own files."""
    return os.path.join(home(), ".claude", WALL_FOLDER)


def refusal_log():
    return os.environ.get("NO_AI_REFUSAL_LOG") or os.path.join(home(), ".claude", "state", "no-ai-refusals.log")


def warn_missing(which, path, stream=None):
    """One warning line per run (per process) for a missing list. The file's name is not private, only its contents."""
    if which in _warned or os.environ.get("NO_AI_QUIET"):  # a shell that already warned once sets NO_AI_QUIET for its later calls
        return
    _warned.add(which)
    (stream or sys.stderr).write("no-ai wall: %s is missing, so the wall is off for it\n" % path)


def _read(path):
    """-> (text, status). status: ok, missing, or bad (exists but is not a readable regular UTF-8 file)."""
    try:
        if not os.path.lexists(path):
            return "", "missing"
        if not os.path.isfile(path):
            return "", "bad"
        with open(path, "rb") as fh:
            raw = fh.read()
        if b"\0" in raw:
            return "", "bad"
        return raw.decode("utf-8"), "ok"
    except (OSError, UnicodeDecodeError):
        return "", "bad"


_HOME_VAR = re.compile(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])")


def expand(path, base=None):
    """~ and $HOME expanded, made absolute against base (default: the current folder), dots collapsed. No symlink resolution."""
    p = path.strip()
    h = home()
    if p == "~" or p.startswith("~/"):
        p = h + p[1:]
    p = _HOME_VAR.sub(lambda m: h, p)  # `$HOMEX` is another variable, never the home folder followed by an X
    if "$" in p:
        p = os.path.expandvars(p)
    if not os.path.isabs(p):
        p = os.path.join(base or os.getcwd(), p)
    return os.path.normpath(p)


def _cdpath(text):
    """-> (entries, unsure) for the CDPATH a shell text may run under (issue 139): the environment's value and every CDPATH=... the text sets. A
    plain relative `cd name` is looked up in each entry first, so it can land in a folder that is not under the working folder. unsure: a value
    built at run time ($ or a backtick), or CDPATH named without a value the text shows (`export CDPATH` with one set before)."""
    values = [os.environ.get("CDPATH") or ""]
    values += [m.group(1).strip("'\"") for m in re.finditer(r"\bCDPATH=([^\s;&|)]*)", text or "")]
    # zsh's cdpath array, and the options that make a cd take a variable's value or a named folder (zsh reads option names in any case, with or
    # without underscores: CDABLEVARS, cdable_vars, AUTO_CD), and `hash -d` names, also change where a cd lands
    # the shell drops quotes and backslashes before it runs a word (`ha\sh -d` is `hash -d`), so the option checks read the text without them
    bare = re.sub(r"[\\'\"]", "", text or "")
    # `$'..'` and `$".."` words and a comma-brace group (`{hash,x} -d`) are written out by the shell before it runs the word, in ways the
    # quote-stripped text above does not show: any of them leaves the cd's landing folder unknown
    unsure = (any("$" in v or "`" in v for v in values) or bool(re.search(r"\$['\"]|\{[^{}]*(?:,|\.\.)[^{}]*\}", text or ""))
              or bool(re.search(r"\bCDPATH\b(?!=)|\bcdpath\b", bare))
              or bool(re.search(r"cdablevars|autocd", bare.replace("_", "").lower()))  # zsh ignores every underscore in an option name
              # setopt, unsetopt and emulate can change how a cd lands in ways the text does not show; zsh's short flags -J (AUTO_CD) and -T
              # (CDABLE_VARS) do the same through `set`; `hash` with any flag (-d name=dir, -f, -r -d) can name a folder for `cd ~name`
              or bool(re.search(r"\b(?:setopt|unsetopt|emulate)\b|\bset\b[^;&|\n]*\s-[A-Za-z]*[JT]|\bhash\b[^;&|\n]*\s-", bare)))
    entries = [e for v in values for e in v.split(":") if e and "$" not in e and "`" not in e]
    return entries, unsure


def _plain_relative(arg):
    """A `cd` operand CDPATH is applied to: relative, and not ./, ../, ~, a variable or an option (those are never looked up in CDPATH)."""
    return bool(arg) and not arg.startswith(("/", "./", "../", "~", "$", "-", "`")) and arg not in (".", "..")


def _cd_lands_unknown(arg, cdpath):
    """True when the folder a `cd arg` lands in cannot be worked out from the text: `-`, a substitution or a variable (but `$HOME` itself is known),
    a plain relative name while CDPATH or a related option may apply, or `~name` (another user's home, or a named folder, not the working folder)."""
    return (arg == "-" or "`" in arg or "$" in _HOME_VAR.sub("", arg) or bool((cdpath[0] or cdpath[1]) and _plain_relative(arg))
            or (arg.startswith("~") and arg != "~" and not arg.startswith("~/")))


_MAX_CD_BASES = 400


_PLAIN_CD_OPERAND = re.compile(r"[^\s$`*?\[\]{}'\"\\~#=%!-][^\s$`*?\[\]{}'\"\\]*|~(?:/[^\s$`*?\[\]{}'\"\\]*)?")  # a word that starts with # is a comment: `cd #x` is a bare cd


def _cd_operands(text):
    """For each `cd` of a shell text, in order: the folder it names when it is a command of its own (it starts the command, outside every quote) and its one
    operand is plain (no option, variable, substitution, glob, brace, quote, backslash, # or `~name`), else None. Case 4: a `cd /lane/work && cd sub` was
    also read as a `cd` that went home (a bare `cd` does), so `sub` became `~/sub` and a `../` word named the home folder, which holds a listed folder.
    The whole answer is None (every cd may go home, as before) when the text cannot be read with certainty: a backslash outside quotes, a comment, a
    substitution, a heredoc, an open quote, or a `cd` word anywhere this reader does not count as a command (inside quotes or a nested script, after
    `if`, `then`, `eval`, `time` or a variable assignment, as an argument): the words the caller holds and these commands could then disagree."""
    segs = []
    cur = ""
    quote = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            cur += c
            if c == "'":
                quote = None
        elif quote == '"':
            if c == "\\":
                cur += text[i:i + 2]
                i += 2
                continue
            if c == "`" or text.startswith("$(", i):
                return None
            cur += c
            if c == '"':
                quote = None
        else:
            if c in "\\`" or text.startswith(("$(", "<<"), i) or (c == "#" and (not cur or cur[-1].isspace())):
                return None
            if c == "(" and re.match(r"\(\s*\)", text[i:]):
                return None  # `name()` outside quotes defines a function; `.read()` inside a quoted python text is data (a cd inside quotes still fails the count below)
            if c in "'\"":
                quote = c
                cur += c
            elif c in ";|&<>()\n":
                segs.append(cur)
                cur = ""
            else:
                cur += c
        i += 1
    if quote:
        return None
    segs.append(cur)
    # A cd inside a loop, a case arm or a function body can run many times (`for i in 1 2 3 4; do cd ..; done` climbs four folders), and the caller adds
    # one folder per cd: so any such word, or a `name()` definition, makes the whole text unreadable (blind review of case 4).
    if any(re.match(r"\s*(?:for|while|until|select|do|done|case|esac|function|\{|\})(?=[\s;]|$)", s) for s in segs):
        return None
    out = []
    for seg in segs:
        # only a space or a tab separates words for the shell: a no-break space or a carriage return is part of a word, so `cd\xa0x` is no cd here (and the \bcd\b count below then disagrees: None)
        m = re.match(r"[ \t]*cd(?=[ \t]|$)(.*)$", seg, re.S)
        if m:
            rest = re.split(r"[ \t]+", m.group(1).strip(" \t"))
            rest = [r for r in rest if r]
            out.append(rest[0] if len(rest) == 1 and _PLAIN_CD_OPERAND.fullmatch(rest[0]) else None)
    if len(re.findall(r"\bcd\b", text)) != len(out):
        return None
    return out


def _cd_operand_known(ops, words, i, seen):
    """True when the `cd` at words[i] (the seen-th `cd` word) is a command of its own whose plain operand is the next word, so it lands there and not at home."""
    return ops is not None and seen < len(ops) and ops[seen] is not None and i + 1 < len(words) and words[i + 1] == ops[seen]


def _trusted_cd_operands(text, words):
    """_cd_operands(text) when it can be lined up with the `cd` words of `words`, else None. None also when CDPATH or a cd-changing option is unsure:
    a plain `cd NAME` may then land somewhere other than ./NAME (cdable_vars sends `cd HOME` to $HOME)."""
    if text is None:
        return None
    ops = _cd_operands(text)
    if ops is None or len(ops) != list(words).count("cd") or _cdpath(text)[1] or _cdpath(" ".join(words))[1]:
        return None
    return ops


def _cd_bases(arg, curs, entries, goes_home=True):
    """Every folder a `cd arg` may leave the shell in, from each folder in curs. Home is always one unless goes_home is False (the `cd` is known to
    name its folder): a bare `cd` goes home, and in a flat list of words the word after it may belong to the next command (`cd; cat clientA/x`).
    A `cd` that fails leaves the shell where it was, so a known `cd` keeps the folders it started from too (`cd; cd gone; du .` is still in home)."""
    out = []
    for c in curs:
        out.append(expand(arg, c))
        if _plain_relative(arg):
            out.extend(expand(arg, e) for e in entries)
    if goes_home:
        out.append(home())
    else:
        out.extend(curs)
    out = list(dict.fromkeys(out))
    return out if len(out) <= _MAX_CD_BASES else None  # None: too many to follow, and the caller must refuse rather than drop some


def _segment_regex(seg):
    out = []
    i = 0
    while i < len(seg):
        c = seg[i]
        if c == "*":
            if seg[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def _is_mnt(path):
    return path[:5].lower() == "/mnt/"


def _fold(path):
    """The one normaliser for Windows drives. /mnt/ is a drvfs mount, where /mnt/c/Users and /mnt/C/USERS are one folder, so every
    comparison of two paths runs both through here (_is_protected, _reaches, _is_guarded_config, the guarded-place checks)."""
    return path.lower() if _is_mnt(path) else path


def _flags(pattern):
    """Patterns under /mnt/ ignore case, for the same reason as _fold."""
    return re.DOTALL | (re.IGNORECASE if _is_mnt(pattern) else 0)


def _pattern_regex(pattern):
    segs = [s for s in pattern.split("/") if s != ""]
    body = "/".join(_segment_regex(s) for s in segs)
    return re.compile(r"/" + body + r"(?:/.*)?\Z", _flags(pattern))


def _resolved_pattern(pattern):
    """The pattern with its leading literal segments run through realpath, so a listed folder reached by a symlinked parent still matches."""
    segs = pattern.split("/")
    lit = []
    for s in segs[1:]:
        if any(ch in GLOB_CHARS for ch in s):
            break
        lit.append(s)
    if not lit:
        return pattern
    prefix = os.path.realpath("/" + "/".join(lit))
    rest = segs[1 + len(lit):]
    return os.path.normpath(prefix + ("/" + "/".join(rest) if rest else ""))


class Entry:
    def __init__(self, raw):
        self.raw = raw
        self.pattern = expand(raw, "/")
        self.variants = [self.pattern]
        res = _resolved_pattern(self.pattern)
        if res != self.pattern:
            self.variants.append(res)
        self.regexes = [_pattern_regex(v) for v in self.variants]
        self.segs = [[_segment_regex(s) for s in v.split("/") if s] for v in self.variants]
        self.segre = [[re.compile(r, _flags(v)) for r in sv] for v, sv in zip(self.variants, self.segs)]

    def covers(self, path):
        return any(rx.match(path) for rx in self.regexes)

    def inside(self, root):
        """True when this entry lies at or below root (root is an ancestor of, or equal to, the listed folder)."""
        rs = [s for s in root.split("/") if s]
        for sv in self.segre:
            if len(rs) <= len(sv) and all(sv[i].fullmatch(rs[i]) for i in range(len(rs))):
                return True
        return False


class PathList:
    def __init__(self, entries=(), status="ok", reason=""):
        self.entries = list(entries)
        self.status = status
        self.reason = reason

    @property
    def on(self):
        return self.status != "missing"

    def _candidates(self, path, cwd=None):
        p = expand(path, cwd)
        out = [p]
        try:
            r = os.path.realpath(p)
        except (OSError, ValueError):
            r = p
        if r != p:
            out.append(r)
        return out

    def match(self, path, cwd=None):
        """The listed entry (as written in the list) that covers path, UNREADABLE when the list is unreadable, else None."""
        if self.status == "bad":
            return UNREADABLE
        if not self.entries or not path:
            return None
        for c in self._candidates(path, cwd):
            for e in self.entries:
                if e.covers(c):
                    return e.raw
        return None

    def contains(self, root, cwd=None):
        """The listed entry lying at or under root, for a search that would walk into it; None when nothing listed is below root."""
        if self.status == "bad":
            return UNREADABLE
        if not self.entries or not root:
            return None
        for c in self._candidates(root, cwd):
            for e in self.entries:
                if e.inside(c):
                    return e.raw
        return None

    def index_of(self, raw):
        for i, e in enumerate(self.entries, 1):
            if e.raw == raw:
                return i
        return 0


def load_paths(path=None):
    path = path or paths_file()
    text, st = _read(path)
    if st != "ok":
        return PathList(status=st, reason="file is %s" % st)
    entries = []
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if any(ord(ch) < 32 for ch in s) or not (s.startswith("/") or s == "~" or s.startswith("~/") or s.startswith("$HOME/")):
            return PathList(status="bad", reason="line %d is not an absolute or ~/ path" % n)
        try:
            entries.append(Entry(s))
        except re.error:
            return PathList(status="bad", reason="line %d does not parse" % n)
    return PathList(entries)


def wall_on():
    """True when the path list exists (a missing list means the wall is off)."""
    return load_paths().on


# ---- refusal log -----------------------------------------------------------------------------------------------------

def log_refusal(tool, entry):
    """One line per refusal: time, tool, matched entry. Never file content. A logging failure never stops the refusal."""
    try:
        path = refusal_log()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\n" % (datetime.datetime.now().astimezone().isoformat(timespec="seconds"), tool, entry))
    except OSError:
        pass


# ---- paths named in free text and in shell commands ------------------------------------------------------------------

_PATH_IN_TEXT = re.compile(r"""(?<![\w.:-])(?:~|\$HOME|\$\{HOME\})?/[^\s'"`;|&<>()\[\]{},]+""")
_RECURSIVE_PROGRAMS = {"rg", "ag", "ack", "find", "fd", "fdfind", "tree", "du", "rsync", "tar", "zip", "locate", "mlocate", "plocate", "scp"}
_GREPS = {"grep", "egrep", "fgrep", "zgrep"}


def text_paths(text):
    return [m.group(0) for m in _PATH_IN_TEXT.finditer(text or "")]


def text_names_listed_path(text, paths):
    """The listed entry that free text (a lane prompt) names, by a path-looking token or by a literal entry; else None."""
    if paths.status == "bad":
        return UNREADABLE
    for tok in text_paths(text):
        hit = paths.match(tok.rstrip(".:"), "/")
        if hit:
            return hit
    low = text or ""
    for e in paths.entries:
        for form in {e.raw, e.pattern}:
            if form and not any(ch in GLOB_CHARS for ch in form) and form.rstrip("/") in low:
                return e.raw
    return None


_SHLEX_BLANKS = " \t\r\n"  # what shlex.split splits a word on


def _words(command):
    cleaned = re.sub(r"[;|&<>()`]", " ", command.replace("$(", " "))
    try:
        words = shlex.split(cleaned)
    except ValueError:
        return cleaned.split()
    out = []
    for w in words:  # `bash -c 'find /x'` is one quoted word: its own words count too, so a search inside it is still a search
        out.append(w)
        if any(ch in _SHLEX_BLANKS for ch in w):  # only the characters shlex really splits on: str.isspace() also counts U+00A0, form feed and more, which made this loop forever (issue 86)
            inner = _words(w)
            if inner != [w]:  # a second guard: a split that gives the same single word back adds nothing and must not recurse again
                out.extend(inner)
    return out


_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source", "--shallow-file"})
# git's own options that never take a value. Any other option may take the next word as its value (git 2.47 runs `git --attr-source TREE grep` and
# `git --shallow-file F grep`), so for an option on neither list, a word and then grep counts as `git grep`: an option git adds later fails closed.
_GIT_FLAG_OPTIONS = frozenset({"-p", "-P", "--paginate", "--no-pager", "--bare", "--no-replace-objects", "--no-lazy-fetch", "--literal-pathspecs", "--glob-pathspecs",
                               "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-advice", "--exec-path", "--html-path", "--man-path",
                               "--info-path", "-v", "--version", "-h", "--help"})


def _git_subcommand_at(words):
    """The place in the words after `git` of its subcommand: the first word that is not an option or an option's value (`git -C dir -c a=b grep`), else None.
    Only `git grep` searches; `git diff | grep -c .` read as a search when the check was "the word grep is within three words of git" (2 Dec 2026)."""
    i = 0
    while i < len(words):
        x = words[i]
        if x in _GIT_VALUE_OPTIONS:
            i += 2
        elif x.startswith("-"):
            if x not in _GIT_FLAG_OPTIONS and "=" not in x and i + 2 < len(words) and not words[i + 1].startswith("-") and words[i + 2] == "grep":
                return i + 2
            i += 1
        else:
            return i
    return None


def _git_runs_grep(words):
    k = _git_subcommand_at(words)
    return k is not None and words[k] == "grep"


def _is_recursive(words):
    for i, w in enumerate(words):
        base = os.path.basename(w)
        if base in _RECURSIVE_PROGRAMS:
            return True
        if base in _GREPS and any((x.startswith("-") and not x.startswith("--") and ("r" in x or "R" in x)) or x in ("--recursive", "--dereference-recursive") for x in words[i + 1:]):
            return True
        if base == "git" and _git_runs_grep(words[i + 1:]):
            return True
        if base in ("cp", "mv") and any(x.startswith("-") and not x.startswith("--") and ("r" in x or "R" in x or "a" in x) for x in words[i + 1:]):
            return True
        if base == "ls" and any(x.startswith("-") and not x.startswith("--") and "R" in x for x in words[i + 1:]):
            return True
    return False


# ---- reading a shell command as commands (issue 130) -----------------------------------------------------------------
# The old reading took every word of the whole text (heredoc prose, quoted sentences, words on both sides of a pipe) as one command line, so
# a word like find, du or tar anywhere made the command "a search", and a search with no root named always walked the working folder.
# The reading below keeps the old, wider one whenever the text cannot be read with certainty (an unclosed quote).

_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh"}
_DOC_EXTENSIONS = (".md", ".txt", ".json", ".yml", ".yaml", ".tsv", ".csv", ".log", ".html", ".diff", ".patch",
                   ".urls", ".sums", ".sha256", ".sha512", ".sha1", ".md5", "SUMS")  # a file with one of these is text, not a script ("SUMS" ends SHA256SUMS and MD5SUMS, what `sha256sum * > SHA256SUMS` writes: the brass-sound download of 1 Dec was refused for it)
_LIST_FILE_NAMES = (".urls", ".sums", ".sha256", ".sha512", ".sha1", ".md5", "SUMS")  # the file names only a checksum or a download list takes (not .md, .txt or .json: a ticket or notes file can hold a command the next program runs)
_HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([A-Za-z_][A-Za-z0-9_]*))")
_ANY_HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)")  # any `<<` that is not a here-string: _HEREDOC reads only the plain forms, this one is the fail-closed test
_HEREDOC_READERS = {"cat", "tee", "node", "perl", "ruby", "php", "deno", "bun", "gh", "git", "sed", "awk", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "jq", "grep"}
_HEREDOC_RUNNERS = {"node", "perl", "ruby", "php", "deno", "bun", "awk", "sed"}
_SHELL_AFTER_PIPE = re.compile(r"(?<![\w.-])(?:bash|sh|zsh|dash|ksh|eval|source|xargs|ssh|su|sudo|env|exec|python[\d.]*|node|perl|ruby|php)(?![\w.-])")


_ANSI_C_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_ANSI_C_NUMBERED = re.compile(r"x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.")


def _pid_then_quote(text, i):
    """True when text[i:i+2] is `$$`, the shell's process number, which the readers step over as one unit before they look for `$'`. Bash pairs
    the dollar signs from the left, so `$$'` is the number then a plain quote and `$$$'x'` is the number then the string `$'x'`. A `$$(` is left
    to the readers' own `$(` rule. (Round 2 of the review of pull request 155: reading the second `$` of `$$'` as the start of `$'..'` let
    `echo $$'\\' ; grep -rn x DIR #'` look like one quoted word.)"""
    return text[i:i + 2] == "$$" and text[i + 2:i + 3] != "("


def _ansi_c_end(text, i):
    """For `$'` at text[i:i + 2]: the index of the closing single quote, or -1 when the string is left open. In the shell's `$'...'` a
    backslash takes the next character, so `\'` does not end the string (issue 154)."""
    j, n = i + 2, len(text)
    while j < n:
        if text[j] == "\\":
            j += 2
        elif text[j] == "'":
            return j
        else:
            j += 1
    return -1


def _ansi_c_value(body):
    """The text the shell makes of the inside of `$'...'`: backslash escapes read, an unknown one left as written. The shell cuts the string at
    the first NUL (`$'a\\0b'` is `a`), so this does too. None when a numbered escape gives a character past ASCII (the shell builds bytes from
    `\\xHH`, so `\\xc3\\xa9` is one letter): the reader is unsure and the caller takes the wide reading."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        if body[i + 1] in _ANSI_C_SIMPLE:
            out.append(_ANSI_C_SIMPLE[body[i + 1]])
            i += 2
            continue
        m = _ANSI_C_NUMBERED.match(body, i + 1)
        if not m:
            out.append(c)
            i += 1
            continue
        code = m.group()
        try:
            ch = chr(ord(code[1]) & 0x1f) if code[0] == "c" else chr(int(code[1:], 16)) if code[0] in "xuU" else chr(int(code, 8) & 0xff)
        except (ValueError, OverflowError):
            return None  # a code point no string holds: unsure
        if ord(ch) > 127:
            return None
        out.append(ch)
        i = m.end()
    return "".join(out).split("\x00")[0]


class _Meta(list):
    """The list _shell_commands fills with (lead, reads) pairs; `tail` is the separator text left after the last command."""
    tail = ""


def _shell_commands(text, written=None, meta=None):
    """-> a list of commands, each a list of (word, quoted), or None when the text cannot be read with certainty. A command ends at an unquoted
    ; & | newline, parenthesis, backtick or `$(`. A redirect and its target are dropped (the targets of output redirects are added to the list
    `written` when one is given). A quoted word is data, except the script of a shell's -c. `$'..'` is read by the shell's own rules (a
    backslash escapes, issue 154). When `meta` is given, one (lead, reads) pair is added for each command: lead is the separator characters
    that came just before it (`|` for a pipe, `||`, `;`, `&&`...), reads is True when the command has an input redirect or here-string."""
    cmds, toks = [], []
    buf, quoted, started, skip, skip_out = [], False, False, False, False
    lead, cmd_lead, reads = "", "", False
    i, n = 0, len(text)

    def end_word():
        nonlocal buf, quoted, started, skip, cmd_lead
        if started:
            if skip:
                skip = False
                if skip_out and written is not None:
                    written.append("".join(buf))
            else:
                if not toks:
                    cmd_lead = lead
                toks.append(("".join(buf), quoted))
        buf, quoted, started = [], False, False

    def end_cmd():
        nonlocal toks, skip, lead, reads
        end_word()
        skip = False
        if toks:
            cmds.append(toks)
            if meta is not None:
                meta.append((cmd_lead, reads))
            lead = ""
            reads = False
        toks = []

    while i < n:
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] != "\n":
                buf.append(text[i + 1:i + 2])
                started = quoted = True
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return None
            buf.append(text[i + 1:j])
            started = quoted = True
            i = j + 1
        elif c == '"':
            j, piece = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                piece.append(text[j])
                j += 1
            if j >= n or "`" in piece or "$(" in "".join(piece):  # a substitution inside quotes runs: unsure
                return None
            buf.append("".join(piece))
            started = quoted = True
            i = j + 1
        elif c in " \t":
            end_word()
            i += 1
        elif c == "#" and not started:
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in ";\n|`()" or (c == "&" and text[i + 1:i + 2] != ">"):
            end_cmd()
            lead += c
            i += 1
        elif c == "$" and text[i + 1:i + 2] == "(":
            end_cmd()
            lead += "$("
            i += 2
        elif _pid_then_quote(text, i):
            buf.append("$$")  # the process number, then a plain quote that the next turn of the loop reads
            started = True
            i += 2
        elif c == "$" and text[i + 1:i + 2] == "'":
            j = _ansi_c_end(text, i)
            if j < 0:
                return None
            value = _ansi_c_value(text[i + 2:j])
            if value is None:
                return None
            buf.append(value)
            started = quoted = True
            i = j + 1
        elif c == "$" and text[i + 1:i + 2] == '"':
            i += 1  # `$"..."` is a double-quoted string (translated, which a command line never is): the quote after it reads it
        elif c in "<>" or (c == "&" and text[i + 1:i + 2] == ">"):
            if c == "<":
                reads = True
            if started and not quoted and "".join(buf).isdigit():
                buf, started = [], False  # the fd number of `2>&1`
            end_word()
            skip_out = c != "<"
            while i < n and text[i] in "<>&|":
                i += 1
            skip = True
        else:
            buf.append(c)
            started = True
            i += 1
    end_cmd()
    if meta is not None and hasattr(meta, "tail"):
        meta.tail = lead  # the separator characters after the last command (the `)` that closes a substitution): _substitution_spans balances the depth with them
    return cmds


def _heredoc_is_data(before, after):
    """True when the body of a heredoc is text that no shell reads: the receiver (the command before `<<`) is a program that only reads it
    (cat, tee, git, gh, sed ...), it is not piped on into a shell or interpreter, and it is not written to a file that could be a script."""
    cmds = _shell_commands(before)
    if not cmds or _SHELL_AFTER_PIPE.search(after):
        return False
    words = [w for w, q in cmds[-1]]
    i = _skip_wrappers(words, scan=False)
    while i < len(words) and (words[i].startswith("-") or words[i].isdigit()):
        i += 1
    if i >= len(words):
        return False
    prog = os.path.basename(words[i])
    if not (prog in _HEREDOC_READERS or re.fullmatch(r"python[\d.]*", prog)):
        return False
    targets = [m.group(1).strip("'\"") for m in _REDIRECT.finditer(before)]
    if prog == "tee":
        targets += [w for w in words[i + 1:] if not w.startswith("-")]
    if all(t.endswith(_DOC_EXTENSIONS) or t == "/dev/null" or t.startswith("&") for t in targets):
        return prog
    return None


def _heredoc_runs_it(prog):
    """True for a receiver that RUNS its heredoc (an interpreter, awk, sed): the body is data to no shell, but it can start a search, so the
    roots it names are still checked (senior review 1 of the issue 130 fix)."""
    return prog in _HEREDOC_RUNNERS or re.fullmatch(r"python[\d.]*", prog) is not None


_PLAIN_PYTHON_FLAGS = {"-", "-I", "-B", "-u", "-E", "-s", "-S", "-q", "-O", "-OO", "-b", "-bb"}  # options that leave stdin as the program


# names a Python program can start another program or reach one by (security review of the issue 363 fix): any of them keeps the body read as before.
# (exec, eval and compile are left out on purpose: a dry check runs `exec(open(f).read())` on its own file, which the wall cannot see into either way)
_PYTHON_STARTS_A_PROGRAM = re.compile(r"\b(?:system|subprocess|popen\w*|spawn\w*|fork\w*|forkpty|exec[lv]\w*|posix_spawn\w*|getattr|__import__|importlib|ctypes|pty|pexpect|runpy|multiprocessing|asyncio)\b")


def _python_reads_its_heredoc(before, body, after=""):
    """True when the receiver before `<<` is a plain `python3 [-I -B ...] [-]` and nothing else (issue 363: no inline program, script, module or
    other operand, which is what keeps `python3 - tar -cf` and `python3 x.py <<EOF` out), the end word of the heredoc stands alone (`after`, the text
    behind it on its line, starts with a space or a shell separator: bash joins `<<E"O"F` into the word EOF, so a line `E` further down would end our
    reading of the body where bash's does not), and its program text names no way to start another program (os.system, subprocess, popen ...:
    _code_commands and _PYTHON_STARTS_A_PROGRAM). Such a heredoc's body is that interpreter's program, never a shell command line."""
    if after and after[0] not in " \t|;&<>)":
        return False
    holder = _shell_commands(before) or [[]]
    prog, rest = _program_of(holder[-1])
    if "-" in rest:
        rest = rest[:rest.index("-") + 1]  # every word after a lone `-` is an argument of the program read from stdin (`python3 - "$f" <<'EOF'`: sys.argv[1]), never one of Python's own options (hub, 1 Dec 2026)
    return (prog is not None and re.fullmatch(r"python[\d.]*", prog) is not None and all(x in _PLAIN_PYTHON_FLAGS for x in rest)
            and not _code_commands(body) and not _PYTHON_STARTS_A_PROGRAM.search(body))


def _operator_is_live(before):
    """False when the text before a `<<` leaves it inside a comment (an unquoted # that starts a word) or inside an open quote: bash starts no heredoc there."""
    sq = dq = False
    i, n = 0, len(before)
    while i < n:
        c = before[i]
        if c == "\\" and not sq:
            i += 2
            continue
        if sq:
            sq = c != "'"
        elif dq:
            dq = c != '"'
        elif c == "$" and _pid_then_quote(before, i):
            i += 2  # the process number: the quote after it is read on its own (the same step _split_statements takes)
            continue
        elif c == "$" and before[i + 1:i + 2] == "'" and not dq:
            j = _ansi_c_end(before, i)
            if j < 0:
                return False  # `$'..` left open: a backslash-quote inside it is no end, so the operator stands in the string (review of #367)
            i = j + 1
            continue
        elif c == "'":
            sq = True
        elif c == '"':
            dq = True
        elif c == "#" and (i == 0 or before[i - 1] in " \t;&|()\n"):
            nl = before.find("\n", i)
            if nl < 0:
                return False  # the comment runs to the end of the text: the operator stands in it
            i = nl  # a comment on an earlier line ends at its newline (the text may hold several lines, review of #367)
        i += 1
    return not (sq or dq)


# an alias, a sourced file (`source`, `.`), an eval or a function definition can turn any word later in the text (a receiver name, even a `<<` line) into other text:
# the operator's meaning is then not ours to say (blind review of #367, tenth round)
_SHELL_REDEFINES = re.compile(r"(?m)(?<![\w.-])(?:alias|eval|source|builtin|command|enable|function|expand_aliases)(?![\w-])"
                              r"|(?:^|[;&|({]|\b(?:then|do|else|builtin|command|eval)[ \t])[ \t]*\.(?=[ \t]|$)|[\w-]+[ \t]*\([ \t]*\)")


_PLAIN_SUBSTITUTION = re.compile(r"\$\([^()'\"`\\$<>#\n]*\)")  # no `#`: in bash ` #)` inside `$(` starts a comment, so that substitution does not close on its line (round 11 review of PR 417)


def _shell_text_unsure(whole):
    """True when the shell text read so far (every shell line before the operator's, and that line whole) holds a construct this reader does not follow, so
    whether a `<<` opens a heredoc is not ours to say: a backslash that ends a line (it joins the next line on) or stands before a `<` (it hides an
    operator), or any `${`, `((`, `$[`, `$(` or backtick at all (a heredoc inside a substitution that closes on its own line has no body in bash; arithmetic and a parameter word keep `<<` as a shift or as text, and their closers are not paired here, so
    none is trusted: the cost is only a refusal of a script that mixes one with a python heredoc). The same holds for an extglob group (`@(..)`, `!(..)`,
    `+(..)`, `*(..)`, `?(..)`) and for `[[`: inside them a `<<` is text, and their closers are not paired here either.
    One substitution is read through: `$(` plain words `)` that holds no quote, backslash, `<`, `$`, backtick or parenthesis, and closes where it opens
    (`f=$(ls -t x | head -1)`), starts no heredoc and hides none, so it is taken out first (the hub's python heredoc on a hand-off file was refused for the
    word `find` in its comment, 1 Dec 2026)."""
    whole = _PLAIN_SUBSTITUTION.sub(" ", whole)
    return (any(x.endswith("\\") for x in whole.split("\n")) or "\\<" in whole or any(t in whole for t in ("${", "((", "$[", "`", "$(", "<(", ">(", "[["))
            or re.search(r"[@!+*?]\(", whole) is not None or _SHELL_REDEFINES.search(whole) is not None)


def _strip_heredocs(command, runner_bodies=None, receivers=None, python_only=False, plain_data=False):
    """The command without the bodies of heredocs whose text no shell reads (see _heredoc_is_data). A heredoc with no terminator line, or
    one handed to a shell (`bash <<EOF`, `cat <<EOF | sh`), keeps its body: it is judged as the commands it is. The bodies of heredocs an
    interpreter runs are dropped too but added to `runner_bodies` when one is given, so the caller can still read them for the roots they name.
    With python_only, only the body of a plain python receiver (_python_reads_its_heredoc) is dropped; every other heredoc keeps its text."""
    if "<<" not in command:
        return command
    lines = command.split("\n")
    out, i = [], 0
    scan = []  # only the lines a shell reads (plain lines, operator lines, end lines): no heredoc body, kept or dropped, enters a quote scan
    while i < len(lines):
        line = lines[i]
        out.append(line)
        scan.append(line)
        i += 1
        m = _HEREDOC.search(line)
        if _ANY_HEREDOC_OP.search(line) and _shell_text_unsure("\n".join(scan[:-1] + [line])):
            # arithmetic (`(( a<<A ))`, `$((1<<2))`, `$[1<<2]`) and `${...}` hold `<<` as text or a shift, a backslash can make or break an operator (`-\<<A`,
            # a `<\` newline `<A` join), and any of them may be opened on an earlier line: the rest stays verbatim (blind reviews of #367)
            out.extend(lines[i:])
            break
        if not m:
            if _ANY_HEREDOC_OP.search(line):
                # a `<<` the pattern above cannot read as a heredoc (`cat <<1X`): bash may still read a body there, so nothing after it is dropped (security review of #367)
                out.extend(lines[i:])
                break
            continue
        if _ANY_HEREDOC_OP.search(line[:m.start()]) or _ANY_HEREDOC_OP.search(line, m.end()):
            # a second `<<` on one line (`cat <<A <<B`, or a quoted one before a real one): bash reads the bodies in order and which end word closes which is not ours to say, so a fake runner heredoc must not hide a real command (blind review of #367)
            out.extend(lines[i:])
            break
        if not _operator_is_live("\n".join(scan) + "\n"):
            # the operator's line ends inside an open quote: bash reads no body before the first newline outside it, so where bodies start is not ours to say (blind review of #367)
            out.extend(lines[i:])
            break
        end = next(g for g in m.groups()[1:] if g is not None)
        j = i
        while j < len(lines) and (lines[j].lstrip("\t") if m.group(1) else lines[j]) != end:
            j += 1
        if (j >= len(lines)
                or line[m.end():m.end() + 1] not in ("", " ", "\t", "|", ";", "&", "<", ">", ")")  # text glued to the end word (<<E"O"F is the word EOF to bash)
                or (m.group(3) is not None and "\\" in m.group(3))  # bash drops the backslash of a double-quoted end word
                or line[m.end():].rstrip().endswith("\\")):  # a line continuation: the body starts after its last line
            # where this body ends is not ours to say: the rest stays verbatim and no later body is dropped (blind review of #367)
            out.extend(lines[i:])
            break
        receiver = _heredoc_is_data(line[:m.start()], line[m.end():])
        # (a quote opened on an earlier line runs on to this one: only the shell lines kept so far count, never a heredoc body; blind review of #367)
        if not _operator_is_live("\n".join(scan[:-1] + [line[:m.start()]])):
            # the `<<` stands in a comment or an open quote: bash reads no heredoc there, so the lines below it are commands, not a body, and which later
            # operators are real is not ours to say: the rest stays verbatim (security review of #367)
            out.extend(lines[i:])
            break
        if (receiver and not _heredoc_runs_it(receiver) and m.group(2) is None and m.group(3) is None and "\\" not in m.group(0)
                and re.search(r"\$\(|`", "\n".join(lines[i:j]))):
            # A body is text only when bash will not expand it. With a bare end word (`<<EOF`) every `$(..)`, backtick and `${x:-$(..)}` in the body runs in the
            # shell before the receiver sees it, so a text reader's body (cat, git, gh) stays and is judged as commands. A quoted or backslashed end word, or a
            # body with no command substitution, is still text (review of PR 428).
            receiver = None
        if receiver and python_only and not (re.fullmatch(r"python[\d.]*", receiver) and _python_reads_its_heredoc(line[:m.start()], "\n".join(lines[i:j]), line[m.end():])):
            # plain_data also drops the body of a receiver that only reads or writes it as text (cat into a document file, git, gh): never an interpreter, awk or sed
            if not (plain_data and not _heredoc_runs_it(receiver)):
                receiver = None
        if receiver:
            if runner_bodies is not None and _heredoc_runs_it(receiver):
                body = "\n".join(lines[i:j])
                # A plain `python3 [-I] [-]` program that starts no other program (issue 363) is not read for a search its strings spell out: bash_hits
                # still refuses every listed path the whole text names, and what it starts (os.system, subprocess, popen) is read as before.
                if not (re.fullmatch(r"python[\d.]*", receiver) and _python_reads_its_heredoc(line[:m.start()], body, line[m.end():])):
                    runner_bodies.append(body)
                if receivers is not None:
                    holder = _shell_commands(line[:m.start()]) or [[]]
                    prog, rest = _program_of(holder[-1])
                    if prog == receiver and not _has_own_program(prog, rest):
                        # credit only an interpreter that really reads this heredoc as its program (a `python3 a.py <<EOF` runs a.py, so a later
                        # pipe-fed python gets none of it)
                        receivers[receiver] = receivers.get(receiver, 0) + 1
            i = j + 1
        else:
            out.extend(lines[i:j + 1])
            i = j + 1
        scan.append(lines[j])
    return "\n".join(out)


def _split_statements(text):
    """-> [(statement text, separator)] split at an unquoted ; newline && || | & outside parentheses (quotes and backslashes respected)."""
    out, start, depth, i, n = [], 0, 0, 0, len(text)
    sq = dq = False
    while i < n:
        c = text[i]
        if c == "\\" and not sq:
            i += 2
            continue
        if not sq and not dq and _pid_then_quote(text, i):
            i += 2  # `$$` is the process number; the quote after it is read on its own
            continue
        if c == "$" and text[i + 1:i + 2] == "'" and not sq and not dq:
            j = _ansi_c_end(text, i)
            i = n if j < 0 else j + 1  # `$'..'` ends at the first quote no backslash takes (an open one runs to the end)
            continue
        if c == "'" and not dq:
            sq = not sq
        elif c == '"' and not sq:
            dq = not dq
        elif not sq and not dq:
            if c == "(":
                depth += 1
            elif c == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and c in ";\n|&":
                if c == "&" and (text[i - 1:i] in (">", "<") or text[i + 1:i + 2] == ">"):
                    i += 1
                    continue
                sep = c
                if c in "|&" and text[i + 1:i + 2] == c:
                    sep = c * 2
                out.append((text[start:i], sep))
                i += len(sep)
                start = i
                continue
        i += 1
    out.append((text[start:], ""))
    return out


_ASSIGN = re.compile(r"[ \t]*([A-Za-z_][A-Za-z0-9_]*)=((?:[A-Za-z0-9_./:@%+=,~-]|\$HOME|\$\{HOME\})*)[ \t]*\Z")
_ASSIGN_REF = re.compile(r"[ \t]*[A-Za-z_][A-Za-z0-9_]*=(?:[A-Za-z0-9_./:@%+=,~-]|\$HOME|\$\{HOME\}|\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\})*[ \t]*\Z")
_SHELL_SET_NAMES = {"PWD", "OLDPWD", "_", "RANDOM", "SECONDS", "LINENO", "SHLVL", "PPID", "UID", "EUID"}
_BLOCK_START = re.compile(r"[ \t]*(?:if|then|else|elif|fi|for|while|until|do|done|case|esac|select|function|!|\{|\})(?![\w-])")
# `printf` is safe only when the word after it is a plain format that cannot be an option: a bare word with no `-`, `$`, quote, backslash or glob, or a whole single- or
# double-quoted string that does not start with `-` or `$`, and then ends the word. Anything else (`-v`, `''-v`, `"-"v`, `\-v`, `$'-v'`, `$o`, `-[v]`, `--`) may be `printf -v NAME`,
# which assigns the variable another word names, so it ends the trust (blind review of the rule-g wall change, rounds 2 and 3: a list of spellings of `-v` is a race it loses).
_PRINTF_FORMAT_FIRST = (r"(?:[ \t]+(?:[A-Za-z0-9_%./:@+,=]+|'[^'\-][^']*'|\"[^\"$`\\\-][^\"]*\")(?=[ \t;&|)\n]|\Z)|[ \t]*(?=[;&|)\n]|\Z))")
# a statement that can bind a variable without naming it, or through a name held in another: `. file`, source, eval, read, mapfile, declare -n,
# printf -v, getopts, let, a process substitution. The first one ends the trust in every value _resolve_vars knows.
_UNSEEN_REBIND = re.compile(r"(?:^|[\s;&|({`])[\\'\"]*(?:\.|source|eval|read|mapfile|readarray|getopts|let|declare|typeset|local|export|readonly|unset"
                            r"|trap|alias|shopt|enable|function)[\\'\"]*(?=[\s;&|)}`]|$)"
                            r"|\bprintf\b(?!" + _PRINTF_FORMAT_FIRST + r")|\bwait\b[^;&|\n]*?\s-[A-Za-z]*p"  # printf -v NAME and printf -vNAME, wait -p NAME
                            r"|[<>]\(|\$\(\(|\(\(")  # (a builtin's name quoted or backslashed is still the builtin: 'read' W, \eval x)


# Programs that are plain files on disk: a child process can never change the parent shell's variables. Any other first word of a statement may be a
# function, an alias or a builtin that runs a trap, and so can rebind a variable that no assignment names, so it ends the trust (issue 130, review 2).
_CHILD_ONLY = {"cd", "pushd", "popd", "echo", "printf", "cat", "ls", "pwd", "true", "false", ":", "head", "tail", "wc", "sort", "uniq", "grep", "egrep",
               "fgrep", "rg", "find", "fd", "cp", "mv", "rm", "mkdir", "rmdir", "touch", "chmod", "chown", "ln", "tee", "sed", "awk", "diff", "stat", "du",
               "tar", "zip", "unzip", "gzip", "rsync", "curl", "wget", "git", "gh", "docker", "node", "bash", "sh", "timeout", "sleep", "date", "jq", "tr",
               "cut", "basename", "dirname", "readlink", "realpath", "mktemp", "perl", "ruby", "php", "xargs", "env", "sudo", "gitleaks", "lane.sh"}  # lane.sh is a script on disk: a child process, so it cannot rebind a name in this shell
_LEADING_ASSIGN = re.compile(r"[ \t]*[A-Za-z_][A-Za-z0-9_]*=\S*[ \t]+")


def _first_word_is_child_only(text):
    t = text
    while _LEADING_ASSIGN.match(t):
        t = t[_LEADING_ASSIGN.match(t).end():]
    m = re.match(r"[ \t]*[\\'\"]*([^\s;&|()<>\\'\"]+)", t)
    if not m:
        return False
    word = m.group(1).rsplit("/", 1)[-1]
    return word in _CHILD_ONLY or re.fullmatch(r"python[\d.]*", word) is not None


def _subst(text, known):
    """`$NAME` and `${NAME}` replaced by their known value, outside single quotes."""
    if not known or "$" not in text:
        return text
    out, i, n, sq, dq = [], 0, len(text), False, False
    while i < n:
        c = text[i]
        if c == "\\" and not sq:
            out.append(text[i:i + 2])
            i += 2
            continue
        if not sq and not dq and _pid_then_quote(text, i):
            out.append("$$")
            i += 2
            continue
        if c == "$" and text[i + 1:i + 2] == "'" and not sq and not dq:
            j = _ansi_c_end(text, i)
            j = n - 1 if j < 0 else j  # no name is replaced inside `$'..'`
            out.append(text[i:j + 1])
            i = j + 1
            continue
        if c == "'" and not dq:
            sq = not sq
        elif c == '"' and not sq:
            dq = not dq
        elif c == "$" and not sq:
            m = re.match(r"\$(?:\{(\w+)\}|(\w+))", text[i:])
            name = (m.group(1) or m.group(2)) if m else None
            if name in known:
                out.append(known[name])
                i += m.end()
                continue
        out.append(c)
        i += 1
    return "".join(out)


# Case 15 (1 Dec 2026, lane rule-g): the one argument of gh issue|pr --body or git commit -m written as `"$(cat <<'TAG' ... TAG)"` is a message, not code. Only this exact shape:
# the command is first in its statement, every word before the option is plain (a word, or a quoted text with no $ ` or backslash), the heredoc tag is single-quoted (an
# unquoted tag expands $( ) in the body), the first line equal to the tag (read line by line from the header's newline, the first body line too, as bash does) is the last line before `)"`, and cat prints it. The body is replaced by a plain `"x"` so the rest of the
# wall reads the same command it would read for `--body "x"`.
_MESSAGE_HEREDOC = re.compile(
    r"(?P<lead>(?:^|(?<=[;&|\n]))[ \t]*"
    r"(?:gh[ \t]+(?:issue|pr)[ \t]+(?:create|comment|edit|close|review)|git(?:[ \t]+-C[ \t]+[^\s;&|<>`$()\"'\\]+)?[ \t]+(?:commit|tag|merge))"
    r"(?:[ \t]+(?:[^\s;&|<>`$()\"'\\]+|\"[^\"$`\\\n]*\"|'[^'\n]*'))*?"
    r"[ \t]+(?:-b|--body|-m|--message)(?:=|[ \t]+))"
    r"\"\$\(cat[ \t]+<<'(?P<tag>[A-Za-z_][A-Za-z0-9_]*)'[ \t]*\n"
    r"(?:(?!(?P=tag)\n)[^\n]*\n)*(?P=tag)\n\)\"",
    re.DOTALL)


# Case 3 (1 Dec 2026, hub): `cat > FILE <<'TAG' ... TAG` writes its body to FILE: the body is data. Only this shape: first in its statement, a plain FILE word that is a note (.md or .txt), a single-quoted
# plain tag with nothing after it on the header line (a pipe or `;` after it would feed or follow the body), the body read line by line to the first line that is exactly TAG.
_FILE_HEREDOC = re.compile(
    r"(?P<lead>(?:^|(?<=[;&|\n]))[ \t]*cat[ \t]*>>?[ \t]*(?P<file>[A-Za-z0-9_./~@+,:%-]+\.(?:md|txt))[ \t]*<<'(?P<tag>[A-Za-z_][A-Za-z0-9_]*)'[ \t]*\n)"
    r"(?:(?!(?P=tag)\n)[^\n]*\n)*(?P=tag)(?=\n|\Z)")
# Programs that only print, search or move about: a statement that starts with one cannot run the file the heredoc wrote (no shell, interpreter, xargs, find, rg --pre, sort -S
# --compress-program ...).
_QUIET_FIRST = {"echo", "printf", "cat", "grep", "egrep", "fgrep", "head", "tail", "wc", "cut", "tr", "nl", "ls", "cd", "pwd", "true", "false", ":", "date", "sleep", "mkdir", "touch"}


# 2 Dec 2026 (the rule-g lane's own refused call): `cat > /ABS/FILE.py <<'TAG' ... TAG` followed by `python3 -I /ABS/FILE.py` writes a small program whose strings may spell a search
# (`git grep -n x -- .`). Only the SEARCH reading (bash_hits) skips such a body; every listed-path, protected-file and write check still reads the whole text, body included,
# exactly as for `python3 - <<'TAG'` (blind reviews of the first version, which folded the body before any check). The body is dropped only when it parses as Python, names no
# way to start a program (_code_commands, _PYTHON_STARTS_A_PROGRAM, and exec/eval/compile/builtins), the file is an absolute path named once besides its one run, that run
# comes AFTER the heredoc and is `python3 -I [-B -s -S -u] FILE [plain words]`, and nothing else in the command can run it: every other statement starts with a quiet program or
# is a lone `X=word` assignment to a 1-2 letter name (never HOME, PATH, PYTHON*, LD_* ...), and no `( ) { }` stands in the rest (a function named `cat` would take the body).
_PY_FILE_HEREDOC = re.compile(
    r"(?P<lead>(?:^|(?<=[;&|\n]))[ \t]*cat[ \t]*>>?[ \t]*(?P<file>/[A-Za-z0-9_./@+,:%-]+\.py)[ \t]*<<'(?P<tag>[A-Za-z_][A-Za-z0-9_]*)'[ \t]*\n)"
    r"(?P<body>(?:(?!(?P=tag)\n)[^\n]*\n)*)(?P=tag)(?=\n|\Z)")
_PYTHON_RUNS_FILE = re.compile(r"[ \t]*python[\d.]*(?:[ \t]+-[BsSu])*[ \t]+-I(?:[ \t]+-[BsSu])*[ \t]+(?P<file>/[A-Za-z0-9_./@+,:%-]+\.py)(?:[ \t]+[A-Za-z0-9_./~@+,:%=$-]+)*[ \t]*")
_LANE_ASSIGNMENT = re.compile(r"[A-Za-z][A-Za-z0-9]?=[A-Za-z0-9_./~@+,:%=-]*")
_PY_FILE_EXTRA = re.compile(r"\b(?:exec|eval|compile|builtins|__builtins__|globals|vars|__dict__|breakpoint)\b")


def _plain_python_program(body):
    """True when `body` is Python source that parses and names no way to start another program (the test `python3 - <<'TAG'` gets, plus exec, eval and compile)."""
    if _code_commands(body) or _PYTHON_STARTS_A_PROGRAM.search(body) or _PY_FILE_EXTRA.search(body):
        return False
    try:
        ast.parse(body)
    except Exception:  # SyntaxError, ValueError (a null byte), RecursionError, MemoryError: not a program we can vouch for
        return False
    return True


def _drop_python_file_bodies(command):
    """`command` with the body of each `cat > /ABS/FILE.py <<'TAG'` heredoc left out when nothing but a plain `python3 -I FILE` can run it (see _PY_FILE_HEREDOC). Used for the
    search reading only; the text every other check reads keeps the body."""
    def drop(m):
        text = m.string
        before, after = text[:m.start()], text[m.end():]
        if "<<" in before or "\\" in before or "`" in before or "#" in before or not _quotes_closed(before):
            return m.group(0)
        if not _plain_python_program(m.group("body")):
            return m.group(0)
        if re.search(r"\$\(|`|<\(|>\(|\$\{|<<|\\|[(){}]", before + "\n" + after):
            return m.group(0)
        runs = 0
        for part, is_after in ((before, False), (after, True)):
            for seg in _segments(part):
                run = _PYTHON_RUNS_FILE.fullmatch(seg)
                if run and is_after and run.group("file") == m.group("file"):
                    runs += 1  # python3 -I runs the very file whose text was just judged a plain program
                    continue
                if _LANE_ASSIGNMENT.fullmatch(seg.strip()):
                    continue
                first = re.match(r"[ \t]*([^\s;&|()<>\\'\"$]+)", seg)
                if seg.strip() and (not first or first.group(1) not in _QUIET_FIRST):
                    return m.group(0)
        if text.count(m.group("file")) != 1 + runs:
            return m.group(0)
        # the whole write is read as `true`: a redirect to a .py file would make _searches give up (text written to a file that could be a script), and the write is
        # judged in full by every other check, which reads the original text
        return "true"
    return _PY_FILE_HEREDOC.sub(drop, command)


def _fold_message_heredocs(command):
    """Fold only a message heredoc that bash certainly reads as one: nothing before it may be able to change what its text means, so no earlier heredoc (`<<`, whose body
    could end inside ours), backslash, backtick or odd quote. Otherwise the command is read whole, as before (PR 389 review). A `cat > FILE <<'TAG'` note body is folded the
    same way, and only when the rest of the command cannot run FILE: no expansion that could build a command, and every other statement starts with a quiet program."""
    def fold(m):
        before = command[:m.start()]
        # a `#` in the lead or before it starts a comment in bash: there is no heredoc then, and the lines the pattern took for a body are commands (PR 389 review round 3)
        if "<<" in before or "\\" in before or "`" in before or "#" in before or "#" in m.group("lead") or not _quotes_closed(before):
            return m.group(0)
        return m.group("lead") + '"x"'

    def fold_file(m):
        command = m.string  # the text after the message folds, so the offsets agree
        before = command[:m.start()]
        if "<<" in before or "\\" in before or "`" in before or "#" in before or not _quotes_closed(before):
            return m.group(0)
        rest = command[:m.start()] + command[m.end():]
        if re.search(r"\$\(|`|<\(|>\(|\$\{|<<|\\", rest) or command.count(m.group("file")) != 1:
            return m.group(0)
        for seg in _segments(rest):
            first = re.match(r"[ \t]*([^\s;&|()<>\\'\"$]+)", seg)
            if seg.strip() and (not first or first.group(1) not in _QUIET_FIRST):
                return m.group(0)
        return m.group("lead") + "x\n" + m.group("tag")
    return _FILE_HEREDOC.sub(fold_file, _MESSAGE_HEREDOC.sub(fold, command))


_BODY = object()  # stands for a heredoc's body among the statements _resolve_vars reads


def _group_chars(text):
    """`text` with what cannot start a group or a substitution left out: everything inside single quotes, and inside double quotes everything but a backtick, `$(` and `${`.
    A `(`, `)`, `{` or `}` in the quoted text of `python3 -c "print({1: (2, 3)})"` is a letter the child program reads, not a subshell of this shell (2 Dec 2026, the album-doctor
    lane: a json program in a python3 -c ended the wall's trust in every variable set before it, `cd $RO` then landed nowhere, and the call was refused as a change to the wall).
    The text is returned as written when a quote is left open, or when it holds `$'` or `$"` (their quoting rules differ), so a doubt keeps the stricter reading.
    It is also returned as written when it holds a `#` or a backslash-newline: a `#` comment and a line continuation each hide the rest of a line from bash, and either can
    carry an unbalanced quote that bash ignores while this helper would honour it and mask the `(){}` or `${` that ends the trust (2 Dec 2026, blind review of this change:
    `echo a # '` then a `g() { ..; } ; g # '` function that evals a rebind, and a double-quoted `${!n:=..}` split by a backslash-newline after the `$`, let a rebind to the
    wall folder past `_resolve_vars`)."""
    if "$'" in text or '$"' in text or "#" in text or "\\\n" in text:
        return text
    out, i, n, quote = [], 0, len(text), ""
    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            i += 1
        elif c == "\\" and i + 1 < n:  # outside quotes the escaped character stays in the text; inside double quotes it is a letter
            if not quote:
                out.append(text[i:i + 2])
            i += 2
        elif quote == '"':
            if c == '"':
                quote = ""
                i += 1
            elif c == "`":
                out.append(c)
                i += 1
            elif c == "$" and text[i + 1:i + 2] in ("(", "{"):
                out.append(text[i:i + 2])
                i += 2
            else:
                i += 1
        elif c in "'\"":
            quote = c
            i += 1
        else:
            out.append(c)
            i += 1
    return text if quote else "".join(out)


_FOR_HEADER = re.compile(r"[ \t]*for[ \t]+[A-Za-z_]\w*[ \t]+in(?:[ \t]+[^$`(){}<>\\\n]*)?[ \t]*\Z")
_LOOP_DO = re.compile(r"[ \t]*do(?![\w-])[ \t]*")
_LOOP_DONE = re.compile(r"[ \t]*done[ \t]*")  # `done` and nothing after it: a redirect or a word there is read by the shell
_SET_POSITIONALS = re.compile(r"[ \t]*set[ \t]+--(?:[ \t]+\$?[A-Za-z0-9_./:@%+=,-]+)*[ \t]*")  # `set -- $p` and plain words only: no quote, brace, parenthesis or redirect


def _plain_for_loop_end(statements, start, known):
    """The index of the `done` statement that closes the `for NAME in plain words` loop starting at statements[start], or None when that statement is no such loop or
    the loop is not plain. 2 Dec 2026 (the rule-g lane's own refused loop, and album-lockstep's copy loop): a `for` statement ended the trust in every value known so far
    (it is no plain program, so it could be a function), and a later `cd $W` or `cp $D/$1 ..` was read with an unknown $W or $D. A `for` loop is a keyword, never a function.
    The values stay trusted through it only when the whole loop (up to its `done`, nested `for` loops included) is plain: the word list has no variable, substitution,
    redirect or glob-free quoting trick; every statement of the body is a plain program (the same test as outside a loop) or `set -- ...`, which changes only the numbered
    parameters; nothing in it can bind a name without naming it (`read`, `eval`, `.`, `export` ... as everywhere); and no known name is written anywhere in it, so a value
    cannot change from one pass to the next (`for i in 1 2; do cd $W; W=/wall; done` reads the first $W as it was before, the second as /wall: that loop is not plain)."""
    head = statements[start][0]
    if head is _BODY or not _FOR_HEADER.match(head):
        return None
    depth, texts = 0, []
    for j in range(start, len(statements)):
        text = statements[j][0]
        if text is _BODY:
            return None
        texts.append(text)
        do = _LOOP_DO.match(text)
        core = text[do.end():] if do else text
        if _FOR_HEADER.match(core):
            depth += 1
            continue
        if _LOOP_DONE.fullmatch(core):
            depth -= 1
            if depth == 0:
                break
            continue
        if not core.strip() or _SET_POSITIONALS.fullmatch(core):
            continue
        if _UNSEEN_REBIND.search(core) or not _first_word_is_child_only(core) or re.search(r"[(){}`]", _group_chars(core)):
            return None
    else:
        return None  # no `done` ends it
    whole = "\n".join(texts)
    for name in known:
        # the name as written, and with every quote taken out (`W""W` is the name WW once bash has read it)
        for seen in (whole, re.sub(r"['\"]", "", whole)):
            if re.search(r"(?<![\w$])%s(?!\w)" % name, re.sub(r"\$\{%s\}|\$%s(?!\w)" % (name, name), " ", seen)):
                return None
    return j


def _inside_plain_quotes(before):
    """True when the text `before` ends inside a single or double quote that opened cleanly: no `#`, backslash-newline, `$'`, `$"`, backtick or `$(` anywhere in it
    (any of those could change what a quote means or start a command that reads on), and no heredoc operator. A doubt answers False, the old reading."""
    if re.search(r"\$['\"(]|#|`|\\\n|<<", before):
        return False
    quote, i, n = "", 0, len(before)
    while i < n:
        c = before[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        i += 1
    return quote != ""


def _resolve_vars(command, in_groups=False):
    """The command with `$NAME` written out for every plain assignment (`W=/abs/dir; cd $W`) that runs unconditionally before the use: the
    statements up to the first one that sits inside a block, subshell or heredoc, leaving out any assignment that stands behind && || | or &
    (a pipeline or && chain on an earlier line does not stop the lines after it: they run whatever it did). The text a later check reads then names
    the folder the shell will really use. A name that is reassigned later in any other way, or set from anything but plain text or names already known, is dropped
    (it stays as `$NAME`; the write check fails closed on that only for a RELATIVE operand after a `cd $NAME`, and lets an operand that starts with `$` through).
    A statement with ( ) or a backtick gets no value written in by default, because a subshell can assign a name its parent holds. evaluate reads the call a second
    time with in_groups=True, which writes the parent's values into those statements too (the reading the wall made before PR 384), and refuses when either reading is
    refused: `W=<wall>; (echo x > $W/no_ai_wall.py)` is caught by the second reading, `W=<safe>; (W=<wall>; cd $W; ...)` by the first."""
    if "$" not in command or "=" not in command:
        return command
    known, out, collecting, lead = {}, [], True, ""
    heredoc = _HEREDOC.search(command)
    if heredoc and "\n" not in command[heredoc.start():] and _inside_plain_quotes(command[:heredoc.start()]):
        heredoc = None  # `<<'EOF'` in the quoted text of a lane message, with no line after it for a body: it is a letter, not a heredoc, and the statements before it still resolve
    body = after = None
    if heredoc and len(_HEREDOC.findall(command)) == 1:
        # Case 16 (1 Dec 2026, band-tracks): one heredoc, its body data to the parent shell, ended by its tag line; the lines after it run as plainly as the lines before it,
        # so the values known up to the heredoc's own line still hold there (`cat > f <<'E' .. E` then `cd $L/x; cp ../a b` was refused for an unresolved $L).
        nl = command.find("\n", heredoc.end())
        # PR 389 review: only when the wall reads the heredoc exactly as bash does: the delimiter ends where the pattern ends (no quoted tail, no hyphen), and the `<<` is not
        # inside quotes, after a backslash or in a comment (an odd quote, a backslash or a # anywhere before it means the text is not trusted).
        before, nxt = command[:heredoc.start()], command[heredoc.end():heredoc.end() + 1]
        if nxt not in ("", " ", "\t", ";", "&", "|", ")", "<", ">", "\n") or "\\" in before or "#" in before or before.count("'") % 2 or before.count('"') % 2:
            nl = -1
        tag = heredoc.group(2) if heredoc.group(2) is not None else heredoc.group(3) if heredoc.group(3) is not None else heredoc.group(4)
        # PR 389 review round 3: an unquoted tag lets the parent shell expand the body (`${D:=x}` rebinds D), so its body is not data: only a quoted tag counts
        if heredoc.group(2) is None and heredoc.group(3) is None:
            nl = -1
        if nl >= 0 and tag:
            pos = nl + 1
            while pos <= len(command):
                end = command.find("\n", pos)
                line = command[pos:] if end < 0 else command[pos:end]
                if (line.lstrip("\t") if heredoc.group(1) else line) == tag:
                    body, after = command[nl + 1:(len(command) if end < 0 else end + 1)], ("" if end < 0 else command[end + 1:])
                    break
                if end < 0:
                    break
                pos = end + 1
    if body is not None:
        head, tail = command[:nl + 1], ""
        first = _split_statements(head)
        if first and first[-1] == ("", ""):
            first.pop()  # the heredoc's own line ends in the newline that the body follows
        statements = first + [(_BODY, "")] + _split_statements(after)
    else:
        cut = command.rfind("\n", 0, heredoc.start()) + 1 if heredoc else len(command)  # no statement from the heredoc's line on is a plain assignment
        head, tail = command[:cut], command[cut:]
        statements = list(_split_statements(head))
    safe_until = -1  # statements up to this index belong to a plain `for` loop that cannot change a known name (_plain_for_loop_end)
    for idx, (text, sep) in enumerate(statements):
        if text is _BODY:
            out.append(body)
            continue
        if not text.strip():
            # A blank statement (a `;` at the end of a line, a blank line) runs nothing and binds nothing. It was read as a statement that starts with no known program, so it ended the
            # trust in every value known so far: `L=<dir>; mkdir -p $L/x;` newline `cp a/*.json $L/y/` left $L unresolved and was refused (sing-engine, 1 Dec 2026). It keeps
            # the separator before it as the lead, so a line after `a &&` newline is still behind a connector.
            out.append(text + sep)
            continue
        if idx > safe_until:
            end = _plain_for_loop_end(statements, idx, known)
            if end is not None:
                safe_until = end
        if re.search(r"[()`]", _group_chars(text)) and not in_groups:  # a `(` in quoted text (a lane message, a python -c program) starts no subshell
            # blind and security review of this change: a subshell or substitution can assign a name its parent holds (`W=/safe; (W=/wall; cd $W; ...)`) or bind one
            # without naming it (`(eval "$X=/wall"; cd $W)`), and _split_statements keeps the whole ( .. ) as one statement. No known value is written into such a
            # statement in this reading: its $NAME stays as written. The write check does NOT fail closed on that (it lets an operand that starts with `$` through);
            # the second reading, in_groups=True, writes the parent's values in and catches `W=<wall>; (echo x > $W/f)`. The rebind check below still ends the trust after it.
            s = text
        else:
            s = _subst(text, known)
        # An assignment is recorded only when it runs in the shell itself, every time: the statement before it did not end in && || | or & (1 Dec 2026, the
        # sound-gate lane: `git status 2>&1|tail -1` on line one made every later assignment unknown, `cd $L` then landed nowhere the wall could read, and a
        # call that touched nothing listed was refused whole). A line AFTER a pipeline or an && chain runs whatever the chain did, so it is as plain as a
        # first line; the statement that sits behind a connector, and any assignment inside a block, subshell or heredoc, is still never recorded.
        behind_connector = lead in ("&&", "||", "|", "&", "|&")
        lead = sep
        # an assignment whose value reads a name already known (`S=$W/step11` after `W=/abs/dir`) is as plain as one written out: the text is
        # read after the substitution, so a name that is not known leaves its `$` behind and _ASSIGN refuses it
        m = _ASSIGN.match(s) if collecting and not behind_connector and _ASSIGN_REF.match(text) else None
        # blind review of this change: a value put together from a name is not recorded when a ~ sits anywhere but its first character (bash expanded the
        # tilde where the other name was assigned, so S=/$W is //home/u/.., not /~/..); an assignment that ends in | or & runs in a subshell and changes nothing
        # here; PWD, OLDPWD, _, RANDOM, SECONDS, LINENO and BASH_* change without the text naming them, and IFS changes how every later $NAME is split
        if m and ((s != text and "~" in m.group(2)[1:]) or sep in ("|", "&", "|&") or m.group(1) in _SHELL_SET_NAMES or m.group(1).startswith("BASH")):
            m = None
        if m and m.group(1) == "IFS":
            m = None
        if re.match(r"[ \t]*IFS=", text):
            known.clear()
            collecting = False
        if m:
            known[m.group(1)] = m.group(2)
        else:
            if idx > safe_until and (_UNSEEN_REBIND.search(text) or _UNSEEN_REBIND.search(s) or not _first_word_is_child_only(s) or re.search(r"[(){}`]", _group_chars(text))):
                # a sourced file, eval, read, `<(`, a trap, an alias, or a call to something that is no plain program (a function) can set any
                # variable without naming it: nothing known is trusted past here
                known.clear()
                collecting = False
            for name in list(known):
                # keep a value only when every later mention of the name is a plain read ($NAME or ${NAME}); NAME+=, NAME[0]=, ((NAME=..)),
                # ${NAME:=..}, declare -n, read, export and every other form leave a bare mention behind and drop it
                if re.search(r"(?<![\w$])%s(?!\w)" % name, re.sub(r"\$\{%s\}|\$%s(?!\w)" % (name, name), " ", text)):
                    del known[name]
        if _BLOCK_START.match(text) or re.search(r"[(){}`]", _group_chars(text)):
            collecting = False
        out.append(s + sep)
    out.append(tail)  # as written: a heredoc's child shell never sees a variable the parent did not export
    return "".join(out)


# options that take a value, so the word after one is not an operand (a search root or a pattern)
_VALUE_SHORT = {"grep": "ABCmefdD", "rg": "gtTABCmjMEfedr", "fd": "eEtdSczjxXo", "tree": "LPIo", "du": "dBtX", "ls": "IwT"}
_VALUE_LONG = {
    "grep": {"--after-context", "--before-context", "--context", "--max-count", "--regexp", "--file", "--directories", "--devices", "--include", "--exclude",
             "--exclude-dir", "--include-dir", "--label", "--binary-files"},
    "rg": {"--glob", "--iglob", "--type", "--type-not", "--type-add", "--after-context", "--before-context", "--context", "--max-count", "--threads",
           "--max-columns", "--encoding", "--file", "--regexp", "--max-depth", "--maxdepth", "--max-filesize", "--sort", "--sortr", "--pre", "--pre-glob",
           "--replace", "--colors", "--path-separator", "--context-separator", "--ignore-file", "--engine"},
    "fd": {"--extension", "--exclude", "--type", "--max-depth", "--min-depth", "--exact-depth", "--size", "--color", "--threads", "--owner", "--changed-within",
           "--changed-before", "--ignore-file", "--format", "--max-results", "--batch-size", "--path-separator"},
    "tree": {"--charset", "--filelimit", "--sort", "--timefmt"},
    "du": {"--max-depth", "--block-size", "--threshold", "--exclude-from", "--exclude", "--files0-from", "--time-style"},
    "ls": {"--ignore", "--width", "--tabsize", "--sort", "--time", "--format", "--color", "--block-size"},
}
_PATTERN_OPTIONS = ("-e", "-f", "--regexp", "--file", "--files", "-g")  # a pattern given by option: every operand is then a path
_SEARCH_KEY = {"grep": "grep", "egrep": "grep", "fgrep": "grep", "zgrep": "grep", "rg": "rg", "ag": "rg", "ack": "rg", "fd": "fd", "fdfind": "fd"}
_ROOTS_ONLY = {"rsync", "tar", "zip", "locate", "mlocate", "plocate", "scp"}  # name their own folders; with none named they walk nothing


def _operands(key, rest):
    """The non-option words of a command line, past each option's value."""
    out, i = [], 0
    while i < len(rest):
        w = rest[i]
        i += 1
        if w == "--":
            out.extend(rest[i:])
            break
        if w.startswith("--"):
            if "=" not in w and w in _VALUE_LONG.get(key, ()):
                i += 1
        elif w.startswith("-") and len(w) > 1:
            if w[-1] in _VALUE_SHORT.get(key, ""):
                i += 1
        else:
            out.append(w)
    return out


_FIXED_PLACE = re.compile(r"/[A-Za-z0-9_.@%+=,:/-]*")  # no wildcard, quote, backslash, variable or substitution: the word is exactly the path it spells


def _fixed_place(w):
    """True only for a plain absolute path that means the same place whatever folder the shell is in: written out in full (no wildcard, variable,
    tilde or substitution), already normal (no `..`, `.` or doubled slash), and not under /proc or /dev, whose paths (/proc/self/cwd, /dev/fd/..)
    name the shell's own folder. `~` and $HOME are not fixed: the text may rebind HOME, and `~+`, `~-`, `~name` and $PWD name other folders."""
    if not _FIXED_PLACE.fullmatch(w) or "//" in w or os.path.normpath(w) != (w.rstrip("/") or "/"):  # normpath keeps a leading //
        return False
    return not re.match(r"/(?:proc|dev)(?:/|\Z)", w)


def _names_a_root(words, cur, unknown=False):
    """True when one of the operands plainly names a place to search: a path, a wildcard, or something that exists. unknown: the working folder is
    one the text cannot name, so a relative root lands somewhere unseen and only roots that are absolute, under ~ or from a variable count."""
    if unknown:
        return bool(words) and all(_fixed_place(w) for w in words)
    for w in words:
        if "/" in w or w.startswith((".", "~", "$")) or any(ch in GLOB_CHARS for ch in w) or os.path.lexists(expand(w, cur)):
            return True
    return False


_FEEDERS = ("xargs", "parallel")  # the programs that run a command with words taken from their input (xargs, issue 154; parallel, issue 161)
_XARGS_FLAGFREE_WORD = re.compile(r"[A-Za-z0-9_./:@%+=, ]*")  # a word of an echo or printf that cannot carry a flag: no dash, no escape, no expansion


_XARGS_SAFE_LONG = frozenset({"--null", "--no-run-if-empty", "--max-args", "--max-procs", "--max-lines", "--max-chars", "--verbose", "--exit",
                              "--open-tty", "--interactive", "--show-limits", "--process-slot-var"})


def _xargs_input_is_flagfree(cmds, meta, k):
    """True when command k (an xargs) reads only the plain words of the echo or printf piped straight into it, none of which can start an
    option (issue 154): `echo hi | xargs grep x DIR`. Anything else (another producer, a file, a here-string, `-a FILE`, a variable, a wildcard or an
    escape in the words) can hand the search the flag `-r` on its input, so the search is read as possibly recursive."""
    lead, reads = meta[k]
    if k == 0 or reads or lead.replace("\n", "") not in ("|", "|&"):
        return False
    xargs_words = [w for w, q in cmds[k]]
    feeders = [i for i, w in enumerate(xargs_words) if os.path.basename(w) in _FEEDERS]
    if len(feeders) > 1:
        return False  # a feeder run by a feeder (`xargs xargs grep x DIR`): the inner one takes input of its own
    feeder = feeders[0] if feeders else None
    if feeder is not None and os.path.basename(xargs_words[feeder]) == "parallel":
        # GNU parallel (issue 161) puts its input where `{}` stands, reads it from `:::` and `::::`, a file or another delimiter, and has far
        # more options than xargs: any option before its command, and any replacement string or `:::` word, takes the wide reading. So does
        # a PARALLEL variable, set in the environment or in front of the command, which adds options of its own.
        # The name anywhere in the text counts (`export PARALLEL=-a f; ... | parallel`, `declare`, `printf -v`): a variable set earlier in the text
        # reaches it. A config file under ~/.parallel is on disk, which a reader of the text cannot see.
        if os.environ.get("PARALLEL") or any("PARALLEL" in w for c in cmds for w, q in c) or any(re.match(r"[A-Za-z_]\w*=", w) for w in xargs_words[:feeder]):
            return False
        after = xargs_words[feeder + 1:]
        if after and after[0].startswith("-"):
            return False
        if any("{" in x or x.startswith(":::") for x in after):
            return False
    else:
        # -a reads a file; -d cuts the input at a character of the caller's choosing (`echo a-r | xargs -d a ...` hands over `-r`); -I and -i put the
        # input into the middle of a word of the command (`echo r | xargs -I@ grep -@ x DIR` builds `-r`)
        if any(x.startswith("-") and not x.startswith("--") and ("a" in x or "d" in x or "i" in x or "I" in x) for x in xargs_words):
            return False
        # GNU xargs takes any unique prefix of a long option (`--a=FILE` is `--arg-file=FILE`, `--repl` is `--replace`), so a long option counts as
        # harmless only when it is spelled out in full and is on the list of ones that do not change what the input means
        if any(x.startswith("--") and x != "--" and x.split("=", 1)[0] not in _XARGS_SAFE_LONG for x in xargs_words):
            return False
    prev = cmds[k - 1]
    if prev[0][1] or prev[0][0] not in ("echo", "printf"):
        return False
    # only plain words: no dash anywhere (a delimiter could expose it), no escape, quote, variable, wildcard or brace
    return all(_XARGS_FLAGFREE_WORD.fullmatch(x.replace("\\n", " ")) for x, q in prev[1:])


_PWD_UNSAFE = re.compile(r"\b(?:" + "|".join(sorted(w for w in ("alias", "unalias", "function", "hash", "enable", "eval", "source", "builtin", "command", "declare", "typeset", "export", "readonly", "local", "unset", "set", "shopt", "trap", "exec", "env", "IFS", "PATH", "command_not_found_handle", "cd", "pushd", "popd", "chdir",
                                                  "read", "printf", "mapfile", "readarray", "getopts", "let", "bash", "sh", "zsh", "dash", "ksh", "fish", "sudo", "nohup", "setsid", "time", "timeout", "nice", "stdbuf"))) + r")\b")
# the startup and environment names that can rebind a builtin, matched anywhere in a word so a prefix or a suffix cannot hide them
_PWD_UNSAFE_NAMES = re.compile(r"BASH_ENV|BASH_FUNC|ENV=|PROMPT_COMMAND|SHELLOPTS|BASHOPTS|POSIXLY_CORRECT|LD_PRELOAD|--wd|--chdir|--working-directory")


def _substitution_spans(cmds, meta, cwd="", nested=False):
    """-> (carried, cut), two lists with one flag per command, from how the reader cut the text at substitutions (issues 160 and 164).

    The reader ends a command at `$(`, a backtick and a parenthesis, so the words of one shell command can land in several of ours. Each command's
    `lead` holds the separator characters just before it; counting the openers and closers in them gives the nesting depth of every command.
    carried[k]: command k stands inside the statement of an earlier xargs or parallel (same pipeline or statement, at its depth or deeper), so it
    may be the program that feeder runs: `xargs $(true) grep x DIR` reads as the commands xargs, true and `grep x DIR`. A `;`, `&`, newline or
    `|` at the feeder's depth ends the statement, and so does leaving the substitution the feeder stood in.
    cut[k]: command k is cut off from the words that follow it by a substitution that has words after it in the same statement, as in
    `grep $(echo -r) x DIR`, where the substitution can hand the search a flag. A substitution that is the last word (`ls $(pwd)`) is not a cut."""
    n = len(cmds)
    carried, depth_after = [False] * n, [0] * n
    depth, in_bt, anchor = 0, False, None
    for k in range(n):
        for ch in meta[k][0]:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if anchor is not None and depth < anchor:
                    anchor = None
            elif ch == "`":
                depth, in_bt = (depth - 1, False) if in_bt else (depth + 1, True)
                if anchor is not None and depth < anchor:
                    anchor = None
            elif ch in ";&\n|" and anchor is not None and depth <= anchor:
                anchor = None
        carried[k] = anchor is not None
        depth_after[k] = depth
        if any(os.path.basename(w) in _FEEDERS for w, q in cmds[k]):
            anchor = depth if anchor is None else min(anchor, depth)
    cut = [False] * n
    for ch in getattr(meta, "tail", ""):  # the closers after the last command
        if ch == ")":
            depth -= 1
        elif ch == "`":
            depth, in_bt = (depth - 1, False) if in_bt else (depth + 1, True)
    if depth != 0 or in_bt or min(depth_after, default=0) < 0:
        # the openers and closers do not balance (a `)` that closes a case pattern, an unclosed backtick): the depths cannot be trusted, so
        # every command after the first feeder is read as one it may run, and a command followed by a substitution is cut (fail closed)
        first = next((k for k in range(n) if any(os.path.basename(w) in _FEEDERS for w, q in cmds[k])), None)
        carried = [first is not None and k > first for k in range(n)]
        return carried, [k + 1 < n and meta[k + 1][0].startswith(("$(", "`")) for k in range(n)]
    # `pwd` prints one folder and never an option, but only while nothing in the text can change what it means or how its output is split. So the
    # exemption holds only for a text with exactly one `pwd` (any word that holds the letters twice, a quoted script's function included, turns it
    # off), none of the words that can rebind a name (the same set the search check uses), no change of IFS or PATH, no change of folder at all
    # (`cd -` and a quoted `cd` too), and a session folder with no space in it.
    all_words = [w for c in cmds for w, q in c]
    # a script run by another command (sh -c, eval, a quoted literal) inherits functions, aliases, a folder and a startup file this text cannot see
    pwd_is_plain = (not nested and all_words.count("pwd") == 1 and sum(w.count("pwd") for w in all_words) == 1 and not re.search(r"\s", cwd)
                    and "." not in all_words and not any(_PWD_UNSAFE.search(w) or _PWD_UNSAFE_NAMES.search(w) for w in all_words)
                    # a variable set by name (`X=1 cmd`, `A=b; ...`) or a working-folder option (`-C d`, `-D d`) can change what pwd prints or where it runs
                    and not any(re.match(r"[A-Za-z_]\w*\+?=|-[CD]", w) for w in all_words))
    for k in range(n - 1):
        if not meta[k + 1][0].startswith(("$(", "`")):
            continue
        end, follows = n, False
        for j in range(k + 2, n):
            if depth_after[j] < depth_after[k]:
                end = j
                break
            if depth_after[j] == depth_after[k]:
                end = j
                lead = meta[j][0]
                follows = bool(lead) and set(lead) <= set(")`")  # words follow the substitution with no separator between
                break
        # A substitution that is the last word of its command can hand over a flag as well (`grep x DIR $(echo -r)`): it is a cut unless all
        # it holds is `pwd`, which prints a folder and never an option (`ls $(pwd)`).
        inside = cmds[k + 1:end]
        cut[k] = follows or not (len(inside) == 1 and [w for w, q in inside[0]] == ["pwd"] and pwd_is_plain)
    return carried, cut


def _search_of(prog, rest, cur, flag_in=False, unknown=False):
    """-> (recursive, walks_working_folder) for one program with its words. flag_in: the program is run by an xargs whose input could carry a
    flag, so a search that has no recursive flag of its own is read as one that may get it (issue 154)."""
    if prog in _ROOTS_ONLY:
        return True, False
    if prog in ("cp", "mv"):
        return flag_in or any(x.startswith("-") and not x.startswith("--") and ("r" in x or "R" in x or "a" in x) for x in rest), False
    if prog == "find":
        roots = []
        for x in rest:
            if x in ("-H", "-L", "-P") or x.startswith(("-O", "-D")):
                continue
            if x.startswith(("-", "(", "!", ",")):
                break
            roots.append(x)
        return True, flag_in or not _names_a_root(roots, cur, unknown)  # fed by xargs, the input can add a root beyond the typed ones (issue 157)
    if prog in ("tree", "du") or (prog == "ls" and (flag_in or any((x.startswith("-") and not x.startswith("--") and "R" in x) or x == "--recursive" for x in rest))):
        return True, flag_in or not _names_a_root(_operands(prog, rest), cur, unknown)
    key = _SEARCH_KEY.get(prog)
    if key == "grep" and not flag_in and not any((x.startswith("-") and not x.startswith("--") and ("r" in x or "R" in x)) or x in ("--recursive", "--dereference-recursive") for x in rest):
        return False, False
    if key is None and not (prog == "git" and _git_runs_grep(rest)):
        return False, False
    if prog == "git":
        rest = rest[_git_subcommand_at(rest) + 1:]
        key = "grep"
    ops = _operands(key, rest)
    if key == "fd" and any(x in ("--search-path", "--base-directory") or x.startswith(("--search-path=", "--base-directory=")) for x in rest):
        return True, False
    if not any(x.startswith(_PATTERN_OPTIONS) for x in rest):
        ops = ops[1:]  # the first operand is the pattern
    # typed, a search that names no root walks its working folder (issue 154); fed by xargs, parallel or a substitution it may also get a root
    # from its input, so it is read as walking the working folder whatever roots are typed (issues 157 and 160)
    return True, flag_in or not _names_a_root(ops, cur, unknown)


_PLAIN_READERS = frozenset("ls cat head tail wc stat file echo printf basename dirname realpath readlink sort uniq cut tr date pwd true false".split())


_PLAIN_TEXT_PROGRAMS = _PLAIN_READERS | {"cd", "grep", "egrep", "fgrep"}


def _is_launcher_words(words):
    i = _skip_wrappers(words, scan=False)
    if i < len(words) and os.path.basename(words[i]) in ("bash", "sh"):
        i += 1
        if i < len(words) and words[i].startswith("-"):
            return False
    return i < len(words) and os.path.basename(words[i]) == "lane.sh"


_RUNS_A_STRING = ("env", "ssh", "su", "watch", "script", "parallel", "flock", "runuser", "sg")
_RUNS_A_PROGRAM = ("docker", "podman", "kubectl", "nsenter", "chroot", "exec", "xargs", "sudo", "nohup", "nice", "timeout", "setsid")  # a program word follows


# programs that only read or move the files they are given: when the text writes a file, any OTHER program in it could be running that file
# (an interpreter, make, busybox, a path no list knows), so the text is read widely unless every program is one of these or a writer
_DATA_TOOLS = {"cat", "head", "tail", "wc", "ls", "stat", "file", "diff", "cmp", "sort", "uniq", "cut", "tr", "rm", "mkdir", "touch", "git", "gh", "echo",
               "printf", "cd", "true", "false", "test", "[", "grep", "egrep", "fgrep", "rg", "date", "sleep", "pwd", "basename", "dirname", "realpath",
               "readlink", "jq", "sha256sum", "md5sum", "du", "df", "which", "tee", "cp", "mv", "install", "ln", "dd", "curl", "wget", "tar", "unzip", "rsync"}
_WRITERS = {"tee", "cp", "mv", "install", "ln", "dd", "curl", "wget", "tar", "unzip", "rsync"}
# what an interpreter runs from its own string, pipe or file: the roots a search inside it names count, as for a heredoc
_INLINE_RUNNERS = {"node", "perl", "ruby", "php", "deno", "bun", "awk", "sed", "gawk", "mawk", "nawk", "lua", "tclsh", "pwsh"}
_STDIN_RUNNERS = {"node", "perl", "ruby", "php", "deno", "bun", "lua", "tclsh", "pwsh"}  # (awk and sed are given their program as an operand)
_INLINE_FLAG = re.compile(r"-[A-Za-z]*[ceErCS]")
_SCRIPT_FILE = re.compile(r"\.(?:py|pyw|js|mjs|cjs|ts|pl|rb|php|lua|tcl|ps1)\Z")
# a data tool is no data tool when an option or an alias hands it a program to run (git -c core.pager=..., tar --to-command, sort --compress-program)
_CAN_RUN = {"git", "gh", "tar", "rsync", "sort", "curl", "wget", "dd", "install", "ln"}
_RUNS_CODE_ARG = re.compile(r"^-e|^-[A-Za-z]*I$|^--(?:config|exec|extcmd|ext-diff|textconv|upload-pack|receive-pack|to-command|use-compress-program|"
                            r"compress-program|checkpoint-action|info-script|new-volume-script|rsh|rsync-path|proxy-command|ssh-command|pager|editor)|^!|=!|"
                            r"^(?:alias|extension|exec|foreach|run|config)$")  # config: git config core.pager/sshCommand/editor name a program to run later
_GIT_CONFIG_ARG = re.compile(r"^-c$|^-c\S*=")  # git -c name=value sets a config value that can name a program (core.pager, alias.x=!...); tar -c is just create


def _can_run_code(p, rest, env=False):
    """True for a data tool that is handed a program to run: an option, subcommand or alias (see _RUNS_CODE_ARG), or a variable set just for it
    (GIT_PAGER=..., GIT_SSH_COMMAND=..., PAGER=...)."""
    return p in _CAN_RUN and (env or any(_RUNS_CODE_ARG.search(a) for a in rest) or (p == "git" and any(_GIT_CONFIG_ARG.search(a) for a in rest)))


def _sets_a_variable_for(cmd):
    """True when a command's words before its program include a NAME=value (`GIT_PAGER=less git log`, `env PAGER=x gh pr view`)."""
    ws = [w for w, q in cmd]
    return any(re.match(r"[A-Za-z_]\w*=", w) for w in ws[:_skip_wrappers(ws, scan=False)])


def _has_own_program(prog, rest):
    """True only when an interpreter's words plainly hold its own program: an inline flag (-c, -e, -E, -m for python) or an operand that is a script
    file by its name. An option's value, an unknown option or a bare word is none of these (fail closed: no table of every interpreter's options)."""
    return any(_INLINE_FLAG.fullmatch(x) or (x == "-m" and prog.startswith("python")) or (not x.startswith("-") and _SCRIPT_FILE.search(x)) for x in rest)


_INFO_FLAGS = {"--version", "-V", "-VV", "-h", "--help"}


def _only_prints_info(prog, rest):
    """True for python (only python: its version and help flags are known to exit without reading the program from stdin) asked for its version
    or help. Another runner's flag handling is not checked here, so it gets no exemption."""
    return re.fullmatch(r"python[\d.]*", prog or "") is not None and bool(rest) and all(x in _INFO_FLAGS for x in rest)


def _runs_no_written_file(p, rest):
    """True when an interpreter or shell plainly runs a script of its own (issue 203: a ticket written with a heredoc followed by
    `python3 check.py FILE` was refused as a search of the working folder). The caller applies this only when every write in the text is
    document text (see docs_only in _searches), so the written file cannot be the program. Two shapes only: python asked for its version or
    help, or the first operand (after options that are not an inline flag) is a script file by its name. An inline flag (-c, -e, -m), a bare
    word, a pipe-fed or redirect-fed program, `bash notes.md` and `python3 notes.md` keep the wide reading. A shell given a script file still
    takes the wide reading later in _searches (its file is out of sight); this only keeps the ticket's prose from being read as that file's
    commands."""
    if p is None:
        return False
    if _only_prints_info(p, rest):
        return True
    for x in rest:
        if not x.startswith("-"):
            return _SCRIPT_FILE.search(x) is not None or (p in _SHELLS and x.endswith(".sh"))
        if _INLINE_FLAG.fullmatch(x) or (x == "-m" and p.startswith("python")):
            return False
    return False


def _program_of(cmd):
    """-> (the program's base name or None, the words after it) of a command, wrappers skipped."""
    ws = [w for w, q in cmd]
    i = _skip_wrappers(ws, scan=False)
    return (os.path.basename(ws[i]), ws[i + 1:]) if i < len(ws) else (None, [])


_LIST_CHECKERS = {"sha1sum", "sha224sum", "sha256sum", "sha384sum", "sha512sum", "b2sum", "md5sum", "cksum", "wc", "ls", "du", "file", "stat"}  # programs that only measure or describe a file: none runs its input
_LIST_FILTERS = {"head", "tail", "wc", "sort", "uniq", "cut", "tr", "cat", "grep"}  # what such a program's output may be piped into: none runs its input either
_INPUT_REDIRECT = re.compile(r"(?<!<)<(?![<(&])[ \t]*([^\s;&|<>()]+)")


def _written_file_reachable(cmds, meta, text, named):
    """True when a file this text writes (`named`: base names that end in _LIST_FILE_NAMES) could be handed to a program that runs its input (the security review of PR
    417: a glob, an input redirect or here-string, a pipe from a command that reads the file, xargs or a stdin runner such as `python3 < a.sums`). The exemption of
    _searches (a checksum or download list is not a script) holds only when no word of the text names the file, spells it as a glob or as a variable, except as an operand
    of a program that only measures or describes a file (sha256sum, wc, ls, du, file, stat) whose output goes nowhere or into a plain filter; no input redirect names it
    or any variable; and the text has no here-string, process substitution or backtick."""
    if "<<<" in text or "<(" in text or ">(" in text or "`" in text:
        return True

    def hits(word):
        for c in {word, word.split("=", 1)[-1]}:
            pat = re.sub(r"\$\{[^}]*\}|\$\w+", "*", c).rsplit("/", 1)[-1]
            if any(n in c or fnmatch.fnmatchcase(n, pat) for n in named):
                return True
        return False
    if any(hits(m.group(1).strip("'\"")) for m in _INPUT_REDIRECT.finditer(text)):
        return True
    for k, c in enumerate(cmds):
        ws = [w for w, q in c]
        if not any(hits(w) for w in ws):
            continue
        prog = _program_of(c)[0]
        lead = meta[k][0] if k < len(meta) else "?"
        if prog not in _LIST_CHECKERS or any(ch not in ";&|\n \t" for ch in lead):
            return True
        j = k + 1
        while j < len(cmds) and j < len(meta) and "|" in meta[j][0]:
            if _program_of(cmds[j])[0] not in _LIST_CHECKERS | _LIST_FILTERS:
                return True
            j += 1
    return False


def _searches(text, cwd, depth=0, bodies=None, heredocs=None, nested=False):
    """-> (recursive, folders, words) for a shell text, or None when it cannot be read with certainty. recursive: some command in it searches
    or copies a folder tree. folders: the working folders of the searches that name no root, which therefore walk their working folder.
    words: every word of the commands (a lane launcher's own words left out) for the checks that read operands."""
    written = []
    meta = _Meta()
    cmds = _shell_commands(text, written, meta)
    if cmds is None or depth > 4:
        return None
    if any(not (t.endswith(_DOC_EXTENSIONS) or t == "/dev/null" or t.isdigit() or t == "-") for t in written):
        return None  # text written to a file that could be a script may be run later in the text: the wide reading
    live = [c for c in cmds if not _is_launcher_words([w for w, q in c])]
    progs = [_program_of(c) + (_sets_a_variable_for(c),) for c in live]
    # The give-up is lifted for an interpreter with its own script only when every write in the text is plain document text: a redirect to a
    # document file (checked above) or tee to document files, with no other writer (tar, cp, dd, curl...) and no variable set for any command.
    # Anything else may put a script where the interpreter will find it, so the text keeps the wide reading.
    docs_only = not any(env for p, rest, env in progs) and all(
        p not in _WRITERS or (p == "tee" and all(a.startswith("-") or a.endswith(_DOC_EXTENSIONS) or a == "/dev/null" for a in rest)) for p, rest, env in progs)
    # A write that only fills document-named files (a redirect to SHA256SUMS or out.txt) can be run only by a program that is handed the file's name: a
    # program whose own words never name a written file, and is no shell, eval or source, is not a way to run it (the brass-sound download of 1 Dec: a
    # `sha256sum * > SHA256SUMS` after an xargs curl loop took the wide reading). Any env prefix, tee or other writer keeps the reading as it was.
    named = [os.path.basename(t) for t in written if t not in ("/dev/null", "-") and not t.isdigit()]
    only_docs = bool(named) and docs_only and all(t.endswith(_LIST_FILE_NAMES) for t in named) and not _written_file_reachable(cmds, meta, text, named)
    if (any(t not in ("/dev/null", "-") and not t.isdigit() for t in written) or any(p in _WRITERS for p, rest, env in progs)) and any(
            p is not None and (p not in _DATA_TOOLS or _can_run_code(p, rest, env)) and not (docs_only and _runs_no_written_file(p, rest))
            and not (only_docs and p not in _SHELLS and p not in ("eval", "source", ".", "exec") and not any(t in x for t in named for x in [p] + rest))
            for p, rest, env in progs):
        return None  # something is written (a redirect, tee, cp...) and some other program is in the text: it may be running that file, whatever its name ends in
    recursive, folders, words, cur = False, [], [], cwd
    carried, cut = _substitution_spans(cmds, meta, cwd, nested)
    cdpath = _cdpath(text)
    if heredocs is None:
        heredocs = {}  # {program: heredocs _strip_heredocs dropped for it}; none given means none were recognised
    # case 17: with no substitution, process substitution, backtick or feeder (xargs, parallel) in the text, a plain listing or print cannot hand its
    # words to a search; its operands are then only read, never walked, so they are left out of the roots a recursive search is judged on
    # Also off when anything could read its roots from stdin or a file or a variable: a `$` anywhere, a loop or `read`/`mapfile`, or an option that
    # takes a list of roots (-T, --files-from, --files0-from, -files0-from, --from-file, -I).
    # Fail closed (security review): no list of option spellings. Words are dropped only when EVERY command of the text is a plain reader, `cd`, or grep (grep names
    # roots only as operands: no option reads a root list from stdin or a file), so no tar, zip, du, find, rg, git or interpreter can take a listing's output as roots.
    # A script read inside another (nested) never drops words: the text that holds it may pipe a listing into it.
    plain_text = (not nested and not re.search(r"\$|`|<\(|>\(|<<|<[ \t]*[^ \t&]|\b(?:read|mapfile|readarray|while|for|until)\b", text)
                  and all(c and not c[0][1] and os.path.basename(c[0][0]) in _PLAIN_TEXT_PROGRAMS and not any(os.path.basename(w) in _FEEDERS for w, q in c)
                          for c in cmds))
    for k, cmd in enumerate(cmds):
        ws = [w for w, q in cmd]
        if _is_launcher_words(ws):
            continue
        words_from = len(words)
        words.extend(ws)
        if ws[0] == "cd" and not cmd[0][1]:
            arg = next((a for a in ws[1:] if a == "-" or not a.startswith("-")), None)
            if arg is None:
                cur = home()  # a bare cd goes home
            elif _cd_lands_unknown(arg, cdpath) or (cur is None and not os.path.isabs(arg) and not arg.startswith("~")):
                cur = None  # a folder the text cannot name (issue 139): never guessed at, and a relative cd after it stays unknown
            else:
                new = expand(arg, cur)
                cur = None if "$" in new else new  # a variable the wall cannot read lands in a folder it cannot name, as in bash_writes_guarded
            continue
        if os.path.basename(ws[0]) in ("echo", "printf") and not cmd[0][1]:
            if plain_text:
                del words[words_from:]  # case 17: what a print shows is text, not a root
            continue
        # a quoted or escaped xargs is still xargs (`\xargs`, `x'a'rgs`): the shell runs the program the words spell
        xargs = any(os.path.basename(w) in _FEEDERS for w, q in cmd)
        # the reader ends a command at `$(`, a backtick and a plain parenthesis (so a process substitution `<(..)` too), so in
        # `xargs $(true) grep x DIR` the grep stands in a command of its own with no xargs word. Every command in the same pipeline or statement
        # after an xargs or parallel is read as one the feeder may run (the wide reading, issue 164); a later statement is read on its own.
        if carried[k]:
            xargs = True
        # a search cut off from its words by a substitution can be handed a flag by it: `grep $(echo -r) x DIR` (issue 160)
        flag_in = (xargs and not _xargs_input_is_flagfree(cmds, meta, k)) or cut[k]
        prog_at = _skip_wrappers(ws, scan=False)
        cmd_rec = False
        for i, (w, q) in enumerate(cmd):
            behind_wrapper = not re.search(r"\s", w) and _known_program(w) and any(os.path.basename(p) in _WRAPPERS for p, pq in cmd[:i] if not pq)
            if q and i != prog_at and i != 0 and not behind_wrapper:
                # a quoted word is data, except the one a command that runs a string (env -S, ssh, watch...) hands on to a shell. The word the
                # command runs is never data, however it is quoted or escaped: 'find' and \find are find.
                if re.search(r"\s", w) and any(os.path.basename(p) in _RUNS_A_STRING for p, pq in cmd[:i] if not pq):
                    sub = _searches(w, cur or cwd, depth + 1, bodies, nested=True)
                    if sub is None or (cur is None and sub[0]):
                        return None
                    recursive, folders, words = recursive or sub[0], folders + sub[1], words + sub[2]
                continue
            prog = os.path.basename(w)
            rest = ws[i + 1:]
            script = None
            if prog in _SHELLS:
                for k, x in enumerate(rest):
                    if x.startswith("-") and not x.startswith("--") and "c" in x:
                        script = rest[k + 1] if k + 1 < len(rest) else None
                        break
            elif prog == "eval":
                script = " ".join(rest)
            runs_here = i == prog_at or any(os.path.basename(p) in _RUNS_A_STRING + _RUNS_A_PROGRAM + _WRAPPERS for p, pq in cmd[:i] if not pq)
            if runs_here and (prog in _SHELLS and (script is None or xargs) or prog in ("source", ".") or (prog == "tee" and any(
                    not (a.startswith("-") or a.endswith(_DOC_EXTENSIONS) or a == "/dev/null") for a in rest))):
                return None  # a shell fed a file or a pipe, or a file a later command could run: what it reads is out of sight, so the wide reading
            if runs_here and (prog in _INLINE_RUNNERS or re.fullmatch(r"python[\d.]*", prog)):
                # an interpreter runs its string, pipe or file, and that code can start a search: every quoted word it was given is read for the roots
                # it names; one with no program of its own (fed by a pipe or a redirect, which is out of sight) takes the wide reading
                if bodies is not None:
                    bodies.extend(x for x, xq in cmd[i + 1:] if xq)
                if (prog in _STDIN_RUNNERS or prog.startswith("python")) and not _has_own_program(prog, rest) and not _only_prints_info(prog, rest):
                    if heredocs.get(prog, 0) > 0:
                        heredocs[prog] -= 1  # this one reads its own heredoc, whose body is read through runner_bodies
                    else:
                        return None
            if script is not None:
                sub = _searches(script, cur or cwd, depth + 1, bodies, nested=True)
                if sub is None or (cur is None and sub[0]):
                    return None  # a search run from a folder the text cannot name: the wide reading
                recursive, folders, words = recursive or sub[0], folders + sub[1], words + sub[2]
                continue
            rec, walks = _search_of(prog, rest, cur or cwd, flag_in, cur is None)
            if cur is None and rec and (xargs or _search_of(prog, rest, cur or cwd, False, True)[1] or (prog in tuple(_ROOTS_ONLY) + ("cp", "mv") and any(
                    not (x.startswith("-") or _fixed_place(x)) for x in rest))):
                return None  # a recursive search that names no root walks the folder the text cannot name: the wide reading. One that names its own roots (even if a substitution may add a flag) is judged on them below, as before issue 139
            recursive = recursive or rec
            cmd_rec = cmd_rec or rec
            if walks:
                folders.append(cur or cwd)  # the unknown folder is guessed as the starting one only here, where the search also names roots
        if plain_text and not cmd_rec and not cmd[0][1] and _program_of(cmd)[0] in _PLAIN_READERS and not _sets_a_variable_for(cmd):
            del words[words_from:]  # case 17: a listing or a print names a folder it only reads, never one a recursive search walks
    return recursive, folders, words


def _expand_globs(path, limit=20000):
    """What a wildcard path matches on disk. The cap is far above any real folder: a short cap could cut a guarded file off the list."""
    if not any(ch in GLOB_CHARS for ch in path):
        return []
    out = []
    try:
        for hit in _glob.iglob(path):
            out.append(hit)
            if len(out) >= limit:
                break
    except OSError:
        pass
    return out


# programs that run as a child of the shell, so none can move the shell's own folder (`time`, `command`, `builtin`, `exec`, `eval`, `source`,
# `.`, `cd`, `pushd`, `popd` are not here: they run in the shell itself); `echo`, `printf`, `pwd`, `test`, `true` and `false` are builtins that never move it
_CHILD_PROGRAMS = frozenset(
    "find ls cat head tail wc grep egrep fgrep rg sort uniq cut tr stat du df diff cmp file basename dirname realpath readlink date echo printf "
    "pwd test true false git gh python3 python node jq tee sed awk tree md5sum sha256sum sha1sum sleep which mkdir touch cp mv rm ln chmod "
    "docker curl env timeout xargs".split())
_LEADING_CD = re.compile(r"[ \t]*cd[ \t]+([A-Za-z0-9_./][A-Za-z0-9_./-]*)[ \t]*(?:&&|;|\n)")
_MOVES_FOLDER = re.compile(r"\b(?:cd|pushd|popd)\b|OLDPWD|\bPWD\b|\bexec\b|\bchroot\b")


def _cwd_after_leading_cd(command, cwd):
    """The folder every later command of the text runs in when the text starts with a plain `cd FOLDER` (a plain word, no variable, no `~`,
    no `-`) to a folder that exists, nothing later moves the shell again (a second cd, pushd, popd, OLDPWD), and no CDPATH could send the cd
    elsewhere; otherwise the start folder. After such a cd a search with no root, a `.`, or a relative word starts in FOLDER, not in the
    folder the session began in: `cd /x/lane && ls; find . -maxdepth 3 -name y` was refused as a walk of the start folder. A cd to a missing
    folder, to a variable, or one followed by another folder change keeps the old reading, where the start folder is walked too."""
    m = _LEADING_CD.match(command)
    if not m:
        return cwd
    target = m.group(1)
    if os.environ.get("CDPATH") and not target.startswith(("/", "./", "../")):
        return cwd
    new = os.path.normpath(target if os.path.isabs(target) else os.path.join(cwd, target))
    rest = command[m.end():]
    # a cd that bash refuses at run time (no permission to enter, or to pass a parent) leaves the next command in the start folder
    if not os.path.isdir(new) or not os.access(new, os.X_OK):
        return cwd
    # `c''d -`, `c\d -`, `c${x}d`, `c$'d'` are all `cd` to bash: read the rest as bash would spell it, and give up on a spelling it cannot see
    if _MOVES_FOLDER.search(rest) or _MOVES_FOLDER.search(re.sub(r"[\\'\"]", "", rest)) or re.search(r"\$['\"{(]|`", rest):
        return cwd
    # the allowlist, the real gate: only a shell builtin, keyword, function or alias can move the shell's own folder, and a program that runs
    # as a child cannot. Every command that follows must start with a plain unquoted word naming one such program; anything else (a quoted
    # or built word, a variable, a keyword, `.`, `source`, a function) keeps the start folder. The checks below stay as a second layer.
    parsed = _shell_commands(rest)
    if parsed is None:
        return cwd
    for words in parsed:
        if words and not (not words[0][1] and words[0][0] in _CHILD_PROGRAMS):
            return cwd
    # text that runs text (a substitution can print `cd`, `$(printf '\143d')`; eval, source and a function can hold one) keeps the old reading
    if "\\\n" in rest:  # bash deletes a backslash-newline before it reads words: `c\<NL>d -` is `cd -`
        return cwd
    # where a command name can stand: after a keyword and its options, then any assignments and redirections before the name
    where = (r"(?:^|[;&|\n(){!]|\b(?:if|while|until|then|do|else|elif|time|command|builtin|exec)\b)[ \t]*(?:-\S*[ \t]+)*"
             r"(?:(?:[A-Za-z_]\w*=\S*|[0-9]*[<>]&?\S*)[ \t]+)*")
    runs_text = re.compile(r"\beval\b|\bsource\b|\bfunction\b|\balias\b|\btrap\b|\benable\b|\(\)|[<>]\(|\$[A-Za-z_@*#?$!0-9-]|\{[^{}]*(?:,|\.\.)[^{}]*\}|" + where + r"(?:\.[ \t]|\S*[*?\[])")
    if runs_text.search(rest) or runs_text.search(re.sub(r"[\\'\"]", "", rest)):  # also with the quotes taken out: `'.'`, `sou''rce`
        return cwd  # a `.` or a glob in command position, a brace list anywhere, or any variable (one can hold `cd`, also behind an assignment prefix), keeps the old reading
    return new


def bash_hits(command, cwd, paths):
    """-> (entry, kind) for the first listed path a shell command touches or the first listed folder its recursive search would
    walk into; kind is "path" or "root". None when clean. Best effort on text: a path built at run time is out of reach, which is why
    the folder the session starts in is checked too.

    Every listed path the full text names is refused, prose and heredoc bodies included. Whether the command SEARCHES is read from its
    commands (issue 130): heredoc text no shell reads and quoted words are data, each command is judged by itself, and a search that names a
    root walks only that root; the working folder is walked only by a search that names none. A segment that only starts a lane (lane.sh) is
    not a search (issue 233): its folder argument is a working folder, which the launcher itself refuses when it is listed and whose tool
    calls the lane's own hook guards. When the text cannot be read with certainty the old, wider reading is used (_bash_hits_wide)."""
    cwd = _cwd_after_leading_cd(command, cwd or os.getcwd())
    runner_bodies = []
    receivers = {}
    stripped = _drop_python_file_bodies(_strip_heredocs(command, runner_bodies, receivers))
    info = _searches(stripped, cwd, bodies=runner_bodies, heredocs=receivers)
    if info is None:
        segs = _segments(command)
        if any(_is_launcher(seg) for seg in segs):
            r = _bash_hits_wide(command, cwd, paths, searching=False)
            if r:
                return r
            command = " ; ".join(seg for seg in segs if not _is_launcher(seg))
        return _bash_hits_wide(command, cwd, paths)
    r = _bash_hits_wide(command, cwd, paths, searching=False)
    if r:
        return r
    for body in runner_bodies:  # what an interpreter runs from its heredoc can search: the roots it names count (not the working-folder guess)
        r = _bash_hits_wide(body, cwd, paths, walk_cwd=False)
        if r:
            return r
        # ... and a string of its code that runs a recursive search with no root walks the working folder, as the shell's own command would
        for lit in _code_commands(body):
            if not _SEARCH_WORD.search(lit):
                continue
            sub = _searches(lit, cwd, nested=True)
            r = _info_hit(sub, cwd, paths, lit) if sub is not None else _bash_hits_wide(lit, cwd, paths)
            if r:
                return r
    return _info_hit(info, cwd, paths, stripped)


_SEARCH_WORD = re.compile(r"\b(?:grep|egrep|fgrep|zgrep|rg|ag|ack|fd|fdfind|find|tree|du|ls|locate|plocate|mlocate)\b")


_LIT = r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\""""
_RUNS_A_SHELL = re.compile(r"\b(?:system|popen|exec\w*|spawn\w*|run|call|check_output|check_call|Popen|shell_exec|passthru|proc_open|qx)\s*\(\s*"
                           r"(?:\[((?:\s*(?:%s)\s*,?)*)\]|(%s))|`([^`]*)`" % (_LIT, _LIT))


def _code_commands(code):
    """The command lines a piece of interpreter code hands to a call that runs a shell or a program (system("..."), os.system('...'),
    subprocess.run(['grep', ...]), execSync('...'), `...`), each as one string. A quoted word that goes anywhere else is prose or data: it is not read as
    a search, which is what keeps `print('find it')` an ordinary line of code."""
    out = []
    for m in _RUNS_A_SHELL.finditer(code):
        if m.group(1) is not None:
            out.append(" ".join(x[1:-1] for x in re.findall(_LIT, m.group(1))))
        elif m.group(2) is not None:
            out.append(m.group(2)[1:-1])
        else:
            out.append(m.group(3))
    return out


def _info_hit(info, cwd, paths, text=None):
    """The listed path or folder a parsed search (_searches' answer) walks into, as (entry, "root"), or None. text: the shell text the answer was read from,
    which says which `cd` names its folder (case 4); without it every cd may go home."""
    recursive, folders, words = info
    if not recursive:
        return None
    curs = [cwd]  # every folder the text may have changed into (issue 139: CDPATH, and the home folder after a bare cd)
    entries = _cdpath(" ".join(words))[0]
    ops = _trusted_cd_operands(text, words)  # None: the reader and the words do not agree on which words are a cd, so every cd may go home, as before
    seen = 0
    for i, w in enumerate(words):
        for base in dict.fromkeys(curs + [cwd]):
            for piece in [w] + [p for p in re.split(r"[=:,]", w) if p and p != w]:
                if not piece.strip() or (piece.startswith("-") and "/" not in piece and "~" not in piece):  # a piece with only white space in it (a quoted text cut on its last colon) is no path
                    continue
                full = expand(piece, base)
                for cand in [full] + _expand_globs(full):
                    hit = paths.contains(cand, base)
                    if hit:
                        return hit, "root"
        if w == "cd":
            seen += 1
        if w == "cd" and i + 1 < len(words):
            curs = _cd_bases(words[i + 1], curs, entries, not _cd_operand_known(ops, words, i, seen - 1))
            if curs is None:  # too many folders to follow: refuse
                return (paths.entries[0].raw, "root") if paths.entries else None
    for folder in folders:  # a search with no folder named walks the working folder
        hit = paths.contains(folder, folder)
        if hit:
            return hit, "root"
    for tok in text_paths(" ".join(words)):
        hit = paths.contains(expand(tok, cwd), cwd)
        if hit:
            return hit, "root"
    return None


def _bash_hits_wide(command, cwd, paths, searching=True, walk_cwd=True):
    """walk_cwd=False leaves out the guess that a search naming no root walks the working folder (used for the body of an interpreter's
    heredoc, where a word like `find` is as likely prose or code as a search); the roots a body names are checked either way."""
    words = _words(command)
    # Each command is judged on its own words (issue 146's reading): over the whole text, `grep -c x f; gh pr view -R owner/name` read gh's -R
    # (its --repo) as grep's -R. A text that cannot be read with certainty is still one group of all its words, as before.
    recursive = searching and any(_is_recursive(g) for g in _command_word_groups(command))
    seen = []

    def check(tok, base):
        t = tok
        if not t or t.startswith("-") and "=" not in t and "/" not in t:
            return None
        for piece in [t] + [p for p in re.split(r"[=:,]", t) if p and p != t]:
            if not piece.strip() or (piece.startswith("-") and "/" not in piece and "~" not in piece):  # a piece with only white space in it (a quoted text cut on its last colon) is no path
                continue
            full = expand(piece, base)
            for cand in [full] + _expand_globs(full):
                hit = paths.match(cand, base)
                if hit:
                    return hit, "path"
                if recursive:
                    hit = paths.contains(cand, base)
                    if hit:
                        return hit, "root"
        return None

    curs = [cwd]  # every folder the text may have changed into (issue 139: CDPATH, and the home folder after a bare cd)
    entries = _cdpath(command)[0]
    ops = _trusted_cd_operands(command, words)  # None: the reader and the words do not agree on which words are a cd, so every cd may go home, as before
    seen = 0
    i = 0
    while i < len(words):
        w = words[i]
        for base in dict.fromkeys(curs + [cwd]):
            r = check(w, base)
            if r:
                return r
        if w == "cd":
            seen += 1
        if w == "cd" and i + 1 < len(words):
            curs = _cd_bases(words[i + 1], curs, entries, not _cd_operand_known(ops, words, i, seen - 1))
            if curs is None:  # too many folders to follow: refuse
                return (paths.entries[0].raw, "path") if paths.entries else None
        i += 1
    if recursive and walk_cwd:  # a search with no folder named walks the working folder
        hit = paths.contains(cwd, cwd)
        if hit:
            return hit, "root"
    for tok in text_paths(command):
        hit = paths.match(tok.rstrip(".:"), cwd)
        if hit:
            return hit, "path"
        if recursive:
            hit = paths.contains(expand(tok, cwd), cwd)
            if hit:
                return hit, "root"
    return None


_PATTERN_CHARS = GLOB_CHARS | {"{"}
_WRITE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_READ_ONLY_PROGRAMS = {"ls", "stat", "wc", "file", "sha256sum", "md5sum", "test", "["}


def pattern_start(pattern, root, cwd):
    """The folder a Glob pattern starts from, or None when it cannot be worked out. A relative pattern is joined with the search
    root (not the session folder), `~` and `$HOME` are expanded, and `..` is collapsed before the first wildcard. A `..` AFTER a
    wildcard could climb anywhere (`*/../..`), so it returns None and the caller refuses."""
    p = (pattern or "").strip()
    if p == "~" or p.startswith(("~/", "$HOME", "${HOME}")):
        p = expand(p, cwd)
    elif not os.path.isabs(p):
        p = os.path.join(root, p)
    lit, wild = [], False
    for seg in p.split("/"):
        if any(ch in _PATTERN_CHARS for ch in seg):
            wild = True
        elif wild and seg == "..":
            return None
        if not wild:
            lit.append(seg)
    return os.path.normpath("/".join(lit) or "/")


def protected_files():
    """Files no session may change: the list itself, and the hook, the module, its bash helper and the cleanup command in the wall's own folder. The three places
    the wall lived before that folder existed count too, while a file is still there (a machine not yet moved runs from them); once the
    install has moved them away, ~/.claude/scripts and ~/.claude/hooks hold no wall file and are ordinary folders. A session that could edit
    a protected file could turn the wall off. They are checked by realpath, so a symlink to one counts too."""
    base = os.path.join(home(), ".claude")
    legacy = [os.path.join(base, "hooks", "no-ai-wall-guard.py"), os.path.join(base, "scripts", "no_ai_wall.py"), os.path.join(base, "scripts", "no_ai_wall.sh")]
    return [paths_file()] + [os.path.join(wall_dir(), n) for n in _WALL_FILES] + [f for f in legacy if os.path.lexists(f)]


def _is_protected(path, cwd, which):
    cand = [_fold(c) for c in PathList()._candidates(path, cwd)]
    for f in which:
        forms = {_fold(os.path.normpath(f)), _fold(os.path.realpath(f))}
        if any(c in forms for c in cand):
            return True
    return False


def _reaches(path, cwd, files):
    """True when path is one of files or a folder above one (a search rooted there would read the file). Symlinks count."""
    cand = [_fold(c) for c in PathList()._candidates(path, cwd)]
    for f in files:
        for form in {_fold(os.path.normpath(f)), _fold(os.path.realpath(f))}:
            for c in cand:
                if form == c or form.startswith(c.rstrip("/") + "/"):
                    return True
    return False


def _is_guarded_config(path, cwd):
    """True for a file a session could use to switch the wall off: anything inside the wall's own folder (~/.claude/no-ai-wall, any name, new
    files too) and the settings*.json files that register the hook, in ~/.claude and in any project's .claude folder. Other files under
    ~/.claude/scripts and ~/.claude/hooks are ordinary tooling and are not guarded: the hook compiles the module from the wall's folder by
    absolute path, so nothing beside it can stand in for it. Writes only; reading and running them stays open."""
    folders = {os.path.normpath(wall_dir()), os.path.realpath(wall_dir())}
    folders_c = {_fold(d) for d in folders}
    for c in PathList()._candidates(path, cwd):
        c = _fold(c)  # a Windows drive: /mnt/c/Users/X/.CLAUDE/Settings.JSON is the same file
        name = os.path.basename(c)
        if any(c.startswith(d.rstrip("/") + "/") for d in folders_c):
            return True
        if fnmatch.fnmatchcase(name, "settings*.json") and os.path.basename(os.path.dirname(c)) == ".claude":
            return True
    return False


def guarded_places():
    """The files and folders whose loss would unguard the wall: the protected files, the wall's own folder, and the home settings files.
    An operand of rm, mv or chmod that IS one of them or lies above one (renaming ~/.claude away) is a write."""
    base = os.path.join(home(), ".claude")
    return protected_files() + [wall_dir(), os.path.join(base, "settings.json"), os.path.join(base, "settings.local.json")]


_WRITE_PROGRAMS = {"rm", "unlink", "shred", "truncate", "tee", "touch", "chmod", "chown", "chgrp", "mv", "dd", "patch", "sponge"}
_DEST_LAST_PROGRAMS = {"cp", "install", "rsync", "ln"}
_FIND_PROGRAMS = {"find", "fd", "fdfind"}
_FIND_WRITE_ACTIONS = ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls", "-x", "-X", "--exec", "--exec-batch")
_INLINE_PROGRAM = re.compile(r"(?:python[\d.]*|node|perl|ruby|bash|sh|zsh|php|deno|bun)\Z")
_REDIRECT = re.compile(r"(?:\d*|&)>>?\|?\s*([^\s;|&<>()`]+)")
_BRACES = re.compile(r"\{([^{}]*,[^{}]*)\}")
_WRAPPERS = ("sudo", "doas", "env", "command", "nohup", "time", "exec", "timeout", "nice", "ionice", "setsid", "stdbuf", "xargs", "flock")


_SEQUENCE = re.compile(r"\{(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?\}")


def _sequence(m):
    """The words of one `{1..3}` or `{a..e}` brace sequence, or None when it is too long to list."""
    a, b, step = m.group(1), m.group(2), abs(int(m.group(3) or 1)) or 1
    if a.lstrip("-").isdigit() != b.lstrip("-").isdigit():
        return None  # the shell leaves a mixed sequence as it is
    if a.lstrip("-").isdigit():
        lo, hi = int(a), int(b)
        if abs(hi - lo) // step > 256:
            return None
        return [str(n) for n in (range(lo, hi + 1, step) if hi >= lo else range(lo, hi - 1, -step))]
    lo, hi = ord(a), ord(b)
    return [chr(n) for n in (range(lo, hi + 1, step) if hi >= lo else range(lo, hi - 1, -step))]


def _brace_expand(word, limit=256):
    """-> (words, complete): the words the shell makes of `a{b,c}d` and `a{1..3}`. `complete` is False when the cap cut the list short or a
    brace form was left unexpanded; the caller then fails closed, because a guarded name could hide in what was not listed."""
    out, complete = [word], True
    for _ in range(12):
        nxt, changed = [], False
        for x in out:
            m = _BRACES.search(x)
            if m:
                changed = True
                nxt.extend(x[:m.start()] + alt + x[m.end():] for alt in m.group(1).split(","))
                continue
            m = _SEQUENCE.search(x)
            seq = _sequence(m) if m else None
            if m and seq is not None:
                changed = True
                nxt.extend(x[:m.start()] + s + x[m.end():] for s in seq)
                continue
            if m:
                complete = False
            nxt.append(x)
        if len(nxt) > limit:
            complete = False
        out = nxt[:limit]
        if not changed:
            break
    else:
        complete = False
    if any(_BRACES.search(x) or _SEQUENCE.search(x) for x in out):
        complete = False
    return out, complete


def _glob_matches(pattern, path):
    """Whole-path match of a wildcard pattern: `*`, `?` and `[..]` stay inside one segment, a segment that is `**` crosses segments."""
    ps = [x for x in _fold(pattern).split("/") if x]
    xs = [x for x in _fold(path).split("/") if x]

    def go(i, j):
        if i == len(ps):
            return j == len(xs)
        if ps[i] == "**":
            return any(go(i + 1, k) for k in range(j, len(xs) + 1))
        return j < len(xs) and fnmatch.fnmatchcase(xs[j], ps[i]) and go(i + 1, j + 1)
    return go(0, 0)


def _glob_reaches(pattern, files):
    """True when a wildcard pattern could name one of files or a folder above one, whether or not anything matches on disk now: the
    pattern is checked against every ancestor of every file, so a wildcard that is only a prefix of a guarded name still counts."""
    for f in files:
        for form in {os.path.normpath(f), os.path.realpath(f)}:
            segs = [x for x in form.split("/") if x]
            for k in range(1, len(segs) + 1):
                if _glob_matches(pattern, "/" + "/".join(segs[:k])):
                    return True
    return False


def _guarded_folders():
    return [wall_dir()]


def _operand_forms(arg, cur):
    """-> [(path, pattern)]: every absolute path an operand could mean. Brace alternatives and the part after `=` (--opt=PATH) are tried,
    and a wildcard gives its pattern plus what it matches on disk (pattern is the wildcard form the hit came from)."""
    out = []
    words, complete = _brace_expand(arg)
    for b in words:
        for piece in ([b, b.split("=")[-1]] if "=" in b else [b]):
            full = expand(piece, cur)
            out.append((full, full))
            out.extend((hit, full) for hit in _expand_globs(full))
    return out, complete


_BINDER = re.compile(r"(?<![\w.-])(?:printf|read|mapfile|readarray|getopts|declare|typeset|local|export|let|unset|eval)\b([^;&|\n]*)|\(\(([^)]*)\)\)")


def _rebound_names(command):
    """Every word that follows printf, read, mapfile, readarray, getopts, declare, typeset, local, export, let, unset or eval in the text, or sits inside (( )), plus every
    NAME+= and NAME[..]=: the names that text may bind other than by a plain NAME=value (PR 417 review). Over-reading is safe: a name is used only where the text also writes
    into a folder that holds a guarded file."""
    names = set()
    for m in _BINDER.finditer(command):
        names.update(re.findall(r"[A-Za-z_]\w*", m.group(1) or m.group(2) or ""))
    names.update(re.findall(r"(?<![\w.$-])([A-Za-z_]\w*)(?:\[[^\]]*\]\+?=|\+=)", command))
    return names


def _touches(arg, cur, places, folders=False, is_dir=False):
    """True when an operand is, lies above, or (a wildcard) could be a guarded file or one of `places`. `folders` also asks whether it is
    a folder that holds guarded files (a copy lands inside it); `is_dir` says the operand is known to be a folder (a -t target). An
    operand whose braces cannot be listed in full counts as touching: it fails closed."""
    forms, complete = _operand_forms(arg, cur)
    if not complete:
        return True
    for path, pattern in forms:
        if _is_guarded_config(path, cur) or (places and _reaches(path, cur, places)):
            return True
        if folders and (is_dir or arg.endswith("/") or os.path.isdir(path)) and _is_guarded_config(os.path.join(path, "x.py"), cur):
            return True
        if path == pattern and any(ch in GLOB_CHARS for ch in path):
            if (places and _glob_reaches(path, places)) or any(_glob_matches(path, os.path.join(f, n)) for f in _guarded_folders() for n in ("x.py", "x.sh")):
                return True
    return False


def _short_flags(args):
    return {ch for a in args if a.startswith("-") and not a.startswith("--") for ch in a[1:]}


def _copy_targets(prog, args):
    """The folders named by -t / --target-directory in every form GNU getopt takes: `-t D`, `-tD`, `-at D`, `-vtD`, `--target-directory D`,
    `--target-directory=D` and any prefix of it (`--targ=D`, `--t D`). None of them is a last operand, so a last-operand rule misses them."""
    out = []
    if prog == "rsync":  # rsync has no such option: its -t means "keep times"
        return out
    for i, a in enumerate(args):
        if a == "--":
            break
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name and "target-directory".startswith(name):
                out.append(val if eq else nxt)
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], 1):
                if ch in "tSmog":  # these take a value: the rest of the word, or the next word
                    if ch == "t":
                        out.append(a[j + 1:] or nxt)
                    break
    return out


def _option_after_operand(args):
    """True when an option follows an operand-looking word. GNU getopt lets options come after the operands, and an option may take the
    next word as its value (`cp a ~/.claude/scripts/x.py -S .bak` ends in a value, not in the destination), so the last operand cannot be
    trusted as the destination and every operand is checked as one instead. Fails closed for every option of every program."""
    seen = False
    for a in args:
        if a == "--":
            break
        if a.startswith("-") and len(a) > 1:
            if seen:
                return True
        else:
            seen = True
    return False


_ALL_PROGRAMS = _WRITE_PROGRAMS | _DEST_LAST_PROGRAMS | _FIND_PROGRAMS | {"sed", "gsed", "perl", "ruby"}
_RSYNC_VALUED = ("log-file", "backup-dir", "temp-dir", "partial-dir", "write-batch", "only-write-batch", "compare-dest", "copy-dest",
                 "link-dest", "files-from", "exclude-from", "include-from", "config", "rsh", "rsync-path", "out-format", "log-file-format")


def _known_program(word):
    name = os.path.basename(word)
    return name in _ALL_PROGRAMS or bool(_INLINE_PROGRAM.match(name))


def _skip_wrappers(words, scan=True):
    """Index of the program a command really runs, past sudo, env, VAR=x and the like. A wrapper's own options and values (`sudo -u root rm`,
    `env -C dir find`, `timeout 5 rm`) are skipped too: the program is the first known one after them, inline interpreters included."""
    i = 0
    while i < len(words) and (words[i] in _WRAPPERS or os.path.basename(words[i]) in _WRAPPERS or re.fullmatch(r"\w+=\S*", words[i])):  # (/usr/bin/env is env: blind review of 79e435b)
        i += 1
    if scan and i and i < len(words) and not _known_program(words[i]) and re.fullmatch(r"\w+=\S*", words[i - 1]) is None:
        for k in range(i, len(words)):
            if _known_program(words[k]):
                return k
    return i


def _rsync_values(args):
    """The words rsync reads as a file to write or a folder to fill, besides its last operand: the value of `--log-file=F` or `--log-file F`
    (any unambiguous prefix of the option, as rsync takes it) and `-T DIR`. Over-reading is the safe side: every word returned is checked
    as a destination."""
    out = []
    for i, a in enumerate(args):
        if a == "--":
            break
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name and name not in ("exclude", "include", "filter") and any(v.startswith(name) for v in _RSYNC_VALUED):
                out.append(val if eq else nxt)
        elif a.startswith("-") and len(a) > 1 and "T" in a[1:]:
            out.append(a[a.index("T") + 1:] or nxt)
    return out


def _changes_folder(words):
    """True for words in front of a program that may move the working folder with a wrapper option: env -C dir, env -iC dir, env --chdir=dir, GNU's unambiguous prefix
    of it (--ch=dir), sudo -D dir. It fails closed: any wrapper word of a short cluster holding C or D, or a long option that is a prefix of --chdir, counts, whatever
    the wrapper is called (security notice on PR 452; a path such as /usr/bin/env is a wrapper too)."""
    for w in words:
        if w.startswith("--"):
            name = w[2:].split("=")[0]
            if name and "chdir".startswith(name):
                return True
        elif w.startswith("-") and len(w) > 1 and ("C" in w[1:] or "D" in w[1:]):
            return True
    return False


def _is_launcher(seg):
    """True for one shell segment that only starts a lane with lane.sh (which applies the wall itself and gives the lane its own hook). No
    substitution or grouping, so no search can hide in it."""
    if re.search(r"`|\$\(|[()<]", seg):
        return False
    words = _words(seg)
    i = _skip_wrappers(words, scan=False)  # a wrapper option before lane.sh means this is not a plain launch
    if i < len(words) and os.path.basename(words[i]) in ("bash", "sh"):
        i += 1
        if i < len(words) and words[i].startswith("-"):
            return False
    return i < len(words) and os.path.basename(words[i]) == "lane.sh"


_TEXT_ONLY_PROGRAMS = {"grep", "egrep", "fgrep", "echo", "cat"}  # they print or search their arguments and never run them
_STDIN_FILTERS = _TEXT_ONLY_PROGRAMS | {"head", "tail", "wc", "cut", "tr", "nl", "sort", "uniq"}  # none runs what it reads on stdin (sort can, with --compress-program: see below)
_REDEFINERS = {"alias", "function", "hash", "enable", "eval", "source", ".", "builtin", "command", "declare", "typeset", "export", "readonly",
               "local", "unset", "set", "shopt", "trap", "exec", "env"}  # each can make a plain name such as grep run something else, or
#                run a word that can: it changes a name, the search path or a shell option, or starts another builtin by name
_COMPOUND_WORDS = {"{", "}", "if", "then", "elif", "else", "fi", "for", "while", "until", "do", "done", "case", "esac", "select", "in",
                   "time", "!", "[[", "]]", "coproc"}  # a block's output can be piped as a whole: `{ echo '..'; } | bash`
_HARMLESS_REDIRECT = re.compile(r">(?:&[12]|>?[ \t]*/dev/null)(?=[ \t\n;&|<>)]|$)")  # `>&2`, `2>&1`, `>/dev/null`: no file is written. What
#                      follows must END the bash word: a quote or backslash glued on makes it part of a longer word, which names a file
_FILTER_WORD_UNSURE = re.compile(r"[^A-Za-z0-9_./=,:+@%<>&-]")  # in a word of sort or uniq: anything the shell could expand
_SHELL_SYNTAX = set("<>|;&()`\n")
_OPERATOR_CHARS = set(";|&<>()")


_GIT_MESSAGE_COMMANDS = {"commit", "tag", "merge", "revert", "cherry-pick"}  # git subcommands whose -m/--message value is only a message or a number (revert and cherry-pick take -m N, a parent number)
_GH_MESSAGE_COMMANDS = {("issue", "create"), ("issue", "comment"), ("issue", "edit"), ("issue", "close"),
                        ("pr", "create"), ("pr", "comment"), ("pr", "edit"), ("pr", "close"), ("pr", "review")}
# what may stand just before a git message's opening quote: `-m`, `--message`, or a cluster of flags that take no value ending in m (`-qam`);
# a cluster with a value-taking letter (`-Fm`, `-tm`, `-Cm`) is not a message option
_GIT_MESSAGE_OPTION = re.compile(r"(?:^|\s)(?:-[aqvsneiop]*m|--message)(?:=|\s*)$")
_LANE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_GH_MESSAGE_OPTION = re.compile(r"(?:^|\s)(?:-[bt]|--body|--title|--comment|-c)(?:=|\s*)$")  # the same for gh issue/pr text
_LANE_SH = (".claude", "scripts", "lane.sh")


def _is_option_word(option, text):
    """True when `text` (the command's text up to a quoted text's opening quote) ends in a real argument word matched by `option`: not the
    operand of a redirect (`git commit > -m"..."` writes to a file named -m...), which is a path and never a message."""
    m = option.search(text)
    if not m:
        return False
    lead = text[:m.start()].rstrip()
    return not lead.endswith((">", "<", ">&", "<&", ">|"))


_LANE_CONTROL = re.compile(r"[\x00-\x20\x7f]+")  # the control characters lane.sh removes before it types a text, and ASCII blanks


def _lane_text_is_plain(command, span):
    """True when the quoted text of `lane.sh --send NAME TEXT` is plain words: no `$` or backtick inside double quotes (a variable could be
    `!cmd`), and, once the control characters lane.sh removes and the blanks are dropped, the first character is a printable ASCII one other than
    `!`, `/` or `#`. The text is typed into a live Claude Code input, where a leading `!` runs the rest as a shell command; an odd first character (a
    zero-width or no-break space) is refused as data too, since the wall cannot tell what the input makes of it."""
    a, b = span
    text = command[a:b]
    if command[a - 1:a] == '"' and ("$" in text or "`" in text):
        return False
    first = _LANE_CONTROL.sub("", text[:256])[:1]
    return bool(first) and first not in "!/#" and first.isascii() and first.isprintable()  # `/` runs a built-in command there (/export FILE writes a file), `#` saves a memory


_GIT_QUIET = {"add", "status", "diff", "fetch", "push"}  # git subcommands that run no program of the text's choosing
# git takes any unambiguous prefix of a long option (`--exe=` is `--exec`), so a list of the dangerous ones cannot be matched by name: only
# these long options, spelled in full, are quiet. A short option is a flag or takes a plain value.
_GIT_SAFE_LONG = {"--all", "--force", "--force-with-lease", "--set-upstream", "--tags", "--dry-run", "--quiet", "--verbose", "--porcelain",
                  "--short", "--branch", "--staged", "--cached", "--stat", "--name-only", "--name-status", "--no-color", "--follow-tags",
                  "--update", "--intent-to-add", "--prune", "--delete", "--no-verify"}


_PLAIN_ASSIGNMENT = re.compile(r"[A-Za-z][A-Za-z0-9]?=[A-Za-z0-9_./~@+,:%=-]*")


def _lone_plain_assignment(command, d):
    """True for a statement that is only `NAME=value`: a 1-2 letter name (never PATH, HOME, IFS, ENV, BASH_ENV, LD_* ... which are longer) and a plain value with no quote, `$`,
    backtick or space. It runs no program and writes nothing, so it cannot read a stored message back; the lane.sh path a lane message is sent through is held this way
    (`L=~/.claude/scripts/lane.sh; $L --send NAME "TEXT"`, which the variable reading has already written out). `X=1 grep ...` (a word after it) is not lone."""
    first = d["first"]
    if not first or d.get("at") is None or d.get("end") is None or d["writes"] or d["spans"] or d["bodies"]:
        return False
    return _PLAIN_ASSIGNMENT.fullmatch(first) is not None and command[d["at"]:d["end"]].strip() == first


def _quiet_neighbour(command, d, is_carrier):
    """True when command `d`, anywhere in the text, cannot read a carrier's stored message back and run it. git and gh keep a message after
    the command ends (`git log -1 --format=%B | bash`, `bash .git/COMMIT_EDITMSG`, `gh issue view N --json body -q .body | sh`), so a message
    is data only when every other command here is a `cd`, a stdin filter, another carrier, or a git subcommand that runs nothing. A replay
    made in a second Bash call is outside what the wall can see, and the spec accepts that."""
    first = d["first"]
    if first == "cd" or first in _STDIN_FILTERS or is_carrier or _lone_plain_assignment(command, d):
        return True
    if first != "git":
        return False
    raw = command[d["at"]:d["end"]]
    if re.search(r"[{$`*?\[\\'\"~]", raw):  # bash would expand or unquote a word that shlex reads as it stands: `--ex{ec,x}`, `$'..'`
        return False
    try:
        words = shlex.split(raw)
    except ValueError:
        return False
    return (len(words) > 1 and words[1] in _GIT_QUIET and not d["writes"]
            and all(w == "--" or not w.startswith("--") or w.split("=", 1)[0] in _GIT_SAFE_LONG for w in words[2:]))


def _message_spans(command, cmd):
    """The quoted texts of one command (cmd, as _quoted_text_as_text read it) that are only a message: free text a program stores or
    sends along and never runs or opens as a file (issue: the wall read the `>` that closes `<noreply@anthropic.com>` in a commit message as
    a redirect, and a path named in a message to a lane as a change to the wall's folder). Three commands carry such text, each only in its plain form:
      git [-C dir] commit|tag|merge|revert|cherry-pick ... -m|--message TEXT (any other word before the subcommand, such as `-c alias.x=!cmd`, can run
          a program, so it leaves the text unread as data);
      gh issue|pr create|comment|edit|close|review ... -b|--body|-t|--title|-c|--comment TEXT;
      ~/.claude/scripts/lane.sh --send LANE TEXT, run directly or as `bash|sh ~/.claude/scripts/lane.sh ...` (the path must be exactly that file).
    Everything else (an interpreter, a shell, cp, mv, rm, tee, find, xargs, a path in quotes by itself) keeps its text as it is read today."""
    if cmd["at"] is None or cmd["end"] is None:
        return []
    spans = sorted(s for s in cmd["spans"] if cmd["at"] <= s[0] and s[1] <= cmd["end"])
    if not spans:
        return []
    skel, last, marks = "", cmd["at"], []  # the command's text with each quoted text cut to one `_`; marks: where each span's opening quote sits in it
    for a, b in spans:
        skel += command[last:a] + "_"
        marks.append(len(skel) - 1)
        last = b
    skel += command[last:cmd["end"]]
    if "\\" in skel or "$" in _HOME_VAR.sub("", skel).replace("_", ""):
        return []  # an escaped or expanded word outside the quotes (only $HOME is known) could be any text: read the whole command as before
    if re.search(r"[^\S \t]", skel):
        return []  # bash breaks words only at a space or tab; str.split() also breaks at \x1c-\x1f, \v, \f, \xa0 and more, so `gh<FS>issue<FS>create<FS>/grep` would read as gh
    words = skel.split()
    shell_run = len(words) > 1 and words[0] in ("bash", "sh") and not words[1].startswith("-")
    if shell_run:
        words = words[1:]
    if not words:
        return []
    before = [skel[:m - 1] for m in marks]  # the text before each span's opening quote
    if words[0] == "git" and not shell_run:
        i = 1
        while i + 1 < len(words) and words[i] == "-C" and not words[i + 1].startswith("-"):
            i += 2  # `git -C dir`: the only option that may stand before the subcommand
        if i >= len(words) or words[i] not in _GIT_MESSAGE_COMMANDS:
            return []
        return [s for s, t in zip(spans, before) if _is_option_word(_GIT_MESSAGE_OPTION, t)]
    if words[0] == "gh" and not shell_run:
        if len(words) < 3 or (words[1], words[2]) not in _GH_MESSAGE_COMMANDS:
            return []
        return [s for s, t in zip(spans, before) if _is_option_word(_GH_MESSAGE_OPTION, t)]
    if "_" not in words[0] and os.path.normpath(expand(words[0])) == os.path.join(home(), *_LANE_SH):
        # only the exact form `lane.sh --send NAME "TEXT"`: --send first, a plain lane name, then ONE quoted text as the last word, no option
        # anywhere; any other shape (a flag, a second text, a glued quote) leaves the whole command read as before
        if len(words) == 4 and words[1] == "--send" and _LANE_NAME.fullmatch(words[2]) and words[3] in ('"_"', "'_'"):
            # the text is typed into a live Claude Code input, where a first `!` switches it to a shell command: that text is read as before
            return [s for s, t in zip(spans, before) if t[-1:] in " \t" and _lane_text_is_plain(command, s)]
    return []


def _quoted_text_as_text(command, messages_only=False):
    """The command with the text a search or print program was handed taken out of the write check's sight: a `>` inside the quoted
    pattern of `grep -E 'a|=>|b' file`, or in the body of `cat > notes.md <<'EOF'`, is text and writes nothing (issue 71: three false
    refusals in one night). Only two things change, and only in a pipeline where EVERY command is, by its bare first word, one of
    _STDIN_FILTERS (so no interpreter, xargs or tee reads the text): inside the quotes of a _TEXT_ONLY_PROGRAMS command the characters the
    checks below read as shell syntax become spaces, and the body of such a command's heredoc is dropped. Every character outside quotes
    is returned as it was, so a real redirect, a real `rm`, and anything handed to bash -c, eval, sh, python or tmux is judged as before.
    A pipeline that carries on after a `|` at the end of a line is read as one pipeline. A pipeline that fills a file (a redirect other
    than `>&1`, `>&2` or `>/dev/null`, `sort -o`, `uniq IN OUT`) keeps the old reading unless every command in the whole text is one of
    _STDIN_FILTERS, so `echo '..' > x.sh; bash x.sh` is still judged by the text it wrote.
    The command comes back UNCHANGED (the old, stricter reading) whenever its text cannot be read with certainty or could run the quoted
    text after all: a command substitution, backtick, parenthesis or `$'..'` anywhere outside single quotes, a comment, a `${..}` that
    is more than a name, an unclosed quote or heredoc, a command anywhere in the text that can change what a name runs (_REDEFINERS, a
    variable assignment, or a program name that is not a plain word), or a block
    word (`{`, if, then, for, while, do, done, case ...) at the start of a command, because a block's output can be piped as a whole.
    A sort or uniq whose words hold anything the shell could expand (a variable, wildcard or brace) or a `--` word, and a sort with an
    option starting `--c` (--compress-program runs a program on the lines), is not counted as a filter. Words end at bash's blanks only (space, tab,
    newline), so a program name with a carriage return glued on is not the plain name; `<&` is a redirect, never the end of a command.
    The message text of `git commit -m`, `gh issue|pr create ... --body` and `lane.sh --send LANE TEXT` is blanked whole, in any pipeline
    (see _message_spans); with messages_only that is all that changes."""
    n = len(command)
    pipelines = []
    cmds = []  # the pipeline being read, one entry per command (see new_command)

    def new_command():  # first: its bare first word or None; spans: its quoted texts; bodies: its heredoc bodies; at, end: where its
        return {"first": None, "spans": [], "bodies": [], "at": None, "end": None, "writes": False}  # text sits; writes: it fills a file

    cmd = new_command()
    acc, done, bad = "", False, False  # the first word so far; it has ended; it cannot be trusted (quoted, escaped, after a redirect)
    pending = []  # heredocs opened on this line: (end word, strip tabs, quoted, command)
    i = 0

    def close_word():
        nonlocal done
        if acc and not done:
            done = True

    def close_command():
        nonlocal cmd, acc, done, bad
        cmd["first"] = None if bad else acc
        cmd["end"] = i
        if acc or bad or cmd["spans"] or cmd["bodies"]:
            cmds.append(cmd)
        cmd = new_command()
        acc, done, bad = "", False, False

    def close_pipeline():
        nonlocal cmds
        close_command()
        if cmds:
            pipelines.append(cmds)
        cmds = []

    while i < n:
        c = command[i]
        if c == "\\":
            if not done:
                bad = True
            i += 2
            continue
        if c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                return command
            if not done:
                bad = True
            cmd["spans"].append((i + 1, j))
            i = j + 1
            continue
        if c == '"':
            j = i + 1
            while j < n and command[j] != '"':
                j += 2 if command[j] == "\\" else 1
            if j >= n or "`" in command[i:j] or "$(" in command[i:j]:
                return command
            if not done:
                bad = True
            cmd["spans"].append((i + 1, j))
            i = j + 1
            continue
        if c in "`()":
            return command
        if c == "$":
            nxt = command[i + 1:i + 2]
            if nxt in ("'", '"'):
                return command
            if nxt == "{":
                m = re.match(r"\$\{\w+\}", command[i:])
                if not m:
                    return command
                if not done:
                    bad = True
                i += m.end()
                continue
            if not done:
                bad = True
            i += 1
            continue
        if c == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in _OPERATOR_CHARS):
            return command
        if c == "\n":
            pos = i + 1  # the bodies of the heredocs opened on this line follow it, in order
            for end_word, strip, quoted, owner in pending:
                start = pos
                while True:
                    if pos >= n:
                        return command  # the heredoc never ends
                    eol = command.find("\n", pos)
                    line = command[pos:] if eol < 0 else command[pos:eol]
                    pos = n if eol < 0 else eol + 1
                    if (line.lstrip("\t") if strip else line) == end_word:
                        break
                if not quoted and ("`" in command[start:pos] or "$(" in command[start:pos]):
                    return command  # an unquoted heredoc runs the substitutions in its body
                owner["bodies"].append((start, pos))  # the body, its end line and that line's newline
            pending = []
            if not (cmds and not (acc or bad or cmd["spans"] or cmd["bodies"])):  # after a `|` the pipeline goes on on the next line
                close_pipeline()
            i = pos
            continue
        if c == "<":
            if command.startswith("<<<", i):
                close_word()
                if not acc:
                    bad = True
                i += 3
                continue
            if command.startswith("<<", i):
                j = i + 2
                strip = command[j:j + 1] == "-"
                if strip:
                    j += 1
                while j < n and command[j] in " \t":
                    j += 1
                k = j
                while k < n and command[k] not in " \t\n" and command[k] not in _OPERATOR_CHARS:
                    k += 1
                raw = command[j:k]
                end_word = re.sub(r"['\"\\]", "", raw)
                if not end_word or "$" in raw or "`" in raw or raw.count("'") % 2 or raw.count('"') % 2:
                    return command
                close_word()
                if not acc:
                    bad = True
                pending.append((end_word, strip, end_word != raw, cmd))
                i = k
                continue
            close_word()
            if not acc:
                bad = True
            i += 1
            if command[i:i + 1] == "&":  # `<&0`, `0<&0`, `<&-`: a copy of an open file, never the `&` that ends a command
                i += 1
            continue
        if c == ">":
            close_word()
            if not acc:
                bad = True  # `>out grep ...`: the next word is a file, not the program
            if not _HARMLESS_REDIRECT.match(command, i):
                cmd["writes"] = True
            i += 1
            if command[i:i + 1] == ">":
                i += 1
            if command[i:i + 1] in ("&", "|"):
                i += 1
            continue
        if c == "&":
            if command[i + 1:i + 2] == ">":  # `&>file`: a redirect, not the end of the command
                close_word()
                if not acc:
                    bad = True
                if not _HARMLESS_REDIRECT.match(command, i + 1):
                    cmd["writes"] = True
                i += 2
                if command[i:i + 1] == ">":
                    i += 1
                continue
            close_pipeline()
            i += 2 if command[i + 1:i + 2] == "&" else 1
            continue
        if c == ";":
            close_pipeline()
            i += 1
            continue
        if c == "|":
            if command[i + 1:i + 2] == "|":
                close_pipeline()
                i += 2
            else:
                close_command()
                i += 2 if command[i + 1:i + 2] == "&" else 1
            continue
        if c in " \t":  # bash's own blanks; a carriage return or a no-break space stays part of the word (`echo\r` is not echo)
            close_word()
            i += 1
            continue
        if not done:
            if not acc:
                cmd["at"] = i
            acc += c
        i += 1
    if pending:
        return command  # a heredoc with no body
    close_pipeline()

    everything = [c for p in pipelines for c in p]
    # One command anywhere in the text whose program cannot be read as a plain name (quoted, escaped, a variable, after a redirect), that
    # sets a variable (`PATH=...`, `X=1 grep`), or that can change what a name runs, turns the relaxing off for the whole text.
    if any(not c["first"] or ("=" in c["first"] and not _lone_plain_assignment(command, c)) or c["first"] in _REDEFINERS or c["first"] in _COMPOUND_WORDS for c in everything):
        return command
    for c in everything:  # two of the filters can fill a file without a redirect: `sort -o FILE` and `uniq INPUT OUTPUT`
        if c["first"] in ("sort", "uniq"):
            try:
                words = shlex.split(command[c["at"]:c["end"]])[1:]
            except ValueError:
                words = None
            if words is None or any(_FILTER_WORD_UNSURE.search(w) for w in words):
                c["first"] = None  # a variable, wildcard or brace word could turn into any option: keep the old reading
            elif "--" in words:
                c["first"] = None  # after `--` a word starting with "-" is a file, so the count of plain words below would miss it
            elif c["first"] == "sort" and any(w.startswith("--c") for w in words):
                c["first"] = None  # sort --compress-program=PROG hands the lines it reads to PROG
            elif c["first"] == "sort":
                c["writes"] = c["writes"] or any(re.match(r"-[A-Za-z]*o|--o", w) for w in words)
            else:
                c["writes"] = c["writes"] or sum(1 for w in words if w == "-" or not w.startswith("-")) > 1
    only_filters = all(c["first"] in _STDIN_FILTERS for c in everything)  # then nothing in this command can run a file it wrote
    out = list(command)
    carrier = {id(c): _message_spans(command, c) for c in everything}
    # A message is data only where nothing reads what the carrier prints or writes: `git commit -m "; cp a b" | bash` runs the commit's own
    # output, subject line included. So every other command in the carrier's pipeline must be a stdin filter (or a carrier of its own), and
    # when anything in the pipeline fills a file (`> x.sh`, a git hook may run it) the message stays read as before unless every other
    # command in the whole text is a stdin filter.
    for p in pipelines:
        for c in p:
            if not carrier[id(c)]:
                continue
            if not all(d is c or d["first"] in _STDIN_FILTERS or carrier[id(d)] for d in p):
                continue
            if any(d["writes"] for d in everything) and not all(d is c or d["first"] in _STDIN_FILTERS for d in everything):
                continue  # a file filled anywhere in the text (a hook, a script) could be run by a later command here
            if not all(d is c or _quiet_neighbour(command, d, carrier[id(d)]) for d in everything):
                continue  # another command here could read the stored message back and run it: `git commit -m ".."; git log -1 --format=%B | bash`
            for a, b in carrier[id(c)]:
                for k in range(a, b):
                    out[k] = " "
    if messages_only or any("=" in (c["first"] or "") for c in everything):  # a lone assignment lets a message stand as text only; the pipelines below keep the stricter reading they always had
        return "".join(out)
    for p in pipelines:
        if not all(c["first"] in _STDIN_FILTERS for c in p):
            continue
        if not only_filters and any(c["writes"] for c in p):
            continue  # `echo '..' > x.sh; bash x.sh`: the text lands in a file that another program here could run
        for c in p:
            if c["first"] not in _TEXT_ONLY_PROGRAMS:
                continue
            for a, b in c["spans"]:
                for k in range(a, b):
                    if out[k] in _SHELL_SYNTAX:
                        out[k] = " "
            for a, b in c["bodies"]:
                for k in range(a, b):
                    out[k] = ""
    return "".join(out)


_SEARCH_PROGRAMS = {"grep", "egrep", "fgrep", "rg"}
_SHELL_ACTED_NAMES = {"PATH", "ENV", "BASH_ENV", "CDPATH", "IFS", "SHELLOPTS", "BASHOPTS", "PS4", "PROMPT_COMMAND", "GLOBIGNORE", "HOME", "LD_PRELOAD", "LD_LIBRARY_PATH",
                      "BASH_XTRACEFD", "FUNCNEST", "TMOUT", "MAIL", "MAILPATH", "HISTFILE", "OLDPWD", "PWD", "SHELL", "TMPDIR", "GREP_OPTIONS", "GREP_COLORS", "RIPGREP_CONFIG_PATH"}
_SEARCH_FLAGS = {"grep": set("EFGPrRhHiIlLnoqsvwxzcaUTb"), "egrep": set("EFGPrRhHiIlLnoqsvwxzcaUTb"), "fgrep": set("EFGPrRhHiIlLnoqsvwxzcaUTb"), "rg": set("inoNlIvwxsSuUhHFLpq")}
_SEARCH_LONG_FLAGS = {"--recursive", "--dereference-recursive", "--extended-regexp", "--fixed-strings", "--perl-regexp", "--only-matching", "--no-filename", "--with-filename",
                      "--ignore-case", "--no-ignore-case", "--count", "--line-number", "--files-with-matches", "--files-without-match", "--invert-match", "--no-messages",
                      "--quiet", "--silent", "--text", "--word-regexp", "--line-regexp", "--null-data", "--no-heading", "--heading", "--hidden", "--no-ignore"}


def _statement_words(command):
    """The text as a list of commands, each a list of words, each word a list of (kind, start, end) pieces: 'p' plain, 's' one single-quoted text, 'd' one double-quoted text
    (quotes included). None when the text cannot be read with certainty: a backslash, a backtick or `$(` or `${` or a parenthesis outside single quotes, a heredoc, a comment
    word, an unclosed quote, or an expansion or escape inside double quotes that could hide a quote mark."""
    stmts, words, segs = [], [], []
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c in " \t":
            if segs:
                words.append(segs)
                segs = []
            i += 1
        elif c in ";&|\n":
            if segs:
                words.append(segs)
                segs = []
            if words:
                stmts.append(words)
                words = []
            i += 1
        elif c in "'\"":
            if i and command[i - 1] == "$":
                return None  # $'..' and $".." end where bash says, not at the next quote mark
            j = command.find(c, i + 1)
            if j < 0:
                return None
            if c == '"' and re.search(r"\\|`|\$\(|\$\{", command[i + 1:j]):
                return None
            segs.append(("s" if c == "'" else "d", i, j + 1))
            i = j + 1
        elif c in "\\`()" or command.startswith("<<", i) or command.startswith("$(", i) or command.startswith("${", i) or (c == "#" and not segs):
            return None
        else:
            if segs and segs[-1][0] == "p" and segs[-1][2] == i:
                segs[-1] = ("p", segs[-1][1], i + 1)
            else:
                segs.append(("p", i, i + 1))
            i += 1
    if segs:
        words.append(segs)
    if words:
        stmts.append(words)
    return stmts


def _search_spans(command, words):
    """The (start, end) of each pattern text inside one plain search statement, or [] when any word of the statement cannot be placed with certainty. The whole statement is
    read to its end first: GNU grep and rg take their options anywhere, so a quoted word read as the pattern may turn out to be a file once a later -e, --regexp or -f shows up
    (blind review), and a quoted word that starts with "-" is still an option. After `--` every word is an operand, the first of them the pattern."""
    def raw(w):
        return command[w[0][1]:w[-1][2]]
    def inner(seg):
        return (seg[1] + 1, seg[2] - 1)
    flags = _SEARCH_FLAGS[raw(words[0])]
    spans, positional = [], False
    want = have = dd = False  # want: the next word is the value of -e / --regexp; have: a pattern is known, so a plain word is a file; dd: after `--`
    for w in words[1:]:
        t = raw(w)
        if re.search(r"[<>]", t) and not all(k in "sd" for k, _, _ in w):
            return []
        pure = len(w) == 1 and w[0][0] in "sd" and not (w[0][0] == "d" and "$" in command[w[0][1]:w[0][2]])
        if want:
            if not pure:
                return []
            spans.append(inner(w[0]))
            want, have = False, True
            continue
        if not dd and w[0][0] == "p" and t.startswith("-") and t != "-":
            if t == "--":
                dd = True
                continue
            if t.startswith("--"):
                name, _, val = t.partition("=")
                if name == "--regexp":
                    if positional:
                        return []
                    if val and len(w) == 2 and w[1][0] in "sd" and pure_value(command, w[1]):
                        spans.append(inner(w[1]))
                        have = True
                        continue
                    if not val and len(w) == 1:
                        want = True
                        continue
                    return []
                if name in _SEARCH_LONG_FLAGS and not val:
                    continue
                return []
            letters = t[1:]
            if all(ch in flags for ch in letters):
                continue
            if letters == "e" or (letters.endswith("e") and all(ch in flags for ch in letters[:-1])):
                if positional:
                    return []
                want = True
                continue
            return []
        if not dd and w[0][0] in "sd" and command[w[0][1] + 1:w[0][1] + 2] == "-":
            return []  # a quoted word that starts with "-" is an option to grep and rg
        if have:
            continue  # a file operand
        if pure:
            spans.append(inner(w[0]))
            positional = True
        have = True
    return [] if want else spans


def _blank_search_patterns(command):
    """The command with the pattern of each plain `grep`, `egrep`, `fgrep` and `rg` made to one letter inside its quotes (hub cases 1 and 2, 1 Dec): a search program
    reads its pattern as text, never opens it as a path or runs it, so `grep -o -E 'W8.{0,6}/home[^ `)]+' f` names no folder `/home`, and a backtick inside single quotes is not
    a command. Only a pattern the text itself marks as one is blanked: the first word after flags that take no value (a bare `-A 3`, `-f FILE`, `-g GLOB` or an unknown long option
    ends the reading of that command), or the value of -e / --regexp; and only when it is one single-quoted text, or one double-quoted text with no `$` (an unquoted word may be
    glob-expanded into files, so it stays as written). A text that cannot be read with certainty comes back unchanged."""
    if not re.search(r"\b(?:grep|egrep|fgrep|rg)\b", command):
        return command
    stmts = _statement_words(command)
    if stmts is None:
        return command
    spans = []
    for words in stmts:
        if command[words[0][0][1]:words[-1][-1][2]] and command[words[0][0][1]:words[0][-1][2]] in _SEARCH_PROGRAMS:
            spans.extend(_search_spans(command, words))
    if not spans:
        return command
    out = list(command)
    for a, b in spans:
        for k in range(a, b):
            out[k] = "x"
    blanked = "".join(out)
    # The program's name can be trusted only where the quote reader trusts it (a `hash -p /bin/bash grep`, an alias, a function or a profile-defined first word could make
    # `grep` run its pattern as code): with the patterns blanked, every statement must start with a program that is a file on disk and nothing may bind a name out of sight.
    # A statement of plain assignments alone (`B=/dir;`) binds a name and runs nothing; only a name the shell itself acts on (PATH, ENV, IFS ...) or a value with an expansion keeps it unread.
    def _plain_assignments(s):
        ws = s.split()
        return bool(ws) and all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=~?[A-Za-z0-9_./@+,:%-]*", x) and x.split("=")[0] not in _SHELL_ACTED_NAMES for x in ws)
    if _UNSEEN_REBIND.search(blanked) or not all(_first_word_is_child_only(s) or _plain_assignments(s) for s in _segments(blanked)):
        return command
    return blanked


def pure_value(command, seg):
    """True for a quoted piece that is safe to blank as a pattern: single-quoted, or double-quoted with no `$`."""
    return seg[0] == "s" or (seg[0] == "d" and "$" not in command[seg[1]:seg[2]])


def _tail_can_name_guarded_file(tail, extra=()):
    """True when a last path part (quotes already removed) can be the name of a wall file, the no-AI list or a settings*.json, or of one of `extra`: spelled out, as a brace
    list (`no_ai_wall.{py,sh}`) or as a glob (`no_ai_wal?.py`, `*.py`, `[a-z]*`) that would match one. A list too long to expand counts as a match."""
    names = {os.path.basename(f) for f in protected_files()} | {"settings.json", "settings.local.json"} | set(extra)
    cands, complete = _brace_expand(tail)
    if not complete:
        return True
    for c in cands:
        if c in names or fnmatch.fnmatchcase(c, "settings*.json"):
            return True
        if re.search(r"[*?\[]", c) and any(fnmatch.fnmatchcase(n, c) for n in names):
            return True
    return False


_VARIABLE_WORD = re.compile(r"\$(?:\{[^}]*\}|[A-Za-z_]\w*|[0-9@*#?!$-])")


def _variable_tail_can_name_guarded(tail, folders=()):
    """True when a last path part that holds a variable (quotes already removed) could be a wall file, the no-AI list, a settings*.json or one of `folders`, whatever the
    variable holds (it may be empty, or any text, a slash included). Only the literal text after the LAST variable is fixed: the name ends with it. A part that ends in a
    variable proves nothing and counts. `$1.render.mp3` ends in `.render.mp3`, which no wall name, folder or settings*.json ends with, so it can never name one; `$N.py`,
    `$N.json`, `$N_wall.py` and `a$N` can."""
    ends = [m.end() for m in _VARIABLE_WORD.finditer(tail)] or [0]
    for m in _HOME_VAR.finditer(tail):
        ends.append(m.end())
    literal = tail[max(ends):].lower()  # (a name is compared without case: a drvfs folder ignores it, and a wider match only refuses more)
    if not literal:
        return True
    names = {os.path.basename(f).lower() for f in protected_files()} | {"settings.json", "settings.local.json"} | {f.lower() for f in folders}
    return literal.endswith(".json") or ".json".endswith(literal) or any(n.endswith(literal) for n in names)


def _wall_file_into_unresolved(operands, dests, recursive=False, contents_only=False, sources=None):
    """True when a copy, move or link names a wall file as a source and its destination holds a variable the text could not resolve (`cp x/no_ai_wall.py $D/`: $D may be
    the wall's folder, and a folder destination has no file name to judge). Copying a wall file somewhere named in plain text stays allowed (PR 389 review).
    A source counts when its last part can name a wall file, the list or a settings*.json, spelled out or as a brace list or glob; and, for a recursive copy or a move (`recursive`),
    when it is the wall's own folder or a `.claude` folder, which hold those files. (Review items a to d of PR 389: `mv -t D SRC` is judged by the caller, which passes the
    folder named by the option as `dests`.)"""
    if not any("$" in _HOME_VAR.sub("", d) for d in dests):
        return False
    folders = {os.path.basename(wall_dir().rstrip("/")), ".claude"} if recursive else set()
    for o in operands:
        if o in (dests if sources is None else ()) or (sources is not None and o not in sources):
            continue
        plain = re.sub(r"[\"'\\]", "", o)
        tail = plain.rstrip("/").rsplit("/", 1)[-1]
        if "$" in _HOME_VAR.sub("", tail):
            # the last part holds a variable (`x/$N`): its value could be a wall file or folder (security review of the first version of this fix). A last part that ends in
            # literal text no wall name, folder or settings*.json ends with (`$1.render.mp3`, 2 Dec 2026, album-lockstep) cannot be one of them, whatever the variable holds.
            if _variable_tail_can_name_guarded(tail, folders):
                return True
        elif tail in folders or _tail_can_name_guarded_file(tail):
            return True
        if recursive and (tail in (".", "..", "") or contents_only == "all" or (contents_only == "slash" and plain.endswith("/"))):
            return True  # `dir/.`, `..`, `/` and rsync's `dir/` copy what is IN the folder, so its own name never shows
    return False


def _var_names_a_guarded_file(a):
    """True for a write operand that begins with, or holds, a variable the text could not resolve (`$W/no_ai_wall.py`, `${W}/settings.json`) and whose last part is
    the name of a wall file, the no-AI list or a settings*.json, spelled out, split by quotes (`no_ai_w""all.py`), as a brace list (`no_ai_wall.{py,sh}`) or as a glob
    (`no_ai_wal?.py`, `*.py`) that would match one. The value may be anything (an assignment behind && or || is never recorded, nor one inside ( .. ), after
    `export`, or from a heredoc's line on), so the write is refused rather than guessed (blind review of PR 384, second round; PR 389 review). $HOME is known and is
    judged by its path, so it does not count here (`$HOMEX` is another variable and does). A bare `$W` or a last part that is itself a variable is not judged."""
    if "$" not in _HOME_VAR.sub("", a):
        return False
    return _tail_can_name_guarded_file(re.sub(r"[\"'\\]", "", a).rstrip("/").rsplit("/", 1)[-1])


_CONTROL_KEYWORDS = frozenset(("if", "then", "else", "elif", "while", "until", "do", "!", "{", "}"))  # words that open a shell statement and are no program


_STATEMENT_WORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "}", "time", "command", "builtin", "exec", "nohup", "env", "sudo", "xargs"}
_LAUNCHER_VAR_CD = re.compile(r"\$(?:\{(CLAUDE_[A-Z0-9_]+)\}|(CLAUDE_[A-Z0-9_]+)(?![A-Za-z0-9_]))(/[A-Za-z0-9_.@+,:=%/-]*)?\Z")


def _quotes_closed(text):
    """True when `text` ends outside every quote, read the way bash does for text with no backslash: inside '..' only a ' ends it, inside ".." only a " does."""
    state = ""
    for ch in text:
        if state == "'":
            if ch == "'":
                state = ""
        elif state == '"':
            if ch == '"':
                state = ""
        elif ch in "'\"":
            state = ch
    return state == ""


def _launcher_var_folder(arg, command):
    """The folder a `cd $CLAUDE_NAME[/plain/path]` names, or None. Hub case (roadmap post, 1 Dec): `cd $CLAUDE_JOB_DIR/tmp && ... > facts.txt` was read as a cd to
    an unknown folder, so the relative `facts.txt` was refused as a possible write into the wall's folder. Only a name Claude Code's launcher sets (CLAUDE_...) counts,
    only when the command never assigns or reads it any other way (every word NAME is a plain $NAME or ${NAME}: no NAME=, read, export, printf -v, ${NAME:=}, env NAME=;
    no eval, source or dot command, which could set one out of sight), and only when the hook's own environment holds an absolute folder for it with nothing dynamic in it.
    The folder is then judged like any other cd target (a wall folder is refused as before). Anything else stays unknown and refused."""
    m = _LAUNCHER_VAR_CD.match(arg)
    if not m:
        return None
    name = m.group(1) or m.group(2)
    value = os.environ.get(name) or ""
    if not value.startswith("/") or re.search(r"[$`\\\s*?\[\]{}'\"<>|&;()!~#]", value) or "\x00" in value:
        return None
    # A whitelist, not a list of bad shapes (two blind reviews): the name may stand only as an UNQUOTED `cd $NAME` or `cd ${NAME}` at the start of a statement, and the text
    # holds nothing that could run a second shell or bind a name out of sight: no heredoc, command or process substitution, backtick, shell, env, xargs, exec, eval,
    # source, find -exec, git -c, or an interpreter's -c / -e string (a cd or an assignment inside one runs in a child, and the hook would judge it with the parent's value).
    # The one heredoc read as data: `cat > FILE <<'TAG'` (a QUOTED plain tag, nothing else on that line) up to the first line that is exactly TAG. bash's delimiter is the tag as
    # quoted, so `<<EOF-1`, `<<"E"OF`, an unquoted tag and `<<'EOF' | bash` do not match, keep their `<<`, and end the trust. It is stripped only when the header is surely a
    # statement of its own: nothing before it holds `<<`, `#`, a backslash, a backtick or an odd count of quote marks (a `;` inside a comment or an open quote starts nothing).
    def _strip_heredoc(m):
        before = m.string[:m.start()]
        if re.search(r"<<|#|\\|`", before) or not _quotes_closed(before):  # a quote scanner, not a count: a `'` inside "..." leaves bash where an even count says it is closed (4th review)
            return m.group(0)
        return m.group(1)
    command = re.sub(r"(?s)((?:^|[;&|\n])[ \t]*cat[ \t]*>>?[ \t]*[\w./~-]+)[ \t]*<<[ \t]*'(\w+)'[ \t]*\n(?:[^\n]*\n)*?\2(?=\n|\Z)", _strip_heredoc, command)
    # Nothing that could run a second shell or bind a name out of sight may stand anywhere in the text: no substitution, backtick, heredoc left over, `${NAME:-..}` modifier,
    # shell, env, xargs, exec, eval, source or the like, and no inline-program interpreter (awk, sed and friends at all; python, perl, ruby, php, node, git, make with any option
    # before the script or subcommand: -c, -e, -r, --eval, --print, -c core.x=y), and no find -exec.
    # `$'..'`, `$".."`, `$[..]` and `$_` can spell or evaluate a name (an array subscript is arithmetic and assigns), so only `${NAME}` itself may follow a `${`
    if re.search(r"\$\(|`|<<|[<>]\(|\$['\"\[_]|\$\{(?!" + name + r"\})"
                 r"|(?<![\w.-])(?:bash|sh|zsh|dash|ksh|env|xargs|exec|eval|source|nohup|sudo|timeout|command|builtin|ssh|tmux|screen|script|watch|parallel|flock|chroot|nice|ionice|setsid|stdbuf|unshare|docker"
                 r"|awk|gawk|mawk|nawk|sed|ed|ex|vi|vim|nvim|emacs|perl6|expect|osascript)(?![\w-])"
                 r"|(?<![\w.-])(?:python[\d.]*|perl|ruby|php|node|nodejs|deno|bun|lua|tclsh|git|make|gmake|find)(?![\w-])[ \t]+-"
                 r"|\s-(?:exec|execdir|ok|okdir)\b", re.sub(r"(python[\d.]*)(?:[ \t]+-[IBuEsS]+(?=[ \t]))+", r"\1", command)):
        return None
    allowed = len(re.findall(r"(?:^|[;&|\n])[ \t]*cd[ \t]+\$(?:" + name + r"(?![A-Za-z0-9_])|\{" + name + r"\})", command))
    raw_words = len(re.findall(r"(?<![A-Za-z0-9_])" + name + r"(?![A-Za-z0-9_])", command))
    if allowed < 1 or allowed != raw_words:
        return None
    # `2>&1` is a redirect, not a statement end
    text = re.sub(r"\d*>&\d*-?|&>>?", " ", _quoted_text_as_text(command))
    # a lone `.` is the dot command only where a statement can start; `ls .` has it as an argument
    def _arg_dot(m):
        prev = re.search(r"(\S+)$", m.string[:m.start()]).group(1)
        return m.group(0) if prev in _STATEMENT_WORDS or prev[-1] in ";&|({`" else m.group(1) + "_"
    text = re.sub(r"(?<=\S)([ \t]+)\.(?=\s|$)", _arg_dot, text)
    # the same trust rules _resolve_vars holds for a variable the text assigns: no statement that can bind a name without writing it (. source eval read declare export
    # printf -v let ...), and every statement starts with a program that is a file on disk (a function or alias from a profile could rebind it)
    if _UNSEEN_REBIND.search(text) or not all(_first_word_is_child_only(s) for s in _segments(text)):
        return None
    flat = re.sub(r"[\\'\"]", "", text)  # a name split by quotes or a backslash (CLAUDE_JOB_""DIR=) still names the variable
    if len(re.findall(r"(?<![A-Za-z0-9_])" + name + r"(?![A-Za-z0-9_])", flat)) != allowed or re.search(r"CLAUDE_ENV_FILE|shell-snapshots", command):
        return None
    # The Bash tool sources its shell snapshot and CLAUDE_ENV_FILE before every command, and the hook cannot see what they hold: a non-empty env file ends the trust.
    envfile = os.environ.get("CLAUDE_ENV_FILE")
    if envfile:
        try:
            if os.path.getsize(envfile) > 0:
                return None
        except OSError:
            return None
    return value.rstrip("/") + (m.group(3) or "")


_HEAD_KEYWORD = re.compile(r"\s*(?:if|then|else|elif|while|until|do|!|\{|\})(?=\s|$|[<>])")  # (`do>/dev/null rm ..`: a redirect may follow the keyword with no space)
_HEAD_REDIRECT = re.compile(r"\s*(?:\d+|&)?(?:>>|>\||>&|>|<<<|<<|<&|<)\s*(?:\"[^\"]*\"|'[^']*'|\\.|[^\s;&|<>\\])*|\s*\d+(?=\s+\S)")  # (the second form: the `1` that is left when the `&` of `2>&1` cuts the segment; a quoted target may hold a space)
_HEAD_HIDING = re.compile(r"\s*(?:(?:case|coproc|function|select)(?=\s|$)|[^;&|()]*\)|\([^\s;&|()]*\)(?=\s+\S)|[\w.:-]+\s*\(\s*\))")  # (a case pattern may stand apart from its `)` or be quoted with a space; a function name may hold ::)


def _strip_head(seg):
    """The segment without its leading shell keywords and redirections, and whether what is left starts with a shape that hides the program that runs (case ... in PAT),
    coproc, function NAME, NAME() or select)."""
    while True:
        m = _HEAD_KEYWORD.match(seg) or _HEAD_REDIRECT.match(seg)
        if not m or not m.end():
            break
        seg = seg[m.end():]
    return seg, bool(_HEAD_HIDING.match(seg))


def bash_writes_guarded(command, cwd):
    """True when a shell command (best effort, from its text) writes a file _is_guarded_config names or empties a folder that holds them: a
    redirection into one, a program that changes its arguments (rm, tee, sed -i, perl -i, mv, chmod ...), the destination of cp, install,
    rsync or ln (named by position or by any -t form), find or fd with -delete or -exec, or an inline interpreter (python -c, node -e, bash -c)
    that mentions one. Operands are read after brace and wildcard expansion. A command that only reads or runs such a file is not stopped."""
    start = cwd or os.getcwd()
    cur = start  # None once a directory change cannot be worked out from the text (cd -, popd, an unset variable, a substitution)
    cdpath = _cdpath(command)
    places = guarded_places()

    rebound = _rebound_names(command)

    def rebound_in_guarded_folder(a):  # `<folder>/$NAME` where the text sets NAME by printf -v, read, mapfile, declare...: it may be any file in the folder, so a folder that holds a guarded file refuses
        for m in re.finditer(r"\$\{\w+:?[-+=?]([^}]*)\}", a):  # `${NAME:+<path>}` and the like: the word after the modifier is the operand when NAME is set (or unset)
            if _touches(m.group(1), cur or start, places):
                return True
        for m in re.finditer(r"\$\{?(\w+)\}?", a):
            head = a[:m.start()]
            if m.group(1) in rebound and "/" in head and "$" not in head and _touches(head.rsplit("/", 1)[0] + "/*", cur or start, places):
                return True
        return False

    def unknown(a):  # a relative operand after a directory change the text cannot resolve: it fails closed; so does an unresolved $NAME naming a wall file
        return (cur is None and not a.startswith(("/", "~", "$"))) or _var_names_a_guarded_file(a) or rebound_in_guarded_folder(a)

    command = _quoted_text_as_text(command)  # a `>` inside the quoted pattern of a grep, or in a cat heredoc's body, is text
    seg_text = command.replace(">|", ">")  # `>|` is a plain redirect; the pipe split would cut it in two
    for seg_a, seg_b in _segment_spans(seg_text):
        seg = seg_text[seg_a:seg_b]
        for m in _REDIRECT.finditer(seg):
            tgt = m.group(1).strip("'\"")
            if unknown(tgt) or _touches(tgt, cur or start, []):
                return True
        words = _words(seg)
        if not words:
            continue
        w0 = words[0]
        if w0 in ("builtin", "command") and words[1:2] == ["cd"]:
            words, w0 = words[1:], "cd"
        if w0 in ("cd", "pushd", "chdir", "popd"):
            arg = next((a for a in words[1:] if a == "-" or not a.startswith("-")), None)
            if w0 == "popd" or arg == "-" or re.search(r"`|\$\(", seg):
                cur = None
            elif arg is None or arg == "~":
                cur = home()
            elif (launcher := _launcher_var_folder(arg, command)):
                cur = expand(launcher, cur or start)  # `cd $CLAUDE_JOB_DIR/tmp`: judged as the folder it names, like any other
            elif _cd_lands_unknown(arg, cdpath):
                cur = None  # CDPATH (or a related option, or a ~name) may send the cd to a folder not under the working one (issue 139)
            elif cur is None and not arg.startswith(("/", "~", "$")):
                cur = None  # a relative cd from a folder the text could not name stays unknown
            else:
                new = expand(arg, cur or start)
                cur = None if "$" in new else new
            continue
        if any(os.path.basename(x) in ("cd", "pushd", "popd", "chdir") for x in words):
            cur = None  # a directory change behind a keyword, brace, wrapper or assignment (`then cd x`, `{ cd x; }`, `time cd x`)
        # 2 Dec 2026 (ship-copy lane's call): a segment that starts with a shell keyword (`do cp x $S/$f`, `then rm -rf <wall folder>`, `{ cp .. }`, `! cp ..`) names its program
        # after the keyword. Before this, the keyword was read as the program and the real one went unread: `for f in a; do rm -rf <the wall's folder>; done` was allowed.
        # Blind review of the first version: a leading redirection (`do 2>/dev/null rm ..`, `>/dev/null cp ..`), `case W in PAT) cp ..`, `coproc rm ..`, `function f { cp ..; }` and
        # `f() { rm ..; }` hide the program the same way. The head is stripped from the text (keywords, then redirections, until neither is left; a redirect's target is already
        # checked above) and, when what is left starts with one of those shapes, the program is the first known one in the segment (as _skip_wrappers scans), so it fails closed.
        head, hidden = _strip_head(seg)
        if head != seg:
            words = _words(head)
        while words and words[0] in _CONTROL_KEYWORDS:
            words = words[1:]
        if not words:
            continue
        if hidden:
            # security review of 73c6778: not only the first known program: each one in the segment is read as the program that runs (the words from it on, wrappers
            # skipped by the same check), after a popd when the working folder is already unknown so a relative operand still fails closed
            for k, x in enumerate(words):
                # (and when a word before it moves the folder, `coproc env -C DIR rm -rf x`, the folder is unknown too: security review of 4390259)
                unknown_dir = cur is None or _changes_folder(words[:k])
                if _known_program(x) and bash_writes_guarded(("popd; " if unknown_dir else "") + " ".join(shlex.quote(y) for y in words[k:]), cur or start):
                    return True
            # the quoted rebuild above turns an ANSI-C word (`sed -n $'p\x0aw <file>' x`) into plain text and so hides what it spells; the text from each word on, as it was written,
            # is read as well (merge of PR 417 with main's head reading: `case x in x ) sed -n $'..' f` was allowed)
            for mm in re.finditer(r"\s+", head):
                rest = head[mm.end():]
                first = rest.split(None, 1)[0] if rest.strip() else ""
                unknown_dir = cur is None or _changes_folder(_words(head[:mm.start()]))
                if first and _known_program(first) and bash_writes_guarded(("popd; " if unknown_dir else "") + rest, cur or start):
                    return True
            continue
        i = _skip_wrappers(words)
        if i >= len(words):
            continue
        seg_cur = None if _changes_folder(words[:i]) else cur
        prog = os.path.basename(words[i])
        args = words[i + 1:]
        operands = [a for a in args if a and not (a.startswith("-") and "/" not in a)]
        base = seg_cur or start

        def lost(a):  # no known working folder for this segment, and the operand is relative; or an unresolved $NAME names a wall file
            return (seg_cur is None and not a.startswith(("/", "~", "$"))) or _var_names_a_guarded_file(a) or rebound_in_guarded_folder(a)

        if prog in _DEST_LAST_PROGRAMS:
            flags = _short_flags(args)
            recursive = prog == "rsync" or bool(flags & set("rRa")) or any(a.startswith(("--r", "--a")) for a in args)
            every = any(a.startswith(("--delete", "--del", "--remove")) for a in args) or (prog != "rsync" and "T" in flags)
            targets = _copy_targets(prog, args)
            extra = _rsync_values(args) if prog == "rsync" else []
            if every:
                dests = operands + targets
            elif targets:
                dests = targets
            elif _option_after_operand(args):
                dests = operands
            else:
                dests = operands[-1:]
            dests = dests + extra + [x.split("=", 1)[1] for x in args if x.startswith("--") and "=" in x]  # a file an option writes
            # The destination (every operand when a delete, remove or -T option is on) may not be a guarded file, lie in a guarded folder,
            # or, for a recursive copy, rsync, ln or a delete, be a folder that holds one: `rsync --delete empty/ ~/.claude/` empties the hooks.
            reach = places if (recursive or prog == "ln" or every) else [p for p in places if os.path.isfile(p) or os.path.islink(p)]
            if any(lost(d) or _touches(d, base, reach, folders=True, is_dir=bool(targets)) for d in dests):
                return True
            real_dest = targets or operands[-1:]  # with -T or --delete every operand is a destination above, but only the last (or the -t folder) is one here
            contents = "all" if ("T" in flags or any(a.startswith("--no-t") for a in args)) else ("slash" if prog == "rsync" else "")  # -T copies what is IN the source; so does rsync's `dir/`
            if _wall_file_into_unresolved(operands, dests, recursive, contents, [o for o in operands if o not in real_dest]):
                return True
            continue  # the sources of a copy are only read
        if prog in _FIND_PROGRAMS and any(a in _FIND_WRITE_ACTIONS for a in args):
            roots = list(operands)  # a root, or the file an action writes
            if prog != "find" or not [a for a in args[:1] if not a.startswith(("-", "!", "(", ","))]:
                if seg_cur is None:
                    return True  # find with no root starts in a working folder the text cannot name
                roots.append(seg_cur)  # find with no root starts in the working folder; so does fd, whose path argument is optional
            if any(lost(a) or _touches(a, base, places, folders=True) for a in roots):
                return True
        if _INLINE_PROGRAM.match(prog) and any(a in ("-c", "-e", "-r", "-E", "--eval") for a in args):
            if (seg_cur is None and any("/" in a for a in args if not a.startswith("-"))) or any(_touches(t, base, []) for a in args for t in text_paths(a)):  # code in the command line that names one of them
                return True
        sed_args, sed_unreadable = _sed_reader(seg_text, seg_a, seg, args) if prog in ("sed", "gsed") else (args, False)
        if (prog in ("sed", "gsed") or prog.startswith("$") or any(os.path.basename(a) in ("sed", "gsed") for a in args)) and _sed_statement_has_ansi_c_word(seg_text, seg_a):
            return True  # fourth review of PR 417: $'p\nw FILE' or $'p\x3bw FILE' is a script whose newline or ; bash makes from an escape, so no reader of the written text sees the w command
        if prog not in ("sed", "gsed") and _sed_inside_an_open_quote(seg_text, seg_a, seg):
            return True  # `sh -c 'sed "p;w x" f'`: the quote is closed only by text the split cut away, so the sed script inside it is never read as a sed command's arguments
        if prog in ("sed", "gsed") and (sed_unreadable or any(lost(n) or "$" in _HOME_VAR.sub("", n) or "`" in n or _touches(n, base, places, folders=True) for a in sed_args for n in _sed_file_names(a))):
            return True  # a sed script that reads or writes a file (r, R, w, W, e, s///w) names a guarded one, or one that cannot be resolved here (relative in an unknown folder, a $VAR, `..`): PR 417 review
        if prog == "mv" and _wall_file_into_unresolved(operands, _copy_targets(prog, args) or operands[-1:], True):
            return True
        if prog in _WRITE_PROGRAMS and any(lost(a) or _touches(a, base, places) for a in operands):
            return True  # `mv ~/.claude/hooks /tmp/x` or `rm -r ~/.claude` unguards the wall as surely as editing a file
        if prog in ("sed", "gsed", "perl", "ruby") and any(a.startswith("--in-place") or (a.startswith("-") and not a.startswith("--") and "i" in a) for a in args):
            if any(lost(a) or _touches(a, base, []) for a in operands):
                return True
    return False


def _segments(command):
    return [seg for seg in re.split(r"\|\||&&|[;|&\n]", command) if seg.strip()]


def _segment_spans(command):
    """The same pieces as _segments, each as (start, end) in the text, so a caller can read past a cut that fell inside a quote."""
    out, pos = [], 0
    for m in re.finditer(r"\|\||&&|[;|&\n]", command):
        if command[pos:m.start()].strip():
            out.append((pos, m.start()))
        pos = m.end()
    if command[pos:].strip():
        out.append((pos, len(command)))
    return out


_PY_RUN_OPTIONS = ("-I", "-B", "-s", "-S", "-u")  # the only options a run of a listed Python file may carry: none can name code, a module or another file to run. -E is left out: bash_writes_guarded reads it as another interpreter's inline-code option, and -I already covers it


def _runs_listed_python(words, seg):
    """True for `python [options] <file> [the file's own arguments]`, where <file> is redact_view.py, the module or the cleanup command and every word before it is one of
    _PY_RUN_OPTIONS written alone. Anything else before the file is refused, whether or not it is joined to a value: an option that names code or a module to run, a lone
    dash, an interactive run, a bundle of option letters. With one of those Python runs something other than the file, and the file would only be an argument handed to
    it. The cleanup command takes no path, so nothing may follow it but --apply.
    seg is the raw text of the part of the command the words came from. The path the rule compares must be the path the machine opens, so the file's word must be:
    written plainly, with no quote or backslash and no white space of any kind before, in or after it (the shell would hand Python other text than the rule read,
    and a white-space character on the end of the word is part of the file name the shell passes on);
    a full path from /, ~/ or $HOME/ (a relative path is opened against the working folder, not against /), with no other variable (the shell's value may differ from the
    hook's) and no ".." (it is removed as text here, but the shell follows links first); for $HOME/, a home with no white space or wildcard (the shell would split it);
    the listed file's own name, never a link to it (a link can be re-pointed between the check and the run, and its name can be a wildcard pattern)."""
    i = 1
    while i < len(words) and words[i] in _PY_RUN_OPTIONS:
        i += 1
    if i >= len(words) or words[i].startswith("-"):
        return False
    word = words[i]
    if any(ch.isspace() for ch in word):
        return False
    if re.split(r"[ \t]+", seg.strip(" \t"))[:i + 1] != words[:i + 1]:
        return False
    if not word.startswith(("/", "~/", "$HOME/")) or "$" in word[1:] or ".." in word.split("/"):
        return False
    if word.startswith("$HOME/") and re.search(r"[\s*?\[]", home()):
        return False
    p = expand(word, "/")
    cleanup = os.path.join(wall_dir(), "wall_cleanup.py")
    if p in (cleanup, os.path.realpath(cleanup)):
        return all(a == "--apply" for a in words[i + 1:])
    listed = (os.path.join(home(), ".claude", "scripts", "redact_view.py"), os.path.join(wall_dir(), "no_ai_wall.py"))
    return p in listed or p in tuple(os.path.realpath(f) for f in listed)  # run, not edited


def _read_only_listing(command):
    """True for a command that only looks at a file's existence or size, or reads the list through redact_view.py, or runs the module's own check commands, or runs the wall's cleanup
    command wall_cleanup.py (which takes no path and moves only strays out of the wall's folder), with no redirection, no command substitution and no program outside the
    short list. A Python file on that list is there to be run as itself and nothing else: _runs_listed_python holds the rule. This is the only gate for such a command
    (bash_writes_guarded does not look inside a Python run), so it has to refuse every form in which Python would run something other than the listed file.
    The program is the first word of each part of the command, so a part that starts by setting a variable is refused: that word is not a program, and
    the real one after it would go unread. For the same reason the whole command is refused when it holds a parenthesis or a brace: those group commands and
    define functions, so they start a command where _segments sees no new part (`ls() ( python -m x file ); ls` gives the name ls a new body), and the
    program inside would go unread too. A first word must be a bare program name with no slash, or that name directly under /usr/bin or /bin: a path to any other folder is refused, because a program there can carry a trusted name, and so is a tilde, which the shell expands."""
    if re.search(r"[<>`(){}]", command):
        return False
    for seg in _segments(command):
        words = _words(seg)
        if not words:
            continue
        folder, prog = os.path.split(words[0])
        if "=" in words[0] or not re.fullmatch(r"[A-Za-z0-9_.+-]+", prog) or folder not in ("", "/usr/bin", "/bin"):
            return False  # a word that sets a variable is not the program: `A=/ls python ...` must not be read as ls; nor is a word the shell expands (a tilde); nor is a path to any folder but the two system ones, where a program can carry a trusted name
        if prog in _READ_ONLY_PROGRAMS:
            continue
        if re.fullmatch(r"python[\d.]*", prog) and _runs_listed_python(words, seg):
            continue
        return False
    return True


def _command_tokens(command, cwd):
    out = []
    for w in _words(command) + text_paths(command):
        for piece in [w] + [p for p in re.split(r"[=:,]", w) if p and p != w]:
            if "/" in piece or piece.startswith("~") or piece.startswith("$"):
                full = expand(piece, cwd)
                out.append(full)
                out.extend(_expand_globs(full))
    return out


_HOME_OPERATOR = re.compile(r"\$\{HOME([:%#/^,@+=?-])([^}]*)\}")


def _home_variants(command):
    """-> the texts to judge for a command that holds `${HOME:0}`, `${HOME%/}`, `${HOME:+/dir}` or the like (issue 187). The original text comes
    first and is always judged; then the text with every such form read as `$HOME` (HOME is always set, so the form is the home folder or a cut
    of it), then the text with each form read as its own operand (`${HOME:+/dir}` is `/dir`, `${HOME/x/y}` has `y` put in) so a path hidden in
    the operand is judged as a path. `${HOMEX:0}` is another variable and stays as written. Over-reading is safe: it only adds texts to check."""
    if "${HOME" not in command:
        return [command]

    def replacement(m):
        s = m.group(2)
        if m.group(1) == "/":  # `${HOME/pattern/replacement}`, `${HOME//p/r}`, `${HOME/#p/r}`
            s = s[1:] if s[:1] in ("/", "#", "%") else s
            return s.split("/", 1)[1] if "/" in s else ""
        return s.lstrip("-+=?") if m.group(1) == ":" else s

    out = [command]
    for text in (_HOME_OPERATOR.sub("$HOME", command), _HOME_OPERATOR.sub(lambda m: m.group(2), command), _HOME_OPERATOR.sub(replacement, command)):
        if text not in out:
            out.append(text)
    return out


def _brace_expanded(command):
    """-> (text, complete). text is the command with every word that holds a brace group (`a{b,c}d`, `{s..s}etopt`) written out as the words the
    shell makes of it, or None when no word has one (issue 187). The shell turns `{a,b}` into two paths and `{1..3}` into three words; the checks
    read one. The wall judges the original text AND this one. complete is False when a word's list was cut short or left unexpanded: a listed
    name could be in the part not written out, so the caller refuses (fail closed). Over-reading is safe: it only adds words to be checked."""
    if "{" not in command or ("," not in command and ".." not in command):
        return None, True
    out, changed, complete = [], False, True
    for piece in re.split(r"(\s+)", command):
        if "{" in piece and (_BRACES.search(piece) or _SEQUENCE.search(piece)):  # `{a,b}` and also `{s..s}etopt`, a sequence that writes one letter
            words, whole = _brace_expand(piece)
            out.append(" ".join(words))
            changed, complete = True, complete and whole
        else:
            out.append(piece)
    return ("".join(out) if changed else None), complete


def _cd_target(seg, words, here, list_dirs):
    """The folders the shell may be in after a `cd` or `pushd` segment, from the folders it may have been in. A target built at run time
    (`cd -`, `$(..)`, a variable, `popd`) is unknown: then the session's own folder, the home folder and the folders of the protected files
    all stay possible."""
    args = [a for a in words[1:] if not a.startswith("-") or a == "-"]
    arg = args[0] if args else "~"
    rest = arg.replace("${HOME}", "").replace("$HOME", "")
    if words[0] == "popd" or arg == "-" or "$" in rest or "`" in seg or "$(" in seg:
        return set(here) | {home()} | set(list_dirs), True
    return {expand(arg, f) for f in here}, False


_CD_WORDS = ("cd", "pushd", "popd")
_NOT_A_PLAIN_FOLDER = re.compile(r"[$`()*?\[\]{}!\\]|^~[^/]")  # built at run time, a glob, a brace word, or another user's home: the reader cannot say which folder it is


_GIT_PLAIN_FLAGS = ("--no-pager", "-p", "--paginate", "-P", "--no-optional-locks", "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs")
_GIT_PLAIN_CONFIG = re.compile(r"^[A-Za-z][\w.-]*=[\w./:@%+,-]*$")
_MAKE_PLAIN_FLAGS = ("-n", "-k", "-s", "-B", "-q", "-w", "-i", "-r", "-R", "-S", "-j")


def _literal_chdir_folders(seg, words, here):
    """The folders a git or make command is in after its own `-C DIR` options (DIR read like a cd: each one relative to the one before, for this command
    only), or None when the reader cannot say, and the caller then keeps the wide reading (the session folder, the home folder and the list's folder all
    possible). Hub case 7, 30 Nov 2026: `git -C DIR add FILE` and `make -C DIR` run in DIR and nowhere odd; env, tar, rsync and any other program with a -C or
    --chdir word stay None (`env -C d cat f` runs the program in a folder the reader does not follow).
    The command is read only when every word in front of what git or make does is one this function knows (the blind review of the fix found a way past each loose
    reading): git's options up to its subcommand are -C DIR, -c name=value (a plain pair), and a short list of plain flags, so --git-dir, --work-tree, --namespace and
    any other option are None; make's words are -C DIR, a few plain flags, and plain targets or VAR=value words, so -f, -I, -o, -W, a bundled or attached -C (-kC d, -C/d),
    --directory and its short spellings, and a bare -- are None. A word with a blank, a folder built at run time ($, a backtick, a substitution, a glob, a brace,
    ~user), an empty one, or one with a .. part (git and make follow a link before .., a cd does not) is None. seg is the command's text: the reader drops the
    `$(` of a substitution from its words."""
    prog = words[0]
    if prog not in ("git", "make", "gmake"):
        return None
    folders = set(here)
    i = 1
    while i < len(words):
        w = words[i]
        if w == "-C":
            dest = words[i + 1] if i + 1 < len(words) else ""
            # (the text is looked at only here: a git commit message with a $( in it has no -C to read)
            if not dest or _NOT_A_PLAIN_FOLDER.search(dest) or re.search(r"\s", dest) or ".." in dest.split("/") or re.search(r"[$`]|[<>]\(", seg):
                return None
            folders = {expand(dest, f) for f in folders}
            i += 2
        elif prog == "git":
            if w == "-c":
                if i + 1 >= len(words) or not _GIT_PLAIN_CONFIG.match(words[i + 1]) or words[i + 1].lower().startswith(("core.worktree", "core.gitdir", "include")):
                    return None
                i += 2
            elif w.startswith("-"):
                if w not in _GIT_PLAIN_FLAGS:
                    return None
                i += 1
            else:
                break  # the subcommand: what follows are its own options (`git commit -C HEAD` reuses a message, `git log -C` finds copies)
        else:
            if re.search(r"\s", w) or (w.startswith("-") and not (w in _MAKE_PLAIN_FLAGS or re.fullmatch(r"-j\d+", w))):
                return None
            i += 1
    return folders


_CONTROL_LEADERS = ("if", "then", "else", "elif", "while", "until", "do", "!", "{")
_SEGMENT_LEADERS = ("if", "then", "else", "elif", "while", "until", "do", "!", "{", "time", "command", "builtin", "exec", "nohup")


_FOR_LOOP = re.compile(r"(?P<lead>(?:^|[;&|\n({]|\b(?:then|do|else)\b)[ \t]*)for[ \t]+(?P<var>[A-Za-z_][A-Za-z0-9_]*)[ \t]+in[ \t]+"
                       r"(?P<items>[A-Za-z0-9_.@%+-]+(?:[ \t]+[A-Za-z0-9_.@%+-]+)*)[ \t]*;[ \t]*do[ \t]+(?P<body>[^ \t\n](?:[^\n]*?[^ \t\n])?)[ \t]*;[ \t]*done\b")
# (the body starts and ends on a non-blank, so no blank can belong to two parts of the pattern: a long run of blanks after `do` with no `; done` on the line
# cost a cubic number of steps before this; round 11 review of PR 417)
_UNROLL_MAX_TEXT = 8000  # a longer command keeps its loops as written: unrolling only ever removes refusals, and a long text is the one place its pattern search could be made slow
_LOOP_BODY_REFUSED = re.compile(r"\b(?:for|while|until|do|done|select|case|esac|break|continue|eval|source|exec|trap|alias|function|cd|pushd|popd|chdir|builtin|command|env|sudo|sh|bash|zsh|dash|ksh|nohup|time|xargs"
                                r"|read|mapfile|readarray|getopts|declare|typeset|local|export|let|printf|unset|set|shift|wait|coproc|test)\b"
                                r"|(?:^|[ \t;&|(])\.[ \t]|<<|`|\$\(|\(\(|\[\[|\$\{[^}]*[^A-Za-z0-9_}]|\{[A-Za-z_][A-Za-z0-9_]*\}[<>]")
# (a body that can bind a name another way than `NAME=` (printf -v, read, mapfile, getopts, declare, let, (( )), {NAME}> ) makes $NAME mean something the written-out copies do not say: that loop stays as written)


_SHELL_REBINDERS = re.compile(r"[\w.:@%+-][ \t]*\([ \t]*\)|\b(?:function|trap|alias|eval|source|enable|hash|shopt|export[ \t]+-\w*f|declare[ \t]+-\w*f|typeset[ \t]+-\w*f|BASH_ENV|ENV|PATH|exec|coproc)\b|(?:^|[ \t;&|(])\.[ \t]")


def _unroll_for_loops(command):
    """The command with each plain `for NAME in a b c; do BODY; done` written out as BODY once for each word, with $NAME and ${NAME} read as that word. A
    loop is rewritten only when its words are plain names (no wildcard, quote, variable or substitution), its body is one line that holds no other
    loop, case, heredoc, substitution or `${NAME...}` form and never sets NAME, and it has at most 64 words; any other loop is left as written. The
    wall then judges every copy as the plain command it is: a loop variable it could not read (`cp $N/*.json $L/renders/$N/`) kept the destination
    unresolved, and an unresolved destination with a source that could be a settings file was refused (sing-engine, 1 Dec 2026). A copy that writes a
    guarded file is refused exactly as when written out by hand."""
    if len(command) > _UNROLL_MAX_TEXT:
        return command
    if _SHELL_REBINDERS.search(command):
        return command  # a function, alias, trap, eval or source anywhere in the command can change what a word of the body runs (PR 417 review): the loop stays as written
    for _ in range(8):
        m = _FOR_LOOP.search(command)
        if not m:
            break
        var, items, body = m.group("var"), m.group("items").split(), m.group("body")
        if (len(items) > 64 or _LOOP_BODY_REFUSED.search(body) or re.search(r"(?<![A-Za-z0-9_$])%s(?:\[[^\]]*\])?[ \t]*[-+*/%%]?=" % re.escape(var), body)
                or "\\" in body or len(body) > 600):
            return command  # not a loop the reader can write out: every loop stays as written
        bare = re.compile(r"\$\{?%s\}?(?![A-Za-z0-9_])" % re.escape(var))
        copies = [bare.sub(lambda _m, it=it: it, body) for it in items]
        if any("${" + var in c for c in copies):
            return command
        command = command[:m.start()] + m.group("lead") + "; ".join(copies) + command[m.end():]
    return command


_SED_AWK = {"sed": "sed", "gsed": "sed", "awk": "awk", "gawk": "awk", "mawk": "awk", "nawk": "awk"}
_SED_PLAIN_FLAGS = set("EnrszuNb")  # sed's options that take no value and change nothing the reader follows (-i, -f and the rest end the reading of that command)
_AWK_PLAIN_FLAGS = set("")
# what makes a script more than text the program reads: sed's e / r / R / w / W commands and the e flag of s///; awk's system(), getline, popen, pipes and redirects (in sed a | is only regex)
# (PR 417 review: the file may be glued on, `1,3w/path` or `s/a/b/w/path`, and the flag of s///w is followed by a file name; sed's F only prints the input's own name and opens nothing)
_SED_RUNS_OR_OPENS = re.compile(r"(?:^|[;{}\n!/,$0-9 \t])[ewrEWR][ \t]+\S|(?:^|[;{}\n!/,$0-9 \t])[ewrEWR][/~.$]|(?<=[0-9$}])[ewrEWR][A-Za-z_]"
                                r"|[/#|,:@][gIiMmp0-9]*[ew][gIiMmp0-9]*(?:[/~.$ \t]\S|\s*$)")
_AWK_RUNS_OR_OPENS = re.compile(r"\b(?:system|getline|popen)\b|[|<>]|@include")
_SED_COMMAND_LETTERS = "ewrEWR"


def _statement_end(text, start):
    """Where the statement that begins at start ends: the first ; & | or newline outside quotes. None when a quote is never closed."""
    q, i, n = None, start, len(text)
    while i < n:
        c = text[i]
        if q:
            if c == q:
                q = None
            elif c == "\\" and q == '"':
                i += 1
        elif c in "'\"":
            q = c
        elif c == "\\":
            i += 1
        elif c in ";&|\n":
            return i
        i += 1
    return None if q else n


def _sed_reader(text, start, seg, args):
    """-> (the sed arguments to read for file names, True when they cannot be read and the command must be refused). _segments and _words cut at ; & | and newline INSIDE
    quotes, so `sed -n 'p;w settings.json' f` arrives as `sed -n 'p` and `w settings.json' f`, and the file name was never read (third review of PR 417). When the piece
    holds a quote that is not closed, the statement is read again with the quotes honoured (shlex, from the start of the piece to the first ; & | or newline outside
    quotes) and the arguments of its sed word are returned. A statement that cannot be read that way (a quote never closed, shlex refuses it) is refused when its text holds
    a sed r / R / w / W / e command or an s///w flag anywhere after the start of the piece, and passes otherwise."""
    try:
        shlex.split(seg)
        return args, False  # every quote in the piece is closed: it is not a cut made inside a quote
    except ValueError:
        pass
    end = _statement_end(text, start)
    if end is not None:
        try:
            words = shlex.split(text[start:end])
        except ValueError:
            words = None
        if words is not None:
            idx = next((i for i, w in enumerate(words) if os.path.basename(w) in ("sed", "gsed")), None)
            if idx is not None:
                return words[idx + 1:], False
    return args, bool(_SED_RUNS_OR_OPENS.search(text[start:]))


def _sed_statement_has_ansi_c_word(text, start):
    """True when a $'..' or $".." word stands anywhere in the text of a command that has a sed: bash decodes its escapes (a \\n or \\x3b becomes a command separator in a
    sed script), and the sed readers here read the text as written. The whole text is looked at, not just what follows the sed: a $'\\'' ahead of it shifts every quote
    count after it, and a variable set from a $'..' word (X=$'p\\nw F'; sed -n "$X") carries the script into the sed from before it (security review of 2a51bcb)."""
    if not re.search(r"\$'|(?:^|[\s;&|(=<>])\$\"", text):  # (a $" that follows a word character is the end of a double-quoted sed address, "s/ *$", not a locale string)
        return False
    return not _ansi_c_words_are_plain_data(text, start)


_ANSI_C_DATA_PROGRAMS = frozenset(("echo", "printf", "git", "cat", "head", "tail", "ls", "sort", "uniq", "wc", "cut", "tr", "date", "grep", "basename", "dirname"))


_PLAIN_SHELL_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./,:%+=@~ \t-;|\n")


def _text_is_plain_shell(text):
    """True when the text is made of nothing but the plain grammar, outside quotes: letters, digits, `_ . / , : % + = @ ~ - `, a space or tab, ; | || && and a newline, a here-string
    <<<, and quoted words: '..', "..", and $'..'. A "..", holds no $, backslash or backtick. An escaped quote (\\') anywhere is refused. Nothing else: no parenthesis or brace,
    $ outside $'..', backtick, #, redirect or lone &, backslash, glob or history sign. In this grammar _statement_end splits exactly where bash does, and the first word of a
    statement is the program bash runs (round 10 of PR 417)."""
    if "\\'" in text:
        return False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "'" or text.startswith("$'", i):
            j = text.find("'", i + (2 if c == "$" else 1))
            if j < 0:
                return False
            i = j + 1
        elif c == '"':
            j = text.find('"', i + 1)
            if j < 0 or any(x in text[i + 1:j] for x in "$\\`"):
                return False
            i = j + 1
        elif text.startswith("&&", i):
            i += 2
        elif text.startswith("<<<", i):
            i += 3
        elif c in _PLAIN_SHELL_CHARS:
            i += 1
        else:
            return False
    return True


def _ansi_c_words_are_plain_data(text, start):
    """True when every $'..' word in the text is plain data for a program from a short list of print-and-read programs (a few have an output option, sort -o or git log --output,
    that no writer list of the wall covers, before or after this change), in a statement of its own that is not the sed's: `echo $'done\\n'`,
    `git log --format=$'%h %s' | sed -n 1,5p`, `printf $'a\\tb\\n' | sed -n 1p` (fifth review of PR 417: a read-only sed beside such a word was refused). Anything else is False and
    keeps the refusal: a $".." word, an escaped quote anywhere (it shifts the quote counts), a statement that cannot be read, a statement whose first word is not in the short list
    above (an assignment, eval, sh, env, xargs, a group or a loop word), git -c (it runs a command through an alias), the word alias (it renames a program the same command
    then calls), and a sed that takes its script from a file (-f, --file, so `echo $'p\\nw F' | sed -f /dev/stdin` stays refused). A variable set by printf -v needs a $ to be
    used, and a $ outside a $'..' word is no plain grammar, so no printf -v test is needed here.
    Round 10 of PR 417 made the first test an allow-list (see _text_is_plain_shell): rounds 6 to 9 each found one more construct that bash reads one way and _statement_end another
    (a -f spelling, a # comment, a here-document body, a separator inside an expansion, >&WORD, parentheses), so the text must hold nothing but the plain grammar. The escaped-quote
    test in _text_is_plain_shell is defense in depth: a backslash outside quotes already fails the grammar, and no shape was found where that test alone decides."""
    if not _text_is_plain_shell(text) or re.search(r"\balias\b", text):
        return False
    sed_end = _statement_end(text, start)
    sed_text = text[start:] if sed_end is None else text[start:sed_end]
    try:
        sed_words = shlex.split(sed_text)
    except ValueError:
        return False
    # a sed that takes its script from a file: -f, a letter cluster that holds f (-nf), --file or any prefix of it (--fil=, --f=: GNU getopt takes an unambiguous prefix), spelled
    # with or without quotes around it (shlex has taken them off); round 6 of PR 417 found the old pattern missed --fil= and '-f'
    if any(re.match(r"-[A-Za-z]*f|--f", w) for w in sed_words):
        return False
    pos, n = 0, len(text)
    while pos < n:
        end = _statement_end(text, pos)
        if end is None:
            return False
        stmt, pos = text[pos:end], end + 1
        if "$'" not in stmt:
            continue
        try:
            words = shlex.split(stmt)
        except ValueError:
            return False
        if not words or words[0] not in _ANSI_C_DATA_PROGRAMS:
            return False
        if words[0] == "git" and any(w in ("-c", "--config-env") or w.startswith("-c") for w in words[1:]):
            return False
    return True


def _sed_inside_an_open_quote(text, start, seg):
    """True when this piece (a command other than sed) holds a quote the split left open and the rest of the text, from the piece on, has a sed word FOLLOWED BY a sed r / R / w / W / e
    command or s///w flag (a script placed before the sed word, in `set --` or a function argument, is the indirection gap the sed readers have everywhere, in the base too): the sed script is inside that quote (third review of PR 417), so it is refused rather than guessed at."""
    try:
        shlex.split(seg)
        return False
    except ValueError:
        pass
    rest = text[start:]
    word = re.search(r"\b(?:sed|gsed)\b", rest)
    # Only what FOLLOWS the sed word is a sed script: a folder name before it such as tmpa4wz holds `4w`, which reads as "write line 4 to a file" (a flake of about 1 run in 9
    # in test_finding3, from the random name of the test's temporary home).
    return bool(word and _SED_RUNS_OR_OPENS.search(rest[word.end():]))


def _sed_file_names(script):
    """The file names a sed script (one argument) hands to r, R, w, W, e or the w flag of s///: the rest of the line after the command letter (sed reads a file name to the end
    of the line), whole and word by word, with a trailing `;` or `}` cut off. Empty when the argument holds no such command (PR 417 review: a relative name, `../x`, or a `$VAR`
    after the letter named nothing the wall could resolve; the caller resolves each name against the segment's working folder and refuses what it cannot)."""
    out = []
    for m in _SED_RUNS_OR_OPENS.finditer(script):
        idx = next(i for i, ch in enumerate(m.group(0)) if ch in _SED_COMMAND_LETTERS)
        tail = script[m.start() + idx + 1:].split("\n", 1)[0].strip()
        for cand in [tail] + tail.split():
            cand = cand.strip().rstrip(";}").strip("'\"")
            if cand and cand not in out:
                out.append(cand)
    return out


def _blank_text_scripts(command):
    """-> (command with each plain sed or awk script blanked to "x" letters, the list of script texts it blanked). The reader behind _list_read_by_relative_name cuts a text at
    every ; & | inside quotes too (so `sh -c 'cd d; cat f'` is read), which splits a sed regex such as `s#^(cd|W=)[^;&]*[;&]+ *##` into a "cd" and a `*`, and a `*` read
    in a folder next to the list matched the list (review-399, 1 Dec 2026). A sed or awk script is text the program reads, never shell: only one single-quoted text, or one
    double-quoted text with no `$`, that is the script (the first operand, or the value of -e) of a plain command with no option the reader does not know is blanked, and
    never one that can run a command or open a file (e, r, w, system, getline, a pipe, a redirect, -f). A text that cannot be read with certainty comes back unchanged;
    the caller still checks the blanked scripts for the list's own file names."""
    if not re.search(r"\b(?:sed|gsed|awk|gawk|mawk|nawk)\b", command):
        return command, []
    stmts = _statement_words(command)
    if stmts is None:
        return command, []
    spans = []
    for words in stmts:
        prog = _SED_AWK.get(command[words[0][0][1]:words[0][-1][2]])
        if not prog:
            continue
        flags = _SED_PLAIN_FLAGS if prog == "sed" else _AWK_PLAIN_FLAGS
        found, scripts_by_e, ok, want_e, positional, dd = [], False, True, False, False, False

        def pure(w):
            return len(w) == 1 and w[0][0] in "sd" and not (w[0][0] == "d" and "$" in command[w[0][1]:w[0][2]])
        for w in words[1:]:
            t = command[w[0][1]:w[-1][2]]
            if want_e:
                if not pure(w):
                    ok = False
                    break
                found.append((w[0][1] + 1, w[0][2] - 1, prog))
                want_e = False
                continue
            if not dd and w[0][0] == "p" and len(w) == 1 and t.startswith("-") and t != "-":
                if t == "--":
                    dd = True
                elif prog == "sed" and t == "-e":
                    want_e, scripts_by_e = True, True
                elif prog == "sed" and t in ("--posix", "--regexp-extended", "--quiet", "--silent", "--null-data", "--separate"):
                    pass
                elif prog == "sed" and t[1:] and all(ch in flags for ch in t[1:]):
                    pass
                else:
                    ok = False  # -i, -f, -F, -v, a long option the reader does not know: this command is read as written
                    break
                continue
            if not scripts_by_e and not positional:
                positional = True
                if not pure(w):
                    ok = False
                    break
                found.append((w[0][1] + 1, w[0][2] - 1, prog))
        if ok and not want_e:
            spans.extend(found)
    if not spans:
        return command, []
    texts = [command[a:b] for a, b, _ in spans]
    if any((_SED_RUNS_OR_OPENS if pr == "sed" else _AWK_RUNS_OR_OPENS).search(command[a:b]) for a, b, pr in spans):
        return command, []
    out = list(command)
    for a, b, _ in spans:
        for k in range(a, b):
            out[k] = "x"
    return "".join(out), texts


def _list_read_by_relative_name(command, cwd, files):
    """-> (hit, folders). hit is True when a word of the command, joined with a folder the shell may be in at that point (the working folder,
    then each `cd` or `pushd` in turn), is one of `files` (or a wildcard that matches one), or when the file's own name is written while the
    shell may be in that file's folder (issue 187: `cd ~/.config/afa && cat no-ai-paths.txt`, `python3 -c "open('no-ai-paths.txt')"`). The old
    check joined each word with the folder the session started in only, and read a word with no slash as no path at all. folders is every
    folder a `cd` or `pushd` named in plain text (for the recursive-search check). A command that only looks at a name or size is not read."""
    list_dirs = {os.path.dirname(os.path.normpath(f)) for f in files}
    here, known, hit = {cwd}, {cwd}, False
    command, scripts = _blank_text_scripts(command)  # a plain sed or awk script is text, not shell (review-399): its `cd`, `*` and `;` are not read as the shell's
    # a `cd` inside a subshell or a substitution does not carry on after it, so there the folders only grow (the shell may be in either)
    grows = _has_unquoted_paren(command) or "`" in command
    segs = []
    for seg in _segments(command):
        words = _words(seg)
        while words and words[0] in _SEGMENT_LEADERS:  # `if x; then cd d; ...`, `{ cd d; }`, `time cd d`, `command cd d`
            words = words[1:]
        segs.append((seg, words))
    if sum(w in _CD_WORDS for w in _words(command)) > sum(bool(ws) and ws[0] in _CD_WORDS for _, ws in segs):
        # a `cd` the reader did not take as a command of its own (`sh -c 'cd d; cat f'`, `eval "cd d"`): where the shell is is unknown, so the
        # session folder, the home folder and the list's folder all stay possible from the start
        here = here | {home()} | set(list_dirs)
    for seg, words in segs:
        if not words:
            continue
        if words[0] in _CD_WORDS:
            there, unsure = _cd_target(seg, words, here, list_dirs)
            here = here | there if grows else there
            if not unsure:
                known |= here
            continue
        seg_here = here
        if words[0] in ("git", "make", "gmake") or any(w in ("-C", "--chdir") or w.startswith("--chdir=") for w in words):  # (git and make always: --git-dir and -C/dir move them too)
            moved = _literal_chdir_folders(seg, words, here)
            if moved is None:
                here = here | {home()} | set(list_dirs)  # `env -C d cat f`: the program runs in a folder the reader does not follow
                seg_here = here
            else:
                seg_here = moved  # `git -C DIR add f`, `make -C DIR`: DIR is a plain folder, read like a cd, for this command only (hub case 7, 30 Nov 2026)
        if words[0] in _READ_ONLY_PROGRAMS and not re.search(r"[`$(){}]", seg):
            continue  # `ls -la no-ai-paths.txt` after a cd: a listing, a size or a hash, as the plain form is allowed
        if words[0] in _FIND_PROGRAMS:
            continue  # its words are name patterns (`find -name '*.py'`), not files it reads; -exec, -delete and the like are the write check's
        for folder in seg_here:
            if any(os.path.basename(f) in seg and os.path.dirname(os.path.normpath(f)) == folder for f in files):
                hit = True
            # every word, the first too: the reader drops a redirect sign, so `<afa/x cat` and `exec <f` start with the file and not the program
            for w in words:
                for piece in [w] + [p for p in w.split("=")[1:] if p]:
                    if not piece or piece.startswith("-") and "/" not in piece:
                        continue
                    full = expand(piece, folder)
                    if any(_is_protected(c, folder, files) for c in [full] + _expand_globs(full)):
                        hit = True
    # a blanked script that spells a name from the list's folder while the shell may be in that folder is still a read of it (`cd <list folder> && sed 'x' paths.txt`
    # is caught as a word; this covers the name inside the script itself)
    reachable = known | here
    if any(os.path.basename(f) in t and os.path.dirname(os.path.normpath(f)) in reachable for f in files for t in scripts):
        hit = True
    return hit, known


def _path_shaped(text):
    """A string an MCP tool could mean as a file: it has a slash, or starts with a dot or a ~ or $HOME. Short, one-line strings only."""
    return bool(text) and len(text) < 4096 and "\n" not in text and ("/" in text or text.startswith((".", "~", "$HOME", "${HOME}")))


def _command_word_groups(command):
    """The words of a shell text, one group for each command in it (issue 146). reads_content_recursively looks for a program word and then an
    option after it; over the whole text's words, `grep -oE x file; gh pr view -R owner/name` read gh's -R (its --repo) as grep's -R (recursive)
    and refused an ordinary read. A quoted word that holds a space is also split into its own words (`bash -c 'grep -r x /dir'` stays a search),
    and a text that cannot be read with certainty (an unclosed quote) is one group of all its words, as before. A text with a substitution
    or a subshell (`$(`, a backtick, any parenthesis) is also read whole: the reader ends a command there, so `grep $(echo -r) x /dir` would
    otherwise put the flag in another group than its grep. So is a text with a here-string or a heredoc (`<<`, which also covers `<<<`): its text
    goes to the receiver as input or as code (`bash <<< "grep -r x /dir"`, `xargs grep x /dir <<< "-r"`, the same with a heredoc), and the reader
    drops it from the command it feeds."""
    cmds = _shell_commands(command)
    if cmds is None or _has_unquoted_paren(command) or "`" in command or "<<" in command:
        pieces = _pipe_pieces(command)
        if pieces is not None:
            # a flag does not cross a pipe, so `grep x | ... $(( 1 / 2 )) ... | sort -rn` has no `-r` for grep (2 Dec 2026, a memory check of the hub's): each piece between
            # two pipes is read whole, so a flag a substitution hands to its own grep still counts
            return [_words(p) for p in pieces] + _split_groups(cmds)
        return [_words(command)] + _split_groups(cmds)
    return _split_groups(cmds) or [_words(command)]


# a name that can stand for another program or hold a command: a function, an alias, an eval or a sourced file can take a flag from a later command and give it
# to a grep written earlier in the text, so a text that has one is not cut at its pipes
_PIPE_CUT_UNSAFE = re.compile(r"(?<![\w.-])(?:alias|eval|source|builtin|command|enable|function|expand_aliases|coproc|trap|exec|xargs|parallel|env|sudo|nice|nohup|timeout)(?![\w-])"
                              r"|(?:^|[;&|({]|\b(?:then|do|else)[ \t])[ \t]*\.(?=[ \t]|$)|[\w-]+[ \t]*\([ \t]*\)|[<>]\(|\\\n")


def _pipe_pieces(command):
    """The text cut at each unquoted `|` that stands outside every parenthesis, as a list of pieces (empty pieces left out), or None when it cannot be cut with certainty:
    an open quote, a comment, a backtick, a heredoc or here-string, a backslash before a newline, or any word that can carry a flag across a pipe (_PIPE_CUT_UNSAFE: a function,
    an alias, eval, source, a wrapper, xargs). Quotes and backslashes are followed as _has_unquoted_paren follows them, so a `|` inside a quoted word or a `$(..)` stays in its piece."""
    if "`" in command or "<<" in command or _PIPE_CUT_UNSAFE.search(command):
        return None
    out, start, depth, i, n = [], 0, 0, 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\":
            i += 2
        elif _pid_then_quote(command, i):
            i += 2
        elif c == "$" and command[i + 1:i + 2] == "'":
            j = _ansi_c_end(command, i)
            if j < 0:
                return None
            i = j + 1
        elif c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                return None
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and command[j] != '"':
                j += 2 if command[j] == "\\" else 1
            if j >= n:
                return None
            i = j + 1
        elif c == "#" and (i == 0 or command[i - 1] in " \t\n;&|"):
            return None
        elif c == "(":
            depth += 1
            i += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                return None
            i += 1
        elif c == "|" and depth == 0:
            out.append(command[start:i])
            i += 1
            start = i
        else:
            i += 1
    if depth != 0:
        return None
    out.append(command[start:])
    return [p for p in out if p.strip()]


def _has_unquoted_paren(command):
    """True when a `(` or `)` sits outside quotes and is not backslash-escaped, or when a quote is left open (issue 150). The reader ends a
    command at such a parenthesis (a subshell, `$(`, an array), so it cannot say which command a flag belongs to and the whole text is read
    as one group. A parenthesis inside quotes is text (`sed -i "s/(a)/(b)/"`): the reader keeps it in its word, and it must not force the
    whole-text reading. A comment also gives True, the stricter answer. The scan follows the reader (_shell_commands): a
    backslash takes the next character, single quotes end at the next single quote, double quotes at the next unescaped double quote."""
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\":
            i += 2
        elif _pid_then_quote(command, i):
            i += 2  # `$$` is the process number; the quote after it is read on its own
        elif c == "$" and command[i + 1:i + 2] == "'":
            j = _ansi_c_end(command, i)  # `$'..'`: a backslash takes the next character, as in the reader
            if j < 0:
                return True
            i = j + 1
        elif c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                return True
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and command[j] != '"':
                j += 2 if command[j] == "\\" else 1
            if j >= n:
                return True
            i = j + 1
        elif c in "()" or (c == "#" and (i == 0 or command[i - 1] in " \t\n;&|")):
            return True  # (a comment: the reader skips its text, this scan would read its quotes, so the stricter answer)
        else:
            i += 1
    return False


def _split_groups(cmds):
    """The per-command word groups of a read text (see _command_word_groups); an empty list when there is no text."""
    if not cmds:
        return []
    groups = []
    for cmd in cmds:
        g = []
        start = _text_program_at(cmd)
        for k, (w, q) in enumerate(cmd):
            g.append(w)
            # a title or message handed to gh or git is text, never a program: `gh issue create --title "a grep before gh -R"` has no grep in it.
            # Only the command's own program counts (see _text_program_at) and only the value right after its flag, so a gh elsewhere in the
            # text, or another program's -t, never hides a quoted word.
            as_text = start is not None and k > start + 1 and q and (cmd[k - 1][0] in _TEXT_VALUE_FLAGS or w.startswith(("--title=", "--body=", "--message=")))
            if any(ch in _SHLEX_BLANKS for ch in w) and not as_text:
                g.extend(_words(w))
        groups.append(g)
    return groups


def _text_program_at(cmd):
    """The index of gh or git when it is the program of this command (its first word, or the first word after the `--` of gated_post.sh),
    else None. A wrapper in front (timeout, env, xargs, sudo) gives None: the stricter answer, the quoted words are split as before."""
    s = 0
    if cmd and os.path.basename(cmd[0][0]) == "gated_post.sh":
        s = next((k + 1 for k, (w, q) in enumerate(cmd) if w == "--" and not q), None)
        if s is None:
            return None
    if s < len(cmd) and not cmd[s][1] and cmd[s][0] in _TEXT_VALUE_PROGRAMS:
        return s
    return None


_TEXT_VALUE_PROGRAMS = ("gh", "git")  # programs whose title, body and message flags (below) only ever carry text (issue 150)
_TEXT_VALUE_FLAGS = ("--title", "--body", "--message", "-m", "-t", "-b")


_TAR_MODES = frozenset("Acdrtux")  # tar's one operating mode per call: append, create, diff, append files, list, update, extract
_TAR_LONG_MODES = {"--extract": "x", "--get": "x", "--create": "c", "--append": "r", "--update": "u", "--list": "t", "--diff": "d", "--compare": "d", "--concatenate": "A", "--catenate": "A"}
_TAR_ARG_LETTERS = frozenset("fCTXbLKNVgH")  # short options that take the next word as their argument (M, R and s take none; I and F run a program and are refused above)
# Long options an extract may carry, and that cannot run a program. Anything else (--to-command, --use-compress-program, --checkpoint-action, --info-script, --new-volume-script,
# --rsh-command, --rmt-command, and any option this list does not know) leaves tar a reader, as before 3 Dec 2026.
_TAR_VALUE_LONG = frozenset(("--file", "--directory", "--files-from", "--exclude-from", "--transform", "--xform", "--exclude", "--strip-components", "--owner", "--group", "--mode",
                             "--index-file", "--label", "--one-top-level", "--warning", "--occurrence", "--newer-mtime", "--format", "--blocking-factor", "--volno-file"))
_TAR_PLAIN_LONG = frozenset(("--verbose", "--gzip", "--gunzip", "--ungzip", "--bzip2", "--xz", "--zstd", "--lzma", "--lzop", "--compress", "--uncompress", "--auto-compress",
                             "--keep-old-files", "--skip-old-files", "--overwrite", "--overwrite-dir", "--no-overwrite-dir", "--no-same-owner", "--same-owner", "--same-permissions",
                             "--preserve-permissions", "--no-same-permissions", "--numeric-owner", "--wildcards", "--no-wildcards", "--wildcards-match-slash", "--no-wildcards-match-slash",
                             "--anchored", "--no-anchored", "--ignore-case", "--no-ignore-case", "--totals", "--keep-newer-files", "--keep-directory-symlink", "--touch", "--no-recursion",
                             "--recursion", "--sparse", "--delay-directory-restore", "--no-delay-directory-restore", "--unlink-first", "--recursive-unlink", "--null", "--no-null",
                             "--show-omitted-dirs", "--same-order", "--preserve-order", "--ignore-zeros", "--read-full-records", "--no-auto-compress", "--absolute-names", "--no-selinux",
                             "--no-xattrs", "--xattrs", "--acls", "--no-acls", "--quiet", "--exclude-vcs", "--exclude-backups", "--exclude-caches", "--ignore-failed-read",
                             "--extract", "--get"))
_TAR_PATH_LETTERS = frozenset("fCTX")  # of those, the ones whose value is a file or a folder: archive, -C folder, name lists
_TAR_PATH_LONG = ("--file", "--directory", "--files-from", "--exclude-from")


def _tar_only_extracts(rest, vals=None):
    """3 Dec 2026 (the lanewatch-flake lane's refusal 4: `git archive HEAD global .github | tar -x -C $S/orig`): True when the options right after `tar` make it extract
    and nothing else. An extract reads only the archive it is given (stdin or the -f file) and writes under -C; it never reads a folder's content, so it is not a search of any
    root. The options are read from the words straight after tar, up to its first operand: a bundle of letters (-xf, -xzvf, or old style xzf) or a long option (--extract, --get);
    one letter of Acdrtu next to the x, an option word it cannot read, or no mode at all gives False, which keeps tar a search as before. Writing into a guarded folder is a
    different check (tar is in _WRITERS). `vals`, when given, is filled with the words those options took as their values (-C DIR, -f FILE): the caller still refuses an extract
    whose value is the no-AI list or a folder above it, as it did when every tar was a search."""
    modes = set()
    got = []
    k = 0
    while k < len(rest):
        w = rest[k]
        if w.startswith("--"):
            name = w.split("=", 1)[0]
            if name in _TAR_LONG_MODES:
                modes.add(_TAR_LONG_MODES[name])
            elif name in _TAR_VALUE_LONG:
                path_value = name in _TAR_PATH_LONG  # --strip-components=1 and the like carry no path
                if "=" in w:
                    got.extend([w.split("=", 1)[1]] if path_value else [])
                else:
                    k += 1  # the next word is this option's value
                    got.extend(rest[k:k + 1] if path_value else [])
            elif name not in _TAR_PLAIN_LONG:
                return False  # a long option not on the two lists may run a program (--checkpoint-action=exec=.., --info-script, --rsh-command): tar stays a reader
        elif w.startswith("-") and len(w) > 1:
            letters = w[1:]
            if not letters.isalpha() or "I" in letters or "F" in letters:
                return False  # -I PROGRAM (compress program) and -F SCRIPT (info script) run what they are given
            for pos, ch in enumerate(letters):
                if ch in _TAR_MODES:
                    modes.add(ch)
                if ch in _TAR_ARG_LETTERS:
                    if pos == len(letters) - 1:
                        k += 1  # -xf FILE, -C DIR: the value is the next word
                        got.extend(rest[k:k + 1] if ch in _TAR_PATH_LETTERS else [])
                    elif ch in _TAR_PATH_LETTERS:
                        got.append(letters[pos + 1:])  # -Cdir: the rest of the bundle is this option's value
                    break
        elif k == 0 and w.isalpha():
            # old style: `tar xzf a.tar` (letters without a dash, as the first word); an f or C in it takes the words after, in order
            if "I" in w or "F" in w:
                return False  # tar xIf PROG a.tar: the same program-running letters as the dash branch above
            for ch in w:
                if ch in _TAR_MODES:
                    modes.add(ch)
            arg_letters = [ch for ch in w if ch in _TAR_ARG_LETTERS]
            got.extend(v for ch, v in zip(arg_letters, rest[k + 1:]) if ch in _TAR_PATH_LETTERS)
            k += len(arg_letters)
        else:
            break
        k += 1
    # GNU tar also reads options that stand after its first operand (`tar -x member --to-command='rg . DIR'`): look at the rest of this command, up to its end, for the ones that run a program
    for w in rest[k:]:
        if re.search(r"--(?:to-command|use-compress-program|checkpoint-action|info-script|new-volume-script|rsh-command|rmt-command)", w) or re.fullmatch(r"-[A-Za-z]*[IF][A-Za-z]*", w):
            return False
        # GNU tar takes any unique start of a long option (--to-com, --use-compress), so a word after the operand that is not on the known-safe lists keeps tar a reader; and a
        # short bundle with an I or F in it (-xIprog, -F/bin/sh) runs a program however the rest of the word is spelled
        # A -C DIR, -f FILE, -T or -X after the operand (and the long spellings of those) names a folder or file the value check above never sees (GNU tar applies -C in order to the
        # members after it), so a word like that after the operand keeps tar a reader (blind review of 3ef6c53).
        if w.startswith("--"):
            name = w.split("=", 1)[0]
            if len(w) > 2 and (name in _TAR_PATH_LONG or (name not in _TAR_LONG_MODES and name not in _TAR_VALUE_LONG and name not in _TAR_PLAIN_LONG)):
                return False
        elif w.startswith("-") and re.match(r"-[A-Za-z]*[IFCfTX]", w):
            return False
        if any(c in w for c in ";&|\n"):
            break
    if modes != {"x"}:
        return False
    if vals is not None:
        vals.extend(got)
    return True


def _tar_extract_values(words):
    """The values (-C DIR, -f FILE) of every extract-only tar in one command's words; reads_content_recursively no longer counts those tars as searches."""
    out = []
    for i, w in enumerate(words):
        if os.path.basename(w) == "tar":
            _tar_only_extracts(words[i + 1:], out)
    return out


def reads_content_recursively(words, tar_exempt=True):
    """True for a shell command that reads or copies the CONTENT of every file under the folders it is given (a name-only listing such
    as `find -name`, `tree` or `du` is not one). tar_exempt=False (the text names TAR_OPTIONS, which GNU tar puts in front of its own options, so
    `TAR_OPTIONS=--to-command=... tar -xf a` runs a program) keeps every tar a search."""
    for i, w in enumerate(words):
        base = os.path.basename(w)
        rest = words[i + 1:]
        if tar_exempt and base == "tar" and _tar_only_extracts(rest):
            continue
        if base in ("rg", "ag", "ack", "tar", "zip", "rsync", "scp"):
            return True
        if base in ("find", "fd", "fdfind") and any(x in ("-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fls", "-x", "--exec", "-X", "--exec-batch") for x in rest):
            return True
        if base in _GREPS or base in ("cp", "mv") or base == "git":
            if _is_recursive(words[i:i + 1] + rest) and (base != "git" or _git_runs_grep(rest)):
                return True
    return False


def _strings(value, depth=0):
    """Every string inside a tool's input, however deeply nested (an MCP tool's arguments have no fixed shape)."""
    if depth > 6:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v, depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v, depth + 1)


_SUBAGENT_TOOLS = ("Agent", "Task")


def _tar_options_possible(command):
    """True when the text may set TAR_OPTIONS for a tar in it (GNU tar reads that variable in front of its own options, so `TAR_OPTIONS=--to-command=... tar -xf a`
    runs a program). Fail closed: the name is looked for with the quotes, backslashes, $ and braces taken out (TAR_O''PTIONS, TAR\\_OPTIONS), and anything but a
    plain text of known-safe programs counts (see the allowlist below). Automated and second to fifth blind review of 785b66a, 7b4299e, aed9da0 and 4cd7e6a."""
    squashed = re.sub(r"[\\'\"${}]", "", command)
    if "TAR_OPTIONS" in squashed:
        return True
    # An allowlist, not a list of spellings (five blind reviews and the automated security review each found one more way to set the variable: a sourced file, a
    # startup file, a name built by printf and xargs, a value read into a variable). The exemption holds only when the whole text is plain, so no name can be
    # built or carried at run time: (1) every character is a letter, digit, space, newline, one of `_ . / = , : + @ % ^ - < >` or a command separator `; & |`
    # (no quote, backslash, `$`, backtick, brace, parenthesis, glob, tilde or `!`, so nothing expands or hides a word); (2) the first word of every command
    # segment is a program from _TAR_SAFE_WORDS, none of which can pass an environment variable to another program or source a file (no env, xargs, sh, bash,
    # export, eval, source, `.`, read, command, exec, nohup, sudo or find -exec). A word with `=` first is an assignment and so is not on the list.
    text = re.sub(r"\d*>&\d+", " ", command)  # 2>&1
    if re.search(r"[^A-Za-z0-9 \t\n_./=,:+@%^<>;&|-]", text):
        return True
    for segment in re.split(r"[;&|\n]+", text):
        words = segment.split()
        if words and words[0] not in _TAR_SAFE_WORDS:
            return True
    return False


_TAR_SAFE_WORDS = frozenset(("tar", "git", "cd", "mkdir", "ls", "pwd", "true", "false", "echo", "cat", "head", "tail", "wc", "cp", "mv", "rm", "touch", "gzip", "gunzip",
                             "sha256sum", "md5sum", "diff", "cmp", "stat", "file", "test", "sort", "uniq", "cut", "grep", "rg"))


def evaluate(payload, paths=None):
    """The hook's decision for one tool call. -> None to allow, else (tool, entry, message) to deny. `entry` is "entry N" (the list
    position), never the listed path: the refusal reaches a model's context and the log is a file a model could open."""
    paths = paths or load_paths()
    if not paths.on:  # no list at all: the wall is off. A list with no entries is still a wall, and still guards its own files.
        return None
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    if not isinstance(ti, dict):
        ti = {}
    cwd = payload.get("cwd") or os.getcwd()

    if paths.status == "bad":
        return (tool, UNREADABLE, "no-ai wall: the no-AI path list exists but cannot be read (%s), so every tool is refused until it is fixed outside the model." % paths.reason)

    def label(entry):
        n = paths.index_of(entry)
        return "entry %d" % n if n else "entry ?"

    # The session's own folder comes first and covers EVERY tool, MCP and unknown ones included.
    hit = paths.match(cwd, "/")
    if hit:
        return (tool, label(hit), "no-ai wall: this session's working folder is on the no-AI list (%s). Start a clean room instead: lane.sh --clean-room <scratch-folder> ..." % label(hit))

    def deny_path(entry):
        return (tool, label(entry), "no-ai wall: that path is on the no-AI list (%s) and may not be opened, searched or changed in this session. If the task needs it, work from a clean room (lane.sh --clean-room) and leave that folder out of the prompt." % label(entry))

    def deny_root(entry):
        return (tool, label(entry), "no-ai wall: this search would walk into a folder on the no-AI list (%s). Narrow the search root so it leaves that folder out." % label(entry))

    def deny_protected():
        return (tool, "protected file", "no-ai wall: the no-AI list, the wall's own folder (~/.claude/no-ai-wall) and the settings files cannot be changed from a session. Edit them outside the model.")

    def deny_list_search():
        return (tool, "protected file", "no-ai wall: the no-AI list is private config and this search would read it. Narrow the search root to the folder you need.")

    def reads_list(root):
        return _reaches(root, cwd, [paths_file()])

    def is_guarded(path):
        return _is_protected(path, cwd, protected_files()) or _is_guarded_config(path, cwd)

    def check_pattern(pat, root):
        start = pattern_start(pat, root, cwd)
        if start is None:
            return (tool, "pattern", "no-ai wall: this pattern climbs out of its folder after a wildcard, so it cannot be checked and is refused. Name the folder first.")
        h = paths.match(start, cwd)
        if h:
            return deny_path(h)
        h = paths.contains(start, cwd)
        if h:
            return deny_root(h)
        if reads_list(start):
            return deny_list_search()
        return None

    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        p = ti.get("file_path") or ti.get("notebook_path")
        if p:
            h = paths.match(str(p), cwd)
            if h:
                return deny_path(h)
            if tool in _WRITE_TOOLS and is_guarded(str(p)):
                return deny_protected()
            if tool == "Read" and _is_protected(str(p), cwd, [paths_file()]):
                return deny_protected()
        return None
    if tool in ("Grep", "Glob"):
        root = str(ti.get("path") or cwd)
        h = paths.match(root, cwd)
        if h:
            return deny_path(h)
        h = paths.contains(root, cwd)
        if h:
            return deny_root(h)
        if reads_list(root):  # the list is private config: a search rooted on it, or on a folder above it, would read it
            return deny_list_search()
        base = expand(root, cwd)
        for pat in (ti.get("pattern") if tool == "Glob" else None, ti.get("glob")):
            if pat:
                r = check_pattern(str(pat), base)
                if r:
                    return r
        return None
    if tool == "Bash":
        raw = _blank_search_patterns(_fold_message_heredocs(str(ti.get("command") or "")))

        def texts_of(source):
            # `W=/dir; cd $W` read as `cd /dir`, so a relative path after it can be placed. Read twice: once leaving a ( .. ) or backtick statement as written (a subshell may
            # reassign a name), once with the parent's values written into it (`W=<wall>; (echo x > $W/f)`); a call refused in either reading is refused.
            resolved = [_resolve_vars(source)]
            resolved.extend(x for x in (_resolve_vars(source, in_groups=True),) if x not in resolved)
            # Every text the shell may run (issue 187): as written, with `${HOME:0}` and its kind read as `$HOME` and as their operand, and each of those
            # with its brace words written out (the shell makes two paths of `{a,b}`). A brace list cut short or left unexpanded is refused, never judged part by part.
            found = []
            for command in resolved:
                for variant in _home_variants(command):
                    written, whole = _brace_expanded(variant)
                    if not whole:
                        return None
                    found.extend(x for x in (variant, written) if x and x not in found)
            return found

        texts = texts_of(raw)
        if texts is None:
            return deny_protected()
        # A plain `for NAME in a b c; do ..; done` is written out once per word for the WRITE check alone: a copy into the lane's own folder (`cp $N/*.wav $L/renders/$N/`)
        # names a destination the loop variable fills in, and a loop writing into the wall's folder was allowed (1 Dec 2026). Every other check reads the loop as written,
        # so a loop still keeps a listing's words counting (case 17) and a `cd $d` inside it still fails closed. Where the loop was written out, that text is read for
        # writes in place of the loop's own.
        unrolled = _unroll_for_loops(raw)
        write_texts = None
        if unrolled != raw:
            write_texts = texts_of(unrolled)
            if write_texts is None:
                return deny_protected()
            if any(bash_writes_guarded(command, cwd) for command in write_texts):
                return deny_protected()
        for command in texts:
            r = bash_hits(command, cwd, paths)
            if r:
                return deny_root(r[0]) if r[1] == "root" else deny_path(r[0])
            listing = _read_only_listing(command)
            # A message handed to git commit, gh or lane.sh --send is text, not a path (a note to a lane that says where to copy a file names the wall's folder and touches nothing).
            unread = _quoted_text_as_text(command, messages_only=True)
            if any(_is_protected(t, cwd, protected_files()) for t in _command_tokens(unread, cwd)) and not listing:
                return deny_protected()
            if write_texts is None and bash_writes_guarded(command, cwd):
                return deny_protected()
            hit, visited = _list_read_by_relative_name(unread, cwd, protected_files()) if not listing else (False, set())
            if hit:  # the list read by a relative name after a `cd` or from its own folder (issue 187)
                return deny_protected()
            # `grep -r`, `rg`, `tar` and the like over the list's folder or one above it. Read from `unread`: a search phrase and a bare `~`
            # inside the message handed to git commit, gh or lane.sh --send is text, and nothing runs it (issue 345).
            # The body of a heredoc fed to a plain `python3 [-I] [-]` is that program's text, not a command line (issue 363): `tar -x -C $L/w/h`
            # in one of its strings is not a search. bash_hits above already reads what such a program starts (_code_commands) and the roots it names.
            # That list of ways to start a program is best effort, not a proof: os.__dict__['sys'+'tem'], vars(os) and exec(var) get through it.
            unread = _strip_heredocs(unread, python_only=True, plain_data=True)
            groups = _command_word_groups(unread)
            # Automated review of 785b66a: the name is looked for with the quotes, backslashes and $ { } taken out (TAR_O''PTIONS=...), and a name built at run time
            # (export $a$b=..., eval) counts as TAR_OPTIONS, so a tar there stays a search.
            if any(reads_content_recursively(g, tar_exempt=not _tar_options_possible(command)) for g in groups):
                roots = (_command_tokens(unread, cwd) or [cwd]) + sorted(visited - {cwd})
                if any(reads_list(t) for t in roots):
                    return deny_list_search()
            # An extract-only `tar` is not a search, but the folder it is told to write into (-C) or the archive it reads (-f) is still refused when it is the list or a folder above it.
            if any(reads_list(v) for g in groups for v in _tar_extract_values(g) if v):
                return deny_list_search()
        return None

    # An MCP tool or any tool this module does not know: its arguments could name a listed path in any field, so every string
    # in them is read as a path or as text that names one. A subagent prompt (Agent, Task) is judged by what the subagent does, not by
    # the words in it: its own tool calls pass through this same hook, so a prompt that only mentions a protected file is not refused.
    # It still may not name a listed path (that text goes to the vendor model).
    is_subagent = tool in _SUBAGENT_TOOLS
    for text in _strings(ti):
        pieces = [text] + [t.strip("'\"`,;:()[]{}<>") for t in text[:20000].split()[:400]]  # a sentence naming a relative path; capped
        for piece in pieces:
            if not _path_shaped(piece):
                continue
            h = paths.match(piece, cwd)  # a relative one is joined with the session folder, as the shell tools do
            if h:
                return deny_path(h)
            if not is_subagent and is_guarded(piece):
                return deny_protected()
        h = text_names_listed_path(text, paths)
        if h:
            return deny_path(h)
        if not is_subagent and any(is_guarded(t) for t in text_paths(text)):
            return deny_protected()
    return None


# ---- command line ----------------------------------------------------------------------------------------------------

def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    pl = load_paths()
    if cmd == "status":
        print("paths: %s%s" % (pl.status, ", %d entries" % len(pl.entries) if pl.status == "ok" else (" (%s)" % pl.reason if pl.reason else "")))
        return 0
    if cmd == "check-path":
        cwd = None
        if rest[:1] == ["--cwd"]:
            cwd, rest = rest[1], rest[2:]
        if not pl.on:
            warn_missing("paths", paths_file())
            return 0
        for p in rest:
            hit = pl.match(p, cwd)
            if hit:
                if hit == UNREADABLE:
                    sys.stderr.write("no-ai wall: the path list is unreadable (%s); everything is refused until it is fixed\n" % pl.reason)
                else:
                    sys.stderr.write("no-ai wall: %s is on the no-AI list (entry %d)\n" % (p, pl.index_of(hit)))
                return 3
        return 0
    if cmd == "check-text":
        if not pl.on:
            warn_missing("paths", paths_file())
            return 0
        try:
            text = open(rest[0], encoding="utf-8", errors="replace").read()
        except OSError:
            sys.stderr.write("no-ai wall: cannot read %s\n" % rest[0])
            return 3
        hit = text_names_listed_path(text, pl)
        if hit:
            sys.stderr.write("no-ai wall: the prompt names a path on the no-AI list (entry %d)\n" % pl.index_of(hit) if hit != UNREADABLE else "no-ai wall: the path list is unreadable\n")
            return 3
        return 0
    sys.stderr.write("unknown command: %s\n" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

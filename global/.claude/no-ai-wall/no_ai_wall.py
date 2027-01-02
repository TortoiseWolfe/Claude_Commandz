#!/usr/bin/env python3
"""The no-AI wall's hook check: layer 3 of three (review of 6 Dec 2026, point 8; Jonathan's "yes" the same day).

The co-op's rule (4 Nov 2026): members' personal data goes only to a model we run. One private list of paths says which data:

  ~/.config/afa/no-ai-paths.txt     one path or glob per line. `*` stays inside one path segment, `**` crosses segments,
                                    `?` is one character, `~/` is the home folder. A match covers everything under it.
                                    Blank lines and lines starting with # are ignored.

Three layers keep it, each with one job:
  1. contents, by the kernel: install_wall_lock.py writes root-owned managed settings with the Bash sandbox on and every listed path in
     sandbox.filesystem.denyRead, plus Read and Edit deny rules for the file tools. No command shape gets a listed file's bytes out of Bash.
  2. tamper, by the kernel: the wall's files, the managed settings and the root copy of the list are root-owned.
  3. this module: early, plain refusals for the cases a person would name, and the tools the sandbox does not cover. It refuses only:
       W1  a working folder on the list                     W5  a docker mount or build folder that holds a listed path
       W2  a file tool on a listed path                     W6  an MCP or other tool argument naming a listed path
       W3  a Grep whose walk reaches a listed folder        W0  the list exists but cannot be read
       W4  a Bash word that resolves to a listed path       W9  the check itself crashed (no-ai-wall-guard.py)
     It never refuses a mention of the wall, the list or settings, a command it cannot parse, a cd it cannot follow, a variable it does
     not know, a names-only listing (ls, du, stat, find without -exec), or a read of the wall's source. Those go to the kernel.
     Until the kernel lock is installed (kernel_locked() is False) two more rules stand in for it, and step aside by themselves after:
       W7  a recursive search or pack (grep -r, rg, tar, zip -r, rsync, cp -r) whose root holds a listed folder
       W8  a write, move or delete of the wall's folder, the list or a home settings file
           (also a sed script's w file, its e command, or a script read from stdin; a script's r file is judged as W4)
Each refusal names its rule id and the word that matched, and the list position ("entry N"), never the listed path.
One log line per refusal: time, tool, "<rule> entry N", command shape (program names from a fixed set, flags, operand classes).

Where the list is read from: the root copy /etc/claude-code/afa-no-ai-paths.txt when it exists (the installer writes it; a session can't
move it). When that copy is root-only (the "private names" install), the hook reads the Read deny rules of the managed settings instead.
With no root copy, the user's list (NO_AI_PATHS_FILE for tests). A missing list means the wall is off (one warning line per run). A list
that exists but cannot be read fails closed.

Command line (used by no_ai_wall.sh and lane.sh):
  no_ai_wall.py status                       counts only, and whether the kernel lock is on
  no_ai_wall.py check-path [--cwd D] P...    exit 0 = none listed, 3 = one is listed (or the list is unreadable)
  no_ai_wall.py check-text FILE              exit 3 when the text names a listed path
  no_ai_wall.py shapes                       counts of refusals by rule, tool and shape (no text, no paths)
Environment overrides (tests): NO_AI_PATHS_FILE (only when no root copy exists), NO_AI_REFUSAL_LOG.
"""
import datetime
import glob as _glob
import hashlib
import json
import os
import re
import shlex
import stat
import sys

UNREADABLE = "(unreadable no-AI list)"
GLOB_CHARS = set("*?[")
WALL_FOLDER = "no-ai-wall"
_WALL_FILES = ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "secret_resolve.py", "wall_cleanup.py")
# Fixed places a session cannot move (nothing here reads the environment). Tests set the module attributes.
LOCKED_DIR = "/usr/local/lib/afa-wall"
MANAGED_SETTINGS = "/etc/claude-code/managed-settings.json"
ROOT_LIST = "/etc/claude-code/afa-no-ai-paths.txt"
ROOT_COUNTS = "/etc/claude-code/afa-no-ai-counts-only.txt"
LOCK_OWNER_UID = 0
LOCK_TRUST_ROOT = "/"
_warned = set()
_lock_cache = {}


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def user_list():
    return os.environ.get("NO_AI_PATHS_FILE") or os.path.join(home(), ".config", "afa", "no-ai-paths.txt")


def paths_file():
    return ROOT_LIST if os.path.lexists(ROOT_LIST) else user_list()


def refusal_log():
    return os.environ.get("NO_AI_REFUSAL_LOG") or os.path.join(home(), ".claude", "state", "no-ai-refusals.log")


def wall_dir():
    return LOCKED_DIR if os.path.isdir(LOCKED_DIR) else os.path.join(home(), ".claude", WALL_FOLDER)


def warn_missing(which, path, stream=None):
    """One warning line per run for a missing list. The file's name is not private, only its contents."""
    if which in _warned or os.environ.get("NO_AI_QUIET"):
        return
    _warned.add(which)
    (stream or sys.stderr).write("no-ai wall: %s is missing, so the wall is off for it\n" % path)


# ---- the kernel lock: is layer 1 in force? ----------------------------------------------------------------------------

def _owner_only(path, want_dir=False, want_file=False):
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or st.st_uid != LOCK_OWNER_UID or st.st_mode & 0o022:
        return False
    return not (want_dir and not stat.S_ISDIR(st.st_mode)) and not (want_file and not stat.S_ISREG(st.st_mode))


def _chain_locked(path):
    """path and every folder above it, up to LOCK_TRUST_ROOT, owned by LOCK_OWNER_UID with no group or other write, no symlink."""
    p, top = os.path.abspath(path), os.path.abspath(LOCK_TRUST_ROOT)
    if os.path.realpath(p) != p:
        return False
    while True:
        if not _owner_only(p, want_dir=True):
            return False
        if p == top or os.path.dirname(p) == p:
            return True
        p = os.path.dirname(p)


def managed():
    """The managed settings as a dict when the file is owner-only in an owner-only chain, else None."""
    try:
        if not (_chain_locked(os.path.dirname(MANAGED_SETTINGS)) and _owner_only(MANAGED_SETTINGS, want_file=True)):
            return None
        with open(MANAGED_SETTINGS, encoding="utf-8") as fh:
            cfg = json.load(fh)
        return cfg if isinstance(cfg, dict) else None
    except (OSError, ValueError):
        return None


def home_tamper_places():
    """The session-owned files W8 stands guard over until the kernel does: the wall's home folder, the list and the two home settings files."""
    h = home()
    return [os.path.join(h, ".claude", WALL_FOLDER), os.path.join(h, ".config", "afa", "no-ai-paths.txt"),
            os.path.join(h, ".config", "afa", "no-ai-counts-only.txt"), os.path.join(h, ".claude", "settings.json"), os.path.join(h, ".claude", "settings.local.json")]


def kernel_locked():
    """True only with proof that layers 1 and 2 hold: the managed settings (owner-only, in an owner-only chain) turn the Bash sandbox on with no
    way out (enabled, failIfUnavailable, no unsandboxed retry, filesystem on, a denyRead list), the wall's lib folder is owner-only, and every
    place W8 guards is in sandbox.filesystem.denyWrite and has an Edit deny rule. Any doubt gives False and W7 and W8 stay on."""
    key = (MANAGED_SETTINGS, home())
    if key not in _lock_cache:
        cfg = managed() or {}
        sb = cfg.get("sandbox") if isinstance(cfg.get("sandbox"), dict) else {}
        fs = sb.get("filesystem") if isinstance(sb.get("filesystem"), dict) else {}
        perms = cfg.get("permissions") if isinstance(cfg.get("permissions"), dict) else {}
        deny = [r for r in perms.get("deny") or [] if isinstance(r, str)]
        dw = [p for p in fs.get("denyWrite") or [] if isinstance(p, str)] if isinstance(fs.get("denyWrite"), list) else []
        covered = all(p in dw and ("Edit(/%s)" % p in deny or "Edit(/%s/**)" % p in deny) for p in home_tamper_places())
        # every entry of the list the wall reads now must be in denyRead: a line added after the install leaves W7 and W8 on until it is re-run
        dr = [p for p in fs.get("denyRead") or [] if isinstance(p, str)] if isinstance(fs.get("denyRead"), list) else []
        pl = load_paths()
        covered = covered and pl.status == "ok" and all(v in dr for e in pl.entries for v in e.variants)
        try:
            lib = os.path.isdir(LOCKED_DIR) and _chain_locked(LOCKED_DIR)
        except OSError:
            lib = False
        _lock_cache[key] = bool(sb.get("enabled") is True and sb.get("failIfUnavailable") is True and sb.get("allowUnsandboxedCommands") is False
                                and fs.get("disabled") is not True and isinstance(fs.get("denyRead"), list) and fs.get("denyRead") and covered and lib)
    return _lock_cache[key]


# ---- the list ---------------------------------------------------------------------------------------------------------

_HOME_VAR = re.compile(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])")


def expand(path, base=None):
    """~ and $HOME expanded, made absolute against base (default: the current folder), dots collapsed. No symlink resolution."""
    p = _HOME_VAR.sub(lambda m: home(), path.strip())
    if p == "~" or p.startswith("~/"):
        p = home() + p[1:]
    if "$" in p:
        p = os.path.expandvars(p)
    if not os.path.isabs(p):
        p = os.path.join(base or os.getcwd(), p)
    p = os.path.normpath(p)
    return "/" + p.lstrip("/") if p.startswith("//") else p


def _segment_regex(seg):
    out, i = [], 0
    while i < len(seg):
        if seg[i:i + 2] == "**":
            out.append(".*")
            i += 2
            continue
        out.append({"*": "[^/]*", "?": "[^/]"}.get(seg[i], re.escape(seg[i])))
        i += 1
    return "".join(out)


def _is_mnt(path):
    return path[:5].lower() == "/mnt/"


def _flags(pattern):
    """Windows drives under /mnt/ ignore case (drvfs)."""
    return re.DOTALL | (re.IGNORECASE if _is_mnt(pattern) else 0)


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
    rest = segs[1 + len(lit):]
    return os.path.normpath(os.path.realpath("/" + "/".join(lit)) + ("/" + "/".join(rest) if rest else ""))


class Entry:
    def __init__(self, raw):
        self.raw = raw
        self.pattern = expand(raw, "/")
        self.variants = [self.pattern]
        res = _resolved_pattern(self.pattern)
        if res != self.pattern:
            self.variants.append(res)
        self.regexes = [re.compile(r"/" + "/".join(_segment_regex(s) for s in v.split("/") if s) + r"(?:/.*)?\Z", _flags(v))
                        for v in self.variants]
        self.segre = [[re.compile(_segment_regex(s), _flags(v)) for s in v.split("/") if s] for v in self.variants]

    def covers(self, path):
        return any(rx.match(path) for rx in self.regexes)

    def inside(self, root):
        """True when this entry lies at or below root."""
        rs = [s for s in root.split("/") if s]
        return any(len(rs) <= len(sv) and all(sv[i].fullmatch(rs[i]) for i in range(len(rs))) for sv in self.segre)


class PathList:
    def __init__(self, entries=(), status="ok", reason="", source="user"):
        self.entries, self.status, self.reason, self.source = list(entries), status, reason, source

    @property
    def on(self):
        return self.status != "missing"

    def _candidates(self, path, cwd=None):
        p = expand(path, cwd)
        try:
            r = os.path.realpath(p)
        except (OSError, ValueError):
            r = p
        return [p] if r == p else [p, r]

    def match(self, path, cwd=None):
        """The listed entry (as written) that covers path, UNREADABLE when the list is unreadable, else None."""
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
        """The listed entry at or under root (a walk from root would reach it), else None."""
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
        return next((i for i, e in enumerate(self.entries, 1) if e.raw == raw), 0)


def _read(path):
    """-> (text, status): ok, missing, or bad (exists but is not a readable regular UTF-8 file)."""
    try:
        if not os.path.lexists(path):
            return "", "missing"
        if not os.path.isfile(path):
            return "", "bad"
        with open(path, "rb") as fh:
            raw = fh.read()
        return ("", "bad") if b"\0" in raw else (raw.decode("utf-8"), "ok")
    except (OSError, UnicodeDecodeError):
        return "", "bad"


def _parse(lines, source):
    entries = []
    for n, line in enumerate(lines, 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if any(ord(ch) < 32 for ch in s) or not (s.startswith("/") or s == "~" or s.startswith("~/") or s.startswith("$HOME/")):
            return PathList(status="bad", reason="line %d is not an absolute or ~/ path" % n, source=source)
        try:
            entries.append(Entry(s))
        except re.error:
            return PathList(status="bad", reason="line %d does not parse" % n, source=source)
    return PathList(entries, source=source)


def _managed_entries():
    """The paths of the managed Read deny rules ("Read(//abs/path/**)"): the list as the installer wrote it, for a root-only copy."""
    cfg = managed()
    if cfg is None:
        return None
    perms = cfg.get("permissions") if isinstance(cfg.get("permissions"), dict) else {}
    out = []
    for rule in perms.get("deny") or []:
        m = re.fullmatch(r"Read\(/(/.+?)(?:/\*\*)?\)", rule) if isinstance(rule, str) else None
        if m and m.group(1) not in out:
            out.append(m.group(1))
    return out


def load_paths(path=None):
    if path is None and os.path.lexists(ROOT_LIST):
        try:
            mine = _owner_only(ROOT_LIST, want_file=True)
        except OSError:
            mine = False
        if not mine:
            return PathList(status="bad", reason="the root copy of the list is not owned by root", source="root")
        if os.access(ROOT_LIST, os.R_OK):
            text, st = _read(ROOT_LIST)
            return _parse(text.splitlines(), "root") if st == "ok" else PathList(status="bad", reason="root copy is %s" % st, source="root")
        ents = _managed_entries()
        if ents is None:
            return PathList(status="bad", reason="the root copy is private and the managed settings cannot be read", source="managed")
        return _parse(ents, "managed")
    path = path or user_list()
    text, st = _read(path)
    return _parse(text.splitlines(), "user") if st == "ok" else PathList(status=st, reason="file is %s" % st)


def wall_on():
    return load_paths().on


# ---- vetted counts-only scripts ---------------------------------------------------------------------------------------
# A script that moves member data between machines but prints only counts, yes/no results and exit codes may be given its data folder
# (--out, --in) even when that folder is on the list: no model reads what the script writes there. The registry is private (it names the
# script's folder) and a person installs it, like the list: with the root copy of the list present, only the root-owned
# /etc/claude-code/afa-no-ai-counts-only.txt counts; otherwise ~/.config/afa/no-ai-counts-only.txt (NO_AI_COUNTS_FILE for tests).
# One line per script:  <script path>  <sha256 of the file>  <subcommand>=<flag>[,<flag>] ...   (blank lines and # lines ignored).
# The hash covers the entry file only, and -I does not stop a script adding its own folder to sys.path, so a registered script is also
# refused unless _stdlib_only (below) finds its source imports only the standard library and never touches sys.path (issue 557).
# No file, a bad file or a bad line means no exception at all. Nothing else is excused: the script's other operands, every other program
# and every other way to the folder (cat, grep, cp, Read, a docker mount, a redirect, a pipe) stay refused.
def counts_file():
    if os.path.lexists(ROOT_LIST):
        return ROOT_COUNTS
    return os.environ.get("NO_AI_COUNTS_FILE") or os.path.join(home(), ".config", "afa", "no-ai-counts-only.txt")


def load_counts():
    """-> [(script path, sha256, {subcommand: (flag, ...)})], or [] when there is no usable registry."""
    path = counts_file()
    if path == ROOT_COUNTS:
        try:
            if not _owner_only(path, want_file=True):
                return []
        except OSError:
            return []
    text, st = _read(path)
    if st != "ok":
        return []
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        cols = s.split()
        if len(cols) < 3 or not re.fullmatch(r"[0-9a-f]{64}", cols[1]) or not (cols[0].startswith("/") or cols[0].startswith("~/")):
            return []
        subs = {}
        for c in cols[2:]:
            name, eq, flags = c.partition("=")
            fl = tuple(f for f in flags.split(",") if f)
            if not eq or not re.fullmatch(r"[a-z][a-z0-9-]*", name) or not fl or not all(re.fullmatch(r"--[a-z][a-z-]*", f) for f in fl):
                return []
            subs[name] = fl
        rows.append((os.path.normpath(home() + cols[0][1:] if cols[0].startswith("~/") else cols[0]), cols[1], subs))
    return rows


INTERPRETERS = ("/usr/bin/python3", "/usr/local/bin/python3", "/bin/python3")


def _root_safe(path):
    """True when path and its folder are owned by root and not writable by group or others (no interpreter planted by a session)."""
    try:
        return all(st.st_uid == 0 and not st.st_mode & 0o022 for st in (os.stat(path), os.stat(os.path.dirname(path))))
    except OSError:
        return False


def _sha256(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


LOADERS = {"importlib", "runpy", "imp", "pkgutil", "zipimport", "zipapp", "builtins", "site", "ctypes", "marshal", "types", "code", "codeop", "operator", "pickle", "shelve"}


def _stdlib_only(path):
    # Standard-library imports only, sys.path and friends untouched (whatever it is reached through), no __import__ / exec / eval / compile / getattr (issue 557: -I keeps the script's folder
    # off sys.path but a script can add it back and import an unhashed sibling). A source screen for that pattern, not a sandbox.
    import ast
    names = getattr(sys, "stdlib_module_names", None)
    try:
        with open(path, "rb") as fh:
            tree = ast.parse(fh.read())
    except (OSError, SyntaxError, ValueError):
        return False
    if not names:
        return False
    bad = lambda top: top not in names or top in LOADERS  # noqa: E731
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            if any(bad(a.name.split(".")[0]) for a in n.names):
                return False
        elif isinstance(n, ast.ImportFrom):
            if n.level or not n.module or bad(n.module.split(".")[0]) or (n.module == "sys" and any(a.name in IMPORT_STATE for a in n.names)):
                return False
        elif isinstance(n, ast.Name) and (n.id in BUILTIN_LOADERS or n.id == "__builtins__"):
            return False
        elif isinstance(n, ast.Attribute) and (n.attr in BUILTIN_LOADERS or n.attr.startswith("__") or n.attr in IMPORT_STATE[1:]
                                               or (n.attr == "path" and not (isinstance(n.value, ast.Name) and n.value.id == "os"))):
            return False  # any base: `x = sys; x.path`, `builtins.exec`; only os.path is a path attribute a script may use
    return True


IMPORT_STATE = ("path", "meta_path", "path_hooks", "path_importer_cache")
BUILTIN_LOADERS = ("__import__", "exec", "eval", "compile", "getattr", "setattr", "vars", "globals")


# ---- paths named in free text (lane prompts, MCP arguments, inline code) ----------------------------------------------

_PATH_IN_TEXT = re.compile(r"""(?<![\w.:-])(?:~|\$HOME|\$\{HOME\})?/[^\s'"`;|&<>()\[\]{},]+""")
_QUOTED = re.compile(r"""(['"])([^'"\n]*?/[^'"\n]*?)\1""")


def text_paths(text):
    return [m.group(0) for m in _PATH_IN_TEXT.finditer(text or "")]


def text_names_listed_path(text, paths):
    """The listed entry that free text names, by a path-looking token or by a literal entry; else None."""
    if paths.status == "bad":
        return UNREADABLE
    for tok in text_paths(text):
        hit = paths.match(tok.rstrip(".:"), "/")
        if hit:
            return hit
    for e in paths.entries:
        for form in {e.raw, e.pattern}:
            if form and not any(ch in GLOB_CHARS for ch in form) and form.rstrip("/") in (text or ""):
                return e.raw
    return None


# ---- a sed script (issue 52) -------------------------------------------------------------------------------------------

def sed_script_actions(text):
    """The file and shell commands a sed script holds: ("r"|"w", file name) for r R w W and the w flag of s///, ("e", "") for an e command or an
    s///e flag. Read command by command, so a letter inside a pattern, a replacement or an appended line is not mistaken for a command."""
    out, i, n = [], 0, len(text)

    def eol(j):
        k = text.find("\n", j)
        return n if k < 0 else k

    def skip_part(j, d):  # past the next unescaped d
        while j < n and text[j] != d:
            j += 2 if text[j] == "\\" else 1
        return j + 1

    while i < n:
        if text[i] in " \t\n;{}":
            i += 1
            continue
        if text[i] == "#":
            i = eol(i)
            continue
        while i < n:  # the address: numbers, $, first~step, +N, a /regex/ or \cregexc with its I and M flags, a comma
            ch = text[i]
            if ch in "0123456789$,+~ \t":
                i += 1
            elif ch in "/\\" and i + 1 < n:
                d = text[i + 1] if ch == "\\" else "/"
                i = skip_part(i + (2 if ch == "\\" else 1), d)
                while i < n and text[i] in "IM":
                    i += 1
            else:
                break
        while i < n and text[i] in " \t!":
            i += 1
        if i >= n:
            break
        c = text[i]
        i += 1
        if c in "sy" and i < n:
            d = text[i]
            i = skip_part(skip_part(i + 1, d), d)
            while c == "s" and i < n and text[i] not in ";\n}#":
                if text[i] == "w":
                    out.append(("w", text[i + 1:eol(i)].strip()))
                    i = eol(i)
                    break
                if text[i] == "e":
                    out.append(("e", ""))
                i += 1
        elif c in "rRwW":
            out.append((c.lower(), text[i:eol(i)].strip()))
            i = eol(i)
        elif c == "e":
            out.append(("e", ""))
            i = eol(i)
        elif c in "aic":  # text to the end of the line, on past a line that ends in a backslash
            while True:
                k = eol(i)
                if k < n and k > i and text[k - 1] == "\\":
                    i = k + 1
                else:
                    i = k
                    break
        elif c == ":" or c in "btT":
            while i < n and text[i] not in ";\n" + ("}" if c != ":" else ""):
                i += 1
        elif c in "lLqQ":
            while i < n and text[i].isdigit():
                i += 1
    return out


def sed_scripts(args):
    """The scripts a sed command line carries: (inline script texts, script file names). -e and -f, --expression and --file (any prefix of
    either, as sed takes them), flags run together (-ne, -nf), else the first operand."""
    texts, files, ops, k = [], [], [], 0
    while k < len(args):
        a = args[k]
        k += 1
        if a == "--":
            ops += args[k:]
            break
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a.partition("=")
            kind = texts if "--expression".startswith(name) and len(name) > 2 else files if "--file".startswith(name) else None
            if "--line-length".startswith(name) and len(name) > 2 and not eq:
                k += 1  # --line-length N: the number is not the script
            if kind is not None:
                if not eq and k < len(args):
                    val, k = args[k], k + 1
                kind.append(val)
        elif a.startswith("-") and a != "-":
            for j, ch in enumerate(a[1:], 1):
                if ch in "efl":
                    val = a[j + 1:]
                    if not val and k < len(args):
                        val, k = args[k], k + 1
                    if ch != "l":
                        (texts if ch == "e" else files).append(val)
                    break
                if ch == "i":
                    break
        else:
            ops.append(a)
    if not texts and not files and ops:
        texts.append(ops[0])
    return texts, files


# ---- reading a shell command ------------------------------------------------------------------------------------------

_OPS = "();<>|&\n"
_HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_ANSI_ESC = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|c.|[0-7]{1,3}|.)", re.S)
_ANSI_ONE = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b", "E": "\x1b"}


def ansi_c(text):
    """What the shell makes of $'...' text: the word reaches here as a $ and the quoted text (anywhere in the word), so the text is read with its escapes made."""
    def one(m):
        g = m.group(1)
        if g[0] in "xuU":
            return chr(min(int(g[1:], 16), 0x10FFFF))
        if g[0] == "c" and len(g) == 2:
            return chr(ord(g[1]) & 31)
        if g[0] in "01234567":
            return chr(int(g, 8) & 255)
        return _ANSI_ONE.get(g, g)
    return _ANSI_ESC.sub(one, text)


_VAR = re.compile(r"\$\{([A-Za-z_]\w*|\d+|[@*#])\}|\$([A-Za-z_]\w*|\d|[@*#])")
NAMES_ONLY = {"ls", "du", "stat", "realpath", "readlink", "basename", "dirname", "test", "[", "[[", "echo", "printf", "cd", "pushd", "mkdir",
              "true", "false", "which", "type", "pwd"}
FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls", "-delete"}
WRAPPERS = {"sudo", "env", "time", "nohup", "nice", "command", "builtin", "exec", "stdbuf", "ionice", "timeout", "xargs", "doas", "chrt", "taskset"}
KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "{", "!"}  # shell words that start a clause; the simple command follows them
SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "fish", "su"}
CODE_FLAGS = {"python": "-c", "node": "-e", "nodejs": "-e", "perl": "-e", "ruby": "-e", "php": "-r", "deno": "eval", "bun": "-e"}
RECURSIVE_ALWAYS = {"rg", "ag", "ack", "ripgrep", "rsync"}
WRITERS = {"rm", "rmdir", "unlink", "shred", "truncate", "touch", "chmod", "chown", "chgrp", "chattr", "ln", "mv", "tee"}


class Unknown(Exception):
    pass


def strip_heredocs(text):
    """Heredoc bodies are data: their lines are dropped before the command is read, never scanned."""
    out, waiting = [], []
    for line in text.split("\n"):
        if waiting:
            word, dash = waiting[0]
            if (line.lstrip("\t") if dash else line) == word:
                waiting.pop(0)
            continue
        out.append(line)
        waiting.extend((m.group(3), bool(m.group(1))) for m in _HEREDOC.finditer(line))
    return "\n".join(out)


_FD_TOUCHING = re.compile(r"(?<![^\s;&|(){}])(\d+|\{\w+\})(?=[<>])")  # a file number or {fd} that touches the operator after it (2>f), as against `shift 2 >f`


def _unmarked(text):
    """-> text with the tokenizer's marks removed, for words joined to be read again."""
    return text.replace("\x00", "").replace("\x01", "")


def _mark_quoted_operators(s):
    """-> s with a \\x01 put after a quoted word made only of operator characters ('<', "|", \\> ), found by a left-to-right walk that follows the quotes as the shell does."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append("'" + s[i + 1] + "\x01'" if s[i + 1] in _OPS else s[i:i + 2])
            i += 2
        elif c in "'\"":
            j = i + 1
            while j < len(s) and s[j] != c:
                j += 2 if c == '"' and s[j] == "\\" else 1
            if j >= len(s):
                out.append(s[i:])
                break
            out.append(s[i:j] + "\x01" + c if j > i + 1 and not set(s[i + 1:j]) - set(_OPS) else s[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def tokens(text):
    """Shell words and operator runs. Raises ValueError when the quotes do not close (the caller then allows: the kernel decides).
    A quoted or escaped < or > comes back with a \\x01 after it, so it is a word and not an operator; a file number that touches its operator
    comes back with a \\x00 after it (security review of PR 597)."""
    raw = strip_heredocs(str(text).replace("\x00", "").replace("\x01", "")).replace("\\\n", "")  # (the markers are ours: text read again, such as eval's, never carries one in)
    raw = _FD_TOUCHING.sub(lambda m: m.group(1) + "\x00", _mark_quoted_operators(raw))
    lx = shlex.shlex(raw, posix=True, punctuation_chars=_OPS)
    lx.whitespace, lx.whitespace_split, lx.commenters = " \t\r", True, ""
    out = list(lx)
    out = [w if re.fullmatch(r"(\d+|\{\w+\})\x00", w) and k + 1 < len(out) and _is_redirect(out[k + 1]) else w.replace("\x00", "") for k, w in enumerate(out)]
    return [w.replace("\x01", "") if set(w) - set(_OPS) - {"\x01"} else w for w in out]  # (the mark stays only on a word that is nothing but operator characters: R\&D is the word R&D)


def _is_op(tok):
    return bool(tok) and all(c in _OPS for c in tok)


def _is_redirect(tok):
    return _is_op(tok) and ("<" in tok or ">" in tok) and not set(tok) - set("<>&")


def _redirect_len(ws, k):
    """-> how many words the redirect at ws[k] takes (operator and target, 2; with a file number or {fd} in front, 3), or 0 when ws[k] starts none."""
    if _is_redirect(ws[k]):
        return 2
    return 3 if k + 1 < len(ws) and _is_redirect(ws[k + 1]) and re.fullmatch(r"(\d+|\{\w+\})\x00", ws[k]) else 0


def simple_commands(toks):
    """-> [(words, opens, closes)]: each simple command's words (redirection operators kept), with the subshell parens around it."""
    out, cmd, skip = [], [], False
    for tok in toks:
        if _is_op(tok) and not _is_redirect(tok):
            if cmd:
                out.append(cmd)
            out.append(tok)
            cmd, skip = [], skip and "\n" not in tok
            continue
        if skip:
            continue
        if tok.startswith("#") and (not cmd or not _is_redirect(cmd[-1])):
            skip = True
            continue
        cmd.append(tok)
    if cmd:
        out.append(cmd)
    return out



HOST_ACCESS = re.compile(r"--(?:privileged(?:=(?!false$).*)?|device(?:-cgroup-rule)?=.*|(?:pid|userns)=host)", re.I)


def host_access_flag(args):
    """The first docker run or create option that hands the container the host (--privileged, a host pid or user namespace, --device): it can mount a host disk past the mount check. --cap-add and --security-opt alone show it no host disk, so they pass."""
    return next((w for a, n in zip(args, args[1:] + [""]) for w in ((a,) if "=" in a else (a, a + "=" + n)) if HOST_ACCESS.fullmatch(w)), None)


_OUT_SHORT = {"sort": "o", "shuf": "o", "curl": "oDc", "wget": "Ooa"}
_OUT_LONG = {"sort": ("--output",), "shuf": ("--output",), "git": ("--output",), "wget": ("--output-document", "--output-file", "--append-output"),
             "curl": ("--output", "--dump-header", "--cookie-jar", "--trace", "--trace-ascii", "--stderr")}
_FIND_OUT = {"-fprint", "-fprint0", "-fprintf", "-fls"}


def output_options(prog, args):
    """Issue 52, item 4: the words a program writes to through an output option of its own (sort -o, git log --output=F, curl -o, wget -O, find -fprint, tar
    -cf, uniq IN OUT), which neither a redirect nor the writer list shows. A long option may be cut short to three letters or more, as these programs take it."""
    out, letters, longs = [], _OUT_SHORT.get(prog, ""), _OUT_LONG.get(prog, ())
    ops = [a for a in args if not a.startswith("-") or a == "-"]
    if prog == "uniq":
        return ops[1:]
    if prog == "tar":
        if ops and args[0] == ops[0] and re.fullmatch(r"[A-Za-z]+", args[0]) and set("cru") & set(args[0]) and "f" in args[0]:
            return [ops[1:][[ch for ch in args[0] if ch in "fb"].index("f")]] if len(ops) > [ch for ch in args[0] if ch in "fb"].index("f") + 1 else []  # the old style: tar cvf FILE ...
        if any(a in ("--create", "--append", "--update") or (re.match(r"-[A-Za-z]*[cru]", a) and not a.startswith("--")) for a in args):
            letters, longs = "f", ("--file",)  # only a tar that makes or adds to an archive writes the -f file
    k = 0
    while k < len(args):
        a, k = args[k], k + 1
        if a == "--":
            break
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a.partition("=")
            if any(opt.startswith(name) and len(name) >= 3 for opt in longs):
                if not eq and k < len(args):
                    val, k = args[k], k + 1
                out.append(val)
        elif a.startswith("-") and len(a) > 1 and letters:
            for j, ch in enumerate(a[1:], 1):
                if ch in letters:
                    val = a[j + 1:]
                    if not val and k < len(args):
                        val, k = args[k], k + 1
                    out.append(val)
                    break
        elif prog == "find" and a in _FIND_OUT and k < len(args):
            out.append(args[k])
            k += 1
    return out


_XARGS_VALUE = set("nPLsdEaJ")
_XARGS_LONG = ("--max-args", "--max-procs", "--max-chars", "--delimiter", "--arg-file", "--process-slot-var")  # (--max-lines and --eof take a value only as =VALUE, so the next word is the command)
_XARGS_OPTS = _XARGS_LONG + ("--max-lines", "--eof", "--replace", "--null", "--exit", "--interactive", "--no-run-if-empty", "--open-tty", "--show-limits", "--verbose", "--version", "--help")


_POSITIONAL = frozenset("@*#")
_SUBSHELL_AFTER = re.compile(r"(?<![|])[|](?![|])|(?<![&|>])&(?!&)")  # a lone | (a pipeline) or a lone & (a background job) after the command
_EVAL_COMMAND_START = re.compile(r"(?:^|[;&|(\n]|&&|\|\|)\s*(?:(\$\(|`)|\$\{?[!A-Za-z_0-9@*#])")  # eval text where a command starts with a variable or a command substitution
SETUP_PROGRAMS = {"ssh-agent", "pyenv", "rbenv", "nodenv", "direnv", "fnm", "starship", "zoxide", "dircolors", "brew", "mise", "asdf", "opam"}


def _positional_lost(name, known):
    """True for a positional word whose value is not known: one this reader lost track of, or $10 and up, which it does not keep."""
    if name.isdigit():
        return int(name) > 9 or known.get(name, "") is None
    return name in _POSITIONAL and known.get(name, "") is None


def set_operands(args):
    """-> the words `set` makes the positional words, or None when it sets none (only options). Options that take a word (-o NAME, +o NAME, a bundle with o such as -eo) are passed over as the shell does."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return args[i + 1:]
        if a in ("-", "+") or not a.startswith(("-", "+")):
            return args[i:] if a not in ("-", "+") else args[i + 1:]
        i += 2 if "o" in a[1:] else 1  # -o and +o (also -eo) take the next word
    return None


def xargs_command(words):
    """-> (the command xargs runs, its replace string or None): xargs' own options are taken off the front, with the value each one carries."""
    repl = None
    while words and words[0].startswith("-") and words[0] != "-":
        a, words = words[0], words[1:]
        if a == "--":
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            hits = [o for o in _XARGS_OPTS if o.startswith(name)]
            name = name if name in _XARGS_OPTS or len(hits) != 1 else hits[0]  # (getopt_long takes an unambiguous prefix: --arg is --arg-file and takes the next word)
            if name == "--replace":
                repl = _unmarked(val) or "{}"
            elif name in _XARGS_LONG and not eq and words:
                words = words[1:]
        else:
            for j, ch in enumerate(a[1:], 1):  # flags run together (-tI{}, -rn1, -rI X), taken letter by letter as getopt does
                if ch in "Ii" + "".join(_XARGS_VALUE):
                    val = a[j + 1:]
                    if not val and ch != "i" and words:
                        val, words = words[0], words[1:]
                    if ch in "Ii":
                        repl = _unmarked(val) or "{}"
                    break
    return words, repl


class Shell:
    """Reads one Bash command the way the wall needs: which words name a path, after cd, ~, $HOME, $PWD and plain NAME=value."""

    def __init__(self, paths, cwd, locked, depth=0):
        self.paths, self.cwd, self.locked, self.depth = paths, cwd, locked, depth
        self.vars = {}
        self.funcs = {}  # function name -> the parts of its body, so a call reads the body again with the call's words as $1, $2 ... (issue 52)
        self.written = {}  # file made earlier in this command -> the text put in it, or None when it cannot be told (issue 52)
        self.clause_seen = False  # an if, loop, case or brace group has been opened in this call: a set or shift after it may not run
        self.maybe_lost = set()  # variables assigned where the assignment may not have run (in a clause) and was not kept: eval cannot trust what they hold
        self.may_not_run = False  # the command being read follows && || | & or leads a pipeline or a background job: it may not run in this shell (issue 52)
        self.feed = None  # the words of the command piped into the one being read, when there is one (issue 52)

    # -- words to paths --
    def word(self, w):
        w = _unmarked(w)  # (a mark means "this & or ; was quoted": the name of a file or folder never carries it)
        if "`" in w:
            return None
        if w == "~" or w.startswith("~/"):
            w = home() + w[1:]
        elif w.startswith("~"):
            return None

        def sub(m):
            name = m.group(1) or m.group(2)
            if name == "HOME":
                return home()
            if name == "PWD" and self.cwd:
                return self.cwd
            if self.vars.get(name) is not None:
                return self.vars[name]
            raise Unknown(name)
        try:
            w = _VAR.sub(sub, w)
        except Unknown:
            return None
        return None if "$" in w else w

    def path(self, w):
        w = self.word(w)
        if not w:
            return None
        if not w.startswith("/"):
            if not self.cwd:
                return None
            w = os.path.join(self.cwd, w)
        w = os.path.normpath(w)
        return "/" + w.lstrip("/") if w.startswith("//") else w

    def risky(self, w, above=True):
        """True when a word names a path the wall guards or lists (or holds one, with above): a clause that may set it is treated as having run."""
        p = self.path(w)
        return bool(p and (guarded(p, above=above) or self.hit(w)))

    def hit(self, w):
        """The listed entry a typed word names: the word itself, its =/: pieces, or what its wildcard expands to."""
        pieces = [w] if re.search(r"\s", w) else [w] + [p for p in re.split(r"[=:@]", w) if p and p != w]
        for piece in pieces:
            p = self.path(piece)
            if not p or (re.search(r"\s", piece) and not os.path.lexists(p)):
                continue
            if any(ch in GLOB_CHARS for ch in p):
                for n, g in enumerate(_glob.iglob(p)):
                    h = self.paths.match(g)
                    if h:
                        return h
                    if n > 256:  # too many to look at: judge the wildcard's fixed leading folder instead
                        lead = p[:min(p.index(ch) for ch in GLOB_CHARS if ch in p)].rsplit("/", 1)[0] or "/"
                        h = self.paths.match(lead) or self.paths.contains(lead)
                        if h:
                            return h
                        break
                continue
            h = self.paths.match(p)
            if h:
                return h
        return None

    # -- the walk --
    def scan(self, text):
        try:
            parts = simple_commands(tokens(text))
        except ValueError:
            return None
        self.alone = self.depth == 0 and len(parts) == 1 and not isinstance(parts[0], str)  # the whole text is one simple command: no ; && | ( ) around it
        return self.walk(parts)

    def function_body(self, parts, i):
        """The parts of the function body a definition at parts[i] opens, as (name, body) or None: `f() { ...; }`, `f() ( ... )`, `function f { ...; }`."""
        part, rest = parts[i], parts[i + 1:]
        if part[:1] == ["function"] and len(part) >= 2:
            name, first = part[1].split("(")[0], part[2:]
            if rest and isinstance(rest[0], str) and rest[0].startswith("()") and not first:
                rest = [rest[0][2:]] + rest[1:] if rest[0][2:] else rest[1:]
            seq = ([first] if first else []) + rest
        elif len(part) == 1 and re.fullmatch(r"[A-Za-z_][\w.:-]*", part[0]) and rest and isinstance(rest[0], str) and rest[0].startswith("()"):
            name, seq = part[0], ([rest[0][2:]] if rest[0][2:] else []) + rest[1:]
        else:
            return None
        mode = "{" if seq and not isinstance(seq[0], str) and seq[0][:1] == ["{"] else "(" if seq and isinstance(seq[0], str) and seq[0].startswith("(") else None
        if mode is None:
            return None
        depth, body = 0, []
        for q in seq:
            body.append(q)
            if mode == "(" and isinstance(q, str):
                depth += q.count("(") - q.count(")")
            elif mode == "{" and not isinstance(q, str):
                depth += (q[:1] == ["{"]) - (q[:1] == ["}"])
            if depth <= 0 and (mode == "{" or isinstance(q, str)):
                break
        return name, body

    def call(self, name, args):
        """A call of a function defined earlier in this command: its body is read again with the call's words as $1, $2, $@ and $*."""
        vals = [self.word(a) for a in args]
        sub = Shell(self.paths, self.cwd, self.locked, self.depth + 1)
        sub.vars, sub.funcs, sub.written, sub.maybe_lost = dict(self.vars), self.funcs, self.written, set(self.maybe_lost)
        sub.set_positionals(vals)
        found = sub.walk(self.funcs[name])
        self.maybe_lost |= sub.maybe_lost | {n for n, v in sub.vars.items() if self.vars.get(n, 0) != v}  # (what the body set stays set in the shell that called it: not trusted)
        return found

    def feeds_options(self):
        """True when the command piped into xargs is an echo or printf whose words include one that starts with a dash: xargs adds those words to the
        command it runs, where a program that reads options anywhere (sed's -e and -f) takes them as options. A find, ls or cat feeds file names."""
        feed = self.feed
        # Issue 52 (security review of PR 597): fails closed. Only a find that starts at a path (/, . or ~) and prints nothing it was not asked to (no -printf, -fprintf, -fprint,
        # -exec, -execdir, -ok, -okdir) is known to feed file names. No feed at all (a redirect, a here-string, xargs -a), an echo, printf, cat, tee or ls, or any other program may feed an option.
        rest = [a for a in (feed or [""])[1:] if not _is_redirect(a)]
        # (a function named find, a changed PATH, a find by another path, or a variable, substitution or brace in a word may be anything)
        if not feed or feed[0] not in ("find", "/usr/bin/find", "/bin/find") or "find" in self.funcs or self.path_changed() or any(re.search(r"[$`{]", a) for a in rest):
            return True
        starts = []
        for a in rest:
            if a.startswith("-") and a not in ("-H", "-L", "-P") or a in ("!", "(", ")"):
                break
            if not a.startswith("-"):
                starts.append(a)
        if not starts or not all(s[:1] in ("/", ".", "~") for s in starts):
            return True
        return any(a in ("-printf", "-fprintf", "-fprint", "-fprint0", "-exec", "-execdir", "-ok", "-okdir") for a in rest)

    def unknown_positionals(self):
        """After a command that moves the words in a way this reader does not follow: no positional word is trusted."""
        for n in range(1, 10):
            self.vars[str(n)] = None
        self.vars["@"] = self.vars["*"] = self.vars["#"] = None

    def shift_positionals(self, plain):
        by = plain[0] if plain else "1"
        count = self.vars.get("#")
        if not by.isdigit() or count is None or not count.isdigit() or int(count) > 9:  # a count from a variable, or words past $9: not followed
            self.unknown_positionals()
            return
        if int(by) > int(count):  # a shift past the words there are fails in the shell and leaves them; either way, not followed
            self.unknown_positionals()
            return
        cur = [self.vars.get(str(n)) for n in range(1, int(count) + 1)]
        self.set_positionals(cur[int(by):])

    def set_positionals(self, vals):
        if len(vals) > 9:  # shift must be able to bring the rest forward, which this reader does not keep
            self.vars["#"] = str(len(vals))
            for n in range(1, 10):
                self.vars[str(n)] = vals[n - 1]
            self.vars["@"] = self.vars["*"] = " ".join(vals) if None not in vals else None
            return
        for n in range(1, 10):
            self.vars[str(n)] = vals[n - 1] if n <= len(vals) else ""
        self.vars["@"] = self.vars["*"] = " ".join(vals) if None not in vals else None
        self.vars["#"] = str(len(vals))

    def walk(self, parts):
        stack = []
        braces = []
        start = self.cwd  # where the current list began: a lone & runs the list before it in a background subshell, so a cd in it does not move this shell
        for at, part in enumerate(parts):
            if not isinstance(part, str) and (fn := self.function_body(parts, at)) and self.depth <= 3:
                self.funcs[fn[0]] = fn[1]
            if isinstance(part, str):
                for n, ch in enumerate(part):
                    if ch == "(":
                        stack.append((self.cwd, dict(self.vars), start))
                    elif ch == ")" and stack:
                        self.cwd, self.vars, start = stack.pop()
                    elif ch in ";\n":
                        start = self.cwd
                    elif ch == "&" and part[n - 1:n] not in ("&", "|") and part[n + 1:n + 2] != "&":
                        self.cwd = start  # a lone & (not && or |&)
                continue
            if part[:1] == ["{"]:
                braces.append(start)  # a group's own ; lists end at its }, where the list that held it is back
            elif part[:1] == ["}"] and braces:
                start = braces.pop()
            before = parts[at - 1] if at and isinstance(parts[at - 1], str) else ""
            after = parts[at + 1] if at + 1 < len(parts) and isinstance(parts[at + 1], str) else ""
            # a command after && || | & may not run (or runs in a subshell); one that leads a pipeline or is followed by a lone & runs in a subshell
            for w in part:  # a compound command (if, a loop, a case, a brace group) opened at the front of this one: from there to the end of the call a set or shift may not have run (issue 52; fails closed, no clause is ever counted closed)
                if w in ("if", "while", "until", "for", "select", "case", "{"):
                    self.clause_seen = True
                elif not (w in KEYWORDS or _ASSIGN.match(w) or w in ("!", "time", "coproc")):
                    break
            self.may_not_run = bool(re.search(r"[&|]", before) or _SUBSHELL_AFTER.search(after)) or self.clause_seen or bool(braces)
            self.feed = parts[at - 2] if before.strip() == "|" and at >= 2 and not isinstance(parts[at - 2], str) else None
            v = self.command(part)
            if v:
                return v
        return None

    def command(self, words):
        i, clause, lead = 0, False, []
        while i < len(words):  # `do sed -i ...`, `then rm ...`: the command is the word after the keyword; a redirect (2>/dev/null, < f) may stand between these, and is moved behind the program
            if (n := _redirect_len(words, i)) and i + n < len(words):
                lead, i = lead + words[i:i + n], i + n
                continue
            if not (_ASSIGN.match(words[i]) or words[i] in KEYWORDS):
                break
            if words[i] in KEYWORDS:
                clause = True
            else:
                name, val = words[i].split("=", 1)
                if not clause or self.risky(val):  # inside a clause it may never run, so only a value that names a protected or listed path is kept, as if it ran (security review of this change)
                    self.vars[name] = self.word(val)
                if clause or self.may_not_run:
                    self.maybe_lost.add(name)  # (kept or not, it may not have run: eval does not trust it)
            i += 1
        words = words[i:] + lead
        bare = i == 0 and bool(words) and os.path.basename(words[0]) not in WRAPPERS  # no NAME=value or wrapper in front of the program
        via = None  # an xargs in front: its replace string ("" when it has none); what follows may be handed the words xargs reads
        self.fed_options = False
        while words and os.path.basename(words[0]) in WRAPPERS:
            if os.path.basename(words[0]) == "xargs":
                rest, repl = xargs_command(words[1:])
                own, words = words[1:len(words) - len(rest)], rest
                via = repl or ""
                # xargs' own -a or --arg-file reads its words from a file, and a redirect on the command replaces the pipe: the feed is then not the find (security review of PR 597)
                self.fed_options = self.feeds_options() or any(re.match(r"-[^-]*a|--a", w) for w in own) or any(_is_redirect(w) and "<" in w for w in words)
                continue
            words = words[1:]
            while words and (words[0].startswith("-") or _ASSIGN.match(words[0]) or re.fullmatch(r"\d+(\.\d+)?[smhd]?", words[0])):
                words = words[1:]
        if not words:
            return None
        prog = os.path.basename(self.word(words[0]) or words[0])
        args = words[1:]
        plain, k = [], 0  # the operands: a redirect operator, its target and a file number in front of it (2>/dev/null) are not operands; the targets are judged apart from `args` (security review of PR 597)
        while k < len(args):
            n = _redirect_len(args, k)
            plain += [] if n else [args[k]]
            k += n or 1
        if prog in self.funcs and self.depth <= 3:  # a function defined earlier in this command: its body is read with these words as $1, $2 ...
            v = self.call(prog, plain)
            if v:
                return v
        self.note_writes(prog, words, args)
        for n, w in enumerate(words[:-1]):  # a redirect opens, truncates or reads its file even when the command is a builtin that returns early below (blind review of this change)
            if w == "<" and (h := self.hit(words[n + 1])):
                return ("W4", words[n + 1], h)
            if not self.locked and _is_redirect(w) and ">" in w and (g := (p := self.path(words[n + 1])) and guarded(p)):
                return ("W8", words[n + 1], g)
        if clause and prog in ("cd", "pushd", "popd", "export", "declare", "local", "readonly", "typeset", "for", "read", "select"):
            ops = [a for a in plain if not a.startswith("-") or a == "-"]
            if prog in ("cd", "pushd") and ops and self.risky(ops[0], False):  # may have run: later commands are judged in that folder (a cd to a folder that merely holds one stays unmoved: the kernel lock covers it)
                self.cwd = self.path(ops[0])
            for a in plain:  # export, declare and the like: the same rule as a prefix assignment
                if _ASSIGN.match(a) and self.risky(a.split("=", 1)[1]):
                    self.vars[a.split("=", 1)[0]] = self.word(a.split("=", 1)[1])
                elif prog != "cd" and (m := re.match(r"[A-Za-z_]\w*", a)):
                    self.maybe_lost.add(m.group(0))  # (also a for, read or select variable: its value is not known)
            return next((("W4", w, h) for w in args if not _is_redirect(w) and (h := self.hit(w))), None)  # a folder set in a clause is not trusted to have run unless protected; its words are still read for a listed path
        if prog in ("cd", "pushd"):
            ops = [a for a in plain if not a.startswith("-") or a == "-"]
            if len(ops) > 1:  # a second operand: bash fails the cd (or an empty expansion lets it work), so the shell may stay where it was; a folder the wall guards or holds one in is taken as entered
                if self.risky(ops[0]):
                    if not self.locked and self.cwd and (g := guarded(self.cwd, above=True)):
                        return ("W8", self.cwd, g)  # the start folder is itself guarded: a failed cd leaves the next write there; above: it may hold a guarded folder
                    self.cwd = self.path(ops[0])
                return None
            self.cwd = home() if not ops else (None if ops[0] == "-" else self.path(ops[0]))
            return None
        if prog == "popd":
            self.cwd = None
            return None
        if prog in ("export", "declare", "local", "readonly", "typeset"):
            for a in plain:
                if _ASSIGN.match(a):
                    name, val = a.split("=", 1)
                    self.vars[name] = self.word(val)
                if self.may_not_run and (m := re.match(r"[A-Za-z_]\w*", a)):
                    self.maybe_lost.add(m.group(0))  # (after && || | &: the value is kept, as a prefix assignment keeps it, but eval does not trust it)
            return None
        if prog in ("for", "read", "select", "mapfile", "readarray", "getopts"):
            for a in plain:
                if re.fullmatch(r"[A-Za-z_]\w*", a):
                    self.vars[a] = None
            return None
        if prog == "printf" and plain[:1] and plain[0].startswith("-v"):  # printf -v NAME or -vNAME [i]: NAME gets a value this reader does not compute
            tgt = plain[0][2:] or (plain[1] if len(plain) > 1 else "")
            self.vars[tgt.split("[")[0]] = None
        if prog in ("set", "shift") and (clause or self.may_not_run):  # it may not have run, or ran in a subshell: the words after it are not trusted
            if prog == "shift" or set_operands(plain) is not None:
                self.unknown_positionals()
        elif prog == "set":  # set [options] [--] A B: the words $1, $2 ... the commands after it read
            vals = set_operands(plain)
            if vals is not None:
                self.set_positionals([self.word(a) for a in vals])
        elif prog == "shift":
            self.shift_positionals(plain)
        v = self.code_strings(prog, plain)
        if v:
            return v
        for n, w in enumerate(plain if prog in ("docker", "podman") else words):
            if prog in ("docker", "podman") or os.path.basename(w) in ("docker", "podman"):  # also behind a wrapper script's "--"
                v = self.docker(plain if prog in ("docker", "podman") else words[n + 1:])
                if v:
                    return v
                break
        if prog in ("sed", "gsed") or (prog == "busybox" and plain[:1] == ["sed"]):
            v = self.sed_script(plain[1:] if prog == "busybox" else plain, via)
            if v:
                return v
        if not self.locked:
            v = self.bridge(prog, words, plain)
            if v:
                return v
        if prog in NAMES_ONLY or (prog in ("find", "tree") and not FIND_RUNS & set(plain)):
            return None
        excused = self.counts_only(words, prog, args) if bare and getattr(self, "alone", False) else set()  # positions in args
        for w in ([words[0]] if "/" in words[0] else []):
            h = self.hit(w)
            if h:
                return ("W4", w, h)
        for n, w in enumerate(args):
            if n in excused or _is_redirect(w):
                continue
            h = self.hit(w)
            if h:
                return ("W4", w, h)
        return None

    def counts_only(self, words, prog, args):
        """The positions in args of a vetted counts-only script's data-folder values, or an empty set. Only for one bare simple command:
        python3 -I <registered script, same bytes, standard library only as _stdlib_only reads its source> [--env V] <registered subcommand> then `--flag value` pairs only.
        Only the value of a flag the registry names for that subcommand is excused; every other word is still judged."""
        if words[0] not in INTERPRETERS or not _root_safe(words[0]) or any(_is_redirect(a) or ".." in a for a in words):
            return set()  # only an absolute interpreter that root owns in a folder only root writes: no PATH lookup, no ./python3, nothing a session can plant
        if args[:1] != ["-I"]:
            return set()  # -I: no script folder, PYTHONPATH or user site on sys.path, so only the hashed file and the standard library run
        at = 1
        script = self.path(args[at]) if at < len(args) else None
        row = next((r for r in load_counts() if script and r[0] == script), None)
        if not row or os.path.realpath(script) != script or _sha256(script) != row[1] or not _stdlib_only(script):
            return set()
        at += 1
        if args[at:at + 1] == ["--env"] and at + 1 < len(args):
            at += 2
        if at >= len(args) or args[at] not in row[2]:
            return set()
        flags = row[2][args[at]]
        tail = args[at + 1:]
        if len(tail) % 2 or any(not t.startswith("--") or "=" in t for t in tail[0::2]) or any(v.startswith("-") for v in tail[1::2]):
            return set()
        return {at + 2 + k for k in range(0, len(tail), 2) if tail[k] in flags}

    def code_strings(self, prog, args):
        """A shell's -c text is read as a command; another language's -c/-e text is searched for quoted or absolute paths."""
        if self.depth > 3:
            return None
        code = None
        base = re.sub(r"[\d.]+$", "", prog)
        if prog in SHELLS:
            for n, a in enumerate(args[:-1]):
                if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a):
                    code = args[n + 1]
                    break
        elif prog == "eval":
            code, lost = self.eval_text(args)
            if lost and not self.locked:
                return ("W8", "eval of a string built at run time", None)
        elif prog == "tmux" and any(a in ("send-keys", "send") for a in args):
            rest = args[args.index("send-keys" if "send-keys" in args else "send") + 1:]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-t", "-N") else rest[1:]
            sub = Shell(self.paths, None, self.locked, self.depth + 1)
            return sub.scan(_unmarked(" ".join(a for a in rest if a not in ("Enter", "C-m"))))
        if code is not None:
            sub = Shell(self.paths, self.cwd, self.locked, self.depth + 1)
            sub.vars, sub.funcs, sub.written, sub.maybe_lost = dict(self.vars), self.funcs, self.written, set(self.maybe_lost)
            return sub.scan(code)
        flag = CODE_FLAGS.get(base)
        if flag and flag in args[:-1]:
            text = args[args.index(flag) + 1]
            for found in text_paths(text) + [m.group(2) for m in _QUOTED.finditer(text)]:
                p = self.path(found.rstrip(".:,"))
                h = p and self.paths.match(p)
                if h:
                    return ("W4", found, h)
        return None

    def path_changed(self):
        """True when PATH was set here (or may have been): a program name can then be another program."""
        return "PATH" in self.vars or "PATH" in self.maybe_lost

    def eval_text(self, args):
        """-> (the text eval reads, True when its command is not known): variables this reader knows are put in as the shell would. The command is not known
        when a word that starts a command is a variable it lost or a command substitution (except a shell-setup program such as ssh-agent)."""
        text = _unmarked(" ".join(args))

        def sub(m):
            name = m.group(1) or m.group(2)
            if name == "HOME":
                return home()
            if name == "PWD" and self.cwd:
                return self.cwd
            val = self.vars.get(name)
            if (val is None and name in self.vars) or name in self.maybe_lost:
                known_lost.append(name)  # a variable this reader saw set to a value it could not compute (c=$(cat /tmp/p)): its words can be anything (security review of PR 597)
            return val if val is not None else m.group(0)
        known_lost = []
        text = _unmarked(_VAR.sub(sub, text))  # (a positional word set from a quoted && carries a mark too)
        lost = bool(known_lost) or bool(re.search(r"\$\{(?![A-Za-z_]\w*\}|\d+\}|[@*#]\})", text))  # (a ${c:-x} or ${!c} form this reader does not evaluate)
        for m in re.finditer(r"\$\(|`", text):  # a command substitution anywhere in the text: its output is words eval reads, so only a setup program's is let through
            # one bare program name from the list and its plain words: no path, no ; & | < > $ ( ) backtick or newline before the substitution ends
            gen = re.match(r"(?:\$\(\s*([\w-]+)((?:[ \t]+[\w=.:-]+)*)[ \t]*\)|`\s*([\w-]+)((?:[ \t]+[\w=.:-]+)*)[ \t]*`)", text[m.start():])
            name, words = (gen.group(1) or gen.group(3), (gen.group(2) or gen.group(4) or "").split()) if gen else (None, [])
            # a shell function or a changed PATH can stand behind the name; these programs run another command when given one (ssh-agent CMD, mise x, direnv exec)
            lost = lost or name not in SETUP_PROGRAMS or name in self.funcs or self.path_changed()
            lost = lost or bool(set(words) & {"exec", "run", "x", "--"}) or (name == "ssh-agent" and any(w not in ("-s", "-c", "-k") for w in words))
        return text, lost or any(not m.group(1) for m in _EVAL_COMMAND_START.finditer(text))  # (a word that starts a command and is a variable this reader lost)

    def docker(self, args):
        """W5: a bind mount source, or a build folder, that is listed or holds a listed folder. Docker runs outside the sandbox."""
        srcs = []
        for n, a in enumerate(args):
            nxt = args[n + 1] if n + 1 < len(args) else ""
            short = re.fullmatch(r"-([A-Za-z]*)v(.*)", a)  # -v, -itv (flags run together) and -v/x:/y all carry a volume
            if a in ("--volume", "--mount"):
                val = nxt
            elif re.match(r"--(volume|mount)=", a):
                val = a.split("=", 1)[1]
            elif short:
                val = short.group(2).lstrip("=") or nxt
            else:
                val = None
            if val is None:
                continue
            if a.startswith("--mount"):
                kv = {k.strip().lower(): v.strip().strip("\"'") for k, v in (p.split("=", 1) for p in val.split(",") if "=" in p)}
                val = kv.get("source") or kv.get("src") or ""
            else:
                val = val.split(":")[0]
            srcs.append(val)
        sub = list(args)
        while sub and sub[0].startswith("-"):  # docker's own options come before the subcommand: -D, --context X, -H X, --host=X ...
            sub = sub[2:] if sub[0] in ("-H", "--host", "-c", "--context", "--config", "-l", "--log-level", "--tlscacert", "--tlscert", "--tlskey") else sub[1:]
        word = host_access_flag(sub[1:]) if sub[:1] in (["run"], ["create"]) or sub[:2] in (["container", "run"], ["container", "create"]) else None
        if word:
            return ("W5", word.partition("=")[0], None)
        host_side = []
        if sub[:1] == ["cp"] or sub[:2] == ["container", "cp"]:  # docker cp: the host side of a copy in or out, relative paths included
            ops = sub[2:] if sub[0] == "container" else sub[1:]
            host_side = [a for a in ops if not a.startswith("-") and not re.match(r"[\w.-]+:", a)]
        if sub[:1] == ["build"] or sub[:2] == ["buildx", "build"] or sub[:2] == ["image", "build"]:
            ops = [a for n, a in enumerate(sub) if not a.startswith("-") and not (n and sub[n - 1] in ("-t", "-f", "--tag", "--file", "--build-arg", "--target", "--platform"))]
            if ops and "://" not in ops[-1] and ops[-1] != "-":
                host_side.append(ops[-1])
        for s in srcs + host_side:
            if not s or (s not in host_side and not s.startswith(("/", "~", "$", "."))):
                continue
            p = self.path(s)
            h = p and (self.paths.match(p) or self.paths.contains(p))
            if h:
                return ("W5", s, h)
        return None

    def note_writes(self, prog, words, args):
        """Issue 52: the files this command makes or changes, and the text put in each when that is plain (echo or printf into a redirect), so a later
        sed -f in the same command reads what was just written, not what was on the disk. Text that cannot be told is None."""
        data, made, n = [], [], 0
        while n < len(args):
            w, n = args[n], n + 1
            if _is_redirect(w):
                if n < len(args) and ">" in w and "&" not in w:
                    made.append((args[n], ">>" in w))
                n += 1
            else:
                data.append(w)
        text = None
        if prog == "echo":
            flags = [d for d in data if d.startswith("-") and set(d[1:]) <= set("neE") and len(d) > 1]
            text = _unmarked(" ".join(d for d in data if d not in flags))
            text = ansi_c(text) if any("e" in f for f in flags) else text
        elif prog == "printf" and data and "%" not in data[0]:
            text = ansi_c(_unmarked(" ".join(data)))
        for name, append in made:
            if p := self.path(name):  # every text the file may hold: a write may sit in a clause, a function body or a failing path, so none replaces another
                self.written.setdefault(p, []).append(None if text is None else text)
        ops = [d for d in data if not d.startswith("-") or d == "-"]
        unknown = ops if prog == "tee" else ops[-1:] if prog in ("cp", "mv", "install", "ln", "rsync") else []
        unknown += output_options(prog, data) if prog in _OUT_SHORT or prog in _OUT_LONG or prog in ("find", "tar", "uniq") else []
        for name in unknown + [a[3:] for a in data if prog == "dd" and a.startswith("of=")]:
            if p := self.path(name):
                self.written.setdefault(p, []).append(None)

    def sed_script(self, plain, via=None):
        """Issue 52. W4 for an r or R file that is listed; W8 (until the kernel lock stands in) for a w or W file that is guarded, for an e command,
        and for a script read from stdin, which cannot be read here. A script file that exists is read like an inline script."""
        texts, files = sed_scripts([_unmarked(a) for a in plain])
        if via is not None and not self.locked and (not texts and not files or "" in texts or "" in files or (via and any(via in t for t in texts + files)) or self.fed_options):
            return ("W8", "xargs sed", None)  # xargs hands sed its script (or its -f file) on the words it reads, which cannot be read here
        if not self.locked and any(_positional_lost(m.group(1) or m.group(2), self.vars) for t in texts + files for m in _VAR.finditer(t)):
            return ("W8", "sed script from a positional word this reader lost track of", None)  # set or shift moved the positional words in a way it does not follow
        more = []
        for t in texts:  # a script held in a variable set earlier in the command, and a $'..' script (anywhere in the word) with its escapes made
            known = _VAR.sub(lambda m: self.vars.get(m.group(1) or m.group(2)) or m.group(0), t) if "$" in t and self.vars else t
            more += [x for x in (known, ansi_c(t) if "\\" in t else None, ansi_c(known) if known != t and "\\" in known else None) if x and x != t]
        texts += more
        for f in files:
            if f == "-" or f.startswith(("/dev/", "/proc/")):
                if not self.locked:
                    return ("W8", "sed -f " + f, None)
                continue
            p = self.path(f)
            if p in self.written:  # made earlier in this command: every text it may hold is read, with what the disk holds
                if None in self.written[p]:
                    if not self.locked:
                        return ("W8", "sed -f " + f, None)
                else:
                    texts += self.written[p]
            if not p or not os.path.lexists(p):  # unknown variable or a file not made yet: nothing to read, as everywhere in this module
                continue
            try:
                if not os.path.isfile(p) or os.path.getsize(p) > 262144:
                    raise OSError
                with open(p, errors="replace") as fh:
                    texts.append(fh.read())
            except OSError:  # there, but not a plain file we can read whole: it cannot be judged
                if not self.locked:
                    return ("W8", "sed -f " + f, None)
        for text in texts:
            for kind, name in sed_script_actions(text):
                if kind == "r" and name and (h := self.hit(name)):
                    return ("W4", name, h)
                if self.locked:
                    continue
                if kind == "e":
                    return ("W8", "e", None)
                if kind == "w" and name and (g := (p := self.path(name)) and guarded(p)):
                    return ("W8", name, g)
        return None

    def bridge(self, prog, words, plain):
        """W7 and W8: what the kernel does once it is locked, done by reading the command until then."""
        flags = [a for a in plain if a.startswith("-") and a != "-"]
        ops = [a for a in plain if not a.startswith("-") or a == "-"]
        rec = (prog in RECURSIVE_ALWAYS
               or (prog in ("grep", "egrep", "fgrep", "zgrep") and any(re.match(r"-[A-Za-z]*[rR]", f) or f.startswith(("--recursive", "--dereference-recursive", "--directories=recurse")) for f in flags))
               or (prog == "tar" and (any(re.match(r"-[A-Za-z]*c|--create", f) for f in flags) or (ops and re.fullmatch(r"[A-Za-z]*c[A-Za-z]*", ops[0]))))
               or (prog in ("cp", "scp", "zip") and any(re.match(r"-[A-Za-z]*[rRa]", f) or f == "--recursive" for f in flags))
               or (prog == "find" and FIND_RUNS & set(plain)) or (prog in ("7z", "7za") and ops[:1] == ["a"]))
        if rec:
            roots = [a for a in ops if a != "-"]
            if prog in ("grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "ripgrep"):
                roots = roots[1:] or (["."] if self.cwd else [])  # the first word is the pattern; no folder means the working folder
            for r in roots:
                p = self.path(r)
                h = p and self.paths.contains(p)
                if h:
                    return ("W7", r, h)
        targets = []
        for n, w in enumerate(words[:-1]):
            if _is_redirect(w) and ">" in w:
                targets.append((words[n + 1], False))
        if prog in WRITERS:
            targets += [(a, prog in ("rm", "mv", "chmod", "chown", "chgrp", "chattr")) for a in ops]
        elif prog in ("cp", "install", "rsync") and ops:
            targets.append((ops[-1], False))
        elif prog in ("sed", "perl") and any(f.startswith(("-i", "--in-place")) or re.fullmatch(r"-[a-z]*i[a-z]*", f) for f in flags):
            targets += [(a, False) for a in ops]
        elif prog == "dd":
            targets += [(a[3:], False) for a in plain if a.startswith("of=")]
        targets += [(w, False) for w in output_options(prog, plain)]  # sort -o, git log --output=F, curl -o, wget -O, find -fprint, tar -cf, uniq IN OUT
        for t, above in targets:
            p = self.path(t)
            g = p and guarded(p, above)
            if g:
                return ("W8", t, g)
        return None


def guarded(p, above=False):
    """The wall's folder, the list or a home settings file that p is (or, with above, holds); else None."""
    places = home_tamper_places() + [user_list(), counts_file(), LOCKED_DIR, os.path.dirname(MANAGED_SETTINGS)]
    for c in {p, os.path.realpath(p)}:
        for g in places:
            if c == g or c.startswith(g + "/") or (above and g.startswith(c.rstrip("/") + "/")):
                return g
    return None


# ---- the hook's decision ----------------------------------------------------------------------------------------------

FILE_TOOLS = {"Read": "file_path", "Edit": "file_path", "Write": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path",
              "NotebookRead": "notebook_path"}
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
TALK_TOOLS = {"Agent", "Task", "SendMessage", "ExitPlanMode", "EnterPlanMode", "TodoWrite", "AskUserQuestion", "Skill", "ToolSearch", "WebSearch",
              "WebFetch", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskStop", "TaskOutput", "BashOutput", "KillShell", "ListAgents",
              "ReportFindings", "ScheduleWakeup", "CronCreate", "CronDelete", "CronList", "PushNotification", "Workflow", "EnterWorktree",
              "ExitWorktree", "LSP", "DesignSync", "Glob", "LS"}
TAIL = " If this refusal is wrong, write BLOCKED with these words; never route around it."


def _q(word):
    w = str(word).replace("\n", " ")
    return '"%s"' % (w if len(w) <= 120 else w[:117] + "...")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def decide(payload, paths=None):
    """-> None to allow, else (rule, word, entry) where entry is the list line as written (never shown)."""
    paths = paths or load_paths()
    if not paths.on:
        return None
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cwd = payload.get("cwd") or os.getcwd()
    if tool in TALK_TOOLS:
        return None
    if paths.status == "bad":
        return ("W0", paths.reason, UNREADABLE)
    h = paths.match(cwd)
    if h:
        return ("W1", cwd, h)
    if tool in FILE_TOOLS:
        p = ti.get(FILE_TOOLS[tool]) or ti.get("file_path") or ""
        if isinstance(p, str) and p:
            h = paths.match(p, cwd)
            if h:
                return ("W2", p, h)
            g = tool in WRITE_TOOLS and not kernel_locked() and guarded(expand(p, cwd))
            if g:
                return ("W8", p, g)
        return None
    if tool == "Grep":
        root = ti.get("path") if isinstance(ti.get("path"), str) and ti.get("path") else cwd
        h = paths.match(root, cwd) or paths.contains(root, cwd)
        return ("W3", root, h) if h else None
    command = ti.get("command")
    if isinstance(command, str) and (tool in ("Bash", "Monitor") or not tool.startswith("mcp__")):
        return Shell(paths, cwd, kernel_locked()).scan(command)
    for s in _strings(ti):
        whole = [s] if "/" in s and not re.search(r"\s", s) and "://" not in s else []  # a bare argument, relative ones joined to the working folder
        for found in text_paths(s) + whole:
            h = paths.match(found.rstrip(".:,"), cwd)
            if h:
                return ("W6", found, h)
    return None


MESSAGES = {
    "W0": "no-ai wall W0: the no-AI path list exists but cannot be read (%(word)s), so file and shell tools are refused until a person fixes it.",
    "W1": "no-ai wall W1: the working folder %(word)s is on the no-AI list (%(entry)s). Start the session in another folder.",
    "W2": "no-ai wall W2: %(word)s is on the no-AI list (%(entry)s), so %(tool)s cannot open it. Members' data goes only to a model we run.",
    "W3": "no-ai wall W3: a Grep under %(word)s would walk into a folder on the no-AI list (%(entry)s). Point it at a folder that leaves that one out.",
    "W4": "no-ai wall W4: the word %(word)s is a path on the no-AI list (%(entry)s). Members' data goes only to a model we run.",
    "W5F": "no-ai wall W5: the docker option %(word)s gives the container the host's own folders, past the mount check. Docker runs outside the sandbox, so run it without that option.",
    "W5": "no-ai wall W5: the docker mount or build folder %(word)s is, or holds, a folder on the no-AI list (%(entry)s). Docker runs outside the sandbox, so mount a folder that leaves it out.",
    "W6": "no-ai wall W6: the %(tool)s call names %(word)s, a path on the no-AI list (%(entry)s). That tool runs outside the sandbox.",
    "W7": "no-ai wall W7: this would search or pack %(word)s, which holds a folder on the no-AI list (%(entry)s). Narrow the root so it leaves that folder out (the kernel lock does this once it is installed).",
    "W8": "no-ai wall W8: this would change %(word)s, which is the wall, its list or a settings file. A person makes that change outside the model.",
    "W8F": "no-ai wall W8: sed's %(word)s runs or loads text the wall cannot read, so it cannot tell what it would change. Give the script inline with -e, without the e command, and not from stdin.",
}


def evaluate(payload, paths=None):
    """The hook's decision. -> None to allow, else (tool, label, message). label is "<rule> entry N": never the listed path."""
    paths = paths or load_paths()
    v = decide(payload, paths)
    if not v:
        return None
    rule, word, entry = v
    tool = payload.get("tool_name") or "?"
    if rule == "W8" and entry is None:
        label = "W8 a sed script"
    elif rule == "W8":
        where = "the wall's files" if WALL_FOLDER in entry or entry == LOCKED_DIR else "a settings file" if "settings" in entry else "the list"
        label = "W8 %s" % where
    else:
        n = entry and paths.index_of(entry)  # entry is None for a docker option that hands the container the host: no list entry is involved
        label = "%s entry %d" % (rule, n) if n else rule
    msg = MESSAGES[rule + "F" * (entry is None)] % {"word": word if rule == "W0" else _q(word), "entry": label.split(" ", 1)[1] if " " in label else "list unreadable", "tool": tool}
    return (tool, label, msg + TAIL)


# ---- the refusal log --------------------------------------------------------------------------------------------------

_SHAPE_NAME = re.compile(r"[A-Za-z0-9_+-][A-Za-z0-9_.+-]{0,31}$")
_SHAPE_PROGRAMS = frozenset("""awk basename bash cat cd chmod cmp cp curl cut date df diff dirname docker du echo env export file find gh git go grep gzip head jq kill ln ls make
mkdir mv node npm npx pip pip3 printf ps pwd python python3 rg rm rmdir rsync scp sed sh sleep sort ssh stat tail tar tee test timeout touch tr true unzip uniq wc wget xargs
zip""".split())


def command_shape(command):
    """Program names from a fixed set, flag letters and the class of each operand: never text, never a path. Unreadable text or a heredoc: ?."""
    command = str(command)
    try:
        parts = None if "<<" in command else simple_commands(tokens(command))
    except ValueError:
        parts = None
    if not parts:
        return "?"
    out = []
    for words in [p for p in parts if isinstance(p, list)][:12]:
        words = [w for w in words if not _ASSIGN.match(w) and not _is_redirect(w)]
        if not words:
            continue
        name = os.path.basename(words[0])
        flags, classes = set(), []
        for x in words[1:9]:
            if re.match(r"-[A-Za-z]+$", x):
                flags.update(x[1:])
            elif re.match(r"--[a-z][a-z-]{0,19}(=|$)", x):
                flags.add(x.split("=")[0])
            else:
                classes.append("url" if "://" in x else "home" if x.startswith(("~", "$HOME", "${HOME")) else "var" if x.startswith("$")
                               else "glob" if any(ch in x for ch in "*?[{") else "abs" if x.startswith("/") else "rel")
        name = name if name in _SHAPE_PROGRAMS and _SHAPE_NAME.match(name) else "?"
        out.append("%s[%s]%s" % (name, "".join(sorted(f for f in flags if len(f) == 1)), ":" + ",".join(classes) if classes else ""))
    return " ".join(out) or "-"


def log_refusal(tool, label, shape="-"):
    """One line per refusal: time, tool, "<rule> entry N", command shape. Never file content or a path. A logging failure never stops the refusal."""
    try:
        path = refusal_log()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\t%s\n" % (datetime.datetime.now().astimezone().isoformat(timespec="seconds"), tool, label, shape))
    except OSError:
        pass


# ---- command line -----------------------------------------------------------------------------------------------------

def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    pl = load_paths()
    if cmd == "status":
        print("paths: %s%s" % (pl.status, ", %d entries" % len(pl.entries) if pl.status == "ok" else (" (%s)" % pl.reason if pl.reason else "")))
        print("source: %s; kernel lock: %s" % (pl.source, "on" if kernel_locked() else "off"))
        return 0
    if cmd == "shapes":
        try:
            with open(refusal_log(), encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            lines = []
        counts = {}
        for line in lines:
            f = line.split("\t")
            if len(f) >= 3:
                key = (f[2].split(" ")[0], f[1], f[3] if len(f) > 3 else "-")
                counts[key] = counts.get(key, 0) + 1
        for (rule, tool, shape), n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            print("%5d  %s  %s  %s" % (n, rule, tool, shape))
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
                sys.stderr.write("no-ai wall: the path list is unreadable (%s); everything is refused until it is fixed\n" % pl.reason if hit == UNREADABLE
                                 else "no-ai wall: %s is on the no-AI list (entry %d)\n" % (p, pl.index_of(hit)))
                return 3
        return 0
    if cmd == "check-text":
        if not pl.on:
            warn_missing("paths", paths_file())
            return 0
        try:
            with open(rest[0], encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except (OSError, IndexError):
            sys.stderr.write("no-ai wall: cannot read the text file\n")
            return 3
        hit = text_names_listed_path(text, pl)
        if hit:
            sys.stderr.write("no-ai wall: the path list is unreadable\n" if hit == UNREADABLE
                             else "no-ai wall: the prompt names a path on the no-AI list (entry %d)\n" % pl.index_of(hit))
            return 3
        return 0
    sys.stderr.write("unknown command: %s\n" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

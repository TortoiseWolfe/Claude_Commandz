#!/usr/bin/env python3
"""whole-disk-search-guard.py: PreToolUse hook that refuses a search of a whole disk (find /, grep -r /, rg x ~).

Use when: a session is about to search from /, the whole home folder, /mnt, a drive under /mnt or /media with find, grep -r, rg,
fd, ag, ack, du, tree, ls -R, or with the Glob or Grep tool. One such search can starve the machine of memory.

stdin: {"tool_name": "Bash"|"Glob"|"Grep", "tool_input": {...}, "cwd": "..."}
deny: reason on stderr, exit 2.  allow: exit 0.  Anything it cannot read is refused (exit 2), never allowed.

What is refused: a recursive search whose root is exactly one of
  /   the real home folder (~, $HOME, ${HOME})   /mnt   /mnt/<one-letter drive>   /media
A path under those (~/repos/hub, /mnt/c/Users/x, /home/x/project) is an ordinary search and is allowed.

How the command line is read (every command word, not only the first):
  - split at ; & && || | |& newlines and ( ), look inside $( ), backticks, <( ), bash -c / sh -c / eval / su -c / env -S / flock -c,
    the body of a here-document run by a shell, and the command after find -exec and fd -x
  - look through sudo, doas, env, timeout, nice, ionice, nohup, setsid, stdbuf, time, command, exec, busybox, watch, flock, xargs
  - cd, pushd, env -C, sudo -D and fd --base-directory change the folder a relative path (find ., grep -r x) starts from; so does a
    variable set earlier on the line (X=/ ; find $X) and a for loop
  - every path argument is checked (find . /), //, /./ and /.. are normalised, and a glob under a root (/*, ~/*, /mnt/?) counts
  - the pattern and the values of flags (rg -g '*.py', grep --include '*.c', rg --files) are not taken for paths
  - find with -maxdepth 0 or 1, fd and tree with a depth of 0 or 1 only list the top level and are allowed; du always walks
What it does not see: a redirection or an assignment placed before an empty command word ($S >x find /), a variable default that is itself a variable (${X:-$HOME}) or holds a ~, an empty-but-set X in ${X:-/}, a variable
that is not set earlier on the line, OLDPWD or ~- used as a path, a brace list in a path (find {/,/tmp}), a pushd or popd stack (cd - is followed), a here-document opened inside a
quoted string, a variable set in a sub-shell or another pipeline stage, a path made by a command substitution other than $(pwd) and
$(echo X), a script file run by a shell,
a program that walks the disk itself (python, perl), a search run in another machine or container.
"""
import json
import os
import re
import sys

PRIV = {"$": "\ue000", "~": "\ue001", "*": "\ue002", "?": "\ue003", "[": "\ue004", "<": "\ue005", ">": "\ue006", "{": "\ue007"}
UNPRIV = {v: k for k, v in PRIV.items()}
ALL_SPECIAL = "$~*?[<>{"
MAX_DEPTH = 8


def protect(s, chars=ALL_SPECIAL):
    return "".join(PRIV[c] if c in chars else c for c in s)


def lit(s):
    return "".join(UNPRIV.get(c, c) for c in s)


def find_close(text, i):
    """text[i] is the first character after an opening parenthesis; return the index of its matching close (or len(text))."""
    depth, n = 1, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = text.find("'", i + 1)
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def lex(text):
    """Split shell text into ("w", word) and ("s", separator) items. Quoted or escaped special characters are protected
    (private-use stand-ins) so they are never read as a variable, a glob or a redirection. Command substitutions are returned in
    subs to be read as scripts of their own. Never raises on odd quoting: an unclosed quote runs to the end."""
    items, subs = [], []
    word, in_word = [], False
    n, i = len(text), 0

    def flush():
        nonlocal word, in_word
        if in_word:
            items.append(("w", "".join(word)))
        word, in_word = [], False

    while i < n:
        c = text[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            flush()
            items.append(("s", "\n"))
            i += 1
        elif c == "#" and not in_word:
            while i < n and text[i] != "\n":
                i += 1
        elif c == "\\":
            if i + 1 >= n:
                i += 1
            elif text[i + 1] == "\n":
                i += 2
            else:
                word.append(protect(text[i + 1]))
                in_word = True
                i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            word.append(protect(text[i + 1:] if j < 0 else text[i + 1:j]))
            in_word = True
            i = n if j < 0 else j + 1
        elif c == '"':
            in_word = True
            i += 1
            while i < n and text[i] != '"':
                d = text[i]
                if d == "\\" and i + 1 < n:
                    e = text[i + 1]
                    if e == "\n":
                        i += 2
                    elif e in '$`"\\':
                        word.append(protect(e, "$"))
                        i += 2
                    else:
                        word.append("\\")
                        i += 1
                elif d == "$" and text[i + 1:i + 2] == "(":
                    j = find_close(text, i + 2)
                    subs.append(text[i + 2:j])
                    word.append(protect(text[i:j + 1]))
                    i = j + 1
                elif d == "`":
                    j = text.find("`", i + 1)
                    j = n if j < 0 else j
                    subs.append(text[i + 1:j])
                    word.append(protect(text[i:j + 1], "$"))
                    i = j + 1
                else:
                    word.append(protect(d, "~*?[<>{"))
                    i += 1
            i += 1
        elif c == "$" and text[i + 1:i + 2] == "(":
            j = find_close(text, i + 2)
            subs.append(text[i + 2:j])
            word.append(protect(text[i:j + 1]))
            in_word = True
            i = j + 1
        elif c in "<>" and text[i + 1:i + 2] == "(":
            j = find_close(text, i + 2)
            subs.append(text[i + 2:j])
            word.append("\ue010")
            in_word = True
            i = j + 1
        elif c == "`":
            j = text.find("`", i + 1)
            j = n if j < 0 else j
            subs.append(text[i + 1:j])
            word.append(protect(text[i:j + 1], "$"))
            in_word = True
            i = j + 1
        elif c in ";()":
            flush()
            items.append(("s", c))
            i += 1
        elif c == "|":
            flush()
            if text[i + 1:i + 2] in ("|", "&"):
                items.append(("s", c + text[i + 1]))
                i += 2
            else:
                items.append(("s", "|"))
                i += 1
        elif c == "&":
            nxt = text[i + 1:i + 2]
            if (i > 0 and text[i - 1] in "<>") or nxt == ">":
                if nxt == ">" and not (i > 0 and text[i - 1] in "<>"):
                    flush()  # find /&>x: the & belongs to the redirection, not to the path
                word.append(c)
                in_word = True
                i += 1
            else:
                flush()
                if nxt == "&":
                    items.append(("s", "&&"))
                    i += 2
                else:
                    items.append(("s", "&"))
                    i += 1
        elif c in "<>":
            # a redirection ends the word before it (find />x is find / with output to x), unless that word is a file
            # descriptor number or the & of &>
            if in_word and not ("".join(word).isdigit() or "".join(word) == "&"):
                flush()
            j = i + 1
            while j < n and text[j] in "<>&":
                j += 1
            word.append(text[i:j])
            in_word = True
            flush()
            i = j
        else:
            word.append(c)
            in_word = True
            i += 1
    flush()
    return items, subs


HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|\\?([A-Za-z_0-9][\w.-]*))")
SHELL_WORD = re.compile(r"(?<![\w./-])(?:ba|da|z|k|a)?sh(?![\w-])")


def strip_heredocs(text):
    """Return (text without here-document bodies, [(body, run_by_a_shell, delimiter_was_quoted)])."""
    lines = text.split("\n")
    out, bodies, i = [], [], 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in HEREDOC.finditer(line):
            delim = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4)
            quoted = m.group(4) is None or "\\" in m.group(0)
            body = []
            while i < len(lines):
                cur = lines[i]
                i += 1
                if (cur.lstrip("\t") if m.group(1) else cur) == delim:
                    break
                body.append(cur)
            bodies.append(("\n".join(body), bool(SHELL_WORD.search(line[:m.start()])), quoted))
    return "\n".join(out), bodies


ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
REDIR = re.compile(r"^(?:\d+)?(?:>>|>\||<<<|<<-?|>&|<&|<>|&>>|&>|>|<)")
KEYWORDS = {"!", "{", "}", "if", "then", "else", "elif", "fi", "while", "until", "do", "done", "coproc", "function"}
SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "ash", "mksh", "fish"}
# wrapper: (short options that take a value, long options that take a value, positional words before the command)
WRAP = {
    "sudo": ("ughCprtTURD", {"user", "group", "host", "close-from", "prompt", "role", "type", "command-timeout", "chdir", "chroot", "other-user"}, 0),
    "doas": ("uC", set(), 0),
    "env": ("uCS", {"unset", "chdir", "split-string"}, 0),
    "timeout": ("sk", {"signal", "kill-after"}, 1),
    "nice": ("n", {"adjustment"}, 0),
    "ionice": ("cnpPu", {"class", "classdata", "pid", "pgid", "uid"}, 0),
    "nohup": ("", set(), 0), "setsid": ("", set(), 0), "command": ("", set(), 0), "exec": ("a", set(), 0),
    "builtin": ("", set(), 0), "busybox": ("", set(), 0), "unbuffer": ("", set(), 0), "chronic": ("", set(), 0),
    "stdbuf": ("ioe", {"input", "output", "error"}, 0),
    "time": ("fo", {"format", "output"}, 0),
    "watch": ("n", {"interval"}, 0),
    "flock": ("wE", {"timeout", "wait", "conflict-exit-code"}, 1),
    "xargs": ("adEILnPs", {"arg-file", "delimiter", "eof", "max-lines", "max-args", "max-procs", "max-chars", "process-slot-var"}, 0),
}
GREP_CMDS = {"grep", "egrep", "fgrep", "rgrep", "ggrep"}
GREP_LONG = {"regexp", "file", "max-count", "after-context", "before-context", "context", "devices", "directories", "exclude",
             "exclude-from", "exclude-dir", "include", "label", "binary-files", "group-separator"}
RG_SHORT = "eEfgjmMrtTABCd"
RG_LONG = {"regexp", "file", "glob", "iglob", "type", "type-not", "type-add", "type-clear", "max-depth", "maxdepth", "max-count",
           "max-columns", "max-filesize", "threads", "sort", "sortr", "color", "colors", "context", "after-context", "before-context",
           "replace", "encoding", "engine", "ignore-file", "pre", "pre-glob", "path-separator", "context-separator",
           "field-context-separator", "field-match-separator", "dfa-size-limit", "regex-size-limit", "hyperlink-format"}
AG_SHORT = "ABCGgmpW"
AG_LONG = {"depth", "ignore", "ignore-dir", "pager", "workers", "path-to-ignore", "file-search-regex", "max-count", "after",
           "before", "context", "type", "color-line-number", "color-match", "color-path"}
FD_SHORT = "eEtdjcSo"
FD_LONG = {"extension", "exclude", "type", "max-depth", "min-depth", "exact-depth", "threads", "color", "size", "changed-within",
           "changed-before", "owner", "ignore-file", "format", "search-path", "base-directory", "path-separator", "max-results",
           "batch-size"}
DU_CMDS = {"du", "ncdu", "gdu", "dust", "dua"}
DU_SHORT = "dBtXnI"
DU_LONG = {"max-depth", "block-size", "threshold", "exclude-from", "exclude", "files0-from", "time-style"}
LS_CMDS = {"ls": "wIT", "dir": "wIT", "vdir": "wIT", "exa": "LIst", "eza": "LIst", "lsd": ""}
LS_LONG = {"block-size", "format", "hide", "ignore", "indicator-style", "quoting-style", "sort", "time", "time-style", "tabsize",
           "width", "level", "depth", "ignore-glob", "color", "colour"}
TREE_LONG = {"charset", "filelimit", "sort", "timefmt", "fromfile", "ignore", "pattern"}


def parse_opts(args, short_val, long_val):
    """getopt-style split of a command's arguments into ([(name, raw value or None)], [positional words]). Words stay in their
    protected form; compare them through lit()."""
    opts, pos, i, n = [], [], 0, len(args)
    while i < n:
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if eq:
                pass
            elif name in long_val and i + 1 < n:
                i += 1
                val = args[i]
            else:
                val = None
            opts.append(("--" + name, val))
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                ch = a[j]
                if ch in short_val:
                    rest = a[j + 1:]
                    if rest:
                        val = rest
                    elif i + 1 < n:
                        i += 1
                        val = args[i]
                    else:
                        val = ""
                    opts.append((ch, val))
                    break
                opts.append((ch, None))
                j += 1
        else:
            pos.append(a)
        i += 1
    return opts, pos


def has_long(opts, full, minlen=3):
    return any(k.startswith("--") and len(k) - 2 >= minlen and full.startswith(k[2:]) for k, _ in opts)


def depth_ok(value):
    v = lit(value or "")
    return v.isdigit() and int(v) <= 1


def drop_redirects(words):
    out, i = [], 0
    while i < len(words):
        m = REDIR.match(words[i])
        if m:
            i += 1 if words[i][m.end():] else 2
        else:
            out.append(words[i])
            i += 1
    return out


class St:
    def __init__(self, cwd, variables=None):
        self.cwd = cwd
        self.old = None  # the folder cd - goes back to
        self.vars = variables if variables is not None else {}

    def clone(self):
        c = St(self.cwd, dict(self.vars))
        c.old = self.old
        return c


class Scanner:
    def __init__(self, home, cwd):
        self.home = home
        self.cwd = cwd
        self.homes = set()
        for h in (home, os.path.expanduser("~")):
            if h and h.startswith("/"):
                self.homes.add(self.norm(h))
                try:
                    self.homes.add(os.path.realpath(h))
                except OSError:
                    pass

    @staticmethod
    def norm(p):
        return os.path.normpath(re.sub(r"/{2,}", "/", p))

    def resolve(self, p, cwd):
        if not p.startswith("/"):
            p = (cwd or "/") + "/" + p
        return self.norm(p)

    def is_root(self, p):
        for q in (p, os.path.realpath(p)):
            if q in ("/", "/mnt", "/media") or re.fullmatch(r"/mnt/[A-Za-z]", q) or q in self.homes:
                return True
        return False

    def expand(self, w, st):
        s = w
        if s == "~" or s.startswith("~/"):
            s = self.home + s[1:]
        s = re.sub("\ue000\\(\\s*pwd\\s*\\)|`\\s*pwd\\s*`", lambda m: st.cwd, s)
        s = re.sub("\ue000\\(\\s*(?:echo|printf)\\s+([^()]*)\\)|`\\s*(?:echo|printf)\\s+([^`]*)`",
                   lambda m: (m.group(1) or m.group(2)).strip().strip("'\""), s)

        def var(m):
            name = m.group(1) or m.group(4)
            if name in st.vars:
                return st.vars[name]
            if name == "HOME":
                return self.home
            if name == "PWD":
                return st.cwd
            if m.group(2):  # ${X:-/}, ${X-/}, ${X:=/}, ${X=/}: an unset X is the text after the operator
                return m.group(3)
            return m.group(0)

        return re.sub(r"\$\{(\w+)(?:(:?[-=])([^}]*))?[^}]*\}|\$(\w+)", var, s)

    def root_hit(self, w, st):
        s = self.expand(w, st)
        m = re.search(r"[*?\[]", s)
        cand = s[:s.rfind("/", 0, m.start()) + 1] if m else s
        p = self.resolve(lit(cand), st.cwd)
        if self.is_root(p):
            return lit(w) if lit(w) == p else f"{lit(w)} ({p})"
        return None

    def targets(self, label, paths, st):
        if not paths:
            if self.is_root(self.norm(st.cwd)):
                return f"{label} with no path, started in {st.cwd}"
            return None
        for w in paths:
            hit = self.root_hit(w, st)
            if hit:
                return f"{label} from {hit}"
        return None

    # ---- reading a script -------------------------------------------------------------------------------------------------
    def scan_script(self, text, st, depth):
        if depth > MAX_DEPTH:
            return "a command nested too deeply to read"
        text, heredocs = strip_heredocs(lit(text))  # a script string is read by another shell, which sees its quotes removed
        for body, by_shell, quoted in heredocs:
            if by_shell:
                r = self.scan_script(body, st.clone(), depth + 1)
            elif not quoted:
                r = None
                for sub in lex(body)[1]:
                    r = r or self.scan_script(sub, st.clone(), depth + 1)
            else:
                r = None
            if r:
                return r
        items, subs = lex(text)
        for sub in subs:
            r = self.scan_script(sub, st.clone(), depth + 1)
            if r:
                return r
        stack, cur, prev = [], [], None
        for kind, val in items + [("s", "\n")]:
            if kind == "w":
                cur.append(val)
                continue
            if cur:
                r = self.run(cur, prev in ("|", "|&"), st, depth)
                if r:
                    return r
            cur = []
            if val == "(":
                stack.append(st.clone())
            elif val == ")" and stack:
                st = stack.pop()
            prev = val
        return None

    def strip_prefix(self, words, st):
        words, assigns = list(words), []
        while words:
            w = words[0]
            m = ASSIGN.match(w)
            if m:
                assigns.append((m.group(1), w[m.end():]))
                words.pop(0)
                continue
            rd = REDIR.match(w)
            if rd:
                del words[:1 if w[rd.end():] else 2]
                continue
            if w in KEYWORDS:
                words.pop(0)
                continue
            break
        if not words:
            for name, val in assigns:
                st.vars[name] = self.expand(val, st)
            return None
        return words

    def run(self, words, piped, st, depth):
        """Read one command (a list of words); return a reason to refuse it, or None."""
        if depth > MAX_DEPTH:
            return "a command nested too deeply to read"
        for _ in range(16):
            words = self.strip_prefix(words, st)
            if words is None:
                return None
            for _ in range(4):  # a command word made by a variable or by $(echo x); an empty one is dropped
                expanded = self.expand(words[0], st)
                if expanded == words[0]:
                    break
                words = expanded.split() + words[1:]
                if not words:
                    return None
            else:
                return "a command word that expands too many times to read"
            cmd = os.path.basename(lit(words[0]))
            args = drop_redirects(words[1:])
            if cmd in SHELLS:
                return self.shell(args, st, depth)
            if cmd in ("su", "runuser"):
                for k, v in parse_opts(args, "cgGuws", {"command", "group", "supp-group", "user", "shell"})[0]:
                    if k in ("c", "--command") and v is not None:
                        return self.scan_script(v, st.clone(), depth + 1)
                return None
            if cmd == "eval":
                return self.scan_script(" ".join(args), st.clone(), depth + 1)
            if cmd in ("cd", "pushd"):
                self.cd(args, st)
                return None
            if cmd in ("export", "declare", "typeset", "local", "readonly"):
                for a in args:
                    m = ASSIGN.match(a)
                    if m:
                        st.vars[m.group(1)] = self.expand(a[m.end():], st)
                return None
            if cmd == "for":
                if len(words) > 3 and lit(words[2]) == "in":
                    vals = words[3:]
                    pick = next((v for v in vals if self.root_hit(v, st)), vals[0])
                    st.vars[lit(words[1])] = self.expand(pick, st)
                return None
            if cmd == "command" and any(lit(a) in ("-v", "-V") for a in args):
                return None
            if cmd in WRAP:
                inner, st2, script = self.unwrap(cmd, args, st)
                if script is not None:
                    return self.scan_script(script, st2, depth + 1)
                if cmd == "xargs":
                    piped = True
                words, st = inner, st2
                continue
            return self.search(cmd, args, piped, st, depth)
        return "a chain of wrapper commands too long to read"

    def cd(self, args, st):
        rest = [a for a in args if lit(a) not in ("-L", "-P", "-e", "-@", "--")]
        before = st.cwd
        if not rest:
            st.cwd = self.home or st.cwd
        elif lit(rest[0]) != "-":
            st.cwd = self.resolve(lit(self.expand(rest[0], st)), st.cwd)
        elif st.old:
            st.cwd = st.old
        st.old = before

    def unwrap(self, cmd, args, st):
        """Return (the command the wrapper runs, the state it runs in, or a script string to read instead)."""
        short_val, long_val, npos = WRAP[cmd]
        st2, i, n, script = st.clone(), 0, len(args), None
        while i < n:
            a = args[i]
            if a == "--":
                i += 1
                break
            if cmd == "env" and ASSIGN.match(a):
                i += 1
                continue
            if a.startswith("--") and len(a) > 2:
                name, eq, val = a[2:].partition("=")
                if not eq and name in long_val and i + 1 < n:
                    i += 1
                    val = args[i]
                self.wrap_opt(cmd, name, val if (eq or name in long_val) else None, st2, True)
                if name in ("split-string",) and cmd == "env":
                    script = " ".join([val] + args[i + 1:])
                    return None, st2, script
                i += 1
                continue
            if a.startswith("-") and len(a) > 1:
                j, took = 1, False
                while j < len(a):
                    ch = a[j]
                    if ch in short_val:
                        rest = a[j + 1:]
                        if rest:
                            val = rest
                        elif i + 1 < n:
                            i += 1
                            val = args[i]
                        else:
                            val = ""
                        if cmd == "env" and ch == "S":
                            return None, st2, " ".join([val] + args[i + 1:])
                        self.wrap_opt(cmd, ch, val, st2, False)
                        break
                    if cmd == "flock" and ch == "c":
                        took = True
                    j += 1
                if cmd == "flock" and took and i + 1 < n:
                    return None, st2, args[i + 1]
                i += 1
                continue
            break
        i += npos
        inner = args[i:]
        if cmd == "flock" and len(inner) > 1 and lit(inner[0]) in ("-c", "--command"):
            return None, st2, inner[1]
        if cmd == "watch" and inner:
            return None, st2, " ".join(inner)
        return inner, st2, None

    def wrap_opt(self, cmd, name, val, st, is_long):
        if val is None:
            return
        if (cmd == "env" and name in ("C", "chdir")) or (cmd == "sudo" and name in ("D", "chdir")):
            st.cwd = self.resolve(lit(self.expand(val, st)), st.cwd)

    def shell(self, args, st, depth):
        i, n, has_c = 0, len(args), False
        while i < n:
            a = lit(args[i])
            if a == "--":
                i += 1
                break
            if a.startswith("--"):
                i += 2 if a in ("--rcfile", "--init-file") else 1
            elif a[:1] in "-+" and len(a) > 1:
                letters = a[1:]
                has_c = has_c or ("c" in letters and a[0] == "-")
                i += 2 if ("o" in letters or "O" in letters) else 1
            else:
                break
        if has_c and i < n:
            return self.scan_script(args[i], st.clone(), depth + 1)
        return None

    # ---- the search commands ----------------------------------------------------------------------------------------------
    def search(self, cmd, args, piped, st, depth):
        if cmd in ("find", "bfs", "bfind"):
            return self.find(cmd, args, st, depth)
        if cmd in ("fd", "fdfind"):
            return self.fd(args, st, depth)
        if cmd in GREP_CMDS:
            return self.grep(cmd, args, st)
        if cmd == "rg":
            return self.rg(args, piped, st)
        if cmd in ("ag", "ack", "ack-grep"):
            return self.ag(cmd, args, piped, st)
        if cmd in DU_CMDS:
            opts, pos = parse_opts(args, DU_SHORT, DU_LONG)
            if any(k in ("--help", "--version") for k, _ in opts):
                return None
            return self.targets(cmd, pos, st)  # du walks the whole tree whatever depth it prints
        if cmd == "tree":
            opts, pos = parse_opts(args, "LPIoHT", TREE_LONG)
            if any(k == "L" and depth_ok(v) for k, v in opts):
                return None
            return self.targets("tree", pos, st)
        if cmd in LS_CMDS:
            return self.ls(cmd, args, st)
        return None

    def find(self, cmd, args, st, depth):
        i, n, paths = 0, len(args), []
        while i < n:
            a = lit(args[i])
            if a in ("-H", "-L", "-P", "-E", "-X", "-x", "-s") or re.fullmatch(r"-O\d?", a):
                i += 1
            elif a == "-D":
                i += 2
            elif a == "-f" and i + 1 < n:
                paths.append(args[i + 1])
                i += 2
            else:
                break
        while i < n and not (lit(args[i]).startswith("-") or lit(args[i]) in ("(", ")", "!", ",")):
            paths.append(args[i])
            i += 1
        expr, maxd, j = args[i:], None, 0
        while j < len(expr):
            a = lit(expr[j])
            if a == "-maxdepth" and j + 1 < len(expr):
                maxd = expr[j + 1]
                j += 2
            elif a in ("-exec", "-execdir", "-ok", "-okdir"):
                k, inner = j + 1, []
                while k < len(expr) and lit(expr[k]) not in (";", "+"):
                    inner.append(expr[k])
                    k += 1
                r = self.run(inner, False, st.clone(), depth + 1)
                if r:
                    return r
                j = k + 1
            else:
                j += 1
        if maxd is not None and depth_ok(maxd):
            return None
        return self.targets(cmd, paths, st)

    def fd(self, args, st, depth):
        cut = next((k for k, a in enumerate(args) if lit(a) in ("-x", "-X", "--exec", "--exec-batch")), len(args))
        inner = []
        for t in args[cut + 1:]:
            if lit(t) == ";":
                break
            inner.append(t)
        if inner:
            r = self.run(inner, False, st.clone(), depth + 1)
            if r:
                return r
        opts, pos = parse_opts(args[:cut], FD_SHORT, FD_LONG)
        st2, paths = st, pos[1:]
        for k, v in opts:
            if k == "--search-path" and v:
                paths.append(v)
            elif k == "--base-directory" and v:
                st2 = st.clone()
                st2.cwd = self.resolve(lit(self.expand(v, st)), st.cwd)
        if any(k in ("d", "--max-depth", "--exact-depth") and depth_ok(v) for k, v in opts):
            return None
        return self.targets("fd", paths, st2)

    def grep(self, cmd, args, st):
        opts, pos = parse_opts(args, "efmABCdD", GREP_LONG)
        recursive = (cmd == "rgrep" or any(k in ("r", "R") for k, _ in opts) or has_long(opts, "recursive")
                     or has_long(opts, "dereference-recursive", 4))
        have_pattern = any(k in ("e", "f", "--regexp", "--file") for k, _ in opts)
        for k, v in opts:
            if (k == "d" or (k.startswith("--dir") and "--directories".startswith(k))) and lit(v or "") == "recurse":
                recursive = True
        if not recursive:
            return None
        return self.targets(f"{cmd} -r", pos if have_pattern else pos[1:], st)

    def rg(self, args, piped, st):
        opts, pos = parse_opts(args, RG_SHORT, RG_LONG)
        if any(k in ("--help", "-h", "--version", "-V", "--type-list") for k, _ in opts):
            return None
        files_mode = any(k == "--files" for k, _ in opts)
        have_pattern = any(k in ("e", "f", "--regexp", "--file") for k, _ in opts)
        if any(k in ("d", "--max-depth", "--maxdepth") and depth_ok(v) for k, v in opts):
            return None
        paths = pos if (files_mode or have_pattern) else pos[1:]
        if not paths and piped:
            return None  # rg reads what is piped into it
        return self.targets("rg", paths, st)

    def ag(self, cmd, args, piped, st):
        opts, pos = parse_opts(args, AG_SHORT, AG_LONG)
        files_mode = any(k == "g" or (cmd != "ag" and k == "f") for k, _ in opts)
        paths = pos if files_mode else pos[1:]
        if not paths and piped:
            return None
        return self.targets(cmd, paths, st)

    def ls(self, cmd, args, st):
        opts, pos = parse_opts(args, LS_CMDS[cmd], LS_LONG)
        names = {k for k, _ in opts}
        recursive = "R" in names or has_long(opts, "recursive") or has_long(opts, "recurse")
        if cmd != "ls" and cmd not in ("dir", "vdir"):
            recursive = recursive or "T" in names or has_long(opts, "tree")
        if "d" in names and cmd in ("ls", "dir", "vdir"):
            recursive = False
        if not recursive:
            return None
        if any(k in ("L", "--level", "--depth") and depth_ok(v) for k, v in opts):
            return None
        return self.targets(f"{cmd} -R", pos, st)


# ---- the Glob and Grep tools ----------------------------------------------------------------------------------------------
def check_glob_tool(scanner, tool_input, cwd):
    pattern, path = tool_input.get("pattern"), tool_input.get("path")
    if not isinstance(pattern, str) or not (path is None or isinstance(path, str)):
        return "the Glob input could not be read"
    st = St(cwd)
    base = scanner.expand(path, st) if path else cwd
    full = scanner.expand(pattern, st)
    if not (full.startswith("/")):
        full = base.rstrip("/") + "/" + full
    full = re.sub(r"/{2,}", "/", full)
    comps = full.split("/")
    k = next((n for n, c in enumerate(comps) if re.search(r"[*?\[{]", c)), None)
    if k is None:
        return None
    prefix = scanner.norm("/".join(comps[:k]) or "/")
    rest = comps[k:]
    if (len(rest) > 1 or "**" in rest[0]) and scanner.is_root(prefix):
        return f"Glob of {pattern} from {prefix}"
    return None


def check_grep_tool(scanner, tool_input, cwd):
    path = tool_input.get("path")
    if not (path is None or isinstance(path, str)):
        return "the Grep input could not be read"
    st = St(cwd)
    if not path:
        return None if not scanner.is_root(scanner.norm(cwd)) else f"Grep with no path, started in {cwd}"
    hit = scanner.root_hit(path, st)
    return f"Grep from {hit}" if hit else None


def refuse(payload, reason):
    record_guard_refusal(payload, "whole-disk-search")
    sys.stderr.write(f"BLOCKED: whole-disk search refused — {reason}. Search one project folder, not /, the whole home folder, "
                     f"/mnt, a drive under /mnt or /media.\n")
    return 2


def main():
    payload = None
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            return refuse({}, "the hook input is not a JSON object")
        tool = payload.get("tool_name")
        if tool not in ("Bash", "Glob", "Grep"):
            return 0
        tool_input = payload.get("tool_input")
        if not isinstance(tool_input, dict):
            return refuse(payload, "the tool input could not be read")
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd.startswith("/"):
            cwd = os.getcwd()
        home = os.environ.get("HOME") or os.path.expanduser("~")
        scanner = Scanner(home, cwd)
        if tool == "Bash":
            command = tool_input.get("command")
            if not isinstance(command, str):
                return refuse(payload, "the command could not be read")
            reason = scanner.scan_script(command, St(cwd), 0)
        elif tool == "Glob":
            reason = check_glob_tool(scanner, tool_input, cwd)
        else:
            reason = check_grep_tool(scanner, tool_input, cwd)
    except Exception as e:  # includes RecursionError: what cannot be read is refused, never allowed
        return refuse(payload if isinstance(payload, dict) else {}, f"the input could not be read ({type(e).__name__})")
    return refuse(payload, reason) if reason else 0


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("whole-disk-search-guard", rule, payload)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

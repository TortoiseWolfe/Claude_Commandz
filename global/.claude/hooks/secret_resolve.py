"""secret_resolve.py: resolve, then decide. An allow-proof for secret-guard rule G.

Rule G of secret-guard.py decides by WORDS in the command text: it looks for the mail token folder's name anywhere in the text and then tries to excuse the
places where text is only data. That is why a status line, a commit message or a grep pattern that merely names the folder keeps being refused (about 56 rule G
fixes in a week; see the lane's cause-and-design.md). This module decides by the FILES a command opens.

allow_proof(cmd) reads the command like a shell (one pass, real quote state) into simple commands. It returns (True, reason) only when
  - every simple command is one of a small table of commands whose operands it understands (readers, writers, git, gh, a script run, cd, echo ...);
  - every file operand resolves to a concrete real path (~ and $HOME expanded, globs matched against the real folder, symlinks followed) that is not the
    mail token's folder, nothing inside it, and (for a command that recurses) not a folder above it;
  - text operands (echo and printf arguments, a grep pattern, a commit message, a gh title or body) are never searched: they are data.
Anything else (an unknown command, an unresolved variable, a backtick, a compound command, a here-document fed to an interpreter, a script written by the same
call) gives (False, why), and the old rules decide as they do today. The module can therefore only turn a rule G refusal into an allow, never the reverse, and
the whole risk lives in the small table below, which is data and is tested row by row (tests/test_secret_resolve.py).
"""
import fnmatch
import glob as _glob
import os
import re

# A copy of the folder's name patterns that secret-guard.py (GMAIL_DIR) refuses, matched on a real path that exists (a copy of the token elsewhere).
NAME_HIT = re.compile(r"(?<![\w-])afa/gmail(?![\w-])|(?<![\w-])gmail/(?:token|client|calendar-token)[\w.-]*\.json")
MAX_LEN = 20000
MAX_CMDS = 200
MAX_MATCHES = 3000
MAX_DEPTH = 6


class Bail(Exception):
    """Something the module cannot read with certainty: no proof, the old rules decide."""


class Hit(Bail):
    """A file operand really resolves into the mail token's folder: a proven read, not a doubt (classify() tells the two apart)."""


class _Unknown:
    def __repr__(self):
        return "UNKNOWN"


UNKNOWN = _Unknown()


# ----------------------------------------------------------------------------------------------------------------------------------------------------
# Reading the command: words, redirections, simple commands
# ----------------------------------------------------------------------------------------------------------------------------------------------------

class Word:
    """parts: ('lit', text, quoted) | ('var', NAME, quoted) | ('sub', [Cmd], quoted) | ('num', [Cmd], quoted) (a $(( )) result, digits only).
    span: (start, end) in the command text for a top-level word, else None (a word inside a substitution is never exempt from the mention scan)."""
    def __init__(self):
        self.parts = []
        self.span = None

    def add(self, kind, val, quoted):
        if kind == "lit" and self.parts and self.parts[-1][0] == "lit" and self.parts[-1][2] == quoted:
            self.parts[-1] = ("lit", self.parts[-1][1] + val, quoted)
        else:
            self.parts.append((kind, val, quoted))

    def literal(self):
        """The text when the word is made of literal parts only, else None."""
        if all(p[0] == "lit" for p in self.parts):
            return "".join(p[1] for p in self.parts)
        return None

    def quoted_any(self):
        return any(p[2] for p in self.parts)

    def subs(self):
        for p in self.parts:
            if p[0] == "sub":
                yield p[1]
            elif p[0] == "num":
                for inner in p[1]:
                    yield inner


class Cmd:
    def __init__(self):
        self.assigns = []   # (name, Word)
        self.words = []     # Word list, words[0] is the command name
        self.redirs = []    # dicts: op, fd, target (Word|None), body (str|None), expands (bool)
        self.op = ""        # the operator that follows: ; && || | \n or "" at the end

    def empty(self):
        return not (self.assigns or self.words or self.redirs)


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_BREAK = " \t\n;&|<>()"


def _skip_heredoc_body(t, i, tag, dash):
    n = len(t)
    while i <= n:
        j = t.find("\n", i)
        line = t[i: j if j != -1 else n]
        if (line.lstrip("\t") if dash else line) == tag:
            return (j + 1) if j != -1 else n
        if j == -1:
            raise Bail("a here-document with no end line")
        i = j + 1
    raise Bail("a here-document with no end line")


def _read_heredoc_tag(t, j):
    """At j, just after << (and the optional -): returns (tag, quoted, index after the tag)."""
    n = len(t)
    while j < n and t[j] in " \t":
        j += 1
    if j >= n:
        raise Bail("a here-document with no tag")
    if t[j] in "'\"":
        k = t.find(t[j], j + 1)
        if k < 0:
            raise Bail("an unclosed quote in a here-document tag")
        if k + 1 < n and t[k + 1] not in _BREAK:
            raise Bail("a here-document tag with more word after its quote")
        return t[j + 1:k], True, k + 1
    k = j
    while k < n and t[k] not in _BREAK and t[k] not in "'\"\\$`":
        k += 1
    if k == j or (k < n and t[k] in "'\"\\$`"):
        raise Bail("a here-document tag that is not plain")
    return t[j:k], False, k


def _skip_dq(t, i):
    """i is just after an opening double quote; returns the index after the closing one."""
    n = len(t)
    while i < n:
        c = t[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i + 1
        if c == "`":
            raise Bail("a backtick")
        if c == "$" and t.startswith("$(", i):
            i = _find_close(t, i + 2, 1) + 1
            continue
        if c == "$" and t.startswith("${", i):
            j = t.find("}", i)
            if j < 0:
                raise Bail("an unclosed ${")
            i = j + 1
            continue
        i += 1
    raise Bail("an unclosed double quote")


def _find_close(t, i, depth):
    """i is just after $( (depth 1) or $(( (depth 2); returns the index of the closing parenthesis."""
    n = len(t)
    pend = []
    while i < n:
        c = t[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            j = t.find("'", i + 1)
            if j < 0:
                raise Bail("an unclosed single quote")
            i = j + 1
            continue
        if c == '"':
            i = _skip_dq(t, i + 1)
            continue
        if c == "`":
            raise Bail("a backtick")
        if c == "#" and (i == 0 or t[i - 1] in " \t\n;&|("):
            raise Bail("a comment inside a substitution")
        if c == "$" and t.startswith("$(", i):
            depth += 1
            i += 2
            continue
        if c == "$" and t.startswith("${", i):
            j = t.find("}", i)
            if j < 0:
                raise Bail("an unclosed ${")
            i = j + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        elif c == "<" and t.startswith("<<", i) and not t.startswith("<<<", i):
            j = i + 2
            dash = False
            if j < n and t[j] == "-":
                dash = True
                j += 1
            tag, _q, j = _read_heredoc_tag(t, j)
            pend.append((tag, dash))
            i = j
            continue
        elif c == "\n" and pend:
            i += 1
            for tag, dash in pend:
                i = _skip_heredoc_body(t, i, tag, dash)
            pend = []
            continue
        i += 1
    raise Bail("an unclosed substitution")


class _Lexer:
    def __init__(self, text, depth):
        if depth > MAX_DEPTH:
            raise Bail("substitutions nested too deep")
        self.t = text
        self.n = len(text)
        self.i = 0
        self.depth = depth

    # -- words
    def _dollar(self, word, quoted):
        """self.i is at a $; adds the part it makes."""
        t, i = self.t, self.i
        if t.startswith("$((", i):
            end = _find_close(t, i + 3, 2)
            if t[end - 1] != ")":
                raise Bail("a subshell inside $(( ))")
            inner = t[i + 3:end - 1]
            skeleton, subs = self._arith_skeleton(inner)
            if not re.fullmatch(r"[\d\s+\-*/%()]+", skeleton):
                raise Bail("arithmetic that is not plain numbers")
            word.add("num", subs, quoted)
            self.i = end + 1
            return
        if t.startswith("$(", i):
            end = _find_close(t, i + 2, 1)
            word.add("sub", parse(t[i + 2:end], self.depth + 1), quoted)
            self.i = end + 1
            return
        if t.startswith("${", i):
            m = re.compile(r"\$\{(" + _NAME.pattern + r")\}").match(t, i)
            if not m:
                raise Bail("a ${ } that is not a plain name")
            word.add("var", m.group(1), quoted)
            self.i = m.end()
            return
        m = re.compile(r"\$(" + _NAME.pattern + r")").match(t, i)
        if m:
            word.add("var", m.group(1), quoted)
            self.i = m.end()
            return
        if t.startswith("$'", i) or t.startswith('$"', i):
            raise Bail("a $'..' or $\"..\" word")
        if i + 1 < self.n and t[i + 1] in "?#$!-0123456789@*":
            word.add("var", "?", quoted)  # a special parameter: value unknown
            self.i = i + 2
            return
        word.add("lit", "$", quoted)
        self.i = i + 1

    def _arith_skeleton(self, inner):
        out, subs, k, n = [], [], 0, len(inner)
        while k < n:
            if inner.startswith("$(", k):
                end = _find_close(inner, k + 2, 1)
                cmds = parse(inner[k + 2:end], self.depth + 1)
                if not _numeric_sub(cmds):
                    raise Bail("a substitution inside $(( )) that is not known to print a number")
                subs.append(cmds)
                out.append("1")
                k = end + 1
            elif inner[k] in "$`'\"\\" or inner[k].isalpha() or inner[k] == "_":
                raise Bail("a name or quote inside $(( ))")
            else:
                out.append(inner[k])
                k += 1
        return "".join(out), subs

    def word(self):
        w = Word()
        t = self.t
        start = self.i
        try:
            return self._word(w, t)
        finally:
            if self.depth == 0:
                w.span = (start, self.i)

    def _word(self, w, t):
        while self.i < self.n:
            c = t[self.i]
            if c in _BREAK:
                break
            if c == "'":
                j = t.find("'", self.i + 1)
                if j < 0:
                    raise Bail("an unclosed single quote")
                w.add("lit", t[self.i + 1:j], True)
                self.i = j + 1
            elif c == '"':
                self.i += 1
                self._dq(w)
            elif c == "\\":
                if self.i + 1 >= self.n:
                    raise Bail("a trailing backslash")
                if t[self.i + 1] == "\n":
                    self.i += 2
                else:
                    w.add("lit", t[self.i + 1], True)
                    self.i += 2
            elif c == "`":
                raise Bail("a backtick")
            elif c == "$":
                self._dollar(w, False)
            else:
                w.add("lit", c, False)
                self.i += 1
        return w

    def _dq(self, w):
        t = self.t
        while self.i < self.n:
            c = t[self.i]
            if c == '"':
                self.i += 1
                if not w.parts or w.parts[-1][2] is not True:
                    w.add("lit", "", True)  # an empty "" is still a word
                return
            if c == "\\":
                if self.i + 1 >= self.n:
                    raise Bail("an unclosed double quote")
                nxt = t[self.i + 1]
                if nxt == "\n":
                    self.i += 2
                elif nxt in "$`\"\\":
                    w.add("lit", nxt, True)
                    self.i += 2
                else:
                    w.add("lit", "\\", True)
                    self.i += 1
            elif c == "`":
                raise Bail("a backtick")
            elif c == "$":
                self._dollar(w, True)
            else:
                w.add("lit", c, True)
                self.i += 1
        raise Bail("an unclosed double quote")

    # -- redirections
    def _redirect(self, cur, pending):
        t, n = self.t, self.n
        fd = None
        m = re.compile(r"(\d+)(?=[<>])").match(t, self.i)
        if m:
            fd = m.group(1)
            self.i = m.end()
        for op in ("&>>", "&>", ">>", ">&", ">|", "<<<", "<<-", "<<", "<&", "<>", ">", "<"):
            if t.startswith(op, self.i):
                break
        else:
            raise Bail("a redirection I cannot read")
        self.i += len(op)
        if op in ("<<", "<<-"):
            tag, quoted, j = _read_heredoc_tag(t, self.i)
            self.i = j
            r = {"op": "<<", "fd": fd, "target": None, "body": None, "tag": tag, "dash": op == "<<-", "expands": not quoted}
            cur.redirs.append(r)
            pending.append(r)
            return
        while self.i < n and t[self.i] in " \t":
            self.i += 1
        if self.i >= n or t[self.i] in "\n;&|()":
            raise Bail("a redirection with no target")
        if t[self.i] in "<>":
            raise Bail("process substitution")
        w = self.word()
        if op in (">&", "<&"):
            lit = w.literal()
            if lit is not None and re.fullmatch(r"\d+|-", lit):
                return  # a descriptor copy: no file
            raise Bail("a redirection to a word that is not a descriptor")
        cur.redirs.append({"op": op, "fd": fd, "target": w, "body": None, "expands": False})

    # -- commands
    def commands(self):
        t, n = self.t, self.n
        cmds, cur, pending = [], Cmd(), []

        def end(op):
            nonlocal cur
            if cur.empty():
                if op in ("&&", "||", "|", ";"):
                    raise Bail("an operator with no command before it")
            else:
                cur.op = op
                cmds.append(cur)
                if len(cmds) > MAX_CMDS:
                    raise Bail("too many commands")
            cur = Cmd()

        while True:
            while self.i < n and (t[self.i] in " \t" or t.startswith("\\\n", self.i)):
                self.i += 2 if t[self.i] == "\\" else 1
            if self.i >= n:
                break
            c = t[self.i]
            if c == "#":
                j = t.find("\n", self.i)
                self.i = n if j < 0 else j
                continue
            if c == "\n":
                self.i += 1
                for r in pending:
                    start = self.i
                    self.i = _skip_heredoc_body(t, self.i, r["tag"], r["dash"])
                    r["span"] = (start, self.i) if self.depth == 0 else None
                    body = t[start:self.i]
                    r["body"] = body[:body.rfind(r["tag"])] if body.endswith(r["tag"]) or body.endswith(r["tag"] + "\n") else body
                pending = []
                end("\n")
                continue
            two = t[self.i:self.i + 2]
            if two == "&>":
                self._redirect(cur, pending)
                continue
            if c in ";&|":
                if two == "&&":
                    op = "&&"
                elif two == "||":
                    op = "||"
                elif c == ";" and two == ";;":
                    raise Bail("a case terminator")
                elif two == "|&":
                    raise Bail("|&")
                elif c == "&":
                    raise Bail("a background command")
                else:
                    op = c
                self.i += len(op)
                end(op)
                continue
            if c in "<>" or (c.isdigit() and re.compile(r"\d+[<>]").match(t, self.i)):
                self._redirect(cur, pending)
                continue
            if c in "()":
                raise Bail("a subshell, group or function")
            w = self.word()
            if not w.parts:
                raise Bail("an empty word")
            if not cur.words:
                lit0 = w.parts[0][1] if w.parts[0][0] == "lit" and not w.parts[0][2] else None
                if lit0 and _ASSIGN.match(lit0):
                    name, _, rest = lit0.partition("=")
                    v = Word()
                    if rest:
                        v.add("lit", rest, False)
                    for p in w.parts[1:]:
                        v.add(*p)
                    cur.assigns.append((name, v))
                    continue
            cur.words.append(w)
        if pending:
            raise Bail("a here-document with no body")
        end("")
        return cmds


def parse(text, depth=0):
    return _Lexer(text, depth).commands()


# ----------------------------------------------------------------------------------------------------------------------------------------------------
# Resolving words to real paths and judging them
# ----------------------------------------------------------------------------------------------------------------------------------------------------

_FORBIDDEN_ENV = re.compile(
    r"^(HOME|PATH|IFS|ENV|BASH_ENV|CDPATH|PWD|OLDPWD|SHELL|SHELLOPTS|BASHOPTS|GLOBIGNORE|PS[0-9]|PROMPT_COMMAND|TMPDIR|PAGER|EDITOR|VISUAL|LANG|LC_\w*|"
    r"GIT_\w*|GH_\w*|GITHUB_\w*|LD_\w*|DYLD_\w*|PYTHON\w*|NODE\w*|PERL\w*|RUBY\w*|BASH\w*|SSH\w*|XDG_\w*|HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY|"
    r"http_proxy|https_proxy|all_proxy|no_proxy|CURL\w*|DOCKER\w*|COMPOSE\w*|TERM|USER|LOGNAME|MAIL\w*|TZ|COLUMNS|LINES)$")


class GmailJudge:
    """What counts as a hit: the mail token's folder (secret-guard's rule G). The default judge; its behaviour is the module's behaviour before judges existed."""
    def __init__(self, home, normalize=None):
        self.home_text = home
        self.normalize = normalize
        self.folder = os.path.realpath(os.path.join(home, ".config", "afa", "gmail"))
        self.marker = self.folder  # the path a glob that could reach the folder is read as landing on; hit() flags it

    def hit(self, real, recursive):
        """True when the real path is the folder, inside it, a copy of its token elsewhere, or (for a command that recurses) a folder above it."""
        f = self.folder
        if real == f or real.startswith(f + os.sep):
            return True
        if NAME_HIT.search(real):
            return True
        if recursive:
            r = real.rstrip(os.sep)
            if f == r or f.startswith(r + os.sep) or real == os.sep:
                return True
        return False

    def could_reach(self, p, recursive):
        """True when a glob pattern (absolute, read as text) could name the folder (or something inside it, or, for a command that recurses, a folder above it),
        whether or not the folder stands there today. A pattern the module cannot model (.. beside a glob, **) is read as reaching it."""
        segs = [s for s in p.split(os.sep) if s and s != "."]
        if ".." in segs or "**" in segs:
            return True
        segs = ["*" if "[" in s else s for s in segs]  # a bracket expression (class, collating, broken) is read as matching anything
        for folder in {self.folder, os.path.join(self.home_text or "", ".config", "afa", "gmail")}:
            fsegs = [s for s in folder.split(os.sep) if s]
            n = len(fsegs)
            if len(segs) >= n and all(fnmatch.fnmatchcase(fsegs[i], segs[i]) for i in range(n)):
                return True
            if recursive and len(segs) < n and all(fnmatch.fnmatchcase(fsegs[i], segs[i]) for i in range(len(segs))):
                return True
        return False

    def names(self, text):
        """True when the text names the folder or spells it with a glob anywhere (see mentions())."""
        return mentions(text, self.normalize)


class WallJudge:
    """What counts as a hit for the no-AI wall: a path the wall's list covers, a folder above a listed one (for a command that recurses), or a glob that could
    reach one. paths is the wall's own PathList (its match() and contains() decide); names_fn is the wall's text_names_listed_path bound to that list. The wall
    loads this file from its own folder only. docker: the judge reads `docker run` (see _cmd_docker); the Gmail judge does not, so the guard half is unchanged."""
    docker = True
    marker = "/.no-ai-wall-reach-marker"

    def __init__(self, paths, names_fn, protected=()):
        """protected: the wall's own files (the list, its folder's files). A call that opens one, or searches a folder above one, is no proof either: the wall's rule
        about the list being private config is a separate refusal, and the proof lets it pass only when it shows that no file the call opens is one of them."""
        self.paths = paths
        self.names_fn = names_fn
        self.protected = [os.path.realpath(x) for x in protected if x]

    def hit(self, real, recursive):
        if self.paths.status == "bad" or real == self.marker:
            return True
        if self.paths.match(real, "/"):
            return True
        if recursive and self.paths.contains(real, "/"):
            return True
        for p in self.protected:
            if real == p or (recursive and p.startswith(real.rstrip("/") + "/")) or real.startswith(p.rstrip("/") + "/"):
                return True
        return False

    def could_reach(self, p, recursive):
        if self.paths.status == "bad":
            return True
        segs = [s for s in p.split(os.sep) if s and s != "."]
        if ".." in segs or "**" in segs:
            return True
        for prot in self.protected:
            psegs = [s for s in prot.split(os.sep) if s]
            if len(segs) <= len(psegs) and (recursive or len(segs) == len(psegs)) and \
                    all(fnmatch.fnmatchcase(psegs[i], segs[i]) or fnmatch.fnmatchcase(psegs[i].lower(), segs[i].lower()) for i in range(len(segs))):
                return True

        def fits(sv, lits, i):
            seg = segs[i]
            if not any(ch in seg for ch in "*?[{"):
                return sv[i].fullmatch(seg) is not None
            lit = lits[i]
            if lit is None:
                return True  # a pattern against a listed pattern: read as matching
            return fnmatch.fnmatchcase(lit.lower(), seg.lower()) or fnmatch.fnmatchcase(lit, seg)

        for e in self.paths.entries:
            for variant, sv in zip(e.variants, e.segre):
                lits = [None if any(ch in s for ch in "*?[{") else s for s in variant.split("/") if s]
                n = len(sv)
                if len(segs) >= n and all(fits(sv, lits, i) for i in range(n)):
                    return True
                if recursive and len(segs) < n and all(fits(sv, lits, i) for i in range(len(segs))):
                    return True
        return False

    def names(self, text):
        return bool(self.names_fn(text))


class Ctx:
    def __init__(self, home, cwd, shadowed, judge=None):
        self.home = os.path.realpath(home) if home else ""
        self.home_text = home
        self.cwd = os.path.realpath(cwd) if cwd else os.getcwd()
        self.env = {}
        self.shadowed = shadowed
        self.written = set()
        self.scripts = []
        self.names = set()
        self.count = 0
        self.paths = 0
        self.judge = judge or GmailJudge(home)
        self.exempt = []        # (start, end) spans of the command text that are data for git or gh and need not pass the mention scan
        self.top = True         # False inside a substitution: its words have no span in the command text
        self.links = False      # ln, mv, pushd or popd came before this point
        self.fs_change = False  # mkdir, rm, rmdir, cp or install came before this point
        self.heredoc = False    # a here-document stands in the command: every storing tool name is then judged for a plant
        self.tree_change = False  # a git command that rewrites the working tree came before this point
        self._path_dirs = None

    def child(self):
        c = Ctx.__new__(Ctx)
        c.__dict__.update(self.__dict__)
        c.env = dict(self.env)
        c.top = False
        return c

    def exempt_span(self, span):
        if self.top and span:
            self.exempt.append(span)

    def path_dirs(self):
        if self._path_dirs is None:
            dirs = set()
            for d in os.environ.get("PATH", "").split(":"):
                try:
                    dirs.add(os.path.realpath(self.abs(d or ".")))
                except (OSError, ValueError):
                    pass
            self._path_dirs = dirs
        return self._path_dirs

    def value(self, name):
        if name == "HOME":
            return self.home_text
        v = self.env.get(name, UNKNOWN)
        return v

    # -- the judgement of one resolved path
    def hit(self, real, recursive):
        return self.judge.hit(real, recursive)

    def check_real(self, path, recursive, why=""):
        self.paths += 1
        try:
            real = os.path.realpath(path)
        except (OSError, ValueError):
            real = os.path.normpath(path)  # a name the system cannot resolve (too long) is not the folder
        if self.hit(real, recursive):
            raise Hit("%s resolves into or above the mail token's folder: %s" % (why or "a word", _short(real)))
        return real

    def abs(self, p):
        return p if os.path.isabs(p) else os.path.join(self.cwd, p)

    def _could_reach(self, p, recursive):
        return self.judge.could_reach(p, recursive)

    def globbed(self, pattern, recursive=False):
        p = self.abs(pattern)
        if _glob.has_magic(p):
            found = _glob.glob(p)
            if len(found) > MAX_MATCHES:
                raise Bail("a glob with too many matches")
            if self._could_reach(p, recursive):
                found.append(self.judge.marker)  # a pattern that can land on the folder is read as landing there, whatever stands in the folder today
            if found:
                return sorted(found)
        return [p]


def _short(p):
    return p if len(p) < 70 else "..." + p[-60:]


def _brace_risky(word):
    """True when the word, with its quoted parts and its variables read as one unknown character, could be a brace list or range the shell writes out as two
    words (g{"",}mail, {$A,x}, a{1..3}). The check runs over the whole word: a quote or a variable in the middle must not hide the braces from it."""
    s = ""
    for kind, val, quoted in word.parts:
        if kind == "lit":
            if not quoted:
                s += val
            else:
                s += "\1"
        else:
            s += "\1"
    return "{" in s and ("," in s or ".." in s)


def _strict_text(word, ctx):
    """The pattern text of a word that must be a path: quoted globs escaped, ~ and variables filled in. Bail on what is not known."""
    if _brace_risky(word):
        raise Bail("brace expansion in a path word")
    out = []
    for k, (kind, val, quoted) in enumerate(word.parts):
        if kind == "lit":
            if quoted:
                out.append(_glob.escape(val))
                continue
            if "{" in val and ("," in val or ".." in val):
                raise Bail("brace expansion in a path word")
            if k == 0 and val.startswith("~"):
                rest = val[1:]
                head = re.match(r"[^/]*", rest).group(0)
                if head:
                    raise Bail("~user")
                if not ctx.home_text:
                    raise Bail("no home")
                out.append(_glob.escape(ctx.home_text) + rest)
                continue
            out.append(val)
        elif kind == "var":
            v = ctx.value(val)
            if v is UNKNOWN:
                raise Bail("a variable (%s) whose value is not known" % val)
            if not quoted and (re.search(r"\s", v) or _glob.has_magic(v) or v == ""):
                raise Bail("a variable that would be split or globbed")
            out.append(_glob.escape(v))
        else:
            raise Bail("a command substitution where a path is expected")
    return "".join(out)


def _strict_paths(word, ctx, recursive=False, why="", write=False):
    """Resolve a word that is a file operand; judge every path it names. Returns the real paths."""
    pattern = _strict_text(word, ctx)
    if write == "redirect" and _glob.has_magic(pattern):
        raise Bail("a redirection to a glob")
    if write == "redirect" and (ctx.links or (ctx.fs_change and not os.path.isabs(pattern))):
        raise Bail("a redirected write after a link, a move or a folder change in the same command")
    reals = []
    cands = list(ctx.globbed(pattern, recursive))
    for rest in _stuck_rests(pattern):
        cands += ctx.globbed(rest, recursive)  # -F/path, -uf/path: the program may read what follows the option letters as the file
    for p in cands:
        real = ctx.check_real(p, recursive, why)
        reals.append(real)
        if write:
            if os.path.dirname(real) in ctx.path_dirs() or real in ctx.path_dirs():
                raise Bail("a write into a folder that PATH reads: it could plant a tool")
            ctx.written.add(real)
    return reals


_SPLIT = re.compile(r"[=@:,]")
_OPT_RUN = re.compile(r"-([A-Za-z0-9]*)")


def _stuck_rests(text):
    """Every text a short option may take as its value when the value is stuck on: for -uf/path the texts uf/path, f/path and /path (the text after each
    letter of the run of option letters, and after the run). A long option has none. A word of letters and digits only (-ftok, -n5) has them too: -ftok is
    the option f with the value tok, and tok may be a link to the token. A getopt program reads any of them as a file, so each is judged as a path as well
    as the whole word; a text that is no path into the folder costs nothing (blind re-review of PR 518, 5 Dec 2026: -uf$HOME/.., -qF$HOME/.., -nf$HOME/..)."""
    if not text.startswith("-") or text.startswith("--"):
        return []
    run = _OPT_RUN.match(text).end()
    if run > 64:
        raise Bail("a run of more than 64 option letters")  # every rest is globbed; a very long run would make the proof slow (review of PR 518)
    return [text[k:] for k in range(1, run + 1) if text[k:]]


def _loose_paths(word, ctx, recursive=True, why="", write=False):
    """A word that is data to a command the module does not read in detail (a script's argument, a git or gh word): it is judged only when, taken whole or
    split at = @ : or ',' (a --file=PATH, an @PATH, a REV:PATH), it IS a path into the folder; a sentence that names the folder is data. ~ and variables are
    filled in even inside quotes, since the program may expand them itself."""
    if _brace_risky(word):
        raise Bail("brace expansion in a word handed to a command")
    _split_hazard(word, ctx)  # an unquoted variable that holds a space is several words to the shell (review of PR 518, 5 Dec 2026)
    s = ""
    for kind, val, quoted in word.parts:
        if kind == "lit":
            s += val
        elif kind == "var":
            v = ctx.value(val)
            s += "\0" if v is UNKNOWN else v
        else:
            s += "\0"
    if "\0" in s:
        # a variable or substitution whose value is not known may be the folder, or a path into it (blind review of 4 Dec 2026, item 1)
        raise Bail("a word handed to a command holds a value the module cannot read")
    pieces = {s}
    pieces.update(_SPLIT.split(s))
    for rest in _stuck_rests(s):
        pieces.add(rest)
        pieces.update(_SPLIT.split(rest))
    for p in pieces:
        if not p:
            continue
        if p == "~" or p.startswith("~/"):
            p = (ctx.home_text or "") + p[1:]
        for q in ctx.globbed(p, recursive):
            real = ctx.check_real(q, recursive, why)
            if write:
                ctx.written.add(real)


# ----------------------------------------------------------------------------------------------------------------------------------------------------
# The table of commands the module understands
# ----------------------------------------------------------------------------------------------------------------------------------------------------

_SHORT = re.compile(r"-[A-Za-z0-9]+$")
_LONG = re.compile(r"--[A-Za-z][A-Za-z0-9-]*(=.*)?$", re.S)
_DENY_LONG = {"output", "compress-program", "files0-from", "temporary-directory", "tmpdir", "exec-path", "upload-pack", "receive-pack", "ext-diff",
              "textconv", "open-files-in-pager", "git-dir", "work-tree", "config-env", "exec", "dereference-recursive", "directories", "in-place"}

def _long_is(base, names):
    """getopt_long takes any unambiguous start of a long option for the whole name (--rec for --recursive), so a long option counts as one of names when it is
    the name or the start of one (security review of PR 518, 5 Dec 2026). Too wide a match only refuses more."""
    return bool(base) and any(n.startswith(base) for n in names)


DATA_CMDS = {"echo", "printf", "true", "false", ":", "sleep", "exit", "tr", "basename", "dirname", "seq", "uname", "whoami", "id", "hostname", "pwd", "wait"}
LOOSE_CMDS = {"date", "which", "mktemp"}

# name: (letters allowed (None = any), letters refused, letters that recurse, long names that recurse, writes its operands, stdin heredoc is data)
READERS = {
    "cat": (None, "", "", (), False), "head": (None, "", "", (), False), "tail": (None, "", "", (), False), "wc": (None, "", "", (), False),
    "ls": (None, "LH", "R", ("recursive",), False), "stat": (None, "", "", (), False), "diff": (None, "", "rN", ("recursive",), False),
    "cmp": (None, "", "", (), False), "uniq": (None, "", "", (), False), "cut": (None, "", "", (), False), "sort": (None, "oT", "", (), False),
    "nl": (None, "", "", (), False), "tac": (None, "", "", (), False), "md5sum": (None, "", "", (), False), "sha1sum": (None, "", "", (), False),
    "sha256sum": (None, "", "", (), False),
    "cp": ("pfvinu", "", "", (), True), "mkdir": ("pv", "", "", (), True), "touch": ("cam", "", "", (), True), "rm": ("fvi", "", "", (), True),
    "tee": ("ai", "", "", (), True), "chmod": ("", "", "", (), True),
}
GIT_SUBS = {"status", "log", "diff", "show", "branch", "add", "commit", "push", "pull", "fetch", "checkout", "switch", "restore", "worktree", "remote",
            "rev-parse", "merge-base", "ls-files", "ls-remote", "rev-list", "describe", "tag", "merge", "rebase", "reset", "cherry-pick", "stash", "apply",
            "blame", "shortlog", "diff-tree", "show-ref", "mv", "rm"}
# Git verbs known to leave the working tree's files alone. Any other verb counts as a rewrite of the tree (a new verb is a rewrite until it is listed here).
GIT_NO_TREE_SUBS = {"status", "log", "diff", "show", "rev-parse", "merge-base", "ls-files", "ls-remote", "rev-list", "describe", "show-ref", "blame",
                    "shortlog", "diff-tree", "add", "commit", "push", "fetch", "branch", "tag", "remote"}
# gh verbs known to leave the local checkout alone (gh pr merge and gh pr close can switch the branch and pull; gh pr create can push)
GH_NO_TREE = {("pr", v) for v in ("view", "list", "checks", "status", "diff", "comment", "edit", "ready", "review", "reopen")} | \
             {("issue", v) for v in ("view", "list", "status", "comment", "create", "close", "edit", "reopen")} | \
             {("run", v) for v in ("view", "list", "watch", "rerun")} | {("repo", "view"), ("repo", "list")} | {("release", "view"), ("release", "list")} | \
             {("workflow", "list"), ("workflow", "view")}
GIT_MESSAGE_SUBS = {"commit", "tag", "merge", "stash", "branch"}
BUILTINS = {"cd", "echo", "printf", "test", "[", "export", "true", "false", ":", "exit", "pwd", "wait"}
GIT_DATA_LONG = {"message", "author", "format", "pretty", "date", "since", "until", "grep", "committer", "subject", "reason", "m", "after", "before"}
GH_SUBS = {"pr": {"view", "list", "checks", "status", "diff", "comment", "create", "merge", "close", "edit", "ready", "review", "reopen"},
           "issue": {"view", "list", "status", "comment", "create", "close", "edit", "reopen"},
           "run": {"view", "list", "watch", "rerun"}, "repo": {"view", "list"}, "release": {"view", "list"}, "workflow": {"list", "view"}}
GH_DATA_FLAGS = {"body", "title", "subject", "jq", "template", "json", "repo", "base", "head", "label", "assignee", "reviewer", "milestone", "limit", "state",
                 "search", "author", "branch", "workflow", "status", "event", "commit", "user", "name"}
GH_DATA_LETTERS = set("btqRBHlaLsSAw")
INTERPRETERS = {"python3": r"[IuBEsSOq]", "python": r"[IuBEsSOq]", "bash": r"[exuvn]", "sh": r"[exuvn]", "node": "", "perl": "", "ruby": ""}
SED_PRINT = re.compile(r"(\d+|\$)(,(\+?\d+|\$))?[pd]")
SED_SUBST = re.compile(r"(\d+(,\d+)?)?s(?P<d>[/|#,])(?:(?!(?P=d))[^\\\n]|\\.)*(?P=d)(?:(?!(?P=d))[^\\\n]|\\.)*(?P=d)[gIip0-9]*")
AWK_PROG = (re.compile(r"\$\d+\s*(==|!=|<=|>=|<|>)\s*\d+"),
            re.compile(r"(NR|\$\d+)\s*(==|<=|>=|<|>)\s*\d+(\s*\{\s*print(\s+\$\d+)*\s*\})?"),
            re.compile(r"\{\s*print(\s+\$\d+(\s*,\s*\$\d+)*)?\s*\}"))


def _flag_kind(word):
    lit = word.literal()
    if lit is None or not lit.startswith("-") or lit == "-":
        return None, lit
    if lit == "--":
        return "dd", lit
    if _SHORT.match(lit):
        return "short", lit
    if _LONG.match(lit):
        return "long", lit
    return None, lit


def _analyze_subs(word, ctx):
    for sub in word.subs():
        child = ctx.child()
        _analyze(sub, child)
        # what the substitution did to the files (a link, a folder change, a git rewrite, a here-document) holds for the rest of the call, so it comes back up
        # (security review of 4 Dec 2026, item 1)
        ctx.links = ctx.links or child.links
        ctx.fs_change = ctx.fs_change or child.fs_change
        ctx.heredoc = ctx.heredoc or child.heredoc
        ctx.tree_change = ctx.tree_change or child.tree_change


def _numeric_sub(cmds):
    """True when a substitution's pipeline is of a shape that can only print line numbers: `grep -n PATTERN FILE` (exactly one file, or none and stdin), then
    `cut -d: -f1`, then optionally head or tail with a count. A filename or text from anywhere else could be run as a sed command (r FILE, w FILE)."""
    if not cmds or len(cmds) > 4 or any(c.assigns or c.redirs for c in cmds):
        return False
    if any(c.op not in ("|", "") for c in cmds) or cmds[-1].op != "":
        return False
    if any(p[0] not in ("lit", "var") for c in cmds for w in c.words for p in w.parts):
        return False  # a nested substitution is not read here
    words = [[w.literal() if w.literal() is not None else "\0" for w in c.words] for c in cmds]  # a variable word is a file operand, judged by the walk
    if any(not ws for ws in words):
        return False
    first = words[0]
    if first[0] != "grep" or "-n" not in first[1:]:
        return False
    flags = [w for w in first[1:] if w.startswith("-") and w != "--"]
    if any(f not in ("-n", "-i", "-E", "-F", "-w", "-x", "-m1") for f in flags):
        return False
    if len([w for w in first[1:] if not w.startswith("-")]) != 2:  # the pattern and exactly one file
        return False
    if len(cmds) < 2 or words[1] not in (["cut", "-d:", "-f1"], ["cut", "-d", ":", "-f1"]):
        return False
    for ws in words[2:]:
        if not (ws[0] in ("head", "tail") and len(ws) == 2 and re.fullmatch(r"-\d+|-n\d+", ws[1])):
            return False
    return True


def _skeleton(word):
    """A sed or awk program word with every $(( )) number and every line-number substitution written as 1. Any other command substitution or a variable inside
    a program is no proof: its text would be run as program (sed 'r FILE' reads a file), and what it prints is not known here."""
    s = ""
    for kind, val, quoted in word.parts:
        if kind == "lit":
            s += val
        elif kind == "num" or (kind == "sub" and _numeric_sub(val)):
            s += "1"
        else:
            raise Bail("a substitution or variable inside a program word")
    return s


def _cmd_reader(name, args, ctx, cmd):
    allow, deny, rec_letters, rec_long, writes = READERS[name]
    if name == "cp" and getattr(ctx.judge, "docker", False):
        allow, rec_letters = allow + "rRa", "rRa"  # the wall's judge reads a recursive copy (its source is opened whole); the Gmail judge never did
    recursive = name == "du"
    pos = []
    dd = False
    for w in args:
        kind, lit = (None, None) if dd else _flag_kind(w)
        if kind == "dd":
            dd = True
        elif kind == "short":
            letters = lit[1:]
            _loose_paths(w, ctx, why=name + " option letters")  # diff -Xtok: tok is a file the program reads
            if allow is not None and any(ch not in allow for ch in letters if not ch.isdigit()) or any(ch in deny for ch in letters):
                raise Bail("an option of %s the module does not read: %s" % (name, lit))
            if any(ch in rec_letters for ch in letters):
                recursive = True
        elif kind == "long":
            base, _, val = lit[2:].partition("=")
            if _long_is(base, _DENY_LONG) or allow is not None:
                raise Bail("a long option of %s the module does not read: %s" % (name, lit))
            if _long_is(base, rec_long):
                recursive = True
            if val:
                _loose_paths(_lit_word(val), ctx, why=name + " option value")
        else:
            if not dd:
                _computed_option_hazard(w, ctx, name)
            pos.append(w)
    if not pos and recursive:
        ctx.check_real(ctx.cwd, True, "the folder %s searches by default" % name)
    if name == "ls" and not pos:
        ctx.check_real(ctx.cwd, False, "the folder ls lists")
    if name == "uniq" and len(pos) > 1:
        raise Bail("uniq with an output operand writes that file")
    total = 0
    for w in pos:
        total += len(_strict_paths(w, ctx, recursive=recursive, why=name, write=writes))
    if name == "uniq" and total > 1:
        raise Bail("uniq with a word that is two operands writes the second")


def _lit_word(text):
    w = Word()
    w.add("lit", text, False)
    return w


def _cmd_test(args, ctx):
    for w in args:
        _loose_paths(w, ctx, recursive=False, why="test")


def _word_text(word, ctx):
    """The text a word makes with every known variable filled in; a NUL stands for a value the module cannot read."""
    s = ""
    for kind, val, quoted in word.parts:
        if kind == "lit":
            s += val
        elif kind == "var":
            v = ctx.value(val)
            s += "\0" if v is UNKNOWN else v
        else:
            s += "\0"
    return s


# grep long options read by their whole name: switches that take no value, and options whose value (always given with =) is data, never a path
_GREP_LONG_FLAG = {"ignore-case", "no-ignore-case", "invert-match", "word-regexp", "line-regexp", "count", "files-with-matches", "files-without-match",
                   "line-number", "no-filename", "with-filename", "only-matching", "quiet", "silent", "no-messages", "fixed-strings", "extended-regexp",
                   "perl-regexp", "basic-regexp", "null", "text", "initial-tab", "byte-offset", "line-buffered", "null-data", "color", "colour", "no-group-separator"}
_GREP_LONG_VALUE = {"include", "exclude", "exclude-dir", "context", "after-context", "before-context", "max-count", "label",
                    "group-separator", "binary-files"}


_GIT_NO_VALUE_LETTERS = set("aenqsvi")  # git commit and tag letters known to take no value
_GH_NO_VALUE_LETTERS = set("df")  # gh letters known to take no value (draft, fill)


def _value_letter_ends(letters, no_value_letters):
    """The next word is the value of a short option run only when every letter before the last is known to take no value: in -Fb the F owns the b, so the next word is no data word.
    Fails closed (the review of PR 518 and its automatic security review): a letter the module does not know is taken to own the rest, and the next word is then judged as a path."""
    return all(ch in no_value_letters for ch in letters[:-1])


def _split_hazard(word, ctx):
    """An unquoted variable or command substitution whose result may hold a space or a glob character is split into several words by the shell, so the word is not one word here."""
    for kind, val, quoted in word.parts:
        if kind == "sub" and not quoted:
            raise Bail("an unquoted command substitution may split into several words")
        if kind == "var" and not quoted:
            v = ctx.value(val)
            if v is UNKNOWN:
                raise Bail("an unquoted variable (%s) whose value is not known here may split into several words" % val)  # security review of PR 518: a value from outside the command
            if re.search(r"\s", v) or _glob.has_magic(v):
                raise Bail("a variable (%s) that would be split or globbed" % val)


def _computed_option_hazard(word, ctx, name):
    """A word spelled with a variable whose text starts with a dash is an option of the command, not a file: the module reads it only where it says so."""
    if all(kind == "lit" for kind, _v, _q in word.parts):
        return
    _split_hazard(word, ctx)
    text = _word_text(word, ctx)
    if text.startswith("-") and text != "-":
        raise Bail("a word of %s spelled with a variable makes an option" % name)


def _grep_takes_next_word_as_pattern(letters):
    """Short letters read the way getopt reads them: the first letter that takes a value ends the run; only a final e leaves the pattern to the next word."""
    for i, ch in enumerate(letters):
        if ch == "e":
            return i == len(letters) - 1
        if ch in "fABCmDd":
            return False
    return False


def _cmd_grep(name, args, ctx):
    # GNU grep takes -e and -f after a word too; then no operand is the pattern and every one is a file (review of 4 Dec 2026, item 2)
    # GNU grep reads its options wherever they stand, so -e or -f after the first word makes that word a file too (blind review of PR 518, 5 Dec 2026): every word
    # up to -- is read as the text it makes, and a short run whose first value-taking letter is e or f (-re., -e/x, -nf) gives the pattern
    has_pattern_option = False
    for w in args:
        lit = w.literal()
        if lit == "--":
            break
        text = _word_text(w, ctx)
        if lit is not None and lit.startswith("--") and _long_is(lit[2:].partition("=")[0], ("regexp", "file")):
            has_pattern_option = True
        elif text.startswith("-") and not text.startswith("--"):
            for ch in re.match(r"-([A-Za-z0-9]*)", text).group(1):
                if ch in "ef":
                    has_pattern_option = True
                    break
                if ch in "ABCmDd":
                    break
    recursive, pattern_seen, expect_pattern = False, has_pattern_option, False
    pos = []
    dd = False
    for w in args:
        if expect_pattern:
            expect_pattern = False
            _split_hazard(w, ctx)  # a value that splits (-e $P) is more than one word: the later ones are files
            continue
        kind, lit = (None, None) if dd else _flag_kind(w)
        if kind == "dd":
            dd = True
        elif kind == "short":
            letters = lit[1:]
            _loose_paths(w, ctx, why="grep option letters")  # -ftok: tok is the pattern file
            if "R" in letters or "d" in letters:
                raise Bail("grep -R or -d is not read")
            if "r" in letters:
                recursive = True
            if _grep_takes_next_word_as_pattern(letters):
                expect_pattern = True
                pattern_seen = True
            elif "e" in letters:
                pattern_seen = True  # -ePATTERN style: the rest of the word is the pattern
            if "f" in letters:
                pattern_seen = True
        elif kind == "long":
            base, _, val = lit[2:].partition("=")
            # Only the long options named here are read, by their whole name: getopt_long also takes the start of a name (--rec, --regex), and a value
            # option given without = takes the next word, whatever it looks like; neither is read (fresh blind review of PR 518, 5 Dec 2026)
            if base == "recursive":
                recursive = True
            elif base == "regexp":
                pattern_seen = True
                if not val:
                    expect_pattern = True
            elif base == "file":
                pattern_seen = True
                if val:
                    _loose_paths(_lit_word(val), ctx, why="grep --file")
            elif base in _GREP_LONG_VALUE:
                if not val:
                    raise Bail("grep --%s without = takes the next word as its value: not read" % base)
            elif base not in _GREP_LONG_FLAG:
                raise Bail("a long option of grep the module does not read: %s" % lit)
        else:
            if not dd:
                _split_hazard(w, ctx)
            text = None if dd else _word_text(w, ctx)
            if text is not None and text.startswith("\0") and not pattern_seen:
                raise Bail("the first operand of grep starts with a value the module cannot read: it may be an option")
            if text is not None and text.startswith("--") and not w.literal():
                raise Bail("a long option of grep spelled with a variable is not read")
            if text is not None and text.startswith("-") and text != "-":
                # a dash word that is no plain flag, spelled with a value stuck on or with a variable (-fFILE, -ePATTERN, -nf$HOME/.., -f"$HOME/..", $O$HOME/..): read as
                # the text it makes. Its option letters are read like a short flag's, the whole text and every text after the letters are judged as paths, and the
                # pattern is then given (PR 518, blind re-review and security review, 5 Dec 2026)
                letters = re.match(r"-([A-Za-z0-9]*)", text).group(1)
                if "R" in letters or "d" in letters:
                    raise Bail("grep -R or -d is not read")
                if "r" in letters:
                    recursive = True
                if re.fullmatch(r"-[A-Za-z0-9]*", text) and _grep_takes_next_word_as_pattern(letters):
                    expect_pattern = True
                _loose_paths(w, ctx, why="grep option value")
                pattern_seen = True
                continue
            if not pattern_seen:
                pattern_seen = True  # the first operand is the pattern: data, never searched
                continue
            pos.append(w)
    if recursive and not pos:
        ctx.check_real(ctx.cwd, True, "the folder grep -r searches by default")
    for w in pos:
        _strict_paths(w, ctx, recursive=recursive, why="grep")


def _cmd_sed(args, ctx):
    pos, dd, inplace = [], False, False
    for w in args:
        kind, lit = (None, None) if dd else _flag_kind(w)
        if kind == "dd":
            dd = True
        elif kind == "short":
            if any(ch not in "nEirsz" for ch in lit[1:]):
                raise Bail("an option of sed the module does not read: %s" % lit)
            if "i" in lit[1:]:
                inplace = True
        elif kind == "long":
            raise Bail("a long option of sed")
        else:
            pos.append(w)
    if not pos:
        raise Bail("sed with no program")
    prog = _skeleton(pos[0])
    if not (SED_PRINT.fullmatch(prog) or SED_SUBST.fullmatch(prog)):
        raise Bail("a sed program the module does not read")
    for w in pos[1:]:
        _strict_paths(w, ctx, why="sed", write=inplace)


def _cmd_awk(args, ctx):
    pos, expect_sep = [], False
    for w in args:
        if expect_sep:
            expect_sep = False
            continue
        lit = w.literal()
        if lit == "-F":
            expect_sep = True
        elif lit is not None and lit.startswith("-F"):
            continue
        elif lit is not None and lit.startswith("-"):
            raise Bail("an option of awk the module does not read")
        else:
            pos.append(w)
    if not pos:
        raise Bail("awk with no program")
    prog = _skeleton(pos[0]).strip()
    if not any(p.fullmatch(prog) for p in AWK_PROG):
        raise Bail("an awk program the module does not read")
    for w in pos[1:]:
        _strict_paths(w, ctx, why="awk")


def _exempt_heredocs(cmd, ctx):
    for r in cmd.redirs:
        if r["op"] == "<<":
            ctx.exempt_span(r.get("span"))


def _cmd_git(args, ctx, cmd):
    if not args:
        raise Bail("git with no subcommand")
    sub = args[0].literal()
    if sub is None or sub not in GIT_SUBS:
        raise Bail("a git subcommand the module does not read")
    if sub not in GIT_NO_TREE_SUBS:
        ctx.tree_change = True  # a script file may be written or replaced here: one run later in the same call is not read
    lits = [w.literal() for w in args]
    if sub in GIT_MESSAGE_SUBS and any(lits[k] in ("-F", "--file") and lits[k + 1:k + 2] == ["-"] for k in range(len(lits))):
        _exempt_heredocs(cmd, ctx)  # the body of `git commit -F - <<'EOF'` is the message: git stores it and never runs it
    skip, dd = False, False
    for w in args[1:]:
        _split_hazard(w, ctx)  # a skipped data word or an option value may still split into more words, one of them a file option (review of PR 518)
        if skip:
            skip = False
            ctx.exempt_span(w.span)  # a message word is data
            continue
        kind, lit = (None, None) if dd else _flag_kind(w)
        if kind == "dd":
            dd = True
        elif kind == "short":
            _loose_paths(w, ctx, why="git option letters")  # -Ftok: the text after a letter may be a file (a link to the token is no letter run)
            if sub in GIT_MESSAGE_SUBS and (lit.endswith("m") or (lit.endswith("C") and sub == "commit")) and _value_letter_ends(lit[1:], _GIT_NO_VALUE_LETTERS):
                skip = True  # -m MESSAGE (or -C COMMIT): data, never searched
        elif kind == "long":
            base, _, val = lit[2:].partition("=")
            if _long_is(base, _DENY_LONG):
                raise Bail("a long option of git the module does not read: %s" % lit)
            if base in GIT_DATA_LONG:
                skip = not val
                if val:
                    ctx.exempt_span(w.span)
            elif val:
                _loose_paths(_lit_word(val), ctx, why="git option value")
        else:
            _loose_paths(w, ctx, why="git")


def _cmd_gh(args, ctx, cmd):
    if len(args) < 2:
        raise Bail("gh with no subcommand")
    a, b = args[0].literal(), args[1].literal()
    if a not in GH_SUBS or b not in GH_SUBS[a]:
        raise Bail("a gh subcommand the module does not read")
    if (a, b) not in GH_NO_TREE:
        ctx.tree_change = True  # gh pr merge or close may switch the local branch and pull
    lits = [w.literal() for w in args]
    if any(lits[k] in ("--body-file", "-F") and lits[k + 1:k + 2] == ["-"] for k in range(len(lits))):
        _exempt_heredocs(cmd, ctx)  # gh posts the body text and never runs it
    skip, dd = False, False
    for w in args[2:]:
        _split_hazard(w, ctx)  # same as git: a skipped word may split into more words
        if skip:
            skip = False
            ctx.exempt_span(w.span)
            continue
        kind, lit = (None, None) if dd else _flag_kind(w)
        if kind == "dd":
            dd = True
        elif kind == "short":
            _loose_paths(w, ctx, why="gh option letters")
            if lit[-1] in GH_DATA_LETTERS and _value_letter_ends(lit[1:], _GH_NO_VALUE_LETTERS):
                skip = True
        elif kind == "long":
            base, _, val = lit[2:].partition("=")
            if base in GH_DATA_FLAGS:
                skip = not val
                if val:
                    ctx.exempt_span(w.span)
            elif val:
                _loose_paths(_lit_word(val), ctx, why="gh option value")
        else:
            _loose_paths(w, ctx, why="gh")


# docker run: only the HOST side opens files. The sources of -v and --mount type=bind (a mounted folder is opened whole, so recursive) and the --env-file are
# judged; the image, the container's own program and its quoted script are not host commands and are never searched. Everything unclear is no proof.
_DOCKER_FLAGS = {"--rm", "-i", "-t", "-d", "--init", "--read-only", "--interactive", "--tty", "--detach", "--no-healthcheck", "-it", "-ti", "-dit", "-id", "-di"}
_DOCKER_IGNORED_VALUES = {"-e", "--env", "-w", "--workdir", "--name", "-p", "--publish", "-u", "--user", "--entrypoint", "--network", "--net", "-m", "--memory",
                          "--cpus", "-h", "--hostname", "--label", "-l", "--restart", "--shm-size", "--tmpfs", "--platform", "--pull", "--add-host", "--ulimit",
                          "--log-driver", "--group-add", "--dns", "--stop-timeout", "--cpuset-cpus", "--pids-limit", "--expose", "--ip", "--stop-signal"}
_MOUNT_KEYS = {"type", "source", "src", "target", "dst", "destination", "readonly", "ro", "volume-nocopy", "bind-propagation", "bind-nonrecursive",
               "tmpfs-size", "tmpfs-mode"}  # a key outside this set (volume-opt, volume-driver, volume-subpath ...) gives no proof
_DOCKER_FILE_VALUES = {"--env-file", "--label-file", "--cidfile"}  # a host file the client reads (or, for --cidfile, writes)
_DOCKER_NAMED_VOLUME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_DOCKER_SOCKET_FOLDERS = {"/", "/var", "/var/run", "/run"}


def _docker_text(word, ctx, why):
    text = _set_env("X", word, ctx)
    if text is UNKNOWN:
        raise Bail("%s: a word whose value the module does not know" % why)
    if _glob.has_magic(text) or "{" in text:
        raise Bail("%s: a glob or brace in the word" % why)
    return text


def _docker_host_source(src, ctx, why):
    if _DOCKER_NAMED_VOLUME.fullmatch(src):
        return  # a named volume is not a host path
    if not (src.startswith("/") or src.startswith("./") or src.startswith("../") or src in (".", "..")):
        raise Bail("%s: a source that is neither a rooted path nor a volume name" % why)
    real = ctx.check_real(ctx.abs(src), True, why)
    if real in _DOCKER_SOCKET_FOLDERS or os.path.basename(real) == "docker.sock" or real.startswith("/var/run/docker") or real.startswith("/run/docker"):
        raise Bail("%s: a mount of the Docker socket or a folder that holds it" % why)


def _cmd_docker(args, ctx, cmd):
    if not args or args[0].literal() not in ("run", "create"):
        raise Bail("docker with a verb the module does not read")
    i = 1
    while i < len(args):
        w = args[i]
        kind, lit = _flag_kind(w)
        if kind is None:
            if lit is not None and lit.startswith("-"):
                raise Bail("a docker option the module does not read")
            break  # the image: everything after it is the container's own program and arguments
        if kind == "dd":
            raise Bail("docker run with --")
        base, eq, val = lit.partition("=") if kind == "long" else (lit, "", "")
        if lit in _DOCKER_FLAGS:
            i += 1
            continue
        if base in _DOCKER_IGNORED_VALUES or base in _DOCKER_FILE_VALUES or base in ("-v", "--volume", "--mount"):
            if eq:
                value_word, step = None, 1
            else:
                if i + 1 >= len(args):
                    raise Bail("a docker option with no value")
                value_word, step = args[i + 1], 2
            if base in _DOCKER_IGNORED_VALUES:
                i += step
                continue
            if value_word is None:
                value_word = _lit_word(val)
            text = _docker_text(value_word, ctx, "docker " + base)
            if base in _DOCKER_FILE_VALUES:
                ctx.check_real(ctx.abs(text), False, "docker " + base)
            elif base == "--mount":
                if '"' in text or "'" in text:
                    raise Bail("a quoted --mount value")
                if any(ch.isspace() or ord(ch) < 32 for ch in text):  # Docker reads one CSV record: a newline or control character could end it early
                    raise Bail("a --mount value with a space or a control character")
                # Docker lowercases every --mount key, so Type=bind is a bind mount. Read the same way, and give no proof for a key given twice, a
                # key with no value, a key the module does not know, or a space in a key or value.
                fields = {}
                for item in text.split(","):
                    if not item:
                        continue
                    key, eq, val = item.partition("=")
                    key = key.lower()
                    if not eq or key != key.strip() or val != val.strip() or key not in _MOUNT_KEYS or key in fields:
                        raise Bail("a --mount key the module does not read")
                    fields[key] = val
                typ = fields.get("type", "volume").lower()
                if typ == "bind":
                    src = fields.get("source") or fields.get("src")
                    if not src:
                        raise Bail("a bind mount with no source")
                    _docker_host_source(src, ctx, "docker --mount source")
                elif typ == "tmpfs":
                    pass
                elif typ == "volume" and "volume-opt" not in fields and "volume-driver" not in fields:
                    pass
                else:
                    raise Bail("a --mount type the module does not read")
            else:  # -v SRC:DST[:opts]
                src = text.split(":", 1)[0]
                if not src:
                    raise Bail("a -v with no source")
                _docker_host_source(src, ctx, "docker -v source")
            i += step
            continue
        raise Bail("a docker option the module does not read: %s" % base)  # --privileged, --volumes-from, --pid, --device, --cap-add ... all end here
    if i >= len(args):
        raise Bail("docker run with no image")
    for w in args[i + 1:]:
        if not any(p[0] == "sub" or p[0] == "num" for p in w.parts):
            ctx.exempt_span(w.span)  # the container's program text is not a host command


def _cmd_script(name, args, ctx, cmd):
    letters = INTERPRETERS[name]
    check_only = name in ("bash", "sh") and any(w.literal() and w.literal().startswith("-") and "n" in w.literal() for w in args)
    i = 0
    while i < len(args):
        kind, lit = _flag_kind(args[i])
        if kind == "dd":
            i += 1
            break
        if kind == "short" and letters and all(re.fullmatch(letters, ch) for ch in lit[1:]):
            i += 1
            continue
        if kind is not None:
            raise Bail("an option of %s the module does not read: %s" % (name, lit))
        break
    if i >= len(args):
        raise Bail("%s with no script file" % name)
    if args[i].literal() == "-":
        raise Bail("%s - runs its standard input" % name)
    if ctx.tree_change:
        raise Bail("a script run after git rewrote the working tree")
    if any(r["op"] == "<<" for r in cmd.redirs):
        raise Bail("a here-document fed to an interpreter")
    reals = _strict_paths(args[i], ctx, why="the script file")
    if len(reals) != 1 or not os.path.isfile(reals[0]):
        raise Bail("the script file is not an existing file")
    if not check_only:
        ctx.scripts.append(reals[0])
    for w in args[i + 1:]:
        if check_only:
            _strict_paths(w, ctx, why=name)
        else:
            _loose_paths(w, ctx, why="a script argument")


def _cmd_cd(args, ctx):
    if os.environ.get("CDPATH"):
        raise Bail("CDPATH is set: a cd may go to another folder")
    pos = []
    for w in args:
        kind, lit = _flag_kind(w)
        if kind == "short" and lit in ("-L", "-P"):
            continue
        if lit == "-":
            raise Bail("cd -")
        if kind is not None:
            raise Bail("an option of cd")
        pos.append(w)
    if len(pos) > 1:
        raise Bail("cd with two words")
    if not pos:
        raise Bail("a bare cd (to the home folder)")
    else:
        if ".." in (pos[0].literal() or "").split("/"):
            raise Bail("a cd with .. in it")
        text = _strict_text(pos[0], ctx)
        if not (text.startswith("/") or text in (".", "..") or text.startswith("./") or text.startswith("../")):
            # the shell looks a word that is not rooted up in its own CDPATH, which this process cannot see (security review of 4 Dec 2026, item 3)
            raise Bail("a cd to a word that is not rooted (/, ./ or ../): the shell's CDPATH may send it elsewhere")
        reals = _strict_paths(pos[0], ctx, why="cd")
        if len(reals) != 1:
            raise Bail("cd into a glob")
        target = reals[0]
    if not os.path.isdir(target):
        raise Bail("cd into a folder that does not exist")
    if target == ctx.home:
        raise Bail("a cd to the home folder itself")
    ctx.cwd = target


def _set_env(name, value_word, ctx):
    if _FORBIDDEN_ENV.match(name):
        raise Bail("an assignment to %s changes how names or paths are read" % name)
    v = ""
    for k, (kind, val, quoted) in enumerate(value_word.parts):
        if kind == "lit":
            if k == 0 and not quoted and val.startswith("~") and (len(val) == 1 or val[1] == "/"):
                val = (ctx.home_text or "") + val[1:]
            elif k == 0 and not quoted and val.startswith("~"):
                return UNKNOWN  # ~user is another person's home, which the module does not look up
            v += val
        elif kind == "var":
            x = ctx.value(val)
            if x is UNKNOWN:
                return UNKNOWN
            v += x
        else:
            return UNKNOWN
    return v


def _command(c, ctx):
    ctx.count += 1
    for _, w in c.assigns:
        _analyze_subs(w, ctx)
    for w in c.words:
        _analyze_subs(w, ctx)
    for r in c.redirs:
        if r["target"] is not None:
            _analyze_subs(r["target"], ctx)
        if r["op"] == "<<":
            ctx.heredoc = True
            if r["expands"] and r["body"] and ("$" in r["body"] or "`" in r["body"]):
                raise Bail("a here-document that expands")
    # redirections: a target is a file operand; a write is remembered so a script written here is not trusted
    for r in c.redirs:
        if r["op"] == "<<":
            continue
        if r["op"] == "<<<":
            continue
        _strict_paths(r["target"], ctx, why="a redirection", write="redirect" if r["op"] not in ("<",) else False)
    if not c.words:
        for name, w in c.assigns:
            ctx.env[name] = _set_env(name, w, ctx)
        return
    for name, _w in c.assigns:
        if _FORBIDDEN_ENV.match(name):
            raise Bail("a %s=.. prefix changes how names or paths are read" % name)
    name = c.words[0].literal()
    if name is None or "/" in name or len(c.words[0].parts) != 1 or c.words[0].parts[0][2]:
        raise Bail("a command name that is not a plain word")
    args = c.words[1:]
    if name == "timeout":
        if len(args) < 2 or not re.fullmatch(r"\d+[smhd]?", args[0].literal() or ""):
            raise Bail("timeout the module does not read")
        if args[1].literal() in ("cd", "export", "pushd", "popd", "exit", "source", ".", "eval", "exec", "set", "unset", "alias", "unalias", "hash", "umask", "read"):
            raise Bail("timeout in front of a shell builtin")
        inner = Cmd()
        inner.words, inner.redirs, inner.assigns = args[1:], c.redirs, []
        c2 = inner
        ctx.count -= 1
        return _command_named(c2, ctx)
    return _command_named(c, ctx)


def _command_named(c, ctx):
    name = c.words[0].literal()
    if name is None or "/" in name:
        raise Bail("a command name that is not a plain word")
    args = c.words[1:]
    if name in ("ln", "mv", "pushd", "popd"):
        ctx.links = True   # a link or a move can turn a later path into another folder
    if name in ("mkdir", "rm", "rmdir", "cp", "install"):
        ctx.fs_change = True  # a folder made or removed in front of a relative write is not there for the module to look at
    if name not in BUILTINS:
        ctx.names.add(name)  # a builtin cannot be shadowed by a file on PATH; every other name can
    has_here = any(r["op"] == "<<" for r in c.redirs)
    if name in INTERPRETERS or re.fullmatch(r"python3\.\d+", name):
        return _cmd_script("python3" if name.startswith("python3.") else name, args, ctx, c)
    if has_here and name not in READERS and name not in ("grep", "egrep", "fgrep", "sed", "awk", "git", "gh", "cat", "tr", "test"):
        raise Bail("a here-document fed to a command the module does not read")
    if name in DATA_CMDS:
        return
    if name == "cd":
        return _cmd_cd(args, ctx)
    if name == "export":
        for w in args:
            lit = w.parts[0][1] if w.parts and w.parts[0][0] == "lit" and not w.parts[0][2] else ""
            if not _ASSIGN.match(lit):
                raise Bail("export of a name")
            nm, _, rest = lit.partition("=")
            v = Word()
            if rest:
                v.add("lit", rest, False)
            for p in w.parts[1:]:
                v.add(*p)
            ctx.env[nm] = _set_env(nm, v, ctx)
        return
    if name in READERS:
        return _cmd_reader(name, args, ctx, c)
    if name in ("grep", "egrep", "fgrep"):
        return _cmd_grep(name, args, ctx)
    if name == "sed":
        return _cmd_sed(args, ctx)
    if name == "awk":
        return _cmd_awk(args, ctx)
    if name in ("test", "["):
        return _cmd_test(args, ctx)
    if name in LOOSE_CMDS:
        for w in args:
            _loose_paths(w, ctx, why=name)
        return
    if name == "git":
        return _cmd_git(args, ctx, c)
    if name == "gh":
        return _cmd_gh(args, ctx, c)
    if name == "docker" and getattr(ctx.judge, "docker", False):
        return _cmd_docker(args, ctx, c)
    raise Bail("a command the module does not know: %s" % name)


def _analyze(cmds, ctx):
    has_cd = any(c.words and c.words[0].literal() == "cd" for c in cmds)
    if has_cd and any(c.op in ("||", "|") for c in cmds):
        raise Bail("a cd beside || or a pipe: it may or may not run, so a relative word could mean either folder")
    prev_pipe = False
    prev_op, prev_name = ";", None
    for c in cmds:
        name = c.words[0].literal() if c.words else None
        if has_cd and name == "cd" and (c.op == "|" or prev_pipe):
            raise Bail("a cd inside a pipeline")
        # A command that changes what later words mean (a cd, an export, a bare assignment) must be one that surely runs in this shell: not after && or ||
        # (the left side decides whether it runs) and not inside a pipeline or in the background (a subshell). `cd A && cd B` is the one chain read, since a
        # cd that cannot run ends the whole && list and A was found to exist. (review of 4 Dec 2026, items 1 and 2)
        if not c.words or name in ("cd", "export"):
            chained = prev_op == "&&" and name == "cd" and prev_name == "cd"
            if (prev_op in ("&&", "||", "|", "&") and not chained) or c.op in ("|", "&"):
                raise Bail("a cd, export or assignment that may not run in this shell (after &&, ||, in a pipe or in the background)")
        _command(c, ctx)
        prev_pipe = c.op == "|"
        prev_op, prev_name = c.op, name


def _check_scripts(ctx):
    for s in ctx.scripts:
        if s in ctx.written:
            raise Bail("a script this same call writes is then run")


NAME_MENTION = re.compile(r"afa\s*/+\s*gmail|gmail\s*/+\s*(?:token|client|calendar)", re.I)
_FOLDER_SEGS = (".config", "afa", "gmail", None)  # None: anything inside the folder
_TOKEN_SPLIT = re.compile(r"[\s;|&<>()'\"`=,:{}]+")


def _seg_matches(pattern, name, strict=False):
    if name is None:
        return True
    if "[" in pattern and not strict:
        return True  # a bracket expression (even a broken one) is read as matching anything
    return fnmatch.fnmatchcase(name, pattern)  # strict: a bracket expression matches only what the shell's glob would (python code like d[x][y/z] is not a glob)


def _glob_spelled(text, strict=False):
    """True when a word in the text, read as a glob, could spell two folder names in a row of ~/.config/afa/gmail/<anything> (g*/t*, .?onfig/a?a)."""
    for tok in _TOKEN_SPLIT.split(text):
        if not tok or not re.search(r"[*?\[]", tok):
            continue
        segs = [s for s in tok.split("/") if s not in ("", ".", "~", "$HOME", "${HOME}")]
        for i in range(len(segs) - 1):
            for j in range(len(_FOLDER_SEGS) - 1):
                if _seg_matches(segs[i], _FOLDER_SEGS[j], strict) and _seg_matches(segs[i + 1], _FOLDER_SEGS[j + 1], strict):
                    return True
    return False


def mentions(text, normalize=None, strict_glob=False):
    """True when the text names the mail token's folder or spells it with a glob, anywhere: a word, a comment, a here-document body. The old rules refuse such text
    even as data (it can be stored in a file, or fed to a shell, by a later call), so the proof is never given for it. Quote- and backslash-split spellings are
    read as the word they make, and so is the text after the guard's own normalising (the optional callable)."""
    variants = {text, re.sub(r"[\\'\"`]", "", text)}
    if normalize is not None:
        try:
            n = normalize(text)
            variants.update({n, re.sub(r"[\\'\"`]", "", n)})
        except Exception:
            return True
    return any(NAME_MENTION.search(v) or _glob_spelled(v, strict_glob) for v in variants)


def _blank(text, spans):
    chars = list(text)
    for a, b in spans:
        for k in range(max(0, a), min(len(chars), b)):
            chars[k] = " "
    return "".join(chars)


def classify(cmd, cwd=None, home=None, shadowed=None, normalize=None, judge=None):
    """The guard re-scope's three-way reading (Jonathan, 9 Dec 2026): ("clear", why) when every file operand was resolved and none is the folder (text that only
    names the folder is data); ("hit", why) when a file operand really lands in the folder; ("unreadable", why) when the module cannot read the command with
    certainty. allow_proof() stays the strict yes/no."""
    try:
        if not isinstance(cmd, str) or not cmd.strip():
            return "unreadable", "no command"
        if len(cmd) > MAX_LEN:
            return "unreadable", "command too long to read"
        home = home or os.environ.get("HOME") or os.path.expanduser("~")
        if judge is None:
            judge = GmailJudge(home, normalize)
        ctx = Ctx(home, cwd, shadowed, judge)
        cmds = parse(cmd)
        if not cmds:
            return "unreadable", "nothing to read"
        _analyze(cmds, ctx)
        _check_scripts(ctx)
        if shadowed is not None:
            if ctx.names and shadowed(set(ctx.names)):
                return "unreadable", "a command name stands behind another one on PATH"
            if ctx.heredoc and shadowed(None):
                return "unreadable", "a storing tool's name stands behind another one on PATH, so a here-document body may be run"
        return "clear", "checked %d commands and %d paths; none opens the mail token's folder" % (ctx.count, ctx.paths)
    except Hit as e:
        return "hit", str(e)
    except Bail as e:
        return "unreadable", str(e)
    except Exception as e:
        return "unreadable", "internal error: %s" % type(e).__name__


def allow_proof(cmd, cwd=None, home=None, shadowed=None, normalize=None, judge=None):
    """(True, reason) when every simple command is known and every file word resolves outside the mail token's folder; else (False, why).
    judge: what counts as a hit (default GmailJudge: the mail token's folder). The no-AI wall passes its own."""
    try:
        if not isinstance(cmd, str) or not cmd.strip():
            return False, "no command"
        if len(cmd) > MAX_LEN:
            return False, "command too long to read"
        home = home or os.environ.get("HOME") or os.path.expanduser("~")
        if judge is None:
            judge = GmailJudge(home, normalize)
        ctx = Ctx(home, cwd, shadowed, judge)
        cmds = parse(cmd)
        if not cmds:
            return False, "nothing to read"
        _analyze(cmds, ctx)
        _check_scripts(ctx)
        if shadowed is not None:
            if ctx.names and shadowed(set(ctx.names)):
                return False, "a command name stands behind another one on PATH"
            if ctx.heredoc and shadowed(None):
                return False, "a storing tool's name stands behind another one on PATH, so a here-document body may be run"
        if judge.names(_blank(cmd, ctx.exempt)):
            return False, "the text names the mail token's folder (or spells it with a glob) where it is not git or gh message text"
        return True, "checked %d commands and %d paths; none opens the mail token's folder" % (ctx.count, ctx.paths)
    except Bail as e:
        return False, str(e)
    except Exception as e:  # a crash is no proof
        return False, "internal error: %s" % type(e).__name__

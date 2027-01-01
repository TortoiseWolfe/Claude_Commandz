#!/usr/bin/env python3
"""Claude Code PreToolUse hook (Bash): enforce Docker-first for development commands.

Verbatim rule from Jonathan (18 Nov 2026):
  "always Docker first! for all our projects"

Refuses a command that runs a package manager or dev server on the host:
  - npm, npx, pnpm, pnpx, yarn, bun, bunx with install, ci, run, test, exec, start, dev, build, dlx
    (and the short spellings i, t, x, it, cit, ic, add, run-script, install-test);
  - yarn, pnpm and bun also run a project script by name (yarn lint, pnpm vitest), so for those three
    any subcommand outside a short read-only list is refused, and a bare yarn (it installs) too;
  - vite, next (dev, start, build, preview, or bare), expo start; also when called by path
    (./node_modules/.bin/vite);
  - node (and nodejs) running project code: --test, a script file, --import, --require, -r, --loader,
    --run, --watch, bare node (it reads stdin), any -e / -p code but a few fixed harmless expressions,
    and a NODE_OPTIONS or NODE_PATH setting in front of node.
    Still allowed on the host: node --version / -v / --help, -e / -p with a number sum or
    process.version, and a script of the hub's own under ~/.claude/scripts/ (not project work);
when the command is not docker run, docker exec or docker compose (docker-compose).

Heredoc bodies (cat <<'EOF' ... EOF) are text, not commands: their lines are never split into commands,
so "done; next one" in a hand-off note passes. The body is still checked where the shell would run it:
a $( ) or backtick in an unquoted-delimiter body, and a body fed to sh or bash (bash <<EOF, bash -s,
bash -, source /dev/stdin), in the folder in effect at that line. A heredoc with no closing line, or a
<< inside a comment, arithmetic or quotes, is not treated as one: its lines are checked as commands.

Looked through, so they cannot hide a host run: chains (&& || ; | newline &), $( ) and backticks
(also inside double quotes), sh -c / bash -lc strings, subshells and groups, if/then/do keywords,
wrappers (sudo, env, nice -n 5, timeout 10, nohup, xargs, corepack) and find -exec.

Allowed: anything inside docker run / exec / compose; git, gh, python3 and other everyday commands;
npm --version and the like; a mention of npm in a quoted string, an echo, a grep pattern or a
commit message; a command whose folder (the session's, or one it changes into) is inside a path
in ~/.config/afa/docker-first-exempt.txt.

stdin: {"tool_name": "Bash", "tool_input": {"command": ...}, "cwd": ...}
block: reason on stderr, exit 2.  allow: exit 0.  The reason never echoes the command.

Exemption list: ~/.config/afa/docker-first-exempt.txt. Path prefixes, one per line; blank lines and
# lines are ignored; a missing or unreadable file means no exemptions. This hook only reads it and
never writes it: entries go in only on Jonathan's word.

Log: every time a command word in WATCHED_WORDS (a package manager, node, vite, next, expo) is checked, one tab-separated line goes to
~/.claude/state/docker-first-guard.log (or $DOCKER_FIRST_LOG): time, refused or allowed or exempt, the word, the folder. Never the command text.
Past 1 MB the log moves to .1. The hook never makes the folder: no folder, no log. A log failure never changes the decision. A command in docker run, exec or compose is not logged.

Fails open: unreadable or non-JSON stdin, another tool, a command that is not a string, or an
unexpected error while checking all exit 0 (an error also prints one line on stderr). A fault here
must never stop every shell call, and this hook is a reminder of the house rule, not a wall: a
script file that runs npm, an alias, or a multi-line $( ) is not seen.
"""
import json
import os
import re
import shlex
import sys
import time

RULE_QUOTE = '"always Docker first! for all our projects"'
REFUSAL_MESSAGE = (
    f'BLOCKED: {RULE_QUOTE} — run this command inside docker run, docker exec, '
    'or docker compose (see the README container recipe of the repo you are in).'
)

EXEMPT_PATH = os.path.expanduser("~/.config/afa/docker-first-exempt.txt")

TARGET_SUBCOMMANDS = frozenset({
    "install", "ci", "run", "test", "exec", "start", "dev", "build", "dlx",
    "i", "t", "add", "run-script",
    # npm's other spellings of the same things
    "x", "it", "cit", "ic", "install-test", "install-ci-test", "install-clean",
})
# yarn, pnpm and bun run a project script by name (yarn lint, pnpm vitest), so for those three any
# subcommand outside this read-only list counts as running something.
READONLY_SUBCOMMANDS = frozenset({
    "help", "version", "config", "info", "list", "ls", "why", "bin", "cache", "outdated",
    "audit", "whoami", "login", "logout", "licenses", "root", "store", "pm",
})
SCRIPT_RUNNERS = frozenset({"pnpm", "yarn", "bun"})
VALUE_FLAGS = frozenset({"--prefix", "-C", "--cwd", "-w", "--workspace", "--filter", "-F"})

STANDALONE_REFUSE = frozenset({"vite", "next"})
ALLOWED_FLAG_ONLY = frozenset({"--version", "-v", "--help", "-h"})
# node -e / -p is allowed only for a fixed few harmless expressions: a number sum (console.log(1+1)) or
# process.version, process.arch, process.platform. A pattern cannot judge arbitrary JavaScript, so
# anything else is refused.
NODE_EVAL_FLAGS = frozenset({"-e", "-p", "--eval", "--print", "-pe", "-ep"})
NODE_SAFE_EXPR = re.compile(
    r"(?:console\.log\()?[ ]*(?:process\.(?:version|versions\.node|arch|platform)|[0-9][0-9+\-*/%(). ]*)[ ]*\)?"
)
# An environment setting in front of node that makes it load code (NODE_OPTIONS="--require ./x.js").
NODE_ENV_LOADER = re.compile(r"\bNODE_[A-Z_]+=")

# Words that start a command without being the command. For a wrapper, the set holds the flags that
# take a separate value, so `nice -n 5 npm ci` finds npm.
WRAPPERS = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-r", "-t", "-U", "--user", "--group"},
    "doas": {"-u", "-C"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p"},
    "timeout": {"-k", "-s", "--kill-after", "--signal"},
    "xargs": {"-n", "-P", "-L", "-I", "-d", "-s", "-E", "-a"},
    "stdbuf": {"-i", "-o", "-e"},
    "time": set(), "nohup": set(), "setsid": set(), "exec": set(),
    "command": set(), "builtin": set(), "corepack": set(),
}
SHELL_WORDS = frozenset({"{", "!", "if", "then", "else", "elif", "while", "until", "do"})
SHELL_INTERPRETERS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})

QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
SINGLE_QUOTED = re.compile(r"'[^']*'")
SEPARATOR = re.compile(r"&&|\|\||\|&|\||;|(?<![><])&(?![>&])|\n")  # npm ci&</dev/null is npm ci & then a redirection: only &> is no separator
SUBSTITUTION = re.compile(r"\$\((.*?)\)|`([^`]*)`")
# In an unquoted-delimiter heredoc body the shell runs $( ) and backticks, but a backslash shields them.
HEREDOC_SUBSTITUTION = re.compile(r"(?<!\\)\$\((.*?)\)|(?<!\\)`([^`]*)`")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
# A heredoc operator, found in text whose quoted strings, arithmetic and comments are already masked
# (a quoted delimiter shows as QQQQQ). The delimiter is the whole shell word after <<, quotes anywhere
# in it included. <<< (herestring) is not a heredoc. Outside arithmetic every other << is one, whatever
# stands before it (0<<'A', a1<<EOF, x=1<<EOF): the old digit skip let `cat a1<<EOF` hide its body's
# quote from the reader. Whether a << sits in arithmetic ($[ ], ${ }, (( )) over several lines) is
# decided by shift_ambiguous, which has check_command_text read the whole text strictly.
HEREDOC_OP = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*([^\s;|&<>()]+)")
SHIFT_CONTEXT = re.compile(r"\$\[|\$\{|\(\(|\[")  # the last one: an array subscript, a[1<<2]=5, is arithmetic too
SHIFT_OP = re.compile(r"(?<!<)<<(?!<)")
# A test command, [ -f x ] or [ "$now" = "a" ], at the start of a command: bash runs [ as a program, so it is no array subscript and holds
# no arithmetic. It must start a command (the line start, after ; & | { or after if, then, elif, else, while, until, do), be followed by a
# blank, close with a blank and ], and hold no [ ] or < (a shift or a subscript inside it stays a context). 2 Dec 2026, peer-inbox line 370:
# the bare [ in SHIFT_CONTEXT made every heredoc after a test "ambiguous", and the word next in a heredoc's text then refused a roadmap edit.
# Group 1 is the text kept in front of the test.
# Inside it only plain words and balanced quotes count: no ( ) { } ` or backslash, no $( ${ $[ expansion opener, and a quote must close on the same
# line, so a test can never hide an unclosed expansion or quote that swallows the next line (security review of this change: [ ${x:- ]\n<<EOF} ]).
_TEST_WORD = r"""[^\[\]<\n(){}"'`\\$]|\$(?![{(\[])"""
TEST_COMMAND = re.compile(
    r"((?:^|[;&|{\n]|\b(?:if|then|elif|else|while|until|do))[ \t]*)\[[ \t](?:" + _TEST_WORD + r"""|"(?:[^"\n\\`$]|\$(?![{(\[]))*"|'[^'\n]*')*[ \t]\]""",
    re.M)
# A # starts a comment at the start of a word: after whitespace, an operator or a parenthesis. Masking
# too much is the safe side: a << hidden in a mask is not stripped, so its lines are checked as
# commands (at worst a false refusal, as for echo $(date)#<<EOF). Masking too little would strip a
# body that bash runs as commands.
COMMENT = re.compile(r"(?:^|(?<=[\s;|&()<>]))#[^\n]*", re.M)
ARITHMETIC = re.compile(r"\$?\(\([^\n]*?\)\)")


WATCHED_WORDS = frozenset({"npm", "npx", "pnpm", "pnpx", "yarn", "bun", "bunx", "node", "nodejs", "vite", "next", "expo"})
LOG_LIMIT = 1_000_000  # bytes; past this the log moves to <name>.1 (one older copy kept)
_QUIET = False  # True only while check_command reads a command a second time


def log_decision(word, outcome, folder):
    """Append one line to the guard's log: time, outcome (refused, allowed or exempt), the command word and the folder.
    Never the command text, which can hold secrets. Any failure here is swallowed: logging must not change a decision."""
    if _QUIET:
        return  # the second reading of one command (check_command) would write each decision twice
    try:
        path = os.environ.get("DOCKER_FIRST_LOG") or os.path.expanduser("~/.claude/state/docker-first-guard.log")
        if not os.path.isdir(os.path.dirname(path)):
            return  # the hook never makes folders; ~/.claude/state is the fleet's and exists wherever the guard is installed
        try:
            if os.path.getsize(path) > LOG_LIMIT:
                os.replace(path, path + ".1")
        except OSError:
            pass
        stamp = time.strftime("%Y-%m-%d %H:%M:%S%z")
        line = f"{stamp}\t{outcome}\t{word}\t{str(folder).replace(chr(10), ' ').replace(chr(9), ' ')}\n"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass


def read_exemptions():
    """Path prefixes from the exemption list, normalized. [] when the file is missing or unreadable."""
    try:
        with open(EXEMPT_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    exemptions = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        exemptions.append(os.path.normpath(os.path.expanduser(line)))
    return exemptions


def is_exempt(path, exemptions):
    """True if path is, or is inside, an exempt folder."""
    if not path or not exemptions:
        return False
    norm = os.path.normpath(os.path.expanduser(path))
    for ex in exemptions:
        if norm == ex or norm.startswith(ex.rstrip(os.sep) + os.sep):
            return True
    return False


def get_tokens(segment):
    """Split one shell command segment into words. A stray ( or ) from a subshell is dropped."""
    segment = segment.strip()
    if segment.startswith("("):
        segment = segment.lstrip("( \t")
    while segment.endswith(")") and segment.count(")") > segment.count("("):
        segment = segment[:-1].rstrip()
    segment = _space_redirections(segment)
    try:
        words = shlex.split(segment)
    except ValueError:
        words = [w for w in segment.split() if w]
    return [_Redirection(w[1:]) if w.startswith(_REDIR_MARK) else w for w in words]


class _Redirection(str):
    """A word that was a redirection operator outside quotes. It equals the plain word, so every other check reads it as before."""


_REDIR_MARK = "\ue000"  # put before an unquoted redirection word so that it survives shlex, which takes quotes off
_OPERATOR_START = re.compile(r"^(?:\d*|&|\{\w+\})(?:>&|<&|<>|>\||>>?|<<?<?)(?!\()")  # <( and >( start a process substitution, an argument, not a redirection


def _space_redirections(segment):
    """A < or > outside quotes that touches the word before it (npm test>out, npm test</dev/null, npm test<<:) is made a word of
    its own, as the shell reads it; shlex would take it as part of the subcommand and the run would pass as an unknown one.
    Each word that then starts with an operator outside quotes is marked, so a quoted ">x" is never taken for a redirection."""
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), segment)
    for m in reversed(list(re.finditer(r"(?<=[^\s<>&\\])(?=&>|[<>])", plain))):
        if re.search(r"(?:^|\s)(?:\d+|\{\w+\})$", plain[:m.start()]):
            continue  # 2>&1, 1>x, {fd}>x: the digits or the {name} are the descriptor, part of the operator
        segment = segment[:m.start()] + " " + segment[m.start():]
    segment = segment.replace(_REDIR_MARK, "_")
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), segment)
    for m in reversed(list(re.finditer(r"\S+", plain))):
        if _OPERATOR_START.match(m.group(0)):
            segment = segment[:m.start()] + _REDIR_MARK + segment[m.start():]
    return segment


_REDIRECTION_WORD = re.compile(r"^(?:\d*|&|\{\w+\})(?:>&|<&|<>|>\||>>?|<<?<?)(.*)$", re.S)


def _without_redirections(words):
    """The words with every redirection (an operator and its target, glued or not) taken out. Only a word that was an operator
    outside quotes counts; a quoted ">x" is an argument (npm --prefix ">x" ci is still npm ci)."""
    kept, skip = [], False
    for w in words:
        if skip:
            skip = False
            continue
        m = _REDIRECTION_WORD.match(w) if isinstance(w, _Redirection) else None
        if m:
            if not m.group(1):
                skip = True  # the operator stands alone: the next word is its target
            continue
        kept.append(w)
    return kept


def update_cwd(tokens, current_cwd):
    """If the segment changes folder (cd or pushd), return the new folder."""
    if not tokens:
        return current_cwd
    cmd = os.path.basename(tokens[0]).lower()
    if cmd in ("cd", "pushd") and len(tokens) > 1:
        target = tokens[1]
        if target == "-" or target.startswith("$"):
            return current_cwd
        target = os.path.expanduser(target)
        if os.path.isabs(target):
            return os.path.normpath(target)
        if current_cwd:
            return os.path.normpath(os.path.join(current_cwd, target))
    return current_cwd


def _past_redirections(tokens, i):
    """The index of the first word at or after i that is not a redirection (an operator outside quotes, with its target when it stands alone)."""
    while i < len(tokens) and isinstance(tokens[i], _Redirection):
        m = _REDIRECTION_WORD.match(tokens[i])
        i += 2 if m and not m.group(1) else 1
    return i


def command_start(tokens):
    """Index of the real command: past VAR=value, shell keywords, and wrappers with their flags."""
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if isinstance(t, _Redirection):  # >log npm ci, x=1>y npm ci: a redirection before the command word is not the command
            m = _REDIRECTION_WORD.match(t)
            i += 2 if m and not m.group(1) else 1
            continue
        if t == "case" and "in" in tokens[i:]:
            i = tokens.index("in", i) + 1  # case WORD in PATTERN) COMMAND: the command follows the pattern
            for j in range(i, len(tokens)):
                if tokens[j].endswith(")"):
                    i = j + 1  # past a spaced pattern too: x ) and a | b )
                    break
            continue
        if t in SHELL_WORDS or ASSIGNMENT.match(t) or t.endswith(")"):
            i += 1  # (a word ending in ) is a case pattern: x) npm test;; runs npm test)
            continue
        if t in WRAPPERS:
            valued = WRAPPERS[t]
            i = _past_redirections(tokens, i + 1)
            while i < len(tokens) and tokens[i].startswith("-") and not isinstance(tokens[i], _Redirection):
                took_value = tokens[i] in valued
                i = _past_redirections(tokens, i + 1)  # sudo >log -u root npm ci: a redirection between the words is not one of them
                if took_value and i < len(tokens):
                    i = _past_redirections(tokens, i + 1)
            if t == "timeout" and i < len(tokens):
                i = _past_redirections(tokens, i + 1)  # the duration
            continue
        break
    return i


def is_docker_command(tokens):
    """True if the command is docker or docker-compose. Docker run, exec and compose are where npm
    belongs, and no other docker subcommand is a host npm."""
    i = command_start(tokens)
    if i >= len(tokens):
        return False
    base = re.sub(r"\.exe$", "", os.path.basename(tokens[i])).lower()
    return base in ("docker", "docker-compose")


def shell_inner_command(args):
    """The string a shell is told to run with -c, -lc, -ec and the like, or None. A redirection among the words (bash -c >x 'npm ci') is not one."""
    args = _without_redirections(args)
    for idx, a in enumerate(args):
        if a == "--":
            break
        if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a) and idx + 1 < len(args):
            return args[idx + 1]
    return None


def node_is_harmless(args, flag_only):
    """True for the few host node runs that touch no project: --version and the like, one of a fixed few
    -e / -p expressions (a number sum, process.version), and a script of the hub's own under ~/.claude/scripts/. Everything
    else (--test, a file, a loader, bare node reading stdin) runs project code and is refused."""
    if flag_only:
        return True
    if not args:
        return False
    first = args[0]
    if first in NODE_EVAL_FLAGS or first.startswith(("--eval=", "--print=")):
        if "=" in first:
            code = first.split("=", 1)[1]
            return len(args) == 1 and bool(NODE_SAFE_EXPR.fullmatch(code))
        return len(args) == 2 and bool(NODE_SAFE_EXPR.fullmatch(args[1]))
    if first.startswith("-"):
        return False
    return is_hub_script(first)


def is_hub_script(path):
    """True if path names a file under ~/.claude/scripts/ (written ~, $HOME, ${HOME} or in full, with
    no .. in it)."""
    if ".." in path.split("/"):
        return False
    home = os.path.expanduser("~")
    for prefix in ("$HOME", "${HOME}"):
        if path.startswith(prefix + "/"):
            path = home + path[len(prefix):]
            break
    path = os.path.expanduser(path)
    # The real path, links followed, must still be inside the real scripts folder: a link in there
    # that points into a project is project code.
    folder = os.path.realpath(os.path.join(home, ".claude", "scripts"))
    return os.path.realpath(path).startswith(folder + os.sep)


def check_segment(tokens, current_cwd, exemptions):
    """Check one command segment. Returns a refusal reason or None."""
    if not tokens:
        return None
    if any(")" in t for t in tokens):
        # A ) is a case pattern's end (a | b ) npm test, x)npm test), the end of a subshell before a
        # redirect ((cd x && bash -c 'npm ci' ) 2>&1), or part of an argument. Read every piece on either
        # side of each ) on its own as well as the whole, so each reading can only add a refusal.
        # (a redirection word keeps its mark through the split, or npm >out test would read ">out" as the subcommand)
        parts = [_Redirection(p) if isinstance(tok, _Redirection) and tok.startswith(p) and p != ")" else p
                 for tok in tokens for p in re.split(r"(\))", tok) if p]
        piece = []
        for t in parts + [")"]:
            if t == ")":
                reason = check_segment(piece, current_cwd, exemptions) if piece else None
                if reason:
                    return reason
                piece = []
            else:
                piece.append(t)
    i = command_start(tokens)
    if i >= len(tokens):
        return None

    base_cmd = re.sub(r"\.(exe|cmd)$", "", os.path.basename(tokens[i])).lower()
    args = tokens[i + 1:]
    lowered = [a.lower() for a in args]

    # A shell told to run a string: check the string itself.
    if base_cmd in SHELL_INTERPRETERS:
        inner = shell_inner_command(args)
        if inner is not None:
            return check_command(inner, current_cwd, exemptions)  # both readings, as for the command itself
        return None

    # find ... -exec CMD ... ; runs CMD
    if base_cmd == "find":
        for k, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir"):
                tail = [x for x in args[k + 1:] if x not in (";", "\\;", "+", "\\")]
                return check_segment(tail, current_cwd, exemptions)
        return None

    if is_exempt(current_cwd, exemptions):
        if base_cmd in WATCHED_WORDS:
            log_decision(base_cmd, "exempt", current_cwd)
        return None

    reason = decide(base_cmd, args, lowered, tokens, i)
    if base_cmd in WATCHED_WORDS:
        log_decision(base_cmd, "refused" if reason else "allowed", current_cwd)
    return reason


def decide(base_cmd, args, lowered, tokens, i):
    """The rules for one command word outside docker and outside an exempt folder. Returns a refusal reason or None."""
    if base_cmd in WATCHED_WORDS:  # a redirection (npm test>out, npm 2>x test) is not an argument
        args = _without_redirections(args)
        lowered = [a.lower() for a in args]
    flag_only = bool(lowered) and all(a in ALLOWED_FLAG_ONLY for a in lowered)

    if base_cmd in ("npm", "pnpm", "yarn", "bun"):
        subcmd = None
        j = 0
        while j < len(args):
            a = args[j]
            if a.startswith("-"):
                j += 2 if a in VALUE_FLAGS else 1
                continue
            subcmd = a.lower()
            break
        if subcmd in TARGET_SUBCOMMANDS:
            return REFUSAL_MESSAGE
        if base_cmd in SCRIPT_RUNNERS:
            if subcmd is None:
                # bare yarn installs; bare pnpm and bun only print help
                if base_cmd == "yarn" and not flag_only:
                    return REFUSAL_MESSAGE
            elif subcmd not in READONLY_SUBCOMMANDS:
                return REFUSAL_MESSAGE
        return None

    if base_cmd in ("node", "nodejs"):
        if any(NODE_ENV_LOADER.search(t) for t in tokens[:i]):
            return REFUSAL_MESSAGE
        return None if node_is_harmless(args, flag_only) else REFUSAL_MESSAGE

    if base_cmd in ("npx", "pnpx", "bunx"):
        return None if flag_only else REFUSAL_MESSAGE

    if base_cmd in STANDALONE_REFUSE:
        return None if flag_only else REFUSAL_MESSAGE

    if base_cmd == "expo" and "start" in lowered:
        return REFUSAL_MESSAGE

    return None


def mask(text):
    """text with quoted strings, arithmetic and comments blanked out (same length), so what is left
    is only what the shell reads as operators and words. Quoted text shows as Q."""
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), text)
    plain = ARITHMETIC.sub(lambda m: " " * len(m.group(0)), plain)
    return COMMENT.sub(lambda m: " " * len(m.group(0)), plain)


def split_segments(text):
    """Split a command line at the separators outside quotes."""
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), text)
    plain = plain.replace(">|", ">_")  # >| is one redirection operator (noclobber), not a pipe
    segments = []
    last = 0
    for m in SEPARATOR.finditer(plain):
        part = text[last:m.start()].strip()
        if part:
            segments.append(part)
        last = m.end()
    tail = text[last:].strip()
    if tail:
        segments.append(tail)
    return segments


def cwd_after(text, cwd):
    """The folder in effect after the cd and pushd commands in text."""
    for seg in split_segments(text):
        cwd = update_cwd(get_tokens(seg), cwd)
    return cwd


def strip_heredocs(command):
    """Cut heredoc bodies out of a command line.

    Returns (text, heredocs). text is the command with every body and its closing line removed (the
    line carrying << stays, so the command that reads the body is still checked). heredocs is a list
    of (body, quoted, line, head): the body text, whether any part of its delimiter was quoted (then
    the shell does no expansion in it), the command line that carried the operator, and all the text
    up to the end of that line. Fails closed: a heredoc with no closing line is not stripped, so its
    lines are checked as commands. A << inside a comment, an arithmetic expression or a quoted
    string is not a heredoc."""
    heredocs = []
    text = command
    scan = 0
    while True:
        plain = mask(text)
        m = HEREDOC_OP.search(plain, scan)
        if not m:
            break
        nl = plain.find("\n", m.end())
        if nl == -1:
            break  # no body follows
        line_start = plain.rfind("\n", 0, m.start()) + 1
        line = text[line_start:nl]
        pos = nl + 1
        found = []
        closed = True
        for op in HEREDOC_OP.finditer(plain, m.start(), nl):
            raw = text[op.start(2):op.end(2)]
            quoted = any(c in raw for c in "'\"\\")
            delim = re.sub(r"['\"\\]", "", raw)
            dash = op.group(1) == "-"
            body_lines = []
            end = None
            cur = pos
            while cur < len(text):
                eol = text.find("\n", cur)
                eol = len(text) if eol == -1 else eol
                row = text[cur:eol]
                if (row.lstrip("\t") if dash else row) == delim:
                    end = min(eol + 1, len(text))
                    break
                body_lines.append(row)
                cur = eol + 1
            if end is None:
                closed = False
                break
            found.append(("\n".join(body_lines), quoted, line, text[:nl]))
            pos = end
        if not closed:
            scan = nl + 1
            continue
        heredocs.extend(found)
        text = text[:nl + 1] + text[pos:]
        scan = nl + 1
    return text, heredocs


REDIRECTION = re.compile(r"\d*(?:>>?|<|&>|>&)")
STDIN_FILES = ("/dev/stdin", "/dev/fd/0", "/proc/self/fd/0")


def fed_to_shell(line):
    """True if a command line gives a shell its script on stdin (bash <<EOF, bash - <<EOF, bash -s <<EOF,
    cat <<EOF | sh, source /dev/stdin <<EOF). A shell given -c or a script file reads something else."""
    for seg in split_segments(line):
        tokens = get_tokens(seg)
        if not tokens or is_docker_command(tokens):
            continue
        i = command_start(tokens)
        if i >= len(tokens):
            continue
        base = re.sub(r"\.(exe|cmd)$", "", os.path.basename(tokens[i])).lower()
        args = []
        skip = False
        for a in tokens[i + 1:]:
            if skip:
                skip = False
                continue
            if a in ("<<", "<<-") or REDIRECTION.fullmatch(a):
                skip = True  # the delimiter or file that follows
                continue
            if a.startswith("<<") or REDIRECTION.match(a):
                continue
            args.append(a)
        if base in ("source", "."):
            if any(a in STDIN_FILES for a in args):
                return True
            continue
        if base not in SHELL_INTERPRETERS:
            continue
        if shell_inner_command(args) is not None:
            continue
        # sort the arguments into options and operands; -o, +o, -O, +O and --rcfile take a value that is
        # not an operand (bash -o pipefail <<EOF still reads its script from stdin)
        flags, rest = [], []
        take_value = False
        for a in args:
            if take_value:
                take_value = False
            elif a.startswith(("-", "+")) and a not in ("-", "+"):
                flags.append(a)
                if re.fullmatch(r"[-+][A-Za-z]*[oO]", a) or a in ("--rcfile", "--init-file"):
                    take_value = True
            else:
                rest.append(a)
        reads_stdin = (
            not rest
            or "-" in rest
            or any(a in STDIN_FILES for a in rest)
            or any(re.fullmatch(r"-[A-Za-z]*s[A-Za-z]*", f) for f in flags)
        )
        if reads_stdin:
            return True
    return False


# Where a $( can open a substitution the shell runs: double-quoted text keeps its $( ; single-quoted
# text and comments never do. Scanned left to right, so an apostrophe inside a double-quoted word
# does not pair with a later one.
SUBSTITUTION_VIEW = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?:^|(?<=[ \t\n;|&(<>]))#[^\n]*""", re.M | re.S)  # no ) here: $(true)#$(npm test) is one word, not a comment


# The one operator line whose heredoc body is trusted as message text.
MESSAGE_HEAD = re.compile(r"[ \t]*cat[ \t]+<<-?[ \t]*(?:'\w+'|\"\w+\"|\\\w+)[ \t]*")
CASE_WORD = re.compile(r"\bcase\b")


# The text before a message's $( must leave bash in a state the guard models for certain: at the start of a
# word inside ONE open double quote, after nothing but plain words and complete quoted strings. A string is
# plain when it holds no backslash, backtick, $( or ${ (a $NAME is fine); an apostrophe or # inside a double
# quote is text; nothing else may carry a quote, backslash, #, <, a paren, a brace, a backtick or an odd $.
_PLAIN_DQ = r'"(?:[^"\\$`]|\$[A-Za-z_]\w*(?!\w))*"'  # (?!\w): a $name takes ALL its letters, so the same letters cannot be read two ways (exponential on an unclosed quote, blind review of 3ef6c53)
_PLAIN_SQ = r"'[^']*'"
# A newline outside a string is bad too: bash parses a whole line before running any of it, but an earlier
# line may already have defined an alias that changes how this one is read (alias q='echo '"'"; q "$(cat ...).
_LEFTOVER_BAD = re.compile(r"""['"\\`#<(){}\n\r]|\$(?![A-Za-z_])|\bcase\b""")


def simple_prefix(text):
    """True when text, the command before the double quote that opens a message's $( , is only plain words and
    complete plain quoted strings, so bash is surely in command state with no quote, heredoc or comment open."""
    leftover = re.sub(_PLAIN_DQ + "|" + _PLAIN_SQ, " ", text)
    return not _LEFTOVER_BAD.search(leftover)


_HARMLESS_BEFORE = frozenset({"cd", "echo", "true", "ls", "pwd", "git"})
_GIT_PLAIN = frozenset({"add", "rm", "mv", "status", "restore", "stash", "switch", "checkout"})
# The only flags a message command may carry (git also accepts any unique prefix of a long flag, --edi, --gpg, so a list of the
# dangerous ones cannot be complete: every flag that is not named here keeps the strict reading). A word that does not start with - is
# a value or an operand. An editor (-e) or a signing program (-S, -s, -u) would receive the message and is a program git runs.
_GIT_FLAGS = frozenset({"-m", "--message", "--message=", "-a", "--all", "--amend", "--no-edit", "--allow-empty", "--no-verify", "-n",
                        "-q", "--quiet", "--annotate", "-f", "--force"})
_GH_FLAGS = frozenset({"-t", "--title", "--title=", "-b", "--body", "--body=", "-B", "--base", "--base=", "-H", "--head", "--head=", "-R", "--repo",
                       "--repo=", "-l", "--label", "--label=", "-a", "--assignee", "-r", "--reviewer", "-m", "--milestone", "-d", "--draft"})
_GIT_VALUE_FLAGS = frozenset({"-m", "--message"})
_GH_VALUE_FLAGS = frozenset({"-t", "--title", "-b", "--body", "-B", "--base", "-H", "--head", "-R", "--repo", "-l", "--label", "-a", "-r", "-m", "--milestone"})
_VALUE_EXPANDS = re.compile(r"[$*?{~`\\]")
_EXPANDS = re.compile(r"[$*?\[\]{}~`\\]")


def _flags_ok(words, allowed, value_flags):
    """Every word is an allowed flag, the value of a flag that takes one, or a plain operand: a word that starts with - and is not
    listed, or that may expand (a variable, a glob, ~, a backtick) into a flag, keeps the strict reading."""
    prev = ""
    for t in words:
        if prev in value_flags:
            prev = ""
            if _VALUE_EXPANDS.search(t):
                return False  # an unquoted $X as a value is split into words by bash, and a word may be a flag
            continue
        if t.startswith("-"):
            if t not in allowed:
                return False
        elif _EXPANDS.search(t):
            return False
        prev = t
    return True


_MESSAGE_FLAGS = frozenset({"-m", "--message", "--message=", "-b", "--body", "--body=", "-t", "--title", "--title="})


def message_owner(prefix, after=()):
    """True when the command that owns the `"$(` after prefix takes it as message text, which it never runs: git commit or
    git tag -m/--message, gh pr|issue create|comment|edit with a body or title flag, lane.sh --send NAME. Anything else (bash -c,
    eval, x=..., git -c alias.t=!..., sudo, xargs, trap) may run its argument, so the body keeps the strict reading.
    `after` is the words that follow the closing quote of the message: they are flags of the same command and are checked too."""
    if ">" in prefix:
        return False  # a redirection can write a git config or a hook before the command runs
    segments = split_segments(prefix)
    tokens = get_tokens(segments[-1]) if segments else []
    if not tokens:
        return False
    # An earlier statement may set up a program for git to run (export GIT_EDITOR=sh, git config core.editor/gpg.program): only
    # statements that cannot change what git runs may stand before the message command.
    for earlier in segments[:-1]:
        words = get_tokens(earlier)
        if not words or os.path.basename(words[0]) not in _HARMLESS_BEFORE:
            return False
        if os.path.basename(words[0]) == "git" and (len(words) < 2 or words[1] not in _GIT_PLAIN):
            return False
    name = os.path.basename(tokens[0])
    if name == "lane.sh":
        return len(tokens) >= 3 and tokens[-2] == "--send"
    if tokens[-1] not in _MESSAGE_FLAGS:
        return False
    if name == "git":
        i = 1
        while i + 1 < len(tokens) and tokens[i] == "-C":
            i += 2  # -C DIR only changes the folder; -c NAME=VALUE can name a program, so it is not skipped
        if not (i < len(tokens) and tokens[i] in ("commit", "tag")):
            return False
        return _flags_ok(tokens[i + 1:], _GIT_FLAGS, _GIT_VALUE_FLAGS) and _flags_ok(after, _GIT_FLAGS, _GIT_VALUE_FLAGS)
    if name == "gh":
        if not (len(tokens) >= 4 and tokens[1] in ("pr", "issue") and tokens[2] in ("create", "comment", "edit")):
            return False
        return _flags_ok(tokens[3:], _GH_FLAGS, _GH_VALUE_FLAGS) and _flags_ok(after, _GH_FLAGS, _GH_VALUE_FLAGS)
    return False


def substitution_view(text):
    """text with single-quoted strings and comments blanked (same length); double-quoted text and a
    backslash-escaped character (an escaped quote opens nothing) stay."""
    return SUBSTITUTION_VIEW.sub(lambda m: m.group(0) if m.group(0)[0] in '"\\' else " " * len(m.group(0)), text)


def strip_substitution_heredocs(command, cwd, exemptions):
    """The usual way to pass a message, git commit -m "$(cat <<'EOF' ... EOF)" (also gh pr create
    --body, gh issue create, gh pr comment, lane.sh --send), puts a QUOTED heredoc inside $( ) inside
    double quotes. The shell never expands a quoted heredoc, so its body is text, but the << sits inside
    the double quotes, where strip_heredocs does not look, and the body's backticks and $( ) were read
    as commands. Cut those bodies out. Everything else inside the $( ) is checked here as commands: the
    line that carries the <<, and whatever follows the closing line up to the ) that ends the
    substitution. Returns (command with the bodies and the text after them removed, refusal or None).
    A case that is not exactly this shape is left alone, so it keeps the stricter old reading: an
    unquoted delimiter (the shell expands the body), a ( ) or backtick on the operator line, a body
    with no closing line, a substitution with no closing ) and a $( in a comment or single quotes."""
    scan = 0
    while True:
        view = substitution_view(command)
        p = view.find("$(", scan)
        if p == -1:
            return command, None
        scan = p + 2
        if view.startswith("$((", p) or (p and command[p - 1] == "\\"):
            continue
        if command.find("\n", p) == -1:
            return command, None  # nothing can follow on a later line
        if not command[:p].endswith('"') or not simple_prefix(command[:p - 1]):
            continue  # bash may be in a state the readers of quotes do not model at this $( (inside another substitution, a quote, a heredoc body, a comment): the strict reading
        if not message_owner(command[:p - 1]):
            continue  # a command that may run its argument (bash -c, eval, x=, git -c alias.t=!..): the body is not text
        if HEREDOC_OP.search(mask(command[:p])):
            continue  # a heredoc opened earlier and left in the text (strip_heredocs found no end for it): bash may be inside its body
        nl = command.find("\n", p)
        if nl == -1:
            return command, None  # nothing can follow on a later line
        head = command[p + 2:nl]
        # Only the message shape is trusted: cat reading one quoted heredoc. Any other operator line
        # (a shell reading its script from the body, ${x:-<<\EOF}, $'..\'..<<\EOF', a pipe) could make
        # the body commands or hide the operator from the reader of quotes, and keeps the strict reading.
        if not MESSAGE_HEAD.fullmatch(head):
            continue
        plain_head = mask(head)
        ops = list(HEREDOC_OP.finditer(plain_head))
        if not ops:
            continue
        pos = nl + 1
        closed = True
        for op in ops:
            raw = head[op.start(2):op.end(2)]
            if not any(c in raw for c in "'\"\\"):
                closed = False  # unquoted delimiter: the shell expands the body
                break
            delim = re.sub(r"['\"\\]", "", raw)
            dash = op.group(1) == "-"
            end = None
            cur = pos
            while cur < len(command):
                eol = command.find("\n", cur)
                eol = len(command) if eol == -1 else eol
                row = command[cur:eol]
                seen = row.lstrip("\t") if dash else row
                if seen == delim:
                    end = min(eol + 1, len(command))
                    break
                if seen.startswith(delim):
                    break  # inside $( ) bash ends the body at DELIM) too: the real end is unclear
                cur = eol + 1
            if end is None:
                closed = False
                break
            pos = end
        if not closed:
            continue
        # the commands after the closing line, up to the ) that ends this substitution
        rest = command[pos:]
        depth = 0
        close = None
        for i, c in enumerate(mask(rest)):
            if c == "(":
                depth += 1
            elif c == ")":
                if depth == 0:
                    close = i
                    break
                depth -= 1
        tail_words = None
        if close is not None and not rest[:close].strip() and rest[close + 1:close + 2] == '"':
            # the message shape holds only the heredoc: any word between the closing row and the ) (echo $(true)#)"; npm test) keeps
            # the strict reading. What follows the message's closing quote on its line are more words of the same command (-e,
            # --edi, --gpg-sign): they are held to the same flag list.
            full_tail = rest[close + 2:].replace("\\\n", "")  # bash joins a backslash-newline: `)" \<NL>-e` is `)" -e`
            first_line = full_tail.split("\n", 1)[0]
            sep = SEPARATOR.search(first_line)
            flag_text = first_line[:sep.start()] if sep else first_line
            later_text = full_tail[len(flag_text):]
            # a quote, expansion, glob, redirection or continuation among the flag words: the strict reading
            if not re.search(r"""[|<>$`\\'"*?\[\]{}~()&#]""", flag_text):  # a # opens a comment bash skips and the guard reads as statements
                # Nothing may feed on the message (`| sh`, `&& git log -1 --format=%B | sh`, eval "$(..)"): what follows is either
                # nothing or plain statements of a short list, with no expansion, pipe or redirection.
                later_ok = not re.search(r"[$`<>\\#]|(?<!\|)\|(?!\|)", later_text) if later_text.strip() else True
                if later_ok and later_text.strip():
                    for later_segment in split_segments(later_text):
                        words = get_tokens(later_segment)
                        if not words:
                            continue
                        first = os.path.basename(words[0])
                        if first not in ("git", "true", "echo", "cd", "ls", "pwd") or (
                                first == "git" and (len(words) < 2 or words[1] not in _GIT_PLAIN | {"push", "pull", "fetch"})):
                            later_ok = False
                            break
                if later_ok and message_owner(command[:p - 1], flag_text.split()):
                    tail_words = flag_text.split()
        if tail_words is None:
            # The message was not cut. mask() pairs a stray quote of the body with a later one and hides what lies between, so the
            # text after the closing row is not read as commands: a watched word there keeps the refusal.
            if any(w in WATCHED_WORDS for w in re.findall(r"[a-z_]\w*", re.sub(r"['\"\\]", "", rest).lower())):
                return command, REFUSAL_MESSAGE
            continue
        for text, folder in ((head, cwd), (rest[:close], cwd_after(head, cwd))):
            if text.strip():
                reason = check_command_text(text, folder, exemptions)
                if reason:
                    return command, reason
        command = command[:nl + 1] + rest[close:]
        scan = p + 2


def check_dollar_paren(command, cwd, exemptions):
    """Check the text inside every $( ) the shell would run, across lines, closing each at the ) that
    matches by depth. The older SUBSTITUTION pattern stops at the end of a line and at the first ), so
    a $( ) that spans lines (git commit -m "$(echo x <newline> npm test <newline>)") was never read."""
    view = substitution_view(command)
    p = view.find("$(")
    while p != -1:
        if not (view.startswith("$((", p) or (p and command[p - 1] == "\\")):
            rest = command[p + 2:]
            depth = 0
            close = len(rest)  # no closing ): read everything that follows
            for i, c in enumerate(mask(rest)):
                if c == "(":
                    depth += 1
                elif c == ")":
                    if depth == 0:
                        close = i
                        break
                    depth -= 1
            if CASE_WORD.search(mask(rest[:close])):
                close = len(rest)  # a case pattern's ) ended the count early: read everything that follows
            inner = rest[:close]
            if inner.strip():
                reason = check_command_text(inner, cwd, exemptions)
                if reason:
                    return reason
            # the check of inner reads any $( ) nested in it, so continue after this one
            p = view.find("$(", p + 2 + close)
            continue
        p = view.find("$(", p + 2)
    return None


def check_process_substitution(command, cwd, exemptions):
    """Check the text inside every <( ) and >( ) the shell would run (diff <(npm ci) x runs npm ci on the host), closing each at the )
    that matches by depth, across lines, as check_dollar_paren does for $( ). The text inside quotes is not run, so only the view with
    quoted text and comments blanked is searched (a <( inside double quotes is a word, and reading it too would only refuse more, never less)."""
    view = substitution_view(command)
    covered = 0  # the check of an inside reads every <( ) nested in it, so a match that starts inside one already checked is skipped (else the work doubles per level)
    for m in re.finditer(r"[<>]\(", view):
        p = m.start()
        if p < covered or command[p - 1:p] == "\\":
            continue
        rest = command[p + 2:]
        depth = 0
        close = len(rest)  # no closing ): read everything that follows
        for i, c in enumerate(mask(rest)):
            if c == "(":
                depth += 1
            elif c == ")":
                if depth == 0:
                    close = i
                    break
                depth -= 1
        if CASE_WORD.search(mask(rest[:close])):
            close = len(rest)
        inner = rest[:close]
        covered = p + 2 + close
        if inner.strip():
            reason = check_command_text(inner, cwd, exemptions)
            if reason:
                return reason
    return None


# A whole line that is only `echo` with plain words and complete plain quoted strings and at most one > or >> to a plain path (the hub appends a
# memory-index line `- [Title](file.md) - ...` this way). 3 Dec 2026: the [ in that quoted text counted as an array subscript for a later <<'PY', and
# the word next in the prose then refused a hub call that ran no project code. Only LEADING lines of that shape are blanked in shift_ambiguous: bash
# is surely in command state there (no earlier alias, open quote or comment), the line closes every quote it opens, and echo runs nothing.
_ECHO_WORD = r"[A-Za-z0-9_./:@%+,=~-]+(?![A-Za-z0-9_./:@%+,=~-])"
# A $name in the quoted text takes ALL its letters ((?!\w)), and an echo flag is just a word: with two ways to read the same letters (the old -[neE]+ beside the
# word pattern, a $name that could stop early and hand its tail to the next character) a line that failed to match late cost 2^k steps, the hook ran past its
# timeout, and a timeout lets the command run (blind review of row C, 3 Dec 2026).
_ECHO_DQ = _PLAIN_DQ
_PLAIN_ECHO_LINE = re.compile(r"[ \t]*echo(?:[ \t]+(?:" + _ECHO_WORD + "|" + _ECHO_DQ + "|" + _PLAIN_SQ + r"))*(?:[ \t]*>>?[ \t]*" + _ECHO_WORD + r")?[ \t]*(?:\n|\Z)")


def _blank_leading_echo_lines(text):
    pos = 0
    while pos < len(text):
        m = _PLAIN_ECHO_LINE.match(text, pos)
        if not m or m.end() == pos:
            break
        pos = m.end()
    return re.sub(r"[^\n]", " ", text[:pos]) + text[pos:]


# Text bash never reads as code (issue 663 and the refusals of 25 Dec 2026): a [ , (( or ${ in a comment, a quoted heredoc body
# or a message string counted as arithmetic for a later << , so next(...) in a python heredoc refused a command that ran no
# project code. _blank_inert_brackets turns the three opening brackets into _ in such text only; every other quoted string is
# read past but keeps its brackets. It reads left to right and, at the first shape it does not model (a paren, a bracket that
# opens no test, an expansion, $'...', a delimiter it cannot read, a heredoc with no closing row), returns everything
# from there unchanged, which is the strict reading. A command that can change how later lines are read (an alias, shopt, eval,
# a sourced file) is left unchanged from the start.
_OPENERS = str.maketrans("[({", "___")
_SAFE_SUBSTITUTION = re.compile(r"\$\([A-Za-z0-9_ \t./:=,+%@-]*\)")  # $(id -u): plain words only, nothing that nests or quotes
_OPENS_CODE = re.compile(r"[()`]")  # in the unread rest: a substitution or group that can hand a heredoc body to a shell
_SHELL_NAMED = re.compile(r"(?<![\w.-])(?:sh|bash|zsh|dash|ksh|ash|csh|tcsh|fish|su|sudo|eval|source)(?![\w.-])|\$\{?(?:SHELL|BASH)\b")
_RUNS_ITS_INPUT = frozenset({"parallel", "at", "batch", "trap", "coproc"})
_PIECE_END = re.compile(r"[;|()`\n]|(?<![<>])&(?![<>])")  # where one command ends and another can begin
_QUOTED_SEPARATORS = str.maketrans(";&|()<>`\n", "_________")
_PLAIN_DELIMITER = re.compile(r"""'[^'\n]*'|"[^"\\$`\n]*"|\\.|[A-Za-z0-9_.-]+""")
_ALIAS_WORD = re.compile(r"(?<![\w-])(?:alias|shopt|BASH_ALIASES)(?![\w-])")  # an alias can change how every later line is read
# eval, source or . where a command name stands: what they run can define an alias
_RUNS_TEXT = re.compile(r"(?:^|[;&|({\n])[ \t]*(?:(?:then|do|else|elif|if|while|until|time|command|builtin|!|\{|\w+=\S*|\d*[<>]+&?[ \t]*[^\s<>&]\S*)[ \t]+)*"
                        r"(?:eval|source|\.)(?=[ \t]+[^ \t\n=])")  # with an argument: iter(source) and source = x are Python
_PLAIN_EXPANSION = re.compile(r"\$\{\w+\}")  # ${HOME}: a name only
_MESSAGE_OPEN = re.compile(r"""["]\$\(cat[ \t]+<<(-?)[ \t]*(?:'(\w+)'|"(\w+)"|\\(\w+))[ \t]*\n""")
_MESSAGE_CLOSE = re.compile(r"""[ \t]*\)["]""")
_AFTER_MESSAGE_FLAG = re.compile(r"(?:^|[ \t])(?:-m|-b|-t|--message|--body|--title)(?:=|[ \t]+)$")  # a cheap test before message_owner


def _is_message(text, i):
    """True when the quoted string opening at text[i] is the message of a command that never runs it (see message_owner)."""
    return bool(_AFTER_MESSAGE_FLAG.search(text[max(0, i - 16):i])) and message_owner(text[:i].replace("\\\n", ""))


def _closing_row(text, pos, delim, dash):
    """(start, end) of the row that closes a heredoc body beginning at pos, end past its newline, or None."""
    while pos < len(text):
        eol = text.find("\n", pos)
        eol = len(text) if eol == -1 else eol
        row = text[pos:eol]
        if (row.lstrip("\t") if dash else row) == delim:
            return pos, min(eol + 1, len(text))
        pos = eol + 1
    return None


def _message_body(text, i):
    """(start, stop, next) when the double quote at text[i] opens "$(cat <<'D' ... D )" as the message of a command that never
    runs it (see message_owner): the body is text[start:stop] and reading goes on at next. None otherwise."""
    m = _MESSAGE_OPEN.match(text, i)
    if not m or not message_owner(text[:i].replace("\\\n", "")):
        return None
    dash = m.group(1) == "-"
    delim = m.group(2) or m.group(3) or m.group(4)
    row = _closing_row(text, m.end(), delim, dash)
    if row is None:
        return None
    for line in text[m.end():row[0]].split("\n"):
        if (line.lstrip("\t") if dash else line).startswith(delim):
            return None  # inside $( ) bash can end the body at DELIM) : where it ends is unclear
    close = _MESSAGE_CLOSE.match(text, row[1])
    return (m.end(), row[0], close.end()) if close else None


def _may_redefine_words(text):
    """True when the command names an alias, shopt, eval or a sourced file, however the word is quoted: al''ias, \\alias, eval "..."."""
    return any(_ALIAS_WORD.search(t) or _RUNS_TEXT.search(t) for t in (re.sub(r"""\\\n|['"\\]""", "", text), joined_view(text)))


def _comment_free(command):
    """The command with its comments cut out, or None unless it is a shape read here without any doubt: words, quoted strings,
    plain $( ) , ${name} and [ ] tests. A heredoc, a paren, any other bracket or expansion, an alias: None. The guard then keeps
    the strict answer for an apostrophe in a comment (issue 663), so this never guesses whether a # starts a comment."""
    if _may_redefine_words(command):
        return None
    tests = {m.end(1) for m in TEST_COMMAND.finditer(command)}
    out, kept, i, n = [], 0, 0, len(command)
    no_comment = -1

    def plain_expansion(j):
        return _SAFE_SUBSTITUTION.match(command, j) or _PLAIN_EXPANSION.match(command, j)

    while i < n:
        c = command[i]
        if c == "\\":
            if command[i + 1:i + 2] == "\n":
                if i == 0 or command[i - 1] not in " \t" or i == no_comment:
                    return None
            else:
                no_comment = i + 2
            i += 2
        elif c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                return None
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and command[j] != '"':
                if command[j] == "\\":
                    if command[j + 1:j + 2] == "\n":
                        return None
                    j += 2
                elif command.startswith(("$(", "${", "$["), j):
                    m = plain_expansion(j)
                    if not m:
                        return None
                    j = m.end()
                elif command[j] == "`":
                    return None
                else:
                    j += 1
            if j >= n:
                return None
            i = j + 1
        elif c == "#" and i != no_comment and (i == 0 or command[i - 1] in " \t\n;&|"):
            j = command.find("\n", i)
            out.append(command[kept:i])
            i = kept = n if j < 0 else j
        elif c == "$":
            m = plain_expansion(i)
            if m:
                i = no_comment = m.end()
            elif command[i + 1:i + 2] and command[i + 1] in "#$?!*@-0123456789":
                i += 2
            elif command[i + 1:i + 2] and command[i + 1] in "'\"({[":
                return None
            else:
                i += 1
        elif c in "()`" or (c == "[" and i not in tests) or command.startswith("<<", i):
            return None
        else:
            i += 1
    out.append(command[kept:])
    return "".join(out)


def _names_a_shell(text):
    return bool(_SHELL_NAMED.search(re.sub(r"""['"\\]""", "", text)))


def _could_run_input(piece):
    """True when this one command could run text it is handed: it names a shell, its command word is an expansion ($line,
    "${cmds[@]}"), or it is a program that runs what it is given. A docker command runs it in a container."""
    tokens = get_tokens(piece)
    if is_docker_command(tokens):
        return False
    i = command_start(tokens)
    word = tokens[i] if i < len(tokens) else ""
    return word.startswith("$") or os.path.basename(word) in _RUNS_ITS_INPUT or _names_a_shell(piece)


def _shell_may_read(skeleton):
    """True when a command outside inert text could run a heredoc body on this host (see _could_run_input), through a pipe, a group,
    a later line or a variable that fed_to_shell does not follow."""
    joined = skeleton.replace("\\\n", "")
    joined = _SAFE_SUBSTITUTION.sub(lambda m: m.group(0) if _names_a_shell(m.group(0)) else "$_", joined)  # $_ : as a command word it stays an expansion
    return any(_could_run_input(p) for p in _PIECE_END.split(joined))


def _blank_inert_brackets(text):
    """text (same length) with [ ( { written as _ inside comments, quoted heredoc bodies and plain quoted message strings.
    Unchanged when a command outside docker could run text it is handed (see _could_run_input): a heredoc body may then be code."""
    if _may_redefine_words(text):
        return text
    out = list(text)
    skeleton = list(text)  # inert text spaced out and separators inside quotes hidden, to see which commands are named
    n = len(text)
    tests = {m.end(1) for m in TEST_COMMAND.finditer(text)}  # where a [ that is a test command stands
    pending = []  # heredocs opened on this line: (delimiter, quoted, strip_tabs)
    no_comment = -1  # a # at this index does not start a comment: the character before it was escaped or ended a $( )

    def blank(start, stop):
        out[start:stop] = text[start:stop].translate(_OPENERS)
        skeleton[start:stop] = re.sub(r"[^\n]", " ", text[start:stop])

    def quoted_text(start, stop):
        skeleton[start:stop] = text[start:stop].translate(_QUOTED_SEPARATORS)

    i = 0
    while i < n:
        c = text[i]
        if c == "\\":
            if text[i + 1:i + 2] == "\n":
                if i == 0 or text[i - 1] not in " \t" or i == no_comment:
                    break  # a continuation inside a word
                i += 2  # bash drops both characters, so a # here still starts a comment
                continue
            i += 2
            no_comment = i
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                break
            quoted_text(i + 1, j)
            if _is_message(text, i):
                blank(i + 1, j)
            i = j + 1
        elif c == '"':
            message = _message_body(text, i)
            if message:
                blank(message[0], message[1])
                i = message[2]
                continue
            j = i + 1
            while j < n and text[j] != '"':
                if text[j] == "`" or text.startswith(("$(", "${", "$[", "\\\n"), j):
                    j = n  # code runs inside this string, or a continued line can join a $ to its (
                else:
                    j += 2 if text[j] == "\\" else 1
            if j >= n:
                break
            quoted_text(i + 1, j)
            if _is_message(text, i):
                blank(i + 1, j)
            i = j + 1
        elif c == "#" and i != no_comment and (i == 0 or text[i - 1] in " \t\n;&|()<>"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif c == "$":
            m = _SAFE_SUBSTITUTION.match(text, i)
            if m:
                i = m.end()
                no_comment = i
            elif text[i + 1:i + 2] and text[i + 1] in "#$?!*@-0123456789":
                i += 2
            elif text[i + 1:i + 2] and text[i + 1] in "'\"({[":
                break
            else:
                i += 1
        elif c in "()`" or (c == "[" and i not in tests):
            break
        elif text.startswith("<<<", i):
            i += 3
        elif text.startswith("<<", i):
            j = i + 2
            dash = text[j:j + 1] == "-"
            j += dash
            while text[j:j + 1] in (" ", "\t"):
                j += 1
            start = j
            m = _PLAIN_DELIMITER.match(text, j)
            while m:
                j = m.end()
                m = _PLAIN_DELIMITER.match(text, j)
            raw = text[start:j]
            if not raw or (j < n and text[j] not in " \t\n;&|<>"):
                break
            pending.append((re.sub(r"""['"\\]""", "", raw), any(q in raw for q in "'\"\\"), dash))
            i = j
        elif c == "\n" and pending:
            pos = i + 1
            for delim, quoted, dash in pending:
                row = _closing_row(text, pos, delim, dash)
                if row is None:
                    return text
                if quoted:
                    blank(pos, row[0])
                elif any(line.endswith("\\") for line in text[pos:row[0]].split("\n")):
                    return text  # a continued line in an expanding body can move where the body ends
                pos = row[1]
            pending = []
            i = pos
        else:
            i += 1
    # Stopped early with a heredoc still open or ahead: if the unread rest opens code, keep every bracket (the strict reading)
    if i < n and (pending or "<<" in text[i:]) and _OPENS_CODE.search(_SAFE_SUBSTITUTION.sub("", text[i:])):
        return text
    return text if _shell_may_read("".join(skeleton)) else "".join(out)


def shift_ambiguous(text):
    """True when a << stands after a $[ , ${ or (( that is not closed on its own line: bash may read it as a
    shift in arithmetic (no heredoc) while the guard reads a heredoc, or the reverse, and lines in between
    would be hidden or read wrongly."""
    # Finding a context must blank strictly less than bash does: a context hidden here lets a strip happen. So arithmetic is never
    # blanked, and a comment or a quoted text only where _blank_inert_brackets is sure of it (bash reads $(true)#$(( as a word,
    # not a comment). Bash drops a backslash-newline before it reads a word,
    # so $(\<NL>( is $(( : the text is read with each one taken out. Also blanked: the complete plain strings of a message
    # command's own first line, up to the "$( that opens its message (git commit -m "[WIP] x" ... ): there bash is surely in
    # command state (message_owner and simple_prefix), so a quote cannot belong to an alias, a comment or a string left open.
    if "<<" not in text.replace("\\\n", ""):
        return False  # no << to read as a shift or a heredoc: nothing is ambiguous (and the readings below never run on an ordinary command)
    text = _blank_inert_brackets(text).replace("\\\n", "")
    text = _blank_leading_echo_lines(text)
    head, newline, rest = text.partition("\n")
    p = head.find("$(")
    if p > 0 and head[p - 1] == '"' and simple_prefix(head[:p - 1]) and message_owner(head[:p - 1]):
        head = re.sub(_PLAIN_SQ + "|" + _PLAIN_DQ, lambda m: " " * len(m.group(0)), head[:p - 1]) + head[p - 1:]
    plain = head + newline + rest
    plain = TEST_COMMAND.sub(lambda m: m.group(1) + " " * (len(m.group(0)) - len(m.group(1))), plain)
    context = SHIFT_CONTEXT.search(plain)
    return bool(context and SHIFT_OP.search(plain, context.end()))


class _Irregular(Exception):
    """The faithful reader met a shape it will not guess at (an open quote, a case in a substitution, a heredoc left open)."""


_ESCAPABLE = re.compile(r"[A-Za-z0-9]")


class _Lexer:
    """One left-to-right pass over a command line, reading it the way bash does: a backslash outside quotes takes the next
    character, a quote opens a string that ends at its own kind, a $( ) or backtick runs inside double quotes, a quoted heredoc
    body is text, an unquoted one only expands, a # opens a comment only where a word would begin. The regular expressions the
    rest of the guard uses pair quotes from the left and cannot know any of that; this reader is what they are checked against
    (issues 356, 357, 358).

    view() returns the same command with every quoted string rewritten as a plain single-quoted one that holds no quote inside
    (a quote that was part of the text becomes _), every quoted heredoc body cut out, every comment dropped, and every piece of
    code that ran inside a string or an unquoted heredoc body moved out as a $( ) of its own. The old readers can pair that text
    only one way, which is bash's."""

    def __init__(self, text, depth=0, extra=None):
        if depth > 30:
            raise _Irregular("nested too deep")
        self.s = text
        self.n = len(text)
        self.i = 0
        self.depth = depth
        self.extra = [] if extra is None else extra  # code found in unquoted heredoc bodies, appended to the end of the view
        self.continued = set()  # the index after each backslash-newline that code() dropped
        self.fed = []  # (body, text up to its line) of each heredoc that gives a shell its script
        self.frames = []  # the view so far, one list for each level of code() now open

    def _inner(self, text):
        """A reader for code found inside this one, which shares what is collected."""
        sub = _Lexer(text, self.depth + 1, self.extra)
        sub.fed, sub.frames = self.fed, self.frames
        return sub

    def view(self):
        text = self.code(False)
        if self.extra:
            text += "\n" + "\n".join(self.extra)
        return text

    def _comment_starts(self):
        s, i = self.s, self.i
        while i in self.continued:
            i -= 2  # bash drops a backslash-newline: what stands before it decides
        if i == 0 or s[i - 1] == "\n":
            return True  # every continuation is stepped over above, so this newline ends a line
        if s[i - 1] not in " \t;&|(":
            return False
        k, slashes = i - 2, 0
        while k >= 0 and s[k] == "\\":
            slashes += 1
            k -= 1
        return slashes % 2 == 0  # an odd run escapes the space (one word)

    def code(self, closer):
        s, n = self.s, self.n
        out = []
        pending = []  # heredocs opened on this line: (delimiter, quoted, strip_tabs)
        parens = 0
        line_start = 0  # index in out where the line being read began
        self.frames.append(out)
        while self.i < n:
            c = s[self.i]
            if c == "$" and s.startswith("$$", self.i):
                out.append("$$")  # the process id: a { or a quote after it is not part of an expansion
                self.i += 2
            elif c == "$" and s.startswith("${", self.i):
                if pending and "\n" in s[self.i:s.find("}", self.i) + 1]:
                    raise _Irregular("heredoc open inside a brace expansion")
                out.append(self.braces())
            elif c == "\\":
                nxt = s[self.i + 1] if self.i + 1 < n else ""
                self.i += 2 if nxt else 1
                if nxt == "\n":
                    self.continued.add(self.i)
                elif nxt:
                    out.append("\\" + nxt if _ESCAPABLE.match(nxt) else "_")
            elif c == "'":
                j = s.find("'", self.i + 1)
                if j < 0:
                    raise _Irregular("open quote")
                out.append(s[self.i:j + 1])
                self.i = j + 1
            elif c == '"':
                out.append(self.dquote())
            elif c == "$" and s.startswith("$'", self.i):
                j = self.i + 2
                while j < n and s[j] != "'":
                    j += 2 if s[j] == "\\" else 1
                if j >= n:
                    raise _Irregular("open quote")
                out.append("'" + s[self.i + 2:j].replace("'", "_") + "'")
                self.i = j + 1
            elif c == "$" and s.startswith('$"', self.i):
                self.i += 1
            elif c == "$" and s.startswith("$(", self.i):
                out.append(self.paren())
            elif c == "`":
                out.append(self.backtick())
            elif c == "#" and self._comment_starts():
                j = s.find("\n", self.i)
                self.i = n if j < 0 else j
            elif c == "\n":
                out.append("\n")
                self.i += 1
                if pending:
                    out.append(self.bodies(pending, "".join(out[line_start:-1])))
                    pending = []
                line_start = len(out)
            elif c == "<" and s.startswith("<<<", self.i):
                out.append("<<<")  # a here-string, one operator: its second < is not the start of a heredoc
                self.i += 3
            elif c == "<" and s.startswith("<<", self.i):
                out.append(self.heredoc_operator(pending))
            elif c == "(":
                parens += 1
                out.append(c)
                self.i += 1
            elif c == ")" and closer:
                if parens == 0:
                    if pending:
                        raise _Irregular("heredoc open at the end of a substitution")
                    self.i += 1
                    self.frames.pop()
                    return "".join(out)
                parens -= 1
                out.append(c)
                self.i += 1
            else:
                out.append(c)
                self.i += 1
        if closer:
            raise _Irregular("substitution not closed")
        self.frames.pop()
        return "".join(out)

    def braces(self):
        """Read an unquoted ${...} as one group, ended by the first } outside quotes: a bare { does not nest. A # in it starts no
        comment and a ; or << in it is a letter, so those are written as _ for the readers of the view."""
        s, n = self.s, self.n
        self.i += 2
        if self.i < n and s[self.i] in " \t\n|":
            raise _Irregular("command inside a brace expansion")  # ${ cmd; } runs cmd in bash 5.3
        out, depth = ["${"], 1
        while depth:
            if self.i >= n:
                raise _Irregular("open brace")
            c = s[self.i]
            if c == "\\":
                nxt = s[self.i + 1] if self.i + 1 < n else ""
                self.i += 2 if nxt else 1
                if nxt and nxt != "\n":
                    out.append("\\" + nxt if _ESCAPABLE.match(nxt) else "_")
            elif c == "'":
                j = s.find("'", self.i + 1)
                if j < 0:
                    raise _Irregular("open quote")
                out.append(s[self.i:j + 1])
                self.i = j + 1
            elif c == '"':
                out.append(self.dquote())
            elif s.startswith("$'", self.i):
                j = self.i + 2
                while j < n and s[j] != "'":
                    j += 2 if s[j] == "\\" else 1
                if j >= n:
                    raise _Irregular("open quote")
                out.append("'" + s[self.i + 2:j].replace("'", "_") + "'")
                self.i = j + 1
            elif s.startswith("$(", self.i):
                out.append(self.paren())
            elif c == "`":
                out.append(self.backtick())
            elif s.startswith("${", self.i):
                out.append("${")
                depth += 1
                self.i += 2
            elif s.startswith("$$", self.i):
                out.append("$$")
                self.i += 2
            else:
                depth -= c == "}"
                out.append("_" if c in "#;&|<>()\n" else c)
                self.i += 1
        return "".join(out)

    def heredoc_operator(self, pending):
        s, n = self.s, self.n
        j = self.i + 2
        strip = j < n and s[j] == "-"
        if strip:
            j += 1
        while j < n and s[j] in " \t":
            j += 1
        delim, quoted = [], False
        while j < n and s[j] not in " \t\n;|&<>()":
            ch = s[j]
            if ch == "\\":
                if j + 1 >= n or s[j + 1] == "\n":
                    raise _Irregular("heredoc delimiter")
                quoted = True
                delim.append(s[j + 1])
                j += 2
            elif ch in "'\"":
                k = s.find(ch, j + 1)
                if k < 0 or (ch == '"' and "\\" in s[j + 1:k]):
                    raise _Irregular("heredoc delimiter")
                quoted = True
                delim.append(s[j + 1:k])
                j = k + 1
            elif ch in "$`":
                raise _Irregular("heredoc delimiter")
            else:
                delim.append(ch)
                j += 1
        word = "".join(delim)
        if not word:
            raise _Irregular("heredoc delimiter")
        pending.append((word, quoted, strip))
        self.i = j
        return "<<" + ("-" if strip else "") + "'" + re.sub(r"\W", "_", word) + "'"

    def bodies(self, pending, line):
        """Read the bodies of the heredocs opened on the line that just ended. Returns what stands in the view: the closing rows.
        A body that gives a shell its script is code, not text: it is kept in self.fed to be checked on its own."""
        s, n = self.s, self.n
        out = []
        shell = fed_to_shell(line)
        for word, quoted, strip in pending:
            lines, found = [], False
            while self.i < n:
                j = s.find("\n", self.i)
                text = s[self.i:j] if j >= 0 else s[self.i:]
                self.i = j + 1 if j >= 0 else n
                if (text.lstrip("\t") if strip else text) == word:
                    found = True
                    break
                lines.append(text)
            if shell:
                body = "\n".join(row.lstrip("\t") if strip else row for row in lines)
                head = "".join("".join(frame) for frame in self.frames)
                self.fed.append((body if quoted else body.replace("\\\n", ""), head))
            if not quoted:
                self.extra.extend(self.expansions("\n".join(lines).replace("\\\n", "")))
            if found:
                out.append(re.sub(r"\W", "_", word) + "\n")
        return "".join(out)

    def expansions(self, text):
        """The $( ) and backtick code in text that bash expands (an unquoted heredoc body), as $( ) strings."""
        parts = self._inner(text).dq_parts(heredoc=True)
        return [p for p in parts if p.startswith("$(")]

    def dquote(self):
        self.i += 1
        parts = self.dq_parts(heredoc=False)
        return "".join(parts) if parts else "''"

    def dq_parts(self, heredoc):
        """Read double-quoted text (up to the closing quote) or a heredoc body (to the end of the text). Returns the pieces: plain
        text as a single-quoted string, each substitution as $( )."""
        s, n = self.s, self.n
        parts, lit = [], []

        def flush():
            if lit:
                parts.append("'" + "".join(lit) + "'")
                lit.clear()

        while True:
            if self.i >= n:
                if heredoc:
                    break
                raise _Irregular("open quote")
            c = s[self.i]
            if c == '"' and not heredoc:
                self.i += 1
                break
            if c == "\\":
                nxt = s[self.i + 1] if self.i + 1 < n else ""
                if nxt == "\n":
                    self.i += 2
                elif nxt in ("$", "`", "\\") or (nxt == '"' and not heredoc):
                    lit.append("_" if nxt == '"' else nxt)
                    self.i += 2
                else:
                    lit.append("\\")
                    self.i += 1
            elif c == "$" and s.startswith("$(", self.i):
                flush()
                parts.append(self.paren())
            elif c == "`":
                flush()
                parts.append(self.backtick())
            elif c == "$" and s.startswith("${", self.i):
                lit.append("${")
                self.i += 2
                depth = 1
                while depth:
                    if self.i >= n:
                        raise _Irregular("open brace")
                    d = s[self.i]
                    if d == "{":
                        depth += 1
                    elif d == "}":
                        depth -= 1
                    elif d == "\\":
                        lit.append("\\")
                        self.i += 1
                        d = s[self.i] if self.i < n else ""
                        if d in ("'", '"'):
                            d = "_"
                    elif d in ("$", "`") and (s.startswith("$(", self.i) or d == "`"):
                        flush()
                        parts.append(self.paren() if d == "$" else self.backtick())
                        continue
                    elif d in "'\"":
                        d = "_"
                    lit.append(d)
                    self.i += 1
            else:
                lit.append("_" if c == "'" else c)
                self.i += 1
        flush()
        return parts

    def paren(self):
        start = self.i + 2
        self.i = start
        inner = self.code(True)
        # only a case in code counts: a quoted word or the text of a quoted heredoc ("Handle the case where npm is missing") is a message
        if re.search(r"\bcase\b", re.sub(r"'[^']*'|\"[^\"]*\"", "", inner)):
            raise _Irregular("case in a substitution")  # its ) is not the end of the substitution
        return "$(" + inner + ")"

    def backtick(self):
        s, n = self.s, self.n
        j, buf = self.i + 1, []
        while j < n and s[j] != "`":
            if s[j] == "\\" and j + 1 < n and s[j + 1] in "`$\\":
                buf.append(s[j + 1])
                j += 2
            else:
                buf.append(s[j])
                j += 1
        if j >= n:
            raise _Irregular("backtick not closed")
        self.i = j + 1
        return "$(" + self._inner("".join(buf)).code(False) + ")"


def faithful_view(command):
    """(view, fed): the command as bash reads it (see _Lexer) and the heredoc bodies it gives to a shell."""
    lexer = _Lexer(command)
    return lexer.view(), lexer.fed


def check_command(command, cwd, exemptions):
    """The guard's decision: the command is read as it stands and, when a watched word is in it, once more as bash reads it
    (faithful_view), and each heredoc body that reading hands to a shell is checked the same way. Allowed only when every
    reading allows it, so this is never looser than check_command_text alone."""
    global _QUIET
    reason = check_command_text(command, cwd, exemptions)
    if reason or not command or not isinstance(command, str):
        return reason
    if not any(w in WATCHED_WORDS for w in re.findall(r"[a-z_]\w*", re.sub(r"['\"\\]", "", command).lower())):
        return None
    try:
        view, fed = faithful_view(command)
    except (_Irregular, RecursionError):
        log_decision(_first_watched_word(command), "refused", cwd)
        return REFUSAL_MESSAGE  # a shape the faithful reader will not guess at, with a watched word in it
    was_quiet, _QUIET = _QUIET, True
    try:
        for body, head in fed:
            reason = check_command(body, cwd_after(head, cwd), exemptions)
            if reason:
                break
        if not reason and view != command:
            reason = check_command_text(view, cwd, exemptions)
    finally:
        _QUIET = was_quiet
    if reason:  # only this reading refused: the quiet pass wrote nothing, so the log gets the one line here
        log_decision(_first_watched_word(command), "refused", cwd)
    return reason


def _first_watched_word(command):
    for w in re.findall(r"[a-z_]\w*", re.sub(r"['\"\\]", "", command).lower()):
        if w in WATCHED_WORDS:
            return w
    return "?"


_ANSI_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
                "\\": "\\", "'": "'", '"': '"', "?": "?"}
_ANSI_ESCAPE = re.compile(r"\\(?:x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|([0-7]{1,3})|c(.)|(.))", re.S)


def _ansi_c_decode(body):
    """The text of an ANSI-C string $'...' as bash reads it: \\xHH, \\NNN (octal), \\uHHHH, \\UHHHHHHHH and the one-letter escapes. A NUL ends the string."""
    def one(m):
        try:
            if m.group(1) is not None:
                return chr(int(m.group(1), 16))
            if m.group(2) is not None:
                return chr(int(m.group(2), 16))
            if m.group(3) is not None:
                return chr(int(m.group(3), 16))
            if m.group(4) is not None:
                return chr(int(m.group(4), 8) & 0xFF)
        except (ValueError, OverflowError):
            return "_"
        if m.group(5) is not None:
            return "_"  # \cX is a control character, never a letter of a command word
        return _ANSI_SIMPLE.get(m.group(6), "\\" + m.group(6))
    out = _ANSI_ESCAPE.sub(one, body)
    return out.split("\x00", 1)[0] if "\x00" in out else out


def _skip_group(text, i, opener, closer):
    """Index just past the closer that matches the opener at text[i] (nesting counted), or len(text) when it never closes."""
    depth = 0
    while i < len(text):
        if text[i] == opener:
            depth += 1
        elif text[i] == closer:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def joined_reading(text, skip_comments=False):
    """(joined, balanced): the text with every quote and backslash taken out, every $'...' string decoded, and every expansion (${...}, $name,
    $(...), a backtick pair) dropped, so the letters on either side of it touch, as they would if the expansion came out empty: n$''pm,
    $'\\x6e'pm, n${E}pm are all npm. Inside double quotes a ' is a letter and $' is two letters, as in the shell. balanced is False when a
    quote never closes. Only for finding a watched word that something is hiding; never for deciding what a command does (issue 42).
    With skip_comments a # that starts a word outside quotes is dropped with the rest of its line, so an apostrophe in a comment
    opens no quote (issue 663)."""
    out, i, n = [], 0, len(text)
    single = double = False
    escaped = -1  # the index after a backslash pair, or after a continuation inside a word: a # there is part of a word
    while i < n:
        c = text[i]
        if single:
            if c == "'":
                single = False
            else:
                out.append(c)
            i += 1
        elif c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                out.append(text[i + 1])
                escaped = i + 2
            elif i == escaped or (i > 0 and text[i - 1] not in " \t\n;&|("):
                escaped = i + 2  # the word goes on across the continuation
            i += 2
        elif skip_comments and c == "#" and not double and i != escaped and (i == 0 or text[i - 1] in " \t\n;&|("):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == '"':
            double = not double
            i += 1
        elif c == "'" and not double:
            single = True
            i += 1
        elif c == "$" and not double and text.startswith("$'", i):
            j = i + 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            out.append(_ansi_c_decode(text[i + 2:j]))
            i = j + 1
        elif c == "$" and text.startswith("${", i):
            i = _skip_group(text, i + 1, "{", "}")
        elif c == "$" and text.startswith("$((", i):
            i = _skip_group(text, i + 1, "(", ")")
        elif c == "$" and text.startswith("$(", i):
            i = _skip_group(text, i + 1, "(", ")")
        elif c == "$" and i + 1 < n and (text[i + 1].isalnum() or text[i + 1] in "_@*#?$!-"):
            i += 2
            if text[i - 1].isalpha() or text[i - 1] == "_":
                while i < n and (text[i].isalnum() or text[i] == "_"):
                    i += 1
        elif c == "`":
            j = text.find("`", i + 1)
            i = n if j < 0 else j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out), not (single or double)


def joined_view(text):
    """The joined reading of the text (see joined_reading), without the balance flag."""
    return joined_reading(text)[0]


def _watched_counts(text):
    counts = {}
    for w in re.findall(r"[a-z_]\w*", text.lower()):
        if w in WATCHED_WORDS:
            counts[w] = counts.get(w, 0) + 1
    return counts


def hides_watched_word(command):
    """True when a watched word shows only after the letters of the command are joined across quotes, decoded ANSI-C strings and
    expansions (n$''pm, $'\\x6e'pm, $'\\156pm', n${E}pm), and not in the plain reading the rest of the guard uses. Such a spelling is
    irregular: the guard cannot tell what the expansion holds, so the command is refused (issue 42). The words are counted, so a word
    that also stands plainly in the command (echo npm; n$''pm test) does not cover for a hidden one. A watched word next to a quote that
    never closes is refused too: the shell would read on, and the reading here cannot say where the word ends.
    Two readings are taken, as the text stands and with comments dropped: a hidden word in either one refuses (dropping what only
    looks like a comment, [[ x =~ (#) ]], must not hide a word), and whether the quotes close is asked of the second, where an
    apostrophe in a comment opens nothing, but only where _comment_free is sure what the comments are; otherwise it is asked of
    the text as it stands."""
    plain = _watched_counts(re.sub(r"['\"\\]", "", command))
    whole_text, balanced = joined_reading(command)
    whole = _watched_counts(whole_text)
    uncommented = _watched_counts(joined_reading(command, skip_comments=True)[0])
    free = _comment_free(command)
    if free is not None:
        balanced = joined_reading(free)[1]
    if not balanced and (plain or uncommented):
        return True
    return any(count > plain.get(w, 0) for joined in (whole, uncommented) for w, count in joined.items())


def check_command_text(command, cwd, exemptions):
    """Check a command line for host runs. Returns a refusal reason or None."""
    global _QUIET
    if not command or not isinstance(command, str):
        return None

    # A quote in a comment can pair with a later one and mask the lines between (the readers below pair quotes first), so a
    # command whose comments are certain is also checked without them. This only ever adds a refusal.
    free = _comment_free(command)
    if free is not None and free != command:
        was_quiet, _QUIET = _QUIET, True
        try:
            reason = check_command_text(free, cwd, exemptions)
        finally:
            _QUIET = was_quiet
        if reason:
            log_decision(_first_watched_word(command), "refused", cwd)
            return reason

    # The words are read with quotes and backslashes taken out, as the shell joins them (n""pm, \npm), in lower case.
    if shift_ambiguous(command) and any(w in WATCHED_WORDS for w in re.findall(r"[a-z_]\w*", re.sub(r"['\"\\]", "", command).lower())):
        return REFUSAL_MESSAGE  # cannot tell a heredoc from arithmetic here: read nothing as text

    # A heredoc body is text, not commands. Check it only where the shell would act on it.
    command, heredocs = strip_heredocs(command)
    if hides_watched_word(command):
        return REFUSAL_MESSAGE  # n$''pm, $'\x6e'pm, n${E}pm: a watched word spelled so that no reader here sees it (issue 42)
    for body, quoted, line, head in heredocs:
        body_cwd = cwd_after(head, cwd)  # the folder in effect where the shell reads the body
        if fed_to_shell(line):
            reason = check_command_text(body, body_cwd, exemptions)
            if reason:
                return reason
        elif not quoted:
            for m in HEREDOC_SUBSTITUTION.finditer(body):
                sub_cmd = m.group(1) if m.group(1) is not None else m.group(2)
                if sub_cmd and sub_cmd.strip():
                    reason = check_command_text(sub_cmd, body_cwd, exemptions)
                    if reason:
                        return reason

    command, reason = strip_substitution_heredocs(command, cwd, exemptions)
    if reason:
        return reason
    reason = check_dollar_paren(command, cwd, exemptions)
    if reason:
        return reason
    reason = check_process_substitution(command, cwd, exemptions)
    if reason:
        return reason

    # $( ) and backticks run even inside double quotes, but never inside single quotes.
    # Read twice: with comments blanked, and with only single-quoted text blanked. A # that starts a word is a comment on a command
    # line but not inside a heredoc body that has no closing row (cat <<X / # $(npm test)), where the shell still expands it.
    for unsingled in (substitution_view(command), SINGLE_QUOTED.sub(lambda m: " " * len(m.group(0)), command)):
        for m in SUBSTITUTION.finditer(unsingled):
            sub_cmd = m.group(1) if m.group(1) is not None else m.group(2)
            if sub_cmd and sub_cmd.strip():
                sub_reason = check_command_text(sub_cmd, cwd, exemptions)
                if sub_reason:
                    return sub_reason

    current_cwd = cwd
    for seg in split_segments(command):
        tokens = get_tokens(seg)
        if not tokens:
            continue
        current_cwd = update_cwd(tokens, current_cwd)
        if is_docker_command(tokens):
            continue
        reason = check_segment(tokens, current_cwd, exemptions)
        if reason:
            return reason
    return None


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except Exception:
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        return 0
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    command = tool_input.get("command")
    if not isinstance(command, str):
        return 0

    try:
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            cwd = os.getcwd()
        reason = check_command(command, cwd, read_exemptions())
    except RecursionError:
        # a command nested deeper than the parser can follow is not a message; refuse, never allow
        record_guard_refusal(payload, "unreadable")
        print(REFUSAL_MESSAGE, file=sys.stderr)
        return 2
    except Exception as e:
        print(f"docker-first-guard: allowed after an error ({type(e).__name__})", file=sys.stderr)
        return 0
    if reason:
        record_guard_refusal(payload, "docker-first")
        print(reason, file=sys.stderr)
        return 2
    return 0


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("docker-first-guard", rule, payload)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

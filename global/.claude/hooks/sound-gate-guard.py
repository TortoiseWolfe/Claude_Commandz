#!/usr/bin/env python3
"""Claude Code PreToolUse hook (Bash, Write, Edit, MultiEdit): the sound gate's refusal, on every machine that runs a session.

Jonathan, 30 Nov 2026: "Your ear is the last gate for every sound change. Merge and publish are blocked on both machines until the
sound check passes and you say yes to one 8-bar clip captured from the real game."

What it refuses (the rules themselves live in ../scripts/sound_yes.py, which merge_gate.py shares, so the two cannot disagree):
  - gh pr merge, and a gh api or curl write to repos/OWNER/REPO/pulls/N/merge, for a pull request in a guarded repo that touches what a player
    hears, unless the "Sound gate" check is green on its head commit AND his recorded yes for that head commit exists. The pull request is read
    from GitHub (gh pr view), never taken from the command's words. If it cannot be read, the merge is refused.
  - Every gh pr merge must name its repo: -R OWNER/REPO or the pull request's full address. A bare number is refused, because what it means
    depends on the folder and environment the command runs in. The merge phrase inside a commit, comment or pull request message (the value of -m,
    --message, -b, --body, --title, --notes or --comment) is text, not a merge. So is quoted text in a command that only prints or sends text (echo, printf, lane.sh --send), unless the command holds
  a heredoc or anything that could hand the text to a shell (a pipe into sh or bash, bash -c, eval, xargs, a command substitution).
  - gh api .../merges (a branch merge) in a guarded repo, and a GraphQL merge mutation anywhere (it does not show its repo).
  - base44 deploy / base44 publish run in a checkout of a guarded repo whose sound files (HEAD, committed) are not a build he said yes to.
  - Anything that writes to the sound-yes folder (the Write and Edit tools, or a shell command that names it and is not
    sound_yes.py or a plain read): his yes is recorded by the hub with `sound_yes.py record`, from his words, nowhere else.

Honest limits (also in report.md): this reads the command's text. The Base44 builder's own publish button or its MCP tools, a script file that
runs the merge, a gh alias, and a direct git push to main are not seen here; GitHub's required "Sound gate" check on main covers the website's
merge button. Any session can run `sound_yes.py record`, so the yes file is a record the hub keeps honest, not a lock. Nothing here listens
to sound; that is his ear.

stdin: the tool call as JSON. block: reason on stderr, exit 2. allow: exit 0. Fast path: a call that looks like none of the above exits 0
without importing anything or calling GitHub. Once a call is recognised, any fault refuses it (fail closed); an unreadable payload allows.
Off switch: SOUND_GATE_GUARD=off (a person's, for an emergency).
"""
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys

LOCK_DIR = "/usr/local/lib/afa-merge"  # root-owned folder (issue 474); holds sound_yes.py once locked, else the scripts folder beside the hooks
LOCKED = os.path.isdir(LOCK_DIR)
SCRIPTS = (LOCK_DIR if LOCKED
           else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))


def _lock_problem():
    """Why the locked folder cannot be trusted (issue 66), or None. It must belong to root and be closed to group and others."""
    if not LOCKED:
        return None
    try:
        st = os.stat(LOCK_DIR)
    except OSError as e:
        return "%s cannot be read (%s)" % (LOCK_DIR, type(e).__name__)
    if st.st_uid != 0 or st.st_mode & 0o022:
        return "%s is not owned by root or can be written by group or others" % LOCK_DIR
    return None


LOCK_UNSAFE = _lock_problem()
HOME = os.path.expanduser("~")

QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
SEPARATOR = re.compile(r"[\n;|&]")
SEG = r"[^\n;|&]*?"
GH = r"(?<![\w.-])gh(?:\.exe)?(?![\w.-])"
CURL = re.compile(r"(?<![\w.-])(?:curl|wget|http|https|xh)(?![\w.-])")
GH_API = re.compile(GH + SEG + r"(?<![\w-])api(?![\w-])")
PR_MERGE = re.compile(GH + SEG + r"(?<![\w-])pr(?![\w-])" + SEG + r"(?<![\w-])merge(?![\w-])")
PR_MERGE_QUOTED = re.compile(GH + r"\s+pr\s+merge(?![\w-])")
MERGE_PATH = re.compile(r"(?:pulls/[^/\s\"']+/merge|(?<=/)merges)(?![\w/-])")
PULL_MERGE = re.compile(r"repos/([\w.-]+)/([\w.-]+)/pulls/(\d+)/merge(?![\w/-])")
BRANCH_MERGE = re.compile(r"repos/([\w.-]+)/([\w.-]+)/merges(?![\w/-])")
WRITE_METHOD = re.compile(r"(?:(?<![\w-])-X|--method|--request)[\s=]*[\"']?(?:PUT|POST|PATCH|DELETE)\b", re.I)
WRITE_FLAG = re.compile(r"(?<![\w-])(?:-f|-F|-d|--field|--raw-field|--input|--data|--data-raw|--data-binary|--json|--post-data|--body-data)(?![\w-])")
# A GraphQL call whose query text cannot be read here: from a file (query=@f, -d @f, --input), from stdin, or from a variable.
GRAPHQL_HIDDEN = re.compile(r"(?:query\s*=\s*[\"']?[@$])|(?:(?<![\w-])(?:-d|--data|--data-raw|--data-binary|--json|--post-data)(?:\s+|=)[\"']?@)"
                            r"|(?<![\w-])--input(?![\w-])|<<|(?<![<\w])<(?![<(])")
MUTATION = re.compile(r"mergePullRequest|enablePullRequestAutoMerge|mergeBranch|enqueuePullRequest")
PUBLISH = re.compile(r"(?<![\w.-])base44(?:\.cmd)?(?:[ \t]+-[\w-]+(?:=\S+)?)*[ \t]+(?:deploy|publish)(?![\w-])")
# The record folder as a path (state/sound-yes) or through its test hook; the bare words "sound-yes" in a commit message are not a path.
YES_FOLDER = re.compile(r"state/sound-yes|SOUND_YES_DIR|/sound-yes(?:/|$|[\s\"'])")
# One `git remote -v` line whose whole address is a GitHub repo: "name<TAB>address (fetch|push)".
GITHUB_REMOTE_LINE = re.compile(r"^\S+\s+(?:https?://(?:[^@/\s]+@)?|ssh://git@|git@)github\.com[/:][\w.-]+/[\w.-]+?(?:\.git)?/?\s+\((?:fetch|push)\)\s*$")
GITHUB_URL = re.compile(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?(?=[/\s\"'#?]|$)")
MESSAGE_FLAG = re.compile(r"(?:^|\s)(?:-m|--message|-b|--body|--title|--notes|--comment)(?:\s+|=)$")
GIT_OR_GH_SEGMENT = re.compile(r"[\s(]*(?:[A-Za-z_]\w*=\S*\s+)*(?:git|gh)(?:\.exe)?\s")
WORD_SPLIT = re.compile(r"[\s\"';&|()<>=,`]+")
READ_ONLY = {"ls", "cat", "stat", "head", "tail", "wc", "grep", "sha256sum", "jq", "test", "file", "du", "echo", "printf"}
FLAGS_WITH_VALUE = {"-R", "--repo", "-b", "--body", "-F", "--body-file", "-t", "--subject", "-A", "--author-email", "--match-head-commit"}
TIMEOUT = 20


class Refuse(Exception):
    pass


def segment(text, start):
    left = 0
    for m in SEPARATOR.finditer(text, 0, start):
        left = m.end()
    m = SEPARATOR.search(text, start)
    return left, (m.start() if m else len(text))


def load_library():
    if LOCK_UNSAFE:
        raise Refuse("the root-owned folder cannot be trusted (%s), so sound_yes.py is not loaded from it and a sound change "
                     "cannot be checked; a person with root fixes the folder first." % LOCK_UNSAFE)
    path = os.path.join(SCRIPTS, "sound_yes.py")
    try:
        spec = importlib.util.spec_from_file_location("sound_yes", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:
        raise Refuse("sound_yes.py could not be loaded from %s (%s), so a sound change cannot be checked; a person installs it "
                     "(sudo install -m 755 global/.claude/scripts/sound_yes.py /usr/local/lib/afa-merge/ once that folder exists, "
                     "else cp it to ~/.claude/scripts/)." % (SCRIPTS, type(e).__name__))


def expand(text):
    if text == "~" or text.startswith("~/"):
        text = HOME + text[1:]
    return text.replace("${HOME}", HOME).replace("$HOME", HOME)


def folders(command, cwd):
    """The folders the command runs in: the session's own, plus every cd, pushd and git -C target."""
    out = []
    if isinstance(cwd, str) and os.path.isabs(cwd):
        out.append(os.path.normpath(cwd))
    words = [w for w in WORD_SPLIT.split(command) if w]
    for i, w in enumerate(words):
        if w not in ("cd", "pushd", "-C") or i + 1 >= len(words):
            continue
        target = expand(words[i + 1])
        if "$" in target or target == "-":
            raise Refuse("the command changes folder through a variable, so the repo it acts on cannot be read; name the repo with -R OWNER/REPO.")
        new = [os.path.normpath(target)] if os.path.isabs(target) else [os.path.normpath(os.path.join(b, target)) for b in out]
        out.extend(f for f in new if f not in out)
    return out


def git_top_and_repo(folder):
    """(top-level folder, 'owner/repo') of the git checkout holding folder, or (None, set())."""
    try:
        top = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=3)
        remotes = subprocess.run(["git", "-C", folder, "remote", "-v"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None, set()
    if top.returncode != 0:
        return None, set()
    return top.stdout.strip(), {m.group(1) + "/" + m.group(2) for m in GITHUB_URL.finditer(remotes.stdout)}


def read_pr(lib, selector, repo, cwd):
    cmd = ["pr", "view"] + ([selector] if selector else []) + (["-R", repo] if repo else []) + ["--json", "number,url,headRefOid,statusCheckRollup,state"]
    r = lib.gh_run(cmd, cwd if isinstance(cwd, str) and os.path.isdir(cwd) else None)
    if r is None or r.returncode != 0:
        raise Refuse("GitHub would not say which pull request this merges (%s), so whether it touches sound is not known."
                     % ((r.stderr.strip().splitlines() or ["no answer"])[0][:120] if r else "gh did not run"))
    try:
        pr = json.loads(r.stdout)
    except ValueError:
        raise Refuse("GitHub's answer about this pull request could not be read.")
    parts = (pr.get("url") or "").split("/")
    if len(parts) < 5:
        raise Refuse("GitHub's answer about this pull request had no address.")
    return "/".join(parts[3:5]), pr


def judge_pr(lib, repo, pr, cwd):
    why = lib.merge_block(repo, pr.get("number"), pr.get("headRefOid") or "", pr.get("statusCheckRollup"), cwd)
    if why:
        raise Refuse("%s (%s, pull request %s)" % (why, repo, pr.get("number")))


def gh_pr_merge(lib, part, cwd, command):
    try:
        words = shlex.split(part)
    except ValueError:
        raise Refuse("this merge command could not be read (unbalanced quotes), so it is refused.")
    low = [w.lower() for w in words]
    try:
        i = next(k for k in range(len(low) - 1) if low[k] == "pr" and low[k + 1] == "merge")
    except StopIteration:
        raise Refuse("this merge command could not be read, so it is refused.")
    selector, repo, k = None, None, i + 2
    while k < len(words):
        w = words[k]
        if w in ("-R", "--repo") and k + 1 < len(words):
            repo = words[k + 1]
            k += 2
        elif w.startswith("--repo="):
            repo = w.split("=", 1)[1]
            k += 1
        elif w.startswith("-R") and len(w) > 2 and not w.startswith("--"):
            repo = w[2:]
            k += 1
        elif w in FLAGS_WITH_VALUE:
            k += 2
        elif w.startswith("-"):
            k += 1
        else:
            selector = selector or w
            k += 1
    if any(ch in (selector or "") + (repo or "") for ch in "$`(") or not re.fullmatch(r"[\w./:#-]*", (selector or "") + (repo or "")):
        raise Refuse("this merge names its pull request or repo through a variable, so it cannot be checked; name them plainly (gh pr merge N -R OWNER/REPO).")
    if re.search(r"(?<![\w-])GH_HOST\s*=", command):
        raise Refuse("this merge sets GH_HOST, which changes the host it acts on after the check reads it; drop the variable.")
    # The cause of every "which repo does a bare number mean" gap (folder changes, GH_REPO, any VAR=value, git -C): a merge must name its repo, so
    # nothing around it can change what it means. A -R value or a full address is read from the command's own words, never from the folder or environment.
    if repo is not None:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise Refuse("this merge's -R value is not OWNER/REPO, so the repo it acts on cannot be checked; write -R OWNER/REPO.")
    elif not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+/?", selector or ""):
        raise Refuse("a merge must name its repo, so a bare pull request number cannot be checked: write gh pr merge N -R OWNER/REPO, "
                     "or give the pull request's full address (https://github.com/OWNER/REPO/pull/N).")
    found, pr = read_pr(lib, selector, repo, cwd)
    judge_pr(lib, found, pr, cwd)


def api_merge(lib, part, cwd):
    if BRANCH_MERGE.search(part):
        for o, r in BRANCH_MERGE.findall(part):
            if lib.cfg_of("%s/%s" % (o, r)):
                raise Refuse("a branch merge in %s/%s goes round the pull request, so it is refused there; open a pull request and let it pass the sound gate." % (o, r))
    found = PULL_MERGE.findall(part)
    if len(found) != len(MERGE_PATH.findall(part)) - len(BRANCH_MERGE.findall(part)):
        raise Refuse("this merge does not show which repo and pull request it acts on, so it is refused; use gh pr merge N -R OWNER/REPO.")
    for o, r, n in found:
        repo, pr = read_pr(lib, n, "%s/%s" % (o, r), cwd)
        judge_pr(lib, repo, pr, cwd)


def multiline_message_ok(command, m):
    """Issue 421: True when the quoted string m, which spans lines, is the value of a message flag in ONE plain git commit/tag or gh issue/pr/release
    comment/create/edit command whose every word before it is on the verb's list, and nothing follows it but a short chain of plain read-only git commands.
    Allowlist, fail closed (the same reading as without_message_heredocs, for a message written inline): the raw text before the string has no newline, `$`,
    backtick, backslash, `#` or heredoc and is split into words by the shell's own rules; the string is exactly one more word; it holds no `$` and no backslash,
    so nothing in it expands or hides a quote; and what follows it is CUT_TAIL_OK (so it cannot be piped to a shell or read back and run)."""
    text, before, tail = m.group(0), command[:m.start()], command[m.end():]
    if before[-1:] not in (" ", "\t") or re.search(r"[\n`$\\#]|<<", before) or re.search(r"[$\\]", text):
        return False
    seen = QUOTED.sub(lambda q: "Q" * len(q.group(0)), before)
    if ("'" in seen or '"' in seen or RUNNER.search(seen) or not PLAIN_MESSAGE_COMMAND.fullmatch(seen)
            or not dash_words_listed(before) or not message_options_ok(seen)):
        return False
    try:
        if len(shlex.split(command[:m.end()], posix=True)) != len(shlex.split(before, posix=True)) + 1:
            return False
    except ValueError:
        return False
    return bool(CUT_TAIL_OK.fullmatch(tail))


# The end of a command segment: a newline, ;, | or a bare & (not the & of a redirect such as 2>&1 or &>file, which sits inside one command).
# A | right after > is the clobber redirect (>|file), not a pipe.
SEGMENT_END = re.compile(r"[\n;]|(?<!>)\||(?<![<>])&(?!>)")


def seen_all(command):
    return QUOTED.sub(lambda q: "Q" * len(q.group(0)), command)


def quoted_text_expands(seg, skip=None):
    """True when a word of the command segment could expand into something else before the command runs: outside quotes any $, backtick, backslash (an escaped
    option, or a line continuation that joins the next line), brace, glob character or tilde; inside double quotes any $, backtick or backslash. Single-quoted strings
    never expand. The message string itself (at position `skip`) is exempt: its text is the thing being blanked. From the security review of the issue 420 fix."""
    def keep(q):
        t = q.group(0)
        if q.start() == skip or t[0] == "'" or not re.search(r"[$`\\]", t):
            return "Q" * len(t)
        return t
    plain = QUOTED.sub(keep, seg)
    # The one tilde that is plain: the start of the path of git -C (git -C ~/dir commit), the home folder, never an option.
    plain = re.sub(r"(?<=\s)(-C\s+)~(?=[A-Za-z0-9_./-]*(?:\s|$))", r"\1", plain)
    return bool(re.search(r"[$`\\{}*?\[~]", plain))


def mask_messages(command):
    """Blank a quoted string that is only message text: the value of -m, --message, -b, --body, --title, --notes or --comment (a commit message,
    a comment, a pull request body), but only in a command that starts with git or gh. Never after echo, printf, bash -c, watch, xargs or any
    other program that can run what it is given; a double-quoted string that runs a command ($( or a backtick) is kept; so is everything when
    the command holds a heredoc, or the string spans lines, or a # comment came first on the line. Same length, so every position in the command still lines up."""
    def blank(m):
        text = m.group(0)
        before = command[:m.start()]
        if not MESSAGE_FLAG.search(before) or (text[0] == '"' and ("$(" in text or "`" in text)):
            return text
        # A heredoc body or a string that spans lines is where our quote pairing and the shell's can differ; read those in full, except a message that
        # passes the allowlist of multiline_message_ok (issue 421: an inline issue or comment body of several lines that only mentions the merge command).
        if "<<" in command or ("\n" in text and not multiline_message_ok(command, m)):
            return text
        # The flag must belong to a git or gh command (not bash -c -b '...', watch -b '...'): the command segment this string sits in starts with
        # git or gh. Earlier quoted text is blanked first so a ; or | inside it does not cut the segment. A # earlier on the line makes the rest
        # a shell comment, whose quote marks are not quotes, so nothing there is blanked.
        seen = QUOTED.sub(lambda q: "Q" * len(q.group(0)), before)
        line = seen[seen.rfind("\n") + 1:]
        if re.search(r"(?:^|\s)#", line):
            return text
        start = segment(seen, len(seen))[0]
        if not GIT_OR_GH_SEGMENT.match(seen[start:]):
            return text
        # Issue 420: an option that opens the editor (git commit -e -m '...') or reads the message from elsewhere could run the text if an earlier call
        # made the editor a shell. git takes its options in any order, so the WHOLE command segment (up to the next separator) is read, not only the words
        # before the string: every dash word in it must be on the verb's list (the same allowlist the cut heredoc paths use), a variable before the verb must
        # be a harmless one, and no word may expand (a $VAR or glob could become an option).
        end = SEGMENT_END.search(seen_all(command), m.end())
        seg = command[start:end.start() if end else len(command)]
        if quoted_text_expands(seg, m.start() - start) or not dash_words_listed(seg):
            return text
        return "Q" * len(text)
    return QUOTED.sub(blank, command)


# Text-only commands: echo and printf print their words, lane.sh --send types a message into a lane's window (a model reads it, no shell does), and
# muse_poll_record.sh inbox-self appends its one line to the hub inbox (a printf into a file, 18 Dec 2026: a Job line that described a refused merge was itself refused).
INERT_START = re.compile(r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:echo|printf(?!\s+-v)|(?:\S*/)?lane\.sh\s+--send|(?:(?:~|" + re.escape(os.path.expanduser("~")) + r")/\.claude/scripts/)?muse_poll_record\.sh\s+inbox-self)(?=\s|$)")
# Anything in a command that could hand text to a shell or another interpreter, or expand into a command: such a command keeps every quoted string readable.
RUNNER = re.compile(r"(?<![\w.-])(?:sh|bash|zsh|dash|ksh|csh|tcsh|fish|eval|source|exec|xargs|env|sudo|su|ssh|tmux|watch|parallel|nohup|timeout|script|find"
                    r"|python[\d.]*|perl|ruby|node|php|lua|awk|gawk|make|ninja|just|rake|npm|npx|deno|bun)(?![\w.-])|\$\(|`|<\(|>\(|(?<![\w.-])\.\s+\S")


# Issue 421: a search (grep, egrep, fgrep, rg) only reads: its quoted words are a pattern, a path or a number. Not when an option could make it run a program
# (rg --pre COMMAND, --hostname-bin), so, as for gh and git above, EVERY dash word of the segment must be on this list (an exact long option with an optional
# =value, or a short group of listed letters), else the segment keeps its quoted text readable.
MATCHER_START = re.compile(r"\s*(?:grep|egrep|fgrep|rg)(?=\s)")
MATCHER_LONGS = {"--regexp", "--ignore-case", "--no-ignore-case", "--line-number", "--count", "--files-with-matches", "--files-without-match", "--no-messages",
                 "--with-filename", "--no-filename", "--recursive", "--extended-regexp", "--fixed-strings", "--word-regexp", "--line-regexp", "--invert-match",
                 "--only-matching", "--quiet", "--max-count", "--after-context", "--before-context", "--context", "--color", "--colour", "--include", "--exclude",
                 "--null", "--text", "--smart-case", "--hidden", "--glob", "--type", "--fixed-strings"}
MATCHER_SHORTS = "eEFPwxsqoaIinvcLlHhrRmABCgtS0123456789"  # the digits are the short form of the context lines (-3)


# A command that defines a function (`grep() { eval "$1"; }`) or an alias can make the word grep, rg or echo run anything, so nothing in it is blanked.
REDEFINES = re.compile(r"(?:^|[\s;&|(){])(?:function\s+\S|[\w.:-]+\s*\(\s*\)|alias(?=\s))")


def matcher_segment_ok(seg):
    """True when seg (one command segment, quotes intact) is a search whose every dash word is on the allowlist above, and which holds no `$` or backtick
    at all (a variable could hold an option: `l=--pre=sh; rg $l x`)."""
    if re.search(r"[$`\\]", seg):
        return False  # a `$` or backtick anywhere (our quote pairing could hide one from us and not from the shell), and a backslash can hide a quote from our pairing and not from the shell's
    if "#" in seg or "\n" in seg:
        return False  # a hash starts a shell comment whose quote mark is no quote, and a newline ends the command: the shell may pair the quotes another way and run a line we blanked
    if re.search(r"['\"]", QUOTED.sub("", seg)):
        return False  # a quote mark our pairing did not take as a string: the shell may pair it another way
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        return False
    for w in words[1:]:
        if w.startswith("--"):
            if w.partition("=")[0] not in MATCHER_LONGS:
                return False
        elif w.startswith("-") and (len(w) < 2 or not all(c in MATCHER_SHORTS for c in w[1:])):
            return False
    return True


# Issue 521: a command segment that is only `name="text"` (one or more, each value one quoted string) sets a shell variable and runs nothing.
ASSIGN_ONLY = re.compile(r"\s*(?:[A-Za-z_]\w*=(?:'[^']*'|\"(?:\\.|[^\"\\])*\")[ \t]*)+")
# Anything that could carry a variable's text somewhere the check below cannot follow: export, declare and the like (the value reaches a child program), an
# indirect expansion ${!x}, or a name reference.
VARIABLE_ESCAPES = re.compile(r"(?<![\w.-])(?:export|declare|typeset|readonly|local|set|setenv|env)(?![\w.-])")
# Read on the text with its quotes (`echo "${msg@P}"` expands a prompt string, which runs a $( ) in the value).
VARIABLE_EXPANSIONS = re.compile(r"\$\{!|\$\{[\w@*#]*@")
# Only a plain lowercase name is a message holder: an upper-case one is often an environment or shell variable a program reads (GIT_PAGER, PAGER, EDITOR, BASH_ENV, PS4),
# and these two are lower-case shell variables bash itself reads.
MESSAGE_NAME = re.compile(r"[a-z][a-z0-9_]*")
SHELL_READS_LOWER = frozenset({"auto_resume", "histchars"})
# Each quoted string is written as \x00 then \x01 for the rest of its length. A quote glued to a word (e'v'al), two strings side by side ('$m'"sg"), a string that
# opens a command segment ("eval" "$x") or follows a $ ($'eval'), or a backslash outside a string, can spell a command name or a variable name we cannot read.
GLUED_QUOTE = re.compile(r"[^\s=]\x00|\x01[^\x01\s;&|<>)]|\\")  # a string opens only after white space or `=` and closes only before white space, ; & | < > ) or the end
# A quoted word where the command word stands, after any prefix word (command "eval", ! "eval", if "eval"): the shell runs what the string says.
QUOTED_COMMAND_WORD = re.compile(r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:command|builtin|exec|time|nohup|if|then|do|else|elif|while|until|!|\{)\s+)*\x00")
# A $ or a backtick outside every string (${x}are, $d, ( $d ), time -p $d, a$(cmd)): the shell can build a command's name at run time, so it can be declare, eval
# or anything else the text above cannot see. Read on the unquoted text. The usual message shape keeps its $ inside a string ("$msg"), so it is not touched.
UNQUOTED_EXPANSION = re.compile(r"[$`]")
# A name reference (declare -n r=_) or an indirect expansion (${!n}) reaches variables, and $_, by a name we cannot read.
NAME_REFERENCE = re.compile(r"(?<![\w.-])(?:declare|typeset|local)(?![\w.-])|\$\{!")  # any declare, typeset or local (its options can be built or quoted any way), and ${!
# The shell's `$_` is the last argument of the previous command (echo 'gh pr merge 7'; $_ runs the echoed text), so a command that uses it reads every string.
LAST_ARGUMENT = re.compile(r"\$\{?_(?![\w])")


def segment_bounds(plain):
    """(start, end) of each command segment of the text, cut at the separators."""
    bounds, start = [], 0
    for sep in list(SEPARATOR.finditer(plain)) + [None]:
        bounds.append((start, sep.start() if sep else len(plain)))
        start = sep.end() if sep else len(plain)
    return bounds


def blank_inert_text(masked):
    """Blank the quoted strings of a command segment that only prints or sends text (echo, printf, lane.sh --send), so a memory note or a lane message that
    merely MENTIONS the merge command is not read as a merge. Nothing is blanked when the command holds a heredoc or anything that could run text (a pipe
    into a shell, bash -c, eval, xargs, a command substitution outside single quotes...); a double-quoted string with $( or a backtick is kept. Same length."""
    if "<<" in masked:
        return masked
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), masked)
    if (UNQUOTED_EXPANSION.search(plain) or RUNNER.search(plain) or LAST_ARGUMENT.search(masked) or NAME_REFERENCE.search(plain) or NAME_REFERENCE.search(re.sub(r"[\\'\"]", "", masked)) or REDEFINES.search(plain) or REDEFINES.search(re.sub(r"[\\'\"]", "", masked))):  # also with quote marks and backslashes gone: gr\ep() {...}
        return masked

    def keep_or_blank(m):
        text = m.group(0)
        if text[0] == '"' and ("$(" in text or "`" in text):
            return text
        return "Q" * len(text)
    nul = QUOTED.sub(lambda m: "\x00" + "\x01" * (len(m.group(0)) - 1), masked)
    bounds = segment_bounds(plain)
    glued = GLUED_QUOTE.search(nul) or any(QUOTED_COMMAND_WORD.match(nul[a:b]) for a, b in bounds)
    out, last, assigns = [], 0, []
    for sep in list(SEPARATOR.finditer(plain)) + [None]:
        end = sep.start() if sep else len(plain)
        seg = masked[last:end]
        inert = INERT_START.match(plain[last:end]) or (MATCHER_START.match(plain[last:end]) and matcher_segment_ok(seg))
        if (not inert and not glued and ASSIGN_ONLY.fullmatch(seg) and not VARIABLE_ESCAPES.search(plain)
                and not VARIABLE_EXPANSIONS.search(masked)):
            assigns.append(len(out))  # issue 521: `msg="text"` on its own is text, if the variable only ever lands in blanked text (checked below)
        out.append(QUOTED.sub(keep_or_blank, seg) if inert else seg)
        if sep:
            out.append(masked[end:sep.end()])
        last = sep.end() if sep else end
    before = list(out)
    for i in assigns:
        seg = before[i]
        names = re.findall(r"([A-Za-z_]\w*)=", QUOTED.sub(lambda m: "Q" * len(m.group(0)), seg))
        if "$" in seg or "`" in seg:
            continue  # a value that expands or runs something (a[$(cmd)] read as arithmetic, ${v@P}) is never text
        if not all(MESSAGE_NAME.fullmatch(n) and n not in SHELL_READS_LOWER and n not in os.environ for n in names):
            continue
        # The variable's name may stand nowhere in the rest of the command, other assignments included (b="$a" hands a's text on): every use must already
        # be inside a blanked lane.sh --send, echo or printf string. A bare $msg, ${msg}, (( msg )), "$msg" as a command word, or a use in a segment that
        # runs something, stays in the text, and then the assignment stays readable.
        rest = "".join(p for j, p in enumerate(before) if j != i)
        if not any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", rest) for n in names):
            out[i] = QUOTED.sub(keep_or_blank, seg)
    return "".join(out)


HEREDOC_MARK = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\([A-Za-z_]\w*)|([A-Za-z_]\w*))(?=[\s;|&<>()]|$)")
# The commands whose heredoc is only text: cat and tee (a file written), git commit and tag (a message), gh issue, pr and release comment, create or edit, lane.sh --send.
TEXT_SINK = re.compile(r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:cat|tee|git\s+(?:-C\s+~?[A-Za-z0-9_./:@=,+-]+\s+)*(?:commit|tag)|gh\s+(?:issue|pr|release)\s+(?:comment|create|edit)|(?:\S*/)?lane\.sh\s+--send)(?=\s|$)")


# The whole text before a message substitution, quoted strings already blanked: one git commit/tag or gh issue/pr/release command and its words, on one line.
PLAIN_MESSAGE_COMMAND = re.compile(r"[ \t]*(?:git[ \t]+(?:commit|tag)|gh[ \t]+(?:issue|pr|release)[ \t]+(?:comment|create|edit))(?:[ \t]+[^\s;|&<>(){}$`\\#]+)*[ \t]*")
# A flag that opens the editor: --edit, --editor, or a short flag group holding e (-e, -ae).
EDIT_FLAG = re.compile(r"(?:^|\s)(?:--edit|--editor|-[A-Za-z]*e[A-Za-z]*)(?=\s|=|$)")
# The options a cut message may sit behind, per command (sixth blind review). A list of bad options can never be complete: git takes any unique prefix of a long option
# (--edi is --edit), and several options hand the message to a program (an editor, a template, a trailer, a signing program, a web page). So every word that starts
# with a dash must be on the command's list; a word that is not on it keeps the command whole. Long options are whole words (no prefix), short ones may be grouped
# (-am) only from the letters listed.
_GH_LONG = {"--repo", "--title", "--body", "--notes", "--label", "--assignee", "--base", "--head", "--draft", "--project", "--reviewer", "--prerelease", "--latest", "--comment", "--approve", "--request-changes"}
MESSAGE_OPTIONS = {
    ("git", "commit"): ({"--message", "--all", "--allow-empty", "--amend", "--no-edit", "--no-verify", "--quiet", "--verbose", "--author", "--date", "--cleanup", "--signoff"}, "amnqsv"),
    ("git", "tag"): ({"--annotate", "--message", "--force"}, "amf"),
    ("gh", "issue"): (_GH_LONG, "RtblaBHdprc"),
    ("gh", "pr"): (_GH_LONG, "RtblaBHdprc"),
    ("gh", "release"): (_GH_LONG, "RtblaBHdprc"),
}


# The options of those commands that take the next word as their value (the only place a quoted word may stand), per program.
VALUE_OPTIONS = {
    "git": ({"--message", "--author", "--date", "--cleanup"}, "m"),
    "gh": ({"--repo", "--title", "--body", "--notes", "--label", "--assignee", "--base", "--head", "--project", "--reviewer"}, "RtblaBHpr"),
}
# A word with no quote mark and no glob, tilde, brace or other expansion character: the shell passes it on exactly as written.
LITERAL_WORD = re.compile(r"[A-Za-z0-9_./:@=,+-]+")


# Ninth blind review (the same trick with gh's web flag: `--title --body "--web" --body ...`, `-t -b "-w"`): pairing options with their values cannot be made
# complete (git reads `-m -m` as message "-m", gh and git differ on what a dash word after an option is), and a list of bad words can never be complete either. So
# every word that starts with a dash, with its quotes removed and wherever it sits, whatever it seems to be the value of, must be on the verb's allowlist.
# Variables that may stand before git or gh in a message command: who wrote it and when, the language and the zone. Any other one (the commit editor, a
# pager, a config path) keeps the command whole: a variable set in the same command can make the program that opens or reads the message a shell.
HARMLESS_VARS = {"GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_COMMITTER_DATE", "LANG", "LC_ALL", "TZ"}
VAR_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
# The path after git -C: a literal word, or one that starts with ~ (the home folder; quoted_text_expands allows that one tilde).
LITERAL_PATH = re.compile(r"~?[A-Za-z0-9_./:@=,+-]*")


def dash_words_listed(segment_text):
    """True when the WHOLE command segment (raw text, from its first word to the next separator, the message string and any heredoc marker's trailing words
    included) is a plain message command: only harmless variables before git or gh, only `-C <literal path>` before git's verb, and EVERY word that starts with a
    dash, with its quotes removed and wherever it sits, whatever it seems to be the value of, is an exact long option of the verb's list (an optional =value after
    it) or a short group built only from the verb's listed letters. A leading ( or trailing ) of a subshell is ignored. A one-line message that itself starts with a dash
    (-m '- fix') is a dash word too, so it keeps the command whole (fail closed; the text is then read as before). Text that cannot be split into words (an
    unclosed quote), or one with no verb to look up, is False: the command stays whole."""
    try:
        words = shlex.split(segment_text.strip(" \t()"), posix=True)
    except ValueError:
        return False
    i = 0
    while i < len(words) and VAR_ASSIGN.match(words[i]):
        if words[i].partition("=")[0] not in HARMLESS_VARS:
            return False
        i += 1
    if i >= len(words) or words[i] not in ("git", "gh"):
        return False
    prog = words[i]
    i += 1
    while prog == "git" and i + 1 < len(words) and words[i] == "-C" and LITERAL_PATH.fullmatch(words[i + 1]) and not words[i + 1].startswith("-"):
        i += 2
    if i >= len(words):
        return False
    longs, shorts = MESSAGE_OPTIONS.get((prog, words[i]), (set(), ""))
    prev = ""
    # A redirect word (2>&1) is dropped by the shell before the program sees its words, so it must not count as the word before a --: with one anywhere outside
    # quotes a bare -- is never read as the end of the options (fail closed: it then fails the list). From the automated security review.
    has_redirect = bool(re.search(r"[<>]", seen_all(segment_text)))
    for w in words[i + 1:]:
        # A bare -- ends the options: what follows is paths (git commit -m 'note' -- file.txt). But right after an option it is that option's VALUE (git commit -m -- -e
        # reads the message "--" and -e is still an option), so it ends them only when the word before it is not a dash word.
        if w == "--" and not prev.startswith("-") and not has_redirect:
            break
        prev = w
        if not w.startswith("-"):
            continue
        if w.startswith("--"):
            if w.partition("=")[0] not in longs:
                return False
        elif len(w) < 2 or not all(c in shorts for c in w[1:]):
            return False
    return True


def message_options_ok(seen):
    """True when every word before a cut message is plain and every dash word is on its command's list (MESSAGE_OPTIONS).
    `seen` has its quoted strings blanked to Q, so a quoted word is only the value of an option that takes one (`--title 'x'`, `--title='x'`): a quoted
    `"--edit"` would otherwise read as QQQQQQQQ and pass. A word with a glob or other expansion character (`*`, `?`, `[`, `~`) is refused: it can expand to a
    file name that is an option. Both from the automated security review of the sixth fix."""
    words = seen.split()
    longs, shorts = MESSAGE_OPTIONS.get((words[0], words[1]), (set(), ""))
    vlongs, vshorts = VALUE_OPTIONS[words[0]]
    if (words[0], words[1]) == ("gh", "release"):
        vshorts = vshorts.replace("p", "")  # in gh release, -p is --prerelease and takes no value
    takes_value = False  # the word before is an option waiting for its value
    for w in words[2:]:
        was_waiting, takes_value = takes_value, False
        if was_waiting and w.startswith("-"):
            return False  # `--title -b 'text'`: the dash word is the value of the option before it, so the quoted text after it is not a message flag's value
        if w.startswith("--"):
            name, eq, value = w.partition("=")
            if name not in longs or (value and not (LITERAL_WORD.fullmatch(value) or re.fullmatch(r"Q+", value))):
                return False
            takes_value = not eq and name in vlongs
        elif w.startswith("-"):
            if not (len(w) > 1 and all(c in shorts for c in w[1:])):
                return False
            # Walk the letters: at the first letter that takes a value, any letters after it ARE its value (-mm is message "m", -at is assignee "t"),
            # so the next word is a value only when that letter ends the group.
            for i, c in enumerate(w[1:], 1):
                if c in vshorts:
                    takes_value = i == len(w) - 1
                    break
        elif was_waiting:
            if not (LITERAL_WORD.fullmatch(w) or re.fullmatch(r"Q+", w)):
                return False
        elif not LITERAL_WORD.fullmatch(w) or "Q" in w:
            return False
    return True

SUBST_HEREDOC = re.compile(r"\"\$\([ \t]*cat[ \t]+<<[ \t]*'([A-Za-z_]\w*)'[ \t]*\n")
SUBST_END = re.compile(r"\n[ \t]*\)\"")
# What may follow a cut message: nothing, or `&&` / `;` and a plain git status, log, diff, show or add with plain words (no `=`, quote, `$`, `|`, `>`, `\`, `-c`).
# Not push: `git push --receive-pack sh` runs a program.
# A word is a path or revision (no leading dash) or one flag from a short list that takes no value: `--output FILE`, `--format X`, `-O`, `--ext-diff` and the like are refused (second security review).
_TAIL_FLAG = r"(?:-[1-5Aaus]|--(?:stat|oneline|cached|staged|short|porcelain|name-only|name-status|shortstat|all)?)(?![\w=-])"
_TAIL_WORD = r"(?:" + _TAIL_FLAG + r"|[A-Za-z0-9_./:@~^][A-Za-z0-9_./:@~^-]*)"
# Job 304: the chain may end with an output trim, ` 2>&1` and one `| tail` or `| head` with a plain count (`-2`, `-n 3`), nothing after it: no second pipe, no file, no runner.
_TAIL_TRIM = r"(?:[ \t]+2>&1)?(?:[ \t]*\|[ \t]*(?:tail|head)(?:[ \t]+-(?:n[ \t]*)?[0-9]+)?)?"
CUT_TAIL_OK = re.compile(r"(?:[ \t]*(?:&&|;)[ \t]*git[ \t]+(?:status|log|diff|show|add)(?:[ \t]+" + _TAIL_WORD + r")*)*" + _TAIL_TRIM + r"[ \t]*\n?")
# Job 304: one leading `cd <literal folder> &&` is stripped from the text the checks read (the cut output keeps it). The folder is one literal word, not an option, not quoted.
LEADING_CD = re.compile(r"[ \t]*cd[ \t]+(?!-)" + LITERAL_PATH.pattern + r"(?<=[^ \t])[ \t]*&&[ \t]*")


def without_message_heredocs(command):
    """A leading `cd <folder> &&` is set aside (Job 304) and put back on the result; the message cut itself is `_cut_message_heredocs`."""
    m = LEADING_CD.match(command)
    if not m or m.end() == len(command):
        return _cut_message_heredocs(command)
    return command[:m.end()] + _cut_message_heredocs(command[m.end():])


def _cut_message_heredocs(command):
    """Cut a message written the usual way, git commit -m "$(cat <<'EOF' ... EOF )" or gh issue create --body "$(cat <<'EOF' ... EOF )": 16 Dec 2026, an issue body that
    only quoted the merge command in such a message was refused as a merge. Allowlist, fail closed: the substitution is cut (replaced by "Q") only when it is the
    value of a message flag (-m, --message, -b, --body, --title, --notes, --comment) of a git commit or tag or a gh issue, pr or release command (comment, create or edit),
    the delimiter is one quoted word (so the body does not expand), the terminator is a line of just that word, the next thing is a line holding only the closing
    )" , and the text before it on its line has no # and no other heredoc or substitution; every dash word before the message must be an exact listed long option
    (--opt or --opt=value) or a short group of listed letters (dash_words_listed), else the command stays whole. Anything else (sh -c "$(cat <<'EOF'...), eval, echo, gh pr merge --body,
    an unquoted delimiter, text after the terminator) stays whole and is read as before. What follows the message is still read."""
    if "$(" not in command or "<<" not in command:
        return command
    out, pos = [], 0
    while True:
        m = SUBST_HEREDOC.search(command, pos)
        if not m:
            break
        before = "".join(out) + command[pos:m.start()]
        # the RAW text before the substitution has no newline, heredoc, substitution or backtick: blanking the quoted strings first would hide a
        # heredoc start and its newline that sit inside a string whose quote spans lines ("$(tee <<'A' <newline> x"), which bash runs (third blind review)
        # (and no `$` at all: a parameter default with nested quotes, "${x:-"'"}", reads as two balanced strings here but as one word to bash, so the
        # quote after it pairs differently and the body line runs; fourth blind review)
        raw_unsafe = bool(re.search(r"[\n`$]|<<", before))
        seen = QUOTED.sub(lambda q: "Q" * len(q.group(0)), before)
        line = seen[seen.rfind("\n") + 1:]
        body_start = m.end()
        end = None
        lines = command[body_start:].split("\n")
        offset = body_start
        for ln in lines:
            if ln == m.group(1):
                end = offset
                break
            # bash ends a here-document inside a command substitution at a line that is the end marker followed by a closing parenthesis (it warns and goes
            # on), so a body line that starts with the marker but is not exactly it may end the body early: the lines after it run. Nothing is cut then
            # (second blind review of this branch).
            if ln.startswith(m.group(1)):
                end = None
                break
            offset += len(ln) + 1
        close = SUBST_END.match(command, end + len(m.group(1))) if end is not None else None
        # a quote mark or backslash left in the prefix once its quoted strings are blanked is an unclosed or escaped quote: the `"` we found may sit inside a
        # string (security review of this function), so nothing is cut; the same for a runner anywhere before it
        # Everything before the substitution must be ONE plain command of the form git commit|tag or gh issue|pr|release comment|create|edit with its
        # flags: no variable assignment (the commit editor variable set to a quoted shell), no edit flag (the editor would open), nothing on an earlier line
        # (a shell function named git defined above), no separator, group or brace. A runner test run after the quoted strings are blanked is not enough,
        # because a variable's quoted value or an earlier line can hold the runner (security review of this branch).
        if (raw_unsafe or not MESSAGE_FLAG.search(before) or "#" in line or "<<" in seen or "$(" in seen or "`" in seen or "(" in line or close is None
                or "'" in seen or '"' in seen or "\\" in seen or RUNNER.search(seen)
                or not PLAIN_MESSAGE_COMMAND.fullmatch(seen) or EDIT_FLAG.search(seen) or not dash_words_listed(before) or not message_options_ok(seen)):
            # A refused substitution: the command stays whole. Going on from the end of its first line would resume inside a body bash may not
            # treat as a body, and a later substitution there could be cut while the lines around it run (third blind review).
            return command
        out.append(command[pos:m.start()] + '"Q"')
        pos = close.end()
    tail = command[pos:]
    out.append(tail)
    result = "".join(out)
    # The text left after a cut message may be a runner that reads the message back: `git commit -m "$(cat <<'EOF' ... EOF )" && git log -1 --format=%B | sh`
    # runs the merge the message holds (fifth blind review). A runner list can never be complete, so once a cut is made what follows the message must be nothing or
    # a short chain of plain read-only git commands (CUT_TAIL_OK, an allowlist: no quote, `$`, redirect, pipe, backslash, path or option with a value);
    # anything else keeps the command whole. The runner test stays as a second check.
    if pos and (not CUT_TAIL_OK.fullmatch(tail) or RUNNER.search(QUOTED.sub(lambda q: "Q" * len(q.group(0)), result))):
        return command
    return result


# `git commit -F - <<'EOF'` and `gh issue comment 3 -F - <<'EOF'` read the heredoc as the message: that one use of -F (or --file, --body-file) is plain.
HEREDOC_STDIN = re.compile(r"(?<=\s)(?:-F|--file|--body-file)[ \t]+-(?=\s|$)")
GIT_OR_GH_SINK = re.compile(r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:git|gh)(?=\s)")


def sink_options_ok(before, after="", plain_before=None):
    """Issue 420: True when the command is not a git or gh message command, or the WHOLE command segment, the words before the heredoc marker and the words after it
    (`git commit -F - <<'EOF' -e`), with the one `-F -` removed, is a plain message command (dash_words_listed, no word that expands), so `git commit -e -F - <<'EOF'`
    (the editor would open and could run the body) keeps the command whole. Whether it is a git or gh command is read from `plain_before` (the same text with its quoted
    strings blanked), so a prefix such as GIT_EDITOR='bash -e' does not hide the command."""
    if not GIT_OR_GH_SINK.match(before if plain_before is None else plain_before):
        return True
    seg = HEREDOC_STDIN.sub("", before + " " + after)
    return not quoted_text_expands(seg) and dash_words_listed(seg)


# Issue 20 (18 Dec 2026): a prose note written for a lane, then the lane started on it: `cat > prompt.md <<'EOF' ... EOF` and `lane.sh --engine opencode NAME WORKTREE MODEL prompt.md`.
# lane.sh hands the note to a model as its prompt; no shell reads it, and that model's own guards read whatever it runs. So such a start line, and a plain `mkdir -p DIR`
# that makes the note's folder, may stand beside the stored note. Closed shape: the installed script (~/.claude/scripts/lane.sh, or that path written out), then only plain literal words and
# the listed options, no --send form needed (that one is already text), nothing that expands, chains or redirects.
_LANE_WORD = r"[A-Za-z0-9_./:@=,+~-]+"
LANE_START_LINE = re.compile(r"[ \t]*(?:~|" + re.escape(os.path.expanduser("~")) + r")/\.claude/scripts/lane\.sh(?:[ \t]+(?:--(?:dry-run|connectors|no-connectors|console|headless|interactive)|--engine[ \t]+(?:claude|codex|copilot|agy|opencode|local|cc-local)|(?!-)" + _LANE_WORD + r"))*[ \t]*")
MKDIR_LINE = re.compile(r"[ \t]*mkdir(?:[ \t]+-p)?(?:[ \t]+(?!-)" + _LANE_WORD + r")+[ \t]*")
PROSE_FILE = (".md", ".txt", ".log")


def _beside_note(line):
    return "<<" not in line and not YES_FOLDER.search(line) and bool(LANE_START_LINE.fullmatch(line) or MKDIR_LINE.fullmatch(line))


def without_data_heredocs(command):
    """Cut out the body of a heredoc that is only text (a hand-off note, a commit message, a file written with cat > f <<'EOF'): 13 Dec 2026, a body that
    only NAMED the sound-yes folder was refused as a write to it, and on 12 Dec a body that quoted the merge command was read as a merge. Allowlist, fail closed:
    the body is cut only when the command that holds the marker is a text sink (TEXT_SINK), the delimiter is one plain word or one quoted string, the body is
    quoted or does not expand ($, a backtick, a backslash), the line has no quote that fails to close, no # and no (( , the `<<` is not after a backslash or inside
    quotes, the terminator line exists, a file the heredoc writes is not named again anywhere else in the command (cat > f <<'EOF' ... then bash f), and nothing
    outside the bodies is a runner (sh, bash, python, eval, xargs, a substitution...). Lines outside the bodies, the marker line and the terminator are kept, so
    a redirect on the marker line (cat > state/sound-yes/x <<'EOF') is still read. A script written now and run by a later call is the documented limit."""
    command = without_message_heredocs(command)
    if "<<" not in command:
        return command
    lines = command.split("\n")
    kept, cut, i, written, marker_text, safe = [], False, 0, [], [], set()
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        i += 1
        if "<<" not in line:
            continue
        blanked = QUOTED.sub(lambda m: "Q" * len(m.group(0)), line)
        # a `<<` still there after the quoted strings are blanked is outside quotes; the delimiter is read from the real line (same positions)
        starts = [p.start() for p in re.finditer(r"(?<!<)<<(?!<)", blanked)]
        marks = [HEREDOC_MARK.match(line, p) for p in starts]
        uncertain = ("'" in blanked or '"' in blanked or "#" in blanked or "((" in blanked or not marks or any(m is None for m in marks)
                     or "\\" in blanked)  # a backslash anywhere on the line: an escape, or a line continuation that joins the next line (security review of 239)
        # strict line shape (fourth security review of 239): the whole line is one text sink, or a chain of them joined by &&, each with exactly one marker and no
        # separator, pipe, group, brace or backtick: cat <<'A' | sh, cat <<'A' && bash f and x; cat <<'A' are all left whole
        parts = blanked.split("&&")
        if not uncertain and not all(TEXT_SINK.match(pt) and len(re.findall(r"(?<!<)<<(?!<)", pt)) == 1 and not re.search(r"[;|&(){}`]", pt) for pt in parts):
            uncertain = True
        if uncertain:
            return command  # a heredoc we cannot read has a body we cannot skip: a marker inside it could be cut though the outer command runs it (fifth security review of 239)
        li = len(kept) - 1
        for n, m in enumerate(marks):
            a, b = segment(blanked, starts[n])
            delim = next(g for g in m.groups()[1:] if g is not None)
            quoted = m.group(2) is not None or m.group(3) is not None or m.group(4) is not None
            j = i
            while j < len(lines) and (lines[j].strip("\t") if m.group(1) else lines[j]) != delim:
                j += 1
            if j >= len(lines) or not delim or not TEXT_SINK.match(blanked[a:b]) or not sink_options_ok(line[a:starts[n]], line[m.end():b], blanked[a:starts[n]]) or (not quoted and re.search(r"[$`\\]", "\n".join(lines[i:j]))):
                kept.extend(lines[i:j + 1])
            else:
                kept.append(lines[j])
                safe.update((li, len(kept) - 1))  # kept lines are tracked by position, never by their text
                cut = True
                marker_text.append(line)
                written += re.findall(r">>?[ \t]*([^\s;|&<>()]+)", blanked[a:b]) + re.findall(r"(?<![\w-])tee[ \t]+(?:-\S+[ \t]+)*([^\s;|&<>()-][^\s;|&<>()]*)", blanked[a:b])
            i = j + 1
    if not cut:
        return command
    # lines that may stand beside a stored prose note (a lane start, a mkdir): only when every file the heredocs write is a prose file, so none of them can be the script started
    files = [t for t in written if t != "/dev/null"]
    # the exemption is for the plain `cat > FILE <<'EOF'` write only: a tee (its operands can follow the marker, sit after `--` or repeat on an && part) or a line with
    # two heredocs may write files the redirect list above never held (security review of the first and second versions)
    one_target = all(not re.search(r"(?<![\w-])tee(?=\s)", ml) and len(re.findall(r"(?<!<)<<(?!<)", ml)) == 1 for ml in marker_text)
    if files and one_target and all(t.lower().endswith(PROSE_FILE) for t in files):
        beside = {k for k in range(len(kept)) if k not in safe and _beside_note(kept[k])}
    else:
        beside = set()
    # the lines beside the note are left out of the two checks below (they name the note and may sit in a folder called like a program) but stay in the text that is returned
    rest = "\n".join(kept[k] for k in range(len(kept)) if k not in beside)
    here = "\n".join(marker_text)
    if any(t != "/dev/null" and rest.count(t) > here.count(t) for t in written):
        return command
    # a command that writes a file with a heredoc is cut only when it is nothing else: any other line (a later command, a body that stayed) could run the file
    if files and any(k not in safe and k not in beside for k in range(len(kept))):
        return command
    if RUNNER.search(QUOTED.sub(lambda m: "Q" * len(m.group(0)), rest)):
        return command
    return "\n".join(kept)


def check_merges(command, cwd):
    command = without_data_heredocs(command)
    masked = mask_messages(command)
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), masked)
    todo = []
    for m in PR_MERGE.finditer(plain):
        a, b = segment(plain, m.start())
        todo.append(("pr", command[m.start():b]))
    # Inside quotes (bash -c 'gh pr merge 5 -R o/r'), and with quote marks or backslashes around a word ("gh" pr merge).
    bare = re.sub(r"[\"'\\]", "", blank_inert_text(masked))
    for m in PR_MERGE_QUOTED.finditer(bare):
        a, b = segment(bare, m.start())
        todo.append(("pr", bare[m.start():b]))
    for m in list(GH_API.finditer(plain)) + list(CURL.finditer(plain)):
        a, b = segment(plain, m.start())
        part = command[a:b]
        if re.search(r"(?<![\w-])graphql(?![\w-])", part) and (MUTATION.search(part) or GRAPHQL_HIDDEN.search(part)):
            todo.append(("graphql", part))
        elif MERGE_PATH.search(part) and (WRITE_METHOD.search(part) or WRITE_FLAG.search(part)):
            todo.append(("api", part))
    if not todo:
        return
    if any(kind == "graphql" for kind, _ in todo):
        raise Refuse("a merge sent as a GraphQL mutation does not show which repo it acts on, so it is refused everywhere; use gh pr merge N -R OWNER/REPO.")
    lib = load_library()
    seen = set()
    for kind, part in todo:
        if part in seen:
            continue
        seen.add(part)
        if kind == "pr":
            gh_pr_merge(lib, part, cwd, command)
        else:
            api_merge(lib, part, cwd)


def check_publish(command, cwd):
    plain = QUOTED.sub(lambda m: "Q" * len(m.group(0)), command)
    hits = list(PUBLISH.finditer(plain))
    if not hits:
        return
    lib = load_library()
    for m in hits:
        a, b = segment(plain, m.start())
        part_folders = folders(command[a:m.end()], None) or folders(command, cwd)
        for folder in part_folders:
            top, repos = git_top_and_repo(folder)
            unread = False
            if top and os.path.isdir(os.path.join(top, "base44")) and repos:
                try:
                    out = subprocess.run(["git", "-C", folder, "remote", "-v"], capture_output=True, text=True, timeout=3).stdout
                except (OSError, subprocess.TimeoutExpired):
                    out = ""
                lines = [ln for ln in out.splitlines() if ln.strip()]
                unread = any(not GITHUB_REMOTE_LINE.match(ln) for ln in lines)
            if unread:
                raise Refuse("this is a Base44 project folder (%s) with a git remote that is not a GitHub address, so which sound it would publish "
                             "cannot be checked; publishing waits until every remote of the folder is a GitHub repo." % top)
            if top and not repos and os.path.isdir(os.path.join(top, "base44")):
                raise Refuse("this is a Base44 project folder (%s) but its git remote does not name a GitHub repo, so which sound it would publish "
                             "cannot be checked; publishing waits until the folder has its GitHub remote." % top)
            for repo in sorted(repos):
                cfg = lib.cfg_of(repo)
                if cfg and cfg.get("publish"):
                    ok, why = lib.publish_ok(repo, top)
                    if not ok:
                        raise Refuse("publishing %s waits for his ear: %s. Merging a pull request does not publish, and a green sound gate is half of it; "
                                     "the other half is his recorded yes (sound_yes.py record)." % (repo, why))


def check_yes_writes(tool, tool_input, command):
    command = without_data_heredocs(command) if tool == "Bash" else command
    if tool != "Bash":
        path = tool_input.get("file_path") or tool_input.get("path") or ""
        if isinstance(path, str) and YES_FOLDER.search(expand(path)):
            raise Refuse("his recorded yes is written by the hub with `python3 -I /usr/local/lib/afa-merge/sound_yes.py record`, from his own words; "
                         "a file in the sound-yes folder is never written by hand.")
        return
    if not YES_FOLDER.search(command):
        return
    for part in re.split(r"[\n;&|]+", command):
        if not YES_FOLDER.search(part) or "sound_yes.py" in part:
            continue
        words = part.split()
        first = os.path.basename(words[0]) if words else ""
        if first in READ_ONLY and ">" not in part:
            continue
        raise Refuse("his recorded yes is written by the hub with `python3 -I /usr/local/lib/afa-merge/sound_yes.py record`, from his own words; "
                     "no other command changes the sound-yes folder (reading it with ls or cat is fine).")


def main():
    if os.environ.get("SOUND_GATE_GUARD", "").lower() == "off":
        return 0
    try:
        payload = json.loads(sys.stdin.read())
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict) or tool not in ("Bash", "Write", "Edit", "MultiEdit"):
        return 0
    command = tool_input.get("command") if tool == "Bash" else ""
    if tool == "Bash" and not isinstance(command, str):
        return 0
    cwd = payload.get("cwd")
    try:
        check_yes_writes(tool, tool_input, command)
        if tool == "Bash":
            check_merges(command, cwd)
            check_publish(command, cwd)
    except Refuse as r:
        record_guard_refusal(payload, "sound-gate")
        print("BLOCKED (sound gate): %s" % r, file=sys.stderr)
        return 2
    except Exception as e:  # a recognised merge or publish that could not be checked is refused
        record_guard_refusal(payload, "check-error")
        print("BLOCKED (sound gate): the check itself failed (%s), so the call is refused rather than guessed." % type(e).__name__, file=sys.stderr)
        return 2
    return 0


def record_guard_refusal(payload, rule):
    try:
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("sound-gate-guard", rule, payload)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

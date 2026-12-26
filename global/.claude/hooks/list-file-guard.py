#!/usr/bin/env python3
"""Claude Code PreToolUse hook: a session may not change the two merge list files.

~/.config/afa/merge-repos.txt lists the repos lane_merge.py may merge in, and
~/.config/afa/own-review-repos.txt lists the repos it must never merge in. A session
runs as the same user, so without this hook it could rewrite either list. A person
edits the lists in a plain terminal.

stdin: {"tool_name": ..., "tool_input": {...}, "cwd": ...}
block: reason on stderr, exit 2.  allow: exit 0.  The reason never echoes the command.

Write, Edit, MultiEdit and NotebookEdit are refused when the path (spelled any way,
through "..", "~" or a symlink) is one of the two list files or the installed copy of
this hook. Reading any of them with the Read tool stays allowed.

Bash is refused when the command:
  - contains either list file's name, anywhere, also when quotes or backslashes are
    written inside the name;
  - has a word that resolves to a list file. A word
    is read the way a shell reads it (quotes and backslashes taken out, so a path glued
    from quoted pieces is one word) and is resolved against the session's folder and
    against every folder the command changes into (cd, pushd, -C), with ~, $HOME, ".."
    and symlinks followed. Every ${HOME...} form, such as ${HOME:-x} or ${HOME%/}, is read
    as the home folder. A "$" written before a quote and a backslash at a line end are
    dropped first, as a shell drops them. A cd with no folder, or with one held in a
    variable, counts as a change into the home folder. "~name" is read as that account's
    home folder (this account's own name as the home folder above), and "~+" and "~-" as
    the current folder. A folder glued to a one-letter option, "-C/tmp" or "-d$HOME/x", is
    checked as a word of its own;
  - has a wildcard or brace word that could match a list file, this hook, or (with a verb
    below) one of the guarded folders, resolved the same way. A brace word is expanded
    the way a shell expands it, a{b,c} into ab and ac, and each result is checked; a word
    with more than 64 results is checked as wildcards instead, where a group that holds a
    "/" counts as any number of folders and any other group counts as any characters
    inside one name. A {1..9} run and an extended wildcard group, @(a|b), count the same
    way. A bracket set, [a-c], is read as written with letter case ignored; a named class,
    [[:alpha:]], or a set that cannot be read counts as any one character;
  - has command output, $(...) or backticks, in the middle or at the end of a name. The
    output counts as any characters inside one name, so ~/.config/afa/$(echo x).txt is
    checked as ~/.config/afa/*.txt. A word that starts with command output is not checked,
    so "rm $(find . -name '*.pyc')" passes;
  - names the .config/afa folder as a whole together with a verb that moves, removes,
    links, copies, unpacks into, walks or re-permissions (mv, rm, cp, unzip, find, chmod
    and the like);
  - runs tar, bsdtar, unzip, cpio, pax, 7z, patch or find while one of the folders it
    changes into, or the session's own folder, is the .config/afa folder. Those verbs
    write into or walk the folder they run in without a word that names it;
  - names ~/.config or ~/.claude/hooks as a whole together with a verb that moves, removes,
    links or re-permissions it.
A verb counts however it is written: rm, /bin/rm, ./rm, \\rm or "rm".

The installed merge scripts ~/.claude/scripts/lane_merge.py, merge_gate.py, sound_yes.py and narrow_lock.py, and this hook's own installed copy
~/.claude/hooks/list-file-guard.py, are protected the same way (the allow rule runs lane_merge.py unasked, so a session may not
rewrite it or what it loads; a read-only look at the hooks folder, "ls ~/.claude/hooks | grep x" or "grep -l x ~/.claude/hooks/*.py",
is a read and passes, 4 Dec 2026), by an allowlist, not a list of
writing verbs. They are refused for Write/Edit. In Bash, a command part that has a word resolving to one (any spelling,
symlink, wildcard, folder change) passes only as (a) a run: "python3 -I" for all of them (without -I the scripts folder is
first on sys.path, and a planted fnmatch.py or json.py there would run inside merge_gate.py or sound_yes.py);
(b) a read: cat, head, tail, wc, grep, rg, sha256sum, md5sum, ls, stat, file, diff, cmp,
"git diff --no-index --no-ext-diff --no-textconv" or "sed -n" without -i, -f or a w/e command, and no ">" redirect onto a protected path; or (c) a
copy out: cp or rsync whose destination is neither a protected path nor the scripts folder. Everything else is
refused (sed -i, perl -i, python3 -c, tee, dd, find -delete or -exec, cp into the folder, env and sudo wrappers).
Options are an allowlist too: sed, cp and rsync take only the options listed in SED_*, CP_* and RSYNC_* below, so an
abbreviated long option (--in-pl, --lin, --expr=) is refused like an unknown one. A NAME=value in front of such a
command is refused unless it is LANG, LC_*, TZ, COLUMNS, LINES, NO_COLOR or TERM (LESSOPEN, GIT_EXTERNAL_DIFF and the
like hand a program a command). A recursive cp or rsync into a folder that holds the scripts folder (~/.claude, ~, /)
is refused, and so is rsync --files-from into the scripts folder. A command that names a merge script and pipes into
xargs is refused. Moving, removing, linking or re-permissioning the ~/.claude folder or the ~/.claude/scripts folder
itself is refused too; ls, cat, grep, python3 and running other scripts in the folder pass.
Also refused: a hard link to a merge script (same device and inode, found by stat) as a write target; cp -l, cp --link and
rsync --link-dest from the scripts folder or a folder above it; find with an action started at the scripts folder, a
folder above it or a wildcard that could be either; a cd or pushd wildcard that could be the scripts folder; tar, unzip,
patch and the like given the scripts folder or one above it by -d, --directory, --work-tree or --git-dir, or run in
~/.claude; tar -P; and cp -T onto the scripts folder. A tar that only makes or lists an archive, and sort, uniq, cut and
the like in a part that names no merge script, pass. A folder reached through a variable (CDPATH, d=...; cd "$d") is the limit.

Message text is checked like any other words. The text after "git commit -m" or
"gh pr create --body" is not skipped, because every way of skipping it also skipped a live
command: a quote that is not where a message starts (inside another quote, after a "#" or
in a here-document), text that is run later ("eval $_", an array handed to eval), and git
itself running it ("git bisect run sh -c -m ...", an editor set to sh). So a message that
names a guarded folder beside a verb such as rm, or that spells a list file's name, is
refused; put such a message in a file and pass the file (git commit -F, gh --body-file).

Honest limit: this is a tripwire for direct and careless edits, not a wall. A command that
builds the path from pieces, reaches it through a variable other than HOME, reaches it
through a wildcard in the name of a symlink, or runs a script file that does the edit is
not seen, and a session that can edit the settings file can remove this hook. The sturdy
fix is ownership: lists a session's user cannot write. The session's own safety check and
lane_merge.py's refusals remain the other layers.

Time limit: the settings file stops this hook after 5 seconds, and a hook that is stopped
lets the command through. So a Bash check runs in a child process that this hook stops
itself after 3 seconds, and a command whose check did not finish is refused. Long runs of
braces and brackets are read in one pass, and a run of "any characters" side by side (many
brace groups in one word, "*" next to a group) is matched as one, so ordinary long commands
finish far inside the limit; the limit is there for a command padded to be slow.

Unreadable or non-JSON stdin: allow, as lane-watch-guard.py does. An unexpected error while
checking one word skips that word after one line on stderr and the other words are still
checked, so a fault here cannot stop every shell call and one odd word cannot switch the
checks off; the plain name check runs first and has nothing in it that can fail.
"""
import fnmatch
import functools
import json
import os
import pwd
import re
import select
import signal
import sys
import warnings

@functools.lru_cache(maxsize=65536)
def realpath(path):
    """os.path.realpath, remembered for the length of one check. A long command repeats the same words, and each
    word is resolved against every protected path, so without this a padded command spends its 3 seconds in lstat.
    decide() clears it first, so a symlink changed between two calls (the tests do this) is never read stale."""
    return os.path.realpath(path)


def merge_script_inodes():
    """{(device, inode): name} for the installed merge scripts that exist. A hard link to one is the same file under
    another name: its real path is itself, so only the inode shows it. Cleared with realpath's memory by decide()."""
    found = {}
    for path in PROTECTED[3:]:
        try:
            st = os.stat(path)
        except OSError:
            continue
        found[(st.st_dev, st.st_ino)] = os.path.basename(path)
    return found


def hard_link_name(path):
    """The merge script this path is a hard link to (or the script itself), else None."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    if st.st_nlink < 2:
        return None
    return merge_script_inodes().get((st.st_dev, st.st_ino))


HOME = os.path.expanduser("~")
AFA =os.path.join(HOME, ".config", "afa")
CONFIG = os.path.join(HOME, ".config")
CLAUDE_DIR = os.path.join(HOME, ".claude")
HOOKS = os.path.join(HOME, ".claude", "hooks")
SCRIPTS = os.path.join(HOME, ".claude", "scripts")
SELF = os.path.join(HOOKS, "list-file-guard.py")
PROTECTED = (
    os.path.join(AFA, "merge-repos.txt"),
    os.path.join(AFA, "own-review-repos.txt"),
    os.path.join(AFA, "identity-guard-hosts.txt"),  # the sites he approved his address going to (issue 167): a session never approves its own
    # The live merge scripts. The one allow rule lets lane_merge.py run unasked, so a session may not rewrite it or the
    # scripts it loads. Reading and running them stay allowed: these are checked only beside a writing verb.
    os.path.join(SCRIPTS, "lane_merge.py"),
    os.path.join(SCRIPTS, "merge_gate.py"),
    os.path.join(SCRIPTS, "sound_yes.py"),
    os.path.join(SCRIPTS, "narrow_lock.py"),
    # This hook's own installed copy is protected the same way, by the same allowlist: written, moved, linked or run any way but
    # "python3 -I" it is refused, but cat, grep, ls and the other readers may look at it (4 Dec 2026, hub job: a read-only ls of the
    # hooks folder and a grep -l over its .py files was refused as "the installed copy of list-file-guard.py; a session may not change it").
    SELF,
)
MERGE_SCRIPTS = frozenset(PROTECTED[3:])
# Names refused anywhere in a command: the list files only. A script's name may be read, run or searched for.
BASE_NAMES = tuple(os.path.basename(p) for p in PROTECTED if p not in MERGE_SCRIPTS)
SCRIPT_NAMES = frozenset(os.path.basename(p) for p in MERGE_SCRIPTS)
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
# Each relative folder change doubles the list of folders a later word may start from; 64 leaves room for six.
MAX_FOLDERS = 64

# Verbs that act on a folder as a whole. The list folder gets the long list; its parent and
# the hooks folder get the short one, because copying into or searching them is everyday work.
PARENT_VERB_NAMES = frozenset("mv rm rmdir ln chmod chown chattr setfacl rename unlink".split())
# Verbs that write into or walk the folder they run in without naming it as a word. Given a folder to unpack
# into ("unzip x.zip -d folder"), they write its files without naming those either, so they count for both.
CWD_VERB_NAMES = frozenset("tar bsdtar unzip cpio pax 7z 7za 7zr patch find".split())
AFA_VERB_NAMES = PARENT_VERB_NAMES | CWD_VERB_NAMES | frozenset("cp rsync install".split())
# A command part (cut at ; & | ( ) a backtick or a new line) that names an installed merge script, or runs in the
# scripts folder, passes only as one of: a run of the script, a read (READ_VERBS, sed -n, git diff --no-index), or a
# copy out (cp or rsync with a destination that is neither a merge script nor the scripts folder). Everything else is
# refused, whatever the verb. A verb counts only in command position (first word of a command, after env/sudo/xargs
# and the like, and after find -exec or a shell's -c).
READ_VERBS = frozenset("cat head tail wc grep egrep fgrep rg sha256sum md5sum ls stat file diff cmp".split())
# Words that change nothing, allowed in a part that only runs in the scripts folder.
HARMLESS_VERBS = frozenset("cd pushd popd pwd echo printf true false test [ :".split())
# Filters that only pass text along (cd ~/.claude/scripts && sha256sum *.py | sort): fine in a part that names no merge script.
FILTER_VERBS = frozenset("sort uniq cut tr nl rev tac fold column paste comm expand".split())
INTERPRETERS = frozenset("python3 python bash sh node".split())
SHELLS = frozenset("sh bash dash zsh ksh".split())
FIND_ACTIONS = ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls")
# Verbs that copy: a merge script is refused only as the destination (the last argument, or the -t folder), or when the
# destination is the scripts folder and a source has a merge script's name (or is a whole folder or a wildcard that could).
COPY_VERB_NAMES = frozenset("cp rsync install".split())
# The only options a read with sed and a copy out with cp or rsync may carry (anything else, however spelled or
# abbreviated, is refused). None of them takes a value, except cp -t / --target-directory and sed -e.
SED_SHORT_LETTERS = frozenset("nErszu")
SED_LONG_OPTIONS = frozenset("--quiet --silent --regexp-extended --separate --null-data --unbuffered --posix".split())
CP_SHORT_LETTERS = frozenset("rRpvnuaPLHxf")
CP_LONG_OPTIONS = frozenset("--recursive --preserve --verbose --no-clobber --update --archive --force --dereference --no-dereference --target-directory".split())
RSYNC_SHORT_LETTERS = frozenset("arvtpogunhzcLPHxi")
RSYNC_LONG_OPTIONS = frozenset("--archive --recursive --verbose --times --perms --owner --group --dry-run --update --human-readable --progress --itemize-changes --checksum".split())
# Copy options that take a value as the next word.
COPY_VALUE_OPTIONS = frozenset("-t -S -m -o -g -e --target-directory --suffix --mode --owner --group --exclude --include --rsh".split())
# Words after which the next word starts a command, and words that only prefix one.
SEGMENT_SPLIT = re.compile(r"[;&|\n()`]+")
COMMAND_STARTERS = frozenset("-exec -execdir -ok -okdir -c".split())
PREFIX_NAMES = frozenset(
    "env sudo doas command nice nohup time exec builtin setsid ionice stdbuf timeout xargs eval watch then do else elif if while until ! {".split())
PREFIX_VALUE_OPTIONS = frozenset("-u -g -h -p -C -D -r -t -T -U -n -I -P -L -d -E -s -k".split())
STANDARD_DIRS = frozenset(("/usr/bin", "/bin", "/usr/local/bin"))
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# The only NAME=value words allowed in front of a command that names a merge script: none of them can hand a program a command.
SAFE_ASSIGNMENT = re.compile(r"(LANG|LC_[A-Z]+|TZ|COLUMNS|LINES|NO_COLOR|TERM)=")
# A sed program that writes a file or runs a command: the w, W, e and E commands and the s///w, s///e flags.
SED_WRITES = re.compile(r"(?<![A-Za-z0-9_\\])[wWeE](?![A-Za-z0-9_])\s*\S")
SED_S_FLAGS = re.compile(r"(?:^|[;{}\s])s(.)(?:(?!\1).)*\1(?:(?!\1).)*\1[0-9gpiImM]*[we]")
# The word after a ">" or ">>" is a file the shell writes ("2>&1" and ">&2" name no file).
REDIRECT = re.compile(r">>?\|?[ \t]*([^\s;&|()<>]+)")
FOLDER_CHANGERS = ("cd", "pushd", "-C")
# A cd or pushd with nothing after it goes to the home folder.
BARE_CD = re.compile(r"(?<![\w./-])(?:cd|pushd)(?:[ \t]+--)?[ \t]*(?:$|[;&|)}#\n])")
WORD_SPLIT = re.compile(r"[\s\"';&|()<>=,`]+")
QUOTES = re.compile(r"[\"'\\]")
# Control characters that are not white space. A shell may drop one or stop reading at it, so both readings are checked.
CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
# A quote or a backtick between a "{" and its "}" means the pair is not one brace group; so does white space.
BRACE_BREAKS = "\"'`"
SEQUENCE = re.compile(r"[^./]+\.\.[^./]+(?:\.\.[^./]+)?")
WILD = "*?["
MAX_BRACE_WORDS = 64
MAX_BRACE_GROUPS = 200
# The settings file stops this hook after 5 seconds, and a stopped hook lets the command through. So the hook
# stops its own check sooner and refuses the command itself.
TIME_LIMIT = 3.0
# Stand-ins used only inside this file: "any number of folders", and the braces and commas of a brace group.
ANY, LEFT, RIGHT, COMMA = "﷐", "﷑", "﷒", "﷓"
# Two more stand-ins, both "any characters inside one name": ONE for a group whose results cannot be listed
# (a {1..9} run, a brace word with too many results, an extended wildcard group), SUB for a command's output.
ONE, SUB = "﷔", "﷕"
# What the stand-ins and "*" become in a regular expression: any characters inside one name, or across folders.
NAME_RUN, PATH_RUN = "[^/]*", ".*"
# A "$" right before a quote ($'' and $"") is part of the quote, and a backslash before a line end joins the lines.
DOLLAR_QUOTE = re.compile(r"\$(?=[\"'])")
HOME_FORM = re.compile(r"\$\{HOME(?![A-Za-z0-9_])[^}]*\}")
SUBSTITUTION = re.compile(r"\$\([^()]*\)|`[^`]*`")
EXTENDED_GROUP = re.compile(r"[@+!?*]\([^()]*\)")
MAX_FOLDS = 20
# A folder glued to a one-letter option, as in "-C/tmp", "-d$HOME/x" or "-o./out". The folder is checked as a word too.
GLUED_OPTION = re.compile(r"-[A-Za-z]([~/$.].*)")
# "~name" at the start of a word is that account's home folder; "~+" and "~-" are the current and the previous folder.
TILDE_NAME = re.compile(r"~([A-Za-z0-9_.+-]+)(?=/|$)")


class TooManyWords(Exception):
    pass


def forms(path):
    """The path as written and with symlinks followed."""
    out = [os.path.abspath(path)]
    real = realpath(path)
    if real not in out:
        out.append(real)
    return out


def reason_for(what):
    if what == "self" or what == os.path.basename(SELF):
        return (
            "BLOCKED: this is the installed copy of list-file-guard.py; a session may not change it. "
            "A person copies hooks in a plain terminal."
        )
    if what == "slow":
        return (
            "BLOCKED: this command took the merge-list guard too long to read, so it was not run. "
            "Split it into separate commands, or move long text into a file."
        )
    if what == "folders":
        return (
            "BLOCKED: this command changes folder too many times for the merge-list guard to follow. "
            "Split it into separate commands."
        )
    if what in SCRIPT_NAMES:
        return (
            f"BLOCKED: {what} is one of the installed merge scripts; a session may not write, replace, move, "
            "link, re-permission or remove it. Reading and running it stay allowed. A person installs it in a "
            "plain terminal (guard-install)."
        )
    if what in BASE_NAMES:
        return (
            f"BLOCKED: {what} is one of the merge lists; a session may not change or name it "
            "in a shell command. View it with the Read tool. A person edits it in a plain terminal."
        )
    return (
        f"BLOCKED: the {what} folder holds the merge lists or their guard; a session may not move, remove, "
        "link, copy into or re-permission it. A person does that in a plain terminal. If the folder is only "
        "named in a commit message or other message text, put the message in a file and pass the file."
    )


def check_path(tool_input):
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not raw:
        raw = tool_input.get("notebook_path")
    if not isinstance(raw, str) or not raw:
        return None
    lexical = os.path.abspath(os.path.expanduser(raw))
    real = realpath(lexical)
    for protected in PROTECTED:
        if lexical == os.path.abspath(protected) or real == realpath(protected):
            return "self" if protected == SELF else os.path.basename(protected)
    return None


def home_of(name):
    """The home folder a shell gives "~name", or None when there is no such account."""
    try:
        if name == pwd.getpwuid(os.getuid()).pw_name:
            return HOME
        return pwd.getpwnam(name).pw_dir
    except (KeyError, OSError):
        return None


def expand(word):
    if word == "~" or word.startswith("~/"):
        word = HOME + word[1:]
    elif word.startswith("~"):
        named = TILDE_NAME.match(word)
        if named and named.group(1)[0] in "+-":
            # The current or the previous folder. Either is read as "here", which is then checked against the
            # session's folder and every folder the command changes into.
            word = "." + word[named.end():]
        elif named and home_of(named.group(1)):
            word = home_of(named.group(1)) + word[named.end():]
    # Every ${HOME...} form (${HOME:-x}, ${HOME%/}) is read as the home folder itself.
    return HOME_FORM.sub(lambda match: HOME, word).replace("$HOME", HOME)


def mark_braces(text):
    """Swap the braces and commas of every brace group for stand-ins, so cutting the text into words keeps a group whole.

    A group is a "{" and its "}" with no white space, quote or backtick anywhere between them. One pass over the
    text, so a long run of braces costs no more than its length.
    """
    if "{" not in text:
        return text
    opened, role = [], {}
    for i, ch in enumerate(text):
        if ch == "{":
            opened.append(i)
        elif ch == "}":
            if opened:
                role[opened.pop()] = LEFT
                role[i] = RIGHT
        elif ch in BRACE_BREAKS or ch.isspace():
            opened.clear()
    if not role:
        return text
    out, depth = [], 0
    for i, ch in enumerate(text):
        mark = role.get(i)
        if mark == LEFT:
            depth += 1
        elif mark == RIGHT:
            depth -= 1
        out.append(mark or (COMMA if ch == "," and depth else ch))
    return "".join(out)


def unmark(word):
    return word.replace(LEFT, "{").replace(RIGHT, "}").replace(COMMA, ",")


def expand_braces(word):
    """Every word a shell makes from this one by brace expansion: a{b,c}d gives abd and acd. A {1..9} run becomes ONE."""
    start = word.find(LEFT)
    if start == -1:
        return [word]
    if word.count(LEFT) > MAX_BRACE_GROUPS:
        # This function calls itself once per group; a word with more groups than this is checked as wildcards.
        raise TooManyWords()
    depth, end, cuts = 0, -1, []
    for i in range(start, len(word)):
        ch = word[i]
        if ch == LEFT:
            depth += 1
        elif ch == RIGHT:
            depth -= 1
            if depth == 0:
                end = i
                break
        elif ch == COMMA and depth == 1:
            cuts.append(i)
    if end == -1:
        return [word]
    tails = expand_braces(word[end + 1:])
    if cuts:
        bounds = [start] + cuts + [end]
        middles = [alt for a, b in zip(bounds, bounds[1:]) for alt in expand_braces(word[a + 1:b])]
    elif SEQUENCE.fullmatch(word[start + 1:end]):
        middles = [ONE]
    else:
        # No comma and no run: a shell leaves the braces as written.
        middles = ["{" + inner + "}" for inner in expand_braces(word[start + 1:end])]
    if len(middles) * len(tails) > MAX_BRACE_WORDS:
        raise TooManyWords()
    return [word[:start] + middle + tail for middle in middles for tail in tails]


def collapse_braces(word):
    """For a word with too many expansions: each group becomes ONE, or any number of folders when it holds a "/"."""
    # One pass, innermost group first: pieces[-1] collects the text of the group being read, pieces[0] the result.
    pieces = [[]]
    for ch in word:
        if ch == LEFT:
            pieces.append([])
        elif ch == RIGHT and len(pieces) > 1:
            body = "".join(pieces.pop())
            pieces[-1].append(ANY if ("/" in body or ANY in body) else ONE)
        else:
            pieces[-1].append(ch)
    while len(pieces) > 1:
        # A stand-in that was typed into the command and never closes stays as written.
        body = "".join(pieces.pop())
        pieces[-1].append(LEFT + body)
    return "".join(pieces[0])


def words_of(text):
    """The text cut into words, with each brace word replaced by the words a shell would make from it."""
    out = []
    for word in WORD_SPLIT.split(mark_braces(text)):
        if not word:
            continue
        try:
            made = expand_braces(word)
        except TooManyWords:
            made = [collapse_braces(word)]
        out.extend(unmark(w) for w in made if w)
    return out


def fold_groups(text):
    """The text with each extended wildcard group, @(a|b), swapped for ONE and each $(...) or backtick group for SUB."""
    for _ in range(MAX_FOLDS):
        folded = EXTENDED_GROUP.sub(ONE, SUBSTITUTION.sub(SUB, text))
        if folded == text:
            break
        text = folded
    return text


def set_regex(part, i):
    """The bracket set that opens at part[i] as a regular expression, and the index after it; (None, i) if it never closes."""
    start = i + 1
    negated = start < len(part) and part[start] in "!^"
    if negated:
        start += 1
    j = start + 1 if part[start:start + 1] == "]" else start
    named = False
    unclosed = set()
    while j < len(part) and part[j] != "]":
        kind = part[j + 1:j + 2]
        if part[j] == "[" and kind in (":", ".", "=") and kind not in unclosed:
            named = True
            end = part.find(kind + "]", j + 2)
            if end != -1:
                j = end + 2
                continue
            # A class that never closes is plain characters to a shell. It is looked for once per kind, so a
            # long run of openers costs no more than its length; the set still falls back to any one character.
            unclosed.add(kind)
        j += 1
    if j >= len(part):
        return None, i
    body = part[start:j]
    wide = "[^/]"
    if named or not body:
        # A named class, [[:alpha:]], is not worked out: any one character, wider than written and never narrower.
        return wide, j + 1
    members = "".join(ch if ch == "-" else re.escape(ch) for ch in body)
    # Letter case is ignored, because some locales sort upper and lower case together inside a range.
    candidate = "(?i:[%s%s])" % ("^/" if negated else "", members)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            re.compile(candidate)
    except (re.error, Warning):
        return wide, j + 1
    return candidate, j + 1


def glob_regex(pattern, dots):
    """A wildcard path as a regular expression over a whole path. "**" and the any-folders stand-in cross "/"."""
    out = []

    def any_run(piece):
        # Two "any characters" side by side match what one does, and a run of them left as written makes a
        # failed match try every way of sharing the name out between them: 30 in a row took a second.
        if out and out[-1] in (NAME_RUN, PATH_RUN):
            if piece == PATH_RUN:
                out[-1] = PATH_RUN
        else:
            out.append(piece)

    for part in pattern.split("/"):
        if not part:
            continue
        out.append("/")
        # As in a shell, a part that starts with a wildcard does not match a name that starts with a dot,
        # unless the command switches that on (dots is True).
        if not dots and (part[0] in "?[" or (part[0] == "*" and not part.startswith("**"))):
            out.append(r"(?!\.)")
        # A "[" after the last "]" cannot open a set, so it is never read as one: a long run of "[" stays cheap.
        last_close = part.rfind("]")
        i = 0
        while i < len(part):
            ch = part[i]
            piece, after = None, i
            if ch == "[" and i < last_close:
                piece, after = set_regex(part, i)
            if piece:
                out.append(piece)
                i = after
                continue
            if ch == ANY:
                any_run(PATH_RUN)
            elif ch in (ONE, SUB):
                # Inside one name only, and it may start with a dot: its real results are not known here.
                any_run(NAME_RUN)
            elif ch == "*":
                j = i
                while j < len(part) and part[j] == "*":
                    j += 1
                any_run(PATH_RUN if j - i > 1 else NAME_RUN)
                i = j
                continue
            elif ch == "?":
                out.append("[^/]")
            else:
                out.append(re.escape(ch))
            i += 1
    return re.compile("".join(out), re.S)


def wild_patterns(candidate, dots):
    """The wildcard path as written, and with the symlinks in its plain leading folders followed."""
    parts = candidate.split("/")
    for i, part in enumerate(parts):
        if ANY in part or "**" in part:
            # ".." after a part of unknown depth cannot be worked out from the text: the rest is any depth.
            if ".." in parts[i + 1:]:
                parts = parts[:i] + [ANY]
            break
    pattern = os.path.normpath("/".join(parts))
    out = [pattern]
    pieces = [p for p in pattern.split("/") if p]
    first = next((i for i, p in enumerate(pieces) if any(c in p for c in WILD + ANY + ONE + SUB)), len(pieces))
    real = "/".join([realpath("/" + "/".join(pieces[:first]))] + pieces[first:])
    if real not in out:
        out.append(real)
    return [glob_regex(p, dots) for p in out]


def could_name(regexes, target):
    return any(rx.fullmatch(form) for rx in regexes for form in forms(target))


def folders_of(words, cwd, home_too, dots=False):
    """The session's folder plus every folder the command changes into, or None when there are too many."""
    bases = []
    if isinstance(cwd, str) and os.path.isabs(cwd):
        bases.append(os.path.normpath(cwd))
    else:
        # No folder given: the hook runs in the session's folder, and the home folder is the other safe guess.
        bases.append(os.getcwd())
        home_too = True
    if home_too and HOME not in bases:
        bases.append(HOME)
    targets = set()
    for i, word in enumerate(words):
        if word.startswith("-C") and len(word) > 2:
            # "-Cfolder", the folder glued to the option.
            target = expand(word[2:])
        elif word not in FOLDER_CHANGERS:
            continue
        else:
            j = i + 1
            while word != "-C" and j < len(words) and words[j].startswith("-") and words[j] != "-":
                j += 1
            if j >= len(words):
                continue
            targets.add(j)
            target = expand(words[j])
        if "$" in target:
            # A folder held in a variable cannot be read here; the home folder stands in for it.
            new = [HOME]
        elif os.path.isabs(target):
            new = [os.path.normpath(target)]
        else:
            new = [os.path.normpath(os.path.join(b, target)) for b in bases]
        if any(c in target for c in WILD + ANY + ONE + SUB) and not target.startswith(SUB):
            # A wildcard folder (cd ~/.claude/scrip*) that could be the scripts folder counts as being in it.
            for folder in list(new):
                if could_name(wild_patterns(folder, dots), SCRIPTS) and SCRIPTS not in new:
                    new.append(SCRIPTS)
        for folder in new:
            if folder not in bases:
                bases.append(folder)
        if len(bases) > MAX_FOLDERS:
            return None, targets
    return bases, targets


def check_word(word, bases, afa_verb, parent_verb, is_cd_target, dots=False, script_verb=False):
    word = expand(word)
    if not word or word.startswith(SUB):
        # A word that begins with a command's output is a path this hook cannot read (the honest limit above).
        return None
    wild = any(c in word for c in WILD + ANY + ONE + SUB)
    candidates = [word] if os.path.isabs(word) else [os.path.join(b, word) for b in bases]
    for candidate in candidates:
        if wild:
            regexes = wild_patterns(candidate, dots)
            for protected in PROTECTED:
                if protected in MERGE_SCRIPTS and not script_verb:
                    continue
                if could_name(regexes, protected):
                    return os.path.basename(protected)
            if afa_verb and could_name(regexes, AFA):
                return ".config/afa"
            if parent_verb and could_name(regexes, CONFIG):
                return ".config"
            if parent_verb and could_name(regexes, HOOKS):
                return ".claude/hooks"
            if parent_verb and could_name(regexes, SCRIPTS):
                return ".claude/scripts"
            continue
        path = os.path.normpath(candidate)
        if not os.path.lexists(path):
            lexical_only = True
            real = path
        else:
            lexical_only = False
            real = realpath(path)
        for protected in PROTECTED:
            if protected in MERGE_SCRIPTS and not script_verb:
                continue
            if real == realpath(protected) or path == os.path.abspath(protected):
                return os.path.basename(protected)
        if script_verb and not lexical_only:
            linked = hard_link_name(real)
            if linked:
                return linked
        if is_cd_target or (lexical_only and path not in (AFA, CONFIG, HOOKS, SCRIPTS, CLAUDE_DIR)):
            continue
        if afa_verb and (real == realpath(AFA) or path == AFA):
            return ".config/afa"
        if parent_verb and (real == realpath(CONFIG) or path == CONFIG):
            return ".config"
        if parent_verb and (real == realpath(HOOKS) or path == HOOKS):
            return ".claude/hooks"
        if parent_verb and (real == realpath(SCRIPTS) or path == SCRIPTS):
            return ".claude/scripts"
        # The folder that holds hooks and scripts: moving it aside (mv ~/.claude ~/.c0) and rebuilding it gets round them.
        if parent_verb and (real == realpath(CLAUDE_DIR) or path == CLAUDE_DIR):
            return ".claude"
    return None


def readings(command):
    """The command read each way a shell might: control characters as gaps or dropped, quotes as gaps or taken out."""
    texts = [CONTROL.sub(" ", command)]
    dropped = CONTROL.sub("", command)
    if dropped not in texts:
        texts.append(dropped)
    for text in list(texts):
        bare = QUOTES.sub("", DOLLAR_QUOTE.sub("", text.replace("\\\n", "")))
        if bare not in texts:
            texts.append(bare)
    return texts


def split_parts(text):
    """The text cut into command parts at ; & | ( ) backtick and new lines that are not inside quotes. Inside double
    quotes a backtick or "$(" still starts a command, so those cut there too."""
    parts, cur = [], []
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'":
            cur.append(text[i:i + 2])
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
            elif quote == '"' and (ch == "`" or text.startswith("$(", i)):
                parts.append("".join(cur))
                cur = []
            cur.append(ch)
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in ";&|()`\n":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def commands_in(tokens):
    """(verb, arguments) for each command that starts in this run of words: the first word that is not a prefix word
    or a NAME=value, and any word after -exec, -c and the like."""
    found = []
    expecting, prefixed, skip = True, False, False
    current = ""
    last_prefix = ""
    for i, tok in enumerate(tokens):
        if skip:
            skip = False
            continue
        # A program run by path from any other folder is not the one its name says: the whole path is the verb then.
        base = os.path.basename(tok) if "/" not in tok or os.path.dirname(tok) in STANDARD_DIRS else tok
        if expecting:
            if ASSIGNMENT.match(tok):
                continue
            if prefixed and tok.startswith("-"):
                skip = tok in PREFIX_VALUE_OPTIONS
                continue
            if prefixed and last_prefix == "timeout" and DURATION.fullmatch(tok):
                # "timeout 600 cmd": the number is the time limit, not the command.
                last_prefix = ""
                continue
            if base in PREFIX_NAMES:
                prefixed = True
                last_prefix = base
                continue
            found.append((base, tokens[i + 1:]))
            current = base
            expecting, prefixed = False, False
        elif tok in COMMAND_STARTERS and ((tok == "-c" and current in SHELLS) or (tok != "-c" and current == "find")):
            expecting, prefixed = True, False
    return found


DURATION = re.compile(r"[0-9]+(?:\.[0-9]+)?[smhd]?")
REMOTE_WORD = re.compile(r"^(?:rsync://[^/]+/|[^/~.\-$:][^/:]*:)(.+)$")


def script_named(word, bases, dots):
    """(name, exact): the merge script this word names, or could name through a wildcard, from any base folder; else None.

    An rsync host:path word (localhost:/home/x/.claude/scripts/f writes a local file) or rsync://host/module/path word
    is also read by the path after the host. The host may be this machine under another name and a daemon module can
    map anywhere, so a path whose last part is a merge script's name counts as naming it."""
    m = REMOTE_WORD.match(word)
    if m:
        if os.path.basename(m.group(1)) in SCRIPT_NAMES:
            return os.path.basename(m.group(1)), True
        return _script_named(m.group(1), bases, dots) or _script_named(word, bases, dots)
    return _script_named(word, bases, dots)


def _script_named(word, bases, dots):
    word = expand(word)
    if not word or word.startswith(SUB):
        return None
    wild = any(c in word for c in WILD + ANY + ONE + SUB)
    for base in ([None] if os.path.isabs(word) else bases):
        candidate = word if base is None else os.path.join(base, word)
        if wild:
            regexes = wild_patterns(candidate, dots)
            for protected in PROTECTED[3:]:
                if could_name(regexes, protected):
                    return os.path.basename(protected), False
            continue
        path = os.path.normpath(candidate)
        real = realpath(path)
        for protected in PROTECTED[3:]:
            if real == realpath(protected) or path == os.path.abspath(protected):
                return os.path.basename(protected), True
        linked = hard_link_name(real)
        if linked:
            return linked, True
    return None


def names_scripts_folder(word, bases):
    word = expand(word)
    if not word or any(c in word for c in WILD + ANY + ONE + SUB):
        return False
    target = realpath(SCRIPTS)
    candidates = [word] if os.path.isabs(word) else [os.path.join(b, word) for b in bases]
    return any(realpath(os.path.normpath(c)) == target for c in candidates)


def scripts_chain():
    """The scripts folder and every folder above it, as written and with symlinks followed (not "/")."""
    out = []
    for start in (SCRIPTS, realpath(SCRIPTS)):
        path = start
        while path and path != "/" and path not in out:
            out.append(path)
            path = os.path.dirname(path)
    return out


def reaches_scripts(word, bases, dots, above=False):
    """True when the word names the scripts folder, or (above=True) a folder that holds it, or a wildcard that could."""
    word = expand(word)
    if not word or word.startswith(SUB):
        return False
    wild = any(c in word for c in WILD + ANY + ONE + SUB)
    scripts_real = realpath(SCRIPTS)
    targets = scripts_chain() if above else [SCRIPTS]
    for base in ([None] if os.path.isabs(word) else bases):
        candidate = word if base is None else os.path.join(base, word)
        if wild:
            regexes = wild_patterns(candidate, dots)
            if any(could_name(regexes, t) for t in targets):
                return True
            continue
        real = realpath(os.path.normpath(candidate))
        if real == scripts_real or (above and scripts_real.startswith(real.rstrip("/") + "/")):
            return True
    return False


def find_starts(args):
    """The start folders of a find: the words before its first option or expression ("." when there are none)."""
    rest = list(args)
    while rest and rest[0] in ("-H", "-L", "-P"):
        rest = rest[1:]
    starts = []
    for a in rest:
        if a.startswith("-") or a in ("!", "(", ")"):
            break
        starts.append(a)
    return starts or ["."]


UNPACK_VERBS = frozenset("tar bsdtar unzip cpio pax 7z 7za 7zr patch".split())
# Options that give a verb the folder it works in (tar --directory, unzip -d, patch -d, git --work-tree).
FOLDER_OPTIONS = frozenset("-d --directory --work-tree --git-dir --one-top-level".split())


TAR_ACTION_OPTIONS = ("--remove-files", "--checkpoint-action", "--use-compress-program", "--to-command", "--info-script",
                      "--new-volume-script", "--rmt-command", "--rsh-command", "--index-file", "--overwrite", "--to-stdout")


def tar_only_reads(verb, args):
    """tar or bsdtar that only makes or lists an archive (create or list mode): it writes no file into a folder it reads."""
    if verb not in ("tar", "bsdtar"):
        return False
    letters = ""
    for i, a in enumerate(args):
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name in ("--extract", "--get", "--append", "--update", "--catenate", "--concatenate", "--delete", "--to-command"):
                return False
            # Options that delete files or run a program, whole or abbreviated (getopt takes any unique prefix; 3+ letters).
            if len(name) >= 5 and any(o.startswith(name) for o in TAR_ACTION_OPTIONS):
                return False
            if name in ("--create", "--list"):
                letters += "c" if name == "--create" else "t"
        elif a.startswith("-") and a != "-":
            if set(a[1:]) & set("IF"):
                # -I (compress program) and -F (volume script) run a program, glued or in a bundle.
                return False
            letters += a[1:]
        elif i == 0:
            if set(a) & set("IF"):
                return False
            letters += a
    return bool(set(letters) & set("ct")) and not (set(letters) & set("xruAP"))


def option_folders(args):
    """Every value given to a folder option in a command's arguments, however written (-d X, -dX, --directory=X, -oX)."""
    values = []
    for i, a in enumerate(args):
        name, eq, value = a.partition("=")
        # getopt takes any unique prefix of a long option (--dir=, --direc X, --work=, --git=): 3+ letters count.
        abbreviated = (name.startswith("--") and len(name) >= 5 and any(
            o.startswith(name) for o in ("--directory", "--work-tree", "--git-dir")))
        if name in FOLDER_OPTIONS or abbreviated:
            if eq:
                values.append(value)
            elif i + 1 < len(args):
                values.append(args[i + 1])
        elif a.startswith(("-d", "-o")) and len(a) > 2 and not a.startswith("--"):
            values.append(a[2:])
        elif a.startswith(("--directory", "--work-tree", "--git-dir")) and eq:
            values.append(value)
    return values


def explicit_folders(words, bases, cd_targets):
    """The folders a command changes into on purpose (cd, pushd, -C), as written against each possible start folder.

    The session's own folder is not in it: a session that starts in the home folder is common, one that cds there is not."""
    found = []
    for j in sorted(cd_targets):
        found.append(words[j])
    found += [w[2:] for w in words if w.startswith("-C") and len(w) > 2]
    out = []
    for w in found:
        t = expand(w)
        if not t or t.startswith(SUB):
            continue
        if "$" in t:
            out.append(HOME)
        elif os.path.isabs(t):
            out.append(t)
        else:
            out += [os.path.join(b, t) for b in bases]
    return [f for f in out if not any(c in f for c in WILD + ANY + ONE + SUB)]


def is_at_or_above(folder, target):
    """True when folder is target itself or a folder that holds it (/, the home folder, ~/..)."""
    folder = folder.rstrip("/") or "/"
    target = target.rstrip("/") or "/"
    return folder == "/" or target == folder or target.startswith(folder + "/")


def unpack_hits_scripts(commands, bases, dots, explicit=()):
    """tar, unzip, patch and the like write into the folder they run in, or the one an option gives them (unzip -d F, tar
    --directory F, patch -d F), without any word naming a merge script. git --work-tree / --git-dir name a folder the same way.
    The folder counts when it is the scripts folder or one above it (the archive may carry a scripts/ tree)."""
    claude_real = realpath(CLAUDE_DIR)
    scripts_real = realpath(SCRIPTS)
    for verb, args in commands:
        if verb not in UNPACK_VERBS and verb != "git":
            continue
        args = [QUOTES.sub("", a) for a in args]
        if verb in ("tar", "bsdtar") and not tar_only_reads(verb, args) and any(
                a.startswith(("--absolute-", "--abs")) or (a.startswith("-") and not a.startswith("--") and "P" in a[1:])
                or (i == 0 and not a.startswith("-") and "P" in a) for i, a in enumerate(args)):
            # tar -P keeps a member's absolute name, so the archive can land anywhere whatever folder it runs in.
            return True
        if verb in UNPACK_VERBS and not tar_only_reads(verb, args):
            # Any folder that is the scripts folder or holds it (~/.claude, the home folder, /): an archive may carry a scripts/ tree.
            if any(realpath(b) in (scripts_real, claude_real) for b in bases):
                return True
            # A folder the command itself changes into (cd, pushd, -C) that holds the scripts folder: ~, /.
            # Any ancestor counts (prefix test), so ~/.. or /home as well as ~ and /.
            if any(is_at_or_above(realpath(os.path.normpath(f)), p)
                   for f in explicit for p in (scripts_real, SCRIPTS)):
                return True
        for value in option_folders(args):
            for w in words_of(value):
                if reaches_scripts(w, bases, dots, True):
                    return True
    return False


def run_ok(args, bases, dots):
    """python3 -I <merge script> ... (all three need the -I: without it the scripts folder is first on sys.path), and nothing else."""
    rest = list(args)
    isolated = bool(rest) and rest[0] == "-I"
    if isolated:
        rest = rest[1:]
    if not rest:
        return False
    words = words_of(rest[0])
    if len(words) != 1:
        return False
    got = script_named(words[0], bases, dots)
    if not got or not got[1]:
        return False
    return isolated


def reader_ok(verb, args):
    if verb in READ_VERBS:
        return not (verb == "rg" and any(a == "--pre" or a.startswith("--pre=") for a in args))
    if verb == "git":
        # --no-ext-diff and --no-textconv keep a GIT_EXTERNAL_DIFF set in another part, a diff.external or a textconv
        # filter from the folder's config or attributes from handing a program the merge script.
        return (args[:1] == ["diff"] and "--no-index" in args and "--no-ext-diff" in args and "--no-textconv" in args
                and not any(a.startswith("--output") for a in args))
    if verb == "sed":
        # Only listed options pass, so an abbreviated long option (--in-pl, --fil) or an unknown one is refused.
        shorts = [a for a in args if a.startswith("-") and not a.startswith("--") and a != "-"]
        longs = [a for a in args if a.startswith("--")]
        if any(a != "-e" and set(a[1:]) - SED_SHORT_LETTERS for a in shorts) or any(a not in SED_LONG_OPTIONS for a in longs):
            return False
        if not (any("n" in a[1:] for a in shorts) or "--quiet" in longs or "--silent" in longs):
            return False
        # Every word that is not an option (and each -e value) is read as program text, file names too: a false
        # alarm on an odd file name is better than a w or e command missed in a program split across words.
        text = " ".join([a for a in args if not a.startswith("-")] + [args[i + 1] for i, a in enumerate(args[:-1]) if a == "-e"])
        return not (SED_WRITES.search(text) or SED_S_FLAGS.search(text))
    return False


def copy_out_ok(verb, args, bases, dots):
    if verb not in ("cp", "rsync"):
        return False
    # Only listed options pass: a link option written short or abbreviated (--lin, --symbolic), --remove-source-files
    # and any option that takes a value this reader would misplace are not on the lists, so they are refused.
    short_ok = CP_SHORT_LETTERS if verb == "cp" else RSYNC_SHORT_LETTERS
    long_ok = CP_LONG_OPTIONS if verb == "cp" else RSYNC_LONG_OPTIONS
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            if a.split("=", 1)[0] not in long_ok:
                return False
        elif a.startswith("-") and a != "-":
            if a == "-t" and verb == "cp":
                continue
            if set(a[1:]) - short_ok:
                return False
    # A word with a colon before any slash (host:path, localhost:/home/x/.claude/scripts/f, rsync://host/x) names a
    # destination this reader cannot place: rsync to localhost writes a local file. Refuse it.
    if verb == "rsync" and any(re.match(r"^[^/~.\-][^/]*:", a) for a in without_redirects(args)):
        return False
    return check_copy(verb, args, bases, dots) is None


def command_ok(verb, args, bases, dots):
    if verb == "python3":
        return run_ok(args, bases, dots)
    if verb in ("cp", "rsync"):
        return copy_out_ok(verb, args, bases, dots)
    return reader_ok(verb, args)


PLAIN_SCRIPT_RUN = re.compile(r"^\./([A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:sh|py))$")


def plain_script_run(verb):
    """Hub job 1335 (c), 4 Dec 2026: "cd ~/.claude/scripts && ./muse_poll_record.sh tick ..." was refused although it runs one ordinary script of the folder, which passes
    by its absolute path. True for ./name.sh or ./name.py when name is an existing regular file of the scripts folder (not a link) that is not a merge script or a hard link
    to one. The caller has already ruled out any word of the part that names a merge script, so the script's arguments cannot name one either."""
    m = PLAIN_SCRIPT_RUN.match(verb)
    if not m or m.group(1) in SCRIPT_NAMES:
        return False
    path = os.path.join(SCRIPTS, m.group(1))
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    return not hard_link_name(realpath(path))


def check_part(part, bases, dots):
    """The refusal for one command part, or None. See READ_VERBS above for what passes."""
    tokens = [QUOTES.sub("", t) for t in part.split()]
    commands = commands_in(tokens)
    named = None
    # The words as written, and again with the quotes and backslashes taken out the way a shell does, so a path glued
    # from quoted pieces (~/.claude/"hooks"/list-file-guard.py) names the same file as the plain one.
    for word in words_of(part) + words_of(QUOTES.sub("", part)):
        named = script_named(word, bases, dots)
        if named:
            break
    in_scripts = any(realpath(b) == realpath(SCRIPTS) for b in bases)
    for verb, args in commands:
        if verb == "find" and any(a.startswith(FIND_ACTIONS) for a in args) and (
                in_scripts or any(names_scripts_folder(w, bases) for w in words_of(part))
                # A find that starts at the scripts folder, a folder above it or a wildcard that could be either walks
                # it: "find ~/.claude -name lane_merge.py -delete" never names the folder or the script as a path.
                or any(reaches_scripts(w, bases, dots, True) for s in find_starts(args) for w in words_of(s))):
            return ".claude/scripts"
    if not named and not in_scripts:
        return None
    why = named[0] if named else ".claude/scripts"
    if named and not commands:
        return why
    if named:
        # A NAME=value in front of the verb can hand a program a command to run (LESSOPEN, GIT_EXTERNAL_DIFF, PAGER).
        # Every word in front of the first verb is looked at (prefix words, their option values, other assignments).
        first_args = commands[0][1]
        for tok in tokens[:len(tokens) - len(first_args) - 1]:
            if ASSIGNMENT.match(tok) and not SAFE_ASSIGNMENT.match(tok):
                return why
    for verb, args in commands:
        if command_ok(verb, args, bases, dots):
            continue
        if not named and plain_script_run(verb):
            continue
        if not named and (verb in HARMLESS_VERBS or (
                verb in FILTER_VERBS and not any(a.startswith("--compress") for a in args)
                or tar_only_reads(verb, [QUOTES.sub("", a) for a in args])) or (
                verb in INTERPRETERS and [a for a in args if a != "-I"][:1] and not [a for a in args if a != "-I"][0].startswith("-"))):
            continue
        return why
    return None


REDIRECT_WORD = re.compile(r"^[0-9]*(?:>>?|<|&>>?|>&|<&)")


def without_redirects(args):
    """The words of a command with its redirections and trailing comment taken out, so they are not counted as files.

    Only for finding which word is the destination; every word is still checked by name elsewhere."""
    kept = []
    skip_next = False
    for a in args:
        if skip_next:
            skip_next = False
            continue
        if a.startswith("#"):
            break
        m = REDIRECT_WORD.match(a)
        if m:
            # ">" alone, "2>" or ">>" takes the next word; "2>&1", ">/dev/null" and "&>x" carry their own target.
            if m.end() == len(a):
                skip_next = True
            continue
        kept.append(a)
    return kept


def copy_parts(verb, args, strip=True):
    """(destinations, sources) of one cp, rsync or install command, as written (braces and wildcards unexpanded).

    strip=False keeps redirect and "#" words as ordinary words, for a second reading (see check_copy)."""
    if strip:
        args = without_redirects(args)
    positional, target = [], []
    i = 0
    plain = False
    while i < len(args):
        a = args[i]
        i += 1
        if plain or not a.startswith("-") or a == "-":
            positional.append(a)
            continue
        if a == "--":
            plain = True
            continue
        if verb != "rsync" and a in ("-t", "--target-directory") and i < len(args):
            target.append(args[i])
            i += 1
        elif a.startswith("--target-directory="):
            target.append(a.split("=", 1)[1])
        elif verb != "rsync" and a.startswith("--t") and "--target-directory".startswith(a.split("=", 1)[0]):
            # An abbreviated long option (--target-dir=X, --targ X): getopt accepts any unique prefix.
            if "=" in a:
                target.append(a.split("=", 1)[1])
            elif i < len(args):
                target.append(args[i])
                i += 1
        elif verb != "rsync" and not a.startswith("--") and "t" in a[1:]:
            # A bundle holding t (-rt DIR, -tDIR, -at DIR): the letter takes the rest of the word, else the next word.
            rest = a[a.index("t", 1) + 1:]
            if rest:
                target.append(rest)
            elif i < len(args):
                target.append(args[i])
                i += 1
        elif a in COPY_VALUE_OPTIONS and not (verb == "rsync" and a in ("-t", "-o", "-g")):
            i += 1
    if target:
        return target, positional
    if any("{" in a for a in positional):
        # A brace word may stand for several names; any word could be the destination.
        return positional, positional
    return positional[-1:], positional[:-1]


def source_may_hold_a_merge_script(tok):
    base = os.path.basename(tok.rstrip("/")) if tok not in ("/", "") else ""
    if tok.endswith("/") or tok.endswith("/.") or tok == "." or base in ("", "."):
        return True
    for word in words_of(tok):
        name = os.path.basename(word)
        if name in SCRIPT_NAMES:
            return True
        if any(c in name for c in WILD + ANY + ONE + SUB) and any(fnmatch.fnmatchcase(n, name) for n in SCRIPT_NAMES):
            return True
    return False


def check_copy(verb, args, bases, dots):
    """The merge script a cp, rsync or install would overwrite, or None. Sources are only read.

    Read twice: once with redirections and a trailing comment taken out, once with them left in as plain words. A quoted
    '#' or '>' is an ordinary file name to the shell, and the first reading would drop the real destination behind it;
    a hit in either reading refuses."""
    return _check_copy(verb, args, bases, dots, True) or _check_copy(verb, args, bases, dots, False)


def _check_copy(verb, args, bases, dots, strip):
    dests, sources = copy_parts(verb, args, strip)
    into_folder = False
    # A recursive copy lands a whole tree, so a destination that holds the scripts folder (~/.claude, ~, /) can carry a
    # scripts/lane_merge.py in with it, without any source being named like one.
    # A long option counts when it is a prefix of --recursive or --archive (getopt takes --rec, --arch).
    recursive = verb in ("cp", "rsync") and any(
        (a.startswith("--") and len(a.split("=", 1)[0]) >= 3 and ("--recursive".startswith(a.split("=", 1)[0])
                                                             or "--archive".startswith(a.split("=", 1)[0])))
        or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("rRa"))
        for a in args)
    scripts_real = realpath(SCRIPTS)
    for dest in dests:
        for word in words_of(dest):
            hit = check_word(word, bases, False, False, False, dots, True)
            if hit:
                return hit
            word = expand(word)
            if not word or word.startswith(SUB) or any(c in word for c in WILD + ANY + ONE):
                continue
            candidates = [word] if os.path.isabs(word) else [os.path.join(b, word) for b in bases]
            for c in candidates:
                real = realpath(os.path.normpath(c))
                if real == scripts_real:
                    into_folder = True
                elif recursive and scripts_real.startswith(real.rstrip("/") + "/"):
                    return sorted(SCRIPT_NAMES)[0]
    # cp -T (--no-target-directory, or a unique abbreviation) copies a source folder's contents onto the scripts folder
    # itself, so a folder with a merge script's name inside lands over it without any source word saying so.
    if into_folder and verb == "cp" and recursive and any(
            (a.startswith("--no-t") and "--no-target-directory".startswith(a.split("=", 1)[0]))
            or (a.startswith("-") and not a.startswith("--") and "T" in a[1:]) for a in args):
        return sorted(SCRIPT_NAMES)[0]
    # rsync --files-from reads the names to copy from a file, so no source word shows what lands in the folder.
    if into_folder and any(a.startswith("--files-from") for a in args):
        return sorted(SCRIPT_NAMES)[0]
    if into_folder and any(source_may_hold_a_merge_script(s) for s in sources):
        return sorted(SCRIPT_NAMES)[0]
    return None


def links_scripts(verb, args, bases, dots):
    """cp -l, cp --link or rsync --link-dest with the scripts folder (or a folder above it) as a source makes hard links to
    the merge scripts under names that no word check knows; a write through one truncates the live file."""
    if verb not in ("cp", "rsync"):
        return False
    linking = False
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if len(name) >= 3 and ("--link".startswith(name) or name.startswith("--link-dest")):
                linking = True
        elif a.startswith("-") and a != "-" and verb == "cp" and "l" in a[1:]:
            linking = True
    if not linking:
        return False
    # A dir given to --link-dest is a source of links too.
    sources = copy_parts(verb, args)[1] + [a.split("=", 1)[1] for a in args if a.startswith("--link-dest=")]
    return any(reaches_scripts(w, bases, dots, True) for s in sources for w in words_of(s))


def is_list_folder(folder):
    return folder == AFA or realpath(folder) == realpath(AFA)


def check_bash(command, cwd):
    texts = readings(command)
    for text in texts:
        for name in BASE_NAMES:
            if name in text:
                return name
    # From here on the words are checked. The text after "git commit -m" is checked like any other words: every
    # way of skipping it also skipped a live command (a quote that is not where a message starts, "eval $_",
    # "git bisect run sh -c -m ...", an editor set to sh). A message that trips a check goes in a file.
    home_too = any(BARE_CD.search(text) for text in texts)
    word_lists = []
    for text in texts:
        for reading in (text, fold_groups(text)):
            words = words_of(reading)
            if words not in word_lists:
                word_lists.append(words)
    for words in word_lists:
        for word in words:
            for name in BASE_NAMES:
                if name in word:
                    return name
    names = {os.path.basename(w) for words in word_lists for w in words}
    afa_verb = bool(names & AFA_VERB_NAMES)
    parent_verb = bool(names & PARENT_VERB_NAMES)
    cwd_verb = bool(names & CWD_VERB_NAMES)
    unpack_verb = bool(names & (CWD_VERB_NAMES - {"find"}))
    commands = [c for text in texts for seg in SEGMENT_SPLIT.split(text) for c in commands_in(seg.split())]
    parts = []
    # Parts come from the readings that still hold their quotes, cut where the shell would cut; a command with command
    # substitution or backticks is also cut the plain way, so a command hidden in a quoted "$(...)" is seen.
    for text in (CONTROL.sub(" ", command), CONTROL.sub("", command)):
        text = text.replace("\\\n", "")
        for reading in (text, fold_groups(text)):
            cut = split_parts(reading)
            # Also cut the plain way when a quote could be read two ways ($'..' with an escaped quote, a quote after a
            # "#", an odd number of quotes): the quote reader may then run two commands together as one part.
            if "$(" in reading or "`" in reading or "$'" in reading or "#" in reading or reading.count("'") % 2 or reading.count('"') % 2:
                cut += SEGMENT_SPLIT.split(reading)
            for part in cut:
                if part.strip() and part not in parts:
                    parts.append(part)
    copies =[(verb, args) for verb, args in commands if verb in COPY_VERB_NAMES]
    redirects = [m.group(1) for text in texts for m in REDIRECT.finditer(text)]
    # A command that sets one of these lets "*" match names that start with a dot.
    dots = bool(names & {"dotglob", "GLOBIGNORE"})
    warned = False
    for words in word_lists:
        try:
            bases, cd_targets = folders_of(words, cwd, home_too, dots)
            # tar, unzip or find in the list folder itself acts on it without a word that names it.
            in_list_folder = cwd_verb and bases is not None and any(is_list_folder(b) for b in bases)
        except Exception as exc:
            print(f"list-file-guard internal error: {type(exc).__name__}", file=sys.stderr)
            continue
        if bases is None:
            return "folders"
        if in_list_folder:
            return ".config/afa"
        try:
            if unpack_hits_scripts(commands, bases, dots, explicit_folders(words, bases, cd_targets)):
                return ".claude/scripts"
        except Exception:
            pass
        for i, word in enumerate(words):
            try:
                hit = check_word(word, bases, afa_verb, parent_verb, i in cd_targets, dots)
                glued = GLUED_OPTION.fullmatch(word)
                if not hit and glued:
                    hit = check_word(glued.group(1), bases, afa_verb, parent_verb, False, dots)
            except Exception as exc:
                # One word the checks cannot read is skipped; every other word is still checked.
                if not warned:
                    print(f"list-file-guard internal error: {type(exc).__name__}", file=sys.stderr)
                    warned = True
                continue
            if hit:
                return hit
        for target in redirects:
            try:
                hit = check_word(target, bases, False, False, False, dots, True)
            except Exception:
                continue
            if hit:
                return hit
        for verb, args in copies:
            try:
                hit = check_copy(verb, args, bases, dots)
                if not hit and links_scripts(verb, args, bases, dots):
                    hit = sorted(SCRIPT_NAMES)[0]
            except Exception:
                continue
            if hit:
                return hit
        # A merge script's name piped into xargs: the part that runs the verb does not name the script, so it is not
        # judged as one that does.
        try:
            if (names & {"xargs", "parallel"} or {"while", "read"} <= names) and any(
                    os.path.basename(w) in SCRIPT_NAMES or script_named(w, bases, dots) or names_scripts_folder(w, bases)
                    for w in words):
                return sorted(SCRIPT_NAMES)[0]
        except Exception:
            pass
        for part in parts:
            try:
                hit = check_part(part, bases, dots)
            except Exception as exc:
                if not warned:
                    print(f"list-file-guard internal error: {type(exc).__name__}", file=sys.stderr)
                    warned = True
                continue
            if hit:
                return hit
    return None


def decide(payload):
    """Exit code for one tool call: 2 with the reason on stderr, or 0."""
    realpath.cache_clear()
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    hit = None
    if tool in EDIT_TOOLS:
        hit = check_path(tool_input)
    elif tool == "Bash":
        command = tool_input.get("command")
        if isinstance(command, str):
            hit = check_bash(command, payload.get("cwd"))
    if hit:
        record_guard_refusal(payload, hit)
        print(reason_for(hit), file=sys.stderr)
        return 2
    return 0


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("list-file-guard", rule, payload)
    except Exception:
        pass


def decide_in_time(payload):
    """decide(), run in a child process that is stopped after TIME_LIMIT seconds; a check that is stopped refuses.

    The child holds one end of a pipe and the parent waits on the other, so the parent wakes the moment the child
    ends, however it ends, and a check stuck inside one long step can still be stopped from outside.
    """
    if not hasattr(os, "fork"):
        return decide(payload)
    read_end, write_end = os.pipe()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            os.close(read_end)
            code = decide(payload)
        except BaseException as exc:
            # A fault in the whole check: one line, and exit 1, which does not refuse the command.
            print(f"list-file-guard internal error: {type(exc).__name__}", file=sys.stderr)
        finally:
            try:
                sys.stderr.flush()
            finally:
                os._exit(code)
    os.close(write_end)
    try:
        ended, _, _ = select.select([read_end], [], [], TIME_LIMIT)
    finally:
        os.close(read_end)
    if not ended:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        record_guard_refusal(payload, "slow")
        print(reason_for("slow"), file=sys.stderr)
        return 2
    _, status = os.waitpid(pid, 0)
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else 1


def main():
    try:
        payload = json.loads(sys.stdin.read())
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    if payload.get("tool_name") == "Bash":
        return decide_in_time(payload)
    return decide(payload)


if __name__ == "__main__":
    sys.exit(main())

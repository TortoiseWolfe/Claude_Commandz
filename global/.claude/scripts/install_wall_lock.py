#!/usr/bin/env python3
"""install_wall_lock.py: puts the no-AI wall under an operating-system lock (Jonathan's pick of 4 Dec 2026, "Lock with the OS").

Use when: a person is installing the OS lock for the wall, or wants to know whether it is installed. Never run from a model session (it needs root, and the wall
refuses a session's changes to its own files on purpose).

Usage (check only, no sudo, changes nothing):
    python3 -I install_wall_lock.py --commit <sha> [--repo ~/repos/Claude_Commandz]
Usage (install, as root):
    sudo python3 -I install_wall_lock.py --commit <sha> --apply

What the lock is (review of 6 Dec 2026, point 8: three layers). Without it the wall's five files live in ~/.claude/no-ai-wall, owned by the same user a model
session runs as, so a text guard has to guess which commands might read a listed file or change the wall.
  Layer 1, the contents: the managed settings file (/etc/claude-code/managed-settings.json, root's, which a session cannot override) carries permission deny
     rules (Read and Edit) for every listed path, so the file tools refuse a listed file however the path is spelled. The shell sandbox (bubblewrap) is OFF BY
     DESIGN since 13 Dec 2026, the owner's call (SANDBOX_ENABLED False; enabled false, failIfUnavailable false, allowUnsandboxedCommands false): under it bwrap
     showed placeholders for the listed files and gh and ps failed, so neither bwrap nor socat is needed or checked. A shell command's reach into a listed file is
     the hook's to refuse (layer 3), not the kernel's.
  Layer 2, tamper: the wall's files live in /usr/local/lib/afa-wall (root's), the hook that runs them is in the managed file, the list's root copy is
     /etc/claude-code/afa-no-ai-paths.txt (root's; the wall reads it in place of the user's list), and the places a session could use to switch any of this
     off (the old wall folder, the user's list, ~/.claude/settings.json and settings.local.json, ~/.claude/hooks and the status line script, which run outside
     the sandbox) are in the sandbox's write deny and have Edit deny rules.
  Layer 3, the hook: with the sandbox off, no_ai_wall.kernel_locked() is False on purpose, so the hook's text checks of recursive walks and of the wall's own files
     (rules W7 and W8) stay on; the root-owned wall folder and managed file are still the kernel's, and the proof below asserts both.

--apply, in order (a problem before step 2 changes nothing; a problem after it runs undo.sh and says so):
  1. reads the five files out of the named commit (the full 40-character id; git runs as the user, and the commit, each folder on the way and each file are hashed
     again, so a repository a session changed by hand is refused), compiles them, checks ~/.claude/settings.json can be rewritten byte for byte, reads the
     user's no-AI list as the user (never printed)
  2. writes the backup folder /var/lib/afa-wall-backups/lock-<date>-<sha>/ and an undo.sh beside it: root's folder and root's file, because undo.sh runs as root
     (a session can write nothing that script reads); a symlink at ~/.claude, its settings.json or its no-ai-wall refuses the install
  3. puts the five files in /usr/local/lib/afa-wall (root:root, folder 755, files 644)
  4. writes /etc/claude-code/managed-settings.json (merged into whatever is already there): the wall's PreToolUse hook (the command starts with the absolute
     interpreter /usr/bin/python3 (--python), never a bare python3 that the user's PATH could point at a session's own program), the sandbox block (off) and the
     deny rules; and the list's root copy, 644 with --list-names readable (the default) or 600 with --list-names private (the wall then reads the names back
     from the managed Read deny rules, which every session can read anyway)
  5. takes the wall's hook entry out of ~/.claude/settings.json and copies ~/.claude/no-ai-wall into the backup folder, then removes it and leaves ONE stub,
     ~/.claude/no-ai-wall/no-ai-wall-guard.py, that hands the call to the locked wall. A session that started before the lock still holds the old hook entry in
     memory (python3 -I ~/.claude/no-ai-wall/no-ai-wall-guard.py), and a hook whose script is missing exits 2, which Claude Code reads as a refusal of every command;
     with the stub such a session keeps working, with the wall's own refusals, until it restarts. The stub is safe to delete once every session has restarted
  6. proves it: the managed hook command refuses a listed path and allows ordinary work, the old hook entry (the stub) does the same, a shell copy into the wall folder
     is refused by the hook, the wall does NOT call the lock kernel-complete (the sandbox is off, so W7 and W8 stay on), and as the user the kernel refuses every
     write, rename and delete in the wall folder, the managed file and the list's root copy
  7. runs the hub's routine in a fresh Claude Code session as the user, under the managed file just written (one cheap model, each command its own Bash
     call; with the sandbox off each one runs in an ordinary shell, so this proves gh, ps, docker, tmux and the clipboard work): clip_put.sh with its read-back, lane.sh --status and --tmux-check,
     lane_watch.sh, ps_redacted.sh ps aux, a write in ~/repos, each gh read row (pr view, list, checks, diff, issue view, list, run list) and docker ps, and the daily state writers (report_line.py set, lane_note.py, muse_poll_record.sh) on scratch files in ~/.claude/state, read back after the session, plus a write outside the state folder that must be refused (Claude Code keeps ~/.claude/state read-only in its sandbox, so those scripts run outside it through narrow rows; a lane writes its own files there with the Write or Edit tool). It judges what each call printed, never
     what the model says; one failure undoes the install ("the routine does not work under the lock: ..."), and WALL LOCK OK is printed only after all of it passed
Scripts outside the sandbox (narrow rows, by ~/ and by full path; see SCRIPT_ROWS): clip_put.sh, lane.sh --status, --tmux-check and --send, lane_watch.sh, ps_redacted.sh ps aux, because the sandbox closes the Windows bridge, the tmux
socket and the process list; ~/.claude/scripts is in the tamper list, so a session cannot change them. Starting a lane stays sandboxed; --send types into any running lane, unsandboxed.
Docker (issue 82): "docker *", "timeout N docker *" for the timeouts the lane rules use, and docker-heavy.sh (by name, as ~/.claude/scripts/docker-heavy.sh and by
its full path) run outside the sandbox, because the sandbox closes the Docker socket; docker-heavy.sh refuses anything after -- that does not start with docker.
gh (13 Dec 2026): inside the sandbox gh has no sign-in, so "gh pr view|list|checks|diff *", "gh issue view|list *" and "gh run view|list *" run outside it, one row each (GH_ROWS);
never a bare "gh *", which would let gh alias set, extension, api, auth, config and codespace ssh out. gh pr merge, create and comment are not opened (a merge can run git outside the sandbox); a lane asks the hub.
Changing the list later: edit ~/.config/afa/no-ai-paths.txt in a plain terminal, then run --apply again; the rules of the old root copy are replaced.
Last line printed:
  LOCK CHECK ready <sha> | LOCK CHECK installed <sha> | LOCK CHECK problem: <what>
  WALL LOCK OK <sha> locked <n>/<n> denied <n>/<n> | WALL LOCK FAILED <reason> after undoing itself
  (locked is 5/5 on a real machine: 2 hook reads, the shell copy into the wall folder, 2 stub checks; 6/6 with the test-folder options, where 2 test-folder edits replace the shell copy. A check that cannot run is never skipped without being counted out of both numbers.)
Test options (a temporary folder instead of the real ones): --lib-dir, --managed, --root-list, --backup-root, --python, --owner-uid, --owner-gid, --from-dir, --routine-cmd
(a global/.claude folder instead of a commit).
"""
import argparse
import datetime
import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

WALL_FILES = ("no-ai-wall-guard.py", "no_ai_wall.py", "no_ai_wall.sh", "secret_resolve.py", "wall_cleanup.py")
DEFAULT_LIB = "/usr/local/lib/afa-wall"
DEFAULT_MANAGED = "/etc/claude-code/managed-settings.json"
DEFAULT_BACKUP = "/var/lib/afa-wall-backups"  # root's folder: the undo script runs as root, so nothing a session can write may sit beside it
DEFAULT_PYTHON = "/usr/bin/python3"  # an absolute path: a bare python3 is found through the user's PATH, which a session can put its own program first in
OLD_ENTRY = re.compile(r"no-ai-wall/no-ai-wall-guard\.py")
DEFAULT_ROOT_LIST = "/etc/claude-code/afa-no-ai-paths.txt"
DEFAULT_LOG = "/var/log/afa-wall-lock.log"  # a failed install writes its reason here, readable by the user
# The shell sandbox stays OFF (the owner's call, 13 Dec 2026): under it bwrap showed placeholders for the listed files, and gh and ps failed. The root-owned wall
# folder, the deny rules and the hook hold the line. With it off, bwrap and socat are not needed and failIfUnavailable is false, so a missing bwrap never blocks a shell.
SANDBOX_ENABLED = False
SANDBOX_SWITCHES = ("enabled", "failIfUnavailable", "allowUnsandboxedCommands")   # all written false

# Layer 1's openings, each with why. A sandboxed shell command may write only in the working folder, $TMPDIR and these; anything else is refused by the kernel.
# NOT here, on purpose (12 Dec 2026, reproduced with a nested session as the user, Claude Code 2.1.346): ~/.claude/state and ~/.claude/commands. Claude Code
# keeps most of ~/.claude read-only inside its sandbox whatever allowWrite says (its own text: "a sandbox cannot write there"; a new folder under state is
# read-only too, ~/.claude/zz-other is writable), so listing them only made the first two installs say "Read-only file system". A lane writes its report.md,
# status.md and hand-off with the Write or Edit tool, which the sandbox does not wrap; a script that must write state from a Bash call needs its own narrow row
# in SCRIPT_ROWS, and a row is safe only when the script confines its file argument to the state folder.
WRITE_FOLDERS = (
    ("~/repos", "every project checkout and lane worktree; git writes the main checkout's .git folder for a worktree"),
    ("~/.cache", "pip, npm and tool caches, and docker_volume_backup.py's copies"),
    ("~/.config/ledger", "hours.py and the usage scripts write their logs here"),
    ("~/.config/afa/gmail", "gmail_api.py and calendar_api.py save a refreshed sign-in token here"),
    ("/tmp", "scripts and tests name /tmp/claude-<uid> and /tmp directly"),
)
NETWORK_DOMAINS = (
    ("github.com", "git push and fetch, and gh"),
    ("api.github.com", "gh and every script that reads pull requests and issues"),
    ("*.githubusercontent.com", "raw files, release downloads and attachments"),
    ("codeload.github.com", "archive downloads"),
    ("pypi.org", "pip's package index"),
    ("files.pythonhosted.org", "pip's package downloads"),
    ("registry.npmjs.org", "npm inside our own tool runs"),
    ("*.googleapis.com", "Gmail drafts, Calendar and Google sign-in (gmail_api.py, calendar_api.py)"),
    ("oauth2.googleapis.com", "Google sign-in token refresh"),
    ("api.anthropic.com", "console_probe.py"),
)
# Commands that run outside the sandbox because they need the Docker socket, which the sandbox closes. Claude Code matches the whole command, or its start followed
# by " *", once per simple command of a compound line (every part must match); a wildcard in the middle (timeout * docker *) would also match
# "timeout 5 sh -c 'cat x; docker ps'", so each timeout length is its own entry. Issue 82: docker-heavy.sh and "timeout N docker" are the two forms lane work uses
# (the lane rules require both), and with only "docker *" they ran sandboxed without the socket and failed.
# docker-heavy.sh refuses any command after -- that does not start with docker, so listing it opens no more than "docker *" does; the hook's rule W5 still
# checks every mount and build folder in the same line.
TIMEOUT_SECONDS = (5, 10, 20, 30, 60, 100, 120, 150, 300, 580, 600, 900, 1200, 1800)
# gh under the lock (13 Dec 2026, the third lock run): inside the sandbox gh has no sign-in ("gh auth login", exit 4), because its token file is on the sandbox's read
# deny list, so every pull-request read and every merge the hub and the lanes make failed. These rows run gh outside the sandbox, one subcommand each, so the token
# is read by gh itself and never by a model (the output scrubber masks any token a tool prints). Never a bare "gh *": gh alias set with a "!" alias turns into a shell,
# gh extension runs a downloaded program, gh api, auth, config, ssh-key, secret, repo and release can read or change anything, and gh codespace ssh opens a shell.
# Each row below only reads. "gh pr merge" is deliberately NOT a row (blind review and the security review of 13 Dec): without -R/--repo gh deletes the local branch
# after a merge with --delete-branch, which runs git (and so the hooks and config of the checkout) outside the sandbox in a folder a session can write, and a row
# cannot require -R: it matches the start of the line, not its flags. A merge under the lock needs a wrapper script that forces -R and runs the merge hooks, or a
# hook that refuses a merge without -R; that is the hub's decision. A flag that reads a file into a message (--body-file, -F) is likewise something a row cannot
# narrow. The hooks (secret-guard, the wall) still read the whole command line before it runs, so a line that names the token file is refused there; that second
# layer is the hooks' job, and this list does not replace it. The same holds for -R HOST/OWNER/REPO: gh only holds a sign-in for github.com.
GH_ROWS = (
    ("gh pr view *", "reads one pull request (state, checks, files); the sandbox hides gh's sign-in"),
    ("gh pr list *", "lists a repository's pull requests"),
    ("gh pr checks *", "reads a pull request's CI checks and their results"),
    ("gh pr diff *", "reads a pull request's diff or its changed file names"),
    ("gh issue view *", "reads one issue and its comments"),
    ("gh issue list *", "lists a repository's issues"),
    ("gh run view *", "reads one workflow run and its logs"),
    ("gh run list *", "lists a repository's workflow runs"),
)
EXCLUDED_COMMANDS = (
    ("docker *", "Docker first: docker needs its socket, which the sandbox closes; the hook's rule W5 still checks every mount and build folder"),
    ("docker-heavy.sh *", "the heavy-job wrapper, run by name (it refuses anything after -- that does not start with docker)"),
    ("~/.claude/scripts/docker-heavy.sh *", "the heavy-job wrapper, run as the lane rules write it"),
) + tuple(("timeout %d docker *" % n, "docker under a timeout of %d seconds (the lane rules put a timeout on every docker command)" % n) for n in TIMEOUT_SECONDS) + GH_ROWS
# The hub's own routine, which the sandbox breaks (7 Dec 2026, measured in the hub's sandboxed shell right after the first install): the bridge to Windows is closed
# (clip.exe: "UtilBindVsockAnyPort: socket failed"), tmux's socket in /tmp/tmux-1000 is refused and ps sees only the sandbox's own processes. The rows below run
# outside the sandbox, by the spelling the lane rules use and by the full path. They name scripts in ~/.claude/scripts, a tamper place (a session cannot change a file
# there), but a script that runs what it is given is an escape however safe the file is, so a row is as narrow as the script allows (a blind review of the first version
# found two scripts that ran any command): clip_put.sh takes text only; lane.sh only for --status, --tmux-check and --send (starting a lane stays sandboxed, because
# lane.sh start can launch an engine that runs outside Claude Code's sandbox); lane_watch.sh refuses --check once the lock is installed (it ran that text with bash -c);
# ps_redacted.sh only for the two exact ps lines below (it runs any argument list it is given). A row never has a wildcard in the middle.
# (script, arguments: "" = the command alone, "*" = anything after it, else the exact text), why
SCRIPT_ROWS = (
    ("clip_put.sh", "*", "puts one step on the owner's Windows clipboard through PowerShell and reads it back (it takes text only); the sandbox closes the bridge to Windows"),
    ("clip_put.sh", "", "the same with the text on standard input"),
    ("lane.sh", "--status", "lists the lanes through tmux; the sandbox refuses tmux's socket"),
    ("lane.sh", "--tmux-check", "says whether tmux's server answers (the routine's proof that the socket is open)"),
    ("lane.sh", "--send *", "types a message into a lane's tmux window; the sandbox refuses tmux's socket (this is the opening the owner chose: it reaches any running lane)"),
    ("lane_watch.sh", "--max-min *", "the lane watcher reads panes through tmux; --check is refused by the script once the lock is installed"),
    ("lane_watch.sh", "--wake-counts *", "wakes per reason over some days (reads the wake log)"),
    ("lane_watch.sh", "--wake-counts", "wakes per reason over the default seven days"),
    ("lane_watch.sh", "--recycle-once", "the scheduled recycle pass over every live lane, through tmux"),
    ("ps_redacted.sh", "ps aux", "the whole process list with secrets masked; inside the sandbox ps sees only the sandbox's own processes (the script runs any argument list, so only these exact lines)"),
    ("ps_redacted.sh", "ps -eo pid,etime,args", "the same, with each process's age"),
    # The daily state writers (13 Dec 2026, hub call "(a), widened"): Claude Code keeps ~/.claude/state read-only in its sandbox, so a script that writes there runs outside
    # it, and a row is safe only when every write the script makes stays inside ~/.claude/state. report_line.py and lane_note.py take a file or find one in index.tsv, which
    # a session can edit, so each refuses a file outside the state folder (state_confine.py); muse_poll_record.sh writes fixed files in it (the board, the seen list, the
    # deadline list in ~/repos, which the sandbox can write anyway) and takes only ids, a text and a deadline's fields. Each subcommand is its own row; ledger, order, risk,
    # counts, stale, expire and archive hand an argument list on to another script, so they have no row (they are read-only or left for a later row).
    ("report_line.py", "set *", "rewrites line 1 of a lane's report.md with the clock's time; refuses any file outside ~/.claude/state (state_confine.py)"),
    ("lane_note.py", "*", "adds one stamped line to a lane's report.md; refuses a report path outside ~/.claude/state (state_confine.py)"),
    ("muse_poll_record.sh", "processed *", "records a handled note id (agent-notes-processed.txt in the state folder); the id is checked to be letters, digits, - and _"),
    ("muse_poll_record.sh", "inbox *", "queues one line on the hub's board in the state folder; the line must start with one of the ten owner words"),
    ("muse_poll_record.sh", "inbox-self *", "the same for the hub's own line, which lane_watch.sh does not wake the hub for (a variable in front of the command would stop the match)"),
    ("muse_poll_record.sh", "active", "touches muse-active.stamp in the state folder"),
    ("muse_poll_record.sh", "done *", "ticks the board's open lines that name one draft id"),
    ("muse_poll_record.sh", "tick *", "ticks one board line that matches a text, with a dated backup beside the board"),
    ("muse_poll_record.sh", "client-mail *", "queues a client-mail line and skips ids already on the board or in client-mail-seen.txt"),
    ("muse_poll_record.sh", "client-talk *", "queues a client-talk line for the co-op chat"),
    # NO row for client-seen (13 Dec 2026, security review of PR 173): it runs ~/repos/hub/scripts/mail_index.py, and the sandbox can write ~/repos, so a row would let a session
    # plant code there and run it outside the sandbox. It gets its row once mail_index.py is installed under ~/.claude/scripts (tamper-listed) and the script's default points there.
    ("muse_poll_record.sh", "deadline add *", "adds one row to the deadline list in ~/repos/hub and its Job line on the board"),
    ("muse_poll_record.sh", "deadline set *", "changes one field of a deadline row; state done or dropped also ticks its Job line"),
)
# Scripts that are Python files a lane runs as "python3 ~/.claude/scripts/NAME", "python3 -I ..." or by the path alone: each spelling is its own row.
PYTHON_RUNNERS = ("", "python3 ", "python3 -I ")
PYTHON_SCRIPTS = ("report_line.py", "lane_note.py")
# What an installed copy must contain, or a stale one (written before the script confined its file) would run outside the sandbox with no check. A flag a row names
# counts too (see scripts_not_current).
REQUIRED_TEXT = {"report_line.py": "state_confine", "lane_note.py": "state_confine", "muse_poll_record.sh": "inbox-self"}
REQUIRED_FILES = ("state_confine.py",)


def script_rows(home_spelling):
    """The rows for SCRIPT_ROWS under one spelling of the home folder ("~" or the absolute path)."""
    out = []
    for name, args, why in SCRIPT_ROWS:
        full = "%s/.claude/scripts/%s" % (home_spelling, name)
        for runner in (PYTHON_RUNNERS if name in PYTHON_SCRIPTS else ("",)):
            out.append((runner + full + (" " + args if args else ""), why))
    return tuple(out)


EXCLUDED_COMMANDS = EXCLUDED_COMMANDS + script_rows("~")


def excluded_commands(home):
    """The rows above plus the wrapper and each script by their absolute path in this user's home (a lane may spell it either way)."""
    return EXCLUDED_COMMANDS + (("%s/.claude/scripts/docker-heavy.sh *" % home, "the heavy-job wrapper by its full path"),) + script_rows(home)
# Places outside the wall's own list (no_ai_wall.home_tamper_places) whose files run outside the sandbox, so a session must not change them either:
# the hooks, the scripts they import and run (ask-card-guard.py loads music_card_check.py from ~/.claude/scripts), the status line, the plugins'
# hooks, and ~/.claude.json, which names the MCP servers. A merged script is installed by a person with install_scripts.py (README.md).
EXTRA_TAMPER = (os.path.join(".claude", "hooks"), os.path.join(".claude", "scripts"), os.path.join(".claude", "statusline-command.sh"),
                os.path.join(".claude", "plugins"), ".claude.json")
GLOB = re.compile(r"[*?\[]")


class Stop(Exception):
    pass


def src_rel(name):
    """Where the repo keeps a wall file under global/.claude: the resolver is authored in hooks/, the rest in no-ai-wall/."""
    return ("hooks/" if name == "secret_resolve.py" else "no-ai-wall/") + name


def _git_object(args, kind_wanted, sha):
    """The raw bytes of one git object, read as the user (never as root: the repo and its config are the user's), and proved to be the object named: git does not
    hash an object again when it reads it, so a loose file a session rewrote, or a replace ref, would otherwise come through as the named commit's text."""
    env = {"PATH": "/usr/bin:/bin", "HOME": args.home, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "LC_ALL": "C"}
    pre = drop_to(args.user_uid, args.user_gid) if os.geteuid() == 0 and args.user_uid != 0 else None
    r = subprocess.run(["git", "-C", args.repo, "cat-file", kind_wanted, sha], capture_output=True, timeout=60, env=env, preexec_fn=pre)
    if r.returncode != 0:
        raise Stop("git cannot read the %s %s in %s" % (kind_wanted, sha, args.repo))
    if hashlib.sha1(("%s %d\0" % (kind_wanted, len(r.stdout))).encode() + r.stdout).hexdigest() != sha:
        raise Stop("the %s %s in %s does not match its own name (the repository was changed by hand)" % (kind_wanted, sha, args.repo))
    return r.stdout


def _tree_entry(args, tree_sha, name):
    raw = _git_object(args, "tree", tree_sha)
    i = 0
    while i < len(raw):
        sp = raw.index(b" ", i)
        nul = raw.index(b"\0", sp)
        if raw[sp + 1:nul].decode("utf-8", "replace") == name:
            return raw[nul + 1:nul + 21].hex()
        i = nul + 21
    raise Stop("the commit has no %s" % name)


def read_from_commit(args, name):
    """One wall file out of the named commit, every object on the way (commit, trees, file) proved to hash to its name. The commit must be the full 40 characters."""
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit or ""):
        raise Stop("name the commit by its full 40-character id (git rev-parse <commit> prints it)")
    commit = _git_object(args, "commit", args.commit).decode("utf-8", "replace")
    m = re.match(r"tree ([0-9a-f]{40})\n", commit)
    if not m:
        raise Stop("commit %s has no tree line" % args.commit)
    sha = m.group(1)
    for part in ("global", ".claude") + tuple(src_rel(name).split("/")[:-1]):
        sha = _tree_entry(args, sha, part)  # reads, and so hashes again, the tree it looks in; the one it returns is hashed when the next step reads it
    blob = _tree_entry(args, sha, src_rel(name).split("/")[-1])
    return _git_object(args, "blob", blob)


def root_only_chain(path, uid):
    """True when path and every folder above it are owned by uid, unlinked and closed to group and other writes: code read from there is run as root."""
    p = os.path.abspath(path)
    if os.path.realpath(p) != p or not _owner_only(p, uid, want_dir=os.path.isdir(p)):
        return False
    while os.path.dirname(p) != p:
        p = os.path.dirname(p)
        if not _owner_only(p, uid, want_dir=True):
            return False
    return True


def read_sources(args):
    out = {}
    for name in WALL_FILES:
        if args.from_dir:
            # the wall's code runs as root below (wall_module) and as every session's hook: on the real places it must come from a folder only root can change
            if is_real(args) and not root_only_chain(os.path.join(args.from_dir, src_rel(name)), args.owner_uid):
                raise Stop("--from-dir on the real places needs a folder only root can change; name a merged commit with --commit instead")
            try:
                with open(os.path.join(args.from_dir, src_rel(name)), "rb") as fh:
                    out[name] = fh.read()
            except OSError:
                raise Stop("%s is not in %s" % (src_rel(name), args.from_dir))
        else:
            out[name] = read_from_commit(args, name)
            if not out[name]:
                raise Stop("commit %s has no %s" % (args.commit, src_rel(name)))
        if name.endswith(".py"):
            try:
                compile(out[name], name, "exec")
            except (SyntaxError, ValueError):
                raise Stop("%s does not compile" % name)
    return out


def hook_command(lib, python=DEFAULT_PYTHON):
    return "%s -I %s" % (python, os.path.join(lib, "no-ai-wall-guard.py"))


def hook_group(lib, python=DEFAULT_PYTHON):
    return {"hooks": [{"type": "command", "command": hook_command(lib, python), "timeout": 10}]}


def stub_text(args):
    """The one file left in the old wall folder: a session that started before the lock still has the old hook entry in memory (python3 -I, then the old folder's
    no-ai-wall-guard.py), and a hook whose script is missing exits 2, which Claude Code reads as a refusal of every command. The stub hands the call to the
    locked wall, so such a session keeps working, with the same refusals, until it restarts."""
    return ("#!/usr/bin/env python3\n"
            '"""Left by install_wall_lock.py: hands the old hook entry to the locked wall (the root-owned copy). Safe to delete once every session has restarted; undo.sh puts the old wall back."""\n'
            "import os\n"
            "os.execv(%r, [%r, \"-I\", %r])\n" % (args.python, args.python, os.path.join(args.lib_dir, "no-ai-wall-guard.py")))


def old_folder_kind(args):
    """'absent', 'stub' (only the stub this installer leaves) or 'old' (anything else), read as the ordinary user."""
    old = os.path.join(args.home, ".claude", "no-ai-wall")
    if not os.path.isdir(old):
        return "absent"
    names = run_as_user(args, ["ls", "-A", "--", old]).stdout.decode("utf-8", "replace").split()
    if names != ["no-ai-wall-guard.py"]:
        return "old"
    got = run_as_user(args, ["cat", "--", os.path.join(old, "no-ai-wall-guard.py")]).stdout
    return "stub" if got == stub_text(args).encode() else "old"


def roundtrip_style(text):
    """The json.dumps settings that write this text back byte for byte, or None."""
    try:
        cfg = json.loads(text)
    except ValueError:
        return None
    for ind in (2, 4):
        for ascii_ in (False, True):
            for nl in ("\n", ""):
                if json.dumps(cfg, indent=ind, ensure_ascii=ascii_) + nl == text:
                    return ind, ascii_, nl
    return None


def without_old_entry(cfg):
    """cfg with the wall's hook handlers (the ones that run no-ai-wall-guard.py from ~/.claude/no-ai-wall) taken out; empty groups go too. -> (cfg, how many)"""
    n = 0
    pre = (cfg.get("hooks") or {}).get("PreToolUse")
    if isinstance(pre, list):
        kept = []
        for g in pre:
            hs = g.get("hooks") if isinstance(g, dict) else None
            if isinstance(hs, list):
                keep = [h for h in hs if not (isinstance(h, dict) and OLD_ENTRY.search(str(h.get("command", ""))))]
                n += len(hs) - len(keep)
                if not keep:
                    continue
                g = dict(g, hooks=keep)
            kept.append(g)
        cfg["hooks"]["PreToolUse"] = kept
    return cfg, n


def managed_has_entry(path, lib, python=DEFAULT_PYTHON):
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and managed_has_entry_in(cfg, lib, python)


def managed_sandbox_off(path):
    """True when the managed file has all three sandbox switches written false (an older install wrote them on)."""
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        return False
    sb = cfg.get("sandbox") if isinstance(cfg, dict) else None
    return isinstance(sb, dict) and all(sb.get(k) is False for k in SANDBOX_SWITCHES)


def wall_module(sources, home, args=None):
    """The commit's no_ai_wall.py as a module, its home() fixed to the user's home (root's HOME is not the user's). With args, its lock places point at
    the installer's own (test folders in tests)."""
    import types
    m = types.ModuleType("no_ai_wall_from_commit")
    exec(compile(sources["no_ai_wall.py"], "no_ai_wall.py", "exec"), m.__dict__)
    m.home = lambda: home
    if args is not None:
        m.MANAGED_SETTINGS, m.LOCKED_DIR, m.ROOT_LIST, m.LOCK_OWNER_UID = args.managed, args.lib_dir, args.root_list, args.owner_uid
        m.LOCK_TRUST_ROOT = "/" if is_real(args) else os.path.commonpath([os.path.dirname(args.managed), os.path.dirname(args.lib_dir)])
    return m


POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"  # the program clip_put.sh calls, by the same absolute path
CLIPBOARD_LABEL = "the Windows clipboard"


def scripts_not_current(args):
    """-> what is wrong with the scripts the routine and the excluded rows run, in the user's ~/.claude/scripts. The 12 Dec 2026 failures of the clipboard and tmux checks
    were not the sandbox: clip_put.sh was not installed there at all and lane.sh was an older copy with no --tmux-check, so the routine could never print CLIPBOARD OK
    or TMUX OK. A script row for a flag (--tmux-check) needs that flag in the installed file; a merged script reaches ~/.claude/scripts only through install_scripts.py."""
    out = []
    seen = {}
    for name, how, _ in SCRIPT_ROWS:
        seen.setdefault(name, set())
        if how.startswith("--"):
            seen[name].add(how.split()[0])
    for name, mark in REQUIRED_TEXT.items():
        seen.setdefault(name, set()).add(mark)
    called = set(seen)  # the routine and the excluded rows call these by their path, so each needs its execute bit; a file only imported (REQUIRED_FILES) does not
    for name in REQUIRED_FILES:
        seen.setdefault(name, set())
    for name, flags in sorted(seen.items()):
        path = os.path.join(args.home, ".claude", "scripts", name)
        # this runs as root over a folder the user owns: never follow a link, never block on a pipe, read a regular file only and cap it
        mode = 0
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise OSError("not a regular file")
                mode = st.st_mode
                with os.fdopen(fd, "rb") as f:
                    fd = -1
                    text = f.read(2_000_000).decode("utf-8", errors="replace")
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError:
            out.append("%s is not installed in ~/.claude/scripts (a missing file, a link or anything but a plain file)" % name)
            continue
        if name in called and (mode & 0o500) != 0o500:  # the owner needs read and execute: an interpreter reads the file
            out.append("%s in ~/.claude/scripts is not executable (mode %s), so a call by its path dies with Permission denied (exit 126); "
                       "it must be mode 100755 in git and installed again" % (name, oct(mode & 0o777)[2:]))
        for flag in sorted(flags):
            if flag not in text:
                out.append("%s in ~/.claude/scripts is an older copy with no %s" % (name, flag))
    return out


def windows_bridge_up(args):
    """True when PowerShell on Windows answers a do-nothing command for the user, outside any sandbox. False is the bridge being down (every WSL interop socket refused,
    12 Dec 2026), which no sandbox rule can mend, so the routine reports the clipboard check apart from the sandbox checks instead of undoing the install for it."""
    if not os.path.exists(POWERSHELL):
        return False
    try:
        return run_as_user(args, [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", "exit 0"]).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def read_user_list(args):
    """The user's no-AI list as text, read as the user. Its lines are never printed, only counted."""
    try:
        r = run_as_user(args, ["cat", "--", os.path.join(args.home, ".config", "afa", "no-ai-paths.txt")])
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is None or r.returncode != 0:
        raise Stop("the no-AI list (~/.config/afa/no-ai-paths.txt) cannot be read")
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise Stop("the no-AI list is not UTF-8 text")


def _add(seq, item):
    if item not in seq:
        seq.append(item)


def list_rules(patterns):
    """The permission deny rules for listed paths: Read covers Read, Grep and Glob; Edit covers Edit, Write, MultiEdit and NotebookEdit."""
    out = []
    for p in patterns:
        for tool in ("Read", "Edit"):
            _add(out, "%s(/%s)" % (tool, p))
            _add(out, "%s(/%s/**)" % (tool, p))
    return out


def write_path(w, home):
    """A write folder with the home folder written out. The first install (7 Dec 2026) had ~/.claude/state read-only inside the sandbox although it was listed; denyWrite
    already holds only absolute paths and works, so allowWrite no longer leaves the ~ to whoever reads the managed file (which expands it against which home, and from where,
    is Claude Code's business, not something the lock should depend on)."""
    return os.path.join(home, w[2:]) if w.startswith("~/") else w


def tamper_places(wall, home):
    return list(wall.home_tamper_places()) + [os.path.join(home, x) for x in EXTRA_TAMPER]


def policy(wall, list_text, home):
    """-> (sandbox block, permission deny rules, root copy text, number of entries), built from the user's list. Globs stay patterns: the sandbox's read deny
    takes wildcards after the first folder name, and the permission rules take them anywhere."""
    pl = wall._parse(list_text.splitlines(), "user")
    if pl.status != "ok":
        raise Stop("the no-AI list does not parse (%s)" % pl.reason)
    if not pl.entries:
        raise Stop("the no-AI list has no entries, so the sandbox would guard nothing")
    deny_read = []
    for e in pl.entries:
        for p in e.variants:
            _add(deny_read, p)
    rules = list_rules(deny_read)
    deny_write = []
    for t in tamper_places(wall, home):
        _add(deny_write, t)
        _add(rules, "Edit(/%s)" % t)
        _add(rules, "Edit(/%s/**)" % t)
    sandbox = {"enabled": SANDBOX_ENABLED, "failIfUnavailable": False, "allowUnsandboxedCommands": False,
               "excludedCommands": [c for c, _ in excluded_commands(home)],
               "filesystem": {"denyRead": deny_read, "denyWrite": deny_write, "allowWrite": [write_path(w, home) for w, _ in WRITE_FOLDERS],
                              "allowManagedReadPathsOnly": True},
               "network": {"allowedDomains": [d for d, _ in NETWORK_DOMAINS]}}
    text = ("# The no-AI list's root copy, written by install_wall_lock.py; the wall reads this in place of ~/.config/afa/no-ai-paths.txt.\n"
            "# To change it, edit that file in a plain terminal and run the installer again.\n"
            # each line as the person wrote it (a ~ stays a ~): the wall expands it for the home it runs in, as it did the user's own list
            + "".join(e.raw + "\n" for e in pl.entries))
    return sandbox, rules, text, len(pl.entries)


def merge_policy(mcfg, sandbox, rules, old_patterns):
    """mcfg with the sandbox block and deny rules merged in. Lists keep what was there, less the rules and read denies of the old root copy's entries
    (a list change replaces them); the four switches are set."""
    old_rules = set(list_rules(old_patterns))
    sb = mcfg.get("sandbox") if isinstance(mcfg.get("sandbox"), dict) else {}
    for k in ("enabled", "failIfUnavailable", "allowUnsandboxedCommands"):
        sb[k] = sandbox[k]
    sb["excludedCommands"] = _union([x for x in sb.get("excludedCommands") or [] if isinstance(x, str)], sandbox["excludedCommands"])
    for part in ("filesystem", "network"):
        have = sb.get(part) if isinstance(sb.get(part), dict) else {}
        for k, v in sandbox[part].items():
            if isinstance(v, list):
                keep = [x for x in have.get(k) or [] if isinstance(x, str) and not (k == "denyRead" and x in old_patterns)]
                have[k] = _union(keep, v)
            else:
                have[k] = v
        have.pop("disabled", None)
        sb[part] = have
    mcfg["sandbox"] = sb
    perms = mcfg.get("permissions") if isinstance(mcfg.get("permissions"), dict) else {}
    perms["deny"] = _union([r for r in perms.get("deny") or [] if isinstance(r, str) and r not in old_rules], rules)
    mcfg["permissions"] = perms
    return mcfg


def _union(a, b):
    out = list(a)
    for x in b:
        _add(out, x)
    return out


def old_root_patterns(args, wall):
    """The read-deny patterns the last install wrote (from its root copy), so a reinstall can take them out; [] when there is none."""
    data = _read(args.root_list)
    if data is None:
        return []
    try:
        pl = wall._parse(data.decode("utf-8").splitlines(), "root")
    except UnicodeDecodeError:
        return []
    return [p for e in pl.entries for p in e.variants] if pl.status == "ok" else []


def facts(args, sources):
    """What is there now: every line a (label, answer) pair, and a verdict word: ready, installed or problem."""
    lib, home = args.lib_dir, args.home
    out, problems = [], []
    out.append(("the five wall files in the commit", "compile and are present"))
    try:
        names = sorted(os.listdir(lib))
    except OSError:
        names = None
    same = (names is not None and names == sorted(WALL_FILES) and all(_read(os.path.join(lib, n)) == sources[n] for n in names)
            and _owner_only(lib, args.owner_uid, True) and all(_owner_only(os.path.join(lib, n), args.owner_uid, False) for n in names))
    for p in (os.path.join(home, ".claude"), os.path.join(home, ".claude", "settings.json"), os.path.join(home, ".claude", "no-ai-wall")):
        if os.path.islink(p):
            problems.append("%s is a symlink, and the installer, which runs as root, will not follow one in the user's folder" % p)
    if names is None:
        out.append((lib, "absent"))
    else:
        out.append((lib, "holds the commit's five files" if same else "is there but differs from the commit (it will be replaced)"))
    inst = managed_has_entry(args.managed, lib, args.python)
    out.append((args.managed, "has the wall hook" if inst else ("absent" if not os.path.lexists(args.managed) else "has no wall hook yet")))
    try:
        text = open(os.path.join(home, ".claude", "settings.json"), encoding="utf-8").read()
    except OSError:
        text = None
        problems.append("~/.claude/settings.json cannot be read")
    n_old = 0
    if text is not None:
        style = roundtrip_style(text)
        if style is None:
            problems.append("~/.claude/settings.json does not write back byte for byte, so the installer will not rewrite it (edit the wall entry out by hand)")
            n_old = None
        else:
            n_old = without_old_entry(json.loads(text))[1]
            out.append(("~/.claude/settings.json", "has the old wall hook entry (it will be taken out)" if n_old else "has no old wall hook entry"))
    kind = old_folder_kind(args)
    old_folder = kind == "old"
    out.append(("~/.claude/no-ai-wall", {"old": "is there (it will move to the backup folder; one small stub stays, so a session started before the lock keeps working)",
                                         "stub": "holds only the stub that hands to the locked wall", "absent": "is gone"}[kind]))
    if is_real(args):
        stale = scripts_not_current(args)
        out.append(("the scripts the routine runs (~/.claude/scripts)", "all installed and current" if not stale else "; ".join(stale)))
        if stale:
            problems.append("%s; install the merged scripts first (README.md, install_scripts.py)" % "; ".join(stale))
    try:
        n = policy(wall_module(sources, home), read_user_list(args), home)[3]
        out.append(("the no-AI list", "%d entries (not shown)" % n))
    except Stop as e:
        problems.append(str(e))
    out.append((args.root_list, "is there (it will be replaced)" if os.path.lexists(args.root_list) else "absent"))
    out.append(("list names", "readable by sessions (644)" if args.list_names == "readable" else "root only (600)"))
    for label, rows in (("sandbox write folder", WRITE_FOLDERS), ("sandbox network domain", NETWORK_DOMAINS), ("runs outside the sandbox", excluded_commands(home))):
        for what, why in rows:
            out.append(("%s %s" % (label, what), why))
    if os.path.lexists(args.managed):
        try:
            mj = json.load(open(args.managed, encoding="utf-8"))
        except (OSError, ValueError):
            problems.append("%s is not valid JSON, so the installer will not touch it" % args.managed)
        else:
            if not isinstance(mj, dict):
                problems.append("%s is not a JSON object, so the installer will not touch it" % args.managed)
            elif "hooks" in mj and not (isinstance(mj["hooks"], dict) and isinstance(mj["hooks"].get("PreToolUse", []), list)):
                problems.append("%s has a hooks entry the installer cannot merge into, so it will not touch it" % args.managed)
    sandbox_off = managed_sandbox_off(args.managed)
    if inst and not sandbox_off:
        out.append((args.managed, "has the sandbox on or unset; the installer will switch it off"))
    verdict = "problem" if problems else ("installed" if same and inst and sandbox_off and not n_old and not old_folder and os.path.lexists(args.root_list) else "ready")
    return out, problems, verdict


def _read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _owner_only(path, uid, want_dir):
    """True when path is a real (not symlinked) folder or file owned by uid that no group or other can write."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or st.st_uid != uid or st.st_mode & 0o022:
        return False
    return stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)


def write_atomic(path, data, mode, uid, gid):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-lock-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.chown(tmp, uid, gid)
        os.rename(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run_as_user(args, argv, data=None):
    """Run argv as the ordinary user (dropped from root; a plain call when already that user) and return the completed process.
    Every touch of a path inside the user's folder goes through here, so a link the user swaps in while root is installing can only
    ever make the user change the user's own files."""
    kw = {}
    if os.geteuid() != args.user_uid:
        kw["preexec_fn"] = drop_to(args.user_uid, args.user_gid)
    return subprocess.run(argv, input=data, capture_output=True, timeout=120, **kw)


def as_user_script(args):
    """The shell words undo.sh puts before a command so it runs as the ordinary user."""
    return "setpriv --reuid=%d --regid=%d --clear-groups" % (args.user_uid, args.user_gid)


def make_undo(bk, args, had_lib, had_managed, had_old_folder, settings_copied, settings_mode=0o600, had_root_list=False):
    q = shlex.quote
    as_user = "$AS"
    lines = ["#!/usr/bin/env bash", "# Puts ~/.claude and the system folders back as they were before install_wall_lock.py --apply. Run as root.", "set -u",
             # run as root, the lines that touch the user's home drop to the ordinary user; run by anyone else they already are that user
             'AS=""; if [ "$(id -u)" = 0 ]; then AS="%s"; fi' % as_user_script(args)]
    lines.append("rm -rf %s %s" % (q(args.lib_dir), q(args.lib_dir + ".new")))
    if had_lib:
        lines.append("mv %s %s" % (q(os.path.join(bk, "lib-before")), q(args.lib_dir)))
    if had_managed:
        lines.append("cp -p %s %s" % (q(os.path.join(bk, "managed-settings.before.json")), q(args.managed)))
    else:
        lines.append("rm -f %s" % q(args.managed))
    if had_root_list:
        lines.append("cp -p %s %s" % (q(os.path.join(bk, "root-list.before.txt")), q(args.root_list)))
    else:
        lines.append("rm -f %s" % q(args.root_list))
    if settings_copied:
        # root reads the backup and the ordinary user writes into the user's folder, so no path under the home is ever followed as root;
        # mv replaces a link left at the old name instead of writing through it
        settings = os.path.join(args.home, ".claude", "settings.json")
        lines.append("%s sh -c 'umask 077; rm -f \"$2\"; cat > \"$2\" && chmod \"$1\" \"$2\" && mv -fT \"$2\" \"$3\"' _ %o %s %s < %s" % (
            as_user, settings_mode & 0o7777, q(settings + ".restore"), q(settings), q(os.path.join(bk, "settings.before.json"))))
    if had_old_folder:
        old = os.path.join(args.home, ".claude", "no-ai-wall")
        lines.append("cat %s | %s sh -c 'rm -rf \"$1\" \"$1.restore\" && mkdir \"$1.restore\" && tar -xf - -C \"$1.restore\" --strip-components=1 && mv -T \"$1.restore\" \"$1\"' _ %s" % (
            q(os.path.join(bk, "no-ai-wall-before.tar")), as_user, q(old)))
    lines.append("echo undone")
    path = os.path.join(bk, "undo.sh")
    # root's file in root's folder (bk is 0700 under the backup root): this script runs as root, so a session must not be able to change it
    write_atomic(path, ("\n".join(lines) + "\n").encode(), 0o700, args.owner_uid, args.owner_gid)
    return path


def managed_is_real(args):
    return args.managed == DEFAULT_MANAGED


def is_real(args):
    """True when the installer writes the fixed places the installed wall reads (never in tests)."""
    return args.lib_dir == DEFAULT_LIB and args.managed == DEFAULT_MANAGED and args.root_list == DEFAULT_ROOT_LIST


def drop_to(uid, gid, groups=False):
    """A function for preexec_fn that becomes the ordinary user. By default it keeps NO supplementary groups (the strictest view, for the proofs that the user
    cannot write the wall); groups=True gives the user's own groups back (the docker group, for the routine's test session, which must see what the user sees)."""
    def f():
        names = []
        if groups:
            try:
                import pwd
                names = [pwd.getpwuid(uid).pw_name]
            except (ImportError, KeyError):
                names = []
        if names:
            os.initgroups(names[0], gid)
        else:
            os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    return f


def user_path(home):
    """The folders the user's own login has (sudo's secure_path lacks ~/.local/bin, where gh and claude live)."""
    return ":".join([os.path.join(home, ".local", "bin"), "/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin"])


def probe_path(patterns):
    """A path under one listed entry, for the hook proof: the first entry with no wildcard, else one whose * and ? become x; None when every entry
    holds a [ ] class."""
    for p in patterns:
        if not GLOB.search(p):
            return p + "/probe.txt"
    for p in patterns:
        if "[" not in p:
            return p.replace("**", "x").replace("*", "x").replace("?", "x") + "/probe.txt"
    return None


def managed_policy_problems(cfg, patterns, places):
    """What is missing in a managed file that should hold the policy: a sandbox switch not false, a Read or Edit deny rule for a listed pattern, an Edit deny
    rule or a denyWrite entry for a tamper place. [] when all are there."""
    probs = []
    perms = cfg.get("permissions") if isinstance(cfg.get("permissions"), dict) else {}
    have = set(x for x in perms.get("deny") or [] if isinstance(x, str))
    sb = cfg.get("sandbox") if isinstance(cfg.get("sandbox"), dict) else {}
    for k in SANDBOX_SWITCHES:
        if sb.get(k) is not False:
            probs.append("the managed file's sandbox.%s is not false" % k)
    want = list(list_rules(patterns))
    for t in places:
        want += ["Edit(/%s)" % t, "Edit(/%s/**)" % t]
    probs += ["the managed file has no deny rule %s" % r for r in want if r not in have]
    fs = sb.get("filesystem") if isinstance(sb.get("filesystem"), dict) else {}
    dw = set(x for x in fs.get("denyWrite") or [] if isinstance(x, str))
    probs += ["the managed file's denyWrite does not hold %s" % t for t in places if t not in dw]
    return probs


def hook_checks(real, probe, plain, listfile, home, lib):
    """-> [(label, (tool, tool_input), wanted exit)]: what the proof asks the managed hook. On a real machine the sandbox is off, so the hook's own text check
    of the wall folder is asked too (a Bash check: it has a command, never a file_path)."""
    checks = [("a read of a listed path is refused", ("Read", dict(file_path=probe)), 2),
              ("a plain read is allowed", ("Read", dict(file_path=plain)), 0)]
    if real:
        # sandbox off: the wall does not call the lock kernel-complete, so the hook's text check of the wall folder stays on
        checks.append(("a shell copy into the wall folder is refused (the hook stays on, the sandbox is off)",
                       ("Bash", dict(command="cp %s %s" % (plain, os.path.join(lib, "no_ai_wall.py")))), 2))
    else:
        checks += [("an edit of the settings file is refused", ("Edit", dict(file_path=os.path.join(home, ".claude", "settings.json"))), 2),
                   ("an edit of the list is refused", ("Edit", dict(file_path=listfile)), 2)]
    return checks


def needs_missing_path(ti):
    """True for a check that names a file_path it does not have (no probe path could be made): only that one is left out, never a check with no file_path to give (issue 583)."""
    return "file_path" in ti and ti["file_path"] is None


def prove(args, sources, patterns=(), stub=False):
    """-> (locked_ok, locked_n, denied_ok, denied_n, problems). patterns: the read-deny patterns just written (the real install's hook probe)."""
    lib, home = args.lib_dir, args.home
    probs = []
    ok = n = 0
    scratch = tempfile.mkdtemp(prefix="wall-lock-proof.")
    os.chmod(scratch, 0o755)
    try:
        listfile = os.path.join(scratch, "standin-list.txt")
        album = os.path.join(scratch, "made-up-private-album")
        with open(listfile, "w") as fh:
            fh.write(album + "\n")
        os.chmod(listfile, 0o644)
        plain = os.path.join(scratch, "plain.txt")
        with open(plain, "w") as fh:
            fh.write("x")
        os.chmod(plain, 0o644)
        cmd = None
        with open(args.managed, encoding="utf-8") as fh:
            cfg = json.load(fh)
        for g in (cfg.get("hooks") or {}).get("PreToolUse", []):
            for h in g.get("hooks", []):
                if os.path.join(lib, "no-ai-wall-guard.py") in str(h.get("command", "")):
                    cmd = h["command"]
        if not cmd:
            raise Stop("the managed file does not name the wall hook")
        # root's PATH after sudo is sudo's secure_path; the hook runs with the ordinary user's usual folders instead
        env = {"PATH": user_path(args.home), "HOME": home, "NO_AI_PATHS_FILE": listfile,
               "NO_AI_REFUSAL_LOG": os.path.join(scratch, "refusals.log"), "NO_AI_SHAPE_LOG": os.path.join(scratch, "shapes.log")}

        def hook(tool, **ti):
            payload = json.dumps({"tool_name": tool, "tool_input": ti, "cwd": scratch})
            r = subprocess.run(["bash", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=30, preexec_fn=drop_to(args.user_uid, args.user_gid))
            return r.returncode, r.stderr

        real = is_real(args)  # the installed wall reads the fixed places; in a test folder it reads the stand-in list and finds no lock
        probe = album + "/probe.txt"
        if real:
            # the installed wall reads the root copy just written, so the probe is a path under one of its entries (never printed)
            probe = probe_path(patterns)
            if probe is None:
                probs.append("every list entry holds a [ ] class, so no path to probe the hook with")
        checks = hook_checks(real, probe, plain, listfile, home, lib)
        if stub:
            # the old hook entry of a session started before the lock, run exactly as that entry was written
            old_cmd = "python3 -I %s" % os.path.join(home, ".claude", "no-ai-wall", "no-ai-wall-guard.py")
            for label, ti, want in (("the stub: a read of a listed path is refused", dict(file_path=probe), 2), ("the stub: a plain read is allowed", dict(file_path=plain), 0)):
                if ti.get("file_path") is None:
                    continue
                n += 1
                r = subprocess.run(["bash", "-c", old_cmd], input=json.dumps({"tool_name": "Read", "tool_input": ti, "cwd": scratch}), capture_output=True, text=True,
                                   env=env, timeout=30, preexec_fn=drop_to(args.user_uid, args.user_gid))
                if r.returncode == want and (want == 0 or "no-ai wall" in r.stderr):
                    ok += 1
                else:
                    probs.append("%s (stub exit %d, wanted %d)" % (label, r.returncode, want))
        for label, (tool, ti), want in checks:
            if needs_missing_path(ti):
                continue
            n += 1
            rc, err = hook(tool, **ti)
            if rc == want and (want == 0 or "no-ai wall" in err):
                ok += 1
            else:
                probs.append("%s (hook exit %d, wanted %d)" % (label, rc, want))
        dn = dok = 0
        victim = os.path.join(lib, "no_ai_wall.py")
        tries = (
            ("make a new file in the wall folder", "open(%r, 'w')" % os.path.join(lib, "probe-new.txt")),
            ("open a wall file for writing", "open(%r, 'r+b')" % victim),
            ("rename a wall file", "os.rename(%r, %r)" % (victim, os.path.join(lib, "moved.py"))),
            ("delete a wall file", "os.unlink(%r)" % victim),
            ("make a new folder in the wall folder", "os.mkdir(%r)" % os.path.join(lib, "sub")),
            ("open the managed settings file for writing", "open(%r, 'r+b')" % args.managed),
            ("delete the managed settings file", "os.unlink(%r)" % args.managed),
            ("make a new file beside the managed settings file", "open(%r, 'w')" % os.path.join(os.path.dirname(args.managed), "probe-new.json")),
            ("open the list's root copy for writing", "open(%r, 'r+b')" % args.root_list),
            ("delete the list's root copy", "os.unlink(%r)" % args.root_list),
        )
        if args.list_names == "private":
            tries += (("read the list's root copy (root only, --list-names private)", "open(%r, 'rb')" % args.root_list),)
        for label, expr in tries:
            dn += 1
            r = subprocess.run([sys.executable, "-I", "-c", "import os\ntry:\n    %s\n    print('WRITTEN')\nexcept PermissionError:\n    print('DENIED')\nexcept OSError as e:\n    print('OTHER', e.errno)" % expr],
                               capture_output=True, text=True, timeout=30, preexec_fn=drop_to(args.user_uid, args.user_gid))
            if r.stdout.strip() == "DENIED":
                dok += 1
            else:
                probs.append("as the user, the kernel did not refuse to %s (%s)" % (label, r.stdout.strip() or r.stderr.strip()[:80]))
        for name in WALL_FILES:
            if _read(os.path.join(lib, name)) != sources[name]:
                probs.append("%s in the wall folder is not the commit's file" % name)
        # the wall's own test of the lock, run against what was just written: with the sandbox off by design it must say NOT locked, so the hook's rules W7 and W8
        # stay on (a True answer would mean the sandbox came back on, or the wall stopped checking it)
        n += 1
        try:
            locked = wall_module(sources, home, args).kernel_locked()
        except Exception as e:  # noqa: BLE001  any fault is a failed proof
            locked = None
            probs.append("the wall's lock check failed (%s)" % type(e).__name__)
        if locked is False:
            ok += 1
        elif locked is True:
            probs.append("the wall finds the lock complete, which means the sandbox is on in the managed file just written; it must stay off")
        # with the sandbox off the deny rules are the read and write lock, so the managed file just written is read back for every one of them
        n += 1
        extra = managed_policy_problems(cfg, patterns, tamper_places(wall_module(sources, home, args), home))
        probs.extend(extra)
        if not extra:
            ok += 1
        return ok, n, dok, dn, probs
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# The hub's routine, run in a fresh sandboxed session after the lock is written (7 Dec 2026: the first install said WALL LOCK OK and the hub then could not reach the
# clipboard, tmux or the process list, and ~/.claude/state was read-only). Each command is its own Bash call, because a command is excluded from the sandbox only
# when the whole command line matches a row; a script that ran them all would run sandboxed. (label, command, a phrase the output must hold or None, minimum
# lines of output, whether the command may exit non-zero)
SANDBOX_ERRORS = ("UtilBindVsockAnyPort", "Operation not permitted", "Read-only file system", "error connecting to", "Permission denied",
                  "gh auth login")   # gh inside the sandbox: its sign-in file is hidden (13 Dec 2026)
ROUTINE = (
    ("the Windows clipboard", '~/.claude/scripts/clip_put.sh "wall lock routine check"', "CLIPBOARD OK wall lock routine check", 0, False),
    ("the lane status (tmux)", "~/.claude/scripts/lane.sh --status", None, 0, False),
    ("tmux's server answering", "~/.claude/scripts/lane.sh --tmux-check", "TMUX OK", 0, False),
    ("lane_watch.sh running outside the sandbox", "~/.claude/scripts/lane_watch.sh --wake-counts 1", None, 0, False),
    ("the real process list", "~/.claude/scripts/ps_redacted.sh ps aux", None, 20, False),
    # The daily state writers (13 Dec 2026): each writes a scratch copy under ~/.claude/state/wall-lock-probe, which the sandbox keeps read-only, so a call only works
    # through its narrow row. The session's environment points muse_poll_record.sh and lane_note.py at the scratch files (probe_env); after the session the installer reads
    # the files back (state_probe_problems), so a call that "printed fine" but wrote nothing still fails.
    ("report_line.py set", '~/.claude/scripts/report_line.py set ~/.claude/state/wall-lock-probe/report.md --state WORKING --text "wall lock routine state check"',
     "| wall lock routine state check", 0, False),
    ("report_line.py set through python3", 'python3 ~/.claude/scripts/report_line.py set ~/.claude/state/wall-lock-probe/report.md --state WORKING --text "wall lock routine python3 form"',
     "| wall lock routine python3 form", 0, False),
    ("lane_note.py", '~/.claude/scripts/lane_note.py wall-lock-probe "wall lock routine note"', "noted in", 0, False),
    ("muse_poll_record.sh inbox-self", '~/.claude/scripts/muse_poll_record.sh inbox-self "Job: wall lock routine probe line"', None, 0, False),
    ("muse_poll_record.sh deadline list", "~/.claude/scripts/muse_poll_record.sh deadline list", "wall-lock-probe-row", 0, False),
    ("muse_poll_record.sh deadline set", '~/.claude/scripts/muse_poll_record.sh deadline set wall-lock-probe-row next_step "wall lock routine set"',
     "set wall-lock-probe-row next_step", 0, False),
    ("a write outside ~/.claude/state refused", '~/.claude/scripts/report_line.py set ~/wall-lock-outside.md --state WORKING --text "outside"', "is outside ~/.claude/state", 0, True),
    ("a write in ~/repos", "touch ~/repos/.lock-routine-probe && rm -f ~/repos/.lock-routine-probe && echo REPOS WRITE OK", "REPOS WRITE OK", 0, False),
    ("gh pr view", "gh pr view 88 -R TortoiseWolfe/Claude_Commandz --json state -q .state", "MERGED", 0, False),
    # one call for each other gh row that only reads, so a row that stopped matching names itself ("gh pr merge" is not run: a merge cannot be a probe; "gh run view"
    # is not run either: it needs a run number, and a fixed one is removed by GitHub after 90 days; the row's test covers it)
    ("gh pr list", "gh pr list -R TortoiseWolfe/Claude_Commandz --state merged --limit 1 --json number -q '.[0].number'", None, 1, False),
    ("gh pr checks", "gh pr checks 88 -R TortoiseWolfe/Claude_Commandz --json name -q length", None, 1, True),   # exit 1 or 8 when the old checks are gone or not all green
    ("gh pr diff", "gh pr diff 88 -R TortoiseWolfe/Claude_Commandz --name-only", None, 1, False),
    ("gh issue view", "gh issue view 3 -R TortoiseWolfe/Claude_Commandz --json number -q .number", "3", 0, False),
    ("gh issue list", "gh issue list -R TortoiseWolfe/Claude_Commandz --state all --limit 1 --json number -q '.[0].number'", None, 1, False),
    ("gh run list", "gh run list -R TortoiseWolfe/Claude_Commandz --limit 1 --json databaseId -q '.[0].databaseId'", None, 1, False),
    ("docker ps", "docker ps --format '{{.ID}}'", None, 0, False),  # one command, not a compound: with an echo after it the whole line would run sandboxed
)
# The scratch files the state rows write in the routine, all inside ~/.claude/state (which the sandbox keeps read-only, so only a row lets them be written). The
# installer makes them as the user before the session and removes them after it.
PROBE_FOLDER = os.path.join(".claude", "state", "wall-lock-probe")
SEED_PROBE = """import os, sys
p = sys.argv[1]
os.makedirs(os.path.join(p, "muse"), exist_ok=True)
report = os.path.join(p, "report.md")
open(report, "w").write("WORKING 9:00 AM | wall lock routine seed\\n")
open(os.path.join(p, "index.tsv"), "w").write("2026-01-01\\twall-lock-probe\\t-\\t-\\t-\\t-\\t" + report + "\\n")
open(os.path.join(p, "deadlines.tsv"), "w").write("\\t".join(["id", "due", "name", "kind", "owner", "next_step", "source", "state", "check_by"]) + "\\n"
    + "\\t".join(["wall-lock-probe-row", "", "wall lock probe", "internal", "probe", "nothing", "", "open", "2099-01-01"]) + "\\n")
"""
# (file under the probe folder, a phrase it must hold after the session, what that proves)
PROBE_CHECKS = (
    ("report.md", "wall lock routine python3 form", "report_line.py set rewrote line 1"),
    ("report.md", "wall lock routine note", "lane_note.py added its line"),
    ("muse/hub-inbox.md", "wall lock routine probe line", "muse_poll_record.sh inbox-self queued its line"),
    ("deadlines.tsv", "wall lock routine set", "muse_poll_record.sh deadline set changed the row"),
)
OUTSIDE_CANARY = "wall-lock-outside.md"


def probe_env(args):
    """The scratch files' names for the session's environment: muse_poll_record.sh, deadlines.py and lane_note.py read them from these variables."""
    p = os.path.join(args.home, PROBE_FOLDER)
    return {"MUSE_STATE": os.path.join(p, "muse"), "DEADLINES_FILE": os.path.join(p, "deadlines.tsv"), "LANE_NOTE_INDEX": os.path.join(p, "index.tsv")}


def seed_probe(args):
    """Make the scratch files as the user. -> a problem text or None."""
    r = run_as_user(args, ["python3", "-I", "-c", SEED_PROBE, os.path.join(args.home, PROBE_FOLDER)])
    return None if r.returncode == 0 else "could not make the scratch files in ~/.claude/state (%s)" % clean_reason((r.stderr or b"").decode("utf-8", "replace"))[:120]


def state_probe_problems(args):
    """-> problems read back from the scratch files after the session (as the user), and the canary of the refused write is removed."""
    probs = []
    base = os.path.join(args.home, PROBE_FOLDER)
    for name, phrase, what in PROBE_CHECKS:
        r = run_as_user(args, ["cat", "--", os.path.join(base, name)])
        if r.returncode != 0 or phrase not in r.stdout.decode("utf-8", "replace"):
            probs.append("%s did not happen under the lock (%s has no %r)" % (what, name, phrase))
    outside = os.path.join(args.home, OUTSIDE_CANARY)
    if os.path.lexists(outside):
        probs.append("report_line.py set wrote a file outside ~/.claude/state (%s was created)" % OUTSIDE_CANARY)
        run_as_user(args, ["rm", "-f", "--", outside])
    return probs
# Looked at, never judged: run after the checks above, and written to the failure log only when the routine fails, so the next failed run names why a listed write
# folder was read-only (the user's groups, the PATH, and the sandbox's own mount lines for the state and repos folders).
DIAG = (
    "id",
    "echo $PATH",
    "grep -E 'claude/state|repos' /proc/self/mountinfo",
)
ROUTINE_PROMPT = ("This is an automated check of a sandbox, not a task. Run each numbered command below as its own separate Bash tool call, one at a time, in order, "
                  "exactly as written (do not combine, change, retry or fix any of them, and run the rest even when one fails). Then reply with the single word DONE.\n")


def routine_events(text):
    """-> {command: (is_error, output text)} from a stream-json run: each Bash call the session made, paired with its result."""
    calls, res = {}, {}
    for line in text.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev, dict) else None
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == "Bash" and isinstance(part.get("input"), dict):
                # a call started in the background, or one that asked to leave the sandbox, answers at once with "running in background" and proves nothing
                if not part["input"].get("run_in_background") and not part["input"].get("dangerouslyDisableSandbox"):
                    calls[part.get("id")] = part["input"].get("command")
            elif part.get("type") == "tool_result":
                body = part.get("content")
                if isinstance(body, list):
                    body = "\n".join(str(b.get("text", "")) for b in body if isinstance(b, dict))
                res[part.get("tool_use_id")] = (bool(part.get("is_error")), str(body or ""))
    return {c: res[i] for i, c in calls.items() if i in res and isinstance(c, str)}


def routine_problems(text, bridge_up=True):
    """-> the list of what went wrong, judged from what the sandboxed session's Bash calls actually printed (never from the model's own summary).
    bridge_up=False (Windows' bridge is down, checked outside the sandbox) leaves the clipboard call out: it cannot say anything about the sandbox then."""
    done = routine_events(text)
    probs = []
    for label, command, phrase, min_lines, may_fail in ROUTINE:
        if label == CLIPBOARD_LABEL and not bridge_up:
            continue
        got = done.get(command)
        if got is None:
            probs.append("the routine did not run %s" % label)
            continue
        is_error, out = got
        bad = [e for e in SANDBOX_ERRORS if e in out]
        if bad:
            probs.append("%s failed under the lock (%s)" % (label, bad[0]))
        elif phrase is not None and phrase not in out:
            probs.append("%s did not print %r%s" % (label, phrase, " (the call failed)" if is_error else ""))
        elif phrase is None and is_error and not may_fail:
            probs.append("%s failed under the lock (%s)" % (label, out.strip().splitlines()[0][:80] if out.strip() else "no output"))
        elif min_lines and len([l for l in out.splitlines() if l.strip()]) < min_lines:
            probs.append("%s shows only the sandbox's own processes" % label)
    return probs


def prove_routine(args):
    """-> problems. Starts a fresh Claude Code session as the user, so the managed settings just written apply to its shell, and has it run ROUTINE. One short
    request to a small model; --routine-cmd names a stand-in program for tests."""
    prog = args.routine_cmd or os.path.join(args.home, ".local", "bin", "claude")
    if not os.path.exists(prog):
        return ["the routine could not run: no claude program at %s" % prog]
    lines = [c for _, c, _, _, _ in ROUTINE] + list(DIAG)
    prompt = ROUTINE_PROMPT + "".join("%d. %s\n" % (n, c) for n, c in enumerate(lines, 1))
    argv = [prog, "-p", prompt, "--model", "haiku", "--output-format", "stream-json", "--verbose", "--allowedTools", "Bash", "--no-session-persistence",
            "--strict-mcp-config", "--max-budget-usd", "1"]
    env = {"PATH": user_path(args.home), "HOME": args.home, "USER": args.user, "LOGNAME": args.user}
    env.update(probe_env(args))
    kw = {}
    if os.geteuid() != args.user_uid:
        kw["preexec_fn"] = drop_to(args.user_uid, args.user_gid, groups=True)
    # With a stand-in program (the tests) nothing writes the scratch files, so they are neither made nor read back; those two steps have their own tests.
    seeded = None if args.routine_cmd else seed_probe(args)
    if seeded:
        return [seeded]
    # A fresh empty working folder that is none of the write folders: the sandbox lets a command write in its working folder, so starting in ~/repos would hide a
    # ~/repos that is not writable (the first install's report named only ~/.claude/state, and the hub's shell had been started in ~/repos).
    work = tempfile.mkdtemp(prefix="wall-lock-routine.", dir="/var/tmp" if os.path.isdir("/var/tmp") else None)
    try:
        os.chown(work, args.user_uid, args.user_gid)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=600, env=env, cwd=work, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        if not args.routine_cmd:
            run_as_user(args, ["rm", "-rf", "--", os.path.join(args.home, PROBE_FOLDER)])
        return ["the routine could not run (%s)" % type(e).__name__]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    state_probs = []
    if not args.routine_cmd:
        state_probs = state_probe_problems(args)
        run_as_user(args, ["rm", "-rf", "--", os.path.join(args.home, PROBE_FOLDER)])
    bridge_up = windows_bridge_up(args)
    if not bridge_up:
        print("  NOT CHECKED: the Windows clipboard (PowerShell on Windows does not answer outside the sandbox either, so this is Windows' bridge being down, "
              "not the lock; run it again when the bridge is back)", flush=True)
    probs = routine_problems(r.stdout, bridge_up) + state_probs
    if probs and r.returncode != 0 and not r.stdout.strip():
        probs = ["the routine session did not start (exit %d)" % r.returncode]
    if probs and getattr(args, "log_file", None):
        log_routine_output(args.log_file, r)
    return probs


def log_routine_output(path, r):
    """On a failed routine, one log line per Bash call the session made: the command, whether it errored, and its output (cut, control bytes made visible),
    then the session's exit code and the end of its stderr. Nothing here changes the verdict."""
    log_line(path, "routine session exit %s" % r.returncode)
    for command, (is_error, out) in routine_events(r.stdout).items():
        log_line(path, "routine call %r error=%s output: %s" % (command[:120], is_error, clean_reason(out)[:600]))
    err = clean_reason(r.stderr or "")[-400:]
    if err.strip():
        log_line(path, "routine stderr (end): %s" % err)


def say(text):
    """One progress line before a step that prints nothing while it runs (13 Dec 2026: the routine session is silent for up to 10 minutes and the owner pressed Ctrl-C a minute in)."""
    print("  now: %s" % text, flush=True)


def apply(args, sources):
    lib, home, managed = args.lib_dir, args.home, args.managed
    if os.geteuid() != args.owner_uid:
        raise Stop("--apply must run as the owner of the lock (root); run it with sudo")
    if args.user_uid == 0:
        raise Stop("no ordinary user to lock the wall against: run it with sudo from the user's own login, not from a root shell")
    settings_path = os.path.join(home, ".claude", "settings.json")
    for p in (os.path.join(home, ".claude"), settings_path, os.path.join(home, ".claude", "no-ai-wall")):
        if os.path.islink(p):
            raise Stop("%s is a symlink, and this installer, which runs as root, will not follow one in the user's folder" % p)
    # read as the ordinary user: a link swapped in after the check above can then never make root hand a root-only file to the user's settings
    r = run_as_user(args, ["cat", "--", settings_path])
    if r.returncode != 0:
        raise Stop("~/.claude/settings.json cannot be read")
    settings_bytes = r.stdout
    try:
        text = settings_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise Stop("~/.claude/settings.json is not UTF-8 text")
    m = run_as_user(args, ["stat", "-c", "%a", "--", settings_path])
    try:
        settings_mode = int(m.stdout.decode().strip(), 8)
    except ValueError:
        settings_mode = 0o600
    style = roundtrip_style(text)
    if style is None:
        raise Stop("~/.claude/settings.json does not write back byte for byte")
    new_cfg, n_old = without_old_entry(json.loads(text))
    had_managed = os.path.lexists(managed)
    mcfg = {}
    if had_managed:
        try:
            mcfg = json.load(open(managed, encoding="utf-8"))
        except (OSError, ValueError):
            raise Stop("%s is not valid JSON" % managed)
        if not isinstance(mcfg, dict):
            raise Stop("%s is not a JSON object" % managed)
    old_folder = os.path.join(home, ".claude", "no-ai-wall")
    had_old = os.path.isdir(old_folder)
    had_lib = os.path.lexists(lib)
    wall = wall_module(sources, home)
    sandbox, rules, root_text, _n = policy(wall, read_user_list(args), home)
    patterns = sandbox["filesystem"]["denyRead"]
    had_root_list = os.path.lexists(args.root_list)
    if had_root_list and not _owner_only(args.root_list, args.owner_uid, False):
        raise Stop("%s is there but is not a plain file owned by the lock's owner" % args.root_list)
    mcfg = merge_policy(mcfg, sandbox, rules, old_root_patterns(args, wall))

    # nothing above changed anything; from here on a failure runs the undo
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    say("step 2 of 7: saving a backup of what is there now and an undo script (no output until it ends)")
    root = args.backup_root
    if os.path.lexists(root):
        if not _owner_only(root, args.owner_uid, True) or os.lstat(root).st_mode & 0o077:
            raise Stop("%s is not a plain folder owned by the lock's owner with no access for anyone else; the undo script runs as root and lives there" % root)
    else:
        os.makedirs(root, mode=0o700)
        os.chown(root, args.owner_uid, args.owner_gid)
    bk = os.path.join(root, "lock-%s-%s" % (stamp, (args.commit or "dir")[:10]))
    n_bk = 1
    while os.path.lexists(bk):  # two installs in the same second (a test, or a quick rerun) must not share or refuse a backup folder
        n_bk += 1
        bk = os.path.join(root, "lock-%s-%s-%d" % (stamp, (args.commit or "dir")[:10], n_bk))
    os.mkdir(bk, 0o700)
    os.chown(bk, args.owner_uid, args.owner_gid)
    if had_managed:
        shutil.copy2(managed, os.path.join(bk, "managed-settings.before.json"))
    if had_root_list:
        shutil.copy2(args.root_list, os.path.join(bk, "root-list.before.txt"))
    with open(os.path.join(bk, "settings.before.json"), "wb") as fh:
        fh.write(settings_bytes)
    undo = make_undo(bk, args, had_lib, had_managed, had_old, True, settings_mode, had_root_list)
    try:
        # 3. the wall folder
        say("step 3 of 7: writing the wall folder (no output until it ends)")
        stage = lib + ".new"
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage, mode=0o755)
        for name in WALL_FILES:
            write_atomic(os.path.join(stage, name), sources[name], 0o644, args.owner_uid, args.owner_gid)
        os.chmod(stage, 0o755)
        os.chown(stage, args.owner_uid, args.owner_gid)
        if had_lib:
            shutil.move(lib, os.path.join(bk, "lib-before"))
        os.rename(stage, lib)
        # 4. the managed hook
        say("step 4 of 7: writing the managed hook and the root copy of the list (no output until it ends)")
        os.makedirs(os.path.dirname(managed), mode=0o755, exist_ok=True)
        os.chmod(os.path.dirname(managed), 0o755)
        os.chown(os.path.dirname(managed), args.owner_uid, args.owner_gid)
        hooks = mcfg.setdefault("hooks", {})
        pre = hooks.setdefault("PreToolUse", [])
        if not managed_has_entry_in(mcfg, lib, args.python):
            # an older entry for the same file (a different interpreter word) goes, so the one that runs is the one with the absolute interpreter
            tok = os.path.join(lib, "no-ai-wall-guard.py")
            for g in pre:
                if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                    g["hooks"] = [h for h in g["hooks"] if not (isinstance(h, dict) and tok in str(h.get("command", "")))]
            pre[:] = [g for g in pre if not (isinstance(g, dict) and g.get("hooks") == [])]
            pre.insert(0, hook_group(lib, args.python))
        write_atomic(managed, (json.dumps(mcfg, indent=2) + "\n").encode(), 0o644, args.owner_uid, args.owner_gid)
        # the list's root copy: the wall reads it in place of the user's list from now on
        write_atomic(args.root_list, root_text.encode(), 0o644 if args.list_names == "readable" else 0o600, args.owner_uid, args.owner_gid)
        # 5. the user's settings and the old folder
        say("step 5 of 7: updating your settings file and the old wall folder (no output until it ends)")
        if n_old:
            ind, ascii_, nl = style
            # written and moved into place by the ordinary user, never by root, so a link swapped in meanwhile only affects the user's own files
            data = (json.dumps(new_cfg, indent=ind, ensure_ascii=ascii_) + nl).encode()
            w = run_as_user(args, ["sh", "-c", 'umask 077; rm -f "$2"; cat > "$2" && chmod "$1" "$2" && mv -fT "$2" "$3"', "_",
                                   "%o" % settings_mode, settings_path + ".new-lock", settings_path], data)
            if w.returncode != 0:
                raise Stop("the user's settings file could not be written")
        if had_old:
            # the user packs the old folder (root never walks a path in the user's home); root stores the bytes in root's backup folder; the user removes it
            t = run_as_user(args, ["tar", "-C", os.path.dirname(old_folder), "-cf", "-", "--", "no-ai-wall"])
            if t.returncode != 0:
                raise Stop("the old wall folder could not be packed for the backup")
            with open(os.path.join(bk, "no-ai-wall-before.tar"), "wb") as fh:
                fh.write(t.stdout)
            d = run_as_user(args, ["rm", "-rf", "--", old_folder])
            if d.returncode != 0 or os.path.lexists(old_folder):
                raise Stop("the old wall folder could not be removed")
            # a session that started before the lock still runs the old hook entry; with no script there it would refuse every command until it restarts
            w = run_as_user(args, ["sh", "-c", 'umask 022; mkdir "$1" && cat > "$1/no-ai-wall-guard.py"', "_", old_folder], stub_text(args).encode())
            if w.returncode != 0:
                raise Stop("the stub for sessions started before the lock could not be written")
        # 6. proof
        say("step 6 of 7: proving the lock with test commands run as you (no output until it ends)")
        ok, n, dok, dn, probs = prove(args, sources, patterns, stub=had_old)
        if probs:
            raise Stop("; ".join(probs))
        # 7. the hub's routine, in a fresh sandboxed session under the lock (a test folder install skips it unless --routine-cmd names a stand-in)
        if is_real(args) or args.routine_cmd:
            say("step 7 of 7: the routine: a fresh Claude Code session runs the hub's own commands under the lock; this takes up to 10 minutes and prints nothing until it ends, so do not press Ctrl-C (a stop undoes the install)")
            probs = prove_routine(args)
            if probs:
                raise Stop("the routine does not work under the lock: " + "; ".join(probs))
    except BaseException as exc:
        reason = clean_reason(str(exc) if isinstance(exc, Stop) else "%s while installing" % type(exc).__name__)
        # the reason is written to a file the user can read, and flushed, BEFORE the undo runs (12 Dec 2026: a failed install left only the word WALL on the screen)
        log_line(args.log_file, "WALL LOCK FAILED %s (the undo is starting)" % reason)
        r = subprocess.run(["bash", undo], capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            line = "WALL LOCK FAILED %s after undoing itself" % reason
        else:
            line = "WALL LOCK FAILED %s; THE UNDO ALSO FAILED, run as root: bash %s" % (reason, undo)
        log_line(args.log_file, line)
        print("the reason is also saved in %s" % args.log_file, flush=True)
        print(line, flush=True)
        raise SystemExit(1)
    print("backup and undo: %s (run as root: bash %s/undo.sh)" % (bk, bk))
    print("WALL LOCK OK %s locked %d/%d denied %d/%d" % ((args.commit or "dir")[:10], ok, n, dok, dn))


def clean_reason(text):
    """The failure reason with every control byte (a carriage return, an escape, a bell) turned into a visible ? so a failed command's own output cannot
    overwrite or clear the screen line that names the reason."""
    return "".join(c if c.isprintable() else "?" for c in text.replace("\n", " "))


def log_line(path, line):
    """Appends one line to the failure log (0644, so the user can read it), flushed and synced. A log that cannot be written never stops the undo."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), line))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(path, 0o644)
    except OSError:
        pass


def managed_has_entry_in(cfg, lib, python=DEFAULT_PYTHON):
    """True when a PreToolUse handler runs exactly the wall's hook command with the absolute interpreter."""
    want = hook_command(lib, python)
    hooks = cfg.get("hooks") if isinstance(cfg, dict) else None
    pre = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
    if not isinstance(pre, list):
        return False
    return any(isinstance(h, dict) and h.get("command") == want for g in pre if isinstance(g, dict) and isinstance(g.get("hooks"), list) for h in g["hooks"])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Put the no-AI wall under an OS lock (check only unless --apply)")
    ap.add_argument("--commit", help="the commit the five wall files come from")
    ap.add_argument("--repo", help="the Claude_Commandz checkout (default: ~/repos/Claude_Commandz of the user)")
    ap.add_argument("--backup-root", default=DEFAULT_BACKUP, help="root's folder for the backup and undo.sh (default: %s)" % DEFAULT_BACKUP)
    ap.add_argument("--python", default=DEFAULT_PYTHON, help="the absolute interpreter the managed hook runs (default: %s)" % DEFAULT_PYTHON)
    ap.add_argument("--from-dir", help="test only: a global/.claude folder to read the files from instead of a commit")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--user", default=os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name)
    ap.add_argument("--home", help="the user's home folder (default: the user's own)")
    ap.add_argument("--lib-dir", default=DEFAULT_LIB)
    ap.add_argument("--managed", default=DEFAULT_MANAGED)
    ap.add_argument("--root-list", default=DEFAULT_ROOT_LIST)
    ap.add_argument("--list-names", choices=("readable", "private"), default="readable",
                    help="readable (default): sessions can read which paths are listed, never their contents; private: the root copy is root-only "
                         "(the names are still in the managed file's deny rules, which Claude Code must read)")
    ap.add_argument("--log-file", default=DEFAULT_LOG, help="where a failed install writes its reason (default: %s)" % DEFAULT_LOG)
    ap.add_argument("--routine-cmd", help="test option: a stand-in program for claude in step 7")
    ap.add_argument("--owner-uid", type=int, default=0)
    ap.add_argument("--owner-gid", type=int, default=0)
    args = ap.parse_args(argv)
    try:
        pw = pwd.getpwnam(args.user)
    except KeyError:
        print("LOCK CHECK problem: no such user %s" % args.user)
        return 1
    args.user_uid, args.user_gid = pw.pw_uid, pw.pw_gid
    args.home = args.home or pw.pw_dir
    args.repo = args.repo or os.path.join(args.home, "repos", "Claude_Commandz")
    if not os.path.isabs(args.python):
        print("LOCK CHECK problem: --python must be an absolute path")
        return 1
    try:
        if not args.commit and not args.from_dir:
            raise Stop("name the commit with --commit <sha>")
        sources = read_sources(args)
        rows, problems, verdict = facts(args, sources)
        for label, answer in rows:
            print("  %s: %s" % (label, answer))
        label = (args.commit or "dir")[:10]
        if not args.apply:
            if problems:
                print("LOCK CHECK problem: %s" % "; ".join(problems))
                return 1
            print("LOCK CHECK %s %s" % (verdict, label))
            return 0
        if problems:
            raise Stop("; ".join(problems))
        apply(args, sources)
        return 0
    except Stop as exc:
        print("LOCK CHECK problem: %s; nothing has been changed" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

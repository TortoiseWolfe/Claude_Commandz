#!/usr/bin/env python3
"""install_pinned.py: one command that brings the secret guard, the no-AI wall, lane_merge.py and the lane board scripts to ONE pinned commit.

Use when: a person must put several merged guard and fleet files live at once from a named commit, safely (terms test, corpus, backup, undo, proof), and the main checkout is on another branch.

A person runs this in their own terminal, never a model session. Everything comes out of git objects at the commit you name; the working
tree of ~/repos/Claude_Commandz is never read, so it does not matter which branch that checkout is on, and it is never pulled or changed
(the fetch below only adds objects):

    git -C ~/repos/Claude_Commandz fetch -q origin && python3 -I <(git -C ~/repos/Claude_Commandz show COMMIT:global/.claude/scripts/install_pinned.py) COMMIT

COMMIT must contain this file and be on origin/main. Add --dry-run to stop after the checks (nothing is changed, nothing is backed up).

In order (it stops at the first problem, and until step 4 nothing has been changed):
  1. the commit is on origin/main; every file below exists at it; each is exported from git into a scratch folder.
  2. the by-key terms test (history-swap rule, 22 Nov 2026): for every file about to go live, each value in ~/.config/afa/public-repo-terms.json is
     counted in the new copy and in the running copy; a new copy that holds MORE of any value than the running one, and any value in a file with no
     running copy, stops the install. The "@example.com" address style the history scrub left is counted the same way. Values are never printed,
     only their keys.
  3. the guard corpus (guard_corpus_check.py) runs on the commit's own guard files: CORPUS PASS or stop.
  4. one backup of every live file it will replace (the hooks and the scripts), into ~/.claude/state/pinned-install-backups/<date>-<commit>/ with
     an undo.sh, written before the first copy. The wall's installer keeps its own backup and undo.sh as well.
  5. the no-AI wall: the commit's own global/.claude/no-ai-wall/install.sh, run with that commit; its last line must be WALL OK.
     Under the OS lock (install_wall_lock.py: the wall's five files in /usr/local/lib/afa-wall) that installer refuses, so this command instead reads
     the locked folder, no sudo, and compares it with the commit's five files BEFORE any change (the check runs right after step 1): the same files pass
     and the install goes on; different, missing or extra files stop with nothing changed and print the one sudo line that updates the lock.
  6. the secret guard's two hook files, secret_resolve.py first, then secret-guard.py, into ~/.claude/hooks/. A live copy that equals no version
     in the commit's history is UNMATCHED (the 7 Dec 2026 history swap rewrote every old version, so this is expected, not a local edit):
     it is listed with how many of its lines the new copy lacks, backed up in step 4, and replaced anyway.
  7. the scripts (lane_merge.py, the lane board files, lane_brief.py, lane.sh, the corpus helpers) through the commit's own install_scripts.py
     --only, with --ref set to the commit; a script it leaves as DRIFT (the same unmatched case) is copied by this program,
     atomically, keeping its mode. If it fails, the hooks and scripts go back from the backup of step 4 (the wall has its own undo.sh).
  8. proof: every installed file is compared byte for byte with the commit's copy.
The last line is one of:
  PINNED INSTALL OK <commit> files <n> unmatched <n>
  PINNED INSTALL FAILED <reason> (and what was put back)
Undo: bash <the backup folder>/undo.sh   (the wall: bash ~/.claude/state/no-ai-wall-backups/<date>-<commit>/undo.sh)

--hooks-only (issue 357): only the hook files (default secret_resolve.py and secret-guard.py), nothing else: no wall check or install, no scripts.
Steps 1 to 4 and 6 run as above; step 6 is refused first when a live hook equals no version in the commit's history (DRIFT, a hand edit or a pre-swap copy):
nothing is changed, unless --accept-unmatched is given (the copy is backed up, then replaced). Step 8 prints the sha256 of each live hook that equals the commit's blob (the same value as the blob's);
a hook that does not equal it prints MISMATCH and is put back from the backup and the run fails. One person-run line, for example the secret guard at a merged commit:
    git -C ~/repos/Claude_Commandz fetch -q origin && python3 -I <(git -C ~/repos/Claude_Commandz show COMMIT:global/.claude/scripts/install_pinned.py) COMMIT --hooks-only --hooks secret-guard.py

Options: --repo DIR (default ~/repos/Claude_Commandz), --home DIR (default ~/.claude), --dry-run, --yes (skip the question),
--terms FILE, --hooks NAME... (the hook files to install; a plain file name each, see below) and --scripts NAME... (tests only: replaces the built-in script list;
refused, exit 2, together with --hooks-only, which installs no scripts).
A --hooks or --scripts name must be a plain file name: not absolute, no "/", no "..". The live hooks folder and each live hook file must not be a symlink.
Every one of these is refused (exit 2, nothing changed, no backup) before git is asked for anything.
Exit codes: 0 done, 1 a step failed, 2 could not run (nothing changed), 3 not confirmed (nothing changed).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NoReturn

TREE = "global/.claude"
HOOKS = ["secret_resolve.py", "secret-guard.py"]  # module first: secret-guard.py imports it from its own folder
SCRIPTS = [
    "lane_merge.py", "lane.sh", "lane_brief.py",
    "lane_board.py", "lane_board_about.py", "lane_board_next.py", "lane_board_task.py",
    "coop_local_buffer.py", "guard_corpus_check.py",
]
WALL_INSTALLER = TREE + "/no-ai-wall/install.sh"
WALL_FILES = [  # (path in the repo, live path under the wall folder), only for the terms test
    (TREE + "/no-ai-wall/no_ai_wall.py", "no_ai_wall.py"), (TREE + "/no-ai-wall/no_ai_wall.sh", "no_ai_wall.sh"),
    (TREE + "/no-ai-wall/no-ai-wall-guard.py", "no-ai-wall-guard.py"), (TREE + "/hooks/secret_resolve.py", "secret_resolve.py"),
    (TREE + "/no-ai-wall/wall_cleanup.py", "wall_cleanup.py"),
]
LOCKED_WALL = "/usr/local/lib/afa-wall"  # the OS lock's folder (install_wall_lock.py); WALL_LOCKED_DIR replaces it, for tests, as in the wall's install.sh
PLACEHOLDER = re.compile(rb"@example\.(?:com|org|net)", re.I)
BACKUPS = "state/pinned-install-backups"


def locked_wall_diff(repo, sha, lock_dir):
    """None when the wall is not under the OS lock (no_ai_wall.py is not in lock_dir). Otherwise the list of names where the locked folder differs from the
    commit's five wall files (a file missing or different, or an extra file); an empty list means the locked wall IS the commit's. Reads only; no sudo."""
    if not os.path.exists(os.path.join(lock_dir, "no_ai_wall.py")):
        return None
    want = {}
    for repo_path, live_name in WALL_FILES:
        want[live_name] = blob(repo, sha, repo_path)
    try:
        have = sorted(os.listdir(lock_dir))
    except OSError:
        return sorted(want)
    diff = [n for n in sorted(want) if want[n] is None or read_live(os.path.join(lock_dir, n)) != want[n]]
    diff += [n + " (extra)" for n in have if n not in want]
    return diff


def die(msg, code=2) -> NoReturn:
    print("PINNED INSTALL FAILED %s" % msg if code == 1 else "install_pinned: %s" % msg, file=sys.stderr if code != 1 else sys.stdout)
    sys.exit(code)


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if check and r.returncode != 0:
        die("git %s failed: %s" % (args[0], r.stderr.decode("utf-8", "replace").strip()[:200]))
    return r


def blob(repo, sha, path):
    r = git(repo, "show", "%s:%s" % (sha, path), check=False)
    return r.stdout if r.returncode == 0 else None


def sha1_blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def history_blobs(repo, sha, path):
    """Every version of a path in the commit's history, as git blob ids."""
    out = git(repo, "log", "--format=%H", sha, "--", path).stdout.decode().split()
    ids = set()
    for c in out:
        r = git(repo, "rev-parse", "%s:%s" % (c, path), check=False)
        if r.returncode == 0:
            ids.add(r.stdout.decode().strip())
    return ids


def undo_words(done, undo, bk, what="hooks and scripts"):
    """What to tell the person after the undo script ran: 'put back' only when it exited 0; otherwise the files it printed FAILED for, and the ones it did restore."""
    if done.returncode == 0:
        return "the %s were put back from %s" % (what, bk)
    out = (done.stdout or b"").decode("utf-8", "replace").splitlines()
    failed = [l[len("FAILED "):] for l in out if l.startswith("FAILED ")]
    fine = [l.split(" ", 1)[1] for l in out if l.startswith(("restored ", "removed "))]
    tail = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
    return ("the undo script exited %d: NOT put back: %s; restored: %s. Run bash %s by hand and look at them%s"
            % (done.returncode, ", ".join(failed) or "(unknown, see the undo script)", ", ".join(fine) or "(none)", undo,
               (" [" + " | ".join(tail) + "]") if tail else ""))


def check_names_and_links(home, hooks, scripts):
    """Refuse (exit 2) a name that is not a plain file name, a symlinked hooks folder and a symlinked live hook file, before any git call or write."""
    for kind, names in (("hooks", hooks), ("scripts", scripts)):
        for n in names:
            if not n or os.path.isabs(n) or "/" in n or "\\" in n or ".." in n or n in (".", "~") or n.startswith("-"):
                die("--%s name %r is not a plain file name (no absolute path, no '/', no '..'); nothing was changed" % (kind, n))
    folder = os.path.join(home, "hooks")
    if hooks and os.path.islink(folder):
        die("the live hooks folder %s is a symlink; nothing was changed. A person looks at it first" % folder)
    for n in hooks:
        live = os.path.join(folder, n)
        if os.path.islink(live):
            die("the live hook %s is a symlink; nothing was changed. A person looks at it first" % live)
        if os.path.lexists(live) and os.path.dirname(os.path.realpath(live)) != os.path.realpath(folder):
            die("the live hook %s does not resolve to a file directly inside %s; nothing was changed" % (live, folder))


def read_live(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def load_terms(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        die("the terms file %s cannot be read (%s); nothing was changed" % (path, type(e).__name__))
    terms = {k: v.lower().encode() for k, v in data.items() if isinstance(v, str) and len(v) >= 2}
    if not terms:
        die("the terms file %s holds no values; nothing was changed" % path)
    return terms


def terms_test(items, terms):
    """items: (label, new bytes, live bytes or None). Returns a list of 'label: key, key' lines; values are never printed."""
    bad = []
    for label, new, live in items:
        low_new = new.lower()
        low_live = live.lower() if live is not None else b""
        keys = [k for k, v in terms.items() if low_new.count(v) > low_live.count(v)]
        if keys:
            bad.append("%s: %s" % (label, ", ".join(sorted(keys))))
        elif len(PLACEHOLDER.findall(new)) > len(PLACEHOLDER.findall(live or b"")):
            bad.append("%s: more placeholder addresses than the running copy" % label)
    return bad


def classify(repo, sha, folder, name, new, cur):
    """new, same, changed (the running copy is an older committed version) or UNMATCHED (it equals no committed version)."""
    if cur is None:
        return "new"
    if cur == new:
        return "same"
    if sha1_blob(cur) in history_blobs(repo, sha, "%s/%s/%s" % (TREE, folder, name)):
        return "changed"
    return "UNMATCHED"


def lost_note(kind, cur, new):
    if kind != "UNMATCHED" or cur is None:
        return ""
    gone = set(cur.splitlines()) - set(new.splitlines())
    return "  (%d running line(s) not in the new copy)" % len(gone)


def tree_mode(repo, sha, path):
    r = git(repo, "ls-tree", sha, "--", path, check=False)
    return 0o755 if r.stdout.startswith(b"100755") else 0o644


def atomic_copy(data, dest, mode):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".pinned-new"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, dest)


def write_backup(bk, entries):
    """entries: (live path, relative name). Copies each existing file, then writes undo.sh (restore, or remove what was new)."""
    os.makedirs(os.path.join(bk, "files"), exist_ok=True)
    lines = ["#!/usr/bin/env bash", "set -u", "rc=0"]  # every step is tried; a failed one makes the script exit 1 at the end, never a false "put back"
    for live, rel in entries:
        keep = os.path.join(bk, "files", rel)
        q = lambda s: "'" + s.replace("'", "'\\''") + "'"
        if os.path.isfile(live):
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            shutil.copy2(live, keep)
            lines.append('if cp -p %s %s 2>/dev/null; then echo "restored "%s; else echo "FAILED "%s; rc=1; fi' % (q(keep), q(live), q(live), q(live)))
        else:
            lines.append('if rm -f %s 2>/dev/null; then echo "removed "%s; else echo "FAILED "%s; rc=1; fi' % (q(live), q(live), q(live)))
    lines.append('if [ "$rc" -ne 0 ]; then echo "undo FAILED: at least one file was not put back (see above)" >&2; exit 1; fi')
    lines.append('echo "put back from %s"' % bk.replace('"', ""))
    undo = os.path.join(bk, "undo.sh")
    with open(undo, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(undo, 0o755)
    return undo


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install the guard, wall, lane_merge and lane board files from one pinned commit.")
    ap.add_argument("commit")
    ap.add_argument("--repo", default=os.path.expanduser("~/repos/Claude_Commandz"))
    ap.add_argument("--home", default=os.path.expanduser("~/.claude"))
    ap.add_argument("--terms", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--hooks", nargs="+", default=HOOKS)
    ap.add_argument("--scripts", nargs="+", default=None)
    ap.add_argument("--hooks-only", action="store_true", help="only the hook files: no wall step, no scripts; drift is refused (see the module text)")
    ap.add_argument("--accept-unmatched", action="store_true", help="with --hooks-only: back a drifted live hook up and replace it")
    a = ap.parse_args(argv)
    if a.hooks_only and a.scripts is not None:
        die("--scripts cannot be used with --hooks-only (that route installs no scripts); nothing was changed")
    if a.accept_unmatched and not a.hooks_only:
        die("--accept-unmatched only works with --hooks-only; nothing was changed")
    a.scripts = [] if a.hooks_only else (a.scripts or SCRIPTS)
    what = "hooks" if a.hooks_only else "hooks and scripts"
    repo, home = os.path.realpath(a.repo), os.path.realpath(a.home)
    user_home = os.path.dirname(home)
    terms_path = a.terms or os.path.join(user_home, ".config", "afa", "public-repo-terms.json")
    check_names_and_links(home, a.hooks, a.scripts)

    # 1. the commit
    r = git(repo, "rev-parse", "--verify", "--quiet", a.commit + "^{commit}", check=False)
    if r.returncode != 0:
        die("unknown commit %s in %s (run the git fetch first)" % (a.commit, repo))
    sha = r.stdout.decode().strip()
    short = sha[:7]
    if git(repo, "merge-base", "--is-ancestor", sha, "origin/main", check=False).returncode != 0:
        die("commit %s is not on origin/main; nothing was changed" % short)
    print("commit %s on origin/main: %s" % (short, git(repo, "log", "-1", "--format=%s", sha).stdout.decode().strip()[:90]))

    hook_new, script_new = {}, {}
    for n in a.hooks:
        d = blob(repo, sha, "%s/hooks/%s" % (TREE, n))
        if d is None:
            die("%s/hooks/%s is not in commit %s; nothing was changed" % (TREE, n, short))
        hook_new[n] = d
    for n in a.scripts:
        d = blob(repo, sha, "%s/scripts/%s" % (TREE, n))
        if d is None:
            die("%s/scripts/%s is not in commit %s; nothing was changed" % (TREE, n, short))
        script_new[n] = d
    wall_installer = blob(repo, sha, WALL_INSTALLER)
    scripts_installer = blob(repo, sha, TREE + "/scripts/install_scripts.py")
    if not a.hooks_only and (wall_installer is None or scripts_installer is None):
        die("the wall installer or install_scripts.py is not in commit %s; nothing was changed" % short)

    # the OS lock: a locked wall cannot be changed by this command (the wall's own installer refuses), so check it against the commit here, before any change
    lock_dir = os.environ.get("WALL_LOCKED_DIR") or LOCKED_WALL
    lock_diff = None if a.hooks_only else locked_wall_diff(repo, sha, lock_dir)
    if lock_diff:
        die("the wall is under the OS lock (%s) and differs from commit %s in: %s; nothing was changed. Update the lock first, as a person, then run this again:\n"
            "  U=https://raw.githubusercontent.com/TortoiseWolfe/Claude_Commandz/%s/global/.claude/scripts/install_wall_lock.py\n"
            "  sudo -v && curl -fsSL \"$U\" | sudo python3 -I - --commit %s --apply"
            % (lock_dir, short, ", ".join(lock_diff), sha, sha))

    # classify like install_scripts.py does, but a live copy that matches no committed version is UNMATCHED and still installed
    plan_hooks, unmatched = [], []
    for n, data in hook_new.items():
        kind = classify(repo, sha, "hooks", n, data, read_live(os.path.join(home, "hooks", n)))
        plan_hooks.append((n, kind))
        if kind == "UNMATCHED":
            unmatched.append("hooks/" + n)
    plan_scripts = []
    for n in a.scripts:
        kind = classify(repo, sha, "scripts", n, script_new[n], read_live(os.path.join(home, "scripts", n)))
        plan_scripts.append((n, kind))
        if kind == "UNMATCHED":
            unmatched.append("scripts/" + n)
    for n, kind in plan_hooks:
        print("hook     %-9s %s%s" % (kind, n, lost_note(kind, read_live(os.path.join(home, "hooks", n)), hook_new[n])))
    for n, kind in plan_scripts:
        print("script   %-9s %s%s" % (kind, n, lost_note(kind, read_live(os.path.join(home, "scripts", n)), script_new[n])))
    if unmatched and not (a.hooks_only and not a.accept_unmatched):
        print("UNMATCHED means the running copy equals no version in the commit's history (the 7 Dec 2026 history swap rewrote them).\n"
              "         Each is backed up first and replaced; the count is the running copy's lines the new copy no longer has.")

    if a.hooks_only and unmatched and not a.accept_unmatched:
        die("DRIFT: the live %s equals no version in the commit's history (a hand edit, or a copy from before the 7 Dec 2026 history swap); nothing was changed. "
            "Read the line above, and if the running copy is meant to go, run again with --accept-unmatched (it is backed up first)" % ", ".join(unmatched))

    # 2. the by-key terms test
    terms = load_terms(terms_path)
    items = [("hooks/" + n, d, read_live(os.path.join(home, "hooks", n))) for n, d in hook_new.items()]
    items += [("scripts/" + n, d, read_live(os.path.join(home, "scripts", n))) for n, d in script_new.items()]
    for repo_path, live_name in ([] if a.hooks_only else WALL_FILES):
        d = blob(repo, sha, repo_path)
        if d is not None and lock_diff is None:  # under the lock the live copy is the locked folder, which equals the commit (checked above): nothing new to test
            items.append(("wall/" + live_name, d, read_live(os.path.join(home, "no-ai-wall", live_name))))
    bad = terms_test(items, terms)
    if bad:
        for line in bad:
            print("terms test FAIL  " + line)
        die("the by-key terms test found a private value in a new copy (keys above, values never printed); nothing was changed")
    print("terms test ok: %d files, %d keys, no new private value" % (len(items), len(terms)))

    # 3. the guard corpus on the commit's own guard files, from a scratch export
    scratch = tempfile.mkdtemp(prefix="pinned-install-")
    try:
        tar = subprocess.run(["git", "-C", repo, "archive", sha, TREE + "/hooks", TREE + "/no-ai-wall", TREE + "/scripts/guard_corpus_check.py"],
                             capture_output=True)
        if tar.returncode != 0:
            die("git archive failed: %s; nothing was changed" % tar.stderr.decode("utf-8", "replace")[:200])
        subprocess.run(["tar", "-x", "-C", scratch], input=tar.stdout, check=True)
        c = subprocess.run([sys.executable, "-I", os.path.join(scratch, TREE, "scripts", "guard_corpus_check.py"), "--root", os.path.join(scratch, TREE)],
                           capture_output=True, text=True, timeout=900)
        last = (c.stdout.strip().splitlines() or ["(no output)"])[-1]
        print("corpus   " + last[:160])
        if c.returncode != 0 or not last.startswith("CORPUS PASS"):
            die("the guard corpus did not pass at %s; nothing was changed" % short)

        if a.dry_run:
            if a.hooks_only:
                print("DRY RUN: nothing changed, nothing backed up. Would copy %d hook file(s) (no wall step, no scripts; %d unmatched file(s) backed up and replaced)."
                      % (len([h for h in plan_hooks if h[1] != "same"]), len(unmatched)))
                return 0
            print("DRY RUN: nothing changed, nothing backed up. Would %s, copy %d hook file(s), then install_scripts --only %d file(s) (%d unmatched file(s) backed up and replaced)."
                  % ("leave the wall alone (the locked wall is the commit's)" if lock_diff is not None else "run the wall installer",
                     len([h for h in plan_hooks if h[1] != "same"]), len(a.scripts), len(unmatched)))
            return 0
        if not a.yes:
            print("Install? [y/N] ", end="", flush=True)
            if sys.stdin.readline().strip().lower() not in ("y", "yes"):
                print("not confirmed; nothing was changed")
                return 3

        # 4. one backup of the hooks and scripts, before anything is copied
        bk = os.path.join(home, BACKUPS, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), short))
        entries = [(os.path.join(home, "hooks", n), "hooks/" + n) for n in a.hooks]
        entries += [(os.path.join(home, "scripts", n), "scripts/" + n) for n in a.scripts]
        undo = write_backup(bk, entries)
        print("backup   %s (undo: bash %s)" % (bk, undo))

        # 5. the wall, from the commit's own installer
        if a.hooks_only:
            pass  # the hook files only: the wall is not this route's business
        elif lock_diff is not None:  # locked and the same as the commit (a difference stopped the run above): nothing for the wall's installer to do
            print("wall     WALL OK locked wall in %s is the commit's five files; the wall installer was not run" % lock_dir)
        else:
            wall_sh = os.path.join(scratch, "wall-install.sh")
            with open(wall_sh, "wb") as fh:
                fh.write(wall_installer)
            env = dict(os.environ, HOME=user_home, WALL_INSTALL_REPO=repo)
            w = subprocess.run(["bash", wall_sh, sha], env=env, capture_output=True, text=True)
            wall_last = (w.stdout.strip().splitlines() or ["(no output)"])[-1]
            print("wall     " + wall_last[:200])
            if w.returncode != 0 or not wall_last.startswith("WALL OK"):
                die("the wall installer did not finish with WALL OK (it undoes itself); the hooks and scripts were not touched", code=1)

        # 6. the secret guard's hook files
        for n, kind in plan_hooks:
            if kind != "same":
                live = os.path.join(home, "hooks", n)
                mode = os.stat(live).st_mode & 0o777 if os.path.exists(live) else tree_mode(repo, sha, "%s/hooks/%s" % (TREE, n))
                try:
                    atomic_copy(hook_new[n], live, mode)
                except OSError as e:
                    u = subprocess.run(["bash", undo], capture_output=True)
                    die("copying hooks/%s failed (%s); %s" % (n, type(e).__name__, undo_words(u, undo, bk, what)), code=1)
                print("hook     installed %s%s" % (n, " (UNMATCHED running copy, backed up)" if kind == "UNMATCHED" else ""))

        # 7. the scripts, through the commit's own install_scripts.py (not in --hooks-only)
        ins = os.path.join(scratch, "install_scripts.py")
        if not a.hooks_only:
            with open(ins, "wb") as fh:
                fh.write(scripts_installer)
        s = subprocess.CompletedProcess([], 0, "", "") if a.hooks_only else subprocess.run(
            [sys.executable, "-I", ins, "--repo", repo, "--home", home, "--ref", sha, "--no-fetch", "--yes", "--only", *a.scripts],
            capture_output=True, text=True, stdin=subprocess.DEVNULL)
        for line in s.stdout.splitlines():
            if re.match(r"^(new|changed|same|DRIFT|HELD|INSTALL|gate|wrapper|guard)\b", line):
                print("scripts  " + line[:200])
        if s.returncode not in (0, 1):
            u = subprocess.run(["bash", undo], capture_output=True)
            print("scripts  install_scripts.py exited %d: %s" % (s.returncode, (s.stderr.strip().splitlines() or [""])[-1][:200]))
            die("the scripts step failed; %s (the wall keeps its own undo.sh)" % undo_words(u, undo, bk, what), code=1)
        held = s.returncode == 1
        # install_scripts.py leaves an unmatched live copy as DRIFT; here that is the expected case, so copy it from git ourselves
        for n, kind in plan_scripts:
            if kind == "UNMATCHED":
                live = os.path.join(home, "scripts", n)
                mode = os.stat(live).st_mode & 0o777 if os.path.exists(live) else tree_mode(repo, sha, "%s/scripts/%s" % (TREE, n))
                try:
                    atomic_copy(script_new[n], live, mode)
                except OSError as e:
                    u = subprocess.run(["bash", undo], capture_output=True)
                    die("copying scripts/%s failed (%s); %s (the wall keeps its own undo.sh)"
                        % (n, type(e).__name__, undo_words(u, undo, bk, what)), code=1)
                print("scripts  installed %s (UNMATCHED running copy, backed up)" % n)

        # 8. proof: byte for byte against the commit
        ok = miss = 0
        for n, d in hook_new.items():
            if read_live(os.path.join(home, "hooks", n)) == d:
                ok += 1
                if a.hooks_only:
                    print("sha256 hooks/%s %s equals the commit's blob" % (n, hashlib.sha256(d).hexdigest()))
            else:
                miss += 1
                print("MISMATCH hooks/%s" % n)
        for n, d in script_new.items():
            cur = read_live(os.path.join(home, "scripts", n))
            if cur == d:
                ok += 1
            else:
                miss += 1
                print("MISMATCH scripts/%s (held: see the lines above)" % n)
        if miss and a.hooks_only:
            u = subprocess.run(["bash", undo], capture_output=True)
            print("PINNED INSTALL FAILED %d hook file(s) do not match the commit's blob %s; %s" % (miss, short, undo_words(u, undo, bk, what)))
            return 1
        if miss or held:
            print("PINNED INSTALL FAILED %d file(s) do not match %s%s; undo: bash %s" % (miss, short, " (a script was held back)" if held else "", undo))
            return 1
        print("PINNED INSTALL OK %s files %d unmatched %d" % (short, ok, len(unmatched)))
        return 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

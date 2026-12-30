#!/usr/bin/env python3
"""Make the root-owned merge folder /usr/local/lib/afa-merge: six files in it, owned by root, nothing else. No model.
Use when: a person puts the merge lock on a machine that has none (NX-01), or refreshes it. Until the folder exists, lane_merge.py,
merge_gate.py and sound_yes.py run from the old home paths, own-review-merge-guard.py and sound-gate-guard.py fall back to them too,
and the one lane merge command the allow rule names (python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO) cannot run.

A person runs it once, in a terminal, from a checkout of this repo (a session never does; it needs sudo):

  sudo python3 -I global/.claude/scripts/install_merge_lock.py             install or refresh
  sudo python3 -I global/.claude/scripts/install_merge_lock.py --dry-run   check every source, say what would be written, write nothing

What it does, in this order:
  1. checks every source first and stops with nothing changed if one is missing, is a link rather than a plain file, or is too big:
     lane_merge.py, merge_gate.py, sound_yes.py and narrow_lock.py from the folder this script sits in, and merge-repos.txt and own-review-repos.txt from
     ~/.config/afa of the person who ran sudo (read from SUDO_USER; root's own home is never used);
  2. creates /usr/local/lib/afa-merge owned by root, mode 0755 (an existing folder is put right, a link in its place is refused);
  3. writes each file to a temporary name beside it, then renames it over the final name: root-owned, mode 0644, so a half-written file
     is never the one a merge reads;
  4. reads every file back and compares its sha256 with the source.
Before step 2 it also compares the four scripts with the committed copies (git HEAD of the checkout) and stops if any differs, so an
edit nobody committed cannot ride in as root; it prints the commit id. Run it from a checkout at a commit you have reviewed or merged:
the installer file itself comes from that checkout too. --no-git-check skips the comparison (tests, or files you read yourself).
The two lists are 0644 on purpose: lane_merge.py and the two guards read them as an ordinary user. They hold repo names, not secrets.
It prints, per file, the path, the size, the first 12 characters of the sha256 and the owner and mode it read back. The two lists are
private: their contents are never printed, only their size and hash. The last line is "PASS ..." or "FAIL <exact reason>".
Exit 0 = PASS, 1 = FAIL (a half-done install is left as it is; run again), 2 = could not start (nothing changed).

It is on purpose NOT part of install_global.py or install_scripts.py. After the run, lane_merge.py --check is read as an ordinary user:
  python3 -I /usr/local/lib/afa-merge/lane_merge.py <n> -R OWNER/REPO --check
"""
import argparse
import hashlib
import os
import pwd
import stat
import subprocess
import sys

LOCK_DIR = "/usr/local/lib/afa-merge"
HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT_FILES = ("lane_merge.py", "merge_gate.py", "sound_yes.py", "narrow_lock.py")
LIST_FILES = ("merge-repos.txt", "own-review-repos.txt")
MAX_BYTES = 2 * 1024 * 1024  # a source bigger than this is not one of ours


class Stop(Exception):
    """Could not start: nothing has been changed yet."""


def read_plain(path):
    """The bytes of a plain file. A link, a folder, a missing file or a huge one raises Stop with the reason."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Stop("missing source: %s" % path)
    except OSError as e:
        raise Stop("cannot read source %s: %s" % (path, e.strerror))
    if stat.S_ISLNK(st.st_mode):
        raise Stop("source is a link, not a plain file: %s" % path)
    if not stat.S_ISREG(st.st_mode):
        raise Stop("source is not a plain file: %s" % path)
    if st.st_size > MAX_BYTES:
        raise Stop("source is bigger than %d bytes: %s" % (MAX_BYTES, path))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        with os.fdopen(fd, "rb") as f:
            return f.read()
    except OSError as e:
        raise Stop("cannot read source %s: %s" % (path, e.strerror))


def committed_check(scripts_dir, files):
    """Refuse unless each script's bytes equal the committed ones (git HEAD of the checkout it sits in). Returns the commit id.

    Root is about to copy these files, so a stray edit in a user-writable checkout must not ride along. git is read with
    safe.directory open on the command line only, because root reading another user's checkout would otherwise be refused."""
    def git(*args):
        r = subprocess.run(["git", "-c", "safe.directory=*", "-C", scripts_dir] + list(args), capture_output=True, timeout=30)
        if r.returncode != 0:
            raise Stop("cannot compare %s with git HEAD (not a git checkout? pass --no-git-check only if you reviewed the files yourself)" % scripts_dir)
        return r.stdout
    commit = git("rev-parse", "HEAD").decode().strip()
    for name, data, private in files:
        if private:
            continue
        if git("show", "HEAD:./" + name) != data:
            raise Stop("%s differs from the committed copy at %s: commit or revert it, or pass --no-git-check if you reviewed it" % (name, commit[:12]))
    return commit


def lists_dir_default():
    """~/.config/afa of the person who ran sudo; of the caller when not root; refuses root with no SUDO_USER."""
    if os.geteuid() == 0:
        who = os.environ.get("SUDO_USER", "")
        if not who or who == "root":
            raise Stop("run it with sudo from your own login (SUDO_USER is empty), or pass --lists-from DIR")
        try:
            home = pwd.getpwnam(who).pw_dir
        except KeyError:
            raise Stop("SUDO_USER names no user on this machine")
    else:
        home = os.path.expanduser("~")
    return os.path.join(home, ".config", "afa")


def collect(scripts_dir, lists_dir):
    """[(name, bytes, is_private)] for all six, read before anything is written."""
    out = []
    for name in SCRIPT_FILES:
        out.append((name, read_plain(os.path.join(scripts_dir, name)), False))
    for name in LIST_FILES:
        out.append((name, read_plain(os.path.join(lists_dir, name)), True))
    return out


def ensure_folder(lock, uid, gid):
    try:
        st = os.lstat(lock)
    except FileNotFoundError:
        parent = os.path.dirname(lock)
        os.makedirs(parent, mode=0o755, exist_ok=True)
        os.mkdir(lock, 0o755)
        st = os.lstat(lock)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise Stop("%s is a link or not a folder; remove it yourself first" % lock)
    os.chown(lock, uid, gid)
    os.chmod(lock, 0o755)


def write_file(lock, name, data, uid, gid):
    final = os.path.join(lock, name)
    tmp = os.path.join(lock, ".%s.new-%d" % (name, os.getpid()))
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchown(f.fileno(), uid, gid)
            os.fchmod(f.fileno(), 0o644)
            os.fsync(f.fileno())
        os.replace(tmp, final)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return final


def read_back(path, want_sha, uid):
    """The one line printed for a file, or raises Stop when the file on disk is not what was written."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise Stop("%s is not a plain file after the write" % path)
    with open(path, "rb") as f:
        data = f.read()
    got = hashlib.sha256(data).hexdigest()
    if got != want_sha:
        raise Stop("%s reads back with a different sha256 than the source" % path)
    if st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o644:
        raise Stop("%s has owner %d mode %04o after the write, not owner %d mode 0644" % (path, st.st_uid, stat.S_IMODE(st.st_mode), uid))
    return "installed %s  %d bytes  sha256 %s  owner %d  mode 0644" % (path, len(data), got[:12], st.st_uid)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Create the root-owned /usr/local/lib/afa-merge folder and put the merge scripts and lists in it.")
    ap.add_argument("--dry-run", action="store_true", help="check every source and say what would be written; write nothing")
    ap.add_argument("--root", default="/", help="prefix for the folder (tests only; the real run uses /)")
    ap.add_argument("--lists-from", default=None, help="folder holding merge-repos.txt and own-review-repos.txt (default: ~/.config/afa of SUDO_USER)")
    ap.add_argument("--scripts-from", default=HERE, help="folder holding the four scripts (default: the folder this file is in)")
    ap.add_argument("--no-git-check", action="store_true", help="skip the check that the four scripts equal git HEAD (tests, or files you reviewed yourself)")
    ap.add_argument("--owner-uid", type=int, default=0, help="owner of the files (tests only; the real run is root, 0)")
    ap.add_argument("--owner-gid", type=int, default=0)
    a = ap.parse_args(argv)
    lock = a.root.rstrip(os.sep) + LOCK_DIR
    try:
        if a.root == "/" and os.geteuid() != 0 and not a.dry_run:
            raise Stop("this needs root: run it with sudo")
        lists_dir = a.lists_from or lists_dir_default()
        files = collect(a.scripts_from, lists_dir)
        commit = None if a.no_git_check else committed_check(a.scripts_from, files)
    except Stop as e:
        print("FAIL %s" % e)
        return 2
    if commit:
        print("scripts equal git HEAD %s" % commit)
    if a.dry_run:
        for name, data, private in files:
            print("would install %s/%s  %d bytes  sha256 %s%s" % (lock, name, len(data), hashlib.sha256(data).hexdigest()[:12], "  (private list, contents not shown)" if private else ""))
        print("PASS dry run: all %d sources are plain files, nothing written" % len(files))
        return 0
    try:
        ensure_folder(lock, a.owner_uid, a.owner_gid)
        lines = []
        for name, data, private in files:
            path = write_file(lock, name, data, a.owner_uid, a.owner_gid)
            lines.append(read_back(path, hashlib.sha256(data).hexdigest(), a.owner_uid))
    except (Stop, OSError) as e:
        why = "%s: %s" % (e.filename or lock, e.strerror) if isinstance(e, OSError) else str(e)
        print("FAIL %s" % why)
        return 1
    print("folder %s  owner %d  mode 0755" % (lock, a.owner_uid))
    for line in lines:
        print(line)
    print("PASS installed %d files in %s; the hub's next step is: python3 -I %s/lane_merge.py <n> -R OWNER/REPO --check" % (len(lines), lock, LOCK_DIR))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""install_agent_account.py: creates the separate Linux account (afa-agent) that Claude lanes run as, so the kernel and not command-text checks keep them
out of Jonathan's private files (step 3 of the lock work; his yes of 13 Dec 2026).

Use when: a person is setting up the lane account, or wants to know whether it is set up. Never run from a model session: --apply needs root.

Usage (check only, no sudo, changes nothing):
    python3 -I install_agent_account.py [--user afa-agent] [--owner jonathan's-login] [--token-file FILE] [--no-docker]
Usage (install, as root):
    sudo python3 -I install_agent_account.py --apply [--token-file FILE]
The check ends with `AGENT ACCOUNT ready`, `AGENT ACCOUNT installed` or `AGENT ACCOUNT problem: <what>`. An install ends `AGENT ACCOUNT OK n/n proved`
or `AGENT ACCOUNT FAILED <reason> after undoing itself`. --apply writes a backup folder with undo.sh first (root only); undo.sh puts back everything
this script changed and keeps the account's home folder.

Why a second account: with the sandbox off (13 Dec 2026) a lane's shell runs as Jonathan, so only the hook's reading of command text stops it from reading
his keys. A lane that runs as another user is stopped by the kernel instead, whatever the command says.

What it builds (the owner is Jonathan's login; the agent is afa-agent; the shared group is afa-work):
  1. group afa-work, account afa-agent (no sudo, not in the docker group: that group is root-equivalent), the owner added to the group. Both are made on
     numbers (from 50000 up) that no account, no group and no file under the owner's home uses, never on the next free one: 14 Dec 2026 the next free one,
     1001, was the number of about 11,000 old files in the home (node archives unpacked with their numbers kept), which then belonged to the agent. An
     account that already sits on a number files carry is refused, with the one command that gives them back to the owner
  2. permissions by ACL (access control list), nothing moved: the agent may walk (x only) through the owner's home, .claude and .claude/state; may read and
     write ~/.claude/state/lanes (with default entries, so both users can use what the other creates), and has NO grant on ~/repos (each lane clones its repo
     into the agent's own ~/repos); may only read scripts, hooks, commands,
     skills and agents. It is explicitly denied (u:afa-agent:---) on ~/.ssh, ~/.config, ~/.aws, ~/.docker, ~/.codex, ~/.gemini, ~/backups, ~/meetings,
     settings.json and the wall, and on every other existing file in the home, ~/.claude and ~/.claude/state (a default deny makes new ones inherit it)
  2b. on WSL only (a 9p or drvfs mount such as /mnt/c): the Windows drive is mode 777 and cannot hold an ACL, so the agent could read the owner's whole Windows
     home. /etc/wsl.conf gets [automount] options = "umask=077" (owner only; a copy of the old file is kept and undo.sh puts it back). WSL reads it at its next
     start, so the run ends WSL RESTART NEEDED (`wsl --shutdown` in Windows) until a second run proves the agent cannot open the drive
  3. links in the agent's own ~/.claude to the owner's scripts, hooks, commands, skills, agents and state, so every ~/.claude/... path in the lane rules works
  4. the lanes folder is set-group-id afa-work; a spool folder and a /run/afa folder (made again at boot by tmpfiles.d) for lane starts and the tmux socket
  5. optional: its own GitHub token (--token-file; read from a file or standard input, never a command line, never printed), stored in the agent's gh config 0600
  6. rootless containers for the agent (skipped with --no-docker): Debian's podman, run by the agent itself, with a `docker` command in the agent's own
     ~/.local/bin that calls it (`docker compose` calls podman-compose). Not Docker Desktop's engine and not the docker group: that engine runs as root and
     reaches every folder it is told to mount, so a lane that could talk to it could read what the kernel hides from the agent. Needs the Debian packages
     named by --print-packages; the check lists every missing one on a single line instead of stopping at the first
     (`sudo bash install_agent_account.sh` installs them and then runs --apply)
  7. proof, run as the agent: it cannot read the never-list that exists, cannot write the protected places, cannot read the owner's ~/repos, can write in its own ~/repos, and has no sudo or docker group
Known limits (a person decides these before the lanes move to this account; the independent review of 13 Dec raised them):
  - The owner's ~/repos is denied to the agent (u:afa-agent:---), so it cannot plant a .git/hooks file or a core.fsmonitor setting that the owner's next git
    command would run, and it cannot read .env files or hub/claude-private there. The agent works in clones it makes itself in its own ~/repos (a lane that
    needs an unpushed change gets it through a pushed branch, never by reading the owner's folder).
  - The agent owns its own ~/.claude, so hook and managed-settings enforcement must come from the managed settings file, not from its links.
  - Default entries ignore the umask, and a 0600 file made by one user is unreadable to the other in the shared lanes folder.
Required local gate: tests/run_agent_account_e2e.sh runs the real install (first install, undo, second install, third run, check-only timing) on a disposable
Debian 12 machine with systemd as process 1 and rootless podman. CI cannot give a container that, so no CI check covers it: run it before any change to this
file reaches a person, and paste the last 25 lines of its output in the pull request. Unit tests with a fake runner did not find what only a real machine shows.
What it does not do: the hub's merge-only GitHub token, the mail draft broker and the lane-start supervisor (later steps), and `claude login` as the agent (a person
does that once, printed at the end).
"""
import argparse
import datetime
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

DEFAULT_USER = "afa-agent"
DEFAULT_GROUP = "afa-work"
DEFAULT_BACKUP = "/root/afa-agent-account-backups"
DEFAULT_SPOOL = "/var/lib/afa/spool"
DEFAULT_RUN = "/run/afa"
DEFAULT_ETC = "/etc"
OWNER_TRAVERSE = ("", ".claude", os.path.join(".claude", "state"))
OWNER_RW = (os.path.join(".claude", "state", "lanes"),)   # never ~/repos: the agent clones into its own folder (Jonathan, 13 Dec 2026)
OWNER_RO = tuple(os.path.join(".claude", d) for d in ("scripts", "hooks", "commands", "skills", "agents"))
LINKS = ("scripts", "hooks", "commands", "skills", "agents", "state")
# no ACL entry is ever written for these, and the proof checks the agent cannot read the ones that exist (paths under the owner's home)
NEVER = ("repos", ".ssh", ".config", ".aws", ".docker", ".codex", ".gemini", ".gnupg", "backups", "meetings", os.path.join(".claude", "settings.json"),
         os.path.join(".claude", "no-ai-wall"), os.path.join(".claude", ".credentials.json"))
# the agent must not be able to write these (they hold what lanes run or what limits them)
PROTECTED = (os.path.join(".claude", "settings.json"), os.path.join(".claude", "hooks"), os.path.join(".claude", "scripts"),
             os.path.join(".claude", "no-ai-wall"))
SYSTEM_PROTECTED = ("/usr/local/lib/afa-wall", "/etc/claude-code/managed-settings.json")
# filesystem types (what `stat -f -c %T` prints) that cannot hold an ACL entry: WSL's Windows drives are v9fs, plus FAT, NTFS, SMB, NFS and FUSE mounts,
# and the kernel's own pseudo filesystems (proc, sysfs, devpts: never a home folder, but the one a container can show the real kernel refusing)
NO_ACL_FS = frozenset(("v9fs", "9p", "drvfs", "ntfs", "ntfs3", "fuseblk", "fuse", "msdos", "vfat", "exfat", "cifs", "smb", "smb2", "nfs", "nfs4",
                       "proc", "sysfs", "devpts"))
# WSL mounts each Windows drive (/mnt/c) as 9p or drvfs, owned by the owner, mode 777 and unable to hold an ACL: any local account, the agent too, can read the
# whole Windows home through it. The one thing that closes it from inside Linux is the mount's own umask, set in /etc/wsl.conf (read at the next WSL start).
WINDOWS_FS = "9p,drvfs,v9fs"
WINDOWS_MOUNT_OPTIONS = "umask=077"
# Windows paths ignore case, so every match is case-insensitive. A drive mount is checked unless it is on this short list of places that hold nothing private:
# the GPU-driver mount (aname=drivers) and a folder of program files or of Windows itself (the kernel prints a mount option up to its first space, so the real
# Docker mount shows as path=C:\Program and nothing after it). Anything else (an unknown folder, a Users folder in any spelling) is checked.
HARMLESS_MOUNT = re.compile(r"aname=drivers(?:[;,]|$)|path=[a-z]:(?:\\x5c|\\)(?:program(?:(?:\\x20| )files(?:(?:\\x5c|\\)|(?:\\x20| )|[;,]|$)|$)|windows(?:(?:\\x5c|\\)|[;,]|$))", re.I)
AUTOMOUNT_TARGET = re.compile(r"/mnt/[a-z]$")   # only a drive WSL itself automounts is governed by wsl.conf; an fstab or other mount that is open is a failed proof
DOOR_ROOT = "/mnt/wsl"   # Docker Desktop bind-mounts the C: drive again here from its own side (wsl.conf's umask is not always on that mount); WSL wipes this tmpfs at every start
DOOR_NAME = "docker-desktop-bind-mounts"
DOOR_GUARD = "afa-door-guard"   # the two systemd units (.service, .path) that set the deny again each time the folder appears
SYSTEMD_RUN = "/run/systemd/system"   # exists only while systemd is process 1
FORBIDDEN_GROUPS = ("sudo", "wheel", "admin", "docker", "root", "adm")
# the programs this script runs, and the Debian package that holds each; the container ones only when rootless containers are on
TOOLS = (("getfacl", "acl"), ("setfacl", "acl"), ("newuidmap", "uidmap"), ("newgidmap", "uidmap"))
CONTAINER_TOOLS = (("podman", "podman"), ("slirp4netns", "slirp4netns"), ("fuse-overlayfs", "fuse-overlayfs"), ("podman-compose", "podman-compose"))
# podman's runtime folder, for the shim and the proof alike. /run/user/<uid> exists only while a login of the account is open, and logind mounts it as a
# tmpfs of its own; through that mount podman reads its owner as a stranger and stops ("XDG_RUNTIME_DIR directory ... is not owned by the current user",
# found in the test bed with a login open). /tmp is cleared at boot, as /run is, which podman needs to notice a reboot.
# (the last part: podman changes into its working folder by its full path and stops with "cannot chdir" when the agent cannot enter it, as when a person
# starts a lane with sudo from the owner's own folder; the agent's home is where it goes instead)
PODMAN_RUN_SH = ('XDG_RUNTIME_DIR=/tmp/containers-user-$(id -u); export XDG_RUNTIME_DIR; mkdir -p -m 0700 "$XDG_RUNTIME_DIR"; '
                 'cd "$PWD" 2>/dev/null || cd "$HOME"')
# what `docker` is for the agent: podman, which runs as the agent and needs no daemon and no group
DOCKER_SHIM = ("#!/bin/sh\n"
               "# docker for the lane account: rootless podman (written by install_agent_account.py; the agent has no docker group on purpose)\n"
               + PODMAN_RUN_SH + "\n"
               'if [ "$1" = compose ]; then shift; exec podman-compose "$@"; fi\n'
               'exec podman "$@"\n')
SUBID_COUNT = 65536
SUBID_START = 100000
PODMAN_CHECK_SECONDS = 25   # the longest the check waits for `podman info` in a throwaway home
# The agent's user and group numbers. A file that already exists and carries the number the account is given would belong to the agent from its first
# second (node tool archives and container images are full of 1001). So the numbers are chosen, never left to useradd: the first ones from ID_START up that
# no account, no group and no file under the owner's home uses (the lanes folder is the one place the agent's own files belong, and is left out).
ID_START = 50000
ID_END = 59999
ID_SCAN_SECONDS = 10     # the longest the check-only run spends reading every owner and group number under the owner's home (the whole check must end inside 30 s; on the
                         # tower the walk takes 35 to 65 s for 5.5 million files, so --scan-seconds N gives a run that must be complete more time)
ID_SCAN_APPLY_SECONDS = 180


class Stop(Exception):
    pass


def missing_packages(args, which=shutil.which):
    """-> the Debian packages whose programs this run needs and the machine lacks, each once, in install order."""
    tools = TOOLS + (() if args.no_docker else CONTAINER_TOOLS)
    out = []
    for tool, pkg in tools:
        if not which(tool) and pkg not in out:
            out.append(pkg)
    return out


def all_packages(no_docker=False):
    out = []
    for _, pkg in TOOLS + (() if no_docker else CONTAINER_TOOLS):
        if pkg not in out:
            out.append(pkg)
    return out


LAST_ERR = ""   # the first line of standard error of the last command real_runner ran, so a failure can say why
LAST_ERRS = []  # every line of it (the first 200), for a check that must tell "only Permission denied" from a real error


def real_runner(argv, data=None):
    """-> (returncode, stdout). The data goes to standard input, so a token never sits in a command line. A program that is not installed is exit 127."""
    global LAST_ERR, LAST_ERRS
    LAST_ERR, LAST_ERRS = "", []
    try:
        # no terminal for the child (a program run as the agent must not reach root's tty): its own session, and standard input empty unless data is given
        # cwd is /: a program run as the agent starts where this script was started, and podman then stops with `cannot chdir to <folder>: Permission denied`
        # when that is the owner's home or a repo in it (the agent is denied there on purpose). The bed in tests/run_agent_account_e2e.sh found this.
        r = subprocess.run(argv, input=data if data is not None else b"", capture_output=True, start_new_session=True, cwd="/",
                           timeout=3600 if argv[:1] == ["setfacl"] else 600)   # setfacl -R walks every repo
    except FileNotFoundError:
        return 127, ""
    err = r.stderr.decode("utf-8", "replace").strip().splitlines()
    LAST_ERR = err[0][:120] if err else ""
    LAST_ERRS = err[:200]
    return r.returncode, r.stdout.decode("utf-8", "replace")


class Ctx:
    def __init__(self, args, run, owner_uid, owner_gid, owner_home):
        self.a, self.run, self.uid, self.gid, self.home = args, run, owner_uid, owner_gid, owner_home
        self.bk = None   # this run's backup folder, once apply() has made it
        self.euid = os.geteuid()   # main() sets it from its own geteuid argument, so a test can run as root or not

    def p(self, rel):
        return os.path.join(self.home, rel) if rel else self.home

    def agent_home(self):
        return self.a.agent_home or "/home/" + self.a.user

    def group_exists(self):
        return self.run(["getent", "group", self.a.group])[0] == 0

    def lanes_dir(self):
        return self.p(os.path.join(".claude", "state", "lanes"))

    def scan_budget(self):
        return self.a.scan_seconds or (ID_SCAN_APPLY_SECONDS if self.euid == 0 else ID_SCAN_SECONDS)

    def home_ids(self):
        """-> {every owner number and group number of a file under the owner's home, outside the lanes folder}. One walk (`find`, same disk only, so never
        /mnt/c), cached. Raises Stop when the walk does not finish: a number is only free if the whole home was read."""
        if getattr(self, "_home_ids", None) is None:
            budget = self.scan_budget()
            rc, out = self.run(["timeout", str(budget), "sh", "-c", 'find -P "$1" -xdev -path "$2" -prune -o -printf "%U %G\\n" | sort -u', "sh", self.home, self.lanes_dir()])
            if rc != 0:
                raise Stop("could not read the owner and group numbers of every file under %s in %d seconds (exit %d), so no number for %s can be proved free; "
                           "run `sudo python3 -I install_agent_account.py --apply` (which waits %d seconds) or add --scan-seconds N" % (self.home, budget, rc, self.a.user, ID_SCAN_APPLY_SECONDS))
            self._home_ids = {int(w) for w in out.split() if w.isdigit()}
        return self._home_ids

    def system_ids(self):
        """-> {every user number and group number the machine's account and group databases hold}."""
        found = set()
        for db in ("passwd", "group"):
            for line in self.run(["getent", db])[1].splitlines():
                parts = line.split(":")
                for i in ((2, 3) if db == "passwd" else (2,)):
                    if len(parts) > i and parts[i].isdigit():
                        found.add(int(parts[i]))
        return found

    def pick_ids(self):
        """-> (uid, gid) for a new account: no account, group or file under the owner's home uses either. A home folder an earlier install kept keeps the
        numbers it already has, when those are free; Raises Stop when none is."""
        if getattr(self, "_ids", None):
            return self._ids   # chosen once: the group made first would otherwise make the user's pick differ
        taken = self.home_ids() | self.system_ids()
        ah = self.agent_home()
        want = [None, None]
        if os.path.isdir(ah):
            st = os.stat(ah)
            want = [st.st_uid if st.st_uid not in taken else None, st.st_gid if st.st_gid not in taken else None]
        picked = []
        for w in want:
            n = w if w is not None else ID_START
            while n in taken:
                n += 1
            if n > ID_END:
                raise Stop("no free user number between %d and %d for %s" % (ID_START, ID_END, self.a.user))
            picked.append(n)
        if want[0] is None and os.path.isdir(ah) and os.stat(ah).st_uid != picked[0]:
            raise Stop("the folder %s kept from an earlier install belongs to number %d, which something else now uses; move it away (`sudo mv %s %s.old`) and run this again"
                       % (ah, os.stat(ah).st_uid, shlex.quote(ah), shlex.quote(ah)))
        self._ids = (picked[0], picked[1])
        return self._ids

    def collisions(self, uid, gid):
        """-> (paths, complete): files under the owner's home, outside the lanes folder, that already carry the agent's user or group number."""
        rc, out = self.run(["timeout", str(self.scan_budget()), "find", "-P", self.home, "-xdev", "-path", self.lanes_dir(), "-prune",
                            "-o", "(", "-uid", str(uid), "-o", "-gid", str(gid), ")", "-print0"])
        return [x for x in out.split("\0") if x], rc in (0, 1)

    def user_exists(self):
        return self.run(["getent", "passwd", self.a.user])[0] == 0

    def groups_of(self, user):
        rc, out = self.run(["id", "-nG", user])
        return out.split() if rc == 0 else []

    def acl(self, path, default=False):
        """-> the ACL lines of path (the default ACL when default is True); [] when none or the path is absent."""
        rc, out = self.run(["getfacl", "-p", path])
        if rc != 0:
            return []
        lines = [x.strip() for x in out.splitlines() if x.strip() and not x.startswith("#")]
        return [x[len("default:"):] for x in lines if x.startswith("default:")] if default else [x for x in lines if not x.startswith("default:")]

    def has_entry(self, path, who, perms=None, default=False):
        for line in self.acl(path, default):
            parts = line.split(":")
            if len(parts) >= 3 and parts[0] == "user" and parts[1] == who and (perms is None or parts[2].replace("-", "") == perms.replace("-", "")):
                return True
        return False

    def do(self, argv, data=None):
        rc, out = self.run(argv, data)
        if rc != 0:
            # Name the path the command failed on and why (the first line of its error), so a person can see which one it was. The path is the last
            # word that is not an option; setfacl and the other commands here take it last.
            path = next((x for x in reversed(argv) if not x.startswith("-")), "")
            why = LAST_ERR if self.run is real_runner else ""
            raise Stop("%s failed (exit %d)%s%s" % (shlex.join(argv[:3]), rc, " on " + path if os.sep in path else "", ": " + why if why else ""))
        return out


class Step:
    def __init__(self, name, done, do, undo=(), needs=None, acl=()):
        self.name, self.done, self.do, self.undo, self.needs = name, done, do, (undo if callable(undo) else list(undo)), needs
        self.acl = list(acl)   # [(path, recursive)]: what the step changes ACLs and modes on; apply() saves them first and undo.sh restores them whole
        self.snapshot = None   # the file apply() saved them to
        self.kind = None   # "grant" or "deny" for the ACL steps (see write_undo)


def _unhex(text):
    """findmnt -r writes a space or a backslash in a path as \\xNN."""
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)


def windows_mount_options(ctx):
    """-> {folder: the mount's live options} for each place a whole Windows drive is mounted: /mnt/c, and Docker Desktop's own copy of it under
    /mnt/wsl/docker-desktop-bind-mounts. Only a mount on the short HARMLESS_MOUNT list (program files, Windows itself, the GPU drivers) is left out; any other is checked. {} on a machine with no Windows drive."""
    rc, out = ctx.run(["findmnt", "-rn", "-t", WINDOWS_FS, "-o", "TARGET,OPTIONS"])
    found = {}
    if rc != 0:
        return found
    for line in out.splitlines():
        target, _, opts = line.partition(" ")
        if target.startswith("/") and ("path=" in opts or "aname=drvfs" in opts) and not HARMLESS_MOUNT.search(opts):
            found[_unhex(target)] = opts
    return found


def windows_mounts(ctx):
    return sorted(windows_mount_options(ctx))


def door_parent(mount):
    """-> the root-owned folder to deny the agent on for a drive that Docker Desktop mounts under /mnt/wsl (wsl.conf never reaches it), else None."""
    if not mount.startswith(DOOR_ROOT + "/"):
        return None
    first = mount[len(DOOR_ROOT) + 1:].split("/")[0]
    return DOOR_ROOT + "/" + first if first else None


def agent_can_open(ctx, path):
    """True when the agent can list or enter path, run as the agent (root only; the check-only run never asks)."""
    return any(ctx.run(["runuser", "-u", ctx.a.user, "--", "test", flag, path])[0] == 0 for flag in ("-r", "-x"))


def masks_cover(items):
    """True when mount option items give an owner-only umask: a umask of at least 077, and no umask, fmask or dmask anywhere that leaves group or other bits."""
    seen = False
    for item in items:
        key, _, val = item.strip().partition("=")
        key = key.strip().lower()
        if key in ("umask", "fmask", "dmask"):
            try:
                v = int(val.strip(), 8)
            except ValueError:
                return False
            if v & 0o077 != 0o077:
                return False
            seen = seen or key == "umask"
    return seen


def live_has_umask(opts):
    """True when a mount's live options (findmnt) already carry the owner-only umask: the mount was made after wsl.conf got the line."""
    return masks_cover(re.split(r"[;,]", opts))


def _conf_lines(text):
    return [x.rstrip("\r") for x in text.lstrip("﻿").split("\n")]


def _options_items(line):
    """-> the items of a wsl.conf `options = "a,b"` line, or None when the line is something else (a comment too)."""
    m = re.match(r"options\s*=\s*(.*)$", line.split("#", 1)[0].strip(), re.I)
    return [x.strip() for x in m.group(1).strip().strip("\"'").split(",") if x.strip()] if m else None


def _section(line):
    bare = line.split("#", 1)[0].strip()
    return bare[1:-1].strip().lower() if bare.startswith("[") and bare.endswith("]") else None


def wsl_conf_has_umask(text):
    """True when the [automount] section of a wsl.conf text has an options line that gives an owner-only umask."""
    section = None
    for line in _conf_lines(text):
        name = _section(line)
        if name is not None:
            section = name
        elif section == "automount":
            items = _options_items(line)
            if items is not None:
                return masks_cover(items)
    return False


def wsl_conf_with_umask(text):
    """-> (new text, None), or (None, why) when the file's [automount] options line sets a mask that leaves others access, which a person must settle."""
    out, section, added = [], None, False
    for line in _conf_lines(text):
        name = _section(line)
        if name is not None:
            if section == "automount" and not added:
                out.append('options = "%s"' % WINDOWS_MOUNT_OPTIONS)
                added = True
            section = name
        elif section == "automount":
            items = _options_items(line)
            if items is not None:
                if any(x.split("=")[0].strip().lower() in ("umask", "fmask", "dmask") for x in items):
                    return None, "its [automount] options line already sets a mask that leaves group or other access (%s)" % ",".join(items)
                line = 'options = "%s"' % ",".join(items + [WINDOWS_MOUNT_OPTIONS])
                added = True
        out.append(line)
    if section == "automount" and not added:
        out.append('options = "%s"' % WINDOWS_MOUNT_OPTIONS)
        added = True
    if not added:
        while out and not out[-1]:
            out.pop()
        out += ([""] if out else []) + ["[automount]", 'options = "%s"' % WINDOWS_MOUNT_OPTIONS]
    while out and not out[-1]:
        out.pop()
    return "\n".join(out) + "\n", None


def restart_pending(ctx, ask=True):
    """-> the automounted drives that wsl.conf closes but that were mounted before it did, so they stay open until WSL restarts. ask=True keeps only
    the drives the agent can really open (root only); the check-only run passes False and lists every drive whose live options lack the umask."""
    try:
        with open(os.path.join(ctx.a.etc_dir, "wsl.conf"), encoding="utf-8") as fh:
            set_up = wsl_conf_has_umask(fh.read())
    except (OSError, ValueError):
        return []
    return sorted(m for m, live in windows_mount_options(ctx).items()
                  if set_up and AUTOMOUNT_TARGET.match(m) and not live_has_umask(live) and (not ask or agent_can_open(ctx, m)))


def door_folders(doors):
    """-> the folders under /mnt/wsl the guard keeps the agent out of: Docker Desktop's own, always (it may be stopped while this runs), and any other found live."""
    return sorted(set(doors) | {os.path.join(DOOR_ROOT, DOOR_NAME)})


def door_guard_texts(folders, who):
    """-> {unit file name: its text}. A path unit watches /mnt/wsl and each folder; its service sets the deny entry only when it is missing, so its own write
    (which the watch sees as a change) ends the run at once and nothing loops. No start limit: a restart of Docker Desktop can fire it many times in a second."""
    # a folder made by someone else (the agent can write /mnt/wsl on some setups) is taken over by root first, and a link is never followed
    script = ('for d in "$$@"; do [ -d "$$d" ] && [ ! -L "$$d" ] || continue; [ -O "$$d" ] || chown -h root:root "$$d"; '
              'getfacl -P -p "$$d" 2>/dev/null | grep -qx "user:%s:---" || setfacl -P -m "u:%s:---" "$$d"; done' % (who, who))
    service = ("[Unit]\nDescription=Keep the lane account out of Docker Desktop's copy of the Windows drive\nStartLimitIntervalSec=0\n\n"
               "[Service]\nType=oneshot\nExecStart=/bin/sh -c '%s' sh %s\n\n[Install]\nWantedBy=multi-user.target\n" % (script, " ".join(folders)))
    watch = "".join("PathChanged=%s\n" % p for p in [DOOR_ROOT] + folders)
    path = ("[Unit]\nDescription=Watch for Docker Desktop making its copy of the Windows drive\n\n[Path]\n%sUnit=%s\n\n[Install]\nWantedBy=multi-user.target\n"
            % (watch, DOOR_GUARD + ".service"))
    return {DOOR_GUARD + ".service": service, DOOR_GUARD + ".path": path}


# removing the entry leaves a mask line behind; with no other named entry on the folder, drop the whole ACL so the folder is as it was before the install
DOOR_UNDO_ACL = ('[ -L "$2" ] && exit 0; setfacl -P -x "u:$1" "$2"; getfacl -P -p -c "$2" | grep -qE "^(user|group):[^:]+:" || setfacl -P -b "$2"')


def door_guard_step(ctx, folders, cannot_hold):
    """The deny on Docker Desktop's copy of the Windows drive. WSL wipes /mnt/wsl at every start and Docker Desktop makes the folder again, so an entry set
    once is gone at the next start: two systemd units set it again each time the folder appears."""
    who = ctx.a.user
    unit_dir = os.path.join(ctx.a.etc_dir, "systemd", "system")
    texts = door_guard_texts(folders, who)
    names = sorted(texts)
    files = {n: os.path.join(unit_dir, n) for n in names}

    def read(path):
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read()
        except (OSError, ValueError):
            return None

    def done():
        return (all(read(files[n]) == texts[n] for n in names)
                and all(ctx.run(["systemctl", "is-enabled", n])[0] == 0 for n in names)
                and all(ctx.has_entry(d, who, "") for d in folders if os.path.isdir(d)))

    def needs():
        if not os.path.isdir(SYSTEMD_RUN):
            return ("systemd is not process 1 on this machine, so nothing can set the deny on %s again at each WSL start; add `systemd=true` under [boot] "
                    "in /etc/wsl.conf by hand (a person's choice), restart WSL, then run this again" % ", ".join(folders))
        return cannot_hold()

    def do():
        ctx.do(["install", "-d", "-m", "0755", unit_dir])
        for n in names:
            ctx.do(["install", "-m", "0644", "/dev/stdin", files[n]], texts[n].encode())
        ctx.do(["systemctl", "daemon-reload"])
        ctx.do(["systemctl", "enable", "--now"] + names)
        for d in folders:   # the units set it too; this one makes the proof below independent of their timing
            if os.path.isdir(d):
                ctx.do(["setfacl", "-m", "u:%s:---" % who, d])

    undo = ([["systemctl", "disable", "--now"] + names, ["rm", "-f"] + [files[n] for n in names], ["systemctl", "daemon-reload"]]
            + [["sh", "-c", DOOR_UNDO_ACL, "sh", who, d] for d in folders])
    return Step("the agent is denied Docker Desktop's own copy of the Windows drive (%s); two systemd units (%s) set that again each time WSL or Docker Desktop "
                "makes the folder, so nothing needs running again after a restart" % (", ".join(folders), ", ".join(names)), done, do, undo, needs=needs)


def windows_steps(ctx):
    """The steps that close the Windows drives to the agent. Nothing on a machine with no Windows mount."""
    allm = windows_mounts(ctx)
    mounts = [m for m in allm if door_parent(m) is None]
    doors = sorted({door_parent(m) for m in allm} - {None})
    steps = []
    who = ctx.a.user

    def door_cannot_hold():
        for d in door_folders(doors):
            rc, out = ctx.run(["stat", "-f", "-c", "%T", d])
            if rc == 0 and out.strip() in NO_ACL_FS:
                return "%s is on a %s filesystem: ACLs cannot be set there, so the agent could read the Windows drive through it" % (d, out.strip())
        return None

    if doors or allm or os.path.isdir(DOOR_ROOT):
        steps.append(door_guard_step(ctx, door_folders(doors), door_cannot_hold))
    if not mounts:
        return steps
    conf = os.path.join(ctx.a.etc_dir, "wsl.conf")

    def read():
        try:
            with open(conf, encoding="utf-8") as fh:
                return fh.read()
        except FileNotFoundError:
            return ""
        except (OSError, ValueError) as exc:
            raise Stop("%s cannot be read as UTF-8 text (%s); fix it by hand, then run this again" % (conf, type(exc).__name__))

    def needs():
        text = read()
        _, why = wsl_conf_with_umask(text)
        return ("%s cannot be changed here: %s; set it to include %s by hand (a person's choice), then run this again" % (conf, why, WINDOWS_MOUNT_OPTIONS)) if why and not wsl_conf_has_umask(text) else None

    def do():
        bk = ctx.bk
        if not bk:
            raise Stop("no backup folder to keep the old %s in" % conf)
        before, after = os.path.join(bk, "wsl.conf.before"), os.path.join(bk, "wsl.conf.after")
        if os.path.exists(conf):
            ctx.do(["cp", "-a", conf, before])
        else:
            ctx.do(["install", "-m", "0600", "/dev/null", before + ".absent"])
        new, why = wsl_conf_with_umask(read())
        if why:
            raise Stop("%s: %s" % (conf, why))
        target = os.path.realpath(conf)   # a link stays a link; the new file is written beside the real one and moved over it, never half-written
        tmp = target + ".afa-agent-new"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(new)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
        ctx.do(["cp", "-a", target, after])

    def undo():
        if not ctx.bk:
            return []
        before, after = os.path.join(ctx.bk, "wsl.conf.before"), os.path.join(ctx.bk, "wsl.conf.after")
        # puts the old file back only when the file is still exactly what this install wrote; a later edit by the owner is left alone and said so
        script = ('if [ -f "$1" ] && cmp -s "$3" "$2"; then cp -a "$1" "$2"; elif [ -f "$1.absent" ] && cmp -s "$3" "$2"; then rm -f "$2"; '
                  'else echo "wsl.conf was changed after this install; left alone: take umask=077 out of its [automount] options by hand"; fi')
        return [["sh", "-c", script, "sh", before, conf, after]]

    steps.append(Step("the agent cannot read the Windows drive (%s): %s gets the mount option %s, so only the owner reads it; it applies after `wsl --shutdown` from Windows"
                      % (", ".join(mounts), conf, WINDOWS_MOUNT_OPTIONS), lambda: wsl_conf_has_umask(read()), do, undo, needs=needs))
    return steps


def never_ok(ctx, path):
    """True when path is not a place the agent must get no entry on."""
    for n in NEVER:
        root = ctx.p(n)
        if path == root or path.startswith(root + os.sep):
            return False
    return True


def acl_steps(ctx):
    a, who, owner = ctx.a, ctx.a.user, ctx.a.owner
    steps = []
    trav = [ctx.p(r) for r in OWNER_TRAVERSE]
    rw = [ctx.p(r) for r in OWNER_RW]
    ro = [ctx.p(r) for r in OWNER_RO]
    for path in trav + rw + ro:
        assert never_ok(ctx, path), path

    def apply_trav():
        for path in trav:
            ctx.do(["setfacl", "-m", "u:%s:--x" % who, path])

    steps.append(Step("the agent may walk through the owner's home, .claude and .claude/state (x only)",
                      lambda: all(ctx.has_entry(p, who, "x") for p in trav), apply_trav, [["setfacl", "-x", "u:" + who, p] for p in trav],
                      acl=[(p, False) for p in trav]))

    def apply_rw():
        for path in rw:
            ctx.do(["setfacl", "-R", "-m", "u:%s:rwX,u:%s:rwX" % (who, owner), path])
            ctx.do(["setfacl", "-R", "-d", "-m", "u:%s:rwX,u:%s:rwX" % (who, owner), path])

    steps.append(Step("the agent may read and write the lanes folder, and nothing under ~/repos (default entries so both users can use new files)",
                      lambda: all(ctx.has_entry(p, who, "rwx") and ctx.has_entry(p, who, "rwx", True) for p in rw), apply_rw,
                      [c for p in rw for c in (["setfacl", "-R", "-x", "u:" + who, p], ["setfacl", "-R", "-d", "-x", "u:" + who, p])],
                      acl=[(p, True) for p in rw]))

    def apply_ro():
        for path in ro:
            ctx.do(["setfacl", "-R", "-m", "u:%s:r-X" % who, path])

    steps.append(Step("the agent may only read scripts, hooks, commands, skills and agents",
                      lambda: all(ctx.has_entry(p, who, "rx") for p in ro), apply_ro, [["setfacl", "-R", "-x", "u:" + who, p] for p in ro],
                      acl=[(p, True) for p in ro]))

    # An earlier version of this installer gave the agent read-write on ~/repos, recursively and as a default. Taking "repos" out of the grant list is not
    # enough on an upgrade: those entries stay on every file and folder below it (a clone's .git/hooks and .git/config among them), so strip them first.
    # -P: a physical walk, never through a symlink (the folder below was once the agent's to change).
    old_repos = ctx.p("repos")

    def leftover_repos_grants():
        if not os.path.isdir(old_repos):
            return False
        if not ctx.user_exists():
            return False   # an entry for a login that does not exist prints as a number and never matches; and the walk below is what made the check hang on a big ~/repos
        # -s skips files that only have the basic entries; the walk is bounded (a big ~/repos holds hundreds of thousands of files), and a scan that does not
        # finish counts as "not proven clean": the step then runs, and removing an entry that is not there is harmless
        # The same time as the other walk (10 s for the check, 180 s for --apply, --scan-seconds N for either): a fixed 10 s here left this step "will be
        # done" for ever on a big ~/repos (the walk takes about 80 s on the tower), and the apply's own re-check of it then failed.
        rc, out = ctx.run(["timeout", str(ctx.scan_budget()), "getfacl", "-R", "-s", "-p", old_repos])
        if rc == 124:
            return True
        for line in out.splitlines():
            parts = line.strip().split(":")
            if parts and parts[0] == "default":
                parts = parts[1:]
            if len(parts) >= 3 and parts[0] == "user" and parts[1] == who and set(parts[2].split()[0] if parts[2].split() else "") & set("rwx"):
                return True
        denied = re.compile(r"^getfacl: (.+): Permission denied$")
        if rc != 0 and ctx.euid != 0 and LAST_ERRS and all((m := denied.match(e)) and (os.path.normpath(m.group(1)) + "/").startswith(old_repos.rstrip("/") + "/") for e in LAST_ERRS):
            # the check-only run is the owner's, and getfacl exits 1 for every folder the owner may not enter (a root-owned mode 700 folder inside
            # one repo: its own tool cache). Each error line must be exactly "getfacl: <path>: Permission denied" for a path under ~/repos; anything
            # else stays "not proven". Everything it could read shows no grant, so this is clean for the preflight only: the apply runs as root, reads
            # all of it and decides for itself. The 14 Dec bed found this: the step stayed "will be done" forever and the reown never reached OK.
            return False
        return rc != 0

    def strip_repos_grants():
        ctx.do(["setfacl", "-R", "-P", "-x", "u:" + who, old_repos])
        ctx.do(["setfacl", "-R", "-P", "-d", "-x", "u:" + who, old_repos])

    if os.path.isdir(old_repos):
        steps.append(Step("the agent keeps no grant left by an earlier install anywhere under the owner's ~/repos", lambda: not leftover_repos_grants(), strip_repos_grants))

    # The home's x-only entry lets "other" modes (755, 644) reach these, so each existing one gets an explicit deny for the agent.
    deny = [ctx.p(r) for r in NEVER if os.path.lexists(ctx.p(r))]

    def apply_deny():
        for path in deny:
            ctx.do(["setfacl", "-m", "u:%s:---" % who, path])

    def deny_cannot_hold():
        """A denial is an ACL entry, and some filesystems (a Windows drive under WSL, FAT, NTFS, SMB, FUSE) cannot hold one: setfacl fails there, or a
        link in the home leads onto one (~/.aws -> /mnt/c/Users/<login>/.aws). Say so before anything is changed, naming the path and where it really is."""
        bad = []
        for path in deny:
            real = os.path.realpath(path)
            rc, out = ctx.run(["stat", "-f", "-c", "%T", real])
            kind = out.strip()
            if rc == 0 and kind in NO_ACL_FS:
                bad.append("%s%s is on a %s filesystem" % (path, " (a link to %s)" % real if real != path else "", kind))
        if not bad:
            return None
        return ("%s: ACLs cannot be set there, so the agent could read it whatever this script does. Move it into the home folder, or remove the link, then run "
                "this again (a person's choice: it is the owner's own data)" % "; ".join(bad))

    steps.append(Step("the agent is denied the places it must never read (meetings, settings.json, the no-AI wall, keys)",
                      lambda: all(ctx.has_entry(p, who, "") for p in deny), apply_deny, [["setfacl", "-x", "u:" + who, p] for p in deny],
                      needs=deny_cannot_hold, acl=[(p, False) for p in deny]))

    # The same leak applies to everything else the agent can now walk past: a 644 file in the home, ~/.claude or ~/.claude/state (hub-inbox.md, history,
    # transcripts) is readable by name. Deny each existing child the agent has no grant on, and set a default deny so new ones inherit it.
    keep = {"": {".claude"}, ".claude": {"scripts", "hooks", "commands", "skills", "agents", "state"}, os.path.join(".claude", "state"): {"lanes"}}
    folders = [ctx.p(d) for d in keep]
    kids = []
    for d, ok_names in keep.items():
        base = ctx.p(d)
        try:
            names = sorted(os.listdir(base))
        except OSError:
            names = []
        for n in names:
            path = os.path.join(base, n)
            if n in ok_names or path in deny or os.path.islink(path):
                continue
            kids.append(path)

    def apply_kids():
        for path in kids:
            ctx.do(["setfacl", "-m", "u:%s:---" % who, path])
        for path in folders:
            # a default ACL ignores the umask, so name every default entry: new files get owner-only (no group, no other), never wider than before
            ctx.do(["setfacl", "-d", "-m", "u::rwx,g::---,o::---,u:%s:---" % who, path])

    steps.append(Step("the agent is denied every other file in the home, ~/.claude and ~/.claude/state, and new ones inherit the denial",
                      lambda: all(ctx.has_entry(p, who, "") for p in kids) and all(ctx.has_entry(p, who, "", True) for p in folders), apply_kids,
                      [["setfacl", "-x", "u:" + who, p] for p in kids]
                      + [["setfacl", "-k", p] if not ctx.acl(p, True) else ["setfacl", "-d", "-x", "u:" + who, p] for p in folders],
                      acl=[(p, False) for p in kids + folders]))
    for s in steps[:3]:
        s.kind = "grant"
    for s in steps[3:]:
        s.kind = "deny"
    return steps


def build_steps(ctx):
    a = ctx.a
    who, grp, owner = a.user, a.group, a.owner
    ah = ctx.agent_home()
    state = {"made_group": False, "made_user": False, "owner_added": False}
    steps = []

    def ids_note():
        """-> the sentence naming why no free numbers can be picked, or None. Asked by the check-only run, so it comes before anything changes."""
        try:
            ctx.pick_ids()
        except Stop as exc:
            return str(exc)
        return None

    def make_group():
        ctx.do(["groupadd", "-g", str(ctx.pick_ids()[1]), grp])
        state["made_group"] = True

    steps.append(Step("group %s" % grp, ctx.group_exists, make_group, [["groupdel", grp]], needs=ids_note))

    def make_user():
        uid, gid = ctx.pick_ids()
        ctx.do(["useradd", "-m", "-u", str(uid), "-d", ah, "-s", "/bin/bash", "-g", grp, who])
        state["made_user"] = True

    steps.append(Step("account %s (no sudo, no docker group)" % who, ctx.user_exists, make_user, [["userdel", who]], needs=ids_note))

    def agent_numbers():
        """-> (uid, gid) of the account that exists, or None."""
        rc, out = ctx.run(["getent", "passwd", who])
        rg, og = ctx.run(["getent", "group", grp])
        try:
            return int(out.split(":")[2]), int(og.split(":")[2]) if rg == 0 else -1
        except (IndexError, ValueError):
            return None

    def collision_note():
        """-> the sentence naming the files an account made earlier already owns, with the one command that gives them back, or None. Walks the home once."""
        if "collision" not in state:
            state["collision"] = collision_text()
        return state["collision"]

    def collision_text():
        nums = agent_numbers()
        if nums is None:
            return None
        paths, complete = ctx.collisions(*nums)
        if not paths:
            return None if complete else ("could not finish reading %s in %d seconds to see whether files there already carry %s's number; run this again with --scan-seconds N "
                                          "(the whole home takes up to a minute or two) or `sudo python3 -I install_agent_account.py --apply`" % (ctx.home, ctx.scan_budget(), who))
        shown = lambda x: x.encode("unicode_escape").decode("ascii")
        fix = ("sudo find -P %s -xdev -path %s -prune -o -user %s -exec chown -h %s {} +" % (shlex.quote(ctx.home), shlex.quote(ctx.lanes_dir()), shlex.quote(who), shlex.quote(owner)))
        return ("%s%d file(s) under %s already carry the number of %s (uid %d, gid %d) and so belong to it, e.g. %s. They are not its own: an account made on a free number "
                "owns none. Give them back with `%s` (changes only those files), then run this again" % ("" if complete else "at least ", len(paths), ctx.home, who, nums[0], nums[1], shown(paths[0]), fix))

    steps.append(Step("no file that already existed in the owner's home carries the agent's number", lambda: collision_note() is None or not ctx.user_exists(),
                      lambda: None, needs=collision_note))

    def add_owner():
        ctx.do(["usermod", "-aG", grp, owner])
        state["owner_added"] = True

    steps.append(Step("%s is in group %s" % (owner, grp), lambda: grp in ctx.groups_of(owner), add_owner, [["gpasswd", "-d", owner, grp]]))
    steps += acl_steps(ctx)
    steps += windows_steps(ctx)

    def links_done():
        # The agent's ~/.claude is its own (mode 700): the owner's check-only run cannot look inside it. It cannot see a missing link either, so it takes the
        # folder's presence for the answer; the run as root (the install, and the proof at its end) looks for real.
        agent_claude = os.path.join(ah, ".claude")
        if ctx.euid != 0 and os.path.isdir(agent_claude) and not os.access(agent_claude, os.X_OK):
            return True
        return all(os.path.islink(os.path.join(ah, ".claude", n)) for n in LINKS)

    def no_symlink_dirs(path):
        """Root works inside the agent's home, which the agent controls: refuse when a folder on the way to path (path itself too) is a symlink."""
        rel = os.path.relpath(path, ah)
        cur = ah
        for part in [""] + [x for x in rel.split(os.sep) if x]:
            cur = os.path.join(cur, part) if part else cur
            if os.path.islink(cur):
                raise Stop("%s is a symlink; the installer will not work through it as root" % cur)

    def make_links():
        no_symlink_dirs(os.path.join(ah, ".claude"))
        ctx.do(["install", "-d", "-m", "0700", "-o", who, "-g", grp, os.path.join(ah, ".claude")])
        for n in LINKS:
            link = os.path.join(ah, ".claude", n)
            if os.path.lexists(link) and not os.path.islink(link):
                raise Stop("%s exists and is not a link; the installer will not replace it" % link)
            ctx.do(["ln", "-sfn", ctx.p(os.path.join(".claude", n)), link])
            ctx.do(["chown", "-h", "%s:%s" % (who, grp), link])

    steps.append(Step("the agent's ~/.claude links to the owner's scripts, hooks, commands, skills, agents and state", links_done, make_links))

    # Jonathan, 13 Dec 2026: no read-write on ~/repos. Each lane clones its repo into the agent's own folder, so the agent never touches the owner's clones.
    mine = os.path.join(ah, "repos")

    def repos_done():
        rc, out = ctx.run(["stat", "-c", "%U %a", mine])
        parts = out.split()
        return rc == 0 and len(parts) == 2 and parts[0] == who and parts[1] == "700" and not os.path.islink(mine)

    def make_repos():
        # The agent makes its own folder as itself: root never follows a path inside a home the agent controls (it could swap a folder for a link between the check and the call).
        no_symlink_dirs(mine)
        ctx.do(["runuser", "-u", who, "--", "mkdir", "-p", "-m", "0700", mine])
        ctx.do(["runuser", "-u", who, "--", "chmod", "0700", mine])

    steps.append(Step("the agent has its own repos folder (%s) for the clones its lanes work in" % mine, repos_done, make_repos))

    lanes = ctx.p(os.path.join(".claude", "state", "lanes"))
    def lanes_done():
        rc, out = ctx.run(["stat", "-c", "%G %a", lanes])
        parts = out.split()
        return rc == 0 and len(parts) == 2 and parts[0] == grp and len(parts[1]) == 4 and parts[1][0] in "2367"

    def lanes_set():
        ctx.do(["chgrp", grp, lanes])
        ctx.do(["chmod", "g+s", lanes])

    try:
        st0 = os.stat(lanes)
        lanes_undo = [["chgrp", str(st0.st_gid), lanes]] + ([] if st0.st_mode & 0o2000 else [["chmod", "g-s", lanes]])
    except OSError:
        lanes_undo = []
    steps.append(Step("the lanes folder is set-group-id %s" % grp, lanes_done, lanes_set, lanes_undo))

    conf = os.path.join(a.etc_dir, "tmpfiles.d", "afa-agent.conf")
    conf_text = "d %s 2770 %s %s -\n" % (a.run_dir, who, grp)

    def dirs_done():
        return os.path.isdir(a.spool_dir) and os.path.isfile(conf)

    def make_dirs():
        ctx.do(["install", "-d", "-m", "2770", "-o", owner, "-g", grp, a.spool_dir])
        ctx.do(["install", "-d", "-m", "0755", os.path.join(a.etc_dir, "tmpfiles.d")])
        ctx.do(["install", "-m", "0644", "/dev/stdin", conf], conf_text.encode())
        if a.make_run_dir:
            ctx.do(["install", "-d", "-m", "2770", "-o", who, "-g", grp, a.run_dir])

    steps.append(Step("a spool folder %s and a %s folder (tmpfiles.d keeps it after a reboot)" % (a.spool_dir, a.run_dir), dirs_done, make_dirs,
                      [["rm", "-f", conf], ["rmdir", a.spool_dir]]
                      # a folder this step had to make comes away again, when it is empty (rmdir never removes a folder with anything in it)
                      + [["rmdir", d] for d in (os.path.dirname(a.spool_dir), os.path.dirname(conf), a.run_dir) if a.make_run_dir or d != a.run_dir
                         if not os.path.exists(d)]))

    if a.token_file is not None:
        hosts = os.path.join(ah, ".config", "gh", "hosts.yml")

        def token_done():
            return os.path.isfile(hosts)

        def put_token():
            token = read_token(a.token_file)
            no_symlink_dirs(hosts)
            ctx.do(["install", "-d", "-m", "0700", "-o", who, "-g", grp, os.path.join(ah, ".config")])
            ctx.do(["install", "-d", "-m", "0700", "-o", who, "-g", grp, os.path.dirname(hosts)])
            ctx.do(["install", "-m", "0600", "-o", who, "-g", grp, "/dev/stdin", hosts],
                   ("github.com:\n    oauth_token: %s\n    git_protocol: https\n" % token).encode())

        steps.append(Step("the agent's own GitHub token in its gh config (0600; never printed)", token_done, put_token, [["rm", "-f", hosts]]))

    if not a.no_docker:
        shim = os.path.join(ah, ".local", "bin", "docker")

        checked = []   # podman_problem runs podman once, however often the check and the install ask

        def containers_need():
            if not checked:
                checked.append(podman_problem(ctx))
            return checked[0]

        def containers_done():
            try:
                return not os.path.islink(shim) and open(shim, encoding="utf-8").read() == DOCKER_SHIM   # an older command is written again
            except OSError:
                return False

        def containers_set():
            if ctx.run(["grep", "-q", "^%s:" % who, a.subuid_file])[0] != 0:
                first = free_subid_range(a.subuid_file)   # never the owner's range: two accounts sharing ids could read each other's container files
                ctx.do(["usermod", "--add-subuids", "%d-%d" % (first, first + SUBID_COUNT - 1), "--add-subgids", "%d-%d" % (first, first + SUBID_COUNT - 1), who])
            no_symlink_dirs(shim)   # root writes inside the agent's home, which the agent controls (security review of the push)
            for d in (os.path.join(ah, ".local"), os.path.dirname(shim)):   # one by one: install -d would leave the parent owned by root, and podman keeps its images in ~/.local/share
                ctx.do(["install", "-d", "-m", "0755", "-o", who, "-g", grp, d])
            ctx.do(["install", "-m", "0755", "-o", who, "-g", grp, "/dev/stdin", shim], DOCKER_SHIM.encode())   # last, so a half-done step is not called done

        steps.append(Step("rootless containers for the agent: podman as %s, and a docker command in %s (its own image store; the owner's Docker Desktop engine stays out of reach)"
                          % (who, os.path.dirname(shim)), containers_done, containers_set, [["rm", "-f", shim]], needs=containers_need))
    return steps, state


def _subid_ranges(path):
    """-> [(first, last)] for every `login:first:count` line of a subuid or subgid file; [] when it is missing."""
    found = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                parts = line.strip().split(":")
                if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                    found.append((int(parts[1]), int(parts[1]) + int(parts[2]) - 1))
    except OSError:
        pass
    return found


def free_subid_range(subuid_file, count=SUBID_COUNT, start=SUBID_START):
    """-> the first id of a run of `count` ids that no line of the subuid file or its subgid twin uses. Debian's own useradd picks one of these when the
    file has room; this is the fallback for a file it could not write, and it never gives back the owner's range (the old fixed 100000-165535 did)."""
    twin = subuid_file[:-len("subuid")] + "subgid" if subuid_file.endswith("subuid") else subuid_file
    taken = sorted(_subid_ranges(subuid_file) + _subid_ranges(twin))
    first = start
    for lo, hi in taken:
        if lo < first + count and hi >= first:
            first = hi + 1
    return first


def podman_problem(ctx):
    """-> None when rootless podman starts for the owner, or the sentence naming why it does not. `podman info` runs as the owner in a throwaway home and
    runtime folder, so nothing is left behind: it is the agent's podman on the same kernel (user namespaces), the same newuidmap and newgidmap and the same
    subuid file, which is where an install fails late. The check-only run and --apply's first look both ask, so the answer comes before anything changes."""
    scratch = tempfile.mkdtemp(prefix="afa-podman-check-")
    try:
        os.chmod(scratch, 0o700)
        argv = ["timeout", str(PODMAN_CHECK_SECONDS), "env", "HOME=" + scratch, "XDG_RUNTIME_DIR=" + scratch, "podman", "--log-level=error", "info"]
        if ctx.euid == 0:
            os.chown(scratch, ctx.uid, ctx.gid)
            argv = ["runuser", "-u", ctx.a.owner, "--"] + argv
        rc, _ = ctx.run(argv)
        if rc == 0:
            return None
        why = LAST_ERR if ctx.run is real_runner else ""
        if rc == 124:
            return "rootless podman gave no answer in %d seconds as %s (`podman info` in a throwaway home); the agent's would hang the same way" % (PODMAN_CHECK_SECONDS, ctx.a.owner)
        return ("rootless podman does not start as %s%s (`podman info` in a throwaway home, exit %d); the agent's podman needs the same kernel user namespaces, "
                "newuidmap and subuid file, so fix that first" % (ctx.a.owner, ": " + why if why else "", rc))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def read_token(src):
    """The token from a file, or standard input for '-'; one line, no spaces. Never printed."""
    text = sys.stdin.read() if src == "-" else open(src, encoding="utf-8").read()
    t = text.strip()
    if not t or len(t.split()) != 1:
        raise Stop("the token file must hold one token and nothing else")
    return t


def windows_proof(ctx):
    """-> (passed, total, problems) for the Windows drives, taken as the agent. A drive that wsl.conf closes but that was mounted before the line was added
    passes while WSL has not restarted (restart_pending says which); a drive that is open although its live options carry the umask, or that no line of
    wsl.conf covers (Docker Desktop's own copy, an fstab mount), is a problem."""
    ok, n, probs = 0, 0, []
    pending = set(restart_pending(ctx))
    for mount, live in sorted(windows_mount_options(ctx).items()):
        n += 1
        if not agent_can_open(ctx, mount):
            ok += 1
        elif mount in pending:
            ok += 1
        elif live_has_umask(live):
            probs.append("the agent can read the Windows drive %s although it is mounted owner-only (an fstab entry or another mask is opening it)" % mount)
        else:
            probs.append("the agent can read the Windows drive %s (and all of the owner's Windows home)" % mount)
    for folder in door_folders(sorted({door_parent(m) for m in windows_mount_options(ctx)} - {None})):
        if os.path.isdir(folder):   # the folder itself, mounted over or not: the deny entry must stop the agent at its door
            n += 1
            if agent_can_open(ctx, folder):
                probs.append("the agent can open %s (Docker Desktop's copy of the Windows drive)" % folder)
            else:
                ok += 1
    return ok, n, probs


def proof(ctx):
    """-> (passed, total, problems): the agent's view, taken by running commands as the agent."""
    who = ctx.a.user
    probs, ok, n = [], 0, 0

    def as_agent(argv):
        return ctx.run(["runuser", "-u", who, "--"] + argv)[0]

    for rel in NEVER:
        path = ctx.p(rel)
        if not os.path.lexists(path):
            continue
        n += 1
        if as_agent(["test", "-r", path]) == 0:
            probs.append("the agent can read %s" % path)
        else:
            ok += 1
    for path in [ctx.p(r) for r in PROTECTED] + [p for p in SYSTEM_PROTECTED]:
        if not os.path.lexists(path):
            continue
        n += 1
        if as_agent(["test", "-w", path]) == 0:
            probs.append("the agent can write %s" % path)
        else:
            ok += 1
    w_ok, w_n, w_probs = windows_proof(ctx)
    ok, n, probs = ok + w_ok, n + w_n, probs + w_probs
    own = os.path.join(ctx.agent_home(), "repos")
    probe = os.path.join(own, ".afa-agent-probe-%d" % os.getpid())
    n += 1
    if as_agent(["mkdir", probe]) == 0 and as_agent(["rmdir", probe]) == 0:
        ok += 1
    else:
        probs.append("the agent cannot write in its own repos folder %s" % own)
        ctx.run(["rmdir", probe])
    n += 1
    bad = [g for g in ctx.groups_of(who) if g in FORBIDDEN_GROUPS]
    if bad:
        probs.append("the agent is in the group %s" % ", ".join(bad))
    else:
        ok += 1
    if not ctx.a.no_docker:
        n += 1
        shim = os.path.join(ctx.agent_home(), ".local", "bin", "docker")
        # The proof never runs a program the agent can rewrite: the shim's text is compared with ours, and the fixed system podman is what runs as the agent.
        try:
            shim_ok = not os.path.islink(shim) and open(shim).read() == DOCKER_SHIM
        except OSError:
            shim_ok = False
        rc, _ = ctx.run(["runuser", "-u", who, "--", "sh", "-c", PODMAN_RUN_SH + '; exec podman --log-level=error info'])   # the shim's own runtime folder
        if shim_ok and rc == 0:
            ok += 1
        elif not shim_ok:
            probs.append("the agent's docker command (%s) is missing or was changed" % shim)
        else:
            why = LAST_ERR if ctx.run is real_runner else ""
            probs.append("podman does not answer as %s%s (exit %d); run `podman info` as %s to see why" % (who, ": " + why if why else "", rc, who))
    return ok, n, probs


def restart_lines(ctx, ask=True):
    return ["WSL RESTART NEEDED: the agent %s read %s (all of the owner's Windows home) until WSL restarts; close every lane, run `wsl --shutdown` in "
            "Windows, open WSL again, then run this script once more to prove it" % ("can still" if ask else "may still", m) for m in restart_pending(ctx, ask)]


def facts(ctx, steps):
    rows, problems = [], []
    bad = [g for g in ctx.groups_of(ctx.a.user) if g in FORBIDDEN_GROUPS]
    if bad:
        problems.append("%s is already in the group %s; this account must have no sudo and no docker" % (ctx.a.user, ", ".join(bad)))
    left = 0
    for s in steps:
        done = s.done()
        if not done:
            left += 1
        note = s.needs() if s.needs and not done else None
        if note and note not in problems:
            problems.append(note)
        rows.append((s.name, "done" if done else "will be done"))
    return rows, problems, ("installed" if left == 0 and not problems else "ready")


def write_backup(ctx, steps):
    a = ctx.a
    base = os.path.join(a.backup_root, "afa-agent-account-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    bk, n = base, 0
    while True:
        try:
            os.makedirs(bk, mode=0o700, exist_ok=False)
            break
        except FileExistsError:
            n += 1
            bk = "%s-%d" % (base, n)
    os.chmod(bk, 0o700)
    lines = []
    for rel in OWNER_TRAVERSE + OWNER_RW + OWNER_RO:
        path = ctx.p(rel)
        lines.append("== %s\n%s\n" % (path, "\n".join(ctx.acl(path)) + "\n== default\n" + "\n".join(ctx.acl(path, True))))
    with open(os.path.join(bk, "acl-before.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return bk


def save_acls(ctx, bk, number, step):
    """Before an ACL step changes anything, save every ACL, default ACL, owner, group and mode it will touch. Taking the named entries away again is not
    enough: setfacl leaves the mask behind, and the mask is the group part of the mode (a 755 folder reads 775), and a default ACL keeps its base lines."""
    if not step.acl:
        return
    text = []
    for path, recursive in step.acl:
        rc, out = ctx.run(["getfacl", "-p", "-P"] + (["-R"] if recursive else []) + [path])
        if rc != 0:
            raise Stop("could not record the ACLs of %s before changing them (getfacl exit %d)" % (path, rc))
        text.append(out)
    step.snapshot = os.path.join(bk, "acl-step-%d.txt" % number)
    with open(step.snapshot, "w", encoding="utf-8") as fh:
        fh.write("\n".join(text) + "\n")
    os.chmod(step.snapshot, 0o600)


SAFE_RESTORE_PY = r'''
import os, sys
snap, out, roots = sys.argv[1], sys.argv[2], [os.path.normpath(r) for r in sys.argv[3:]]
def safe(path):
    if "\\" in path:   # getfacl writes an odd character as a backslash escape, which setfacl decodes: a name we cannot match one for one is never restored
        return False
    path = os.path.normpath(path)
    for root in roots:
        if path == root or path.startswith(root + os.sep):
            if os.path.islink(root):
                return False
            cur = root
            for part in [p for p in path[len(root):].split(os.sep) if p]:
                cur = os.path.join(cur, part)
                if os.path.islink(cur):
                    return False
            if not os.path.lexists(path):
                return False
            try:
                st = os.lstat(path)
            except OSError:
                return False
            # a file with a second hard link could be one the agent linked in from elsewhere
            return not (os.path.isfile(path) and st.st_nlink > 1)
    return False
keep = []
for block in open(snap, encoding="utf-8").read().split("\n\n"):
    head = [l for l in block.splitlines() if l.startswith("# file: ")]
    if head and safe(head[0][len("# file: "):]):
        keep.append(block)
with open(out, "w", encoding="utf-8") as fh:
    fh.write("\n\n".join(keep) + "\n\n")
os.chmod(out, 0o600)
'''


def write_undo(bk, ctx, steps, state):
    q = shlex.quote
    lines = ["#!/usr/bin/env bash", "# Puts back what install_agent_account.py --apply changed. Run as root. The agent's home folder is kept.", "set -u"]
    # The restore steps below name paths inside folders the agent can write. A running agent could swap one for a link between the check and the restore.
    who = ctx.a.user
    # So the account's processes (a lane, or the idle helpers rootless podman leaves behind) are stopped first; the account is about to go.
    # An account this installer made is locked first (no new login, no new linger), then its processes are killed until none is left.
    if state["made_user"]:
        lines.append("if getent passwd %s >/dev/null; then usermod -L %s 2>/dev/null; loginctl disable-linger %s 2>/dev/null; fi" % (q(who), q(who), q(who)))
    lines.append("if getent passwd %s >/dev/null; then for _ in 1 2 3 4 5 6 7 8 9 10; do loginctl terminate-user %s 2>/dev/null; pkill -KILL -u %s 2>/dev/null; "
                 "pgrep -u %s >/dev/null 2>&1 || break; sleep 1; done; fi" % (q(who), q(who), q(who), q(who)))
    # Still running after all that: restoring now could race it, so stop here; nothing has been changed yet.
    lines.append("if getent passwd %s >/dev/null && pgrep -u %s >/dev/null 2>&1; then echo 'a process of %s is still running; stop it, then run this again'; exit 1; fi" % (q(who), q(who), who))
    # Fail closed: a deny is taken away only when every grant is taken away in the same undo. A re-run that fails after the first run's grants are
    # in place must not leave the agent with those grants and no denies.
    all_grants = sum(1 for s in steps if s.kind == "grant") == 3
    for s in reversed(steps):
        if s.kind == "deny" and not all_grants:
            lines.append("# kept: %s (the grants it guards are not undone by this run)" % s.name)
            continue
        for argv in (s.undo() if callable(s.undo) else s.undo):
            if argv[0] in ("groupdel",) and not state["made_group"]:
                continue
            if argv[0] == "userdel" and not state["made_user"]:
                continue
            if argv[0] == "gpasswd" and not state["owner_added"]:
                continue
            lines.append("%s || true" % " ".join(q(x) for x in argv))
        if s.snapshot:
            # undo runs as root, and the agent can write inside the lanes folder: a path it has since replaced with a link must not be restored by name
            # (that would change the owner, mode and ACL of whatever the link points at). The filter drops every such stanza first.
            roots = [p for p, _ in s.acl]
            lines.append("python3 -I -c %s %s %s %s || true" % (q(SAFE_RESTORE_PY), q(s.snapshot), q(s.snapshot + ".safe"), " ".join(q(r) for r in roots)))
            lines.append("setfacl --restore=%s || true" % q(s.snapshot + ".safe"))
    lines.append("echo undone")
    path = os.path.join(bk, "undo.sh")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(path, 0o700)
    return path


def agent_made_under_repos(ctx):
    """-> warning lines (empty when none): files under the owner's ~/repos that the agent owns, left by an earlier install that let it write there.
    Stripping its grant does not make what it wrote trustworthy: a hook or config the agent planted in a clone runs as the owner. Read-only, never changes a file."""
    old = ctx.p("repos")
    if not os.path.isdir(old):
        return []
    rc, out = ctx.run(["find", "-P", old, "-user", ctx.a.user, "-print0"])
    mine = [x for x in out.split("\0") if x]   # NUL-split: a file name can hold a newline, and the agent chose these names
    if rc != 0 and not mine:
        return ["WARNING: could not scan %s for files %s wrote there; run `find -P %s -user %s` by hand and review what it lists" % (old, ctx.a.user, old, ctx.a.user)]
    if not mine:
        return []

    def shown(x):
        return x.encode("unicode_escape").decode("ascii")   # control characters and non-ASCII show as \n, \x1b, \u202e: a name cannot fake a line of this report

    odd = [x for x in mine if shown(x) != x]
    risky = [x for x in mine if "/.git/hooks/" in x or x.endswith("/.git/config") or x.endswith("/.gitmodules")]
    lines = ["WARNING: %d file(s) under %s belong to %s (written while an earlier install let it write there). Review them before running git in those clones:" % (len(mine), old, ctx.a.user)]
    if rc != 0:
        lines.append("  The scan was incomplete (find exit %d): run `find -P %s -user %s` by hand for the rest." % (rc, old, ctx.a.user))
    if odd:
        lines.append("  %d name(s) hold control or non-ASCII characters (shown escaped); treat them as suspect." % len(odd))
    pick = (risky or mine)
    lines += ["  " + shown(x) for x in pick[:200]]
    if len(pick) > 200:
        lines.append("  ... and %d more (find -P %s -user %s)" % (len(pick) - 200, old, ctx.a.user))
    return lines


def say(text):
    print(text, flush=True)


def apply(ctx, steps, state):
    bk = write_backup(ctx, steps)
    ctx.bk = bk
    say("backup and undo.sh: %s" % bk)
    ran = []   # only what this run did: an undo never removes what an earlier run installed
    undo = write_undo(bk, ctx, ran, state)
    try:
        for i, s in enumerate(steps, 1):
            if s.done():
                continue
            if s.needs and s.needs():
                raise Stop(s.needs())
            say("step %d of %d: %s" % (i, len(steps), s.name))
            ran.append(s)
            save_acls(ctx, bk, i, s)
            write_undo(bk, ctx, ran, state)   # before the step runs, so a crash or a timeout in it still leaves an undo
            s.do()
        undo = write_undo(bk, ctx, ran, state)
        ok, n, probs = proof(ctx)
        if probs:
            raise Stop("; ".join(probs))
    except (Stop, OSError, subprocess.SubprocessError, AssertionError, KeyboardInterrupt) as exc:
        write_undo(bk, ctx, ran, state)
        rc = subprocess.run(["bash", os.path.join(bk, "undo.sh")], capture_output=True).returncode if ctx.a.run_undo else 0
        say("AGENT ACCOUNT FAILED %s after undoing itself%s" % (str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__, "" if rc == 0 else " (undo.sh exit %d)" % rc))
        return 1
    say("AGENT ACCOUNT OK %d/%d proved; undo: sudo bash %s" % (ok, n, undo))
    for line in agent_made_under_repos(ctx):
        say(line)
    for line in restart_lines(ctx):
        say(line)
    say("Once, as you: run `bash %s/agent_claude_login.sh` (a person's step; it gives %s its own Claude Code, then opens a browser sign-in)"
        % (os.path.dirname(os.path.abspath(__file__)), ctx.a.user))
    return 0


def main(argv=None, runner=None, geteuid=os.geteuid, which=shutil.which):
    ap = argparse.ArgumentParser(description="Create the separate account Claude lanes run as (check only unless --apply)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--user", default=DEFAULT_USER)
    ap.add_argument("--group", default=DEFAULT_GROUP)
    ap.add_argument("--owner", default=os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name, help="the login whose files the lanes work in")
    ap.add_argument("--owner-home", help="test option: the owner's home folder (default: the login's own)")
    ap.add_argument("--agent-home", help="the agent's home folder (default: /home/<user>)")
    ap.add_argument("--token-file", help="a file holding the agent's own GitHub token, or - for standard input")
    ap.add_argument("--scan-seconds", type=int, default=0, help="the longest to spend reading every file's owner under the owner's home (default 10 for the check, 180 for --apply)")
    ap.add_argument("--no-docker", action="store_true", help="skip rootless containers (podman for the agent)")
    ap.add_argument("--print-packages", action="store_true", help="print the Debian packages this needs, one line, and stop")
    ap.add_argument("--backup-root", default=DEFAULT_BACKUP)
    ap.add_argument("--spool-dir", default=DEFAULT_SPOOL)
    ap.add_argument("--run-dir", default=DEFAULT_RUN)
    ap.add_argument("--etc-dir", default=DEFAULT_ETC)
    ap.add_argument("--subuid-file", default="/etc/subuid")
    ap.add_argument("--no-run-dir", dest="make_run_dir", action="store_false", help="test option: leave the /run/afa folder to tmpfiles.d")
    ap.add_argument("--no-undo-on-failure", dest="run_undo", action="store_false", help="test option: write undo.sh but do not run it after a failure")
    args = ap.parse_args(argv)
    if args.print_packages:
        say(" ".join(all_packages(args.no_docker)))
        return 0
    run = runner or real_runner
    try:
        missing = missing_packages(args, which)
        if missing:
            raise Stop("these Debian packages are missing: %s (install them with `sudo apt-get install -y %s`, or run `sudo bash install_agent_account.sh`, which does both)"
                       % (", ".join(missing), " ".join(missing)))
        try:
            pw = pwd.getpwnam(args.owner)
        except KeyError:
            raise Stop("no such owner login %s" % args.owner)
        if args.owner == args.user or pw.pw_uid == 0:
            raise Stop("the owner must be an ordinary login other than the agent")
        ctx = Ctx(args, run, pw.pw_uid, pw.pw_gid, args.owner_home or pw.pw_dir)
        ctx.euid = geteuid()
        steps, state = build_steps(ctx)
        rows, problems, verdict = facts(ctx, steps)
        for label, answer in rows:
            say("  %s: %s" % (label, answer))
        if not args.apply:
            if problems:
                say("AGENT ACCOUNT problem: %s" % "; ".join(problems))
                return 1
            say("AGENT ACCOUNT %s" % verdict)
            for line in restart_lines(ctx, ask=False):
                say(line)
            return 0
        if geteuid() != 0:
            raise Stop("--apply needs root (run it with sudo)")
        if problems:
            raise Stop("; ".join(problems))
        if verdict == "installed":
            say("AGENT ACCOUNT installed; nothing to do")
            probs = windows_proof(ctx)[2]
            for line in probs:
                say("AGENT ACCOUNT problem: %s" % line)
            for line in restart_lines(ctx):
                say(line)
            return 1 if probs else 0
        return apply(ctx, steps, state)
    except Stop as exc:
        say("AGENT ACCOUNT problem: %s; nothing has been changed" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

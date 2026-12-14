#!/usr/bin/env python3
"""install_mail_lock.py: lock the mail token's folder with the operating system on a machine that has no mail token, so rule G of secret-guard.py stops guessing.

Use when: a person is on a machine where lanes run as the owner and there is no mail token (the tower: outside-address drafts go through NX-01), and rule G refuses
ordinary commands it cannot read (a log read with ${var// /-} in it, 14 Dec 2026). Never run from a model session: --apply needs root.

Usage (check only, no sudo, changes nothing):
    python3 -I install_mail_lock.py [--owner LOGIN]
Usage (install or take back, as root):
    sudo python3 -I install_mail_lock.py --apply [--owner LOGIN]
    sudo python3 -I install_mail_lock.py --undo  [--owner LOGIN]
The check ends `MAIL LOCK ready`, `MAIL LOCK installed` or `MAIL LOCK problem: <what>`. An install ends `MAIL LOCK OK`, or `MAIL LOCK FAILED <reason> after undoing itself`.

What it makes: ~/.config/afa/gmail of the owner as an EMPTY folder owned by root, mode 0700 (and marked immutable with chattr +i when the file system allows it, so
it cannot be renamed or removed by the owner). The kernel then refuses the owner, and every session that runs as the owner, any way in: no read, no listing, no new
file. secret-guard.py rule G asks the kernel about that folder on every refusal (_mail_folder_state: "locked" means this user may not enter a folder owned by
someone else) and, when it is locked, lifts the refusals that came only from reading a command's words. A Gmail send address stays refused everywhere.
It never touches a folder that already exists and is not its own empty placeholder: a real mail token (client.json, token.json) is left exactly as it is and the
check says so (`problem`), because the mail tool on that machine needs it.
The folder is made through a directory handle opened without following links, so a link the owner swaps in cannot send root's mkdir elsewhere.

Known limits (a person decides these): the owner can still rename the parent folder (~/.config/afa) and make a new one, since that folder is the owner's; the next
refusal then sees an ordinary folder and the text reading is back. This is a machine with no token, so a planted file there is not a token. The mail tool
(gmail_api.py) cannot save a token on this machine while the lock is on: take the lock back (--undo) before a first sign-in here.
"""
import argparse
import os
import pwd
import stat
import subprocess
import sys

REL = os.path.join(".config", "afa", "gmail")


class Stop(Exception):
    pass


class System:
    """Everything that touches the machine, so the tests can swap it."""

    def lstat(self, path):
        return os.lstat(path)

    def listdir(self, path):
        return os.listdir(path)

    def euid(self):
        return os.geteuid()

    def make_locked_folder(self, home, uid, gid):
        """Create <home>/.config/afa/gmail owned by root, mode 0700, walking down from / one folder at a time without following a link."""
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            parts = [p for p in os.path.join(home, REL).split("/") if p]
            for i, name in enumerate(parts):
                last = i == len(parts) - 1
                if last:
                    os.mkdir(name, 0o700, dir_fd=fd)
                    nfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.fchown(nfd, 0, 0)
                    os.fchmod(nfd, 0o700)
                    os.close(nfd)
                    break
                try:
                    nfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except FileNotFoundError:
                    if name != ".config" and name != "afa":
                        raise
                    os.mkdir(name, 0o755, dir_fd=fd)
                    nfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.fchown(nfd, uid, gid)
                os.close(fd)
                fd = nfd
        finally:
            os.close(fd)

    def chattr(self, flag, path):
        p = subprocess.run(["chattr", flag, path], capture_output=True, text=True)
        return p.returncode == 0

    def lsattr_immutable(self, path):
        p = subprocess.run(["lsattr", "-d", path], capture_output=True, text=True)
        return p.returncode == 0 and "i" in (p.stdout.split() or [""])[0]

    def rmdir(self, path):
        os.rmdir(path)

    def as_owner(self, owner, code, arg):
        """Run a tiny python program as the owner; returns (exit code, output). Never a shell."""
        p = subprocess.run(["runuser", "-u", owner, "--", sys.executable, "-I", "-c", code, arg], capture_output=True, text=True)
        return p.returncode, (p.stdout + p.stderr).strip()


PROOF = (
    "import os,sys\n"
    "p=sys.argv[1]\n"
    "try:\n"
    "    os.listdir(p); print('LISTED'); sys.exit(1)\n"
    "except PermissionError: pass\n"
    "try:\n"
    "    open(os.path.join(p,'made-up'),'w'); print('WROTE'); sys.exit(1)\n"
    "except PermissionError: pass\n"
    "try:\n"
    "    os.stat(os.path.join(p,'token.json')); print('ENTERED'); sys.exit(1)\n"
    "except PermissionError: pass\n"
    "except FileNotFoundError: print('ENTERED'); sys.exit(1)\n"
    "print('DENIED')\n"
)


def owner_home(owner):
    try:
        return pwd.getpwnam(owner)
    except KeyError:
        raise Stop("no such owner login: %s" % owner)


def folder_state(system, path):
    """absent | placeholder | other: placeholder is an empty folder owned by root, mode 0700."""
    try:
        st = system.lstat(path)
    except FileNotFoundError:
        return "absent"
    except NotADirectoryError:
        return "other"
    if not stat.S_ISDIR(st.st_mode):
        return "other"
    if st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700:
        try:
            if not system.listdir(path):
                return "placeholder"
        except PermissionError:
            return "placeholder"  # not root, so it cannot be listed: a root-owned 0700 folder is the placeholder
    return "other"


def check(system, home):
    path = os.path.join(home, REL)
    state = folder_state(system, path)
    facts = ["folder: %s" % path, "state: %s" % state]
    if state == "other":
        return facts, "problem: a folder or file is already there and is not the empty root-owned placeholder; it may hold the real mail token, so it is not touched"
    if state == "placeholder":
        return facts, "installed"
    parent = os.path.dirname(home + "/" + REL)
    try:
        pst = system.lstat(parent)
        if not stat.S_ISDIR(pst.st_mode):
            return facts, "problem: %s is not a folder" % parent
    except FileNotFoundError:
        pass
    return facts, "ready"


def apply(system, owner, pw, immutable=True):
    home = pw.pw_dir
    facts, verdict = check(system, home)
    if verdict.startswith("problem"):
        raise Stop(verdict[len("problem: "):])
    if verdict == "installed":
        return "nothing to do"
    path = os.path.join(home, REL)
    system.make_locked_folder(home, pw.pw_uid, pw.pw_gid)
    marked = system.chattr("+i", path) if immutable else False
    try:
        code, out = system.as_owner(owner, PROOF, path)
    except Exception as exc:  # the proof could not run (runuser missing...): an unproven placeholder is taken back, never left behind
        undo(system, home, quiet=True)
        raise Stop("the proof could not run (%s); the placeholder was taken back" % exc)
    if code != 0 or out != "DENIED":
        undo(system, home, quiet=True)
        raise Stop("the kernel did not refuse the owner (%s)" % (out or "exit %d" % code))
    return "locked; immutable mark %s" % ("on" if marked else "not available here (the owner could rename the folder)")


def undo(system, home, quiet=False):
    path = os.path.join(home, REL)
    state = folder_state(system, path)
    if state == "absent":
        return "nothing to undo"
    if state != "placeholder":
        raise Stop("the folder is not the empty placeholder; left alone")
    system.chattr("-i", path)
    system.rmdir(path)
    return "removed the placeholder"


def main(argv=None, system=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--owner", default=os.environ.get("SUDO_USER") or "")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument("--no-immutable", action="store_true", help="skip chattr +i (a file system without it)")
    a = ap.parse_args(argv)
    system = system or System()
    try:
        owner = a.owner or pwd.getpwuid(system.euid()).pw_name
        pw = owner_home(owner)
        if owner == "root" or pw.pw_uid == 0:
            raise Stop("the owner is root: give --owner LOGIN (the person whose sessions run the lanes)")
        if a.apply or a.undo:
            if system.euid() != 0:
                raise Stop("--apply and --undo need root (sudo)")
            if a.apply and a.undo:
                raise Stop("--apply and --undo are separate runs")
            what = apply(system, owner, pw, not a.no_immutable) if a.apply else undo(system, pw.pw_dir)
            print("MAIL LOCK OK %s" % what if a.apply else "MAIL LOCK UNDONE %s" % what)
            return 0
        facts, verdict = check(system, pw.pw_dir)
        for f in facts:
            print(f)
        print("MAIL LOCK %s" % verdict)
        return 0 if not verdict.startswith("problem") else 1
    except Stop as e:
        label = "FAILED" if (a.apply or a.undo) else "problem:"
        if label == "FAILED":
            print("MAIL LOCK FAILED %s%s" % (e, " after undoing itself" if "kernel did not refuse" in str(e) else ""))
        else:
            print("MAIL LOCK problem: %s" % e)
        return 1
    except OSError as e:
        print("MAIL LOCK FAILED %s" % e.strerror)
        return 1


if __name__ == "__main__":
    sys.exit(main())

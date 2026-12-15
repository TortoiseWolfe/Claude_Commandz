"""Tests for install_agent_account.py against a fake system: users, groups and ACLs held in memory, files under a temporary folder. Made-up names only.
The real kernel's answers (can the agent read ~/.ssh) are proved in Docker by run_agent_account_docker.sh."""
import contextlib
import io
import os
import pwd
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import install_agent_account as iaa  # noqa: E402

ME = pwd.getpwuid(os.getuid()).pw_name


class FakeSystem:
    """Answers the commands the installer runs, and records every one. A command it does not know fails the test."""

    def __init__(self, tmp, with_docker_group=False):
        self.tmp = tmp
        self.groups = {"sudo": [], "docker": []}
        self.users = {}
        self.acls = {}       # path -> list of entries; a default entry starts with "default:"
        self.log = []
        self.token_seen = []
        self.meta = {}
        self.find_rc = 0
        self.agent_owned = []  # what `find -user afa-agent` finds under the owner's repos
        self.passwd_rows, self.group_rows = ["root:x:0:0::/root:/bin/sh"], ["root:x:0:"]   # `getent passwd` and `getent group`, whole
        self.uids, self.gids = {}, {}   # the number getent gives a named user or group, when a test needs one
        self.home_pairs = []   # (uid, gid) of files under the owner's home, outside the lanes folder
        self.walk_rc = 0       # the exit code of that walk (124: it timed out)
        self.carrying = []     # files under the owner's home that already carry the agent's user or group number
        self.carry_rc = 0      # the exit code of that walk (124: it ran out of time)
        self.own = {}  # path -> (owner, mode) of a folder `install -d` made
        self.agent_can = {}  # (verb, path) -> bool, what the "kernel" tells the agent
        self.fail = None     # a command prefix that returns 1
        self.scan_rc = None  # the exit code of the bounded getfacl scan of ~/repos (None: answer like a plain getfacl)
        self.scan_err = []   # the lines it printed on standard error
        self.podman_owner = 0   # the exit code of `podman info` run for the owner in a throwaway home (the check-only look at rootless podman)
        self.fstype = {}     # real path -> what `stat -f -c %T` says (default ext2/ext3)
        self.winmounts = []  # where `findmnt -t 9p,drvfs` says a whole Windows drive is mounted
        self.enabled = set()   # the systemd units `systemctl enable` has switched on
        self.noise_mounts = ["/Docker/host rw,aname=drvfs;path=C:\\x5cProgram\\x20Files\\x5cDocker;uid=1000", "/usr/lib/wsl/drivers ro,aname=drivers;fmask=222;dmask=222"]
        if with_docker_group:
            self.groups["docker"].append("afa-agent")

    def __call__(self, argv, data=None):
        self.log.append(list(argv))
        if data is not None:
            self.token_seen.append(data.decode())
        if self.fail and argv[: len(self.fail)] == self.fail:
            return 1, ""
        c = argv[0]
        if c == "getent" and len(argv) == 2:   # the whole database: the numbers already taken on the machine
            return 0, "\n".join(self.passwd_rows if argv[1] == "passwd" else self.group_rows) + "\n"
        if c == "getent":
            if argv[1] == "group":
                return (0, "%s:x:%d:" % (argv[2], self.gids.get(argv[2], 5000 + len(argv[2])))) if argv[2] in self.groups else (2, "")
            return (0, "%s:x:%d:1::/h:/bin/bash" % (argv[2], self.uids.get(argv[2], 1))) if argv[2] in self.users else (2, "")
        if c == "id":
            u = argv[2]
            if u not in self.users and u != ME:
                return 1, ""
            return 0, " ".join(g for g, m in self.groups.items() if u in m)
        if c == "groupadd":
            self.groups[argv[-1]] = []
            if "-g" in argv:
                self.gids[argv[-1]] = int(argv[argv.index("-g") + 1])
            return 0, ""
        if c == "useradd":
            name = argv[-1]
            if "-u" in argv:
                self.uids[name] = int(argv[argv.index("-u") + 1])
            self.users[name] = argv[argv.index("-d") + 1]
            os.makedirs(self.users[name], exist_ok=True)
            self.groups.setdefault(argv[argv.index("-g") + 1], []).append(name)
            return 0, ""
        if c == "usermod" and argv[1] == "-aG":
            self.groups[argv[2]].append(argv[3])
            return 0, ""
        if c == "usermod":
            return 0, ""
        if c == "timeout" and argv[2] == "sh":   # the walk of the owner's home for every owner and group number in use: "uid gid" lines, no repeats
            return self.walk_rc, "".join("%d %d\n" % pair for pair in self.home_pairs)
        if c == "timeout" and argv[2] == "find":   # the walk for files that already carry the agent's numbers
            return self.carry_rc, "\0".join(self.carrying) + ("\0" if self.carrying else "")
        if c == "timeout" and argv[2] == "getfacl":   # the bounded scan of the owner's ~/repos: the same answer as the bare getfacl
            if self.scan_rc is not None:   # a scan that ends non-zero, with the stderr lines real_runner would have kept
                iaa.LAST_ERRS = list(self.scan_err)
                return self.scan_rc, "# file: %s\n" % argv[-1] + "".join(e + "\n" for e in self.acls.get(argv[-1], []))
            return self(argv[2:], data)
        if c == "timeout" or (c == "runuser" and "timeout" in argv[:6] and "podman" in argv):   # podman_problem's throwaway-home look; never a change
            return self.podman_owner, ""
        if c == "findmnt":
            rows = ["%s rw,noatime,aname=drvfs;path=C:\\x5c;uid=1000;gid=1000" % m for m in self.winmounts]
            return 0, "".join(r + "\n" for r in rows + self.noise_mounts)
        if c == "cp":
            shutil.copy2(argv[-2], argv[-1])
            return 0, ""
        if c == "setfacl":
            return self.setfacl(argv[1:])
        if c == "getfacl":
            if argv[-1] in self.acls:
                head = "# file: %s\n" % argv[-1] if "-P" in argv else ""   # the real getfacl names the file; a snapshot is read back by that line
                return 0, head + "\n".join(self.acls[argv[-1]]) + "\n"
            # a path with no entry of ours: the real getfacl still answers (base entries only) when "-p -P" is given; a bare lookup stays a failure
            return (0, "# file: %s\nuser::rwx\n" % argv[-1]) if "-P" in argv else (1, "")
        if c == "install":
            return self.install(argv[1:], data)
        if c == "ln":
            os.symlink(argv[2], argv[3]) if not os.path.lexists(argv[3]) else None
            return 0, ""
        if c == "stat":
            if argv[1] == "-f":   # the filesystem type of a path: ["stat", "-f", "-c", "%T", path]
                return 0, self.fstype.get(os.path.realpath(argv[4]), "ext2/ext3") + "\n"
            if argv[2] == "%U %a":
                u, m = self.own.get(argv[3], ("nobody", "755"))
                return 0, "%s %s\n" % (u, m)
            g, m = self.meta.get(argv[3], ("owner", "0755"))
            return 0, "%s %s\n" % (g, m)
        if c == "chgrp":
            self.meta[argv[2]] = (argv[1], self.meta.get(argv[2], ("", "0755"))[1])
            return 0, ""
        if c == "chmod":
            self.meta[argv[2]] = (self.meta.get(argv[2], ("owner", ""))[0], "2775")
            return 0, ""
        if c == "find":
            return self.find_rc, "\0".join(self.agent_owned) + ("\0" if self.agent_owned else "")
        if c == "systemctl":   # the door guard's two units: enable puts them in the set, disable takes them out, is-enabled reads it
            if argv[1] == "is-enabled":
                return (0 if argv[2] in self.enabled else 1), ""
            if argv[1] == "enable":
                self.enabled |= {x for x in argv[2:] if not x.startswith("-")}
            elif argv[1] == "disable":
                self.enabled -= set(argv[2:])
            return 0, ""
        if c in ("chown", "loginctl", "systemd-tmpfiles", "groupdel", "userdel", "gpasswd", "rm", "rmdir"):
            return 0, ""
        if c == "grep":
            return 1, ""
        if c == "runuser":
            verb = argv[argv.index("--") + 1:]
            if verb[0] == "test":
                if any(e.startswith("user:afa-agent:") and e.split(":")[2] == "" for d in self.ancestors(verb[2]) for e in self.acls.get(d, [])):
                    return 1, ""   # a deny entry on a folder above stops the agent, as the kernel does
                return (0 if self.agent_can.get((verb[1], verb[2]), False) else 1), ""
            if verb[0] == "mkdir" and "-m" in verb:
                os.makedirs(verb[-1], exist_ok=True)
                self.own[verb[-1]] = (argv[argv.index("-u") + 1], verb[verb.index("-m") + 1].lstrip("0"))
                return 0, ""
            if verb[0] in ("mkdir", "rmdir"):
                return (0 if self.agent_can.get(("write", os.path.dirname(verb[1])), False) else 1), ""
            return 0, ""
        raise AssertionError("the installer ran an unknown command: %r" % argv)

    def ancestors(self, path):
        parts = path.split("/")
        return ["/".join(parts[:i]) or "/" for i in range(1, len(parts))]

    def setfacl(self, a):
        recursive = "-R" in a
        default = "-d" in a
        remove = "-x" in a
        spec, path = a[-2], a[-1]
        entries = self.acls.setdefault(path, [])
        for item in spec.split(","):
            if remove:
                if item.startswith("u:"):
                    pre = ("default:" if default else "") + "user:" + item.split(":")[1] + ":"
                    entries[:] = [e for e in entries if not e.startswith(pre)]
                else:
                    entries[:] = [e for e in entries if not e.startswith(("default:" if default else "") + "user:" + item.split(":")[-1])]
                continue
            who, perms = item.split(":")[1], item.split(":")[2].lower().replace("-", "")
            entries.append(("default:" if default else "") + "user:%s:%s" % (who, perms))
        return 0, ""

    def install(self, a, data):
        paths = [x for x in a if not x.startswith("-")]
        flags = [a[i - 1] for i, x in enumerate(a) if not x.startswith("-") and i and a[i - 1] in ("-m", "-o", "-g")]
        path = a[-1]
        if "-d" in a:
            os.makedirs(path, exist_ok=True)
            if "-o" in a:
                self.own[path] = (a[a.index("-o") + 1], a[a.index("-m") + 1].lstrip("0") if "-m" in a else "755")
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data or b"")
        return 0, ""

    def mutating(self):
        read = ("getent", "id", "getfacl", "grep", "stat", "find", "findmnt", "timeout")
        return [c for c in self.log if c[0] not in read and c[-2:] != ["--log-level=error", "info"] and c[:2] != ["systemctl", "is-enabled"]]   # that last pair is a read: podman info in a throwaway home


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.home = os.path.join(self.tmp, "owner")
        for rel in ("repos", ".claude/state/lanes", ".claude/scripts", ".claude/hooks", ".claude/commands", ".claude/skills", ".claude/agents", ".ssh",
                    ".config/gh", "backups"):
            os.makedirs(os.path.join(self.home, rel))
        with open(os.path.join(self.home, ".claude", "settings.json"), "w") as fh:
            fh.write("{}")
        self.sys = FakeSystem(self.tmp)
        for path in [self.home, os.path.join(self.home, ".claude"), os.path.join(self.home, ".claude/state")]:
            self.sys.acls[path] = ["user::rwx"]
        for rel in ("repos", ".claude/state/lanes", ".claude/scripts", ".claude/hooks", ".claude/commands", ".claude/skills", ".claude/agents"):
            self.sys.acls[os.path.join(self.home, rel)] = ["user::rwx"]
        self.agent_home = os.path.join(self.tmp, "home", "afa-agent")
        # The door folder and the systemd marker are made-up places under tmp: the machine running the tests may or may not be a WSL box with systemd.
        self.door_root = os.path.join(self.tmp, "wsl")          # not created: a machine with no /mnt/wsl gets no door step
        self.door_dir = os.path.join(self.door_root, "docker-desktop-bind-mounts")
        self.systemd_run = os.path.join(self.tmp, "run-systemd-system")
        os.makedirs(self.systemd_run)
        for name, value in (("DOOR_ROOT", self.door_root), ("SYSTEMD_RUN", self.systemd_run)):
            patch = mock.patch.object(iaa, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self._t.cleanup()

    def argv(self, *extra):
        return ["--owner", ME, "--owner-home", self.home, "--agent-home", self.agent_home, "--backup-root", os.path.join(self.tmp, "bk"),
                "--spool-dir", os.path.join(self.tmp, "spool"), "--run-dir", os.path.join(self.tmp, "run"), "--etc-dir", os.path.join(self.tmp, "etc"),
                "--subuid-file", os.path.join(self.tmp, "subuid"), "--no-docker", "--no-run-dir", "--no-undo-on-failure"] + list(extra)

    def main(self, *extra, euid=0):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(self.argv(*extra), runner=self.sys, geteuid=lambda: euid, which=lambda tool: "/usr/bin/" + tool)
        return rc, buf.getvalue().splitlines()

    def allow_proof(self, ok=True):
        """What the fake kernel tells the agent: nothing private readable or protected writable, repos writable (or the reverse)."""
        for rel in iaa.NEVER:
            self.sys.agent_can[("-r", os.path.join(self.home, rel))] = not ok
        for rel in iaa.PROTECTED:
            self.sys.agent_can[("-w", os.path.join(self.home, rel))] = not ok
        self.sys.agent_can[("write", os.path.join(self.agent_home, "repos"))] = ok


class CheckOnly(Base):
    def test_the_default_changes_nothing_and_says_ready(self):
        rc, lines = self.main()
        self.assertEqual((rc, lines[-1]), (0, "AGENT ACCOUNT ready"))
        self.assertEqual(self.sys.mutating(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "bk")))

    def test_every_step_is_listed_in_order(self):
        _, lines = self.main()
        names = [x.split(":")[0].strip() for x in lines[:-1]]
        self.assertEqual(names[0], "group afa-work")
        self.assertIn("account afa-agent (no sudo, no docker group)", names)
        self.assertLess(names.index("group afa-work"), names.index("account afa-agent (no sudo, no docker group)"))

    def test_apply_needs_root(self):
        rc, lines = self.main("--apply", euid=1000)
        self.assertEqual(rc, 1)
        self.assertIn("needs root", lines[-1])
        self.assertEqual(self.sys.mutating(), [])

    def test_the_owner_cannot_be_the_agent_or_root(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(self.argv() + ["--user", ME], runner=self.sys, which=lambda tool: "/usr/bin/" + tool)
        self.assertEqual(rc, 1)
        self.assertIn("other than the agent", buf.getvalue())

    def test_an_agent_already_in_the_docker_group_is_a_problem(self):
        self.sys = FakeSystem(self.tmp, with_docker_group=True)
        self.sys.users["afa-agent"] = self.agent_home
        rc, lines = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("already in the group docker", lines[-1])


class Apply(Base):
    def apply(self, *extra):
        self.allow_proof(True)
        return self.main("--apply", *extra)

    def test_apply_creates_in_order_and_proves(self):
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertRegex(lines[-2], r"^AGENT ACCOUNT OK \d+/\d+ proved; undo: sudo bash .*undo\.sh$")
        cmds = [c[0] for c in self.sys.mutating()]
        self.assertLess(cmds.index("groupadd"), cmds.index("useradd"))
        self.assertLess(cmds.index("useradd"), cmds.index("setfacl"))
        self.assertEqual(self.sys.log.count(["groupadd", "-g", "50000", "afa-work"]), 1)

    def test_the_agent_is_never_given_sudo_or_docker(self):
        self.apply()
        for c in self.sys.log:
            if c[0] in ("useradd", "usermod"):
                self.assertFalse(set(c) & set(iaa.FORBIDDEN_GROUPS), c)
                if c[0] == "usermod" and "-aG" in c:
                    self.assertNotIn("afa-agent", c, c)   # the agent is never the one added to a group by usermod

    def test_no_acl_is_ever_written_on_the_never_list(self):
        self.apply()
        never = [os.path.join(self.home, n) for n in iaa.NEVER]
        denied = []
        for c in self.sys.log:
            if c[0] == "setfacl":
                for n in never:
                    if c[-1] == n or c[-1].startswith(n + os.sep):
                        # the only entry allowed there is the explicit deny, never a grant, never recursive
                        self.assertEqual(c[:-1], ["setfacl", "-m", "u:afa-agent:---"], c)
                        self.assertEqual(c[-1], n, c)
                        denied.append(n)
        existing = [n for n in never if os.path.lexists(n)]
        self.assertTrue(existing)
        self.assertEqual(sorted(denied), sorted(existing))
        for n in existing:
            self.assertEqual([e for e in self.sys.acls[n] if e.startswith("user:afa-agent")], ["user:afa-agent:"], n)
        # and the owner's home itself gets x only
        self.assertIn("user:afa-agent:x", self.sys.acls[self.home])

    def test_other_files_in_claude_and_state_are_denied_and_new_ones_inherit_it(self):
        inbox = os.path.join(self.home, ".claude", "state", "hub-inbox.md")
        history = os.path.join(self.home, ".claude", "history.jsonl")
        gitconfig = os.path.join(self.home, ".gitconfig")
        for p in (inbox, history, gitconfig):
            with open(p, "w") as fh:
                fh.write("x")
        self.apply()
        for p in (inbox, history, gitconfig):
            self.assertIn("user:afa-agent:", self.sys.acls[p], p)
        # the owner's ~/repos is denied outright (no read, no write) and never granted
        self.assertIn("user:afa-agent:", self.sys.acls[os.path.join(self.home, "repos")])
        self.assertNotIn("user:afa-agent:rwx", self.sys.acls[os.path.join(self.home, "repos")])
        for d in (self.home, os.path.join(self.home, ".claude"), os.path.join(self.home, ".claude", "state")):
            self.assertIn("default:user:afa-agent:", self.sys.acls[d], d)
        # a default ACL ignores the umask, so its entries are named and never give new files group or other access
        defaults = [c for c in self.sys.log if c[0] == "setfacl" and "-d" in c and "-m" in c and "---" in c[-2]]
        self.assertEqual(len(defaults), 3)
        for c in defaults:
            self.assertIn("o::---", c[-2])
            self.assertIn("g::---", c[-2])
        # what the agent is granted stays granted: the lanes folder and the read-only folders get no deny
        self.assertNotIn("user:afa-agent:", self.sys.acls[os.path.join(self.home, ".claude", "state", "lanes")])
        self.assertNotIn("user:afa-agent:", self.sys.acls[os.path.join(self.home, ".claude", "scripts")])

    def test_scripts_and_hooks_are_read_only_for_the_agent(self):
        self.apply()
        for rel in iaa.OWNER_RO:
            entries = self.sys.acls[os.path.join(self.home, rel)]
            self.assertIn("user:afa-agent:rx", entries)
            self.assertNotIn("user:afa-agent:rwx", entries)

    def test_repos_and_lanes_have_default_entries_for_both_users(self):
        self.apply()
        for rel in iaa.OWNER_RW:
            entries = self.sys.acls[os.path.join(self.home, rel)]
            for who in ("afa-agent", ME):
                self.assertIn("user:%s:rwx" % who, entries)
                self.assertIn("default:user:%s:rwx" % who, entries)

    def test_the_owners_repos_get_no_grant_and_the_agent_gets_its_own_repos_folder(self):
        # Jonathan, 13 Dec 2026: no read-write on ~/repos; each lane clones into the agent's own folder
        self.assertNotIn("repos", iaa.OWNER_RW)
        self.assertIn("repos", iaa.NEVER)
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        mine = os.path.join(self.agent_home, "repos")
        self.assertTrue(os.path.isdir(mine))
        self.assertEqual([c for c in self.sys.log if c[0] == "install" and mine in c], [], "root must not run a path-following install inside the agent's home for it")
        made = [c for c in self.sys.log if c[0] == "runuser" and "mkdir" in c and mine in c]
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0][made[0].index("-u") + 1], "afa-agent")
        self.assertIn("0700", made[0])
        self.assertEqual(self.sys.own[mine], ("afa-agent", "700"))
        grants = [c for c in self.sys.log if c[0] == "setfacl" and os.path.join(self.home, "repos") in c and "-m" in c and "rwX" in " ".join(c)]
        self.assertEqual(grants, [], "no read-write grant may name the owner's ~/repos")

    def test_an_upgrade_strips_the_grant_an_earlier_install_left_under_the_owners_repos(self):
        # security review of 224: the old install granted rwX recursively with a default; taking repos off the list leaves those entries behind
        repos = os.path.join(self.home, "repos")
        self.sys.acls[repos] = ["user::rwx", "user:afa-agent:rwx", "default:user:afa-agent:rwx", "default:user::rwx"]
        self.sys.users["afa-agent"] = self.agent_home   # an upgrade: the account is already there (a fresh run has nothing to strip and skips the scan)
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        strips = [c for c in self.sys.log if c[0] == "setfacl" and "-x" in c and c[-1] == repos]
        self.assertEqual(len(strips), 2)
        for c in strips:
            self.assertIn("-R", c)
            self.assertIn("-P", c)
        self.assertEqual([e for e in self.sys.acls[repos] if "afa-agent" in e and "rwx" in e], [], "the old rwx entries are gone")
        # the strip runs before the top-level deny, which then stays
        first_strip = next(i for i, c in enumerate(self.sys.log) if c[0] == "setfacl" and "-x" in c and c[-1] == repos)
        deny = next(i for i, c in enumerate(self.sys.log) if c[0] == "setfacl" and c[-1] == repos and "u:afa-agent:---" in c)
        self.assertLess(first_strip, deny)

    def test_files_the_agent_wrote_under_the_owners_repos_are_named_for_review(self):
        # security review of 224: stripping the grant does not undo what the agent already planted (a clone's hook or config runs as the owner)
        repos = os.path.join(self.home, "repos")
        hook = os.path.join(repos, "proj", ".git", "hooks", "pre-commit")
        self.sys.agent_owned = [os.path.join(repos, "proj", "a.txt"), hook, os.path.join(repos, "proj", ".git", "config")]
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        text = "\n".join(lines)
        self.assertIn("WARNING: 3 file(s) under %s belong to afa-agent" % repos, text)
        self.assertIn(hook, text)
        self.assertNotIn("a.txt", text)  # hooks and config come first when there are any

    def test_a_name_cannot_fake_a_line_of_the_warning(self):
        repos = os.path.join(self.home, "repos")
        evil = os.path.join(repos, "proj", "x\nAGENT ACCOUNT OK 99/99 proved\x1b[2J")
        self.sys.agent_owned = [evil]
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertEqual([l for l in lines if l.startswith("AGENT ACCOUNT OK 99")], [])
        self.assertTrue(all("\x1b" not in l for l in lines))
        self.assertIn("suspect", "\n".join(lines))
        self.assertIn("x\\nAGENT ACCOUNT OK 99/99", "\n".join(lines))

    def test_an_incomplete_scan_still_warns(self):
        repos = os.path.join(self.home, "repos")
        self.sys.find_rc = 1
        self.sys.agent_owned = [os.path.join(repos, "proj", ".git", "hooks", "post-merge")]
        rc, lines = self.apply()
        text = "\n".join(lines)
        self.assertIn("post-merge", text)
        self.assertIn("scan was incomplete", text)

    def test_a_scan_that_finds_nothing_and_fails_says_so(self):
        self.sys.find_rc = 1
        rc, lines = self.apply()
        self.assertIn("could not scan", "\n".join(lines))

    def test_no_warning_when_the_agent_owns_nothing_under_the_owners_repos(self):
        rc, lines = self.apply()
        self.assertNotIn("WARNING", "\n".join(lines))

    def test_a_clean_repos_gets_no_strip(self):
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        repos = os.path.join(self.home, "repos")
        self.assertEqual([c for c in self.sys.log if c[0] == "setfacl" and "-x" in c and c[-1] == repos], [])

    def test_the_proof_fails_when_the_agent_can_read_the_owners_repos(self):
        self.allow_proof()
        self.sys.agent_can[("-r", os.path.join(self.home, "repos"))] = True
        rc, lines = self.main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("the agent can read %s" % os.path.join(self.home, "repos"), "\n".join(lines))

    def test_links_in_the_agents_claude_folder(self):
        self.apply()
        for n in iaa.LINKS:
            link = os.path.join(self.agent_home, ".claude", n)
            self.assertTrue(os.path.islink(link), n)
            self.assertEqual(os.readlink(link), os.path.join(self.home, ".claude", n))

    def test_a_real_file_where_a_link_belongs_is_refused_and_kept(self):
        os.makedirs(os.path.join(self.agent_home, ".claude"))
        keep = os.path.join(self.agent_home, ".claude", "hooks")
        with open(keep, "w") as fh:
            fh.write("mine")
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("is not a link", lines[-1])
        self.assertEqual(open(keep).read(), "mine")

    def test_the_spool_folder_and_the_tmpfiles_line(self):
        self.apply()
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "spool")))
        text = open(os.path.join(self.tmp, "etc", "tmpfiles.d", "afa-agent.conf")).read()
        self.assertEqual(text, "d %s 2770 afa-agent afa-work -\n" % os.path.join(self.tmp, "run"))

    def test_a_second_run_changes_nothing_and_says_installed(self):
        self.apply()
        self.sys.log.clear()
        rc, lines = self.main()
        self.assertEqual((rc, lines[-1]), (0, "AGENT ACCOUNT installed"), "\n".join(lines))
        rc, lines = self.apply()
        self.assertEqual((rc, lines[-1]), (0, "AGENT ACCOUNT installed; nothing to do"))
        self.assertEqual(self.sys.mutating(), [])
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "bk"))), 1, "no second backup folder for a run that changed nothing")

    def test_a_symlinked_folder_in_the_agents_home_stops_the_install(self):
        os.makedirs(self.agent_home, exist_ok=True)
        os.symlink(self.tmp, os.path.join(self.agent_home, ".claude"))
        self.sys.users["afa-agent"] = self.agent_home
        rc, lines = self.apply()
        self.assertNotEqual(rc, 0, "\n".join(lines))
        self.assertIn("is a symlink", "\n".join(lines))
        self.assertFalse([c for c in self.sys.log if c[0] in ("install", "ln") and os.path.join(self.agent_home, ".claude") in c[-1]])

    def test_a_timeout_in_a_step_still_leaves_an_undo_and_undoes_only_this_runs_steps(self):
        import subprocess
        sysobj = self.sys
        real_call = type(sysobj).__call__

        class Boom(type(sysobj)):
            def __call__(inner, argv, data=None):
                if argv[0] == "setfacl" and "u:afa-agent:rwX,u:%s:rwX" % ME in argv:
                    raise subprocess.TimeoutExpired(argv, 600)
                return real_call(inner, argv, data)

        sysobj.__class__ = Boom
        rc, lines = self.apply()
        self.assertEqual(rc, 1, "\n".join(lines))
        self.assertIn("FAILED", lines[-1])
        undo = open(os.path.join(self.tmp, "bk", os.listdir(os.path.join(self.tmp, "bk"))[0], "undo.sh")).read()
        self.assertIn("setfacl -x u:afa-agent", undo)
        self.assertIn("userdel afa-agent", undo)

    def test_a_failed_second_run_does_not_undo_what_the_first_run_installed(self):
        self.apply()
        lanes = os.path.join(self.home, ".claude", "state", "lanes")
        self.sys.acls[lanes] = ["user::rwx"]   # one grant is undone by hand, so the second run has one step to do
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        undo_files = sorted(os.listdir(os.path.join(self.tmp, "bk")))
        self.assertEqual(len(undo_files), 2)
        last = open(os.path.join(self.tmp, "bk", undo_files[-1], "undo.sh")).read()
        self.assertIn(shlex.quote(lanes), last)
        self.assertNotIn("setfacl -x u:afa-agent %s " % shlex.quote(self.home), last, "the home's x entry came from the first run")
        self.assertNotIn("userdel", last)

    def test_a_failed_rerun_never_undoes_a_deny_while_the_grants_stay(self):
        self.apply()
        late = os.path.join(self.home, ".bash_history")
        with open(late, "w") as fh:
            fh.write("x")
        real_call = type(self.sys).__call__

        class Boom(type(self.sys)):
            def __call__(inner, argv, data=None):
                if argv[0] == "setfacl" and argv[-1] == late:
                    return 1, ""
                return real_call(inner, argv, data)

        self.sys.__class__ = Boom
        rc, lines = self.apply()
        self.assertEqual(rc, 1, "\n".join(lines))
        undo = open(os.path.join(self.tmp, "bk", sorted(os.listdir(os.path.join(self.tmp, "bk")))[-1], "undo.sh")).read()
        self.assertIn("# kept:", undo)
        self.assertNotIn("setfacl -x u:afa-agent", undo)

    def test_two_backups_in_the_same_second_get_different_folders(self):
        import datetime as real_dt
        import types
        fixed = real_dt.datetime(2026, 12, 13, 12, 0, 0)
        fake = types.SimpleNamespace(datetime=types.SimpleNamespace(now=lambda: fixed))
        real = iaa.datetime
        iaa.datetime = fake
        try:
            a = types.SimpleNamespace(backup_root=os.path.join(self.tmp, "bk"), user="afa-agent")
            ctx = iaa.Ctx(a, self.sys, os.getuid(), os.getgid(), self.home)
            one, two = iaa.write_backup(ctx, []), iaa.write_backup(ctx, [])
        finally:
            iaa.datetime = real
        self.assertNotEqual(one, two)
        self.assertTrue(os.path.isdir(one) and os.path.isdir(two))

    def test_a_failed_proof_fails_the_install(self):
        self.allow_proof(False)
        self.sys.agent_can[("-r", os.path.join(self.home, ".ssh"))] = True
        rc, lines = self.main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("AGENT ACCOUNT FAILED", lines[-1])
        self.assertIn("the agent can read %s" % os.path.join(self.home, ".ssh"), lines[-1])

    def test_a_failed_command_stops_before_later_steps(self):
        self.allow_proof(True)
        self.sys.fail = ["useradd"]
        rc, lines = self.main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("FAILED useradd", lines[-1])
        self.assertNotIn("setfacl", [c[0] for c in self.sys.log])

    def test_a_getfacl_that_fails_before_an_acl_step_stops_the_install(self):
        self.allow_proof(True)
        self.sys.fail = ["getfacl", "-p", "-P"]
        rc, lines = self.main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("could not record the ACLs", lines[-1])
        self.assertNotIn("setfacl", [c[0] for c in self.sys.log])

    def test_undo_sh_is_root_only_and_reverses_what_was_made(self):
        self.apply()
        bk = os.path.join(self.tmp, "bk")
        (d,) = os.listdir(bk)
        undo = os.path.join(bk, d, "undo.sh")
        self.assertEqual(os.stat(os.path.join(bk, d)).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(undo).st_mode & 0o777, 0o700)
        text = open(undo).read()
        for want in ("setfacl -x u:afa-agent %s" % shlex.quote(self.home), "userdel afa-agent", "groupdel afa-work", "gpasswd -d %s afa-work" % ME):
            self.assertIn(want, text)
        self.assertLess(text.index("userdel"), text.index("groupdel"))
        self.assertTrue(os.path.exists(os.path.join(bk, d, "acl-before.txt")))

    def test_undo_puts_the_saved_acls_back_whole(self):
        """Taking the agent's entries away leaves the mask (a 755 folder reads 775) and default ACL base lines; so every ACL step saves what it will touch
        first and undo.sh restores it."""
        self.apply()
        bk = os.path.join(self.tmp, "bk")
        (d,) = os.listdir(bk)
        text = open(os.path.join(bk, d, "undo.sh")).read()
        saved = sorted(f for f in os.listdir(os.path.join(bk, d)) if f.startswith("acl-step-"))
        self.assertEqual(len(saved), 5, saved)   # walk, read-write, read-only, the denies, the other denies
        for f in saved:
            self.assertIn("setfacl --restore=%s" % shlex.quote(os.path.join(bk, d, f)), text)
            self.assertEqual(os.stat(os.path.join(bk, d, f)).st_mode & 0o777, 0o600)
        self.assertIn(self.home, open(os.path.join(bk, d, saved[0])).read())
        # the restore comes after the named entries are taken away, and before the account goes
        # (undo runs the steps last to first, so each step's own removal precedes its own restore: compare the last of each)
        self.assertLess(text.rindex("setfacl -x u:afa-agent"), text.rindex("setfacl --restore"))
        if "userdel" in text:
            self.assertLess(text.rindex("setfacl --restore"), text.index("userdel"))

    def test_undo_never_restores_through_a_link_the_agent_left(self):
        """undo.sh runs as root and restores by path name inside a folder the agent can write: a stanza whose path is now a link, or sits under one, is dropped."""
        import subprocess, sys
        root = os.path.join(self.tmp, "lanes")
        os.makedirs(os.path.join(root, "real"))
        os.makedirs(os.path.join(self.tmp, "elsewhere"))
        open(os.path.join(root, "real", "f"), "w").close()
        os.symlink(os.path.join(self.tmp, "elsewhere"), os.path.join(root, "swapped"))   # was a folder when the snapshot was taken
        os.symlink(os.path.join(self.tmp, "elsewhere"), os.path.join(root, "real", "ln"))
        os.link(os.path.join(root, "real", "f"), os.path.join(root, "real", "hard"))   # a second name for one file: could be linked in from elsewhere
        paths = [root, os.path.join(root, "real"), os.path.join(root, "swapped"),
                 os.path.join(root, "swapped", "x"), os.path.join(root, "real", "ln"), os.path.join(root, "gone"),
                 os.path.join(root, "real", "f"), os.path.join(root, "real", "hard"), os.path.join(root, "real\\134x")]
        snap = os.path.join(self.tmp, "snap.txt")
        with open(snap, "w") as fh:
            fh.write("".join("# file: %s\n# owner: owner\nuser::rwx\n\n" % p for p in paths))
        out = snap + ".safe"
        subprocess.run([sys.executable, "-I", "-c", iaa.SAFE_RESTORE_PY, snap, out, root], check=True)
        kept = [l[len("# file: "):] for l in open(out).read().splitlines() if l.startswith("# file: ")]
        self.assertEqual(kept, [root, os.path.join(root, "real")])   # not the links, the hard-linked files, the escaped name or the missing path
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)

    def test_undo_keeps_a_group_and_user_it_did_not_make(self):
        self.sys.groups["afa-work"] = []
        self.sys.users["afa-agent"] = self.agent_home
        os.makedirs(self.agent_home)
        self.apply()
        (d,) = os.listdir(os.path.join(self.tmp, "bk"))
        text = open(os.path.join(self.tmp, "bk", d, "undo.sh")).read()
        self.assertNotIn("userdel", text)
        self.assertNotIn("groupdel", text)


class FailureNamesThePath(Base):
    """The 14 Dec install on the tower ended 'setfacl -m u:afa-agent:--- failed (exit 1)' with no path: ~/.aws there is a link onto a Windows drive."""

    def apply(self, *extra):
        self.allow_proof(True)
        return self.main("--apply", *extra)

    def link_aws_onto(self, kind):
        """Make ~/.aws a link to a folder that the fake says is on the filesystem `kind`."""
        target = os.path.join(self.tmp, "windows-drive", ".aws")
        os.makedirs(target, exist_ok=True)
        os.symlink(target, os.path.join(self.home, ".aws"))
        self.sys.fstype[os.path.realpath(target)] = kind
        return os.path.realpath(target)

    def test_a_failed_setfacl_names_its_path(self):
        ssh = os.path.join(self.home, ".ssh")
        self.sys.fail = ["setfacl", "-m", "u:afa-agent:---", ssh]
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("AGENT ACCOUNT FAILED setfacl -m u:afa-agent:--- failed (exit 1) on %s" % ssh, lines[-1])

    def test_a_link_onto_a_drive_that_cannot_hold_acls_is_a_problem_before_anything_changes(self):
        real = self.link_aws_onto("v9fs")
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("AGENT ACCOUNT problem: ", lines[-1])
        self.assertIn(os.path.join(self.home, ".aws"), lines[-1])
        self.assertIn("a link to %s" % real, lines[-1])
        self.assertIn("v9fs", lines[-1])
        self.assertIn("nothing has been changed", lines[-1])
        self.assertEqual(self.sys.mutating(), [], "nothing at all is changed")

    def test_the_check_says_the_same_without_root(self):
        self.link_aws_onto("v9fs")
        rc, lines = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("AGENT ACCOUNT problem: ", lines[-1])
        self.assertIn(".aws", lines[-1])

    def test_every_filesystem_in_the_list_is_caught_and_an_ordinary_one_is_not(self):
        for kind in sorted(iaa.NO_ACL_FS):
            self.sys.fstype.clear()
            link = os.path.join(self.home, ".aws")
            if os.path.lexists(link):
                os.unlink(link)
            self.link_aws_onto(kind)
            rc, _ = self.main()
            self.assertEqual(rc, 1, kind)
        os.unlink(os.path.join(self.home, ".aws"))
        self.sys.fstype.clear()
        self.link_aws_onto("ext2/ext3")
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))

    def test_the_lanes_step_says_it_grants_nothing_under_repos(self):
        _, lines = self.main()
        rows = [x for x in lines if "the agent may read and write" in x]
        self.assertEqual(len(rows), 1, rows)
        self.assertNotIn("read and write ~/repos", rows[0])
        self.assertIn("nothing under ~/repos", rows[0])
        self.apply()
        for c in self.sys.log:   # and no setfacl in the whole install names the owner's repos with anything but the deny or the strip of an old grant
            if c[0] == "setfacl" and c[-1] == os.path.join(self.home, "repos"):
                self.assertTrue("u:afa-agent:---" in c or "-x" in c, c)
                if "u:afa-agent:---" in c:
                    self.assertNotIn("-R", c)   # the deny is one entry on the folder, never recursive


class Token(Base):
    def test_the_token_goes_to_stdin_and_a_0600_file_never_to_a_command_line_or_the_screen(self):
        tf = os.path.join(self.tmp, "tok")
        with open(tf, "w") as fh:
            fh.write("ghp_madeup1234567890\n")
        self.allow_proof(True)
        rc, lines = self.main("--apply", "--token-file", tf)
        self.assertEqual(rc, 0, "\n".join(lines))
        hosts = os.path.join(self.agent_home, ".config", "gh", "hosts.yml")
        self.assertIn("ghp_madeup1234567890", open(hosts).read())
        self.assertNotIn("ghp_madeup1234567890", "\n".join(lines))
        for c in self.sys.log:
            self.assertNotIn("ghp_madeup1234567890", " ".join(c))
        install = [c for c in self.sys.log if c[0] == "install" and c[-1] == hosts][0]
        self.assertEqual(install[install.index("-m") + 1], "0600")
        (d,) = os.listdir(os.path.join(self.tmp, "bk"))
        for name in os.listdir(os.path.join(self.tmp, "bk", d)):
            self.assertNotIn("ghp_madeup", open(os.path.join(self.tmp, "bk", d, name)).read())

    def test_a_token_file_with_two_words_is_refused(self):
        tf = os.path.join(self.tmp, "tok")
        with open(tf, "w") as fh:
            fh.write("one two\n")
        self.allow_proof(True)
        rc, lines = self.main("--apply", "--token-file", tf)
        self.assertEqual(rc, 1)
        self.assertIn("one token", lines[-1])
        self.assertNotIn("one two", "\n".join(lines))

    def test_without_a_token_file_no_token_step_runs(self):
        _, lines = self.main()
        self.assertNotIn("GitHub token", "\n".join(lines))


class MissingPackages(Base):
    """A machine without acl, uidmap or podman gets one line naming every missing package; the check never crashes and never changes anything (14 Dec 2026:
    the tower's check died with FileNotFoundError 'getfacl')."""

    def check(self, present=(), *extra, keep_no_docker=False):
        argv = [a for a in self.argv(*extra) if keep_no_docker or a != "--no-docker"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(argv, runner=self.sys, which=lambda tool: ("/usr/bin/" + tool) if tool in present else None)
        return rc, buf.getvalue().splitlines()

    def test_every_missing_package_is_named_once_on_one_line(self):
        rc, lines = self.check()
        self.assertEqual(rc, 1)
        self.assertEqual(len(lines), 1)
        self.assertIn("missing: acl, uidmap, podman, slirp4netns, fuse-overlayfs, podman-compose (", lines[0])
        self.assertIn("sudo apt-get install -y acl uidmap podman slirp4netns fuse-overlayfs podman-compose", lines[0])
        self.assertTrue(lines[0].endswith("nothing has been changed"))
        self.assertEqual(self.sys.log, [])

    def test_a_package_that_holds_two_missing_programs_is_named_once(self):
        _, lines = self.check(present=("podman", "slirp4netns", "fuse-overlayfs", "podman-compose"))
        self.assertIn("missing: acl, uidmap (", lines[0])

    def test_only_the_missing_ones_are_named(self):
        _, lines = self.check(present=("getfacl", "setfacl", "newuidmap", "newgidmap", "podman", "slirp4netns", "fuse-overlayfs"))
        self.assertIn("missing: podman-compose (", lines[0])

    def test_without_containers_only_acl_and_uidmap_are_asked_for(self):
        _, lines = self.check(keep_no_docker=True)
        self.assertIn("missing: acl, uidmap (", lines[0])
        self.assertNotIn("podman", lines[0])

    def test_apply_with_a_missing_package_changes_nothing(self):
        rc, lines = self.check((), "--apply")
        self.assertEqual((rc, self.sys.log), (1, []))
        self.assertIn("missing: acl", lines[0])

    def test_print_packages_lists_what_the_shell_script_installs(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(iaa.main(["--print-packages"], runner=self.sys), 0)
        self.assertEqual(buf.getvalue().split(), ["acl", "uidmap", "podman", "slirp4netns", "fuse-overlayfs", "podman-compose"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            iaa.main(["--print-packages", "--no-docker"], runner=self.sys)
        self.assertEqual(buf.getvalue().split(), ["acl", "uidmap"])

    def test_a_program_that_is_not_installed_is_exit_127_not_a_crash(self):
        self.assertEqual(iaa.real_runner(["made-up-program-that-is-not-installed"]), (127, ""))


class Containers(Base):
    """The agent gets rootless podman through a docker command of its own; it never gets the docker group or Docker Desktop's engine."""

    def run_apply(self):
        self.allow_proof()
        argv = [a for a in self.argv("--apply") if a != "--no-docker"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(argv, runner=self.sys, geteuid=lambda: 0, which=lambda tool: "/usr/bin/" + tool)
        return rc, buf.getvalue().splitlines()

    def shim(self):
        return os.path.join(self.agent_home, ".local", "bin", "docker")

    def test_the_step_is_listed_in_the_check(self):
        argv = [a for a in self.argv() if a != "--no-docker"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(argv, runner=self.sys, which=lambda tool: "/usr/bin/" + tool)
        self.assertEqual(rc, 0)
        self.assertIn("rootless containers for the agent: podman as afa-agent", buf.getvalue())
        self.assertEqual(self.sys.mutating(), [])

    def test_apply_writes_a_docker_command_that_calls_podman(self):
        rc, lines = self.run_apply()
        self.assertEqual(rc, 0, lines[-4:])
        with open(self.shim(), encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn('exec podman "$@"', text)
        self.assertIn('exec podman-compose "$@"', text)
        self.assertTrue([x for x in lines if x.startswith("AGENT ACCOUNT OK")], lines[-4:])

    def test_the_folders_above_the_command_are_the_agents_not_roots(self):
        self.run_apply()
        made = [c for c in self.sys.log if c[0] == "install" and "-d" in c and c[-1] in (os.path.join(self.agent_home, ".local"), os.path.dirname(self.shim()))]
        self.assertEqual(len(made), 2)
        self.assertTrue(all(c[c.index("-o") + 1] == "afa-agent" for c in made))
        self.assertLess(self.sys.log.index(made[0]), self.sys.log.index(made[1]))

    def test_the_command_is_written_last_and_runs_as_the_agent(self):
        self.run_apply()
        writes = [c for c in self.sys.log if c[0] == "install" and c[-1] == self.shim()]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][writes[0].index("-o") + 1], "afa-agent")
        self.assertEqual(writes[0][writes[0].index("-m") + 1], "0755")

    def test_no_docker_group_no_linger_no_daemon(self):
        self.run_apply()
        flat = [" ".join(c) for c in self.sys.log]
        self.assertFalse([c for c in flat if "docker" in c and ("usermod" in c or "gpasswd" in c or "-aG" in c)])
        self.assertFalse([c for c in flat if "enable-linger" in c or "dockerd" in c])
        self.assertNotIn("docker", self.sys.groups.get("afa-work", []))

    def test_the_proof_runs_the_system_podman_as_the_agent_never_the_agents_own_file(self):
        self.run_apply()
        proofs = [c for c in self.sys.log if c[:4] == ["runuser", "-u", "afa-agent", "--"] and c[4:6] == ["sh", "-c"]]
        self.assertEqual(len(proofs), 1)
        self.assertTrue(proofs[0][6].endswith("exec podman --log-level=error info"), proofs[0][6])
        self.assertIn(iaa.PODMAN_RUN_SH, proofs[0][6])   # the runtime folder is the shim's own, so a login of the agent cannot change the answer
        self.assertFalse([c for c in self.sys.log if c[:5] == ["runuser", "-u", "afa-agent", "--", self.shim()]])

    def test_podman_that_does_not_answer_fails_and_names_why(self):
        self.sys.fail = ["runuser", "-u", "afa-agent", "--", "sh", "-c"]
        rc, lines = self.run_apply()
        self.assertEqual(rc, 1)
        self.assertIn("podman does not answer as afa-agent", lines[-1])

    def test_a_changed_command_and_a_podman_that_will_not_start_are_told_apart(self):
        # the agent rewrites its own docker command between the install and the proof: the proof names that, not podman
        self.allow_proof()
        shim = self.shim()

        def runner(argv, data=None):
            result = self.sys(argv, data)
            if argv[0] == "install" and argv[-1] == shim:   # the install has just written it; the agent edits it before the proof reads it
                with open(shim, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\necho changed\n")
            return result
        runner.log = self.sys.log
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main([a for a in self.argv("--apply") if a != "--no-docker"], runner=runner, geteuid=lambda: 0, which=lambda tool: "/usr/bin/" + tool)
        last = buf.getvalue().splitlines()[-1]
        self.assertEqual(rc, 1)
        self.assertIn("is missing or was changed", last)
        self.assertNotIn("podman does not answer", last)

    def test_the_command_and_the_proof_share_one_runtime_folder_that_is_not_run_user(self):
        # 14 Dec 2026, found in the test bed: with a login of the agent open, /run/user/<uid> exists as logind's own tmpfs and podman stops on it
        self.assertIn(iaa.PODMAN_RUN_SH, iaa.DOCKER_SHIM)
        self.assertNotIn("/run/user", iaa.PODMAN_RUN_SH)
        self.assertTrue(iaa.PODMAN_RUN_SH.startswith("XDG_RUNTIME_DIR=/tmp/"))
        self.run_apply()
        with open(self.shim(), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), iaa.DOCKER_SHIM)

    def test_a_command_from_an_older_install_is_written_again(self):
        os.makedirs(os.path.dirname(self.shim()), exist_ok=True)
        with open(self.shim(), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nexec podman \"$@\"\n")
        argv = [a for a in self.argv() if a != "--no-docker"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(argv, runner=self.sys, which=lambda tool: "/usr/bin/" + tool)
        self.assertEqual(rc, 0)
        self.assertRegex(buf.getvalue(), r"podman as afa-agent.*: will be done")

    def test_every_program_the_installer_runs_starts_in_the_root_folder(self):
        # the agent may not enter the owner's home: a program run as the agent from there stopped podman with "cannot chdir"
        seen = {}

        def fake_run(argv, **kw):
            seen.update(kw)
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        with mock.patch.object(iaa.subprocess, "run", fake_run):
            iaa.real_runner(["true"])
        self.assertEqual(seen.get("cwd"), "/")


    # the check-only run looks at rootless podman before anything is changed (the first real install ran past it and failed at the very end)
    def check(self, euid=1000):
        argv = [a for a in self.argv() if a != "--no-docker"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = iaa.main(argv, runner=self.sys, geteuid=lambda: euid, which=lambda tool: "/usr/bin/" + tool)
        return rc, buf.getvalue().splitlines()

    def test_podman_that_starts_for_the_owner_is_no_problem_and_changes_nothing(self):
        rc, lines = self.check()
        self.assertEqual((rc, lines[-1]), (0, "AGENT ACCOUNT ready"))
        self.assertEqual(self.sys.mutating(), [])
        looks = [c for c in self.sys.log if c[-2:] == ["--log-level=error", "info"]]
        self.assertEqual(len(looks), 1)
        self.assertEqual(looks[0][:2], ["timeout", str(iaa.PODMAN_CHECK_SECONDS)])
        home = [x for x in looks[0] if x.startswith("HOME=")][0][len("HOME="):]
        self.assertFalse(os.path.exists(home))   # the throwaway home is gone

    def test_podman_that_fails_for_the_owner_is_named_before_any_change(self):
        self.sys.podman_owner = 125
        rc, lines = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("AGENT ACCOUNT problem: rootless podman does not start as %s" % ME, lines[-1])
        self.assertIn("exit 125", lines[-1])
        self.assertEqual(self.sys.mutating(), [])

    def test_a_podman_that_hangs_is_a_problem_not_a_hang(self):
        self.sys.podman_owner = 124
        rc, lines = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("gave no answer in %d seconds" % iaa.PODMAN_CHECK_SECONDS, lines[-1])

    # the 14 Dec reown run: as the owner, getfacl -R over ~/repos exits 1 for one root-owned mode-700 folder it cannot enter, so the step stayed "will be done"
    def leftover_step(self, euid):
        self.sys.users["afa-agent"] = self.agent_home   # an account is there, so the scan runs
        denied = "getfacl: %s: Permission denied" % os.path.join(self.home, "repos", "proj", "cache", ".nv")
        self.sys.scan_rc, self.sys.scan_err = 1, [denied]
        return self.check(euid)

    def test_a_repos_folder_the_owner_cannot_enter_does_not_keep_the_old_grant_step_open(self):
        rc, lines = self.leftover_step(1000)
        self.assertTrue([l for l in lines if "earlier install anywhere" in l and l.endswith(": done")], "\n".join(lines))
        self.assertEqual(self.sys.mutating(), [])

    def test_root_reading_the_same_error_still_counts_it_as_not_clean(self):
        _, lines = self.leftover_step(0)
        self.assertTrue([l for l in lines if "earlier install anywhere" in l and "will be done" in l], "\n".join(lines))

    def test_a_real_grant_is_still_found_beside_an_unreadable_folder(self):
        repos = os.path.join(self.home, "repos")
        self.sys.acls[repos] = ["user::rwx", "user:afa-agent:rwx"]
        _, lines = self.leftover_step(1000)
        self.assertTrue([l for l in lines if "earlier install anywhere" in l and "will be done" in l], "\n".join(lines))

    def test_any_other_getfacl_error_is_not_clean_for_the_owner_either(self):
        self.leftover_step(1000)
        self.sys.scan_err = ["getfacl: Operation not supported"]
        _, lines = self.check(1000)
        self.assertTrue([l for l in lines if "earlier install anywhere" in l and "will be done" in l], "\n".join(lines))

    def test_a_denied_line_that_is_not_exactly_the_getfacl_form_or_names_a_path_outside_repos_is_not_clean(self):
        self.leftover_step(1000)
        for bad in (["something odd: Permission denied"], ["getfacl: /etc/shadow: Permission denied"],
                    ["getfacl: %s: Permission denied" % os.path.join(self.home, "repos", "..", "..", "x")]):
            self.sys.scan_err = bad
            _, lines = self.check(1000)
            self.assertTrue([l for l in lines if "earlier install anywhere" in l and "will be done" in l], "\n".join(bad + lines))

    def test_a_scan_that_timed_out_is_still_not_proven(self):
        self.leftover_step(1000)
        self.sys.scan_rc, self.sys.scan_err = 124, []
        _, lines = self.check(1000)
        self.assertTrue([l for l in lines if "earlier install anywhere" in l and "will be done" in l], "\n".join(lines))

    # the 15 Dec live check: the walk over ~/repos took about 80 s there, but this scan had its own fixed 10 s, so it ignored --scan-seconds and the 180 s of
    # --apply, and the step could never be proven done
    def old_grant_walk_seconds(self, euid, *args):
        self.sys.users["afa-agent"] = self.agent_home
        self.main(*args, euid=euid)
        walks = [c for c in self.sys.log if c[0] == "timeout" and c[2] == "getfacl" and "-R" in c and "-s" in c]
        self.assertEqual(len(walks), 1, walks)
        return walks[0][1]

    def test_the_old_grant_walk_gets_the_check_time_for_the_owner(self):
        self.assertEqual(self.old_grant_walk_seconds(1000), str(iaa.ID_SCAN_SECONDS))

    def test_the_old_grant_walk_gets_the_apply_time_for_root(self):
        self.assertEqual(self.old_grant_walk_seconds(0), str(iaa.ID_SCAN_APPLY_SECONDS))

    def test_scan_seconds_sets_the_old_grant_walk_too(self):
        self.assertEqual(self.old_grant_walk_seconds(1000, "--scan-seconds", "600"), "600")

    def test_apply_stops_before_the_first_change_when_podman_does_not_start(self):
        self.sys.podman_owner = 1
        rc, lines = self.run_apply()
        self.assertEqual(rc, 1)
        self.assertIn("rootless podman does not start", lines[-1])
        self.assertEqual(self.sys.mutating(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "bk")))

    def test_the_look_is_asked_once_however_often_the_check_asks(self):
        self.run_apply()
        self.assertEqual(len([c for c in self.sys.log if c[-2:] == ["--log-level=error", "info"] and "timeout" in c]), 1)

    def test_as_root_the_look_runs_as_the_owner_in_a_home_the_owner_holds(self):
        _, _ = self.check(euid=0)
        looks = [c for c in self.sys.log if c[-2:] == ["--log-level=error", "info"] and "timeout" in c]
        self.assertEqual(looks[0][:5], ["runuser", "-u", ME, "--", "timeout"])

    def test_the_install_asks_usermod_for_a_range_the_owner_does_not_hold(self):
        with open(os.path.join(self.tmp, "subuid"), "w") as fh:
            fh.write("%s:100000:65536\n" % ME)
        with open(os.path.join(self.tmp, "subgid"), "w") as fh:
            fh.write("%s:100000:65536\n" % ME)
        self.run_apply()
        mods = [c for c in self.sys.log if c[0] == "usermod" and "--add-subuids" in c]
        self.assertEqual(len(mods), 1)
        self.assertEqual(mods[0][mods[0].index("--add-subuids") + 1], "165536-231071")
        self.assertEqual(mods[0][mods[0].index("--add-subgids") + 1], "165536-231071")

    def test_a_symlinked_local_folder_stops_the_step_before_root_writes(self):
        os.makedirs(self.agent_home, exist_ok=True)
        os.symlink(self.tmp, os.path.join(self.agent_home, ".local"))
        rc, lines = self.run_apply()
        self.assertEqual(rc, 1)
        self.assertIn("is a symlink", "\n".join(lines))
        self.assertEqual([c for c in self.sys.log if c[0] == "install" and c[-1] == self.shim()], [])

    def test_undo_takes_the_command_away(self):
        self.run_apply()
        bk = os.path.join(self.tmp, "bk")
        undo = os.path.join(bk, sorted(os.listdir(bk))[0], "undo.sh")
        with open(undo, encoding="utf-8") as fh:
            self.assertIn("rm -f %s" % self.shim(), fh.read())

    def test_a_second_run_does_not_write_it_again(self):
        self.run_apply()
        before = len([c for c in self.sys.log if c[-1] == self.shim()])
        self.run_apply()
        self.assertEqual(len([c for c in self.sys.log if c[-1] == self.shim()]), before)


class SubidRange(unittest.TestCase):
    """The fallback when useradd did not give the agent a subuid range must never hand back ids the owner already holds."""

    def make(self, uid_lines, gid_lines=None):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "subuid"), "w") as fh:
            fh.write(uid_lines)
        with open(os.path.join(d, "subgid"), "w") as fh:
            fh.write(uid_lines if gid_lines is None else gid_lines)
        return os.path.join(d, "subuid")

    def test_an_empty_or_missing_file_starts_at_the_usual_100000(self):
        self.assertEqual(iaa.free_subid_range(self.make("")), 100000)
        self.assertEqual(iaa.free_subid_range("/nonexistent-folder/subuid"), 100000)

    def test_the_owners_range_is_never_given_again(self):
        # this machine's file: one line, the owner's, 100000:65536. The old fixed 100000-165535 sat on it.
        self.assertEqual(iaa.free_subid_range(self.make("owner:100000:65536\n")), 165536)

    def test_a_gap_that_is_big_enough_is_used_and_one_that_is_not_is_skipped(self):
        text = "a:100000:65536\nb:200000:65536\n"
        self.assertEqual(iaa.free_subid_range(self.make(text)), 165536 if 165536 + 65536 <= 200000 else 265536)
        self.assertEqual(iaa.free_subid_range(self.make("a:100000:65536\nb:170000:65536\n")), 235536)

    def test_a_range_used_only_in_the_group_file_counts_too(self):
        self.assertEqual(iaa.free_subid_range(self.make("", "owner:100000:65536\n")), 165536)


class NumbersNoFileUses(Base):
    """14 Dec 2026: the account took the next free number, 1001, and so owned about 11,000 old files in the owner's home that already carried it (node archives
    unpacked with their numbers kept). A new account is made on a number no account, no group and no file under the owner's home uses; an account that
    already sits on a used number is refused, with the one command that gives those files back."""

    def run_apply(self):
        self.allow_proof(True)
        return self.main("--apply")

    def test_a_free_number_is_chosen_and_passed_to_groupadd_and_useradd(self):
        rc, lines = self.run_apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        useradd = [c for c in self.sys.log if c[0] == "useradd"][0]
        self.assertEqual(useradd[useradd.index("-u") + 1], "50000")
        self.assertEqual(self.sys.log.count(["groupadd", "-g", "50000", "afa-work"]), 1)

    def test_a_number_a_file_in_the_owners_home_carries_is_skipped(self):
        self.sys.home_pairs = [(50000, 50001), (1000, 1000), (50002, 50003)]
        self.run_apply()
        useradd = [c for c in self.sys.log if c[0] == "useradd"][0]
        self.assertEqual(useradd[useradd.index("-u") + 1], "50004")
        self.assertEqual(self.sys.log.count(["groupadd", "-g", "50004", "afa-work"]), 1)

    def test_a_number_the_machines_account_or_group_list_holds_is_skipped(self):
        self.sys.passwd_rows.append("someone:x:50000:50000::/h:/bin/sh")
        self.sys.group_rows.append("someone:x:50001:")
        self.run_apply()
        useradd = [c for c in self.sys.log if c[0] == "useradd"][0]
        self.assertEqual(useradd[useradd.index("-u") + 1], "50002")

    def test_a_walk_that_does_not_finish_is_a_problem_and_nothing_changes(self):
        self.sys.walk_rc = 124
        rc, lines = self.run_apply()
        self.assertEqual(rc, 1)
        self.assertIn("could not read the owner and group numbers of every file", "\n".join(lines))
        self.assertEqual(self.sys.mutating(), [])
        rc, lines = self.main()   # the check-only run says the same, in its own words, and still changes nothing
        self.assertEqual(rc, 1)
        self.assertIn("problem:", lines[-1])

    def test_an_account_whose_number_files_already_carry_is_refused_with_the_fix(self):
        self.sys.users["afa-agent"] = self.agent_home
        self.sys.groups["afa-work"] = ["afa-agent"]
        self.sys.uids["afa-agent"], self.sys.gids["afa-work"] = 1001, 1002
        self.sys.carrying = [os.path.join(self.home, "repos", "x", "old file"), os.path.join(self.home, "b")]
        rc, lines = self.main()
        text = "\n".join(lines)
        self.assertEqual(rc, 1, text)
        self.assertIn("2 file(s) under %s already carry the number of afa-agent (uid 1001, gid 1002)" % self.home, text)
        self.assertIn("old file", text)
        self.assertIn("-xdev -path %s -prune -o -user afa-agent -exec chown -h %s {} +" % (os.path.join(self.home, ".claude", "state", "lanes"), ME), text)
        rc, lines = self.run_apply()   # apply refuses before it changes anything
        self.assertEqual(rc, 1)
        self.assertEqual(self.sys.mutating(), [])

    def test_an_account_no_old_file_carries_is_fine_and_the_walk_runs_once(self):
        self.sys.users["afa-agent"] = self.agent_home
        self.sys.groups["afa-work"] = ["afa-agent"]
        self.sys.uids["afa-agent"], self.sys.gids["afa-work"] = 50000, 50000
        rc, lines = self.main()
        self.assertNotIn("already carry", "\n".join(lines))
        self.assertEqual(len([c for c in self.sys.log if c[0] == "timeout" and c[2] == "find"]), 1)

    def existing_agent(self):
        self.sys.users["afa-agent"] = self.agent_home
        self.sys.groups["afa-work"] = ["afa-agent"]
        self.sys.uids["afa-agent"], self.sys.gids["afa-work"] = 1001, 1002

    def test_a_walk_cut_short_after_finding_files_says_at_least_and_not_a_flat_count(self):
        self.existing_agent()
        self.sys.carrying, self.sys.carry_rc = [os.path.join(self.home, "a"), os.path.join(self.home, "b")], 124
        rc, lines = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("at least 2 file(s) under", "\n".join(lines))

    def test_a_walk_cut_short_that_found_nothing_is_a_problem_naming_the_option(self):
        self.existing_agent()
        self.sys.carry_rc = 124
        rc, lines = self.main(euid=1000)
        self.assertEqual(rc, 1)
        self.assertIn("--scan-seconds N", "\n".join(lines))
        self.assertIn("in 10 seconds", "\n".join(lines))

    def test_scan_seconds_sets_the_time_both_walks_get(self):
        self.existing_agent()
        self.main("--scan-seconds", "300")
        walks = [c for c in self.sys.log if c[0] == "timeout" and c[2] in ("find", "sh")]
        self.assertTrue(walks and all(c[1] == "300" for c in walks), walks)

    def test_the_fix_never_names_the_lanes_folder_as_something_to_change(self):
        self.sys.users["afa-agent"] = self.agent_home
        self.sys.groups["afa-work"] = []
        self.sys.carrying = [os.path.join(self.home, "a")]
        _, lines = self.main()
        find = [c for c in self.sys.log if c[0] == "timeout" and c[2] == "find"][0]
        self.assertEqual(find[find.index("-path") + 1], os.path.join(self.home, ".claude", "state", "lanes"))


class WindowsDrive(Base):
    """14 Dec 2026: on WSL the Windows drive (/mnt/c) is mounted mode 777 for everyone and cannot hold an ACL, so the agent could read the owner's whole
    Windows home (~/.aws there is a link onto it). The one close from inside Linux is the mount's own umask in /etc/wsl.conf, read when WSL next starts."""

    def setUp(self):
        super().setUp()
        self.sys.winmounts = ["/mnt/c"]
        self.conf = os.path.join(self.tmp, "etc", "wsl.conf")
        os.makedirs(os.path.dirname(self.conf))

    def write_conf(self, text):
        with open(self.conf, "w", encoding="utf-8") as fh:
            fh.write(text)

    def read_conf(self):
        with open(self.conf, encoding="utf-8") as fh:
            return fh.read()

    def apply(self):
        self.allow_proof(True)
        return self.main("--apply")

    def test_the_check_lists_the_step_and_changes_nothing(self):
        _, lines = self.main()
        rows = [x for x in lines if "cannot read the Windows drive" in x]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("/mnt/c", rows[0])
        self.assertTrue(rows[0].endswith("will be done"))
        self.assertEqual(self.sys.mutating(), [])

    def test_no_windows_drive_means_no_step(self):
        self.sys.winmounts = []
        _, lines = self.main()
        self.assertEqual([x for x in lines if "Windows" in x], [])

    def test_apply_adds_the_owner_only_umask_and_keeps_the_rest_of_the_file(self):
        self.write_conf("[boot]\nsystemd=true\ncommand = service foo start\n")
        self.sys.agent_can[("-r", "/mnt/c")] = True   # the running kernel still shows it open: WSL has not restarted
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        text = self.read_conf()
        self.assertIn("[boot]\nsystemd=true\ncommand = service foo start\n", text)
        self.assertIn('[automount]\noptions = "umask=077"', text)
        self.assertTrue(iaa.wsl_conf_has_umask(text))

    def test_while_the_drive_is_still_open_the_run_says_to_restart_wsl_and_does_not_fail(self):
        self.write_conf("[boot]\nsystemd=true\n")
        self.sys.agent_can[("-r", "/mnt/c")] = True
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertTrue(any(x.startswith("WSL RESTART NEEDED") and "/mnt/c" in x and "wsl --shutdown" in x for x in lines), lines)

    def test_a_drive_still_open_with_no_conf_line_fails_the_proof_and_is_undone(self):
        self.write_conf("[boot]\nsystemd=true\n")
        self.sys.agent_can[("-r", "/mnt/c")] = True
        self.sys.fail = ["cp", "-a", self.conf]   # the backup copy fails: the run stops, is undone, and wsl.conf is left as it was
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertNotIn("umask=077", self.read_conf())

    def test_the_proof_names_a_drive_the_agent_can_read_when_nothing_closes_it(self):
        self.write_conf('[automount]\noptions = "umask=022"\n')   # a mask that leaves others in: a person must settle it
        self.sys.agent_can[("-r", "/mnt/c")] = True
        rc, lines = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("already sets a mask", lines[-1])
        self.assertIn("by hand", lines[-1])

    def test_a_drive_the_agent_cannot_open_passes_with_no_restart_line(self):
        self.write_conf("[boot]\nsystemd=true\n")
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertEqual([x for x in lines if x.startswith("WSL RESTART")], [])

    def test_an_existing_automount_section_without_options_gets_the_line_inside_it(self):
        new, why = iaa.wsl_conf_with_umask("[automount]\nenabled = true\n\n[network]\nhostname = box\n")
        self.assertIsNone(why)
        self.assertEqual(new, '[automount]\nenabled = true\n\noptions = "umask=077"\n[network]\nhostname = box\n')
        self.assertTrue(iaa.wsl_conf_has_umask(new))

    def test_a_file_that_already_has_the_umask_is_done_and_left_alone(self):
        self.write_conf('[automount]\noptions = "metadata, umask=077"\n')
        _, lines = self.main()
        row = [x for x in lines if "cannot read the Windows drive" in x][0]
        self.assertTrue(row.endswith("done"), row)

    def test_a_commented_line_is_not_the_setting(self):
        self.assertFalse(iaa.wsl_conf_has_umask('[automount]\n# options = "umask=077"\n'))
        self.assertFalse(iaa.wsl_conf_has_umask('[boot]\noptions = "umask=077"\n'))

    def test_the_undo_puts_back_the_file_that_was_there(self):
        original = "[boot]\nsystemd=true\n"
        self.write_conf(original)
        self.sys.agent_can[("-r", "/mnt/c")] = True
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        bk = os.path.join(self.tmp, "bk")
        undo = os.path.join(bk, sorted(d for d in os.listdir(bk) if d.startswith("afa-agent-account-"))[0], "undo.sh")
        with open(undo, encoding="utf-8") as fh:
            text = fh.read()
        wsl_lines = [x for x in text.splitlines() if "wsl.conf" in x]
        self.assertEqual(len(wsl_lines), 1, text)
        self.assertNotEqual(self.read_conf(), original)
        subprocess.run(["bash", "-c", wsl_lines[0]], check=True)
        self.assertEqual(self.read_conf(), original)

    def test_the_undo_removes_a_file_this_run_made(self):
        self.sys.agent_can[("-r", "/mnt/c")] = True
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        bk = os.path.join(self.tmp, "bk")
        undo = os.path.join(bk, sorted(d for d in os.listdir(bk) if d.startswith("afa-agent-account-"))[0], "undo.sh")
        with open(undo, encoding="utf-8") as fh:
            line = [x for x in fh.read().splitlines() if "wsl.conf" in x][0]
        self.assertTrue(os.path.exists(self.conf))
        subprocess.run(["bash", "-c", line], check=True)
        self.assertFalse(os.path.exists(self.conf))

    def test_an_undo_that_starts_before_any_copy_exists_leaves_the_file_alone(self):
        self.write_conf("[boot]\nsystemd=true\n")
        self.sys.agent_can[("-r", "/mnt/c")] = True
        self.apply()
        bk = os.path.join(self.tmp, "bk")
        undo = os.path.join(bk, sorted(d for d in os.listdir(bk) if d.startswith("afa-agent-account-"))[0], "undo.sh")
        with open(undo, encoding="utf-8") as fh:
            line = [x for x in fh.read().splitlines() if "wsl.conf" in x][0]
        for name in os.listdir(bk):
            if name.startswith("wsl.conf"):
                os.unlink(os.path.join(bk, name))
        with open(self.conf, "a", encoding="utf-8") as fh:
            fh.write("# edited later\n")
        keep = self.read_conf()
        subprocess.run(["bash", "-c", line], check=True)
        self.assertEqual(self.read_conf(), keep)

    @property
    def DOOR(self):
        return os.path.join(self.door_dir, "Debian", "4a14abc")

    def test_every_drive_mount_is_checked_except_program_files_windows_and_the_gpu_drivers_in_any_case(self):
        """Fail closed (automated review, 14 Dec): Windows paths ignore case and a home can be reached as Users, USERS or an odd folder."""
        self.sys.noise_mounts = [
            "/mnt/u rw,aname=drvfs;path=D:\\x5cUsers\\x5cme;uid=1000", "/mnt/w rw,aname=drvfs;path=D:\\x5cUSERS;uid=1000",
            "/mnt/x rw,aname=drvfs;path=D:\\x5cDocuments\\x20and\\x20Settings;uid=1000", "/mnt/y rw,aname=drvfs;path=C:\\x5cUsersX;uid=1000",
            "/mnt/z rw,aname=drvfs;path=C:\\x5cProgramData;uid=1000",
            "/Docker/host rw,aname=drvfs;path=C:\\x5cProgram\\x20Files\\x5cDocker\\x5cDocker\\x5cresources;uid=1000",
            "/p1 rw,aname=drvfs;path=C:\\x5cPROGRAM\\x20FILES\\x20(x86)\\x5cApp;uid=1000", "/p3 rw,noatime,aname=drvfs;path=C:\\x5cProgram", "/p2 rw,aname=drvfs;path=C:\\x5cWindows\\x5cSystem32;uid=1000",
            "/usr/lib/wsl/drivers ro,aname=drivers;fmask=222;dmask=222"]
        ctx = iaa.Ctx(None, self.sys, 0, 0, self.home)
        self.assertEqual(iaa.windows_mounts(ctx), ["/mnt/c", "/mnt/u", "/mnt/w", "/mnt/x", "/mnt/y", "/mnt/z"])

    def test_an_open_drive_that_wsl_does_not_automount_is_a_failed_proof_not_a_restart_note(self):
        """An fstab mount or a custom folder: wsl.conf's automount options never reach it, so a restart would not close it."""
        self.sys.winmounts = ["/data/windows"]
        self.write_conf("[boot]\nsystemd=true\n")
        self.sys.agent_can[("-r", "/data/windows")] = True
        rc, lines = self.apply()
        self.assertEqual(rc, 1, "\n".join(lines))
        self.assertIn("/data/windows", lines[-1])
        self.assertEqual([x for x in lines if x.startswith("WSL RESTART")], [])

    def test_a_mount_directly_under_mnt_wsl_is_a_door_too(self):
        self.assertEqual(iaa.door_parent(self.door_root + "/odd"), self.door_root + "/odd")
        self.assertIsNone(iaa.door_parent(self.door_root))

    def test_review_14_dec_parser_cases(self):
        """Security review of this change: a BOM, a tab before =, a U+2028 inside a comment, CRLF, an options line to merge into, and look-alike masks."""
        new, why = iaa.wsl_conf_with_umask("\ufeff[automount]\r\nenabled=true\r\n")
        self.assertIsNone(why)
        self.assertEqual(new.count("[automount]"), 1, new)
        self.assertTrue(iaa.wsl_conf_has_umask(new))
        new, why = iaa.wsl_conf_with_umask('[automount]\noptions\t= "metadata"\n')
        self.assertIsNone(why)
        self.assertEqual(new, '[automount]\noptions = "metadata,umask=077"\n')
        new, _ = iaa.wsl_conf_with_umask("[boot]\n# a\u2028systemd=true\n")
        self.assertIn("# a\u2028systemd=true\n", new)
        for text in ('[automount]\noptions = "umask=077,fmask=000"\n', '[automount]\noptions = "umask=022"\n', '[automount]\noptions = "umask=0770"\n',
                     '[automount]\noptions = "umask=077,dmask=007"\n', '[automount]\noptions = "umask=zz"\n'):
            self.assertFalse(iaa.wsl_conf_has_umask(text), text)
            self.assertIsNotNone(iaa.wsl_conf_with_umask(text)[1], text)
        self.assertTrue(iaa.wsl_conf_has_umask('[automount]\noptions = "metadata,umask=0777"\n'))

    def test_a_live_mount_that_already_has_the_umask_is_known_from_findmnt(self):
        self.assertTrue(iaa.live_has_umask("rw,noatime,aname=drvfs;path=C:\\x5c;umask=077;uid=1000"))
        self.assertFalse(iaa.live_has_umask("rw,noatime,aname=drvfs;path=C:\\x5c;uid=1000"))
        self.assertFalse(iaa.live_has_umask("rw,aname=drvfs;umask=077;fmask=000"))

    def test_a_conf_that_is_not_utf8_stops_the_run_with_a_plain_line_and_changes_nothing(self):
        with open(self.conf, "wb") as fh:
            fh.write(b"[boot]\nsystemd=\xe9\n")
        rc, lines = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("UTF-8", lines[-1])
        self.assertEqual(self.sys.mutating(), [])

    def test_a_second_apply_never_overwrites_the_first_runs_backup_and_the_undo_leaves_a_later_edit_alone(self):
        self.write_conf("[boot]\nsystemd=true\n")
        self.sys.agent_can[("-r", "/mnt/c")] = True
        self.apply()
        bk = os.path.join(self.tmp, "bk")
        undo = os.path.join(bk, sorted(d for d in os.listdir(bk) if d.startswith("afa-agent-account-"))[0], "undo.sh")
        with open(undo, encoding="utf-8") as fh:
            line = [x for x in fh.read().splitlines() if "wsl.conf" in x][0]
        with open(self.conf, "a", encoding="utf-8") as fh:
            fh.write("# the owner added this later\n")
        edited = self.read_conf()
        out = subprocess.run(["bash", "-c", line], check=True, capture_output=True, text=True).stdout
        self.assertEqual(self.read_conf(), edited)
        self.assertIn("left alone", out)

    def test_only_a_whole_drive_counts_and_each_folder_once(self):
        self.sys.winmounts = ["/mnt/c", "/mnt/c", self.DOOR]   # /mnt/c is stacked twice on the tower; /Docker/host and the GPU drivers are in noise_mounts
        ctx = iaa.Ctx(None, self.sys, 0, 0, self.home)
        self.assertEqual(iaa.windows_mounts(ctx), ["/mnt/c", self.DOOR])

    def test_door_parent_is_the_folder_under_mnt_wsl_and_nothing_else(self):
        self.assertEqual(iaa.door_parent(self.DOOR), self.door_dir)
        self.assertIsNone(iaa.door_parent("/mnt/c"))
        self.assertIsNone(iaa.door_parent(self.door_root))

    def test_docker_desktops_own_copy_of_the_drive_is_denied_by_acl_and_proved(self):
        """14 Dec: /mnt/wsl/docker-desktop-bind-mounts/Debian/<hash> is a second mount of C: (a drive), mode 777, not touched by wsl.conf."""
        self.sys.winmounts = ["/mnt/c", self.DOOR]
        self.write_conf("[boot]\nsystemd=true\n")
        os.makedirs(self.door_dir)
        self.sys.acls[self.door_dir] = ["user::rwx"]
        self.sys.agent_can[("-r", "/mnt/c")] = True
        self.sys.agent_can[("-r", self.DOOR)] = True   # open until the deny entry on the folder above it stops the agent
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertIn(["setfacl", "-m", "u:afa-agent:---", self.door_dir], self.sys.log)
        self.assertEqual([x for x in lines if x.startswith("WSL RESTART")], [x for x in lines if x.startswith("WSL RESTART") and "/mnt/c" in x and self.DOOR not in x])

    def test_a_door_that_stays_open_is_a_failed_proof_even_with_wsl_conf_set(self):
        self.sys.winmounts = [self.DOOR]
        os.makedirs(self.door_dir)
        self.sys.acls[self.door_dir] = ["user::rwx"]
        self.sys.agent_can[("-r", self.DOOR)] = True
        self.sys.fail = ["setfacl", "-m", "u:afa-agent:---", self.door_dir]
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("setfacl", lines[-1])

    def test_a_door_folder_that_cannot_hold_an_acl_is_a_problem_before_anything_changes(self):
        self.sys.winmounts = [self.DOOR]
        self.sys.fstype[os.path.realpath(self.door_dir)] = "9p"
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("ACLs cannot be set there", lines[-1])
        self.assertEqual(self.sys.mutating(), [])


class DoorGuard(Base):
    """15 Dec 2026: WSL wipes /mnt/wsl at every start and Docker Desktop makes its folder again, so a deny set once was gone at the next start. Two systemd
    units (a path unit that watches, a service that sets the entry when it is missing) put it back each time, with no installer run."""

    def setUp(self):
        super().setUp()
        self.units = os.path.join(self.tmp, "etc", "systemd", "system")
        self.svc, self.pth = (os.path.join(self.units, "afa-door-guard." + x) for x in ("service", "path"))

    def apply(self):
        self.allow_proof(True)
        return self.main("--apply")

    def step_rows(self, lines):
        return [x for x in lines if "Docker Desktop's own copy" in x]

    def test_the_step_is_built_when_the_folder_exists_even_with_no_drive_mounted(self):
        """Docker Desktop may be stopped while the installer runs: the guard goes in anyway."""
        os.makedirs(self.door_root)
        self.assertEqual(self.sys.winmounts, [])
        _, lines = self.main()
        rows = self.step_rows(lines)
        self.assertEqual(len(rows), 1, lines)
        self.assertTrue(rows[0].endswith("will be done"))
        self.assertIn("nothing needs running again after a restart", rows[0])
        self.assertEqual(self.sys.mutating(), [])

    def test_no_wsl_folder_and_no_windows_drive_means_no_step(self):
        _, lines = self.main()
        self.assertEqual(self.step_rows(lines), [])

    def test_a_windows_drive_alone_builds_the_step(self):
        self.sys.winmounts = ["/mnt/c"]
        _, lines = self.main()
        self.assertEqual(len(self.step_rows(lines)), 1)

    def test_apply_writes_both_units_reloads_enables_then_sets_the_entry_on_a_folder_that_exists(self):
        os.makedirs(self.door_dir)
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        mut = self.sys.mutating()
        reload_at = mut.index(["systemctl", "daemon-reload"])
        enable_at = mut.index(["systemctl", "enable", "--now", "afa-door-guard.path", "afa-door-guard.service"])
        acl_at = mut.index(["setfacl", "-m", "u:afa-agent:---", self.door_dir])
        self.assertLess(reload_at, enable_at)
        self.assertLess(enable_at, acl_at)
        for path in (self.svc, self.pth):
            self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(self.sys.enabled, {"afa-door-guard.path", "afa-door-guard.service"})

    def test_the_path_unit_watches_mnt_wsl_and_the_folder_and_starts_the_service(self):
        os.makedirs(self.door_dir)
        self.apply()
        with open(self.pth, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("PathChanged=%s\n" % self.door_root, text)
        self.assertIn("PathChanged=%s\n" % self.door_dir, text)
        self.assertIn("Unit=afa-door-guard.service\n", text)
        self.assertIn("WantedBy=multi-user.target", text)
        self.assertNotIn("PathExists", text)   # that one would fire again and again while the folder stays

    def test_the_service_sets_the_entry_only_when_it_is_missing_and_has_no_start_limit(self):
        """Its own setfacl is a change the path unit sees: without the read-first test it would start itself for ever."""
        os.makedirs(self.door_dir)
        self.apply()
        with open(self.svc, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("StartLimitIntervalSec=0", text)
        self.assertIn("Type=oneshot", text)
        self.assertIn('getfacl -P -p "$$d"', text)   # systemd reads a single $ as a variable: a shell variable is written $$
        self.assertIn('grep -qx "user:afa-agent:---" || setfacl -P -m "u:afa-agent:---" "$$d"', text)
        self.assertIn('[ ! -L "$$d" ]', text)   # a link made by someone else is never followed
        self.assertIn('chown -h root:root "$$d"', text)   # a folder someone else made is taken over by root first
        self.assertNotIn("%u", text)   # systemd would expand a specifier
        self.assertLess(text.index("getfacl"), text.index("setfacl"))
        self.assertTrue(text.rstrip().endswith("WantedBy=multi-user.target"))
        self.assertIn(" sh %s\n" % self.door_dir, text)

    def test_the_service_text_really_sets_the_entry_when_run_by_sh(self):
        """The shell line inside ExecStart, run with systemd's own $$ turned back into $ and a fake setfacl/getfacl on PATH: set once, left alone the second time."""
        os.makedirs(self.door_dir)
        self.apply()
        with open(self.svc, encoding="utf-8") as fh:
            exec_line = [x for x in fh.read().splitlines() if x.startswith("ExecStart=")][0]
        script = exec_line[len("ExecStart=/bin/sh -c '"):exec_line.index("' sh ")].replace("$$", "$")
        bin_dir = os.path.join(self.tmp, "fakebin")
        os.makedirs(bin_dir)
        state = os.path.join(self.tmp, "acl-state")
        for name, body in (("getfacl", 'if [ -f "%s" ]; then echo "user:afa-agent:---"; fi\n' % state),
                           ("setfacl", 'echo run >> "%s.log"; echo set > "%s"\n' % (state, state))):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as fh:
                fh.write("#!/bin/sh\n" + body)
            os.chmod(path, 0o755)
        env = dict(os.environ, PATH=bin_dir + ":" + os.environ["PATH"])
        gone = os.path.join(self.tmp, "not-there")
        for _ in range(2):
            subprocess.run(["sh", "-c", script, "sh", gone, self.door_dir], check=True, env=env)
        with open(state + ".log") as fh:
            self.assertEqual(fh.read().split(), ["run"])   # one write: the folder that is not there is skipped, the second pass finds the entry

    def test_done_needs_both_files_exact_both_units_enabled_and_the_entry_when_the_folder_exists(self):
        os.makedirs(self.door_dir)
        self.apply()
        _, lines = self.main()
        self.assertTrue(self.step_rows(lines)[0].endswith("done"), lines)
        self.sys.enabled.discard("afa-door-guard.path")
        self.assertTrue(self.step_rows(self.main()[1])[0].endswith("will be done"))
        self.sys.enabled.add("afa-door-guard.path")
        with open(self.pth, "a") as fh:
            fh.write("# edited\n")
        self.assertTrue(self.step_rows(self.main()[1])[0].endswith("will be done"))
        self.apply()
        self.sys.acls[self.door_dir] = ["user::rwx"]   # Docker Desktop made the folder again: no entry on it
        self.assertTrue(self.step_rows(self.main()[1])[0].endswith("will be done"))
        os.rmdir(self.door_dir)   # folder gone (WSL started, Docker Desktop not yet): nothing to put an entry on, the step stands
        self.assertTrue(self.step_rows(self.main()[1])[0].endswith("done"))

    def test_a_missing_unit_file_is_not_done(self):
        os.makedirs(self.door_root)
        self.apply()
        os.unlink(self.svc)
        self.assertTrue(self.step_rows(self.main()[1])[0].endswith("will be done"))

    def test_without_systemd_as_process_1_the_check_names_the_problem_and_apply_changes_nothing(self):
        os.makedirs(self.door_root)
        os.rmdir(self.systemd_run)
        rc, lines = self.main()
        self.assertEqual(rc, 1, lines)
        self.assertIn("systemd=true", lines[-1])
        self.assertIn("[boot]", lines[-1])
        rc, lines = self.apply()
        self.assertEqual(rc, 1)
        self.assertIn("systemd", lines[-1])
        self.assertEqual([c for c in self.sys.mutating() if c[0] not in ("groupadd", "useradd", "usermod")], [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "etc", "wsl.conf")))   # never written

    def test_undo_stops_the_units_removes_the_files_reloads_and_takes_the_entry_off(self):
        os.makedirs(self.door_dir)
        self.apply()
        bk = os.path.join(self.tmp, "bk")
        with open(os.path.join(bk, sorted(os.listdir(bk))[0], "undo.sh"), encoding="utf-8") as fh:
            lines = [x for x in fh.read().splitlines() if "afa-door-guard" in x or self.door_dir in x]
        text = "\n".join(lines)
        self.assertIn("systemctl disable --now afa-door-guard.path afa-door-guard.service", text)
        self.assertIn("rm -f %s %s" % (self.pth, self.svc), text)
        self.assertIn("setfacl -P -x", text)   # the entry comes off, then the whole ACL if no other named entry is left (no stray mask line)
        self.assertIn("setfacl -P -b", text)
        self.assertIn("afa-agent %s" % self.door_dir, text)
        self.assertLess(text.index("systemctl disable"), text.index("rm -f"))
        self.assertLess(text.index("rm -f"), text.index("setfacl -P -x"))

    def test_the_proof_fails_when_the_agent_can_still_open_the_folder(self):
        os.makedirs(self.door_dir)
        self.allow_proof(True)
        self.sys.agent_can[("-r", self.door_dir)] = True
        rc, lines = self.main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("the agent can open %s" % self.door_dir, lines[-1])

    def test_a_second_apply_changes_nothing(self):
        os.makedirs(self.door_dir)
        self.apply()
        self.sys.log.clear()
        rc, lines = self.apply()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertEqual([c for c in self.sys.mutating() if c[0] == "systemctl" or c[:2] == ["setfacl", "-m"] and self.door_dir in c], [])


if __name__ == "__main__":
    unittest.main()

"""install_pinned.py: the one command a person types to put the guard, the wall, lane_merge.py and the lane board scripts live at ONE pinned
commit. Every repo, remote and "home" here is a throwaway folder and every private word is made up; nothing touches the live ~/.claude.
The wall's installer and the corpus check are tiny stand-ins committed in the fake repo; install_scripts.py is the real one."""

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "install_pinned.py"
REAL_INSTALL_SCRIPTS = (HERE.parent / "install_scripts.py").read_bytes()
sys.path.insert(0, str(HERE.parent))
import install_pinned as ip  # noqa: E402

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
TREE = "global/.claude"
WALL_OK = '#!/usr/bin/env bash\necho "wall ran $1" > "$HOME/wall-ran"\necho "WALL OK"\n'
WALL_BAD = '#!/usr/bin/env bash\necho "WALL FAILED made-up reason after undoing itself"\nexit 1\n'
CORPUS_OK = 'print("CORPUS PASS 1 cases")\n'
CORPUS_BAD = 'import sys\nprint("CORPUS FAIL case-1: made-up")\nsys.exit(1)\n'
SCRIPTS_FAIL = b"import sys\nsys.exit(2)\n"


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        root = Path(self._t.name)
        self.root = root
        self.origin, self.dev, self.work = root / "origin.git", root / "dev", root / "work"
        self.user = root / "u"
        self.home = self.user / ".claude"
        self.home.mkdir(parents=True)
        self.terms = root / "terms.json"
        self.terms.write_text('{"name1": "zorbulon", "name2": "quixotic-co"}')
        self.sh("git", "-c", "init.defaultBranch=main", "init", "-q", "--bare", str(self.origin), cwd=root)
        self.sh("git", "clone", "-q", str(self.origin), str(self.dev), cwd=root)
        self.git(self.dev, "checkout", "-q", "-b", "main")
        self.sh("git", "clone", "-q", str(self.origin), str(self.work), cwd=root)

    def sh(self, *cmd, cwd=None):
        return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()

    def git(self, repo, *args):
        return self.sh("git", "-C", str(repo), *args)

    def publish(self, hooks=None, scripts=None, wall=WALL_OK, corpus=CORPUS_OK, installer=REAL_INSTALL_SCRIPTS, modes=None, push=True, wall_files=None):
        """Commit to dev (and push to origin main); the files are {name: text}. wall_files is {live name: text} for the wall's five files. Returns the commit."""
        files = {TREE + "/hooks/" + k: v for k, v in (hooks or {}).items()}
        for k, v in (wall_files or {}).items():
            files[TREE + ("/hooks/" if k == "secret_resolve.py" else "/no-ai-wall/") + k] = v
        files.update({TREE + "/scripts/" + k: v for k, v in (scripts or {}).items()})
        files[TREE + "/no-ai-wall/install.sh"] = wall
        files[TREE + "/scripts/guard_corpus_check.py"] = corpus
        files[TREE + "/scripts/install_scripts.py"] = installer
        for rel, data in files.items():
            p = self.dev / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else data.encode())
            os.chmod(p, (modes or {}).get(rel, 0o644))
        self.git(self.dev, "add", "-A")
        self.git(self.dev, "commit", "-qm", "c")
        if push:
            self.git(self.dev, "push", "-q", "origin", "main")
            self.git(self.work, "fetch", "-q", "origin")
        else:
            self.git(self.work, "fetch", "-q", str(self.dev), "main")
        return self.git(self.dev, "rev-parse", "HEAD")

    def live(self, kind, name, text=None, mode=0o644):
        p = self.home / kind / name
        if text is None:
            return p.read_text() if p.exists() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        os.chmod(p, mode)

    def run_ip(self, commit, *args, stdin="", hooks=("h.py",), scripts=("s.py",), env=None):
        cmd = [sys.executable, "-I", str(SCRIPT), commit, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
               "--hooks", *hooks, *(["--scripts", *scripts] if scripts and "--hooks-only" not in args else []), *args]
        return subprocess.run(cmd, capture_output=True, text=True, input=stdin, env=dict(GIT_ENV, **(env or {})))

    def backups(self):
        d = self.home / "state" / "pinned-install-backups"
        return sorted(d.iterdir()) if d.exists() else []


class DryRun(Base):
    def test_dry_run_changes_nothing_and_backs_up_nothing(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        self.live("hooks", "h.py", "h-local")
        p = self.run_ip(c, "--dry-run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("DRY RUN: nothing changed", p.stdout)
        self.assertIn("terms test ok", p.stdout)
        self.assertIn("CORPUS PASS", p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h-local")
        self.assertIsNone(self.live("scripts", "s.py"))
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.user / "wall-ran").exists())

    def test_not_confirmed_changes_nothing(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        p = self.run_ip(c, stdin="n\n")
        self.assertEqual(p.returncode, 3)
        self.assertIn("nothing was changed", p.stdout)
        self.assertIsNone(self.live("hooks", "h.py"))
        self.assertEqual(self.backups(), [])


class Refusals(Base):
    def test_commit_not_on_origin_main_is_refused(self):
        self.publish(hooks={"h.py": "h1"}, scripts={"s.py": "s1"})
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, push=False)
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not on origin/main", p.stderr)
        self.assertIsNone(self.live("hooks", "h.py"))

    def test_unknown_commit_is_refused(self):
        self.publish(hooks={"h.py": "h1"}, scripts={"s.py": "s1"})
        p = self.run_ip("0123456789abcdef0123456789abcdef01234567", "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("unknown commit", p.stderr)

    def test_a_missing_file_is_refused_before_any_change(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        p = self.run_ip(c, "--yes", hooks=("h.py", "absent.py"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("absent.py", p.stderr)
        self.assertIsNone(self.live("hooks", "h.py"))

    def test_a_private_value_in_a_new_copy_stops_before_any_change(self):
        c = self.publish(hooks={"h.py": "h2 ZORBULON"}, scripts={"s.py": "s2"})
        self.live("hooks", "h.py", "h1")
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("terms test FAIL  hooks/h.py: name1", p.stdout)
        self.assertNotIn("zorbulon", (p.stdout + p.stderr).lower().replace("name1", ""))
        self.assertEqual(self.live("hooks", "h.py"), "h1")
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.user / "wall-ran").exists())

    def test_a_failing_corpus_stops_before_any_change(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, corpus=CORPUS_BAD)
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("corpus did not pass", p.stderr)
        self.assertEqual(self.backups(), [])


class Install(Base):
    def test_a_good_install_puts_the_commit_live_and_proves_it(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, modes={TREE + "/scripts/s.py": 0o755})
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(p.stdout.strip().splitlines()[-1].startswith("PINNED INSTALL OK %s files 2 unmatched 0" % c[:7]), p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h2")
        self.assertEqual(self.live("scripts", "s.py"), "s2")
        self.assertTrue(os.stat(self.home / "scripts" / "s.py").st_mode & stat.S_IXUSR)
        self.assertIn("wall ran " + c, (self.user / "wall-ran").read_text())

    def test_an_older_committed_version_is_changed_not_unmatched(self):
        self.publish(hooks={"h.py": "h1"}, scripts={"s.py": "s1"})
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        self.live("hooks", "h.py", "h1")
        self.live("scripts", "s.py", "s1")
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("hook     changed   h.py", p.stdout)
        self.assertNotIn("UNMATCHED", p.stdout)
        self.assertIn("unmatched 0", p.stdout)

    def test_an_unmatched_hook_and_script_are_backed_up_and_installed(self):
        self.publish(hooks={"h.py": "h1"}, scripts={"s.py": "s1"})
        c = self.publish(hooks={"h.py": "h2\nkept\n"}, scripts={"s.py": "s2"}, modes={TREE + "/scripts/s.py": 0o755})
        self.live("hooks", "h.py", "old-form\nkept\n", mode=0o700)
        self.live("scripts", "s.py", "local-s", mode=0o750)
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("hook     UNMATCHED h.py  (1 running line(s) not in the new copy)", p.stdout)
        self.assertIn("script   UNMATCHED s.py  (1 running line(s) not in the new copy)", p.stdout)
        self.assertTrue(p.stdout.strip().splitlines()[-1].endswith("files 2 unmatched 2"), p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h2\nkept\n")
        self.assertEqual(self.live("scripts", "s.py"), "s2")
        self.assertEqual(stat.S_IMODE(os.stat(self.home / "hooks" / "h.py").st_mode), 0o700)  # a live file keeps its mode
        self.assertEqual(stat.S_IMODE(os.stat(self.home / "scripts" / "s.py").st_mode), 0o750)
        (bk,) = self.backups()
        self.assertEqual((bk / "files" / "hooks" / "h.py").read_text(), "old-form\nkept\n")
        self.assertEqual((bk / "files" / "scripts" / "s.py").read_text(), "local-s")

    def test_undo_sh_puts_everything_back_and_removes_what_was_new(self):
        self.publish(hooks={"h.py": "h1"}, scripts={"s.py": "s1"})
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2", "t.py": "t2"})
        self.live("hooks", "h.py", "h-local")
        p = self.run_ip(c, "--yes", scripts=("s.py", "t.py"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.live("scripts", "t.py"), "t2")
        (bk,) = self.backups()
        subprocess.run(["bash", str(bk / "undo.sh")], check=True, capture_output=True)
        self.assertEqual(self.live("hooks", "h.py"), "h-local")
        self.assertIsNone(self.live("scripts", "s.py"))
        self.assertIsNone(self.live("scripts", "t.py"))

    def test_a_failing_wall_leaves_the_hooks_and_scripts_alone(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall=WALL_BAD)
        self.live("hooks", "h.py", "h-local")
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 1)
        self.assertIn("PINNED INSTALL FAILED the wall installer did not finish with WALL OK", p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h-local")
        self.assertIsNone(self.live("scripts", "s.py"))

    def test_a_failing_scripts_step_puts_the_hooks_and_scripts_back(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, installer=SCRIPTS_FAIL)
        self.live("hooks", "h.py", "h-local")
        self.live("scripts", "s.py", "s-local")
        p = self.run_ip(c, "--yes")
        self.assertEqual(p.returncode, 1)
        self.assertIn("PINNED INSTALL FAILED the scripts step failed", p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h-local")
        self.assertEqual(self.live("scripts", "s.py"), "s-local")


class HooksOnly(Base):
    """--hooks-only: the one-hook route (secret-guard.py from a pinned commit). No wall, no scripts; a live copy that matches no committed
    version (drift) is refused unless --accept-unmatched; every installed hook is compared by sha256 with the commit's blob, and a mismatch puts it back."""

    def test_installs_only_the_hook_without_the_wall_or_scripts_and_prints_its_sha256(self):
        self.publish(hooks={"h.py": "h1"})  # the older committed version the live copy equals: not drift
        c = self.publish(hooks={"h.py": "h2"}, wall=WALL_BAD)  # a wall installer that always fails: it must not run
        self.live("hooks", "h.py", "h1")
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.live("hooks", "h.py"), "h2")
        self.assertFalse((self.user / "wall-ran").exists())
        self.assertFalse((self.home / "scripts").exists())
        self.assertIn("PINNED INSTALL OK", p.stdout)
        import hashlib
        self.assertIn("sha256 hooks/h.py " + hashlib.sha256(b"h2").hexdigest(), p.stdout)

    def test_a_dry_run_changes_nothing(self):
        self.publish(hooks={"h.py": "h1"})
        c = self.publish(hooks={"h.py": "h2"})
        self.live("hooks", "h.py", "h1")
        p = self.run_ip(c, "--hooks-only", "--dry-run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("DRY RUN", p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h1")
        self.assertEqual(self.backups(), [])

    def test_drift_a_live_copy_equal_to_no_committed_version_is_refused_and_nothing_changes(self):
        c = self.publish(hooks={"h.py": "h2"})
        self.live("hooks", "h.py", "hand-edited")
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("DRIFT", p.stdout + p.stderr)
        self.assertIn("--accept-unmatched", p.stdout + p.stderr)
        self.assertEqual(self.live("hooks", "h.py"), "hand-edited")
        self.assertEqual(self.backups(), [])

    def test_accept_unmatched_backs_the_drifted_copy_up_and_replaces_it(self):
        c = self.publish(hooks={"h.py": "h2"})
        self.live("hooks", "h.py", "hand-edited")
        p = self.run_ip(c, "--hooks-only", "--yes", "--accept-unmatched")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.live("hooks", "h.py"), "h2")
        self.assertEqual((self.backups()[0] / "files" / "hooks" / "h.py").read_text(), "hand-edited")

    def test_a_copy_that_does_not_match_the_commits_blob_is_put_back_and_refused(self):
        from unittest import mock
        self.publish(hooks={"h.py": "h2"})  # h2 is an older committed version of the hook, so the live "h2" is not drift
        c = self.publish(hooks={"h.py": "h3"})
        self.live("hooks", "h.py", "h2")
        real = ip.atomic_copy
        ip.atomic_copy = lambda data, dest, mode: real(b"corrupted", dest, mode)  # the copy lands with other bytes than the blob
        try:
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                rc = ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                              "--hooks", "h.py", "--hooks-only", "--yes"])
        finally:
            ip.atomic_copy = real
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("PINNED INSTALL FAILED", out.getvalue())
        self.assertEqual(self.live("hooks", "h.py"), "h2")

    def test_a_real_undo_script_that_fails_is_reported_and_never_called_put_back(self):
        # the real undo.sh runs: its backup copy is moved away first, so its cp fails and it must exit non-zero
        from unittest import mock
        self.publish(hooks={"h.py": "h2"})
        c = self.publish(hooks={"h.py": "h3"})
        self.live("hooks", "h.py", "h2")
        real_copy = ip.atomic_copy

        def corrupt_and_lose_backup(data, dest, mode):
            for f in (self.home / "state" / "pinned-install-backups").glob("*/files/hooks/h.py"):
                os.rename(f, str(f) + ".moved")
            real_copy(b"corrupted", dest, mode)
        ip.atomic_copy = corrupt_and_lose_backup
        try:
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                rc = ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                              "--hooks", "h.py", "--hooks-only", "--yes"])
        finally:
            ip.atomic_copy = real_copy
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("NOT put back: ", out.getvalue())
        self.assertNotIn("were put back", out.getvalue())
        self.assertNotIn("they were put back", out.getvalue())

    def test_undo_sh_exits_non_zero_when_a_copy_fails_and_still_tries_the_rest(self):
        bk = Path(tempfile.mkdtemp(dir=str(self.user))) / "bk"
        live_a, live_b = self.user / "a", self.user / "b"
        live_a.write_text("A-new")
        live_b.write_text("B-new")
        undo = ip.write_backup(str(bk), [(str(live_a), "a"), (str(live_b), "b")])
        live_b.write_text("B-changed")  # after the backup was taken
        os.rename(bk / "files" / "a", bk / "files" / "a.moved")
        r = subprocess.run(["bash", undo], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("put back from", r.stdout)
        self.assertEqual(live_b.read_text(), "B-new")  # a's failure did not stop b from being restored

    def test_a_scripts_step_failure_with_a_failing_undo_is_reported_not_called_put_back(self):
        from unittest import mock
        import subprocess as sp
        self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        c = self.publish(hooks={"h.py": "h3"}, scripts={"s.py": "s3"})
        self.live("hooks", "h.py", "h2")
        self.live("scripts", "s.py", "s2")
        real_run = ip.subprocess.run

        def fake_run(cmd, *args, **kw):
            if isinstance(cmd, list) and any(str(x).endswith("install_scripts.py") for x in cmd[:3]):
                for f in (self.home / "state" / "pinned-install-backups").glob("*/files/*/*.py"):
                    os.rename(f, str(f) + ".moved")
                return sp.CompletedProcess(cmd, 2, "", "boom")
            return real_run(cmd, *args, **kw)
        with mock.patch.object(ip.subprocess, "run", fake_run), mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
            with self.assertRaises(SystemExit) as ex:  # die(..., code=1) exits
                ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                         "--hooks", "h.py", "--scripts", "s.py", "--yes"])
        self.assertEqual(ex.exception.code, 1, out.getvalue())
        self.assertIn("NOT put back: ", out.getvalue())
        self.assertNotIn("were put back", out.getvalue())

    def test_a_script_copy_failure_with_a_working_undo_says_put_back_and_the_hook_is_restored(self):
        from unittest import mock
        self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        c = self.publish(hooks={"h.py": "h3"}, scripts={"s.py": "s3"})
        self.live("hooks", "h.py", "h2")
        self.live("scripts", "s.py", "hand-edited-script")  # matches no committed version: UNMATCHED, copied by install_pinned itself
        real_copy = ip.atomic_copy

        def fail_for_scripts(data, dest, mode):
            if "/scripts/" in dest:
                raise OSError("disk full")
            real_copy(data, dest, mode)
        ip.atomic_copy = fail_for_scripts
        try:
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                with self.assertRaises(SystemExit) as ex:  # die(..., code=1) exits
                    ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                             "--hooks", "h.py", "--scripts", "s.py", "--yes"])
        finally:
            ip.atomic_copy = real_copy
        self.assertEqual(ex.exception.code, 1, out.getvalue())
        self.assertIn("were put back", out.getvalue())
        self.assertEqual(self.live("hooks", "h.py"), "h2")
        self.assertEqual(self.live("scripts", "s.py"), "hand-edited-script")

    def test_undo_sh_prints_one_line_per_file_and_the_report_names_which_was_not_put_back(self):
        bk = Path(tempfile.mkdtemp(dir=str(self.user))) / "bk"
        live_a, live_b = self.user / "a.py", self.user / "b.py"
        live_a.write_text("A-old")
        live_b.write_text("B-old")
        undo = ip.write_backup(str(bk), [(str(live_a), "a.py"), (str(live_b), "b.py")])
        live_a.write_text("A-new")
        live_b.write_text("B-new")
        os.rename(bk / "files" / "a.py", bk / "files" / "a.py.moved")  # a.py cannot be restored
        done = subprocess.run(["bash", undo], capture_output=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("FAILED %s" % live_a, done.stdout.decode())
        self.assertIn("restored %s" % live_b, done.stdout.decode())
        words = ip.undo_words(done, undo, str(bk), "hooks")
        self.assertIn("NOT put back: %s" % live_a, words)
        self.assertIn("restored: %s" % live_b, words)
        self.assertNotIn(str(live_b), words.split("restored:")[0])  # b is not listed among the failures
        self.assertEqual(live_b.read_text(), "B-old")
        self.assertEqual(live_a.read_text(), "A-new")

    def test_undo_words_says_put_back_only_for_a_clean_undo_and_names_what_it_was(self):
        class Done:
            returncode = 0
            stdout = b"restored /x/h.py\nput back from /bk\n"
            stderr = b""
        self.assertEqual(ip.undo_words(Done, "/bk/undo.sh", "/bk", "hooks"), "the hooks were put back from /bk")

    def test_hooks_only_with_a_scripts_list_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        p = subprocess.run([sys.executable, "-I", str(SCRIPT), c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                            "--hooks", "h.py", "--scripts", "s.py", "--hooks-only", "--yes"], capture_output=True, text=True, env=dict(GIT_ENV))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--scripts", p.stderr)
        self.assertEqual(self.backups(), [])

    def test_a_hook_copy_that_fails_runs_the_undo_and_says_hooks_not_scripts(self):
        from unittest import mock
        self.publish(hooks={"h.py": "h2"})
        c = self.publish(hooks={"h.py": "h3"})
        self.live("hooks", "h.py", "h2")
        real_copy = ip.atomic_copy

        def boom(data, dest, mode):
            raise OSError("disk full")
        ip.atomic_copy = boom
        try:
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                with self.assertRaises(SystemExit) as ex:
                    ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                             "--hooks", "h.py", "--hooks-only", "--yes"])
        finally:
            ip.atomic_copy = real_copy
        self.assertEqual(ex.exception.code, 1, out.getvalue())
        self.assertIn("copying hooks/h.py failed", out.getvalue())
        self.assertIn("the hooks were put back", out.getvalue())
        self.assertNotIn("scripts", out.getvalue().split("copying hooks/h.py failed")[1])
        self.assertEqual(self.live("hooks", "h.py"), "h2")

    def test_a_hook_copy_that_fails_with_a_failing_undo_names_the_file_not_put_back(self):
        from unittest import mock
        self.publish(hooks={"h.py": "h2"})
        c = self.publish(hooks={"h.py": "h3"})
        self.live("hooks", "h.py", "h2")
        real_copy = ip.atomic_copy

        def lose_backup_then_boom(data, dest, mode):
            for f in (self.home / "state" / "pinned-install-backups").glob("*/files/hooks/h.py"):
                os.rename(f, str(f) + ".moved")
            raise OSError("disk full")
        ip.atomic_copy = lose_backup_then_boom
        try:
            with mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
                with self.assertRaises(SystemExit) as ex:
                    ip.main([c, "--repo", str(self.work), "--home", str(self.home), "--terms", str(self.terms),
                             "--hooks", "h.py", "--hooks-only", "--yes"])
        finally:
            ip.atomic_copy = real_copy
        self.assertEqual(ex.exception.code, 1, out.getvalue())
        self.assertIn("NOT put back: %s" % (self.home / "hooks" / "h.py"), out.getvalue())
        self.assertNotIn("were put back", out.getvalue())

    def test_accept_unmatched_without_hooks_only_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"})
        p = self.run_ip(c, "--yes", "--accept-unmatched")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--hooks-only", p.stderr)
        self.assertEqual(self.backups(), [])

    def test_a_failing_corpus_still_stops_before_any_change(self):
        c = self.publish(hooks={"h.py": "h2"}, corpus=CORPUS_BAD)
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIsNone(self.live("hooks", "h.py"))

    def test_a_commit_not_on_origin_main_is_still_refused(self):
        c = self.publish(hooks={"h.py": "h2"}, push=False)
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not on origin/main", p.stdout + p.stderr)
        self.assertIsNone(self.live("hooks", "h.py"))


WALL_NAMES = ("no_ai_wall.py", "no_ai_wall.sh", "no-ai-wall-guard.py", "secret_resolve.py", "wall_cleanup.py")


class OsLock(Base):
    """The OS lock (install_wall_lock.py) puts the wall's five files in a root-owned folder and the wall's own installer then refuses; the pinned install
    checks that folder against the commit instead. WALL_LOCKED_DIR stands in for /usr/local/lib/afa-wall; WALL_BAD is the installer, so any run of it fails."""

    def lock_dir(self, files):
        d = self.root / "locked"
        d.mkdir()
        for k, v in files.items():
            (d / k).write_text(v)
        return d

    def test_a_locked_wall_equal_to_the_commit_passes_and_the_install_goes_on(self):
        files = {n: "wall file " + n for n in WALL_NAMES}
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall=WALL_BAD, wall_files=files)
        d = self.lock_dir(files)
        p = self.run_ip(c, "--yes", env={"WALL_LOCKED_DIR": str(d)})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("WALL OK locked wall", p.stdout)
        self.assertTrue(p.stdout.strip().splitlines()[-1].startswith("PINNED INSTALL OK %s" % c[:7]), p.stdout)
        self.assertEqual(self.live("hooks", "h.py"), "h2")
        self.assertEqual(self.live("scripts", "s.py"), "s2")
        self.assertFalse((self.user / "wall-ran").exists())  # the wall's installer never ran
        for n in WALL_NAMES:  # and the locked folder was only read
            self.assertEqual((d / n).read_text(), files[n])

    def test_a_locked_wall_that_differs_stops_before_any_change_and_prints_the_one_sudo_line(self):
        files = {n: "wall file " + n for n in WALL_NAMES}
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall=WALL_OK, wall_files=files)
        self.live("hooks", "h.py", "h-local")
        d = self.lock_dir(dict(files, **{"no_ai_wall.py": "an older wall"}))
        (d / "stray.py").write_text("x")
        p = self.run_ip(c, "--yes", env={"WALL_LOCKED_DIR": str(d)})
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("the wall is under the OS lock", p.stderr)
        self.assertIn("no_ai_wall.py", p.stderr)
        self.assertIn("stray.py (extra)", p.stderr)
        self.assertNotIn("wall_cleanup.py,", p.stderr)  # the files that match are not named
        self.assertIn("sudo -v && curl -fsSL \"$U\" | sudo python3 -I - --commit %s --apply" % c, p.stderr)
        self.assertIn("/%s/global/.claude/scripts/install_wall_lock.py" % c, p.stderr)
        self.assertEqual(self.live("hooks", "h.py"), "h-local")
        self.assertIsNone(self.live("scripts", "s.py"))
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.user / "wall-ran").exists())

    def test_a_locked_wall_with_a_file_missing_stops_too(self):
        files = {n: "wall file " + n for n in WALL_NAMES}
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall_files=files)
        d = self.lock_dir({k: v for k, v in files.items() if k != "wall_cleanup.py"})
        p = self.run_ip(c, "--dry-run", env={"WALL_LOCKED_DIR": str(d)})
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("wall_cleanup.py", p.stderr)

    def test_a_dry_run_on_a_matching_locked_wall_changes_nothing(self):
        files = {n: "wall file " + n for n in WALL_NAMES}
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall=WALL_BAD, wall_files=files)
        p = self.run_ip(c, "--dry-run", env={"WALL_LOCKED_DIR": str(self.lock_dir(files))})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("DRY RUN: nothing changed", p.stdout)
        self.assertIn("leave the wall alone", p.stdout)
        self.assertEqual(self.backups(), [])

    def test_a_matching_locked_wall_is_not_held_to_the_old_wall_folder_in_the_terms_test(self):
        # the wall's old folder holds only a stub after a lock install; the locked copy equals the commit, so a made-up term inside it must not stop the install
        files = {n: "wall file " + n + " zorbulon" for n in WALL_NAMES}
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall=WALL_BAD, wall_files=files)
        p = self.run_ip(c, "--yes", env={"WALL_LOCKED_DIR": str(self.lock_dir(files))})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_no_lock_folder_keeps_the_wall_installer_path(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"}, wall_files={n: "wall file " + n for n in WALL_NAMES})
        p = self.run_ip(c, "--yes", env={"WALL_LOCKED_DIR": str(self.root / "no-such-lock-folder")})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("wall ran " + c, (self.user / "wall-ran").read_text())
        self.assertNotIn("locked wall", p.stdout)

    def test_a_folder_without_no_ai_wall_py_is_not_a_lock(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        d = self.root / "empty-lock"
        d.mkdir()
        p = self.run_ip(c, "--yes", env={"WALL_LOCKED_DIR": str(d)})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("wall ran " + c, (self.user / "wall-ran").read_text())


class TermsTest(unittest.TestCase):
    TERMS = {"k1": b"zorbulon"}

    def test_more_of_a_value_than_the_running_copy_fails(self):
        self.assertEqual(ip.terms_test([("a", b"Zorbulon zorbulon", b"zorbulon")], self.TERMS), ["a: k1"])

    def test_the_same_count_passes(self):
        self.assertEqual(ip.terms_test([("a", b"zorbulon x", b"y zorbulon")], self.TERMS), [])

    def test_a_value_in_a_file_with_no_running_copy_fails(self):
        self.assertEqual(ip.terms_test([("a", b"zorbulon", None)], self.TERMS), ["a: k1"])

    def test_more_placeholder_addresses_fail_without_a_term(self):
        out = ip.terms_test([("a", b"me@example.com you@example.org", b"me@example.com")], self.TERMS)
        self.assertEqual(out, ["a: more placeholder addresses than the running copy"])

    def test_values_are_never_in_the_output(self):
        out = ip.terms_test([("a", b"zorbulon", None)], self.TERMS)
        self.assertNotIn("zorbulon", " ".join(out))


class HookPaths(Base):
    """A --hooks name is a plain file name inside the hooks folder: no '/', no '..', not absolute; the hooks folder and the live hook file are
    not symlinks. Each refusal is exit 2 before any backup or copy."""

    def refused(self, p):
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(self.backups(), [])

    def test_a_name_with_dot_dot_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"})
        (self.user / "x").write_text("outside")
        for extra in (("--hooks-only", "--yes"), ("--yes",)):
            p = self.run_ip(c, *extra, hooks=("../x",))
            self.refused(p)
            self.assertIn("plain file name", p.stderr)
        self.assertEqual((self.user / "x").read_text(), "outside")

    def test_an_absolute_name_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"})
        target = self.user / "abs.py"
        target.write_text("outside")
        p = self.run_ip(c, "--hooks-only", "--yes", hooks=(str(target),))
        self.refused(p)
        self.assertEqual(target.read_text(), "outside")

    def test_a_name_with_a_slash_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"})
        p = self.run_ip(c, "--hooks-only", "--yes", hooks=("sub/h.py",))
        self.refused(p)

    def test_a_script_name_with_dot_dot_is_refused(self):
        c = self.publish(hooks={"h.py": "h2"}, scripts={"s.py": "s2"})
        p = self.run_ip(c, "--yes", scripts=("../s.py",))
        self.refused(p)

    def test_a_symlinked_hooks_folder_is_refused_and_the_target_is_untouched(self):
        self.publish(hooks={"h.py": "h1"})
        c = self.publish(hooks={"h.py": "h2"})
        real = self.user / "realhooks"
        real.mkdir()
        (real / "h.py").write_text("h1")
        (self.home / "hooks").symlink_to(real)
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.refused(p)
        self.assertIn("symlink", p.stderr)
        self.assertEqual((real / "h.py").read_text(), "h1")

    def test_a_symlinked_hook_file_is_refused_and_the_target_is_untouched(self):
        self.publish(hooks={"h.py": "h1"})
        c = self.publish(hooks={"h.py": "h2"})
        elsewhere = self.user / "elsewhere.py"
        elsewhere.write_text("h1")
        (self.home / "hooks").mkdir()
        (self.home / "hooks" / "h.py").symlink_to(elsewhere)
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.refused(p)
        self.assertIn("symlink", p.stderr)
        self.assertEqual(elsewhere.read_text(), "h1")
        self.assertTrue((self.home / "hooks" / "h.py").is_symlink())

    def test_a_plain_file_in_a_plain_folder_still_installs(self):
        self.publish(hooks={"h.py": "h1"})
        c = self.publish(hooks={"h.py": "h2"})
        self.live("hooks", "h.py", "h1")
        p = self.run_ip(c, "--hooks-only", "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()

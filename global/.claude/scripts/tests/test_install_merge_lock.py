"""Tests for install_merge_lock.py: a made-up root in a temporary folder, the repo's real four scripts, made-up lists."""
import contextlib
import hashlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
import install_merge_lock as inst  # noqa: E402

SECRET_LIST_TEXT = "made-up-owner/made-up-repo-zzz\n"


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = inst.main(list(argv))
    return code, out.getvalue()


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="merge-lock-test-")
        self.root = os.path.join(self.tmp, "root")
        os.makedirs(os.path.join(self.root, "usr", "local", "lib"))
        self.lists = os.path.join(self.tmp, "afa")
        os.makedirs(self.lists)
        for name in inst.LIST_FILES:
            with open(os.path.join(self.lists, name), "w") as f:
                f.write(SECRET_LIST_TEXT + name + "\n")
        self.lock = os.path.join(self.root, "usr", "local", "lib", "afa-merge")
        self.base = ["--root", self.root, "--lists-from", self.lists, "--owner-uid", str(os.getuid()), "--owner-gid", str(os.getgid()), "--no-git-check"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_installs_all_six_with_modes_and_hashes(self):
        code, out = run(*self.base)
        self.assertEqual(code, 0, out)
        self.assertEqual(stat.S_IMODE(os.stat(self.lock).st_mode), 0o755)
        for name in inst.SCRIPT_FILES:
            with open(os.path.join(SCRIPTS, name), "rb") as f:
                want = f.read()
            path = os.path.join(self.lock, name)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), want)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
            self.assertIn(hashlib.sha256(want).hexdigest()[:12], out)
        for name in inst.LIST_FILES:
            path = os.path.join(self.lock, name)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        self.assertTrue(out.strip().splitlines()[-1].startswith("PASS installed 6 files"))

    def test_never_prints_list_contents(self):
        code, out = run(*self.base)
        self.assertEqual(code, 0)
        self.assertNotIn("made-up-repo-zzz", out)
        code, out = run(*self.base, "--dry-run")
        self.assertNotIn("made-up-repo-zzz", out)

    def test_leaves_no_temporary_files(self):
        run(*self.base)
        self.assertEqual(sorted(os.listdir(self.lock)), sorted(inst.SCRIPT_FILES + inst.LIST_FILES))

    def test_run_twice_refreshes_a_changed_list(self):
        run(*self.base)
        with open(os.path.join(self.lists, "merge-repos.txt"), "w") as f:
            f.write("another/one\n")
        code, out = run(*self.base)
        self.assertEqual(code, 0, out)
        with open(os.path.join(self.lock, "merge-repos.txt")) as f:
            self.assertEqual(f.read(), "another/one\n")

    def test_fixes_a_folder_with_the_wrong_mode(self):
        os.makedirs(self.lock)
        os.chmod(self.lock, 0o777)
        code, out = run(*self.base)
        self.assertEqual(code, 0, out)
        self.assertEqual(stat.S_IMODE(os.stat(self.lock).st_mode), 0o755)

    def test_missing_list_refuses_and_writes_nothing(self):
        os.unlink(os.path.join(self.lists, "own-review-repos.txt"))
        code, out = run(*self.base)
        self.assertEqual(code, 2)
        self.assertIn("FAIL missing source", out)
        self.assertIn("own-review-repos.txt", out)
        self.assertFalse(os.path.exists(self.lock))

    def test_missing_script_refuses_and_writes_nothing(self):
        scripts = os.path.join(self.tmp, "scripts")
        os.makedirs(scripts)
        for name in inst.SCRIPT_FILES[:2]:
            shutil.copy(os.path.join(SCRIPTS, name), scripts)
        code, out = run(*self.base, "--scripts-from", scripts)
        self.assertEqual(code, 2)
        self.assertIn("sound_yes.py", out)
        self.assertFalse(os.path.exists(self.lock))

    def test_a_linked_list_is_refused(self):
        target = os.path.join(self.tmp, "elsewhere.txt")
        with open(target, "w") as f:
            f.write("not a list\n")
        link = os.path.join(self.lists, "merge-repos.txt")
        os.unlink(link)
        os.symlink(target, link)
        code, out = run(*self.base)
        self.assertEqual(code, 2)
        self.assertIn("link", out)
        self.assertFalse(os.path.exists(self.lock))

    def test_a_linked_lock_folder_is_refused(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, self.lock)
        code, out = run(*self.base)
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_dry_run_writes_nothing(self):
        code, out = run(*self.base, "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("would install", out)
        self.assertFalse(os.path.exists(self.lock))

    def test_real_run_without_root_is_refused(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        code, out = run("--lists-from", self.lists)
        self.assertEqual(code, 2)
        self.assertIn("needs root", out)

    def _repo(self):
        scripts = os.path.join(self.tmp, "repo", "scripts")
        os.makedirs(scripts)
        for name in inst.SCRIPT_FILES:
            shutil.copy(os.path.join(SCRIPTS, name), scripts)
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-C", scripts] + cmd, check=True, env=env, capture_output=True)
        return scripts

    def test_committed_scripts_pass_the_git_check_and_print_the_commit(self):
        scripts = self._repo()
        args = [a for a in self.base if a != "--no-git-check"] + ["--scripts-from", scripts]
        code, out = run(*args)
        self.assertEqual(code, 0, out)
        self.assertIn("scripts equal git HEAD", out)

    def test_an_uncommitted_edit_is_refused_before_anything_is_written(self):
        scripts = self._repo()
        with open(os.path.join(scripts, "lane_merge.py"), "a") as f:
            f.write("\n# edited after the commit\n")
        args = [a for a in self.base if a != "--no-git-check"] + ["--scripts-from", scripts]
        code, out = run(*args)
        self.assertEqual(code, 2)
        self.assertIn("lane_merge.py differs from the committed copy", out)
        self.assertFalse(os.path.exists(self.lock))

    def test_a_folder_that_is_not_a_checkout_is_refused_by_the_git_check(self):
        scripts = os.path.join(self.tmp, "plain")
        os.makedirs(scripts)
        for name in inst.SCRIPT_FILES:
            shutil.copy(os.path.join(SCRIPTS, name), scripts)
        args = [a for a in self.base if a != "--no-git-check"] + ["--scripts-from", scripts]
        code, out = run(*args)
        self.assertEqual(code, 2)
        self.assertIn("cannot compare", out)

    def test_the_installed_scripts_are_what_lane_merge_loads_beside_itself(self):
        # lane_merge.py loads merge_gate.py from its own folder and merge_gate.py loads sound_yes.py the same way.
        with open(os.path.join(SCRIPTS, "lane_merge.py")) as f:
            text = f.read()
        for name in ("merge_gate", "narrow_lock"):
            self.assertIn('_load_beside("%s")' % name, text)
            self.assertIn(name + ".py", inst.SCRIPT_FILES)
        with open(os.path.join(SCRIPTS, "merge_gate.py")) as f:
            self.assertIn('"sound_yes.py"', f.read())


if __name__ == "__main__":
    unittest.main()

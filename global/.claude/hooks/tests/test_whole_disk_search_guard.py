"""test_whole_disk_search_guard.py: tests for whole-disk-search-guard.py PreToolUse hook.

Prevents whole-disk searches that can cause memory starvation (find /, grep -r /, etc.).
Allows targeted searches under specific paths.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "whole-disk-search-guard.py"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="whole-disk-search-guard-"))
        cls.home = cls.tmp / "home"
        cls.home.mkdir(parents=True)

        cls.project = cls.tmp / "project"
        cls.project.mkdir(parents=True)

        cls.nested = cls.project / "src" / "deep"
        cls.nested.mkdir(parents=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_hook(self, command, cwd=None, home=None):
        payload = {"tool_name": "Bash", "tool_input": {"command": command}}
        if cwd is not None:
            payload["cwd"] = str(cwd)
        else:
            payload["cwd"] = str(self.project)
        full_env = {
            "HOME": str(home or self.home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=full_env)
        return r.returncode, r.stderr

    def refused(self, command, *needles, cwd=None):
        code, err = self.run_hook(command, cwd=cwd)
        self.assertEqual(code, 2, f"allowed, but should be refused: {command}\nstdout/stderr: {err}")
        self.assertTrue(err.startswith("BLOCKED:"), f"Expected BLOCKED prefix, got: {err}")
        for needle in needles:
            self.assertIn(needle, err)
        return err

    def allowed(self, command, cwd=None):
        code, err = self.run_hook(command, cwd=cwd)
        self.assertEqual((code, err), (0, ""), f"refused, but should be allowed: {command}\nstderr: {err}")


class WholeDiskSearchesRefused(Base):
    def test_find_root_refused(self):
        self.refused("find /", "whole-disk")

    def test_find_root_with_args_refused(self):
        self.refused("find / -name '*.txt'", "whole-disk")
        self.refused("find / -type f -size +100M", "whole-disk")

    def test_grep_recursive_root_refused(self):
        self.refused("grep -r 'pattern' /", "whole-disk")
        self.refused("grep -R 'pattern' /", "whole-disk")
        self.refused("rg 'pattern' /", "whole-disk")

    def test_find_home_refused(self):
        self.refused("find ~", "whole-disk")
        self.refused("find $HOME", "whole-disk")
        self.refused("find ${HOME}", "whole-disk")

    def test_grep_recursive_home_refused(self):
        self.refused("grep -r 'pattern' ~", "whole-disk")
        self.refused("grep -R 'pattern' $HOME", "whole-disk")
        self.refused("rg 'pattern' ~", "whole-disk")

    def test_find_all_mounts_refused(self):
        self.refused("find /mnt", "whole-disk")
        self.refused("find /media", "whole-disk")

    def test_grep_all_mounts_refused(self):
        self.refused("grep -r 'pattern' /mnt", "whole-disk")
        self.refused("rg 'pattern' /media", "whole-disk")


class TargetedSearchesAllowed(Base):
    def test_find_project_allowed(self):
        self.allowed("find . -name '*.py'")
        self.allowed("find ./src -type f")
        self.allowed("find /home/user/project -name '*.txt'")

    def test_grep_project_allowed(self):
        self.allowed("grep -r 'pattern' .")
        self.allowed("grep -R 'pattern' ./src")
        self.allowed("rg 'pattern' /home/user/project")

    def test_find_specific_path_allowed(self):
        self.allowed("find /home/user/project/src -name '*.py'")
        self.allowed("find /tmp/build -type f")

    def test_grep_specific_path_allowed(self):
        self.allowed("grep -r 'pattern' /home/user/project/src")
        self.allowed("rg 'pattern' /tmp/build")

    def test_non_recursive_grep_allowed(self):
        self.allowed("grep 'pattern' file.txt")
        self.allowed("grep 'pattern' /etc/passwd")

    def test_other_commands_allowed(self):
        self.allowed("ls /")
        self.allowed("ls ~")
        self.allowed("cat /etc/passwd")
        self.allowed("head -100 /var/log/syslog")


class EdgeCases(Base):
    def test_variable_paths_not_expanded_false_positive(self):
        # Variables that could expand to root but aren't literal root
        self.allowed("find $SOME_VAR -name '*.txt'")
        self.allowed("grep -r 'pattern' $VAR")

    def test_quoted_paths_not_triggering(self):
        # Quoted paths in echo, etc. should not trigger
        self.allowed("echo 'find / -name foo'")
        self.allowed("echo \"grep -r pattern ~\"")

    def test_subshell_not_triggering(self):
        self.allowed("echo $(find . -name '*.py')")


if __name__ == "__main__":
    unittest.main()

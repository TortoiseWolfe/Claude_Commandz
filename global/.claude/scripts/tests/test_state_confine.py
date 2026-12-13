"""state_confine.py and the scripts that use it (13 Dec 2026: the wall's sandbox rows for the daily state writers).

A script with a sandbox-bypass row may write only inside ~/.claude/state, so a path from its arguments, or from a file a session can edit, is checked first.
Everything runs against a made-up HOME; nothing touches a live lane or the real state folder."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import state_confine  # noqa: E402


class Confine(unittest.TestCase):
    def setUp(self):
        self.home = Path(fresh_dir(self)).resolve()
        self.state = self.home / ".claude" / "state"
        (self.state / "lanes" / "x").mkdir(parents=True)
        self.old = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old

    def test_a_file_inside_the_state_folder_is_confined_even_when_it_does_not_exist_yet(self):
        self.assertTrue(state_confine.confined(self.state / "lanes" / "x" / "report.md"))
        self.assertTrue(state_confine.confined("~/.claude/state/lanes/x/new.md"))

    def test_a_file_outside_it_is_not(self):
        for p in (self.home / "report.md", self.home / ".claude" / "scripts" / "x.py", self.home / ".claude" / "state-other" / "x", "/etc/passwd", "", None):
            self.assertFalse(state_confine.confined(p), str(p))

    def test_dot_dot_cannot_climb_out(self):
        self.assertFalse(state_confine.confined(self.state / "lanes" / ".." / ".." / "report.md"))

    def test_a_link_inside_the_state_folder_that_points_out_is_refused(self):
        outside = self.home / "elsewhere"
        outside.mkdir()
        (outside / "r.md").write_text("x")
        os.symlink(outside / "r.md", self.state / "lanes" / "x" / "link.md")
        os.symlink(outside, self.state / "lanes" / "dir")
        self.assertFalse(state_confine.confined(self.state / "lanes" / "x" / "link.md"))
        self.assertFalse(state_confine.confined(self.state / "lanes" / "dir" / "new.md"))   # the folder holding it is the link

    def test_require_says_why_on_stderr(self):
        import io
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertFalse(state_confine.require(self.home / "x.md", "tool"))
            self.assertTrue(state_confine.require(self.state / "x.md", "tool"))
        self.assertEqual(err.getvalue(), "tool: %s is outside ~/.claude/state; this script writes only there\n" % (self.home / "x.md"))


class TheScripts(unittest.TestCase):
    def setUp(self):
        self.home = Path(fresh_dir(self)).resolve()
        (self.home / ".claude" / "state" / "lanes").mkdir(parents=True)
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "REPORT_LINE_NOW": "9:05 AM"}

    def run_py(self, script, *args):
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / script), *args], capture_output=True, text=True, env=self.env, timeout=60)

    def test_report_line_set_refuses_a_path_outside_the_state_folder_and_writes_nothing(self):
        out = self.home / "outside.md"
        r = self.run_py("report_line.py", "set", str(out), "--state", "WORKING", "--text", "x")
        self.assertEqual(r.returncode, 2)
        self.assertIn("is outside ~/.claude/state", r.stderr)
        self.assertFalse(out.exists())

    def test_report_line_set_through_a_link_that_points_out_is_refused(self):
        target = self.home / "elsewhere"
        target.mkdir()
        os.symlink(target, self.home / ".claude" / "state" / "lanes" / "linked")
        r = self.run_py("report_line.py", "set", str(self.home / ".claude" / "state" / "lanes" / "linked" / "report.md"), "--state", "WORKING", "--text", "x")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(list(target.iterdir()), [])

    def test_report_line_set_inside_the_state_folder_still_writes(self):
        f = self.home / ".claude" / "state" / "lanes" / "report.md"
        r = self.run_py("report_line.py", "set", str(f), "--state", "WORKING", "--text", "x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(f.read_text(), "WORKING 9:05 AM | x\n")

    def test_report_line_check_is_a_read_and_has_no_such_limit(self):
        f = self.home / "elsewhere.md"
        f.write_text("WORKING 9:05 AM | x\n")
        self.assertNotIn("outside ~/.claude/state", self.run_py("report_line.py", "check", str(f)).stderr)

    def test_lane_note_refuses_a_report_that_the_index_points_outside_the_state_folder(self):
        outside = self.home / "outside-report.md"
        outside.write_text("DONE\n")
        row = "\t".join(["2026-12-13", "evil", "/x", "sonnet", "subscription", "-", str(outside), "-", "0", "high", "off", "100", "-", "-", "-"])
        (self.home / ".claude" / "state" / "lanes" / "index.tsv").write_text(row + "\n")
        r = self.run_py("lane_note.py", "evil", "should not land")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(outside.read_text(), "DONE\n")


if __name__ == "__main__":
    unittest.main()

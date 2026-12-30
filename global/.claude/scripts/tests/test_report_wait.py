"""report_wait.py: the hub's one wait on a lane's report. It wakes on any change to line 1, and finds its item anywhere on that line.

Every report here is invented text in a throwaway folder."""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402

TOOL = str(SCRIPTS / "report_wait.py")
# the word the hub waits for sits in the middle of the line, as it did on 28 Dec
LATER = "WORKING 9:05 AM | card 7 | the pull request is open and needs a merge\n"


class ReportWait(unittest.TestCase):
    def setUp(self):
        self.home = Path(fresh_dir(self))
        self.lane = self.home / ".claude" / "state" / "lanes" / "2026-12-28-demo"
        self.lane.mkdir(parents=True)
        self.report = self.lane / "report.md"
        self.report.write_text("WORKING 8:00 AM | building\n\nbody\n")

    def start(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        p = subprocess.Popen([sys.executable, TOOL, *args, "--every", "0.05"], env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, p)
        return p

    @staticmethod
    def stop(p):
        if p.poll() is None:
            p.kill()
        p.communicate()

    def watching(self, *args):
        """A wait that has taken its first look, so a write after this is a change."""
        p = self.start(*args)
        self.assertIn("watching", p.stderr.readline())
        return p

    def finish(self, p):
        out, _ = p.communicate(timeout=30)
        return p.returncode, out.strip()

    def test_item_later_in_a_changed_line_wakes_the_wait(self):
        p = self.watching(str(self.report), "--item", "pull request is open")
        self.report.write_text(LATER + "\nbody\n")
        code, out = self.finish(p)
        self.assertEqual(code, 0)
        self.assertEqual(out, "CHANGED %s | %s" % (self.report, LATER.strip()))

    def test_item_already_in_the_middle_of_line_one_returns_at_once(self):
        self.report.write_text(LATER)
        code, out = self.finish(self.start(str(self.report), "--item", "PULL REQUEST is open"))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("FOUND "), out)

    def test_a_change_without_the_item_still_wakes(self):
        p = self.watching(str(self.report), "--item", "pull request")
        self.report.write_text("BLOCKED 9:00 AM | a guard refused\n")
        code, out = self.finish(p)
        self.assertEqual(code, 0)
        self.assertIn("BLOCKED 9:00 AM", out)

    def test_item_below_line_one_is_not_found_and_body_edits_do_not_wake(self):
        self.report.write_text("WORKING 8:00 AM | building\npull request\n")
        p = self.watching(str(self.report), "--item", "pull request", "--timeout", "0.02")
        self.report.write_text("WORKING 8:00 AM | building\nmore notes, pull request\n")
        code, out = self.finish(p)
        self.assertEqual((code, out), (1, "NO CHANGE after 0.02 min"))

    def test_an_emptied_report_is_not_news(self):
        p = self.watching(str(self.report), "--timeout", "0.02")
        self.report.write_text("")
        time.sleep(0.3)
        self.report.write_text("WORKING 8:00 AM | building\n")
        code, out = self.finish(p)
        self.assertEqual(code, 1, out)

    def test_a_report_written_after_the_wait_started_wakes_it(self):
        self.report.unlink()
        p = self.watching(str(self.lane))
        self.report.write_text("DONE 9:10 AM | finished\n")
        code, out = self.finish(p)
        self.assertEqual(code, 0)
        self.assertIn("DONE 9:10 AM", out)

    def test_a_lane_is_named_by_its_folder_and_any_of_several_wakes(self):
        other = self.lane.parent / "2026-12-28-other"
        other.mkdir()
        (other / "report.md").write_text("WORKING\n")
        p = self.watching("2026-12-28-demo", "2026-12-28-other")
        (other / "report.md").write_text("QUEUE EMPTY\n")
        code, out = self.finish(p)
        self.assertEqual(code, 0)
        self.assertEqual(out, "CHANGED %s | QUEUE EMPTY" % (other / "report.md"))

    def test_control_characters_are_not_passed_on(self):
        p = self.watching(str(self.report))
        self.report.write_text("DONE \x1b[2J here\n")
        _, out = self.finish(p)
        self.assertNotIn("\x1b", out)

    def test_a_mistyped_lane_is_an_error_not_a_long_wait(self):
        code, out = self.finish(self.start("no-such-lane"))
        self.assertEqual((code, out), (2, ""))


if __name__ == "__main__":
    unittest.main()

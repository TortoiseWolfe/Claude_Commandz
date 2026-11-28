"""lane_note.py adds one stamped line to a lane's report.md (29 Oct 2026 token study: 614 date-only calls, each a turn spent on a clock).

Everything runs against a fake HOME that holds index.tsv and the lane folders; nothing touches a live lane."""

import os
import re
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402
import lane_note  # noqa: E402

STAMP = re.compile(r"^\d{1,2}:\d{2} (AM|PM): ")


class LaneNote(unittest.TestCase):
    def setUp(self):
        self.home = Path(fresh_dir(self))
        self.lanes = self.home / ".claude" / "state" / "lanes"
        self.lanes.mkdir(parents=True)
        self.rows = []

    def lane(self, name, report: "str | None" = "DONE items 1\n", folder_name=None, index_report=True):
        folder = self.lanes / (folder_name or f"2026-11-28-{name}")
        folder.mkdir(exist_ok=True)
        if report is not None:
            (folder / "report.md").write_text(report)
        rep = str(folder / "report.md") if index_report else "-"
        self.rows.append("\t".join(["2026-11-28", name, "/x", "sonnet", "subscription", str(folder / "prompt.md"), rep, "-", "0", "high", "off", "100", "-", "-", "-"]))
        (self.lanes / "index.tsv").write_text("\n".join(self.rows) + "\n")
        return folder

    def run_note(self, *args):
        env = {"HOME": str(self.home), "PATH": os.environ["PATH"]}
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "lane_note.py"), *args], capture_output=True, text=True, env=env, timeout=60)

    def test_appends_a_stamped_line_at_the_end(self):
        f = self.lane("alpha", report="DONE items 1\n\n## Proof\n- item 1: link\n")
        before = datetime.now()
        r = self.run_note("alpha", "tests are green")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (f / "report.md").read_text().splitlines()
        self.assertEqual(lines[:4], ["DONE items 1", "", "## Proof", "- item 1: link"])
        self.assertRegex(lines[-1], STAMP)
        self.assertTrue(lines[-1].endswith(": tests are green"))
        # the stamp is the clock of the call, in 12-hour form without a leading zero
        want = {before.strftime("%-I:%M %p"), datetime.now().strftime("%-I:%M %p")}
        self.assertIn(lines[-1].split(": ", 1)[0], want)

    def test_line_one_is_never_changed(self):
        f = self.lane("alpha", report="BLOCKED who or what\nmore\n")
        self.run_note("alpha", "one")
        self.run_note("alpha", "two", "--section", "Status")
        self.assertEqual((f / "report.md").read_text().splitlines()[0], "BLOCKED who or what")

    def test_a_file_without_a_final_newline_still_gets_its_own_line(self):
        f = self.lane("alpha", report="DONE\nlast line without newline")
        self.run_note("alpha", "next")
        lines = (f / "report.md").read_text().splitlines()
        self.assertEqual(lines[1], "last line without newline")
        self.assertRegex(lines[2], STAMP)

    def test_no_stamp_leaves_the_time_off(self):
        f = self.lane("alpha")
        self.run_note("alpha", "plain words", "--no-stamp")
        self.assertEqual((f / "report.md").read_text().splitlines()[-1], "plain words")

    def test_a_note_with_line_breaks_stays_one_line(self):
        f = self.lane("alpha")
        self.run_note("alpha", "first\nsecond   third")
        last = (f / "report.md").read_text().splitlines()[-1]
        self.assertTrue(last.endswith(": first second third"))

    def test_section_note_goes_at_the_end_of_that_section(self):
        f = self.lane("alpha", report="DONE\n\n## Proof\n- a\n- b\n\n## Needs Jonathan\n- c\n")
        r = self.run_note("alpha", "added", "--section", "Proof")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (f / "report.md").read_text().splitlines()
        i = lines.index("## Proof")
        self.assertEqual(lines[i + 1:i + 3], ["- a", "- b"])
        self.assertRegex(lines[i + 3], STAMP)
        self.assertEqual(lines[i + 4], "")
        self.assertEqual(lines[i + 5:], ["## Needs Jonathan", "- c"])

    def test_missing_section_is_made_at_the_end(self):
        f = self.lane("alpha", report="DONE\nbody\n")
        self.run_note("alpha", "first note", "--section", "Ideas to track")
        lines = (f / "report.md").read_text().splitlines()
        self.assertEqual(lines[:2], ["DONE", "body"])
        self.assertEqual(lines[2:4], ["", "## Ideas to track"])
        self.assertRegex(lines[-1], STAMP)

    def test_empty_section_gets_the_note(self):
        f = self.lane("alpha", report="DONE\n\n## Empty\n\n## Next\n- x\n")
        self.run_note("alpha", "hello", "--section", "Empty")
        lines = (f / "report.md").read_text().splitlines()
        i = lines.index("## Empty")
        self.assertRegex(lines[i + 1], STAMP)
        self.assertIn("## Next", lines)

    def test_unknown_lane_exits_1_and_writes_nothing(self):
        f = self.lane("alpha")
        r = self.run_note("nope", "x")
        self.assertEqual(r.returncode, 1)
        self.assertEqual((f / "report.md").read_text(), "DONE items 1\n")

    def test_lane_row_with_a_gone_folder_exits_1(self):
        f = self.lane("alpha")
        (f / "report.md").unlink()
        f.rmdir()
        r = self.run_note("alpha", "x")
        self.assertEqual(r.returncode, 1)

    def test_no_report_yet_is_refused_so_a_note_cannot_become_line_1(self):
        f = self.lane("alpha", report=None)
        r = self.run_note("alpha", "x")
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 1", r.stderr)
        self.assertFalse((f / "report.md").exists())

    def test_the_newest_row_wins_and_its_report_path_is_used(self):
        old = self.lane("alpha", folder_name="2026-11-01-alpha")
        new = self.lane("alpha", folder_name="2026-11-28-alpha")
        self.run_note("alpha", "here")
        self.assertEqual((old / "report.md").read_text(), "DONE items 1\n")
        self.assertIn("here", (new / "report.md").read_text())

    def test_folder_found_by_name_when_the_row_has_no_report_path(self):
        f = self.lane("alpha", index_report=False)
        r = self.run_note("alpha", "found")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("found", (f / "report.md").read_text())

    def test_stamp_only_prints_the_time_and_changes_nothing(self):
        f = self.lane("alpha")
        r = self.run_note("--stamp-only")
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout.strip(), r"^\d{1,2}:\d{2} (AM|PM)$")
        self.assertEqual((f / "report.md").read_text(), "DONE items 1\n")

    def test_missing_text_is_a_usage_error(self):
        self.lane("alpha")
        self.assertEqual(self.run_note("alpha").returncode, 2)
        self.assertEqual(self.run_note("alpha", "  ").returncode, 2)
        self.assertEqual(self.run_note("alpha", "x", "--section", " ").returncode, 2)

    def test_stamp_matches_the_date_command(self):
        now = datetime(2026, 11, 28, 8, 5)
        self.assertEqual(lane_note.stamp(now), "8:05 AM")
        self.assertEqual(lane_note.stamp(datetime(2026, 11, 28, 0, 7)), "12:07 AM")
        self.assertEqual(lane_note.stamp(datetime(2026, 11, 28, 13, 30)), "1:30 PM")


if __name__ == "__main__":
    unittest.main()

"""lane_prompt.py repath: every mention of the old lane folder in a copied prompt becomes the new folder (token study item 6)."""

import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402
import lane_prompt  # noqa: E402

OLD = "/h/.claude/state/lanes/2026-11-27-foo"
NEW = "/h/.claude/state/lanes/2026-11-28-foo"


class Repath(unittest.TestCase):
    def test_every_exact_mention_is_replaced_and_counted(self):
        text = f"report: {OLD}/report.md\nhand-off: {OLD}/handoff.md\nend {OLD}."
        out, n = lane_prompt.repath(text, OLD, NEW)
        self.assertEqual(n, 3)
        self.assertEqual(out, text.replace(OLD, NEW))

    def test_a_longer_folder_name_is_left_alone(self):
        text = f"{OLD}-2/report.md and {OLD}_x and {OLD}/report.md"
        out, n = lane_prompt.repath(text, OLD, NEW)
        self.assertEqual(n, 1)
        self.assertEqual(out, f"{OLD}-2/report.md and {OLD}_x and {NEW}/report.md")

    def test_a_trailing_slash_and_the_same_folder_are_harmless(self):
        text = f"see {OLD}/x"
        self.assertEqual(lane_prompt.repath(text, OLD + "/", NEW + "/"), (f"see {NEW}/x", 1))
        self.assertEqual(lane_prompt.repath(text, OLD, OLD), (text, 0))
        self.assertEqual(lane_prompt.repath(text, "", NEW), (text, 0))

    def test_regex_characters_in_the_folder_are_literal(self):
        old = "/h/lanes/2026-11-27-a.b+c"
        out, n = lane_prompt.repath(f"{old}/r and /h/lanes/2026-11-27-aXb+c/r", old, NEW)
        self.assertEqual(n, 1)
        self.assertIn("/h/lanes/2026-11-27-aXb+c/r", out)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "lane_prompt.py"), *args], capture_output=True, text=True, timeout=60)

    def test_cli_rewrites_the_file_and_prints_the_count(self):
        d = Path(fresh_dir(self))
        f = d / "p.md"
        f.write_text(f"a {OLD}/r b {OLD}/h\n")
        r = self.run_cli("repath", str(f), OLD, NEW)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "2"))
        self.assertEqual(f.read_text(), f"a {NEW}/r b {NEW}/h\n")

    def test_cli_count_writes_nothing(self):
        d = Path(fresh_dir(self))
        f = d / "p.md"
        f.write_text(f"a {OLD}/r\n")
        r = self.run_cli("repath", str(f), OLD, NEW, "--count")
        self.assertEqual(r.stdout.strip(), "1")
        self.assertEqual(f.read_text(), f"a {OLD}/r\n")

    def test_cli_missing_file_exits_2(self):
        r = self.run_cli("repath", "/nonexistent/p.md", OLD, NEW)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()

"""lane_tier.py taskmatch: the tier guard looks at task text only (29 Oct 2026 token study item 8: 63 false refusals in 34 sessions)."""

import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402
import lane_tier  # noqa: E402

RE = "data/sites/|site-model|band-wagon/stage|turnaround"


class TaskMatch(unittest.TestCase):
    def hit(self, text):
        return lane_tier.first_match(text, RE)

    def test_a_task_line_matches_and_reports_its_line_number(self):
        self.assertEqual(self.hit("Intro.\n\nFit the photos in data/sites/x today.\n"), "3: Fit the photos in data/sites/x today.")

    def test_fenced_blocks_are_skipped_whatever_the_fence(self):
        self.assertIsNone(self.hit("Do the lint.\n```\nsite-model\n```\nDone.\n"))
        self.assertIsNone(self.hit("Do the lint.\n~~~sh\nsite-model\n~~~\n"))
        self.assertIsNone(self.hit("  ```bash\n  grep turnaround\n  ```\n"))

    def test_text_after_a_closed_fence_counts_again(self):
        self.assertEqual(self.hit("```\nsite-model\n```\nNow the site-model.\n"), "4: Now the site-model.")

    def test_quoted_lines_are_skipped(self):
        self.assertIsNone(self.hit("> site-model rules\n   > turnaround rules\n"))

    def test_text_in_double_quotes_is_skipped_straight_and_curly(self):
        self.assertIsNone(self.hit('The guard greps for "site-model" in the file.\n'))
        self.assertIsNone(self.hit("The guard greps for “site-model” in the file.\n"))

    def test_a_task_word_outside_the_quotes_on_the_same_line_still_matches(self):
        self.assertEqual(self.hit('Say "hello" then fit data/sites/a.\n'), '1: Say "hello" then fit data/sites/a.')

    def test_an_unclosed_quote_does_not_hide_the_line(self):
        self.assertEqual(self.hit('He said "unclosed and then site-model work.\n'), '1: He said "unclosed and then site-model work.')

    def test_no_match_in_plain_text(self):
        self.assertIsNone(self.hit("Fix the header component.\n"))
        self.assertIsNone(self.hit(""))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", str(SCRIPTS / "lane_tier.py"), *args], capture_output=True, text=True, timeout=60)

    def test_cli_exit_codes(self):
        d = Path(fresh_dir(self))
        f = d / "p.md"
        f.write_text("Work on the site-model.\n")
        r = self.run_cli("taskmatch", str(f), RE)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "1: Work on the site-model."))
        f.write_text("Fix lint.\n")
        self.assertEqual(self.run_cli("taskmatch", str(f), RE).returncode, 1)
        self.assertEqual(self.run_cli("taskmatch", str(d / "missing.md"), RE).returncode, 2)
        self.assertEqual(self.run_cli("taskmatch", str(f), "(").returncode, 2)
        self.assertEqual(self.run_cli().returncode, 2)


if __name__ == "__main__":
    unittest.main()

"""muse_poll_record.sh inbox-self (13 Dec 2026): the same as HUB_INBOX_SELF=1 muse_poll_record.sh inbox, as one subcommand, because a variable in front of a command
stops it matching the wall's sandbox row. Made-up state folder only."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402

TOOL = str(SCRIPTS / "muse_poll_record.sh")


class InboxSelf(unittest.TestCase):
    def setUp(self):
        self.state = Path(fresh_dir(self))
        self.env = {"HOME": str(self.state), "PATH": os.environ["PATH"], "MUSE_STATE": str(self.state)}

    def run_tool(self, *args, env=None):
        return subprocess.run(["bash", TOOL, *args], capture_output=True, text=True, env=env or self.env, timeout=60)

    def test_inbox_self_stores_the_line_and_its_sum_like_the_variable_form(self):
        r = self.run_tool("inbox-self", "Job: made-up self line")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("made-up self line", (self.state / "hub-inbox.md").read_text())
        self.assertTrue((self.state / "hub-inbox-self.sums").read_text().strip())

    def test_the_plain_inbox_form_writes_no_sum(self):
        r = self.run_tool("inbox", "Job: made-up lane line")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("made-up lane line", (self.state / "hub-inbox.md").read_text())
        self.assertFalse((self.state / "hub-inbox-self.sums").exists())

    def test_inbox_self_needs_a_line(self):
        self.assertNotEqual(self.run_tool("inbox-self").returncode, 0)


if __name__ == "__main__":
    unittest.main()

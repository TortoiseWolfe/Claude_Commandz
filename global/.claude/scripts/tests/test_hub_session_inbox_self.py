"""The hub-session instructions queue the hub's own lines with `muse_poll_record.sh inbox-self` (15 Dec 2026).

lane_watch.sh's notes_check skips a hub-inbox.md line only when it was written as inbox-self (the line's cksum goes in hub-inbox-self.sums). A hub session
that follows prep.md, handoff.md or the agent-notes skill and runs plain `inbox` wakes its own watcher one turn later. The pollers' and lanes' calls stay
plain `inbox`, because those lines are meant to wake the hub (tests/test_lane_watch_wakes.sh runs the pair through the real writer and the real watcher).
"""
import re
import unittest
from pathlib import Path

CLAUDE = Path(__file__).resolve().parents[2]
HUB_SESSION_DOCS = {
    "prep.md": CLAUDE / "commands" / "prep.md",
    "handoff.md": CLAUDE / "commands" / "handoff.md",
    "agent-notes SKILL.md": CLAUDE / "skills" / "agent-notes" / "SKILL.md",
}
# the writer, then the subcommand word: `muse_poll_record.sh inbox`, `muse_poll_record.sh inbox-self`, with or without backticks or a path in front
CALL = re.compile(r"muse_poll_record\.sh`?\s+(inbox-self|inbox)\b")


class HubSessionDocs(unittest.TestCase):
    def calls(self, name):
        return CALL.findall(HUB_SESSION_DOCS[name].read_text())

    def test_every_hub_session_doc_still_queues_a_line(self):
        for name in HUB_SESSION_DOCS:
            with self.subTest(doc=name):
                self.assertTrue(self.calls(name), f"{name} no longer names a muse_poll_record.sh inbox call")

    def test_no_hub_session_doc_tells_the_hub_to_run_plain_inbox(self):
        for name in HUB_SESSION_DOCS:
            with self.subTest(doc=name):
                self.assertNotIn("inbox", self.calls(name), f"{name} tells the hub session to run plain `inbox`, which wakes its own watcher")

    def test_the_job_lines_are_inbox_self(self):
        for name in ("prep.md", "handoff.md"):
            text = HUB_SESSION_DOCS[name].read_text()
            with self.subTest(doc=name):
                self.assertRegex(text, r"muse_poll_record\.sh`?\s+inbox-self\b")

    def test_the_agent_notes_skill_says_why_and_keeps_plain_inbox_for_lanes(self):
        text = HUB_SESSION_DOCS["agent-notes SKILL.md"].read_text()
        self.assertIn("a lane or a poller writing to the hub uses plain `inbox`", text)


if __name__ == "__main__":
    unittest.main()

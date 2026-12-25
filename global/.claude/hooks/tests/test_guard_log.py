import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import guard_log  # noqa: E402


class GuardLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.copy()
        os.environ["GUARD_REFUSALS_LOG"] = str(Path(self.tmp.name) / "state/guard-refusals.jsonl")
        os.environ["AFA_LANE_FOLDER"] = str(Path(self.tmp.name) / "lanes/lane-a")
        os.environ["REDACT_VIEW_REPOS"] = str(Path(self.tmp.name) / "repos")
        os.environ["KNOWN_SECRETS_DIR"] = str(Path(self.tmp.name) / "secrets")
        os.environ["REDACT_VIEW_IGNORE"] = str(Path(self.tmp.name) / "ignore.txt")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        self.tmp.cleanup()

    def rows(self):
        return [json.loads(line) for line in Path(os.environ["GUARD_REFUSALS_LOG"]).read_text().splitlines()]

    def test_records_redacted_limited_rows_and_private_permissions(self):
        command = "python3 tool.py --token sentinel " + ("x" * 2500)
        guard_log.record("secret-guard", "G", "Bash", command, "/work", "session-a")
        row = self.rows()[0]
        self.assertIn("--token <redacted:8>", row["command"])
        self.assertLessEqual(len(row["command"]), 2000)
        self.assertEqual(row["lane"], "lane-a")
        self.assertEqual(row["session_id"], "session-a")
        self.assertEqual(stat.S_IMODE(Path(os.environ["GUARD_REFUSALS_LOG"]).stat().st_mode), 0o600)

    def test_no_ai_wall_row_has_no_command_or_folder(self):
        guard_log.record("no-ai-wall", 4, "Bash", "private command", "/private/folder", "session-b")
        row = self.rows()[0]
        self.assertEqual(row["rule"], 4)
        self.assertNotIn("command", row)
        self.assertNotIn("cwd", row)

    def test_mark_appends_redacted_false_alarm_event(self):
        refusal_id = guard_log.record("docker-first-guard", "npm", "Bash", "npm run dev", "/work", "session-c")
        self.assertEqual(guard_log.mark_last_false_alarm("used API_TOKEN=sentinel", "step"), refusal_id)
        rows = self.rows()
        self.assertEqual(rows[1]["event"], "mark")
        self.assertEqual(rows[1]["refusal_id"], refusal_id)
        self.assertEqual(rows[1]["cost"], "step")
        self.assertNotIn("sentinel", rows[1]["what"])

    def test_backfill_source_key_is_idempotent(self):
        for _ in range(2):
            guard_log.record("no-ai-wall", 3, "Read", None, None, None, source_key="legacy-row-1", timestamp="2026-12-04T00:00:00Z")
        self.assertEqual(len(self.rows()), 1)

    def test_a_failed_known_secret_pass_fails_closed(self):
        class Broken:
            @staticmethod
            def scrub(text):
                return text

            @staticmethod
            def known_needles(*_args):
                raise RuntimeError("secrets folder unreadable")

        original = guard_log._redact_view
        guard_log._redact_view = lambda: Broken
        self.addCleanup(setattr, guard_log, "_redact_view", original)
        self.assertEqual(guard_log.redact("some command text"), "<redaction-unavailable>")

    def test_the_known_secret_walk_runs_once_per_process(self):
        walks = []

        class View:
            def scrub(self, text):
                return text

            def known_needles(self, repos, secrets_dir, ignore):
                walks.append(repos)
                return []

            def mask_known(self, text, needles):
                return text

        with mock.patch.object(guard_log, "_redact_view", return_value=View()):
            self.assertEqual(["one", "two"], [guard_log.redact("one"), guard_log.redact("two")])
        self.assertEqual(1, len(walks))

    def test_record_never_raises_on_unwritable_log(self):
        os.environ["GUARD_REFUSALS_LOG"] = self.tmp.name
        self.assertIsNone(guard_log.record("x", "x", "Bash", "x", "/tmp", "s"))


if __name__ == "__main__":
    unittest.main()

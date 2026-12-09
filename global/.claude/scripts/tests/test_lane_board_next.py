"""Tests for lane_board_next.py: made-up reports and a made-up home only."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import lane_board_next as n  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_labelled_line_wins_and_names_who(self):
        r = n.parse("BLOCKED | guard refused it\n\nNext: have the hub review the local commit.\n")
        self.assertEqual(r["who"], "the hub")
        self.assertIn("review the local commit", r["next"])

    def test_actor_sentence_without_a_label(self):
        r = n.parse("BLOCKED | x\nThe work stopped. Jonathan must provide the staging address.\n")
        self.assertEqual(r["who"], "Jonathan")
        self.assertIn("staging address", r["next"])

    def test_muse_is_shown_as_hatch(self):
        r = n.parse("BLOCKED | x\nNext: ask Muse to click the dashboard button.\n")
        self.assertEqual(r["who"], "Hatch")

    def test_retry_time_for_a_usage_limit(self):
        r = n.parse("BLOCKED | usage limit hit\nThe engine says try again at 9:00 AM.\n")
        self.assertEqual(r["next"], "Try again at 9:00 AM (the usage limit)")
        self.assertEqual(r["who"], "unknown")
        self.assertEqual(r["cause"], "An engine is out of usage or a model is missing")

    def test_unknown_when_the_report_says_nothing(self):
        r = n.parse("BLOCKED | permission denied\nNothing else here.\n")
        self.assertTrue(r["next"].startswith("unknown"))
        self.assertEqual(r["who"], "unknown")
        self.assertEqual(r["cause"], "A guard or permission refused it")

    def test_a_name_inside_a_quoted_refusal_is_not_an_instruction(self):
        r = n.parse('BLOCKED | x\nThe hook said “ask the hub to run it” and stopped.\n')
        self.assertTrue(r["next"].startswith("unknown"))

    def test_link_is_the_first_github_address_only(self):
        r = n.parse("BLOCKED | x\nSee https://vendor.example/upgrade then https://github.com/Own/Repo/pull/85.\n")
        self.assertEqual(r["link"], "https://github.com/Own/Repo/pull/85")
        self.assertEqual(n.parse("BLOCKED | x\nno link\n")["link"], "")

    def test_next_is_cut_to_a_short_length(self):
        r = n.parse("BLOCKED | x\nNext: " + "word " * 100 + "\n")
        self.assertLessEqual(len(r["next"]), n.NEXT_MAX)

    def test_headings_are_not_actions(self):
        r = n.parse("BLOCKED | x\n## Needs Jonathan: nothing\n")
        self.assertEqual(r["who"], "unknown")


class HomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        lanes = self.home / ".claude/state/lanes"
        lanes.mkdir(parents=True)
        self.report = lanes / "a-report.md"
        self.report.write_text("BLOCKED | x\nNext: Jonathan approves the interactive session. https://github.com/O/R/pull/5\n")
        (lanes / "index.tsv").write_text("t\tlane-a\tc\td\te\tf\t%s\n" % self.report)
        self.model = {"lanes": [
            {"name": "lane-a", "report_line1": "BLOCKED | x", "report_time": 1000.0},
            {"name": "lane-b", "report_line1": "DONE | y", "report_time": 1000.0},
            {"name": "lane-c", "report_line1": "", "group": "failed", "report_time": 1000.0},
        ]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather_covers_only_blocked_or_failed_lanes(self):
        out = n.gather(self.model, self.home)
        self.assertEqual(sorted(out), ["lane-a", "lane-c"])
        self.assertEqual(out["lane-a"]["who"], "Jonathan")
        self.assertEqual(out["lane-a"]["link"], "https://github.com/O/R/pull/5")

    def test_write_makes_next_json(self):
        mp = self.home / "model.json"
        mp.write_text(json.dumps(self.model))
        op = self.home / "web" / "next.json"
        self.assertEqual(n.write(mp, op, self.home), 2)
        data = json.loads(op.read_text())
        self.assertIn("lane-a", data["lanes"])
        self.assertEqual(op.stat().st_mode & 0o777, 0o644)

    def test_listing_is_oldest_first_and_honours_days(self):
        self.model["lanes"][2]["report_time"] = 1000.0 + 86400 * 4
        rows = n.listing(self.model, self.home, now=1000.0 + 86400 * 5)
        self.assertEqual([r[1] for r in rows], ["lane-a", "lane-c"])
        rows = n.listing(self.model, self.home, days=2, now=1000.0 + 86400 * 5)
        self.assertEqual([r[1] for r in rows], ["lane-c"])
        line = n.format_row(*rows[0])
        self.assertIn("lane-c", line)
        self.assertIn("link: none in the report", line)

    def test_missing_index_gives_no_reports_and_no_crash(self):
        out = n.gather(self.model, self.home / "nowhere")
        self.assertTrue(out["lane-a"]["next"].startswith("unknown"))

    def test_every_lane_gets_one_blocker_group(self):
        out = n.gather(self.model, self.home)
        self.assertEqual(out["lane-a"]["blocker"], "Waiting on a person")
        self.assertEqual(out["lane-c"]["blocker"], "The report does not say")

    def test_cause_decides_before_who(self):
        self.assertEqual(n.blocker_of({"cause": "A guard or permission refused it", "who": "the hub", "next": ""}), n.BLOCKERS[0])
        self.assertEqual(n.blocker_of({"cause": "An engine is out of usage or a model is missing", "who": "unknown", "next": ""}), n.BLOCKERS[1])
        self.assertEqual(n.blocker_of({"cause": "Other", "who": "unknown", "next": "wait for pull request 85 to merge"}), n.BLOCKERS[3])

    def test_a_hand_reading_wins_only_for_the_report_it_was_read_from(self):
        mp = self.home / "model.json"
        mp.write_text(json.dumps(self.model))
        entry = n.set_override(self.model, self.home, "lane-c", {"next": "Have the hub review the commit.", "who": "the hub",
                                                                  "blocker": "Waiting on a person"})
        self.assertEqual(entry["as_of"], 1000.0)
        got = n.gather(self.model, self.home)["lane-c"]
        self.assertEqual((got["next"], got["who"], got["blocker"], got["by_hand"]), ("Have the hub review the commit.", "the hub", "Waiting on a person", True))
        self.model["lanes"][2]["report_time"] = 5000.0  # a newer report: the patterns read it again
        got = n.gather(self.model, self.home)["lane-c"]
        self.assertTrue(got["next"].startswith("unknown"))
        self.assertNotIn("by_hand", got)

    def test_ended_marks_a_relaunched_dead_try_for_the_report_it_was_set_on(self):
        n.set_override(self.model, self.home, "lane-c", {"ended": "relaunched as lane-c-2, which finished"})
        self.assertEqual(n.gather(self.model, self.home)["lane-c"]["ended"], "relaunched as lane-c-2, which finished")
        self.model["lanes"][2]["report_time"] = 5000.0  # a newer report: the mark is gone
        self.assertNotIn("ended", n.gather(self.model, self.home)["lane-c"])

    def test_an_unknown_lane_cannot_be_set(self):
        self.assertIsNone(n.set_override(self.model, self.home, "nope", {"next": "x"}))

    def test_set_command_refuses_a_made_up_group(self):
        (self.home / ".claude/state/lane-board").mkdir(parents=True)
        (self.home / ".claude/state/lane-board/model.json").write_text(json.dumps(self.model))
        import os
        os.environ["LANE_BOARD_HOME"] = str(self.home)
        self.addCleanup(os.environ.pop, "LANE_BOARD_HOME", None)
        self.assertEqual(n.main(["set", "lane-c", "--next", "x", "--blocker", "Bogus"]), 2)
        self.assertEqual(n.main(["set", "lane-c", "--next", "x", "--who", "Greg", "--blocker", "Waiting on a person"]), 0)


if __name__ == "__main__":
    unittest.main()

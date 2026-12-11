"""Who gets the work: engine_share() reads lane rows and the engine-blocks file, made-up data only, no network."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board  # noqa: E402

NOW = 1_800_000_000.0
DAY = 86400


def lane(engine, model="unknown", age_days=1, group="idle"):
    return {"engine": engine, "model": model, "group": group, "report_time": NOW - age_days * DAY}


class EngineShareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.blocks = Path(tmp.name) / "engine-blocks.json"

    def share(self, lanes):
        return lane_board.engine_share(lanes, NOW, self.blocks)

    def row(self, result, key):
        return next(r for r in result["rows"] if r["key"] == key)

    def test_share_is_each_engines_part_of_the_lanes_in_the_last_seven_days(self):
        result = self.share([lane("claude", "claude-sonnet-5", group="working"), lane("claude", "claude-opus-5"),
                             lane("agy"), lane("agy"), lane("claude", "claude-haiku-5", age_days=20)])
        self.assertEqual(result["total"], 4)                      # the 20-day-old lane is outside the window
        self.assertEqual(self.row(result, "agy")["share"], 50.0)
        self.assertEqual(self.row(result, "claude-sonnet")["share"], 25.0)
        self.assertEqual(self.row(result, "claude-sonnet")["working"], 1)
        self.assertNotIn("claude-haiku", [r["key"] for r in result["rows"]])

    def test_claude_is_split_by_model_family_and_a_free_engine_is_never_merged_into_it(self):
        result = self.share([lane("claude", "claude-opus-5"), lane("claude", "mystery"), lane("codex")])
        keys = {r["key"] for r in result["rows"]}
        self.assertTrue({"claude-opus", "claude", "codex"} <= keys)

    def test_a_free_engine_with_no_lane_is_up_and_every_free_engine_is_listed(self):
        result = self.share([lane("claude", "claude-opus-5")])
        for engine in ("agy", "codex", "copilot", "opencode", "local"):
            r = self.row(result, engine)
            self.assertEqual((r["lanes"], r["state"], r["free"]), (0, "up", True), engine)
        self.assertEqual(self.row(result, "claude-opus")["state"], "used")
        self.assertFalse(self.row(result, "claude-opus")["free"])

    def test_an_engine_in_the_blocks_file_is_out_until_its_time_and_back_after_it(self):
        self.blocks.write_text(json.dumps({"codex": {"until": NOW + 3600, "note": "usage limit"},
                                           "agy": {"until": NOW - 60}}))
        result = self.share([lane("agy")])
        self.assertEqual(self.row(result, "codex")["state"], "out")
        self.assertEqual(self.row(result, "codex")["out_until"], NOW + 3600)
        self.assertEqual(self.row(result, "codex")["resets_at"], NOW + 3600)
        self.assertEqual(self.row(result, "agy")["state"], "used")      # its block has passed
        self.assertIsNone(self.row(result, "agy")["out_until"])
        self.assertIsNone(self.row(result, "agy")["resets_at"])

    def test_no_percent_of_an_invented_limit_is_ever_produced(self):
        result = self.share([lane("agy")])
        for r in result["rows"]:
            self.assertEqual(set(r), {"key", "engine", "label", "lanes", "working", "share", "free", "state",
                                      "out_until", "resets_at"})

    def test_reset_times_come_only_from_blocks_and_are_never_hardcoded(self):
        result = self.share([])
        for r in result["rows"]:
            self.assertIsNone(r["resets_at"], r["key"])
        self.blocks.write_text(json.dumps({"agy": {"until": NOW + 7200}}))
        blocked = self.share([])
        self.assertEqual(self.row(blocked, "agy")["state"], "out")
        self.assertEqual(self.row(blocked, "agy")["resets_at"], NOW + 7200)
        self.assertEqual(self.row(blocked, "opencode")["state"], "up")
        self.assertIsNone(self.row(blocked, "opencode")["resets_at"])

    def test_a_missing_or_broken_blocks_file_and_odd_lane_rows_do_not_break_the_board(self):
        self.blocks.write_text("not json")
        result = self.share([{"engine": None, "report_time": None}, {"report_time": NOW + 10 * DAY}, lane("agy")])
        self.assertEqual(result["total"], 1)
        self.assertTrue(all(r["state"] != "out" for r in result["rows"]))

if __name__ == "__main__":
    unittest.main()

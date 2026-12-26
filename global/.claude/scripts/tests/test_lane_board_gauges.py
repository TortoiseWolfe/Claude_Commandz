"""The Harmonic Egg open-issue gauge and the week reading's age, from a fake gh and made-up files only."""

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from lane_board_common import board_env, fixture_home  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402

SPEND = {"hub": {"usd": 1.0}, "lanes": [], "total": 1, "ingested_at": 0}


class EggGaugeTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture_home(self)
        self.env = mock.patch.dict(os.environ, board_env(self.fx))
        self.env.start()
        self.addCleanup(self.env.stop)
        old = hd.HOME
        self.addCleanup(lambda: setattr(hd, "HOME", old))
        hd.HOME = self.fx["home"]
        self.now = self.fx["now"]

    def gauges(self, cache=None, full=True):
        return lane_board.collect_gauges(now_ts=self.now, cache=cache if cache is not None else {}, full=full,
                                         spend_data=dict(SPEND, ingested_at=self.now - 5))

    def calls(self):
        log = Path(os.environ["FAKE_GH_CALLS"])
        return log.read_text().splitlines() if log.exists() else []

    def run_failing(self, cache):
        with mock.patch.dict(os.environ, {"FAKE_GH_FAIL": "1"}):
            return self.gauges(cache)

    def test_collect_gauges_carries_the_engine_share_from_the_lanes_it_is_given(self):
        lanes = [{"engine": "agy", "model": "unknown", "group": "idle", "report_time": self.now - 3600}]
        gauges = lane_board.collect_gauges(now_ts=self.now, cache={}, full=True, spend_data=dict(SPEND, ingested_at=self.now - 5),
                                           lanes=lanes)
        self.assertEqual(gauges["engines"]["window_days"], 7)
        self.assertEqual(gauges["engines"]["total"], 1)
        self.assertEqual({r["key"]: r["share"] for r in gauges["engines"]["rows"]}["agy"], 100.0)

    def test_the_count_comes_from_gh_with_pull_requests_left_out(self):
        with mock.patch.dict(os.environ, {"FAKE_GH_COUNT": "23"}):
            egg = self.gauges()["harmonic_egg"]
        self.assertEqual(egg["count"], 23)
        self.assertEqual(egg["as_of"], self.now)
        self.assertGreater(egg["age_limit_s"], 3600)
        asked = self.calls()
        self.assertEqual(len(asked), 1)
        self.assertIn("search/issues", asked[0])
        self.assertIn("repo:TortoiseWolfe/harmonic-egg is:issue is:open", asked[0])   # is:issue is what drops the pull requests
        self.assertIn(".total_count", asked[0])
        self.assertNotIn("open_issues_count", asked[0])                               # that field counts pull requests

    def test_an_hour_of_cache_keeps_github_unasked_and_a_full_run_asks_again(self):
        cache = {}
        self.gauges(cache, full=False)
        first = self.now
        self.now += 600
        again = self.gauges(cache, full=False)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(again["harmonic_egg"]["count"], 7)
        self.assertEqual(again["harmonic_egg"]["as_of"], first)   # the age is the read's, not the build's
        self.now += 4000
        self.gauges(cache, full=False)
        self.assertEqual(len(self.calls()), 2)
        self.gauges(cache, full=True)
        self.assertEqual(len(self.calls()), 3)

    def test_a_failed_read_keeps_the_last_count_with_its_old_age_and_none_without_one(self):
        self.assertIsNone(self.run_failing({})["harmonic_egg"])
        cache = {}
        self.gauges(cache)
        first = self.now
        self.now += 7200
        egg = self.run_failing(cache)["harmonic_egg"]
        self.assertEqual(egg["count"], 7)
        self.assertEqual(egg["as_of"], first)

    def test_a_reply_that_is_not_a_count_is_no_reading(self):
        with mock.patch.dict(os.environ, {"FAKE_GH_COUNT": "<html>rate limited</html>"}):
            self.assertIsNone(self.gauges()["harmonic_egg"])
        with mock.patch.dict(os.environ, {"FAKE_GH_COUNT": "-3"}):
            self.assertIsNone(self.gauges()["harmonic_egg"])

    def test_a_broken_cache_entry_is_ignored(self):
        cache = {"gauges": {"harmonic_egg": {"count": "lots", "as_of": None, "checked_at": self.now}}}
        self.assertEqual(self.gauges(cache, full=False)["harmonic_egg"]["count"], 7)

    def test_the_week_headline_says_how_old_it_is_and_whether_it_is_stale(self):
        # the statusline file is only written when a Claude Code session draws its statusline, so it can be hours old
        path = self.fx["home"] / ".config/ledger/statusline-rate-limits.json"
        path.write_text(json.dumps({"seven_day": {"used_percentage": 12.0}, "saved_at": "2026-12-07T12:30:00Z"}))
        head = self.gauges()["week"]["headline"]
        self.assertEqual(head["percent"], 12.0)
        self.assertEqual(head["age_limit_s"], 1800)
        self.assertEqual(self.now - head["as_of"], 3 * 3600)
        self.assertTrue(head["stale"])
        path.write_text(json.dumps({"seven_day": {"used_percentage": 12.0}, "saved_at": "2026-12-07T15:20:00Z"}))
        head = self.gauges()["week"]["headline"]
        self.assertFalse(head["stale"])

    def write_week(self, statusline, estimate, calibration):
        ledger = self.fx["home"] / ".config/ledger"
        iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat()
        (ledger / "statusline-rate-limits.json").write_text(json.dumps({
            "seven_day": {"used_percentage": statusline, "resets_at": self.now + 2 * 86400}, "saved_at": self.now - 60}))
        (self.fx["state"] / "hub-digest-budget.txt").write_text(
            "Week resets Wed 2026-12-09 11:00 AM EST: used %.1f%%, burn 15.2%% per day, projected %.1f%% (24 h rate)\n"
            % (estimate, estimate + 31.6))
        if calibration is not None:
            (ledger / "limit-calibration.json").write_text(json.dumps(calibration | {"at": iso(self.now - 3600)}))

    def test_a_lower_gauge_and_a_lower_estimate_are_raised_to_this_weeks_claude_ai_reading(self):
        # 14 Dec 2026: the board said 55% beside a 72% reading taken that morning
        self.write_week(statusline=40.0, estimate=55.0, calibration={"pct": 72.0, "resets_at": self.now + 2 * 86400})
        week = self.gauges()["week"]
        self.assertEqual(week["headline"]["percent"], 72.0)
        self.assertEqual(week["headline"]["raised_from"], 40.0)
        est = week["crosschecks"][1]
        self.assertEqual((est["percent"], est["raised_from"]), (72.0, 55.0))
        self.assertAlmostEqual(week["projected"], 72.0 + 31.6)
        self.assertFalse(week["disagree"])

    def test_a_calibration_from_an_earlier_week_raises_nothing(self):
        self.write_week(statusline=40.0, estimate=55.0, calibration={"pct": 72.0, "resets_at": self.now - 86400})
        week = self.gauges()["week"]
        self.assertEqual(week["headline"]["percent"], 40.0)
        self.assertNotIn("raised_from", week["headline"])
        self.assertEqual(week["crosschecks"][1]["percent"], 55.0)

    def test_a_mid_week_reset_keeps_the_floor_and_asks_for_a_fresh_reading(self):
        # 25 Dec 2026: usage was reset early; the dial may not follow a lower gauge by itself
        self.write_week(statusline=2.0, estimate=61.0, calibration={"pct": 32.0, "resets_at": self.now + 2 * 86400})
        week = self.gauges()["week"]
        self.assertEqual(week["headline"]["percent"], 32.0)
        self.assertTrue(week["recalibrate"])
        # once claude.ai has been read again the dial shows the reset
        self.write_week(statusline=2.0, estimate=2.0, calibration={"pct": 2.0, "resets_at": self.now + 2 * 86400})
        week = self.gauges(full=False)["week"]
        self.assertEqual(week["headline"]["percent"], 2.0)
        self.assertFalse(week["recalibrate"])

    def test_an_old_gauge_under_a_newer_claude_ai_reading_is_still_raised_and_only_asks(self):
        # 14 Dec 2026: 55% must never replace 72%
        self.write_week(statusline=55.0, estimate=72.0, calibration={"pct": 72.0, "resets_at": self.now + 2 * 86400})
        week = self.gauges()["week"]
        self.assertEqual(week["headline"]["percent"], 72.0)
        self.assertTrue(week["recalibrate"])

    def test_no_fresh_reading_is_asked_for_a_small_gap_or_an_earlier_week(self):
        for statusline, ends in ((25.0, 2 * 86400), (2.0, -86400)):
            self.write_week(statusline=statusline, estimate=32.0, calibration={"pct": 32.0, "resets_at": self.now + ends})
            self.assertFalse(self.gauges(cache={})["week"]["recalibrate"], (statusline, ends))

    def write_budget_reset(self, week_began_ago):
        """A model-free estimate whose own reset puts the start of the week `week_began_ago` seconds back."""
        from zoneinfo import ZoneInfo
        reset = datetime.fromtimestamp(self.now - week_began_ago + 7 * 86400, ZoneInfo("America/New_York"))
        (self.fx["state"] / "hub-digest-budget.txt").write_text(
            "Week resets %s: used 30.0%%, burn 15.2%% per day, projected 61.6%% (24 h rate)\n"
            % reset.strftime("%a %Y-%m-%d %-I:%M %p %Z"))

    def test_a_week_that_began_under_six_hours_ago_is_too_early_to_project(self):
        self.write_budget_reset(week_began_ago=2 * 3600 + 120)
        week = self.gauges()["week"]
        self.assertTrue(week["too_early_to_project"])
        self.assertIsNone(week["projected"])
        self.assertIsNone(week["burn_per_day"])

    def test_a_week_that_began_over_six_hours_ago_keeps_its_projection(self):
        self.write_budget_reset(week_began_ago=7 * 3600)
        week = self.gauges()["week"]
        self.assertFalse(week["too_early_to_project"])
        self.assertAlmostEqual(week["projected"], 61.6)
        self.assertAlmostEqual(week["burn_per_day"], 15.2)

    def test_a_higher_gauge_is_never_lowered_to_the_calibration(self):
        self.write_week(statusline=73.0, estimate=73.0, calibration={"pct": 72.0, "resets_at": self.now + 2 * 86400})
        week = self.gauges()["week"]
        self.assertEqual(week["headline"]["percent"], 73.0)
        self.assertNotIn("raised_from", week["headline"])


if __name__ == "__main__":
    unittest.main()

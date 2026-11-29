"""usage_ledger.py session-report (token study spec 7): one row per session, lane, repo. Fixtures are the invented week home of test_lane_spend.py;
nothing reads this machine's ledger."""

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_spend as ls  # noqa: E402
import usage_ledger as ul  # noqa: E402
from test_lane_spend import NOON, WEEK, build_week_home  # noqa: E402

OPUS = "claude-opus-5-5"
HI = NOON + 86400


def units(model, *tokens):
    return ul.limit_units(model, *tokens)


class SessionReport(unittest.TestCase):
    def setUp(self):
        self.h = build_week_home(self)
        self.env = ul.Env(self.h)

    def rows(self, by=None, lo=WEEK, hi=HI):
        conn = ul.connect(self.env)
        try:
            return ls.session_report(conn, self.h, lo, hi, by)
        finally:
            conn.close()

    def by_name(self, by=None, **kw):
        return {r["name"]: r for r in self.rows(by, **kw)}

    def test_one_row_per_session_that_has_tokens_in_the_window(self):
        rows = self.by_name()
        self.assertEqual(set(rows), {"sid-hub", "sid-scripted", "sid-lane-in-hub", "sid-early", "sid-lane-a", "sid-other"})  # sid-before is out

    def test_each_session_is_mapped_by_the_three_step_mapping_lane_spend_uses(self):
        rows = self.by_name()
        self.assertEqual({k: v["lane"] for k, v in rows.items()},
                         {"sid-hub": "hub", "sid-scripted": "hub", "sid-early": "hub", "sid-lane-in-hub": "lane-b",
                          "sid-lane-a": "lane-a", "sid-other": "other"})

    def test_turns_are_main_chain_and_subagent_turns_are_counted_apart(self):
        hub = self.by_name()["sid-hub"]
        self.assertEqual((hub["turns"], hub["sub_turns"]), (3, 1))

    def test_median_context_is_over_main_chain_turns(self):
        self.assertEqual(self.by_name()["sid-hub"]["median_context"], 100_000)   # 60K, 100K, 140K

    def test_reread_is_the_dollar_share_of_cache_reads(self):
        hub = self.by_name()["sid-hub"]
        # cache reads 229K at $0.20 a million = $0.0458 of $24.5098
        self.assertEqual(hub["reread"], round(0.0458 / 24.5098, 4))
        self.assertEqual(self.by_name()["sid-scripted"]["reread"], 0.0)   # no cache reads at all

    def test_usd_and_gauge_units_are_summed_over_every_turn_including_subagents(self):
        hub = self.by_name()["sid-hub"]
        self.assertEqual(hub["usd"], 24.51)
        want = (units(OPUS, 10_000, 1_000_000, 20_000, 0, 30_000) + units(OPUS, 1_000, 0, 0, 0, 99_000)
                + units(OPUS, 0, 0, 0, 40_000, 100_000) + units(OPUS, 1_000_000, 0, 0, 0, 0))
        self.assertEqual(hub["units"], int(round(want)))

    def test_startup_is_the_first_turns_share_of_the_gauge_units(self):
        hub = self.by_name()["sid-hub"]
        first = units(OPUS, 10_000, 1_000_000, 20_000, 0, 30_000)
        whole = hub["units"]
        self.assertAlmostEqual(hub["startup"], first / whole, places=3)

    def test_a_session_that_began_before_the_window_has_no_startup_figure(self):
        self.assertIsNone(self.by_name()["sid-early"]["startup"])

    def test_the_model_is_the_family_with_the_most_gauge_units(self):
        rows = self.by_name()
        self.assertEqual((rows["sid-hub"]["model"], rows["sid-scripted"]["model"], rows["sid-lane-a"]["model"]), ("opus", "haiku", "fable"))

    def test_rows_come_biggest_gauge_use_first(self):
        rows = self.rows()
        us = [r["units"] for r in rows]
        self.assertEqual(us, sorted(us, reverse=True))
        self.assertEqual(rows[0]["name"], "sid-hub")   # 1M opus output and a 1M-token subagent turn outweigh lane-a's 1M fable output

    def test_by_lane_folds_sessions_into_one_row_per_lane(self):
        rows = self.by_name("lane")
        self.assertEqual(set(rows), {"hub", "lane-a", "lane-b", "other"})
        hub = rows["hub"]
        self.assertEqual((hub["sessions"], hub["turns"], hub["sub_turns"]), (3, 5, 1))   # sid-hub, sid-scripted, sid-early
        self.assertEqual(hub["usd"], 30.31)
        self.assertEqual(hub["lane"], "hub")

    def test_by_lane_median_context_is_over_all_the_lanes_turns(self):
        # sid-hub 60K, 100K, 140K; sid-scripted has no context at all (0); sid-early 200K -> median of [0, 60K, 100K, 140K, 200K]
        self.assertEqual(self.by_name("lane")["hub"]["median_context"], 100_000)

    def test_by_repo_folds_sessions_into_one_row_per_ledger_repo(self):
        rows = self.by_name("repo")
        self.assertEqual(set(rows), {"repos (hub)", "r"})
        self.assertEqual(rows["repos (hub)"]["sessions"], 4)
        self.assertEqual(rows["r"]["usd"], 60.0)
        self.assertEqual(rows["r"]["lane"], "-")   # lane-a and no lane share this repo

    def test_the_window_bounds_which_tokens_count(self):
        late = self.by_name(lo=WEEK + 250)   # after sid-hub's first two turns, sid-early's in-week turn and the typed prompts
        self.assertEqual(set(late), {"sid-scripted", "sid-lane-in-hub", "sid-hub", "sid-lane-a", "sid-other"})
        self.assertEqual(late["sid-hub"]["turns"], 1)   # only the 140K turn is left
        self.assertEqual(self.rows(lo=HI, hi=HI + 10), [])

    def test_an_empty_ledger_gives_no_rows_not_a_crash(self):
        self.assertEqual(self.rows(lo=0, hi=1), [])

    def test_the_table_has_a_header_one_line_a_row_and_a_total(self):
        text = ls.render_session_report(self.rows(), None)
        lines = text.splitlines()
        self.assertEqual(len(lines), 1 + 6 + 1)
        self.assertTrue(lines[0].startswith("session"))
        self.assertTrue(lines[-1].startswith("total"))
        self.assertIn("100K", text)   # sid-hub's median context

    def test_the_by_view_table_names_its_first_column_and_shows_session_counts(self):
        text = ls.render_session_report(self.rows("lane"), "lane")
        self.assertTrue(text.splitlines()[0].startswith("lane"))
        self.assertIn("sessions", text.splitlines()[0])


class HubWindowTurns(unittest.TestCase):
    def setUp(self):
        self.h = build_week_home(self)

    def test_the_hub_week_carries_turns_and_the_reread_share(self):
        wk = ls.hub_week(WEEK, until=HI, h=self.h)
        self.assertEqual(wk["turns"], 4)   # sid-hub 3 + sid-early 1 (the pre-reset turn and the subagent turn are out)
        # the hub's cache reads: sid-hub 229K -> $0.0458; sid-early none. Of $30.3098.
        self.assertEqual(wk["reread"], round(0.0458 / 30.3098, 4))

    def test_no_hub_spend_has_no_reread_share(self):
        wk = ls.hub_week(WEEK + 450, until=HI, h=self.h)
        self.assertEqual(wk["turns"], 0)
        self.assertEqual(wk["reread"], round(0.0 / 5.0, 4))   # sid-scripted only: $5 and no cache reads
        empty = ls.hub_week(HI + 100, until=HI + 200, h=self.h)
        self.assertIsNone(empty["reread"])


class Cli(unittest.TestCase):
    def setUp(self):
        self.h = build_week_home(self)

    def run_cli(self, *args):
        env = dict(os.environ, HOME=self.h)
        return subprocess.run([sys.executable, str(HERE.parent / "usage_ledger.py"), "session-report", "--no-ingest", *args],
                              capture_output=True, text=True, env=env)

    def test_text_output_has_the_table(self):
        r = self.run_cli("--since", str(WEEK), "--until", str(HI), "--by", "lane")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("lane"))
        self.assertIn("lane-a", r.stdout)
        self.assertTrue(r.stdout.rstrip().splitlines()[-1].startswith("total"))

    def test_runs_under_isolated_mode(self):
        # python3 -I leaves the script's own folder off the import path; the first live run found session-report failing there (28 Nov 2026)
        env = dict(os.environ, HOME=self.h)
        r = subprocess.run([sys.executable, "-I", str(HERE.parent / "usage_ledger.py"), "session-report", "--no-ingest",
                            "--since", str(WEEK), "--until", str(HI), "--by", "lane"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("lane"))

    def test_json_and_top(self):
        r = self.run_cli("--since", str(WEEK), "--until", str(HI), "--json", "--top", "2")
        d = json.loads(r.stdout)
        self.assertEqual(len(d["rows"]), 2)
        self.assertEqual((d["since"], d["until"], d["by"]), (WEEK, HI, None))
        self.assertEqual(d["rows"][0]["name"], "sid-hub")
        self.assertGreaterEqual(d["rows"][0]["units"], d["rows"][1]["units"])

    def test_dates_and_local_times_are_taken(self):
        self.assertIsNotNone(ul.parse_when("2026-10-19"))
        self.assertEqual(ul.parse_when("2026-10-19 08:30") - ul.parse_when("2026-10-19"), 8 * 3600 + 30 * 60)
        self.assertEqual(ul.parse_when("1795900000"), 1795900000)
        self.assertIsNone(ul.parse_when("yesterday"))

    def test_a_bad_time_is_refused(self):
        r = self.run_cli("--since", "yesterday")
        self.assertEqual(r.returncode, 2)
        self.assertIn("times must be", r.stderr)

    def test_main_runs_in_process_too(self):
        out = io.StringIO()
        rc = ul.main(["session-report", "--no-ingest", "--since", str(WEEK), "--until", str(HI), "--by", "repo"], env=ul.Env(self.h), out=out)
        self.assertEqual(rc, 0)
        self.assertIn("repos (hub)", out.getvalue())


if __name__ == "__main__":
    unittest.main()

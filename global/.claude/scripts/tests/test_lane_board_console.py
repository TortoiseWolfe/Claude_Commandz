"""Tests for lane_board_console.py: a fake cost script and a fake runner; no key, no network, no real spend."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board_console as lc  # noqa: E402

ET = ZoneInfo("America/New_York")
# Friday Dec 11 2026, 12:00 PM ET = 17:00 UTC; that week began Monday Dec 7 ET
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=ET).timestamp()
# Hourly report lines: "YYYY-MM-DDTHH  workspace  $amount" (UTC hours)
# Eastern Dec 11 00:00-23:59 = UTC Dec 11 05:00 - Dec 12 04:59
REPORT = "\n".join([
    "2026-12-06T10  abcd1234  $99.00",     # last week (Eastern Dec 6)
    "2026-12-07T10  abcd1234  $10.50",     # week start (Eastern Dec 7)
    "2026-12-08T10  abcd1234  $4.00",      # Eastern Dec 8
    "2026-12-11T10  abcd1234  $3.25",      # Eastern Dec 11 05:00
    "2026-12-11T15  efgh5678  $1.00",      # Eastern Dec 11 10:00
    "not a cost line",
]) + "\n"
CONSOLE = {"ok": True, "status_word": "ok", "as_of": NOW - 60, "stale": False}
LANES = [{"name": "a", "billing": "console", "group": "working"}, {"name": "b", "billing": "console", "group": "done"},
         {"name": "c", "billing": "subscription", "group": "working"}, {"name": "d", "billing": "console", "group": "working"}]


class Runner:
    def __init__(self, out="", err="", code=0):
        self.calls, self.out, self.err, self.code = [], out, err, code

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        return SimpleNamespace(stdout=self.out, stderr=self.err, returncode=self.code)


class Console(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.script = Path(self.tmp.name) / "console_cost_all.py"
        self.script.write_text("# stand-in; the runner is fake\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_week_starts_on_monday_eastern(self):
        self.assertEqual(lc.week_start(NOW), "2026-12-07")

    def test_parse_costs_adds_today_and_this_week_and_skips_noise(self):
        self.assertEqual(lc.parse_costs(REPORT, "2026-12-11", "2026-12-07"), (4.25, 18.75))
        self.assertEqual(lc.parse_costs("nothing", "2026-12-11", "2026-12-07"), (0.0, 0.0))

    def test_parse_costs_at_9pm_eastern_utc_next_day(self):
        # 9 PM Eastern Dec 11 = 2 AM UTC Dec 12
        # Hourly buckets UTC Dec 12 02:00 should map to Eastern Dec 11
        report_9pm = "\n".join([
            "2026-12-12T02  abcd1234  $5.00",   # UTC 02:00 = Eastern Dec 11 21:00 (9 PM)
            "2026-12-12T03  abcd1234  $2.00",   # UTC 03:00 = Eastern Dec 11 22:00
        ]) + "\n"
        # today = Eastern Dec 11, since = Eastern Dec 7
        self.assertEqual(lc.parse_costs(report_9pm, "2026-12-11", "2026-12-07"), (7.00, 7.00))

    def test_parse_costs_midnight_eastern_edge(self):
        # Midnight Eastern Dec 11/12 boundary = UTC Dec 11 05:00
        report_midnight = "\n".join([
            "2026-12-11T04  abcd1234  $1.00",   # UTC 04:00 = Eastern Dec 10 23:00 (yesterday, but in week)
            "2026-12-11T05  abcd1234  $2.00",   # UTC 05:00 = Eastern Dec 11 00:00 (midnight, today)
            "2026-12-11T06  abcd1234  $3.00",   # UTC 06:00 = Eastern Dec 11 01:00 (today)
        ]) + "\n"
        self.assertEqual(lc.parse_costs(report_midnight, "2026-12-11", "2026-12-07"), (5.00, 6.00))

    def test_lanes_on_key_counts_only_working_console_lanes(self):
        self.assertEqual(lc.lanes_on_key(LANES), ["a", "d"])

    def test_load_says_the_money_and_the_lane_count_and_the_tip_says_the_probe(self):
        run = Runner(REPORT)
        out = lc.load(NOW, {}, LANES, dict(CONSOLE), script=self.script, runner=run)
        self.assertEqual(out["text"], "worker key OK · today $4.25 · this week $18.75 · 2 lanes on it now")
        self.assertEqual((out["today"], out["week"], out["lanes_now"]), (4.25, 18.75, 2))
        self.assertIn("Last probe: Fri 11 Dec, 11:59 AM ET", out["tip"])
        self.assertIn("Lanes billing it now: a, d", out["tip"])
        self.assertEqual(run.calls[0][-1], "2026-12-07", "the script gets a date, never a flag")
        self.assertIn("-I", run.calls[0])
        self.assertIn("hourly UTC buckets summed by Eastern date", out["tip"])

    def test_an_admin_key_that_gets_a_401_says_revoked_expired_or_another_org(self):
        err = "HTTP 401: authentication_error\nkey: source=admin-key file admin=yes\n"
        out = lc.load(NOW, {}, LANES, dict(CONSOLE), script=self.script, runner=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key OK · spend: Admin key refused (HTTP 401): revoked, expired or another org · 2 lanes on it now")
        self.assertIn("Spend (Admin key): Admin key refused (HTTP 401)", out["tip"])
        self.assertIn("Key used for spend: admin-key file; an Admin key: yes (never the value)", out["tip"])
        self.assertIn("Console worker key (the daily check): the last check passed", out["tip"])
        self.assertNotIn("authentication_error", out["tip"], "nothing the script printed is kept but the code and two key words")

    def test_a_403_says_the_admin_key_lacks_permission_and_another_status_is_the_report(self):
        err = "HTTP 403: permission_error\nkey: source=admin-key file admin=yes\n"
        out = lc.load(NOW, {}, [], dict(CONSOLE), script=self.script, runner=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key OK · spend: Admin key lacks permission (HTTP 403) · 0 lanes on it now")
        out = lc.load(NOW, {}, [], dict(CONSOLE), script=self.script, runner=Runner("", "HTTP 529: overloaded_error", 1))
        self.assertEqual(out["text"], "worker key OK · spend: the cost report failed (HTTP 529) · 0 lanes on it now")

    def test_a_dead_old_key_says_it_no_longer_works_and_a_new_admin_key_is_needed(self):
        err = ("needs an Admin key: no cost report request made (source=admin-key file admin=no check=401)\n"
               "key: source=admin-key file admin=no check=401\n")
        out = lc.load(NOW, {}, [], dict(CONSOLE), script=self.script, runner=Runner("", err, 2))
        self.assertEqual(out["text"], "worker key OK · spend: the old key no longer works (HTTP 401): a new Admin key is needed · 0 lanes on it now")
        self.assertNotIn("none saved", out["text"], "a key did exist, so the row does not say none was saved")
        self.assertEqual((out["key_source"], out["key_admin"], out["key_check"]), ("admin-key file", "no", "401"))
        self.assertIn("Key used for spend: admin-key file; an Admin key: no; plain check HTTP 401 (never the value)", out["tip"])

    def test_a_working_key_that_is_not_an_admin_key_says_the_saved_key_is_not_one(self):
        err = "needs an Admin key: x\nkey: source=admin-key file admin=no check=200\n"
        out = lc.load(NOW, {}, [], dict(CONSOLE), script=self.script, runner=Runner("", err, 2))
        self.assertEqual(out["text"], "worker key OK · spend: needs an Admin key (the saved key is not one) · 0 lanes on it now")

    def test_no_key_at_all_reads_the_same_way(self):
        out = lc.load(NOW, {}, [], dict(CONSOLE), script=self.script, runner=Runner("", "no cost key found: neither a file nor the env key", 2))
        self.assertEqual(out["text"], "worker key OK · spend: needs an Admin key (none saved) · 0 lanes on it now")
        self.assertEqual((out["key_source"], out["key_admin"]), ("none", "no"))

    def test_the_spend_check_has_its_own_checked_at_apart_from_the_worker_probe(self):
        cache = {}
        out = lc.load(NOW, cache, [], dict(CONSOLE), script=self.script, runner=Runner("", "needs an Admin key\nkey: source=none admin=no", 2))
        self.assertEqual(out["spend_checked_at"], NOW)
        self.assertEqual(cache["console_spend"]["checked_at"], NOW)
        self.assertEqual(out["as_of"], NOW - 60, "the probe's own age is untouched")
        self.assertIn("Spend last checked: Fri 11 Dec, 12:00 PM ET", out["tip"])
        # an hour later the cached answer is reused and its checked_at stays; a forced check moves it
        run = Runner("", "needs an Admin key\nkey: source=none admin=no", 2)
        again = lc.load(NOW + 600, cache, [], dict(CONSOLE), script=self.script, runner=run)
        self.assertEqual((again["spend_checked_at"], len(run.calls)), (NOW, 0))
        forced = lc.load(NOW + 600, cache, [], dict(CONSOLE), full=True, script=self.script, runner=run)
        self.assertEqual((forced["spend_checked_at"], len(run.calls)), (NOW + 600, 1))

    def test_the_line_names_the_worker_key_even_when_its_check_failed_and_the_admin_key_refused(self):
        err = "HTTP 401: authentication_error\nkey: source=admin-key file admin=yes"
        out = lc.load(NOW, {}, [], {"ok": False, "status_word": "rejected", "as_of": NOW}, script=self.script, runner=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key REJECTED · spend: Admin key refused (HTTP 401): revoked, expired or another org · 0 lanes on it now")

    def test_the_answer_is_cached_for_an_hour_and_a_failure_keeps_the_last_good_numbers(self):
        cache, run = {}, Runner(REPORT)
        lc.load(NOW, cache, LANES, dict(CONSOLE), script=self.script, runner=run)
        lc.load(NOW + 600, cache, LANES, dict(CONSOLE), script=self.script, runner=run)
        self.assertEqual(len(run.calls), 1)
        bad = Runner("", "HTTP Error 503", 1)
        out = lc.load(NOW + 7200, cache, LANES, dict(CONSOLE), script=self.script, runner=bad)
        self.assertEqual(len(bad.calls), 1)
        self.assertEqual((out["today"], out["week"]), (4.25, 18.75))
        self.assertEqual(out["spend_error"], "the cost report failed (HTTP 503)")

    def test_a_missing_script_is_spend_unavailable_not_a_crash(self):
        out = lc.load(NOW, {}, LANES, dict(CONSOLE), script=Path(self.tmp.name) / "none.py", runner=Runner(REPORT))
        self.assertIn("spend: the cost report script is missing", out["text"])

    def test_a_failed_probe_leads_with_its_word_and_none_stays_none(self):
        out = lc.load(NOW, {}, [], {"ok": False, "status_word": "rejected", "as_of": NOW}, script=self.script, runner=Runner(REPORT))
        self.assertTrue(out["text"].startswith("worker key REJECTED · "))
        self.assertIn("0 lanes on it now", out["text"])
        self.assertIsNone(lc.load(NOW, {}, [], None))


if __name__ == "__main__":
    unittest.main()

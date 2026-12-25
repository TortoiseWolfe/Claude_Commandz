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
import console_spend as cs  # noqa: E402
import lane_board_about as about  # noqa: E402
import lane_board_console as lc  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=ET).timestamp()      # a Friday; that week began Monday 7 Dec
REPORT = "\n".join([
    "2026-12-06  abcd1234  $99.00",     # last week
    "2026-12-07  abcd1234  $10.50",
    "2026-12-08  abcd1234  $4.00",
    "2026-12-11  abcd1234  $3.25",
    "2026-12-11  efgh5678  $1.00",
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


SPENT = (2.50, {"a": 1.75, "e": 0.50}, 0.25)            # today's estimate: total, by lane, outside any lane


class Estimate:
    def __init__(self, answer=SPENT):
        self.answer, self.calls = answer, 0

    def __call__(self, now_ts, h):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        (self.home / ".config" / "afa").mkdir(parents=True)
        self.script = Path(self.tmp.name) / "console_cost_all.py"
        self.script.write_text("# stand-in; the runner is fake\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.home / ".config" / "afa" / name).write_text(text)

    def load(self, now=NOW, cache=None, lanes=(), console=CONSOLE, run=None, estimate=None, **kw):
        kw.setdefault("script", self.script)
        return lc.load(now, {} if cache is None else cache, list(lanes), None if console is None else dict(console),
                       runner=run or Runner(REPORT), h=str(self.home), estimate=estimate or Estimate(), **kw)


class Console(Base):
    def test_week_starts_on_monday_utc(self):
        self.assertEqual(lc.week_start(NOW), "2026-12-07")
        sunday_8pm = datetime(2026, 12, 6, 20, 0, tzinfo=ET).timestamp()      # Monday 01:00 UTC
        self.assertEqual(lc.week_start(sunday_8pm), "2026-12-07")

    def test_parse_costs_adds_today_and_this_week_and_skips_noise(self):
        self.assertEqual(lc.parse_costs(REPORT, "2026-12-11", "2026-12-07"), (4.25, 18.75))
        self.assertEqual(lc.parse_costs("nothing", "2026-12-11", "2026-12-07"), (0.0, 0.0))

    def test_lanes_on_key_counts_only_working_console_lanes(self):
        self.assertEqual(lc.lanes_on_key(LANES), ["a", "d"])

    def test_load_says_the_money_the_cap_and_who_is_running(self):
        self.write("console-daily-cap", "10\n")
        run = Runner(REPORT)
        out = self.load(lanes=LANES, run=run)
        # the report's days before today (10.50 + 4.00) plus today's estimate, not the report's own "today"
        self.assertEqual(out["text"], "worker key OK · 2 lanes running · today $2.50 of $10.00 cap (25%) · this week $17.00")
        self.assertEqual((out["today"], out["cap"], out["percent"], out["week"], out["lanes_now"], out["state"]),
                         (2.5, 10.0, 25.0, 17.0, 2, "2 lanes running"))
        self.assertEqual(out["lanes"], [{"name": "a", "usd": 1.75, "running": True}, {"name": "d", "usd": 0.0, "running": True},
                                        {"name": "e", "usd": 0.5, "running": False}])
        self.assertEqual(out["other"], 0.25)
        self.assertEqual(out["today_at"], NOW)
        self.assertIsInstance(out["cap_at"], float)
        self.assertIn("Last probe: Fri 11 Dec, 11:59 AM ET", out["tip"])
        self.assertIn("UTC day since Thu 10 Dec, 7:00 PM ET", out["tip"])
        self.assertIn("Lanes running on it now: a, d", out["tip"])
        self.assertEqual(run.calls[0][-1], "2026-12-07", "the script gets a date, never a flag")
        self.assertIn("-I", run.calls[0])

    def finished_lane(self, listed=""):
        """Lane e's folder and index row in the made-up home, and a no-AI list holding `listed`, read by the wall's own reader."""
        folder = self.home / ".claude" / "state" / "lanes" / "e-folder"
        folder.mkdir(parents=True)
        (folder / "prompt.md").write_text("# Lane e: read one failing build\n")
        row = ["2026-12-11", "e", "repo", "-", "-", "-", str(folder / "report.md"), "-"]
        (folder.parent / "index.tsv").write_text("\t".join(row) + "\n")
        listfile = self.home / "no-ai-paths.txt"
        listfile.write_text("%s\n" % folder if listed else "")
        wall = about.load_wall()
        self.addCleanup(setattr, about, "no_ai_list", about.no_ai_list)
        about.no_ai_list = lambda: wall.load_paths(path=str(listfile))
        return {r["name"]: r for r in self.load(lanes=LANES)["lanes"]}

    def test_a_finished_lane_keeps_its_job_from_its_own_prompt(self):
        rows = self.finished_lane()
        self.assertEqual(rows["e"].get("job"), "read one failing build")
        self.assertNotIn("job", rows["a"], "a lane with no row in the index has no job, not a guess")

    def test_a_prompt_on_the_no_ai_list_is_not_opened_for_its_job(self):
        self.assertNotIn("job", self.finished_lane(listed=True)["e"])

    def test_nothing_running_says_idle_and_no_cap_says_so(self):
        out = self.load(lanes=[{"name": "b", "billing": "console", "group": "done"}])
        self.assertEqual(out["state"], "idle")
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · this week $17.00")
        self.assertIsNone(out["cap"])
        self.assertIsNone(out["percent"])
        self.assertIn("Daily cap: not set, so nothing new starts on the key", out["tip"])
        self.assertIn("none, idle", out["tip"])

    def test_a_spend_that_cannot_be_told_is_none_and_never_zero(self):
        self.write("console-daily-cap", "10")
        for fault, words in ((cs.Unreadable("no transcript folder"), "no transcript folder"), (KeyError("x"), "the estimate failed (KeyError)")):
            out = self.load(lanes=LANES, estimate=Estimate(fault))
            self.assertEqual((out["today"], out["percent"], out["week"]), (None, None, None))
            self.assertEqual(out["today_error"], words)
            self.assertIn("today's spend cannot be told", out["text"])
            self.assertEqual([r["usd"] for r in out["lanes"]], [None, None])

    def test_over_the_cap_reads_over_one_hundred_percent(self):
        self.write("console-daily-cap", "2")
        out = self.load()
        self.assertEqual(out["percent"], 125.0)
        self.assertIn("today $2.50 of $2.00 cap (125%)", out["text"])

    def test_the_estimate_is_kept_two_minutes_and_reread_on_a_new_utc_day(self):
        cache, est = {}, Estimate()
        self.load(cache=cache, estimate=est)
        self.assertEqual(self.load(NOW + 60, cache=cache, estimate=est)["today_at"], NOW)
        self.assertEqual(est.calls, 1)
        self.load(NOW + 121, cache=cache, estimate=est)
        self.assertEqual(est.calls, 2)
        before = datetime(2026, 12, 11, 18, 59, tzinfo=ET).timestamp()        # 23:59 UTC
        cache = {}
        self.load(before, cache=cache, estimate=est)
        self.load(before + 90, cache=cache, estimate=est)
        self.assertEqual(est.calls, 4, "yesterday's total is not today's")

    def test_a_report_kept_from_an_earlier_day_gives_no_week(self):
        cache = {}
        self.assertEqual(self.load(cache=cache)["week"], 17.0)
        out = self.load(NOW + 86400, cache=cache, run=Runner("", "HTTP Error 503", 1))
        self.assertIsNone(out["week"])
        self.assertEqual(out["spend_error"], "the cost report failed (HTTP 503)")

    def test_a_new_utc_day_rereads_the_report_inside_the_hour(self):
        before = datetime(2026, 12, 11, 18, 59, tzinfo=ET).timestamp()
        cache, run = {}, Runner(REPORT)
        self.load(before, cache=cache, run=run)
        self.load(before + 90, cache=cache, run=run)
        self.assertEqual(len(run.calls), 2)

    def test_on_a_monday_the_report_is_asked_from_the_day_before(self):
        monday = datetime(2026, 12, 7, 12, 0, tzinfo=ET).timestamp()
        run = Runner("2026-12-06  abcd1234  $99.00\n2026-12-07  abcd1234  $1.00\n")
        out = self.load(monday, run=run, console=dict(CONSOLE, as_of=monday - 60))
        self.assertEqual(run.calls[0][-1], "2026-12-06")
        self.assertEqual(out["week"], 2.5, "Sunday's $99 belongs to last week; Monday is the estimate alone")

    def test_the_credit_file_gives_the_amount_and_how_old_it_is(self):
        self.assertEqual((self.load()["credit"], self.load()["credit_when"]), (None, ""))
        self.assertIn("Credit left: not read yet", self.load()["tip"])
        for text, credit, words in (("41.20 2026-12-11", 41.2, "as of today"), ("$0 2026-12-09", 0.0, "as of 2 days ago"),
                                    ("7 2026-12-10 08:30Z", 7.0, "as of 1 day ago"), ("7 2026-12-11 09:00-05:00", 7.0, "as of today"),
                                    ("7 2026-12-11 09:00 -0500", 7.0, "as of today")):
            self.write("console-credit", text + "\n")
            out = self.load()
            self.assertEqual((out["credit"], out["credit_when"]), (credit, words), text)
            self.assertIsNotNone(out["credit_at"], text)

    def test_a_credit_file_of_any_other_shape_is_not_read(self):
        for text in ("41.20", "41.20\n2026-12-11", "about 40 2026-12-11", "41.20 2026-13-40", "41.20 2026-12-12", "-4 2026-12-11",
                     "41.20 2026-12-11 09:00", "41.20 2026-12-11\nsk-ant-nothing", ""):
            self.write("console-credit", text)
            self.assertIsNone(self.load()["credit"], repr(text))

    def test_an_admin_key_that_gets_a_401_says_revoked_expired_or_another_org(self):
        err = "HTTP 401: authentication_error\nkey: source=admin-key file admin=yes\n"
        out = self.load(lanes=LANES, run=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key OK · 2 lanes running · today $2.50, no cap set · spend: Admin key refused (HTTP 401): revoked, expired or another org")
        self.assertIn("Spend (Admin key): Admin key refused (HTTP 401)", out["tip"])
        self.assertIn("Key used for spend: admin-key file; an Admin key: yes (never the value)", out["tip"])
        self.assertIn("Console worker key (the daily check): the last check passed", out["tip"])
        self.assertNotIn("authentication_error", out["tip"], "nothing the script printed is kept but the code and two key words")

    def test_a_403_says_the_admin_key_lacks_permission_and_another_status_is_the_report(self):
        err = "HTTP 403: permission_error\nkey: source=admin-key file admin=yes\n"
        out = self.load(run=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · spend: Admin key lacks permission (HTTP 403)")
        out = self.load(run=Runner("", "HTTP 529: overloaded_error", 1))
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · spend: the cost report failed (HTTP 529)")

    def test_a_dead_old_key_says_it_no_longer_works_and_a_new_admin_key_is_needed(self):
        err = ("needs an Admin key: no cost report request made (source=admin-key file admin=no check=401)\n"
               "key: source=admin-key file admin=no check=401\n")
        out = self.load(run=Runner("", err, 2))
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · spend: the old key no longer works (HTTP 401): a new Admin key is needed")
        self.assertNotIn("none saved", out["text"], "a key did exist, so the row does not say none was saved")
        self.assertEqual((out["key_source"], out["key_admin"], out["key_check"]), ("admin-key file", "no", "401"))
        self.assertIn("Key used for spend: admin-key file; an Admin key: no; plain check HTTP 401 (never the value)", out["tip"])

    def test_a_working_key_that_is_not_an_admin_key_says_the_saved_key_is_not_one(self):
        err = "needs an Admin key: x\nkey: source=admin-key file admin=no check=200\n"
        out = self.load(run=Runner("", err, 2))
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · spend: needs an Admin key (the saved key is not one)")

    def test_no_key_at_all_reads_the_same_way(self):
        out = self.load(run=Runner("", "no cost key found: neither a file nor the env key", 2))
        self.assertEqual(out["text"], "worker key OK · idle · today $2.50, no cap set · spend: needs an Admin key (none saved)")
        self.assertEqual((out["key_source"], out["key_admin"]), ("none", "no"))

    def test_the_spend_check_has_its_own_checked_at_apart_from_the_worker_probe(self):
        cache = {}
        out = self.load(cache=cache, run=Runner("", "needs an Admin key\nkey: source=none admin=no", 2))
        self.assertEqual(out["spend_checked_at"], NOW)
        self.assertEqual(cache["console_spend"]["checked_at"], NOW)
        self.assertEqual(out["as_of"], NOW - 60, "the probe's own age is untouched")
        self.assertIn("Spend last checked: Fri 11 Dec, 12:00 PM ET", out["tip"])
        # an hour later the cached answer is reused and its checked_at stays; a forced check moves it
        run = Runner("", "needs an Admin key\nkey: source=none admin=no", 2)
        again = self.load(NOW + 600, cache=cache, run=run)
        self.assertEqual((again["spend_checked_at"], len(run.calls)), (NOW, 0))
        forced = self.load(NOW + 600, cache=cache, run=run, full=True)
        self.assertEqual((forced["spend_checked_at"], len(run.calls)), (NOW + 600, 1))

    def test_the_line_names_the_worker_key_even_when_its_check_failed_and_the_admin_key_refused(self):
        err = "HTTP 401: authentication_error\nkey: source=admin-key file admin=yes"
        out = self.load(console={"ok": False, "status_word": "rejected", "as_of": NOW}, run=Runner("", err, 1))
        self.assertEqual(out["text"], "worker key REJECTED · idle · today $2.50, no cap set · spend: Admin key refused (HTTP 401): revoked, expired or another org")

    def test_the_answer_is_cached_for_an_hour_and_a_failure_keeps_the_last_good_numbers(self):
        cache, run = {}, Runner(REPORT)
        self.load(cache=cache, run=run)
        self.load(NOW + 600, cache=cache, run=run)
        self.assertEqual(len(run.calls), 1)
        bad = Runner("", "HTTP Error 503", 1)
        out = self.load(NOW + 7200, cache=cache, run=bad)
        self.assertEqual(len(bad.calls), 1)
        self.assertEqual(out["week"], 17.0)
        self.assertEqual(out["spend_error"], "the cost report failed (HTTP 503)")

    def test_a_missing_script_is_spend_unavailable_not_a_crash(self):
        out = self.load(lanes=LANES, script=Path(self.tmp.name) / "none.py")
        self.assertIn("spend: the cost report script is missing", out["text"])
        self.assertIsNone(out["week"])
        self.assertEqual(out["today"], 2.5, "the estimate does not need the cost report")

    def test_no_probe_reading_still_draws_the_money(self):
        out = self.load(console=None)
        self.assertEqual((out["ok"], out["stale"], out["status_word"], out["as_of"]), (False, True, "not checked", None))
        self.assertTrue(out["text"].startswith("worker key NOT CHECKED · idle · today $2.50"))
        self.assertIn("Last probe: never", out["tip"])

if __name__ == "__main__":
    unittest.main()

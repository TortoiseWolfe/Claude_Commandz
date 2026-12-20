"""week_reset.py: the weekly reset and the week's start, held equal to the dispatcher's own copy."""
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import week_reset as wr  # noqa: E402

ET = ZoneInfo("America/New_York")


def ts(y, mo, d, h, mi=0):
    return datetime.datetime(y, mo, d, h, mi, tzinfo=ET).timestamp()


class WeekReset(unittest.TestCase):
    def test_rule_reset_is_wednesday_noon_in_summer_and_eleven_in_winter(self):
        s, r = wr.week_bounds(ts(2026, 10, 29, 8))
        self.assertEqual(s.strftime("%a %Y-%m-%d %H:%M"), "Wed 2026-10-28 12:00")
        self.assertEqual(r.strftime("%a %Y-%m-%d %H:%M"), "Wed 2026-11-04 11:00")
        # the week began at the same UTC instant seven days before, so a clock change between the two moves the wall clock
        self.assertEqual((r.timestamp() - s.timestamp()), 7 * 86400)

    def test_a_named_reset_still_ahead_wins(self):
        now = ts(2026, 10, 29, 8)
        reset = ts(2026, 11, 4, 12)
        s, r = wr.week_bounds(now, reset)
        self.assertEqual(r.timestamp(), reset)
        self.assertEqual(s.strftime("%a %H:%M"), "Wed 12:00")
        self.assertEqual(wr.week_start_ts(now, reset), s.timestamp())

    def test_a_named_reset_already_past_is_ignored(self):
        now = ts(2026, 11, 5, 9)
        self.assertEqual(wr.week_start_ts(now, ts(2026, 10, 28, 12)), ts(2026, 11, 4, 11))

    def test_the_start_never_passes_now_and_is_within_seven_days(self):
        for day in range(1, 29):
            for hour in (0, 11, 12, 17, 23):
                now = ts(2026, 11, day, hour)
                start = wr.week_start_ts(now)
                self.assertLessEqual(start, now)
                self.assertGreater(start + 7 * 86400, now)

    def test_the_dispatcher_uses_this_module_and_gets_the_same_figures(self):
        import openclaw_dispatch as d
        self.assertIs(d.wr, wr)  # issue 32: one owner, no copy
        self.assertIs(d._et, wr.eastern)
        self.assertIs(d._next_reset, wr.next_reset)
        self.assertEqual((wr.WEEK_TZ, wr.WEEK_RESET_UTC), (d.WEEK_TZ, d.WEEK_RESET_UTC))
        for day in range(1, 29):
            for hour in (0, 11, 12, 17, 23):
                now = ts(2026, 11, day, hour)
                for reset in (None, ts(2026, 11, day, hour) + 3 * 86400, now - 86400):
                    _, _, _, r = d._week_edges(now, reset)
                    s, r2 = wr.week_bounds(now, reset)
                    self.assertEqual(r2.timestamp(), r.timestamp(), (now, reset))
                    self.assertEqual(s.timestamp(), (r - datetime.timedelta(days=7)).timestamp() if reset and reset > now
                                     else (r.astimezone(datetime.timezone.utc) - datetime.timedelta(days=7)).timestamp(), (now, reset))


# The fixed weekly reset is written down in one place. A second copy of the figure is how the copies drift apart (issue 20), so a script
# that spells the reset out again (the (weekday 2, hour 16, minute 0) tuple) is caught here. Prose that only describes it is fine.
COPY_OF_THE_RESET = re.compile(r"\(\s*2\s*,\s*16\s*,\s*0\s*\)|weekday\(\)\s*-\s*2\s*\)\s*%\s*7")  # the tuple, or the "back to Wednesday" arithmetic (issue 20: route_log and learning_baseline had it)


def scripts_that_copy_the_reset(folder):
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name == "week_reset.py":
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if COPY_OF_THE_RESET.search(line) and not line.lstrip().startswith(("#", '"""')) and "week_reset" not in line:
                found.append("%s:%d" % (path.name, number))
    return found


class OneOwnerOfTheReset(unittest.TestCase):
    def test_no_script_spells_the_reset_out_again(self):
        self.assertEqual(scripts_that_copy_the_reset(Path(__file__).resolve().parent.parent), [])

    def test_the_check_does_catch_a_planted_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "copy_one.py").write_text("RESET = (2, 16, 0)\n")
            (Path(folder) / "copy_two.py").write_text("x = 1\nWHEN = ( 2,16 , 0 )\n")
            (Path(folder) / "prose.py").write_text('"""The reset is Wednesday 16:00 UTC."""\n')
            (Path(folder) / "fine.py").write_text("import week_reset\nRESET = week_reset.WEEK_RESET_UTC\n")
            (Path(folder) / "copy_three.py").write_text("start = d - timedelta(days=(d.weekday() - 2) % 7)\n")
            self.assertEqual(scripts_that_copy_the_reset(folder), ["copy_one.py:1", "copy_three.py:1", "copy_two.py:2"])


class TheWindowUsersAgreeWithTheOwner(unittest.TestCase):
    """route_log.window_start and learning_baseline.week_bounds read the week from week_reset.py: the same answer at every hour of a winter week, across a change of clocks and in summer."""
    def test_route_log_and_learning_baseline_follow_week_reset(self):
        import learning_baseline as lb
        import route_log as rl
        start = ts(2026, 10, 25, 0)  # a Sunday before the clocks go back on 1 Nov
        for hour in range(0, 24 * 60, 5):
            now = start + hour * 3600
            s, r = wr.week_bounds(now)
            self.assertEqual(rl.window_start(now), s.strftime("%Y-%m-%d"), hour)
            self.assertEqual(lb.week_bounds(now), (s, r), hour)

    def test_a_winter_week_opens_at_eleven(self):
        import learning_baseline as lb
        import route_log as rl
        self.assertEqual(rl.window_start(ts(2026, 12, 9, 10, 59)), "2026-12-02")
        self.assertEqual(rl.window_start(ts(2026, 12, 9, 11, 0)), "2026-12-09")
        s, e = lb.week_bounds(ts(2026, 12, 9, 11, 0))
        self.assertEqual((s.strftime("%a %Y-%m-%d %H:%M"), e.strftime("%a %Y-%m-%d %H:%M")), ("Wed 2026-12-09 11:00", "Wed 2026-12-16 11:00"))

    def test_a_named_winter_week_is_that_wednesdays_own_week(self):
        import learning_baseline as lb
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            rec = lb.observe(now_ts=ts(2026, 12, 20, 9), week="2026-12-09", db=str(Path(folder) / "none.db"), out=str(Path(folder) / "b.jsonl"), report="")
        self.assertEqual((rec["week"], rec["end"]), ("2026-12-09", "2026-12-16"))

    def test_the_finished_week_is_stepped_back_in_real_time_across_both_changes_of_clocks(self):
        import learning_baseline as lb
        for first in (ts(2026, 10, 28, 0), ts(2027, 3, 10, 0)):  # a fortnight around 1 Nov 2026 and around 14 Mar 2027
            for step in range(0, 14 * 24 * 4):
                now = first + step * 900
                start, end = lb.last_finished_week(now)
                self.assertEqual(end.timestamp(), wr.week_bounds(now)[0].timestamp(), step)  # the finished week ends where this one starts
                self.assertEqual(end.timestamp() - start.timestamp(), 7 * 86400, step)  # seven real days, never six or eight
                self.assertEqual(start.astimezone(datetime.timezone.utc).strftime("%a %H:%M"), "Wed 16:00", step)

    def test_the_week_finished_just_after_the_november_change_began_at_noon_eastern(self):
        import learning_baseline as lb
        start, end = lb.last_finished_week(ts(2026, 11, 5, 9))
        self.assertEqual(start.timestamp(), datetime.datetime(2026, 10, 28, 16, tzinfo=datetime.timezone.utc).timestamp())
        self.assertEqual(start.strftime("%a %Y-%m-%d %I:%M %p"), "Wed 2026-10-28 12:00 PM")
        self.assertEqual(end.strftime("%a %Y-%m-%d %I:%M %p"), "Wed 2026-11-04 11:00 AM")


class TheScriptsRunUnderIsolatedMode(unittest.TestCase):
    """python3 -I leaves the script's own folder off the path, so each script has to add it before it imports week_reset."""
    def test_route_log_and_learning_baseline_import_week_reset_from_a_copy_folder(self):
        here = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "bin").mkdir()
            for name in ("route_log.py", "learning_baseline.py", "week_reset.py"):
                shutil.copy(here / name, Path(folder) / "bin" / name)
            (Path(folder) / "route.jsonl").write_text("")
            env = {"PATH": os.environ.get("PATH", ""), "HOME": folder, "ROUTE_LOG": str(Path(folder) / "route.jsonl"),
                   "LEARNING_BASELINES": str(Path(folder) / "baselines.jsonl")}
            for script, arg in (("route_log.py", "report"), ("learning_baseline.py", "show")):
                r = subprocess.run([sys.executable, "-I", str(Path(folder) / "bin" / script), arg], capture_output=True, text=True, env=env, cwd=folder, timeout=60)
                self.assertEqual(r.returncode, 0, (script, r.stderr[-400:]))
                self.assertNotIn("ModuleNotFoundError", r.stderr)


if __name__ == "__main__":
    unittest.main()

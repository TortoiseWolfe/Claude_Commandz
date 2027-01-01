"""12 Dec 2026, board-unstick (Jonathan: "I still want to see the total and to know it's going down ... what's the pattern to keep them from getting stuck?").
Made-up lanes, made-up inbox text and a made-up home only: the four-label BLOCKED line, the count history, PARKED kept out of Blocked, the re-check wake
line and the tower alarm."""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import blocked_lanes as bl  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board as lane_board  # noqa: E402
import lane_board_next as n  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 12, 20, 0, tzinfo=ET)
DAY = 86400


class FourLabels(unittest.TestCase):
    LINE = ("BLOCKED | the guard refused the copy | Takes it: Jonathan. Moves it: run the one install command on NX-01. "
            "Link: https://github.com/example/repo/pull/9. Re-check: 15 Dec.")

    def test_a_report_with_the_four_labels_has_no_unknown(self):
        r = n.parse(self.LINE + "\n\nbody\n")
        self.assertEqual(r["who"], "Jonathan")
        self.assertEqual(r["next"], "run the one install command on NX-01")
        self.assertEqual(r["link"], "https://github.com/example/repo/pull/9")
        self.assertEqual(r["recheck"], "15 Dec")
        for key in ("who", "next", "link", "recheck"):
            self.assertNotIn("unknown", r[key].lower(), key)

    def test_the_step_for_jonathan_line_reads_the_same_labels(self):
        r = n.parse("STEP-FOR-JONATHAN | Takes it: Jonathan | Moves it: open the page and click Approve | Link: https://example.com/a | Re-check: 2026-12-15\n")
        self.assertEqual((r["who"], r["next"], r["recheck"]), ("Jonathan", "open the page and click Approve", "2026-12-15"))

    def test_a_placeholder_is_not_a_value_and_a_line_without_labels_is_still_unknown(self):
        r = n.parse("BLOCKED | x | Takes it: the hub. Moves it: unknown. Re-check: tbd.\n")
        self.assertEqual(r["who"], "the hub")
        self.assertEqual(r["recheck"], "")
        self.assertTrue(n.parse("BLOCKED | something is stuck\n")["next"].startswith("unknown"))


def lane(group="idle", line1="", age_days=1.0, **kw):
    row = {"group": group, "report_line1": line1, "report_time": NOW.timestamp() - age_days * DAY, "state": "idle", "live": False, "billing": "subscription"}
    row.update(kw)
    return row


class HeadlineCounts(unittest.TestCase):
    def test_parked_is_counted_apart_and_never_as_blocked(self):
        rows = [lane(line1="PARKED until Wed 16 Dec | Takes it: the hub"),
                lane(line1="BLOCKED | Takes it: Jonathan", age_days=2),
                lane(line1="BLOCKED (budget: parked until 9 Dec) | Takes it: the tower", age_days=9),
                lane(line1="BLOCKED (parked until 20 Dec) | Takes it: the tower"),
                lane(line1="BLOCKED (one test) | Takes it: nobody, it is dropped")]
        c = lane_board.headline_counts(rows, NOW.timestamp())
        self.assertEqual((c["blocked"], c["parked"], c["older"]), (2, 3, 0))

    def test_a_blocked_report_counts_at_every_age(self):
        rows = [lane(line1="BLOCKED | Takes it: x", age_days=d) for d in (1, 6.5, 8, 20)]
        c = lane_board.headline_counts(rows, NOW.timestamp())
        self.assertEqual((c["blocked"], c["older"]), (4, 0))

    def test_done_and_closed_lanes_are_not_counted(self):
        rows = [lane(line1="DONE | items 2"), lane(line1="CLOSED"), lane(line1="SUPERSEDED by x")]
        self.assertEqual(sum(lane_board.headline_counts(rows, NOW.timestamp()).values()), 0)


class History(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "history.tsv"
        self.base = dict(blocked=7, older=14, waiting=2, failed=71, parked=0)
        self.t0 = NOW.timestamp()

    def lines(self):
        return self.path.read_text().splitlines()

    def test_a_row_is_added_only_when_a_count_changes(self):
        lane_board.record_history(self.path, self.base, self.t0)
        lane_board.record_history(self.path, dict(self.base), self.t0 + 300)
        lane_board.record_history(self.path, dict(self.base), self.t0 + 600)
        self.assertEqual(len(self.lines()), 1)
        lane_board.record_history(self.path, dict(self.base, blocked=6), self.t0 + 900)
        self.assertEqual(len(self.lines()), 2)
        self.assertEqual(self.lines()[1].split("\t")[1:], ["6", "14", "2", "71", "0"])

    def test_rows_older_than_sixty_days_are_dropped(self):
        lane_board.record_history(self.path, self.base, self.t0 - 61 * DAY)
        lane_board.record_history(self.path, dict(self.base, blocked=5), self.t0 - 30 * DAY)
        rows = lane_board.record_history(self.path, dict(self.base, blocked=4), self.t0)
        self.assertEqual([c["blocked"] for _t_, c in rows], [5, 4])
        self.assertEqual(len(self.lines()), 2)

    def test_the_trend_says_yesterday_and_the_change(self):
        lane_board.record_history(self.path, dict(self.base, blocked=9), self.t0 - 2 * DAY)
        rows = lane_board.record_history(self.path, self.base, self.t0 - 600)
        t = lane_board.trend_block(rows, self.base, self.t0)["blocked"]
        self.assertEqual((t["now"], t["yesterday"], t["delta"], t["exact"]), (7, 9, -2, True))
        self.assertEqual(len(t["line"]), 14)
        self.assertEqual(t["line"][-1], 7)

    def test_a_history_younger_than_a_day_is_marked_not_exact(self):
        rows = lane_board.record_history(self.path, self.base, self.t0 - 3600)
        self.assertFalse(lane_board.trend_block(rows, self.base, self.t0)["blocked"]["exact"])

    def test_a_missing_or_garbled_file_starts_fresh(self):
        self.path.write_text("not\ta\trow\n")
        rows = lane_board.record_history(self.path, self.base, self.t0)
        self.assertEqual(len(rows), 1)


class Recheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lanes = Path(self.tmp.name) / "lanes"
        self.state = Path(self.tmp.name) / "recheck"
        self.lanes.mkdir()

    def lane(self, folder, line1, age_hours):
        d = self.lanes / folder
        d.mkdir()
        rep = d / "report.md"
        rep.write_text(line1 + "\n")
        t = NOW.timestamp() - age_hours * 3600
        os.utime(rep, (t, t))

    def due(self, now=NOW, mark=True):
        return bl.recheck_due(self.lanes, self.state, now, mark=mark)

    def test_a_past_recheck_date_makes_one_line_and_a_future_one_makes_none(self):
        self.lane("2026-12-10-a", "BLOCKED | Takes it: the hub. Moves it: restart. Re-check: 11 Dec.", 20)
        self.lane("2026-12-10-b", "BLOCKED | Takes it: the hub. Moves it: restart. Re-check: 20 Dec.", 20)
        out = self.due()
        self.assertEqual(out.count("\n"), 0)
        self.assertTrue(out.startswith("blocked re-check: 1 blocked lane due a second look"), out)
        self.assertIn("a (", out)
        self.assertNotIn("b (", out)

    def test_one_wake_per_lane_per_date_then_again_on_a_new_date(self):
        self.lane("2026-12-10-a", "BLOCKED | Takes it: the hub. Re-check: 11 Dec.", 20)
        self.assertTrue(self.due())
        self.assertEqual(self.due(), "")
        self.assertEqual(self.due(NOW + timedelta(hours=5)), "")
        self.lane("2026-12-12-a", "BLOCKED | Takes it: the hub. Re-check: 12 Dec.", 1)   # a newer report, a new date, same lane
        self.assertIn("a (", self.due())

    def test_with_no_date_the_lane_is_due_two_days_after_its_report(self):
        self.lane("2026-12-11-young", "BLOCKED | Takes it: the hub", 40)
        self.lane("2026-12-09-old", "BLOCKED | Takes it: the hub", 60)
        out = self.due()
        self.assertIn("old (", out)
        self.assertNotIn("young (", out)

    def test_a_date_named_in_other_words_wakes_on_that_date_not_on_day_two(self):
        """Issue 197: until, after and resets <date> count like a Re-check label; a future one does not wake early, a passed one wakes once."""
        self.lane("2026-12-12-future", "BLOCKED | Takes it: the hub. Moves it: restart. resets 20 Dec", 60)
        self.lane("2026-12-10-past", "BLOCKED | Takes it: the hub. Moves it: restart. until 11 Dec", 20)
        self.lane("2026-12-10-after", "BLOCKED | Takes it: the hub. after Dec 12", 20)
        out = self.due()
        self.assertIn("past (its named date, 11 Dec, has passed", out)
        self.assertIn("after (its named date, 12 Dec, has passed", out)
        self.assertNotIn("future (", out)
        self.assertEqual(self.due(), "")

    def test_a_first_run_does_not_wake_every_ancient_block(self):
        for i in range(12):
            self.lane("2026-11-%02d-x%d" % (i + 1, i), "BLOCKED | Takes it: the hub", 24 * 30)
        self.assertEqual(self.due(), "")

    def test_parked_lanes_are_not_rechecked_as_blocked(self):
        self.lane("2026-12-09-p", "PARKED until 16 Dec | Takes it: the hub", 80)
        self.assertEqual(self.due(), "")


class TowerAlarm(unittest.TestCase):
    def inbox(self, tower_day, waiting=3):
        lines = ["- [x] %s 09:00 | Hub: Tower note: [NCC-74656>NX-01] an old answer | done" % tower_day]
        lines += ["- [ ] 2026-11-30 10:%02d | Waiting on tower: item %d | [NX-01>NCC-74656] asked" % (i, i) for i in range(waiting)]
        lines.append("- [ ] 2026-12-01 10:00 | Job: something else entirely")
        return "\n".join(lines) + "\n"

    def test_silent_for_days_with_open_waits_prints_the_alarm(self):
        line = hd.tower_alarm_line(self.inbox("2026-12-08"), NOW)
        self.assertIn("Tower silent 4 days, 3 waiting", line)

    def test_a_recent_tower_line_is_quiet(self):
        self.assertIsNone(hd.tower_alarm_line(self.inbox("2026-12-11"), NOW))

    def test_nothing_waiting_is_quiet_and_so_is_a_missing_tower_line(self):
        self.assertIsNone(hd.tower_alarm_line(self.inbox("2026-12-01", waiting=0), NOW))
        self.assertIsNone(hd.tower_alarm_line("- [ ] 2026-11-30 10:00 | Waiting on tower: x | [NX-01>NCC-74656]\n", NOW))

    def test_the_newest_tower_line_counts_open_or_ticked(self):
        text = self.inbox("2026-12-01") + "- [ ] 2026-12-12 18:29 | Hub: Tower note: [NCC-74656>NX-01] fresh | x\n"
        self.assertIsNone(hd.tower_alarm_line(text, NOW))


if __name__ == "__main__":
    unittest.main()

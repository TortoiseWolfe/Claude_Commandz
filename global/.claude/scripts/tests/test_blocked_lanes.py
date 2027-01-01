"""blocked_lanes.py: the digest's Blocked lanes section, the "Takes it" check and the PARKED date reader (11 Dec 2026, "piling up 23 as blocked").

Every lane, report and date here is made up and sits in a temp folder; nothing reads the live lanes folder.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import blocked_lanes as bl  # noqa: E402
import hub_digest as hd  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 11, 20, 0, tzinfo=ET)
SCRIPT = HERE.parent / "blocked_lanes.py"


class Lanes(unittest.TestCase):
    """A made-up home with ~/.claude/state/lanes in it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.lanes = self.home / ".claude/state/lanes"
        self.lanes.mkdir(parents=True)
        self.addCleanup(self.tmp.cleanup)

    def lane(self, folder, line1, age_hours=1.0, body="", repo=None):
        d = self.lanes / folder
        d.mkdir()
        rep = d / "report.md"
        rep.write_text(line1 + "\n" + body)
        t = NOW.timestamp() - age_hours * 3600
        os.utime(rep, (t, t))
        if repo:
            name = folder[11:]
            with open(self.lanes / "index.tsv", "a") as fh:
                fh.write("\t".join([folder[:10], name, "/home/x/repos/" + repo, "sonnet", "subscription", "-", str(rep), "-"]) + "\n")
        return rep

    def rows(self):
        return bl.blocked_rows(self.lanes, NOW.timestamp())


class TakesIt(unittest.TestCase):
    def test_the_words_after_the_label_up_to_the_next_bar(self):
        self.assertEqual(bl.takes_it("BLOCKED 1:19 PM | digest | Takes it: the tower NCC-74656 | more"), "the tower NCC-74656")
        self.assertEqual(bl.takes_it("BLOCKED (budget) | Takes it: Jonathan"), "Jonathan")

    def test_no_label_no_owner(self):
        self.assertEqual(bl.takes_it("BLOCKED waiting on Jonathan's yes"), "")
        self.assertEqual(bl.takes_it(""), "")

    def test_a_placeholder_is_no_owner(self):
        for words in ("unknown", "nobody", "<who>", "TBD", "none"):
            self.assertEqual(bl.takes_it("BLOCKED | Takes it: " + words), "", words)

    def test_only_line_one_counts(self):
        self.assertEqual(bl.takes_it("BLOCKED x\nTakes it: Jonathan"), "")


class Rows(Lanes):
    def test_only_a_blocked_line_one_is_listed(self):
        self.lane("2026-12-10-a", "BLOCKED | Takes it: Jonathan")
        self.lane("2026-12-10-b", "DONE 3 items")
        self.lane("2026-12-10-c", "WORKING 2:00 PM | blocked on nothing")
        self.assertEqual([r["name"] for r in self.rows()], ["a"])

    def test_the_newest_folder_of_a_name_decides(self):
        self.lane("2026-12-01-x", "BLOCKED old", age_hours=240)
        self.lane("2026-12-09-x", "DONE 1 items", age_hours=48)
        self.assertEqual(self.rows(), [])
        self.lane("2026-12-01-y", "DONE 1 items", age_hours=240)
        self.lane("2026-12-09-y", "BLOCKED | Takes it: the hub", age_hours=48)
        self.assertEqual([r["name"] for r in self.rows()], ["y"])

    def test_client_and_co_op_first_then_oldest_first(self):
        self.lane("2026-12-10-zeta", "BLOCKED | Takes it: Jonathan", age_hours=100)
        self.lane("2026-12-10-alpha", "BLOCKED | Takes it: Jonathan", age_hours=50)
        self.lane("2026-12-10-coop-x", "BLOCKED | Takes it: Jonathan", age_hours=10)
        self.lane("2026-12-10-hosting", "BLOCKED | Takes it: Jonathan", age_hours=20, repo="harmonic-egg")
        self.lane("2026-12-10-cdx", "BLOCKED | Takes it: Jonathan", age_hours=30, repo="cd-nextcloud")
        self.assertEqual([r["name"] for r in self.rows()], ["cdx", "hosting", "coop-x", "zeta", "alpha"])

    def test_age_comes_from_the_report_file(self):
        self.lane("2026-12-10-a", "BLOCKED | Takes it: Jonathan", age_hours=72)
        self.assertAlmostEqual(self.rows()[0]["age_hours"], 72, places=1)

    def test_an_ended_lane_is_left_out_while_its_report_is_the_newest(self):
        rep = self.lane("2026-12-10-a", "BLOCKED | Takes it: Jonathan")
        over = {"a": {"as_of": rep.stat().st_mtime, "ended": "relaunched as a-2"}}
        self.assertEqual(bl.blocked_rows(self.lanes, NOW.timestamp(), over=over), [])
        over["a"]["as_of"] -= 500   # a newer report brings it back
        self.assertEqual(len(bl.blocked_rows(self.lanes, NOW.timestamp(), over=over)), 1)

    def test_a_lane_that_names_who_in_its_body_is_inferred(self):
        self.lane("2026-12-10-a", "BLOCKED the merge tool", body="Next: Jonathan to say yes to the install\n")
        r = self.rows()[0]
        self.assertEqual((r["takes"], r["who"]), ("", "Jonathan"))
        self.assertIn("takes it: Jonathan (inferred)", bl.row_line(r))

    def test_an_unreadable_one_says_so_and_still_lists(self):
        self.lane("2026-12-10-a", "BLOCKED")
        line = bl.row_line(self.rows()[0])
        self.assertIn("takes it: NOT STATED", line)


class Section(Lanes):
    def test_head_counts_and_over_48_flag(self):
        self.lane("2026-12-05-old", "BLOCKED | Takes it: Jonathan", age_hours=120)
        self.lane("2026-12-11-new", "BLOCKED the guard refused")
        lines = bl.section_lines(self.rows())
        self.assertTrue(lines[0].startswith("Blocked lanes: 2 | over 48 h: 1 | no \"Takes it\" on line 1: 1"), lines[0])
        self.assertIn("OVER 48 H", lines[1])
        self.assertNotIn("OVER 48 H", lines[2])
        self.assertEqual(len(lines), 3)

    def test_older_than_the_window_is_counted_not_listed(self):
        self.lane("2026-10-01-ancient", "BLOCKED", age_hours=24 * 60)
        self.lane("2026-12-10-recent", "BLOCKED | Takes it: Jonathan", age_hours=24)
        lines = bl.section_lines(self.rows())
        self.assertEqual(len(lines), 2)
        self.assertIn("1 older than 14 days not listed", lines[0])
        self.assertEqual(len(bl.section_lines(self.rows(), days=None)), 3)

    def test_ten_blocked_over_48_h_print_no_warning(self):
        for i in range(10):
            self.lane("2026-12-05-old%02d" % i, "BLOCKED | Takes it: Jonathan", age_hours=100 + i)
        lines = bl.section_lines(self.rows())
        self.assertFalse(any(l.startswith("WARNING") for l in lines))
        self.assertEqual(len(lines), 11)

    def test_more_than_ten_blocked_over_48_h_print_a_warning_and_list_those_first(self):
        self.lane("2026-12-11-fresh", "BLOCKED | Takes it: Jonathan", age_hours=2)
        for i in range(11):
            self.lane("2026-12-05-old%02d" % i, "BLOCKED | Takes it: Jonathan", age_hours=100 + i)
        self.lane("2026-12-11-client", "BLOCKED | Takes it: Jonathan", age_hours=3, repo="chattanooga-digital")
        lines = bl.section_lines(self.rows())
        self.assertTrue(lines[0].startswith("Blocked lanes: 13 | over 48 h: 11"), lines[0])
        self.assertTrue(lines[1].startswith("WARNING: 11 lanes have been blocked over 48 h"), lines[1])
        self.assertIn("no lane start is held", lines[1])
        self.assertEqual(len(lines), 2 + 13)
        listed = lines[2:]
        self.assertTrue(all("OVER 48 H" in l for l in listed[:11]), listed)
        self.assertFalse(any("OVER 48 H" in l for l in listed[11:]), listed)
        self.assertIn("fresh", listed[11] + listed[12])
        self.assertIn("client", listed[11] + listed[12])

    def test_the_warning_reaches_the_digest_section_and_changes_nothing_else(self):
        for i in range(11):
            self.lane("2026-12-05-old%02d" % i, "BLOCKED | Takes it: Jonathan", age_hours=100 + i)
        lines = bl.blocked_section(self.lanes, NOW.timestamp(), is_open=lambda name: True)
        self.assertEqual(sum(1 for l in lines if l.startswith("WARNING")), 1)

    def old_and_recent(self, recent):
        """`recent` lanes blocked over 48 h inside the 14 days, and 12 blocked longer ago than the 14 days."""
        for i in range(recent):
            self.lane("2026-12-05-new%02d" % i, "BLOCKED | Takes it: Jonathan", age_hours=100 + i)
        for i in range(12):
            self.lane("2026-11-01-old%02d" % i, "BLOCKED | Takes it: Jonathan", age_hours=24 * 30 + i)
        return self.rows()

    def test_the_warning_counts_the_same_rows_as_the_head_line(self):
        rows = self.old_and_recent(11)
        lines = bl.section_lines(rows)
        self.assertTrue(lines[0].startswith("Blocked lanes: 11 | over 48 h: 11 |"), lines[0])
        self.assertIn("12 older than 14 days not listed", lines[0])
        self.assertTrue(lines[1].startswith("WARNING: 11 lanes have been blocked over 48 h"), lines[1])
        everything = bl.section_lines(rows, days=None)
        self.assertTrue(everything[0].startswith("Blocked lanes: 23 | over 48 h: 23 |"), everything[0])
        self.assertTrue(everything[1].startswith("WARNING: 23 lanes have been blocked over 48 h"), everything[1])

    def test_old_reports_alone_never_reach_the_warning_limit(self):
        rows = self.old_and_recent(10)
        lines = bl.section_lines(rows)
        self.assertFalse(any(l.startswith("WARNING") for l in lines), lines[:2])
        self.assertIn("12 older than 14 days not listed", lines[0])
        self.assertEqual(len(lines), 11)
        self.assertTrue(bl.section_lines(rows, days=None)[1].startswith("WARNING: 22 lanes"))

    def test_none_is_a_head_line_with_zero(self):
        lines = bl.section_lines([])
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("Blocked lanes: 0"))

    def test_matches_a_loop_over_every_report(self):
        self.lane("2026-12-10-a", "BLOCKED | Takes it: Jonathan", age_hours=30)
        self.lane("2026-12-10-b", "BLOCKED x", age_hours=3)
        self.lane("2026-12-10-c", "DONE")
        looped = sorted(d.name[11:] for d in self.lanes.iterdir() if d.is_dir() and (d / "report.md").read_text().startswith("BLOCKED"))
        self.assertEqual(sorted(r["name"] for r in self.rows()), looped)


class Dropped(Lanes):
    """Hub job 5 (14 Dec 2026): a lane whose window closed while report line 1 is not DONE and names no holder is a dropped job."""

    def drops(self, open_names=()):
        return bl.dropped_rows(self.lanes, NOW.timestamp(), is_open=lambda n: n in open_names, over={})

    def test_a_closed_lane_with_an_unfinished_line_1_is_dropped(self):
        self.lane("2026-12-13-half", "WORKING 2:00 PM | building the thing", repo="r")
        self.lane("2026-12-13-failed", "FAILED: the engine ran out", repo="r")
        self.lane("2026-12-13-empty", "", repo="r")
        self.assertEqual(sorted(r["name"] for r in self.drops()), ["empty", "failed", "half"])

    def test_a_line_1_that_names_a_holder_or_an_end_is_not_dropped(self):
        for i, line in enumerate(("DONE 3 items", "QUEUE EMPTY", "BLOCKED | Takes it: Jonathan", "PARKED until 20 Dec: waiting",
                                  "STEP-FOR-JONATHAN https://x.test", "QUESTION which one")):
            self.lane("2026-12-13-l%d" % i, line, repo="r")
        self.assertEqual(self.drops(), [])

    def test_an_open_window_is_not_dropped(self):
        self.lane("2026-12-13-live", "WORKING 2:00 PM", repo="r")
        self.assertEqual(self.drops(open_names=("live",)), [])

    def test_a_lane_not_started_by_lane_sh_or_older_than_two_weeks_is_left_out(self):
        self.lane("2026-12-13-noindex", "WORKING")   # no index row
        self.lane("2026-11-20-old", "WORKING", age_hours=24 * 20, repo="r")
        self.assertEqual(self.drops(), [])

    def test_only_the_newest_folder_of_a_name_counts(self):
        self.lane("2026-12-10-again", "WORKING", repo="r")
        self.lane("2026-12-12-again", "DONE 1 item", repo="r")
        self.assertEqual(self.drops(), [])

    def test_a_lane_the_board_marked_ended_is_left_out(self):
        rep = self.lane("2026-12-13-ended", "WORKING", repo="r")
        over = {"ended": {"ended": True, "as_of": rep.stat().st_mtime}}
        self.assertEqual(bl.dropped_rows(self.lanes, NOW.timestamp(), is_open=lambda n: False, over=over), [])

    def test_the_lines_count_first_cap_the_list_and_say_how_many_more(self):
        for i in range(5):
            self.lane("2026-12-13-d%d" % i, "WORKING", age_hours=5 + i, repo="r")
        lines = bl.dropped_lines(self.drops(), shown=3)
        self.assertTrue(lines[0].startswith("Dropped lanes (window closed, report line 1 not DONE or held by anyone): 5"))
        self.assertEqual(len(lines), 1 + 3 + 1)
        self.assertEqual(lines[-1], "- and 2 more (blocked_lanes.py dropped)")
        self.assertEqual(bl.dropped_lines([]), [])

    def test_the_section_appends_the_dropped_lines_after_the_blocked_ones(self):
        self.lane("2026-12-13-b", "BLOCKED | Takes it: Jonathan", repo="r")
        self.lane("2026-12-13-half", "WORKING", repo="r")
        lines = bl.blocked_section(self.lanes, NOW.timestamp(), is_open=lambda n: False)
        self.assertTrue(lines[0].startswith("Blocked lanes: 1"))
        self.assertTrue(any(l.startswith("Dropped lanes") for l in lines))
        self.assertTrue(lines[-1].startswith("- half"))


class Parked(unittest.TestCase):
    def due(self, line1, now=NOW):
        return bl.parked_due(line1, now)

    def test_a_day_month_and_clock(self):
        self.assertEqual(self.due("BLOCKED (budget: parked until Wed 9 Dec 11 AM reset, his word) | x"), datetime(2026, 12, 9, 11, 0, tzinfo=ET))
        self.assertEqual(self.due("PARKED until Mon 14 Dec 2:30 PM"), datetime(2026, 12, 14, 14, 30, tzinfo=ET))

    def test_month_first_and_iso(self):
        self.assertEqual(self.due("PARKED until Dec 14"), datetime(2026, 12, 14, 9, 0, tzinfo=ET))
        self.assertEqual(self.due("PARKED until 2026-12-20 | waits"), datetime(2026, 12, 20, 9, 0, tzinfo=ET))

    def test_a_far_past_date_means_next_year_a_recent_one_stays_past(self):
        self.assertEqual(self.due("PARKED until 5 Jan").year, 2027)
        self.assertEqual(self.due("PARKED until 9 Dec").year, 2026)

    def test_a_date_far_ahead_with_no_year_was_last_year(self):
        jan = datetime(2027, 1, 1, 12, 0, tzinfo=ET)
        self.assertEqual(self.due("PARKED until 9 Dec", jan).year, 2026)
        self.assertEqual(self.due("PARKED until 5 Jan", jan).year, 2027)
        self.assertEqual(self.due("PARKED until 2027-12-09", jan).year, 2027)

    def test_not_a_park(self):
        self.assertIsNone(self.due("DONE 3 items"))
        self.assertIsNone(self.due("WORKING until 9 Dec"))
        self.assertIsNone(self.due("BLOCKED on Jonathan's pick"))
        self.assertIsNone(self.due("PARKED waiting for the hub"))
        self.assertIsNone(self.due("PARKED until someday"))

    def test_a_24_hour_clock_is_read_as_that_hour(self):
        # issue 271: 'PARKED until 2026-12-14 20:00' was read as 9:00 AM and woke the hub at once
        self.assertEqual(self.due("PARKED until 2026-12-14 20:00"), datetime(2026, 12, 14, 20, 0, tzinfo=ET))
        self.assertEqual(self.due("PARKED until 14 Dec 08:30 | waits"), datetime(2026, 12, 14, 8, 30, tzinfo=ET))

    def test_an_unreadable_clock_is_flagged_not_turned_into_nine_am(self):
        import contextlib
        import io
        for line in ("PARKED until 2026-12-14 25:00", "PARKED until 2026-12-14 20:75", "PARKED until 14 Dec 13 PM"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(self.due(line), line)
            self.assertIn("WARNING", err.getvalue(), line)

    def test_a_clock_far_away_is_not_the_parks_clock(self):
        self.assertEqual(self.due("PARKED until 14 Dec | the 2 PM call is separate").hour, 9)


class Cli(Lanes):
    def run_cli(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)

    def test_check_refuses_blocked_without_takes_it(self):
        rep = self.lane("2026-12-11-a", "BLOCKED the guard refused")
        r = self.run_cli("check", str(rep))
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("REFUSE"))

    def test_check_passes_with_takes_it_and_for_other_words(self):
        full = "BLOCKED 9:00 AM | x. Takes it: the hub. Moves it: run the install. Link: https://example.test/p. Re-check: 16 Dec"
        self.assertEqual(self.run_cli("check", str(self.lane("2026-12-11-a", full))).returncode, 0)
        self.assertEqual(self.run_cli("check", str(self.lane("2026-12-11-b", "DONE 1 items"))).returncode, 0)
        parked = "BLOCKED 9:00 AM | x. Takes it: Jonathan. Moves it: pick the plan. parked until 16 Dec"
        self.assertEqual(self.run_cli("check", str(self.lane("2026-12-11-c", parked))).returncode, 0)

    def test_check_names_each_missing_label(self):
        """Issue 195: a taker alone is not enough; the line must also say what moves it and when the hub looks again."""
        cases = {
            "BLOCKED 9:00 AM | x | Takes it: the hub": ["Moves it", "Re-check"],
            "BLOCKED 9:00 AM | x. Takes it: the hub. Moves it: run the install": ["Re-check"],
            "BLOCKED 9:00 AM | x. Takes it: the hub. Moves it: run the install. Re-check: soon": ["Re-check"],
            "BLOCKED 9:00 AM | x. Moves it: run the install. Re-check: 16 Dec": ["Takes it"],
            "BLOCKED 9:00 AM | x. Takes it: the hub. Re-check: 16 Dec": ["Moves it"],
        }
        for n, (line, want) in enumerate(cases.items()):
            r = self.run_cli("check", str(self.lane("2026-12-11-m%d" % n, line)))
            self.assertEqual(r.returncode, 1, line)
            for label in want:
                self.assertIn(label, r.stdout, line)
            for label in {"Takes it", "Moves it", "Re-check"} - set(want):
                self.assertNotIn('"%s' % label, r.stdout, line)

    def test_hub_rows_lists_only_blocked_lanes_the_hub_nx01_or_the_tower_takes(self):
        """Issue 196: the rows /prep must work itself; Jonathan's rows, parked lanes and other words are not listed."""
        self.lane("2026-12-11-hub", "BLOCKED 9:00 AM | x. Takes it: the hub. Moves it: run the install. Re-check: 16 Dec")
        self.lane("2026-12-11-nx", "BLOCKED 9:00 AM | x. Takes it: NX-01. Moves it: restart docker")
        self.lane("2026-12-11-tower", "BLOCKED 9:00 AM | x | Takes it: the tower NCC-74656")
        self.lane("2026-12-11-notj", "BLOCKED 9:00 AM | x. Takes it: not Jonathan, the hub. Moves it: merge it")
        self.lane("2026-12-11-jon", "BLOCKED 9:00 AM | x. Takes it: Jonathan. Moves it: pick")
        self.lane("2026-12-11-jonhub", "BLOCKED 9:00 AM | x. Takes it: Jonathan, then the hub")
        self.lane("2026-12-11-park", "PARKED 9:00 AM | until 16 Dec. Takes it: the hub")
        self.lane("2026-12-11-none", "BLOCKED 9:00 AM | x")
        r = self.run_cli("hub-rows", "--lanes-dir", str(self.lanes))
        self.assertEqual(r.returncode, 0, r.stderr)
        names = [ln.split(" | ")[0] for ln in r.stdout.splitlines()]
        self.assertEqual(sorted(names), ["- hub", "- notj", "- nx", "- tower"])
        hub = [ln for ln in r.stdout.splitlines() if ln.startswith("- hub ")][0]
        self.assertIn('unverified): "run the install"', hub)
        self.assertIn("re-check: 16 Dec", hub)

    def test_hub_rows_says_none_when_nothing_is_the_hubs(self):
        self.lane("2026-12-11-jon", "BLOCKED 9:00 AM | x. Takes it: Jonathan")
        self.assertEqual(self.run_cli("hub-rows", "--lanes-dir", str(self.lanes)).stdout.strip(), "none")

    def test_check_error_on_a_missing_file(self):
        self.assertEqual(self.run_cli("check", str(self.lanes / "none.md")).returncode, 2)

    def test_parked_prints_a_row_for_the_deadlines_list(self):
        rep = self.lane("2026-12-02-band-sync", "BLOCKED (budget: parked until Wed 9 Dec 11 AM reset) | Takes it: the tower")
        r = self.run_cli("parked", str(rep), "2026-12-02-band-sync", "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rid, due, name, nxt = r.stdout.rstrip("\n").split("\t")
        self.assertEqual((rid, due), ("parked-band-sync-20261209", "2026-12-09T11:00-05:00"))
        self.assertIn("band-sync", name)
        self.assertIn("restart lane", nxt)

    def test_parked_exit_codes(self):
        self.assertEqual(self.run_cli("parked", str(self.lane("2026-12-11-a", "DONE 1 items")), "a").returncode, 1)
        self.assertEqual(self.run_cli("parked", str(self.lane("2026-12-11-b", "PARKED until someday")), "b").returncode, 3)

    def test_section_prints_the_lines(self):
        self.lane("2026-12-11-a", "BLOCKED x | Takes it: Jonathan")
        r = self.run_cli("section", "--lanes-dir", str(self.lanes), "--now", NOW.isoformat())
        self.assertEqual(r.returncode, 0)
        self.assertIn("Blocked lanes: 1", r.stdout)


class InTheDigest(unittest.TestCase):
    NOW_NAIVE = datetime(2026, 12, 11, 20, 0)

    def sections(self, blocked):
        return hd.build_sections(roadmap_body="", lane_status="", lanes_dir="/nonexistent", inbox_text="", git_log="", tidy_text="", budget="",
                                 now=self.NOW_NAIVE, blocked=blocked)

    def test_it_sits_right_after_the_deadlines(self):
        secs = self.sections(["Blocked lanes: 1 | x", "- a | 3 h | takes it: Jonathan | next: y"])
        titles = [t for t, _ in hd.build_sections(roadmap_body="", lane_status="", lanes_dir="/nonexistent", inbox_text="", git_log="", tidy_text="",
                                                  budget="", now=self.NOW_NAIVE, deadlines=["- none"], blocked=["Blocked lanes: 0"])]
        self.assertTrue(titles[0].startswith("Deadlines"))
        self.assertTrue(titles[1].startswith("Blocked lanes"))
        self.assertTrue(any(t.startswith("Blocked lanes") for t, _ in secs))

    def test_no_section_when_not_asked(self):
        self.assertFalse(any(t.startswith("Blocked lanes") for t, _ in self.sections(None)))

    def test_the_size_cap_never_cuts_its_lines(self):
        rows = ["Blocked lanes: 30 | over 48 h: 20"] + ["- lane-%d | %d d OVER 48 H | takes it: Jonathan | next: %s" % (i, i, "word " * 8) for i in range(30)]
        secs = self.sections(rows) + [("Notes waiting for this hub (40)", ["- note %d %s" % (i, "y" * 100) for i in range(40)])]
        full = hd.render(secs, self.NOW_NAIVE, "NX-01", 10 ** 6)
        page = hd.render(secs, self.NOW_NAIVE, "NX-01", len(full.encode()) - 1500)
        for i in range(30):
            self.assertIn("- lane-%d |" % i, page)
        self.assertIn("cut to fit the page", page)   # the notes gave way instead

    def test_the_live_page_grows_by_a_little_and_stays_under_the_hard_cap(self):
        self.assertLess(hd.CAP_DEFAULT, hd.PAGE_HARD_CAP)


if __name__ == "__main__":
    unittest.main()

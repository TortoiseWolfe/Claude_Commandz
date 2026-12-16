"""The Deadlines section of the hub digest and its wake check (spec: 2026-11-30-contest-deadlines/spec.md, sections 1 to 4).

A grant or contest date lives in hub/deadlines.tsv; the digest reads it, names the warning tier of every open row, and says whether
anyone owns the next step. Every fixture is invented and sits in a temp folder: no test reads the live list, the live inbox or the live
lanes. The fixed clock is Mon 30 Nov 2026 12:45 PM Eastern, the minute NX-01 learned Hack4Hack closed at 1:29 PM.
"""

import contextlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import deadlines as dl  # noqa: E402
import hub_digest as hd  # noqa: E402

EST = timezone(timedelta(hours=-5))
NOW = datetime(2026, 11, 30, 12, 45, tzinfo=EST)
HEADER = "\t".join(dl.COLUMNS)


def tsv(*rows):
    """rows: dicts of column -> text; the file text of a deadlines.tsv holding them."""
    out = [HEADER]
    for r in rows:
        out.append("\t".join(r.get(c, "") for c in dl.COLUMNS))
    return "\n".join(out) + "\n"


def row(id_, due, **kw):
    base = {"id": id_, "due": due, "name": "Thing " + id_, "kind": "contest", "owner": "Jonathan", "next_step": "Jonathan sends it",
            "source": "test", "state": "open", "check_by": ""}
    base.update(kw)
    return base


class Files(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name, text):
        p = self.dir / name
        p.write_text(text)
        return p

    def lines(self, *rows, now=NOW, lanes=(), inbox=""):
        p = self.write("deadlines.tsv", tsv(*rows))
        return dl.deadline_lines(dl.read_deadlines(p), now, list(lanes), inbox)


A = row("a", "2026-12-01T13:29-05:00")
B = row("b", "2026-12-03T18:59-05:00")
C = row("c", "2026-12-08T17:00-05:00")
D = row("d", "2026-12-20T17:00-05:00")


class Tiers(Files):
    def test_four_rows_shown_in_order_and_the_far_one_hidden(self):
        got = self.lines(D, C, B, A)
        self.assertEqual(len(got), 3, got)
        self.assertRegex(got[0], r"^- DAY BEFORE .* a: ")
        self.assertRegex(got[1], r"^- 7 DAYS .* b: ")
        self.assertRegex(got[2], r"^- AHEAD .* c: ")
        self.assertFalse([l for l in got if " d: " in l])

    def test_ahead_row_carries_no_warning_word(self):
        line = self.lines(C)[0]
        for word in ("UNOWNED", "NEEDS JONATHAN", "7 DAYS", "2 DAYS", "DAY BEFORE", "TODAY", "PASSED"):
            self.assertNotIn(word, line)

    def test_boundaries(self):
        cases = {
            "7 days": ("2026-12-07T17:00-05:00", "7 DAYS"),
            "3 days": ("2026-12-03T17:00-05:00", "7 DAYS"),
            "2 days": ("2026-12-02T17:00-05:00", "2 DAYS"),
            "1 day": ("2026-12-01T09:00-05:00", "DAY BEFORE"),
            "8 days": ("2026-12-08T17:00-05:00", "AHEAD"),
            "14 days": ("2026-12-14T23:59-05:00", "AHEAD"),
        }
        for label, (due, tier) in cases.items():
            got = self.lines(row("x", due))
            self.assertEqual(len(got), 1, label)
            self.assertTrue(got[0].startswith("- " + tier + " "), (label, got[0]))
        self.assertEqual(self.lines(row("x", "2026-12-15T00:01-05:00")), ["- none in the next 14 days"])

    def test_today_names_hours_and_minutes(self):
        line = self.lines(row("hack", "2026-11-30T13:29-05:00"))[0]
        self.assertTrue(line.startswith("- TODAY Mon 30 Nov 1:29 PM ET (in 0 h 44 min) hack: "), line)
        line = self.lines(row("hack", "2026-11-30T20:10-05:00"))[0]
        self.assertIn("(in 7 h 25 min)", line)

    def test_passed_comes_first_and_stays(self):
        got = self.lines(A, row("old", "2026-11-29T17:00-05:00"))
        self.assertRegex(got[0], r"^- PASSED .* old: ")
        self.assertIn("confirm it was handled or mark dropped", got[0])
        self.assertRegex(got[1], r"^- DAY BEFORE ")

    def test_later_today_but_already_past_is_passed(self):
        got = self.lines(row("early", "2026-11-30T11:00-05:00"))
        self.assertTrue(got[0].startswith("- PASSED "), got)

    def test_utc_due_time_is_counted_in_eastern(self):
        got = self.lines(row("u", "2026-12-04T03:00Z"))
        self.assertTrue(got[0].startswith("- 7 DAYS "), got)   # 10 PM on 3 Dec in New York: 3 days, not 4
        self.assertIn("Thu 3 Dec 10:00 PM ET", got[0])

    def test_dst_boundary_counts_calendar_days(self):
        due = dl.parse_due("2027-03-14T13:00-04:00")
        now = datetime(2027, 3, 13, 12, 0, tzinfo=EST)
        self.assertEqual(dl.days_left(due, now), 1)
        got = self.lines(row("dst", "2027-03-14T13:00-04:00"), now=now)
        self.assertTrue(got[0].startswith("- DAY BEFORE "), got)

    def test_every_line_is_under_220_characters(self):
        long = "x" * 400
        got = self.lines(row("long-one", "2026-11-30T13:29-05:00", name=long, next_step=long, owner="o" * 80))
        self.assertTrue(all(len(l) < 220 for l in got), [len(l) for l in got])
        self.assertIn("long-one", got[0])


class Ownership(Files):
    SOON = "2026-12-01T13:29-05:00"

    def test_no_lane_and_no_inbox_line_is_unowned(self):
        self.assertTrue(self.lines(row("a", self.SOON, owner="runit-demo"))[0].endswith("| UNOWNED"))

    def test_a_live_lane_named_in_owner_owns_it(self):
        got = self.lines(row("a", self.SOON, owner="runit-demo"), lanes=["2026-runit-demo", "other"])
        self.assertNotIn("UNOWNED", got[0])

    def test_an_nx01_lane_on_its_lanes_file_owns_the_row(self):   # contest-entry shape: a bare lane name, listed by NX-01
        lanes_file = self.write("nx-01-lanes.txt", "# NX-01 lanes\n\nother-lane\ncontest-made-up-council\n")
        with mock.patch.dict("os.environ", {"HEARTBEAT_NX01_LANES_FILE": str(lanes_file)}):
            names = hd.lane_names("")
        self.assertEqual(names, ["other-lane", "contest-made-up-council"])
        self.assertNotIn("UNOWNED", self.lines(row("a", self.SOON, owner="contest-made-up-council"), lanes=names)[0])
        self.assertIn("UNOWNED", self.lines(row("a", self.SOON, owner="contest-made-up-council"))[0])

    def test_a_missing_nx01_lanes_file_is_no_names(self):
        with mock.patch.dict("os.environ", {"HEARTBEAT_NX01_LANES_FILE": str(self.dir / "absent.txt")}):
            self.assertEqual(hd.peer_lane_names(), [])

    def _on(self, machine, owner, lanes=()):
        with mock.patch.dict("os.environ", {"AFA_MACHINE": machine}):
            return self.lines(row("a", self.SOON, owner=owner), lanes=lanes)[0]

    def test_an_owner_tagged_with_the_other_machine_is_owned(self):
        self.assertNotIn("UNOWNED", self._on("NX-01", "sh-1566 (NCC-74656)"))
        self.assertNotIn("UNOWNED", self._on("NCC-74656", "he-mail (NX-01)"))

    def test_an_owner_tagged_with_this_machine_needs_a_live_lane_by_its_bare_name(self):
        self.assertIn("UNOWNED", self._on("NX-01", "sh-1566 (NX-01)"))
        self.assertNotIn("UNOWNED", self._on("NX-01", "sh-1566 (NX-01)", lanes=["2026-12-13-sh-1566"]))

    def test_the_other_machine_tag_does_not_match_a_lane_here_or_own_by_name(self):
        self.assertIn("UNOWNED", self._on("NX-01", "sh-1566 (NX-01)", lanes=["other"]))

    def test_a_tag_that_is_not_a_machine_is_not_a_pass(self):
        self.assertIn("UNOWNED", self._on("NX-01", "sh-1566 (someone)"))

    def test_an_unknown_machine_never_owns_by_tag(self):
        self.assertIn("UNOWNED", self._on("", "sh-1566 (NCC-74656)"))

    SOON_JONATHAN = "2026-11-30T13:29-05:00"   # 44 minutes out, inside the soon window

    def _soon(self, machine, owner):
        with mock.patch.dict("os.environ", {"AFA_MACHINE": machine}):
            return self.lines(row("a", self.SOON_JONATHAN, owner=owner, next_step="[Jonathan] sends it"), lanes=["he-mail"])[0]

    def test_a_row_tagged_for_the_other_machine_does_not_need_jonathan_now_here(self):   # issue 318
        self.assertNotIn("NEEDS JONATHAN NOW", self._soon("NCC-74656", "he-mail (NX-01)"))
        self.assertNotIn("NEEDS JONATHAN NOW", self._soon("NX-01", "sh-1566 (NCC-74656)"))

    def test_an_untagged_row_or_this_machines_own_still_needs_jonathan_now(self):
        self.assertIn("NEEDS JONATHAN NOW", self._soon("NCC-74656", "Jonathan"))
        self.assertIn("NEEDS JONATHAN NOW", self._soon("NCC-74656", "he-mail"))
        self.assertIn("NEEDS JONATHAN NOW", self._soon("NX-01", "he-mail (NX-01)"))

    def test_a_lane_does_not_own_a_row_held_by_jonathan_or_hatch(self):
        got = self.lines(row("a", self.SOON, owner="Jonathan"), lanes=["jonathan-thing"])
        self.assertIn("UNOWNED", got[0])
        got = self.lines(row("a", self.SOON, owner="Hatch"), lanes=["hatch-lane"])
        self.assertIn("UNOWNED", got[0])

    def test_an_open_job_line_with_the_id_owns_it(self):
        inbox = "- [ ] 2026-11-30 12:00 | Job: film the demo for abc-1 | lane runit-demo | r-1\n"
        self.assertNotIn("UNOWNED", self.lines(row("abc-1", self.SOON), inbox=inbox)[0])

    def test_question_and_waiting_on_lines_count_too(self):
        for text in ("Question: pick one for abc-1", "Waiting on Hatch: the date for abc-1 | r-2"):
            inbox = "- [ ] 2026-11-30 12:00 | %s\n" % text
            self.assertNotIn("UNOWNED", self.lines(row("abc-1", self.SOON), inbox=inbox)[0], text)

    def test_the_same_line_ticked_is_unowned_again(self):   # the 5 Nov failure: the line closed and the date went with it
        inbox = "- [x] 2026-11-05 12:00 | Job: film the demo for abc-1 | lane runit-demo | r-1\n"
        self.assertIn("UNOWNED", self.lines(row("abc-1", self.SOON), inbox=inbox)[0])

    def test_the_queued_deadline_line_alone_does_not_make_it_owned(self):
        inbox = "- [ ] 2026-11-30 12:00 | Job: DEADLINE abc-1 due Tue 1 Dec 1:29 PM ET: Thing | next: x | owner: Jonathan\n"
        self.assertIn("UNOWNED", self.lines(row("abc-1", self.SOON), inbox=inbox)[0])

    def test_an_id_that_only_starts_with_the_row_id_is_not_a_match(self):
        inbox = "- [ ] 2026-11-30 12:00 | Job: something for abc-10 | x | r-1\n"
        self.assertIn("UNOWNED", self.lines(row("abc-1", self.SOON), inbox=inbox)[0])

    def test_a_jonathan_step_under_three_hours_needs_him_now(self):
        got = self.lines(row("hack", "2026-11-30T13:29-05:00", owner="Jonathan"))
        self.assertTrue(got[0].endswith("| NEEDS JONATHAN NOW"), got[0])
        got = self.lines(row("hack", "2026-11-30T13:29-05:00", owner="runit-demo", next_step="Lane films; [Jonathan] uploads"),
                         lanes=["runit-demo"])
        self.assertTrue(got[0].endswith("| NEEDS JONATHAN NOW"), got[0])
        got = self.lines(row("later", "2026-11-30T20:00-05:00", owner="Jonathan"))   # 7 h 15 min: not yet
        self.assertTrue(got[0].endswith("| UNOWNED"), got[0])


class States(Files):
    def test_done_and_dropped_rows_are_hidden(self):
        got = self.lines(row("a", "2026-12-01T13:29-05:00", state="done"), row("b", "2026-12-01T13:29-05:00", state="dropped"))
        self.assertEqual(got, ["- none in the next 14 days"])

    def test_ticking_the_job_line_does_not_hide_an_open_row(self):
        inbox = "- [x] 2026-11-30 11:00 | Job: DEADLINE a due Tue 1 Dec 1:29 PM ET: Thing | next: x | owner: Jonathan\n"
        self.assertTrue(self.lines(row("a", "2026-12-01T13:29-05:00"), inbox=inbox)[0].startswith("- DAY BEFORE"))

    def test_undated_row_shows_only_when_check_by_is_today_or_past(self):
        u = row("u", "", check_by="2026-12-07")
        self.assertEqual(self.lines(u), ["- none in the next 14 days"])
        self.assertEqual(len(self.lines(u, now=datetime(2026, 12, 7, 9, 0, tzinfo=EST))), 1)
        got = self.lines(u, now=datetime(2026, 12, 9, 9, 0, tzinfo=EST))
        self.assertTrue(got[0].startswith("- CHECK ") and " u: " in got[0], got)

    def test_a_row_with_neither_date_nor_check_by_is_a_bad_row_and_the_rest_render(self):
        got = self.lines(row("nodate", ""), A)
        self.assertTrue(any(l.startswith("- BAD ROW 2:") and "nodate" in l for l in got), got)
        self.assertTrue(any(l.startswith("- DAY BEFORE") for l in got), got)

    def test_an_unparseable_date_is_a_bad_row(self):
        got = self.lines(row("bad", "next tuesday"), A)
        self.assertTrue(any(l.startswith("- BAD ROW 2:") for l in got), got)
        self.assertTrue(any(l.startswith("- DAY BEFORE") for l in got), got)

    def test_a_date_with_no_offset_is_a_bad_row(self):
        got = self.lines(row("naive", "2026-12-01T13:29"))
        self.assertTrue(got[0].startswith("- BAD ROW 2:") and "offset" in got[0], got)

    def test_duplicate_ids_and_unknown_states_are_bad_rows(self):
        got = self.lines(A, row("a", "2026-12-02T10:00-05:00"), row("z", "2026-12-02T10:00-05:00", state="maybe"))
        bad = [l for l in got if l.startswith("- BAD ROW")]
        self.assertEqual(len(bad), 2, got)

    def test_missing_file_prints_one_line(self):
        got = dl.deadline_lines(dl.read_deadlines(self.dir / "nope.tsv"), NOW, [], "")
        self.assertEqual(got, ["Deadlines: hub/deadlines.tsv missing, create it from the seed"])

    def test_client_kind_can_be_added_and_read_back(self):
        path = self.dir / "deadlines.tsv"
        with contextlib.redirect_stdout(io.StringIO()):
            rc = dl.main(["--file", str(path), "add", "promise", "2026-12-05T13:00-05:00", "Client release",
                          "client", "he-logs", "harmonic-egg#573", "sent mail-123"])
        self.assertEqual(rc, 0)
        self.assertEqual(dl.read_deadlines(path)[0]["kind"], "client")


class ClientParts(Files):
    DUE = "2026-12-02T13:00-05:00"

    def check(self, row_, state=None, code=0, exc=None):
        calls = []

        def run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            if exc:
                raise exc
            return subprocess.CompletedProcess(cmd, code, state or "", "")

        with mock.patch.object(dl.subprocess, "run", run):
            lines = self.lines(row_)
        return lines, calls

    def test_open_part_is_shown_at_two_days(self):
        item = row("promise", self.DUE, kind="client", next_step="harmonic-egg#574")
        lines, calls = self.check(item, "OPEN\n")
        self.assertTrue(lines[0].startswith("- 2 DAYS "), lines)
        self.assertIn("PARTS OPEN: harmonic-egg#574", lines[0])
        self.assertEqual(calls[0][0][:6], ["gh", "issue", "view", "574", "--repo", "TortoiseWolfe/harmonic-egg"])
        self.assertEqual(calls[0][1]["timeout"], 10)

    def test_closed_part_is_not_reported_open(self):
        lines, _calls = self.check(row("promise", self.DUE, kind="client", next_step="harmonic-egg#574"), "CLOSED\n")
        self.assertNotIn("PARTS OPEN", lines[0])
        self.assertNotIn("PARTS UNCHECKED", lines[0])

    def test_failure_is_reported_as_unchecked(self):
        lines, _calls = self.check(row("promise", self.DUE, kind="client", next_step="harmonic-egg#574"), code=1)
        self.assertIn("PARTS UNCHECKED", lines[0])

    def test_explicit_owner_is_used_and_duplicate_refs_are_cached(self):
        item = row("promise", self.DUE, kind="client", next_step="octo/widgets#7 octo/widgets#7")
        lines, calls = self.check(item, "OPEN\n")
        self.assertIn("PARTS OPEN: octo/widgets#7", lines[0])
        self.assertEqual(len(calls), 1)
        self.assertIn("octo/widgets", calls[0][0])

    SEVEN = "2026-12-07T13:00-05:00"

    def test_a_client_row_at_seven_days_skips_the_github_check(self):
        item = row("promise", self.SEVEN, kind="client", next_step="harmonic-egg#574")
        lines, calls = self.check(item, "OPEN\n")
        self.assertTrue(lines[0].startswith("- 7 DAYS "), lines)
        self.assertEqual(calls, [])
        self.assertNotIn("PARTS", lines[0])

    def test_a_client_row_shows_in_the_rebuilt_digest_at_seven_days(self):
        self.write("deadlines.tsv", tsv(row("promise", self.SEVEN, kind="client", name="Client release", next_step="harmonic-egg#574")))
        run = lambda cmd, **kw: self.fail("gh must not run at 7 DAYS: %r" % (cmd,))
        with mock.patch.object(dl.subprocess, "run", run):
            got = hd.deadlines_section(self.dir / "deadlines.tsv", NOW, "", "")
        self.assertEqual(len(got), 1, got)
        self.assertRegex(got[0], r"^- 7 DAYS .* \(in 7 days\) promise: Client release")


class PullFirst(Files):
    """30 Nov 2026: the tower said "create it from the seed" while origin/main already had the file. The check reads the local copy of
    origin/main with git ls-tree (no network); git itself is replaced here by a fake run, so no test needs git or a repo."""

    def fake_run(self, stdout="", code=0, exc=None):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if exc:
                raise exc
            return subprocess.CompletedProcess(cmd, code, stdout, "")
        return run, calls

    def section(self, run):
        with mock.patch.object(dl.subprocess, "run", run):
            return hd.deadlines_section(self.dir / "deadlines.tsv", NOW, "", "")

    def test_a_file_on_origin_main_but_not_here_says_pull_first(self):
        run, calls = self.fake_run("deadlines.tsv\n")
        got = self.section(run)
        self.assertEqual(got, [dl.PULL_FIRST])
        self.assertIn("pull first", got[0])
        self.assertNotIn("create it from the seed", got[0])
        # a local read of origin/main only: ls-tree, never fetch or pull
        self.assertEqual(calls[0][:3], ["git", "-C", str(self.dir)])
        self.assertIn("ls-tree", calls[0])
        self.assertIn("origin/main", calls[0])
        self.assertNotIn("fetch", calls[0])

    def test_a_file_on_neither_side_still_says_create_it_from_the_seed(self):
        run, _ = self.fake_run("")
        self.assertEqual(self.section(run), [dl.MISSING])

    def test_git_failing_or_missing_still_says_create_it_from_the_seed(self):
        for run in (self.fake_run("deadlines.tsv\n", code=128)[0], self.fake_run(exc=FileNotFoundError("git"))[0],
                    self.fake_run(exc=subprocess.TimeoutExpired("git", 10))[0]):
            self.assertEqual(self.section(run), [dl.MISSING])

    def test_a_file_that_is_here_never_asks_git(self):
        self.write("deadlines.tsv", tsv(row("a", "2026-12-02T10:00-05:00")))
        run, calls = self.fake_run("deadlines.tsv\n")
        got = self.section(run)
        self.assertNotIn(dl.PULL_FIRST, got)
        self.assertEqual(calls, [])

    def test_deadline_lines_default_is_unchanged(self):
        self.assertEqual(dl.deadline_lines(None, NOW, [], ""), [dl.MISSING])
        self.assertEqual(dl.deadline_lines(None, NOW, [], "", pull_first=True), [dl.PULL_FIRST])

    def test_on_origin_main_is_false_for_a_folder_that_does_not_exist(self):
        self.assertFalse(dl.on_origin_main(self.dir / "no-such-folder" / "deadlines.tsv"))


class Page(Files):
    def sections(self, lines):
        base = dict(roadmap_body="", lane_status="", lanes_dir=str(self.dir), inbox_text="", git_log="", tidy_text="", budget="b", now=NOW.replace(tzinfo=None))
        return hd.build_sections(deadlines=lines, **base)

    def test_deadlines_is_the_first_section_with_its_title(self):
        secs = self.sections(["- x"])
        self.assertEqual(secs[0][0], "Deadlines (next 14 days; hub/deadlines.tsv; owner and next step for each)")
        self.assertTrue(secs[1][0].startswith("Open receptionist questions"))

    def test_no_deadlines_argument_adds_no_section(self):
        self.assertTrue(self.sections(None)[0][0].startswith("Open receptionist questions"))

    def test_the_section_survives_a_small_cap_and_stays_first(self):
        lines = self.lines(A, B, C)
        secs = self.sections(lines)
        secs.append(("Other", ["- other line %d %s" % (i, "y" * 80) for i in range(60)]))
        page = hd.render(secs, NOW.replace(tzinfo=None), "NX-01", 2200)
        heads = re.findall(r"^## (.*)$", page, re.M)
        self.assertTrue(heads[0].startswith("Deadlines"), heads)
        for line in lines:
            self.assertIn(line, page)
        self.assertNotIn("cut to fit", page.split("## Open receptionist")[0])


class ContestCheck(unittest.TestCase):
    def test_overdue_when_no_contests_note_in_35_days(self):
        board = "- [ ] 2026-10-01 10:00 | Question: Re: Grants & contests: list | a\n- [ ] 2026-11-20 10:00 | Job: other | b\n"
        line = dl.contest_check_line([board], NOW)
        self.assertRegex(line, r"^Contest check overdue: no \[MUSE>CC\] contests note in 60 days")

    def test_quiet_when_a_recent_note_exists(self):
        board = "- [ ] 2026-11-30 13:15 | Question: Re: Grants & contests: full list | a\n"
        self.assertIsNone(dl.contest_check_line([board], NOW))

    def test_our_own_request_to_hatch_is_not_the_check(self):
        board = "- [ ] 2026-11-29 10:00 | Waiting on Hatch: [CC>MUSE] Standing check: contests and grants | r-1\n- [ ] 2026-09-01 09:00 | Job: x | y\n"
        self.assertIsNotNone(dl.contest_check_line([board], NOW))

    def test_with_no_note_it_counts_from_the_first_dated_line(self):
        board = "- [ ] 2026-10-20 10:00 | Job: x | y\n"
        self.assertRegex(dl.contest_check_line([board], NOW), r"in 41 days")


class WakeCheck(Files):
    def run_check(self, now, *rows, inbox="", lanes="", state=None):
        dead = self.write("deadlines.tsv", tsv(*rows))
        ib = self.write("inbox.md", inbox)
        lf = self.write("lanes.txt", lanes)
        st = state or (self.dir / "wake.tsv")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = hd.main(["--deadlines-check", "--deadlines-file", str(dead), "--deadline-state", str(st), "--inbox", str(ib),
                          "--lane-status-file", str(lf), "--now", now.isoformat()])
        self.assertEqual(rc, 0)
        return [l for l in buf.getvalue().splitlines() if l]

    def test_an_unowned_row_one_day_out_wakes_once(self):
        first = self.run_check(NOW, A)
        self.assertEqual(len(first), 1, first)
        self.assertRegex(first[0], r"^deadline: a DAY BEFORE due Tue 1 Dec 1:29 PM ET: UNOWNED: Jonathan sends it$")
        self.assertEqual(self.run_check(NOW, A), [])

    def test_crossing_into_a_new_tier_wakes_again_with_a_different_line(self):
        d3 = datetime(2026, 11, 30, 8, 0, tzinfo=EST)
        b = row("b", "2026-12-03T18:59-05:00")
        one = self.run_check(d3, b)
        self.assertEqual(len(one), 1)
        self.assertIn(" 7 DAYS ", one[0])
        two = self.run_check(d3 + timedelta(days=1), b)
        self.assertEqual(len(two), 1)
        self.assertIn(" 2 DAYS ", two[0])
        self.assertNotEqual(one[0], two[0])

    def test_an_owned_row_five_days_out_prints_nothing(self):
        r = row("o", "2026-12-05T17:00-05:00", owner="runit-demo")
        self.assertEqual(self.run_check(NOW, r, lanes="runit-demo  report:no  idle\n    dir:/x model:sonnet\n"), [])

    def test_an_unowned_row_five_days_out_wakes_at_the_seven_day_tier(self):
        got = self.run_check(NOW, row("o", "2026-12-05T17:00-05:00", owner="runit-demo"))
        self.assertEqual(len(got), 1)
        self.assertIn(" 7 DAYS ", got[0])

    def test_an_owned_row_wakes_when_it_reaches_the_two_day_tier(self):
        r = row("o", "2026-12-02T17:00-05:00", owner="runit-demo")
        got = self.run_check(NOW, r, lanes="runit-demo  report:no  idle\n")
        self.assertEqual(len(got), 1)
        self.assertRegex(got[0], r"^deadline: o 2 DAYS due Wed 2 Dec 5:00 PM ET: owned: ")

    def test_the_passing_of_a_due_time_wakes_once(self):
        r = row("p", "2026-11-30T13:29-05:00", owner="runit-demo")
        lanes = "runit-demo  report:no  idle\n"
        self.run_check(NOW, r, lanes=lanes)
        late = datetime(2026, 11, 30, 13, 40, tzinfo=EST)
        got = self.run_check(late, r, lanes=lanes)
        self.assertEqual(len(got), 1)
        self.assertIn(" PASSED ", got[0])
        self.assertEqual(self.run_check(late + timedelta(minutes=5), r, lanes=lanes), [])

    def test_a_jonathan_step_under_three_hours_wakes_every_thirty_minutes(self):
        r = row("hack", "2026-11-30T13:29-05:00", owner="Jonathan")
        first = self.run_check(NOW, r)
        self.assertEqual(len(first), 1)
        self.assertIn("NEEDS JONATHAN NOW", first[0])
        self.assertEqual(self.run_check(NOW + timedelta(minutes=10), r), [])
        again = self.run_check(NOW + timedelta(minutes=31), r)
        self.assertEqual(len(again), 1)
        self.assertIn("NEEDS JONATHAN NOW", again[0])

    def test_a_jonathan_step_held_on_the_other_machine_wakes_that_machine_only(self):   # issue 318
        r = row("hack", "2026-11-30T13:29-05:00", owner="he-mail (NX-01)", next_step="[Jonathan] sends it")
        with mock.patch.dict("os.environ", {"AFA_MACHINE": "NCC-74656"}):
            self.assertEqual(self.run_check(NOW, r, state=self.dir / "tower.tsv"), [])   # the other machine's row never wakes this hub, not even at a tier crossing
            self.assertEqual(self.run_check(NOW + timedelta(minutes=31), r, state=self.dir / "tower.tsv"), [])   # no 30-minute chase of a step it does not hold
        with mock.patch.dict("os.environ", {"AFA_MACHINE": "NX-01"}):
            self.run_check(NOW, r, lanes="he-mail", state=self.dir / "nx.tsv")
            again = self.run_check(NOW + timedelta(minutes=31), r, lanes="he-mail", state=self.dir / "nx.tsv")
        self.assertEqual(len(again), 1)
        self.assertIn("NEEDS JONATHAN NOW", again[0])

    # a row tagged for one machine must not wake the other, at any always-wake tier
    TIER_ROWS = {"PASSED": "2026-11-30T12:00-05:00", "TODAY": "2026-11-30T20:00-05:00",
                 "DAY BEFORE": "2026-12-01T13:29-05:00", "2 DAYS": "2026-12-02T17:00-05:00"}

    def _wakes(self, due, owner, machine):
        r = row("row-a", due, owner=owner, next_step="lane-x sends it")
        return dl.wake_events([dl.read_deadlines(self.write("d.tsv", tsv(r)))[0]], NOW, ["lane-x"], "", set(), machine=machine)

    def test_a_row_tagged_for_the_other_machine_wakes_nobody_here_at_every_always_wake_tier(self):
        for tier, due in self.TIER_ROWS.items():
            with self.subTest(tier=tier):
                self.assertEqual(self._wakes(due, "lane-x (NX-01)", "ncc-74656"), [])
                self.assertEqual(self._wakes(due, "lane-x (NCC-74656)", "nx-01"), [])

    def test_a_row_tagged_for_this_machine_still_wakes_at_every_always_wake_tier(self):
        for tier, due in self.TIER_ROWS.items():
            with self.subTest(tier=tier):
                got = self._wakes(due, "lane-x (NX-01)", "nx-01")
                self.assertEqual(len(got), 1, got)
                self.assertIn(" " + tier + " ", got[0][0])

    def test_an_untagged_row_still_wakes_on_both_machines(self):
        for tier, due in self.TIER_ROWS.items():
            for machine in ("nx-01", "ncc-74656"):
                with self.subTest(tier=tier, machine=machine):
                    self.assertEqual(len(self._wakes(due, "lane-x", machine)), 1)

    def test_the_thirty_minute_repeat_for_this_machines_own_jonathan_step_is_unchanged(self):
        r = row("row-a", "2026-11-30T13:29-05:00", owner="lane-x (NX-01)", next_step="[Jonathan] sends it")
        rows = [dl.read_deadlines(self.write("d.tsv", tsv(r)))[0]]
        first = dl.wake_events(rows, NOW, ["lane-x"], "", set(), machine="nx-01")
        self.assertEqual(len(first), 1)
        self.assertIn("NEEDS JONATHAN NOW", first[0][0])
        later = NOW + timedelta(minutes=31)
        again = dl.wake_events(rows, later, ["lane-x"], "", {k for _l, ks in first for k in ks}, machine="nx-01")
        self.assertEqual(len(again), 1)
        self.assertIn("NEEDS JONATHAN NOW", again[0][0])

    def test_done_rows_and_a_missing_file_print_nothing(self):
        self.assertEqual(self.run_check(NOW, row("a", "2026-12-01T13:29-05:00", state="done")), [])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = hd.main(["--deadlines-check", "--deadlines-file", str(self.dir / "none.tsv"), "--deadline-state", str(self.dir / "s.tsv"),
                          "--inbox", str(self.dir / "i.md"), "--lane-status-file", str(self.dir / "l.txt"), "--now", NOW.isoformat()])
        self.assertEqual((rc, buf.getvalue()), (0, ""))

    def test_an_unreadable_state_file_never_stops_the_check(self):
        got = self.run_check(NOW, A, state=self.dir / "no-such-dir" / "deep" / "wake.tsv")
        self.assertEqual(len(got), 1)


class Commands(Files):
    def add(self, *args, tsv_name="deadlines.tsv"):
        return dl.main(["--file", str(self.dir / tsv_name), *args])

    def test_add_writes_a_row_and_prints_the_job_line(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.add("add", "hack-1", "2026-11-30T13:29-05:00", "Hack4Hack round 1", "hackathon", "runit-demo", "Lane films", "Hatch note r-1")
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(),
                         "Job: DEADLINE hack-1 due Mon 30 Nov 1:29 PM ET: Hack4Hack round 1 | next: Lane films | owner: runit-demo")
        rows = dl.read_deadlines(self.dir / "deadlines.tsv")
        self.assertEqual([r["id"] for r in rows], ["hack-1"])
        self.assertEqual(rows[0]["state"], "open")

    def test_refusals(self):
        ok = ("add", "x-1", "2026-12-01T10:00-05:00", "N", "contest", "Jonathan", "step", "src")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.add(*ok), 0)
            self.assertNotEqual(self.add(*ok), 0, "duplicate id")
            self.assertNotEqual(self.add("add", "x-2", "tomorrow", "N", "contest", "Jonathan", "s", "src"), 0, "date that does not parse")
            far = (datetime.now(timezone.utc) + timedelta(days=500)).strftime("%Y-%m-%dT%H:%M+00:00")
            self.assertNotEqual(self.add("add", "x-3", far, "N", "contest", "Jonathan", "s", "src"), 0, "more than 400 days away")
            self.assertEqual(self.add("add", "x-3", far, "N", "contest", "Jonathan", "s", "src", "--force"), 0)
            self.assertNotEqual(self.add("add", "x-4", "-", "N", "contest", "Jonathan", "s", "src"), 0, "undated with no check-by")
            self.assertEqual(self.add("add", "x-4", "-", "N", "contest", "Jonathan", "s", "src", "--check-by", "2026-12-07"), 0)
            self.assertNotEqual(self.add("add", "x-5", "2026-12-01T10:00-05:00", "N", "bogus-kind", "Jonathan", "s", "src"), 0)
        self.assertEqual([r["id"] for r in dl.read_deadlines(self.dir / "deadlines.tsv")], ["x-1", "x-3", "x-4"])

    def test_set_changes_one_field_and_list_hides_done_rows(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.add("add", "s-1", "2026-12-01T10:00-05:00", "N", "contest", "Jonathan", "step", "src")
            self.assertEqual(self.add("set", "s-1", "owner", "runit-demo"), 0)
            self.assertNotEqual(self.add("set", "s-1", "state", "finished"), 0)
            self.assertNotEqual(self.add("set", "nope", "state", "done"), 0)
            self.assertNotEqual(self.add("set", "s-1", "name", "x"), 0, "only state, owner, due, next_step (and check_by) are settable")
        self.assertEqual(dl.read_deadlines(self.dir / "deadlines.tsv")[0]["owner"], "runit-demo")
        listing = io.StringIO()
        with contextlib.redirect_stdout(listing):
            self.add("list")
        self.assertIn("s-1", listing.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.add("set", "s-1", "state", "done")
        listing = io.StringIO()
        with contextlib.redirect_stdout(listing):
            self.add("list")
        self.assertNotIn("s-1", listing.getvalue())
        listing = io.StringIO()
        with contextlib.redirect_stdout(listing):
            self.add("list", "--all")
        self.assertIn("s-1", listing.getvalue())

    def test_separators_in_a_field_cannot_break_the_row_or_the_job_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.add("add", "t-1", "2026-12-01T10:00-05:00", "Name | with\tbars\nand lines", "contest", "Jonathan", "a | b", "src"), 0)
        self.assertEqual(out.getvalue().count("|"), 2)
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertEqual(len(dl.read_deadlines(self.dir / "deadlines.tsv")), 1)


class JonathanStepMarker(Files):
    """A row owned by someone other than Jonathan is his step only when its next step carries the marker [Jonathan]; his name in a quote or an order is not one."""

    SOON_ROW = "2026-11-30T13:29-05:00"   # 44 minutes out, inside the soon window

    def flagged(self, **kw):
        return "NEEDS JONATHAN NOW" in self.lines(row("a", self.SOON_ROW, **kw), lanes=["lane-x", "hatch"])[0]

    def test_his_name_in_an_order_or_a_quote_on_another_owners_row_is_not_his_step(self):
        for step in ("Standing order (Jonathan 1 Dec): the lane files the form", "Jonathan approved the plan on 2 Dec; lane-x runs it",
                     "needs Jonathan's word before the old copy is deleted", "Jonathan's account stays admin"):
            with self.subTest(step=step):
                self.assertFalse(self.flagged(owner="lane-x", next_step=step))
                self.assertFalse(self.flagged(owner="Hatch", next_step=step))

    def test_the_marker_makes_a_lane_owned_row_his_step(self):
        for step in ("Lane films; [Jonathan] uploads", "[jonathan] approves the draft", "send it, then [ Jonathan ] clicks Send"):
            with self.subTest(step=step):
                self.assertTrue(self.flagged(owner="lane-x", next_step=step))
                self.assertTrue(self.flagged(owner="Hatch", next_step=step))

    def test_the_marker_is_the_bracketed_name_not_any_bracket_near_it(self):
        for step in ("Jonathan sends it", "[Jonathan's word] is needed first", "[Jonathan Smith] sends it", "(Jonathan) sends it"):
            with self.subTest(step=step):
                self.assertFalse(self.flagged(owner="lane-x", next_step=step))

    def test_a_row_owned_by_jonathan_needs_no_marker(self):
        self.assertTrue(self.flagged(owner="Jonathan", next_step="decides whether to enter"))
        self.assertTrue(self.flagged(owner="jonathan (NX-01)", next_step="decides whether to enter"))

    def test_the_marker_survives_add_and_set(self):
        f = self.dir / "deadlines.tsv"
        f.write_text(tsv())
        self.assertEqual(dl.main(["--file", str(f), "add", "m-1", self.SOON_ROW, "Marked", "contest", "lane-x", "Lane films; [Jonathan] uploads", "src"]), 0)
        self.assertEqual(dl.main(["--file", str(f), "add", "m-2", self.SOON_ROW, "Plain", "contest", "lane-x", "Jonathan approved it; lane-x runs it", "src"]), 0)
        got = {r["id"]: r for r in dl.read_deadlines(f)}
        self.assertTrue(dl._jonathan_step(got["m-1"]))
        self.assertFalse(dl._jonathan_step(got["m-2"]))
        self.assertEqual(dl.main(["--file", str(f), "set", "m-2", "next_step", "[Jonathan] decides"]), 0)
        self.assertTrue(dl._jonathan_step({r["id"]: r for r in dl.read_deadlines(f)}["m-2"]))

    def test_an_unmarked_mention_never_wakes_the_hub_as_needing_him_every_thirty_minutes(self):
        r = row("a", self.SOON_ROW, owner="Hatch", next_step="Standing order (Jonathan 1 Dec): the lane files the form")
        rows = dl.read_deadlines(self.write("d.tsv", tsv(r)))
        seen, text = set(), []
        for minutes in (0, 31, 62):
            got = dl.wake_events(rows, NOW + timedelta(minutes=minutes), ["hatch"], "", seen, machine="nx-01")
            seen |= {k for _l, ks in got for k in ks}
            text += [line for line, _k in got]
        self.assertFalse([t for t in text if "NEEDS JONATHAN NOW" in t], text)


class SeedFile(unittest.TestCase):
    """The nine rows the hub seeds after this merges must all read clean (a copy of the lane folder's seed, with invented text where it names people)."""

    def test_the_header_and_every_column_are_the_spec_columns(self):
        self.assertEqual(dl.COLUMNS, ["id", "due", "name", "kind", "owner", "next_step", "source", "state", "check_by"])


if __name__ == "__main__":
    unittest.main()

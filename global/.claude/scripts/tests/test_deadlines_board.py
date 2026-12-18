"""The board subcommand of deadlines.py (one pinned issue listing every open contest, grant, hackathon, campaign and application) and LATE PREP in the digest lines.

No network: the GitHub side is an in-memory fake handed to the code, and the one test of the real gh wrapper gives it a runner that records the commands.
Every row is invented. The fixed clock is Fri 18 Dec 2026 12:00 PM Eastern.
"""

import contextlib
import io
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import deadlines as dl  # noqa: E402

EST = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=EST)
HEADER = "\t".join(dl.COLUMNS)


def row(id_, due, **kw):
    base = {"id": id_, "due": due, "name": "Thing " + id_, "kind": "contest", "owner": "demo-lane", "next_step": "demo-lane drafts the entry",
            "source": "test", "state": "open", "check_by": ""}
    base.update(kw)
    return base


def tsv(*rows):
    return "\n".join([HEADER] + ["\t".join(r.get(c, "") for c in dl.COLUMNS) for r in rows]) + "\n"


FIXTURE = [
    row("short-film", "2026-12-28T23:59-05:00", name="Short Film Contest"),                                                    # 10 days out, not READY
    row("seed-grant", "2027-02-01T17:00-05:00", kind="grant", name="Seed Grant", owner="grant-lane"),                           # far out
    row("art-app", "2026-12-30T12:00-05:00", kind="application", name="Art Residency", owner="app-lane",
        next_step="[READY] packet built; [Jonathan] signs the form and presses submit"),                                         # inside 14 days but READY, one step his
    row("game-jam", "", kind="hackathon", name="Game Jam", owner="Hatch", next_step="watch for the date", check_by="2026-12-21"),   # no date yet
    row("fund-drive", "2026-12-20T12:00-05:00", kind="campaign", name="Fund Drive", owner="Jonathan", next_step="launch the page"),  # his own row, 2 days out
    row("old-contest", "2026-12-10T12:00-05:00", name="Old Contest"),                                                          # passed, still open
    row("freeze", "2026-12-24T12:00-05:00", kind="internal", name="Our freeze"),                                                # not a board kind
    row("client-job", "2026-12-24T12:00-05:00", kind="client", name="A client promise"),                                       # not a board kind
    row("shut", "2026-12-24T12:00-05:00", name="Finished Contest", state="done"),                                                # done
]


class FakeIssues:
    """An in-memory stand-in for the one issue; counts every call."""

    def __init__(self, existing=None, fail=False, pin_fails=False):
        self.issue = existing   # (number, body) or None
        self.fail, self.pin_fails = fail, pin_fails
        self.calls = []

    @property
    def text(self):
        return self.issue[1] if self.issue else ""

    def _boom(self, what):
        self.calls.append(what)
        if self.fail:
            raise RuntimeError("gh is down")

    def find(self, title):
        self._boom("find")
        assert title == dl.BOARD_TITLE
        return self.issue

    def create(self, title, body):
        self._boom("create")
        self.issue = (7, body)
        return 7

    def edit(self, number, body):
        self._boom("edit")
        self.issue = (number, body)

    def pin(self, number):
        self.calls.append("pin")
        if self.pin_fails:
            raise RuntimeError("no pin rights")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.list = self.dir / "deadlines.tsv"
        self.his = self.dir / "his.tsv"
        import os
        os.environ["DEADLINES_HIS_STATE"] = str(self.his)   # add and set read the day-ready file from here, never from the live state folder
        self.addCleanup(os.environ.pop, "DEADLINES_HIS_STATE", None)
        self.list.write_text(tsv(*FIXTURE))

    def body(self, now=NOW):
        rows = dl.read_deadlines(self.list)
        return dl.render_board(rows, now, dl.read_his_days(self.his))[0]

    def board(self, issues, now=NOW):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dl.main(["--file", str(self.list), "board", "--his-state", str(self.his)], issues=issues, now=now)
        return rc, buf.getvalue()

    def cells(self, body, rid):
        lines = [l for l in body.splitlines() if l.startswith("|") and "(%s)" % rid in l]
        self.assertEqual(len(lines), 1, "%s should be on the board once" % rid)
        return [c.strip() for c in lines[0].strip("|").split("|")]


class BoardOutput(Base):
    def test_only_open_rows_of_the_five_kinds_are_listed_soonest_first(self):
        body = self.body()
        ids = [l.split("(", 1)[1].split(")", 1)[0] for l in body.splitlines() if l.startswith("| ") and "(" in l.split("|")[1]]
        self.assertEqual(ids, ["old-contest", "fund-drive", "short-film", "art-app", "seed-grant", "game-jam"])
        for left_out in ("freeze", "client-job", "shut"):
            self.assertNotIn(left_out, body)

    def test_columns_name_closes_prep_by_owner_state_and_his_steps(self):
        body = self.body()
        self.assertIn("| Name | Closes | Prep by | Owner | State of prep | His steps (day ready) |", body)
        name, closes, prep_by, owner, state, his = self.cells(body, "short-film")
        self.assertEqual((name, closes, prep_by, owner, state, his), ("Short Film Contest (short-film)", "Mon 28 Dec 11:59 PM ET", "Mon 14 Dec", "demo-lane", "LATE PREP", ""))
        self.assertEqual(self.cells(body, "seed-grant")[2:5], ["Mon 18 Jan", "grant-lane", "in prep"])   # closes 1 Feb minus 14 days

    def test_prep_by_is_fourteen_days_before_the_closing_day_in_eastern_time(self):
        rows = [row("late-night", "2027-01-15T03:00+00:00", name="UTC date")]   # 14 Jan 10 PM Eastern
        self.list.write_text(tsv(*rows))
        self.assertEqual(self.cells(self.body(), "late-night")[2], "Thu 31 Dec")

    def test_a_ready_row_is_not_late_and_shows_the_step_only_he_can_take_with_its_day(self):
        cells = self.cells(self.body(), "art-app")
        self.assertEqual(cells[4], "READY")
        self.assertIn("signs the form and presses submit (ready 2026-12-18)", cells[5])

    def test_a_row_he_owns_shows_the_whole_step_and_a_lane_row_with_no_marker_shows_none(self):
        body = self.body()
        self.assertIn("launch the page (ready 2026-12-18)", self.cells(body, "fund-drive")[5])
        self.assertEqual(self.cells(body, "short-film")[5], "")

    def test_a_passed_open_row_and_an_undated_row_say_so(self):
        body = self.body()
        self.assertTrue(self.cells(body, "old-contest")[4].startswith("PASSED"))
        name, closes, prep_by, owner, state, his = self.cells(body, "game-jam")
        self.assertEqual((closes, prep_by, state), ("no date yet (look again Mon 21 Dec)", "-", "no date"))

    def test_the_summary_counts_and_the_section_is_closed(self):
        body = self.body()
        self.assertIn("<details><summary>Open rows: 6 (2 LATE PREP, 2 waiting on Jonathan)</summary>", body)
        self.assertNotIn("<details open", body)

    def test_a_pipe_in_a_name_cannot_break_the_table(self):
        self.list.write_text(tsv(row("p-1", "2027-03-01T12:00-05:00", name="A | B")))
        self.assertEqual(len(self.cells(self.body(), "p-1")), 6)

    def test_an_empty_list_and_a_bad_row(self):
        self.list.write_text(tsv(row("only-internal", "2026-12-24T12:00-05:00", kind="internal"), row("bad", "tomorrow")))
        body = self.body()
        self.assertIn("none open", body)
        self.assertIn("1 row(s) of the list do not read", body)

    def test_print_shows_the_body_and_never_calls_github(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = dl.main(["--file", str(self.list), "board", "--print", "--his-state", str(self.his)], issues=FakeIssues(fail=True), now=NOW)
        self.assertEqual(rc, 0)
        self.assertIn("Short Film Contest", buf.getvalue())


class Idempotence(Base):
    def test_the_first_run_creates_and_pins_the_issue_and_the_second_changes_nothing(self):
        gh = FakeIssues()
        rc, out = self.board(gh)
        self.assertEqual((rc, out.strip()), (0, "board: created issue 7"))
        self.assertEqual(gh.calls, ["find", "create", "pin"])
        first = gh.text
        gh.calls.clear()
        rc, out = self.board(gh)
        self.assertEqual((rc, out.strip()), (0, "board: issue 7 unchanged"))
        self.assertEqual(gh.calls, ["find"], "no edit call when the body is the same")
        self.assertEqual(gh.text, first)

    def test_a_later_day_keeps_the_day_a_step_became_ready(self):
        gh = FakeIssues()
        self.board(gh)
        later = NOW + timedelta(days=1)
        self.board(gh, now=later)   # the body changes (days move), the ready day must not
        self.assertIn("(ready 2026-12-18)", self.cells(gh.text, "fund-drive")[5])

    def test_github_returning_the_body_with_windows_line_ends_is_still_unchanged(self):
        gh = FakeIssues()
        self.board(gh)
        gh.issue = (7, gh.text.replace("\n", "\r\n").rstrip() + "\r\n\r\n")
        gh.calls.clear()
        self.assertIn("unchanged", self.board(gh)[1])
        self.assertNotIn("edit", gh.calls)

    def test_a_change_in_the_list_edits_the_issue_once(self):
        gh = FakeIssues()
        self.board(gh)
        self.list.write_text(tsv(*FIXTURE, row("new-one", "2027-03-01T12:00-05:00", name="Brand New")))
        gh.calls.clear()
        self.assertIn("updated issue 7", self.board(gh)[1])
        self.assertEqual(gh.calls, ["find", "edit"])
        self.assertIn("Brand New", gh.text)

    def test_a_pin_that_fails_only_warns(self):
        gh = FakeIssues(pin_fails=True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc, out = self.board(gh)
        self.assertEqual(rc, 0)
        self.assertIn("not pinned", err.getvalue())


class AddAndSetCallTheBoard(Base):
    def run_cmd(self, argv, gh):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dl.main(["--file", str(self.list)] + argv, issues=gh, now=NOW)
        return rc, out.getvalue(), err.getvalue()

    def test_add_and_set_leave_the_issue_matching_the_file(self):
        gh = FakeIssues()
        rc, _o, _e = self.run_cmd(["add", "new-grant", "2027-03-01T12:00-05:00", "New Grant", "grant", "g-lane", "lane drafts", "test"], gh)
        self.assertEqual(rc, 0)
        self.assertIn("New Grant", gh.text)
        rc, _o, _e = self.run_cmd(["set", "new-grant", "owner", "other-lane"], gh)
        self.assertEqual(rc, 0)
        self.assertIn("other-lane", gh.text)
        rc, _o, _e = self.run_cmd(["set", "new-grant", "state", "done"], gh)
        self.assertNotIn("New Grant", gh.text)

    def test_a_failed_github_call_warns_and_add_and_set_still_succeed(self):
        gh = FakeIssues(fail=True)
        rc, out, err = self.run_cmd(["add", "x-grant", "2027-03-01T12:00-05:00", "X Grant", "grant", "g-lane", "lane drafts", "test"], gh)
        self.assertEqual(rc, 0)
        self.assertIn("Job: DEADLINE x-grant", out)
        self.assertIn("warning: the board issue was not updated", err)
        rc, _o, err = self.run_cmd(["set", "x-grant", "owner", "somebody"], gh)
        self.assertEqual(rc, 0)
        self.assertIn("warning", err)
        self.assertEqual(dl.read_deadlines(self.list)[-1]["owner"], "somebody", "the file change is kept")

    def test_a_list_that_is_not_the_real_one_never_reaches_github_unless_a_fake_is_given(self):
        calls = []
        original = dl.GhIssues
        dl.GhIssues = lambda *a, **k: calls.append("real") or FakeIssues()
        self.addCleanup(setattr, dl, "GhIssues", original)
        rc, _o, _e = self.run_cmd(["set", "short-film", "owner", "someone"], None)
        self.assertEqual((rc, calls), (0, []))

    def test_the_off_switch(self):
        gh = FakeIssues()
        import os
        os.environ["DEADLINES_NO_BOARD"] = "1"
        self.addCleanup(os.environ.pop, "DEADLINES_NO_BOARD", None)
        self.run_cmd(["set", "short-film", "owner", "someone"], gh)
        self.assertEqual(gh.calls, [])

    def test_a_failed_board_command_itself_exits_nonzero(self):
        rc, _out = self.board(FakeIssues(fail=True))
        self.assertEqual(rc, 1)


class GhCommands(unittest.TestCase):
    """The real wrapper, with a runner that records the commands and answers like gh."""

    def make(self, answers):
        seen = []

        def runner(argv, stdin=None):
            seen.append((argv, stdin))
            return answers.pop(0)
        return dl.GhIssues("owner/repo", runner), seen

    def test_find_matches_the_exact_title_then_reads_the_body(self):
        gh, seen = self.make([(0, '[{"number": 3, "title": "Deadlines: contests"}, {"number": 9, "title": "%s"}]' % dl.BOARD_TITLE, ""), (0, "the body\n", "")])
        self.assertEqual(gh.find(dl.BOARD_TITLE), (9, "the body\n"))
        self.assertEqual(seen[0][0][:6], ["gh", "issue", "list", "--repo", "owner/repo", "--state"])
        self.assertEqual(seen[1][0][:4], ["gh", "issue", "view", "9"])

    def test_find_with_no_match_is_none_and_create_reads_the_number_from_the_url(self):
        gh, seen = self.make([(0, "[]", ""), (0, "https://github.com/owner/repo/issues/42\n", "")])
        self.assertIsNone(gh.find(dl.BOARD_TITLE))
        self.assertEqual(gh.create("T", "BODY"), 42)
        self.assertEqual(seen[1][1], "BODY")
        self.assertIn("--body-file", seen[1][0])

    def test_a_failing_gh_raises_with_its_words(self):
        gh, _ = self.make([(1, "", "HTTP 401: bad credentials")])
        with self.assertRaises(RuntimeError) as ctx:
            gh.find("T")
        self.assertIn("bad credentials", str(ctx.exception))


class LatePrep(Base):
    """A fixture row 10 days out whose prep is not READY shows LATE PREP in the Deadlines section, on the line that says PASSED once the day is gone."""

    def lines(self, *rows, now=NOW):
        self.list.write_text(tsv(*rows))
        return dl.deadline_lines(dl.read_deadlines(self.list), now, ["demo-lane"], "")

    def test_a_row_ten_days_out_without_ready_shows_late_prep(self):
        got = self.lines(row("short-film", "2026-12-28T23:59-05:00"))
        self.assertEqual(len(got), 1)
        self.assertIn("AHEAD", got[0])
        self.assertTrue(got[0].endswith("| LATE PREP"), got[0])

    def test_a_ready_row_ten_days_out_shows_none(self):
        got = self.lines(row("art-app", "2026-12-28T23:59-05:00", next_step="[ready] packet built"))
        self.assertNotIn("LATE PREP", got[0])

    def test_it_sits_beside_the_ownership_flag_and_never_replaces_it(self):
        got = self.lines(row("short-film", "2026-12-19T12:00-05:00", owner="nobody-lane"))
        self.assertTrue(got[0].endswith("| LATE PREP | UNOWNED"), got[0])

    def test_a_row_more_than_fourteen_days_out_is_not_shown_at_all(self):
        self.assertEqual(self.lines(row("far", "2027-01-20T12:00-05:00")), ["- none in the next 14 days"])

    def test_the_passed_tier_still_prints_passed_and_not_late_prep(self):
        got = self.lines(row("gone", "2026-12-17T12:00-05:00"))
        self.assertTrue(got[0].startswith("- PASSED"), got[0])
        self.assertNotIn("LATE PREP", got[0])

    def test_only_the_five_prep_kinds_get_the_flag(self):
        for kind in ("internal", "client", "pitch"):
            with self.subTest(kind=kind):
                self.assertNotIn("LATE PREP", self.lines(row("k", "2026-12-28T23:59-05:00", kind=kind))[0])
        for kind in ("contest", "grant", "hackathon", "campaign", "application"):
            with self.subTest(kind=kind):
                self.assertIn("LATE PREP", self.lines(row("k", "2026-12-28T23:59-05:00", kind=kind))[0])

    def test_the_line_stays_under_220_characters(self):
        got = self.lines(row("long", "2026-12-28T23:59-05:00", name="N" * 200, next_step="S" * 300))
        self.assertLessEqual(len(got[0]), dl.LINE_MAX)
        self.assertIn("LATE PREP", got[0])

    def test_the_flag_is_in_the_evaluated_item_too(self):
        self.list.write_text(tsv(row("short-film", "2026-12-28T23:59-05:00")))
        _bad, items = dl.evaluate(dl.read_deadlines(self.list), NOW, ["demo-lane"], "")
        self.assertTrue(items[0]["late_prep"])


if __name__ == "__main__":
    unittest.main()

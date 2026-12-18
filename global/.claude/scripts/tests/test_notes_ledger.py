"""The notes ledger (notes_ledger.py) and the stale-aware `open` read in muse_poll_record.sh.

Every board, lane folder and report here is invented and lives in a throwaway folder; nothing touches the live ~/.claude/state.
The state of an item comes from facts a script can check (a lane folder, its report line 1, a pull request, a done note), so
these tests build those facts and check the word that comes out, and check that words in a note change nothing."""

import hashlib
import os
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import notes_ledger as nl  # noqa: E402

REC = str(SCRIPTS / "muse_poll_record.sh")
LEDGER = str(SCRIPTS / "notes_ledger.py")
NOW = "2026-11-07 09:00"

BOARD = """- [ ] 2026-11-07 08:31 | Job: ear-check the Sample take | due: 2026-11-07 1:00 PM | e-1111111
- [ ] 2026-11-07 08:00 | Job: write the weekly digest, lane digestwork | detail | e-2222222
- [ ] 2026-11-07 07:00 | Job: fix the thing, the lane needed is not made yet | detail | e-3333333
- [ ] 2026-11-06 12:00 | Job: being built right now, honest | detail | e-4444444
- [ ] 2026-11-05 10:00 | Job: wait on the stuck one, lane stuckwork | detail | e-5555555
- [ ] 2026-11-04 10:00 | Job: finished one, lane donework | detail | e-6666666
- [ ] 2026-11-03 10:00 | Job: closed by a note | detail | e-7777777
  - 2026-11-06 done: yes, shipped
- [ ] 2026-10-10 09:00 | Question: an old open one | his call | e-8888888
- [ ] 2026-10-10 09:00 | Hub: old but a new note touched it | detail | e-9999999
  - 2026-11-06 10:00 hub: still wanted
- [ ] 2026-11-20 09:00 | Job: far off, due: 2026-11-09 | detail | e-1010101
- [x] 2026-11-02 09:00 | Job: already ticked | done | e-1212121
"""


def write_lane(lanes, name, line1=None):
    d = Path(lanes) / name
    d.mkdir(parents=True)
    if line1 is not None:
        (d / "report.md").write_text(line1 + "\n\nbody\n")
    return d


def make_item(text, notes=()):
    return nl.Item(["- [ ] " + text + "\n"] + [n + "\n" for n in notes])


def never(*_a):
    raise AssertionError("the resolver must not be asked here")


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(fresh_dir(self))
        self.board = self.d / "hub-inbox.md"
        self.board.write_text(BOARD)
        self.lanes = self.d / "lanes"
        self.lanes.mkdir()

    def cli(self, *args, **env):
        e = dict(os.environ, HOME=str(self.d))
        e.pop("HUB_INBOX", None)
        e.pop("MUSE_INBOX", None)
        e.update(env)
        return subprocess.run(["python3", "-I", LEDGER, *args, "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
                               "--now", NOW, "--no-net"], capture_output=True, text=True, env=e, timeout=60)

    def states(self):
        now = datetime.strptime(NOW, "%Y-%m-%d %H:%M")
        folders = nl.lane_folders(self.lanes)
        out = {}
        for it in nl.read_items(self.board):
            out[it.head.split("|")[-1].strip()] = nl.evaluate(it, now, folders, never, net=False)["state"]
        return out


class States(Base):
    def test_no_lane_stays_queued_whatever_the_line_says(self):
        s = self.states()
        self.assertEqual(s["e-3333333"], "QUEUED")  # says "lane needed", no such folder
        self.assertEqual(s["e-4444444"], "QUEUED")  # says "being built", no lane folder
        self.assertEqual(s["e-2222222"], "QUEUED")  # names lane digestwork, the folder is not there yet

    def test_a_lane_folder_makes_it_started(self):
        write_lane(self.lanes, "2026-11-07-digestwork", "WORKING")
        self.assertEqual(self.states()["e-2222222"], "STARTED")

    def test_a_lane_folder_with_no_report_is_started(self):
        write_lane(self.lanes, "2026-11-07-digestwork")
        self.assertEqual(self.states()["e-2222222"], "STARTED")

    def test_report_line_one_sets_done_and_blocked(self):
        write_lane(self.lanes, "2026-11-06-donework", "DONE PR 12 merged")
        write_lane(self.lanes, "2026-11-06-stuckwork", "BLOCKED the hub must ok it")
        s = self.states()
        self.assertEqual(s["e-6666666"], "DONE")
        self.assertEqual(s["e-5555555"], "BLOCKED")

    def test_step_for_jonathan_and_queue_empty(self):
        write_lane(self.lanes, "2026-11-06-stuckwork", "STEP-FOR-JONATHAN https://example.com/x")
        write_lane(self.lanes, "2026-11-06-donework", "QUEUE EMPTY")
        s = self.states()
        self.assertEqual(s["e-5555555"], "BLOCKED")
        self.assertEqual(s["e-6666666"], "DONE")

    def test_newest_folder_wins_when_a_name_was_reused(self):
        write_lane(self.lanes, "2026-11-01-donework", "DONE")
        write_lane(self.lanes, "2026-11-06-donework", "WORKING")
        self.assertEqual(self.states()["e-6666666"], "STARTED")

    def test_dated_folder_name_in_the_line_finds_it(self):
        write_lane(self.lanes, "2026-11-06-otherwork", "WORKING")
        it = make_item("Job: x 2026-11-06-otherwork was started")
        now = datetime(2026, 11, 7, 9, 0)
        self.assertEqual(nl.evaluate(it, now, nl.lane_folders(self.lanes), never, net=False)["state"], "STARTED")

    def test_a_done_note_makes_it_done(self):
        self.assertEqual(self.states()["e-7777777"], "DONE")

    def test_done_note_needs_the_word_done_after_the_dash(self):
        it = make_item("Job: x", ["  - 2026-11-06 undone, still going"])
        self.assertFalse(it.done_note())

    def test_pull_request_merged_is_done_open_is_started_unknown_stays_queued(self):
        now = datetime(2026, 11, 7, 9, 0)
        it = make_item("Job: ship TortoiseWolfe/example#42 today")
        self.assertEqual(nl.evaluate(it, now, [], lambda k, r, n: "merged")["state"], "DONE")
        self.assertEqual(nl.evaluate(it, now, [], lambda k, r, n: "open")["state"], "STARTED")
        self.assertEqual(nl.evaluate(it, now, [], lambda k, r, n: None)["state"], "QUEUED")
        self.assertEqual(nl.evaluate(it, now, [], lambda k, r, n: "closed")["state"], "QUEUED")

    def test_pull_request_url_and_commit_are_read(self):
        now = datetime(2026, 11, 7, 9, 0)
        seen = []

        def res(kind, repo, ref):
            seen.append((kind, repo, ref))
            return "exists" if kind == "commit" else "open"

        nl.evaluate(make_item("Job: see https://github.com/acme/widgets/pull/7"), now, [], res)
        e = nl.evaluate(make_item("Job: landed acme/widgets@abc1234def"), now, [], res)
        self.assertIn(("pr", "acme/widgets", "7"), seen)
        self.assertIn(("commit", "acme/widgets", "abc1234def"), seen)
        self.assertEqual(e["state"], "STARTED")

    def test_no_net_never_asks_github(self):
        now = datetime(2026, 11, 7, 9, 0)
        e = nl.evaluate(make_item("Job: ship acme/widgets#9"), now, [], never, net=False)
        self.assertEqual(e["state"], "QUEUED")

    def test_old_evidence_is_stamped(self):
        lane = write_lane(self.lanes, "2026-11-01-digestwork", "WORKING")
        old = datetime(2026, 11, 3, 9, 0).timestamp()
        os.utime(lane / "report.md", (old, old))
        it = make_item("Job: x, lane digestwork")
        e = nl.evaluate(it, datetime(2026, 11, 7, 9, 0), nl.lane_folders(self.lanes), never, net=False)
        self.assertEqual(e["state"], "STARTED")
        self.assertIn("evidence 96 h old", e["evidence"])


class Deadlines(Base):
    def due(self, text, created="2026-11-07 08:31"):
        return nl.parse_due(nl.Item(["- [ ] %s | Job: %s\n" % (created, text)]))

    def test_forms(self):
        self.assertEqual(self.due("go due: 2026-11-07 1:00 PM"), datetime(2026, 11, 7, 13, 0))
        self.assertEqual(self.due("go due: 2026-11-07 13:00"), datetime(2026, 11, 7, 13, 0))
        self.assertEqual(self.due("go due: 1 PM"), datetime(2026, 11, 7, 13, 0))
        self.assertEqual(self.due("go due: 12 AM"), datetime(2026, 11, 7, 0, 0))
        self.assertEqual(self.due("go due: 12 PM"), datetime(2026, 11, 7, 12, 0))
        self.assertEqual(self.due("go due: 2026-11-08"), datetime(2026, 11, 8, 17, 0))

    def test_written_out_dates_the_tower_uses(self):
        self.assertEqual(self.due("go due Sat 7 Nov 6 PM ET"), datetime(2026, 11, 7, 18, 0))
        self.assertEqual(self.due("go, due Sat 7 Nov 6:30 pm"), datetime(2026, 11, 7, 18, 30))
        self.assertEqual(self.due("go due Sat Nov 7, 6 PM"), datetime(2026, 11, 7, 18, 0))
        self.assertEqual(self.due("go due 7 November"), datetime(2026, 11, 7, 17, 0))
        self.assertEqual(self.due("go due Thu 5 Nov AM", created="2026-11-03 09:00"), datetime(2026, 11, 5, 12, 0))
        self.assertEqual(self.due("go due Thu 5 Nov PM", created="2026-11-03 09:00"), datetime(2026, 11, 5, 17, 0))
        self.assertEqual(self.due("go due 2nd Jan", created="2026-12-20 09:00"), datetime(2027, 1, 2, 17, 0))  # next year when the date is long past
        self.assertEqual(self.due("go due 7 Nov 2027 9 AM"), datetime(2027, 11, 7, 9, 0))

    def test_written_out_dates_that_are_not_deadlines(self):
        self.assertIsNone(self.due("go due Fri 7 Nov 6 PM"))       # 7 Nov 2026 is a Saturday: no deadline rather than a wrong one
        self.assertIsNone(self.due("go due 31 Feb"))
        self.assertIsNone(self.due("go due 7 Novelties"))
        self.assertIsNone(self.due("go due 7 Nov 13 PM"))             # an impossible hour: no deadline rather than a guess
        self.assertIsNone(self.due("the due date of 7 Nov"))

    def test_numeric_form_still_wins(self):
        self.assertEqual(self.due("go due: 2026-11-08 1 PM, not due 7 Nov"), datetime(2026, 11, 8, 13, 0))

    def test_not_a_deadline(self):
        self.assertIsNone(self.due("nothing to see"))
        self.assertIsNone(self.due("go due 3 things"))
        self.assertIsNone(self.due("go due: soon"))
        self.assertEqual(self.due("go due: 2026-11-08 12 items"), datetime(2026, 11, 8, 17, 0))

    def test_sample_shaped_item_is_at_risk_at_nine(self):
        r = self.cli("risk")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, r.stdout)
        self.assertTrue(lines[0].startswith("AT-RISK "))
        self.assertIn("ear-check", lines[0])
        self.assertIn("1:00 PM", lines[0])
        self.assertIn("4 h left", lines[0])

    def test_the_same_item_with_a_lane_is_started_and_not_at_risk(self):
        self.board.write_text("- [ ] 2026-11-07 08:31 | Job: ear-check the take, lane earcheck | due: 2026-11-07 1:00 PM | e-1\n")
        write_lane(self.lanes, "2026-11-07-earcheck", "WORKING")
        self.assertEqual(self.cli("risk").stdout, "")
        self.assertIn("STARTED", self.cli("ledger").stdout)

    def test_not_flagged_before_the_margin(self):
        self.board.write_text("- [ ] 2026-11-07 08:31 | Job: ear-check | due: 2026-11-07 1:00 PM | e-1\n")
        r = subprocess.run(["python3", "-I", LEDGER, "risk", "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
                            "--now", "2026-11-07 08:45", "--no-net"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout, "")  # 4 h 15 min left, margin is 4 h

    def test_a_deadline_set_days_ahead_uses_the_long_margin(self):
        # queued 2 Nov, due 12 Nov 5 PM: flags only within 24 h of the deadline
        self.board.write_text("- [ ] 2026-11-02 09:00 | Job: report | due: 2026-11-12 | e-1\n")
        run = lambda now: subprocess.run(["python3", "-I", LEDGER, "risk", "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
                                          "--now", now, "--no-net", "--stale-days", "30"], capture_output=True, text=True, timeout=60).stdout
        self.assertEqual(run("2026-11-11 16:00"), "")
        self.assertIn("AT-RISK", run("2026-11-11 17:30"))

    def test_overdue_and_queued_is_at_risk(self):
        self.board.write_text("- [ ] 2026-11-07 06:00 | Job: late | due: 2026-11-07 8:00 AM | e-1\n")
        out = self.cli("risk").stdout
        self.assertIn("overdue by", out)


class Stale(Base):
    def test_stale_rule_uses_head_date_and_newer_note_date(self):
        r = self.cli("stale")
        self.assertIn("an old open one", r.stdout)
        self.assertNotIn("old but a new note touched it", r.stdout)  # a 2026-11-06 note keeps it fresh
        self.assertNotIn("ear-check", r.stdout)

    def test_ledger_and_order_leave_stale_out_unless_asked(self):
        self.assertNotIn("an old open one", self.cli("ledger").stdout)
        self.assertIn("an old open one", self.cli("ledger", "--include-stale").stdout)
        self.assertNotIn("an old open one", self.cli("order").stdout)

    def test_counts_prints_numbers_never_line_text(self):
        r = self.cli("counts")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("open items: 10", r.stdout)
        self.assertIn("stale (older than 10 days, no change since): 1", r.stdout)
        self.assertIn("by state:", r.stdout)
        for word in ("ear-check", "Sample", "digest", "ticked"):
            self.assertNotIn(word, r.stdout)

    def test_a_line_without_a_readable_date_is_never_stale(self):
        it = nl.Item(["- [ ] not a date | Job: odd\n"])
        self.assertFalse(it.ok)  # not a board line at all, so it is not read


class Order(Base):
    def test_one_block_per_open_item_with_state_decision_deadline(self):
        self.board.write_text("- [ ] 2026-11-07 08:31 | Job: ear-check | due: 2026-11-07 1:00 PM | e-1\n  - 2026-11-07 08:40 decision: use the second take\n"
                              "- [ ] 2026-11-07 08:00 | Job: other | detail | e-2\n")
        out = self.cli("order").stdout
        blocks = [b for b in out.strip().split("\n\n") if b]
        self.assertEqual(len(blocks), 2)
        self.assertIn("STATE: AT-RISK", blocks[0])
        self.assertIn("decision already made: use the second take", blocks[0])
        self.assertIn("deadline: Sat 7 Nov 1:00 PM (4 h left)", blocks[0])
        self.assertIn("STATE: QUEUED", blocks[1])
        self.assertIn("decision already made: none recorded on the line", blocks[1])
        self.assertIn("deadline: none on the line", blocks[1])

    def test_filters(self):
        write_lane(self.lanes, "2026-11-06-donework", "DONE")
        self.assertEqual(len(self.cli("order", "--state", "DONE").stdout.strip().split("\n\n")), 2)  # lane done + done note
        self.assertIn("closed by a note", self.cli("order", "--match", "closed by").stdout)
        self.assertIn("no open items match", self.cli("order", "--owner", "Question").stdout)
        self.assertEqual(self.cli("order", "--limit", "1").stdout.count("STATE:"), 1)

    def test_done_item_says_close_it(self):
        self.assertIn("close it", self.cli("order", "--state", "DONE").stdout)

    def test_ledger_write_makes_a_snapshot_and_leaves_the_board_alone(self):
        snap = self.d / "ledger.txt"
        before = hashlib.sha256(self.board.read_bytes()).hexdigest()
        r = self.cli("ledger", "--write", str(snap))
        self.assertIn("wrote", r.stdout)
        self.assertTrue(snap.read_text().startswith("# Notes ledger"))
        self.assertEqual(hashlib.sha256(self.board.read_bytes()).hexdigest(), before)


class ReadOnly(Base):
    def test_no_command_changes_the_board(self):
        before = hashlib.sha256(self.board.read_bytes()).hexdigest()
        for cmd in (["counts"], ["stale"], ["ledger"], ["order"], ["risk"], ["order", "--include-stale"]):
            r = self.cli(*cmd)
            self.assertEqual(r.returncode, 0, "%s: %s" % (cmd, r.stderr))
        self.assertEqual(hashlib.sha256(self.board.read_bytes()).hexdigest(), before)

    def test_missing_board_is_not_a_crash(self):
        self.board.unlink()
        self.assertEqual(self.cli("counts").returncode, 0)
        self.assertEqual(self.cli("risk").stdout, "")


class OpenRead(Base):
    """muse_poll_record.sh open: the default read leaves stale items out, says how many, and --stale / --all show them."""

    def rec(self, *args):
        e = dict(os.environ, MUSE_STATE=str(self.d), HUB_TODAY="2026-11-07", HOME=str(self.d))
        e.pop("HUB_INBOX", None)
        e.pop("MUSE_INBOX", None)
        return subprocess.run(["bash", REC, *args], capture_output=True, text=True, env=e, timeout=60)

    def test_default_hides_stale_and_says_so(self):
        out = self.rec("open").stdout
        self.assertIn("ear-check", out)
        self.assertNotIn("an old open one", out)
        self.assertIn("old but a new note touched it", out)
        self.assertIn("1 stale open item(s) not shown", out)
        self.assertIn("open --stale", out)

    def test_stale_lists_only_stale(self):
        out = self.rec("open", "--stale").stdout
        self.assertIn("an old open one", out)
        self.assertNotIn("ear-check", out)

    def test_all_lists_both(self):
        out = self.rec("open", "--all").stdout
        self.assertIn("an old open one", out)
        self.assertIn("ear-check", out)
        self.assertNotIn("stale open item(s) not shown", out)

    def test_ticked_lines_are_never_in_open(self):
        self.assertNotIn("already ticked", self.rec("open", "--all").stdout)

    def test_the_default_limit_is_ten_days(self):
        """No HUB_STALE_DAYS: a line dated 11 days before today is stale, one dated exactly 10 days before is not."""
        self.board.write_text("- [ ] 2026-10-27 09:00 | Job: eleven days old | e-1\n"
                              "- [ ] 2026-10-28 09:00 | Job: ten days old | e-2\n"
                              "- [ ] 2026-10-29 09:00 | Job: nine days old | e-3\n")
        out = self.rec("open").stdout
        self.assertNotIn("eleven days old", out)
        self.assertIn("ten days old", out)
        self.assertIn("nine days old", out)
        self.assertIn("1 stale open item(s) not shown: older than 10 days", out)
        counts = subprocess.run(["python3", "-I", LEDGER, "counts", "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
                                 "--now", "2026-11-07 09:00", "--no-net"], capture_output=True, text=True, timeout=60,
                                env={k: v for k, v in os.environ.items() if k != "HUB_STALE_DAYS"}).stdout
        self.assertIn("stale (older than 10 days, no change since): 1", counts)

    def test_stale_days_can_be_changed(self):
        e = dict(os.environ, MUSE_STATE=str(self.d), HUB_TODAY="2026-11-07", HUB_STALE_DAYS="1", HOME=str(self.d))
        e.pop("HUB_INBOX", None)
        e.pop("MUSE_INBOX", None)
        out = subprocess.run(["bash", REC, "open"], capture_output=True, text=True, env=e, timeout=60).stdout
        # a 1-day limit: 5 Nov and 4 Nov lines go; 6 Nov stays; the 3 Nov line stays because its note is dated 6 Nov
        self.assertNotIn("wait on the stuck one", out)
        self.assertNotIn("finished one", out)
        self.assertIn("being built right now", out)
        self.assertIn("closed by a note", out)

    def test_the_ledger_commands_reach_the_script(self):
        for cmd in ("counts", "stale", "ledger", "order", "risk"):
            r = self.rec(cmd, "--no-net", "--lanes-dir", str(self.d / "lanes"))
            self.assertEqual(r.returncode, 0, "%s: %s" % (cmd, r.stderr))

class Expire(Base):
    """Expiry of routine machine lines (issue 29). A routine line is one a script writes with no person's words in it: a ScoutJob
    check-in, a "new job mail" line, a recovery note. Those close on their own after 7 days. Everything else (Jonathan's words, a
    client, money, a dated event) never closes on its own: the dry run lists it once it is over 30 days old and a person closes
    each with a reason. Closing ticks the box and says why and when; it never deletes."""
    # NOW is 2026-11-07 09:00, so a line dated 2026-10-31 09:00 is exactly 7 days old and stays; 2026-10-30 goes.
    EXP = """- [ ] 2026-10-20 20:00 | Job: ScoutJob check-in 8:00 PM: 2 changed, 0 stalled | move what read access allows | state.json
  - a machine note under it
- [ ] 2026-10-20 09:00 | Job: 3 new job mail in /x/lanes/scout/mail-jobs.md | for the ~/repos director: read the new rows | mailjobs-aa
- [ ] 2026-10-20 07:15 | Recovery on NX-01: down since Tue 20 Oct 1:11 AM, 2 thing(s) checked or brought back | record: /x/recovery/r.md
- [ ] 2026-11-05 20:00 | Job: ScoutJob check-in 8:00 PM: 1 changed, 0 stalled | move what read access allows | state.json
- [ ] 2026-10-31 09:00 | Job: ScoutJob check-in 9:00 AM: 1 changed, 0 stalled | exactly seven days old | state.json
- [ ] 2026-10-20 10:00 | Job: ScoutJob check-in 10:00 AM: 4 changed, 1 stalled [keep] | marked keep | state.json
- [ ] 2026-10-20 11:00 | Job: ScoutJob check-in 11:00 AM: 4 changed, 1 stalled | note below has a person's words | state.json
  - 2026-10-21 Jonathan said hold this one
- [ ] 2026-10-01 09:00 | Job: Sat 7 Nov window: ship the thing | plain old job with a date | e-0000001
- [ ] 2026-10-01 09:00 | Client mail: old client | detail | e-0000002
- [ ] 2026-10-01 09:00 | Question: old question | his call | e-0000003
- [ ] 2026-10-25 09:00 | Job: a plain job, 13 days old | under thirty days | e-0000004
- [x] 2026-10-01 09:00 | Job: ScoutJob check-in 8:00 AM: 0 changed, 0 stalled | already ticked | state.json
"""
    ROUTINE_GONE = ("2 changed, 0 stalled", "3 new job mail", "Recovery on NX-01")

    def setUp(self):
        super().setUp()
        self.board.write_text(self.EXP)

    def run_rec(self, *args, timeout=30):
        e = dict(os.environ, HUB_INBOX=str(self.board), HOME=str(self.d), MUSE_STATE=str(self.d))
        return subprocess.run(["bash", REC, "expire", *args, "--now", NOW], capture_output=True, text=True, env=e, timeout=timeout)

    def test_dry_run_counts_the_routine_lines_and_changes_nothing(self):
        before = self.board.read_text()
        r = self.cli("expire")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3 routine line(s) older than 7 days would expire", r.stdout)
        self.assertIn("ScoutJob check-in", r.stdout)
        self.assertIn("new job mail", r.stdout)
        self.assertIn("Recovery on", r.stdout)
        self.assertEqual(self.board.read_text(), before)

    def test_dry_run_lists_what_is_over_thirty_days_for_a_person(self):
        r = self.cli("expire")
        tail = r.stdout.split("older than 30 days")[1]
        for want in ("Sat 7 Nov window", "old client", "old question"):
            self.assertIn(want, tail)
        for nope in ("13 days old", "3 new job mail", "2 changed", "seven days old", "marked keep"):
            self.assertNotIn(nope, tail)
        self.assertIn("--close-id", r.stdout)

    def test_close_ticks_only_the_routine_lines_and_writes_expired_and_the_date(self):
        r = self.cli("expire", "--close")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.board.read_text().splitlines()
        self.assertEqual(len(lines), len(self.EXP.splitlines()))  # nothing deleted
        self.assertTrue(lines[0].startswith("- [x] 2026-10-20 20:00 | Job: ScoutJob check-in") and lines[0].endswith("| state.json (expired 2026-11-07)"))
        self.assertEqual(lines[1], "  - a machine note under it")
        self.assertTrue(lines[2].startswith("- [x] ") and lines[2].endswith("(expired 2026-11-07)"))
        self.assertTrue(lines[3].startswith("- [x] ") and lines[3].endswith("(expired 2026-11-07)"))
        for i in range(4, 14):
            self.assertNotIn("expired", lines[i], lines[i])
        self.assertTrue(all(lines[i].startswith("- [ ] ") for i in (4, 5, 6, 7, 9, 10, 11, 12)))
        self.assertTrue(lines[13].startswith("- [x] ") and "expired" not in lines[13])

    def test_a_second_close_changes_nothing(self):
        self.cli("expire", "--close")
        once = self.board.read_text()
        self.cli("expire", "--close")
        self.assertEqual(self.board.read_text(), once)

    def test_the_days_flag_and_env_change_the_age_for_routine_lines(self):
        r = self.cli("expire", "--days", "30")
        self.assertIn("no routine lines older than 30 days", r.stdout)
        r = self.cli("expire", "--days", "2")
        self.assertIn("4 routine line(s) older than 2 days would expire", r.stdout)
        r = self.cli("expire", HUB_EXPIRE_DAYS="30")
        self.assertIn("no routine lines older than 30 days", r.stdout)

    # Issue 19: --job-days N also expires any other open "Job:" line untouched for more than N days. Off by default.
    JOBS = """- [ ] 2026-10-20 09:00 | Job: rebuild the index | plain job, 18 days old | e-0000010
- [ ] 2026-10-20 09:00 | Job: keep this one [keep] | marked keep | e-0000011
- [ ] 2026-10-20 09:00 | Job: wait for the quote | a price is named | e-0000012
- [ ] 2026-10-20 09:00 | Job: ask about it | note below has a person's words | e-0000013
  - 2026-10-21 Jonathan said hold this one
- [ ] 2026-10-20 09:00 | Job: meet Sat 14 Nov | a dated event | e-0000014
- [ ] 2026-11-05 09:00 | Job: fresh job, 2 days old | young | e-0000015
- [ ] 2026-10-20 09:00 | Question: old question | not a Job line | e-0000016
- [ ] 2026-10-20 09:00 | Job: touched lately | a note inside the window | e-0000017
  - 2026-11-05 checked again
"""
    # Held only by PROTECT (a person, a client, money): none of these words is on the JOB_LIVE list, so deleting the PROTECT hold makes them expire (blind re-review 3).
    PROTECT_ONLY_JOBS = ("Job: send Gail the logo", "Job: fix the Harmonic Egg page", "Job: invoice the co-op", "Job: ask Greg about the page",
                         "Job: tell the client it shipped")

    def test_a_job_line_held_only_by_a_person_a_client_or_money_stays_open(self):
        for text in self.PROTECT_ONLY_JOBS:
            with self.subTest(text=text):
                self.assertFalse(any(rx.search(text) for _, rx in nl.JOB_LIVE), "%s is held by JOB_LIVE, so this test would not prove the PROTECT hold" % text)
                self.assertTrue(nl.PROTECT.search(text), text)
                for note in ("", "  - 2026-10-21 looked at it, nothing to report\n"):
                    self.board.write_text("- [ ] 2026-10-20 09:00 | %s | detail | e-0000032\n%s" % (text, note))
                    r = self.cli("expire", "--job-days", "10", "--close")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(self.board.read_text().startswith("- [ ] "), "%s expired" % text)
        # and the same line without the person, client or money word does expire
        self.board.write_text("- [ ] 2026-10-20 09:00 | Job: send the logo | detail | e-0000033\n")
        self.cli("expire", "--job-days", "10", "--close")
        self.assertTrue(self.board.read_text().startswith("- [x] "))

    def test_job_days_is_off_unless_asked_for(self):
        self.board.write_text(self.JOBS)
        before = self.board.read_text()
        r = self.cli("expire", "--close")
        self.assertEqual(self.board.read_text(), before)
        self.assertIn("closed 0 routine line(s)", r.stdout)

    def test_job_days_dry_run_lists_the_old_job_lines_and_changes_nothing(self):
        self.board.write_text(self.JOBS)
        before = self.board.read_text()
        r = self.cli("expire", "--job-days", "10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 old Job line(s) older than 10 days would expire", r.stdout)
        self.assertNotIn("routine line(s) older than 7 days", r.stdout)
        self.assertIn("1 x old Job line, oldest 2026-10-20", r.stdout)
        self.assertEqual(self.board.read_text(), before)

    def test_job_days_closes_only_the_plain_old_job_line_and_never_deletes(self):
        self.board.write_text(self.JOBS)
        self.cli("expire", "--job-days", "10", "--close")
        lines = self.board.read_text().splitlines()
        self.assertEqual(len(lines), len(self.JOBS.splitlines()))
        self.assertTrue(lines[0].startswith("- [x] ") and lines[0].endswith("(expired 2026-11-07)"), lines[0])
        for ln in lines[1:]:
            self.assertNotIn("expired", ln)
            self.assertFalse(ln.startswith("- [x] "), ln)

    def test_job_days_takes_its_age_from_the_flag_or_the_env(self):
        self.board.write_text(self.JOBS)
        self.cli("expire", "--job-days", "30", "--close")
        self.assertNotIn("expired", self.board.read_text())
        self.cli("expire", "--close", HUB_JOB_EXPIRE_DAYS="10")
        self.assertIn("(expired 2026-11-07)", self.board.read_text())

    def test_the_close_message_names_the_age_each_kind_of_line_was_taken_at(self):
        self.board.write_text(self.JOBS + "- [ ] 2026-10-20 20:00 | Job: ScoutJob check-in 8:00 PM: 2 changed, 0 stalled | x | state.json\n")
        r = self.cli("expire", "--job-days", "10", "--close")
        self.assertIn("closed 1 routine line(s) older than 7 days and 1 old Job line(s) older than 10 days (expired 2026-11-07)", r.stdout)

    LIVE_JOBS = ("Job: finish export, lane band-export", "Job: see 2026-10-01-band-export for the work", "Job: merge owner/repo#390",
                 "Job: review https://github.com/owner/repo/pull/390", "Job: check owner/repo@abc1234 landed")
    # Bare and short forms of a pull request or issue number (blind re-review of 405): no owner/repo in front of the number.
    SHORT_REF_JOBS = ("Job: fix workspace#12", "Job: answer #123", "Job: merge PR 123", "Job: merge PR #123", "Job: close issue 19",
                      "Job: close issue #19", "Job: close Issue19")
    # Waiting or parked, and a one-letter lane name.
    WAITING_JOBS = ("Job: parked, waiting on a reply", "Job: Waiting on the vendor", "Job: finish it (lane=x)", "Job: finish it, lane x")
    DATED_JOBS = ("Job: DEADLINE for the export", "Job: deadline 31 Dec", "Job: send by 2026-12-31", "Job: ship on Dec 31", "Job: ship 31 Dec",
                  "Job: ship Dec. 31", "Job: ship by Dec 22nd", "Job: ship 22nd Dec", "Job: ship 1st Jan", "Job: ship Dec 23rd, 2026",
                  "Job: send 12/22", "Job: send 12/22/2026", "Job: send 22/12/26")

    # The sweep (blind re-review 2 of 405): every live-work shape, each as the Job line itself and as a note under a plain Job line. One entry per label in
    # JOB_LIVE; a line none of them touches must still expire (PLAIN_JOBS), also with a plain note under it.
    LIVE_FORMS = {
        "deadline": ("DEADLINE for the export", "this is due", "ETA unknown", "do it ASAP", "finish by EOD", "finish by end of week"),
        "date": ("ship by Dec 22nd", "ship 22nd Dec", "send 12/22", "send 2026-12-31", "ship in December", "finish by Friday", "meet on Mon", "do it today",
                 "do it tomorrow", "finish next week", "call at 5pm", "call at 9:30 am"),
        "pull request or issue number": ("fix workspace#12", "answer #123", "merge PR 123", "merge PR #123", "close issue 19", "close Issue19", "close ticket 44",
                                         "see /issues/12", "land commit abc1234", "review https://github.com/owner/repo/pull/390", "merge owner/repo#390"),
        "waiting": ("wait on the vendor for the reply", "Waiting on a reply", "awaiting the vendor", "park the export until the reset", "parked",
                    "parking the export", "on hold", "put it on hold", "held for now", "blocked by the build", "a blocker", "paused", "stuck on the login",
                    "deferred", "depends on the export", "pending the quote", "a follow-up", "needs approval", "needs an answer", "in progress", "in flight",
                    "once the vendor answers"),
        "money": ("buy the Meshy credits (money, his call)", "top up the OpenRouter credits", "top-up the account", "renew the domain, 12 dollars", "pay the fee",
                  "purchase a licence", "a subscription", "it will cost more", "spend nothing", "bought it", "the billing page", "charge the card"),
        "lane": ("finish it in the band-export lane", "finish it (lane=x)", "finish it, lane x", "the x lane", "see lanes"),
        "owner": ("the owner is the hub", "assigned to the hub", "owned by the hub", "finish it, he-mail (NX-01)", "ping @someone", "NCC-74656 holds it"),
    }
    PLAIN_JOBS = ("tidy the notes folder", "finish the export", "rebuild the index", "rename the old folder", "clean up the scratch files")

    def test_every_live_work_shape_holds_a_job_line_in_its_head_or_in_a_note(self):
        self.assertEqual(sorted(self.LIVE_FORMS), sorted(label for label, _ in nl.JOB_LIVE), "a shape in JOB_LIVE has no test form, or the reverse")
        n = 0
        for label, forms in self.LIVE_FORMS.items():
            for form in forms:
                for where in ("head", "note"):
                    with self.subTest(label=label, form=form, where=where):
                        if where == "head":
                            block = "- [ ] 2026-10-20 09:00 | Job: %s | detail | e-0000030\n" % form
                        else:
                            block = "- [ ] 2026-10-20 09:00 | Job: tidy the notes folder | detail | e-0000030\n  - 2026-10-21 %s\n" % form
                        self.board.write_text(block)
                        r = self.cli("expire", "--job-days", "10", "--close")
                        self.assertEqual(r.returncode, 0, r.stderr)
                        self.assertTrue(self.board.read_text().startswith("- [ ] "), "%s (%s) expired" % (form, where))
                        n += 1
        self.assertGreater(n, 100)

    def test_a_plain_job_line_expires_with_or_without_a_plain_note_under_it(self):
        for text in self.PLAIN_JOBS:
            for note in ("", "  - 2026-10-21 looked at it, nothing to report\n"):
                with self.subTest(text=text, note=note):
                    self.board.write_text("- [ ] 2026-10-20 09:00 | Job: %s | detail | e-0000031\n%s" % (text, note))
                    r = self.cli("expire", "--job-days", "10", "--close")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(self.board.read_text().startswith("- [x] "), "%s was kept" % text)

    def test_a_note_s_own_date_stamp_does_not_hold_a_line_by_itself(self):
        self.board.write_text("- [ ] 2026-10-20 09:00 | Job: tidy the notes folder | detail | e-0000032\n  - 2026-10-21 12:00 looked again\n")
        self.cli("expire", "--job-days", "10", "--close")
        self.assertTrue(self.board.read_text().startswith("- [x] "))

    def test_a_job_line_naming_a_lane_a_pull_request_or_a_commit_is_never_expired(self):
        for text in self.LIVE_JOBS:
            with self.subTest(text=text):
                self.board.write_text("- [ ] 2026-10-20 09:00 | %s | detail | e-0000020\n" % text)
                r = self.cli("expire", "--job-days", "10", "--close")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.board.read_text().startswith("- [ ] "), text)

    def test_a_job_line_with_a_bare_or_short_pull_request_or_issue_number_is_never_expired(self):
        for text in self.SHORT_REF_JOBS:
            with self.subTest(text=text):
                self.board.write_text("- [ ] 2026-10-20 09:00 | %s | detail | e-0000023\n" % text)
                r = self.cli("expire", "--job-days", "10", "--close")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.board.read_text().startswith("- [ ] "), text)

    def test_a_job_line_that_says_it_is_waiting_or_parked_or_names_a_short_lane_is_never_expired(self):
        for text in self.WAITING_JOBS:
            with self.subTest(text=text):
                self.board.write_text("- [ ] 2026-10-20 09:00 | %s | detail | e-0000024\n" % text)
                r = self.cli("expire", "--job-days", "10", "--close")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.board.read_text().startswith("- [ ] "), text)

    def test_a_job_line_with_a_deadline_or_any_date_in_it_is_never_expired(self):
        for text in self.DATED_JOBS:
            with self.subTest(text=text):
                self.board.write_text("- [ ] 2026-10-20 09:00 | %s | detail | e-0000021\n" % text)
                r = self.cli("expire", "--job-days", "10", "--close")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.board.read_text().startswith("- [ ] "), text)

    def test_a_plain_job_line_that_names_no_lane_pull_request_or_date_still_expires(self):
        # the same board with the live words taken out: the holds above are what keep the lines, not the age
        self.board.write_text("- [ ] 2026-10-20 09:00 | Job: finish the export | detail | e-0000022\n")
        self.cli("expire", "--job-days", "10", "--close")
        self.assertTrue(self.board.read_text().startswith("- [x] "))

    def test_a_negative_job_days_is_off(self):
        self.board.write_text(self.JOBS)
        before = self.board.read_text()
        r = self.cli("expire", "--job-days", "-5", "--close")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.board.read_text(), before)
        r = self.cli("expire", "--close", HUB_JOB_EXPIRE_DAYS="-5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.board.read_text(), before)

    def test_a_word_in_an_age_variable_is_ignored_with_a_note_not_a_crash(self):
        self.board.write_text(self.JOBS)
        before = self.board.read_text()
        for name in ("HUB_JOB_EXPIRE_DAYS", "HUB_EXPIRE_DAYS", "HUB_STALE_DAYS"):
            with self.subTest(name=name):
                r = self.cli("expire", "--close", **{name: "soon"})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("%s='soon' is not a whole number" % name, r.stderr)
                self.assertEqual(self.board.read_text(), before)
        r = self.cli("counts", HUB_JOB_EXPIRE_DAYS="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_muse_poll_passes_the_job_age_on_only_when_it_is_a_whole_number(self):
        text = (SCRIPTS / "muse_poll.sh").read_text(encoding="utf-8")
        self.assertIn('[[ "${HUB_JOB_EXPIRE_DAYS:-}" =~ ^[0-9]+$ ]] && JOB_DAYS=$HUB_JOB_EXPIRE_DAYS', text)
        self.assertIn('expire --close --close-done ${JOB_DAYS:+--job-days "$JOB_DAYS"}', text)
        # the same line of shell, run: a number is passed on, a word, an empty value and an unset value are not
        probe = 'JOB_DAYS=""; [[ "${HUB_JOB_EXPIRE_DAYS:-}" =~ ^[0-9]+$ ]] && JOB_DAYS=$HUB_JOB_EXPIRE_DAYS; echo "[${JOB_DAYS:+--job-days $JOB_DAYS}]"'
        for value, want in (("10", "[--job-days 10]"), ("soon", "[]"), ("", "[]"), ("-5", "[]"), ("1 2", "[]")):
            with self.subTest(value=value):
                p = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, env=dict(os.environ, HUB_JOB_EXPIRE_DAYS=value))
                self.assertEqual(p.stdout.strip(), want)
        p = subprocess.run(["bash", "-c", probe], capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "HUB_JOB_EXPIRE_DAYS"})
        self.assertEqual(p.stdout.strip(), "[]")

    def test_a_job_line_the_ledger_already_calls_routine_is_counted_once(self):
        self.board.write_text("- [ ] 2026-10-20 20:00 | Job: ScoutJob check-in 8:00 PM: 2 changed, 0 stalled | x | state.json\n")
        r = self.cli("expire", "--job-days", "10")
        self.assertIn("1 routine line(s) older than 7 days would expire", r.stdout)
        self.assertIn("1 x ScoutJob check-in", r.stdout)
        self.assertNotIn("old Job line", r.stdout)

    def test_a_routine_line_with_a_person_a_client_money_or_a_date_in_it_stays(self):
        head = "- [ ] 2026-10-20 08:00 | Job: ScoutJob check-in 8:00 AM: 1 changed, 0 stalled | move what read access allows | state.json\n"
        for words in ("Jonathan's order", "[MUSE>CC] note", "Gail asked", "Harmonic Egg", "co-op call", "invoice 12", "costs $40", "due: 2026-11-09",
                      "the Sat 14 Nov window", "meet Sat 14 Nov", "refund"):
            with self.subTest(words=words):
                self.board.write_text(head + "  - 2026-10-21 %s\n" % words)
                self.cli("expire", "--close")
                self.assertTrue(self.board.read_text().startswith("- [ ] "), words)

    def test_a_keep_mark_in_the_line_or_a_note_spares_it(self):
        self.board.write_text("- [ ] 2026-10-20 08:00 | Job: ScoutJob check-in 8:00 AM: 1 changed, 0 stalled | x | s.json\n  - 2026-10-21 [keep] wanted\n")
        self.cli("expire", "--close")
        self.assertTrue(self.board.read_text().startswith("- [ ] "))

    def test_a_note_dated_inside_the_window_keeps_a_routine_line_alive(self):
        self.board.write_text("- [ ] 2026-10-20 08:00 | Job: ScoutJob check-in 8:00 AM: 1 changed, 0 stalled | x | s.json\n  - 2026-11-05 checked again\n")
        self.cli("expire", "--close")
        self.assertTrue(self.board.read_text().startswith("- [ ] "))

    def test_close_id_ticks_one_line_with_the_reason_and_the_date(self):
        ident = nl.Item(["- [ ] 2026-10-01 09:00 | Client mail: old client | detail | e-0000002\n"]).id
        r = self.cli("expire", "--close-id", ident, "--reason", "Greg answered on the 5 Nov call")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.board.read_text().splitlines()
        self.assertEqual(lines[10], "- [x] 2026-10-01 09:00 | Client mail: old client | detail | e-0000002 (closed 2026-11-07: Greg answered on the 5 Nov call)")
        self.assertEqual(sum(1 for ln in lines if ln.startswith("- [x] ")), 2)
        self.assertEqual(len(lines), len(self.EXP.splitlines()))

    def test_close_id_needs_a_reason_and_a_real_open_line(self):
        before = self.board.read_text()
        ident = nl.Item(["- [ ] 2026-10-01 09:00 | Client mail: old client | detail | e-0000002\n"]).id
        for args in (("--close-id", ident), ("--close-id", ident, "--reason", "  "), ("--close-id", "deadbeef", "--reason", "x"),
                     ("--close-id", nl.Item(["- [x] 2026-10-01 09:00 | Job: ScoutJob check-in 8:00 AM: 0 changed, 0 stalled | already ticked | state.json\n"]).id,
                      "--reason", "x")):
            r = self.cli("expire", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertEqual(self.board.read_text(), before, args)

    def test_a_close_takes_the_board_lock_and_gives_up_when_another_writer_holds_it(self):
        import fcntl
        with open(self.d / "hub-inbox.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            before = self.board.read_text()
            r = self.cli("expire", "--close", HUB_LOCK_WAIT="1")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("locked", r.stderr)
            self.assertEqual(self.board.read_text(), before)
        r = self.cli("expire", "--close")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(expired 2026-11-07)", self.board.read_text())

    def test_a_dry_run_does_not_wait_for_the_lock(self):
        import fcntl
        with open(self.d / "hub-inbox.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            r = self.cli("expire", HUB_LOCK_WAIT="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_through_the_recorder_a_close_works_and_does_not_wait_on_its_own_lock(self):
        r = self.run_rec("--close", timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.board.read_text().count("(expired 2026-11-07)"), 3)
        r = self.run_rec("--close-id", nl.Item(["- [ ] 2026-10-01 09:00 | Question: old question | his call | e-0000003\n"]).id,
                         "--reason", "answered", timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(closed 2026-11-07: answered)", self.board.read_text())

    DONEBOARD = """- [ ] 2026-11-04 10:00 | Job: finished one, lane donework | detail | e-6666666
- [ ] 2026-11-04 10:00 | Job: finished but marked keep [keep], lane keepwork | detail | e-6666667
- [ ] 2026-11-03 10:00 | Job: closed by a note | detail | e-7777777
  - 2026-11-06 done: yes, shipped
- [ ] 2026-11-05 10:00 | Job: still working, lane stuckwork | detail | e-5555555
- [ ] 2026-11-05 10:00 | Job: no evidence at all | detail | e-5555556
- [ ] 2026-10-20 09:00 | Job: 3 new job mail in /x/lanes/scout/mail-jobs.md | routine | mailjobs-aa
"""

    def done_setup(self):
        self.board.write_text(self.DONEBOARD)
        write_lane(self.lanes, "2026-11-06-donework", "DONE items 2")
        write_lane(self.lanes, "2026-11-06-keepwork", "QUEUE EMPTY")
        write_lane(self.lanes, "2026-11-06-stuckwork", "WORKING")

    def test_the_default_dry_run_does_not_look_for_done_lines(self):
        self.done_setup()
        r = self.cli("expire")
        self.assertNotIn("DONE", r.stdout)

    def test_show_done_lists_what_would_close_and_changes_nothing(self):
        self.done_setup()
        before = self.board.read_text()
        r = self.cli("expire", "--show-done")
        self.assertIn("2 open line(s) the ledger already calls DONE would close", r.stdout)
        self.assertIn("e-6666666", r.stdout)
        self.assertNotIn("e-6666667", r.stdout)
        self.assertEqual(self.board.read_text(), before)

    def test_close_done_ticks_lines_with_checked_done_evidence_and_nothing_else(self):
        self.done_setup()
        r = self.cli("expire", "--close-done")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("closed 2 line(s) the ledger calls DONE", r.stdout)
        lines = [l for l in self.board.read_text().splitlines() if l.startswith("- [")]
        self.assertTrue(lines[0].startswith("- [x] ") and "(closed 2026-11-07: done, lane 2026-11-06-donework: " in lines[0])
        self.assertTrue(lines[1].startswith("- [ ] "))  # [keep] stays
        self.assertTrue(lines[2].startswith("- [x] ") and "the item has a done note" in lines[2])
        self.assertTrue(lines[3].startswith("- [ ] "))  # the lane is still working
        self.assertTrue(lines[4].startswith("- [ ] "))  # no evidence stays queued
        self.assertTrue(lines[5].startswith("- [ ] "))  # routine closes only with --close

    def test_a_job_line_tagged_by_the_recorder_closes_when_its_lane_is_done(self):
        # issue 19: muse_poll_record.sh writes "Job: [lane <full folder name>] ..." for a line a lane queues; the ledger reads that tag like a typed "lane x".
        self.board.write_text("- [ ] 2026-11-04 10:00 | Job: [lane 2026-11-06-donework] rerun the made-up check | e-8888888\n"
                              "- [ ] 2026-11-04 10:00 | Job: [lane 2026-11-06-stuckwork] rerun the other check | e-8888889\n")
        write_lane(self.lanes, "2026-11-06-donework", "DONE items 1")
        write_lane(self.lanes, "2026-11-06-stuckwork", "WORKING")
        r = self.cli("expire", "--close-done")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in self.board.read_text().splitlines() if l.startswith("- [")]
        self.assertTrue(lines[0].startswith("- [x] ") and "done, lane 2026-11-06-donework" in lines[0])
        self.assertTrue(lines[1].startswith("- [ ] "))

    def test_close_with_close_done_takes_both_and_never_deletes_a_line(self):
        self.done_setup()
        before = len(self.board.read_text().splitlines())
        r = self.cli("expire", "--close", "--close-done")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.board.read_text()
        self.assertEqual(len(text.splitlines()), before)
        self.assertEqual(text.count("- [x] "), 3)
        self.assertIn("(expired 2026-11-07)", text)
        self.assertEqual(self.cli("expire", "--close", "--close-done").stdout.count("closed 0"), 2)  # a second run finds nothing

    def test_the_recorder_dry_run_lists_without_changing(self):
        before = self.board.read_text()
        r = self.run_rec()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("would expire", r.stdout)
        self.assertEqual(self.board.read_text(), before)


class JobMailSweep(Base):
    """Tests for the job-mail-sweep command (issue 31)."""
    NOW = "2026-11-07 09:00"
    EXP = """- [ ] 2026-10-20 09:00 | Job: 3 new job mail in /x/lanes/scout/mail-jobs.md | for the director | msg1 msg2
- [ ] 2026-10-25 09:00 | Job: 2 new job mail in /x/lanes/scout/mail-jobs.md | for the director | msg3 msg4
- [ ] 2026-11-01 09:00 | Job: other job | not a job-mail line | msg5
- [ ] 2026-11-05 09:00 | Job: 1 new job mail in /x/lanes/scout/mail-jobs.md | for the director | msg6
"""

    def setUp(self):
        super().setUp()
        self.board.write_text(self.EXP)
        # Create mail index TSV with some handled IDs
        self.mail_index_tsv = self.d / "mail-index.tsv"
        self.mail_index_tsv.write_text(
            "id\tthread\tdate\tclass\twho\taddress\tsubject\thandled\treply\n"
            "msg1\tthread1\t2026-10-20T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 1\thandled\t\n"
            "msg2\tthread1\t2026-10-20T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 2\thandled\t\n"
            "msg3\tthread2\t2026-10-25T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 3\thandled\t\n"
            "msg4\tthread2\t2026-10-25T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 4\t\t\n"
            "msg6\tthread3\t2026-11-05T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 6\thandled\t\n"
        )

    def run_sweep(self, *args, timeout=30):
        e = dict(os.environ, HOME=str(self.d), MUSE_STATE=str(self.d))
        # The mail-index.tsv is at ~/.claude/state/mail-index.tsv, which is self.d/mail-index.tsv with HOME=self.d
        # But the code looks for it at mail_index_py.parent.parent / "state" / "mail-index.tsv"
        # mail_index_py defaults to ~/repos/hub/scripts/mail_index.py, so TSV is at ~/repos/hub/state/mail-index.tsv
        # With HOME=self.d, that's self.d/repos/hub/state/mail-index.tsv
        # Let's create the expected directory structure
        (self.d / "repos" / "hub" / "state").mkdir(parents=True, exist_ok=True)
        (self.d / "repos" / "hub" / "state" / "mail-index.tsv").write_text(self.mail_index_tsv.read_text())
        return subprocess.run(
            ["python3", "-I", LEDGER, "job-mail-sweep", "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
             "--now", NOW, "--no-net", *args],
            capture_output=True, text=True, env=e, timeout=timeout,
        )

    def test_dry_run_counts_open_lines_and_would_tick(self):
        """Dry run prints counts of open job-mail lines and how many would be ticked."""
        r = self.run_sweep("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        # 3 job-mail lines (msg1+msg2 handled, msg3 handled but msg4 not, msg6 handled)
        # First line: msg1, msg2 both handled -> would tick
        # Second line: msg3 handled, msg4 not -> would NOT tick
        # Third line: msg6 handled -> would tick
        self.assertIn("3 open job-mail lines", r.stdout)
        self.assertIn("2 would be ticked", r.stdout)

    def test_sweep_ticks_handled_lines(self):
        """Sweep ticks lines where all message IDs are handled."""
        r = self.run_sweep()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ticked 2 line(s)", r.stdout)
        lines = self.board.read_text().splitlines()
        # First line should be ticked (msg1, msg2 handled)
        self.assertTrue(lines[0].startswith("- [x] ") and "job-mail handled" in lines[0])
        # Second line should NOT be ticked (msg4 not handled)
        self.assertTrue(lines[1].startswith("- [ ] "))
        # Third line is not a job-mail line
        self.assertTrue(lines[2].startswith("- [ ] "))
        # Fourth line should be ticked (msg6 handled)
        self.assertTrue(lines[3].startswith("- [x] ") and "job-mail handled" in lines[3])

    def test_sweep_no_changes_when_none_handled(self):
        """Sweep does nothing when no lines have all IDs handled."""
        # Create a board where no job-mail lines have all IDs handled
        board = self.d / "inbox2.md"
        board.write_text("- [ ] 2026-10-20 09:00 | Job: 1 new job mail in /x/lanes/scout/mail-jobs.md | for the director | msg99\n")
        (self.d / "repos" / "hub" / "state").mkdir(parents=True, exist_ok=True)
        (self.d / "repos" / "hub" / "state" / "mail-index.tsv").write_text(
            "id\tthread\tdate\tclass\twho\taddress\tsubject\thandled\treply\n"
            "msg1\tthread1\t2026-10-20T09:00:00Z\tjob\tcompany\tcompany@example.com\tJob mail 1\thandled\t\n"
        )
        e = dict(os.environ, HOME=str(self.d), MUSE_STATE=str(self.d))
        r = subprocess.run(
            ["python3", "-I", LEDGER, "job-mail-sweep", "--inbox", str(board), "--lanes-dir", str(self.lanes),
             "--now", NOW, "--no-net"],
            capture_output=True, text=True, env=e, timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no lines to tick", r.stdout)
        self.assertEqual(board.read_text().count("- [ ]"), 1)

    def test_sweep_requires_mail_index_tsv(self):
        """Sweep fails if mail index TSV is not found."""
        # Don't create the mail-index.tsv
        e = dict(os.environ, HOME=str(self.d), MUSE_STATE=str(self.d))
        r = subprocess.run(
            ["python3", "-I", LEDGER, "job-mail-sweep", "--inbox", str(self.board), "--lanes-dir", str(self.lanes),
             "--now", NOW, "--no-net"],
            capture_output=True, text=True, env=e, timeout=30,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("mail-index.tsv", r.stderr.lower())


if __name__ == "__main__":
    unittest.main()

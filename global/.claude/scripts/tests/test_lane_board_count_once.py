"""Each thing on the lane board is counted once. Made-up data only.

Four numbers disagreed: a card listed under two priority flags, two different "working" totals, a dial that said STALE and
"read just now" together, and a "failed" total that mostly held lanes waiting on somebody or long finished."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lane_board  # noqa: E402
import lane_board_intake as intake  # noqa: E402
import lane_board_machines as machines  # noqa: E402
import lane_board_next as lbn  # noqa: E402

NOW = 1_800_000_000.0


def lane(name, line1, group, state="idle", live=False, window=True, **more):
    return dict(name=name, report_line1=line1, group=group, state=state, live=live,
                window={"pid": 1} if window else None, **more)


LANES = [
    lane("busy", "WORKING | step 2", "working", "working", live=True),
    lane("background", "WORKING | a job is running", "idle", live=True),
    lane("blocked-busy", "BLOCKED (someone)", "waiting", "working", live=True),
    lane("blocked-quiet", "BLOCKED (someone)", "failed", "no window", window=False),
    lane("finished-badly", "DONE | replaced by another run", "failed", "exit143", window=False),
    lane("closed", "CLOSED | not needed", "failed", "exit3", window=False),
    lane("crashed", "", "failed", "exit1", window=False),
    lane("asking", "STEP-FOR-JONATHAN | a page", "waiting"),
]


class Buckets(unittest.TestCase):
    def test_every_lane_is_in_exactly_one(self):
        got = {r["name"]: lbn.bucket(r) for r in LANES}
        self.assertEqual(got, {"busy": "working", "background": "working", "blocked-busy": "blocked",
                               "blocked-quiet": "blocked", "finished-badly": "idle", "closed": "idle",
                               "crashed": "failed", "asking": "waiting"})

    def test_an_ended_lane_is_not_failed(self):
        self.assertEqual(lbn.bucket(LANES[6], ended="closed by hand"), "idle")

    def test_headline_machines_and_slots_agree(self):
        self.assertEqual(lane_board.lane_summary(LANES),
                         "Lane board · 1 waiting · 2 blocked · 1 failed · 2 working · 2 idle")
        here = machines.machine_rows("here", LANES, {"state": "none", "list_age": None, "heartbeat_age": None,
                                                     "heartbeat": None, "lanes": []})[0]
        self.assertEqual((here["working"], here["waiting"], here["blocked"], here["failed"]), (2, 1, 2, 1))
        self.assertEqual(intake.slot_use(LANES), (2, 1))

    def test_ended_lanes_leave_the_headline_and_the_machine_count_together(self):
        nxt = {"crashed": {"ended": "closed by hand"}}
        self.assertIn("0 failed", lane_board.lane_summary(LANES, nxt))
        here = machines.machine_rows("here", LANES, {"state": "none", "list_age": None, "heartbeat_age": None,
                                                     "heartbeat": None, "lanes": []}, nxt)[0]
        self.assertEqual(here["failed"], 0)

    def test_the_intake_reports_the_same_working_number_and_the_busy_slot(self):
        out = intake.build_intake(NOW, {"lane_slots": 5, "sources": []}, {}, [], [], LANES)
        self.assertEqual((out["working"], out["busy_elsewhere"], out["opening"]), (2, 1, 2))


class OneCardOneTicket(unittest.TestCase):
    def build(self, name, kind="client"):
        rules = {"lane_slots": 5, "sources": [{"key": "deck", "kind": "deck", "name": "Cards", "client": True},
                                              {"key": "dated", "kind": "deadlines", "name": "Dated", "client_kinds": ["client"]}]}
        cards = [{"board": 1, "id": 7001, "title": "Made-up card", "stack": "In progress", "lanes": []}]
        rows = [{"id": "row", "name": name, "kind": kind, "owner": "someone", "due": "2027-01-16", "state": "open",
                 "next_step": "", "source": ""}]
        return intake.build_intake(NOW, rules, {}, cards, rows, [])

    def test_a_dated_cards_own_row_keeps_the_card(self):
        out = self.build("Card 7001: the dated step")
        self.assertEqual([t["source"] for t in out["tickets"]], ["dated"])
        deck = next(s for s in out["sources"] if s["key"] == "deck")
        self.assertEqual(deck["in_list"], 0)
        self.assertIn("1 listed under its dated item", deck["left_out_why"])
        self.assertTrue(out["tickets"][0]["url"].endswith("7001") or not intake.deck_template())

    def test_a_chore_that_only_mentions_the_card_leaves_it(self):
        out = self.build("Post the questions about cards (7001) before the call")
        self.assertEqual(sorted(t["source"] for t in out["tickets"]), ["dated", "deck"])


class WeekDial(unittest.TestCase):
    def test_a_reading_written_during_the_build_is_fresh(self):
        self.assertFalse(lane_board._reading("made-up", 40.0, NOW + 22, 1800, NOW)["stale"])

    def test_old_and_far_future_readings_are_stale(self):
        self.assertTrue(lane_board._reading("made-up", 40.0, NOW - 1801, 1800, NOW)["stale"])
        self.assertTrue(lane_board._reading("made-up", 40.0, NOW + 3600, 1800, NOW)["stale"])


class StoppedRuns(unittest.TestCase):
    def test_a_week_old_stopped_headless_run_is_history(self):
        old = {"group": "failed", "state": "stopped", "engine": "local", "report_line1": "", "last_active": NOW - 9 * 86400}
        self.assertEqual(lane_board._aged_group(old, NOW), "idle")
        self.assertEqual(lane_board._aged_group(dict(old, last_active=NOW - 86400), NOW), "failed")
        self.assertEqual(lane_board._aged_group(dict(old, engine="claude"), NOW), "failed")


if __name__ == "__main__":
    unittest.main()

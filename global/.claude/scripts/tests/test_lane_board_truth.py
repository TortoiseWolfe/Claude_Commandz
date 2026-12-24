"""The board tells the truth: a source with no reading is unknown and never 0, a P0 stays up until it is closed with proof,
the other machine's lanes stay listed, and a blocked lane is not a failed one. Made-up data only; nothing asks GitHub."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from lane_board_common import board_env, fixture_home  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402
import lane_board_intake as intake  # noqa: E402
import lane_board_machines as lbm  # noqa: E402

NOW = 1_800_000_000.0
RULES = {"sources": [{"key": "shop", "kind": "issues", "name": "Made-up shop", "repo": "example/shop", "client": True},
                     {"key": "tools", "kind": "issues", "name": "Made-up tools", "repo": "example/tools"}],
         "flags": {}, "lane_slots": 5}


def issues(*numbers):
    return [{"number": n, "title": "made-up job %d" % n, "labels": [], "created_at": "2027-01-01T00:00:00Z",
             "url": "https://github.com/example/x/issues/%d" % n, "body": ""} for n in numbers]


def build(now, lists, hist, **kw):
    return intake.build_intake(now, RULES, lists, [], None, [], "", hist=hist, **kw)


class UnknownSourceTests(unittest.TestCase):
    def setUp(self):
        self.hist = {}
        self.first = build(NOW, {"shop": (issues(1, 2, 3), NOW), "tools": (issues(4, 5), NOW)}, self.hist)
        self.later = NOW + 1200

    def missing(self):
        return build(self.later, {"shop": (None, None), "tools": (issues(4, 5), self.later)}, self.hist)

    def test_a_source_with_no_reading_is_unknown_and_carries_its_last_reading(self):
        block = self.missing()
        part = {p["key"]: p for p in block["movement"]["by_source"]}["shop"]
        self.assertIsNone(part["n"])
        self.assertEqual(part["last"], {"n": 3, "at": NOW})
        source = {s["key"]: s for s in block["sources"]}["shop"]
        self.assertIsNone(source["count"])
        self.assertEqual(source["last"], {"n": 3, "at": NOW})

    def test_a_source_never_read_says_so(self):
        block = build(NOW, {"shop": (None, None), "tools": (issues(4), NOW)}, {})
        self.assertIsNone({p["key"]: p for p in block["movement"]["by_source"]}["shop"]["last"])

    def test_total_is_a_floor_and_no_change_is_computed_across_the_gap(self):
        movement = self.missing()["movement"]
        self.assertEqual(movement["total"], 2)
        self.assertEqual(movement["unknown"], ["Made-up shop"])
        self.assertNotIn("delta", movement["change"])
        self.assertEqual(movement["change"]["unknown"], ["Made-up shop"])

    def test_the_change_returns_when_the_source_does_and_compares_it_with_itself(self):
        self.missing()
        back = build(NOW + 2400, {"shop": (issues(1, 2, 3, 9), NOW + 2400), "tools": (issues(4, 5), NOW + 2400)}, self.hist)
        change = back["movement"]["change"]
        self.assertEqual((change["from"], change["to"], change["delta"]), (5, 6, 1))
        self.assertEqual(back["movement"]["unknown"], [])

    def test_a_stale_list_gives_no_change(self):
        late = NOW + 4 * 3600
        movement = build(late, {"shop": (issues(1), NOW), "tools": (issues(4, 5), late)}, self.hist)["movement"]
        self.assertNotIn("delta", movement["change"])
        self.assertEqual(movement["change"]["stale"], ["Made-up shop"])

    def test_the_old_cross_source_total_history_is_not_used(self):
        hist = {"_total": [{"t": NOW - 90000, "n": 279}]}
        change = build(NOW, {"shop": (issues(1), NOW), "tools": (issues(4), NOW)}, hist)["movement"]["change"]
        self.assertEqual(change["delta"], 0)

    def test_dated_work_and_deck_with_no_reading_are_unknown_not_zero(self):
        rules = dict(RULES, sources=[{"key": "deck", "kind": "deck", "name": "Made-up deck"},
                                     {"key": "dated", "kind": "deadlines", "name": "Made-up dated"}])
        block = intake.build_intake(NOW, rules, {}, [], None, [], "", hist={}, deck_missing=[1])
        self.assertEqual([s["count"] for s in block["sources"]], [None, None])
        self.assertEqual(block["movement"]["unknown"], ["Made-up deck", "Made-up dated"])

    def test_a_finished_part_with_no_reading_is_named(self):
        movement = self.missing()["movement"]
        self.assertIn("Made-up shop", movement["closed"]["today"]["unknown"])


class DeckReadTests(unittest.TestCase):
    RULES = dict(RULES, sources=[{"key": "deck", "kind": "deck", "name": "Made-up deck"}])

    def test_every_board_read_and_empty_is_a_real_zero(self):
        block = intake.build_intake(NOW, self.RULES, {}, [], None, [], "", hist={})
        self.assertEqual((block["sources"][0]["count"], block["movement"]["unknown"]), (0, []))

    def test_one_board_with_no_listing_makes_the_count_a_floor(self):
        card = {"board": 1, "id": 7, "title": "made-up card", "stack": "Next", "lanes": [], "read_at": NOW, "changed": "", "punch": None, "due": "", "waiting_stack": False}
        movement = intake.build_intake(NOW, self.RULES, {}, [card], None, [], "", hist={}, deck_missing=[2])["movement"]
        self.assertEqual((movement["by_source"][0]["n"], movement["by_source"][0]["partial"], movement["unknown"]), (1, True, ["Made-up deck"]))
        self.assertNotIn("delta", movement["change"])


class P0Tests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(fresh_dir(self))
        self.path = self.dir / "p0.json"

    def test_an_added_item_shows_as_p0_until_closed_with_proof(self):
        intake.p0_add(self.path, "made-up-leak", "Made-up key was published", "the old key is refused", NOW)
        block = build(NOW, {"shop": (issues(1), NOW), "tools": (issues(4), NOW)}, {}, p0=intake.p0_open(self.path))
        tickets = [t for t in block["tickets"] if t["flag"] == "P0"]
        self.assertEqual([t["title"] for t in tickets], ["Made-up key was published"])
        self.assertIn("the old key is refused", tickets[0]["why"])
        self.assertFalse(tickets[0]["ready"])
        self.assertEqual(block["counts"]["P0"]["all"], 1)
        self.assertEqual(sum(p["n"] for p in block["movement"]["by_source"]), block["movement"]["total"])
        intake.p0_close(self.path, "made-up-leak", "https://example.com/proof", NOW + 5)
        self.assertEqual(intake.p0_open(self.path), [])
        kept = json.loads(self.path.read_text())["items"][0]
        self.assertEqual(kept["closed"], {"at": NOW + 5, "proof": "https://example.com/proof"})

    def test_closing_needs_proof(self):
        intake.p0_add(self.path, "a", "Made-up", "proof line", NOW)
        for proof in ("", "  ", "done, trust me", str(self.dir / "not-there.md")):
            with self.assertRaises(intake.P0Error):
                intake.p0_close(self.path, "a", proof, NOW)
        self.assertEqual(len(intake.p0_open(self.path)), 1)
        real = self.dir / "proof.md"
        real.write_text("read back")
        intake.p0_close(self.path, "a", str(real), NOW)
        self.assertEqual(intake.p0_open(self.path), [])

    def test_addresses_and_key_shaped_text_are_refused(self):
        for bad in ("see https://example.com/x", "host 203.0.113.9 is open", "www.example.com/backup", "key 0123456789abcdef0123456789abcdef",
                    "/wp-content/uploads/x.zip"):
            with self.assertRaises(intake.P0Error, msg=bad):
                intake.p0_add(self.path, "x", bad, "proof line", NOW)
            with self.assertRaises(intake.P0Error, msg=bad):
                intake.p0_add(self.path, "x", "title", bad, NOW)

    def test_an_unreadable_list_is_said_never_an_empty_one(self):
        self.path.write_text("{not json")
        self.assertIsNone(intake.p0_open(self.path))
        block = build(NOW, {"shop": (issues(1), NOW), "tools": (issues(4), NOW)}, {}, p0=None, p0_broken=True)
        self.assertIn("P0 list", block["movement"]["unknown"])
        with self.assertRaises(intake.P0Error):
            intake.p0_add(self.path, "a", "t", "c", NOW)


class OtherMachineTests(unittest.TestCase):
    ROW = {"name": "made-up-tower-lane", "repo": "r", "engine": "claude", "model": "m", "state": "working", "group": "failed",
           "report_line1": "BLOCKED | made-up", "report_time": NOW - 3600, "report_verdict": "written", "waits_on": "", "cards": []}

    def listing(self, built):
        return json.dumps({"schema": "lanes-1", "machine": "tower", "built_at": built, "lanes": [self.ROW]})

    def refused(self, cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "HTTP 403 rate limit")

    def test_an_old_list_stays_listed_with_its_time(self):
        cache = {"machines": {"NCC-74656": {"read_at": 0, "list": lbm.validate_lane_file(self.listing(NOW - 86400))}}}
        remote = lbm.read_remote(NOW, cache, [], runner=self.refused)
        self.assertEqual((remote["state"], remote["list_at"], len(remote["lanes"])), ("stale", NOW - 86400, 1))
        self.assertEqual(lbm.machine_rows("here", [], remote)[1]["list_at"], NOW - 86400)

    def test_a_refused_read_falls_back_to_the_local_clone(self):
        def clone(path):
            return self.listing(NOW - 7200) if path == lbm.LIST_PATH else None
        remote = lbm.read_remote(NOW, {}, [], runner=self.refused, local_reader=clone)
        self.assertEqual((remote["state"], len(remote["lanes"])), ("stale", 1))

    def test_an_older_clone_copy_never_replaces_a_newer_list(self):
        cache = {"machines": {"NCC-74656": {"read_at": 0, "list": lbm.validate_lane_file(self.listing(NOW - 60))}}}
        remote = lbm.read_remote(NOW, cache, [], runner=self.refused, local_reader=lambda p: self.listing(NOW - 9000))
        self.assertEqual(remote["list_at"], NOW - 60)

    def test_a_blocked_tower_row_is_regrouped_as_blocked(self):
        remote = {"lanes": [dict(self.ROW)]}
        self.assertEqual(lbm.merge_lanes([], remote, "here")[0]["group"], "blocked")

    def test_the_machine_chip_counts_the_regrouped_rows(self):
        remote = lbm.read_remote(NOW, {}, [], runner=self.refused, local_reader=lambda p: self.listing(NOW - 60))
        chip = lbm.machine_rows("here", [], remote)[1]
        self.assertEqual((chip["blocked"], chip["failed"]), (1, 0))


class GroupTests(unittest.TestCase):
    def test_blocked_is_not_failed(self):
        for state in ("idle", "done", "no window", "stopped", "working", "exit3"):
            self.assertEqual(lane_board._group(state, "BLOCKED", "", "written"), "blocked", state)

    def test_what_really_failed_still_says_failed(self):
        self.assertEqual(lane_board._group("exit1", "", "", "not yet"), "failed")
        self.assertEqual(lane_board._group("done", "FAILED", "", "written"), "failed")
        self.assertEqual(lane_board._group("stopped", "", "", "not yet"), "failed")

    def test_a_finished_report_beats_the_exit_code_of_its_wrapper(self):
        for word in ("DONE", "MERGED", "SUPERSEDED", "CLOSED"):
            self.assertEqual(lane_board._group("exit1", word, "", "written"), "idle", word)


class TickTests(unittest.TestCase):
    """The whole tick, with a fake home and no GitHub."""

    def setUp(self):
        self.fx = fixture_home(self)
        self.env = mock.patch.dict(os.environ, board_env(self.fx))
        self.env.start()
        self.addCleanup(self.env.stop)
        old_home, old_cache = hd.HOME, hd.DECK_CACHE
        self.addCleanup(lambda: setattr(hd, "HOME", old_home))
        self.addCleanup(lambda: setattr(hd, "DECK_CACHE", old_cache))
        hd.HOME = self.fx["home"]
        hd.DECK_CACHE = self.fx["state"] / "deck-cards-cache.json"
        self.out = self.fx["state"] / "lane-board"
        for reader in (mock.patch.object(lane_board, "run_egg_issues", return_value=None),
                       mock.patch.object(lane_board, "run_spend", return_value={"hub": {"usd": 0.0}, "lanes": [], "total": 0.0})):
            reader.start()
            self.addCleanup(reader.stop)

    def refused(self, cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "HTTP 403")

    def test_a_full_tick_keeps_the_last_good_readings(self):
        self.out.mkdir(parents=True, exist_ok=True)
        kept = {"intake": {"example/x": {"issues": [], "as_of": 1.0}}, "machines": {"NCC-74656": {"read_at": 5.0}},
                "intake_flow": {"a": 1}, "intake_today": {"a": 1}, "intake_hist": {"_src": {}}}
        (self.out / "cache.json").write_text(json.dumps(kept))
        with mock.patch.object(lane_board.intake, "run_issue_list", return_value=None):
            lane_board.tick(self.out, full=True, now=self.fx["now"])
        after = json.loads((self.out / "cache.json").read_text())
        self.assertEqual(after["intake"]["example/x"]["as_of"], 1.0)
        self.assertIn("NCC-74656", after["machines"])

    def test_no_trend_and_no_history_row_while_a_machine_is_unread(self):
        with mock.patch.object(lane_board.intake, "run_issue_list", return_value=None):
            lane_board.tick(self.out, now=self.fx["now"], remote_runner=self.refused)
        model = json.loads((self.out / "model.json").read_text())
        for key, trend in model["trend"].items():
            self.assertEqual(trend["unknown"], ["NCC-74656"], key)
            self.assertNotIn("delta", trend)
        self.assertFalse((self.out / "history.tsv").exists())

    def test_no_trend_and_no_history_row_while_a_machine_list_is_old(self):
        self.out.mkdir(parents=True, exist_ok=True)
        listing = json.dumps({"schema": "lanes-1", "machine": "tower", "built_at": self.fx["now"] - 86400, "lanes": [OtherMachineTests.ROW]})
        cache = {"machines": {"NCC-74656": {"read_at": 0, "list": lbm.validate_lane_file(listing)}}}
        (self.out / "cache.json").write_text(json.dumps(cache))
        with mock.patch.object(lane_board.intake, "run_issue_list", return_value=None):
            lane_board.tick(self.out, now=self.fx["now"], remote_runner=self.refused)
        model = json.loads((self.out / "model.json").read_text())
        for key, trend in model["trend"].items():
            self.assertEqual(trend["old"], ["NCC-74656"], key)
            self.assertNotIn("delta", trend)
            self.assertNotIn("yesterday", trend)
        self.assertFalse((self.out / "history.tsv").exists())

    def test_the_p0_command_and_the_tick(self):
        self.assertEqual(lane_board.main(["p0", "add", "made-up", "Made-up leak", "old key refused", "--out-dir", str(self.out)]), 0)
        with mock.patch.object(lane_board.intake, "run_issue_list", return_value=None):
            lane_board.tick(self.out, now=self.fx["now"])
        model = json.loads((self.out / "model.json").read_text())
        self.assertIn("Made-up leak", [t["title"] for t in model["intake"]["tickets"] if t["flag"] == "P0"])
        self.assertEqual(lane_board.main(["p0", "close", "made-up", "nope", "--out-dir", str(self.out)]), 1)
        self.assertEqual(lane_board.main(["p0", "close", "made-up", "https://example.com/p", "--out-dir", str(self.out)]), 0)


if __name__ == "__main__":
    unittest.main()

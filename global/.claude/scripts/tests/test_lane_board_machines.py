"""The lane board shows two machines' lanes. Made-up lane lists and a fake gh; nothing asks GitHub."""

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
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402
import lane_board_machines as lbm  # noqa: E402

NOW = 1_800_000_000.0
BEAT = "2026-12-12T17:16:07-05:00 tower up_hours=3 lanes=2 mem_free_mb=20606"


def row(name, **extra):
    base = {"name": name, "repo": "made-up-repo", "engine": "claude", "model": "fable", "state": "working", "group": "working",
            "report_line1": "WORKING 9:00 AM | made-up step", "report_time": NOW - 600, "report_verdict": "written",
            "waits_on": "", "cards": [12, 14]}
    base.update(extra)
    return base


def list_text(rows, built=NOW - 300, machine="tower"):
    return json.dumps({"schema": "lanes-1", "machine": machine, "built_at": built, "lanes": rows})


class FakeGh:
    """gh api for the two tower files; answers from a dict, counts calls."""

    def __init__(self, files):
        self.files = files
        self.calls = []

    def __call__(self, cmd, **kw):
        path = [c for c in cmd if c.startswith("repos/")][0].split("/contents/", 1)[1]
        self.calls.append(path)
        text = self.files.get(path)
        if text is None:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 404")
        return subprocess.CompletedProcess(cmd, 0, text, "")


class ListTests(unittest.TestCase):
    def test_a_good_list_is_accepted_and_cut_down_to_the_known_fields(self):
        data = lbm.validate_lane_file(list_text([row("a-lane"), row("b-lane", state="stopped", group="idle")]))
        self.assertEqual([r["name"] for r in data["lanes"]], ["a-lane", "b-lane"])
        self.assertEqual(data["lanes"][0]["cards"], [12, 14])

    def test_a_list_with_a_field_it_may_not_carry_is_refused(self):
        bad = row("a-lane")
        bad["token"] = "made-up-secret-value"
        with self.assertRaisesRegex(lbm.LaneListError, "field it may not carry"):
            lbm.validate_lane_file(list_text([bad]))
        with self.assertRaisesRegex(lbm.LaneListError, "field it may not carry"):
            lbm.validate_lane_file(json.dumps({"schema": "lanes-1", "built_at": NOW, "lanes": [], "extra": 1}))

    def test_wrong_schema_not_json_too_big_and_nameless_are_refused(self):
        for text, why in (("not json", "not JSON"), (json.dumps({"schema": "lanes-2", "built_at": 1, "lanes": []}), "schema"),
                          (list_text([{"state": "x"}]), "no name"), (" " * (lbm.MAX_BYTES + 1), "KB"),
                          (json.dumps({"schema": "lanes-1", "built_at": "soon", "lanes": []}), "build time")):
            with self.assertRaisesRegex(lbm.LaneListError, why):
                lbm.validate_lane_file(text)
        with self.assertRaisesRegex(lbm.LaneListError, "more than"):
            lbm.validate_lane_file(list_text([row(f"l{i}") for i in range(lbm.MAX_LANES + 1)]))

    def test_export_drops_unknown_fields_and_long_text_and_controls(self):
        long = row("a-lane", report_line1="x" * 500 + "\x07", fingerprint="abc", brief={"deep": 1})
        text = lbm.export_lanes([long, {"no": "name"}], "tower", NOW)
        data = lbm.validate_lane_file(text)
        self.assertEqual(len(data["lanes"]), 1)
        self.assertLessEqual(len(data["lanes"][0]["report_line1"]), 200)
        self.assertNotIn("fingerprint", data["lanes"][0])
        self.assertNotIn("\x07", text)

    def test_the_heartbeat_line_is_read_and_a_bad_one_is_not(self):
        beat = lbm.parse_heartbeat(BEAT)
        self.assertEqual((beat["up_hours"], beat["lanes"], beat["idle_min"]), (3, 2, None))
        self.assertEqual(lbm.parse_heartbeat(BEAT + " idle_min=7")["idle_min"], 7)
        self.assertIsNone(lbm.parse_heartbeat("not a heartbeat"))


class ReadTests(unittest.TestCase):
    def read(self, files, cache=None, now=NOW, **kw):
        problems = []
        gh = FakeGh(files)
        out = lbm.read_remote(now, {} if cache is None else cache, problems, runner=gh, **kw)
        return out, problems, gh

    def test_a_fresh_list_gives_the_towers_lanes(self):
        out, problems, _ = self.read({lbm.LIST_PATH: list_text([row("t-one"), row("t-two")]), lbm.HEARTBEAT_PATH: BEAT})
        self.assertEqual((out["state"], len(out["lanes"])), ("fresh", 2))
        self.assertEqual(problems, [])

    def test_an_old_list_is_stale_and_says_how_old(self):
        out, _, _ = self.read({lbm.LIST_PATH: list_text([row("t-one")], built=NOW - 3 * 3600), lbm.HEARTBEAT_PATH: BEAT})
        self.assertEqual(out["state"], "stale")
        self.assertAlmostEqual(out["list_age"], 3 * 3600)

    def test_a_missing_list_falls_back_to_the_heartbeat_not_to_zero(self):
        out, _, _ = self.read({lbm.HEARTBEAT_PATH: BEAT})
        self.assertEqual(out["state"], "heartbeat")
        self.assertEqual(out["heartbeat"]["lanes"], 2)
        self.assertEqual(out["lanes"], [])

    def test_nothing_published_reads_as_no_reading(self):
        out, problems, _ = self.read({})
        self.assertEqual(out["state"], "none")
        self.assertTrue(any("could not be read" in p for p in problems))

    def test_a_refused_list_is_a_problem_line_and_the_heartbeat_still_shows(self):
        out, problems, _ = self.read({lbm.LIST_PATH: "not json", lbm.HEARTBEAT_PATH: BEAT})
        self.assertEqual(out["state"], "heartbeat")
        self.assertTrue(any("refused" in p for p in problems))

    def test_five_minutes_of_cache_then_a_new_read_and_a_failed_read_keeps_the_last_good_list(self):
        cache = {}
        _, _, gh = self.read({lbm.LIST_PATH: list_text([row("t-one")]), lbm.HEARTBEAT_PATH: BEAT}, cache)
        again, _, gh2 = self.read({}, cache, now=NOW + 60)
        self.assertEqual(gh2.calls, [], "inside five minutes GitHub is not asked again")
        self.assertEqual(len(again["lanes"]), 1)
        later, problems, gh3 = self.read({}, cache, now=NOW + 600)
        self.assertEqual(len(gh3.calls), 2)
        self.assertEqual(len(later["lanes"]), 1, "a failed read keeps the last good list")
        self.assertTrue(problems)

    def test_the_raw_read_asks_for_the_main_branch_file_only(self):
        seen = []

        def runner(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "")
        lbm._gh_raw(lbm.LIST_PATH, runner)
        cmd = seen[0]
        self.assertEqual(cmd[:3], ["gh", "api", "-X"])
        self.assertIn("repos/TortoiseWolfe/workspace/contents/hub/tower/lanes.json", cmd)


class MergeTests(unittest.TestCase):
    def test_every_row_carries_its_machine_and_a_clashing_name_is_renamed(self):
        local = [row("same-name"), row("mine")]
        remote = {"lanes": [row("same-name"), row("theirs")]}
        rows = lbm.merge_lanes(local, remote, "NX-01")
        self.assertEqual([(r["name"], r["machine"]) for r in rows],
                         [("same-name", "NX-01"), ("mine", "NX-01"), ("same-name@NCC-74656", "NCC-74656"), ("theirs", "NCC-74656")])
        self.assertNotIn("machine", local[0], "the local rows are copied, never changed")

    def test_the_machine_strip_counts_each_side_apart(self):
        remote = {"state": "fresh", "list_age": 120.0, "heartbeat": None, "heartbeat_age": None,
                  "lanes": [row("t1"), row("t2", group="waiting"), row("t3", group="idle")]}
        rows = lbm.machine_rows("NX-01", [row("a"), row("b")], remote)
        self.assertEqual([(m["name"], m["lanes"], m["working"]) for m in rows], [("NX-01", 2, 2), ("NCC-74656", 3, 1)])
        self.assertEqual(rows[1]["waiting"], 1)


class TickTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture_home(self)
        env = mock.patch.dict(os.environ, board_env(self.fx))
        env.start()
        self.addCleanup(env.stop)
        for gh_reader in (mock.patch.object(lane_board, "run_egg_issues", return_value=None),
                          mock.patch.object(lane_board.intake, "run_issue_list", return_value=None)):
            gh_reader.start()
            self.addCleanup(gh_reader.stop)
        old_home, old_cache = hd.HOME, hd.DECK_CACHE
        self.addCleanup(lambda: setattr(hd, "HOME", old_home))
        self.addCleanup(lambda: setattr(hd, "DECK_CACHE", old_cache))
        hd.HOME = self.fx["home"]

    def build(self, files, **kw):
        out = self.fx["state"] / "lane-board"
        gh = FakeGh(files)
        lane_board.tick(out, full=True, now=self.fx["now"], remote_runner=gh, **kw)
        return json.loads((out / "model.json").read_text()), gh

    def test_the_model_holds_both_machines_lanes_each_marked_and_the_counts_include_both(self):
        built = self.fx["now"] - 120
        files = {lbm.LIST_PATH: list_text([row("tower-lane-one"), row("tower-lane-two", group="waiting", state="working")], built=built),
                 lbm.HEARTBEAT_PATH: BEAT}
        model, _ = self.build(files)
        by_machine = {}
        for r in model["lanes"]:
            by_machine.setdefault(r["machine"], []).append(r["name"])
        self.assertEqual(sorted(by_machine["NCC-74656"]), ["tower-lane-one", "tower-lane-two"])
        self.assertTrue(by_machine.get(model["machine"]), "this machine's own lanes are still there")
        names = [m["name"] for m in model["machines"]]
        self.assertEqual(names, [model["machine"], "NCC-74656"])
        self.assertEqual(model["machines"][1]["state"], "fresh")
        self.assertIn("working", model["summary"])

    def test_the_tower_lane_cards_reach_the_card_list(self):
        files = {lbm.LIST_PATH: list_text([row("tower-lane-one", cards=[4242])], built=self.fx["now"] - 60)}
        model, _ = self.build(files)
        far = [r for r in model["lanes"] if r["machine"] == "NCC-74656"]
        self.assertEqual(far[0]["cards"], [4242])

    def test_a_tick_that_is_not_told_to_read_never_asks_github(self):
        out = self.fx["state"] / "lane-board"
        with mock.patch.object(lbm, "_gh_raw", side_effect=AssertionError("asked GitHub")):
            lane_board.tick(out, full=True, now=self.fx["now"])
        model = json.loads((out / "model.json").read_text())
        self.assertEqual(model["machines"][1]["state"], "none")

    def test_export_lanes_prints_a_list_the_tower_could_publish(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(lane_board.main(["export-lanes"]), 0)
        data = lbm.validate_lane_file(buf.getvalue())
        self.assertEqual(data["schema"], "lanes-1")
        self.assertTrue(data["lanes"])


if __name__ == "__main__":
    unittest.main()

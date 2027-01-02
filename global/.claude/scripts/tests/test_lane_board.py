"""The lane board is built only from made-up files and a fake tmux."""

import contextlib
import io
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(HERE))
from lane_board_common import FIXTURES, board_env, fixture_home, project_slug, tmux_calls  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board  # noqa: E402


class LaneBoardTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture_home(self)
        self.env = mock.patch.dict(os.environ, board_env(self.fx))
        self.env.start()
        self.addCleanup(self.env.stop)
        for gh_reader in (mock.patch.object(lane_board, "run_egg_issues", return_value=None),
                          mock.patch.object(lane_board.intake, "run_issue_list", return_value=None)):
            gh_reader.start()   # no test asks GitHub
            self.addCleanup(gh_reader.stop)
        old_home, old_cache = hd.HOME, hd.DECK_CACHE
        self.addCleanup(lambda: setattr(hd, "HOME", old_home))
        self.addCleanup(lambda: setattr(hd, "DECK_CACHE", old_cache))
        hd.HOME = self.fx["home"]

    def lanes(self):
        return lane_board.collect_lanes(now_ts=self.fx["now"], cache={}, full=True)

    def test_a_stopped_lane_and_a_failed_report_line_are_failed_never_working(self):
        self.assertEqual(lane_board._group("stopped", "", "", "not yet"), "failed")
        done_line = "DONE 10 Dec | PRs 122 and 123 merged"
        self.assertEqual(lane_board._group("stopped", lane_board._line1_word(done_line), "", "written"), "idle")
        self.assertEqual(lane_board._group("stopped", "QUEUE EMPTY", "", "written"), "idle")
        self.assertEqual(lane_board._group("stopped", "BLOCKED", "", "written"), "failed")
        self.assertEqual(lane_board._group("working", "FAILED", "", "written"), "working")  # busy now beats a stale line 1
        self.assertEqual(lane_board._group("working", "WORKING", "", "written"), "working")
        self.assertEqual(lane_board._group("done", "DONE", "", "written"), "idle")

    def test_a_dead_run_older_than_a_week_is_history_not_failed(self):
        # 13 Dec 2026: 52 headless runs that died weeks ago (exit1, exit3, exit75) counted as failed for ever
        now = 2_000_000_000.0
        day = 86400

        def rec(state, line1, age_days, group="failed"):
            return {"state": state, "group": group, "report_line1": line1, "last_active": now - age_days * day}

        for state in ("exit1", "exit3", "exit75", "error"):
            self.assertEqual(lane_board._aged_group(rec(state, "", 2), now), "failed", state)
            self.assertEqual(lane_board._aged_group(rec(state, "", 8), now), "idle", state)
        self.assertEqual(lane_board._aged_group(rec("exit1", "FAILED exit 1 | no report", 30), now), "idle")
        # the other failure kinds keep their own rules
        self.assertEqual(lane_board._aged_group(rec("exit1", "BLOCKED: a guard refused", 30), now), "failed")
        self.assertEqual(lane_board._aged_group(rec("stopped", "", 30), now), "failed")
        self.assertEqual(lane_board._aged_group(rec("no window", "", 30), now), "failed")
        # no known activity time: nothing ages out
        self.assertEqual(lane_board._aged_group({"state": "exit3", "group": "failed", "report_line1": ""}, now), "failed")
        # a lane in another group is never touched
        self.assertEqual(lane_board._aged_group(rec("exit3", "", 30, group="waiting"), now), "waiting")

    def test_last_active_is_the_newest_of_report_log_and_start_day(self):
        folder = self.fx["home"] / "la"
        folder.mkdir()
        log = folder / "out.log"
        log.write_text("x")
        os.utime(log, (1_700_000_000, 1_700_000_000))
        newest = lane_board._last_active({"date": "2020-01-01"}, 1_600_000_000.0, log)
        self.assertEqual(newest, 1_700_000_000.0)
        # with only the start day known, the end of that day is the answer
        day_end = lane_board._last_active({"date": "2020-01-01"}, None, None)
        self.assertTrue(1_577_836_800 < day_end <= 1_577_836_800 + 2 * 86400 + 3600 * 5)
        self.assertIsNone(lane_board._last_active({"date": "-"}, None, None))

    def test_a_merged_lane_that_mentions_a_quota_is_finished_not_failed(self):
        # issues 128 and 130: line 1 starting MERGED is a finished word, whatever the line says about an engine's quota
        line = ("MERGED PR 125 merged (b96f6f544b); agy hit its quota (resets in about 6.5 days) after writing the diff. "
                "Next: nothing for this lane")
        word = lane_board._line1_word(line)
        self.assertEqual(word, "MERGED")
        self.assertEqual(lane_board._group("stopped", word, "", "written"), "idle")
        self.assertEqual(lane_board._group("no window", word, "", "written"), "idle")

    def test_needs_come_from_the_newest_hub_handoff_waiting_list(self):
        state = self.fx["home"] / ".claude" / "state"
        old = state / "hub-handoff-old.md"
        old.write_text("## Waiting on Jonathan, in order\n1. Old fixture item\n")
        newest = state / "hub-handoff-new.md"
        newest.write_text(
            "# Hub hand-off\n"
            "## Waiting on Jonathan, in order\n"
            "1. Open the made-up issue https://example.test/issue/1 2. Review [fixture PR](https://github.com/example/repo/pull/2)\n"
            "3) Ship the third fixture item\n"
            "## Done\n"
            "4. Do not include this item\n"
        )
        os.utime(old, (self.fx["now"] - 20, self.fx["now"] - 20))
        os.utime(newest, (self.fx["now"], self.fx["now"]))

        self.assertEqual(lane_board.collect_needs(), [
            {"n": 1, "text": "Open the made-up issue https://example.test/issue/1", "url": "https://example.test/issue/1"},
            {"n": 2, "text": "Review fixture PR", "url": "https://github.com/example/repo/pull/2"},
            {"n": 3, "text": "Ship the third fixture item"},
        ])

    def test_only_the_numbered_waiting_items_count_not_the_later_line_or_the_moved_section(self):
        # 11 Dec 2026: the heading carries a note after its title, a Later: line lists more numbers, and a Moved section follows
        text = (
            "# Hub hand-off\n"
            "## Waiting on Jonathan, in order (cut from 14 to 2 today + 2 later; the rest moved below)\n"
            "1. First fixture item\n"
            "   it carries on here\n"
            "2. Second fixture item\n"
            "Later: a rules pass (accept picks); 3. a later one, 4. another later one\n"
            "Monday window: the fixture-lane list\n"
            "## Moved off his list (owner holds it)\n"
            "5. A moved item\n"
            "## Done\n"
            "6. A done item\n")
        self.assertEqual(lane_board._parse_needs(text), [
            {"n": 1, "text": "First fixture item it carries on here"},
            {"n": 2, "text": "Second fixture item"},
        ])
        bold = "**Waiting on Jonathan, in order**\n1. One\n**Moved off his list**\n2. Two\n"
        self.assertEqual(lane_board._parse_needs(bold), [{"n": 1, "text": "One"}])

    def test_an_item_marked_done_is_not_on_his_list(self):
        text = ("## Waiting on Jonathan, in order\n"
                "1. Real fixture item\n"
                "2. (Done: fixture thing finished 12 Dec) its old text\n"
                "3. **(done: another fixture)** more\n"
                "4. Another real fixture item\n")
        self.assertEqual([i["n"] for i in lane_board._parse_needs(text)], [1, 4])

    def test_a_hand_off_item_is_matched_to_the_lane_it_names(self):
        lanes = [
            {"name": "alpha-prep", "folder": "2026-12-05-alpha-prep", "draft_ids": []},
            {"name": "beta-mail", "folder": "2026-12-06-beta-mail", "draft_ids": ["r1969659591086847741"]},
            {"name": "gamma", "folder": "2026-12-06-gamma", "draft_ids": []},
            {"name": "beta", "folder": "2026-12-06-beta", "draft_ids": []},
            {"name": "delta", "folder": "2026-12-06-delta", "draft_ids": [],
             "refs": ["https://example.test/accelerator/apply", "made-up-script-60s.md"]},
            {"name": "echo", "folder": "2026-12-06-echo", "draft_ids": [], "refs": ["https://example.test/shared"]},
            {"name": "fox", "folder": "2026-12-06-fox", "draft_ids": [], "refs": ["https://example.test/shared"]},
            {"name": "older", "folder": "2026-12-06-older", "draft_ids": ["r1111111111111111"]},
            {"name": "newer", "folder": "2026-12-06-newer", "draft_ids": ["r7766554433221100", "r1111111111111111"]},
        ]
        items = [
            {"n": 1, "text": "Record the video (alpha-prep has the script)"},
            {"n": 2, "text": "Draft r1969659591086847741: his send word"},
            {"n": 3, "text": "Decision U (gamma cards.md): production has no form"},
            {"n": 4, "text": "Read lanes/2026-12-06-beta/report.md first"},
            {"n": 5, "text": "Pay the made-up bill"},
            {"n": 6, "text": "Look at beta-mail-old, which is another thing"},
            {"n": 7, "text": "Record from hub/made-up-script-60s.md and attach at https://example.test/accelerator/apply"},
            {"n": 8, "text": "Two lanes name https://example.test/shared, so neither is picked"},
            {"n": 9, "text": "Draft r7766554433221100 (replaces r1111111111111111): his send word"},
        ]
        matched = lane_board.match_needs(items, lanes)
        self.assertEqual([i.get("lane") for i in matched], ["alpha-prep", "beta-mail", "gamma", "beta", None, None, "delta", None, "newer"])
        self.assertEqual([i["n"] for i in matched], [1, 2, 3, 4, 5, 6, 7, 8, 9])
        refs = lane_board.lane_refs("see hub/notes/made-up-script-60s.md and report.md, lanes/x/cards.md, https://Example.test/a/b.\n",
                                    "also https://example.test/a/b and notes.md")
        self.assertEqual(refs, ["https://example.test/a/b", "made-up-script-60s.md"])

    def test_a_ready_lane_that_asks_nothing_is_idle_and_one_that_asks_is_waiting(self):
        # 11 Dec 2026: a READY lane whose report asked nothing was counted as needing Jonathan
        folder = self.fx["lanes"] / "2026-12-07-idle-fixture"
        report, cards = folder / "report.md", folder / "cards.md"

        def row():
            return next(r for r in lane_board.collect_lanes(now_ts=self.fx["now"], cache={}, full=True) if r["name"] == "idle-fixture")

        report.write_text("READY 9:00 AM | PR 5 merged on green, nothing for anyone\n\n## Proof\n- a link\n## Questions for Jonathan\n- none\n")
        quiet = row()
        self.assertEqual((quiet["group"], quiet["asks"]), ("idle", ""))
        self.assertIn("nothing asked", quiet["idle_why"])

        report.write_text("READY 9:00 AM | PR 5 merged\n\n## Questions for Jonathan\n- Which of the two made-up names?\n")
        self.assertEqual((row()["group"], row()["asks"]), ("waiting", "question"))

        report.write_text("READY 9:00 AM | PR 5 merged\n")
        cards.write_text("# Cards\n## Decision A: ship the made-up form?\nQuestion: yes or no\n")
        self.assertEqual((row()["group"], row()["asks"]), ("waiting", "question"))
        cards.write_text("")
        self.assertEqual(row()["group"], "idle")

        report.write_text("STEP-FOR-JONATHAN 9:00 AM | open https://example.test/form\n")
        self.assertEqual((row()["group"], row()["asks"]), ("waiting", "step"))
        report.write_text("QUESTION 9:00 AM | which name?\n")
        self.assertEqual((row()["group"], row()["asks"]), ("waiting", "question"))
        # a BLOCKED lane that names Jonathan keeps asking him, as before
        report.write_text("BLOCKED 9:00 AM | (Jonathan to pay the made-up bill)\n")
        self.assertEqual(row()["group"], "waiting")

    def test_the_lane_rows_carry_the_draft_ids_and_folder_a_hand_off_item_can_name(self):
        folder = self.fx["lanes"] / "2026-12-07-idle-fixture"
        (folder / "report.md").write_text("READY 9:00 AM | made-up draft\n- draft r1969659591086847741 is staged\n")
        row = next(r for r in self.lanes() if r["name"] == "idle-fixture")
        self.assertEqual(row["draft_ids"], ["r1969659591086847741"])
        self.assertEqual(row["folder"], "2026-12-07-idle-fixture")

    def test_the_needs_in_the_model_name_their_lane(self):
        state = self.fx["home"] / ".claude" / "state"
        (state / "hub-handoff-new.md").write_text(
            "## Waiting on Jonathan, in order\n1. Open the form from step-fixture\n2. Pay the made-up bill\n")
        lanes = self.lanes()
        needs = lane_board.collect_needs(lanes)
        self.assertEqual([n.get("lane") for n in needs], ["step-fixture", None])

    def test_needs_are_empty_when_there_is_no_hub_handoff(self):
        self.assertEqual(lane_board.collect_needs(), [])

    def hand_off(self, *section):
        state = self.fx["home"] / ".claude" / "state"
        (state / "hub-handoff-new.md").write_text(
            "\n".join(["# Hub hand-off", "## Waiting on Jonathan, in order", *section, "## Done", "9. A done item", ""]))

    def list_file(self, name="made-up-lane/list.md", text=None):
        path = self.fx["home"] / ".claude" / "state" / "lanes" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text is not None else
                        "## Waiting on Jonathan, in order\n3. Listed fixture item\n1. Another listed fixture item\n"
                        "2. (Done: a finished fixture) old text\n")
        return path

    def assert_list_refused(self, name):
        self.hand_off(f"List: {name}", "1. Fixture item kept in the hand-off")
        self.assertEqual(lane_board.collect_needs(), [
            {"n": 1, "text": "Fixture item kept in the hand-off"},
            {"n": 2, "text": lane_board.LIST_UNREAD},
        ])

    def test_a_list_line_takes_the_items_from_that_file_in_its_order(self):
        self.list_file()
        self.hand_off("List: L/made-up-lane/list.md", "1. Fixture item kept in the hand-off")
        self.assertEqual(lane_board.collect_needs(), [
            {"n": 3, "text": "Listed fixture item"}, {"n": 1, "text": "Another listed fixture item"}])

    def test_a_list_line_under_a_numbered_item_is_not_part_of_its_text(self):
        self.hand_off("1. Fixture item kept in the hand-off", "List: `L/made-up-lane/absent.md`")
        self.assertEqual(lane_board.collect_needs()[0], {"n": 1, "text": "Fixture item kept in the hand-off"})

    def test_a_missing_list_file_falls_back_and_says_so(self):
        self.assert_list_refused("L/made-up-lane/absent.md")

    def test_a_list_path_that_climbs_out_or_is_not_markdown_is_refused(self):
        state = self.fx["home"] / ".claude" / "state"
        outside = state / "outside.md"
        outside.write_text("## Waiting on Jonathan, in order\n1. Must never be shown\n")
        inside = self.list_file()
        (inside.parent / "list.txt").write_text(inside.read_text())
        (inside.parent / "link.md").symlink_to(outside)
        for name in ("L/../outside.md", "L/made-up-lane/../../outside.md", str(outside), f"L/{outside}",
                     "L/made-up-lane/list.txt", "L/made-up-lane/link.md", "made-up-lane/list.md"):
            with self.subTest(name=name):
                self.assert_list_refused(name)

    def test_an_oversized_list_file_or_one_without_the_heading_is_refused(self):
        self.list_file(text="## Waiting on Jonathan, in order\n1. Big\n" + "x" * lane_board.LIST_LIMIT)
        self.assert_list_refused("L/made-up-lane/list.md")
        self.list_file(text="1. An item with no heading\n")
        self.assert_list_refused("L/made-up-lane/list.md")

    def test_an_address_after_list_stays_the_items_own_text(self):
        self.list_file()
        self.hand_off("1. Pick from the made-up list", "   List: https://example.test/vendors")
        self.assertEqual(lane_board.collect_needs(), [{
            "n": 1, "text": "Pick from the made-up list List: https://example.test/vendors",
            "url": "https://example.test/vendors"}])
        self.hand_off("List: https://example.test/notes.md", "List: red/blue", "List: L/made-up-lane/list.md")
        self.assertEqual([i["n"] for i in lane_board.collect_needs()], [3, 1])

    def test_a_list_line_may_be_a_bullet_or_bold(self):
        self.list_file()
        for line in ("- List: L/made-up-lane/list.md", "**List:** L/made-up-lane/list.md",
                     "**List**: `L/made-up-lane/list.md`"):
            with self.subTest(line=line):
                self.hand_off(line)
                self.assertEqual([i["n"] for i in lane_board.collect_needs()], [3, 1])

    def test_a_list_file_with_nothing_numbered_is_refused_and_one_all_done_is_empty(self):
        self.list_file(text="## Waiting on Jonathan, in order\n- A bulleted fixture item\n")
        self.assert_list_refused("L/made-up-lane/list.md")
        self.list_file(text="## Waiting on Jonathan, in order\n1. (Done: fixture) old text\n")
        self.hand_off("List: L/made-up-lane/list.md", "1. Fixture item kept in the hand-off")
        self.assertEqual(lane_board.collect_needs(), [])

    def test_without_a_list_line_the_hand_off_reads_as_before(self):
        self.list_file()
        self.hand_off("1. List: the made-up groceries", "List: nothing to name", "2. Read L/made-up-lane/list.md")
        self.assertEqual(lane_board.collect_needs(), [
            {"n": 1, "text": "List: the made-up groceries List: nothing to name"},
            {"n": 2, "text": "Read L/made-up-lane/list.md"}])

    def test_listed_items_name_their_lane(self):
        self.list_file(text="## Waiting on Jonathan, in order\n1. Open the form from step-fixture\n")
        self.hand_off("List: L/made-up-lane/list.md")
        self.assertEqual([n.get("lane") for n in lane_board.collect_needs(self.lanes())], ["step-fixture"])

    def test_the_headline_counts_working_from_the_lanes_it_summarizes(self):
        # 10 Dec 2026: the headline said "0 working" while two busy lanes sat under waiting and failed
        rows = [{"group": "waiting", "state": "working"}, {"group": "waiting", "state": "dialog"},
                {"group": "working", "state": "working"}, {"group": "failed", "state": "stopped"},
                {"group": "idle", "state": "done"}]
        self.assertEqual(lane_board.lane_summary(rows),
                         "Lane board · 2 waiting (1 busy) · 0 blocked · 1 failed · 1 working · 1 idle")
        self.assertEqual(lane_board.lane_summary([{"group": "idle", "state": "done"}]),
                         "Lane board · 0 waiting · 0 blocked · 0 failed · 0 working · 1 idle")
        # a busy lane with a BLOCKED line 1 is blocked, not working (13 Dec 2026, issue 227), and the headline counts it as blocked
        group = lane_board._group("working", "BLOCKED", "", "written")
        self.assertEqual(lane_board.lane_summary([{"group": group, "state": "working", "report_line1": "BLOCKED (someone)"}]),
                         "Lane board · 0 waiting · 1 blocked · 0 failed · 0 working · 0 idle")

    def test_lane_groups_order_and_dispatcher_failure_does_not_override_a_written_report(self):
        # This is the stale dispatcher case: the report is the live source of state.
        self.assertIn("idle-fixture", json.loads(
            (self.fx["state"] / "openclaw-dispatch.json").read_text())["lanes"])
        rows = self.lanes()
        groups = [row["group"] for row in rows]
        self.assertEqual(groups, sorted(groups, key={"waiting": 0, "failed": 1, "working": 2, "idle": 3}.get))
        waiting = [row for row in rows if row["group"] == "waiting"]
        self.assertEqual([row["name"] for row in waiting], ["dialog-fixture", "step-fixture"])
        self.assertEqual(next(row for row in rows if row["name"] == "dialog-fixture")["state"], "dialog")
        idle = next(row for row in rows if row["name"] == "idle-fixture")
        self.assertEqual(idle["group"], "idle")
        self.assertNotEqual(idle["group"], "failed")
        exit_lane = next(row for row in rows if row["name"] == "exit-fixture")
        self.assertEqual(exit_lane["group"], "failed")
        self.assertEqual(next(row for row in rows if row["name"] == "missing-index-fixture")["state"], "unknown lane")

    def test_a_window_with_no_index_row_and_no_folder_is_a_no_report_row_not_a_crash(self):
        # 13 Dec 2026: a tmux window named "fleet" (an ssh prompt, no index row, no hand-off folder) made every tick raise
        # AttributeError in _unknown_lane (report.stat() on None) and the board went stale after the reboot.
        (self.fx["tmux"] / "fleet.window").write_text(f"fleet {self.fx['now']} ssh\n")
        (self.fx["tmux"] / "fleet.cmd").write_text("ssh\n")
        row = next(item for item in self.lanes() if item["name"] == "fleet")
        self.assertEqual(row["state"], "unknown lane")
        self.assertIsNone(row["report_time"])
        self.assertEqual(row["report_verdict"], "not yet")
        direct = lane_board._unknown_lane("fleet", None, self.fx["now"])
        self.assertIsNone(direct["report_time"])
        self.assertEqual(direct["report_line1"], "")

    def test_newest_report_first_and_waiting_dialog_never_sends_a_key(self):
        rows = self.lanes()
        working = [row for row in rows if row["group"] == "waiting"]
        self.assertGreaterEqual(working[0]["report_time"], working[1]["report_time"])
        self.assertTrue(any("dialog-fixture" in call for call in tmux_calls(self.fx)))
        self.assertFalse(any("send-keys" in call for call in tmux_calls(self.fx)))

    def test_context_threshold_later_date_and_lane_card_links(self):
        row = next(item for item in self.lanes() if item["name"] == "working-fixture")
        self.assertEqual((row["context_k"], row["recycle_k"]), (91, 120))
        self.assertFalse(row["context_warning"])
        self.assertIn("91K of 120K", lane_board._lane_row(row))
        transcript = (self.fx["home"] / ".claude" / "projects" /
                      project_slug(self.fx["repo"]) / "fixture-working-fixture.jsonl")
        entry = json.loads(transcript.read_text())
        entry["message"]["usage"]["cache_read_input_tokens"] = 95_000
        transcript.write_text(json.dumps(entry) + "\n")
        near_limit = next(item for item in self.lanes() if item["name"] == "working-fixture")
        self.assertEqual(near_limit["context_k"], 96)
        self.assertTrue(near_limit["context_warning"])
        self.assertIn(2404, row["cards"])
        report = self.fx["lanes"] / "2026-12-07-idle-fixture" / "report.md"
        report.write_text("DONE by Wed 9 Dec | card 2405\n")
        rows = lane_board.collect_lanes(now_ts=self.fx["now"], cache={}, full=True)
        self.assertTrue(next(item for item in rows if item["name"] == "idle-fixture")["later_date_flag"])
        missing = next(item for item in rows if item["name"] == "missing-index-fixture")
        self.assertEqual(missing["state"], "unknown lane")

    def test_lane_markup_is_inert_in_the_rendered_page(self):
        model = {"schema": 1, "built_at": self.fx["now"], "checked_at": self.fx["now"], "machine": "fixture",
                 "summary": "fixture", "lanes": [{"name": "safe", "group": "idle", "state": "idle",
                 "repo": "fixture", "report_line1": '<script>alert("x")</script>', "report_time": self.fx["now"],
                 "report_verdict": "written", "model": "sonnet", "engine": "claude", "context_k": None,
                 "recycle_k": None, "context_warning": False, "cards": [], "later_date_flag": False,
                 "waits_on": ""}], "gauges": {}, "cards": [], "problems": []}
        page = lane_board.render_html(model)
        self.assertNotIn('<script>alert("x")</script>', page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("\\u003cscript", page)
        self.assertIn('http-equiv="Content-Security-Policy"', page)
        self.assertIn('http-equiv="refresh" content="60"', page)

    def console_log(self, *lines):
        path = self.fx["state"] / "console-probe.log"
        path.write_text("".join(l + "\n" for l in lines))
        return path

    def test_console_gauge_reads_the_worker_keys_own_line_not_the_last_line(self):
        now = datetime(2026, 12, 20, 12, 0).timestamp()
        ok_cost = "2026-12-20 07:45 LIVE ok: the cost key answers"
        # a dead worker key with a healthy cost key after it: not OK
        path = self.console_log("2026-12-19 07:45 LIVE ok: the Console key answers",
                                "2026-12-20 07:45 LIVE key:401: raised one hub-list line", ok_cost)
        got = lane_board._console(path, now)
        self.assertFalse(got["ok"])
        self.assertEqual(got["status_word"], "key:401")
        self.assertEqual(got["as_of"], datetime(2026, 12, 20, 7, 45).timestamp())
        # a healthy worker key with a failing cost key after it: OK
        path = self.console_log("2026-12-20 07:45 LIVE ok: the Console key answers",
                                "2026-12-20 07:45 LIVE cost-key:401 still failing, already raised on 2026-12-19: no new line")
        self.assertTrue(lane_board._console(path, now)["ok"])
        # the cost key's skipped and ok lines never stand in for the worker key
        path = self.console_log("2026-12-20 07:45 LIVE cost key: skipped, none on this machine",
                                "2026-12-20 07:45 LIVE ok: the cost key answers")
        self.assertIsNone(lane_board._console(path, now))
        # a worker key that failed days ago and a cost key that is fine today stays failed
        path = self.console_log("2026-12-18 07:45 LIVE limit:2026-12-21: raised one hub-list line", ok_cost)
        self.assertFalse(lane_board._console(path, now)["ok"])

    def test_console_gauge_still_reads_an_old_log_with_no_cost_lines(self):
        path = self.console_log("2026-12-17 07:45 LIVE ok: the Console key answers")
        got = lane_board._console(path, datetime(2026, 12, 17, 9, 0).timestamp())
        self.assertTrue(got["ok"])
        self.assertFalse(got["stale"])
        self.assertIsNone(lane_board._console(self.fx["state"] / "missing.log", 0))

    def test_gauge_ages_limits_disagreement_reset_and_missing_values(self):
        gauges = lane_board.collect_gauges(now_ts=self.fx["now"], cache={}, full=True, spend_data={
            "hub": {"usd": 0}, "lanes": [], "total": 0, "ingested_at": self.fx["now"] - 30,
        })
        week = gauges["week"]
        self.assertEqual(week["headline"]["age_limit_s"], 1800)
        self.assertEqual(week["crosschecks"][0]["age_limit_s"], 26 * 3600)
        self.assertEqual(week["crosschecks"][1]["age_limit_s"], 90 * 60)
        self.assertTrue(week["disagree"])
        self.assertEqual(week["burn_per_day"], 8.5)
        self.assertEqual(week["projected"], 95.1)
        self.assertEqual(week["reset_at"], datetime(2026, 12, 9, 11, 0,
                         tzinfo=ZoneInfo("America/New_York")).timestamp())
        self.assertGreaterEqual(week["days_left"], 1)
        self.assertEqual(gauges["spend"]["lanes"], [])
        self.assertEqual(gauges["spend"]["no_spend"], True)

        statusline = self.fx["home"] / ".config/ledger/statusline-rate-limits.json"
        statusline.write_text("{half")
        calibration = self.fx["home"] / ".config/ledger/limit-calibration.json"
        calibration.unlink()
        estimate = self.fx["state"] / "hub-digest-budget.txt"
        estimate.unlink()
        missing = lane_board.collect_gauges(now_ts=self.fx["now"], cache={}, full=True, spend_data=None)
        self.assertIsNone(missing["week"]["headline"]["percent"])
        self.assertIsNone(missing["week"]["crosschecks"][0]["percent"])
        self.assertIsNone(missing["week"]["crosschecks"][1]["percent"])
        self.assertIsNone(missing["spend"]["hub_usd"])

    def test_stale_readings_and_every_rendered_age_has_an_epoch(self):
        statusline = self.fx["home"] / ".config/ledger/statusline-rate-limits.json"
        statusline.write_text(json.dumps({"seven_day": {"used_percentage": 73.5},
                                           "saved_at": "2026-12-07T10:00:00Z"}))
        gauges = lane_board.collect_gauges(now_ts=self.fx["now"], cache={}, full=True, spend_data={
            "hub": {"usd": 3.0}, "lanes": [], "total": 3, "ingested_at": self.fx["now"] - 20,
        })
        self.assertTrue(gauges["week"]["headline"]["stale"])
        gauges["console"] = {"status_word": "FAIL", "as_of": self.fx["now"] - 37 * 3600, "stale": True}
        model = {"schema": 1, "built_at": self.fx["now"], "checked_at": self.fx["now"], "machine": "fixture",
                 "summary": "fixture", "lanes": [], "gauges": gauges, "cards": [], "problems": []}
        page = lane_board.render_html(model)
        self.assertIn('class="stale">Console worker key: FAIL STALE · checked daily 7:45 AM', page)
        self.assertRegex(page, r'class="age"[^>]*data-t="\d+(?:\.\d+)?"')
        self.assertNotRegex(page, r'class="age"(?![^>]*data-t=)')
        script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
        self.assertIn("textContent", script)
        self.assertNotIn("innerHTML", script)
        self.assertIn("<=600", script)
        self.assertIn('id="stopped"', page)

    def test_cards_keep_cache_punch_state_and_link_to_lanes(self):
        lanes = self.lanes()
        cards, problems = lane_board.collect_cards(now_ts=self.fx["now"], lanes=lanes, cache={})
        self.assertEqual(problems, [])
        first = next(card for card in cards if card["id"] == 2401)
        self.assertEqual(first["punch"][0]["owner"], "Ours")
        self.assertTrue(first["punch"][0]["done"])
        self.assertIn("dialog-fixture", first["lanes"])
        self.assertIn(2401, next(row for row in lanes if row["name"] == "dialog-fixture")["cards"])
        self.assertEqual(next(card for card in cards if card["id"] == 2402)["punch"], [])

    def test_a_card_an_open_inbox_line_waits_on_carries_who_and_the_line_day(self):
        inbox = self.fx["state"] / "fixture-inbox.md"
        inbox.write_text("- [ ] 2026-12-09 09:00 | Hub: Waiting on Greg: reply for card 2401 | detail\n"
                         "- [ ] 2026-12-09 09:00 | Job: card 2402 fix | detail\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HUB_INBOX": str(inbox)}):
            cards, _ = lane_board.collect_cards(now_ts=self.fx["now"], lanes=[], cache={})
            self.assertEqual(next(c for c in cards if c["id"] == 2401)["waits_on"], {"who": "greg", "day": "2026-12-09"})
            self.assertNotIn("waits_on", next(c for c in cards if c["id"] == 2402))
            inbox.write_text("", encoding="utf-8")            # the line closes: the next build drops it, even from a warm cache
            cards, _ = lane_board.collect_cards(now_ts=self.fx["now"], lanes=[], cache={})
            self.assertNotIn("waits_on", next(c for c in cards if c["id"] == 2401))

    def test_cache_missing_punch_is_never_claimed_to_be_empty(self):
        cache_path = self.fx["state"] / "deck-cards-cache.json"
        data = json.loads(cache_path.read_text())
        data["2"]["meta"]["2401"].pop("punch")
        cache_path.write_text(json.dumps(data))
        cards, _ = lane_board.collect_cards(now_ts=self.fx["now"], lanes=[], cache={})
        self.assertIsNone(next(card for card in cards if card["id"] == 2401)["punch"])

    def test_cards_link_both_ways_and_escape_member_text(self):
        card = {"board": 2, "id": 2401, "title": '<svg onload="bad()">', "stack": "Doing",
                "changed": "2026-12-06", "read_at": self.fx["now"], "lanes": ["dialog-fixture"],
                "punch": [{"owner": "Ours", "text": '</script><b>unsafe</b>', "done": False},
                          {"owner": '<img src=x>', "text": "unsafe owner fixture", "done": False}]}
        lane = {"name": "dialog-fixture", "group": "waiting", "state": "dialog", "repo": "fixture",
                "report_line1": "QUESTION fixture", "report_time": self.fx["now"], "report_verdict": "written",
                "model": "fixture-model", "engine": "claude", "context_k": None, "recycle_k": None,
                "context_warning": False, "cards": [2401], "later_date_flag": False, "waits_on": "jonathan"}
        page = lane_board.render_html({"schema": 1, "built_at": self.fx["now"], "checked_at": self.fx["now"],
                                       "machine": "fixture", "lanes": [lane], "gauges": {}, "cards": [card],
                                       "problems": []})
        self.assertIn('href="#card-2-2401"', page)
        self.assertIn('href="#lane-dialog-fixture"', page)
        self.assertIn('id="needs-card-2-2401"', page)
        self.assertNotIn('<svg onload="bad()">', page)
        self.assertNotIn("</script><b>unsafe</b>", page)
        self.assertIn("&lt;svg", page)
        self.assertIn("&lt;/script&gt;", page)

    def test_stale_deck_cache_keeps_cards_and_reports_the_failure(self):
        cache_path = self.fx["state"] / "deck-cards-cache.json"
        data = json.loads(cache_path.read_text())
        data["2"]["t"] = self.fx["now"] - 7200
        cache_path.write_text(json.dumps(data))
        board_cache = {}
        cards, problems = lane_board.collect_cards(now_ts=self.fx["now"], lanes=[], cache=board_cache)
        self.assertIn(2401, [card["id"] for card in cards])
        self.assertLess(next(card for card in cards if card["id"] == 2401)["read_at"], self.fx["now"])
        self.assertTrue(any("Deck read failed" in problem for problem in problems))
        cached_cards, cached_problems = lane_board.collect_cards(
            now_ts=self.fx["now"] + 30, lanes=[], cache=board_cache)
        self.assertIn(2401, [card["id"] for card in cached_cards])
        self.assertTrue(any("Deck read failed" in problem for problem in cached_problems))
        page = lane_board.render_html({"schema": 1, "checked_at": self.fx["now"], "lanes": [],
                                       "gauges": {}, "cards": cached_cards, "problems": cached_problems})
        self.assertIn("Deck read failed", page)

    def test_deck_refresh_resets_only_requested_board_and_ticks(self):
        cache_path = self.fx["state"] / "deck-cards-cache.json"
        original = json.loads(cache_path.read_text())
        with (mock.patch.object(hd, "DECK_CACHE", cache_path),
              mock.patch.object(hd, "deck_cards", return_value=({2: [2401]}, [])) as deck_cards,
              mock.patch.object(lane_board, "tick", return_value=0) as tick):
            self.assertEqual(lane_board.deck_refresh([2]), 0)
        updated = json.loads(cache_path.read_text())
        self.assertEqual(updated["2"]["t"], 0)
        for board in ("8", "11", "12"):
            self.assertEqual(updated[board]["t"], original[board]["t"])
        refresh_calls = [call for call in deck_cards.call_args_list if not call.kwargs.get("cache_only")]
        self.assertEqual(len(refresh_calls), 1)
        self.assertEqual(refresh_calls[0].kwargs["board_ids"], [2])
        tick.assert_called_once_with(force=True)

    def test_no_reading_is_not_zero_and_stale_budget_is_parsed_without_refresh(self):
        estimate = self.fx["state"] / "hub-digest-budget.txt"
        estimate.write_text("STALE (written 10:00 AM): Week resets Wed 2026-12-09 11:00 AM EST: used 74.2%, "
                            "burn 8.5% per day, projected 95.1% (24 h rate)\n")
        os.utime(estimate, (self.fx["now"] - 91 * 60, self.fx["now"] - 91 * 60))
        with mock.patch.object(lane_board, "run_spend", return_value=None):
            gauges = lane_board.collect_gauges(now_ts=self.fx["now"], cache={}, full=False, spend_data=None)
        self.assertTrue(gauges["week"]["crosschecks"][1]["stale"])
        self.assertEqual(gauges["week"]["projected"], 95.1)
        self.assertIsNone(gauges["spend"]["hub_usd"])

    def test_spend_reader_reuses_lane_spend_without_ingest_except_for_full_builds(self):
        response = mock.Mock(returncode=0, stdout='{"hub":{"usd":1},"lanes":[],"total":1}')
        with mock.patch.object(lane_board.subprocess, "run", return_value=response) as run:
            self.assertEqual(lane_board.run_spend(full=False)["total"], 1)
            self.assertIn("--no-ingest", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["timeout"], 20)
            lane_board.run_spend(full=True)
            self.assertNotIn("--no-ingest", run.call_args.args[0])

    def _add_windowless_lane(self, name, report_line, age_days=0):
        """An index row for a Claude lane that has no tmux window at all."""
        folder = self.fx["lanes"] / f"2026-12-07-{name}"
        folder.mkdir()
        (folder / "prompt.md").write_text("Work on a made-up card\n")
        report = folder / "report.md"
        report.write_text(report_line + "\n")
        stamp = self.fx["now"] - age_days * 86400
        os.utime(report, (stamp, stamp))
        row = ["2026-12-07", name, str(self.fx["repo"]), "sonnet", "subscription", str(folder / "prompt.md"),
               str(report), "-", str(self.fx["now"] - 3600), "high", "off", "120", "-", "-", "-"]
        index = self.fx["lanes"] / "index.tsv"
        index.write_text(index.read_text() + "\t".join(row) + "\n")

    def test_a_blocked_or_windowless_lane_never_counts_as_working_on_a_card(self):
        # Jonathan, 21 Dec 2026: "a stopped lane never counts as working on a card"
        def on_card():
            lanes = self.lanes()
            cards, _ = lane_board.collect_cards(now_ts=self.fx["now"], lanes=lanes, cache={})
            return next(card for card in cards if card["id"] == 2401)["lanes"], {r["name"]: r for r in lanes}

        self._add_windowless_lane("nowin-blocked", "BLOCKED 9:00 AM | card 2401 waits on a person")
        self._add_windowless_lane("nowin-run", "WORKING | card 2401")          # a headless run with a fresh log and no window
        index = self.fx["lanes"] / "index.tsv"
        index.write_text("\n".join(l.replace("\tsubscription\t", "\topencode\t") if "nowin-run" in l else l
                                   for l in index.read_text().splitlines()) + "\n")
        log = self.fx["lanes"] / "2026-12-07-nowin-run" / "out.log"
        log.write_text("still going\n")
        os.utime(log, (self.fx["now"], self.fx["now"]))

        names, rows = on_card()
        self.assertIn(2401, rows["nowin-blocked"]["cards"])                  # both list the card ...
        self.assertIn(2401, rows["nowin-run"]["cards"])
        self.assertEqual(rows["nowin-run"]["group"], "working")              # ... and the run even reads as working
        self.assertNotIn("nowin-blocked", names)
        self.assertNotIn("nowin-run", names)
        self.assertIn("dialog-fixture", names, "a lane with its window and no BLOCKED line still counts")

        report = Path(next(l for l in index.read_text().splitlines() if "\tdialog-fixture\t" in l).split("\t")[6])
        report.write_text("BLOCKED 9:00 AM | card 2401 waits on a person\n")
        names, _ = on_card()
        self.assertNotIn("dialog-fixture", names, "BLOCKED on line 1 takes a lane off the card even with its window open")

    def test_a_blocked_lane_with_no_window_is_on_the_board_as_failed_and_other_windowless_lanes_stay_off(self):
        # 11 Dec 2026: coop-deck-weekly-1208 and coop-stalled were BLOCKED, had no tmux window and were missing from the board
        self._add_windowless_lane("nowin-blocked", "BLOCKED 9:00 AM | made-up thing it waits for")
        self._add_windowless_lane("nowin-done", "DONE 9:00 AM | made-up")
        self._add_windowless_lane("nowin-old", "BLOCKED 9:00 AM | made-up", age_days=9)
        rows = {r["name"]: r for r in self.lanes()}
        self.assertIn("nowin-blocked", rows)
        self.assertEqual((rows["nowin-blocked"]["state"], rows["nowin-blocked"]["group"]), ("no window", "failed"))
        self.assertTrue(rows["nowin-blocked"]["report_line1"].startswith("BLOCKED"))
        self.assertNotIn("nowin-done", rows, "a finished lane with no window is history, not on the board")
        self.assertNotIn("nowin-old", rows, "a BLOCKED line over 7 days old is history")

    def test_a_headless_run_whose_folder_the_hub_archived_is_off_the_board(self):
        # 11 Dec 2026: six archived runs (no folder, no log) read "working" for ever and sat under Working
        self._add_windowless_lane("kept-run", "DONE 9:00 AM | made-up")
        self._add_windowless_lane("gone-run", "DONE 9:00 AM | made-up")
        index = self.fx["lanes"] / "index.tsv"
        lines = index.read_text().splitlines()
        index.write_text("\n".join(l.replace("\tsubscription\t", "\topencode\t") if ("kept-run" in l or "gone-run" in l) else l for l in lines) + "\n")
        (self.fx["lanes"] / "2026-12-07-kept-run" / "out.log").write_text("exit 0\n")
        import shutil
        shutil.rmtree(self.fx["lanes"] / "2026-12-07-gone-run")
        (self.fx["lanes"] / ".reportseen-gone-run").write_text("")
        names = {r["name"] for r in self.lanes()}
        self.assertIn("kept-run", names)
        self.assertNotIn("gone-run", names, "no folder, only a hidden marker: archived, so history")

    def test_a_left_open_window_of_an_archived_headless_run_is_off_the_board(self):
        self._add_windowless_lane("gone-run", "DONE 9:00 AM | made-up")
        self._add_windowless_lane("live-claude", "WORKING 9:00 AM | made-up")
        index = self.fx["lanes"] / "index.tsv"
        index.write_text("\n".join(l.replace("\tsubscription\t", "\topencode\t") if "gone-run" in l else l for l in index.read_text().splitlines()) + "\n")
        import shutil
        shutil.rmtree(self.fx["lanes"] / "2026-12-07-gone-run")
        with mock.patch.object(lane_board, "_windows", return_value=({"gone-run": {}, "live-claude": {}}, None)):
            names = {r["name"] for r in self.lanes()}
        self.assertNotIn("gone-run", names, "a headless run with no folder is history even with its window left open")
        self.assertIn("live-claude", names, "a Claude lane with a window stays")

    def test_every_row_carries_the_live_flag_even_from_the_cache(self):
        self._add_windowless_lane("nowin-blocked", "BLOCKED 9:00 AM | made-up thing it waits for")
        rows = {r["name"]: r for r in self.lanes()}
        self.assertIs(rows["nowin-blocked"]["live"], False, "a BLOCKED line is never live")

    def test_a_tick_puts_the_new_model_where_the_page_reads_it(self):
        # 11 Dec 2026: the page showed a 2:16 PM BLOCKED for a lane whose report said QUEUE EMPTY from 2:36 PM, because only the
        # 5-minute task copied the model into web/ and a report-change tick wrote it nowhere the page looks
        out = self.fx["state"] / "lane-board"
        web = out / "web"
        web.mkdir(parents=True)
        (web / "model.json").write_text("{}")
        lane_board.tick(out, full=True, now=self.fx["now"])
        self.assertEqual((web / "model.json").read_text(), (out / "model.json").read_text())
        self.assertEqual(oct((web / "model.json").stat().st_mode & 0o777), "0o644")
        names = sorted(p.name for p in web.iterdir())
        self.assertIn("next.json", names, "a tick rebuilds the side files with the model, so no old words sit beside a new line")
        self.assertEqual([n for n in names if n.startswith(".")], [], "no temp file is left behind")
        # no web/ folder: nothing is created for the page
        other = self.fx["root"] / "elsewhere"
        lane_board.tick(other, full=True, now=self.fx["now"])
        self.assertFalse((other / "web").exists())

    def test_page_script_and_fixtures_contain_no_private_identifiers_or_tokens(self):
        files = [SCRIPTS / "lane_board.py", HERE / "test_lane_board.py",
                 HERE / "test_lane_board_flow.py", HERE / "lane_board_common.py"]
        files.extend(sorted((HERE / "fixtures" / "lane_board").glob("*")))
        source = "\n".join(path.read_text(encoding="utf-8") for path in files if path.is_file())
        self.assertNotRegex(source, r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b")
        self.assertNotIn("/" + "repos" + "/", source)
        self.assertNotRegex(source, r"(?i)\b(?:gh[pousr]_[a-z0-9]{20,}|sk-[a-z0-9]{20,}|bearer\s+\S+)")


GOOD_ASK = {
    "title": "May I delete the old fixture images from this machine?",
    "What it's about": "Old copies of a made-up program take room on this machine.",
    "What changes": "| What | Before | After |\n| --- | --- | --- |\n| Old images | 12 GB | 0 GB |",
    "Recommendation": "Yes, because nothing has used them for a month.",
    "What yes does": "They are deleted. You'd lose: nothing that cannot be built again.",
    "How to undo": "It can't be undone.",
}


class RealQuestionTests(unittest.TestCase):
    """An item reaches the list only when its headline is the question and the parts needed to answer it are there."""

    def setUp(self):
        self.fx = fixture_home(self)
        self.env = mock.patch.dict(os.environ, board_env(self.fx))
        self.env.start()
        self.addCleanup(self.env.stop)

    def item(self, drop=(), name="made-up-lane/ask-images.md", text=None, extra="Copy: Your typed yes | Yes: delete the old fixture images.", **changed):
        parts = {key: value for key, value in {**GOOD_ASK, **changed}.items() if key not in drop}
        body = [f"# {parts.pop('title', '')}", ""]
        for heading, words in parts.items():
            body += [f"## {heading}", words, ""]
        body.append(extra)
        path = self.fx["home"] / ".claude" / "state" / "lanes" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(body))
        return {"n": 1, "text": text if text is not None else f"Item: L/{name}"}

    def missing(self, item):
        return lane_board.check_item(item)[1]

    def test_a_good_item_passes_from_its_file_and_from_labelled_lines(self):
        self.assertEqual(lane_board.check_item(self.item()), (GOOD_ASK["title"], [], "Yes: delete the old fixture images."))
        line = ("Ask: Should the made-up sign move above the door? About: A caller could not find the sign. "
                "Changes: sign: beside the door -> above it Pick: yes Why: two callers asked "
                "Yes does: the sign moves, and you'd lose nothing Undo: move it back")
        self.assertEqual(self.missing({"n": 2, "text": line}), [])

    def test_a_line_that_only_says_to_look_or_remove_is_refused(self):
        for line in ("look at the leftovers list", "Look at it", "A person removes the folder", "Review the new page?",
                     "Will you look over the fixture page?", "Is the next step clear?", "Did you see the fixture page?",
                     "Please review the new page?", "Should you review the page?", "Ready to review the page?", "What are the next steps?"):
            with self.subTest(line=line):
                self.assertIn("a headline that is one plain question", self.missing({"n": 1, "text": line}))
                self.assertIn("a headline that is one plain question",
                              self.missing(self.item(title=line, text="Item: L/made-up-lane/ask-images.md")))

    def test_a_headline_is_one_question_without_file_names(self):
        for title in ("The list is ready. May I delete it?", "May I delete L/made-up-lane/leftovers.md?",
                      "May I delete everything in /home/someone?"):
            with self.subTest(title=title):
                self.assertIn("a headline that is one plain question", self.missing(self.item(title=title)))
        self.assertEqual(self.missing(self.item(title="May I send Dr. Example the 1.5 GB fixture file?")), [])

    def test_an_item_missing_any_one_part_is_refused_and_the_part_is_named(self):
        cases = (("title", "a headline that is one plain question"), ("What it's about", "what it is, in words for him"),
                 ("What changes", "what changes"), ("Recommendation", "a pick"), ("How to undo", "whether it can be undone"))
        for heading, named in cases:
            with self.subTest(heading=heading):
                self.assertEqual(self.missing(self.item(drop=(heading,))), [named])
        self.assertEqual(self.missing(self.item(**{"What yes does": "They are deleted."})), ["what he would lose"])
        self.assertEqual(self.missing(self.item(Recommendation="Yes.")), ["the reason for the pick"])
        self.assertEqual(self.missing(self.item(**{"What changes": "TBD"})), ["what changes"])
        for about in ("You are a lane. Read report.md first.", "The list is in L/made-up-lane/leftovers.md.", "Job for made-up-lane: fix it."):
            self.assertEqual(self.missing(self.item(**{"What it's about": about})), ["what it is, in words for him"])
        for about in ("You are paying for two copies of one made-up tool.", "The made-up job board import fails."):
            self.assertEqual(self.missing(self.item(**{"What it's about": about})), [])
        for loss in ("You'd lose:", "You'd lose: TBD", "You'd lose:\n## How else"):
            with self.subTest(loss=loss):
                self.assertEqual(self.missing(self.item(**{"What yes does": loss})), ["what he would lose"])
        self.assertEqual(self.missing(self.item(**{"What yes does": "Delete them.\n\nYou'd lose:\nThe two old images."})), [])

    def test_an_item_file_that_cannot_be_read_is_named(self):
        missing = self.missing({"n": 1, "text": "Ask: May I delete the fixture? Item: L/made-up-lane/ask-gone.md"})
        self.assertEqual(missing[0], "its ask file (it cannot be read)")

    def test_what_fails_goes_to_the_hub_and_a_lane_line_alone_makes_nothing(self):
        lanes = [{"name": "good-lane", "group": "waiting"},
                 {"name": "thin-lane", "group": "waiting"},
                 {"name": "line-only", "group": "waiting", "report_line1": "STEP-FOR-JONATHAN: look at the leftovers list"},
                 {"name": "busy-lane", "group": "working"},
                 {"name": "stalled-lane", "group": "waiting", "state": "dialog"}]
        good = {**self.item(), "lane": "good-lane"}
        thin = {"n": 2, "text": "look at the leftovers list", "lane": "thin-lane"}
        notice = {"n": 3, "text": lane_board.LIST_UNREAD}
        ready, writing = lane_board.sift_needs([good, thin, notice], lanes)
        self.assertEqual(ready, [good, notice])
        self.assertEqual([(w.get("n"), w.get("lane")) for w in writing], [(2, "thin-lane"), (None, "line-only")])
        self.assertEqual(writing[1]["missing"], ["an ask file on the list"])
        self.assertEqual([lane["no_item"] for lane in lanes], [False, True, True, True, False])
        report = lane_board.writing_report(writing)
        self.assertTrue(report.startswith("# Needs writing: 2\n"))
        self.assertIn("- item 2 thin-lane: missing ", report)

    def test_a_yes_that_acts_needs_the_line_to_type(self):
        named = ["the exact line for him to type (Copy: Your typed yes | ...)"]
        self.assertEqual(self.missing(self.item(extra="")), named)
        self.assertEqual(self.missing(self.item(extra="Copy: The command | ls")), named)
        # only he can do it: there is no yes to type
        self.assertEqual(self.missing(self.item(extra="Yours: yes")), [])
        sign = {"title": "Should the made-up sign move above the door?", "What yes does": "It moves. You'd lose nothing."}
        self.assertEqual(self.missing(self.item(extra="", **sign)), [])
        self.assertEqual(self.missing(self.item(extra="Risk: live", **sign)), named)
        ready, _ = lane_board.sift_needs([self.item()], [])
        self.assertEqual(ready[0]["typed_yes"], "Yes: delete the old fixture images.")

    def test_a_blocked_line_says_who_what_and_how_or_the_hub_is_told(self):
        line = ("BLOCKED: the made-up check is refusing this change. Takes it: the hub. Moves it: run it once more. "
                "Link: https://example.com/pull/1. Re-check: 2 Jan.")
        self.assertEqual(lane_board.lane_blocker(line), ({"waits_on": "the hub", "stuck": "the made-up check is refusing this change",
                                                          "frees": "run it once more"}, []))
        self.assertEqual(lane_board.lane_blocker("BLOCKED")[1], ["who it waits on", "what is stuck, in plain words", "what frees it"])
        blocker, missing = lane_board.lane_blocker("BLOCKED | the sign is not painted yet, parked until 5 Jan | Moves it: paint it")
        self.assertEqual((blocker["waits_on"], missing), ("until 5 Jan", []))
        report = lane_board.writing_report([], [{"lane": "thin-lane", "missing": ["what frees it"], "headline": "BLOCKED"}])
        self.assertIn("## Blocked lanes that do not say why: 1", report)
        row = {"group": "waiting", "blocker": {}, "blocker_missing": []}
        lane_board.mark_blocked(row, "DONE: the sign is painted")
        self.assertEqual(row, {"group": "waiting"})
        lane_board.mark_blocked(row, "BLOCKED")
        self.assertEqual(len(row["blocker_missing"]), 3)

    def test_a_press_is_marked_answered_with_what_we_are_doing(self):
        root = self.fx["home"] / "office"
        (root / "answers").mkdir(parents=True)
        (root / "marks").mkdir()
        press = {"question": GOOD_ASK["title"], "answer": "Yes", "at": "2027-01-01T12:00:00Z", "act": "pick"}
        (root / "answers" / "answers.json").write_text(json.dumps({"answers": [
            {**press, "id": "a-typed", "act": "needs your typed yes"}, {**press, "id": "a-silent", "question": "Another?"},
            {**press, "id": "a-doing", "question": "A third?"}, {**press, "id": "a-done", "question": "A fourth?"}]}))
        (root / "marks" / "marks.json").write_text(json.dumps({"marks": {
            "a-doing": {"state": "picked up", "why": "moving the sign today"}, "a-done": {"state": "done", "why": "moved"}}}))
        with mock.patch.dict(os.environ, {"HEX_OFFICE_HOME": str(root)}):
            pressed = lane_board.pressed_answers()
        self.assertEqual([p["id"] for p in pressed], ["a-typed", "a-silent", "a-doing"])
        self.assertEqual([p["unsaid"] for p in pressed], [False, True, False])
        self.assertEqual(pressed[1]["doing"], "Saved. Nobody has picked it up yet.")
        self.assertEqual(pressed[2]["doing"], "moving the sign today")
        ready, _ = lane_board.sift_needs([self.item()], [], pressed)
        self.assertEqual(ready[0]["answered"]["id"], "a-typed")
        report = lane_board.writing_report([], pressed=pressed)
        self.assertIn("- a-silent (Yes): Another?", report)
        self.assertNotIn("a-doing", report)

    def test_a_recorded_answer_takes_the_item_off_and_changes_the_lane_line(self):
        item = {**self.item(), "lane": "made-up-lane"}
        folder = self.fx["home"] / ".claude" / "state" / "lanes" / "made-up-lane"
        (folder / "report.md").write_text("STEP-FOR-JONATHAN: choose what to delete\n\nThe rest of it.\n")
        name = "L/made-up-lane/ask-images.md"
        ran = mock.Mock(return_value=mock.Mock(returncode=0))
        with mock.patch.object(lane_board.subprocess, "run", ran), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lane_board.main(["answered", name, "--words", "yes | all of it", "--doing", "deleting them"]), 0)
        self.assertEqual(ran.call_args[0][0][-1], "refresh")   # the board files are rebuilt in the same command
        report = (folder / "report.md").read_text().splitlines()
        self.assertTrue(report[0].startswith("WORKING | Jonathan answered on "))
        self.assertTrue(report[0].endswith("yes / all of it. Now: deleting them"))
        self.assertIn("Before his answer: STEP-FOR-JONATHAN: choose what to delete", report)
        lanes = [{"name": "made-up-lane", "group": "working", "report_line1": report[0]}]
        self.assertEqual(lane_board.sift_needs([item], lanes), ([], []))
        self.assertTrue(lanes[0]["no_item"])
        # a new question in the same file is asked again
        ask = folder / "ask-images.md"
        ask.write_text(ask.read_text().replace(GOOD_ASK["title"], "Should the made-up sign move again?", 1))   # the title only
        self.assertEqual(lane_board.was_answered(item), False)

    def test_answering_one_of_two_questions_in_a_file_leaves_the_other(self):
        self.item()
        one = {"n": 1, "text": "Ask: Should the made-up sign move? Item: L/made-up-lane/ask-images.md"}
        two = {"n": 2, "text": "Ask: Should the made-up sign be painted? Item: L/made-up-lane/ask-images.md"}
        with mock.patch.object(lane_board, "collect_needs", lambda lanes=None: [one, two]):
            with self.assertRaises(ValueError):
                lane_board.record_answer("L/made-up-lane/ask-images.md", "yes", "moving it")
            lane_board.record_answer("L/made-up-lane/ask-images.md", "yes", "moving it", ask="Should the made-up sign move?")
        self.assertEqual((lane_board.was_answered(one), lane_board.was_answered(two)), (True, False))

    def test_a_line_that_did_not_wait_on_him_is_left_as_it_was(self):
        self.item()
        report = self.fx["home"] / ".claude" / "state" / "lanes" / "made-up-lane" / "report.md"
        for line in ("TYPED LIST READY, 20 waiting", "BLOCKED: the disk is full. Takes it: the hub. Moves it: empty it."):
            report.write_text(line + "\n")
            self.assertIsNone(lane_board.record_answer("L/made-up-lane/ask-images.md", "yes", "moving it"))
            self.assertEqual(report.read_text().splitlines()[0], line)

    def test_an_answer_goes_into_the_answered_section_wherever_it_stands(self):
        item = self.item()
        ask = self.fx["home"] / ".claude" / "state" / "lanes" / "made-up-lane" / "ask-images.md"
        ask.write_text(ask.read_text() + "\n## Answered\n\n## Later notes\nA note.\n")
        lane_board.record_answer("L/made-up-lane/ask-images.md", "yes", "moving it")
        self.assertTrue(lane_board.was_answered(item))

    def test_an_answer_needs_a_real_file_and_what_we_are_doing(self):
        self.item()
        for name, doing in (("L/made-up-lane/ask-gone.md", "x"), ("L/../outside.md", "x"), ("L/made-up-lane/ask-images.md", " ")):
            with self.subTest(name=name, doing=doing), self.assertRaises(ValueError):
                lane_board.record_answer(name, "yes", doing)

    def test_a_press_that_could_not_be_done_is_not_an_answer_and_the_newest_one_counts(self):
        press = {"question": GOOD_ASK["title"], "answer": "Yes", "act": "pick"}
        pressed = [{**press, "id": "a-old", "at": "2027-01-01T10:00:00Z", "state": "saved"},
                   {**press, "id": "a-new", "at": "2027-01-01T11:00:00Z", "state": "picked up"},
                   {**press, "id": "a-failed", "at": "2027-01-01T12:00:00Z", "state": "couldn't"}]
        ready, _ = lane_board.sift_needs([self.item()], [], pressed)
        self.assertEqual(ready[0]["answered"]["id"], "a-new")
        ready, _ = lane_board.sift_needs([self.item()], [], pressed[2:])
        self.assertNotIn("answered", ready[0])

    def test_a_broken_marks_file_does_not_stop_the_board(self):
        root = self.fx["home"] / "office"
        (root / "answers").mkdir(parents=True)
        (root / "marks").mkdir()
        (root / "answers" / "answers.json").write_text(json.dumps({"answers": [
            {"id": "a-1", "answer": "Yes", "question": 7, "act": "pick"}, {"id": ["a-2"]}, "a-3"]}))
        (root / "marks" / "marks.json").write_text(json.dumps({"marks": {"a-1": "done"}}))
        with mock.patch.dict(os.environ, {"HEX_OFFICE_HOME": str(root)}):
            pressed = lane_board.pressed_answers()
        self.assertEqual([(p["id"], p["state"], p["question"]) for p in pressed], [("a-1", "saved", "7")])


if __name__ == "__main__":
    unittest.main()

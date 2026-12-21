"""Tests for lane_board_next.py: made-up reports and a made-up home only."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import lane_board_next as n  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_labelled_line_wins_and_names_who(self):
        r = n.parse("BLOCKED | guard refused it\n\nNext: have the hub review the local commit.\n")
        self.assertEqual(r["who"], "the hub")
        self.assertIn("review the local commit", r["next"])

    def test_merge_action_and_hub_owner_parse_from_the_requested_next_line(self):
        r = n.parse("BLOCKED | waiting for CI\n\nNext: merge PR 5 on green CI, by the hub\n")
        self.assertEqual(r["next"], "merge PR 5 on green CI, by the hub")
        self.assertEqual(r["who"], "the hub")

    def test_lane_standing_rule_requests_a_next_action_and_owner_line(self):
        rule = (SCRIPTS / "lane.sh").read_text(encoding="utf-8")
        self.assertIn("Next: ACTION, by WHO", rule)

    def test_takes_it_on_line_1_names_who_and_the_tower_is_a_name(self):
        self.assertEqual(n.parse("BLOCKED 1:19 PM | digest cap | Takes it: the tower NCC-74656 | more\n")["who"], "the tower")
        self.assertEqual(n.parse("BLOCKED | Takes it: Jonathan (decision Z)\nNext: Hatch should click it.\n")["who"], "Jonathan")
        self.assertEqual(n.parse("BLOCKED | Takes it: not Jonathan, the hub\n")["who"], "the hub")

    def test_takes_it_sentence_on_line_1_is_the_next_action_when_there_is_no_next_line(self):
        # the real shape of coop-sso's line 1 (11 Dec 2026), with a made-up tail
        r = n.parse("BLOCKED 9:28 PM | Takes it: William. Review of org PR 27 is requested; nobody merges there.\n\nNothing else here.\n")
        self.assertEqual(r["who"], "William")
        self.assertTrue(r["next"].startswith("William. Review of org PR 27"), r["next"])
        self.assertFalse(r["next"].startswith("unknown"))

    def test_a_next_line_still_beats_the_takes_it_sentence_and_a_bare_takes_it_adds_no_action(self):
        r = n.parse("BLOCKED | Takes it: William. Review of org PR 27.\n\nNext: have the hub ask William for review, by the hub\n")
        self.assertIn("ask William for review", r["next"])
        bare = n.parse("BLOCKED 1:19 PM | Takes it: William\n")
        self.assertEqual(bare["who"], "William")
        self.assertTrue(bare["next"].startswith("unknown"))

    def test_a_takes_it_lane_leaves_the_report_does_not_say_group(self):
        info = n.parse("BLOCKED 9:28 PM | Takes it: William. Review of org PR 27 is requested.\n")
        self.assertNotEqual(n.blocker_of(info, "BLOCKED 9:28 PM | Takes it: William. Review of org PR 27 is requested.\n"), n.BLOCKERS[4])

    def test_actor_sentence_without_a_label(self):
        r = n.parse("BLOCKED | x\nThe work stopped. Jonathan must provide the staging address.\n")
        self.assertEqual(r["who"], "Jonathan")
        self.assertIn("staging address", r["next"])

    def test_muse_is_shown_as_hatch(self):
        r = n.parse("BLOCKED | x\nNext: ask Muse to click the dashboard button.\n")
        self.assertEqual(r["who"], "Hatch")

    def test_retry_time_for_a_usage_limit(self):
        r = n.parse("BLOCKED | usage limit hit\nThe engine says try again at 9:00 AM.\n")
        self.assertEqual(r["next"], "Try again at 9:00 AM (the usage limit)")
        self.assertEqual(r["who"], "unknown")
        self.assertEqual(r["cause"], "An engine is out of usage or a model is missing")

    def test_unknown_when_the_report_says_nothing(self):
        r = n.parse("BLOCKED | permission denied\nNothing else here.\n")
        self.assertTrue(r["next"].startswith("unknown"))
        self.assertEqual(r["who"], "unknown")
        self.assertEqual(r["cause"], "A guard or permission refused it")

    def test_a_name_inside_a_quoted_refusal_is_not_an_instruction(self):
        r = n.parse('BLOCKED | x\nThe hook said “ask the hub to run it” and stopped.\n')
        self.assertTrue(r["next"].startswith("unknown"))

    def test_link_is_the_first_github_address_only(self):
        r = n.parse("BLOCKED | x\nSee https://vendor.example/upgrade then https://github.com/Own/Repo/pull/85.\n")
        self.assertEqual(r["link"], "https://github.com/Own/Repo/pull/85")
        self.assertEqual(n.parse("BLOCKED | x\nno link\n")["link"], "")

    def test_next_is_cut_to_a_short_length(self):
        r = n.parse("BLOCKED | x\nNext: " + "word " * 100 + "\n")
        self.assertLessEqual(len(r["next"]), n.NEXT_MAX)

    def test_a_bracketed_owner_on_line_1_beats_a_later_sentence_that_names_jonathan(self):
        body = "\nThe lane ended. Jonathan must provide the script it could not find.\n"
        r = n.parse("BLOCKED 7:00 PM (hub, not Jonathan) | both sources found" + body)
        self.assertEqual(r["who"], "the hub")

    def test_a_line_1_that_says_not_jonathan_never_routes_to_him(self):
        for line1 in ("WAITING (hub, not Jonathan) | lane ended", "BLOCKED | not for Jonathan, the hub has it",
                      "BLOCKED | the hub has both sources, not Jonathan"):
            r = n.parse(line1 + "\nNext: Jonathan must provide the script.\n")
            self.assertNotEqual(r["who"], "Jonathan", line1)

    def test_not_jonathan_with_no_other_name_leaves_the_owner_unknown(self):
        r = n.parse("BLOCKED | not Jonathan's to fix\nJonathan must provide the script.\n")
        self.assertEqual(r["who"], "unknown")

    def test_line_1_alone_can_name_the_owner(self):
        self.assertEqual(n.parse("BLOCKED (Hatch) | click the dashboard button\n")["who"], "Hatch")
        self.assertEqual(n.parse("BLOCKED (Muse) | click the dashboard button\n")["who"], "Hatch")

    def test_a_line_1_without_an_owner_or_a_negation_reads_the_body_as_before(self):
        body = "\nJonathan must provide the staging address.\n"
        self.assertEqual(n.parse("BLOCKED 7:00 PM | needs an address" + body)["who"], "Jonathan")
        self.assertEqual(n.parse("BLOCKED (exit 1) | needs an address" + body)["who"], "Jonathan")

    def test_the_real_shape_of_the_ended_council_lane(self):
        text = ("WAITING (hub, not Jonathan) | lane ended; the hub has both missing sources\n\n"
                "BLOCKED | Required validation sources unavailable.\n\n## Checks\n- Jonathan must provide the script.\n")
        self.assertEqual(n.parse(text)["who"], "the hub")

    def test_a_ready_line_that_hands_merge_commands_to_the_hub_is_the_hubs(self):
        for line1 in ("READY 7:45 PM | PR 94 is green; merge commands under Hub merges; starting the next fix",
                      "READY | green with nothing skipped; the merge command is below for the hub to merge",
                      "READY (hub, not Jonathan) | lane ended with a pull request to merge"):
            self.assertEqual(n.ready_owner(line1), "the hub", line1)

    def test_a_ready_line_that_is_for_a_person_or_has_no_merge_stays_unrouted(self):
        for line1 in ("READY | open the preview and say yes", "READY | Jonathan reviews the merge commands",
                      "READY (Hatch) | click the dashboard button", "DONE | merge commands under Hub merges", ""):
            self.assertEqual(n.ready_owner(line1), "", line1)

    def test_headings_are_not_actions(self):
        r = n.parse("BLOCKED | x\n## Needs Jonathan: nothing\n")
        self.assertEqual(r["who"], "unknown")


class HomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        lanes = self.home / ".claude/state/lanes"
        lanes.mkdir(parents=True)
        self.report = lanes / "a-report.md"
        self.report.write_text("BLOCKED | x\nNext: Jonathan approves the interactive session. https://github.com/O/R/pull/5\n")
        (lanes / "index.tsv").write_text("t\tlane-a\tc\td\te\tf\t%s\n" % self.report)
        self.model = {"lanes": [
            {"name": "lane-a", "report_line1": "BLOCKED | x", "report_time": 1000.0},
            {"name": "lane-b", "report_line1": "DONE | y", "report_time": 1000.0},
            {"name": "lane-c", "report_line1": "", "group": "failed", "report_time": 1000.0},
        ]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_gather_covers_only_blocked_or_failed_lanes(self):
        out = n.gather(self.model, self.home)
        self.assertEqual(sorted(out), ["lane-a", "lane-c"])
        self.assertEqual(out["lane-a"]["who"], "Jonathan")
        self.assertEqual(out["lane-a"]["link"], "https://github.com/O/R/pull/5")

    def test_gather_routes_a_ready_lane_with_hub_merges_to_the_hub_and_leaves_other_ready_lanes_out(self):
        self.model["lanes"] += [
            {"name": "lane-r", "report_line1": "READY 7:45 PM | PR 9 is green; merge commands under Hub merges", "group": "waiting", "report_time": 1000.0},
            {"name": "lane-s", "report_line1": "READY | open the preview and say yes", "group": "waiting", "report_time": 1000.0},
        ]
        out = n.gather(self.model, self.home)
        self.assertEqual(out["lane-r"]["who"], "the hub")
        self.assertEqual(out["lane-r"]["blocker"], n.BLOCKERS[3])
        self.assertNotIn("lane-s", out)

    def _gather_one(self, name, report_text):
        lanes = self.home / ".claude/state/lanes"
        path = lanes / (name + "-report.md")
        path.write_text(report_text)
        with (lanes / "index.tsv").open("a") as fh:
            fh.write("t\t%s\tc\td\te\tf\t%s\n" % (name, path))
        model = {"lanes": [{"name": name, "report_line1": report_text.splitlines()[0], "report_time": 1000.0}]}
        return n.gather(model, self.home)[name]

    def test_a_pre_push_check_that_found_no_secret_values_files_as_hub_work(self):
        # wall-fix's real line 1, promise-rows' real line 1 (the reason is in the body for guard-review-2)
        wall_fix = ("BLOCKED 10:52 AM | Push guard refused command: git push -u origin wall-fix; exact refusal: known-secrets: no secret values found "
                    "under /x; nothing to check against; pre-push: a real secret value is in what's being pushed (names above), or the check could not run.\n")
        promise = ("BLOCKED: pre-push refused: a real secret value is in what's being pushed to refs/heads/promise-rows (names above), "
                   "or the check could not run.\n\nLocal commit: a413acc. The branch was not pushed.\n")
        guard = ("BLOCKED: Pre-push guard refused the branch; stop here and have the hub review the local commit.\n\n"
                 "Refusal: `pre-push: a real secret value is in what's being pushed (names above), or the check could not run. Push refused.`\n")
        for name, text in (("wall-fix", wall_fix), ("promise-rows", promise), ("guard-review-2", guard)):
            info = self._gather_one(name, text)
            self.assertEqual(info["blocker"], n.BLOCKERS[5], name)
            self.assertEqual(info["who"], "the hub", name)

    def test_a_real_secret_refusal_with_no_check_failure_is_not_filed_as_hub_work(self):
        info = self._gather_one("other", "BLOCKED | pre-push found a live token in the diff; rotate it\nNext: Jonathan rotates the token.\n")
        self.assertNotEqual(info["blocker"], n.BLOCKERS[5])

    def test_a_lane_waiting_for_the_dated_window_files_as_waiting_on_a_window(self):
        coop = ("BLOCKED 7:31 PM | window Mon 14 Dec | 248 and 192 Deck comments posted; 135, 173, 186, 228 wait on the window or card 171; "
                "118 William draft unsent\n\n## Stalled cards\nNext: Jonathan says yes for production.\n")
        info = self._gather_one("coop-mine", coop)
        self.assertEqual(info["blocker"], n.BLOCKERS[6])

    def test_possessive_window_on_line1_files_as_waiting_on_a_window(self):
        # "Hold on Jonathan's window" on line 1
        text = ("BLOCKED 9:00 AM | Hold on Jonathan's window, not a fault. Takes it: the hub. "
                "Moves it: give the go at 1 PM ET on Sun 20 Dec, then the lane runs steps 2 to 7\n")
        info = self._gather_one("possessive-window", text)
        self.assertEqual(info["blocker"], n.BLOCKERS[6])

    def test_dated_window_with_part_of_day_in_next_files_as_waiting_on_a_window(self):
        # next-step text has "the Sat 19 Dec morning window"
        text = ("BLOCKED 6:00 PM | Superseded by main's script; the old PR closed as already in main\n\n"
                "Next: Jonathan's go for the Sat 19 Dec morning window, then the hub runs the runbook\n")
        info = self._gather_one("dated-window-next", text)
        self.assertEqual(info["blocker"], n.BLOCKERS[6])

    def test_the_word_window_for_a_model_is_not_a_dated_window(self):
        info = self._gather_one("small", "BLOCKED | the prompt is too large for the model's context window\n")
        self.assertNotEqual(info["blocker"], n.BLOCKERS[6])

    def test_hub_takes_it_on_line1_files_as_the_hub_takes_it(self):
        # "Takes it: the hub" on line 1
        text = ("BLOCKED 9:52 AM | on main's hosted E2E | Takes it: the hub | "
                "Moves it: main's hosted E2E green, then merge PR 12\n")
        info = self._gather_one("hub-e2e", text)
        self.assertEqual(info["blocker"], n.BLOCKERS[7])

    def test_needs_name_zero_does_not_make_who_that_person(self):
        # "needs Jonathan 0" means zero things wait on Jonathan
        text = ("BLOCKED 9:00 AM | exit 124 | was: WORKING 00:25 | done: 2 | skips 0 | needs Jonathan 0\n")
        info = self._gather_one("needs-zero", text)
        self.assertNotEqual(info["blocker"], n.BLOCKERS[2])

    def test_person_takes_it_on_line1_files_as_waiting_on_a_person(self):
        text = ("BLOCKED 12:59 PM | Takes it: William. Moves it: William reviews PR 27 and merges the approved PR 26\n")
        info = self._gather_one("william-pr", text)
        self.assertEqual(info["blocker"], n.BLOCKERS[2])

    def test_write_makes_next_json(self):
        mp = self.home / "model.json"
        mp.write_text(json.dumps(self.model))
        op = self.home / "web" / "next.json"
        self.assertEqual(n.write(mp, op, self.home), 2)
        data = json.loads(op.read_text())
        self.assertIn("lane-a", data["lanes"])
        self.assertEqual(op.stat().st_mode & 0o777, 0o644)

    def test_listing_is_oldest_first_and_honours_days(self):
        self.model["lanes"][2]["report_time"] = 1000.0 + 86400 * 4
        rows = n.listing(self.model, self.home, now=1000.0 + 86400 * 5)
        self.assertEqual([r[1] for r in rows], ["lane-a", "lane-c"])
        rows = n.listing(self.model, self.home, days=2, now=1000.0 + 86400 * 5)
        self.assertEqual([r[1] for r in rows], ["lane-c"])
        line = n.format_row(*rows[0])
        self.assertIn("lane-c", line)
        self.assertIn("link: none in the report", line)

    def test_missing_index_gives_no_reports_and_no_crash(self):
        out = n.gather(self.model, self.home / "nowhere")
        self.assertTrue(out["lane-a"]["next"].startswith("unknown"))

    def test_every_lane_gets_one_blocker_group(self):
        out = n.gather(self.model, self.home)
        self.assertEqual(out["lane-a"]["blocker"], "Waiting on a person")
        self.assertEqual(out["lane-c"]["blocker"], "The report does not say")

    def test_cause_decides_before_who(self):
        self.assertEqual(n.blocker_of({"cause": "A guard or permission refused it", "who": "the hub", "next": ""}), n.BLOCKERS[0])
        self.assertEqual(n.blocker_of({"cause": "An engine is out of usage or a model is missing", "who": "unknown", "next": ""}), n.BLOCKERS[1])
        self.assertEqual(n.blocker_of({"cause": "Other", "who": "unknown", "next": "wait for pull request 85 to merge"}), n.BLOCKERS[3])

    def test_a_hand_reading_wins_only_for_the_report_it_was_read_from(self):
        mp = self.home / "model.json"
        mp.write_text(json.dumps(self.model))
        entry = n.set_override(self.model, self.home, "lane-c", {"next": "Have the hub review the commit.", "who": "the hub",
                                                                   "blocker": "The hub takes it"})
        self.assertEqual(entry["as_of"], 1000.0)
        got = n.gather(self.model, self.home)["lane-c"]
        self.assertEqual((got["next"], got["who"], got["blocker"], got["by_hand"]), ("Have the hub review the commit.", "the hub", "The hub takes it", True))
        self.model["lanes"][2]["report_time"] = 5000.0  # a newer report: the patterns read it again
        got = n.gather(self.model, self.home)["lane-c"]
        self.assertTrue(got["next"].startswith("unknown"))
        self.assertNotIn("by_hand", got)

    def test_ended_marks_a_relaunched_dead_try_for_the_report_it_was_set_on(self):
        n.set_override(self.model, self.home, "lane-c", {"ended": "relaunched as lane-c-2, which finished"})
        self.assertEqual(n.gather(self.model, self.home)["lane-c"]["ended"], "relaunched as lane-c-2, which finished")
        self.model["lanes"][2]["report_time"] = 5000.0  # a newer report: the mark is gone
        self.assertNotIn("ended", n.gather(self.model, self.home)["lane-c"])

    def test_an_unknown_lane_cannot_be_set(self):
        self.assertIsNone(n.set_override(self.model, self.home, "nope", {"next": "x"}))

    def test_set_command_refuses_a_made_up_group(self):
        (self.home / ".claude/state/lane-board").mkdir(parents=True)
        (self.home / ".claude/state/lane-board/model.json").write_text(json.dumps(self.model))
        import os
        os.environ["LANE_BOARD_HOME"] = str(self.home)
        self.addCleanup(os.environ.pop, "LANE_BOARD_HOME", None)
        self.assertEqual(n.main(["set", "lane-c", "--next", "x", "--blocker", "Bogus"]), 2)
        self.assertEqual(n.main(["set", "lane-c", "--next", "x", "--who", "Greg", "--blocker", "Waiting on a person"]), 0)


COPY_OF_LINE1 = re.compile(r"\bsplitlines\(\)\s*\[\s*0\s*\]")


def scripts_that_cut_line_1_themselves(folder):
    """-> 'file:line' for each script that takes `.splitlines()[0]` of a report's text instead of calling line1_of."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name == "lane_board_next.py":
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if COPY_OF_LINE1.search(line) and "line1" in line and not line.lstrip().startswith("#"):
                found.append("%s:%d" % (path.name, number))
    return found


class OneLine1ReaderTest(unittest.TestCase):
    CASES = ["", "\n", "BLOCKED | a\nNext: b\n", "DONE items 2\r\nline two", "\n\nDONE after blanks\n", "   padded  \nrest", "one line, no newline"]

    def test_line1_of_is_the_first_line_exactly_as_written_and_empty_for_nothing(self):
        self.assertEqual(n.line1_of("BLOCKED | a\nNext: b\n"), "BLOCKED | a")
        self.assertEqual(n.line1_of("DONE items 2\r\nline two"), "DONE items 2")
        self.assertEqual(n.line1_of("   padded  \nrest"), "   padded  ")
        self.assertEqual(n.line1_of("\n\nDONE after blanks\n"), "")
        for nothing in ("", "\n", None):
            self.assertEqual(n.line1_of(nothing), "")

    def test_it_matches_what_the_seven_old_spellings_returned_on_every_case(self):
        for text in self.CASES:
            old_guarded = (text or "").splitlines()[0] if text else ""
            self.assertEqual(n.line1_of(text), old_guarded, repr(text))

    def test_parse_reads_line_1_through_line1_of_not_its_own_cut(self):
        real = n.line1_of
        try:
            n.line1_of = lambda text: "usage limit reached"
            self.assertEqual(n.parse("BLOCKED | something else\nNext: wait\n")["cause"], "An engine is out of usage or a model is missing")
        finally:
            n.line1_of = real
        self.assertEqual(n.parse("BLOCKED | something else\nNext: wait\n")["cause"], "Other")

    def test_no_script_cuts_line_1_out_a_second_way(self):
        self.assertEqual(scripts_that_cut_line_1_themselves(SCRIPTS), [])

    def test_the_check_does_catch_a_planted_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "copy_one.py").write_text("line1 = text.splitlines()[0] if text else ''\n")
            (Path(folder) / "prose.py").write_text("# line1 = text.splitlines()[0] is what the old code did\nx = 1\n")
            self.assertEqual(scripts_that_cut_line_1_themselves(folder), ["copy_one.py:1"])


COPY_OF_FIRST_WORD = re.compile(r"\(\[A-Z\]\[A-Z-\]\*\)")


def scripts_that_read_the_first_word_themselves(folder):
    """-> 'file:line' for each script that spells out the first-capital-word pattern instead of calling first_word."""
    found = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name == "lane_board_next.py":
            continue
        for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if COPY_OF_FIRST_WORD.search(line) and not line.lstrip().startswith("#"):
                found.append("%s:%d" % (path.name, number))
    return found


class OneFirstWordReaderTest(unittest.TestCase):
    def test_first_word_reads_the_first_capital_word_and_keeps_the_hyphen(self):
        self.assertEqual(n.first_word("PARKED until 5 Jan"), "PARKED")
        self.assertEqual(n.first_word("  STEP-FOR-JONATHAN 9:00 AM | x"), "STEP-FOR-JONATHAN")
        self.assertEqual(n.first_word("QUEUE EMPTY"), "QUEUE")
        for nothing in ("", None, "lower case first", "# heading"):
            self.assertEqual(n.first_word(nothing), "")

    def test_the_board_reads_line_1_with_that_one_reader(self):
        import lane_board
        self.assertFalse(hasattr(lane_board, "_page_word"))
        self.assertIs(lane_board.lbn.first_word, n.first_word)

    def test_no_script_reads_the_first_word_a_second_way(self):
        self.assertEqual(scripts_that_read_the_first_word_themselves(SCRIPTS), [])

    def test_the_check_does_catch_a_planted_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "copy_two.py").write_text('m = re.match(r"\\s*([A-Z][A-Z-]*)", line or "")\n')
            (Path(folder) / "prose.py").write_text('# re.match(r"\\s*([A-Z][A-Z-]*)", line) is what the old code did\nx = 1\n')
            self.assertEqual(scripts_that_read_the_first_word_themselves(folder), ["copy_two.py:1"])


if __name__ == "__main__":
    unittest.main()

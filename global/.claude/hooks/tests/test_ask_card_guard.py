"""ask-card-guard.py: a decision card needs one question, Hold first, named references with links,
and a live check of mail or pull-request state. Run as its own process: JSON on stdin, exit 2 with
the reasons on stderr to refuse. Transcripts are temporary files; all text is made up."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "ask-card-guard.py"
GMAIL = "mcp__claude_ai_Gmail__"
LONG_Q = "Should we go ahead and apply the shop's price list change to the public site today or wait?"
URL = "https://example.com/shop/pull/12"


def card(question=LONG_Q, labels=("Hold, ask me again", "Apply it (Recommended)", "Skip it"), descs=None):
    descs = descs or [""] * len(labels)
    return {"question": question, "header": "Decision", "multiSelect": False,
            "options": [{"label": l, "description": d} for l, d in zip(labels, descs)]}


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_use(name, inp):
    return {"type": "assistant", "message": {"role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": name, "input": inp}]}}


def tool_result():
    return {"type": "user", "message": {"role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}}


GMAIL_CALL = tool_use(GMAIL + "search_threads", {"query": "in:sent"})
PR_CALL = tool_use("Bash", {"command": "gh pr view 12 --json state"})


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def transcript(self, entries):
        fd, path = tempfile.mkstemp(suffix=".jsonl", dir=self.tmp.name)
        with os.fdopen(fd, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        return path

    def run_hook(self, questions=None, tool="AskUserQuestion", transcript=None, env=None, raw=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool,
                   "tool_input": {"questions": [card()] if questions is None else questions}}
        if transcript:
            payload["transcript_path"] = transcript
        e = dict(os.environ)
        e.pop("ASK_CARD_GUARD", None)
        e.pop("AFA_LANE", None)  # a lane running these tests must not turn every card into a lane card
        e.pop("AFA_LANE_UNATTENDED", None)
        e.update(env or {})
        r = subprocess.run([sys.executable, str(HOOK)], input=raw if raw is not None else json.dumps(payload),
                           capture_output=True, text=True, env=e)
        return r.returncode, r.stderr

    def refused(self, *args, **kw):
        code, err = self.run_hook(*args, **kw)
        self.assertEqual(code, 2, err)
        return err

    def allowed(self, *args, **kw):
        code, err = self.run_hook(*args, **kw)
        self.assertEqual(code, 0, err)


class Checks1to3(Base):
    def test_good_card_passes(self):
        self.allowed()

    def test_two_questions_refused_with_count(self):
        self.assertIn("holds 2 questions", self.refused([card(), card()]))

    def test_no_questions_refused(self):
        self.assertIn("holds 0 questions", self.refused([]))

    def test_recommended_first_refused(self):
        err = self.refused([card(labels=("Apply it", "Hold, ask me again"))])
        self.assertIn("Option 1", err)

    def test_recommended_marker_on_option_one_refused(self):
        self.refused([card(labels=("Hold, ask me again (Recommended)", "Apply it"))])

    def test_lowercase_hold_accepted(self):
        self.allowed([card(labels=("hold, ask me again", "Apply it (Recommended)"))])

    def test_empty_options_refused(self):
        self.assertIn("Option 1", self.refused([{"question": LONG_Q, "options": []}]))
        self.assertIn("Option 1", self.refused([{"question": LONG_Q}]))

    def test_odd_shapes_do_not_crash(self):
        self.refused([{"question": LONG_Q, "options": "nope"}])
        code, _ = self.run_hook(raw=json.dumps({"tool_name": "AskUserQuestion", "tool_input": {"questions": "x"}}))
        self.assertEqual(code, 2)

    def test_reference_without_link_refused(self):
        err = self.refused([card(question="Should we merge #12 now, given the shop's price list change is ready?")])
        self.assertIn("https://", err)

    def test_reference_with_link_but_short_question_refused(self):
        err = self.refused([card(question="Do we want #12?", descs=["", URL, ""])])
        self.assertIn("only 4 words", err)

    def test_reference_with_link_and_full_question_passes(self):
        q = "Should the price list change in #12, which updates the shop's weekly prices, go live today?"
        self.allowed([card(question=q, descs=["", URL, ""])])

    def test_word_reference_forms(self):
        for ref in ("PR 12", "pull request #12", "issue 7", "card 3", "ticket #4"):
            with self.subTest(ref=ref):
                self.refused([card(question="Do we want %s?" % ref)])

    def test_hex_colour_and_entity_are_not_references(self):
        self.allowed([card(question="Is the colour #ff0000 or foo#12 right, or &#39;this&#39; one for the banner?")])
        self.allowed([card(question="Is it the shop&#39;s sign or the &#39;1 price list&#39; heading we use today?")])

    def test_several_failures_in_one_message(self):
        err = self.refused([card(question="Do we want #12?", labels=("Apply it", "Hold")), card()])
        self.assertIn("holds 2 questions", err)
        self.assertIn("Option 1", err)
        self.assertIn("no link", err)
        self.assertIn("only 4 words", err)
        self.assertEqual(err.count("\n- "), 4)


class Check4(Base):
    MAIL_Q = "Should we send the shop's price list change draft to the supplier today or wait for them?"
    PR_Q = "Should we merge the shop's price list change into the main branch today or wait for review?"

    def test_mail_cue_without_lookup_refused(self):
        t = self.transcript([user("go"), tool_use("Bash", {"command": "ls"}), tool_result()])
        self.assertIn("no Gmail lookup", self.refused([card(question=self.MAIL_Q)], transcript=t))

    def test_mail_cue_with_lookup_this_turn_passes(self):
        t = self.transcript([user("go"), GMAIL_CALL, tool_result()])
        self.allowed([card(question=self.MAIL_Q)], transcript=t)

    def test_lookup_before_owner_message_does_not_count(self):
        t = self.transcript([user("first"), GMAIL_CALL, tool_result(), user("second message")])
        self.refused([card(question=self.MAIL_Q)], transcript=t)

    def test_pr_cue_without_gh_call_refused(self):
        t = self.transcript([user("go"), tool_use("Bash", {"command": "ls"}), tool_result()])
        self.assertIn("gh pr view <n> --json state", self.refused([card(question=self.PR_Q)], transcript=t))

    def test_pr_cue_with_gh_call_passes(self):
        t = self.transcript([user("go"), PR_CALL, tool_result()])
        self.allowed([card(question=self.PR_Q)], transcript=t)

    def test_gmail_lookup_does_not_satisfy_pr_cue(self):
        t = self.transcript([user("go"), GMAIL_CALL, tool_result()])
        self.refused([card(question=self.PR_Q)], transcript=t)

    def test_no_state_words_needs_no_transcript_calls(self):
        t = self.transcript([user("go")])
        self.allowed(transcript=t)

    def test_no_transcript_skips_check_4_only(self):
        self.allowed([card(question=self.MAIL_Q)])
        self.refused([card(question=self.MAIL_Q, labels=("Apply it", "Hold"))])

    def test_missing_transcript_file_skips_check_4(self):
        self.allowed([card(question=self.MAIL_Q)], transcript=str(Path(self.tmp.name) / "nope.jsonl"))


GOLDEN = Path(__file__).resolve().parents[4] / "mods" / "afa-mods" / "src" / "blast-card.golden.ts"


class BlastRadiusCards(Base):
    """25 Nov: the Blast Radius "Run it?" dialog (mods/afa-mods) had "1 - Run it" as option 1, so this guard refused it and every
    held production command failed with "no answer". The cards are the real ones the mod sends, one per held kind, saved by
    mods/afa-mods/src/hooks.test.ts (which fails if the mod's card and the saved file differ)."""

    @classmethod
    def cards(cls):
        text = GOLDEN.read_text()
        return json.loads(text[text.index("\nexport default ") + len("\nexport default "):])

    def test_the_saved_file_has_every_held_kind(self):
        lib = (GOLDEN.parent / "lib.ts").read_text()
        block = lib[lib.index("export const HELD_KINDS = ["):]
        block = block[:block.index("] as const")]
        kinds = set(__import__("re").findall(r"'([^']+)'", block))
        self.assertEqual(kinds, set(self.cards()))

    def test_every_real_card_passes_the_guard(self):
        for kind, c in self.cards().items():
            with self.subTest(kind=kind):
                self.assertEqual(c["questions"][0]["options"][0]["label"], "Hold, ask me again")
                self.assertEqual(c["questions"][0]["options"][1]["label"], "2 - Run it")
                self.allowed(c["questions"])

    def test_the_old_card_with_run_it_first_is_still_refused(self):
        for kind, c in self.cards().items():
            with self.subTest(kind=kind):
                old = json.loads(json.dumps(c["questions"]))
                old[0]["options"] = [{"label": "1 - Run it", "description": ""}, {"label": "2 - Refuse", "description": ""}]
                self.assertIn("Option 1", self.refused(old))

    # 25 Nov, second failure: 0.3.8 had Hold first, but a held production command whose own text said "merge", "send" or "#12" still
    # tripped the reference and live-lookup checks, because the card quotes the command word for word.
    COMMAND_TEXTS = ["gh pr merge 12 --admin", "deploy --prod # after the merge of PR 12 and issue #7", "scripts/send-draft.sh --prod",
                     "echo pull request 5 sent && deploy --prod"]

    def real_card_with(self, command):
        q = json.loads(json.dumps(self.cards()["production deploy"]["questions"]))
        text = q[0]["question"]
        start = text.index("scripts/portainer-deploy.sh") if "scripts/portainer-deploy.sh" in text else None
        self.assertIsNotNone(start, "the saved production card no longer holds its sample command")
        q[0]["question"] = text.replace("timeout 120 scripts/portainer-deploy.sh redeploy --prod", command)
        self.assertIn(command, q[0]["question"])
        return q

    def test_a_held_command_that_says_merge_send_or_a_number_still_passes(self):
        quiet = self.transcript([user("run the deploy")])  # no gh or Gmail lookup since the owner's message
        for command in self.COMMAND_TEXTS:
            with self.subTest(command=command):
                self.allowed(self.real_card_with(command), transcript=quiet)

    def test_the_same_words_in_a_card_that_is_not_blast_radius_are_still_checked(self):
        quiet = self.transcript([user("run the deploy")])
        for command in self.COMMAND_TEXTS:
            with self.subTest(command=command):
                self.refused([card(question="Shall I run this? " + command)], transcript=quiet)

    def test_the_opening_alone_is_not_enough(self):
        quiet = self.transcript([user("x")])
        q = self.real_card_with("gh pr merge 12 --admin")
        q[0]["options"] = [{"label": "Hold, ask me again", "description": ""}, {"label": "Run it", "description": ""}]
        self.assertIn("pull request", self.refused(q, transcript=quiet))
        q[0]["options"] = [{"label": "Hold, ask me again", "description": ""}, {"label": "2 - Run it", "description": ""},
                           {"label": "Skip", "description": ""}]
        self.refused(q, transcript=quiet)

    def test_a_blast_radius_card_still_needs_hold_first_and_one_question(self):
        q = self.real_card_with("gh pr merge 12 --admin")
        q[0]["options"] = list(reversed(q[0]["options"]))
        self.assertIn("Option 1", self.refused(q))
        two = self.real_card_with("deploy --prod") * 2
        self.assertIn("One decision per card", self.refused(two))


class MusicCards(Base):
    """29 Nov 2026 (hub peer-inbox line 282): a music card whose recommended pick is keep-live, drop the build or revert is refused and
    sent back with Jonathan's goal: a pro-sounding track per band member, each composable on its own, mixed; move forward correctly."""
    Q = "Which way should we take the band's new music mix for the contest game this week, given the latest take?"
    HOLD = "Hold, ask me again"

    def test_recommended_keep_live_is_refused_with_his_goal(self):
        err = self.refused([card(question=self.Q, labels=(self.HOLD, "Keep the live music (Recommended)", "Rebuild the track"))])
        for words in ("pro-sounding", "each band member", "move forward correctly", "fallback"):
            self.assertIn(words, err)

    def test_recommended_revert_or_drop_the_build_is_refused(self):
        for pick in ("Revert the mix to the approved one (Recommended)", "Drop the test build of the band music (Recommended)",
                     "Roll back to the previous stems (Recommended)"):
            with self.subTest(pick=pick):
                self.refused([card(question=self.Q, labels=(self.HOLD, pick, "Rebuild the track"))])

    def test_the_description_of_the_recommended_option_counts(self):
        self.refused([card(question=self.Q, labels=(self.HOLD, "Option A (Recommended)", "Option B"),
                           descs=["", "Keep the live music in the game and stop the new build", ""])])

    def test_recommended_move_forward_passes(self):
        pick = "Find out why the new take is worse, with numbers, and rebuild each member's track (Recommended)"
        self.allowed([card(question=self.Q, labels=(self.HOLD, pick, "Keep the live music for now"))])

    def test_keep_live_as_a_plain_option_passes(self):
        self.allowed([card(question=self.Q, labels=(self.HOLD, "Rebuild each member's track (Recommended)", "Keep the live music"))])

    def test_question_only_card_with_no_recommended_option_is_read_as_the_pick(self):
        q = "Drop tonight's Count Me In test build and keep the music that is live in the game now through the contest, yes or no?"
        self.assertIn("move forward correctly", self.refused([card(question=q, labels=(self.HOLD, "Yes", "No"))]))

    def test_a_bare_yes_marked_recommended_carries_the_question_as_the_pick(self):
        q = "Drop tonight's Count Me In test build and keep the music that is live in the game now through the contest, yes or no?"
        for yes in ("Yes (Recommended)", "Yes, do it (Recommended)", "Approve (Recommended)"):
            with self.subTest(yes=yes):
                self.assertIn("move forward correctly", self.refused([card(question=q, labels=(self.HOLD, yes, "No"))]))

    def test_question_with_a_recommended_option_is_not_read_as_the_pick(self):
        q = "Drop tonight's test build and keep the music that is live in the game now through the contest, yes or no?"
        self.allowed([card(question=q, labels=(self.HOLD, "Diagnose the worse take and rebuild each track (Recommended)", "No"))])

    def test_not_a_music_card_passes(self):
        self.allowed([card(question="Should we revert the deploy and keep the live site while the checkout fix is built?",
                           labels=(self.HOLD, "Revert it and keep the live site (Recommended)", "Wait"))])

    def test_music_failure_joins_the_other_problems(self):
        err = self.refused([card(question=self.Q, labels=("Keep the live music (Recommended)", "Hold, ask me again"))])
        self.assertIn("Option 1", err)
        self.assertIn("move forward correctly", err)

    def test_kill_switch_turns_it_off(self):
        self.allowed([card(question=self.Q, labels=(self.HOLD, "Keep the live music (Recommended)", "Rebuild"))],
                     env={"ASK_CARD_GUARD": "off"})


class LaneCards(Base):
    """30 Nov 2026 (hub peer-inbox line 313): a lane opened an AskUserQuestion menu and lane_dialog.py showed only option 4, so the
    question was off screen. A lane (lane.sh sets AFA_LANE=1) writes QUESTION on line 1 of report.md instead; the hub asks Jonathan."""
    LANE = {"AFA_LANE": "1"}
    BLAST = {"question": "Blast Radius stopped a command before it ran: gh pr merge 12. Run it?", "header": "Blast",
             "multiSelect": False, "options": [{"label": "Hold, ask me again", "description": ""}, {"label": "2 - Run it", "description": ""}]}

    def test_a_lane_is_refused_with_where_to_write_the_question(self):
        err = self.refused([card()], env=self.LANE)
        self.assertIn("QUESTION", err)
        self.assertIn("report.md", err)
        self.assertIn("line 1", err)

    def test_the_refusal_names_the_command_that_writes_it(self):
        self.assertIn("report_line.py", self.refused([card()], env=self.LANE))

    def test_an_unattended_lane_is_refused_too(self):
        self.refused([card()], env={"AFA_LANE": "1", "AFA_LANE_UNATTENDED": "1"})

    def test_a_card_that_would_pass_every_other_check_is_still_refused_in_a_lane(self):
        self.allowed([card()])
        self.refused([card()], env=self.LANE)

    def test_the_hub_is_not_refused(self):
        self.allowed([card()])
        self.allowed([card()], env={"AFA_LANE": "0"})
        self.allowed([card()], env={"AFA_LANE": ""})

    def test_a_blast_radius_card_still_works_in_a_lane(self):
        self.allowed([self.BLAST], env=self.LANE)

    def test_a_lookalike_blast_card_is_refused_in_a_lane(self):
        fake = dict(self.BLAST, options=[{"label": "Hold, ask me again", "description": ""}, {"label": "Run it", "description": ""}, {"label": "Other", "description": ""}])
        self.refused([fake], env=self.LANE)

    def test_the_lane_refusal_is_the_only_news_when_other_checks_fail_too(self):
        err = self.refused([card(), card()], env=self.LANE)
        self.assertIn("QUESTION", err)

    def test_kill_switch_turns_it_off_in_a_lane_too(self):
        self.allowed([card()], env={"AFA_LANE": "1", "ASK_CARD_GUARD": "off"})


class AnswerNote(Base):
    """Plan step 1d: an answered card comes back with the line that says a click is not his word (PostToolUse)."""

    NOTE = "PICK (not approved): a card answer is not Jonathan's word; nothing that needs his yes runs on it until he types it."

    def post(self, questions, answers, env=None):
        payload = {"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion",
                   "tool_input": {"questions": questions},
                   "tool_response": {"questions": questions, "answers": answers, "annotations": {}}}
        e = dict(os.environ)
        e.pop("ASK_CARD_GUARD", None)
        e.update(env or {})
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_a_click_on_an_option_gets_the_pick_line(self):
        out = self.post([card()], {LONG_Q: "Apply it (Recommended)"})
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertEqual(out["additionalContext"], self.NOTE)

    def test_hold_gets_the_pick_line_too(self):
        out = self.post([card()], {LONG_Q: "Hold, ask me again"})
        self.assertEqual(out["additionalContext"], self.NOTE)

    def test_a_multi_select_answer_of_clicks_is_not_typed_text(self):
        out = self.post([card()], {LONG_Q: "Apply it (Recommended), Skip it"})
        self.assertEqual(out["additionalContext"], self.NOTE)
        out = self.post([card()], {LONG_Q: "apply it  "})
        self.assertEqual(out["additionalContext"], self.NOTE)

    def test_text_typed_into_other_counts_as_his_words(self):
        out = self.post([card()], {LONG_Q: "Apply it but only to the staging copy"})
        self.assertTrue(out["additionalContext"].startswith(self.NOTE))
        self.assertIn("typed into Other", out["additionalContext"])
        self.assertIn("his own words", out["additionalContext"])

    def test_a_blast_radius_card_gets_no_note(self):
        blast = {"question": "Blast Radius stopped a command before it ran: rm x", "header": "Blast",
                 "multiSelect": False, "options": [{"label": "Hold, ask me again", "description": ""},
                                                   {"label": "2 - Run it", "description": ""}]}
        self.assertIsNone(self.post([blast], {blast["question"]: "2 - Run it"}))

    def test_the_kill_switch_silences_the_note(self):
        self.assertIsNone(self.post([card()], {LONG_Q: "Skip it"}, env={"ASK_CARD_GUARD": "off"}))

    def test_a_card_before_the_answer_is_not_touched_by_the_note(self):
        code, err = self.run_hook([card()])
        self.assertEqual((code, err), (0, ""))

    def test_a_post_event_never_refuses_a_bad_card(self):
        self.assertIsNotNone(self.post([card(), card()], {LONG_Q: "Skip it"}))


class Allowed(Base):
    def test_kill_switch(self):
        self.allowed([card(), card()], env={"ASK_CARD_GUARD": "off"})

    def test_other_tool(self):
        self.allowed([card(), card()], tool="Bash")

    def test_malformed_stdin(self):
        self.allowed(raw="not json")
        self.allowed(raw="")
        self.allowed(raw="[1, 2]")


if __name__ == "__main__":
    unittest.main()

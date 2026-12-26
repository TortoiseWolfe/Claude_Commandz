"""test_decision_quotes.py: decision_quotes.py finds lines that say Jonathan decided something and checks them against his typed words.

Every transcript here is synthetic (written into a temporary folder); the repo is public, so no real text goes in. HOME is a
temporary folder too, so the session lookup under ~/.claude/projects never sees a real transcript.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "decision_quotes.py"
sys.path.insert(0, str(SCRIPT.parent))
import decision_quotes as dq  # noqa: E402

QUESTION = "Should the run keep the sealed copies of the old key or destroy them after a rollback?"
CARD = {"question": QUESTION, "header": "Copies", "multiSelect": False, "options": [
    {"label": "Hold, ask me again", "description": ""},
    {"label": "Keep them (Recommended)", "description": "Keep the sealed copies."},
    {"label": "Destroy them", "description": "Shred them."}]}
OLD_LINE = "- Q2 (his card answer): Keep them, the sealed copies stay until a later try works."
TYPED = "YES, keep the sealed copies and the old key until a later try succeeds; the new key stays live."
GOOD = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal, session %s): "YES, keep the sealed copies and the old key until a later try succeeds."'
GOOD_NO_SESSION = GOOD.replace(", session %s", "")
SID = "1a2b3c4d"


def typed_user(text, origin="human"):
    d = {"type": "user", "message": {"role": "user", "content": text}, "timestamp": "2026-12-19T22:50:00Z"}
    if origin:
        d["origin"] = {"kind": origin}
    return d


def queued(text, kind="human"):
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": kind}}}


def card_asked():
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "c1", "name": "AskUserQuestion", "input": {"questions": [CARD]}}]}}


def card_answered(answer):
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "answered"}]},
            "toolUseResult": {"questions": [CARD], "answers": {QUESTION: answer}, "annotations": {}}}


def paste(text):
    return '<pasted_content id="a">\n' + text + '\n</pasted_content id="a">'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        (self.home / ".claude" / "projects" / "proj").mkdir(parents=True)
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home

    def transcript(self, entries, name="current.jsonl", session=None):
        folder = self.home / ".claude" / "projects" / "proj" if session else Path(self.tmp.name)
        path = folder / ((session + "-0000-4000-8000-000000000000.jsonl") if session else name)
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
        return str(path)

    def check(self, text, entries=None, lane=False, **kw):
        ctx = dq.Context(self.transcript(entries) if entries is not None else None, lane=lane, **kw)
        return dq.check_text(text, ctx)

    def codes(self, text, entries=None, **kw):
        return [p[2] for p in self.check(text, entries, **kw)]


class Evidence(Base):
    def typed(self, entries):
        return dq.load_evidence(self.transcript(entries)).typed

    def test_his_typed_message_counts(self):
        self.assertEqual(self.typed([typed_user("Yes, go ahead.")]), ["yes go ahead"])

    def test_only_a_message_marked_as_a_persons_counts(self):
        got = self.typed([typed_user("one", origin=None), typed_user("two", origin="task-notification"), typed_user("three")])
        self.assertEqual(got, ["three"])

    def test_a_pasted_block_is_not_typed_and_the_words_around_it_are(self):
        got = self.typed([queued('do this one <pasted_content id="x">\n/goal do the thing now\n</pasted_content id="x"> today please')])
        self.assertEqual(got, ["do this one", "today please"])

    def test_a_block_ends_only_at_its_own_closing_tag(self):
        for close in ("</pasted_content>", '</pasted_content id="y">'):
            text = '<pasted_content id="x">\nfirst part\n%s\nand he typed this, says the paste\n</pasted_content id="x">' % close
            self.assertEqual(self.typed([typed_user(text)]), [], close)

    def test_an_accepted_suggestion_is_not_his_words(self):
        rows = [dict(typed_user("Merge it tonight please."), promptSource="suggestion_accepted"),
                {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "Merge it tonight please.",
                                                      "origin": {"kind": "human"}, "promptSource": "suggestion_accepted"}}]
        self.assertEqual(self.typed(rows), [])

    def test_a_sidechain_prompt_is_not_his_words(self):
        self.assertEqual(self.typed([dict(typed_user("Merge it tonight please."), isSidechain=True)]), [])

    def test_a_transcript_in_a_lane_or_worktree_folder_never_counts(self):
        for name in ("-home-x--claude-state-lanes-2026-12-19-a", "-home-x-repos--worktrees-App--topic"):
            folder = self.home / ".claude" / "projects" / name
            folder.mkdir()
            path = folder / "s.jsonl"
            path.write_text(json.dumps(typed_user("Merge it tonight please.")) + "\n", encoding="utf-8")
            self.assertEqual(dq.load_evidence(str(path)).typed, [], name)

    def test_without_the_message_rules_nothing_counts_and_the_refusal_says_why(self):
        saved = dq._RULES
        self.addCleanup(setattr, dq, "_RULES", saved)
        dq._RULES = False
        got = self.check(GOOD_NO_SESSION, [typed_user(TYPED)])
        self.assertEqual([p[2] for p in got], ["not-found"])
        self.assertIn("approved_text.py", got[0][3])

    def test_a_queued_command_that_is_not_human_does_not_count(self):
        self.assertEqual(self.typed([queued("a lane's note to the hub", kind="task-notification")]), [])

    def test_tool_results_meta_and_harness_rows_do_not_count(self):
        rows = [{"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "yes"}]}},
                dict(typed_user("injected skill text"), isMeta=True),
                dict(typed_user("caveat"), rowSource="harness"),
                typed_user("<system-reminder>hook text</system-reminder>")]
        self.assertEqual(self.typed(rows), [])

    def test_a_click_on_an_option_is_not_his_typed_word(self):
        ev = dq.load_evidence(self.transcript([card_asked(), card_answered("Keep them (Recommended)")]))
        self.assertEqual(ev.typed, [])
        self.assertIn("keep them", ev.labels)

    def test_text_typed_into_other_is_his_word(self):
        ev = dq.load_evidence(self.transcript([card_asked(), card_answered("Keep them but only the newest copy")]))
        self.assertEqual(ev.typed, ["keep them but only the newest copy"])

    def test_a_missing_file_is_not_found(self):
        self.assertFalse(dq.load_evidence(str(self.home / "nope.jsonl")).found)


class Claims(Base):
    def kinds(self, text):
        return [k for _n, _l, k in dq.claims_in(text)]

    def test_the_old_wording_is_a_claim(self):
        self.assertEqual(self.kinds(OLD_LINE), ["claim"])

    def test_phrases_that_launder_a_pick(self):
        for line in ["Jonathan approved the swap.", "He chose to keep them.", "Jonathan's OK is on file.", "Per his answer, ship it.",
                     "## Settled: Q2", "Approved by Jonathan on the card.", "The card answer was yes."]:
            self.assertEqual(self.kinds(line), ["claim"], line)

    def test_plain_lines_are_not_claims(self):
        for line in ["Jonathan decides what gets built.", "The lane decided on a retry.", "Keep them in the vault.", "Run the tests.",
                     "Waiting on his word: cd-nextcloud PR 45 merge", "Needs his word on where it runs.",
                     "send on his word via fleet browser", "Do not merge without Jonathan's OK.",
                     "Nothing that needs his yes runs on it until he types it."]:
            self.assertEqual(self.kinds(line), [], line)

    def test_a_pending_wait_does_not_hide_a_claim_elsewhere(self):
        self.assertEqual(self.kinds("Waiting on the build. Jonathan approved the swap."), ["claim"])
        self.assertEqual(self.kinds("Acted on his word: merged."), ["claim"])

    def test_a_pending_word_must_sit_right_before_the_claim(self):
        for line in ["Merged when Jonathan approved it.", "Shipped if Jonathan approved the swap.", "Done before Jonathan decided otherwise.",
                     "Merged when he approved it.", "Ran it when Jonathan's OK came in."]:
            self.assertEqual(self.kinds(line), ["claim"], line)

    def test_a_gh_post_counts_a_pronoun_only_next_to_an_action_he_would_approve(self):
        ui = "Closes the modal after the user confirmed the dialog."
        self.assertEqual([k for _n, _l, k in dq.claims_in(ui, gh_post=True)], [])
        self.assertEqual([k for _n, _l, k in dq.claims_in(ui)], ["claim"])
        self.assertEqual([k for _n, _l, k in dq.claims_in("Jonathan approved the swap.", gh_post=True)], ["claim"])
        for line in ["he approved the merge", "The user confirmed the deploy to production.", "he said yes to the release"]:
            self.assertEqual([k for _n, _l, k in dq.claims_in(line, gh_post=True)], ["claim"], line)

    def test_a_gh_post_with_a_pronoun_and_an_action_anywhere_on_the_line_is_a_claim(self):
        for line in ["Merging now: he approved it.", "he approved closing #12", "Shipped; the user confirmed.", "he approved. Merging."]:
            kinds = [k for _n, _l, k in dq.claims_in(line, gh_post=True)]
            # the last two have the action in another sentence or no pronoun claim in the same sentence as the action: only the line counts
            self.assertEqual(kinds, ["claim"], line)

    def test_only_a_gh_post_is_loosened_a_heredoc_into_a_file_is_not(self):
        for line in ["He chose to keep them.", "The user approved the swap."]:
            self.assertEqual([k for _n, _l, k in dq.claims_in(line)], ["claim"], line)

    def test_a_past_tense_on_his_word_is_a_claim(self):
        for line in ["Merged on his OK.", "Shipped on his word.", "Deployed upon his approval.", "Needed his OK and got it."]:
            self.assertEqual(self.kinds(line), ["claim"], line)

    def test_a_no_or_not_far_from_the_verb_does_not_cancel_a_claim(self):
        for line in ["No blockers, Jonathan approved the merge.", "Not a close call: he decided to keep them.",
                     "Jonathan, not the lane, approved the swap.", "He didn't object; Jonathan approved it.",
                     "He hasn't decided; Jonathan approved it."]:
            self.assertEqual(self.kinds(line), ["claim"], line)
        for line in ["He has not decided yet.", "Jonathan never approved it."]:
            self.assertEqual(self.kinds(line), [], line)

    def test_narrowing_false_alarms_lets_no_real_claim_through(self):
        for line in ["Jonathan approved the merge, which the lane had not confirmed.", "Jonathan, no doubt, approved the merge.",
                     "Held until Jonathan approved it; merged.", "Jonathan, not Greg, approved it.", "Jonathan not only approved it.",
                     "Needs his OK and got it.", "The deploy on his OK is done.", "The deploy on his OK.",
                     "Held until his OK; the swap is complete.", "Waiting on his word, which is now in.", "Needs his OK = yes.",
                     "Pending his approval and it is live.", "Held until his OK is on file.", "Waiting on his word: yes.",
                     "Merge on his OK.", "Merge on his OK from 5:31 PM.", "Proceed on his decision to delete the old backups.",
                     "Delete on his card answer: Destroy them.", "Production deploy on his OK.", "No longer waiting on his OK.",
                     "Jonathan read decision_quotes.py and approved it.",
                     "The deploy on his OK via the hub terminal.", "Production deploy on his OK via Slack.",
                     "The send on his word via email.", "Delete on his card answer via the script.",
                     "We aren't waiting on his OK.", "No more waiting on his OK.", "Done with waiting on his OK.",
                     "We did not ship without his OK."]:
            self.assertEqual(self.kinds(line), ["claim"], line)
        for line in ["He approved the swap.", "The user approved the swap in the dialog.", "The user confirmed the new key in the popup.",
                     "The user approved it with one click.", "The user picked Keep them in the dialog.",
                     "After the user confirmed the contact form it went to prod."]:
            self.assertEqual([k for _n, _l, k in dq.claims_in(line, gh_post=True)], ["claim"], line)
        for line in ["Waiting on his word: cd-nextcloud PR 45 merge", "Do not merge without Jonathan's OK.", "He has not decided yet.",
                     "Jonathan never approved it.",
                     "send on his word via fleet browser",
                     "Reply to the client: send on his word via fleet browser", "Not merged, waiting on his OK.",
                     "- Never send without his OK."]:
            self.assertEqual(self.kinds(line), [], line)
        self.assertEqual(dq.claims_in("Closes the modal after the user confirmed the dialog.", gh_post=True), [])

    def test_pick_and_unconfirmed_lines_are_allowed(self):
        self.assertEqual(self.kinds("PICK (not approved): keep the copies."), ["pick"])
        self.assertEqual(self.kinds("- **PICK (not approved)**: his card answer was Keep them."), ["pick"])
        self.assertEqual(self.kinds("UNCONFIRMED: his card answer was Keep them (not typed)."), [])

    def test_a_decision_line_is_its_own_kind(self):
        self.assertEqual(self.kinds(GOOD % SID), ["decision"])


class Judging(Base):
    def test_the_old_line_is_refused_as_no_quote(self):
        got = self.check(OLD_LINE, [card_asked(), card_answered("Keep them (Recommended)")])
        self.assertEqual([p[2] for p in got], ["no-quote"])
        self.assertIn("PICK (not approved)", got[0][3])

    def test_a_decision_traced_to_a_typed_message_passes(self):
        self.assertEqual(self.codes(GOOD % SID, [typed_user(TYPED)]), [])

    def test_a_pasted_goal_alone_is_not_his_word(self):
        self.assertEqual(self.codes(GOOD_NO_SESSION, [queued(paste(TYPED))]), ["not-found"])

    def test_case_and_punctuation_do_not_matter(self):
        line = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): "yes keep the SEALED copies, and the old key"'
        self.assertEqual(self.codes(line, [typed_user(TYPED)]), [])

    def test_keep_them_from_a_card_is_refused_as_a_decision(self):
        line = 'DECISION (Jonathan, 19 Dec 2026 5:31 PM, hub terminal): "Keep them (Recommended)"'
        got = self.check(line, [card_asked(), card_answered("Keep them (Recommended)")])
        self.assertEqual([p[2] for p in got], ["card"])
        self.assertIn("card option label", got[0][3])

    def test_keep_them_from_a_card_is_allowed_as_a_pick(self):
        line = "PICK (not approved): Keep them (Recommended), the card's own label."
        self.assertEqual(self.codes(line, [card_asked(), card_answered("Keep them (Recommended)")]), [])

    def test_a_quote_he_never_typed_is_refused(self):
        self.assertEqual(self.codes(GOOD_NO_SESSION, [typed_user("Hello there, how is the build going today?")]), ["not-found"])

    def test_a_quote_only_the_assistant_said_is_refused(self):
        said = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": TYPED}]}}
        self.assertEqual(self.codes(GOOD_NO_SESSION, [said]), ["not-found"])

    def test_a_quote_from_a_task_notification_is_refused(self):
        self.assertEqual(self.codes(GOOD_NO_SESSION, [queued(TYPED, kind="task-notification")]), ["not-found"])

    def test_the_header_must_have_jonathan_date_time_and_place(self):
        for header in ["a lane, 19 Dec 2026 5:50 PM, hub terminal", "Jonathan, 5:50 PM, hub terminal", "Jonathan, 19 Dec 2026, hub terminal",
                       "Jonathan, 19 Dec 2026 5:50 PM"]:
            line = 'DECISION (%s): "%s"' % (header, TYPED)
            self.assertEqual(self.codes(line, [typed_user(TYPED)]), ["bad-header"], header)

    def test_a_decision_with_no_quote_is_refused(self):
        self.assertEqual(self.codes("DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): keep them", [typed_user(TYPED)]), ["no-quote"])

    def test_words_after_the_closing_quote_are_refused(self):
        line = GOOD_NO_SESSION + " and he approved the migration as well."
        self.assertEqual(self.codes(line, [typed_user(TYPED)]), ["no-quote"])
        self.assertEqual(self.codes(GOOD_NO_SESSION + ".", [typed_user(TYPED)]), [])

    def test_a_claim_in_front_of_the_decision_is_a_second_unquoted_claim(self):
        line = "He approved the migration too. " + GOOD_NO_SESSION
        self.assertEqual(self.codes(line, [typed_user(TYPED)]), ["no-quote"])
        self.assertEqual(self.codes("Step 3: " + GOOD_NO_SESSION, [typed_user(TYPED)]), [])

    def test_a_multi_select_answer_is_clicks_not_his_words(self):
        two = "Keep them, Destroy them"
        entries = [card_asked(), card_answered(two)]
        line = 'DECISION (Jonathan, 19 Dec 2026 5:31 PM, hub terminal): "Keep them, Destroy them"'
        self.assertEqual(self.codes(line, entries), ["not-found"])

    def test_a_multi_select_of_labels_that_hold_commas_is_still_clicks(self):
        labels = ["Keep them, sealed", "Destroy them, all of them"]
        card = {"question": QUESTION, "header": "Copies", "multiSelect": True,
                "options": [{"label": x, "description": ""} for x in labels]}
        asked = card_asked()
        asked["message"]["content"][0]["input"] = {"questions": [card]}
        answered = card_answered(", ".join(labels))
        answered["toolUseResult"]["questions"] = [card]
        self.assertEqual(dq.load_evidence(self.transcript([asked, answered])).typed, [])
        answered["toolUseResult"]["answers"] = {QUESTION: labels[0] + ", but only the newest one"}
        self.assertEqual(dq.load_evidence(self.transcript([asked, answered])).typed, ["but only the newest one"])
        answered["toolUseResult"]["answers"] = {QUESTION: "do not " + labels[1]}  # nothing is cut off the end of his words
        self.assertEqual(dq.load_evidence(self.transcript([asked, answered])).typed, [dq.norm("do not " + labels[1])])

    def test_a_line_shaped_like_a_decision_but_not_well_formed_is_a_claim(self):
        for line in ["Decision (Jonathan, 19 Dec 2026 5:50 PM, hub, session 1a2b3c4d): keep them",
                     'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub (tab 2), session 1a2b3c4d): "x"']:
            self.assertEqual(self.codes(line, [typed_user(TYPED)]), ["no-quote"], line)

    def test_a_pick_label_or_unconfirmed_does_not_excuse_a_claim_after_it(self):
        for line in ["PICK (not approved): none. Jonathan approved deleting all branches.",
                     "Jonathan approved the deletes; UNCONFIRMED items below."]:
            self.assertEqual(self.codes(line, [typed_user("hi")]), ["no-quote"], line)
        for line in ["PICK (not approved): keep them; a card answer is not Jonathan's word.",
                     "PICK (not approved): keep them; he has not decided yet.",
                     "UNCONFIRMED: Jonathan approved the deletes, never typed."]:
            self.assertEqual(self.codes(line, [typed_user("hi")]), [], line)

    def test_the_user_is_jonathan_too(self):
        self.assertEqual(self.codes("The user approved deleting the old branches.", [typed_user("hi")]), ["no-quote"])
        self.assertEqual(self.codes("Jonathan accepted the plan.", [typed_user("hi")]), ["no-quote"])

    def test_a_compaction_summary_is_not_his_words(self):
        summary = typed_user("The user said: " + TYPED)
        summary["isCompactSummary"] = True
        self.assertEqual(self.codes(GOOD_NO_SESSION, [summary]), ["not-found"])

    def test_a_lane_naming_its_own_session_does_not_vouch_for_itself(self):
        path = self.transcript([typed_user(TYPED)], session=SID)
        ctx = dq.Context(path, lane=True)
        problems = dq.check_text(GOOD % SID, ctx)
        self.assertEqual([p[2] for p in problems], ["no-source"])

    def test_shell_text_around_a_correct_decision_is_not_his_words(self):
        entries = [typed_user(TYPED)]
        for cmd in ["echo '%s' >> hub/deadlines.tsv" % GOOD_NO_SESSION,
                    "gh issue comment 1 --body '%s' --repo o/r" % GOOD_NO_SESSION,
                    'gh issue comment 1 --body "%s" --repo o/r' % GOOD_NO_SESSION.replace('"', '\\"'),
                    "printf '%s\\tcol2\\n' | tee hub/deadlines.tsv" % GOOD_NO_SESSION]:
            ctx = dq.Context(self.transcript(entries))
            self.assertEqual(dq.check_text(cmd, ctx, shell=True), [], cmd)
        bad = "echo '%s and he approved the migration' >> hub/deadlines.tsv" % GOOD_NO_SESSION
        ctx = dq.Context(self.transcript(entries))
        self.assertEqual([p[2] for p in dq.check_text(bad, ctx, shell=True)], ["no-quote"])

    def test_a_claim_hidden_behind_a_shell_word_or_a_column_is_refused(self):
        entries = [typed_user(TYPED)]
        ctx = dq.Context(self.transcript(entries))
        cmd = "echo '%s' ; echo he approved the migration >> hub/deadlines.tsv" % GOOD_NO_SESSION
        self.assertEqual([p[2] for p in dq.check_text(cmd, ctx, shell=True)], ["no-quote"])
        self.assertEqual(self.codes(GOOD_NO_SESSION + "\the approved the migration", entries), ["no-quote"])

    def test_extra_columns_after_the_quote_in_a_tsv_line_are_fine(self):
        self.assertEqual(self.codes(GOOD_NO_SESSION + "\t2026-12-20\tnote", [typed_user(TYPED)]), [])

    def test_a_short_quote_must_be_a_whole_message(self):
        line = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): "yes"'
        self.assertEqual(self.codes(line, [typed_user("Yes")]), [])
        self.assertEqual(self.codes(line, [typed_user("Yes, but wait for the report first")]), ["not-found"])

    def test_an_ellipsis_skips_words_in_order(self):
        line = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): "YES, keep the sealed copies ... the new key stays live."'
        self.assertEqual(self.codes(line, [typed_user(TYPED)]), [])
        swapped = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): "the new key stays live ... YES, keep the sealed copies"'
        self.assertEqual(self.codes(swapped, [typed_user(TYPED)]), ["not-found"])

    def test_text_typed_into_other_can_be_quoted(self):
        entries = [card_asked(), card_answered("Keep them but only the newest copy of the old key")]
        line = 'DECISION (Jonathan, 19 Dec 2026 5:31 PM, hub terminal): "Keep them but only the newest copy of the old key"'
        self.assertEqual(self.codes(line, entries), [])

    def test_a_named_session_vouches_for_a_quote_in_a_lane(self):
        self.transcript([typed_user(TYPED)], session=SID)
        line = GOOD % SID
        self.assertEqual(self.codes(line, [typed_user("the hub relayed this lane's prompt, quoting him")], lane=True), [])

    def test_in_a_lane_its_own_prompt_does_not_count_as_his(self):
        self.assertEqual(self.codes(GOOD % SID, [typed_user(TYPED)], lane=True), ["no-source"])

    def test_a_named_session_with_no_kept_transcript_is_no_source(self):
        self.assertEqual(self.codes(GOOD % "deadbeef", [typed_user("hello")]), ["no-source"])

    def test_the_current_transcript_is_enough_when_the_named_one_is_gone(self):
        self.assertEqual(self.codes(GOOD % "deadbeef", [typed_user(TYPED)]), [])

    def test_a_quote_not_in_the_named_session_is_refused(self):
        self.transcript([typed_user("Something else entirely, nothing about keys.")], session=SID)
        self.assertEqual(self.codes(GOOD % SID, [typed_user("hi")]), ["not-found"])

    def test_session_lookup_only_reads_the_projects_folder(self):
        self.assertIsNone(dq.find_session_transcript("../../../etc"))
        self.assertIsNone(dq.find_session_transcript("zz"))


class Audit(Base):
    def test_statuses(self):
        self.transcript([typed_user(TYPED)], session=SID)
        folder = Path(self.tmp.name) / "docs"
        folder.mkdir()
        (folder / "a.md").write_text("\n".join([
            "plain line",
            GOOD % SID,
            OLD_LINE,
            "He approved the swap.",
            'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal, session %s): "a thing he never said at all"' % SID,
            'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal, session deadbeef): "some words"',
            "PICK (not approved): keep them.",
        ]) + "\n", encoding="utf-8")
        rows = dq.audit([str(folder)])
        self.assertEqual([r[2] for r in rows], ["TRACED", "UNCONFIRMED-card", "UNCONFIRMED-no-quote", "UNCONFIRMED-not-found", "NO-SOURCE-KEPT"])
        self.assertTrue(all(r[1].startswith(str(folder / "a.md") + ":") for r in rows))

    def test_a_skip_list_is_honoured(self):
        folder = Path(self.tmp.name) / "docs"
        (folder / "private").mkdir(parents=True)
        (folder / "private" / "x.md").write_text(OLD_LINE + "\n", encoding="utf-8")
        (folder / "y.md").write_text(OLD_LINE + "\n", encoding="utf-8")
        rows = dq.audit([str(folder)], skip_prefixes=[os.path.realpath(str(folder / "private"))])
        self.assertEqual([r[1].split(":")[0] for r in rows], [str(folder / "y.md")])

    def test_search_projects_finds_a_quote_with_no_named_session(self):
        self.transcript([typed_user(TYPED)], session=SID)
        line = 'DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal): "YES, keep the sealed copies and the old key until a later try succeeds."'
        folder = Path(self.tmp.name) / "docs"
        folder.mkdir()
        (folder / "b.md").write_text(line + "\n", encoding="utf-8")
        self.assertEqual([r[2] for r in dq.audit([str(folder)])], ["UNCONFIRMED-not-found"])
        self.assertEqual([r[2] for r in dq.audit([str(folder)], search_projects=True)], ["TRACED"])


class CommandLine(Base):
    def run_cli(self, *args, stdin=None):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True, env=env, timeout=60)

    def test_check_exits_1_with_one_line_per_refusal(self):
        t = self.transcript([card_asked(), card_answered("Keep them (Recommended)")])
        r = self.run_cli("check", "-", "--transcript", t, stdin=OLD_LINE + "\n")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("line 1 [no-quote]"), r.stdout)

    def test_check_exits_0_when_the_text_is_clean(self):
        t = self.transcript([typed_user(TYPED)])
        r = self.run_cli("check", "-", "--transcript", t, stdin=(GOOD % SID) + "\nPICK (not approved): wait.\n")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_claims_lists_kinds(self):
        r = self.run_cli("claims", "-", stdin="ok\n" + OLD_LINE + "\n")
        self.assertEqual(r.stdout.split("\t")[:2], ["2", "claim"])

    def test_audit_prints_a_header_and_rows(self):
        f = Path(self.tmp.name) / "c.md"
        f.write_text(OLD_LINE + "\n", encoding="utf-8")
        r = self.run_cli("audit", str(f))
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "date\tfile:line\tstatus\tclaim")
        self.assertEqual(lines[1].split("\t")[2], "UNCONFIRMED-card")


class PasteRule(Base):
    """His rule of 20 Dec: a paste in his hub session on NX-01 counts when it carries his quoted words, date, time and source."""

    STATED = "Jonathan, 20 Dec, 8:31 AM, via Duet: "
    WORDS = "keep the sealed copies and the old key until a later try succeeds"
    LINE = 'DECISION (Jonathan, 20 Dec 2026 8:31 AM, via Duet, hub terminal, session %s): "%s"' % (SID, "%s")

    def setUp(self):
        super().setUp()
        machine = Path(self.tmp.name) / "machine"
        machine.write_text("NX-01\n", encoding="utf-8")
        self.machine = machine
        for key, value in (("APPROVED_TEXT_HUB_FOLDER", "hub"), ("APPROVED_TEXT_MACHINE_FILE", str(machine))):
            old = os.environ.get(key)
            os.environ[key] = value
            self.addCleanup(lambda k=key, o=old: os.environ.pop(k, None) if o is None else os.environ.__setitem__(k, o))

    def judged(self, body, words=WORDS, folder="hub", entry=typed_user):
        path = self.home / ".claude" / "projects" / folder
        path.mkdir(exist_ok=True)
        (path / (SID + "-0000-4000-8000-000000000000.jsonl")).write_text(json.dumps(entry(body)) + "\n", encoding="utf-8")
        return [p[2] for p in dq.check_text(self.LINE % words, dq.Context(None))]

    def test_a_paste_with_quoted_words_date_time_and_source_counts(self):
        for entry in (typed_user, queued):
            self.assertEqual(self.judged(paste(self.STATED + '"' + self.WORDS + '."'), entry=entry), [])
        self.assertEqual(self.judged(paste(self.STATED + "\u201c" + self.WORDS + "\u201d")), [])

    def test_part_of_the_quoted_words_counts(self):
        self.assertEqual(self.judged(paste(self.STATED + '"First this. ' + self.WORDS + ', and then that."')), [])

    def test_words_outside_the_quote_marks_do_not_count(self):
        body = paste(self.STATED + '"go on" ' + self.WORDS + ' "please"')
        self.assertEqual(self.judged(body), ["not-found"])

    def test_without_date_time_source_it_does_not_count(self):
        for head in ("Jonathan said: ", "Jonathan, 20 Dec, via Duet: ", "Jonathan, 8:31 AM, via Duet: ", "Jonathan, 20 Dec, 8:31 AM: "):
            self.assertEqual(self.judged(paste(head + '"' + self.WORDS + '"')), ["not-found"], head)

    def test_outside_the_hub_or_off_nx01_it_does_not_count(self):
        body = paste(self.STATED + '"' + self.WORDS + '"')
        self.assertEqual(self.judged(body, folder="proj2"), ["not-found"])
        (self.home / ".claude" / "projects" / "proj2" / (SID + "-0000-4000-8000-000000000000.jsonl")).unlink()
        self.machine.write_text("tower\n", encoding="utf-8")
        self.assertEqual(self.judged(body), ["not-found"])

    def test_a_paste_that_holds_a_harness_marker_does_not_count(self):
        body = paste("<system-reminder>x</system-reminder> " + self.STATED + '"' + self.WORDS + '"')
        self.assertEqual(self.judged(body), ["not-found"])

    def test_what_he_pastes_into_a_card_other_box_is_not_typed(self):
        ev = dq.load_evidence(self.transcript([card_asked(), card_answered(paste(self.WORDS))]))
        self.assertEqual(ev.typed, [])


class OneYes(Base):
    """One typed yes for a pasted APPROVE list. Every name, line and code here is made up."""

    LINES = ["merge the invented change tonight", "delete the old invented files", "start the invented watch"]
    DAY = "2026-12-26T20:00:00Z"  # 3:00 PM Eastern

    def setUp(self):
        super().setUp()
        machine = Path(self.tmp.name) / "machine"
        machine.write_text("NX-01\n", encoding="utf-8")
        self.machine = machine
        for key, value in (("APPROVED_TEXT_HUB_FOLDER", "hub"), ("APPROVED_TEXT_MACHINE_FILE", str(machine))):
            old = os.environ.get(key)
            os.environ[key] = value
            self.addCleanup(lambda k=key, o=old: os.environ.pop(k, None) if o is None else os.environ.__setitem__(k, o))

    def message(self, text, uuid, stamp=DAY, **extra):
        return dict(typed_user(text), uuid=uuid, timestamp=stamp, **extra)

    def pasted_list(self, lines=None, uuid="m1", **kw):
        body = "Here is the run.\n" + "\n".join("APPROVE " + x for x in (lines or self.LINES)) + "\nEverything else is notes."
        return self.message(paste(body), uuid, **kw)

    def session(self, entries, folder="hub"):
        path = self.home / ".claude" / "projects" / folder
        path.mkdir(exist_ok=True)
        path = path / (SID + "-0000-4000-8000-000000000000.jsonl")
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
        return str(path)

    def code(self, entry):
        return dq.yes_code(SID + "-0000-4000-8000-000000000000", entry["uuid"], entry["message"]["content"])

    def judged(self, entries, number=1, quote=None, code=None, folder="hub", lines=None, when="26 Dec 2026 3:00 PM"):
        self.session(entries, folder)
        line = 'DECISION (Jonathan, %s, hub terminal, session %s, one yes %s line %d): "%s"' % (
            when, SID, code or self.code(entries[0]), number, quote if quote is not None else (lines or self.LINES)[number - 1])
        return [p[2] for p in dq.check_text(line, dq.Context(None))]

    def with_yes(self, words="YES %s", first=None, **kw):
        first = first or self.pasted_list()
        return [first, self.message(words % self.code(first), "m2", **kw)]

    def test_a_typed_yes_covers_the_numbered_lines(self):
        self.assertEqual(self.judged(self.with_yes()), [])
        self.assertEqual(self.judged(self.with_yes(), number=3), [])
        self.assertEqual(self.judged(self.with_yes("  yes %s  "), number=3), [])

    def test_a_yes_for_some_lines_covers_only_those(self):
        self.assertEqual(self.judged(self.with_yes("YES %s 3"), number=3), [])
        self.assertEqual(self.judged(self.with_yes("YES %s 3"), number=1), ["one-yes"])

    def test_a_yes_sent_while_the_model_was_working_counts(self):
        first = self.pasted_list()
        yes = {"type": "attachment", "uuid": "m2", "timestamp": self.DAY,
               "attachment": {"type": "queued_command", "prompt": "YES " + self.code(first), "origin": {"kind": "human"}}}
        self.assertEqual(self.judged([first, yes]), [])

    def test_a_paste_with_no_typed_yes_is_refused(self):
        self.assertEqual(self.judged([self.pasted_list()]), ["one-yes"])

    def test_a_yes_that_is_not_his_typing_is_refused(self):
        first = self.pasted_list()
        yes = "YES " + self.code(first)
        card = card_answered(yes)
        for bad in (self.message(paste(yes), "m2"),
                    self.message(yes, "m2", promptSource="suggestion_accepted"),
                    self.message(yes, "m2", isSidechain=True),
                    self.message(yes, "m2", isMeta=True),
                    dict(self.message(yes, "m2"), origin={"kind": "peer"}),
                    dict(card, uuid="m2", timestamp=self.DAY),
                    self.message(yes + " please", "m2"),
                    self.message("I will not say " + yes, "m2")):
            self.assertEqual(self.judged([first, bad]), ["one-yes"], bad)

    def test_a_yes_typed_before_the_paste_is_refused(self):
        first = self.pasted_list()
        self.assertEqual(self.judged([self.message("YES " + self.code(first), "m0"), first], code=self.code(first)), ["one-yes"])

    def test_the_next_day_in_eastern_time_is_refused(self):
        late = self.pasted_list(stamp="2026-12-27T04:55:00Z")  # 11:55 PM Eastern on the 26th
        self.assertEqual(self.judged(self.with_yes(first=late, stamp="2026-12-27T04:59:00Z"), when="26 Dec 2026 11:59 PM"), [])
        self.assertEqual(self.judged(self.with_yes(first=late, stamp="2026-12-27T05:01:00Z")), ["one-yes"])

    def test_only_the_whole_line_unchanged_counts(self):
        for quote in ("merge the invented change", "merge the invented change tonight.", "Merge the invented change tonight",
                      "start the invented watch"):
            self.assertEqual(self.judged(self.with_yes(), quote=quote), ["one-yes"], quote)
        self.assertEqual(self.judged(self.with_yes(), number=4, quote="Everything else is notes."), ["one-yes"])

    def test_a_line_not_marked_approve_cannot_be_approved(self):
        self.assertEqual(self.judged(self.with_yes(), number=2, quote="Everything else is notes."), ["one-yes"])

    def test_a_line_that_needs_its_own_sentence_is_never_covered(self):
        for words in ("YES %s", "YES %s 2"):
            self.assertEqual(self.judged(self.with_yes(words), number=2), ["one-yes"])
        for line in ("delete it", "remove the branch", "spend ten on it", "buy the plan", "costs $5", "rotate the key",
                     "send the mail", "reply to them", "publish the page", "deploy to production", "change the guard",
                     "edit the deny rules", "unlock main", "force the branch"):
            self.assertFalse(dq.coverable(line), line)
        for line in ("merge the invented change tonight", "start the invented watch", "read the invented notes"):
            self.assertTrue(dq.coverable(line), line)

    def test_a_paste_sent_again_needs_a_new_yes(self):
        first, yes = self.with_yes()
        again = self.pasted_list(uuid="m3")
        self.assertNotEqual(self.code(first), self.code(again))
        self.assertEqual(self.judged([first, yes, again], code=self.code(again)), ["one-yes"])

    def test_a_list_that_is_too_long_or_hides_characters_cannot_be_approved(self):
        for lines in (["watch thing %d" % i for i in range(11)], ["x" * 201], ["start the watch\u202e now"],
                      ["start the watch\u200b"], ["start the\u00a0watch"], ["start the watch\u2028and more"],
                      ["d\u0435lete the files"], ["start\tthe watch"]):
            got = dq.yes_lists(self.session(self.with_yes(first=self.pasted_list(lines))))[0]
            self.assertTrue(got["problem"], repr(lines[0]))
            self.assertEqual(got["approved"], {}, repr(lines[0]))
        self.assertEqual(self.judged(self.with_yes(first=self.pasted_list(["x" * 201])), lines=["x" * 201]), ["one-yes"])
        ten = ["watch thing %d" % i for i in range(10)]
        self.assertEqual(self.judged(self.with_yes(first=self.pasted_list(ten)), number=10, lines=ten), [])

    def test_a_record_with_another_date_or_time_than_his_yes_is_refused(self):
        for when in ("27 Dec 2026 3:00 PM", "3 Jan 2027 3:00 PM", "26 Dec 2026 3:01 PM", "26 Dec 2026 3:00 AM"):
            self.assertEqual(self.judged(self.with_yes(), when=when), ["one-yes"], when)

    def test_only_plain_characters_can_be_approved(self):
        # Latin letters that look like ASCII ones, a fullwidth letter and a combining mark would hide a word from the list
        for line in ("\u0261uard the thing", "de\u026Cete the files", "\uff44elete the files", "de\u0301lete the files",
                     "d\u0131sable it", "pay \u00a35"):
            self.assertTrue(dq.list_problem([line]), ascii(line))
        self.assertIsNone(dq.list_problem(["merge the \u2018invented\u2019 change \u2014 \u201ctonight\u201d \u2013 then\u2026"]))

    def test_a_listed_word_is_found_inside_a_name_and_the_publishing_verbs_are_listed(self):
        for line in ("run delete_user tonight", "run the user_delete job", "call removeAll", "call userDelete", "read API_KEY",
                     "print the apiKey", "change the APIKey", "merge the pre_commit_hook change", "set key2", "set the apikey",
                     "ship it tonight", "launch the site", "transfer the domain", "push the branch", "run the migration",
                     "make it go-live", "discard the old files", "nuke the folder", "prune the branches", "reset the history"):
            self.assertFalse(dq.coverable(line), line)
        for line in ("merge the invented change tonight", "watch the monkey_patch test", "start the invented watch"):
            self.assertTrue(dq.coverable(line), line)

    def test_a_prefix_odd_capitals_or_wide_spacing_do_not_hide_a_listed_word(self):
        for line in ("redeploy the site", "resend the draft", "republish the page", "unpublish the page", "fix the DBdelete job",
                     "run user_deLete", "autodelete old ones", "make it go  live", "make it go - live", "top  up the account",
                     "reship it", "repost the note", "repay the loan", "clear the safeguard",
                     "go\u2013live tonight", "top\u2014up the account", "run DBdrop", "run DBwipe", "run DBreset",
                     "run DBdropTable", "run DBdrop_table", "run DBdrop2", "run DBwipeAll", "call DBuserDrop"):
            self.assertFalse(dq.coverable(line), line)
        for line in ("investigate the delegate list", "check the clock on the block", "note the monkey and the relationship",
                     "restart the invented lane"):
            self.assertTrue(dq.coverable(line), line)

    def test_outside_his_hub_session_or_off_nx01_nothing_is_listed(self):
        self.assertEqual(self.judged(self.with_yes(), folder="proj2"), ["one-yes"])
        (self.home / ".claude" / "projects" / "proj2" / (SID + "-0000-4000-8000-000000000000.jsonl")).unlink()
        self.machine.write_text("tower\n", encoding="utf-8")
        self.assertEqual(self.judged(self.with_yes()), ["one-yes"])

    def test_a_one_yes_record_needs_its_form(self):
        self.session(self.with_yes())
        for meta, want in (("one yes 12345678", "bad-header"), ("one yes abc line 1", "bad-header")):
            line = 'DECISION (Jonathan, 26 Dec 2026 3:01 PM, hub terminal, session %s, %s): "x"' % (SID, meta)
            self.assertEqual([p[2] for p in dq.check_text(line, dq.Context(None))], [want], meta)
        line = 'DECISION (Jonathan, 26 Dec 2026 3:01 PM, hub terminal, one yes 12345678 line 1): "x"'
        self.assertEqual([p[2] for p in dq.check_text(line, dq.Context(None))], ["bad-header"])

    def test_the_commands_print_the_list_and_the_records(self):
        first = self.pasted_list()
        self.session([first])
        env = dict(os.environ, HOME=str(self.home))
        run = lambda cmd: subprocess.run([sys.executable, "-I", str(SCRIPT), cmd, "--session", SID],
                                         capture_output=True, text=True, env=env)
        listed = run("yes-list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("1. merge the invented change tonight\n", listed.stdout)
        self.assertIn("2. delete the old invented files   [needs its own typed sentence]", listed.stdout)
        self.assertIn("YES " + self.code(first), listed.stdout)
        self.assertEqual(run("yes-records").returncode, 1)
        self.session(self.with_yes(first=first))
        records = run("yes-records")
        self.assertEqual(records.returncode, 0, records.stderr)
        self.assertEqual(records.stdout.count("DECISION ("), 2)  # line 2 needs its own sentence
        self.assertEqual(dq.check_text(records.stdout, dq.Context(None)), [])


if __name__ == "__main__":
    unittest.main()

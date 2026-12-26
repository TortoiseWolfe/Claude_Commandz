"""test_decision_quote_guard.py: decision-quote-guard.py refuses a record that says Jonathan decided something without his own words behind it.

Run as its own process with a temporary HOME. Every transcript is synthetic: the repo is public, so no real text goes in.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "decision-quote-guard.py"

QUESTION = "Should the run keep the sealed copies of the old key or destroy them after a rollback?"
CARD = {"question": QUESTION, "header": "Copies", "multiSelect": False, "options": [
    {"label": "Hold, ask me again", "description": ""},
    {"label": "Keep them (Recommended)", "description": "Keep the sealed copies."},
    {"label": "Destroy them", "description": "Shred them."}]}
OLD = "- Q2 (his card answer): Keep them, the sealed copies stay until a later try works."
TYPED = "YES, keep the sealed copies and the old key until a later try succeeds; the new key stays live."
DECISION = ('DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal, session 1a2b3c4d): '
            '"YES, keep the sealed copies and the old key until a later try succeeds."')
PICK = "PICK (not approved): keep the sealed copies until he types his answer."


def typed(text):
    return {"type": "user", "message": {"role": "user", "content": text}, "origin": {"kind": "human"}}


def pasted(text):
    return {"type": "attachment", "attachment": {"type": "queued_command", "origin": {"kind": "human"},
                                                 "prompt": '<pasted_content id="a1">\n' + text + '\n</pasted_content id="a1">'}}


CARD_ASKED = {"type": "assistant", "message": {"role": "assistant", "content": [
    {"type": "tool_use", "id": "c1", "name": "AskUserQuestion", "input": {"questions": [CARD]}}]}}
CARD_CLICKED = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "answered"}]},
                "toolUseResult": {"questions": [CARD], "answers": {QUESTION: "Keep them (Recommended)"}, "annotations": {}}}


def bash_call(command):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": command}}]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="decision-guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.state = self.home / ".claude" / "state"
        (self.state / "lanes" / "lane1").mkdir(parents=True)
        (self.home / "repos" / "hub").mkdir(parents=True)
        self.handoff = self.state / "hub-handoff-test-guard.md"

    def transcript(self, entries):
        path = self.tmp / "t.jsonl"
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")
        return str(path)

    def run_raw(self, payload, env_extra=None, hook=HOOK):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(hook)], input=payload, capture_output=True, text=True, env=env, timeout=30)

    def run_hook(self, tool, tin, entries=(), env_extra=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tin, "transcript_path": self.transcript(list(entries))}
        return self.run_raw(json.dumps(payload), env_extra)

    def write(self, path, content, entries=(), env_extra=None):
        return self.run_hook("Write", {"file_path": str(path), "content": content}, entries, env_extra)

    def stop(self, entries, **extra):
        payload = {"hook_event_name": "Stop", "transcript_path": self.transcript(list(entries)), **extra}
        return self.run_raw(json.dumps(payload))


class Writes(Base):
    def test_the_old_line_is_refused_in_a_hub_handoff(self):
        r = self.write(self.handoff, "## Done\n" + OLD + "\n", [CARD_ASKED, CARD_CLICKED])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("decision-quote-guard", r.stderr)
        self.assertIn("PICK (not approved)", r.stderr)
        self.assertIn("line 2", r.stderr)

    def test_the_decision_line_passes(self):
        r = self.write(self.handoff, "## Done\n" + DECISION + "\n", [typed(TYPED)])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_pasted_goal_alone_is_not_his_word(self):
        line = DECISION.replace(", session 1a2b3c4d", "")
        r = self.write(self.handoff, line + "\n", [pasted("/goal first do this. " + TYPED)])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Pasted text counts only", r.stderr)

    def test_a_pick_line_passes(self):
        r = self.write(self.handoff, PICK + "\n", [CARD_ASKED, CARD_CLICKED])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_keep_them_from_a_card_is_refused_as_a_decision_and_allowed_as_a_pick(self):
        entries = [CARD_ASKED, CARD_CLICKED]
        bad = 'DECISION (Jonathan, 19 Dec 2026 5:31 PM, hub terminal): "Keep them (Recommended)"'
        r = self.write(self.handoff, bad + "\n", entries)
        self.assertEqual(r.returncode, 2)
        self.assertIn("card option label", r.stderr)
        self.assertEqual(self.write(self.handoff, "PICK (not approved): Keep them (Recommended)\n", entries).returncode, 0)

    def test_a_decision_he_never_typed_is_refused(self):
        r = self.write(self.handoff, DECISION.replace(", session 1a2b3c4d", "") + "\n", [typed("hello, how is the build going today?")])
        self.assertEqual(r.returncode, 2)
        self.assertIn("not in any message he typed", r.stderr)

    def test_a_line_that_says_unconfirmed_passes(self):
        r = self.write(self.handoff, "UNCONFIRMED: his card answer was Keep them, never typed.\n", [CARD_ASKED, CARD_CLICKED])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_watched_file_is_covered(self):
        for path in (self.state / "lanes" / "lane1" / "prompt.md", self.state / "lanes" / "lane1" / "decision-q2.md",
                     self.home / "repos" / "hub" / "deadlines.tsv"):
            self.assertEqual(self.write(path, OLD + "\n").returncode, 2, str(path))

    def test_other_files_are_not_watched(self):
        for path in (self.state / "notes.md", self.state / "lanes" / "lane1" / "report.md", self.state / "lanes" / "lane1" / "handoff.md",
                     self.home / "repos" / "other" / "deadlines.tsv", self.state / "hub-handoff-test" / "x.md"):
            self.assertEqual(self.write(path, OLD + "\n").returncode, 0, str(path))

    def test_a_lane_is_not_vouched_for_by_its_own_prompt(self):
        r = self.write(self.handoff, DECISION.replace(", session 1a2b3c4d", "") + "\n", [typed(TYPED)], env_extra={"AFA_LANE": "1"})
        self.assertEqual(r.returncode, 2)

    def test_a_lane_can_cite_a_session_whose_transcript_is_kept(self):
        kept = self.home / ".claude" / "projects" / "p"
        kept.mkdir(parents=True)
        (kept / "1a2b3c4d-0000-4000-8000-000000000000.jsonl").write_text(json.dumps(typed(TYPED)) + "\n", encoding="utf-8")
        r = self.write(self.handoff, DECISION + "\n", [typed("the hub relayed it")], env_extra={"AFA_LANE": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_off_switch(self):
        r = self.write(self.handoff, OLD + "\n", env_extra={"DECISION_GUARD": "off"})
        self.assertEqual(r.returncode, 0)


class Edits(Base):
    def test_an_edit_that_adds_the_old_line_is_refused(self):
        self.handoff.write_text("## Done\nx\n", encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.handoff), "old_string": "x\n", "new_string": "x\n" + OLD + "\n"})
        self.assertEqual(r.returncode, 2)

    def test_an_edit_elsewhere_in_a_file_with_an_old_claim_passes(self):
        self.handoff.write_text("## Done\n" + OLD + "\nx\n", encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.handoff), "old_string": "x\n", "new_string": "y\n"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_edit_that_keeps_the_old_line_unchanged_passes(self):
        self.handoff.write_text("## Done\n" + OLD + "\n", encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.handoff), "old_string": "## Done\n" + OLD + "\n", "new_string": "## Done\n" + OLD + "\nmore\n"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_edit_that_replaces_the_old_line_with_the_decision_passes(self):
        self.handoff.write_text("## Done\n" + OLD + "\n", encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.handoff), "old_string": OLD, "new_string": DECISION}, [typed(TYPED)])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_multiedit_is_judged_on_every_added_line(self):
        self.handoff.write_text("a\nb\n", encoding="utf-8")
        edits = [{"old_string": "a\n", "new_string": "a2\n"}, {"old_string": "b\n", "new_string": OLD + "\n"}]
        r = self.run_hook("MultiEdit", {"file_path": str(self.handoff), "edits": edits})
        self.assertEqual(r.returncode, 2)


class BashCalls(Base):
    def gh(self, body):
        return "gh issue comment 12 --body '%s'" % body

    def test_a_gh_comment_with_the_old_line_is_refused(self):
        r = self.run_hook("Bash", {"command": self.gh(OLD)}, [CARD_ASKED, CARD_CLICKED])
        self.assertEqual(r.returncode, 2)
        self.assertIn("this command", r.stderr)

    def test_a_gh_comment_with_the_decision_line_passes(self):
        r = self.run_hook("Bash", {"command": self.gh(DECISION)}, [typed(TYPED)])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_gh_api_write_is_watched_and_a_read_is_not(self):
        self.assertEqual(self.run_hook("Bash", {"command": "gh api repos/o/r/issues/1/comments -f body='%s'" % OLD}).returncode, 2)
        self.assertEqual(self.run_hook("Bash", {"command": "gh api repos/o/r/issues/1/comments --jq '.[].body' | grep 'card answer'"}).returncode, 0)

    def test_a_heredoc_into_a_watched_file_is_refused(self):
        cmd = "cat >> %s <<'EOF'\n%s\nEOF" % (self.handoff, OLD)
        self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 2)

    def test_reading_a_watched_file_for_the_old_words_is_fine(self):
        for cmd in ('grep -n "card answer" %s' % self.handoff, 'grep -c "card answer" %s >/dev/null 2>&1' % self.handoff,
                    'python3 decision_quotes.py audit %s' % self.handoff):
            self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 0, cmd)

    def test_an_interpreter_writing_a_watched_file_is_refused(self):
        cmd = "python3 -c \"open('%s','a').write('%s')\"" % (self.handoff, OLD)
        self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 2)

    def test_a_correct_decision_written_through_the_shell_passes(self):
        for cmd in ["echo '%s' >> %s" % (DECISION, self.handoff),
                    "gh issue comment 12 --body '%s' --repo o/r" % DECISION]:
            self.assertEqual(self.run_hook("Bash", {"command": cmd}, [typed(TYPED)]).returncode, 0, cmd)

    def test_a_pronoun_claim_is_refused_in_a_heredoc_to_a_file_but_not_in_a_ui_sentence_of_a_gh_post(self):
        heredoc = "cat >> %s <<'EOF'\nHe chose to keep them.\nEOF" % self.handoff
        self.assertEqual(self.run_hook("Bash", {"command": heredoc}).returncode, 2)
        ui = self.gh("Closes the modal after the user confirmed the dialog.")
        self.assertEqual(self.run_hook("Bash", {"command": ui}).returncode, 0)
        act = self.gh("Merging now: he approved it.")
        self.assertEqual(self.run_hook("Bash", {"command": act}).returncode, 2)

    def test_a_heredoc_into_another_file_is_fine(self):
        self.assertEqual(self.run_hook("Bash", {"command": "cat > /tmp/other.md <<'EOF'\n%s\nEOF" % OLD}).returncode, 0)


class StopSweep(Base):
    def heredoc(self):
        return bash_call("cat >> %s <<'EOF'\n%s\nEOF" % (self.handoff, OLD))

    def test_a_heredoc_write_is_caught_at_stop(self):
        r = self.stop([typed("write the hand-off"), self.heredoc()])
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertEqual(out["decision"], "block")
        self.assertIn("a command you ran this turn", out["reason"])

    def test_the_stop_is_blocked_only_once(self):
        r = self.stop([typed("write the hand-off"), self.heredoc()], stop_hook_active=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_a_clean_turn_stops_quietly(self):
        r = self.stop([typed("hello"), bash_call("ls")])
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_a_command_from_an_earlier_turn_is_not_judged(self):
        r = self.stop([typed("first"), self.heredoc(), typed("second, nothing written")])
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_a_refused_command_is_not_swept_again(self):
        asked = self.heredoc()
        refused = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "b1", "is_error": True, "content": "refused by a hook"}]}}
        r = self.stop([typed("write the hand-off"), asked, refused])
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_a_good_heredoc_stops_quietly(self):
        good = bash_call("cat >> %s <<'EOF'\n%s\nEOF" % (self.handoff, DECISION))
        r = self.stop([typed(TYPED), good])
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class Failures(Base):
    def test_garbage_input_is_allowed(self):
        for raw in ("", "not json", "[1]", "{}"):
            self.assertEqual(self.run_raw(raw).returncode, 0, raw)

    def test_an_unreadable_transcript_makes_the_quote_unprovable_not_a_crash(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "transcript_path": str(self.tmp / "missing.jsonl"),
                   "tool_input": {"file_path": str(self.handoff), "content": DECISION.replace(", session 1a2b3c4d", "") + "\n"}}
        self.assertEqual(self.run_raw(json.dumps(payload)).returncode, 2)

    def test_a_missing_judge_allows_and_logs(self):
        lone = self.tmp / "lone" / "hooks"
        lone.mkdir(parents=True)
        shutil.copy(HOOK, lone / HOOK.name)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": str(self.handoff), "content": OLD}}
        r = self.run_raw(json.dumps(payload), hook=lone / HOOK.name)
        self.assertEqual(r.returncode, 0)
        log = (self.state / "decision-guard.log").read_text(encoding="utf-8")
        self.assertIn("allowed after an error", log)


if __name__ == "__main__":
    unittest.main()

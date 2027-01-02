"""test_hub_handoff_guard.py: tests for hub-handoff-guard.py (workspace ticket 96: a hub hand-off that fails the check is refused)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "hub-handoff-guard.py"
CHECK = Path(__file__).resolve().parents[2] / "scripts" / "handoff_check.py"

GOOD = "## Done\nx\n\n## Waiting\ny\n\n## Lanes\nz\n"
ASKED = GOOD.replace("## Waiting\ny", "## Waiting on Jonathan, in order\n1. Ask: invented?")


class Guard(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hub-handoff-guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        (self.home / ".claude/scripts").mkdir(parents=True)
        (self.home / ".claude/state").mkdir(parents=True)
        shutil.copy(CHECK, self.home / ".claude/scripts/handoff_check.py")
        self.target = self.home / ".claude/state/hub-handoff-2026-11-28-1200.md"

    def run_hook(self, tool, tin, env_extra=None):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        env.update(env_extra or {})
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": tin}),
                              capture_output=True, text=True, env=env, timeout=30)

    def test_good_write_passes(self):
        r = self.run_hook("Write", {"file_path": str(self.target), "content": GOOD})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_over_size_write_is_refused_with_the_checks_words(self):
        r = self.run_hook("Write", {"file_path": str(self.target), "content": GOOD + "x" * 7000})
        self.assertEqual(r.returncode, 2)
        self.assertIn("over the 6144-byte limit", r.stderr)
        self.assertIn("ticket 96", r.stderr)

    def test_lessons_heading_is_refused(self):
        r = self.run_hook("Write", {"file_path": str(self.target), "content": GOOD + "\n## Lessons\nq\n"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("Lessons", r.stderr)

    def test_missing_heading_is_refused(self):
        r = self.run_hook("Write", {"file_path": str(self.target), "content": "## Done\nonly\n"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("missing heading: Waiting, Lanes", r.stderr)

    def test_other_files_pass(self):
        other = self.home / ".claude/state/notes.md"
        r = self.run_hook("Write", {"file_path": str(other), "content": "x" * 9000})
        self.assertEqual(r.returncode, 0)
        lane = self.home / ".claude/state/lanes/a/handoff.md"
        r = self.run_hook("Write", {"file_path": str(lane), "content": "x" * 9000})
        self.assertEqual(r.returncode, 0)

    def test_edit_that_cuts_a_bad_file_down_passes(self):
        self.target.write_text(GOOD + "AAAA" * 3000, encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": "AAAA" * 1000, "new_string": ""})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_edit_that_grows_a_bad_file_is_refused(self):
        self.target.write_text(GOOD + "AAAA" * 3000, encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": "z\n", "new_string": "z more\n"})
        self.assertEqual(r.returncode, 2)

    def test_edit_that_leaves_a_good_file_good_passes(self):
        self.target.write_text(GOOD, encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": "y", "new_string": "yy"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_off_switch_and_faults_allow(self):
        bad = {"file_path": str(self.target), "content": "x" * 9000}
        self.assertEqual(self.run_hook("Write", bad, {"HUB_HANDOFF_GUARD": "off"}).returncode, 0)
        (self.home / ".claude/scripts/handoff_check.py").unlink()
        r = self.run_hook("Write", bad)
        self.assertEqual(r.returncode, 0)
        self.assertIn("allowed after an error", r.stderr)
        r = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True,
                           env={"HOME": str(self.home)}, timeout=30)
        self.assertEqual(r.returncode, 0)

    def run_tool(self, tool, tin, session="s1", env_extra=None):
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", "")}
        env.update(env_extra or {})
        payload = {"tool_name": tool, "tool_input": tin, "session_id": session}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)

    def test_a_gated_hub_starts_no_agent_or_workflow_but_an_emergency_and_the_handoff_still_go(self):
        (self.home / ".claude/state/hub-gate.s1").write_text("1\n")
        for tool in ("Agent", "Task", "Workflow"):
            r = self.run_tool(tool, {"description": "more work"})
            self.assertEqual(r.returncode, 2, tool)
            self.assertIn("the gate is closed", r.stderr)
        self.assertEqual(self.run_tool("Agent", {"description": "EMERGENCY: release at risk"}).returncode, 0)
        self.assertEqual(self.run_tool("Agent", {"description": "more work"}, session="s2").returncode, 0)
        self.assertEqual(self.run_tool("Agent", {"description": "x"}, env_extra={"AFA_LANE": "1"}).returncode, 0)
        self.assertEqual(self.run_tool("Write", {"file_path": str(self.target), "content": GOOD}).returncode, 0)


    # issue 792: a hand-off may not lose the whole question list
    def test_a_write_that_drops_the_question_list_is_refused(self):
        (self.target.parent / "hub-handoff-2026-11-28-1100.md").write_text(ASKED, encoding="utf-8")
        r = self.run_hook("Write", {"file_path": str(self.target), "content": GOOD})
        self.assertEqual(r.returncode, 2)
        self.assertIn("had 1", r.stderr)

    def test_a_shrinking_edit_that_takes_the_last_question_out_is_refused(self):
        self.target.write_text(ASKED, encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": "1. Ask: invented?", "new_string": ""})
        self.assertEqual(r.returncode, 2)
        self.assertIn("this file as it is now had 1", r.stderr)

    def test_marking_a_question_done_may_not_push_a_good_file_over(self):
        question = "2. Ask: " + "an invented question " * 30
        text = ASKED.replace("1. Ask: invented?", "1. Ask: invented?\n" + question) + "x" * 6000 + "\n"
        self.target.write_text(text, encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": question,
                                   "new_string": "2. (Done: " + "an invented answer " * 20 + ")"})
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_adding_a_question_to_an_over_size_file_passes(self):
        self.target.write_text(ASKED + "x" * 7000 + "\n", encoding="utf-8")
        r = self.run_hook("Edit", {"file_path": str(self.target), "old_string": "1. Ask: invented?",
                                   "new_string": "1. Ask: invented?\n2. Ask: also invented?"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_older_live_check_keeps_the_size_limit_on(self):
        (self.home / ".claude/scripts/handoff_check.py").write_text(
            "HUB_MAX_BYTES = 10\ndef problems(text, limit, hub=False):\n"
            "    return (1, ['too big']) if len(text) > limit else (0, [])\n", encoding="utf-8")
        r = self.run_hook("Write", {"file_path": str(self.target), "content": GOOD})
        self.assertEqual(r.returncode, 2, r.stderr)


if __name__ == "__main__":
    unittest.main()

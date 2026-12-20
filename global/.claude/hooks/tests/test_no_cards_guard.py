"""no-cards-guard.py: the hub session (cwd exactly the workspace folder) is refused AskUserQuestion; lanes, worktrees and
other repos are not. Run as its own process: JSON on stdin, exit 2 with the reason on stderr to refuse. Folders are
temporary and made up."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "no-cards-guard.py"
BLAST = "Blast Radius stopped a command before it ran: rm -rf /tmp/x"


def run(payload, hub, env_extra=None):
    env = {k: v for k, v in os.environ.items() if k not in ("AFA_LANE", "NO_CARDS_GUARD", "NO_CARDS_HUB_DIR", "CLAUDE_PROJECT_DIR")}
    env["NO_CARDS_HUB_DIR"] = str(hub)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(HOOK)], input=payload if isinstance(payload, str) else json.dumps(payload),
                          capture_output=True, text=True, env=env)


def ask(cwd, question="Which one should we pick for the shop page today?"):
    return {"tool_name": "AskUserQuestion", "cwd": str(cwd),
            "tool_input": {"questions": [{"question": question, "header": "Pick", "multiSelect": False,
                                          "options": [{"label": "Hold, ask me again", "description": ""},
                                                      {"label": "A", "description": ""}]}]}}


class NoCardsGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hub = Path(self.tmp.name) / "repos"
        (self.hub / ".worktrees" / "app--topic").mkdir(parents=True)
        (self.hub / "app").mkdir()
        lane = Path(self.tmp.name) / "state" / "lanes" / "2026-12-19-demo"
        lane.mkdir(parents=True)
        self.lane = lane

    def tearDown(self):
        self.tmp.cleanup()

    def test_hub_is_refused_with_typed_question_instruction(self):
        r = run(ask(self.hub), self.hub)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Question:", r.stderr)
        self.assertIn("very bottom", r.stderr)

    def test_hub_path_with_trailing_slash_or_symlink_is_still_the_hub(self):
        link = Path(self.tmp.name) / "link"
        link.symlink_to(self.hub)
        self.assertEqual(run(ask(str(self.hub) + "/"), self.hub).returncode, 2)
        self.assertEqual(run(ask(link), self.hub).returncode, 2)

    def test_hub_that_changed_folder_is_still_refused_by_its_project_dir(self):
        sub = ask(self.hub / "app")
        self.assertEqual(run(sub, self.hub, {"CLAUDE_PROJECT_DIR": str(self.hub)}).returncode, 2)
        gone = ask(self.hub)
        del gone["cwd"]
        self.assertEqual(run(gone, self.hub, {"CLAUDE_PROJECT_DIR": str(self.hub)}).returncode, 2)

    def test_a_lane_whose_project_dir_is_its_folder_is_not_affected(self):
        self.assertEqual(run(ask(self.lane), self.hub, {"CLAUDE_PROJECT_DIR": str(self.lane)}).returncode, 0)

    def test_lane_folder_is_not_affected(self):
        self.assertEqual(run(ask(self.lane), self.hub).returncode, 0)

    def test_lane_env_is_not_affected_even_in_the_hub_folder(self):
        self.assertEqual(run(ask(self.hub), self.hub, {"AFA_LANE": "1"}).returncode, 0)

    def test_worktree_is_not_affected(self):
        self.assertEqual(run(ask(self.hub / ".worktrees" / "app--topic"), self.hub).returncode, 0)

    def test_other_repo_is_not_affected(self):
        self.assertEqual(run(ask(self.hub / "app"), self.hub).returncode, 0)

    def test_blast_radius_dialog_passes_in_the_hub(self):
        self.assertEqual(run(ask(self.hub, BLAST), self.hub).returncode, 0)

    def test_other_tools_pass_in_the_hub(self):
        p = {"tool_name": "Bash", "cwd": str(self.hub), "tool_input": {"command": "ls"}}
        self.assertEqual(run(p, self.hub).returncode, 0)

    def test_missing_cwd_and_bad_stdin_allow(self):
        p = ask(self.hub)
        del p["cwd"]
        self.assertEqual(run(p, self.hub).returncode, 0)
        self.assertEqual(run("not json", self.hub).returncode, 0)
        self.assertEqual(run("", self.hub).returncode, 0)

    def test_kill_switch(self):
        self.assertEqual(run(ask(self.hub), self.hub, {"NO_CARDS_GUARD": "off"}).returncode, 0)


if __name__ == "__main__":
    unittest.main()

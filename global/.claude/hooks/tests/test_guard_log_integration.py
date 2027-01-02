import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[1]
WALL = HOOKS.parent / "no-ai-wall" / "no-ai-wall-guard.py"


def load(path):
    spec = importlib.util.spec_from_file_location("guard_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GuardLogIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.copy()
        root = Path(self.tmp.name)
        os.environ.update({
            "GUARD_REFUSALS_LOG": str(root / "state/guard-refusals.jsonl"),
            "AFA_LANE_FOLDER": str(root / "lanes/lane-a"),
            "REDACT_VIEW_REPOS": str(root / "repos"),
            "KNOWN_SECRETS_DIR": str(root / "secrets"),
            "REDACT_VIEW_IGNORE": str(root / "ignore.txt"),
            "NO_AI_REFUSAL_LOG": str(root / "state/no-ai-refusals.log"),
            "DOCKER_FIRST_LOG": str(root / "state/docker-first-guard.log"),
            "SECRET_GUARD_BLOCKS": str(root / "state/secret-guard-blocks.log"),
            "SECRET_GUARD_LOG": str(root / "state/secret-guard.log"),
        })

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        self.tmp.cleanup()

    def rows(self):
        """The rows once the guard's detached writer has had its turn: wait for the first, then a moment for a second that should not be."""
        path = Path(os.environ["GUARD_REFUSALS_LOG"])
        deadline = time.monotonic() + 30
        while not (path.exists() and path.read_text().endswith("\n")) and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_each_refusing_hook_calls_the_shared_logger_once(self):
        payload = {"tool_name": "Bash", "tool_input": {"command": "cat --token synthetic"},
                   "cwd": "/work", "session_id": "session-a"}
        cases = {
            "ask-card-guard.py": "ask-card-guard",
            "bare-reference.py": "bare-reference",
            "docker-first-guard.py": "docker-first-guard",
            "draft-recipient-guard.py": "draft-recipient-guard",
            "draft-time-guard.py": "draft-time-guard",
            "hub-handoff-guard.py": "hub-handoff-guard",
            "identity-leak-guard.py": "identity-leak-guard",
            "lane-handoff-guard.py": "lane-handoff-guard",
            "lane-watch-guard.py": "lane-watch-guard",
            "list-file-guard.py": "list-file-guard",
            "moment-lines.py": "moment-lines",
            "own-review-merge-guard.py": "own-review-merge-guard",
            "report-time-guard.py": "report-time-guard",
            "secret-guard.py": "secret-guard",
            "sound-gate-guard.py": "sound-gate-guard",
        }
        for filename, guard in cases.items():
            with self.subTest(guard=guard):
                module = load(HOOKS / filename)
                module.record_guard_refusal(payload, "test-rule")
                rows = self.rows()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["guard"], guard)
                self.assertEqual(rows[0]["tool"], "Bash")
                self.assertEqual(rows[0]["session_id"], "session-a")
                Path(os.environ["GUARD_REFUSALS_LOG"]).unlink()

        # The wall is not loaded in this process: on import without -I it re-runs itself through os.execv and would replace the test run.
        # The real-refusal test below runs it as a subprocess and checks its row.

    def test_real_wall_and_docker_refusals_keep_their_decisions_and_log_once(self):
        root = Path(self.tmp.name)
        wall_list = root / "no-ai-paths.txt"
        wall_list.write_text("/blocked\n")
        env = dict(os.environ, HOME=str(root), NO_AI_PATHS_FILE=str(wall_list))
        wall_payload = {"tool_name": "Bash", "tool_input": {"command": "cat /blocked/file"},
                        "cwd": str(root), "session_id": "session-wall"}
        result = subprocess.run([sys.executable, "-I", str(WALL)], input=json.dumps(wall_payload),
                                capture_output=True, text=True, env=env, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["guard"], "no-ai-wall")
        self.assertNotIn("command", self.rows()[0])
        self.assertNotIn("cwd", self.rows()[0])

        Path(os.environ["GUARD_REFUSALS_LOG"]).unlink()
        docker = HOOKS / "docker-first-guard.py"
        docker_payload = {"tool_name": "Bash", "tool_input": {"command": "npm run dev"},
                          "cwd": str(root), "session_id": "session-docker"}
        result = subprocess.run([sys.executable, "-I", str(docker)], input=json.dumps(docker_payload),
                                capture_output=True, text=True, env=env, timeout=5)
        self.assertEqual(result.returncode, 2)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["guard"], "docker-first-guard")
        self.assertEqual(rows[0]["command"], "npm run dev")


if __name__ == "__main__":
    unittest.main()

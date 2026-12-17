"""Tests for clip-auto.py: the hub's last one-line fenced command goes to the clipboard when its turn ends; nothing else does."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "clip-auto.py"
FENCE = "`" * 3

# A stand-in for clip_put.sh: it records the one argument it was given; STAND_RC makes it fail.
STAND_IN = """#!/usr/bin/env bash
printf '%s' "$1" > "$HOME/copied.txt"
[ -n "${STAND_RC:-}" ] && { echo "clip_put.sh: copy failed" >&2; exit "$STAND_RC"; }
echo "CLIPBOARD OK ${1:0:40}"
"""


class ClipAutoTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.home = Path(self.temp_dir.name)
        scripts = self.home / ".claude" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "clip_put.sh").write_text(STAND_IN)

    def tearDown(self):
        self.temp_dir.cleanup()

    def transcript(self, reply, started_in="repos"):
        folder = self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.home / started_in))
        folder.mkdir(parents=True, exist_ok=True)
        rows = [
            {"type": "user", "message": {"role": "user", "content": "what do I run"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": reply}]}},
        ]
        path = folder / "t.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return path

    def run_hook(self, reply, started_in="repos", env_extra=None, **payload):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AFA_LANE", "CLIP_AUTO", "STAND_RC"))}
        env["HOME"] = str(self.home)
        env.update(env_extra or {})
        if "transcript_path" not in payload:
            payload["transcript_path"] = str(self.transcript(reply, started_in))
        result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "", "the hook must never block or speak")
        return result

    def copied(self):
        path = self.home / "copied.txt"
        return path.read_text() if path.exists() else None

    def log(self):
        path = self.home / ".claude" / "state" / "clip-auto.log"
        return path.read_text() if path.exists() else ""

    def test_a_one_line_block_is_copied_and_logged(self):
        self.run_hook("Run this:\n\n%s\nmade-up-tool --flag value\n%s\n" % (FENCE, FENCE))
        self.assertEqual(self.copied(), "made-up-tool --flag value")
        self.assertIn("CLIPBOARD OK made-up-tool --flag value", self.log())

    def test_only_the_last_block_is_taken(self):
        self.run_hook("First:\n%s\nfirst-command\n%s\n\nThen:\n%s\nsecond-command\n%s\n" % (FENCE, FENCE, FENCE, FENCE))
        self.assertEqual(self.copied(), "second-command")

    def test_a_language_tag_on_the_fence_is_fine(self):
        self.run_hook("%sbash\nmade-up-tool\n%s\n" % (FENCE, FENCE))
        self.assertEqual(self.copied(), "made-up-tool")

    def test_a_two_line_block_copies_nothing(self):
        self.run_hook("%s\nline-one\nline-two\n%s\n" % (FENCE, FENCE))
        self.assertIsNone(self.copied())
        self.assertEqual(self.log(), "")

    def test_the_last_block_decides_not_an_earlier_one_line_block(self):
        self.run_hook("%s\nearlier-one-liner\n%s\n\n%s\na\nb\n%s\n" % (FENCE, FENCE, FENCE, FENCE))
        self.assertIsNone(self.copied())

    def test_an_empty_block_and_a_reply_with_no_block_copy_nothing(self):
        self.run_hook("%s\n%s\n" % (FENCE, FENCE))
        self.run_hook("no block here, just words and `inline code`")
        self.assertIsNone(self.copied())

    def test_a_block_that_never_closes_copies_nothing(self):
        self.run_hook("%s\nmade-up-tool\n" % FENCE)
        self.assertIsNone(self.copied())

    def test_an_earlier_closed_block_is_not_copied_when_a_later_fence_never_closes(self):
        self.run_hook("%s\nearlier-one-liner\n%s\n\nThen:\n%s\nmade-up-tool\n" % (FENCE, FENCE, FENCE))
        self.assertIsNone(self.copied())

    def test_a_secret_looking_line_copies_nothing(self):
        made_up = (
            "gh" + "p_" + "a1B2c3D4e5" * 4,                      # a GitHub token shape
            "export SERVICE_PASSWORD=" + "hunter2-made-up-value",  # a literal secret assignment
            "curl -H 'Authorization: Bearer " + "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12 + "' https://example.test",  # a JWT
            "-----BEGIN " + "PRIVATE KEY-----",                    # a key header
            "cat ~/.ssh/id_ed25519",                               # a credential path
        )
        for line in made_up:
            with self.subTest(line=line[:20]):
                self.run_hook("%s\n%s\n%s\n" % (FENCE, line, FENCE))
                self.assertIsNone(self.copied())
                self.assertEqual(self.log(), "")

    def test_an_ordinary_command_with_a_flag_named_like_a_secret_word_is_still_copied(self):
        self.run_hook("%s\nmade-up-tool --token-file ./notes.txt\n%s\n" % (FENCE, FENCE))
        self.assertEqual(self.copied(), "made-up-tool --token-file ./notes.txt")

    def test_a_missing_secret_guard_copies_nothing(self):
        # A copy of the hook alone in a folder with no secret-guard.py: the filter cannot be loaded, so it fails closed.
        lone = self.home / "lone"
        lone.mkdir()
        (lone / "clip-auto.py").write_text(HOOK.read_text())
        (lone / "unverified-pending.py").write_text((HOOK.parent / "unverified-pending.py").read_text())
        env = dict(os.environ, HOME=str(self.home))
        env.pop("AFA_LANE", None)
        env.pop("AFA_LANE_UNATTENDED", None)
        payload = {"transcript_path": str(self.transcript("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)))}
        result = subprocess.run([sys.executable, str(lone / "clip-auto.py")], input=json.dumps(payload), env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertIsNone(self.copied())

    def test_a_very_long_transcript_is_read_from_its_tail_only(self):
        path = self.transcript("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE))
        filler = json.dumps({"type": "user", "message": {"role": "user", "content": "x" * 5000}}) + "\n"
        old_block = json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "%s\nold-command\n%s\n" % (FENCE, FENCE)}]}}) + "\n"
        tail = path.read_text()
        path.write_text(old_block + filler * 600 + tail, encoding="utf-8")  # about 3 MB before the last turn
        self.assertGreater(path.stat().st_size, 2 * 1024 * 1024)
        self.run_hook("unused", transcript_path=str(path))
        self.assertEqual(self.copied(), "made-up-tool")

    def test_a_lane_session_copies_nothing(self):
        reply = "%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)
        self.run_hook(reply, env_extra={"AFA_LANE": "1"})
        self.run_hook(reply, env_extra={"AFA_LANE_UNATTENDED": "1"})
        self.assertIsNone(self.copied())

    def test_a_session_not_started_in_repos_copies_nothing(self):
        reply = "%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)
        self.run_hook(reply, started_in="repos/.worktrees/some-lane-worktree")
        self.run_hook(reply, started_in="elsewhere")
        self.assertIsNone(self.copied())

    def test_the_off_switch_and_a_hook_already_continuing_copy_nothing(self):
        reply = "%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)
        self.run_hook(reply, env_extra={"CLIP_AUTO": "off"})
        self.run_hook(reply, stop_hook_active=True)
        self.assertIsNone(self.copied())

    def test_a_failed_copy_is_logged_and_never_blocks(self):
        self.run_hook("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE), env_extra={"STAND_RC": "3"})
        self.assertIn("CLIPBOARD FAILED exit 3", self.log())
        self.assertNotIn("CLIPBOARD OK", self.log())

    def test_a_missing_copy_script_is_logged_and_never_blocks(self):
        (self.home / ".claude" / "scripts" / "clip_put.sh").unlink()
        self.run_hook("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE))
        self.assertIn("CLIPBOARD FAILED", self.log())

    def test_bad_input_never_blocks(self):
        env = dict(os.environ, HOME=str(self.home))
        for stdin in ("", "not json", "[]", json.dumps({"transcript_path": "/nonexistent/t.jsonl"})):
            result = subprocess.run([sys.executable, str(HOOK)], input=stdin, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()

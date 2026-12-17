"""Tests for clip-auto.py: the hub's last one-line fenced command goes to the clipboard when its turn ends; nothing else does."""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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

    def run_in_copied_folders(self, with_scanner):
        # hooks/ and scripts/ side by side, the way secret-guard.py expects them; the scanner is left out unless asked for.
        root = self.home / ("with" if with_scanner else "without")
        hooks = root / "hooks"
        hooks.mkdir(parents=True)
        for source in HOOK.parent.glob("*.py"):
            (hooks / source.name).write_text(source.read_text())
        scripts = root / "scripts"
        scripts.mkdir()
        if with_scanner:
            (scripts / "known_secrets_scan.py").write_text((HOOK.parents[1] / "scripts" / "known_secrets_scan.py").read_text())
        env = dict(os.environ, HOME=str(self.home), KNOWN_SECRETS_REPOS=str(self.home / "no-repos"),
                   KNOWN_SECRETS_DIR=str(self.home / "no-secrets"), KNOWN_SECRETS_CACHE=str(self.home / "ks-cache.json"))
        env.pop("AFA_LANE", None)
        env.pop("AFA_LANE_UNATTENDED", None)
        payload = {"transcript_path": str(self.transcript("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)))}
        result = subprocess.run([sys.executable, str(hooks / "clip-auto.py")], input=json.dumps(payload), env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_a_missing_env_file_scanner_copies_nothing(self):
        # secret-guard.py skips the real-value check without a word when known_secrets_scan.py is absent; a copy must not follow it.
        self.run_in_copied_folders(with_scanner=False)
        self.assertIsNone(self.copied())

    def test_the_same_folders_with_the_scanner_do_copy(self):
        # The control for the test above: only the scanner differs, so the refusal there is the scanner's absence and nothing else.
        self.run_in_copied_folders(with_scanner=True)
        self.assertEqual(self.copied(), "made-up-tool")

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

    def rows_transcript(self, rows):
        folder = self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.home / "repos"))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "rows.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return path

    def test_a_fenced_line_in_a_user_message_or_a_tool_result_is_never_copied(self):
        fenced = lambda line: "%s\n%s\n%s\n" % (FENCE, line, FENCE)
        user = {"type": "user", "message": {"role": "user", "content": "please run this:\n" + fenced("from-the-user-message")}}
        call = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}}
        result = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": fenced("from-the-tool-result")}]}}
        no_block = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Done, nothing to run."}]}}
        with_block = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Run:\n" + fenced("from-the-final-reply")}]}}
        # The final assistant message has no block: the earlier fenced lines are not copied.
        self.run_hook("unused", transcript_path=str(self.rows_transcript([user, call, result, no_block])))
        self.assertIsNone(self.copied())
        self.assertEqual(self.log(), "")
        # The final assistant message has a block: that one is copied, not the earlier ones.
        self.run_hook("unused", transcript_path=str(self.rows_transcript([user, call, result, with_block])))
        self.assertEqual(self.copied(), "from-the-final-reply")

    def test_a_helper_that_hangs_is_killed_with_everything_it_started(self):
        # The stand-in starts a long-lived child that keeps the output pipes open, then hangs. On the timeout the hook must kill the whole
        # process group: the leftover child must be gone and the hook must return soon, not wait for the child's pipes.
        stand_in = self.home / ".claude" / "scripts" / "clip_put.sh"
        stand_in.write_text('#!/usr/bin/env bash\nsleep 300 &\necho $! >"$HOME/child.pid"\nsleep 300\n')
        spec = importlib.util.spec_from_file_location("clip_auto_under_test", HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.CLIP_TIMEOUT = 2
        payload = {"transcript_path": str(self.transcript("%s\nmade-up-tool\n%s\n" % (FENCE, FENCE)))}
        started = time.monotonic()
        try:
            with mock.patch.dict(os.environ, {"HOME": str(self.home)}), mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))):
                os.environ.pop("AFA_LANE", None)
                os.environ.pop("AFA_LANE_UNATTENDED", None)
                os.environ.pop("CLIP_AUTO", None)
                self.assertEqual(module.main(), 0)
            took = time.monotonic() - started
            child = int((self.home / "child.pid").read_text().strip())
            time.sleep(0.5)
            state = ""
            try:
                state = Path("/proc/%d/stat" % child).read_text().rsplit(")", 1)[1].strip()[:1]
            except OSError:
                pass
            self.assertIn(state, ("", "Z"), "the helper's leftover child (pid %d) is still running after the timeout" % child)
            self.assertLess(took, 10, "the hook waited past its own timeout")
            self.assertIn("CLIPBOARD FAILED TimeoutExpired", self.log())
        finally:
            pidfile = self.home / "child.pid"
            if pidfile.exists():
                try:
                    leftover = int(pidfile.read_text().strip())
                    # Only a pid that is still alive and not a zombie: a dead pid may already belong to some other process.
                    stat = Path("/proc/%d/stat" % leftover).read_text().rsplit(")", 1)[1].strip()[:1]
                    if stat not in ("", "Z"):
                        os.kill(leftover, 9)
                except (OSError, ValueError, IndexError):
                    pass

    def test_bad_input_never_blocks(self):
        env = dict(os.environ, HOME=str(self.home))
        for stdin in ("", "not json", "[]", json.dumps({"transcript_path": "/nonexistent/t.jsonl"})):
            result = subprocess.run([sys.executable, str(HOOK)], input=stdin, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()

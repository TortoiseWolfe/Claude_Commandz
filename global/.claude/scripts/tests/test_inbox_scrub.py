"""Chat and mail text quoted into a hub-inbox line is masked first (workspace issue 152, 14 Dec 2026).

A co-op member posted a send-only Resend key in Talk; the poller quoted the message into a "Client talk:" line and the hub's context read it.
Every value here is invented, and built from pieces at run time so no whole token sits in the source. The scrubber reads this machine's
real secret values at run time, so each run points it at empty folders. Nothing here touches the live ~/.claude/state."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import secret_scrubber as ss  # noqa: E402

REC = str(SCRIPTS / "muse_poll_record.sh")

# Invented values in the shapes the scrubber knows, put together from pieces.
RESEND = "re_" + "Qx7Zk2Lm" + "_" + "Pq9Rt4Vw8Yb3Nc6Hd1Sf5Jg0"
OTHERS = {
    "github": "ghp_" + "Ab1" * 12,
    "aws": "AKIA" + "QWERTY12345ZXCVB",
    "stripe": "sk_live_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
    "slack": "xoxb-" + "1234567890" + "-" + "abcdefghij",
    "supabase": "sbp_" + "0123456789abcdef0123",
    "jwt": "eyJ" + "hbGciOiJI" + "." + "eyJzdWIiOiIx" + "." + "c2lnbmF0dXJl",
}


def scrubber_env(root):
    for name in ("repos", "secrets", "cache"):
        (Path(root) / name).mkdir(exist_ok=True)
    return {"KNOWN_SECRETS_REPOS": str(Path(root) / "repos"), "KNOWN_SECRETS_DIR": str(Path(root) / "secrets"),
            "KNOWN_SECRETS_CACHE": str(Path(root) / "cache" / "known.json")}


class Shapes(unittest.TestCase):
    def setUp(self):
        self.env = scrubber_env(fresh_dir(self))
        # Put the old values back afterwards: test_secret_guard.py and others read KNOWN_SECRETS_DIR from the process
        # environment, and this folder is gone once the test ends (CI run 49360622921: three of them failed on it).
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_bare_resend_key_in_prose_is_masked(self):
        out, n = ss.scrub_text("Greg: here is the new key " + RESEND + " use it for mail", tier=2, needles=[])
        self.assertNotIn(RESEND[:10], out)
        self.assertIn("<redacted:resend-key>", out)
        self.assertEqual(n, 1)

    def test_a_resend_key_in_an_env_line_is_masked_at_both_tiers(self):
        for tier in (1, 2):
            out, _ = ss.scrub_text("AUTHENTIK_EMAIL__PASSWORD=" + RESEND, tier=tier, needles=[])
            self.assertNotIn(RESEND[:10], out)

    def test_every_other_shape_it_knows_is_still_masked(self):
        for name, value in OTHERS.items():
            out, n = ss.scrub_text("chat said: " + value + " thanks", tier=2, needles=[])
            self.assertNotIn(value[:12], out, name)
            self.assertGreaterEqual(n, 1, name)

    def test_code_names_and_short_words_that_start_with_re_stay_readable(self):
        for text in ("re_import_module_for_tests passed", "the pre_" + "a1" * 12 + " step", "re_" + "a1", "ran re_run_all_suites twice"):
            out, n = ss.scrub_text(text, tier=2, needles=[])
            self.assertEqual((out, n), (text, 0))


class RecordScript(unittest.TestCase):
    def setUp(self):
        self.root = Path(fresh_dir(self))
        self.state = self.root / "state"
        self.state.mkdir()
        self.board = self.state / "hub-inbox.md"
        self.env = dict(os.environ, MUSE_STATE=str(self.state), HOME=str(self.root), **scrubber_env(self.root))
        self.env.pop("HUB_INBOX", None)
        self.env.pop("MUSE_INBOX", None)

    def record(self, *args, **extra):
        return subprocess.run(["bash", REC, *args], capture_output=True, text=True, timeout=60, env=dict(self.env, **extra))

    def written(self):
        return self.board.read_text() if self.board.exists() else ""

    def test_client_talk_masks_a_resend_key_before_the_line_is_stored(self):
        r = self.record("client-talk", "Synthetic co-op", "TAG greg, Ops: \"new Authentik key " + RESEND + " ok\"", "talk:room_x:2882")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.written()
        self.assertIn("Client talk: Synthetic co-op", text)
        self.assertIn("<redacted:resend-key>", text)
        self.assertNotIn(RESEND[:10], text)
        self.assertNotIn(RESEND[-10:], text)

    def test_a_key_that_would_straddle_the_300_character_cut_is_masked_first(self):
        detail = "x" * 285 + " " + RESEND + " tail"
        r = self.record("client-talk", "Synthetic co-op", detail, "talk:room_x:2883")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("re_Qx7", self.written())

    def test_client_talk_masks_every_other_shape_too(self):
        for n, (name, value) in enumerate(OTHERS.items()):
            r = self.record("client-talk", "Synthetic co-op", "pasted " + value + " here", "talk:room_x:30%02d" % n)
            self.assertEqual(r.returncode, 0, name + r.stderr)
        text = self.written()
        for name, value in OTHERS.items():
            self.assertNotIn(value[:12], text, name)

    def test_client_talk_masks_a_named_field_value_in_prose(self):
        value = "Zq81" + "xYtrW04" + "mmNb9"
        r = self.record("client-talk", "Synthetic co-op", "login is " + "api_" + "key" + ": " + value + " for now", "talk:room_x:2890")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(value, self.written())

    def test_the_generic_inbox_command_masks_client_and_other_lines(self):
        for n, prefix in enumerate(("Client mail: Synthetic co-op | Greg wrote ", "Client alert: Synthetic co-op | log has ", "Job: found ")):
            r = self.record("inbox", prefix + RESEND + " | note-id-%03d" % n)
            self.assertEqual(r.returncode, 0, r.stderr)
        text = self.written()
        self.assertNotIn(RESEND[:10], text)
        self.assertEqual(text.count("<redacted:resend-key>"), 3)

    def test_the_hub_self_line_command_masks_too(self):
        r = self.record("inbox-self", "Hub: note " + RESEND)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(RESEND[:10], self.written())

    def test_an_ordinary_line_is_stored_unchanged(self):
        line = "Waiting on Greg: reply on re_import_module_for_tests naming | r-1234567890"
        r = self.record("inbox", line)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(line, self.written())

    def test_a_missing_scrubber_writes_nothing_and_fails_the_call(self):
        gone = str(self.root / "no-such-scrubber.py")
        for args in (("client-talk", "Synthetic co-op", "key " + RESEND, "talk:room_x:2891"),
                     ("inbox", "Client talk: Synthetic co-op | key " + RESEND + " | talk:room_x:2892"),
                     ("client-mail", "Client mail", "Synthetic co-op", "0123456789abcdef")):
            r = self.record(*args, SECRET_SCRUBBER=gone)
            self.assertNotEqual(r.returncode, 0, args[0])
            self.assertIn("nothing was written", r.stderr)
        self.assertEqual(self.written(), "")

    def test_a_crashing_scrubber_stores_only_the_withheld_notice(self):
        r = self.record("client-talk", "Synthetic co-op", "key " + RESEND, "talk:room_x:2893", SECRET_SCRUBBER_FAIL="1")
        text = self.written()
        self.assertNotIn(RESEND[:10], text)
        self.assertNotIn(RESEND[:10], r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()

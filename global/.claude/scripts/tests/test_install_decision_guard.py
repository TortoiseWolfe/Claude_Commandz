"""Tests for install_decision_guard.py: a made-up ~/.claude in a temporary folder, the repo's real hook, judge and card guard."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SOURCE = os.path.dirname(SCRIPTS)
sys.path.insert(0, SCRIPTS)
import install_decision_guard as inst  # noqa: E402


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = inst.main(list(argv))
    return code, out.getvalue()


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dqg-test-")
        self.home = os.path.join(self.tmp, ".claude")
        for sub in ("scripts", "hooks", "state"):
            os.makedirs(os.path.join(self.home, sub))
        self.settings = os.path.join(self.home, "settings.json")
        self.other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other", "timeout": 5}]}
        self.card_pre = {"matcher": "AskUserQuestion", "hooks": [{"type": "command", "command": inst.CARD_CMD, "timeout": 5}]}
        with open(self.settings, "w") as f:
            json.dump({"hooks": {"PreToolUse": [self.other, self.card_pre]}, "model": "x"}, f, indent=2)
        # the live card guard before this change: the repo's copy without the PostToolUse branch is stood in for by a stub
        with open(os.path.join(self.home, "hooks", inst.CARD), "w") as f:
            f.write("import sys\nsys.exit(0)\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self):
        with open(self.settings) as f:
            return json.load(f)

    def path(self, folder, name):
        return os.path.join(self.home, folder, name)

    def test_dry_run_changes_nothing(self):
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", SOURCE, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("DRY-RUN", out)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(self.path("hooks", inst.GUARD)))

    def test_install_copies_three_files_adds_three_entries_and_proves_it(self):
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out.splitlines()[-1])
        for folder, name, _ in inst.FILES:
            self.assertEqual(open(self.path(folder, name), "rb").read(), open(os.path.join(SOURCE, folder, name), "rb").read(), name)
        self.assertTrue(os.access(self.path("hooks", inst.GUARD), os.X_OK))
        hooks = self.load()["hooks"]
        self.assertEqual(hooks["PreToolUse"][:2], [self.other, self.card_pre])
        self.assertEqual(hooks["PreToolUse"][2]["matcher"], "Write|Edit|MultiEdit|Bash")
        self.assertEqual(hooks["Stop"], [{"hooks": [{"type": "command", "command": inst.GUARD_CMD, "timeout": 10}]}])
        self.assertEqual(hooks["PostToolUse"][0]["matcher"], "AskUserQuestion")
        self.assertEqual(self.load()["model"], "x")

    def test_second_run_adds_nothing(self):
        run("--home", self.home, "--source", SOURCE)
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0)
        self.assertIn("already registered", out)
        self.assertIn("nothing needed changing", out)
        hooks = self.load()["hooks"]
        self.assertEqual((len(hooks["PreToolUse"]), len(hooks["Stop"]), len(hooks["PostToolUse"])), (3, 1, 1))

    def test_files_only_leaves_settings_alone_and_still_proves_the_files(self):
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", SOURCE, "--files-only")
        self.assertEqual(code, 0, out)
        self.assertIn("left alone", out)
        self.assertIn("files installed", out.splitlines()[-1])
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertTrue(os.path.exists(self.path("scripts", inst.JUDGE)))

    def test_uninstall_is_the_off_switch(self):
        run("--home", self.home, "--source", SOURCE)
        code, out = run("--home", self.home, "--uninstall")
        self.assertEqual(code, 0, out)
        hooks = self.load()["hooks"]
        self.assertEqual(hooks["PreToolUse"], [self.other, self.card_pre])
        self.assertEqual(hooks["Stop"], [])
        self.assertEqual(hooks["PostToolUse"], [])
        self.assertFalse(os.path.exists(self.path("hooks", inst.GUARD)))
        self.assertFalse(os.path.exists(self.path("scripts", inst.JUDGE)))
        self.assertTrue(os.path.exists(self.path("hooks", inst.CARD)))

    def test_undo_script_puts_everything_back(self):
        before = open(self.settings, "rb").read()
        old_card = open(self.path("hooks", inst.CARD), "rb").read()
        _, out = run("--home", self.home, "--source", SOURCE)
        folder = out.rsplit("(backup ", 1)[1].rstrip(")\n")
        subprocess.run(["sh", os.path.join(folder, "undo.sh")], check=True)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertEqual(open(self.path("hooks", inst.CARD), "rb").read(), old_card)
        self.assertFalse(os.path.exists(self.path("hooks", inst.GUARD)))
        self.assertFalse(os.path.exists(self.path("scripts", inst.JUDGE)))

    def test_settings_that_is_not_json_is_left_alone(self):
        with open(self.settings, "w") as f:
            f.write("{not json")
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 2)
        self.assertIn("FAIL", out)
        self.assertEqual(open(self.settings).read(), "{not json")
        self.assertFalse(os.path.exists(self.path("hooks", inst.GUARD)))

    def test_placeholder_text_in_a_source_stops_the_run(self):
        src = os.path.join(self.tmp, "src")
        for folder, name, _ in inst.FILES:
            os.makedirs(os.path.join(src, folder), exist_ok=True)
            shutil.copy(os.path.join(SOURCE, folder, name), os.path.join(src, folder, name))
        with open(os.path.join(src, "hooks", inst.GUARD), "a") as f:
            f.write("# contact: someone@example.com\n")
        code, out = run("--home", self.home, "--source", src)
        self.assertEqual(code, 2)
        self.assertIn("placeholder", out)
        self.assertFalse(os.path.exists(self.path("scripts", inst.JUDGE)))

    def test_a_guard_that_allows_everything_is_rolled_back(self):
        src = os.path.join(self.tmp, "src")
        for folder, name, _ in inst.FILES:
            os.makedirs(os.path.join(src, folder), exist_ok=True)
            shutil.copy(os.path.join(SOURCE, folder, name), os.path.join(src, folder, name))
        with open(os.path.join(src, "hooks", inst.GUARD), "w") as f:
            f.write("import sys\nsys.exit(0)\n")  # allows everything, so the smoke test's refusal never comes
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", src)
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(self.path("hooks", inst.GUARD)))
        self.assertFalse(os.path.exists(self.path("scripts", inst.JUDGE)))


if __name__ == "__main__":
    unittest.main()

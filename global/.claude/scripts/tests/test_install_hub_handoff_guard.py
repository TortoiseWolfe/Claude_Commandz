"""Tests for install_hub_handoff_guard.py: a made-up ~/.claude in a temporary folder, the repo's real hook and check."""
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
import install_hub_handoff_guard as inst  # noqa: E402


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = inst.main(list(argv))
    return code, out.getvalue()


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hhg-test-")
        self.home = os.path.join(self.tmp, ".claude")
        os.makedirs(os.path.join(self.home, "scripts"))
        os.makedirs(os.path.join(self.home, "hooks"))
        os.makedirs(os.path.join(self.home, "state"))
        shutil.copy(os.path.join(SCRIPTS, "handoff_check.py"), os.path.join(self.home, "scripts", "handoff_check.py"))
        self.settings = os.path.join(self.home, "settings.json")
        self.other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other", "timeout": 5}]}
        with open(self.settings, "w") as f:
            json.dump({"hooks": {"PreToolUse": [self.other], **self.gate_hooks()}, "model": "x"}, f, indent=2)

    def gate_hooks(self):
        """The two hooks the installer only copies; a set-up ~/.claude already runs them."""
        return {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/context-warn.py"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/hooks/lane-watch-guard.py"}]}]}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self):
        with open(self.settings) as f:
            return json.load(f)

    def test_unregistered_gate_hooks_stop_the_run_before_any_change(self):
        with open(self.settings, "w") as f:
            json.dump({"hooks": {"PreToolUse": [self.other]}}, f)
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertNotEqual(code, 0)
        self.assertIn("context-warn.py", out)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", "hub-handoff-guard.py")))

    def test_dry_run_changes_nothing(self):
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", SOURCE, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("DRY-RUN", out)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", inst.HOOK_NAME)))

    def test_install_copies_file_adds_one_entry_and_proves_it(self):
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out.splitlines()[-1])
        self.assertTrue(os.access(os.path.join(self.home, "hooks", inst.HOOK_NAME), os.X_OK))
        groups = self.load()["hooks"]["PreToolUse"]
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], self.other)
        self.assertEqual(groups[1]["matcher"], "Write|Edit|MultiEdit|Agent|Task|Workflow")
        self.assertEqual(self.load()["model"], "x")
        for rel, _mode in inst.FILES:
            with open(os.path.join(SOURCE, rel), "rb") as want, open(os.path.join(self.home, rel), "rb") as got:
                self.assertEqual(got.read(), want.read(), rel)

    def test_an_older_write_only_entry_is_widened_not_doubled(self):
        with open(self.settings, "w") as f:
            older = {"matcher": "Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": inst.COMMAND, "timeout": 10}]}
            json.dump({"hooks": {"PreToolUse": [self.other, older], **self.gate_hooks()}}, f, indent=2)
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.load()["hooks"]["PreToolUse"], [self.other, inst.ENTRY])

    def test_second_run_adds_nothing(self):
        run("--home", self.home, "--source", SOURCE)
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0)
        self.assertIn("already registered", out)
        self.assertEqual(len(self.load()["hooks"]["PreToolUse"]), 2)

    def test_uninstall_is_the_off_switch(self):
        run("--home", self.home, "--source", SOURCE)
        code, out = run("--home", self.home, "--uninstall")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.load()["hooks"]["PreToolUse"], [self.other])
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", inst.HOOK_NAME)))

    def test_undo_script_keeps_the_mode_of_the_files_it_puts_back(self):
        live = os.path.join(self.home, "scripts", "lane.sh")
        with open(live, "w") as f:
            f.write("old\n")
        os.chmod(live, 0o755)
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 0, out)
        backups = os.path.join(self.home, "state", "hub-handoff-guard-backups")
        subprocess.run(["sh", os.path.join(backups, os.listdir(backups)[0], "undo.sh")], check=True)
        with open(live) as f:
            self.assertEqual(f.read(), "old\n")
        self.assertTrue(os.access(live, os.X_OK))

    def test_undo_script_puts_back_the_old_settings(self):
        before = open(self.settings, "rb").read()
        _, out = run("--home", self.home, "--source", SOURCE)
        undo = out.rsplit("; undo: sh ", 1)[1].rstrip(")\n")   # the command the run prints for the person
        subprocess.run(["sh", undo], check=True)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", inst.HOOK_NAME)))

    def test_settings_that_is_not_json_is_left_alone(self):
        with open(self.settings, "w") as f:
            f.write("{not json")
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 2)
        self.assertIn("FAIL", out)
        self.assertEqual(open(self.settings).read(), "{not json")
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", inst.HOOK_NAME)))

    def test_an_old_check_without_the_hub_mode_stops_the_run(self):
        with open(os.path.join(self.home, "scripts", "handoff_check.py"), "w") as f:
            f.write("def problems(text, limit):\n    return 0, []\n")
        code, out = run("--home", self.home, "--source", SOURCE)
        self.assertEqual(code, 2)
        self.assertIn("no hub check", out)
        self.assertEqual(len(self.load()["hooks"]["PreToolUse"]), 1)

    def test_placeholder_text_in_the_source_stops_the_run(self):
        src = os.path.join(self.tmp, "src")
        os.makedirs(os.path.join(src, "hooks"))
        with open(os.path.join(src, "hooks", inst.HOOK_NAME), "w") as f:
            f.write("# contact: someone@example.com\n")
        code, out = run("--home", self.home, "--source", src)
        self.assertEqual(code, 2)
        self.assertIn("placeholder", out)

    def test_a_broken_hook_is_rolled_back(self):
        src = os.path.join(self.tmp, "src")
        for rel, _mode in inst.FILES:   # the other files are the real ones; only the new hook is broken
            os.makedirs(os.path.dirname(os.path.join(src, rel)), exist_ok=True)
            shutil.copy(os.path.join(SOURCE, rel), os.path.join(src, rel))
        with open(os.path.join(src, "hooks", inst.HOOK_NAME), "w") as f:
            f.write("import sys\nsys.exit(0)\n")  # allows everything, so the smoke test's refusal never comes
        before = open(self.settings, "rb").read()
        code, out = run("--home", self.home, "--source", src)
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", inst.HOOK_NAME)))


if __name__ == "__main__":
    unittest.main()

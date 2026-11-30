"""Tests for install_sound_gate_guard.py: a temporary ~/.claude and the real merged files; nothing live is touched."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import install_sound_gate_guard as sgg  # noqa: E402

SOURCE = os.path.abspath(os.path.join(HERE, "..", ".."))  # this checkout's global/.claude
OTHER = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 -I ~/.claude/hooks/other.py", "timeout": 5}]}


def run(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = sgg.main(list(argv))
    return code, out.getvalue()


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sgg-test-")
        self.home = os.path.join(self.tmp, "claude")
        os.makedirs(self.home)
        self.settings = os.path.join(self.home, "settings.json")
        with open(self.settings, "w") as f:
            json.dump({"hooks": {"PreToolUse": [OTHER]}, "model": "x"}, f, indent=2)
            f.write("\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def settings_json(self):
        with open(self.settings) as f:
            return json.load(f)

    def args(self, *more):
        return ["--home", self.home, "--source", SOURCE, *more]

    def test_install_copies_the_three_files_adds_one_entry_and_passes_the_smoke(self):
        code, text = run(*self.args())
        self.assertEqual(code, 0, text)
        self.assertIn("PASS", text.strip().splitlines()[-1])
        for folder, name in sgg.FILES:
            with open(os.path.join(SOURCE, folder, name), "rb") as a, open(os.path.join(self.home, folder, name), "rb") as b:
                self.assertEqual(a.read(), b.read())
            digest = hashlib.sha256(open(os.path.join(SOURCE, folder, name), "rb").read()).hexdigest()
            self.assertIn(f"sha256 {digest}  {name}", text)
        groups = self.settings_json()["hooks"]["PreToolUse"]
        self.assertEqual(groups[0], OTHER)
        self.assertEqual(groups[1], sgg.ENTRY)
        self.assertEqual(self.settings_json()["model"], "x")

    def test_a_second_run_changes_nothing(self):
        run(*self.args())
        before = open(self.settings, "rb").read()
        code, text = run(*self.args())
        self.assertEqual(code, 0, text)
        self.assertIn("nothing needed changing", text)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertEqual(len(self.settings_json()["hooks"]["PreToolUse"]), 2)

    def test_a_changed_live_hook_is_replaced_and_backed_up(self):
        run(*self.args())
        hook = os.path.join(self.home, "hooks", sgg.HOOK_NAME)
        with open(hook, "w") as f:
            f.write("# older\n")
        code, text = run(*self.args())
        self.assertEqual(code, 0, text)
        self.assertEqual(open(hook, "rb").read(), open(os.path.join(SOURCE, "hooks", sgg.HOOK_NAME), "rb").read())
        backups = os.listdir(os.path.join(self.home, "state", "sound-gate-guard-backups"))
        self.assertTrue(backups)
        undo = os.path.join(self.home, "state", "sound-gate-guard-backups", sorted(backups)[-1], "undo.sh")
        self.assertTrue(os.path.exists(undo))

    def test_settings_and_backups_keep_private_modes(self):
        os.chmod(self.settings, 0o600)
        code, text = run(*self.args())
        self.assertEqual(code, 0, text)
        self.assertEqual(os.stat(self.settings).st_mode & 0o777, 0o600)
        root = os.path.join(self.home, "state", "sound-gate-guard-backups")
        folder = os.path.join(root, sorted(os.listdir(root))[-1])
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
        copies = [n for n in os.listdir(folder) if n != "undo.sh"]
        self.assertTrue(copies)
        for name in copies:
            self.assertEqual(os.stat(os.path.join(folder, name)).st_mode & 0o777, 0o600, name)
        self.assertEqual([n for n in os.listdir(self.home) if n.startswith(".sgg-")], [])

    def test_dry_run_changes_nothing(self):
        before = open(self.settings, "rb").read()
        code, text = run(*self.args("--dry-run"))
        self.assertEqual(code, 0)
        self.assertIn("DRY-RUN", text)
        self.assertEqual(open(self.settings, "rb").read(), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks")))

    def test_settings_that_is_not_json_is_left_alone(self):
        with open(self.settings, "w") as f:
            f.write("{nope")
        code, text = run(*self.args())
        self.assertEqual(code, 2)
        self.assertIn("FAIL", text)
        self.assertEqual(open(self.settings).read(), "{nope")
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", sgg.HOOK_NAME)))

    def test_a_missing_settings_file_stops_before_any_copy(self):
        os.remove(self.settings)
        code, text = run(*self.args())
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(self.home, "scripts")))

    def test_a_failed_smoke_puts_every_file_back(self):
        src = os.path.join(self.tmp, "src")
        for folder, name in sgg.FILES:
            os.makedirs(os.path.join(src, folder), exist_ok=True)
            shutil.copy(os.path.join(SOURCE, folder, name), os.path.join(src, folder, name))
        with open(os.path.join(src, "hooks", sgg.HOOK_NAME), "w") as f:
            f.write("import sys\nsys.exit(0)\n")  # allows everything, so the refusal check fails
        before = open(self.settings, "rb").read()
        code, text = run("--home", self.home, "--source", src)
        self.assertEqual(code, 1, text)
        self.assertIn("FAIL", text)
        self.assertEqual(open(self.settings, "rb").read(), before)
        for folder, name in sgg.FILES:
            self.assertFalse(os.path.exists(os.path.join(self.home, folder, name)), name)

    def test_placeholder_text_in_a_source_file_is_refused(self):
        src = os.path.join(self.tmp, "src")
        for folder, name in sgg.FILES:
            os.makedirs(os.path.join(src, folder), exist_ok=True)
            shutil.copy(os.path.join(SOURCE, folder, name), os.path.join(src, folder, name))
        with open(os.path.join(src, "scripts", "sound_yes.py"), "a") as f:
            f.write("# a@example.com\n")
        code, text = run("--home", self.home, "--source", src)
        self.assertEqual(code, 2)
        self.assertIn("placeholder", text)

    def test_uninstall_removes_the_entry_first_and_keeps_the_others(self):
        run(*self.args())
        code, text = run(*self.args("--uninstall"))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.settings_json()["hooks"]["PreToolUse"], [OTHER])
        self.assertFalse(os.path.exists(os.path.join(self.home, "hooks", sgg.HOOK_NAME)))
        self.assertTrue(os.path.exists(os.path.join(self.home, "scripts", "sound_yes.py")))


if __name__ == "__main__":
    unittest.main()

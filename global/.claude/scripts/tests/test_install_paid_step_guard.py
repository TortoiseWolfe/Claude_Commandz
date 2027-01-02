"""install_paid_step_guard.py against a temporary ~/.claude: nothing live is read or written."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
INSTALLER = SCRIPTS / "install_paid_step_guard.py"
PARSER = SCRIPTS.parent / "hooks" / "docker-first-guard.py"


class Install(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / ".claude"
        (self.home / "hooks").mkdir(parents=True)
        self.settings = self.home / "settings.json"
        self.settings.write_text('{\n  "theme": "dark"\n}\n')
        self.hook = self.home / "hooks" / "paid-step-guard.py"

    def run_installer(self, *args):
        return subprocess.run([sys.executable, str(INSTALLER), "--home", str(self.home), *args],
                              capture_output=True, text=True, timeout=120)

    def entries(self):
        return json.loads(self.settings.read_text()).get("hooks", {}).get("PreToolUse", [])

    def test_refuses_to_start_without_the_parser(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertFalse(self.hook.exists())
        self.assertEqual(self.entries(), [])

    def test_installs_once_and_switches_off(self):
        shutil.copy(PARSER, self.home / "hooks")
        for _ in range(2):
            result = self.run_installer()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.hook.exists())
        self.assertEqual([e["matcher"] for e in self.entries()], ["Bash|PowerShell"])
        result = self.run_installer("--uninstall")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.hook.exists())
        self.assertEqual(self.entries(), [])
        self.assertEqual(json.loads(self.settings.read_text())["theme"], "dark")

    def test_dry_run_changes_nothing(self):
        shutil.copy(PARSER, self.home / "hooks")
        before = self.settings.read_text()
        self.assertEqual(self.run_installer("--dry-run").returncode, 0)
        self.assertFalse(self.hook.exists())
        self.assertEqual(self.settings.read_text(), before)


if __name__ == "__main__":
    unittest.main()

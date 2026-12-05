import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "install_secret_guard_g.py"
spec = importlib.util.spec_from_file_location("install_secret_guard_g", SCRIPT)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "source"
        self.home = Path(self.tmp.name) / "home" / ".claude"
        for folder, name in installer.FILES:
            path = self.root / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{folder}/{name}\n")
        self.home.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_does_not_create_destinations_or_backup(self):
        result = installer.install(str(self.home), str(self.root), True)
        self.assertIn("CHECK PASS", result)
        self.assertFalse((self.home / "hooks").exists())
        self.assertFalse((self.home / "scripts").exists())
        self.assertFalse((self.home / "state").exists())

    def test_placeholder_is_reported_by_key_before_any_copy(self):
        path = self.root / "hooks" / "secret_resolve.py"
        path.write_text("TOKEN = '<redacted:MAIL_TOKEN>'\n")
        with self.assertRaises(installer.Stop) as caught:
            installer.install(str(self.home), str(self.root), False)
        self.assertIn("MAIL_TOKEN", str(caught.exception))
        self.assertFalse((self.home / "hooks").exists())

    def test_install_writes_backups_and_undo_script(self):
        (self.home / "hooks").mkdir()
        (self.home / "hooks" / "secret_resolve.py").write_text("old\n")
        original_prove = installer.prove
        installer.prove = lambda _home: None
        try:
            result = installer.install(str(self.home), str(self.root), False)
        finally:
            installer.prove = original_prove
        self.assertIn("PASS", result)
        backup = next((self.home / "state" / "secret-guard-g-backups").iterdir())
        self.assertTrue((backup / "undo.sh").is_file())
        self.assertEqual((self.home / "hooks" / "secret_resolve.py").read_text(), "hooks/secret_resolve.py\n")

    def test_failed_proof_rolls_back_every_destination(self):
        originals = {}
        for folder, name in installer.FILES:
            dest = self.home / folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(f"old {name}\n")
            originals[dest] = dest.read_bytes()
        original_prove = installer.prove
        installer.prove = lambda _home: "synthetic proof failure"
        try:
            with self.assertRaises(installer.Stop) as caught:
                installer.install(str(self.home), str(self.root), False)
        finally:
            installer.prove = original_prove
        self.assertIn("rolled back", str(caught.exception))
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)

    def test_proof_checks_the_installed_hook_with_fake_home(self):
        source_root = SCRIPT.parents[1]
        for folder, name in installer.FILES:
            dest = self.home / folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_root / folder / name, dest)
        self.assertIsNone(installer.prove(str(self.home)))


if __name__ == "__main__":
    unittest.main()

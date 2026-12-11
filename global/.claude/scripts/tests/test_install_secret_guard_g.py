import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        for name in ("require_origin_main", "corpus_gate"):
            patcher = mock.patch.object(installer, name, lambda root: None)
            patcher.start()
            self.addCleanup(patcher.stop)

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

    def test_the_proof_tells_the_new_hook_from_the_old_one(self):
        # An old hook refused a loop with a case after a command substitution (issue 517); the probe set includes that loop, so a hook that refuses it fails the proof.
        hook = self.home / "hooks" / "secret-guard.py"
        hook.parent.mkdir(parents=True, exist_ok=True)
        # a fake hook that behaves like the old one: it refuses only a command with a case in it
        hook.write_text("import json, sys\n"
                        "cmd = json.load(sys.stdin)['tool_input']['command']\n"
                        "if 'token.json' in cmd or ' case ' in cmd:\n"
                        "    sys.stderr.write('secret-guard: rule G, this would read or copy the mail token')\n"
                        "    sys.exit(2)\n")
        failure = installer.prove(str(self.home))
        self.assertIsNotNone(failure)
        self.assertIn("expected exit 0, got 2", failure)  # it is the case-loop probe that fails, the state-cache read before it passed

    def test_a_failing_corpus_stops_before_any_copy(self):
        with mock.patch.object(installer, "corpus_gate", side_effect=installer.Stop("the guard corpus failed: CORPUS FAIL x")):
            with self.assertRaises(installer.Stop):
                installer.install(str(self.home), str(self.root), False)
        self.assertFalse((self.home / "hooks").exists())

    def test_a_checkout_not_at_origin_main_stops_before_any_copy(self):
        with mock.patch.object(installer, "require_origin_main", side_effect=installer.Stop("this checkout is not at origin/main")):
            with self.assertRaises(installer.Stop):
                installer.install(str(self.home), str(self.root), True)
        self.assertFalse((self.home / "hooks").exists())

    def test_a_file_that_reads_back_different_rolls_back(self):
        real = installer.write_atomic
        def lying(path, data, mode):
            real(path, b"tampered\n" if path.endswith("secret_resolve.py") else data, mode)
        with mock.patch.object(installer, "write_atomic", lying), mock.patch.object(installer, "prove", lambda _h: None):
            with self.assertRaises(installer.Stop) as caught:
                installer.install(str(self.home), str(self.root), False)
        self.assertIn("read back", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

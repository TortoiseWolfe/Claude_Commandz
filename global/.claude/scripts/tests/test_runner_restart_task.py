"""The RunnerRestart task runs the runner-only script, repeats every 15 minutes and at sign-in, stores no password, and keeps the script's exit code.
runner_restart.sh is tried against fake runner folders and a fake pgrep/gh: nothing real starts or stops."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import runner_restart_task as t

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class TaskXml(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(t.xml_text(user="PC\\me").split("?>", 1)[1])

    def test_repeats_every_15_minutes_and_at_sign_in(self):
        self.assertEqual(self.root.findtext(".//t:TimeTrigger/t:Repetition/t:Interval", namespaces=NS), "PT15M")
        self.assertEqual(self.root.findtext(".//t:LogonTrigger/t:UserId", namespaces=NS), "PC\\me")

    def test_no_password_and_interactive_only(self):
        x = t.xml_text(user="PC\\me")
        self.assertNotIn("<Password>", x)
        self.assertIn("<LogonType>InteractiveToken</LogonType>", x)

    def test_action_is_the_hidden_launcher_for_this_task_only(self):
        x = t.xml_text(user="PC\\me")
        self.assertIn("wscript.exe", x)
        self.assertIn("runner_restart.vbs", x)
        self.assertIn("\\AFA\\RunnerRestart", x)
        self.assertNotIn("TowerKeeper", x)

    def test_launcher_runs_only_the_runner_script_and_keeps_its_code(self):
        v = t.vbs_text()
        self.assertIn("wsl.exe -d Debian -- bash -lc", v)
        self.assertIn("runner_restart.sh", v)
        self.assertNotIn("he_runner_watch", v)
        self.assertRegex(v, r"\.Run\(.*, 0, True\)")
        self.assertIn("WScript.Quit", v)

    def test_install_refuses_to_point_the_task_at_a_checkout(self):
        for bad in ("/work/repo/global/scripts/runner_restart.sh", "/work/repo/global/.claude/scripts/runner_restart.sh"):
            with mock.patch.object(t, "SCRIPT", Path(bad)), \
                 mock.patch.object(t.subprocess, "run", side_effect=AssertionError("must not run anything")):
                self.assertEqual(t.install(), 2, bad)

    def test_a_bad_user_name_is_refused(self):
        with mock.patch.object(t, "_out", return_value="oops"):
            with self.assertRaises(SystemExit):
                t.signed_in_user()


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.run_dir = self.tmp / "runner"
        self.run_dir.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.marker = self.tmp / "started"
        run_sh = self.run_dir / "run.sh"
        run_sh.write_text("#!/bin/sh\necho started >> %s\n" % self.marker)
        run_sh.chmod(0o755)

    def env(self, gh_count="0"):
        # fake pgrep: no listener ever; fake gh: prints a run count / busy count
        (self.bin / "pgrep").write_text("#!/bin/sh\nexit 1\n")
        (self.bin / "gh").write_text("#!/bin/sh\necho %s\n" % gh_count)
        for f in ("pgrep", "gh"):
            (self.bin / f).chmod(0o755)
        e = dict(os.environ, RUNNER_DIR=str(self.run_dir), STATE_DIR=str(self.tmp / "state"), PATH="%s:%s" % (self.bin, os.environ["PATH"]))
        return e

    def call(self, *args, **kw):
        return subprocess.run(["bash", str(HERE / "runner_restart.sh"), *args], env=self.env(**kw), capture_output=True, text=True, timeout=60)

    def test_check_says_down_and_changes_nothing(self):
        r = self.call("--check")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "down"))
        self.assertFalse(self.marker.exists())

    def test_registration_deleted_is_not_re_registered(self):
        (self.run_dir / "runner-stdout.log").write_text("Runner registration has been deleted from the server\n")
        r = self.call()
        self.assertEqual(r.returncode, 3)
        self.assertFalse(self.marker.exists())

    def test_restart_refuses_while_runs_are_queued_or_in_progress(self):
        r = self.call("--restart", gh_count="2")
        self.assertEqual(r.returncode, 4)
        self.assertIn("refused", r.stderr)
        self.assertFalse(self.marker.exists())

    def test_unknown_argument_is_refused(self):
        self.assertEqual(self.call("--force").returncode, 2)


if __name__ == "__main__":
    unittest.main()

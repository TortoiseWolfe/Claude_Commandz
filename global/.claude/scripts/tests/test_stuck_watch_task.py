"""The StuckWatch task: every 2 minutes, a hidden wscript launcher that runs stuck_watch.py once and keeps its exit code (23 Dec 2026)."""

import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stuck_watch_task as t

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class TaskXml(unittest.TestCase):
    def test_the_xml_parses_and_repeats_every_two_minutes_for_ever(self):
        root = ET.fromstring(t.xml_text().split("?>", 1)[1])
        self.assertEqual([e.text for e in root.findall(".//t:TimeTrigger/t:Repetition/t:Interval", NS)], ["PT2M"])
        self.assertEqual([e.text for e in root.findall(".//t:TimeTrigger/t:Repetition/t:StopAtDurationEnd", NS)], ["false"])
        self.assertEqual(len(root.findall(".//t:TimeTrigger", NS)), 1)

    def test_action_is_wscript_hidden_and_named_for_the_task(self):
        x = t.xml_text()
        self.assertIn("wscript.exe", x)
        self.assertNotIn("conhost", x)
        self.assertIn("//B", x)
        self.assertIn("stuck_watch.vbs", x)
        self.assertIn("\\AFA\\StuckWatch", x)

    def test_runs_in_the_logged_in_session_so_a_toast_can_show_and_never_piles_up(self):
        x = t.xml_text()
        self.assertIn("<LogonType>InteractiveToken</LogonType>", x)
        self.assertIn("<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", x)
        self.assertIn("<ExecutionTimeLimit>PT3M</ExecutionTimeLimit>", x)
        self.assertIn("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>", x)


class Install(unittest.TestCase):
    def test_install_refuses_to_point_the_task_at_a_checkout(self):
        with mock.patch.object(t, "SCRIPT", Path("/work/repo/global/scripts/stuck_watch.py")), \
             mock.patch.object(t.subprocess, "run", side_effect=AssertionError("must not run anything")):
            self.assertEqual(t.install(), 2)


class Launcher(unittest.TestCase):
    def test_launcher_runs_one_pass_waits_and_quits_with_its_code(self):
        v = t.vbs_text()
        self.assertIn("stuck_watch.py'", v)
        self.assertNotIn("--dry-run", v)
        self.assertRegex(v, r"\.Run\(.*, 0, True\)")
        self.assertIn("WScript.Quit", v)


if __name__ == "__main__":
    unittest.main()

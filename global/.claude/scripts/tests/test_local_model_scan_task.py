"""The LocalModelScan task: weekly on Monday morning, a hidden wscript launcher that keeps the script's exit code."""

import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_model_scan_task as t

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class TaskXml(unittest.TestCase):
    def test_the_xml_parses_and_has_one_weekly_monday_trigger_at_eight(self):
        root = ET.fromstring(t.xml_text().split("?>", 1)[1])
        starts = [e.text for e in root.findall(".//t:CalendarTrigger/t:StartBoundary", NS)]
        self.assertEqual([x.split("T")[1] for x in starts], ["08:00:00"])
        self.assertEqual(len(root.findall(".//t:ScheduleByWeek", NS)), 1)
        self.assertEqual([e.tag.split("}")[1] for e in root.findall(".//t:DaysOfWeek/*", NS)], ["Monday"])

    def test_action_is_wscript_hidden_and_named_for_the_task(self):
        x = t.xml_text()
        self.assertIn("wscript.exe", x)
        self.assertNotIn("conhost", x)
        self.assertIn("//B", x)
        self.assertIn("local_model_scan.vbs", x)
        self.assertIn("\\AFA\\LocalModelScan", x)

    def test_a_missed_run_starts_when_the_machine_is_next_available(self):
        self.assertIn("<StartWhenAvailable>true</StartWhenAvailable>", t.xml_text())


class Install(unittest.TestCase):
    def test_install_refuses_to_point_the_task_at_a_checkout(self):
        with mock.patch.object(t, "SCRIPT", Path("/work/repo/global/scripts/local_model_scan.py")), \
             mock.patch.object(t.subprocess, "run", side_effect=AssertionError("must not run anything")):
            self.assertEqual(t.install(), 2)


class Launcher(unittest.TestCase):
    def test_launcher_runs_the_scan_waits_and_quits_with_its_code(self):
        v = t.vbs_text()
        self.assertIn("local_model_scan.py run", v)
        self.assertRegex(v, r"\.Run\(.*, 0, True\)")
        self.assertIn("WScript.Quit", v)


if __name__ == "__main__":
    unittest.main()

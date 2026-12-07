"""Every caller of the hub's model_quality_report.py runs it at idle priority (30 Nov 2026).

The report reads gigabytes; at normal priority it competed with the heartbeat and stalled it 11 minutes.
Each caller now starts it behind `nice -n 19 ionice -c3` (left off only where a tool is missing).
Fake commands only: no caller here runs the real report.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import hub_digest as hd  # noqa: E402
import learning_baseline as lb  # noqa: E402
import openclaw_dispatch as dp  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

IDLE = ["nice", "-n", "19", "ionice", "-c3"]


def has_both_tools():
    import shutil
    return bool(shutil.which("nice") and shutil.which("ionice"))


class IdlePrefix(unittest.TestCase):
    def test_each_script_prefixes_a_command(self):
        for mod in (hd, lb, dp):
            with self.subTest(mod.__name__):
                self.assertEqual(mod.idle_cmd(["python3", "x.py"])[-2:], ["python3", "x.py"])
                if has_both_tools():
                    self.assertEqual(mod.idle_cmd(["python3", "x.py"]), IDLE + ["python3", "x.py"])

    def test_a_missing_tool_is_left_off_not_a_failure(self):
        for mod in (hd, lb, dp):
            with self.subTest(mod.__name__), mock.patch("shutil.which", lambda name: None):
                self.assertEqual(mod.idle_cmd(["python3", "x.py"]), ["python3", "x.py"])
            with self.subTest(mod.__name__ + " only nice"), mock.patch(
                    "shutil.which", lambda name: "/usr/bin/nice" if name == "nice" else None):
                self.assertEqual(mod.idle_cmd(["a"]), ["nice", "-n", "19", "a"])


class HubDigestBudget(unittest.TestCase):
    def test_the_digest_starts_the_report_at_idle_priority(self):
        seen = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hd, "_run", lambda cmd, timeout=40, cwd=None: seen.append(cmd) or ""):
            hd.budget_line(Path(d) / "budget.txt", 1_000_000.0)
        self.assertEqual(len(seen), 1)
        self.assertTrue(any("model_quality_report.py" in part for part in seen[0]))
        self.assertEqual(seen[0][:len(IDLE)] if has_both_tools() else [], IDLE if has_both_tools() else [])


class LearningBaselineReport(unittest.TestCase):
    def test_the_weekly_baseline_starts_the_report_at_idle_priority(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "fake_report.py"
            fake.write_text("print('{}')\n", encoding="utf-8")
            seen = []

            def fake_run(cmd, **kw):
                seen.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

            start = datetime(2026, 11, 22, 12, tzinfo=timezone.utc)
            with mock.patch.object(lb.subprocess, "run", fake_run):
                lb._hub_report(str(fake), start, start + timedelta(days=7))
        self.assertEqual(len(seen), 1)
        self.assertIn(str(fake), seen[0])
        if has_both_tools():
            self.assertEqual(seen[0][:len(IDLE)], IDLE)


class DispatcherBudget(unittest.TestCase):
    def test_the_dispatcher_starts_the_report_at_idle_priority(self):
        calls = []
        host = dp.LaneHost()
        host._run = lambda argv, timeout, cwd=None, stdin=None: calls.append(argv) or type(
            "R", (), {"returncode": 0, "stdout": json.dumps({}), "stderr": ""})()
        with tempfile.TemporaryDirectory() as d:
            host.week_budget(Path(d) / "p.json", 1_800_000_000.0)
        self.assertEqual(len(calls), 1)
        self.assertIn(str(dp.QUALITY), calls[0])
        if has_both_tools():
            self.assertEqual(calls[0][:len(IDLE)], IDLE)


if __name__ == "__main__":
    unittest.main()

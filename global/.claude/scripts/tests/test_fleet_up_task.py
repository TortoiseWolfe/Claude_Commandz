"""The FleetUp task runs the installed fleet-up.sh every 5 minutes and at sign-in, on battery too, and is stopped after 12 minutes; the
OpenClawStatus task gets a 14 minute limit and nothing else about it changes (issue 713). Windows is a fake: nothing is registered."""
import datetime
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import fleet_up_task as t

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
INSTALLED = "/home/someone/.claude/scripts/fleet-up.sh"   # for the XML; install() takes only the one under this home
STATUS_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
  </Settings>
  <Actions><Exec><Command>conhost.exe</Command></Exec></Actions>
</Task>
"""


def parsed(x):
    return ET.fromstring(x.split("?>", 1)[1])


def test_task_xml():
    root = parsed(t.xml_text("PC\\me", INSTALLED))
    find = lambda p: root.findtext(p, namespaces=NS)
    assert find(".//t:TimeTrigger/t:Repetition/t:Interval") == "PT5M"
    assert find(".//t:LogonTrigger/t:UserId") == "PC\\me"
    assert find(".//t:ExecutionTimeLimit") == "PT12M"
    assert find(".//t:DisallowStartIfOnBatteries") == "false"
    assert find(".//t:StopIfGoingOnBatteries") == "false"
    args = find(".//t:Exec/t:Arguments")
    assert 'bash -lc "timeout -k 10 600 %s"' % INSTALLED in args
    assert "openclaw" not in args and "docker" not in args
    assert "<Password>" not in t.xml_text("PC\\me", INSTALLED)


def test_dialog_watch_task_xml():
    root = parsed(t.dialog_xml_text("PC\\me", "/home/someone/.claude/scripts/dialog_watch.sh"))
    find = lambda p: root.findtext(p, namespaces=NS)
    assert find(".//t:URI") == t.DIALOG_TASK
    assert find(".//t:TimeTrigger/t:Repetition/t:Interval") == "PT2M"
    assert find(".//t:ExecutionTimeLimit") == "PT2M"
    assert find(".//t:DisallowStartIfOnBatteries") == "false"
    assert 'bash -lc "timeout -k 10 110 /home/someone/.claude/scripts/dialog_watch.sh"' in find(".//t:Exec/t:Arguments")


def test_with_limit_adds_or_replaces_only_the_limit():
    added = t.with_limit(STATUS_XML)
    assert added.replace("\n    <ExecutionTimeLimit>PT14M</ExecutionTimeLimit>", "") == STATUS_XML
    old = STATUS_XML.replace("<Settings>", "<Settings><ExecutionTimeLimit>PT72H</ExecutionTimeLimit>")
    assert t.with_limit(old) == old.replace("PT72H", "PT14M")
    with pytest.raises(ValueError):
        t.with_limit("<Task/>")


class Windows:
    """Answers the calls install() makes and keeps what was registered."""

    def __init__(self, tmp, status_xml=STATUS_XML, refuse=None):
        self.tmp, self.status_xml, self.refuse, self.registered = tmp, status_xml, refuse, {}

    def __call__(self, argv, timeout=30):
        out, code = b"", 0
        if argv[0] == "whoami.exe":
            out = b"pc\\me\r\n"
        elif argv[0] == "cmd.exe":
            out = b"C:\\Temp\r\n"
        elif argv[0] == "wslpath":
            out = str(self.tmp).encode() if argv[1] != "-w" else argv[2].encode()
        elif argv[1] == "/Create":
            task = argv[3]
            if task == self.refuse:
                code = 1
            else:
                self.registered[task] = Path(argv[5]).read_bytes().decode("utf-16")
        elif argv[1] == "/Query":
            out = self.status_xml.encode("utf-16")
        else:
            raise AssertionError("unexpected call %s" % argv)
        return subprocess.CompletedProcess(argv, code, out, b"refused" if code else b"")


@pytest.fixture
def scratch():
    with tempfile.TemporaryDirectory() as d:   # not pytest's tmp_path: it stays in the temp folder, which test_no_tmp_leak.py refuses
        yield Path(d)


@pytest.fixture
def nx01(scratch, monkeypatch):
    home = scratch / "home"
    (home / ".config" / "afa").mkdir(parents=True)
    (home / ".config" / "afa" / "machine").write_text("NX-01\n")
    monkeypatch.setattr(t.Path, "home", classmethod(lambda cls: home))
    return scratch


def run_install(tmp, win, script=None):
    script = script or t.Path.home() / ".claude" / "scripts" / "fleet-up.sh"
    return t.install(script=script, run=win, state=tmp / "state", now=datetime.datetime(2026, 12, 26, 12, 0, 0))


def test_install_registers_both_and_keeps_the_old_xml(nx01):
    win = Windows(nx01)
    assert run_install(nx01, win) == 0
    assert set(win.registered) == {t.TASK, t.DIALOG_TASK, t.STATUS_TASK}
    assert "dialog_watch.sh" in win.registered[t.DIALOG_TASK]
    assert "PT14M" in win.registered[t.STATUS_TASK]
    saved = nx01 / "state" / "task-backup" / "OpenClawStatus-20261226-120000.xml"
    assert saved.read_bytes().decode("utf-16").strip() == STATUS_XML.strip()


def test_install_again_leaves_the_status_task_alone(nx01):
    win = Windows(nx01, status_xml=t.with_limit(STATUS_XML))
    assert run_install(nx01, win) == 0
    assert set(win.registered) == {t.TASK, t.DIALOG_TASK}
    assert not (nx01 / "state").exists()


def test_a_refused_task_stops_the_install(nx01):
    win = Windows(nx01, refuse=t.TASK)
    assert run_install(nx01, win) == 1
    assert win.registered == {}


def test_install_refuses_a_checkout_and_another_machine(nx01):
    win = Windows(nx01)
    assert run_install(nx01, win, script="/work/repo/global/.claude/scripts/fleet-up.sh") == 2
    (t.Path.home() / ".config" / "afa" / "machine").write_text("NCC-TEST\n")
    assert run_install(nx01, win) == 2
    assert win.registered == {}

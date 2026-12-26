#!/usr/bin/env python3
"""Give the lane restart a Windows task of its own, \\AFA\\FleetUp, put a run limit on \\AFA\\OpenClawStatus (issue 713), and give the
waiting-box watch its own task, \\AFA\\DialogWatch (NX-01).
Use when: installing or repairing the scheduled lane restart or the waiting-box watch on NX-01.

On 26 Dec 2026 one docker call in openclaw_status_refresh.sh hung. That script is the only thing that ran fleet-up.sh on NX-01, its task
had no run limit and Windows starts no second copy of a running task, so no lane came back after an outage until someone acted by hand.

    fleet_up_task.py install    register \\AFA\\FleetUp (every 5 minutes and at sign-in, on battery too, stopped after 12 minutes) and add a
                                14 minute limit to \\AFA\\OpenClawStatus, changing nothing else in it. The old XML of that task is kept in
                                ~/.claude/state/task-backup/. Also register \\AFA\\DialogWatch (every 2 minutes, dialog_watch.sh, stopped
                                after 2 minutes). Safe to run again. Starts nothing itself.
    fleet_up_task.py xml        print the FleetUp task XML, register nothing

Undo: schtasks.exe /Delete /TN \\AFA\\FleetUp /F, the same for \\AFA\\DialogWatch, and schtasks.exe /Create /TN \\AFA\\OpenClawStatus /XML <the saved file> /F.
"""
import datetime
import re
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
TASK = "\\AFA\\FleetUp"
STATUS_TASK = "\\AFA\\OpenClawStatus"
SCRIPT = HERE / "fleet-up.sh"
STATUS_LIMIT = "PT14M"  # under the task's 15 minute interval, so the next start is never refused
LINUX_LIMIT = 600       # seconds; the run is ended inside Linux too, because stopping wsl.exe need not stop what it started
DIALOG_TASK = "\\AFA\\DialogWatch"
DIALOG_LINUX_LIMIT = 110

XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <URI>%(task)s</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>%(who)s</UserId>
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <ExecutionTimeLimit>%(run_limit)s</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
  </Settings>
  <Triggers>
    <LogonTrigger>
      <UserId>%(who)s</UserId>
      <Enabled>true</Enabled>
    </LogonTrigger>
    <TimeTrigger>
      <StartBoundary>2026-12-26T00:02:00</StartBoundary>
      <Repetition>
        <Interval>%(every)s</Interval>
      </Repetition>
    </TimeTrigger>
  </Triggers>
  <Actions Context="Author">
    <Exec>
      <Command>C:\\Windows\\System32\\conhost.exe</Command>
      <Arguments>--headless C:\\Windows\\System32\\wsl.exe -d Debian -- bash -lc "timeout -k 10 %(limit)d %(script)s"</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def xml_text(who="NX-01\\JonPo", script=SCRIPT):
    return XML % {"task": TASK, "who": escape(who), "limit": LINUX_LIMIT, "script": escape(str(script)), "every": "PT5M", "run_limit": "PT12M"}


def dialog_xml_text(who="NX-01\\JonPo", script=SCRIPT.with_name("dialog_watch.sh")):
    return XML % {"task": DIALOG_TASK, "who": escape(who), "limit": DIALOG_LINUX_LIMIT, "script": escape(str(script)),
                  "every": "PT2M", "run_limit": "PT2M"}


def with_limit(xml, limit=STATUS_LIMIT):
    """The task XML with its ExecutionTimeLimit set to `limit` and every other character as it was."""
    tag = "<ExecutionTimeLimit>%s</ExecutionTimeLimit>" % limit
    new, n = re.subn(r"<ExecutionTimeLimit>[^<]*</ExecutionTimeLimit>", tag, xml)
    if not n:
        new, n = re.subn(r"<Settings>", "<Settings>\n    " + tag, xml)
    if n != 1:
        raise ValueError("expected one Settings block or one ExecutionTimeLimit, found %d" % n)
    return new


def decode(raw):
    """schtasks prints the XML as UTF-16 with a mark, or in the console's own single-byte page."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _out(argv, timeout=30):
    return subprocess.run(argv, capture_output=True, timeout=timeout)


def _register(task, xml, tmpd, run=_out):
    path = tmpd / ("afa-%s.xml" % task.rsplit("\\", 1)[1].lower())
    path.write_bytes(b"\xff\xfe" + xml.replace("\r\n", "\n").encode("utf-16-le"))
    wpath = run(["wslpath", "-w", str(path)]).stdout.decode().strip()
    r = run(["schtasks.exe", "/Create", "/TN", task, "/XML", wpath, "/F"], 60)
    path.unlink(missing_ok=True)
    if r.returncode:
        print("fleet_up_task: Windows refused %s: %s" % (task, decode(r.stderr or r.stdout).strip()), file=sys.stderr)
    return r.returncode


def install(script=SCRIPT, run=_out, state=None, now=None):
    if Path(script) != Path.home() / ".claude" / "scripts" / "fleet-up.sh":   # a checkout's global/.claude/scripts is not it
        print("refusing: the task must run the installed script (~/.claude/scripts/fleet-up.sh), not %s;" % script)
        print("install the scripts first, then run python3 ~/.claude/scripts/fleet_up_task.py install")
        return 2
    state = state or Path.home() / ".claude" / "state"
    machine = Path.home() / ".config" / "afa" / "machine"
    if not machine.exists() or machine.read_text().strip() != "NX-01":
        print("refusing: this is for NX-01; the tower already runs fleet-up.sh from \\AFA\\TowerKeeper")
        return 2
    who = run(["whoami.exe"]).stdout.decode("utf-8", "replace").strip()
    if not re.fullmatch(r"[^\\/<>]+\\[^\\/<>]+", who):
        print("fleet_up_task: whoami.exe gave %r, expected DOMAIN\\user" % who, file=sys.stderr)
        return 1
    temp = run(["cmd.exe", "/c", "echo %TEMP%"]).stdout.decode("utf-8", "replace").strip()
    tmpd = Path(run(["wslpath", temp]).stdout.decode().strip())
    rc = _register(TASK, xml_text(who, script), tmpd, run)
    if rc:
        return rc
    print("registered %s" % TASK)
    rc = _register(DIALOG_TASK, dialog_xml_text(who, Path(script).with_name("dialog_watch.sh")), tmpd, run)
    if rc:
        return rc
    print("registered %s" % DIALOG_TASK)
    old = run(["schtasks.exe", "/Query", "/TN", STATUS_TASK, "/XML"])
    if old.returncode:
        print("fleet_up_task: cannot read %s, its limit is not set: %s" % (STATUS_TASK, decode(old.stderr).strip()), file=sys.stderr)
        return old.returncode
    before = decode(old.stdout).strip() + "\n"
    after = with_limit(before)
    if after == before:
        print("%s already has the %s limit" % (STATUS_TASK, STATUS_LIMIT))
        return 0
    backup = state / "task-backup"
    backup.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    saved = backup / ("OpenClawStatus-%s.xml" % stamp)
    saved.write_bytes(b"\xff\xfe" + before.replace("\r\n", "\n").encode("utf-16-le"))
    rc = _register(STATUS_TASK, after, tmpd, run)
    if not rc:
        print("%s now stops after %s; the old XML is in %s" % (STATUS_TASK, STATUS_LIMIT, saved))
    return rc


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        sys.exit(install())
    if sys.argv[1:] == ["xml"]:
        print(xml_text())
        sys.exit(0)
    print(__doc__)
    sys.exit(1)

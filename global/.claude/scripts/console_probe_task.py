#!/usr/bin/env python3
"""Register \\AFA\\ConsoleProbe with Windows Task Scheduler: console_probe_watch.py run, once a day at 7:45 AM, the same way \\AFA\\LedgerSwap runs.
Each run makes one 1-token call on the Console worker key and raises one hub-list line the first time a given failure shows up.

    console_probe_task.py install     idempotent (schtasks /F); prints the task afterward
    console_probe_task.py xml         print the task XML, register nothing

Use when: installing or re-registering the daily Console key check on NX-01 (the tower runs python3 -I ~/.claude/scripts/console_probe_watch.py run from its own scheduler; see the README).

The action is wscript running a one-line launcher (console_probe.vbs under %LOCALAPPDATA%\\afa, written by install) that runs wsl.exe
hidden, waits, and quits with the script's exit code, so a failing key shows as a failed Last Result instead of 0.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = "\\AFA\\ConsoleProbe"
SCRIPT = HERE / "console_probe_watch.py"
VBS_NAME = "console_probe.vbs"
VBS_DEFAULT = "%LOCALAPPDATA%\\afa\\" + VBS_NAME
AT = "07:45:00"

XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>NX-01\\JonPo</Author>
    <URI>%(task)s</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-11-28T%(at)s</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Actions Context="Author">
    <Exec>
      <Command>C:\\Windows\\System32\\wscript.exe</Command>
      <Arguments>//B //Nologo "%(vbs)s"</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def vbs_text():
    """The launcher: run wsl hidden (0), wait for it (True), quit with its exit code."""
    return (
        'Dim sh, rc\r\n'
        'Set sh = CreateObject("WScript.Shell")\r\n'
        'rc = sh.Run("C:\\Windows\\System32\\wsl.exe -d Debian -- bash -lc ' + "'python3 -I " + str(SCRIPT) + " run'" + '", 0, True)\r\n'
        'WScript.Quit(rc)\r\n'
    )


def xml_text(vbs=VBS_DEFAULT):
    return XML % {"task": TASK, "vbs": vbs, "at": AT}


def _wsl_path(cmd_var):
    win = subprocess.run(["cmd.exe", "/c", "echo " + cmd_var], capture_output=True, text=True, timeout=30).stdout.strip()
    return win, Path(subprocess.run(["wslpath", win], capture_output=True, text=True, timeout=15).stdout.strip())


def install():
    if "/.claude/scripts/" not in str(SCRIPT):
        print("refusing: the task must run the installed script (~/.claude/scripts/console_probe_watch.py), not %s;" % SCRIPT)
        print("install the scripts first, then run python3 ~/.claude/scripts/console_probe_task.py install")
        return 2
    local_win, local = _wsl_path("%LOCALAPPDATA%")
    (local / "afa").mkdir(parents=True, exist_ok=True)
    (local / "afa" / VBS_NAME).write_bytes(vbs_text().encode("ascii"))
    vbs_win = local_win + "\\afa\\" + VBS_NAME
    tmpw = subprocess.run(["cmd.exe", "/c", "echo %TEMP%"], capture_output=True, text=True, timeout=30).stdout.strip()
    tmpd = Path(subprocess.run(["wslpath", tmpw], capture_output=True, text=True, timeout=15).stdout.strip())
    xml = tmpd / "afa-consoleprobe.xml"
    xml.write_bytes(b"\xff\xfe" + xml_text(vbs_win).encode("utf-16-le"))
    wpath = subprocess.run(["wslpath", "-w", str(xml)], capture_output=True, text=True, timeout=15).stdout.strip()
    r = subprocess.run(["schtasks.exe", "/Create", "/TN", TASK, "/XML", wpath, "/F"], timeout=60)
    xml.unlink(missing_ok=True)
    if r.returncode == 0:
        subprocess.run(["schtasks.exe", "/Query", "/TN", TASK, "/FO", "LIST"], timeout=30)
    return r.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        sys.exit(install())
    if sys.argv[1:] == ["xml"]:
        print(xml_text())
        sys.exit(0)
    print(__doc__)
    sys.exit(1)

#!/usr/bin/env python3
"""Register \\AFA\\StuckWatch with Windows Task Scheduler: stuck_watch.py, every 2 minutes, outside every Claude session, the same way \\AFA\\WslBridgeWatchdog runs.
Each run looks for a stopped claude, a lane at a question or with no claude in its window, a silent WORKING lane and the hub waiting at a prompt, and
tells Jonathan with a Windows toast and a line the hub's lane_watch.sh reads.

    stuck_watch_task.py install     idempotent (schtasks /F); prints the task afterward
    stuck_watch_task.py xml         print the task XML, register nothing

Use when: installing or re-registering the stuck watcher on NX-01 (Jonathan, 23 Dec 2026: "A lane that never starts, or a session stuck at a permission
prompt, gets noticed within minutes").

The action is wscript running a one-line launcher (stuck_watch.vbs under %LOCALAPPDATA%\\afa, written by install) that runs wsl.exe
hidden, waits, and quits with the script's exit code, so a failed pass shows as a failed Last Result instead of 0. It starts nothing in WSL that stays
running (one short python pass), so it never restarts Docker, WSL or the runner.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = "\\AFA\\StuckWatch"
SCRIPT = HERE / "stuck_watch.py"
VBS_NAME = "stuck_watch.vbs"
VBS_DEFAULT = "%LOCALAPPDATA%\\afa\\" + VBS_NAME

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
    <ExecutionTimeLimit>PT3M</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT2M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-12-23T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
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
        'rc = sh.Run("C:\\Windows\\System32\\wsl.exe -d Debian -- bash -lc ' + "'python3 -I " + str(SCRIPT) + "'" + '", 0, True)\r\n'
        'WScript.Quit(rc)\r\n'
    )


def xml_text(vbs=VBS_DEFAULT):
    return XML % {"task": TASK, "vbs": vbs}


def _wsl_path(cmd_var):
    win = subprocess.run(["cmd.exe", "/c", "echo " + cmd_var], capture_output=True, text=True, timeout=30).stdout.strip()
    return win, Path(subprocess.run(["wslpath", win], capture_output=True, text=True, timeout=15).stdout.strip())


def install():
    if "/.claude/scripts/" not in str(SCRIPT):
        print("refusing: the task must run the installed script (~/.claude/scripts/stuck_watch.py), not %s;" % SCRIPT)
        print("install the scripts first, then run python3 ~/.claude/scripts/stuck_watch_task.py install")
        return 2
    local_win, local = _wsl_path("%LOCALAPPDATA%")
    (local / "afa").mkdir(parents=True, exist_ok=True)
    (local / "afa" / VBS_NAME).write_bytes(vbs_text().encode("ascii"))
    vbs_win = local_win + "\\afa\\" + VBS_NAME
    tmpw = subprocess.run(["cmd.exe", "/c", "echo %TEMP%"], capture_output=True, text=True, timeout=30).stdout.strip()
    tmpd = Path(subprocess.run(["wslpath", tmpw], capture_output=True, text=True, timeout=15).stdout.strip())
    xml = tmpd / "afa-stuckwatch.xml"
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

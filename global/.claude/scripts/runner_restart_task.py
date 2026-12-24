#!/usr/bin/env python3
"""Register \\AFA\\RunnerRestart with Windows Task Scheduler: runner_restart.sh at sign-in and every 15 minutes, so the Harmonic Egg CI runner comes back after a WSL, Docker Desktop or sleep restart. Use when: installing or re-registering the tower's runner-only restart task (workspace#310, Jonathan's yes of 23 Dec 2026).

    runner_restart_task.py install     idempotent (schtasks /F); prints the task afterward
    runner_restart_task.py xml         print the task XML (user filled in), register nothing

The task runs only ~/.claude/scripts/runner_restart.sh (start the runner if its listener is down; a live one is left alone). It does not
re-enable \\AFA\\TowerKeeper, which stays paused. No password is stored: InteractiveToken runs only while the user is signed in, and the
LogonTrigger names that user, so a normal user may register it (a LogonTrigger with no UserId needs administrator rights, 28 Oct 2026).
The action is wscript running a one-line launcher (runner_restart.vbs under %LOCALAPPDATA%\\afa, written by install) that runs wsl.exe hidden,
waits, and quits with the script's exit code, so a failed start shows as a failed Last Result.
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = "\\AFA\\RunnerRestart"
SCRIPT = HERE / "runner_restart.sh"
VBS_NAME = "runner_restart.vbs"
VBS_DEFAULT = "%LOCALAPPDATA%\\afa\\" + VBS_NAME
USER_DEFAULT = "DOMAIN\\user"

XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <URI>%(task)s</URI>
    <Description>Start the Harmonic Egg CI runner (WSL) when its listener is down. Runner only.</Description>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>%(user)s</UserId>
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
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>%(user)s</UserId>
    </LogonTrigger>
    <TimeTrigger>
      <StartBoundary>2026-12-23T00:00:00</StartBoundary>
      <Repetition><Interval>PT15M</Interval></Repetition>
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
        'rc = sh.Run("C:\\Windows\\System32\\wsl.exe -d Debian -- bash -lc ' + "'" + str(SCRIPT) + "'" + '", 0, True)\r\n'
        'WScript.Quit(rc)\r\n'
    )


def xml_text(vbs=VBS_DEFAULT, user=USER_DEFAULT):
    return XML % {"task": TASK, "vbs": vbs, "user": user}


def _out(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()


def signed_in_user():
    who = _out("whoami.exe")
    if not re.fullmatch(r"[A-Za-z0-9._ $-]+\\[A-Za-z0-9._ $-]+", who):
        raise SystemExit("runner_restart_task: whoami.exe gave %r, expected DOMAIN\\user" % who)
    return who


def install():
    live = Path.home() / ".claude" / "scripts" / "runner_restart.sh"
    if SCRIPT != live.resolve() or live.parent.is_symlink() or live.is_symlink():
        print("refusing: the task must run the installed script (~/.claude/scripts/runner_restart.sh), not %s;" % SCRIPT)
        print("install the scripts first, then run python3 ~/.claude/scripts/runner_restart_task.py install")
        return 2
    local_win = _out("cmd.exe", "/c", "echo %LOCALAPPDATA%")
    local = Path(_out("wslpath", local_win))
    (local / "afa").mkdir(parents=True, exist_ok=True)
    (local / "afa" / VBS_NAME).write_bytes(vbs_text().encode("ascii"))
    vbs_win = local_win + "\\afa\\" + VBS_NAME
    tmpd = Path(_out("wslpath", _out("cmd.exe", "/c", "echo %TEMP%")))
    xml = tmpd / "afa-runnerrestart.xml"
    xml.write_bytes(b"\xff\xfe" + xml_text(vbs_win, signed_in_user()).encode("utf-16-le"))
    wpath = _out("wslpath", "-w", str(xml))
    r = subprocess.run(["schtasks.exe", "/Create", "/TN", TASK, "/XML", wpath, "/F"], timeout=60)
    xml.unlink(missing_ok=True)
    if r.returncode == 0:
        subprocess.run(["schtasks.exe", "/Query", "/TN", TASK, "/FO", "LIST"], timeout=30)
    return r.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        sys.exit(install())
    if sys.argv[1:] == ["xml"]:
        print(xml_text(user=signed_in_user()))
        sys.exit(0)
    print(__doc__)
    sys.exit(1)

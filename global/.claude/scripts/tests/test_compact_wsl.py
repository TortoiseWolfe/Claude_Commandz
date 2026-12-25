"""compact-wsl.ps1 against a fake Windows whose every-minute tasks wake Linux during the stop (issue 701).

The fake is compact_wsl_fake_windows.ps1. It needs PowerShell (pwsh), which GitHub's Ubuntu runners have.
A machine without it fails here rather than skipping: a skipped test is not a passing one.
"""
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def test_squeeze_survives_tasks_that_wake_linux(tmp_path):
    pwsh = shutil.which("pwsh")
    assert pwsh, "pwsh is not installed, so compact-wsl.ps1 was not tested"
    done = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", os.path.join(HERE, "compact_wsl_fake_windows.ps1"),
         "-Script", os.path.join(HERE, "..", "compact-wsl.ps1"), "-Root", str(tmp_path)],
        capture_output=True, text=True, timeout=240,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-4000:]

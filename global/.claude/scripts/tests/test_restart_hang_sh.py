"""Runs tests/test_restart_hang.sh under pytest, so CI runs it (issue 713: a docker call that never answers must not stop lanes coming
back). The shell test builds its own fake HOME, docker, tmux and lane.sh; this only runs it and fails on any FAIL line."""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_restart_hang_shell_suite_passes():
    r = subprocess.run(["bash", str(HERE / "test_restart_hang.sh")], capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    fails = [line for line in out.splitlines() if line.startswith("FAIL")]
    assert r.returncode == 0 and not fails, "\n".join(fails) or out[-2000:]
    assert ", failed 0" in out

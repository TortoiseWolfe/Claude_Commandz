"""Runs tests/test_fleet_up.sh under pytest, so CI runs it (30 Nov 2026: no workflow ran the shell test, so the boot-recovery changes
to fleet-up.sh, container health and the root-owned scratch guard, would have gone in unproven). The shell test builds its own fake HOME,
docker, tmux and lane.sh; this only runs it and fails on any FAIL line."""
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_fleet_up_shell_suite_passes():
    r = subprocess.run(["bash", str(HERE / "test_fleet_up.sh")], capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    fails = [line for line in out.splitlines() if line.startswith("FAIL")]
    assert r.returncode == 0 and not fails, "\n".join(fails) or out[-2000:]
    assert " passed, 0 failed" in out

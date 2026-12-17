"""Tests for ci_one_at_a_time.sh: the job-started hook of the workstation runners takes a one-job-at-a-time lock, except for the
workspace runner's small hub-tests jobs (13 Dec 2026: behind a one-hour job on another runner they sat in "Set up runner" until their
timeouts cancelled them)."""
import os
import subprocess
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "ci_one_at_a_time.sh"


def run_start(home, cwd):
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home)}
    return subprocess.run(["bash", str(SCRIPT), "start"], cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


def lock_of(home):
    return Path(home) / ".claude" / "state" / "he-runner" / "job-lock"


def test_a_job_in_the_workspace_runner_never_takes_the_lock():
    with tempfile.TemporaryDirectory() as home:
        work = Path(home) / "actions-runner-workspace" / "_work" / "hub"
        work.mkdir(parents=True)
        r = run_start(home, work)
        assert r.returncode == 0, r.stderr
        assert not lock_of(home).exists()


def test_a_job_in_any_other_runner_takes_the_lock():
    with tempfile.TemporaryDirectory() as home:
        work = Path(home) / "actions-runner-eduity" / "_work" / "app"
        work.mkdir(parents=True)
        r = run_start(home, work)
        assert r.returncode == 0, r.stderr
        assert lock_of(home).read_text().strip() == str(os.getpid())

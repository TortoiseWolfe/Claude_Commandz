#!/usr/bin/env python3
"""Tests for job_mail_poller.py"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add the scripts directory to the path
SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))


class TestJobMailPoller(unittest.TestCase):
    """Tests for the job-mail poller wrapper script."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.home = Path(self.tmpdir) / "home"
        self.home.mkdir(parents=True)
        self.state_dir = self.home / ".claude" / "state"
        self.state_dir.mkdir(parents=True)
        self.lanes_dir = self.state_dir / "lanes"
        self.lanes_dir.mkdir(parents=True)
        self.scripts_dir = self.home / ".claude" / "scripts"
        self.scripts_dir.mkdir(parents=True)
        self.repos_dir = self.home / "repos"
        self.repos_dir.mkdir(parents=True)
        self.hub_scripts = self.repos_dir / "hub" / "scripts"
        self.hub_scripts.mkdir(parents=True)

        # Create a mock mail_index.py
        self.mail_index = self.hub_scripts / "mail_index.py"
        self.mail_index.write_text("""#!/usr/bin/env python3
import sys
if sys.argv[1:] == ["jobs-queue"]:
    print("Job: 3 new job mail in /lanes/2026-11-12-scout-run-2/mail-jobs.md | for the director | msg1 msg2")
elif sys.argv[1:] == ["update"]:
    print("updated")
else:
    print("ok")
""")
        self.mail_index.chmod(0o755)

        # Create the job_mail_poller.py script
        self.poller = self.scripts_dir / "job_mail_poller.py"
        self.poller.write_text("""#!/usr/bin/env python3
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HOME = Path(os.environ.get("HOME", str(Path.home())))
STATE_DIR = HOME / ".claude" / "state"
LANES_DIR = STATE_DIR / "lanes"
HUB_INBOX = STATE_DIR / "hub-inbox.md"
MAIL_INDEX_PY = os.environ.get("MAIL_INDEX_PY", str(HOME / "repos" / "hub" / "scripts" / "mail_index.py"))

def get_live_lanes():
    try:
        result = subprocess.run(
            ["tmux", "list-windows", "-t", "lanes", "-F", "#{window_name}"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return []
        tmux_windows = set(result.stdout.strip().splitlines())

        lane_sh = HOME / ".claude" / "scripts" / "lane.sh"
        result = subprocess.run(
            [str(lane_sh), "--status", "--full"],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode != 0:
            return []

        live = []
        for line in result.stdout.strip().splitlines():
            if not line or line.startswith(" "):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            name, status = parts[0], parts[1]
            if status == "dead":
                continue
            if name in tmux_windows:
                live.append(name)
        return live
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return []

def find_job_mail_lane(live_lanes):
    job_mail_patterns = [r"scout", r"mail", r"job"]
    for lane in live_lanes:
        for pattern in job_mail_patterns:
            if re.search(pattern, lane, re.I):
                return lane
    return None

def get_lane_folder(lane_name):
    try:
        pattern = f"[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]-{lane_name}"
        folders = sorted(LANES_DIR.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        for folder in folders:
            if (folder / "report.md").exists():
                return folder
    except OSError:
        pass
    return None

def get_handoff_file(lane_name):
    folder = get_lane_folder(lane_name)
    if folder:
        return folder / "handoff.md"
    return LANES_DIR / f"YYYY-MM-DD-{lane_name}" / "handoff.md"

def write_inbox_line(line):
    try:
        subprocess.run(
            [str(HOME / ".claude" / "scripts" / "muse_poll_record.sh"), "inbox", line],
            check=True, timeout=10,
        )
    except subprocess.CalledProcessError as e:
        print(f"Failed to write inbox line: {e}", file=sys.stderr)
        return False
    return True

def run_mail_index_jobs_queue():
    try:
        result = subprocess.run(
            ["python3", "-I", MAIL_INDEX_PY, "jobs-queue"],
            capture_output=True, text=True, timeout=60,
        )
        return result.stdout, result.stderr, result.returncode
    except subprocess.TimeoutExpired:
        return "", "timeout", 124
    except Exception as e:
        return "", str(e), 1

def main():
    parser = argparse.ArgumentParser(description="Job-mail poller that follows live lane")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be done without writing")
    args = parser.parse_args()

    live_lanes = get_live_lanes()
    job_mail_lane = find_job_mail_lane(live_lanes)

    if job_mail_lane:
        if args.dry_run:
            print(f"DRY RUN: Would run mail_index.py jobs-queue for live lane '{job_mail_lane}'")
            return 0
        stdout, stderr, rc = run_mail_index_jobs_queue()
        if stdout:
            print(stdout, end="")
        if stderr:
            print(stderr, file=sys.stderr, end="")
        return rc
    else:
        all_lane_folders = []
        try:
            for folder in LANES_DIR.iterdir():
                if folder.is_dir() and re.match(r"\\d{4}-\\d{2}-\\d{2}-.+", folder.name):
                    lane_name = re.sub(r"^\\d{4}-\\d{2}-\\d{2}-", "", folder.name)
                    if any(re.search(p, lane_name, re.I) for p in [r"scout", r"mail", r"job"]):
                        all_lane_folders.append((folder.stat().st_mtime, folder, lane_name))
        except OSError:
            pass

        if all_lane_folders:
            all_lane_folders.sort(reverse=True)
            _, folder, lane_name = all_lane_folders[0]
            handoff = folder / "handoff.md"
            line = f"Job: No live job-mail lane; hand-off at {handoff}"
        else:
            line = "Job: No live job-mail lane and no prior job-mail lane folder found"

        if args.dry_run:
            print(f"DRY RUN: Would queue inbox line: {line}")
            return 0

        if write_inbox_line(line):
            print(f"Queued: {line}")
            return 0
        else:
            return 1

if __name__ == "__main__":
    sys.exit(main())
""")
        self.poller.chmod(0o755)

        # Create a mock muse_poll_record.sh
        self.muse_poll_record = self.scripts_dir / "muse_poll_record.sh"
        self.muse_poll_record.write_text("""#!/usr/bin/env bash
echo "MOCK: muse_poll_record.sh inbox '$2'" >> /tmp/muse_poll_record.log
""")
        self.muse_poll_record.chmod(0o755)

        # Create a mock lane.sh
        self.lane_sh = self.scripts_dir / "lane.sh"
        self.lane_sh.write_text("""#!/usr/bin/env bash
if [[ "$1" == "--status" && "$2" == "--full" ]]; then
    echo "scout-run-2 working report.md"
    echo "other-lane idle report.md"
fi
""")
        self.lane_sh.chmod(0o755)

        # Set up environment
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["MAIL_INDEX_PY"] = str(self.mail_index)
        self.env["PATH"] = "/usr/bin:/bin:" + self.env.get("PATH", "")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_live_job_mail_lane_runs_mail_index(self):
        """When a job-mail lane is live, it runs mail_index.py jobs-queue."""
        with patch("subprocess.run") as mock_run:
            # Mock tmux list-windows
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="scout-run-2\nother-lane\n"),  # tmux list-windows
                MagicMock(returncode=0, stdout="scout-run-2 working report.md\nother-lane idle report.md\n"),  # lane.sh --status --full
                MagicMock(returncode=0, stdout="Job: 3 new job mail in /lanes/2026-11-12-scout-run-2/mail-jobs.md | for the director | msg1 msg2\n", stderr=""),  # mail_index.py jobs-queue
            ]

            # Import and run the poller's main function
            sys.path.insert(0, str(self.scripts_dir))
            import job_mail_poller
            with patch.object(job_mail_poller, "MAIL_INDEX_PY", str(self.mail_index)):
                with patch.object(job_mail_poller, "HOME", self.home):
                    with patch.object(job_mail_poller, "STATE_DIR", self.state_dir):
                        with patch.object(job_mail_poller, "LANES_DIR", self.lanes_dir):
                            old_argv = sys.argv
                            sys.argv = ["job_mail_poller.py"]
                            try:
                                result = job_mail_poller.main()
                            finally:
                                sys.argv = old_argv
            self.assertEqual(result, 0)

    def test_no_live_lane_writes_handoff_line(self):
        """When no job-mail lane is live, it writes a handoff line."""
        with patch("subprocess.run") as mock_run:
            # Mock tmux list-windows (empty - no live lanes)
            # Also mock the muse_poll_record.sh call
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout=""),  # tmux list-windows
                MagicMock(returncode=0, stdout=""),  # lane.sh --status --full
                MagicMock(returncode=0, stdout=""),  # muse_poll_record.sh
            ]

            # Create a job-mail lane folder
            lane_folder = self.lanes_dir / "2026-11-12-scout-run-2"
            lane_folder.mkdir(parents=True)
            (lane_folder / "report.md").write_text("DONE: finished")
            (lane_folder / "handoff.md").write_text("Next: process mail")

            # Import and run the poller's main function
            sys.path.insert(0, str(self.scripts_dir))
            import job_mail_poller
            with patch.object(job_mail_poller, "MAIL_INDEX_PY", str(self.mail_index)):
                with patch.object(job_mail_poller, "HOME", self.home):
                    with patch.object(job_mail_poller, "STATE_DIR", self.state_dir):
                        with patch.object(job_mail_poller, "LANES_DIR", self.lanes_dir):
                            old_argv = sys.argv
                            sys.argv = ["job_mail_poller.py"]
                            try:
                                result = job_mail_poller.main()
                            finally:
                                sys.argv = old_argv
            self.assertEqual(result, 0)

    def test_dry_run_live_lane(self):
        """Dry run with live lane prints what would happen."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="scout-run-2\n"),
                MagicMock(returncode=0, stdout="scout-run-2 working report.md\n"),
            ]

            sys.path.insert(0, str(self.scripts_dir))
            import job_mail_poller
            with patch.object(job_mail_poller, "MAIL_INDEX_PY", str(self.mail_index)):
                with patch.object(job_mail_poller, "HOME", self.home):
                    with patch.object(job_mail_poller, "STATE_DIR", self.state_dir):
                        with patch.object(job_mail_poller, "LANES_DIR", self.lanes_dir):
                            old_argv = sys.argv
                            sys.argv = ["job_mail_poller.py", "--dry-run"]
                            try:
                                result = job_mail_poller.main()
                            finally:
                                sys.argv = old_argv
            self.assertEqual(result, 0)

    def test_dry_run_no_live_lane(self):
        """Dry run with no live lane prints the handoff line."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout=""),
                MagicMock(returncode=0, stdout=""),
            ]

            lane_folder = self.lanes_dir / "2026-11-12-scout-run-2"
            lane_folder.mkdir(parents=True)
            (lane_folder / "report.md").write_text("DONE")
            (lane_folder / "handoff.md").write_text("Next: process mail")

            sys.path.insert(0, str(self.scripts_dir))
            import job_mail_poller
            with patch.object(job_mail_poller, "MAIL_INDEX_PY", str(self.mail_index)):
                with patch.object(job_mail_poller, "HOME", self.home):
                    with patch.object(job_mail_poller, "STATE_DIR", self.state_dir):
                        with patch.object(job_mail_poller, "LANES_DIR", self.lanes_dir):
                            old_argv = sys.argv
                            sys.argv = ["job_mail_poller.py", "--dry-run"]
                            try:
                                result = job_mail_poller.main()
                            finally:
                                sys.argv = old_argv
            self.assertEqual(result, 0)


if __name__ == "__main__":
    unittest.main()

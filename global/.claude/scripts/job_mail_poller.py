#!/usr/bin/env python3
"""job_mail_poller.py: Wrapper for mail_index.py jobs-queue that follows the live job-mail lane.

Changes from issue 31:
1. Points at the job-mail lane that is running (reuses live-lane list from lane_watch).
2. When no job-mail lane is running, writes one line naming the lane's hand-off file.
3. When the folder would name is not a live lane, writes one line saying so, not one per message.
"""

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
    """Get live lanes using the same logic as lane_watch.sh live_lanes()."""
    try:
        # Get tmux windows in the lanes session
        result = subprocess.run(
            ["tmux", "list-windows", "-t", "lanes", "-F", "#{window_name}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return []
        tmux_windows = set(result.stdout.strip().splitlines())

        # Get lane status and filter for live lanes
        lane_sh = HOME / ".claude" / "scripts" / "lane.sh"
        result = subprocess.run(
            [str(lane_sh), "--status", "--full"],
            capture_output=True,
            text=True,
            timeout=10,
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
    """Find a live lane that handles job mail (scout, mail, job-mail, etc.)."""
    job_mail_patterns = [
        r"scout",
        r"mail",
        r"job",
    ]
    for lane in live_lanes:
        for pattern in job_mail_patterns:
            if re.search(pattern, lane, re.I):
                return lane
    return None


def get_lane_folder(lane_name):
    """Get the lane's folder (newest report.md's parent directory)."""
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
    """Get the lane's handoff.md file path."""
    folder = get_lane_folder(lane_name)
    if folder:
        return folder / "handoff.md"
    # Fallback: construct the expected path
    return LANES_DIR / f"YYYY-MM-DD-{lane_name}" / "handoff.md"


def write_inbox_line(line):
    """Write a line to the hub inbox using muse_poll_record.sh."""
    try:
        subprocess.run(
            [
                str(HOME / ".claude" / "scripts" / "muse_poll_record.sh"),
                "inbox",
                line,
            ],
            check=True,
            timeout=10,
        )
    except subprocess.CalledProcessError as e:
        print(f"Failed to write inbox line: {e}", file=sys.stderr)
        return False
    return True


def run_mail_index_jobs_queue():
    """Run the original mail_index.py jobs-queue command."""
    try:
        result = subprocess.run(
            ["python3", "-I", MAIL_INDEX_PY, "jobs-queue"],
            capture_output=True,
            text=True,
            timeout=60,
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
        # A job-mail lane is running: run the normal jobs-queue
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
        # No job-mail lane running: write one line naming the hand-off file
        # Find the most recent job-mail related lane folder (even if not live)
        all_lane_folders = []
        try:
            for folder in LANES_DIR.iterdir():
                if folder.is_dir() and re.match(r"\d{4}-\d{2}-\d{2}-.+", folder.name):
                    lane_name = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", folder.name)
                    if any(re.search(p, lane_name, re.I) for p in [r"scout", r"mail", r"job"]):
                        all_lane_folders.append((folder.stat().st_mtime, folder, lane_name))
        except OSError:
            pass

        if all_lane_folders:
            # Most recent job-mail lane folder
            all_lane_folders.sort(reverse=True)
            _, folder, lane_name = all_lane_folders[0]
            handoff = folder / "handoff.md"
            line = f"Job: No live job-mail lane; hand-off at {handoff}"
        else:
            # No job-mail lane ever existed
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

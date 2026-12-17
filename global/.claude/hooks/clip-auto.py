#!/usr/bin/env python3
"""Put the hub's last one-line command on the Windows clipboard when its turn ends.

Use when: Stop hook, hub session only. 16 Dec 2026: the hub skipped the copy and a command was neither on the owner's clipboard nor easy to
copy. clip_put.sh already copies and reads back; this hook makes sure the copy happens.

It runs only in the hub session: the session was started in ~/repos (the transcript sits in that folder's project folder), never a lane
(AFA_LANE=1 or AFA_LANE_UNATTENDED=1 is set in every lane). It takes the LAST fenced code block of the reply, and only when that block is a single
line; a two-line block, no block, or a block that is empty copies nothing. Nothing else is ever copied.

The result goes on one line in ~/.claude/state/clip-auto.log: CLIPBOARD OK <first 40 characters>, or CLIPBOARD FAILED and why. A failed copy never
blocks the turn: this hook prints nothing and always exits 0. A matched read-back is not proof he can paste, so the hook does not tell the reply anything.

Off switch: CLIP_AUTO=off. Registered on Stop: python3 ~/.claude/hooks/clip-auto.py (timeout 25)
Tests: python3 -m pytest global/.claude/hooks/tests/test_clip_auto.py -q -p no:cacheprovider
"""
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

FENCE = re.compile(r"^[ \t]*(```|~~~)")
CLIP_TIMEOUT = 20


def last_block(text):
    """The lines inside the last closed fenced block of the reply, or None when there is none."""
    block, current, fence = None, None, None
    for line in text.split("\n"):
        m = FENCE.match(line)
        if m and current is None:
            current, fence = [], m.group(1)
        elif m and m.group(1) == fence and line.strip() == fence:
            block, current, fence = current, None, None
        elif current is not None:
            current.append(line)
    return block


def one_line_command(text):
    """The single line of the last fenced block, or None when the block has two or more lines, is empty, or does not exist."""
    block = last_block(text)
    if block is None:
        return None
    lines = [ln for ln in block if ln.strip()]
    if len(lines) != 1 or len(block) != len(lines):
        return None
    return lines[0].strip()


def is_hub(payload, home):
    """True only for a session started in ~/repos, and never when a lane's markers are set."""
    if os.environ.get("AFA_LANE") or os.environ.get("AFA_LANE_UNATTENDED"):
        return False
    transcript = payload.get("transcript_path")
    if not isinstance(transcript, str) or not transcript:
        return False
    project = re.sub(r"[^A-Za-z0-9]", "-", str(home / "repos"))
    return Path(transcript).parent.name == project


def load_turn():
    path = Path(__file__).resolve().parent / "unverified-pending.py"
    spec = importlib.util.spec_from_file_location("unverified_pending", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.turn


def log(home, line):
    try:
        folder = home / ".claude" / "state"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        with open(folder / "clip-auto.log", "a", encoding="utf-8") as handle:
            handle.write("%s %s\n" % (stamp, line.replace("\n", " ")))
    except OSError:
        pass


def main():
    home = Path.home()
    try:
        if os.environ.get("CLIP_AUTO") == "off":
            return 0
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict) or payload.get("stop_hook_active") or not is_hub(payload, home):
            return 0
        transcript = payload["transcript_path"]
        if not os.path.isfile(transcript):
            return 0
        with open(transcript, encoding="utf-8", errors="replace") as handle:
            reply, _calls = load_turn()(handle)
        command = one_line_command(reply)
        if command is None:
            return 0
        script = home / ".claude" / "scripts" / "clip_put.sh"
        try:
            done = subprocess.run(["bash", str(script), command], capture_output=True, text=True, timeout=CLIP_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as err:
            log(home, "CLIPBOARD FAILED %s" % type(err).__name__)
            return 0
        out = done.stdout.strip().split("\n")[0] if done.stdout.strip() else ""
        if done.returncode == 0 and out.startswith("CLIPBOARD OK"):
            log(home, out)
        else:
            log(home, "CLIPBOARD FAILED exit %d" % done.returncode)
    except Exception as err:  # a hook that fails must never stop the turn
        log(home, "CLIPBOARD FAILED %s" % type(err).__name__)
    return 0


if __name__ == "__main__":
    sys.exit(main())

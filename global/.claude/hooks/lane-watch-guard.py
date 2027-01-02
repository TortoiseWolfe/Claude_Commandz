#!/usr/bin/env python3
"""Stop the hub from going quiet while lanes run with no watcher.

The hub starts work in lanes (windows of the tmux session "lanes") and keeps
~/.claude/scripts/lane_watch.sh running in the background so a lane's report
wakes it. The script exits after each wake and the hub must start it again. On
24 Oct about 11:33 AM the hub read a wake and did not, and a lane's request sat
unseen until the owner asked "looks like you're stuck". When the hub tries to
end a turn while lanes are open and no watcher runs, this Stop hook blocks the
stop and says to re-arm the watcher.

One exemption: once the hub has written its hand-off (a ~/.claude/state/hub-handoff-*.md
changed in the last 30 minutes) and touched ~/.claude/state/hub-handed-off.<session id>,
it may stop, so it stops answering wakes and growing. AFA_STATE_DIR moves the state folder.
A running watcher writes ~/.claude/state/lanes/.lane_watch.pid, which this hook checks before any
process listing, so a watcher started before a /clear (a different session id) still counts.
The marker must carry the id of the session that is stopping (a marker for another session does not count). When a fresh hand-off
file exists but this session's marker does not, the block message names the exact marker path to touch.

The gate (1 Jan 2027): when ~/.claude/state/hub-gate.<session id> exists (context-warn.py writes it at 35% free), the stop is
blocked once until a hub-handoff-*.md newer than the marker exists, and every stop that is then allowed prints "/clear" and
"/prep" on their own lines (a systemMessage, so no turn and no model memory is needed). However many wakes or finished jobs
make the hub reply again, the two lines come last again. A gated hub still needs its watcher while lanes are open, marker or
not: the watcher holds every wake but an emergency.

A watcher only wakes the hub when it is a child of the hub's own Claude Code process: that process is told when the background job
ends. A watcher started detached (nohup, setsid, a trailing &, another terminal or tmux window) keeps running and keeps its pid file
fresh, but its exit reaches nobody. That happened on 16 Oct (a report unseen for 7 hours), 18 Oct and 11 Nov 2026. So a live watcher
counts only when this hook's own Claude Code process is among the watcher's parents; otherwise the stop is blocked and the message
names the detached watcher's pid. The parent chain is read from /proc/<pid>/stat and the process name from /proc/<pid>/comm, never a
command line. When this hook cannot find its own Claude Code process (no parent named claude or node), the check is skipped and a
live watcher counts as before. LANE_WATCH_GUARD_HUB_PID stands in for that process in tests; set but empty means "not found".

6 Dec 2026: NCC-74656's note handler (peer_poll.sh) queued a line in peer-inbox.md and nobody on that machine woke, because the check above
ran only while tmux lane windows were open, and an idle session with no lanes was never made to keep a watcher armed (lane_watch.sh's
notes_check wakes on a new peer-inbox.md line, but only a watcher that runs can do that). On a machine whose ~/.config/afa/machine names
something other than NX-01 (LANE_WATCH_GUARD_MACHINE_FILE stands in for that file in tests) a watcher is now required with no lane open too,
so a queued note reaches the session. NX-01 is unchanged: no lanes, no requirement.
"""
import glob
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

WATCHER_PATTERN = r"^(/usr/bin/|/bin/)?bash [^ ]*/\.claude/scripts/lane_watch\.sh( |$)"
RECYCLE_PATTERN = r"^(/usr/bin/|/bin/)?bash [^ ]*/\.claude/scripts/lane_watch\.sh --recycle-once( |$)"
# Claude Code shows as "claude" (the installed program) or "node" (run from its package) in /proc/<pid>/comm.
HUB_NAMES = ("claude", "node")
MAX_PARENTS = 64


def open_lanes():
    override = os.environ.get("LANE_WATCH_GUARD_LANES")
    if override is not None:
        return [name.strip() for name in override.split(",") if name.strip()]
    try:
        result = subprocess.run(
            ["tmux", "list-windows", "-t", "lanes", "-F", "#{window_name}"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def fed_by_notes():
    """True on a machine other than NX-01 that has a name: its poller queues notes in peer-inbox.md for this session."""
    path = os.environ.get("LANE_WATCH_GUARD_MACHINE_FILE") or "~/.config/afa/machine"
    try:
        name = Path(os.path.expanduser(path)).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return bool(name) and name != "NX-01"


def state_root():
    state_dir = os.environ.get("AFA_STATE_DIR") or "~/.claude/state"
    return Path(os.path.expanduser(state_dir))


def process_start_time(pid):
    """Field 22 of /proc/<pid>/stat, or None. Never reads the process command line."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            stat = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    rest = stat.rsplit(") ", 1)[-1].split()
    return rest[19] if len(rest) >= 20 else None


def parent_pid(pid):
    """Field 4 of /proc/<pid>/stat, or None. Never reads the process command line."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            stat = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    rest = stat.rsplit(") ", 1)[-1].split()
    return int(rest[1]) if len(rest) >= 2 and rest[1].isdigit() else None


def parents(pid):
    """The pids above pid, nearest first, up to but not including pid 1."""
    chain = []
    seen = {pid}
    while len(chain) < MAX_PARENTS:
        pid = parent_pid(pid)
        if pid is None or pid <= 1 or pid in seen:
            break
        chain.append(pid)
        seen.add(pid)
    return chain


def process_name(pid):
    """/proc/<pid>/comm: the short process name, never the command line."""
    try:
        with open(f"/proc/{pid}/comm", "rb") as fh:
            return fh.read().decode("utf-8", "replace").strip()
    except OSError:
        return ""


def hub_pids():
    """The Claude Code process(es) this hook runs under, or an empty set when none can be found."""
    override = os.environ.get("LANE_WATCH_GUARD_HUB_PID")
    if override is not None:
        return {int(word) for word in override.split() if word.isdigit()}
    # The nearest one is this session. A farther one is whatever started the session (an editor, a terminal, another session).
    for pid in parents(os.getpid()):
        if process_name(pid) in HUB_NAMES:
            return {pid}
    return set()


def wakes_this_session(pid, hubs):
    """True when the watcher's exit reaches this session. With no hub process found, nothing can be said, so it counts."""
    return not hubs or bool(hubs.intersection(parents(pid)))


def watcher_from_pid_file():
    """The live watcher's pid from the state folder, so /clear cannot hide it; None when there is none."""
    pid_file = state_root() / "lanes" / ".lane_watch.pid"
    try:
        fields = pid_file.read_text(encoding="utf-8").split()
    except OSError:
        return None
    if not fields or not fields[0].isdigit():
        return None
    pid = int(fields[0])
    start = fields[1] if len(fields) > 1 else ""
    try:
        os.kill(pid, 0)
    except OSError:
        return None
    now = process_start_time(pid)
    # An older pid file has no start time; accept the live pid. A recycled pid does not match the stored start time.
    return pid if (not start or not now or start == now) else None


def pids_matching(pattern):
    result = subprocess.run(
        ["pgrep", "-f", pattern],
        capture_output=True, text=True, timeout=5,
    )
    if result.returncode > 1:
        raise RuntimeError("pgrep could not list processes")
    return set(result.stdout.split()) if result.returncode == 0 else set()


def watcher_state():
    """(running, detached): running is True when a watcher that can wake this session runs; detached lists the
    pids of live watchers that cannot (sorted), for the block message."""
    hubs = hub_pids()
    detached = set()
    pid = watcher_from_pid_file()
    if pid is not None:
        if wakes_this_session(pid, hubs):
            return True, []
        detached.add(pid)
    override = os.environ.get("LANE_WATCH_GUARD_RUNNING")
    if override is not None:
        return override == "1", sorted(detached)
    try:
        watching = pids_matching(WATCHER_PATTERN)
        if not watching:
            return False, sorted(detached)
        recycled = pids_matching(RECYCLE_PATTERN)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return True, []  # unknown: do not block on a failed listing
    for word in sorted(watching - recycled):
        if not word.isdigit():
            continue
        if wakes_this_session(int(word), hubs):
            return True, []
        detached.add(int(word))
    return False, sorted(detached)


CLEAR_LINES = "\n/clear\n/prep"


def gate_marker(session_id):
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
        return None
    marker = state_root() / f"hub-gate.{session_id}"
    return marker if marker.exists() else None


def handoff_written_since(marker):
    try:
        since = marker.stat().st_mtime
        return any(os.path.getmtime(f) >= since for f in glob.glob(str(state_root() / "hub-handoff-*.md")))
    except OSError:
        return False


def say_clear_lines(written):
    text = CLEAR_LINES if written else "The hand-off file is NOT written yet: do not clear. Ask the hub to write it."
    print(json.dumps({"systemMessage": text}))


def main():
    try:
        if os.environ.get("AFA_LANE") == "1":
            return 0
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        hub = os.environ.get("LANE_WATCH_GUARD_HUB") or "~/repos"
        cwd = payload.get("cwd")
        if not isinstance(cwd, str):
            return 0
        project = os.environ.get("CLAUDE_PROJECT_DIR")
        hub_real = os.path.realpath(os.path.expanduser(hub))
        if os.path.realpath(cwd) != hub_real and not (project and os.path.realpath(project) == hub_real):
            return 0
        again = payload.get("stop_hook_active")
        gate = gate_marker(payload.get("session_id"))
        written = gate is not None and handoff_written_since(gate)
        if gate is not None and not written and not again:
            record_guard_refusal(payload, "gate-no-handoff")
            print(json.dumps({"decision": "block", "reason": (
                "the gate is closed (this session is at its hand-off line) and no hub-handoff-*.md has been written since. Write "
                f"{state_root()}/hub-handoff-<date>-<HHMM>.md now (Done, Waiting and Lanes headings, under 6 KB), take on nothing "
                "new, then end your reply with /clear and /prep, each on its own line.")}))
            return 0
        if again:
            if gate is not None:
                say_clear_lines(written)
            return 0
        lanes = open_lanes()
        notes_only = not lanes and fed_by_notes()
        if not lanes and not notes_only:
            if gate is not None:
                say_clear_lines(written)
            return 0
        running, detached = watcher_state()
        if running:
            if gate is not None:
                say_clear_lines(written)
            return 0

        # Hand-off exemption: let it stop if a hand-off file was recently modified
        # and the session's handed-off marker exists.
        state_path = state_root()
        session_id = payload.get("session_id")
        marker = None
        if isinstance(session_id, str) and re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
            marker = state_path / f"hub-handed-off.{session_id}"

        if gate is None and marker is not None and marker.exists():
            handoff_files = glob.glob(str(state_path / "hub-handoff-*.md"))
            now = time.time()
            if any(now - os.path.getmtime(f) < 30 * 60 for f in handoff_files):
                return 0

        if notes_only:
            if detached:
                pids = " ".join(str(pid) for pid in detached)
                reason = (
                    f"no lane is open, but the lane_watch.sh that is running (pid {pids}) was started detached from this session "
                    "(nohup, setsid, a trailing & or another window), so a note this machine's poller queues in peer-inbox.md will not wake it. "
                    f"Stop it with kill {pids}, then run ~/.claude/scripts/lane_watch.sh with the Bash tool's "
                    "run_in_background and nothing else on the line, then finish the turn."
                )
            else:
                reason = (
                    "no lane is open and no lane_watch.sh is running, so a note this machine's poller queues in peer-inbox.md "
                    "will not wake this session. Arm it now: run ~/.claude/scripts/lane_watch.sh with run_in_background "
                    "and nothing else on the line, then finish the turn."
                )
        elif detached:
            pids = " ".join(str(pid) for pid in detached)
            reason = (
                f"{len(lanes)} lane(s) open ({', '.join(lanes[:6])}) and the lane_watch.sh that is running "
                f"(pid {pids}) was started detached from this session (nohup, setsid, a trailing & or another "
                "window), so its exit will not wake this session and lane reports will go unseen. "
                f"Stop it with kill {pids}, then run ~/.claude/scripts/lane_watch.sh with the Bash tool's "
                "run_in_background and nothing else on the line, then finish the turn."
            )
        else:
            reason = (
                f"{len(lanes)} lane(s) open ({', '.join(lanes[:6])}) and no lane_watch.sh "
                "is running, so lane reports will not wake this session. Re-arm it now: "
                "run ~/.claude/scripts/lane_watch.sh with run_in_background, then finish the turn."
            )
        if marker is not None:
            # 6 Nov 2026: the hub wrote its hand-off and touched hub-handed-off.<an id of another session>, so this guard kept blocking.
            # The marker has to carry the id of the session that is stopping; say exactly which one, so it is never a guess.
            fresh = any(
                time.time() - os.path.getmtime(f) < 30 * 60
                for f in glob.glob(str(state_path / "hub-handoff-*.md"))
            )
            if fresh and not marker.exists():
                reason += (
                    " If this session has already handed off (a hand-off file from the last 30 minutes exists), "
                    f"its marker is missing: this session's id is {session_id}, so run "
                    f"touch {marker} instead of re-arming, and finish the turn."
                )
        record_guard_refusal(payload, "watcher-not-running")
        print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        return 0
    return 0


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # No folder: guard_log masks it by reading every env file (10 to 35 seconds), past this hook's 10-second limit, and a Stop hook
        # that times out blocks nothing (seen 1 Jan 2027).
        module.record_hook("lane-watch-guard", rule, {key: payload.get(key) for key in ("tool_name", "session_id")})
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

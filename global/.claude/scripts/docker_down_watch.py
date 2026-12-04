#!/usr/bin/env python3
"""docker_down_watch.py: name it once when the Docker engine has been down for 30 minutes (Claude_Commandz issue 213).
Use when: the hub's watch loop (lane_watch.sh, check_docker) needs to know whether a stopped Docker engine has gone unnoticed. A stopped
engine makes every check that runs in a container fail quietly, and nobody finds out until a lane needs one.

  docker_down_watch.py --check     probe the engine, update the state file, print ONE line starting "docker: " when the engine has been
                                   down for DOCKER_WATCH_MINUTES (default 30) and that outage has not been named yet; otherwise print nothing
  docker_down_watch.py --status    one line saying what the state file holds (read-only)

How: "docker info" with a 10 second timeout, run at most once every DOCKER_WATCH_EVERY seconds (default 120) however often it is called. An answer
records "last seen up" and ends any outage. A failure to answer starts an outage at the first failure (a probe that hangs counts as down); once
the outage is old enough the line is printed and the outage is marked named, so it is named once per outage, not on every pass. When Docker
answers again the mark clears, so the next outage is named again. A machine with no docker program is left alone (nothing to be down).
No model, standard library only. A fault here never stops the watch: any error prints nothing and exits 0.

State: $DOCKER_WATCH_STATE, else ~/.claude/state/docker-watch.json: {"checked": epoch, "last_up": epoch, "down_since": epoch or null, "named": bool}.
Stand-ins for tests: DOCKER_WATCH_DOCKER (the program to run instead of docker), DOCKER_WATCH_NOW (epoch), DOCKER_WATCH_TIMEOUT (seconds).
Tests: tests/test_docker_down_watch.py (a fake engine and a fake clock; nothing touches real Docker).
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def state_path():
    return Path(os.environ.get("DOCKER_WATCH_STATE") or Path.home() / ".claude/state/docker-watch.json")


def now():
    try:
        return int(os.environ["DOCKER_WATCH_NOW"])
    except (KeyError, ValueError):
        return int(time.time())


def number(name, default):
    try:
        value = int(os.environ.get(name, ""))
        return value if value > 0 else default
    except ValueError:
        return default


def load(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".docker-watch-", dir=path.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def engine_answers(program):
    """True when the engine answered, False when it did not (error, or no answer in time)."""
    try:
        r = subprocess.run([program, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True,
                           timeout=number("DOCKER_WATCH_TIMEOUT", 10))
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())


def check():
    program = os.environ.get("DOCKER_WATCH_DOCKER") or shutil.which("docker")
    if not program:
        return None
    path = state_path()
    state = load(path)
    t = now()
    if t - int(state.get("checked", 0) or 0) < number("DOCKER_WATCH_EVERY", 120):
        return None
    state["checked"] = t
    line = None
    if engine_answers(program):
        state.update(last_up=t, down_since=None, named=False)
    else:
        if not state.get("down_since"):
            state.update(down_since=t, named=False)
        minutes = (t - int(state["down_since"])) // 60
        if minutes >= number("DOCKER_WATCH_MINUTES", 30) and not state.get("named"):
            state["named"] = True
            line = (f"docker: the Docker engine on {socket.gethostname()} has been down for {minutes} minutes. Every check that runs in a container "
                    "fails until it is started: start Docker Desktop, or ask Hatch to. This is named once per outage.")
    save(path, state)
    return line


def status():
    state = load(state_path())
    if not state:
        return "docker watch: no reading yet"
    down = state.get("down_since")
    if down:
        return f"docker watch: down since {time.strftime('%Y-%m-%d %H:%M', time.localtime(int(down)))}, named={bool(state.get('named'))}"
    last = state.get("last_up")
    return "docker watch: up" + (f", last seen {time.strftime('%Y-%m-%d %H:%M', time.localtime(int(last)))}" if last else "")


def main(argv):
    if "--status" in argv:
        print(status())
        return 0
    try:
        line = check()
    except Exception:  # the watch must never stop for this
        return 0
    if line:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

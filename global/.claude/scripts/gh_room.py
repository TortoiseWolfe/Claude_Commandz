#!/usr/bin/env python3
"""gh_room.py: should a background GitHub reader take its turn now?

    gh_room.py check [--need N] [--floor N] [--quiet]   exit 0 take the turn, exit 75 skip it
    gh_room.py hold                                     exit 75 only inside a hold window (asks GitHub nothing)
    gh_room.py show                                     print what GitHub said is left

Use when: a poller or a bulk scan is about to call GitHub. Every tool on both machines shares one account's 5,000
requests an hour (23 Dec 2026: the hour ran out three times in one evening), so background readers skip their turn
when fewer than FLOOR are left, and skip it through the Harmonic Egg release window. Never call it from the release,
a merge, or anything a person is waiting on.

`gh api rate_limit` is not used: on 23 Dec it said 926 used while ordinary calls were refused at 5,000 of 5,000.
The room left is read from the headers of a real call. A call that sends back the saved ETag is answered "304 not
modified", which costs nothing, and one reading is shared by every caller for 60 seconds. If GitHub cannot be read
the answer is "take the turn": this is a saving, not a lock.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

FLOOR = 1500
SKIP = 75
KEEP = 60
PROBE = "repos/TortoiseWolfe/Claude_Commandz"
# Harmonic Egg goes live Saturday 26 Dec 2026 at 3:05 AM Eastern: every background reader stays off 2 AM to 5 AM.
HOLDS = (("2026-12-26T02:00:00-05:00", "2026-12-26T05:00:00-05:00", "the Harmonic Egg release window"),)


def state_path():
    return os.environ.get("GH_ROOM_STATE") or os.path.join(os.path.expanduser("~"), ".claude", "state", "gh-room.json")


def held(now):
    for start, end, why in HOLDS:
        if datetime.datetime.fromisoformat(start).timestamp() <= now < datetime.datetime.fromisoformat(end).timestamp():
            return why
    return None


def _load():
    try:
        with open(state_path(), encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(value):
    path = state_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".gh-room-", dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f)
        os.replace(tmp, path)
    except OSError:
        pass


def _ask(gh, etag, run):
    """-> {remaining, reset, etag} from a real call's headers, or None."""
    cmd = [gh, "api", "-i", PROBE]
    if etag:
        cmd += ["-H", "If-None-Match: " + etag]
    try:
        out = run(cmd, capture_output=True, text=True, timeout=15, errors="replace").stdout or ""
    except (OSError, subprocess.SubprocessError):
        return None
    head = {}
    for line in out.replace("\r", "").split("\n\n", 1)[0].split("\n"):
        name, sep, value = line.partition(": ")
        if sep:
            head[name.lower()] = value.strip()
    try:
        remaining, reset = int(head["x-ratelimit-remaining"]), int(head["x-ratelimit-reset"])
    except (KeyError, ValueError):
        return None
    return {"remaining": remaining, "reset": reset, "etag": head.get("etag") or etag}


def room(now=None, run=subprocess.run, gh=None):
    """-> {remaining, reset, read_at, etag, gh}, at most KEEP seconds old, or None when GitHub cannot be read."""
    now = time.time() if now is None else now
    gh = gh or os.environ.get("GH") or "gh"
    saved = _load()
    if saved.get("gh") != gh:          # a reading taken with another gh program (a test's fake) is never reused
        saved = {}
    read_at, reset = saved.get("read_at"), saved.get("reset")
    if isinstance(read_at, (int, float)) and isinstance(reset, int) and 0 <= now - read_at < KEEP and now < reset:
        return saved
    got = _ask(gh, saved.get("etag"), run)
    if got is None:
        return None
    got["read_at"], got["gh"] = now, gh
    _save(got)
    return got


def check(need=0, floor=FLOOR, now=None, run=subprocess.run, gh=None):
    """-> (take the turn?, why not). need is what the caller expects to spend beyond one or two calls."""
    now = time.time() if now is None else now
    why = held(now)
    if why:
        return False, "skipped: " + why
    got = room(now, run, gh)
    if got is None or got["remaining"] - need >= floor:
        return True, ""
    back = datetime.datetime.fromtimestamp(got["reset"]).strftime("%I:%M %p").lstrip("0")
    return False, "skipped: GitHub has %d requests left (floor %d%s), more at %s" % (
        got["remaining"], floor, ", this job needs %d" % need if need else "", back)


def main(argv=None):
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("--need", type=int, default=0)
    c.add_argument("--floor", type=int, default=FLOOR)
    c.add_argument("--quiet", action="store_true")
    sub.add_parser("show")
    sub.add_parser("hold")
    a = p.parse_args(argv)
    if a.command == "hold":
        return SKIP if held(time.time()) else 0
    if a.command == "show":
        got = room()
        print("GitHub could not be read" if got is None else "%d requests left, resets at %s" % (
            got["remaining"], datetime.datetime.fromtimestamp(got["reset"]).strftime("%I:%M %p").lstrip("0")))
        return 0
    ok, why = check(a.need, a.floor)
    if not ok and not a.quiet:
        print("gh_room: " + why, file=sys.stderr)
    return 0 if ok else SKIP


if __name__ == "__main__":
    sys.exit(main())

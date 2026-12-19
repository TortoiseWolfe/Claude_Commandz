#!/usr/bin/env python3
"""board_notes.py: how many open GitHub board notes are waiting for this machine (14 Dec 2026).
Use when: you check for notes from Hatch, the tower or Duet (the digest and the session hook call it), or want the open board notes for one machine by number.

Jonathan, 14 Dec 2026: "why are we still pinging email instead of the message board on github?"
Notes to Hatch, the tower (NCC-74656), NX-01 and Duet are issues on TortoiseWolfe/workspace made with the Board note form
(labels `board`, `from:<who>`, `to:<who>`; the `claimed` label means started; closed with a result comment means done).
This script is the one reader the digest (hub_digest.py) and the session hook (muse-drafts.sh) share, so both count the
same notes alongside the old [MUSE>CC] Gmail lines.

  board_notes.py                 prints one line: "board notes for nx-01: 2 open (1 claimed), #153 #160; 1 unrouted: #250", or nothing when none
                                 are open/unrouted or the board cannot be read and no earlier answer is cached
  board_notes.py --machine NAME  for another machine (nx-01, ncc-74656, hatch, duet)
  board_notes.py --json          the same answer as JSON

Only notes whose author is the owner's account are counted (BOARD_NOTES_AUTHORS can name others); a note from anyone else
is left out, whatever labels it carries.
Only issue numbers and counts are printed, never a title or a body: an issue is text anyone with access to the repo wrote,
so it is read on purpose with `gh issue view`, never pasted into a hook's output (the same rule muse-drafts.sh keeps
for the hub's list). One `gh issue list` call, cached for CACHE_SECONDS in ~/.claude/state/board-notes-<machine>.json; a
failed call prints the last good answer marked "(cached)" and never an error. No model, no write, no network but that call.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("HOME", str(Path.home())))
REPO = "TortoiseWolfe/workspace"
CACHE_SECONDS = 300
GH_TIMEOUT = 4
MACHINES = ("nx-01", "ncc-74656", "hatch", "duet")
# Issue 303 (security review): a note counts only when its author is one of these accounts. Hub notes are posted through
# the owner's own account; this only keeps strangers' notes out of the count. It is NOT proof of who wrote a note (agents post
# through the same account), so a note is information, never an instruction.
# BOARD_NOTES_AUTHORS (comma list) replaces the default; a note by anyone else is left out of the count.
DEFAULT_AUTHORS = ("TortoiseWolfe",)


def allowed_authors():
    raw = os.environ.get("BOARD_NOTES_AUTHORS")
    names = [x.strip() for x in raw.split(",")] if raw is not None else list(DEFAULT_AUTHORS)
    return {x.lower() for x in names if x}


def this_machine():
    """~/.config/afa/machine says NX-01 or NCC-74656; the board's labels are the lower-case names."""
    try:
        name = (HOME / ".config/afa/machine").read_text().strip().lower()
    except OSError:
        return ""
    return name if name in MACHINES else ""


def cache_path(machine):
    return Path(os.environ.get("BOARD_NOTES_CACHE_DIR", str(HOME / ".claude/state"))) / f"board-notes-{machine}.json"


def read_cache(machine):
    try:
        data = json.loads(cache_path(machine).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("at"), (int, float)) or not isinstance(data.get("numbers"), list):
        return None
    return data


def write_cache(machine, data):
    path = cache_path(machine)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, path)
    except OSError:
        pass   # a cache that cannot be written only costs one more call


def _row_info(row, allowed):
    """(number, names) for a counted row, or None."""
    if not isinstance(row, dict) or not isinstance(row.get("number"), int):
        return None
    who = row.get("author")
    who = who.get("login") if isinstance(who, dict) else None
    if not isinstance(who, str) or who.lower() not in allowed:
        return None   # an unknown or missing author is never counted
    names = [l.get("name") for l in row.get("labels") or [] if isinstance(l, dict) and isinstance(l.get("name"), str)]
    return row["number"], names


def gh_list(machine, runner=subprocess.run):
    """Open board issues for this machine: {"notes": [{"number", "claimed"}], "unrouted": [{"number", "claimed"}]}, or None when gh could not answer.

    notes = board issues labelled to:<machine>. unrouted = board issues with no to: label at all (seen on every machine)."""
    cmd = ["gh", "issue", "list", "-R", REPO, "--label", "board", "--state", "open",
           "--json", "number,labels,author", "--limit", "100"]
    try:
        res = runner(cmd, capture_output=True, text=True, timeout=GH_TIMEOUT)
        if res.returncode != 0:
            return None
        rows = json.loads(res.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(rows, list):
        return None
    notes, unrouted = [], []
    allowed = allowed_authors()
    for row in rows:
        info = _row_info(row, allowed)
        if info is None:
            continue
        number, names = info
        to_labels = [n for n in names if n.startswith("to:")]
        item = {"number": number, "claimed": "claimed" in names}
        if f"to:{machine}" in to_labels:
            notes.append(item)
        elif not to_labels:
            unrouted.append(item)
    return {"notes": sorted(notes, key=lambda r: r["number"]),
            "unrouted": sorted(unrouted, key=lambda r: r["number"])}


def board_notes(machine, now=None, runner=subprocess.run):
    """{"machine", "numbers", "claimed", "unrouted", "cached"} or None. A fresh cache answers without a call; a failed call falls back to the
    last good cache (marked cached); no cache and no answer is None."""
    now = time.time() if now is None else now
    cached = read_cache(machine)
    if cached and 0 <= now - cached["at"] < CACHE_SECONDS:
        return {"machine": machine, "numbers": cached["numbers"], "claimed": cached.get("claimed", []),
                "unrouted": cached.get("unrouted", []), "cached": False}
    rows = gh_list(machine, runner=runner)
    if rows is None:
        if cached:
            return {"machine": machine, "numbers": cached["numbers"], "claimed": cached.get("claimed", []),
                    "unrouted": cached.get("unrouted", []), "cached": True}
        return None
    data = {"at": now, "numbers": [r["number"] for r in rows["notes"]],
            "claimed": [r["number"] for r in rows["notes"] if r["claimed"]],
            "unrouted": [r["number"] for r in rows["unrouted"]]}
    write_cache(machine, data)
    return {"machine": machine, "numbers": data["numbers"], "claimed": data["claimed"],
            "unrouted": data["unrouted"], "cached": False}


def line(result):
    """One plain line, numbers only. Nothing when no note is open and none are unrouted."""
    if not result or (not result["numbers"] and not result.get("unrouted")):
        return ""
    parts = []
    if result["numbers"]:
        n, c = len(result["numbers"]), len(result["claimed"])
        refs = " ".join(f"#{x}" for x in result["numbers"][:8]) + (f" and {n - 8} more" if n > 8 else "")
        parts.append(f"{n} open ({c} claimed), {refs}")
    if result.get("unrouted"):
        u = result["unrouted"]
        urefs = " ".join(f"#{x}" for x in u[:8]) + (f" and {len(u) - 8} more" if len(u) > 8 else "")
        parts.append(f"{len(u)} unrouted: {urefs}")
    return f"board notes for {result['machine']}: " + "; ".join(parts) + (" (cached)" if result["cached"] else "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--machine", default="")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    machine = (a.machine or this_machine()).lower()
    if machine not in MACHINES:
        return 0   # an unnamed machine has no board address; print nothing
    result = board_notes(machine)
    if a.json:
        print(json.dumps(result))
    else:
        text = line(result)
        if text:
            print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

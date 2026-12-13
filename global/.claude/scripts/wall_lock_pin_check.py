#!/usr/bin/env python3
"""wall_lock_pin_check.py: refuse a wall-lock run whose pinned commit is older than the newest change to the installer or to a file it copies.

Use when: ~/.local/bin/wall-lock (the hand-run launcher) is about to download install_wall_lock.py at a pinned commit and run it with sudo. The launcher fetches THIS file
from main (never from the pin, which would carry the check of its own old age) and runs it first.

Why: on 13 Dec 2026 the launcher still pinned 2739884 (#166) after #168 had merged and removed two state-write checks, so Jonathan's sudo run failed on checks that were
already gone. One wasted run and one model session.

Usage: python3 -I wall_lock_pin_check.py --pin <full sha> [--repo OWNER/NAME] [--branch main]
Prints "PIN CHECK ok ..." and exits 0, or prints the refusal ("PIN STALE ... re-pin: <command>") and exits 1. It only reads the GitHub commits and compare API (public
repo, no sign-in) and changes nothing. A lookup that fails is a refusal too: the check never passes on a guess."""

import argparse
import json
import sys
import urllib.error
import urllib.request

REPO = "TortoiseWolfe/Claude_Commandz"

# The installer and every file it copies (WALL_FILES in install_wall_lock.py and the three it installs beside them).
PATHS = (
    "global/.claude/scripts/install_wall_lock.py",
    "global/.claude/no-ai-wall/no-ai-wall-guard.py",
    "global/.claude/no-ai-wall/no_ai_wall.py",
    "global/.claude/no-ai-wall/no_ai_wall.sh",
    "global/.claude/no-ai-wall/wall_cleanup.py",
    "global/.claude/hooks/secret_resolve.py",
    "global/.claude/hooks/sound-gate-guard.py",
    "global/.claude/scripts/sound_yes.py",
    "global/.claude/scripts/merge_gate.py",
)

LAUNCHER = "~/.local/bin/wall-lock"


class LookupFailed(Exception):
    pass


def http_json(url):
    """The one place that touches the network; tests pass their own fetch."""
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "wall-lock-pin-check"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise LookupFailed("%s (%s)" % (url, e))


def newest_touching(fetch, repo, branch, paths=PATHS):
    """(sha, date) of the newest commit on the branch that touches any of the paths; the date is the committer's, an ISO text that sorts as time."""
    best = None
    for path in paths:
        rows = fetch("https://api.github.com/repos/%s/commits?sha=%s&path=%s&per_page=1" % (repo, branch, path))
        if not isinstance(rows, list):
            raise LookupFailed("no commit list for " + path)
        if not rows:
            continue  # a file main does not hold (yet): nothing to be stale against
        try:
            sha, date = rows[0]["sha"], rows[0]["commit"]["committer"]["date"]
        except (KeyError, TypeError):
            raise LookupFailed("unreadable commit row for " + path)
        if best is None or date > best[1]:
            best = (sha, date)
    return best


def pin_holds(fetch, repo, pin, newest):
    """True when the pinned commit is the newest change itself or comes after it (the newest is in the pin's history)."""
    if pin == newest:
        return True
    cmp = fetch("https://api.github.com/repos/%s/compare/%s...%s" % (repo, newest, pin))
    status = cmp.get("status") if isinstance(cmp, dict) else None
    if status in ("ahead", "identical"):
        return True  # the pin is ahead of the newest change: it has it
    if status in ("behind", "diverged"):
        return False
    raise LookupFailed("compare answered no status")


def check(fetch, repo, branch, pin):
    """Returns (ok, message). Never raises: a failed lookup is a refusal."""
    try:
        newest = newest_touching(fetch, repo, branch)
        if newest is None:
            return False, "PIN CHECK refused: no commit on %s touches the installer or its files; nothing was changed." % branch
        if pin_holds(fetch, repo, pin, newest[0]):
            return True, "PIN CHECK ok: pinned %s has the newest change to the installer and its files (%s)." % (pin[:7], newest[0][:7])
    except LookupFailed as e:
        return False, "PIN CHECK refused: could not read GitHub (%s); nothing was changed. Run it again when the network is back." % e
    return False, ("PIN STALE: pinned %s is older than %s, the newest commit on %s that touches the installer or a file it copies. Nothing was changed. "
                   "re-pin: sed -i 's/^c=.*/c=%s/' %s" % (pin[:7], newest[0][:7], branch, newest[0], LAUNCHER))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pin", required=True)
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--branch", default="main")
    args = ap.parse_args(argv)
    if len(args.pin) != 40 or any(c not in "0123456789abcdef" for c in args.pin):
        print("PIN CHECK refused: the pin is not a full 40-character commit id; nothing was changed.")
        return 1
    ok, msg = check(http_json, args.repo, args.branch, args.pin)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

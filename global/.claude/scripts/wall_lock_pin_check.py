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
import http.client
import json
import sys
import urllib.error
import urllib.request

REPO = "TortoiseWolfe/Claude_Commandz"

# The installer, every file it copies (WALL_FILES in install_wall_lock.py; a test holds this list to it) and the three more files the hub's job named.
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
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        raise LookupFailed("%s (%s)" % (url, e))


def newest_touching(fetch, repo, branch, paths=PATHS):
    """The newest commit on the branch for EACH path, as a list of (sha, date, path) with a commit named once (a commit that touched two files is one row), newest first.
    A pin must hold every one of them: the commit with the latest date is not known to contain the others (a merge, a wrong clock), so no single commit stands for them all."""
    rows_by_sha = {}
    for path in paths:
        rows = fetch("https://api.github.com/repos/%s/commits?sha=%s&path=%s&per_page=1" % (repo, branch, path))
        if not isinstance(rows, list):
            raise LookupFailed("no commit list for " + path)
        if not rows:
            continue  # a file main does not hold (yet): nothing to be stale against
        try:
            sha, date = rows[0]["sha"], rows[0]["commit"]["committer"]["date"]
            if not isinstance(sha, str) or not isinstance(date, str):
                raise TypeError("sha or date is not text")
        except (KeyError, TypeError):
            raise LookupFailed("unreadable commit row for " + path)
        rows_by_sha.setdefault(sha, (sha, date, path))
    return sorted(rows_by_sha.values(), key=lambda r: r[1], reverse=True)


def _status(fetch, repo, base, head):
    cmp = fetch("https://api.github.com/repos/%s/compare/%s...%s" % (repo, base, head))
    status = cmp.get("status") if isinstance(cmp, dict) else None
    if status not in ("ahead", "identical", "behind", "diverged"):
        raise LookupFailed("compare answered no usable status")
    return status


def first_missing(fetch, repo, pin, newest):
    """The first (newest-first) commit in the list that the pin does not contain, or None when the pin has them all. A commit holds when it is the pin or the pin is ahead of it."""
    for row in newest:
        if row[0] != pin and _status(fetch, repo, row[0], pin) not in ("ahead", "identical"):
            return row
    return None


def check(fetch, repo, branch, pin):
    """Returns (ok, message). A failed lookup is a refusal, never a pass."""
    try:
        newest = newest_touching(fetch, repo, branch)
        if not newest:
            return False, "PIN CHECK refused: no commit on %s touches the installer or its files; nothing was changed." % branch
        # the pin must be a commit of the branch itself (not a fork's or an unmerged branch's): the branch is ahead of it or the same
        if pin != newest[0][0] and _status(fetch, repo, pin, branch) not in ("ahead", "identical"):
            return False, "PIN CHECK refused: pinned %s is not a commit on %s (an unmerged branch or a fork); nothing was changed." % (pin[:7], branch)
        missing = first_missing(fetch, repo, pin, newest)
        if missing is None:
            return True, "PIN CHECK ok: pinned %s has the newest change to the installer and its files (%s)." % (pin[:7], newest[0][0][:7])
        head = fetch("https://api.github.com/repos/%s/commits/%s" % (repo, branch))
        head_sha = head.get("sha") if isinstance(head, dict) else None
        if not isinstance(head_sha, str) or len(head_sha) != 40 or any(c not in "0123456789abcdef" for c in head_sha):  # (it is pasted into a command a person runs)
            raise LookupFailed("no head commit for " + branch)
    except LookupFailed as e:
        return False, "PIN CHECK refused: could not check the pin (%s); nothing was changed. Run it again; if it keeps failing the pin or the network is the cause." % e
    return False, ("PIN STALE: pinned %s lacks %s (changed %s), the newest commit on %s that touches the installer or a file it copies. Nothing was changed. "
                   "re-pin: sed -i 's/^c=.*/c=%s/' %s" % (pin[:7], missing[0][:7], missing[2], branch, head_sha, LAUNCHER))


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

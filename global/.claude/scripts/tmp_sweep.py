#!/usr/bin/env python3
"""tmp_sweep.py: remove stray test folders from the temp folder once they are a week old.

Use when: the temp folder is filling with folders named like tmp1a2b3c4d that a test or a one-off script made and never removed.

Why (26 Dec 2026, workspace issue 388): 1.4 million such folders held 20 million files and 75 GiB. The fleet's Linux runs without
systemd, so nothing ever cleans /tmp; the test suite stopped leaving folders on 20 Oct (tests/test_no_tmp_leak.py), but one-off
checks written in lane folders still call tempfile.mkdtemp() and walk away.

  tmp_sweep.py            dry run: count what would go and what would stay; change nothing
  tmp_sweep.py --apply    remove them
  add --daily             do nothing if a run already happened today (fleet-up.sh calls it this way, every five minutes)

A folder is removed only when ALL of these hold:
  - it sits directly in the temp folder, is a real folder (not a link), and belongs to this user;
  - its name is tmp plus exactly 8 of a-z, 0-9 and underscore (what tempfile.mkdtemp() and mktemp -d make);
  - nothing anywhere inside it changed in the last DAYS days;
  - it holds no git repository (a .git file, a .git folder with a HEAD, or a bare one), no other drive mounted inside, and
    nothing unreadable.
One run removes at most --max folders and stops after --seconds, so it can never hold up the job that calls it.
"""
import argparse
import os
import re
import shutil
import stat
import sys
import time

DAYS = 7
NAME = re.compile(r"tmp[a-z0-9_]{8}")
STATE = os.path.expanduser("~/.claude/state")


def is_repository(dot_git):
    """A .git file (a linked work copy) or a .git folder with a HEAD. The empty .git folders tests make to stand in for a clone are not."""
    try:
        return not stat.S_ISDIR(os.lstat(dot_git).st_mode) or "HEAD" in os.listdir(dot_git)
    except OSError:
        return True


def why_keep(top, cutoff, device):
    """None if the folder may go, else the reason it stays."""
    stack = [top]
    while stack:
        folder = stack.pop()
        try:
            st = os.lstat(folder)
            with os.scandir(folder) as it:
                items = list(it)
        except OSError:
            return "unreadable"
        if st.st_dev != device:
            return "another drive inside"
        if st.st_mtime > cutoff:
            return "too new"
        names = {i.name for i in items}
        if {"HEAD", "objects", "refs"} <= names or (".git" in names and is_repository(os.path.join(folder, ".git"))):
            return "git repository"
        for i in items:
            try:
                st = i.stat(follow_symlinks=False)
            except OSError:
                return "unreadable"
            if stat.S_ISDIR(st.st_mode):
                stack.append(i.path)
            elif st.st_mtime > cutoff:
                return "too new"
    return None


def sweep(root, apply, days, most, seconds, now=None):
    """Counts by outcome: "removed" (or "would remove"), each reason for keeping, and "stopped early" when a limit was reached."""
    now = time.time() if now is None else now
    cutoff, deadline = now - days * 86400, time.monotonic() + seconds
    device, counts, done = os.lstat(root).st_dev, {}, 0
    gone = "removed" if apply else "would remove"
    with os.scandir(root) as it:
        for entry in it:
            if done >= most or time.monotonic() > deadline:
                counts["stopped early"] = 1
                break
            if not NAME.fullmatch(entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                continue
            reason = why_keep(entry.path, cutoff, device)
            if reason is None:
                if apply:
                    try:
                        shutil.rmtree(entry.path)
                    except OSError:
                        counts["could not remove"] = counts.get("could not remove", 0) + 1
                        continue
                done += 1
                reason = gone
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def main(argv=None):
    p = argparse.ArgumentParser(description="Remove stray test folders from the temp folder once they are a week old.")
    p.add_argument("--apply", action="store_true", help="remove; without it nothing changes")
    p.add_argument("--daily", action="store_true", help="skip if a run already happened today")
    p.add_argument("--root", default="/tmp")
    p.add_argument("--days", type=int, default=DAYS)
    p.add_argument("--max", type=int, default=5000, dest="most")
    p.add_argument("--seconds", type=int, default=60)
    a = p.parse_args(argv)
    if a.days < 1:
        p.error("--days must be 1 or more")
    stamp, today = os.path.join(STATE, "tmp-sweep.stamp"), time.strftime("%Y-%m-%d")
    if a.daily:
        try:
            with open(stamp) as f:
                if f.read().strip() == today:
                    return 0
        except OSError:
            pass
        os.makedirs(STATE, exist_ok=True)
        with open(stamp, "w") as f:
            f.write(today + "\n")
    counts = sweep(a.root, a.apply, a.days, a.most, a.seconds)
    line = f"{time.strftime('%Y-%m-%d %I:%M %p')} {a.root} " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "nothing matched")
    print(line)
    if a.apply:
        os.makedirs(STATE, exist_ok=True)
        with open(os.path.join(STATE, "tmp-sweep.log"), "a") as f:
            f.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

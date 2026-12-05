#!/usr/bin/env python3
"""What a headless lane leaves behind when its engine process exits with a failure (issue #234).

lane.sh runs this after "exit <code>" is written to out.log, on every exit of every headless engine:

  lane_fail_report.py <report.md> <out.log> <exit code> <engine> [<state dir> [<work dir>]]

1. If report.md is missing or empty and the code is not 0, line 1 becomes "FAILED exit <code> | <last error line>", so lane_watch wakes the hub.
   A report the lane wrote itself is never touched, with one exception (issue #260):
1a. If the engine is "local", the code is 0 and report.md is missing or empty, line 1 becomes
   "DONE local exit 0, HEAD <short sha> (branch <name>), items 1" and a "## Proof" section holds the full path of out.log, so lane_watch wakes the hub
   on a local lane that finished (4 Dec 2026: lane local-proof exited 0 with commit 057c4e2 and left no line 1; found only in out.log). The sha and branch are
   read from <work dir> (default: the current folder), never from the engine's words. It says only that the process ended cleanly and where its
   HEAD is: the hub reads the commit before it counts the work. A report the engine wrote itself is never touched, whatever it says.
1b. If line 1 of the lane's report still starts with WORKING when the process has ended, line 1 becomes "ENDED WHILE WORKING exit <code> | was: <old line 1>"
   and the rest of the report is kept, so the hub is woken instead of a lane sitting silently dead (5 Nov 2026: two lanes ended on Claude Code's
   10-minute background wait with exit 0 and nobody knew for half an hour).
2. If the code is not 0 and out.log shows the engine is out of quota with a reset time ("RESOURCE_EXHAUSTED ... Resets in 91h56m"),
   <state dir>/engine-out/<engine>.until holds the epoch second when it resets, and `lane.sh` refuses that engine until then.

Reads out.log only (it is the engine's own output); prints nothing. Exit 0 always: a failed note must not mask the lane's own exit code.
"""
import os
import re
import stat
import subprocess
import sys
import time

ERR_RE = re.compile(r"(error|exception|exhausted|denied|refused|failed|not found|unauthor|forbidden|quota|limit|\b4\d\d\b|\b5\d\d\b)", re.I)
RESET_RE = re.compile(r"Resets? in\s+(?:(\d+)\s*d(?:ays?)?\s*)?(?:(\d+)\s*h(?:ours?)?\s*)?(?:(\d+)\s*m(?:in(?:utes?)?)?)?", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]")


def last_error_line(text):
    lines = [ANSI_RE.sub("", l).strip() for l in text.splitlines()]
    lines = [l for l in lines if l and not re.fullmatch(r"exit \d+", l)]
    for l in reversed(lines):
        if ERR_RE.search(l):
            return l[:200]
    return lines[-1][:200] if lines else "no output"


def reset_seconds(text):
    if "RESOURCE_EXHAUSTED" not in text and "quota" not in text.lower():
        return None
    m = None
    for m in RESET_RE.finditer(text):
        pass
    if not m or not any(m.groups()):
        return None
    d, h, mi = (int(g) if g else 0 for g in m.groups())
    secs = d * 86400 + h * 3600 + mi * 60
    return secs if secs > 0 else None


def end_while_working(report, num):
    """Line 1 starting WORKING when the process is gone: say so, keep the rest of the file."""
    fd = os.open(report, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, errors="replace") as f:
        body = f.read()
    first, nl, rest = body.partition("\n")
    if not first.startswith("WORKING"):
        return
    fd = os.open(report, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
    with os.fdopen(fd, "w") as f:
        f.write("ENDED WHILE WORKING exit %s | was: %s\n%s" % (num, first[:300], rest))


def head_of(workdir):
    """(short sha, branch) of the checkout the engine worked in; ("unknown", "") when git cannot say."""
    def git(*a):
        try:
            r = subprocess.run(["git", "-C", workdir] + list(a), capture_output=True, text=True, timeout=10)
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    return git("rev-parse", "--short", "HEAD") or "unknown", git("branch", "--show-current")


def done_note(outlog, workdir):
    sha, branch = head_of(workdir)
    where = " (branch %s)" % branch if branch else ""
    return ("DONE local exit 0, HEAD %s%s, items 1\n\n## Proof\n- %s (the engine's own output, ends with exit 0; "
            "written by lane_fail_report.py, not by the engine: read the commit before counting the work)\n"
            % (sha, where, os.path.abspath(outlog)))


def main(argv):
    if len(argv) < 5:
        return 0
    report, outlog, code, engine = argv[1:5]
    state = argv[5] if len(argv) > 5 else os.path.expanduser("~/.claude/state")
    workdir = argv[6] if len(argv) > 6 else os.getcwd()
    try:
        text = open(outlog, errors="replace").read()
    except OSError:
        text = ""
    try:
        # Never write through a symlink or into anything but a regular file (the lane folder is the lane's own, but the check is cheap).
        try:
            st = os.lstat(report)
            writable = stat.S_ISREG(st.st_mode) and st.st_size == 0
            flags = os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW
        except FileNotFoundError:
            writable = True
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        num = re.sub(r"\D", "", code) or "?"
        if writable and (num != "0" or engine == "local"):
            note = ("FAILED exit %s | %s\n" % (num, last_error_line(text))) if num != "0" else done_note(outlog, workdir)
            fd = os.open(report, flags, 0o644)
            with os.fdopen(fd, "w") as f:
                f.write(note)
        elif not writable and stat.S_ISREG(st.st_mode):
            end_while_working(report, num)
    except OSError:
        pass
    secs = reset_seconds(text) if re.sub(r"\D", "", code) not in ("", "0") else None
    if secs and re.fullmatch(r"[a-z]+", engine):
        try:
            d = os.path.join(state, "engine-out")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, engine + ".until"), "w") as f:
                f.write("%d\n" % (time.time() + secs))
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

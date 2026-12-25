#!/usr/bin/env python3
"""What a headless lane leaves behind when its engine process exits with a failure (issue #234).

lane.sh runs this after "exit <code>" is written to out.log, on every exit of every headless engine:

  lane_fail_report.py <report.md> <out.log> <exit code> <engine> [<state dir> [<work dir>]]

1. If report.md is missing or empty and the code is not 0, line 1 becomes "FAILED exit <code> | <last error line>", so lane_watch wakes the hub.
   A report the lane wrote itself is never touched, with one exception (issue #260):
1a. If the engine is "local", the code is 0 and report.md is missing or empty, line 1 becomes
   "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines".
   A clean process exit is not proof the local model did the work.
1b. If line 1 of the lane's report still starts with WORKING when the process has ended, line 1 becomes "ENDED WHILE WORKING exit <code> | was: <old line 1>"
   and the rest of the report is kept, so the hub is woken instead of a lane sitting silently dead (5 Nov 2026: two lanes ended on Claude Code's
   10-minute background wait with exit 0 and nobody knew for half an hour).
2. If the code is not 0 and out.log shows the engine is out of quota with a reset time ("RESOURCE_EXHAUSTED ... Resets in 91h56m"),
   <state dir>/engine-out/<engine>.until holds the epoch second when it resets, and `lane.sh` refuses that engine until then.

1c. Issue 97, item 3: a prompt.md beside report.md with a line starting "NO REPORT" says the run is a one-shot whose answer goes to out.log. A clean exit
   with no report then gets "DONE one-shot exit 0, no report asked, items 1" and a Proof line naming out.log, and a Codex run is not failed under 3 for it.

3. Issue 540 (6 Dec 2026): a Codex lane whose own sandbox could not start ("bwrap: setting up uid map: Operation not permitted") ran 0 commands,
   could not write its report, and still exited 0, so nothing flagged it for weeks. Now a run whose out.log shows that line, and a Codex run that
   exits 0 and leaves no report, count as failed: with no report of its own, line 1 becomes "FAILED exit 70 | <why>" (70, not the engine's 0), and the
   helper exits 70 so lane.sh ends the lane with 70. A report the engine wrote itself is still left alone (its exit code is still changed to 70).

Reads out.log only (it is the engine's own output); prints nothing. Exit 0 always, except 70 for the case in 3 and only when the engine's own
code was 0: a failed note must not mask the lane's own exit code, and a non-zero engine code is never replaced.
"""
import os
import re
import stat
import sys
import time

ERR_RE = re.compile(r"(error|exception|exhausted|denied|refused|failed|not found|unauthor|forbidden|quota|limit|\b4\d\d\b|\b5\d\d\b)", re.I)
RESET_RE = re.compile(r"Resets? in\s+(?:(\d+)\s*d(?:ays?)?\s*)?(?:(\d+)\s*h(?:ours?)?\s*)?(?:(\d+)\s*m(?:in(?:utes?)?)?)?", re.I)
ANSI_RE = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]")
# Only the line Codex's own sandbox prints, at the start of a line (ANSI codes removed): a good lane that quotes the phrase in its notes, a ticket or a diff
# has it mid-line or after other words and must not be failed for it.
SANDBOX_DEAD_RE = re.compile(r"^bwrap: setting up uid map\b", re.I)
SANDBOX_DEAD_CODE = "70"
WRAPPER_REFUSED = ("97", "98")   # lane_hide_secrets.sh: could not set up (97), a real secret value in the prompt or hand-off folder (98)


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


def fail_own_report(report, num, why):
    """The engine wrote a report of its own (say DONE) yet its sandbox never started: line 1 becomes FAILED, its own line 1 and the rest are kept below."""
    fd = os.open(report, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, errors="replace") as f:
        body = f.read()
    first, nl, rest = body.partition("\n")
    if first.startswith("FAILED"):
        return
    fd = os.open(report, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
    with os.fdopen(fd, "w") as f:
        f.write("FAILED exit %s | %s\n(the engine's own line 1 was: %s)\n%s" % (num, why, first[:300], rest))


NO_REPORT_RE = re.compile(r"^\s*NO REPORT\b", re.I | re.M)


def no_report_asked(report):
    """True when prompt.md, beside report.md, has a line starting "NO REPORT" (issue 97, item 3): a one-shot run whose answer goes to out.log."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(report)), "prompt.md"), errors="replace") as f:
            return bool(NO_REPORT_RE.search(f.read(200000)))
    except OSError:
        return False


def read_plain_file(path):
    """The text of out.log, or "" when it is missing or is not a plain file with a single name. This helper runs OUTSIDE the lane's wrapper (issue 74),
    and the engine can write the hand-off folder, so out.log may have been swapped for a link to a file the engine itself could not read; a link,
    a pipe or a second hard link is treated as no output rather than followed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return ""
        with os.fdopen(fd, errors="replace") as f:
            fd = -1
            return f.read()
    except OSError:
        return ""
    finally:
        if fd >= 0:
            os.close(fd)


def one_shot_note(outlog):
    return ("DONE one-shot exit 0, no report asked, items 1\n\n## Proof\n- %s (the engine's own output, ends with exit 0; "
            "written by lane_fail_report.py because the prompt said NO REPORT: read the answer there)\n" % os.path.abspath(outlog))


def _no_report(report):
    """True when report.md is missing or empty (a regular file of size 0)."""
    try:
        st = os.lstat(report)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == 0


def main(argv):
    if len(argv) < 5:
        return 0
    report, outlog, code, engine = argv[1:5]
    state = argv[5] if len(argv) > 5 else os.path.expanduser("~/.claude/state")
    workdir = argv[6] if len(argv) > 6 else os.getcwd()
    text = read_plain_file(outlog)
    engine_code = re.sub(r"\D", "", code) or "?"
    dead_line = ""
    if engine == "codex":
        # Only the colour codes are removed, never leading space: an indented line is somebody quoting the message, not Codex's own sandbox printing it.
        dead_line = next((l.rstrip() for l in (ANSI_RE.sub("", x) for x in text.splitlines()) if SANDBOX_DEAD_RE.search(l)), "")
    why = ""
    if engine_code == "0" and dead_line:
        why = "the engine's sandbox could not start, so it ran no commands: " + dead_line[:200]
    # Codex is told to write report.md; a clean exit with none means it never did the work.
    asked_none = engine_code == "0" and no_report_asked(report)
    codex_silent = engine == "codex" and engine_code == "0" and not why and not asked_none and _no_report(report)
    if codex_silent:
        why = "codex exited 0 but wrote no report.md (it ran nothing useful: read out.log)"
    if why:
        code = SANDBOX_DEAD_CODE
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
        if writable and (num != "0" or engine == "local" or asked_none):
            if engine == "local" and num == "0":
                note = "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines\n"
            elif why:
                note = "FAILED exit %s | %s\n" % (num, why)
            elif num in WRAPPER_REFUSED:
                # Issue 74: lane_hide_secrets.sh exits 97 (could not set up) or 98 (a real secret value in the prompt or hand-off folder) before the engine
                # runs, so there is no engine output; its own error line is the reason.
                note = "FAILED exit %s | the engine never started: the secret wrapper refused it (%s)\n" % (num, last_error_line(text))
            else:
                note = ("FAILED exit %s | %s\n" % (num, last_error_line(text))) if num != "0" else one_shot_note(outlog)
            fd = os.open(report, flags, 0o644)
            with os.fdopen(fd, "w") as f:
                f.write(note)
        elif not writable and stat.S_ISREG(st.st_mode):
            if why:
                fail_own_report(report, num, why)
            else:
                end_while_working(report, num)
    except OSError:
        pass
    secs = reset_seconds(text) if re.sub(r"\D", "", code) not in ("", "0") else None
    if secs and re.fullmatch(r"[a-z]+", engine):
        try:
            d = os.path.join(state, "engine-out")
            os.makedirs(d, exist_ok=True)
            fd = os.open(os.path.join(d, engine + ".until"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "w") as f:
                f.write("%d\n" % (time.time() + secs))
        except OSError:
            pass
    return int(SANDBOX_DEAD_CODE) if why else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

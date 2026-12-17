#!/usr/bin/env python3
"""Write or check line 1 of a lane's report.md. No model.

The hub reads only line 1 of report.md. A lane that types it by hand gets the time wrong or the state word wrong, and then
lane_watch.sh complains ("stamp ahead") or misses the line. This stamps the time from the clock itself and refuses a state
word the watchers do not know.

  report_line.py set FILE --state STATE --text "..."   rewrite ONLY line 1 as "STATE h:mm AM | text"; the rest of the file is kept byte for byte
  report_line.py check FILE                            check line 1 and the top section; print "ok" or one line per problem
  report_line.py now                                   print the clock as the watchers read it (12-hour, no leading zero)

States: WORKING, DONE, BLOCKED, EMPTY, QUEUE EMPTY, RECYCLE, DRAFTED, MORNING FILE READY, STEP-FOR-JONATHAN, TOWER-STEP, FAILED,
ENDED WHILE WORKING, HOURLY, STATUS, READY, QUESTION, PARKED.
PARKED is a hold until a date, on someone's word (never BLOCKED): the text must say "until <date>" in a form blocked_lanes.py reads (2026-12-16, 16 Dec,
Dec 16), because lane_watch.sh's parked_wake_check puts that date on the hub's dates list so it wakes the hub; a park with no date would wake no one.
STEP-FOR-JONATHAN needs a full https:// link in the text (lane_watch.sh step_url_check wakes the hub when it is missing), or, for a step he runs
in a terminal and that has no page (issue 202, PR 332), a command to run starting with ! and, after it, the verdict he reads (RESULT: PASS, or a bare
PASS, FAIL or OK): the same form lane_watch.sh step_url_check lets through.
The top section (line 1 up to the first heading) is meant to stay under 150 words; set warns on stderr, check fails.
A missing FILE is created holding just line 1. "set" writes only inside ~/.claude/state (state_confine.py): it runs outside the wall's sandbox by a narrow row, so any
other FILE is refused (exit 2). "check" and "now" only read.

Exit codes: 0 = ok; 1 = check found a problem; 2 = refused (bad state, no link, multi-line text, unreadable file).
Test hook: the environment variable REPORT_LINE_NOW ("9:05 AM") replaces the clock, so tests can pin the stamp.
"""
import argparse
import datetime
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python3 -I leaves the script's own folder off the path
import state_confine  # noqa: E402

# Longest first, so "QUEUE EMPTY" is not read as "EMPTY" and "ENDED WHILE WORKING" is not read as "ENDED".
STATES = [
    "WORKING", "DONE", "MERGED", "BLOCKED", "EMPTY", "QUEUE EMPTY", "RECYCLE", "DRAFTED", "MORNING FILE READY",
    "STEP-FOR-JONATHAN", "TOWER-STEP", "FAILED", "ENDED WHILE WORKING", "HOURLY", "STATUS", "READY",
    "QUESTION", "PARKED",
]
BY_LENGTH = sorted(STATES, key=len, reverse=True)
# The states that say a lane's work is finished (nothing more for it to do). Every reader that asks "is this lane finished?" uses this one
# list, so a state added here counts everywhere at once. Each is also in STATES.
FINISHED = ("DONE", "MERGED", "QUEUE EMPTY", "EMPTY")
MAX_WORDS = 150
TIME_RE = re.compile(r"(1[0-2]|0?[1-9]):[0-5][0-9] ?[AaPp][Mm]")
# Same reading as lane_watch.sh stamp_ahead_check: a time after by/until/till/deadline/due/before is a target, not the stamp.
TARGET_RE = re.compile(r"\b(?:by|until|till|deadline|due|before)[: ]+$", re.I)
STAMP_SLACK_MIN = 2
# Same reading as lane_watch.sh step_url_check (issue 202): a terminal step passes with no link when it names a command, a word starting with !
# (also in backticks, quotes or after a space), and, after that command, a verdict: capitals, a colon, a capital word, or a bare PASS, FAIL or OK.
# A command alone, a verdict alone, a verdict before the command and a trailing ! ("run it now!") do not pass.
_CMD_RE = re.compile(r"(^|[\s`\"'])![A-Za-z./~]")
_VERDICT_RE = re.compile(r"[A-Z]{3,}:\s+[A-Z]{2,}|(^|[^A-Za-z0-9_])(PASS|FAIL|OK)([^A-Za-z0-9_]|$)")


def step_has_target(text):
    """True when a STEP-FOR-JONATHAN text carries a full https:// link or is a terminal step (a ! command, then its verdict)."""
    if re.search(r"https://\S+", text):
        return True
    m = _CMD_RE.search(text)
    return bool(m and _VERDICT_RE.search(text[m.end():]))


def park_has_date(text):
    """True when a PARKED text says "until <date>" with a date blocked_lanes.py reads (the reader parked_wake_check uses)."""
    m = re.search(r"\buntil\b\W*(.*)", text, re.I)
    if not m:
        return False
    try:
        import blocked_lanes
        return blocked_lanes.date_due(m.group(1), datetime.datetime.now(blocked_lanes.ET)) is not None
    except ImportError:
        return bool(re.search(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3}|\b[A-Za-z]{3}[a-z]*\.?\s+\d{1,2}\b", m.group(1)))


def clock():
    forced = os.environ.get("REPORT_LINE_NOW")
    if forced:
        return forced
    return datetime.datetime.now().strftime("%I:%M %p").lstrip("0")


def split_state(line):
    """(state, rest) when the line starts with a known state word followed by a space or the end; else (None, line)."""
    for s in BY_LENGTH:
        if line.startswith(s) and (len(line) == len(s) or line[len(s)] in " |:"):
            return s, line[len(s):]
    return None, line


def top_section(text):
    """Line 1 and everything up to (not including) the first markdown heading line."""
    lines = text.split("\n")
    out = [lines[0]]
    for ln in lines[1:]:
        if ln.lstrip().startswith("#"):
            break
        out.append(ln)
    return "\n".join(out)


def words(text):
    return len(text.split())


def status_time(line):
    """The first time on the line that is not a target (deadline 7:00 PM), as minutes after midnight; None if there is none."""
    for m in TIME_RE.finditer(line):
        if TARGET_RE.search(line[:m.start()]):
            continue
        tok = m.group(0).replace(" ", "").upper()
        h, rest = tok.split(":")
        h, mi, ap = int(h), int(rest[:2]), rest[2:]
        if ap == "PM" and h != 12:
            h += 12
        if ap == "AM" and h == 12:
            h = 0
        return h * 60 + mi
    return None


def read(path):
    try:
        return Path(path).read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        print("cannot read %s: %s" % (path, e), file=sys.stderr)
        sys.exit(2)


def cmd_set(args):
    # 13 Dec 2026: with the wall's sandbox on, "set" runs outside it by a narrow row (the sandbox keeps ~/.claude/state read-only), so it must write only there.
    if not state_confine.require(args.file, "report_line.py set"):
        return 2
    state = args.state.strip().upper()
    if state not in STATES:
        print("unknown state %r; use one of: %s" % (args.state, ", ".join(STATES)), file=sys.stderr)
        return 2
    text = args.text.strip()
    if "\n" in text or "\r" in text:
        print("--text must be one line", file=sys.stderr)
        return 2
    if state == "STEP-FOR-JONATHAN" and not step_has_target(text):
        print("STEP-FOR-JONATHAN needs the full https:// link of the page in --text, or a terminal step: a !command, then the verdict he reads (RESULT: PASS)", file=sys.stderr)
        return 2
    if state == "PARKED" and not park_has_date(text):
        print("PARKED needs 'until <date>' in --text, a date the watcher reads (2026-12-16, 16 Dec or Dec 16); with no date nothing wakes the hub, so say BLOCKED with Takes it, Moves it and Re-check instead", file=sys.stderr)
        return 2
    line = "%s %s" % (state, clock())
    if text:
        line += " | " + text
    old = read(args.file)
    rest = "" if old is None else (old.split("\n", 1)[1] if "\n" in old else "")
    new = line + "\n" + rest if (old is None or "\n" in old) else line + "\n"
    target = Path(args.file)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".report-line-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        if target.exists():
            os.chmod(tmp, target.stat().st_mode & 0o7777)
        os.replace(tmp, target)
    except OSError as e:
        print("cannot write %s: %s" % (args.file, e), file=sys.stderr)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return 2
    n = words(top_section(new))
    if n > MAX_WORDS:
        print("warning: the top section is %d words; keep it under %d (move detail below a heading)" % (n, MAX_WORDS), file=sys.stderr)
    print(line)
    return 0


def cmd_check(args):
    text = read(args.file)
    if text is None:
        print("no such file: %s" % args.file)
        return 1
    first = text.split("\n", 1)[0]
    out = []
    state, _ = split_state(first)
    if state is None:
        out.append("line 1 does not start with a known state word")
    if not TIME_RE.search(first):
        out.append("line 1 has no h:mm AM/PM time")
    else:
        st = status_time(first)
        if st is not None:
            mtime = datetime.datetime.fromtimestamp(Path(args.file).stat().st_mtime)
            if st - (mtime.hour * 60 + mtime.minute) > STAMP_SLACK_MIN:
                out.append("line 1 time is more than %d minutes ahead of the file's last change" % STAMP_SLACK_MIN)
    if state == "PARKED" and not park_has_date(split_state(first)[1]):
        out.append("PARKED line 1 has no 'until <date>' the watcher can read")
    if state == "STEP-FOR-JONATHAN" and not step_has_target(first):
        out.append("STEP-FOR-JONATHAN line 1 has no https:// link and is not a terminal step (a !command, then its verdict)")
    n = words(top_section(text))
    if n > MAX_WORDS:
        out.append("top section is %d words, over %d" % (n, MAX_WORDS))
    if out:
        print("\n".join(out))
        return 1
    print("ok")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("file")
    s.add_argument("--state", required=True)
    s.add_argument("--text", default="")
    c = sub.add_parser("check")
    c.add_argument("file")
    sub.add_parser("now")
    args = ap.parse_args(argv)
    if args.cmd == "now":
        print(clock())
        return 0
    return cmd_set(args) if args.cmd == "set" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())

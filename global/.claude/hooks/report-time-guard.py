#!/usr/bin/env python3
"""Refuse a hand-typed clock time on line 1 of a lane's report.md (issue 123, piece 3).

Line 1 of ~/.claude/state/lanes/<lane>/report.md is the hub's wake line. The time on it must be the time the line was
written, and a lane that types one by hand gets it wrong (a stamp from memory, a guess, a copy of an old line): lane_watch.sh
then reads a stale or future time. `python3 ~/.claude/scripts/report_line.py set <report.md> --state STATE --text "..."` reads
the clock itself and stamps the time, so a lane never needs to type one.

PreToolUse hook on Write, Edit and MultiEdit. It works out what line 1 of a report.md would be after the call and refuses when
that line is new (it differs from the line already in the file) and holds a 12-hour clock time the lane typed. An Edit with an
empty old_string on a missing or empty file creates the file, so it is judged like a Write. A time is NOT counted when it is a
target (after by, until, till, deadline, due or before: "window opens until 6:00 PM") or when it sits right after an opening
quote mark (a quoted message or a log line). Same reading of a time as report_line.py (its TIME_RE and TARGET_RE; a test keeps
the two in step). The path is matched as given, with . and .. folded, and with symlinks followed. Bash writes are not looked at:
report_line.py is a Bash call and does the stamping.

Exit 2 with the reason on stderr refuses; exit 0 allows. This is a slip guard, not a security boundary, so a payload it cannot
read is allowed. Off switch: REPORT_TIME_GUARD=off.
"""
import json
import os
import re
import sys

# Same reading as report_line.py (TIME_RE, TARGET_RE); test_report_time_guard.py checks they have not drifted.
TIME_RE = re.compile(r"(1[0-2]|0?[1-9]):[0-5][0-9] ?[AaPp][Mm]")
TARGET_RE = re.compile(r"\b(?:by|until|till|deadline|due|before)[: ]+$", re.I)
QUOTED_RE = re.compile("[\"'`‘’“”]\\s*$")
OPENING = "‘“"  # curly marks say which they are; the plain " ' ` open a quote when an odd number of them came before
CLOSING = "’”"
REPORT_RE = re.compile(r"(?:^|/)lanes/[^/]+/report\.md$")
WHY = (
    "line 1 of report.md gets its time from the clock, not from you: run "
    "python3 ~/.claude/scripts/report_line.py set <report.md> --state STATE --text \"...\" (it stamps the time itself)."
)


def is_quoted(before):
    """The time sits right after an OPENING quote mark (a closing one, as in "item 2" 3:15 PM, does not count)."""
    m = QUOTED_RE.search(before)
    if not m:
        return False
    mark = m.group(0).strip()
    if mark in OPENING:
        return True
    if mark in CLOSING:
        return False
    return before.count(mark) % 2 == 1


def typed_time(line):
    """The first clock time on the line that is not a target and not quoted, or None."""
    for m in TIME_RE.finditer(line):
        before = line[:m.start()]
        if TARGET_RE.search(before) or is_quoted(before):
            continue
        return m.group(0)
    return None


def first_line(text):
    return text.split("\n", 1)[0].rstrip("\r")


def current_text(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def after_edit(text, old, new, replace_all):
    if not isinstance(old, str) or not isinstance(new, str):
        return None
    if old == "":
        # an empty old_string makes a new file (or fills an empty one); on a file with text it fails
        return new if text.strip() == "" else None
    if old not in text or (not replace_all and text.count(old) > 1):
        return None  # the edit itself will fail, so there is nothing to judge
    return text.replace(old, new) if replace_all else text.replace(old, new, 1)


def new_line_one(tool, args, current):
    """Line 1 of the file as it will be after the call; None when it cannot be told (let the tool run).
    current is the file's text now, None when there is no such file (an Edit then starts from an empty file)."""
    if tool == "Write":
        content = args.get("content")
        return first_line(content) if isinstance(content, str) else None
    text = "" if current is None else current
    if tool == "Edit":
        text = after_edit(text, args.get("old_string"), args.get("new_string"), bool(args.get("replace_all")))
        return None if text is None else first_line(text)
    if tool == "MultiEdit":
        for edit in args.get("edits") or []:
            if not isinstance(edit, dict):
                return None
            text = after_edit(text, edit.get("old_string"), edit.get("new_string"), bool(edit.get("replace_all")))
            if text is None:
                return None
        return first_line(text)
    return None


def is_report(path):
    """A lane's report.md under any spelling of its path: as given, with . and .. folded, or with symlinks followed."""
    for p in (path, os.path.normpath(path), os.path.realpath(path)):
        if REPORT_RE.search(p.replace("\\", "/")):
            return True
    return False


def check(payload):
    """Return a refusal reason, or None to allow."""
    if os.environ.get("REPORT_TIME_GUARD", "").lower() == "off":
        return None
    tool = payload.get("tool_name", "")
    if tool not in ("Write", "Edit", "MultiEdit"):
        return None
    args = payload.get("tool_input") or {}
    path = args.get("file_path")
    if not isinstance(path, str) or not is_report(path):
        return None
    current = current_text(path)
    line = new_line_one(tool, args, current)
    if line is None:
        return None
    if current is not None and first_line(current) == line:
        return None  # line 1 is not being changed
    found = typed_time(line)
    if found is None:
        return None
    return "line 1 of %s would hold a time you typed (%s). %s" % (os.path.basename(os.path.dirname(path)) + "/report.md", found, WHY)


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("report-time-guard", rule, payload)
    except Exception:
        pass


def main():
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        reason = check(payload)
    except Exception:
        return 0
    if reason:
        record_guard_refusal(payload, "typed-time")
        print("BLOCKED: " + reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

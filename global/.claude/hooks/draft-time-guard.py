#!/usr/bin/env python3
"""Refuse a Gmail draft whose "<machine> hub, <time> Eastern" sign-off has the wrong time (issue 13).

The hub signs the notes it leaves for Hatch or Voyager with a time ("NX-01 hub, 10:35 PM Eastern"). Typed from memory it came out
wrong again and again (a minute or more behind, and once the word TIME left in place), and each draft had to be deleted and
written again. A rule to read the clock does not hold, so this reads it.

PreToolUse hook on mcp__claude_ai_Gmail__create_draft and update_draft. It reads `body` and `htmlBody` (tags removed, entities
decoded), finds the sign-offs of the form "NX-01 hub, <text> Eastern" or "NCC-74656 hub, <text> Eastern", reads only the LAST one
(the real signature: a note that quotes an earlier note, or an update that re-saves the old body, carries older stamps higher up),
and refuses when the text holds no 12-hour time ("Thu 17 Dec 10:35 PM" is fine), or when the time is ahead of the New York clock or more than one minute behind it. The message says
the correct time. A draft with no such sign-off is not touched ("NX-01 hub, please look" is prose: the word Eastern must follow).

Exit 2 with the reason on stderr refuses; exit 0 allows. This is a slip guard, not a security boundary, so a payload it cannot
read is allowed, and so is a draft when the New York clock cannot be read (no time-zone database): it never stops mail on its
own fault. check() takes the clock as an argument so a test never reads the real time.

Also provides CLI functions for time parsing used by lane.sh --send:
  python3 draft-time-guard.py clock        -> "9:05 AM"
  python3 draft-time-guard.py minutes      -> 545
  python3 draft-time-guard.py stamp        -> "Thu 17 Dec 9:05 AM"
  python3 draft-time-guard.py parse "9:05 AM" -> 545
"""
import html
import importlib.util
import json
import os
import re
import sys
from datetime import datetime

DRAFT_TOOLS = ("mcp__claude_ai_Gmail__create_draft", "mcp__claude_ai_Gmail__update_draft")
SIGNOFF_RE = re.compile(r"\b(NX-01|NCC-74656) hub,([^\n]{0,40}?)Eastern")
TIME_RE = re.compile(r"(1[0-2]|0?[1-9]):([0-5][0-9]) ?([AaPp])[Mm]")
BLOCK_TAG_RE = re.compile(r"</?(?:p|div|br|li|ul|ol|tr|h[1-6]|blockquote)\b[^>]*>", re.I)
TAG_RE = re.compile(r"<[^>]*>")
MAX_BEHIND = 1


def _get_now():
    """Get the current Eastern time, or a fake time if FAKE_EASTERN_TIME is set."""
    fake = os.environ.get("FAKE_EASTERN_TIME")
    if fake:
        try:
            return datetime.strptime(fake, "%Y-%m-%d %H:%M")
        except Exception:
            pass
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        return None


def clock(now):
    """12-hour time with no leading zero, as the sign-offs write it ("9:05 AM")."""
    return "%d:%02d %s" % (now.hour % 12 or 12, now.minute, "AM" if now.hour < 12 else "PM")


def eastern_now():
    """The New York clock, or None when the time-zone database is not there."""
    return _get_now()


def eastern_clock():
    """Return current Eastern time in 12-hour format (e.g., "9:05 AM")."""
    now = _get_now()
    if now is None:
        return None
    return clock(now)


def eastern_minutes():
    """Return current Eastern time as minutes since midnight (0-1439)."""
    now = _get_now()
    if now is None:
        return None
    return now.hour * 60 + now.minute


def eastern_stamp():
    """Return current Eastern date and time for stamping (e.g., "Thu 17 Dec 9:05 AM")."""
    now = _get_now()
    if now is None:
        return None
    month = now.strftime("%b")
    day = now.day
    hour = now.hour % 12 or 12
    minute = now.minute
    ampm = "AM" if now.hour < 12 else "PM"
    return f"{now.strftime('%a')} {day} {month} {hour}:{minute:02d} {ampm}"


def minutes_of(match):
    hour = int(match.group(1)) % 12 + (12 if match.group(3).lower() == "p" else 0)
    return hour * 60 + int(match.group(2))


def time_to_minutes(time_str):
    """Convert a 12-hour time string (e.g., "9:05 AM") to minutes since midnight."""
    m = TIME_RE.search(time_str)
    if not m:
        return None
    return minutes_of(m)


def text_of(args):
    parts = []
    for key in ("body", "htmlBody"):
        value = args.get(key)
        if isinstance(value, str):
            parts.append(html.unescape(TAG_RE.sub("", BLOCK_TAG_RE.sub("\n", value))).replace("\xa0", " "))
    return "\n".join(parts)


def check(payload, now=None):
    """Return a deny reason, or None to allow. `now` is the New York clock (read here when not given)."""
    if payload.get("tool_name") not in DRAFT_TOOLS:
        return None
    args = payload.get("tool_input")
    if not isinstance(args, dict):
        return None
    sign_offs = list(SIGNOFF_RE.finditer(text_of(args)))[-1:]
    if not sign_offs:
        return None
    if now is None:
        now = eastern_now()
    right = "the time now is %s Eastern" % clock(now) if now else "read the clock with date before stamping"
    how = "Stamp it with date '+%-I:%M %p' in America/New_York in the same command that writes the draft."
    here = now.hour * 60 + now.minute if now else None
    for m in sign_offs:
        typed = m.group(2).strip()
        t = TIME_RE.search(typed)
        if not t:
            return "the sign-off \"%s hub, %s Eastern\" has no time in it; %s. %s" % (m.group(1), typed, right, how)
        if here is None:
            continue
        behind = (here - minutes_of(t)) % 1440
        if behind > MAX_BEHIND:
            direction = "ahead of" if behind > 720 else "behind"
            return ("the sign-off \"%s hub, %s Eastern\" is %s the clock (%s); one minute behind is the most allowed, never ahead. %s"
                    % (m.group(1), typed, direction, right, how))
    return None


def record_guard_refusal(payload, rule):
    try:
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("draft-time-guard", rule, payload)
    except Exception:
        pass


def main():
    # CLI mode for time parsing (used by lane.sh --send)
    if len(sys.argv) > 1 and sys.argv[1] in ("clock", "minutes", "stamp", "parse"):
        cmd = sys.argv[1]
        if cmd == "clock":
            result = eastern_clock()
            if result is None:
                sys.exit(1)
            print(result)
            return 0
        elif cmd == "minutes":
            result = eastern_minutes()
            if result is None:
                sys.exit(1)
            print(result)
            return 0
        elif cmd == "stamp":
            result = eastern_stamp()
            if result is None:
                sys.exit(1)
            print(result)
            return 0
        elif cmd == "parse":
            if len(sys.argv) < 3:
                sys.exit(1)
            result = time_to_minutes(sys.argv[2])
            if result is None:
                sys.exit(1)
            print(result)
            return 0

    # Hook mode (original behavior)
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
    except Exception:
        return 0
    try:
        reason = check(payload)
    except Exception:
        return 0
    if reason:
        record_guard_refusal(payload, "wrong-time-stamp")
        print("BLOCKED: draft time stamp: " + reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

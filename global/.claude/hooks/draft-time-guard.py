#!/usr/bin/env python3
"""Refuse a Gmail draft whose "<machine> hub, <time> Eastern" sign-off has the wrong time (issue 13).

The hub signs the notes it leaves for Hatch or Voyager with a time ("NX-01 hub, 10:35 PM Eastern"). Typed from memory it came out
wrong again and again (a minute or more behind, and once the word TIME left in place), and each draft had to be deleted and
written again. A rule to read the clock does not hold, so this reads it.

PreToolUse hook on mcp__claude_ai_Gmail__create_draft and update_draft. It reads `body` and `htmlBody` (tags removed, entities
decoded), finds the sign-offs of the form "NX-01 hub, <text> Eastern" or "NCC-74656 hub, <text> Eastern", reads only the LAST one in each of the two fields
(the real signature: a note that quotes an earlier note, or an update that re-saves the old body, carries older stamps higher up),
and refuses when the text holds no 12-hour time ("Thu 17 Dec 10:35 PM" is fine), or when the time is ahead of the New York clock or more than one minute behind it. The message says
the correct time. A draft with no such sign-off is not touched ("NX-01 hub, please look" is prose: the word Eastern must follow).

Exit 2 with the reason on stderr refuses; exit 0 allows. This is a slip guard, not a security boundary, so a payload it cannot
read is allowed, and so is a draft when the New York clock cannot be read (no time-zone database): it never stops mail on its
own fault. check() takes the clock as an argument so a test never reads the real time.

lane.sh --send uses this same parser (issue 13, second half), through two commands, so there is one parser and no second copy in bash:
  python3 -I draft-time-guard.py send-check [--now "YYYY-MM-DD HH:MM"] < text   exit 2 + reason on stderr, or exit 0
  python3 -I draft-time-guard.py stamp [--now "YYYY-MM-DD HH:MM"]               "Thu 17 Dec 1:05 PM" (exit 1: clock unreadable)
send-check refuses only what check() refuses: a "<machine> hub, <time> Eastern" sign-off that ENDS the message (nothing but space after
it) with the wrong time. A sign-off that is quoted or followed by more text ("Your report said \"NCC-74656 hub, 1:10 PM Eastern\"") is
somebody's old note, not the clock claim, so it passes; so does every deadline, window and plain "it is 3 PM" (a false refusal costs more
than a missed stamp). --now exists for the tests only and is read from the command line alone: no environment variable ever sets the
clock, so nothing a session can export steers the live Gmail hook (a guard that a plain variable can steer is a hole). "--now none"
stands for a clock that cannot be read.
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
OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}"}
TIME_RE = re.compile(r"(?<![\d:])(1[0-2]|0?[1-9]):([0-5][0-9]) ?([AaPp])[Mm]")
BLOCK_TAG_RE = re.compile(r"</?(?:p|div|br|li|ul|ol|tr|h[1-6]|blockquote)\b[^>]*>", re.I)  # a line break, so a sign-off starts a line
TAG_RE = re.compile(r"<[^>]*>")
MAX_BEHIND = 1  # minutes; a stamp ahead of the clock is never allowed


def clock(now):
    """12-hour time with no leading zero, as the sign-offs write it ("9:05 AM")."""
    return "%d:%02d %s" % (now.hour % 12 or 12, now.minute, "AM" if now.hour < 12 else "PM")


def eastern_now():
    """The New York clock, or None when the time-zone database is not there."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        return None


def eastern_stamp(now):
    """The stamp lane.sh --send adds: "Thu 17 Dec 1:05 PM" (12-hour, Eastern, no leading zero)."""
    return "%s %d %s %s" % (now.strftime("%a"), now.day, now.strftime("%b"), clock(now))


def minutes_of(match):
    hour = int(match.group(1)) % 12 + (12 if match.group(3).lower() == "p" else 0)
    return hour * 60 + int(match.group(2))


def texts_of(args):
    """The plain text of each of body and htmlBody that is set: each carries its own signature, so each is checked."""
    parts = []
    for key in ("body", "htmlBody"):
        value = args.get(key)
        if isinstance(value, str):
            parts.append(html.unescape(TAG_RE.sub("", BLOCK_TAG_RE.sub("\n", value))).replace("\xa0", " "))
    return parts


def check(payload, now=None):
    """Return a deny reason, or None to allow. `now` is the New York clock (read here when not given)."""
    if payload.get("tool_name") not in DRAFT_TOOLS:
        return None
    args = payload.get("tool_input")
    if not isinstance(args, dict):
        return None
    # only the last one in each field is the real signature
    sign_offs = [m for text in texts_of(args) for m in list(SIGNOFF_RE.finditer(text))[-1:]]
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


def send_check(text, now):
    """lane.sh --send: a deny reason, or None. `now` is the New York clock (None: unreadable, so nothing is refused).
    Only a sign-off that ends the message (a final period or "!" after it is still the end) is a claim about the current time.
    A sign-off the hub put in brackets, "(NX-01 hub, 10:33 PM Eastern)", still ends the message: the closing bracket after it counts as the end
    only when the sign-off itself opens with that bracket, so a bracketed remark about somebody else's sign-off stays quoted."""
    body = "\n".join(texts_of({"body": text}))
    sign_offs = list(SIGNOFF_RE.finditer(body))[-1:]
    if not sign_offs:
        return None
    tail = body[sign_offs[0].end():].strip(" \t\r\n.!")
    opener = body[:sign_offs[0].start()].rstrip(" \t")[-1:]
    if tail and not (opener in OPEN_TO_CLOSE and not tail.strip(" \t\r\n.!)]}")):  # one or more closing brackets, however many
        return None
    if now is None:
        return None  # no clock to compare with: let it through
    return check({"tool_name": DRAFT_TOOLS[0], "tool_input": {"body": text}}, now)


def cli_now(argv):
    """(ok, now) from the --now test argument: absent -> the real clock, "none" -> unreadable, else "YYYY-MM-DD HH:MM"."""
    if "--now" not in argv:
        return True, eastern_now()
    given = argv[argv.index("--now") + 1] if argv.index("--now") + 1 < len(argv) else ""
    if given == "none":
        return True, None
    try:
        return True, datetime.strptime(given, "%Y-%m-%d %H:%M")
    except ValueError:
        return False, None


def cli(argv):
    ok, now = cli_now(argv)
    if not ok:
        print("--now takes \"YYYY-MM-DD HH:MM\" or none", file=sys.stderr)
        return 64
    if argv[0] == "stamp":
        if now is None:
            return 1
        print(eastern_stamp(now))
        return 0
    reason = send_check(sys.stdin.read(), now)
    if reason:
        print("refusing: this message's sign-off is wrong: " + reason, file=sys.stderr)
        return 2
    return 0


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
    if len(sys.argv) > 1 and sys.argv[1] in ("send-check", "stamp"):
        return cli(sys.argv[1:])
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

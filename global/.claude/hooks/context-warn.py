#!/usr/bin/env python3
"""Warn the hub before its context reaches the hand-off line (30% free: 257K tokens of the 367K where it auto-compacts; Jonathan, 27 Dec 2026).

The hub (cwd = ~/repos) gets a short "Hub context: NNNK of 367K" line once per prompt, plus three tiers.
The line comes with the UserPromptSubmit event; a PostToolUse call prints it only when no prompt event has shown it in this session
(a resumed session's first tool call), because every print lands in the hub's own context (issue 224, 5 Nov 2026: it printed after
every tool call). A tier warning still arrives on whichever event first sees the crossing, with the line above it.
All come from absolute token counts, not percentages of an auto-compaction window:
  - AFA_HANDOFF_FRESH_K (default 200): from this size on, a warning that no hub-handoff-*.md newer than 30 minutes exists in the state
    folder (silent when one does), repeated at most every 10 minutes until the file is there (issue 227: three sessions on 4 Nov reached
    the hand-off line with no running file);
  - AFA_HANDOFF_START_K (default 230): "start the running hand-off file now", once per session;
  - hand-off line minus 20K (237K by default): "start wrapping up", once per session;
  - AFA_HANDOFF_K (default 257): "write the hand-off now, no new work" (then wait for /clear and /prep in the same window) with the marker to touch,
    on the call that first sees the crossing, then with every prompt and on every 10th tool call
    between prompts (it printed after every tool call until 12 Nov 2026, which added text exactly
    when the window was fullest; lane-watch-guard.py lets the session stop once
    ~/.claude/state/hub-handed-off.<session id> exists and a fresh hub-handoff-*.md does).
A setting that is not a positive whole number falls back to its default. Lanes (any other cwd) see nothing.

A --size <transcript> mode prints the latest context size in tokens and exits
(exit 1, no traceback, when the file is missing, unreadable or has no usage).
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

READ_LIMIT = 512 * 1024
# His line, 27 Dec 2026: "At 30% free, write the hand-off". The status line's free figure is of 367K usable, so 30% free is 256.9K used.
DEFAULT_HANDOFF_K = 257
DEFAULT_HANDOFF_START_K = 230
DEFAULT_HANDOFF_FRESH_K = 200
FRESH_HANDOFF_SECS = 30 * 60   # a hand-off file touched within this long counts as the running one
NAG_EVERY_SECS = 10 * 60       # the no-file warning repeats at most this often
EARLY_MARGIN_K = 20  # the early warning comes this many thousand tokens before the hand-off line
HANDOFF_REPEAT_CALLS = 10      # past the line, the hand-off warning rides every prompt and every this-many-th tool call between prompts


def get_setting(env_var, default):
    """Read a setting from environment; a bad value falls back to the default."""
    try:
        value = int(os.environ.get(env_var, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def handoff_warning_due(count_file, is_prompt):
    """True when this call should carry the hand-off warning. The file holds the tool calls since the last one."""
    calls = 0
    due = is_prompt
    if not due:
        try:
            calls = int(count_file.read_text(encoding="ascii").strip()) + 1
            due = calls < 1 or calls >= HANDOFF_REPEAT_CALLS
        except (OSError, ValueError):
            due = True
    try:
        count_file.parent.mkdir(parents=True, exist_ok=True)
        count_file.write_text("0" if due else str(calls), encoding="ascii")
    except OSError:
        return True
    return due


def has_fresh_handoff(state_dir, now):
    try:
        for path in state_dir.glob("hub-handoff-*.md"):
            try:
                if now - path.stat().st_mtime <= FRESH_HANDOFF_SECS:
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def latest_context_size(transcript_path):
    with open(transcript_path, "rb") as transcript:
        transcript.seek(0, os.SEEK_END)
        end = transcript.tell()
        transcript.seek(max(0, end - READ_LIMIT))
        data = transcript.read(READ_LIMIT)

    for line in reversed(data.splitlines()):
        try:
            entry = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        message = entry.get("message")
        if isinstance(message, dict) and message.get("model") == "<synthetic>":
            continue
        usage = message.get("usage") if isinstance(message, dict) else None
        if not isinstance(usage, dict):
            continue
        fields = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        values = [usage.get(field, 0) for field in fields]
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values):
            continue
        return sum(values)
    return None


def main():
    # Check for --size mode first (doesn't need stdin payload)
    if len(sys.argv) == 3 and sys.argv[1] == "--size":
        transcript_path = sys.argv[2]
        try:
            size = latest_context_size(transcript_path)
        except OSError:
            return 1
        if size is not None:
            print(size)
            return 0
        return 1

    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        # A lane started in the hub's folder is not the hub (issue 75): lane.sh marks every lane with AFA_LANE, and a lane has its own recycle line
        # and its own figure (lane.sh --ctx), so it gets none of the hub's lines.
        if os.environ.get("AFA_LANE"):
            return 0
        hub_dir = Path(os.path.expanduser(os.environ.get("AFA_HUB_DIR", "~/repos"))).resolve()
        cwd = Path(payload["cwd"]).resolve()
        if cwd != hub_dir:
            return 0

        session_id = payload["session_id"]
        transcript_path = payload["transcript_path"]
        if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", session_id):
            return 0
        if not isinstance(transcript_path, str):
            return 0

        handoff_k = get_setting("AFA_HANDOFF_K", DEFAULT_HANDOFF_K)
        handoff_start_k = get_setting("AFA_HANDOFF_START_K", DEFAULT_HANDOFF_START_K)
        early_k = max(handoff_k - EARLY_MARGIN_K, 1)
        thresholds_k = sorted({handoff_start_k, early_k, handoff_k})
        size = latest_context_size(transcript_path)
        if size is None:
            return 0

        tokens_k = (size + 500) // 1000
        message = f"Hub context: {tokens_k}K of 367K"

        state_dir = Path(os.path.expanduser(os.environ.get("AFA_STATE_DIR", "~/.claude/state")))
        if size < handoff_k * 1000:
            # Back under the line (a cleared or compacted session): the next crossing warns at once.
            try:
                (state_dir / ("context-handoff-calls." + session_id)).unlink(missing_ok=True)
            except OSError:
                pass
        stamp = state_dir / ("context-warn." + session_id)
        # Once per prompt: UserPromptSubmit always shows the line and leaves a mark; PostToolUse shows it only when there is no mark yet.
        line_mark = state_dir / ("context-line." + session_id)
        is_prompt = payload.get("hook_event_name") == "UserPromptSubmit"
        show_line = is_prompt or not line_mark.exists()
        if show_line:
            try:
                state_dir.mkdir(parents=True, exist_ok=True)
                line_mark.write_text("1", encoding="ascii")
            except OSError:
                pass
        # No running hand-off file yet: say so from the fresh-file point on, at most every 10 minutes (the hand-off tier already says it past that).
        note = None
        fresh_k = get_setting("AFA_HANDOFF_FRESH_K", DEFAULT_HANDOFF_FRESH_K)
        if fresh_k * 1000 <= size < handoff_k * 1000 and not has_fresh_handoff(state_dir, time.time()):
            nag = state_dir / ("context-nohandoff." + session_id)
            try:
                due = time.time() - nag.stat().st_mtime >= NAG_EVERY_SECS
            except OSError:
                due = True
            if due:
                try:
                    state_dir.mkdir(parents=True, exist_ok=True)
                    nag.write_text("1", encoding="ascii")
                except OSError:
                    pass
                note = (
                    f"Hub context {tokens_k}K and no hub-handoff-*.md newer than 30 minutes: start this session's running hand-off file now "
                    "(copy the open items from the newest ~/.claude/state/hub-handoff-*.md into hub-handoff-<date>-<HHMM>.md)."
                )
        # Reset the stamp when below the lowest warning point
        if size < min(thresholds_k) * 1000:
            stamp.unlink(missing_ok=True)
            if not show_line and not note:
                return 0
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": payload.get("hook_event_name"),
                    "additionalContext": message + ("\n" + note if note else ""),
                }
            }))
            return 0

        # Find the highest threshold we've crossed
        threshold_k = max((value for value in thresholds_k if size >= value * 1000), default=0)
        try:
            warned = int(stamp.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            warned = 0

        extra = None
        if threshold_k > warned and threshold_k < handoff_k:
            if threshold_k == handoff_start_k:
                extra = (
                    f"Hub context {tokens_k}K: start the running hand-off file now "
                    f"(~/.claude/state/hub-handoff-<date>-<HHMM>.md)."
                )
            elif threshold_k == early_k:
                extra = (
                    f"Context is at {tokens_k}K tokens. Hand-off line is {handoff_k}K: "
                    "start wrapping up. Finish the step in hand, answer any open receptionist "
                    "questions and run /session-prime."
                )
            stamp.parent.mkdir(parents=True, exist_ok=True)
            stamp.write_text(str(threshold_k), encoding="ascii")

        # Past the line the hand-off warning comes with every prompt, on the tool call that first sees the crossing, and then on every
        # HANDOFF_REPEAT_CALLS-th tool call. A count that cannot be read or written means warn.
        if threshold_k >= handoff_k and handoff_warning_due(state_dir / ("context-handoff-calls." + session_id), is_prompt):
            extra = (
                f"Hub context {tokens_k}K, past the hand-off line: write the hand-off now, no new work. Tell Jonathan it is ready and wait "
                f"for him to type /clear and /prep in this window; lanes and the watch keep running. "
                f"Only when he is away and hub-next.sh shows the new hub up: touch ~/.claude/state/hub-handed-off.{session_id}"
            )

        if note:
            extra = (extra + "\n" + note) if extra else note

        if extra:
            message += "\n" + extra
        elif not show_line:
            return 0

        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": payload.get("hook_event_name"),
                "additionalContext": message,
            }
        }))
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())

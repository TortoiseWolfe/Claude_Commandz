#!/usr/bin/env python3
"""Claude Code PreToolUse hook (Write, Edit, MultiEdit): refuse a hub hand-off that fails handoff_check.py --hub.

Workspace ticket 96: the 111 November hub hand-offs averaged 10 KB, a lesson written in one reaches a single later
session, and the hub's own check only warned. This hook turns the warning into a refusal: a Write to
~/.claude/state/hub-handoff-*.md whose text is over 6 KB, lacks the Done, Waiting and Lanes headings, or carries a
Lessons heading is stopped, and the reason is the check's own one line.

An Edit or MultiEdit is judged on the text it would leave behind, and is let through when the part the
limit counts shrinks (cutting an old over-long hand-off down in steps must stay possible) or only question lines change,
unless it removes the last numbered question line (issue 792). Any other file passes. Reads the check from
~/.claude/scripts/handoff_check.py; if that or anything else is wrong the hook allows the call and says so on stderr.

The gate (1 Jan 2027): once context-warn.py has written ~/.claude/state/hub-gate.<this session's id>, the hub takes on nothing
new, so Agent and Workflow calls are refused too (lanes and orders are refused by lane.sh itself). An emergency (the release at
risk, an outage, a security problem) goes through when the call's description or prompt starts with "EMERGENCY:". The settings
entry must match "Write|Edit|MultiEdit|Agent|Task|Workflow" (install_hub_handoff_guard.py); a lane has its own session id and is
never gated.

block: reason on stderr, exit 2.  allow: exit 0.  Off switch: HUB_HANDOFF_GUARD=off.
Tests: global/.claude/hooks/tests/test_hub_handoff_guard.py (temporary HOME).
"""
import fnmatch
import importlib.util
import json
import os
import sys
from pathlib import Path


def load_check():
    path = Path.home() / ".claude/scripts/handoff_check.py"
    spec = importlib.util.spec_from_file_location("handoff_check_for_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def is_hub_handoff(file_path):
    state = (Path.home() / ".claude/state").resolve()
    try:
        p = Path(file_path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return p.parent == state and fnmatch.fnmatch(p.name, "hub-handoff-*.md")


NEW_WORK_TOOLS = ("Agent", "Task", "Workflow")


def gate_refusal(payload):
    """The reason a gated hub may not start this, or None."""
    tool = payload.get("tool_name")
    sid = payload.get("session_id")
    if tool not in NEW_WORK_TOOLS or os.environ.get("AFA_LANE") or not isinstance(sid, str) or "/" in sid:
        return None
    state = Path(os.environ.get("AFA_STATE_DIR") or Path.home() / ".claude/state")   # the folder context-warn.py writes to
    if not (state / ("hub-gate." + sid)).exists():
        return None
    tin = payload.get("tool_input") or {}
    if any(str(tin.get(key, "")).startswith("EMERGENCY:") for key in ("description", "prompt")):
        return None
    return ("hub-handoff-guard: the gate is closed (this session is at its hand-off line), so the hub starts no new "
            + str(tool) + ". Write the hand-off file, end with /clear and /prep, each on its own line. A real emergency (release, "
            "outage, security) starts its description with EMERGENCY:")


def result_text(tool, tin, current):
    """The text the file would hold after the call, or None when it cannot be worked out."""
    if tool == "Write":
        content = tin.get("content")
        return content if isinstance(content, str) else None
    edits = tin.get("edits") if tool == "MultiEdit" else [tin]
    if current is None or not isinstance(edits, list):
        return None
    text = current
    for e in edits:
        old, new = e.get("old_string"), e.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or old not in text:
            return None
        text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
    return text


def decide(payload):
    """The refusal reason, or None to allow."""
    tool = payload.get("tool_name")
    tin = payload.get("tool_input") or {}
    if tool not in ("Write", "Edit", "MultiEdit") or not is_hub_handoff(tin.get("file_path", "")):
        return None
    path = Path(tin["file_path"]).expanduser()
    try:
        current = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        current = None
    text = result_text(tool, tin, current)
    if text is None:
        return None
    check = load_check()
    # a live handoff_check.py from before issue 792 takes no path; calling it the old way keeps the other checks on
    extra = {"path": path.resolve(), "before": current} if hasattr(check, "count_questions") else {}
    code, found = check.problems(text, check.HUB_MAX_BYTES, hub=True, **extra)
    if not code:
        return None
    if tool != "Write" and current is not None:
        # cutting a bad file down in steps passes, as does a change to question lines alone, measured the way the limit is
        # (marking a question done moves its text into the counted part); never an edit that takes the last question out
        counted = getattr(check, "without_questions", lambda t: t)
        new, old = counted(text), counted(current)
        if len(new.encode("utf-8")) < len(old.encode("utf-8")) or (new == old and text != current):
            if not (code & 32 and check.count_questions(current)):
                return None
    return ("hub-handoff-guard: this hub hand-off fails the check (workspace ticket 96): " + "; ".join(found)
            + ". Cut it to under 6 KB with Done, Waiting and Lanes headings and no Lessons section, then write it again."
            " Open question lines do not count towards the size (ones marked Done do); never cut open ones to make room."
            " Check a file first with: python3 ~/.claude/scripts/handoff_check.py FILE --hub")


def main():
    if os.environ.get("HUB_HANDOFF_GUARD", "").lower() == "off":
        return 0
    payload = None
    try:
        payload = json.loads(sys.stdin.read())
        gated = gate_refusal(payload)
        if gated:
            record_guard_refusal(payload, "gate-closed")
            print(gated, file=sys.stderr)
            return 2
        reason = decide(payload)
    except Exception as e:  # a fault here must never stop the hub's work
        print(f"hub-handoff-guard: allowed after an error ({type(e).__name__})", file=sys.stderr)
        return 0
    if reason:
        record_guard_refusal(payload, "handoff-check")
        print(reason, file=sys.stderr)
        return 2
    return 0


def record_guard_refusal(payload, rule):
    try:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # No folder and no tool input: guard_log masks those by reading every env file (10 to 35 seconds), past this hook's 10-second limit,
        # and a hook that times out lets the call through.
        module.record_hook("hub-handoff-guard", rule, {key: payload.get(key) for key in ("tool_name", "session_id")})
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

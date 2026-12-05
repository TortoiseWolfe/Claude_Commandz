#!/usr/bin/env python3
"""Claude Code PreToolUse hook (Write, Edit, MultiEdit): refuse a lane hand-off that tells the next session to get past a guard.

30 Nov 2026: a lane's handoff.md carried the line "Leave the no-AI wall alone; if it refuses a command, rerun as simple
separate commands." Each fresh session read it as permission to reshape refused commands until one slipped through. A guard's
refusal is final: the session writes BLOCKED with the guard's words and stops. handoff_check.py now flags such a line (code
bit 16); this hook turns the flag into a refusal for a Write to ~/.claude/state/lanes/<lane>/handoff.md, and the reason
quotes the flagged sentences and says how to reword them.

An Edit or MultiEdit is judged on the text it would leave behind, and is let through when it adds no new flagged line (a
lane must still be able to edit the rest of a hand-off that already holds one, and to delete the line). Size and headings
are not judged here (only the hub's hand-off is refused for those). Any other file passes. The check is read from
~/.claude/scripts/handoff_check.py; if that or anything else is wrong the hook allows the call and says so on stderr.

block: reason on stderr, exit 2.  allow: exit 0.  Off switch: LANE_HANDOFF_GUARD=off.
Tests: global/.claude/hooks/tests/test_lane_handoff_guard.py (temporary HOME).
"""
import importlib.util
import json
import os
import sys
from pathlib import Path


def load_check():
    path = Path.home() / ".claude/scripts/handoff_check.py"
    spec = importlib.util.spec_from_file_location("handoff_check_for_lane_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def is_lane_handoff(file_path):
    lanes = (Path.home() / ".claude/state/lanes").resolve()
    try:
        p = Path(file_path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return p.name == "handoff.md" and p.parent.parent == lanes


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


def retry_lines(check, text):
    """The flagged sentences of text, as a set (line numbers move when an edit adds or cuts lines, the sentence is what stays)."""
    return {" ".join(sentence.split()) for _n, sentence in check.retry_instructions(text)}


def decide(payload):
    """The refusal reason, or None to allow."""
    tool = payload.get("tool_name")
    tin = payload.get("tool_input") or {}
    if tool not in ("Write", "Edit", "MultiEdit") or not is_lane_handoff(tin.get("file_path", "")):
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
    found = retry_lines(check, text)
    if not found:
        return None
    # an Edit may leave a flagged sentence that was already there (the lane must still be able to fix the rest of its hand-off); one that is new is refused
    if tool != "Write" and current is not None:
        found = found - retry_lines(check, current)
        if not found:
            return None
    return ("lane-handoff-guard: this hand-off tells the next session to retry or reshape a refusal: " + "; ".join('"%s"' % f[:90] for f in sorted(found))
            + ". This refusal is about the hand-off text only, and rewording that text fixes it (a guard's own refusal of a command is never reworded around). "
            "Write the line as: if a guard refuses a command, write BLOCKED with its exact words on report.md line 1"
            " and stop. Check a file first with: python3 ~/.claude/scripts/handoff_check.py FILE")


def main():
    if os.environ.get("LANE_HANDOFF_GUARD", "").lower() == "off":
        return 0
    payload = None
    try:
        payload = json.loads(sys.stdin.read())
        reason = decide(payload)
    except Exception as e:  # a fault here must never stop a lane's work
        print(f"lane-handoff-guard: allowed after an error ({type(e).__name__})", file=sys.stderr)
        return 0
    if reason:
        record_guard_refusal(payload, "handoff-retry")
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
        module.record_hook("lane-handoff-guard", rule, payload)
    except Exception:
        pass


if __name__ == "__main__":
    sys.exit(main())

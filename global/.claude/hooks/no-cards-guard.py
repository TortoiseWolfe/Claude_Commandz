#!/usr/bin/env python3
"""Claude Code PreToolUse hook (AskUserQuestion): the hub session never opens a question card.

Refuses AskUserQuestion when the session's working folder is exactly the workspace folder (~/repos): that is the hub.
A lane, a worktree under ~/repos/.worktrees and any other repo are not the hub and are left alone (ask-card-guard.py
still rules their cards). The refusal tells the session to ask Jonathan as typed text, with a "Question:" line at the
very bottom of the reply.
Use when: registering the rule that the hub window shows no question cards.

Why: a single digit key in the hub window answers a card with no Enter, so card answers can be taken for his words
(Jonathan, 19 Dec 2026, 6:54 PM, hub terminal NX-01: "Yes, no cards"; "The hub window on NX-01 stops showing me question
cards; every question comes as typed text at the bottom of the reply.").

stdin: {"tool_name": "AskUserQuestion", "cwd": "...", ...}
block: the reason on stderr, exit 2.  allow: exit 0.

One exception: the Blast Radius "Run it?" dialog for a held command is a safety stop, not a question to him; it passes.
The hub is found by the session's working folder (the payload cwd) or its project folder (env CLAUDE_PROJECT_DIR, which a cd does not change).
Kill switch: NO_CARDS_GUARD=off. NO_CARDS_HUB_DIR names the hub folder (default ~/repos; tests use it).
Other tools, unreadable stdin and any unexpected error: allow, so a bug here cannot stop every session.
Tests: cd global/.claude/hooks && python3 -m pytest tests/test_no_cards_guard.py -q -p no:cacheprovider
"""
import json
import os
import sys
from pathlib import Path

BLAST_OPENING = "Blast Radius stopped a command before it ran:"

REASON = (
    "No question cards in the hub window (Jonathan, 19 Dec 2026: \"Yes, no cards\"): a single digit key answers a card "
    "with no Enter, so a card answer is not his word. Ask him as typed text instead: write the question in the reply, "
    "with a line starting \"Question:\" at the very bottom, and wait for him to type his answer."
)


def hub_dir():
    return os.environ.get("NO_CARDS_HUB_DIR") or str(Path.home() / "repos")


def is_hub(cwd):
    if not cwd:
        return False
    return os.path.realpath(cwd) == os.path.realpath(hub_dir())


def is_blast_card(tool_input):
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list) or len(questions) != 1 or not isinstance(questions[0], dict):
        return False
    return str(questions[0].get("question", "")).startswith(BLAST_OPENING)


def main():
    try:
        if os.environ.get("NO_CARDS_GUARD") == "off":
            return 0
        payload = json.loads(sys.stdin.read())
        if payload.get("tool_name") != "AskUserQuestion":
            return 0
        if os.environ.get("AFA_LANE") == "1":
            return 0
        # The cwd moves with a Bash cd inside the project; CLAUDE_PROJECT_DIR (set by Claude Code for hooks) does not. Either one at the hub folder
        # is the hub.
        if not (is_hub(payload.get("cwd") or "") or is_hub(os.environ.get("CLAUDE_PROJECT_DIR") or "")):
            return 0
        if is_blast_card(payload.get("tool_input")):
            return 0
    except Exception:
        return 0
    sys.stderr.write(REASON + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())

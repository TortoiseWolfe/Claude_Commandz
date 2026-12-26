#!/usr/bin/env python3
"""Claude Code hook (PreToolUse on Write, Edit, MultiEdit, Bash; Stop): a decision of Jonathan's is recorded only as his own typed words.

Use when: always on. It refuses a record that says Jonathan decided something unless the line is a DECISION line whose quote traces to
words he typed, or a PICK (not approved) line. The judging lives in decision_quotes.py (the scripts folder beside the hooks folder).

Why (19 Dec 2026): a session's pick on a decision card was written into hand-offs as "his card answer ... Keep them" and acted on as his
word. A card click, a mode accept or a model's pick is not his word (plan polished-floating-orbit, step 4a).

What it watches:
  - Write, Edit, MultiEdit on ~/.claude/state/hub-handoff-*.md, ~/.claude/state/lanes/*/decision*.md and prompt*.md, and a
    hub/deadlines.tsv. An Edit is judged on the lines it adds, so an old file with an old claim can still be edited elsewhere.
  - Bash: a gh issue or pr comment, create, edit or review, a gh api write, and a command that writes into one of those files
    (a redirect, tee, sed -i, cp, mv, or an interpreter such as python3) judged on the claim lines in the command text, heredoc
    bodies included. A command that builds the line out of pieces the text does not show is out of reach of this check.
  - Stop: the same Bash commands of this turn, once more, in case the check before the call was off or missed it. The stop is blocked
    once (stop_hook_active ends the loop).

Refused: a line that says he answered, approved, decided or chose (or "his card answer", "Jonathan's OK", a "Settled" heading) and is
neither form; a DECISION header without Jonathan, a date, a time and a place; a DECISION quote not found in a message he typed (the
current transcript, or the session its header names); a DECISION quote that is only a card option label. PICK lines and lines that say
UNCONFIRMED are allowed.
A DECISION header ending "one yes <code> line <N>" is a line of a pasted APPROVE list he said YES to (decision_quotes.py, yes-list).

block: reason on stderr, exit 2 (Stop: {"decision":"block"} on stdout, exit 0).  allow: exit 0.
Off switch: DECISION_GUARD=off. On any internal error the call is allowed and one line goes to ~/.claude/state/decision-guard.log.
In a lane (AFA_LANE=1) the current transcript's own prompt is the hub's, so only a session named in the DECISION header can vouch.
Registered: PreToolUse "Write|Edit|MultiEdit|Bash" and Stop, both python3 -I ~/.claude/hooks/decision-quote-guard.py
Tests: cd global/.claude/hooks && python3 -m pytest tests/test_decision_quote_guard.py -q -p no:cacheprovider
"""
import datetime
import fnmatch
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

GH_WRITE = re.compile(r"\bgh\s+(?:issue|pr)\s+(?:comment|create|edit|review)\b"
                      r"|\bgh\s+api\b[^|;&\n]*(?:-X\s*(?:POST|PATCH|PUT)|--method[ =](?:POST|PATCH|PUT)|\s-[fF]\s|--(?:raw-)?field\b|--input\b)")
SCOPE_IN_COMMAND = re.compile(r"hub-handoff-[\w.-]*\.md|/lanes/[^/\s\"']+/(?:decision|prompt)[\w.-]*\.md|\bhub/deadlines\.tsv")
WRITE_WORDS = re.compile(r"(?:^|[^<>2&\d])>>?(?!&)|\btee\b|\bsed\s+(?:-[a-zA-Z]*i|--in-place)|\b(?:cp|mv|install|dd|truncate|rsync)\b|\b(?:python3?|perl|ruby|node|php)\b|\b(?:write_text|write_bytes|writeFile\w*|File\.write)\b")


def load_module():
    path = Path(__file__).resolve().parent.parent / "scripts" / "decision_quotes.py"
    spec = importlib.util.spec_from_file_location("decision_quotes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def in_scope(file_path):
    home = Path.home() / ".claude"
    try:
        p = Path(file_path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    state = (home / "state").resolve()
    if p.parent == state and fnmatch.fnmatch(p.name, "hub-handoff-*.md"):
        return True
    if p.parent.parent == (state / "lanes").resolve() and (fnmatch.fnmatch(p.name, "decision*.md") or fnmatch.fnmatch(p.name, "prompt*.md")):
        return True
    return p.name == "deadlines.tsv" and p.parent.name == "hub"


def added_text(tool, tin):
    """The lines a Write or Edit would add (a Write adds everything), or None when there is nothing to judge."""
    if tool == "Write":
        content = tin.get("content")
        return content if isinstance(content, str) else None
    edits = tin.get("edits") if tool == "MultiEdit" else [tin]
    out = []
    for e in edits if isinstance(edits, list) else []:
        if not isinstance(e, dict):
            continue
        old, new = e.get("old_string"), e.get("new_string")
        if not isinstance(new, str):
            continue
        before = set((old or "").splitlines()) if isinstance(old, str) else set()
        out.extend(line for line in new.splitlines() if line not in before)
    return "\n".join(out) if out else None


def bash_text_to_judge(command):
    """The command text when it posts to GitHub or writes into a watched file, else None."""
    if not isinstance(command, str):
        return None
    if GH_WRITE.search(command):
        return command
    if SCOPE_IN_COMMAND.search(command) and WRITE_WORDS.search(re.sub(r"\d*>>?\s*(?:/dev/null|&\d)", " ", command)):
        return command
    return None


def is_gh_post(command):
    """True for a plain gh post (a comment or a pull request body). A command that also names a watched file is judged strictly."""
    return bool(GH_WRITE.search(command)) and not SCOPE_IN_COMMAND.search(command)


def refusal(problems, where):
    shown = "\n".join("- line %d: %s\n  %s" % (n, " ".join(line.split())[:140], message) for n, line, _code, message in problems[:4])
    return ("decision-quote-guard: %s says Jonathan decided something without his own words behind it.\n%s\n"
            "A decision of his is recorded only as his verbatim words with date, time and where he said them. A card option he clicked, "
            "a lane's pick or your reading of his intent is a PICK (not approved), and nothing that needs his yes runs on it."
            % (where, shown))


def turn_start_index(entries):
    """Index of the last entry that is a message Jonathan typed (the start of this turn), else 0."""
    last = 0
    for i, d in enumerate(entries):
        if d.get("type") == "user" and (d.get("message") or {}).get("content") and not d.get("isMeta"):
            c = d["message"]["content"]
            if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                continue
            last = i
    return last


def turn_bash_commands(transcript):
    entries = []
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                entries.append(d)
    this_turn = entries[turn_start_index(entries):]
    failed = set()  # a call that errored or was refused by a hook never ran, so there is nothing to sweep
    for d in this_turn:
        content = (d.get("message") or {}).get("content") if d.get("type") == "user" else None
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                failed.add(b.get("tool_use_id"))
    out = []
    for d in this_turn:
        if d.get("type") != "assistant":
            continue
        for b in (d.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash" and b.get("id") not in failed:
                out.append((b.get("input") or {}).get("command"))
    return out


def decide_tool(payload, dq):
    """The refusal reason for a Write, Edit, MultiEdit or Bash call, or None."""
    tool = payload.get("tool_name")
    tin = payload.get("tool_input") or {}
    ctx = dq.Context(payload.get("transcript_path"), lane=os.environ.get("AFA_LANE") == "1")
    if tool in ("Write", "Edit", "MultiEdit"):
        if not in_scope(tin.get("file_path", "")):
            return None
        text, where = added_text(tool, tin), "this write to " + os.path.basename(str(tin.get("file_path")))
    elif tool == "Bash":
        text, where = bash_text_to_judge(tin.get("command")), "this command"
    else:
        return None
    if not text:
        return None
    problems = dq.check_text(text, ctx, shell=(tool == "Bash"), gh_post=(tool == "Bash" and is_gh_post(text)))
    return refusal(problems, where) if problems else None


def decide_stop(payload, dq):
    if payload.get("stop_hook_active"):
        return None
    transcript = payload.get("transcript_path")
    if not isinstance(transcript, str) or not os.path.isfile(transcript):
        return None
    ctx = dq.Context(transcript, lane=os.environ.get("AFA_LANE") == "1")
    for command in turn_bash_commands(transcript):
        text = bash_text_to_judge(command)
        if text:
            problems = dq.check_text(text, ctx, shell=True, gh_post=is_gh_post(text))
            if problems:
                return refusal(problems, "a command you ran this turn")
    return None


def log_error(error):
    try:
        path = Path.home() / ".claude" / "state" / "decision-guard.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s allowed after an error: %s: %s\n" % (stamp, type(error).__name__, str(error)[:200]))
    except Exception:
        pass


def record_guard_refusal(payload, rule):
    try:
        path = Path(__file__).resolve().with_name("guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("decision-quote-guard", rule, payload)
    except Exception:
        pass


def main():
    if os.environ.get("DECISION_GUARD", "").strip().lower() == "off":
        return 0
    payload = None
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            return 0
        dq = load_module()
        stopping = payload.get("hook_event_name") == "Stop" or "tool_name" not in payload
        reason = decide_stop(payload, dq) if stopping else decide_tool(payload, dq)
    except Exception as e:  # a fault here must never stop the work
        log_error(e)
        return 0
    if not reason:
        return 0
    record_guard_refusal(payload, "decision-quote")
    if stopping:
        print(json.dumps({"decision": "block", "reason": reason}))
        return 0
    print(reason, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

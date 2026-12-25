#!/usr/bin/env python3
"""Claude Code hook (Stop, and PreToolUse Write|Edit|MultiEdit|Bash): no question reaches the owner unsearched, and none is asked twice.

Use when: registering the check on what is put to the owner: "Question:" lines and "Needs Jonathan" items.
Usage: a hook; it reads the event on stdin. Off switch: QUESTION_SEARCH_GUARD=off.

Read: the finished reply of a session that is not a lane (Stop), a lane's report.md as a write would leave it (new items only), and
`report_line.py set --state QUESTION`. For each question:
  - asked before and nothing typed by the owner since: sent back;
  - no search recorded for it (saved_answers.py): searched now, and sent back with the matches if there are any;
  - otherwise it passes.
A question that passes after a search that missed a source, or with too few words to search on, passes with a visible NOT CHECKED note.
A sent-back question has its search recorded, so writing it again after reading the matches passes. A Stop event that is already a retry
(stop_hook_active) is never blocked. A Stop hook cannot take back the reply already on screen; it stops the next copy.
If the search itself breaks, the call is allowed and a visible note says it was not checked.

Tests: global/.claude/hooks/tests/test_question_search_guard.py.
"""
import importlib.util
import json
import os
import re
import shlex
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
SAME = 0.7

QUESTION = re.compile(r"^\s{0,3}(?:#{1,6}\s+)?(?:[-*]\s+|\d+[.)]\s+)?[*_]{0,2}(?:Question|QUESTION)(?:\s*\d+)?[*_]{0,2}\s*:[*_]{0,2}\s*(.*)$")
NEEDS = re.compile(r"^\s{0,3}(?P<hash>#{1,6}\s*)?(?:[-*]\s+)?(?P<bold>\*\*)?Needs Jonathan(?:\*\*)?\s*(?:\([^)]*\))?(?P<colon>\s*:)?(?:\*\*)?"
                   r"\s*(?P<rest>.*)$")
ITEM = re.compile(r"^\s{0,3}(?:[-*]|\d+[.)])\s+(.*)$")
NOTHING = re.compile(r"^\W*(none|nothing|n/?a)\b|\bCLOSED\b|^\W*$", re.I)
LINE_ONE = re.compile(r"^QUESTION\b(?:[^|]*\|)?\s*(.*)$")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def answers():
    for folder in (os.path.join(HERE, "..", "scripts"), os.path.expanduser("~/.claude/scripts")):
        path = os.path.join(folder, "saved_answers.py")
        if os.path.isfile(path):
            return load("question_guard_answers", path)
    raise FileNotFoundError("saved_answers.py")


def outside_code(text):
    out, fence = [], None
    for line in text.splitlines():
        mark = re.match(r"^\s{0,3}(```|~~~)", line)
        if fence is None and mark:
            fence = mark.group(1)
        elif fence is not None:
            if line.strip().startswith(fence):
                fence = None
        elif not line.startswith(("    ", "\t")):
            out.append(line)
    return out


def questions_in(text, report=False):
    """The questions a text puts to the owner: "Question:" lines, "Needs Jonathan" items and, in a report, a QUESTION line 1."""
    lines = outside_code(text)
    found = []
    if report and lines:
        first = LINE_ONE.match(lines[0])
        if first:
            found.append(first.group(1))
            lines = lines[1:]
    needs = False
    for i, line in enumerate(lines):
        q = QUESTION.match(line)
        if q:
            found.append(q.group(1) or next((x for x in lines[i + 1:] if x.strip()), ""))
            continue
        head = NEEDS.match(line)
        if head and (head["hash"] or head["colon"] or (head["bold"] and not head["rest"])):
            rest = head["rest"].strip(" *|")
            needs = not rest
            if rest:
                found.append(rest)
            continue
        if not needs or not line.strip():
            continue
        item = ITEM.match(line)
        if item:
            found.append(item.group(1))
        elif line.startswith(" "):
            continue  # the rest of the item above
        else:
            needs = False
    return [q.strip(" *_") for q in found if not NOTHING.search(q)]


def not_checked(lines):
    return "question-search-guard: NOT CHECKED\n%s\nSearch by hand before asking." % "\n".join(lines)


def evaluate(asks, channel, source, session):
    """-> (the reason to send the text back or None, the NOT CHECKED note or None). Records what was asked and what was searched."""
    sa = answers()
    config = sa.load_config()
    back, passed, shown, unchecked = [], [], [], []
    for q in asks:
        tokens = sa.tokens_of(q, config)
        if len(tokens) < 2:
            unchecked.append('"%s": too few words to search on, so nothing was searched' % q[:200])
            continue
        rows = sa.ledger()
        prior = [r for r in rows if r.get("event") == "asked" and sa.similar(r.get("tokens") or [], tokens) >= SAME
                 and (r.get("channel") == "reply" or (channel == "report" and r.get("source") != source))]
        if prior:
            last = max(prior, key=lambda r: r["time"])
            if not sa.typed_since(last["time"], {last.get("session"), session}):
                ago = max(1, int((time.time() - last["time"]) / 60))
                back.append('Already asked %d minute(s) ago with no typed reply since: "%s"\nDo not ask it again. Say nothing about it, '
                            "and carry on with what does not depend on it." % (ago, q[:200]))
                continue
        if sa.searched_already(tokens, session, rows):
            passed.append((tokens, True))
            continue
        matches, failed, skipped = sa.search(q, config)
        if matches:
            back.append('Not searched before asking: "%s"\n%s\nIf one of these answers it, use it and cite the file and line. '
                        "If none does, ask again as written." % (q[:200], sa.render(matches, failed, skipped)))
            shown.append((tokens, True))
        else:
            if failed:
                unchecked.append('"%s": no match, but these could not be searched: %s' % (q[:200], "; ".join(failed)))
            passed.append((tokens, not failed))
    note = not_checked(unchecked) if unchecked else None
    for tokens, complete in passed if not back else shown + passed:
        sa.record("searched" if back else "asked", tokens, session, channel, source, complete)
    if not back:
        return None, note
    if note:
        back.append(note)
    return "question-search-guard: this is sent back.\n\n" + "\n\n".join(back), None


def record_retry(asks, session):
    """A retry is never blocked; what it asks still counts as asked."""
    sa = answers()
    config = sa.load_config()
    for q in asks:
        tokens = sa.tokens_of(q, config)
        if len(tokens) >= 2:
            sa.record("asked", tokens, session, "reply")


def stop(payload):
    if os.environ.get("AFA_LANE") == "1" or os.environ.get("AFA_LANE_UNATTENDED") == "1":
        return None, None
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        return None, None
    reader = load("question_guard_turn", os.path.join(HERE, "unverified-pending.py"))
    with open(path, encoding="utf-8") as f:
        reply, _calls = reader.turn(f)
    asks = questions_in(reply)
    if not asks:
        return None, None
    if payload.get("stop_hook_active"):
        record_retry(asks, payload.get("session_id"))
        return None, None
    return evaluate(asks, "reply", "", payload.get("session_id"))


def is_report(path):
    lanes = os.path.realpath(os.path.expanduser("~/.claude/state/lanes"))
    real = os.path.realpath(os.path.expanduser(path))
    return os.path.basename(real) == "report.md" and os.path.dirname(os.path.dirname(real)) == lanes


def report_line_ask(command):
    """(report file, question) for `report_line.py set FILE --state QUESTION --text "..."`, else None."""
    if "report_line.py" not in command or "QUESTION" not in command:
        return None
    words = shlex.split(command)
    start = next((i for i, w in enumerate(words) if w.endswith("report_line.py")), None)
    if start is None or words[start + 1:start + 2] != ["set"]:
        return None
    args, values, file = words[start + 2:], {}, None
    i = 0
    while i < len(args) and args[i] not in (";", "&&", "||", "|"):
        name, eq, value = args[i].partition("=")
        if name in ("--state", "--text"):
            if not eq:
                i += 1
                value = args[i] if i < len(args) else ""
            values[name] = value
        elif file is None:
            file = args[i]
        i += 1
    if values.get("--state") != "QUESTION" or not values.get("--text") or not file:
        return None
    return os.path.realpath(os.path.expanduser(file)), values["--text"]


def before_tool(payload):
    tool, tin = payload.get("tool_name"), payload.get("tool_input") or {}
    session = payload.get("session_id")
    if tool == "Bash":
        got = report_line_ask(str(tin.get("command") or ""))
        return evaluate([got[1]], "report", got[0], session) if got else (None, None)
    if tool not in ("Write", "Edit", "MultiEdit") or not is_report(str(tin.get("file_path") or "")):
        return None, None
    path = os.path.realpath(os.path.expanduser(tin["file_path"]))
    try:
        with open(path, encoding="utf-8") as f:
            current = f.read()
    except FileNotFoundError:
        current = ""
    after = load("question_guard_edit", os.path.join(HERE, "lane-handoff-guard.py")).result_text(tool, tin, current)
    if after is None:
        return None, None
    asks = questions_in(after, report=True)
    if not asks:
        return None, None
    sa = answers()
    had = [sa.tokens_of(q) for q in questions_in(current, report=True)]
    new = [q for q in asks if not any(sa.similar(sa.tokens_of(q), old) >= SAME for old in had)]
    return evaluate(new, "report", path, session) if new else (None, None)


def record_guard_refusal(payload, rule):
    try:
        load("guard_log", os.path.join(HERE, "guard_log.py")).record_hook("question-search-guard", rule, payload)
    except Exception:
        pass


def main():
    if os.environ.get("QUESTION_SEARCH_GUARD", "").lower() == "off":
        return 0
    try:
        payload = json.loads(sys.stdin.read())
        event = payload.get("hook_event_name")
        reason, note = stop(payload) if event == "Stop" else before_tool(payload) if event == "PreToolUse" else (None, None)
    except Exception as e:  # a fault here must never stop work, and must be seen
        print(json.dumps({"systemMessage": "question-search-guard: NOT CHECKED, the search failed (%s). Search by hand before asking."
                          % type(e).__name__}))
        return 0
    if not reason:
        if note:
            print(json.dumps({"systemMessage": note}, ensure_ascii=False))
        return 0
    record_guard_refusal(payload, "unsearched-or-repeated")
    if event == "Stop":
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        return 0
    print(reason, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

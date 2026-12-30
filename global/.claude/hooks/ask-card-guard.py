#!/usr/bin/env python3
"""Claude Code PreToolUse hook (AskUserQuestion): refuse a decision card that breaks the card rules.

Refuses a question dialog (a "decision card") unless it holds one question, has a Hold option
first, names any numbered reference in plain words with its full link, and, when it speaks of
mail or pull-request state, follows a live check made since the owner's last message.
Use when: a session is about to put a decision card in front of the owner.

Why: the owner came back to a waiting dialog and the click that only focused the window picked
option 1. A batch of decisions in one message was overwhelming. And cards asked about items he
had already sent or merged, because nobody looked at the live state first.

stdin: {"tool_name": "AskUserQuestion", "tool_input": {"questions": [...]}, "transcript_path": ...}
block: every failed check in one message on stderr, exit 2.  allow: exit 0.

Checks (all failures are collected, so one retry fixes everything):
  1. exactly one question per card;
  2. option 1 starts with "Hold" (e.g. "Hold, ask me again") and is not marked (Recommended);
  3. a "#123", PR, pull request, issue, card or ticket number in the card needs an https://
     address somewhere in the card and a question of at least 12 words besides the reference;
  4. mail words (send, sent, unsent, draft) need a Gmail lookup, and pull-request words (merge,
     pull request, PR 12) need a gh pr call, among the tool calls made since the owner's last
     message. Reads the transcript with unverified-pending.py from the same folder; if the
     transcript or that file cannot be read, only this check is skipped.
  5. a music card (a music word in it) whose recommended pick keeps the live music, drops the build or reverts is refused with Jonathan's
     goal: a pro-sounding track per band member, each composable on its own, mixed; "move forward correctly" (29 Nov 2026). The pick is the
     option marked (Recommended); with none marked, a question that ends "yes or no?" is the pick. The rule lives in music_card_check.py
     in ~/.claude/scripts (the folder beside the hooks folder); if that file cannot be loaded, only this check is skipped.

Blast Radius cards are the one exception to checks 3 and 4 (the afa-mods plugin's "Run it?" dialog for a held command). Their question
carries the held command word for word, so the command's own text ("gh pr merge", "#12", "send") is not the model's wording and no
live lookup can be asked of it (25 Nov: a held production command failed with "no answer"). A card counts as one only when it has one
question that starts with BLAST_OPENING and exactly two options, "Hold, ask me again" then "2 - Run it". Checks 1 and 2 still apply.

A lane (env AFA_LANE=1, which lane.sh sets) is refused every card but the Blast Radius one, before the checks above: it writes QUESTION on
line 1 of its report.md instead (hub peer-inbox line 313, 30 Nov 2026). The hub (no AFA_LANE) is unchanged.

PostToolUse branch (plan step 1d, 19 Dec 2026): after a card is answered, the answer comes back with one added line (additionalContext):
"PICK (not approved): a card answer is not Jonathan's word; nothing that needs his yes runs on it until he types it." A click on an option is
a pick of the session's own card, never his typed word. Text he typed into Other is his words, and the added line says so, so it can be quoted
as a DECISION (decision-quote-guard.py checks that quote). A Blast Radius card is exempt: its "Run it" click is the permission itself.
Registered: PostToolUse, matcher AskUserQuestion, the same command as the PreToolUse entry. Detected by hook_event_name "PostToolUse".

Kill switch: ASK_CARD_GUARD=off in the environment.
Other tools, unreadable stdin and any unexpected error: allow, so a bug here cannot stop every card.
Tests: cd global/.claude/hooks && python3 -m pytest tests/test_ask_card_guard.py -q -p no:cacheprovider
"""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

MIN_WORDS = 12

# A numbered pointer: #123 (not inside a word or an HTML entity such as &#39;), or a kind word and a number.
HASH_REF = re.compile(r"(?<![\w&])#\d+")
WORD_REF = re.compile(r"(?<!\w)(?:PR|pull\s+request|issue|card|ticket)s?\s*#?\s*\d+", re.I)
MAIL_CUE = re.compile(r"\b(?:send|sent|unsent|draft|drafts)\b", re.I)
PR_CUE = re.compile(r"\b(?:merge|merged|merges)\b|\bpull\s+request\b|\bPR\s*#?\s*\d+", re.I)
URL = re.compile(r"https://\S")

# The afa-mods Blast Radius dialog (mods/afa-mods/src/index.tsx): its question starts with this, and its two options are these labels.
BLAST_OPENING = "Blast Radius stopped a command before it ran:"
BLAST_OPTIONS = ["Hold, ask me again", "2 - Run it"]


# 30 Nov 2026 (hub peer-inbox line 313): a lane (lane.sh sets AFA_LANE=1) never opens a question menu.
LANE_REFUSAL = ("BLOCKED: a lane does not open question menus (30 Nov: a lane's menu showed only option 4 and the question was off screen). "
                "Ask by writing QUESTION on line 1 of your report.md, with the one decision in plain words and what each answer does: "
                "python3 ~/.claude/scripts/report_line.py set <your report.md> --state QUESTION --text \"<the one decision>\". "
                "The hub reads line 1 and asks Jonathan; then carry on with the next item in your queue.")


def is_blast_card(questions):
    if len(questions) != 1 or not isinstance(questions[0], dict):
        return False
    q = questions[0]
    opts = q.get("options")
    labels = [str(o.get("label") or "") for o in opts if isinstance(o, dict)] if isinstance(opts, list) else []
    return str(q.get("question") or "").startswith(BLAST_OPENING) and labels == BLAST_OPTIONS


def load_scanner():
    """unverified-pending.py by path (its name has a hyphen), or None when it cannot be loaded."""
    try:
        path = Path(__file__).resolve().parent / "unverified-pending.py"
        spec = importlib.util.spec_from_file_location("unverified_pending", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def card_parts(payload):
    """(questions as a list, first question dict or {}, card text)."""
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    if not isinstance(questions, list):
        questions = []
    texts = []
    for q in questions:
        if not isinstance(q, dict):
            continue
        texts.append(str(q.get("question") or ""))
        opts = q.get("options")
        for o in opts if isinstance(opts, list) else []:
            if isinstance(o, dict):
                texts.append(str(o.get("label") or ""))
                texts.append(str(o.get("description") or ""))
    first = questions[0] if questions and isinstance(questions[0], dict) else {}
    return questions, first, "\n".join(texts)


def check_one_question(questions):
    if len(questions) == 1:
        return []
    return ["One decision per card: this call holds %d questions. Ask the most time-bound one now; "
            "the rest wait on the to-do list." % len(questions)]


def check_hold_first(first):
    opts = first.get("options")
    label = ""
    if isinstance(opts, list) and opts and isinstance(opts[0], dict):
        label = str(opts[0].get("label") or "").strip()
    fix = ("Option 1 must be 'Hold, ask me again' (a focus click or Enter picks option 1). "
           "Put the recommended choice second, marked (Recommended).")
    if not label.lower().startswith("hold"):
        return [fix]
    if "(recommended)" in label.lower():
        return ["Option 1 is marked (Recommended). " + fix]
    return []


def references(text):
    return [m.group(0) for m in HASH_REF.finditer(text)] + [m.group(0) for m in WORD_REF.finditer(text)]


def check_reference(first, text):
    refs = references(text)
    if not refs:
        return []
    out = []
    name = refs[0].strip()
    if not URL.search(text):
        out.append("The card names %s by number but carries no link. Say what it is in plain words (its own "
                   "title, what yes and no each do) and put its full https:// address in an option description." % name)
    question = str(first.get("question") or "")
    bare = WORD_REF.sub(" ", HASH_REF.sub(" ", question))
    words = len(bare.split())
    if words < MIN_WORDS:
        out.append("The question names %s but has only %d words besides the reference (needs %d). Say in plain "
                   "words what it is, its title and what yes and no each do, instead of pointing at the number."
                   % (name, words, MIN_WORDS))
    return out


def check_live_state(payload, text):
    mail = bool(MAIL_CUE.search(text))
    pull = bool(PR_CUE.search(text))
    if not (mail or pull):
        return []
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        return []
    scanner = load_scanner()
    if scanner is None:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            _, calls = scanner.turn(f)
        out = []
        if mail and not any(scanner.gmail_check(c) for c in calls):
            out.append("The card asks about a draft or sent mail, and no Gmail lookup ran since the owner's last "
                       "message. Check it live first (is it already sent?), drop what is done, then ask.")
        # PR_CHECK is the gh pr / pulls-API pattern unverified-pending.py's scan() uses.
        if pull and not any(scanner.PR_CHECK.search(c) for c in calls):
            out.append("The card asks about a pull request, and no gh pr call ran since the owner's last message. "
                       "Check it live first (gh pr view <n> --json state), drop what is done, then ask.")
        return out
    except Exception:
        return []


def load_music_check():
    """music_card_check.py from the scripts folder beside the hooks folder (~/.claude/scripts, or global/.claude/scripts in the repo), or None."""
    try:
        path = Path(__file__).resolve().parent.parent / "scripts" / "music_card_check.py"
        spec = importlib.util.spec_from_file_location("music_card_check", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def music_pick(first):
    """The text of the recommended option(s); with none marked, a question that ends 'yes or no?' is the pick itself."""
    opts = first.get("options")
    picks = []
    bare_yes = False
    for o in opts if isinstance(opts, list) else []:
        label = str(o.get("label") or "") if isinstance(o, dict) else ""
        if "(recommended)" in label.lower():
            picks.append(label + " " + str(o.get("description") or ""))
            # "Yes (Recommended)": the pick is whatever the question proposes, so the question counts too
            bare_yes = bare_yes or bool(re.match(r"\s*(?:yes|yep|ok|okay|approve|go ahead|do it|agreed?)\b[\s,.!]*(?:do it|go ahead)?[\s,.!]*\(recommended\)", label, re.I))
    question = str(first.get("question") or "").strip()
    asks_yes_no = bool(re.search(r"yes\s+or\s+no\s*\?\s*$", question, re.I))
    if picks and bare_yes and asks_yes_no:
        picks.append(question)
    if picks:
        return " ".join(picks)
    return question if asks_yes_no else ""


def check_music_card(first, text):
    """29 Nov 2026 (hub peer-inbox line 282): a music card may not recommend keep-live, drop the build or revert. Fails open."""
    mod = load_music_check()
    if mod is None:
        return []
    try:
        msg = mod.refusal(text, music_pick(first))
    except Exception:
        return []
    return [msg] if msg else []


def record_guard_refusal(payload, rule):
    try:
        path = Path(__file__).resolve().with_name("guard_log.py")
        spec = importlib.util.spec_from_file_location("guard_log", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.record_hook("ask-card-guard", rule, payload)
    except Exception:
        pass


PICK_NOTE = ("PICK (not approved): a card answer is not Jonathan's word; nothing that needs his yes runs on it until he types it.")
OTHER_NOTE = (" The answer text below was typed into Other, so it is his own words: quote it exactly as a DECISION line "
              "(DECISION (Jonathan, <date> <time>, <where>, session <id>): \"<his words>\") and act on it.")


def _flat(text):
    """Lower case, one space between words, "(Recommended)" dropped: how an answer is compared with an option label."""
    text = re.sub(r"\(recommended\)", " ", text, flags=re.I)
    return " ".join(text.lower().split())


def typed_other(tool_response):
    """True when an answer in the card's result is text that is not one of the card's option labels (he typed it into Other)."""
    if not isinstance(tool_response, dict):
        return False
    labels = set()
    for q in tool_response.get("questions") or []:
        for o in (q.get("options") if isinstance(q, dict) else None) or []:
            if isinstance(o, dict) and o.get("label"):
                labels.add(_flat(str(o["label"])))
    answers = tool_response.get("answers")
    for answer in answers.values() if isinstance(answers, dict) else []:
        text = _flat(str(answer))
        if not text or text.startswith("hold"):
            continue
        # a multi-select answer joins the clicked labels with commas: still clicks, not his words
        if text in labels or all(_flat(part) in labels for part in str(answer).split(",")):
            continue
        return True
    return False


def post_answer_context(payload):
    """The hook output for a PostToolUse event on a card, or None when the card is a Blast Radius card (its click is the permission)."""
    questions, _first, _text = card_parts(payload)
    if is_blast_card(questions):
        return None
    note = PICK_NOTE + (OTHER_NOTE if typed_other(payload.get("tool_response")) else "")
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}}


def main():
    if os.environ.get("ASK_CARD_GUARD", "").strip().lower() == "off":
        return 0
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict) or payload.get("tool_name") != "AskUserQuestion":
            return 0
        if payload.get("hook_event_name") == "PostToolUse":
            out = post_answer_context(payload)
            if out:
                print(json.dumps(out))
            return 0
        questions, first, text = card_parts(payload)
        if os.environ.get("AFA_LANE") == "1" and not is_blast_card(questions):
            record_guard_refusal(payload, "lane-card")
            print(LANE_REFUSAL, file=sys.stderr)
            return 2
        problems =check_one_question(questions) + check_hold_first(first)
        if not is_blast_card(questions):
            problems += check_reference(first, text) + check_live_state(payload, text) + check_music_card(first, text)
    except Exception:
        return 0
    if problems:
        record_guard_refusal(payload, "card-rules")
        print("BLOCKED: this decision card breaks the card rules. Fix all of these and ask again:\n"
              + "\n".join("- " + p for p in problems), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

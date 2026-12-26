#!/usr/bin/env python3
"""decision_quotes.py: find lines that claim Jonathan decided something, and check each one against his own typed words.

Use when: a hook (decision-quote-guard.py) or a lane must judge a hand-off, a lane prompt, a deadlines line or a GitHub comment that says
what Jonathan decided; or an audit must list every such claim and say whether it traces to words he typed (plan step 5).

Why (19 Dec 2026): a session's pick on a decision card was recorded in hand-offs as "his card answer ... Keep them" and then acted on as
if he had said it. A card click, a mode accept or a model's own pick is not his word. A decision of his is recorded only as his
verbatim words with date, time and where he said them; anything else is a PICK, and nothing that needs his yes runs on a PICK.

The two accepted forms, each on one line:

    DECISION (Jonathan, 19 Dec 2026 5:50 PM, hub terminal, session 1a2b3c4d): "his exact words"
    PICK (not approved): what the session or lane chose, in its own words

A line is a claim when it says he answered, approved, decided, chose, picked or confirmed, uses "his card answer" or "Jonathan's OK",
or is a "Settled" heading. A claim that is neither a DECISION nor a PICK is refused ("no-quote"). A DECISION quote must trace:
  - it is found, ignoring case and punctuation, inside one message he typed: a human message in the session's transcript (the current
    transcript, or the session named in the header, found by its 8-character id under ~/.claude/projects), a pasted message, or text
    he typed into a card's Other box. Quotes may use ... to skip words. A quote under 12 characters must be a whole message of his.
  - it is not only a card option label. A card click is a PICK; the label ("Keep them", "(Recommended)" and all) is never his words.
A line that says UNCONFIRMED is an honest label and is not a claim.

Which messages count is approved_text.py's rule (beside this file), so the two checkers cannot drift apart (26 Dec 2026: this one
counted any pasted text, and a suggested prompt he accepted with a key, as words he typed):
  - typed: a {"type":"user"} entry, or a queued_command attachment, with origin.kind "human", not isMeta, not a sidechain, no tool
    result, no slash-command or harness marker, not an accepted suggestion. What he typed around a pasted block is typed; the block is not.
  - pasted: only under his rule of 20 Dec: his hub session (the projects folder of ~/repos) on NX-01, a message that carries a date,
    time and source, and then only the words inside quote marks in the pasted block.
  - a transcript in a lane folder or a worktree folder never counts: the hub types into those and Claude Code records it as "human".
If approved_text.py is missing or too old, no message counts.

Transcript facts used (Claude Code JSONL): a pasted block is <pasted_content id="X">...</pasted_content id="X">; it ends only at the
closing tag with its own id. Card answers are the tool result's toolUseResult {questions, answers, annotations}; an answer
equal to an option label is a click, any other answer text was typed into Other. In a lane (AFA_LANE=1) the current transcript's own
prompt is the hub's, so only a session named in the header can vouch for a quote.

Subcommands:
  check FILE|- [--transcript T] [--lane]   print one line per refused claim; exit 1 if any, else 0
  claims FILE|-                            print every claim line with its kind (decision, pick, claim)
  audit PATH... [--skip LISTFILE] [--search-projects]
                                           TSV rows: date, file:line, status, claim. Status is TRACED, UNCONFIRMED-card,
                                           UNCONFIRMED-no-quote, UNCONFIRMED-not-found or NO-SOURCE-KEPT. Read-only.
Tests: python3 -m pytest tests/test_decision_quotes.py -q -p no:cacheprovider (from this folder)
"""
import argparse
import datetime
import glob
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

MIN_QUOTE_CHARS = 12
MIN_FRAGMENT_CHARS = 8
SESSION_RE = re.compile(r"\bsession\s+([0-9a-f]{8})\b", re.I)
DATE_RE = re.compile(r"\b\d{1,2}\s+[A-Z][a-z]{2,8}\.?(?:\s+\d{4})?\b|\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?)?")
LEAD = r"^\s*(?:[-*>]\s+|\d+[.)]\s+)?(?:\*\*|__)?"
DECISION_RE = re.compile(r"DECISION\s*\(([^()]*)\)\s*:\s*(?:\*\*|__)?\s*(.*)$")
PICK_RE = re.compile(LEAD + r"PICK\s*\(not approved\)", re.I)
UNCONFIRMED_RE = re.compile(LEAD + r"UNCONFIRMED\b")
LOOSE_DECISION_RE = re.compile(r"\bdecision\s*[(:]", re.I)
# a shell word that ends the text of a quoted body: an operator, a flag, a redirect
SHELL_BOUNDARY_RE = re.compile(r"['\"`]?\s*(?:>>?|\|\||\||;|&&|<<|--?[A-Za-z]|\d>|\\[tn])")
QUOTE_OPEN = "\"\u201c\u201e"
QUOTE_CLOSE = "\"\u201d\u201c"

# What makes a line a claim that Jonathan decided something. Each is a phrase an agent used to launder a pick into his word.
CLAIM_RES = [
    re.compile(r"\bcard[- ]answers?\b", re.I),
    re.compile(r"\b(?:Jonathan|he|the user)\b[^.\n]{0,60}\b(?:answered|approved|decided|chose|picked|confirmed|agreed|accepted|"
               r"said (?:yes|to)|signed off|okay(?:'?d|ed)|ok['\u2019]?d|ruled|settled)\b", re.I),
    re.compile(r"\b(?:Jonathan['\u2019]s|the user['\u2019]s|his)\s+(?:answer|approval|yes|ok|okay|decision|word|pick|choice|go-?ahead|call|sign-?off)\b", re.I),
    re.compile(r"\bapproved by (?:Jonathan|him|the user)\b", re.I),
    re.compile(r"(?:^\s*(?:#+\s*|[-*]\s+)?(?:\*\*)?|\|\s*)Settled\b", re.I),
]

# The verb form of the claim (CLAIM_RES[1]) is judged one (subject, verb) pair at a time, so that a later "had not confirmed" or a
# nearer "not" cannot hide the "approved" in front of it.
VERB_SUBJECT_RE = re.compile(r"\b(?:Jonathan|he|the user)\b", re.I)
VERB_RE = re.compile(r"\b(?:answered|approved|decided|chose|picked|confirmed|agreed|accepted|said (?:yes|to)|signed off|"
                     r"okay(?:'?d|ed)|ok['\u2019]?d|ruled|settled)\b", re.I)
MAX_VERB_GAP = 60
# A verb is negated only when the "not" governs it: "has not approved", "never approved", "hasn't yet said yes". "No doubt, he approved",
# "not only approved" and "Jonathan, not Greg, approved" are claims.
NEGATES_VERB_RE = re.compile(r"(?:\b(?:not|never|neither|nor)|n['\u2019]t)\s+(?:(?:yet|been|ever|actually|explicitly|formally|himself|has|have|had)\s+){0,2}$", re.I)
# Words that make "his OK" or "a card answer" a request or a pending wait, not a claim that he gave one: "Waiting on his word", "Needs his
# OK", "do not merge without Jonathan's OK", "send on his word". They count only directly in front of the claim phrase, never for the verb
# form ("until Jonathan approved it" says he did), and not when the rest of the line says it happened ("held until his OK, then merged").
PENDING_TAIL_RE = re.compile(r"\b(?:needs?|waiting|waits?|awaiting|await|pending|ask(?:s|ing)?|without|until|unless|requires?|whether)"
                             r"(?:\s+(?:on|for|upon|a|an|the|his|him|of|to|from))*\s*$", re.I)
# A negation in the same clause as the wait ("no longer waiting", "isn't waiting") says it arrived. The one exception is a rule
# that starts its sentence: "Do not merge without his OK", "Never send until his OK".
NEGATED_WAIT_RE = re.compile(r"\b(?:no|not|never|neither|nor|stopped|done)\b|n['\u2019]t\b", re.I)
RULE_RE = re.compile(r"^\W*(?:do not|don['\u2019]t|never)\s+(?:(?!\w+ed\b)\w+\s+){1,3}(?:without|until|unless)(?:\s+(?:a|an|the|his))*\s*$", re.I)
# "send on his word via the fleet browser" is how to do it: only "send", only at the start of a clause, only "his word", only "via".
# Any other "deploy on his OK ..." can be read as done, so it stays a claim.
IMPERATIVE_TAIL_RE = re.compile(r"(?:^|[:;(|,]|\s[-\u2013\u2014]\s)\s*(?:(?:[-*>]|\d+[.)]|\[[ x]?\]|#+)\s+)*(?:\*\*|__)?send\s+(?:on|upon)\s+$", re.I)
HAPPENED_RE = re.compile(r"\b(?:got|given|gave|granted|received|arrived|came|done|merged|deployed|sent|deleted|removed|shipped|published|"
                         r"released|closed|ran|pushed|rotated|bought|spent|launched|migrated|revoked|approved|yes|is in|on file|in hand|now|went|"
                         r"proceeded|complete|completed|finished|live)\b", re.I)
# What may follow the phrase and still be a wait: nothing but punctuation, or words that say what the wait is for. Anything else
# ("..., which is in", "... and it is up") is taken to say it arrived. A list of arrival words alone always has a hole.
WAIT_REST_RE = re.compile(r"^(?:[\s.!?,;)\]*_\"'`|-]*$|\s*:\s|\s+(?:before|to|on|for|via|about|from|runs? on)\b)", re.I)

# In a gh post "the user confirmed" can be a sentence about a screen. It is let through only after "after", "when" and the like, when the
# line names a part of a screen and names nothing that needs his yes. "he" and "Jonathan" are never let through this way.
SCREEN_LEAD_RE = re.compile(r"\b(?:after|when|once|if|until|before|unless)\s+$", re.I)
UI_RE = re.compile(r"\b(?:modal|dialog(?:ue)?|popup|pop-up|button|click\w*|form|field|checkbox|toast|menu|screen|dropdown)\b", re.I)
ACTION_RE = re.compile(r"\b(?:merg\w*|deploy\w*|releas\w*|ship\w*|publish\w*|send|sent|delet\w*|remov\w*|clos(?:e|es|ed|ing)\s+(?:the\s+)?(?:#\d+|issue|ticket|PR|pull request)|production|rotat\w*|purchas\w*|"
                       r"spend|spent|go-?ahead|go live|launch\w*|plan|pull request|PR|migrat\w*|push\w*|revok\w*|destroy\w*|"
                       r"buy\w*|bought|pay\w*|paid|charg\w*|email\w*|post(?:ed|ing|s)?|purg\w*|wip(?:e|es|ed|ing)|drop\w*|swap\w*|install\w*|"
                       r"unlock\w*|overwr\w*|transfer\w*|token|secret|key|password|prod)\b", re.I)

NO_QUOTE_FIX = ("Write it as a quote of his own typed words: DECISION (Jonathan, <date> <time>, <where he said it>, session <8-character id>): "
                "\"<his exact words>\". If it is only your pick, or a card option he clicked, write it as PICK (not approved): <the pick>; "
                "nothing that needs his yes runs on a PICK.")


def norm(text):
    """Lower case, curly quotes straight, "(Recommended)" dropped, every run of non-alphanumerics one space."""
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = re.sub(r"\(recommended\)", " ", text, flags=re.I)
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.lower()).split())


# ---------------------------------------------------------------- reading a transcript

class Evidence:
    """What a transcript shows he typed (typed: normalized messages) and which card option labels it held."""

    def __init__(self):
        self.typed = []
        self.labels = set()
        self.found = False


def _blocks_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


_RULES = None
PASTE_OPEN_RE = re.compile(r"<pasted_content\b([^<>]*)>")
# the words between a pair of quote marks; a straight mark opens only in front of a word and closes only behind one
QUOTED_RE = re.compile("\u201c([^\u201c\u201d]*)\u201d|(?<![\\w\"])\"(?=[^\\s\"])([^\"]*?)(?<=[^\\s\"])\"(?![\\w\"])")


def rules():
    """approved_text.py from this folder, or False when it is missing or older than the accepted-suggestion rule."""
    global _RULES
    if _RULES is None:
        try:
            spec = importlib.util.spec_from_file_location("approved_text", Path(__file__).resolve().with_name("approved_text.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _RULES = module if hasattr(module, "accepted_suggestion") else False
        except Exception:  # an error here must not reach the hook, which allows the call on any error
            _RULES = False
    return _RULES


def split_paste(text):
    """(the pieces outside every pasted block, the pasted blocks). A block ends only at the closing tag that matches its opening
    tag, id and all; with none, everything after the opening tag is pasted."""
    outside, pasted, at = [], [], 0
    for m in PASTE_OPEN_RE.finditer(text):
        if m.start() < at:
            continue
        outside.append(text[at:m.start()])
        close = "</pasted_content%s>" % m.group(1)
        end = text.find(close, m.end())
        if end < 0:
            pasted.append(text[m.end():])
            at = len(text)
        else:
            pasted.append(text[m.end():end])
            at = end + len(close)
    outside.append(text[at:])
    return [p for p in outside if p.strip()], pasted


def _as_user_entry(d):
    """A user entry, or a message he sent while the model was working (a queued_command) in the same shape; else None."""
    if d.get("type") == "user":
        return d
    att = d.get("attachment")
    if d.get("type") != "attachment" or not isinstance(att, dict) or att.get("type") != "queued_command":
        return None
    return {"type": "user", "origin": att.get("origin"), "promptSource": att.get("promptSource") or d.get("promptSource"),
            "isMeta": d.get("isMeta") or att.get("isMeta"), "isSidechain": d.get("isSidechain"),
            "rowSource": d.get("rowSource") or att.get("rowSource"), "message": {"content": att.get("prompt")}}


def _his_words(d, paste_counts):
    """The pieces of one transcript entry that count as his words. paste_counts: this is his hub session on NX-01."""
    r = rules()
    entry = _as_user_entry(d)
    if not r or entry is None or entry.get("rowSource") in ("harness", "local"):
        return []
    if entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly"):
        return []  # a summary the model wrote of the conversation is not what he typed
    text = r.person_text(entry)
    if text is None or any(marker in text for marker in r.NOT_TYPED_MARKERS):
        return []
    outside, pasted = split_paste(text)
    if paste_counts and pasted and r.stated_in(text):
        outside += [m.group(1) or m.group(2) or "" for block in pasted for m in QUOTED_RE.finditer(block)]
    return outside


def _label_set(questions):
    out = set()
    for q in questions if isinstance(questions, list) else []:
        for o in (q.get("options") if isinstance(q, dict) else None) or []:
            if isinstance(o, dict) and o.get("label"):
                out.add(norm(str(o["label"])))
    return out


def _only_labels(answer, labels):
    """True when the normalized answer is nothing but option labels set one after another."""
    ends = {0}
    for i in range(len(answer)):
        if i in ends:
            for label in labels:
                if label and answer.startswith(label, i) and answer[i + len(label):i + len(label) + 1] in ("", " "):
                    ends.add(i + len(label) + 1)
    return bool(answer) and len(answer) + 1 in ends


def _without_ticked(answer, labels):
    """A multi-select answer is the ticked labels, then what was typed into Other, joined by commas. Take the labels off the front."""
    while answer:
        for cut in reversed([i for i, ch in enumerate(answer) if ch == ","] + [len(answer)]):
            head = norm(answer[:cut])
            if head and head in labels:
                answer = answer[cut + 1:].strip()
                break
        else:
            break
    return norm(answer)


def _note_card(d, ev):
    """Collect option labels from a card (tool_use) and, from its answer, the text typed into Other."""
    msg = d.get("message") or {}
    if d.get("type") == "assistant":
        for b in msg.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                ev.labels |= _label_set((b.get("input") or {}).get("questions"))
        return
    result = d.get("toolUseResult")
    if d.get("type") != "user" or not isinstance(result, dict) or "answers" not in result:
        return
    questions = result.get("questions")
    ev.labels |= _label_set(questions)
    by_question, multi = {}, set()
    for q in questions if isinstance(questions, list) else []:
        if isinstance(q, dict):
            by_question[str(q.get("question"))] = _label_set([q])
            if q.get("multiSelect"):
                multi.add(str(q.get("question")))
    answers = result.get("answers")
    for question, answer in (answers.items() if isinstance(answers, dict) else []):
        answer = str(answer)
        own = by_question.get(str(question), set())
        if answer.startswith("Hold") or norm(answer) in own or norm(answer) in ev.labels:
            continue  # a click on an option: not his words
        parts = [norm(x) for x in answer.split(",")]
        if len(parts) > 1 and all(x and (x in own or x in ev.labels) for x in parts):
            continue  # a multi-select answer: every part is a clicked label
        if _only_labels(norm(answer), own):
            continue  # the same, when a label itself holds a comma and so cannot be split on commas
        answer = " ".join(split_paste(answer)[0])  # what he pasted into the Other box is not typed
        typed = _without_ticked(answer, own) if str(question) in multi else norm(answer)
        if typed:
            ev.typed.append(typed)
    notes = result.get("annotations")
    for note in notes.values() if isinstance(notes, dict) else []:
        text = note.get("notes") if isinstance(note, dict) else None
        for part in split_paste(text)[0] if isinstance(text, str) else []:
            ev.typed.append(norm(part))


def load_evidence(path, include_current_text=True):
    """Evidence from one transcript file. An unreadable or missing file gives found=False."""
    ev = Evidence()
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except (OSError, TypeError):
        return ev
    ev.found = True
    r = rules()
    folder = os.path.basename(os.path.dirname(os.path.realpath(path)))
    lane_folder = bool(r) and any(marker in folder for marker in r.LANE_FOLDER_MARKERS)
    paste_counts = bool(r) and folder == r.hub_folder_name() and r.machine_is_nx01()
    with f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            _note_card(d, ev)
            if include_current_text:
                ev.typed += [norm(part) for part in _his_words(d, paste_counts) if norm(part)]
    if lane_folder or not r:
        ev.typed = []  # card text too; the option labels stay, so a click is still named as a click
    return ev


def projects_dir():
    return Path.home() / ".claude" / "projects"


def find_session_transcript(session_id):
    """The transcript file for an 8-or-more character session id under ~/.claude/projects, or None. Never searches outside it."""
    if not re.fullmatch(r"[0-9a-f]{8,36}", session_id or "", re.I):
        return None
    hits = sorted(glob.glob(str(projects_dir() / "*" / (session_id.lower() + "*.jsonl"))))
    return hits[0] if hits else None


# ---------------------------------------------------------------- reading a line

def is_pick(line):
    return bool(PICK_RE.search(line))


def _split_quote(rest, shell=False):
    """(quote, words after it) for the text after "DECISION (...):". The quote is None when it is not opened by a quotation mark.

    The quote ends at the last closing mark on the line. In a shell command it ends at the first closing mark that is followed
    by nothing or by a shell word (a redirect, a flag, a pipe), so the rest of the command is not taken for his words.
    A tab ends the text too (a tab-separated file keeps more columns after it)."""
    columns = rest.strip().split("\t")
    rest, later_columns = columns[0], " ".join(columns[1:])
    if not rest or rest[0] not in QUOTE_OPEN:
        return None, ""
    inner = rest[1:]
    end = -1
    if shell:
        for i, ch in enumerate(inner):
            if ch in QUOTE_CLOSE and i > 0:
                tail = inner[i + 1:]
                if not tail.strip(" \t.)]*_;'`") or SHELL_BOUNDARY_RE.match(tail):
                    end = i
                    break
    if end <= 0:
        end = max((inner.rfind(c) for c in QUOTE_CLOSE), default=-1)
    if end <= 0:
        return None, ""
    after = inner[end + 1:]
    dropped = later_columns
    if shell:
        m = SHELL_BOUNDARY_RE.search(after)
        if m:
            after, dropped = after[:m.start()], after[m.start():] + " " + later_columns
    after = after.strip(" \t.)]*_;'`")
    if not after and _claim_words(dropped):
        after = dropped.strip()  # a claim hidden behind a shell word or a column is still a claim
    return inner[:end], after


def parse_decision(line, shell=False):
    """(meta, quote) for a DECISION line, quote None when it has no quoted text; None when the line is not a DECISION line."""
    if shell:
        line = line.replace('\\"', '"')
    m = DECISION_RE.search(line)
    if not m:
        return None
    return m.group(1), _split_quote(m.group(2), shell)[0]


def decision_extras(line, shell=False):
    """(words before the DECISION, words after its closing quote). Both must be empty for the line to stand on his quote alone."""
    if shell:
        line = line.replace('\\"', '"')
    m = DECISION_RE.search(line)
    if not m:
        return "", ""
    before = re.sub(LEAD, "", line[:m.start()]).strip()
    return before, _split_quote(m.group(2), shell)[1]


def header_problem(meta):
    parts = [p.strip() for p in meta.split(",")]
    if not parts or parts[0].lower() != "jonathan":
        return "the header must start with Jonathan"
    rest = ", ".join(parts[1:])
    if not DATE_RE.search(rest) or not TIME_RE.search(rest):
        return "the header needs the date and the time he said it"
    where = TIME_RE.sub(" ", DATE_RE.sub(" ", rest))
    if len(re.sub(r"[\s,]+", " ", where).strip()) < 3:
        return "the header needs where he said it (terminal, session)"
    return None


def _claim_hits(r, text):
    """Every match of r in text, including ones that overlap an earlier match (a negated 'he ... decided' must not hide a later 'Jonathan approved')."""
    pos = 0
    while pos <= len(text):
        m = r.search(text, pos)
        if not m:
            return
        yield m
        pos = m.start() + 1


def _verb_claim(text, gh_post=False):
    """True when a subject ("Jonathan", "he", "the user") has, within the same sentence, a verb of deciding that is not negated."""
    for who in VERB_SUBJECT_RE.finditer(text):
        sentence = re.split(r"\.(?=\s|$)|\n", text[who.end():], maxsplit=1)[0]  # the dot in a file name does not end it
        screen = (gh_post and who.group().lower() == "the user" and SCREEN_LEAD_RE.search(text[:who.start()])
                  and UI_RE.search(text) and not ACTION_RE.search(text))
        for verb in VERB_RE.finditer(sentence):
            if verb.start() > MAX_VERB_GAP:
                break
            if screen or NEGATES_VERB_RE.search(text[:who.end() + verb.start()]):
                continue
            return True
    return False


def _only_waiting(text, m):
    """True when the phrase is only asked for or waited on, and nothing after it says it happened."""
    lead = re.split(r"[.!?;]\s", text[:m.start()])[-1]  # only the same sentence counts
    rest = text[m.end():]
    if HAPPENED_RE.search(rest):
        return False
    if IMPERATIVE_TAIL_RE.search(lead):
        return m.group().lower() == "his word" and bool(re.match(r"\s+via\b", rest, re.I))
    if not (PENDING_TAIL_RE.search(lead) and WAIT_REST_RE.search(rest)):
        return False
    clause = re.split(r"[,:;(|]|\s[-\u2013\u2014]\s", lead)[-1]
    return not NEGATED_WAIT_RE.search(clause) or bool(RULE_RE.search(lead))


def _claim_words(text, in_pick=False, gh_post=False):
    """True when the text says he decided something. A negated verb ("he has not decided") is not a claim, and neither is a wait for his
    word ("Waiting on his word", "needs his OK"). In a PICK only the plain claims count. gh_post: see UI_RE."""
    for i, r in enumerate(CLAIM_RES):
        if in_pick and i not in (1, 3):
            continue  # in a PICK only a plain "he decided" or "approved by him" counts; "his answer" is how a PICK explains itself
        if i == 1:
            if _verb_claim(text, gh_post):
                return True
            continue
        for m in _claim_hits(r, text):
            if i in (0, 2) and _only_waiting(text, m):
                continue
            return True
    return False


def claim_kind(line, gh_post=False):
    """'decision', 'pick', 'claim' (a claim in no accepted form) or None (not about a decision of his)."""
    if DECISION_RE.search(line):
        # words in front of the DECISION that themselves claim he decided something are a second, unquoted claim
        before, _ = decision_extras(line)
        if _claim_words(before):
            return "claim"
        return "decision"
    if is_pick(line):
        # a PICK line is only a pick: a claim in the words after the label is still a claim
        return "claim" if _claim_words(PICK_RE.sub("", line, count=1), in_pick=True) else "pick"
    if UNCONFIRMED_RE.search(line):
        return None
    if LOOSE_DECISION_RE.search(line) and re.search(r"\bJonathan\b", line, re.I):
        return "claim"  # shaped like a DECISION line but not well formed: it must not slip through unchecked
    return "claim" if _claim_words(line, gh_post=gh_post) else None


def claims_in(text, gh_post=False):
    """[(line number, line, kind)] for every line about a decision of his."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        kind = claim_kind(line, gh_post)
        if kind:
            out.append((n, line, kind))
    return out


# ---------------------------------------------------------------- judging a quote

def _fragments(quote):
    parts = re.split(r"\.{3}|\u2026|\[\.\.\.\]", quote)
    return [norm(p) for p in parts if norm(p)]


def _in_text(fragments, typed):
    """True when every fragment occurs, in order, in one typed message (whole words only)."""
    pad = " " + typed + " "
    at = 0
    for frag in fragments:
        i = pad.find(" " + frag + " ", at)
        if i < 0:
            return False
        at = i + len(frag) + 1
    return True


def quote_traces(quote, typed_messages):
    frags = _fragments(quote)
    if not frags:
        return False
    whole = " ".join(frags)
    for typed in typed_messages:
        if len(frags) == 1:
            if (len(whole) >= MIN_QUOTE_CHARS and _in_text(frags, typed)) or whole == typed:
                return True
        elif all(len(f) >= MIN_FRAGMENT_CHARS for f in frags) and _in_text(frags, typed):
            return True
    return False


class Context:
    """The transcripts a quote may be checked against: the current one and any session a header names."""

    def __init__(self, transcript=None, lane=False, search_projects=False):
        self.transcript = transcript
        self.lane = lane
        self.search_projects = search_projects
        self._cache = {}
        self._all = None

    def _load(self, path, include_text=True):
        key = (path, include_text)
        if key not in self._cache:
            self._cache[key] = load_evidence(path, include_text)
        return self._cache[key]

    def current(self):
        if not self.transcript:
            return Evidence()
        return self._load(self.transcript, include_text=not self.lane)

    def session(self, session_id):
        path = find_session_transcript(session_id)
        if path and self.lane and self.transcript and os.path.realpath(path) == os.path.realpath(self.transcript):
            return Evidence()  # a lane naming its own session would vouch for the prompt the hub wrote it
        return self._load(path) if path else Evidence()

    def everything(self):
        if self._all is None:
            ev = Evidence()
            for p in sorted(glob.glob(str(projects_dir() / "*" / "*.jsonl"))):
                one = self._load(p)
                ev.typed += one.typed
                ev.labels |= one.labels
                ev.found = ev.found or one.found
            self._all = ev
        return self._all


def judge_decision(line, ctx, shell=False):
    """('TRACED', '') or (code, message) for a DECISION line. Codes: bad-header, no-quote, card, not-found, no-source."""
    parsed = parse_decision(line, shell)
    if parsed is None:
        return "no-quote", "this is not a DECISION line. " + NO_QUOTE_FIX
    meta, quote = parsed
    bad = header_problem(meta)
    if bad:
        return "bad-header", "DECISION header: " + bad + ". " + NO_QUOTE_FIX
    if not quote or not quote.strip():
        return "no-quote", "DECISION has no quoted words. " + NO_QUOTE_FIX
    _, after = decision_extras(line, shell)
    if after:
        return "no-quote", ("there are words after the closing quote (\"%s\"), and they are not his. Put them on their own line "
                            "as PICK (not approved), or take them out. " % after[:60] + NO_QUOTE_FIX)
    cited = SESSION_RE.search(meta)
    sources = [ctx.current()]
    if cited:
        ev = ctx.session(cited.group(1))
        if not ev.found:
            if not any(quote_traces(quote, s.typed) for s in sources):
                return "no-source", ("the transcript of session %s is not on this machine, so the quote cannot be checked. Name a "
                                     "session whose transcript is kept, or write it as PICK (not approved)." % cited.group(1))
        sources.append(ev)
    elif ctx.search_projects:
        sources.append(ctx.everything())
    if any(quote_traces(quote, s.typed) for s in sources):
        return "TRACED", ""
    labels = set().union(*(s.labels for s in sources))
    nq = norm(quote)
    if nq and any(nq == label or (len(nq) >= 4 and nq in label) for label in labels if label):
        return "card", ("this quote is a card option label (\"%s\"), and a card click is not his typed word. "
                        "Record it as PICK (not approved): <the pick>, and ask him to type his answer." % quote.strip()[:60])
    if not rules():
        return "not-found", ("approved_text.py beside decision_quotes.py is missing or too old, so no message can be counted as his. "
                             "Install it, or write the line as PICK (not approved).")
    return "not-found", ("this quote is not in any message he typed in %s. Check his exact words and quote them, or write it as "
                         "PICK (not approved). Pasted text counts only as quoted words with date, time and source in his hub session "
                         "on NX-01; a suggested prompt he accepted never counts." %
                         ("the current transcript or session " + cited.group(1) if cited else "the current transcript"))


def check_text(text, ctx, shell=False, gh_post=False):
    """[(line number, line, code, message)] for every claim in the text that fails. Empty means the text is fine."""
    problems = []
    for n, line, kind in claims_in(text, gh_post=gh_post):
        if kind == "pick":
            continue
        if kind == "claim":
            problems.append((n, line, "no-quote", "this line says Jonathan decided something but gives no quote of his words. " + NO_QUOTE_FIX))
            continue
        code, message = judge_decision(line, ctx, shell)
        if code != "TRACED":
            problems.append((n, line, code, message))
    return problems


# ---------------------------------------------------------------- audit

def audit_status(kind, line, ctx):
    if kind == "claim":
        return "UNCONFIRMED-card" if re.search(r"\bcard\b", line, re.I) else "UNCONFIRMED-no-quote"
    code, _ = judge_decision(line, ctx)
    return {"TRACED": "TRACED", "card": "UNCONFIRMED-card", "no-source": "NO-SOURCE-KEPT",
            "bad-header": "UNCONFIRMED-no-quote", "no-quote": "UNCONFIRMED-no-quote", "not-found": "UNCONFIRMED-not-found"}[code]


def _skipped(path, skip_prefixes):
    p = os.path.realpath(path)
    return any(p == s or p.startswith(s.rstrip("/") + "/") for s in skip_prefixes)


def _iter_files(paths):
    for raw in paths:
        p = Path(raw).expanduser()
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix in (".md", ".tsv", ".txt"):
                    yield f
        elif p.is_file():
            yield p


def audit(paths, skip_prefixes=(), search_projects=False):
    ctx = Context(search_projects=search_projects)
    rows = []
    for f in _iter_files(paths):
        if _skipped(str(f), skip_prefixes):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        day = datetime.date.fromtimestamp(f.stat().st_mtime).isoformat()
        for n, line, kind in claims_in(text):
            if kind == "pick":
                continue
            claim = " ".join(line.split())[:300].replace("\t", " ")
            rows.append((day, "%s:%d" % (f, n), audit_status(kind, line, ctx), claim))
    return rows


# ---------------------------------------------------------------- command line

def _read(arg):
    return sys.stdin.read() if arg == "-" else Path(arg).expanduser().read_text(encoding="utf-8", errors="replace")


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--transcript")
    c.add_argument("--lane", action="store_true")
    k = sub.add_parser("claims")
    k.add_argument("file")
    a = sub.add_parser("audit")
    a.add_argument("paths", nargs="+")
    a.add_argument("--skip", help="a file listing path prefixes (one per line) the audit must not read")
    a.add_argument("--search-projects", action="store_true", help="when a DECISION names no session, look through every kept transcript")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        ctx = Context(args.transcript, lane=args.lane or os.environ.get("AFA_LANE") == "1")
        problems = check_text(_read(args.file), ctx)
        for n, line, code, message in problems:
            print("line %d [%s]: %s" % (n, code, message))
        return 1 if problems else 0
    if args.cmd == "claims":
        for n, line, kind in claims_in(_read(args.file)):
            print("%d\t%s\t%s" % (n, kind, line.strip()[:200]))
        return 0
    skips = []
    if args.skip:
        skips = [os.path.realpath(os.path.expanduser(s.strip())) for s in Path(args.skip).expanduser().read_text().splitlines()
                 if s.strip() and not s.startswith("#")]
    print("date\tfile:line\tstatus\tclaim")
    for row in audit(args.paths, skips, args.search_projects):
        print("\t".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())

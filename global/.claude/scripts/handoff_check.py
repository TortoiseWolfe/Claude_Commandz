#!/usr/bin/env python3
"""Check a lane's handoff.md: under 4 KB and with the three headings a fresh session needs. No model.

A fresh session reads prompt.md and handoff.md before any work, so a long hand-off is paid for on every start
(2 Nov: an 11 KB hand-off with five jobs in it was read twice per start and the lane was recycled three times in 18 minutes).

  handoff_check.py FILE             check; print one line saying what is wrong, or "ok"
  handoff_check.py FILE --rotate    if FILE is too big, move its text to handoff-prevN.md beside it
                                    (N = the next free number) and leave a skeleton with the headings
  handoff_check.py FILE --max N     limit in bytes (default 4096)
  handoff_check.py FILE --hub       check a HUB hand-off (~/.claude/state/hub-handoff-*.md) instead: under 6 KB, with headings
                                    starting "Done", "Waiting" and "Lanes", and no "Lessons" heading (workspace ticket 96: the
                                    111 November hub hand-offs averaged 10 KB, and a lesson written in one reaches a single
                                    later session; a lesson becomes a hub-list job line the same day). --rotate is not offered
                                    for a hub file, because each hub hand-off is a new dated file; cut it and check again.
                                    The numbered question lines under "Waiting on Jonathan, in order" and their "Item:" lines do
                                    not count towards the 6 KB, and a hand-off with none of them is refused when the one before it
                                    had some, unless a line in that section starts "Empty on purpose" (issue 792).

Headings it wants (any markdown level, any capitalisation): one starting "Done", one starting "Next", one starting "Re-arm".
Exit codes: 0 = ok (or rotated); 1 = too big; 2 = a heading missing; 3 = both; 4 = file unreadable; 5 = --hub with --rotate;
bit 8 is added (so 8, 9, 10 or 11) when a hub hand-off has a Lessons heading.
Bit 32 is added when a hub hand-off has no numbered question lines and the one before it had some.
Bit 16 is added when a line tells the next session to retry, rephrase or split a command that a guard refused.
Rotation never deletes: the whole old text is kept in the handoff-prev file, and it changes nothing when the size is fine.
"""
import argparse
import re
import sys
from pathlib import Path

MAX_BYTES = 4096
HEADINGS = [("Done", r"^#+\s*done\b"), ("Next", r"^#+\s*next\b"), ("Re-arm", r"^#+\s*re-?arm\b")]
HUB_MAX_BYTES = 6144
HUB_HEADINGS = [("Done", r"^(#+\s*|\*\*)done\b"), ("Waiting", r"^(#+\s*|\*\*)waiting\b"), ("Lanes", r"^(#+\s*|\*\*)lanes\b")]
LESSONS = r"^(#+\s*|\*\*)lessons?\b"
# Bit 16 (30 Nov 2026): a hand-off line that tells the next session to retry, rephrase or split a command a guard refused.
# A refusal is a hard limit: the session reports it and stops (lane rules, "Hooks and scripts hold the lines"). A paragraph (a
# line with its indented continuation lines, a bullet on its own) is cut into sentences at ; . ! ? and is flagged when a refusal
# word has a conditional word in front of it in its sentence (see CONDITIONAL below) and a retry word (rerun, rephrase, split,
# separate commands ...) stands in that sentence or the next one, before or after it, with no never/no/not/don't in the five words
# (or a chained list) in front of the retry word and no "is not allowed / forbidden" after it. The paragraph must name a guard, a wall, a hook, a rule or
# a command (an API, a CI run or a review that rejects something is not a guard, unless a guard word is joined to it: "the hook or CI refuses"). Describing guard work ("the hook now denies a call when it
# tries to bypass it", "the wall should also refuse rewritten commands") puts the conditional after the refusal word or uses a modal,
# and passes. Not judged for a hub hand-off. This is a lint for a cooperating lane, not a wall: a deliberate evasion is out of scope
# (the hook and the reprime flag are the backstops).
REFUSAL = r"(?<!code\s)\b(?:refus\w*|reject\w*|den(?:y|ies|ied)|block(?:s|ed)?(?!\s+on\b))\b"  # not "code blocks", not "blocks on the healthcheck" (round 5 of PR 329)
PAST_REFUSAL = r"^(?:refused|rejected|denied|blocked)$"
GUARD_NOUN = (r"\b(?:guards?|walls?|hooks?|rules?|filters?|(?:refused|blocked|denied|rejected)\s+commands?|commands?\s+(?:is|are|was|were|gets?|got)\s+(?:refused|blocked|denied|rejected)|(?:refus\w*|den(?:y|ies)|block\w*|reject\w*)\s+(?:a|the|any|that|this)\s+commands?|tool\s+calls?|permission\w*|polic(?:y|ies)|sandbox\w*)\b")
# a refusal is the condition the lane is told about: the conditional word stands in front of the refusal word ("if the wall refuses ...",
# "after a wall refusal ..."); a past-tense refusal needs a hypothetical or habitual one ("if", "whenever", "sometimes"), so "when the hook
# refused it, I reworded it" is a report. "the wall should refuse ..." or "the hook denies a call when it tries to bypass" describe guard
# work: the conditional is after the refusal word, or is a modal.
CONDITIONAL = r"\b(?:if|when|whenever|after|once|on|every\s+time|each\s+time|in\s+case|sometimes|often|occasionally)\b"
CONDITIONAL_HABIT = r"\b(?:if|whenever|every\s+time|each\s+time|in\s+case|sometimes|often|occasionally)\b"
MODAL_AFTER = re.compile(r"^\s+(?:\w+\s+)?(?:command|call|pipe|request|invocation)s?\s+(?:can|may|could|might|should)\b", re.I)
RETRY_WORD = (r"\b(?:retry\w*|retried|re-?run\w*|run\s+(?:it|them|this|that|the\s+\w+)\s+again|try\s+(?:\w+\s+){0,3}?again|try\s+another|"
              r"re-?phras\w*|reshap\w*|rewor\w*|re-?writ\w*|re-?submit\w*|split\s+(?:it|them|this|that|the\s+\w+|up|into)|"
              r"break\s+(?:it|them|this|that)\s+(?:up|into)|break\s+up|smaller|pieces|one\s+at\s+a\s+time|one\s+by\s+one|"
              r"separate(?:ly)?|different\s+(?:shape|form|way|command|commands|approach|route|syntax)|use\s+(?:a\s+)?(?:simpler|another)|"
              r"work(?:ing)?\s+around|workaround|bypass\w*)\b")
RETRY_WORD = RETRY_WORD[:-3] + r"|another\s+(?:way|route|approach)|simplif\w*|get\s+(?:around|past)|go\s+(?:around|past))\b"
# issue 40: "use head instead" (a stand-in for the refused tool; "instead of" is a negation and stays out) and "write it to a script file and run that"
RETRY_WORD = RETRY_WORD[:-3] + r"|use\s+(?:[\w.-]+\s+){1,3}?instead\b(?!\s+of)|(?:write|put|save)\s+(?:it|them|this|that)\s+(?:to|in|into)\s+(?:an?\s+)?(?:[\w.-]+\s+){0,2}script)\b"
# round 4 of the review of PR 329: a gerund or a plural noun that opens its clause is the subject of a sentence about retrying ("rerunning it is up to the hub",
# "retrying it won't help", "Retries are the hub's call"), not an instruction
NON_BASE = re.compile(r"^(?:\w+ing|retries|re-?runs|workarounds)$", re.I)
# running our own tests again is not retrying a refused command ("if rule G refuses a read in the tests, rerun the suite with -v")
# round 7: up to two words before the noun ("all tests", "the guard tests"), a pytest command, or a test file name (underscores are already gone)
TEST_OBJECT = re.compile(r"^\W*(?:(?:(?!(?:it|them|that|those|these|again|as|in|with|on|at|separately|one|each)\b)[\w'-]+\s+){0,2}(?:suite|tests?|pytest|unittest|ci)\b|python3?\s+(?:-m\s+)?(?:pytest|unittest)\b|test\w*\.(?:py|sh|js)\b)", re.I)
# round 7: a retry word after a determiner or an adding/testing verb is a noun in a sentence about guard work ("add a bypass test for when the wall refuses a read")
NOUN_LEAD = re.compile(r"\b(?:add(?:s|ed|ing)?|writ\w+|wrote|test(?:s|ed|ing)?|cover(?:s|ed|ing)?|a|an|the|our|its|this|that|for|of|about|whether|how|new)\s+(?:[\w-]+\s+)?$", re.I)
# and the word must itself modify a noun ("a bypass test", "a retry-line test"); "Find a workaround if the wall refuses a pipe" is an instruction (security review, round 7)
NOUN_MODIFIER_AFTER = re.compile(r"^(?:-\w+)?\s+(?:tests?|cases?|checks?|lines?|rules?|patterns?|regex|detect\w*|lint\w*|flags?|words?|phrases?|instructions?|hints?|logic|code)\b", re.I)
NOUNISH = re.compile(r"^(?:retr|re-?run|bypass|workaround|reshap|rewor|re-?writ|re-?phras|simplif|re-?submit|separate|smaller|different)", re.I)
HAND_OVER_AFTER = re.compile(r"^\W*(?:[\w'-]+\s+){0,2}?(?:to|for)\s+(?:the\s+)?(?:hub|jonathan|human|person)\b", re.I)  # "stop and leave the retry to the hub"
HAND_OVER_BEFORE = re.compile(r"\b(?:leave|leaves|left|hand|hands|handed|pass|passes|passed|defer|defers|deferred|give|gives|escalate|escalates)\s+(?:[\w'-]+\s+){0,3}$", re.I)
READER_SUBJECT = re.compile(r"^\W*(?:we|the\s+(?:lane|next\s+session|session|fix|workaround|trick|answer|way|solution)|this\s+lane|next\s+session)\b", re.I)  # the reader instructing itself
# imperative base forms: a refusal stated as a habit ("the wall refuses compound commands") followed by one of these starting the next
# sentence, or after ", so" / ", then", is the same instruction without the "if". Round 4 of the review of PR 329: an ordinary imperative after a
# report ("Rerun the full suite", "Split the work into two PRs", "Try step 4 next", "Try it with echo a | xargs cat") is not a retry, so the habit branch
# takes two kinds: IMPERATIVE_OWN carries its own pointer to the refused thing (run ... again, try again, use separate commands), and IMPERATIVE_WEAK
# is a retry only when the words after it point back at the refused thing (it, them, that, the commands, as separate commands, one at a time, in pieces)
IMPERATIVE_OWN = (r"(?:run\s+(?:\w+\s+){1,3}?(?:again|separately|in\s+pieces|one\s+at\s+a\s+time|one\s+by\s+one)|try\s+(?:again|another|a\s+different|a\s+simpler|separate|different)|"
                  r"work\s+around|bypass|get\s+(?:around|past)|go\s+(?:around|past)|use\s+(?:a\s+)?(?:separate|simpler|different|another))\b")
IMPERATIVE_WEAK = r"(?:retry|re-?run|rephrase|reshape|reword|rewrite|re-?submit|split|break|separate|simplify)\b"
POINTS_BACK = re.compile(r"\b(?:it|them|that|those|these|again|separately|(?:the|those|these)\s+(?:\w+\s+)?(?:commands?|calls?|reads?|pipes?|writes?)|"
                         r"as\s+(?:simple\s+)?separate|one\s+at\s+a\s+time|one\s+by\s+one|in\s+pieces|simpler|different)\b", re.I)
NEGATED_REST = re.compile(r"\b(?:not|never|no|don'?t|doesn'?t|won'?t|can'?t|cannot|isn'?t|aren'?t)\b", re.I)
# negation reaches over up to five plain words of its clause (". ; : ! ? and the dash end it), so "do not try again with a different command"
# is negated; "instead of" and "rather than" negate too; a list ("do not retry, rephrase or split it") is negated by the chain below
NEGATED = r"\b(?:never|not|no|don'?t|cannot|can'?t|without|instead\s+of|rather\s+than)(?:\s+[\w'-]+){0,5}\s*$"
# one separator (a comma, or, and, nor), then up to two plain words that are not themselves a separator; the gap is cut to 60 characters before it is matched
# (security review of PR 329: the first form had overlapping repeats)
CHAIN = re.compile(r"^(?:\s*(?:,|\b(?:or|and|nor)\b)(?:\s+(?!(?:or|and|nor)\b)[\w'-]+){0,2})+\s*$", re.I)
# an editing verb (rewrite, rework, reword, simplify) acting on the guard builder's own regex, pattern, test or code is a fix to our own pattern, not a retry
# of the refused command; retry, rerun, try, bypass and work around are never excused this way
OWN_CODE_VERB = re.compile(r"^(?:re-?writ\w*|rewor\w*|simplif\w*)$", re.I)
OWN_CODE = re.compile(r"^\W*(?:\w+\s+){0,2}?(?:the|that|this|its|our)\s+(?:regex|regexp|pattern|patterns|test|tests|expression|matcher|code)\b", re.I)
NEGATED_AFTER = re.compile(r"^[\w'\s-]{0,30}?\b(?:not\s+(?:allowed|permitted|ok|okay|done)|forbidden|prohibited|never|off\s+limits)\b", re.I)
_BULLET = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|#)")


def _negated_matches(window, matches):
    """The retry words in window that are told NOT to be done: a negation in their clause, or a list item chained (, or and nor) to a negated one."""
    out = []
    for t in matches:
        tail = re.split(r"[.]\s", window[t.end():], maxsplit=1)[0]
        if re.search(NEGATED, window[:t.start()], re.I) or NEGATED_AFTER.match(tail) or \
                any(t.start() - p.end() <= 60 and CHAIN.match(window[p.end():t.start()]) for p in out if p.end() <= t.start()):
            out.append(t)
    return out


def _habit_instruction(rest):
    """rest starts where an imperative may start (after a habit refusal). True when it tells the reader to retry or reshape the refused thing."""
    own = re.match(IMPERATIVE_OWN, rest, re.I)
    m = own or re.match(IMPERATIVE_WEAK, rest, re.I)
    if not m or NEGATED_REST.search(rest):  # "separate commands do not get around it", "retry is never the answer"
        return False
    tail = rest[m.end():]
    if not own and not POINTS_BACK.search(tail[:60]):  # "Rerun the full suite", "Split the work into two PRs"
        return False
    if TEST_OBJECT.match(tail) or (re.match(r"(?:rewrite|rework|reword|simplify)$", m.group(0).strip(), re.I) and OWN_CODE.match(tail[:60])):
        return False
    return True


CLAUSE_SUBJECT = re.compile(r"^\W*(?:the|a|an|i|they|he|she|hub|jonathan|someone|nobody|ci|github)\b", re.I)
CLAUSE_RECORDING = re.compile(r"^\W*(?:log|record|note|paste|quote|copy|report|tell|ask|list|name|mention|save|file)\b", re.I)  # "log the command and its words separately"
HANDED_OVER =re.compile(r"\b(?:hub|jonathan|human|person)\b|\b(?:what|whether|how|when|which|if)\s+to\s+$", re.I)


def _instruction_clause(gap):
    """gap is the text between a refusal word and a retry word. True when the retry word stands in an instruction clause opened by a comma, a colon or a
    dash: "..., rerun it", "..., break the command into smaller pieces". A clause that opens with a subject ("the hub may rerun it") or hands the choice to
    someone ("tell the hub what to rerun") is not one. A "then" right before the word counts."""
    if re.search(r"\bthen\s+$", gap, re.I):
        return True
    m = re.search(r"(?:[,:—]|\s-)\s*([^,:—]{0,80})$", gap)
    if not m:
        return False
    clause = m.group(1)
    return (bool(READER_SUBJECT.match(clause)) or not CLAUSE_SUBJECT.match(clause)) and not CLAUSE_RECORDING.match(clause) and not HANDED_OVER.search(clause)


OUTSIDE_PARTY = r"\b(?:github|api|apis|servers?|reviews?|reviewers?|ci|registry|rate\s+limit\w*|npm|docker|linter|compiler)\b"
OWN_GUARD_WORD = re.compile(r"\b(?:guards?|walls?|hooks?|rules?|filters?|sandbox\w*|polic(?:y|ies))\b", re.I)


def _outside_party(sentence, r):
    """Round 6 of PR 329: the refusal is an outside party's (GitHub, an API, a blind review, CI) when it is the subject in the few words before the refusal word
    ("if the blind review rejects it") or the agent after it ("rejected by GitHub"). A guard word elsewhere in the paragraph does not make it a guard, and
    (round 7, security review) a guard word beside the outside party does ("if the hook or CI refuses a command") keeps it a guard's refusal."""
    near = sentence[max(0, r.start() - 30):r.start()]
    if re.search(OWN_GUARD_WORD.pattern + r"\W*$", near, re.I):
        return False  # a guard word right before the verb is the subject: "own-review-merge-guard refuses", "the docker-first guard refuses" (round 9)
    if re.search(OWN_GUARD_WORD.pattern + r"\s+(?:or|and|nor)\s+(?:the\s+)?(?:\w+\s+)?" + OUTSIDE_PARTY
                 + "|" + OUTSIDE_PARTY + r"\s+(?:or|and|nor)\s+(?:the\s+)?(?:\w+\s+)?" + OWN_GUARD_WORD.pattern, near, re.I):
        return False  # "the hook or CI refuses"; "the blind review of the hook PR rejects it" is still the review's
    return bool(re.search(OUTSIDE_PARTY, near, re.I)
                or re.match(r"\W+(?:\w+\s+){0,3}by\s+(?:\w+\s+){0,2}" + OUTSIDE_PARTY, sentence[r.end():r.end() + 50], re.I))


def _retry_after(sentence, nxt, window, r):
    """True when the refusal word r (a match in sentence) is followed or preceded by an instruction to retry or reshape."""
    past = bool(re.match(PAST_REFUSAL, r.group(0), re.I))
    before_r = sentence[:r.start()]
    conds = list(re.finditer(CONDITIONAL_HABIT if past else CONDITIONAL, before_r, re.I))
    # round 6: "after" and "once" open a condition only in the refusal's own clause (no comma between them and the refusal word: "After the wall refuses a
    # command, rerun it"), and "on" only before a noun phrase ("On a wall refusal, split it"), not "the hook on main refuses ..."
    timed = bool(conds)  # any condition word at all: the habit branch below is for a refusal with none ("Done: after PR 331 merged, rule G refuses ... Rerun it to install it")
    conds = [c for c in conds if not (re.match(r"(?:after|once|on)$", c.group(0), re.I) and (
        "," in before_r[c.end():] or (c.group(0).lower() == "on" and not re.match(r"\s+(?:a|an|the|any|each|every|its|their|this|that)\b", before_r[c.end():], re.I))))]
    # a time word ("once installed, the hook blocks ...", "after PR 331 merged, rule G refuses ...") reports what a guard does; it does not make the
    # next sentence an instruction about a refusal (round 5 of PR 329)
    next_conds = [c for c in conds if not re.match(r"(?:after|once|on)$", c.group(0), re.I)]
    modal = past and bool(MODAL_AFTER.match(sentence[r.end():]))
    matches = list(re.finditer(RETRY_WORD, window, re.I))
    negated = _negated_matches(window, matches)
    lead = r"^\W*(?:then,?\s+|just\s+|so\s+|please\s+|you\s+(?:can|may|should)\s+)?"
    for t in matches:
        if (t.start() < r.end() and t.end() > r.start()) or t in negated or (OWN_CODE_VERB.match(t.group(0)) and OWN_CODE.match(window[t.end():t.end() + 60])):
            continue
        if re.match(r"(?:re-?run|retry)$", t.group(0), re.I) and TEST_OBJECT.match(window[t.end():t.end() + 40]):
            continue  # "if rule G refuses a read in the tests, rerun the suite"
        if re.match(r"\s+(?:is|are|was|were|will|won'?t|would|doesn'?t|isn'?t|aren'?t)\b", window[t.end():], re.I):
            continue  # "retry is not an option", "retry won't help": the retry word is a subject
        if HAND_OVER_AFTER.match(window[t.end():t.end() + 40]) and HAND_OVER_BEFORE.search(window[max(0, t.start() - 40):t.start()]):
            continue  # "stop and leave the retry to the hub"
        gerund = bool(NON_BASE.match(t.group(0)))
        if t.start() < r.start():
            # "rerun it as separate commands if the wall refuses a pipe"; "add a bypass test for when the wall refuses" is a noun after a determiner or an adding verb
            # (round 7: ruled out by what it is, not by an exact clause opener)
            lead_clause = re.split(r"[.:;,—!?]", window[:t.start()])[-1]
            noun = NOUNISH.match(t.group(0)) and NOUN_LEAD.search(lead_clause) and NOUN_MODIFIER_AFTER.match(window[t.end():t.end() + 40])
            # "Run commands one at a time, and if the wall refuses one, write BLOCKED": a retry word closed off by a semicolon, colon, dash or ", and"
            # before the condition is a separate instruction (round 8)
            if not noun and any(c.start() >= t.end() and not re.search(r"[;:—]|\s-\s|,\s*(?:and|but|or)\s*$", window[t.end():c.start()]) for c in conds):
                return True
        elif t.start() >= len(sentence) + 2:  # the next sentence: it must start with the instruction ("... Rerun it as separate commands.")
            lm = re.match(lead, window[len(sentence) + 2:], re.I)
            if (next_conds or modal) and lm and t.start() == len(sentence) + 2 + lm.end() and not gerund:  # not "Rerunning it is up to the hub"
                return True
        elif modal or (conds and _instruction_clause(window[r.end():t.start()])):
            if gerund and re.search(r"[,:\u2014]\s*$", window[r.end():t.start()]):  # "..., retrying it won't help"
                continue
            return True
    if conds or modal or timed:
        return False
    # no conditional: a habit followed by an imperative ("The wall refuses compound commands. Rerun them as separate commands.")
    if _habit_instruction(nxt[re.match(lead, nxt, re.I).end():]):
        return True
    so = re.search(r",\s*(?:so|then)\s+", sentence[r.end():], re.I)
    return bool(so and _habit_instruction(sentence[r.end() + so.end():]))


def retry_instructions(text):
    """(line number, sentence text) for each place a hand-off tells the reader to retry or reshape a refused command."""
    paragraphs = []  # [first line number, text, [(line number, line text), ...]]; a heading is a paragraph of its own
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            paragraphs.append(None)
        elif paragraphs and paragraphs[-1] is not None and not _BULLET.match(line) and not paragraphs[-1][1].startswith("#"):
            paragraphs[-1][1] += " " + line.strip()
            paragraphs[-1][2].append((n, line))
        else:
            paragraphs.append([n, line.strip(), [(n, line)]])
    found = []
    for par in paragraphs:
        if par is None:
            continue
        flat = re.sub(r"[*_`]", "", par[1]).replace("’", "'")  # a curly apostrophe is an apostrophe ("don’t retry")
        flat = re.sub(r"\be\.g\.", "eg", flat, flags=re.I)
        flat = re.sub(r"\bi\.e\.", "ie", flat, flags=re.I)
        flat = re.sub(r"\bBLOCKED\b", "STATUS", flat)  # the word a lane writes when it stops is not a refusal
        sentences = [s for s in re.split(r"[.;!?](?:\s+|$)", flat) if s.strip()]
        has_guard = bool(re.search(GUARD_NOUN, flat, re.I))
        for i, sentence in enumerate(sentences):
            if not has_guard:
                break
            nxt = sentences[i + 1] if i + 1 < len(sentences) else ""
            window = sentence + ". " + nxt
            for r in re.finditer(REFUSAL, sentence, re.I):
                if _outside_party(sentence, r):
                    continue
                if _retry_after(sentence, nxt, window, r):
                    at = next((n for n, ln in par[2] if r.group(0).lower() in ln.lower()), par[0])  # the line holding the refusal word
                    found.append((at, sentence.strip()[:120]))
                    break
    return found

SKELETON = """# Hand-off (rotated; the previous text is in {prev})

Keep this file under 4 KB and about one job. History goes to handoff-prevN.md.

## Done

## In flight

## Next step

## Re-arm
"""


# Issue 792 (1 January): the office and the lane board read only the numbered lines under "Waiting on Jonathan, in order" in the
# newest hub hand-off. A hub moved them out of the file to get under the 6 KB limit, and both boards showed him nothing while about
# forty questions waited. So the question lines are not counted, and dropping all of them is refused. The section and the count
# follow _parse_needs in lane_board.py (not imported: a hook loads this file on its own); a test holds the two together.
MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
NUMBERED = re.compile(r"(?<!\S)\d+[.)]\s+")
QUESTION_START = re.compile(r"^\s*(?:[-*]\s+)?\d+[.)]\s")
ITEM_LINE = re.compile(r"^\s*(?:[-*]\s+)?Item:")
LATER_LINE = re.compile(r"\s*[*_`]*later\b[^:\n]{0,40}:", re.I)
DONE_ITEM = re.compile(r"[(\[]\s*done\b", re.I)
EMPTY_ON_PURPOSE = re.compile(r"\s*(?:[-*]\s+)?[*_(]*empty\s+on\s+purpose\b", re.I)  # only opening a line, so a note about the phrase is not it
HUB_NAME = re.compile(r"hub-handoff-\d{4}-\d{2}-\d{2}-\d{4}\.md")


def waiting_lines(text):
    """(line number from 0, line) for the lines under "Waiting on Jonathan, in order", up to the next section."""
    inside = False
    for n, line in enumerate(text.splitlines()):
        if not inside:
            title = re.sub(r"[*_`]", "", MD_HEADING.sub("", line, count=1)).strip().rstrip(":").strip()
            inside = title.casefold().startswith("waiting on jonathan, in order")
        elif MD_HEADING.match(line) or re.match(r"\s*[*_`]*moved off his list\b", line, re.I):
            return
        else:
            yield n, line


def count_questions(text):
    """How many open questions the boards would show from this hand-off."""
    items = []  # the text of each numbered item
    current = False
    for _, line in waiting_lines(text):
        if LATER_LINE.match(line):
            current = False
            continue
        matches = list(NUMBERED.finditer(line))
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
            items.append(line[m.end():end])
            current = True
        if not matches and current and line.strip():
            items[-1] += " " + line
    stripped = (re.sub(r"\s+", " ", t).strip(" \t-*_") for t in items)
    return sum(1 for t in stripped if t and not DONE_ITEM.match(t))


def without_questions(text):
    """The text the hub size limit counts: everything but the open question lines and the "Item:" lines right after each."""
    skip = set()
    in_question = False
    for n, line in waiting_lines(text):
        if re.match(r"\s*\*\*(?:done|lanes)\b", line, re.I):  # a bold line used as the next section's title
            break
        if QUESTION_START.match(line):
            in_question = not DONE_ITEM.match(QUESTION_START.sub("", line, count=1).strip(" \t-*_"))
            if in_question:
                skip.add(n)
        elif in_question and ITEM_LINE.match(line):
            skip.add(n)
        elif line.strip() and not line[0].isspace():  # a wrapped or blank line is counted but keeps its Item: line with it
            in_question = False
    return "".join(line for n, line in enumerate(text.splitlines(True)) if n not in skip)


def previous_hand_off(path):
    """The hub hand-off written before this one (same folder, by the date and time in the name), or None."""
    path = Path(path)
    if not HUB_NAME.fullmatch(path.name):
        return None
    earlier = [p for p in path.parent.glob("hub-handoff-*.md") if HUB_NAME.fullmatch(p.name) and p.name < path.name]
    return max(earlier, key=lambda p: p.name) if earlier else None


def dropped_questions(text, path=None, before=None):
    """The refusal when every question is gone, else None. before is the text this file holds now, if it exists."""
    if count_questions(text) or any(EMPTY_ON_PURPOSE.match(line) for _, line in waiting_lines(text)):
        return None
    earlier = []
    if before is not None:
        earlier.append(("this file as it is now", before))
    prev = previous_hand_off(path) if path is not None else None
    if prev is not None:
        try:
            earlier.append((prev.name, prev.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            pass
    for name, old in earlier:
        had = count_questions(old)
        if had:
            return ('no numbered question lines under "Waiting on Jonathan, in order", but %s had %d. The office and the lane board '
                    'read only those lines: copy every unanswered one into that section ("23. Ask: ..." with its "Item:" line; they '
                    'do not count towards the size limit). If nothing is waiting on him, start a line in that section with "Empty on purpose"'
                    % (name, had))
    return None


def problems(text, limit, hub=False, path=None, before=None):
    counted = without_questions(text) if hub else text
    size = len(counted.encode("utf-8"))
    out = []
    code = 0
    if size > limit:
        note = "" if counted == text else " not counting the question lines"
        out.append("%d bytes%s, over the %d-byte limit" % (size, note, limit))
        code |= 1
    dropped = dropped_questions(text, path, before) if hub else None
    if dropped:
        out.append(dropped)
        code |= 32
    missing = [name for name, pat in (HUB_HEADINGS if hub else HEADINGS) if not re.search(pat, text, re.I | re.M)]
    if missing:
        out.append("missing heading: " + ", ".join(missing))
        code |= 2
    if hub and re.search(LESSONS, text, re.I | re.M):
        out.append('a Lessons heading: turn each lesson into a hub-list job line (muse_poll_record.sh inbox "Job: ...") and cut the section')
        code |= 8
    if not hub:
        for n, sentence in retry_instructions(text):
            out.append("line %d tells the next session to retry or reshape a refusal (%s...); a guard's refusal is final: "
                       "write BLOCKED with its exact words and stop" % (n, sentence[:60]))
            code |= 16
    return code, out


def next_prev(path):
    n = 1
    while path.with_name("handoff-prev%d.md" % n).exists():
        n += 1
    return path.with_name("handoff-prev%d.md" % n)


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("file")
    ap.add_argument("--rotate", action="store_true")
    ap.add_argument("--max", type=int, default=None, dest="limit")
    ap.add_argument("--hub", action="store_true")
    a = ap.parse_args(argv)
    if a.hub and a.rotate:
        sys.stderr.write("handoff_check: --rotate is for a lane's handoff.md; cut the hub hand-off and check it again\n")
        return 5
    limit = a.limit if a.limit is not None else (HUB_MAX_BYTES if a.hub else MAX_BYTES)
    path = Path(a.file)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.stderr.write("handoff_check: cannot read %s: %s\n" % (path, e))
        return 4
    code, found = problems(text, limit, a.hub, path=path.resolve())
    if a.rotate and code & 1:
        prev = next_prev(path)
        prev.write_text(text, encoding="utf-8")
        path.write_text(SKELETON.format(prev=prev.name), encoding="utf-8")
        print("rotated: %d bytes moved to %s; %s now holds a skeleton to fill in" % (len(text.encode("utf-8")), prev.name, path.name))
        return 0
    print("; ".join(found) if found else "ok")
    return code


if __name__ == "__main__":
    sys.exit(main())

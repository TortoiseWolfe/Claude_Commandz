# naked-instruction.py: flag a reply that tells the reader to go to a dashboard, console or settings page without giving a link,
# and (18 Dec 2026) a web address in the reply that is not a bold markdown link.
#
# Reads the reply on stdin, prints the offending lines (nothing when the reply is fine). A line from the second check starts with
# "[not a bold link] ". naked-instruction.sh runs this at Stop and hands the lines back to the model.
#
# 1 Jan 2027, the hub session only (`stop` mode): no message may say nothing is needed from him while something waits on him.
# Sent back once (the shell stops at stop_hook_active): (1) "nothing needed" while the count is above 0, (2) items wait and the
# last line is neither a question nor the count, the question and when it matters, (3) the last line names a count or an item the
# office and the lane board do not have. Only a warning: (4) a lane name or pull request number with no plain words beside it.
# The count is the office's own (/api/lanes .board.stand.needs, by ask.js) plus the sessions waiting for his OK in a window
# (/api/atwork). Office down: the lane board's model.json. Nothing readable: the message goes through with a warning.
# Tests: python3 -m pytest tests/test_naked_instruction.py -q -p no:cacheprovider
import sys, re, os, json, time, importlib.util, urllib.request
from pathlib import Path

# A line that sends the reader somewhere outside the terminal.
GO = re.compile(r"""(
      \b(?:go\ to|head\ to|navigate\ to|open|visit|log\ in\ to|sign\ in\ to)\b.{0,60}
        \b(?:dashboard|console|settings|manager|portal|account|panel|tab)\b
    | \b(?:Settings|Dashboard|Console|Billing|Security)\b\s*(?:->|→|>)\s*\w
    | \b(?:in|from|on)\ (?:the\ )?(?:\w+\s+){0,3}(?:dashboard|console|Ads\ Manager)\b
    | \b(?:create|add|register|enable|set\ up|turn\ (?:on|off))\b.{0,50}\b(?:in|from|on)\ (?:the\ )?(?:\w+\s+){0,3}(?:console|dashboard|settings|portal)\b
    | \bhover\b.{0,40}\b(?:status|badge|icon)\b
)""", re.X | re.I)

# A URL anywhere on the line, or a markdown link, counts as satisfied.
HAS_URL = re.compile(r"https?://\S+|\]\(\s*https?://")

# Lines that only NAME a place while REPORTING, rather than instructing the reader to go.
# Deliberately narrow and anchored: the first version listed bare words like "the" and
# "it", which appear in almost every sentence and suppressed all four real cases. A filter
# that silences everything is worse than no filter, because it looks like it is working.
REPORTING = re.compile(r"""(
      ^\s*(?:I|We)\s+(?:verified|checked|confirmed|measured|read|found|queried|tested|saw)\b
    | \b(?:verified|confirmed|measured)\s+(?:in|against|via|on)\b
    | \b(?:reads?|reported|returned|showed|said)\s+(?:approved|active|paused|green|clean|\d)
)""", re.X | re.I)

# A place-noun ALONE is not an instruction. Measured against 553 real assistant messages,
# matching on "dashboard"/"console" by itself fired 18 times and most were narration --
# "a charge in the Stripe dashboard", "expires 15 days after creation from the Dashboard".
# A hook that cries wolf gets switched off, so the line must ALSO carry a cue that the
# reader is being asked to act: an imperative opening, or second person.
INSTRUCTION = re.compile(r"""(
      ^\s*(?:[-*]\s*|\*\*)?(?:Go|Head|Open|Visit|Navigate|Create|Add|Register|Enable|Turn|
        Check|Look|Hover|Click|Set|Paste|Copy|Log|Sign|Flip|Toggle)\b
    | \byou(?:'ll|\ will|\ need|\ have|\ can|\ should|\ must|\ want)?\b
    | \byour\b
    # An arrow breadcrumb IS an instruction, whatever it opens with. "Ads Manager ->
    # Ads tab -> hover the Status" begins with a noun and is unambiguously a direction
    # to go somewhere; both real misses in the self-test had this shape.
    | (?:->|→)
    # An imperative after a clause break: "..., then click Create New Key."
    | (?:[.;,]\s+|\bthen\s+)(?:go|open|click|create|check|hover|paste|copy|enable|turn|set|add)\b
)""", re.X | re.I)

# ---- bare web address (18 Dec 2026) ----
# Jonathan, 18 Dec 2026: every link he is handed must be clickable and bold. In a reply that is **[words](https://...)**: words that
# say what the page is, bold, with the address behind them. An address typed as plain text, an unbolded markdown link and an <https://...>
# autolink all fail. Exempt, because they are not prose for the reader to click: lines inside a fenced block (that includes the
# one-line block that clip-auto.py puts on the clipboard) and lines indented 4 spaces or a tab (the technical lower layer, drawn as code,
# the same two skips bare-reference.py makes), and anything between single backticks.
FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
BOLD_SPAN = re.compile(r"\*\*.+?\*\*")
MD_LINK = re.compile(r"\[([^\]\n]*)\]\(\s*(https?://[^)\s]+)[^)]*\)")
ANY_URL = re.compile(r"https?://\S+")
BARE_TAG = "[not a bold link] "


def prose_lines(text):
    """(index, line) for each line that is not inside a fenced block and not indented 4 spaces or a tab."""
    in_fence = False
    for i, ln in enumerate(text.split("\n")):
        if FENCE.match(ln):
            in_fence = not in_fence
            continue
        if in_fence or ln.startswith("\t") or ln.startswith("    "):
            continue
        yield i, ln


def has_bare_url(line):
    """True when the line carries a web address that is not inside a bold markdown link."""
    line = INLINE_CODE.sub(" ", line)
    spans = [m.span() for m in BOLD_SPAN.finditer(line)]
    keep, last = [], 0
    for m in MD_LINK.finditer(line):
        text = m.group(1).strip()
        inside_bold = any(s <= m.start() and m.end() <= e for s, e in spans)
        bold_text = len(text) > 4 and text.startswith("**") and text.endswith("**")
        if inside_bold or bold_text:
            keep.append((last, m.start()))
            last = m.end()
    keep.append((last, len(line)))
    rest = " ".join(line[a:b] for a, b in keep)
    return bool(ANY_URL.search(rest))


def bare_url_lines(text):
    return [ln.strip() for _i, ln in prose_lines(text) if has_bare_url(ln)]


def go_lines(text):
    lines = text.split("\n")
    bad = []
    for i, ln in enumerate(lines):
        if not GO.search(ln):
            continue
        # A URL on this line, the one before, or the one after, satisfies it.
        window = "\n".join(lines[max(0, i - 1): i + 2])
        if HAS_URL.search(window):
            continue
        # Past tense / narration about a place is not an instruction to go there.
        if REPORTING.search(ln):
            continue
        if not INSTRUCTION.search(ln):
            continue
        bad.append(ln.strip()[:120])
    return bad


# ---- the hub's message while something waits on him (1 Jan 2027) ----
OFFICE = "http://127.0.0.1:4327"
OK_AFTER_MS = 10_000  # ask.js OK_AFTER: a shorter wait in a window never asked him
NOTHING_NEEDED = re.compile(r"""(
      \bnothing\ (?:else\ |more\ )?(?:is\ )?(?:needed|required)(?:\ (?:from|of)\ (?:you|me)\b|\ (?:right\ now|today|tonight|for\ now)\b|\s*(?=[.,;:!)]|$))
    | \bnothing\ (?:else\ |more\ )?(?:is\ )?(?:waiting|waits|pending)\ (?:on|for)\ you\b
    | \bnothing\ (?:else\ |more\ )?(?:for\ you\ to|you\ (?:need|have)\ to)\ do\b
    | \bnothing\ (?:(?:is\ )?(?:needed|required|to\ do)\ )?on\ your\ (?:end|side|part|plate)\b
    | \b(?:i\ )?(?:need|want)\ nothing\ (?:else\ )?from\ you\b
    | \b(?:i\ )?(?:do\ not|don't)\ need\ anything\ (?:else\ )?from\ you\b
    | \byou\ (?:do\ not|don't)\ (?:need|have)\ to\ do\ (?:anything|a\ thing)\b
    | \b(?:no\ need|you\ needn't)\ (?:for\ you\ )?(?:to\ )?do\ anything\b
    | \bno\ (?:action|input|decision|reply|response)s?\ (?:is\ |are\ )?(?:needed|required)\b
    | \bno\ questions?\ (?:for\ you|(?:is\ |are\ )?waiting\ (?:on|for)\ you)\b
)""", re.X | re.I | re.M)
NUMBERS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
NUM = r"(\d+|no|" + "|".join(NUMBERS) + r")"
COUNT = re.compile(r"\b" + NUM + r"\s+(?:(?!of\b)\w+\s+){0,2}?(?:question|item|thing|decision|OK|yes)(?:s|es)?\b", re.I)
ABOUT_HIM = re.compile(r"\bwait(?:s|ing)?\b|\b(?:needs?|for|from|on)\s+(?:you|your)\b", re.I)
WHEN = re.compile(r"\b(?:no rush|not urgent|urgent|whenever|when you|today|tonight|tomorrow|now|this (?:morning|afternoon|evening|week|month)|"
                  r"next (?:week|month)|by |before |after |until |due |(?:mon|tues|wednes|thurs|fri|satur|sun)day|any ?time)", re.I)
PR_REF = re.compile(r"(?:\b(?:pull request|PR|issue)\s*#?|(?<![\w/&])#)(\d+)\b", re.I)


def plain(text):
    """The message as he reads the top layer: no fenced, indented or inline code, plain apostrophes."""
    text = "\n".join(ln for _i, ln in prose_lines(text))
    return INLINE_CODE.sub(" ", text).replace("\u2019", "'")


def says_nothing_needed(text):
    # words in double quotes are somebody's words being repeated, not a claim
    return bool(NOTHING_NEEDED.search(re.sub(r"[\"\u201c][^\"\u201c\u201d\n]*[\"\u201d]", " ", plain(text))))


def last_line(text):
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    return lines[-1].replace("\u2019", "'") if lines else ""


def stated_count(line):
    """The number of waiting things the line states, or None."""
    found = COUNT.search(line)
    if not found or not ABOUT_HIM.search(line):
        return None
    word = found.group(1).lower()
    return int(word) if word.isdigit() else NUMBERS.get(word, 0)


def ends_well(line):
    """A question, or the count, the question and when it matters ("1 question is waiting, no rush: ...")."""
    bare = MD_LINK.sub(" ", line)
    bare = ANY_URL.sub(" ", bare).strip(" *_>.-\u2022")
    if bare.endswith(("?", '?"', "?)")) or re.match(r"question\b[*_]*\s*:\s*\S", bare, re.I):
        return True
    head, colon, asked = line.partition(":")
    return bool(colon and stated_count(head) and asked.strip(" *_") and WHEN.search(line))


def fetch(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this machine only, never through a proxy
    with opener.open(os.environ.get("NAKED_OFFICE_URL", OFFICE) + path, timeout=2) as answer:
        return json.load(answer)


def waiting(home):
    """({"count", "items", "lanes", "says"} or None when nothing can be read, [warnings])."""
    warnings = []
    try:
        board_needs = json.loads((home / ".claude/state/lane-board/web/model.json").read_text(encoding="utf-8"))["needs"]
        assert isinstance(board_needs, list)
    except Exception:
        board_needs = None
    try:
        board = fetch("/api/lanes")["board"]
        count, needs = board["stand"]["needs"], board["needs"]
        assert isinstance(count, int) and isinstance(needs, list)
        lanes = [str(x.get("name", "")) for x in board.get("lanes", [])]
        says = [str(n.get("say", "")) for n in needs]
    except Exception:
        if board_needs is None:
            return None, ["neither the office nor the lane board could be read, so what waits on him was not checked"]
        warnings.append("the office could not be read; the lane board's own list was used")
        count, needs, lanes = len(board_needs), [], [str(n.get("lane", "")) for n in board_needs if isinstance(n, dict)]
        says = [str(n.get("text", "")) for n in board_needs if isinstance(n, dict)]
    else:
        try:
            now = time.time() * 1000
            for window in fetch("/api/atwork")["windows"]:
                if now - window["since"] >= OK_AFTER_MS:
                    count += 1
                    says.append(f"{window['name']} is waiting for your OK in its window")
                    needs = needs + [{"lane": window["name"]}]
        except Exception:
            warnings.append("the office did not say which windows wait for his OK")
    items = json.dumps([needs, board_needs or []])
    return {"count": count, "items": items, "lanes": lanes, "says": says}, warnings


def unknown_items(line, state):
    """Pull request or issue numbers and lane names in the line that no waiting item has."""
    unknown = [m.group(0) for m in PR_REF.finditer(line) if not re.search(r"(?<!\d)" + m.group(1) + r"(?!\d)", state["items"])]
    for name in state["lanes"]:
        if "-" in name and re.search(r"(?<![\w/-])" + re.escape(name) + r"(?![\w/-])", line) and name not in state["items"]:
            unknown.append(name)
    return unknown


def send_back(text, state):
    """Why the message goes back to be rewritten; empty when it may stand."""
    why, count, line = [], state["count"], last_line(text)
    if count > 0 and says_nothing_needed(text):
        why.append(f"it says nothing is needed from him, but {count} waiting on him")
    if count > 0 and not ends_well(line):
        why.append(f"{count} waiting on him, and it does not end with a question, or with the count, the question and when it matters "
                   '(like "1 question is waiting, no rush: ...")')
    stated = stated_count(line)
    if stated is not None and stated != count:
        why.append(f"its last line counts {stated}, but the office and the lane board have {count}")
    if stated is not None or ends_well(line):
        why += [f"its last line names {name}, which is not waiting on him in the office or on the lane board"
                for name in unknown_items(MD_LINK.sub(r"\1", line), state)]
    return why


def bare_names(text, lanes):
    """Lane names and pull request numbers with no words beside them: no link label and no "(what it is)". A guess, so it only warns."""
    body = plain(text)
    body = MD_LINK.sub(lambda m: " " if len(m.group(1).split()) >= 4 else m.group(1), body)
    refs = [r"(?:pull request|PR)\s*#?\d+"] + [re.escape(n) for n in lanes if "-" in n]
    found = []
    for m in re.finditer(r"(?<![\w/-])(?:" + "|".join(refs) + r")(?![\w/-])", body, re.I):
        before, after = body[:m.start()], body[m.end():]
        explained = re.match(r"[*_]*\s*(?:\(|, (?:the|which) )", after) or re.search(r"\w[^\n(]*\([^\n)]*$", before)
        if not explained and m.group(0) not in found:
            found.append(m.group(0))
    return found


def is_hub(transcript, home):
    """clip-auto.py's test: a session started in ~/repos with no lane marker."""
    spec = importlib.util.spec_from_file_location("clip_auto", Path(__file__).resolve().parent / "clip-auto.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.is_hub({"transcript_path": transcript}, home)


def hub_check(text, transcript, home):
    """(reasons to send it back, warnings)."""
    try:
        if not is_hub(transcript, home):
            return [], []
        state, warnings = waiting(home)
        if state is None:
            return [], warnings
        why = send_back(text, state)
        if why:
            why += ["waiting on him now: " + say[:200] for say in state["says"][:5]]
        bare = bare_names(text, state["lanes"])
        if bare:
            warnings.append("say in plain words what this is, not only its name or number: " + ", ".join(bare[:5]))
        return why, warnings
    except Exception as error:  # a fault here must never hold his message
        return [], [f"the waiting-on-him check failed ({type(error).__name__}), so the message was let through"]


NOTE = (
    "naked-instruction: a line below either tells the user to go somewhere with no URL, or shows a web address "
    "that is not a bold clickable link. Both have been corrected repeatedly and there are standing memory rules. "
    "For a place to go, add a deep clickable link, or say plainly that you could not find one and why -- never a UI "
    "breadcrumb on its own. For every web address, write it as **[words that say what the page is](https://...)** "
    "(bold, words, address behind them); a line marked [not a bold link] is one to rewrite that way:\n  ")


def stop(text, transcript):
    """The Stop hook's whole answer as JSON, or nothing."""
    hits = go_lines(text)[:4] + [BARE_TAG + b[:120] for b in bare_url_lines(text)[:4]]
    why, warnings = hub_check(text, transcript, Path.home())
    context = NOTE + "\n  ".join(hits) if hits else ""
    out = {}
    if why:
        out["decision"] = "block"
        out["reason"] = ("naked-instruction: rewrite this message before it reaches him (Jonathan, 1 Jan 2027):\n  "
                         + "\n  ".join(why) + ("\n" + context if context else ""))
    elif context:
        out["hookSpecificOutput"] = {"hookEventName": "Stop", "additionalContext": context}
    if warnings:
        out["systemMessage"] = "naked-instruction: " + "; ".join(warnings)
    if out:
        print(json.dumps(out))


def main():
    text = sys.stdin.read()
    if sys.argv[1:2] == ["stop"]:
        stop(text, sys.argv[2])
        return
    for b in go_lines(text)[:4]:
        print(b)
    for b in bare_url_lines(text)[:4]:
        print(BARE_TAG + b[:120])


if __name__ == "__main__":
    main()

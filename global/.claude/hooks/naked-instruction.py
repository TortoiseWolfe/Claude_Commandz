# naked-instruction.py: flag a reply that tells the reader to go to a dashboard, console or settings page without giving a link,
# and (18 Dec 2026) a web address in the reply that is not a bold markdown link.
#
# Reads the reply on stdin, prints the offending lines (nothing when the reply is fine). A line from the second check starts with
# "[not a bold link] ". naked-instruction.sh runs this at Stop and hands the lines back to the model.
# Tests: python3 -m pytest tests/test_naked_instruction.py -q -p no:cacheprovider
import sys, re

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


def main():
    text = sys.stdin.read()
    for b in go_lines(text)[:4]:
        print(b)
    for b in bare_url_lines(text)[:4]:
        print(BARE_TAG + b[:120])


if __name__ == "__main__":
    main()

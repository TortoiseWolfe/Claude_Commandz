#!/usr/bin/env python3
"""lane_board_next.py: what moves a blocked lane forward, read from the lane's own report.md; no model, only patterns.

    lane_board_next.py write [MODEL.json] [OUT.json]   write next.json for the board page (default: the board's model.json to its web/ folder)
    lane_board_next.py list [--days N]                 blocked lanes oldest first, one block each: age, next action, who, link (for a report.md)
    lane_board_next.py show NAME                       the same for one lane
    lane_board_next.py set NAME --next TEXT --who WHO [--link URL] [--blocker GROUP] [--ended WHY]
                                                       write down what the report really says (kept while that report is the newest);
                                                       --ended WHY marks a dead try that was relaunched under another name: the board shows it as ended, not blocked

Use when: the lane board page or a hub report has to say, for every blocked or failed lane, the one next action, who takes it and a link to
act. Jonathan, 9 Dec 2026: "we have things reported blocked 6 days ago, we need to know what moves them forward".

Rules, in order, over the lane's report.md (first 16 KB):
  next    a labelled line ("Next:", "Unblock:", "Needs Jonathan:", "What moves it:") or a sentence that names who must act ("have the hub
          review ...", "Jonathan must provide ...", "William should ..."); else "try again at <time>" for a usage limit; else "unknown".
  who     the one the sentence names: Jonathan, Hatch (also Muse), William, Greg, the hub; else "unknown". Never guessed from the cause.
  link    the first github.com address in the report (a pull request or issue); else none.
  cause   a plain-words group from line 1 only (a guard or permission refusal, an engine out of usage, a model too small, input missing).
Nothing from the report is printed except those short fields. Set LANE_BOARD_HOME to run against a made-up home.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

READ_BYTES = 16384
NEXT_MAX = 150
LABEL = re.compile(r"^[\s>*_`#-]*(?:Next(?: step| action)?|Unblock(?:ing)?|To unblock|What moves it(?: forward)?|Moves it|Needs? (?:Jonathan|from [A-Za-z]+)|Ask)\b\s*[:—-]\s*(.+)", re.I)
ACTOR = re.compile(r"\b(?:have|ask|tell|needs?|wait for) (?:the )?(hub|Jonathan|Hatch|Muse|William|Greg)\b|\b(?:the )?(hub|Jonathan|Hatch|Muse|William|Greg) (?:must|should|needs? to|will need to|has to)\b", re.I)
WHO_NAMES = (("hub", "the hub"), ("jonathan", "Jonathan"), ("hatch", "Hatch"), ("muse", "Hatch"), ("william", "William"), ("greg", "Greg"), ("tower", "the tower"), ("ncc-74656", "the tower"), ("nx-01", "NX-01"))
TAKES1 = re.compile(r"\bTakes? it\s*:\s*([^|;]+)", re.I)   # a lane's own "Takes it: <who>" on line 1 (11 Dec 2026, blocked-pipeline)
# The four labels a BLOCKED or STEP-FOR-JONATHAN line 1 carries (12 Dec 2026, board-unstick): "Takes it: <who>. Moves it: <one action>. Link: <url>. Re-check: <date>."
# Each value runs to the next label, a | or the end. Re-check is read here and not through LABEL: LABEL's text becomes the lane's next action, and a date is not one.
FIELD_NAMES = r"(?:Takes? it|Moves? it|Link|Re-?check)"
FIELD = re.compile(r"\b(" + FIELD_NAMES + r")\s*:\s*(.+?)(?=[.;]?\s+" + FIELD_NAMES + r"\s*:|\s\|\s|$)", re.I)
RETRY = re.compile(r"try again at ([0-9:]+ ?[AP]M)", re.I)
URL = re.compile(r"https://[^\s<>\"')\]]+")
SPLIT = re.compile(r"(?<=[.;])\s+|\s\|\s")


def who_in(text):
    low = text.lower()
    best = None
    for key, label in WHO_NAMES:
        m = re.search(r"\b" + key + r"\b", low)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), label)
    return best[1] if best else "unknown"


def clean(text):
    text = re.sub(r"\s+", " ", text).strip(" -*_`>")
    text = re.sub(r"^(?:stop here and|and) ", "", text, flags=re.I)
    return (text[:NEXT_MAX - 1] + "…") if len(text) > NEXT_MAX else text


def find_link(lines):
    """The first GitHub address in the report: a pull request or issue is something to act on; a vendor's upgrade page is not."""
    for line in lines:
        for m in URL.finditer(line):
            url = m.group(0).rstrip(".,;:")
            if re.match(r"https://github\.com/[^/]+/[^/]+", url):
                return url
    return ""


def cause_of(line1):
    low = (line1 or "").lower()
    if re.search(r"usage limit|not available|quota|rate limit|out of usage", low):
        return "An engine is out of usage or a model is missing"
    if re.search(r"denied|refused|permission|guard|no interactive|approval|inaccessible|could not be read", low):
        return "A guard or permission refused it"
    if re.search(r"window|too (?:big|large|small)|lost the task|capabilit", low):
        return "The model was too small for the job"
    if re.search(r"unavailable|missing|not found|no such", low):
        return "An input it needs is missing"
    return "Other"


BLOCKERS = ("A guard refusing work it should allow", "An engine is out of usage or a model is missing", "Waiting on a person", "Waiting on another lane or pull request",
            "The report does not say", "The check can't run in a lane (hub work)", "Waiting on a window", "The hub takes it")

# A pre-push refusal that says the secret check had nothing to check against (or could not run) is the lane's setup, not a real secret and not Jonathan's job.
CHECK_CANT_RUN = re.compile(r"pre-push|known-secrets", re.I)
CHECK_CANT_RUN_WHY = re.compile(r"no secret values found|nothing to check against|check could not run|could not run", re.I)
# Line 1 that names a production window or a dated window ("window Mon 14 Dec", "waits on the window"): the lane is waiting for a day, not for a person.
# Also matches possessive windows ("Jonathan's window") and dated windows with part of day ("the Sat 19 Dec morning window", "Sunday afternoon window").
WINDOW_WAIT = re.compile(r"\bwindow\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\b|\b(?:wait(?:s|ing)?\s+(?:on|for)\s+the|co-?op|production)\s+window\b|\b(?:the\s+)?(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+(?:Dec|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov)[a-z]*\s+(?:morning|afternoon|evening|night)\s+window\b|\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+\d{1,2}\s+(?:Dec|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov)[a-z]*\s+(?:morning|afternoon|evening|night)\s+window\b|\b(?:the\s+)?(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*\s+(?:morning|afternoon|evening|night)\s+window\b|\b\w+'s\s+window\b", re.I)


def blocker_of(info, text=""):
    """The one group a blocked lane belongs in, from what was read: a dated window or a pre-push check that cannot run first, then the cause,
    then who must act, then a pull request or lane. `text` is the lane's report (line 1 first)."""
    cause, who, nxt = info.get("cause", ""), info.get("who", "unknown"), info.get("next", "")
    line1 = line1_of(text)
    # Window hold: check line 1 AND next-step text. A window hold files under "Waiting on a window" whoever holds it.
    if (first_word(line1) == "BLOCKED" and WINDOW_WAIT.search(line1)) or WINDOW_WAIT.search(nxt):
        return BLOCKERS[6]
    if text and CHECK_CANT_RUN.search(text) and CHECK_CANT_RUN_WHY.search(text):
        return BLOCKERS[5]
    if cause.startswith("An engine is out of usage"):
        return BLOCKERS[1]
    if cause.startswith("A guard"):
        return BLOCKERS[0]
    # "needs <name> 0" means zero things wait on that person: treat as unknown so it falls through to other rules
    if re.search(r"\bneeds\s+(Jonathan|Hatch|Muse|William|Greg|the hub)\s+0\b", nxt, re.I):
        who = "unknown"
    if who == "the hub":
        return BLOCKERS[7]
    if who in ("Jonathan", "Hatch", "William", "Greg"):
        return BLOCKERS[2]
    if re.search(r"\b(?:pull request|PR|lane|merge[sd]?)\b", nxt, re.I):
        return BLOCKERS[3]
    return BLOCKERS[4]


NOT_NAME = re.compile(r"\bnot\s+(?:for\s+)?(hub|Jonathan|Hatch|Muse|William|Greg)\b", re.I)
PAREN = re.compile(r"\(([^)]{1,80})\)")


def _label(key):
    key = key.lower()
    return next((label for k, label in WHO_NAMES if k == key), "unknown")


def line1_owner(line1):
    """(owner, excluded) from line 1: the person named in its first bracket ("BLOCKED (hub, not Jonathan) | ..." -> the hub) and the people
    line 1 says it is not for ("not Jonathan"). owner is '' when no bracket names one. Line 1 is the lane's own word, so it beats a body sentence."""
    excluded = {_label(m.group(1)) for m in NOT_NAME.finditer(line1 or "")}
    owner = ""
    t = TAKES1.search(line1 or "")
    if t:
        who = who_in(NOT_NAME.sub("", t.group(1)))
        if who != "unknown" and who not in excluded:
            return who, excluded
    m = PAREN.search(line1 or "")
    if m:
        named = NOT_NAME.sub("", m.group(1))
        who = who_in(named)
        if who != "unknown" and who not in excluded:
            owner = who
    return owner, excluded


HUB_MERGE = re.compile(r"\bhub merges?\b|\bmerge (?:commands?|lines?)\b|\bfor the hub to merge\b", re.I)
OTHER_PERSON = re.compile(r"\b(Jonathan|Hatch|Muse|William|Greg)\b", re.I)


def ready_owner(line1):
    """'the hub' when a READY line 1 hands over merge commands for the hub to run and names no one else to act, else ''.
    (Hub ask, 9 Dec 2026: a READY line whose next step is a hub merge belongs to the hub, not to Jonathan.)"""
    if first_word(line1) != "READY":
        return ""
    owner = line1_owner(line1)[0]
    if owner:
        return owner if owner == "the hub" else ""
    if not HUB_MERGE.search(line1 or ""):
        return ""
    named = {_label(m.group(1)) for m in OTHER_PERSON.finditer(NOT_NAME.sub("", line1 or ""))}
    return "" if named else "the hub"


def parse(text):
    """The body reading (_parse_body), then line 1 settles who: a bracketed owner wins, and a line 1 that says "not Jonathan" never routes to him."""
    out = _parse_body(text)
    line1 = line1_of(text)
    owner, excluded = line1_owner(line1)
    if owner:
        out["who"] = owner
    elif out["who"] in excluded:
        out["who"] = "unknown"
    return out


def line1_fields(line1):
    """{"takes", "moves", "link", "recheck"} for each of the four labels line 1 carries; a label that is missing or holds a placeholder is left out."""
    keys = {"takes": "takes", "moves": "moves", "link": "link", "recheck": "recheck"}
    out = {}
    for m in FIELD.finditer(line1 or ""):
        name = re.sub(r"[^a-z]", "", m.group(1).lower())
        key = "takes" if name.startswith("take") else "moves" if name.startswith("move") else "link" if name == "link" else "recheck"
        value = re.sub(r"\s+", " ", m.group(2)).strip(" .,;*_`<>")
        if value and not re.match(r"^(?:unknown|none|n/a|tbd|\?+)$", value, re.I) and key not in out:
            out[key] = value
    return out


def _parse_body(text):
    lines = text.splitlines()
    line1 = line1_of(text)  # the one place that cuts line 1 out of a report (issue 20)
    out = {"next": "unknown (the report does not say)", "who": "unknown", "link": find_link(lines), "cause": cause_of(line1), "recheck": ""}
    found = None
    for line in lines[1:]:
        m = LABEL.match(line)
        if m:
            found = m.group(1)
            break
    if found is None:
        found = takes_it_sentence(line1)
    if found is None:
        for line in lines:
            if line.lstrip().startswith("#"):
                continue  # a heading names a section, not an action
            for sentence in SPLIT.split(line):
                m = ACTOR.search(sentence)
                if m and not re.search(r"[\u201c\"]", sentence[:m.start()]):  # a name inside a quoted refusal is not an instruction
                    found = sentence
                    break
            if found:
                break
    fields = line1_fields(line1)
    out["recheck"] = fields.get("recheck", "")
    if fields.get("link") and URL.match(fields["link"]):
        out["link"] = URL.match(fields["link"]).group(0).rstrip(".,;:")
    if fields.get("moves"):   # the lane's own "Moves it:" on line 1 is the one action it named; it wins over a pattern read of the body
        out["next"] = clean(fields["moves"])
        out["who"] = who_in(fields["takes"]) if fields.get("takes") else who_in(fields["moves"])
        return out
    if found:
        out["next"], out["who"] = clean(found), who_in(found)
        return out
    m = RETRY.search(text)
    if m:
        out["next"] = "Try again at " + m.group(1).upper() + " (the usage limit)"
    return out


def takes_it_sentence(line1):
    """The sentence after "Takes it: WHO." inside line 1 (Hub job 4, 11 Dec 2026: coop-sso's "BLOCKED 9:28 PM | Takes it: William. Review of org PR 27 ..."
    showed "Moves it: unknown"). Returns "WHO. sentence" so the who is read from it too, or None when line 1 has no such sentence after the who.
    A Next: line in the body still wins; this stands in only when there is none."""
    t = TAKES1.search(line1 or "")
    if not t:
        return None
    who, dot, rest = t.group(1).partition(". ")
    rest = rest.strip() if dot else ""
    return (who.strip() + ". " + rest) if rest else None


def line1_of(text):
    """Line 1 of a lane report's text, exactly as written; '' for empty text. The one place that cuts line 1 out of report text:
    blocked_lanes.py and this file used to each do `text.splitlines()[0]` with their own empty-text guard."""
    lines = (text or "").splitlines()
    return lines[0] if lines else ""


def first_word(line):
    m = re.match(r"\s*([A-Z][A-Z-]*)", line or "")
    return m.group(1) if m else ""


def bucket(row, ended=False):
    """The ONE count a lane goes in: "blocked", "working", "waiting", "failed" or "idle". Every number the board publishes comes from
    here, so a lane is counted once and two tiles cannot disagree. The order is the one board.js places a card in: closed or ended,
    then BLOCKED (even while its window is busy), then working, then a finished or parked report, then what the group says.
    "failed" is only a lane that stopped without a finishing line: a BLOCKED lane waits on somebody and is not a failure."""
    word = first_word(row.get("report_line1"))
    if word == "CLOSED" or ended:
        return "idle"
    if word == "BLOCKED":
        return "blocked"
    if row.get("group") == "working" or (word == "WORKING" and row.get("live")):
        return "working"
    if word in ("DONE", "SUPERSEDED", "PARKED"):
        return "idle"
    return row.get("group") if row.get("group") in ("waiting", "failed") else "idle"


def home():
    return Path(os.environ.get("LANE_BOARD_HOME") or Path.home())


def reports(root):
    """Newest report path per lane name, from the lane index (the same rule the board uses)."""
    paths = {}
    try:
        text = (Path(root) / ".claude" / "state" / "lanes" / "index.tsv").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return paths
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) > 6 and p[1] and p[6] not in ("", "-"):
            paths[p[1]] = p[6]
    return paths


def read_report(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(READ_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""


def overrides_path(root):
    return Path(root) / ".claude" / "state" / "lane-board" / "next-overrides.json"


def load_overrides(root):
    try:
        data = json.loads(overrides_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def gather(model, root=None):
    """{lane name: {next, who, link, cause, blocker}} for every lane whose report starts BLOCKED or FAILED, or that the board marked failed,
    and for a READY lane whose line 1 hands merge commands to the hub (who is "the hub").
    A reading written by hand with `set` wins while the lane's report is the one it was read from; a newer report brings the patterns back."""
    root = root or home()
    paths = reports(root)
    over = load_overrides(root)
    out = {}
    for lane in model.get("lanes", []):
        name = lane.get("name")
        word = first_word(lane.get("report_line1"))
        if name and ready_owner(lane.get("report_line1")) == "the hub":
            # READY with merge commands for the hub: the page keeps it off Jonathan's list and shows it where the hub starts
            body = read_report(paths.get(name, ""))
            out[name] = {"next": "Run the merge commands listed under Hub merges in its report", "who": "the hub", "link": find_link(body.splitlines()),
                         "cause": "Other", "blocker": BLOCKERS[3]}
            continue
        if not name or not (word in ("BLOCKED", "FAILED") or lane.get("group") == "failed"):
            continue
        body = read_report(paths.get(name, "")) or (lane.get("report_line1") or "")
        info = parse(body)
        o = over.get(name)
        if isinstance(o, dict) and lane.get("report_time") and abs(float(o.get("as_of") or 0) - float(lane["report_time"])) < 2:
            for key in ("next", "who", "link", "ended"):
                if isinstance(o.get(key), str):
                    info[key] = o[key]
            info["blocker"] = o.get("blocker") if o.get("blocker") in BLOCKERS else blocker_of(info, body)
            info["by_hand"] = True
        else:
            info["blocker"] = blocker_of(info, body)
            if info["blocker"] == BLOCKERS[5]:
                info["who"] = "the hub"  # a lane cannot run the secret check; it is hub work, never Jonathan's
        out[name] = info
    return out


def set_override(model, root, name, fields):
    """Record what the lane's report really says, for the report as it is now. Returns the stored entry, or None for an unknown lane."""
    lane = next((l for l in model.get("lanes", []) if l.get("name") == name), None)
    if not lane or not lane.get("report_time"):
        return None
    over = load_overrides(root)
    entry = {"as_of": lane["report_time"], **{k: v for k, v in fields.items() if v is not None}}
    over[name] = entry
    path = overrides_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(json.dumps(over, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return entry


def write(model_path=None, out_path=None, root=None):
    root = Path(root) if root else home()
    model_path = Path(model_path) if model_path else root / ".claude" / "state" / "lane-board" / "model.json"
    out_path = Path(out_path) if out_path else root / ".claude" / "state" / "lane-board" / "web" / "next.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    data = gather(model, root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name("." + out_path.name + ".tmp")
    tmp.write_text(json.dumps({"built_at": time.time(), "lanes": data}, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, out_path)
    return len(data)


def listing(model, root=None, days=None, now=None):
    now = now or time.time()
    info = gather(model, root)
    rows = []
    for lane in model.get("lanes", []):
        name = lane.get("name")
        if name in info and lane.get("report_time"):
            age = (now - lane["report_time"]) / 86400
            if days is None or age <= days:
                rows.append((age, name, lane, info[name]))
    rows.sort(key=lambda r: -r[0])
    return rows


def format_row(age, name, _lane, info):
    age_text = "%.1f d" % age if age >= 1 else "%.0f h" % (age * 24)
    return "- %s | %s | next: %s | who: %s | link: %s | blocked by: %s" % (
        name, age_text, info["next"], info["who"], info["link"] or "none in the report", info.get("blocker", ""))


def main(argv):
    cmd = argv[0] if argv else ""
    root = home()
    model_path = root / ".claude" / "state" / "lane-board" / "model.json"
    if cmd == "write":
        n = write(argv[1] if len(argv) > 1 else None, argv[2] if len(argv) > 2 else None)
        print("lane_board_next: %d lanes" % n)
        return 0
    if cmd == "set":
        # set NAME --next TEXT --who WHO [--link URL] [--blocker GROUP] [--ended WHY]
        if len(argv) < 2:
            print(__doc__)
            return 1
        opts = {}
        for flag in ("next", "who", "link", "blocker", "ended"):
            if "--" + flag in argv:
                opts[flag] = argv[argv.index("--" + flag) + 1]
        if opts.get("blocker") and opts["blocker"] not in BLOCKERS:
            print("blocker must be one of: " + " | ".join(BLOCKERS), file=sys.stderr)
            return 2
        model = json.loads(model_path.read_text(encoding="utf-8"))
        entry = set_override(model, root, argv[1], opts)
        print("set %s" % argv[1] if entry else "no such lane with a report time: %s" % argv[1])
        return 0 if entry else 1
    if cmd in ("list", "show"):
        model = json.loads(model_path.read_text(encoding="utf-8"))
        days = None
        if "--days" in argv:
            days = float(argv[argv.index("--days") + 1])
        rows = listing(model, days=days)
        if cmd == "show":
            rows = [r for r in rows if r[1] == (argv[1] if len(argv) > 1 else "")]
        for r in rows:
            print(format_row(*r))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

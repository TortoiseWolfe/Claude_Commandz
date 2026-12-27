#!/usr/bin/env python3
"""blocked_lanes.py: every lane whose report.md line 1 starts BLOCKED, who takes it, how long it has waited; and the two line-1 checks lane_watch.sh runs on it.

    blocked_lanes.py section [--lanes-dir D] [--now ISO]   the digest's "Blocked lanes" lines (hub_digest.py imports blocked_section from here)
    blocked_lanes.py dropped [--lanes-dir D] [--now ISO]   lanes whose window closed while report line 1 is not DONE and names no holder (or "none"); the digest adds the first 12 under the Blocked lanes section
    blocked_lanes.py hub-rows [--lanes-dir D] [--now ISO]  one line per BLOCKED lane the hub, NX-01 or the tower takes (or "none"): /prep works each one in its own turn (issue 196)
                                                           then one per lane waiting on the hub over 1 h (line 1 words, or a green open pull request under "Hub merges")
    blocked_lanes.py waits-due [--lanes-dir D] [--state-dir S] [--now ISO] [--no-mark]   one "waiting on the hub: ..." line for waits that just passed 1 h, once per wait
    blocked_lanes.py check REPORT.md                       exit 0 pass; exit 1 REFUSE (line 1 starts BLOCKED and holds no "Takes it: <who>"); exit 2 ERROR
    blocked_lanes.py recheck-due [--lanes-dir D] [--state-dir S] [--now ISO] [--no-mark]   one "blocked re-check: ..." line for BLOCKED lanes whose Re-check date has passed (or 2 days after the report when none is given), once per lane per date
    blocked_lanes.py parked REPORT.md LANE [--now ISO]     line 1 "PARKED until <date>" (or "BLOCKED (... parked until <date> ...)") -> one line
                                                           "<deadline id><TAB><due ISO with offset><TAB><name><TAB><next step>"; exit 1 not a park; exit 3 a park whose date does not read

Use when: nothing looks at a lane once its window closes (Jonathan, 11 Dec 2026: "piling up 23 as blocked isn't progressed, what's the pattern here?!").
The digest lists every blocked lane, never cut short; the watcher sends back a BLOCKED line that names no one; a dated park gets a row in
hub/deadlines.tsv so the date wakes the hub. What a blocked lane waits for and who takes it is read by lane_board_next.py (its patterns, not a
second parser); this file adds only the explicit "Takes it:" label and the folder walk. No model. Nothing from a report is printed except short fields.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lane_board_next as lbn  # noqa: E402
from report_line import FINISHED  # noqa: E402  (the one list of the states that say a lane is finished)

ET = ZoneInfo("America/New_York")
LANES_DIR = Path.home() / ".claude/state/lanes"
FOLDER = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")
OVER_HOURS = 48
STUCK_LIMIT = 10      # more than this many listed lanes blocked over OVER_HOURS: the digest prints a WARNING line and lists those lanes first (Jonathan, 20 Dec 2026: "Warning for a week")
SHOW_DAYS = 14        # the digest lists a BLOCKED line written within this many days; older ones are counted on the head line (--all lists them)
NEXT_SHOWN = 70
TAKES_SHOWN = 45
CLIENT_REPOS = ("chattanooga-digital", "eduity", "harmonic-egg")
CLIENT_NAME = re.compile(r"^(?:coop|cd|he|harmonic-egg|chattanooga)(?:-|$)", re.I)
TAKES = re.compile(r"\bTakes? it\s*:\s*(\S[^|;]*)", re.I)
NO_NAME = re.compile(r"^(?:(?:unknown|nobody|none|n/a|tbd)\b|\?+$|<[^>]*>$)", re.I)


def takes_it(text):
    """The words after "Takes it:" on line 1 (cut at the next | or ;), or '' when line 1 names no one. A placeholder ('unknown', '<who>') is no one."""
    line1 = lbn.line1_of(text)
    m = TAKES.search(line1)
    if not m:
        return ""
    who = re.split(r"\b(?:Moves it|Link|Re-check)\s*:", m.group(1), maxsplit=1)[0]   # the four-label line: "Takes it: X. Moves it: ... Link: ... Re-check: ..."
    who = re.sub(r"\s+", " ", who).strip(" .,-*_`")
    return "" if not who or NO_NAME.match(who) else who


def is_blocked(line1):
    return lbn.first_word(line1) == "BLOCKED"


def index_repos(lanes_dir):
    """{lane name: repo folder name} from the lane index (the last row for a name wins)."""
    out = {}
    try:
        text = (Path(lanes_dir) / "index.tsv").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        p = line.split("\t")
        if len(p) > 2 and p[1]:
            out[p[1]] = os.path.basename(p[2].rstrip("/"))
    return out


def is_client(name, repo):
    low = (repo or "").lower()
    return low in CLIENT_REPOS or low.startswith("cd-") or bool(CLIENT_NAME.match(name))


def newest_folders(lanes_dir):
    """{lane name: folder} the newest dated folder per lane name. An older BLOCKED run under a name that was started again is not a blocked lane."""
    best = {}
    try:
        entries = sorted(Path(lanes_dir).iterdir())
    except OSError:
        return best
    for d in entries:
        m = FOLDER.match(d.name)
        if not m or not d.is_dir():
            continue
        best[m.group(2)] = d   # sorted by name, so the later date overwrites the earlier
    return best


def blocked_rows(lanes_dir=None, now_ts=None, over=None):
    """[row] for every lane (newest folder per name) whose report.md line 1 starts BLOCKED, client and co-op first, oldest first. A lane the board marked
    ended (lane_board_next.py set --ended) is not blocked any more and is left out while that report is the newest."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    now_ts = time.time() if now_ts is None else now_ts
    repos = index_repos(lanes_dir)
    ended = lbn.load_overrides(lanes_dir.parent.parent.parent) if over is None else over
    rows = []
    for name, d in newest_folders(lanes_dir).items():
        rep = d / "report.md"
        try:
            mtime = rep.stat().st_mtime
        except OSError:
            continue
        text = lbn.read_report(str(rep))
        line1 = lbn.line1_of(text)
        if not is_blocked(line1):
            continue
        o = ended.get(name)
        if isinstance(o, dict) and o.get("ended") and abs(float(o.get("as_of") or 0) - mtime) < 2:
            continue
        info = lbn.parse(text)
        said = takes_it(text)
        rows.append({"name": name, "folder": d.name, "age_hours": max((now_ts - mtime) / 3600.0, 0.0), "mtime": mtime,
                     "client": is_client(name, repos.get(name, "")), "takes": said, "who": info["who"], "next": info["next"],
                     "link": info["link"], "line1": line1})
    rows.sort(key=lambda r: (not r["client"], r["mtime"], r["name"]))
    return rows


# ----- lanes that closed with the job not done (hub job 5, 14 Dec 2026) ---------------------------------------------------------------------
# A job the hub approved becomes a lane. When its window closes and report.md line 1 is not DONE, the job is dropped unless line 1 names who holds
# it (BLOCKED, PARKED, STEP-FOR-JONATHAN, QUESTION) or says the queue is empty. Nothing else looked at such a lane (memory: a blocked lane closed silently).

# A line 1 that already says who holds it, or that the lane is finished. Finished comes from report_line.FINISHED; first_word reads only the
# first word, so "QUEUE EMPTY" is matched as "QUEUE".
HELD_WORDS = ("BLOCKED", "PARKED", "STEP-FOR-JONATHAN", "QUESTION")
STATED_WORDS = tuple(dict.fromkeys(w.split()[0] for w in FINISHED)) + HELD_WORDS
DROPPED_SHOWN = 12


def window_open(name):
    """True when the lane's tmux window shows a running program or one this does not know (an unknown answer is never a drop); False when it is gone or at a shell."""
    import lane_brief as lb  # late: tmux is only asked for by a caller that wants the live answer
    return lb.pane_alive(lb.pane_command(name)) is not False


def dropped_rows(lanes_dir=None, now_ts=None, is_open=None, days=SHOW_DAYS, over=None):
    """[row] for every lane (newest folder per name, started by lane.sh so it is in the index, written within `days` days) whose window is closed and whose
    report.md line 1 is missing or is not one of STATED_WORDS (a FAILED line, a half-written line, a report never started). Oldest first. A lane the board
    marked ended (lane_board_next.py set --ended) while that report is the newest is left out."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    now_ts = time.time() if now_ts is None else now_ts
    is_open = window_open if is_open is None else is_open
    repos = index_repos(lanes_dir)
    ended = lbn.load_overrides(lanes_dir.parent.parent.parent) if over is None else over
    rows = []
    for name, d in newest_folders(lanes_dir).items():
        if name not in repos:
            continue
        rep = d / "report.md"
        try:
            mtime = rep.stat().st_mtime
        except OSError:
            try:
                mtime = d.stat().st_mtime
            except OSError:
                continue
            text = ""
        else:
            text = lbn.read_report(str(rep))
        if now_ts - mtime > days * 86400:
            continue
        line1 = lbn.line1_of(text)
        if lbn.first_word(line1) in STATED_WORDS:
            continue
        o = ended.get(name)
        if isinstance(o, dict) and o.get("ended") and abs(float(o.get("as_of") or 0) - mtime) < 2:
            continue
        if is_open(name):
            continue
        rows.append({"name": name, "folder": d.name, "age_hours": max((now_ts - mtime) / 3600.0, 0.0), "mtime": mtime, "line1": line1})
    rows.sort(key=lambda r: (r["mtime"], r["name"]))
    return rows


def dropped_lines(rows, shown=DROPPED_SHOWN):
    """[] when nothing was dropped; else a count line and one line per lane (the oldest `shown`), then a "more" line. Line 1 text is the lane's own words, cut short."""
    if not rows:
        return []
    out = ["Dropped lanes (window closed, report line 1 not DONE or held by anyone): %d | restart each the same turn or close it with a reason" % len(rows)]
    for r in rows[:shown]:
        what = lbn.clean(r["line1"])[:NEXT_SHOWN] if r["line1"] else "no report line 1"
        out.append("- %s | %s | line 1: %s" % (r["name"], age_text(r["age_hours"]), what))
    if len(rows) > shown:
        out.append("- and %d more (blocked_lanes.py dropped)" % (len(rows) - shown))
    return out


def age_text(hours):
    return "%.1f d" % (hours / 24) if hours >= 24 else "%.0f h" % hours


def gist(line1):
    """What line 1 itself says, when lane_board_next's patterns found no next step in the report: the line without its first word and its Takes it clause."""
    t = TAKES.sub("", re.sub(r"^\s*BLOCKED\b[\s:,-]*(?:\d{1,2}:\d\d [AP]M\s*\|?\s*)?", "", line1 or ""))
    t = re.sub(r"\s*\|\s*(?=\||$)", "", t).strip(" |-(")
    return ("line 1: " + t) if t else "the report does not say"


def row_line(r):
    takes = r["takes"][:TAKES_SHOWN] or ("%s (inferred)" % r["who"] if r["who"] != "unknown" else "NOT STATED")
    nxt = r["next"] if not r["next"].startswith("unknown") else gist(r["line1"])
    over = " OVER 48 H" if r["age_hours"] >= OVER_HOURS else ""
    return "- %s%s | %s%s | takes it: %s | next: %s" % (r["name"], " [client]" if r["client"] else "", age_text(r["age_hours"]), over, takes,
                                                       lbn.clean(nxt)[:NEXT_SHOWN])


def section_lines(rows, days=SHOW_DAYS):
    """The Blocked lanes lines: a count line first (a folded section keeps its first line), then one line per lane written within `days` days
    (None: all of them). Older BLOCKED lines are counted on the head line, never dropped silently."""
    shown = [r for r in rows if days is None or r["age_hours"] <= days * 24]
    older = len(rows) - len(shown)
    over = sum(1 for r in shown if r["age_hours"] >= OVER_HOURS)
    unowned = sum(1 for r in shown if not r["takes"])
    head = "Blocked lanes: %d | over 48 h: %d | no \"Takes it\" on line 1: %d | client and co-op first, then oldest first" % (len(shown), over, unowned)
    if older:
        head += " | %d older than %d days not listed (blocked_lanes.py section --all)" % (older, days)
    # The warning and its limit use the head line's own "over 48 h" count, so the section never says two numbers. Older rows are only in `older`.
    if over <= STUCK_LIMIT:
        return [head] + [row_line(r) for r in shown]
    # A warning only: nothing reads this to refuse or hold a lane start. It is the second line so a folded section still keeps it.
    warning = ("WARNING: %d lanes have been blocked over 48 h (the limit is %d): listed first below. Warning only; no lane start is held."
               % (over, STUCK_LIMIT))
    ordered = sorted(shown, key=lambda r: r["age_hours"] < OVER_HOURS)   # stable: over-48 h first, each group keeps client-first, oldest-first order
    return [head, warning] + [row_line(r) for r in ordered]


def blocked_section(lanes_dir=None, now_ts=None, days=SHOW_DAYS, is_open=None):
    """The Blocked lanes lines, then (when any) the Dropped lanes lines: a closed window with a line 1 that is not DONE and names no holder."""
    return section_lines(blocked_rows(lanes_dir, now_ts), days) + dropped_lines(dropped_rows(lanes_dir, now_ts, is_open))


# ----- the rows the hub itself owns (issue 196, 13 Dec 2026) ---------------------------------------------------------------------------------

HUB_OWNER = re.compile(r"\b(?:the\s+)?hub\b|\bnx-?01\b|\bncc-?74656\b|\bthe\s+tower\b|\btower\b", re.I)


def owned_by_hub(takes):
    """True when a "Takes it" text names the hub, NX-01 or the tower before it names anyone else (Jonathan, a client, another person): "the hub",
    "NX-01", "the tower NCC-74656", "not Jonathan, the hub". "Jonathan, then the hub" is Jonathan's row."""
    m = HUB_OWNER.search(takes or "")
    if not m:
        return False
    first_other = re.search(r"\b(?:jonathan|william|greg|hatch|gail|emily)\b", (takes or "")[:m.start()], re.I)
    return not first_other or bool(re.search(r"\bnot\s*$", (takes or "")[:first_other.start()], re.I))


def hub_rows(lanes_dir=None, now_ts=None, state_dir=None):
    """One line per BLOCKED lane whose Takes it is the hub, NX-01 or the tower, then one per lane waiting on the hub over an hour (wait_rows), each
    group oldest first, for /prep to work this turn; 'none' when there are none. A PARKED lane is not BLOCKED and never listed as one. The "Takes it" and "Moves it" words are the lane's own text, so they are quoted and labelled unverified:
    a lane can name the hub as its owner, and the hub works out the action from a live check, never by running what the text says."""
    now_ts = time.time() if now_ts is None else now_ts
    out, listed = [], set()
    for r in blocked_rows(lanes_dir, now_ts):
        if not owned_by_hub(r["takes"]):
            continue
        listed.add(r["name"])
        f = lbn.line1_fields(r["line1"])
        moves = f.get("moves") or (r["next"] if not r["next"].startswith("unknown") else gist(r["line1"]))
        out.append("- %s | %s | takes it: %s | moves it (the lane's own words, unverified): \"%s\" | re-check: %s" % (
            r["name"], age_text(r["age_hours"]), r["takes"][:TAKES_SHOWN], lbn.clean(moves)[:NEXT_SHOWN], f.get("recheck") or "none given"))
    rows, unchecked = wait_rows(lanes_dir, now_ts, state_dir)
    for r in rows:
        if r["name"] in listed and not r["prs"]:
            continue   # already above, as BLOCKED
        out.append(wait_line(r))
    if unchecked:
        out.append(unchecked_line(unchecked))
    return out or ["none"]


# ----- lanes waiting on a word from the hub (27 Dec 2026) --------------------------------------------------------------------------------------
# 26 Dec: a lane wrote "QUEUE EMPTY 12:57 PM, waiting on the hub: say no wait" and nobody saw it for a day, because hub-rows listed only BLOCKED lines.
# A wait is (a) words on line 1 ("waiting on the hub", "waits for your merge", "hub:") or (b) a pull request under a "Hub merges" heading that GitHub
# says is open, not a draft and green. It is listed once it is over WAIT_HOURS old, and the watch wakes the hub once for it.

WAIT_HOURS = 1.0
WAIT_WORDS = re.compile(r"(?<!not )\b(?:(?:wait(?:s|ing)?|held)\s+(?:on|for)\s+(?:the\s+hub\b|your\s+(?:merge|word|go|ok|pick|answer)\b)|(?<!by )(?<!by the )hub:)", re.I)
MERGES_HEADING = re.compile(r"^#{2,3}\s*Hub merges\b", re.I)
ANY_HEADING = re.compile(r"^(#{1,6})\s")
REPO_PART = r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_][A-Za-z0-9._-]*)"   # nothing else ever reaches the GitHub query
PR_URL = re.compile(r"github\.com/" + REPO_PART + r"/pull/(\d{1,7})\b")
MERGE_CMD = re.compile(r"(?:\bgh pr merge|\blane_merge\.py)\s+(\d{1,7})\b[^`\n]*?\s(?:-R|--repo)[ =]+" + REPO_PART)
NEVER_MERGE_ORGS = frozenset({"techjoysoftware", "elev8tek", "joy-of-coding", "scoutjob", "peermentor"})   # hub_digest.EMILY_HILL_ORGS, a test holds them equal
REPORT_BYTES = 300000
OWN_OWNERS = ("TortoiseWolfe", "TurtleWolfe")
PR_CACHE_TTL = 600
PR_BATCH = 30
GATE_LOCKED = "/usr/local/lib/afa-merge/merge_gate.py"
GATE_GREEN = re.compile(r"GREEN (\d+)/(\d+) skips 0\b")
GATE_BUDGET = 60   # seconds for all the gate calls of one run; the watch gives the whole run 120
GATE_WORKERS = 6
WAITS_SHOWN = 6


def hub_merge_prs(text):
    """["owner/repo#n"] named under any "Hub merges" heading of a report (a URL or a merge command), first mention first. Dr. Emily Hill's organizations
    are never listed: nothing there is ours to merge."""
    found, inside = [], 0   # inside: the level of the open "Hub merges" heading; a deeper heading stays inside it
    for line in (text or "").splitlines():
        heading = ANY_HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            if MERGES_HEADING.match(line):
                inside = level
                continue
            if inside and level <= inside:
                inside = 0
            continue
        if not inside:
            continue
        refs = [(m.group(1), m.group(2), m.group(3)) for m in PR_URL.finditer(line)]
        refs += [(m.group(2), m.group(3), m.group(1)) for m in MERGE_CMD.finditer(line)]
        for owner, repo, number in refs:
            ref = "%s/%s#%d" % (owner, repo, int(number))
            if owner.lower() not in NEVER_MERGE_ORGS and ref not in found:
                found.append(ref)
    return found


def own_repo_test(home):
    """ref -> True only for a pull request in one of Jonathan's own repos, by lane_watch.sh green_own_repo's rule (issue 278): his account, and the
    repo on neither client list under <home>/repos/hub. GitHub is never asked about any other. A list that cannot be read means none is his own."""
    hub = Path(home) / "repos/hub"
    try:
        paths = (hub / "client-repos.txt").read_text(encoding="utf-8", errors="replace").splitlines()
        senders = (hub / "client-senders.tsv").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return lambda ref: False
    clients = {os.path.basename("".join(p.split("#")[0].split())).lower() for p in paths}
    clients |= {os.path.basename(cols[1]).lower() for cols in ([c for c in line.split("\t") if c] for line in senders) if len(cols) > 1}

    def own(ref):
        owner, name = ref.split("#")[0].split("/")
        return owner in OWN_OWNERS and name.lower() not in clients
    return own


def _ask_github(refs, gh):
    """{ref: (state, green)} for the refs GitHub answered about. One query per PR_BATCH; a repo or number it cannot find is simply left out."""
    out = {}
    for start in range(0, len(refs), PR_BATCH):
        part = refs[start:start + PR_BATCH]
        asks = []
        for i, ref in enumerate(part):
            repo, number = ref.split("#")
            owner, name = repo.split("/")
            asks.append('p%d: repository(owner: "%s", name: "%s") { pullRequest(number: %s) { state isDraft '
                        "commits(last: 1) { nodes { commit { statusCheckRollup { state } } } } } }" % (i, owner, name, number))
        try:
            r = subprocess.run([gh, "api", "graphql", "-f", "query=query { %s }" % " ".join(asks)], capture_output=True, text=True, timeout=45)
            data = json.loads(r.stdout)["data"]   # one unknown repo makes gh exit 1 and still answer the rest
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
            continue
        for i, ref in enumerate(part):
            try:
                pr = data["p%d" % i]["pullRequest"]
                state = pr["state"]
            except (KeyError, TypeError):
                continue
            try:
                checks = pr["commits"]["nodes"][-1]["commit"]["statusCheckRollup"]["state"]
            except (KeyError, IndexError, TypeError):
                checks = None
            out[ref] = (state, state == "OPEN" and not pr.get("isDraft") and checks == "SUCCESS")
    return out


def gate_path():
    """merge_gate.py, found the way lane_watch.sh green_pr_check finds it: LANE_WATCH_MERGE_GATE, else the root-owned copy, else ~/.claude/scripts."""
    path = os.environ.get("LANE_WATCH_MERGE_GATE") or GATE_LOCKED
    return path if os.path.isfile(path) else os.path.expanduser("~/.claude/scripts/merge_gate.py")


def _ask_gate(refs, gate):
    """{ref: True or False} for the refs merge_gate.py answered about, True only for its "GREEN n/n skips 0". A gate that is missing, fails or runs
    out of time answers nothing, so that ref is asked again next run."""
    end = time.monotonic() + GATE_BUDGET

    def one(ref):
        left = end - time.monotonic()
        if left <= 0:
            return ref, None
        repo, number = ref.split("#")
        try:
            r = subprocess.run([sys.executable, gate, number, "-R", repo], capture_output=True, text=True, timeout=left)
        except (OSError, subprocess.TimeoutExpired):
            return ref, None
        if r.returncode not in (0, 1) or not r.stdout.strip():   # 2: the gate could not read GitHub, or is not there
            return ref, None
        m = GATE_GREEN.match(r.stdout)
        return ref, bool(r.returncode == 0 and m and m.group(1) == m.group(2))

    with ThreadPoolExecutor(max_workers=GATE_WORKERS) as pool:
        return {ref: green for ref, green in pool.map(one, refs) if green is not None}


def green_refs(refs, state_dir, now_ts, gh=None, gate=None):
    """(set of refs merge_gate.py calls GREEN, set of refs nobody could answer about). GitHub saying open, not a draft, checks passed only picks
    which refs are put to the gate. An answer is good for PR_CACHE_TTL seconds (a merged pull request is never asked again); an older one that
    cannot be renewed lists nothing."""
    gh = gh or os.environ.get("GH", "gh")
    cache_file = Path(state_dir) / "pr-cache.json"
    cache = _read_json(cache_file)

    def fresh(ref):
        old = cache.get(ref)
        return bool(old) and (old[1] == "MERGED" or 0 <= now_ts - old[0] < PR_CACHE_TTL)

    ask = [ref for ref in refs if not fresh(ref)]
    if ask:
        answered = _ask_github(ask, gh)
        verdicts = _ask_gate([ref for ref, (_, maybe) in answered.items() if maybe], gate or gate_path())
        for ref, (state, maybe) in answered.items():
            if maybe and ref not in verdicts:
                cache.pop(ref, None)
            else:
                cache[ref] = [now_ts, state, maybe and verdicts[ref]]
        _write_json(cache_file, cache)
    return {r for r in refs if fresh(r) and cache[r][2]}, {r for r in refs if not fresh(r)}


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path, data):
    """Whole or not at all (two watchers can run at once); a folder that cannot be written only means GitHub is asked again."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def waits_dir(lanes_dir):
    return Path(lanes_dir).parent / "hub-waits"


def wait_rows(lanes_dir=None, now_ts=None, state_dir=None, record=False, over=None, days=SHOW_DAYS):
    """([row], unchecked) for every lane (newest folder per name, report written within `days` days) that has waited on the hub over WAIT_HOURS,
    oldest first. A wait is as old as the first time `record` saw it, or as the report when that is older: a lane that rewrites its report while it
    waits does not start its hour again. `record` (the watch only) keeps those first-seen times. unchecked is how many pull requests GitHub did not
    answer about."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    state_dir = Path(state_dir) if state_dir else waits_dir(lanes_dir)
    now_ts = time.time() if now_ts is None else now_ts
    ended = lbn.load_overrides(lanes_dir.parent.parent.parent) if over is None else over
    seen = _read_json(state_dir / "seen.json")
    own = own_repo_test(lanes_dir.parent.parent.parent)
    lanes = []
    for name, d in newest_folders(lanes_dir).items():
        rep = d / "report.md"
        try:
            mtime = rep.stat().st_mtime
            with open(rep, "rb") as fh:
                text = fh.read(REPORT_BYTES).decode("utf-8", errors="replace")
        except OSError:
            continue
        o = ended.get(name)
        if now_ts - mtime > days * 86400 or (isinstance(o, dict) and o.get("ended") and abs(float(o.get("as_of") or 0) - mtime) < 2):
            continue
        line1 = lbn.line1_of(text)
        state = lbn.first_word(line1)   # a park has its own date; on a step for Jonathan "your" means Jonathan, so only words naming the hub count
        said = state != "PARKED" and any(state != "STEP-FOR-JONATHAN" or "hub" in m.group(0).lower() for m in WAIT_WORDS.finditer(line1))
        prs = [p for p in hub_merge_prs(text) if own(p)]   # a client's or anyone else's: only line 1 can make it a wait
        if said or prs:
            lanes.append((name, d.name, mtime, line1, said, prs))
    green, unknown = green_refs(sorted({p for lane in lanes for p in lane[5]}), state_dir, now_ts)
    rows, keep = [], {}
    for name, folder, mtime, line1, said, prs in lanes:
        prior = seen.get(name) or {}
        prior = prior.get("signals", {}) if prior.get("folder") == folder else {}
        signals = {}
        for sig in (["line1"] if said else []) + [p for p in prs if p in green or (p in unknown and p in prior)]:
            old = prior.get(sig) or {}
            signals[sig] = {"since": min(old.get("since", mtime), mtime), "woke": bool(old.get("woke"))}
        if not signals:
            continue
        keep[name] = {"folder": folder, "signals": signals}
        due = [s for s in signals if now_ts - signals[s]["since"] > WAIT_HOURS * 3600]
        if due:
            since = min(signals[s]["since"] for s in due)
            rows.append({"name": name, "folder": folder, "since": since, "age_hours": (now_ts - since) / 3600.0, "line1": line1,
                         "said": "line1" in due, "prs": [p for p in due if p != "line1" and p in green], "due": due})
    rows.sort(key=lambda r: (r["since"], r["name"]))
    taken = set()   # a job started again under a new name lists the same pull request: it is one wait, under the oldest
    for r in rows:
        r["prs"] = [p for p in r["prs"] if p not in taken]
        taken.update(r["prs"])
    rows = [r for r in rows if r["said"] or r["prs"]]
    if record:
        _write_json(state_dir / "seen.json", keep)
    return rows, len(unknown)


def wait_line(r):
    """One lane. Line 1 is the lane's own words, so it is quoted and labelled unverified."""
    what = []
    if r["said"]:
        what.append('line 1 (the lane\'s own words, unverified): "%s"' % lbn.clean(r["line1"])[:NEXT_SHOWN])
    if r["prs"]:
        what.append("merge_gate.py says GREEN under Hub merges: %s%s" % (", ".join(r["prs"][:4]), " and %d more" % (len(r["prs"]) - 4) if len(r["prs"]) > 4 else ""))
    return "- %s | waited %s | %s" % (r["name"], age_text(r["age_hours"]), " | ".join(what))


def unchecked_line(n):
    return "- %d pull request%s under Hub merges not checked: GitHub or the merge gate did not answer" % (n, "" if n == 1 else "s")


def wait_section(lanes_dir=None, now_ts=None, shown=WAITS_SHOWN, state_dir=None):
    """The digest's lines, or [] when nothing waits."""
    rows, unchecked = wait_rows(lanes_dir, now_ts, state_dir)
    out = [wait_line(r) for r in rows[:shown]]
    if len(rows) > shown:
        out.append("- and %d more (blocked_lanes.py hub-rows)" % (len(rows) - shown))
    if unchecked:
        out.append(unchecked_line(unchecked))
    return out


def waits_due(lanes_dir=None, state_dir=None, now_ts=None, mark=True):
    """The one wake line for the waits that just passed WAIT_HOURS and were not named yet, or ''. Each wait is named once; one that ends and starts
    again is new."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    state_dir = Path(state_dir) if state_dir else waits_dir(lanes_dir)
    rows, _ = wait_rows(lanes_dir, now_ts, state_dir, record=mark)
    seen = _read_json(state_dir / "seen.json")
    fresh = []
    for r in rows:
        signals = (seen.get(r["name"]) or {}).get("signals", {})
        if any(not signals.get(s, {}).get("woke") for s in r["due"]):
            fresh.append(r)
    if not fresh:
        return ""
    if mark:
        for r in rows:
            for s in r["due"]:
                if s in (seen.get(r["name"]) or {}).get("signals", {}):
                    seen[r["name"]]["signals"][s]["woke"] = True
        _write_json(state_dir / "seen.json", seen)
    # every one is named: each is marked as woken for, so a name left off here would never be said
    named = ["%s (%s%s)" % (r["name"], age_text(r["age_hours"]), "; " + ", ".join(r["prs"][:2]) if r["prs"] else "") for r in fresh]
    return "waiting on the hub: %d lane%s over 1 h, oldest first: %s. Answer each; merge only what merge_gate.py calls GREEN (blocked_lanes.py hub-rows)" % (
        len(fresh), "" if len(fresh) == 1 else "s", "; ".join(named))


# ----- the watcher's checks --------------------------------------------------------------------------------------------------------------

def missing_labels(line1, who, now=None):
    """What a BLOCKED line 1 still lacks of the four-label form (issue 195, 13 Dec 2026: "29 blocked? what keeps this moving"): who takes it, the one action that
    moves it, and a date the hub looks again (a readable "Re-check:" or a "parked until <date>"). Returns the missing labels, in words the lane can act on."""
    now = now or datetime.now(ET)
    fields = lbn.line1_fields(line1)
    out = []
    if not who:
        out.append('"Takes it: <who>" (the person or lane that does the next step)')
    if not fields.get("moves"):
        out.append('"Moves it: <the one action that unblocks this>"')
    if not ((fields.get("recheck") and date_due(fields["recheck"], now)) or parked_due(line1, now)):
        out.append('"Re-check: <a date, such as 16 Dec or 2026-12-16>" (the day the hub looks again)')
    return out


def check(path):
    text = lbn.read_report(path)
    if not text:
        print("ERROR: cannot read %s" % path)
        return 2
    line1 = lbn.line1_of(text)
    if not is_blocked(line1):
        print("PASS: line 1 does not start BLOCKED")
        return 0
    missing = missing_labels(line1, takes_it(text))
    if not missing:
        print("PASS: Takes it: %s" % takes_it(text))
        return 0
    print("REFUSE: line 1 starts BLOCKED and is missing %s" % "; ".join(missing))
    return 1


PARK = re.compile(r"\bparked\s+until\s+(.*)", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DAY_MON = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r"(?![a-z])", re.I)
MON_DAY = re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
CLOCK = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([AP])\.?M\b", re.I)
CLOCK24 = re.compile(r"\b(\d{1,2}):(\d{2})\b(?!\s*[AP]\.?M\b)", re.I)
CLOCKISH = re.compile(r"\d{1,2}:\d{2}|\d{1,2}\s*[AP]\.?M\b", re.I)   # something that looks like a clock, whether or not it reads
DEFAULT_HOUR = 9


def parked_due(line1, now):
    """The due time (aware, Eastern) of a park, or None. line1 is 'PARKED until <date>' or a BLOCKED line saying 'parked until <date>'. Date forms: 2026-12-09,
    '9 Dec', 'Dec 9' (a weekday name before them is ignored); a clock '11 AM' or '11:30 AM' after the date; with no clock, 9:00 AM. A date more than half a year
    past rolls to next year ('until 5 Jan' written in December); a date just past stays past, so the row wakes the hub at once."""
    first = lbn.first_word(line1)
    if first not in ("PARKED", "BLOCKED"):
        return None
    if first == "PARKED":
        m = re.match(r"\s*PARKED\b\W*(?:until\s+)?(.*)", line1, re.I)
        rest = m.group(1) if m and re.match(r"\s*PARKED\b\W*until\b", line1, re.I) else None
    else:
        m = PARK.search(line1)
        rest = m.group(1) if m else None
    return date_due(rest, now)


def _unreadable_clock(text):
    """A clock that follows the date but does not read is flagged, never turned into 9:00 AM (issue 271): the caller gets None, the same answer as a date that does not read."""
    print("WARNING: the park time %r does not read as a clock; write it as 8:00 PM or 20:00" % text[:20].strip(), file=sys.stderr)
    return None


def date_due(rest, now):
    """The due time (aware, Eastern) of the first date in `rest` (the forms parked_due lists), or None when none reads."""
    if not rest:
        return None
    rest = rest[:80]
    now = now.astimezone(ET) if now.tzinfo else now.replace(tzinfo=ET)
    y = mo = d = None
    m = ISO.search(rest)
    if m:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        end = m.end()
    else:
        m = DAY_MON.search(rest)
        if m:
            mo, d, end = _MONTHS[m[2].lower()], int(m[1]), m.end()
        else:
            m = MON_DAY.search(rest)
            if not m:
                return None
            mo, d, end = _MONTHS[m[1].lower()], int(m[2]), m.end()
    hour, minute = DEFAULT_HOUR, 0
    after = re.sub(r"^[\s,]*(?:at\s+)?", "", rest[end:end + 14])   # a clock must follow the date directly
    c = CLOCK.match(after)
    c24 = None if c else CLOCK24.match(after)
    if c:
        hour, minute = int(c[1]) % 12 + (12 if c[3].upper() == "P" else 0), int(c[2] or 0)
        if not (1 <= int(c[1]) <= 12 and minute < 60):
            return _unreadable_clock(after)
    elif c24:
        hour, minute = int(c24[1]), int(c24[2])
        if hour > 23 or minute > 59:
            return _unreadable_clock(after)
    elif CLOCKISH.match(after):
        return _unreadable_clock(after)
    try:
        due = datetime(y or now.year, mo, d, hour, minute, tzinfo=ET)
        if y is None and (now - due) > timedelta(days=183):
            due = due.replace(year=due.year + 1)
    except ValueError:
        return None
    return due


def parked(path, lane, now):
    text = lbn.read_report(path)
    line1 = lbn.line1_of(text)
    if not re.match(r"\s*PARKED\b", line1, re.I) and not (is_blocked(line1) and PARK.search(line1)):
        return 1
    due = parked_due(line1, now)
    if due is None:
        print("ERROR: the park date does not read")
        return 3
    slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^\d{4}-\d\d-\d\d-", "", lane.lower())).strip("-")[:40] or "lane"
    rid = "parked-%s-%s" % (slug, due.strftime("%Y%m%d"))
    print("%s\t%s\t%s\t%s" % (rid, due.isoformat(timespec="minutes"), "Lane %s parked until %s" % (lane, due.strftime("%a %-d %b %-I:%M %p")),
                              "hub: restart lane %s from its hand-off (lane.sh), or close it with a reason" % lane))
    return 0


# ----- the Re-check wake (12 Dec 2026, board-unstick): a blocked lane is looked at again on the date it named -------------------------------------
RECHECK_AFTER_DAYS = 2      # no "Re-check:" on line 1: the hub looks again this many days after the report was written
RECHECK_WINDOW_DAYS = 7     # a report with no readable Re-check is looked at only while it is this young; an older one was named on day 2 and is history now
RECHECK_NAMED = 4           # lanes named on the one wake line; the rest are counted
RECHECK_DIR = Path.home() / ".claude/state/blocked-recheck"


NAMED_DATE = re.compile(r"\b(?:until|after|resets?|on)\s+(.*)", re.I)


def named_date(line1, fields, now):
    """(due, label) of the date a BLOCKED line 1 names, or (None, label): the "Re-check:" label first; with none, the first date after the word until, after,
    resets or on (issue 197: "BLOCKED | ... resets 15 Dec" was woken on day 2 and never on its own date). label is "recheck" when a Re-check text was given."""
    if fields.get("recheck"):
        return date_due(fields["recheck"], now), "recheck"
    for m in NAMED_DATE.finditer(line1 or ""):
        due = date_due(m.group(1), now)
        if due is not None:
            return due, "words"
    return None, ""


def recheck_rows(lanes_dir, now, over=None):
    """[{lane, due, key, why, takes}] for every BLOCKED lane (newest folder per name) whose Re-check date has passed, or, with none given or readable, whose
    report is more than RECHECK_AFTER_DAYS old. key is the due date: one wake per lane per date."""
    out = []
    for r in blocked_rows(lanes_dir, now.timestamp(), over):
        fields = lbn.line1_fields(r["line1"])
        due, label = named_date(r["line1"], fields, now)
        if due is not None:
            why = "its %s, %s, has passed" % ("Re-check date" if label == "recheck" else "named date", due.strftime("%-d %b"))
        else:
            if r["age_hours"] > RECHECK_WINDOW_DAYS * 24:
                continue
            due = datetime.fromtimestamp(r["mtime"], ET) + timedelta(days=RECHECK_AFTER_DAYS)
            why = ("its Re-check date does not read and its report is %s old" if fields.get("recheck") else "no Re-check on line 1 and its report is %s old") % age_text(r["age_hours"])
        if now >= due:
            out.append({"lane": r["name"], "due": due, "key": due.strftime("%Y-%m-%d"), "why": why, "takes": r["takes"] or r["who"]})
    return out


def recheck_due(lanes_dir=None, state_dir=None, now=None, mark=True):
    """The one wake line for the BLOCKED lanes due a second look that were not named yet for their date, or ''. Each lane named is marked with its date in state_dir
    (one file per lane), so it is named once per date, however many times this runs."""
    lanes_dir = Path(lanes_dir) if lanes_dir else LANES_DIR
    state_dir = Path(state_dir) if state_dir else RECHECK_DIR
    now = now or datetime.now(ET)
    fresh = []
    for row in recheck_rows(lanes_dir, now):
        try:
            seen = (state_dir / row["lane"]).read_text(encoding="utf-8").strip()
        except OSError:
            seen = ""
        if seen != row["key"]:
            fresh.append(row)
    if not fresh:
        return ""
    if mark:
        state_dir.mkdir(parents=True, exist_ok=True)
        for row in fresh:
            (state_dir / row["lane"]).write_text(row["key"], encoding="utf-8")
    named = ["%s (%s; takes it: %s)" % (r["lane"], r["why"], (r["takes"] or "nobody named")[:40]) for r in fresh[:RECHECK_NAMED]]
    more = len(fresh) - len(named)
    return "blocked re-check: %d blocked lane%s due a second look: %s%s. Look, then move each one (or close it) and set a new Re-check date" % (
        len(fresh), "" if len(fresh) == 1 else "s", "; ".join(named), "; and %d more (blocked_lanes.py section --all)" % more if more else "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("section")
    s.add_argument("--lanes-dir")
    s.add_argument("--now")
    s.add_argument("--all", action="store_true", help="every BLOCKED lane, however old")
    dr = sub.add_parser("dropped")
    dr.add_argument("--lanes-dir")
    dr.add_argument("--now")
    h = sub.add_parser("hub-rows")
    h.add_argument("--lanes-dir")
    h.add_argument("--now")
    h.add_argument("--state-dir")
    wd = sub.add_parser("waits-due")
    wd.add_argument("--lanes-dir")
    wd.add_argument("--state-dir")
    wd.add_argument("--now")
    wd.add_argument("--no-mark", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("report")
    rc = sub.add_parser("recheck-due")
    rc.add_argument("--lanes-dir")
    rc.add_argument("--state-dir")
    rc.add_argument("--now")
    rc.add_argument("--no-mark", action="store_true")
    p = sub.add_parser("parked")
    p.add_argument("report")
    p.add_argument("lane")
    p.add_argument("--now")
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now) if getattr(a, "now", None) else datetime.now(ET)
    try:
        if a.cmd == "section":
            print("\n".join(blocked_section(a.lanes_dir, now.timestamp(), None if a.all else SHOW_DAYS)))
            return 0
        if a.cmd == "dropped":
            print("\n".join(dropped_lines(dropped_rows(a.lanes_dir, now.timestamp()), shown=10**6)) or "none")
            return 0
        if a.cmd == "hub-rows":
            print("\n".join(hub_rows(a.lanes_dir, now.timestamp(), a.state_dir)))
            return 0
        if a.cmd == "waits-due":
            line = waits_due(a.lanes_dir, a.state_dir, now.timestamp(), not a.no_mark)
            if line:
                print(line)
            return 0
        if a.cmd == "check":
            return check(a.report)
        if a.cmd == "recheck-due":
            line = recheck_due(a.lanes_dir, a.state_dir, now, not a.no_mark)
            if line:
                print(line)
            return 0
        return parked(a.report, a.lane, now)
    except Exception as exc:  # the watcher fails open: an error is named, never blamed on the lane
        print("ERROR: %s: %s" % (type(exc).__name__, exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())

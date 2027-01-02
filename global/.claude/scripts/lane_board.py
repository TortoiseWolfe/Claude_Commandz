#!/usr/bin/env python3
"""Build a private, static page of lane state, budget gauges and Deck cards.

Use when: a local view of the current lanes, usage gauges, and assigned Deck cards is needed.
"""

import argparse
import fcntl
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

if os.environ.get("LANE_BOARD_HOME"):
    os.environ["HOME"] = os.environ["LANE_BOARD_HOME"]

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import gh_room  # noqa: E402
import hub_digest as hd  # noqa: E402
import lane_board_console as console_load  # noqa: E402
import lane_board_intake as intake  # noqa: E402
import lane_board_machines as machines  # noqa: E402
import lane_board_next as lbn  # noqa: E402
import lane_brief as lb  # noqa: E402
from report_line import FINISHED  # noqa: E402  (the one list of the states that say a lane is finished)

EASTERN = ZoneInfo("America/New_York")
SCHEMA = 1
SPEND_INTERVAL = 5 * 60
TICK_INTERVAL = 55
HTML_INTERVAL = 5 * 60
AGE_LIMITS = {"statusline": 30 * 60, "calibration": 26 * 3600, "estimate": 90 * 60}
GROUP_ORDER = {"waiting": 0, "failed": 1, "working": 2, "idle": 3}
NO_SPEND = "no spend recorded today"
UNSET = object()


def home_dir():
    return Path(os.environ.get("LANE_BOARD_HOME") or Path.home()).expanduser()


def state_dir():
    return home_dir() / ".claude" / "state"


def board_dir(out_dir=None):
    return Path(out_dir).expanduser() if out_dir else state_dir() / "lane-board"


def now_epoch(value=None):
    if value is not None:
        return float(value)
    if os.environ.get("LANE_BOARD_NOW"):
        try:
            return float(os.environ["LANE_BOARD_NOW"])
        except ValueError:
            pass
    return time.time()


def _stat(path):
    try:
        s = Path(path).stat()
        return [s.st_mtime_ns, s.st_size]
    except OSError:
        return None


def _fingerprint(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def _atomic_write(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, target)
        os.chmod(target, 0o600)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _windows():
    fmt = "#{window_name}\t#{window_activity}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_pid}"
    try:
        result = subprocess.run(["tmux", "list-windows", "-t", "lanes", "-F", fmt],
                                capture_output=True, text=True, timeout=3, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, f"tmux list failed: {type(exc).__name__}"
    if result.returncode:
        return {}, ""
    windows = {}
    for line in result.stdout.splitlines():
        cells = line.split("\t")
        if len(cells) < 2:
            cells = line.split(None, 4)
        if cells and cells[0]:
            windows[cells[0]] = {"activity": cells[1] if len(cells) > 1 else "",
                                 "command": cells[2] if len(cells) > 2 else "",
                                 "path": cells[3] if len(cells) > 3 else "",
                                 "pid": cells[4].strip() if len(cells) > 4 else ""}
    return windows, ""


def _index_rows(lanes_dir):
    rows = lb.read_index(Path(lanes_dir) / "index.tsv")
    newest = {}
    for row in rows:
        if row.get("name"):
            newest[row["name"]] = row
    return rows, newest


def _headless(row):
    return row.get("billing", "") in lb.HEADLESS_ENGINES


def _row_folder(row, name, lanes_dir):
    """The lane's hand-off folder, or None when it has none. A hidden marker such as .reportseen-<name> is not a folder, and a
    folder the hub has archived (moved out of the lanes folder) is not one either."""
    folder = lb.lane_folder(row, name) if row else None
    if folder and Path(folder).is_dir() and not Path(folder).name.startswith("."):
        return Path(folder)
    found = sorted((p for p in Path(lanes_dir).glob("*-" + name) if p.is_dir() and not p.name.startswith(".")),
                   key=lambda p: (_stat(p) or [0])[0], reverse=True)
    return found[0] if found else None


def _line1_word(line):
    return lb.line1_reading(line or "")[0]


BLOCKED_DAYS = 7   # the page's own limit (board.js BLOCKED_DAYS): an older BLOCKED line 1 is history, not a request
DEAD_RUN_DAYS = 7  # a headless run that died (exit code, error or a FAILED line 1) is a failure to look at for this long, then history


def _proc_table(proc="/proc"):
    """{pid: (parent pid, short name, working folder)} for every process that can be read. Only each process's short name, parent and
    working folder are read (never its command line or environment, which can hold secrets). One that cannot be read is skipped."""
    table = {}
    try:
        entries = [e for e in os.listdir(proc) if e.isdigit()]
    except OSError:
        return table
    for pid in entries:
        try:
            with open(os.path.join(proc, pid, "comm"), encoding="utf-8", errors="replace") as f:
                comm = f.read().strip()
            with open(os.path.join(proc, pid, "stat"), encoding="utf-8", errors="replace") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
            cwd = os.readlink(os.path.join(proc, pid, "cwd"))
        except (OSError, ValueError, IndexError):
            continue
        table[int(pid)] = (ppid, comm, cwd)
    return table


def _descendants(pid, table):
    """The processes below pid (children, their children, and so on), oldest pid first. An unknown or empty pid has none."""
    try:
        root = int(pid)
    except (TypeError, ValueError):
        return []
    kids = {}
    for child, (parent, _comm, _cwd) in table.items():
        kids.setdefault(parent, []).append(child)
    found, todo = [], [root]
    while todo:
        for child in kids.get(todo.pop(), []):
            if child not in found:
                found.append(child)
                todo.append(child)
    return sorted(found)


def _is_live(word, window, table):
    """A lane whose line 1 says WORKING is alive only when a claude process runs under its own tmux window's pane. The old test matched
    any claude process whose folder was the lane's start folder or below, so a lane that died 17 days ago was shown as working
    whenever another lane or the hub had claude open in the same repo (13 Dec 2026, issue 227). A lane working in a worktree is
    still found, because the process is matched to the window, not to a folder."""
    if word != "WORKING" or not window or not window.get("pid"):
        return False
    return any(table[p][1] == "claude" for p in _descendants(window["pid"], table))


WORKTREES = ".worktrees"


def _short_folder(path):
    """A working folder as the card names it: the first folder under ~/repos (a worktree is its own folder under .worktrees), else its last part."""
    parts = Path(path).parts
    if "repos" in parts:
        rest = parts[parts.index("repos") + 1:]
        if rest and rest[0] == WORKTREES:
            rest = rest[1:]
        if rest:
            return rest[0]
    return Path(path).name


def _window_folder(window, table):
    """The folder the lane's window works in now, not the one the lane was started in (13 Dec 2026, issue 227: a lane working in a
    worktree of another repo still named the repo it started in). A process under the window's pane that runs in a worktree wins, the
    newest first; otherwise the pane's own folder. '' when there is no window or no folder is known."""
    if not window:
        return ""
    for p in reversed(_descendants(window.get("pid"), table)):
        cwd = table[p][2]
        if f"/{WORKTREES}/" in cwd + "/":
            return _short_folder(cwd)
    return _short_folder(window["path"]) if window.get("path") else ""


def _blocked_without_window(by_name, windows, now_ts):
    """Names of lanes with no tmux window and no headless log whose report.md line 1 starts BLOCKED and was written in the
    last BLOCKED_DAYS days. Jonathan, 11 Dec 2026: a blocked lane with no window still shows, as a dim light. Only a lane that
    is not already listed is looked at, and the file's age is read before its text, so the many old lanes cost one stat each."""
    found = set()
    for name, row in by_name.items():
        if name in windows or _headless(row):
            continue
        report = row.get("report") or ""
        if report in ("", "-"):
            continue
        try:
            age = now_ts - Path(report).stat().st_mtime
        except (OSError, ValueError):
            continue
        if age <= BLOCKED_DAYS * 86400 and _line1_word(lb.first_line(report)) == "BLOCKED":
            found.add(name)
    return found


def _group(state, line1_word, waits_on, report_verdict, asks=None):
    """asks is what the lane's own files ask of Jonathan ('' for nothing, 'step', 'question', 'blocked'); None means not read.
    A READY lane counts as waiting on him only when asks says so: READY alone says the work is finished, not that he must act."""
    if state == "dialog":
        return "waiting"
    if line1_word == "READY" and asks is not None and not asks:
        return "working" if state == "working" else "idle"
    if line1_word in ("STEP-FOR-JONATHAN", "QUESTION") or waits_on == "jonathan":
        return "waiting"
    # a BLOCKED line 1 puts the lane under Blocked even while its window is busy (13 Dec 2026, issue 227: a lane showed Working and
    # BLOCKED at once). Any other busy lane is working: an older FAILED on line 1 is stale until the lane writes a new one
    if state == "working":
        return "failed" if line1_word == "BLOCKED" else "working"
    if state == "stopped":
        return "idle" if line1_word in FINISHED else "failed"
    if (state == "error" or (re.fullmatch(r"exit\d+", state or "") and state != "exit0")
            or (state == "no window" and report_verdict == "not yet")
            or line1_word in ("BLOCKED", "FAILED")):
        return "failed"
    return "idle"


NEEDS_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
NEEDS_NUMBER = re.compile(r"(?<!\S)(\d+)[.)]\s+")
NEEDS_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((https://[^)\s]+)\)")
NEEDS_URL = re.compile(r"https://[^\s<>\"')\]]+")


def _needs_heading(line):
    text = NEEDS_HEADING.sub("", line, count=1).strip()
    text = re.sub(r"[*_`]", "", text).strip().rstrip(":").strip()
    return text.casefold().startswith("waiting on jonathan, in order")


def _ends_needs(line):
    """True at the next heading, or at a bold or plain line that opens the Moved-off-his-list part, so nothing under it is counted."""
    if NEEDS_HEADING.match(line):
        return True
    return bool(re.match(r"\s*[*_`]*moved off his list\b", line, re.I))


NEEDS_DONE = re.compile(r"[(\[]\s*done\b", re.I)


def _need_entry(number, raw_text):
    text = re.sub(r"\s+", " ", raw_text).strip(" \t-*_ ")
    links = []

    def markdown_link(match):
        links.append(match.group(2))
        return match.group(1)

    text = NEEDS_MARKDOWN_LINK.sub(markdown_link, text)
    if links:
        url = links[0]
    else:
        match = NEEDS_URL.search(text)
        url = match.group(0).rstrip(".,;:") if match else ""
    item = {"n": number, "text": text}
    if url:
        item["url"] = url
    return item


def _parse_needs(text):
    lines = (text or "").splitlines()
    start = next((i + 1 for i, line in enumerate(lines) if _needs_heading(line)), None)
    if start is None:
        return []
    items = []
    current_number, current_parts = None, []

    def flush():
        nonlocal current_number, current_parts
        if current_number is not None:
            raw = " ".join(part for part in current_parts if part)
            item = _need_entry(current_number, raw)
            # an item the hub has marked "(Done: ..." is finished and no longer his to act on (Jonathan, 12 Dec 2026)
            if item["text"] and not NEEDS_DONE.match(item["text"]):
                items.append(item)
        current_number, current_parts = None, []

    for line in lines[start:]:
        if _ends_needs(line):
            break
        if re.match(r"\s*[*_`]*later\b[^:\n]{0,40}:", line, re.I):
            flush()   # the Later: line lists work that is not his yet; its numbers and any lines after it are not items
            continue
        matches = list(NEEDS_NUMBER.finditer(line))
        if matches:
            for i, match in enumerate(matches):
                flush()
                end = matches[i + 1].start() if i + 1 < len(matches) else len(line)
                current_number = int(match.group(1))
                current_parts = [line[match.end():end].strip()]
        elif current_number is not None and line.strip():
            current_parts.append(line.strip())
    flush()
    return items


# What a lane's own files may ask of Jonathan. Convention (11 Dec 2026): line 1 STEP-FOR-JONATHAN or QUESTION, or an open question in
# report.md or cards.md: a heading "Question(s) for Jonathan" / "Open question(s)" with something under it, or a line that opens
# "Question:" / "Question for Jonathan:" with text after it. "none", "n/a" and a struck-through or answered question are not open.
QUESTION_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*[*_`]*(?:open\s+)?questions?(?:\s+(?:for|to)\s+jonathan)?[*_`]*\s*:?\s*$", re.I)
QUESTION_LINE = re.compile(r"^\s*(?:[-*]\s+)?[*_`]*(?:open\s+)?question(?:\s+(?:for|to)\s+jonathan)?[*_`]*\s*:\s*[*_`]*(.+)$", re.I)
NOTHING_ASKED = re.compile(r"^[\s\-*_`>]*(?:none|n/?a|nothing|no\s+(?:open\s+)?questions?|no\b)[\s.!)\]*_`]*$", re.I)
CLOSED_QUESTION = re.compile(r"~~|\(\s*(?:answered|closed|resolved)\b|\b(?:answered|resolved)\s*[:.)]", re.I)
DRAFT_ID = re.compile(r"\br\d{10,}\b")
READ_LIMIT = 200_000


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(READ_LIMIT)
    except (OSError, TypeError):
        return ""


def _open_question(text):
    """True when text holds a question put to Jonathan that is still open."""
    lines = (text or "").splitlines()
    under_heading = False
    for line in lines:
        if NEEDS_HEADING.match(line):
            under_heading = bool(QUESTION_HEADING.match(line))
            continue
        if not line.strip():
            continue
        if CLOSED_QUESTION.search(line):
            continue
        if under_heading and not NOTHING_ASKED.match(line):
            return True
        found = QUESTION_LINE.match(line)
        if found and not NOTHING_ASKED.match(found.group(1)):
            return True
    return False


def lane_asks(word, waits_on, report_text, cards_text):
    """What a lane asks of Jonathan, read from its line 1 word and its two files: 'step', 'question', 'blocked' or ''."""
    if word == "STEP-FOR-JONATHAN":
        return "step"
    if word == "QUESTION" or _open_question(report_text) or _open_question(cards_text):
        return "question"
    if waits_on == "jonathan" and word != "READY":
        return "blocked"
    return ""


def lane_draft_ids(*texts):
    """The Gmail draft ids (r followed by digits) a lane's files name; only the ids, never the text around them."""
    found = []
    for text in texts:
        for match in DRAFT_ID.findall(text or ""):
            if match not in found:
                found.append(match)
    return found


REF_URL = re.compile(r"https://[^\s<>\"')\]]+")
REF_FILE = re.compile(r"(?:[\w.-]+/)+([\w.-]+\.(?:md|pdf|html|csv|json|txt|png))")
REF_GENERIC = {"report.md", "cards.md", "prompt.md", "handoff.md", "status.md", "readme.md", "claude.md", "model.json"}


def lane_refs(*texts):
    """The addresses and file names (a folder in front, so a name alone is not one) a lane's files name: a hand-off item that names one
    of them is about this lane. Only the tokens are kept, never the text around them; at most 20."""
    found = []
    for text in texts:
        for url in REF_URL.findall(text or ""):
            url = url.rstrip(".,;:").casefold()
            if url not in found:
                found.append(url)
        for name in REF_FILE.findall(text or ""):
            name = name.casefold()
            if name not in REF_GENERIC and len(name) >= 10 and name not in found:
                found.append(name)
    return found[:20]


def match_needs(items, lanes):
    """Give each hand-off item the lane it names, as item['lane'], when it does: by the lane's draft id, its folder name, or its name
    as a whole word (a longer name wins; beta-mail-old is not beta). An item that names no lane is left as it was."""
    matched = []
    for item in items:
        text = item.get("text") or ""
        item = dict(item)
        hit = None
        # the draft ids in the order the item names them: "r7 (replaces r1)" is about the lane that holds r7, not the one still naming r1
        for draft in dict.fromkeys(DRAFT_ID.findall(text)):
            holders = [lane for lane in lanes if draft in (lane.get("draft_ids") or [])]
            if len(holders) == 1:
                hit = holders[0]
                break
        if hit is None:
            for lane in sorted(lanes, key=lambda l: -len(l.get("folder") or "")):
                folder = lane.get("folder") or ""
                if folder and re.search(r"(?<![\w-])" + re.escape(folder) + r"(?![\w-])", text):
                    hit = lane
                    break
        if hit is None:
            for lane in sorted(lanes, key=lambda l: -len(l.get("name") or "")):
                name = lane.get("name") or ""
                if name and re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text, re.I):
                    hit = lane
                    break
        if hit is None:
            # last, a file or address the lane's own files name and the item names too; only one lane may fit, or it is left alone
            lowered = text.casefold()
            fits = [lane for lane in lanes if any(ref in lowered for ref in lane.get("refs") or [])]
            if len(fits) == 1:
                hit = fits[0]
        if hit is not None:
            item["lane"] = hit["name"]
        matched.append(item)
    return matched


# The hand-off has a size limit and the list can outgrow it, so the waiting section may name a list file instead of holding the
# items: a line "List: L/<lane folder>/<file>.md", L being the lanes folder. The file is written like the section, heading included.
# a file name starts L/ or ends .md and is never an address: "List: https://..." under an item is that item's own text
LIST_LINE = re.compile(r"^\s*(?:[-*]\s+)?[*_`]*List[*_`]*:[*_`\s]*(?!\S*://)(L/[^\s`*]+|[^\s`*]+\.md)[*_`]*\s*$")
LIST_LIMIT = 100_000   # bytes; a longer file is refused whole, never cut short
LIST_UNREAD = "The list file named in the hub hand-off could not be read. Only the items written in the hand-off itself are shown."


def _split_list_line(text):
    """(the file the waiting section's first List: line names, or None; the hand-off without its List: lines)."""
    lines = text.splitlines()
    start = next((i + 1 for i, line in enumerate(lines) if _needs_heading(line)), len(lines))
    name, dropped = None, set()
    for i in range(start, len(lines)):
        if _ends_needs(lines[i]):
            break
        found = LIST_LINE.match(lines[i])
        if found:
            name = name or found.group(1)
            dropped.add(i)
    if name is None:
        return None, text
    return name, "\n".join(line for i, line in enumerate(lines) if i not in dropped)


def _lanes_path(name):
    """Where "L/<...>.md" is, when it is a .md file inside the lanes folder; else None: a path that leads out, or no such file."""
    try:
        parts = Path(name).parts
        if not name.startswith("L/") or not name.endswith(".md") or ".." in parts:
            return None
        root = (state_dir() / "lanes").resolve()
        path = (root / name[2:]).resolve()
        if not path.is_relative_to(root) or path.suffix != ".md" or not path.is_file():
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return path


def _lanes_file(name):
    """The text of that file, or None when there is no such file, it is too big or it cannot be read."""
    path = _lanes_path(name)
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            data = handle.read(LIST_LIMIT + 1)
    except (OSError, ValueError, RuntimeError):
        return None
    return None if len(data) > LIST_LIMIT else data.decode("utf-8", errors="replace")


def _listed_needs(name):
    """The items of the list file, or None when it is refused (not a .md inside the lanes folder, too big, no waiting heading,
    nothing numbered under it) or cannot be read."""
    text = _lanes_file(name)
    if text is None or not any(_needs_heading(line) for line in text.splitlines()):
        return None
    try:
        items = _parse_needs(text)
    except ValueError:
        return None
    # no items and no numbers at all is a list written some other way (bullets, say), not one with everything done
    return items if items or NEEDS_NUMBER.search(text) else None


# An item reaches Jonathan only when its headline is the question and he can answer it from what is there (his order, 1 Jan 2027).
# The parts come from the item's own file (headings) or from labelled lines in the item. What fails is the hub's to write.
ITEM_LABEL = re.compile(r"(?:^|\s)[*_]{0,2}(Ask|About|Changes|Checked|Not checked|Council|Undo|Item|Yes does|No does|Pick|Why|Risk"
                        r"|Link|File|Copy|Choice|Yours):[*_]{0,2}\s+")
# a headline that asks him to look at something is no question
ONLY_TO_SEE = re.compile(r"^(?:(?:please|(?:are you )?ready to|(?:will|would|can|could|may|do|did|have|should|shall|must) (?:you|i|we))\s+(?:please\s+)?)?"
                         r"(?:look(?:ed)?|review(?:ed)?|see|seen)\b"
                         r"|\b(?:look (?:at|over)|take a look|next steps?|ready to review)\b", re.I)
SECOND_SENTENCE = re.compile(r"(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bSt)(?<!\bNo)(?<!\bvs)[.!?]\s+(?=[A-Z])")
FILE_PATH = re.compile(r"(?<![\w.])(?:~|L)/[\w.-]+|(?<![\w.])/(?:home|mnt|etc|var|usr|tmp|opt|srv)/|\b[A-Za-z]:\\"
                       r"|\b[\w-]+/[\w./-]*\.(?:md|py|json|tsv|ts|js|sh|txt|ya?ml|log)\b")
LANE_BRIEF = re.compile(r"^(?:you are (?:lane|a lane|the lane)\b|job for [\w-]+\s*:|job\s*:)|\b(?:report|prompt|handoff|cards)\.md\b", re.I)
REASON = re.compile(r"\b(?:because|since|so|as)\b", re.I)
# the words after "you'd lose", on its line or the next one
LOSS = re.compile(r"\byou(?:'d| would| will|'ll)? lose\b[ \t]*:?[ \t]*\n?[ \t]*([^\n]*)", re.I)
NOT_WRITTEN = re.compile(r"^[\W_]*(?:tbd|todo|unknown|not known|n/?a)?[\W_]*$", re.I)
# A yes to any of these needs his typed words. The words mirror EFFECTS and NOTHING in ask.js, which the boards read the same item with.
ACT_WORDS = ("pay|pays|paying|paid|payment|buy|buys|buying|bought|purchase|purchases|order|orders|subscribe|renew|renews|renewal|upgrade the plan|top up|refund|spend|spends|invoice"
             "|delete|deletes|deleting|deleted|deletion|remove|removes|removing|erase|erases|wipe|wipes|purge|purges|drop the|overwrite|overwrites|force-push|force push|discard|discards|cancel|cancels|cancelling|close the account"
             "|access|permission|permissions|invite|invites|inviting|grant|grants|revoke|revokes|password|passwords|passphrase|credential|credentials|api key|api keys|token|tokens|secret|secrets|sso|two-factor|2fa|admin rights|make it public|public repo|share|shares|sharing"
             "|live|production|publish|publishes|publishing|published|deploy|deploys|deploying|deployment|release|releases|launch|launches|cutover|cut over|dns|unlist|make public"
             "|send|sends|sending|email|emails|emailing|e-mail|mail|mails|reply|replies|replying|post|posts|posting|message|messages|text them|tweet|submit|submits|submitting|file it|forward|forwards|notify|notifies|announce|announces|contact|contacts|comment on")
ACTS = re.compile(r"\b(?:" + ACT_WORDS + r")\b", re.I)
NO_ACT = re.compile(r"\b(?:nothing|never|without|not|no|don't|doesn't|isn't|wasn't|won't|cannot|can't)\s+(?:(?:is|was|gets|be|been|being|yet|any|goes|has been)\s+){0,2}(?:" + ACT_WORDS + r")\b", re.I)
TYPED_LINE = re.compile(r"^[^|\n]*\btyped\b[^|\n]*\|[ \t]*(\S.*)$", re.I)


def _labelled_parts(text):
    """{label: words} for the labelled lines of an item, which _parse_needs has joined into one."""
    found = list(ITEM_LABEL.finditer(text))
    parts = {}
    for index, match in enumerate(found):
        stop = found[index + 1].start() if index + 1 < len(found) else len(text)
        label, words = match.group(1), text[match.end():stop].strip()
        parts[label] = f"{parts[label]}\n{words}" if label in parts else words
    return parts


def _file_parts(text):
    """(title, {heading: words}) of an ask file."""
    title, sections, heading = "", {}, None
    for line in text.splitlines():
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("## "):
            heading = line[3:].strip().lower().replace("\u2019", "'")
            sections[heading] = ""
        elif heading is not None:
            sections[heading] = f"{sections[heading]}\n{line}".strip()
    return title, sections


def _written(words):
    return bool(words) and not NOT_WRITTEN.match(words.strip())


ANSWERED = "Answered"
WAITS_ON_HIM = re.compile(r"^\W*(?:STEP-FOR-JONATHAN|QUESTION)\b|^\W*BLOCKED\b.*?(?:(?:takes it|waits on)\s*:\s*jonathan\b|\bhis (?:typed )?(?:word|yes|ok)\b)", re.I)


def _item_file(item):
    words = _labelled_parts(item.get("text") or "").get("Item", "").split()
    return words[0].strip("`") if words else ""


def _plain_field(words):
    return " ".join(str(words).replace("|", "/").split())


def _headline_of(item, title):
    """The question the boards show for this item: its Ask: line, else its file's title (as check_item picks it)."""
    return _plain_field(_labelled_parts(item.get("text") or "").get("Ask") or title)


def was_answered(item):
    """His answer to the question the item shows now is recorded in its file (see record_answer). A question worded
    otherwise since, or a second question listed with the same file, is still asked."""
    title, sections = _file_parts(_lanes_file(_item_file(item)) or "")
    asked = [line.split(" | ")[1] for line in sections.get(ANSWERED.lower(), "").splitlines() if line.count(" | ") >= 2]
    return bool(title) and _headline_of(item, title) in asked


def _with_answer(text, entry):
    """The file's text with the entry at the end of its Answered section, which is added at the end when there is none."""
    lines = text.rstrip().split("\n")
    start = next((i for i, row in enumerate(lines) if re.fullmatch(rf"## {ANSWERED}\s*", row)), None)
    if start is None:
        return "\n".join(lines + ["", f"## {ANSWERED}", entry]) + "\n"
    stop = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    while stop > start + 1 and not lines[stop - 1].strip():
        stop -= 1
    return "\n".join(lines[:stop] + [entry] + lines[stop:]) + "\n"


def record_answer(name, words, doing, line=None, now=None, ask=None):
    """He answered: note it in the ask file, so the item leaves the list, and rewrite the lane's report line 1 so the lane
    leaves the boards' waiting side. The old report stays below. Returns the new line 1, or None when line 1 was left as it
    was: it did not wait on him, or the lane has another question open. Raises ValueError."""
    path = _lanes_path(name)
    words, doing = _plain_field(words), _plain_field(doing)
    if path is None:
        raise ValueError(f"no ask file at {name} (write it as L/<lane folder>/<file>.md)")
    if not words or not doing:
        raise ValueError("say his words and what we are doing about them")
    text = path.read_text(encoding="utf-8")
    title = _file_parts(text)[0]
    if not title:
        raise ValueError(f"{name} has no '# ' title to answer")
    shown = sorted({_headline_of(item, title) for item in collect_needs() if _item_file(item) == name}) or [_plain_field(title)]
    if ask:
        if _plain_field(ask) not in shown:
            raise ValueError(f"{name} is not listed with that question; it has: " + " / ".join(shown))
        shown = [_plain_field(ask)]
    if len(shown) > 1:
        raise ValueError(f"{name} is listed with {len(shown)} questions; say which with --ask: " + " / ".join(shown))
    day = datetime.fromtimestamp(now_epoch(now), ZoneInfo("America/New_York")).strftime("%-d %B %Y")
    _atomic_write(path, _with_answer(text, f"{day} | {shown[0]} | {words} | {doing}"))
    first = " ".join((line or f"WORKING | Jonathan answered on {day}: {words.rstrip('.')}. Now: {doing}").split())
    report = path.parent / "report.md"
    if not report.is_file():
        _atomic_write(report, f"{first}\n")
        return first
    old = report.read_text(encoding="utf-8", errors="replace")
    if not line:
        top = old.split("\n", 1)[0]
        folder = name.rsplit("/", 1)[0] + "/"
        open_too = any(_item_file(item).startswith(folder) and not was_answered(item) for item in collect_needs())
        if open_too or not WAITS_ON_HIM.search(top):
            return None
    _atomic_write(report, f"{first}\n\nBefore his answer: {old}")
    return first


def check_item(item):
    """(headline, [what is missing], the line he types for a yes or ""). Nothing missing means the item may reach Jonathan."""
    text = item.get("text") or ""
    inline = _labelled_parts(text)
    missing, title, sections, filed = [], "", {}, ""
    if "Item" in inline:
        filed = _lanes_file(inline["Item"].split()[0].strip("`")) if inline["Item"].split() else None
        if filed is None:
            missing.append("its ask file (it cannot be read)")
            filed = ""
        title, sections = _file_parts(filed)
    headline = (inline.get("Ask") or title or ITEM_LABEL.split(text)[0]).strip()
    plain = NEEDS_URL.sub(" ", headline)
    if (not plain.strip().endswith("?") or SECOND_SENTENCE.search(plain) or ONLY_TO_SEE.search(plain)
            or FILE_PATH.search(plain)):
        missing.append("a headline that is one plain question")
    pick = sections.get("recommendation") or " ".join(filter(None, (inline.get("Pick"), inline.get("Why"))))
    if not _written(pick):
        missing.append("a pick")
    elif not (inline.get("Why") or REASON.search(pick) or len(pick.split()) >= 8):
        missing.append("the reason for the pick")
    about = sections.get("what it's about") or inline.get("About") or ""
    if not _written(about) or LANE_BRIEF.search(about) or FILE_PATH.search(NEEDS_URL.sub(" ", about)):
        missing.append("what it is, in words for him")
    choices = [line for line in filed.splitlines() if line.startswith("Choice:")] or (inline.get("Choice") or "").splitlines()
    if not (_written(sections.get("what changes") or inline.get("Changes")) or (choices and all("|" in c for c in choices))):
        missing.append("what changes")
    losses = (ITEM_LABEL.split(words)[0] for words in LOSS.findall(f"{filed}\n{text}".replace("\u2019", "'")))
    if not any(_written(words) and not words.startswith("#") for words in losses):
        missing.append("what he would lose")
    if not _written(sections.get("how to undo") or inline.get("Undo")):
        missing.append("whether it can be undone")
    risk = re.search(r"(?m)^Risk:[ \t]*(send|live|access|delete|pay)\b", f"{filed}\nRisk: {inline.get('Risk', '')}", re.I)
    says = NEEDS_URL.sub(" ", " ".join(filter(None, (headline, sections.get("what yes does") or inline.get("Yes does")))))
    his_only = re.search(r"(?m)^Yours:[ \t]*yes\b", f"{filed}\nYours: {inline.get('Yours', '')}", re.I)
    typed = ""
    if not his_only and (risk or ACTS.search(NO_ACT.sub(" ", says.replace("\u2019", "'")))):
        lines = re.findall(r"(?m)^Copy:[ \t]*(.+)$", filed) + (inline.get("Copy") or "").splitlines()
        typed = next((found.group(1).strip().strip("`") for line in lines if (found := TYPED_LINE.match(line))), "")
        if not typed:
            missing.append("the exact line for him to type (Copy: Your typed yes | ...)")
    return headline, missing, typed


def lane_blocker(line1):
    """({"waits_on", "stuck", "frees"}, [what is missing]) of a blocked lane, read from its report's line 1."""
    line1 = line1 or ""
    fields = lbn.line1_fields(line1)
    parked = re.search(r"\bparked until ([^.|;]+)", line1, re.I)
    waits_on = fields.get("takes") or (f"until {parked.group(1).strip()}" if parked else "")
    stuck = re.sub(r"^[\s>*_`#-]*(?:BLOCKED|FAILED)\b", "", lbn.FIELD.sub(" ", line1))
    stuck = re.sub(r"\s+", " ", stuck).strip(" :|.,;*_-")
    plain = NEEDS_URL.sub(" ", stuck)
    if len(stuck.split()) < 3 or FILE_PATH.search(plain) or LANE_BRIEF.search(stuck):
        stuck = ""
    blocker = {"waits_on": waits_on, "stuck": stuck[:200], "frees": fields.get("moves", "")}
    named = (("waits_on", "who it waits on"), ("stuck", "what is stuck, in plain words"), ("frees", "what frees it"))
    return blocker, [words for key, words in named if not blocker[key]]


def mark_blocked(record, line):
    """Puts blocker (and blocker_missing) on a lane row the board shows as blocked, and takes them off any other."""
    record.pop("blocker", None)
    record.pop("blocker_missing", None)
    if record.get("group") == "failed" or (_line1_word(line) == "BLOCKED" and record.get("group") != "idle"):
        record["blocker"], missing = lane_blocker(line)
        if missing:
            record["blocker_missing"] = missing


def pressed_answers():
    """His presses on the boards that are not done yet, each with what is being done about it. unsaid: nobody has written that."""
    root = Path(os.environ.get("HEX_OFFICE_HOME") or Path.home() / ".hex-office")
    saved = _load_json(root / "answers" / "answers.json", {})
    noted = _load_json(root / "marks" / "marks.json", {})
    saved = saved.get("answers") if isinstance(saved, dict) else None
    noted = noted.get("marks") if isinstance(noted, dict) else None
    noted = noted if isinstance(noted, dict) else {}
    pressed = []
    for answer in saved if isinstance(saved, list) else []:
        if not isinstance(answer, dict) or not isinstance(answer.get("id"), str) or not answer["id"]:
            continue
        mark = noted.get(answer["id"])
        mark = mark if isinstance(mark, dict) else {}
        state = str(mark.get("state") or "saved")
        if state == "done":
            continue
        why, typed = str(mark.get("why") or ""), answer.get("act") != "pick"
        if typed:
            waiting = "Your press is saved. It needs your typed yes before anything happens."
        elif state == "picked up":
            waiting = "Picked up. Nothing says yet what is being done."
        else:
            waiting = "Saved. Nobody has picked it up yet."
        pressed.append({"id": answer["id"], "question": str(answer.get("question") or ""), "answer": str(answer.get("answer") or ""),
                        "at": str(answer.get("at") or ""), "state": state, "doing": why or waiting, "unsaid": not (why or typed)})
    return pressed


def sift_needs(items, lanes, pressed=()):
    """(the items that may reach Jonathan, what needs writing first). Marks each lane no_item when no item on his list is about it:
    a lane's line alone never makes an item."""
    ready, writing = [], []
    for item in items:
        if was_answered(item):   # answered: it leaves the list, and nobody has to write it again
            continue
        headline, missing, typed = ("", [], "") if item.get("text") == LIST_UNREAD else check_item(item)
        if not missing:
            if typed:
                item["typed_yes"] = typed
            # a press we could not act on is asked again, so it does not count as answered; of several, the newest does
            answered = max((answer for answer in pressed if headline and answer["question"] == headline and answer["state"] != "couldn't"),
                           key=lambda answer: answer["at"], default=None)
            if answered:
                item["answered"] = answered
            ready.append(item)
            continue
        writing.append({"n": item["n"], "headline": headline[:160], "missing": missing,
                        **({"lane": item["lane"]} if item.get("lane") else {})})
    listed = {item["lane"] for item in ready if item.get("lane")}
    held = {entry.get("lane") for entry in writing}
    for lane in lanes:
        lane["no_item"] = lane.get("name") not in listed and lane.get("state") != "dialog"
        if lane["no_item"] and lane.get("group") == "waiting" and lane.get("name") not in held:
            writing.append({"lane": lane.get("name"), "headline": (lane.get("report_line1") or "")[:160],
                            "missing": ["an ask file on the list"]})
    return ready, writing


def writing_report(writing, blocked=(), pressed=()):
    """The hub's file: how many waiting things are not written well enough to be shown, and what each one lacks; then the
    blocked lanes that do not say why, and his presses that nothing answers."""
    head = f"# Needs writing: {len(writing)}\n\nNone of these is on Jonathan's list. How to write one: hub/live-office/ITEMS.md.\n\n"
    rows = []
    for entry in writing:
        name = " ".join(filter(None, (f"item {entry['n']}" if "n" in entry else "", entry.get("lane"))))
        rows.append(f"- {name}: missing {', '.join(entry['missing'])}. Now reads: {entry['headline']}\n")
    if blocked:
        rows.append(f"\n## Blocked lanes that do not say why: {len(blocked)}\n\n")
        rows += [f"- {entry['lane']}: missing {', '.join(entry['missing'])}. Line 1: {entry['headline']}\n" for entry in blocked]
    silent = [answer for answer in pressed if answer["unsaid"]]
    if silent:
        rows.append(f"\n## He pressed, and nothing says what we are doing: {len(silent)}\n\n")
        rows += [f"- {answer['id']} ({answer['answer']}): {answer['question']}\n" for answer in silent]
    return head + "".join(rows)


def collect_needs(lanes=None):
    """Read the ordered Jonathan list from the newest local hub hand-off, or return an empty list.
    A List: line there names a file that holds the list; when it cannot be read, the hand-off's own items show, and one item says so.
    Given the lane rows, each item that names a lane (see match_needs) carries it, so the page draws one card for the ask."""
    try:
        paths = list(state_dir().glob("hub-handoff-*.md"))
        newest = max(paths, key=lambda path: path.stat().st_mtime_ns, default=None)
        if newest is None:
            return []
        name, text = _split_list_line(newest.read_text(encoding="utf-8", errors="replace"))
        listed = None if name is None else _listed_needs(name)
        items = _parse_needs(text) if listed is None else listed
        if lanes:
            items = match_needs(items, lanes)
        if name is not None and listed is None:
            items = items + [{"n": max((item["n"] for item in items), default=0) + 1, "text": LIST_UNREAD}]
        return items
    except (OSError, ValueError, TypeError):
        return []


def _last_active(row, report_time, out_log):
    """When the lane last did anything: the newest of its report, its out.log and the end of the day the index says it started.
    None when none is known, and then nothing ages out."""
    stamps = [report_time]
    out = _stat(out_log) if out_log else None
    if out:
        stamps.append(out[0] / 1e9)
    try:
        stamps.append(datetime.strptime((row or {}).get("date", ""), "%Y-%m-%d").replace(tzinfo=EASTERN).timestamp() + 86400)
    except ValueError:
        pass
    stamps = [t for t in stamps if t]
    return max(stamps) if stamps else None


def _aged_group(record, now_ts):
    """A run that died long ago is history, not a failure to act on. Jonathan's board counted 52 old headless runs
    (exit1, exit3, exit75, the oldest from October) as failed for ever, 13 Dec 2026. Only a dead run ages out: a BLOCKED line,
    a stopped window lane or a lane with no window keep their own rules. A stopped headless run is a dead run too (the page files it
    under past runs). The state word stays, so the tile still says what happened."""
    if record.get("group") != "failed":
        return record.get("group")
    state, word = record.get("state") or "", _line1_word(record.get("report_line1"))
    dead_run = state == "error" or (re.fullmatch(r"exit\d+", state) and state != "exit0") or word == "FAILED"
    dead_run = dead_run or (state == "stopped" and record.get("engine") in lb.HEADLESS_ENGINES)
    last = record.get("last_active")
    if dead_run and word != "BLOCKED" and last and now_ts - last > DEAD_RUN_DAYS * 86400:
        return "idle"
    return "failed"


def _lane_paths(row, folder):
    report = Path(row["report"]) if row and row.get("report") not in ("", "-") else (folder / "report.md" if folder else None)
    prompt = Path(row["prompt"]) if row and row.get("prompt") not in ("", "-") else (folder / "prompt.md" if folder else None)
    out_log = folder / "out.log" if folder else None
    return report, prompt, out_log


def _lane_fingerprints(name, row, folder, window, rows):
    report, prompt, out_log = _lane_paths(row, folder)
    report_stat = _stat(report) if report else None
    prompt_stat = _stat(prompt) if prompt else None
    out_stat = _stat(out_log) if out_log else None
    transcript = None
    if row and not _headless(row):
        sid = lb.live_session(row, rows)
        transcript = lb.transcript_path(row, sid)
    transcript_stat = _stat(transcript) if transcript else None
    row_hash = _fingerprint(row or {})
    cards_stat = _stat(folder / "cards.md") if folder else None
    state_fp = _fingerprint([row_hash, window.get("activity") if window else None,
                              report_stat, out_stat, transcript_stat, cards_stat])
    card_fp = _fingerprint([prompt_stat, report_stat])
    return state_fp, card_fp, row_hash, report, prompt, out_log


def _unknown_lane(name, folder, now):
    report = folder / "report.md" if folder else None
    raw_line = lb.first_line(report) if report else ""
    line = hd.one_line(raw_line, 140)
    report_time = None
    if report:   # a window with no index row and no hand-off folder (the "fleet" window, 13 Dec 2026) has no report: a no-report row, never a crash
        try:
            report_time = report.stat().st_mtime
        except OSError:
            pass
    cards = hd.lane_cards(folder) if folder else set()
    return {
        "name": name, "repo": "unknown", "engine": "unknown", "model": "unknown",
        "state": "unknown lane", "group": "idle", "report_line1": line, "report_time": report_time,
        "report_verdict": "written" if line else "not yet", "waits_on": "", "later_date_flag": False,
        "context_k": None, "recycle_k": None, "context_warning": False, "cards": sorted(cards),
        "folder": folder.name if folder else "", "draft_ids": [], "asks": "", "refs": [],
    }


# ---------------------------------------------------------------- the headline counts, kept over time (12 Dec 2026, board-unstick)
# Jonathan, 12 Dec: "I still want to see the total and to know it's going down". The page counts Blocked itself (board.js classify); this reads the same
# rows the same way for the cases that make up the count, writes one row to history.tsv when a count changes, and hands the page yesterday's number and a
# 14-day line. A BLOCKED report older than BLOCKED_DAYS is not in the Blocked count, but it is not hidden: it is counted as "older".
HISTORY_KEEP_DAYS = 60
HISTORY_LINE_DAYS = 14
HISTORY_FIELDS = ("blocked", "older", "waiting", "failed", "parked")
READY_DAYS = 3   # the page's own limit (board.js READY_DAYS) for a lane that waits on Jonathan


def _age_days(row, now_ts):
    t = row.get("stopped_since") if row.get("state") == "stopped" and row.get("stopped_since") else row.get("report_time")
    return (now_ts - t) / 86400 if t else float("inf")


def _next_data(path):
    """next.json's per-lane facts (the last cycle's), which the page also uses to place a lane: an ended lane is idle, a READY lane the hub takes is Blocked."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")).get("lanes", {})
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def headline_counts(lanes, now_ts, nxt=None):
    """{blocked, older, waiting, failed, parked}: the board's headline numbers, read from the lane rows the way board.js places them. blocked is a BLOCKED
    report (or a failed lane with a window) within BLOCKED_DAYS; older is a BLOCKED report past it; waiting is a lane waiting on Jonathan within READY_DAYS;
    parked is a PARKED line 1, which is a pause and never part of blocked; failed is the lanes bucket() calls failed, as the headline says."""
    counts = dict.fromkeys(HISTORY_FIELDS, 0)
    nxt = nxt or {}
    for row in lanes:
        word = lbn.first_word(row.get("report_line1"))  # the first capital word, the way board.js firstWord reads it; it knows PARKED, which lane_brief's state list does not
        age = _age_days(row, now_ts)
        if lbn.bucket(row, (nxt.get(row.get("name")) or {}).get("ended")) == "failed":
            counts["failed"] += 1
        if word == "CLOSED" or (nxt.get(row.get("name")) or {}).get("ended") or (row.get("group") == "working" and word != "BLOCKED") or (word == "WORKING" and row.get("live")):
            continue
        if word == "PARKED":
            counts["parked"] += 1
        elif word in ("DONE", "SUPERSEDED"):
            continue
        elif word == "BLOCKED":
            counts["blocked" if age <= BLOCKED_DAYS else "older"] += 1
        elif not row.get("report_line1") and row.get("state") != "stopped":
            continue
        elif row.get("group") == "failed":
            if row.get("engine") not in lb.HEADLESS_ENGINES and row.get("state") not in ("stopped", "no window") and age <= BLOCKED_DAYS:
                counts["blocked"] += 1
        elif row.get("group") == "waiting" and age <= READY_DAYS:
            counts["blocked" if (nxt.get(row.get("name")) or {}).get("who") == "the hub" else "waiting"] += 1
    return counts


def _history_rows(path):
    rows = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 1 + len(HISTORY_FIELDS):
            try:
                rows.append((int(parts[0]), {k: int(v) for k, v in zip(HISTORY_FIELDS, parts[1:])}))
            except ValueError:
                continue
    return rows


def record_history(path, counts, now_ts):
    """Append one row (epoch, then the five counts) when any count differs from the last row; drop rows older than HISTORY_KEEP_DAYS. -> all the rows."""
    rows = _history_rows(path)
    kept = [r for r in rows if now_ts - r[0] <= HISTORY_KEEP_DAYS * 86400]
    changed = not rows or rows[-1][1] != counts
    if changed:
        kept.append((int(now_ts), dict(counts)))
    if changed or len(kept) != len(rows):
        _atomic_write(path, "".join("\t".join([str(t)] + [str(c[k]) for k in HISTORY_FIELDS]) + "\n" for t, c in kept))
    return kept


def trend_block(rows, counts, now_ts):
    """The model's "trend": per count, now, yesterday (the last reading at least a day old; the first reading when the history is younger, with
    "exact": false), the change, and HISTORY_LINE_DAYS end-of-day values for the line. Days with no row repeat the last reading."""
    out = {}
    day = 86400
    for key in HISTORY_FIELDS:
        base, exact = None, True
        for t, c in rows:
            if now_ts - t >= day:
                base = (t, c[key])
        if base is None and rows:
            base, exact = (rows[0][0], rows[0][1][key]), False
        line = []
        for back in range(HISTORY_LINE_DAYS - 1, -1, -1):
            cut = now_ts - back * day
            value = None
            for t, c in rows:
                if t <= cut:
                    value = c[key]
            line.append(value if value is not None else (rows[0][1][key] if rows else counts[key]))
        line[-1] = counts[key]
        out[key] = {"now": counts[key], "yesterday": base[1] if base else counts[key], "since": base[0] if base else int(now_ts),
                    "exact": exact, "delta": counts[key] - (base[1] if base else counts[key]), "line": line}
    return out


def lane_summary(lanes, nxt=None):
    """The headline, counted with bucket(), so each lane is in exactly one number. A lane that needs Jonathan stays under waiting even
    while its window is busy; the headline says how many of those are busy, so working is never read as 0 while a lane is working."""
    nxt = nxt or {}
    buckets = [(lbn.bucket(r, (nxt.get(r.get("name")) or {}).get("ended")), r) for r in lanes]
    counts = {b: sum(x == b for x, _ in buckets) for b in ("waiting", "blocked", "failed", "working", "idle")}
    busy = sum(b == "waiting" and r.get("state") == "working" for b, r in buckets)
    waiting = f"{counts['waiting']} waiting" + (f" ({busy} busy)" if busy else "")
    return (f"Lane board · {waiting} · {counts['blocked']} blocked · {counts['failed']} failed · "
            f"{counts['working']} working · {counts['idle']} idle")


def collect_lanes(now_ts=None, cache=None, full=False, lane=None, problems=None):
    """Build lane rows from lane_brief only; dispatcher flags are never read."""
    now_ts = now_epoch(now_ts)
    cache = cache if isinstance(cache, dict) else {}
    problems = problems if problems is not None else []
    root = state_dir() / "lanes"
    rows, by_name = _index_rows(root)
    windows, window_problem = _windows()
    if window_problem:
        problems.append(window_problem)
    # a headless run whose lane folder is archived reads "working" for ever, even when its tmux window was left open
    names = {n for n in windows if not (_headless(by_name.get(n) or {}) and not _row_folder(by_name.get(n), n, root))}
    # a headless run whose lane folder the hub has archived has no log left to read, so it would read "working" for ever: it is history
    names.update(name for name, row in by_name.items() if _headless(row) and _row_folder(row, name, root))
    names.update(_blocked_without_window(by_name, windows, now_ts))
    table = _proc_table()
    previous = {} if full else (cache.get("lanes") if isinstance(cache.get("lanes"), dict) else {})
    current = {}
    results = []
    for name in sorted(names):
        row = by_name.get(name)
        folder = _row_folder(row, name, root) if row else _row_folder({}, name, root)
        if row is None:
            record = _unknown_lane(name, folder, now_ts)
            state_fp = _fingerprint(["unknown", _stat(folder / "report.md") if folder else None])
            card_fp = _fingerprint([_stat(folder / "prompt.md") if folder else None,
                                    _stat(folder / "report.md") if folder else None])
            prior = previous.get(name, {})
            if not full and prior.get("fp") == state_fp and prior.get("card_fp") == card_fp:
                record = dict(prior.get("record") or record)
            record["fingerprint"] = state_fp
            current[name] = {"fp": state_fp, "card_fp": card_fp, "row_hash": "", "record": record}
            results.append(record)
            continue

        window = windows.get(name, {})
        state_fp, card_fp, row_hash, report_path, prompt_path, out_log = _lane_fingerprints(name, row, folder, window, rows)
        prior = previous.get(name, {})
        state_changed = full or lane == name or prior.get("fp") != state_fp
        old_state = (prior.get("record") or {}).get("state") if isinstance(prior.get("record"), dict) else None
        # a log nobody writes to changes no fingerprint, so a headless lane last seen working is looked at again every time:
        # the clock and the process, not a file, are what turn it into stopped
        if _headless(row) and old_state == "working":
            state_changed = True
        card_changed = full or prior.get("card_fp") != card_fp
        old_record = prior.get("record") if isinstance(prior.get("record"), dict) else {}
        if state_changed:
            try:
                row_changed = full or prior.get("row_hash") != row_hash
                brief = lb.brief(name, now=now_ts, light=True, recycle=row_changed)
                if brief is None:
                    raise LookupError("lane index row disappeared")
            except Exception as exc:
                problems.append(f"Lane reader failed: {type(exc).__name__}")
                brief = {"lane": name, "engine": row.get("billing", "unknown"), "status": "unreadable",
                         "report": {"path": str(report_path or ""), "state": "not yet", "line1": ""},
                         "context_k": None, "recycle_k": None, "dialog": {"held": False}}
            if not row_changed:
                brief["recycle_k"] = old_record.get("recycle_k")
            rep = brief.get("report") if isinstance(brief.get("report"), dict) else {}
            report_source = rep.get("path") or report_path
            raw_line1 = rep.get("line1") or (lb.first_line(report_source) if report_source else "")
            line1 = hd.one_line(raw_line1, 140)
            report_time = None
            try:
                report_time = Path(rep.get("path") or report_path).stat().st_mtime
            except (OSError, TypeError):
                pass
            waits_on = rep.get("waits_on") or ""
            word = rep.get("line1_word") or _line1_word(line1)
            dialog = brief.get("dialog") if isinstance(brief.get("dialog"), dict) else {}
            status = "dialog" if dialog.get("held") else brief.get("status", "unreadable")
            verdict = rep.get("state", "not yet")
            cards_text = _read_text(folder / "cards.md") if folder else ""
            report_text = _read_text(report_source) if report_source else ""
            asks = lane_asks(word, waits_on, report_text, cards_text)
            group = _group(status, word, waits_on, verdict, asks)
            ctx, recycle = brief.get("context_k"), brief.get("recycle_k")
            try:
                ctx_n, recycle_n = float(ctx), float(recycle)
            except (TypeError, ValueError):
                ctx_n = recycle_n = None
            record = {
                "name": name, "repo": Path(row.get("dir") or "").name or "unknown",
                "engine": brief.get("engine") or ("claude" if not _headless(row) else row.get("billing", "unknown")),
                "model": row.get("model") or "unknown", "billing": row.get("billing", ""), "state": status, "group": group,
                "report_line1": line1, "report_time": report_time, "report_verdict": verdict,
                "waits_on": waits_on,
                "later_date_flag": hd.later_date(raw_line1, datetime.fromtimestamp(now_ts, EASTERN)),
                "stopped_since": brief.get("stopped_since") if status == "stopped" else None,
                "context_k": ctx_n, "recycle_k": recycle_n,
                "context_warning": bool(ctx_n is not None and recycle_n and ctx_n >= recycle_n * 0.8),
                "cards": list(old_record.get("cards", [])),
                "last_active": _last_active(row, report_time, out_log),
                "folder": folder.name if folder else "", "draft_ids": lane_draft_ids(report_text, cards_text), "asks": asks,
                "refs": lane_refs(report_text, cards_text) if group == "waiting" else [],
            }
            if word == "READY" and not asks and status != "dialog":
                record["idle_why"] = "nothing asked of Jonathan"
        else:
            record = dict(old_record)

        record["group"] = _aged_group(record, now_ts)
        # the whole line 1, not the shortened one the row shows: the labels stand at its end
        mark_blocked(record, (lb.first_line(report_path) if report_path else "") or record.get("report_line1"))
        if card_changed:
            record["cards"] = sorted(hd.lane_cards(folder)) if folder else []
        record["window"] = None if window_problem else name in windows
        record["live"] = _is_live(_line1_word(record.get("report_line1")), window, table)
        here = _window_folder(window, table)
        if here:
            record["repo"] = here
        record["fingerprint"] = state_fp
        current[name] = {"fp": state_fp, "card_fp": card_fp, "row_hash": row_hash,
                         "recycle": {"row": row_hash, "k": record.get("recycle_k")}, "record": record}
        results.append(record)
    cache["lanes"] = current
    results.sort(key=lambda r: (GROUP_ORDER.get(r.get("group"), 3), -(r.get("report_time") or 0), r.get("name", "")))
    return results


def _epoch(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _number(value):
    return float(value) if (isinstance(value, (int, float)) and not isinstance(value, bool)
                            and math.isfinite(value)) else None


# now_ts is taken when a build starts and a reading can be written while it runs, so a stamp a few seconds "ahead" is the freshest
# there is. Only a stamp further ahead than this is a wrong clock.
CLOCK_SLACK_S = 300


def _reading(source, percent, as_of, age_limit, now_ts):
    stale = bool(as_of is not None and (as_of - now_ts > CLOCK_SLACK_S or now_ts - as_of > age_limit))
    return {"source": source, "percent": percent, "as_of": as_of, "age_limit_s": age_limit,
            "stale": stale}


def _source_cached(cache, name, path, full):
    prior = cache.get(name) if isinstance(cache.get(name), dict) else {}
    fp = _stat(path)
    if not full and fp is not None and fp == prior.get("fp") and isinstance(prior.get("value"), dict):
        return dict(prior["value"]), fp, True
    return {}, fp, False


def _statusline(path, now_ts, cache, full):
    value, fp, hit = _source_cached(cache, "statusline", path, full)
    if not hit:
        value = {"percent": None, "as_of": None, "reset_at": None}
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            seven = raw.get("seven_day") if isinstance(raw, dict) else None
            percent = _number(seven.get("used_percentage")) if isinstance(seven, dict) else None
            as_of = _epoch(raw.get("saved_at")) if isinstance(raw, dict) else None
            reset = _epoch(seven.get("resets_at")) if isinstance(seven, dict) else None
            if percent is not None and as_of is not None:
                value.update(percent=percent, as_of=as_of, reset_at=reset)
        except (OSError, ValueError, TypeError):
            pass
        cache["statusline"] = {"fp": fp, "value": value}
    return _reading("Claude Code statusline", value["percent"], value["as_of"], AGE_LIMITS["statusline"], now_ts), value["reset_at"]


def _calibration(path, now_ts, cache, full):
    value, fp, hit = _source_cached(cache, "calibration", path, full)
    if not hit:
        value = {"percent": None, "as_of": None, "ends": None}
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
            percent = _number(raw.get("pct")) if isinstance(raw, dict) else None
            as_of = _epoch(raw.get("at")) if isinstance(raw, dict) else None
            ends = _epoch(raw.get("resets_at")) if isinstance(raw, dict) else None
            if ends is None and isinstance(raw, dict) and _epoch(raw.get("week_start")) is not None:
                ends = _epoch(raw.get("week_start")) + 7 * 86400
            if percent is not None and as_of is not None:
                value.update(percent=percent, as_of=as_of, ends=ends)
        except (OSError, ValueError, TypeError):
            pass
        cache["calibration"] = {"fp": fp, "value": value}
    reading = _reading("calibration", value["percent"], value["as_of"], AGE_LIMITS["calibration"], now_ts)
    reading["window_ends"] = value.get("ends")
    return reading


def _raise_to_calibration(reading, calibration, now_ts):
    """Usage only rises inside a week, so a claude.ai reading taken in the current window is a floor for every other source: a lower
    figure (a quiet session's old gauge, an estimate over a short ledger) is raised to it and says so. A reading from before the last
    reset, or with no known window, is no floor (14 Dec 2026: the board showed 55% against a 72% claude.ai reading)."""
    floor, ends = calibration.get("percent"), calibration.get("window_ends")
    if floor is None or ends is None or reading.get("percent") is None or reading["percent"] >= floor:
        return reading
    if not (calibration["as_of"] <= now_ts < ends):
        return reading
    out = dict(reading)
    out.update(percent=floor, raised_from=reading["percent"])
    if out.get("projected") is not None:
        out["projected"] = out["projected"] + floor - reading["percent"]
    return out


RECALIBRATE_DROP = 10    # points below the claude.ai reading at which the week looks reset early


def _reset_suspected(reading, calibration, now_ts):
    """True when the status line figure, written after the claude.ai reading and in the same week, sits well below it: the week's
    usage may have been reset early. The lower figure is not trusted by itself (a window can hand back an old one); it only asks
    lane_board_task.py for one fresh claude.ai reading, which moves the floor."""
    floor, ends, percent = calibration.get("percent"), calibration.get("window_ends"), reading.get("percent")
    if floor is None or ends is None or percent is None or reading.get("stale"):
        return False
    return calibration["as_of"] < reading["as_of"] and calibration["as_of"] <= now_ts < ends and floor - percent >= RECALIBRATE_DROP


def _estimate(path, now_ts, cache, full):
    value, fp, hit = _source_cached(cache, "estimate", path, full)
    if not hit:
        value = {"percent": None, "burn_per_day": None, "projected": None, "resets": None, "as_of": None}
        try:
            p = Path(path)
            line = p.read_text(encoding="utf-8").strip()
            parsed = hd.parse_budget(line)
            if parsed:
                value.update(parsed)
                value["percent"] = parsed["used"]
                value["as_of"] = p.stat().st_mtime
        except OSError:
            pass
        cache["estimate"] = {"fp": fp, "value": value}
    reading = _reading("model-free estimate", value["percent"], value["as_of"], AGE_LIMITS["estimate"], now_ts)
    reading.update({"burn_per_day": value["burn_per_day"], "projected": value["projected"], "resets": value["resets"]})
    return reading


def run_spend(full=False):
    """Read the existing lane-spend calculation; a full run ingests, ordinary ticks do not."""
    cmd = [sys.executable, str(SCRIPTS / "lane_spend.py"), "--json", "--top", "5"]
    if not full:
        cmd.append("--no-ingest")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    try:
        value = json.loads(result.stdout)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


EGG_REPO = "TortoiseWolfe/harmonic-egg"
EGG_INTERVAL = 3600       # GitHub is asked at most once an hour; the page marks the count stale after three


def run_egg_issues(runner=None):
    """Open issues of the Harmonic Egg repo, pull requests left out (the search's is:issue), or None."""
    cmd = ["gh", "api", "-X", "GET", "search/issues", "-f", f"q=repo:{EGG_REPO} is:issue is:open",
           "-f", "per_page=1", "--jq", ".total_count"]
    try:
        result = (runner or subprocess.run)(cmd, capture_output=True, text=True, timeout=15, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    try:
        count = int(result.stdout.strip())
    except ValueError:
        return None
    return count if count >= 0 else None


def _harmonic_egg(now_ts, gauge_cache, full, runner=None):
    """{count, as_of, age_limit_s}; a failed read keeps the last good count with its old as_of so the page shows its age."""
    cached = gauge_cache.get("harmonic_egg")
    good = (isinstance(cached, dict) and _number(cached.get("count")) is not None
            and _number(cached.get("as_of")) is not None)
    checked = _number(cached.get("checked_at")) if isinstance(cached, dict) else None
    if not full and good and checked is not None and 0 <= now_ts - checked < EGG_INTERVAL:
        return {"count": int(cached["count"]), "as_of": cached["as_of"], "age_limit_s": 3 * EGG_INTERVAL}
    count = run_egg_issues(runner) if runner else run_egg_issues()
    if count is not None:
        gauge_cache["harmonic_egg"] = {"count": count, "as_of": now_ts, "checked_at": now_ts}
        return {"count": count, "as_of": now_ts, "age_limit_s": 3 * EGG_INTERVAL}
    if good:
        gauge_cache["harmonic_egg"] = dict(cached, checked_at=now_ts)
        return {"count": int(cached["count"]), "as_of": cached["as_of"], "age_limit_s": 3 * EGG_INTERVAL}
    return None


def _ledger_mtime():
    path = home_dir() / ".local" / "share" / "ledger" / "ledger.db"
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _console(path, now_ts):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    # Since 18 Dec 2026 console_probe_watch.py writes the cost key's line after the worker key's, so the last line is not the worker key's.
    # The cost key's lines say "cost key" or "cost-key"; this gauge reads the newest line that does not.
    worker = [l.strip() for l in lines if l.strip() and not re.search(r"cost[ -]key", l, re.I)]
    if not worker:
        return None
    line = worker[-1]
    cells = line.split()
    if len(cells) < 4:
        return None
    try:
        as_of = datetime.strptime(" ".join(cells[:2]), "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return None
    word = cells[3].rstrip(":").lower()
    return {"ok": word in ("ok", "pass", "passed", "200"), "status_word": word, "as_of": as_of,
            "stale": as_of - now_ts > CLOCK_SLACK_S or now_ts - as_of > 36 * 3600}


SHARE_DAYS = 7
SHARE_ENGINES = ("claude", "agy", "codex", "copilot", "opencode", "local")
ENGINE_NAMES = {"claude": "Claude", "agy": "Gemini (agy)", "codex": "Codex", "copilot": "Copilot",
                "opencode": "OpenCode", "local": "Local model"}
CLAUDE_FAMILIES = ("opus", "sonnet", "haiku", "fable")
def _engine_blocks(path):
    """{engine: (until_epoch, resets_at_epoch)} from the engine-blocks file; an unreadable or odd file means no blocks."""
    data = _load_json(path, {})
    blocks = {}
    for engine, rec in (data.items() if isinstance(data, dict) else ()):
        if not isinstance(rec, dict):
            continue
        until = _number(rec.get("until"))
        resets_at = _number(rec.get("resets_at"))
        if until is not None or resets_at is not None:
            blocks[str(engine)] = (until, resets_at)
    return blocks


def _family(engine, model):
    if engine != "claude":
        return engine
    text = str(model or "").lower()
    for family in CLAUDE_FAMILIES:
        if family in text:
            return "claude-" + family
    return "claude"


def engine_share(lanes, now_ts, blocks_path=None):
    """Which engines and models the lanes were delegated to over the last SHARE_DAYS, and which free ones sat unused.

    Counts come from the lane rows themselves (engine, model, and the report's last write as the lane's date); an engine
    that is out comes from engine-blocks.json. No allowance number is invented: a free engine with no published count
    shows its state (used, up, or out until a time), never a percent of a made-up limit."""
    blocks = _engine_blocks(blocks_path or state_dir() / "engine-blocks.json")
    window = now_ts - SHARE_DAYS * 86400
    tally = {}
    total = 0
    for row in lanes or []:
        stamp = _number(row.get("report_time"))
        if stamp is None or stamp < window or stamp > now_ts + 3600:
            continue
        engine = str(row.get("engine") or "unknown")
        key = _family(engine, row.get("model"))
        entry = tally.setdefault(key, {"lanes": 0, "working": 0, "engine": engine})
        entry["lanes"] += 1
        entry["working"] += 1 if lbn.bucket(row) == "working" else 0
        total += 1
    for engine in SHARE_ENGINES:
        if engine != "claude" and engine not in tally:
            tally[engine] = {"lanes": 0, "working": 0, "engine": engine}
    rows = []
    for key, entry in tally.items():
        engine = entry["engine"]
        free = engine != "claude"
        until, rec_reset = blocks.get(engine, (None, None))
        out = free and until is not None and until > now_ts
        state = "out" if out else ("up" if free and entry["lanes"] == 0 else "used")
        resets_at = None
        if free:
            if rec_reset is not None and rec_reset > now_ts:
                resets_at = rec_reset
            elif out:
                resets_at = until
        family = key.split("-", 1)[1] if key.startswith("claude-") else ""
        label = ENGINE_NAMES.get(engine, engine) + (" " + family.capitalize() if family else "")
        rows.append({"key": key, "engine": engine, "label": label, "lanes": entry["lanes"],
                     "working": entry["working"],
                     "share": round(entry["lanes"] * 100 / total, 1) if total else 0.0,
                     "free": free, "state": state, "out_until": until if out else None,
                     "resets_at": resets_at})
    rows.sort(key=lambda r: (-r["lanes"], r["key"]))
    return {"window_days": SHARE_DAYS, "total": total, "rows": rows}   # no as_of: a time that moves every tick would rebuild the page every tick


def collect_gauges(now_ts=None, cache=None, full=False, spend_data=UNSET, problems=None, lanes=None, gh_full=None, gh_runner=None):
    lane_rows = lanes   # the spend section below reuses the name "lanes" for its own list
    now_ts = now_epoch(now_ts)
    cache = cache if isinstance(cache, dict) else {}
    problems = problems if problems is not None else []
    ledger = home_dir() / ".config" / "ledger"
    gauge_cache = cache.get("gauges")
    if not isinstance(gauge_cache, dict):
        gauge_cache = {}
        cache["gauges"] = gauge_cache
    statusline, status_reset = _statusline(ledger / "statusline-rate-limits.json", now_ts, gauge_cache, full)
    calibration = _calibration(ledger / "limit-calibration.json", now_ts,
                                gauge_cache, full)
    estimate = _estimate(state_dir() / "hub-digest-budget.txt", now_ts, gauge_cache, full)
    recalibrate = _reset_suspected(statusline, calibration, now_ts)
    statusline = _raise_to_calibration(statusline, calibration, now_ts)
    estimate = _raise_to_calibration(estimate, calibration, now_ts)
    readings = [statusline, calibration, estimate]
    fresh_values = [r["percent"] for r in readings if r["percent"] is not None and not r["stale"]]
    disagree = any(abs(a - b) > 10 for i, a in enumerate(fresh_values) for b in fresh_values[i + 1:])
    reset_at = status_reset
    if reset_at is None and estimate.get("resets"):
        reset_at = hd.weekly_reset_ts("Week resets " + estimate["resets"] + ":")
    days_left = max(0, math.ceil((reset_at - now_ts) / 86400)) if reset_at is not None else None

    # If the week just reset (less than 6 hours ago), the 24-hour burn rate spans the old week
    # and is not reliable for projection. Suppress projection and show "too early to project".
    week_start = hd.week_start_ts(estimate.get("resets") and "Week resets " + estimate["resets"] + ":" or "", now_ts) if estimate.get("resets") else None
    too_early = week_start is not None and (now_ts - week_start) < 6 * 3600
    if too_early:
        estimate = dict(estimate)
        estimate["burn_per_day"] = None
        estimate["projected"] = None
        estimate["too_early_to_project"] = True

    spend_cache = cache.get("spend") if isinstance(cache.get("spend"), dict) else {}
    spend_cache_at = _number(spend_cache.get("at"))
    if spend_data is UNSET:
        if not full and spend_cache_at is not None and 0 <= now_ts - spend_cache_at < SPEND_INTERVAL:
            spend_data = spend_cache.get("json")
            ingested_at = spend_cache.get("ingested_at")
        else:
            spend_data = run_spend(full=full)
            ingested_at = now_ts if full else _ledger_mtime()
            if spend_data is not None:
                cache["spend"] = {"at": now_ts, "ingested_at": ingested_at, "json": spend_data}
            else:
                problems.append("Spend reading unavailable")
    else:
        ingested_at = spend_data.get("ingested_at") if isinstance(spend_data, dict) else None
        if ingested_at is None and isinstance(spend_data, dict):
            ingested_at = now_ts
        if spend_data is not None:
            cache["spend"] = {"at": now_ts, "ingested_at": ingested_at, "json": spend_data}
    if not isinstance(spend_data, dict):
        spend = {"hub_usd": None, "lanes": [], "total_usd": None, "ingested_at": None, "no_spend": False}
    else:
        hub = spend_data.get("hub") if isinstance(spend_data.get("hub"), dict) else {}
        lanes = spend_data.get("lanes") if isinstance(spend_data.get("lanes"), list) else []
        ledger_age = _number(ingested_at)
        if ledger_age is None:
            spend = {"hub_usd": None, "lanes": [], "total_usd": None, "ingested_at": None, "no_spend": False}
        else:
            lanes = [{"name": l.get("name", "unknown"), "usd": _number(l.get("usd")),
                      "families": l.get("families") if isinstance(l.get("families"), dict) else {}}
                     for l in lanes[:5] if isinstance(l, dict)]
            hub_usd = _number(hub.get("usd"))
            total_usd = _number(spend_data.get("total"))
            no_spend = (not lanes and (hub_usd is None or hub_usd == 0) and (total_usd is None or total_usd == 0))
            spend = {"hub_usd": hub_usd, "lanes": lanes, "total_usd": total_usd,
                     "ingested_at": ledger_age, "no_spend": no_spend,
                     "summary": [NO_SPEND] if no_spend else hd.spend_section(spend_data, top=5)[1]}
    console = console_load.load(now_ts, gauge_cache, lane_rows, _console(state_dir() / "console-probe.log", now_ts), full=full)
    return {
        "week": {"headline": statusline, "crosschecks": [calibration, estimate], "disagree": disagree, "recalibrate": recalibrate,
                 "reset_at": reset_at, "days_left": days_left,
                 "burn_per_day": estimate.get("burn_per_day"), "projected": estimate.get("projected"),
                 "too_early_to_project": estimate.get("too_early_to_project", False)},
        "spend": spend, "console": console,
        "harmonic_egg": _harmonic_egg(now_ts, gauge_cache, full if gh_full is None else gh_full, gh_runner),
        "engines": engine_share(lane_rows, now_ts),
    }


CARDS_CACHE_V = 2   # 2: each card also carries its due day and whether it sits in a Waiting stack (the intake reads both)


def collect_cards(now_ts=None, lanes=None, cache=None, full=False, problems=None):
    now_ts = now_epoch(now_ts)
    cache = cache if isinstance(cache, dict) else {}
    problems = problems if problems is not None else []
    path = state_dir() / "deck-cards-cache.json"
    fp = _stat(path)
    cached = cache.get("cards") if isinstance(cache.get("cards"), dict) else {}
    card_problems = []
    if not full and fp is not None and fp == cached.get("fp") and cached.get("v") == CARDS_CACHE_V and isinstance(cached.get("list"), list):
        cards = [dict(card) for card in cached["list"] if isinstance(card, dict)]
        saved_problems = cached.get("problems")
        if isinstance(saved_problems, list):
            card_problems.extend(p for p in saved_problems if isinstance(p, str))
        stale_boards = sorted({
            int(card["board"]) for card in cards
            if isinstance(card.get("board"), int) and isinstance(card.get("read_at"), (int, float))
            and (now_ts - card["read_at"] < 0 or now_ts - card["read_at"] >= hd.DECK_TTL)
        })
        card_problems.extend(f"Deck read failed: board {board}: cached listing is stale" for board in stale_boards)
    else:
        meta, dues = {}, {}
        boards, failures = hd.deck_cards(now_ts, cache=path, meta=meta, dues=dues, cache_only=True, include_stale=True)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        cards = []
        for board, ids in sorted(boards.items()):
            entry = raw.get(str(board)) if isinstance(raw, dict) else None
            read_at = entry.get("t") if isinstance(entry, dict) else None
            for card_id in ids:
                info = meta.get(card_id) if isinstance(meta.get(card_id), dict) else {}
                punch = info.get("punch") if isinstance(info.get("punch"), list) else None
                if punch is not None:
                    punch = sorted(
                        [p for p in punch if isinstance(p, dict)],
                        key=lambda p: (str(p.get("owner", "")).lower() != "ours",
                                       str(p.get("owner", "")).lower(), str(p.get("text", ""))),
                    )
                cards.append({
                    "board": int(board), "id": int(card_id),
                    "title": hd.plain_title(info.get("title", ""), hd.DECK_TITLE_KEPT),
                    "stack": hd.plain_title(info.get("stack", ""), 30),
                    "changed": info.get("changed", ""), "read_at": read_at,
                    "punch": punch, "lanes": [],
                    "due": dues.get(card_id, ""), "waiting_stack": bool(info.get("waiting_stack")),
                })
        card_problems.extend(failures)
        if not cards and cached.get("list"):
            cards = [dict(card) for card in cached["list"]]
        cache["cards"] = {"fp": fp, "v": CARDS_CACHE_V, "list": cards, "problems": card_problems}
    problems.extend(dict.fromkeys(card_problems))
    lane_rows = lanes or []
    names_by_card = {}
    for row in lane_rows:
        if not intake.lane_on_card(row):
            continue
        for card_id in row.get("cards", []):
            names_by_card.setdefault(card_id, []).append(row.get("name", "unknown"))
    for card in cards:
        card["lanes"] = sorted(set(names_by_card.get(card["id"], [])))
    # After the cache, so a new or closed inbox line shows on the next build. The intake turns it into a wait (lane_board_intake.card_wait_marks).
    try:
        inbox_text = Path(hd.default_inbox()).read_text(encoding="utf-8", errors="replace")
    except OSError:
        inbox_text = ""
    intake.card_waits_on(cards, inbox_text, hd)
    return cards, list(dict.fromkeys(card_problems))


def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _age(timestamp, label=""):
    if not isinstance(timestamp, (int, float)):
        return "no age"
    stamp = format(float(timestamp), ".3f").rstrip("0").rstrip(".")
    label_attr = f' data-label="{_esc(label)}"' if label else ""
    prefix = _esc(label + " ") if label else ""
    return f'<span class="age" data-t="{stamp}"{label_attr}>{prefix}now</span>'


def _percent(value):
    return "no reading" if not isinstance(value, (int, float)) or isinstance(value, bool) else f"{value:g}%"


def _lane_row(row, cards_by_id=None):
    name = _esc(row.get("name"))
    anchor = _esc("lane-" + str(row.get("name", "")))
    report = _esc(row.get("report_line1") or "no report line")
    state = _esc(row.get("state") or "unknown")
    model = _esc(row.get("model") or "unknown")
    repo = _esc(row.get("repo") or "unknown")
    context = "—"
    if row.get("context_k") is not None and row.get("recycle_k") is not None:
        context = f'{row["context_k"]:g}K of {row["recycle_k"]:g}K'
    warning = " warning" if row.get("context_warning") else ""
    later = ' <strong class="later">later date</strong>' if row.get("later_date_flag") else ""
    cards_by_id = cards_by_id or {}
    card_links = []
    for card_id in row.get("cards", []):
        card = cards_by_id.get(card_id)
        if card:
            card_links.append(f'<a href="#card-{int(card["board"])}-{int(card["id"])}">b{int(card["board"])}/{int(card["id"])}</a>')
        else:
            card_links.append(_esc(card_id))
    card_text = " · cards " + ", ".join(card_links) if card_links else ""
    return (f'<article class="lane{warning}" id="{anchor}"><div><strong>{name}</strong> · {state} · {repo} · '
            f'{model} · {_esc(row.get("engine"))} · {context}{later}{card_text}</div>'
            f'<p>{report} <small>{_age(row.get("report_time"), "report")}</small> · '
            f'{_esc(row.get("report_verdict"))}</p></article>')


def _reading_markup(reading):
    source = _esc(reading.get("source"))
    value = _percent(reading.get("percent"))
    stale = bool(reading.get("stale"))
    age = _age(reading.get("as_of"), "read")
    cls = ' class="stale"' if stale else ""
    marker = " STALE" if stale else ""
    return f"<li{cls}><strong>{source}:</strong> {_esc(value)}{marker} · {age}</li>"


def _punch(card):
    steps = card.get("punch")
    if steps is None:
        return "<p>not read yet</p>"
    if not steps:
        return "<p>no punch list yet</p>"
    out = ["<ul>"]
    for step in steps:
        mark = "x" if step.get("done") else " "
        out.append(f'<li>[{mark}] <strong>{_esc(step.get("owner"))}</strong>: {_esc(step.get("text"))}</li>')
    out.append("</ul>")
    return "".join(out)


def _card_row(card, prefix="card"):
    lanes = card.get("lanes") or []
    lane_text = ", ".join(f'<a href="#lane-{_esc(name)}">{_esc(name)}</a>' for name in lanes) if lanes else "no lane named"
    title = _esc(card.get("title") or "untitled card")
    head = (f'b{int(card.get("board", 0))}/{int(card.get("id", 0))} "{title}" · {_esc(card.get("stack"))} '
            f'· changed {_esc(card.get("changed") or "?")} · {len(lanes)} lane(s): {lane_text}')
    return (f'<details class="card" id="{prefix}-{int(card.get("board", 0))}-{int(card.get("id", 0))}">'
            f"<summary>{head}</summary><div>{_punch(card)}"
            f'<p>Deck cache {_age(card.get("read_at"), "read")}</p></div></details>')


def _needs_card(card):
    steps = card.get("punch")
    if not isinstance(steps, list):
        return False
    first_open = next((p for p in steps if isinstance(p, dict) and not p.get("done")), None)
    return isinstance(first_open, dict) and str(first_open.get("owner", "")).lower() == "ours"


def render_html(model):
    lanes = model.get("lanes") or []
    needs_lanes = [r for r in lanes if r.get("group") == "waiting"]
    needs_cards = [c for c in model.get("cards", []) if _needs_card(c)]
    gauges = model.get("gauges") or {}
    week = gauges.get("week") or {}
    spend = gauges.get("spend") or {}
    lane_groups = {g: [r for r in lanes if r.get("group") == g] for g in ("failed", "working", "idle")}
    needs_summary = f"Needs you: {len(needs_lanes)} lane(s), {len(needs_cards)} card(s)"
    week_percent = _percent((week.get("headline") or {}).get("percent"))
    spend_summary = NO_SPEND if spend.get("no_spend") else _percent(spend.get("hub_usd"))
    gauge_summary = f"Week: {week_percent}; spend today: {spend_summary}"
    lane_summary = "Lanes: " + ", ".join(f"{len(lane_groups[g])} {g}" for g in ("failed", "working", "idle"))
    cards = model.get("cards") or []
    cards_by_id = {card.get("id"): card for card in cards}
    card_summary = f"Cards and punch lists: {len(cards)} open"
    sections = [
        ("needs", needs_summary, bool(needs_lanes or needs_cards)),
        ("gauges", gauge_summary, True),
        ("lanes", lane_summary, bool(lanes)),
        ("cards", card_summary, bool(cards)),
    ]
    first_open = next((name for name, _summary, nonempty in sections if nonempty), None)

    needs_body = "".join(_lane_row(r, cards_by_id) for r in needs_lanes)
    needs_body += "".join(_card_row(c, "needs-card") for c in needs_cards)
    if not needs_body:
        needs_body = "<p>Nothing waiting on you.</p>"
    gauge_lines = [_reading_markup(week.get("headline") or {})]
    gauge_lines.extend(_reading_markup(r) for r in week.get("crosschecks", []))
    disagree = '<p class="warning">Readings disagree by more than 10 points.</p>' if week.get("disagree") else ""
    reset = "unknown"
    if week.get("reset_at") is not None:
        reset = datetime.fromtimestamp(week["reset_at"], EASTERN).strftime("%a %-d %b %-I:%M %p %Z")
    burn = _percent(week.get("burn_per_day"))
    projected = _percent(week.get("projected"))
    days_left = "unknown" if week.get("days_left") is None else str(week["days_left"])
    spend_summary_lines = spend.get("summary") or ([NO_SPEND] if spend.get("no_spend") else ["no spend reading"])
    spend_lines = "".join(f"<li>{_esc(line)}</li>" for line in spend_summary_lines)
    console = gauges.get("console")
    if console:
        console_stale = bool(console.get("stale"))
        console_cls = ' class="stale"' if console_stale else ""
        console_marker = " STALE" if console_stale else ""
        console_line = (f'<p{console_cls}>Console worker key: {_esc(console.get("status_word"))}{console_marker} · '
                        f'checked daily 7:45 AM · {_age(console.get("as_of"))}'
                        + (f' · spend {_age(console.get("spend_checked_at"), "checked")}' if isinstance(console.get("spend_checked_at"), (int, float)) else "")
                        + '</p>')
    else:
        console_line = "<p>Console worker key: no reading</p>"
    gauges_body = (f'<p>Week reset: {_esc(reset)} · {days_left} day(s) left · burn/day {_esc(burn)} · '
                   f'projected {_esc(projected)}</p><ul>{"".join(gauge_lines)}</ul>{disagree}'
                   f'<h3>Spend today</h3><ul>{spend_lines}</ul>'
                   f'<p>Ledger {_age(spend.get("ingested_at"), "read")}</p>{console_line}')
    lane_body_parts = []
    for group in ("failed", "working", "idle"):
        lane_body_parts.extend(_lane_row(row, cards_by_id) for row in lane_groups[group])
    lane_body = "".join(lane_body_parts) or "<p>No lanes on this machine.</p>"
    card_body = "".join(_card_row(card) for card in sorted(cards, key=lambda c: (c.get("board", 0), c.get("id", 0))))
    if not card_body:
        card_body = "<p>No open assigned cards.</p>"
    bodies = {"needs": needs_body, "gauges": gauges_body, "lanes": lane_body, "cards": card_body}
    details = []
    for name, summary, _nonempty in sections:
        open_attr = " open" if name == first_open else ""
        summary_text = _esc(summary)
        if name == "gauges":
            summary_text += " · " + _age((week.get("headline") or {}).get("as_of"), "read")
            summary_text += " · ledger " + _age(spend.get("ingested_at"))
        details.append(f'<details id="section-{name}"{open_attr}><summary>{summary_text}</summary>{bodies[name]}</details>')
    model_json = json.dumps(model, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    style = """body{font:16px system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#20242a}
    details{border:1px solid #bbb;border-radius:.4rem;margin:.7rem 0;padding:.6rem 1rem}
    summary{font-weight:700;cursor:pointer}.lane,.card{margin:.5rem 0}.lane{padding:.5rem;border-left:4px solid #888}
    .lane.warning,.warning,.problems{border-color:#c60;color:#8a3100}.stale{color:#777}.later{color:#8a3100}
    p{margin:.4rem 0}.age{color:#555;font-size:.9em}#stopped{background:#a00;color:white;padding:.8rem}"""
    script = """(function(){const m=JSON.parse(document.getElementById('board-model').textContent);
    const b=document.getElementById('stopped');function age(t){const s=Math.max(0,Math.floor(Date.now()/1000-t));
    if(s<60)return 'now';if(s<3600)return Math.floor(s/60)+' min ago';if(s<86400)return Math.floor(s/3600)+' h ago';
    return Math.floor(s/86400)+' d ago'}function tick(){document.querySelectorAll('[data-t]').forEach(e=>{
    const t=Number(e.getAttribute('data-t'));if(Number.isFinite(t)){const label=e.getAttribute('data-label')||'';
    e.textContent=(label?label+' ':'')+age(t)}});b.hidden=Date.now()/1000-m.checked_at<=600}
    tick();setInterval(tick,15000)})();"""
    checked = model.get("checked_at", model.get("built_at", 0))
    problems = model.get("problems") if isinstance(model.get("problems"), list) else []
    problems_markup = ""
    if problems:
        problem_lines = "".join(f"<li>{_esc(line)}</li>" for line in problems)
        problems_markup = f'<aside class="problems"><strong>Problems</strong><ul>{problem_lines}</ul></aside>'
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta http-equiv="refresh" content="60">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>Lane board · {_esc(model.get("machine", "unknown"))}</title><style>{style}</style></head><body>'
            '<div id="stopped" hidden>Board stopped refreshing.</div>'
            f'<h1>{_esc(model.get("summary", "Lane board"))}</h1>{problems_markup}{"".join(details)}'
            f'<script id="board-model" type="application/json">{model_json}</script><script>{script}</script>'
            '</body></html>')


def _publish_model(web, text):
    """Put the new model where the page reads it, the moment it is built. The page is served from web/ (a read-only mount of the
    container) and used to see a new model only when the 5-minute task copied it there, so a report that changed at 2:36 PM was
    still shown as its old BLOCKED at 2:40 PM (Jonathan, 11 Dec 2026). Only when web/ exists: a build into another folder, or
    before the task has made it, publishes nothing. A failed copy is never fatal: the next tick or the task tries again."""
    if not Path(web).is_dir():
        return
    try:
        fd, tmp = tempfile.mkstemp(prefix=".model-", dir=str(web))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        import lane_board_task   # here, not at the top: only a publish needs it
        lane_board_task.publish(Path(web), Path(tmp))
    except OSError:
        pass


HISTORY_KEYS = ("intake_hist",)   # cache keys that are a record of the past, kept across a full tick


def _read_cache(path):
    value = _load_json(path, {})
    return value if isinstance(value, dict) else {}


GITHUB_KEYS = ("intake", "intake_prs", "intake_jlist", "intake_flow", "intake_today", "intake_out", "machines")   # answers GitHub gave


def _no_room(cmd, **kw):
    """Stands in for gh when this turn is skipped: a failed read, so every reader keeps its last good answer and that answer's time."""
    return subprocess.CompletedProcess(cmd, gh_room.SKIP, stdout="", stderr="skipped by gh_room")


_no_room.skipped = True


class _WhenRoom:
    """Stands in for gh on a turn that must leave room. gh_room is asked once, and only when a reader is about to use GitHub
    (or to settle whether its saved answer stands), so a tick with nothing to ask costs nothing."""

    def __init__(self):
        self._skip = None

    @property
    def skipped(self):
        if self._skip is None:
            self._skip = not gh_room.check(need=50)[0]
        return self._skip

    def __call__(self, cmd, **kw):
        return _no_room(cmd, **kw) if self.skipped else subprocess.run(cmd, **kw)


def tick(out_dir=None, full=False, lane=None, now=None, force=False, read_remote=False, remote_runner=None, keep_github=False):
    """read_remote is on only for the real command line (main) or a test that hands in remote_runner: a bare tick() never asks GitHub.
    keep_github (the 5-minute refresh): read everything on this machine again but ask GitHub only as often as each reader's own
    interval says, and not at all while gh_room says to skip."""
    read_remote = read_remote or remote_runner is not None
    if os.environ.get("LANE_BOARD_OFF") == "1":
        return 0
    now_ts = now_epoch(now)
    target = board_dir(out_dir)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target, 0o700)
    lock_path = target / "lock"
    with lock_path.open("a+") as lock:
        os.chmod(lock_path, 0o600)
        try:
            # a rebuild that must see the newest files (lane_board_task.refresh) waits its turn; every other tick gives way
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | (0 if os.environ.get("LANE_BOARD_WAIT") == "1" else fcntl.LOCK_NB))
        except BlockingIOError:
            return 0
        cache_path, model_path, page_path = target / "cache.json", target / "model.json", target / "board.html"
        cache = _read_cache(cache_path)
        if full:
            # --full refetches everything; it must not forget what the board has seen over time (the Deck and dated-work snapshots, the In total's first reading)
            egg = (cache.get("gauges") or {}).get("harmonic_egg") if keep_github else None
            cache = {k: cache[k] for k in HISTORY_KEYS + (GITHUB_KEYS if keep_github else ()) if k in cache}
            if egg:
                cache["gauges"] = {"harmonic_egg": egg}
        gh_full = full and not keep_github
        # only the real command line asks gh_room (a test hands in its own runner); a --full run a person typed is never skipped
        gh_runner = _WhenRoom() if read_remote and remote_runner is None and (keep_github or not full) else None
        if not full and not lane and not force and now_ts - float(cache.get("last_tick", 0)) < TICK_INTERVAL:
            return 0
        problems = []
        local_lanes = collect_lanes(now_ts, cache, full=full, lane=lane, problems=problems)
        here = hd.this_machine()
        remote = (machines.read_remote(now_ts, cache, problems, runner=gh_runner or remote_runner, full=gh_full) if read_remote
                  else machines.no_reading())
        lanes = machines.merge_lanes(local_lanes, remote, here)
        for lane in lanes:
            if "blocker" not in lane:  # another machine's row: its list carries only the shortened line 1
                line = lane.get("report_line1") or ""
                mark_blocked(lane, line)
                if line.endswith("..."):  # cut short: a part we cannot see is not a part that is missing
                    lane.pop("blocker_missing", None)
        gauges = collect_gauges(now_ts, cache, full=full, problems=problems, lanes=lanes, gh_full=gh_full, gh_runner=gh_runner)
        cards, _ = collect_cards(now_ts, lanes, cache, full=full, problems=problems)
        intake_block = intake.collect_intake(now_ts, cache, full, cards, lanes, problems,
                                           deadlines_path=home_dir() / "repos" / "hub" / "deadlines.tsv",
                                           senders_path=home_dir() / "repos" / "hub" / "client-senders.tsv", deck_read=True,
                                           waits_path=target / intake.CARD_WAITS_FILE, gh_full=gh_full, gh_runner=gh_runner)
        old_model = _load_json(model_path, {})
        nxt = _next_data(target / "web" / "next.json")
        summary = lane_summary(lanes, nxt)
        counts = headline_counts(lanes, now_ts, nxt)
        history = record_history(target / "history.tsv", counts, now_ts)
        pressed = pressed_answers()
        needs, needs_writing = sift_needs(collect_needs(lanes), lanes, pressed)
        unexplained = [{"lane": lane.get("name"), "missing": lane["blocker_missing"], "headline": (lane.get("report_line1") or "")[:160]}
                       for lane in lanes if lane.get("blocker_missing")]
        _atomic_write(target / "needs-writing.md", writing_report(needs_writing, unexplained, pressed))
        model = {"schema": SCHEMA, "built_at": now_ts, "checked_at": now_ts,
                 "machine": here, "machines": machines.machine_rows(here, local_lanes, remote, nxt), "summary": summary, "lanes": lanes, "needs": needs, "needs_writing": needs_writing, "blocked_unexplained": unexplained, "pressed": pressed,
                 "gauges": gauges, "cards": cards, "intake": intake_block, "trend": trend_block(history, counts, now_ts), "problems": problems}
        content_hash = _fingerprint({k: v for k, v in model.items() if k not in ("built_at", "checked_at")})
        if cache.get("model_hash") == content_hash and isinstance(old_model, dict):
            model["built_at"] = old_model.get("built_at", now_ts)
        should_write = (cache.get("model_hash") != content_hash or not isinstance(old_model, dict)
                        or not page_path.is_file()
                        or now_ts - float(cache.get("last_write", 0)) >= HTML_INTERVAL)
        model_text = json.dumps(model, ensure_ascii=False, separators=(",", ":"))
        _atomic_write(model_path, model_text)
        if os.environ.get("LANE_BOARD_PUBLISH") != "0":   # refresh publishes by itself, once
            _publish_model(target / "web", model_text)
        if should_write:
            _atomic_write(page_path, render_html(model))
            cache["last_write"] = now_ts
        cache["model_hash"] = content_hash
        cache["last_tick"] = now_ts
        _atomic_write(cache_path, json.dumps(cache, ensure_ascii=False, separators=(",", ":")))
    return 0


def deck_refresh(board_ids=None, now=None):
    now_ts = now_epoch(now)
    ids = list(board_ids) if board_ids else list(hd.DECK_BOARDS)
    cache_path = Path(hd.DECK_CACHE)
    saved = _read_cache(cache_path)
    for board_id in ids:
        entry = saved.get(str(board_id))
        if isinstance(entry, dict):
            entry["t"] = 0
    _atomic_write(cache_path, json.dumps(saved, ensure_ascii=False, separators=(",", ":")))
    successes = 0
    for board_id in ids:
        boards, failures = hd.deck_cards(now_ts, cache=cache_path, reader=hd.deck_read_dues,
                                        board_ids=[board_id])
        successes += int(board_id in boards)
        if failures:
            for line in failures:
                print(line, file=sys.stderr)
    tick(force=True)
    return 0 if successes else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    tick_parser = sub.add_parser("tick")
    tick_parser.add_argument("--full", action="store_true")
    tick_parser.add_argument("--keep-github", action="store_true", help="with --full: keep GitHub's saved answers for their usual time")
    tick_parser.add_argument("--lane")
    tick_parser.add_argument("--out-dir")
    tick_parser.add_argument("--now", type=float)
    deck_parser = sub.add_parser("deck-refresh")
    deck_parser.add_argument("boards", nargs="*", type=int)
    export_parser = sub.add_parser("export-lanes", help="print this machine's lanes as a lane list (the tower publishes it)")
    export_parser.add_argument("--out")
    sub.add_parser("open")
    sub.add_parser("model")
    said = sub.add_parser("answered", help="he answered an item: take it off both boards (run by whoever records his answer)")
    said.add_argument("ask_file", metavar="file", help="the item's file, L/<lane folder>/<file>.md")
    said.add_argument("--words", required=True, help="what he answered, in his words")
    said.add_argument("--doing", required=True, help="what we are doing about it")
    said.add_argument("--ask", help="which question, when the file is listed with more than one")
    said.add_argument("--line", help="the lane's new report line 1, when the one written from the two above will not do")
    said.add_argument("--no-rebuild", action="store_true", help="leave the board files for their next turn")
    args = parser.parse_args(argv)
    if args.command == "tick":
        return tick(args.out_dir, args.full, args.lane, args.now, read_remote=True, keep_github=args.keep_github)
    if args.command == "export-lanes":
        text = machines.export_lanes(collect_lanes(now_epoch(None), {}, full=True), hd.this_machine(), now_epoch(None))
        if args.out:
            _atomic_write(Path(args.out).expanduser(), text)
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "answered":
        try:
            first = record_answer(args.ask_file, args.words, args.doing, args.line, ask=args.ask)
            print(first or "lane_board: recorded; the lane's report line 1 is about something else and was left as it was")
        except (OSError, ValueError) as err:
            print(f"lane_board: {err}", file=sys.stderr)
            return 1
        if args.no_rebuild:
            return 0
        done = subprocess.run([sys.executable, str(Path(__file__).with_name("lane_board_task.py")), "refresh"], timeout=600)
        if done.returncode != 0:
            print("lane_board: recorded, but the board files were not rebuilt", file=sys.stderr)
        return done.returncode
    if args.command == "deck-refresh":
        return deck_refresh(args.boards)
    if args.command == "open":
        page = board_dir() / "board.html"
        try:
            windows_path = subprocess.run(["wslpath", "-w", str(page)], capture_output=True, text=True,
                                          timeout=5, errors="replace").stdout.strip()
        except (OSError, subprocess.SubprocessError):
            windows_path = str(page)
        print(windows_path or str(page))
        print(page.resolve().as_uri())
        return 0
    model = _load_json(board_dir() / "model.json")
    if not isinstance(model, dict):
        print("lane_board: no model yet", file=sys.stderr)
        return 1
    print(json.dumps(model, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

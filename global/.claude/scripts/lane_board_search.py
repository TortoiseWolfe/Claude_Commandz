#!/usr/bin/env python3
"""lane_board_search.py: the list of everything waiting or running, for the lane board's search box; written as search.json beside model.json; no model, only reads.

Use when: Jonathan has to find one piece of incoming work by a word (Jonathan, 11 Dec 2026: "I don't have any search function ... I couldn't search the cards to see if it's in the queue"; RescueDogs and RaisedPaws were only test cases). Every open item is here, not the 40 a column shows.

    lane_board_search.py write [MODEL.json] [WEBDIR]    write search.json (default: the board's own folders)

Each item is {source, title, detail, url, tip}: source names the group the page puts it in, detail is more text to match (a repo, a lane's repo), url is where a click goes, tip is the tooltip.
Sources:
  Co-op Deck     every open card on the co-op boards, not only Jonathan's: number, title, board and link only, never a description
  GitHub issues  open issues of every owner in hub/repos.tsv (vendored upstream repos left out), one search query per owner, read an hour at a time
  Dated work     every open row of hub/deadlines.tsv, however far off
  Hub list       each open line of the hub inbox, its first 160 characters
  Lanes          every lane: name, repo and report line 1, linked to its report when the board serves one
The file stays on this machine in the board's web folder; the page matches in the browser. Tests: tests/test_lane_board_search.py (fake gh, fake Deck reader, made-up files)."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import lane_board_intake as intake  # noqa: E402

INTERVAL = 3600
TEXT_KEPT = 160
PER_QUERY_CAP = 1000          # the search API stops there; older issues are reached with a created: filter
MAX_ROUNDS = 4
VENDOR_PREFIX = "_vendor/"


def home():
    return Path(os.environ.get("HOME") or Path.home())


def state_dir():
    return home() / ".claude" / "state"


def clip(text, limit=TEXT_KEPT):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def item(source, title, detail="", url="", tip=""):
    return {"source": source, "title": clip(title, 200), "detail": clip(detail, 200), "url": url or "", "tip": tip}


# ---------------------------------------------------------------- co-op Deck: every open card

def deck_items(now_ts, cache, full=False, reader=None, template=None, boards=None):
    """All open cards on the co-op boards (number, title, board, link). The last good read is kept when a board fails to read."""
    import hub_digest as hd
    reader = reader or hd.deck_read_dues
    template = intake.deck_template() if template is None else template
    store = cache.setdefault("deck", {})
    out = []
    for board in boards or hd.DECK_BOARDS:
        entry = store.get(str(board)) if isinstance(store.get(str(board)), dict) else {}
        fresh = isinstance(entry.get("checked_at"), (int, float)) and 0 <= now_ts - entry["checked_at"] < INTERVAL
        if full or not fresh or not isinstance(entry.get("cards"), list):
            try:
                res = reader(board, assigned_only=False, include_punch=False)
            except TypeError:
                res = reader(board)
            ids = res[0] if res else None
            meta = res[3] if res and len(res) > 3 and isinstance(res[3], dict) else {}
            if ids is not None:
                cards = [{"id": int(i), "title": meta[i].get("title", "") if isinstance(meta.get(i), dict) else ""} for i in ids]
                entry = {"cards": cards, "checked_at": now_ts}
                store[str(board)] = entry
            elif isinstance(entry.get("cards"), list):
                entry = dict(entry, checked_at=now_ts)
                store[str(board)] = entry
            else:
                continue
        for card in entry["cards"]:
            url = intake.deck_url(template, board, card["id"])
            label = card["title"] or ("card %d" % card["id"])
            out.append(item("Co-op Deck", label, "board %s card %s" % (board, card["id"]), url,
                            intake.make_tip(label, ["Co-op Deck board %s, card %s" % (board, card["id"]),
                                                    "Click to open the card in the Deck" if url else ""])))
    return out


# ---------------------------------------------------------------- GitHub issues of every owner

def owners(repos_tsv):
    """GitHub owners in hub/repos.tsv, upstream copies under _vendor/ left out. Dr. Emily Hill's organizations are read like the rest (reading only)."""
    seen = []
    try:
        lines = Path(repos_tsv).read_text(encoding="utf-8", errors="replace").splitlines()[1:]
    except OSError:
        return seen
    for line in lines:
        cols = line.split("\t")
        if len(cols) < 2 or cols[0].startswith(VENDOR_PREFIX):
            continue
        m = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+)/", cols[1])
        if m and m.group(1) not in seen:
            seen.append(m.group(1))
    return sorted(seen, key=str.lower)


def run_owner_issues(owner, runner=None):
    """Open issues of one owner as [{number, title, repo, labels, created_at, url}] from the search API, newest first, or None. Past 1000 it asks again for older ones."""
    out, before = [], ""
    jq = '.items[] | {number, title, repo: (.repository_url | sub("^.*/repos/"; "")), labels: [.labels[].name], created_at, url: .html_url}'
    for _ in range(MAX_ROUNDS):
        q = "user:%s is:issue is:open archived:false%s" % (owner, (" created:<" + before) if before else "")
        cmd = ["gh", "api", "-X", "GET", "search/issues", "-f", "q=" + q, "-f", "sort=created", "-f", "order=desc", "-f", "per_page=100",
               "--paginate", "--jq", jq]
        try:
            result = (runner or subprocess.run)(cmd, capture_output=True, text=True, timeout=180, errors="replace")
        except (OSError, subprocess.SubprocessError):
            return None if not out else out
        if result.returncode:
            return None if not out else out
        got = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                return None if not out else out
            if isinstance(row, dict) and isinstance(row.get("number"), int):
                got.append(row)
        out.extend(got)
        if len(got) < PER_QUERY_CAP or not got[-1].get("created_at"):
            break
        before = got[-1]["created_at"]
    return out


def issue_items(now_ts, cache, repos_tsv, full=False, runner=None, problems=None):
    store = cache.setdefault("issues", {})
    out = []
    for owner in owners(repos_tsv):
        entry = store.get(owner) if isinstance(store.get(owner), dict) else {}
        fresh = isinstance(entry.get("checked_at"), (int, float)) and 0 <= now_ts - entry["checked_at"] < INTERVAL
        if full or not fresh or not isinstance(entry.get("issues"), list):
            rows = run_owner_issues(owner, runner)
            if rows is not None:
                entry = {"issues": rows, "checked_at": now_ts}
                store[owner] = entry
            elif isinstance(entry.get("issues"), list):
                entry = dict(entry, checked_at=now_ts)
                store[owner] = entry
            else:
                if problems is not None:
                    problems.append("search: %s issues unavailable" % owner)
                continue
        for row in entry["issues"]:
            repo = row.get("repo", "")
            name = repo.split("/", 1)[-1]
            labels = [str(x) for x in row.get("labels", [])][:8]
            title = "%s #%s %s" % (name, row["number"], row.get("title", ""))
            out.append(item("GitHub issues", title, " ".join([repo] + labels), row.get("url", ""),
                            intake.make_tip(str(row.get("title", "")), [repo + " #%s" % row["number"],
                                                                         ("Labels: " + ", ".join(labels)) if labels else "",
                                                                         "Opened " + str(row.get("created_at", ""))[:10] if row.get("created_at") else "",
                                                                         "Click to open the issue on GitHub"])))
    return out


# ---------------------------------------------------------------- dated work, hub list, lanes

def deadline_items(now_ts, deadlines_path):
    import deadlines as dl
    try:
        rows = dl.read_deadlines(deadlines_path)
    except Exception:  # noqa: BLE001 - a missing list only means no dated items
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or r.get("_bad") or str(r.get("state", "open")) != "open":
            continue
        aware = r.get("_due")
        when = intake.due_text(aware) if aware else str(r.get("due", ""))
        rel = intake.due_rel(aware, now_ts) if aware else ""
        owner, step, src = clip(r.get("owner", ""), 40), clip(r.get("next_step", ""), 220), clip(r.get("source", ""), 160)
        url = intake.source_link(src + " " + step)
        out.append(item("Dated work", r.get("name", ""), " ".join([owner, str(r.get("kind", "")), str(r.get("id", ""))]), url,
                        intake.make_tip(str(r.get("name", "")), ["Due " + when + (" (" + rel + ")" if rel else ""),
                                                                  ("Owner: " + owner) if owner else "", ("Next: " + step) if step else "",
                                                                  ("Source: " + src) if src else "", "Id: " + str(r.get("id", "")),
                                                                  "Click to open the source" if url else ""])))
    return out


INBOX_LINE = re.compile(r"^- \[ \] (\d{4}-\d{2}-\d{2})(?: \d{1,2}:\d{2})? \| (.*)$")


def inbox_items(inbox_path):
    out = []
    try:
        text = Path(inbox_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        m = INBOX_LINE.match(line)
        if not m:
            continue
        body = clip(re.sub(r"\s*\|\s*", " · ", m.group(2)), TEXT_KEPT)
        out.append(item("Hub list", body, m.group(1), "", intake.make_tip(body, ["On the hub list since " + m.group(1)])))
    return out


def lane_items(lanes, web=None):
    out = []
    for lane in lanes if isinstance(lanes, list) else []:
        name = str(lane.get("name", ""))
        if not name:
            continue
        served = Path(web) / "files" / name / "report.md" if web else None
        url = "data/files/%s/report.md" % name if served and served.is_file() else ""
        line1 = clip(lane.get("report_line1", ""), TEXT_KEPT)
        out.append(item("Lanes", name, " ".join([str(lane.get("repo", "")), line1]), url,
                        intake.make_tip(name, ["Repo " + str(lane.get("repo", "")), ("Report line 1: " + line1) if line1 else "",
                                               "State: " + str(lane.get("state", "")),
                                               "Click to open the lane's report" if url else ""])))
    return out


# ---------------------------------------------------------------- the file

def collect(now_ts, cache, lanes, web=None, full=False, deadlines_path=None, repos_tsv=None, inbox_path=None,
            reader=None, runner=None, template=None, problems=None):
    base = home() / "repos" / "hub"
    parts = [deck_items(now_ts, cache, full, reader, template),
             issue_items(now_ts, cache, repos_tsv or base / "repos.tsv", full, runner, problems),
             deadline_items(now_ts, deadlines_path or base / "deadlines.tsv"),
             inbox_items(inbox_path or state_dir() / "hub-inbox.md"),
             lane_items(lanes, web)]
    return [x for part in parts for x in part]


def _atomic_write(path, text):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=".search-", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def write(model_path, web, home_path=None, now=None, **kw):
    """Write search.json into web; leave it alone when nothing changed. Returns the number of items."""
    now_ts = time.time() if now is None else now
    model = {}
    try:
        model = json.loads(Path(model_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    cache_path = state_dir() / "lane-board" / "search-cache.json"
    if home_path is not None:
        cache_path = Path(home_path) / ".claude" / "state" / "lane-board" / "search-cache.json"
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        cache = cache if isinstance(cache, dict) else {}
    except (OSError, ValueError):
        cache = {}
    items = collect(now_ts, cache, model.get("lanes", []) if isinstance(model, dict) else [], web=web, **kw)
    text = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    target = Path(web) / "search.json"
    try:
        same = hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(text.encode("utf-8")).digest()
    except OSError:
        same = False
    if not same:
        Path(web).mkdir(parents=True, exist_ok=True)
        _atomic_write(target, text)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _atomic_write(cache_path, json.dumps(cache, ensure_ascii=False, separators=(",", ":")))
        os.chmod(cache_path, 0o600)
    except OSError:
        pass
    return len(items)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] != "write":
        print("usage: lane_board_search.py write [MODEL.json] [WEBDIR]")
        return 2
    board = state_dir() / "lane-board"
    model = Path(argv[1]) if len(argv) > 1 else board / "web" / "model.json"
    web = Path(argv[2]) if len(argv) > 2 else board / "web"
    print("lane_board_search: %d items" % write(model, web))
    return 0


if __name__ == "__main__":
    sys.exit(main())

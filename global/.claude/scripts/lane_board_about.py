#!/usr/bin/env python3
"""lane_board_about.py: what each active lane is for, what it is doing, and every reference in its text turned into a link; no model, only patterns.

    lane_board_about.py write [MODEL.json] [WEBDIR]   write about.json and files/<lane>/ beside the board's model.json (default: the board's web/ folder)

Use when: the lane board page has to say in plain words what a lane is for and doing now, and make every pull request, issue, Gmail id, address
and file path in a report line a link. Jonathan, 9 Dec 2026: "anything that can be a clickable link should be", "the three that are
working are sort of vague, I don't know what any of them are doing".

For each lane that is working, blocked, ready or finished in the last 7 days, about.json holds:
  for      the prompt's title ("# Lane X: ..." or its first line), else "does not say"
  now      the last "Doing:" line of status.md, else the prompt's title, else "does not say"
  started  when the lane began (prompt.md's time, else midnight of the folder's date); the page works out how long it has worked
  hands    the first sentence under a Proof, Deliver, Hand over or Output heading of the prompt, else "does not say"
  line1    report line 1 as segments: [text] or [text, address]
  next     the blocked lane's next action as segments (from next.json, when given)
  report   the address of a read-only copy of report.md; files: the screenshots the report names, copied the same way
Links: a https address; "PR 85", "pull request 85", "issue 134" or "#134" in the lane's own GitHub repo (read from its git origin); a Gmail draft,
message or thread id opens Gmail (a draft id is looked up once an hour with gmail_api.py drafts-list, which prints ids only here); "card N"
opens the Deck card only when ~/.claude/state/lane-board/deck-card-url.txt holds an address with {id} in it ({board} too for "b2/208"), else it stays plain text.
The copied report.md goes through secret_scrubber first and is not copied at all if the scrubber is missing. Set LANE_BOARD_HOME to run
against a made-up home.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DAY = 86400
ACTIVE_DAYS = 7
TEXT_MAX = 150
IMAGE_MAX = 3 * 1024 * 1024
REPORT_MAX = 200 * 1024
GMAIL = "https://mail.google.com/mail/u/0/"
DRAFT_TTL = 3600
DRAFT_RETRY = 600
TOKEN = re.compile(
    r"(?P<url>https://[^\s<>\"')\]]+)"
    r"|(?P<path>/(?:home/[A-Za-z0-9._-]+|tmp)/[^\s<>\"')\]`|]+?\.(?:png|jpe?g|gif|webp))"
    r"|(?P<draft>\br\d{15,}\b)"
    r"|(?P<gmail>\b1[0-9a-f]{15}\b)"
    r"|(?P<ref>(?<![\w/])(?:(?:PR|pull request|issue)s?\s*#?|#)(?P<num>\d{1,6})\b)"
    r"|(?P<card>\b[Cc]ard\s+(?P<cnum>\d{1,6})\b|(?<![\w/])b(?P<board>\d{1,3})/(?P<bnum>\d{1,6})\b)",
    re.I)
PROMPT_HEAD = re.compile(r"^#{1,4}\s*(?:proof|deliver\w*|hand\s?-?over|output|what you hand)\b", re.I)


def home():
    return Path(os.environ.get("LANE_BOARD_HOME") or Path.home())


def state():
    return home() / ".claude" / "state"


def cut(text, limit=TEXT_MAX):
    text = re.sub(r"\s+", " ", text or "").strip(" -*_`>#")
    return (text[:limit - 1] + "…") if len(text) > limit else text


def read(path, limit=65536):
    try:
        with open(path, "rb") as fh:
            return fh.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


# ---- pieces read from a lane's own files ----

def purpose(prompt_text):
    for line in prompt_text.splitlines():
        line = line.strip()
        if not line or line.startswith(("<!--", "```")):
            continue
        line = re.sub(r"^#+\s*", "", line)
        line = re.sub(r"^Lane\s+[\w.-]+\s*[:—-]\s*", "", line, flags=re.I)
        return cut(line)
    return ""


def doing(status_text):
    found = ""
    for line in status_text.splitlines():
        m = re.match(r"^[\s>*_-]*\**\s*Doing\s*\**\s*:\s*\**\s*(.+)", line, re.I)
        if m:
            found = m.group(1)
    return cut(found)


def hands(prompt_text):
    lines = prompt_text.splitlines()
    for i, line in enumerate(lines):
        if PROMPT_HEAD.match(line.strip()):
            for nxt in lines[i + 1:]:
                if nxt.strip() and not nxt.lstrip().startswith("#"):
                    return cut(re.split(r"(?<=[.;])\s", nxt.strip(), 1)[0])
                if nxt.lstrip().startswith("#"):
                    break
    return ""


def started_at(folder, name_date):
    prompt = Path(folder) / "prompt.md" if folder else None
    try:
        if prompt and prompt.is_file():
            return prompt.stat().st_mtime
    except OSError:
        pass
    try:
        return time.mktime(time.strptime(name_date, "%Y-%m-%d"))
    except (ValueError, TypeError):
        return None


# ---- links ----

def owner_repo(folder, runner=None):
    """owner/repo of a lane's git origin, github.com only; empty when unknown."""
    if not folder or not Path(folder).is_dir():
        return ""
    run = runner or (lambda argv: subprocess.run(argv, capture_output=True, text=True, timeout=5, errors="replace"))
    try:
        r = run(["git", "-C", str(folder), "config", "--get", "remote.origin.url"])
        url = (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return "%s/%s" % (m.group(1), m.group(2)) if m else ""


def deck_template():
    text = read(state() / "lane-board" / "deck-card-url.txt", 400).strip()
    return text if text.startswith("https://") and "{id}" in text else ""


def linkify(text, repo="", drafts=None, deck="", files=None):
    """Segments for text: a list of [plain] or [words, address]. files maps an absolute path to the address of its served copy."""
    segs, pos = [], 0
    drafts = drafts or {}
    files = files or {}

    def add(plain, href=None):
        if not plain:
            return
        segs.append([plain, href] if href else [plain])

    for m in TOKEN.finditer(text or ""):
        add(text[pos:m.start()])
        word = m.group(0)
        pos = m.end()
        if m.group("url"):
            url = word.rstrip(".,;:")
            pos -= len(word) - len(url)
            add(url, url)
        elif m.group("path"):
            add(word, files.get(word))
        elif m.group("draft"):
            thread = drafts.get(word)
            add(word, GMAIL + ("#all/" + thread if thread else "#drafts"))
        elif m.group("gmail"):
            add(word, GMAIL + "#all/" + word)
        elif m.group("ref"):
            kind = "pull" if re.match(r"(?:PR|pull)", word, re.I) else "issues"
            add(word, "https://github.com/%s/%s/%s" % (repo, kind, m.group("num")) if repo else None)
        elif m.group("card"):
            # "b2/208" names its board; a bare "card 208" does not, so it links only when the address has no {board}.
            card, board = m.group("cnum") or m.group("bnum"), m.group("board")
            href = None
            if deck and (board or "{board}" not in deck):
                href = deck.replace("{board}", board or "").replace("{id}", card)
            add(word, href)
    add(text[pos:] if text else "")
    return segs


def draft_ids(texts):
    found = set()
    for t in texts:
        found.update(m.group(0) for m in re.finditer(r"\br\d{15,}\b", t or ""))
    return found


def load_drafts(wanted, now, runner=None):
    """{draft id: thread id}, from a cache refreshed with gmail_api.py drafts-list at most hourly. Only ids are kept."""
    path = state() / "lane-board" / "gmail-drafts.json"
    cache = {}
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    drafts = cache.get("drafts") if isinstance(cache.get("drafts"), dict) else {}
    age = now - float(cache.get("read_at") or 0)
    missing = [d for d in wanted if d not in drafts]
    if not wanted or (not missing and age < DRAFT_TTL) or (missing and age < DRAFT_RETRY):
        return drafts
    api = HERE / "gmail_api.py"
    run = runner or (lambda argv: subprocess.run(argv, capture_output=True, text=True, timeout=60, errors="replace"))
    fresh = dict(drafts)
    try:
        r = run([sys.executable, "-I", str(api), "drafts-list", "", "--limit", "200"])
        if r.returncode == 0:
            for line in (r.stdout or "").splitlines():
                p = line.split("\t")
                if len(p) >= 2 and re.fullmatch(r"r\d{15,}", p[0]) and re.fullmatch(r"[0-9a-f]{12,20}", p[1]):
                    fresh[p[0]] = p[1]
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"read_at": now, "drafts": fresh}), encoding="utf-8")
    except OSError:
        pass
    return fresh


# ---- the copies served read-only ----

def scrubber():
    try:
        sys.path.insert(0, str(HERE))
        import secret_scrubber
        return secret_scrubber.scrub_text
    except Exception:  # noqa: BLE001 - no scrubber, no copy
        return None
    finally:
        if sys.path and sys.path[0] == str(HERE):
            sys.path.pop(0)


IMAGE_MAGIC = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
}


def allowed_roots(folder):
    # the lane's own folder and the per-user scratch folder only; not the whole state folder
    roots = [Path("/tmp/claude-%d" % os.getuid())]
    if folder:
        roots.append(Path(folder))
    return [r.resolve() for r in roots if r]


def copy_image(src, dest_dir, roots):
    """Copy one image a report names. Never follows a symlink (the path, and every folder on it, must be what it says),
    only takes a file whose own extension and first bytes say it is an image, and names the copy from that extension."""
    try:
        path = Path(os.path.abspath(src))
        ext = path.suffix.lower()
        if ext not in IMAGE_MAGIC or os.path.realpath(path) != str(path):
            return ""
        if not any(path == r or r in path.parents for r in roots):
            return ""
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > IMAGE_MAX:
                return ""
            data = fh.read(IMAGE_MAX + 1)
        if len(data) > IMAGE_MAX or not any(data.startswith(m) for m in IMAGE_MAGIC[ext]):
            return ""
        if ext == ".webp" and data[8:12] != b"WEBP":
            return ""
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / (re.sub(r"[^\w-]", "_", path.stem) + ext)
        target.write_bytes(data)
        os.chmod(target, 0o644)
        return target.name
    except OSError:
        return ""


def index_rows(root):
    rows = {}
    for line in read(Path(root) / ".claude" / "state" / "lanes" / "index.tsv", 4 * 1024 * 1024).splitlines():
        p = line.split("\t")
        if len(p) > 6 and p[1]:
            rows[p[1]] = p
    return rows


def lane_folder(row):
    for col in (6, 5):
        if len(row) > col and row[col] not in ("", "-"):
            return str(Path(row[col]).parent)
    return ""


def wanted_lane(lane, now):
    if lane.get("group") in ("working", "waiting", "failed"):
        return True
    t = lane.get("report_time")
    return bool(t) and now - t <= ACTIVE_DAYS * DAY


def build(model, web, root=None, nextinfo=None, now=None, git=None, mail=None):
    root = Path(root) if root else home()
    now = now or time.time()
    web = Path(web)
    nextinfo = nextinfo or {}
    rows = index_rows(root)
    lanes = [l for l in model.get("lanes", []) if l.get("name") and wanted_lane(l, now)]
    drafts = load_drafts(draft_ids([l.get("report_line1") for l in lanes] + [nextinfo.get(l["name"], {}).get("next") for l in lanes]), now, mail)
    deck = deck_template()
    scrub = scrubber()
    files_root = web / "files"
    out, keep = {}, set()
    for lane in lanes:
        name = lane["name"]
        row = rows.get(name, [])
        folder = lane_folder(row)
        prompt_text = read(Path(folder) / "prompt.md") if folder else ""
        title = purpose(prompt_text)
        repo = owner_repo(row[2] if len(row) > 2 else "", git)
        served, pics = {}, []
        report_url = ""
        report_text = read(Path(folder) / "report.md", REPORT_MAX) if folder else ""
        if report_text and scrub:
            dest = files_root / name
            dest.mkdir(parents=True, exist_ok=True)
            masked, _count = scrub(report_text, 2)
            tmp = dest / ".report.md.tmp"
            tmp.write_text(masked, encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, dest / "report.md")
            report_url = "data/files/%s/report.md" % name
            keep.add(name)
            for m in TOKEN.finditer(masked):
                src = m.group("path")
                if src and src not in served and len(served) < 8:
                    got = copy_image(src, dest, allowed_roots(folder))
                    if got:
                        served[src] = "data/files/%s/%s" % (name, got)
                        pics.append({"name": got, "url": served[src]})
        info = nextinfo.get(name) or {}
        entry = {
            "for": title or "does not say",
            "now": doing(read(Path(folder) / "status.md")) if folder else "",
            "started": started_at(folder, row[0] if row else ""),
            "hands": hands(prompt_text) or "does not say",
            "repo_full": repo,
            "line1": linkify(lane.get("report_line1") or "", repo, drafts, deck, served),
            "report": report_url,
            "files": pics,
        }
        entry["now"] = entry["now"] or title or "does not say"
        if info.get("next"):
            entry["next"] = linkify(info["next"], repo, drafts, deck, served)
        out[name] = entry
    if files_root.is_dir():
        for child in files_root.iterdir():
            if child.is_dir() and child.name not in keep:
                shutil.rmtree(child, ignore_errors=True)
    return out


def write(model_path=None, web=None, root=None, nextinfo=None):
    root = Path(root) if root else home()
    web = Path(web) if web else root / ".claude" / "state" / "lane-board" / "web"
    model_path = Path(model_path) if model_path else root / ".claude" / "state" / "lane-board" / "model.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if nextinfo is None:
        try:
            nextinfo = json.loads((web / "next.json").read_text(encoding="utf-8")).get("lanes", {})
        except (OSError, ValueError):
            nextinfo = {}
    data = build(model, web, root, nextinfo)
    web.mkdir(parents=True, exist_ok=True)
    tmp = web / ".about.json.tmp"
    tmp.write_text(json.dumps({"built_at": time.time(), "lanes": data}, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, web / "about.json")
    return len(data)


def main(argv):
    if argv and argv[0] == "write":
        n = write(argv[1] if len(argv) > 1 else None, argv[2] if len(argv) > 2 else None)
        print("lane_board_about: %d lanes" % n)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

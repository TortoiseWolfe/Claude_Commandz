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
  report   the address of a read-only copy of report.md; files: the files the report names (pictures, PDFs, HTML pages, text), copied the same way
  links    every address and file the report names, anywhere in it, de-duplicated and labelled: [{kind, label, url}], kind one of
           draft, mail, pr, issue, card, file, page; a file's label is its name, a page's is its host and path (the page draws them as chips,
           a step for Jonathan first). Jonathan, 10 Dec 2026: "any clickable links should be on the cards in the UI, that's the whole point".
Links: a https address; "PR 85", "pull request 85", "issue 134" or "#134" in the lane's own GitHub repo (read from its git origin); a Gmail draft,
message or thread id opens Gmail (a draft id is looked up once an hour with gmail_api.py drafts-list, which prints ids only here); "card N"
opens the Deck card only when ~/.claude/state/lane-board/deck-card-url.txt holds an address with {id} in it ({board} too for "b2/208"), else it stays plain text.
Files are copied, never served from where they live: only from the lanes' folders, the lane's repo and its worktrees and the per-user scratch
folder, never through a symlink, never a dotfile folder such as .git or a .env file, by extension (png, jpg, gif, webp, pdf, html, md, txt, log,
json, csv) with the first bytes checked (a text file goes through secret_scrubber, and is not copied at all if the scrubber is missing).
Nothing on the no-AI path list is copied (the wall's own reader, root copy first; a list that cannot be read or a reader that cannot be loaded copies nothing).
The copied report.md goes through secret_scrubber first and is not copied at all if the scrubber is missing. Set LANE_BOARD_HOME to run
against a made-up home.
Nothing is copied (issue 550) when the source, or what it resolves to, is on the no-AI list (read with the wall's own reader); when the lane
that names it, or the lane folder or repository it lives in, is a co-op or client one (blocked_lanes.is_client, and anything under
~/repos/CD); when it is a scratch file outside the naming lane's own session folder; or when the list or a lane's kind cannot be read. Copies made earlier are neither updated nor removed for such a lane.
A listed lane file is not read for the cards either.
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
PDF_MAX = 40 * 1024 * 1024
TEXT_FILE_MAX = 1024 * 1024
SERVED_MAX = 12
REPORT_MAX = 200 * 1024
GMAIL = "https://mail.google.com/mail/u/0/"
DRAFT_TTL = 3600
DRAFT_RETRY = 600
TOKEN = re.compile(
    r"(?P<url>https://[^\s<>\"')\]`]+)"
    r"|(?P<path>(?:~|/(?:home/[A-Za-z0-9._-]+|tmp))/[^\s<>\"')\]`|]+?\.(?:png|jpe?g|gif|webp|pdf|html?|md|txt|log|json|csv)(?![\w-]|\.\w))"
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

WHY_HEAD = re.compile(r"^#{1,4}\s*(?:why|what this is for|purpose)\b", re.I)


def _paragraph(lines, i):
    """The paragraph that starts on line i. Prompts are written in short lines, so a sentence goes on over the next ones: a card that
    showed only the first line stopped in the middle of it. It ends at a blank line, a heading, a list item, a comment or a code block."""
    out = [lines[i].strip()]
    for nxt in lines[i + 1:]:
        s = nxt.strip()
        if not s or s.startswith(("#", "<!--", "```", "- ", "* ", "|", ">")) or re.match(r"\d+[.)]\s", s):
            break
        out.append(s)
    return " ".join(out)


def _why(prompt_text):
    """The first paragraph of a prompt's Why section, '' when it has none."""
    lines = prompt_text.splitlines()
    for i, line in enumerate(lines):
        if WHY_HEAD.match(line.strip()):
            for j, nxt in enumerate(lines[i + 1:], i + 1):
                if nxt.lstrip().startswith("#"):
                    break
                if nxt.strip() and not nxt.strip().startswith(("<!--", "```")):
                    return cut(_paragraph(lines, j))
    return ""


# "Read /home/... first: it binds you." is how a lane is told its rules, not what it is for
TOLD = re.compile(r"^read\s+(?:the\s+)?[`\"']?(?:~|/|L/)\S+", re.I)


def purpose(prompt_text):
    """What the lane is for: its Why section, else its title. A title "Lane NAME: what" drops the prefix, but only at a
    colon or a dash with a space on both sides, so a name such as he-board-2 is never cut at its own hyphen (issue 133)."""
    why = _why(prompt_text)
    if why:
        return why
    lines = prompt_text.splitlines()
    told, skip = "", -1
    for i, line in enumerate(lines):
        line = line.strip()
        if i < skip or not line or line.startswith(("<!--", "```")):
            continue
        if told and re.match(r"^#+\s*\S+$", line):
            continue   # "## Task" over the words that say it
        if not line.startswith("#"):
            if TOLD.match(line):   # the rest of its paragraph goes with it; kept for a prompt that says nothing else
                whole = _paragraph(lines, i)
                more = re.split(r"(?<=[.!])\s+", whole, maxsplit=1)[1:]
                if more and not TOLD.match(more[0]):
                    return cut(more[0])
                told = told or cut(whole)
                skip = i + 1
                while skip < len(lines) and lines[skip].strip() and not lines[skip].lstrip().startswith(("#", "- ", "* ")):
                    skip += 1
                continue
            line = _paragraph(lines, i)   # a heading is one line; plain words may go on
        line = re.sub(r"^#+\s*", "", line)
        line = re.sub(r"^Lane\s+[\w.-]+(?::\s+|\s+[—-]\s+)", "", line, flags=re.I)
        return cut(line)
    return told


def doing(status_text):
    found = ""
    for line in status_text.splitlines():
        m = re.match(r"^[\s>*_-]*\**\s*Doing\s*\**\s*:\s*\**\s*(.+)", line, re.I)
        if m:
            found = m.group(1)
    return cut(found)


def older_than_report(folder):
    """A status.md written before the report is no longer what the lane is doing: its report's line 1 is newer."""
    try:
        return (Path(folder) / "status.md").stat().st_mtime < (Path(folder) / "report.md").stat().st_mtime
    except OSError:
        return False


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
            url = word.rstrip(".,;:*")
            pos -= len(word) - len(url)
            add(url, url)
        elif m.group("path"):
            # a file we serve reads as its own name (the link text is "deck.pdf", not the whole path); any other path stays as written
            href = files.get(word)
            add(os.path.basename(word) if href else word, href)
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


# ---- what may never be copied (issue 550) ----

def client_marker():
    """blocked_lanes.is_client, the fleet's one mark for a co-op or client lane; None when it cannot be loaded."""
    try:
        sys.path.insert(0, str(HERE))
        import blocked_lanes
        return blocked_lanes.is_client
    except Exception:  # noqa: BLE001 - no marker, no copy
        return None
    finally:
        if sys.path and sys.path[0] == str(HERE):
            sys.path.pop(0)


class Gate:
    """Says whether a file may be copied for the board. Every doubt is a no."""

    def __init__(self, root):
        self.base = Path(os.path.realpath(root))
        self.paths = no_ai_list()
        self.marker = client_marker()
        self.folders = {}   # lane folder -> (lane name, repo), from every row of the lane index
        self.sessions = {}  # lane name -> its session id, the last row winning
        for line in read(Path(root) / ".claude" / "state" / "lanes" / "index.tsv", 4 * 1024 * 1024).splitlines():
            p = line.split("\t")
            folder = lane_folder(p) if len(p) > 6 and p[1] else ""
            if folder:
                self.folders[os.path.realpath(folder)] = (p[1], p[2])
                self.sessions[p[1]] = p[7] if len(p) > 7 and len(p[7]) >= 8 else ""

    def listed(self, path):
        """True when path is on the no-AI list, or the list is there but cannot be read."""
        if self.paths is None:
            return True
        return self.paths.status == "bad" or bool(self.paths.match(str(path)))

    def _repo_is_client(self, repo):
        """Any folder of this path below ~/repos is a co-op or client checkout or worktree."""
        repos = self.base / "repos"
        path = Path(os.path.realpath(repo))
        if repos not in path.parents:
            return self.marker("", path.name.split("--")[0])
        parts = path.relative_to(repos).parts
        return parts[0] == "CD" or any((part == "CD" or self.marker("", part.split("--")[0])) for part in parts)

    def lane_may_copy(self, name, repo):
        """True only for a lane known to be neither co-op nor client."""
        if self.marker is None or not name or repo in ("", "-", None):
            return False
        return not (self.marker(name, os.path.basename(repo.rstrip("/")).split("--")[0]) or self._repo_is_client(repo))

    def may_copy(self, path, name, repo):
        """path as lane NAME (in REPO) asks for it; path may be a symlink, the list is asked about both ends."""
        if self.paths is None or self.paths.status != "ok" or self.listed(path) or not self.lane_may_copy(name, repo):
            return False
        real = Path(os.path.realpath(path))
        lanes = self.base / ".claude" / "state" / "lanes"
        if lanes in real.parents:   # another lane's folder: that lane's kind counts too
            owner = self.folders.get(str(lanes / real.relative_to(lanes).parts[0]))
            return bool(owner) and self.lane_may_copy(*owner)
        if self.base / "repos" in real.parents:
            return not self._repo_is_client(real.parent)
        if Path(os.path.realpath(repo)) in real.parents:
            return True
        # anywhere else is the shared scratch folder, where a path does not say whose it is: only this lane's own session folder
        session = self.sessions.get(name, "")
        return bool(session) and session in real.parts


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


def load_wall():
    """The no-AI wall's own module (the list reader), from the OS-locked folder first, then the wall folder beside this script's
    folder (~/.claude/no-ai-wall live, global/.claude/no-ai-wall in the repo). None when it cannot be loaded."""
    import importlib.util
    for folder in (Path("/usr/local/lib/afa-wall"), HERE.parent / "no-ai-wall"):
        src = folder / "no_ai_wall.py"
        try:
            if not src.is_file():
                continue
            spec = importlib.util.spec_from_file_location("lane_board_no_ai_wall", str(src))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if callable(getattr(mod, "load_paths", None)):
                return mod
        except Exception:  # noqa: BLE001 - no reader, no copy
            continue
    return None


def no_ai_list():
    """The no-AI path list as the wall reads it (root copy first), or None when the wall's reader cannot be loaded or run."""
    wall = load_wall()
    if wall is None:
        return None
    try:
        return wall.load_paths()
    except Exception:  # noqa: BLE001
        return None


def on_no_ai_list(path):
    """True when path is, or sits under, a listed entry, and also when that cannot be told: a missing or unreadable list counts (fail closed)."""
    try:
        lst = no_ai_list()
        if lst is None or lst.status != "ok":
            return True
        return lst.match(str(path)) is not None
    except Exception:  # noqa: BLE001
        return True


IMAGE_MAGIC = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".pdf": (b"%PDF-",),
}
TEXT_EXTS = (".md", ".txt", ".log", ".json", ".csv", ".html", ".htm")
NEVER_PARTS = {".git", ".ssh", ".gnupg", ".aws", ".config", ".kube", "node_modules"}


def allowed_roots(folder, root=None, repo=""):
    """Where a served file may come from: the lanes' own folders, the lane's repo and its worktrees, the per-user scratch folder.
    Never the home folder, the rest of the state folder, or any other repo."""
    base = Path(root) if root else home()
    roots = [Path("/tmp/claude-%d" % os.getuid()), base / ".claude" / "state" / "lanes"]
    if folder:
        roots.append(Path(folder))
    if repo and repo not in ("", "-"):
        repo_path = Path(repo)
        roots.append(repo_path)
        name = repo_path.name.split("--")[0]
        if name:
            roots.append(base / "repos" / name)
            wt = base / "repos" / ".worktrees"
            if wt.is_dir():
                roots.extend(c for c in wt.iterdir() if c.is_dir() and (c.name == name or c.name.startswith(name + "--")))
    return [r.resolve() for r in roots if r]


def copy_file(src, dest_dir, roots, scrub=None, taken=None, allow=None):
    """Copy one file a report names so the board can serve it. Nothing is copied unless allow(path) says yes (see Gate). Never follows a symlink (the path, and every folder on it, must be
    what it says), only takes a regular file whose extension is on the list and whose first bytes agree (pictures and PDFs by their
    signature, text by having no NUL byte and going through the secret scrubber), and names the copy from its own name.
    Returns the name of the copy, or ''."""
    try:
        if src.startswith("~/"):
            src = str(home() / src[2:])
        path = Path(os.path.abspath(src))
        if allow is None or not allow(path):
            return ""
        ext = path.suffix.lower()
        if (ext not in IMAGE_MAGIC and ext not in TEXT_EXTS) or os.path.realpath(path) != str(path):
            return ""
        if any(part in NEVER_PARTS or part.startswith(".env") for part in path.parts):
            return ""
        if not any(path == r or r in path.parents for r in roots):
            return ""
        if on_no_ai_list(path):  # a copy would leave the wall's path rules behind (issue 550)
            return ""
        limit = PDF_MAX if ext == ".pdf" else IMAGE_MAX if ext in IMAGE_MAGIC else TEXT_FILE_MAX
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                return ""
            data = fh.read(limit + 1)
        if len(data) > limit:
            return ""
        if ext in IMAGE_MAGIC:
            if not any(data.startswith(m) for m in IMAGE_MAGIC[ext]):
                return ""
            if ext == ".webp" and data[8:12] != b"WEBP":
                return ""
        else:
            if b"\0" in data or scrub is None:
                return ""
            data = scrub(data.decode("utf-8", errors="replace"), 2)[0].encode("utf-8")
        stem = re.sub(r"[^\w-]", "_", path.stem)
        name = stem + ext
        n = 2
        while taken is not None and taken.get(name, str(path)) != str(path):
            name = "%s-%d%s" % (stem, n, ext)
            n += 1
        if taken is not None:
            taken[name] = str(path)
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / name
        try:
            if target.is_file() and target.stat().st_size == len(data) and target.read_bytes() == data:
                return name
        except OSError:
            pass
        tmp = dest_dir / ("." + name + ".tmp")
        tmp.write_bytes(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
        return name
    except OSError:
        return ""


LINK_MAX = 24


def link_label(kind, word, href):
    if kind == "url":
        m = re.match(r"https://github\.com/[^/]+/[^/]+/(pull|issues)/(\d+)", href)
        if m:
            return ("pr" if m.group(1) == "pull" else "issue"), ("PR " if m.group(1) == "pull" else "issue ") + m.group(2)
        if href.startswith(GMAIL):
            return "mail", "Gmail"
        rest = re.sub(r"^https://(www\.)?", "", href).split("?")[0].split("#")[0].rstrip("/")
        return "page", (rest if len(rest) <= 44 else rest[:43] + "…")
    return kind, word


def collect_links(texts, repo="", drafts=None, deck="", files=None):
    """Every link the lane's work needs, from all the texts given in order: [{kind, label, url}], de-duplicated by address.
    kinds: draft, mail, pr, issue, card, file, page. Plain words with no address are not links."""
    out, seen = [], set()
    drafts = drafts or {}
    files = files or {}
    for text in texts:
        for m in TOKEN.finditer(text or ""):
            word = m.group(0)
            href, kind = None, None
            if m.group("url"):
                word = word.rstrip(".,;:*")
                href, kind = word, "url"
            elif m.group("path"):
                href, kind, word = files.get(word), "file", os.path.basename(word)
            elif m.group("draft"):
                thread = drafts.get(word)
                href, kind, word = GMAIL + ("#all/" + thread if thread else "#drafts"), "draft", "draft " + word[:8] + "…"
            elif m.group("gmail"):
                href, kind, word = GMAIL + "#all/" + word, "mail", "Gmail message"
            elif m.group("ref") and repo:
                href = "https://github.com/%s/%s/%s" % (repo, "pull" if re.match(r"(?:PR|pull)", word, re.I) else "issues", m.group("num"))
                kind = "url"
            elif m.group("card"):
                card, board = m.group("cnum") or m.group("bnum"), m.group("board")
                if deck and (board or "{board}" not in deck):
                    href, kind, word = deck.replace("{board}", board or "").replace("{id}", card), "card", "Deck card " + card
            if not href or href in seen:
                continue
            seen.add(href)
            if kind == "url":
                kind, word = link_label("url", word, href)
            out.append({"kind": kind, "label": word, "url": href})
            if len(out) >= LINK_MAX:
                return out
    return out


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
    scrub = scrubber()
    gate = Gate(root)
    # a report's text, read once: its drafts are looked up with the rest, its files and links come from all of it
    reports = {}
    for lane in lanes:
        folder = lane_folder(rows.get(lane["name"], []))
        report = Path(folder) / "report.md" if folder else None
        text = read(report, REPORT_MAX) if report and not gate.listed(report) else ""
        reports[lane["name"]] = scrub(text, 2)[0] if (text and scrub) else ""
    drafts = load_drafts(draft_ids([l.get("report_line1") for l in lanes] + [nextinfo.get(l["name"], {}).get("next") for l in lanes]
                                   + list(reports.values())), now, mail)
    deck = deck_template()
    files_root = web / "files"
    out, keep = {}, set()
    for lane in lanes:
        name = lane["name"]
        row = rows.get(name, [])
        folder = lane_folder(row)
        prompt_text = read(Path(folder) / "prompt.md") if folder and not gate.listed(Path(folder) / "prompt.md") else ""
        title = purpose(prompt_text)
        repo = owner_repo(row[2] if len(row) > 2 else "", git)
        served, pics, taken = {}, [], {}
        report_url = ""
        masked = reports.get(name, "")
        info = nextinfo.get(name) or {}
        texts = [lane.get("report_line1") or "", info.get("next") or "", masked]
        lane_repo = row[2] if len(row) > 2 else ""
        refused = []

        def allow(path, name=name, lane_repo=lane_repo):
            ok = gate.may_copy(path, name, lane_repo)
            if not ok:
                refused.append(path)
            return ok

        if folder and not allow(Path(folder) / "report.md"):
            keep.add(name)   # copy nothing, and leave what an earlier run copied as it is: removing it is a person's call
        elif masked:
            dest = files_root / name
            dest.mkdir(parents=True, exist_ok=True)
            tmp = dest / ".report.md.tmp"
            tmp.write_text(masked, encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, dest / "report.md")
            report_url = "data/files/%s/report.md" % name
            keep.add(name)
            taken["report.md"] = str(folder) + "/report.md"
            roots = allowed_roots(folder, root, row[2] if len(row) > 2 else "")
            for text in texts:
                for m in TOKEN.finditer(text):
                    src = m.group("path")
                    if src and src not in served and len(served) < SERVED_MAX:
                        got = copy_file(src, dest, roots, scrub, taken, allow)
                        if got:
                            served[src] = "data/files/%s/%s" % (name, got)
                            pics.append({"name": got, "url": served[src]})
            # a copy of a file the report no longer names is removed
            wanted_names = {"report.md"} | {p["name"] for p in pics}
            for child in dest.iterdir():
                if child.is_file() and child.name not in wanted_names and not refused:
                    try:
                        child.unlink()
                    except OSError:
                        pass
        entry = {
            "for": title or "does not say",
            "now": doing(read(Path(folder) / "status.md")) if folder and not gate.listed(Path(folder) / "status.md") and not older_than_report(folder) else "",
            "started": started_at(folder, row[0] if row else ""),
            "hands": hands(prompt_text) or "does not say",
            "repo_full": repo,
            "line1": linkify(lane.get("report_line1") or "", repo, drafts, deck, served),
            "report": report_url,
            "files": pics,
            "links": collect_links(texts, repo, drafts, deck, served),
        }
        entry["now"] = entry["now"] or cut(lane.get("report_line1") or "") or title or "does not say"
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

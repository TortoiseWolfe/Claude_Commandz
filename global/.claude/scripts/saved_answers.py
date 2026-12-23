#!/usr/bin/env python3
"""Search everything the owner has already answered, before a question is put to them. No model.

Use when: a session is about to ask the owner something, or wants to know whether it was answered before (question-search-guard.py runs it by itself).
Usage: saved_answers.py "the question" [--json] [--no-record]

Searched: the owner's saved goal and answer files (~/.claude/state/lanes/jonathan-*.md), the prompts they typed (~/.claude/history.jsonl),
lane hand-offs, board comments written by the board's owner or a listed author, call transcripts from the folders the config allows, and the
graphify index. A transcript folder that is not
on the allow list is never opened, and is named as "not searched". A file on the no-AI list is never opened. Matches are printed newest
first, each with file, line and date, secrets masked. A search is recorded in ~/.claude/state/question-search/asked.jsonl.

Config (private, optional): ~/repos/hub/rules/question-search.json or SAVED_ANSWERS_CONFIG:
  {"board_repo": "owner/name", "board_authors": ["login"], "graph_roots": {"first folder in the index": "~/real/folder"},
   "transcripts_allow": ["folder"], "synonyms": {"small link": "preview link"}, "extra_files": ["~/path.md"]}
With no config: no board, no transcripts. With a no-AI list on the machine, a graph entry is shown only when "graph_roots" leads to its real
file and that file is off the list.

Exit 0 whether or not anything matched; 1 if the search itself failed.
"""
import argparse
import datetime
import glob
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time

BOARD_MAX_AGE = 600
BOARD_TIMEOUT = 8
TYPED_WINDOW = 6 * 3600
LEDGER_KEEP = 14 * 86400
CORPUS_FLOOR = 5000

HIS = ("answer file", "typed")
NUMBERS = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                   "eighteen nineteen twenty".split(), map(str, range(21))))
NUMBERS.update({"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "ninety": "90"})
STOP = set("""a about after again all already also am an and any are as at back be been before being both but by can could did do does
doing done for from get got had has have he her here him his how i if in into is it its just let me more my new no not now of off on one
or our out over own please put same shall she should so some still such than that the their them then there these they thing this those
through to today tomorrow too under until up us use very was we were what when where whether which while who why will with without would
yes yet you your jonathan question answer answered ask asked say said says tell told want wants need needs keep call pick go going
monday tuesday wednesday thursday friday saturday sunday s t re ve ll d m""".split())
# typed by a hub or a machine into a session, so not the owner's words
NOT_TYPED = re.compile(r"^\s*(Hub(:|,| order)|HUB\b|From the hub|New [Jj]ob from the h|New words from |Your task is in|"
                       r"Read (~|/home/[^/\s]+)/\.claude/state|/[A-Za-z]|<)")
PASTE_MARK = re.compile(r"\[(Pasted text|Image) #\d+[^\]]*\]")
QUESTION_LINE = re.compile(r"\bQuestion\s*\d*\s*:|\bQUESTION\b")


def home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def state_dir():
    return os.environ.get("QUESTION_SEARCH_STATE") or home(".claude", "state", "question-search")


def short(path):
    h = os.path.expanduser("~")
    return "~" + path[len(h):] if path.startswith(h + os.sep) else path


def load_config():
    path = os.environ.get("SAVED_ANSWERS_CONFIG") or home("repos", "hub", "rules", "question-search.json")
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except FileNotFoundError:
        return {}


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Wall:
    """The no-AI list: a listed file is never opened. A list that is there but cannot be checked closes everything but the owner's own words."""

    def __init__(self):
        self.paths, self.broken = None, False
        for folder in ("/usr/local/lib/afa-wall", home(".claude", "no-ai-wall")):
            path = os.path.join(folder, "no_ai_wall.py")
            if os.path.isfile(path):
                try:
                    self.paths = _load_module("saved_answers_wall", path).load_paths()
                except Exception:
                    self.broken = True
                return
        self.broken = os.path.lexists(home(".config", "afa", "no-ai-paths.txt"))

    @property
    def listed(self):
        """True when this machine has a list, readable or not."""
        return self.broken or bool(self.paths is not None and self.paths.on)

    def closed(self, path):
        if self.broken:
            return True
        return bool(self.paths is not None and self.paths.match(path))


# ---- words ---------------------------------------------------------------------------------------------------------------


def stem(word):
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    for end, keep in (("ing", 4), ("ed", 4), ("es", 4), ("s", 3)):
        if word.endswith(end) and len(word) - len(end) >= keep - (end == "s") and not word.endswith("ss"):
            if end == "es" and not word[:-2].endswith(("ch", "sh", "x", "ss")):
                continue
            return word[:-len(end)]
    return word


def normal(text, synonyms=()):
    """Lower case, number words as digits, "5-minute" and "5min" split, plurals cut, the config's other wordings swapped in."""
    words = re.findall(r"[a-z]+|\d+", text.lower().replace("\u2019", "'").replace("'s", ""))
    words = ["minute" if w in ("min", "mins") else stem(NUMBERS.get(w, w)) for w in words]
    out = " %s " % " ".join(words)
    for old, new in synonyms:
        out = out.replace(old, new)
    return out.split()


def synonym_pairs(config):
    pairs = []
    for old, new in (config.get("synonyms") or {}).items():
        pairs.append((" %s " % " ".join(normal(old)), " %s " % " ".join(normal(new))))
    return pairs


def content(words):
    return [w for w in words if w not in STOP and (len(w) > 1 or w.isdigit())]


def pairs_of(tokens):
    return {frozenset(p) for p in zip(tokens, tokens[1:]) if p[0] != p[1]}


def tokens_of(text, config=None):
    """The words that say what a question is about."""
    return set(content(normal(text, synonym_pairs(config or {}))))


def similar(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a and b else 0.0


# ---- sources: each yields (kind, path, line number, date, text) ----------------------------------------------------------


def day(stamp):
    return datetime.datetime.fromtimestamp(stamp).strftime("%Y-%m-%d")


def date_of(path):
    m = re.search(r"20\d\d-\d\d-\d\d", path)
    return m.group(0) if m else day(os.path.getmtime(path))


def file_lines(kind, path, date=None):
    with open(path, encoding="utf-8", errors="replace") as f:
        date = date or date_of(path)
        for n, line in enumerate(f, 1):
            yield kind, path, n, date, line.rstrip("\n")


def typed_prompts():
    """(line number, epoch seconds, session, project, text) for each prompt the owner typed. Pasted text is never read."""
    path = home(".claude", "history.jsonl")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            try:
                row = json.loads(line)
                text, stamp = row["display"], row["timestamp"] / 1000
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(text, str) or NOT_TYPED.match(text):
                continue
            text = PASTE_MARK.sub(" ", text).strip()
            if text:
                yield n, stamp, row.get("sessionId"), row.get("project"), text


def board_rows(repo, cache, notes):
    """The board's comments, kept in a cache and topped up when it is older than BOARD_MAX_AGE."""
    rows, unsigned = {}, False
    if os.path.isfile(cache):
        with open(cache, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                    if row["login"]:
                        rows[row["id"]] = row
                except KeyError:
                    unsigned = True  # a copy from before authors were kept: dropped, and the whole board is read again
                except (ValueError, TypeError):
                    continue
        if not unsigned and time.time() - os.path.getmtime(cache) < BOARD_MAX_AGE:
            return rows.values()
    since = "" if unsigned else max((r.get("updated_at", "") for r in rows.values()), default="")
    query = "repos/%s/issues/comments?per_page=100" % repo + ("&since=" + since if since else "")
    try:
        got = subprocess.run(["gh", "api", "--paginate", query, "--jq",
                              ".[] | {id, html_url, created_at, updated_at, body, login: .user.login, association: .author_association}"],
                             capture_output=True, text=True, timeout=BOARD_TIMEOUT if rows else 30, check=True).stdout
        for line in got.splitlines():
            row = json.loads(line)
            rows[row["id"]] = row
        os.makedirs(os.path.dirname(cache), mode=0o700, exist_ok=True)
        with open(cache + ".new", "w", encoding="utf-8") as f:
            for row in rows.values():
                f.write(json.dumps(row) + "\n")
        os.replace(cache + ".new", cache)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        notes.append("board comments newer than the last copy (gh failed)" if rows else "board comments (gh failed)")
    return rows.values()


def real_sources(source, roots):
    """The real files a graph entry may have been read from, or [] when that cannot be said. roots maps a relative path's first folder.
    All of them have to be off the no-AI list."""
    path = os.path.expanduser(source)
    if not os.path.isabs(path):
        first, _, rest = source.partition("/")
        if first not in roots or not rest:
            return []
        path = os.path.join(os.path.expanduser(roots[first]), rest)
    path = os.path.normpath(path)
    names = [path, path[:-4]] if path.endswith(".tsv.txt") else [path]  # a table is staged as text so the indexer reads it
    return names if any(os.path.isfile(p) for p in names) else []


def unquoted(body):
    """(line number, line) for a comment's own lines. A quote, and the lines that run on from it, may be anyone's words."""
    quoting = False
    # only Markdown's own line endings and blanks: splitlines() and strip() also act on form feeds and odd spaces, which would end a quote
    for n, line in enumerate(re.split(r"\r\n|\n|\r", body), 1):
        quoting = bool(line.strip(" \t")) and (quoting or line.lstrip(" \t").startswith(">"))
        if not quoting:
            yield n, line


def sources(config, notes, authors):
    wall = Wall()

    def guarded(kind, pattern, date=None):
        for path in sorted(glob.glob(pattern, recursive=True)):
            if wall.closed(path):
                notes.append("%s (on the no-AI list, or the list cannot be checked)" % short(path))
                continue
            try:
                yield from file_lines(kind, path, date)
            except OSError:
                notes.append("%s (cannot be read)" % short(path))

    lanes = home(".claude", "state", "lanes")
    yield from guarded("answer file", os.path.join(lanes, "jonathan-*.md"))
    for n, stamp, _session, _project, text in typed_prompts():
        for line in text.splitlines():
            yield "typed", home(".claude", "history.jsonl"), n, day(stamp), line
    yield from guarded("hand-off", os.path.join(lanes, "*", "handoff*.md"))
    for extra in config.get("extra_files") or []:
        yield from guarded("saved rule", os.path.expanduser(extra))

    if config.get("board_repo"):
        listed_authors = set(config.get("board_authors") or [])
        for row in board_rows(config["board_repo"], os.path.join(state_dir(), "board.jsonl"), notes):
            if row.get("association") != "OWNER" and row.get("login") not in listed_authors:
                continue  # anyone may comment; a stranger's words are never an answer
            authors[row.get("html_url") or "board"] = row.get("login")
            for n, line in unquoted(row.get("body") or ""):
                yield "board", row.get("html_url") or "board", n, (row.get("created_at") or "")[:10], line
    else:
        notes.append("board comments (no board named in the config)")

    meetings = home("meetings")
    allow = set(config.get("transcripts_allow") or [])
    if os.path.isdir(meetings):
        for name in sorted(os.listdir(meetings)):
            if name not in allow:
                notes.append("call transcripts under ~/meetings/%s (not on the allow list: never opened)" % name)
                continue
            for folder, _dirs, files in sorted(os.walk(os.path.join(meetings, name))):
                pick = next((f for f in ("transcript-clean.md", "transcript.md") if f in files), None)
                if pick:
                    yield from guarded("call", glob.escape(os.path.join(folder, pick)))

    graph = home("repos", "graphify-out", "graph.json")
    if os.path.isfile(graph) and not wall.closed(graph):
        try:
            with open(graph, encoding="utf-8") as f:
                nodes = json.load(f).get("nodes") or []
            when = day(os.path.getmtime(graph))
            roots, hidden = config.get("graph_roots") or {}, 0
            for n, node in enumerate(nodes, 1):
                source = str(node.get("source_file") or "")
                text = " ".join(str(node.get(k) or "") for k in ("label", "description")).strip()
                if not text:
                    continue
                if wall.listed:
                    real = real_sources(source, roots) if source else []
                    if not real or any(wall.closed(p) for p in real):
                        hidden += 1
                        continue
                yield "graph", source or graph, n, when, text
            if hidden:
                notes.append("%d graph entries (on the no-AI list, or the real source file cannot be found to check)" % hidden)
        except (OSError, ValueError, AttributeError):
            notes.append("graphify index (cannot be read)")
    else:
        notes.append("graphify index (not there)")


# ---- search --------------------------------------------------------------------------------------------------------------


def mask(text):
    try:
        scrubber = _load_module("saved_answers_scrub",
                                os.path.join(os.path.dirname(os.path.abspath(__file__)), "secret_scrubber.py"))
        return scrubber.scrub_text(text, tier=2)[0]
    except Exception:
        return "(text not shown: the secret masker did not load; read the line in the file)"


def search(question, config=None, limit_his=6, limit_other=4):
    """-> (matches, not_searched). A match is a dict with kind, file, line, date, text and score; newest first."""
    config = load_config() if config is None else config
    synonyms = synonym_pairs(config)
    asked = content(normal(question, synonyms))
    wanted, wanted_pairs, notes = set(asked), pairs_of(asked), []
    if len(wanted) < 2:
        return [], ["everything (the question has fewer than two words to search for)"]
    raw = {w if len(w) < 5 else w[:-1] for w in wanted} | {k for k, v in NUMBERS.items() if v in wanted}
    raw |= {w for old, new in synonyms if set(new.split()) & wanted for w in old.split()}
    prefilter = re.compile("|".join(map(re.escape, sorted(raw))), re.I)

    total, df, found, authors = 0, dict.fromkeys(wanted, 0), [], {}
    for kind, path, n, date, line in sources(config, notes, authors):
        total += 1
        if not prefilter.search(line) or QUESTION_LINE.search(line):
            continue
        # a long line is cut into sentences, so words scattered over a paragraph do not add up to a match
        best = None
        seen = set()
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            words = content(normal(sentence, synonyms))
            shared = wanted & set(words)
            seen |= shared
            if len(shared) >= 2 and (best is None or len(shared) > len(best[0])):
                best = (shared, wanted_pairs & pairs_of(words), sentence)
        for w in seen:
            df[w] += 1
        if best:
            found.append((kind, path, n, date, best))

    # 0 to 1, rarer is higher. With very little to search every word would look common, so the corpus counts as at least CORPUS_FLOOR lines.
    size = max(total, CORPUS_FLOOR)
    weight = {w: math.log((size + 2) / (df[w] + 0.5)) / math.log((size + 2) / 0.5) for w in wanted}
    whole = sum(weight.values()) or 1
    matches, texts = [], set()
    for kind, path, n, date, (shared, both, sentence) in found:
        rare_pair = any(sum(weight[w] for w in p) >= 0.7 for p in both)
        covered = sum(weight[w] for w in shared) / whole
        if not (rare_pair or (len(shared) >= 3 and covered >= 0.45) or covered >= 0.7):
            continue
        score = sum(weight[w] for w in shared) + sum(weight[w] for p in both for w in p)
        matches.append({"kind": kind, "file": path, "line": n, "date": date, "text": sentence.strip(), "score": round(score, 3)})
        if kind == "board":
            matches[-1]["author"] = authors.get(path)

    matches.sort(key=lambda m: (m["score"], m["date"], m["line"]), reverse=True)
    picked, his, other = [], 0, {}
    for m in matches:
        key = " ".join(m["text"].split()).lower()
        if key in texts:
            continue
        if m["kind"] in HIS:
            if his >= limit_his:
                continue
            his += 1
        else:
            if other.get(m["kind"], 0) >= 2 or sum(other.values()) >= limit_other:
                continue
            other[m["kind"]] = other.get(m["kind"], 0) + 1
        texts.add(key)
        picked.append(m)
    picked.sort(key=lambda m: (m["date"], m["kind"] in HIS, m["score"]), reverse=True)
    for m in picked:
        m["text"] = mask(m["text"][:600])[:300]
        m["file"] = short(m["file"])
    return picked, list(dict.fromkeys(notes))


def label(match):
    if match["kind"] in HIS:
        return "(their words)"
    if match["kind"] == "board":  # sessions comment under the owner's login too, so this is never called their words
        return "(board comment by %s, quoted)" % match.get("author")
    return "(%s)" % match["kind"]


def render(matches, notes):
    out = ["%d. %s  %s  %s:%s\n   %s" % (i, m["date"], label(m), m["file"], m["line"], m["text"]) for i, m in enumerate(matches, 1)]
    if not out:
        out = ["no saved answer found"]
    out += ["not searched: " + n for n in notes[:8]]
    return "\n".join(out)


# ---- the record of what was searched and asked ---------------------------------------------------------------------------


def ledger_path():
    return os.path.join(state_dir(), "asked.jsonl")


def ledger():
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return []
    rows = []
    for line in lines[-2000:]:
        try:
            row = json.loads(line)
            if time.time() - row["time"] < LEDGER_KEEP:
                rows.append(row)
        except (ValueError, KeyError, TypeError):
            continue
    return rows


def record(event, tokens, session, channel="", source=""):
    os.makedirs(state_dir(), mode=0o700, exist_ok=True)
    row = {"time": time.time(), "event": event, "session": session or "", "tokens": sorted(tokens), "channel": channel, "source": source}
    with open(ledger_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def searched_already(tokens, session, rows):
    """True when this session searched for this question, or asked it after a search, a short while ago."""
    for row in rows:
        if row.get("session") != (session or "") or time.time() - row["time"] > TYPED_WINDOW:
            continue
        had = set(row.get("tokens") or [])
        both = len(had & tokens)
        if both >= 2 and both / min(len(had), len(tokens)) >= 0.6:
            return True
    return False


def typed_since(stamp, sessions):
    """True when the owner typed something after stamp in one of these sessions."""
    return any(t > stamp and s in sessions for _n, t, s, _p, _text in typed_prompts())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("question", nargs="+")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-record", action="store_true")
    args = ap.parse_args(argv)
    question = " ".join(args.question)
    try:
        config = load_config()
        matches, notes = search(question, config)
    except Exception as e:
        print("saved-answers search FAILED (%s): nothing was searched" % type(e).__name__, file=sys.stderr)
        return 1
    if not args.no_record:
        try:
            record("searched", tokens_of(question, config), os.environ.get("CLAUDE_CODE_SESSION_ID"))
        except OSError:
            print("note: this search could not be recorded", file=sys.stderr)
    print(json.dumps({"matches": matches, "not_searched": notes}) if args.json else render(matches, notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())

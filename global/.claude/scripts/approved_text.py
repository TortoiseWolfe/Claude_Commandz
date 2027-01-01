#!/usr/bin/env python3
"""approved_text.py: record text Jonathan approved word for word, and check that record later. | Use when: a message Jonathan typed
himself (or pasted into his own hub session, with his date, time and source), word for word, has to pass email_voice_check.py once for one destination (a Talk reply he dictated, for example).

    approved_text.py add --text-file F --dest talk:<room> --session <transcript id> [--where "<label>"] [--also "<note>"]
    approved_text.py verify <id> --text-file F --dest D      prints OK <id> or "NOT OK <id>: <the failing reason>" (exit 0 or 1)
    approved_text.py mark-used <id> <message id>             a record works once; this spends it
    approved_text.py show <id>
    approved_text.py list

What "approved" means here: the whole text sits inside one message of Jonathan's in a Claude Code transcript
(~/.claude/projects/*/<session>.jsonl). Two kinds of message count.
  TYPED: a user line with origin kind "human", that is not isMeta, not a sidechain, holds no tool result, and is not a slash-command
  expansion, pasted text, an answer to a multiple-choice card or a suggested prompt he accepted with a key (promptSource
  suggestion_accepted: the words are Claude Code's, not his). An accepted suggestion does not count as a paste either.
  PASTE (Jonathan, 20 Dec, 8:39 AM, via Duet: "A paste in my own hub session on NX-01 counts as my words, the same as typed, when it carries
  my quoted words, date, time and source"): the same user line (origin human, not meta, not sidechain, no tool result, no slash-command
  marker, no card answer, no system-reminder; only the pasted-content marker is let through) when ALL of these also hold:
    a. the transcript is in his hub folder, the Claude Code projects folder of ~/repos (APPROVED_TEXT_HUB_FOLDER moves it for tests);
    b. the machine is NX-01: ~/.config/afa/machine, stripped, says NX-01 (APPROVED_TEXT_MACHINE_FILE moves it for tests), at add and at verify;
    c. the message holds the whole text inside quote marks, straight " " or curly;
    d. the message carries a date, a time and a source in his usual form, anywhere in it: "(20 Dec, 8:31 AM, via Duet)".
Nothing else counts, and a card's option label is never his word. Transcripts in lane folders and worktrees never count either: the hub
types prompts into lanes with tmux and Claude Code records those as "human" too. Residual limit: a script that types or pastes into one of
HIS OWN sessions (a relayed message in the hub window, say) is still recorded as "human"; this check cannot tell that from his keyboard or
his paste.
The caller spends a record (mark-used) once the text is out; email_voice_check.py --approved only reads it, so a caller that does not
spend it leaves it good for the next check.

The exemption decides nothing by itself. verify says OK only when ALL of these hold; any other case is NOT OK and the caller runs
today's full check on the text:
    1. the record exists, once, in the records file (default ~/.claude/state/approved-texts.jsonl);
    2. sha256 of the text (stripped) equals the recorded hash;
    3. the destination equals the recorded destination exactly;
    4. the record has not been used;
    5. the record holds a quote, a date and a source;
    6. the quote holds the whole text;
    7. the transcript named by the record still holds that quote in a message of his (same uuid), so a hand-written line in the
       records file, with no message behind it, is refused. For a record of kind "paste" the paste rules a to d are run again on that line,
       so a paste edited or removed afterwards fails.

Records are one JSON object per line, file mode 600. Standard library only.
APPROVED_TEXT_STATE_DIR (default ~/.claude/state) and APPROVED_TEXT_PROJECTS (default ~/.claude/projects) move the two folders; tests use them.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import tempfile
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

RECORDS_NAME = "approved-texts.jsonl"
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{5,80}$")
ID_RE = re.compile(r"^[a-f0-9]{8,32}$")
DEST_RE = re.compile(r"^[a-z]+:[A-Za-z0-9._-]{1,64}$")
# What a slash command or the harness puts into a user line that no person typed.
NOT_TYPED_MARKERS = ("<command-name>", "<command-message>", "<command-args>", "<local-command-", "<system-reminder>",
                     "<task-notification>", "User has answered your questions")
PASTE_MARKER = "<pasted_content"   # lifted for a paste in his hub session on NX-01 (see the docstring), refused everywhere else
MACHINE = "NX-01"
# Sessions of the fleet's lanes (lane folders and worktrees): the hub types prompts into them with tmux and Claude Code records those as
# "human" too, so a transcript in one of these folders never proves Jonathan typed anything. He approves in his own sessions.
LANE_FOLDER_MARKERS = ("-claude-state-lanes-", "--worktrees-")


def state_dir():
    return Path(os.environ.get("APPROVED_TEXT_STATE_DIR") or Path.home() / ".claude" / "state")


def projects_dir():
    return Path(os.environ.get("APPROVED_TEXT_PROJECTS") or Path.home() / ".claude" / "projects")


def hub_folder_name():
    """The Claude Code projects folder of ~/repos: every character that is not a letter or digit becomes a dash."""
    return os.environ.get("APPROVED_TEXT_HUB_FOLDER") or re.sub(r"[^A-Za-z0-9]", "-", str(Path.home() / "repos"))


def machine_is_nx01():
    path = Path(os.environ.get("APPROVED_TEXT_MACHINE_FILE") or Path.home() / ".config" / "afa" / "machine")
    try:
        return path.read_text(encoding="utf-8").strip() == MACHINE
    except OSError:
        return False


def records_path():
    return state_dir() / RECORDS_NAME


def normalize(text):
    return text.strip()


def sha_of(text):
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


# ---- the transcript -------------------------------------------------------------------------------------------------------------

def accepted_suggestion(obj):
    """True when Claude Code says the message is its own suggested prompt, accepted with a key: those words are not his."""
    att = obj.get("attachment") if isinstance(obj, dict) else None
    return "suggestion_accepted" in (obj.get("promptSource"), att.get("promptSource") if isinstance(att, dict) else None)


def person_text(obj):
    """The text of a user line a person could have typed or pasted (origin human, not meta, no tool result), or None. Markers not checked."""
    if not isinstance(obj, dict) or obj.get("type") != "user":
        return None
    origin = obj.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") != "human":
        return None
    if obj.get("isMeta") or obj.get("isSidechain") or "toolUseResult" in obj or obj.get("sourceToolAssistantUUID"):
        return None
    if accepted_suggestion(obj):
        return None
    content = (obj.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
                return None   # a tool_result, an image or anything else in the line: not a plain typed message
            parts.append(block["text"])
        return "\n".join(parts)
    return None


def typed_text(obj):
    """The text of a person-typed user line, or None when this line is anything else (a paste is not this)."""
    text = person_text(obj)
    if text is None or PASTE_MARKER in text or any(marker in text for marker in NOT_TYPED_MARKERS):
        return None
    return text


def paste_text(obj):
    """The text of a pasted user line (only the pasted-content marker is let through), or None. Folder and machine are not checked here."""
    text = person_text(obj)
    if text is None or PASTE_MARKER not in text or any(marker in text for marker in NOT_TYPED_MARKERS):
        return None
    return text


MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
STATED_RE = re.compile(
    r"(?<![0-9])(?P<day>[0-3]?[0-9])\s+(?P<month>(?:%s)[a-z]*)\.?(?:\s+[0-9]{4})?,?\s+(?P<time>(?:1[0-2]|0?[1-9]):[0-5][0-9]\s?[AaPp]\.?[Mm]\.?),?\s+"
    r"(?P<source>(?:via|in|on|from|at|through)\s+[^\s)\n:\"\u201c\u201d][^)\n:\"\u201c\u201d]{0,60})" % MONTHS)


def stated_in(body):
    """The date, time and source as written ('20 Dec, 8:31 AM, via Duet'), or ''."""
    m = STATED_RE.search(body or "")
    if not m:
        return ""
    return re.sub(r"\s+", " ", m.group(0)).strip(" ,")


def quoted_in(text, body):
    """True when the whole text sits inside quote marks (straight or curly) in the body."""
    want = normalize(text)
    if not want:
        return False
    pattern = r"[\"\u201c]\s*" + re.escape(want) + r"\s*[\"\u201d]"
    return re.search(pattern, body) is not None


def find_transcript(session):
    if not SESSION_RE.match(session or ""):
        return None
    root = projects_dir()
    if not root.is_dir():
        return None
    found = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if any(marker in folder.name for marker in LANE_FOLDER_MARKERS):
            continue
        candidate = folder / (session + ".jsonl")
        if candidate.is_file():
            found.append(candidate)
    return found[0] if len(found) == 1 else None   # two folders holding the same session id: nothing is trusted


def hub_paste_allowed(session):
    """True when the session's transcript sits in his hub folder and this machine is NX-01."""
    path = find_transcript(session)
    return path is not None and path.parent.name == hub_folder_name() and machine_is_nx01()


def typed_messages(session):
    """Yield (uuid, timestamp, text, kind) for every message of the session that may count: kind 'typed', or 'paste' when it is a paste
    in his hub folder on NX-01 that carries a date, time and source. No transcript yields nothing."""
    path = find_transcript(session)
    if path is None:
        return
    paste_ok = path.parent.name == hub_folder_name() and machine_is_nx01()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            uuid, stamp = str(obj.get("uuid") or "") if isinstance(obj, dict) else "", str(obj.get("timestamp") or "") if isinstance(obj, dict) else ""
            text = typed_text(obj)
            if text is not None:
                yield uuid, stamp, text, "typed"
                continue
            if paste_ok:
                text = paste_text(obj)
                if text is not None and stated_in(text):
                    yield uuid, stamp, text, "paste"


def find_typed_message(session, text):
    """The last message of the session that holds the whole text, as (uuid, timestamp, full text, kind), or None. A typed message holds
    it anywhere; a paste must hold it inside quote marks."""
    want = normalize(text)
    found = None
    for uuid, stamp, body, kind in typed_messages(session):
        if not (want and want in body and (kind == "typed" or quoted_in(want, body))):
            continue
        if kind == "paste" and found is not None and found[3] == "typed":
            continue   # a typed message that holds the text is found as it is today; a paste never replaces it
        found = (uuid, stamp, body, kind)
    return found


# ---- dates ----------------------------------------------------------------------------------------------------------------------

def _nth_sunday(year, month, n):
    day = datetime(year, month, 1)
    first = day + timedelta(days=(6 - day.weekday()) % 7)
    return first + timedelta(weeks=n - 1)


def eastern(stamp):
    """'19 Dec 2026, 8:06 PM Eastern' from an ISO timestamp in UTC, or the stamp itself when it cannot be read."""
    try:
        utc = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if utc.tzinfo is None:
            utc = utc.replace(tzinfo=timezone.utc)
        utc = utc.astimezone(timezone.utc)
    except ValueError:
        return stamp
    try:
        from zoneinfo import ZoneInfo
        local = utc.astimezone(ZoneInfo("America/New_York"))
    except Exception:   # no tz database on this machine: the US rule (second Sunday of March to first Sunday of November, 2 AM)
        start = _nth_sunday(utc.year, 3, 2).replace(hour=7, tzinfo=timezone.utc)
        end = _nth_sunday(utc.year, 11, 1).replace(hour=6, tzinfo=timezone.utc)
        local = utc + timedelta(hours=-4 if start <= utc < end else -5)
    hour = local.hour % 12 or 12
    return f"{local.day} {local.strftime('%b %Y')}, {hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'} Eastern"


# ---- the records file -----------------------------------------------------------------------------------------------------------

def read_records():
    path = records_path()
    if not path.is_file():
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
    return out


def _locked(fn):
    """Run fn(path) holding an exclusive lock on a sibling lock file that is never replaced (the records file is swapped by _rewrite, so a
    lock on it would not hold)."""
    path = records_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path.with_name(path.name + ".lock")), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fn(path)
    finally:
        os.close(fd)   # closing releases the lock


def _rewrite(path, records):
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def get_record(rec_id):
    """The one record with this id, or (None, reason)."""
    if not ID_RE.match(rec_id or ""):
        return None, "that is not an approval id"
    found = [r for r in read_records() if r.get("id") == rec_id]
    if not found:
        return None, "no such approval record"
    if len(found) > 1:
        return None, "the records file holds that id more than once"
    return found[0], ""


# ---- the commands ---------------------------------------------------------------------------------------------------------------

def add(text, dest, session, where="", also=""):
    """Write one record. Returns (record, "") or (None, the reason nothing was written)."""
    if not normalize(text):
        return None, "the text is empty"
    if not DEST_RE.match(dest or ""):
        return None, "the destination must look like talk:<room token>"
    if not SESSION_RE.match(session or ""):
        return None, "the session must be a transcript id"
    if find_transcript(session) is None:
        return None, "no transcript found for that session"
    hit = find_typed_message(session, text)
    if hit is None:
        return None, ("no message a person typed in that session holds this whole text, and no paste in his hub session on NX-01 "
                      "quotes it with a date, time and source")
    uuid, stamp, quote, kind = hit
    rec = {
        "id": secrets.token_hex(4),
        "sha256": sha_of(text),
        "dest": dest,
        "quote": quote,
        "said_at": stamp,
        "said_at_eastern": eastern(stamp),
        "source": f"{where.strip() or 'Claude Code transcript'}, session {session}",
        "session": session,
        "message_uuid": uuid,
        "also": also.strip(),
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "used": None,
    }
    if kind == "paste":
        rec["kind"] = "paste"
        rec["stated"] = stated_in(quote)

    def write(path):
        records = read_records()
        records.append(rec)
        _rewrite(path, records)
    _locked(write)
    return rec, ""


def check(rec_id, text, dest):
    """(record, "") when the approval holds for this text and destination; otherwise (record or None, the failing reason)."""
    rec, why = get_record(rec_id)
    if rec is None:
        return None, why
    if not normalize(text):
        return rec, "the text is empty"
    if rec.get("sha256") != sha_of(text):
        return rec, "the text is not the approved text (hash differs)"
    if not dest or rec.get("dest") != dest:
        return rec, "the approval is for another destination"
    if rec.get("used") is not None:
        return rec, "the approval was already used"
    quote, said, source = rec.get("quote"), rec.get("said_at"), rec.get("source")
    if not (isinstance(quote, str) and quote.strip()):
        return rec, "the record holds no quote"
    eastern_said = rec.get("said_at_eastern")
    if not (isinstance(said, str) and said.strip() and isinstance(eastern_said, str) and eastern_said.strip()):
        return rec, "the record holds no date"
    if not (isinstance(source, str) and source.strip()):
        return rec, "the record holds no source"
    if normalize(text) not in quote:
        return rec, "the quote does not hold the text"
    session, uuid = rec.get("session"), rec.get("message_uuid")
    if not (isinstance(session, str) and isinstance(uuid, str) and uuid):
        return rec, "the record names no transcript message"
    if find_transcript(session) is None:
        return rec, "the transcript of the session is not there to check"
    rec_kind = rec.get("kind")
    if rec_kind not in (None, "paste"):
        return rec, "the record names a kind of approval this check does not know"
    kind = rec_kind or "typed"
    for got_uuid, _, body, got_kind in typed_messages(session):
        if got_uuid == uuid:
            if got_kind != kind:
                return rec, "the transcript's message is not the kind the record names"
            if body != quote or normalize(text) not in body:
                return rec, "the transcript's message differs from the recorded quote"
            if kind == "paste":
                stated = rec.get("stated")
                if not (isinstance(stated, str) and stated.strip() and stated == stated_in(body)):
                    return rec, "the paste's date, time and source differ from the record"
                if not quoted_in(text, body):
                    return rec, "the paste does not hold the text inside quote marks"
                if not hub_paste_allowed(session):
                    return rec, "the paste is not in his hub session on NX-01"
            return rec, ""
    if kind == "paste":
        return rec, "no paste of his in the hub session on NX-01 carries that id"
    return rec, "no message a person typed in the session carries that id"


def banner(rec):
    """The one line the checker prints above its findings."""
    if rec.get("kind") == "paste":
        return f"APPROVED TEXT {rec['id']}: Jonathan's words, {rec.get('stated')} (pasted into the hub, {MACHINE})"
    return f"APPROVED TEXT {rec['id']}: Jonathan's words, {rec.get('said_at_eastern') or rec.get('said_at')}, {rec.get('source')}"


def mark_used(rec_id, message_id):
    """Spend the record. Returns "" or the reason it could not be spent."""
    if not str(message_id or "").strip():
        return "a message id is needed"
    result = {"why": ""}

    def write(path):
        records = read_records()
        hits = [r for r in records if r.get("id") == rec_id]
        if len(hits) != 1:
            result["why"] = "no such approval record"
            return
        if hits[0].get("used") is not None:
            result["why"] = "the approval was already used"
            return
        hits[0]["used"] = {"message": str(message_id).strip(),
                           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _rewrite(path, records)
    _locked(write)
    return result["why"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="approved_text.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("--text-file", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--session", required=True)
    p.add_argument("--where", default="")
    p.add_argument("--also", default="")
    p = sub.add_parser("verify")
    p.add_argument("id")
    p.add_argument("--text-file", required=True)
    p.add_argument("--dest", required=True)
    p = sub.add_parser("mark-used")
    p.add_argument("id")
    p.add_argument("message_id")
    p = sub.add_parser("show")
    p.add_argument("id")
    sub.add_parser("list")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)

    text = ""
    if a.cmd in ("add", "verify"):
        try:
            text = Path(a.text_file).read_text(encoding="utf-8")
        except OSError as e:
            print(f"approved_text: cannot read --text-file: {e.strerror}", file=sys.stderr)
            return 1
    if a.cmd == "add":
        rec, why = add(text, a.dest, a.session, a.where, a.also)
        if rec is None:
            print(f"approved_text: nothing recorded: {why}", file=sys.stderr)
            return 1
        pasted = f"; pasted into the hub on {MACHINE}, stated {rec['stated']}" if rec.get("kind") == "paste" else ""
        print(f"RECORDED {rec['id']} for {rec['dest']}; quote said {rec['said_at_eastern']}; {rec['source']}{pasted}")
        return 0
    if a.cmd == "verify":
        rec, why = check(a.id, text, a.dest)
        if why:
            print(f"NOT OK {a.id}: {why}")
            return 1
        print(f"OK {a.id}")
        return 0
    if a.cmd == "mark-used":
        why = mark_used(a.id, a.message_id)
        if why:
            print(f"approved_text: not marked: {why}", file=sys.stderr)
            return 1
        print(f"USED {a.id} by message {a.message_id}")
        return 0
    if a.cmd == "show":
        rec, why = get_record(a.id)
        if rec is None:
            print(f"approved_text: {why}", file=sys.stderr)
            return 1
        print(json.dumps(rec, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    for rec in read_records():
        used = "used" if rec.get("used") is not None else "unused"
        print(f"{rec.get('id')}\t{rec.get('dest')}\t{used}\t{rec.get('said_at_eastern') or rec.get('said_at')}\t{(rec.get('sha256') or '')[:12]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

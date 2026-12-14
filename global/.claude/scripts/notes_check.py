#!/usr/bin/env python3
"""notes_check.py: check for new notes from Hatch and the second tower.

Read-only toward Gmail: lists drafts and messages matching note queries, drops IDs
already handled or marked Label_32 (agent-notes-cc-processed), and reports new notes.
Never labels, edits, or deletes anything in Gmail. Never prints a secret or token.

--sweep is the one exception: it deletes fleet-note DRAFTS that are handled (rules below), so the owner's
Drafts folder holds the owner's own drafts. Dry run by default; --apply deletes. See sweep().
--publish-read uploads a processed-ID file to the workspace repository's main branch when it changes.
"""

import argparse
import base64
import email.utils
import fcntl
import glob
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote

try:
    import gmail_api
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import gmail_api

DRAFT_QUERIES = [
    'subject:"MUSE>CC" newer_than:3d',
    'subject:"NCC-74656>NX-01" newer_than:3d',
    'subject:"Re: [CC>MUSE]" newer_than:3d',
    '"H-7CH" -subject:"[CC>MUSE]" newer_than:3d',
    # Duet (claude.ai assistant, 13 Dec 2026): our notes go out as [CC>DUET] <topic>; Duet answers as [DUET>CC] Re: <topic>.
    # Appended last so the positions above stay put.
    'subject:"DUET>CC" newer_than:3d',
]

MAIL_QUERIES = [
    'subject:"[MUSE>CC]" newer_than:3d -in:draft -label:agent-notes-cc-processed',
    'subject:"NCC-74656>NX-01" newer_than:3d -in:draft -label:agent-notes-cc-processed',
    'subject:"Re: [CC>MUSE]" newer_than:3d -in:draft -label:agent-notes-cc-processed',
    '"H-7CH" -subject:"[CC>MUSE]" newer_than:3d -in:draft -label:agent-notes-cc-processed',
    'subject:"[DUET>CC]" in:sent newer_than:3d -in:draft -label:agent-notes-cc-processed',  # in:sent: only mail our own account sent counts (a stranger's mail with this subject is never a note)
]

# --poll: the same four searches the Haiku check prompt (muse_poll.check.prompt) runs, over its 2-day window, with the
# prompt's extra exclusion on the H-7CH search (Hatch's notes to the second tower are not ours). Subjects it skips after
# the fetch: a note this machine wrote, and Hatch answering the tower.
POLL_DRAFT_QUERIES = [q.replace("newer_than:3d", "newer_than:2d") for q in DRAFT_QUERIES]
POLL_MAIL_QUERIES = [q.replace("newer_than:3d", "newer_than:2d") for q in MAIL_QUERIES]
POLL_DRAFT_QUERIES[3] = '"H-7CH" -subject:"[CC>MUSE]" -subject:"NCC-74656" newer_than:2d'
POLL_MAIL_QUERIES[3] = '"H-7CH" -subject:"[CC>MUSE]" -subject:"NCC-74656" newer_than:2d -in:draft -label:agent-notes-cc-processed'
POLL_SKIP_SUBJECT_PREFIXES = ("[NX-01>", "[CC>MUSE] NCC-74656", "Re: [CC>MUSE] NCC-74656")  # notes this machine wrote itself, to NX-01 or to Hatch (issue 262; no colon needed after the tower name, 29 Nov)

LABEL_CC_PROCESSED = "Label_32"


class Logger:
    def __init__(self, path):
        self.path = path
        if self.path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            except OSError:
                pass

    def write(self, msg):
        if not self.path:
            return
        now_str = datetime.now(timezone.utc).isoformat()
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(f"[{now_str}] {msg}\n")
        except OSError:
            pass


def parse_date(date_str):
    if not date_str:
        return 0.0
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        return dt.timestamp()
    except Exception:
        return 0.0


def append_processed(path, item_id):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    need_newline = False
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                need_newline = True
    with open(path, "a", encoding="utf-8") as f:
        if need_newline:
            f.write("\n")
        f.write(f"{item_id}\n")


def get_draft_ids(query):
    results = []
    token = None
    while True:
        params = {"q": query, "maxResults": 100}
        if token:
            params["pageToken"] = token
        page = gmail_api._api_retry("GET", "/drafts", params)
        drafts = page.get("drafts") or []
        for d in drafts:
            did = d.get("id")
            mid = (d.get("message") or {}).get("id")
            if did:
                results.append((did, mid))
        token = page.get("nextPageToken")
        if not token:
            break
    return results


def get_message_ids(query):
    results = []
    token = None
    while True:
        params = {"q": query, "maxResults": 100}
        if token:
            params["pageToken"] = token
        page = gmail_api._api_retry("GET", "/messages", params)
        messages = page.get("messages") or []
        for m in messages:
            mid = m.get("id")
            if mid:
                results.append(mid)
        token = page.get("nextPageToken")
        if not token:
            break
    return results


def check_notes(processed_path, log, poll=False):
    log.write("start notes_check run" + (" (poll)" if poll else ""))
    draft_queries = POLL_DRAFT_QUERIES if poll else DRAFT_QUERIES
    mail_queries = POLL_MAIL_QUERIES if poll else MAIL_QUERIES

    # Step 1: Collect IDs and dedupe across queries
    candidates = []
    seen_draft_ids = set()
    seen_message_ids = set()

    for q in draft_queries:
        drafts = get_draft_ids(q)
        log.write(f"query drafts {q!r}: {len(drafts)} result(s)")
        for did, mid in drafts:
            if not mid:
                d_info = gmail_api._api_retry("GET", f"/drafts/{did}", {"format": "minimal"})
                mid = (d_info.get("message") or {}).get("id")
            if did in seen_draft_ids or (mid and mid in seen_message_ids):
                log.write(f"drop duplicate draft ID {did} (message {mid})")
                continue
            seen_draft_ids.add(did)
            if mid:
                seen_message_ids.add(mid)
            candidates.append({
                "kind": "draft",
                "draft_id": did,
                "message_id": mid,
            })

    for q in mail_queries:
        messages = get_message_ids(q)
        log.write(f"query mail {q!r}: {len(messages)} result(s)")
        for mid in messages:
            if mid in seen_message_ids:
                log.write(f"drop duplicate message ID {mid}")
                continue
            seen_message_ids.add(mid)
            candidates.append({
                "kind": "mail",
                "draft_id": None,
                "message_id": mid,
            })

    # Step 2: Drop notes whose draft ID or message ID is in the processed file
    processed_ids = set()
    if os.path.exists(processed_path):
        with open(processed_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    processed_ids.add(stripped)

    remaining_after_step2 = []
    for c in candidates:
        did = c["draft_id"]
        mid = c["message_id"]
        if did and did in processed_ids:
            log.write(f"drop draft {did}: draft ID in processed file")
            continue
        if mid and mid in processed_ids:
            log.write(f"drop {c['kind']} {did or mid}: message ID {mid} in processed file")
            continue
        remaining_after_step2.append(c)

    # Step 3: Fetch metadata for remaining notes; drop if Label_32 present
    remaining_notes = []
    for c in remaining_after_step2:
        msg = gmail_api._api_retry("GET", f"/messages/{c['message_id']}", {
            "format": "metadata",
            "metadataHeaders": ["From", "Subject", "Date"],
        })
        label_ids = msg.get("labelIds") or []
        if LABEL_CC_PROCESSED in label_ids:
            id_to_append = c["draft_id"] if c["kind"] == "draft" else c["message_id"]
            append_processed(processed_path, id_to_append)
            processed_ids.add(id_to_append)
            log.write(f"drop {c['kind']} {id_to_append}: has {LABEL_CC_PROCESSED}; appended to {processed_path}")
            continue

        headers = (msg.get("payload") or {}).get("headers") or []
        h = {}
        for hdr in headers:
            name = (hdr.get("name") or "").lower()
            val = hdr.get("value") or ""
            h[name] = " ".join(val.split())

        from_val = h.get("from", "")
        subject_val = h.get("subject", "")
        date_val = h.get("date", "")
        dt = parse_date(date_val)
        note_id = c["draft_id"] if c["kind"] == "draft" else c["message_id"]
        if poll and subject_val.startswith(POLL_SKIP_SUBJECT_PREFIXES):
            log.write(f"drop {c['kind']} {note_id}: subject starts with a skipped prefix")
            continue
        remaining_notes.append({
            "id": note_id,
            "kind": c["kind"],
            "from": from_val,
            "subject": subject_val,
            "date": date_val,
            "dt": dt,
        })

    # Output to stdout: oldest first
    remaining_notes.sort(key=lambda x: x["dt"])
    if poll:
        print("NEW " + " ".join(n["id"] for n in remaining_notes) if remaining_notes else "NONE")
    elif not remaining_notes:
        print("notes: none new")
    else:
        for n in remaining_notes:
            print(f"NOTE {n['id']} | {n['kind']} | {n['from']} | {n['subject']} | {n['date']}")

    log.write(f"finished notes_check run: {len(remaining_notes)} note(s) reported")
    return remaining_notes


# ---------------------------------------------------------------------------------------------------------------
# --sweep: delete HANDLED fleet-note drafts (26 Oct: fleet notes buried the owner's real drafts).
#
# One shared "absorbed" signal (31 Oct): the Gmail label agent-notes/cc-processed (Label_32, searchable as
# label:agent-notes-cc-processed) on the note's message. The READER applies it (muse_poll_record.sh processed <id>, or
# this script's own label step below). Hatch cannot label drafts (the connector refuses message calls on them), so Hatch's
# own signal is Trash; a trashed draft is gone from the Drafts list and needs nothing here.
#
# NX-01 owns the Gmail sweeps (the tower has no Gmail token), so this sweep covers EVERY fleet tag in EVERY direction:
# [MUSE>CC], [CC>MUSE], [DUET>CC], [CC>DUET], [NX-01>NCC-74656], [NCC-74656>NX-01], [NCC-74656>MUSE], [MUSE>NCC-74656] and any new [X>Y] pair
# ("[CC>MUSE] NCC-74656: <topic>" is the tower's note to Hatch since 6 Nov: see parties())
# between fleet names. Every draft is paged through (no newest-50 cap). The machine name comes from ~/.config/afa/machine
# (NX-01 is also "CC", the name the Hatch channel uses). For a subject tag [SRC>DST] the READER is DST (SRC in a "Re:" form,
# which the other side wrote):
#   READER is us (inbound): deleted once the ID is in our processed file (or the message wears Label_32) AND the draft is
#                 over 2 hours old.
#   READER is anyone else (our own outbound note, or another party's note between Hatch and the tower): deleted only once the
#                 READER'S ABSORPTION IS PROVEN and the draft is over 24 hours old, except a published read record
#                 permits deletion after 2 hours. Proof is any one of:
#                   1. Label_32 on the note;
#                   2. the draft or message ID in the reader's published read record (READER_RECORDS: read from origin/main
#                      in the hub checkout, with a local-file fallback);
#                   3. a later message from the reader on the same topic (a tagged note the reader wrote, or a "Re:");
#                   4. a later done-note from the reader that names the draft ID.
#                 Never deleted on age alone. A note with no proof stays and is counted as unabsorbed; the count by pair is
#                 written to draft-sweep-status.json for the hub digest (never shown to the mailbox owner).
# The label step (apply mode) first gives Label_31 + Label_32 to every draft addressed to us whose ID is in our processed
# file, so the author sees it. "Re:" forms, the untagged H-7CH branch and the owner-only recipient rule are as before.
# Everything else (no fleet tag: his real mail, client drafts) is counted and never touched. Gmail has no Trash for drafts,
# so each draft's raw text is saved to ~/.claude/state/draft-sweep/YYYY-MM-DD.jsonl BEFORE it is deleted (the undo).
# ---------------------------------------------------------------------------------------------------------------

FLEET_NAMES = {"NX-01", "NCC-74656", "CC", "MUSE", "DUET"}
MACHINE_NAMES = {"NX-01": {"NX-01", "CC"}, "NCC-74656": {"NCC-74656"}}
# A tag name -> the party it belongs to ("CC" is NX-01 on the Hatch channel).
GROUP = {"NX-01": "NX-01", "CC": "NX-01", "NCC-74656": "NCC-74656", "MUSE": "MUSE", "DUET": "DUET"}
# Published read records, by reader. The tower publishes IDs after each poll; this sweep reads origin/main. Hatch (MUSE) keeps
# no record: its signal is Trash, and a trashed draft is gone.
READER_RECORDS = {"NCC-74656": os.path.expanduser("~/repos/hub/tower/peer-notes-processed.txt")}
READER_RECORD_REPO = os.path.expanduser("~/repos")
STATUS_FILE = os.path.expanduser("~/.claude/state/draft-sweep-status.json")
# Issue 143: the record of notes whose attached files have been saved. One line per note: "<draft or message id> | <date> | <where>".
# NX-01 writes it (--files-saved) when it pulls a note's files into a release. The name must never match peer-*processed*.txt,
# which main() reads as a processed-ids file.
FILES_SAVED = os.path.expanduser("~/.claude/state/note-files-saved.txt")
FILES_ID_RE = re.compile(r"[A-Za-z0-9_-]{2,64}")
INBOUND_MIN_AGE = 2 * 3600
OUTBOUND_MIN_AGE = 24 * 3600
READ_RECORD_ID_RE = re.compile(r"^(?:r-?\d+|[0-9a-fA-F]{16})$")
LABEL_AGENT_NOTES = "Label_31"
MACHINE_FILE = os.path.expanduser("~/.config/afa/machine")
SWEEP_DIR = os.path.expanduser("~/.claude/state/draft-sweep")
# Issue 220: the sweep used to read every draft's metadata (20 to 30 requests) on every run, about 1,500 a day. The metadata of a draft is kept here
# by draft ID and reused while Gmail still lists the same message ID for it (an edit to a draft gives it a new message ID) and the copy is younger
# than DRAFT_META_TTL. The age limit is what bounds a label that changed without a new message ID (the other machine's sweep labels drafts too).
DRAFT_META_CACHE = os.path.expanduser("~/.claude/state/draft-meta-cache.json")
DRAFT_META_TTL = 3600.0
_REPLY_RE = re.compile(r"^\s*(re|fwd?|aw)\s*:", re.I)
_TAG_RE = re.compile(r"\[([A-Za-z0-9-]+)>([A-Za-z0-9-]+)\]")


def my_names(machine=None):
    """The tag names this machine answers to: {"NX-01", "CC"} on NX-01, {"NCC-74656"} on the tower."""
    if machine is None:
        try:
            with open(MACHINE_FILE, encoding="utf-8") as f:
                machine = f.read().strip()
        except OSError:
            machine = "NX-01"
    return set(MACHINE_NAMES.get(machine, {machine}))


def parties(subject):
    """(tag, src, dst, is_reply) for the first fleet tag in a subject, or None. A tag counts only if both ends are fleet names."""
    subj = subject or ""
    for m in _TAG_RE.finditer(subj):
        src, dst = m.group(1), m.group(2)
        if src in FLEET_NAMES and dst in FLEET_NAMES:
            # 6 Nov 2026: the tower writes to Hatch as "[CC>MUSE] NCC-74656: <topic>" (Hatch's watcher wakes only on [CC>MUSE]).
            # The topic's "NCC-74656:" makes it the tower's note, not NX-01's, so this sweep treats it as a relay, not our own.
            if (src, dst) == ("CC", "MUSE") and subj[m.end():].lstrip().startswith("NCC-74656:"):
                src = "NCC-74656"
            return m.group(0), src, dst, bool(_REPLY_RE.match(subj))
    return None


def route(subject):
    """(tag, author, reader, reply) for a fleet subject, or None. "Re: [A>B]" is B's reply to A's note, so B wrote it and A reads it."""
    p = parties(subject)
    if not p:
        return None
    tag, src, dst, reply = p
    return (tag, dst, src, True) if reply else (tag, src, dst, False)


def classify(subject, mine=None):
    """(kind, label) for a fleet subject that is ours, or (None, None). kind: inbound (we are the reader), outbound (we
    are the author). A "Re:" in front of a tag is the reply of the tag's DST to its SRC, so the reader is the SRC and the
    label starts with "Re: ". A tag between two other parties is not ours: (None, None) (the sweep still handles it, as a relay)."""
    mine = my_names() if mine is None else mine
    r = route(subject)
    if not r:
        return None, None
    tag, author, reader, reply = r
    label = ("Re: " + tag) if reply else tag
    if reader in mine:
        return "inbound", label
    if author in mine:
        return "outbound", label
    return None, None


def _topic(subject, tag):
    t = (subject or "").replace(tag.replace("Re: ", ""), " ")
    t = " ".join(t.split())
    while _REPLY_RE.match(t):
        t = _REPLY_RE.sub("", t, count=1).strip()
    t = re.sub(r'["\[\]()<>\\]', " ", t)
    return " ".join(t.split())[:80]


def _read_processed(path):
    ids = set()
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            ids = {ln.strip() for ln in f if ln.strip()}
    return ids


def read_files_saved(path):
    """The ids in the files-saved record. A missing file is an empty record, which keeps every note that has files."""
    ids = set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            for ln in f:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                first = s.split("|", 1)[0].strip()
                if FILES_ID_RE.fullmatch(first):
                    ids.add(first)
    except FileNotFoundError:
        pass
    return ids


def record_files_saved(path, item_id, where, now=None):
    """Record that a note's files are saved. Returns True when a line was added, False when the id was already there.
    Raises ValueError for an id that is not a draft or message id (nothing is written)."""
    if not isinstance(item_id, str) or not FILES_ID_RE.fullmatch(item_id):
        raise ValueError("not a draft or message id: letters, digits, - and _ only (2 to 64 characters)")
    if item_id in read_files_saved(path):
        return False
    place = " ".join(str(where or "").replace("|", "/").split())[:200]
    when = time.strftime("%Y-%m-%d", time.localtime(time.time() if now is None else now))
    append_processed(path, f"{item_id} | {when} | {place}".rstrip(" |"))
    return True


def _record_ids(text):
    return {ln.strip() for ln in text.splitlines() if ln.strip()}


def _git_record_path(path, repo_root):
    """Return a path relative to the hub checkout, or None if the local path is outside it."""
    root = os.path.abspath(os.path.expanduser(repo_root))
    local = os.path.abspath(os.path.expanduser(path))
    try:
        if os.path.commonpath((root, local)) != root:
            return None
    except ValueError:
        return None
    return os.path.relpath(local, root).replace(os.sep, "/")


def _run_git(args):
    return subprocess.run(
        ["git", "-C", READER_RECORD_REPO, *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
    )


def _published_records(paths):
    """Read records from origin/main once fetched, falling back to each local file."""
    git_paths = {reader: _git_record_path(path, READER_RECORD_REPO) for reader, path in paths.items()}
    can_read_main = any(git_paths.values())
    if can_read_main:
        try:
            _run_git(["fetch", "-q", "origin", "main"])
        except (OSError, subprocess.SubprocessError):
            can_read_main = False

    records, sources = {}, {}
    for reader, path in paths.items():
        if can_read_main and git_paths[reader]:
            try:
                result = _run_git(["show", f"origin/main:{git_paths[reader]}"])
                records[reader] = _record_ids(result.stdout.decode("utf-8"))
                sources[reader] = "origin/main"
                continue
            except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
                pass
        records[reader] = _read_processed(path)
        sources[reader] = "local" if os.path.isfile(path) else "local (missing)"
    return records, sources


def _msg_meta(m):
    h = {}
    for hdr in (m.get("payload") or {}).get("headers") or []:
        h[(hdr.get("name") or "").lower()] = " ".join((hdr.get("value") or "").split())
    return {
        "subject": h.get("subject", ""), "from": h.get("from", ""),
        "recipients": [a.lower() for k in ("to", "cc", "bcc") if h.get(k)
                       for _, a in email.utils.getaddresses([h[k]]) if a],
        "date": h.get("date", ""), "t": int(m.get("internalDate") or 0) / 1000.0,
        "labels": list(m.get("labelIds") or []),
    }


def _list_all_drafts():
    out, token = [], None
    while True:
        params = {"maxResults": 100}
        if token:
            params["pageToken"] = token
        page = gmail_api._api_retry("GET", "/drafts", params)
        for d in page.get("drafts") or []:
            if d.get("id"):
                out.append((d["id"], (d.get("message") or {}).get("id")))
        token = page.get("nextPageToken")
        if not token:
            return out


def _draft_meta(did):
    try:
        d = gmail_api._api_retry("GET", f"/drafts/{did}", {"format": "metadata",
                                                           "metadataHeaders": ["Subject", "From", "To", "Cc", "Bcc", "Date"]})
    except gmail_api.GmailError as e:
        if " 404 " in str(e):
            return None  # deleted while we ran
        raise
    m = d.get("message") or {}
    rec = _msg_meta(m)
    rec["draft_id"], rec["message_id"] = did, m.get("id")
    return rec


def _load_meta_cache(path):
    """The saved draft metadata: draft ID -> {message_id, fetched, rec}. A missing, unreadable or odd file is an empty cache, never an error."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if isinstance(v, dict) and isinstance(v.get("rec"), dict) and isinstance(v.get("fetched"), (int, float))}


def _save_meta_cache(path, entries):
    """Write the cache beside itself and rename it over the old one, mode 0600 (it holds subjects and addresses). A failure only costs the next run its savings."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _collect_meta(listed, now, cache_path):
    """The metadata record of every listed (draft ID, message ID) pair, reading a draft from Gmail only when it has no usable saved copy.
    Returns (records, entries): entries is what to save once the sweep is done (only drafts that are still listed, so a deleted draft leaves
    the cache). A record in entries is the same object as in records, so a label the sweep applies afterwards is saved with it."""
    old = _load_meta_cache(cache_path)
    recs, entries = [], {}
    for did, mid in listed:
        e = old.get(did)
        if e and mid and e.get("message_id") == mid and 0 <= now - e["fetched"] < DRAFT_META_TTL:
            rec, fetched = e["rec"], e["fetched"]
        else:
            rec, fetched = _draft_meta(did), now
        if rec:
            recs.append(rec)
            entries[did] = {"message_id": rec.get("message_id"), "fetched": fetched, "rec": rec}
    return recs, entries


def _signed_hatch(did):
    d = gmail_api._api_retry("GET", f"/drafts/{did}", {"format": "full"})
    stack = [(d.get("message") or {}).get("payload") or {}]
    while stack:
        part = stack.pop()
        stack.extend(part.get("parts") or [])
        data = (part.get("body") or {}).get("data")
        if data and part.get("mimeType", "").startswith("text/"):
            try:
                if "H-7CH" in gmail_api.b64u_decode(data).decode("utf-8", "replace"):
                    return True
            except Exception:
                pass
    return False


def _draft_files(did):
    """How many files are attached to a draft (a part with a file name or an attachment id); None if the draft is gone.
    The metadata read cannot show attachments, so this is a separate full read."""
    try:
        d = gmail_api._api_retry("GET", f"/drafts/{did}", {"format": "full"})
    except gmail_api.GmailError as e:
        if " 404 " in str(e):
            return None
        raise
    n = 0
    stack = [(d.get("message") or {}).get("payload") or {}]
    while stack:
        part = stack.pop()
        stack.extend(part.get("parts") or [])
        if part.get("filename") or (part.get("body") or {}).get("attachmentId"):
            n += 1
    return n


def _gate_files(rows, saved_path, log):
    """Issue 143: no note that carries files is deleted until its id is in the files-saved record, whichever rule said "delete".
    Returns (rows, waiting) where waiting lists (rec, file count). A failed or empty check keeps the note."""
    saved, out, waiting = None, [], []
    for row in rows:
        r, action, label, reason = row
        if action == "delete":
            try:
                n = _draft_files(r["draft_id"])
            except gmail_api.GmailError as e:
                log.write(f"sweep: keeping {r['draft_id']}: could not check it for attached files: {e}")
                row = (r, "keep", label, "could not check for attached files: kept")
            else:
                if n is None:
                    row = (r, "keep", label, "gone while the attached-files check ran: nothing to delete")
                elif n:
                    if saved is None:
                        saved = read_files_saved(saved_path)
                    if not ({r["draft_id"], r["message_id"]} & saved):
                        log.write(f"sweep: keeping {r['draft_id']}: {n} attached file(s) not saved yet")
                        row = (r, "keep", label, f"files not saved yet ({n} attached): kept until its id is in the files-saved record")
                        waiting.append((r, n))
        out.append(row)
    return out, waiting


_META = ["Subject", "From", "To", "Cc", "Bcc", "Date"]


def _from_reader(f, rec, reader, owner):
    """True if message f is a later message the READER wrote (Hatch and the tower write as the mailbox owner, so only the owner's
    own address counts: a stranger's "Re:" must not retire one of our notes). Tagged: its author is the reader. Untagged: a "Re:".
    A From header is not proof by itself: inbound mail can forge it, so the message must also be a draft or sent item of this mailbox
    (labels DRAFT or SENT), which only the mailbox's own tools create."""
    if email.utils.parseaddr(f["from"])[1].lower() != owner or not f["t"] > rec["t"]:
        return False
    if not {"DRAFT", "SENT"} & set(f.get("labels") or []):
        return False
    r = route(f["subject"])
    if r:
        return GROUP.get(r[1]) == reader
    return bool(_REPLY_RE.match(f["subject"]))


def _search_meta(q, rec, cache):
    """Metadata of up to 10 messages matching q, other than rec's own message; one search per query per run."""
    if q not in cache:
        found = []
        page = gmail_api._api_retry("GET", "/messages", {"q": q, "maxResults": 10})
        for m in (page.get("messages") or [])[:10]:
            if m.get("id") == rec["message_id"]:
                continue
            msg = gmail_api._api_retry("GET", f"/messages/{m['id']}", {"format": "metadata", "metadataHeaders": _META})
            found.append(_msg_meta(msg) | {"id": m["id"]})
        cache[q] = found
    return cache[q]


def _has_reply(rec, label, reader, cache, owner):
    """A later message about the same topic from the reader: a tagged note the reader wrote, or any "Re:" subject."""
    topic = _topic(rec["subject"], label)
    if not topic:
        return None
    for f in _search_meta(f'subject:"{topic}"', rec, cache):
        if _from_reader(f, rec, reader, owner):
            return f["id"]
    return None


_ABSORBED_WORDS = re.compile(r"\b(trash(?:ed)?|archiv(?:ed|e)|delet(?:ed|e)|absorb(?:ed)?|done|handled|processed|cleared|read and)\b", re.I)
_HOLD_WORDS = re.compile(r"\b(hold(?:s|ing)?|held|keep(?:s|ing)?|kept|waits?|waiting|pending|not yet|on purpose|still open|leave|leaving)\b", re.I)


def _naming_lines(msg_id, did):
    """The text lines of message msg_id that hold the draft ID (full read, plain text parts)."""
    msg = gmail_api._api_retry("GET", f"/messages/{msg_id}", {"format": "full"})
    stack, lines = [msg.get("payload") or {}], []
    while stack:
        part = stack.pop()
        stack.extend(part.get("parts") or [])
        data = (part.get("body") or {}).get("data")
        if data and part.get("mimeType", "").startswith("text/"):
            try:
                text = gmail_api.b64u_decode(data).decode("utf-8", "replace")
            except Exception:
                continue
            lines += [ln for ln in text.splitlines() if did in ln]
    return lines


def _done_note(rec, reader, cache, owner):
    """A later message from the reader that names this draft's ID as done ("trashed r-123"). Naming an ID is not absorption: a line that
    says the reader is holding it, or waiting on something, is not proof (Hatch's 5:52 PM note named two it kept on purpose)."""
    did = rec["draft_id"]
    if not re.fullmatch(r"r-?\d{6,}", did or ""):
        return None
    for f in _search_meta(f'"{did}"', rec, cache):
        if not _from_reader(f, rec, reader, owner):
            continue
        for ln in _naming_lines(f["id"], did):
            if _ABSORBED_WORDS.search(ln) and not _HOLD_WORDS.search(ln):
                return f["id"]
    return None


def proof_of_absorption(rec, reader, label, cache, owner, records):
    """-> text saying how the READER's absorption is proven, or None. Cheapest first; see the sweep section's header."""
    if LABEL_CC_PROCESSED in rec["labels"]:
        return "absorbed (carries Label_32)"
    if {rec["draft_id"], rec["message_id"]} & records.get(reader, set()):
        return f"absorbed (ID in the {reader} published read record)"
    reply = _has_reply(rec, label, reader, cache, owner)
    if reply:
        return f"answered (reply message {reply})"
    done = _done_note(rec, reader, cache, owner)
    if done:
        return f"done-note names it (message {done})"
    return None


def decide(rec, processed, now, cache, owner, mine=None, records=None):
    """-> (action, category, reason). action: delete | keep | other (not a fleet draft; never touched).
    A "keep" whose category ends in "[unabsorbed]" is a note whose reader has not been shown to have absorbed it,
    or an inbound note of ours that we have not handled."""
    mine = my_names() if mine is None else mine
    records = records or {}
    kind, label = classify(rec["subject"], mine)
    age = now - rec["t"]
    ids = {rec["draft_id"], rec["message_id"]}
    handled = bool(ids & processed) or LABEL_CC_PROCESSED in rec["labels"]
    r = route(rec["subject"])
    reader = GROUP.get(r[2]) if r else None
    if kind is None and r:
        kind = "relay"  # between two other parties (Hatch and the tower): NX-01 sweeps it once its reader has absorbed it
        label = ("Re: " if r[3] else "") + r[0]
    if kind is None:
        if ids & processed and age > INBOUND_MIN_AGE and _signed_hatch(rec["draft_id"]):
            kind, label = "inbound", "untagged H-7CH"
        else:
            return "other", None, "no fleet tag"
    outside = sorted({a for a in rec["recipients"] if a.lower() != owner})
    if outside:
        return "keep", label, "addressed outside the mailbox owner's own address: " + ", ".join(outside)
    if kind == "inbound":
        if age <= INBOUND_MIN_AGE:
            return "keep", label, "under 2 hours old"
        if handled:
            return "delete", label, "handled (ID in processed file or Label_32), over 2 hours old"
        return "keep", (label + " [unabsorbed]" if age > OUTBOUND_MIN_AGE else label), "not handled yet"
    if age <= INBOUND_MIN_AGE:
        return "keep", label, "under 2 hours old"
    read_recorded = bool({rec["draft_id"], rec["message_id"]} & records.get(reader, set()))
    if read_recorded:
        return "delete", label, f"absorbed (ID in the {reader} published read record), over 2 hours old"
    if age <= OUTBOUND_MIN_AGE:
        return "keep", label, "under 24 hours old"
    proof = proof_of_absorption(rec, reader, label, cache, owner, records)
    if proof:
        return "delete", label, f"{proof}, over 24 hours old"
    unabsorbed = label + " [unabsorbed]"
    return "keep", unabsorbed, f"absorption not verified (reader {reader}: no Label_32, no published record entry, no reply, no done-note): kept"


def label_absorbed(recs, processed, mine, apply):
    """The reader's half of the shared signal: give Label_31 + Label_32 to every draft addressed to us whose ID is in our
    processed file and that lacks Label_32. Updates rec["labels"] so the same pass sees it. Returns how many were labelled."""
    n = 0
    for r in recs:
        kind, _ = classify(r["subject"], mine)
        if kind != "inbound" or LABEL_CC_PROCESSED in r["labels"] or not ({r["draft_id"], r["message_id"]} & processed):
            continue
        if apply:
            gmail_api._api_retry_post(f"/messages/{r['message_id']}/modify",
                                      {"addLabelIds": [LABEL_AGENT_NOTES, LABEL_CC_PROCESSED]})
            r["labels"] = list(r["labels"]) + [x for x in (LABEL_AGENT_NOTES, LABEL_CC_PROCESSED) if x not in r["labels"]]
        n += 1
    return n


def _archive(did, mid, rec, sweep_dir, now):
    d = gmail_api._api_retry("GET", f"/drafts/{did}", {"format": "raw"})
    os.makedirs(sweep_dir, mode=0o700, exist_ok=True)
    os.chmod(sweep_dir, 0o700)  # the archive holds raw mail: owner-only
    path = os.path.join(sweep_dir, time.strftime("%Y-%m-%d", time.localtime(now)) + ".jsonl")
    line = json.dumps({"draft_id": did, "message_id": mid, "subject": rec["subject"], "date": rec["date"],
                       "raw": (d.get("message") or {}).get("raw", "")})
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_records(paths=None):
    """{reader party: set of IDs}, preferring origin/main and falling back to local files."""
    return _published_records(READER_RECORDS if paths is None else paths)


def write_status(path, now, recs, fleet, records, paths, sources=None, files_waiting=None):
    """draft-sweep-status.json: what the hub digest reads. Fleet notes kept without proof, with their pair and time; no bodies.
    files_waiting: notes kept because their attached files are not saved yet (id, file count, age; never file names)."""
    sources = sources or {}
    unproven = []
    for r, action, label, reason in fleet:
        if action == "keep" and reason.startswith(("absorption not verified", "not handled yet")):
            p = parties(r["subject"])
            unproven.append({"id": r["draft_id"], "pair": p[0] if p else label, "t": int(r["t"]), "age_h": round((now - r["t"]) / 3600, 1)})
    waiting = [{"id": r["draft_id"], "files": n, "t": int(r["t"]), "age_h": round((now - r["t"]) / 3600, 1)}
               for r, n in (files_waiting or [])]
    doc = {"at": int(now), "drafts": len(recs), "fleet": len(fleet), "unproven": unproven, "files_waiting": waiting,
           "records": {k: {"path": paths.get(k, ""), "source": sources.get(k, "unknown"), "ids": len(v)}
                       for k, v in records.items()}}
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        os.replace(tmp, path)
    except OSError:
        pass


def sweep(processed_path, log, apply=False, now=None, sweep_dir=None, out=None, owner=None, mine=None, reader_records=None,
          status_path=None, files_saved_path=None, meta_cache_path=None):
    out = out or sys.stdout
    meta_cache_path = DRAFT_META_CACHE if meta_cache_path is None else meta_cache_path
    files_saved_path = FILES_SAVED if files_saved_path is None else files_saved_path
    # The mailbox owner is read from the account once per run, never written into this public repo. If the lookup
    # fails the GmailError ends the sweep before anything is listed or deleted.
    owner = (owner or gmail_api.api("GET", "/profile")["emailAddress"]).lower()
    now = time.time() if now is None else now
    sweep_dir = sweep_dir or SWEEP_DIR
    mine = my_names() if mine is None else mine
    paths = processed_path if isinstance(processed_path, (list, tuple)) else [processed_path]
    processed = set().union(*(_read_processed(x) for x in paths))
    recs, meta_entries = _collect_meta(_list_all_drafts(), now, meta_cache_path)
    cache = {}
    paths = READER_RECORDS if reader_records is None else reader_records
    records, record_sources = load_records(paths)
    labelled = label_absorbed(recs, processed, mine, apply)
    _save_meta_cache(meta_cache_path, meta_entries)
    rows = [(r,) + decide(r, processed, now, cache, owner, mine, records) for r in recs]
    rows, files_waiting = _gate_files(rows, files_saved_path, log)
    by_tag = {}
    for r, action, label, reason in rows:
        if action != "other":
            by_tag.setdefault(label, {"delete": 0, "keep": 0})[action] += 1
    others = sum(1 for row in rows if row[1] == "other")
    fleet = [row for row in rows if row[1] != "other"]
    dels = [row for row in fleet if row[1] == "delete"]
    deleted = 0
    if apply:
        for r, _, label, reason in dels:
            try:
                _archive(r["draft_id"], r["message_id"], r, sweep_dir, now)
            except (OSError, gmail_api.GmailError) as e:
                log.write(f"sweep: NOT deleting {r['draft_id']}: archive failed: {e}")
                continue
            try:
                gmail_api.draft_delete(r["draft_id"])
            except gmail_api.GmailError as e:
                if " 404 " not in str(e):
                    raise
            deleted += 1
            log.write(f"sweep: deleted {r['draft_id']} [{label}] {r['subject']!r}: {reason}")
    mode = "APPLIED" if apply else "DRY RUN"
    unabsorbed = sum(1 for row in fleet if row[1] == "keep" and row[2].endswith("[unabsorbed]"))
    if apply and status_path:
        write_status(status_path, now, recs, fleet, records, paths, record_sources, files_waiting)
    print(f"draft sweep ({mode}): {len(recs)} drafts, {len(fleet)} fleet notes, {others} not fleet notes (never touched)", file=out)
    for label in sorted(by_tag):
        print(f"  {label}: {by_tag[label]['delete'] + by_tag[label]['keep']} (delete {by_tag[label]['delete']}, keep {by_tag[label]['keep']})", file=out)
    if fleet:
        oldest = min(fleet, key=lambda row: row[0]["t"])[0]
        print(f"  oldest fleet draft: {oldest['date'] or time.ctime(oldest['t'])}", file=out)
    verb = "deleted" if apply else "would delete"
    print(f"  {verb}: {deleted if apply else len(dels)}", file=out)
    for r, action, label, reason in fleet:
        if action == "delete":
            print(f"  {'deleted' if apply else 'would delete'} {r['draft_id']} {label} {r['subject'][:70]!r}: {reason}", file=out)
    for r, action, label, reason in fleet:
        if action == "keep":
            print(f"  keep {r['draft_id']} {label} {r['subject'][:70]!r}: {reason}", file=out)
    print(f"  not fleet notes remaining: {others}", file=out)
    print(f"  labelled absorbed this pass ({'applied' if apply else 'would label'}): {labelled}", file=out)
    print(f"  unabsorbed older than 24 h (every pair): {unabsorbed}", file=out)
    print(f"  files waiting for NX-01 to save: {len(files_waiting)}", file=out)
    log.write(f"sweep {mode}: {len(recs)} drafts, {len(fleet)} fleet, {len(dels)} to delete, {deleted} deleted, {others} other, "
              f"{labelled} labelled, {unabsorbed} unabsorbed over 24 h, {len(files_waiting)} files waiting")
    return {"drafts": len(recs), "fleet": len(fleet), "deleted": deleted, "would_delete": len(dels), "other": others,
            "labelled": labelled, "unabsorbed_old": unabsorbed, "files_waiting": len(files_waiting)}


class PublishReadError(Exception):
    """A safe-to-display error from validating or publishing a tower read record."""


HEARTBEAT_LINE_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d [A-Za-z0-9_.-]+ up_hours=\d+ lanes=\d+ mem_free_mb=\d+(?: idle_min=\d+)?")


def publish_file(heartbeat_file, repo_path):
    """Publish a machine heartbeat file (machine_heartbeat.py) the way the read record goes up. Refuses any file whose
    content is not exactly one heartbeat line."""
    return publish_read(heartbeat_file, repo_path, heartbeat=True)


def publish_lanes(lanes_file, repo_path):
    """Publish this machine's lane list (lane_board.py export-lanes) the way the heartbeat goes up. Refuses a file that
    lane_board_machines.validate_lane_file() does not accept, and any path but the one the board reads."""
    return publish_read(lanes_file, repo_path, lanes=True)


def publish_read(processed_file, repo_path, heartbeat=False, lanes=False):
    """Publish an IDs-only record to the workspace repository's main branch when it has changed."""
    parts = repo_path.split("/")
    if not repo_path or repo_path.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise PublishReadError("repo path must be a relative file path")
    try:
        with open(processed_file, "rb") as f:
            content = f.read()
        text = content.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise PublishReadError(f"cannot read processed file: {e}") from e
    lines = text.splitlines()
    if lanes:
        try:
            import lane_board_machines as lbm
        except ImportError:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            try:
                import lane_board_machines as lbm
            except ImportError as e:
                raise PublishReadError("lane_board_machines.py is not installed beside notes_check.py") from e
        if repo_path != lbm.LIST_PATH:
            raise PublishReadError(f"a lane list goes only to {lbm.LIST_PATH}")
        try:
            lbm.validate_lane_file(text)
        except lbm.LaneListError as e:
            raise PublishReadError(f"the file is not a lane list: {e}") from e
    elif heartbeat:
        if len(lines) != 1 or not HEARTBEAT_LINE_RE.fullmatch(lines[0]):
            raise PublishReadError("the file is not exactly one heartbeat line")
    else:
        for number, line in enumerate(lines, start=1):
            if not READ_RECORD_ID_RE.fullmatch(line):
                raise PublishReadError(f"line {number} is not a draft or message ID")

    encoded_path = quote(repo_path, safe="/")
    endpoint = f"repos/TortoiseWolfe/workspace/contents/{encoded_path}"

    def gh_api(args):
        try:
            result = subprocess.run(["gh", "api", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    timeout=30, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            raise PublishReadError(f"gh api could not run: {e}") from e
        if result.returncode:
            if b"404" in result.stderr or b"404" in result.stdout:
                return None
            raise PublishReadError(f"gh api failed (exit {result.returncode})")
        return result.stdout

    current = gh_api(["-X", "GET", f"{endpoint}?ref=main"])
    sha = None
    if current is not None:
        try:
            remote = json.loads(current)
            remote_content = base64.b64decode("".join((remote["content"] or "").split()))
            sha = remote["sha"]
        except (KeyError, TypeError, ValueError) as e:
            raise PublishReadError("gh api returned an invalid existing file record") from e
        if remote_content == content:
            return len(lines), False

    request = [
        "-X", "PUT", endpoint,
        "-f", ("message=Tower lane list" if lanes else "message=Tower heartbeat line" if heartbeat
               else f"message=Tower read record: {len(lines)} ids"),
        "-f", f"content={base64.b64encode(content).decode('ascii')}",
        "-f", "branch=main",
    ]
    if sha:
        request.extend(["-f", f"sha={sha}"])
    gh_api(request)
    return len(lines), True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check for new notes from Hatch and the second tower.")
    parser.add_argument("--processed", action="append", default=None,
                        help="Path to a processed IDs file (repeat for several). Default: agent-notes-processed.txt and any peer-*processed*.txt in ~/.claude/state")
    parser.add_argument("--log", default=os.path.expanduser("~/.claude/state/notes-check.log"),
                        help="Path to log file")
    parser.add_argument("--sweep", action="store_true",
                        help="Delete handled fleet-note drafts (dry run unless --apply); prints counts, never note bodies")
    parser.add_argument("--apply", action="store_true", help="With --sweep: really delete")
    parser.add_argument("--poll", action="store_true",
                        help="Print one line: NEW <ids> or NONE (the muse_poll check, without a model). A Gmail failure exits 1 with the reason on stderr and prints neither")
    parser.add_argument("--reader-record", action="append", default=None, metavar="PARTY=PATH",
                        help="With --sweep: a reader's published read record (draft or message IDs, one per line); repeat for several. "
                             "Default: NCC-74656=~/repos/hub/tower/peer-notes-processed.txt")
    parser.add_argument("--publish-read", nargs=2, metavar=("PROCESSED_FILE", "REPO_PATH"),
                        help="Publish an IDs-only read record to the workspace repository's main branch")
    parser.add_argument("--publish-file", nargs=2, metavar=("HEARTBEAT_FILE", "REPO_PATH"),
                        help="Publish a one-line machine heartbeat file to the workspace repository's main branch; refuses anything else")
    parser.add_argument("--publish-lanes", nargs=2, metavar=("LANES_FILE", "REPO_PATH"),
                        help="Publish this machine's lane list (lane_board.py export-lanes) to the workspace repository's main branch; "
                             "refuses anything lane_board_machines.py does not accept")
    parser.add_argument("--files-saved", metavar="ID",
                        help="Record that the files attached to this note (its draft id or message id) are saved, so --sweep may delete it. "
                             "NX-01 runs this after it pulls the files into a release")
    parser.add_argument("--where", default="", help="With --files-saved: where the files went (one line, kept in the record)")
    parser.add_argument("--files-saved-file", default=None, metavar="PATH",
                        help="The files-saved record for --files-saved and --sweep. Default: ~/.claude/state/note-files-saved.txt")
    args = parser.parse_args(argv)
    if args.files_saved:
        try:
            added = record_files_saved(os.path.expanduser(args.files_saved_file or FILES_SAVED), args.files_saved, args.where)
        except ValueError as e:
            print(f"files-saved: {e}", file=sys.stderr)
            return 1
        print(f"files-saved: {args.files_saved} {'recorded' if added else 'was already recorded'}")
        return 0
    if args.publish_file:
        try:
            count, changed = publish_file(*args.publish_file)
        except PublishReadError as e:
            print(f"publish-file: {e}", file=sys.stderr)
            return 1
        print(f"heartbeat {'published' if changed else 'unchanged'}")
        return 0
    if args.publish_lanes:
        try:
            count, changed = publish_lanes(*args.publish_lanes)
        except PublishReadError as e:
            print(f"publish-lanes: {e}", file=sys.stderr)
            return 1
        print(f"lane list {'published' if changed else 'unchanged'}")
        return 0
    if args.publish_read:
        try:
            count, changed = publish_read(*args.publish_read)
        except PublishReadError as e:
            print(f"publish-read: {e}", file=sys.stderr)
            return 1
        print(f"read record {'published' if changed else 'unchanged'}: {count} ids")
        return 0
    if not args.processed:
        state = os.path.expanduser("~/.claude/state")
        args.processed = [os.path.join(state, "agent-notes-processed.txt")] + sorted(glob.glob(os.path.join(state, "peer-*processed*.txt")))
    log = Logger(args.log)
    try:
        if args.sweep:
            lock = None
            if args.apply:
                state_dir = os.path.expanduser("~/.claude/state")
                os.makedirs(state_dir, exist_ok=True)
                lock = open(os.path.join(state_dir, "draft-sweep.lock"), "w")
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    return 0  # another sweep is running
            rr = None
            if args.reader_record:
                rr = dict(READER_RECORDS)
                for item in args.reader_record:
                    party, _, path = item.partition("=")
                    rr[party] = os.path.expanduser(path)
            sweep(args.processed, log, apply=args.apply, reader_records=rr, status_path=STATUS_FILE,
                  files_saved_path=os.path.expanduser(args.files_saved_file) if args.files_saved_file else None)
            return 0
        check_notes(args.processed[0], log, poll=args.poll)
        return 0
    except gmail_api.GmailError as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

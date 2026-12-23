#!/usr/bin/env python3
"""Post one reply in a Nextcloud Talk room on Jonathan's typed word, then read it back, without ever showing credentials. | Use when: a Talk reply Jonathan approved has to go into a co-op room (the Talk side of deck_write.py comment); never without his typed word.

    talk_post.py --env <env file> --prefix NEXTCLOUD_PROD --room <token> [--reply-to <message id>] \\
                 --text-file <path> --on-word "<Jonathan's typed words, quoted>" [--approval <id>] [--dry-run]

Steps, in this order:
    1. No --on-word, or an empty one: refuse, make no request. Posting in Talk happens only on Jonathan's typed word, and the
       quote goes in the write log (talk-post-log.tsv in ~/.claude/state: time, result, room, reply-to, message id, quote,
       reason; never the message text).
    2. email_voice_check.py --stdin --chat --strict on the text (the same gate as the deck_write.py comment action). On FAIL
       no request is made and the exit is non-zero.
    3. POST /ocs/v2.php/apps/spreed/api/v1/chat/<token> with {"message", "replyTo"} (OCS-APIRequest: true, JSON).
    4. Read back. The answer must hold the new message id and the same text, and the room's recent messages must hold that id
       with that text (and the parent id when --reply-to was given). All of it true prints one line:
           POSTED <id> https://<host>/call/<token>#message_<id>
       Anything else prints NOT PROVEN, exits 4 and must be checked in the room by hand, never posted again.
    --approval <id>: the text is words Jonathan approved word for word (approved_text.py add). Step 2 then runs
       email_voice_check.py with --approved <id> --dest talk:<room>: a record that holds for this exact text, this room, once, and is backed by
       a message a person typed, passes; anything else gets the full check. The id goes in the log row (8th column). After POSTED the record is
       spent (mark-used); when the post left but the read-back failed it is spent too (the message may be out, so it must not go twice).
    5. --dry-run does steps 1 and 2, prints the request it would send (no credential, no host) and makes no request and no log.

Exit codes: 0 posted and read back; 1 refused or failed before anything left (voice FAIL, no --on-word, HTTP 4xx or 503);
4 the server took the message, or may have, and the read-back failed or does not show it.

Route: the same as deck_write.py. Credentials are <PREFIX>_URL, <PREFIX>_USER and <PREFIX>_PASS in the env file, read inside this
process by deck_board.read_env; they are never printed or put on a command line. (talk_room.py gets the same account through
digital-clones/bin/pull_channels.py load_creds(); this script keeps to the env-file route so the two writers share one loader.)
Only the OCS API is used (the nextcloud guard allows it): no SQL, no direct storage. Standard library only.
TALK_STATE_DIR overrides ~/.claude/state (tests use it).
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from deck_board import NoRedirect, read_env  # noqa: E402

CHAT = "/ocs/v2.php/apps/spreed/api/v1/chat/{token}"
DEFAULT_PREFIX = "NEXTCLOUD_PROD"
EXIT_UNPROVEN = 4
MAYBE_TAKEN = (500, 502, 504)   # answers to a POST that do not say it was refused
HISTORY_LIMIT = 50
LOG_FIELD_MAX = 300
TOKEN_RE = re.compile(r"^[A-Za-z0-9]{4,32}$")


class Mismatch(Exception):
    """The read-back does not show the message."""


class MaybeTaken(Exception):
    """The POST got an answer that does not say whether the server took it."""


def short(text, n=LOG_FIELD_MAX):
    return "".join(" " if ch in "\t\r\n" else ch for ch in str(text))[:n]


def state_dir():
    return Path(os.environ.get("TALK_STATE_DIR") or Path.home() / ".claude" / "state")


def write_log(result, room, reply_to, message_id, on_word, reason="", approval=None):
    path = state_dir() / "talk-post-log.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    row = [datetime.now(timezone.utc).isoformat(timespec="seconds"), result, room or "-", reply_to or "-",
           message_id or "-", short(on_word or ""), short(reason, 120)]
    if approval:
        row.append("approval=" + short(approval, 40))
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\t".join(str(x) for x in row) + "\n")


def require_chat_voice(text, approval=None, room=None):
    checker = os.path.join(os.path.dirname(os.path.abspath(__file__)), "email_voice_check.py")
    cmd = [sys.executable, checker, "--stdin", "--chat", "--strict"]
    if approval:
        cmd += ["--approved", approval, "--dest", f"talk:{room}"]
    result = subprocess.run(cmd,
                            input=text, capture_output=True, text=True, check=False)
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode:
        raise SystemExit("talk_post: the text failed the chat voice check; no request was made")


def spend_approval(approval, message_id):
    """Spend the approval record once the message is out (or may be). A failure here never undoes the post; it is said on stderr."""
    if not approval:
        return
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import approved_text
        why = approved_text.mark_used(approval, message_id)
    except Exception as e:
        why = f"{type(e).__name__}: {e}"
    if why:
        print(f"talk_post: the approval {approval} could not be marked used ({short(why)}); mark it by hand: "
              f"approved_text.py mark-used {approval} {message_id}", file=sys.stderr)


def call(c, method, path, body=None):
    """One OCS request. Returns the parsed JSON. A refusal (4xx, 503) exits 1; a 500, 502 or 504 on a write raises MaybeTaken."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(c["URL"].rstrip("/") + path, data=data, method=method, headers={
        "OCS-APIRequest": "true", "Accept": "application/json", "Content-Type": "application/json",
        "Authorization": "Basic " + base64.b64encode(f"{c['USER']}:{c['PASS']}".encode()).decode()})
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        if method != "GET" and e.code in MAYBE_TAKEN:
            raise MaybeTaken(f"{method} chat: HTTP {e.code}") from None
        raise SystemExit(f"talk_post: {method} chat: HTTP {e.code}") from None


def data_of(answer):
    try:
        return answer["ocs"]["data"]
    except (KeyError, TypeError):
        return None


def check_posted(c, token, text, reply_to, answer):
    """Returns the new message id, or raises Mismatch. Proof is the answer AND the room's own recent messages."""
    msg = data_of(answer)
    if not isinstance(msg, dict) or "id" not in msg:
        raise Mismatch("the answer holds no message id")
    mid = msg["id"]
    if str(msg.get("message", "")).strip() != text.strip():
        raise Mismatch("the answer's text is not the text sent")
    path = CHAT.format(token=token) + "?" + urllib.parse.urlencode(
        {"lookIntoFuture": 0, "limit": HISTORY_LIMIT, "setReadMarker": 0})
    rows = data_of(call(c, "GET", path))
    if not isinstance(rows, list):
        raise Mismatch("the room's recent messages could not be read")
    seen = next((r for r in rows if isinstance(r, dict) and r.get("id") == mid), None)
    if seen is None:
        raise Mismatch(f"message {mid} is not in the room's recent messages")
    if str(seen.get("message", "")).strip() != text.strip():
        raise Mismatch(f"message {mid} in the room reads differently from the text sent")
    if reply_to is not None:
        parent = seen.get("parent")
        if not isinstance(parent, dict) or parent.get("id") != reply_to:
            raise Mismatch(f"message {mid} is not a reply to {reply_to}")
    return mid


def build_parser():
    ap = argparse.ArgumentParser(prog="talk_post.py")
    ap.add_argument("--env", required=True)
    ap.add_argument("--prefix", default=DEFAULT_PREFIX)
    ap.add_argument("--room", required=True, help="the room token (the last part of /call/<token>)")
    ap.add_argument("--reply-to", type=int, default=None, help="the id of the message this answers")
    ap.add_argument("--text-file", required=True)
    ap.add_argument("--on-word", default="", help="Jonathan's typed words that approve this post, quoted")
    ap.add_argument("--approval", default=None, help="the id of an approved_text.py record for exactly this text and this room")
    ap.add_argument("--dry-run", action="store_true", help="steps 1 and 2 only; print the request, send nothing, log nothing")
    return ap


def main(argv=None):
    a = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    if not TOKEN_RE.match(a.room):
        raise SystemExit("talk_post: --room must be the room token (letters and digits only)")
    if not a.on_word.strip():
        write_log("refused", a.room, a.reply_to, None, "", "no --on-word", approval=a.approval)
        raise SystemExit("talk_post: --on-word is required: posting in Talk happens only on Jonathan's typed word; no request was made")
    try:
        text = Path(a.text_file).read_text(encoding="utf-8").strip()
    except OSError as e:
        raise SystemExit(f"talk_post: cannot read --text-file: {e.strerror}") from None
    if not text:
        raise SystemExit("talk_post: the text file is empty; no request was made")
    try:
        require_chat_voice(text, a.approval, a.room)
    except SystemExit:
        if not a.dry_run:
            write_log("refused", a.room, a.reply_to, None, a.on_word, "chat voice check failed", approval=a.approval)
        raise
    body = {"message": text}
    if a.reply_to is not None:
        body["replyTo"] = a.reply_to
    if a.dry_run:
        print(f"dry run: would POST {CHAT.format(token=a.room)} (OCS-APIRequest: true, JSON) with "
              + json.dumps(body, ensure_ascii=False) + "; no request made, nothing logged")
        return 0

    took = False
    try:
        c = read_env(a.env, a.prefix)
        # Only this one request is wrapped, the way deck_write.change() does it: a refusal (call's SystemExit: 4xx, 503) means nothing
        # was written; anything else, a timeout, a dropped connection, an answer that is not JSON or MaybeTaken, may have come after
        # the server took the message, so the visit ends as NOT PROVEN and the approval is used up (issue 551).
        try:
            answer = call(c, "POST", CHAT.format(token=a.room), body)
        except SystemExit:
            raise
        except BaseException:
            took = True
            raise
        took = True
        mid = check_posted(c, a.room, text, a.reply_to, answer)
    except Mismatch as e:
        write_log("unproven", a.room, a.reply_to, None, a.on_word, str(e), approval=a.approval)
        spend_approval(a.approval, "unproven")
        print(f"talk_post: NOT PROVEN: {short(e)}. Check the room by hand and do not post it again.", file=sys.stderr)
        print("NOT PROVEN")
        return EXIT_UNPROVEN
    except SystemExit as stop:
        reason = stop.code if isinstance(stop.code, str) else f"exit {stop.code}"
        if took:   # the POST went out, then the read-back stopped
            write_log("unproven", a.room, a.reply_to, None, a.on_word, reason, approval=a.approval)
            spend_approval(a.approval, "unproven")
            print(f"talk_post: NOT PROVEN: the message was sent, then: {short(reason)}. Check the room by hand and do not post it again.",
                  file=sys.stderr)
            print("NOT PROVEN")
            return EXIT_UNPROVEN
        write_log("failed", a.room, a.reply_to, None, a.on_word, reason, approval=a.approval)
        raise
    except Exception as e:   # a timeout, a dropped connection, a bad answer
        what = f"{type(e).__name__}: {e}"
        if took:
            write_log("unproven", a.room, a.reply_to, None, a.on_word, what, approval=a.approval)
            spend_approval(a.approval, "unproven")
            print(f"talk_post: NOT PROVEN: a request left and the answer never said how it ended ({short(what)}). "
                  f"Check the room by hand and do not post it again.", file=sys.stderr)
            print("NOT PROVEN")
            return EXIT_UNPROVEN
        write_log("failed", a.room, a.reply_to, None, a.on_word, what, approval=a.approval)
        raise SystemExit(f"talk_post: failed before anything was sent: {short(what)}") from None
    write_log("posted", a.room, a.reply_to, mid, a.on_word, approval=a.approval)
    spend_approval(a.approval, mid)
    host = urllib.parse.urlparse(c["URL"]).netloc
    print(f"POSTED {mid} https://{host}/call/{a.room}#message_{mid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

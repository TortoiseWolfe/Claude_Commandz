#!/usr/bin/env python3
"""Read-only view of a Nextcloud Deck board: stacks and cards, never credentials.

    deck_board.py --env <repo>/.env --prefix NEXTCLOUD_PROD --board <id> [--url URL] [--app deck|kanso]

The same output comes from the Kanso app when the switch says so (see app_of); deck_write.py follows the same switch.

Reads <PREFIX>_URL, <PREFIX>_USER and <PREFIX>_PASS from the env file inside this process; the
password is never printed, logged or put on a command line. GET requests only. Prints the board
title, then each stack with its cards: id, title, assignees, labels, due date, last change, and
the first 200 characters of the description.
A stack that is a done column gets " [done column]" on its header; a done or archived card gets
" | done" at the end of its line.
"""
import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def read_env(path, prefix):
    vals = {}
    with open(os.path.expanduser(path), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if k in (f"{prefix}_URL", f"{prefix}_USER", f"{prefix}_PASS"):
                vals[k[len(prefix) + 1:]] = v.strip().strip('"').strip("'")
    missing = [k for k in ("URL", "USER", "PASS") if not vals.get(k)]
    if missing:
        sys.exit(f"deck_board: {prefix}_{'/'.join(missing)} not set in the env file")
    return vals


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):   # never resend the auth header somewhere else
        return None


def get(base, user, pw, path):
    req = urllib.request.Request(base.rstrip("/") + path, headers={
        "OCS-APIRequest": "true", "Accept": "application/json",
        "Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()})
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None


def when(v):
    if not v:
        return ""
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%d")
        if isinstance(v, str) and len(v) > 10:
            try:   # an ISO due date with an offset is shown as its Eastern calendar day, the day the co-op means by it
                d = datetime.fromisoformat(v.replace("Z", "+00:00"))
                if d.tzinfo is not None:
                    return d.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
            except ValueError:
                pass
        return str(v)[:10]
    except Exception:
        return ""


def punch_steps(description):
    """Return checked/unchecked owner steps from the Markdown Punch list section only."""
    in_section = False
    found = False
    steps = []
    heading = re.compile(r"^\s{0,3}#{1,6}\s+Punch list(?:\s*[:,(\-—]\s*.*)?\s*$", re.I)
    step = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s*([^:]{1,40}):\s*(.+?)\s*$")
    for line in (description or "").splitlines():
        if heading.match(line):
            in_section, found = True, True
            continue
        if in_section and line.lstrip().startswith("#"):
            break
        if not in_section:
            continue
        match = step.match(line)
        if match:
            steps.append((match.group(1).lower() == "x", match.group(2).strip(), match.group(3).strip()))
    return steps if found else []


ASK_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*(?:\*\*|__)?\s*ASK FOR\s+([^*_\n]+)", re.I)


def asked_of(description):
    """The names in a card's "ASK FOR <NAME>" headings (the co-op rule for a card that needs someone), in order, each once."""
    names = []
    for line in (description or "").splitlines():
        m = ASK_HEADING.match(line)
        for part in re.split(r"\s+and\s+|[&,/+]", m.group(1), flags=re.I) if m else []:
            part = part.strip(" :.?!-")
            if re.fullmatch(r"[A-Za-z][A-Za-z'-]{1,20}", part):
                part = part.title() if part.isupper() or part.islower() else part
                if part not in names:
                    names.append(part)
    return names


NEXT_LINE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*|__)?Next(?:\s+step)?(?:\s*:\s*(?:\*\*|__)?|(?:\*\*|__)\s*:)\s*(.+?)\s*$", re.I)


def next_line(description):
    """The text of the first 'Next: ...' line of a card description (also '**Next:** ...' and '- Next: ...'), cut to 200 characters, else ''.
    Lanes keep a card's plan there, with its date; the hub digest reads it to tell a card that waits on a date from one that stalled."""
    for line in (description or "").splitlines():
        m = NEXT_LINE.match(line)
        if m:
            return " ".join(m.group(1).replace("**", "").replace("__", "").split())[:200]
    return ""


APPS = ("deck", "kanso")


def read_switch():
    """The one switch every board tool reads: ~/.claude/state/board-app.json, e.g. {"app": "kanso", "boards": {"2": 1}}.
    No file means Deck. A file that cannot be read stops the run, so a write never goes to the old app by accident."""
    path = os.environ.get("BOARD_APP_FILE") or os.path.join(os.path.expanduser("~"), ".claude", "state", "board-app.json")
    try:
        with open(path, encoding="utf-8") as f:
            switch = json.load(f)
        if not isinstance(switch, dict):
            raise ValueError("not an object")
        return switch
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        sys.exit(f"board switch {path} cannot be read ({type(e).__name__}); fix or remove it")


def app_of(flag=None):
    """Which board app: --app, then DECK_APP, then the switch file, then deck."""
    app = flag or os.environ.get("DECK_APP") or read_switch().get("app") or "deck"
    if app not in APPS:
        sys.exit(f"unknown board app {app!r}; use deck or kanso")
    return app


def board_for(app, board):
    """The board number to ask the app for. The switch file's "boards" maps a Deck board number to its Kanso board, so callers
    keep the numbers they know. With no list, the number is Kanso's own."""
    boards = read_switch().get("boards") if app == "kanso" else None
    if not boards:
        return board
    if str(board) not in boards:
        sys.exit(f"board {board} has no Kanso board in the switch file's \"boards\" list")
    return int(boards[str(board)])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", required=True)
    ap.add_argument("--prefix", default="NEXTCLOUD_PROD")
    ap.add_argument("--board", type=int, required=True)
    ap.add_argument("--url", help="override the base URL (e.g. a staging host)")
    ap.add_argument("--punch", action="store_true", help="print only the parsed Punch list steps under each card")
    ap.add_argument("--app", choices=APPS, help="which board app (default: DECK_APP, then the switch file, then deck)")
    a = ap.parse_args(argv)
    app = app_of(a.app)
    number = board_for(app, a.board)
    c = read_env(a.env, a.prefix)
    base = a.url or c["URL"]
    if app == "kanso":
        import kanso_api   # only when asked for, so Deck runs never depend on it
        st, board, stacks = kanso_api.read_board(base, c["USER"], c["PASS"], number)
        if st != 200:
            print(f"__DECK=error__ board {a.board} at {base}: HTTP {st}")
            return 1
    else:
        st, board = get(base, c["USER"], c["PASS"], f"/index.php/apps/deck/api/v1.1/boards/{number}")
        if st != 200:
            print(f"__DECK=error__ board {a.board} at {base}: HTTP {st}")
            return 1
        st, stacks = get(base, c["USER"], c["PASS"], f"/index.php/apps/deck/api/v1.1/boards/{number}/stacks")
        if st != 200:
            print(f"__DECK=error__ stacks: HTTP {st}")
            return 1
    n = sum(len(s.get("cards") or []) for s in stacks)
    print(f"__DECK=ok__ board {a.board} \"{board.get('title')}\" at {base}: {len(stacks)} stacks, {n} open cards")
    for s in sorted(stacks, key=lambda s: s.get("order", 0)):
        cards = s.get("cards") or []
        print(f"\n## {s.get('title')} ({len(cards)})" + (" [done column]" if s.get("isDoneColumn") else ""))
        for cd in sorted(cards, key=lambda x: x.get("order", 0)):
            who = ",".join((u.get("participant") or {}).get("uid", "?") for u in cd.get("assignedUsers") or [])
            labels = ",".join(l.get("title", "") for l in cd.get("labels") or [])
            description = cd.get("description") or ""
            desc = " ".join(description.split())[:200]
            owner = (cd.get("owner") or {}).get("uid", "") if isinstance(cd.get("owner"), dict) else cd.get("owner", "")
            print(f"- #{cd.get('id')} {cd.get('title')} | by {owner} | to {who or '-'} | {labels or '-'}"
                  f" | due {when(cd.get('duedate')) or '-'} | changed {when(cd.get('lastModified'))}"
                  + (" | done" if cd.get("done") or cd.get("archived") else ""))
            if a.punch:
                steps = punch_steps(description)
                if steps:
                    for done, step_owner, text in steps:
                        print(f"    punch: [{'x' if done else ' '}] {step_owner}: {text}")
                else:
                    print("    punch: none")
                for name in asked_of(description):
                    print(f"    ask: {name}")
                nxt = next_line(description)
                if nxt:
                    print(f"    next: {nxt}")
            elif desc:
                print(f"    {desc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

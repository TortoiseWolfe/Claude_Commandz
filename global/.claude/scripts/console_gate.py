#!/usr/bin/env python3
"""May this lane start on the Console API key, which is billed per use?
Use when: lane.sh, console_worker.sh or openclaw_dispatch.py is about to put a lane on the Console key.

  console_gate.py start --name N --dir D --prompt F     every rule (--prompt repeats; every file is checked)
  console_gate.py cap                                   only the money rules (cap set, today's spend under it)
  console_gate.py grant --pid N                         hold what is left of the cap for process N, print its --max-budget-usd

A hold covers the whole remainder, so while one headless session runs no other start gets the key. It ends with that process.

Exit 0 allowed, 1 refused with one line saying why. It fails closed: anything it cannot read is a refusal.
The no-AI list is not repeated here: lane.sh's no-AI wall refuses those folders for every engine and key.
Local files only: no network, no key, stdlib only.
"""
import argparse
import fcntl
import json
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import blocked_lanes  # noqa: E402  (which lane names and repos are client work)
import connector_need  # noqa: E402
import console_spend  # noqa: E402

COOP_NAME = re.compile(r"(^|-)coop(-|$)|^cd(-|$)", re.I)
COOP_REPO = re.compile(r"^(CD|Chattanooga-Digital.*|cd-.*|Eduity.*)$", re.I)
COOP_WORDS = re.compile(r"\bco[- ]?op\b|chattanooga[.\- ]?digital|\bcd[- ](hubzilla|nextcloud|civicrm|status|stack)\b"
                        r"|meetings/chattanooga|\beduity\b|\bhubzilla\b", re.I)
# The same two tests as mail_lane() in lane.sh.
MAIL_HEADER = re.compile(r"^# *absorb lane:", re.I | re.M)
MAIL_WORDS = re.compile(r"\b(draft|redraft|answer|reply|respond|proof-?\s?read|polish)[a-z]*\b[^.?!\n]{0,60}\be-?mails?\b"
                        r"|\be-?mails?\b[^.?!\n]{0,30}\b(draft|reply|replies|thread)\b", re.I)
# Wider than lane.sh's on purpose: here a wrong "mail" costs a subscription turn, a wrong "not mail" puts his mail on the key.
MAIL_ACTS = re.compile(r"\b(check|read|search|send|write|find|forward|triage|sort|summari[sz]e|go(es|ing)? through)[a-z]*\b"
                       r"[^.?!\n]{0,60}\b(e-?mails?|inbox)\b", re.I)
# Not \b on the outside: "_" counts as a word character, so STRIPE_SECRET_KEY would get through.
SECRET_WORDS = re.compile(r"(?<![A-Za-z0-9])(secrets?|tokens?|passwords?|credentials?|api[ _-]?keys?|signing[ _-]?keys?|private[ _-]?keys?"
                          r"|rotat(e|es|ed|ing|ion)|sealed|service[ _-]?role)(?![A-Za-z0-9])|\.env\b", re.I)


def repo_of(folder, h):
    """The repo a folder belongs to: the first part under ~/repos, a worktree's "--topic" cut off. '' outside ~/repos."""
    repos = os.path.realpath(os.path.join(h, "repos"))
    rel = os.path.relpath(os.path.realpath(folder), repos).split(os.sep)
    if rel[0] in ("..", "."):
        return ""
    if rel[0] == ".worktrees":
        rel = rel[1:] or [""]
    return rel[0].split("--")[0]


def client_list(h):
    """Folders from ~/repos/hub/client-repos.txt, or None when it cannot be read."""
    try:
        with open(os.path.join(h, "repos", "hub", "client-repos.txt"), encoding="utf-8") as f:
            lines = [x.strip() for x in f]
    except (OSError, UnicodeError):
        return None
    out = [os.path.join(h, x[2:]) if x.startswith("~/") else x for x in lines if x and not x.startswith("#")]
    return out or None


def holds(folder, path):
    """True when `folder` is `path` or one of its parents."""
    real = os.path.realpath(folder).rstrip(os.sep) + os.sep
    return (os.path.realpath(path) + os.sep).startswith(real)


def coop_reason(name, folders, text, h):
    if COOP_NAME.search(name):
        return "co-op work (the lane's name)"
    if any(COOP_REPO.match(repo_of(f, h)) or "/meetings/chattanooga" in os.path.realpath(f) for f in folders):
        return "co-op work (one of the lane's folders)"
    # A parent of everything (the home folder, ~/repos, all the worktrees, all the meetings) holds co-op and client files too.
    if any(holds(f, os.path.join(h, *rel)) for f in folders for rel in (("repos",), ("repos", ".worktrees"), ("meetings",))):
        return "co-op work (one of the lane's folders holds every repo, worktree or meeting, the co-op's among them)"
    m = COOP_WORDS.search(text)
    return "co-op work (the prompt says %r)" % m.group(0) if m else None


def mail_reason(name, text):
    if name.endswith("-mail") or MAIL_HEADER.search(text) or MAIL_WORDS.search(text) or connector_need.unnegated(MAIL_ACTS, text):
        return "a mail lane"
    need = connector_need.need(text)   # asked for by hand (--console) too: a job that signs in does not go on the key
    return "it has to sign in to Gmail, Calendar or Drive (the prompt says %r)" % need if need else None


def client_folder(folder, listed, names, h):
    real = os.path.realpath(folder)
    return (repo_of(folder, h) in names
            or any(holds(p, real) or holds(real, p) for p in listed))   # inside a client's folder, or a parent of one


def secret_reason(name, folders, text, h):
    listed = client_list(h)
    if listed is None:
        return "cannot check client work: ~/repos/hub/client-repos.txt is missing or unreadable"
    names = {os.path.basename(p.rstrip("/")) for p in listed}
    client = (any(blocked_lanes.is_client(name, repo_of(f, h)) or client_folder(f, listed, names, h) for f in folders)
              or any(len(n) > 2 and re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(n), text, re.I) for n in names))
    m = SECRET_WORDS.search(text) if client else None
    return "client work that touches a secret (the prompt says %r)" % m.group(0) if m else None


def holds_path(h):
    return os.path.join(h, ".claude", "state", "console-budget-holds.json")


def process_start(pid):
    """When the running process `pid` started (clock ticks since boot), or None when it is gone."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            fields = f.read().rsplit(b")", 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        return None
    return None if fields[0] == b"Z" else int(fields[19])


def live_holds(h):
    """The dollars held for sessions that still run. A file that is there but cannot be read raises Unreadable."""
    try:
        try:
            with open(holds_path(h), encoding="utf-8") as f:
                rows = json.load(f)
        except FileNotFoundError:
            return []
        for r in rows:
            if not (math.isfinite(r["usd"]) and r["usd"] > 0 and r["pid"] > 0):
                raise ValueError("a hold is not a positive number")
        return [r for r in rows if process_start(r["pid"]) == r["start"]]
    except (OSError, ValueError, TypeError, KeyError) as e:
        raise console_spend.Unreadable("the budget holds cannot be read (%s)" % type(e).__name__)


def budget(now_ts, h):
    """-> (why nothing may start or None, billed dollars left under the cap, the live holds)."""
    cap = console_spend.read_cap(h)
    if cap is None:
        return "no daily cap is set (%s holds one positive number)" % console_spend.cap_path(h), 0.0, []
    try:
        spent = sum(console_spend.spend_by_session(now_ts, h).values())
        rows = live_holds(h)
    except Exception as e:   # anything that stops the sum is a refusal, never $0
        why = e if isinstance(e, console_spend.Unreadable) else type(e).__name__
        return "cannot tell today's Console spend (%s)" % why, 0.0, []
    billed = spent * console_spend.BILL_OVER_ESTIMATE
    held = sum(r["usd"] for r in rows)
    left = cap - billed - held
    if left > 0:
        return None, left, rows
    also = " and $%.2f held by a running start" % held if held else ""
    return ("today's Console spend, about $%.2f billed (UTC day)%s, has reached the $%.2f cap" % (billed, also, cap)), 0.0, rows


def budget_reason(now_ts, h):
    return budget(now_ts, h)[0]


def grant(pid, now_ts, h):
    """-> (why not, None) or (None, the --max-budget-usd for process `pid`). The lock makes two starts take turns."""
    try:
        os.makedirs(os.path.dirname(holds_path(h)), exist_ok=True)
        with open(holds_path(h) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            why, left, rows = budget(now_ts, h)
            if why:
                return why, None
            start = process_start(pid)
            if start is None:
                return "process %d is not running" % pid, None
            usd = math.floor(left / console_spend.BILL_OVER_ESTIMATE * 100 + 1e-9) / 100   # claude counts by the estimate, not the bill
            if usd < 0.01:
                return "less than a cent is left under today's cap", None
            rows.append({"pid": pid, "start": start, "usd": left})
            tmp = "%s.%d" % (holds_path(h), os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rows, f)
            os.replace(tmp, holds_path(h))
    except OSError as e:
        return "cannot hold today's budget (%s)" % type(e).__name__, None
    return None, "%.2f" % usd


def lane_reason(name, folders, prompt_files, h=None, now_ts=None):
    """Why this lane may not start on the Console key, or None. `folders` is its own folder, or a list of that and every extra one."""
    h = h or console_spend.home()
    folders = [folders] if isinstance(folders, str) else list(folders)
    texts = []
    for path in prompt_files:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                texts.append(connector_need.mission(f.read(), h))
        except OSError:
            return "the prompt cannot be read"
    if not texts:
        return "the prompt cannot be read"
    text = "\n".join(texts)
    return (coop_reason(name, folders, text, h) or mail_reason(name, text) or secret_reason(name, folders, text, h)
            or budget_reason(time.time() if now_ts is None else now_ts, h))


def main(argv):
    ap = argparse.ArgumentParser(prog="console_gate.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    start = sub.add_parser("start")
    start.add_argument("--name", required=True)
    start.add_argument("--dir", required=True, action="append")   # the lane's folder, then each extra one
    start.add_argument("--prompt", required=True, action="append")
    sub.add_parser("cap")
    sub.add_parser("grant").add_argument("--pid", required=True, type=int)
    args = ap.parse_args(argv)
    h = console_spend.home()
    if args.cmd == "grant":
        why, usd = grant(args.pid, time.time(), h)
        if not why:
            print(usd)
    elif args.cmd == "cap":
        why = budget_reason(time.time(), h)
    else:
        why = lane_reason(args.name, args.dir, args.prompt, h)
    if why:
        print(why)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

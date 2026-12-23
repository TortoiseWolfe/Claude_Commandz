#!/usr/bin/env python3
"""May this lane start on the Console API key, which is billed per use?
Use when: lane.sh, console_worker.sh or openclaw_dispatch.py is about to put a lane on the Console key.

  console_gate.py start --name N --dir D --prompt F     every rule (--prompt repeats; every file is checked)
  console_gate.py cap                                   only the money rules (cap set, today's spend under it)

Exit 0 allowed, 1 refused with one line saying why. It fails closed: anything it cannot read is a refusal.
The no-AI list is not repeated here: lane.sh's no-AI wall refuses those folders for every engine and key.
Local files only: no network, no key, stdlib only.
"""
import argparse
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
SECRET_WORDS = re.compile(r"\b(secrets?|tokens?|passwords?|credentials?|api[ _-]?keys?|signing[ _-]?keys?|private[ _-]?keys?"
                          r"|rotat(e|es|ed|ing|ion)|sealed|service[ _-]?role)\b|\.env\b", re.I)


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


def budget_reason(now_ts, h):
    cap = console_spend.read_cap(h)
    if cap is None:
        return "no daily cap is set (%s holds one positive number)" % console_spend.cap_path(h)
    try:
        spent = sum(console_spend.spend_by_session(now_ts, h).values())
    except Exception as e:   # anything that stops the sum is a refusal, never $0
        return "cannot tell today's Console spend (%s)" % (e if isinstance(e, console_spend.Unreadable) else type(e).__name__)
    if spent >= cap:
        return "today's Console spend, about $%.2f (UTC day), has reached the $%.2f cap" % (spent, cap)
    return None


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
    args = ap.parse_args(argv)
    h = console_spend.home()
    if args.cmd == "cap":
        why = budget_reason(time.time(), h)
    else:
        why = lane_reason(args.name, args.dir, args.prompt, h)
    if why:
        print(why)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

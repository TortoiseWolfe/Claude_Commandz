#!/usr/bin/env python3
"""lane_dialog.py: what is this lane's held dialog asking, in full, and answer it only when that is safe.

Use when: lane_watch.sh woke you with "waiting on a dialog: <lane>", or lane_brief.py says dialog: YES. One call shows the whole dialog, in place of the seven hand calls (capture-pane with scrollback, a second capture to un-cut a long line, a path check, the key, a screen check) the 29 Oct 2026 token study counted for each of 12 dialogs.

usage: lane_dialog.py <lane> [--approve | --deny] [--lines N]
  no flag     print the dialog's full text (long lines joined, never cut), every path and URL it names, and whether --approve could answer it.
  --deny      print the same, then press Escape in the lane's window (cancel). Safe for every dialog.
  --approve   print the same, then answer ONLY Claude Code's "Read outside the working directories" dialog, and only for a path that
              lane.sh read_dialog_answer would accept (named on the dialog's own Read(...) line, resolved with symlinks and .., under the repos,
              the state folder, the scripts folder or this user's Claude temp folder). Any other dialog is refused (exit 3): a permission
              dialog in a lane is never approved from here, only on Jonathan's word for that exact action (hub-director.md, "Type into a lane").
  exit 0 = shown (and answered, if asked); 1 = no dialog is held; 2 = no such lane, no window or a bad option; 3 = --approve refused.

The rules for "is a dialog held" and "where does it start" are lane_brief.py's, which copy lane_watch.sh. The --approve check is a port of
lane.sh read_dialog_answer; tests/test_lane_dialog.py runs the shell function and this port on the same screens and fails if they differ.
Every answer is added to ~/.claude/state/lanes/recycle.log, and the pane is read again afterwards to say whether the dialog is gone."""

import argparse
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I leaves the script folder off the path
from lane_brief import (PATHISH, SESSION, dialog_held, dialog_lines, outside_read_path, pane_alive,  # noqa: E402
                        pane_command, read_index, state_dir, tmux)

URL = re.compile(r"https?://[^\s'\"<>)\]]+")
READ_TITLE = re.compile(r"^\s*Read outside the working directories\??\s*$")
READ_LINE = re.compile(r"^\s*Read\(([^)]+)\)\s*$")
QUESTION = re.compile(r"^\s*Do you want to proceed\?\s*$")
ESC_LINE = re.compile(r"^\s*Esc to cancel\s*$")
OPTION_LINE = re.compile(r"^\s*(?:❯|>)?\s*[0-9]+\.\s+(?:Yes|Yes, allow reading from [^\"]* during this session|No.*)\s*$")
OPTION_YES = re.compile(r"^\s*[❯>]?\s*([0-9]+)\.\s+(Yes.*)$")
BLANK = re.compile(r"^\s*$")
ALLOW_SESSION = re.compile(r"allow reading from .* during this session")
LOG_NAME = "recycle.log"


def read_dialog_answer(plain, home=None, uid=None):
    """Port of lane.sh read_dialog_answer. plain = the visible screen (capture-pane -p). -> (option number, resolved path), or (None, why)."""
    home = home or str(Path.home())
    uid = os.getuid() if uid is None else uid
    pane = (plain or "").rstrip("\n").split("\n")[-30:]
    start = None
    for i, ln in enumerate(pane):
        if READ_TITLE.match(ln):
            start = i
    if start is None:
        return None, "the screen is not the 'Read outside the working directories' dialog"
    block = pane[start:]
    if len(block) > 15:
        return None, "more than 15 lines follow the dialog's title"
    nread = q = e = 0
    seen_other = bad = False
    for ln in block[1:]:
        if BLANK.match(ln):
            continue
        if READ_LINE.match(ln):
            if nread or seen_other:
                bad = True
            nread += 1
        elif QUESTION.match(ln):
            seen_other = True
            if q:
                bad = True
            q += 1
        elif ESC_LINE.match(ln):
            seen_other = True
            if e:
                bad = True
            e += 1
        elif OPTION_LINE.match(ln):
            seen_other = True
            if not q:
                bad = True
        else:
            bad = True
    if bad or nread != 1 or q != 1 or e != 1:
        return None, "the dialog holds something besides one Read(...) line, the question, plain Yes/No options and Esc to cancel"
    path = next(m.group(1).strip() for m in (READ_LINE.match(ln) for ln in block[1:]) if m)
    if path.startswith("~/"):
        path = home + "/" + path[2:]
    if not path.startswith("/"):
        return None, f"the path {path} is not absolute"
    if not os.path.exists(path):
        return None, f"the path {path} does not exist"
    real = os.path.realpath(path)
    allowed = (home + "/repos/", home + "/.claude/state/", home + "/.claude/scripts/", f"/tmp/claude-{uid}/")
    if not real.startswith(allowed):
        return None, f"{real} is outside the repos, the state folder, the scripts folder and the Claude temp folder; the hub decides that read"
    options = [(m.group(1), m.group(2)) for m in (OPTION_YES.match(ln) for ln in block[1:]) if m]
    if not options:
        return None, "no Yes option is on the screen"
    num = next((n for n, t in options if ALLOW_SESSION.search(t)), None) or next((n for n, t in options if re.match(r"^Yes\s*$", t)), None)
    if num is None or not re.fullmatch(r"[0-9]", num):
        return None, "no single-digit Yes option is on the screen"
    return num, real


def targets(lines):
    """-> [(kind, text)] for every URL and path the dialog names, in the order first seen, each once."""
    seen, out = set(), []
    for ln in lines:
        for u in URL.findall(ln):
            u = u.rstrip(".,;:")
            if ("url", u) not in seen:
                seen.add(("url", u))
                out.append(("url", u))
        rest = URL.sub(" ", ln)
        for m in PATHISH.finditer(rest):
            p = m.group(0)
            if len(p) > 1 and ("path", p) not in seen:
                seen.add(("path", p))
                out.append(("path", p))
    return out


def kind_of(lines):
    text = "\n".join(lines)
    if outside_read_path(lines) is not None:
        return "read outside the working directories"
    if re.search(r"Do you want to proceed", text):
        return "permission prompt"
    if re.search(r"Enter to select", text):
        return "menu"
    return "dialog"


def log_answer(name, tag, detail):
    p = state_dir() / "lanes" / LOG_NAME
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')}\t{name}\t{tag}\t{detail}\n")
    except OSError:
        pass


def send_keys(name, key):
    r = subprocess.run(["tmux", "send-keys", "-t", f"{SESSION}:{name}", key], capture_output=True, text=True, timeout=10)
    return r.returncode == 0


def look(name, limit):
    """-> dict with the live state of the window, or None when there is no window."""
    plain = tmux("capture-pane", "-p", "-t", f"{SESSION}:{name}")
    joined = tmux("capture-pane", "-p", "-J", "-S", "-200", "-t", f"{SESSION}:{name}")
    if plain is None and joined is None:
        return None
    cmd = pane_command(name)
    held = pane_alive(cmd) is not False and dialog_held(plain)
    lines = dialog_lines(joined, limit=limit) if held else []
    return {"plain": plain or "", "held": held, "lines": lines, "cmd": cmd}


def report(name, st):
    o = [f"lane: {name}", f"dialog: YES ({kind_of(st['lines'])})", "dialog text (long lines joined, nothing cut):"]
    o += ["  | " + ln for ln in st["lines"]]
    tg = targets(st["lines"])
    o.append("targets:")
    o += [f"  {k}: {t}" for k, t in tg] if tg else ["  (no path or URL on the screen)"]
    num, info = read_dialog_answer(st["plain"])
    if num:
        o.append(f"--approve would press {num} (read of {info}); --deny would press Escape")
    else:
        o.append(f"--approve is refused for this dialog: {info}; --deny would press Escape")
    return "\n".join(o), tg


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lane_dialog.py", description="Show a lane's held dialog in full; answer it only when safe.")
    ap.add_argument("lane")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--approve", action="store_true", help="answer a 'Read outside the working directories' dialog for a checked path; refuse any other")
    g.add_argument("--deny", action="store_true", help="press Escape in the lane's window")
    ap.add_argument("--lines", type=int, default=60, metavar="N", help="dialog lines to show (default 60)")
    a = ap.parse_args(argv)
    if a.lane not in {r["name"] for r in read_index()}:
        print(f"lane_dialog.py: unknown lane {a.lane} (no row in {state_dir() / 'lanes' / 'index.tsv'})", file=sys.stderr)
        return 2
    st = look(a.lane, a.lines)
    if st is None:
        print(f"lane_dialog.py: no window for {a.lane} (a headless lane has no pane, or the window is gone)", file=sys.stderr)
        return 2
    if not st["held"]:
        print(f"lane: {a.lane}\ndialog: no (nothing on the last 15 lines of its screen asks for an answer)")
        return 1
    text, tg = report(a.lane, st)
    print(text)
    if not (a.approve or a.deny):
        return 0
    # The screen is read again right before the key goes: what is pressed is chosen from what is on the screen now, not from the print above.
    again = look(a.lane, a.lines)
    if again is None or not again["held"] or again["lines"] != st["lines"]:
        print("not answered: the dialog changed while it was being read; run lane_dialog.py again", file=sys.stderr)
        return 1
    if a.deny:
        ok = send_keys(a.lane, "Escape")
        log_answer(a.lane, "DIALOG-DENIED", "Escape" + "".join(f"; {k} {t}" for k, t in tg)[:300])
        key = "Escape"
    else:
        num2, info2 = read_dialog_answer(again["plain"])
        if not num2:
            print(f"refused: {info2}. A permission dialog in a lane is approved only on Jonathan's word for that action; press Escape with --deny and have the lane stage the command.", file=sys.stderr)
            return 3
        ok = send_keys(a.lane, num2)
        log_answer(a.lane, "DIALOG-ANSWERED-READ", f"option {num2} for {info2}")
        key = num2
    if not ok:
        print(f"lane_dialog.py: tmux would not take the key for {a.lane}", file=sys.stderr)
        return 2
    time.sleep(float(os.environ.get("LANE_DIALOG_SETTLE", "1.5")))
    after = look(a.lane, a.lines)
    gone = after is not None and not after["held"]
    print(f"pressed {key}; the dialog is {'gone' if gone else 'still on the screen (it may be asking again)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

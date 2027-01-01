#!/usr/bin/env python3
"""lane_next_engine.py: the next engine for a lane that ran out of usage, and a prompt that says what is already done.

Use when: a lane's engine (agy, Codex, Copilot, OpenCode) hit its usage limit and the work should go on, with the checkout and the edits kept, on the next engine in his order (token study item 5, 29 Oct 2026).

usage: lane_next_engine.py <lane> [--at-reset] [--field NAME] [--dry-run]
  Prints one line per fact: engine=, model=, dir=, prompt=, wait=SECONDS, why=. --field NAME prints only that value.
  The order is agy, codex, copilot, opencode, claude (Claude Sonnet, the last resort), the one in openclaw_dispatch.py. The next engine is the first one
  after the lane's own that engine_blocks.py does not say is blocked. With --at-reset it is the very next one whatever its block, and wait= is
  the seconds until that block ends, 0 when it is free now. (A block's end is recorded by whoever saw the limit; for agy and OpenCode
  engine_blocks.py reset ENGINE gives the next daily reset to record: Gemini 3:00 AM, OpenRouter 8:00 PM Eastern.)
  The new prompt is written beside the old one as prompt-<engine>.md: its first paragraph says the old engine stopped and what handoff.md's Done section
  lists (cut to 1,200 characters), then the old prompt follows without any earlier "Continuing on" paragraph. The old prompt.md is never changed.
  --dry-run prints the prompt path without writing it.
  exit 0 = ok, 1 = no such lane or no prompt, 3 = the lane is already on Claude (nothing after it).
lane.sh --next-engine <lane> [--at-reset] runs this and then starts the lane with --restart on the chosen engine."""

import argparse
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I leaves the script folder off the path
import engine_blocks as eb  # noqa: E402
from lane_brief import lane_folder, lane_row, read_index  # noqa: E402

CHAIN = ("agy", "codex", "copilot", "opencode", "claude")
MODELS = {"agy": "gemini-4-hydrogen-high"}  # any other engine takes a Claude model name and maps it to its own default
DONE_CHARS = 1200
MARK = "Continuing on "


def engine_of(row):
    """The engine a lane runs on: the billing column holds the engine name for the free engines, anything else is Claude."""
    b = (row.get("billing") or "").strip().lower()
    return b if b in CHAIN[:-1] else "claude"


def next_engine(current, at_reset, now, skip=()):
    """-> (engine, wait seconds) or None when the lane is on Claude already."""
    if current not in CHAIN or current == "claude":
        return None
    after = [e for e in CHAIN[CHAIN.index(current) + 1:] if e not in skip]
    if at_reset:
        e = after[0]
        until = eb.until(e, now)
        if not until:
            return e, 0
        return e, max(int(until - now), 0)
    for e in after:
        if e == "claude" or not eb.until(e, now):
            return e, 0
    return "claude", 0


def done_text(handoff):
    """The body of handoff.md's Done section (any heading level, up to the next heading), cut to DONE_CHARS."""
    try:
        text = handoff.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^#+\s*done\b[^\n]*\n(.*?)(?=^#+\s|\Z)", text, re.I | re.M | re.S)
    body = (m.group(1) if m else "").strip()
    if len(body) > DONE_CHARS:
        body = body[:DONE_CHARS].rstrip() + " [cut; the rest is in handoff.md]"
    return body


def new_prompt(old_text, previous, engine, done):
    """The old prompt with a first paragraph that says what happened. An earlier 'Continuing on' paragraph is replaced, not stacked."""
    paras = old_text.split("\n\n")
    if paras and paras[0].startswith(MARK):
        paras = paras[1:]
    first = (MARK + engine + ": the lane's engine (" + previous + ") ran out of usage. The checkout and every edit already made are kept: "
             "do not start over, and read handoff.md before anything else.")
    if done:
        first += " What handoff.md lists as done:\n" + done
    return first + "\n\n" + "\n\n".join(paras)


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("lane")
    ap.add_argument("--at-reset", action="store_true")
    ap.add_argument("--field")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    row = lane_row(read_index(), a.lane)
    if not row:
        sys.stderr.write("lane_next_engine.py: no lane named %s in index.tsv\n" % a.lane)
        return 1
    folder = lane_folder(row, a.lane)
    prompt = Path(row["prompt"]) if row.get("prompt", "-") not in ("", "-") else (folder / "prompt.md" if folder else None)
    if prompt is None or not prompt.is_file():
        sys.stderr.write("lane_next_engine.py: the lane has no prompt file to continue from\n")
        return 1
    now = time.time()
    current = engine_of(row)
    # A lane started with no GitHub access (lane.sh --no-github leaves this marker) never moves to copilot, which signs in to GitHub to run.
    no_github = folder is not None and (folder.parent / (".no-github-" + folder.name)).exists()
    nxt = next_engine(current, a.at_reset, now, ("copilot",) if no_github else ())
    if nxt is None:
        sys.stderr.write("lane_next_engine.py: %s already runs on Claude; nothing comes after it\n" % a.lane)
        return 3
    engine, wait = nxt
    text = new_prompt(prompt.read_text(encoding="utf-8"), current, engine, done_text(folder / "handoff.md") if folder else "")
    out = prompt.with_name("prompt-%s.md" % engine)
    if not a.dry_run:
        out.write_text(text, encoding="utf-8")
    facts = {"engine": engine, "model": MODELS.get(engine, "sonnet"), "dir": row["dir"], "prompt": str(out), "wait": str(wait),
             "why": "%s ran out of usage" % current}
    if a.field:
        print(facts.get(a.field, ""))
    else:
        for k, v in facts.items():
            print("%s=%s" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())

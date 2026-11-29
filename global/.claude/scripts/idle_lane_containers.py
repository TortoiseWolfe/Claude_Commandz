#!/usr/bin/env python3
"""Before a browser soak or a studio run: how much memory is free, and which running containers could be freed. Prints only; it never stops anything.

usage: idle_lane_containers.py [--need-gb N] [--json]
  exit 0 = at least N GB (default 6) of memory is available; exit 1 = below that, so a caller can stop before a soak starts. The list prints either way.

Why: on 28 Nov the tower was down to 2 GB available of 23 and Claude Code stopped a lane's soak test, while a studio container
(1.2 GB) sat behind an idle lane and a local model (6.6 GB) sat loaded behind nobody (peer-inbox, 28 Nov 23:17).

What it reads (nothing is written, nothing is sent):
  memory       MemAvailable in /proc/meminfo
  containers   docker stats --no-stream: the name and the memory each running container holds
  owners       a lane "names" a container when the container's name appears in that lane's prompt.md, handoff.md, status.md or report.md
               (the lane folders listed in ~/.claude/state/lanes/index.tsv; the first 200 KB of each file)
  lane state   lane_brief.brief(): working (a spinner is on its screen) or not, and the word on line 1 of its report.md

Each container gets one verdict:
  KEEP         a lane that is working names it: never stop it
  ASK          every lane that names it is idle, but a lane's report.md line 1 does not say it is finished (DONE or QUEUE EMPTY),
               so a job may be queued; ask the hub or the lane first
  FREE         every lane that names it is idle and says it is finished: the hub may stop it (docker stop <name>)
  SERVICE      the hub's own front desk or tools (openclaw-*): belongs to no lane, the hub decides (a loaded local model is freed
               with docker exec openclaw-ollama-1 ollama stop <model>, which leaves the container up)
  UNOWNED      no live lane names it: a one-off or an ad hoc browser; the hub decides
Only live lanes count: a lane with a tmux window, or a headless lane still running; retired lanes in the index are skipped. A
lane's files name a container by its name, its name without "-1", or an alias (the studio container is "ACE-Step" to the lanes).
Naming is a hint, not proof: "leave jingle-audio-acestep-1 alone" counts as naming it, which only makes it look in use. This script
only reads: stopping is the hub's call, and a studio container is never stopped while any lane that names it is working.

Test: tests/test_idle_lane_containers.py (made-up lanes and a stub docker; nothing touches a live lane)."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I leaves the script folder off the path
import lane_brief  # noqa: E402

READ_BYTES = 200_000
LANE_FILES = ("prompt.md", "handoff.md", "status.md", "report.md")
FINISHED_WORDS = ("DONE", "QUEUE EMPTY", "EMPTY")  # the leading status word of report.md line 1 (report_line.py's list)
# Lanes call the studio container "ACE-Step" and never by its name; the spellings are regexes (case does not matter).
ALIASES = {"jingle-audio-acestep-1": (r"ace[- ]?step",)}
# Containers of the hub's own front desk and tools belong to no lane: never FREE, always the hub's call.
SERVICE_PREFIXES = ("openclaw-",)
GONE = ("no window", "done")  # lane_brief statuses of a lane that cannot be mid-turn (and "exit<code>")
UNITS = {"b": 1, "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3}


def parse_bytes(text):
    """'217.3MiB' or '5.749GiB' -> bytes; None for anything else."""
    m = re.match(r"^\s*([\d.]+)\s*([A-Za-z]+)\s*$", text or "")
    if not m or m.group(2).lower() not in UNITS:
        return None
    try:
        return int(float(m.group(1)) * UNITS[m.group(2).lower()])
    except ValueError:
        return None


def parse_stats(text):
    """docker stats --format '{{.Name}}|{{.MemUsage}}' lines -> [(name, bytes_used)], biggest first."""
    out = []
    for line in text.splitlines():
        name, _, usage = line.partition("|")
        used = parse_bytes(usage.split("/")[0])
        if name.strip() and used is not None:
            out.append((name.strip(), used))
    return sorted(out, key=lambda c: c[1], reverse=True)


def mem_available_bytes(meminfo="/proc/meminfo"):
    try:
        for line in Path(meminfo).read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def name_pattern(name):
    """One regex for the ways a lane's files can name a container: its exact name, its name without a compose "-1" suffix, and the
    extra spellings in ALIASES. A false match only makes a container look in use, which is the safe direction."""
    forms = [re.escape(name)]
    bare = re.sub(r"-\d+$", "", name)
    if bare != name:
        forms.append(re.escape(bare))
    forms += ALIASES.get(name, ())
    return re.compile(r"(?<![\w.-])(?:" + "|".join(forms) + r")(?![\w-])", re.I)


def live_lanes(rows):
    """Names of the lanes that can be mid-turn: a window in the tmux session, or a headless lane (its out.log says whether it is done)."""
    out = lane_brief.tmux("list-windows", "-t", lane_brief.SESSION, "-F", "#{window_name}")
    names = set(out.split()) if out else set()
    names |= {r["name"] for r in rows if r["billing"] in lane_brief.HEADLESS_ENGINES}
    return names


def lane_texts(rows):
    """{lane name: text of its hand-off files}, for the newest row of each lane."""
    newest = {}
    for r in rows:
        newest[r["name"]] = r
    texts = {}
    for name, row in newest.items():
        folder = lane_brief.lane_folder(row, name)
        if not folder:
            continue
        parts = []
        for f in LANE_FILES:
            try:
                with open(Path(folder) / f, "rb") as fh:
                    parts.append(fh.read(READ_BYTES).decode("utf-8", "replace"))
            except OSError:
                pass
        if parts:
            texts[name] = "\n".join(parts)
    return texts


def lane_states(names, rows):
    """{lane: (status, line-1 word)} from lane_brief; a lane it cannot read counts as idle and unfinished."""
    states = {}
    for n in names:
        try:
            b = lane_brief.brief(n, n_lines=0)
            states[n] = (b["status"], b["report"]["line1_word"] or "")
        except Exception:  # a lane that cannot be read must not hide the memory list
            states[n] = ("idle", "")
    return states


def classify(containers, texts, states):
    """containers [(name, bytes)], texts {lane: text}, states {lane: (status, word)} -> list of dicts, biggest first."""
    out = []
    for name, used in containers:
        pat = name_pattern(name)
        owners = sorted(l for l, t in texts.items() if pat.search(t))
        working = [l for l in owners if states.get(l, ("idle", ""))[0] == "working"]
        unfinished = [l for l in owners if states.get(l, ("idle", ""))[1] not in FINISHED_WORDS]
        if working:
            verdict = "KEEP"
        elif name.startswith(SERVICE_PREFIXES):
            verdict = "SERVICE"
        elif not owners:
            verdict = "UNOWNED"
        elif unfinished:
            verdict = "ASK"
        else:
            verdict = "FREE"
        out.append({"name": name, "bytes": used, "verdict": verdict, "lanes": owners, "working": working, "unfinished": unfinished})
    return out


def gb(n):
    return "%.1f GB" % (n / 1024 ** 3)


def render(avail, need, rows):
    lines = []
    if avail is None:
        lines.append("memory: available memory unreadable")
    else:
        ok = avail >= need
        lines.append("memory: %s available; a soak or studio run wants %s: %s" % (gb(avail), gb(need), "enough" if ok else "NOT ENOUGH"))
    for r in rows:
        who = ", ".join(r["lanes"]) if r["lanes"] else "no lane names it"
        extra = ""
        if r["verdict"] == "KEEP":
            extra = " (working: %s)" % ", ".join(r["working"])
        elif r["verdict"] == "ASK":
            extra = " (report line 1 not finished: %s)" % ", ".join(r["unfinished"])
        lines.append("%-8s %9s  %-34s %s%s" % (r["verdict"], gb(r["bytes"]), r["name"], who, extra))
    free = sum(r["bytes"] for r in rows if r["verdict"] == "FREE")
    lines.append("FREE total %s; it stops nothing: stopping is the hub's call (docker stop <name>)." % gb(free))
    return "\n".join(lines)


def docker_stats():
    p = subprocess.run(["timeout", "30", "docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.MemUsage}}"],
                       capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ""


def main(argv=None):
    ap = argparse.ArgumentParser(description="name running containers, their memory and whether their lane is idle")
    ap.add_argument("--need-gb", type=float, default=6.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows_idx = lane_brief.read_index()
    live = live_lanes(rows_idx)
    texts = {l: t for l, t in lane_texts(rows_idx).items() if l in live}
    containers = parse_stats(docker_stats())
    owners = {l for l in texts if any(name_pattern(c).search(texts[l]) for c, _ in containers)}
    states = lane_states(sorted(owners), rows_idx)
    texts = {l: t for l, t in texts.items() if l not in states or not (states[l][0] in GONE or states[l][0].startswith("exit"))}
    rows = classify(containers, texts, states)
    avail = mem_available_bytes()
    need = int(a.need_gb * 1024 ** 3)
    if a.json:
        print(json.dumps({"available_bytes": avail, "need_bytes": need, "containers": rows}, indent=1))
    else:
        print(render(avail, need, rows))
    return 0 if avail is not None and avail >= need else 1


if __name__ == "__main__":
    sys.exit(main())

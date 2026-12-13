#!/usr/bin/env python3
"""lane_note.py: add one stamped line to a lane's report.md, the time read from the clock at the moment of the call.

Use when: you would run date '+%-I:%M %p' and then append a line to a lane's report.md by hand (614 date-only calls in the 28 Oct 2026 token study), or you need the 12-hour time for a chat reply (--stamp-only).

usage: lane_note.py <lane> "text" [--section NAME] [--no-stamp]
       lane_note.py --stamp-only
  exit 0 = the line is in report.md, 1 = no such lane folder or no report.md to add to, 2 = a bad option.

The line is "H:MM AM/PM: text" (--no-stamp leaves the time off). It goes at the end of report.md, or, with --section NAME, at the end of
the "## NAME" section (the section is made at the end of the file when it is not there yet). Line 1 of report.md is the hub's signal and
this tool never writes it: a report.md that does not exist yet is refused (exit 1) so a note cannot become line 1, and a section note is
never placed above line 2. The lane is found the way lane_brief.py finds it (the newest row of index.tsv; the report path in that row,
else the lane's folder). --stamp-only prints the 12-hour time and touches nothing."""

import argparse
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # python3 -I leaves the script folder off the path
from lane_brief import lane_folder, lane_row, read_index  # noqa: E402
import state_confine  # noqa: E402


def stamp(now=None):
    """8:01 AM, from the clock now (what date '+%-I:%M %p' prints)."""
    return (now or datetime.now()).strftime("%-I:%M %p")


def one_line(text):
    return " ".join(text.split())


def report_path(name):
    """-> the lane's report.md path, or None when the lane or its folder is not there."""
    row = lane_row(read_index(os.environ.get("LANE_NOTE_INDEX") or None), name)  # LANE_NOTE_INDEX: the tests' and the wall installer's scratch index
    if row is None:
        return None
    rep = row.get("report", "-")
    if rep not in ("", "-") and Path(rep).parent.is_dir():
        return Path(rep)
    folder = lane_folder(row, name)
    return folder / "report.md" if folder is not None and folder.is_dir() else None


def add_to_section(lines, section, note):
    """lines (no newlines) -> lines with the note at the end of the '## section' block, or a new block at the end."""
    head = "## " + section
    start = next((i for i, ln in enumerate(lines) if ln.strip() == head), None)
    if start is None:
        out = list(lines)
        if out and out[-1].strip():
            out.append("")
        return out + [head, "", note]
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break
    at = end
    while at > start + 1 and not lines[at - 1].strip():  # after the section's last text line, before its trailing blanks
        at -= 1
    if at == start + 1 and at == end:  # an empty section: one blank line after the heading
        return lines[:at] + ["", note] + lines[at:]
    return lines[:at] + [note] + lines[at:]


def write_text(path, text):
    """Replace the file in one step so a reader never sees half a note; keep its permissions."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".lane_note.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def add_note(path, text, section=None, stamped=True, now=None):
    note = (f"{stamp(now)}: " if stamped else "") + one_line(text)
    body = path.read_text(encoding="utf-8", errors="replace")
    if section is None:
        with open(path, "a", encoding="utf-8") as f:  # an append: nothing the lane wrote meanwhile is lost
            f.write(("" if body.endswith("\n") or not body else "\n") + note + "\n")
        return note
    lines = add_to_section(body.splitlines(), one_line(section), note)
    write_text(path, "\n".join(lines) + "\n")
    return note


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lane_note.py", description="Add one stamped line to a lane's report.md.")
    ap.add_argument("lane", nargs="?")
    ap.add_argument("text", nargs="?")
    ap.add_argument("--section", metavar="NAME", help="put the line at the end of the '## NAME' section")
    ap.add_argument("--no-stamp", action="store_true", help="leave the time off the line")
    ap.add_argument("--stamp-only", action="store_true", help="print the 12-hour time and change nothing")
    a = ap.parse_args(argv)
    if a.stamp_only:
        print(stamp())
        return 0
    if not a.lane or a.text is None or not a.text.strip():
        ap.print_usage(sys.stderr)
        print("lane_note.py: give a lane name and the text of the note (or --stamp-only)", file=sys.stderr)
        return 2
    if a.section is not None and not a.section.strip():
        print("lane_note.py: --section needs a name", file=sys.stderr)
        return 2
    path = report_path(a.lane)
    if path is None:
        print(f"lane_note.py: no folder for lane {a.lane} (no row in index.tsv, or its folder is gone)", file=sys.stderr)
        return 1
    # 13 Dec 2026: this runs outside the wall's sandbox by a narrow row (the sandbox keeps ~/.claude/state read-only), and the report path comes from index.tsv, which
    # a session can edit; so it writes only a file inside ~/.claude/state.
    if not state_confine.require(path, "lane_note.py"):
        return 1
    if not path.is_file():
        print(f"lane_note.py: {path} does not exist yet; its line 1 is the hub's signal, so write that first", file=sys.stderr)
        return 1
    note = add_note(path, a.text, a.section, not a.no_stamp)
    print(f"noted in {path}: {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

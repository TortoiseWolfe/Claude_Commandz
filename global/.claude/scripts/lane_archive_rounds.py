#!/usr/bin/env python3
"""Move a lane's finished rounds out of report.md and status.md into report-archive.md and status-archive.md (issue 128).

A lane adds one "## " section to those two files for every round and nothing took the old ones out, so a lane's notes (30 KB and 27 KB on
19 Nov) outgrew its recycle line and it was recycled in a loop. lane.sh --recycle runs this on the lane's hand-off folder once the lane has
written handoff.md and before it is cleared, so the fresh session re-reads line 1, the lines above the first round and the open round only.

Rule, the same for both files:
  - a round is a "## " section; but in a file that has a "# " heading after line 1 a round is a "# " section with every "## " sub-section
    and "## Proof" list under it, and a "## " section above the first "# " heading stays with the head (issue 311);
  - the lines before the first round heading stay (line 1 is always among them: it is the word the hub reads);
  - the open round stays whole: the last "## " section; for "# " rounds the one the numbers in the headings say is newest (rising numbers:
    the last, falling numbers: the first). Headings with no number, equal numbers or a mixed order leave the file alone;
  - every other round is appended, unchanged and whole, to <name>-archive.md in the same folder, and leaves the file;
  - a file with one "# " title over many "## " sections is one round, so it is never trimmed;
  - a heading line inside a code fence is not a heading;
  - a file under --min-bytes (default 4096) or with fewer than two sections is not touched;
  - the file's modified time is kept, so lane_watch.sh does not read the rewrite as a new report.
The archive is written first and the notes file is replaced after, so a crash can repeat a section in the archive but never lose one.

Use when: a lane's report.md or status.md has grown past what a fresh session should re-read (lane.sh --recycle calls it; run it by hand on a hand-off folder to trim one).

Usage: lane_archive_rounds.py [--min-bytes N] <hand-off folder>
Prints one line for each file it shortened and always exits 0 (a recycle never fails on this)."""

import os
import re
import stat
import sys
from pathlib import Path

NAMES = ("report.md", "status.md")
DEFAULT_MIN_BYTES = 4096


def _first_hash_heading(lines):
    """Index of the first "# " heading after line 1 and outside a code fence, or None."""
    fenced = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif i > 0 and not fenced and line.startswith("# "):
            return i
    return None


def split_rounds(text):
    """-> (head, [section, ...]); every piece keeps its own newlines, so head + sections joined is the text.

    A file with a "# " heading after line 1 is cut at its "# " headings only: each round keeps every "## " sub-section under it, "## Proof"
    included, and any "## " section above the first "# " heading stays with the head (issue 311: a "# Job N" round with sub-sections was
    cut at each "## " and the open round half-moved). A file with none is cut at its "## " headings, as before."""
    lines = text.splitlines(keepends=True)
    hashed = _first_hash_heading(lines) is not None
    mark = "# " if hashed else "## "
    heads, sections, fenced = [], [], False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        starts = line.startswith(mark)
        if i > 0 and not fenced and starts:
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            heads.append(line)
    return "".join(heads), ["".join(s) for s in sections]


def open_round(sections):
    """-> the index of the open round (the one that stays), or None when it cannot be told.

    "## " rounds are appended one after another, so the last is the open one. "# " rounds are written by hand and a lane may put the
    newest first (music-review, horse-vote), so the numbers in their headings decide: rising numbers mean the last is newest, falling
    numbers mean the first is. A heading with no number, equal numbers or a mixed order is unclear and the file is left alone."""
    if not sections:
        return None
    if not sections[0].startswith("# "):
        return len(sections) - 1
    nums = []
    for s in sections:
        m = re.search(r"\d+", s.split("\n", 1)[0])
        if not m:
            return None
        nums.append(int(m.group()))
    if all(a < b for a, b in zip(nums, nums[1:])):
        return len(nums) - 1
    if all(a > b for a, b in zip(nums, nums[1:])):
        return 0
    return None


def archive_file(path, min_bytes=DEFAULT_MIN_BYTES):
    """-> (rounds moved, bytes moved) for one file, or None when it was left alone."""
    path = Path(path)
    arch = path.with_name(path.stem + "-archive.md")
    tmp = path.with_name("." + path.name + ".tmp")
    # This runs as the hub on a folder a lane can write to: a lane that swapped one of these names for a link would make the hub
    # write through it. So the notes file, the archive and the temp name must each be absent or a plain file of ours, never a link.
    if not (_ours_or_absent(path, must_exist=True) and _ours_or_absent(arch) and _ours_or_absent(tmp)):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as f:
            st = os.fstat(f.fileno())
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return None
    if st.st_size < min_bytes:
        return None
    head, sections = split_rounds(text)
    if len(sections) < 2:
        return None
    keep = open_round(sections)
    if keep is None:
        return None
    old = "".join(s for i, s in enumerate(sections) if i != keep)
    try:
        fd = os.open(arch, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            if not _plain_ours(os.fstat(f.fileno())):  # judge the file we really opened, not the name we looked at a moment ago
                return None
            f.write(old)
            f.flush()
            os.fsync(f.fileno())
        if os.path.lexists(tmp):
            os.unlink(tmp)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(head + sections[keep])
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp, path)
    except OSError:
        return None
    return len(sections) - 1, len(old.encode("utf-8"))


def _ours_or_absent(p, must_exist=False):
    """True when p is a regular file owned by this user (not a link), or does not exist and need not."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return not must_exist
    except OSError:
        return False
    return _plain_ours(st)


def _plain_ours(st):
    """A regular file of ours with one name only: a second hard link means another path reaches the same bytes."""
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1


def archive_folder(folder, min_bytes=DEFAULT_MIN_BYTES):
    """-> one line for each file shortened."""
    out = []
    for name in NAMES:
        got = archive_file(Path(folder) / name, min_bytes)
        if got:
            n, size = got
            out.append("%s: %d round%s (%d bytes) moved to %s-archive.md" % (name, n, "" if n == 1 else "s", size, name[:-3]))
    return out


def main(argv):
    min_bytes = DEFAULT_MIN_BYTES
    args = list(argv)
    if len(args) >= 2 and args[0] == "--min-bytes" and args[1].isdigit():
        min_bytes, args = int(args[1]), args[2:]
    if len(args) != 1:
        print("usage: lane_archive_rounds.py [--min-bytes N] <hand-off folder>", file=sys.stderr)
        return 0
    for line in archive_folder(args[0], min_bytes):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

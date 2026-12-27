#!/usr/bin/env python3
"""lane_leftovers.py: remove what one lane made, when it is recycled or closed (27 Dec 2026: every lane deletes its own leftovers).
Use when: lane.sh recycles or closes a lane; a person runs it with --dry-run to see what a lane still holds.

  lane_leftovers.py path NAME        print the lane's temp folder
  lane_leftovers.py tmpdir NAME      make it and print it
  lane_leftovers.py recycle NAME --handoff FILE [--transcript FILE]
  lane_leftovers.py close NAME
  lane_leftovers.py sweep [--open NAME]... [--pane DIR]...     close each lane that has had no window for LANE_GONE_SECS (1800)
  (--dry-run before the word says what would go and removes nothing)

A lane's own things, and nothing else:
  - its temp folder, /tmp/afa-lane-tmp-<uid>/<name>, which lane.sh hands it as TMPDIR (under a HOME that is not the account's own, as in a
    test, $HOME/.claude/afa-lane-tmp-<uid>/<name>, so that nothing of the real fleet's is in reach)
  - the scratch folders its own session transcripts name (and, once closed, those sessions' task folders)
  - Docker containers, volumes and networks labelled afa.lane=<name>, and unlabelled containers that mount a path inside those folders
The hand-off folder under ~/.claude/state/lanes is never touched. Containers of a docker-heavy.sh run are that script's to remove.
Sessions that began before this script first ran here are left alone, so
nothing that existed before it arrived is removed. A sweep closes only a lane that this HOME's index.tsv lists. A recycle keeps whatever handoff.md names. A thing a process holds open, another owner's container mounts, or that holds uncommitted or
unpushed git work stays, and is named.
A closed lane's work copies (git worktrees) go too, by `git worktree remove` with no --force: only one lane.sh marked for it, or one a
shell call of its own sessions made, and only when its HEAD is pushed and nothing is uncommitted, untracked, or ignored beyond what a
build makes again (a .env keeps the copy). Each kept one is named, with why, in the lane folder's workcopies-kept.txt.
"""
import argparse
import datetime
import fnmatch
import glob
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time

UID = os.getuid()
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
SID_RE = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DRY = False


class DockerSilent(Exception):
    """Docker is installed and did not answer: what mounts what is unknown, so nothing is removed."""


def say(text):
    print(text, flush=True)


def valid(name):
    return bool(NAME_RE.fullmatch(name or ""))


def tmp_root():
    if os.environ.get("AFA_LANE_TMP_ROOT"):
        return os.environ["AFA_LANE_TMP_ROOT"]
    home = os.path.expanduser("~")
    try:
        real = os.path.realpath(home) == os.path.realpath(pwd.getpwuid(UID).pw_dir)
    except KeyError:
        real = False
    return os.path.join("/tmp" if real else os.path.join(home, ".claude"), "afa-lane-tmp-%d" % UID)


def tmp_of(name):
    return os.path.join(tmp_root(), name)


def claude_root():
    return os.path.join(os.environ.get("CLAUDE_CODE_TMPDIR") or "/tmp", "claude-%d" % UID)


def state():
    return os.path.expanduser("~/.claude/state/lanes")


def ours(path):
    """A real folder (no link) that this user owns."""
    try:
        s = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(s.st_mode) and s.st_uid == UID


def make_tmp(name):
    since()
    os.makedirs(os.path.dirname(tmp_root()), exist_ok=True)
    for d in (tmp_root(), tmp_of(name)):
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        if not ours(d):
            raise OSError("%s is not this user's own folder" % d)
    return tmp_of(name)


def under(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


# ---- the lane's sessions and their folders

def index_rows():
    try:
        with open(os.path.join(state(), "index.tsv"), errors="replace") as f:
            return [line.rstrip("\n").split("\t") for line in f]
    except OSError:
        return []


def sessions_of(name):
    out = []
    for col in index_rows():
        if len(col) > 7 and col[1] == name and SID_RE.fullmatch(col[7]) and col[7] not in out:
            out.append(col[7])
    return out


def transcripts(sid):
    return glob.glob(os.path.join(os.path.expanduser("~/.claude/projects"), "*", sid + ".jsonl"))


def since():
    """The moment this script first ran under this HOME (written then). What a session that began earlier made is never removed."""
    path = os.path.join(state(), ".leftovers-since")
    try:
        with open(path) as f:
            return float(f.read())
    except (OSError, ValueError):
        pass
    now = time.time()
    if not DRY:
        os.makedirs(state(), exist_ok=True)
        with open(path, "w") as f:
            f.write("%d\n" % now)
    return now


def stamp_of(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def new_session(transcript, limit):
    """True when the first dated record of the transcript is from after `limit`."""
    try:
        with open(transcript, errors="replace") as f:
            for line in f:
                if '"timestamp"' not in line:
                    continue
                try:
                    when = stamp_of(json.loads(line).get("timestamp"))
                except (ValueError, AttributeError):
                    continue
                if when is not None:
                    return when >= limit
    except OSError:
        pass
    return False


def scratch_of(transcript):
    """The session scratch folders a transcript records as its own, from the structured field only (never from text it merely quotes)."""
    want = re.compile(re.escape(claude_root()) + r"/s/[0-9]+/scratchpad")
    found = set()

    def walk(node):
        if isinstance(node, dict):
            value = node.get("scratchpadDirectory")
            if isinstance(value, str) and want.fullmatch(value):
                found.add(os.path.dirname(value))
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    try:
        with open(transcript, errors="replace") as f:
            for line in f:
                if '"scratchpadDirectory"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("type") == "attachment":
                    walk(record)
    except OSError:
        pass
    return found


# ---- Docker

def docker(*args):
    try:
        p = subprocess.run(("docker",) + args, capture_output=True, text=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return p.returncode, p.stdout


def containers():
    if not shutil.which("docker"):
        return []
    rc, out = docker("ps", "-aq", "--no-trunc")
    if rc:
        raise DockerSilent()
    ids = out.split()
    if not ids:
        return []
    rc, out = docker("inspect", "--type", "container", *ids)
    try:
        data = json.loads(out)   # one that vanished since the list makes rc 1 and is simply absent
    except ValueError:
        raise DockerSilent()
    found = []
    for c in data:
        mounts = [m.get("Source", "") for m in c.get("Mounts") or [] if m.get("Type") == "bind"]
        found.append({"id": c.get("Id", ""), "name": c.get("Name", "").lstrip("/"),
                      "labels": (c.get("Config") or {}).get("Labels") or {}, "mounts": mounts})
    return found


def is_lanes(c, name, folders):
    if "docker-heavy.run" in c["labels"]:
        return False
    label = c["labels"].get("afa.lane")
    if label is not None:
        return label == name
    return any(under(source, folder) for source in c["mounts"] for folder in folders)


def named(text, word):
    return bool(word) and re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(word), text) is not None


def remove_containers(name, folders, handoff):
    """Returns the bind sources of every container that stays."""
    kept_mounts = []
    for c in containers():
        if not is_lanes(c, name, folders):
            kept_mounts += c["mounts"]
            continue
        if named(handoff, c["name"]) or named(handoff, c["id"][:12]):
            say("kept: container %s (handoff.md names it)" % c["name"])
            kept_mounts += c["mounts"]
            continue
        if DRY:
            say("would remove: container %s" % c["name"])
            continue
        rc, _ = docker("rm", "-f", "-v", c["id"])
        say("removed: container %s" % c["name"] if rc == 0 else "could not remove: container %s" % c["name"])
        if rc:
            kept_mounts += c["mounts"]
    if not shutil.which("docker"):
        return kept_mounts
    for kind in ("volume", "network"):
        rc, out = docker(kind, "ls", "--filter", "label=afa.lane=" + name, "--format", "{{.Name}}")
        for item in out.split() if rc == 0 else []:
            if named(handoff, item):
                say("kept: %s %s (handoff.md names it)" % (kind, item))
            elif DRY:
                say("would remove: %s %s" % (kind, item))
            elif docker(kind, "rm", item)[0] == 0:
                say("removed: %s %s" % (kind, item))
            else:
                say("kept: %s %s (still in use)" % (kind, item))
    return kept_mounts


# ---- files

def held_paths():
    """Every path a running process of this user stands in, has open or listens on."""
    held = set()
    for proc in glob.glob("/proc/[0-9]*"):
        links = [proc + "/cwd", proc + "/exe"]
        try:
            links += [proc + "/fd/" + n for n in os.listdir(proc + "/fd")]
        except OSError:
            pass
        for link in links:
            try:
                held.add(os.readlink(link))
            except OSError:
                pass
    try:
        with open("/proc/net/unix", errors="replace") as f:
            for line in f:
                last = line.split()[-1]
                if last.startswith("/"):
                    held.add(last)
    except (OSError, IndexError):
        pass
    return held


def git(folder, *args):
    try:
        p = subprocess.run(("git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", folder) + args,
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return p.returncode, p.stdout.strip()


def holds_work(entry):
    """The first git folder inside entry (three levels) with something that exists nowhere else, else None. A clone with no remote
    is a throwaway (tests make them all day); one that cannot be read counts as work."""
    if not os.path.isdir(entry) or os.path.islink(entry):
        return None
    base = entry.rstrip("/").count("/")
    for folder, dirs, files in os.walk(entry):
        linked = ".git" in files
        if linked or ".git" in dirs:
            rc, remotes = git(folder, "remote")
            if linked or rc or remotes:
                rc2, dirty = git(folder, "status", "--porcelain")
                if rc or rc2 or dirty:
                    return folder
                if not linked:
                    rc3, ahead = git(folder, "log", "--branches", "HEAD", "--not", "--remotes", "-1", "--format=%h")
                    rc4, stashed = git(folder, "stash", "list")
                    if rc3 or rc4 or ahead or stashed:
                        return folder
        if ".git" in dirs:
            dirs.remove(".git")
        if folder.count("/") - base >= 2:
            dirs[:] = []
    return None


def remove_path(path, handoff, held, mounted, stays=()):
    """One file or folder of the lane's. True when it is gone."""
    if any(under(w, path) for w in stays):
        say("kept: %s (a work copy that stays is in it)" % path)
        return False
    if handoff and (path in handoff or named(handoff, os.path.basename(path))):
        say("kept: %s (handoff.md names it)" % path)
        return False
    if any(under(h, path) for h in held):
        say("kept: %s (a running process holds it)" % path)
        return False
    if any(under(m, path) or under(path, m) for m in mounted):
        say("kept: %s (a container that stays mounts it)" % path)
        return False
    work = holds_work(path)
    if work:
        say("kept: %s (git work only here: %s)" % (path, work))
        return False
    if DRY:
        say("would remove: %s" % path)
        return False
    try:
        if os.path.islink(path) or not os.path.isdir(path):
            os.unlink(path)
        else:
            for folder in (row[0] for row in os.walk(path)):   # a read-only folder (a module cache) would stop the removal
                s = os.lstat(folder)
                if s.st_uid == UID and stat.S_ISDIR(s.st_mode):
                    os.chmod(folder, stat.S_IMODE(s.st_mode) | 0o700)
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass
    gone = not os.path.lexists(path)
    say("removed: %s" % path if gone else "could not remove all of: %s" % path)
    return gone


# ---- work copies (git worktrees)

# What a build makes again. Anything else that git ignores keeps the copy.
BUILT_DIRS = {"node_modules", "__pycache__", ".next", "dist", "build", "out", "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache",
              ".turbo", ".svelte-kit", ".vite"}
BUILT_FILES = ("*.pyc", "*.tsbuildinfo", ".eslintcache", "next-env.d.ts")
SETTINGS_FILES = (".env", ".env.*", "*.env", ".npmrc", ".dev.vars")
HALF_DONE = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply")


def read_small(path):
    try:
        with open(path, errors="replace") as f:
            return f.read(65536)
    except OSError:
        return ""


def worktree_calls(sid, limit):
    """(command, asked, answered) of each shell call in a session, or its subagents, that runs `worktree add`."""
    found = []
    for main in transcripts(sid):
        if not new_session(main, limit):
            continue
        for path in [main] + glob.glob(main[:-len(".jsonl")] + "/subagents/**/*.jsonl", recursive=True):
            asked = {}
            try:
                with open(path, errors="replace") as f:
                    for line in f:
                        if "worktree" not in line and not any(i in line for i in asked):
                            continue
                        try:
                            record = json.loads(line)
                            when = stamp_of(record.get("timestamp"))
                            parts = record["message"]["content"]
                        except (ValueError, AttributeError, KeyError, TypeError):
                            continue
                        for part in parts if isinstance(parts, list) else []:
                            if not isinstance(part, dict) or when is None:
                                continue
                            if part.get("type") == "tool_use" and part.get("name") == "Bash":
                                command = str((part.get("input") or {}).get("command"))
                                if "worktree add" in command:
                                    asked[part.get("id") or ""] = (command, when)
                            elif part.get("type") == "tool_result" and part.get("tool_use_id") in asked:
                                command, start = asked.pop(part["tool_use_id"])
                                found.append((command, start, when))
            except OSError:
                pass
    return found


def copies_of(name, sids, limit):
    """(work copy, its git folder) for each one this lane made: lane.sh marked it for the lane, or a shell call of one of the lane's own
    sessions that names it ran `worktree add` while it was being created."""
    calls = [c for sid in sids for c in worktree_calls(sid, limit)]
    base = os.path.expanduser("~/repos")
    out = []
    for depth in ("", "*", "*/*"):
        for gd in sorted(glob.glob(os.path.join(base, depth, ".git", "worktrees", "*"))):
            wt = read_small(os.path.join(gd, "gitdir")).strip()
            if not wt.endswith("/.git") or not os.path.isdir(wt[:-5]):
                continue
            wt = wt[:-5]
            try:
                born = os.stat(os.path.join(gd, "commondir")).st_mtime   # written once, when the copy is made
            except OSError:
                continue
            if born < limit:
                continue
            if read_small(os.path.join(gd, "afa-lane")).strip() == name or any(
                    start - 2 <= born <= end + 2 and (wt in command or named(command, os.path.basename(wt)))
                    for command, start, end in calls):
                out.append((wt, gd))
    return out


def built(wt, rel):
    """True when the ignored path is something a build makes again, with no settings file in it."""
    parts = rel.split("/")
    if "node_modules" in parts:
        return True   # a .env inside a package is the package's
    def settings(n):
        return any(fnmatch.fnmatch(n, p) for p in SETTINGS_FILES)
    if settings(parts[-1]):
        return False
    if not any(p in BUILT_DIRS for p in parts):
        return any(fnmatch.fnmatch(parts[-1], p) for p in BUILT_FILES)
    for folder, dirs, files in os.walk(os.path.join(wt, rel)):
        if ".git" in dirs or ".git" in files or any(settings(n) for n in files):
            return False
        dirs[:] = [d for d in dirs if d != "node_modules"]
    return True


def why_kept(wt, gd, open_names, held, panes, mounted):
    """Why this work copy stays, or None when nothing in it is only here."""
    if not ours(wt):
        return "it is not a plain folder of this user's"
    if os.path.exists(os.path.join(gd, "locked")):
        return "it is locked"
    if any(under(p, wt) for p in panes):
        return "a window stands in it"
    if any(under(h, wt) for h in held):
        return "a running process holds it"
    if any(under(m, wt) or under(wt, m) for m in mounted):
        return "a container that stays mounts it"
    for col in index_rows():
        if len(col) > 5 and col[1] in open_names:
            notes = read_small(col[5]) + read_small(os.path.join(os.path.dirname(col[5]), "handoff.md"))
            if wt in notes or named(notes, os.path.basename(wt)):
                return "the open lane %s names it" % col[1]
    if any(os.path.exists(os.path.join(gd, f)) for f in HALF_DONE):
        return "a merge or rebase is half done in it"
    rc, ahead = git(wt, "log", "HEAD", "--not", "--remotes", "-1", "--format=%h")
    if rc:
        return "git cannot read it"
    if ahead:
        return "commit %s is not pushed" % ahead
    rc, listed = git(wt, "ls-files", "-v")
    if rc or any(line[0].islower() or line[0] == "S" for line in listed.splitlines()):
        return "git is told not to look at changes in some of its files"
    rc, out = git(wt, "status", "--porcelain", "-z", "--ignored=matching", "--untracked-files=all")
    if rc:
        return "git cannot read it"
    for entry in filter(None, out.split("\0")):
        if not entry.startswith("!! "):
            return "it has uncommitted or untracked work (%s)" % entry.split(None, 1)[-1]
        if not built(wt, entry[3:].rstrip("/")):
            return "it holds %s, which git ignores and no build makes again" % entry[3:]
    return None


def remove_copy(wt, gd):
    """`git worktree remove` with no --force. In a session of its own, so the caller's time limit cannot leave half a copy."""
    try:
        subprocess.Popen(("git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "--git-dir",
                          os.path.dirname(os.path.dirname(gd)), "worktree", "remove", wt), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).wait(timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return not os.path.lexists(wt)


def remove_copies(name, sids, open_names, panes, mounted):
    """Remove the lane's finished work copies; each kept one is said, with why, and listed in the lane's folder. Returns the kept ones."""
    stays = []
    kept, held = [], None
    for wt, gd in copies_of(name, sids, since()):
        held = held_paths() if held is None else held
        why = why_kept(wt, gd, open_names, held, panes, mounted)
        if why:
            kept.append("%s: %s" % (wt, why))
            stays.append(wt)
            say("kept: work copy %s (%s)" % (wt, why))
        elif DRY:
            say("would remove: work copy %s" % wt)
        else:
            say("removed: work copy %s" % wt if remove_copy(wt, gd) else "could not remove: work copy %s" % wt)
    folders = [os.path.dirname(col[5]) for col in index_rows() if len(col) > 5 and col[1] == name]
    if kept and folders and os.path.isdir(folders[-1]) and not DRY:
        with open(os.path.join(folders[-1], "workcopies-kept.txt"), "w") as f:
            f.write("".join(line + "\n" for line in kept))
    return stays


# ---- the three events

def recycle(name, handoff_file, transcript):
    try:
        with open(handoff_file, errors="replace") as f:
            handoff = f.read()
    except OSError:
        say("kept everything: %s cannot be read, so what the next session needs is unknown" % handoff_file)
        return
    tmp = tmp_of(name)
    scratch = sorted(scratch_of(transcript)) if transcript and new_session(transcript, since()) else []
    folders = ([tmp] if ours(tmp) else []) + [s for s in scratch if ours(s)]
    mounted = remove_containers(name, folders, handoff)
    held = held_paths()
    if ours(tmp):   # the folder itself stays: the running lane's TMPDIR points at it
        for entry in sorted(os.listdir(tmp)):
            remove_path(os.path.join(tmp, entry), handoff, held, mounted)
    for folder in scratch:
        if ours(folder):
            if folder + "/" in handoff:
                say("kept: %s (handoff.md names a file in it)" % folder)
            else:
                remove_path(folder, handoff, held, mounted)


def close(name, open_names=(), panes=()):
    """True when nothing of the lane's is left; a work copy that stays for a reason does not count."""
    live = {sid for other in open_names if valid(other) for sid in sessions_of(other)}
    keep = {s for sid in live for t in transcripts(sid) for s in scratch_of(t)}
    mine = [sid for sid in sessions_of(name) if sid not in live]
    folders = set()
    limit = since()
    for sid in mine:
        new = [t for t in transcripts(sid) if new_session(t, limit)]
        for t in new:
            folders |= scratch_of(t) - keep
        if new:
            folders |= set(glob.glob(os.path.join(claude_root(), "*", sid)))
    tmp = tmp_of(name)
    folders = sorted(f for f in folders if ours(f))
    mounted = remove_containers(name, folders + ([tmp] if ours(tmp) else []), "")
    stays = remove_copies(name, mine, open_names, panes, mounted)   # before the temp folders: a copy can be inside one
    held = held_paths()
    left = [f for f in folders if not remove_path(f, "", held, mounted, stays)]
    if ours(tmp):   # entry by entry: one kept thing does not keep the rest
        left += [e for e in sorted(os.listdir(tmp)) if not remove_path(os.path.join(tmp, e), "", held, mounted, stays)]
        if not DRY and not any(under(m, tmp) or under(tmp, m) for m in mounted) and not any(under(h, tmp) for h in held):
            try:
                os.rmdir(tmp)
                say("removed: %s" % tmp)
            except OSError:
                left.append(tmp)
        elif not DRY:
            left.append(tmp)
    return not left


def labelled_names():
    if not shutil.which("docker"):
        return set()
    rc, out = docker("ps", "-a", "--filter", "label=afa.lane", "--format", '{{.Label "afa.lane"}}')
    if rc:
        raise DockerSilent()
    return set(out.split())


def sweep(open_names, panes):
    wait = float(os.environ.get("LANE_GONE_SECS") or 1800)
    marks = os.path.join(state(), ".gone")
    try:
        names = set(os.listdir(tmp_root()))
    except OSError:
        names = set()
    names |= labelled_names()
    known = {col[1] for col in index_rows() if len(col) > 1}
    try:
        with open(os.path.join(os.path.dirname(state()), "fleet-up.pending"), errors="replace") as f:
            parked = {line.split("\t")[0].strip() for line in f}   # waiting for a later restart: not closed
    except OSError:
        parked = set()
    for name in sorted(n for n in names if valid(n) and n in known):
        mark = os.path.join(marks, name)
        if name in open_names or name in parked or any(under(p, tmp_of(name)) for p in panes):
            if os.path.exists(mark) and not DRY:
                os.unlink(mark)
            continue
        if not os.path.exists(mark):
            if not DRY:
                os.makedirs(marks, exist_ok=True)
                open(mark, "w").close()
            if wait > 0:
                continue
        if os.path.exists(mark) and time.time() - os.stat(mark).st_mtime < wait:
            continue
        if close(name, open_names, panes) and os.path.exists(mark) and not DRY:
            os.unlink(mark)


def main():
    global DRY
    ap = argparse.ArgumentParser(prog="lane_leftovers.py")
    ap.add_argument("--dry-run", action="store_true")
    sub = ap.add_subparsers(dest="word", required=True)
    for word in ("path", "tmpdir", "close"):
        sub.add_parser(word).add_argument("name")
    r = sub.add_parser("recycle")
    r.add_argument("name")
    r.add_argument("--handoff", required=True)
    r.add_argument("--transcript", default="")
    s = sub.add_parser("sweep")
    s.add_argument("--open", action="append", default=[])
    s.add_argument("--pane", action="append", default=[])
    a = ap.parse_args()
    DRY = a.dry_run
    if a.word != "sweep" and not valid(a.name):
        ap.error("not a lane name: %r" % a.name)
    try:
        if a.word == "path":
            say(tmp_of(a.name))
        elif a.word == "tmpdir":
            say(make_tmp(a.name))
        elif a.word == "recycle":
            recycle(a.name, a.handoff, a.transcript)
        elif a.word == "close":
            close(a.name)
        else:
            sweep(set(a.open), a.pane)
    except DockerSilent:
        say("kept everything: Docker did not answer, so what mounts what is unknown; a later run tries again")
        return 1
    except OSError as e:
        print("lane_leftovers.py: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

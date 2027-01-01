#!/usr/bin/env python3
"""Install the hub's hand-off gate on this machine: six files copied, one settings entry set. Nothing else.
Use when: a person arms or updates the hand-off gate (1 Jan 2027: the hub takes on nothing new from 35% free, and /clear and /prep stay
last on the screen) or switches it off.

A person runs it in a terminal, on a copy of this repo at the merged commit (never a session against the live ~/.claude). One command,
with the merged commit id in place of COMMIT:

  git -C ~/repos/Claude_Commandz fetch -q origin && T=$(mktemp -d) && git -C ~/repos/Claude_Commandz archive COMMIT global/.claude | tar -x -C "$T" && python3 "$T/global/.claude/scripts/install_hub_handoff_guard.py"

  --uninstall   put the hub-handoff-guard entry and file out again (the other files stay; the run's undo.sh puts every file back)
  --dry-run     say what would change, change nothing

In this order, because a settings entry that points at a missing file makes every matched tool call fail:
  1. copies the files in FILES into ~/.claude (placeholder text left by the history scrub in the new hook stops the run), and stops
     before changing anything if settings.json runs neither context-warn.py nor lane-watch-guard.py;
  2. sets one PreToolUse entry (matcher "Write|Edit|MultiEdit|Agent|Task|Workflow", timeout 10) in ~/.claude/settings.json, parsed as
     JSON, written back with its own indent. A settings file that is not valid JSON is left alone.
hub-handoff-guard.py reads ~/.claude/scripts/handoff_check.py at run time and needs its HUB_MAX_BYTES and problems(hub=) (the live copy
has both since PR 216); the run stops if they are missing. It then proves the result: by running the registered command, a hub hand-off
with a Lessons heading must be refused with the hook's own words, a good one allowed, and an Agent call from a gated session refused.
Backups and an undo.sh go to ~/.claude/state/hub-handoff-guard-backups/<stamp>/. Off switches: the undo.sh, --uninstall, or
HUB_HANDOFF_GUARD=off in the environment (the guard only).
Not part of install_global.py or install_scripts.py. Exit 0 = PASS, 1 = FAIL (after undoing itself), 2 = could not start.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

HOOK_NAME = "hub-handoff-guard.py"
COMMAND = "python3 -I ~/.claude/hooks/hub-handoff-guard.py"
# The other files of the gate, (path under ~/.claude, mode). Scripts and hooks go before the settings entry.
FILES = [
    ("scripts/lane.sh", 0o755),
    ("scripts/lane_watch.sh", 0o755),
    ("hooks/context-warn.py", 0o755),
    ("hooks/lane-watch-guard.py", 0o755),
    ("commands/prep.md", 0o644),
]
ENTRY = {"matcher": "Write|Edit|MultiEdit|Agent|Task|Workflow", "hooks": [{"type": "command", "command": COMMAND, "timeout": 10}]}
REFUSED_WORDS = "hub-handoff-guard: this hub hand-off fails the check"
PLACEHOLDER_RE = re.compile(rb"@example\.(?:com|org|net)|REDACTED|<redacted|PLACEHOLDER", re.I)
BAD = "# Hand-off\n## Lessons\nx\n"
GOOD = "# Hand-off\n## Done\nx\n## Waiting\ny\n## Lanes\nz\n"


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install_sound_gate_guard as SGG  # noqa: E402  the file helpers (same folder), so the JSON and atomic-write rules stay in one place

Stop = SGG.Stop  # a reason to stop; code 2 = nothing changed yet, 1 = something changed and was put back


def _sgg():
    return SGG


def registered(settings):
    return [h for g in settings.get("hooks", {}).get("PreToolUse", []) for h in g.get("hooks", []) if h.get("command") == COMMAND]


def add_entry(settings):
    """True when the entry was added, or its matcher changed (an older entry covers Write and Edit only)."""
    groups = [g for g in settings.get("hooks", {}).get("PreToolUse", []) if any(h.get("command") == COMMAND for h in g.get("hooks", []))]
    if len(groups) == 1 and groups[0].get("matcher") == ENTRY["matcher"]:
        return False
    remove_entry(settings)
    settings.setdefault("hooks", {}).setdefault("PreToolUse", []).append(json.loads(json.dumps(ENTRY)))
    return True


def remove_entry(settings):
    removed = False
    groups = settings.get("hooks", {}).get("PreToolUse", [])
    for group in list(groups):
        before = len(group.get("hooks", []))
        group["hooks"] = [h for h in group.get("hooks", []) if h.get("command") != COMMAND]
        if len(group["hooks"]) != before:
            removed = True
            if not group["hooks"]:
                groups.remove(group)
    return removed


def smoke(home, settings):
    """None when the guard works, else the exact failure."""
    if not registered(settings):
        return "settings.json has no PreToolUse entry for the guard"
    cmd = registered(settings)[0]["command"].replace("~/.claude", home)
    with tempfile.TemporaryDirectory(prefix="hhg-smoke-") as scratch:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.dirname(home)}
        target = os.path.join(home, "state", "hub-handoff-smoke.md")
        for content, want in ((BAD, 2), (GOOD, 0)):
            payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": target, "content": content}, "cwd": scratch})
            try:
                r = subprocess.run(["sh", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=30)
            except subprocess.TimeoutExpired:
                return "smoke: the hook did not answer in 30 seconds"
            if r.returncode != want:
                return f"smoke: exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}"
            if want == 2 and REFUSED_WORDS not in r.stderr:
                return f"smoke: refused, but not with the hook's words; stderr: {r.stderr.strip()[:200]}"
        marker = os.path.join(home, "state", "hub-gate.hhg-smoke")
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="ascii") as f:
            f.write("smoke\n")
        try:
            payload = json.dumps({"tool_name": "Agent", "tool_input": {"description": "x"}, "session_id": "hhg-smoke", "cwd": scratch})
            r = subprocess.run(["sh", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=30)
        except subprocess.TimeoutExpired:
            return "smoke: the hook did not answer in 30 seconds"
        finally:
            os.remove(marker)
        if r.returncode != 2 or "the gate is closed" not in r.stderr:
            return f"smoke: a gated Agent call was not refused (exit {r.returncode}); stderr: {r.stderr.strip()[:200]}"
    return None


def check_ready(home):
    path = os.path.join(home, "scripts", "handoff_check.py")
    data = _sgg().read_bytes(path)
    if data is None:
        raise Stop(f"{path} is missing; the hook reads its check from there (install the scripts first)")
    if b"HUB_MAX_BYTES" not in data or b"hub=" not in data:
        raise Stop(f"{path} has no hub check (HUB_MAX_BYTES, problems(hub=)); update the scripts first")


def check_registered(settings, settings_path):
    """The gate also lives in two hooks this run only copies; unregistered, they would never run."""
    commands = " ".join(str(h.get("command", "")) for groups in settings.get("hooks", {}).values() for g in groups for h in g.get("hooks", []))
    missing = [name for name in ("context-warn.py", "lane-watch-guard.py") if name not in commands]
    if missing:
        raise Stop(f"{settings_path} registers no hook that runs {' or '.join(missing)}; register it first (the gate would not close or hold)")


def backup(home, before):
    sgg = _sgg()
    folder = os.path.join(home, "state", "hub-handoff-guard-backups", datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lines = ["#!/bin/sh", "# puts back the files this run touched", "set -e"]
    for i, (path, data) in enumerate(before.items()):
        if data is None:
            lines.append(f'rm -f "{path}"')
        else:
            copy = os.path.join(folder, f"{i}-{os.path.basename(path)}")
            # cp -p below puts back the copy's mode, so the copy takes the live file's (a script restored as 0600 would not run)
            sgg.write_atomic(copy, data, os.stat(path).st_mode & 0o777)
            lines.append(f'cp -p "{copy}" "{path}"')
    sgg.write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(lines) + "\n").encode(), 0o755)
    return folder


def restore(before):
    sgg = _sgg()
    for path, data in reversed(list(before.items())):
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        else:
            sgg.write_atomic(path, data, 0o755 if path.endswith(".py") else None)


def install(home, source_root, dry):
    sgg = _sgg()
    src = os.path.join(source_root, "hooks", HOOK_NAME)
    data = sgg.read_bytes(src)
    if data is None:
        raise Stop(f"the file is missing: {src}")
    if PLACEHOLDER_RE.search(data):
        raise Stop(f"{src} carries placeholder text from the scrub; not installing it")
    check_ready(home)
    others = []  # (live path, new bytes, mode)
    for rel, mode in FILES:
        new = sgg.read_bytes(os.path.join(source_root, rel))
        if new is None:
            raise Stop(f"the file is missing: {os.path.join(source_root, rel)}")
        others.append((os.path.join(home, rel), new, mode))
    settings_path = os.path.join(home, "settings.json")
    raw = sgg.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    new_settings = sgg.parse_settings(raw, settings_path)
    check_registered(new_settings, settings_path)
    added = add_entry(new_settings)
    dest = os.path.join(home, "hooks", HOOK_NAME)
    old = sgg.read_bytes(dest)
    need = old != data
    print(f"{'hooks/' + HOOK_NAME:30} {'copy to ' + dest if need else 'already current'}")
    print(f"{'settings entry':30} {'add to ' + settings_path if added else 'already registered'}")
    changed = [(path, new, mode) for path, new, mode in others if sgg.read_bytes(path) != new]
    for path, _new, _mode in others:
        print(f"{os.path.relpath(path, home):30} {'copy to ' + path if any(path == c[0] for c in changed) else 'already current'}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {path: sgg.read_bytes(path) for path, _new, _mode in changed}
    before.update({dest: old, settings_path: raw})
    folder = backup(home, before) if (need or added or changed) else None
    try:
        for path, new, mode in changed:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            sgg.write_atomic(path, new, mode)  # atomic: a running watcher keeps reading the file it opened
        if need:
            sgg.write_atomic(dest, data, 0o755)  # the file first, the entry after it
        if added:
            sgg.write_atomic(settings_path, sgg.dump(new_settings, raw))
        failure = smoke(home, sgg.parse_settings(sgg.read_bytes(settings_path), settings_path))
    except Stop:
        raise
    except Exception as e:
        failure = f"{type(e).__name__}: {e}"
    if failure:
        restore(before)
        raise Stop(f"{failure}; every file put back" + (f" (backup {folder})" if folder else ""), 1)
    print(f"sha256 {hashlib.sha256(data).hexdigest()}  {HOOK_NAME}")
    return "PASS the hand-off gate is installed; a gated Agent call and a hub hand-off with a Lessons heading are refused" + (f" (backup {folder}; undo: sh {folder}/undo.sh)" if folder else " (nothing needed changing)")


def uninstall(home, dry):
    sgg = _sgg()
    hook = os.path.join(home, "hooks", HOOK_NAME)
    settings_path = os.path.join(home, "settings.json")
    old, raw = sgg.read_bytes(hook), sgg.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; nothing to remove from")
    new_settings = sgg.parse_settings(raw, settings_path)
    removed = remove_entry(new_settings)
    print(f"settings entry: {'remove from ' + settings_path if removed else 'not registered in ' + settings_path}")
    print(f"hook file:      {'remove ' + hook if old is not None else 'not present at ' + hook}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {hook: old, settings_path: raw}
    folder = backup(home, before) if (removed or old is not None) else None
    try:
        if removed:  # the entry first: a missing file with the entry still in place breaks every call
            sgg.write_atomic(settings_path, sgg.dump(new_settings, raw))
        if old is not None:
            os.remove(hook)
        if registered(sgg.parse_settings(sgg.read_bytes(settings_path), settings_path)) or os.path.exists(hook):
            raise Stop("the entry or the file is still there after removal")
    except Exception as e:
        restore(before)
        raise Stop(f"{e}; both files put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the hub hand-off guard is switched off: entry and file removed" + (f" (backup {folder})" if folder else "")


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--home", default=os.path.expanduser("~/.claude"), help="the folder to install into (default ~/.claude)")
    ap.add_argument("--source", default=os.path.join(here, ".."), help="the global/.claude folder to copy from")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    home = os.path.abspath(os.path.expanduser(a.home))
    try:
        line = uninstall(home, a.dry_run) if a.uninstall else install(home, os.path.abspath(a.source), a.dry_run)
    except Stop as e:
        print(f"FAIL {e}")
        return e.code
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())

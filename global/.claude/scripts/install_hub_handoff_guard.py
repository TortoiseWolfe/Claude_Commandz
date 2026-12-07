#!/usr/bin/env python3
"""Install the hub hand-off guard on this machine: one hook file copied, one settings entry added. Nothing else.
Use when: a person arms hub-handoff-guard.py (workspace ticket 96, merged in PR 291 but never installed) or switches it off.

A person runs it in a terminal, from a checkout of this repo at the merged commit (never a session against the live ~/.claude):

  python3 global/.claude/scripts/install_hub_handoff_guard.py              install or update (safe to run twice)
  python3 global/.claude/scripts/install_hub_handoff_guard.py --uninstall  the off switch: entry out first, then the hook file
  python3 global/.claude/scripts/install_hub_handoff_guard.py --dry-run    say what would change, change nothing

In this order, because a settings entry that points at a missing file makes every Write and Edit call fail:
  1. copies hooks/hub-handoff-guard.py into ~/.claude/hooks/ (the placeholder text the history scrub leaves behind stops the run);
  2. merges one PreToolUse entry (matcher "Write|Edit|MultiEdit", timeout 10) into ~/.claude/settings.json, parsed as JSON, added only
     if not already there, written back with its own indent. A settings file that is not valid JSON is left alone.
The hook reads ~/.claude/scripts/handoff_check.py at run time and needs its HUB_MAX_BYTES and problems(hub=) (the live copy has both
since PR 216); the run stops if they are missing. It then proves the result by running the registered command: a hub hand-off with a
Lessons heading must be refused with the hook's own words and a good one allowed. Backups and an undo.sh go to
~/.claude/state/hub-handoff-guard-backups/<stamp>/. Off switches: --uninstall, or HUB_HANDOFF_GUARD=off in the environment.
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
ENTRY = {"matcher": "Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": COMMAND, "timeout": 10}]}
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
    if registered(settings):
        return False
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
    return None


def check_ready(home):
    path = os.path.join(home, "scripts", "handoff_check.py")
    data = _sgg().read_bytes(path)
    if data is None:
        raise Stop(f"{path} is missing; the hook reads its check from there (install the scripts first)")
    if b"HUB_MAX_BYTES" not in data or b"hub=" not in data:
        raise Stop(f"{path} has no hub check (HUB_MAX_BYTES, problems(hub=)); update the scripts first")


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
            sgg.write_atomic(copy, data, 0o600)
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
    settings_path = os.path.join(home, "settings.json")
    raw = sgg.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    new_settings = sgg.parse_settings(raw, settings_path)
    added = add_entry(new_settings)
    dest = os.path.join(home, "hooks", HOOK_NAME)
    old = sgg.read_bytes(dest)
    need = old != data
    print(f"{'hooks/' + HOOK_NAME:30} {'copy to ' + dest if need else 'already current'}")
    print(f"{'settings entry':30} {'add to ' + settings_path if added else 'already registered'}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {dest: old, settings_path: raw}
    folder = backup(home, before) if (need or added) else None
    try:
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
    return "PASS the hub hand-off guard is installed and refuses a hand-off with a Lessons heading" + (f" (backup {folder})" if folder else " (nothing needed changing)")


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

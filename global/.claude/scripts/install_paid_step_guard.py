#!/usr/bin/env python3
"""Install the paid-step guard on this machine: one hook file copied, one settings entry added. Nothing else.
Use when: a person arms paid-step-guard.py (a paid step on a client's account stops at the amount the client OK'd) or switches it off.

A person runs it in a terminal, from a checkout of this repo at the merged commit (never a session against the live ~/.claude):

  python3 global/.claude/scripts/install_paid_step_guard.py              install or update (safe to run twice)
  python3 global/.claude/scripts/install_paid_step_guard.py --uninstall  the off switch: entry out first, then the hook file
  python3 global/.claude/scripts/install_paid_step_guard.py --dry-run    say what would change, change nothing

In this order, because a settings entry that points at a missing file makes every Bash call fail:
  1. copies hooks/paid-step-guard.py into ~/.claude/hooks/;
  2. merges one PreToolUse entry (matcher "Bash|PowerShell", timeout 10) into ~/.claude/settings.json.
The hook reads commands with the parser in the live docker-first-guard.py, so that must be installed first. The run then proves the
result with an empty HOME: a free command passes and a paid one is refused (nothing is run, so nothing is billed). Backups and an
undo.sh go to ~/.claude/state/paid-step-guard-backups/<stamp>/. Exit 0 = PASS, 1 = FAIL (after undoing itself), 2 = could not start.

The guard also needs the private list of client accounts, ~/.config/afa/paid-guard.json. This does not write it: while it is
missing, every paid step is refused.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

HOOK_NAME = "paid-step-guard.py"
PARSER_NAME = "docker-first-guard.py"
PARSER_NEEDS = (b"QUOTED", b"def get_tokens", b"def split_segments", b"def update_cwd", b"def command_start",
                b"def strip_heredocs", b"def shell_inner_command")
COMMAND = "python3 -I ~/.claude/hooks/paid-step-guard.py"
ENTRY = {"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": COMMAND, "timeout": 10}]}
REFUSED_WORDS = "paid-step-guard: refused"
FREE = "ls"
PAID = " ".join(("aws", "ssm", "-".join(("start", "session")), "--target", "mi-0123456789abcdef0"))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install_sound_gate_guard as SGG  # noqa: E402  the file helpers (same folder), so the JSON and atomic-write rules stay in one place

Stop = SGG.Stop  # a reason to stop; code 2 = nothing changed yet, 1 = something changed and was put back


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
    command = registered(settings)[0]["command"].replace("~/.claude", home)
    with tempfile.TemporaryDirectory(prefix="psg-smoke-") as scratch:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": scratch}
        for asked, want in ((FREE, 0), (PAID, 2)):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": asked}, "cwd": scratch})
            try:
                r = subprocess.run(["sh", "-c", command], input=payload, capture_output=True, text=True, env=env, timeout=30)
            except subprocess.TimeoutExpired:
                return "smoke: the hook did not answer in 30 seconds"
            if r.returncode != want:
                return f"smoke: exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}"
            if want == 2 and REFUSED_WORDS not in r.stderr:
                return f"smoke: refused, but not with the hook's words; stderr: {r.stderr.strip()[:200]}"
    return None


def backup(home, before):
    folder = os.path.join(home, "state", "paid-step-guard-backups", datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lines = ["#!/bin/sh", "# puts back the files this run touched", "set -e"]
    for i, (path, data) in enumerate(reversed(list(before.items()))):  # settings first, so no entry ever outlives its file
        if data is None:
            lines.append(f'rm -f "{path}"')
        else:
            copy = os.path.join(folder, f"{i}-{os.path.basename(path)}")
            SGG.write_atomic(copy, data, 0o600)
            lines.append(f'cp "{copy}" "{path}"')
    SGG.write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(lines) + "\n").encode(), 0o755)
    return folder


def restore(before):
    for path, data in reversed(list(before.items())):
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        else:
            SGG.write_atomic(path, data, 0o755 if path.endswith(".py") else None)


def install(home, source_root, dry):
    source = os.path.join(source_root, "hooks", HOOK_NAME)
    data = SGG.read_bytes(source)
    if data is None:
        raise Stop(f"the file is missing: {source}")
    parser = SGG.read_bytes(os.path.join(home, "hooks", PARSER_NAME)) or b""
    if not all(part in parser for part in PARSER_NEEDS):
        raise Stop(f"the live {PARSER_NAME} is missing or too old; install it first (install_docker_first_guard.py)")
    settings_path = os.path.join(home, "settings.json")
    raw = SGG.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    new_settings = SGG.parse_settings(raw, settings_path)
    added = add_entry(new_settings)
    dest = os.path.join(home, "hooks", HOOK_NAME)
    old = SGG.read_bytes(dest)
    need = old != data
    print(f"{'hooks/' + HOOK_NAME:30} {'copy to ' + dest if need else 'already current'}")
    print(f"{'settings entry':30} {'add to ' + settings_path if added else 'already registered'}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {dest: old, settings_path: raw}
    folder = backup(home, before) if (need or added) else None
    try:
        if need:
            SGG.write_atomic(dest, data, 0o755)  # the file first, the entry after it
        if added:
            SGG.write_atomic(settings_path, SGG.dump(new_settings, raw))
        failure = smoke(home, SGG.parse_settings(SGG.read_bytes(settings_path), settings_path))
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"
    if failure:
        restore(before)
        raise Stop(f"{failure}; every file put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the paid-step guard is installed and refuses a paid step" + (f" (backup {folder})" if folder else " (nothing needed changing)")


def uninstall(home, dry):
    hook = os.path.join(home, "hooks", HOOK_NAME)
    settings_path = os.path.join(home, "settings.json")
    old, raw = SGG.read_bytes(hook), SGG.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; nothing to remove from")
    new_settings = SGG.parse_settings(raw, settings_path)
    removed = remove_entry(new_settings)
    print(f"settings entry: {'remove from ' + settings_path if removed else 'not registered in ' + settings_path}")
    print(f"hook file:      {'remove ' + hook if old is not None else 'not present at ' + hook}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {hook: old, settings_path: raw}
    folder = backup(home, before) if (removed or old is not None) else None
    try:
        if removed:  # the entry first: a missing file with the entry still in place breaks every call
            SGG.write_atomic(settings_path, SGG.dump(new_settings, raw))
        if old is not None:
            os.remove(hook)
    except Exception as error:
        restore(before)
        raise Stop(f"{error}; both files put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the paid-step guard is switched off: entry and file removed" + (f" (backup {folder})" if folder else "")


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

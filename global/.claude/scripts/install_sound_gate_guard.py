#!/usr/bin/env python3
"""Install the sound gate's tower half on this machine: three files copied, one settings entry added. Nothing else.
Use when: a person puts the sound gate (Jonathan, 30 Nov 2026: "Your ear is the last gate for every sound change. Merge and publish are blocked
on both machines until the sound check passes and you say yes to one 8-bar clip captured from the real game.") on a machine, or updates it.

A person runs it in a terminal, from a checkout of this repo that has the merged files (never a session against the live ~/.claude):

  python3 global/.claude/scripts/install_sound_gate_guard.py              install or update (safe to run again: it adds nothing twice)
  python3 global/.claude/scripts/install_sound_gate_guard.py --uninstall  the off switch: entry out first, then the hook file (the two scripts stay)
  python3 global/.claude/scripts/install_sound_gate_guard.py --dry-run    say what would change, change nothing

In this order, because a settings entry that points at a missing file makes every Bash and edit call fail:
  1. copies scripts/sound_yes.py, then scripts/merge_gate.py, then hooks/sound-gate-guard.py (all three from beside this script's own
     folder) into ~/.claude/scripts/ and ~/.claude/hooks/;
  2. merges one PreToolUse entry (matcher "Bash|Write|Edit|MultiEdit", timeout 25) into ~/.claude/settings.json: the JSON is parsed, the entry
     added only if its command is not already there, the file written back with its own indent. A settings file that is not valid JSON is left
     alone and the run stops.
Then it proves the result by running the registered command the way Claude Code does: "ls -la" must pass and a GraphQL call whose query it
cannot read must be refused with the guard's own "BLOCKED (sound gate)" words. It prints the sha256 of the three files (they go in the note
to NX-01). The last line is "PASS ..." or "FAIL <exact reason>". On a failure after a change it puts every file back from the backup it
took first. Backups and an undo.sh go to ~/.claude/state/sound-gate-guard-backups/<stamp>/.

It is on purpose NOT part of install_global.py or install_scripts.py (the scripts installer does not read the hooks folder, and a repo-wide
sync must never arm a guard by itself). Exit 0 = PASS, 1 = FAIL (after undoing itself), 2 = could not start (nothing changed).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

HOOK_NAME = "sound-gate-guard.py"
# (folder under ~/.claude, file name, folder in this repo's global/.claude), in install order: the library first, the hook last.
FILES = (("scripts", "sound_yes.py"), ("scripts", "merge_gate.py"), ("hooks", HOOK_NAME))
# -I: the guard starts from known code only, so a stray file or a PYTHON variable cannot change how it behaves.
COMMAND = "python3 -I ~/.claude/hooks/sound-gate-guard.py"
ENTRY = {"matcher": "Bash|Write|Edit|MultiEdit", "hooks": [{"type": "command", "command": COMMAND, "timeout": 25}]}
REFUSED_WORDS = "BLOCKED (sound gate)"
PLACEHOLDER_RE = re.compile(rb"@example\.(?:com|org|net)|REDACTED|<redacted|PLACEHOLDER", re.I)


class Stop(Exception):
    """A reason to stop; code 2 = nothing changed yet, 1 = something changed and was put back."""

    def __init__(self, msg, code=2):
        super().__init__(msg)
        self.code = code


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_atomic(path, data, mode=None):
    """Write beside the target and swap in. The file keeps the mode it had; a new file gets `mode`, else 0o644."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    if mode is None:
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except FileNotFoundError:
            mode = 0o644
    fd, tmp = tempfile.mkstemp(prefix=".sgg-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise


def registered(settings):
    return [(g, h) for g in settings.get("hooks", {}).get("PreToolUse", []) for h in g.get("hooks", []) if h.get("command") == COMMAND]


def parse_settings(raw, path):
    try:
        settings = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Stop(f"{path} is not valid JSON ({e}); left alone")
    if not isinstance(settings, dict):
        raise Stop(f"{path} is not a JSON object; left alone")
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict) or not isinstance(hooks.get("PreToolUse", []), list):
        raise Stop(f"{path}: hooks or hooks.PreToolUse has an unexpected shape; left alone")
    for group in hooks.get("PreToolUse", []):
        if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list) or any(not isinstance(h, dict) for h in group.get("hooks", [])):
            raise Stop(f"{path}: a PreToolUse group has an unexpected shape; left alone")
    return settings


def dump(settings, raw):
    m = re.search(rb"\n([ \t]+)\S", raw)
    indent = 2 if not m else ("\t" if m.group(1).startswith(b"\t") else len(m.group(1)))
    text = json.dumps(settings, indent=indent, ensure_ascii=False)
    return (text + ("\n" if raw.endswith(b"\n") else "")).encode("utf-8")


def add_entry(settings):
    """True when settings had to change; a second run finds ours and adds nothing."""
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
    entries = registered(settings)
    if not entries:
        return "settings.json has no PreToolUse entry for the guard"
    cmd = entries[0][1]["command"].replace("~/.claude", home)
    with tempfile.TemporaryDirectory(prefix="sgg-smoke-") as scratch:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": scratch}
        for text, want in (("ls -la", 0), ("gh api graphql -F query=@q.graphql", 2)):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": text}, "cwd": scratch})
            try:
                r = subprocess.run(["sh", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=30)
            except subprocess.TimeoutExpired:
                return f'smoke "{text}": the hook did not answer in 30 seconds'
            if r.returncode != want:
                return f'smoke "{text}": exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}'
            if want == 2 and REFUSED_WORDS not in r.stderr:
                return f'smoke "{text}": refused, but not with the guard\'s words; stderr: {r.stderr.strip()[:200]}'
    return None


def sources(source_root):
    """[(destination folder, name, bytes)] from this repo's global/.claude, or Stop."""
    out = []
    for folder, name in FILES:
        path = os.path.join(source_root, folder, name)
        data = read_bytes(path)
        if data is None:
            raise Stop(f"the file is missing: {path}")
        if PLACEHOLDER_RE.search(data):
            raise Stop(f"{path} carries placeholder text from the scrub; not installing it")
        out.append((folder, name, data))
    return out


def backup(home, stamp, before):
    """before: {path: bytes or None}. Writes copies and an undo.sh; returns the folder."""
    folder = os.path.join(home, "state", "sound-gate-guard-backups", stamp)
    os.makedirs(os.path.dirname(folder), exist_ok=True)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    lines = ["#!/bin/sh", "# puts back the files this run touched", "set -e"]
    for i, (path, data) in enumerate(before.items()):
        if data is None:
            lines.append(f'rm -f "{path}"')
        else:
            copy = os.path.join(folder, f"{i}-{os.path.basename(path)}")
            write_atomic(copy, data, 0o600)
            lines.append(f'cp -p "{copy}" "{path}"')
    write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(lines) + "\n").encode(), 0o755)
    return folder


def restore(before):
    for path, data in reversed(list(before.items())):
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        else:
            write_atomic(path, data, 0o755 if path.endswith(".py") else None)


def install(home, source_root, dry):
    files = sources(source_root)
    settings_path = os.path.join(home, "settings.json")
    settings_before = read_bytes(settings_path)
    if settings_before is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    settings = parse_settings(settings_before, settings_path)
    new_settings = json.loads(json.dumps(settings))
    added = add_entry(new_settings)
    before, todo = {}, []
    for folder, name, data in files:
        dest = os.path.join(home, folder, name)
        before[dest] = read_bytes(dest)
        need = before[dest] != data
        todo.append((dest, data, need))
        print(f"{folder + '/' + name:26} {'copy to ' + dest if need else 'already current'}")
    print(f"{'settings entry':26} {'add to ' + settings_path if added else 'already registered'}")
    if dry:
        return "DRY-RUN nothing changed"
    before[settings_path] = settings_before
    folder = None
    try:
        if added or any(n for _, _, n in todo):
            folder = backup(home, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), before)
        for dest, data, need in todo:  # library first, the hook file last, the settings entry after every file
            if need:
                write_atomic(dest, data, 0o755)
        if added:
            write_atomic(settings_path, dump(new_settings, settings_before))
        failure = smoke(home, parse_settings(read_bytes(settings_path), settings_path))
    except Stop:
        raise
    except Exception as e:
        failure = f"{type(e).__name__}: {e}"
    if failure:
        restore(before)
        raise Stop(f"{failure}; every file put back" + (f" (backup {folder})" if folder else ""), 1)
    for dest, data, _ in todo:
        print(f"sha256 {hashlib.sha256(data).hexdigest()}  {os.path.basename(dest)}")
    return "PASS the sound gate is installed and refuses a merge it cannot read" + (f" (backup {folder})" if folder else " (nothing needed changing)")


def uninstall(home, dry):
    hook = os.path.join(home, "hooks", HOOK_NAME)
    settings_path = os.path.join(home, "settings.json")
    hook_before, settings_before = read_bytes(hook), read_bytes(settings_path)
    if settings_before is None:
        raise Stop(f"{settings_path} is missing; nothing to remove from")
    settings = parse_settings(settings_before, settings_path)
    new_settings = json.loads(json.dumps(settings))
    removed = remove_entry(new_settings)
    print(f"settings entry: {'remove from ' + settings_path if removed else 'not registered in ' + settings_path}")
    print(f"hook file:      {'remove ' + hook if hook_before is not None else 'not present at ' + hook}")
    if dry:
        return "DRY-RUN nothing changed"
    before = {hook: hook_before, settings_path: settings_before}
    folder = backup(home, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), before) if (removed or hook_before is not None) else None
    try:
        if removed:  # the entry first: a missing file with the entry still in place breaks every call
            write_atomic(settings_path, dump(new_settings, settings_before))
        if hook_before is not None:
            os.remove(hook)
        if registered(parse_settings(read_bytes(settings_path), settings_path)) or os.path.exists(hook):
            raise Stop("the entry or the file is still there after removal")
    except Exception as e:
        restore(before)
        raise Stop(f"{e}; both files put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the sound gate hook is switched off: entry and file removed" + (f" (backup {folder})" if folder else "")


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--home", default=os.path.expanduser("~/.claude"), help="the folder to install into (default ~/.claude)")
    ap.add_argument("--source", default=os.path.join(here, ".."), help="the global/.claude folder to copy from")
    ap.add_argument("--uninstall", action="store_true", help="the off switch: remove the entry, then the hook file")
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

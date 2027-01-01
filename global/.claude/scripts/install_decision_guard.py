#!/usr/bin/env python3
"""Install the decision-quote guard on this machine: four files copied, three settings entries added. Nothing else.
Use when: a person arms decision-quote-guard.py (plan step 4a and 1d, 19 Dec 2026: a decision of Jonathan's is recorded only as his own
typed words) or switches it off.

A person runs it in a terminal, from a checkout of this repo at the merged commit (a session never runs the settings part against the live ~/.claude):

  python3 global/.claude/scripts/install_decision_guard.py              install or update (safe to run twice)
  python3 global/.claude/scripts/install_decision_guard.py --files-only copy the four files and prove them; leave settings.json alone
  python3 global/.claude/scripts/install_decision_guard.py --uninstall  the off switch: entries out first, then the judge and the guard
  python3 global/.claude/scripts/install_decision_guard.py --dry-run    say what would change, change nothing

Files, copied in this order because a settings entry that points at a missing file makes every call fail:
  scripts/approved_text.py              which messages count as his words (the judge reads it; other tools use it too)
  scripts/decision_quotes.py            the judge (a hook reads it at run time)
  hooks/decision-quote-guard.py         PreToolUse (Write|Edit|MultiEdit|Bash, timeout 10) and Stop (timeout 10)
  hooks/ask-card-guard.py               the same file as before plus the PostToolUse branch (AskUserQuestion, timeout 5)
Each source is checked for scrub placeholder text first. After the copy it proves the result by running the registered commands: a hub
hand-off line "his card answer" is refused with the hook's words, a PICK line and a quote of a typed message are allowed, and an answered card gets the PICK note.
Backups and an undo.sh go to ~/.claude/state/decision-guard-backups/<stamp>/. Off switches: --uninstall, or DECISION_GUARD=off in the
environment. --uninstall leaves ask-card-guard.py as installed (its new branch is harmless) and removes only its PostToolUse entry.
Not part of install_global.py or install_scripts.py. Exit 0 = PASS, 1 = FAIL (after undoing itself), 2 = could not start.
"""
import argparse
import datetime
import hashlib
import json
import os
import shlex
import re
import subprocess
import sys
import tempfile

GUARD = "decision-quote-guard.py"
CARD = "ask-card-guard.py"
JUDGE = "decision_quotes.py"
RULES = "approved_text.py"  # the judge reads it: which messages count as his
GUARD_CMD = "python3 -I ~/.claude/hooks/decision-quote-guard.py"
CARD_CMD = "python3 -I ~/.claude/hooks/ask-card-guard.py"
ENTRIES = [  # (event, group)
    ("PreToolUse", {"matcher": "Write|Edit|MultiEdit|Bash", "hooks": [{"type": "command", "command": GUARD_CMD, "timeout": 10}]}),
    ("Stop", {"hooks": [{"type": "command", "command": GUARD_CMD, "timeout": 10}]}),
    ("PostToolUse", {"matcher": "AskUserQuestion", "hooks": [{"type": "command", "command": CARD_CMD, "timeout": 5}]}),
]
FILES = [("scripts", RULES, 0o644), ("scripts", JUDGE, 0o644), ("hooks", GUARD, 0o755), ("hooks", CARD, 0o755)]
PLACEHOLDER_RE = re.compile(rb"@example\.(?:com|org|net)|REDACTED|<redacted|PLACEHOLDER", re.I)
REFUSED_WORDS = "decision-quote-guard:"
BAD = "## Done\n- Q2 (his card answer): Keep them.\n"
GOOD = "## Done\nPICK (not approved): keep them.\n"
TYPED = "keep the invented copies until the next try"  # the installer's own made-up words, not anyone's
DECISION = '## Done\nDECISION (Jonathan, 1 Jan 2026 1:00 PM, hub terminal): "%s"\n' % TYPED

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import install_sound_gate_guard as SGG  # noqa: E402  the file helpers (same folder), so the JSON and atomic-write rules stay in one place

Stop = SGG.Stop


def present(settings, event, command, matcher=None):
    return [h for g in settings.get("hooks", {}).get(event, []) if g.get("matcher") == matcher
            for h in g.get("hooks", []) if h.get("command") == command]


def add_entries(settings, wanted):
    added = []
    for event, group in wanted:
        if not present(settings, event, group["hooks"][0]["command"], group.get("matcher")):
            settings.setdefault("hooks", {}).setdefault(event, []).append(json.loads(json.dumps(group)))
            added.append(event)
    return added


def remove_entries(settings):
    removed = []
    for event, group in ENTRIES:
        command = group["hooks"][0]["command"]
        groups = settings.get("hooks", {}).get(event, [])
        for g in list(groups):
            if g.get("matcher") != group.get("matcher"):
                continue
            before = len(g.get("hooks", []))
            g["hooks"] = [h for h in g.get("hooks", []) if h.get("command") != command]
            if len(g["hooks"]) != before:
                removed.append(event)
                if not g["hooks"]:
                    groups.remove(g)
    return removed


def run_hook(home, command, payload, scratch):
    cmd = command.replace("~/.claude", home)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.dirname(home)}
    return subprocess.run(["sh", "-c", cmd], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30, cwd=scratch)


def smoke(home):
    """None when the installed files work, else the exact failure. Runs the files as the settings entries would."""
    state = os.path.join(home, "state")
    with tempfile.TemporaryDirectory(prefix="dqg-smoke-") as scratch:
        target = os.path.join(state, "hub-handoff-smoke.md")
        for content, want in ((BAD, 2), (GOOD, 0)):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": target, "content": content}}
            try:
                r = run_hook(home, GUARD_CMD, payload, scratch)
            except subprocess.TimeoutExpired:
                return "smoke: the guard did not answer in 30 seconds"
            if r.returncode != want:
                return f"smoke: guard exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}"
            if want == 2 and REFUSED_WORDS not in r.stderr:
                return f"smoke: refused, but not with the guard's words; stderr: {r.stderr.strip()[:200]}"
        # a quote of a typed message must pass: it proves the judge can read its message rules (without them nothing counts)
        session = os.path.join(scratch, "smoke-session.jsonl")
        with open(session, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "origin": {"kind": "human"}, "message": {"content": TYPED}}) + "\n")
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "transcript_path": session,
                   "tool_input": {"file_path": target, "content": DECISION}}
        r = run_hook(home, GUARD_CMD, payload, scratch)
        if r.returncode != 0:
            return f"smoke: a quote of a typed message was refused; exit {r.returncode}, stderr: {r.stderr.strip()[:200]}"
        card = {"question": "Keep the old copies or destroy them after a rollback of the run?", "header": "x", "multiSelect": False,
                "options": [{"label": "Hold, ask me again", "description": ""}, {"label": "Keep them (Recommended)", "description": ""}]}
        post = {"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [card]},
                "tool_response": {"questions": [card], "answers": {card["question"]: "Keep them (Recommended)"}}}
        r = run_hook(home, CARD_CMD, post, scratch)
        if r.returncode != 0 or "PICK (not approved)" not in r.stdout:
            return f"smoke: the answered-card note is missing; exit {r.returncode}, stdout: {r.stdout.strip()[:200]}"
    return None


def backup(home, before):
    sgg = SGG
    folder = os.path.join(home, "state", "decision-guard-backups", datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    lines = ["#!/bin/sh", "# puts back the files this run touched", "set -e"]
    for i, (path, data) in enumerate(before.items()):
        if data is None:
            lines.append(f"rm -f {shlex.quote(path)}")
        else:
            copy = os.path.join(folder, f"{i}-{os.path.basename(path)}")
            sgg.write_atomic(copy, data, 0o600)
            lines.append(f"cp -p {shlex.quote(copy)} {shlex.quote(path)}")
    sgg.write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(lines) + "\n").encode(), 0o755)
    return folder


def restore(before):
    for path, data in reversed(list(before.items())):
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        else:
            SGG.write_atomic(path, data, 0o755 if path.endswith(".py") and "/hooks/" in path else None)


def install(home, source_root, dry, files_only):
    sgg = SGG
    sources = {}
    for folder, name, _mode in FILES:
        src = os.path.join(source_root, folder, name)
        data = sgg.read_bytes(src)
        if data is None:
            raise Stop(f"the file is missing: {src}")
        if PLACEHOLDER_RE.search(data):
            raise Stop(f"{src} carries placeholder text from the scrub; not installing it")
        sources[os.path.join(home, folder, name)] = data
    settings_path = os.path.join(home, "settings.json")
    raw = sgg.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    new_settings = sgg.parse_settings(raw, settings_path)
    added = [] if files_only else add_entries(new_settings, ENTRIES)
    olds, needs = {}, []
    for dest, data in sources.items():
        olds[dest] = sgg.read_bytes(dest)
        need = olds[dest] != data
        if need:
            needs.append(dest)
        print(f"{os.path.relpath(dest, home):34} {'copy to ' + dest if need else 'already current'}")
    print(f"{'settings entries':34} " + ("left alone (--files-only)" if files_only else
          ("add " + ", ".join(added) + " to " + settings_path if added else "already registered")))
    if dry:
        return "DRY-RUN nothing changed"
    before = dict(olds)
    if added:
        before[settings_path] = raw
    folder = backup(home, before) if (needs or added) else None
    try:
        for dest in sources:  # the files first, the entries after them
            if dest in needs:
                sgg.write_atomic(dest, sources[dest], 0o755 if dest.endswith(".py") and "/hooks/" in dest else 0o644)
        if added:
            sgg.write_atomic(settings_path, sgg.dump(new_settings, raw))
        failure = smoke(home)
    except Stop:
        raise
    except Exception as e:
        failure = f"{type(e).__name__}: {e}"
    if failure:
        restore(before)
        raise Stop(f"{failure}; every file put back" + (f" (backup {folder})" if folder else ""), 1)
    for dest, data in sources.items():
        print(f"sha256 {hashlib.sha256(data).hexdigest()}  {os.path.basename(dest)}")
    where = "files installed" if files_only else "installed and registered"
    return (f"PASS the decision-quote guard is {where}; it refuses a hand-off line that says \"his card answer\" and the answered card carries the PICK note"
            + (f" (backup {folder})" if folder else " (nothing needed changing)"))


def uninstall(home, dry):
    sgg = SGG
    settings_path = os.path.join(home, "settings.json")
    raw = sgg.read_bytes(settings_path)
    if raw is None:
        raise Stop(f"{settings_path} is missing; nothing to remove from")
    new_settings = sgg.parse_settings(raw, settings_path)
    removed = remove_entries(new_settings)
    mine = [os.path.join(home, "hooks", GUARD), os.path.join(home, "scripts", JUDGE)]
    olds = {p: sgg.read_bytes(p) for p in mine}
    print("settings entries: " + (("remove " + ", ".join(removed)) if removed else "none registered"))
    for p, d in olds.items():
        print(f"{os.path.relpath(p, home):34} {'remove' if d is not None else 'not present'}")
    if dry:
        return "DRY-RUN nothing changed"
    before = dict(olds)
    if removed:
        before[settings_path] = raw
    folder = backup(home, before) if (removed or any(d is not None for d in olds.values())) else None
    try:
        if removed:  # the entries first: a missing file with the entry still in place breaks every call
            sgg.write_atomic(settings_path, sgg.dump(new_settings, raw))
        for p, d in olds.items():
            if d is not None:
                os.remove(p)
        if any(os.path.exists(p) for p in mine):
            raise Stop("a file is still there after removal")
    except Exception as e:
        restore(before)
        raise Stop(f"{e}; the files put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the decision-quote guard is switched off: entries and files removed" + (f" (backup {folder})" if folder else "")


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--home", default=os.path.expanduser("~/.claude"), help="the folder to install into (default ~/.claude)")
    ap.add_argument("--source", default=os.path.join(here, ".."), help="the global/.claude folder to copy from")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--files-only", action="store_true", help="copy the files and prove them; do not touch settings.json")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    home = os.path.abspath(os.path.expanduser(a.home))
    try:
        line = uninstall(home, a.dry_run) if a.uninstall else install(home, os.path.abspath(a.source), a.dry_run, a.files_only)
    except Stop as e:
        print(f"FAIL {e}")
        return e.code
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())

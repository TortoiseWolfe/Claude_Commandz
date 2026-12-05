#!/usr/bin/env python3
"""Install the rule G path fix and Copilot lane access on a person-run machine.

Run after merge:
  python3 global/.claude/scripts/install_secret_guard_g.py --check
  python3 global/.claude/scripts/install_secret_guard_g.py
  python3 global/.claude/scripts/prove_secret_guard_g.py

The check makes no changes. Installation backs up the three files and writes
undo.sh before copying. Any failed proof restores every destination.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile

FILES = (("hooks", "secret_resolve.py"), ("hooks", "secret-guard.py"), ("scripts", "lane.sh"))
PLACEHOLDER_KEY = re.compile(rb"<redacted:([A-Za-z0-9_.-]+)>", re.I)


class Stop(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def sources(root):
    found = []
    for folder, name in FILES:
        path = os.path.join(root, folder, name)
        if os.path.islink(path):
            raise Stop(f"source is a symlink: {path}")
        data = read_bytes(path)
        if data is None:
            raise Stop(f"source is missing: {path}")
        keys = sorted({m.decode("ascii") for m in PLACEHOLDER_KEY.findall(data)})
        if keys:
            raise Stop(f"{path} still has scrub placeholders for key(s): {', '.join(keys)}")
        found.append((folder, name, data))
    return found


def write_atomic(path, data, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".secret-guard-g-", dir=os.path.dirname(path))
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


def backup(home, before):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder = os.path.join(home, "state", "secret-guard-g-backups", stamp)
    os.makedirs(folder, mode=0o700, exist_ok=False)
    os.chmod(folder, 0o700)
    undo = ["#!/bin/sh", "set -e"]
    for index, (path, data) in enumerate(before.items()):
        if data is None:
            undo.append(f"rm -f {shlex.quote(path)}")
        else:
            copy = os.path.join(folder, f"{index}-{os.path.basename(path)}")
            write_atomic(copy, data, 0o600)
            undo.append(f"cp -p {shlex.quote(copy)} {shlex.quote(path)}")
    write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(undo) + "\n").encode(), 0o700)
    return folder


def restore(before):
    for path, data in reversed(list(before.items())):
        if data is None:
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        else:
            mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else (0o755 if path.endswith(".sh") else 0o644)
            write_atomic(path, data, mode)


def probe(hook, home, command, expected):
    user_home = os.path.dirname(home)
    payload = (
        '{"tool_name":"Bash","tool_input":{"command":'
        + json.dumps(command)
        + '},"cwd":'
        + json.dumps(user_home)
        + "}"
    )
    env = {
        "HOME": user_home,
        "PATH": "/usr/bin:/bin",
        "KNOWN_SECRETS_REPOS": os.path.join(user_home, ".no-repos"),
        "KNOWN_SECRETS_DIR": os.path.join(user_home, ".no-secrets"),
        "KNOWN_SECRETS_IGNORE": os.path.join(user_home, ".no-ignore"),
        "KNOWN_SECRETS_CACHE": os.path.join(user_home, ".no-cache"),
    }
    try:
        result = subprocess.run([sys.executable, "-I", hook], input=payload, text=True, capture_output=True,
                                cwd=user_home, env=env, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"probe could not run: {type(e).__name__}"
    if result.returncode != expected:
        return f"probe expected exit {expected}, got {result.returncode}"
    if expected == 2 and "secret-guard: rule G" not in result.stderr:
        return "the token-path probe was refused without the rule G message"
    return None


def prove(home):
    hook = os.path.join(home, "hooks", "secret-guard.py")
    if not os.path.isfile(hook):
        return "installed secret-guard.py is missing"
    allowed = (
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "p = Path.home() / '.claude' / 'state' / 'deck-cards-cache.json'\n"
        "print(p.read_text())\n"
        "PY"
    )
    refused = "cat ~/.config/afa/gmail/token.json"
    failure = probe(hook, home, allowed, 0)
    if failure:
        return failure
    failure = probe(hook, home, refused, 2)
    if failure:
        return failure
    return None


def install(home, root, check):
    files = sources(root)
    before, changes = {}, []
    for folder, name, data in files:
        dest = os.path.join(home, folder, name)
        if os.path.islink(dest):
            raise Stop(f"destination is a symlink: {dest}")
        old = read_bytes(dest)
        before[dest] = old
        changes.append((dest, data, old != data))
    for dest, data, changed in changes:
        print(f"{os.path.relpath(dest, home):28} {'update' if changed else 'already current'}")
    if check:
        return "CHECK PASS (nothing changed)"

    backup_dir = None
    try:
        if any(changed for _, _, changed in changes):
            backup_dir = backup(home, before)
        for dest, data, changed in changes:
            if changed:
                old_mode = os.stat(dest).st_mode if os.path.exists(dest) else (0o755 if dest.endswith(".sh") else 0o644)
                write_atomic(dest, data, stat.S_IMODE(old_mode))
        failure = prove(home)
    except Exception as e:
        failure = f"{type(e).__name__}: {e}"
    if failure:
        try:
            restore(before)
        except Exception as e:
            raise Stop(f"{failure}; rollback failed: {type(e).__name__}: {e}", 1)
        raise Stop(f"{failure}; all destinations rolled back" + (f" (backup {backup_dir})" if backup_dir else ""), 1)
    for dest, data, changed in changes:
        if changed:
            print(f"sha256 {hashlib.sha256(data).hexdigest()}  {os.path.basename(dest)}")
    return "PASS rule G and Copilot lane files installed" + (f" (backup {backup_dir})" if backup_dir else " (already current)")


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Install the secret-guard rule G fix and Copilot lane access.")
    parser.add_argument("--home", default=os.path.expanduser("~/.claude"))
    parser.add_argument("--source", default=os.path.abspath(os.path.join(here, "..")))
    parser.add_argument("--check", action="store_true", help="validate and show changes without writing")
    args = parser.parse_args(argv)
    home = os.path.abspath(os.path.expanduser(args.home))
    try:
        result = install(home, os.path.abspath(args.source), args.check)
    except Stop as e:
        print(f"FAIL {e}")
        return e.code
    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())

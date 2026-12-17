#!/usr/bin/env python3
"""Install the rule G path fix (secret_resolve.py and secret-guard.py) on a person-run machine.

A person runs it in a terminal, from a checkout that stands exactly at origin/main (the merged commit). A session never runs it against the live ~/.claude.

  python3 global/.claude/scripts/install_secret_guard_g.py --check
  python3 global/.claude/scripts/install_secret_guard_g.py
  python3 global/.claude/scripts/prove_secret_guard_g.py

Before any live file is touched it checks the checkout is at origin/main with the two files clean, and runs guard_corpus_check.py over
the guards in this checkout (CORPUS PASS or nothing is installed). The check (--check) makes no changes but runs both gates. Installation backs up
the two files and writes undo.sh before copying. It then runs the installed hook as Claude Code runs it: a read of the real token folder
must be refused (also with a short option's file stuck on, -F<path> and -uf$HOME/..), a state-cache read and a loop with a case after a command
substitution (which the old hook refused, issue 517) must pass. Any failed proof
restores every destination. The last lines print the sha256 of the installed files read back from disk.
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

FILES = (("hooks", "secret_resolve.py"), ("hooks", "secret-guard.py"))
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


def probe_home():
    """A home folder of its own for the probes, holding a mail token folder the current user can open.

    The hook steps rule G aside when the operating system already keeps the person out of the real token folder (root-owned, closed). On a
    machine set up that way every "must be refused" probe would exit 0, so the probes never run against the person's own home: they run
    against this one, made fresh, and it is removed afterwards. Returns the TemporaryDirectory; its .name is the home.
    """
    context = tempfile.TemporaryDirectory(prefix="secret-guard-g-probe-")
    folder = os.path.join(context.name, ".config", "afa", "gmail")
    os.makedirs(folder, mode=0o700)
    os.chmod(folder, 0o700)
    return context


def probe(hook, user_home, command, expected):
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
    # The old hook gave up reading any command with a case in it, so a loop that sets a path in a case arm after a command substitution was refused as
    # reading the token folder (issue 517); the new one reads it and allows it. This probe is the one that tells the new hook from the old one.
    case_loop = ("for f in a.py; do b=$(basename $f); case $f in *w*) live=~/.claude/no-ai-wall/$b;; *) live=~/.claude/hooks/$b;; esac; "
                 "sha256sum $live; done")
    refused = "cat ~/.config/afa/gmail/token.json"
    refused_stuck = "gh issue comment 1 -F~/.config/afa/gmail/token.json"
    refused_run = "date -uf$HOME/.config/afa/gmail/token.json"
    with probe_home() as user_home:
        for command, expected in ((allowed, 0), (case_loop, 0), (refused, 2), (refused_stuck, 2), (refused_run, 2)):
            failure = probe(hook, user_home, command, expected)
            if failure:
                return failure
    return None


def corpus_gate(root):
    """Stop (nothing changed) unless guard_corpus_check.py says CORPUS PASS for the guards under root. Runs before any live file is touched."""
    checker = os.path.join(root, "scripts", "guard_corpus_check.py")
    if not os.path.isfile(checker):
        raise Stop(f"the guard corpus failed: {checker} is missing")
    try:
        r = subprocess.run([sys.executable, "-I", checker, "--root", root], capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Stop(f"the guard corpus failed: the check could not finish ({type(e).__name__})")
    if r.returncode != 0:
        lines = (r.stdout or "").strip().splitlines()
        raise Stop("the guard corpus failed: " + (lines[-1] if lines else "no output from the check"))


def require_origin_main(root):
    """Stop unless the checkout holding root stands exactly at origin/main with the installed files clean: a branch not yet merged must not go live."""
    def git(*args):
        r = subprocess.run(["git", "--literal-pathspecs", "-C", root] + list(args), capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[:150])
        return r.stdout.strip()
    try:
        head = git("rev-parse", "HEAD")
        origin = git("rev-parse", "--verify", "-q", "refs/remotes/origin/main")
        dirty = git("status", "--porcelain", "--", *[os.path.join(folder, name) for folder, name in FILES])
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        raise Stop("this checkout has no origin/main to compare with (run: git fetch origin main)")
    if head != origin:
        raise Stop("this checkout is not at origin/main (run: git fetch origin main, then check out origin/main)")
    if dirty:
        raise Stop("a file to install has changes that are not committed")


def install(home, root, check):
    require_origin_main(root)
    files = sources(root)
    corpus_gate(root)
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
        if not failure:
            for dest, data, _changed in changes:
                if read_bytes(dest) != data:
                    failure = f"{os.path.basename(dest)} read back from disk is not the source file"
                    break
    except Exception as e:
        failure = f"{type(e).__name__}: {e}"
    if failure:
        try:
            restore(before)
        except Exception as e:
            raise Stop(f"{failure}; rollback failed: {type(e).__name__}: {e}", 1)
        raise Stop(f"{failure}; all destinations rolled back" + (f" (backup {backup_dir})" if backup_dir else ""), 1)
    for dest, data, changed in changes:
        print(f"sha256 {hashlib.sha256(read_bytes(dest) or b'').hexdigest()}  {os.path.basename(dest)}  (installed, read back)")
    return "PASS rule G files installed" + (f" (backup {backup_dir})" if backup_dir else " (already current)")


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Install the secret-guard rule G fix (a person runs this; a session never does).")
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

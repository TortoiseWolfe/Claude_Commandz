#!/usr/bin/env python3
"""Install a new Console worker key from the Windows clipboard (the reverse of clip_key.py). Use when: Jonathan has copied a new key in the Anthropic Console and the lane-worker key file must take it without the value showing anywhere.

Usage:  key_from_clip.py [--target PATH] [--check worker|cost]

Jonathan copies a new key in the Anthropic Console, then runs this once. It:
  1. reads the Windows clipboard itself (value never in a command line, argument, environment variable, log or stdout)
  2. checks the shape (one line, no spaces, starts with sk-ant-, sane length); a bad shape writes nothing
  3. backs up the current key file (same folder, mode 600, dated name), then writes the new value (mode 600)
  4. makes one test call with the new key (console_probe.py, or console_cost_all.py with --check cost) and prints only its status line
  5. clears the clipboard and the Windows clipboard history (clip_key.py --clear), also after a bad shape or an error
Prints only: the length written, the backup file's name and the test call's status. Never prints a key value.

--target PATH writes there instead of ~/.config/anthropic/worker-key (for testing on a scratch file).
--check cost tests the key with the cost report (console_cost_all.py) instead of the worker key's 1-token call; with it the default
target is ~/.config/anthropic/cost-report-admin-key (the Console Admin API key the lane board's spend line reads).
Exit codes: 0 = written and the test call answered 200; 1 = bad shape, nothing written; 2 = written but the test call
did not answer 200; 3 = the clipboard could not be read.
"""
import argparse
import datetime
import os
import pathlib
import re
import subprocess
import sys

SCRIPTS = pathlib.Path(__file__).resolve().parent
PS = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
DEFAULT_TARGET = pathlib.Path.home() / ".config/anthropic/worker-key"
COST_TARGET = pathlib.Path.home() / ".config/anthropic/cost-report-admin-key"
PREFIX = "sk-ant-"
MIN_LEN, MAX_LEN = 40, 300


def read_clipboard():
    """The clipboard text, or None when it cannot be read. Kept in memory only."""
    try:
        r = subprocess.run([PS, "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def clear_clipboard():
    """Empty the clipboard and its history through clip_key.py --clear; its output is not shown."""
    try:
        subprocess.run([sys.executable, "-I", str(SCRIPTS / "clip_key.py"), "--clear"],
                       capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass
    after = read_clipboard()
    return after is not None and after.strip() == ""


def check_shape(raw):
    """(value, None) when the shape is right, else (None, reason). The reason holds only counts and yes/no, never text."""
    value = raw.strip("\r\n") if raw is not None else ""
    value = value.lstrip("﻿")
    if not value:
        return None, "the clipboard is empty"
    prefix_ok = value.startswith(PREFIX)
    one_line = "\n" not in value and "\r" not in value
    no_space = not any(c.isspace() for c in value)
    sane = MIN_LEN <= len(value) <= MAX_LEN
    if prefix_ok and one_line and no_space and sane:
        return value, None
    return None, (f"bad shape: length {len(value)} (want {MIN_LEN} to {MAX_LEN}), "
                  f"starts with {PREFIX}: {'yes' if prefix_ok else 'no'}, "
                  f"one line: {'yes' if one_line else 'no'}, no spaces: {'yes' if no_space else 'no'}")


def backup(target):
    """Copy the current key file next to itself with a dated name, mode 600. Returns the backup's name, or None if no file."""
    if not target.is_file():
        return None
    stamp = datetime.date.today().strftime("%Y%m%d")
    n, dest = 0, target.with_name(f"{target.name}.bak-{stamp}")
    while dest.exists():
        n += 1
        dest = target.with_name(f"{target.name}.bak-{stamp}-{n}")
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(target.read_bytes())
    os.chmod(dest, 0o600)
    return dest.name


def write_key(target, value):
    """Write the value (and one newline) through a mode 600 temp file in the same folder, then rename it into place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)


def test_call(target, check="worker"):
    """One call with the new key; returns (status line, exit code). The key stays in the file.
    worker: console_probe.py (1-token call). cost: console_cost_all.py (the cost report), of which only the HTTP status is kept."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_WORKER_KEY"}
    if check == "cost":
        env["COST_REPORT_KEY_FILE"] = str(target)
        since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "console_cost_all.py"), since],
                           env=env, capture_output=True, text=True, timeout=90)
        if r.returncode == 0:
            return "HTTP 200 cost report answered", 0
        m = re.match(r"HTTP (\d{3})", r.stderr.strip())
        if m:
            return "HTTP %s the cost report refused the key" % m.group(1), r.returncode
        if r.stderr.startswith("needs an Admin key"):
            return "needs an Admin key: that key is not one (Admin keys start sk-ant-admin), nothing was sent", r.returncode
        return "no answer from the cost report", r.returncode
    env["CONSOLE_PROBE_KEY_FILE"] = str(target)
    r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "console_probe.py")],
                       env=env, capture_output=True, text=True, timeout=60)
    line = (r.stdout.strip().splitlines() or ["no answer"])[0]
    return line, r.returncode


def main():
    ap = argparse.ArgumentParser(description="Install a new Console worker key from the Windows clipboard.")
    ap.add_argument("--target", type=pathlib.Path, default=None,
                    help="key file to write (default ~/.config/anthropic/worker-key; with --check cost, cost-report-admin-key)")
    ap.add_argument("--check", choices=("worker", "cost"), default="worker",
                    help="the test call: worker = console_probe.py (default), cost = console_cost_all.py")
    args = ap.parse_args()
    target = (args.target or (COST_TARGET if args.check == "cost" else DEFAULT_TARGET)).expanduser()

    code = 0
    cleared = False
    try:
        raw = read_clipboard()
        if raw is None:
            print("could not read the Windows clipboard; nothing written")
            code = 3
        else:
            value, why = check_shape(raw)
            if why or value is None:
                print((why or "bad shape") + "; nothing written")
                code = 1
            else:
                bak = backup(target)
                write_key(target, value)
                print(f"wrote {len(value)} characters to {target}")
                print(f"backup: {bak or 'none (no earlier key file)'}")
                status, rc = test_call(target, args.check)
                print(f"test call: {status}")
                code = 0 if rc == 0 else 2
            raw = value = None
    finally:
        cleared = clear_clipboard()
        print(f"clipboard and history cleared: {'yes' if cleared else 'NO, clear it by hand'}")
    return code


if __name__ == "__main__":
    sys.exit(main())

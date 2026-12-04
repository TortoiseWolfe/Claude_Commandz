#!/usr/bin/env python3
"""voyager_gate.py: the forced command for NX-01's two SSH keys on the tower (Voyager, NCC-74656).

Use when: reaching the tower from NX-01 ("ssh voyager 'hostname'", "scp -O FILE voyager:DIR/"), or setting up or auditing the tower's
authorized keys. Reach the tower with: ssh voyager '<command>'   and   scp -O <file> voyager:<path>   (-O is required: the gate has no sftp).
Why it exists: NX-01's session guards read command text, and "ssh voyager '...'" hides the real command from some of them (a credential
file named inside the quotes passed the secret guard). The tower enforces the same rules itself, so no session on NX-01 can change the
merge lists or read a credential on the tower through the link (Claude_Commandz, ssh-voyager lane, 4 Dec 2026).

The tower's sshd (Windows OpenSSH) runs it per key, through wsl.exe, with SSH_ORIGINAL_COMMAND passed in WSLENV:
  session   the key every NX-01 session may use. The command is checked by the tower's own hooks (secret-guard, list-file-guard,
            own-review-merge-guard, sound-gate-guard, docker-first-guard) as if a tower session had typed it, then run with bash -c.
            No command (a login shell) and sftp are refused; scp -t / scp -f paths are checked as a write or a read of that path.
            A command that names the SSH keys file, this gate or the sshd config is refused outright.
  lists     the key only Jonathan's launcher uses. The one command is "put merge-list" or "put own-review-list"; the file comes on
            stdin and replaces that one list in the tower's ~/.config/afa folder. It prints the sha256 and the size. Nothing else.

Refusals print one line to stderr and exit 126; the command text is never echoed. The gate fails closed: a missing hook is a refusal.
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from typing import NoReturn

HOME = os.path.expanduser("~")
HOOKS = ("secret-guard.py", "list-file-guard.py", "own-review-merge-guard.py", "sound-gate-guard.py", "docker-first-guard.py")
# Words that mean a command is reaching for the gate itself or the SSH server's keys. Matched on the lowercased text.
SELF_WORDS = ("authorized_keys", "voyager_gate", "sshd_config", "programdata/ssh", "programdata\\ssh", "/ssh/ssh_host", "administrators_")
LISTS = {"merge-list": "merge-" + "repos.txt", "own-review-list": "own-review-" + "repos.txt"}
MAX_LIST_BYTES = 64 * 1024
REFUSED = 126


def refuse(why) -> NoReturn:
    sys.stderr.write("voyager_gate: refused: %s\n" % why)
    sys.exit(REFUSED)


def hooks_dir():
    return os.environ.get("VOYAGER_HOOKS_DIR") or os.path.join(HOME, ".claude", "hooks")


def check_hooks(command):
    """Run the tower's own guards on one command as the tower's Bash tool would. Any refusal, fault or missing guard refuses."""
    base = hooks_dir()
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": HOME})
    for name in HOOKS:
        path = os.path.join(base, name)
        if not os.path.isfile(path):
            refuse("guard %s is missing on the tower" % name)
        try:
            p = subprocess.run([sys.executable, "-I", path], input=payload, capture_output=True, text=True, timeout=25)
        except subprocess.TimeoutExpired:
            refuse("guard %s timed out" % name)
        if p.returncode != 0:
            first = (p.stderr or p.stdout or "").strip().splitlines()[:1]
            refuse("%s says no: %s" % (name, first[0][:200] if first else "no reason given"))


def scp_check_text(words):
    """-> a command that the guards read the way scp's server side acts, or None when this is not a scp server command."""
    if not words or words[0] != "scp":
        return None
    # Only the plain one-path server forms pass: the program is the bare word scp, the options are -t or -f with -p and -v, and a
    # write target is not a folder (into a folder the sender picks the file name, which the guards could not read first).
    mode = None
    paths = []
    ended = False
    for w in words[1:]:
        if not ended and w == "--":
            ended = True
        elif not ended and w.startswith("-") and len(w) > 1:
            if not set(w[1:]) <= set("tfpv"):
                refuse("scp option %s is not offered here" % w)
            for c in w[1:]:
                if c in "tf":
                    mode = "-" + c
        else:
            paths.append(w)
    if mode is None or len(paths) != 1:
        refuse("a scp command that is not a plain single-path -t or -f")
    if mode == "-t" and os.path.isdir(os.path.expanduser(paths[0])):
        refuse("scp may not write into a folder; name the file")
    quoted = shlex.quote(paths[0])
    return "cp /dev/null " + quoted if mode == "-t" else "cat " + quoted


def session(command):
    if not command.strip():
        refuse("no command: a login shell is not offered on this key")
    os.chdir(HOME)  # the guards are told this folder; the command must run in it too
    low = command.lower()
    if low.strip() == "sftp" or "sftp-server" in low:
        refuse("sftp is not offered; use scp -O")
    # A speed bump, not the wall: quotes and backslashes are dropped so a split-up name is still seen. The wall is the tower's file
    # permissions on the keys file, the server settings and this gate (a tower step), which no command text can talk its way past.
    flat = re.sub(r"[\\'\"]", "", low)
    if any(w in low or w in flat for w in SELF_WORDS):
        refuse("that names the tower's SSH keys, SSH server settings or this gate")
    try:
        words = shlex.split(command)
    except ValueError:
        refuse("the command could not be read as shell words")
    scp_text = scp_check_text(words)
    check_hooks(command)
    if scp_text is not None:
        check_hooks(scp_text)
        os.execvp("scp", words)
    os.execvp("bash", ["bash", "-c", command])


def lists(command):
    m = re.fullmatch(r"put (merge-list|own-review-list)", command.strip())
    if not m:
        refuse("this key only does: put merge-list | put own-review-list")
    data = sys.stdin.buffer.read(MAX_LIST_BYTES + 1)
    if len(data) > MAX_LIST_BYTES:
        refuse("the list is larger than %d bytes" % MAX_LIST_BYTES)
    if not data.strip():
        refuse("the list is empty")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        refuse("the list is not text")
    folder = os.environ.get("VOYAGER_AFA_DIR") or os.path.join(HOME, ".config", "afa")
    if os.path.islink(folder):
        refuse("the lists folder is a link")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    target = os.path.join(folder, LISTS[m.group(1)])
    tmp = target + ".incoming"
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    # O_EXCL and O_NOFOLLOW: never write through a link someone planted at the temp name.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, target)
    print("%s %s %d bytes" % (hashlib.sha256(data).hexdigest(), m.group(1), len(data)))


def main(argv):
    if len(argv) != 2 or argv[1] not in ("session", "lists"):
        sys.stderr.write("usage: voyager_gate.py session|lists   (the command comes in SSH_ORIGINAL_COMMAND)\n")
        return 2
    command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    (session if argv[1] == "session" else lists)(command)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

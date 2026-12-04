#!/usr/bin/env python3
"""voyager_send.py: put files in the inbox folder on the tower (Voyager, NCC-74656) from NX-01 and check each one's sha256 there.

Use when: moving a file from NX-01 to the tower, or reaching the tower at all ("ssh voyager '<command>'" runs a Windows command as the standard
account nx01 on NCC-74656 over Tailscale; "scp -O FILE voyager:C:/ProgramData/voyager/inbox/" copies a file; -O is required).
Usage: voyager_send.py FILE [FILE ...] [--expect NAME=SHA256 ...] [--dest C:/ProgramData/voyager/inbox]
Why it works this way: that account is not an administrator and can only write the inbox, so it cannot reach the tower's WSL, its guards, its merge
lists or any credential; a file put here is staged, and a person on the tower installs it after checking the printed sha256 (Claude_Commandz,
ssh-voyager lane, 4 Dec 2026). Prints one line per file: sha256, name, and OK, MISMATCH or UNCHECKED. Exits 1 when any copy fails or any
--expect differs. VOYAGER_SCP and VOYAGER_SSH name the programs (tests use stand-ins).
"""
import argparse
import hashlib
import os
import re
import subprocess
import sys

DEST = "C:/ProgramData/voyager/inbox"
SAFE = re.compile(r"[A-Za-z0-9._-]{1,100}")
HOST = "voyager"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def remote_hash(ssh, dest, name):
    """sha256 of the file as the tower sees it, or None."""
    win = (dest.rstrip("/") + "/" + name).replace("/", "\\")
    cmd = 'powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 -LiteralPath \'%s\').Hash"' % win
    p = subprocess.run([ssh, HOST, cmd], capture_output=True, text=True, timeout=120)
    out = (p.stdout or "").strip().lower()
    return out if p.returncode == 0 and re.fullmatch(r"[0-9a-f]{64}", out) else None


def main(argv):
    ap = argparse.ArgumentParser(description="Put files in the tower's inbox and check their sha256 there.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--expect", action="append", default=[], metavar="NAME=SHA256")
    ap.add_argument("--dest", default=DEST)
    a = ap.parse_args(argv)
    expect = {}
    for item in a.expect:
        name, _, want = item.partition("=")
        if not want:
            ap.error("--expect wants NAME=SHA256")
        expect[name] = want.lower()
    scp = os.environ.get("VOYAGER_SCP", "scp")
    ssh = os.environ.get("VOYAGER_SSH", "ssh")
    bad = 0
    for path in a.files:
        name = os.path.basename(path)
        if not SAFE.fullmatch(name):
            print("refused: %r is not a plain file name (letters, digits, dot, dash, underscore)" % name)
            bad += 1
            continue
        local = sha256_file(path)
        if name in expect and expect[name] != local:
            print("%s %s MISMATCH (this file's sha256 is not the one expected; nothing sent)" % (local, name))
            bad += 1
            continue
        p = subprocess.run([scp, "-O", "-q", path, "%s:%s/%s" % (HOST, a.dest.rstrip("/"), name)], capture_output=True, text=True, timeout=300)
        if p.returncode != 0:
            print("%s %s COPY-FAILED %s" % (local, name, (p.stderr or "").strip().splitlines()[:1]))
            bad += 1
            continue
        there = remote_hash(ssh, a.dest, name)
        if there is None:
            print("%s %s UNCHECKED (copied; the tower's hash could not be read)" % (local, name))
            bad += 1
        elif there != local:
            print("%s %s MISMATCH (the tower has %s)" % (local, name, there))
            bad += 1
        else:
            print("%s %s OK" % (there, name))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

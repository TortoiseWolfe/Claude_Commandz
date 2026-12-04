#!/usr/bin/env python3
"""voyager_send.py: drop files in the inbox folder on the tower (Voyager, NCC-74656) from NX-01 over sftp, and read each one back as a transit check.

Use when: moving a small file from NX-01 to the tower (the tower is reached by sftp only: the tower's sshd gives the standard account nx01 a file
drop and nothing else, so there is no shell and no command to run there; "voyager" is the host alias that ~/.local/bin/voyagerconfig writes).
Usage: voyager_send.py FILE [FILE ...] [--expect NAME=SHA256 ...]
Why it works this way: each file is copied to a private temp folder, hashed there, sent with sftp -b (put to /inbox/NAME, then get /inbox/NAME back
to a second temp file) and the readback is hashed here. The inbox path is fixed. BatchMode=yes and StrictHostKeyChecking=yes against a pinned
tower host key (~/.ssh/voyager_known_hosts, made by ~/.local/bin/voyagerpin), so an unknown host or a changed key fails instead of asking.
Prints one line per file: sha256, name and "transit check: match" or "transit check: DIFFERENT"; --expect NAME=SHA256 refuses a wrong file
before anything is sent. Exits 1 when any step fails.
A transit check proves the bytes arrived intact. It does not prove the file is right: the same session writes the file and reads it back.
Installing a merge list on the tower: a person on the tower copies the inbox file into a folder the nx01 account cannot touch (refuse a link;
mode 600), hashes and diffs THAT copy against the installed list, approves every added repo (watch wildcards, blank lines and look-alike
names), then installs that same copy, never the inbox file. The merge lists on the tower still go through issue 474's lock: this link never
writes to /usr/local/lib/afa-merge or ~/.config/afa. VOYAGER_SFTP names the sftp program (tests use a stand-in).
(Claude_Commandz, ssh-voyager lane, 4 Dec 2026)
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

INBOX = "/inbox"
SAFE = re.compile(r"[A-Za-z0-9._-]{1,100}")
HOST = "voyager"
PIN = "~/.ssh/voyager_known_hosts"
NOTE = ("A match shows the bytes arrived intact, not that the file is right. A person reads the diff of each list against the "
        "installed one and approves every added repo before installing.")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sftp_command(sftp):
    return [sftp, "-b", "-", "-q",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "UserKnownHostsFile=" + os.path.expanduser(PIN),
            "-o", "ConnectTimeout=15", HOST]


def main(argv):
    ap = argparse.ArgumentParser(description="Put files in the tower's inbox over sftp and check the readback.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--expect", action="append", default=[], metavar="NAME=SHA256")
    a = ap.parse_args(argv)
    expect = {}
    for item in a.expect:
        name, _, want = item.partition("=")
        if not want:
            ap.error("--expect wants NAME=SHA256")
        expect[name] = want.lower()
    sftp = os.environ.get("VOYAGER_SFTP", "sftp")
    bad = 0
    for path in a.files:
        name = os.path.basename(path)
        if not SAFE.fullmatch(name) or name in (".", ".."):
            print("refused: %r is not a plain file name (letters, digits, dot, dash, underscore)" % name)
            bad += 1
            continue
        work = tempfile.mkdtemp(prefix="voyager-send-")
        try:
            os.mkdir(os.path.join(work, "back"), 0o700)
            copy = os.path.join(work, name)
            shutil.copyfile(path, copy)
            local = sha256_file(copy)
            if name in expect and expect[name] != local:
                print("%s %s MISMATCH (this file's sha256 is not the one expected; nothing sent)" % (local, name))
                bad += 1
                continue
            batch = "put %s %s/%s\nget %s/%s back/%s\n" % (name, INBOX, name, INBOX, name, name)
            p = subprocess.run(sftp_command(sftp), input=batch, capture_output=True, text=True, timeout=300, cwd=work)
            if p.returncode != 0:
                err = (p.stderr or "").strip().splitlines()[:1]
                print("%s %s TRANSFER-FAILED %s" % (local, name, err))
                bad += 1
                continue
            back = os.path.join(work, "back", name)
            if not os.path.isfile(back):
                print("%s %s TRANSFER-FAILED (no readback)" % (local, name))
                bad += 1
                continue
            there = sha256_file(back)
            if there != local:
                print("%s %s transit check: DIFFERENT (read back %s)" % (local, name, there))
                bad += 1
            else:
                print("%s %s transit check: match" % (there, name))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print(NOTE)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

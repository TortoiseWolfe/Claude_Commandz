"""voyager_send.py: a stand-in sftp program in a temporary folder; nothing leaves this machine."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SEND = Path(__file__).resolve().parents[1] / "voyager_send.py"
# Stand-in sftp: records its arguments and batch lines in $FAKE_LOG, then does put and get against the folder $FAKE_INBOX
# (a put to /inbox/NAME copies the local file there; a get copies it back to the local name). FAKE_FAIL fails the run;
# FAKE_WRONG damages the file on its way back; FAKE_NOGET skips the get.
FAKE_SFTP = (
    "#!%s\nimport json, os, shutil, sys\n"
    "lines = sys.stdin.read().splitlines()\n"
    "open(os.environ['FAKE_LOG'], 'w').write(json.dumps({'args': sys.argv[1:], 'batch': lines}))\n"
    "if os.environ.get('FAKE_FAIL'):\n    sys.stderr.write('Permission denied\\n'); sys.exit(1)\n"
    "for ln in lines:\n"
    "    cmd, src, dst = ln.split(' ')\n"
    "    if cmd == 'put':\n"
    "        shutil.copy(src, os.path.join(os.environ['FAKE_INBOX'], dst.rsplit('/', 1)[-1]))\n"
    "    elif cmd == 'get' and not os.environ.get('FAKE_NOGET'):\n"
    "        shutil.copy(os.path.join(os.environ['FAKE_INBOX'], src.rsplit('/', 1)[-1]), dst)\n"
    "        if os.environ.get('FAKE_WRONG'):\n            open(dst, 'ab').write(b'x')\n"
    % sys.executable
)


@pytest.fixture()
def box():
    d = Path(fresh_dir())
    (d / "inbox").mkdir()
    (d / "sftp").write_text(FAKE_SFTP)
    (d / "sftp").chmod((d / "sftp").stat().st_mode | stat.S_IXUSR)
    f = d / "list-a.txt"
    f.write_bytes(b"example-owner/example-repo\n")
    env = dict(os.environ, VOYAGER_SFTP=str(d / "sftp"), FAKE_INBOX=str(d / "inbox"), FAKE_LOG=str(d / "log.json"))
    yield d, f, env
    shutil.rmtree(d, ignore_errors=True)


def send(env, *args):
    return subprocess.run([sys.executable, "-I", str(SEND), *args], capture_output=True, text=True, env=env, timeout=60)


def test_a_file_is_put_read_back_and_called_a_transit_check_not_ok(box):
    d, f, env = box
    p = send(env, str(f))
    want = hashlib.sha256(f.read_bytes()).hexdigest()
    assert p.returncode == 0
    assert "%s list-a.txt transit check: match" % want in p.stdout
    assert " OK" not in p.stdout and "approves every added repo" in p.stdout
    assert (d / "inbox" / "list-a.txt").read_bytes() == f.read_bytes()


def test_sftp_runs_in_batch_mode_with_a_pinned_host_key_and_only_put_and_get(box):
    d, f, env = box
    send(env, str(f))
    log = json.loads((d / "log.json").read_text())
    assert "BatchMode=yes" in log["args"] and "StrictHostKeyChecking=yes" in log["args"]
    assert any(a.startswith("UserKnownHostsFile=") and a.endswith("voyager_known_hosts") for a in log["args"])
    assert log["args"][-1] == "voyager" and "-b" in log["args"]
    assert [ln.split(" ")[0] for ln in log["batch"]] == ["put", "get"]
    assert all("/inbox/list-a.txt" in ln for ln in log["batch"])


def test_expected_hash_that_matches_passes_and_one_that_differs_sends_nothing(box):
    d, f, env = box
    want = hashlib.sha256(f.read_bytes()).hexdigest()
    assert send(env, str(f), "--expect", "list-a.txt=" + want.upper()).returncode == 0
    (d / "inbox" / "list-a.txt").unlink()
    p = send(env, str(f), "--expect", "list-a.txt=" + "1" * 64)
    assert p.returncode == 1 and "MISMATCH" in p.stdout and not (d / "inbox" / "list-a.txt").exists()


def test_a_readback_that_differs_is_a_failure(box):
    _, f, env = box
    p = send(dict(env, FAKE_WRONG="1"), str(f))
    assert p.returncode == 1 and "transit check: DIFFERENT" in p.stdout


def test_a_missing_readback_is_a_failure(box):
    _, f, env = box
    p = send(dict(env, FAKE_NOGET="1"), str(f))
    assert p.returncode == 1 and "TRANSFER-FAILED" in p.stdout


def test_a_failed_transfer_is_reported_and_exits_one(box):
    _, f, env = box
    p = send(dict(env, FAKE_FAIL="1"), str(f))
    assert p.returncode == 1 and "TRANSFER-FAILED" in p.stdout


def test_there_is_no_dest_option_and_no_command_wording(box):
    _, f, env = box
    assert send(env, str(f), "--dest", "C:/elsewhere").returncode == 2
    text = SEND.read_text()
    assert "<command>" not in text and "scp" not in text.replace("sftp", "")


@pytest.mark.parametrize("name", ["a b.txt", "x;y.txt", "$(id).txt", "..", "q'uote.txt"])
def test_an_unsafe_file_name_is_refused_and_not_sent(box, name):
    d, _, env = box
    odd = d / name
    odd.write_bytes(b"x\n") if name != ".." else None
    p = send(env, str(odd))
    assert p.returncode == 1 and "refused" in p.stdout and list((d / "inbox").iterdir()) == []

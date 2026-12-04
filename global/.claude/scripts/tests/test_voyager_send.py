"""voyager_send.py: stand-in scp and ssh programs in a temporary folder; nothing leaves this machine."""
import hashlib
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
# Stand-in scp: copies its second-to-last argument into $FAKE_INBOX under the last argument's file name.
FAKE_SCP = (
    "#!%s\nimport os, shutil, sys\n"
    "if os.environ.get('FAKE_SCP_FAIL'):\n    sys.stderr.write('Permission denied\\n'); sys.exit(1)\n"
    "shutil.copy(sys.argv[-2], os.path.join(os.environ['FAKE_INBOX'], sys.argv[-1].rsplit('/', 1)[-1]))\n" % sys.executable
)
# Stand-in ssh: prints the sha256 of the inbox file named in the PowerShell command (or a wrong one when FAKE_WRONG is set).
FAKE_SSH = (
    "#!%s\nimport hashlib, os, re, sys\n"
    "name = sys.argv[-1].split(chr(92))[-1].split(chr(39))[0]\n"
    "print('0' * 64 if os.environ.get('FAKE_WRONG') else hashlib.sha256(open(os.path.join(os.environ['FAKE_INBOX'], name), 'rb').read()).hexdigest().upper())\n"
    % sys.executable
)


@pytest.fixture()
def box():
    d = Path(fresh_dir())
    (d / "inbox").mkdir()
    for n, body in (("scp", FAKE_SCP), ("ssh", FAKE_SSH)):
        (d / n).write_text(body)
        (d / n).chmod(d.joinpath(n).stat().st_mode | stat.S_IXUSR)
    f = d / "list-a.txt"
    f.write_bytes(b"example-owner/example-repo\n")
    env = dict(os.environ, VOYAGER_SCP=str(d / "scp"), VOYAGER_SSH=str(d / "ssh"), FAKE_INBOX=str(d / "inbox"))
    yield d, f, env
    shutil.rmtree(d, ignore_errors=True)


def send(env, *args):
    return subprocess.run([sys.executable, "-I", str(SEND), *args], capture_output=True, text=True, env=env, timeout=60)


def test_a_file_is_copied_and_its_hash_read_back_from_the_tower(box):
    d, f, env = box
    p = send(env, str(f))
    want = hashlib.sha256(f.read_bytes()).hexdigest()
    assert p.returncode == 0 and p.stdout.strip() == "%s list-a.txt OK" % want
    assert (d / "inbox" / "list-a.txt").read_bytes() == f.read_bytes()


def test_expected_hash_that_matches_passes_and_one_that_differs_sends_nothing(box):
    d, f, env = box
    want = hashlib.sha256(f.read_bytes()).hexdigest()
    assert send(env, str(f), "--expect", "list-a.txt=" + want.upper()).returncode == 0
    (d / "inbox" / "list-a.txt").unlink()
    p = send(env, str(f), "--expect", "list-a.txt=" + "1" * 64)
    assert p.returncode == 1 and "MISMATCH" in p.stdout and not (d / "inbox" / "list-a.txt").exists()


def test_a_hash_that_differs_on_the_tower_is_a_failure(box):
    _, f, env = box
    p = send(dict(env, FAKE_WRONG="1"), str(f))
    assert p.returncode == 1 and "MISMATCH" in p.stdout


def test_a_failed_copy_is_reported_and_exits_one(box):
    _, f, env = box
    p = send(dict(env, FAKE_SCP_FAIL="1"), str(f))
    assert p.returncode == 1 and "COPY-FAILED" in p.stdout


@pytest.mark.parametrize("name", ["a b.txt", "x;y.txt", "$(id).txt"])
def test_an_unsafe_file_name_is_refused_and_not_sent(box, name):
    d, _, env = box
    odd = d / name
    odd.write_bytes(b"x\n")
    p = send(env, str(odd))
    assert p.returncode == 1 and "refused" in p.stdout and list((d / "inbox").iterdir()) == []

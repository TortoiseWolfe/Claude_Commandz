"""voyager_gate.py: the tower's forced command for NX-01's two SSH keys. Stand-in guards in a temporary folder; no real file is touched."""
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

GATE = Path(__file__).resolve().parents[1] / "voyager_gate.py"


@pytest.fixture()
def tmp_path():
    """Shadows pytest's own tmp_path: that one leaves a pytest-of-<user> folder in the temp folder, which test_no_tmp_leak.py refuses."""
    d = fresh_dir()
    yield Path(d)
    shutil.rmtree(d, ignore_errors=True)
NAMES = ("secret-guard.py", "list-file-guard.py", "own-review-merge-guard.py", "sound-gate-guard.py", "docker-first-guard.py")
# A stand-in guard: refuses (exit 2) any command that contains the word BADWORD, the way the real ones refuse on their own rules.
FAKE = (
    "import json, sys\n"
    "d = json.load(sys.stdin)\n"
    "sys.stderr.write('stand-in says no\\n') if 'BADWORD' in d['tool_input']['command'] else None\n"
    "sys.exit(2 if 'BADWORD' in d['tool_input']['command'] else 0)\n"
)


@pytest.fixture()
def env(tmp_path):
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for n in NAMES:
        (hooks / n).write_text(FAKE)
    afa = tmp_path / "afa"
    e = dict(os.environ, VOYAGER_HOOKS_DIR=str(hooks), VOYAGER_AFA_DIR=str(afa))
    return e, hooks, afa


def gate(e, mode, command, stdin=b""):
    e = dict(e, SSH_ORIGINAL_COMMAND=command)
    return subprocess.run([sys.executable, "-I", str(GATE), mode], input=stdin, capture_output=True, env=e, timeout=60)


def test_session_runs_an_ordinary_command(env):
    p = gate(env[0], "session", "echo hello-voyager")
    assert p.returncode == 0 and p.stdout.strip() == b"hello-voyager"


def test_session_refuses_what_a_guard_refuses_and_never_echoes_the_command(env):
    p = gate(env[0], "session", "echo BADWORD-secret-looking")
    assert p.returncode == 126 and b"stand-in says no" in p.stderr
    assert b"secret-looking" not in p.stderr


def test_every_guard_is_asked(env):
    e, hooks, _ = env
    (hooks / "sound-gate-guard.py").write_text("import sys\nsys.exit(2)\n")
    assert gate(e, "session", "echo hi").returncode == 126


def test_a_missing_guard_refuses(env):
    e, hooks, _ = env
    (hooks / "list-file-guard.py").unlink()
    p = gate(e, "session", "echo hi")
    assert p.returncode == 126 and b"missing" in p.stderr


def test_no_command_means_no_login_shell(env):
    assert gate(env[0], "session", "").returncode == 126


@pytest.mark.parametrize("cmd", ["sftp", "/usr/lib/openssh/sftp-server"])
def test_sftp_is_refused(env, cmd):
    assert gate(env[0], "session", cmd).returncode == 126


@pytest.mark.parametrize("cmd", [
    "cat ~/.ssh/authorized_keys",
    "echo x >> /mnt/c/ProgramData/ssh/administrators_authorized_keys",
    "rm /home/x/.claude/scripts/voyager_gate.py",
    "cat /mnt/c/ProgramData/ssh/sshd_config",
    "CAT ~/.SSH/AUTHORIZED_KEYS",
])
def test_the_gate_and_the_ssh_server_settings_are_off_limits(env, cmd):
    p = gate(env[0], "session", cmd)
    assert p.returncode == 126 and b"SSH" in p.stderr.upper()


def test_scp_write_path_is_checked_as_a_write(env, tmp_path):
    ok = gate(env[0], "session", "scp -t %s/incoming" % tmp_path)
    assert b"refused" not in ok.stderr  # the scp program itself may complain; the gate let it through
    bad = gate(env[0], "session", "scp -t -- %s/BADWORD-dir" % tmp_path)
    assert bad.returncode == 126


def test_scp_read_path_is_checked_as_a_read(env, tmp_path):
    assert gate(env[0], "session", "scp -f %s/BADWORD" % tmp_path).returncode == 126


def test_a_scp_without_one_plain_path_is_refused(env):
    assert gate(env[0], "session", "scp -r somewhere").returncode == 126


def test_a_split_up_keys_file_name_is_still_seen(env):
    p = gate(env[0], "session", "cat ~/.ssh/authorized\"\"_keys")
    assert p.returncode == 126 and b"SSH" in p.stderr.upper()


@pytest.mark.parametrize("opts", ["-r -t", "-d -t", "-t -S"])
def test_scp_options_outside_the_plain_forms_are_refused(env, tmp_path, opts):
    assert gate(env[0], "session", "scp %s %s/x" % (opts, tmp_path)).returncode == 126


def test_scp_may_not_write_into_a_folder(env, tmp_path):
    p = gate(env[0], "session", "scp -t %s" % tmp_path)
    assert p.returncode == 126 and b"folder" in p.stderr


def test_the_lists_temp_name_is_never_written_through_a_link(env, tmp_path):
    e, _, afa = env
    afa.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (afa / "merge-repos.txt.incoming").symlink_to(victim)
    assert gate(e, "lists", "put merge-list", b"a/b\n").returncode == 0
    assert victim.read_text() == "keep"


def test_the_lists_folder_may_not_be_a_link(env, tmp_path):
    e, _, afa = env
    real = tmp_path / "real"
    real.mkdir()
    afa.symlink_to(real)
    assert gate(e, "lists", "put merge-list", b"a/b\n").returncode == 126
    assert not any(real.iterdir())


def test_lists_key_writes_the_one_named_list_and_prints_its_hash(env):
    e, _, afa = env
    body = b"example-owner/example-repo\n"
    p = gate(e, "lists", "put merge-list", body)
    assert p.returncode == 0
    want = hashlib.sha256(body).hexdigest()
    assert p.stdout.decode().startswith(want)
    written = [f for f in afa.iterdir() if f.name.startswith("merge-")]
    assert len(written) == 1 and written[0].read_bytes() == body and (written[0].stat().st_mode & 0o777) == 0o600


@pytest.mark.parametrize("cmd", ["put peer-list", "put merge-list; id", "put ../x", "bash", "put merge-list extra", ""])
def test_lists_key_does_nothing_else(env, cmd):
    e, _, afa = env
    assert gate(e, "lists", cmd, b"x/y\n").returncode == 126
    assert not afa.exists() or not any(afa.iterdir())


def test_lists_key_refuses_empty_oversize_and_binary(env):
    e, _, _ = env
    assert gate(e, "lists", "put merge-list", b"  \n").returncode == 126
    assert gate(e, "lists", "put merge-list", b"a" * (64 * 1024 + 1)).returncode == 126
    assert gate(e, "lists", "put merge-list", b"\xff\xfe\x00").returncode == 126


def test_a_replaced_list_leaves_no_temp_file(env):
    e, _, afa = env
    gate(e, "lists", "put own-review-list", b"a/b\n")
    gate(e, "lists", "put own-review-list", b"c/d\n")
    names = sorted(f.name for f in afa.iterdir())
    assert len(names) == 1 and not names[0].endswith(".incoming")


def test_usage_error(env):
    p = subprocess.run([sys.executable, "-I", str(GATE), "nope"], capture_output=True, env=env[0])
    assert p.returncode == 2

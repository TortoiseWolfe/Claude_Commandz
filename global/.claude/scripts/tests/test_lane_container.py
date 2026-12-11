"""Tests for lane_container.sh that need no Docker engine (a fake docker stands in; --dry-run prints the command it would run).

The real isolation proof, from inside a container, is run_lane_container_docker.sh (a person or lane runs it: the CI closed room hides Docker, so it is not a CI step, like run_wall_lock_docker.sh).
Every name, path and value here is made up.
"""
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "lane_container.sh"


@pytest.fixture
def tmp_path():
    """Shadows pytest's tmp_path: its pytest-of-<user> folder would stay in the temp folder (test_no_tmp_leak.py fails on that)."""
    d = Path(fresh_dir())
    yield d
    shutil.rmtree(d, ignore_errors=True)


def make_home(tmp_path):
    home = tmp_path / "home"
    (home / ".claude/state/lanes/2026-12-10-t").mkdir(parents=True)
    (home / "repos/.worktrees/app--t").mkdir(parents=True)
    (home / ".codex").mkdir()
    (home / ".codex/auth.json").write_text('{"fake":"login"}\n')
    (home / "key").write_text("fake-provider-key-value")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    return home, bindir


def run(tmp_path, *args, home=None, bindir=None):
    if home is None:
        home, bindir = make_home(tmp_path)
    env = {"HOME": str(home), "PATH": f"{bindir}:{os.environ['PATH']}", "LANE_SCAN_REPOS": str(home / "repos")}
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60), home


def toks(out):
    return shlex.split(out)  # the dry run prints the command through printf %q


def mounts(out):
    t = toks(out)
    return [t[i + 1] for i, x in enumerate(t[:-1]) if x == "--mount"]


def paths(home):
    return str(home / "repos/.worktrees/app--t"), str(home / ".claude/state/lanes/2026-12-10-t")


def test_dry_run_shows_only_the_two_mounts_and_a_shut_container(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "codex", "exec", "x", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    t = toks(r.stdout)
    for need in ("--read-only", "--cap-drop", "ALL", "no-new-privileges", "--pids-limit"):
        assert need in t, need
    assert mounts(r.stdout) == [f"type=bind,src={wt},dst={wt}", f"type=bind,src={hand},dst={hand}"]  # nothing but the worktree and the lane folder
    for never in (".ssh", ".config", "docker.sock"):
        assert not any(never in x for x in mounts(r.stdout)), never
    assert "--privileged" not in t and "host" not in t


def test_sign_in_is_one_read_only_file(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    auth = f"{home}/.codex/auth.json:/home/lane/.codex/auth.json"
    r, _ = run(tmp_path, "--dry-run", "--auth", auth, wt, hand, "--", "codex", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    assert f"type=bind,src={home}/.codex/auth.json,dst=/home/lane/.codex/auth.json,readonly" in mounts(r.stdout)
    r, _ = run(tmp_path, "--dry-run", "--auth", f"{home}/.codex:/home/lane/.codex", wt, hand, "--", "codex", home=home, bindir=bindir)
    assert r.returncode == 97 and "not a regular file" in r.stderr  # a folder is never a sign-in
    r, _ = run(tmp_path, "--dry-run", "--auth", f"{home}/.codex/auth.json:/etc/x", wt, hand, "--", "codex", home=home, bindir=bindir)
    assert r.returncode == 97


def test_key_value_never_reaches_a_command_line(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    r, _ = run(tmp_path, "--dry-run", "--key", f"PROOF_KEY={home}/key", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    assert "PROOF_KEY" in toks(r.stdout) and "fake-provider-key-value" not in r.stdout + r.stderr
    r, _ = run(tmp_path, "--dry-run", "--key", f"PROOF_KEY={home}/missing", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0 and "PROOF_KEY" not in toks(r.stdout)  # a provider with no key is left out


def test_settings_files_in_the_worktree_are_masked(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    Path(wt, ".env").write_text("FAKE=1\n")
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    assert f"type=bind,src=/dev/null,dst={wt}/.env,readonly" in mounts(r.stdout)


def test_linked_worktree_mounts_only_the_git_folder_with_hooks_and_config_read_only(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    main = home / "repos/main-app"
    (main / ".git/hooks").mkdir(parents=True)
    (main / ".git/config").write_text("[core]\n")
    (main / ".git/worktrees/app--t").mkdir(parents=True)
    (main / ".git/worktrees/app--t/commondir").write_text("../..\n")
    Path(wt, ".git").write_text(f"gitdir: {main}/.git/worktrees/app--t\n")
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    m = mounts(r.stdout)
    assert f"type=bind,src={main}/.git,dst={main}/.git" in m
    assert f"type=bind,src={main}/.git/hooks,dst={main}/.git/hooks,readonly" in m
    assert f"{main}/.git/modules:ro" in r.stdout
    assert f"type=bind,src={main}/.git/config,dst={main}/.git/config,readonly" in m
    assert not any(x.startswith(f"type=bind,src={main},") for x in m)  # never the main checkout's files
    assert f"type=bind,src={wt}/.git,dst={wt}/.git,readonly" in m  # the worktree's .git file cannot be retargeted
    gd = f"{main}/.git/worktrees/app--t"
    assert f"type=bind,src={main}/.git/worktrees,dst={main}/.git/worktrees,readonly" in m  # other worktrees' folders are read-only
    assert f"type=bind,src={gd},dst={gd}" in m  # this worktree's own folder is writable again on top
    assert f"type=bind,src={gd}/commondir,dst={gd}/commondir,readonly" in m
    assert f"type=bind,src=/dev/null,dst={gd}/gitdir,readonly" in m  # a missing pointer file is covered, not left creatable
    assert f"type=bind,src=/dev/null,dst={gd}/config.worktree,readonly" in m
    assert f"type=bind,src=/dev/null,dst={main}/.git/config.worktree,readonly" in m
    assert f"type=bind,src=/dev/null,dst={main}/.git/commondir,readonly" in m  # a commondir in the common folder would redirect git


def test_missing_hooks_folder_is_covered_and_odd_git_folders_are_refused(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    main = home / "repos/main-app"
    (main / ".git").mkdir(parents=True)
    (main / ".git/config").write_text("[core]\n")
    (main / ".git/worktrees/app--t").mkdir(parents=True)
    (main / ".git/worktrees/app--t/commondir").write_text("../..\n")
    Path(wt, ".git").write_text(f"gitdir: {main}/.git/worktrees/app--t\n")
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    assert f"{main}/.git/hooks:ro" in r.stdout  # no hooks folder yet: an empty read-only tmpfs goes over the spot
    other = home / "repos/not-a-dot-git/worktrees/x"
    other.mkdir(parents=True)
    (other / "commondir").write_text("../..\n")
    Path(wt, ".git").write_text(f"gitdir: {other}\n")
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 97, r.stderr  # a gitdir whose common folder is not a .git folder
    Path(wt, ".git").write_text(f"gitdir: {main}/.git\n")
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 97, r.stderr  # a .git file that names the common folder itself leaves nothing to lock down


def test_main_checkout_git_folder_locks_other_worktrees_and_pointers(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    Path(wt, ".git").unlink(missing_ok=True)
    (Path(wt) / ".git/worktrees/other").mkdir(parents=True)
    r, _ = run(tmp_path, "--dry-run", wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, r.stderr
    m = mounts(r.stdout)
    assert f"type=bind,src={wt}/.git/worktrees,dst={wt}/.git/worktrees,readonly" in m
    assert f"type=bind,src=/dev/null,dst={wt}/.git/commondir,readonly" in m
    assert f"type=bind,src={wt}/.git,dst={wt}/.git" in m  # .git is a mount point: it cannot be renamed away
    assert f"{wt}/.git/modules:ro" in r.stdout  # submodule git folders (hooks, config) cannot be written
    assert f"type=bind,src=/dev/null,dst={wt}/.git/config.worktree,readonly" in m


def test_refusals(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    for bad_checkout in (str(home), str(home / "repos"), str(home / ".codex"), "/"):
        r, _ = run(tmp_path, "--dry-run", bad_checkout, hand, "--", "true", home=home, bindir=bindir)
        assert r.returncode == 97, (bad_checkout, r.stderr)
    r, _ = run(tmp_path, "--dry-run", wt, str(home / "repos"), "--", "true", home=home, bindir=bindir)
    assert r.returncode == 97  # a lane folder outside ~/.claude/state/lanes
    r, _ = run(tmp_path, "--dry-run", wt, wt, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 97
    r, _ = run(tmp_path, "--dry-run", wt, hand, home=home, bindir=bindir)
    assert r.returncode == 2  # no command


def test_a_prompt_holding_a_real_secret_value_ends_the_start(tmp_path):
    home, bindir = make_home(tmp_path)
    wt, hand = paths(home)
    (home / "repos/hub").mkdir(parents=True, exist_ok=True)
    fake_repo = home / "repos/client-x"
    fake_repo.mkdir()
    (fake_repo / ".env").write_text("FAKE_DB_PASSWORD=zq9-fake-secret-value-44\n")
    prompt = Path(hand) / "prompt.md"
    prompt.write_text("use the password zq9-fake-secret-value-44 to connect\n")
    r, _ = run(tmp_path, "--scan", str(prompt), wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 98, (r.stdout, r.stderr)
    assert "zq9-fake-secret-value-44" not in r.stdout + r.stderr  # names only, never values
    prompt.write_text("a clean prompt\n")
    r, _ = run(tmp_path, "--scan", str(prompt), wt, hand, "--", "true", home=home, bindir=bindir)
    assert r.returncode == 0, (r.stdout, r.stderr)

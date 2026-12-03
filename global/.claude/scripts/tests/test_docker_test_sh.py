"""Tests for docker_test.sh: one plain command that runs a worktree's tests in a throwaway container.

A fake docker and a fake timeout sit first on PATH and record their argv, one argument a line, so no container ever starts.
HOME is a fresh temp folder holding repos/.worktrees/demo/global/.claude/scripts.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "docker_test.sh"
UID = os.getuid()

FAKE_DOCKER = """#!/bin/bash
printf '%s\\n' "$@" > "$FAKE_DOCKER_ARGV"
echo "============ 3 passed in 0.12s ============"
echo "left in temp: 0"
exit ${FAKE_DOCKER_EXIT:-0}
"""
FAKE_TIMEOUT = """#!/bin/bash
shift
exec "$@"
"""


@pytest.fixture
def env():
    root = Path(fresh_dir(prefix="dt-"))
    home = root / "home"
    wd = home / "repos" / ".worktrees" / "demo" / "global" / ".claude" / "scripts"
    wd.mkdir(parents=True)
    (home / "repos" / ".worktrees" / "other").mkdir()
    bindir = root / "bin"
    bindir.mkdir()
    for name, text in (("docker", FAKE_DOCKER), ("timeout", FAKE_TIMEOUT)):
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    out_root = Path("/tmp/claude-%d" % UID)
    out_root.mkdir(exist_ok=True)
    out_dir = Path(fresh_dir(prefix="dt-out-", dir=str(out_root)))
    argv = root / "argv.txt"
    e = dict(os.environ, HOME=str(home), PATH=str(bindir) + os.pathsep + os.environ["PATH"], FAKE_DOCKER_ARGV=str(argv))
    yield {"home": home, "wt": home / "repos" / ".worktrees" / "demo", "out": out_dir / "out.txt", "out_dir": out_dir,
           "argv": argv, "env": e, "root": root}
    shutil.rmtree(out_dir, ignore_errors=True)


def run(ctx, recipe="python-pytest", wt=None, workdir="global/.claude/scripts", out=None, tests=("tests/test_x.py",)):
    args = ["bash", str(SCRIPT), recipe, str(wt or ctx["wt"]), workdir, str(out or ctx["out"]), *tests]
    return subprocess.run(args, capture_output=True, text=True, env=ctx["env"], timeout=60)


def test_good_call_builds_the_expected_argv(env):
    r = run(env, tests=("tests/test_x.py", "tests/test_y.py::test_a"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["exit=0", "============ 3 passed in 0.12s ============", "left in temp: 0"]
    argv = env["argv"].read_text().splitlines()
    assert argv[:2] == ["run", "--rm"]
    name = argv[argv.index("--name") + 1]
    assert name.startswith("dt-demo-") and len(name) == len("dt-demo-") + 8
    assert "%s:/repo:ro" % env["wt"] in argv
    assert argv[argv.index("-w") + 1] == "/repo/global/.claude/scripts"
    assert "python:3.12-slim" in argv
    i = argv.index("sh")
    assert argv[i + 1] == "-c"
    script = argv[i + 2]
    assert "pytest" in script and '"$@"' in script
    assert "tests/test_x.py" not in script and "test_y" not in script
    assert argv[i + 3:] == ["sh", "tests/test_x.py", "tests/test_y.py::test_a"]
    assert "3 passed" in env["out"].read_text()


ROOM_FLAGS = ["--cap-add", "SYS_ADMIN", "--security-opt", "seccomp=unconfined", "--security-opt", "apparmor=unconfined"]


def test_room_recipe_has_exactly_the_three_flags(env):
    r = run(env, recipe="python-pytest-room")
    assert r.returncode == 0, r.stderr
    argv = env["argv"].read_text().splitlines()
    i = argv.index("--cap-add")
    assert argv[i:i + 6] == ROOM_FLAGS
    assert argv.count("--cap-add") == 1 and argv.count("--security-opt") == 2
    assert "%s:/repo:ro" % env["wt"] in argv
    assert not any("privileged" in a for a in argv)
    assert "PKGS=git util-linux" in argv


def test_plain_recipe_has_none_of_them(env):
    r = run(env)
    assert r.returncode == 0, r.stderr
    argv = env["argv"].read_text().splitlines()
    for flag in ("--cap-add", "--security-opt", "--privileged"):
        assert flag not in argv
    assert not any("SYS_ADMIN" in a or "unconfined" in a for a in argv)
    assert "PKGS=git" in argv


def test_exit_code_is_the_containers(env):
    env["env"]["FAKE_DOCKER_EXIT"] = "5"
    r = run(env)
    assert r.returncode == 5
    assert r.stdout.splitlines()[0] == "exit=5"


def assert_refused(ctx, r):
    assert r.returncode == 64, (r.returncode, r.stderr)
    assert r.stderr.startswith("REFUSED ")
    assert len(r.stderr.strip().splitlines()) == 1
    assert not ctx["argv"].exists(), "docker was called"


def test_bad_recipe(env):
    assert_refused(env, run(env, recipe="node-jest"))


def test_worktree_outside_worktrees_folder(env):
    other = env["home"] / "repos" / "plain"
    (other / "global").mkdir(parents=True)
    assert_refused(env, run(env, wt=other, workdir="global"))


def test_worktree_two_levels_down(env):
    deep = env["home"] / "repos" / ".worktrees" / "demo" / "global"
    assert_refused(env, run(env, wt=deep, workdir="."))


def test_symlinked_worktree(env):
    link = env["home"] / "repos" / ".worktrees" / "linked"
    link.symlink_to(env["wt"])
    assert_refused(env, run(env, wt=link))


def test_dotdot_in_workdir(env):
    assert_refused(env, run(env, workdir="global/../../other"))


def test_workdir_not_a_folder(env):
    assert_refused(env, run(env, workdir="nope"))


def test_workdir_symlink_leaving_the_worktree(env):
    (env["wt"] / "esc").symlink_to(env["home"])
    assert_refused(env, run(env, workdir="esc"))


@pytest.mark.parametrize("bad", ["-k", "-rf", "tests/a;b.py", "tests/$X.py", "/abs/t.py", "tests/../x.py", "tests/a b.py", "tests/`x`.py"])
def test_bad_testpath(env, bad):
    assert_refused(env, run(env, tests=("tests/ok.py", bad)))


def test_no_testpath(env):
    assert_refused(env, run(env, tests=()))


def test_outfile_outside_tmp_claude(env):
    assert_refused(env, run(env, out=env["root"] / "out.txt"))


def test_outfile_a_symlink(env):
    target = env["out_dir"] / "real.txt"
    target.write_text("x")
    link = env["out_dir"] / "link.txt"
    link.symlink_to(target)
    assert_refused(env, run(env, out=link))


def test_outfile_folder_symlinked_out(env):
    link = env["out_dir"] / "sub"
    link.symlink_to(env["root"])
    assert_refused(env, run(env, out=link / "out.txt"))

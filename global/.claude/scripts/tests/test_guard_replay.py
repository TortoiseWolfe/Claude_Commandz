"""Tests for guard_replay.py: feed one corpus case to the three Bash guards and print allow or refuse per guard, never the command.

The checkout's global/.claude pieces the replay needs are copied under a fake HOME/repos so the --root rule (under $HOME/repos) holds.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

GLOBAL_CLAUDE = Path(__file__).resolve().parents[2]
SCRIPT = GLOBAL_CLAUDE / "scripts" / "guard_replay.py"
UID = os.getuid()


@pytest.fixture
def ctx():
    root = Path(fresh_dir(prefix="gr-"))
    home = root / "home"
    claude = home / "repos" / "demo" / "global" / ".claude"
    (claude / "scripts").mkdir(parents=True)
    shutil.copy2(GLOBAL_CLAUDE / "scripts" / "guard_corpus_check.py", claude / "scripts")
    shutil.copytree(GLOBAL_CLAUDE / "no-ai-wall", claude / "no-ai-wall")
    shutil.copytree(GLOBAL_CLAUDE / "hooks", claude / "hooks", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    cases = claude / "hooks" / "tests" / "corpus" / "cases"
    cases.mkdir(parents=True)
    for name in ("dfg-hostnpm.json", "named-chain-wall-1.json", "named-docker-test-1.json"):
        shutil.copy2(GLOBAL_CLAUDE / "hooks" / "tests" / "corpus" / "cases" / name, cases / name)
    out_root = Path("/tmp/claude-%d" % UID)
    out_root.mkdir(exist_ok=True)
    out_dir = Path(fresh_dir(prefix="gr-out-", dir=str(out_root)))
    e = dict(os.environ, HOME=str(home))
    yield {"claude": claude, "cases": cases, "out_dir": out_dir, "env": e, "root": root, "home": home}
    shutil.rmtree(out_dir, ignore_errors=True)


def run(ctx, case, root=None):
    args = [sys.executable, "-I", str(SCRIPT), "--root", str(root or ctx["claude"]), str(case)]
    return subprocess.run(args, capture_output=True, text=True, env=ctx["env"], timeout=240)


def test_a_refusal_names_the_guard_and_the_reason_only(ctx):
    r = run(ctx, ctx["cases"] / "dfg-hostnpm.json")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert "wall: allow" in lines and "secret-guard: allow" in lines and "docker-first: refuse" in lines
    assert any(l.startswith("BLOCKED") for l in lines)
    assert "npm test" not in r.stdout and "[ -f x ]" not in r.stdout


def test_an_allow_prints_three_allow_lines(ctx):
    r = run(ctx, ctx["cases"] / "named-docker-test-1.json")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["wall: allow", "secret-guard: allow", "docker-first: allow"]
    assert "docker_test" not in r.stdout


def test_the_wall_refusal_is_one_more_line(ctx):
    r = run(ctx, ctx["cases"] / "named-chain-wall-1.json")
    lines = r.stdout.splitlines()
    assert lines[0] == "wall: refuse" and lines[1].startswith("no-ai wall W")
    assert len(lines) == 4
    # the refusal names the one word that matched (the path, point 8 of the wall review), never the command around it
    assert "scratch_tree" not in r.stdout and "echo x" not in r.stdout


def test_case_in_the_tmp_folder_is_accepted(ctx):
    case = ctx["out_dir"] / "case.json"
    shutil.copy2(ctx["cases"] / "named-docker-test-1.json", case)
    assert run(ctx, case).returncode == 0


def test_case_outside_the_allowed_folders_is_refused(ctx):
    case = ctx["root"] / "case.json"
    shutil.copy2(ctx["cases"] / "named-docker-test-1.json", case)
    r = run(ctx, case)
    assert r.returncode == 64 and r.stderr.startswith("REFUSED ")
    assert r.stdout == ""


def test_root_outside_home_repos_is_refused(ctx):
    other = ctx["root"] / "elsewhere"
    shutil.copytree(ctx["claude"], other)
    r = run(ctx, ctx["cases"] / "named-docker-test-1.json", root=other)
    assert r.returncode == 64 and r.stderr.startswith("REFUSED ")


def test_root_without_the_check_script_is_refused(ctx):
    bare = ctx["home"] / "repos" / "bare"
    bare.mkdir()
    r = run(ctx, ctx["cases"] / "named-docker-test-1.json", root=bare)
    assert r.returncode == 64


def test_relative_paths_are_refused(ctx):
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--root", "demo", "x.json"], capture_output=True, text=True,
                       env=ctx["env"], timeout=60)
    assert r.returncode == 64

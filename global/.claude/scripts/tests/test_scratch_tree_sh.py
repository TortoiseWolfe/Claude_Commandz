"""Tests for scratch_tree.sh: copy a tree out of git into a scratch folder. A real tiny git repo is made under a fake HOME/repos."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPT = Path(__file__).resolve().parent.parent / "scratch_tree.sh"
UID = os.getuid()


def git(repo, *args, env=None):
    e = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
             GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=e)


@pytest.fixture
def ctx():
    root = Path(fresh_dir(prefix="st-"))
    home = root / "home"
    repo = home / "repos" / "demo"
    (repo / "a" / "b").mkdir(parents=True)
    (repo / "a" / "b" / "one.txt").write_text("1\n")
    (repo / "a" / "two.txt").write_text("2\n")
    (repo / "top.txt").write_text("t\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "branch", "-M", "main")
    out_root = Path("/tmp/claude-%d" % UID)
    out_root.mkdir(exist_ok=True)
    out_dir = Path(fresh_dir(prefix="st-out-", dir=str(out_root)))
    e = dict(os.environ, HOME=str(home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    yield {"home": home, "repo": repo, "dest": out_dir / "tree", "out_dir": out_dir, "env": e, "root": root}
    shutil.rmtree(out_dir, ignore_errors=True)


def run(c, ref="main", dest=None, paths=("a",), repo=None):
    args = ["bash", str(SCRIPT), str(repo or c["repo"]), ref, str(dest or c["dest"]), *paths]
    return subprocess.run(args, capture_output=True, text=True, env=c["env"], timeout=60)


def refused(r):
    assert r.returncode == 64, (r.returncode, r.stdout, r.stderr)
    assert r.stderr.startswith("REFUSED ")


def test_copy_a_folder(ctx):
    r = run(ctx)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("copied 2 files from ") and r.stdout.strip().endswith(" to %s" % ctx["dest"])
    assert (ctx["dest"] / "a" / "b" / "one.txt").read_text() == "1\n"
    assert not (ctx["dest"] / "top.txt").exists()


def test_copy_whole_tree_into_an_empty_folder(ctx):
    ctx["dest"].mkdir()
    r = run(ctx, paths=())
    assert r.returncode == 0, r.stderr
    assert "copied 3 files" in r.stdout


def test_ref_starting_with_dash(ctx):
    refused(run(ctx, ref="-x"))


def test_ref_with_odd_character(ctx):
    refused(run(ctx, ref="main;ls"))


def test_unknown_ref(ctx):
    refused(run(ctx, ref="nope"))


def test_dest_not_empty(ctx):
    ctx["dest"].mkdir()
    (ctx["dest"] / "x").write_text("x")
    refused(run(ctx))


def test_dest_a_symlink(ctx):
    target = ctx["out_dir"] / "real"
    target.mkdir()
    ctx["dest"].symlink_to(target)
    refused(run(ctx))
    assert list(target.iterdir()) == []


def test_dest_outside_tmp_claude(ctx):
    refused(run(ctx, dest=ctx["root"] / "tree"))


def test_dest_folder_symlinked_out(ctx):
    link = ctx["out_dir"] / "sub"
    link.symlink_to(ctx["root"])
    refused(run(ctx, dest=link / "tree"))


def test_dotdot_path(ctx):
    refused(run(ctx, paths=("a/../top.txt",)))


def test_path_with_dash_or_slash_start(ctx):
    refused(run(ctx, paths=("-a",)))
    refused(run(ctx, paths=("/a",)))


def test_repo_outside_home_repos(ctx):
    elsewhere = ctx["root"] / "elsewhere"
    shutil.copytree(ctx["repo"], elsewhere)
    refused(run(ctx, repo=elsewhere))


def test_repo_not_git(ctx):
    plain = ctx["home"] / "repos" / "plain"
    plain.mkdir()
    refused(run(ctx, repo=plain))

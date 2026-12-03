"""Tests for guard_corpus_collect.py. Made-up note files in tmp_path only; no command is ever run."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import guard_corpus_collect as gcc  # noqa: E402
from tmpdirs import fresh_dir  # noqa: E402

HOME = "/made/up/home"


@pytest.fixture
def tmp_path():
    """Shadows pytest's tmp_path: its pytest-of-<user> folder would stay in the temp folder (test_no_tmp_leak.py fails on that)."""
    d = Path(fresh_dir())
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _scrubber_cache_in_tmp(tmp_path, monkeypatch):
    """secret_scrubber.py caches the env-file list under ~/.claude/state; keep that write in tmp_path, never the live folder."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KNOWN_SECRETS_CACHE", str(tmp_path / "known-secrets-envfiles.json"))

NOTE = """REFUSAL 1. Tool: Bash.

== Guard words, verbatim ==
secret-guard: rule G, this would read the mail token's folder.

== Exact command, verbatim ==
cd %(h)s/repos/demo && ls
echo "two lines"

== What it was for ==
Nothing real.
""" % {"h": HOME}

TWO = """== Exact command, verbatim ==
echo one
== Notes ==
x
== Exact command, second ==
echo two
"""


def run(tmp_path, notes, capsys, home=HOME, out=None):
    files = []
    for name, text in notes.items():
        p = tmp_path / "lane-a" / name
        p.parent.mkdir(exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files.append(str(p))
    out = out or str(tmp_path / "stage")
    code = gcc.main(["--out", out, "--home", home] + files)
    return code, capsys.readouterr(), Path(out)


def test_one_case_with_home_substituted(tmp_path, capsys):
    code, cap, out = run(tmp_path, {"refused-1.txt": NOTE}, capsys)
    assert code == 0
    assert cap.out.strip() == "files read: 1, cases written: 1, files with no command block: 0, secret values masked: 1"  # the "secret-guard: ..." words line reads as a key: value field
    [f] = list(out.glob("*.json"))
    case = json.loads(f.read_text())
    assert case["tool_input"]["command"] == 'cd __HOME__/repos/demo && ls\necho "two lines"'
    assert case["expect"] == "unlabelled" and case["guard"] == "secret-guard" and case["id"] == f.stem
    assert HOME not in f.read_text()


def test_prints_counts_only_never_the_command(tmp_path, capsys):
    code, cap, out = run(tmp_path, {"refused-1.txt": NOTE}, capsys)
    assert "echo" not in cap.out and "repos/demo" not in cap.out and "echo" not in cap.err


def test_file_with_no_block_is_counted(tmp_path, capsys):
    code, cap, out = run(tmp_path, {"a.txt": NOTE, "b.txt": "nothing here\n"}, capsys)
    assert cap.out.strip() == "files read: 2, cases written: 1, files with no command block: 1, secret values masked: 1"


def test_two_blocks_make_two_cases(tmp_path, capsys):
    code, cap, out = run(tmp_path, {"two.txt": TWO}, capsys)
    assert "cases written: 2" in cap.out
    cmds = sorted(json.loads(f.read_text())["tool_input"]["command"] for f in out.glob("*.json"))
    assert cmds == ["echo one", "echo two"]


def test_guard_unknown_is_unlabelled(tmp_path, capsys):
    code, cap, out = run(tmp_path, {"c.txt": "== Exact command, verbatim ==\nls\n"}, capsys)
    [f] = list(out.glob("*.json"))
    assert json.loads(f.read_text())["guard"] == "unlabelled"


def test_out_inside_a_git_repo_is_refused(tmp_path, capsys):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    code, cap, out = run(tmp_path, {"a.txt": NOTE}, capsys, out=str(tmp_path / "repo" / "stage"))
    assert code == 2
    assert not out.exists()
    assert "refused" in cap.err


def test_missing_file_is_counted_not_fatal(tmp_path, capsys):
    code = gcc.main(["--out", str(tmp_path / "stage"), "--home", HOME, str(tmp_path / "nope.txt")])
    cap = capsys.readouterr()
    assert code == 0 and cap.out.strip() == "files read: 0, cases written: 0, files with no command block: 1, secret values masked: 0"


def test_existing_case_file_is_not_overwritten(tmp_path, capsys):
    run(tmp_path, {"a.txt": NOTE}, capsys)
    code, cap, out = run(tmp_path, {"a.txt": NOTE}, capsys)
    assert len(list(out.glob("*.json"))) == 2


def test_secret_value_in_command_and_words_is_masked(tmp_path, capsys):
    fake = "ghp_" + "Ab3" * 12  # a made-up value in a GitHub token's shape, built in parts so this file holds no token literal
    note = "== Guard words, verbatim ==\nsecret-guard: %s\n\n== Exact command, verbatim ==\ncurl -H 'Authorization: token %s' x\n" % (fake, fake)
    code, cap, out = run(tmp_path, {"s.txt": note}, capsys)
    assert code == 0
    [f] = list(out.glob("*.json"))
    assert fake not in f.read_text()
    assert "secret values masked: 0" not in cap.out and fake not in cap.out


def test_home_that_is_root_or_one_level_is_refused(tmp_path, capsys):
    for bad in ("/", "/home", "relative/home"):
        code, cap, out = run(tmp_path, {"a.txt": NOTE}, capsys, home=bad)
        assert code == 2 and "refused" in cap.err
        assert not out.exists()

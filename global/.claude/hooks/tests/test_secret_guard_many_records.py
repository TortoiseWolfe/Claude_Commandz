"""test_secret_guard_many_records.py: a search of thousands of session records is not a read of the mail token (slot-starts, 26 Dec).

Use when: you change how rule G of secret-guard reads a file pattern with many matches. It used to give up, and refuse, past 5,000 of them
inside $( ); it now looks at every match within a time budget. The home folder, the records and the token here are all made up.
"""
import importlib.util
import time
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "secret-guard.py"
_spec = importlib.util.spec_from_file_location("secret_guard_under_test_records", HOOK)
sg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sg)

RECORDS = "~/.claude/projects/*/*.jsonl"
SEARCHES = [
    f"x=$(ls {RECORDS})",
    f"F=$(grep -l 'sites-weekly' {RECORDS} 2>/dev/null); echo $F",
    f'echo "$(ls {RECORDS})"',
]


@pytest.fixture(scope="module")
def made_up_home(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    token = home / ".config" / "afa" / "gmail" / "token.json"
    token.parent.mkdir(parents=True)
    token.write_text("{}")
    records = home / ".claude" / "projects" / "one"
    records.mkdir(parents=True)
    for i in range(5200):
        (records / f"{i:05}.jsonl").touch()
    return home


@pytest.fixture
def home(made_up_home, monkeypatch):
    monkeypatch.setenv("HOME", str(made_up_home))
    for cache in ("_GLOB_END", "_WALK_SPENT", "_WALKED"):
        getattr(sg, cache, []).clear()
    return made_up_home


def use(cmd, home):
    return sg.gmail_credential_use(cmd, str(home))


@pytest.mark.parametrize("cmd", SEARCHES)
def test_a_search_of_many_records_passes(cmd, home):
    assert use(cmd, home) is None


@pytest.mark.parametrize("cmd", SEARCHES)
def test_one_link_to_the_token_among_them_is_still_refused(cmd, home):
    link = home / ".claude" / "projects" / "one" / "zzz.jsonl"
    link.symlink_to(home / ".config" / "afa" / "gmail" / "token.json")
    try:
        assert use(cmd, home) == "folder"
    finally:
        link.unlink()


def test_a_linked_folder_among_them_is_still_refused(home):
    link = home / ".claude" / "projects" / "two"
    link.symlink_to(home / ".config" / "afa" / "gmail")
    (home / ".config" / "afa" / "gmail" / "x.jsonl").touch()
    try:
        assert use(SEARCHES[0], home) == "folder"
    finally:
        link.unlink()
        (home / ".config" / "afa" / "gmail" / "x.jsonl").unlink()


@pytest.mark.parametrize("cmd", [
    "x=$(cat ~/.config/afa/gmail/token.json)",
    "x=$(cat ~/.config/*/gmail/token.json)",
    f"x=$(ls {RECORDS} ~/.config/afa/gmail/*)",
])
def test_reading_the_token_is_still_refused(cmd, home):
    assert use(cmd, home) == "folder"


@pytest.mark.parametrize("name,value", [("WALK_BUDGET", -1.0), ("GLOB_MATCH_MAX", 100)])
def test_what_cannot_be_checked_in_full_is_still_refused(name, value, home, monkeypatch):
    monkeypatch.setattr(sg, name, value, raising=False)
    assert use(SEARCHES[0], home) == "folder"


def test_a_walk_that_ends_past_its_budget_is_refused(home, monkeypatch):
    def slow_and_empty(pattern):  # a tree that takes long to walk and matches nothing
        time.sleep(0.2)
        yield from ()

    monkeypatch.setattr(sg, "bash_glob", slow_and_empty)
    monkeypatch.setattr(sg, "WALK_BUDGET", 0.05)
    assert use(SEARCHES[0], home) == "folder"


def test_a_walk_that_finds_nothing_is_stopped_at_its_budget(home, monkeypatch):
    def long_and_empty(pattern):  # security review of 8e387b5e: nothing to check the time on until it ends
        for _ in range(60):
            time.sleep(0.05)
        yield from ()

    monkeypatch.setattr(sg, "bash_glob", long_and_empty)
    monkeypatch.setattr(sg, "WALK_BUDGET", 0.2)
    began = time.monotonic()
    assert use(SEARCHES[0], home) == "folder"
    assert time.monotonic() - began < 1.5


def test_the_full_walk_takes_no_time_from_the_optional_walks(home):
    sg._GLOB_END[:] = [100.0]
    assert use(SEARCHES[0], home) is None
    assert sg._GLOB_END[0] > 100.0
    sg._GLOB_END.clear()


def test_a_made_up_password_beside_the_search_is_still_refused(home):
    password = "Vq7r" + "Tm2x" + "Lp9s" + "Kd4w"
    assert sg.find_secret(f"{SEARCHES[0]}; DB_PASSWORD={password}") is not None

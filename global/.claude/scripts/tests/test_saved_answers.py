"""saved_answers.py against a temporary HOME holding made-up answers: what it finds, what it never opens, what it records."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

CLAUDE = Path(__file__).resolve().parents[2]
SCRIPT = CLAUDE / "scripts" / "saved_answers.py"
ASK = "What did Robin say about keeping a small link to the three minute teaser on the front page: keep it or drop it?"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def prompt(display, stamp="2026-01-04T12:00:00", session="s1"):
    import datetime
    ms = int(datetime.datetime.fromisoformat(stamp).timestamp() * 1000)
    return json.dumps({"display": display, "timestamp": ms, "sessionId": session, "project": "/p",
                       "pastedContents": {"1": {"content": "zebra teaser 3-minute pasted secretly"}}}) + "\n"


def run(home, *args, **env):
    full = dict(os.environ, HOME=str(home), CLAUDE_CODE_SESSION_ID="s1", **env)
    for name in ("SAVED_ANSWERS_CONFIG", "QUESTION_SEARCH_STATE", "NO_AI_PATHS_FILE"):
        if name not in env:
            full.pop(name, None)
    return subprocess.run([sys.executable, str(SCRIPT), *args], env=full, capture_output=True, text=True, timeout=60)


def found(home, question=ASK, **env):
    got = run(home, question, "--json", **env)
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout)


def texts(result):
    return " | ".join(m["text"] for m in result["matches"])


def comment(n, body, login="owner-login", association="OWNER"):
    row = {"id": n, "html_url": "https://example.invalid/%d" % n, "created_at": "2026-01-08T00:00:00Z",
           "updated_at": "2026-01-08T00:00:00Z", "body": body}
    if login:
        row.update(login=login, association=association)
    return json.dumps(row) + "\n"


@pytest.fixture
def folder():
    """Removed after the test. pytest's own tmp_path stays in the temp folder, which test_no_tmp_leak.py refuses."""
    with tempfile.TemporaryDirectory(prefix="cc-test-") as d:
        yield Path(d)


@pytest.fixture
def home(folder):
    lanes = folder / ".claude/state/lanes"
    put(lanes / "jonathan-goal-2026-01-05-answers-2.md", "# saved\n\n- Take down the 3-minute teaser and make the 5-day pass obvious.\n")
    put(lanes / "jonathan-goal-2026-01-02-answers-1.md", "The three minute teaser can stay until spring.\n")
    put(folder / ".claude/history.jsonl", prompt("the 3 min teaser comes off the front page"))
    return folder


def test_finds_every_wording_with_file_line_and_date_newest_first(home):
    got = found(home)["matches"]
    assert [m["date"] for m in got] == ["2026-01-05", "2026-01-04", "2026-01-02"]
    assert got[0]["file"] == "~/.claude/state/lanes/jonathan-goal-2026-01-05-answers-2.md"
    assert got[0]["line"] == 3
    assert "Take down" in got[0]["text"]


def test_an_unanswered_question_finds_nothing(home):
    assert found(home, "Which colour should the invoice header be?")["matches"] == []


def test_the_config_can_name_another_wording(home):
    put(home / ".claude/state/lanes/jonathan-goal-2026-01-06-answers-3.md", "Remove that sneak peek, people skip it.\n")
    assert "sneak peek" not in texts(found(home, "Should the teaser clip be removed?"))
    put(home / "repos/hub/rules/question-search.json", json.dumps({"synonyms": {"teaser clip": "sneak peek"}}))
    assert "sneak peek" in texts(found(home, "Should the teaser clip be removed?"))


def test_question_lines_pasted_text_and_hub_typed_lines_are_not_answers(folder):
    put(folder / ".claude/state/lanes/a/handoff.md", "Question: keep the 3-minute teaser link on the front page?\n")
    put(folder / ".claude/history.jsonl",
        prompt("Hub: ask about the 3-minute teaser link on the front page") + prompt("[Pasted text #1 +3 lines]"))
    assert found(folder)["matches"] == []


def test_transcripts_off_the_allow_list_are_never_opened_and_are_named(home):
    line = "Robin: keep a link to the 3-minute teaser on the front page.\n"
    put(home / "meetings/open-client/2026-01-01/transcript-clean.md", line)
    put(home / "meetings/members-only/2026-01-01/transcript-clean.md", line.replace("Robin", "Sasha"))
    put(home / "repos/hub/rules/question-search.json", json.dumps({"transcripts_allow": ["open-client"]}))
    got = found(home)
    assert "Robin: keep" in texts(got)
    assert "Sasha" not in json.dumps(got)
    assert any("members-only" in n and "never opened" in n for n in got["not_searched"])


def test_with_no_config_no_transcript_is_opened(home):
    put(home / "meetings/open-client/2026-01-01/transcript.md", "Robin: keep the 3-minute teaser link.\n")
    got = found(home)
    assert "Robin:" not in texts(got)
    assert any("open-client" in n for n in got["not_searched"])


def test_a_file_on_the_no_ai_list_is_never_opened(home):
    wall = home / ".claude/no-ai-wall"
    wall.mkdir(parents=True)
    shutil.copy(CLAUDE / "no-ai-wall/no_ai_wall.py", wall / "no_ai_wall.py")
    walled = home / ".claude/state/lanes/jonathan-goal-2026-01-07-private.md"
    put(walled, "The walled 3-minute teaser line about the front page link.\n")
    put(home / ".config/afa/no-ai-paths.txt", str(walled) + "\n")
    got = found(home)
    assert "walled" not in texts(got)
    assert any("no-AI list" in n for n in got["not_searched"])
    assert "Take down" in texts(got)


def test_board_comments_and_the_graph_are_searched(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))
    put(home / ".claude/state/question-search/board.jsonl",
        comment(1, "Robin agreed the 3-minute teaser link goes."))
    put(home / "repos/graphify-out/graph.json",
        json.dumps({"nodes": [{"label": "3-minute teaser link", "description": "removed from the front page", "source_file": "x.md"}]}))
    kinds = {m["kind"] for m in found(home)["matches"]}
    assert {"board", "graph"} <= kinds


def test_secrets_are_masked(home):
    token = "ghp_" + "a1B2c3D4e5" * 4
    put(home / ".claude/state/lanes/jonathan-goal-2026-01-09-answers-4.md", "3-minute teaser link front page token %s\n" % token)
    got = run(home, ASK)
    assert "3-minute teaser link front page token" in got.stdout
    assert token not in got.stdout


def test_a_search_is_recorded_unless_told_not_to(home):
    ledger = home / ".claude/state/question-search/asked.jsonl"
    run(home, ASK, "--no-record")
    assert not ledger.exists()
    run(home, ASK)
    row = json.loads(ledger.read_text().splitlines()[-1])
    assert (row["event"], row["session"]) == ("searched", "s1")
    assert "teaser" in row["tokens"]


def test_a_broken_search_says_so_and_exits_1(home):
    put(home / "repos/hub/rules/question-search.json", "{not json")
    got = run(home, ASK)
    assert got.returncode == 1
    assert "FAILED" in got.stderr


def test_only_the_owner_and_listed_authors_count_on_the_board(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board", "board_authors": ["helper-bot"]}))
    put(home / ".claude/state/question-search/board.jsonl",
        comment(1, "Owner copy: the 3-minute teaser link goes.")
        + comment(2, "Listed copy: the 3-minute teaser link stays.", "helper-bot", "COLLABORATOR")
        + comment(3, "Stranger copy: keep the 3-minute teaser link.", "passer-by", "NONE"))
    got = found(home, PATH="/nonexistent")
    assert "Owner copy" in texts(got) and "Listed copy" in texts(got)
    assert "Stranger copy" not in json.dumps(got)
    shown = run(home, ASK, PATH="/nonexistent").stdout
    assert "board comment by helper-bot, quoted" in shown
    assert "their words) " + "https://example.invalid" not in shown


def test_a_cached_comment_with_no_author_is_dropped_and_fetched_again(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))
    put(home / ".claude/state/question-search/board.jsonl", comment(1, "Old copy: keep the 3-minute teaser link.", login=None))
    assert "Old copy" not in texts(found(home, PATH="/nonexistent"))
    asked = home / "gh-args"
    fresh = comment(1, "New copy: the 3-minute teaser link goes.").strip()
    put(home / "bin/gh", "#!%s\nimport sys\nopen(%r, 'w').write(' '.join(sys.argv[1:]))\nprint(%r)\n" % (sys.executable, str(asked), fresh))
    (home / "bin/gh").chmod(0o755)
    assert "New copy" in texts(found(home, PATH=str(home / "bin")))
    args = asked.read_text()
    assert ".user.login" in args and "author_association" in args and "since=" not in args


def wall_with(home, listed):
    wall = home / ".claude/no-ai-wall"
    wall.mkdir(parents=True)
    shutil.copy(CLAUDE / "no-ai-wall/no_ai_wall.py", wall / "no_ai_wall.py")
    put(home / ".config/afa/no-ai-paths.txt", str(listed) + "\n")


def test_with_a_no_ai_list_a_graph_entry_is_shown_only_when_its_real_file_is_off_the_list(home):
    put(home / "repos/private/notes.md", "x\n")
    put(home / "repos/open/notes.md", "x\n")
    put(home / "repos/open/senders.tsv", "x\n")
    wall_with(home, home / "repos/private")
    put(home / "repos/hub/rules/question-search.json", json.dumps({"graph_roots": {"repos": "~/repos"}}))
    nodes = [("Walled", "repos/private/notes.md"), ("Open", "repos/open/notes.md"), ("Gone", "repos/open/gone.md"),
             ("Unmapped", "elsewhere/notes.md"), ("Sourceless", ""), ("Climbing", "repos/open/../private/notes.md"),
             ("Table", "repos/open/senders.tsv.txt")]
    put(home / "repos/graphify-out/graph.json", json.dumps(
        {"nodes": [{"label": "%s 3-minute teaser link on the front page" % name, "source_file": src} for name, src in nodes]}))
    got = found(home)
    seen = {m["text"].split()[0] for m in got["matches"] if m["kind"] == "graph"}
    assert seen <= {"Open", "Table"} and seen
    assert not any(w in json.dumps(got) for w in ("Walled", "Gone", "Unmapped", "Sourceless", "Climbing"))
    assert any(n.startswith("5 graph entries") for n in got["not_searched"])


def test_text_quoted_inside_an_owner_comment_is_not_an_answer(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))
    put(home / ".claude/state/question-search/board.jsonl",
        comment(1, "> Quoted copy: keep the 3-minute teaser link.\nLazy copy: keep the 3-minute teaser link too.\n\n"
                   "  > Indented copy: keep the 3-minute teaser link.\n\nOwn copy: the 3-minute teaser link goes."))
    got = found(home, PATH="/nonexistent")
    assert "Own copy" in texts(got)
    assert not any(w in json.dumps(got) for w in ("Quoted copy", "Lazy copy", "Indented copy"))


@pytest.mark.parametrize("listed", ["senders.tsv", "senders.tsv.txt"])
def test_a_table_entry_is_hidden_when_either_of_its_two_names_is_listed(home, listed):
    put(home / "repos/open/senders.tsv", "x\n")
    put(home / "repos/open/senders.tsv.txt", "x\n")
    wall_with(home, home / "repos/open" / listed)
    put(home / "repos/hub/rules/question-search.json", json.dumps({"graph_roots": {"repos": "~/repos"}}))
    put(home / "repos/graphify-out/graph.json", json.dumps(
        {"nodes": [{"label": "Table 3-minute teaser link on the front page", "source_file": "repos/open/senders.tsv.txt"}]}))
    got = found(home)
    assert "Table" not in texts(got)
    assert any(n.startswith("1 graph entries") for n in got["not_searched"])


@pytest.mark.parametrize("gap", ["\f\f", "\v\v", "\x1c\x1c", "\x85\x85", "\u2028\u2028", "\n\u00a0\n"])
def test_an_odd_character_does_not_end_a_quote(home, gap):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))
    put(home / ".claude/state/question-search/board.jsonl",
        comment(1, "> first%sSpoof copy: keep the 3-minute teaser link.\r\n\r\nOwn copy: the 3-minute teaser link goes." % gap))
    got = found(home, PATH="/nonexistent")
    assert "Own copy" in texts(got)
    assert "Spoof copy" not in json.dumps(got)

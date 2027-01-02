"""question-search-guard.py on a temporary HOME with made-up answers: an answered question is stopped, a new one passes, a repeat is stopped."""
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "question-search-guard.py"
ASKED = "Question: what did Robin say about keeping a small link to the three minute teaser on the front page: keep it or drop it?"
NEW = "Question: which colour should the invoice header be?"
ANSWER = "jonathan-goal-2026-01-05-answers-2.md"


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def folder():
    """Removed after the test. pytest's own tmp_path stays in the temp folder, which test_no_tmp_leak.py refuses."""
    with tempfile.TemporaryDirectory(prefix="cc-test-") as d:
        yield Path(d)


@pytest.fixture
def home(folder):
    """Every source the search expects is there, so a search of this HOME is complete."""
    put(folder / ".claude/state/lanes" / ANSWER, "- Take down the 3-minute teaser and make the 5-day pass obvious.\n")
    put(folder / ".claude/history.jsonl", "")
    put(folder / "repos/graphify-out/graph.json", json.dumps({"nodes": []}))
    return folder


def hook(home, payload, **env):
    full = dict(os.environ, HOME=str(home))
    for name in ("AFA_LANE", "AFA_LANE_UNATTENDED", "QUESTION_SEARCH_GUARD", "SAVED_ANSWERS_CONFIG", "QUESTION_SEARCH_STATE",
                 "GUARD_REFUSALS_LOG"):
        full.pop(name, None)
    full.update(env)
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), env=full, capture_output=True, text=True, timeout=60)


def stopped(home, text, session="hub", retry=False, **env):
    """-> what the hook printed when the session finished with this reply, as a dict."""
    log = home / "transcript.jsonl"
    put(log, json.dumps({"type": "user", "message": {"content": "wake"}}) + "\n"
        + json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
    got = hook(home, {"hook_event_name": "Stop", "transcript_path": str(log), "session_id": session, "stop_hook_active": retry}, **env)
    assert got.returncode == 0, got.stderr
    return json.loads(got.stdout) if got.stdout.strip() else {}


def reply(home, text, session="hub", retry=False, **env):
    """-> the reason the reply was sent back, or None."""
    return stopped(home, text, session, retry, **env).get("reason")


def write(home, text, lane="a-lane", session="lane"):
    path = home / ".claude/state/lanes" / lane / "report.md"
    return path, hook(home, {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": session,
                             "tool_input": {"file_path": str(path), "content": text}})


def typed(home, session="hub", text="keep going"):
    later = int((datetime.datetime.now().timestamp() + 5) * 1000)
    put(home / ".claude/history.jsonl", json.dumps({"display": text, "timestamp": later, "sessionId": session, "project": "/p"}) + "\n")


def test_an_answered_question_on_a_report_line_is_sent_back_with_the_answer_then_passes(home):
    text = "QUESTION 8:43 AM | " + ASKED + "\n"
    _path, first = write(home, text)
    assert first.returncode == 2
    assert ANSWER in first.stderr and "Take down the 3-minute teaser" in first.stderr
    _path, again = write(home, text)
    assert again.returncode == 0, again.stderr


def test_the_relay_to_the_owner_is_stopped_although_the_lane_searched(home):
    write(home, ASKED + "\n")
    write(home, ASKED + "\n")
    reason = reply(home, "Lane news.\n\n" + ASKED)
    assert reason and ANSWER in reason


def test_a_question_with_no_saved_answer_passes(home):
    _path, got = write(home, NEW + "\n")
    assert got.returncode == 0 and not got.stdout.strip(), got.stderr + got.stdout
    assert stopped(home, NEW) == {}


def cannot_read_an_answer_file(home):
    (home / ".claude/state/lanes/jonathan-goal-2026-01-06-answers-3.md").mkdir()  # a folder, so opening it fails


def cannot_read_the_history(home):
    (home / ".claude/history.jsonl").unlink()


def cannot_check_the_no_ai_list(home):
    wall = home / ".claude/no-ai-wall"
    wall.mkdir(parents=True)
    source = HOOK.parents[1] / "no-ai-wall/no_ai_wall.py"
    put(wall / "no_ai_wall.py", source.read_text(encoding="utf-8"))
    (home / ".config/afa/no-ai-paths.txt").mkdir(parents=True)


def cannot_read_the_board(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))


@pytest.mark.parametrize("broken, named", [
    (cannot_read_an_answer_file, "answers-3.md (cannot be read)"),
    (cannot_read_the_history, "history.jsonl is not there"),
    (cannot_check_the_no_ai_list, "cannot be checked"),
    (cannot_read_the_board, "board comments (gh failed)"),
])
def test_a_search_that_missed_a_source_lets_the_question_through_and_says_so(home, broken, named):
    broken(home)
    # the lane's report first, then the reply: the other way round is a repeat, which is sent back
    _path, written = write(home, "QUESTION 8:00 AM | " + NEW + "\n", lane="other")
    assert written.returncode == 0, written.stderr
    assert "NOT CHECKED" in written.stdout
    said = stopped(home, NEW, PATH="/nonexistent")
    assert "decision" not in said
    assert "NOT CHECKED" in said["systemMessage"] and named in said["systemMessage"]


def test_an_incomplete_search_is_done_again_and_sends_back_what_it_then_finds(home):
    put(home / "repos/hub/rules/question-search.json", json.dumps({"board_repo": "example/board"}))
    _path, first = write(home, ASKED + " \n", session="s9")
    assert first.returncode == 2 and "SEARCH INCOMPLETE" in first.stderr  # a match and a failed source: sent back, naming both
    assert ANSWER in first.stderr
    _path, again = write(home, ASKED + " \n", session="s9")
    assert again.returncode == 0, again.stderr  # no loop: what it showed counts as searched


def test_a_source_left_out_on_purpose_adds_no_note(home):
    put(home / "meetings/members-only/2026-01-01/transcript.md", "Sasha: the invoice header colour.\n")
    assert stopped(home, NEW) == {}


def test_a_one_word_question_says_it_was_not_searched_every_time(home):
    for _ in range(2):
        said = stopped(home, "Question: do we still want the teaser?")
        assert "decision" not in said
        assert "NOT CHECKED" in said["systemMessage"] and "too few words" in said["systemMessage"]


def test_a_search_for_other_words_does_not_cover_a_new_question(home):
    put(home / ".claude/state/lanes" / ANSWER, "- The teaser price on the page stays as it is.\n")
    script = HOOK.parents[1] / "scripts/saved_answers.py"
    subprocess.run([sys.executable, str(script), "teaser price front page link"], check=True, capture_output=True, timeout=60,
                   env=dict(os.environ, HOME=str(home), CLAUDE_CODE_SESSION_ID="hub"))
    reason = reply(home, "Question: should the teaser price page change?")
    assert reason and ANSWER in reason


def test_the_same_question_is_not_asked_twice_until_something_is_typed(home):
    assert reply(home, NEW) is None
    reason = reply(home, "Still waiting.\n\n" + NEW)
    assert reason and "Already asked" in reason
    typed(home)
    assert reply(home, NEW) is None


def test_typing_in_another_session_is_not_a_reply(home):
    assert reply(home, NEW) is None
    typed(home, session="somewhere-else")
    assert reply(home, NEW)


def test_a_retry_is_never_blocked(home):
    assert reply(home, ASKED)
    assert reply(home, ASKED, retry=True) is None
    assert "Already asked" in reply(home, ASKED)


@pytest.mark.parametrize("text", [
    "## Needs Jonathan\n- Keep a small link to the three minute teaser on the front page?\n",
    "**Needs Jonathan:** keep the three minute teaser link on the front page?\n",
    "## Needs Jonathan\n\n1. Keep the 3-minute teaser link on the front page?\n",
    "**Question:** keep the 3-minute teaser link on the front page?\n",
])
def test_every_form_of_an_ask_is_read(home, text):
    reason = reply(home, text)
    assert reason and ANSWER in reason


@pytest.mark.parametrize("text", [
    "## Needs Jonathan\nnone\n",
    "Needs Jonathan: nothing.\n",
    "I stopped repeating the Question: about the 3-minute teaser link on the front page.\n",
    "```\nQuestion: keep the 3-minute teaser link on the front page?\n```\n",
    "## Done\n- took the 3-minute teaser link off the front page\n",
])
def test_text_that_asks_nothing_passes(home, text):
    assert reply(home, text) is None


def test_only_new_items_in_a_report_are_checked(home):
    old = "DONE | x\n\n## Needs Jonathan\n- keep the 3-minute teaser link on the front page?\n"
    put(home / ".claude/state/lanes/a-lane/report.md", old)
    path = home / ".claude/state/lanes/a-lane/report.md"
    got = hook(home, {"hook_event_name": "PreToolUse", "tool_name": "Edit", "session_id": "lane",
                      "tool_input": {"file_path": str(path), "old_string": "DONE | x", "new_string": "DONE | y"}})
    assert got.returncode == 0, got.stderr


def test_the_report_line_command_is_checked(home):
    path = home / ".claude/state/lanes/a-lane/report.md"
    command = 'python3 ~/.claude/scripts/report_line.py set %s --state QUESTION --text "keep the 3-minute teaser link?"' % path
    got = hook(home, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "lane", "tool_input": {"command": command}})
    assert got.returncode == 2
    assert ANSWER in got.stderr


def test_other_files_and_lane_replies_are_left_alone(home):
    got = hook(home, {"hook_event_name": "PreToolUse", "tool_name": "Write", "session_id": "lane",
                      "tool_input": {"file_path": str(home / "notes.md"), "content": ASKED}})
    assert got.returncode == 0
    assert reply(home, ASKED, AFA_LANE="1") is None
    assert reply(home, ASKED, QUESTION_SEARCH_GUARD="off") is None


def test_a_broken_search_lets_the_reply_through_and_says_so(home):
    put(home / "repos/hub/rules/question-search.json", "{not json")
    log = home / "transcript.jsonl"
    put(log, json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": ASKED}]}}) + "\n")
    got = hook(home, {"hook_event_name": "Stop", "transcript_path": str(log), "session_id": "hub"})
    assert got.returncode == 0
    said = json.loads(got.stdout)
    assert "NOT CHECKED" in said["systemMessage"] and "decision" not in said
    _path, written = write(home, ASKED + "\n")
    assert written.returncode == 0

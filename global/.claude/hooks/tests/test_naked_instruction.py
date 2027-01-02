"""Tests for naked-instruction.py (and the naked-instruction.sh Stop wrapper): a dashboard instruction with no link is flagged, and
(18 Dec 2026) so is a web address that is not a bold markdown link. Code blocks, indented lines and inline code are exempt."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
PY = HOOKS / "naked-instruction.py"
SH = HOOKS / "naked-instruction.sh"
URL = "https://example.org/billing"
TAG = "[not a bold link]"


def scan(text):
    result = subprocess.run([sys.executable, str(PY)], input=text, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return [ln for ln in result.stdout.split("\n") if ln]


# ---- the second check: a bare web address ----

def test_a_reply_with_a_bare_url_is_flagged():
    hits = scan(f"The new page is at {URL} and it is live.")
    assert len(hits) == 1
    assert hits[0].startswith(TAG)
    assert URL in hits[0]


def test_the_same_url_as_a_bold_markdown_link_passes():
    assert scan(f"The new page is **[the billing page, live now]({URL})** and it is live.") == []


def test_a_url_inside_a_fenced_code_block_passes():
    assert scan(f"Run this and read the answer:\n\n```\ncurl {URL}\n```\n\nThat is all.") == []
    assert scan(f"Copy this one:\n```bash\n{URL}\n```") == []  # the one-line block that goes on the clipboard


def test_a_url_in_an_indented_line_or_inline_code_passes():
    assert scan(f"The address is on the line below.\n    {URL}\nDone.") == []
    assert scan(f"The address is `{URL}` in the config.") == []


def test_a_markdown_link_that_is_not_bold_is_flagged():
    hits = scan(f"Open [the billing page]({URL}) and check the balance.")
    assert len(hits) == 1 and hits[0].startswith(TAG)


def test_a_link_inside_a_longer_bold_phrase_or_with_bold_text_passes():
    assert scan(f"**The fix for the login bug, see [PR 12]({URL})** is merged.") == []
    assert scan(f"Open [**the billing page**]({URL}) now.") == []


def test_a_bare_url_next_to_a_good_link_is_still_flagged():
    hits = scan(f"**[Billing]({URL})** and also {URL}/other for the rest.")
    assert len(hits) == 1 and hits[0].startswith(TAG)


def test_an_angle_bracket_autolink_is_flagged():
    assert len(scan(f"See <{URL}> for the page.")) == 1


def test_a_fence_that_closes_puts_later_lines_back_in_scope():
    hits = scan(f"```\nx\n```\nAfter the block: {URL}")
    assert len(hits) == 1 and hits[0].startswith(TAG)


def test_a_reply_with_no_url_is_quiet():
    assert scan("The campaign served 3,400 impressions in its first hour and then stopped.") == []


# ---- the first check, unchanged ----

@pytest.mark.parametrize("text", [
    "Go to the Cloudflare dashboard and turn off the AI crawler block.",
    "Settings -> General -> API Keys, then click Create New Key.",
    "Ads Manager -> Ads tab -> hover the ad's Status. If it says Not serving, hover to view the reason.",
    "Create a GA4 property in the Google Analytics console, then send me the id.",
])
def test_a_dashboard_instruction_with_no_link_is_flagged(text):
    hits = scan(text)
    assert len(hits) == 1 and not hits[0].startswith(TAG)


def test_a_dashboard_instruction_with_a_bold_link_is_quiet():
    assert scan(f"Open **[the billing page]({URL})** and check the credit balance.") == []


def test_narration_about_a_dashboard_is_quiet():
    assert scan("I verified in the Ads Manager dashboard that the account reads approved.") == []


# ---- the Stop wrapper ----

@pytest.fixture
def fake_home(tmp_path):
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(PY, hooks / "naked-instruction.py")
    shutil.copy(HOOKS / "clip-auto.py", hooks / "clip-auto.py")  # the hub test it reuses
    return tmp_path


def run_sh(home, *args, stdin=""):
    env = {k: v for k, v in os.environ.items() if k != "NAKED_INSTRUCTION"}
    env["HOME"] = str(home)
    return subprocess.run(["bash", str(SH), *args], input=stdin, env=env, capture_output=True, text=True, timeout=60)


def test_the_shell_self_test_passes(fake_home):
    result = run_sh(fake_home, "self-test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ALL PASS" in result.stdout


def test_stop_mode_hands_a_bare_url_back_as_context(fake_home, tmp_path):
    transcript = tmp_path / "t.jsonl"
    row = {"type": "assistant", "message": {"content": [{"type": "text", "text": f"Look at {URL} for the page."}]}}
    transcript.write_text(json.dumps(row) + "\n", encoding="utf-8")
    result = run_sh(fake_home, stdin=json.dumps({"transcript_path": str(transcript)}))
    assert result.returncode == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "Stop"
    assert TAG in out["additionalContext"] and URL in out["additionalContext"]


def test_stop_mode_is_silent_for_a_bold_link_and_for_a_second_pass(fake_home, tmp_path):
    transcript = tmp_path / "t.jsonl"
    good = {"type": "assistant", "message": {"content": [{"type": "text", "text": f"Look at **[the page]({URL})** now."}]}}
    transcript.write_text(json.dumps(good) + "\n", encoding="utf-8")
    assert run_sh(fake_home, stdin=json.dumps({"transcript_path": str(transcript)})).stdout == ""
    bad = {"type": "assistant", "message": {"content": [{"type": "text", "text": f"Look at {URL} now."}]}}
    transcript.write_text(json.dumps(bad) + "\n", encoding="utf-8")
    assert run_sh(fake_home, stdin=json.dumps({"transcript_path": str(transcript), "stop_hook_active": True})).stdout == ""


# ---- the hub's message while something waits on him (1 Jan 2027). All names, numbers and items are made up. ----

FAILING = ("garden-fix is stuck again, so it's waiting on you.\n\nThe seed order did not go through.\n\n"
           "You don't need to do anything right now.")
ASK = "Question: should I send the seed order again?"

ORDINARY = [  # (what waits, message)
    (1, f"The shed inventory is finished and saved.\n\n{ASK}"),
    (1, "I checked the three beds and the watering timer works.\n\n1 question is waiting, no rush: should I send the seed order again?"),
    (1, "The catalogue pages are built. Nothing needed a second pass.\n\n**Question:** which colour goes on the sign?"),
    (2, "Both drafts are ready.\n\n2 questions are waiting for you, by Friday: the sign colour and the seed order."),
    (1, f"You wrote \"nothing needed from me\" only fits an empty list, and I saved that.\n\n{ASK}"),
    (1, f"The build passed, 40 of 40.\n\n```\nnothing to do, working tree clean\n```\n\n{ASK}"),
    (0, "The tool shed page is live. Nothing is needed from you."),
    (0, "I am starting the compost count now and will report when it ends."),
    (0, "Done. The fence measurements are in the notes, and you don't have to do anything."),
    (0, "I fixed 3 things in the planting calendar.\n\nAll checks pass."),
]


class Office:
    def __init__(self):
        self.count, self.windows, self.requests = 1, [], []


@pytest.fixture
def office():
    state = Office()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.requests.append(self.path)
            if self.path == "/api/atwork":
                body = {"lanes": [], "windows": state.windows}
            else:
                needs = [{"lane": "garden-fix", "say": "Send the seed order again?", "links": [{"label": "pull request 41"}]}]
                body = {"board": {"stand": {"needs": state.count}, "needs": needs if state.count else [],
                                  "lanes": [{"name": "garden-fix"}, {"name": "shed-count"}]}}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()


@pytest.fixture
def hub(fake_home, office):
    def run(text, url=None, folder=None, env=None, **payload):
        project = fake_home / ".claude" / "projects" / (folder or re.sub(r"[^A-Za-z0-9]", "-", str(fake_home / "repos")))
        project.mkdir(parents=True, exist_ok=True)
        transcript = project / "t.jsonl"
        row = {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}
        transcript.write_text(json.dumps(row) + "\n", encoding="utf-8")
        clean = {k: v for k, v in os.environ.items() if k not in ("NAKED_INSTRUCTION", "AFA_LANE", "AFA_LANE_UNATTENDED")}
        clean.update({"HOME": str(fake_home), "NAKED_OFFICE_URL": url or office.url, **(env or {})})
        result = subprocess.run(["bash", str(SH)], input=json.dumps({"transcript_path": str(transcript), **payload}),
                                env=clean, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout) if result.stdout else {}

    return run


def board_list(home, needs):
    web = home / ".claude" / "state" / "lane-board" / "web"
    web.mkdir(parents=True)
    (web / "model.json").write_text(json.dumps({"needs": needs}), encoding="utf-8")


DEAD = "http://127.0.0.1:9"


def test_the_failing_message_is_sent_back(hub):
    out = hub(FAILING)
    assert out["decision"] == "block"
    assert "nothing is needed" in out["reason"] and "does not end with a question" in out["reason"]
    assert "Send the seed order again?" in out["reason"]


@pytest.mark.parametrize("count,text", ORDINARY)
def test_an_ordinary_hub_message_is_not_caught(hub, office, count, text):
    office.count = count
    assert "decision" not in hub(text)


@pytest.mark.parametrize("claim", [
    "Nothing needed from me.", "There is nothing for you to do.", "No action is required.", "Nothing is waiting on you.",
    "You don\u2019t have to do anything.", "I don't need anything from you.", "Nothing on your end.",
])
def test_any_plain_wording_of_nothing_needed(hub, claim):
    assert "nothing is needed" in hub(f"{claim}\n\n{ASK}")["reason"]


@pytest.mark.parametrize("ending", [
    "I will carry on.", "1 question is waiting: the seed order.", "1 question is waiting, no rush.",
])
def test_a_message_that_does_not_end_with_the_question_is_sent_back(hub, ending):
    assert "does not end with a question" in hub(f"The beds are done.\n\n{ending}")["reason"]


def test_a_count_or_an_item_the_office_does_not_have_is_sent_back(hub, office):
    assert "counts 3" in hub("3 questions are waiting, no rush: the seed order.")["reason"]
    assert "pull request 99" in hub("Question: may I merge the map change, pull request 99?")["reason"]
    assert "shed-count" in hub("Question: may shed-count start over?")["reason"]
    assert "decision" not in hub("Question: may I merge the seed order fix, pull request 41?")
    office.count = 0
    assert "counts 1" in hub("1 question is waiting, no rush: the seed order.")["reason"]


def test_a_session_waiting_for_his_ok_in_a_window_counts(hub, office):
    office.count = 0
    office.windows = [{"name": "shed-count", "since": 0}]
    assert "decision" in hub("Nothing is needed from you.")
    assert "decision" not in hub("1 thing is waiting on you, today: the OK in the shed counting window.")
    office.windows = [{"name": "shed-count", "since": 10**15}]  # not yet ten seconds
    assert "decision" not in hub("Nothing is needed from you.")


def test_a_bare_lane_name_or_number_only_warns(hub):
    out = hub(f"garden-fix is stuck and PR 41 failed.\n\n{ASK}")
    assert "decision" not in out and "garden-fix" in out["systemMessage"] and "PR 41" in out["systemMessage"]
    assert hub(f"The seed order job (garden-fix) is stuck.\n\n{ASK}") == {}


def test_it_is_sent_back_once_only(hub, office):
    assert hub(FAILING, stop_hook_active=True) == {}
    assert office.requests == []


def test_lanes_are_not_touched(hub, office):
    assert hub(FAILING, env={"AFA_LANE": "1"}) == {}
    assert hub(FAILING, env={"AFA_LANE_UNATTENDED": "1"}) == {}
    assert hub(FAILING, folder="-some-worktree") == {}
    assert office.requests == []


def test_nothing_readable_lets_the_message_through_with_a_warning(hub, fake_home):
    out = hub(FAILING, url=DEAD)
    assert "decision" not in out and "was not checked" in out["systemMessage"]
    web = fake_home / ".claude" / "state" / "lane-board" / "web"
    web.mkdir(parents=True)
    (web / "model.json").write_text("{not json", encoding="utf-8")
    out = hub(FAILING, url=DEAD)
    assert "decision" not in out and "was not checked" in out["systemMessage"]


def test_a_missing_hub_test_lets_the_message_through_with_a_warning(hub, fake_home):
    (fake_home / ".claude" / "hooks" / "clip-auto.py").unlink()
    out = hub(FAILING)
    assert "decision" not in out and "let through" in out["systemMessage"]


def test_with_the_office_down_the_lane_boards_list_is_used(hub, fake_home):
    board_list(fake_home, [{"n": 1, "lane": "garden-fix", "text": "Send the seed order again?"}])
    out = hub(FAILING, url=DEAD)
    assert out["decision"] == "block" and "lane board's own list" in out["systemMessage"]


def test_a_link_problem_travels_with_the_send_back(hub):
    assert URL in hub(f"Nothing is needed from you. See {URL}")["reason"]

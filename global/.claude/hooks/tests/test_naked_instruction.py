"""Tests for naked-instruction.py (and the naked-instruction.sh Stop wrapper): a dashboard instruction with no link is flagged, and
(18 Dec 2026) so is a web address that is not a bold markdown link. Code blocks, indented lines and inline code are exempt."""
import json
import os
import shutil
import subprocess
import sys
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

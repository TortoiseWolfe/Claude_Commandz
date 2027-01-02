#!/usr/bin/env python3
"""Tests for the lane filler dispatcher (start-now command)."""

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add the scripts directory to the path
SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import pytest

import lane_board_intake as intake
import tmpdirs
import trusted_issue
from test_lane_filler_starts import FakeGitHub


@pytest.fixture(autouse=True)
def _filler_log_in_a_temp_folder(monkeypatch):
    """start_now logs every decision; without this the log path is the real ~/.claude/state/lane-filler.log, which the closed room refuses
    (the state guard failed the whole pytest run with exit code 3 after 7234 passes)."""
    log_dir = Path(tmpdirs.fresh_dir())          # removed at exit; pytest's own tmp_path leaves pytest-of-<user> behind and test_no_tmp_leak fails
    monkeypatch.setattr(intake, "FILLER_LOG_PATH", log_dir / "state" / "lane-filler.log")
    monkeypatch.setattr(intake, "HUB_INBOX_PATH", log_dir / "state" / "hub-inbox.md")
    monkeypatch.setattr(intake, "LANES_STATE_DIR", log_dir / "lanes")
    monkeypatch.setattr(intake, "_disk_hold", lambda: None)              # tests/test_lane_filler_starts.py covers the two checks
    monkeypatch.setattr(intake, "_past_old_limit", lambda now_ts: None)
    monkeypatch.setattr(trusted_issue, "RUN", FakeGitHub())              # never the real gh
    # These tests are about slots and order. Which engine a source gets is tests/test_lane_filler_engines.py.
    monkeypatch.setattr(intake, "_source_engine", lambda *a, **k: (["claude"], ""))
    monkeypatch.setattr(intake, "_paused_own_repo", lambda rules: False)


def make_fake_model(intake_override=None, lanes_override=None):
    """Create a fake model.json structure for testing."""
    base_intake = {
        "rules_version": 1,
        "flags": {"P0": "outage", "P1": "client dated", "P2": "client ready", "P3": "client waiting", "P4": "non-client"},
        "slots": 10,
        "working": 2,
        "ready_client": 5,
        "fills": ["P0", "P1", "P2", "P4"],
        "opening": 8,
        "counts": {
            "P0": {"all": 1, "ready": 1, "held": 0},
            "P1": {"all": 3, "ready": 2, "held": 1},
            "P2": {"all": 5, "ready": 3, "held": 2},
            "P3": {"all": 2, "ready": 0, "held": 2},
            "P4": {"all": 10, "ready": 8, "held": 2},
        },
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "machine": "nx-01"},
            {"key": "deck", "name": "Co-op Deck", "client": True},
            {"key": "scripthammer", "name": "ScriptHammer", "client": False},
            {"key": "rescuedogs", "name": "RescueDogs", "client": False},
            {"key": "other-repo", "name": "Other Repo", "client": False},
        ],
        "source_machines": {"harmonic-egg": "nx-01"},
        "tickets": [
            {"id": "harmonic-egg-1", "source": "harmonic-egg", "ref": "#1", "title": "Fix auth", "flag": "P1", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 5},
            {"id": "harmonic-egg-2", "source": "harmonic-egg", "ref": "#2", "title": "Update deps", "flag": "P4", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 1, "age_days": 10},
            {"id": "deck-1", "source": "deck", "ref": "card 1", "title": "Card one", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 3},
            {"id": "deck-2", "source": "deck", "ref": "card 2", "title": "Card two", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 1, "age_days": 7},
            {"id": "scripthammer-1", "source": "scripthammer", "ref": "#10", "title": "Add feature", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 2},
            {"id": "rescuedogs-1", "source": "rescuedogs", "ref": "#5", "title": "Fix bug", "flag": "P1", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 1},
            {"id": "other-repo-1", "source": "other-repo", "ref": "#100", "title": "Other work", "flag": "P4", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 20},
        ],
        "tickets_total": 7,
        "next_jobs": [],
    }
    if intake_override:
        base_intake.update(intake_override)
    
    base_lanes = [
        {"name": "lane-1", "group": "working", "folder": "2026-12-18-some-lane", "repo": "other"},
        {"name": "lane-2", "group": "working", "folder": "2026-12-18-another-lane", "repo": "other"},
    ]
    if lanes_override is not None:
        base_lanes = lanes_override
    
    return {
        "intake": base_intake,
        "lanes": base_lanes,
        "built_at": time.time(),
    }


def test_slot_math():
    """Test that free slots = lane_slots - working."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {"lane_slots": 10, "fills_slots": ["P0", "P1", "P2", "P4"]}
    lanes = model["lanes"]
    
    slots = rules["lane_slots"]
    working = sum(1 for l in lanes if l.get("group") == "working")
    free = max(0, slots - working)
    
    assert slots == 10
    assert working == 2
    assert free == 8
    assert intake_block["opening"] == 8


def test_repo_priority_order():
    """Test that repos are selected in priority order: harmonic-egg, deck, scripthammer, rescuedogs, then board order."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
            {"key": "deck", "name": "Co-op Deck", "client": True},
            {"key": "scripthammer", "name": "ScriptHammer", "client": False, "repo": "TortoiseWolfe/ScriptHammer"},
            {"key": "rescuedogs", "name": "RescueDogs", "client": False, "repo": "TortoiseWolfe/RescueDogs"},
            {"key": "other-repo", "name": "Other Repo", "client": False, "repo": "TortoiseWolfe/OtherRepo"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    # Mock the console spend to return 0
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        # Mock _this_machine to return nx-01
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            # Mock FILLER_OFF_PATH to not exist
            with patch.object(Path, 'exists', return_value=False):
                # Mock _start_lane to succeed
                with patch.object(intake, '_start_lane', return_value=(True, "started")):
                    # Mock _write_backlog_prompt and _make_backlog_prompt
                    with patch.object(intake, '_make_backlog_prompt', return_value="fake prompt"):
                        with patch.object(intake, '_write_backlog_prompt', return_value=("/fake/lane", "/fake/prompt")):
                            results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    # Should start lanes in priority order: harmonic-egg, deck, scripthammer, rescuedogs, other-repo
    # But only up to free slots (8)
    sources_started = [r[0] for r in results if r[1] in ("new", "restart")]
    assert sources_started == ["harmonic-egg", "deck", "scripthammer", "rescuedogs", "other-repo"]


def test_skip_working_repo():
    """Test that a repo with a working lane is skipped."""
    # Create a custom model with only 3 sources
    model = make_fake_model(
        intake_override={
            "sources": [
                {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "machine": "nx-01"},
                {"key": "deck", "name": "Co-op Deck", "client": True},
                {"key": "scripthammer", "name": "ScriptHammer", "client": False},
            ],
            "tickets": [
                {"id": "harmonic-egg-1", "source": "harmonic-egg", "ref": "#1", "title": "Fix auth", "flag": "P1", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 5},
                {"id": "deck-1", "source": "deck", "ref": "card 1", "title": "Card one", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 3},
                {"id": "scripthammer-1", "source": "scripthammer", "ref": "#10", "title": "Add feature", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 2},
            ],
        }
    )
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
            {"key": "deck", "name": "Co-op Deck", "client": True},
            {"key": "scripthammer", "name": "ScriptHammer", "client": False, "repo": "TortoiseWolfe/ScriptHammer"},
        ],
        "console_day_ceiling_usd": 100,
    }
    # Add a working lane for harmonic-egg
    lanes = model["lanes"] + [
        {"name": "he-lane", "group": "working", "folder": "2026-12-18-harmonic-egg-backlog", "repo": "harmonic-egg"},
    ]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                with patch.object(intake, '_start_lane', return_value=(True, "started")):
                    with patch.object(intake, '_make_backlog_prompt', return_value="fake prompt"):
                        with patch.object(intake, '_write_backlog_prompt', return_value=("/fake/lane", "/fake/prompt")):
                            results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    sources_started = [r[0] for r in results if r[1] in ("new", "restart")]
    # harmonic-egg should be skipped because it has a working lane
    assert "harmonic-egg" not in sources_started
    assert sources_started == ["deck", "scripthammer"]


def test_console_ceiling_stop():
    """Test that starting stops when Console spend passes ceiling."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    # Mock console spend to return 150 (over ceiling)
    with patch.object(intake, '_console_spend_today', return_value=150.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    # Should return a skip result
    assert len(results) == 1
    assert results[0][0] == "console-ceiling"
    assert results[0][1] == "skip"


def test_filler_off_file():
    """Test that starting stops when filler-off file exists."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            # Mock FILLER_OFF_PATH to be a mock Path with exists() returning True
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            with patch('lane_board_intake.FILLER_OFF_PATH', mock_path):
                results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    assert len(results) == 1
    assert results[0][0] == "filler-off"
    assert results[0][1] == "skip"


def test_machine_check():
    """Test that starting stops when machine is not NX-01 and no local sources."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='other-machine'):
            with patch.object(Path, 'exists', return_value=False):
                results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    assert len(results) == 1
    assert results[0][0] == "machine-check"
    assert results[0][1] == "skip"


def test_machine_check_with_local_source():
    """Test that starting continues when machine has local sources."""
    model = make_fake_model(
        intake_override={
            "sources": [
                {"key": "local-repo", "name": "Local Repo", "client": False, "machine": "other-machine"},
            ],
            "tickets": [
                {"id": "local-repo-1", "source": "local-repo", "ref": "#1", "title": "Local work", "flag": "P4", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 5},
            ],
        }
    )
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "local-repo", "name": "Local Repo", "client": False, "repo": "TortoiseWolfe/LocalRepo", "machine": "other-machine"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='other-machine'):
            with patch.object(Path, 'exists', return_value=False):
                with patch.object(intake, '_start_lane', return_value=(True, "started")):
                    with patch.object(intake, '_make_backlog_prompt', return_value="fake prompt"):
                        with patch.object(intake, '_write_backlog_prompt', return_value=("/fake/lane", "/fake/prompt")):
                            results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    # Should not skip, should try to start local-repo
    sources_started = [r[0] for r in results if r[1] in ("new", "restart")]
    assert "local-repo" in sources_started


@pytest.mark.parametrize("window,starts", [(True, False), (False, True)])
def test_a_backlog_lane_that_still_has_its_window_is_not_started_again(window, starts):
    """26 Dec 2026: a blocked lane is not `live` but keeps its window, and every run tried a second window of that name and failed."""
    intake_block = make_fake_model()["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [{"key": "scripthammer", "name": "ScriptHammer", "client": False, "repo": "TortoiseWolfe/ScriptHammer", "machine": "nx-01"}],
        "console_day_ceiling_usd": 100,
    }
    lanes = [{"name": intake._backlog_name("scripthammer"), "folder": "2026-12-26-x", "live": False, "window": window, "group": "failed"}]
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                with patch.object(intake, '_try_source', return_value=("new", True, "started")) as start:
                    intake.start_now(intake_block, rules, lanes, time.time(), dry_run=True)
    assert [c.args[0] for c in start.call_args_list].count("scripthammer") == (1 if starts else 0)


def test_skip_rules():
    """Test skip rules: mail, connector, production, decision, skip orgs."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
            {"key": "skip-org-repo", "name": "Skip Org Repo", "client": False, "repo": "TechJoySoftware/repo"},
            {"key": "normal-repo", "name": "Normal Repo", "client": False, "repo": "TortoiseWolfe/NormalRepo"},
        ],
        "console_day_ceiling_usd": 100,
    }
    # Add tickets that should be skipped
    intake_block["tickets"].extend([
        {"id": "harmonic-egg-mail", "source": "harmonic-egg", "ref": "#3", "title": "Send mail to client", "flag": "P2", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 1},
        {"id": "harmonic-egg-prod", "source": "harmonic-egg", "ref": "#4", "title": "Production deploy", "flag": "P2", "ready": True, "waiting_on": "", "held": True, "held_why": "waits for production window", "rank": 0, "age_days": 2},
        {"id": "harmonic-egg-decision", "source": "harmonic-egg", "ref": "#5", "title": "Need decision", "flag": "P2", "ready": True, "waiting_on": "Jonathan", "held": False, "held_why": "", "rank": 0, "age_days": 3},
        {"id": "skip-org-1", "source": "skip-org-repo", "ref": "#1", "title": "Skip org work", "flag": "P4", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 5},
        {"id": "normal-1", "source": "normal-repo", "ref": "#1", "title": "Normal work", "flag": "P4", "ready": True, "waiting_on": "", "held": False, "held_why": "", "rank": 0, "age_days": 5},
    ])
    lanes = model["lanes"]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                with patch.object(intake, '_start_lane', return_value=(True, "started")):
                    with patch.object(intake, '_make_backlog_prompt', return_value="fake prompt"):
                        with patch.object(intake, '_write_backlog_prompt', return_value=("/fake/lane", "/fake/prompt")):
                            results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    sources_started = [r[0] for r in results if r[1] in ("new", "restart")]
    # harmonic-egg should still start (has other ready tickets)
    # skip-org-repo should be skipped entirely
    # normal-repo should start
    assert "harmonic-egg" in sources_started
    assert "skip-org-repo" not in sources_started
    assert "normal-repo" in sources_started


def test_restart_vs_new():
    """Test restart vs new lane logic."""
    model = make_fake_model()
    intake_block = model["intake"]
    rules = {
        "lane_slots": 10,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
            {"key": "deck", "name": "Co-op Deck", "client": True},
        ],
        "console_day_ceiling_usd": 100,
    }
    # harmonic-egg's own backlog lane stopped with work left (a finished one is not restarted: issue 639)
    folder = intake.LANES_STATE_DIR / "2026-12-17-harmonic-egg-backlog"
    folder.mkdir(parents=True)
    (folder / "prompt.md").write_text("old prompt\n%s\n" % intake.GITHUB_RULE_HEAD)
    lanes = model["lanes"] + [
        {"name": "harmonic-egg-backlog", "group": "failed", "state": "exit1", "folder": folder.name, "repo": "harmonic-egg"},
    ]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                with patch.object(intake, '_start_lane', return_value=(True, "started")) as mock_start:
                    with patch.object(intake, '_make_backlog_prompt', return_value="fake prompt"):
                        with patch.object(intake, '_write_backlog_prompt', return_value=("/fake/lane", "/fake/prompt")):
                            results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    # harmonic-egg should be restarted, deck should be new
    actions = {r[0]: r[1] for r in results if r[1] in ("new", "restart")}
    assert actions.get("harmonic-egg") == "restart"
    assert actions.get("deck") == "new"


def test_no_free_slots():
    """Test that nothing starts when no free slots."""
    model = make_fake_model(intake_override={"slots": 2, "working": 2, "opening": 0})
    intake_block = model["intake"]
    rules = {
        "lane_slots": 2,
        "fills_slots": ["P0", "P1", "P2", "P4"],
        "sources": [
            {"key": "harmonic-egg", "name": "Harmonic Egg", "client": True, "repo": "TortoiseWolfe/harmonic-egg", "machine": "nx-01"},
        ],
        "console_day_ceiling_usd": 100,
    }
    lanes = model["lanes"]
    now_ts = time.time()
    
    with patch.object(intake, '_console_spend_today', return_value=0.0):
        with patch.object(intake, '_this_machine', return_value='nx-01'):
            with patch.object(Path, 'exists', return_value=False):
                results = intake.start_now(intake_block, rules, lanes, now_ts, dry_run=True)
    
    assert len(results) == 1
    assert results[0][0] == "slots"
    assert results[0][1] == "skip"


if __name__ == "__main__":
    # Run tests
    test_slot_math()
    print("test_slot_math PASSED")
    
    test_repo_priority_order()
    print("test_repo_priority_order PASSED")
    
    test_skip_working_repo()
    print("test_skip_working_repo PASSED")
    
    test_console_ceiling_stop()
    print("test_console_ceiling_stop PASSED")
    
    test_filler_off_file()
    print("test_filler_off_file PASSED")
    
    test_machine_check()
    print("test_machine_check PASSED")
    
    test_machine_check_with_local_source()
    print("test_machine_check_with_local_source PASSED")
    
    test_skip_rules()
    print("test_skip_rules PASSED")
    
    test_restart_vs_new()
    print("test_restart_vs_new PASSED")
    
    test_no_free_slots()
    print("test_no_free_slots PASSED")
    
    print("\nAll tests PASSED!")

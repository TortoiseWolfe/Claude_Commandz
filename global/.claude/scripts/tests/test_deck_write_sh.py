"""Tests for deck_write.sh, the co-op Deck write wrapper template.

15 Dec 2026: the wrapper put --env before the action, so `deck_write.sh queue ...` never reached deck_write.py's `queue` subcommand
(which must be its first argument) and every write posted at once, at any hour. These tests run the wrapper against the real deck_write.py
with DECK_STATE_DIR in a temp folder: a queued write is stored, exits 3 and prints NOT POSTED YET, and nothing is posted (no env file,
no network, no credentials). A fake deck_write.py checks the argument order for the other forms.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent
WRAPPER = SCRIPTS / "deck_write.sh"
REAL_PY = SCRIPTS / "deck_write.py"

FAKE_PY = "import sys, pathlib\npathlib.Path(sys.argv[0]).with_name('argv.txt').write_text('\\n'.join(sys.argv[1:]))\n"


def run(py, state, *args):
    work = fresh_dir()
    env = dict(os.environ, DECK_WRITE_PY=str(py), DECK_STATE_DIR=str(state), DECK_REPO=work, DECK_ENV_FILE=work + "/made-up.env")
    return subprocess.run(["bash", str(WRAPPER), *args], capture_output=True, text=True, env=env, timeout=60)


def test_queue_stores_the_write_and_does_not_post_it():
    state = Path(fresh_dir())
    r = run(REAL_PY, state, "queue", "4", "title", "--card", "9", "--text", "Made up queued title")
    assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
    assert r.stdout.startswith("NOT POSTED YET: queued "), r.stdout
    rows = [json.loads(line) for line in (state / "deck-write-queue.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["board"] == 4 and rows[0]["status"] == "queued"
    assert rows[0]["argv"][:1] == ["title"] and rows[0]["prefix"] == "NEXTCLOUD_PROD"
    assert not (state / "deck-last-write").exists()  # nothing was posted


def test_queue_status_and_drain_dry_run_are_passed_through_first():
    state = Path(fresh_dir())
    run(REAL_PY, state, "queue", "4", "title", "--card", "9", "--text", "Made up queued title")
    r = run(REAL_PY, state, "queue-status")
    assert r.returncode == 0 and "1" in r.stdout, (r.stdout, r.stderr)
    r = run(REAL_PY, state, "drain", "--dry-run")
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert not (state / "deck-last-write").exists()


def test_a_direct_write_keeps_env_prefix_and_board_before_the_action():
    py = Path(fresh_dir()) / "fake.py"
    py.write_text(FAKE_PY)
    r = run(py, fresh_dir(), "4", "comment", "--card", "9", "--text", "T")
    assert r.returncode == 0, r.stderr
    argv = (py.with_name("argv.txt")).read_text().split("\n")
    assert argv[0] == "--env" and argv[2:7] == ["--prefix", "NEXTCLOUD_PROD", "--board", "4", "comment"], argv


def test_queue_puts_the_subcommand_first_then_env_prefix_board():
    py = Path(fresh_dir()) / "fake.py"
    py.write_text(FAKE_PY)
    r = run(py, fresh_dir(), "queue", "4", "comment", "--card", "9", "--text", "T")
    assert r.returncode == 0, r.stderr
    argv = (py.with_name("argv.txt")).read_text().split("\n")
    assert argv[0] == "queue" and argv[1] == "--env" and argv[3:6] == ["--prefix", "NEXTCLOUD_PROD", "4"] and argv[6] == "comment", argv


def test_the_old_wrapper_order_did_not_queue():
    """The regression itself: `--env F --prefix P --board B queue ...` is not a queue call to deck_write.py."""
    state = Path(fresh_dir())
    env = dict(os.environ, DECK_STATE_DIR=str(state))
    r = subprocess.run([sys.executable, str(REAL_PY), "--env", "x.env", "--prefix", "NEXTCLOUD_PROD", "--board", "4", "queue", "4", "title"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert not (state / "deck-write-queue.jsonl").exists() and r.returncode != 3, (r.returncode, r.stdout)


def test_reorder_puts_the_verb_first_then_env_prefix_then_the_callers_options():
    py = Path(fresh_dir()) / "fake.py"
    py.write_text(FAKE_PY)
    r = run(py, fresh_dir(), "reorder", "sort-by-id", "--board", "2", "--dry-run")
    assert r.returncode == 0, r.stderr
    argv = (py.with_name("argv.txt")).read_text().split("\n")
    assert argv[:2] == ["reorder", "sort-by-id"] and argv[2] == "--env" and argv[4:6] == ["--prefix", "NEXTCLOUD_PROD"], argv
    assert argv[6:] == ["--board", "2", "--dry-run"], argv

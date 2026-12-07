# Quickstart: Lane board page

For the implementation lane and for Jonathan once it is built.

## Build and try it (implementation lane)

1. Work in a worktree of this repo. Write the tests first (tasks.md, phases 2 to 6).
2. Run the suites in a container, not on the host, with the repo's own helper (`docker_tests.sh` lives in this repo under
   `global/.claude/scripts/`; its header says which suites it cannot run, because the repo's conftest enters the closed
   room, and for those the pull request's CI run is the proof):

```text
global/.claude/scripts/docker_tests.sh python-pytest <worktree> global/.claude/scripts /tmp/claude-1000/board-tests.out \
    tests/test_lane_board.py tests/test_lane_board_flow.py tests/test_hub_digest.py tests/test_lane_brief.py
```

3. Try a build against the real machine, writing to a scratch folder, so the live page is not touched:

```text
python3 global/.claude/scripts/lane_board.py tick --full --out-dir /tmp/claude-1000/board-try
```

4. Open `board.html` from that folder and check the page against `lane.sh --status` and `hub-digest.md` (success
   criterion SC-004: the same states for the same lanes).
5. Time a quiet second run: it must finish under a second and leave the file unchanged.

## Install (a person, not a session)

```text
python3 -I <(git show origin/main:global/.claude/scripts/install_scripts.py)
```

The installer lists lane_board.py, lane_brief.py, hub_digest.py, deck_board.py, lane_watch.sh and
openclaw_status_refresh.sh, backs up the live copies and writes an undo script. After it:

1. `lane_watch.sh`: stage as `.new`, rename, and the hub re-arms the watcher (the usual path for that file).
2. Run `python3 ~/.claude/scripts/lane_board.py tick --full` once.
3. Run `python3 ~/.claude/scripts/lane_board.py open` and open the path it prints in the browser.

## Use (Jonathan)

Open the page once and leave the tab open; it reloads itself every minute. The top line says how many lanes need you. A
red banner "board stopped" means the builder has not run for 10 minutes; ask the hub to re-arm the watcher.

## Off switch

Set `LANE_BOARD_OFF=1` in the watcher's environment, or remove the one call from `lane_watch.sh`. The page file stays
and its banner turns red.

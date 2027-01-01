# Contracts: lane_board.py

## Command line

```text
lane_board.py tick [--lane NAME] [--full] [--out-dir DIR] [--now EPOCH]
lane_board.py deck-refresh [BOARD ...]
lane_board.py open
lane_board.py model            # print model.json, nothing else
```

| Command | Does | Exit |
|---|---|---|
| `tick` | takes the lock (exit 0 at once if held), returns at once if the last tick was under 55 seconds ago and neither `--lane` nor `--full` is given, rebuilds changed sources, writes `model.json` and `board.html` when changed or 5 minutes old | 0 always; a source failure is a line in `problems`, not an exit code |
| `tick --lane NAME` | the same, ignoring the throttle and forcing that lane's record to be re-read | 0 |
| `tick --full` | ignores every cache, runs the spend ingest | 0 |
| `deck-refresh` | calls `hub_digest.deck_cards` with the cache time of the named boards (default all four) set to zero, then ticks | 0, or 1 when every board failed |
| `open` | prints the Windows path of `board.html` (`wslpath -w`) and the `file://` address | 0 |
| `model` | prints the current model | 0, or 1 with no model yet |

Environment: `LANE_BOARD_HOME` replaces the home folder (tests), `LANE_BOARD_NOW` replaces the clock, `LANE_BOARD_OFF=1`
makes `tick` exit 0 doing nothing (the off switch). Every path under the home folder is read at run time.

## Files

| Path | Mode | Written by | Read by |
|---|---|---|---|
| `~/.claude/state/lane-board/board.html` | 0600 | `tick` | the browser |
| `~/.claude/state/lane-board/model.json` | 0600 | `tick` | `model`, tests |
| `~/.claude/state/lane-board/cache.json` | 0600 | `tick` | `tick` |
| `~/.claude/state/lane-board/lock` | 0600 | `tick` | `tick` (flock) |

## Reader contracts this feature adds to existing files

1. `lane_brief.brief(name, n_lines=12, now=None, light=False)`: with `light=True` it captures the visible screen once (not
   the 200-line scrollback and not the escape-coded copy), does not build `tail`, and returns every other key unchanged.
   `light=False` is byte-identical to today. Test: both calls give the same `status`, `dialog.held`, `report`, `context_k`,
   `recycle_k` on the same fake tmux.
2. `hub_digest.lane_cards(lane_dir)` returns the set of card numbers a lane's `prompt.md` and `report.md` name, with the
   same size limit `lane_card_times` uses; `lane_card_times` calls it. Test: `lane_card_times`' existing results unchanged.
3. `hub_digest.parse_budget(line)` returns `{used, burn_per_day, projected, resets}` from the estimate line, or `None`.
   Test: the exact line shapes `budget_headline` produces, including the STALE-prefixed form.
4. `deck_board.py --punch` prints, under each card line, one line `    punch: [x] <owner>: <text>` or
   `    punch: [ ] <owner>: <text>` for each step of the description section whose heading starts "Punch list", and
   `    punch: none` when there is no such section. `deck_read_dues` keeps them as `meta[id]["punch"]`. The existing output
   without the flag is unchanged.

## Page contract

- `model.needs` is an ordered list of `{n, text, url?}` from the newest `hub-handoff-*.md` file's "Waiting on Jonathan, in order" section; it is empty when no hand-off exists. A line `List: L/<lane folder>/<file>.md` in that section names the file in the lanes folder that the items are read from instead. An item that is not one plain question with its parts is left out and listed in `model.needs_writing` as `{n?, lane?, headline, missing}`; a lane with `no_item` has no item on the list about it. An item may carry `typed_yes` (the line to type) and `answered` (the press on it). A blocked lane carries `blocker` `{waits_on, stuck, frees}`, with `blocker_missing` and `model.blocked_unexplained` naming what line 1 does not say. `model.pressed` is each press not yet done, as `{id, question, answer, at, state, doing}`.
- `model.intake.next_jobs` names up to `slots - working` ready tickets in priority order, with each line formatted `P2 harmonic-egg #NNN title`.
- One file, under 150 KB, UTF-8, no external resource, `<meta http-equiv="refresh" content="60">`, a Content-Security-Policy
  of `default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'`.
- The model is in `<script id="board-model" type="application/json">`, with `<` written as `<`.
- Sections in order: Needs you (lane requests, ordered hub hand-off items, then cards whose first open punch step is ours), Gauges,
  Lanes (failed, working, idle), Cards and punch lists. Each is a `<details>`; the summary is the plain line, the body
  is the detail. Exactly one section is open: the first with anything in it.
- Every `age` is an element with `data-t` (epoch) that the inline script rewrites each 15 seconds.
- A `#stopped` banner is hidden until `now - checked_at > 600`.
- All member, card and lane text goes through one escape function; no `innerHTML` is built from model text.

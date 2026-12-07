# Implementation Plan: Lane board page

**Branch**: `001-lane-board-page` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/001-lane-board-page/spec.md`

## Summary

A new script, `global/.claude/scripts/lane_board.py`, builds one private HTML page from the readers that already exist.
Each number has one source and one event that changes it. A per-source fingerprint cache lets the once-a-minute tick
re-read only what changed, so a quiet fleet costs a few file stats and one tmux call. No model, no server, no keys sent.

## Technical Context

**Language/Version**: Python 3 standard library only (the same as `hub_digest.py`; the live machines run 3.11 or later)
**Primary Dependencies**: imports `hub_digest`, `lane_brief`, `lane_report_state`, `report_line` and runs `lane_spend.py` as a subprocess
**Storage**: `~/.claude/state/lane-board/` (board.html, model.json, cache.json, lock), mode 0600
**Testing**: pytest in `global/.claude/scripts/tests/test_lane_board.py` with an empty HOME, a fake tmux on PATH, fake Deck output and a fake clock; the existing suites for `hub_digest`, `lane_brief` and `deck_board` must stay green
**Target Platform**: WSL2 Debian on both machines (the tower and NX-01); the page is opened in the Windows browser
**Project Type**: single script plus a small HTML template string
**Performance Goals**: quiet tick under 1 s, 10-active-lane tick under 3 s, page under 150 KB
**Constraints**: no model, read-only toward lanes and Deck, no network resource in the page, private values only at run time
**Scale/Scope**: about 50 open lanes (3,400 historical index rows, 1,450 lane folders), 27 open cards on 4 boards

## Constitution Check

| Principle | How the design meets it |
|---|---|
| 1 Public code, private values | the script holds no name, path of a client or card text; the model file and page live in `~/.claude/state`; tests use invented lanes and cards |
| 2 Extend, never rebuild | every rule below is an import; the three small extractions are listed under Source layout |
| 3 One source per number | the data-flow table; the two conflicting lane sources resolved in research.md |
| 4 No model in a loop | stat, JSON parse, tmux, `lane_spend.py --no-ingest`; nothing else |
| 5 Read-only toward the fleet | only `tmux list-windows` and `capture-pane` through `lane_brief.tmux`; writes only `lane-board/` |
| 6 Docker first | the pytest run goes through `docker_tests.sh`; the script itself is a hub script and runs on the host |
| 7 Tests first | tasks.md puts each test task before its code task |
| 8 A person installs it | install steps in quickstart.md use `install_scripts.py` |

## The live data flow

This is the heart of the design. **Source** is the one place the number is read from. **Event** is what makes it change.
**Tick action** is what the once-a-minute tick does about it. **Fingerprint** is what it compares to decide that.

| # | Number on the page | One source | Event that changes it | Fingerprint (unchanged means no work) | Tick action when changed | Cost |
|---|---|---|---|---|---|---|
| 1 | Which lanes are open | tmux session `lanes`, one `list-windows -F '#{window_name} #{window_activity} #{pane_current_command}'`, joined to the newest row per name in `lanes/index.tsv` | `lane.sh` start, stop, recycle (a window appears or goes; an index row is appended) | the window list string, plus `index.tsv` mtime and size | re-join; only a new or removed name is added or dropped | 1 tmux call, 1 stat |
| 2 | A lane's state word (working, idle, error, dialog, failed, no window) and its group | `lane_brief.brief(name, light=True)`: the one reader of tmux pane, report verdict and `out.log` | any output in the pane (spinner, dialog, prompt) | that window's `window_activity`; for a headless lane, `out.log` mtime and size | call `brief` for that lane only | about 0.13 s per active lane, 0 per idle lane |
| 3 | Report line 1, its age, the waits-on reading | `report.md` in the lane folder, through `lane_brief.first_line` and `line1_reading` | the lane writes a report (`report_line.py set`); `lane_watch.sh` wakes on the same change | report mtime and size | re-read the first line | 1 stat per lane |
| 4 | Context K against the recycle line | `lane_brief.context_k(transcript)` and `lane.sh --recycle-point` | each assistant turn grows the transcript; the recycle line moves only when the index row changes | transcript mtime and size; the recycle value is cached until the index row changes | tail the transcript (400 lines); call `--recycle-point` only on a new row | 1 stat per lane |
| 5 | Model | the lane's index row (`model` field) | lane start or recycle | the index row | none beyond the join | free |
| 6 | The card a lane works on, and the lane a card has | `hub_digest.card_numbers` over the lane's `prompt.md` and `report.md`, the same rule `lane_card_times` uses | a prompt or report that names a card | mtime and size of both files | re-scan those two files | 2 stats per lane |
| 7 | Weekly used percent (the headline) | `~/.config/ledger/statusline-rate-limits.json`: Claude Code's own server reading, `seven_day.used_percentage`, `saved_at` | any interactive session redraws its status line; so it is fresh while someone works and stale when nobody does | file mtime | parse the JSON; half-written file means "no reading" | 1 stat |
| 8 | Same week, two cross-checks | `limit-calibration.json` (`pct`, `at`): the daily scrape of the claude.ai page; `hub-digest-budget.txt` (used, burn per day, projected): the model-free estimate from `model_quality_report.py` | the 7:30 AM calibration task (and Wednesday after the reset); `hub_digest` rewrites the estimate hourly | file mtime each | parse; label with the file's own time; never refresh them from the board (the estimate takes 45 s) | 2 stats |
| 9 | Weekly reset instant and days left | `seven_day.resets_at` from file 7; `hub_digest.weekly_reset_ts` as the fallback | the Wednesday reset | none, computed | format in Eastern | free |
| 10 | Spend today, hub and top lanes | `lane_spend.py --json`; the tick uses `--no-ingest` (0.4 s), the 15-minute run uses ingest (6.6 s) and stamps `ingested_at` | a lane or the hub spends; the ledger is brought up to date by the ingest | ticks read at most every 5 minutes; `--full` always | run the subprocess; show `ingested_at` as the reading's age | 0.4 s per 5 minutes |
| 11 | The cards assigned to Jonathan and each one's punch list | `deck-cards-cache.json`, which `hub_digest.deck_cards` refreshes (one `deck_board.py` call per board, at most hourly); the punch steps come from the same listing through the new `--punch` output | the Deck pacer writes a tick or a description; a card moves stack | cache mtime; per-board `t` is the reading's age | re-parse the cache; the board never calls Deck itself | 1 stat; 0 network |
| 11b | The Console key check | last line of `~/.claude/state/console-probe.log`, one line a day from `console_probe_watch.py` (the key is never read here) | the daily `\AFA\ConsoleProbe` run | log mtime and size | read the last line, keep the status word and the line's time | 1 stat |
| 12 | The page itself | the model, rendered by one pure function | any change above | hash of the model JSON | write `board.html` atomically if the hash changed or 5 minutes passed; always write `checked_at` into the model | 1 write of under 150 KB |

### Which event runs the tick

| Trigger | What runs | Why this one |
|---|---|---|
| `lane_watch.sh` main loop (30-second poll, already running, already stats every report) | `lane_board.py tick`, backgrounded behind a lock, 20 s timeout, self-throttled to one run per 55 seconds | the watcher is the one process that is awake every 30 seconds; the board adds no timer of its own |
| `lane_watch.sh` waking on a lane's report, a dialog or a failure | `lane_board.py tick --lane NAME`, which skips the throttle for that lane | a report written shows within seconds, not at the next minute |
| `openclaw_status_refresh.sh` every 15 minutes, after the `hub_digest.py` build | `lane_board.py tick --full` (ignores caches, runs the spend ingest) | the backstop when `lane_watch.sh` is down, and the only place the Deck listing and the estimate file are refreshed |
| a person, after a Deck write needs to show sooner | `lane_board.py deck-refresh` (runs `hub_digest.deck_cards` for one board with its TTL ignored) then a tick | Deck truth changes only when written; an hour of age is shown, never hidden |
| a lane recycle (`lane.sh`) | nothing extra: the new index row and window change the fingerprints in rows 1, 2, 4 and 5 | no edit to `lane.sh` (out of scope) |

How the page refreshes what changed, cheaply: the tick computes the model from cached per-source results, so a quiet fleet
re-reads nothing but stats; it re-renders the HTML only when the model hash changed or 5 minutes have passed (so the file's
own time is "last real change"); the browser reloads every 60 seconds from `meta refresh`, and an inline script re-computes
every age and the stopped-builder banner from absolute times in the page, so the displayed ages keep moving between builds.

## Failure behavior

- A source that fails keeps its last good value with its age and a one-line reason in a "Problems" strip; it is never zero.
- A tick that overruns 20 seconds is killed by `timeout`; the atomic write leaves the old page whole.
- A second tick while one runs exits at the lock (flock on `lane-board/lock`).
- A lane whose `brief` raises is shown as "unreadable" with the exception class only, and the others continue.

## Project Structure

### Documentation (this feature)

```text
specs/001-lane-board-page/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/board-model.md
└── tasks.md
```

### Source layout (implementation lane)

```text
global/.claude/scripts/
├── lane_board.py             # new: tick, render, open, deck-refresh
├── lane_brief.py             # add: brief(name, light=True), same rules, no extra panes captured
├── hub_digest.py             # extract: lane_cards(dir) from lane_card_times; parse_budget(line); both keep behavior
├── deck_board.py             # add: --punch output (the section's step lines, same request)
├── lane_watch.sh             # add: the tick call in the poll loop and on a wake (stage .new, rename)
├── openclaw_status_refresh.sh  # add: one line after build_digest
└── tests/
    ├── test_lane_board.py
    ├── test_lane_board_flow.py      # fingerprint and call-count tests
    └── fixtures/lane_board/         # invented lanes, cards, readings
```

**Structure Decision**: one new module plus three small, behavior-preserving extractions in files that already own the
rule. Nothing is copied. `hub_digest.py` does not import `lane_board.py`, so the digest cannot be slowed by the board.

## Risks and how the design answers them

| Risk | Answer |
|---|---|
| `window_activity` bumps constantly for a working lane, so a working lane is re-read every tick | that is correct and cheap: the lanes that are working are the ones whose state can change; idle lanes (most of the 50) cost nothing |
| The statusline reading is stale when no interactive session is open | its age is on the page and it is greyed past 30 minutes; the other two readings sit under it with their own ages |
| A punch step contains co-op people's names | the board is for Jonathan's browser and no model reads it; if one ever does, it goes through `coop_scrubber.py` first. Only the "Punch list" section is parsed, never member text |
| Card title or step carries markup or an instruction | HTML-escaped, cut to `hub_digest`'s limits, shown in quotes as data, no links built from card text |
| The page is public by mistake | output folder is under `~/.claude/state`, mode 0600; a test fails if the script or the tests contain an email, a path under `~/repos/` other than the generic ones, or a card title |
| The Deck listing format changes | `--punch` parsing has a fixture test and a "format not recognized" problem line, not a crash |

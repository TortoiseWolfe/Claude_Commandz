# Research: Lane board page

Every finding was checked against the live machine on 6 Dec 2026.

## D1. Which lane source: `lane_brief`, not the dispatcher list

- **Decision**: lane state comes from `lane_brief.brief()`, the reader behind `lane.sh --status` and `hub_digest.py`.
- **Why**: it reads live evidence on every call (tmux pane, `report.md` against the transcript, `out.log` exit line). The
  dispatcher list (`openclaw_dispatch.py lanes`) reads `openclaw-dispatch.json`, which holds only lanes started through the
  receptionist; its `failed` flag is written once, in `_sweep`, when the process ended without a report, and is never
  cleared when the lane later reports. That is exactly why three lanes read "failed" there and "idle, report written"
  on the hub page.
- **Alternatives**: `lane.sh --status` as a subprocess (7.5 s for 50 lanes, text to parse, runs the same code); fixing the
  dispatcher's flag (a different file, a different lane, and the board would still depend on two readers).
- **Left over**: the dispatcher's flag should be cleared when a report is written. Logged as a follow-up ticket, not part of
  this feature. The board reads the dispatcher for the ask id only.

## D2. Which gauge headline: the statusline reading

- **Decision**: the headline weekly percent is `statusline-rate-limits.json` (`seven_day.used_percentage`, `saved_at`).
  The calibration scrape and the model-free estimate are shown under it as cross-checks with their own ages.
- **Why**: three readings exist and on 6 Dec read 81, 96 and 100.6 percent. The statusline file is the server's number as
  Claude Code itself received it, written on every interactive redraw, and it carries its own time. The calibration is a
  daily scrape of the claude.ai page and can fail (it did on 2 Dec: the page check did not clear). The estimate is a
  local model of burn and is the only source of burn per day and the projection, so it stays, labelled as an estimate.
- **Rule**: past 30 minutes the statusline reading is greyed STALE; past 26 hours the calibration is; past 90 minutes
  the estimate is. A gap over 10 points between any two fresh readings raises "readings disagree" and shows both.
  The page never falls back silently to an older number.
- **Alternatives**: scraping claude.ai from the board (needs a browser session and breaks on Cloudflare, which the
  calibration already shows); picking the calibration (up to a day old).

## D3. How the tick knows what changed: tmux window activity plus file stats

- **Decision**: one `tmux list-windows -F` call gives every window's `window_activity` time; each lane's cached record is
  reused when that time and its files' mtimes are unchanged.
- **Why**: measured: `lane.sh --status` is 7.5 s and `lane_brief` is 0.13 s a lane, so re-reading all 50 lanes a minute
  would cost 6 s of work every minute for answers that rarely change. About 40 of the 50 are idle at any moment.
- **Alternatives**: inotify on 1,450 lane folders (more moving parts, nothing for the pane state); a daemon (a new thing
  to keep alive: `lane_watch.sh` already is one).

## D4. Who runs it: `lane_watch.sh`'s poll, backed by the 15-minute task

- **Decision**: add one backgrounded, locked, throttled call to the 30-second loop in `lane_watch.sh`, plus a call
  after the digest build in `openclaw_status_refresh.sh`.
- **Why**: no new scheduler; the watcher already reacts to the events the board cares about (report written, dialog,
  failure). The 15-minute task is already the one that refreshes Deck and the estimate file, so it is the right place
  to run the full rebuild.
- **Alternatives**: a Windows scheduled task each minute (a visible console flash and a second schedule to maintain);
  running the board inside `hub_digest.py` (ties the page to a 15-minute cadence and makes the digest slower).

## D5. Punch lists: read from the card, not from a lane's snapshot

- **Decision**: the punch list is the section of the card description that starts "Punch list", read in the same Deck
  stack listing that already runs hourly, through a new `--punch` output of `deck_board.py`.
- **Why**: the card description is where ticks are written (through the Deck pacer), so it is the truth; the lane-folder
  copy goes stale on the first tick. The listing already carries the full description; only the printed output cuts it
  at 200 characters. No extra request.
- **Alternatives**: the lane's snapshot file (private, lane-specific, stale); a second Deck read per card (27 requests
  an hour for nothing the listing does not already hold).
- **Limit**: ticks show up within the hour, or at once after `lane_board.py deck-refresh`. The age is on the page.

## D6. One self-contained HTML file with embedded JSON

- **Decision**: `board.html` holds the model in a `<script type="application/json">` block, styles inline, one small
  inline script for ages and the banner, and a Content-Security-Policy meta that allows nothing from the network.
- **Why**: opens by `file://` with no server; works offline; the same JSON is written to `model.json` for tests and for
  a later reader. `</` inside the JSON is escaped so card text cannot close the block.
- **Alternatives**: a local web server (a process to keep alive, a port); a page that fetches `model.json` (browsers
  block `fetch` on `file://`).

## D7. Two-layer style

- **Decision**: each section is a `<details>` whose summary is the plain line ("3 lanes need you, 2 failed, 9 working,
  36 idle"); the detail rows sit underneath in monospace. The first section is open.
- **Why**: it is the style Jonathan asked for in his global instructions, and it keeps the first screen short.

## D8. Python version

- The live scripts run on the machine's Python 3; the tests run on 3.13 in CI. No third-party packages.

# Feature Specification: Lane board page

**Feature Branch**: `001-lane-board-page`
**Created**: 2026-12-06
**Status**: Draft (design only; a separate lane implements from tasks.md)
**Input**: Jonathan, 6 Dec 2026: "if you were showing me the lanes, gauges and punchlist I'd know what's going on already",
then "use speckit to design the live data flow efficiently." Earlier the same day: "would it make sense to keep a local
webpage that shows the lanes of what's working and what's idle?", "closest thing that exists now is the gauges, but it's not
local and maybe it should be", and "not just a punch list for this card but all the ones tagged to me, you can summarize
boards and lanes in the same place."

## Summary

One private, static HTML file on each machine, refreshed about every minute by a script that calls no model, that answers
three questions at a glance: **what is every lane doing, how much of the week is left, and what is on my plate.** It is the
local counterpart of the claude.ai usage gauges, with the lanes and the co-op cards beside them.

## What exists today (checked 6 Dec 2026, so the design extends it)

| Piece | Where | What it gives | Cost to read |
|---|---|---|---|
| Per-lane reader | `lane_brief.py` `brief()` | state (working, idle, error, held dialog, no window, headless done or exit N), report line 1 and verdict, context in K, recycle line, model | about 0.13 s a lane |
| Whole-fleet list | `lane.sh --status` | the same rules, all open lanes, human text | about 7.5 s for 50 lanes |
| Dispatcher list | `openclaw_dispatch.py lanes` | only lanes started through the receptionist; "failed" is set once, when a sweep saw the process end with no report, and is never re-read | cheap |
| Hub page | `hub_digest.py` | report first lines, `line1_reading`, card to lane links (`lane_card_times`), Deck cards (`deck_cards`), budget line, spend section | rebuilt every 15 minutes |
| Spend | `lane_spend.py --json` | dollars today per lane and for the hub | 0.4 s with `--no-ingest`, 6.6 s with ingest |
| Weekly gauge, three readings | `~/.config/ledger/statusline-rate-limits.json` (Claude Code's own server-side reading, with `saved_at`), `limit-calibration.json` (daily scrape, with `at`), `hub-digest-budget.txt` (a model-free estimate with burn and projection, file age is its age) | the week's percent, reset instant, burn per day, projection | file reads |
| Deck cards | `deck-cards-cache.json` (boards 2, 8, 11 and 12, refreshed hourly by `deck_cards`) | open cards assigned to Jonathan: id, title, stack, changed day | file read |
| Punch lists | written by the co-op lane onto each card's description and kept in a lane-folder snapshot | steps, owner, ticked or not | the card description is the truth; the snapshot goes stale when a tick is written |

**The disagreement that started this (6 Dec):** the dispatcher list said three lanes had "failed" while the hub page said
"idle, report written." Cause: the dispatcher stamps `failed` when its sweep sees a process end without a report, and never
looks again once the lane later writes one; `lane_brief` reads tmux, the report and the transcript live every time. **The
board uses `lane_brief` as its only lane-state source.** The dispatcher is read for one fact only (which receptionist ask a
lane belongs to), never for state.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Who needs me, and what is moving (Priority: P1)

Jonathan opens the page and sees the lanes grouped: waiting on him first (a held dialog, a step for him, a question),
then failed, then working, then idle. Each row shows the plain state, the report's first line and its age, the model, the
context against the recycle line, and the card the lane works on.

**Why this priority**: it is the original ask and the one thing the hub otherwise answers by running a 7-second command.

**Independent Test**: build the model from a fake lanes folder (six lanes, one per state, a fake tmux) and assert the
group order, each row's fields and that a lane whose report was written after the dispatcher marked it failed shows
as idle, not failed.

**Acceptance Scenarios**:

1. **Given** a lane whose pane shows a permission menu, **When** the board builds, **Then** it is in the first group with
   the text "waiting on a dialog" and the board never sends a key to it.
2. **Given** a lane the dispatcher marked failed that later wrote a report, **When** the board builds, **Then** it shows the
   `lane_brief` state, and no "failed" label from the dispatcher.
3. **Given** a lane at 91K context with a recycle line of 120K, **When** the board builds, **Then** the row shows
   "91K of 120K" and a warning style from 80 percent of the line.
4. **Given** a report line 1 that names a later date, **When** the board builds, **Then** the existing
   `hub_digest.later_date` flag is shown beside it.

---

### User Story 2 - Gauges I can trust (Priority: P1)

Jonathan sees the week's usage and reset, the burn and projection, and today's spend for the hub and the top lanes. Every
number carries the age of its reading. A reading past its age limit is greyed and labelled STALE; readings that disagree by
more than 10 points are shown side by side with a "readings disagree" label.

**Why this priority**: on 6 Dec a stale budget reading misled the hub. A number with no age is the defect.

**Independent Test**: feed three reading files with different ages and values; assert that the headline is the freshest
within its limit, that stale ones are marked, that a 15-point gap raises the label, and that a missing file shows
"no reading", never zero.

**Acceptance Scenarios**:

1. **Given** the statusline reading saved 4 minutes ago at 81 percent, the calibration 8 hours ago at 96 and the estimate
   at 100.6, **When** the board builds, **Then** the headline is 81 percent "read 4 min ago from Claude Code", the other two
   are listed under it with their ages, and the disagreement label shows.
2. **Given** the statusline reading is 3 hours old, **When** the board builds, **Then** it is greyed with STALE and the
   headline says so rather than quietly using the older calibration.
3. **Given** the weekly reset instant, **When** the board builds, **Then** it shows the reset in Eastern time and the
   days left, computed from the reset instant and not from a typed date.
4. **Given** the ledger has no row for today, **When** the board builds, **Then** spend shows "no spend recorded today".

---

### User Story 3 - My cards and their punch lists (Priority: P2)

Jonathan sees every open co-op Deck card assigned to him, across boards 2, 8, 11 and 12, each with its punch list: every
step that clears the card, who owns it (ours first), ticked when done, or "no punch list yet". Beside each card, the lane
working it, if any.

**Why this priority**: it joins his second ask (all cards tagged to him) to the same page, but depends on a Deck read the
lanes and gauges do not.

**Independent Test**: build from a fake Deck listing where one card has a punch-list section with a ticked and an open step
and another has none; assert both render, and that text outside the "Punch list" section is never shown.

**Acceptance Scenarios**:

1. **Given** a card whose description holds a punch-list section, **When** the board builds, **Then** each step shows its
   owner word and tick, ours first.
2. **Given** a card with no such section, **When** the board builds, **Then** it shows "no punch list yet".
3. **Given** a lane whose prompt or report names that card (`hub_digest.card_numbers`), **When** the board builds, **Then**
   the card row names the lane and the lane row names the card.
4. **Given** the Deck read fails, **When** the board builds, **Then** the last good cards stay on the page with their age
   and a "Deck read failed" line, never a silent gap.

---

### User Story 4 - Cheap enough to run every minute (Priority: P1)

The builder recomputes only what changed, uses no model, never blocks, and the page says when it stopped being refreshed.

**Why this priority**: the page is only worth having if it is current, and a per-minute job that costs seconds or tokens gets
turned off.

**Independent Test**: build twice with nothing changed (a fake tmux reports the same window activity times); assert the
second run makes no `lane_brief` call, no Deck call and no ledger ingest, finishes under 1 second on the 50-lane fixture,
and leaves the HTML byte-identical.

**Acceptance Scenarios**:

1. **Given** one lane's report changed, **When** the tick runs, **Then** only that lane is re-read.
2. **Given** a tick still running, **When** the next starts, **Then** the second exits at once (a lock), and a tick killed at
   its time limit leaves the old page intact (atomic write).
3. **Given** the builder has not run for 10 minutes, **When** the page is open, **Then** an in-page script shows a red
   "board stopped" banner from the embedded build time.

### Edge Cases

- A lane window exists but its row is missing from `index.tsv`: shown as "unknown lane", not dropped.
- A headless lane (Codex, Copilot, agy, opencode, local) has no pane: state comes from `out.log`, context shows a dash.
- A card title or punch-list step is co-op member or lane text: it is HTML-escaped, shown as data, cut to the same
  limits `hub_digest` uses, and never rendered as markup or a link target.
- The second machine has no `lanes` tmux session: its board shows the gauges and cards and "no lanes on this machine".
- The statusline reading file is rewritten by every interactive session; a half-written file reads as "no reading", not a crash.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The board MUST read lane state only through `lane_brief.py` functions, and show the dispatcher's flags nowhere.
- **FR-002**: The board MUST group lanes waiting on Jonathan, failed, working, idle, in that order, and within a group put
  the newest report first.
- **FR-003**: Each gauge MUST show its reading, the source's name and the reading's age; a reading past its limit MUST be
  greyed and labelled STALE; sources that disagree by more than 10 points MUST be shown together with a label.
- **FR-004**: The board MUST list every open Deck card assigned to Jonathan on boards 2, 8, 11 and 12 with its punch list,
  parsed only from the section whose heading starts "Punch list", never from other description text.
- **FR-005**: The board MUST link each card to the lanes that name it, using `card_numbers` and `lane_card_times` as they are.
- **FR-006**: The builder MUST keep a per-source fingerprint cache and recompute only a source whose fingerprint changed
  (data-flow table in plan.md); `--full` ignores the cache.
- **FR-007**: The builder MUST NOT call a model, MUST NOT send keys to any pane, and MUST write only its own output folder.
- **FR-008**: The output MUST be one self-contained HTML file with the data embedded as JSON, no network resource, opened by
  `file://`, with `meta refresh` of 60 seconds and an in-page script that shows ages and the stopped-builder banner.
- **FR-009**: The file MUST live under `~/.claude/state/lane-board/` with mode 0600, written atomically, and MUST never be
  copied into a repo.
- **FR-010**: No private value (card title, lane name, person, path of a client folder) MUST appear in tracked code or
  tests; the code reads them at run time and tests use made-up values.
- **FR-011**: The code MUST live in `global/.claude/scripts/lane_board.py` and extend `hub_digest.py` only by moving or
  adding small functions it already owns (plan.md lists them); it MUST NOT copy a rule.
- **FR-012**: Each of Jonathan's two layers MUST be present: a plain top line per section and the detail folded beneath it.

### Key Entities

- **Lane record**: name, repo, engine, model, state group, state word, report line 1 and mtime, context K and recycle K, card
  numbers, fingerprint.
- **Gauge reading**: source name, value, as-of time, age limit, derived stale flag.
- **Card record**: board, id, title (scrubbed), stack, changed day, punch steps (owner, text, done), lane names.
- **Board model**: the three lists plus build time, check time and per-source ages; the one object the HTML embeds.

## Success Criteria *(mandatory)*

- **SC-001**: A tick where no lane window had output and no watched file changed finishes in under 1 second and makes no
  `lane_brief`, Deck or ingest call (the page file is not even rewritten, unless 5 minutes have passed).
- **SC-002**: A tick where W lane windows had output costs about 0.15 s for each of them and nothing for the other lanes:
  under 3 seconds on the real 50-lane fleet with 10 lanes working.
- **SC-003**: Every number on the page shows an age; a test fails if any gauge renders without one.
- **SC-004**: The three lane states that disagreed on 6 Dec render identically to `lane.sh --status` on the same fixture.
- **SC-005**: The page is never more than 2 minutes behind a lane report being written while `lane_watch.sh` runs, and the
  banner appears within 10 minutes when it does not.
- **SC-006**: `grep` of the tracked files finds no email address, card title, person name or token; the repo's `guards`
  workflow passes.

## Assumptions

- Jonathan opens the file in the Windows browser through the WSL path, the way `show_page.py` already opens pages.
- `lane_watch.sh` (30 second poll) is running on any machine that has lanes; the 15-minute `openclaw_status_refresh.sh`
  task is the backstop.
- Deck's stack listing returns the whole card description, as `deck_board.py` receives it today (it prints the first 200
  characters); one extra output mode there carries the punch-list section, with no extra request.
- The board is per machine. The tower and NX-01 each build their own page from their own tmux and ledger.
- Out of scope: any write to a lane or to Deck, any server, any notification, and any change to lane.sh.

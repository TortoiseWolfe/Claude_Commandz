# Data Model: Lane board page

All times are epoch seconds in the model and are formatted in the browser or in Eastern by the renderer.

## Board model (the one object the page embeds and `model.json` holds)

| Field | Type | Meaning |
|---|---|---|
| `schema` | int | 1 |
| `built_at` | number | when the content last changed |
| `checked_at` | number | when the tick last ran (drives the stopped-builder banner) |
| `machine` | string | from `hub_digest.this_machine()` |
| `summary` | string | the plain top line of the page |
| `lanes` | Lane[] | in group order, newest report first inside a group |
| `needs` | Need[] | the ordered list from the newest `~/.claude/state/hub-handoff-*.md`; `[]` when no hand-off exists; a `List:` line in that section reads them from the named file in the lanes folder instead; only items that can be answered as written, the rest in `needs_writing` |
| `gauges` | Gauges | see below |
| `intake` | Intake | the waiting work as job tickets, see "Intake" |
| `cards` | Card[] | open cards assigned to the Deck user, boards 2, 8, 11 and 12 |
| `problems` | string[] | one short line per failed source; never carries card or lane text |

## Need

`{n, text, url?, lane?}` from the section whose heading starts `Waiting on Jonathan, in order` (a note after the title is allowed). One numbered line may contain several numbered items. `url` is present when the item contains an HTTPS address. Counting stops at the next heading and at a line starting `Moved off his list`; a `Later:` line and anything under it is not an item. `lane` is the name of the lane the item names, matched by the lane's Gmail draft id, its folder name, or its name as a whole word (longest name first); absent when the item names no lane. The page draws a lane that waits on Jonathan and the hand-off items that name it as one card, so one ask is one count.

## Lane

| Field | Type | Source (plan.md row) |
|---|---|---|
| `name` | string | window name (1) |
| `repo` | string | last path part of the index row's `dir` (1) |
| `engine` | `claude` or a headless engine name | `brief` (2) |
| `model` | string | index row (5) |
| `group` | `waiting`, `failed`, `working`, `idle` | derived from `state`, `line1_word`, `waits_on` |
| `state` | `working`, `idle`, `error`, `dialog`, `no window`, `done`, `stopped`, `exitN` | `brief` (2) |
| `report_line1` | string | cut to the `hub_digest.one_line` limit (3) |
| `report_time` | number or null | report mtime (3) |
| `report_verdict` | `written`, `stale`, `not yet` | `brief` (2) |
| `waits_on` | `jonathan`, `window`, `blocker`, empty | `line1_reading` (3) |
| `later_date_flag` | bool | `hub_digest.later_date` (3) |
| `context_k`, `recycle_k` | number or null | (4) |
| `cards` | int[] | `card_numbers` (6) |
| `asks` | `step`, `question`, `blocked`, empty | line 1 STEP-FOR-JONATHAN, or QUESTION or an open question in `report.md` or `cards.md` (a heading "Question(s) for Jonathan" or "Open question(s)" with something under it other than none, or a line starting `Question:`), or BLOCKED naming Jonathan |
| `folder`, `draft_ids` | string, string[] | the lane folder's name; the Gmail draft ids (`r` and digits) its report and cards.md name; used to match hand-off items |
| `idle_why` | string, optional | `nothing asked of Jonathan` on a READY lane with no `asks` |
| `fingerprint` | string | the cache key; not rendered |

**Group rule** (first match wins): a `dialog` state → `waiting`; a READY line 1 with `asks` empty → `working` if busy, else `idle` (READY alone says the work is finished, not that he must act); otherwise `line1_word` of STEP-FOR-JONATHAN or QUESTION, or `waits_on` equal to
`jonathan` → `waiting`; a `working` state → `working`; a stopped state with line 1 starting DONE or QUEUE EMPTY → `idle`; `error`, a stopped state without either finished line, `exitN` with N not 0, `no window` with no report, or a `BLOCKED` word → `failed`; everything else → `idle`. A report written after any failure still wins because `brief` reads it live.

## Gauges

| Field | Type |
|---|---|
| `week.headline` | Reading: `{source, percent, as_of, age_limit_s, stale}` from the statusline file |
| `week.crosschecks` | Reading[] from the calibration and the estimate, each with its own `as_of` |
| `week.disagree` | bool, a gap over 10 points between fresh readings |
| `week.reset_at` | number, `resets_at` or `weekly_reset_ts` |
| `week.burn_per_day`, `week.projected` | numbers or null, parsed from the estimate line by `hub_digest.parse_budget` |
| `spend.hub_usd`, `spend.lanes` | `[{name, usd, families}]` top 5, `spend.total_usd` |
| `spend.ingested_at` | number, the age of the ledger the numbers came from |
| `console` | `{ok, status_word, as_of}` from the last line of `~/.claude/state/console-probe.log` (one line per daily run, written by `console_probe_watch.py`; the line's own time is `as_of`, past 36 hours it is STALE); null when there is no log |

A reading with no file is `{source, percent: null, as_of: null}` and renders "no reading", never zero.

## Card

| Field | Type |
|---|---|
| `board`, `id` | int |
| `title` | string, scrubbed and cut by `hub_digest.plain_title` |
| `stack` | string |
| `changed` | `YYYY-MM-DD` |
| `read_at` | number, the board's `t` in the cache |
| `punch` | `null` (never read), `[]` (no section), or `[{owner, text, done}]` |
| `lanes` | string[], the names of the lanes whose files name this card |
| `due` | `YYYY-MM-DD` or empty, the card's due day from the Deck cache |
| `waiting_stack` | bool, the card sits in a stack whose name starts with Waiting |

`owner` is the word before the colon in a step ("Ours", "Greg", "William"), lower-cased for sorting; ours sort first.

## Intake (`intake`)

The factory's input, kept apart from the dials. Built by `lane_board_intake.py` from the one rule file `lane_board_priorities.json`.

| Field | Type |
|---|---|
| `slots`, `working`, `ready_client`, `opening` | ints; `opening` = max(0, slots − working − ready tickets of the flags in `fills`) |
| `fills` | flag names that fill a slot (rule file `fills_slots`, default P0, P1, P2, P4) |
| `flags` | `{P0..P4: meaning}` from the rule file |
| `counts` | `{P0..P4: {all, ready}}`, always the full totals |
| `sources` | `[{key, name, count, as_of, age_limit_s, client, what}]`; `count` is null when the read failed |
| `tickets` | up to 40 per flag, sorted by flag, soonest date, oldest: `{id, source, ref, title, url, flag, ready, waiting_on, age_days, due, due_in, why}` |
| `tickets_total` | all tickets before the per-flag cap |
| `next_jobs` | string[] | up to `slots - working` ready tickets in `sort_key` order, each formatted `P2 harmonic-egg #NNN title`; also printed by `lane_board_intake.py start-list` |

Flags: P0 outage, data loss or security label; P1 client work dated inside `soon_days`; P2 other client work; P3 client work waiting on a person (`waiting_on` says who); P4 non-client work. The outside read is `gh api repos/<repo>/issues`, hourly, in the cache under `intake`; a failed read keeps the last good list with its old `as_of` and adds a problem line.

## Cache (`cache.json`, private)

```text
{ "lanes": { "<name>": { "fp": "<fingerprint>", "record": {...}, "recycle": {"row": "<row hash>", "k": 120} } },
  "gauges": { "statusline": {"mtime": ..., "reading": {...}}, "calibration": {...}, "estimate": {...} },
  "spend": { "at": ..., "ingested_at": ..., "json": {...} },
  "cards": { "mtime": ..., "list": [...] },
  "model_hash": "<sha256>", "last_write": ..., "last_tick": ... }
```

A cache that fails to parse is treated as empty and rebuilt; it is never trusted over the sources.

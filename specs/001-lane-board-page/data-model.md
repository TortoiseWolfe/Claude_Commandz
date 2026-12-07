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
| `gauges` | Gauges | see below |
| `cards` | Card[] | open cards assigned to the Deck user, boards 2, 8, 11 and 12 |
| `problems` | string[] | one short line per failed source; never carries card or lane text |

## Lane

| Field | Type | Source (plan.md row) |
|---|---|---|
| `name` | string | window name (1) |
| `repo` | string | last path part of the index row's `dir` (1) |
| `engine` | `claude` or a headless engine name | `brief` (2) |
| `model` | string | index row (5) |
| `group` | `waiting`, `failed`, `working`, `idle` | derived from `state`, `line1_word`, `waits_on` |
| `state` | `working`, `idle`, `error`, `dialog`, `no window`, `done`, `exitN` | `brief` (2) |
| `report_line1` | string | cut to the `hub_digest.one_line` limit (3) |
| `report_time` | number or null | report mtime (3) |
| `report_verdict` | `written`, `stale`, `not yet` | `brief` (2) |
| `waits_on` | `jonathan`, `window`, `blocker`, empty | `line1_reading` (3) |
| `later_date_flag` | bool | `hub_digest.later_date` (3) |
| `context_k`, `recycle_k` | number or null | (4) |
| `cards` | int[] | `card_numbers` (6) |
| `fingerprint` | string | the cache key; not rendered |

**Group rule** (first match wins): `dialog` state, or `line1_word` of STEP-FOR-JONATHAN or QUESTION, or `waits_on` equal to
`jonathan` → `waiting`; `error`, `exitN` with N not 0, `no window` with no report, or a `BLOCKED` word → `failed`;
`working` → `working`; everything else → `idle`. A report written after any failure still wins because `brief` reads it live.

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

`owner` is the word before the colon in a step ("Ours", "Greg", "William"), lower-cased for sorting; ours sort first.

## Cache (`cache.json`, private)

```text
{ "lanes": { "<name>": { "fp": "<fingerprint>", "record": {...}, "recycle": {"row": "<row hash>", "k": 120} } },
  "gauges": { "statusline": {"mtime": ..., "reading": {...}}, "calibration": {...}, "estimate": {...} },
  "spend": { "at": ..., "ingested_at": ..., "json": {...} },
  "cards": { "mtime": ..., "list": [...] },
  "model_hash": "<sha256>", "last_write": ..., "last_tick": ... }
```

A cache that fails to parse is treated as empty and rebuilt; it is never trusted over the sources.

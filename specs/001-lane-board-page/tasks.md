# Tasks: Lane board page

**Input**: design documents in `specs/001-lane-board-page/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/board-model.md
**Tests**: required. Each test task comes before the code task it covers and must fail first.
**Paths**: all under `global/.claude/scripts/` unless a full path is given. Tests under `global/.claude/scripts/tests/`.

Format: `[ID] [P?] [Story] description` where `[P]` means it can run in parallel (different files, no dependency).

## Phase 1: Setup

- [ ] T001 Create `tests/fixtures/lane_board/` with an invented fleet: 8 lane folders (waiting on a dialog, step for the
      owner, failed, working, idle, headless done, headless exit 1, a lane missing from the index), an `index.tsv`,
      invented card ids and titles, three gauge readings of different ages, a Deck listing with one punch section.
      No real lane, person, card or address anywhere.
- [ ] T002 [P] Add `tests/lane_board_common.py`: a fake `tmux` script written to a temp folder and put first on PATH (answers
      `list-windows`, `display`, `capture-pane` from fixture files and counts its calls into a file), a fake clock, an
      empty-HOME fixture, and a call counter for `lane_spend.py` and `deck_board.py` stand-ins.

## Phase 2: Foundational (blocks every story)

These three are small, behavior-preserving changes in the files that already own the rule (FR-011).

- [ ] T003 [P] Test `lane_brief.brief(light=True)` in `tests/test_lane_brief.py`: same `status`, `dialog`, `report`,
      `context_k`, `recycle_k` as `light=False` on the same fake tmux; one `capture-pane` call instead of three;
      `light=False` output unchanged.
- [ ] T004 Implement `light` in `lane_brief.py` `brief()` (depends on T003).
- [ ] T005 [P] Test `hub_digest.lane_cards(dir)` and `hub_digest.parse_budget(line)` in `tests/test_hub_digest.py`: the
      existing `lane_card_times` cases still pass unchanged; `parse_budget` reads the shapes `budget_headline` makes,
      including the STALE-prefixed form, and returns `None` for anything else.
- [ ] T006 Extract `lane_cards` out of `lane_card_times` and add `parse_budget` in `hub_digest.py` (depends on T005).
- [ ] T007 [P] Test `deck_board.py --punch` in `tests/test_deck_board.py`: section with a ticked and
      an open step, no section, a heading that only looks like one, member text after the section is not shown;
      output without the flag identical to today's.
- [ ] T008 Implement `--punch` in `deck_board.py` and keep `meta[id]["punch"]` in `hub_digest.deck_read_dues` and the cache
      (an old cache entry without it reads as "never read"); depends on T007.

**Checkpoint**: the three readers answer; `test_hub_digest.py`, `test_lane_brief.py` and the deck test are green.

## Phase 3: User Story 1 - Who needs me, and what is moving (P1) 🎯 MVP

- [ ] T009 [US1] Test in `tests/test_lane_board.py`: group order (waiting, failed, working, idle) and newest-first inside a
      group; a lane the fake dispatcher state marks failed but whose report was written shows idle; a held dialog is
      "waiting" and the fake tmux log shows no `send-keys`; "91K of 120K" and the 80 percent warning; `later_date_flag`;
      the missing-index lane shows "unknown lane"; a headless exit 1 is failed.
- [ ] T010 [US1] Create `lane_board.py` with `collect_lanes()`: one `list-windows`, join to the newest index row per name, call
      `lane_brief.brief(light=True)`, `lane_cards`, `hub_digest.report_first_line` and `later_date`; the group rule from
      data-model.md. No cache yet (depends on T004, T006, T009).
- [ ] T011 [US1] Add `render_html(model)` for the lanes section only: two-layer `<details>`, escape function, the CSP meta,
      the model JSON block with `<` escaped, the 60 second meta refresh, the age elements. Test that markup in a
      lane's report line (`<script>`, `</script>`, a quote) comes out inert.

**Checkpoint**: `lane_board.py tick --full --out-dir X` makes a page of lanes that matches `lane.sh --status` on the fixture.

## Phase 4: User Story 2 - Gauges I can trust (P1)

- [ ] T012 [P] [US2] Test in `tests/test_lane_board.py`: the headline is the statusline reading with its age; stale limits
      (30 minutes, 26 hours, 90 minutes); a gap over 10 points shows `disagree`; a missing file is "no reading" and never
      zero; a half-written JSON file is "no reading"; the reset in Eastern and days left from `resets_at`; burn and
      projection from `parse_budget`; "no spend recorded today"; a gauge cannot render without an age (SC-003).
- [ ] T013 [US2] Implement `collect_gauges()` and the gauges section (depends on T006, T011, T012). Spend runs
      `lane_spend.py --json --no-ingest --top 5` at most every 5 minutes and with ingest on `--full`, stamping
      `ingested_at`. The Console line reads the last line of `console-probe.log`.

## Phase 5: User Story 4 - Cheap enough to run every minute (P1)

- [ ] T014 [US4] Test in `tests/test_lane_board_flow.py`, one test for each row of the plan.md data-flow table: with nothing
      changed the second tick makes zero `brief` calls, zero `deck_board` and `lane_spend` calls (the fake's counters),
      and the HTML is byte-identical and not rewritten; touching one lane's report re-reads only that lane; a window
      whose `window_activity` moved re-reads only that lane; a changed index row re-runs `--recycle-point` once; a
      changed `index.tsv` with no lane change makes no `brief` call; `tick --full` ignores every cache.
- [ ] T015 [US4] Add `cache.json` handling: per-source fingerprints from the data-flow table, atomic writes, a corrupt cache
      treated as empty (depends on T010, T013, T014).
- [ ] T016 [US4] Test then implement the tick envelope: flock on `lane-board/lock` (a second tick exits 0), the 55 second
      throttle, `--lane NAME` skipping it, a tick killed mid-write leaving the old `board.html` whole, `LANE_BOARD_OFF=1`,
      files mode 0600, and a quiet-tick time budget under 1 second on the 50-lane fixture (depends on T015).
- [ ] T017 [US4] Add the in-page script and the `#stopped` banner (hidden under 600 seconds from `checked_at`) and test
      it with a small DOM-free check of the embedded script text and the `data-t` attributes.

## Phase 6: User Story 3 - My cards and their punch lists (P2)

- [ ] T018 [P] [US3] Test: cards from the fake cache grouped by board; punch steps with owner and tick, ours first;
      "no punch list yet" for `[]`; "not read yet" for `null`; a card named by a lane links both ways; a Deck failure keeps
      the last cards with their age and a "Deck read failed" problem line; a card title with markup is inert.
- [ ] T019 [US3] Implement `collect_cards()` reading `deck-cards-cache.json` through `hub_digest`'s own cache reader (never a
      network call), the cards section, and the "Needs you" rule that a card whose first open step is ours is listed there
      (depends on T008, T010, T018).
- [ ] T020 [US3] Implement `lane_board.py deck-refresh [BOARD...]` and test that it zeroes only those boards' cache times, calls
      `hub_digest.deck_cards` once for each, and then ticks.

## Phase 7: Wiring and install

- [ ] T021 Add the tick call to `lane_watch.sh`: in the poll loop, `timeout 20 python3 "$here/lane_board.py" tick`
      backgrounded with descriptors closed, never failing the loop; and `tick --lane NAME` where it already wakes on a
      report, a dialog or a failure. Extend `tests/test_lane_watch.sh` (or add `test_lane_watch_board.sh`) with a fake
      `lane_board.py` that records its arguments. Stage the live copy as `.new` and rename (the header of that file says so).
- [ ] T022 [P] Add `lane_board.py tick --full` after `build_digest` in `openclaw_status_refresh.sh`, in both the other-machine
      and NX-01 branches, never failing the refresh; extend `tests/test_status_refresh_machine.sh`.
- [ ] T023 [P] Add the `open` and `model` commands and a header block in `lane_board.py` that the tools catalog reads (a
      "Use when:" line), then run `tools_catalog.py` against the repo copy to see the entry appear.
- [ ] T024 Add the one comment line for `lane_board.py` to the refresh list in `CLAUDE.md` (what it is, the tests, "edit the
      repo copy, then install with install_scripts.py") and a row in `README.md` if it lists scripts.

## Phase 8: Polish and proof

- [ ] T025 [P] Privacy test in `tests/test_lane_board.py`: the script and its tests contain no email address, no `/repos/`
      path beyond the generic hub paths, no token pattern; the repo's `guards` workflow passes.
- [ ] T026 [P] Real-machine measurement, recorded in the implementation pull request (not a CI test): run `tick --full` and
      then a quiet tick on the real machine into a scratch folder; record both times (SC-001, SC-002) and that the states
      match `lane.sh --status` (SC-004).
- [ ] T027 Run the whole script suite through `docker_tests.sh` where it can and read CI for the rest; CI green with nothing
      skipped (the workflow fails on a skip).
- [ ] T028 A person installs with `install_scripts.py` (quickstart.md), runs one `tick --full`, opens the page, and the hub reads back
      the proof lines: page path and size, quiet-tick seconds, the list of lanes against `lane.sh --status`.
- [ ] T029 File the follow-up ticket from research.md D1: clear the dispatcher's `failed` flag when the lane writes a report.

## Dependencies and order

```text
T001, T002 → everything
T003→T004   T005→T006   T007→T008          (Phase 2, three independent pairs)
T004,T006,T009 → T010 → T011 → T013 (with T012) → T015 (with T014) → T016 → T017
T008,T010,T018 → T019 → T020
T016 → T021, T022 (T023, T024 any time after T010) → T025..T027 → T028 → T029
```

**MVP**: Phases 1 to 3 plus T015 and T016 give a working lanes page that is cheap to run. The gauges (Phase 4) come next
because a stale number misled the hub on 6 Dec; the cards (Phase 6) come last because they need the one new Deck output.

## Parallel example

```text
Together after T002:  T003, T005, T007        (three test files, three readers)
Together after T011:  T012, T018              (gauge tests and card tests)
```

#!/usr/bin/env bash
# muse_poll_record.sh deadline (spec test 10): add writes the row and the "Job: DEADLINE <id> ..." line in one call, a duplicate id is
# refused, and set <id> state done hides the row from list and ticks its Job line. Scratch folder only; the live list is never touched.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
REC=$(cd -- "$(dirname -- "$0")/.." && pwd)/muse_poll_record.sh
TMP=$(mktemp -d); trap 'rm -rf -- "$TMP"' EXIT
export MUSE_STATE=$TMP HUB_INBOX=$TMP/hub-inbox.md DEADLINES_FILE=$TMP/deadlines.tsv
ok() { [[ "$2" == "$3" ]] && printf 'PASS: %s\n' "$1" || { printf 'FAIL: %s (expected %s, got %s)\n' "$1" "$2" "$3" >&2; exit 1; }; }
: >"$HUB_INBOX"

# 1. add writes the row and queues the Job line in one call.
out=$(bash "$REC" deadline add hack-r1 "2026-11-30T13:29-05:00" "Hack4Hack round 1" hackathon runit-demo "Lane films the demo" "Hatch note r-1")
ok 'add says what it added' 'added hack-r1' "$out"
ok 'the row is in the list' 2 "$(wc -l <"$DEADLINES_FILE" | tr -d ' ')"
ok 'the row says open' 1 "$(grep -c $'\topen\t' "$DEADLINES_FILE")"
ok 'one Job line was queued' 1 "$(grep -c '^- \[ \] [0-9-]* [0-9:]* | Job: DEADLINE hack-r1 due Mon 30 Nov 1:29 PM ET: Hack4Hack round 1 | next: Lane films the demo | owner: runit-demo$' "$HUB_INBOX")"

# 2. a duplicate id is refused and writes nothing more.
rc=0; bash "$REC" deadline add hack-r1 "2026-12-01T10:00-05:00" "Again" contest Jonathan "step" "src" 2>/dev/null || rc=$?
ok 'duplicate id refused' 1 "$rc"
ok 'still one row' 2 "$(wc -l <"$DEADLINES_FILE" | tr -d ' ')"
ok 'still one Job line' 1 "$(grep -c 'Job: DEADLINE' "$HUB_INBOX")"

# 3. a date that does not read, and an undated row with no check-by, are refused.
rc=0; bash "$REC" deadline add bad-1 "tomorrow" "N" contest Jonathan "s" "src" 2>/dev/null || rc=$?
ok 'unreadable date refused' 1 "$rc"
rc=0; bash "$REC" deadline add bad-2 "-" "N" contest Jonathan "s" "src" 2>/dev/null || rc=$?
ok 'undated row without --check-by refused' 1 "$rc"
ok 'nothing more queued' 1 "$(grep -c 'Job: DEADLINE' "$HUB_INBOX")"

# 4. an undated row with --check-by is accepted.
bash "$REC" deadline add undated-1 "-" "Hog Ball Kickstarter" campaign Jonathan "Launch waits on the beta" "inbox" --check-by 2026-12-07 >/dev/null
ok 'undated Job line says when to look again' 1 "$(grep -c 'Job: DEADLINE undated-1 due (no date yet; look again Mon 7 Dec)' "$HUB_INBOX")"

# 5. list shows open rows; set owner changes one field; set state done hides the row and ticks its Job line.
ok 'list shows both open rows' 2 "$(bash "$REC" deadline list | wc -l | tr -d ' ')"
bash "$REC" deadline set hack-r1 owner Jonathan >/dev/null
ok 'owner changed' 1 "$(grep -c $'\tJonathan\tLane films the demo' "$DEADLINES_FILE")"
bash "$REC" deadline set hack-r1 state done >/dev/null
ok 'a done row is hidden from list' 0 "$(bash "$REC" deadline list | grep -c '^hack-r1' || true)"
ok 'list --all still shows it' 1 "$(bash "$REC" deadline list --all | grep -c '^hack-r1')"
ok 'its Job line is ticked' 1 "$(grep -c '^- \[x\] .*Job: DEADLINE hack-r1 due' "$HUB_INBOX")"
ok 'the other Job line is still open' 1 "$(grep -c '^- \[ \] .*Job: DEADLINE undated-1' "$HUB_INBOX")"
rc=0; bash "$REC" deadline set hack-r1 state finished 2>/dev/null || rc=$?
ok 'a state that is not open, done or dropped is refused' 1 "$rc"

# 6. a bare "deadline" or an unknown sub-command prints the usage and fails.
rc=0; bash "$REC" deadline 2>/dev/null || rc=$?
ok 'usage exit' 2 "$rc"

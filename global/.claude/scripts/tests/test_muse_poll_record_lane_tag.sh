#!/usr/bin/env bash
# Claude_Commandz issue 19: a Job line a lane queues carries the lane's name ("Job: [lane NAME] ...") so notes_ledger.py can tell, once the lane's
# report says it is finished, that the line is done. The hub (no AFA_LANE_NAME) and every other owner prefix are unchanged. Scratch folder only.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
REC=$(cd -- "$(dirname -- "$0")/.." && pwd)/muse_poll_record.sh
TMP=$(mktemp -d); trap 'rm -rf -- "$TMP"' EXIT
export MUSE_STATE=$TMP HUB_INBOX=$TMP/hub-inbox.md
ok() { [[ "$2" == "$3" ]] && printf 'PASS: %s\n' "$1" || { printf 'FAIL: %s (expected %s, got %s)\n' "$1" "$2" "$3" >&2; exit 1; }; }
tail_of() { sed -n '$p' "$HUB_INBOX" | sed 's/^- \[ \] [0-9-]* [0-9:]* | //'; }

# 1. a lane's Job line is tagged right after the prefix.
: >"$HUB_INBOX"
AFA_LANE_NAME=2026-01-02-made-up-lane bash "$REC" inbox "Job: rerun the made-up check" >/dev/null
ok 'lane Job line is tagged' 'Job: [lane 2026-01-02-made-up-lane] rerun the made-up check' "$(tail_of)"

# 2. the hub (no lane name) writes the line as typed.
: >"$HUB_INBOX"
env -u AFA_LANE_NAME bash "$REC" inbox "Job: rerun the made-up check" >/dev/null
ok 'hub Job line is unchanged' 'Job: rerun the made-up check' "$(tail_of)"

# 3. a line that already names a lane is not tagged twice.
: >"$HUB_INBOX"
AFA_LANE_NAME=2026-01-02-made-up-lane bash "$REC" inbox "Job: lane other-lane-x should rerun it" >/dev/null
ok 'a named lane is kept, not doubled' 'Job: lane other-lane-x should rerun it' "$(tail_of)"

# 4. only Job lines are tagged.
: >"$HUB_INBOX"
AFA_LANE_NAME=2026-01-02-made-up-lane bash "$REC" inbox "Question: is the made-up thing wanted?" >/dev/null
ok 'a question is unchanged' 'Question: is the made-up thing wanted?' "$(tail_of)"

# 5. a lane name that is not plain letters, digits, dash or underscore is never written into the board.
: >"$HUB_INBOX"
AFA_LANE_NAME='bad name | x' bash "$REC" inbox "Job: rerun the made-up check" >/dev/null
ok 'an odd lane name is ignored' 'Job: rerun the made-up check' "$(tail_of)"

# 6. the tag goes at the front, so the repeat check on a trailing note id still works.
: >"$HUB_INBOX"
AFA_LANE_NAME=2026-01-02-made-up-lane bash "$REC" inbox "Job: made-up | detail | r-7777777777" >/dev/null
out=$(AFA_LANE_NAME=2026-01-02-made-up-lane bash "$REC" inbox "Job: made-up | detail | r-7777777777")
ok 'a repeated note id is still caught' 'already queued: r-7777777777' "$out"
ok 'one line' 1 "$(grep -c 'r-7777777777' "$HUB_INBOX")"

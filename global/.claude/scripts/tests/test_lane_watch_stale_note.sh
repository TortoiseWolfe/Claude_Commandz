#!/usr/bin/env bash
# Tests for lane_watch.sh stale_note: it reads all of lane.sh --status to the end, so lane.sh is never cut off by a closed pipe.
# A stale_note whose awk quit at the first match closed the pipe while lane.sh was still writing; lane.sh died of SIGPIPE (status 141) and, under
# "set -o pipefail", the caller's assignment failed and the whole script stopped without a word (test_lane_watch.sh, after "named lanes", on a busy runner).
# The fake lane.sh here writes its stale note, waits until the reader has had every chance to quit, then writes the rest: the old code fails every time.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

fake_dir="$TMP/stale-note"; mkdir -p "$fake_dir"
cat > "$fake_dir/lane.sh" <<'SH'
#!/usr/bin/env bash
echo "told  report:stale idle    ✻ Worked for 3m"
echo "    report stale: the lane got input after report.md was written; the report is not its last word"
sleep 1
echo "    dir:/x model:sonnet"
echo "calm  report:yes idle    done"
SH
chmod +x "$fake_dir/lane.sh"

rc=0; note=$(lane_sh="$fake_dir/lane.sh"; stale_note told) || rc=$?
if [ "$rc" = 0 ] && [ "$note" = "report stale: the lane got input after report.md was written; the report is not its last word" ]; then
  echo "ok   stale_note gives the note and succeeds although lane.sh writes after the note"
else
  echo "FAIL stale_note with a late writer: rc=$rc note='$note'"; failures=$((failures + 1))
fi

rc=0; calm=$(lane_sh="$fake_dir/lane.sh"; stale_note calm) || rc=$?
if [ "$rc" = 0 ] && [ -z "$calm" ]; then
  echo "ok   a settled lane gets no note and no failure"
else
  echo "FAIL stale_note for a settled lane: rc=$rc note='$calm'"; failures=$((failures + 1))
fi

rc=0; none=$(lane_sh="$fake_dir/lane.sh"; stale_note nobody) || rc=$?
if [ "$rc" = 0 ] && [ -z "$none" ]; then
  echo "ok   a lane that is not listed gets no note and no failure"
else
  echo "FAIL stale_note for an unknown lane: rc=$rc note='$none'"; failures=$((failures + 1))
fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch stale_note tests passed"

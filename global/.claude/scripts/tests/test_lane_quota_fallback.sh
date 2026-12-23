#!/usr/bin/env bash
# Tests for lane_quota_fallback.sh (OpenCode out of free quota on every provider: the lane goes on, on Claude Sonnet). A fake lane.sh stands in for
# the real one (it records its arguments and can be told to fail), so nothing starts a window and no API is called.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane_quota_fallback.sh"
LANE_SH_REAL="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-quotafb.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
export LANE_QUOTA_FALLBACK_DELAY=0

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_lacks() { case "$1" in *"$2"*) fail "$3 (found: $2; got: $1)" ;; *) ok ;; esac; }

# the fake lane.sh: logs every call; FAKE_DRY_FAIL=1 fails the dry run, FAKE_START_FAIL=1 fails the real start
FAKE="$TMP/fake-lane.sh"
cat >"$FAKE" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"$FAKE_CALLS"
case "$1" in
  --dry-run) [ "${FAKE_DRY_FAIL:-0}" = 1 ] && { echo "claude is blocked for 900 more seconds" >&2; exit 4; }
             echo "would run: --restart --engine claude $3"; exit 0 ;;
esac
[ "${FAKE_START_FAIL:-0}" = 1 ] && { echo "could not open the window" >&2; exit 1; }
exit 0
EOF
export LANE_QUOTA_FALLBACK_LANE_SH="$FAKE"

LINE="opencode: free quota exhausted on every provider (google/gemini-3-flash-preview openrouter/nvidia/nemotron:free opencode/big-pickle)"
newlane() {  # <report line 1 or ->  <out.log text or ->
  HAND="$(mktemp -d "$TMP/hand.XXXXXX")"; FAKE_CALLS="$HAND/calls"; export FAKE_CALLS; : >"$FAKE_CALLS"
  [ "$1" = - ] || printf '%s\nmore\n' "$1" >"$HAND/report.md"
  [ "$2" = - ] || printf 'work\n%s\nexit 75\n' "$2" >"$HAND/out.log"
}
run() { set +e; RUN_OUT="$(bash "$SCRIPT" alpha "$HAND" "$1" 2>&1)"; RUN_RC=$?; set -e; sleep 1; }  # the restart is detached: let it finish
FAILED75="FAILED | opencode exit 75 | free quota exhausted on every provider (a b c)"

# 1. rc 75 + the line + opencode's own FAILED report: line 1 becomes WORKING, the sentence is in out.log and the window, the restart ran, the rest of the report is kept.
newlane "$FAILED75" "$LINE"
run 75
[ "$RUN_RC" = 0 ] || fail "exit $RUN_RC"; ok
assert_contains "$(head -n 1 "$HAND/report.md")" "WORKING | engine switch: opencode is out of free quota on every provider (google/gemini-3-flash-preview openrouter/nvidia/nemotron:free opencode/big-pickle); this lane continues on Claude Sonnet" "line 1"
[ "$(sed -n 2p "$HAND/report.md")" = more ] || fail "the rest of the report was not kept"; ok
assert_contains "$RUN_OUT" "engine switch: opencode is out of free quota" "the window line"
assert_contains "$(cat "$HAND/out.log")" "engine switch: opencode is out of free quota" "out.log line"
assert_contains "$(cat "$FAKE_CALLS")" "--dry-run --next-engine alpha" "dry run first"
assert_contains "$(cat "$FAKE_CALLS")" "--next-engine alpha" "restart"
[ "$(wc -l <"$FAKE_CALLS")" = 2 ] || fail "expected a dry run and one start, got: $(cat "$FAKE_CALLS")"; ok

# 2. does not act on rc 0, rc 1, rc 70, or rc 75 with no quota line.
for rc in 0 1 70; do
  newlane "$FAILED75" "$LINE"; run "$rc"
  [ -z "$RUN_OUT" ] || fail "rc $rc printed: $RUN_OUT"; ok
  [ ! -s "$FAKE_CALLS" ] || fail "rc $rc called lane.sh"; ok
  assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75" "rc $rc report untouched"
done
newlane "$FAILED75" "opencode: some other failure"; run 75
[ ! -s "$FAKE_CALLS" ] || fail "no quota line but lane.sh was called"; ok
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75" "no-line report untouched"
newlane "$FAILED75" -; run 75
[ ! -s "$FAKE_CALLS" ] || fail "no out.log but lane.sh was called"; ok

# 3. a report the lane wrote itself is never replaced (the restart still goes ahead: the quota line is the engine's own).
newlane "DONE | items 1 | my own report" "$LINE"; run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "DONE | items 1 | my own report" "own report kept"
assert_contains "$(cat "$FAKE_CALLS")" "--next-engine alpha" "restart with an own report"

# 4. no report at all: none is created, the restart still goes ahead.
newlane - "$LINE"; run 75
[ ! -e "$HAND/report.md" ] || fail "a report was created"; ok
assert_contains "$(cat "$FAKE_CALLS")" "--next-engine alpha" "restart with no report"

# 5. the off switch.
newlane "$FAILED75" "$LINE"; set +e; LANE_QUOTA_FALLBACK=off bash "$SCRIPT" alpha "$HAND" 75 >/dev/null 2>&1; set -e; sleep 1
[ ! -s "$FAKE_CALLS" ] || fail "off switch ignored"; ok
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75" "off: report untouched"

# 6. the dry run fails (Claude blocked): report stays FAILED and says why, no start.
newlane "$FAILED75" "$LINE"; FAKE_DRY_FAIL=1 run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | free quota exhausted on every provider (google/gemini-3-flash-preview" "dry-run failure keeps FAILED"
assert_contains "$(head -n 1 "$HAND/report.md")" "cannot start: claude is blocked for 900 more seconds" "dry-run failure says why"
[ "$(wc -l <"$FAKE_CALLS")" = 1 ] || fail "a start followed a failed dry run"; ok

# 6b. issue 542: opencode_lane.sh ends with "no free model started" when every model died at its start (not a quota problem): the same fall-back, its own words.
NOSTART="opencode: no free model started (g r z); failed at start or recorded as failed: g r z"
NOSTART75="FAILED | opencode exit 75 | no free model started (g r z); failed at start: g r z"
newlane "$NOSTART75" "$NOSTART"; run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "WORKING | engine switch: opencode could not start a free model (g r z); this lane continues on Claude Sonnet" "dead-start line 1"
assert_lacks "$(head -n 1 "$HAND/report.md")" "out of free quota" "a dead model is not called a quota problem"
assert_contains "$(cat "$HAND/out.log")" "engine switch: opencode could not start a free model" "dead-start out.log line"
assert_contains "$(cat "$FAKE_CALLS")" "--next-engine alpha" "dead-start restart"
newlane "$NOSTART75" "$NOSTART"; FAKE_DRY_FAIL=1 run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | no free model started (g r z)" "dead-start dry-run failure keeps its own FAILED words"
assert_contains "$(head -n 1 "$HAND/report.md")" "cannot start: claude is blocked for 900 more seconds" "dead-start dry-run failure says why"
newlane "$NOSTART75" "$NOSTART"; FAKE_START_FAIL=1 run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | no free model started (g r z)" "dead-start failed start restores FAILED"
assert_contains "$(head -n 1 "$HAND/report.md")" "did not start: could not open the window" "dead-start failed start says why"
newlane "WORKING | engine switch: opencode could not start a free model (x); this lane continues on Claude Sonnet" "$NOSTART"
bash "$SCRIPT" --put-failed "$HAND" "later"
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | later" "restore over our own dead-start line"

# 7. the dry run is fine but the real start fails: the FAILED line is put back over our WORKING line.
newlane "$FAILED75" "$LINE"; FAKE_START_FAIL=1 run 75
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | free quota exhausted on every provider" "failed start restores FAILED"
assert_contains "$(head -n 1 "$HAND/report.md")" "did not start: could not open the window" "failed start says why"
[ "$(sed -n 2p "$HAND/report.md")" = more ] || fail "rest of report lost on restore"; ok
# ...and a report the new lane has already rewritten is not touched by the restore
newlane "WORKING | engine switch: opencode is out of free quota on every provider (x); this lane continues on Claude Sonnet" "$LINE"
bash "$SCRIPT" --put-failed "$HAND" "later"
assert_contains "$(head -n 1 "$HAND/report.md")" "FAILED | opencode exit 75 | later" "restore over our own line"
printf 'WORKING | the new lane is on it\n' >"$HAND/report.md"
bash "$SCRIPT" --put-failed "$HAND" "later"
assert_contains "$(head -n 1 "$HAND/report.md")" "the new lane is on it" "restore never touches a line the new lane wrote"

# 8. lane.sh wires it in for opencode only, and the header says so.
n="$(grep -c 'lane_quota_fallback.sh' "$LANE_SH_REAL")"
[ "$n" -ge 3 ] || fail "lane.sh does not call lane_quota_fallback.sh (found $n mentions)"; ok
grep -q '\[ "\$engine" != opencode \] || cmd' "$LANE_SH_REAL" || fail "lane.sh call is not limited to opencode"; ok

echo "all ok ($checks checks)"

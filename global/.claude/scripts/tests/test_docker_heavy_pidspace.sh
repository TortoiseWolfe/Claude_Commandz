#!/usr/bin/env bash
# Tests for docker-heavy.sh when lanes run in separate process-id spaces (PR 595 review, 22 Dec 2026: the lane wrapper gives every engine its own
# process-id space with unshare --pid, so a /proc check read a job in another lane as dead: --list deleted its file, the wait queue skipped it,
# and --cancel would have signalled whatever process owns that number here). A stub docker stands in for the engine; nothing here touches the real one.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/docker-heavy.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dh-pidspace.XXXXXX")"
BIN="$TMP/bin"; HOME_T="$TMP/home"; ST="$TMP/st"
mkdir -p "$BIN" "$HOME_T" "$ST"
PIDS=()
cleanup_all() {
  local p; for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill -9 "$p" 2>/dev/null || true; done
  for f in "$ST"/run-*.pid; do [ -e "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; done
  rm -rf "$TMP"
}
trap cleanup_all EXIT

cat >"$BIN/docker" <<'STUB'
#!/usr/bin/env bash
# fake docker: version answers; run sleeps (and logs its arguments); ps and kill answer with nothing
case "$1" in
  version) echo 27.0.0 ;;
  run) printf '%s\n' "$*" >>"$FAKE_ST/run.log"; echo $$ >"$FAKE_ST/run-$$.pid"; exec sleep 60 ;;
esac
STUB
chmod +x "$BIN/docker"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
dh() { HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" bash "$SCRIPT" "$@"; }
dh_rc() { set +e; LAST_OUT="$(dh "$@" 2>&1)"; LAST_RC=$?; set -e; }
wait_for() { local i; for i in $(seq 1 150); do [ -e "$1" ] && return 0; sleep 0.1; done; return 1; }
wait_for_text() { local i; for i in $(seq 1 200); do grep -q "$2" "$1" 2>/dev/null && return 0; sleep 0.1; done; return 1; }

unshare -Urm --pid --fork --kill-child --mount-proc true 2>/dev/null || fail 'this machine cannot make a process-id space (unshare -Urm --pid --fork --mount-proc)'
JD="$HOME_T/.cache/docker-heavy/jobs"
cd "$TMP"

# A heavy job in the host's space holds the slot; a heavy job waiting in a process-id space of its own queues behind it.
# (started as plain commands, so $! is the script's own pid and the unshare pid, and a kill reaches the right process)
HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" bash "$SCRIPT" --tag holder -- docker run --rm img one >"$TMP/holder.out" 2>&1 &
HOLDER=$!; PIDS+=("$HOLDER")
wait_for "$HOME_T/.cache/docker-heavy/lock.holder" || fail "the first heavy job took the slot"
HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_ST="$ST" unshare -Urm --pid --fork --kill-child --mount-proc bash "$SCRIPT" --tag nsjob -- docker run --rm img two >"$TMP/nsjob.out" 2>&1 &
NSJOB=$!; PIDS+=("$NSJOB")
wait_for "$JD/nsjob.job" || fail "the job in another process-id space wrote its job file"; ok
sleep 0.5

# 1. --list sees it, and does not delete its file.
dh_rc --list
[ "$LAST_RC" = 0 ] || fail "--list exits 0, got $LAST_RC"; ok
case "$LAST_OUT" in *'waiting: nsjob (heavy slot)'*) ok ;; *) fail "--list shows a job waiting in another process-id space: $LAST_OUT" ;; esac
[ -e "$JD/nsjob.job" ] || fail "--list deleted the job file of a live job in another process-id space"; ok

# 2. The wait queue counts it: a newer job here has one job ahead of it, not none.
dh --tag newer -- docker run --rm img three >"$TMP/newer.out" 2>&1 &
NEWER=$!; PIDS+=("$NEWER")
wait_for_text "$TMP/newer.out" 'waiting for the heavy slot' || fail "the newer job reports it is waiting: $(cat "$TMP/newer.out")"
grep -q 'waiting for the heavy slot (1 ahead)' "$TMP/newer.out" || fail "the newer job counts the older waiter in another process-id space as ahead of it: $(cat "$TMP/newer.out")"; ok

# 3. --cancel never signals a job whose pid belongs to another space: it says so, leaves it running and keeps its file.
dh_rc --cancel nsjob
[ "$LAST_RC" = 1 ] || fail "--cancel of a job it cannot signal exits 1, got $LAST_RC: $LAST_OUT"; ok
case "$LAST_OUT" in *'another process-id space'*) ok ;; *) fail "--cancel explains why it did not stop the job: $LAST_OUT" ;; esac
kill -0 "$NSJOB" 2>/dev/null || fail "--cancel ended the job in another process-id space"; ok
[ -e "$JD/nsjob.job" ] || fail "--cancel deleted the job file of a live job"; ok

# 4. A job that is killed outright reads as dead at once, even though its docker child is still running (the child must not hold the lock).
kill -9 "$HOLDER"; wait "$HOLDER" 2>/dev/null || true
kill -0 "$(cat "$ST"/run-*.pid | head -1)" 2>/dev/null || fail "the holder's docker child should still be running after its script was killed"
dh_rc --list
[ ! -e "$JD/holder.job" ] || fail "a job killed with SIGKILL still reads as alive because its docker child holds the identity lock"; ok

# 5. A whole process-id space killed (the lane's engine gone): its job file is dropped by --list.
kill -9 "$NSJOB"; wait "$NSJOB" 2>/dev/null || true
sleep 0.5
dh_rc --list
[ ! -e "$JD/nsjob.job" ] || fail "--list keeps the job file of a process-id space that is gone"; ok

# 6. The header and the script say what the check is.
grep -q 'job_lock_held' "$SCRIPT" && grep -q 'another process-id space' "$SCRIPT" || fail "docker-heavy.sh explains the lock check"; ok

echo "ok - $checks checks passed"

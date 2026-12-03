#!/usr/bin/env bash
# Tests that docker-heavy.sh waits for the local Ollama model to unload when the machine is short of memory, and only then (2 Dec 2026: Ollama held
# qwen3:8b-ctx16k, 7.8 GB, while a real-game capture and render ran beside it: 1 GB free, swap full, load 54).
# A stub docker stands in for the engine, a stub curl for Ollama's /api/ps and a file for /proc/meminfo; nothing here touches the real ones.
# Usage: test_docker_heavy_ollama.sh [path/to/docker-heavy.sh]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="${1:-$(cd "$(dirname "$0")/.." && pwd -P)/docker-heavy.sh}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dh-ollama.XXXXXX")"
BIN="$TMP/bin"; ST="$TMP/st"
mkdir -p "$BIN" "$ST"
PIDS=()
cleanup_all() { local p; for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done; rm -rf "$TMP"; }
trap cleanup_all EXIT

cat >"$BIN/docker" <<'STUB'
#!/usr/bin/env bash
# fake docker: version answers; ps lists nothing (or, with --format, $FAKE_ST/ps.txt: name TAB docker-heavy label); stats prints $FAKE_ST/stats.txt (name TAB
# memory use); run logs its last argument to $FAKE_ST/order.log, then sleeps 1 second
case "$1" in
  version) echo 27.0.0 ;;
  ps) case " $* " in *" --format "*) cat "$FAKE_ST/ps.txt" 2>/dev/null || true ;; esac ;;
  stats) cat "$FAKE_ST/stats.txt" 2>/dev/null || true ;;
  run) for last; do :; done; echo "$last" >>"$FAKE_ST/order.log"; exec sleep 1 ;;
esac
STUB
cat >"$BIN/curl" <<'STUB'
#!/usr/bin/env bash
# fake curl for Ollama: prints $FAKE_ST/ps.json (what /api/ps would answer); "down" in that file means connection refused (curl exit 7)
if [ "$(cat "$FAKE_ST/ps.json" 2>/dev/null)" = down ]; then exit 7; fi
cat "$FAKE_ST/ps.json"
STUB
chmod +x "$BIN/docker" "$BIN/curl"

LOADED='{"models":[{"name":"qwen3:8b-ctx16k","model":"qwen3:8b-ctx16k","size":8374968320,"size_vram":0}]}'   # 7986 MB, as `ollama ps` shows 7.8 GB
NONE='{"models":[]}'

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
meminfo() { printf 'MemTotal:       24608000 kB\nMemFree:         1000000 kB\nMemAvailable:   %s kB\nSwapFree:             0 kB\n' "$(( $1 * 1024 ))" >"$ST/meminfo"; }
ran() { grep -qx "$1" "$ST/order.log"; }
wait_ran() { local _; for _ in $(seq 1 60); do ran "$1" && return 0; sleep 0.1; done; return 1; }
# start <name> <home> [flags before --] -- extra env words come from the caller's exports: one heavy or light job in the background
start() {
  local name=$1 home=$2; shift 2
  env HOME="$home" PATH="$BIN:$PATH" FAKE_ST="$ST" DOCKER_HEAVY_MEMINFO="$ST/meminfo" DOCKER_HEAVY_OLLAMA_POLL=1 "${EXTRA_ENV[@]}" \
    bash "$SCRIPT" "$@" --tag "$name" -- docker run --rm img "$name" >"$ST/$name.out" 2>&1 &
  PIDS+=($!); echo $! >"$ST/$name.pid"
}
finish() { rc=0; wait "$(cat "$ST/$1.pid")" || rc=$?; }
newhome() { H="$TMP/$1"; mkdir -p "$H"; : >"$ST/order.log"; }
cd "$TMP"
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=30)

# Case 1: no model loaded, little memory free: nothing to wait for, the job starts at once.
newhome h1; echo "$NONE" >"$ST/ps.json"; meminfo 800
start A "$H"; wait_ran A || fail "a job starts at once when no Ollama model is loaded: $(cat "$ST/A.out")"; ok
finish A; [ "$rc" = 0 ] || fail "A exits 0, got $rc"; ok
grep -q 'Ollama' "$ST/A.out" && fail "nothing about Ollama is printed when no model is loaded: $(cat "$ST/A.out")"; ok

# Case 2: a model is loaded and the available memory is below what the job may use (12g by default): the job waits, says why once, starts nothing
# while the model is loaded, and starts once the model has unloaded.
newhome h2; echo "$LOADED" >"$ST/ps.json"; meminfo 8100
start B "$H"
for _ in $(seq 1 30); do grep -q 'waiting for the Ollama model' "$ST/B.out" 2>/dev/null && break; sleep 0.1; done
grep -q 'waiting for the Ollama model to unload: it holds 7986 MB, 8100 MB of memory is available and this job may use 12288 MB plus a 3072 MB reserve (15360 MB)' "$ST/B.out" \
  || fail "the job says it waits for the model and why: $(cat "$ST/B.out")"; ok
sleep 2.5; ran B && fail "the job does not start while the model is loaded and memory is short"; ok
[ "$(grep -c 'waiting for the Ollama model' "$ST/B.out")" = 1 ] || fail "the waiting line is printed once: $(cat "$ST/B.out")"; ok
echo "$NONE" >"$ST/ps.json"; meminfo 14500
wait_ran B || fail "the job starts after the model has unloaded: $(cat "$ST/B.out")"; ok
finish B; [ "$rc" = 0 ] || fail "B exits 0, got $rc: $(cat "$ST/B.out")"; ok
grep -q 'Ollama memory is clear after' "$ST/B.out" || fail "the job says it is starting after the wait: $(cat "$ST/B.out")"; ok

# Case 3: the model never unloads: the wait runs out, nothing is started, the exit is 75 with a "gave up" line that says what to do, and the slot is free.
newhome h3; echo "$LOADED" >"$ST/ps.json"; meminfo 8100
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=3)
start C "$H"; finish C
[ "$rc" = 75 ] || fail "the job exits 75 when the model does not unload in time, got $rc: $(cat "$ST/C.out")"; ok
grep -q 'gave up: after 3 s Ollama still holds 7986 MB and only 8100 MB is available for a job that may use 12288 MB plus a 3072 MB reserve (15360 MB). Nothing was started' "$ST/C.out" \
  || fail "the give-up line names the numbers: $(cat "$ST/C.out")"; ok
ran C && fail "a job that gave up started nothing"; ok
[ ! -s "$H/.cache/docker-heavy/lock.holder" ] || fail "the slot's holder file is cleared when the job gives up"; ok
ls "$H/.cache/docker-heavy/jobs"/*.job >/dev/null 2>&1 && fail "the job file is removed when the job gives up"; ok

# Case 4: a model is loaded but the memory is there (available at least what the job may use): no wait.
newhome h4; echo "$LOADED" >"$ST/ps.json"; meminfo 20000
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=30)
start D "$H"; wait_ran D || fail "a job starts at once when a model is loaded but memory is plentiful: $(cat "$ST/D.out")"; ok
finish D; [ "$rc" = 0 ] || fail "D exits 0, got $rc"; ok

# Case 5: a light job (4g) with 8100 MB available fits beside the loaded model: no wait. --mem 12g on the same machine does wait (checked in case 2).
newhome h5; echo "$LOADED" >"$ST/ps.json"; meminfo 8100
start E "$H" --light; wait_ran E || fail "a light job fits beside the loaded model and starts at once: $(cat "$ST/E.out")"; ok
finish E; [ "$rc" = 0 ] || fail "E exits 0, got $rc"; ok

# Case 6: Ollama does not answer (connection refused) or /proc/meminfo cannot be read: counts as nothing to wait for, the job starts.
newhome h6; echo down >"$ST/ps.json"; meminfo 800
start F "$H"; wait_ran F || fail "a job starts when Ollama does not answer: $(cat "$ST/F.out")"; ok
finish F; [ "$rc" = 0 ] || fail "F exits 0, got $rc: $(cat "$ST/F.out")"; ok
newhome h6b; echo "$LOADED" >"$ST/ps.json"; rm -f "$ST/meminfo"
start G "$H"; wait_ran G || fail "a job starts when /proc/meminfo cannot be read: $(cat "$ST/G.out")"; ok
finish G; [ "$rc" = 0 ] || fail "G exits 0, got $rc: $(cat "$ST/G.out")"; ok

# Case 7: DOCKER_HEAVY_OLLAMA_WAIT=0 turns the check off: a loaded model and little memory still start at once.
newhome h7; echo "$LOADED" >"$ST/ps.json"; meminfo 800
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=0)
start I "$H"; wait_ran I || fail "DOCKER_HEAVY_OLLAMA_WAIT=0 skips the wait: $(cat "$ST/I.out")"; ok
finish I; [ "$rc" = 0 ] || fail "I exits 0, got $rc"; ok

# Case 8: a bad DOCKER_HEAVY_OLLAMA_WAIT is refused with exit 2 before anything starts.
newhome h8; echo "$NONE" >"$ST/ps.json"; meminfo 14500
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=soon)
start J "$H"; finish J
[ "$rc" = 2 ] || fail "a non-numeric DOCKER_HEAVY_OLLAMA_WAIT exits 2, got $rc: $(cat "$ST/J.out")"; ok
ran J && fail "a refused job starts nothing"; ok

# Case 9 (the headroom): a model is loaded and the available memory equals the job's cap (12288 MB) but not the cap plus the reserve kept for the rest of
# the machine (3072 MB by default, DOCKER_HEAVY_OLLAMA_RESERVE): the job waits, as on 1 Dec when 1 GB was left. It starts once the cap plus the reserve is free.
newhome h9; echo "$LOADED" >"$ST/ps.json"; meminfo 12400
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=30)
start K "$H"
for _ in $(seq 1 30); do grep -q 'waiting for the Ollama model' "$ST/K.out" 2>/dev/null && break; sleep 0.1; done
grep -q 'this job may use 12288 MB plus a 3072 MB reserve (15360 MB)' "$ST/K.out" || fail "a job waits when the cap fits but the reserve does not: $(cat "$ST/K.out")"; ok
sleep 2.5; ran K && fail "the job does not start with less than its cap plus the reserve free"; ok
meminfo 15400
wait_ran K || fail "the job starts once its cap plus the reserve is free: $(cat "$ST/K.out")"; ok
finish K; [ "$rc" = 0 ] || fail "K exits 0, got $rc"; ok
# the reserve can be changed, and 0 gives back the old rule
newhome h9b; echo "$LOADED" >"$ST/ps.json"; meminfo 12400
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=30 DOCKER_HEAVY_OLLAMA_RESERVE=0)
start L "$H"; wait_ran L || fail "DOCKER_HEAVY_OLLAMA_RESERVE=0 starts a job whose cap fits: $(cat "$ST/L.out")"; ok
finish L; [ "$rc" = 0 ] || fail "L exits 0, got $rc"; ok
newhome h9c; echo "$NONE" >"$ST/ps.json"; meminfo 14500
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_RESERVE=lots)
start M "$H"; finish M
[ "$rc" = 2 ] || fail "a non-numeric DOCKER_HEAVY_OLLAMA_RESERVE exits 2, got $rc: $(cat "$ST/M.out")"; ok

# Case 10 (a container outside the queue): on 1 Dec a real-game capture and a render ran with docker run and no docker-heavy.sh. A job that starts, and --list,
# name every running container of 2048 MB or more that does not carry the docker-heavy label, except the Ollama container; a labelled one and a small one are
# not named. The notice never stops the job.
newhome h10; echo "$NONE" >"$ST/ps.json"; meminfo 20000
printf 'game-capture\t\nsing-render\t\nqueued-job\tq1\nopenclaw-ollama\t\nredis\t\n' >"$ST/ps.txt"
printf 'game-capture\t6.25GiB / 22.5GiB\nsing-render\t3072MiB / 22.5GiB\nqueued-job\t9GiB / 12GiB\nopenclaw-ollama\t7.3GiB / 22.5GiB\nredis\t40MiB / 22.5GiB\n' >"$ST/stats.txt"
EXTRA_ENV=(DOCKER_HEAVY_OLLAMA_WAIT=30)
start N "$H"; wait_ran N || fail "a job starts when a container outside the queue runs: $(cat "$ST/N.out")"; ok
finish N; [ "$rc" = 0 ] || fail "N exits 0, got $rc: $(cat "$ST/N.out")"; ok
grep -q 'outside docker-heavy.sh: game-capture uses 6400 MB' "$ST/N.out" || fail "the job names the big container outside the queue: $(cat "$ST/N.out")"; ok
grep -q 'outside docker-heavy.sh: sing-render uses 3072 MB' "$ST/N.out" || fail "the job names the second one: $(cat "$ST/N.out")"; ok
grep -E 'queued-job|openclaw-ollama|redis' "$ST/N.out" && fail "a labelled, an Ollama and a small container are not named"; ok
list=$(env HOME="$H" PATH="$BIN:$PATH" FAKE_ST="$ST" bash "$SCRIPT" --list 2>&1)
printf '%s\n' "$list" | grep -q 'outside docker-heavy.sh: game-capture uses 6400 MB' || fail "--list names it too: $list"; ok
EXTRA_ENV=(DOCKER_HEAVY_OUTSIDE_MB=0)
newhome h10b; : >"$ST/order.log"
start O "$H"; wait_ran O || fail "a job starts with the outside check off"; ok
finish O; grep -q 'outside docker-heavy.sh' "$ST/O.out" && fail "DOCKER_HEAVY_OUTSIDE_MB=0 turns the notice off: $(cat "$ST/O.out")"; ok

echo "ok - $checks checks passed"

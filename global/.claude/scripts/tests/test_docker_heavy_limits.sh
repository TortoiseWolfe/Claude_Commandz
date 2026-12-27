#!/usr/bin/env bash
# Tests docker-heavy.sh's two limits: no job starts while C: is under the floor, and no job that builds starts while Docker's build
# cache is over the cap (27 Dec 2026: C: was at 5.3 GB). Stand-ins for docker and df; nothing here reads the real disk or engine.
# Usage: test_docker_heavy_limits.sh [path/to/docker-heavy.sh]
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="${1:-$(cd "$(dirname "$0")/.." && pwd -P)/docker-heavy.sh}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dh-limits.XXXXXX")"
BIN="$TMP/bin"; DISK="$TMP/disk"
mkdir -p "$BIN" "$DISK"
trap 'rm -rf "$TMP"' EXIT

cat >"$BIN/docker" <<'STUB'
#!/usr/bin/env bash
# fake docker: version answers; buildx du prints $FAKE_CACHE (empty: fails); anything that would start work is written to $FAKE_LOG
case "$1 ${2:-}" in
  "version "*) echo 29.1.5 ;;
  "ps "*|"stats "*|"volume ls"|"network ls") ;;
  "buildx du") [ -n "${FAKE_CACHE-}" ] || exit 1; printf 'ID\tRECLAIMABLE\tSIZE\nShared:\t\t1.0GB\nTotal:\t\t%s\n' "$FAKE_CACHE" ;;
  *) case " $* " in *" config "*) echo '{"name":"limits"}' ;; *) echo "$*" >>"$FAKE_LOG" ;; esac ;;
esac
STUB
cat >"$BIN/df" <<'STUB'
#!/usr/bin/env bash
# fake df: $FAKE_FREE_GB GB free on whatever is asked (empty: fails)
[ -n "${FAKE_FREE_GB-}" ] || exit 1
printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\nC:\\ 999999999 1 %s 1%% /mnt/c\n' $(( FAKE_FREE_GB * 1048576 ))
STUB
chmod +x "$BIN/docker" "$BIN/df"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; printf -- '--- output\n%s\n' "${out:-}" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
# run [VAR=value ...] -- docker ...: one job in its own HOME; sets rc, out and started (what reached the fake engine)
run() {
  local -a env_add=()
  while [ "$1" != -- ]; do env_add+=("$1"); shift; done
  shift
  local home; home=$(mktemp -d "$TMP/home.XXXXXX")
  : >"$TMP/log"
  rc=0
  out=$(env HOME="$home" PATH="$BIN:$PATH" FAKE_LOG="$TMP/log" DOCKER_HEAVY_OLLAMA_WAIT=0 DOCKER_HEAVY_C_PATH="$DISK" \
    FAKE_FREE_GB=200 FAKE_CACHE=1.777GB "${env_add[@]}" bash "$SCRIPT" --tag limits -- "$@" 2>&1) || rc=$?
  started=$(cat "$TMP/log")
  left=$(find "$home/.cache/docker-heavy/jobs" -name '*.made' -o -name '*.job' 2>/dev/null | wc -l)
}
refused() { # refused "what" "words the message must hold"
  [ "$rc" = 73 ] || fail "$1: exit 73, got $rc"; ok
  [ -z "$started" ] || fail "$1: nothing is started, got: $started"; ok
  grep -qF -- "$2" <<<"$out" || fail "$1: the message says '$2'"; ok
}
ran() { # ran "what"
  [ "$rc" = 0 ] || fail "$1: exit 0, got $rc"; ok
  [ -n "$started" ] || fail "$1: the job is started"; ok
}

# The C: floor
run FAKE_FREE_GB=10 -- docker run --rm img
refused "10 GB free under the default floor" "C: has 10 GB free, under the floor of 25 GB"
[ "$left" = 0 ] || fail "a refused job leaves no job file or record, found $left"; ok
run FAKE_FREE_GB=24 -- docker compose -p limits run --rm svc
refused "a compose job under the floor" "under the floor of 25 GB"
run FAKE_FREE_GB=25 -- docker run --rm img
ran "exactly the floor"
run FAKE_FREE_GB=30 DOCKER_HEAVY_C_FLOOR_GB=40 -- docker run --rm img
refused "a floor set higher" "under the floor of 40 GB"
run FAKE_FREE_GB=1 DOCKER_HEAVY_C_FLOOR_GB=0 -- docker run --rm img
ran "floor 0 turns the check off"
run FAKE_FREE_GB=1 DOCKER_HEAVY_C_PATH="$TMP/no-such-disk" -- docker run --rm img
ran "no C: on this machine"
run FAKE_FREE_GB= -- docker run --rm img
ran "a disk that cannot be read"
grep -qF "was not checked" <<<"$out" || fail "an unread disk is said out loud"; ok

# The build cache cap: only jobs that build
for c in "build ." "buildx build ." "buildx bake" "builder build ." "image build ." "compose -p limits build" "compose -p limits up --build"; do
  read -ra words <<<"$c"
  run FAKE_CACHE=23.4GB -- docker "${words[@]}"
  refused "docker $c over the cap" "holds 23.4 GB, over the cap of 20 GB"
done
grep -qF "not a limit Docker enforces" <<<"$out" || fail "the message says it is a check"; ok
run FAKE_CACHE=23.4GB -- docker run --rm img
ran "a job that builds nothing, over the cap"
run FAKE_CACHE=23.4GB -- docker compose -p limits run --rm svc
ran "compose run without --build, over the cap"
for size in 1.777GB 512.3MB 0B 20GB; do
  run FAKE_CACHE="$size" -- docker build .
  ran "a build with a cache of $size"
done
run FAKE_CACHE=1.2TB -- docker build .
refused "a cache of 1.2 TB" "holds 1200.0 GB"
run FAKE_CACHE=23.4GB DOCKER_HEAVY_CACHE_CAP_GB=0 -- docker build .
ran "cap 0 turns the check off"
run FAKE_CACHE= -- docker build .
ran "a cache size that cannot be read"
grep -qF "was not checked" <<<"$out" || fail "an unread cache is said out loud"; ok

run DOCKER_HEAVY_C_FLOOR_GB=lots -- docker run --rm img
[ "$rc" = 2 ] && [ -z "$started" ] || fail "a floor that is not a number stops with 2"; ok

printf 'ok: %d checks\n' "$checks"

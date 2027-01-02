#!/usr/bin/env bash
# run_docker_heavy_leftovers_docker.sh [SCRIPT]: the leftovers proof against the real Docker engine (a person or a lane runs it; CI runs the
# stub test test_docker_heavy_leftovers.sh). One run that passes and two killed halfway must leave none of their own containers, volumes,
# networks or temp folders, while a second run beside them keeps all of its own. SCRIPT defaults to ../docker-heavy.sh.
# Everything it makes carries this proof's own random name; it uses its own slot locks (a private HOME) and tiny alpine:3 containers.
set -uo pipefail
SCRIPT="${1:-$(cd "$(dirname "$0")/.." && pwd -P)/docker-heavy.sh}"
ID="lvp$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')"
W="$(mktemp -d "${TMPDIR:-/tmp}/dh-proof.XXXXXX")"
mkdir -p "$W/home" "$W/scratch" "$W/gate"
cat >"$W/compose.yml" <<YML
services:
  t:
    image: alpine:3
    mem_limit: 64m
    volumes:
      - data:/data
      - \${DOCKER_HEAVY_TMP:-/nonexistent-$ID}:/scratch
      - $W/gate:/gate:ro
volumes:
  data:
YML
# writes root-owned files into the run's temp folder, then waits for $W/gate/<its name>
job='touch /data/x; mkdir -p /scratch/sub && touch /scratch/sub/rootfile; while [ ! -e /gate/$0 ]; do sleep 0.3; done'

dh() { HOME="$W/home" TMPDIR="$W/scratch" DOCKER_HEAVY_OLLAMA_WAIT=0 DOCKER_HEAVY_OUTSIDE_MB=0 bash "$SCRIPT" "$@"; }
# things <name>: containers, volumes and networks of the compose project or the run tag <name>
things() {
  local f
  for f in "label=com.docker.compose.project=$1" "label=docker-heavy=$1"; do
    docker ps -aq --filter "$f"; docker volume ls -q --filter "$f"; docker network ls -q --filter "$f"
  done | sort -u
}
count() { things "$1" | grep -c . || true; }
temps() { find "$W/scratch" -maxdepth 1 -name 'dh-run.*' | wc -l; }
up() { local i; for i in $(seq 1 120); do [ -n "$(docker ps -q --filter "label=docker-heavy=$1")" ] && { sleep 1; return 0; }; sleep 0.5; done; return 1; }
settle() { local i; for i in $(seq 1 60); do [ "$(count "$1")" = 0 ] && [ "$(temps)" = "$2" ] && return 0; sleep 0.5; done; return 1; }
cleanup() {
  touch "$W/gate/neighbour" "$W/gate/cancelled" "$W/gate/killed" 2>/dev/null; sleep 3
  for n in "$ID-neighbour" "$ID-pass" "$ID-cancelled" "$ID-killed" "$ID-plain"; do
    for f in "label=com.docker.compose.project=$n" "label=docker-heavy=$n"; do
      docker ps -aq --filter "$f" | xargs -r docker rm -f -v >/dev/null 2>&1
      docker volume ls -q --filter "$f" | xargs -r docker volume rm >/dev/null 2>&1
      docker network ls -q --filter "$f" | xargs -r docker network rm >/dev/null 2>&1
    done
  done
  docker run --rm -v "$W:/w" alpine:3 sh -c 'rm -rf /w/*' >/dev/null 2>&1
  rm -rf "$W"
}
trap cleanup EXIT
cd "$W" || exit 1
bad=0
say() { echo "$1"; }
no() { echo "NOT OK: $1"; bad=1; }

# The neighbour, running the whole time.
dh --light --tag "$ID-neighbour" -- docker compose -p "$ID-neighbour" run t sh -c "$job" neighbour </dev/null >"$W/neighbour.log" 2>&1 &
npid=$!
up "$ID-neighbour" || { no "the neighbour did not start"; cat "$W/neighbour.log"; exit 1; }
nb_before="$(things "$ID-neighbour")"
say "neighbour running with: $(count "$ID-neighbour") containers/volumes/networks, $(temps) temp folder"

# A passing compose run and a passing docker run.
touch "$W/gate/pass"
dh --tag "$ID-pass" -- docker compose -p "$ID-pass" run t sh -c "$job" pass </dev/null >"$W/pass.log" 2>&1 || { no "the passing run failed"; cat "$W/pass.log"; }
dh --tag "$ID-plain" -- docker run -v "$ID-plainvol:/v" -v /anon alpine:3 true </dev/null >"$W/plain.log" 2>&1 || { no "the passing docker run failed"; cat "$W/plain.log"; }
passed=$(( $(count "$ID-pass") + $(count "$ID-plain") + $(temps) - 1 ))
say "after the passing runs: compose $(count "$ID-pass"), docker run $(count "$ID-plain"), temp folders beside the neighbour's $(( $(temps) - 1 ))"

# Killed halfway: once by --cancel, once by kill -9 of the script.
dh --tag "$ID-cancelled" -- docker compose -p "$ID-cancelled" run t sh -c "$job" cancelled </dev/null >"$W/cancelled.log" 2>&1 &
up "$ID-cancelled" || { no "the run to cancel did not start"; cat "$W/cancelled.log"; }
say "run to cancel holds: $(count "$ID-cancelled") things, $(( $(temps) - 1 )) temp folder"
dh --cancel "$ID-cancelled" >/dev/null 2>&1
wait $! 2>/dev/null
settle "$ID-cancelled" 1 || no "the cancelled run left: $(things "$ID-cancelled")"
left_c=$(( $(count "$ID-cancelled") + $(temps) - 1 ))

dh --tag "$ID-killed" -- docker run -v "$ID-killvol:/v" -v /anon --memory 64m alpine:3 sleep 120 </dev/null >"$W/killed.log" 2>&1 &
up "$ID-killed" || { no "the run to kill did not start"; cat "$W/killed.log"; }
anon=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/anon"}}{{.Name}}{{end}}{{end}}' "$(docker ps -q --filter "label=docker-heavy=$ID-killed")")
say "run to kill holds: $(count "$ID-killed") things and anonymous volume ${anon:0:12}, $(( $(temps) - 1 )) temp folder"
kill -KILL "$(cut -f1 "$W/home/.cache/docker-heavy/jobs/$ID-killed.job")"
wait $! 2>/dev/null
settle "$ID-killed" 1 || no "the killed run left: $(things "$ID-killed")"
left_k=$(( $(count "$ID-killed") + $(temps) - 1 ))
if [ -n "$anon" ] && docker volume inspect "$anon" >/dev/null 2>&1; then no "the anonymous volume is still there"; left_k=$((left_k + 1)); fi
killed=$(( left_c + left_k ))

untouched=yes
[ "$(things "$ID-neighbour")" = "$nb_before" ] && [ "$(temps)" = 1 ] && [ -n "$(docker ps -q --filter "label=docker-heavy=$ID-neighbour")" ] || untouched=no
touch "$W/gate/neighbour"
wait "$npid" || no "the neighbour did not finish cleanly"
settle "$ID-neighbour" 0 || no "the neighbour left: $(things "$ID-neighbour")"
say "after the neighbour ended: $(count "$ID-neighbour") things, $(temps) temp folders, $(find "$W/home/.cache/docker-heavy/jobs" -name '*.made' | wc -l) records"
[ "$passed" = 0 ] && [ "$killed" = 0 ] && [ "$untouched" = yes ] || bad=1
say "PASSED RUN LEAVES $passed, KILLED RUN LEAVES $killed, NEIGHBOUR UNTOUCHED $untouched"
exit "$bad"

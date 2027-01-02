#!/usr/bin/env bash
# Run a heavy Docker job so it can't take the machine down.
#
#   docker-heavy.sh [--mem 12g] [--cpus 8] [--timeout 1800] [--tag NAME] -- docker run ...
#   docker-heavy.sh -- docker compose -p NAME run --rm SERVICE ...
#   docker-heavy.sh --light [--mem 4g] [--cpus 4] -- docker run ...   CPU-only jobs (background removal with rembg, image resizing)
#   docker-heavy.sh --list                  who holds each slot (tag, start time) and which jobs are waiting (tag, waiting since)
#   docker-heavy.sh --cancel TAG            kill the containers labelled docker-heavy=TAG and stop that job's waiting or running docker-heavy.sh
#                                           (exit 0 when something was stopped, 1 when nothing matched)
#
# Heavy = photogrammetry and scan solves, image matching over a site's photos, renders,
# Blender, big test matrices: anything that can use several GB or most of the cores.
#
# What it does:
# - Checks the Docker engine answers within 10 s first, so a dead engine fails fast instead of
#   freezing the session (2026-10-11: the engine died at 11:22 and every session hung on it).
# - One heavy job at a time across ALL sessions (flock on ~/.cache/docker-heavy/lock), first come first served. Each job takes a ticket
#   (nanoseconds) when it joins the queue; only the waiter with the oldest ticket tries the lock, so a newcomer never takes the slot in the gap
#   between two jobs and waiters run in the order they arrived. (29 Oct 2026: bare flock let back-to-back jobs barge and woke waiters in any
#   order, and three robot lanes' jobs were passed over until their hour ran out.)
# - A waiter gives up (exit 75) only when the queue makes no progress for DOCKER_HEAVY_WAIT seconds (default 3600): no live job holds the slot,
#   the holder has not changed and nobody ahead has left. Time spent behind live jobs never counts, since each is bounded by its own --timeout.
# - For `docker run`: adds --memory/--memory-swap (no swap past the cap), --cpus and a low
#   --cpu-shares, so interactive work in other sessions keeps priority. For `docker compose run`,
#   limits must live in the compose file (mem_limit / cpus); the lock and timeout still apply.
# - --light is a second, separate slot (light.lock, defaults --cpus 4 --mem 4g): CPU-only jobs never wait behind the GPU job and never need
#   to bypass this script. Heavy jobs still queue one at a time among themselves, light jobs first come first served among themselves.
#   The light job at the head of its queue takes the heavy slot too while that slot is free and no heavy job waits for it (issue 152: a
#   50-minute light job had held the light slot while four light jobs waited and the heavy slot sat free). A heavy job that arrives while a light
#   job is on the heavy slot waits for that job to end, then runs in its usual order; a light job never takes the heavy slot ahead of a heavy waiter.
# - Runs at low CPU priority (nice 10) under a hard timeout (default 30 min). The timeout counts RUN time only: it starts after the slot is
#   taken. The slot wait comes first and has no fixed length while the queue moves, so a caller must not wrap docker-heavy.sh in an outer
#   timeout at all: set --timeout for the run instead (an outer timeout that fires first kills the wait or the run from outside, which is what
#   the label cleanup below guards).
# - Every run is named by a tag (--tag NAME, else <pid>-<nanoseconds>) and writes a job file under ~/.cache/docker-heavy/jobs/ with its pid, so
#   --list and --cancel find it without pgrep -f or pkill -f: a process pattern also matches the claude lane whose prompt contains the words
#   (28 Oct 2026: a lane killed its own claude that way).
# - A job counts as running when its pid is a live process here or when it still holds a flock on its identity file (<tag>.job.alive), which
#   every lane sees even from another process-id space (a lane's engine runs under unshare --pid; a /proc check alone read it as dead, PR 595
#   review, 22 Dec 2026). --cancel signals only a pid it can verify here; a job in another space is named, never signalled.
# - Waits for the local Ollama model to unload when the machine is short of memory (2 Dec 2026: Ollama held qwen3:8b-ctx16k, 7.8 GB of RAM, while
#   a capture and render ran beside it: 1 GB free, swap full, load 54). After the job has taken its slot and before it starts, it asks Ollama
#   (http://127.0.0.1:11434/api/ps) which models are loaded and reads MemAvailable from /proc/meminfo. It waits only when a model is loaded AND
#   the available memory is below what this job may use (--mem, default 12g heavy, 4g light) PLUS a reserve for the rest of the machine
#   (DOCKER_HEAVY_OLLAMA_RESERVE, default 3072 MB; 0 gives back the cap-only rule: 1 Dec 2026 a job that fit its cap still left 1 GB free),
#   checking every 10 s and saying so once on stderr.
#   It waits at most DOCKER_HEAVY_OLLAMA_WAIT seconds (default 1200, 20 minutes; this comes on top of any queue wait, and the job holds its slot
#   meanwhile). When that runs out it starts nothing and exits 75 ("gave up"), like the queue's own give-up, and the caller runs it again
#   later. DOCKER_HEAVY_OLLAMA_WAIT=0 skips the check. It never unloads the model itself (a model unloads by itself OLLAMA_KEEP_ALIVE after its
#   last request, 1m in the openclaw compose file). Ollama not answering, or /proc/meminfo unreadable, counts as nothing loaded: the job starts.
# - Names what bypassed it. At the start of every job (stderr) and in --list it prints one "outside docker-heavy.sh: NAME uses N MB" line for each running
#   container of DOCKER_HEAVY_OUTSIDE_MB (default 2048, 0 turns it off) or more that has no docker-heavy label, except names matching
#   DOCKER_HEAVY_OUTSIDE_IGNORE (default ollama). A notice only: the job starts either way. (1 Dec 2026: a game capture and a render ran with plain docker run.)
# - Stops its container however it ends. A container outlives its docker client: on 2026-10-11 an
#   outer `timeout` killed this script mid-run, its container ran on, and the slot's holder file
#   was gone while it did. `docker run` gets a label of its own (docker-heavy=<this run>), and on
#   exit whatever carries that label is killed. A label, not a name: nothing is parsed out of the
#   command (a `--name` after the image belongs to the container's own program), and no other
#   container can match it.
set -euo pipefail
DIR="$HOME/.cache/docker-heavy"   # own user-owned directory so lane.sh can --add-dir just this (Codex lanes cannot write ~/.cache)
JOBS="$DIR/jobs"
MEM="" CPUS="" TIMEOUT=1800 LIGHT=0 TAG="" ACTION=run CANCEL_TAG=""
usage() { echo "usage: docker-heavy.sh [--light] [--mem 12g] [--cpus 8] [--timeout 1800] [--tag NAME] -- docker ...  |  --list  |  --cancel TAG" >&2; exit 2; }
tag_ok() { [[ "$1" =~ ^[A-Za-z0-9._-]+$ ]]; }
while [ $# -gt 0 ]; do
  case "$1" in
    --mem) [ $# -ge 2 ] || usage; MEM="$2"; shift 2 ;;
    --cpus) [ $# -ge 2 ] || usage; CPUS="$2"; shift 2 ;;
    --timeout) [ $# -ge 2 ] || usage; TIMEOUT="$2"; shift 2 ;;
    --light) LIGHT=1; shift ;;
    --tag) [ $# -ge 2 ] && tag_ok "$2" || usage; TAG="$2"; shift 2 ;;
    --list) ACTION=list; shift ;;
    --cancel) [ $# -ge 2 ] && tag_ok "$2" || usage; ACTION=cancel; CANCEL_TAG="$2"; shift 2 ;;
    --) shift; break ;;
    *) usage ;;
  esac
done
if [ "$LIGHT" = 1 ]; then : "${MEM:=4g}" "${CPUS:=4}"; SLOT=light LOCK="$DIR/light.lock"; else : "${MEM:=12g}" "${CPUS:=8}"; SLOT=heavy LOCK="$DIR/lock"; fi

# job_field <file> <n>: field n of a job file (tab separated: pid, state, slot, since-epoch, waiting-since-epoch, process start time, command,
# queue ticket in nanoseconds, identity-file descriptor; a file without the descriptor is stale.
job_field() { cut -f"$2" "$1" 2>/dev/null; }
# proc_start <pid>: the process's start time in clock ticks since boot (/proc/PID/stat field 22); the text after the last ")" skips a command name with spaces.
proc_start() { local s; s=$(cat "/proc/$1/stat" 2>/dev/null) || return 1; s=${s##*) }; set -- $s; echo "${20}"; }
# job_pid_here <file>: the job file's pid is a process in THIS process-id space that still holds the unique identity file open. A SIGKILL leaves the
# file behind and the pid can be reused; the recorded start time and open file descriptor distinguish this job without reading a process command
# line. It is false for a job that runs in another process-id space (a lane whose engine runs under unshare --pid has its own pids, so the pid in
# the file names nothing here, or somebody else), and it is the only check that may be followed by a kill.
job_pid_here() {
  local pid start identity_fd held; pid=$(job_field "$1" 1); start=$(job_field "$1" 6); identity_fd=$(job_field "$1" 9)
  [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$start" =~ ^[0-9]+$ ]] && [[ "$identity_fd" =~ ^[0-9]+$ ]] || return 1
  [ "$(proc_start "$pid")" = "$start" ] || return 1
  held=$(readlink "/proc/$pid/fd/$identity_fd" 2>/dev/null) || return 1
  [ "$held" = "$1.alive" ]
}
# job_lock_held <file>: the job still holds its flock on the identity file. A lock belongs to the open file, not to a process-id space, so every
# lane sees it, and it goes the moment the job dies (a SIGKILL included; the job's children do not inherit the descriptor, see below). The file is
# only opened for reading (never created) and the lock tried shared: 99 means "held by the job", 0 means nobody holds it. PR 595 review, 22 Dec 2026:
# with every engine in its own process-id space, a /proc check alone read live jobs as dead, so --list deleted their files and the queue skipped them.
job_lock_held() {
  local af="$1.alive" rc=0
  [ -f "$af" ] && [ ! -L "$af" ] || return 1
  ( exec {lfd}<"$af" && flock -n -s -E 99 "$lfd" ) 2>/dev/null || rc=$?
  [ "$rc" = 99 ]
}
# job_alive <file>: the job is running, whichever process-id space it is in. The pid check first (a job from before this change holds no lock).
job_alive() { job_pid_here "$1" || job_lock_held "$1"; }
# ticket_of <file>: the job's place in the queue (nanoseconds since the epoch).
ticket_of() {
  local t; t=$(job_field "$1" 8)
  [[ "$t" =~ ^[0-9]+$ ]] || { t=$(job_field "$1" 5); [[ "$t" =~ ^[0-9]+$ ]] || t=0; t="${t}000000000"; }
  echo "$t"
}

# outside_heavy: one line "NAME<TAB>MB" for each running container that holds DOCKER_HEAVY_OUTSIDE_MB (default 2048) or more and was not started through
# this script (no docker-heavy label), except a container whose name matches DOCKER_HEAVY_OUTSIDE_IGNORE (default ollama: it has its own wait above).
# 1 Dec 2026: a real-game capture and a render ran with plain docker run beside the loaded model. Prints nothing when docker does not answer; never fails.
outside_heavy() {
  local min="${DOCKER_HEAVY_OUTSIDE_MB:-2048}" ign="${DOCKER_HEAVY_OUTSIDE_IGNORE-ollama}" rows
  [[ "$min" =~ ^[0-9]+$ ]] && [ "$min" -gt 0 ] || return 0
  rows=$(timeout -k 5 10 docker ps --format '{{.Names}}	{{.Label "docker-heavy"}}' 2>/dev/null) || return 0
  timeout 20 docker stats --no-stream --format '{{.Name}}	{{.MemUsage}}' 2>/dev/null | awk -F'\t' -v min="$min" -v ign="$ign" -v rows="$rows" '
    BEGIN { n = split(rows, r, "\n"); for (i = 1; i <= n; i++) { split(r[i], f, "\t"); if (f[2] != "") tagged[f[1]] = 1 } }
    { split($2, u, " / "); v = u[1]; num = v + 0; unit = v; sub(/^[0-9.]+/, "", unit)
      mb = (unit ~ /^(GiB|GB)$/) ? num * 1024 : (unit ~ /^(MiB|MB)$/) ? num : (unit ~ /^(KiB|kB)$/) ? num / 1024 : (unit ~ /^(TiB|TB)$/) ? num * 1048576 : 0
      if (mb >= min && !($1 in tagged) && !(ign != "" && $1 ~ ign)) printf "%s\t%d\n", $1, mb }' || true
}
outside_notice() {
  local name mb
  while IFS=$'\t' read -r name mb; do
    [ -z "$name" ] || echo "outside docker-heavy.sh: $name uses $mb MB and was not started through docker-heavy.sh (it does not queue behind the slot or wait for the Ollama model)"
  done < <(outside_heavy)
}

if [ "$ACTION" = list ]; then
  for slot in heavy light; do
    lock="$DIR/lock"; [ "$slot" = light ] && lock="$DIR/light.lock"
    if [ -s "$lock.holder" ]; then echo "$slot slot: held by $(cat "$lock.holder")"; else echo "$slot slot: free"; fi
  done
  for f in "$JOBS"/*.job; do
    [ -e "$f" ] || continue
    job_alive "$f" || { rm -f "$f"; continue; }
    [ "$(job_field "$f" 2)" = waiting ] || continue
    echo "waiting: $(basename "$f" .job) ($(job_field "$f" 3) slot) since $(date -d "@$(job_field "$f" 5)" '+%F %H:%M') pid $(job_field "$f" 1)"
  done
  outside_notice
  exit 0
fi

if [ "$ACTION" = cancel ]; then
  stopped=0
  ids=$(timeout 10 docker ps -q --filter "label=docker-heavy=$CANCEL_TAG" 2>/dev/null || true)
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086  # one id a word
    timeout 20 docker kill $ids >/dev/null 2>&1 || true
    echo "killed container(s): $(echo $ids)"; stopped=1
  fi
  f="$JOBS/$CANCEL_TAG.job"
  if [ -e "$f" ]; then
    if job_pid_here "$f"; then
      pid=$(job_field "$f" 1); kill -TERM "$pid" 2>/dev/null && { echo "stopped docker-heavy.sh pid $pid ($(job_field "$f" 2))"; stopped=1; }
    elif job_lock_held "$f"; then
      # alive but in another process-id space: its pid means nothing here, and a kill could hit an unrelated process, so it is never signalled.
      echo "docker-heavy.sh: job $CANCEL_TAG runs in another process-id space; it cannot be signalled from here (its containers were killed above, and it ends when its docker command does)" >&2
    else rm -f "$f"; fi
  fi
  [ "$stopped" = 1 ] && exit 0
  echo "docker-heavy.sh: nothing matched tag $CANCEL_TAG" >&2; exit 1
fi

[ "${1:-}" = docker ] || { echo "docker-heavy.sh: the command after -- must start with docker" >&2; exit 2; }

if ! timeout 10 docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
  echo "docker-heavy.sh: the Docker engine isn't answering. Not starting; start or restart Docker Desktop first." >&2
  exit 75
fi

cmd=("$@")
[ -n "$TAG" ] || TAG="$$-$(date +%s%N)"
if [ "${cmd[1]:-}" = run ]; then
  cmd=(docker run --label "docker-heavy=$TAG" --memory "$MEM" --memory-swap "$MEM" --cpus "$CPUS" --cpu-shares 256 "${cmd[@]:2}")
fi

mkdir -p "$JOBS"
JOB="$JOBS/$TAG.job"
[ ! -e "$JOB" ] || ! job_alive "$JOB" || { echo "docker-heavy.sh: a job tagged $TAG is already running or waiting" >&2; exit 2; }
ALIVE_FILE="$(cd "$(dirname "$JOB")" && pwd -P)/$(basename "$JOB").alive"
exec {ALIVE_FD}>"$ALIVE_FILE"
flock -x -w 10 "$ALIVE_FD" || { echo "docker-heavy.sh: could not lock its own identity file $ALIVE_FILE" >&2; exit 1; }   # held to the end: job_lock_held reads it from any process-id space
WAIT_LIMIT="${DOCKER_HEAVY_WAIT:-3600}"
[[ "$WAIT_LIMIT" =~ ^[0-9]+$ ]] || { echo "docker-heavy.sh: DOCKER_HEAVY_WAIT must be a number of seconds" >&2; exit 2; }
now=$(date +%s)
TICKET=$(date +%s%N)
MYSTART=$(proc_start "$$")
printf '%s\twaiting\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$$" "$SLOT" "$now" "$now" "$MYSTART" "${*:1:6}" "$TICKET" "$ALIVE_FD" > "$JOB"
exec 9>>"$LOCK"
fpid=""
cleanup() {
  [ -z "$fpid" ] || kill "$fpid" 2>/dev/null || true
  ids=$(timeout 10 docker ps -q --filter "label=docker-heavy=$TAG" 2>/dev/null || true)
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086  # one id a word
    timeout 20 docker kill $ids >/dev/null 2>&1 || true
  fi
  # the holder file is ours only once we hold the slot (a waiting job must not remove the holder's)
  [ "$(job_field "$JOB" 2)" != running ] || rm -f "${RUN_LOCK:-$LOCK}.holder"
  rm -f "$JOB" "$ALIVE_FILE"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
# queue_scan: AHEAD = live jobs waiting for this slot with an older ticket (the tag breaks a tie); BUSY = 1 when a live job runs in it.
# Stale files are skipped, never removed here: a job rewrites its file when it takes the slot, and a half-written file must not be deleted.
queue_scan() {
  AHEAD=0 BUSY=0
  local f t
  for f in "$JOBS"/*.job; do
    [ -e "$f" ] && [ "$f" != "$JOB" ] || continue
    [ "$(job_field "$f" 3)" = "$SLOT" ] || continue
    job_alive "$f" || continue
    case "$(job_field "$f" 2)" in
      running) BUSY=1 ;;
      waiting)
        t=$(ticket_of "$f")
        if [ "$t" -lt "$TICKET" ] || { [ "$t" = "$TICKET" ] && [[ "$(basename "$f" .job)" < "$TAG" ]]; }; then AHEAD=$((AHEAD + 1)); fi ;;
    esac
  done
}
# First come first served. Only the head of the queue (nobody older waiting) tries the lock; the rest poll. Both waits run in the background
# and are waited on, so --cancel (a TERM) ends the wait at once instead of after the child.
said=0 last_move=$(date +%s) prev_holder="" prev_ahead=-1
# heavy_waiting: 1 when a live job is waiting for the heavy slot. A light job at the head of its queue may borrow a free heavy slot only when
# nobody is (issue 152, 23 Nov 2026: one 50-minute light job held the light slot while four light jobs waited and the heavy slot sat free).
heavy_waiting() {
  local f
  for f in "$JOBS"/*.job; do
    [ -e "$f" ] && [ "$f" != "$JOB" ] || continue
    [ "$(job_field "$f" 3)" = heavy ] && [ "$(job_field "$f" 2)" = waiting ] && job_alive "$f" && return 0
  done
  return 1
}
RUN_SLOT=$SLOT RUN_LOCK=$LOCK
[ "$SLOT" != light ] || exec 8>>"$DIR/lock"
while :; do
  queue_scan
  if [ "$AHEAD" = 0 ]; then
    # Its own slot first. Failing that, a light job takes the heavy slot if it is free and no heavy job waits for it; a heavy job that arrives
    # while a light job holds it waits for that job to end (its flock queue, first come first served, is unchanged).
    if flock -n 9; then break; fi
    if [ "$SLOT" = light ] && ! heavy_waiting && flock -n 8; then RUN_SLOT=heavy RUN_LOCK="$DIR/lock"; break; fi
    flock -w 5 9 {ALIVE_FD}>&- & fpid=$!   # a child never holds the identity lock: a SIGKILLed job must read as dead at once
    if wait "$fpid"; then fpid=""; break; fi
  else
    sleep 1 {ALIVE_FD}>&- & fpid=$!
    wait "$fpid" || true
  fi
  fpid=""
  holder=$(cat "$LOCK.holder" 2>/dev/null || true)
  if [ "$said" = 0 ]; then
    echo "docker-heavy.sh: waiting for the $SLOT slot (${AHEAD} ahead), held by: ${holder:-unknown}" >&2; said=1
  fi
  t_now=$(date +%s)
  if [ "$BUSY" = 1 ] || [ "$holder" != "$prev_holder" ] || { [ "$prev_ahead" -ge 0 ] && [ "$AHEAD" -lt "$prev_ahead" ]; }; then last_move=$t_now; fi
  prev_holder=$holder prev_ahead=$AHEAD
  if [ $((t_now - last_move)) -ge "$WAIT_LIMIT" ]; then
    echo "docker-heavy.sh: gave up: the $SLOT slot made no progress for $WAIT_LIMIT s (no live job held it, the holder did not change and nobody ahead left; $AHEAD ahead; holder: ${holder:-unknown})" >&2
    exit 75
  fi
done
printf '%s\trunning\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$$" "$RUN_SLOT" "$(date +%s)" "$now" "$MYSTART" "${*:1:6}" "$TICKET" "$ALIVE_FD" > "$JOB"
printf 'tag %s since %s pid %s in %s: %s%s\n' "$TAG" "$(date '+%F %H:%M')" "$$" "$PWD" "${*:1:6}" "$([ "$RUN_SLOT" = "$SLOT" ] || echo ' (a light job on the free heavy slot)')" > "$RUN_LOCK.holder"
# Wait for the Ollama model to unload when memory is short (see the header). The slot is ours, so only one job at a time polls Ollama.
OLLAMA_URL="${DOCKER_HEAVY_OLLAMA_URL:-http://127.0.0.1:11434}" OLLAMA_WAIT="${DOCKER_HEAVY_OLLAMA_WAIT:-1200}"
OLLAMA_POLL="${DOCKER_HEAVY_OLLAMA_POLL:-10}" MEMINFO="${DOCKER_HEAVY_MEMINFO:-/proc/meminfo}" OLLAMA_RESERVE="${DOCKER_HEAVY_OLLAMA_RESERVE:-3072}"
[[ "$OLLAMA_WAIT" =~ ^[0-9]+$ ]] && [[ "$OLLAMA_POLL" =~ ^[0-9]+$ ]] && [ "$OLLAMA_POLL" -gt 0 ] || { echo "docker-heavy.sh: DOCKER_HEAVY_OLLAMA_WAIT and DOCKER_HEAVY_OLLAMA_POLL must be numbers of seconds (poll above 0)" >&2; exit 2; }
[[ "$OLLAMA_RESERVE" =~ ^[0-9]+$ ]] || { echo "docker-heavy.sh: DOCKER_HEAVY_OLLAMA_RESERVE must be a number of MB" >&2; exit 2; }
# mem_mb 12g|4g|512m|1.5g|bytes: a docker memory size in whole MB (0 when it cannot be read).
mem_mb() { awk -v v="$1" 'BEGIN { n = v + 0; u = tolower(substr(v, length(v))); if (u == "g") n *= 1024; else if (u == "m") n *= 1; else if (u == "k") n /= 1024; else n /= 1048576; print int(n) }'; }
# ollama_loaded_mb: total memory of the models Ollama has loaded, in MB; 0 when none, or when Ollama does not answer.
ollama_loaded_mb() {
  timeout 8 curl -s -m 5 "$OLLAMA_URL/api/ps" 2>/dev/null | python3 -I -c 'import json,sys
try: print(int(sum(m.get("size", 0) for m in json.load(sys.stdin).get("models", [])) / 1048576))
except Exception: print(0)' 2>/dev/null || true   # python always prints one number; || true keeps a failed curl from ending the script (pipefail)
}
avail_mb() { awk '/^MemAvailable:/ { print int($2 / 1024); f = 1 } END { if (!f) print 0 }' "$MEMINFO" 2>/dev/null || echo 0; }
if [ "$OLLAMA_WAIT" -gt 0 ]; then
  need=$(mem_mb "$MEM") o_start=$(date +%s) o_said=0
  need_all=$(( need + OLLAMA_RESERVE ))   # the job's cap plus what the rest of the machine keeps (1 Dec: a 12g job beside a 7.3 GB model left 1 GB free)
  while :; do
    loaded=$(ollama_loaded_mb); avail=$(avail_mb)
    if [ "${loaded:-0}" -le 0 ] || [ "${avail:-0}" -le 0 ] || [ "$avail" -ge "$need_all" ]; then
      [ "$o_said" = 0 ] || echo "docker-heavy.sh: Ollama memory is clear after $(( $(date +%s) - o_start )) s (model ${loaded:-0} MB, available ${avail:-0} MB); starting." >&2
      break
    fi
    if [ "$o_said" = 0 ]; then
      echo "docker-heavy.sh: waiting for the Ollama model to unload: it holds ${loaded} MB, ${avail} MB of memory is available and this job may use ${need} MB plus a ${OLLAMA_RESERVE} MB reserve (${need_all} MB). Checking every ${OLLAMA_POLL} s for up to ${OLLAMA_WAIT} s (DOCKER_HEAVY_OLLAMA_WAIT)." >&2; o_said=1
    fi
    if [ $(( $(date +%s) - o_start )) -ge "$OLLAMA_WAIT" ]; then
      echo "docker-heavy.sh: gave up: after ${OLLAMA_WAIT} s Ollama still holds ${loaded} MB and only ${avail} MB is available for a job that may use ${need} MB plus a ${OLLAMA_RESERVE} MB reserve (${need_all} MB). Nothing was started. Run it again later, or set DOCKER_HEAVY_OLLAMA_WAIT=0 if you know the memory is free." >&2
      exit 75
    fi
    sleep "$OLLAMA_POLL" {ALIVE_FD}>&-
  done
fi
outside_notice >&2   # a notice only: the job starts either way
# in the background and waited on, so a signal to this script runs cleanup at once (bash holds a
# trap until a foreground child ends); stdin passed on explicitly (a background job gets /dev/null).
# The timeout starts here, after the slot is taken: it counts run time only.
exec 3<&0
nice -n 10 timeout --kill-after=30 "$TIMEOUT" "${cmd[@]}" <&3 {ALIVE_FD}>&- &   # the docker client must not hold the identity lock after a SIGKILL of this script
wait $!

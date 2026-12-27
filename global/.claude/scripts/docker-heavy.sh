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
# - Refuses to start on a full disk (27 Dec 2026: C: was at 5.3 GB). After the job has its slot and leftovers of earlier jobs are cleared, it
#   reads how much C: has free and starts nothing under DOCKER_HEAVY_C_FLOOR_GB (default 25, the floor the C: watch used; 0 turns it off),
#   exit 73. DOCKER_HEAVY_C_PATH (default /mnt/c/Windows) is the folder whose disk is read; where it does not exist there is no C: to check.
#   A reading that fails says so and the job starts.
# - Refuses a job that BUILDS an image while Docker's build cache is over DOCKER_HEAVY_CACHE_CAP_GB (default 20; 0 turns it off), exit 73.
#   This is a check before the run, not a limit Docker enforces: Docker's garbage collection runs from time to time and nothing stops a cache
#   from growing during a build. It reads `docker buildx du` and deletes nothing.
# - Names what bypassed it. At the start of every job (stderr) and in --list it prints one "outside docker-heavy.sh: NAME uses N MB" line for each running
#   container of DOCKER_HEAVY_OUTSIDE_MB (default 2048, 0 turns it off) or more that has no docker-heavy label, except names matching
#   DOCKER_HEAVY_OUTSIDE_IGNORE (default ollama). A notice only: the job starts either way. (1 Dec 2026: a game capture and a render ran with plain docker run.)
# - Stops its container however it ends. A container outlives its docker client: on 2026-10-11 an
#   outer `timeout` killed this script mid-run, its container ran on, and the slot's holder file
#   was gone while it did. `docker run` gets a label of its own (docker-heavy=<this run>), and on
#   exit whatever carries that label is killed. A label, not a name: nothing is parsed out of the
#   command (a `--name` after the image belongs to the container's own program), and no other
#   container can match it.
# - Removes what the run made, however it ends (Jonathan, 27 Dec 2026: "make every test run, lane and work copy delete its own leftovers"):
#     containers: every one carrying this run's own label (docker-heavy.run=<unique id>), stopped ones too, with their anonymous volumes
#     named volumes: the ones `docker run` asks for with -v or --mount that did not exist before (created here first, with the run's label).
#       A cache volume to keep between runs: `docker volume create` it yourself first, then it is not the run's.
#     a compose project: containers, networks and volumes, only when `compose run` or `up` found nothing of that project before it started
#       (`up -d` and `run -d` that succeed are left running: that is what was asked for)
#     temp folder: the run gets its own as TMPDIR and DOCKER_HEAVY_TMP
#   Nothing is matched by age or by a name pattern, so nothing that existed before the run and no other run's things are touched.
#   A small watcher cleans up when this script is killed outright (kill -9); a record left in the jobs folder (a reboot, a dead engine) is
#   finished by the next job that starts.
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
    --after) [ $# -ge 2 ] || usage; ACTION=after; AFTER_REC="$2"; shift 2 ;;   # internal: the watcher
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
# job_alive <file>: the job file's pid still holds the unique identity file open. A SIGKILL leaves the file behind and the pid can be reused;
# the recorded start time and open file descriptor distinguish this job without reading a process command line.
job_alive() {
  local pid start identity_fd held; pid=$(job_field "$1" 1); start=$(job_field "$1" 6); identity_fd=$(job_field "$1" 9)
  [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$start" =~ ^[0-9]+$ ]] && [[ "$identity_fd" =~ ^[0-9]+$ ]] || return 1
  [ "$(proc_start "$pid")" = "$start" ] || return 1
  held=$(readlink "/proc/$pid/fd/$identity_fd" 2>/dev/null) || return 1
  [ "$held" = "$1.alive" ]
}
# ticket_of <file>: the job's place in the queue (nanoseconds since the epoch).
ticket_of() {
  local t; t=$(job_field "$1" 8)
  [[ "$t" =~ ^[0-9]+$ ]] || { t=$(job_field "$1" 5); [[ "$t" =~ ^[0-9]+$ ]] || t=0; t="${t}000000000"; }
  echo "$t"
}

# What a run made. One record per run, $JOBS/<run id>.made, "key=value" lines: owner and start (this script), child and childstart (the docker
# client it started), tmp (its temp folder), project (a compose project it created), uses (a compose project it runs in but did not create).
rec_get() { sed -n "s/^$2=//p" "$1" 2>/dev/null | tail -n 1 || true; }
rec_alive() {   # the script that wrote the record still runs (the start time tells a reused pid apart)
  local pid start; pid=$(rec_get "$1" owner); start=$(rec_get "$1" start)
  [[ "$pid" =~ ^[0-9]+$ ]] && [ -n "$start" ] && [ "$(proc_start "$pid" 2>/dev/null)" = "$start" ]
}
# gone <list command> -- <remove command>: remove what the list shows until it shows nothing (a --rm container is removed by the engine at the same
# time, and a volume stays "in use" until that ends). 1 = something is still there, or the engine did not answer.
gone() {
  local list=() ids i
  while [ "$1" != -- ]; do list+=("$1"); shift; done; shift
  for i in 1 2 3 4 5 6 7 8 9 10; do
    ids=$(timeout -k 5 20 "${list[@]}" 2>/dev/null) || return 1
    [ -n "$ids" ] || return 0
    [ "$i" = 1 ] || sleep 0.5
    # shellcheck disable=SC2086  # one id a word
    timeout -k 5 60 "$@" $ids >/dev/null 2>&1 || true
  done
  ids=$(timeout -k 5 20 "${list[@]}" 2>/dev/null) && [ -z "$ids" ]
}
# unmake <record> [stale]: remove what that one run made, then the record. Anything that would not go keeps the record, so a later job tries again.
# The record is a file any session of this user could write, so each value is checked for its own shape before it is used. "stale" is a record
# whose script AND watcher are gone (a reboot, an engine outage): its compose project may have been started again since, so that is left alone.
unmake() {
  local rec="$1" stale="${2:-}" run tmp proj other left=0 f
  run=$(rec_get "$rec" run)
  [[ "$run" =~ ^[0-9]+-[0-9]+-[0-9]+$ ]] || { rm -f "$rec"; return 0; }
  gone docker ps -aq --filter "label=docker-heavy.run=$run" -- docker rm -f -v || left=1
  gone docker volume ls -q --filter "label=docker-heavy.run=$run" -- docker volume rm || left=1
  proj=$(rec_get "$rec" project)
  if [ -n "$proj" ] && [ -z "$stale" ]; then   # a stale record grants nobody the project
    for other in "$JOBS"/*.made; do
      # another run is working inside the project this one created: hand it over, the last one out removes it
      [ -e "$other" ] && [ "$other" != "$rec" ] && [ "$(rec_get "$other" uses)" = "$proj" ] && rec_alive "$other" || continue
      printf 'project=%s\n' "$proj" >>"$other"; proj=""; break
    done
  fi
  [[ "$proj" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || proj=""
  if [ -n "$proj" ] && [ -n "$stale" ]; then
    echo "docker-heavy.sh: an earlier run made the compose project $proj and was never cleaned up. It may be in use again, so it is left alone (to remove it: docker compose -p $proj down -v)" >&2
  elif [ -n "$proj" ]; then
    f="label=com.docker.compose.project=$proj"
    gone docker ps -aq --filter "$f" -- docker rm -f -v || left=1
    gone docker network ls -q --filter "$f" -- docker network rm || left=1
    gone docker volume ls -q --filter "$f" -- docker volume rm || left=1
  fi
  tmp=$(rec_get "$rec" tmp)
  # only a folder named as this script names them, written as its own real path (no link and no .. on the way)
  if [[ "$tmp" =~ ^/.*/dh-run\.[A-Za-z0-9]{6}$ ]] && [ -d "$tmp" ] && [ ! -L "$tmp" ] && [ "$(realpath -e -- "$tmp" 2>/dev/null)" = "$tmp" ]; then
        rm -rf -- "$tmp" 2>/dev/null || true
        if [ -e "$tmp" ]; then   # a container running as root wrote files here: a container removes them
          timeout -k 5 60 docker run --rm --network none --label "docker-heavy.run=$run" -v "$tmp:/t" "${DOCKER_HEAVY_CLEAN_IMAGE:-alpine:3}" \
            find /t -mindepth 1 -delete >/dev/null 2>&1 || true
          rm -rf -- "$tmp" 2>/dev/null || true
        fi
        [ ! -e "$tmp" ] || left=1
  fi
  if [ "$left" = 0 ]; then rm -f "$rec"; else echo "docker-heavy.sh: could not remove everything run $run made; the next job tries again ($rec)" >&2; fi
}

if [ "$ACTION" = after ]; then
  # The watcher: wait for the script that owns the record to end, then finish what it left.
  # Only a record in the jobs folder, named for the run it holds: never a file from somewhere else.
  name="${AFTER_REC##*/}"
  if [ "$AFTER_REC" != "$JOBS/$name" ] || ! [[ "$name" =~ ^[0-9]+-[0-9]+-[0-9]+\.made$ ]] || [ "$(rec_get "$AFTER_REC" run).made" != "$name" ]; then
    echo "docker-heavy.sh: --after takes a run record in $JOBS only" >&2; exit 2
  fi
  while rec_alive "$AFTER_REC"; do sleep 1; done
  [ -e "$AFTER_REC" ] || exit 0
  child=$(rec_get "$AFTER_REC" child)
  if [[ "$child" =~ ^[0-9]+$ ]] && [ "$(proc_start "$child" 2>/dev/null)" = "$(rec_get "$AFTER_REC" childstart)" ] \
    && [ "$(cat "/proc/$child/comm" 2>/dev/null)" = timeout ]; then
    kill -TERM "$child" 2>/dev/null || true; sleep 2; kill -KILL -- "-$child" 2>/dev/null || true
  fi
  unmake "$AFTER_REC"
  exit 0
fi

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
    if job_alive "$f"; then
      pid=$(job_field "$f" 1); kill -TERM "$pid" 2>/dev/null && { echo "stopped docker-heavy.sh pid $pid ($(job_field "$f" 2))"; stopped=1; }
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
RUNID="$$-$(date +%s%N)-$RANDOM"   # this run alone: a tag can be used again, and older runs' containers must not be touched
labels=(--label "docker-heavy=$TAG" --label "docker-heavy.run=$RUNID")
KIND=other CSUB=0 PROJECT="" DETACHED=0
if [ "${cmd[1]:-}" = run ] || { [ "${cmd[1]:-}" = container ] && [ "${cmd[2]:-}" = run ]; }; then
  KIND=run at=2; [ "${cmd[1]}" = run ] || at=3
  cmd=("${cmd[@]:0:$at}" "${labels[@]}" --memory "$MEM" --memory-swap "$MEM" --cpus "$CPUS" --cpu-shares 256 "${cmd[@]:$at}")
elif [ "${cmd[1]:-}" = compose ]; then
  i=2
  while [ "$i" -lt "${#cmd[@]}" ]; do
    case "${cmd[$i]}" in
      -p|--project-name) PROJECT="${cmd[$((i + 1))]:-}"; i=$((i + 2)) ;;
      --project-name=*) PROJECT="${cmd[$i]#*=}"; i=$((i + 1)) ;;
      -p?*) PROJECT="${cmd[$i]#-p}"; i=$((i + 1)) ;;
      -f|--file|--profile|--env-file|--project-directory|--ansi|--progress|--parallel) i=$((i + 2)) ;;
      -*) i=$((i + 1)) ;;
      run|up) KIND=compose CSUB=$i; break ;;
      *) break ;;
    esac
  done
  if [ "$KIND" = compose ]; then
    # detached: a -d among the options (for `run` they end at the service name; what follows is the service's own command)
    i=$((CSUB + 1))
    while [ "$i" -lt "${#cmd[@]}" ]; do
      case "${cmd[$i]}" in
        --detach|--wait) DETACHED=1 ;;
        -e|--env|-v|--volume|-w|--workdir|-u|--user|--name|--entrypoint|-l|--label|--publish|--pull|--cap-add|--cap-drop|--env-from-file) i=$((i + 1)) ;;
        --*) ;;
        -p) [ "${cmd[$CSUB]}" != run ] || i=$((i + 1)) ;;
        -*) if [[ "${cmd[$i]}" =~ ^-[A-Za-z]*d[A-Za-z]*$ ]]; then DETACHED=1; fi ;;
        *) [ "${cmd[$CSUB]}" != run ] || break ;;
      esac
      i=$((i + 1))
    done
  fi
fi

# builds: does this command build an image? Such a job adds to the build cache.
builds() {
  local a
  case "${cmd[1]:-}" in
    build) return 0 ;;
    buildx) [[ "${cmd[2]:-}" =~ ^(build|b|bake)$ ]] ;;
    builder|image) [ "${cmd[2]:-}" = build ] ;;
    compose)
      for a in "${cmd[@]:2}"; do
        case "$a" in build|--build) return 0 ;; esac
      done
      return 1 ;;
    *) return 1 ;;
  esac
}

# volumes_asked: the named volumes a `docker run` asks for (-v name:/path, --mount type=volume,src=name), one a line.
volumes_asked() {
  local i a v m part type src
  for ((i = 2; i < ${#cmd[@]}; i++)); do
    a="${cmd[$i]}" v="" m=""
    case "$a" in
      -v|--volume) v="${cmd[$((i + 1))]:-}" ;;
      --volume=*) v="${a#*=}" ;;
      -v?*) v="${a#-v}" ;;
      --mount) m="${cmd[$((i + 1))]:-}" ;;
      --mount=*) m="${a#*=}" ;;
    esac
    if [[ "$v" =~ ^([A-Za-z0-9][A-Za-z0-9_.-]+):/ ]]; then echo "${BASH_REMATCH[1]}"; fi
    [ -n "$m" ] || continue
    type=volume src=""
    while IFS= read -r part; do
      case "$part" in type=*) type="${part#*=}" ;; source=*|src=*) src="${part#*=}" ;; esac
    done < <(printf '%s\n' "$m" | tr ',' '\n')
    if [ "$type" = volume ] && [[ "$src" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]+$ ]]; then echo "$src"; fi
  done
}

mkdir -p "$JOBS"
JOB="$JOBS/$TAG.job"
[ ! -e "$JOB" ] || ! job_alive "$JOB" || { echo "docker-heavy.sh: a job tagged $TAG is already running or waiting" >&2; exit 2; }
ALIVE_FILE="$(cd "$(dirname "$JOB")" && pwd -P)/$(basename "$JOB").alive"
exec {ALIVE_FD}>"$ALIVE_FILE"
WAIT_LIMIT="${DOCKER_HEAVY_WAIT:-3600}"
[[ "$WAIT_LIMIT" =~ ^[0-9]+$ ]] || { echo "docker-heavy.sh: DOCKER_HEAVY_WAIT must be a number of seconds" >&2; exit 2; }
now=$(date +%s)
TICKET=$(date +%s%N)
MYSTART=$(proc_start "$$")
printf '%s\twaiting\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$$" "$SLOT" "$now" "$now" "$MYSTART" "${*:1:6}" "$TICKET" "$ALIVE_FD" > "$JOB"
exec 9>>"$LOCK"
fpid="" rpid="" RC=1 REC=""
# A stack left running inside a project another run created: that run no longer removes the project from under it.
keep_project() {
  local proj other fd
  proj=$(rec_get "$REC" uses)
  [ -n "$proj" ] || return 0
  exec {fd}>>"$DIR/claim.lock"
  flock -w 60 "$fd" || true
  for other in "$JOBS"/*.made; do
    if [ "$other" != "$REC" ] && [ "$(rec_get "$other" project)" = "$proj" ]; then echo "project=" >>"$other"; fi
  done
  exec {fd}>&-
}
cleanup() {
  local ids i
  trap ':' HUP INT TERM   # a second signal must not stop the removal half way
  [ -z "$fpid" ] || kill "$fpid" 2>/dev/null || true
  [ -z "$rpid" ] || kill -TERM "$rpid" 2>/dev/null || true   # the docker client first, or it may still create its container
  ids=$(timeout 10 docker ps -q --filter "label=docker-heavy=$TAG" 2>/dev/null || true)
  if [ -n "$ids" ]; then
    # shellcheck disable=SC2086  # one id a word
    timeout 20 docker kill $ids >/dev/null 2>&1 || true
  fi
  if [ -n "$rpid" ]; then
    for i in $(seq 1 100); do kill -0 "$rpid" 2>/dev/null || break; sleep 0.1; done
    kill -KILL -- "-$rpid" 2>/dev/null || true   # timeout leads its own process group
  fi
  if [ -n "$REC" ]; then
    if [ "$DETACHED" = 1 ] && [ "$RC" = 0 ]; then
      keep_project
      rm -f "$REC"; echo "docker-heavy.sh: started detached (-d): its containers are left running" >&2
    else unmake "$REC"; fi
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
    flock -w 5 9 & fpid=$!
    if wait "$fpid"; then fpid=""; break; fi
  else
    sleep 1 & fpid=$!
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
C_PATH="${DOCKER_HEAVY_C_PATH:-/mnt/c/Windows}" C_FLOOR="${DOCKER_HEAVY_C_FLOOR_GB:-25}" CACHE_CAP="${DOCKER_HEAVY_CACHE_CAP_GB:-20}"
[[ "$C_FLOOR" =~ ^[0-9]+$ ]] && [[ "$CACHE_CAP" =~ ^[0-9]+$ ]] || { echo "docker-heavy.sh: DOCKER_HEAVY_C_FLOOR_GB and DOCKER_HEAVY_CACHE_CAP_GB must be whole numbers of GB" >&2; exit 2; }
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
    sleep "$OLLAMA_POLL"
  done
fi
outside_notice >&2   # a notice only: the job starts either way
# First finish what an earlier job left behind (killed outright, a reboot, an engine that stopped answering).
for f in "$JOBS"/*.made; do
  if [ -e "$f" ] && ! rec_alive "$f"; then unmake "$f" stale; fi
done
# Then the two limits (header), after that clearing so it gets a chance to free room, and before this job makes anything.
if [ "$C_FLOOR" -gt 0 ] && [ -d "$C_PATH" ]; then
  free_kb=$(timeout -k 5 20 df -Pk "$C_PATH" 2>/dev/null | awk 'NR == 2 { print $4 }') || free_kb=""
  if ! [[ "$free_kb" =~ ^[0-9]+$ ]]; then
    echo "docker-heavy.sh: could not read how much C: has free: the floor of ${C_FLOOR} GB was not checked." >&2
  elif [ "$free_kb" -lt $(( C_FLOOR * 1048576 )) ]; then
    echo "docker-heavy.sh: not starting: C: has $(( free_kb / 1048576 )) GB free, under the floor of ${C_FLOOR} GB. Nothing was started. Free room on C: first." >&2
    exit 73
  fi
fi
if [ "$CACHE_CAP" -gt 0 ] && builds; then
  cache=$(timeout -k 5 60 docker buildx du 2>/dev/null | awk '$1 == "Total:" { print $2 }') || cache=""
  # "1.777GB", "512.3MB" or "0B", in powers of 1000, printed as tenths of a GB
  cache_gb=$(awk -v v="$cache" 'BEGIN { if (v !~ /^[0-9.]+[kMGT]?B$/) exit 1; n = v + 0; u = v; gsub(/[0-9.]/, "", u)
    f["B"] = 1e-9; f["kB"] = 1e-6; f["MB"] = 1e-3; f["GB"] = 1; f["TB"] = 1e3; printf "%.1f", n * f[u] }') || cache_gb=""
  if [ -z "$cache_gb" ]; then
    echo "docker-heavy.sh: could not read the size of Docker's build cache: the cap of ${CACHE_CAP} GB was not checked." >&2
  elif awk -v a="$cache_gb" -v b="$CACHE_CAP" 'BEGIN { exit !(a > b) }'; then
    echo "docker-heavy.sh: not starting: this job builds an image and Docker's build cache holds ${cache_gb} GB, over the cap of ${CACHE_CAP} GB. Nothing was started. This is a check before the run, not a limit Docker enforces. 'docker builder prune --max-used-space ${CACHE_CAP}GB' trims the cache; it deletes cache, so ask the hub first." >&2
    exit 73
  fi
fi
# Record what this run is about to make, before it makes it.
REC="$JOBS/$RUNID.made"
printf 'run=%s\nowner=%s\nstart=%s\n' "$RUNID" "$$" "$MYSTART" >"$REC"
if [ "$DETACHED" = 0 ]; then
  RUNTMP=$(mktemp -d "${TMPDIR:-/tmp}/dh-run.XXXXXX") && RUNTMP=$(cd "$RUNTMP" && pwd -P) || { echo "docker-heavy.sh: cannot make a temp folder" >&2; exit 75; }
  echo "tmp=$RUNTMP" >>"$REC"
fi
if [ "$KIND" = run ]; then
  while IFS= read -r v; do
    [ -n "$v" ] || continue
    # label only a volume that is not there yet: one that exists is never created again, and no listing means no create
    have=$(timeout -k 5 20 docker volume ls -q 2>/dev/null) || continue
    grep -qxF -e "$v" <<<"$have" || timeout -k 5 20 docker volume create "${labels[@]}" "$v" >/dev/null 2>&1 || true
  done < <(volumes_asked)
elif [ "$KIND" = compose ]; then
  if [ -z "$PROJECT" ]; then
    # the resolved file can hold settings values: it goes straight into the reader, which prints the project name and nothing else
    PROJECT=$(timeout -k 5 30 docker "${cmd[@]:1:$((CSUB - 1))}" config --format json 2>/dev/null \
      | python3 -I -c 'import json,sys
try: print(json.load(sys.stdin)["name"])
except Exception: pass' 2>/dev/null) || PROJECT=""
  fi
  [ "${cmd[$CSUB]}" != run ] || cmd=("${cmd[@]:0:$((CSUB + 1))}" "${labels[@]}" "${cmd[@]:$((CSUB + 1))}")
  if [[ "$PROJECT" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
    exec {CLAIM_FD}>>"$DIR/claim.lock"
    flock -w 60 "$CLAIM_FD" || true
    mine=1 f="label=com.docker.compose.project=$PROJECT"
    # anything of the project already there, or an engine that will not say: it is not this run's
    there=$(timeout 20 docker ps -aq --filter "$f" && timeout 20 docker volume ls -q --filter "$f" && timeout 20 docker network ls -q --filter "$f") || there=unknown
    [ -z "$there" ] || mine=0
    for other in "$JOBS"/*.made; do
      if [ "$other" != "$REC" ] && { [ "$(rec_get "$other" project)" = "$PROJECT" ] || [ "$(rec_get "$other" uses)" = "$PROJECT" ]; } && rec_alive "$other"; then mine=0; fi
    done
    if [ "$mine" = 1 ]; then echo "project=$PROJECT" >>"$REC"; else echo "uses=$PROJECT" >>"$REC"; fi
    exec {CLAIM_FD}>&-
  else
    echo "docker-heavy.sh: could not tell the compose project name: its containers, networks and volumes will not be removed" >&2
  fi
fi
# The watcher finishes the job if this script is killed outright. It must not hold the slot or the caller's output open.
if command -v setsid >/dev/null 2>&1; then
  setsid bash "${BASH_SOURCE[0]}" --after "$REC" </dev/null >/dev/null 2>&1 9>&- 8>&- {ALIVE_FD}>&- &
fi
# in the background and waited on, so a signal to this script runs cleanup at once (bash holds a
# trap until a foreground child ends); stdin passed on explicitly (a background job gets /dev/null).
# The timeout starts here, after the slot is taken: it counts run time only.
exec 3<&0
if [ -n "${RUNTMP:-}" ]; then export TMPDIR="$RUNTMP" DOCKER_HEAVY_TMP="$RUNTMP"; fi
nice -n 10 timeout --kill-after=30 "$TIMEOUT" "${cmd[@]}" <&3 &
rpid=$!
printf 'child=%s\nchildstart=%s\n' "$rpid" "$(proc_start "$rpid" 2>/dev/null || true)" >>"$REC"
RC=0; wait "$rpid" || RC=$?
rpid=""
exit "$RC"

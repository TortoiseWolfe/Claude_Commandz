#!/usr/bin/env bash
# Issue 713 (26 Dec 2026): a docker call that never answers must not keep lanes from coming back after a restart.
# The fake docker here ignores the request to stop (SIGTERM), as the real one did that morning, and never answers. The lane list, tmux,
# PowerShell, ssh-add, wsl.exe and lane.sh are all stubs: no real lane, Docker or Linux is touched. A `timeout` on PATH divides every limit
# in the scripts by 30 (never under 1 s) and then calls the real one, so a 4 minute limit takes 8 seconds and the scripts need no test hook.
#
#   bash tests/test_restart_hang.sh            the scripts in this checkout
#   bash tests/test_restart_hang.sh <folder>   the same checks against other copies of them (to see them fail on the old ones)
set -u
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SRC="$(cd "${1:-$(dirname "$0")/..}" && pwd -P)"
T="$(mktemp -d "${TMPDIR:-/tmp}/restart-hang.XXXXXX")"
PIDS="$T/docker.pids"; : >"$PIDS"
# A process counts as alive unless it is gone or only a zombie waiting to be reaped.
alive() { local s; s=$(sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | cut -c1-1) || return 1; [ -n "$s" ] && [ "$s" != Z ]; }
# A fake docker is `sleep` after its exec; only a pid that still is one gets killed (a reused pid is left alone).
hung_alive() {
  local p n=0
  while read -r p; do [ -n "$p" ] && [ "$(cat "/proc/$p/comm" 2>/dev/null)" = sleep ] && alive "$p" && n=$((n + 1)); done <"$PIDS"
  echo "$n"
}
reap() {
  local p
  while read -r p; do [ -n "$p" ] && [ "$(cat "/proc/$p/comm" 2>/dev/null)" = sleep ] && kill -KILL "$p" 2>/dev/null; done <"$PIDS"
  : >"$PIDS"
}
trap 'reap; rm -rf "$T"' EXIT
pass=0; fail=0
ok() { pass=$((pass + 1)); echo "ok   $1"; }
bad() { fail=$((fail + 1)); echo "FAIL $1"; }
check() { if eval "$2"; then ok "$1"; else bad "$1  [$2]"; fi; }

setup() {  # -> a fresh fake NX-01: $H (home), $S (scripts), $STATE, $CALLS
  H="$(mktemp -d "$T/home-XXXXXX")"; S="$H/.claude/scripts"; STATE="$H/.claude/state"; CALLS="$H/calls"
  mkdir -p "$S" "$STATE/lanes" "$H/.config/afa" "$H/bin" "$H/work"
  echo NX-01 >"$H/.config/afa/machine"
  : >"$CALLS"; : >"$H/lane.log"
  local f
  for f in openclaw_status_refresh.sh openclaw_gateway.sh openclaw_gateway.py fleet-up.sh docker_network_prune.sh; do cp "$SRC/$f" "$S/"; done
  for f in wsl_bridge_watchdog.py hub_inbox_archive.py hub_digest.py notes_check.py hours.py openclaw_dispatch.py openclaw_reconcile.py \
    tools_catalog.py script_drift.py machine_heartbeat.py gh_room.py lane_board.py; do
    printf 'open(%s, "a").write("%s\\n")\n' "'$CALLS'" "$f" >"$S/$f"
  done
  cat >"$S/openclaw_status_digest.py" <<'PY'
import sys
open(sys.argv[sys.argv.index("--out") + 1], "w").write("<!-- openclaw-status:begin -->\n<!-- openclaw-status:end -->\n")
PY
  for f in lane_watch.sh he_runner_watch.sh; do printf '#!/usr/bin/env bash\necho %s >>"%s"\n' "$f" "$CALLS" >"$S/$f"; done
  chmod +x "$S/"*.sh

  cat >"$H/bin/docker" <<SH
#!/usr/bin/env bash
# never answers, and does not stop when asked
echo "\$*" >>"$H/docker.log"
echo \$\$ >>"$PIDS"
trap '' TERM INT HUP
exec sleep 1000
SH
  cat >"$H/bin/timeout" <<'SH'
#!/usr/bin/env bash
opts=()
while [[ "${1:-}" == -* ]]; do
  case "$1" in -k) opts+=(-k 1); shift 2 ;; -s) opts+=(-s "$2"); shift 2 ;; *) opts+=("$1"); shift ;; esac
done
d=${1%s}; shift
secs=$((d / 30)); ((secs >= 1)) || secs=1
exec /usr/bin/timeout ${opts[@]+"${opts[@]}"} "$secs" "$@"
SH
  cat >"$H/bin/powershell" <<SH
#!/usr/bin/env bash
echo "BOOT=$(date -d '10 minutes ago' '+%Y-%m-%dT%H:%M:%S')"
SH
  cat >"$H/bin/tmux" <<SH
#!/usr/bin/env bash
case "\$1" in
  has-session) [ -s "$H/windows" ] ;;
  list-windows) cat "$H/windows" 2>/dev/null ;;
  *) : ;;
esac
SH
  cat >"$H/bin/lane.sh" <<SH
#!/usr/bin/env bash
echo "\$*" >>"$H/lane.log"
name=\$(printf '%s\n' "\$@" | grep -m1 '^2026')
if [ -n "\$name" ] && grep -qx "\$name" "$H/hang-lanes" 2>/dev/null; then echo \$\$ >>"$PIDS"; trap '' TERM INT HUP; exec sleep 1000; fi
SH
  printf '#!/usr/bin/env bash\nexit 0\n' >"$H/bin/ssh-add"
  printf '#!/usr/bin/env bash\ncat >/dev/null 2>&1\n' >"$H/bin/wsl.exe"
  chmod +x "$H/bin/"*
}
addlane() {  # <name>: a lane that was live before the outage, with a fresh hand-off
  local d="$STATE/lanes/2026-12-26-$1"
  printf '2026-12-26\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsid\t1\t-\ton\t-\t-\t-\t-\n' "$1" "$H/work" "$d/prompt.md" "$d/report.md" >>"$STATE/lanes/index.tsv"
  mkdir -p "$d"; echo "next step" >"$d/handoff.md"; echo report >"$d/report.md"
  echo "$1" >>"$STATE/lanes/live.tsv"
}
# A run gets 90 real seconds. 137 or 124 means it never ended by itself.
fleet() { HOME="$H" PATH="$H/bin:$PATH" POWERSHELL="$H/bin/powershell" TMUX_BIN="$H/bin/tmux" LANE_SH="$H/bin/lane.sh" \
  AFA_OC_GATEWAY=docker OPENCLAW_EXEC_LIMIT="${EXEC_LIMIT:-60}" SSH_AUTH_SOCK="$H/agent" /usr/bin/timeout -s KILL 90 "$@" >>"$H/run.log" 2>&1 </dev/null; }
restarts() { grep -c -- "--restart.* $1 " "$H/lane.log"; }
settle() { sleep 3; }   # time for the one-second kill after a limit, on a loaded machine
LIB="$(cd "$(dirname "$0")/.." && pwd -P)"
why() {  # <label> <status> <seconds>: what a failed run left, so a runner's log says where it stuck
  echo "--- $1: status $2 after $3 s; docker was asked:"; cat "$H/docker.log" 2>/dev/null
  echo "--- the run's own output:"; tail -n 25 "$H/run.log" 2>/dev/null
  echo "--- processes of this test (through the redacting helper):"
  bash "$LIB/ps_redacted.sh" ps -eo pid,ppid,pgid,etimes,args 2>&1 | grep -F -e "$T" -e 'sleep 1000' -e 'timeout ' | cut -c1-200
}

# 1. The whole 15-minute refresh with a docker that never answers, and one service that keeps a container.
setup
addlane 2026-12-26-alpha
addlane 2026-12-26-beta
printf 'box\t1\t%s\tfalse\techo started >>%s\tbox-1\techo recreated >>%s\n' "$H/work" "$H/service.log" "$H/service.log" >"$H/.config/afa/services.tsv"
start=$SECONDS
fleet bash "$S/openclaw_status_refresh.sh"; rc=$?
took=$((SECONDS - start))
settle
[ $rc -ne 137 ] && [ $rc -ne 124 ] && [ "$(hung_alive)" = 0 ] || why "first refresh" "$rc" "$took"
check "the refresh run ends by itself" '[ $rc -ne 137 ] && [ $rc -ne 124 ]'
check "docker was really asked (the fake one was on the path)" '[ -s "$H/docker.log" ]'
check "no hung docker call is left behind" '[ "$(hung_alive)" = 0 ]'
check "both lanes are restarted" '[ "$(restarts 2026-12-26-alpha)" = 1 ] && [ "$(restarts 2026-12-26-beta)" = 1 ]'
check "a container docker will not answer about is left alone" '[ ! -e "$H/service.log" ] && ! grep -qE "^rm " "$H/docker.log"'
check "the record says why it was left alone" 'cat "$STATE"/recovery/*.md | grep -q "docker did not answer about container box-1"'
reap
: >"$CALLS"
start=$SECONDS
fleet bash "$S/openclaw_status_refresh.sh"; rc=$?
took=$((SECONDS - start))
settle
[ "$(hung_alive)" = 0 ] || why "second refresh" "$rc" "$took"
check "the next run is not turned away" '[ $rc -ne 137 ] && grep -qx hub_digest.py "$CALLS"'
check "and it leaves no hung docker call either" '[ "$(hung_alive)" = 0 ]'
reap

# 2. The restart run on its own: one lane start hangs, the lane behind it still starts, and the hung one gets one more try and no third.
setup
addlane 2026-12-26-stuck
addlane 2026-12-26-after
echo 2026-12-26-stuck >"$H/hang-lanes"
fleet bash "$S/fleet-up.sh"; rc=$?
settle
check "a hung lane start: the run ends" '[ $rc -ne 137 ]'
check "a hung lane start: the lane behind it still starts" '[ "$(restarts 2026-12-26-after)" = 1 ]'
check "a hung lane start: the hung one is stopped" '[ "$(hung_alive)" = 0 ]'
check "a hung lane start: it is kept for one more run" 'grep -q "^2026-12-26-stuck" "$STATE/fleet-up.pending"'
reap
echo 2026-12-26-after >"$H/windows"
fleet bash "$S/fleet-up.sh"
settle
check "second timeout: the run gives up on that lane" '[ "$(restarts 2026-12-26-stuck)" = 2 ] && ! grep -q "stuck" "$STATE/fleet-up.pending" 2>/dev/null'
check "second timeout: the inbox says to start it by hand" 'grep -q "start it by hand" "$STATE/hub-inbox.md"'
reap

# 3. A service check that looks for a process by name does not find the limit around itself.
setup
addlane 2026-12-26-alpha
marker="zq-ghost-$$-$RANDOM"
printf 'ghost\t1\t%s\tpgrep -f %s\techo started >>%s\n' "$H/work" "$marker" "$H/service.log" >"$H/.config/afa/services.tsv"
fleet bash "$S/fleet-up.sh"
check "a pgrep -f check for a job that is not running starts the job" 'grep -qx started "$H/service.log"'

# 4. A shell exec into the gateway has a limit of its own.
setup
start=$SECONDS
EXEC_LIMIT=4 fleet python3 "$S/openclaw_gateway.py" exec -- true
took=$((SECONDS - start))   # the time tells whether the gateway's own limit ended it (old copies: the 90 s guard of this test did)
settle
check "a gateway exec that never answers ends by itself (took ${took} s)" '[ "$took" -lt 60 ]'
check "and leaves nothing behind" '[ "$(hung_alive)" = 0 ]'
reap
# The caller's limit on a captured exec, as the refresh uses it: the stuck call must not outlive it and hold the capture open.
start=$SECONDS
fleet bash -c 'out=$(timeout -k 5 30 python3 "$1" exec -- true)' _ "$S/openclaw_gateway.py"
took=$((SECONDS - start))
settle
check "a caller's limit on a gateway exec ends it (took ${took} s)" '[ "$took" -lt 30 ]'
check "and leaves no stuck call behind" '[ "$(hung_alive)" = 0 ]'
reap

# 5. Lanes parked for a later run, with the key unlocked, are named in the inbox after 20 minutes: once.
setup
addlane 2026-12-26-parked
printf '2026-12-26-parked\t1798300000\n' >"$STATE/fleet-up.pending"
beat() { FLEET_NOW=$1 fleet bash "$S/fleet-up.sh" --heartbeat; }
told() { grep -c "lanes still not restarted" "$STATE/hub-inbox.md" 2>/dev/null; }
beat 1798300000
beat 1798301140
check "parked lanes: nothing said before 20 minutes" '[ ! -e "$STATE/hub-inbox.md" ]'
beat 1798301200
beat 1798301260
check "parked lanes: one inbox line after 20 minutes, not two" '[ "$(told)" = 1 ]'
check "parked lanes: the line names the lane" 'grep -q "2026-12-26-parked" "$STATE/hub-inbox.md"'

echo "passed $pass, failed $fail"
[ "$fail" = 0 ]

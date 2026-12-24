#!/usr/bin/env bash
# Tests for the machine switch in openclaw_status_refresh.sh and the per-machine runner name in he_runner_watch.sh (fleet review finding 3,
# 28 Oct 2026): NX-01 runs every step; any other machine runs only the keeper steps (the runner watch is one of them). Stub scripts record
# what ran; nothing real is touched.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SRC="$(cd "$(dirname "$0")/.." && pwd -P)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/status-machine.XXXXXX")"
PIDS="$TMP/children.pids"   # every background child a stub starts appends its pid here (checks 5 and 5b)
REAPED="$TMP/children.reaped"   # the pids already killed: check 6 reads these; the live file above is emptied after each kill
: >"$PIDS"; : >"$REAPED"
# Kill every child still in the live file by its exact pid (never by pattern), then move its pid to the reaped file and empty the live one. A
# pid is therefore killed once only: a dead child's pid can be reused by an unrelated process, which a second kill would hit. The live file is
# read again each time: a second refresh run starts a second child.
reap_children() {
  local p todo; todo="$(cat "$PIDS")"; : >"$PIDS"
  for p in $todo; do kill "$p" 2>/dev/null || true; printf '%s\n' "$p" >>"$REAPED"; done
}
trap 'reap_children; rm -rf "$TMP"' EXIT
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
# A child counts as alive unless it is gone or only a zombie waiting to be reaped.
alive() { local s; s=$(sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | cut -c1-1) || return 1; [ -n "$s" ] && [ "$s" != Z ]; }

setup() {  # <machine> -> $H (home), $S (scripts dir), $CALLS
  H="$TMP/home-$1"; S="$H/.claude/scripts"; CALLS="$H/calls"
  mkdir -p "$S" "$H/.claude/state" "$H/.config/afa" "$H/bin"
  echo "$1" >"$H/.config/afa/machine"
  cp "$SRC/openclaw_status_refresh.sh" "$S/"
  : >"$CALLS"
  local f
  for f in wsl_bridge_watchdog.py hub_inbox_archive.py hub_digest.py notes_check.py hours.py openclaw_dispatch.py openclaw_reconcile.py openclaw_status_digest.py; do
    printf 'import sys\nopen(%s, "a").write("%s\\n")\nsys.exit(0)\n' "'$CALLS'" "$f" >"$S/$f"
  done
  cat >"$S/lane_board.py" <<PY
import sys
open("$CALLS", "a").write("lane_board.py " + " ".join(sys.argv[1:]) + "\\n")
PY
  for f in lane_watch.sh he_runner_watch.sh fleet-up.sh; do
    printf '#!/usr/bin/env bash\necho %s >>"%s"\n' "$f" "$CALLS" >"$S/$f"; chmod +x "$S/$f"
  done
  printf '#!/usr/bin/env bash\necho wsl.exe >>"%s"\ncat >/dev/null\n' "$CALLS" >"$H/bin/wsl.exe"; chmod +x "$H/bin/wsl.exe"
}
run_refresh() { HOME="$H" PATH="$H/bin:$PATH" bash "$S/openclaw_status_refresh.sh" >/dev/null 2>&1 || true; }

# 1. Another machine runs only the keeper steps: bridge probe, recovery check (fleet-up.sh), lane recycle, inbox archive, the runner watch,
# hub digest.
setup NCC-TEST
run_refresh
got="$(sort "$CALLS" | tr '\n' ' ')"
[ "$got" = "fleet-up.sh he_runner_watch.sh hub_digest.py hub_inbox_archive.py lane_board.py tick --full --keep-github lane_watch.sh wsl_bridge_watchdog.py " ] || fail "a keeper machine runs only the keeper steps (ran: $got)"; ok

# 1b. The runner watch runs on a keeper machine too (15 Dec 2026: the tower's runners sat offline after a WSL restart because this branch
# exited before the watch). The watch decides per repo and per machine name what to start; here it is a stub and only its call is checked.
grep -qx he_runner_watch.sh "$CALLS" || fail "a machine file that is not NX-01 reaches the runner watch (ran: $(tr '\n' ' ' <"$CALLS"))"; ok

# 1c. A runner watch that fails does not stop the keeper's own digest on the tower. (A watch that hangs is cut off by its `timeout 120` in the
# script, too long for a test to wait out, so only the failure is run here.)
setup NCC-TEST
printf '#!/usr/bin/env bash\necho he_runner_watch.sh >>"%s"\nexit 1\n' "$CALLS" >"$S/he_runner_watch.sh"
run_refresh
grep -qx he_runner_watch.sh "$CALLS" && grep -qx hub_digest.py "$CALLS" || fail "a failing runner watch on the tower does not stop the digest (ran: $(tr '\n' ' ' <"$CALLS"))"; ok

# 2. NX-01 runs the rest too.
setup NX-01
run_refresh
for want in fleet-up.sh he_runner_watch.sh notes_check.py openclaw_dispatch.py openclaw_reconcile.py hub_digest.py lane_watch.sh; do
  grep -qx "$want" "$CALLS" || fail "NX-01 runs $want (ran: $(tr '\n' ' ' <"$CALLS"))"
done
grep -qx 'lane_board.py tick --full --keep-github' "$CALLS" || fail "NX-01 runs the full lane-board tick"; ok

# 2b. Inside the release hold (gh_room.py hold exits 75) no step that reads GitHub runs; the lane watcher still does.
setup NX-01
printf 'import sys\nsys.exit(75)\n' >"$S/gh_room.py"
run_refresh
grep -qx lane_watch.sh "$CALLS" || fail "held: the lane watcher still runs (ran: $(tr '\n' ' ' <"$CALLS"))"; ok
for no in notes_check.py openclaw_dispatch.py openclaw_status_digest.py hub_digest.py; do
  ! grep -qx "$no" "$CALLS" || fail "held: $no must sit the release window out (ran: $(tr '\n' ' ' <"$CALLS"))"; ok
done
rm "$S/gh_room.py"   # the next NX-01 setup reuses this home

# 3. A missing machine file counts as another machine (doing less is the safe mistake).
setup NCC-TEST
rm "$H/.config/afa/machine"
run_refresh
! grep -qx he_runner_watch.sh "$CALLS" || fail "no machine file: the runner watch does not run"; ok

# 4. The runner name is per machine: the tower asks GitHub about its own name, never NX-01's, and starts nothing without its own folder.
setup NCC-TEST
cp "$SRC/he_runner_watch.sh" "$S/"
ARGS="$H/gh-args"
cat >"$H/bin/gh" <<GH
#!/usr/bin/env bash
echo "\$*" >>"$ARGS"
case "\$*" in *RUNNER_LABEL*) echo workstation ;; esac
GH
chmod +x "$H/bin/gh"
HOME="$H" PATH="$H/bin:$PATH" bash "$S/he_runner_watch.sh" --check >/dev/null 2>&1 || true
grep -q 'ncc-test-wsl2' "$ARGS" || fail "the tower looks up its own runner name: $(cat "$ARGS")"; ok
! grep -q 'workstation-wsl2' "$ARGS" || fail "the tower never names NX-01's runner"; ok
HOME="$H" PATH="$H/bin:$PATH" bash "$S/he_runner_watch.sh" >/dev/null 2>&1 || fail "no runner folder on the tower is not an error"; ok
! grep -q 'registration-token' "$ARGS" || fail "the tower never asks for a registration token without a runner folder"; ok


# 5. A long-lived child of fleet-up.sh (a tmux server) must not keep the refresh lock: the next run is not turned away (4 Nov 2026: the digest
# was not rebuilt for 17 hours because the tmux server fleet-up started held the lock).
setup NCC-TEST
printf '#!/usr/bin/env bash\necho fleet-up.sh >>"%s"\nsleep 40 </dev/null >/dev/null 2>&1 &\necho $! >>"%s"\n' "$CALLS" "$PIDS" >"$S/fleet-up.sh"
run_refresh
: >"$CALLS"
run_refresh
reap_children
grep -qx hub_digest.py "$CALLS" || fail "a child of fleet-up.sh kept the refresh lock: the next run did nothing (ran: $(tr '\n' ' ' <"$CALLS"))"; ok

# 5b. The same holds for a runner the watch starts, on both branches: the watch starts long-lived runners, and one that kept the lock would turn
# the next refresh away (issue 380). The stub watch leaves a background child behind, as a started runner does.
for m in NCC-TEST NX-01; do
  setup "$m"
  printf '#!/usr/bin/env bash\necho he_runner_watch.sh >>"%s"\nsleep 40 </dev/null >/dev/null 2>&1 &\necho $! >>"%s"\n' "$CALLS" "$PIDS" >"$S/he_runner_watch.sh"
  run_refresh
  : >"$CALLS"
  run_refresh
  reap_children
  grep -qx hub_digest.py "$CALLS" || fail "$m: a runner started by the runner watch kept the refresh lock: the next run did nothing (ran: $(tr '\n' ' ' <"$CALLS"))"; ok
done

# 6. The test leaves nothing running: every child the stubs started is gone (issue 384).
reap_children   # anything a late stub added since the last kill
sleep 1
[ -s "$REAPED" ] || fail "no background child was recorded: the stubs did not leave one, so this check proves nothing"
while read -r p; do
  [ -n "$p" ] || continue
  ! alive "$p" || fail "a background child the test started (pid $p) is still running"
done <"$REAPED"; ok

printf 'ok: %s checks\n' "$checks"

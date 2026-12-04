#!/usr/bin/env bash
# Tests for lane_watch.sh: the Docker-down wake (Claude_Commandz issue 213). Every poll runs docker_down_watch.py --check; a "docker: ..." line it prints
# wakes the hub with reason code "docker". Shared setup: lane_watch_common.sh. The check is a fake here (its own tests are tests/test_docker_down_watch.py);
# nothing asks real Docker.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

# The classifier and the code table.
got=$(wake_classify "docker: the Docker engine on NX-01 has been down for 31 minutes.")
if [ "$got" = "docker -" ]; then echo "ok   a docker line maps to the docker code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi
if [ "$(wake_code docker)" = docker ]; then echo "ok   wake_code knows docker"; else echo "FAIL wake_code docker"; failures=$((failures + 1)); fi

# A watcher with a fake check that prints one line wakes the hub with it, first line WAKE-REASON docker.
fake_check="$TMP/fake-docker-watch.py"
printf 'import os, sys\nsys.stdout.write(open(os.environ["FAKE_DOCKER_OUT"]).read() if os.path.exists(os.environ["FAKE_DOCKER_OUT"]) else "")\nopen(os.environ["FAKE_DOCKER_CALLS"], "a").write("ran\\n")\n' > "$fake_check"
export FAKE_DOCKER_OUT="$TMP/docker-out" FAKE_DOCKER_CALLS="$TMP/docker-calls"
dk_watch() { # dk_watch <out> [script]
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" DOCKER_DOWN_WATCH_PY="${2:-$fake_check}" LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
}
: > "$FAKE_DOCKER_CALLS"
printf 'docker: the Docker engine on NX-01 has been down for 33 minutes. Every check that runs in a container fails until it is started.\n' > "$FAKE_DOCKER_OUT"
dk_watch "$TMP/dk-out1"
if [ "$(head -n 1 "$TMP/dk-out1")" = "WAKE-REASON docker" ] && grep -q '^docker: the Docker engine on NX-01 has been down for 33 minutes' "$TMP/dk-out1"; then
  echo "ok   a docker line from the check wakes the hub with WAKE-REASON docker"
else echo "FAIL docker wake: $(cat "$TMP/dk-out1")"; failures=$((failures + 1)); fi

# A check that prints nothing wakes nobody, and it is run on each poll.
: > "$FAKE_DOCKER_OUT"; : > "$FAKE_DOCKER_CALLS"
dk_watch "$TMP/dk-out2"
if ! grep -q '^docker: ' "$TMP/dk-out2" && [ -s "$FAKE_DOCKER_CALLS" ]; then echo "ok   an empty docker check is run on each poll and wakes nobody"; else echo "FAIL quiet check: $(cat "$TMP/dk-out2")"; failures=$((failures + 1)); fi

# Text that is not a docker line never wakes (the check keeps only lines that start "docker: ").
printf 'Traceback (most recent call last):\n  boom\n' > "$FAKE_DOCKER_OUT"
dk_watch "$TMP/dk-out3"
if ! grep -q 'Traceback' "$TMP/dk-out3"; then echo "ok   a broken check's output is not passed on as a wake"; else echo "FAIL broken check leaked: $(cat "$TMP/dk-out3")"; failures=$((failures + 1)); fi

# A missing check script is skipped without a word.
dk_watch "$TMP/dk-out4" "$TMP/not-there.py"
if ! grep -q '^docker' "$TMP/dk-out4"; then echo "ok   a missing docker check script is skipped"; else echo "FAIL missing script: $(cat "$TMP/dk-out4")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch docker tests passed"

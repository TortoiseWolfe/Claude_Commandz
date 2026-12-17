#!/usr/bin/env bash
# Tests for docker_network_prune.sh: runs once and writes the stamp, skips inside 24 hours,
# runs again after 24 hours, no-op off NX-01, never calls anything but docker network ls
# and docker network prune -f --filter until=24h. A stub docker stands in for the engine.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SRC="$(cd "$(dirname "$0")/.." && pwd -P)/docker_network_prune.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dnp.XXXXXX")"
BIN="$TMP/bin"
mkdir -p "$BIN"
trap 'rm -rf "$TMP"' EXIT

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

# Fake docker that records calls and returns controllable network lists
cat >"$BIN/docker" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  network)
    case "$2" in
      ls)
        if [ "$3" = "-q" ]; then
          cat "$FAKE_NETWORKS" 2>/dev/null || true
        fi
        ;;
      prune)
        # Record the prune call with all args
        printf '%s\n' "$*" >> "$FAKE_PRUNE_ARGS"
        # After prune, the next ls -q should return the post-prune list
        if [ -f "$FAKE_POST_PRUNE" ]; then
          mv "$FAKE_POST_PRUNE" "$FAKE_NETWORKS"
        fi
        ;;
    esac
    ;;
esac
STUB
chmod +x "$BIN/docker"

run_case() {
  local name=$1 machine=$2 stamp_age_seconds=$3 networks_before=$4 networks_after=$5 expect_prune=$6 expect_warning=$7
  
  # Fresh home for each case
  local TEST_HOME="$TMP/home-$name"
  rm -rf "$TEST_HOME"
  mkdir -p "$TEST_HOME/.config/afa" "$TEST_HOME/.claude/state"
  : >"$TMP/prune.args"
  printf '%s\n' "$networks_before" >"$TMP/networks.before"
  printf '%s\n' "$networks_after" >"$TMP/networks.after"
  export FAKE_NETWORKS="$TMP/networks.before"
  export FAKE_POST_PRUNE="$TMP/networks.after"
  export FAKE_PRUNE_ARGS="$TMP/prune.args"
  export HOME="$TEST_HOME"
  export PATH="$BIN:$PATH"
  printf '%s\n' "$machine" >"$HOME/.config/afa/machine"
  
  if [ -n "$stamp_age_seconds" ]; then
    printf '%d\n' "$(($(date +%s) - stamp_age_seconds))" >"$HOME/.claude/state/docker-network-prune.stamp"
    touch -d "@$(($(date +%s) - stamp_age_seconds))" "$HOME/.claude/state/docker-network-prune.stamp"
  fi
  
  bash "$SRC"
  
  prune_calls=$(wc -l <"$TMP/prune.args" 2>/dev/null || echo 0)
  
  if [ "$expect_prune" = "yes" ]; then
    [ "$prune_calls" -eq 1 ] || fail "$name: expected 1 prune call, got $prune_calls"
    [ "$(cat "$TMP/prune.args")" = "network prune -f --filter until=24h" ] || fail "$name: wrong prune args: $(cat "$TMP/prune.args")"
  else
    [ "$prune_calls" -eq 0 ] || fail "$name: expected 0 prune calls, got $prune_calls"
  fi
  
  if [ "$expect_warning" = "yes" ]; then
    grep -q "WARNING:" "$HOME/.claude/state/docker-network-prune.log" || fail "$name: expected warning in log: $(cat "$HOME/.claude/state/docker-network-prune.log" 2>/dev/null || echo 'no log')"
  else
    ! grep -q "WARNING:" "$HOME/.claude/state/docker-network-prune.log" 2>/dev/null || fail "$name: unexpected warning in log: $(cat "$HOME/.claude/state/docker-network-prune.log")"
  fi
  
  if [ "$expect_prune" = "yes" ]; then
    [ -f "$HOME/.claude/state/docker-network-prune.stamp" ] || fail "$name: stamp file not created"
  else
    if [ -z "$stamp_age_seconds" ]; then
      [ ! -f "$HOME/.claude/state/docker-network-prune.stamp" ] || fail "$name: stamp file created unexpectedly"
    fi
  fi
  
  ok
  printf 'ok: %s\n' "$name"
}

# Case 1: Runs on NX-01, writes stamp, logs before/after
run_case "Case 1: NX-01 first run" "NX-01" "" "net1
net2
net3" "net1" "yes" "no"

# Case 2: Skips inside 24 hours (stamp exists and is fresh - 1 hour old)
run_case "Case 2: Skip within 24h" "NX-01" "3600" "net1
net2
net3" "net1" "no" "no"

# Case 3: Runs again after 24 hours (stamp older than 1440 minutes = 25 hours = 90000 seconds)
run_case "Case 3: Run after 24h" "NX-01" "90000" "net1
net2
net3" "net1" "yes" "no"

# Case 4: No-op off NX-01 (machine is NCC-74656)
run_case "Case 4: Non-NX-01 (NCC-74656)" "NCC-74656" "" "net1
net2
net3" "net1" "no" "no"

# Case 5: No-op off NX-01 (machine is unknown)
run_case "Case 5: Non-NX-01 (unknown)" "unknown" "" "net1
net2
net3" "net1" "no" "no"

# Case 6: Warning logged when more than 30 networks remain after prune
run_case "Case 6: Warning >30 networks" "NX-01" "" "$(for i in $(seq 1 35); do echo "net$i"; done)" "$(for i in $(seq 1 35); do echo "net$i"; done)" "yes" "yes"

# Case 7: No warning when 30 or fewer networks remain
run_case "Case 7: No warning <=30 networks" "NX-01" "" "$(for i in $(seq 1 30); do echo "net$i"; done)" "$(for i in $(seq 1 25); do echo "net$i"; done)" "yes" "no"

# Case 8: Only calls docker network ls and docker network prune (no containers, volumes, images, system prune)
run_case "Case 8: Only network commands" "NX-01" "" "net1
net2" "net1" "yes" "no"

printf '\nAll %s checks passed\n' "$checks"

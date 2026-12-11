#!/usr/bin/env bash
# Tests for lane_watch.sh: the low-memory warning (check_memory, Claude_Commandz issue 37). 7 Nov 2026: the tower ran out of memory twice (an uncapped container at
# 7.7 GB, then two test stacks beside an Ollama container) and the system killed the lane watcher both times. Every poll reads MemAvailable (a fake file here); under
# LANE_WATCH_LOW_MEM_MB the hub is woken once per low spell with a "memory: ..." line naming the biggest containers (a fake stats command here).
# Shared setup: lane_watch_common.sh. Nothing asks real Docker and no real /proc/meminfo is read.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

got=$(wake_classify "memory: only 2100 MB available (under 3072 MB); biggest containers: ace 7900 MB")
if [ "$got" = "memory -" ] && [ "$(wake_code memory)" = memory ]; then echo "ok   a memory line maps to the memory wake code with no lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi

MI="$TMP/meminfo"; ST="$TMP/stats.sh"
printf '#!/usr/bin/env bash\nprintf "small-one 120MiB / 15GiB\\nace-step 7.7GiB / 15GiB\\nollama 2.5GiB / 15GiB\\nweb 300MiB / 15GiB\\nodd 90kB / 1GiB\\n"\n' > "$ST"; chmod +x "$ST"
lm_watch() { # lm_watch <available kB> <out> [limit MB]
  printf 'MemTotal:       16000000 kB\nMemAvailable:   %s kB\n' "$1" > "$MI"
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_MEMINFO="$MI" LANE_WATCH_DOCKER_STATS="$ST" \
      LANE_WATCH_LOW_MEM_MB="${3:-3072}" LANE_WATCH_POLL=1 timeout 6 bash "$SCRIPT" --max-min 5 rl > "$2" 2>&1 ) || true
}

rm -f "$rl_dir"/.lowmem
lm_watch 2000000 "$TMP/lm-out1"
if [ "$(head -n 1 "$TMP/lm-out1")" = "WAKE-REASON memory" ] && grep -q '^memory: only 1953 MB available (under 3072 MB); biggest containers: ace-step 7884 MB, ollama 2560 MB, web 300 MB\.' "$TMP/lm-out1"; then
  echo "ok   under 3 GB the hub is woken with WAKE-REASON memory and the three biggest containers, largest first"
else echo "FAIL low wake: $(cat "$TMP/lm-out1")"; failures=$((failures + 1)); fi

lm_watch 2000000 "$TMP/lm-out2"
if ! grep -q '^memory: ' "$TMP/lm-out2"; then echo "ok   memory still low in the same spell is not named again"; else echo "FAIL repeated: $(cat "$TMP/lm-out2")"; failures=$((failures + 1)); fi

lm_watch 3300000 "$TMP/lm-out3"
if ! grep -q '^memory: ' "$TMP/lm-out3" && [ -e "$rl_dir/.lowmem" ]; then echo "ok   just over the line is not yet 'recovered' (no new warning, spell stays open)"; else echo "FAIL hysteresis: $(cat "$TMP/lm-out3")"; failures=$((failures + 1)); fi

lm_watch 4000000 "$TMP/lm-out4"
if ! grep -q '^memory: ' "$TMP/lm-out4" && [ ! -e "$rl_dir/.lowmem" ]; then echo "ok   memory well back over the line closes the spell"; else echo "FAIL recovery: $(cat "$TMP/lm-out4")"; failures=$((failures + 1)); fi

lm_watch 2000000 "$TMP/lm-out5"
if grep -q '^memory: only' "$TMP/lm-out5"; then echo "ok   a new low spell after recovery is named again"; else echo "FAIL second spell: $(cat "$TMP/lm-out5")"; failures=$((failures + 1)); fi

rm -f "$rl_dir"/.lowmem
lm_watch 8000000 "$TMP/lm-out6"
if ! grep -q '^memory: ' "$TMP/lm-out6"; then echo "ok   plenty of memory says nothing"; else echo "FAIL plenty: $(cat "$TMP/lm-out6")"; failures=$((failures + 1)); fi

rm -f "$rl_dir"/.lowmem
printf '#!/usr/bin/env bash\nexit 1\n' > "$ST"
lm_watch 2000000 "$TMP/lm-out7"
if grep -q '^memory: only 1953 MB available (under 3072 MB)\. ' "$TMP/lm-out7" && ! grep -q 'biggest containers' "$TMP/lm-out7"; then echo "ok   a stats command that fails leaves the container list out but still warns"
else echo "FAIL no docker: $(cat "$TMP/lm-out7")"; failures=$((failures + 1)); fi

rm -f "$rl_dir"/.lowmem
lm_watch 2000000 "$TMP/lm-out8" 0
if ! grep -q '^memory: ' "$TMP/lm-out8"; then echo "ok   LANE_WATCH_LOW_MEM_MB=0 turns the warning off"; else echo "FAIL off switch: $(cat "$TMP/lm-out8")"; failures=$((failures + 1)); fi

printf 'nothing useful\n' > "$MI"
rm -f "$rl_dir"/.lowmem
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" LANE_WATCH_MEMINFO="$MI" LANE_WATCH_LOW_MEM_MB=3072 LANE_WATCH_POLL=1 timeout 6 bash "$SCRIPT" --max-min 5 rl > "$TMP/lm-out9" 2>&1 ) || true
if ! grep -q '^memory: ' "$TMP/lm-out9"; then echo "ok   an unreadable meminfo says nothing"; else echo "FAIL unreadable: $(cat "$TMP/lm-out9")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch low-memory tests passed"

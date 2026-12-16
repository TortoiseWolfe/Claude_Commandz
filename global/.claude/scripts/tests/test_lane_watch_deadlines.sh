#!/usr/bin/env bash
# Tests for lane_watch.sh: the deadline wake (spec section 3). The poll runs hub_digest.py --deadlines-check; any "deadline: ..." line it prints wakes the
# hub with reason code "deadline" and the row id as the lane. Shared setup: lane_watch_common.sh. The digest is a fake here (its own tests are
# tests/test_hub_digest_deadlines.py); nothing reads the live list.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
. "$(dirname "${BASH_SOURCE[0]}")/lane_watch_common.sh"

# The classifier and the code table.
got=$(wake_classify "deadline: hack4hack-r1-runit TODAY due Mon 30 Nov 1:29 PM ET: NEEDS JONATHAN NOW: films the demo")
if [ "$got" = "deadline hack4hack-r1-runit" ]; then echo "ok   a deadline line maps to the deadline code with the row id as its lane"; else echo "FAIL classify: got '$got'"; failures=$((failures + 1)); fi
if [ "$(wake_code deadline)" = deadline ]; then echo "ok   wake_code knows deadline"; else echo "FAIL wake_code deadline"; failures=$((failures + 1)); fi

# A watcher with a fake digest that prints one deadline line wakes the hub with it, first line WAKE-REASON deadline.
fake_digest="$TMP/fake-hub-digest.py"
cat > "$fake_digest" <<'PY'
import os, sys
if "--deadlines-check" in sys.argv:
    text = open(os.environ["FAKE_DEADLINE_OUT"]).read() if os.path.exists(os.environ["FAKE_DEADLINE_OUT"]) else ""
    sys.stdout.write(text)
    open(os.environ["FAKE_DEADLINE_CALLS"], "a").write("ran\n")
PY
export FAKE_DEADLINE_OUT="$TMP/deadline-out" FAKE_DEADLINE_CALLS="$TMP/deadline-calls"
dl_watch() { # dl_watch <out>
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" HUB_DIGEST_PY="$fake_digest" LANE_WATCH_POLL=1 \
      timeout 6 bash "$SCRIPT" --max-min 5 rl > "$1" 2>&1 ) || true
}
: > "$FAKE_DEADLINE_CALLS"
printf 'deadline: base44-nitro-freeze 2 DAYS due Wed 2 Dec 6:00 PM ET: UNOWNED: Land the band-page tickets\n' > "$FAKE_DEADLINE_OUT"
dl_watch "$TMP/dl-out1"
if [ "$(head -n 1 "$TMP/dl-out1")" = "WAKE-REASON deadline" ] && grep -q '^deadline: base44-nitro-freeze 2 DAYS due Wed 2 Dec 6:00 PM ET: UNOWNED: ' "$TMP/dl-out1"; then
  echo "ok   a deadline line from the check wakes the hub with WAKE-REASON deadline"
else echo "FAIL deadline wake: $(cat "$TMP/dl-out1")"; failures=$((failures + 1)); fi
if grep -q "$(printf '\tdeadline\tbase44-nitro-freeze$')" "$rl_dir/wake.log" 2>/dev/null || grep -q "$(printf '\tdeadline\tbase44-nitro-freeze$')" "${LANE_WATCH_WAKE_LOG:-$rl_dir/wake.log}" 2>/dev/null; then
  echo "ok   the wake log records the deadline code and the row id"
else echo "FAIL wake log row: $(cat "$rl_dir/wake.log" 2>/dev/null | tail -2)"; failures=$((failures + 1)); fi

# A check that prints nothing wakes nobody; the watcher runs to its time limit without a deadline wake.
: > "$FAKE_DEADLINE_OUT"; : > "$FAKE_DEADLINE_CALLS"
dl_watch "$TMP/dl-out2"
if ! grep -q '^deadline: ' "$TMP/dl-out2" && [ -s "$FAKE_DEADLINE_CALLS" ]; then echo "ok   an empty deadline check is run on each poll and wakes nobody"; else echo "FAIL quiet check: $(cat "$TMP/dl-out2") calls=$(wc -l < "$FAKE_DEADLINE_CALLS")"; failures=$((failures + 1)); fi

# Text that is not a deadline line never wakes (the check keeps only lines that start "deadline: ").
printf 'Traceback (most recent call last):\n  boom\n' > "$FAKE_DEADLINE_OUT"
dl_watch "$TMP/dl-out3"
if ! grep -q 'Traceback' "$TMP/dl-out3"; then echo "ok   a broken check's output is not passed on as a wake"; else echo "FAIL broken check leaked: $(cat "$TMP/dl-out3")"; failures=$((failures + 1)); fi

# A missing digest script is skipped without a word.
( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" HUB_DIGEST_PY="$TMP/not-there.py" LANE_WATCH_POLL=1 timeout 5 bash "$SCRIPT" --max-min 5 rl > "$TMP/dl-out4" 2>&1 ) || true
if ! grep -q '^deadline' "$TMP/dl-out4"; then echo "ok   a missing digest script is skipped"; else echo "FAIL missing digest: $(cat "$TMP/dl-out4")"; failures=$((failures + 1)); fi

# Issue 318: the REAL digest check, fixed clock, one row due in 44 minutes whose owner carries NX-01's tag and whose next step carries the [Jonathan] marker. The tower
# (NCC-74656) is told of the tier once, as owned elsewhere, and never "NEEDS JONATHAN NOW"; NX-01, which holds the row, is told "NEEDS JONATHAN NOW".
real_digest="$TMP/real-digest-wrapper.py"
cat > "$real_digest" <<'PY'
import os, runpy, sys
here = os.environ["DIGEST_DIR"]
sys.path.insert(0, here)
import deadlines as dl
work = os.environ["DIGEST_WORK"]
row = dict(id="hack", due="2026-11-30T13:29-05:00", name="Thing hack", kind="client", owner="he-mail (NX-01)",
           next_step="[Jonathan] sends it", source="test", state="open", check_by="")
open(os.path.join(work, "deadlines.tsv"), "w").write("\t".join(dl.COLUMNS) + "\n" + "\t".join(row.get(c, "") for c in dl.COLUMNS) + "\n")
for name in ("inbox.md", "lanes.txt"):
    open(os.path.join(work, name), "a").close()
sys.argv = [os.path.join(here, "hub_digest.py"), "--deadlines-check", "--deadlines-file", os.path.join(work, "deadlines.tsv"),
            "--deadline-state", os.path.join(work, "wake-" + os.environ["AFA_MACHINE"] + ".tsv"), "--inbox", os.path.join(work, "inbox.md"),
            "--lane-status-file", os.path.join(work, "lanes.txt"), "--now", "2026-11-30T12:45:00-05:00"]
runpy.run_path(sys.argv[0], run_name="__main__")
PY
mkdir -p "$TMP/real-work"
dl_real() { # dl_real <machine> <out>
  rm -f "$rl_dir"/.reportseen-*
  ( HOME="$rc_home" PATH="$TMP/fakebin-rc:$PATH" OPENCLAW_DISPATCH="$fake_dispatch" HUB_DIGEST_PY="$real_digest" DIGEST_DIR="$(dirname "$SCRIPT")" DIGEST_WORK="$TMP/real-work" \
      AFA_MACHINE="$1" LANE_WATCH_POLL=1 timeout 20 bash "$SCRIPT" --max-min 5 rl > "$2" 2>&1 ) || true
}
dl_real NCC-74656 "$TMP/dl-real-tower"
if ! grep -q '^deadline: hack ' "$TMP/dl-real-tower" && ! grep -q 'NEEDS JONATHAN NOW' "$TMP/dl-real-tower"; then
  echo "ok   a row held on the other machine wakes nobody here (no deadline line, no NEEDS JONATHAN NOW)"
else echo "FAIL other-machine row on the tower: $(head -4 "$TMP/dl-real-tower")"; failures=$((failures + 1)); fi
dl_real NX-01 "$TMP/dl-real-nx"
if grep -q '^deadline: hack TODAY .*: NEEDS JONATHAN NOW: ' "$TMP/dl-real-nx"; then
  echo "ok   the machine that holds the row is still told NEEDS JONATHAN NOW"
else echo "FAIL held row on NX-01: $(head -4 "$TMP/dl-real-nx")"; failures=$((failures + 1)); fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch deadline tests passed"

#!/usr/bin/env bash
# Tests for the shared cleanup of the lane_watch tests (lane_watch_common.sh): a helper the watcher started detached (setsid nohup) can outlive the
# watcher and still be writing into the test's folder when the test ends. A bare "rm -rf" lost that race ("Directory not empty") and set -e made the
# test fail after every case had passed (recheck and reminders tests, 13 Dec 2026). The cleanup must stop such a helper and remove the folder.
# Each case runs a small test script of its own, so its exit status and its folder are the thing checked.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
work="$(mktemp -d "${TMPDIR:-/tmp}/lane-watch-cleanup-test.XXXXXX")"
trap 'rm -rf "$work"' EXIT
failures=0

# A test that sources the shared setup, starts a detached helper that creates a new file in its folder as fast as it can, and ends at once.
cat > "$work/late_writer.sh" <<SH
#!/usr/bin/env bash
set -euo pipefail
. "$here/lane_watch_common.sh"
echo "\$TMP" > "$work/tmp-path"
setsid nohup bash -c 'while :; do : > "\$1/late-\$RANDOM\$RANDOM"; done' _ "\$TMP/late" </dev/null >/dev/null 2>&1 &
sleep 0.3
SH

# The shared setup finds lane_watch.sh from $0, so the script runs as "bash -c TEXT NAME" with a name that sits in this folder.
rc=0; bash -c "$(cat "$work/late_writer.sh")" "$here/late_writer.sh" > "$work/out" 2>&1 || rc=$?
dir=$(cat "$work/tmp-path" 2>/dev/null || echo "$work/no-such-folder")
if [ "$rc" = 0 ] && [ -s "$work/tmp-path" ] && [ ! -e "$dir" ]; then
  echo "ok   a helper still writing into the test folder at exit does not fail the test, and the folder is gone"
else
  echo "FAIL late writer: rc=$rc folder_left=$([ -e "$dir" ] && echo yes || echo no) out=$(cat "$work/out")"; failures=$((failures + 1))
  rm -rf "$dir" 2>/dev/null || true
fi

# The helper itself is stopped, not left running for the next test.
left=
for p in /proc/[0-9]*; do
  cmd=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null) || continue
  case "$cmd" in *"$dir/late"*) left="$left ${p#/proc/}" ;; esac
done
if [ -z "$left" ]; then
  echo "ok   the helper is stopped at exit"
else
  echo "FAIL helper still running for $dir:$left"; failures=$((failures + 1))
  for pid in $left; do kill -9 "$pid" 2>/dev/null || true; done
fi

[ "$failures" = 0 ] || { echo "$failures failed"; exit 1; }
echo "all lane_watch cleanup tests passed"

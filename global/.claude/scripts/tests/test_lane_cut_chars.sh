#!/usr/bin/env bash
# Issue 159: `lane.sh --status` cut screen text with `cut -c`, which counts bytes, so a multi-byte character (the footer's "·", "✔" and box
# lines) could be cut in half and the page then failed to decode. lane.sh now cuts by characters with cut_chars. This test takes the function
# out of lane.sh and runs it, and checks that the --status code no longer cuts pane or hand-off text by bytes.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
fails=0; passes=0
fail() { echo "FAIL: $*" >&2; fails=$((fails + 1)); }
ok() { passes=$((passes + 1)); }

fn="$(sed -n '/^cut_chars() {/,/^}/p' "$SCRIPT")"
[ -n "$fn" ] || { echo "FAIL: lane.sh has no cut_chars function" >&2; exit 1; }
eval "$fn"

# 5 characters, each 3 bytes: a byte cut at 4 would leave half of the second one.
got="$(printf '✔✔✔✔✔\n' | cut_chars 4)"
[ "$got" = "✔✔✔✔" ] || fail "cut_chars 4 keeps four whole characters, got: $got"; ok
printf '%s\n' "$got" | python3 -c 'import sys; sys.stdin.buffer.read().decode("utf-8")' || fail "the cut text is valid UTF-8"; ok
got="$(printf 'state · working\n' | cut_chars 80)"
[ "$got" = "state · working" ] || fail "a short line is untouched, got: $got"; ok
got="$(printf 'one\n\ntwo ✔ three\n' | cut_chars 5)"
[ "$got" = "$(printf 'one\n\ntwo ✔')" ] || fail "each line is cut on its own and blank lines stay, got: $got"; ok
got="$(printf 'no newline at the end ✔' | cut_chars 6)"
[ "$got" = "no new" ] || fail "a last line with no newline is still cut, got: $got"; ok
[ -z "$(printf '' | cut_chars 5)" ] || fail "empty input gives nothing"; ok
# The same result whatever locale the caller runs in (a lane's tmux may start with LANG unset).
got="$(printf '✔✔✔✔✔\n' | LC_ALL=C LANG=C cut_chars 4)"
[ "$got" = "✔✔✔✔" ] || fail "cut_chars does not depend on the caller's locale, got: $got"; ok

# The --status code: no byte cut on pane text or the hand-off summary.
status_code="$(sed -n '/pane_spinner "\$pane"; then state=working/,/done < <(tmux list-windows/p' "$SCRIPT")"
[ -n "$status_code" ] || fail "could not find the --status loop in lane.sh"; ok
if printf '%s\n' "$status_code" | grep -qE 'cut -c'; then fail "the --status loop still cuts text with cut -c (bytes)"; else ok; fi

echo "ok - $passes checks passed, $fails failed"
[ "$fails" -eq 0 ]

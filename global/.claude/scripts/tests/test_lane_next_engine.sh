#!/usr/bin/env bash
# Tests for lane.sh --next-engine (token study item 5). A fake HOME holds one made-up lane; every run uses --dry-run or stops before a start,
# so no lane window is opened. The engine choice itself is tested in test_lane_next_engine.py.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-nexteng.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"; FOLDER="$LANES/2026-11-28-alpha"
mkdir -p "$FOLDER" "$HOME_T/repos/own-app"
printf 'Build the thing.\n' >"$FOLDER/prompt.md"
printf '# Hand-off\n\n## Done\nPR 1 opened.\n\n## Next step\nfix CI\n' >"$FOLDER/handoff.md"
TAB="$(printf '\t')"
printf '2026-11-28%salpha%s%s/repos/own-app%ssonnet%sagy%s%s/prompt.md%s%s/report.md%s-\n' "$TAB" "$TAB" "$HOME_T" "$TAB" "$TAB" "$TAB" "$FOLDER" "$TAB" "$FOLDER" "$TAB" >"$LANES/index.tsv"
export AFA_ENGINES_AVAILABLE="*"
export AFA_ENGINE_BLOCKS="$TMP/engine-blocks.json"
EB="$(cd "$(dirname "$SCRIPT")" && pwd)/engine_blocks.py"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

# 1. agy ran out: the next engine is Codex, the start line names it, and nothing is written in a dry run.
lane --dry-run --next-engine alpha
[ "$LAST_RC" = 0 ] || fail "dry run exit $LAST_RC: $LAST_OUT"; ok
assert_contains "$LAST_OUT" "--restart --engine codex alpha $HOME_T/repos/own-app sonnet $FOLDER/prompt-codex.md" "dry run names the start"
[ ! -e "$FOLDER/prompt-codex.md" ] || fail "dry run wrote a prompt"; ok

# 2. Codex blocked and Copilot blocked: the next one is OpenCode.
LATER="$(TZ=America/New_York date -d '+2 days' '+%-d %b %Y %-I:%M %p')"
python3 -I "$EB" block codex --until "$LATER" --evidence now --source test >/dev/null
python3 -I "$EB" block copilot --until "$LATER" --evidence now --source test >/dev/null
lane --dry-run --next-engine alpha
assert_contains "$LAST_OUT" "--engine opencode alpha" "blocked engines are skipped"

# 3. --at-reset takes the very next engine (Codex) and, because Codex is blocked for two days, refuses to start it yet (exit 4).
lane --dry-run --next-engine alpha --at-reset
[ "$LAST_RC" = 4 ] || fail "at-reset on a blocked engine should exit 4, got $LAST_RC: $LAST_OUT"; ok
assert_contains "$LAST_OUT" "codex is blocked for" "says how long"

# 4. A lane that is not in the index.
lane --dry-run --next-engine nosuchlane
[ "$LAST_RC" = 1 ] || fail "unknown lane should exit 1, got $LAST_RC"; ok

printf 'ok: %s checks\n' "$checks"

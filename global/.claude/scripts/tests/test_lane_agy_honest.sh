#!/usr/bin/env bash
# Tests for honest agy reporting and model resolution in lane.sh:
# - agy_default_ok builds its reason from engine_up and lists --engine agy (edit-only) first when up.
# - agy_model stops trusting a bare gemini-* prefix, queries `agy models`, passes listed names,
#   swaps unlisted gemini-* to the first listed -high model, and falls back to gemini-4-hydrogen-high.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
EB="$(cd "$(dirname "$SCRIPT")" && pwd)/engine_blocks.py"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-agyhonest.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"
OWN="$HOME_T/repos/own-app"
mkdir -p "$BIN" "$HOME_T/repos/hub" "$OWN" "$LANES" "$HOME_T/.claude/state/engine-out"
printf 'id\trepo_dir\nacme\t~/repos/client-app\n' >"$HOME_T/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/listed-app\n' >"$HOME_T/repos/hub/client-repos.txt"

cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in has-session) exit 0 ;; list-windows) exit 0 ;; capture-pane) printf 'ready\n' ;; esac
STUB
cat >"$BIN/sleep" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
for eng in claude codex copilot opencode; do
  printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/$eng"
  chmod +x "$BIN/$eng"
done
cat >"$BIN/agy" <<'STUB'
#!/usr/bin/env bash
if [ "${1:-}" = models ]; then
  case "${STUB_AGY_MODE:-list}" in
    list) printf 'gemini-4-hydrogen-low\ngemini-4-hydrogen-medium\ngemini-4-hydrogen-high\ngemini-4-hydrogen-xhigh\n' ;;
    alt) printf 'gemini-5-test-low\ngemini-5-test-high\n' ;;
    nohigh) printf 'gemini-5-test-low\ngemini-5-test-medium\n' ;;
    empty) exit 0 ;;
    fail) exit 1 ;;
  esac
  exit 0
fi
exit 0
STUB
chmod +x "$BIN/tmux" "$BIN/sleep" "$BIN/agy"

BLOCKS="$TMP/engine-blocks.json"; export AFA_ENGINE_BLOCKS="$BLOCKS"
unset AFA_ENGINES_AVAILABLE || true
P_CODE="$TMP/code.md"; printf 'Fix the lint errors in the header component.\n' >"$P_CODE"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "$3 (unexpected: $2; got: $1)" ;; *) ok ;; esac; }
assert_exit() { [ "$2" = "$1" ] || fail "$3 (expected exit $1, got $2; output: $LAST_OUT)"; ok; }
assert_model() {
  local send_line
  send_line="$(grep '^tmux send-keys ' <<<"$LAST_OUT" || true)"
  case "$send_line" in
    *"--model\\ $1\\ "*|*"--model $1 "*) ok ;;
    *) fail "$2 (expected --model $1 in: $send_line)" ;;
  esac
}
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

# ---- 1. agy is up: refusal never claims agy out of usage and lists agy first as edit-only -----------------------------------------------
rm -f "$BLOCKS" "$HOME_T/.claude/state/engine-out/agy.until"
lane --dry-run fix-header "$OWN" sonnet "$P_CODE"
assert_exit 1 "$LAST_RC" 'own-repo Claude lane is refused when agy is up'
assert_contains "$LAST_OUT" 'lane.sh --engine agy fix-header' 'refusal prints agy start command'
assert_contains "$LAST_OUT" 'gemini-4-hydrogen-high' 'refusal suggests gemini-4-hydrogen-high'
assert_contains "$LAST_OUT" '(agy is up: --engine agy (edit-only), then --engine codex, then --engine copilot, then --engine opencode ' 'fallback lists agy first marked edit-only with honest reason'
assert_not_contains "$LAST_OUT" '(agy out of usage:' 'reason never says agy out of usage when agy is up'

# ---- 2. agy is blocked in engine-blocks.json: refusal says agy out of usage and omits agy from fallback list ---------------------------
python3 -I "$EB" block agy --until '6 Dec 2999 3:00 AM' --evidence now --source test >/dev/null
lane --dry-run fix-header "$OWN" sonnet "$P_CODE"
assert_exit 1 "$LAST_RC" 'own-repo Claude lane is refused when agy is blocked'
assert_contains "$LAST_OUT" 'but agy out of usage.' 'refusal reports agy out of usage when blocked'
assert_contains "$LAST_OUT" '(agy out of usage: --engine codex, then --engine copilot, then --engine opencode ' 'blocked agy is omitted from fallback list'
assert_not_contains "$LAST_OUT" '--engine agy (edit-only)' 'blocked agy is not offered in fallback list'
assert_not_contains "$LAST_OUT" 'lane.sh --engine agy fix-header' 'blocked agy is not suggested as the command to run'

# ---- 3. agy is blocked via engine-out/agy.until: engine_up sees it too ------------------------------------------------------------------
rm -f "$BLOCKS"
echo 4100000000 >"$HOME_T/.claude/state/engine-out/agy.until"
lane --dry-run fix-header "$OWN" sonnet "$P_CODE"
assert_exit 1 "$LAST_RC" 'own-repo Claude lane is refused when engine-out/agy.until is active'
assert_contains "$LAST_OUT" '(agy out of usage: --engine codex' 'engine-out until file marks agy out of usage'
assert_not_contains "$LAST_OUT" '--engine agy (edit-only)' 'agy blocked by until file is omitted from fallback list'
rm -f "$HOME_T/.claude/state/engine-out/agy.until"

# ---- 4. agy_model probes `agy models`: listed passes, unlisted gemini swaps, no answer falls back to constant -------------------------
STUB_AGY_MODE=list lane --dry-run --engine agy fix-header "$OWN" gemini-4-hydrogen-low "$P_CODE"
assert_exit 0 "$LAST_RC" 'listed gemini model starts dry-run'
assert_model 'gemini-4-hydrogen-low' 'listed gemini model passes through'

STUB_AGY_MODE=list lane --dry-run --engine agy fix-header "$OWN" gemini-3.8-flash-high "$P_CODE"
assert_exit 0 "$LAST_RC" 'unlisted gemini model starts dry-run'
assert_model 'gemini-4-hydrogen-high' 'unlisted gemini model is swapped to listed -high'
assert_not_contains "$(grep '^tmux send-keys ' <<<"$LAST_OUT" || true)" 'gemini-3.8-flash-high' 'unlisted gemini model is not sent to agy'

STUB_AGY_MODE=alt lane --dry-run --engine agy fix-header "$OWN" gemini-3.8-flash-high "$P_CODE"
assert_exit 0 "$LAST_RC" 'unlisted gemini model with alternate list starts dry-run'
assert_model 'gemini-5-test-high' 'unlisted gemini model swaps to first listed -high model'

STUB_AGY_MODE=nohigh lane --dry-run --engine agy fix-header "$OWN" gemini-3.8-flash-high "$P_CODE"
assert_exit 0 "$LAST_RC" 'list with no -high model starts dry-run'
assert_model 'gemini-4-hydrogen-high' 'list with no -high model falls back to constant'

STUB_AGY_MODE=empty lane --dry-run --engine agy fix-header "$OWN" gemini-4-hydrogen-low "$P_CODE"
assert_exit 0 "$LAST_RC" 'empty agy models output starts dry-run'
assert_model 'gemini-4-hydrogen-high' 'empty agy models output falls back to constant even for gemini-*'

STUB_AGY_MODE=fail lane --dry-run --engine agy fix-header "$OWN" gemini-4-hydrogen-low "$P_CODE"
assert_exit 0 "$LAST_RC" 'failing agy models starts dry-run'
assert_model 'gemini-4-hydrogen-high' 'failing agy models falls back to constant even for gemini-*'

printf 'ok - %s checks passed\n' "$checks"

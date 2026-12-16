#!/usr/bin/env bash
# --engine cc-local (15 Dec 2026): interactive Claude Code pointed at the Ollama server on this machine, so lanes keep working when the weekly
# Claude budget is spent. Jonathan, 15 Dec: "I can't just stop working because we're out of tokens."
# - --dry-run prints the base URL and the model, and the window command carries the Ollama environment.
# - A Claude model name becomes qwen3.5:9b; ollama/<tag> and a bare tag are used as given.
# - The auth token is a placeholder read from its own file (~/.config/cc-local/placeholder-token) at window time, never typed into the command.
# - Client repos and ~/repos/CD are allowed (nothing leaves the machine, like local); the no-AI wall still refuses it.
# - --console and --headless are refused; a start records the billing word cc-local; --model on a cc-local lane is refused.
# Uses a fake HOME and a fake tmux inside a closed room; never touches a real lane or a real Ollama.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

export AFA_ENGINES_AVAILABLE="*"
export AFA_BIG_OUT=0
unset AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER AFA_CC_LOCAL_URL AFA_CC_LOCAL_TOKEN_FILE

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-cc-local.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"

BIN="$TMP/bin"; HOME_T="$TMP/home"; PROMPT="$TMP/prompt.md"
OWN="$HOME_T/repos/own-app"; CLIENT="$HOME_T/repos/client-sender-repo"; LISTED="$HOME_T/repos/client-listed-repo"; CDREPO="$HOME_T/repos/CD/nested"
WALL_DIR="$TMP/wall/walled"; NO_AI_EMPTY="$TMP/no-ai-empty.txt"; NO_AI_WALL="$TMP/no-ai-wall.txt"
TOKEN_FILE="$HOME_T/.config/cc-local/placeholder-token"
INDEX="$HOME_T/.claude/state/lanes/index.tsv"
mkdir -p "$BIN" "$HOME_T/repos/hub" "$HOME_T/.claude/state/lanes" "$OWN" "$CLIENT" "$LISTED" "$CDREPO" "$WALL_DIR"
printf 'id\trepo_dir\nacme\t~/repos/client-sender-repo\n' >"$HOME_T/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/client-listed-repo\n' >"$HOME_T/repos/hub/client-repos.txt"
printf 'Count the lines in a file.\n' >"$PROMPT"
: >"$NO_AI_EMPTY"; printf '%s\n' "$WALL_DIR" >"$NO_AI_WALL"

cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) exit 0 ;;
  capture-pane) printf 'ready\n' ;;
  send-keys) shift; printf '%s\n' "$*" >>"${TMUX_SENT:-/dev/null}" ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
# No real Ollama in a test: the reachability probe must fail fast and never call out.
printf '#!/usr/bin/env bash\nexit 7\n' >"$BIN/curl"
chmod +x "$BIN/tmux" "$BIN/sleep" "$BIN/curl"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_exit() { [ "$2" = "$1" ] || fail "${3:-NOMSG} (expected exit $1, got $2; output: $LAST_OUT)"; ok; }
assert_contains() { case "$1" in *"$2"*) ok ;; *) fail "${3:-NOMSG} (missing: $2; got: $1)" ;; esac; }
assert_not_contains() { case "$1" in *"$2"*) fail "${3:-NOMSG} (unexpected: $2)" ;; *) ok ;; esac; }

lane() {
  local wall="${1:-$NO_AI_EMPTY}"; shift
  set +e
  LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" NO_AI_PATHS_FILE="$wall" TMUX_SENT="$TMP/sent" bash "$SCRIPT" "$@" 2>&1)"
  LAST_RC=$?
  set -e
}

# 1. --dry-run: the base URL, the model, the environment, the billing word; a Claude name becomes qwen3.5:9b.
lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc1 "$OWN" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" 'cc-local dry run succeeds'
assert_contains "$LAST_OUT" 'cc-local: Claude Code on http://127.0.0.1:11434, model qwen3.5:9b' 'dry run prints the base URL and the model'
assert_contains "$LAST_OUT" 'ANTHROPIC_BASE_URL=http://127.0.0.1:11434' 'the window command points Claude Code at Ollama'
assert_contains "$LAST_OUT" 'env\ -u\ ANTHROPIC_API_KEY' 'a real Anthropic key is cleared in the window'
assert_contains "$LAST_OUT" 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1' 'background traffic is switched off'
assert_contains "$LAST_OUT" 'ANTHROPIC_DEFAULT_HAIKU_MODEL=qwen3.5:9b' 'the small-model slots name the local model'
assert_contains "$LAST_OUT" 'ANTHROPIC_SMALL_FAST_MODEL=qwen3.5:9b' 'the fast-model slot names the local model'
assert_contains "$LAST_OUT" 'claude\ --model\ qwen3.5:9b' 'it is the interactive claude program on the local model'
assert_contains "$LAST_OUT" "placeholder-token" 'the token is read from the placeholder file'
assert_not_contains "$LAST_OUT" '--effort' 'a local model gets no effort setting'
assert_not_contains "$LAST_OUT" 'ollama/' 'no ollama/ prefix reaches Claude Code'
[ ! -e "$TOKEN_FILE" ] || fail 'a dry run writes no token file'; ok

for m in opus haiku fable claude-sonnet-4-5; do
  lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-m "$OWN" "$m" "$PROMPT"
  assert_exit 0 "$LAST_RC" "Claude name $m is accepted"
  assert_contains "$LAST_OUT" 'model qwen3.5:9b' "Claude name $m becomes the default local model"
done
lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-tag "$OWN" ollama/llama3.1:8b "$PROMPT"
assert_exit 0 "$LAST_RC" 'an ollama/<tag> model is accepted'
assert_contains "$LAST_OUT" 'model llama3.1:8b' 'ollama/<tag> loses its prefix'
lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-bare "$OWN" qwen3:14b "$PROMPT"
assert_exit 0 "$LAST_RC" 'a bare tag is accepted'
assert_contains "$LAST_OUT" 'model qwen3:14b' 'a bare tag is used as given'
lane "$NO_AI_EMPTY" --dry-run --engine=cc-local cc-eq "$OWN" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" '--engine=cc-local is accepted'
export AFA_CC_LOCAL_URL="http://127.0.0.1:9"
lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-url "$OWN" sonnet "$PROMPT"
assert_contains "$LAST_OUT" 'cc-local: Claude Code on http://127.0.0.1:9,' 'AFA_CC_LOCAL_URL moves the base URL'
unset AFA_CC_LOCAL_URL

# 2. Refusal rules: client repos and ~/repos/CD are allowed (like local); the no-AI wall still refuses; console and headless are refused.
for target in "$CLIENT" "$LISTED" "$CDREPO"; do
  lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-client "$target" sonnet "$PROMPT"
  assert_exit 0 "$LAST_RC" "cc-local is allowed on $target without --allow-client"
done
lane "$NO_AI_WALL" --dry-run --engine cc-local cc-wall "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'cc-local is refused on a no-AI path'
assert_contains "$LAST_OUT" 'no-AI list' 'the wall refusal names the no-AI list'
lane "$NO_AI_WALL" --dry-run --allow-client --engine cc-local cc-wall2 "$WALL_DIR" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" '--allow-client does not lift the wall for cc-local'
lane "$NO_AI_EMPTY" --dry-run --engine cc-local --console cc-con "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" '--console is refused with cc-local'
assert_contains "$LAST_OUT" 'do not apply to --engine cc-local' 'the --console refusal names cc-local'
lane "$NO_AI_EMPTY" --dry-run --engine cc-local --console --headless cc-hl "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" '--headless is refused with cc-local'
lane "$NO_AI_EMPTY" --dry-run --engine nope x "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'an unknown engine is still refused'
assert_contains "$LAST_OUT" 'cc-local' 'the unknown-engine message lists cc-local'

# 3. cc-local is not stopped by the quota mark of the Claude it replaces.
mkdir -p "$HOME_T/.claude/state/engine-out"
printf '%s\n' "$(( $(date +%s) + 86400 ))" >"$HOME_T/.claude/state/engine-out/claude.until"
lane "$NO_AI_EMPTY" --dry-run --claude-because "test fixture" cc-q "$OWN" sonnet "$PROMPT"
assert_exit 1 "$LAST_RC" 'the default Claude engine is refused while its quota mark stands'
assert_contains "$LAST_OUT" 'said it is out of quota' 'and says why'
lane "$NO_AI_EMPTY" --dry-run --engine cc-local cc-q "$OWN" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" 'cc-local starts while Claude is out of quota'
rm -f "$HOME_T/.claude/state/engine-out/claude.until"

# 4. A real start: the placeholder file is made in its own folder, the command is typed into the window without the value, the row says cc-local.
lane "$NO_AI_EMPTY" --engine cc-local cc-real "$OWN" sonnet "$PROMPT"
assert_exit 0 "$LAST_RC" 'a real cc-local start succeeds'
[ -s "$TOKEN_FILE" ] || fail 'a real start makes the placeholder token file'; ok
case "$TOKEN_FILE" in "$HOME_T/.config/afa/"*) fail 'the placeholder must not live in the private afa config folder' ;; *) ok ;; esac
mode="$(stat -c %a "$TOKEN_FILE")"; [ "$mode" = 600 ] || fail "the placeholder file is owner-only (got $mode)"; ok
sent="$(cat "$TMP/sent")"
assert_contains "$sent" 'ANTHROPIC_BASE_URL=http://127.0.0.1:11434' 'the typed command carries the base URL'
assert_not_contains "$sent" "$(tr -d '\n' <"$TOKEN_FILE")=" 'the placeholder value is read from the file, not typed after the variable name'
assert_contains "$sent" 'claude --model qwen3.5:9b' 'the typed command runs claude on the local model'
row="$(grep -P '\tcc-real\t' "$INDEX")"
assert_contains "$row" "$(printf '\tqwen3.5:9b\tcc-local\t')" 'the index row has model qwen3.5:9b and billing word cc-local'

# 5. --model on a cc-local lane is refused (a Claude name does not exist on Ollama).
lane "$NO_AI_EMPTY" --dry-run --model cc-real sonnet
assert_exit 1 "$LAST_RC" '--model on a cc-local lane is refused'
assert_contains "$LAST_OUT" 'is a cc-local lane' 'and says so'

# 6. Help and the header text.
HELP_OUT="$(HOME="$HOME_T" bash "$SCRIPT" --help)"
assert_contains "$HELP_OUT" '--engine claude|codex|copilot|agy|opencode|local|cc-local' 'help lists cc-local in the engine list'
assert_contains "$HELP_OUT" 'placeholder Ollama ignores, not a secret' 'help says the token is a placeholder, not a secret'
assert_contains "$HELP_OUT" '~/.config/cc-local/placeholder-token' 'help names the placeholder file'
HEADER="$(head -n 70 "$SCRIPT")"
assert_contains "$HEADER" 'PLACEHOLDER' 'the header comment says the token is a placeholder'

printf 'ok - %s checks passed\n' "$checks"

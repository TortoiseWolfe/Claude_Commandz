#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
# The CI machine has no claude, agy or codex program; the engine check (test_lane_engine_check.sh) is tested on its own.
export AFA_ENGINES_AVAILABLE="*"
# Nothing from the session running the test may leak into it (issue 226, 4 Nov 2026): a lane or hub session exports AFA_BIG_OUT=1, which makes
# lane.sh --status print a short count instead of the list, so "connectors:on" went missing on NX-01. CI and a bare shell have none of these.
export AFA_BIG_OUT=0
unset AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-engines.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

BIN="$TMP/bin"
HOME_TEST="$TMP/home"
REPO="$TMP/project repo"
PROMPT="$TMP/prompt.md"
PROTECTED_REPO="$HOME_TEST/repos/protected-worktree-repo"
PROTECTED_WORKTREE="$TMP/worktrees/protected-topic"
UNPROTECTED_REPO="$TMP/unprotected-worktree-repo"
UNPROTECTED_WORKTREE="$TMP/worktrees/unprotected-topic"
mkdir -p "$BIN" "$HOME_TEST/repos/hub" "$HOME_TEST/repos/sample-client-repo" \
  "$HOME_TEST/repos/listed-only-repo/nested" "$HOME_TEST/repos/commented-client-repo" \
  "$HOME_TEST/repos/CD/nested" "$REPO" "$TMP/repo_dir" "$PROTECTED_REPO" \
  "$UNPROTECTED_REPO" "$TMP/worktrees"
# The opencode cases run with both provider keys present (placeholders); the keyless ones below move them away.
mkdir -p "$HOME_TEST/.config/gemini" "$HOME_TEST/.config/openrouter"; printf 'placeholder\n' >"$HOME_TEST/.config/gemini/api-key"; printf 'placeholder\n' >"$HOME_TEST/.config/openrouter/api-key"
printf 'id\trepo_dir\n# ignored\t~/repos/commented-client-repo\nblank\t\nexample\t~/repos/sample-client-repo\n' >"$HOME_TEST/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/listed-only-repo\n\n# ~/repos/commented-client-repo\n' >"$HOME_TEST/repos/hub/client-repos.txt"

init_test_repo() {
  local repo="$1"
  git -C "$repo" init -q
  git -C "$repo" -c user.name=lane-test -c user.email=lane-test commit --allow-empty -qm initial
}
init_test_repo "$PROTECTED_REPO"
git -C "$PROTECTED_REPO" worktree add -q -b protected-topic "$PROTECTED_WORKTREE"
init_test_repo "$UNPROTECTED_REPO"
git -C "$UNPROTECTED_REPO" worktree add -q -b unprotected-topic "$UNPROTECTED_WORKTREE"
printf '%s\n' "$PROTECTED_REPO" >>"$HOME_TEST/repos/hub/client-repos.txt"

printf '%s\n' 'Review this safely.' '$(touch injected); "quoted"; `backticks`' >"$PROMPT"

cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
printf '%s\0' "$@" >>"$TMUX_CALLS"
case "$1" in
  has-session) [ "${TMUX_HAS_SESSION:-0}" = 1 ] ;;
  list-windows) for window in ${TMUX_WINDOWS:-}; do printf '%s\n' "$window"; done ;;
  display)
    case "${5:-}" in
      '#{pane_current_command}') printf '%s\n' "${TMUX_PANE_CMD:-claude}" ;;
      '#{pane_current_path}') printf '%s\n' "${TMUX_PANE_PATH:-/}" ;;   # a window that is not in the index: --status asks where its pane is
    esac ;;
  capture-pane)
    if [ -n "${TMUX_PANE_FILE:-}" ]; then
      # Like real tmux: colour escapes only come out when -e is passed.
      case " $* " in
        *' -e '*) cat "$TMUX_PANE_FILE" ;;
        *) sed -E 's/\x1b\[[0-9;:]*m//g' "$TMUX_PANE_FILE" ;;
      esac
    else printf 'ready\n'; fi ;;
  send-keys)
    # Like real tmux: a command line over its limit is refused, and nothing is typed. Real tmux 3.5 took 16300 bytes and refused 20000 ("command too long",
    # 17 Dec 2026), so this stub refuses at 16000: a start that puts a long prompt or a long folder list on the line fails here as it did on the tower.
    if [ "$(printf %s "$*" | wc -c)" -gt 16000 ]; then echo "command too long" >&2; exit 1; fi
    if [ "${2:-}" = -t ] && [ -n "${4:-}" ]; then
      printf '%s\n' "$4" >"$TMUX_SENT"
      if [ "${5:-}" = Enter ] && [ "${RUN_LANE_COMMANDS:-0}" = 1 ]; then
        case "$4" in
          'codex exec '*|'GIT_SSH_COMMAND='*'codex exec '*|'cd '*|'export DOCKER_CONFIG='*|'source '* ) (cd "$TEST_CWD" && bash -c "$4") ;;
        esac
      fi
    fi
    ;;
esac
STUB
cat >"$BIN/sleep" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
cat >"$BIN/codex" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CODEX_CALLS"
# A working Codex leaves a report.md in the hand-off folder (the first --add-dir); one that exits 0 with none now ends the lane with 70 (issue 540).
while [ $# -gt 0 ]; do
  if [ "$1" = --add-dir ] && [ -d "$2" ]; then printf 'DONE | stand-in\n' >"$2/report.md"; break; fi
  shift
done
STUB
cat >"$BIN/copilot" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$COPILOT_CALLS"
STUB
cat >"$BIN/agy" <<'STUB'
#!/usr/bin/env bash
# `agy models` lists what the real program lists today (10 Dec 2026); lane.sh's agy_model only passes a gemini name through when it is listed.
if [ "${1:-}" = models ]; then printf 'gemini-4-hydrogen-low\ngemini-4-hydrogen-medium\ngemini-4-hydrogen-high\ngemini-4-hydrogen-xhigh\n'; exit 0; fi
printf '%s\n' "$*" >>"$AGY_CALLS"
STUB
# opencode stub: logs "<model> <config>" per call; OPENCODE_QUOTA_MODELS (space separated) makes those models print a free-tier limit error and exit 1,
# OPENCODE_LOOP_MODELS makes them print the limit error and then hang, as the real thing did on Groq's 8000 tokens/minute.
cat >"$BIN/opencode" <<'STUB'
#!/usr/bin/env bash
model=""; while [ $# -gt 0 ]; do [ "$1" = --model ] && { model="$2"; shift; }; shift; done
printf '%s %s\n' "$model" "${OPENCODE_CONFIG:-}" >>"$OPENCODE_CALLS"
for m in ${OPENCODE_QUOTA_MODELS:-}; do
  [ "$m" = "$model" ] && { printf '\033[91m\033[1mError: \033[0mRequest too large for model `x` on tokens per minute (TPM): Limit 8000\n'; exit 1; }
done
for m in ${OPENCODE_LOOP_MODELS:-}; do
  [ "$m" = "$model" ] && { printf 'Error: 429 RESOURCE_EXHAUSTED\n'; exec /bin/sleep 30; }
done
# OPENCODE_DEAD_MODELS: the vendor no longer serves the model (issue 542): an error at once that is not a quota line.
for m in ${OPENCODE_DEAD_MODELS:-}; do
  [ "$m" = "$model" ] && { printf '\033[91m\033[1mError: \033[0m[Vendor] Function id '"'"'abc'"'"' version '"'"'null'"'"': Specified function in account '"'"'ACCT-77'"'"' is not found\n'; exit 1; }
done
printf 'tests ran: this text says rate limit and quota but is not an Error line\n'
STUB
# curl stub for the local engine's server check: logs the arguments; LOCAL_STUB_DOWN=1 fails like a refused connection; LOCAL_STUB_TAGS is the model list it answers.
cat >"$BIN/curl" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CURL_CALLS"
[ "${LOCAL_STUB_DOWN:-0}" = 1 ] && exit 7
if [ -n "${LOCAL_STUB_TAGS:-}" ]; then printf '{"models":[%s]}' "$LOCAL_STUB_TAGS"; else printf '{"models":[{"name":"qwen3.5:9b"},{"name":"gpt-oss:20b"}]}'; fi
STUB
chmod +x "$BIN/tmux" "$BIN/sleep" "$BIN/codex" "$BIN/copilot" "$BIN/agy" "$BIN/opencode" "$BIN/curl"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
assert_contains() {
  local value="$1" part="$2" label="$3"
  case "$value" in *"$part"*) checks=$((checks + 1)) ;; *) fail "$label (missing: $part)" ;; esac
}
assert_not_contains() {
  local value="$1" part="$2" label="$3"
  case "$value" in *"$part"*) fail "$label (unexpected: $part)" ;; *) checks=$((checks + 1)) ;; esac
}
assert_exit() {
  local expected="$1" actual="$2" label="$3"
  [ "$actual" = "$expected" ] || fail "$label (expected exit $expected, got $actual)"
  checks=$((checks + 1))
}

# These tests are about the command each engine builds, not about the agy default (tests/test_lane_agy_default.sh covers that), so every
# run gives --claude-because: $REPO is an own repo, and a Claude start there would otherwise be refused.
run_lane() {
  local sent="$TMP/tmux-sent" output="$TMP/run.out" status
  rm -f "$sent"
  set +e
  (cd "$TMP" && HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/tmux-calls" TMUX_SENT="$sent" \
    TMUX_HAS_SESSION="${TMUX_HAS_SESSION:-0}" TMUX_WINDOWS="${TMUX_WINDOWS:-}" TMUX_PANE_FILE="${TMUX_PANE_FILE:-}" \
    CODEX_CALLS="$TMP/codex-calls" COPILOT_CALLS="$TMP/copilot-calls" AGY_CALLS="$TMP/agy-calls" \
    CURL_CALLS="$TMP/curl-calls" OPENCODE_CALLS="$TMP/opencode-calls" OPENCODE_QUOTA_MODELS="${OPENCODE_QUOTA_MODELS:-}" OPENCODE_LOOP_MODELS="${OPENCODE_LOOP_MODELS:-}" OPENCODE_DEAD_MODELS="${OPENCODE_DEAD_MODELS:-}" OPENCODE_LANE_POLL=1 \
    TEST_CWD="$REPO" RUN_LANE_COMMANDS=1 \
    bash "$SCRIPT" --claude-because "engines test fixture" "$@") >"$output" 2>&1
  status=$?
  set -e
  LAST_STATUS="$status"
  LAST_OUTPUT="$(cat "$output")"
  LAST_COMMAND="$(cat "$sent" 2>/dev/null || true)"
}

# Default engine remains Claude and prompt contents stay in the prompt file.
HELP_OUTPUT="$(HOME="$HOME_TEST" bash "$SCRIPT" --help)"
assert_contains "$HELP_OUTPUT" '--engine claude|codex|copilot|agy' 'help documents available engines'
assert_contains "$HELP_OUTPUT" '--allow-client' 'help documents the client override'

run_lane default-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'default Claude lane starts'
assert_contains "$LAST_COMMAND" 'claude --model sonnet' 'default command uses Claude'
assert_contains "$LAST_COMMAND" 'Read\ that\ whole\ file\ now' 'default command names the prompt file'
assert_not_contains "$LAST_COMMAND" '$(cat ' 'default command does not put the prompt text on the command line'
assert_contains "$LAST_COMMAND" '--add-dir' 'Claude lane start gets its hand-off folder as a working folder'
assert_contains "$LAST_COMMAND" 'default-lane' 'Claude lane --add-dir names the hand-off folder'
assert_not_contains "$LAST_COMMAND" 'touch injected' 'default prompt is not interpolated into the shell command'
# A Claude lane start also refreshes the hub's lean project settings (hub_lean.py), so the tower gets them too.
HUB_LEAN_FILE="$HOME_TEST/repos/.claude/settings.json"
[ -f "$HUB_LEAN_FILE" ] || fail 'a Claude lane start installs the hub lean settings'
assert_contains "$(cat "$HUB_LEAN_FILE")" '"Artifact"' 'hub lean settings withhold the Artifact tools'

# Codex gets the required workspace flags and omits Claude model names.
echo 200000 >"$HOME_TEST/.claude/state/lanes/.window-codex-lane"  # left by an earlier Claude lane of the same name (issue 34)
run_lane --engine codex codex-lane "$REPO" opus "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Codex lane starts'
[ ! -e "$HOME_TEST/.claude/state/lanes/.window-codex-lane" ] || fail 'a lane started on another engine drops the Claude window record'
assert_contains "$LAST_COMMAND" 'codex exec -C ' 'Codex uses exec and the working directory'
assert_contains "$LAST_COMMAND" '-s danger-full-access --add-dir ' 'Codex runs with its own sandbox off (issue 540); the wrapper holds the write scope'
assert_not_contains "$LAST_COMMAND" '--add-dir /var/run' 'Codex does not mount /var/run (bwrap cannot mkdir /run/.git)'
assert_contains "$LAST_COMMAND" 'GIT_SSH_COMMAND="ssh -F $HOME/.ssh/config"' 'Codex git ssh skips the system ssh config'
assert_contains "$LAST_COMMAND" '-c sandbox_workspace_write.network_access=true' 'Codex gets network access'
assert_not_contains "$LAST_COMMAND" ' -m ' 'Codex omits Claude model names'
assert_contains "$LAST_COMMAND" '$(cat -- ' 'Codex reads the prompt file'
assert_not_contains "$LAST_COMMAND" 'touch injected' 'Codex prompt is not interpolated into the shell command'
assert_contains "$LAST_COMMAND" 'out.log' 'Codex output goes to out.log'
assert_contains "$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-codex-lane/out.log")" 'exit 0' 'Codex exit code is recorded in out.log'
[ ! -e "$REPO/injected" ] || fail 'Codex prompt contents are not executed by the shell'
checks=$((checks + 1))

# Issue 540 review (6 Dec 2026): the Codex write scope never includes ~/.codex; the lane gets its own CODEX_HOME in its hand-off folder, with copies of the config
# and read-only things, a read-only view of the credentials, and no link to the run state; .git, .codex and .agents stay read-only inside every root, including
# the git folder a worktree's .git file points to.
mkdir -p "$HOME_TEST/.codex/rules" "$HOME_TEST/.codex/sessions" "$TMP/cx_main/.git/worktrees/w" "$TMP/cx_repo/.codex"
printf 'made-up-setting\n' >"$HOME_TEST/.codex/config.toml"; printf 'made-up-credential\n' >"$HOME_TEST/.codex/auth.json"
printf 'made-up-history\n' >"$HOME_TEST/.codex/history.jsonl"; printf 'gitdir: %s\n' "$TMP/cx_main/.git/worktrees/w" >"$TMP/cx_repo/.git"
printf '../..\n' >"$TMP/cx_main/.git/worktrees/w/commondir"
run_lane --engine codex codex-scope-lane "$TMP/cx_repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a Codex lane in a worktree starts'
CX_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-codex-scope-lane"
assert_contains "$LAST_COMMAND" "CODEX_HOME=$CX_HAND/codex-home" 'Codex gets its own state folder inside the hand-off folder'
assert_contains "$LAST_COMMAND" "LANE_BIND_RO=$HOME_TEST/.codex/auth.json=$CX_HAND/codex-home/auth.json" 'the credentials are shown read-only inside that folder'
# The lists sit beside the lane folder, outside every write root, so the engine cannot replace one (review of PR 541, B2).
CX_ROOTSF="$(dirname "$CX_HAND")/.write-scope-$(basename "$CX_HAND").roots"; CX_ROF="$(dirname "$CX_HAND")/.write-scope-$(basename "$CX_HAND").ro"
assert_contains "$LAST_COMMAND" "LANE_WRITE_ROOTS_FILE=$CX_ROOTSF" 'the write roots reach the wrapper in a file, so a long list never makes the command too long'
assert_not_contains "$LAST_COMMAND" 'LANE_WRITE_ROOTS=' 'the write roots are not on the command line'
[ ! -e "$CX_HAND/.write-scope-roots" ] && [ ! -e "$CX_HAND/.write-scope-ro" ] || fail 'a scope list is inside the hand-off folder, where the engine could replace it'; checks=$((checks + 1))
CX_RO="$(cat "$CX_ROF")"; CX_ROOTS="$(cat "$CX_ROOTSF")"
assert_contains "$CX_RO" "$TMP/cx_repo/.git" 'the worktree .git file stays read-only'
assert_contains "$CX_RO" "$TMP/cx_main/.git/worktrees/w" 'the git folder the .git file points to stays read-only'
printf '%s\n' "$CX_RO" | grep -Fxq "$TMP/cx_main/.git" || fail 'the shared git folder stays read-only'; checks=$((checks + 1))
assert_contains "$CX_RO" "$TMP/cx_repo/.codex" 'a .codex folder in the checkout stays read-only'
assert_contains "$CX_ROOTS" "$TMP/cx_repo" 'the checkout is a write root'
assert_contains "$CX_ROOTS" "$CX_HAND" 'the hand-off folder is a write root'
case "$CX_ROOTS" in *"$HOME_TEST/.codex"*) fail 'the Codex state folder must not be a write root' ;; esac; checks=$((checks + 1))
[ "$(printf '%s\n' "$CX_RO" | sort | uniq -d | wc -l)" = 0 ] || fail 'the read-only list has repeats'; checks=$((checks + 1))
# Codex opens installation_id and its config for writing at start-up, and a link to the real, read-only file made start-up fail ("Read-only file system"):
# the lane home holds its own copies, never links.
[ -f "$CX_HAND/codex-home/config.toml" ] && [ ! -L "$CX_HAND/codex-home/config.toml" ] && [ "$(cat "$CX_HAND/codex-home/config.toml")" = made-up-setting ] || fail 'the lane home holds its own copy of the Codex config'; checks=$((checks + 1))
[ -d "$CX_HAND/codex-home/rules" ] && [ ! -L "$CX_HAND/codex-home/rules" ] || fail 'the lane home holds its own copy of the rules folder'; checks=$((checks + 1))
printf 'changed-in-lane\n' >"$CX_HAND/codex-home/config.toml"
[ "$(cat "$HOME_TEST/.codex/config.toml")" = made-up-setting ] || fail 'a write to the lane config reaches the real one'; checks=$((checks + 1))
[ ! -e "$CX_HAND/codex-home/sessions" ] && [ ! -e "$CX_HAND/codex-home/history.jsonl" ] || fail 'the lane home does not link run state'; checks=$((checks + 1))
[ -f "$CX_HAND/codex-home/auth.json" ] && [ ! -L "$CX_HAND/codex-home/auth.json" ] && [ ! -s "$CX_HAND/codex-home/auth.json" ] || fail 'the lane home holds an empty placeholder where the credentials are shown'; checks=$((checks + 1))
assert_not_contains "$(cat "$CX_HAND"/codex-home/auth.json)" 'made-up-credential' 'the credential is never copied into the hand-off folder'

# What the engine left in a hand-off folder is not trusted at the next start (review of PR 541, B2 and B3): a link in place of codex-home, out.log or the
# credentials placeholder, and a folder or link in place of a scope list, must not send a clean-up, a copy or a truncation into the target.
CX2_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-codex-planted-lane"
mkdir -p "$CX2_HAND" "$TMP/victim"; printf 'must-survive\n' >"$TMP/victim/keep.txt"; printf 'must-survive-too\n' >"$TMP/victim-out"; printf 'must-survive-three\n' >"$TMP/victim-cred"
ln -s "$TMP/victim" "$CX2_HAND/codex-home"; ln -s "$TMP/victim-out" "$CX2_HAND/out.log"
CX2_ROOTSF="$(dirname "$CX2_HAND")/.write-scope-$(basename "$CX2_HAND").roots"; CX2_ROF="$(dirname "$CX2_HAND")/.write-scope-$(basename "$CX2_HAND").ro"
mkdir -p "$CX2_ROOTSF/inner"; ln -s "$TMP/victim-out" "$CX2_ROF"
run_lane --engine codex codex-planted-lane "$TMP/cx_repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a Codex lane starts over planted links'
[ -f "$TMP/victim/keep.txt" ] && [ "$(cat "$TMP/victim/keep.txt")" = must-survive ] || fail 'a link in place of codex-home sent the clean-up into its target'; checks=$((checks + 1))
[ "$(cat "$TMP/victim-out")" = must-survive-too ] || fail 'a link in place of out.log let the truncation reach its target'; checks=$((checks + 1))
[ -d "$CX2_HAND/codex-home" ] && [ ! -L "$CX2_HAND/codex-home" ] || fail 'codex-home was not made fresh in place of the link'; checks=$((checks + 1))
[ -f "$CX2_HAND/out.log" ] && [ ! -L "$CX2_HAND/out.log" ] || fail 'out.log was not made fresh in place of the link'; checks=$((checks + 1))
[ -f "$CX2_ROOTSF" ] && [ ! -L "$CX2_ROOTSF" ] && [ -s "$CX2_ROOTSF" ] || fail 'the roots list was not rewritten as a plain file'; checks=$((checks + 1))
[ -f "$CX2_ROF" ] && [ ! -L "$CX2_ROF" ] || fail 'the read-only list was not rewritten as a plain file'; checks=$((checks + 1))
[ "$(cat "$TMP/victim-out")" = must-survive-too ] || fail 'a link in place of the read-only list let the write reach its target'; checks=$((checks + 1))

# Second review of PR 541: a codex-home made read-only (0555) with a link to a file outside every root at the name of a copied entry. A clean-up that fails
# quietly followed by a copy would write through the link; the old folder is set aside instead and a fresh one built.
CX3_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-codex-readonly-lane"
mkdir -p "$CX3_HAND/codex-home"; ln -s "$TMP/victim-cred" "$CX3_HAND/codex-home/config.toml"; chmod 0555 "$CX3_HAND/codex-home"
run_lane --engine codex codex-readonly-lane "$TMP/cx_repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a Codex lane starts over a read-only codex-home holding a link'
[ "$(cat "$TMP/victim-cred")" = must-survive-three ] || fail 'a link inside a read-only codex-home let the copy write outside the roots'; checks=$((checks + 1))
[ -f "$CX3_HAND/codex-home/config.toml" ] && [ ! -L "$CX3_HAND/codex-home/config.toml" ] && [ "$(cat "$CX3_HAND/codex-home/config.toml")" = made-up-setting ] || fail 'the fresh codex-home does not hold its own copy of the config'; checks=$((checks + 1))
chmod -R u+w "$CX3_HAND" 2>/dev/null || true

# Review of PR 541 (B2): a lane cannot save a refreshed login, so a login file not rewritten for over 7 days is refused at the start with the step to refresh it.
for cx_age in '10 days ago' '180 hours ago'; do
  touch -d "$cx_age" "$HOME_TEST/.codex/auth.json"
  : >"$TMP/tmux-calls"
  run_lane --engine codex codex-stale-login-lane "$TMP/cx_repo" sonnet "$PROMPT"
  assert_exit 1 "$LAST_STATUS" "a Codex lane is refused when the login is $cx_age"
  assert_contains "$LAST_OUTPUT" 'has not been refreshed for over 7 days' 'the refusal says how to refresh the login'
  # The refusal comes before the lane's window exists, so starting the lane again after the refresh is not blocked by one left behind.
  case "$(cat "$TMP/tmux-calls" 2>/dev/null)" in *new-window*) fail "a refused Codex start left a window behind ($cx_age)" ;; *) checks=$((checks + 1)) ;; esac
done
touch -d '6 days ago' "$HOME_TEST/.codex/auth.json"
run_lane --engine codex codex-fresh-login-lane "$TMP/cx_repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a Codex lane with a 6-day-old login starts'
touch "$HOME_TEST/.codex/auth.json"

run_lane --engine codex codex-model-lane "$REPO" gpt-test "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Codex accepts a non-Claude model'
assert_contains "$LAST_COMMAND" '-m gpt-test' 'Codex passes non-Claude models'

run_lane --engine codex codex-prefixed-claude-model "$REPO" claude-sonnet-5-5 "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Codex accepts a versioned Claude model name'
assert_not_contains "$LAST_COMMAND" ' -m ' 'Codex omits the flag for any claude-prefixed model'

# Copilot runs from the repo, permits tools, and omits Claude model names.
run_lane --engine copilot copilot-lane "$REPO" fable "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Copilot lane starts'
assert_contains "$LAST_COMMAND" 'cd ' 'Copilot changes to the repository'
assert_contains "$LAST_COMMAND" 'copilot -p ' 'Copilot uses prompt mode'
assert_contains "$LAST_COMMAND" '--allow-all-tools --log-dir ' 'Copilot gets tool access and its log directory'
COPILOT_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-copilot-lane"
assert_contains "$LAST_COMMAND" "--add-dir $(printf %q "$COPILOT_HAND")" 'Copilot gets write access to the lane folder'
assert_not_contains "$LAST_COMMAND" '--model ' 'Copilot omits Claude model names'
assert_contains "$LAST_COMMAND" 'out.log' 'Copilot output goes to out.log'
assert_contains "$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-copilot-lane/out.log")" 'exit 0' 'Copilot exit code is recorded in out.log'
[ ! -e "$REPO/injected" ] || fail 'Copilot prompt contents are not executed by the shell'
checks=$((checks + 1))

run_lane --engine copilot copilot-model-lane "$REPO" model-x "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Copilot accepts a non-Claude model'
assert_contains "$LAST_COMMAND" '--model model-x' 'Copilot passes non-Claude models'

run_lane --engine copilot copilot-prefixed-claude-model "$REPO" claude-3-5-sonnet-20241022 "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'Copilot accepts a dated Claude model name'
assert_not_contains "$LAST_COMMAND" '--model ' 'Copilot omits the flag for any claude-prefixed model'

# agy is edit-only: accept-edits and the sandbox, never a permission bypass, the hand-off folder added, and its own model names only.
run_lane --engine agy agy-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'agy lane starts'
AGY_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-agy-lane"
assert_contains "$LAST_COMMAND" 'agy -p ' 'agy uses prompt mode'
assert_contains "$LAST_COMMAND" '--mode accept-edits --sandbox --print-timeout 0 ' 'agy gets accept-edits, the sandbox and no print timeout'
assert_contains "$LAST_COMMAND" "--add-dir $(printf %q "$AGY_HAND")" 'agy gets write access to the lane folder'
assert_contains "$LAST_COMMAND" '--model gemini-4-hydrogen-high' 'a Claude alias becomes the default agy model'
assert_contains "$LAST_COMMAND" '$(cat -- ' 'agy reads the prompt file'
assert_contains "$LAST_COMMAND" 'out.log' 'agy output goes to out.log'
assert_contains "$(cat "$AGY_HAND/out.log")" 'exit 0' 'agy exit code is recorded in out.log'
assert_not_contains "$LAST_COMMAND" 'dangerously-skip-permissions' 'agy never skips permissions'
assert_not_contains "$LAST_COMMAND" '--mode auto' 'agy never runs in auto mode'
assert_not_contains "$(cat "$TMP/agy-calls")" 'dangerously-skip-permissions' 'the agy binary is never called with a permission bypass'
[ ! -e "$REPO/injected" ] || fail 'agy prompt contents are not executed by the shell'
# agy lanes start with enforced deny rules (6 Nov 2026: there were none; only the prompt header kept a lane out of a secrets file in the checkout).
AGY_SETTINGS="$AGY_HAND/agy-settings.json"
assert_contains "$(cat "$TMP/agy-calls")" "--settings $AGY_SETTINGS" 'agy is started with a per-session settings file'
[ -s "$AGY_SETTINGS" ] || fail 'the agy deny settings file is written before agy runs'
assert_contains "$(cat "$AGY_SETTINGS")" '"read_file(' 'agy deny rules cover file reads'
assert_contains "$(cat "$AGY_SETTINGS")" 'command(regex:.*git.*push.* (main|master)( .*)?)' 'agy deny rules cover a push to main or master'
checks=$((checks + 1))
# The header is on the lane's copy of the prompt, ahead of the caller's words; the caller's file is untouched.
AGY_PROMPT_COPY="$(cat "$AGY_HAND/prompt.md")"
assert_contains "$AGY_PROMPT_COPY" "You can edit files but cannot run commands. Make the change, then write $AGY_HAND/report.md: files changed, what each change does, and the exact commands the hub must run to test and commit." 'agy prompt copy carries the edit-only header'
assert_contains "$AGY_PROMPT_COPY" "Open only files in this checkout and in $AGY_HAND: any other read is refused and ends the run" 'agy header keeps reads inside the checkout and the lane folder'
assert_contains "$AGY_PROMPT_COPY" "$(cat "$PROMPT")" 'agy prompt copy keeps the caller prompt'
case "$AGY_PROMPT_COPY" in "You can edit files"*) checks=$((checks + 1)) ;; *) fail 'the agy header comes first' ;; esac
assert_not_contains "$(cat "$PROMPT")" 'You can edit files but cannot run commands' 'the caller prompt file is unchanged'
# A restart from a prompt that already sits in the hand-off folder, header and all, does not stack a second header.
AGY_AGAIN_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-agy-again"
mkdir -p "$AGY_AGAIN_HAND"
printf '%s\n' "$AGY_PROMPT_COPY" >"$AGY_AGAIN_HAND/prompt.md"
run_lane --engine agy agy-again "$REPO" sonnet "$AGY_AGAIN_HAND/prompt.md"
assert_exit 0 "$LAST_STATUS" 'agy restart from the hand-off prompt starts'
[ "$(grep -c '^You can edit files but cannot run commands' "$AGY_AGAIN_HAND/prompt.md")" = 1 ] || fail 'a restarted agy prompt keeps exactly one header'
checks=$((checks + 1))

# Model mapping: agy's own names pass through, Claude Code aliases and unknown names become the default.
for pair in gemini-4-hydrogen-low:gemini-4-hydrogen-low gemini-4-hydrogen-medium:gemini-4-hydrogen-medium gpt-oss-120b-medium:gpt-oss-120b-medium \
            claude-sonnet-4-6:claude-sonnet-4-6 claude-opus-4-6-thinking:claude-opus-4-6-thinking \
            opus:gemini-4-hydrogen-high sonnet:gemini-4-hydrogen-high haiku:gemini-4-hydrogen-high fable:gemini-4-hydrogen-high \
            claude-sonnet-5-5:gemini-4-hydrogen-high claude-3-5-sonnet-20241022:gemini-4-hydrogen-high model-x:gemini-4-hydrogen-high; do
  run_lane --engine agy "agy-map-${pair%%:*}" "$REPO" "${pair%%:*}" "$PROMPT"
  assert_exit 0 "$LAST_STATUS" "agy accepts model ${pair%%:*}"
  case "$LAST_COMMAND" in *"--model ${pair#*:} >"*|*"--model ${pair#*:}"[[:space:]]">"*) checks=$((checks + 1)) ;; *) fail "agy model ${pair%%:*} should map to ${pair#*:}: $LAST_COMMAND" ;; esac
done

run_lane --dry-run --engine agy agy-dry "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'agy dry run works'
assert_contains "$LAST_OUTPUT" 'agy\ -p\ ' 'agy dry run prints the command'
assert_not_contains "$LAST_OUTPUT" 'dangerously-skip-permissions' 'agy dry run never skips permissions'
assert_not_contains "$LAST_OUTPUT" 'LANE_NO_GITHUB' 'a hand start keeps its GitHub access'

# --no-github (the filler's free-engine lanes): the wrapper is told to hide the GitHub sign-in. Copilot signs in to GitHub to run, so it is refused.
run_lane --dry-run --no-github --engine agy agy-nogh "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'agy --no-github dry run works'
assert_contains "$LAST_OUTPUT" 'LANE_NO_GITHUB=1' 'agy --no-github tells the wrapper to hide the sign-in'
run_lane --dry-run --no-github --engine copilot copilot-nogh "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'copilot refuses --no-github'
assert_contains "$LAST_OUTPUT" 'cannot be kept for copilot' 'the refusal says why'
# The marker is kept beside the lane's folder: a later start of the same lane keeps no GitHub access, whatever it asks for.
mkdir -p "$HOME_TEST/.claude/state/lanes"
: >"$HOME_TEST/.claude/state/lanes/.no-github-$(date +%F)-marked-lane"
run_lane --dry-run --engine agy marked-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a marked lane starts on agy'
assert_contains "$LAST_OUTPUT" 'LANE_NO_GITHUB=1' 'a marked lane still hides the sign-in'
run_lane --dry-run --engine copilot marked-lane "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'a marked lane refuses copilot'
assert_contains "$LAST_OUTPUT" 'copilot cannot keep' 'the refusal names copilot'
# Moved on to Claude, the marked lane gets the same GitHub read denies the filler gives its Claude lanes.
run_lane --dry-run marked-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a marked lane starts on claude'
assert_contains "$LAST_OUTPUT" 'api.github.com' 'a marked claude lane is denied GitHub reads'
mkdir -p "$HOME_TEST/.claude/state/lanes/.deny"
printf 'not a rule\n' >"$HOME_TEST/.claude/state/lanes/.deny/$(date +%F)-marked-lane.txt"
run_lane --dry-run marked-lane "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_OUTPUT" 'api.github.com' 'a damaged rule file still denies GitHub web reads'
rm -f "$HOME_TEST/.claude/state/lanes/.deny/$(date +%F)-marked-lane.txt"
run_lane --dry-run unmarked-claude "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_OUTPUT" 'api.github.com' 'an unmarked claude lane is not'
run_lane --dry-run --no-github claude-nogh "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'a claude lane refuses --no-github'

# 6 Nov 2026: every lane is told the standing rule at start (start the next queue item at once; end a turn only with QUEUE EMPTY or BLOCKED).
run_lane --dry-run claude-rule-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a claude start dry run works'
plain_start="$(printf '%s' "$LAST_OUTPUT" | tr -d '\\')"   # a dry run shell-quotes the command more than once: drop the backslashes
assert_contains "$plain_start" 'Standing rule: when a step finishes, start the next item in your queue at once.' 'the start message carries the standing rule'
assert_contains "$plain_start" 'never retry the same action another way' 'the start message says a refusal is BLOCKED, never retried another way (issue 136)'
assert_contains "$plain_start" 'unless the refusal itself names a fix and says to run it again; then apply exactly that fix once' 'the exception: a refusal that names its own fix is applied once, as the refusal says (issue 136 review)'
assert_contains "$plain_start" 'A scratch folder is a fresh mktemp -d every time' 'the start message says a scratch folder is a fresh mktemp -d, never an old folder cleared with rm -rf and reused (job 310)'
assert_contains "$plain_start" 'items N' 'the start message asks for items N on a finished line 1'
# 27 Dec 2026: a lane's temp files go in its own folder, which lane_leftovers.py empties; Claude Code's own temp folder stays where it is.
assert_contains "$plain_start" "CLAUDE_CODE_TMPDIR=/tmp TMPDIR=" 'a claude lane gets its own TMPDIR and keeps Claude Code temp where it was'
assert_contains "$plain_start" "/afa-lane-tmp-$(id -u)/claude-rule-lane " 'the TMPDIR is named after the lane'
assert_contains "$plain_start" '## Proof' 'the start message asks for a ## Proof section'
assert_contains "$plain_start" 'End a turn only with QUEUE EMPTY or BLOCKED (who/what) on report.md line 1.' 'the start message names QUEUE EMPTY and BLOCKED'

# Sending follow-up text to one-shot lanes must stop before touching their tmux window.
run_lane --send codex-lane 'echo should-not-be-sent'
assert_exit 1 "$LAST_STATUS" 'Codex lane refuses --send'
assert_contains "$LAST_OUTPUT" 'start a new lane with a follow-up prompt' 'Codex --send refusal gives the next step'
[ ! -e "$TMP/tmux-sent" ] || fail 'Codex --send does not type into tmux'
checks=$((checks + 1))
run_lane --send copilot-lane 'echo should-not-be-sent'
assert_exit 1 "$LAST_STATUS" 'Copilot lane refuses --send'
assert_contains "$LAST_OUTPUT" 'start a new lane with a follow-up prompt' 'Copilot --send refusal gives the next step'
[ ! -e "$TMP/tmux-sent" ] || fail 'Copilot --send does not type into tmux'
checks=$((checks + 1))

run_lane --send agy-lane 'echo should-not-be-sent'
assert_exit 1 "$LAST_STATUS" 'agy lane refuses --send'
assert_contains "$LAST_OUTPUT" 'start a new lane with a follow-up prompt' 'agy --send refusal gives the next step'
[ ! -e "$TMP/tmux-sent" ] || fail 'agy --send does not type into tmux'
checks=$((checks + 1))

# Claude lanes retain the interactive --send, and an emptied input line is not delivery: the words must be in the lane's transcript.
LANE_SEND_CONFIRM_SECS=1 TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_exit 1 "$LAST_STATUS" 'Claude send with no transcript entry is not counted as sent'
assert_contains "$LAST_OUTPUT" 'NOT IN ITS TRANSCRIPT' 'Claude --send says the words are not in the transcript'

# opencode: headless, runs opencode_lane.sh with the checkout, the lane folder, a free-API model and the prompt file; no key or prompt in the command.
: >"$TMP/opencode-calls"
run_lane --engine opencode oc-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode lane starts'
OC_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-lane"
assert_contains "$LAST_COMMAND" 'opencode_lane.sh' 'opencode runs through the wrapper'
assert_contains "$LAST_COMMAND" "$(printf %q "$OC_HAND")" 'opencode gets the lane folder'
assert_contains "$LAST_COMMAND" 'google/gemini-3-flash-preview' 'a Claude alias becomes the free Gemini model'
assert_contains "$LAST_COMMAND" "$(printf %q "$OC_HAND/prompt.md")" 'the opencode prompt is a file the wrapper reads at run time'
assert_not_contains "$LAST_COMMAND" 'touch injected' 'the opencode prompt is not interpolated into the shell command'
assert_not_contains "$LAST_COMMAND" 'api-key' 'no key file is named in the opencode command'
assert_not_contains "$LAST_COMMAND" 'API_KEY' 'no key variable is named in the opencode command'
assert_contains "$LAST_COMMAND" 'out.log' 'opencode output goes to out.log'
assert_contains "$(cat "$OC_HAND/out.log")" 'exit 0' 'opencode exit code is recorded in out.log'
assert_contains "$(cat "$OC_HAND/out.log")" 'opencode: model google/gemini-3-flash-preview' 'the wrapper says which model ran'
assert_contains "$(cat "$TMP/opencode-calls")" "google/gemini-3-flash-preview $OC_HAND/opencode.json" 'opencode is called with the free model and the lane-folder config'
assert_contains "$(cat "$OC_HAND/opencode.json")" '"external_directory":{"*":"deny"' 'opencode may not leave the checkout except for two named folders'
assert_contains "$(cat "$OC_HAND/opencode.json")" "$OC_HAND/**" 'opencode may write the lane folder'
assert_contains "$(cat "$OC_HAND/opencode.json")" "$HOME_TEST/repos/.worktrees/$(basename "$REPO")--*/**" 'opencode may use its own repo worktrees'
assert_contains "$(cat "$OC_HAND/opencode.json")" "$HOME_TEST/repos/.worktrees/$(basename "$REPO")-wf-*/**" 'opencode may use its own director worktrees'
assert_not_contains "$(cat "$OC_HAND/opencode.json")" "$HOME_TEST/repos/.worktrees/**" 'opencode may not use every repo worktree'
[ ! -e "$REPO/opencode.json" ] || fail 'opencode writes its config to the lane folder, never into the repo'
# Issue 285: a lane started inside a linked worktree names its REPO in the permission rule, not the worktree (a rule built from
# "<worktree>--*" matches none of the repo's other worktrees).
: >"$TMP/opencode-calls"; : >"$TMP/curl-calls"
run_lane --engine opencode oc-wt "$UNPROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode lane starts inside a linked worktree'
WT_CONF="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-wt/opencode.json")"
assert_contains "$WT_CONF" "$HOME_TEST/repos/.worktrees/$(basename "$UNPROTECTED_REPO")--*/**" 'opencode rule names the repo, not the worktree'
assert_not_contains "$WT_CONF" "$(basename "$UNPROTECTED_WORKTREE")--*" 'opencode rule is not built from the worktree name'
[ ! -e "$REPO/injected" ] || fail 'opencode prompt contents are not executed by the shell'
assert_contains "$(cat "$OC_HAND/prompt.md")" "$(cat "$PROMPT")" 'opencode prompt copy keeps the caller prompt'
case "$(head -n1 "$OC_HAND/prompt.md")" in 'You can edit files'*) fail 'opencode prompt copy has no edit-only header' ;; *) checks=$((checks + 1)) ;; esac
assert_contains "$(cat "$OC_HAND/out.log")" 'tests ran' 'the lane output is kept even when it talks about rate limits'
assert_not_contains "$(cat "$OC_HAND/out.log")" 'free quota exhausted' 'a lane whose output only mentions quota is not out of quota'
case "$(grep -P '\toc-lane\t' "$HOME_TEST/.claude/state/lanes/index.tsv")" in *$'\topencode\t'*) checks=$((checks + 1)) ;; *) fail 'the index row says billing opencode' ;; esac

# Model mapping: provider/model names on a provider whose key the wrapper loads pass through, anything else is the free default.
for pair in opencode/big-pickle=opencode/big-pickle google/gemini-3.8-flash=google/gemini-3.8-flash openrouter/recursive/flint-v1.1:free=openrouter/recursive/flint-v1.1:free groq/openai/gpt-oss-120b=google/gemini-3-flash-preview opus=google/gemini-3-flash-preview; do
  run_lane --dry-run --engine opencode "oc-map" "$REPO" "${pair%%=*}" "$PROMPT"
  assert_exit 0 "$LAST_STATUS" "opencode accepts model ${pair%%=*}"
  case "$LAST_OUTPUT" in *"$(printf %q "${pair#*=}")"*) checks=$((checks + 1)) ;; *) fail "opencode model ${pair%%=*} should map to ${pair#*=}: $LAST_OUTPUT" ;; esac
done
# A model whose provider has no key on this machine is swapped for the first provider that has one (stw-117-ci, 6 Nov 2026: google/* with no key
# died with "Unexpected server error"): no Gemini key -> OpenRouter's free model; neither key -> OpenCode's keyless free tier. A named model on a
# keyed provider is not touched.
GEM_KEY="$HOME_TEST/.config/gemini/api-key"; OR_KEY="$HOME_TEST/.config/openrouter/api-key"
mv "$GEM_KEY" "$GEM_KEY.off"
run_lane --dry-run --engine opencode oc-nokey "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_OUTPUT" "$(printf %q openrouter/recursive/flint-v1.1:free)" 'no Gemini key: the default becomes the OpenRouter free model'
assert_not_contains "$LAST_OUTPUT" 'google/gemini' 'no Gemini key: no Gemini model is passed'
mv "$OR_KEY" "$OR_KEY.off"
run_lane --dry-run --engine opencode oc-nokey "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_OUTPUT" "$(printf %q opencode/big-pickle)" 'no keys: the default becomes the keyless OpenCode model'
run_lane --dry-run --engine opencode oc-nokey "$REPO" google/gemini-3.8-flash "$PROMPT"
assert_contains "$LAST_OUTPUT" "$(printf %q opencode/big-pickle)" 'no keys: a named Gemini model is swapped too'
run_lane --dry-run --engine opencode oc-nokey "$REPO" opencode/big-pickle "$PROMPT"
assert_contains "$LAST_OUTPUT" "$(printf %q opencode/big-pickle)" 'the keyless model is kept as asked'
mv "$GEM_KEY.off" "$GEM_KEY"; mv "$OR_KEY.off" "$OR_KEY"
# Groq's free tier (8000 tokens/minute) is smaller than OpenCode's own prompt, so it is never passed through.
run_lane --dry-run --engine opencode oc-free "$REPO" groq/openai/gpt-oss-120b "$PROMPT"
assert_not_contains "$(grep 'send-keys' <<<"$LAST_OUTPUT")" 'groq' 'opencode never runs on Groq'

# Fallback: the first provider reports its free limit, the second takes the same prompt; both out leaves the line the dispatcher reads.
: >"$TMP/opencode-calls"
OPENCODE_QUOTA_MODELS="google/gemini-3-flash-preview" run_lane --engine opencode oc-fallback "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode fallback lane starts'
OC_FB="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-fallback/out.log")"
assert_contains "$OC_FB" 'google/gemini-3-flash-preview is out of free quota or rate limit; trying the next provider' 'the first provider out of quota is named'
assert_contains "$OC_FB" 'opencode: model openrouter/recursive/flint-v1.1:free' 'the second provider takes over'
assert_contains "$OC_FB" 'tests ran' 'the second provider ran the prompt'
assert_not_contains "$OC_FB" 'free quota exhausted' 'one provider left means not exhausted'
assert_contains "$OC_FB" 'exit 0' 'the fallback run ends with exit 0'
[ "$(grep -c '' "$TMP/opencode-calls")" = 2 ] || fail 'the fallback calls opencode twice'
: >"$TMP/opencode-calls"
OPENCODE_QUOTA_MODELS="google/gemini-3-flash-preview openrouter/recursive/flint-v1.1:free opencode/big-pickle" run_lane --engine opencode oc-exhausted "$REPO" sonnet "$PROMPT"
OC_EX="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-exhausted/out.log")"
assert_contains "$OC_EX" 'opencode: free quota exhausted on every provider' 'both providers out ends with the line the dispatcher reads'
assert_not_contains "$OC_EX" 'exit 0' 'an exhausted opencode lane does not exit 0'
assert_contains "$OC_EX" 'exit 75' 'an exhausted opencode lane exits 75'
# A provider that loops on its limit error (OpenCode retries forever) is stopped while it runs, not left to the time limit.
: >"$TMP/opencode-calls"
OPENCODE_LOOP_MODELS="google/gemini-3-flash-preview" run_lane --engine opencode oc-loop "$REPO" sonnet "$PROMPT"
OC_LP="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-loop/out.log")"
assert_contains "$OC_LP" 'google/gemini-3-flash-preview is out of free quota or rate limit' 'a looping provider is caught while it runs'
assert_contains "$OC_LP" 'opencode: model openrouter/' 'a looping provider falls through to the next'
# Issue 542 (21 Dec 2026): a model that dies at its start on an error that is not a quota line (the vendor no longer serves it) is recorded, the lane
# goes on to the next model with the reason printed, the next start skips the recorded model, and when every model is dead the lane ends with
# "no free model started" and exit 75 (lane_quota_fallback.sh then moves it to Claude).
BAD_REC="$HOME_TEST/.claude/state/opencode-bad-models"; rm -rf -- "$BAD_REC"
: >"$TMP/opencode-calls"
OPENCODE_DEAD_MODELS="google/gemini-3-flash-preview" run_lane --engine opencode oc-dead "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a lane whose first model is dead still starts'
OC_DD="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-dead/out.log")"
assert_contains "$OC_DD" 'opencode: google/gemini-3-flash-preview failed at its start (' 'a dead model is named with its reason'
assert_contains "$OC_DD" 'is not found' 'the reason is printed'
assert_not_contains "$(grep '^opencode:' <<<"$OC_DD")" 'ACCT-77' 'the account text is not copied into the one-line reason'
assert_contains "$OC_DD" 'opencode: model openrouter/recursive/flint-v1.1:free' 'the next model takes over'
assert_contains "$OC_DD" 'tests ran' 'the next model ran the prompt'
assert_not_contains "$OC_DD" 'no free model started' 'one model left means a start'
[ "$(ls "$BAD_REC" 2>/dev/null | wc -l)" = 1 ] || fail "one record for the dead model: $(ls "$BAD_REC" 2>/dev/null)"
checks=$((checks + 1))
# the next start does not begin on the recorded model, and says why in one line
run_lane --dry-run --engine opencode oc-dead2 "$REPO" google/gemini-3-flash-preview "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode dry run with a recorded model'
assert_contains "$LAST_OUTPUT" 'note: opencode skips the model "google/gemini-3-flash-preview" because it failed its last start (' 'the skip is told in one line'
assert_contains "$LAST_OUTPUT" "$(printf %q openrouter/recursive/flint-v1.1:free)" 'the lane starts on the next model'
assert_not_contains "$(grep 'send-keys' <<<"$LAST_OUTPUT")" "$(printf %q google/gemini-3-flash-preview)" 'the recorded model is not passed'
# a record past the time limit does not count
OPENCODE_BAD_MODEL_TTL=0 run_lane --dry-run --engine opencode oc-dead3 "$REPO" google/gemini-3-flash-preview "$PROMPT"
assert_contains "$(grep 'send-keys' <<<"$LAST_OUTPUT")" "$(printf %q google/gemini-3-flash-preview)" 'an expired record is ignored'
# every model dead: no free model started, exit 75
rm -rf -- "$BAD_REC"; : >"$TMP/opencode-calls"
OPENCODE_DEAD_MODELS="google/gemini-3-flash-preview openrouter/recursive/flint-v1.1:free opencode/big-pickle" run_lane --engine opencode oc-alldead "$REPO" sonnet "$PROMPT"
OC_AD="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-oc-alldead/out.log")"
assert_contains "$OC_AD" 'opencode: no free model started' 'every model dead ends with its own line'
assert_not_contains "$OC_AD" 'free quota exhausted' 'a dead model is not a quota problem'
assert_contains "$OC_AD" 'exit 75' 'an all-dead opencode lane exits 75'
# and the start after that: all three recorded, the lane still starts (dry run) on the first default and opencode_lane.sh will say why
run_lane --dry-run --engine opencode oc-alldead2 "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a start with every model recorded still goes ahead and the engine explains'
rm -rf -- "$BAD_REC"

# The client guard covers opencode like the other engines, and ~/repos itself is refused too (the free APIs train on input).
# A client repository no longer refuses opencode (codex stays refused: no real container run finished); (10 Dec 2026, Jonathan's "yes"): opencode runs inside lane_container.sh, which shows it only
# the worktree and the lane folder. --dry-run prints the command the lane would send (the container itself is proven in run_lane_container_docker.sh).
run_lane --dry-run --engine opencode client-oc "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode: a client repository runs in the container'
assert_contains "$LAST_OUTPUT" 'lane_container.sh' 'opencode on a client repository goes through lane_container.sh'
assert_contains "$LAST_OUTPUT" 'GOOGLE_GENERATIVE_AI_API_KEY=' 'opencode in the container gets its provider key by file, never on the command line'
assert_not_contains "$LAST_OUTPUT" 'lane_hide_secrets.sh' 'a container run has no namespace wrapper'
run_lane --dry-run --engine opencode plain-oc "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_OUTPUT" 'lane_container.sh' 'opencode outside a client repository runs as before'
assert_contains "$LAST_OUTPUT" 'lane_hide_secrets.sh' 'opencode outside a client repository keeps the namespace wrapper'
run_lane --dry-run --engine opencode client-oc-cd "$HOME_TEST/repos/CD" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: ~/repos/CD stays refused for a vendor engine'
assert_contains "$LAST_OUTPUT" '~/repos/CD' 'the CD refusal names the tree'
run_lane --dry-run --engine opencode listed-oc "$HOME_TEST/repos/listed-only-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode: a repository only in client-repos.txt runs in the container'
assert_contains "$LAST_OUTPUT" 'lane_container.sh' 'a client-repos.txt repository goes through lane_container.sh'
run_lane --engine copilot blocked-listed-copilot "$HOME_TEST/repos/listed-only-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'copilot: client-repos-only repository is refused'
run_lane --engine opencode blocked-cd-oc "$HOME_TEST/repos/CD/nested" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: the protected CD tree is refused'
run_lane --engine opencode blocked-home-repos "$HOME_TEST/repos" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: ~/repos itself is refused'
assert_contains "$LAST_OUTPUT" 'free APIs train on their input' 'the ~/repos refusal says why'
run_lane --engine opencode blocked-home-oc "$HOME_TEST" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: the folder above ~/repos is refused'
run_lane --engine opencode blocked-root-oc / sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: / is refused'
run_lane --engine opencode --allow-client allowed-client-oc "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'opencode: --allow-client bypasses the repository guard'
# local: OpenCode on an Ollama server on this machine. Headless, same wrapper shape as opencode, never a hosted model, never a key.
HELP_LOCAL="$(HOME="$HOME_TEST" bash "$SCRIPT" --help)"
assert_contains "$HELP_LOCAL" '--engine claude|codex|copilot|agy|opencode|local' 'help lists the local engine'
assert_not_contains "$HELP_LOCAL" 'opencode and local refuse repositories' 'help no longer says local refuses client repositories'
assert_contains "$HELP_LOCAL" 'local runs on this machine' 'help explains why local skips the client-repo refusal'
: >"$TMP/opencode-calls"; : >"$TMP/curl-calls"
run_lane --engine local lo-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local lane starts'
LO_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-lane"
assert_contains "$LAST_COMMAND" 'local_lane.sh' 'local runs through its wrapper'
assert_contains "$LAST_COMMAND" 'ollama/qwen3.5:9b' 'a Claude alias becomes the default local model'
assert_contains "$LAST_COMMAND" "$(printf %q "$LO_HAND/prompt.md")" 'the local prompt is a file the wrapper reads at run time'
assert_not_contains "$LAST_COMMAND" 'touch injected' 'the local prompt is not interpolated into the shell command'
assert_not_contains "$LAST_COMMAND" 'API_KEY' 'no key variable is named in the local command'
assert_contains "$(cat "$LO_HAND/out.log")" 'local: model ollama/qwen3.5:9b on http://127.0.0.1:11434' 'the wrapper says which model and server ran'
assert_contains "$(cat "$LO_HAND/out.log")" 'exit 0' 'local exit code is recorded in out.log'
# A clean process exit without a model-written report is not proof of completed work.
assert_contains "$(head -1 "$LO_HAND/report.md")" "BLOCKED engine exited 0 without writing report.md | takes it: the hub | next: read out.log's last lines" 'a local lane that exits 0 without a report is BLOCKED, not DONE'
assert_contains "$(cat "$TMP/curl-calls")" 'http://127.0.0.1:11434/api/tags' 'the server is asked what it holds before OpenCode starts'
assert_contains "$(cat "$TMP/opencode-calls")" "ollama/qwen3.5:9b $LO_HAND/opencode.json" 'opencode is called with the local model and the lane-folder config'
LO_CONF="$(cat "$LO_HAND/opencode.json")"
assert_contains "$LO_CONF" '"baseURL": "http://127.0.0.1:11434/v1"' 'the local config points at the local server'
assert_contains "$LO_CONF" '"enabled_providers"' 'only the ollama provider is enabled'
assert_not_contains "$LO_CONF" 'google' 'no hosted provider is in the local config'
assert_not_contains "$LO_CONF" 'openrouter' 'no OpenRouter provider is in the local config'
assert_contains "$LO_CONF" "$LO_HAND/**" 'local may write the lane folder'
assert_contains "$LO_CONF" "$HOME_TEST/repos/.worktrees/$(basename "$REPO")--*/**" 'local may use its own repo worktrees'
assert_not_contains "$LO_CONF" "$HOME_TEST/repos/.worktrees/**" 'local may not use every repo worktree'
[ ! -e "$REPO/opencode.json" ] || fail 'local writes its config to the lane folder, never into the repo'
# Issue 285: a lane started inside a linked worktree names its REPO in the permission rule, not the worktree (a rule built from
# "<worktree>--*" matches none of the repo's other worktrees).
: >"$TMP/opencode-calls"; : >"$TMP/curl-calls"
run_lane --engine local lo-wt "$UNPROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local lane starts inside a linked worktree'
WT_CONF="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-wt/opencode.json")"
assert_contains "$WT_CONF" "$HOME_TEST/repos/.worktrees/$(basename "$UNPROTECTED_REPO")--*/**" 'local rule names the repo, not the worktree'
assert_not_contains "$WT_CONF" "$(basename "$UNPROTECTED_WORKTREE")--*" 'local rule is not built from the worktree name'
[ ! -e "$REPO/injected" ] || fail 'local prompt contents are not executed by the shell'
case "$(grep -P '\tlo-lane\t' "$HOME_TEST/.claude/state/lanes/index.tsv")" in *$'\tlocal\t'*) checks=$((checks + 1)) ;; *) fail 'the index row says billing local' ;; esac
# Issue 285 (the repo-name half is fixed and tested above): both free engines must also allow the lane's own folder outright.
for eng in opencode local; do
  WT="$HOME_TEST/repos/.worktrees/Some_Repo--issue-4"; mkdir -p "$WT"
  : >"$TMP/opencode-calls"; : >"$TMP/curl-calls"
  run_lane --engine "$eng" "wt-$eng" "$WT" sonnet "$PROMPT"
  assert_exit 0 "$LAST_STATUS" "$eng lane starts in a worktree folder"
  WT_CONF="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-wt-$eng/opencode.json")"
  assert_contains "$WT_CONF" "$WT/**" "$eng may edit inside its own worktree"
  WT_OK="$(python3 -I -c 'import fnmatch,json,sys
c=json.loads(sys.argv[1])["permission"]["external_directory"]
sys.exit(0 if any(v=="allow" and fnmatch.fnmatchcase(sys.argv[2]+"/global/.claude/scripts/lane.sh",k) for k,v in c.items()) else 1)' "$WT_CONF" "$WT" && echo yes || echo no)"
  assert_contains "$WT_OK" yes "$eng: a file inside the worktree is allowed by some rule"
done
# A model named ollama/<tag> passes through; a hosted name does not.
run_lane --dry-run --engine local lo-map "$REPO" ollama/gpt-oss:20b "$PROMPT"
case "$LAST_OUTPUT" in *'ollama/gpt-oss:20b'*) checks=$((checks + 1)) ;; *) fail "ollama/gpt-oss:20b should pass through: $LAST_OUTPUT" ;; esac
run_lane --dry-run --engine local lo-map2 "$REPO" google/gemini-3-flash-preview "$PROMPT"
assert_not_contains "$(grep 'send-keys' <<<"$LAST_OUTPUT")" 'gemini' 'a hosted model name never reaches a local lane'
# No server, or the model not pulled: stop before OpenCode starts, say so, and exit 69. Never a hosted fallback.
: >"$TMP/opencode-calls"
LOCAL_STUB_DOWN=1 run_lane --engine local lo-down "$REPO" sonnet "$PROMPT"
LO_DOWN="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-down/out.log")"
assert_contains "$LO_DOWN" 'local: no Ollama server answers at http://127.0.0.1:11434' 'a missing server is named'
assert_contains "$LO_DOWN" 'exit 69' 'a missing server exits 69'
[ ! -s "$TMP/opencode-calls" ] || fail 'opencode must not start when the local server is down'
LOCAL_STUB_TAGS='{"name":"gpt-oss:20b"}' run_lane --engine local lo-nomodel "$REPO" sonnet "$PROMPT"
LO_NM="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-nomodel/out.log")"
assert_contains "$LO_NM" 'local: model qwen3.5:9b is not on the server' 'a model that is not pulled is named'
assert_contains "$LO_NM" 'exit 69' 'a missing model exits 69'
[ ! -s "$TMP/opencode-calls" ] || fail 'opencode must not start when the model is not pulled'
# The wrapper talks only to this machine.
LOCAL_LANE_URL=http://example.com:11434 run_lane --engine local lo-remote "$REPO" sonnet "$PROMPT"
LO_RM="$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-remote/out.log")"
assert_contains "$LO_RM" 'a local lane talks only to this machine' 'a remote server URL is refused'
assert_contains "$LO_RM" 'exit 69' 'a remote server URL exits 69'
# A loopback-looking prefix does not make a URL local: userinfo, a trailing path or a look-alike host are refused, and nothing is fetched.
: >"$TMP/curl-calls"
for bad in 'http://127.0.0.1:11434@example.com' 'http://127.0.0.1@example.com:80' 'http://localhost.example.com:11434' 'http://127.0.0.1:11434/x?y=z' 'https://127.0.0.1:11434'; do
  LOCAL_LANE_URL="$bad" run_lane --engine local lo-bad-url "$REPO" sonnet "$PROMPT"
  assert_contains "$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-bad-url/out.log")" 'a local lane talks only to this machine' "refused: $bad"
done
[ ! -s "$TMP/curl-calls" ] || fail 'a refused server URL must not be fetched'
LOCAL_LANE_URL=http://localhost:11435/ run_lane --engine local lo-localhost "$REPO" sonnet "$PROMPT"
assert_contains "$(cat "$HOME_TEST/.claude/state/lanes/$(date +%F)-lo-localhost/out.log")" 'on http://localhost:11435' 'localhost with a port (and a trailing slash) is accepted'
# local keeps every edit on this machine, so the client-repo refusal does not apply to it (the no-AI wall in test_lane_no_ai_wall.sh still does).
: >"$TMP/opencode-calls"; : >"$TMP/curl-calls"
run_lane --engine local allowed-client-lo "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local: client-senders.tsv repository starts without --allow-client'
run_lane --engine local allowed-listed-lo "$HOME_TEST/repos/listed-only-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local: client-repos.txt repository starts without --allow-client'
run_lane --engine local allowed-cd-lo "$HOME_TEST/repos/CD/nested" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local: the CD tree starts without --allow-client'
run_lane --engine local allowed-wt-lo "$PROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local: worktree of a client repository starts without --allow-client'
run_lane --engine local allowed-home-repos-lo "$HOME_TEST/repos" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'local: ~/repos itself starts without --allow-client'

mv "$HOME_TEST/repos/hub/client-repos.txt" "$TMP/client-repos.txt"
run_lane --engine opencode missing-repos-list-oc "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: a missing client list fails closed'
mv "$TMP/client-repos.txt" "$HOME_TEST/repos/hub/client-repos.txt"
run_lane --dry-run --engine bogus oc-bad "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'an unknown engine is refused'
assert_contains "$LAST_OUTPUT" 'opencode, local, or cc-local' 'the unknown-engine message lists opencode, local and cc-local'
run_lane --engine opencode --console oc-console "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'opencode: --console is refused'
run_lane --send oc-lane 'echo should-not-be-sent'
assert_exit 1 "$LAST_STATUS" 'opencode lane refuses --send'

# The second TSV field expands ~/ and protects client repositories; comments, blanks,
# and the header row are not repository paths.
run_lane --dry-run --engine codex client-codex "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'codex: a client repository is still refused (its container run has no proven task yet)'
assert_contains "$LAST_OUTPUT" 'protected client repository' 'codex refusal explains the client-repository guard'
assert_not_contains "$LAST_OUTPUT" 'lane_container.sh' 'a refused codex lane never builds a container command'
run_lane --dry-run --engine opencode client-oc-scan "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_contains "$LAST_OUTPUT" '--scan' 'the prompt and lane folder are scanned for secret values before the container starts'
run_lane --engine copilot blocked-client "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'copilot: protected repository is refused'
assert_contains "$LAST_OUTPUT" 'protected client repository' 'refusal explains the client-repository guard'

# The client guard covers agy exactly like Codex and Copilot.
run_lane --engine agy blocked-client-agy "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'agy: protected repository is refused'
assert_contains "$LAST_OUTPUT" 'refusing engine agy' 'agy refusal names the engine'
assert_contains "$LAST_OUTPUT" 'protected client repository' 'agy refusal explains the client-repository guard'
run_lane --engine agy blocked-listed-agy "$HOME_TEST/repos/listed-only-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'agy: client-repos-only repository is refused'
run_lane --engine agy --allow-client allowed-client-agy "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'agy: --allow-client bypasses the repository guard'

# client-repos.txt protects repositories absent from the sender list, including children.
run_lane --dry-run --engine codex listed-only "$HOME_TEST/repos/listed-only-repo" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'codex: client-repos-only repository is refused'
run_lane --dry-run --engine codex listed-child "$HOME_TEST/repos/listed-only-repo/nested" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'codex: subfolder of a client-repos entry is refused'

# Commented paths do not protect repositories.
run_lane --engine codex allowed-commented "$HOME_TEST/repos/commented-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'commented-out path is not protected'
run_lane --engine codex allowed-header-path "$TMP/repo_dir" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'client-senders.tsv header is not treated as a repository path'

run_lane --engine copilot --allow-client allowed-client "$HOME_TEST/repos/sample-client-repo" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client bypasses the repository guard'
assert_contains "$LAST_COMMAND" 'copilot -p ' '--allow-client starts the selected engine'

# A protected main checkout also protects linked worktrees outside its path.
run_lane --dry-run --engine codex container-protected-worktree "$PROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'codex: a worktree of a protected repository is refused'
assert_not_contains "$LAST_OUTPUT" 'lane_container.sh' 'a refused worktree never builds a container command'
run_lane --engine copilot blocked-protected-worktree "$PROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'worktree of a protected repository is refused'
assert_contains "$LAST_OUTPUT" 'protected client repository' 'worktree refusal explains the repository guard'
mkdir "$PROTECTED_WORKTREE/nested"
run_lane --engine copilot blocked-protected-worktree-child "$PROTECTED_WORKTREE/nested" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'subfolder of a protected worktree is refused'
run_lane --engine codex allowed-unprotected-worktree "$UNPROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'worktree of an unprotected repository is allowed'
run_lane --engine codex --allow-client allowed-protected-worktree "$PROTECTED_WORKTREE" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client overrides the protected worktree check'

run_lane --engine codex blocked-cd "$HOME_TEST/repos/CD/nested" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'the protected CD tree is refused'
assert_contains "$LAST_OUTPUT" 'under the protected ~/repos/CD tree' 'CD refusal explains the guard'

# A directory at either list path is invalid, and --allow-client still overrides it.
mv "$HOME_TEST/repos/hub/client-senders.tsv" "$TMP/client-senders.tsv"
mkdir "$HOME_TEST/repos/hub/client-senders.tsv"
run_lane --engine codex directory-senders-list "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'directory at client-senders.tsv is refused'
assert_contains "$LAST_OUTPUT" 'client-senders.tsv is missing or unreadable' 'directory sender-list refusal names the file'
run_lane --engine codex --allow-client directory-senders-list-allowed "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client overrides a directory at client-senders.tsv'
rmdir "$HOME_TEST/repos/hub/client-senders.tsv"
mv "$TMP/client-senders.tsv" "$HOME_TEST/repos/hub/client-senders.tsv"

mv "$HOME_TEST/repos/hub/client-repos.txt" "$TMP/client-repos.txt"
mkdir "$HOME_TEST/repos/hub/client-repos.txt"
run_lane --engine codex directory-repos-list "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'directory at client-repos.txt is refused'
assert_contains "$LAST_OUTPUT" 'client-repos.txt is missing or unreadable' 'directory repo-list refusal names the file'
run_lane --engine codex --allow-client directory-repos-list-allowed "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client overrides a directory at client-repos.txt'
rmdir "$HOME_TEST/repos/hub/client-repos.txt"
mv "$TMP/client-repos.txt" "$HOME_TEST/repos/hub/client-repos.txt"

# A missing client-repos.txt also fails closed, unless explicitly overridden.
mv "$HOME_TEST/repos/hub/client-repos.txt" "$TMP/client-repos.txt"
run_lane --engine codex missing-repos-list "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'missing client-repos.txt is refused'
assert_contains "$LAST_OUTPUT" 'client-repos.txt is missing or unreadable' 'missing client-repos refusal names the file'
run_lane --engine codex --allow-client missing-repos-list-allowed "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client bypasses a missing client-repos.txt'
mv "$TMP/client-repos.txt" "$HOME_TEST/repos/hub/client-repos.txt"

# A missing TSV fails closed, including for a non-client repository.
mv "$HOME_TEST/repos/hub/client-senders.tsv" "$TMP/client-senders.tsv"
run_lane --engine codex missing-list "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'missing repository list is refused'
assert_contains "$LAST_OUTPUT" 'client-senders.tsv is missing or unreadable' 'missing-list refusal explains why'
run_lane --engine codex --allow-client missing-list-allowed "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-client bypasses a missing list'

INDEX="$HOME_TEST/.claude/state/lanes/index.tsv"
# Resume checks use the latest index billing value before checking for a session id.
for lane_engine in codex copilot agy; do
  resume_name="resume-$lane_engine-check"
  printf '%s\t%s\t%s\tsonnet\t%s\t%s\t%s\t-\t-\n' "$(date +%F)" "$resume_name" "$REPO" "$lane_engine" "$PROMPT" "$TMP/no-report" >>"$INDEX"
  run_lane --resume "$resume_name"
  assert_exit 1 "$LAST_STATUS" "$lane_engine lane refuses --resume without an interactive session"
  assert_contains "$LAST_OUTPUT" 'headless lane' "$lane_engine --resume refusal identifies a headless lane"
  assert_contains "$LAST_OUTPUT" 'start a new lane with a follow-up prompt' "$lane_engine --resume refusal gives the next step"
done

# Claude lanes retain the existing resume command construction.
printf '%s\tclaude-resume-check\t%s\tsonnet\tsubscription\t%s\t%s\tsession-123\t-\n' \
  "$(date +%F)" "$REPO" "$PROMPT" "$TMP/claude-resume-report.md" >>"$INDEX"
run_lane --dry-run --resume claude-resume-check
assert_exit 0 "$LAST_STATUS" 'Claude lane still supports --resume'
assert_contains "$LAST_OUTPUT" 'claude\ --resume\ session-123\ --model\ sonnet' 'Claude resume command remains unchanged'
assert_contains "$LAST_OUTPUT" "--add-dir\\ $TMP" 'Claude resume gets the report folder as a working folder'

# Existing subscription rows and new engine values remain readable in --status.
assert_contains "$(cut -f5 "$INDEX")" 'subscription' 'default lane keeps the old billing value'
assert_contains "$(cut -f5 "$INDEX")" 'codex' 'Codex is recorded in the existing column'
assert_contains "$(cut -f5 "$INDEX")" 'copilot' 'Copilot is recorded in the existing column'
if TMUX_HAS_SESSION=1 TMUX_WINDOWS='default-lane codex-lane copilot-lane' \
  HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" \
  bash "$SCRIPT" --status >"$TMP/status.out" 2>&1; then
  checks=$((checks + 1))
else
  cat "$TMP/status.out" >&2
  fail '--status exits successfully for old and new rows'
fi
STATUS_OUTPUT="$(cat "$TMP/status.out")"
assert_contains "$STATUS_OUTPUT" 'engine/billing:subscription' 'status still reads legacy billing rows'
assert_contains "$STATUS_OUTPUT" 'engine/billing:codex' 'status displays the Codex engine'
assert_contains "$STATUS_OUTPUT" 'engine/billing:copilot' 'status displays the Copilot engine'
# A long status is written to a file for a session that asked for that (AFA_BIG_OUT=1); --full and machine readers get it all.
if TMUX_HAS_SESSION=1 TMUX_WINDOWS='default-lane codex-lane copilot-lane' AFA_BIG_OUT=1 AFA_LANE_FOLDER="$TMP" \
  HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/status-calls2" TMUX_SENT="$TMP/status-sent2" \
  bash "$SCRIPT" --status --full >"$TMP/status-full.out" 2>&1; then checks=$((checks + 1)); else fail '--status --full exits successfully'; fi
assert_contains "$(cat "$TMP/status-full.out")" 'engine/billing:copilot' '--status --full prints every row'

# Lean Claude lanes: effort high on every model, connectors/plugins/Artifact off, workspace CLAUDE.md swapped for the slim rules.
PROMPT_MAIL="$TMP/prompt-mail.md"
printf 'Check the Gmail drafts for replies.\n' >"$PROMPT_MAIL"
run_lane --allow-high-tier "engines test fixture" lean-opus "$REPO" opus "$PROMPT"
assert_contains "$LAST_COMMAND" '--effort high' 'opus defaults to effort high'
assert_not_contains "$LAST_COMMAND" 'xhigh' 'no lane defaults to xhigh'
assert_contains "$LAST_COMMAND" 'disableClaudeAiConnectors' 'connectors are off by default'
assert_contains "$LAST_COMMAND" 'rules_reminder.py' 'a Claude lane starts with the rules reminder hook'
assert_contains "$LAST_COMMAND" 'bashOutputMaxChars' 'a Claude lane caps inline command output at 12000 characters'
assert_contains "$LAST_COMMAND" 'PostToolUseFailure' 'the reminder hook also watches failed calls'
assert_contains "$LAST_COMMAND" 'AFA_BIG_OUT=1' 'a Claude lane asks for big output to go to a file'
assert_contains "$LAST_COMMAND" 'AFA_LANE_FOLDER=' 'a Claude lane names its folder for big output'
assert_contains "$LAST_COMMAND" 'superpowers@claude-plugins-official' 'listed plugins are switched off'
assert_contains "$LAST_COMMAND" 'creative-writing@grey-haven-plugins' 'creative-writing is switched off'
assert_not_contains "$LAST_COMMAND" 'afa-mods' 'afa-mods stays on'
assert_not_contains "$LAST_COMMAND" 'security-guidance' 'security-guidance stays on'
assert_contains "$LAST_COMMAND" '--disallowedTools Artifact' 'the Artifact tools are withheld'
assert_not_contains "$LAST_COMMAND" 'claudeMdExcludes' 'workspace CLAUDE.md is kept while no rule file exists'
assert_not_contains "$LAST_COMMAND" 'append-system-prompt-file' 'no rule file, no appended rules'
assert_not_contains "$LAST_COMMAND" 'autoMemoryEnabled' 'the memory index is kept while no rule file exists'
assert_contains "$LAST_OUTPUT" 'connectors off' 'start line reports connectors off'
run_lane lean-haiku "$REPO" haiku "$PROMPT"
assert_not_contains "$LAST_COMMAND" '--effort' 'haiku takes no effort'
run_lane --allow-high-tier "engines test fixture" --effort max lean-max "$REPO" opus "$PROMPT"
assert_contains "$LAST_COMMAND" '--effort max' '--effort still overrides'

printf '# Lane rules (pointer)\n' >"$HOME_TEST/repos/hub/lane-rules.md"
mkdir -p "$HOME_TEST/repos/hub/lane-rules"
printf '## core\n\n- core rule\n' >"$HOME_TEST/repos/hub/lane-rules/core.md"
printf '## mail\n\n- mail rule\n' >"$HOME_TEST/repos/hub/lane-rules/mail.md"
mkdir -p "$HOME_TEST/.claude/commands" "$HOME_TEST/.claude/skills/zz-off-skill" "$HOME_TEST/.claude/skills/graphify" "$HOME_TEST/.claude/skills/no-skill-file"
: >"$HOME_TEST/.claude/commands/zz-off-cmd.md"; : >"$HOME_TEST/.claude/commands/prep.md"
: >"$HOME_TEST/.claude/skills/zz-off-skill/SKILL.md"; : >"$HOME_TEST/.claude/skills/graphify/SKILL.md"
run_lane lean-rules "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_COMMAND" 'claudeMdExcludes' 'workspace CLAUDE.md is excluded once the rule file exists'
assert_contains "$LAST_COMMAND" "$HOME_TEST/repos/CLAUDE.md" 'the exclude names the workspace CLAUDE.md'
assert_contains "$LAST_COMMAND" "--append-system-prompt-file $(echo "$HOME_TEST"/.claude/state/lanes/.rules/*-lean-rules.md)" 'the composed rules are appended'
assert_contains "$(cat "$HOME_TEST"/.claude/state/lanes/.rules/*-lean-rules.md)" 'core rule' 'the composed rules hold core'
assert_not_contains "$(cat "$HOME_TEST"/.claude/state/lanes/.rules/*-lean-rules.md)" 'mail rule' 'a lane with no mail words gets no mail part'
assert_contains "$LAST_COMMAND" 'autoMemoryEnabled' 'the memory index is off once the rule file exists'
assert_contains "$LAST_COMMAND" 'syncClaudeAiSkills' 'claude.ai synced skills are off'
assert_contains "$LAST_COMMAND" 'skillOverrides' 'skills not on the keep list are switched off'
assert_contains "$LAST_COMMAND" 'zz-off-cmd\":\"off' 'a command not on the keep list is off'
assert_contains "$LAST_COMMAND" 'zz-off-skill\":\"off' 'a skill not on the keep list is off'
assert_contains "$LAST_COMMAND" 'auto-mode-setup\":\"off' 'the auto-mode setup pop-up is off (it froze lanes on 5 Nov)'
assert_contains "$LAST_COMMAND" 'claude-api\":\"off' 'a built-in skill with no folder under the claude home is off (issue 169)'
assert_contains "$LAST_COMMAND" 'dataviz\":\"off' 'the chart skill is off in a lane (issue 169)'
assert_not_contains "$LAST_COMMAND" 'loop\":\"off' 'the loop skill stays on: lane prompts use it'
assert_not_contains "$LAST_COMMAND" 'workflow-authoring\":\"off' 'workflow-authoring stays on: off, it grows the Workflow tool by about 4,300 tokens (issue 169)'
assert_not_contains "$LAST_COMMAND" 'prep\":\"off' 'a kept command stays on'
assert_not_contains "$LAST_COMMAND" 'graphify\":\"off' 'a kept skill stays on'
assert_not_contains "$LAST_COMMAND" 'no-skill-file' 'a folder without SKILL.md is not a skill'

run_lane lean-mail "$REPO" sonnet "$PROMPT_MAIL"
assert_contains "$(cat "$HOME_TEST"/.claude/state/lanes/.rules/*-lean-mail.md)" 'mail rule' 'a Gmail prompt gets the mail part'
assert_not_contains "$LAST_COMMAND" 'disableClaudeAiConnectors' 'a prompt that mentions Gmail keeps the connectors'
assert_contains "$LAST_OUTPUT" 'connectors on' 'start line reports connectors on'
run_lane triage-mail "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_COMMAND" 'disableClaudeAiConnectors' 'a -mail name keeps the connectors'
run_lane --connectors lean-flag "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_COMMAND" 'disableClaudeAiConnectors' '--connectors keeps the connectors'
run_lane --no-connectors lean-no-connectors-mail "$REPO" sonnet "$PROMPT_MAIL"
assert_contains "$LAST_COMMAND" 'disableClaudeAiConnectors' '--no-connectors overrides the lane name and prompt'
assert_contains "$LAST_OUTPUT" 'connectors off' '--no-connectors reports connectors off'
conn_of() { awk -F'\t' -v n="$1" '$2==n{c=$11} END{print c}' "$INDEX"; }
[ "$(conn_of lean-opus)" = off ] || fail 'index records connectors off'
[ "$(conn_of lean-mail)" = on ] || fail 'index records connectors on'
checks=$((checks + 2))
ent_of() { awk -F'\t' -v n="$1" '$2==n{c=$13} END{print c}' "$INDEX"; }
[ "$(ent_of lean-opus)" = 'engines test fixture' ] || fail "an opus start writes its --allow-high-tier reason to column 13, got: $(ent_of lean-opus)"
[ "$(ent_of lean-mail)" = - ] || fail "a sonnet start writes - to column 13, got: $(ent_of lean-mail)"
[ "$(awk -F'\t' '$2=="lean-opus"{c=$12} END{print c}' "$INDEX")" = 100 ] || fail 'column 12 (recycle line) stays a number before the reason'
checks=$((checks + 3))

# --resume reuses the recorded choice; a row from before the column counts as on.
for pair in res-off:off res-on:on; do
  printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsession-x\t-\thigh\t%s\n' \
    "$(date +%F)" "${pair%%:*}" "$REPO" "$PROMPT" "$TMP/r.md" "${pair#*:}" >>"$INDEX"
done
run_lane --dry-run --resume res-off
assert_contains "$LAST_OUTPUT" 'disableClaudeAiConnectors' 'resume keeps connectors off for an off lane'
assert_contains "$LAST_OUTPUT" 'effort\ high' 'resume reuses the recorded effort'
run_lane --dry-run --resume res-on
assert_not_contains "$LAST_OUTPUT" 'disableClaudeAiConnectors' 'resume keeps connectors on for an on lane'
printf '%s\told-row\t%s\tsonnet\tsubscription\t%s\t%s\tsession-old\t-\thigh\n' "$(date +%F)" "$REPO" "$PROMPT" "$TMP/old-report.md" >>"$INDEX"
run_lane --dry-run --resume old-row
assert_not_contains "$LAST_OUTPUT" 'disableClaudeAiConnectors' 'a ten-column row resumes with connectors on'
run_lane --dry-run --connectors --resume res-off
assert_not_contains "$LAST_OUTPUT" 'disableClaudeAiConnectors' '--connectors turns them on at resume'

# Each lane has its own recycle line (--recycle-at, else the default for its kind of work) and its backstop follows it. Claude Code compacts
# at about 0.84 x autoCompactWindow, so the window is (line + 60K) / 0.84 rounded up to 10K and capped at 200000.
plain() { printf '%s' "$1" | tr -d '\\'; }
rk_of() { awk -F'\t' -v n="$1" '$2==n{c=$12} END{print c}' "$INDEX"; }
win_of() { printf '%s' "$LAST_COMMAND" | python3 -c '
import json, shlex, sys
w = shlex.split(sys.stdin.read())
print(json.loads(w[w.index("--settings") + 1])["autoCompactWindow"])'; }
run_lane rk-default "$REPO" sonnet "$PROMPT"
[ "$(rk_of rk-default)" = 100 ] || fail "a plain code lane records the 100K default, got: $(rk_of rk-default)"; checks=$((checks + 1))
[ "$(win_of)" = 200000 ] || fail 'a 100K line gets the 200000 window (the cap)'; checks=$((checks + 1))
run_lane --recycle-at 60 rk-sixty "$REPO" sonnet "$PROMPT"
[ "$(rk_of rk-sixty)" = 60 ] || fail "--recycle-at 60 is stored in the index row, got: $(rk_of rk-sixty)"; checks=$((checks + 1))
[ "$(win_of)" = 150000 ] || fail "a 60K line gets a 150000 backstop (60+60=120K / 0.84 = 143K, rounded up), got $(win_of)"; checks=$((checks + 1))
run_lane --recycle-at=80 rk-eighty "$REPO" sonnet "$PROMPT"
[ "$(rk_of rk-eighty)" = 80 ] && [ "$(win_of)" = 170000 ] || fail "--recycle-at=80: row 80, window 170000, got $(rk_of rk-eighty) / $(win_of)"; checks=$((checks + 1))
# Issue 34: the window a lane's process was started with is written beside the index, so a later recycle knows how high its line may go.
WINF="$HOME_TEST/.claude/state/lanes"
[ "$(cat "$WINF/.window-rk-sixty" 2>/dev/null)" = 150000 ] || fail "a start records the lane's window (150000), got: $(cat "$WINF/.window-rk-sixty" 2>&1)"; checks=$((checks + 1))
[ "$(cat "$WINF/.window-rk-default" 2>/dev/null)" = 200000 ] || fail "a default start records the 200000 window, got: $(cat "$WINF/.window-rk-default" 2>&1)"; checks=$((checks + 1))
run_lane --dry-run rk-dry-window "$REPO" sonnet "$PROMPT"
[ ! -e "$WINF/.window-rk-dry-window" ] || fail 'a dry run records no window'; checks=$((checks + 1))
LANE_WINDOW_CAP=160000 run_lane rk-capped "$REPO" sonnet "$PROMPT"
[ "$(win_of)" = 160000 ] || fail 'LANE_WINDOW_CAP caps the backstop below the line plus room'; checks=$((checks + 1))
OPS_PROMPT="$TMP/ops-prompt.md"; echo 'Check the Traefik routes and the Portainer stack for the deploy' >"$OPS_PROMPT"
run_lane rk-ops "$REPO" sonnet "$OPS_PROMPT"
[ "$(rk_of rk-ops)" = 110 ] || fail "an ops lane (primes at 57K) defaults to 110K, got: $(rk_of rk-ops)"; checks=$((checks + 1))
SITE_PROMPT="$TMP/site-prompt.md"; echo 'Fit the photos for data/sites/carbarns and write the SketchUp geometry' >"$SITE_PROMPT"
run_lane --allow-low-tier rk-site "$REPO" opus "$SITE_PROMPT"
[ "$(rk_of rk-site)" = 150 ] || fail "a site-model lane defaults to 150K (3D work refills fast), got: $(rk_of rk-site)"; checks=$((checks + 1))
[ "$(awk -F'\t' '$2=="rk-site"{c=$13} END{print c}' "$INDEX")" = 'site-model prompt (fable or opus only)' ] || fail 'a site-model start records why it may be on opus or fable'; checks=$((checks + 1))
for bad in 30 151 abc ''; do
  run_lane --recycle-at "$bad" rk-bad "$REPO" sonnet "$PROMPT"
  assert_exit 1 "$LAST_STATUS" "--recycle-at '$bad' is refused"
done
assert_contains "$LAST_OUTPUT" '40 to 150' 'the refusal names the range'
run_lane --recycle-at 90 --status
assert_exit 1 "$LAST_STATUS" '--recycle-at only applies to a start or a resume'
# --recycle-point and --resume: the stored value wins, a row without one falls back to the kind's default, --recycle-at overrides on resume.
printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsession-rk\t-\thigh\toff\t70\n' "$(date +%F)" rk-stored "$REPO" "$PROMPT" "$TMP/r.md" >>"$INDEX"
printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsession-rk2\t-\thigh\toff\n' "$(date +%F)" rk-old "$REPO" "$OPS_PROMPT" "$TMP/r.md" >>"$INDEX"
run_lane --recycle-point rk-stored
[ "$LAST_OUTPUT" = 70 ] || fail "--recycle-point reads the stored 70, got: $LAST_OUTPUT"; checks=$((checks + 1))
run_lane --recycle-point rk-old
[ "$LAST_OUTPUT" = 110 ] || fail "a row without the column falls back to its kind (ops: 110), got: $LAST_OUTPUT"; checks=$((checks + 1))
run_lane --recycle-point no-such-lane
[ "$LAST_OUTPUT" = 100 ] || fail "an unknown lane answers the plain default, got: $LAST_OUTPUT"; checks=$((checks + 1))
run_lane --dry-run --resume rk-stored
assert_contains "$(plain "$LAST_OUTPUT")" '"autoCompactWindow":160000' 'resume reuses the stored 70K line: backstop 160000'
run_lane --dry-run --recycle-at 100 --resume rk-stored
assert_contains "$(plain "$LAST_OUTPUT")" '"autoCompactWindow":200000' '--recycle-at overrides the stored line at resume'
# fill_ids rewrites the index; it must keep the twelfth column.
run_lane --status
[ "$(rk_of rk-stored)" = 70 ] || fail "--status (fill_ids) dropped the recycle line, got: $(rk_of rk-stored)"; checks=$((checks + 1))

# --status shows the connectors value, and still reads ten-column rows.
STATUS_CONN="$(TMUX_HAS_SESSION=1 TMUX_WINDOWS='lean-opus lean-mail old-row' HOME="$HOME_TEST" PATH="$BIN:$PATH" \
  TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --status 2>&1)"
assert_contains "$STATUS_CONN" 'connectors:off' 'status shows an off lane'
assert_contains "$STATUS_CONN" 'connectors:on' 'status shows an on lane and a ten-column row'
assert_contains "$STATUS_CONN" 'old-row' 'status lists the ten-column row'

# A dispatcher lane (name oc-*, or AFA_LANE_UNATTENDED=1) tells its Claude process nobody is at the window; a hub lane does not.
run_lane oc-own-1016-0000 "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'dispatcher-named lane starts'
assert_contains "$LAST_COMMAND" 'AFA_LANE=1 AFA_LANE_UNATTENDED=1 AFA_LANE_HAND=' 'oc- lane gets the lane mark and the unattended flag'
assert_contains "$LAST_COMMAND" "$(date +%F)-oc-own-1016-0000" 'oc- lane is told its own folder'
assert_contains "$LAST_COMMAND" 'claude --model sonnet' 'oc- lane still runs Claude'
AFA_LANE_UNATTENDED=1 run_lane env-flagged-lane "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_COMMAND" 'AFA_LANE_UNATTENDED=1 AFA_LANE_HAND=' 'the env flag alone also marks a lane unattended'
run_lane hub-lane "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_COMMAND" 'AFA_LANE_UNATTENDED' 'a hub lane is not marked unattended'
assert_contains "$LAST_COMMAND" 'AFA_LANE=1 ' 'every Claude lane is marked a lane, so the guard denies fixable holds instead of asking'
# Public image pulls: Docker's own config names a Windows credential helper, and every pull (public images too) calls it over the WSL link, which
# timed out on 17 Oct 2026 and failed a lane (issue 46). Each lane gets an empty Docker config so public pulls skip the helper; AFA_LANE_DOCKER_CONFIG=host opts back in.
run_lane docker-env-lane "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_COMMAND" 'DOCKER_CONFIG=' 'a Claude lane gets its own Docker config'
assert_contains "$LAST_COMMAND" 'docker-empty' 'the lane Docker config is the empty folder'
[ -d "$HOME_TEST/.cache/afa/docker-empty" ] || fail 'the empty Docker config folder is made'
[ -z "$(ls -A "$HOME_TEST/.cache/afa/docker-empty")" ] || fail 'the empty Docker config folder stays empty'
checks=$((checks + 1))
run_lane --allow-client --engine copilot docker-env-copilot "$REPO" fable "$PROMPT"
assert_contains "$LAST_COMMAND" 'DOCKER_CONFIG=' 'a Copilot lane gets the empty Docker config too'
run_lane --allow-client --engine codex docker-env-codex "$REPO" opus "$PROMPT"
assert_contains "$LAST_COMMAND" 'DOCKER_CONFIG=' 'a Codex lane gets the empty Docker config too'
AFA_LANE_DOCKER_CONFIG=host run_lane docker-host-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'the opted-out Claude lane starts'
assert_not_contains "$LAST_COMMAND" 'DOCKER_CONFIG=' 'AFA_LANE_DOCKER_CONFIG=host leaves the real Docker config (a private registry)'
AFA_LANE_DOCKER_CONFIG=host run_lane --allow-client --engine copilot docker-host-copilot "$REPO" fable "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'the opted-out Copilot lane starts'
assert_not_contains "$LAST_COMMAND" 'DOCKER_CONFIG=' 'the opt-out holds for a Copilot lane too'
# An unattended lane may make one roadmap post, and its settings carry a narrow rule for exactly that; a hub lane's do not.
# bash printf %q escapes the characters of the JSON, so the settings are compared after the escapes are dropped.
plain() { printf '%s' "$1" | tr -d '\\'; }
run_lane oc-rules-1016-0001 "$REPO" sonnet "$PROMPT"
RULES="$(plain "$LAST_COMMAND")"
assert_contains "$RULES" '"permissions":{"allow":[' 'an oc- lane carries an allow list'
assert_contains "$RULES" 'Bash(python3 ~/.claude/scripts/session_prime_facts.py --post:*)' 'the tilde form of the roadmap post is allowed'
assert_contains "$RULES" "Bash(python3 $HOME_TEST/.claude/scripts/session_prime_facts.py --post:*)" 'the absolute form of the roadmap post is allowed'
assert_contains "$RULES" 'Bash(python3 $HOME/.claude/scripts/session_prime_facts.py --post:*)' 'the $HOME form of the roadmap post is allowed'
assert_not_contains "$RULES" 'Bash(python3:*)' 'no broad python3 rule is added'
printf '%s' "$LAST_COMMAND" | python3 -c '
import json, re, shlex, sys
words = shlex.split(sys.stdin.read())
s = json.loads(words[words.index("--settings") + 1])
allow = s["permissions"]["allow"]
assert len(allow) == 3 and all(a.startswith("Bash(python3 ") and a.endswith("session_prime_facts.py --post:*)") for a in allow), allow
assert s["autoCompactWindow"] == 200000
' || fail 'the unattended settings are valid JSON with exactly the three roadmap rules'
checks=$((checks + 1))
AFA_LANE_UNATTENDED=1 run_lane env-rules "$REPO" sonnet "$PROMPT"
assert_contains "$(plain "$LAST_COMMAND")" 'session_prime_facts.py --post:*' 'the env flag alone also adds the rule'
run_lane hub-rules "$REPO" sonnet "$PROMPT"
assert_not_contains "$(plain "$LAST_COMMAND")" 'session_prime_facts' 'a hub lane gets no roadmap rule'
assert_not_contains "$(plain "$LAST_COMMAND")" '"permissions"' 'a hub lane gets no permissions block'
printf '%s' "$LAST_COMMAND" | python3 -c '
import json, shlex, sys
words = shlex.split(sys.stdin.read())
json.loads(words[words.index("--settings") + 1])
' || fail 'the hub lane settings are still valid JSON'
checks=$((checks + 1))
printf '%s\toc-resume-check\t%s\tsonnet\tsubscription\t%s\t%s\tsession-9\t-\n' "$(date +%F)" "$REPO" "$PROMPT" "$TMP/oc-resume-report.md" >>"$INDEX"
run_lane --dry-run --resume oc-resume-check
assert_contains "$LAST_OUTPUT" 'AFA_LANE_UNATTENDED=1' 'a resumed dispatcher lane stays unattended'

# --ask <id>: after the window starts, the lane is claimed under its OpenClaw ask. A failed claim warns and keeps the lane.
cat >"$TMP/fake_dispatch.py" <<'STUB'
import os, sys
open(os.path.join(os.path.dirname(sys.argv[0]), "claim-log"), "a").write(" ".join(sys.argv[1:]) + "\n")
sys.exit(int(os.environ.get("FAKE_CLAIM_EXIT", "0")))
STUB
export AFA_OPENCLAW_DISPATCH="$TMP/fake_dispatch.py"
run_lane hub-lane-2 "$REPO" sonnet "$PROMPT"
[ ! -e "$TMP/claim-log" ] || fail 'a lane without --ask must not claim anything'
checks=$((checks + 1))
run_lane --ask oc-1a2b3c4d ask-lane "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a lane with --ask starts'
assert_contains "$(cat "$TMP/claim-log")" 'claim oc-1a2b3c4d ask-lane' '--ask claims the lane under its ask'
assert_contains "$LAST_COMMAND" 'claude --model sonnet' '--ask does not change the lane command'
run_lane --dry-run --ask oc-1a2b3c4d ask-dry "$REPO" sonnet "$PROMPT"
assert_contains "$LAST_OUTPUT" 'would run: openclaw_dispatch.py claim oc-1a2b3c4d ask-dry' 'a dry run says it would claim'
assert_not_contains "$(cat "$TMP/claim-log")" 'ask-dry' 'a dry run claims nothing'
FAKE_CLAIM_EXIT=1 run_lane --ask oc-1a2b3c4d ask-failed-claim "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a failed claim does not undo the lane'
assert_contains "$LAST_OUTPUT" 'WARNING: the lane is running but claiming ask oc-1a2b3c4d failed' 'a failed claim is loud'
run_lane --ask not-an-id ask-bad "$REPO" sonnet "$PROMPT"
assert_exit 1 "$LAST_STATUS" 'a malformed ask id is refused'
run_lane --ask oc-1a2b3c4d --status
assert_exit 1 "$LAST_STATUS" '--ask is refused outside a start'
unset AFA_OPENCLAW_DISPATCH

# Claude Code's grey prompt suggestion (SGR 2) is not typed text. Real panes look like the 19 Oct
# capture-pane -e of a lane's empty prompt: the arrow in grey, then a no-break space, then the text.
ESC=$'\033'; NBSP=$'\302\240'
printf '%s\n' 'something the lane said' "${ESC}[38;5;246m❯${NBSP}${ESC}[39m${ESC}[2mpush it${ESC}[22m" '  ⏵⏵ auto mode on' >"$TMP/pane-dim"
printf '%s\n' 'something the lane said' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mpush it" '  ⏵⏵ auto mode on' >"$TMP/pane-typed"
printf '%s\n' 'something the lane said' "${ESC}[38;5;246m❯${NBSP}${ESC}[39m" '  ⏵⏵ auto mode on' >"$TMP/pane-bare"
# A colour whose parameters contain a 2 (38;5;2 and 38;2;...) is not dim.
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39m${ESC}[38;5;2mtyped${ESC}[39m ${ESC}[38;2;2;2;2mtoo${ESC}[39m" >"$TMP/pane-colour2"
# tmux carries attributes across lines, so a dim set earlier holds until a reset.
printf '%s\n' "${ESC}[2mfooter" "❯${NBSP}push it" >"$TMP/pane-carry"

LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_contains "$LAST_OUTPUT" 'the input line emptied' 'dim "push it" in the input line counts as empty for --send'
assert_not_contains "$LAST_OUTPUT" 'DID NOT TAKE' 'a dim suggestion is not reported as text that did not take'
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-typed" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_contains "$LAST_OUTPUT" 'DID NOT TAKE' 'the same text in normal colour still counts as typed'
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-colour2" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_contains "$LAST_OUTPUT" 'DID NOT TAKE' 'a colour with a 2 in its parameters is not read as dim'
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-carry" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_contains "$LAST_OUTPUT" 'the input line emptied' 'dim carried over from an earlier line still applies'

# Only the bottom input box (between the last two rules, above the status bar) is the input line. A synthetic pane made like one a "wall" broadcast
# garbled: the history echo of a note already submitted ("❯ Hub: ...") sits high up, broadcast lines are mixed in below it, and the real box is empty.
RULE=$(printf '─%.0s' $(seq 1 60))
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '⏺ Done, answered above.' '' \
  'Broadcast message from operator@example-host (Mon Dec 14 10:00:00 2026):' 'example maintenance notice, line one' 'example maintenance notice, line two' '' \
  '✻ Worked for 4m 2s · done 10:00 AM' "$RULE" 'example maintenance notice, line three' "$RULE" '  ⏵⏵ auto mode on' >"$TMP/pane-echo-empty-box"
# The same pane with the box redrawn: its own arrow line is empty (this one the old reading also got right).
sed 's/^example maintenance notice, line three$/❯ /' "$TMP/pane-echo-empty-box" >"$TMP/pane-echo-redrawn-box"
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '⏺ Done, answered above.' '' '✻ Worked for 4m 2s · done 10:00 AM' \
  "$RULE" "${ESC}[38;5;246m❯${NBSP}${ESC}[39mnote still waiting in the box" "$RULE" '  ⏵⏵ auto mode on' >"$TMP/pane-echo-typed-box"
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '✻ Worked for 4m 2s · done 10:00 AM' \
  "$RULE" "${ESC}[38;5;246m❯${NBSP}${ESC}[39m${ESC}[2mpush it${ESC}[22m" "$RULE" '  ⏵⏵ auto mode on' >"$TMP/pane-echo-dim-box"
TMUX_PANE_FILE="$TMP/pane-echo-empty-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_exit 0 "$LAST_STATUS" '--unsent reads the garbled pane'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'a history echo above a garbled input box (no arrow of its own) is not unsent input'
TMUX_PANE_FILE="$TMP/pane-echo-redrawn-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'a history echo above a redrawn empty input box is not unsent input'
TMUX_PANE_FILE="$TMP/pane-echo-typed-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_contains "$LAST_OUTPUT" 'note still waiting in the box' 'text in the bottom input box is still unsent input'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'and the history echo above it is not mixed in'
TMUX_PANE_FILE="$TMP/pane-echo-dim-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'a dim suggestion in the bottom box with an echo above is empty'
assert_not_contains "$LAST_OUTPUT" 'push it' 'a dim suggestion in the bottom box is not typed text'
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-echo-empty-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'continue this work'
assert_contains "$LAST_OUTPUT" 'the input line emptied' '--send reads the same bottom box: the echo above it is not text that did not take'

# A garbled pane can keep only one rule (the other scrolled away or was overwritten by a broadcast). The echo far above it is still not the box;
# an arrow line right above that one rule is.
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '  example reply line one' '' '  example reply line two' '' '  example reply line three' '' \
  '  example reply line four' '' '  example reply line five' '' '✻ Worked for 4m 2s · done 10:00 AM' 'Weather: clear' \
  "$RULE" 'Broadcast message from operator@example-host (Mon Dec 14 10:00:00 2026):' 'example maintenance notice' >"$TMP/pane-one-rule-echo"
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '⏺ Done.' '✻ Worked for 4m 2s · done 10:00 AM' \
  "${ESC}[38;5;246m❯${NBSP}${ESC}[39mnote still waiting in the box" "$RULE" '  ⏵⏵ auto mode on' >"$TMP/pane-one-rule-box"
TMUX_PANE_FILE="$TMP/pane-one-rule-echo" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_exit 0 "$LAST_STATUS" '--unsent reads the one-rule garbled pane'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'with one rule left, a history echo far above it is not unsent input'
TMUX_PANE_FILE="$TMP/pane-one-rule-box" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_contains "$LAST_OUTPUT" 'note still waiting in the box' 'with one rule left, an arrow line right above it is still unsent input'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'and the echo above that is not mixed in'

# The one rule left can be the TOP of the box: the arrow line is then below it, and an echo just above the rule (inside the 8 lines) is still not the box.
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '  example reply line one' '' '✻ Worked for 2s · done 10:00 AM' 'Weather: clear' \
  "$RULE" '❯ ' 'example broadcast fragment' >"$TMP/pane-top-rule-empty"
printf '%s\n' "${ESC}[38;5;246m❯${NBSP}${ESC}[39mHub: example note that was already submitted" '  example reply line one' '' '✻ Worked for 2s · done 10:00 AM' 'Weather: clear' \
  "$RULE" "${ESC}[38;5;246m❯${NBSP}${ESC}[39mnote still waiting in the box" 'example broadcast fragment' >"$TMP/pane-top-rule-typed"
TMUX_PANE_FILE="$TMP/pane-top-rule-empty" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_exit 0 "$LAST_STATUS" '--unsent reads the top-rule garbled pane'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'with one rule left as the top of the box, the empty box below it wins over an echo above it'
TMUX_PANE_FILE="$TMP/pane-top-rule-typed" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --unsent default-lane
assert_contains "$LAST_OUTPUT" 'note still waiting in the box' 'with one rule left as the top of the box, text in the box below it is unsent input'
assert_not_contains "$LAST_OUTPUT" 'Hub:' 'and the echo above the rule is not mixed in'

# Delivered is the words in the lane's transcript: a user turn there holding the text sent makes --send exit 0.
SLUG="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$REPO")"; mkdir -p "$HOME_TEST/.claude/projects/$SLUG"
# --send adds " (hub, <date> <time> Eastern)" to what it types (issue 13), so the transcript holds the text with this minute's stamp and the next minute's.
HOOK="$(dirname "$SCRIPT")/../hooks/draft-time-guard.py"
STAMP_NOW="$(python3 -I "$HOOK" stamp)"; STAMP_NEXT="$(python3 -I "$HOOK" stamp --now "$(TZ=America/New_York date -d '+1 minute' '+%F %H:%M')")"
# emit_tx FORMAT TEXT: one transcript line per stamp (this minute, the next), FORMAT holding one %s for the text with the stamp added.
emit_tx() { local st; for st in "$STAMP_NOW" "$STAMP_NEXT"; do printf "$1\n" "$2 (hub, $st Eastern)"; done; }
{ printf '%s\n' '{"type":"user","message":{"role":"user","content":"Jonathan says (from his OpenClaw chat): it does show the  porch columns"}}'
  printf '{"type":"user","message":{"role":"user","content":"Jonathan says (from his OpenClaw chat): it does show the  porch columns (hub, %s Eastern)"}}\n' "$STAMP_NOW"
  printf '{"type":"user","message":{"role":"user","content":"Jonathan says (from his OpenClaw chat): it does show the  porch columns (hub, %s Eastern)"}}\n' "$STAMP_NEXT"; } >"$HOME_TEST/.claude/projects/$SLUG/live.jsonl"
# Delivered is looked for only in the lane's OWN transcript: point the lane's last index row at it.
awk -F'\t' -v OFS='\t' '{r[NR]=$0; if ($2=="default-lane") last=NR} END{for (i=1;i<=NR;i++) { if (i==last) { split(r[i], f, "\t"); f[8]="live"; line=f[1]; for (j=2;j<=9;j++) line=line OFS f[j]; print line } else print r[i] }}' "$INDEX" >"$TMP/index.new" && mv "$TMP/index.new" "$INDEX"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'Jonathan says (from his OpenClaw chat): it does show the porch columns'
assert_exit 0 "$LAST_STATUS" '--send exits 0 once the words are in the transcript'
assert_contains "$LAST_OUTPUT" 'confirmed in its transcript' '--send says it found the words in the transcript'
rm -f "$HOME_TEST/.claude/projects/$SLUG/live.jsonl"

# The transcript decides: a screen the checks cannot read (text still looks typed, no spinner) does not turn a delivered message into a
# failure (28 Oct 2026: two recycles reported FAILED on the tower with the re-prime message already in the lane's transcript).
emit_tx '{"type":"user","message":{"role":"user","content":"%s"}}' 'Hub: the screen is unreadable but this landed' >"$HOME_TEST/.claude/projects/$SLUG/live.jsonl"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-typed" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane 'Hub: the screen is unreadable but this landed'
assert_exit 0 "$LAST_STATUS" '--send exits 0 when the transcript holds the words even though the screen looks unchanged'
assert_contains "$LAST_OUTPUT" 'confirmed in its transcript (the screen check could not tell)' 'the wording says the screen could not tell'
rm -f "$HOME_TEST/.claude/projects/$SLUG/live.jsonl"

# A message typed while the lane is mid-turn is not a "user" turn in its transcript until the turn ends: Claude Code logs it at once as a
# queue-operation "enqueue", then an attachment "queued_command" (seen in real lane transcripts, 21 Oct). --send used to print
# NOT IN ITS TRANSCRIPT for every message that landed on a working lane.
MID='Hub: one correction to your prompt, write the report to the lane folder'
emit_tx '{"type":"queue-operation","operation":"enqueue","content":"%s"}' 'Hub:  one correction to your prompt, write the report to the lane folder' >"$HOME_TEST/.claude/projects/$SLUG/live.jsonl"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane "$MID"
assert_exit 0 "$LAST_STATUS" '--send exits 0 for a message queued on a working lane (enqueue record)'
assert_contains "$LAST_OUTPUT" 'confirmed in its transcript' 'a queued message counts as delivered'
emit_tx '{"type":"attachment","attachment":{"type":"queued_command","prompt":"%s"}}' "$MID" >"$HOME_TEST/.claude/projects/$SLUG/live.jsonl"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane "$MID"
assert_exit 0 "$LAST_STATUS" '--send exits 0 once the queued message reaches the lane (queued_command record)'
# Only an enqueue holds the words as input: a dequeue record with the same content is not delivery.
emit_tx '{"type":"queue-operation","operation":"dequeue","content":"%s"}' "$MID" >"$HOME_TEST/.claude/projects/$SLUG/live.jsonl"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane run_lane --send default-lane "$MID"
assert_exit 1 "$LAST_STATUS" '--send still fails when no record holds the words as input'
assert_contains "$LAST_OUTPUT" 'NOT IN ITS TRANSCRIPT' 'the real failure is still reported'
rm -f "$HOME_TEST/.claude/projects/$SLUG/live.jsonl"

# After /clear or a resume the lane writes a new transcript while the index row still names the old id: --send checks the recent ones too.
printf '%s\tstale-id-lane\t%s\tsonnet\tsubscription\t%s\t%s\told-sess\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$PROMPT" "$TMP/stale-id.md" >>"$HOME_TEST/.claude/state/lanes/index.tsv"
printf '%s\n' '{"type":"user","message":{"role":"user","content":"You are a lane"}}' >"$HOME_TEST/.claude/projects/$SLUG/old-sess.jsonl"
emit_tx '{"type":"user","message":{"role":"user","content":"%s"}}' 'Hub: after the clear, carry on' >"$HOME_TEST/.claude/projects/$SLUG/new-sess.jsonl"
# The session hook records the lane's live session (new-sess); follow_session turns the row's old id into it.
mkdir -p "$HOME_TEST/.claude/state/lanes/sessions"; printf 'new-sess\t%s\t-\n' "$(date +%s)" >"$HOME_TEST/.claude/state/lanes/sessions/stale-id-lane"
LANE_SEND_CONFIRM_SECS=1 TMUX_PANE_FILE="$TMP/pane-dim" TMUX_HAS_SESSION=1 TMUX_WINDOWS=stale-id-lane run_lane --send stale-id-lane 'Hub: after the clear, carry on'
assert_exit 0 "$LAST_STATUS" '--send finds the words in the lane new transcript when the index id is the old one'
rm -f "$HOME_TEST/.claude/projects/$SLUG/old-sess.jsonl" "$HOME_TEST/.claude/projects/$SLUG/new-sess.jsonl"

status_with_pane() {
  TMUX_PANE_FILE="$1" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane HOME="$HOME_TEST" PATH="$BIN:$PATH" \
    TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --status 2>&1
}
STATUS_DIM="$(status_with_pane "$TMP/pane-dim")"
assert_contains "$STATUS_DIM" 'suggestion: "push it"' '--status shows the dim suggestion on the idle lane row'
assert_contains "$STATUS_DIM" 'something the lane said' '--status still shows the lane last line'
assert_not_contains "$(status_with_pane "$TMP/pane-typed")" 'suggestion:' '--status does not call normal-colour text a suggestion'
assert_not_contains "$(status_with_pane "$TMP/pane-bare")" 'suggestion:' '--status shows no suggestion for an empty prompt'
# Issue 75 step 2: an idle lane whose input box still holds typed text is flagged, so the hub sees a note that was never submitted.
assert_contains "$(status_with_pane "$TMP/pane-typed")" 'UNSENT INPUT: "push it"' '--status flags an idle lane whose input line holds typed text'
assert_not_contains "$STATUS_DIM" 'UNSENT INPUT' '--status does not flag a dim suggestion as unsent input'
assert_not_contains "$(status_with_pane "$TMP/pane-bare")" 'UNSENT INPUT' '--status does not flag an empty input line'
# Issue 75 step 3: lane.sh --unsent <name> prints the typed text on the input line (lane_watch.sh reads it), nothing for a dim suggestion or an empty box.
unsent_with_pane() { TMUX_PANE_FILE="$1" TMUX_HAS_SESSION=1 TMUX_WINDOWS=default-lane HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --unsent default-lane 2>&1; }
assert_contains "$(unsent_with_pane "$TMP/pane-typed")" 'push it' '--unsent prints the typed text on the input line'
assert_not_contains "$(unsent_with_pane "$TMP/pane-dim")" 'push it' '--unsent prints nothing for a dim suggestion'
[ -z "$(unsent_with_pane "$TMP/pane-bare")" ] && checks=$((checks + 1)) || fail '--unsent prints nothing for an empty input line'

# A hand-off newer than the report (or with no report) shows its Done and Next first lines under the lane's row; an older one does not.
HD="$TMP/hand-lane-dir"; mkdir -p "$HD"
printf '%s\thand-lane\t%s\tsonnet\tsubscription\t%s\t%s\t-\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$PROMPT" "$HD/report.md" >>"$HOME_TEST/.claude/state/lanes/index.tsv"
hand_status() { TMUX_PANE_FILE="$TMP/pane-bare" TMUX_HAS_SESSION=1 TMUX_WINDOWS=hand-lane HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --status 2>&1; }
printf '# handoff\n## Done\nmerged the widget fix\n## Next\nrun the suite then open the PR\n' >"$HD/handoff.md"
assert_contains "$(hand_status)" 'hand-off (newer than report): Done: merged the widget fix | Next: run the suite then open the PR' '--status shows Done and Next when the lane has a hand-off and no report'
echo "report text" >"$HD/report.md"; touch -d '-1 hour' "$HD/handoff.md"
assert_not_contains "$(hand_status)" 'hand-off (newer' '--status hides an older hand-off behind the newer report'
touch "$HD/handoff.md"
assert_contains "$(hand_status)" 'hand-off (newer than report): Done: merged the widget fix' '--status shows a hand-off written after the report'

# 19 Oct: "report:yes idle" got sample-trace closed while it was mid-work. A report is the last word only when it is newer than
# every input the lane got and no background job is running; otherwise --status says report:stale.
# Times relative to now: lane_report_state.py calls a job lost after LOST_JOB_HOURS (12), so fixed 19 Oct stamps went red on 20 Oct.
T_REP="$(date -u -d '-2 hours' '+%F %T UTC')"
T_OLD="$(date -u -d '-4 hours' +%FT%T.000Z)"
T_NEW="$(date -u -d '-100 minutes' +%FT%T.000Z)"
T_BG="$(date -u -d '-75 minutes' +%FT%T.000Z)"
stale_row() {  # <name> <transcript-json-lines>...: a lane whose report.md is two hours old, with this transcript
  local n="$1"; shift
  local dir="$TMP/stale-$n" slug rep
  mkdir -p "$dir"; slug="$(sed 's/[^A-Za-z0-9]/-/g' <<<"$dir")"
  mkdir -p "$HOME_TEST/.claude/projects/$slug"; printf '%s\n' "$@" >"$HOME_TEST/.claude/projects/$slug/sess-$n.jsonl"
  rep="$TMP/stale-$n.md"; echo done >"$rep"; touch -d "$T_REP" "$rep"
  printf '%s\t%s\t%s\tsonnet\tsubscription\t%s\t%s\tsess-%s\t-\thigh\toff\n' "$(date +%F)" "$n" "$dir" "$PROMPT" "$rep" "$n" >>"$INDEX"
}
U_OLD='{"type":"user","timestamp":"'"$T_OLD"'","message":{"role":"user","content":"You are a lane"}}'
U_NEW='{"type":"user","timestamp":"'"$T_NEW"'","message":{"role":"user","content":"Jonathan says the blue lines do not match"}}'
BG='{"type":"assistant","timestamp":"'"$T_BG"'","message":{"role":"assistant","content":[{"type":"tool_use","id":"tb1","name":"Bash","input":{"command":"run tests","run_in_background":true}}]}}'
stale_row calm "$U_OLD"
stale_row told "$U_OLD" "$U_NEW"
stale_row busy "$U_OLD" "$BG"
STATUS_STALE="$(TMUX_PANE_FILE="$TMP/pane-bare" TMUX_HAS_SESSION=1 TMUX_WINDOWS='calm told busy' HOME="$HOME_TEST" PATH="$BIN:$PATH" \
  TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --status 2>&1)"
assert_contains "$STATUS_STALE" 'calm' 'status lists the calm lane'
case "$(grep '^calm ' <<<"$STATUS_STALE")" in *report:yes*) checks=$((checks + 1)) ;; *) fail 'a report newer than all input, with no job, is report:yes' ;; esac
case "$(grep '^told ' <<<"$STATUS_STALE")" in *report:stale*) checks=$((checks + 1)) ;; *) fail 'input after the report makes it report:stale' ;; esac
case "$(grep '^busy ' <<<"$STATUS_STALE")" in *report:stale*) checks=$((checks + 1)) ;; *) fail 'a background job still running makes it report:stale' ;; esac
assert_contains "$STATUS_STALE" 'report stale: the lane got input after report.md was written' 'status says why: input'
assert_contains "$STATUS_STALE" 'report stale: a background job it started has not finished' 'status says why: job'

# 3D work tier: a prompt naming data/sites/ or site-model runs on fable or opus only (his rule, 19 Oct).
SITE_PROMPT="$TMP/site-prompt.md"
printf '%s\n' 'Fit the walls in data/sites/sample-01 against the overlay gate.' >"$SITE_PROMPT"
SKILL_PROMPT="$TMP/skill-prompt.md"
printf '%s\n' 'Read the site-model skill, then rebuild the porch.' >"$SKILL_PROMPT"
for low in sonnet haiku claude-sonnet-5-5 default none; do
  run_lane --dry-run "tier-$low" "$REPO" "$low" "$SITE_PROMPT"
  assert_exit 1 "$LAST_STATUS" "$low is refused on a data/sites/ prompt"
  assert_contains "$LAST_OUTPUT" "refusing model $low" "the refusal names the model ($low)"
  assert_contains "$LAST_OUTPUT" 'fable or opus' "the refusal names the two allowed models ($low)"
  assert_contains "$LAST_OUTPUT" 'lane-rules.md' "the refusal names the rule ($low)"
  assert_not_contains "$LAST_OUTPUT" 'mkdir -p' "a refused lane makes no hand-off folder ($low)"
done
run_lane --dry-run tier-skill "$REPO" sonnet "$SKILL_PROMPT"
assert_exit 1 "$LAST_STATUS" 'sonnet is refused on a prompt naming the site-model skill'
run_lane --dry-run tier-empty "$REPO" '' "$SITE_PROMPT"
assert_exit 1 "$LAST_STATUS" 'an empty model is refused on a site prompt'
assert_contains "$LAST_OUTPUT" 'refusing model (none)' 'the refusal says no model was named'
for ok in opus fable claude-opus-5-5 claude-fable-5-1 Opus; do
  run_lane --dry-run "tier-$ok" "$REPO" "$ok" "$SITE_PROMPT"
  assert_exit 0 "$LAST_STATUS" "$ok is allowed on a site prompt"
  assert_contains "$LAST_OUTPUT" "claude\\ --model\\ $ok" "$ok lane gets its model"
  assert_contains "$LAST_OUTPUT" 'effort\ high' "$ok lane runs at effort high"
done
run_lane --dry-run --allow-low-tier tier-override "$REPO" sonnet "$SITE_PROMPT"
assert_exit 0 "$LAST_STATUS" '--allow-low-tier lets sonnet start on a site prompt'
assert_contains "$LAST_OUTPUT" 'claude\ --model\ sonnet' '--allow-low-tier keeps the model asked for'
run_lane --dry-run tier-plain "$REPO" haiku "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a prompt without data/sites/ or site-model is unaffected (haiku)'
run_lane --dry-run --console tier-console "$REPO" sonnet "$SITE_PROMPT"
assert_exit 1 "$LAST_STATUS" '--console is held to the tier too'
run_lane --dry-run --console --headless tier-headless "$REPO" haiku "$SITE_PROMPT"
assert_exit 1 "$LAST_STATUS" '--headless is held to the tier too'
run_lane --dry-run --engine codex tier-codex "$REPO" sonnet "$SITE_PROMPT"
assert_not_contains "$LAST_OUTPUT" 'refusing model' 'the tier applies to Claude lanes only'
assert_contains "$HELP_OUTPUT" '--allow-low-tier' 'help documents the tier override'
# --resume checks the recorded model against the recorded prompt.
printf '%s\ttier-res-low\t%s\tsonnet\tsubscription\t%s\t%s\tsess-tier-1\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$SITE_PROMPT" "$TMP/tier-r1.md" >>"$INDEX"
printf '%s\ttier-res-fable\t%s\tfable\tsubscription\t%s\t%s\tsess-tier-2\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$SITE_PROMPT" "$TMP/tier-r2.md" >>"$INDEX"
printf '%s\ttier-res-plain\t%s\tsonnet\tsubscription\t%s\t%s\tsess-tier-3\t-\thigh\toff\n' "$(date +%F)" "$REPO" "$PROMPT" "$TMP/tier-r3.md" >>"$INDEX"
run_lane --dry-run --resume tier-res-low
assert_exit 1 "$LAST_STATUS" 'resuming a sonnet site lane is refused'
assert_contains "$LAST_OUTPUT" 'refusing model sonnet' 'the resume refusal names the model'
# A window that is not in the index finds its report in the exact dated folder, not in any folder whose name merely ends with the window name:
# "mail" must not show the report of "other-mail", even when that one is newer.
LD="$HOME_TEST/.claude/state/lanes"; mkdir -p "$LD/2026-01-01-mail" "$LD/2026-01-02-other-mail"
echo "mail report" >"$LD/2026-01-01-mail/report.md"; : >"$LD/2026-01-02-other-mail/report.md"; touch -d '-1 hour' "$LD/2026-01-01-mail/report.md"
unlisted_status() { TMUX_PANE_FILE="$TMP/pane-bare" TMUX_HAS_SESSION=1 TMUX_WINDOWS=mail HOME="$HOME_TEST" PATH="$BIN:$PATH" TMUX_CALLS="$TMP/status-calls" TMUX_SENT="$TMP/status-sent" bash "$SCRIPT" --status 2>&1; }
UNLISTED="$(unlisted_status)"
assert_contains "$UNLISTED" '(not in index)' 'the unlisted window is reported as not in the index'
assert_contains "$(printf '%s\n' "$UNLISTED" | awk '$1 == "mail"')" 'report:yes' 'an unlisted window shows its own dated folder report, not the newer one of other-mail'
rm -rf "$LD/2026-01-01-mail" "$LD/2026-01-02-other-mail"

run_lane --dry-run --allow-low-tier --resume tier-res-low
assert_exit 0 "$LAST_STATUS" '--allow-low-tier lets a sonnet site lane resume'
run_lane --dry-run --resume tier-res-fable
assert_exit 0 "$LAST_STATUS" 'a fable site lane resumes'
run_lane --dry-run --resume tier-res-plain
assert_exit 0 "$LAST_STATUS" 'a sonnet lane without site words resumes'

# A start line over the limit (an agy lane with 138 --add-dir folders made a 21 KB tmux line and tmux said "command too long") goes in a file the
# window's shell sources; the line tmux gets stays short and the file holds every word of the real command.
MANY_ARGS=(); for i in $(seq 1 150); do mkdir -p "$TMP/many-roots/root-$i-with-a-fairly-long-folder-name-to-pad-the-path-out"; MANY_ARGS+=(--add-dir "$TMP/many-roots/root-$i-with-a-fairly-long-folder-name-to-pad-the-path-out"); done
run_lane --engine agy --allow-client "${MANY_ARGS[@]}" agy-many-roots "$REPO" sonnet "$PROMPT"
[ "$LAST_STATUS" = 0 ] || printf '%s\n' "${LAST_OUTPUT:0:600}" >&2
assert_exit 0 "$LAST_STATUS" 'an agy lane with 150 extra folders starts'
MANY_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-agy-many-roots"
MANY_START="$(dirname "$MANY_HAND")/.start-$(basename "$MANY_HAND").sh"
[ "${#LAST_COMMAND}" -lt 8000 ] && checks=$((checks + 1)) || fail "the tmux line is ${#LAST_COMMAND} characters; it must stay under 8000"
assert_contains "$LAST_COMMAND" "source $(printf %q "$MANY_START")" 'a long start line is sourced from a file'
assert_not_contains "$LAST_COMMAND" 'root-77-with-a-fairly-long' 'no extra folder is named on the tmux line'
[ -f "$MANY_START" ] || fail 'the start file is written'
MANY_BODY="$(cat "$MANY_START")"
assert_contains "$MANY_BODY" 'agy -p ' 'the start file holds the agy command'
assert_contains "$MANY_BODY" "--add-dir $(printf %q "$TMP/many-roots/root-1-with-a-fairly-long-folder-name-to-pad-the-path-out")" 'the start file holds the first extra folder'
assert_contains "$MANY_BODY" "--add-dir $(printf %q "$TMP/many-roots/root-150-with-a-fairly-long-folder-name-to-pad-the-path-out")" 'the start file holds the last extra folder'
[ "$(stat -c %a "$MANY_START")" = 600 ] && checks=$((checks + 1)) || fail 'the start file is private to its owner'
# A dry run prints the whole line and writes no file; a short line never uses a file.
run_lane --dry-run --engine agy --allow-client "${MANY_ARGS[@]}" agy-many-dry "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'a dry run with 150 extra folders works'
assert_contains "$LAST_OUTPUT" 'root-77-with-a-fairly-long' 'a dry run prints the whole line'
MANY_DRY_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-agy-many-dry"
[ ! -e "$(dirname "$MANY_DRY_HAND")/.start-$(basename "$MANY_DRY_HAND").sh" ] && checks=$((checks + 1)) || fail 'a dry run writes no start file'
run_lane --engine agy agy-short-line "$REPO" sonnet "$PROMPT"
assert_not_contains "$LAST_COMMAND" 'source ' 'a short start line is sent as it is'
# The sourced file really runs: this prompt holds single quotes, a dollar sign, a "$(touch injected)", double quotes, backticks and a newline between
# two lines. Sourcing the written file must hand the stub agy that text unchanged and must not run any of it.
SRC_PROMPT="$TMP/src-prompt.md"
printf '%s\n' "Don't trust 'this' or \$HOME safely." '$(touch injected); "quoted"; `backticks`' >"$SRC_PROMPT"
: >"$TMP/agy-calls"; rm -f "$REPO/injected"
run_lane --engine agy --allow-client "${MANY_ARGS[@]}" agy-many-run "$REPO" sonnet "$SRC_PROMPT"
assert_exit 0 "$LAST_STATUS" 'an agy lane with 150 extra folders starts again, to run the sourced file'
assert_contains "$LAST_COMMAND" 'source ' 'the second long start is also sourced from a file'
SRC_CALLS="$(cat "$TMP/agy-calls")"
assert_contains "$SRC_CALLS" "$(printf '%s\n%s' "Don't trust 'this' or \$HOME safely." '$(touch injected); "quoted"; `backticks`')" 'the sourced file hands agy the prompt unchanged, newline, dollar sign, quotes and backticks included'
assert_contains "$SRC_CALLS" "--add-dir $TMP/many-roots/root-150-with-a-fairly-long-folder-name-to-pad-the-path-out" 'the sourced file hands agy the last extra folder'
[ ! -e "$REPO/injected" ] && checks=$((checks + 1)) || fail 'sourcing the start file ran text from the prompt'
# tmux's limit is in bytes. Folder names in another script have more bytes than characters, so a line can be under the limit in characters and over it
# in bytes. LANE_CMD_MAX is set to the line's own character count: the file is used only if the line is counted in bytes.
for i in 1 2 3 4 5 6 7 8; do mkdir -p "$TMP/utf-roots/$i-ééééééééééééééééééééééééééééééééééééééé"; done
UTF_ARGS=(); for i in 1 2 3 4 5 6 7 8; do UTF_ARGS+=(--add-dir "$TMP/utf-roots/$i-ééééééééééééééééééééééééééééééééééééééé"); done
export LC_ALL=C.UTF-8
LANE_CMD_MAX=1000000 run_lane --engine agy --allow-client "${UTF_ARGS[@]}" agy-utf-a "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'an agy lane with non-ASCII folder names starts'
UTF_CHARS="${#LAST_COMMAND}"; UTF_BYTES="$(printf %s "$LAST_COMMAND" | wc -c)"
[ "$UTF_BYTES" -gt "$((UTF_CHARS + 100))" ] && checks=$((checks + 1)) || fail "the non-ASCII line should have far more bytes than characters ($UTF_BYTES bytes, $UTF_CHARS characters)"
assert_not_contains "$LAST_COMMAND" 'source ' 'a line under the limit is sent as it is'
LANE_CMD_MAX="$UTF_CHARS" run_lane --engine agy --allow-client "${UTF_ARGS[@]}" agy-utf-b "$REPO" sonnet "$PROMPT"
assert_exit 0 "$LAST_STATUS" 'the same lane starts with the limit at its character count'
assert_contains "$LAST_COMMAND" 'source ' 'a line under the limit in characters but over it in bytes is sourced from a file'
unset LC_ALL
SHORT_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-agy-short-line"
[ ! -e "$(dirname "$SHORT_HAND")/.start-$(basename "$SHORT_HAND").sh" ] && checks=$((checks + 1)) || fail 'a short line writes no start file'

# 17 Dec 2026: `lane.sh --engine agy` opened a window with a bare shell and "command too long". The stub tmux above now refuses a line over 16000 bytes like
# the real one. A prompt of 60 KB (far over tmux's limit) goes by file in every engine's start: the line stays short and the engine program gets all of it.
LONG_PROMPT="$TMP/long-prompt.md"
{ printf 'LONG-PROMPT-BEGIN\n'; for i in $(seq 1 600); do printf 'Line %s of a long prompt that must reach the engine whole, none of it on the tmux line.\n' "$i"; done; printf 'LONG-PROMPT-END\n'; } >"$LONG_PROMPT"
[ "$(wc -c <"$LONG_PROMPT")" -gt 40000 ] && checks=$((checks + 1)) || fail 'the long prompt should be over 40 KB'
: >"$TMP/agy-calls"; : >"$TMP/codex-calls"; : >"$TMP/copilot-calls"
for eng in agy codex copilot opencode; do
  run_lane --engine "$eng" --allow-client "long-prompt-$eng" "$REPO" sonnet "$LONG_PROMPT"
  [ "$LAST_STATUS" = 0 ] || printf '%s\n' "${LAST_OUTPUT:0:600}" >&2
  assert_exit 0 "$LAST_STATUS" "a $eng lane with a 60 KB prompt starts, tmux does not refuse its line"
  [ "$(printf %s "$LAST_COMMAND" | wc -c)" -lt 8000 ] && checks=$((checks + 1)) || fail "the $eng tmux line is $(printf %s "$LAST_COMMAND" | wc -c) bytes; it must stay under 8000"
  assert_not_contains "$LAST_COMMAND" 'LONG-PROMPT-BEGIN' "the $eng tmux line holds none of the prompt"
done
LONG_AGY="$(cat "$TMP/agy-calls")"
assert_contains "$LONG_AGY" 'LONG-PROMPT-BEGIN' 'the agy program got the start of the long prompt'
assert_contains "$LONG_AGY" 'Line 300 of a long prompt' 'the agy program got the middle of the long prompt'
assert_contains "$LONG_AGY" 'LONG-PROMPT-END' 'the agy program got the end of the long prompt'
assert_contains "$(cat "$TMP/codex-calls")" 'LONG-PROMPT-END' 'the codex program got the end of the long prompt'
assert_contains "$(cat "$TMP/copilot-calls")" 'LONG-PROMPT-END' 'the copilot program got the end of the long prompt'
# A resume types its line through the same door: a lane that was started with many extra folders resumes without "command too long".
RES_DIRS=""; for i in $(seq 1 150); do RES_DIRS="${RES_DIRS:+$RES_DIRS:}$TMP/many-roots/root-$i-with-a-fairly-long-folder-name-to-pad-the-path-out"; done
RES_HAND="$HOME_TEST/.claude/state/lanes/$(date +%F)-resume-many-roots"; mkdir -p "$RES_HAND"
printf '%s\tresume-many-roots\t%s\tsonnet\tsubscription\t%s\t%s\tsess-many-1\t-\thigh\toff\t-\t-\t-\t%s\n' "$(date +%F)" "$REPO" "$PROMPT" "$RES_HAND/report.md" "$RES_DIRS" >>"$INDEX"
mkdir -p "$TMP/resbin"; printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >>"%s/claude-calls"\n' "$TMP" >"$TMP/resbin/claude"; chmod +x "$TMP/resbin/claude"
PATH="$TMP/resbin:$PATH" run_lane --resume resume-many-roots
[ "$LAST_STATUS" = 0 ] || printf '%s\n' "${LAST_OUTPUT:0:600}" >&2
assert_exit 0 "$LAST_STATUS" 'a resumed lane with 150 extra folders is typed without "command too long"'
RES_START="$(dirname "$RES_HAND")/.start-$(basename "$RES_HAND").sh"
assert_contains "$LAST_COMMAND" "source $(printf %q "$RES_START")" 'a long resume line is sourced from a file'
assert_contains "$(cat "$RES_START")" 'claude --resume sess-many-1' 'the resume file holds the real resume command'
assert_contains "$(cat "$RES_START")" "root-150-with-a-fairly-long-folder-name-to-pad-the-path-out" 'the resume file holds the last extra folder'
assert_contains "$(cat "$TMP/claude-calls")" '--resume sess-many-1' 'the window ran the resume command from the file'
assert_contains "$(cat "$TMP/claude-calls")" "root-150-with-a-fairly-long-folder-name-to-pad-the-path-out" 'the program got the last extra folder'

printf 'ok - %s checks passed\n' "$checks"

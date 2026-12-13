#!/usr/bin/env bash
# lane.sh warns when a lane of more than one item goes to opencode on google/gemini-3-flash-preview (hub item 6, 28 Nov 2026): that model's free tier is
# 20 requests a day, and the hub-jobs run of that day used them all up before it committed anything. A warning on stderr, never a refusal. Fake folders,
# a fake HOME and a fake tmux; nothing live is touched.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"
export AFA_BIG_OUT=0
unset AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER
SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-ocitems.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
BIN="$TMP/bin"; HOME_T="$TMP/home"; OPEN="$TMP/open"
mkdir -p "$BIN" "$HOME_T/.claude/state/lanes" "$HOME_T/.config/gemini" "$HOME_T/.config/openrouter" "$HOME_T/repos/hub" "$OPEN"
printf 'placeholder\n' >"$HOME_T/.config/gemini/api-key"; printf 'placeholder\n' >"$HOME_T/.config/openrouter/api-key"
printf 'id\trepo_dir\nexample\t~/repos/sample-client-repo\n' >"$HOME_T/repos/hub/client-senders.tsv"
printf '# Client repositories\n~/repos/sample-client-repo\n' >"$HOME_T/repos/hub/client-repos.txt"
: >"$TMP/none.txt"   # an empty no-AI list: the wall is on and lists nothing
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) exit 0 ;;
  capture-pane) printf 'ready\n' ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" NO_AI_PATHS_FILE="$TMP/none.txt" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
W='warning: this prompt lists'

printf 'One job: fix the typo in README.\n\nDone when the file reads right.\n' >"$TMP/one.md"
printf '## The items\n\n1. **First.** Do the first thing.\n2. **Second.** Do the second thing.\n3. **Third.** And a third.\n' >"$TMP/numbered.md"
printf 'Queue:\n- Item 5 (line 267): do it.\n- Item 6 (line 268): do that.\n' >"$TMP/itemword.md"
printf 'Steps:\n1. Read the file.\n1. Read it again.\n' >"$TMP/samenum.md"
printf 'Notes for the lane.\n\n7. A lone numbered line is one item.\n' >"$TMP/lone.md"
# One job with plain numbered steps (the done-when list): the blind review found 97 live lane prompts like this; none may warn.
printf '# Lane: one job\n\n## Done when\n\n1. Write the test.\n2. Make it pass.\n3. Open the pull request.\n' >"$TMP/steps.md"
# Plain numbers under a heading that says "items" are items.
printf '## The three items\n\n1. Fix the first thing.\n2. Fix the second thing.\n3. Fix the third.\n\n## Done\n\n1. Report.\n2. Stop.\n' >"$TMP/underhead.md"

# 1. Several items, opencode on its default google/gemini-3-flash-preview: one warning line, the start is not refused.
lane --dry-run --engine opencode oc1 "$OPEN" sonnet "$TMP/numbered.md"
[ "$LAST_RC" = 0 ] || fail "a multi-item opencode prompt only warns, it does not refuse ($LAST_OUT)"; ok
has "$LAST_OUT" "$W 3 items" "the warning counts the items"
has "$LAST_OUT" "google/gemini-3-flash-preview" "the warning names the model"
has "$LAST_OUT" "20 requests a day" "the warning gives the free-tier limit"
has "$LAST_OUT" "one lane per item" "the warning suggests a lane per item"
[ "$(printf '%s\n' "$LAST_OUT" | grep -c "^$W")" = 1 ] || fail "exactly one warning line"; ok

# 2. The model may be named: google/gemini-3-flash-preview given outright warns the same way.
lane --dry-run --engine opencode oc2 "$OPEN" google/gemini-3-flash-preview "$TMP/numbered.md"
has "$LAST_OUT" "$W 3 items" "the model named outright is warned about"

# 3. "Item N" lines count as items.
lane --dry-run --engine opencode oc3 "$OPEN" sonnet "$TMP/itemword.md"
has "$LAST_OUT" "$W 2 items" "'Item N' lines count"

lane --dry-run --engine opencode oc3b "$OPEN" sonnet "$TMP/underhead.md"
has "$LAST_OUT" "$W 3 items" "plain numbers under an 'items' heading count, and the next heading ends the section"

# 4. One item, a repeated number, or a lone numbered line: no warning.
for f in one samenum lone steps; do
  lane --dry-run --engine opencode "oc4-$f" "$OPEN" sonnet "$TMP/$f.md"
  [ "$LAST_RC" = 0 ] || fail "$f starts ($LAST_OUT)"; ok
  hasnt "$LAST_OUT" "$W" "$f is one item, no warning"
done

# 5. Another opencode model, another engine, or the Claude engine: no warning, however many items.
lane --dry-run --engine opencode oc5a "$OPEN" opencode/big-pickle "$TMP/numbered.md"
hasnt "$LAST_OUT" "$W" "an opencode/ model is not the 20-a-day one"
lane --dry-run --engine opencode oc5b "$OPEN" openrouter/nvidia/nemotron-3-ultra-550b-a55b:free "$TMP/numbered.md"
hasnt "$LAST_OUT" "$W" "an openrouter/ model is not warned about"
lane --dry-run --engine agy oc5c "$OPEN" gemini-3.8-flash-high "$TMP/numbered.md"
hasnt "$LAST_OUT" "$W" "agy is not warned about"
lane --dry-run --claude-because "test fixture" oc5d "$OPEN" sonnet "$TMP/numbered.md"
hasnt "$LAST_OUT" "$W" "Claude is not warned about"

# 6. With no Gemini key the lane swaps to another model first, so the warning does not apply.
mv "$HOME_T/.config/gemini/api-key" "$HOME_T/.config/gemini/api-key.off"
lane --dry-run --engine opencode oc6 "$OPEN" sonnet "$TMP/numbered.md"
hasnt "$LAST_OUT" "$W" "a lane swapped off gemini is not warned about"
mv "$HOME_T/.config/gemini/api-key.off" "$HOME_T/.config/gemini/api-key"

# 7. Issue 73: a model opencode does not run (a Claude alias, or a model whose key is missing) is named in one note line; one it runs as asked is not.
N='note: opencode does not run the model'
lane --dry-run --engine opencode oc7a "$OPEN" sonnet "$TMP/one.md"
[ "$LAST_RC" = 0 ] || fail "the note never refuses ($LAST_OUT)"; ok
has "$LAST_OUT" "$N \"sonnet\"; this lane runs on google/gemini-3-flash-preview" "a Claude alias gets the note with the real model"
[ "$(printf '%s\n' "$LAST_OUT" | grep -c "^$N")" = 1 ] || fail "exactly one note line"; ok
lane --dry-run --engine opencode oc7b "$OPEN" google/gemini-3-flash-preview "$TMP/one.md"
hasnt "$LAST_OUT" "$N" "a model opencode runs as asked gets no note"
lane --dry-run --engine opencode oc7c "$OPEN" opencode/big-pickle "$TMP/one.md"
hasnt "$LAST_OUT" "$N" "an opencode/ model gets no note"
mv "$HOME_T/.config/gemini/api-key" "$HOME_T/.config/gemini/api-key.off"
lane --dry-run --engine opencode oc7d "$OPEN" google/gemini-3-flash-preview "$TMP/one.md"
has "$LAST_OUT" "$N \"google/gemini-3-flash-preview\"; this lane runs on openrouter/" "a model with no key is swapped and the note says to what"
mv "$HOME_T/.config/gemini/api-key.off" "$HOME_T/.config/gemini/api-key"
lane --dry-run --claude-because "test fixture" oc7e "$OPEN" sonnet "$TMP/one.md"
hasnt "$LAST_OUT" "$N" "Claude lanes get no note"

echo "all $checks checks passed"

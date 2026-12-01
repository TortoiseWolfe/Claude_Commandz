#!/usr/bin/env bash
# Tests for lane.sh refusing a codex that has no sign-in (30 Nov 2026, hub board: both codex lanes the tower started, band-score and band-trumpet,
# died at once on "401 Unauthorized, missing bearer" because `codex login status` said "Not logged in", and lane.sh still sent own-repo Docker
# work to codex first). Only the words "Not logged in" from a failing `codex login status` count as signed out; any other trouble fails open.
# A fake HOME and PATH hold everything; the fake codex answers `login status` like the real one.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-codexauth.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; WORK="$HOME_T/repos/proj"
mkdir -p "$BIN" "$WORK" "$HOME_T/.claude/state/lanes" "$HOME_T/.config/afa" "$HOME_T/repos/hub"
echo NCC-TEST >"$HOME_T/.config/afa/machine"
for b in tmux sleep claude; do printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/$b"; chmod +x "$BIN/$b"; done
printf 'A mission.\n' >"$TMP/p.md"
printf 'id\trepo_dir\nacme\t~/repos/client-app\n' >"$HOME_T/repos/hub/client-senders.tsv"; printf '# Client repositories\n~/repos/listed-app\n' >"$HOME_T/repos/hub/client-repos.txt"

PYDIR="$(dirname "$(command -v python3)")"  # the wall's list reader needs python3 on the PATH (a container keeps it in /usr/local/bin)
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PYDIR:/usr/bin:/bin" AFA_ENGINES_AVAILABLE="" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
# fake_codex <folder> <answer text> <exit code>: a codex that answers `login status` and exits 9 for anything else.
fake_codex() {
  printf '#!/usr/bin/env bash\n[ "$1 $2" = "login status" ] || exit 9\necho "%s"\nexit %s\n' "$2" "$3" >"$1/codex"; chmod +x "$1/codex"
}

# 1. Not logged in: a codex start is refused before anything is created, naming the engine, the machine and the fix.
fake_codex "$BIN" "Not logged in" 1
lane --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a codex with no sign-in is refused ($LAST_RC: $LAST_OUT)"; ok
case "$LAST_OUT" in *"refusing engine codex"*"not signed in on this machine (NCC-TEST)"*"codex login"*) ok ;; *) fail "the message names the engine, the machine and the fix: $LAST_OUT" ;; esac
[ ! -e "$HOME_T/.claude/state/lanes/index.tsv" ] || fail "a refused start writes no index row"; ok

# 2. Signed in: it starts.
fake_codex "$BIN" "Logged in using ChatGPT" 0
lane --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not signed in"*) fail "a signed-in codex is not refused: $LAST_OUT" ;; *) ok ;; esac

# 3. Any other trouble fails open (a codex without the subcommand, a timeout, a network error): the old behavior stays.
fake_codex "$BIN" "error: unrecognized subcommand" 2
lane --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not signed in"*) fail "an unrelated codex error is not 'not signed in': $LAST_OUT" ;; *) ok ;; esac

# 4. The words alone do not refuse: a codex that prints them and exits 0 is signed in.
fake_codex "$BIN" "Not logged in" 0
lane --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not signed in"*) fail "exit 0 means signed in: $LAST_OUT" ;; *) ok ;; esac

# 5. The tower keeps codex in ~/.npm-global/bin, on no shell's PATH: the check still finds it there and refuses.
rm -f "$BIN/codex"; mkdir -p "$HOME_T/.npm-global/bin"
fake_codex "$HOME_T/.npm-global/bin" "Not logged in" 1
lane --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a signed-out codex in ~/.npm-global/bin is refused ($LAST_OUT)"; ok
case "$LAST_OUT" in *"not signed in on this machine"*) ok ;; *) fail "the refusal names the missing sign-in: $LAST_OUT" ;; esac

# 6. Another engine is never asked about codex's sign-in.
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/copilot"; chmod +x "$BIN/copilot"
lane --dry-run --engine copilot lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not signed in"*) fail "copilot is not refused for codex's sign-in: $LAST_OUT" ;; *) ok ;; esac

# 7. "Needs Docker" in an own repo names only an engine that is up: a signed-out codex is not offered, a signed-in one is.
lane --dry-run --claude-because "needs docker" lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"lane.sh --engine codex lane1 "*) fail "the Docker refusal must not offer a codex with no sign-in: $LAST_OUT" ;; *) ok ;; esac
case "$LAST_OUT" in *"refusing --claude-because"*) fail "with no engine up the Docker refusal does not fire: $LAST_OUT" ;; *) ok ;; esac
fake_codex "$HOME_T/.npm-global/bin" "Logged in using ChatGPT" 0
lane --dry-run --claude-because "needs docker" lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"lane.sh --engine codex lane1 "*) ok ;; *) fail "a signed-in codex is offered: $LAST_OUT" ;; esac

# 8. The fallback list in the own-repo Claude refusal leaves out a codex with no sign-in and keeps one that has it.
fake_codex "$HOME_T/.npm-global/bin" "Not logged in" 1
lane --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "an own-repo Claude start is refused: $LAST_OUT"; ok
case "$LAST_OUT" in *"--engine copilot"*) ok ;; *) fail "copilot is offered: $LAST_OUT" ;; esac
case "$LAST_OUT" in *"--engine codex"*) fail "a codex with no sign-in is not offered: $LAST_OUT" ;; *) ok ;; esac
fake_codex "$HOME_T/.npm-global/bin" "Logged in using ChatGPT" 0
lane --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"--engine codex, then --engine copilot"*) ok ;; *) fail "a signed-in codex is offered first: $LAST_OUT" ;; esac

# 9. AFA_ENGINES_AVAILABLE=* (the other suites' "every engine is here") never runs the machine's own codex: no refusal even for a signed-out one.
fake_codex "$HOME_T/.npm-global/bin" "Not logged in" 1
set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PYDIR:/usr/bin:/bin" AFA_ENGINES_AVAILABLE="*" bash "$SCRIPT" --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md" 2>&1)"; set -e
case "$LAST_OUT" in *"not signed in"*) fail "AFA_ENGINES_AVAILABLE=* skips the sign-in check: $LAST_OUT" ;; *) ok ;; esac

printf 'ok: %s checks\n' "$checks"

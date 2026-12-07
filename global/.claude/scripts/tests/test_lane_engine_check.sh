#!/usr/bin/env bash
# Tests for lane.sh refusing an engine whose program this machine does not have (28 Oct 2026: the tower has no agy or OpenCode, and the
# dispatcher's agy-first order started lanes whose windows died at once on "command not found"). A fake HOME and PATH hold everything.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-enginecheck.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; WORK="$HOME_T/repos/proj"
mkdir -p "$BIN" "$WORK" "$HOME_T/.claude/state/lanes" "$HOME_T/.config/afa"
echo NCC-TEST >"$HOME_T/.config/afa/machine"
for b in tmux sleep claude; do printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/$b"; chmod +x "$BIN/$b"; done
printf 'A mission.\n' >"$TMP/p.md"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lane2() { local extra="$1"; shift; set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:/usr/bin:/bin" AFA_ENGINES_AVAILABLE="$extra" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }

# 1. A missing engine is refused with the engine and the machine named, before anything is created.
lane2 "" --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a missing engine is refused ($LAST_RC: $LAST_OUT)"; ok
case "$LAST_OUT" in *"refusing engine agy"*"not installed on this machine (NCC-TEST)"*) ok ;; *) fail "the message names the engine and machine: $LAST_OUT" ;; esac
[ ! -e "$HOME_T/.claude/state/lanes/index.tsv" ] || fail "a refused start writes no index row"; ok

# 2. It is refused under --dry-run too, so a dry run shows what a real start would do.
lane2 "" --dry-run --engine opencode lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a dry run refuses a missing engine ($LAST_OUT)"; ok

# 2b. A local lane runs OpenCode on an Ollama server, so the program it needs is opencode, and the refusal names that program.
lane2 "" --dry-run --engine local lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a local lane is refused when opencode is missing ($LAST_OUT)"; ok
case "$LAST_OUT" in *"refusing engine local"*"the program 'opencode' is not installed"*) ok ;; *) fail "the refusal names the engine and the program: $LAST_OUT" ;; esac
lane2 "local" --dry-run --engine local lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "listing 'local' does not stand in for the opencode program"; ok
lane2 "opencode" --dry-run --engine local lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "a local lane passes when opencode is present: $LAST_OUT" ;; *) ok ;; esac

# 3. An engine found on PATH passes the check (here a fake codex).
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/codex"; chmod +x "$BIN/codex"
lane2 "" --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "an installed engine is not refused: $LAST_OUT" ;; *) ok ;; esac

# 4. Claude, which every machine here has, is not refused.
lane2 "" --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "claude is found on PATH: $LAST_OUT" ;; *) ok ;; esac

# 5. AFA_ENGINES_AVAILABLE names an engine as present (a comma list, or *) when the shell's PATH cannot show it.
lane2 "agy,copilot" --dry-run --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "a listed engine passes: $LAST_OUT" ;; *) ok ;; esac
lane2 "copilot" --dry-run --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "an engine missing from the list is still refused"; ok
lane2 "*" --dry-run --engine opencode lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "* lets every engine through: $LAST_OUT" ;; *) ok ;; esac

# 6. An engine only in ~/.local/bin (a scheduled task's PATH lacks it) is found, so NX-01's code lanes do not fall to Claude.
mkdir -p "$HOME_T/.local/bin"; printf '#!/usr/bin/env bash\nexit 0\n' >"$HOME_T/.local/bin/agy"
lane2 "" --dry-run --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "a file that is not executable is not an engine"; ok
chmod +x "$HOME_T/.local/bin/agy"
lane2 "" --dry-run --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "an engine only in ~/.local/bin is found: $LAST_OUT" ;; *) ok ;; esac
rm -f "$HOME_T/.local/bin/agy"

# 7. An engine only on the PATH of the user's login and interactive shell is found.
mkdir -p "$HOME_T/extra"; printf '#!/usr/bin/env bash\nexit 0\n' >"$HOME_T/extra/opencode"; chmod +x "$HOME_T/extra/opencode"
lane2 "" --dry-run --engine opencode lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "opencode is missing before the login profile names its folder"; ok
printf 'export PATH="%s/extra:$PATH"\n' "$HOME_T" >"$HOME_T/.profile"
lane2 "" --dry-run --engine opencode lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "an engine on the login shell's PATH is found: $LAST_OUT" ;; *) ok ;; esac

# 8. 28 Nov 2026 (peer-inbox 285): codex sits in ~/.npm-global/bin, which is on no shell's PATH, so the check said "present" (the folder fallback) and the
# lane window then ran a bare `codex` and died on "command not found" (exit 127). The window now gets the folder where the check found the engine,
# so what the check says and what the window runs agree; an engine found on no route is still refused.
mkdir -p "$HOME_T/repos/hub"; printf 'id\trepo_dir\nacme\t~/repos/client-app\n' >"$HOME_T/repos/hub/client-senders.tsv"; printf '# Client repositories\n~/repos/listed-app\n' >"$HOME_T/repos/hub/client-repos.txt"   # codex and copilot refuse to start when the client lists cannot be read
rm -f "$BIN/codex"; mkdir -p "$HOME_T/.npm-global/bin"; printf '#!/usr/bin/env bash\nexit 0\n' >"$HOME_T/.npm-global/bin/codex"; chmod +x "$HOME_T/.npm-global/bin/codex"
lane2 "" --dry-run --engine codex lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"not installed on this machine"*) fail "codex in ~/.npm-global/bin is found by the check: $LAST_OUT" ;; *) ok ;; esac
case "$LAST_OUT" in *"PATH=\$PATH:$HOME_T/.npm-global/bin"*|*"PATH=\\\$PATH:$HOME_T/.npm-global/bin"*) ok ;; *) fail "the window command adds the folder where the engine was found, so a bare codex resolves: $LAST_OUT" ;; esac
mkdir -p "$HOME_T/.local/bin"; printf '#!/usr/bin/env bash\nexit 0\n' >"$HOME_T/.local/bin/agy"; chmod +x "$HOME_T/.local/bin/agy"
lane2 "" --dry-run --engine agy lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"PATH=\$PATH:$HOME_T/.local/bin"*|*"PATH=\\\$PATH:$HOME_T/.local/bin"*) ok ;; *) fail "agy found only in ~/.local/bin gets that folder in the window command too: $LAST_OUT" ;; esac
rm -f "$HOME_T/.local/bin/agy"
lane2 "" --dry-run --engine copilot lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "an engine found on no route is refused, not started: $LAST_OUT"; ok
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/copilot"; chmod +x "$BIN/copilot"
lane2 "" --dry-run --engine copilot lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"PATH=\$PATH:"*|*"PATH=\\\$PATH:"*) fail "an engine already on PATH needs no extra folder: $LAST_OUT" ;; *) ok ;; esac

# 9. The fallback list in the Claude-lane refusal names only engines this machine has (peer-inbox 285: it offered codex on a machine that could not run it).
# (The client lists test 8 wrote are needed here too: an own-repo Claude start is only refused once the lists can be read.)
# Here codex (~/.npm-global/bin) and copilot (PATH) exist; agy and opencode do not (the login profile that named opencode's folder is gone).
rm -f "$HOME_T/.profile"
lane2 "" --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "an own-repo Claude start is refused: $LAST_OUT"; ok
case "$LAST_OUT" in *"agy is not installed on this machine"*) ok ;; *) fail "the refusal says agy is missing here: $LAST_OUT" ;; esac
case "$LAST_OUT" in *"--engine codex, then --engine copilot lane1 "*) ok ;; *) fail "the fallback lists codex then copilot: $LAST_OUT" ;; esac
case "$LAST_OUT" in *"--engine opencode"*) fail "opencode is not installed and must not be offered: $LAST_OUT" ;; *) ok ;; esac
case "$LAST_OUT" in *"lane.sh --engine agy lane1"*) fail "agy is not installed and must not be offered as the command to run: $LAST_OUT" ;; *) ok ;; esac
lane2 "*" --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"lane.sh --engine agy lane1"*"--engine codex, then --engine copilot, then --engine opencode lane1 "*) ok ;; *) fail "with every engine present the whole list is offered, agy first: $LAST_OUT" ;; esac
# The "needs Docker" refusal names the engine that is up, never one this machine lacks (review: it always named opencode).
lane2 "" --dry-run --claude-because "needs docker" lane1 "$WORK" sonnet "$TMP/p.md"
[ "$LAST_RC" = 1 ] || fail "needs docker is refused while codex is up: $LAST_OUT"; ok
case "$LAST_OUT" in *"lane.sh --engine codex lane1 "*) ok ;; *) fail "the Docker refusal names codex, the engine that is up: $LAST_OUT" ;; esac
case "$LAST_OUT" in *"--engine opencode"*) fail "the Docker refusal must not name opencode, which is not installed: $LAST_OUT" ;; *) ok ;; esac
rm -f "$BIN/copilot" "$HOME_T/.npm-global/bin/codex"
lane2 "" --dry-run lane1 "$WORK" sonnet "$TMP/p.md"
case "$LAST_OUT" in *"no other code engine is installed here"*) ok ;; *) fail "with no code engine at all the refusal says so: $LAST_OUT" ;; esac

printf 'ok: %s checks\n' "$checks"

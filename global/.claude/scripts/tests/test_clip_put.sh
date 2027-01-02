#!/usr/bin/env bash
# Tests for clip_put.sh. A stand-in PowerShell plays the Windows clipboard with a file; nothing here reaches Windows.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/clip_put.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/clip-put.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

# stand-in: reads base64 on stdin, stores it as the "clipboard", prints it back (like the real script block does)
cat >"$TMP/ps-good" <<'STUB'
#!/usr/bin/env bash
b="$(cat | tr -d '\r\n ')"
printf '%s' "$b" >"$CLIP_FILE"
printf '%s\r\n' "$b"
STUB
# stand-in whose clipboard drops the last letter
cat >"$TMP/ps-bad" <<'STUB'
#!/usr/bin/env bash
b="$(cat | tr -d '\r\n ')"
printf '%s\n' "${b%?}"
STUB
# stand-in that cannot reach Windows
cat >"$TMP/ps-dead" <<'STUB'
#!/usr/bin/env bash
cat >/dev/null
echo "UtilBindVsockAnyPort: socket failed" >&2
exit 1
STUB
chmod +x "$TMP"/ps-*

# the script has no override variable (it runs outside the sandbox): each run uses a copy whose PS= line names the stand-in
run() {
    set +e
    sed "s|^PS=.*|PS='$1'|" "$SCRIPT" >"$TMP/clip_put.copy.sh"
    LAST_OUT="$(CLIP_FILE="$TMP/clip" bash "$TMP/clip_put.copy.sh" "${@:2}" 2>"$TMP/err")"; LAST_RC=$?
    set -e
}

# plain text: OK line with the first 40 characters, and the stand-in clipboard holds the exact text
run "$TMP/ps-good" "open https://example.com/made-up and press Enter, then wait for the green tick to appear"
[ "$LAST_RC" = 0 ] || fail "plain text exits 0, got $LAST_RC"; ok
[ "$LAST_OUT" = "CLIPBOARD OK open https://example.com/made-up and pre" ] || fail "OK line carries the first 40 characters: $LAST_OUT"; ok
[ "$(base64 -d <"$TMP/clip")" = "open https://example.com/made-up and press Enter, then wait for the green tick to appear" ] || fail "the clipboard holds the exact text"; ok

# quotes, a dollar sign, backticks, a newline and non-English letters arrive unchanged and are never run
tricky=$'it'\''s "quoted" $(touch '"$TMP"$'/pwned) `touch '"$TMP"$'/pwned2`\nsecond line: caf\xc3\xa9 \xe2\x9c\x93'
run "$TMP/ps-good" "$tricky"
[ "$LAST_RC" = 0 ] || fail "tricky text exits 0, got $LAST_RC: $LAST_OUT"; ok
[ "$(base64 -d <"$TMP/clip"; printf x)" = "${tricky}x" ] || fail "tricky text is stored unchanged"; ok
[ ! -e "$TMP/pwned" ] && [ ! -e "$TMP/pwned2" ] || fail "the text was run as a command"; ok
case "$LAST_OUT" in *$'\n'*) fail "the OK line is one line" ;; *) ok ;; esac

# text on standard input
sed "s|^PS=.*|PS='$TMP/ps-good'|" "$SCRIPT" >"$TMP/clip_put.copy.sh"
set +e; LAST_OUT="$(printf '%s' "from the pipe" | CLIP_FILE="$TMP/clip" bash "$TMP/clip_put.copy.sh" 2>/dev/null)"; LAST_RC=$?; set -e
[ "$LAST_RC" = 0 ] && [ "$LAST_OUT" = "CLIPBOARD OK from the pipe" ] || fail "standard input text: rc $LAST_RC, $LAST_OUT"; ok

# what the caller is told (Jonathan, 16 Dec 2026): everything he runs or pastes goes on his clipboard every time, as one line with wrapped lines joined; "on your
# clipboard" is said only after the read-back matches; a question goes on its own line at the very bottom starting Question:. The note is on standard error
# (standard output is unchanged) and is one line.
run "$TMP/ps-good" "some text"
[ "$LAST_RC" = 0 ] || fail "the note case exits 0"; ok
[ "$(wc -l <"$TMP/err")" = 1 ] || fail "the note is one line: $(cat "$TMP/err")"; ok
grep -q "on your clipboard" "$TMP/err" || fail "the note lets the caller say it after a match"; ok
grep -q "every time, as one line with wrapped lines joined" "$TMP/err" || fail "the note says every time, one line, wrapped lines joined"; ok
grep -q "Question:" "$TMP/err" || fail "the note says where a question goes"; ok
# a failed copy says so in ONE line and still points at the fenced block
for stand in ps-bad ps-dead; do
    run "$TMP/$stand" "some text"
    [ "$(wc -l <"$TMP/err")" = 1 ] || fail "$stand: the failure is one line: $(cat "$TMP/err")"; ok
    grep -q "copy failed" "$TMP/err" || fail "$stand: the failure says the copy failed"; ok
    grep -q "own fenced block" "$TMP/err" || fail "$stand: the failure names the fenced block"; ok
    grep -q "one line (wrapped lines joined)" "$TMP/err" || fail "$stand: the failure says to give the text as one line"; ok
    grep -q "do not say it is on your clipboard" "$TMP/err" || fail "$stand: the failure forbids the clipboard claim"; ok
done
# the header comment of the script carries the same rule
grep -q "only after the read-back matches" <(grep '^#' "$SCRIPT") || fail "the script's own comment states the rule"; ok
grep -q "Question:" <(grep '^#' "$SCRIPT") || fail "the script's own comment says where a question goes"; ok

# a clipboard that does not match: exit 2, no OK line
run "$TMP/ps-bad" "some text"
[ "$LAST_RC" = 2 ] || fail "a mismatched read-back exits 2, got $LAST_RC"; ok
case "$LAST_OUT" in *CLIPBOARD*) fail "no OK line after a mismatch" ;; *) ok ;; esac

# PowerShell unreachable: exit 3, no OK line
run "$TMP/ps-dead" "some text"
[ "$LAST_RC" = 3 ] || fail "an unreachable PowerShell exits 3, got $LAST_RC"; ok
case "$LAST_OUT" in *CLIPBOARD*) fail "no OK line when PowerShell is unreachable" ;; *) ok ;; esac
run "$TMP/no-such-program" "some text"
[ "$LAST_RC" = 3 ] || fail "a missing PowerShell exits 3, got $LAST_RC"; ok

# no text, and two arguments, are refused with exit 1
run "$TMP/ps-good" ""
[ "$LAST_RC" = 1 ] || fail "empty text exits 1, got $LAST_RC"; ok
run "$TMP/ps-good" one two
[ "$LAST_RC" = 1 ] || fail "two arguments exit 1, got $LAST_RC"; ok

# no environment variable can swap the program: with a stand-in named in the old override variable and a fake powershell.exe first on PATH, the real script
# never runs either (it calls its fixed path, which does not exist in the test sandbox, so it exits 3 or, on a machine with Windows, runs the real one: only the
# absence of the stand-in's marker is checked)
mkdir "$TMP/fakebin"
printf '#!/bin/sh\ntouch "%s/hijacked"\ncat >/dev/null\n' "$TMP" >"$TMP/fakebin/powershell.exe"; chmod +x "$TMP/fakebin/powershell.exe"
set +e; CLIP_POWERSHELL="$TMP/fakebin/powershell.exe" PATH="$TMP/fakebin:$PATH" bash "$SCRIPT" "some text" >/dev/null 2>&1; set -e
[ ! -e "$TMP/hijacked" ] || fail "the caller's environment swapped the PowerShell program"; ok
grep -q 'CLIP_POWERSHELL' "$SCRIPT" && case "$(grep -v '^#' "$SCRIPT")" in *CLIP_POWERSHELL*) fail "an override variable is still read" ;; esac; ok

# lane refusal: AFA_LANE=1
set +e; AFA_LANE=1 CLIP_FILE="$TMP/clip" bash "$SCRIPT" "lane text" 2>"$TMP/err"; LAST_RC=$?; set -e
[ "$LAST_RC" = 4 ] || fail "AFA_LANE=1 exits 4, got $LAST_RC"; ok
grep -q "only the hub puts things on the clipboard" "$TMP/err" || fail "AFA_LANE=1 prints lane refusal message"; ok

# lane refusal: CWD under ~/.claude/state/lanes/
mkdir -p "$TMP/fake-home/.claude/state/lanes/some-lane"
set +e; (cd "$TMP/fake-home/.claude/state/lanes/some-lane" && CLIP_FILE="$TMP/clip" bash "$SCRIPT" "lane text" 2>"$TMP/err"); LAST_RC=$?; set -e
[ "$LAST_RC" = 4 ] || fail "CWD under ~/.claude/state/lanes/ exits 4, got $LAST_RC"; ok
grep -q "only the hub puts things on the clipboard" "$TMP/err" || fail "lane CWD prints lane refusal message"; ok

# lane refusal: CWD is a lane worktree (contains -lane-)
mkdir -p "$TMP/fake-repos/.worktrees/project-lane-test"
set +e; (cd "$TMP/fake-repos/.worktrees/project-lane-test" && CLIP_FILE="$TMP/clip" bash "$SCRIPT" "lane text" 2>"$TMP/err"); LAST_RC=$?; set -e
[ "$LAST_RC" = 4 ] || fail "CWD with -lane- exits 4, got $LAST_RC"; ok
grep -q "only the hub puts things on the clipboard" "$TMP/err" || fail "lane worktree (-lane-) prints lane refusal message"; ok

# lane refusal: CWD is a lane worktree (ends with -lane)
mkdir -p "$TMP/fake-repos/.worktrees/another-lane"
set +e; (cd "$TMP/fake-repos/.worktrees/another-lane" && CLIP_FILE="$TMP/clip" bash "$SCRIPT" "lane text" 2>"$TMP/err"); LAST_RC=$?; set -e
[ "$LAST_RC" = 4 ] || fail "CWD ending with -lane exits 4, got $LAST_RC"; ok
grep -q "only the hub puts things on the clipboard" "$TMP/err" || fail "lane worktree (-lane suffix) prints lane refusal message"; ok

# hub context: CWD is ~/repos (works normally)
mkdir -p "$TMP/fake-repos"
set +e; LAST_OUT="$(cd "$TMP/fake-repos" && CLIP_FILE="$TMP/clip" bash "$SCRIPT" "hub text" 2>"$TMP/err")"; LAST_RC=$?; set -e
[ "$LAST_RC" = 0 ] || fail "CWD ~/repos exits 0, got $LAST_RC"; ok
[ "$LAST_OUT" = "CLIPBOARD OK hub text" ] || fail "hub context OK line: $LAST_OUT"; ok

# non-lane worktree: CWD is ~/repos/.worktrees/some-project (works normally)
mkdir -p "$TMP/fake-repos/.worktrees/some-project"
set +e; LAST_OUT="$(cd "$TMP/fake-repos/.worktrees/some-project" && CLIP_FILE="$TMP/clip" bash "$SCRIPT" "worktree text" 2>"$TMP/err")"; LAST_RC=$?; set -e
[ "$LAST_RC" = 0 ] || fail "non-lane worktree exits 0, got $LAST_RC"; ok
[ "$LAST_OUT" = "CLIPBOARD OK worktree text" ] || fail "non-lane worktree OK line: $LAST_OUT"; ok

printf 'ok: %d checks\n' "$checks"
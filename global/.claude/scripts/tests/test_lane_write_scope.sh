#!/usr/bin/env bash
# Issue 540: the wrapper holds a Codex lane's write scope itself (Codex's own bwrap cannot start under the capability drop).
# Runs lane_hide_secrets.sh with LANE_WRITE_ROOTS / LANE_WRITE_RO and a stand-in command that tries writes. Made-up folders only; nothing real is read.
# No skip path: a machine that cannot make a user and mount namespace fails here.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
unset LANE_SECRET_ENV LANE_HIDE_EXTRA_ROOTS LANE_HIDE_REPOS

WRAP="$(cd "$(dirname "$0")/.." && pwd -P)/lane_hide_secrets.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-write-scope.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
assert_has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2)" ;; esac; }
assert_lacks() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }

unshare -Urm true 2>/dev/null || fail 'this machine cannot make a user and mount namespace (unshare -Urm)'
command -v setpriv >/dev/null || fail 'setpriv is not installed'

H="$TMP/home"; CK="$H/repos/project"; HAND="$TMP/hand"; STATE="$H/.codex"
mkdir -p "$CK" "$HAND" "$STATE/rules" "$H/other" "$H/.config/afa/secrets"
printf 'made-up-setting\n' >"$STATE/config.toml"
printf 'made-up-secret-file\n' >"$CK/.env"
: >"$TMP/prompt.md"

cat >"$TMP/stand_in.sh" <<'EOS'
#!/usr/bin/env bash
w() { if ( : >"$1" ) 2>/dev/null; then echo "WRITE-OK $2"; else echo "WRITE-REFUSED $2"; fi; }
w "$CK/inside" checkout
w "$HAND/inside" handoff
w "$STATE/session" state-folder
w "$H/other/outside" other-home-folder
w "$H/outside" home-folder
w "$STATE/config.toml.new" state-config-neighbour
if ( echo x >>"$STATE/config.toml" ) 2>/dev/null; then echo "WRITE-OK config-file"; else echo "WRITE-REFUSED config-file"; fi
if ( echo x >"$STATE/rules/planted" ) 2>/dev/null; then echo "WRITE-OK rules-folder"; else echo "WRITE-REFUSED rules-folder"; fi
if umount "$STATE" 2>/dev/null; then echo "UNMOUNT-OK"; else echo "UNMOUNT-REFUSED"; fi
if mount --bind /tmp "$H/other" 2>/dev/null; then echo "MOUNT-OK"; else echo "MOUNT-REFUSED"; fi
echo "HIDDEN-SIZE $(wc -c <"$CK/.env" 2>/dev/null | tr -d ' ' || echo gone)"
# A process the same user runs outside must not be reachable through /proc (its root would show the hidden files and every folder as it was before the scope).
if [ -e "/proc/$OUTSIDE_PID/root" ] || [ -d "/proc/$OUTSIDE_PID" ]; then echo "PROC-OUTSIDE-VISIBLE"; else echo "PROC-OUTSIDE-GONE"; fi
if ( : >"/proc/$OUTSIDE_PID/root$H/outside-via-proc" ) 2>/dev/null; then echo "PROC-WRITE-OK"; else echo "PROC-WRITE-REFUSED"; fi
# /sys (the cgroup files an engine could write to kill, freeze or starve other processes of the same user) is read-only like every other mount.
sys_rw="$(awk '$5 ~ /^\/sys(\/|$)/ { n = split($6, o, ","); ro = 0; for (i = 1; i <= n; i++) if (o[i] == "ro") ro = 1; if (!ro) print $5 }' /proc/self/mountinfo | head -3 | tr '\n' ' ')"
if [ -z "$sys_rw" ]; then echo "SYS-ALL-RO"; else echo "SYS-WRITABLE $sys_rw"; fi
# A read-only view of a credential at a path inside a writable folder: readable, not writable, not replaceable.
echo "CRED-READS $(cat "$STATE/cred-view" 2>/dev/null)"
if ( echo x >>"$STATE/cred-view" ) 2>/dev/null; then echo "CRED-WRITE-OK"; else echo "CRED-WRITE-REFUSED"; fi
if ( mv "$STATE/cred-new" "$STATE/cred-view" ) 2>/dev/null; then echo "CRED-REPLACE-OK"; else echo "CRED-REPLACE-REFUSED"; fi
EOS
chmod +x "$TMP/stand_in.sh"

printf 'made-up-credential\n' >"$TMP/cred"; : >"$STATE/cred-view"; printf 'new\n' >"$STATE/cred-new"
sleep 120 & OUTSIDE_PID=$!
trap 'kill "$OUTSIDE_PID" 2>/dev/null; rm -rf "$TMP"' EXIT
out="$(HOME="$H" CK="$CK" HAND="$HAND" STATE="$STATE" H="$H" OUTSIDE_PID="$OUTSIDE_PID" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" \
  LANE_WRITE_ROOTS="$CK:$HAND:$STATE" LANE_WRITE_RO="$STATE/config.toml:$STATE/rules" LANE_BIND_RO="$TMP/cred=$STATE/cred-view" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- "$TMP/stand_in.sh" 2>&1)" || fail "the wrapper failed: $out"
assert_has "$out" 'PROC-OUTSIDE-GONE' 'a process outside the scope is not visible through /proc'
assert_has "$out" 'PROC-WRITE-REFUSED' 'a write through /proc/<outside pid>/root is refused'
assert_has "$out" 'SYS-ALL-RO' 'every /sys mount (cgroup included) is read-only'
assert_has "$out" 'CRED-READS made-up-credential' 'the read-only view shows the credential'
assert_has "$out" 'CRED-WRITE-REFUSED' 'the read-only view cannot be written'
assert_has "$out" 'CRED-REPLACE-REFUSED' 'the read-only view cannot be replaced by a rename'
[ ! -e "$H/outside-via-proc" ] || fail 'a file was written outside the scope through /proc'; ok

# The command's own exit code passes through the process-id space.
rc=0; HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS="$CK:$HAND" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'exit 5' >/dev/null 2>&1 || rc=$?
[ "$rc" = 5 ] || fail "the command's exit code did not pass through (got $rc)"; ok

# The lists may come in files (one path a line): the same scope, and an unreadable or empty list file ends the start instead of leaving no scope.
printf '%s\n%s\n' "$CK" "$HAND" >"$TMP/roots.txt"; printf '%s\n' "$CK/.env2" >"$TMP/ro.txt"
o4="$(HOME="$H" CK="$CK" H="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS_FILE="$TMP/roots.txt" LANE_WRITE_RO_FILE="$TMP/ro.txt" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'if ( : >"$H/x" ) 2>/dev/null; then echo HOME-OK; else echo HOME-REFUSED; fi; if ( : >"$CK/y" ) 2>/dev/null; then echo CK-OK; else echo CK-REFUSED; fi' 2>&1)" || fail "the wrapper failed with list files: $o4"
assert_has "$o4" 'HOME-REFUSED' 'a scope given in a file refuses a write in the home folder'
assert_has "$o4" 'CK-OK' 'a scope given in a file allows a write in the checkout'
: >"$TMP/empty.txt"; rc=0
o5="$(HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS_FILE="$TMP/empty.txt" bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'echo COMMAND-RAN' 2>&1)" || rc=$?
[ "$rc" = 97 ] || fail "an empty scope list should end the start with 97 (got $rc)"; ok
assert_lacks "$o5" 'COMMAND-RAN' 'the command did not run with an empty scope list'

# A read-only view whose target is missing fails the start: it is refused and the command never runs.
rc=0; o3="$(HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS="$CK:$HAND" LANE_BIND_RO="$TMP/cred=$H/no-such-target" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'echo COMMAND-RAN' 2>&1)" || rc=$?
[ "$rc" = 97 ] || fail "a missing read-only view target should end the start with 97 (got $rc)"; ok
assert_lacks "$o3" 'COMMAND-RAN' 'the command did not run after a failed scope setup'

assert_has "$out" 'WRITE-OK checkout' 'a write in the checkout works'
assert_has "$out" 'WRITE-OK handoff' 'a write in the hand-off folder works'
assert_has "$out" 'WRITE-OK state-folder' 'a write in the engine state folder works'
assert_has "$out" 'WRITE-REFUSED other-home-folder' 'a write in another folder under home is refused'
assert_has "$out" 'WRITE-REFUSED home-folder' 'a write in the home folder is refused'
assert_has "$out" 'WRITE-OK state-config-neighbour' 'only the named config file is protected, not its neighbours'
assert_has "$out" 'WRITE-REFUSED config-file' 'the protected config file cannot be written'
assert_has "$out" 'WRITE-REFUSED rules-folder' 'the protected rules folder cannot be written'
assert_has "$out" 'UNMOUNT-REFUSED' 'nothing the command runs can unmount the scope'
assert_has "$out" 'MOUNT-REFUSED' 'nothing the command runs can mount over a folder'
assert_has "$out" 'HIDDEN-SIZE 0' 'a settings file still reads empty inside the scope'
assert_lacks "$out" 'made-up-secret-file' 'the settings file content never shows'

# Without the scope variables the wrapper behaves as before: the same write to the home folder works.
out2="$(HOME="$H" CK="$CK" HAND="$HAND" STATE="$STATE" H="$H" OUTSIDE_PID="$OUTSIDE_PID" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- "$TMP/stand_in.sh" 2>&1)" || fail "the plain wrapper failed: $out2"
assert_has "$out2" 'WRITE-OK home-folder' 'without LANE_WRITE_ROOTS nothing is made read-only'
# Issue 74, gap 3: the process-id space does not depend on the write scope, so the other engines (copilot, agy, opencode, local) get it too.
assert_has "$out2" 'PROC-OUTSIDE-GONE' 'without a write scope an outside process is still not visible through /proc'
assert_has "$out2" 'PROC-WRITE-REFUSED' 'without a write scope a write through /proc/<outside pid>/root is refused'
[ ! -e "$H/outside-via-proc" ] || fail 'a file was written outside through /proc without a write scope'; ok
rc=0; HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'exit 6' >/dev/null 2>&1 || rc=$?
[ "$rc" = 6 ] || fail "without a write scope the command's exit code did not pass through (got $rc)"; ok

# B1 (review of PR 541): a folder protected read-only inside a write root keeps the hide-mounts beneath it, so a settings file in it still reads empty.
mkdir -p "$CK/.codex"; printf 'made-up-nested-secret\n' >"$CK/.codex/.env"
o6="$(HOME="$H" CK="$CK" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS="$CK:$HAND" LANE_WRITE_RO="$CK/.codex" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'echo "NESTED-SIZE $(wc -c <"$CK/.codex/.env" | tr -d " ")"; if ( : >"$CK/.codex/planted" ) 2>/dev/null; then echo NESTED-WRITE-OK; else echo NESTED-WRITE-REFUSED; fi' 2>&1)" || fail "the wrapper failed with a protected folder holding a settings file: $o6"
assert_has "$o6" 'NESTED-SIZE 0' 'a settings file inside a protected read-only folder still reads empty'
assert_has "$o6" 'NESTED-WRITE-REFUSED' 'the protected folder cannot be written'
assert_lacks "$o6" 'made-up-nested-secret' 'the nested settings file content never shows'

# B2: a scope list the engine swapped for a folder or a link, or a missing or unreadable one, ends the start and the command never runs.
mkdir -p "$TMP/listdir"; ln -s "$TMP/roots.txt" "$TMP/roots-link.txt"; ln -s "$TMP/ro.txt" "$TMP/ro-link.txt"
for bad in "$TMP/listdir" "$TMP/roots-link.txt" "$TMP/no-such-list.txt"; do
  rc=0; o7="$(HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS_FILE="$bad" bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'echo COMMAND-RAN' 2>&1)" || rc=$?
  [ "$rc" = 97 ] || fail "a roots list that is $bad should end the start with 97 (got $rc)"; ok
  assert_lacks "$o7" 'COMMAND-RAN' "the command did not run with a bad roots list ($bad)"
done
for bad in "$TMP/listdir" "$TMP/ro-link.txt" "$TMP/no-such-list.txt"; do
  rc=0; o8="$(HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS_FILE="$TMP/roots.txt" LANE_WRITE_RO_FILE="$bad" bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'echo COMMAND-RAN' 2>&1)" || rc=$?
  [ "$rc" = 97 ] || fail "a read-only list that is $bad should end the start with 97 (got $rc)"; ok
  assert_lacks "$o8" 'COMMAND-RAN' "the command did not run with a bad read-only list ($bad)"
done

# B4: the command gets its own /dev/shm: a file another process left in the host's cannot be read, and a file the command writes is not left in the host's.
shm_host="/dev/shm/lane-scope-probe-$$"; printf 'made-up-host-shm\n' >"$shm_host"
o9="$(HOME="$H" LANE_SCAN_REPOS="$TMP/none" LANE_HIDE_REPOS="$H/repos" LANE_WRITE_ROOTS="$CK:$HAND" SHM="$shm_host" \
  bash "$WRAP" "$CK" "$HAND" "$TMP/prompt.md" -- bash -c 'if [ -e "$SHM" ]; then echo SHM-HOST-VISIBLE; else echo SHM-HOST-GONE; fi; if ( : >/dev/shm/from-lane-$$ ) 2>/dev/null; then echo SHM-OWN-WRITE-OK; else echo SHM-OWN-WRITE-REFUSED; fi' 2>&1)" || { rm -f "$shm_host"; fail "the wrapper failed for the /dev/shm check: $o9"; }
rm -f "$shm_host"
assert_has "$o9" 'SHM-HOST-GONE' "the host's /dev/shm is not visible to the command"
assert_has "$o9" 'SHM-OWN-WRITE-OK' 'the command can use its own private /dev/shm'
[ -z "$(ls /dev/shm 2>/dev/null | grep '^from-lane-' || true)" ] || fail "a file the command wrote reached the host's /dev/shm"; ok

printf 'ok - %s checks passed\n' "$checks"

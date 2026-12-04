#!/usr/bin/env bash
# Tests for windows/install-openclaw-mount-slave.sh and windows/afa-mnt-wsl-slave.service (issue 470): the unit makes /mnt/wsl a recursive slave early
# at boot and is wanted by sysinit; the installer talks to the OpenClawGateway distro as root through wsl.exe -e (no shell expands the text), sends the unit on
# stdin, enables and starts it, never terminates, restarts or shuts anything down, and refuses a unit with another command. wsl.exe is a fake.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
SRC="$(cd "$(dirname "$0")/.." && pwd -P)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/mountslave-install.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
checks=0; ok() { checks=$((checks + 1)); }

U="$SRC/windows/afa-mnt-wsl-slave.service"
grep -q '^ExecStart=/usr/bin/mount --make-rslave /mnt/wsl$' "$U" || fail "the unit runs mount --make-rslave /mnt/wsl"; ok
grep -q '^Type=oneshot$' "$U" && grep -q '^RemainAfterExit=yes$' "$U" || fail "the unit is a oneshot that stays active"; ok
grep -q '^Before=sysinit.target$' "$U" && grep -q '^After=local-fs.target$' "$U" && grep -q '^DefaultDependencies=no$' "$U" || fail "the unit is ordered early"; ok
grep -q '^WantedBy=sysinit.target$' "$U" || fail "the unit is wanted by sysinit.target, so enabling it makes it run every boot"; ok
! grep -Eq '^(ExecStop|ExecStartPost)=' "$U" || fail "the unit has nothing to undo on stop"; ok

printf '#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >>"%s/wsl.args"\n[ -t 0 ] || cat >>"%s/wsl.stdin"\nprintf "/mnt/wsl slave\\r\\n"\n' "$TMP" "$TMP" >"$TMP/wslexe"
chmod +x "$TMP/wslexe"
run() { WSLEXE="$TMP/wslexe" bash "$SRC/windows/install-openclaw-mount-slave.sh" "$@"; }

# --print changes nothing.
run --print >"$TMP/print.out" </dev/null
[ ! -e "$TMP/wsl.args" ] || fail "--print does not call wsl.exe"; ok
grep -q 'make-rslave' "$TMP/print.out" || fail "--print shows the unit"; ok

# --check only reads.
run --check >/dev/null </dev/null
grep -q -- '-d OpenClawGateway -u root -e sh -c' "$TMP/wsl.args" || fail "check goes to the gateway distro as root through -e"; ok
! grep -Eq 'enable --now|daemon-reload|mv ' "$TMP/wsl.args" || fail "--check changes nothing"; ok
rm -f "$TMP/wsl.args"

# The install: unit on stdin, written root-owned 644, reloaded, enabled and started.
run >"$TMP/install.out" </dev/null
grep -q 'cat >\$f.new' "$TMP/wsl.args" && grep -q 'chown root:root' "$TMP/wsl.args" && grep -q 'chmod 644' "$TMP/wsl.args" || fail "the unit is written root-owned, mode 644"; ok
grep -q 'systemctl daemon-reload' "$TMP/wsl.args" && grep -q 'systemctl enable --now afa-mnt-wsl-slave.service' "$TMP/wsl.args" || fail "reload, then enable --now"; ok
cmp -s "$TMP/wsl.stdin" "$U" || fail "the unit text goes in on stdin unchanged"; ok
grep -q '^before:' "$TMP/install.out" && grep -q '^after:' "$TMP/install.out" || fail "propagation is shown before and after"; ok
! grep -Eqi 'terminate|shutdown|--shutdown|restart|docker|mask|stop ' "$TMP/wsl.args" || fail "nothing is terminated, restarted, masked or stopped"; ok

# A unit with a different command is refused.
sed 's|--make-rslave|--make-rshared|' "$U" >"$TMP/bad.service"
! UNIT="$TMP/bad.service" run --print >/dev/null 2>&1 </dev/null || fail "a unit with another mount command is refused"; ok

printf 'ok: %d checks\n' "$checks"

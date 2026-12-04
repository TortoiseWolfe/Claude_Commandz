#!/usr/bin/env bash
# Installs afa-mnt-wsl-slave.service into the OpenClawGateway WSL distro and starts it once (issue 470). Run from WSL (Debian) as the signed-in user.
#
# What it does, all through wsl.exe -d OpenClawGateway -u root:
#   1. writes the unit to /etc/systemd/system/afa-mnt-wsl-slave.service (root-owned, mode 644; the text comes in on stdin, nothing is read from a home folder)
#   2. systemctl daemon-reload, then systemctl enable --now: enabled for every boot, and run once now (mount --make-rslave /mnt/wsl)
#   3. prints the propagation of /mnt/wsl before and after, and the unit's enabled state
# It never restarts or terminates the distro, never restarts Docker Desktop, and touches no OpenClaw service. A changed unit takes effect when this is run again.
#
#   install-openclaw-mount-slave.sh           install (or replace) and start once
#   install-openclaw-mount-slave.sh --print   print the unit and the commands, change nothing
#   install-openclaw-mount-slave.sh --check   read-only: propagation of /mnt/wsl in the gateway distro and the unit's state
# Test hook: WSLEXE (the wsl.exe command), UNIT (the unit file).
set -euo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
unit=${UNIT:-$here/afa-mnt-wsl-slave.service}
wsl=${WSLEXE:-wsl.exe}
distro=OpenClawGateway
name=afa-mnt-wsl-slave.service
[ -f "$unit" ] || { echo "install-openclaw-mount-slave: $unit is missing" >&2; exit 1; }
grep -q '^ExecStart=/usr/bin/mount --make-rslave /mnt/wsl$' "$unit" || { echo "install-openclaw-mount-slave: the unit does not run the expected mount command; refusing" >&2; exit 1; }
show='findmnt -n -o TARGET,PROPAGATION /mnt/wsl'
case "${1:-}" in
  --print|print) cat "$unit"; echo "# then, in $distro as root: systemctl daemon-reload; systemctl enable --now $name"; exit 0 ;;
  --check|check)
    "$wsl" -d "$distro" -u root -e sh -c "$show; systemctl is-enabled $name; systemctl is-active $name" | tr -d '\0\r'
    exit 0 ;;
esac
echo "before:"; "$wsl" -d "$distro" -u root -e sh -c "$show" | tr -d '\0\r'
"$wsl" -d "$distro" -u root -e sh -c "set -e; f=/etc/systemd/system/$name; cat >\$f.new; chown root:root \$f.new; chmod 644 \$f.new; mv \$f.new \$f; systemctl daemon-reload; systemctl enable --now $name" <"$unit" | tr -d '\0\r'
echo "after:"; "$wsl" -d "$distro" -u root -e sh -c "$show; systemctl is-enabled $name" | tr -d '\0\r'

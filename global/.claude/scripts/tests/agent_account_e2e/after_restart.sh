#!/usr/bin/env bash
# Runs INSIDE the test bed after run_agent_account_e2e.sh restarted the whole container (the nearest thing to a WSL start: /run, /tmp and /mnt/wsl come back empty,
# systemd boots again, the installed units are all that is left of the install). Nothing here runs the installer.
# It proves the door guard closes Docker Desktop's own view of the Windows drive again, with no installer run, after that start.
set -u
H=/home/owner
A=afa-agent
OUT=/var/tmp/e2e-after
DOOR=/mnt/wsl/docker-desktop-bind-mounts
VIEW="$DOOR/Debian/4a14abc/Users/owner/doc.txt"
pass=0
failn=0
ok()  { pass=$((pass + 1)); echo "PASS $1"; }
bad() { failn=$((failn + 1)); echo "FAIL $1"; }
can() { runuser -u "$A" -- "$@" >/dev/null 2>&1; }
mkdir -p "$OUT"

for _ in $(seq 1 60); do systemctl is-system-running >/dev/null 2>&1 && break; systemctl is-system-running 2>&1 | grep -q -E '^(running|degraded|starting|initializing)$' && break; sleep 1; done
running=$(timeout 90 systemctl is-system-running --wait 2>&1)
case "$running" in running|degraded) ok "after the start: systemd is up ($running)" ;; *) bad "after the start: systemd state $running"; echo "agent account e2e (after a WSL start): $pass passed, $failn failed"; exit 1 ;; esac

[ -z "$(ls -A /mnt/wsl 2>/dev/null)" ] && ok "after the start: /mnt/wsl is empty, as after a WSL start" || { bad "after the start: /mnt/wsl is not empty"; ls -la /mnt/wsl; }
[ ! -e /tmp/e2e ] && ok "after the start: the first phase's /tmp is gone" || bad "after the start: /tmp/e2e is still there, so this was not a fresh start"
systemctl is-enabled afa-door-guard.path afa-door-guard.service >"$OUT/enabled.txt" 2>&1 && ok "after the start: the door guard's path unit and service are still enabled" || { bad "after the start: the door guard units are not enabled"; cat "$OUT/enabled.txt"; }
systemctl is-active afa-door-guard.path >/dev/null 2>&1 && ok "after the start: the door guard's path unit is watching" || bad "after the start: the door guard's path unit is not active"
cmp -s <(head -3 /etc/wsl.conf) <(printf '[boot]\nsystemd=true\ncommand = mkdir -p /run/host-services && ln -sf /mnt/wsl/docker-desktop/shared-sockets/host-services/backend.sock /run/host-services/backend.sock\n') \
  && ok "after the start: wsl.conf's [boot] section is exactly as it was" || { bad "after the start: wsl.conf's [boot] section changed"; cat /etc/wsl.conf; }

# Docker Desktop starts: its folder is made, root, mode 777, with a second view of the drive inside it
mkdir -p "$DOOR/Debian/4a14abc" && mount --bind /mnt/c "$DOOR/Debian/4a14abc" || bad "could not make Docker Desktop's folder after the start"
cat "$VIEW" >/dev/null 2>&1 && ok "control: root reads the file through Docker Desktop's view of the drive" || bad "control failed: root cannot read $VIEW"
t0=$(date +%s.%N)
back=0
for _ in $(seq 1 100); do
  getfacl -p "$DOOR" 2>/dev/null | grep -qx "user:$A:---" && { back=1; break; }
  sleep 0.1
done
took=$(awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f", a-b}')
if [ "$back" = 1 ]; then ok "after the start: the deny was on Docker Desktop's folder within ${took}s with no installer run"; else bad "after the start: no deny on Docker Desktop's folder within 10 s"; getfacl -p "$DOOR"; fi
{ ! can ls "$DOOR" && ! can ls "$DOOR/Debian/4a14abc" && ! can cat "$VIEW"; } && ok "after the start: the agent cannot open the folder or read the file through it" || bad "after the start: the agent can open Docker Desktop's copy of the drive"
echo "agent account e2e (after a WSL start): $pass passed, $failn failed"
[ "$failn" = 0 ]

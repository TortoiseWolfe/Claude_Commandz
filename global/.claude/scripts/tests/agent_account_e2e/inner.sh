#!/usr/bin/env bash
# Runs INSIDE the systemd test bed started by run_agent_account_e2e.sh (a Debian 12 container with systemd as process 1, podman, uidmap, slirp4netns,
# fuse-overlayfs and dbus-user-session, like the tower). /w is the repo, read-only. Everything here is made up.
# It runs the real command a person runs, `sudo bash install_agent_account.sh` as an ordinary login, and expects the last line to be
# `AGENT ACCOUNT OK n/n proved`; then the backup's undo.sh (the box must be back as it was), then the install again.
set -u
H=/home/owner
OUT=/tmp/e2e
pass=0
failn=0
ok()  { pass=$((pass + 1)); echo "PASS $1"; }
bad() { failn=$((failn + 1)); echo "FAIL $1"; }
as_owner() { runuser -u owner -- "$@"; }
last_is() {  # last_is <label> <wanted start of the verdict line> <file>; the verdict is followed by reminders for a person (WSL restart, claude login)
  local hit
  hit=$(grep -m1 -F -- "$2" "$3" | grep -- "^$2")
  if [ -n "$hit" ]; then ok "$1: $hit"; else bad "$1: wanted a line starting '$2', got none"; tail -12 "$3"; fi
}

# systemd must be process 1 and up, or this is not a machine like the tower
[ "$(cat /proc/1/comm)" = systemd ] && ok "systemd is process 1" || { bad "process 1 is $(cat /proc/1/comm), not systemd"; exit 1; }
# the bus socket can come a moment after PID 1 starts: retry until systemctl can talk to it (up to 60 s), then wait for the boot to finish
for _ in $(seq 1 60); do systemctl is-system-running >/dev/null 2>&1 && break; systemctl is-system-running 2>&1 | grep -q -E '^(running|degraded|starting|initializing)$' && break; sleep 1; done
running=$(timeout 90 systemctl is-system-running --wait 2>&1)
case "$running" in running|degraded) ok "systemd is up ($running)" ;; *) bad "systemd state: $running"; exit 1 ;; esac
# booting mounts and cleans /tmp, so the output folder is made only now
mkdir -p "$OUT" && chmod 1777 "$OUT"

# an owner account with a home laid out like the tower's
useradd -m -s /bin/bash owner
echo 'owner ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/owner && chmod 440 /etc/sudoers.d/owner
chmod 700 "$H"   # the tower's home is 700
as_owner mkdir -p "$H/repos/proj" "$H/.claude/state/lanes/lane1" "$H/.claude/scripts" "$H/.claude/hooks" "$H/.claude/commands" "$H/.claude/skills" \
  "$H/.claude/agents" "$H/.claude/no-ai-wall" "$H/.ssh" "$H/.config/gh" "$H/.aws" "$H/.docker" "$H/.codex" "$H/.gemini" "$H/backups" "$H/meetings"
for f in .ssh/id_made_up .config/gh/hosts.yml .aws/credentials .aws/config .docker/config.json .codex/auth.json backups/dump meetings/call.mp4 .claude/settings.json \
         .claude/.credentials.json .claude/state/hub-inbox.md .gitconfig repos/proj/readme.txt .claude/scripts/tool.py .claude/hooks/hook.py \
         .claude/state/lanes/lane1/report.md; do
  as_owner sh -c "echo made-up > '$H/$f'"
done
chmod 700 "$H/.ssh" "$H/.config" "$H/.aws" "$H/backups"; chmod 600 "$H/.ssh/id_made_up" "$H/.claude/.credentials.json" "$H/.aws/credentials"
( cd "$H/repos/proj" && as_owner git init -q . && as_owner git -c user.email=a@b.c -c user.name=made-up add -A && as_owner git -c user.email=a@b.c -c user.name=made-up commit -q -m first )

# a folder inside one repo that the owner cannot enter (a root-made tool cache, mode 700, as on the tower): the owner's getfacl -R exits 1 on it, and the
# check-only run must still end "installed" after the install; without the fix the old-grant step stayed "will be done" and the 14 Dec reown never reached OK
mkdir -p "$H/repos/proj/cache/.nv" && chown owner:owner "$H/repos/proj/cache" && chown root:root "$H/repos/proj/cache/.nv" && chmod 700 "$H/repos/proj/cache/.nv"

# a stand-in for the Windows drive: a folder anyone can open (WSL's /mnt/c is mode 777), and a findmnt that lists it the way WSL does
mkdir -p /mnt/c/Users/owner && chmod 777 /mnt/c /mnt/c/Users /mnt/c/Users/owner && echo made-up > /mnt/c/Users/owner/doc.txt && chmod 666 /mnt/c/Users/owner/doc.txt
cat > /usr/local/bin/findmnt <<'EOF'
#!/bin/sh
# test bed only: the tower's /mnt/c line for the Windows-drive query, plus Docker Desktop's second view of the drive while its folder holds one (as the tower
# shows it), the real findmnt for everything else
D=/mnt/wsl/docker-desktop-bind-mounts/Debian/4a14abc
case "$*" in
  *9p,drvfs,v9fs*)
    printf '%s\n' '/mnt/c rw,noatime,aname=drvfs;path=C:\x5c;uid=1000;gid=1000;symlinkroot=/mnt/,cache=5,access=client,msize=65536,trans=fd,rfd=7,wfd=7'
    if /usr/bin/findmnt -n "$D" >/dev/null 2>&1; then printf '%s\n' "$D"' rw,noatime,aname=drvfs;path=C:\x5c;uid=1000;gid=1000;umask=077;symlinkroot=/mnt/,cache=5,access=client,msize=65536'; fi ;;
  *) exec /usr/bin/findmnt "$@" ;;
esac
EOF
chmod 755 /usr/local/bin/findmnt
# the tower's wsl.conf has the [boot] command line that Docker Desktop's host sockets need: the install must leave every [boot] line as it is (no [automount] yet)
printf '[boot]\nsystemd=true\ncommand = mkdir -p /run/host-services && ln -sf /mnt/wsl/docker-desktop/shared-sockets/host-services/backend.sock /run/host-services/backend.sock\n' > /etc/wsl.conf
cp /etc/wsl.conf "$OUT/wsl.conf.original"
# Docker Desktop's folder under /mnt/wsl (a tmpfs, as on WSL), made by root with a second view of the drive inside it, mode 777 like the real one
DOOR=/mnt/wsl/docker-desktop-bind-mounts
make_door() { mkdir -p "$DOOR/Debian/4a14abc" && mount --bind /mnt/c "$DOOR/Debian/4a14abc"; }
make_door || bad "could not make Docker Desktop's folder and its second view of the drive"

# the tower's /etc/subuid: one line, the owner's
grep -E '^owner:' /etc/subuid >/dev/null && ok "owner has the one subuid line" || bad "owner has no subuid line: $(cat /etc/subuid)"

snap() {  # snap <file>: everything the install touches, in a form that can be compared
  {
    echo "== passwd/group names"; cut -d: -f1 /etc/passwd | sort; cut -d: -f1 /etc/group | sort
    echo "== subuid/subgid"; cat /etc/subuid /etc/subgid
    echo "== owner groups"; id -nG owner
    echo "== wsl.conf"; cat /etc/wsl.conf
    echo "== tmpfiles.d"; ls /etc/tmpfiles.d 2>/dev/null
    echo "== systemd units and the door folder's ACL"; ls /etc/systemd/system /etc/systemd/system/multi-user.target.wants 2>/dev/null
    systemctl is-enabled afa-door-guard.path afa-door-guard.service 2>&1; getfacl -p "$DOOR" 2>&1
    echo "== /var/lib/afa"; ls -la /var/lib/afa 2>&1 | sed 's/ [A-Z][a-z][a-z] .*:[0-9][0-9] / /'
    echo "== owner tree modes and ACLs"
    find "$H" -mindepth 0 -not -path "$H/repos/proj/.git/*" -printf '%p %U:%G %m\n' | sort
    getfacl -R -p "$H" 2>/dev/null
  } > "$1"
}
# 14 Dec 2026: old files that already carry the number useradd would hand out next (node archives unpacked with their numbers kept, a CI runner's tool cache),
# one tree with user and group 1001 and one with the group only, outside the lanes folder; the account must be made on a number none of them carries
mkdir -p "$H/cache/node/include" "$H/cache/gid-only" && echo made-up > "$H/cache/node/include/node.h" && echo made-up > "$H/cache/gid-only/x"
chown -R 1001:1001 "$H/cache/node"; chgrp -R 1001 "$H/cache/gid-only"
snap "$OUT/before.txt"

# the preflight: no sudo, changes nothing, finishes with a verdict well inside 30 seconds
SRC=/w/global/.claude/scripts
start=$(date +%s)
as_owner timeout 60 python3 -I "$SRC/install_agent_account.py" >"$OUT/check1.txt" 2>&1
secs=$(( $(date +%s) - start ))
last_is "check-only before the install" "AGENT ACCOUNT" "$OUT/check1.txt"
[ "$secs" -lt 30 ] && ok "check-only took ${secs}s (under 30)" || bad "check-only took ${secs}s"
snap "$OUT/after-check.txt"; diff -q "$OUT/before.txt" "$OUT/after-check.txt" >/dev/null && ok "check-only changed nothing" || { bad "check-only changed something"; diff "$OUT/before.txt" "$OUT/after-check.txt" | head -20; }

# the real install, the command a person types
cd "$H/repos/proj" || exit 1
as_owner sudo bash "$SRC/install_agent_account.sh" >"$OUT/install1.txt" 2>&1
last_is "first install" "AGENT ACCOUNT OK" "$OUT/install1.txt"
FIRST_UNDO=$(sed -n 's/.*undo: sudo bash //p' "$OUT/install1.txt" | tail -1)
tail -25 "$OUT/install1.txt" | sed 's/^/  install1: /'
[ -f "$FIRST_UNDO" ] && ok "undo.sh written ($FIRST_UNDO)" || bad "no undo.sh named by the install"

# the preflight after the install, and what the kernel tells the agent
as_owner timeout 60 python3 -I "$SRC/install_agent_account.py" >"$OUT/check2.txt" 2>&1
last_is "check-only after the install" "AGENT ACCOUNT installed" "$OUT/check2.txt"
A=afa-agent
AUID=$(id -u "$A"); AGID=$(id -g "$A")
{ [ "$AUID" != 1001 ] && [ "$AGID" != 1001 ]; } && ok "the agent was made on free numbers (uid $AUID, gid $AGID), not on 1001 that old files carry" || bad "the agent took uid $AUID gid $AGID"
stray=$(find "$H" -xdev -path "$H/.claude/state/lanes" -prune -o \( -user "$A" -o -group afa-work \) -print | head -5)
[ -z "$stray" ] && ok "the agent owns no file in the owner's home outside the lanes folder" || { bad "the agent owns files that already existed: $stray"; }
can() { runuser -u "$A" -- "$@" >/dev/null 2>&1; }
! can cat "$H/.aws/credentials" && ok "agent cannot read ~/.aws" || bad "agent can read ~/.aws"
! can cat "$H/.ssh/id_made_up" && ok "agent cannot read ~/.ssh" || bad "agent can read ~/.ssh"
! can cat "$H/repos/proj/readme.txt" && ok "agent cannot read the owner's repos" || bad "agent can read the owner's repos"
can cat "$H/.claude/scripts/tool.py" && ok "agent can read scripts" || bad "agent cannot read scripts"
! can sh -c "echo x >> '$H/.claude/scripts/tool.py'" && ok "agent cannot write scripts" || bad "agent can write scripts"
# the agent's containers: the command the lanes use, run the way a lane runs it (a login shell as the agent), not just the installer's own probe
runuser -l "$A" -c 'docker info >/dev/null 2>"'"$OUT"'/docker-info.err"' && ok "agent's docker command answers in a login shell" || { bad "agent's docker command does not answer in a login shell"; head -5 "$OUT/docker-info.err"; }
# with a login session of the agent open (logind makes /run/user/<uid> its own tmpfs), from a folder the agent cannot enter: the way a lane runs it
runuser -l "$A" -c 'sleep 40' & sleep 3
( cd "$H/repos/proj" && runuser -u "$A" -- /home/$A/.local/bin/docker info >/dev/null 2>"$OUT/docker-info2.err" ) && ok "agent's docker command answers with a login session open, from a folder it cannot enter" || { bad "agent's docker command fails with a login session open"; head -5 "$OUT/docker-info2.err"; }
kill %1 2>/dev/null; wait 2>/dev/null
# 15 Dec 2026: Docker Desktop's own view of the drive (under /mnt/wsl, wiped at every WSL start) must stay closed with no installer run after a restart.
VIEW="$DOOR/Debian/4a14abc/Users/owner/doc.txt"
cat "$VIEW" >/dev/null 2>&1 && ok "control: root reads the file through Docker Desktop's view of the drive" || bad "control failed: root cannot read $VIEW"
door_closed() { ! can ls "$DOOR/Debian/4a14abc" && ! can cat "$VIEW" && ! can ls "$DOOR"; }
door_closed && ok "agent cannot open Docker Desktop's copy of the Windows drive after the install" || bad "agent can open Docker Desktop's copy of the Windows drive"
systemctl is-enabled afa-door-guard.path afa-door-guard.service >"$OUT/door-enabled.txt" 2>&1 && ok "the door guard's path unit and service are enabled" || { bad "the door guard units are not enabled"; cat "$OUT/door-enabled.txt"; }
systemctl is-active afa-door-guard.path >/dev/null 2>&1 && ok "the door guard's path unit is watching" || bad "the door guard's path unit is not active"
cmp -s <(head -3 /etc/wsl.conf) <(head -3 "$OUT/wsl.conf.original") && ok "wsl.conf's [boot] section, the command line included, is exactly as it was" || { bad "wsl.conf's [boot] section changed"; cat /etc/wsl.conf; }
dd_restart() {   # what Docker Desktop does when it starts: the folder is made again with its view of the drive in it, and nothing else touched
  umount -R "$DOOR/Debian/4a14abc" 2>/dev/null; rm -rf "$DOOR"; make_door
}
wait_deny() {   # up to 10 s for the deny entry to be back on the folder with no installer run; prints the seconds it took
  local t0=$(date +%s.%N) n
  for n in $(seq 1 100); do
    getfacl -p "$DOOR" 2>/dev/null | grep -qx "user:$A:---" && { awk -v a="$(date +%s.%N)" -v b="$t0" 'BEGIN{printf "%.1f\n", a-b}'; return 0; }
    sleep 0.1
  done
  return 1
}
guard_runs() { journalctl -u afa-door-guard.service -o cat --no-pager 2>/dev/null | grep -c '^Finished'; }
runs0=$(guard_runs)
dd_restart
if took=$(wait_deny); then ok "Docker Desktop made its folder again: the deny was back in ${took}s with no installer run"; else bad "the deny was not back within 10 s after Docker Desktop made its folder again"; getfacl -p "$DOOR"; fi
door_closed && ok "agent cannot open the folder Docker Desktop made again" || bad "agent can open the folder Docker Desktop made again"
sleep 3; runs1=$(guard_runs); sleep 3; runs2=$(guard_runs)
{ [ "$runs2" = "$runs1" ] && [ $((runs1 - runs0)) -le 40 ]; } && ok "the guard settled: $((runs1 - runs0)) runs for one folder restart, none in the 3 s after" || bad "the guard keeps running (runs $runs0, $runs1, $runs2)"
# a stricter restart: the folder removed and made again three times in a row, quickly (Docker Desktop restarting)
for _ in 1 2 3; do dd_restart; done
wait_deny >/dev/null && door_closed && ok "three quick restarts of the folder: still closed" || bad "after three quick restarts the folder is open or has no deny"

# the preflight must name a podman problem before anything is changed: take away the setuid bit on newuidmap, look, put it back
chmod u-s /usr/bin/newuidmap
snap "$OUT/before-break.txt"
as_owner timeout 60 python3 -I "$SRC/install_agent_account.py" >"$OUT/check-broken.txt" 2>&1
chmod u+s /usr/bin/newuidmap
grep -qi "podman" "$OUT/check-broken.txt" && ok "check-only names the podman problem" || { bad "check-only says nothing about podman with newuidmap broken"; tail -8 "$OUT/check-broken.txt"; }
snap "$OUT/after-break.txt"; diff -q "$OUT/before-break.txt" "$OUT/after-break.txt" >/dev/null && ok "check-only with the problem changed nothing" || bad "check-only with the problem changed something"

# undo: the box must be back as it was
bash "$FIRST_UNDO" >"$OUT/undo1.txt" 2>&1
last_is "undo.sh" "undone" "$OUT/undo1.txt"
tail -6 "$OUT/undo1.txt" | sed 's/^/  undo: /'
id "$A" >/dev/null 2>&1 && bad "undo left the account" || ok "undo removed the account"
snap "$OUT/after-undo.txt"
# what is allowed to differ: nothing in the owner's home, accounts or /etc; the agent's own home, the root backup folder and a run folder are kept on purpose
if diff "$OUT/before.txt" "$OUT/after-undo.txt" >"$OUT/undo.diff"; then ok "after undo the box is as it was (accounts, subuid, wsl.conf, tmpfiles.d, /var/lib/afa, owner tree and ACLs identical)"; else bad "after undo the box differs from before"; head -30 "$OUT/undo.diff"; fi

# the second install, from the undone state
as_owner sudo bash "$SRC/install_agent_account.sh" >"$OUT/install2.txt" 2>&1
last_is "second install" "AGENT ACCOUNT OK" "$OUT/install2.txt"
tail -6 "$OUT/install2.txt" | sed 's/^/  install2: /'
as_owner sudo bash "$SRC/install_agent_account.sh" >"$OUT/install3.txt" 2>&1
last_is "a third run changes nothing" "AGENT ACCOUNT installed; nothing to do" "$OUT/install3.txt"
runuser -l "$A" -c 'docker info >/dev/null 2>&1' && ok "agent's docker command answers after the reinstall" || bad "agent's docker command does not answer after the reinstall"

# an account that already sits on a number files carry (what Jonathan's machine had): a file the agent owns is named, with the one command that gives it back
echo made-up > "$H/cache/node/stray.txt"; chown "$A" "$H/cache/node/stray.txt"
start=$(date +%s)
as_owner timeout 60 python3 -I "$SRC/install_agent_account.py" >"$OUT/check-stray.txt" 2>&1
secs=$(( $(date +%s) - start ))
grep -q "problem:.*1 file(s) under $H already carry the number of $A" "$OUT/check-stray.txt" && ok "check-only names the file the agent owns that it did not make (${secs}s)" || { bad "check-only did not name the stray file"; tail -6 "$OUT/check-stray.txt"; }
as_owner sudo bash "$SRC/install_agent_account.sh" >"$OUT/install-stray.txt" 2>&1
grep -q "already carry the number of $A" "$OUT/install-stray.txt" && ok "the install refuses and says why" || { bad "the install did not refuse"; tail -6 "$OUT/install-stray.txt"; }
FIX=$(sed -n 's/.*Give them back with `\(.*\)` (changes only.*/\1/p' "$OUT/check-stray.txt" | head -1)
[ -n "$FIX" ] && ok "the printed fix: $FIX" || bad "no fix command printed"
as_owner timeout 60 sudo bash -c "$FIX" >"$OUT/fix.txt" 2>&1
[ "$(stat -c %U "$H/cache/node/stray.txt")" = owner ] && ok "the printed fix gave the file back to the owner" || bad "the printed fix did not give the file back"
as_owner timeout 60 python3 -I "$SRC/install_agent_account.py" >"$OUT/check-fixed.txt" 2>&1
last_is "check-only after the fix" "AGENT ACCOUNT installed" "$OUT/check-fixed.txt"

# reown_agent_files.sh: the one step that gives the files back AND finishes whatever the check still lists (here: an old grant under ~/repos)
REOWN=/w/global/.claude/scripts/reown_agent_files.sh
reown() { runuser -l owner -c "REOWN_SRC=/w bash $REOWN $*"; }
seed() {
  echo made-up > "$H/cache/node/stray2.txt"; chown "$A" "$H/cache/node/stray2.txt"
  setfacl -m "u:$A:rwx" "$H/repos/proj/readme.txt"
}
seed
as_owner timeout 120 python3 -I "$SRC/install_agent_account.py" >"$OUT/check-seeded.txt" 2>&1
grep -q "already carry the number of $A" "$OUT/check-seeded.txt" && ok "check-only names the seeded stray file" || bad "check-only does not name the seeded stray file"
reown --check-only >"$OUT/reown-check.txt" 2>&1; rc=$?
{ ! grep -q "REOWN OK" "$OUT/reown-check.txt" && grep -q "NOT DONE\|steps left" "$OUT/reown-check.txt"; } && ok "reown --check-only says work is left and does not claim success" || { bad "--check-only did not say work is left with a stray file and a grant seeded"; tail -5 "$OUT/reown-check.txt"; }
[ "$(stat -c %U "$H/cache/node/stray2.txt")" = "$A" ] && ok "reown --check-only changed nothing" || bad "reown --check-only changed the file"
reown >"$OUT/reown1.txt" 2>&1; rc=$?
tail -12 "$OUT/reown1.txt" | sed 's/^/  reown1: /'
{ [ "$rc" = 0 ] && grep -q "^== REOWN OK" "$OUT/reown1.txt"; } && ok "reown: gave back the file, finished the install, ended == REOWN OK" || bad "reown did not end == REOWN OK (exit $rc)"
[ "$(stat -c %U "$H/cache/node/stray2.txt")" = owner ] && ok "reown: the stray file is the owner's again" || bad "reown: the stray file is still the agent's"
getfacl -p "$H/repos/proj/readme.txt" 2>/dev/null | grep -q "^user:$A:" && bad "reown: the agent's grant under ~/repos is still there" || ok "reown: the agent's grant under ~/repos is gone"
reown >"$OUT/reown2.txt" 2>&1; rc=$?
{ [ "$rc" = 0 ] && grep -q "^== REOWN OK" "$OUT/reown2.txt"; } && ok "reown: a second run also ends == REOWN OK" || { bad "reown second run (exit $rc)"; tail -6 "$OUT/reown2.txt"; }
# work the install step cannot finish must end == NOT DONE with exit 1, never a quiet success: a copy of the installer whose install script does nothing
FAKE=/tmp/fake-src; mkdir -p "$FAKE/global/.claude/scripts"
cp /w/global/.claude/scripts/install_agent_account.py "$FAKE/global/.claude/scripts/"
printf '#!/bin/sh\nexit 0\n' > "$FAKE/global/.claude/scripts/install_agent_account.sh"; chmod -R a+rX "$FAKE"
seed
runuser -l owner -c "REOWN_SRC=$FAKE bash $REOWN" >"$OUT/reown3.txt" 2>&1; rc=$?
tail -4 "$OUT/reown3.txt" | sed 's/^/  reown3: /'
{ [ "$rc" = 1 ] && grep -q "^== NOT DONE" "$OUT/reown3.txt" && ! grep -q "REOWN OK" "$OUT/reown3.txt"; } && ok "reown: work left after the install step ends == NOT DONE with exit 1, never REOWN OK" || { bad "reown with an install step that does nothing (exit $rc)"; tail -6 "$OUT/reown3.txt"; }
reown >"$OUT/reown4.txt" 2>&1
grep -q "^== REOWN OK" "$OUT/reown4.txt" && ok "reown: the real run then clears it" || bad "reown: the real run did not clear the seeded work"

# agent_claude_login.sh: the account has no claude program; the script gives it its own copy of the owner's, proves it, and runs the sign-in.
# The owner's program is the real Claude Code build when the runner mounted one (/opt/claude-real), else a stand-in that prints a version.
CL=/w/global/.claude/scripts/agent_claude_login.sh
as_owner mkdir -p "$H/.local/share/claude/versions" "$H/.local/bin"
if [ -x /opt/claude-real ]; then CLVER=$(/opt/claude-real --version | cut -d' ' -f1); cp /opt/claude-real "$H/.local/share/claude/versions/$CLVER"; REAL=1
else
  CLVER=2.1.347; REAL=0
  printf '#!/bin/sh\nif [ "$1" = --version ]; then echo "2.1.347 (Claude Code)"; exit 0; fi\nif [ "$1" = auth ] && [ "$2" = login ]; then echo "Open https://claude.ai/oauth/authorize?made-up"; exit 0; fi\nexit 1\n' > "$H/.local/share/claude/versions/$CLVER"
fi
chown owner:owner "$H/.local/share/claude/versions/$CLVER"; chmod 755 "$H/.local/share/claude/versions/$CLVER"; chmod 700 "$H/.local/share" "$H/.local/share/claude"
ln -sfn "$H/.local/share/claude/versions/$CLVER" "$H/.local/bin/claude"; chown -h owner:owner "$H/.local/bin/claude"
echo "claude login bed: owner's program is $([ "$REAL" = 1 ] && echo "the real build" || echo "a stand-in"), version $CLVER"
AH=/home/$A
getfacl -R -p "$H" 2>/dev/null > "$OUT/acl-before-claude.txt"
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check.txt" 2>&1; rc=$?
{ [ "$rc" = 4 ] && grep -q "does not have this version" "$OUT/cl-check.txt" && [ ! -e "$AH/.local/bin/claude" ]; } && ok "claude login: --check-only where it can see the account has nothing says so (exit 4) and changes nothing" || { bad "claude login: --check-only before the install (exit $rc)"; cat "$OUT/cl-check.txt"; }
# the real machine's case: a private folder of the account's that the owner cannot enter. The answer must be "cannot tell" (exit 3), never "not installed".
M_LOCAL=$(stat -c %a "$AH/.local"); chmod 700 "$AH/.local"
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check-closed0.txt" 2>&1; rc=$?
chmod "$M_LOCAL" "$AH/.local"
{ [ "$rc" = 3 ] && grep -q "CANNOT TELL" "$OUT/cl-check-closed0.txt" && ! grep -qi "does not have\|not installed" "$OUT/cl-check-closed0.txt"; } && ok "claude login: --check-only on a closed folder says plainly it cannot tell and exits 3" || { bad "claude login: --check-only closed (exit $rc)"; cat "$OUT/cl-check-closed0.txt"; }
bash "$CL" >"$OUT/cl-root.txt" 2>&1; rc=$?
{ [ "$rc" = 1 ] && grep -q "^== NOT DONE: run this as your own login" "$OUT/cl-root.txt"; } && ok "claude login: run as root it refuses" || { bad "claude login: as root (exit $rc)"; cat "$OUT/cl-root.txt"; }
printf '#!/bin/sh\necho 2.1.347\n' > /tmp/cl-writable; chown owner:owner /tmp/cl-writable; chmod 777 /tmp/cl-writable
runuser -l owner -c "AGENT_CLAUDE_SRC=/tmp/cl-writable bash $CL --no-login" >"$OUT/cl-writable.txt" 2>&1; rc=$?
{ [ "$rc" = 1 ] && grep -q "^== NOT DONE" "$OUT/cl-writable.txt" && [ ! -e "$AH/.local/bin/claude" ]; } && ok "claude login: a program someone else can write, or does not own, is refused and nothing is installed" || { bad "claude login: writable source (exit $rc)"; cat "$OUT/cl-writable.txt"; }
runuser -l owner -c "bash $CL --no-login" >"$OUT/cl-install.txt" 2>&1; rc=$?
tail -4 "$OUT/cl-install.txt" | sed 's/^/  claude login: /'
{ [ "$rc" = 0 ] && grep -q "^== CLAUDE READY" "$OUT/cl-install.txt"; } && ok "claude login: --no-login installs the account's own copy and ends == CLAUDE READY" || { bad "claude login: --no-login (exit $rc)"; cat "$OUT/cl-install.txt"; }
( cd "$H/repos/proj" && runuser -u "$A" -- "$AH/.local/bin/claude" --version 2>/dev/null | head -1 | grep -q "^$CLVER" ) && ok "the account runs its own claude by full path from a folder it cannot enter ($CLVER)" || bad "the account's claude does not run by full path"
runuser -l "$A" -c 'command -v claude' 2>/dev/null | grep -qx "$AH/.local/bin/claude" && ok "a login shell as the account finds claude on its path" || bad "a login shell as the account does not find claude on its path (a lane would start it by full path)"
runuser -u "$A" -- test -r "$H/.local/share/claude/versions/$CLVER" && bad "the account can read the owner's copy" || ok "the account cannot read the owner's copy"
[ "$(stat -c %U "$AH/.local/share/claude/versions/$CLVER")" = "$A" ] && cmp -s "$AH/.local/share/claude/versions/$CLVER" "$H/.local/share/claude/versions/$CLVER" && ok "the account's file is its own and byte for byte the owner's" || bad "the account's claude file differs or is not its own"
getfacl -R -p "$H" 2>/dev/null | cmp -s - "$OUT/acl-before-claude.txt" && ok "the owner's home has the same ACLs after: no access was added" || bad "the owner's home ACLs changed during the claude login install"
m1=$(stat -c %Y "$AH/.local/share/claude/versions/$CLVER")
runuser -l owner -c "bash $CL --no-login" >"$OUT/cl-install2.txt" 2>&1; rc=$?
{ [ "$rc" = 0 ] && grep -q "already has version" "$OUT/cl-install2.txt" && [ "$(stat -c %Y "$AH/.local/share/claude/versions/$CLVER")" = "$m1" ]; } && ok "claude login: a second run leaves the copy as it is" || { bad "claude login: second run (exit $rc)"; cat "$OUT/cl-install2.txt"; }
# --check-only after the install. The account's own folders are private, so as installed it cannot see them: exit 3, never "not installed".
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check-asis.txt" 2>&1; rc=$?
{ [ "$rc" = 3 ] && grep -q "CANNOT TELL" "$OUT/cl-check-asis.txt"; } && ok "claude login: --check-only after the install, folders private as made, says it cannot tell (exit 3)" || { bad "claude login: --check-only after install, as made (exit $rc)"; cat "$OUT/cl-check-asis.txt"; }
# with every folder on the way opened for one check (as root; the modes are put back), it can see: exit 0 and says the account has this exact file
OPENED="$AH $AH/.local $AH/.local/bin $AH/.local/share $AH/.local/share/claude $AH/.local/share/claude/versions $AH/.local/share/claude/versions/$CLVER"
MODES=$(stat -c '%a %n' $OPENED)
for d in $OPENED; do chmod go+rx "$d"; done   # the owner is in the account's group, whose bits come first
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check-open.txt" 2>&1; rc=$?
{ [ "$rc" = 0 ] && grep -q "already has this version, the same file" "$OUT/cl-check-open.txt"; } && ok "claude login: --check-only after the install says the account has this file (exit 0)" || { bad "claude login: --check-only after install (exit $rc)"; cat "$OUT/cl-check-open.txt"; namei -l "$AH/.local/share/claude/versions/$CLVER" "$AH/.local/bin/claude"; getfacl -p "$AH" "$AH/.local" 2>&1 | head -20; runuser -u owner -- sh -c "test -x $AH/.local/share/claude/versions; echo trav=\$?; sha256sum $AH/.local/share/claude/versions/$CLVER | cut -c1-16"; }
# the same, with a private folder in the way: still "cannot tell", never "not installed"
chmod 700 "$AH/.local"
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check-closed.txt" 2>&1; rc=$?
chmod "$M_LOCAL" "$AH/.local"
{ [ "$rc" = 3 ] && grep -q "CANNOT TELL" "$OUT/cl-check-closed.txt"; } && ok "claude login: --check-only after the install, folder closed, says it cannot tell (exit 3)" || { bad "claude login: --check-only after install, closed (exit $rc)"; cat "$OUT/cl-check-closed.txt"; }
mv "$AH/.local/bin/claude" "$AH/.local/bin/claude.away"
runuser -l owner -c "bash $CL --check-only" >"$OUT/cl-check-open2.txt" 2>&1; rc=$?
mv "$AH/.local/bin/claude.away" "$AH/.local/bin/claude"
echo "$MODES" | while read -r m n; do chmod "$m" "$n"; done
{ [ "$rc" = 4 ] && grep -q "does not have this version" "$OUT/cl-check-open2.txt"; } && ok "claude login: --check-only with the link gone says it is not installed (exit 4)" || { bad "claude login: --check-only, link gone (exit $rc)"; cat "$OUT/cl-check-open2.txt"; }
# up to the browser sign-in: the account's own claude starts the login and prints the web address (nothing signs in here)
timeout 30 runuser -u "$A" -- sh -c "cd / && HOME=$AH $AH/.local/bin/claude auth login </dev/null" >"$OUT/cl-login-start.txt" 2>&1
grep -q "https://" "$OUT/cl-login-start.txt" && ok "the account's claude starts the sign-in and prints a web address: $(grep -o 'https://[^ ]*' "$OUT/cl-login-start.txt" | head -1 | cut -c1-60)..." || { bad "the account's claude did not print a sign-in address"; head -5 "$OUT/cl-login-start.txt"; }
# the full run with stand-ins that sign in (or not): the script's last line must follow what `auth status` says, never the login's own exit code
for kind in signs-in does-not; do
  STUB=$H/cl-stub-$kind
  if [ "$kind" = signs-in ]; then LOGIN='touch "$HOME/.stub-signed-in"; echo signed in'; else LOGIN='echo "closed the page"'; fi
  printf '#!/bin/sh\ncase "$1 $2" in\n  "--version "*) echo "2.1.348 (Claude Code)" ;;\n  "auth login") %s ;;\n  "auth status") if [ -e "$HOME/.stub-signed-in" ]; then echo "Logged in as made-up"; else echo "Not logged in"; exit 1; fi ;;\n  *) exit 1 ;;\nesac\n' "$LOGIN" > "$STUB"
  chown owner:owner "$STUB"; chmod 755 "$STUB"
  rm -f "$AH/.stub-signed-in"
  runuser -l owner -c "AGENT_CLAUDE_SRC=$STUB bash $CL" >"$OUT/cl-full-$kind.txt" 2>&1; rc=$?
  if [ "$kind" = signs-in ]; then
    { [ "$rc" = 0 ] && grep -q "^== CLAUDE LOGIN OK" "$OUT/cl-full-$kind.txt"; } && ok "claude login: the full run ends == CLAUDE LOGIN OK when auth status says signed in" || { bad "claude login: full run that signs in (exit $rc)"; tail -6 "$OUT/cl-full-$kind.txt"; }
    runuser -u "$A" -- test -e "$AH/.stub-signed-in" && ok "claude login: the sign-in ran as the account (its own home holds the result)" || bad "claude login: the sign-in did not run as the account"
  else
    { [ "$rc" = 1 ] && grep -q "^== NOT DONE: claude auth status as $A says it is not signed in" "$OUT/cl-full-$kind.txt" && ! grep -q "CLAUDE LOGIN OK" "$OUT/cl-full-$kind.txt"; } && ok "claude login: a sign-in page closed without signing in ends == NOT DONE, never OK" || { bad "claude login: full run that does not sign in (exit $rc)"; tail -6 "$OUT/cl-full-$kind.txt"; }
  fi
done

echo "agent account e2e: $pass passed, $failn failed"
[ "$failn" = 0 ]

#!/usr/bin/env bash
# Runs INSIDE the container started by run_agent_account_docker.sh. Everything is made up; /w is the repo, read-only.
set -u
S=/opt/src/install_agent_account.py
mkdir -p /opt/src && cp /w/global/.claude/scripts/install_agent_account.py "$S" && chown -R root:root /opt/src && chmod -R go-w /opt/src
H=/home/owner
pass=0
failn=0
ok()  { pass=$((pass + 1)); echo "PASS $1"; }
bad() { failn=$((failn + 1)); echo "FAIL $1"; }
as_agent() { runuser -u afa-agent -- "$@"; }
as_owner() { runuser -u owner -- "$@"; }
expect_last() {  # expect_last <label> <wanted start of the last output line> <output>
  local last
  last=$(printf '%s\n' "$3" | tail -1)
  case "$last" in "$2"*) ok "$1: $last" ;; *) bad "$1: wanted '$2...', got '$last'"; printf '%s\n' "$3" | tail -8 ;; esac
}
can()  { as_agent "$@" >/dev/null 2>&1; }

apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq acl uidmap >/dev/null 2>&1
command -v setfacl >/dev/null && ok "acl tools installed" || { bad "setfacl missing"; echo "wall: agent account docker proof: $pass passed, $failn failed"; exit 1; }

useradd -m -s /bin/bash owner
chmod 750 "$H"   # a typical home: other users cannot walk in
as_owner mkdir -p "$H/repos/proj" "$H/.claude/state/lanes/lane1" "$H/.claude/scripts" "$H/.claude/hooks" "$H/.claude/commands" "$H/.claude/skills" \
  "$H/.claude/agents" "$H/.claude/no-ai-wall" "$H/.ssh" "$H/.config/gh" "$H/backups" "$H/meetings"
for f in .ssh/id_made_up .config/gh/hosts.yml backups/dump meetings/call.mp4 .claude/settings.json .claude/.credentials.json .claude/state/hub-inbox.md .gitconfig \
         repos/proj/readme.txt .claude/scripts/tool.py .claude/hooks/hook.py .claude/state/lanes/lane1/report.md; do
  as_owner sh -c "echo made-up > '$H/$f'"
done
chmod 700 "$H/.ssh" "$H/.config" "$H/backups"; chmod 600 "$H/.ssh/id_made_up" "$H/.claude/.credentials.json"
echo "ghp_madeUpTokenForTheProof123" > /tmp/token; chmod 600 /tmp/token

# the check changes nothing
out=$(python3 -I "$S" --owner owner --no-docker 2>&1); expect_last "check says ready" "AGENT ACCOUNT ready" "$out"
id afa-agent >/dev/null 2>&1 && bad "check created the account" || ok "check created nothing"

# the 14 Dec tower failure: a link in the home onto a place that cannot hold an ACL (there: ~/.aws -> the Windows drive, a 9p mount; here: /proc, which the
# container's real kernel also refuses an ACL on). It must be named before anything changes, with the path and where the link leads.
as_owner ln -s /proc/sys "$H/.aws"
out=$(python3 -I "$S" --owner owner --no-docker 2>&1); last=$(printf '%s\n' "$out" | tail -1)
case "$last" in "AGENT ACCOUNT problem:"*"$H/.aws"*"a link to /proc/sys"*"proc filesystem"*) ok "check names the link and the filesystem that cannot hold the denial" ;; *) bad "check on a link onto /proc: $last" ;; esac
out=$(python3 -I "$S" --owner owner --no-docker --apply 2>&1); last=$(printf '%s\n' "$out" | tail -1)
case "$last" in "AGENT ACCOUNT problem:"*"$H/.aws"*"nothing has been changed") ok "apply refuses before changing anything: ${last:0:100}..." ;; *) bad "apply on a link onto /proc: $last" ;; esac
id afa-agent >/dev/null 2>&1 && bad "the refused apply made the account" || ok "the refused apply made no account"
[ -d /root/afa-agent-account-backups ] && bad "the refused apply wrote a backup folder" || ok "the refused apply wrote nothing"
# a link that leads nowhere is not caught early; the real setfacl fails on it, and the FAILED line must name the path and the reason, and the undo must leave nothing
rm "$H/.aws"; as_owner ln -s /nonexistent-aws "$H/.aws"
out=$(python3 -I "$S" --owner owner --no-docker --apply 2>&1); last=$(printf '%s\n' "$out" | tail -1)
case "$last" in "AGENT ACCOUNT FAILED setfacl -m u:afa-agent:--- failed (exit 1) on $H/.aws: "*"after undoing itself") ok "a failed setfacl names its path and why: ${last:0:170}" ;; *) bad "failed setfacl line: $last" ;; esac
id afa-agent >/dev/null 2>&1 && bad "the failed install left the account" || ok "the failed install undid itself (no account)"
getfacl -p "$H" 2>/dev/null | grep -q afa-agent && bad "the failed install left an ACL entry on the home" || ok "the failed install left no ACL entry on the home"
rm "$H/.aws"

# the real apply, as root, with the agent's token read from a file
out=$(python3 -I "$S" --owner owner --no-docker --token-file /tmp/token --apply 2>&1)
echo "$out" | tail -3
FIRST_UNDO=$(printf '%s\n' "$out" | sed -n 's/.*undo: sudo bash \(.*undo\.sh\).*/\1/p' | tail -1)   # the install's own undo; later runs (an upgrade) make their own folders
case "$(printf '%s\n' "$out" | grep -c 'AGENT ACCOUNT OK')" in 1) ok "apply proved itself" ;; *) bad "apply did not print AGENT ACCOUNT OK"; printf '%s\n' "$out" | tail -12 ;; esac

id -nG afa-agent | grep -qwE 'sudo|docker|wheel|adm|root' && bad "agent is in a powerful group" || ok "agent has no sudo or docker group"
id -nG owner | grep -qw afa-work && ok "owner is in afa-work" || bad "owner is not in afa-work"

# what the kernel tells the agent
! can cat "$H/.ssh/id_made_up" && ok "agent cannot read ~/.ssh" || bad "agent can read ~/.ssh"
! can cat "$H/.config/gh/hosts.yml" && ok "agent cannot read the owner's gh token" || bad "agent can read the owner's gh token"
! can cat "$H/backups/dump" && ok "agent cannot read backups" || bad "agent can read backups"
! can cat "$H/meetings/call.mp4" && ok "agent cannot read recordings" || bad "agent can read recordings"
! can cat "$H/.claude/settings.json" && ok "agent cannot read settings.json" || bad "agent can read settings.json"
! can cat "$H/.claude/.credentials.json" && ok "agent cannot read the Claude sign-in" || bad "agent can read the Claude sign-in"
! can cat "$H/.claude/state/hub-inbox.md" && ok "agent cannot read ~/.claude/state files outside lanes" || bad "agent can read hub-inbox"
! can cat "$H/.gitconfig" && ok "agent cannot read a 644 file in the owner's home" || bad "agent can read ~/.gitconfig"
as_owner sh -c "echo made-up > '$H/.claude/state/made-later.md'; echo made-up > '$H/made-later.txt'"
! can cat "$H/.claude/state/made-later.md" && ! can cat "$H/made-later.txt" && ok "agent cannot read files the owner makes after the install" || bad "agent can read a file made after the install"
! can ls "$H" && ok "agent cannot list the owner's home (walk only)" || bad "agent can list the owner's home"
! can ls "$H/.claude/state" && ok "agent cannot list ~/.claude/state (walk only)" || bad "agent can list ~/.claude/state"
! can cat "$H/repos/proj/readme.txt" && ok "agent cannot read the owner's repos (no grant on ~/repos)" || bad "agent can read the owner's repos"
! can sh -c "echo new > '$H/repos/proj/agent-made.txt'" && ok "agent cannot write in the owner's repos" || bad "agent can write in the owner's repos"
! can ls "$H/repos" && ok "agent cannot list the owner's repos" || bad "agent can list the owner's repos"
can sh -c "mkdir -p /home/afa-agent/repos/clone1 && echo new > /home/afa-agent/repos/clone1/agent-made.txt" && ok "agent can work in its own repos folder" || bad "agent cannot write in its own repos folder"
! as_owner cat /home/afa-agent/repos/clone1/agent-made.txt >/dev/null 2>&1 && ok "its own repos folder is the agent's alone (0700)" || bad "owner or others can read the agent's clone"
can sh -c "echo note > '$H/.claude/state/lanes/lane1/status.md'" && ok "agent can write in a lane folder" || bad "agent cannot write in a lane folder"
as_owner cat "$H/.claude/state/lanes/lane1/status.md" >/dev/null 2>&1 && ok "owner can read the lane file the agent wrote" || bad "owner cannot read the lane file"
can cat "$H/.claude/scripts/tool.py" && ok "agent can read scripts" || bad "agent cannot read scripts"
! can sh -c "echo x >> '$H/.claude/scripts/tool.py'" && ok "agent cannot change a script" || bad "agent can change a script"
! can sh -c "echo x > '$H/.claude/scripts/new.py'" && ok "agent cannot add a script" || bad "agent can add a script"
! can sh -c "echo x >> '$H/.claude/hooks/hook.py'" && ok "agent cannot change a hook" || bad "agent can change a hook"
[ -L /home/afa-agent/.claude/scripts ] && can cat /home/afa-agent/.claude/scripts/tool.py && ok "agent's ~/.claude/scripts link works" || bad "agent's link is broken"
can cat /home/afa-agent/.claude/state/lanes/lane1/report.md && ok "agent reaches a lane through its ~/.claude/state link" || bad "state link does not reach the lane"
[ "$(stat -c %a /home/afa-agent/.config/gh/hosts.yml 2>/dev/null)" = 600 ] && [ "$(stat -c %U /home/afa-agent/.config/gh/hosts.yml)" = afa-agent ] && ok "token file is 0600 and the agent's" || bad "token file perms"
[ -d /var/lib/afa/spool ] && [ -d /run/afa ] && [ -f /etc/tmpfiles.d/afa-agent.conf ] && ok "spool, /run/afa and the tmpfiles line exist" || bad "spool or run folder missing"
[ "$(stat -c %a "$H/.claude/state/lanes")" = 2775 ] || [ "$(stat -c %a "$H/.claude/state/lanes")" = 2755 ] || [ "$(stat -c %a "$H/.claude/state/lanes" | cut -c1)" = 2 ] \
  && ok "lanes folder is set-group-id" || bad "lanes folder is not set-group-id ($(stat -c %a "$H/.claude/state/lanes"))"

# the second run changes nothing
out=$(python3 -I "$S" --owner owner --no-docker --token-file /tmp/token 2>&1); expect_last "check after install" "AGENT ACCOUNT installed" "$out"
out=$(python3 -I "$S" --owner owner --no-docker --token-file /tmp/token --apply 2>&1); expect_last "second apply" "AGENT ACCOUNT installed; nothing to do" "$out"

# an upgrade from the earlier version, which granted the agent read-write on ~/repos (recursively and as a default): a re-run strips it
setfacl -R -m u:afa-agent:rwX "$H/repos"; chown afa-agent "$H/repos/proj/agent-planted.txt" 2>/dev/null || { echo planted > "$H/repos/proj/agent-planted.txt"; chown afa-agent "$H/repos/proj/agent-planted.txt"; }; setfacl -R -d -m u:afa-agent:rwX "$H/repos"
can cat "$H/repos/proj/readme.txt" && ok "(setup) the old grant is back and the agent reads repos" || bad "(setup) the old grant did not take"
out=$(python3 -I "$S" --owner owner --no-docker --token-file /tmp/token --apply 2>&1); case "$out" in *"AGENT ACCOUNT OK"*) ok "upgrade apply finished" ;; *) bad "upgrade apply"; printf '%s\n' "$out" | tail -8 ;; esac
case "$out" in *"WARNING: "*"belong to afa-agent"*) ok "the upgrade names the files the agent wrote under the owner's repos" ;; *) bad "no warning about agent-owned files"; printf '%s\n' "$out" | tail -6 ;; esac
! can cat "$H/repos/proj/readme.txt" && ok "after the upgrade the agent cannot read a file under the owner's repos" || bad "old grant still reads"
getfacl -R -p "$H/repos" 2>/dev/null | grep -E "^(default:)?user:afa-agent:" | sed 's/^default://' | cut -d: -f3 | grep -q "[rwx]" && bad "a read/write entry for the agent is left under repos" || ok "no read/write entry for the agent is left under repos"

# the owner's own access did not change
as_owner cat "$H/.ssh/id_made_up" >/dev/null && ok "owner still reads ~/.ssh" || bad "owner lost ~/.ssh"
[ "$(stat -c %a "$H/.ssh/id_made_up")" = 600 ] && ok "owner's key file mode untouched" || bad "key mode changed"

# the token never appears on a screen or in a backup
printf '%s\n' "$out" | grep -q madeUpToken && bad "token printed" || ok "token never printed"
grep -rq madeUpToken /root/afa-agent-account-backups 2>/dev/null && bad "token in the backup folder" || ok "token not in the backup folder"

# undo
UNDO="$FIRST_UNDO"
[ -f "$UNDO" ] && ok "undo.sh written" || bad "undo.sh missing"
[ "$(stat -c %a "$UNDO")" = 700 ] && ok "undo.sh is root-only" || bad "undo.sh mode"
bash "$UNDO" >/tmp/undo.out 2>&1; tail -1 /tmp/undo.out | grep -q undone && ok "undo ran" || { bad "undo did not finish"; tail -5 /tmp/undo.out; }
ls -d /root/afa-agent-account-backups/*/ | sed 's/^/  backup folder: /'; echo "  undo.sh used: $UNDO ($(wc -l < "$UNDO") lines)"; tail -4 /tmp/undo.out | sed 's/^/  undo said: /' 
id afa-agent >/dev/null 2>&1 && bad "undo left the account" || ok "undo removed the account"
getent group afa-work >/dev/null && bad "undo left the group" || ok "undo removed the group"
getfacl -p "$H/repos" 2>/dev/null | grep -q afa-agent && bad "undo left an ACL entry on repos" || ok "undo removed the ACL entries"
getfacl -p "$H" 2>/dev/null | grep -q afa-agent && bad "undo left an ACL entry on the home" || ok "undo removed the home ACL entry"
as_owner cat "$H/repos/proj/readme.txt" >/dev/null && ok "owner's files intact after undo" || bad "owner's files damaged"
[ -d /home/afa-agent ] && ok "agent's home folder kept by undo" || bad "agent's home folder removed"

# reinstall after undo works
out=$(python3 -I "$S" --owner owner --no-docker --apply 2>&1); case "$out" in *"AGENT ACCOUNT OK"*) ok "reinstall after undo" ;; *) bad "reinstall after undo"; printf '%s\n' "$out" | tail -8 ;; esac

echo "agent account docker proof: $pass passed, $failn failed"
[ "$failn" = 0 ]

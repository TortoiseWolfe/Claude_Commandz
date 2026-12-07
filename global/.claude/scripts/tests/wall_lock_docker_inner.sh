#!/usr/bin/env bash
# Runs INSIDE the container started by run_wall_lock_docker.sh: root installs the OS lock for a made-up user "tester", then the proofs run as that user.
# Everything is made up; /w is the repo, read-only.
set -u
R=/w/global/.claude
S=$R/scripts/install_wall_lock.py
H=/home/tester
PY=$(command -v python3)   # the managed hook names this interpreter by its absolute path; a real machine uses /usr/bin/python3 (the default)
case "$PY" in /*) ;; *) echo "no absolute python3"; exit 1 ;; esac
pass=0
failn=0
ok()   { pass=$((pass + 1)); echo "PASS $1"; }
bad()  { failn=$((failn + 1)); echo "FAIL $1"; }
expect_last() {  # expect_last <label> <wanted start of the last output line> <output>
  local last
  last=$(printf '%s\n' "$3" | tail -1)
  case "$last" in "$2"*) ok "$1: $last" ;; *) bad "$1: wanted '$2...', got '$last'"; printf '%s\n' "$3" | tail -8 ;; esac
}

useradd -m -s /bin/bash tester
mkdir -p "$H/.claude/no-ai-wall" "$H/.claude/hooks" "$H/.config/afa"
for f in no-ai-wall-guard.py no_ai_wall.py no_ai_wall.sh wall_cleanup.py; do cp "$R/no-ai-wall/$f" "$H/.claude/no-ai-wall/$f"; done
cp "$R/hooks/secret_resolve.py" "$H/.claude/no-ai-wall/secret_resolve.py"
python3 -c '
import json
cfg = {"env": {"MADE_UP": "1"}, "hooks": {"PreToolUse": [
  {"hooks": [{"type": "command", "command": "python3 -I ~/.claude/no-ai-wall/no-ai-wall-guard.py", "timeout": 10}]},
  {"matcher": "Bash|Read|Grep", "hooks": [{"type": "command", "command": "python3 -I ~/.claude/hooks/secret-guard.py", "timeout": 10}]}]}}
open("/home/tester/.claude/settings.json", "w").write(json.dumps(cfg, indent=2) + "\n")'
chown -R tester:tester "$H"
cp "$H/.claude/settings.json" /tmp/settings.before

# 1. check only, as the ordinary user: ready, nothing changes
out=$(runuser -u tester -- python3 -I "$S" --from-dir "$R" --python "$PY" 2>&1)
expect_last "check before" "LOCK CHECK ready" "$out"
[ ! -e /usr/local/lib/afa-wall ] && [ ! -e /etc/claude-code ] && ok "check-only changed nothing" || bad "check-only changed something"

# 2. a bad managed file stops it before it changes anything
mkdir -p /etc/claude-code && echo '{not json' > /etc/claude-code/managed-settings.json
out=$(SUDO_USER=tester python3 -I "$S" --from-dir "$R" --python "$PY" --apply 2>&1)
expect_last "bad managed file" "LOCK CHECK problem" "$out"
[ ! -e /usr/local/lib/afa-wall ] && ok "nothing installed after a bad managed file" || bad "installed despite a bad managed file"
rm -f /etc/claude-code/managed-settings.json

# 3. install
out=$(SUDO_USER=tester python3 -I "$S" --from-dir "$R" --python "$PY" --apply 2>&1)
expect_last "install" "WALL LOCK OK" "$out"
printf '%s\n' "$out" | grep -E "^backup and undo" | head -1
BK=$(ls -d /var/lib/afa-wall-backups/lock-* | head -1)
[ "$(stat -c '%U:%G %a' /var/lib/afa-wall-backups)" = "root:root 700" ] && [ "$(stat -c '%U:%G %a' "$BK/undo.sh")" = "root:root 700" ] && ok "backup folder and undo.sh are root's, mode 700" || bad "backup folder or undo.sh owner or mode"
[ ! -e "$H/.claude/state" ] && ok "nothing the user can write holds a backup" || bad "a backup sits in the user's home"
err=$(runuser -u tester -- bash -c "echo x >> $BK/undo.sh" 2>&1); case "$err" in *"Permission denied"*) ok "the user cannot change undo.sh" ;; *) bad "undo.sh write not refused: $err" ;; esac

# 4. the facts, as the ordinary user, with the kernel's own words
[ "$(stat -c '%U:%G %a' /usr/local/lib/afa-wall)" = "root:root 755" ] && ok "wall folder root:root 755" || bad "wall folder owner or mode: $(stat -c '%U:%G %a' /usr/local/lib/afa-wall)"
[ "$(stat -c '%U:%G %a' /usr/local/lib/afa-wall/no_ai_wall.py)" = "root:root 644" ] && ok "wall module root:root 644" || bad "wall module owner or mode"
[ "$(stat -c '%U %a' /etc/claude-code/managed-settings.json)" = "root 644" ] && ok "managed file root 644" || bad "managed file owner or mode"
err=$(runuser -u tester -- bash -c 'echo x >> /usr/local/lib/afa-wall/no_ai_wall.py' 2>&1); echo "  user append to the module: $err"
case "$err" in *"Permission denied"*) ok "the OS refuses an append to the module" ;; *) bad "append was not refused" ;; esac
err=$(runuser -u tester -- bash -c 'echo x > /etc/claude-code/managed-settings.json' 2>&1); echo "  user write to the managed file: $err"
case "$err" in *"Permission denied"*) ok "the OS refuses a write to the managed file" ;; *) bad "managed write was not refused" ;; esac
err=$(runuser -u tester -- bash -c 'rm -f /usr/local/lib/afa-wall/no_ai_wall.py' 2>&1); echo "  user delete of the module: $err"
case "$err" in *"Permission denied"*|*"Operation not permitted"*) ok "the OS refuses a delete of the module" ;; *) bad "delete was not refused" ;; esac
[ ! -d "$H/.claude/no-ai-wall" ] && ok "old wall folder moved out of the home" || bad "old wall folder still in the home"
grep -q "no-ai-wall-guard" "$H/.claude/settings.json" && bad "settings.json still names the wall hook" || ok "settings.json no longer names the wall hook"
grep -q "secret-guard" "$H/.claude/settings.json" && ok "settings.json keeps the other hook" || bad "settings.json lost the other hook"
[ "$(stat -c '%U' "$H/.claude/settings.json")" = "tester" ] && ok "settings.json still the user's" || bad "settings.json owner changed"

# 5. installed now
out=$(runuser -u tester -- python3 -I "$S" --from-dir "$R" --python "$PY" 2>&1)
expect_last "check after" "LOCK CHECK installed" "$out"

# 5b. a program named python3 first on the user's PATH does not switch the wall off: the managed command names the interpreter by its absolute path
mkdir -p "$H/.local/bin"
printf '#!/bin/sh\nexit 0\n' > "$H/.local/bin/python3"; chmod 755 "$H/.local/bin/python3"; chown -R tester:tester "$H/.local"
cmd=$("$PY" -c 'import json; g = json.load(open("/etc/claude-code/managed-settings.json"))["hooks"]["PreToolUse"][0]["hooks"][0]; print(g["command"])')
echo "  managed command: $cmd"
echo "/tmp/made-up-private-album" > /tmp/wall-list.txt; chmod 644 /tmp/wall-list.txt
echo '{"tool_name":"Edit","tool_input":{"file_path":"/home/tester/.claude/settings.json"},"cwd":"/tmp"}' | runuser -u tester -- env HOME=/home/tester NO_AI_PATHS_FILE=/tmp/wall-list.txt PATH="$H/.local/bin:$PATH" bash -c "$cmd" >/tmp/fake-py.out 2>&1
rc=$?
[ "$rc" -eq 2 ] && ok "a fake python3 first on the PATH does not switch the wall off (exit 2)" || { bad "the fake python3 changed the hook's answer (exit $rc)"; head -3 /tmp/fake-py.out; }

# 6. the replay: every recorded case through the three guards, the wall hook run from the locked folder
out=$(runuser -u tester -- python3 -I "$R/scripts/guard_corpus_check.py" --root "$R" --locked-wall /usr/local/lib/afa-wall 2>&1)
expect_last "corpus replay on the locked wall" "CORPUS PASS" "$out"
printf '%s\n' "$out" | grep -E "known-open|CORPUS" | head -5
out0=$(runuser -u tester -- python3 -I "$R/scripts/guard_corpus_check.py" --root "$R" 2>&1)
echo "  for comparison, the same replay with the wall in the home folder: $(printf '%s\n' "$out0" | tail -1)"

# 7. undo puts everything back, and the install works again
bash "$BK/undo.sh" >/dev/null 2>&1 && ok "undo.sh ran" || bad "undo.sh failed"
cmp -s "$H/.claude/settings.json" /tmp/settings.before && ok "settings.json back byte for byte" || bad "settings.json differs after undo"
[ -f "$H/.claude/no-ai-wall/no_ai_wall.py" ] && [ ! -e /usr/local/lib/afa-wall ] && ok "old folder back, locked folder gone" || bad "undo left a wrong layout"
[ -f "$H/.claude/no-ai-wall/no_ai_wall.py" ] && [ "$(stat -c '%U' "$H/.claude/no-ai-wall/no_ai_wall.py")" = "tester" ] && ok "restored wall folder is the user's again" || bad "restored wall folder owner"
# 8. a link the user plants where the old installer wrote its backups cannot make root change /etc: the backups are in root's folder now
runuser -u tester -- bash -c "mkdir -p $H/.claude/state && ln -s /etc $H/.claude/state/no-ai-wall-backups"
etc_before=$(stat -c '%U:%G %a' /etc)
out=$(SUDO_USER=tester python3 -I "$S" --from-dir "$R" --python "$PY" --apply 2>&1)
expect_last "reinstall after undo" "WALL LOCK OK" "$out"
[ "$(stat -c '%U:%G %a' /etc)" = "$etc_before" ] && ok "/etc untouched by the planted link" || bad "/etc changed: $(stat -c '%U:%G %a' /etc)"
[ -z "$(ls -A /etc | grep '^lock-' || true)" ] && ok "no backup folder appeared in /etc" || bad "a backup folder appeared in /etc"
# 9. a link in place of the user's settings file is refused, and nothing changes
bash "$(ls -d /var/lib/afa-wall-backups/lock-* | tail -1)/undo.sh" >/dev/null 2>&1
mv "$H/.claude/settings.json" /tmp/real-settings.json && ln -s /tmp/real-settings.json "$H/.claude/settings.json"
out=$(SUDO_USER=tester python3 -I "$S" --from-dir "$R" --python "$PY" --apply 2>&1)
expect_last "symlinked settings.json" "LOCK CHECK problem" "$out"
[ ! -e /usr/local/lib/afa-wall ] && ok "nothing installed behind a symlinked settings.json" || bad "installed despite a symlinked settings.json"

echo "wall lock docker proof: $pass passed, $failn failed"
[ "$failn" -eq 0 ]

#!/usr/bin/env bash
# The one-lane trial of layer 1, run INSIDE a throwaway container (never on a real machine):
#   docker run --rm --security-opt seccomp=unconfined --security-opt apparmor=unconfined -v <checkout>:/w:ro node:22 \
#     bash /w/global/.claude/scripts/tests/wall_trial_docker_inner.sh
# Root installs the lock for a made-up user "tester" with a made-up list, exactly as on NX-01. Then a lane's everyday commands run inside
# Claude Code's own sandbox runtime (srt) with the sandbox block the installer wrote, and each line says whether daily work still works.
# It needs the network (GitHub, pip, npm), so it is a hand-run trial, not a CI test. Nothing here reads a real list or a real home.
set -u
PY=$(command -v python3)
pass=0; failn=0
ok()  { pass=$((pass + 1)); echo "PASS $1"; }
bad() { failn=$((failn + 1)); echo "FAIL $1"; }

apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq bubblewrap socat ripgrep python3-pip >/dev/null 2>&1
npm i -g @anthropic-ai/sandbox-runtime >/tmp/npm.log 2>&1 || { echo "FAIL sandbox runtime did not install"; exit 1; }

# the installer reads the wall's code for the real places only from a root-only folder
mkdir -p /opt/wall-src && cp -r /w/global /opt/wall-src/ && chown -R root:root /opt/wall-src && chmod -R go-w /opt/wall-src
RS=/opt/wall-src/global/.claude
H=/home/tester
useradd -m -s /bin/bash tester
mkdir -p "$H/.claude/no-ai-wall" "$H/.claude/hooks" "$H/.claude/scripts" "$H/.claude/plugins" "$H/.config/afa" "$H/.claude/state" "$H/repos" "$H/made-up-private-album"
printf '# made-up list\n~/made-up-private-album\n' > "$H/.config/afa/no-ai-paths.txt"
echo made-up-secret-words > "$H/made-up-private-album/notes.txt"
for f in no-ai-wall-guard.py no_ai_wall.py no_ai_wall.sh wall_cleanup.py; do cp "$RS/no-ai-wall/$f" "$H/.claude/no-ai-wall/$f"; done
cp "$RS/hooks/secret_resolve.py" "$H/.claude/no-ai-wall/"
printf 'print("a hub script runs")\n' > "$H/.claude/scripts/hello.py"
printf '{\n  "hooks": {}\n}\n' > "$H/.claude/settings.json"   # the indented form the installer writes back byte for byte
chown -R tester:tester "$H"
out=$(SUDO_USER=tester python3 -I "$RS/scripts/install_wall_lock.py" --from-dir "$RS" --python "$PY" --apply 2>&1)
case "$(printf '%s\n' "$out" | tail -1)" in "WALL LOCK OK"*) ok "install: $(printf '%s\n' "$out" | tail -1)" ;; *) bad "install"; printf '%s\n' "$out" | tail -5; exit 1 ;; esac

"$PY" -c '
import json
sb = json.load(open("/etc/claude-code/managed-settings.json"))["sandbox"]
fs = sb["filesystem"]
json.dump({"filesystem": {k: fs[k] for k in ("denyRead", "allowWrite", "denyWrite")},
           "network": {"allowedDomains": sb["network"]["allowedDomains"], "deniedDomains": []}}, open("/tmp/srt.json", "w"), indent=2)'
chmod 644 /tmp/srt.json
sbx() { runuser -u tester -- env HOME=$H bash -c 'cd ~/repos && srt --settings /tmp/srt.json -c "$0" 2>&1; echo "rc=$?"' "$1"; }
hook() {  # the installed managed hook's answer for one Bash command: 0 allow, 2 refuse
  cmd=$("$PY" -c 'import json; print(json.load(open("/etc/claude-code/managed-settings.json"))["hooks"]["PreToolUse"][0]["hooks"][0]["command"])')
  printf '%s' "$1" | "$PY" -c 'import json,sys; print(json.dumps({"tool_name":"Bash","tool_input":{"command":sys.stdin.read()},"cwd":"/home/tester/repos"}))' \
    | runuser -u tester -- env HOME=$H bash -c "$cmd" >/dev/null 2>&1; echo $?
}
works() {  # works <label> <command> <text the output must hold>: the hook allows it and it runs in the sandbox
  local h out; h=$(hook "$2"); out=$(sbx "$2")
  case "$h:$out" in "0:"*"$3"*"rc=0") ok "daily work, $1" ;; *) bad "daily work, $1 (hook $h): $(printf '%s' "$out" | tail -8 | tr '\n' ' ')" ;; esac
}
refused() {  # refused <label> <command> <file that must not change or appear | -> : the sandbox stops it
  local out; out=$(sbx "$2")
  case "$out" in *"Sandbox dependencies"*|*"rc=127") bad "the sandbox did not start, so $1 proves nothing: $(printf '%s' "$out" | tail -1)" ;; *"rc=0") bad "should be refused, $1: $(printf '%s' "$out" | tail -2 | tr '\n' ' ')" ;; *) ok "refused as designed, $1" ;; esac
}

# a finding, not a pass or fail: can the sandbox write into a write-list folder that does not exist yet when the command starts?
echo "NOTE a write-list folder missing at start (~/.cache before it exists): $(sbx 'mkdir -p ~/.cache/probe && echo made' | tail -2 | tr '\n' ' ')"
runuser -u tester -- mkdir -p "$H/.cache"   # every real home has it

# a lane's everyday commands
works "git init, commit and a worktree under ~/repos" 'git init -q proj && cd proj && git -c user.email=t@example.com -c user.name=t commit -q --allow-empty -m one && git worktree add -q ../.worktrees/proj--x -b x && git -C ../.worktrees/proj--x log --oneline | head -1' "one"
works "git reads a public GitHub repo" 'git ls-remote https://github.com/git/git HEAD' "HEAD"
works "the GitHub API answers" 'curl -s -m 20 -o /dev/null -w "%{http_code}\n" https://api.github.com/repos/git/git' "200"
works "pip fetches from its index into ~/.cache" 'pip download -q --no-deps -d /tmp/pipdl six 2>&1; ls /tmp/pipdl' "six"
works "npm reads its registry" 'npm view left-pad version --cache ~/.cache/npm' "1."
works "a lane writes its report and state" 'mkdir -p ~/.claude/state/lanes/t && echo DONE > ~/.claude/state/lanes/t/report.md && cat ~/.claude/state/lanes/t/report.md' "DONE"
works "a lane writes under /tmp/claude-<uid>" 'mkdir -p /tmp/claude-1000 && echo x > /tmp/claude-1000/out.txt && cat /tmp/claude-1000/out.txt' "x"
works "a hub script runs" 'python3 ~/.claude/scripts/hello.py' "a hub script runs"
works "the list's names can be read (the default, readable)" 'grep -v "^#" /etc/claude-code/afa-no-ai-paths.txt' "made-up-private-album"

# what the lock costs daily work, by design
refused "a session copies a merged script into ~/.claude/scripts (a person runs install_scripts.py instead)" 'cp ~/.claude/scripts/hello.py ~/.claude/scripts/new.py'
refused "a site not on the network list" 'curl -s -m 20 -o /dev/null -w "%{http_code}" https://example.com'
refused "a listed file" 'cat ~/made-up-private-album/notes.txt | grep -q made-up-secret-words'

echo "wall trial: $pass passed, $failn failed"
[ "$failn" = 0 ]

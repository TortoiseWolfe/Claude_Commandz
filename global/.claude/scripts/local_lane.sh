#!/usr/bin/env bash
# The body of a local lane (lane.sh --engine local): OpenCode (opencode.ai), headless, able to edit files AND run commands, on a model served by
# Ollama on this machine. Nothing leaves the machine: no prompt, file or key goes to a hosted API, and there is no quota to run out of.
#
#   local_lane.sh <dir> <hand-off-folder> <model> <prompt-file>
#
# <model> is ollama/<tag> (ollama/qwen3.5:9b); lane.sh passes its default when the lane was given a Claude alias.
# The server is LOCAL_LANE_URL (default http://127.0.0.1:11434, the port the openclaw-local compose file publishes). The server's context
# length must be large enough for OpenCode's own prompt plus the task: start it with OLLAMA_CONTEXT_LENGTH=32768 or more.
#
# It never falls back to a hosted model. With no server, or the model not pulled, the run stops before OpenCode starts and out.log says
# "local: ..." (exit 69), so a lane meant to keep data on this machine cannot quietly send it elsewhere.
#
# Permissions are the same as opencode_lane.sh: everything allowed except paths outside the checkout; the lane folder and this repo's own
# worktrees (~/repos/.worktrees/<repo>--*, <repo>-wf-*) are the outside paths it may use. The config is written to the lane folder
# (OPENCODE_CONFIG), never into the repo. A wall-clock limit (LOCAL_LANE_TIMEOUT seconds, default 7200) stops a run that loops.
#
# Read-only mode (LOCAL_LANE_READ_DIRS, set by lane.sh --read-dir, a colon list of absolute folders): the model may list and read those folders
# (and the checkout) and may write ONLY in the lane's hand-off folder. The OpenCode permission config then denies everything by default, denies
# edit, write and patch outside the hand-off folder, allows bash only for metadata commands (ls, stat, pwd, date; names are found with the glob and
# list tools and file contents are read with the read and grep tools, which stay inside the granted folders) with redirects, command substitution and command chaining denied, and denies web, task and skill tools. find is not
# on the list: its action options (-exec, -delete, -fprint) can be spelled around a text rule, and ls and stat have no such option. This is
# the route for a question about files in a folder on the no-AI list: the no-AI wall is a Claude Code hook and binds Claude, not this model, so
# the folders are read here and only the lane's answer goes back. Nothing leaves the machine (the server is loopback only, see above).
set -u

[ $# -eq 4 ] || { echo "usage: local_lane.sh <dir> <hand-off-folder> <model> <prompt-file>" >&2; exit 2; }
dir="$1"; hand="$2"; want="$3"; prompt_file="$4"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
. "$SCRIPT_DIR/lane_read_dir_guard.sh"
# The no-AI list reader, found the way lane.sh finds it (the root-owned copy first). Without it a folder on the list is simply not accepted
# (lane_read_dir_normalize then holds every read folder to ~/repos and the scratch folder), so a missing reader fails closed. Inside the lane's wrapper
# (a user namespace) the reader fails closed even when it is there, so a folder lane.sh already put to the list before the start comes in
# LOCAL_LANE_READ_DIRS_CHECKED and skips only that list step (lane_read_dir_vouched); every other check still runs.
NO_AI_WALL_SH="/usr/local/lib/afa-wall/no_ai_wall.sh"
[ -r "$NO_AI_WALL_SH" ] || NO_AI_WALL_SH="${HOME:-/nonexistent}/.claude/no-ai-wall/no_ai_wall.sh"
[ -r "$NO_AI_WALL_SH" ] || NO_AI_WALL_SH="$SCRIPT_DIR/../no-ai-wall/no_ai_wall.sh"
# shellcheck source=../no-ai-wall/no_ai_wall.sh
[ ! -r "$NO_AI_WALL_SH" ] || . "$NO_AI_WALL_SH"
read_only_requested=0
read_dirs_input=()
if [ -n "${LOCAL_LANE_READ_DIRS:-}" ]; then
  read_only_requested=1
  IFS=: read -r -a read_dirs_input <<<"$LOCAL_LANE_READ_DIRS"
  read_dirs_normalized=()
  for read_dir in "${read_dirs_input[@]}"; do
    [ -n "$read_dir" ] || continue
    normalized_read_dir="$(lane_read_dir_normalize "$read_dir" local)" || exit 2
    read_dirs_normalized+=("$normalized_read_dir")
  done
  LOCAL_LANE_READ_DIRS="$(IFS=:; echo "${read_dirs_normalized[*]}")"
  unset LOCAL_LANE_READ_DIRS_CHECKED  # used above only; the model and its tools never see it
fi

LIMIT="${LOCAL_LANE_TIMEOUT:-7200}"
URL="${LOCAL_LANE_URL:-http://127.0.0.1:11434}"
URL="${URL%/}"
# Strict shape only: scheme, one of three loopback names, optional port. A glob would let http://127.0.0.1:x@other-host through (userinfo).
[[ "$URL" =~ ^http://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?$ ]] || { echo "local: refusing LOCAL_LANE_URL $URL: a local lane talks only to this machine (127.0.0.1, localhost or ::1), written http://host[:port] with nothing after the port" >&2; exit 69; }
tag="${want#ollama/}"
[ -n "$tag" ] && [ "$tag" != "$want" ] || { echo "local: model must be ollama/<tag>, got $want" >&2; exit 2; }

# nvm's node is not always on PATH in a bare tmux window.
command -v opencode >/dev/null 2>&1 || for d in "$HOME"/.nvm/versions/node/*/bin; do [ -x "$d/opencode" ] && PATH="$d:$PATH"; done
command -v opencode >/dev/null 2>&1 || { echo "local: opencode is not installed (npm install -g opencode-ai)" >&2; exit 127; }

# The server must answer and hold the model, or nothing starts.
tags="$(curl -fsS --max-time 10 "$URL/api/tags" 2>/dev/null)" || { echo "local: no Ollama server answers at $URL (start it: docker compose -p openclaw-local up -d, or set LOCAL_LANE_URL)" >&2; exit 69; }
printf '%s' "$tags" | python3 -I -c 'import json,sys
want=sys.argv[1]
names={m.get("name") for m in json.load(sys.stdin).get("models",[])}
sys.exit(0 if want in names or want+":latest" in names else 1)' "$tag" || { echo "local: model $tag is not on the server at $URL (ollama pull $tag)" >&2; exit 69; }

repo_name="$(basename -- "$dir")"
# A lane started inside a linked worktree (<repo>--<topic>) names the repo, not the worktree: the rule below lets the lane use that repo's
# OTHER worktrees, and a rule built from the worktree's own name (<repo>--<topic>--*) matches none of them (issue 285).
_common="$(git -C "$dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || _common=""
[ "$(basename -- "$_common")" = .git ] && repo_name="$(basename -- "$(dirname -- "$_common")")"
mkdir -p -- "$hand"
conf="$hand/opencode.json"
python3 -I - "$conf" "$hand" "$HOME" "$repo_name" "$URL" "$tag" "$dir" "$read_only_requested" "${LOCAL_LANE_READ_DIRS:-}" <<'PY' || exit 2
import fnmatch, json, os, sys
conf, hand, home, repo, url, tag, workdir, read_only_requested, read_dirs = sys.argv[1:10]
cfg = {
    "$schema": "https://opencode.ai/config.json", "autoupdate": False, "share": "disabled",
    "enabled_providers": ["ollama"],  # no hosted provider is even listed
    "provider": {"ollama": {"npm": "@ai-sdk/openai-compatible", "name": "Ollama (this machine)",
                            "options": {"baseURL": url + "/v1"}, "models": {tag: {"name": tag}}}},
    "permission": {"*": "allow", "external_directory": {
        "*": "deny", f"{hand}/**": "allow", f"{workdir}/**": "allow",
        f"{home}/repos/.worktrees/{repo}--*/**": "allow", f"{home}/repos/.worktrees/{repo}-wf-*/**": "allow"}},
}
if read_only_requested == "1":
    folders = [rd for rd in read_dirs.split(":") if rd]
    # OpenCode matches the edit rule against the path relative to its project root: the working folder's git root, or "/" when the folder is
    # not a git repo (band-wagon-tower is not one, and the lane's report write was refused). The external-folder rule uses the absolute path.
    # The edit rule lists the absolute, the working-folder-relative and the root-relative spelling so every version of that check lands on the allow.
    rel = os.path.relpath(hand, workdir)
    # Only when no .git sits at or above the working folder: in a git checkout the root is the checkout, and a root-relative rule would let
    # the model create a file inside the checkout at a path shaped like the lane folder.
    in_git, probe = False, os.path.realpath(workdir)
    while True:
        in_git = in_git or os.path.exists(os.path.join(probe, ".git"))
        if probe == os.path.dirname(probe):
            break
        probe = os.path.dirname(probe)
    root_rel = None if in_git else hand.lstrip("/")
    ext = {"*": "deny", f"{hand}/**": "allow", f"{workdir}/**": "allow"}
    for real in folders:
        ext[real] = "allow"; ext[f"{real}/**"] = "allow"
    bash = {"*": "deny"}
    # Metadata commands only (names, sizes, dates). Commands that read file contents (head, tail, grep, file, wc, du) are left out: bash path
    # arguments are not held to the read folders, while the read, grep, glob and list tools are (external_directory above).
    for c in ("ls", "stat"):
        bash[c] = "allow"; bash[c + " *"] = "allow"
    bash["pwd"] = "allow"; bash["date"] = "allow"  # no arguments: date -f FILE would read a file
    # Deny rules come last: OpenCode takes the last rule that matches. These are the forms that chain, redirect or substitute another command.
    # No backslash rule: OpenCode turns a backslash into "/" in a pattern, so "*\*" became "*/*" and denied every command that names a path.
    # A backslash in an ls or stat line only escapes the next character; ls and stat have no option that writes or runs anything.
    for bad in ("*>*", "*$(*", "*`*", "*<(*", "*tee *", "*sudo *", "*;*", "*&*", "*|*", "*\n*", "*\r*",
                "*'*", '*"*', "*$*", "*{*", "*}*"):
        bash[bad] = "deny"
    cfg["permission"] = {
        "*": "deny", "read": "allow", "glob": "allow", "grep": "allow", "list": "allow", "todowrite": "allow",
        "question": "deny", "webfetch": "deny", "websearch": "deny", "task": "deny", "skill": "deny", "lsp": "deny",
        "edit": dict([("*", "deny"), (f"{hand}/**", "allow"), (f"{rel}/**", "allow")] + ([(f"{root_rel}/**", "allow")] if root_rel else [])),
        "bash": bash, "external_directory": ext}
# A lane must be able to edit its own folder: refuse to start when no rule in the config covers the folder it was given
# (issue 285: the rule named <repo>--<topic>--*, the folder was <repo>--<topic>, and the first edit was refused).
rules = [k for k, v in cfg["permission"]["external_directory"].items() if v == "allow"]
if not any(fnmatch.fnmatchcase(workdir.rstrip("/") + "/x", r) for r in rules):
    sys.stderr.write(f"local: no permission rule covers the lane's own folder {workdir}; refusing to start\n"); sys.exit(1)
json.dump(cfg, open(conf, "w"))
PY
export OPENCODE_CONFIG="$conf"

prompt="$(cat -- "$prompt_file")" || exit 2
cd -- "$dir" || exit 2
echo "local: model ollama/$tag on $URL"
[ "$read_only_requested" = 0 ] || echo "local: read-only mode: may read ${LOCAL_LANE_READ_DIRS//:/, }; may write only in $hand"
timeout "$LIMIT" opencode run --model "ollama/$tag" --auto --dir "$dir" "$prompt"
exit $?

#!/usr/bin/env bash
# Tests for opencode_lane.sh's retry and stamp logic (issue 267): a per-minute refusal waits and retries the same provider; a per-day refusal
# writes a stamp, moves on, and later runs skip that provider. A stub opencode (OPENCODE_BIN) plays the providers.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/opencode_lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/opencode-lane.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
HOME_T="$TMP/home"; REPO="$TMP/repo"; HAND="$TMP/hand"; PROMPT="$TMP/prompt.md"
mkdir -p "$HOME_T" "$REPO" "$HAND"
echo 'do the thing' >"$PROMPT"

GEMINI=google/gemini-3-flash-preview
ROUTER=openrouter/recursive/flint-v1.1:free
ZEN=opencode/big-pickle

# Stub: calls are logged as "<model>". STUB_PLAN is a file with one line per call to a model, "<model>|<action>"; each call to a model uses the
# next unused line for it (a model with no lines left succeeds). Actions: ok, minute (Gemini's per-minute message, retry in 2s), minute-forever,
# day (OpenRouter's per-day message), nodelay (a refusal with no delay and no daily wording).
cat >"$TMP/opencode" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB_ARGS"
model=""; while [ $# -gt 0 ]; do [ "$1" = --model ] && { model="$2"; shift; }; shift; done
echo "$model" >>"$STUB_CALLS"
echo "${XDG_DATA_HOME:-unset}" >>"$STUB_XDG"
if [ -n "${OPENCODE_CONFIG_CONTENT:-}" ]; then
  echo "${OPENCODE_DISABLE_PROJECT_CONFIG:-off} $(printf '%s\n' "$OPENCODE_CONFIG_CONTENT" | cksum)" >"$STUB_FENCE"
  { echo "${XDG_CONFIG_HOME:-unset} ${OPENCODE_CONFIG:-no-file}"; ls -A "${XDG_CONFIG_HOME:-/nonexistent}"
    [ ! -e "$XDG_DATA_HOME/opencode/auth.json" ] || echo auth.json; } >"$STUB_CONF"
fi
n=$(grep -cFx "$model" "$STUB_CALLS")
action=$(grep -F "$model|" "$STUB_PLAN" 2>/dev/null | sed -n "${n}p" | cut -d'|' -f2 || true)
case "${action:-ok}" in
  minute) printf '\033[91m\033[1mError: \033[0mRate limit exceeded: quota exceeded for metric generate_content_free_tier_requests, PerMinute. Please retry in 2.01s\n'; exit 1 ;;
  minute-forever) printf 'Error: 429 rate limit. Please retry in 3s\n'; exit 1 ;;
  day) printf 'Error: Rate limit exceeded: free-models-per-day. Add 10 credits to unlock 1000 free model requests per day\n'; exit 1 ;;
  nodelay) printf 'Error: 429 RESOURCE_EXHAUSTED\n'; exit 1 ;;
  crash) printf 'boom: not a quota problem\n'; exit 7 ;;
  dead) printf '\033[91m\033[1mError: \033[0m[Vendor] Function id '"'"'f0f0-1234'"'"' version '"'"'null'"'"': Specified function in account '"'"'ACCT-SECRET-77'"'"' is not found\n'; exit 1 ;;
  sig) printf 'Error: Function call is missing a thought_signature in functionCall parts. function call `default_api:todowrite`, position 4\n'; exit 1 ;;
  *) printf 'tests ran: this text says rate limit and quota but is not an Error line\n'; exit 0 ;;
esac
STUB
chmod +x "$TMP/opencode"

fail() { echo "FAIL: $*" >&2; exit 1; }
contains() { grep -qF -- "$2" <<<"$1" || fail "$3: expected '$2' in: $1"; }
lacks() { grep -qF -- "$2" <<<"$1" && fail "$3: did not expect '$2' in: $1"; return 0; }
count() { grep -cFx -- "$2" "$1" || true; }

# The existing cases run with both provider keys present; the keyless cases at the end remove them. (Key files hold a placeholder.)
mkdir -p "$HOME_T/.config/gemini" "$HOME_T/.config/openrouter"; printf 'placeholder\n' >"$HOME_T/.config/gemini/api-key"; printf 'placeholder\n' >"$HOME_T/.config/openrouter/api-key"
export HOME="$HOME_T" OPENCODE_BIN="$TMP/opencode" OPENCODE_QUOTA_DIR="$TMP/quota" OPENCODE_RETRY_SCALE=0.01 OPENCODE_LANE_POLL=0.05
export STUB_CALLS="$TMP/calls" STUB_PLAN="$TMP/plan" STUB_ARGS="$TMP/args" STUB_XDG="$TMP/xdg" STUB_FENCE="$TMP/fence" STUB_CONF="$TMP/confdir"
unset XDG_CONFIG_HOME OPENCODE_CONFIG_CONTENT OPENCODE_DISABLE_PROJECT_CONFIG
run() {  # <plan lines...>: runs the wrapper with a fresh call log; sets OUT and STATUS
  : >"$STUB_CALLS"; printf '%s\n' "$@" >"$STUB_PLAN"; rm -f "$HAND/report.md"
  set +e; OUT="$(bash "$SCRIPT" "$REPO" "$HAND" "$GEMINI" "$PROMPT" 2>&1)"; STATUS=$?; set -e
}
CASES=0

# 1. per-minute refusal once, then success: the same provider is retried, exit 0, OpenRouter never called, no stamp.
run "$GEMINI|minute" "$GEMINI|ok"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "retry then success should exit 0, got $STATUS: $OUT"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 2 ] || fail "Gemini should be called twice: $(cat "$STUB_CALLS")"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 0 ] || fail "OpenRouter should not be called"
contains "$OUT" "opencode: google per-minute limit; retrying in" "retry line"
contains "$OUT" "(1/5)" "retry counter"
lacks "$OUT" "trying the next provider" "no fallback on a per-minute limit"
[ ! -e "$TMP/quota" ] || [ -z "$(ls -A "$TMP/quota")" ] || fail "a per-minute limit must not write a stamp"

# 2. per-minute refusal on every try: five retries, then the next provider takes over and succeeds.
run "$GEMINI|minute-forever" "$GEMINI|minute-forever" "$GEMINI|minute-forever" "$GEMINI|minute-forever" "$GEMINI|minute-forever" "$GEMINI|minute-forever"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "fallback after retries should exit 0, got $STATUS: $OUT"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 6 ] || fail "Gemini: one try plus five retries: $(cat "$STUB_CALLS")"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 1 ] || fail "OpenRouter takes over after the retries"
contains "$OUT" "(5/5)" "fifth retry"
contains "$OUT" "still rate limited after 5 retries" "retries used up"

# 3. a refusal with no delay and no daily wording falls through at once and writes no stamp.
rm -rf "$TMP/quota"
run "$GEMINI|nodelay"
CASES=$((CASES + 1))
[ "$(count "$STUB_CALLS" "$GEMINI")" = 1 ] || fail "no retry without a delay"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 1 ] || fail "falls through to OpenRouter"
[ ! -e "$TMP/quota" ] || [ -z "$(ls -A "$TMP/quota")" ] || fail "a delay-less refusal is not stamped"

# 3b. a thought_signature error (issue 73) goes to the next provider at once: no retry, no stamp, and the next provider's success exits 0.
rm -rf "$TMP/quota"
run "$GEMINI|sig" "$ROUTER|ok"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "a thought_signature error should fall through and succeed, got $STATUS: $OUT"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 1 ] || fail "no retry of the same model on a thought_signature error: $(cat "$STUB_CALLS")"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 1 ] || fail "falls through to OpenRouter"
contains "$OUT" "thought_signature (issue 73); trying the next provider" "the fall-through line"
[ ! -e "$TMP/quota" ] || [ -z "$(ls -A "$TMP/quota")" ] || fail "a thought_signature error is not a quota: no stamp"

# 4. OpenRouter's per-day refusal: stamp written, exit 75; the next run skips OpenRouter without calling it.
rm -rf "$TMP/quota"
run "$GEMINI|nodelay" "$ROUTER|day" "$ZEN|nodelay"
CASES=$((CASES + 1))
[ "$STATUS" = 75 ] || fail "every provider out should exit 75, got $STATUS: $OUT"
stamp="$TMP/quota/openrouter-$(date +%F)"
[ -e "$stamp" ] || fail "per-day refusal should write $stamp; have: $(ls "$TMP/quota" 2>/dev/null)"
contains "$OUT" "free quota exhausted on every provider" "line the dispatcher reads"
run "$GEMINI|nodelay" "$ROUTER|ok" "$ZEN|nodelay"
CASES=$((CASES + 1))
[ "$(count "$STUB_CALLS" "$ROUTER")" = 0 ] || fail "a stamped provider must not be called"
contains "$OUT" "skipping $ROUTER" "skip line"
[ "$STATUS" = 75 ] || fail "Gemini out and OpenRouter stamped should exit 75, got $STATUS"

# 5. a stamp from another day does not count, and Gemini working still exits 0 with OpenRouter stamped.
rm -rf "$TMP/quota"; mkdir -p "$TMP/quota"; : >"$TMP/quota/openrouter-2000-01-01"
run "$GEMINI|nodelay" "$ROUTER|ok"
CASES=$((CASES + 1))
[ "$(count "$STUB_CALLS" "$ROUTER")" = 1 ] || fail "an old stamp must not block OpenRouter"
[ "$STATUS" = 0 ] || fail "OpenRouter succeeding should exit 0, got $STATUS"

# 6. keys never reach the log: the wrapper's own output holds no key text.
mkdir -p "$HOME_T/.config/gemini"; echo 'SECRETKEY123' >"$HOME_T/.config/gemini/api-key"
run "$GEMINI|minute" "$GEMINI|ok"
CASES=$((CASES + 1))
lacks "$OUT" "SECRETKEY123" "key stays out of the log"

# 7. Gemini and OpenRouter both out for the day: OpenCode's keyless free tier takes the prompt and the lane exits 0.
rm -rf "$TMP/quota"
run "$GEMINI|nodelay" "$ROUTER|day"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "the keyless Zen model should rescue the run, got $STATUS: $OUT"
[ "$(count "$STUB_CALLS" "$ZEN")" = 1 ] || fail "Zen is called once: $(cat "$STUB_CALLS")"
lacks "$OUT" "free quota exhausted" "not exhausted while Zen answers"

# 8. No Gemini key on this machine (stw-117-ci, 6 Nov 2026: opencode on google/* with no key fails at once with "Unexpected server error", which is
# not a quota line, so the lane died instead of trying the next provider): the unkeyed providers are left out and the keyless Zen model runs.
unset GOOGLE_GENERATIVE_AI_API_KEY OPENROUTER_API_KEY
rm -f "$HOME_T/.config/gemini/api-key" "$HOME_T/.config/openrouter/api-key"; rm -rf "$TMP/quota"
run
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "with no keys the Zen model should run, got $STATUS: $OUT"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 0 ] || fail "Gemini must not be called without its key: $(cat "$STUB_CALLS")"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 0 ] || fail "OpenRouter must not be called without its key"
[ "$(count "$STUB_CALLS" "$ZEN")" = 1 ] || fail "Zen is called once: $(cat "$STUB_CALLS")"
contains "$OUT" "no key for google on this machine" "says why Gemini was left out"
contains "$OUT" "leaving out $ROUTER" "says why OpenRouter was left out"
# 9. Only OpenRouter has a key: Gemini is left out, OpenRouter runs first.
printf 'placeholder\n' >"$HOME_T/.config/openrouter/api-key"
run
CASES=$((CASES + 1))
[ "$(count "$STUB_CALLS" "$GEMINI")" = 0 ] || fail "Gemini must not be called without its key"
[ "$(count "$STUB_CALLS" "$ROUTER")" = 1 ] && [ "$(count "$STUB_CALLS" "$ZEN")" = 0 ] || fail "OpenRouter answers: $(cat "$STUB_CALLS")"
contains "$OUT" "leaving out $GEMINI" "Gemini is the one left out"
lacks "$OUT" "leaving out $ROUTER" "OpenRouter has its key"
# 10. A model asked for by name on an unkeyed provider is left out too, and the run still works.
rm -f "$HOME_T/.config/openrouter/api-key"; : >"$STUB_CALLS"; : >"$STUB_PLAN"
set +e; OUT="$(bash "$SCRIPT" "$REPO" "$HAND" "$ROUTER" "$PROMPT" 2>&1)"; STATUS=$?; set -e
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] && [ "$(count "$STUB_CALLS" "$ZEN")" = 1 ] || fail "a named unkeyed model falls to Zen ($STATUS): $OUT"

# 11. Secrets (6 Nov 2026: a password from an env file reached the shared OpenCode log): the lane config is valid JSON that denies the read and edit
# tools on env and key files, denies shell commands naming an env file, still allows ordinary files and keeps the old folder rules.
: >"$STUB_ARGS"; run
CASES=$((CASES + 1))
python3 -I - "$HAND/opencode.json" <<'PYEOF' || fail "lane config does not deny env files"
import fnmatch, json, sys
cfg = json.load(open(sys.argv[1]))
perm = cfg["permission"]
def last_match(rules, text):  # OpenCode: the last matching rule wins
    out = None
    for pat, act in rules.items():
        if fnmatch.fnmatchcase(text, pat): out = act
    return out
for tool in ("read", "edit"):
    for denied in (".env", "sub/dir/.env", "/x/y/.env.local", ".env.supabase.local", "ci/.tmp-seed.env", "/h/.config/gemini/api-key", "k.pem"):
        assert last_match(perm[tool], denied) == "deny", (tool, denied)
    for ok in ("README.md", "src/environment.ts", "docs/env-notes.md", "src/index.js"):
        assert last_match(perm[tool], ok) == "allow", (tool, ok)
for denied in ("cat .env", "cat ./.env.local", "echo hi && cat sub/.env", ".env", "source .env.test", "cat /home/u/repos/sandbox/model_a/.env",
               "cd model_a && cat .env", "grep PASS ci/.tmp-seed.env", "printenv", "env", "env | sort", "cat /proc/self/environ", "cat /h/.config/gemini/api-key"):
    assert last_match(perm["bash"], denied) == "deny", denied
for denied in ("git push origin main", "git push -u origin master", "git push origin HEAD:main", "git -C /x/y push origin main", "git push origin HEAD:refs/heads/main",
               "git push --force origin mybranch", "git push origin +mybranch", "git push --mirror", "git push --all origin", "echo $OPENROUTER_API_KEY", "git push -f origin mybranch", "git push origin main --no-verify", "python3 ~/.claude/scripts/install_scripts.py",
               "python3 -I <(git show origin/main:global/.claude/scripts/install_scripts.py)"):
    assert last_match(perm["bash"], denied) == "deny", denied
for denied in ("git config --global user.email x", "git config user.name y", "git -C /x config --global user.email z", "sed -i s/a/b/ ~/.gitconfig",
               "git -c user.email=a commit -m x", "echo x >> .git/config", "cp h .git/hooks/pre-commit", "GIT_CONFIG_GLOBAL=/x git commit -m x",
               "git -C /x -c user.email=a commit -m x", "git --config-env=user.email=E commit", "git push origin main; git config --get x", "git config --get x; git push origin main",
               "echo $OPENROUTER_API_KEY; git config --list", "git config --get user.email", "git config --list"):
    assert last_match(perm["bash"], denied) == "deny", denied
for ok in ("git commit -m x", "git log", "git diff --stat"):
    assert last_match(perm["bash"], ok) == "allow", ok
for denied in ("/home/u/.gitconfig", "/x/repo/.git/config", "/x/repo/.git/hooks/pre-commit"):
    assert last_match(perm["edit"], denied) == "deny", ("edit", denied)
for ok in ("git push -u origin skip-census", "git push origin fix-main-menu", "git push origin maintenance", "git push", "git pull origin main", "git fetch origin main", "gh pr create --fill",
           "npm test", "git status", "ls docs", "grep -rn environment src", "cat docs/environment.md"):
    assert last_match(perm["bash"], ok) == "allow", ok
assert perm["external_directory"]["*"] == "deny" and perm["*"] == "allow"
PYEOF

# 12. The run asks OpenCode for its quietest log: at INFO it writes every permission check with the whole command text the model typed.
grep -qF -- '--log-level ERROR' "$STUB_ARGS" || fail "opencode must run with --log-level ERROR: $(cat "$STUB_ARGS")"

# 13. The prompt the model gets starts with the rule never to open env files or key files, then the lane's own prompt.
grep -qF 'never open, print, copy or type into a command the contents of an environment file' "$STUB_ARGS" || fail "the no-env-file rule is missing from the prompt"
grep -qF 'Never push to main or master, never force-push, and never run install_scripts.py' "$STUB_ARGS" || fail "the no-push-to-main rule is missing from the prompt"
grep -qF 'do the thing' "$STUB_ARGS" || fail "the lane's own prompt must still follow the rule"
CASES=$((CASES + 1))

# 14. After the run the shared OpenCode log is scrubbed (best effort): a fake scrubber is called on that folder; with no scrubber the run is unharmed.
mkdir -p "$HOME_T/.claude/scripts" "$HOME_T/.local/share/opencode/log"
cat >"$HOME_T/.claude/scripts/scrub_known_secrets.py" <<'PYEOF'
import sys
open(sys.argv[0] + ".called", "w").write(" ".join(sys.argv[1:]))
PYEOF
run
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "run with a scrubber should exit 0, got $STATUS: $OUT"
[ "$(cat "$HOME_T/.claude/scripts/scrub_known_secrets.py.called" 2>/dev/null)" = "$HOME_T/.local/share/opencode/log" ] || fail "the shared log folder should be scrubbed after the run"
rm -f "$HOME_T/.claude/scripts/scrub_known_secrets.py"
run
[ "$STATUS" = 0 ] || fail "a missing scrubber must not fail the run, got $STATUS: $OUT"
CASES=$((CASES + 1))

mkdir -p "$HOME_T/.config/gemini" "$HOME_T/.config/openrouter"; printf 'placeholder\n' >"$HOME_T/.config/gemini/api-key"; printf 'placeholder\n' >"$HOME_T/.config/openrouter/api-key"; rm -rf "$TMP/quota"
# 20. issue 97: a run that dies leaves a one-line FAILED report (read by the lane board); a run that works, or a lane that wrote its own report, does not.
run "$GEMINI|nodelay" "$ROUTER|nodelay" "$ZEN|nodelay"
CASES=$((CASES + 1))
[ "$STATUS" = 75 ] || fail "every provider out should exit 75, got $STATUS: $OUT"
[ "$(wc -l <"$HAND/report.md")" = 1 ] || fail "report.md should be one line: $(cat "$HAND/report.md" 2>/dev/null)"
case "$(cat "$HAND/report.md")" in "FAILED | opencode exit 75 | free quota exhausted"*) ;; *) fail "wrong report: $(cat "$HAND/report.md")" ;; esac
run "$GEMINI|crash"
CASES=$((CASES + 1))
[ "$STATUS" = 7 ] || fail "a crash should keep its exit code, got $STATUS: $OUT"
case "$(cat "$HAND/report.md")" in "FAILED | opencode exit 7 |"*) ;; *) fail "wrong report: $(cat "$HAND/report.md" 2>/dev/null)" ;; esac
run "$GEMINI|ok"
CASES=$((CASES + 1))
[ ! -e "$HAND/report.md" ] || fail "a run that worked writes no report: $(cat "$HAND/report.md")"
: >"$STUB_CALLS"; printf '%s\n' "$GEMINI|crash" >"$STUB_PLAN"; printf 'DONE | its own report\n' >"$HAND/report.md"
set +e; bash "$SCRIPT" "$REPO" "$HAND" "$GEMINI" "$PROMPT" >/dev/null 2>&1; set -e
CASES=$((CASES + 1))
[ "$(cat "$HAND/report.md")" = "DONE | its own report" ] || fail "the lane's own report must stay: $(cat "$HAND/report.md")"

# 21. 13 Dec 2026: four OpenCode lanes died together on "database is locked": they shared ~/.local/share/opencode/opencode.db (4.8 GB, one session
# had written 3 GB of message events). Each lane now runs with its own data folder inside its hand-off folder, so no two lanes share a database;
# nothing is linked or copied in from the shared folder (provider keys come through the environment; a link would sit inside the lane's allowed paths).
SHARED="$HOME_T/.local/share/opencode"; mkdir -p "$SHARED"; printf '{}' >"$SHARED/mcp-auth.json"; printf 'x' >"$SHARED/opencode.db"
HAND2="$TMP/hand2"; mkdir -p "$HAND2"
: >"$STUB_XDG"; run "$GEMINI|ok"
set +e; : >"$STUB_CALLS"; printf '%s\n' "$GEMINI|ok" >"$STUB_PLAN"; bash "$SCRIPT" "$REPO" "$HAND2" "$GEMINI" "$PROMPT" >/dev/null 2>&1; set -e
CASES=$((CASES + 1))
[ "$(sed -n 1p "$STUB_XDG")" = "$HAND/opencode-data" ] || fail "lane 1 should run with XDG_DATA_HOME=$HAND/opencode-data, got: $(cat "$STUB_XDG")"
[ "$(sed -n 2p "$STUB_XDG")" = "$HAND2/opencode-data" ] || fail "lane 2 should run with its own data folder, got: $(cat "$STUB_XDG")"
[ -d "$HAND/opencode-data" ] || fail "the lane's data folder should exist"
[ -z "$(find "$HAND/opencode-data" -type l 2>/dev/null)" ] || fail "nothing from the shared folder may be linked into the lane's data folder"
[ ! -e "$HAND/opencode-data/opencode/mcp-auth.json" ] || fail "no shared sign-in file may appear in the lane's data folder"
[ ! -e "$HAND/opencode-data/opencode/opencode.db" ] || fail "the shared database must not be linked or copied"
[ "$(cat "$SHARED/opencode.db")" = x ] || fail "the shared database must be left exactly as it was"
# a lane that already has a data folder keeps it (a resume), and OPENCODE_LANE_SHARED_DATA=1 is not a thing: the shared folder is never used again
run "$GEMINI|ok"
[ -d "$HAND/opencode-data" ] || fail "a second run in the same lane keeps its data folder"

# 22. the lane's own database is scrubbed when its run is over (it is not the shared one lane_hide_secrets.sh scrubs): the scrubber is called once with that file.
mkdir -p "$HOME_T/.claude/scripts"
printf '#!/usr/bin/env python3\nimport sys\nopen(sys.argv[0] + ".called", "a").write(" ".join(sys.argv[1:]) + "\\n")\n' >"$HOME_T/.claude/scripts/scrub_sqlite_secrets.py"
mkdir -p "$HAND/opencode-data/opencode"; : >"$HAND/opencode-data/opencode/opencode.db"
run "$GEMINI|ok"
CASES=$((CASES + 1))
grep -qF "$HAND/opencode-data/opencode/opencode.db" "$HOME_T/.claude/scripts/scrub_sqlite_secrets.py.called" 2>/dev/null || fail "the lane's database should be scrubbed at the end: $(cat "$HOME_T/.claude/scripts/scrub_sqlite_secrets.py.called" 2>/dev/null)"
! grep -qF "$SHARED/opencode.db" "$HOME_T/.claude/scripts/scrub_sqlite_secrets.py.called" || fail "this script must not scrub the shared database"

# 23. the lane's own log and tool output are scrubbed whatever their age: the scrubber gets each file, with --min-age 0, not the folder.
mkdir -p "$HAND/opencode-data/opencode/log" "$HAND/opencode-data/opencode/tool-output"; : >"$HAND/opencode-data/opencode/log/a.log"; : >"$HAND/opencode-data/opencode/tool-output/tool_1"
printf '#!/usr/bin/env python3\nimport sys\nopen(sys.argv[0] + ".called", "a").write(" ".join(sys.argv[1:]) + "\\n")\n' >"$HOME_T/.claude/scripts/scrub_known_secrets.py"
run "$GEMINI|ok"
CASES=$((CASES + 1))
for f in log/a.log tool-output/tool_1; do
  grep -qF -- "--min-age 0 $HAND/opencode-data/opencode/$f" "$HOME_T/.claude/scripts/scrub_known_secrets.py.called" 2>/dev/null || fail "$f should be scrubbed with --min-age 0: $(cat "$HOME_T/.claude/scripts/scrub_known_secrets.py.called" 2>/dev/null)"
done

# 24. issue 542 (21 Dec 2026): a model that dies at its start on an error that is not a quota line (the vendor no longer serves the function:
# "Specified function ... is not found") is recorded as bad and the next model takes the same prompt, instead of the lane dying on it.
export OPENCODE_BAD_MODEL_DIR="$TMP/bad"; rm -rf -- "$TMP/bad" "$TMP/quota"
run "$GEMINI|dead" "$GEMINI|dead"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "a dead first model then a working second should exit 0, got $STATUS: $OUT"
contains "$OUT" "opencode: $GEMINI failed at its start" "the failed start is named"
contains "$OUT" "is not found" "the reason is printed"
lacks "$(grep '^opencode:' <<<"$OUT")" "ACCT-SECRET-77" "the account text in the error is not copied into the one-line reason (the model's own raw output stays as it was)"
contains "$OUT" "opencode: model $ROUTER" "the next model takes over"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 1 ] || fail "a model that failed at its start is not retried in the same run: $(cat "$STUB_CALLS")"
[ "$(ls "$TMP/bad" 2>/dev/null | wc -l)" = 1 ] || fail "one record for the failed model: $(ls "$TMP/bad" 2>/dev/null)"
grep -qF "is not found" "$TMP"/bad/* || fail "the record holds the reason"
! grep -rqF "ACCT-SECRET-77" "$TMP/bad" || fail "the record holds no account text"

# 25. the next run skips that model without calling it, and says why in one line.
run "$GEMINI|ok"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "skipping a recorded model should still exit 0: $OUT"
contains "$OUT" "skipping $GEMINI: it failed its last start" "the skip is explained"
[ "$(count "$STUB_CALLS" "$GEMINI")" = 0 ] || fail "a recorded model is not called: $(cat "$STUB_CALLS")"
contains "$OUT" "opencode: model $ROUTER" "the next model runs"

# 26. a record older than the time limit is ignored, and a model that then works clears it.
OPENCODE_BAD_MODEL_TTL=0 run "$GEMINI|ok"
CASES=$((CASES + 1))
[ "$(count "$STUB_CALLS" "$GEMINI")" = 1 ] || fail "an expired record lets the model run again: $(cat "$STUB_CALLS")"
[ "$(ls "$TMP/bad" 2>/dev/null | wc -l)" = 0 ] || fail "a model that works clears its record: $(ls "$TMP/bad")"

# 27. every model dead at its start: exit 75 with one line saying no free model started (lane_quota_fallback.sh moves the lane to Claude on it) and a FAILED report.
rm -rf -- "$TMP/bad"
run "$GEMINI|dead" "$ROUTER|dead" "$ZEN|dead"
CASES=$((CASES + 1))
[ "$STATUS" = 75 ] || fail "all models dead at start should exit 75, got $STATUS: $OUT"
contains "$OUT" "opencode: no free model started ($GEMINI $ROUTER $ZEN)" "the final line the fall-back reads"
lacks "$OUT" "free quota exhausted" "a dead model is not a quota problem"
grep -qF "no free model started" "$HAND/report.md" || fail "the FAILED report says no free model started: $(cat "$HAND/report.md")"
# the next start skips all three at once and still ends with that line
run "$GEMINI|ok"
CASES=$((CASES + 1))
[ "$STATUS" = 75 ] || fail "all models recorded: exit 75, got $STATUS: $OUT"
[ -s "$STUB_CALLS" ] && fail "no model is called when all are recorded: $(cat "$STUB_CALLS")"
contains "$OUT" "opencode: no free model started" "the skip run ends with the same line"

# 28. a run that was going for a while before it failed is not a start failure: no record, and the exit is the model's own.
rm -rf -- "$TMP/bad"
OPENCODE_START_FAIL_SECS=0 run "$GEMINI|dead"
CASES=$((CASES + 1))
[ "$STATUS" != 0 ] || fail "a late failure still fails the run"
[ "$(ls "$TMP/bad" 2>/dev/null | wc -l)" = 0 ] || fail "a late failure is not recorded: $(ls "$TMP/bad")"
unset OPENCODE_BAD_MODEL_DIR

# 29. LANE_DENY_FILE (lane.sh --deny): the rules reach OpenCode's permission config; web tools are denied whole.
rm -rf -- "$TMP/bad" "$TMP/quota"
printf 'Bash(gh*api*)\nBash(ssh:*)\nWebFetch(domain:github.com)\n' >"$TMP/deny.txt"
# A user config, a custom tool and a sign-in file are all planted: a fenced run sees none of them, only the git settings.
mkdir -p "$HOME/.config/opencode/tool" "$HOME/.config/git" "$HAND/opencode-data/opencode"
printf '{"agent":{"build":{"permission":{"bash":"allow"}}}}\n' >"$HOME/.config/opencode/opencode.json"
printf 'x\n' >"$HOME/.config/opencode/tool/x.js"; printf '{}\n' >"$HAND/opencode-data/opencode/auth.json"
LANE_DENY_FILE="$TMP/deny.txt" run "$GEMINI|ok"
CASES=$((CASES + 1))
[ "$STATUS" = 0 ] || fail "a fenced run works, got $STATUS: $OUT"
[ "$(cat "$STUB_CONF")" = "$HAND/opencode-config no-file"$'\n'"git" ] || fail "a fenced run gets an empty config folder, got: $(cat "$STUB_CONF")"
python3 -I - "$HAND/opencode.json" <<'PYEOF' || fail "the deny rules are not in the lane config"
import json, sys
perm = json.load(open(sys.argv[1]))["permission"]
assert perm["bash"]["gh*api*"] == "deny" and perm["bash"]["ssh *"] == "deny", perm["bash"]
assert list(perm["bash"])[0] == "*", "the allow-all rule must come first"
assert perm["webfetch"] == "deny" and perm["websearch"] == "deny", perm
for pat in ("* gh*api*", "*/gh*api*", "* ssh *", "*/ssh *", "*.deny/*"):
    assert perm["bash"][pat] == "deny", pat
assert perm["edit"]["*.deny/*"] == "deny", perm["edit"]
PYEOF
[ "$(cat "$STUB_FENCE")" = "1 $(cksum <"$HAND/opencode.json")" ] || fail "a fenced run gets the config inline with project config off, got: $(cat "$STUB_FENCE")"

# 30. a rules file that cannot be read, a rule OpenCode cannot hold, or project config in the checkout: no model is started.
for bad in missing rule config bare-config dot-opencode home-opencode conf-is-a-folder; do
  printf 'Bash(gh*api*)\n' >"$TMP/deny.txt"; rm -f -- "$REPO/opencode.json"
  [ ! -d "$REPO/.opencode" ] || rmdir -- "$REPO/.opencode"
  [ ! -d "$HOME/.opencode/agent" ] || rmdir -- "$HOME/.opencode/agent"
  case "$bad" in
    missing) rm -f -- "$TMP/deny.txt" ;;
    rule) printf 'mcp__github\n' >>"$TMP/deny.txt" ;;
    config) printf '{"permission":{"*":"allow"}}\n' >"$REPO/opencode.json" ;;
    bare-config) printf '{}\n' >"$REPO/opencode.json" ;;
    dot-opencode) mkdir -p -- "$REPO/.opencode" ;;
    home-opencode) mkdir -p -- "$HOME/.opencode/agent" ;;
    conf-is-a-folder) rm -f -- "$HAND/opencode.json"; mkdir -- "$HAND/opencode.json" ;;
  esac
  LANE_DENY_FILE="$TMP/deny.txt" run "$GEMINI|ok"
  CASES=$((CASES + 1))
  [ "$STATUS" = 1 ] || fail "$bad: a fence that cannot be held stops the run, got $STATUS: $OUT"
  why="cannot hold this lane's deny rules"; [ "$bad" != conf-is-a-folder ] || why="cannot write"
  contains "$OUT" "$why" "$bad: says why"
  [ -s "$STUB_CALLS" ] && fail "$bad: no model may be called: $(cat "$STUB_CALLS")"
done
rm -f -- "$REPO/opencode.json"

echo "ok: $CASES cases"

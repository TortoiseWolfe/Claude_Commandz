#!/usr/bin/env bash
# Console routing in lane.sh (17 Dec 2026). The Console worker key sat idle while the hub started every lane by hand on the subscription
# ("0 of 5 lanes working, the Console key unused"). A Claude lane that needs no connector now goes to --console --headless by itself when the
# Console probe answers, the same decision openclaw_dispatch.py makes for the lanes it starts. Proved here, on --dry-run, with a stand-in for the
# Console API on the closed room's private loopback (console_probe.py's CONSOLE_PROBE_LOCAL_PORT hook; a fake key; no real key, no real call):
#  - a no-connector Claude start is routed, and the window command is console_worker.sh with -p (headless);
#  - not routed: --interactive, a *-mail name, "Gmail" in the prompt, --connectors, --console or --headless given, AFA_CONSOLE_ROUTE=off or 0,
#    a probe that answers an error, a restart of a lane whose last row was on the subscription;
#  - routed again: a restart of a lane whose last row was already console;
#  - the probe answer is cached for 5 minutes in ~/.claude/state/console-probe-cache (a fresh "ok" is used with the server down, a fresh "no"
#    with the server up, a stale one is asked again); a --dry-run never writes the cache;
#  - --interactive with --headless is refused.
# And the gate on a per-use key (22 Dec 2026, console_gate.py): no cap, a cap already reached, co-op work and client-secret work never reach the
# Console; an explicit --console is refused; a --resume comes back on the subscription; console_worker.sh itself starts nothing without a cap.
# The words "Gmail" in the tools list lane.sh appends to a prompt do not give a lane the connectors.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"
unset AFA_CONSOLE_ROUTE AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER NO_AI_PATHS_FILE

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-console-route.XXXXXX")"
SRV_PID=
trap '[ -z "$SRV_PID" ] || kill "$SRV_PID" 2>/dev/null || true; rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; WORK="$HOME_T/repos/proj"; LANES="$HOME_T/.claude/state/lanes"; STATE="$HOME_T/.claude/state"
CACHE="$STATE/console-probe-cache"; INDEX="$LANES/index.tsv"
mkdir -p "$BIN" "$WORK" "$LANES" "$HOME_T/.config/afa" "$HOME_T/repos/hub" "$HOME_T/.claude/projects"
CAP="$HOME_T/.config/afa/console-daily-cap"
printf '10\n' >"$CAP"
printf '~/repos/some-client\n' >"$HOME_T/repos/hub/client-repos.txt"
printf '#!/usr/bin/env bash\ncase "$1" in has-session) exit 0 ;; esac\nexit 0\n' >"$BIN/tmux"; chmod +x "$BIN/tmux"

# The stand-in Console API: answers every POST with the status in $TMP/mode (200 by default, or any code), and says nothing else.
cat >"$TMP/fake_console.py" <<'PY'
import http.server, json, os, sys
mode_file, port_file = sys.argv[1], sys.argv[2]
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0); self.rfile.read(n)
        try: code = int(open(mode_file).read().strip() or 200)
        except OSError: code = 200
        body = json.dumps({"type": "message"} if code == 200 else {"error": {"message": "credit balance is too low"}}).encode()
        self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
s = http.server.HTTPServer(("127.0.0.1", 0), H)
open(port_file, "w").write(str(s.server_address[1]))
s.serve_forever()
PY
echo 200 >"$TMP/mode"
python3 -I "$TMP/fake_console.py" "$TMP/mode" "$TMP/port" &
SRV_PID=$!
for _ in $(seq 1 50); do [ -s "$TMP/port" ] && break; sleep 0.1; done
[ -s "$TMP/port" ] || { echo "not ok: the stand-in Console API did not start" >&2; exit 1; }
export ANTHROPIC_WORKER_KEY="test-key-not-real" CONSOLE_PROBE_LOCAL_PORT="$(cat "$TMP/port")"

# tmux send-keys shows the window command shell-escaped, so the headless flag reads: -p, a backslash-space, --model
HL='\ -p\ --model\ '
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: ${1:0:400})" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2; got: ${1:0:400})" ;; *) ok ;; esac; }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
routed() { has "$LAST_OUT" "routed to the Console key" "$1"; has "$LAST_OUT" "console_worker.sh" "$1 (window command)"; has "$LAST_OUT" "$HL" "$1 (headless)"; }
kept() { hasnt "$LAST_OUT" "routed to the Console key" "$1"; hasnt "$LAST_OUT" "console_worker.sh" "$1 (window command)"; }

P="$TMP/task.md"; printf 'Count the lines in README.md and report.\n' >"$P"
PM="$TMP/mail-task.md"; printf 'Read the Gmail thread about the invoice and summarize it.\n' >"$PM"

# 1. A no-connector Claude lane goes to the Console, headless, with a line that says so.
lane --dry-run auto-1 "$WORK" sonnet "$P"
[ "$LAST_RC" = 0 ] || fail "plain start exited $LAST_RC: $LAST_OUT"
routed "a no-connector lane is routed"
[ ! -e "$CACHE" ] || fail "a --dry-run wrote the probe cache"; ok

# 2. Not routed: --interactive, a -mail name, a Gmail prompt, --connectors.
lane --dry-run --interactive auto-2 "$WORK" sonnet "$P"; kept "--interactive stays on the subscription"
lane --dry-run auto-3-mail "$WORK" sonnet "$P"; kept "a -mail name stays on the subscription"
lane --dry-run auto-4 "$WORK" sonnet "$PM"; kept "a Gmail prompt stays on the subscription"
lane --dry-run --connectors auto-5 "$WORK" sonnet "$P"; kept "--connectors stays on the subscription"

# 3. The off switch: off and 0, in any case.
AFA_CONSOLE_ROUTE=off lane --dry-run auto-6 "$WORK" sonnet "$P"; kept "AFA_CONSOLE_ROUTE=off"
AFA_CONSOLE_ROUTE=0 lane --dry-run auto-7 "$WORK" sonnet "$P"; kept "AFA_CONSOLE_ROUTE=0"
AFA_CONSOLE_ROUTE=OFF lane --dry-run auto-8 "$WORK" sonnet "$P"; kept "AFA_CONSOLE_ROUTE=OFF"
AFA_CONSOLE_ROUTE=on lane --dry-run auto-9 "$WORK" sonnet "$P"; routed "AFA_CONSOLE_ROUTE=on is not the off switch"

# 4. Asked for by hand: no second note, the lane is the one the caller asked for.
lane --dry-run --console --headless auto-10 "$WORK" sonnet "$P"
hasnt "$LAST_OUT" "routed to the Console key" "an explicit --console --headless is not announced as routed"; has "$LAST_OUT" "$HL" "explicit --console --headless runs headless"
lane --dry-run --console auto-11 "$WORK" sonnet "$P"
hasnt "$LAST_OUT" "routed to the Console key" "--console alone is left alone"; hasnt "$LAST_OUT" "$HL" "--console alone stays a window"

# 5. A probe that answers an error does not route; the lane starts on the subscription.
echo 402 >"$TMP/mode"
lane --dry-run auto-12 "$WORK" sonnet "$P"; kept "a Console with no credit"
[ "$LAST_RC" = 0 ] || fail "the lane did not start on the subscription when the Console had no credit: $LAST_OUT"; ok
echo 200 >"$TMP/mode"

# 6. The probe answer is cached 5 minutes, in the state folder.
now="$(date +%s)"
mkdir -p "$STATE"
echo 500 >"$TMP/mode"; printf '%s 1\n' "$((now - 10))" >"$CACHE"
lane --dry-run auto-13 "$WORK" sonnet "$P"; routed "a fresh ok answer is used with the Console down"
echo 200 >"$TMP/mode"; printf '%s 0\n' "$((now - 10))" >"$CACHE"
lane --dry-run auto-14 "$WORK" sonnet "$P"; kept "a fresh no answer is used with the Console up"
echo 500 >"$TMP/mode"; printf '%s 1\n' "$((now - 400))" >"$CACHE"
lane --dry-run auto-15 "$WORK" sonnet "$P"; kept "a stale ok answer is asked again (the Console is down)"
echo 200 >"$TMP/mode"; printf '%s 0\n' "$((now - 400))" >"$CACHE"
lane --dry-run auto-16 "$WORK" sonnet "$P"; routed "a stale no answer is asked again (the Console is up)"
printf 'garbage\n' >"$CACHE"
lane --dry-run auto-17 "$WORK" sonnet "$P"; routed "a damaged cache is asked again"
rm -f "$CACHE"

# 7. A restart keeps the window of a lane that was on the subscription, and routes one that was already on the Console.
mkdir -p "$LANES/old-sub" "$LANES/old-con"
row() { printf '2026-12-16\t%s\t%s\tsonnet\t%s\t%s/prompt.md\t%s/report.md\t-\t1\t-\toff\t-\t-\t-\t-\t-\n' "$1" "$WORK" "$2" "$LANES/$1" "$LANES/$1"; }
{ row old-sub subscription; row old-con console; } >"$INDEX"
: >"$LANES/old-sub/prompt.md"; : >"$LANES/old-con/prompt.md"
lane --dry-run --restart old-con "$WORK" sonnet "$P"; kept "a restart with no record of its extra folders"
mkdir -p "$LANES/.deny"; : >"$LANES/.deny/old-sub.gate-dirs"; : >"$LANES/.deny/old-con.gate-dirs"
lane --dry-run --restart old-sub "$WORK" sonnet "$P"; kept "a restart of a subscription lane stays a window"
lane --dry-run --restart old-con "$WORK" sonnet "$P"; routed "a restart of a console lane is routed"
lane --dry-run --restart --interactive old-con "$WORK" sonnet "$P"; kept "--interactive wins on a restart too"

# 8. --interactive and --headless contradict.
lane --dry-run --console --headless --interactive auto-18 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "--interactive with --headless was accepted"; ok
has "$LAST_OUT" "--interactive and --headless contradict" "the refusal says why"

# 9. Another engine is never routed to the Console (it has no Console form).
lane --dry-run --engine opencode auto-19 "$WORK" sonnet "$P"
hasnt "$LAST_OUT" "routed to the Console key" "an opencode lane is not routed"

# 10. No cap: nothing goes to the Console, by any door.
rm -f "$CACHE" "$CAP"
lane --dry-run cap-1 "$WORK" sonnet "$P"; kept "with no daily cap"
[ "$LAST_RC" = 0 ] || fail "a lane with no cap did not start on the subscription: $LAST_OUT"; ok
has "$LAST_OUT" "not routed to the Console: no daily cap is set" "the reason is said"
lane --dry-run --console cap-2 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "--console started with no daily cap: $LAST_OUT"; ok
has "$LAST_OUT" "refusing --console: no daily cap is set" "the refusal says why"
lane --dry-run --console --headless cap-3 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "--console --headless started with no daily cap: $LAST_OUT"; ok
rid="00000000-0000-4000-8000-000000000001"
printf '2026-12-16\told-window\t%s\tsonnet\tconsole\t%s/prompt.md\t%s/report.md\t%s\t1\t-\toff\t-\t-\t-\t-\t-\n' "$WORK" "$LANES/old-con" "$LANES/old-con" "$rid" >>"$INDEX"
mkdir -p "$HOME_T/.claude/projects/-proj"; : >"$HOME_T/.claude/projects/-proj/$rid.jsonl"
mkdir -p "$LANES/.deny"; : >"$LANES/.deny/old-window.gate-dirs"
lane --dry-run --resume old-window
hasnt "$LAST_OUT" "console_worker.sh" "a resume with no cap stays off the Console"
has "$LAST_OUT" "resuming on the subscription, not the Console key: no daily cap is set" "the resume says why"
has "$LAST_OUT" "billing subscription" "the resume bills the subscription"
set +e; OUT="$(HOME="$HOME_T" bash "$(dirname "$SCRIPT")/console_worker.sh" "$WORK" 2>&1)"; RC=$?; set -e
[ "$RC" != 0 ] || fail "console_worker.sh started with no daily cap"; ok
has "$OUT" "no daily cap is set" "console_worker.sh says why"

# 11. The cap is reached: a priced reply on the key, stamped now, takes today's spend past a $1 cap.
printf '1\n' >"$CAP"
{ printf '{"type":"api-request-route","provider":"anthropic","credential":"key"}\n'
  printf '{"type":"assistant","timestamp":"%s","message":{"id":"m1","model":"claude-sonnet-5-6","usage":{"input_tokens":0,"output_tokens":200000}}}\n' "$(date -u +%FT%T.000Z)"
} >"$HOME_T/.claude/projects/-proj/spent.jsonl"
lane --dry-run cap-4 "$WORK" sonnet "$P"; kept "over the cap"
has "$LAST_OUT" "has reached the \$1.00 cap" "the reason names the cap"
lane --dry-run --console cap-5 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "--console started over the cap: $LAST_OUT"; ok
printf '10\n' >"$CAP"
lane --dry-run cap-6 "$WORK" sonnet "$P"; routed "under the cap again"

# 12. Co-op work and client-secret work never go there; client work with no secret may.
PC="$TMP/coop-task.md"; printf 'Fix the co-op member signup form.\n' >"$PC"
PS="$TMP/secret-task.md"; printf 'Rotate the API key for some-client.\n' >"$PS"
PK="$TMP/client-task.md"; printf 'Fix a typo on the some-client landing page.\n' >"$PK"
lane --dry-run coop-1 "$WORK" sonnet "$P"; kept "a co-op lane name"
lane --dry-run job-1 "$WORK" sonnet "$PC"; kept "a co-op prompt"
lane --dry-run --console job-2 "$WORK" sonnet "$PC"
[ "$LAST_RC" != 0 ] || fail "--console started co-op work: $LAST_OUT"; ok
has "$LAST_OUT" "co-op work" "the refusal says co-op"
lane --dry-run job-3 "$WORK" sonnet "$PS"; kept "a client secret"
lane --dry-run --console job-4 "$WORK" sonnet "$PS"
[ "$LAST_RC" != 0 ] || fail "--console started client-secret work: $LAST_OUT"; ok
lane --dry-run job-5 "$WORK" sonnet "$PK"; routed "client work with no secret"

# 13. The wall comes first: a listed folder is refused outright, cap set and Console up.
printf '%s\n' "$WORK" >"$TMP/no-ai.txt"
NO_AI_PATHS_FILE="$TMP/no-ai.txt" lane --dry-run walled-1 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "a listed folder started: $LAST_OUT"; ok
kept "a no-AI folder never reaches the Console"

# 14. The appended tools list and standing goal name Gmail; the job does not, so the lane needs no connector. Only the lines lane.sh really
# appends are passed over: the catalog's own tool lines and the two fixed sentences.
mkdir -p "$HOME_T/.claude/scripts"
TL='- /h/.claude/scripts/gmail_api.py | Stage Gmail drafts.'
printf '%s\n' "$TL" >"$HOME_T/.claude/scripts/TOOLS.md"
PT="$TMP/appended-task.md"
{ printf 'Count the lines in README.md.\n\n## Tools you already have for this job\n\n%s\n\n' "$TL"
  printf 'The full list is ~/.claude/scripts/TOOLS.md. Write a new helper only when nothing there fits.\n'; } >"$PT"
lane --dry-run tools-1 "$WORK" sonnet "$PT"; routed "words in the appended lines do not count"
has "$LAST_OUT" "connectors off" "and the lane gets no connectors"
printf '\n## Standing goal\nThen read the Gmail thread.\n' >>"$PT"
lane --dry-run tools-2 "$WORK" sonnet "$PT"; kept "a job written under one of those headings still counts"

# 15. A prompt that only mentions Gmail, Calendar or Drive is routed; one that signs in to them is not (Jonathan, 22 Dec 2026).
i=0
for text in 'Fix the typo and send no Gmail.' 'Do not read his calendar. Google Drive is not needed.' 'No browser you can drive does it.'; do
  i=$((i + 1)); PX="$TMP/mention-$i.md"; printf '%s\n' "$text" >"$PX"
  lane --dry-run "mention-$i" "$WORK" sonnet "$PX"; routed "only a mention: $text"
  has "$LAST_OUT" "connectors off" "and it gets no connectors: $text"
done
for text in 'Search Gmail for the receipt.' 'Check his calendar for open slots.' 'Upload the zip to Google Drive.'; do
  i=$((i + 1)); PX="$TMP/need-$i.md"; printf '%s\n' "$text" >"$PX"
  lane --dry-run "need-$i" "$WORK" sonnet "$PX"; kept "signs in: $text"
  has "$LAST_OUT" "connectors on" "and it gets the connectors: $text"
  lane --dry-run --console --headless "hand-$i" "$WORK" sonnet "$PX"
  [ "$LAST_RC" != 0 ] || fail "an explicit --console took a job that signs in: $text"; ok
done

# 16. Extra folders are held to the same rules as the main one: given now (--add-dir), or recorded on the lane's index row.
COOP_DIR="$HOME_T/repos/CD/cd-hubzilla"; CLIENT_DIR="$HOME_T/repos/some-client"; mkdir -p "$COOP_DIR" "$CLIENT_DIR"
PR="$TMP/rotate-task.md"; printf 'Rotate the API key.\n' >"$PR"
lane --dry-run extra-1 "$WORK" sonnet "$PR"; routed "a secret job with no client folder"
lane --dry-run --add-dir "$CLIENT_DIR" extra-2 "$WORK" sonnet "$PR"; kept "a client --add-dir on a secret job"
lane --dry-run --add-dir "$COOP_DIR" extra-3 "$WORK" sonnet "$P"; kept "a co-op --add-dir"
lane --dry-run --add-dir "$HOME_T/repos" extra-3b "$WORK" sonnet "$P"; kept "an --add-dir that holds every repo"
lane --dry-run --console --add-dir "$COOP_DIR" extra-4 "$WORK" sonnet "$P"
[ "$LAST_RC" != 0 ] || fail "--console started with a co-op --add-dir: $LAST_OUT"; ok
mkdir -p "$LANES/old-extra"; : >"$LANES/old-extra/prompt.md"
printf '2026-12-16\told-extra\t%s\tsonnet\tconsole\t%s/prompt.md\t%s/report.md\t-\t1\t-\toff\t-\t-\t-\t%s\t-\n' \
  "$WORK" "$LANES/old-extra" "$LANES/old-extra" "$COOP_DIR" >>"$INDEX"
mkdir -p "$LANES/.deny"; : >"$LANES/.deny/old-extra.gate-dirs"
lane --dry-run --restart old-extra "$WORK" sonnet "$P"; kept "a recorded co-op folder on a restart"
mkdir -p "$LANES/old-gate"; : >"$LANES/old-gate/prompt.md"; row old-gate console >>"$INDEX"; : >"$LANES/.deny/old-gate.gate-dirs"
lane --dry-run --restart old-gate "$WORK" sonnet "$P"; routed "a restart with no extra folders"
printf '%s\n' "$COOP_DIR" >"$LANES/.deny/old-gate.gate-dirs"
lane --dry-run --restart old-gate "$WORK" sonnet "$P"; kept "a co-op folder kept only in the folder record"

echo "ok: $checks checks"

#!/usr/bin/env bash
# Console routing in lane.sh (17 Dec 2026; by the weekly gauge since 21 Dec 2026). The Console worker key sat idle while the hub started every lane by hand on the subscription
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
# 21 Dec 2026 (Jonathan: "Use the weekly plan, not the paid Console key."): the automatic route reads the weekly gauge at lane start and uses the
# Console only when the current pace passes 95% before the reset. His five cases are in section 10: room in the week, a tight week, a stale
# gauge, just after a reset, and forcing a lane onto the Console. Sections 1 to 9 run with a tight week, so routing is possible there.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"
unset AFA_CONSOLE_ROUTE AFA_LANE AFA_LANE_NAME LANE_STATUS_INNER STATUSLINE_RATE_LIMITS_FILE AFA_ROUTE_TRAY

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-console-route.XXXXXX")"
SRV_PID=
trap '[ -z "$SRV_PID" ] || kill "$SRV_PID" 2>/dev/null || true; rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; WORK="$HOME_T/repos/proj"; LANES="$HOME_T/.claude/state/lanes"; STATE="$HOME_T/.claude/state"
CACHE="$STATE/console-probe-cache"; INDEX="$LANES/index.tsv"
mkdir -p "$BIN" "$WORK" "$LANES"
printf '#!/usr/bin/env bash\ncase "$1" in has-session) exit 0 ;; capture-pane) printf "ready\\n" ;; esac\nexit 0\n' >"$BIN/tmux"; chmod +x "$BIN/tmux"
# A stand-in for the Windows notification: it writes down what it was told.
TOLD="$TMP/told"
printf 'import sys\nopen("%s", "a").write(" | ".join(sys.argv[1:]) + "\\n")\n' "$TOLD" >"$TMP/tray.py"
export AFA_ROUTE_TRAY="$TMP/tray.py"
# gauge <used percent> <seconds since the reset> <seconds since the reading was saved>: the status line's weekly gauge file.
GAUGE="$HOME_T/.config/ledger/statusline-rate-limits.json"; HIGH="$STATE/console-route-gauge"
mkdir -p "$(dirname "$GAUGE")"
gauge() {
  local t; t="$(date +%s)"
  printf '{"version":1,"seven_day":{"used_percentage":%s,"resets_at":%s},"five_hour":{"used_percentage":null,"resets_at":null},"saved_at":%s}\n' \
    "$1" "$((t - $2 + 604800))" "$((t - $3))" >"$GAUGE"
  rm -f "$HIGH"
}
HOUR=3600; DAY=86400; HALF=302400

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

gauge 70 "$HALF" 60   # a tight week: 70% used half way through is a pace of 140%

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

# 10. The weekly gauge decides (21 Dec 2026). The probe answers and nothing is cached.
rm -f "$CACHE"; echo 200 >"$TMP/mode"
says() { has "$LAST_OUT" "$1" "$2"; }
quiet() { hasnt "$LAST_OUT" "TELL JONATHAN" "$1"; }

# 10a. Room in the week: the weekly plan, with the reason on one line.
gauge 30 "$HALF" 60
lane --dry-run room-1 "$WORK" sonnet "$P"; kept "room in the week stays on the weekly plan"; quiet "room in the week is not an alarm"
says "billing: weekly plan, because the week has room (30% used, on pace for 60%" "the start says weekly plan and why"
says "route.txt" "a dry run names the lane's row file"
[ ! -e "$HIGH" ] || fail "a --dry-run wrote the gauge memory"; ok

# 10b. A tight week: the Console, with the reason. 95% on the nose still counts as room.
gauge 70 "$HALF" 60
lane --dry-run tight-1 "$WORK" sonnet "$P"; routed "a tight week is routed"
says "billing: Console key, because the week is tight (70% used, on pace for 140%" "the start says Console key and why"
gauge 47.5 "$HALF" 60
lane --dry-run tight-2 "$WORK" sonnet "$P"; kept "a pace of exactly 95% is not passing 95%"
gauge 48 "$HALF" 60
lane --dry-run tight-3 "$WORK" sonnet "$P"; routed "a pace of 96% passes 95%"
echo 402 >"$TMP/mode"; gauge 70 "$HALF" 60; rm -f "$CACHE"
lane --dry-run tight-4 "$WORK" sonnet "$P"; kept "a tight week with no Console answer stays on the plan"
says "billing: weekly plan, because the Console did not answer" "the reason names the Console"
echo 200 >"$TMP/mode"; rm -f "$CACHE"

# 10c. A stale or unreadable gauge: the weekly plan, even though the figure says tight, and he is told. Stale is over 30 minutes.
gauge 70 "$HALF" 1860
lane --dry-run stale-1 "$WORK" sonnet "$P"; kept "a 31-minute-old reading is stale"
says "TELL JONATHAN" "a stale gauge is said out loud"; says "31 minutes old" "the age is named"
[ ! -e "$TOLD" ] || fail "a --dry-run sent a notification"; ok
gauge 70 "$HALF" 1500
lane --dry-run stale-2 "$WORK" sonnet "$P"; routed "a 25-minute-old reading is used"; quiet "a fresh reading is not an alarm"
rm -f "$GAUGE"
lane --dry-run stale-3 "$WORK" sonnet "$P"; kept "a missing gauge"; says "TELL JONATHAN" "a missing gauge is said out loud"
printf 'garbage\n' >"$GAUGE"
lane --dry-run stale-4 "$WORK" sonnet "$P"; kept "a damaged gauge"; says "TELL JONATHAN" "a damaged gauge is said out loud"
[ "$LAST_RC" = 0 ] || fail "a damaged gauge stopped the start: $LAST_OUT"; ok
gauge 70 "$((8 * DAY + DAY))" 60   # the reading still names a reset more than a day past
lane --dry-run stale-5 "$WORK" sonnet "$P"; kept "a reading from a week that is over"; says "TELL JONATHAN" "an old week is said out loud"

# 10d. Just after a reset: the first 24 hours stay on the weekly plan, however wild the pace looks.
gauge 5 "$((2 * HOUR))" 60
lane --dry-run fresh-1 "$WORK" sonnet "$P"; kept "2 hours after a reset"; quiet "the first day is not an alarm"
says "billing: weekly plan, because the reset was 2 hours ago" "the reason names the first day"
gauge 40 "$((23 * HOUR))" 60
lane --dry-run fresh-2 "$WORK" sonnet "$P"; kept "23 hours after a reset"
gauge 20 "$((25 * HOUR))" 60
lane --dry-run fresh-3 "$WORK" sonnet "$P"; routed "25 hours after a reset the pace counts"
gauge 96 "$((2 * HOUR))" 60
lane --dry-run fresh-4 "$WORK" sonnet "$P"; routed "a week already over 95% has no room, first day or not"
gauge 70 "$((7 * DAY + HOUR))" 60   # the reset passed an hour ago and no session has reported the new week yet
lane --dry-run fresh-5 "$WORK" sonnet "$P"; kept "last week's figure just after a reset"; quiet "that is not an alarm"

# 10e. He forces it: --console wins over a roomy week, a stale gauge and the first day.
gauge 5 "$((2 * HOUR))" 4000
lane --dry-run --console --headless force-1 "$WORK" sonnet "$P"
says "console_worker.sh" "--console goes to the Console"; says "billing: Console key, because --console was given" "and says so"; quiet "a forced lane does not read the gauge"
lane --dry-run --interactive keep-1 "$WORK" sonnet "$P"; says "billing: weekly plan, because --interactive was given" "--interactive says why"
AFA_CONSOLE_ROUTE=off lane --dry-run off-1 "$WORK" sonnet "$P"; says "billing: weekly plan, because AFA_CONSOLE_ROUTE turns the Console route off" "the off switch says why"
lane --dry-run keep-2-mail "$WORK" sonnet "$P"; says "billing: weekly plan, because it needs Gmail, Calendar or Drive" "a mail lane says why"
lane --dry-run --engine opencode other-1 "$WORK" sonnet "$P"; hasnt "$LAST_OUT" "billing:" "another engine uses neither, so no line"

# 10f. A quiet session can rewrite an older, lower figure; the week's use only rises, so the highest seen since the reset counts.
gauge 70 "$HALF" 60
printf '%s 80\n' "$(($(date +%s) - HALF + 604800))" >"$HIGH"
printf '{"seven_day":{"used_percentage":30,"resets_at":%s},"saved_at":%s}\n' "$(($(date +%s) - HALF + 604800))" "$(date +%s)" >"$GAUGE"
lane --dry-run high-1 "$WORK" sonnet "$P"; routed "a lower figure does not undo a higher one"; says "80% used" "the higher figure is named"
printf '{"seven_day":{"used_percentage":10,"resets_at":%s},"saved_at":%s}\n' "$(($(date +%s) - 2 * DAY + 604800))" "$(date +%s)" >"$GAUGE"
lane --dry-run high-2 "$WORK" sonnet "$P"; kept "a new week forgets last week's high"

# 11. A real start writes the line beside the lane's report, tells him about a stale gauge, and lane.sh --status shows the line.
route_of() { cat "$LANES/"*"-$1/route.txt" 2>/dev/null || true; }
rm -f "$INDEX" "$CACHE" "$TOLD"
gauge 70 "$HALF" 4000
lane real-stale "$WORK" sonnet "$P"
[ "$LAST_RC" = 0 ] || fail "a real start exited $LAST_RC: $LAST_OUT"; ok
has "$(route_of real-stale)" "billing: weekly plan, because the weekly gauge is stale" "the row file says weekly plan and why"
[ "$(route_of real-stale | wc -l)" = 1 ] || fail "route.txt is not one line: $(route_of real-stale)"; ok
has "$(cat "$TOLD" 2>/dev/null || true)" "notify" "a stale gauge sends the notification"
has "$(cat "$TOLD" 2>/dev/null || true)" "real-stale" "the notification names the lane"
[ "$(cut -f5 "$INDEX" | tail -n 1)" = subscription ] || fail "the index row is not subscription: $(cat "$INDEX")"; ok
gauge 70 "$HALF" 60
lane real-tight "$WORK" sonnet "$P"
[ "$LAST_RC" = 0 ] || fail "a real start exited $LAST_RC: $LAST_OUT"; ok
has "$(route_of real-tight)" "billing: Console key, because the week is tight" "the row file says Console key and why"
[ -s "$HIGH" ] || fail "a real start did not remember the gauge figure"; ok

echo "ok: $checks checks"

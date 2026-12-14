#!/usr/bin/env bash
# Tests for lane.sh --skills-keep (13 Dec 2026: Jonathan said yes to design lanes keeping the artifact-design skill, which every lane switches
# off through LANE_BUILTIN_SKILLS_OFF). The option names skills one lane keeps in its listing; they are kept one name per line in
# $LANES/.skills/<lane folder>.txt (hub-owned, outside the lane's writable folder) so --resume and --restart keep them with no flag.
# A fake HOME and a fake tmux that logs what is typed hold everything; lane names are made up.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"
export AFA_ENGINES_AVAILABLE="*"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/lane.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/lane-skills.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
BIN="$TMP/bin"; HOME_T="$TMP/home"; LANES="$HOME_T/.claude/state/lanes"; WORK="$HOME_T/repos/proj"
mkdir -p "$BIN" "$WORK" "$LANES"
cat >"$BIN/tmux" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  has-session) exit 0 ;;
  list-windows) [ -n "${FAKE_WINDOWS:-}" ] && printf '%s\n' $FAKE_WINDOWS; exit 0 ;;
  capture-pane) printf 'ready\n' ;;
  send-keys) [ "${5:-}" = Enter ] && printf "%s\n" "${4:-}" >>"$FAKE_KEYS" || true ;;
esac
exit 0
STUB
printf '#!/usr/bin/env bash\nexit 0\n' >"$BIN/sleep"
chmod +x "$BIN/tmux" "$BIN/sleep"
KEYS="$TMP/keys.log"; : >"$KEYS"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
lane() { set +e; LAST_OUT="$(HOME="$HOME_T" PATH="$BIN:$PATH" FAKE_KEYS="$KEYS" bash "$SCRIPT" "$@" 2>&1)"; LAST_RC=$?; set -e; }
last_cmd() { tail -n 1 "$KEYS"; }
has() { case "$1" in *"$2"*) ok ;; *) fail "$3 (missing: $2; got: $1)" ;; esac; }
hasnt() { case "$1" in *"$2"*) fail "$3 (unexpected: $2)" ;; *) ok ;; esac; }
DAY="$(date +%F)"
printf 'Mission one.\n' >"$TMP/p1.md"
# a skill folder of the lane's claude home that no lane keeps, so the keep list has something to act on besides the built-ins
mkdir -p "$HOME_T/.claude/skills/zz-other-skill"; : >"$HOME_T/.claude/skills/zz-other-skill/SKILL.md"

# 1. A plain start: the built-in design skill is off, as before.
lane plain "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a plain start works ($LAST_OUT)"; ok
has "$(last_cmd)" 'artifact-design\":\"off' "a lane that did not ask has artifact-design off"
[ ! -e "$LANES/.skills/$DAY-plain.txt" ] || fail "a plain start writes no skills file"; ok

# 2. --skills-keep artifact-design: that skill is not switched off, every other one still is; the file holds one name per line.
lane --skills-keep artifact-design dsn "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 0 ] || fail "a start with --skills-keep works ($LAST_OUT)"; ok
c="$(last_cmd)"
hasnt "$c" 'artifact-design\":\"off' "the kept skill is not switched off"
has "$c" 'artifact-diagramming\":\"off' "a skill that was not named stays off"
has "$c" 'zz-other-skill\":\"off' "a folder skill that was not named stays off"
has "$c" 'dataviz\":\"off' "another built-in skill stays off"
[ "$(cat "$LANES/.skills/$DAY-dsn.txt")" = artifact-design ] || fail "the skills file holds the name"; ok
[ ! -e "$LANES/$DAY-dsn/skills-keep.txt" ] || fail "no skills file sits in the lane's own folder"; ok

# 3. A comma list keeps each name, one line each; the list replaces an earlier one.
lane --skills-keep artifact-design,dataviz two "$WORK" sonnet "$TMP/p1.md"
c="$(last_cmd)"
hasnt "$c" 'artifact-design\":\"off' "the first of two kept skills is on"
hasnt "$c" 'dataviz\":\"off' "the second of two kept skills is on"
[ "$(cat "$LANES/.skills/$DAY-two.txt")" = "$(printf 'artifact-design\ndataviz')" ] || fail "the file holds one name per line"; ok

# 4. --resume and --restart (no option given) keep the skills; the other lane is untouched.
awk -F'\t' -v OFS='\t' '$2 == "dsn" { $8 = "sess-dsn" } { print }' "$LANES/index.tsv" >"$TMP/index.new" && mv "$TMP/index.new" "$LANES/index.tsv"
lane --resume dsn
[ "$LAST_RC" = 0 ] || fail "resume works ($LAST_OUT)"; ok
hasnt "$(last_cmd)" 'artifact-design\":\"off' "a resume keeps the skill"
has "$(last_cmd)" 'artifact-diagramming\":\"off' "a resume still switches the others off"
lane --restart dsn "$WORK" sonnet "$TMP/p1.md"
hasnt "$(last_cmd)" 'artifact-design\":\"off' "a restart keeps the skill"
lane --restart plain "$WORK" sonnet "$TMP/p1.md"
has "$(last_cmd)" 'artifact-design\":\"off' "a restart of a lane that never asked keeps it off"

# 5. A tampered file: a line that is not a skill name is ignored with a warning; the good name still counts, nothing else opens.
awk -F'\t' -v OFS='\t' '$2 == "dsn" { $8 = "sess-dsn" } { print }' "$LANES/index.tsv" >"$TMP/index.new" && mv "$TMP/index.new" "$LANES/index.tsv"
printf 'artifact-design\nx"; rm -rf\n' >"$LANES/.skills/$DAY-dsn.txt"
lane --resume dsn
has "$LAST_OUT" "not a skill name" "a bad line in the skills file is reported"
hasnt "$(last_cmd)" 'artifact-design\":\"off' "the good line still counts"
hasnt "$(last_cmd)" 'rm -rf' "the bad line reaches no command"
printf 'artifact-design\n' >"$LANES/.skills/$DAY-dsn.txt"

# 6. --skills-keep none removes the list: the skill is off again.
awk -F'\t' -v OFS='\t' '$2 == "dsn" { $8 = "sess-dsn" } { print }' "$LANES/index.tsv" >"$TMP/index.new" && mv "$TMP/index.new" "$LANES/index.tsv"
lane --skills-keep none --resume dsn
[ "$LAST_RC" = 0 ] || fail "none works ($LAST_OUT)"; ok
has "$(last_cmd)" 'artifact-design\":\"off' "none switches the skill off again"
[ ! -e "$LANES/.skills/$DAY-dsn.txt" ] || fail "none removes the skills file"; ok

# 7. Bad names and wrong modes are refused.
lane --skills-keep 'a b' bad "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "needs skill names" "a name with a space is refused"
lane --skills-keep 'a,,b' bad "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] || fail "an empty name in the list is refused"; ok
lane --engine codex --skills-keep artifact-design bad "$WORK" sonnet "$TMP/p1.md"
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "only applies to Claude lanes" "other engines refuse --skills-keep"
lane --skills-keep artifact-design --status
[ "$LAST_RC" = 1 ] && has "$LAST_OUT" "only applies when starting or resuming" "--skills-keep with --status is refused"

lane --dry-run dry2 "$WORK" sonnet "$TMP/p1.md"
has "$LAST_OUT" 'artifact-design' "a dry run without the option still lists the skill off"
# 8. A dry run shows the keep and writes no file.
lane --dry-run --skills-keep artifact-design dry "$WORK" sonnet "$TMP/p1.md"
has "$LAST_OUT" 'artifact-diagramming' "the dry run shows the settings (so the next check is not empty)"
hasnt "$LAST_OUT" 'artifact-design' "the dry run shows the skill kept (not in the off list)"
[ ! -e "$LANES/.skills/$DAY-dry.txt" ] || fail "a dry run writes no skills file"; ok

# 9. The lane cannot edit the skills file: the shared-folder Edit rules name the folder.
has "$(cat "$KEYS")" ".claude/state/lanes/.skills/" "the Edit deny rules cover the skills folder"

echo "ok: $checks checks"

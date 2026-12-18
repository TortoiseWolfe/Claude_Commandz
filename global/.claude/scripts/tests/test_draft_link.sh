#!/usr/bin/env bash
# Tests for draft_link.sh. Stands in gmail_api.py and clip_put.sh with controlled outputs; nothing here reaches Gmail or Windows.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/draft_link.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/draft-link.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; exit 1; }
ok() { checks=$((checks + 1)); }

# stand-in gmail_api.py that returns a valid draft with DRAFT label
cat >"$TMP/gmail_api.good" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw)
    echo "draftId: r-6132775140525203382"
    echo "messageId: 1a25c87d0a70281f"
    echo "threadId: THREAD123"
    echo "labels: DRAFT,INBOX"
    ;;
  whoami)
    echo "jonathan@example.com"
    ;;
  *)
    echo "unknown command: $*" >&2
    exit 1
    ;;
esac
STUB

# stand-in gmail_api.py that returns a draft without DRAFT label
cat >"$TMP/gmail_api.no_draft_label" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw)
    echo "draftId: r-6132775140525203382"
    echo "messageId: 1a25c87d0a70281f"
    echo "threadId: THREAD123"
    echo "labels: SENT,INBOX"
    ;;
  whoami)
    echo "jonathan@example.com"
    ;;
  *)
    echo "unknown command: $*" >&2
    exit 1
    ;;
esac
STUB

# stand-in gmail_api.py that fails to read the draft
cat >"$TMP/gmail_api.fail" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw)
    echo "gmail_api: draft not found" >&2
    exit 1
    ;;
  whoami)
    echo "jonathan@example.com"
    ;;
  *)
    echo "unknown command: $*" >&2
    exit 1
    ;;
esac
STUB

# stand-in gmail_api.py that returns no messageId
cat >"$TMP/gmail_api.no_message_id" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw)
    echo "draftId: r-6132775140525203382"
    echo "threadId: THREAD123"
    echo "labels: DRAFT,INBOX"
    ;;
  whoami)
    echo "jonathan@example.com"
    ;;
  *)
    echo "unknown command: $*" >&2
    exit 1
    ;;
esac
STUB

# stand-in gmail_api.py that fails whoami
cat >"$TMP/gmail_api.whoami_fail" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw)
    echo "draftId: r-6132775140525203382"
    echo "messageId: 1a25c87d0a70281f"
    echo "threadId: THREAD123"
    echo "labels: DRAFT,INBOX"
    ;;
  whoami)
    echo "gmail_api: cannot reach Gmail" >&2
    exit 1
    ;;
  *)
    echo "unknown command: $*" >&2
    exit 1
    ;;
esac
STUB

# stand-in clip_put.sh that succeeds
cat >"$TMP/clip_put.good" <<'STUB'
#!/usr/bin/env bash
echo "CLIPBOARD OK https://mail.google.com/mail/?authuser=jonathan%40example.com#drafts?compose=1a25c87d0a70281f"
exit 0
STUB

# stand-in clip_put.sh that fails
cat >"$TMP/clip_put.fail" <<'STUB'
#!/usr/bin/env bash
echo "clip_put.sh: the clipboard does not hold the text after setting it" >&2
exit 2
STUB

chmod +x "$TMP"/gmail_api.* "$TMP"/clip_put.*

# the script has no override variables: each run uses a copy whose GMAIL_RUN and CLIP_PUT lines name the stand-ins
run() {
    set +e
    sed -e "s|^GMAIL_RUN=.*|GMAIL_RUN=(bash '$1')|" -e "s|^CLIP_PUT=.*|CLIP_PUT='$2'|" "$SCRIPT" >"$TMP/draft_link.copy.sh"
    LAST_OUT="$(bash "$TMP/draft_link.copy.sh" "${@:3}" 2>"$TMP/err")"; LAST_RC=$?
    LAST_ERR="$(cat "$TMP/err")"
    set -e
}

# success case: valid draft with DRAFT label, whoami works, clip_put works
run "$TMP/gmail_api.good" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 0 ] || fail "valid draft exits 0, got $LAST_RC (err: $LAST_ERR)"; ok
[ "$LAST_OUT" = "https://mail.google.com/mail/?authuser=jonathan@example.com#drafts?compose=1a25c87d0a70281f" ] || fail "stdout is the correct link: $LAST_OUT"; ok
case "$LAST_ERR" in *CLIPBOARD\ OK*) ok ;; *) fail "clip_put success message on stderr: $LAST_ERR" ;; esac

# draft without DRAFT label: exit 2
run "$TMP/gmail_api.no_draft_label" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 2 ] || fail "draft without DRAFT label exits 2, got $LAST_RC"; ok
case "$LAST_ERR" in *not\ labelled\ DRAFT*) ok ;; *) fail "stderr says not DRAFT: $LAST_ERR" ;; esac

# draft read fails: exit 2
run "$TMP/gmail_api.fail" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 2 ] || fail "unreadable draft exits 2, got $LAST_RC"; ok
case "$LAST_ERR" in *cannot\ read\ draft*) ok ;; *) fail "stderr says cannot read: $LAST_ERR" ;; esac

# draft has no messageId: exit 2
run "$TMP/gmail_api.no_message_id" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 2 ] || fail "draft without messageId exits 2, got $LAST_RC"; ok
case "$LAST_ERR" in *no\ messageId*) ok ;; *) fail "stderr says no messageId: $LAST_ERR" ;; esac

# whoami fails: exit 3
run "$TMP/gmail_api.whoami_fail" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 3 ] || fail "whoami failure exits 3, got $LAST_RC"; ok
case "$LAST_ERR" in *cannot\ determine\ Gmail\ account*) ok ;; *) fail "stderr says account error: $LAST_ERR" ;; esac

# clip_put fails: exit with clip_put's code (2), but link still printed
run "$TMP/gmail_api.good" "$TMP/clip_put.fail" "r-6132775140525203382"
[ "$LAST_RC" = 2 ] || fail "clip_put failure exits with clip_put's code (2), got $LAST_RC"; ok
[ "$LAST_OUT" = "https://mail.google.com/mail/?authuser=jonathan@example.com#drafts?compose=1a25c87d0a70281f" ] || fail "link still printed on stdout despite clip failure: $LAST_OUT"; ok
case "$LAST_ERR" in *clipboard\ does\ not\ hold*) ok ;; *) fail "clip_put error on stderr: $LAST_ERR" ;; esac

# no argument: exit 1
run "$TMP/gmail_api.good" "$TMP/clip_put.good"
[ "$LAST_RC" = 1 ] || fail "no argument exits 1, got $LAST_RC"; ok
case "$LAST_ERR" in *usage*) ok ;; *) fail "stderr says usage: $LAST_ERR" ;; esac

# too many arguments: exit 1
run "$TMP/gmail_api.good" "$TMP/clip_put.good" "one" "two"
[ "$LAST_RC" = 1 ] || fail "two arguments exits 1, got $LAST_RC"; ok

# whoami prints something that is not an address: exit 3, no link
cat >"$TMP/gmail_api.whoami_junk" <<'STUB'
#!/usr/bin/env bash
case "$1" in
  draft-raw) printf 'draftId: d\nmessageId: 1a25c87d0a70281f\nlabels: DRAFT\n' ;;
  whoami) echo "not signed in" ;;
esac
STUB
chmod +x "$TMP/gmail_api.whoami_junk"
run "$TMP/gmail_api.whoami_junk" "$TMP/clip_put.good" "r-6132775140525203382"
[ "$LAST_RC" = 3 ] || fail "whoami that is not an address exits 3, got $LAST_RC"; ok
[ -z "$LAST_OUT" ] || fail "no link printed when the account is unknown: $LAST_OUT"; ok

# the real script runs gmail_api.py through python3 (the live copy is not executable), never as a bare command
grep -q '^GMAIL_RUN=(python3 ' "$SCRIPT" || fail "draft_link.sh runs gmail_api.py with python3"; ok

printf 'ok: %d checks\n' "$checks"

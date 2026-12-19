"""Console spend per workspace and per day since a date, every workspace (cost.py shows only backlog's).

Use when: the Console cost report is wanted (the lane board's Console key gauge runs this through lane_board_console.py; console_probe_watch.py runs it once a day to test the cost key).

The cost key is the Console Admin API key: ~/.config/anthropic/cost-report-admin-key (mode 600, put there by
key_from_clip.py --target ... --check cost). That file is the only key source. The key backlog_api loads from the repos env file is NOT a
fallback any more (issue 389: it is not an Admin key and the Console answers it HTTP 401, so a fallback made a dead key look like a spend check).
When the key file is absent or empty the script says so, names the file and the command that fills it, and exits 2. Prints amounts and workspace ids only, never the key; the key is never on a command line.

The cost report takes only an Admin key (prefix sk-ant-admin). Before any request the script notes where the key came from and whether it
is an Admin key, and says both on its last stderr line, never the value: "key: source=<admin-key file|none> admin=<yes|no>".
With no Admin key (no key at all, or a key that is not an Admin key) it sends nothing to the cost report. A key that is not an Admin key gets one
cheap GET /v1/models, to learn whether it still works at all; only the HTTP code is kept, and the key line gains " check=<code>" (or "none").
Exit 0 = report printed; 1 = the Console refused or failed (stderr starts "HTTP <code>: <error type>"); 2 = no Admin key to send
(stderr starts "needs an Admin key")."""
import collections
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# COST_REPORT_KEY_FILE names another key file (key_from_clip.py --check cost tests a freshly written one that way, never with the key itself).
KEY_FILE = Path(os.environ.get("COST_REPORT_KEY_FILE") or Path.home() / ".config/anthropic/cost-report-admin-key")
# COST_REPORT_API_URL points the script at a local stand-in for the Console in tests; the key only ever goes to a loopback address or the real host.
API = os.environ.get("COST_REPORT_API_URL") or "https://api.anthropic.com"
if API != "https://api.anthropic.com" and not API.startswith("http://127.0.0.1:"):
    sys.exit("COST_REPORT_API_URL may only be a local http://127.0.0.1:<port> address")

def load_key():
    """-> (key or None, source): the cost key from its own file, and nowhere else. source is "admin-key file" or "none"."""
    try:
        text = KEY_FILE.read_text().strip()
    except OSError:
        text = ""
    return (text, "admin-key file") if text else (None, "none")


def error_type(body):
    """The Console's error type word (authentication_error, permission_error ...) from an error body; never its message text."""
    try:
        kind = json.loads(body).get("error", {}).get("type")
    except (ValueError, AttributeError):
        return "error"
    return kind if isinstance(kind, str) and kind.replace("_", "").isalnum() else "error"


since = sys.argv[1] if len(sys.argv) > 1 else "2026-10-28"
key, source = load_key()
is_admin = bool(key) and key.startswith("sk-ant-admin")
key_line = "key: source=%s admin=%s" % (source, "yes" if is_admin else "no")
if not is_admin:
    check = "none"
    if key:
        try:
            hdrs = {"x-api-key": key or "", "anthropic-version": "2023-06-01"}
            check = str(urllib.request.urlopen(urllib.request.Request(API + "/v1/models?limit=1", headers=hdrs),
                                               timeout=30).status)
        except urllib.error.HTTPError as e:
            check = str(e.code)
        except (urllib.error.URLError, OSError, ValueError):
            check = "none"
    had_key = bool(key)
    del key
    key_line += " check=" + check
    print("needs an Admin key: no cost report request made (%s)" % key_line[5:], file=sys.stderr)
    if not had_key:
        print("no cost key: %s is missing or empty. Put an Admin key there with: "
              "python3 ~/.claude/scripts/key_from_clip.py --target %s --check cost" % (KEY_FILE, KEY_FILE), file=sys.stderr)
    print(key_line, file=sys.stderr)
    sys.exit(2)
url = (f"{API}/v1/organizations/cost_report?starting_at={since}T00:00:00Z"
       "&group_by[]=workspace_id&bucket_width=1h&limit=744")
req = urllib.request.Request(url, headers={"x-api-key": key or "", "anthropic-version": "2023-06-01"})
del key
try:
    data = json.loads(urllib.request.urlopen(req, timeout=60).read())
except urllib.error.HTTPError as e:
    sys.exit(f"HTTP {e.code}: {error_type(e.read())}\n{key_line}")
print(key_line, file=sys.stderr)
by_ws = collections.defaultdict(float)
for bucket in data.get("data", []):
    for r in bucket.get("results", []):
        cents = float(r.get("amount") or 0)
        if cents:
            ws = r.get("workspace_id") or "default"
            by_ws[ws] += cents
            print(f"{bucket['starting_at'][:13]}  {ws[-8:]}  ${cents / 100:.2f}")
for ws, cents in by_ws.items():
    print(f"workspace ...{ws[-8:]}: ${cents / 100:.2f}")
print(f"all workspaces since {since}: ${sum(by_ws.values()) / 100:.2f}")

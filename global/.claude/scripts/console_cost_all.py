"""Console spend per workspace and per day since a date, every workspace (cost.py shows only backlog's).

Use when: the Console cost report is wanted (the lane board's Console key gauge runs this through lane_board_console.py; console_probe_watch.py runs it once a day to test the cost key).

The cost key is the Console Admin API key: ~/.config/anthropic/cost-report-admin-key (mode 600, put there by
key_from_clip.py --target ... --check cost). When that file is absent or empty it falls back to the key backlog_api loads from
~/repos/.env, as before. Prints amounts and workspace ids only, never the key; the key is never on a command line.
Exit 0 = report printed; 1 = the Console refused or failed (stderr starts "HTTP <code>"); 2 = no cost key on this machine."""
import collections
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# COST_REPORT_KEY_FILE names another key file (key_from_clip.py --check cost tests a freshly written one that way, never with the key itself).
KEY_FILE = Path(os.environ.get("COST_REPORT_KEY_FILE") or Path.home() / ".config/anthropic/cost-report-admin-key")
API_DEFAULT = "https://api.anthropic.com"

sys.path.insert(0, str(Path.home() / "repos/hub/scripts/backlog"))
try:
    import backlog_api  # noqa: E402
except ImportError:
    backlog_api = None


def load_key():
    """The cost key from its own file when that exists and holds a value, else backlog_api's env key; None when neither is there."""
    try:
        text = KEY_FILE.read_text().strip()
    except OSError:
        text = ""
    if text:
        return text
    if backlog_api is None:
        return None
    try:
        return backlog_api._env()[0] or None
    except (OSError, KeyError, ValueError):
        return None


since = sys.argv[1] if len(sys.argv) > 1 else "2026-10-28"
key = load_key()
if not key:
    print("no cost key found: neither " + KEY_FILE.name + " nor the backlog env key", file=sys.stderr)
    sys.exit(2)
api = getattr(backlog_api, "API", API_DEFAULT)
url = (f"{api}/v1/organizations/cost_report?starting_at={since}T00:00:00Z"
       "&group_by[]=workspace_id&bucket_width=1d&limit=31")
req = urllib.request.Request(url, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
del key
try:
    data = json.loads(urllib.request.urlopen(req, timeout=60).read())
except urllib.error.HTTPError as e:
    sys.exit(f"HTTP {e.code}: {e.read().decode()[:300]}")
by_ws = collections.defaultdict(float)
for bucket in data.get("data", []):
    for r in bucket.get("results", []):
        cents = float(r.get("amount") or 0)
        if cents:
            ws = r.get("workspace_id") or "default"
            by_ws[ws] += cents
            print(f"{bucket['starting_at'][:10]}  {ws[-8:]}  ${cents / 100:.2f}")
for ws, cents in by_ws.items():
    print(f"workspace ...{ws[-8:]}: ${cents / 100:.2f}")
print(f"all workspaces since {since}: ${sum(by_ws.values()) / 100:.2f}")

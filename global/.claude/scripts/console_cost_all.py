"""Console spend per workspace and per day since a date, every workspace (cost.py shows only backlog's).
Reuses backlog_api's key loader; prints amounts and workspace ids only, never the key."""
import collections
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path.home() / "repos/hub/scripts/backlog"))
import backlog_api  # noqa: E402

since = sys.argv[1] if len(sys.argv) > 1 else "2026-10-28"
key, _ = backlog_api._env()
url = (f"{backlog_api.API}/v1/organizations/cost_report?starting_at={since}T00:00:00Z"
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

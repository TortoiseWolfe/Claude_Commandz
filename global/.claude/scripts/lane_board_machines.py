#!/usr/bin/env python3
"""lane_board_machines.py: the second machine's lanes for the lane board, over the route the two machines already share.

Use when: the lane board must show the tower's (NCC-74656, Voyager) lanes beside NX-01's, or the tower has to publish its lane list.

The route is the private workspace repository, the one the tower already publishes its heartbeat and its read record to
(notes_check.py --publish-file, peer_poll.sh). The tower writes hub/tower/lanes.json: a small list of its lanes, from its own
lane files, validated by validate_lane_file() before it goes up. NX-01's board reads that file, and hub/tower/heartbeat.txt, from
GitHub with gh (a raw read, five-minute cache, a failed read keeps the last good one). No new service, no ssh, no port.

  lane_board_machines.py check FILE        validate a lane list file; prints OK n lanes, or the reason; exit 1 on a refusal
  lane_board.py export-lanes [--out FILE]  the tower's side: this machine's lanes as one lane list

A lane list holds names, states and the first line of each lane's report: no credentials, no co-op member data beyond what the
board already shows on the machine that draws it. Standard library only. Tests: tests/test_lane_board_machines.py (made-up data).
"""
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from report_line import FINISHED  # noqa: E402

SCHEMA = "lanes-1"
REMOTE = {"name": "NCC-74656", "repo": "TortoiseWolfe/workspace", "dir": "hub/tower"}
LIST_PATH = "hub/tower/lanes.json"
HEARTBEAT_PATH = "hub/tower/heartbeat.txt"
MAX_BYTES = 96 * 1024
MAX_LANES = 80
LIST_FRESH = 45 * 60          # a lane list older than this is shown as "last seen"
READ_EVERY = 5 * 60           # the board asks GitHub at most this often
STR_KEYS = {"name": 90, "repo": 80, "engine": 40, "model": 60, "state": 20, "group": 20, "report_line1": 200,
            "report_verdict": 40, "waits_on": 120, "stopped_since": 40}
NUM_KEYS = ("report_time", "context_k", "recycle_k")
HEARTBEAT_RE = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d) ([A-Za-z0-9_.-]+) up_hours=(\d+) lanes=(\d+) mem_free_mb=(\d+)(?: idle_min=(\d+))?")
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class LaneListError(Exception):
    """A safe-to-display reason a lane list was refused."""


def _clean(text, limit):
    return CTRL.sub(" ", str(text))[:limit].strip()


def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e13 else None


def compact_lane(row):
    """One lane row cut down to what the list may carry. Anything else on the row is dropped."""
    out = {}
    for key, limit in STR_KEYS.items():
        value = row.get(key)
        out[key] = _clean(value, limit) if isinstance(value, str) else ""
    for key in NUM_KEYS:
        out[key] = _num(row.get(key))
    out["later_date_flag"] = bool(row.get("later_date_flag"))
    out["context_warning"] = bool(row.get("context_warning"))
    cards = row.get("cards")
    out["cards"] = sorted({int(c) for c in cards if isinstance(c, int) and not isinstance(c, bool)})[:20] if isinstance(cards, list) else []
    return out


def export_lanes(lanes, machine, now_ts):
    """This machine's lane rows as the text of a lane list (compact JSON, newest report first)."""
    rows = [compact_lane(r) for r in lanes if isinstance(r, dict) and r.get("name")][:MAX_LANES]
    return json.dumps({"schema": SCHEMA, "machine": _clean(machine, 40), "built_at": float(now_ts), "lanes": rows},
                      ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"


def validate_lane_file(text):
    """Return the parsed list, or raise LaneListError. Used before the tower publishes a list and again when NX-01 reads one."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LaneListError("the lane list is not UTF-8 text") from exc
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise LaneListError(f"the lane list is over {MAX_BYTES // 1024} KB")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LaneListError("the lane list is not JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise LaneListError("the lane list is not schema " + SCHEMA)
    if set(data) - {"schema", "machine", "built_at", "lanes"}:
        raise LaneListError("the lane list has a field it may not carry")
    built = _num(data.get("built_at"))
    if built is None or not isinstance(data.get("lanes"), list):
        raise LaneListError("the lane list has no build time or no lanes")
    if len(data["lanes"]) > MAX_LANES:
        raise LaneListError(f"the lane list has more than {MAX_LANES} lanes")
    allowed = set(STR_KEYS) | set(NUM_KEYS) | {"later_date_flag", "context_warning", "cards"}
    rows = []
    for n, row in enumerate(data["lanes"], start=1):
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
            raise LaneListError(f"lane {n} has no name")
        if set(row) - allowed:
            raise LaneListError(f"lane {n} has a field it may not carry")
        rows.append(compact_lane(row))
    return {"schema": SCHEMA, "machine": _clean(data.get("machine", ""), 40), "built_at": built, "lanes": rows}


def parse_heartbeat(text):
    m = HEARTBEAT_RE.fullmatch((text or "").strip())
    if not m:
        return None
    from datetime import datetime
    try:
        stamp = datetime.fromisoformat(m.group(1)).timestamp()
    except ValueError:
        return None
    return {"at": stamp, "up_hours": int(m.group(3)), "lanes": int(m.group(4)), "mem_free_mb": int(m.group(5)),
            "idle_min": int(m.group(6)) if m.group(6) else None}


def _gh_raw(path, runner=None):
    """The text of one file of the workspace repository main branch, or None (a failed or missing read is never a zero)."""
    cmd = ["gh", "api", "-X", "GET", "-H", "Accept: application/vnd.github.raw", f"repos/{REMOTE['repo']}/contents/{path}", "-f", "ref=main"]
    try:
        result = (runner or subprocess.run)(cmd, capture_output=True, text=True, timeout=40, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def clone_reader(repos, runner=None):
    """A reader of the same two files from this machine's own clone, as last fetched (git show origin/main:<path>; nothing is fetched or
    written). For when GitHub refuses the read: an older list with its time beats no list. -> reader(path) giving text or None."""
    def read(path):
        cmd = ["git", "-C", str(repos), "show", "origin/main:" + path]
        try:
            result = (runner or subprocess.run)(cmd, capture_output=True, text=True, timeout=20, errors="replace")
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout if result.returncode == 0 else None
    return read


def read_remote(now_ts, cache, problems, runner=None, full=False, local_reader=None):
    """The tower's side as the board shows it: {name, heartbeat, list_at, lanes, state, note}. state is one of
    fresh (list under 45 minutes old), stale (last seen), heartbeat (only the one-line heartbeat is published), none (no reading).
    A failed read keeps the last good one, and says so."""
    slot = cache.setdefault("machines", {})
    last = slot.get(REMOTE["name"]) if isinstance(slot.get(REMOTE["name"]), dict) else {}
    if not full and last and now_ts - float(last.get("read_at", 0)) < READ_EVERY:
        return _shape(last, now_ts)
    raw_list = _gh_raw(LIST_PATH, runner)
    raw_beat = _gh_raw(HEARTBEAT_PATH, runner)
    entry = dict(last) if last else {}
    got = False
    if raw_list is not None:
        try:
            entry["list"] = validate_lane_file(raw_list)
            got = True
        except LaneListError as exc:
            problems.append(f"{REMOTE['name']} lane list refused: {exc}")
    if raw_beat is not None:
        beat = parse_heartbeat(raw_beat)
        if beat:
            entry["heartbeat"] = beat
            got = True
    if not got and raw_list is None and raw_beat is None:
        problems.append(f"{REMOTE['name']}: GitHub could not be read, showing the last reading")
    elif raw_list is None and "list" not in entry:
        entry["list_missing"] = True
    elif raw_list is not None:
        entry.pop("list_missing", None)
    if local_reader is not None and raw_list is None:
        text = local_reader(LIST_PATH)
        if text is not None:
            try:
                held = validate_lane_file(text)
                if held["built_at"] > (entry.get("list") or {}).get("built_at", 0):
                    entry["list"] = held
                    entry.pop("list_missing", None)
            except LaneListError as exc:
                problems.append(f"{REMOTE['name']} lane list in the clone refused: {exc}")
    if local_reader is not None and raw_beat is None:
        beat = parse_heartbeat(local_reader(HEARTBEAT_PATH))
        if beat and beat["at"] > (entry.get("heartbeat") or {}).get("at", 0):
            entry["heartbeat"] = beat
    entry["read_at"] = now_ts if got else float(last.get("read_at", 0))
    slot[REMOTE["name"]] = entry
    return _shape(entry, now_ts)


def no_reading():
    """What a board built without a GitHub read (a test, or an offline build) holds for the other machine."""
    return {"name": REMOTE["name"], "state": "none", "list_age": None, "list_at": None, "lanes": [], "heartbeat": None, "heartbeat_age": None}


def _shape(entry, now_ts):
    lst = entry.get("list") if isinstance(entry.get("list"), dict) else None
    beat = entry.get("heartbeat") if isinstance(entry.get("heartbeat"), dict) else None
    if lst:
        age = now_ts - lst["built_at"]
        state = "fresh" if age <= LIST_FRESH else "stale"
        lanes = lst["lanes"]
    elif beat:
        state, age, lanes = "heartbeat", now_ts - beat["at"], []
    else:
        state, age, lanes = "none", None, []
    return {"name": REMOTE["name"], "state": state, "list_age": age, "list_at": lst["built_at"] if lst else None, "lanes": lanes, "heartbeat": beat,
            "heartbeat_age": (now_ts - beat["at"]) if beat else None}


def _regroup(row):
    """The other machine may run an older board that files blocked and finished lanes under failed; read its report line the same way as ours."""
    group = row.get("group")
    if group != "failed":
        return group
    word = (str(row.get("report_line1") or "").split("|")[0].split() or [""])[0].rstrip(":,.")
    if word == "BLOCKED":
        return "blocked"
    return "idle" if word in FINISHED or word in ("SUPERSEDED", "CLOSED") else group


def merge_lanes(local, remote, local_name):
    """Every row carries its machine. A tower lane whose name a local lane already holds is renamed name@machine so the page's
    name-keyed lookups never cross the two."""
    taken = {r.get("name") for r in local}
    out = []
    for row in local:
        r = dict(row)
        r["machine"] = local_name
        out.append(r)
    for row in (remote or {}).get("lanes", []):
        r = dict(row)
        r["machine"] = REMOTE["name"]
        if r["name"] in taken:
            r["name"] = f"{r['name']}@{REMOTE['name']}"
        r.setdefault("fingerprint", "")
        r["group"] = _regroup(r)
        out.append(r)
    return out


def machine_rows(local_name, local_lanes, remote):
    """The two entries of model.machines the page draws as the machine strip."""
    def counts(rows):
        return {"lanes": len(rows), "working": sum(1 for r in rows if r.get("group") == "working"),
                "blocked": sum(1 for r in rows if r.get("group") == "blocked"),
                "waiting": sum(1 for r in rows if r.get("group") == "waiting"), "failed": sum(1 for r in rows if r.get("group") == "failed")}
    rows = [dict(name=local_name, this=True, state="fresh", **counts(local_lanes))]
    tower = dict(name=REMOTE["name"], this=False, state=remote["state"], list_age=remote["list_age"], list_at=remote.get("list_at"),
                 heartbeat_age=remote["heartbeat_age"], **counts(merge_lanes([], remote, local_name)))
    if remote["heartbeat"]:
        tower["heartbeat_lanes"] = remote["heartbeat"]["lanes"]
        tower["idle_min"] = remote["heartbeat"]["idle_min"]
    rows.append(tower)
    return rows


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 2 and argv[0] == "check":
        try:
            with open(argv[1], "rb") as f:
                data = validate_lane_file(f.read())
        except (OSError, LaneListError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
        print(f"OK {len(data['lanes'])} lanes")
        return 0
    print((__doc__ or "").strip().splitlines()[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

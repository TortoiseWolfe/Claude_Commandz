#!/usr/bin/env python3
"""Private refusal log shared by the guards; logging failures never affect a guard decision."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid


def _log_path():
    return Path(os.environ.get("GUARD_REFUSALS_LOG") or Path.home() / ".claude/state/guard-refusals.jsonl")


def _timestamp(value=None):
    if value:
        return str(value)
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _redact_view():
    path = Path(__file__).resolve().parents[1] / "scripts" / "redact_view.py"
    spec = importlib.util.spec_from_file_location("guard_log_redact_view", path)
    if spec is None or spec.loader is None:
        raise ImportError("redact_view.py unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_NEEDLES = {}


def _known_needles(module, repos, secrets_dir, ignore):
    """module.known_needles, once per process: it reads every env file under `repos`, which takes many seconds."""
    key = (repos, secrets_dir, ignore)
    if key not in _NEEDLES:
        _NEEDLES[key] = module.known_needles(repos, secrets_dir, ignore)
    return _NEEDLES[key]


def redact(text):
    """Apply redact_view's shape/name rules and this machine's known-secret pass."""
    text = str(text or "")
    try:
        module = _redact_view()
    except Exception:
        return "<redaction-unavailable>"
    try:
        text = module.scrub(text)
    except Exception:
        return "<redaction-unavailable>"
    try:
        repos = os.environ.get("REDACT_VIEW_REPOS") or str(Path.home() / "repos")
        secrets_dir = os.environ.get("KNOWN_SECRETS_DIR") or str(Path.home() / ".config/afa/secrets")
        ignore = os.environ.get("REDACT_VIEW_IGNORE") or str(Path.home() / ".config/known-secrets/ignore.txt")
        try:
            needles = _known_needles(module, repos, secrets_dir, ignore)
            text = module.mask_known(text, needles)
        except Exception:
            return "<redaction-unavailable>"
    except Exception:
        return "<redaction-unavailable>"
    text = re.sub(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", "<redacted:email>", text, flags=re.I)
    return text[:2000]


def _append(row):
    path = _log_path()
    if os.environ.get("GUARD_REFUSALS_LOG"):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    elif not path.parent.is_dir():
        # the default log lives in an existing ~/.claude/state; a guard never makes that folder (docker-first-guard's own test)
        raise OSError("state folder missing")
    data = (json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        written = os.write(fd, data)
        if written != len(data):
            raise OSError("short append")
    finally:
        os.close(fd)


def record(guard, rule, tool, command=None, cwd=None, session_id=None, *, source_key=None, timestamp=None):
    """Append one refusal row. A no-AI wall row deliberately contains no command or folder."""
    try:
        lane_path = os.environ.get("AFA_LANE_FOLDER")
        lane = Path(lane_path).name if lane_path and not source_key else None
        is_wall = str(guard).lower() in ("no-ai-wall", "no-ai-wall-guard")
        row = {
            "event": "refusal",
            "id": uuid.uuid4().hex,
            "timestamp": _timestamp(timestamp),
            "guard": str(guard),
            "rule": rule,
            "tool": tool,
            "lane": lane,
            "session_id": session_id,
        }
        if source_key:
            row["source_key"] = str(source_key)
            row["id"] = str(source_key)
        if not is_wall:
            if command is not None:
                row["command"] = redact(command)
            if cwd is not None:
                row["cwd"] = redact(cwd)
        if source_key:
            path = _log_path()
            try:
                with path.open(encoding="utf-8") as handle:
                    if any(json.loads(line).get("source_key") == source_key for line in handle if line.strip()):
                        return row["id"]
            except FileNotFoundError:
                pass
        _append(row)
        return row["id"]
    except Exception:
        return None


def mark_last_false_alarm(what, cost="none"):
    """Append a mark event for the newest unmarked refusal in this lane."""
    if cost not in ("step", "blocked", "none"):
        return None
    try:
        path = _log_path()
        lane_path = os.environ.get("AFA_LANE_FOLDER")
        lane = Path(lane_path).name if lane_path else None
        rows = []
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        marked = {row.get("refusal_id") for row in rows if row.get("event") == "mark"}
        refusal = next((row for row in reversed(rows)
                        if row.get("event") == "refusal" and row.get("id") not in marked
                        and (lane is None or row.get("lane") == lane)), None)
        if refusal is None:
            return None
        return mark_refusal(refusal.get("id"), what, cost, lane=lane, session_id=refusal.get("session_id"))
    except Exception:
        return None


def mark_refusal(refusal_id, what="", cost="none", *, source_key=None, timestamp=None, lane=None, session_id=None):
    if not refusal_id or cost not in ("step", "blocked", "none"):
        return None
    try:
        event = {
            "event": "mark",
            "timestamp": _timestamp(timestamp),
            "refusal_id": str(refusal_id),
            "false_alarm": True,
            "cost": cost,
        }
        if lane is None:
            lane_path = os.environ.get("AFA_LANE_FOLDER")
            lane = Path(lane_path).name if lane_path else None
        if lane is not None:
            event["lane"] = lane
        if session_id is not None:
            event["session_id"] = session_id
        if what:
            event["what"] = redact(what)
        if source_key:
            event["source_key"] = str(source_key)
            try:
                with _log_path().open(encoding="utf-8") as handle:
                    if any(json.loads(line).get("source_key") == source_key for line in handle if line.strip()):
                        return str(refusal_id)
            except FileNotFoundError:
                pass
        _append(event)
        return str(refusal_id)
    except Exception:
        return None


def _record_apart(values):
    """Hand one row to `guard_log.py record` in a process of its own, and do not wait for it."""
    child = subprocess.Popen([sys.executable, "-I", os.path.realpath(__file__), "record"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    child.stdin.write(json.dumps(values, default=str).encode("utf-8"))
    child.stdin.close()


def record_hook(guard, rule, payload, command=None, cwd=None):
    """Extract hook metadata without copying non-shell tool input into the log, and return before the row is written.

    Masking secrets reads every env file under ~/repos and takes about 10 s (27 Dec 2026), as long as a hook may run or longer. A
    guard still logging when its time is up is cancelled: it prints nothing, and a cancelled PreToolUse hook does not block the call.
    """
    try:
        payload = payload if isinstance(payload, dict) else {}
        tool_input = payload.get("tool_input")
        if command is None and isinstance(tool_input, dict):
            value = tool_input.get("command")
            command = value if isinstance(value, str) else None
        if cwd is None:
            value = payload.get("cwd")
            cwd = value if isinstance(value, str) else None
        _record_apart({"guard": guard, "rule": rule, "tool": payload.get("tool_name"), "command": command, "cwd": cwd,
                       "session_id": payload.get("session_id"), "timestamp": _timestamp()})
    except Exception:
        return None


def main(argv):
    if argv == ["record"]:
        try:
            values = json.load(sys.stdin)
            if not isinstance(values, dict):
                return 1
            return 0 if record(values.get("guard"), values.get("rule"), values.get("tool"), values.get("command"),
                                values.get("cwd"), values.get("session_id"), timestamp=values.get("timestamp")) else 1
        except Exception:
            return 1
    if len(argv) >= 4 and argv[:3] == ["mark", "last", "false-alarm"]:
        what = " ".join(argv[3:])
        cost = "none"
        if "--cost" in argv[3:]:
            index = argv.index("--cost")
            if index + 1 >= len(argv):
                return 2
            cost = argv[index + 1]
            what = " ".join(argv[3:index])
        if not what or cost not in ("step", "blocked", "none"):
            print('usage: guard_log.py mark last false-alarm "what I was doing" [--cost step|blocked|none]', file=sys.stderr)
            return 2
        refusal_id = mark_last_false_alarm(what, cost)
        if not refusal_id:
            print("guard_log: no unmarked refusal was found for this lane", file=sys.stderr)
            return 1
        print("guard_log: marked the last refusal as a false alarm")
        return 0
    if argv[:3] == ["mark", "last", "false-alarm"]:
        print('usage: guard_log.py mark last false-alarm "what I was doing" [--cost step|blocked|none]', file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

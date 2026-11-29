#!/usr/bin/env python3
r"""The daily Console key check that raises one hub-list line when the paid key stops working. No model reads anything.

  console_probe_watch.py run      run console_probe.py once, then raise, keep quiet, or clear
  console_probe_watch.py run --dry-run    print what it would do, write nothing, queue nothing

Use when: the paid Console key must be watched on a schedule (the \AFA\ConsoleProbe task runs it daily), or to see why a "Console key" line is on the hub list.

Why: the lane-worker key sat dead from 10 to 28 Nov 2026 and nobody was told ("we can't afford to leave tokens on the table").
console_probe.py makes the one 1-token call; this wraps it, tells the failures apart, and writes ONE line to the hub list with
muse_poll_record.sh inbox "Job: [console-probe] ..." the first time a given failure shows up, and nothing on the days after.

The failures it tells apart (the first part is what keeps a repeat quiet; the date is part of it, so a new reset date is a new line):
  key       HTTP 401 or 403: the key is bad or expired and needs a new one through key_from_clip.py
  limit     HTTP 400 "workspace API usage limits": the line carries the reset date and time the API prints
  other     anything else (another status, no key file, the API unreachable twice in a row)
  ok        HTTP 200: a line raised earlier is ticked closed, and the next failure raises a fresh line
A failed run exits 1, so Task Scheduler's Last Result shows it. The key is read only by console_probe.py and never printed here.

Expiry: nothing the worker key can call returns its expiry date (the Console shows it only to an admin), so no 7-day warning is
built; the hub keeps a calendar reminder instead.

State is ~/.claude/state/console-probe-state.json (what was last raised and when); every run adds one line to
~/.claude/state/console-probe.log. A line that could not be queued is not recorded as raised, so the next run tries again.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = Path.home() / ".claude/state"
TAG = "[console-probe]"
LIMIT_RE = re.compile(r"regain access on (\d{4}-\d{2}-\d{2}) at (\d{2}:\d{2}) UTC")
STATUS_RE = re.compile(r"^HTTP (\d{3}) ?(.*)$")


def classify(code, out):
    """Returns (kind, line or None). kind is the quiet-repeat key; line is the hub-list text, None when the Console answered 200."""
    out = out.strip().splitlines()[-1] if out.strip() else ""
    if code == 0:
        return "ok", None
    m = STATUS_RE.match(out)
    status, msg = (int(m.group(1)), m.group(2)) if m else (0, out)
    if status in (401, 403):
        return "key:%d" % status, ("Job: %s Console worker key is rejected (HTTP %d): it is bad or expired, so lane-worker runs on "
                                   "Console credit fail. It needs a new key, put through key_from_clip.py." % (TAG, status))
    if status == 400 and "usage limit" in msg.lower():
        d = LIMIT_RE.search(msg)
        when = ("%s at %s UTC" % d.groups()) if d else "a date the API did not print"
        return "limit:%s" % (d.group(1) if d else "?"), (
            "Job: %s Console workspace usage limit reached: the key answers again on %s. Nothing to fix before then, and the limit "
            "stays as it is." % (TAG, when))
    if code == 2:
        return "other:nokey", "Job: %s Console key check cannot run: no worker key found on this machine." % TAG
    if code == 3:
        return "other:network", "Job: %s Console key check got no answer from the Console twice in a row (%s)." % (TAG, msg[:120])
    return "other:%d" % status, "Job: %s Console key check failed: HTTP %d %s" % (TAG, status, msg[:160])


class Watch:
    def __init__(self, a):
        self.a = a
        self.state_path = Path(a.state)
        self.log_path = Path(a.log)

    def log(self, what):
        line = "%s %s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M"), "DRY" if self.a.dry_run else "LIVE", what)
        print(line)
        if not self.a.dry_run:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def probe(self):
        r = subprocess.run([sys.executable, "-I", self.a.probe], capture_output=True, text=True, timeout=90)
        return r.returncode, r.stdout

    def load_state(self):
        try:
            s = json.loads(self.state_path.read_text())
            return s if isinstance(s, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_state(self, s):
        if self.a.dry_run:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        if s:
            self.state_path.write_text(json.dumps(s) + "\n")
        else:
            self.state_path.unlink(missing_ok=True)

    def record(self, *args):
        """muse_poll_record.sh <verb> ...; True when it exited 0. Never run in a dry run."""
        if self.a.dry_run:
            print("   would run: muse_poll_record.sh %s" % " ".join(a if len(a) < 90 else a[:90] + "..." for a in args))
            return True
        r = subprocess.run(["bash", self.a.record, *args], capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            self.log("muse_poll_record.sh %s FAILED (exit %d): %s" % (args[0], r.returncode, (r.stdout + r.stderr).strip()[:160]))
        return r.returncode == 0

    def run(self):
        code, out = self.probe()
        if code == 3:  # a blip is not an alarm: one more try before it counts
            time.sleep(self.a.retry_wait)
            code, out = self.probe()
        kind, line = classify(code, out)
        state = self.load_state()
        old = state.get("kind")
        today = datetime.now().strftime("%Y-%m-%d")
        if kind == "ok":
            if old:
                if not self.record("tick", TAG, "the Console key answers again (%s)" % today):
                    return 1
                self.save_state({})
                self.log("ok: the Console key answers; closed the line raised for %s" % old)
            else:
                self.log("ok: the Console key answers")
            return 0
        if old == kind:
            self.log("%s still failing, already raised on %s: no new line" % (kind, state.get("raised", "?")))
            return 1
        if old and not self.record("tick", TAG, "replaced: the failure is now %s (%s)" % (kind, today)):
            return 1
        if not self.record("inbox", line):
            return 1
        self.save_state({"kind": kind, "raised": today})
        self.log("%s: raised one hub-list line%s" % (kind, " (replacing the %s line)" % old if old else ""))
        return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("cmd", choices=["run"])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--probe", default=str(HERE / "console_probe.py"))
    p.add_argument("--record", default=str(HERE / "muse_poll_record.sh"))
    p.add_argument("--state", default=str(STATE_DIR / "console-probe-state.json"))
    p.add_argument("--log", default=str(STATE_DIR / "console-probe.log"))
    p.add_argument("--retry-wait", type=float, default=60.0)
    return Watch(p.parse_args(argv)).run()


if __name__ == "__main__":
    sys.exit(main())

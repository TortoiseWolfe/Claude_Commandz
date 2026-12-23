#!/usr/bin/env python3
"""staging_watch.py: an outside-only check of the co-op staging sites that keeps running, and a one-line answer to "has staging dropped lately?".
Use when: Deck card 118 (staging stability) or an email needs to say whether staging dropped, and for how long. The 26 Nov to 1 Dec 2026 watch
(a shell loop in a lane folder) covered listmonk, chattanooga and nextcloud only, then ended on a set date; on 15 Dec Jonathan's own uptime monitor
showed bigcapital and portainer on staging at 94.7% (a drop about every 12 minutes) while nothing of ours was looking at either, and we told Greg
"none logged since 29 November". The gap was coverage and a stop date, not the 30 second interval. This script covers every staging host and has no end date.

  staging_watch.py --run [--seconds N]   loop: one GET per target every STAGING_WATCH_EVERY seconds (default 20), forever (or N seconds)
  staging_watch.py --status              one line: is the loop alive, checks and drops in the last 24 hours, per target; read-only
  staging_watch.py --drops [HOURS]       every drop in the last HOURS (default 24): time, target, what happened, seconds
  staging_watch.py --check               print ONE line starting "staging: " when the loop is not running (no heartbeat for 5 minutes) or a target
                                         dropped in the last hour; otherwise nothing (for lane_watch.sh and the hub digest)

A drop is: no answer in 10 seconds, a connection, name or TLS error, a 5xx, or a 429. Redirects are not followed (a 302 to a sign-in page is up).
GET only, nothing logged in, nothing of William's touched. Targets: bigcapital, portainer, nextcloud, chattanooga, listmonk on
*.staging.chattanooga.digital, plus github.com as a control (a drop on every target at once is our own network, not staging).
No model, standard library only. A fault in --check never stops the watch: any error prints nothing and exits 0.

Files in $STAGING_WATCH_DIR, else ~/.claude/state/staging-watch/: drops.tsv (time, target, kind, detail, seconds; one row per failed check),
beat.json ({"time": epoch, "checks": n, "started": epoch}, rewritten every pass), counts.tsv (hour, target, checks, drops; one row per hour per target).
Stand-ins for tests: STAGING_WATCH_TARGETS ("name=url name=url"), STAGING_WATCH_NOW (epoch), STAGING_WATCH_TIMEOUT (seconds).
Tests: tests/test_staging_watch.py (a local server that answers, errors, hangs and redirects; nothing leaves the machine).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOSTS = ("bigcapital", "portainer", "nextcloud", "chattanooga", "listmonk")
CONTROL = ("ctl-github", "https://github.com/")


def default_targets():
    out = [(h, f"https://{h}.staging.chattanooga.digital/") for h in HOSTS]
    out.append(CONTROL)
    return out


def targets():
    raw = os.environ.get("STAGING_WATCH_TARGETS", "").split()
    if raw:
        return [tuple(x.split("=", 1)) for x in raw if "=" in x]
    return default_targets()


def state_dir():
    d = Path(os.environ.get("STAGING_WATCH_DIR") or Path.home() / ".claude/state/staging-watch")
    d.mkdir(parents=True, exist_ok=True)
    return d


def now():
    v = os.environ.get("STAGING_WATCH_NOW")
    return int(v) if v else int(time.time())


def timeout():
    return float(os.environ.get("STAGING_WATCH_TIMEOUT") or 10)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def probe(url):
    """Return (kind, detail, seconds). kind is "ok" or "drop"."""
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "staging-watch/1 (outside GET check)"})
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=timeout()) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # name, connect, TLS, timeout
        why = getattr(e, "reason", e)
        text = str(why) or type(why).__name__
        return "drop", ("timeout" if "timed out" in text else text.replace("\t", " ")[:80]), time.monotonic() - t0
    dt = time.monotonic() - t0
    if code >= 500 or code == 429:
        return "drop", f"http {code}", dt
    return "ok", f"http {code}", dt


def one_pass(d, started, checks):
    t = now()
    hour = time.strftime("%Y-%m-%dT%H", time.localtime(t))
    for name, url in targets():
        kind, detail, secs = probe(url)
        if kind == "drop":
            with open(d / "drops.tsv", "a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(t))}\t{name}\tdrop\t{detail}\t{secs:.1f}\n")
        bump(d / "counts.tsv", hour, name, kind == "drop")
        checks += 1
    (d / "beat.json").write_text(json.dumps({"time": t, "checks": checks, "started": started}))
    return checks


def bump(path, hour, name, dropped):
    rows = {}
    if path.exists():
        for line in path.read_text().splitlines():
            h, n, c, x = line.split("\t")
            rows[(h, n)] = [int(c), int(x)]
    r = rows.setdefault((hour, name), [0, 0])
    r[0] += 1
    r[1] += 1 if dropped else 0
    keep = sorted(rows)[-24 * 60:]
    path.write_text("".join(f"{h}\t{n}\t{c}\t{x}\n" for (h, n), (c, x) in ((k, rows[k]) for k in keep)))


def run(seconds=None):
    d = state_dir()
    every = float(os.environ.get("STAGING_WATCH_EVERY") or 20)
    started = now()
    end = time.monotonic() + seconds if seconds else None
    checks = 0
    while True:
        t0 = time.monotonic()
        checks = one_pass(d, started, checks)
        if end is not None and time.monotonic() >= end:
            return 0
        time.sleep(max(0.0, every - (time.monotonic() - t0)))


def read_drops(d, hours):
    cutoff = now() - hours * 3600
    out = []
    p = d / "drops.tsv"
    if not p.exists():
        return out
    for line in p.read_text().splitlines():
        ts, name, kind, detail, secs = line.split("\t")
        when = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        if when >= cutoff:
            out.append((ts, name, detail, secs))
    return out


def beat(d):
    try:
        return json.loads((d / "beat.json").read_text())
    except Exception:
        return None


def status():
    d = state_dir()
    b = beat(d)
    alive = b is not None and now() - b["time"] <= 300
    cutoff = time.strftime("%Y-%m-%dT%H", time.localtime(now() - 24 * 3600))
    per = {}
    p = d / "counts.tsv"
    if p.exists():
        for line in p.read_text().splitlines():
            h, n, c, x = line.split("\t")
            if h >= cutoff:
                a = per.setdefault(n, [0, 0])
                a[0] += int(c)
                a[1] += int(x)
    head = "running" if alive else ("STOPPED (last beat " + time.strftime("%a %-I:%M %p", time.localtime(b["time"])) + ")" if b else "NEVER RUN")
    parts = [f"{n} {x} drops of {c} checks" for n, (c, x) in sorted(per.items())]
    print(f"staging watch {head}; last 24 hours: " + ("; ".join(parts) if parts else "no checks recorded"))
    return 0


def check():
    try:
        d = state_dir()
        b = beat(d)
        if b is None or now() - b["time"] > 300:
            print("staging: the watch is not running (card 118); start it: python3 ~/.claude/scripts/staging_watch.py --run")
            return 0
        recent = [r for r in read_drops(d, 1) if r[1] != CONTROL[0]]
        if recent:
            names = sorted({r[1] for r in recent})
            print(f"staging: {len(recent)} drops in the last hour on {', '.join(names)} (staging_watch.py --drops 1)")
    except Exception:
        pass
    return 0


def main(argv):
    if "--run" in argv:
        secs = None
        if "--seconds" in argv:
            secs = float(argv[argv.index("--seconds") + 1])
        return run(secs)
    if "--status" in argv:
        return status()
    if "--drops" in argv:
        i = argv.index("--drops")
        hours = float(argv[i + 1]) if len(argv) > i + 1 else 24
        for r in read_drops(state_dir(), hours):
            print("\t".join(r))
        return 0
    if "--check" in argv:
        return check()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

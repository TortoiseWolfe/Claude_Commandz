#!/usr/bin/env python3
"""What the Console API key has cost today, read from this PC's Claude Code transcripts, and the daily cap.
Use when: a lane start or the lane board needs today's Console spend or the cap (the cost report cannot give today).

Why transcripts: Anthropic's cost report gives whole UTC days, and a day appears only after it ends
(https://platform.claude.com/docs/en/manage-claude/usage-cost-api), so it can never say what today has cost.
Claude Code writes an "api-request-route" line before its requests that says whether they used an API key
or the subscription login; a reply that follows a "key" route is priced here at the published list price.

What this cannot see: use of the key from anywhere but Claude Code on this PC. It is an estimate, and every
reader of it says so.

  console_spend.py [--json]     today's estimate by lane (UTC day)

Local files only: no network, no key, stdlib only. Raises Unreadable rather than returning a low number.
"""
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import lane_spend  # noqa: E402  (session -> lane)
import usage_ledger as ul  # noqa: E402  (which files are transcripts, timestamps)

PRICE_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES_READ = "2026-12-22"
# USD per million tokens: (input, output, 5-minute cache write, 1-hour cache write, cache read), copied from PRICE_URL.
PRICES = {
    "claude-fable-5-2": (8, 40, 10, 16, 0.20),
    "claude-fable-5-1": (10, 50, 12.5, 20, 0.25),
    "claude-fable-5": (10, 50, 12.5, 20, 1.0),
    "claude-opus-5-6": (4, 20, 5, 8, 0.20),
    "claude-opus-5-5": (4, 20, 5, 8, 0.20),
    "claude-opus-5": (5, 25, 6.25, 10, 0.50),
    "claude-opus-4-8": (5, 25, 6.25, 10, 0.50),
    "claude-opus-4-7": (5, 25, 6.25, 10, 0.50),
    "claude-opus-4-6": (5, 25, 6.25, 10, 0.50),
    "claude-opus-4-5": (5, 25, 6.25, 10, 0.50),
    "claude-sonnet-5-6": (2, 10, 2.5, 4, 0.10),
    "claude-sonnet-5-5": (2, 10, 2.5, 4, 0.10),
    "claude-sonnet-5": (2, 10, 2.5, 4, 0.20),
    "claude-sonnet-4-6": (3, 15, 3.75, 6, 0.30),
    "claude-sonnet-4-5": (3, 15, 3.75, 6, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.20, 0.01),
    "claude-haiku-4-5": (1, 5, 1.25, 2, 0.10),
}
HAIKU_LONG = (0.50, 2.50, 0.625, 1.0, 0.05)   # claude-haiku-5-5 when the prompt is over 100,000 tokens
UNKNOWN = (10, 50, 12.5, 20, 1.0)             # a model not listed is priced high, so the cap trips early, never late
FAST_TIMES = 2                                # fast mode is twice the standard price
US_TIMES = 1.1                                # inference_geo "us"
WEB_SEARCH_USD = 0.01                         # $10 per 1,000 searches
# The call that summarizes a long history is billed but written as no reply, only a "compact_boundary" line with the history's size.
# Priced as that history read from cache plus this many output tokens (measured on 22 Dec: about 9,000; rounded up).
COMPACT_OUTPUT_TOKENS = 10000
# The bill ran 9 to 29 percent over this estimate (18 to 22 Dec 2026), so the cap is held against the estimate times this.
BILL_OVER_ESTIMATE = 1.3
CAP_FILE = (".config", "afa", "console-daily-cap")


class Unreadable(Exception):
    """Today's spend cannot be told. Callers must treat this as "do not start", never as $0."""


def home():
    return os.environ.get("HOME") or os.path.expanduser("~")


def cap_path(h=None):
    return os.path.join(h or home(), *CAP_FILE)


def read_cap(h=None):
    """The daily cap in dollars, or None: no file, not one positive number, or unreadable. None means nothing may start."""
    try:
        with open(cap_path(h), encoding="utf-8") as f:
            text = f.read(100).strip()
    except (OSError, UnicodeError):
        return None
    if not re.fullmatch(r"\$?(\d+(\.\d+)?|\.\d+)", text):
        return None
    cap = float(text.lstrip("$"))
    return cap if cap > 0 and math.isfinite(cap) else None


def price_row(model, prompt_tokens=0.0):
    base = re.sub(r"-20\d{6}$", "", str(model or "").split("[", 1)[0])
    if base == "claude-haiku-5-5" and prompt_tokens > 100000:
        return HAIKU_LONG
    return PRICES.get(base, UNKNOWN)


def message_usd(model, usage):
    """One reply's list-price cost from its usage block."""
    def n(d, k):
        v = d.get(k)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0

    i, o, r = n(usage, "input_tokens"), n(usage, "output_tokens"), n(usage, "cache_read_input_tokens")
    total_w = n(usage, "cache_creation_input_tokens")
    split = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    w1 = n(split, "ephemeral_1h_input_tokens")
    w5 = n(split, "ephemeral_5m_input_tokens")
    if w5 + w1 != total_w:
        w5 = max(total_w - w1, 0)
    pi, po, p5, p1, pr = price_row(model, i + r + w5 + w1)
    usd = (i * pi + o * po + w5 * p5 + w1 * p1 + r * pr) / 1e6
    if usage.get("speed") == "fast":
        usd *= FAST_TIMES
    if usage.get("inference_geo") == "us":
        usd *= US_TIMES
    server = usage.get("server_tool_use") if isinstance(usage.get("server_tool_use"), dict) else {}
    return usd + n(server, "web_search_requests") * WEB_SEARCH_USD


def day_start(now_ts):
    """Epoch of the current UTC day's midnight, the same day the cost report counts."""
    d = datetime.fromtimestamp(now_ts, timezone.utc)
    return int(d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def week_start(now_ts):
    """Epoch of Monday 00:00 UTC of the current week."""
    d = datetime.fromtimestamp(day_start(now_ts), timezone.utc)
    return int((d - timedelta(days=d.weekday())).timestamp())


def scan_transcript(path, lo):
    """-> (replies {message id: (usd, ts, credential or None)}, saw a route line). Replies before `lo` are left out."""
    replies, order, cred, first, last_model = {}, [], None, None, None
    with open(path, "rb") as fh:
        for line in fh:
            route = b'"api-request-route"' in line
            if not route and b'"usage"' not in line and b'"compact_boundary"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                if line.endswith(b"\n"):  # a finished line that cannot be read may hide spend
                    raise Unreadable("a transcript has a damaged line")
                continue                  # a last line still being written
            if not isinstance(o, dict):
                continue
            if o.get("type") == "api-request-route":
                cred = str(o.get("credential") or "")
                first = first or cred
                continue
            if o.get("type") == "system" and o.get("subtype") == "compact_boundary":
                meta = o.get("compactMetadata") if isinstance(o.get("compactMetadata"), dict) else {}
                ts, mid = ul.parse_ts(o.get("timestamp")), "compact:%s" % o.get("uuid")
                if ts is not None and ts >= lo and mid not in replies:
                    order.append(mid)
                    replies[mid] = (message_usd(last_model, {"cache_read_input_tokens": meta.get("preTokens"),
                                                             "output_tokens": COMPACT_OUTPUT_TOKENS}), ts, cred)
                continue
            msg = o.get("message")
            if o.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
                continue
            mid, model, ts = msg.get("id"), msg.get("model"), ul.parse_ts(o.get("timestamp"))
            if not mid or not model or model == "<synthetic>" or ts is None:
                continue
            last_model = model
            if ts < lo:
                continue
            usd = message_usd(model, msg["usage"])
            old = replies.get(mid)        # one reply is written over several lines: keep the largest reading
            if old is None:
                order.append(mid)
            if old is None or usd > old[0]:
                replies[mid] = (usd, ts, old[2] if old else cred)
    return {m: (replies[m][0], replies[m][1], replies[m][2] or first) for m in order}, first is not None


def console_sessions(h=None):
    """Session ids the lane index marks as billed to the Console."""
    out = set()
    try:
        with open(os.path.join(h or home(), ".claude", "state", "lanes", "index.tsv"), encoding="utf-8", errors="replace") as f:
            for line in f:
                c = line.rstrip("\n").split("\t")
                if len(c) >= 8 and c[4] == "console" and c[7] not in ("", "-", "?"):
                    out.add(c[7])
    except FileNotFoundError:
        pass                              # no lane has ever started here
    except OSError as e:
        raise Unreadable("the lane index cannot be read (%s)" % type(e).__name__)
    return out


def spend_by_session(now_ts, h=None, lo=None):
    """{session id: dollars on the API key} since `lo` (default: today's UTC midnight)."""
    h = h or home()
    lo = day_start(now_ts) if lo is None else lo
    env = ul.Env(h)
    if not os.path.isdir(env.projects_dir):
        raise Unreadable("there is no transcript folder at %s" % env.projects_dir)

    def stop(err):
        raise Unreadable("a transcript folder cannot be read (%s)" % type(err).__name__)

    files = []
    for dp, _dirs, names in os.walk(env.projects_dir, onerror=stop):
        for n in names:
            p = os.path.join(dp, n)
            m = ul.PATH_RE.match(os.path.relpath(p, env.projects_dir).replace(os.sep, "/")) if n.endswith(".jsonl") else None
            if not m:
                continue
            try:
                if os.stat(p).st_mtime < lo:
                    continue
                replies, routed = scan_transcript(p, lo)
            except FileNotFoundError:
                continue
            except OSError as e:
                raise Unreadable("a transcript cannot be read (%s)" % type(e).__name__)
            files.append((m.group("sid") or m.group("sid2"), replies, routed))
    if any(r for _s, r, _x in files) and not any(routed for _s, _r, routed in files):
        raise Unreadable("no transcript says which key it used; Claude Code may have changed its format")
    keyed = console_sessions(h)
    for sid, replies, _routed in files:
        if any(c == "key" for _u, _t, c in replies.values()):
            keyed.add(sid)
    # A resumed session repeats its earlier replies, so one message id can sit in several files. All copies are read before anything is
    # summed: it counts once, at its largest, when any copy was on the key (the order of the files must not decide; 22 Dec 2026, security review).
    owner, cost = {}, {}
    for sid, replies, routed in sorted(files, key=lambda f: (not f[2], f[0])):
        for mid, (usd, _ts, cred) in replies.items():
            cost[mid] = max(usd, cost.get(mid, 0.0))
            if cred == "key" or (not routed and sid in keyed):
                owner.setdefault(mid, sid)
    out = {}
    for mid, sid in owner.items():
        out[sid] = out.get(sid, 0.0) + cost[mid]
    return out


def spend_by_lane(now_ts, h=None):
    """-> (total, {lane name: dollars}, dollars outside any lane) for today."""
    h = h or home()
    by_sid = spend_by_session(now_ts, h)
    owner, dirs, names = lane_spend.lane_owners(h)
    proj = os.path.join(h, ".claude", "projects")
    lanes, other = {}, 0.0
    for sid, usd in by_sid.items():
        kind, name = lane_spend.classify_session(h, sid, owner, dirs, names, proj)
        if kind == "lane":
            lanes[name] = lanes.get(name, 0.0) + usd
        else:
            other += usd
    return sum(by_sid.values()), lanes, other


def main(argv):
    import time
    try:
        total, lanes, other = spend_by_lane(time.time())
    except Unreadable as e:
        print("console_spend: cannot tell today's spend: %s" % e, file=sys.stderr)
        return 2
    cap = read_cap()
    if "--json" in argv:
        print(json.dumps({"total": total, "lanes": lanes, "other": other, "cap": cap, "day": "UTC", "estimate": True}))
        return 0
    print("Console key today (UTC day), estimated from transcripts on this PC: $%.2f; cap %s"
          % (total, "not set" if cap is None else "$%.2f" % cap))
    for name, usd in sorted(lanes.items(), key=lambda x: -x[1]):
        print("  $%.2f  %s" % (usd, name))
    if other:
        print("  $%.2f  outside any lane" % other)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

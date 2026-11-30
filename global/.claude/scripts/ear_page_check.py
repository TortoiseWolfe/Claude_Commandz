#!/usr/bin/env python3
"""ear_page_check.py: refuse an A/B ear page whose clip labels do not match the build each clip was captured from.

Usage:
  ear_page_check.py PAGE.html [--live-build ID | --live-url URL --live-regex RE]
      prints PASS or REFUSE: <message naming the clip and BOTH ids>; exit 0 (pass), 1 (refuse) or 2 (cannot read the page or the live id)
  import ear_page_check; ear_page_check.refusal(html, live_build=ID_OR_None)   -> "" (fine) or the message
  ear_page_check.read_live_build(url, regex)                                  -> the live id (first group), or raises RuntimeError

Use when: a band lane or the hub is about to put an A/B ear page in front of Jonathan (before the link goes in a card or a note).

Why (30 Nov 2026, hub peer-inbox line 305): clip A was f255033 and the page called it "what is live now", but the live build was
67d5d46, so A never held the problem Jonathan was asked to judge. There is no page builder; the page is hand-written, so the check
reads the page itself.

Page convention (one element per clip):
  data-clip="A"            the clip's name
  data-build="67d5d46"     the build id the clip was captured from (required)
  data-claims="live"       the clip says it is the live build: data-build must match the live id, read live
  data-claims="da29dc2"    the clip says it is that build: data-build must match it
A clip whose visible text says "live", "live now", "what is live" or "today" must carry data-claims. Two ids match when one starts
with the other and the shorter has at least 7 characters. A page with no clip is refused. A page that claims "live" with no live id
to check it against is refused, never passed. The live id comes from --live-build or is read from --live-url with --live-regex (its
first group, or the whole match when the pattern has no group); when it cannot be read the exit code is 2 and the message says so.
Stdlib only. Tests: tests/test_ear_page_check.py.
"""
import argparse
import re
import sys
import urllib.request
from html.parser import HTMLParser

MIN_ID = 7
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
LIVE_WORDS = re.compile(r"\blive\b|\btoday\b", re.I)


class _Clips(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.clips = []   # dicts: name, build, claims, text
        self._open = []   # (clip dict, depth) for clips still open
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in VOID:
            return
        self._depth += 1
        if "data-clip" in a:
            clip = {"name": a.get("data-clip") or "?", "build": (a.get("data-build") or "").strip(),
                    "claims": (a.get("data-claims") or "").strip(), "text": ""}
            self.clips.append(clip)
            self._open.append((clip, self._depth))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        while self._open and self._open[-1][1] >= self._depth:
            self._open.pop()
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data):
        for clip, _ in self._open:
            clip["text"] += data + " "


def same_build(a, b):
    a, b = a.lower(), b.lower()
    return min(len(a), len(b)) >= MIN_ID and (a.startswith(b) or b.startswith(a))


def refusal(html, live_build=None):
    p = _Clips()
    p.feed(html)
    p.close()
    if not p.clips:
        return "the page has no clip (an element with data-clip); each clip must say which build it was captured from"
    for c in p.clips:
        name, build, claims = c["name"], c["build"], c["claims"]
        if not build:
            return "clip %s has no data-build: say which build it was captured from" % name
        if claims.lower() == "live":
            if not live_build:
                return "clip %s claims the live build (data-build %s) but there is no live build id to check it against" % (name, build)
            if not same_build(build, live_build):
                return "clip %s is labelled live but was captured from build %s; the live build is %s" % (name, build, live_build)
        elif claims:
            if not same_build(build, claims):
                return "clip %s claims build %s but its data-build is %s" % (name, claims, build)
        elif LIVE_WORDS.search(c["text"]):
            return "clip %s (build %s) says live or today in its label but has no data-claims, so the claim is not checked" % (name, build)
    return ""


def read_live_build(url, regex):
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            body = r.read(2_000_000).decode("utf-8", "replace")
    except Exception as e:  # urllib raises several families; one answer for all
        raise RuntimeError("cannot read the live build id from %s: %s" % (url, e))
    m = re.search(regex, body)
    if not m:
        raise RuntimeError("cannot read the live build id: %r found nothing in %s" % (regex, url))
    return m.group(1) if m.groups() else m.group(0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check an A/B ear page's build ids.")
    ap.add_argument("page")
    ap.add_argument("--live-build")
    ap.add_argument("--live-url")
    ap.add_argument("--live-regex")
    args = ap.parse_args(argv)
    try:
        with open(args.page, encoding="utf-8") as f:
            html = f.read()
    except OSError as e:
        print("cannot read the page: %s" % e)
        return 2
    live = args.live_build
    if live is None and args.live_url:
        if not args.live_regex:
            print("--live-url needs --live-regex (its first group is the build id)")
            return 2
        try:
            live = read_live_build(args.live_url, args.live_regex)
        except RuntimeError as e:
            print(e)
            return 2
    msg = refusal(html, live_build=live)
    if msg:
        print("REFUSE: " + msg)
        return 1
    print("PASS" + (" (live build %s)" % live if live else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

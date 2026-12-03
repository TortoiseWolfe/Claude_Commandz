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

What plays (2 Dec 2026, band-review item 41: Jonathan heard four album clips and called them "a bunch of random noise"; they were
FluidSynth General MIDI renders, one note at a time, no singing, with three members copying others, and no check looked at what was
playing). Four more refusals, all read from the page's own folder:
  1. every clip's sound file (the src of its <audio> or <source>, a file inside the page's folder) has a record beside it,
     <name>.plays.json (name = the sound file with or without its extension, or the clip's data-clip name), written by the program that made
     the sound. No record, a record that is not valid JSON, or a "sha256" that is not the sha256 of the served file: REFUSE.
  2. a member marked "synth" or "copy of <member>", a sound font file (.sf2 .sf3 .sfz .dls .sfark, FluidR3) named anywhere in the record, or
     the program tools/album-midi/render.py (or FluidSynth): REFUSE with "a notes check render never goes to his ear".
  3. the singing: "vocal_track" is the recording's vocal track name, or null when it has none (the key is required). If it names a track
     and no member plays "recording" of that track: REFUSE.
  4. banned label words anywhere on the page: "stock instruments", "General MIDI", "notes check".
No sound gets past rule 1 by sitting where the check does not look: an <audio>, <video> or <source> with a src outside every clip is
REFUSEd, a <video> inside a clip needs its record like an <audio>, an <embed>, <object>, <iframe> or <bgsound> anywhere is REFUSEd (it
can play something this check cannot read), and so is a <base href> (the browser would fetch the sound files from another place than
the folder read here). A sound a script starts cannot be seen by reading the page; that is outside this check.
The record's own words are read too: FluidSynth, the album-midi render program or a banned label word in any key or string of the
record is rule 2's refusal, and a record where every member sits out is REFUSEd (the clip has sound, so somebody plays).
Record shape (members is a map of name -> value; a value is a string or an object with "plays"):
  {"sha256": "<64 hex>", "program": "tools/performance-playback/capture.mjs", "vocal_track": "vocals" | null,
   "members": {"Chorus": {"plays": "recording", "track": "vocals"},
               "Reed": {"plays": "notes on recorded samples", "sample_set": "reed-v1", "vote": "<where Jonathan's vote on that set is>"},
               "Brass": "sits out", "Switch": "copy of Reed", "Ivory": "synth"}}
Any other value is REFUSEd as a record that says nothing checkable. Rules 1 to 3 run before the label words, so a page that fails on what
plays says so, not on its words. refusal() needs base_dir (the page's folder) and fails closed without it; label_refusal() is the
build-label part alone.
Stdlib only. Tests: tests/test_ear_page_check.py.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser

MIN_ID = 7
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
LIVE_WORDS = re.compile(r"\blive\b|\btoday\b", re.I)
BANNED_WORDS = re.compile(r"stock[\s_-]+instruments?|general[\s_-]+midi|notes[\s_-]+check", re.I)
SOUND_FONT = re.compile(r"\.(?:sf2|sf3|sfz|sfark|dls)\b|fluidr3", re.I)
SYNTH_PROGRAM = re.compile(r"album-midi/render\.py|fluidsynth", re.I)
NOTES_CHECK = "a notes check render never goes to his ear"
SOUND_TAGS = ("audio", "video", "source")           # a src here is a sound file: it belongs to a clip and needs a record
EMBED_TAGS = ("embed", "object", "iframe", "bgsound")  # these play something the check cannot read: refused anywhere on the page


class _Clips(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.clips = []   # dicts: name, build, claims, text, srcs
        self.text = []    # every visible text piece on the page, plus the title and the sound file names
        self._open = []   # (clip dict, depth) for clips still open
        self.loose = []   # sound files played outside every clip
        self.embeds = []  # tags that play something this check cannot read (embed, object, iframe, bgsound)
        self.base = ""    # <base href>: the browser would fetch the sound files from somewhere else
        self._depth = 0
        self._hidden = 0  # inside <script> or <style>

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        src = a.get("src") if tag in SOUND_TAGS else None
        own_clip = "data-clip" in a and tag not in VOID
        if src:
            self.text.append(src)
            if self._open:
                self._open[-1][0]["srcs"].append(src)
            elif not own_clip:
                self.loose.append(src)
        if tag in EMBED_TAGS:
            self.embeds.append(tag)
        if tag == "base" and a.get("href"):
            self.base = a["href"]
        if tag in VOID:
            return
        self._depth += 1
        if tag in ("script", "style"):
            self._hidden += 1
        if own_clip:
            clip = {"name": a.get("data-clip") or "?", "build": (a.get("data-build") or "").strip(),
                    "claims": (a.get("data-claims") or "").strip(), "text": "", "srcs": []}
            self.clips.append(clip)
            self._open.append((clip, self._depth))
            if src:
                clip["srcs"].append(src)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        while self._open and self._open[-1][1] >= self._depth:
            self._open.pop()
        if tag in ("script", "style") and self._hidden:
            self._hidden -= 1
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data):
        for clip, _ in self._open:  # a script or style inside a clip too: the live-words check read them before 2 Dec and still does
            clip["text"] += data + " "
        if not self._hidden:
            self.text.append(data)


def same_build(a, b):
    a, b = a.lower(), b.lower()
    return min(len(a), len(b)) >= MIN_ID and (a.startswith(b) or b.startswith(a))


def _parse(html):
    p = _Clips()
    p.feed(html)
    p.close()
    return p


def label_refusal(html, live_build=None):
    """The build-label checks alone ("" or the message); refusal() adds what plays."""
    return _label_refusal(_parse(html), live_build)


def _label_refusal(p, live_build):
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


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _strings(obj):
    """Every key and string value anywhere in a parsed record."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def _member(value):
    """(plays, detail dict) of one member's value: a string, or an object with "plays"."""
    if isinstance(value, str):
        return value.strip().lower(), {}
    if isinstance(value, dict) and isinstance(value.get("plays"), str):
        return value["plays"].strip().lower(), value
    return "", {}


def _text(v):
    return v.strip() if isinstance(v, str) else ""


def _record_refusal(who, rec, sha):
    """Rules 1 (the hash), 2 and 3 for one parsed record; who is "clip A (file x.mp3)"."""
    if not isinstance(rec, dict):
        return "%s: its plays.json is not a JSON object" % who
    got = _text(rec.get("sha256")).lower()
    if got != sha:
        return "%s: its plays.json names sha256 %s but the served clip is %s" % (who, got or "(none)", sha)
    program = _text(rec.get("program"))
    if not program:
        return "%s: its plays.json does not name the program that made the sound" % who
    if SYNTH_PROGRAM.search(program.replace("\\", "/")):
        return "%s: made by %s; %s" % (who, program, NOTES_CHECK)
    for s in _strings(rec):
        if SOUND_FONT.search(s):
            return "%s: the record names a sound font (%s); %s" % (who, s.strip()[:80], NOTES_CHECK)
        if SYNTH_PROGRAM.search(s.replace("\\", "/")) or BANNED_WORDS.search(s):
            return "%s: the record says %r; %s" % (who, s.strip()[:80], NOTES_CHECK)
    members = rec.get("members")
    if not isinstance(members, dict) or not members:
        return "%s: its plays.json has no members (one entry per band member saying what plays)" % who
    played = set()
    for name, value in members.items():
        plays, d = _member(value)
        if plays == "synth" or plays.startswith("copy of"):
            return "%s: member %s is marked %r; %s" % (who, name, plays, NOTES_CHECK)
    for name, value in members.items():
        plays, d = _member(value)
        if plays == "recording":
            if not _text(d.get("track")):
                return "%s: member %s plays \"recording\" but names no track" % (who, name)
            played.add(_text(d["track"]).lower())
        elif plays == "notes on recorded samples":
            if not _text(d.get("sample_set")) or not _text(d.get("vote")):
                return "%s: member %s plays \"notes on recorded samples\" but does not name the sample set and where Jonathan's vote on it is" % (who, name)
        elif plays != "sits out":
            return "%s: member %s has %r, which is not one of recording, notes on recorded samples, sits out" % (who, name, plays or value)
    if all(_member(v)[0] == "sits out" for v in members.values()):
        return "%s: every member sits out, so the record says nothing plays in a clip that has sound" % who
    if "vocal_track" not in rec:
        return "%s: its plays.json does not say whether the recording has a vocal track (vocal_track: its name, or null)" % who
    vocal = rec["vocal_track"]
    for v in ([] if vocal is None else vocal if isinstance(vocal, list) else [vocal]):
        if not _text(v) or _text(v).lower() not in played:
            return "%s: the recording has a vocal track (%s) and no member plays it from the recording; the singing is missing" % (who, v)
    return ""


def _clip_file_refusal(clip, src, base_dir):
    who = "clip %s (file %s)" % (clip["name"], src)
    if re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", src, re.I):
        return "%s: the sound is not a file in the page's folder, so its sha256 cannot be read" % who
    rel = urllib.parse.unquote(urllib.parse.urlsplit(src).path)
    base = os.path.realpath(base_dir)
    path = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, path]) != base or not os.path.isfile(path):
        return "%s: no such file in the page's folder" % who
    stem = os.path.splitext(path)[0]
    cands = [stem + ".plays.json", path + ".plays.json", os.path.join(os.path.dirname(path), clip["name"] + ".plays.json")]
    record = next((c for c in cands if os.path.isfile(c)), None)
    if record is None:
        return "%s: no %s beside it; the program that made the sound must write one (sha256, program, what each member plays)" % (who, os.path.basename(cands[0]))
    try:
        with open(record, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError) as e:
        return "%s: cannot read %s: %s" % (who, os.path.basename(record), e)
    return _record_refusal(who, rec, _sha256(path))


def plays_refusal(html_or_parsed, base_dir):
    """Rules 1 to 3: "" or the first message. Every clip needs a sound file and a true record beside it."""
    p = html_or_parsed if isinstance(html_or_parsed, _Clips) else _parse(html_or_parsed)
    if p.base:
        return "the page sets a base address (<base href=\"%s\">), so the browser would not play the files in the page's folder that this check reads; take it out" % p.base[:80]
    for c in p.clips:
        if not c["srcs"]:
            return "clip %s has no sound file (an <audio> or <source> with a src), so there is nothing to say what plays in it" % c["name"]
        for src in c["srcs"]:
            msg = _clip_file_refusal(c, src, base_dir)
            if msg:
                return msg
    if p.loose:
        return "the page plays a sound (file %s) outside every clip, so nothing says which build it is or what plays in it; put it inside an element with data-clip, or take it out" % p.loose[0]
    if p.embeds:
        return "the page has an <%s>, which can play something this check cannot read; play every sound with <audio> inside its clip" % p.embeds[0]
    return ""


def banned_words_refusal(p):
    text = re.sub(r"\s+", " ", " ".join(p.text))
    m = BANNED_WORDS.search(text)
    if m:
        return "the page says %r, a label word this check bans (stock instruments, General MIDI, notes check): say who plays from the recording, who from notes, and who sits out" % m.group(0)
    return ""


def refusal(html, live_build=None, base_dir=None):
    """"" (fine) or the first message: build labels, then what plays (needs base_dir, the page's folder), then the banned words."""
    p = _parse(html)
    msg = _label_refusal(p, live_build)
    if msg:
        return msg
    if base_dir is None:
        return "no page folder was given, so what plays in each clip cannot be checked"
    return plays_refusal(p, base_dir) or banned_words_refusal(p)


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
    msg = refusal(html, live_build=live, base_dir=os.path.dirname(os.path.abspath(args.page)))
    if msg:
        print("REFUSE: " + msg)
        return 1
    print("PASS" + (" (live build %s)" % live if live else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Tests for ear_page_check.py: an A/B ear page must label each clip with the build id it was captured from, and that id
must match the build the label claims (30 Nov 2026, hub peer-inbox line 305: clip A was f255033 labelled "what is live now",
but f255033 was not what was live, so A never held the problem Jonathan was asked to judge). The ids below are the real ones
from that page; everything else is made up. Run: python3 -m unittest discover -s tests -p test_ear_page_check.py"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import ear_page_check as epc  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tmpdirs import fresh_dir  # noqa: E402

HELPER = SCRIPTS / "ear_page_check.py"
LIVE = "67d5d46aa0c1"  # what the live site really served on 30 Nov (the fix build)
OLD = "f255033"       # the build clip A was captured from

GOOD = """<html><body>
<section data-clip="A" data-build="67d5d46" data-claims="live"><h2>A: what is live now</h2><audio src="a.mp3"></audio></section>
<section data-clip="B" data-build="da29dc2" data-claims="da29dc2"><h2>B: the known-bad build</h2><audio src="b.mp3"></audio></section>
</body></html>"""

REAL_MISMATCH = """<html><body>
<section data-clip="A" data-build="f255033" data-claims="live"><h2>A: what is live now</h2></section>
<section data-clip="B" data-build="67d5d46"><h2>B: the fix</h2></section>
</body></html>"""


def cli(*args):
    r = subprocess.run([sys.executable, str(HELPER), *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def sha(data):
    return hashlib.sha256(data).hexdigest()


def audio_bytes(src):
    return ("made-up sound for %s" % src).encode()


def good_record(src, **over):
    """What a program that played the song's recording in the game would write: every member "recording"."""
    rec = {"sha256": sha(audio_bytes(src)), "program": "tests/browser/performance-capture.mjs", "vocal_track": "vocals",
           "members": {"Chorus": {"plays": "recording", "track": "vocals"}, "Crash": {"plays": "recording", "track": "drums"},
                       "Timber": {"plays": "recording", "track": "bass"}, "Brass": "sits out"}}
    rec.update(over)
    return rec


def site(html, records=None, files=True):
    """A page folder (index.html, each src as a file with made-up bytes, a good plays.json beside each) in one folder that tmpdirs
    removes at exit (test_no_tmp_leak.py fails on anything left in the temp folder). records: {src: record or None for none}.
    Returns the page path."""
    d = Path(fresh_dir())
    for src in re.findall(r'src="([^"]+)"', html):
        if files:
            (d / src).parent.mkdir(parents=True, exist_ok=True)
            (d / src).write_bytes(audio_bytes(src))
        rec = (records or {}).get(src, good_record(src))
        if rec is not None and files:
            (d / (os.path.splitext(src)[0] + ".plays.json")).write_text(json.dumps(rec))
    (d / "index.html").write_text(html)
    return str(d / "index.html")


def page(text):
    return site(text)


class Refusal(unittest.TestCase):
    def test_a_good_page_passes(self):
        self.assertEqual(epc.label_refusal(GOOD, live_build=LIVE), "")

    def test_the_real_mismatch_is_refused_with_both_ids(self):
        msg = epc.label_refusal(REAL_MISMATCH, live_build=LIVE)
        self.assertIn(OLD, msg)
        self.assertIn(LIVE, msg)
        self.assertIn("A", msg)

    def test_a_clip_with_no_build_id_is_refused(self):
        msg = epc.label_refusal('<section data-clip="A" data-claims="live"><h2>A</h2></section>', live_build=LIVE)
        self.assertIn("no data-build", msg)
        self.assertIn("A", msg)

    def test_a_claimed_sha_must_match_the_clips_build(self):
        html = '<section data-clip="B" data-build="67d5d46" data-claims="da29dc2"><h2>B</h2></section>'
        msg = epc.label_refusal(html, live_build=LIVE)
        self.assertIn("67d5d46", msg)
        self.assertIn("da29dc2", msg)

    def test_prefix_match_works_either_way_from_seven_characters(self):
        for build in ("67d5d46", "67d5d46aa0c1", "67d5d46aa0c1ffff"):
            with self.subTest(build=build):
                html = '<section data-clip="A" data-build="%s" data-claims="live"></section>' % build
                self.assertEqual(epc.label_refusal(html, live_build=LIVE), "")

    def test_a_short_id_is_not_a_match(self):
        html = '<section data-clip="A" data-build="67d5" data-claims="live"></section>'
        self.assertTrue(epc.label_refusal(html, live_build=LIVE))

    def test_live_words_with_no_claim_are_refused(self):
        for words in ("what is live now", "the live build", "as of today", "What Is Live"):
            with self.subTest(words=words):
                html = '<section data-clip="A" data-build="67d5d46"><h2>%s</h2></section>' % words
                self.assertIn("data-claims", epc.label_refusal(html, live_build=LIVE))

    def test_a_live_claim_with_no_live_id_to_check_against_is_refused(self):
        msg = epc.label_refusal(GOOD, live_build=None)
        self.assertIn("live", msg)

    def test_a_page_with_no_clips_is_refused(self):
        self.assertIn("no clip", epc.label_refusal("<html><body>nothing</body></html>", live_build=LIVE))

    def test_a_page_without_a_live_claim_needs_no_live_id(self):
        html = '<section data-clip="B" data-build="da29dc2" data-claims="da29dc2"><h2>B: known-bad</h2></section>'
        self.assertEqual(epc.label_refusal(html, live_build=None), "")


CLIP = '<section data-clip="lockstep" data-build="first-fix-16caee7"><h2>Lockstep, played in the game, build first-fix-16caee7</h2><audio controls src="clips/lockstep.mp3"></audio></section>'
PAGE = "<html><head><title>Lockstep in the game</title></head><body>%s</body></html>"
SRC = "clips/lockstep.mp3"
# The withdrawn album page, as the hub's answer on 2 Dec 2026 tells the truth about it: eight robots, only the .mid, FluidSynth on the
# FluidR3 General MIDI sound font, no recording, no singing (hub-answer-who-plays.md).
WITHDRAWN_PAGE = """<html><head><title>Four album songs, the robots' parts played on stock instruments</title></head><body>
<p>Each clip is the whole song, the robots' parts played on stock instruments, made outside the game.</p>
<section data-clip="lockstep" data-build="first-fix-16caee7"><h2>Lockstep, the robots' parts played on stock instruments</h2>
<audio controls src="clips/lockstep-first-fix-16caee7.mp3"></audio></section></body></html>"""
WITHDRAWN_SRC = "clips/lockstep-first-fix-16caee7.mp3"
TRUTH = {"program": "tools/album-midi/render.py", "vocal_track": "vocals",
         "members": {"Crash": {"plays": "synth", "detail": "drum kit"}, "Timber": "synth", "Chops": "synth",
                     "Chorus": {"plays": "synth", "detail": "choir aah, a note line only"}, "Reed": "synth", "Brass": "synth",
                     "Ivory": "synth", "Switch": "synth"},
         "sound_font": "FluidR3_GM.sf2", "engine": "FluidSynth"}


def run(html, src_records=None, **kw):
    path = site(html, src_records)
    return epc.refusal(Path(path).read_text(), live_build=None, base_dir=os.path.dirname(path)), path


class WhatPlays(unittest.TestCase):
    def test_a_clip_played_from_the_recording_passes(self):
        self.assertEqual(run(PAGE % CLIP)[0], "")

    def test_without_a_page_folder_nothing_is_checked_so_it_is_refused(self):
        self.assertIn("cannot be checked", epc.refusal(PAGE % CLIP))

    # rule 1: every clip has a record beside it, with the served clip's sha256
    def test_no_plays_file_is_refused_naming_the_file_it_wants(self):
        msg, _ = run(PAGE % CLIP, {SRC: None})
        self.assertIn("lockstep.plays.json", msg)
        self.assertIn("no", msg)

    def test_a_sha256_that_is_not_the_served_clip_is_refused_with_both(self):
        msg, _ = run(PAGE % CLIP, {SRC: good_record(SRC, sha256="ab" * 32)})
        self.assertIn("ab" * 32, msg)
        self.assertIn(sha(audio_bytes(SRC)), msg)

    def test_a_clip_changed_after_its_record_was_written_is_refused(self):
        msg, path = run(PAGE % CLIP)
        self.assertEqual(msg, "")
        Path(path).with_name("clips").joinpath("lockstep.mp3").write_bytes(b"swapped for another take")
        self.assertIn("sha256", epc.refusal(Path(path).read_text(), base_dir=os.path.dirname(path)))

    def test_every_clip_needs_its_own_record(self):
        two = PAGE % (CLIP + CLIP.replace("lockstep", "other"))
        msg, _ = run(two, {"clips/other.mp3": None})
        self.assertIn("other", msg)

    def test_a_clip_with_no_sound_file_is_refused(self):
        msg, _ = run(PAGE % '<section data-clip="A" data-build="first-fix-16caee7"><h2>A</h2></section>')
        self.assertIn("no sound file", msg)

    def test_a_sound_that_is_not_a_file_in_the_folder_is_refused(self):
        for src in ("https://example.test/a.mp3", "//example.test/a.mp3", "../outside.mp3", "clips/missing.mp3"):
            with self.subTest(src=src):
                html = PAGE % CLIP.replace(SRC, src)
                path = site(html, files=False)
                self.assertTrue(epc.refusal(html, base_dir=os.path.dirname(path)))

    def test_the_record_may_be_named_for_the_whole_file_name_or_the_clip(self):
        for name in ("lockstep.mp3.plays.json", "lockstep.plays.json"):
            with self.subTest(name=name):
                path = site(PAGE % CLIP, {SRC: None})
                (Path(path).parent / "clips" / name).write_text(json.dumps(good_record(SRC)))
                self.assertEqual(epc.refusal(PAGE % CLIP, base_dir=os.path.dirname(path)), "")
        html = PAGE % CLIP.replace('data-clip="lockstep"', 'data-clip="take"')  # the clip's own name, not the file's
        path = site(html, {SRC: None})
        (Path(path).parent / "clips" / "take.plays.json").write_text(json.dumps(good_record(SRC)))
        self.assertEqual(epc.refusal(html, base_dir=os.path.dirname(path)), "")

    def test_a_record_that_is_not_json_is_refused(self):
        path = site(PAGE % CLIP)
        (Path(path).parent / "clips" / "lockstep.plays.json").write_text("{not json")
        self.assertIn("cannot read", epc.refusal(PAGE % CLIP, base_dir=os.path.dirname(path)))

    def test_a_record_that_is_not_an_object_is_refused(self):
        msg, _ = run(PAGE % CLIP, {SRC: ["recording"]})
        self.assertIn("not a JSON object", msg)

    # rule 2: a notes check render never goes to his ear
    def test_a_synth_member_is_refused_with_the_words(self):
        rec = good_record(SRC)
        rec["members"]["Reed"] = "synth"
        msg, _ = run(PAGE % CLIP, {SRC: rec})
        self.assertIn("a notes check render never goes to his ear", msg)
        self.assertIn("Reed", msg)

    def test_a_member_marked_synth_in_an_object_is_refused(self):
        rec = good_record(SRC)
        rec["members"]["Reed"] = {"plays": "synth", "detail": "an oscillator"}
        self.assertIn("never goes to his ear", run(PAGE % CLIP, {SRC: rec})[0])

    def test_a_copy_of_another_member_is_refused(self):
        for value in ("copy of Reed", {"plays": "Copy of Reed"}):
            with self.subTest(value=value):
                rec = good_record(SRC)
                rec["members"]["Brass"] = value
                msg, _ = run(PAGE % CLIP, {SRC: rec})
                self.assertIn("a notes check render never goes to his ear", msg)
                self.assertIn("Brass", msg)

    def test_a_sound_font_named_anywhere_in_the_record_is_refused(self):
        for where in ({"notes": "FluidR3_GM.sf2"}, {"members_extra": {"deep": ["x", "GeneralUser.SF3"]}}, {"path": "a/b.dls"},
                      {"engine": "FluidR3 GM"}):
            with self.subTest(where=where):
                msg, _ = run(PAGE % CLIP, {SRC: good_record(SRC, **where)})
                self.assertIn("a notes check render never goes to his ear", msg)

    def test_the_album_midi_render_program_is_refused_even_with_every_member_from_the_recording(self):
        for program in ("tools/album-midi/render.py", "/repo/tools/album-midi/render.py --song x", "tools\\album-midi\\render.py", "fluidsynth -ni"):
            with self.subTest(program=program):
                msg, _ = run(PAGE % CLIP, {SRC: good_record(SRC, program=program)})
                self.assertIn("a notes check render never goes to his ear", msg)

    def test_a_record_with_no_program_is_refused(self):
        rec = good_record(SRC)
        del rec["program"]
        self.assertIn("program", run(PAGE % CLIP, {SRC: rec})[0])

    def test_the_withdrawn_page_with_no_record_is_refused(self):
        msg, _ = run(WITHDRAWN_PAGE, {WITHDRAWN_SRC: None})
        self.assertIn("plays.json", msg)

    def test_the_withdrawn_page_with_a_true_record_is_still_refused_on_rule_2_not_on_its_words(self):
        rec = dict(TRUTH, sha256=sha(audio_bytes(WITHDRAWN_SRC)))
        msg, _ = run(WITHDRAWN_PAGE, {WITHDRAWN_SRC: rec})
        self.assertIn("a notes check render never goes to his ear", msg)
        self.assertNotIn("bans", msg)

    # rule 3: the singing
    def test_a_vocal_track_nobody_plays_from_the_recording_is_refused(self):
        rec = good_record(SRC)
        rec["members"]["Chorus"] = {"plays": "notes on recorded samples", "sample_set": "choir-v1", "vote": "votes/choir-v1.md"}
        msg, _ = run(PAGE % CLIP, {SRC: rec})
        self.assertIn("vocal track (vocals)", msg)
        self.assertIn("singing", msg)

    def test_a_vocal_track_with_the_singer_sitting_out_is_refused(self):
        rec = good_record(SRC)
        rec["members"]["Chorus"] = "sits out"
        self.assertIn("singing", run(PAGE % CLIP, {SRC: rec})[0])

    def test_another_members_track_is_not_the_vocal_track(self):
        self.assertIn("singing", run(PAGE % CLIP, {SRC: good_record(SRC, vocal_track="lead vocal")})[0])

    def test_a_song_with_no_vocal_track_needs_no_singer(self):
        rec = good_record(SRC, vocal_track=None)
        rec["members"]["Chorus"] = "sits out"
        self.assertEqual(run(PAGE % CLIP, {SRC: rec})[0], "")

    def test_a_record_that_does_not_say_about_the_vocal_track_is_refused(self):
        rec = good_record(SRC)
        del rec["vocal_track"]
        self.assertIn("vocal_track", run(PAGE % CLIP, {SRC: rec})[0])

    def test_every_vocal_track_of_a_list_must_be_played(self):
        rec = good_record(SRC, vocal_track=["vocals", "backing vocals"])
        self.assertIn("backing vocals", run(PAGE % CLIP, {SRC: rec})[0])
        rec["members"]["Crash"] = {"plays": "recording", "track": "Backing Vocals"}
        self.assertEqual(run(PAGE % CLIP, {SRC: rec})[0], "")

    # what a record must say for each kind of member
    def test_notes_on_recorded_samples_must_name_the_set_and_the_vote(self):
        for extra in ({"sample_set": "reed-v1"}, {"vote": "votes/reed-v1.md"}, {}):
            with self.subTest(extra=extra):
                rec = good_record(SRC)
                rec["members"]["Reed"] = dict({"plays": "notes on recorded samples"}, **extra)
                self.assertIn("vote", run(PAGE % CLIP, {SRC: rec})[0])

    def test_notes_on_recorded_samples_with_a_set_and_a_vote_pass(self):
        rec = good_record(SRC)
        rec["members"]["Reed"] = {"plays": "notes on recorded samples", "sample_set": "reed-v1", "vote": "votes/reed-v1.md"}
        self.assertEqual(run(PAGE % CLIP, {SRC: rec})[0], "")

    def test_a_recording_member_must_name_its_track(self):
        rec = good_record(SRC)
        rec["members"]["Crash"] = {"plays": "recording"}
        self.assertIn("names no track", run(PAGE % CLIP, {SRC: rec})[0])

    def test_a_member_that_says_nothing_checkable_is_refused(self):
        for value in ("plays nicely", "", None, 3, {"detail": "x"}):
            with self.subTest(value=value):
                rec = good_record(SRC)
                rec["members"]["Brass"] = value
                self.assertIn("Brass", run(PAGE % CLIP, {SRC: rec})[0])

    def test_a_record_with_no_members_is_refused(self):
        for members in ({}, None, ["Crash"]):
            with self.subTest(members=members):
                self.assertIn("no members", run(PAGE % CLIP, {SRC: good_record(SRC, members=members)})[0])

    # rule 4: banned label words
    def test_banned_words_are_refused_wherever_the_page_says_them(self):
        spots = ["<title>stock instruments</title>", "<h1>General MIDI</h1>", "<p>a notes check</p>", "<p>NOTES-CHECK</p>",
                 "<p>the General-MIDI one</p>", "<p>on Stock   Instruments</p>", "<p>stock\ninstruments</p>"]
        for spot in spots:
            with self.subTest(spot=spot):
                html = PAGE % (spot + CLIP)
                path = site(html)
                msg = epc.refusal(html, base_dir=os.path.dirname(path))
                self.assertIn("bans", msg)

    def test_a_banned_word_inside_a_clips_label_is_refused(self):
        html = PAGE % CLIP.replace("played in the game", "played on stock instruments")
        path = site(html)
        self.assertIn("stock instruments", epc.refusal(html, base_dir=os.path.dirname(path)))

    def test_a_sound_file_named_notes_check_is_refused(self):
        html = PAGE % CLIP.replace("lockstep.mp3", "lockstep.notes-check.mp3")
        path = site(html)
        self.assertIn("notes-check", epc.refusal(html, base_dir=os.path.dirname(path)))

    def test_banned_words_in_a_script_or_style_are_not_label_words(self):
        html = PAGE % ("<script>var s = 'General MIDI';</script><style>/* stock instruments */</style>" + CLIP)
        path = site(html)
        self.assertEqual(epc.refusal(html, base_dir=os.path.dirname(path)), "")

    def test_the_word_note_alone_or_a_midi_word_is_not_banned(self):
        html = PAGE % ("<p>Check the notes. A midi file is not a General.</p>" + CLIP)
        path = site(html)
        self.assertEqual(epc.refusal(html, base_dir=os.path.dirname(path)), "")


OTHER = "clips/other.mp3"


class NoSoundOutsideTheCheck(unittest.TestCase):
    """Review of pull request 444: a sound the page plays must not sit where rule 1 does not look."""

    def test_a_sound_outside_every_clip_is_refused_even_with_a_record(self):
        for extra in ('<audio controls src="%s"></audio>', '<audio controls><source src="%s"></audio>', '<video controls src="%s"></video>'):
            with self.subTest(extra=extra):
                msg, _ = run(PAGE % (CLIP + extra % OTHER))
                self.assertIn("outside every clip", msg)
                self.assertIn(OTHER, msg)

    def test_a_stray_end_tag_does_not_hide_a_second_sound(self):
        html = PAGE % CLIP.replace("</audio>", '</audio></p><audio controls src="%s"></audio>' % OTHER)
        self.assertIn("outside every clip", run(html)[0])

    def test_a_video_inside_a_clip_needs_its_record_like_an_audio(self):
        html = PAGE % CLIP.replace("</audio>", '</audio><video controls src="clips/take.mp4"></video>')
        # with no record of its own the video falls back to the clip's record (lockstep.plays.json), whose sha256 is the audio's
        msg, _ = run(html, {"clips/take.mp4": None})
        self.assertIn("clips/take.mp4", msg)
        self.assertIn("sha256", msg)
        self.assertEqual(run(html)[0], "")

    def test_an_embedded_player_or_page_is_refused_inside_a_clip_or_outside(self):
        for tag in ('<embed src="%s">', '<object data="%s"></object>', '<iframe src="%s"></iframe>', '<bgsound src="%s">'):
            for html in (PAGE % CLIP.replace("</audio>", "</audio>" + tag % OTHER), PAGE % (CLIP + tag % OTHER)):
                with self.subTest(tag=tag, html=html):
                    msg, _ = run(html)
                    self.assertIn("cannot read", msg)
                    self.assertIn(tag.split(" ")[0], msg)

    def test_a_base_address_is_refused_because_the_browser_would_play_other_files(self):
        msg, _ = run(PAGE % ('<base href="elsewhere/">' + CLIP))
        self.assertIn("base address", msg)
        self.assertIn("elsewhere/", msg)
        self.assertEqual(run(PAGE % ('<base target="_blank">' + CLIP))[0], "")

    def test_a_clip_named_on_the_audio_element_itself_still_passes_and_still_needs_its_record(self):
        html = PAGE % '<audio data-clip="lockstep" data-build="first-fix-16caee7" controls src="clips/lockstep.mp3"></audio>'
        self.assertEqual(run(html)[0], "")
        self.assertIn("lockstep.plays.json", run(html, {SRC: None})[0])

    def test_live_words_in_a_script_or_style_inside_a_clip_are_still_refused_as_they_were_on_main(self):
        for hidden in ('<script>document.write("what is live now")</script>', '<style>h2:after{content:"live now"}</style>'):
            with self.subTest(hidden=hidden):
                html = '<section data-clip="A" data-build="67d5d46">%s<h2>A</h2><audio src="a.mp3"></audio></section>' % hidden
                self.assertIn("data-claims", epc.label_refusal(html, live_build=LIVE))
                self.assertIn("data-claims", run(html)[0])

    def test_the_records_own_words_are_read_for_the_synth_and_the_banned_words(self):
        reed = {"plays": "notes on recorded samples", "vote": "votes/reed-v1.md"}
        for over in ({"engine": "FluidSynth"}, {"made_with": "tools\\album-midi\\render.py"}, {"note": "a notes check render"},
                     {"members": {"Chorus": {"plays": "recording", "track": "vocals"}, "Reed": dict(reed, sample_set="General MIDI")}},
                     {"members": {"Chorus": {"plays": "recording", "track": "vocals", "detail": "stock instruments"}}},
                     {"notes_check": True}):
            with self.subTest(over=over):
                msg, _ = run(PAGE % CLIP, {SRC: good_record(SRC, **over)})
                self.assertIn("a notes check render never goes to his ear", msg)

    def test_a_record_where_every_member_sits_out_is_refused(self):
        rec = good_record(SRC, vocal_track=None, members={"Crash": "sits out", "Brass": {"plays": "Sits out"}})
        self.assertIn("every member sits out", run(PAGE % CLIP, {SRC: rec})[0])


class WhatPlaysCli(unittest.TestCase):
    def test_a_good_page_passes(self):
        code, out = cli(site(PAGE % CLIP))
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out)

    def test_a_page_with_no_record_is_refused_with_exit_1(self):
        code, out = cli(site(PAGE % CLIP, {SRC: None}))
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSE", out)

    def test_the_withdrawn_page_with_a_true_record_is_refused_with_the_words(self):
        code, out = cli(site(WITHDRAWN_PAGE, {WITHDRAWN_SRC: dict(TRUTH, sha256=sha(audio_bytes(WITHDRAWN_SRC)))}))
        self.assertEqual(code, 1, out)
        self.assertIn("a notes check render never goes to his ear", out)

    def test_the_page_may_be_named_by_a_relative_path(self):
        path = site(PAGE % CLIP)
        r = subprocess.run([sys.executable, str(HELPER), os.path.basename(path)], capture_output=True, text=True, cwd=os.path.dirname(path))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Cli(unittest.TestCase):
    def test_pass(self):
        code, out = cli(page(GOOD), "--live-build", LIVE)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out)

    def test_refuse_names_both_ids(self):
        code, out = cli(page(REAL_MISMATCH), "--live-build", LIVE)
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSE", out)
        self.assertIn(OLD, out)
        self.assertIn(LIVE, out)

    def test_unreadable_page_is_exit_2(self):
        code, out = cli("/nonexistent/page.html", "--live-build", LIVE)
        self.assertEqual(code, 2, out)

    def test_no_live_source_for_a_live_claim_is_refused_not_passed(self):
        code, out = cli(page(GOOD))
        self.assertEqual(code, 1, out)


class _Live(BaseHTTPRequestHandler):
    body = b'{"app":"x","build":"67d5d46aa0c1","other":1}'

    def do_GET(self):
        if self.path == "/gone":
            self.send_response(500)
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *a):
        pass


class LiveUrl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _Live)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def url(self, path="/v"):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def test_live_id_is_read_from_the_live_url(self):
        self.assertEqual(epc.read_live_build(self.url(), r'"build":"([0-9a-f]+)"'), LIVE)

    def test_cli_with_live_url_passes_and_refuses(self):
        rx = r'"build":"([0-9a-f]+)"'
        code, out = cli(page(GOOD), "--live-url", self.url(), "--live-regex", rx)
        self.assertEqual(code, 0, out)
        code, out = cli(page(REAL_MISMATCH), "--live-url", self.url(), "--live-regex", rx)
        self.assertEqual(code, 1, out)
        self.assertIn(OLD, out)
        self.assertIn(LIVE, out)

    def test_an_unreadable_live_site_is_exit_2_and_says_so(self):
        code, out = cli(page(GOOD), "--live-url", self.url("/gone"), "--live-regex", r"(x)")
        self.assertEqual(code, 2, out)
        self.assertIn("live", out)

    def test_a_regex_that_finds_nothing_is_exit_2(self):
        code, out = cli(page(GOOD), "--live-url", self.url(), "--live-regex", r"nomatch([0-9]+)")
        self.assertEqual(code, 2, out)

    def test_live_url_without_regex_is_exit_2(self):
        code, out = cli(page(GOOD), "--live-url", self.url())
        self.assertEqual(code, 2, out)


if __name__ == "__main__":
    unittest.main()

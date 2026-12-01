"""Tests for ear_page_check.py: an A/B ear page must label each clip with the build id it was captured from, and that id
must match the build the label claims (30 Nov 2026, hub peer-inbox line 305: clip A was f255033 labelled "what is live now",
but f255033 was not what was live, so A never held the problem Jonathan was asked to judge). The ids below are the real ones
from that page; everything else is made up. Run: python3 -m unittest discover -s tests -p test_ear_page_check.py"""
import subprocess
import sys
import tempfile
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


_BOX = []


def page(text):
    """A page file in one folder that tmpdirs removes at exit (test_no_tmp_leak.py fails on anything left in the temp folder)."""
    if not _BOX:
        _BOX.append(Path(fresh_dir()))
    f = tempfile.NamedTemporaryFile("w", suffix=".html", dir=_BOX[0], delete=False)
    f.write(text)
    f.close()
    return f.name


class Refusal(unittest.TestCase):
    def test_a_good_page_passes(self):
        self.assertEqual(epc.refusal(GOOD, live_build=LIVE), "")

    def test_the_real_mismatch_is_refused_with_both_ids(self):
        msg = epc.refusal(REAL_MISMATCH, live_build=LIVE)
        self.assertIn(OLD, msg)
        self.assertIn(LIVE, msg)
        self.assertIn("A", msg)

    def test_a_clip_with_no_build_id_is_refused(self):
        msg = epc.refusal('<section data-clip="A" data-claims="live"><h2>A</h2></section>', live_build=LIVE)
        self.assertIn("no data-build", msg)
        self.assertIn("A", msg)

    def test_a_claimed_sha_must_match_the_clips_build(self):
        html = '<section data-clip="B" data-build="67d5d46" data-claims="da29dc2"><h2>B</h2></section>'
        msg = epc.refusal(html, live_build=LIVE)
        self.assertIn("67d5d46", msg)
        self.assertIn("da29dc2", msg)

    def test_prefix_match_works_either_way_from_seven_characters(self):
        for build in ("67d5d46", "67d5d46aa0c1", "67d5d46aa0c1ffff"):
            with self.subTest(build=build):
                html = '<section data-clip="A" data-build="%s" data-claims="live"></section>' % build
                self.assertEqual(epc.refusal(html, live_build=LIVE), "")

    def test_a_short_id_is_not_a_match(self):
        html = '<section data-clip="A" data-build="67d5" data-claims="live"></section>'
        self.assertTrue(epc.refusal(html, live_build=LIVE))

    def test_live_words_with_no_claim_are_refused(self):
        for words in ("what is live now", "the live build", "as of today", "What Is Live"):
            with self.subTest(words=words):
                html = '<section data-clip="A" data-build="67d5d46"><h2>%s</h2></section>' % words
                self.assertIn("data-claims", epc.refusal(html, live_build=LIVE))

    def test_a_live_claim_with_no_live_id_to_check_against_is_refused(self):
        msg = epc.refusal(GOOD, live_build=None)
        self.assertIn("live", msg)

    def test_a_page_with_no_clips_is_refused(self):
        self.assertIn("no clip", epc.refusal("<html><body>nothing</body></html>", live_build=LIVE))

    def test_a_page_without_a_live_claim_needs_no_live_id(self):
        html = '<section data-clip="B" data-build="da29dc2" data-claims="da29dc2"><h2>B: known-bad</h2></section>'
        self.assertEqual(epc.refusal(html, live_build=None), "")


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

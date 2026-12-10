"""Tests for lane-board/server.py: a real server on a free loopback port, a made-up folder."""
import http.client
import importlib.util
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

PATH = Path(__file__).resolve().parents[4] / "lane-board" / "server.py"
spec = importlib.util.spec_from_file_location("lane_board_server", PATH)
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root / "data").mkdir()
        (root / "index.html").write_text("<p>board</p>")
        (root / "data" / "next.json").write_text("{}")
        (root / "data" / "files" / "lane").mkdir(parents=True)
        (root / "data" / "files" / "lane" / "report.md").write_text("BLOCKED | x\n")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(srv.Handler, directory=str(root)))
        cls.port = cls.httpd.server_address[1]
        srv.ALLOWED.add("localhost:%d" % cls.port)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def get(self, path, host=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", host or "localhost:%d" % self.port)
        c.endheaders()
        r = c.getresponse()
        r.read()
        return r

    def test_good_host_is_served(self):
        self.assertEqual(self.get("/").status, 200)

    def test_foreign_host_is_refused_for_get_and_head(self):
        self.assertEqual(self.get("/", host="evil.example").status, 421)
        self.assertEqual(self.get("/", host="evil.example", method="HEAD").status, 421)

    def test_writes_are_refused(self):
        self.assertEqual(self.get("/", method="POST").status, 405)
        self.assertEqual(self.get("/", method="PUT").status, 405)

    def test_folder_listing_is_not_shown(self):
        self.assertEqual(self.get("/data/").status, 404)

    def test_a_lane_report_is_shown_as_text_and_only_read(self):
        r = self.get("/data/files/lane/report.md")
        self.assertEqual(r.status, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/plain"))
        self.assertEqual(self.get("/data/files/lane/report.md", method="PUT").status, 405)
        self.assertEqual(self.get("/data/files/", host="evil.example").status, 421)

    def test_data_is_never_cached_and_policy_headers_are_set(self):
        r = self.get("/data/next.json")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")

    def test_the_page_files_are_rechecked_on_every_load(self):
        r = self.get("/index.html")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")


if __name__ == "__main__":
    unittest.main()

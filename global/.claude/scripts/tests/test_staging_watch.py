"""Tests for staging_watch.py (card 118): a local server that answers, redirects, errors and hangs; nothing leaves the machine."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "staging_watch.py"


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
            return
        if self.path == "/hang":
            time.sleep(3)
            return
        self.send_response(503 if self.path == "/err" else 200)
        self.end_headers()
        self.wfile.write(b"x")

    def log_message(self, *a):
        pass


class Watch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sw-")
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def env(self, **extra):
        e = dict(os.environ)
        e.update(STAGING_WATCH_DIR=self.dir, STAGING_WATCH_TIMEOUT="1", STAGING_WATCH_EVERY="0.1")
        e.pop("STAGING_WATCH_NOW", None)
        e.update(extra)
        return e

    def go(self, *args, **extra):
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True, env=self.env(**extra), timeout=60)

    def targets(self):
        b = self.base
        return f"good={b}/ok redirect={b}/redir bad={b}/err slow={b}/hang dead=http://127.0.0.1:9/"

    def test_run_logs_each_kind_of_drop_and_not_a_redirect(self):
        self.go("--run", "--seconds", "1", STAGING_WATCH_TARGETS=self.targets())
        out = self.go("--drops", "1").stdout
        names = {line.split("\t")[1] for line in out.splitlines()}
        self.assertEqual(names, {"bad", "slow", "dead"})
        self.assertIn("http 503", out)
        self.assertIn("timeout", out)

    def test_status_counts_per_target(self):
        self.go("--run", "--seconds", "1", STAGING_WATCH_TARGETS=self.targets())
        line = self.go("--status").stdout
        self.assertIn("running", line)
        self.assertIn("good 0 drops", line)
        self.assertIn("bad 1 drops of 1 checks", line)

    def test_check_names_a_drop_but_not_a_control_and_is_silent_when_quiet(self):
        self.go("--run", "--seconds", "1", STAGING_WATCH_TARGETS=f"good={self.base}/ok ctl-github={self.base}/err")
        self.assertEqual(self.go("--check").stdout, "")
        self.go("--run", "--seconds", "1", STAGING_WATCH_TARGETS=f"good={self.base}/ok bigcapital={self.base}/err")
        self.assertRegex(self.go("--check").stdout, r"^staging: \d+ drops in the last hour on bigcapital \(")

    def test_check_says_so_when_the_watch_never_ran_or_stopped(self):
        self.assertIn("not running", self.go("--check").stdout)
        self.go("--run", "--seconds", "1", STAGING_WATCH_TARGETS=f"good={self.base}/ok")
        later = str(int(time.time()) + 600)
        self.assertIn("not running", self.go("--check", STAGING_WATCH_NOW=later).stdout)
        self.assertIn("STOPPED", self.go("--status", STAGING_WATCH_NOW=later).stdout)


if __name__ == "__main__":
    unittest.main()

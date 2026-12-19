"""console_cost_all.py: which key it reads (its own key file and nothing else: the backlog env key is no fallback, issue 389), the
report shape lane_board_console.parse_costs reads, and that no key is ever printed. key_from_clip.py --check cost uses it as its test call.

A fake HOME holds a fake backlog_api.py whose env key the local server (standing in for the Console, reached through COST_REPORT_API_URL) would accept, to prove it is never sent; every key is an invented string."""

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))
from tmpdirs import fresh_dir  # noqa: E402
import key_from_clip  # noqa: E402
import lane_board_console  # noqa: E402

TOOL = str(SCRIPTS / "console_cost_all.py")
FILE_KEY = "sk-ant-admin01-FAKE-cost-file-key-0001"
ENV_KEY = "sk-ant-admin01-FAKE-backlog-env-0002"
PLAIN_KEY = "sk-ant-api03-FAKE-not-an-admin-key-0003"   # a real-shaped ordinary key: the cost report takes only Admin keys
CLIP_KEY = "sk-ant-invented-" + "0" * 30   # the shape key_from_clip accepts
REPORT = {"data": [{"starting_at": "2026-12-14T00:00:00Z", "results": [
    {"workspace_id": "wrkspc_abcd1234", "amount": "350.5"}, {"workspace_id": "wrkspc_efgh5678", "amount": "0"}]},
    {"starting_at": "2026-12-15T00:00:00Z", "results": [{"workspace_id": "wrkspc_abcd1234", "amount": "125"}]}]}


class Api(BaseHTTPRequestHandler):
    good = FILE_KEY
    seen = []
    paths = []

    def do_GET(self):
        key = self.headers.get("x-api-key")
        Api.seen.append(key)
        Api.paths.append(self.path)
        ok = key == Api.good
        body = json.dumps(REPORT if ok else {"error": {"type": "authentication_error", "message": "invalid key"}}).encode()
        self.send_response(200 if ok else 401)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


FAKE_BACKLOG_API = """API = "http://127.0.0.1:%d"
def _env():
    %s
"""


class CostAll(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Api)
        cls.port = cls.srv.server_port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)

    def setUp(self):
        self.home = Path(fresh_dir(self))
        Api.good, Api.seen, Api.paths = FILE_KEY, [], []
        self.key_file = self.home / ".config/anthropic/cost-report-admin-key"

    def fake_backlog_api(self, env_key=ENV_KEY):
        """repos/hub/scripts/backlog/backlog_api.py under the fake HOME: the local server's address and, as the env key, env_key (None = no .env file)."""
        d = self.home / "repos/hub/scripts/backlog"
        d.mkdir(parents=True)
        body = "raise FileNotFoundError('no .env')" if env_key is None else "return %r, 'wrkspc_test'" % env_key
        (d / "backlog_api.py").write_text(FAKE_BACKLOG_API % (self.port, body))

    def put_key(self, value, mode=0o600):
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        self.key_file.write_text(value)
        self.key_file.chmod(mode)

    def env(self):
        env = {k: v for k, v in os.environ.items() if k not in ("COST_REPORT_KEY_FILE", "HOME")}
        env.update({"HOME": str(self.home), "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1", "COST_REPORT_API_URL": "http://127.0.0.1:%d" % self.port})
        return env

    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True, env=self.env(), timeout=60)

    def test_the_cost_key_file_is_used_when_it_exists_and_the_env_key_is_not_sent(self):
        self.fake_backlog_api()
        self.put_key(FILE_KEY + "\n")
        r = self.run_tool("2026-12-14")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Api.seen, [FILE_KEY])
        self.assertIn("starting_at=2026-12-14T00:00:00Z", Api.paths[0])

    def test_the_output_keeps_its_shape_and_the_board_parser_reads_it(self):
        self.fake_backlog_api()
        self.put_key(FILE_KEY)
        r = self.run_tool("2026-12-14")
        self.assertEqual(r.stdout.splitlines(), [
            "2026-12-14T00  abcd1234  $3.50", "2026-12-15T00  abcd1234  $1.25",
            "workspace ...abcd1234: $4.75", "all workspaces since 2026-12-14: $4.75"])
        # UTC 2026-12-14T00 = Eastern 2026-12-13; UTC 2026-12-15T00 = Eastern 2026-12-14
        # today = Eastern 2026-12-14, since = Eastern 2026-12-13 (Monday)
        self.assertEqual(lane_board_console.parse_costs(r.stdout, "2026-12-14", "2026-12-13"), (1.25, 1.25))

    def test_no_key_value_is_ever_printed(self):
        self.fake_backlog_api()
        self.put_key(FILE_KEY)
        r = self.run_tool("2026-12-14")
        self.assertNotIn(FILE_KEY, r.stdout + r.stderr)
        Api.good = "something-else"
        r = self.run_tool("2026-12-14")
        self.assertNotIn(FILE_KEY, r.stdout + r.stderr)
        self.assertNotIn(ENV_KEY, r.stdout + r.stderr)

    def test_without_the_key_file_the_backlog_env_key_is_never_sent_and_the_message_names_the_file(self):
        self.fake_backlog_api()
        Api.good = ENV_KEY   # the server would accept it: the script must still not send it
        r = self.run_tool("2026-12-14")
        self.assertEqual((r.returncode, Api.seen, Api.paths), (2, [], []), r.stderr)
        self.assertIn("no cost key: %s is missing or empty" % self.key_file, r.stderr)
        self.assertIn("key_from_clip.py --target %s --check cost" % self.key_file, r.stderr)
        self.assertEqual(r.stderr.splitlines()[-1], "key: source=none admin=no check=none")
        self.assertNotIn(ENV_KEY, r.stdout + r.stderr)

    def test_an_empty_key_file_is_the_same_as_no_key_file_and_no_env_fallback(self):
        self.fake_backlog_api()
        self.put_key("\n")
        Api.good = ENV_KEY
        r = self.run_tool("2026-12-14")
        self.assertEqual((r.returncode, Api.seen), (2, []), r.stderr)
        self.assertIn("no cost key:", r.stderr)

    def test_a_refused_key_exits_1_with_the_http_status_first_on_stderr(self):
        self.fake_backlog_api()
        self.put_key("sk-ant-admin01-FAKE-a-different-key")
        r = self.run_tool("2026-12-14")
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stderr, r"^HTTP 401: authentication_error\n")
        self.assertNotIn("invalid key", r.stderr, "the error type only, never the message text")
        self.assertEqual(lane_board_console.run_costs("2026-12-14", script=TOOL, runner=self._home_runner)[1],
                         "Admin key refused (HTTP 401): revoked, expired or another org")
        self.assertEqual(lane_board_console.run_costs("2026-12-14", script=TOOL, runner=self._home_runner)[2],
                         {"source": "admin-key file", "admin": "yes", "check": ""})

    def _home_runner(self, cmd, **kw):
        return subprocess.run(cmd, env=self.env(), **kw)

    def test_neither_key_source_exits_2_makes_no_request_and_says_needs_an_admin_key(self):
        self.fake_backlog_api(env_key=None)
        r = self.run_tool("2026-12-14")
        self.assertEqual((r.returncode, Api.seen), (2, []))
        self.assertIn("needs an Admin key", r.stderr)
        self.assertIn("key: source=none admin=no", r.stderr)
        out, why, facts = lane_board_console.run_costs("2026-12-14", script=TOOL, runner=self._home_runner)
        self.assertEqual((out, why, facts), (None, "needs an Admin key (none saved)", {"source": "none", "admin": "no", "check": "none"}))
        self.assertEqual(Api.paths, [], "no key at all: no request of any kind")

    def cost_report_calls(self):
        return [p for p in Api.paths if "cost_report" in p]

    def test_a_dead_env_key_is_not_tried_so_no_401_is_ever_shown_for_it(self):
        self.fake_backlog_api(env_key=PLAIN_KEY)          # would get a 401 if it were sent
        r = self.run_tool("2026-12-14")
        self.assertEqual((r.returncode, Api.paths), (2, []), "no request of any kind")
        self.assertNotIn("HTTP 401", r.stderr)
        out, why, facts = lane_board_console.run_costs("2026-12-14", script=TOOL, runner=self._home_runner)
        self.assertEqual((out, why, facts), (None, "needs an Admin key (none saved)", {"source": "none", "admin": "no", "check": "none"}))
        self.assertNotIn(PLAIN_KEY, r.stdout + r.stderr)

    def test_a_key_that_still_works_but_is_not_an_admin_key_says_so(self):
        self.fake_backlog_api()
        self.put_key(PLAIN_KEY)
        Api.good = PLAIN_KEY
        out, why, facts = lane_board_console.run_costs("2026-12-14", script=TOOL, runner=self._home_runner)
        self.assertEqual((out, why), (None, "needs an Admin key (the saved key is not one)"))
        self.assertEqual(facts["check"], "200")
        self.assertEqual(self.cost_report_calls(), [])

    def test_the_api_address_can_only_be_loopback(self):
        env = self.env()
        env["COST_REPORT_API_URL"] = "https://example.invalid"
        r = subprocess.run([sys.executable, "-I", TOOL, "2026-12-14"], capture_output=True, text=True, env=env, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("COST_REPORT_API_URL may only be", r.stderr)

    def test_a_key_file_that_is_not_an_admin_key_is_not_sent_to_the_cost_report_either(self):
        self.fake_backlog_api()
        self.put_key(PLAIN_KEY)
        r = self.run_tool("2026-12-14")
        self.assertEqual((r.returncode, self.cost_report_calls()), (2, []))
        self.assertIn("key: source=admin-key file admin=no check=401", r.stderr)
        self.assertNotIn(PLAIN_KEY, r.stdout + r.stderr)

    def test_the_env_override_names_another_key_file(self):
        self.fake_backlog_api()
        other = self.home / "scratch-key"
        other.write_text(FILE_KEY + "\n")
        env = self.env()
        env["COST_REPORT_KEY_FILE"] = str(other)
        r = subprocess.run([sys.executable, "-I", TOOL, "2026-12-14"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual((r.returncode, Api.seen), (0, [FILE_KEY]), r.stderr)

    def test_key_from_clip_check_cost_answers_only_a_status_and_exit_0_on_a_200(self):
        self.fake_backlog_api()
        self.put_key(FILE_KEY)
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "NO_PROXY": "127.0.0.1", "COST_REPORT_API_URL": "http://127.0.0.1:%d" % self.port}):
            status, rc = key_from_clip.test_call(self.key_file, "cost")
        self.assertEqual((status, rc), ("HTTP 200 cost report answered", 0))
        self.assertEqual(Api.seen, [FILE_KEY])

    def test_key_from_clip_check_cost_says_when_the_key_is_not_an_admin_key(self):
        self.fake_backlog_api()
        self.put_key(PLAIN_KEY)
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "NO_PROXY": "127.0.0.1", "COST_REPORT_API_URL": "http://127.0.0.1:%d" % self.port}):
            status, rc = key_from_clip.test_call(self.key_file, "cost")
        self.assertEqual(status, "needs an Admin key: that key is not one (Admin keys start sk-ant-admin), nothing was sent")
        self.assertEqual((rc, self.cost_report_calls()), (2, []))
        self.assertNotIn(PLAIN_KEY, status)

    def test_key_from_clip_check_cost_exit_2_path_on_a_refusal_prints_no_key(self):
        self.fake_backlog_api()
        self.put_key("sk-ant-admin01-FAKE-a-different-key")
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "NO_PROXY": "127.0.0.1", "COST_REPORT_API_URL": "http://127.0.0.1:%d" % self.port}):
            status, rc = key_from_clip.test_call(self.key_file, "cost")
        self.assertEqual(status, "HTTP 401 the cost report refused the key")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("sk-ant-admin01-FAKE-a-different-key", status)

    def test_key_from_clip_defaults_the_cost_check_to_the_cost_key_file(self):
        self.assertEqual(key_from_clip.COST_TARGET.name, "cost-report-admin-key")
        with mock.patch.object(key_from_clip, "read_clipboard", return_value=CLIP_KEY + "\n"), \
                mock.patch.object(key_from_clip, "clear_clipboard", return_value=True), \
                mock.patch.object(key_from_clip, "test_call", return_value=("HTTP 200 cost report answered", 0)) as call, \
                mock.patch.object(sys, "argv", ["key_from_clip.py", "--target", str(self.key_file), "--check", "cost"]):
            self.assertEqual(key_from_clip.main(), 0)
        call.assert_called_once_with(self.key_file, "cost")
        self.assertEqual(self.key_file.read_text().strip(), CLIP_KEY)
        self.assertEqual(oct(self.key_file.stat().st_mode & 0o777), "0o600")

    def test_key_from_clip_check_cost_returns_2_when_written_but_refused(self):
        with mock.patch.object(key_from_clip, "read_clipboard", return_value=CLIP_KEY), \
                mock.patch.object(key_from_clip, "clear_clipboard", return_value=True), \
                mock.patch.object(key_from_clip, "test_call", return_value=("HTTP 401 the cost report refused the key", 1)), \
                mock.patch.object(sys, "argv", ["key_from_clip.py", "--target", str(self.key_file), "--check", "cost"]):
            self.assertEqual(key_from_clip.main(), 2)


class Header(unittest.TestCase):
    def test_script_header_has_a_use_when_line_for_the_tools_catalog(self):
        text = Path(TOOL).read_text()
        self.assertIn("Use when:", text.split('"""')[1])


if __name__ == "__main__":
    unittest.main()

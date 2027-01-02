"""Tests for nextcloud_login_flow.py. The server is a fake one on the loopback address, the clipboard script is a stand-in, and the
sleep between polls is replaced: nothing here reaches a real network, a real clipboard or a real Nextcloud."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tmpdirs import fresh_dir

import nextcloud_login_flow as nc

TOKEN = "fake-poll-token-aaaa"
LOGIN_PATH = "/login/v2/flow/FLOWSECRET-aaaa"
APP_PASSWORD = "fake-app-password-bbbb"
LOGIN_NAME = "reader.agent"
USER_ID = "readeragent01"


class FakeNextcloud:
    """State and behaviour of the fake server; one instance is shared by the handler."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.requests = []        # (method, path, headers dict, body str)
        self.polls_before_grant = 2   # this many 404s, then 200
        self.poll_status = None   # force a status on every poll
        self.start_status = 200
        self.server_in_answer = None   # None: the fake's own address
        self.endpoint_host = None      # None: the fake's own address
        self.check_status = 200


STATE = FakeNextcloud()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, obj=None, headers=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _record(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode() if n else ""
        STATE.requests.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        return body

    @property
    def me(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def do_POST(self):
        body = self._record()
        if self.path == "/index.php/login/v2":
            if STATE.start_status != 200:
                return self._send(STATE.start_status)
            host = STATE.endpoint_host or self.me
            return self._send(200, {"poll": {"token": TOKEN, "endpoint": host + "/login/v2/poll"}, "login": self.me + LOGIN_PATH})
        if self.path == "/login/v2/poll":
            if urllib.parse.parse_qs(body).get("token") != [TOKEN]:
                return self._send(404)
            if STATE.poll_status:
                return self._send(STATE.poll_status)
            polls = sum(1 for r in STATE.requests if r[1] == "/login/v2/poll")
            if polls <= STATE.polls_before_grant:
                return self._send(404)
            return self._send(200, {"server": STATE.server_in_answer or self.me, "loginName": LOGIN_NAME, "appPassword": APP_PASSWORD})
        self._send(404)

    def do_GET(self):
        self._record()
        if self.path == "/ocs/v2.php/cloud/user?format=json":
            if STATE.check_status != 200:
                return self._send(STATE.check_status)
            return self._send(200, {"ocs": {"meta": {"status": "ok"}, "data": {"id": USER_ID}}})
        if self.path == "/redirect-me":
            return self._send(302, headers={"Location": "http://127.0.0.1:1/elsewhere"})
        self._send(404)


def git(*args, cwd):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
    subprocess.run(["git", *args], cwd=cwd, check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"
        t = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        t.start()
        cls.addClassCleanup(t.join, 5)
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    def setUp(self):
        STATE.reset()
        self.dir = fresh_dir(self)
        self.env = os.path.join(self.dir, "app.env")
        self.clip_calls = []
        self.clip_rc = 0
        self.sleeps = []
        self.clock = [0.0]

        real_run = subprocess.run

        def fake_run(cmd, *a, **k):
            if cmd and cmd[0] == nc.CLIP_PUT:
                self.clip_calls.append((cmd, k.get("input")))
                return subprocess.CompletedProcess(cmd, self.clip_rc)
            return real_run(cmd, *a, **k)

        def fake_sleep(s):
            self.sleeps.append(s)
            self.clock[0] += s

        for p in (mock.patch.object(nc.subprocess, "run", fake_run),
                  mock.patch.object(nc, "_sleep", fake_sleep),
                  mock.patch.object(nc, "_now", lambda: self.clock[0])):
            p.start()
            self.addCleanup(p.stop)

    def run_main(self, *extra, base=None, prefix="EDUITY_NEXTCLOUD", env=None):
        argv = ["--base", base or self.base, "--env-file", env or self.env, "--prefix", prefix, *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nc.main(argv)
        return code, out.getvalue(), err.getvalue()

    def read_env(self):
        return Path(self.env).read_text()

    def assert_no_secret(self, *texts):
        for t in texts:
            for secret in (TOKEN, LOGIN_PATH, "FLOWSECRET", APP_PASSWORD, LOGIN_NAME, "login/v2/poll"):
                self.assertNotIn(secret, t)


class TestFlow(Base):
    def test_full_flow_writes_three_keys_and_reads_back(self):
        code, out, err = self.run_main("--app-name", "NX-01 test reader")
        self.assertEqual(code, 0, err)
        lines = self.read_env().splitlines()
        self.assertEqual(lines[-3:], [f"EDUITY_NEXTCLOUD_URL={self.base}", f"EDUITY_NEXTCLOUD_USER={LOGIN_NAME}",
                                      f"EDUITY_NEXTCLOUD_APP_PASSWORD={APP_PASSWORD}"])
        self.assertRegex(lines[-4], r"^# EDUITY_NEXTCLOUD Nextcloud app password from Login Flow v2, \d{4}-\d\d-\d\d$")
        self.assertIn(f"Saved 3 keys; sign-in check: OK (user id length {len(USER_ID)})", out)
        self.assertIn("Login link on your clipboard: open it, sign in, press Grant access.", out)

    def test_start_uses_app_name_as_user_agent_and_polls_with_token(self):
        self.run_main("--app-name", "NX-01 test reader")
        start = STATE.requests[0]
        self.assertEqual((start[0], start[1]), ("POST", "/index.php/login/v2"))
        self.assertEqual(start[2]["user-agent"], "NX-01 test reader")
        polls = [r for r in STATE.requests if r[1] == "/login/v2/poll"]
        self.assertTrue(all(urllib.parse.parse_qs(r[3]) == {"token": [TOKEN]} for r in polls))

    def test_login_url_goes_to_clipboard_on_stdin_not_argv(self):
        self.run_main()
        self.assertEqual(len(self.clip_calls), 1)
        cmd, given = self.clip_calls[0]
        self.assertEqual(cmd, [nc.CLIP_PUT])
        self.assertEqual(given, (self.base + LOGIN_PATH).encode())

    def test_404_then_200_polls_every_five_seconds(self):
        STATE.polls_before_grant = 3
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        polls = [r for r in STATE.requests if r[1] == "/login/v2/poll"]
        self.assertEqual(len(polls), 4)
        self.assertEqual(self.sleeps, [5, 5, 5])

    def test_readback_uses_new_pair_and_ocs_header(self):
        self.run_main()
        get = [r for r in STATE.requests if r[0] == "GET"][0]
        self.assertEqual(get[1], "/ocs/v2.php/cloud/user?format=json")
        self.assertEqual(get[2]["ocs-apirequest"], "true")
        import base64
        self.assertEqual(get[2]["authorization"], "Basic " + base64.b64encode(f"{LOGIN_NAME}:{APP_PASSWORD}".encode()).decode())

    def test_timeout_saves_nothing_and_exits_4(self):
        STATE.polls_before_grant = 10 ** 6
        code, out, err = self.run_main("--timeout-min", "1")
        self.assertEqual(code, 4)
        self.assertFalse(os.path.exists(self.env))
        self.assertIn("timed out", err)
        self.assertLessEqual(len(self.sleeps), 12)

    def test_poll_refused_stops(self):
        STATE.poll_status = 403
        code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 403", err)
        self.assertFalse(os.path.exists(self.env))

    def test_poll_server_error_is_retried(self):
        STATE.poll_status = 503
        code, out, err = self.run_main("--timeout-min", "0.2")
        self.assertEqual(code, 4)
        self.assertGreater(len(self.sleeps), 1)

    def test_start_failure(self):
        STATE.start_status = 500
        code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 500", err)
        self.assertEqual(self.clip_calls, [])

    def test_clipboard_failure_exits_3_and_never_polls(self):
        self.clip_rc = 2
        code, out, err = self.run_main()
        self.assertEqual(code, 3)
        self.assertFalse([r for r in STATE.requests if r[1] == "/login/v2/poll"])
        self.assert_no_secret(out, err)
        self.assertNotIn("Login link on your clipboard", out)

    def test_readback_failure_exits_2_but_keys_stay_saved(self):
        STATE.check_status = 401
        code, out, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("HTTP 401", err)
        self.assertIn(f"EDUITY_NEXTCLOUD_APP_PASSWORD={APP_PASSWORD}", self.read_env())

    def test_endpoint_on_another_host_is_refused(self):
        STATE.endpoint_host = "http://localhost:1"   # same machine, different host name: the token must not go there
        code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("another host", err)
        self.assertEqual(self.clip_calls, [])

    def test_server_in_answer_on_another_address_uses_base(self):
        STATE.server_in_answer = "https://other.example.test"
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn(f"EDUITY_NEXTCLOUD_URL={self.base}\n", self.read_env())
        self.assertNotIn("other.example", self.read_env())
        self.assertIn("used --base", out)

    def test_trailing_slash_in_server_answer_is_dropped(self):
        STATE.server_in_answer = self.base + "/"
        self.run_main()
        self.assertIn(f"EDUITY_NEXTCLOUD_URL={self.base}\n", self.read_env())

    def test_redirects_are_not_followed(self):
        status, _ = nc.http("GET", self.base + "/redirect-me", {})
        self.assertEqual(status, 302)

    def test_network_error_is_a_fixed_message(self):
        with self.assertRaises(nc.Fail) as cm:
            nc.http("GET", "http://127.0.0.1:1/x", {})
        self.assertIn("network error", str(cm.exception))

    def test_http_base_only_on_loopback(self):
        code, _, err = self.run_main(base="http://go.example.test")
        self.assertEqual(code, 1)
        self.assertIn("must be https", err)
        self.assertEqual(STATE.requests, [])

    def test_bad_prefix_and_timeout(self):
        self.assertEqual(self.run_main(prefix="bad prefix")[0], 1)
        self.assertEqual(self.run_main("--timeout-min", "0")[0], 1)
        self.assertEqual(STATE.requests, [])


class TestEnvWrite(Base):
    def test_append_to_existing_file_keeps_other_lines_and_mode(self):
        Path(self.env).write_text("OTHER=keep me\n# a comment\n")
        os.chmod(self.env, 0o640)
        self.assertEqual(self.run_main()[0], 0)
        text = self.read_env()
        self.assertTrue(text.startswith("OTHER=keep me\n# a comment\n\n# EDUITY_NEXTCLOUD Nextcloud app password from Login Flow v2, "))
        self.assertEqual(stat.S_IMODE(os.stat(self.env).st_mode), 0o640)

    def test_new_file_is_mode_0600(self):
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.env).st_mode), 0o600)

    def test_replace_existing_keys_in_place_without_a_new_comment(self):
        Path(self.env).write_text("A=1\nEDUITY_NEXTCLOUD_URL=https://old.example.test\nB=2\n"
                                  "export EDUITY_NEXTCLOUD_USER=olduser\nEDUITY_NEXTCLOUD_APP_PASSWORD=oldpw\n"
                                  "EDUITY_NEXTCLOUD_USER=duplicate\nC=3\n")
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.read_env(), f"A=1\nEDUITY_NEXTCLOUD_URL={self.base}\nB=2\nEDUITY_NEXTCLOUD_USER={LOGIN_NAME}\n"
                                          f"EDUITY_NEXTCLOUD_APP_PASSWORD={APP_PASSWORD}\nC=3\n")

    def test_some_keys_present_missing_ones_appended(self):
        Path(self.env).write_text("EDUITY_NEXTCLOUD_URL=https://old.example.test")   # no trailing newline
        self.assertEqual(self.run_main()[0], 0)
        lines = self.read_env().splitlines()
        self.assertEqual(lines[0], f"EDUITY_NEXTCLOUD_URL={self.base}")
        self.assertEqual(lines[-2:], [f"EDUITY_NEXTCLOUD_USER={LOGIN_NAME}", f"EDUITY_NEXTCLOUD_APP_PASSWORD={APP_PASSWORD}"])

    def test_similar_prefix_is_not_touched(self):
        Path(self.env).write_text("EDUITY_NEXTCLOUD_URL_OLD=keep\nXEDUITY_NEXTCLOUD_USER=keep\n")
        self.run_main()
        self.assertTrue(self.read_env().startswith("EDUITY_NEXTCLOUD_URL_OLD=keep\nXEDUITY_NEXTCLOUD_USER=keep\n"))

    def test_symlink_is_written_through(self):
        real = os.path.join(self.dir, "real.env")
        Path(real).write_text("X=1\n")
        os.symlink(real, self.env)
        self.assertEqual(self.run_main()[0], 0)
        self.assertTrue(os.path.islink(self.env))
        self.assertIn(APP_PASSWORD, Path(real).read_text())

    def test_no_temp_file_left_behind(self):
        self.run_main()
        self.assertEqual(os.listdir(self.dir), ["app.env"])

    def test_failed_write_leaves_original_and_no_temp(self):
        Path(self.env).write_text("KEEP=1\n")
        with mock.patch.object(nc.os, "replace", side_effect=OSError("boom")):
            code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertEqual(self.read_env(), "KEEP=1\n")
        self.assertEqual(os.listdir(self.dir), ["app.env"])
        self.assert_no_secret(out, err)

    def test_value_with_spaces_is_quoted_and_newline_refused(self):
        nc.write_env(self.env, "P", {"P_USER": "a b#c"})
        self.assertIn("P_USER='a b#c'\n", self.read_env())
        with self.assertRaises(nc.Fail):
            nc.write_env(self.env, "P", {"P_USER": "a\nb"})


class TestTrackedRefusal(Base):
    def test_tracked_env_file_is_refused_before_any_request(self):
        repo = os.path.join(self.dir, "repo")
        os.mkdir(repo)
        git("init", "-q", cwd=repo)
        env = os.path.join(repo, ".env")
        Path(env).write_text("A=1\n")
        git("add", ".env", cwd=repo)
        code, out, err = self.run_main(env=env)
        self.assertEqual(code, 1)
        self.assertIn("tracked by git", err)
        self.assertEqual(STATE.requests, [])
        self.assertEqual(self.clip_calls, [])
        self.assertEqual(Path(env).read_text(), "A=1\n")

    def test_tracked_through_a_symlink_is_refused(self):
        repo = os.path.join(self.dir, "repo")
        os.mkdir(repo)
        git("init", "-q", cwd=repo)
        Path(repo, ".env").write_text("A=1\n")
        git("add", ".env", cwd=repo)
        link = os.path.join(self.dir, "link.env")
        os.symlink(os.path.join(repo, ".env"), link)
        self.assertEqual(self.run_main(env=link)[0], 1)
        self.assertEqual(STATE.requests, [])

    def test_git_trouble_refuses_instead_of_assuming_untracked(self):
        def answer(rev_rc, rev_err, ls_rc=1):
            def run(cmd, *a, **k):
                if "rev-parse" in cmd:
                    return subprocess.CompletedProcess(cmd, rev_rc, b"", rev_err)
                return subprocess.CompletedProcess(cmd, ls_rc, b"", b"")
            return run
        env = os.path.join(self.dir, "x.env")
        cases = {"git refuses to open the repo": answer(128, b"fatal: detected dubious ownership in repository"),
                 "ls-files exits 128": answer(0, b"", 128),
                 "git missing": mock.Mock(side_effect=FileNotFoundError)}
        for name, fake in cases.items():
            with self.subTest(name), mock.patch.object(nc.subprocess, "run", fake):
                with self.assertRaises(nc.Fail):
                    nc.env_file_tracked(env)
        with mock.patch.object(nc.subprocess, "run", answer(128, b"fatal: not a git repository (or any of the parent directories): .git")):
            self.assertFalse(nc.env_file_tracked(env))

    def test_missing_folder_refuses_before_any_request(self):
        code, out, err = self.run_main(env=os.path.join(self.dir, "nope", "x.env"))
        self.assertEqual(code, 1)
        self.assertIn("folder does not exist", err)
        self.assertEqual(STATE.requests, [])

    def test_untracked_file_inside_a_repo_is_allowed(self):
        repo = os.path.join(self.dir, "repo")
        os.mkdir(repo)
        git("init", "-q", cwd=repo)
        Path(repo, ".gitignore").write_text(".env\n")
        env = os.path.join(repo, ".env")
        Path(env).write_text("A=1\n")
        self.assertEqual(self.run_main(env=env)[0], 0)
        self.assertIn(APP_PASSWORD, Path(env).read_text())


class TestNothingSecretIsShown(Base):
    def test_success_output_has_no_secret(self):
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assert_no_secret(out, err)
        self.assertNotIn(self.base + "/", out + err)

    def test_every_failure_path_has_no_secret(self):
        cases = [dict(poll_status=403), dict(start_status=500), dict(check_status=500), dict(polls_before_grant=10 ** 6)]
        for c in cases:
            with self.subTest(case=c):
                STATE.reset()
                self.clock[0] = 0.0
                for k, v in c.items():
                    setattr(STATE, k, v)
                if os.path.exists(self.env):
                    os.unlink(self.env)
                code, out, err = self.run_main("--timeout-min", "1")
                self.assertNotEqual(code, 0)
                self.assert_no_secret(out, err)

    def test_unexpected_exception_prints_class_name_only(self):
        with mock.patch.object(nc, "start_flow", side_effect=RuntimeError(f"leak {APP_PASSWORD} {TOKEN}")):
            code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError", err)
        self.assert_no_secret(out, err)

    def test_garbled_poll_answer_is_not_echoed(self):
        with mock.patch.object(nc, "http", return_value=(200, f"not json {APP_PASSWORD}".encode())), \
                mock.patch.object(nc, "start_flow", return_value=(TOKEN, self.base + "/p", self.base + LOGIN_PATH)):
            code, out, err = self.run_main()
        self.assertEqual(code, 1)
        self.assert_no_secret(out, err)

    def test_readback_failure_message_has_no_secret(self):
        STATE.check_status = 403
        code, out, err = self.run_main()
        self.assertEqual(code, 2)
        self.assert_no_secret(out, err)


if __name__ == "__main__":
    unittest.main()

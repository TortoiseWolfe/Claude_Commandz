"""twilio_sign_in.py: the --page flag and the pages command. No network, no browser; the guard config is a temp file."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

# CI installs only pytest; the script imports websockets at the top, and these tests never open a socket.
sys.modules.setdefault("websockets", types.ModuleType("websockets"))

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "twilio_sign_in.py")
spec = importlib.util.spec_from_file_location("twilio_sign_in", SCRIPT)
tsi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tsi)

TWILIO_URL = "https://www.twilio.com/login"
TWILIO_BOX = "input[type=email], input[name=email], input[name*=email i]:not([name*=code i])"
SENDGRID_URL = "https://login.sendgrid.com/login/identifier"
SENDGRID_BOX = "input[name=username]"
FAKE_ADDRESS = "owner@example.com"


class FakePage:
    """Stands in for Page: records what the script types and presses."""
    log = []

    def __init__(self, ws):
        pass

    async def call(self, method, params=None):
        return {}

    async def wait_for(self, expr, secs):
        FakePage.log.append(("wait_for", expr))
        return True

    async def type_into(self, selector, text):
        FakePage.log.append(("type_into", selector, text))

    async def click_text(self, pattern):
        return "clicked"

    async def describe(self, shot):
        pass


class FakeConnect:
    def __init__(self, url, **kw):
        pass

    async def __aenter__(self):
        return object()

    async def __aexit__(self, *a):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = os.path.join(self.tmp.name, "identity-guard.json")
        self.opened, self.addr_reads = [], []
        FakePage.log = []
        patches = [
            mock.patch.object(tsi, "GUARD_CONFIG", self.cfg),
            mock.patch.object(tsi, "address", self._address),
            mock.patch.object(tsi, "open_tab", self._open_tab),
            mock.patch.object(tsi, "Page", FakePage),
            mock.patch.object(tsi.websockets, "connect", FakeConnect, create=True),
            mock.patch.object(tsi.asyncio, "sleep", self._no_sleep),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    async def _no_sleep(self, *_):
        return None

    def _address(self):
        self.addr_reads.append(1)
        return FAKE_ADDRESS

    def _open_tab(self, url=TWILIO_URL):
        self.opened.append(url)
        return {"webSocketDebuggerUrl": "ws://unused"}

    def write_cfg(self, data):
        with open(self.cfg, "w") as f:
            json.dump(data, f)

    def run_cmd(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["twilio_sign_in.py", *args]), contextlib.redirect_stdout(out):
            try:
                code = asyncio.run(tsi.main())
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()


class PagesCommand(Base):
    def test_key_absent_lists_only_twilio(self):
        self.write_cfg({"draft_recipient": "x", "allow_scripts": []})
        code, out = self.run_cmd("pages")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "allowed pages: twilio")

    def test_config_missing_lists_only_twilio(self):
        code, out = self.run_cmd("pages")
        self.assertEqual((code, out.strip()), (0, "allowed pages: twilio"))

    def test_key_present_lists_sendgrid_too(self):
        self.write_cfg({"twilio_sign_in_pages": ["sendgrid"]})
        code, out = self.run_cmd("pages")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "allowed pages: twilio, sendgrid")

    def test_pages_opens_no_tab_and_reads_no_address(self):
        self.write_cfg({"twilio_sign_in_pages": ["sendgrid"]})
        self.run_cmd("pages")
        self.assertEqual((self.opened, self.addr_reads), ([], []))

    def test_malformed_key_allows_nothing_extra(self):
        for bad in ("sendgrid", {"sendgrid": True}, None, 3):
            self.write_cfg({"twilio_sign_in_pages": bad})
            self.assertEqual(self.run_cmd("pages")[1].strip(), "allowed pages: twilio", bad)

    def test_unreadable_config_allows_nothing_extra(self):
        with open(self.cfg, "w") as f:
            f.write("{not json")
        self.assertEqual(self.run_cmd("pages")[1].strip(), "allowed pages: twilio")


class SendgridGate(Base):
    def test_key_absent_refuses_before_tab_or_address(self):
        self.write_cfg({"allow_scripts": []})
        code, out = self.run_cmd("ident", "--page", "sendgrid")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("BLOCKED"), out)
        self.assertEqual((self.opened, self.addr_reads, FakePage.log), ([], [], []))

    def test_config_missing_refuses(self):
        code, out = self.run_cmd("ident", "--page", "sendgrid")
        self.assertEqual(code, 1)
        self.assertEqual((self.opened, self.addr_reads), ([], []))

    def test_key_without_sendgrid_refuses(self):
        self.write_cfg({"twilio_sign_in_pages": ["twilio"]})
        code, _ = self.run_cmd("ident", "--page", "sendgrid")
        self.assertEqual(code, 1)
        self.assertEqual((self.opened, self.addr_reads), ([], []))

    def test_key_present_opens_sendgrid_and_types_in_username_box(self):
        self.write_cfg({"twilio_sign_in_pages": ["sendgrid"]})
        code, out = self.run_cmd("ident", "--page", "sendgrid")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.opened, [SENDGRID_URL])
        self.assertEqual(self.addr_reads, [1])
        self.assertIn(("type_into", SENDGRID_BOX, FAKE_ADDRESS), FakePage.log)
        self.assertNotIn(FAKE_ADDRESS, out)

    def test_flag_may_follow_the_screenshot_path(self):
        self.write_cfg({"twilio_sign_in_pages": ["sendgrid"]})
        code, _ = self.run_cmd("ident", os.path.join(self.tmp.name, "s.png"), "--page", "sendgrid")
        self.assertEqual(code, 0)
        self.assertEqual(self.opened, [SENDGRID_URL])

    def test_unknown_page_refused_even_when_listed(self):
        self.write_cfg({"twilio_sign_in_pages": ["nowhere"]})
        code, out = self.run_cmd("ident", "--page", "nowhere")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("BLOCKED"), out)
        self.assertEqual((self.opened, self.addr_reads), ([], []))


class DefaultPageUnchanged(Base):
    def check_default(self, *args):
        code, out = self.run_cmd(*args)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.opened, [TWILIO_URL])
        self.assertIn(("type_into", TWILIO_BOX, FAKE_ADDRESS), FakePage.log)
        self.assertNotIn(FAKE_ADDRESS, out)

    def test_no_flag_key_absent(self):
        self.write_cfg({})
        self.check_default("ident")

    def test_no_flag_config_missing(self):
        self.check_default("ident")

    def test_explicit_twilio_key_absent(self):
        self.write_cfg({})
        self.check_default("ident", "--page", "twilio")

    def test_no_flag_key_present(self):
        self.write_cfg({"twilio_sign_in_pages": ["sendgrid"]})
        self.check_default("ident")

    def test_selectors_and_urls_are_the_old_ones(self):
        self.assertEqual(tsi.LOGIN, TWILIO_URL)
        self.assertEqual(tsi.EMAIL_BOX, TWILIO_BOX)
        self.assertEqual(tsi.PAGES["twilio"], (TWILIO_URL, TWILIO_BOX))
        self.assertEqual(tsi.PAGES["sendgrid"], (SENDGRID_URL, SENDGRID_BOX))

    def test_open_tab_default_url_is_twilio(self):
        import inspect
        self.assertEqual(inspect.signature(tsi.open_tab).parameters["url"].default, TWILIO_URL)


if __name__ == "__main__":
    unittest.main()

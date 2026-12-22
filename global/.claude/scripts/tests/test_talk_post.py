"""Tests for talk_post.py. The HTTP layer is mocked: nothing here reaches a network."""
import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tmpdirs import fresh_dir

import talk_post

PASSWORD = "hunter2-not-a-real-password"
CREDS = {"URL": "https://talk.example.test", "USER": "agent", "PASS": PASSWORD}
GOOD = "Thanks, that works for us. We will look at it tonight."
ROOM = "abc123xy"


def ocs(data):
    return {"ocs": {"meta": {"status": "ok"}, "data": data}}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = fresh_dir(self)
        p = mock.patch.dict(os.environ, {"TALK_STATE_DIR": self.dir})
        p.start()
        self.addCleanup(p.stop)
        self.text_file = os.path.join(self.dir, "reply.txt")
        Path(self.text_file).write_text(GOOD + "\n")

    def run_main(self, *extra, text=None, on_word: "str | None" = "go ahead and post it", server=None):
        if text is not None:
            Path(self.text_file).write_text(text)
        argv = ["--env", "unused.env", "--room", ROOM, "--text-file", self.text_file, *extra]
        if on_word is not None:
            argv += ["--on-word", on_word]
        out, err = io.StringIO(), io.StringIO()
        calls = []

        def fake_call(c, method, path, body=None):
            calls.append((method, path, body))
            return server(method, path, body)

        patches = [mock.patch.object(talk_post, "read_env", return_value=dict(CREDS)),
                   mock.patch.object(talk_post, "call", side_effect=fake_call)]
        code = None
        with contextlib.ExitStack() as stack:
            read_env, _ = [stack.enter_context(p) for p in patches]
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                code = talk_post.main(argv)
            except SystemExit as e:
                code = e.code if e.code is not None else 0
            self.read_env = read_env
        self.out, self.err, self.calls = out.getvalue(), err.getvalue(), calls
        return code

    def log_rows(self):
        path = Path(self.dir) / "talk-post-log.tsv"
        return [ln.split("\t") for ln in path.read_text().splitlines()] if path.exists() else []


def good_server(mid=77, reply_to=None, text=GOOD, in_room_text=None, in_room=True):
    def server(method, path, body):
        if method == "POST":
            return ocs({"id": mid, "message": text})
        row = {"id": mid, "message": text if in_room_text is None else in_room_text}
        if reply_to is not None:
            row["parent"] = {"id": reply_to}
        return ocs([row] if in_room else [])
    return server


class Refusals(Base):
    def test_refuses_without_on_word(self):
        code = self.run_main(on_word=None, server=good_server())
        self.assertNotEqual(code, 0)
        self.assertIn("--on-word", str(code))
        self.assertEqual(self.calls, [])
        self.read_env.assert_not_called()
        self.assertEqual(self.log_rows()[0][1], "refused")

    def test_refuses_a_blank_on_word(self):
        code = self.run_main(on_word="   ", server=good_server())
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls, [])

    def test_refuses_on_a_voice_check_fail(self):
        code = self.run_main(text="## Heading\n\n**Furthermore**, this is a robust, seamless, comprehensive solution — truly.",
                             server=good_server())
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls, [])
        self.read_env.assert_not_called()
        self.assertEqual(self.log_rows()[0][1], "refused")

    def test_refuses_a_bad_room_token(self):
        argv = ["--env", "x", "--room", "../evil", "--text-file", self.text_file, "--on-word", "yes"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            talk_post.main(argv)
        self.assertIn("room token", str(raised.exception))


class Posting(Base):
    def test_posts_and_prints_the_link(self):
        code = self.run_main(server=good_server(mid=77))
        self.assertEqual(code, 0)
        self.assertIn(f"POSTED 77 https://talk.example.test/call/{ROOM}#message_77", self.out)
        method, path, body = self.calls[0]
        self.assertEqual((method, path), ("POST", f"/ocs/v2.php/apps/spreed/api/v1/chat/{ROOM}"))
        self.assertEqual(body, {"message": GOOD})
        row = self.log_rows()[0]
        self.assertEqual(row[1:3], ["posted", ROOM])
        self.assertEqual(row[4], "77")
        self.assertEqual(row[5], "go ahead and post it")
        self.assertNotIn(GOOD, "\t".join(row))

    def test_sends_reply_to(self):
        code = self.run_main("--reply-to", "55", server=good_server(mid=78, reply_to=55))
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0][2], {"message": GOOD, "replyTo": 55})

    def test_not_proven_when_the_reply_is_not_attached_to_its_parent(self):
        code = self.run_main("--reply-to", "55", server=good_server(mid=78, reply_to=None))
        self.assertEqual(code, talk_post.EXIT_UNPROVEN)
        self.assertIn("NOT PROVEN", self.out)

    def test_not_proven_on_a_mismatched_answer(self):
        code = self.run_main(server=good_server(text="something else entirely"))
        self.assertEqual(code, talk_post.EXIT_UNPROVEN)
        self.assertIn("NOT PROVEN", self.out)
        self.assertNotIn("POSTED", self.out)
        self.assertEqual(self.log_rows()[0][1], "unproven")

    def test_not_proven_when_the_room_reads_differently(self):
        code = self.run_main(server=good_server(in_room_text="edited by someone"))
        self.assertEqual(code, talk_post.EXIT_UNPROVEN)
        self.assertIn("NOT PROVEN", self.out)

    def test_not_proven_when_the_message_is_not_in_the_room(self):
        code = self.run_main(server=good_server(in_room=False))
        self.assertEqual(code, talk_post.EXIT_UNPROVEN)

    def test_not_proven_when_the_answer_has_no_id(self):
        def server(method, path, body):
            return ocs({"message": GOOD}) if method == "POST" else ocs([])
        self.assertEqual(self.run_main(server=server), talk_post.EXIT_UNPROVEN)

    def test_not_proven_when_the_readback_is_refused(self):
        def server(method, path, body):
            if method == "POST":
                return ocs({"id": 9, "message": GOOD})
            raise SystemExit("talk_post: GET chat: HTTP 403")
        self.assertEqual(self.run_main(server=server), talk_post.EXIT_UNPROVEN)
        self.assertEqual(len([c for c in self.calls if c[0] == "POST"]), 1)   # never posted twice

    def test_a_refused_post_is_an_ordinary_failure(self):
        def server(method, path, body):
            raise SystemExit("talk_post: POST chat: HTTP 403")
        code = self.run_main(server=server)
        self.assertIn("HTTP 403", str(code))
        self.assertEqual(self.log_rows()[0][1], "failed")

    def test_a_gateway_error_on_the_post_is_not_proven(self):
        def server(method, path, body):
            raise talk_post.MaybeTaken("POST chat: HTTP 502")
        self.assertEqual(self.run_main(server=server), talk_post.EXIT_UNPROVEN)
        self.assertEqual(self.log_rows()[0][1], "unproven")

    def test_a_timeout_after_the_post_is_not_proven_and_never_retried_as_a_failure(self):
        # issue 551: urlopen's timeout while reading the answer used to read as "failed before anything was sent" (exit 1)
        def server(method, path, body):
            raise TimeoutError("timed out")
        self.assertEqual(self.run_main(server=server), talk_post.EXIT_UNPROVEN)
        self.assertEqual(self.log_rows()[0][1], "unproven")
        self.assertIn("NOT PROVEN", self.out)
        self.assertNotIn("before anything was sent", self.err)

    def test_a_dropped_connection_after_the_post_is_not_proven(self):
        def server(method, path, body):
            raise ConnectionResetError("reset")
        self.assertEqual(self.run_main(server=server), talk_post.EXIT_UNPROVEN)
        self.assertEqual(self.log_rows()[0][1], "unproven")

    def test_never_prints_the_password(self):
        self.run_main(server=good_server(text="different"))
        self.run_main(server=good_server())
        self.run_main(on_word=None, server=good_server())
        self.assertNotIn(PASSWORD, self.out + self.err)
        self.assertNotIn(PASSWORD, (Path(self.dir) / "talk-post-log.tsv").read_text())


class DryRun(Base):
    def test_dry_run_prints_the_request_and_sends_nothing(self):
        code = self.run_main("--dry-run", "--reply-to", "55", server=good_server())
        self.assertEqual(code, 0)
        self.assertEqual(self.calls, [])
        self.read_env.assert_not_called()
        self.assertIn(f"/ocs/v2.php/apps/spreed/api/v1/chat/{ROOM}", self.out)
        self.assertIn('"replyTo": 55', self.out)
        self.assertNotIn("talk.example.test", self.out)
        self.assertEqual(self.log_rows(), [])

    def test_dry_run_still_refuses_without_on_word_and_on_a_voice_fail(self):
        self.assertNotEqual(self.run_main("--dry-run", on_word=None, server=good_server()), 0)
        self.assertNotEqual(self.run_main("--dry-run", text="**Furthermore**, a robust, seamless solution — truly.",
                                          server=good_server()), 0)
        self.assertEqual(self.calls, [])


class Approval(Base):
    """--approval: words a person typed, recorded once for this room; everything else gets the full check."""

    def setUp(self):
        super().setUp()
        import approved_fixtures as fx
        import approved_text
        self.fx, self.approved_text = fx, approved_text
        self.root = fresh_dir(self)
        p = mock.patch.dict(os.environ, fx.set_env(self.root))
        p.start()
        self.addCleanup(p.stop)
        self.dest = f"talk:{ROOM}"
        fx.write_transcript(self.root, [fx.line("typed", fx.APPROVED)])
        rec, why = approved_text.add(fx.APPROVED, self.dest, fx.SESSION)
        self.assertEqual(why, "")
        self.rec_id = rec["id"]

    def post(self, *extra, text=None, server=None):
        return self.run_main("--approval", self.rec_id, *extra, text=self.fx.APPROVED if text is None else text,
                             server=server or good_server(mid=91, text=self.fx.APPROVED))

    def used(self):
        return self.approved_text.get_record(self.rec_id)[0]["used"]

    def test_an_approved_text_posts_logs_the_id_and_spends_the_record(self):
        code = self.post()
        self.assertEqual(code, 0, self.out + self.err)
        self.assertIn("POSTED 91", self.out)
        self.assertIn(f"APPROVED TEXT {self.rec_id}", self.out)
        row = self.log_rows()[0]
        self.assertEqual(row[1], "posted")
        self.assertEqual(row[7], "approval=" + self.rec_id)
        self.assertEqual(self.used()["message"], "91")

    def test_the_same_record_does_not_post_twice(self):
        self.assertEqual(self.post(), 0)
        self.calls.clear()
        self.assertNotEqual(self.post(), 0)
        self.assertEqual(self.calls, [])

    def test_without_the_flag_the_same_text_is_refused(self):
        code = self.run_main(text=self.fx.APPROVED, server=good_server(text=self.fx.APPROVED))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.used())

    def test_changed_text_gets_the_full_check_and_the_record_stays_unspent(self):
        code = self.post(text=self.fx.APPROVED.replace("Tuesday", "Wednesday"))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.used())
        self.assertIn("APPROVAL NOT USED", self.out)

    def test_a_record_for_another_room_is_not_used(self):
        rec, _ = self.approved_text.add(self.fx.APPROVED, "talk:other999", self.fx.SESSION)
        self.rec_id = rec["id"]
        self.assertNotEqual(self.post(), 0)
        self.assertEqual(self.calls, [])

    def test_a_dry_run_spends_nothing_and_sends_nothing(self):
        self.assertEqual(self.post("--dry-run"), 0)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.used())
        self.assertEqual(self.log_rows(), [])

    def test_a_failed_read_back_still_spends_the_record(self):
        code = self.post(server=good_server(mid=92, text=self.fx.APPROVED, in_room=False))
        self.assertEqual(code, talk_post.EXIT_UNPROVEN)
        self.assertEqual(self.used()["message"], "unproven")

    def test_a_timeout_after_the_post_is_not_proven_and_spends_the_record(self):
        def server(method, path, body):
            raise TimeoutError("timed out")
        self.assertEqual(self.post(server=server), talk_post.EXIT_UNPROVEN)
        self.assertEqual(self.used()["message"], "unproven")
        self.calls.clear()
        self.assertNotEqual(self.post(), 0)   # the same record cannot post it a second time
        self.assertEqual(self.calls, [])

    def test_a_2xx_answer_that_is_not_json_is_not_proven_and_spends_the_record(self):
        # call() itself, with the HTTP opener mocked: a 201 whose body is a web page
        opener = mock.Mock()
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b"<html>bad gateway page</html>"
        opener.open.return_value = resp
        out, err = io.StringIO(), io.StringIO()
        argv = ["--env", "unused.env", "--room", ROOM, "--text-file", self.text_file, "--on-word", "go ahead",
                "--approval", self.rec_id]
        Path(self.text_file).write_text(self.fx.APPROVED)
        with mock.patch.object(talk_post, "read_env", return_value=dict(CREDS)), \
                mock.patch.object(talk_post.urllib.request, "build_opener", return_value=opener), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = talk_post.main(argv)
        self.assertEqual(code, talk_post.EXIT_UNPROVEN, out.getvalue() + err.getvalue())
        self.assertEqual(opener.open.call_count, 1)   # one POST, no retry, no read-back
        self.assertEqual(self.used()["message"], "unproven")

    def test_a_refusal_before_the_post_keeps_the_record(self):
        code = self.run_main("--approval", self.rec_id, text=self.fx.APPROVED, on_word=None, server=good_server())
        self.assertNotEqual(code, 0)
        self.assertIsNone(self.used())


class HttpLayer(unittest.TestCase):
    """call() itself, with urlopen mocked: no password in an error, 5xx on a write is MaybeTaken."""
    def opener(self, error=None, body=b'{"ocs": {"data": {"id": 1}}}'):
        opener = mock.Mock()
        if error:
            opener.open.side_effect = error
        else:
            resp = mock.MagicMock()
            resp.__enter__.return_value.read.return_value = body
            opener.open.return_value = resp
        return mock.patch.object(talk_post.urllib.request, "build_opener", return_value=opener), opener

    def http_error(self, code):
        return urllib.error.HTTPError("https://x", code, "msg", {}, io.BytesIO(b""))

    def test_sends_ocs_header_json_and_basic_auth(self):
        patcher, opener = self.opener()
        with patcher:
            answer = talk_post.call(CREDS, "POST", "/ocs/v2.php/apps/spreed/api/v1/chat/abc", {"message": "hi"})
        self.assertEqual(answer["ocs"]["data"]["id"], 1)
        req = opener.open.call_args[0][0]
        self.assertEqual(req.get_header("Ocs-apirequest"), "true")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(req.data), {"message": "hi"})
        self.assertEqual(req.full_url, "https://talk.example.test/ocs/v2.php/apps/spreed/api/v1/chat/abc")

    def test_a_502_on_a_post_is_maybe_taken_and_a_403_is_a_refusal(self):
        patcher, _ = self.opener(error=self.http_error(502))
        with patcher, self.assertRaises(talk_post.MaybeTaken):
            talk_post.call(CREDS, "POST", "/x", {})
        patcher, _ = self.opener(error=self.http_error(403))
        with patcher, self.assertRaises(SystemExit) as raised:
            talk_post.call(CREDS, "POST", "/x", {})
        self.assertNotIn(PASSWORD, str(raised.exception))


if __name__ == "__main__":
    unittest.main()

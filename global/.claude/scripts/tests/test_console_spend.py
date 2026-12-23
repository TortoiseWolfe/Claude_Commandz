"""console_spend.py: today's estimate of the Console key's cost, and the cap file. Fake homes, fake transcripts, no network."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

import console_spend as cs

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc).timestamp()
TODAY = "2026-12-22T10:00:00.000Z"
YESTERDAY = "2026-12-21T23:59:00.000Z"
SONNET = "claude-sonnet-5-6"
MTOK = 1000000


def route(cred):
    return {"type": "api-request-route", "provider": "anthropic", "credential": cred}


def reply(mid, usage, model=SONNET, ts=TODAY):
    return {"type": "assistant", "timestamp": ts, "message": {"id": mid, "model": model, "usage": usage}}


class Home(unittest.TestCase):
    def setUp(self):
        self.h = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.h)
        self.proj = os.path.join(self.h, ".claude", "projects", "-p")
        os.makedirs(self.proj)

    def transcript(self, sid, *lines):
        with open(os.path.join(self.proj, sid + ".jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x) + "\n" for x in lines))

    def cap(self, text):
        os.makedirs(os.path.dirname(cs.cap_path(self.h)), exist_ok=True)
        with open(cs.cap_path(self.h), "w", encoding="utf-8") as f:
            f.write(text)

    def total(self):
        return sum(cs.spend_by_session(NOW, self.h).values())


class Prices(unittest.TestCase):
    def test_each_token_kind_is_priced_at_its_own_rate(self):
        for usage, want in (({"input_tokens": MTOK}, 2.0), ({"output_tokens": MTOK}, 10.0), ({"cache_read_input_tokens": MTOK}, 0.10),
                            ({"cache_creation_input_tokens": MTOK}, 2.5),
                            ({"cache_creation_input_tokens": MTOK, "cache_creation": {"ephemeral_1h_input_tokens": MTOK}}, 4.0)):
            self.assertAlmostEqual(cs.message_usd(SONNET, usage), want, msg=usage)

    def test_fast_mode_us_inference_and_web_search_add_their_charges(self):
        usage = {"output_tokens": MTOK, "speed": "fast", "inference_geo": "us", "server_tool_use": {"web_search_requests": 100}}
        self.assertAlmostEqual(cs.message_usd(SONNET, usage), 10 * 2 * 1.1 + 1.0)

    def test_a_model_not_on_the_list_is_priced_high_never_free(self):
        self.assertAlmostEqual(cs.message_usd("claude-next-9", {"output_tokens": MTOK}), 50.0)

    def test_a_dated_or_bracketed_model_id_finds_its_price(self):
        for model in ("claude-haiku-4-5-20261001", "claude-haiku-4-5[1m]"):
            self.assertAlmostEqual(cs.message_usd(model, {"output_tokens": MTOK}), 5.0, msg=model)

    def test_haiku_5_5_costs_more_over_a_hundred_thousand_token_prompt(self):
        self.assertAlmostEqual(cs.message_usd("claude-haiku-5-5", {"input_tokens": 100000}), 0.01)
        self.assertAlmostEqual(cs.message_usd("claude-haiku-5-5", {"input_tokens": 200000}), 0.10)


class Spend(Home):
    def test_only_replies_after_a_key_route_count(self):
        self.transcript("a", route("key"), reply("m1", {"output_tokens": MTOK}), route("login"), reply("m2", {"output_tokens": MTOK}))
        self.transcript("b", route("login"), reply("m3", {"output_tokens": MTOK}))
        self.assertAlmostEqual(self.total(), 10.0)

    def test_yesterdays_reply_is_not_today(self):
        self.transcript("a", route("key"), reply("m1", {"output_tokens": MTOK}, ts=YESTERDAY), reply("m2", {"output_tokens": MTOK}))
        self.assertAlmostEqual(self.total(), 10.0)

    def test_a_reply_written_over_several_lines_or_files_counts_once_at_its_largest(self):
        small, big = reply("m1", {"output_tokens": 1}), reply("m1", {"output_tokens": MTOK})
        self.transcript("a", route("key"), small, big, small)
        self.transcript("resumed", route("key"), big)
        self.assertAlmostEqual(self.total(), 10.0)

    def test_a_copy_on_the_key_counts_whichever_file_is_read_first(self):
        # One message id in a subscription transcript and in a key one, under both file orders.
        for plain, keyed in (("a", "b"), ("b", "a")):
            self.transcript(plain, route("login"), reply("m1", {"output_tokens": MTOK // 2}))
            self.transcript(keyed, route("key"), reply("m1", {"output_tokens": MTOK}))
            self.assertAlmostEqual(self.total(), 10.0, msg=plain)

    def test_the_call_that_summarizes_history_is_counted(self):
        boundary = {"type": "system", "subtype": "compact_boundary", "uuid": "u1", "timestamp": TODAY, "compactMetadata": {"preTokens": MTOK}}
        self.transcript("a", route("key"), reply("m1", {"output_tokens": 0}), boundary)
        self.assertAlmostEqual(self.total(), 0.10 + cs.COMPACT_OUTPUT_TOKENS * 10 / 1e6)

    def test_a_transcript_with_no_route_line_counts_when_the_index_says_console(self):
        lanes = os.path.join(self.h, ".claude", "state", "lanes")
        os.makedirs(lanes)
        with open(os.path.join(lanes, "index.tsv"), "w", encoding="utf-8") as f:
            f.write("2026-12-22\tx\t/d\tsonnet\tconsole\t/p\t/r\tmarked\n")
        self.transcript("marked", reply("m1", {"output_tokens": MTOK}))
        self.transcript("other", route("login"), reply("m2", {"output_tokens": MTOK}))
        self.assertAlmostEqual(self.total(), 10.0)

    def test_no_usage_today_is_zero(self):
        self.assertEqual(self.total(), 0)

    def test_no_transcript_folder_is_unreadable_not_zero(self):
        shutil.rmtree(os.path.join(self.h, ".claude"))
        with self.assertRaises(cs.Unreadable):
            self.total()

    def test_usage_with_no_route_line_anywhere_is_unreadable_not_zero(self):
        self.transcript("a", reply("m1", {"output_tokens": MTOK}))
        with self.assertRaises(cs.Unreadable):
            self.total()

    def test_a_transcript_that_cannot_be_opened_is_unreadable(self):
        loop = os.path.join(self.proj, "a.jsonl")
        os.symlink(loop, loop)                  # a link to itself: there, and no program can open it
        with self.assertRaises(cs.Unreadable):
            self.total()

    def test_spend_by_lane_names_the_lane_and_keeps_the_rest_apart(self):
        lanes = os.path.join(self.h, ".claude", "state", "lanes")
        os.makedirs(lanes)
        with open(os.path.join(lanes, "index.tsv"), "w", encoding="utf-8") as f:
            f.write("2026-12-22\tmy-lane\t/d\tsonnet\tconsole\t/p\t/r\tsid-1\n")
        self.transcript("sid-1", route("key"), reply("m1", {"output_tokens": MTOK}))
        self.transcript("sid-2", route("key"), reply("m2", {"output_tokens": MTOK}))
        total, by_lane, other = cs.spend_by_lane(NOW, self.h)
        self.assertAlmostEqual(total, 20.0)
        self.assertEqual(list(by_lane), ["my-lane"])
        self.assertAlmostEqual(other, 10.0)


class Damaged(Home):
    def write(self, *parts):
        with open(os.path.join(self.proj, "a.jsonl"), "wb") as f:
            f.write(b"".join(parts))

    def line(self, obj):
        return json.dumps(obj).encode() + b"\n"

    def test_a_damaged_line_is_unreadable_not_skipped(self):
        bad = self.line(reply("m2", {"output_tokens": MTOK}))[:-20] + b"\n"
        self.write(self.line(route("key")), bad, self.line(reply("m1", {"output_tokens": MTOK})))
        with self.assertRaises(cs.Unreadable):
            self.total()

    def test_an_unfinished_last_line_is_left_for_next_time(self):
        self.write(self.line(route("key")), self.line(reply("m1", {"output_tokens": MTOK})),
                   self.line(reply("m2", {"output_tokens": MTOK}))[:-20])
        self.assertAlmostEqual(self.total(), 10.0)


class Cap(Home):
    def test_one_positive_number_is_the_cap(self):
        for text, want in (("5\n", 5.0), ("$12.50", 12.5), (".5", 0.5)):
            self.cap(text)
            self.assertEqual(cs.read_cap(self.h), want, text)

    def test_anything_else_is_no_cap(self):
        for text in ("", "0", "0.00", "-5", "five", "5 10", "5\n10", "inf", "nan", "1e9", "5,000"):
            self.cap(text)
            self.assertIsNone(cs.read_cap(self.h), repr(text))

    def test_no_file_is_no_cap(self):
        self.assertIsNone(cs.read_cap(self.h))


class Days(unittest.TestCase):
    def test_the_day_is_utc_and_the_week_starts_monday(self):
        self.assertEqual(cs.day_start(NOW), datetime(2026, 12, 22, tzinfo=timezone.utc).timestamp())
        self.assertEqual(cs.week_start(NOW), datetime(2026, 12, 21, tzinfo=timezone.utc).timestamp())


if __name__ == "__main__":
    unittest.main()

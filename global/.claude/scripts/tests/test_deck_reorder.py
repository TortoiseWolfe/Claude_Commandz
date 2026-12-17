"""Tests for `deck_write.py reorder` against a fake Deck server on localhost: made-up boards, no real board, no credentials file.

The fake keeps Deck 1.19.3's own rules (CardMapper::findAllForStacks lists a column's open cards by order then id;
CardService::reorder gives the card the order asked for, puts it in the URL's column, and renumbers that column's other cards 0, 1, 2 ...
around it in the order they had), so a test that passes here would have passed on the real service.
"""
import contextlib
import io
import json
import os
import random
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tmpdirs import fresh_dir  # noqa: E402

import deck_write  # noqa: E402

BOARD = 2


class FakeDeck:
    """columns: {column id: (title, [(card id, order), ...])}. `requests` is every request the server saw."""
    def __init__(self, columns, ignore_puts=False):
        self.titles = {sid: t for sid, (t, _) in columns.items()}
        self.cards = {cid: {"stack": sid, "order": o, "title": f"made-up card {cid}"} for sid, (_, cs) in columns.items() for cid, o in cs}
        self.requests = []
        self.ignore_puts = ignore_puts
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, body):
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                fake.requests.append(("GET", self.path, None))
                self.send(fake.stacks())

            def do_PUT(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                fake.requests.append(("PUT", self.path, body))
                parts = self.path.split("/")
                stack_id, card_id = int(parts[parts.index("stacks") + 1]), int(parts[parts.index("cards") + 1])
                if not fake.ignore_puts:
                    fake.reorder(card_id, stack_id, body["order"])
                self.send([])

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def listed(self, sid):
        return sorted((cid for cid, c in self.cards.items() if c["stack"] == sid), key=lambda cid: (self.cards[cid]["order"], cid))

    def ids(self):
        return {sid: self.listed(sid) for sid in self.titles}

    def stacks(self):
        return [{"id": sid, "title": t, "order": i, "cards": [{"id": cid, "order": self.cards[cid]["order"], "title": self.cards[cid]["title"]}
                                                              for cid in self.listed(sid)]} for i, (sid, t) in enumerate(self.titles.items())]

    def reorder(self, card_id, stack_id, order):
        self.cards[card_id]["stack"] = stack_id           # Deck puts the card in the URL's column; the tool must never ask for another
        i = 0
        for cid in self.listed(stack_id):
            if cid == card_id:
                self.cards[cid]["order"] = order
            if i == order:
                i += 1
            if cid != card_id:
                self.cards[cid]["order"] = i
                i += 1

    def puts(self):
        return [r for r in self.requests if r[0] == "PUT"]


SCRAMBLED = {10: ("Next", [(7, 0), (3, 1), (9, 2), (1, 3)]), 11: ("Doing", [(20, 0), (15, 1)]), 12: ("Done", [(30, 0), (31, 1)])}


class ReorderBase(unittest.TestCase):
    def setUp(self):
        self.state = fresh_dir(self)
        self.env_file = Path(fresh_dir(self)) / "made-up.env"
        patcher = mock.patch.dict(os.environ, {"DECK_STATE_DIR": self.state, "DECK_REORDER_PAUSE_S": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def serve(self, columns=None, **kw):
        fake = FakeDeck(columns or SCRAMBLED, **kw)
        self.addCleanup(fake.close)
        self.env_file.write_text(f"NEXTCLOUD_PROD_URL={fake.url}\nNEXTCLOUD_PROD_USER=made-up-user\nNEXTCLOUD_PROD_PASS=made-up-pass\n")
        return fake

    def run_reorder(self, *args):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = deck_write.main(["reorder", args[0], "--env", str(self.env_file), "--board", str(BOARD), *args[1:]])
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def forget_the_wait(self):
        deck_write.last_write_path().unlink(missing_ok=True)


class Snapshot(ReorderBase):
    def test_a_snapshot_lists_each_columns_order_and_sends_only_gets(self):
        fake = self.serve()
        out_file = Path(self.state) / "before.json"
        code, out, _ = self.run_reorder("snapshot", "--out", str(out_file))
        self.assertEqual(code, 0)
        snap = json.loads(out_file.read_text())
        self.assertEqual([[cd["id"] for cd in s["cards"]] for s in snap["stacks"]], [[7, 3, 9, 1], [20, 15], [30, 31]])
        self.assertEqual(snap["board"], BOARD)
        self.assertEqual({r[0] for r in fake.requests}, {"GET"})
        self.assertFalse(deck_write.last_write_path().exists())
        self.assertNotIn("made-up card", out_file.read_text())      # ids and order numbers only, no card text

    def test_a_snapshot_is_never_overwritten(self):
        self.serve()
        out_file = Path(self.state) / "before.json"
        self.run_reorder("snapshot", "--out", str(out_file))
        first = out_file.read_text()
        code, _, _ = self.run_reorder("snapshot", "--out", str(out_file))
        self.assertIn("already exists", str(code))
        self.assertEqual(out_file.read_text(), first)


class SortById(ReorderBase):
    def test_dry_run_prints_old_and_new_per_column_and_changes_nothing(self):
        fake = self.serve()
        code, out, _ = self.run_reorder("sort-by-id", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("old: #7 #3 #9 #1", out)
        self.assertIn("new: #1 #3 #7 #9", out)
        self.assertIn("Done (column 12): already in order", out)
        self.assertEqual(fake.puts(), [])
        self.assertFalse(deck_write.last_write_path().exists())
        self.assertFalse((Path(self.state) / "deck-write-log.tsv").exists())

    def test_a_sort_puts_every_column_in_card_number_order_and_moves_nothing_between_columns(self):
        fake = self.serve()
        before = {cid: c["stack"] for cid, c in fake.cards.items()}
        titles = {cid: c["title"] for cid, c in fake.cards.items()}
        code, out, err = self.run_reorder("sort-by-id")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.ids(), {10: [1, 3, 7, 9], 11: [15, 20], 12: [30, 31]})
        self.assertEqual({cid: c["stack"] for cid, c in fake.cards.items()}, before)
        self.assertEqual({cid: c["title"] for cid, c in fake.cards.items()}, titles)
        for _, path, body in fake.puts():            # the only writes: reorder, in the card's own column, the column named twice alike
            self.assertRegex(path, r"/boards/2/stacks/(\d+)/cards/\d+/reorder$")
            stack = int(path.split("/stacks/")[1].split("/")[0])
            self.assertEqual(set(body), {"stackId", "order"})
            self.assertEqual(body["stackId"], stack)
            self.assertEqual(before[int(path.split("/cards/")[1].split("/")[0])], stack)
        self.assertIn("read back: 8 card(s) in 3 column(s) in the order wanted", out)
        # one write for the wait, one line in the log, and a snapshot of the order before
        self.assertTrue(deck_write.last_write_path().exists())
        log = (Path(self.state) / "deck-write-log.tsv").read_text().splitlines()
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0].split("\t")[1:5], ["posted", str(BOARD), "-", "reorder"])
        snaps = list((Path(self.state) / "deck-reorder-snapshots").glob("board-2-*.json"))
        self.assertEqual(len(snaps), 1)
        self.assertEqual([[cd["id"] for cd in s["cards"]] for s in json.loads(snaps[0].read_text())["stacks"]], [[7, 3, 9, 1], [20, 15], [30, 31]])

    def test_a_second_write_inside_the_wait_is_refused_with_exit_75_and_sends_nothing(self):
        fake = self.serve()
        self.assertEqual(self.run_reorder("sort-by-id")[0], 0)
        fake2 = len(fake.puts())
        fake.cards[1]["order"] = 99                      # out of order again
        code, _, err = self.run_reorder("sort-by-id")
        self.assertEqual(code, deck_write.EXIT_WAIT)
        self.assertIn("allowed after", err)
        self.assertEqual(len(fake.puts()), fake2)

    def test_a_board_already_in_order_sends_nothing_and_records_no_write(self):
        fake = self.serve({10: ("Next", [(1, 0), (3, 1)]), 11: ("Doing", [(5, 0)])})
        code, out, _ = self.run_reorder("sort-by-id")
        self.assertEqual(code, 0)
        self.assertIn("already in the order wanted", out)
        self.assertEqual(fake.puts(), [])
        self.assertFalse(deck_write.last_write_path().exists())

    def test_cards_with_the_same_order_number_sort_by_id_and_end_up_numbered_0_1_2(self):
        fake = self.serve({10: ("Next", [(4, 0), (2, 0), (3, 0), (1, 0)])})
        self.assertEqual(self.run_reorder("sort-by-id")[0], 0)
        self.assertEqual([(cid, fake.cards[cid]["order"]) for cid in fake.listed(10)], [(1, 0), (2, 1), (3, 2), (4, 3)])

    def test_a_read_back_that_does_not_show_the_order_is_not_proven(self):
        fake = self.serve(ignore_puts=True)
        code, _, err = self.run_reorder("sort-by-id")
        self.assertEqual(code, deck_write.EXIT_UNPROVEN)
        self.assertIn("NOT PROVEN", err)
        self.assertIn("Snapshot to put the old order back", err)
        self.assertIn("unproven", (Path(self.state) / "deck-write-log.tsv").read_text())

    def test_the_simulation_agrees_with_the_server_for_many_random_columns(self):
        rng = random.Random(7)
        for _ in range(200):
            n = rng.randint(1, 9)
            ids = rng.sample(range(1, 60), n)
            cols = {5: ("Column", [(cid, rng.choice([0, 1, 2, 5, 999, n])) for cid in ids])}
            fake = FakeDeck(cols)
            try:
                col = {"id": 5, "title": "Column", "cards": [{"id": cid, "order": fake.cards[cid]["order"]} for cid in fake.listed(5)]}
                for cid, order in deck_write.reorder_steps(col, sorted(ids)):
                    fake.reorder(cid, 5, order)
                self.assertEqual(fake.listed(5), sorted(ids), cols)
                self.assertEqual([fake.cards[cid]["order"] for cid in fake.listed(5)], list(range(n)), cols)
            finally:
                fake.close()


class Refusal(ReorderBase):
    def test_a_plan_that_would_change_a_cards_column_is_refused_and_nothing_is_sent(self):
        fake = self.serve()
        bad = {10: [1, 3, 7, 9, 20], 11: [15], 12: [30, 31]}          # card 20 would go from Doing to Next
        with mock.patch.object(deck_write, "sort_plan", return_value=bad):
            code, _, _ = self.run_reorder("sort-by-id")
        self.assertIn("refusing", str(code))
        self.assertIn("#20", str(code))
        self.assertEqual(fake.puts(), [])
        self.assertFalse(deck_write.last_write_path().exists())
        self.assertFalse((Path(self.state) / "deck-reorder-snapshots").exists())

    def test_a_dry_run_refuses_too(self):
        self.serve()
        with mock.patch.object(deck_write, "sort_plan", return_value={10: [1, 3, 7, 9, 20], 11: [15], 12: [30, 31]}):
            code, _, _ = self.run_reorder("sort-by-id", "--dry-run")
        self.assertIn("refusing", str(code))

    def test_a_restore_is_refused_when_a_card_has_changed_column_since_the_snapshot(self):
        fake = self.serve()
        snap_file = Path(self.state) / "before.json"
        self.run_reorder("snapshot", "--out", str(snap_file))
        fake.cards[20]["stack"] = 10                 # someone dragged card 20 from Doing to Next
        code, _, _ = self.run_reorder("restore", "--from", str(snap_file))
        self.assertIn("refusing", str(code))
        self.assertIn("#20", str(code))
        self.assertEqual(fake.puts(), [])

    def test_a_snapshot_of_another_board_is_refused(self):
        self.serve()
        snap_file = Path(self.state) / "other.json"
        snap_file.write_text(json.dumps({"board": 9, "stacks": []}))
        code, _, _ = self.run_reorder("restore", "--from", str(snap_file))
        self.assertIn("board 9", str(code))


class Restore(ReorderBase):
    def test_a_restore_puts_the_snapshots_order_back(self):
        fake = self.serve()
        snap_file = Path(self.state) / "before.json"
        self.run_reorder("snapshot", "--out", str(snap_file))
        self.assertEqual(self.run_reorder("sort-by-id")[0], 0)
        self.assertEqual(fake.ids()[10], [1, 3, 7, 9])
        self.forget_the_wait()
        code, out, err = self.run_reorder("restore", "--from", str(snap_file))
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.ids(), {10: [7, 3, 9, 1], 11: [20, 15], 12: [30, 31]})
        self.assertIn("in the order wanted", out)

    def test_a_card_added_since_the_snapshot_goes_after_the_snapshots_cards_and_a_card_gone_is_left_out(self):
        fake = self.serve()
        snap_file = Path(self.state) / "before.json"
        self.run_reorder("snapshot", "--out", str(snap_file))
        self.assertEqual(self.run_reorder("sort-by-id")[0], 0)
        del fake.cards[9]                                                   # archived since
        fake.cards[40] = {"stack": 10, "order": 999, "title": "made-up card 40"}   # new since
        self.forget_the_wait()
        self.assertEqual(self.run_reorder("restore", "--from", str(snap_file))[0], 0)
        self.assertEqual(fake.ids()[10], [7, 3, 1, 40])


if __name__ == "__main__":
    unittest.main()

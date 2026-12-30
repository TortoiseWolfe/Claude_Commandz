"""The Deck tools against Kanso: one switch picks the app, Kanso's export reads back in Deck's shapes, and each write the
tools make turns into Kanso's request. No network: the server is a stand-in."""
import contextlib
import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tmpdirs import fresh_dir

import deck_board
import deck_write
import kanso_api

SAY = "hey, did the link open? i found it in the notes, the page looked fine on my end."


def export_zip(board):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("board.json", json.dumps({"kanso": 1, "board": board}))
    return raw.getvalue()


def made_up_board():
    """Columns and cards out of order on purpose, with an archived card and an archived column."""
    def card(number, stack, key, **more):
        return {"id": number, "stackId": stack, "sortKey": key, "title": f"card {number}", "description": "", "owner": "ann",
                "lastModified": 1790000000, "archived": False, "labelIds": [], "assignees": [], **more}
    return {"title": "Made up", "labels": [{"id": 5, "title": "urgent"}],
            "stacks": [{"id": 2, "title": "Done", "sortKey": "b", "role": 5, "archived": False},
                       {"id": 1, "title": "To do", "sortKey": "a", "role": 0, "archived": False},
                       {"id": 3, "title": "Gone", "sortKey": "c", "archived": True}],
            "cards": [card(12, 1, "n", labelIds=[5], assignees=["bo"], duedate=1798300800, description="Next: call"),
                      card(11, 1, "c"), card(13, 1, "d", archived=True), card(14, 2, "a", doneAt=1790000000)]}


class Switch(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(fresh_dir(self), "board-app.json")
        patcher = mock.patch.dict(os.environ, {"BOARD_APP_FILE": self.path})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DECK_APP", None)

    def put(self, text):
        Path(self.path).write_text(text)

    def test_no_switch_is_deck_and_the_number_stays(self):
        self.assertEqual((deck_board.app_of(), deck_board.board_for("deck", 2)), ("deck", 2))

    def test_the_flag_beats_the_variable_which_beats_the_file(self):
        self.put('{"app": "kanso"}')
        self.assertEqual(deck_board.app_of(), "kanso")
        with mock.patch.dict(os.environ, {"DECK_APP": "deck"}):
            self.assertEqual(deck_board.app_of(), "deck")
            self.assertEqual(deck_board.app_of("kanso"), "kanso")

    def test_a_broken_switch_file_stops_instead_of_falling_back(self):
        self.put("{not json")
        with self.assertRaises(SystemExit):
            deck_board.app_of()

    def test_board_numbers_are_mapped_and_an_unmapped_one_stops(self):
        self.put('{"app": "kanso", "boards": {"2": 7}}')
        self.assertEqual(deck_board.board_for("kanso", 2), 7)
        self.assertEqual(deck_board.board_for("deck", 2), 2)
        with self.assertRaises(SystemExit):
            deck_board.board_for("kanso", 8)


class Shape(unittest.TestCase):
    def test_export_reads_as_deck_lists_it(self):
        meta, stacks = kanso_api.parse_export(export_zip(made_up_board()))
        self.assertEqual(meta, {"title": "Made up"})
        self.assertEqual([(s["title"], s["order"], s["isDoneColumn"]) for s in stacks], [("To do", 0, False), ("Done", 1, True)])
        self.assertEqual([(c["id"], c["order"]) for c in stacks[0]["cards"]], [(11, 0), (12, 1)])   # the archived card is left out
        card = stacks[0]["cards"][1]
        self.assertEqual(card["labels"], [{"title": "urgent"}])
        self.assertEqual(card["assignedUsers"], [{"participant": {"uid": "bo"}}])
        self.assertEqual(card["duedate"], "2026-12-30T16:00:00+00:00")
        self.assertTrue(stacks[1]["cards"][0]["done"])

    def test_an_all_day_date_stays_on_its_day(self):
        board = made_up_board()
        board["cards"][0].update(duedate=1798329600, allDay=True)   # midnight UTC, the evening before in Eastern
        _, stacks = kanso_api.parse_export(export_zip(board))
        self.assertEqual(stacks[0]["cards"][1]["duedate"], "2026-12-31")

    def test_the_reader_prints_the_same_board_from_either_app(self):
        meta, stacks = kanso_api.parse_export(export_zip(made_up_board()))

        def run(argv, **patches):
            out = io.StringIO()
            with (mock.patch.object(deck_board, "read_env", return_value={"URL": "https://x.test", "USER": "u", "PASS": "p"}),
                  contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"BOARD_APP_FILE": "/nonexistent/switch"}),
                  mock.patch.object(deck_board, "get", **patches.get("get", {"side_effect": AssertionError("no Deck request")})),
                  mock.patch.object(kanso_api, "read_board", return_value=(200, meta, stacks))):
                self.assertEqual(deck_board.main(argv), 0)
            return out.getvalue()

        for extra in ([], ["--punch"]):
            as_deck = run(["--env", "e", "--board", "4", "--app", "deck", *extra], get={"side_effect": [(200, meta), (200, stacks)]})
            as_kanso = run(["--env", "e", "--board", "4", "--app", "kanso", *extra])
            self.assertEqual(as_deck, as_kanso)
            self.assertIn("card 12", as_kanso)


class FakeKanso:
    """Stands in for send(): remembers each request and answers reads from the made up board."""
    def __init__(self, fail=()):
        self.sent, self.fail = [], fail

    def __call__(self, method, path, body=None, raw=False):
        self.sent.append((method, path, body))
        if (method, path) in self.fail:
            raise SystemExit("HTTP 400")
        if raw:
            return export_zip(made_up_board())
        if path.endswith("/comments"):
            return [{"id": 8, "body": "hi"}] if method == "GET" else {"id": 9}
        return {"id": 99}


class Writes(unittest.TestCase):
    def one(self, method, path, body=None):
        server = FakeKanso()
        answer = kanso_api.as_deck(server, method, path, body)
        return answer, server.sent

    def test_comments_read_and_post(self):
        self.assertEqual(self.one("GET", "/cards/11/comments")[0], {"ocs": {"data": [{"id": 8, "message": "hi"}]}})
        answer, sent = self.one("POST", "/cards/11/comments", {"message": "yo"})
        self.assertEqual(sent, [("POST", "/cards/11/comments", {"body": "yo"})])
        self.assertEqual(answer, {"ocs": {"data": {"id": 9}}})

    def test_move_goes_to_the_top_of_the_column(self):
        _, sent = self.one("PUT", "/cards/11/reorder", {"stackId": 2, "order": 0})
        self.assertEqual(sent, [("POST", "/cards/11/move", {"targetStackId": 2})])

    def test_reorder_places_after_the_card_that_will_be_above_it(self):
        _, sent = self.one("PUT", "/boards/4/stacks/1/cards/11/reorder", {"stackId": 1, "order": 1})
        self.assertEqual(sent[-1], ("POST", "/cards/11/move", {"targetStackId": 1, "afterCardId": 12}))
        _, sent = self.one("PUT", "/boards/4/stacks/1/cards/12/reorder", {"stackId": 1, "order": 0})
        self.assertEqual(sent[-1], ("POST", "/cards/12/move", {"targetStackId": 1}))

    def test_assign_quotes_the_user_name(self):
        _, sent = self.one("PUT", "/boards/4/stacks/1/cards/11/assignUser", {"userId": "a b/c"})
        self.assertEqual(sent, [("PUT", "/cards/11/assignees/a%20b%2Fc", None)])

    def test_create_then_describe(self):
        answer, sent = self.one("POST", "/boards/4/stacks/1/cards", {"title": "t", "description": "d", "type": "plain", "order": 2})
        self.assertEqual(sent, [("POST", "/cards", {"stackId": 1, "title": "t"}), ("PATCH", "/cards/99", {"description": "d"})])
        self.assertEqual(answer, {"id": 99})

    def test_a_card_made_without_its_description_is_not_reported_as_nothing_written(self):
        server = FakeKanso(fail={("PATCH", "/cards/99")})
        with self.assertRaises(RuntimeError):   # not SystemExit, which the drain would retry and make a second card
            kanso_api.as_deck(server, "POST", "/boards/4/stacks/1/cards", {"title": "t", "description": "d"})

    def test_an_unknown_request_sends_nothing(self):
        server = FakeKanso()
        with self.assertRaises(SystemExit):
            kanso_api.as_deck(server, "DELETE", "/boards/4")
        self.assertEqual(server.sent, [])

    def test_saving_sends_only_what_changes_to_kanso(self):
        with mock.patch.object(deck_write, "call") as request:
            deck_write.save({"APP": "kanso"}, 4, 1, {"id": 11, "title": "t", "owner": "ann"}, title="new")
        request.assert_called_once_with({"APP": "kanso"}, "PATCH", "/cards/11", {"title": "new"})


class Queue(unittest.TestCase):
    """A queued write stays with the app it was written for, because card numbers differ between them."""
    def setUp(self):
        folder = fresh_dir(self)
        self.switch = os.path.join(folder, "board-app.json")
        patcher = mock.patch.dict(os.environ, {"DECK_STATE_DIR": folder, "BOARD_APP_FILE": self.switch})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DECK_APP", None)

    def queue(self):
        with contextlib.redirect_stdout(io.StringIO()):
            deck_write.main(["queue", "--env", "unused.cfg", "4", "title", "--card", "9", "--text", "Made up title"])
        return deck_write.load_queue()[-1]

    def drained_argv(self):
        with (mock.patch.object(deck_write, "main") as post, mock.patch.object(deck_write, "in_window", return_value=True),
              mock.patch.object(deck_write, "gap_refusal", return_value=None), contextlib.redirect_stdout(io.StringIO())):
            deck_write.cmd_drain([])
        return post.call_args[0][0]

    def test_a_write_queued_for_deck_still_goes_to_deck_after_the_switch_flips(self):
        self.assertNotIn("app", self.queue())
        Path(self.switch).write_text('{"app": "kanso"}')
        self.assertEqual(self.drained_argv()[:2], ["--app", "deck"])

    def test_a_write_queued_for_kanso_goes_to_kanso(self):
        Path(self.switch).write_text('{"app": "kanso"}')
        self.assertEqual(self.queue()["app"], "kanso")
        os.unlink(self.switch)
        self.assertEqual(self.drained_argv()[:2], ["--app", "kanso"])


if __name__ == "__main__":
    unittest.main()

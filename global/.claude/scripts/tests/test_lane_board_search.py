"""Tests for lane_board_search.py: made-up issues, cards, deadlines and lanes; gh and the Deck reader are fakes, nothing here reaches GitHub, the Deck or a real board."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board_search as ls  # noqa: E402

NOW = 1_765_000_000.0
DECK = "https://deck.test/board/{board}/card/{id}"
REPOS = ("path\turl\n"
         "demo/alpha\thttps://github.com/TortoiseWolfe/alpha.git\n"
         "demo/beta\thttps://github.com/TortoiseWolfe/beta.git\n"
         "demo/gamma\thttps://github.com/Chattanooga-Digital/gamma.git\n"
         "_vendor/up\thttps://github.com/someone-else/upstream.git\n")


def gh_rows(owner):
    if owner == "TortoiseWolfe":
        return [{"number": 41, "title": "Weekly review of RescueDogs", "repo": "TortoiseWolfe/RescueDogs", "labels": ["P1"],
                 "created_at": "2026-12-01T10:00:00Z", "url": "https://github.com/TortoiseWolfe/RescueDogs/issues/41"}]
    return []


class FakeGh:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __call__(self, cmd, **kw):
        q = [c for c in cmd if str(c).startswith("q=")][0]
        owner = q.split("user:")[1].split()[0]
        self.calls.append(owner)
        if owner in self.fail:
            return SimpleNamespace(stdout="", stderr="boom", returncode=1)
        return SimpleNamespace(stdout="".join(json.dumps(r) + "\n" for r in gh_rows(owner)), stderr="", returncode=0)


class FakeDeck:
    def __init__(self):
        self.calls = []

    def __call__(self, board, assigned_only=True, include_punch=True):
        self.calls.append((board, assigned_only, include_punch))
        if board != 2:
            return ([], None, {}, {})
        return ([7, 8], None, {}, {7: {"title": "Raised Paws card"}, 8: {"title": "Other card", "description": "SECRET member text"}})


class Search(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "repos.tsv").write_text(REPOS)
        (t / "deadlines.tsv").write_text("")
        (t / "inbox.md").write_text("# board\n- [ ] 2026-12-10 09:30 | Call Schlajo about RaisedPaws | more words\n- [x] 2026-12-01 | already done\nnot a line\n")
        (t / "web" / "files" / "rp-weekly").mkdir(parents=True)
        (t / "web" / "files" / "rp-weekly" / "report.md").write_text("WORKING x\n")
        self.t = t
        self.lanes = [{"name": "rp-weekly", "repo": "RescueDogs", "report_line1": "WORKING Raised Paws weekly review", "state": "live"},
                      {"name": "no-report", "repo": "x", "report_line1": "", "state": "live"}]

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self, cache=None, gh=None, deck=None, now=NOW, **kw):
        cache = {} if cache is None else cache
        t = self.t
        return ls.collect(now, cache, self.lanes, web=t / "web", repos_tsv=t / "repos.tsv", deadlines_path=t / "deadlines.tsv",
                          inbox_path=t / "inbox.md", reader=deck or FakeDeck(), runner=gh or FakeGh(), template=DECK, **kw)

    def test_owners_are_listed_once_and_vendored_copies_are_left_out(self):
        self.assertEqual(ls.owners(self.t / "repos.tsv"), ["Chattanooga-Digital", "TortoiseWolfe"])
        self.assertEqual(ls.owners(self.t / "none.tsv"), [])

    def test_raised_paws_and_rescuedogs_are_found_in_issues_lanes_deck_and_the_hub_list(self):
        items = self.collect()
        text = {i["source"]: [] for i in items}
        for i in items:
            text[i["source"]].append((i["title"] + " " + i["detail"]).lower().replace(" ", ""))
        self.assertTrue(any("rescuedogs" in x for x in text["GitHub issues"]))
        self.assertTrue(any("rescuedogs" in x for x in text["Lanes"]) and any("raisedpaws" in x for x in text["Lanes"]))
        self.assertTrue(any("raisedpaws" in x for x in text["Co-op Deck"]))
        self.assertTrue(any("raisedpaws" in x for x in text["Hub list"]))

    def test_every_item_has_the_five_fields_and_a_tip_with_a_plain_first_line(self):
        for i in self.collect():
            self.assertEqual(set(i), {"source", "title", "detail", "url", "tip"})
            self.assertTrue(i["tip"], i)

    def test_deck_items_are_every_open_card_with_a_link_and_never_a_description(self):
        deck = FakeDeck()
        items = [i for i in self.collect(deck=deck) if i["source"] == "Co-op Deck"]
        self.assertEqual([i["url"] for i in items], ["https://deck.test/board/2/card/7", "https://deck.test/board/2/card/8"])
        self.assertNotIn("SECRET", json.dumps(self.collect()))
        self.assertTrue(all(c[1:] == (False, False) for c in deck.calls), "all cards, not only Jonathan's, and no punch list")

    def test_a_lane_links_to_its_report_only_when_the_board_serves_one(self):
        by = {i["title"]: i for i in self.collect() if i["source"] == "Lanes"}
        self.assertEqual(by["rp-weekly"]["url"], "data/files/rp-weekly/report.md")
        self.assertEqual(by["no-report"]["url"], "")

    def test_hub_list_keeps_only_open_lines_cut_to_160(self):
        lines = ls.inbox_items(self.t / "inbox.md")
        self.assertEqual(len(lines), 1)
        self.assertIn("Call Schlajo about RaisedPaws · more words", lines[0]["title"])
        (self.t / "long.md").write_text("- [ ] 2026-12-10 | " + "word " * 100 + "\n")
        self.assertLessEqual(len(ls.inbox_items(self.t / "long.md")[0]["title"]), 160)

    def test_dated_work_is_every_open_row_however_far_off(self):
        (self.t / "deadlines.tsv").write_text(
            "id\tdue\tname\tkind\towner\tnext_step\tsource\tstate\tcheck_by\n"
            "far\t2027-06-01T09:00-04:00\tFar grant\tgrant\thub\tapply\thttps://example.test/g\topen\t\n"
            "gone\t2026-12-20T09:00-05:00\tFinished\tgrant\thub\t-\t-\tdone\t\n")
        items = ls.deadline_items(NOW, self.t / "deadlines.tsv")
        self.assertEqual([i["title"] for i in items], ["Far grant"])
        self.assertEqual(items[0]["url"], "https://example.test/g")
        self.assertIn("Owner: hub", items[0]["tip"])

    def test_the_issue_lists_are_read_an_hour_at_a_time_and_a_failure_keeps_the_last_good_list(self):
        cache, gh = {}, FakeGh()
        self.collect(cache, gh)
        first = len(gh.calls)
        self.collect(cache, gh, now=NOW + 600)
        self.assertEqual(len(gh.calls), first, "inside the hour nothing is asked again")
        down = FakeGh(fail={"TortoiseWolfe", "Chattanooga-Digital"})
        items = self.collect(cache, down, now=NOW + 7200)
        self.assertEqual(len(down.calls), 2)
        self.assertTrue(any(i["source"] == "GitHub issues" for i in items), "the last good list stays")

    def test_a_failure_with_no_earlier_list_is_reported_not_hidden(self):
        problems = []
        items = self.collect(gh=FakeGh(fail={"TortoiseWolfe"}), problems=problems)
        self.assertFalse(any(i["source"] == "GitHub issues" for i in items))
        self.assertTrue(any("TortoiseWolfe issues unavailable" in p for p in problems))

    def test_write_makes_search_json_once_and_leaves_it_alone_when_nothing_changed(self):
        model = self.t / "model.json"
        model.write_text(json.dumps({"lanes": self.lanes}))
        web = self.t / "web"
        kw = dict(home_path=self.t, now=NOW, repos_tsv=self.t / "repos.tsv", deadlines_path=self.t / "deadlines.tsv",
                  inbox_path=self.t / "inbox.md", reader=FakeDeck(), runner=FakeGh(), template=DECK)
        n = ls.write(model, web, **kw)
        target = web / "search.json"
        self.assertEqual(n, len(json.loads(target.read_text())))
        before = target.stat().st_mtime_ns
        self.assertEqual(ls.write(model, web, **kw), n)
        self.assertEqual(target.stat().st_mtime_ns, before, "same content, same file")
        cache = self.t / ".claude" / "state" / "lane-board" / "search-cache.json"
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()

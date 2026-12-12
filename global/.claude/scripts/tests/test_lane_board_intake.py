"""Tests for lane_board_intake.py: made-up issues, cards and dates only; gh is a fake and nothing here touches GitHub or a real board."""
import json
import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board_intake as li  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=ET).timestamp()
DAY = 86400


def rules():
    return li.load_rules()


def issue(n, labels=(), age=3, title="made-up title"):
    created = datetime.fromtimestamp(NOW - age * DAY, ET).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"number": n, "title": title, "labels": list(labels), "created_at": created, "url": f"https://example.test/{n}"}


def card(cid, stack="Next", due="", changed="2026-12-01", lanes=(), waiting=False):
    return {"board": 2, "id": cid, "title": "made-up card %d" % cid, "stack": stack, "changed": changed, "due": due,
            "waiting_stack": waiting, "lanes": list(lanes), "read_at": NOW - 60}


def build(issues=None, cards=None, rows=None, lanes=None, rule=None):
    r = rule or rules()
    lists = {"harmonic-egg": (issues if issues is not None else [], NOW - 60), "claude-commandz": ([], NOW - 60)}
    return li.build_intake(NOW, r, lists, cards or [], rows if rows is not None else [], lanes or [])


class RuleFile(unittest.TestCase):
    def test_the_shipped_rule_file_has_every_flag_and_every_source(self):
        r = rules()
        self.assertEqual(set(r["flags"]), set(li.FLAGS))
        self.assertEqual([s["key"] for s in r["sources"]], ["harmonic-egg", "claude-commandz", "deck", "deadlines"])
        self.assertEqual(r["lane_slots"], 5)

    def test_a_missing_rule_file_falls_back_and_says_so(self):
        problems = []
        r = li.load_rules(HERE / "no-such-file.json", problems)
        self.assertEqual(r["soon_days"], 7)
        self.assertTrue(problems and "unreadable" in problems[0])


class Flags(unittest.TestCase):
    def one(self, **kw):
        out = build(**kw)
        return out["tickets"]

    def test_p0_is_security_with_severity_high_and_other_security_is_not(self):
        t = {x["ref"]: x for x in self.one(issues=[issue(1, ["security", "severity-high"]), issue(2, ["security", "severity-medium"]),
                                                    issue(3, ["outage"])])}
        self.assertEqual(t["#1"]["flag"], "P0")
        self.assertIn("security + severity-high", t["#1"]["why"])
        self.assertEqual(t["#2"]["flag"], "P2")
        self.assertEqual(t["#3"]["flag"], "P0")

    def test_client_ready_is_p2_and_waiting_is_p3_with_who(self):
        t = {x["ref"]: x for x in self.one(issues=[issue(10), issue(11, ["blocked:client"]), issue(12, ["blocked:vendor"])])}
        self.assertEqual((t["#10"]["flag"], t["#10"]["ready"]), ("P2", True))
        self.assertEqual((t["#11"]["flag"], t["#11"]["ready"], t["#11"]["waiting_on"]), ("P3", False, "the client"))
        self.assertEqual(t["#12"]["waiting_on"], "a vendor")

    def test_a_client_card_due_inside_seven_days_is_p1_even_when_waiting_and_a_later_one_is_not(self):
        t = {x["ref"]: x for x in self.one(cards=[card(1, due="2026-12-12"), card(2, due="2026-12-17", waiting=True),
                                                  card(3, due="2026-12-18"), card(4, due="2026-12-01")])}
        self.assertEqual(t["card 1"]["flag"], "P1")
        self.assertEqual(t["card 1"]["why"], "due in 2 days")
        self.assertEqual((t["card 2"]["flag"], t["card 2"]["ready"]), ("P1", False))
        self.assertEqual(t["card 3"]["flag"], "P2")
        self.assertEqual(t["card 4"]["flag"], "P1")
        self.assertEqual(t["card 4"]["why"], "overdue by 9 days")

    def test_a_waiting_stack_card_is_p3_and_a_card_a_lane_works_or_a_completed_one_is_no_ticket(self):
        out = self.one(cards=[card(1, waiting=True), card(2, lanes=["some-lane"]), card(3, stack="Completed"), card(4)])
        self.assertEqual({t["ref"] for t in out}, {"card 1", "card 4"})
        self.assertEqual({t["ref"]: t["flag"] for t in out}["card 1"], "P3")

    def test_non_client_issues_are_p4_and_needs_jonathan_marks_them_not_ready(self):
        r = rules()
        lists = {"harmonic-egg": ([], NOW), "claude-commandz": ([issue(5, ["efficiency"]), issue(6, ["needs-jonathan"])], NOW)}
        out = li.build_intake(NOW, r, lists, [], [], [])
        t = {x["ref"]: x for x in out["tickets"]}
        self.assertEqual((t["#5"]["flag"], t["#5"]["ready"]), ("P4", True))
        self.assertEqual((t["#6"]["flag"], t["#6"]["ready"], t["#6"]["waiting_on"]), ("P4", False, "Jonathan"))

    def test_dated_work_inside_14_days_comes_in_and_client_kind_is_p1_other_kinds_p4(self):
        rows = [{"id": "a", "due": "2026-12-14T09:00-05:00", "name": "client thing", "kind": "client", "state": "open", "_bad": ""},
                {"id": "b", "due": "2026-12-14T09:00-05:00", "name": "contest thing", "kind": "contest", "state": "open", "_bad": ""},
                {"id": "c", "due": "2026-12-30T09:00-05:00", "name": "far off", "kind": "client", "state": "open", "_bad": ""},
                {"id": "d", "due": "2026-12-12T09:00-05:00", "name": "finished", "kind": "client", "state": "done", "_bad": ""},
                {"id": "e", "due": "", "name": "no date", "kind": "client", "state": "open", "_bad": ""}]
        t = {x["id"]: x for x in self.one(rows=rows)}
        self.assertEqual(set(t), {"deadlines-a", "deadlines-b"})
        self.assertEqual(t["deadlines-a"]["flag"], "P1")
        self.assertEqual(t["deadlines-b"]["flag"], "P4")


    def test_dated_work_keeps_its_full_due_time_owner_next_step_and_a_source_link(self):
        due = datetime(2026, 12, 11, 17, 0, tzinfo=ET)
        rows = [{"id": "base44", "due": "2026-12-11T17:00-05:00", "_due": due, "name": "Base44 handover", "kind": "client", "state": "open",
                 "_bad": "", "owner": "accel-prep", "next_step": "send the export", "source": "TortoiseWolfe/Claude_Commandz#12"},
                {"id": "mail", "due": "2026-12-12T09:00-05:00", "_due": datetime(2026, 12, 12, 9, 0, tzinfo=ET), "name": "Reply", "kind": "client",
                 "state": "open", "_bad": "", "owner": "hub", "next_step": "see https://example.test/page", "source": "none"},
                {"id": "bare", "due": "2026-12-13T09:00-05:00", "_due": datetime(2026, 12, 13, 9, 0, tzinfo=ET), "name": "No link", "kind": "client",
                 "state": "open", "_bad": "", "owner": "hub", "next_step": "think", "source": "in my head"}]
        t = {x["id"]: x for x in self.one(rows=rows)}
        a = t["deadlines-base44"]
        self.assertEqual(a["due_text"], "Fri 11 Dec, 5:00 PM ET")
        self.assertEqual(a["due_rel"], "in 29 h")
        self.assertEqual((a["owner"], a["next_step"], a["item_id"]), ("accel-prep", "send the export", "base44"))
        self.assertEqual(a["url"], "https://github.com/TortoiseWolfe/Claude_Commandz/issues/12", "an issue reference becomes its GitHub address")
        first, *rest = a["tip"].split("\n")
        self.assertIn("Base44 handover", first)
        for need in ("Fri 11 Dec, 5:00 PM ET", "Owner: accel-prep", "Next: send the export", "Id: base44"):
            self.assertIn(need, "\n".join(rest))
        self.assertEqual(t["deadlines-mail"]["url"], "https://example.test/page")
        self.assertEqual(t["deadlines-bare"]["url"], "", "no address anywhere means no link, never a guess")

    def test_deck_cards_link_to_the_deck_and_carry_a_tip_without_a_description(self):
        c = card(7, due="")
        c["description"] = "SECRET member text"
        out = li.card_tickets({"key": "deck", "name": "Co-op Deck"}, [c], NOW, rules(), deck="https://deck.test/board/{board}/card/{id}")
        self.assertEqual(out[0]["url"], "https://deck.test/board/2/card/7")
        self.assertNotIn("SECRET", json.dumps(out))
        self.assertTrue(out[0]["tip"].startswith("made-up card 7"))

    def test_sources_carry_a_link_and_a_tip(self):
        by = {s["key"]: s for s in build().get("sources", [])}
        self.assertTrue(by["harmonic-egg"]["url"].startswith("https://github.com/"))
        self.assertTrue(by["harmonic-egg"]["tip"])
        self.assertTrue(by["deadlines"]["tip"])


class Sorting(unittest.TestCase):
    def test_sorted_by_flag_then_soonest_date_then_oldest(self):
        out = build(issues=[issue(1, age=1), issue(2, age=30), issue(3, ["security", "severity-high"], age=2), issue(4, ["blocked:client"], age=90)],
                    cards=[card(9, due="2026-12-11")])
        self.assertEqual([t["ref"] for t in out["tickets"]], ["#3", "card 9", "#2", "#1", "#4"])
        self.assertEqual([t["flag"] for t in out["tickets"]], ["P0", "P1", "P2", "P2", "P3"])


class Openings(unittest.TestCase):
    def lanes(self, n):
        return [{"group": "working"} for _ in range(n)] + [{"group": "idle"}]

    def test_opening_is_slots_minus_working_minus_ready_p0_to_p2(self):
        out = build(issues=[issue(1), issue(2), issue(3, ["blocked:client"])], lanes=self.lanes(2))
        self.assertEqual((out["slots"], out["working"], out["ready_client"], out["opening"]), (5, 2, 2, 1))

    def test_waiting_tickets_and_non_client_tickets_do_not_use_a_slot(self):
        out = build(issues=[issue(3, ["blocked:client"])], lanes=self.lanes(1))
        self.assertEqual((out["ready_client"], out["opening"]), (0, 4))

    def test_the_opening_never_goes_below_zero(self):
        out = build(issues=[issue(i) for i in range(1, 9)], lanes=self.lanes(3))
        self.assertEqual((out["ready_client"], out["opening"]), (8, 0))

    def test_the_rule_file_says_which_flags_fill_a_slot(self):
        r = rules()
        r["fills_slots"] = ["P0", "P1"]
        out = build(issues=[issue(i) for i in range(1, 9)], lanes=self.lanes(1), rule=r)   # all P2: they no longer fill a slot
        self.assertEqual((out["fills"], out["ready_client"], out["opening"]), (["P0", "P1"], 0, 4))
        self.assertEqual(build(issues=[issue(1)])["fills"], ["P0", "P1", "P2"])
        r["fills_slots"] = ["nonsense"]
        self.assertEqual(build(rule=r)["fills"], ["P0", "P1", "P2"])

    def test_counts_hold_the_full_totals_per_flag_and_the_model_is_capped(self):
        out = build(issues=[issue(i) for i in range(1, 201)])
        self.assertEqual(out["counts"]["P2"], {"all": 200, "ready": 200})
        self.assertEqual(out["tickets_total"], 200)
        self.assertEqual(len(out["tickets"]), li.TICKET_CAP)


class StartList(unittest.TestCase):
    def test_start_list_prints_slots_minus_working_ready_jobs_in_sort_order(self):
        out = build(issues=[issue(1, ["outage"], age=2, title="fixture outage"),
                            issue(2, age=20, title="older fixture job"),
                            issue(3, age=1, title="newer fixture job"),
                            issue(4, ["blocked:client"], title="waiting fixture job")],
                   lanes=[{"group": "working"}, {"group": "working"}])
        expected = [
            "P0 harmonic-egg #1 fixture outage",
            "P2 harmonic-egg #2 older fixture job",
            "P2 harmonic-egg #3 newer fixture job",
        ]
        self.assertEqual(out["opening"], 0)  # ready client jobs still reduce the non-client opening count
        self.assertEqual(out["next_jobs"], expected)  # but three lanes can run, so list slots minus working
        with TemporaryDirectory() as folder:
            model = Path(folder) / "model.json"
            model.write_text(json.dumps({"intake": out}))
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = li.main(["start-list", "--model", str(model)])
        self.assertEqual(status, 0)
        self.assertEqual(stdout.getvalue().splitlines(), expected)

    def test_a_long_p2_list_never_crowds_out_the_p4_tickets(self):
        out = build(issues=[issue(i) for i in range(1, 201)], cards=[])
        out_p4 = li.build_intake(NOW, rules(), {"harmonic-egg": ([issue(i) for i in range(1, 201)], NOW), "claude-commandz": ([issue(i) for i in range(500, 503)], NOW)}, [], [], [])
        self.assertEqual(sum(1 for t in out_p4["tickets"] if t["flag"] == "P4"), 3)
        self.assertEqual(sum(1 for t in out_p4["tickets"] if t["flag"] == "P2"), li.TICKET_CAP)
        self.assertEqual(out["tickets_total"], 200)

    def test_each_source_carries_its_own_count_and_age(self):
        out = build(issues=[issue(1), issue(2)], cards=[card(1), card(2), card(3)])
        by = {s["key"]: s for s in out["sources"]}
        self.assertEqual((by["harmonic-egg"]["count"], by["harmonic-egg"]["what"]), (2, "open issues"))
        self.assertEqual((by["deck"]["count"], by["deck"]["what"]), (3, "cards"))
        self.assertEqual(by["harmonic-egg"]["as_of"], NOW - 60)


class Reading(unittest.TestCase):
    def fake(self, lines, code=0):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return SimpleNamespace(returncode=code, stdout="\n".join(lines))
        run.calls = calls
        return run

    def test_the_gh_call_lists_issues_and_leaves_pull_requests_out(self):
        run = self.fake([json.dumps(issue(1)), json.dumps(issue(2))])
        got = li.run_issue_list("owner/repo", runner=run)
        self.assertEqual([i["number"] for i in got], [1, 2])
        cmd = " ".join(run.calls[0])
        self.assertIn("repos/owner/repo/issues", cmd)
        self.assertIn("pull_request", cmd)
        self.assertIn("--paginate", cmd)

    def test_a_failed_or_garbled_read_is_none(self):
        self.assertIsNone(li.run_issue_list("o/r", runner=self.fake([], code=1)))
        self.assertIsNone(li.run_issue_list("o/r", runner=self.fake(["not json"])))

    def test_github_is_asked_once_an_hour_and_a_failure_keeps_the_old_list_with_its_old_time(self):
        cache = {}
        run = self.fake([json.dumps(issue(1))])
        first, at = li.issues_for("o/r", NOW, cache, runner=run)
        self.assertEqual((len(first), at, len(run.calls)), (1, NOW, 1))
        li.issues_for("o/r", NOW + 600, cache, runner=run)
        self.assertEqual(len(run.calls), 1, "inside the hour it does not ask again")
        broken = self.fake([], code=1)
        again, at2 = li.issues_for("o/r", NOW + 7200, cache, runner=broken)
        self.assertEqual((len(again), at2), (1, NOW), "the last good list, with its own old time")

    def test_collect_intake_notes_a_failed_repo_and_reads_the_deadline_file(self):
        problems = []
        out = li.collect_intake(NOW, {}, False, [], [], problems, deadlines_path=HERE / "no-deadlines.tsv", runner=self.fake([], code=1))
        self.assertEqual(out["tickets"], [])
        self.assertTrue(any("Harmonic Egg issues unavailable" in p for p in problems), problems)
        by = {s["key"]: s for s in out["sources"]}
        self.assertIsNone(by["harmonic-egg"]["count"])
        self.assertIsNone(by["deadlines"]["as_of"], "a missing deadline file is no reading, not zero")

class Flow(unittest.TestCase):
    """Each backlog pool carries its own week: closed, opened, net (Jonathan, 11 Dec 2026: "75 done but the numbers for what's backlogged look unchanged")."""
    def fake_counts(self, closed, opened, code=0):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            q = " ".join(cmd)
            return SimpleNamespace(returncode=code, stdout=str(closed if "closed:>=" in q else opened))
        run.calls = calls
        return run

    def test_issue_flow_asks_github_for_closed_and_created_issues_since_a_date_and_leaves_pull_requests_out(self):
        run = self.fake_counts(22, 19)
        self.assertEqual(li.run_issue_flow("o/r", "2026-12-03", runner=run), (22, 19))
        qs = [c[c.index("-f") + 1] for c in run.calls]
        self.assertEqual(qs, ["q=repo:o/r is:issue closed:>=2026-12-03", "q=repo:o/r is:issue created:>=2026-12-03"])

    def test_a_failed_or_garbled_flow_read_is_none(self):
        self.assertIsNone(li.run_issue_flow("o/r", "2026-12-03", runner=self.fake_counts(1, 1, code=1)))
        self.assertIsNone(li.run_issue_flow("o/r", "2026-12-03", runner=self.fake_counts("x", "y")))

    def test_the_issue_week_is_asked_once_an_hour_and_a_failure_keeps_the_last_good_week(self):
        cache = {}
        run = self.fake_counts(22, 19)
        first = li.flow_for("o/r", NOW, cache, runner=run)
        self.assertEqual((first["closed"], first["opened"], first["net"], first["exact"]), (22, 19, -3, True))
        li.flow_for("o/r", NOW + 600, cache, runner=run)
        self.assertEqual(len(run.calls), 2, "inside the hour GitHub is not asked again")
        again = li.flow_for("o/r", NOW + 7200, cache, runner=self.fake_counts(0, 0, code=1))
        self.assertEqual((again["closed"], again["opened"]), (22, 19))

    def test_words_say_closed_opened_and_net_with_a_sign(self):
        self.assertEqual(li.flow_words(li.make_flow(22, 19, NOW, NOW, True)), "week: 22 closed, 19 opened, net -3")
        self.assertEqual(li.flow_words(li.make_flow(24, 98, NOW, NOW, True)), "week: 24 closed, 98 opened, net +74")
        self.assertEqual(li.flow_words(li.make_flow(1, 1, NOW - 2 * DAY, NOW, False)), "last 2 d: 1 closed, 1 opened, net 0")
        self.assertEqual(li.flow_words(None), "")

    def test_the_deck_week_is_the_ids_that_left_and_joined_against_the_snapshot_a_week_back(self):
        hist = {}
        self.assertIsNone(li.snapshot_flow("deck", ["2-1", "2-2", "2-3"], NOW - 8 * DAY, hist), "the first snapshot is no movement yet")
        li.snapshot_flow("deck", ["2-1", "2-2", "2-3"], NOW - 3 * DAY, hist)
        flow = li.snapshot_flow("deck", ["2-2", "2-3", "2-4", "2-5"], NOW, hist)
        self.assertEqual((flow["closed"], flow["opened"], flow["net"], flow["exact"]), (1, 2, 1, True))

    def test_a_young_board_reports_the_days_it_has_and_says_so(self):
        hist = {}
        li.snapshot_flow("deck", ["2-1", "2-2"], NOW - 2 * DAY, hist)
        flow = li.snapshot_flow("deck", ["2-2"], NOW, hist)
        self.assertEqual((flow["closed"], flow["opened"], flow["exact"], flow["days"]), (1, 0, False, 2.0))
        self.assertIn("last 2 d", li.flow_words(flow))

    def test_no_snapshot_is_kept_for_a_failed_read_and_old_ones_are_dropped(self):
        hist = {}
        self.assertIsNone(li.snapshot_flow("deck", None, NOW, hist))
        self.assertEqual(hist, {})
        li.snapshot_flow("deck", ["2-1"], NOW - 12 * DAY, hist)
        li.snapshot_flow("deck", ["2-1"], NOW, hist)
        self.assertEqual([s["t"] for s in hist["deck"]], [NOW])

    def test_every_source_in_the_model_carries_its_flow(self):
        hist = {}
        li.snapshot_flow("deck", ["2-1", "2-2"], NOW - 4 * DAY, hist)
        flows = {"harmonic-egg": li.make_flow(22, 19, NOW - 7 * DAY, NOW, True)}
        r = rules()
        lists = {"harmonic-egg": ([issue(1)], NOW - 60), "claude-commandz": ([], NOW - 60)}
        out = li.build_intake(NOW, r, lists, [card(2)], [], [], flows=flows, hist=hist)
        by = {s["key"]: s for s in out["sources"]}
        self.assertEqual((by["harmonic-egg"]["flow"]["closed"], by["harmonic-egg"]["flow"]["opened"]), (22, 19))
        self.assertIn("week: 22 closed, 19 opened, net -3", by["harmonic-egg"]["tip"])
        self.assertEqual((by["deck"]["flow"]["closed"], by["deck"]["flow"]["opened"]), (1, 0))
        self.assertIsNone(by["claude-commandz"]["flow"], "a repo with no reading shows no week, not zero")

    def test_collect_intake_fills_the_issue_week_through_the_same_fake_gh(self):
        cache = {}
        run = self.fake_counts(5, 7)
        out = li.collect_intake(NOW, cache, False, [], [], [], deadlines_path=HERE / "no-deadlines.tsv", runner=run)
        by = {s["key"]: s for s in out["sources"]}
        self.assertEqual((by["harmonic-egg"]["flow"]["closed"], by["harmonic-egg"]["flow"]["opened"]), (5, 7))
        self.assertIn("intake_hist", cache)


# Jonathan, 12 Dec 2026: "still looks like 223 total which isn't tallied anywhere?" The In total is every ticket, tallied by flag and by source,
# and the finished work (issues closed, dated rows set done, Deck cards completed) and the total's change since midnight are in the model.
def row(rid, state="open", days=3):
    due = datetime.fromtimestamp(NOW + days * DAY, ET).strftime("%Y-%m-%d")
    return {"id": rid, "due": due, "name": "made-up dated work " + rid, "kind": "client", "owner": "me", "next_step": "", "source": "",
            "state": state, "check_by": "", "_bad": ""}


class Movement(unittest.TestCase):
    def fake_one(self, n, code=0):
        calls = []

        def run(cmd, **kw):
            calls.append(" ".join(cmd))
            return SimpleNamespace(returncode=code, stdout=str(n))
        run.calls = calls
        return run

    def intake(self, now=NOW, issues=(), cards=(), rows=(), hist=None, today=None, flows=None):
        lists = {"harmonic-egg": (list(issues), now - 60), "claude-commandz": ([], now - 60)}
        return li.build_intake(now, rules(), lists, list(cards), list(rows), [], hist=hist, today=today or {}, flows=flows or {})

    def test_the_total_is_every_ticket_and_equals_the_flags_added_and_the_sources_added(self):
        many = [issue(n, labels=["blocked:client"] if n % 5 == 0 else []) for n in range(1, li.TICKET_CAP + 20)]
        out = self.intake(issues=many, cards=[card(1), card(2, lanes=["a-lane"]), card(3, stack="Completed")], rows=[row("d1")])
        m = out["movement"]
        self.assertEqual(m["total"], out["tickets_total"])
        self.assertGreater(m["total"], len(out["tickets"]), "the total counts tickets the per-flag cap left out of the list")
        self.assertEqual(sum(m["by_flag"].values()), m["total"])
        self.assertEqual(sum(s["n"] for s in m["by_source"]), m["total"])
        by = {s["key"]: s["n"] for s in m["by_source"]}
        self.assertEqual((by["harmonic-egg"], by["claude-commandz"], by["deck"], by["deadlines"]), (len(many), 0, 1, 1))

    def test_issues_closed_today_asks_github_since_eastern_midnight_once_an_hour(self):
        cache, run = {}, self.fake_one(4)
        self.assertEqual(li.closed_today_for("o/r", NOW, cache, runner=run), 4)
        self.assertIn("closed:>=2026-12-10T05:00:00Z", run.calls[0], "midnight in Eastern time, written in UTC")
        li.closed_today_for("o/r", NOW + 600, cache, runner=run)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(li.closed_today_for("o/r", NOW + 7200, cache, runner=self.fake_one(0, code=1)), 4, "a failed read keeps the day's last good count")
        tomorrow = NOW + DAY
        self.assertIsNone(li.closed_today_for("o/r", tomorrow, cache, runner=self.fake_one(0, code=1)), "yesterday's count is never shown as today's")
        self.assertEqual(li.closed_today_for("o/r", tomorrow, cache, runner=self.fake_one(1)), 1)

    def test_finished_work_counts_issues_dated_rows_set_done_and_deck_cards_completed(self):
        hist = {}
        self.intake(now=NOW - 5 * 3600, cards=[card(1), card(2)], rows=[row("d1"), row("d2")], hist=hist)
        out = self.intake(cards=[card(1), card(2, stack="Completed")], rows=[row("d1", "done"), row("d2")], hist=hist,
                          today={"harmonic-egg": 2, "claude-commandz": 1}, flows={"harmonic-egg": li.make_flow(24, 22, NOW - 7 * DAY, NOW, True)})
        today = {p["key"]: p["n"] for p in out["movement"]["closed"]["today"]["parts"]}
        self.assertEqual(today, {"harmonic-egg": 2, "claude-commandz": 1, "deck": 1, "deadlines": 1})
        self.assertEqual(out["movement"]["closed"]["today"]["total"], 5)
        week = {p["key"]: p["n"] for p in out["movement"]["closed"]["week"]["parts"]}
        self.assertEqual((week["harmonic-egg"], week["claude-commandz"], week["deck"], week["deadlines"]), (24, None, 1, 1))
        self.assertTrue(out["movement"]["closed"]["week"]["partial"], "a repo with no reading makes the week partial, not zero")

    def test_a_dated_row_set_done_leaves_the_list_on_the_very_next_build_not_the_next_day(self):
        hist = {}
        self.assertEqual(self.intake(now=NOW - 600, rows=[row("d1")], hist=hist)["counts"]["P1"]["all"], 1)
        after = self.intake(rows=[row("d1", "done")], hist=hist)
        self.assertEqual(after["movement"]["total"], 0)
        self.assertEqual([t for t in after["tickets"] if t["source"] == "deadlines"], [])

    def test_the_total_change_is_read_against_the_last_reading_before_midnight(self):
        hist = {}
        self.intake(now=NOW - 14 * 3600, issues=[issue(n) for n in range(1, 8)], hist=hist)
        out = self.intake(issues=[issue(n) for n in range(1, 4)], hist=hist)
        self.assertEqual({k: out["movement"]["change"][k] for k in ("from", "to", "delta", "midnight")}, {"from": 7, "to": 3, "delta": -4, "midnight": True})

    def test_a_board_younger_than_midnight_says_it_counts_from_its_first_reading(self):
        hist = {}
        self.intake(now=NOW - 3600, issues=[issue(1), issue(2)], hist=hist)
        out = self.intake(issues=[issue(1)], hist=hist)
        self.assertEqual((out["movement"]["change"]["delta"], out["movement"]["change"]["midnight"]), (-1, False))

    def test_without_a_history_there_is_a_total_and_no_made_up_change(self):
        m = self.intake(issues=[issue(1)])["movement"]
        self.assertEqual(m["total"], 1)
        self.assertIsNone(m["change"])
        self.assertTrue(all(p["n"] is None for p in m["closed"]["week"]["parts"] if p["key"] in ("deck", "deadlines")))

    def test_collect_intake_asks_for_the_days_closed_issues_through_the_same_fake_gh(self):
        cache, run = {}, self.fake_one(6)
        out = li.collect_intake(NOW, cache, False, [], [], [], deadlines_path=HERE / "no-deadlines.tsv", runner=run)
        today = {p["key"]: p["n"] for p in out["movement"]["closed"]["today"]["parts"]}
        self.assertEqual((today["harmonic-egg"], today["claude-commandz"]), (6, 6))


if __name__ == "__main__":
    unittest.main()

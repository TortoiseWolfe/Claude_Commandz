"""Tests for lane_board_intake.py: made-up issues, cards and dates only; gh is a fake and nothing here touches GitHub or a real board."""
import json
import re
import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import lane_board_intake as li  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=ET).timestamp()
DAY = 86400


def rules():
    # The slot math tests below count with 5 slots. The shipped file says 10 since the lane filler (PR 478), and that number is a setting,
    # not what these tests are about; the one test of the shipped value (RuleFile) reads li.load_rules() itself.
    r = li.load_rules()
    r["lane_slots"] = 5
    return r


def issue(n, labels=(), age=3, title="made-up title", body=""):
    created = datetime.fromtimestamp(NOW - age * DAY, ET).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"number": n, "title": title, "labels": list(labels), "created_at": created, "url": f"https://example.test/{n}", "body": body}


def card(cid, stack="Next", due="", changed="2026-12-01", lanes=(), waiting=False):
    return {"board": 2, "id": cid, "title": "made-up card %d" % cid, "stack": stack, "changed": changed, "due": due,
            "waiting_stack": waiting, "lanes": list(lanes), "read_at": NOW - 60}


def build(issues=None, cards=None, rows=None, lanes=None, rule=None):
    r = rule or rules()
    lists = {"harmonic-egg": (issues if issues is not None else [], NOW - 60), "claude-commandz": ([], NOW - 60)}
    return li.build_intake(NOW, r, lists, cards or [], rows if rows is not None else [], lanes or [])


def who(login, kind="User"):
    return None if login is None else {"login": login, "__typename": kind}


def written(number, title, author="owner-person", edited_by=None, renamed_by=None, kind="User"):
    """One open issue as trusted_issue's list query answers it."""
    return {"number": number, "title": title, "author": who(author, kind), "editor": who(edited_by),
            "lastEditedAt": "2026-12-25T00:00:00Z" if edited_by else None,
            "timelineItems": {"nodes": [{"actor": who(renamed_by)}] if renamed_by else []}}


class OpenIssues:
    """The fake GitHub for start-list and start-wake: the open issues by repo, and who may write to a repo."""
    def __init__(self, lists):
        rule = {s["key"]: s.get("repo") for s in li.load_rules()["sources"]}
        self.issues = {rule[key]: [written(i["number"], i["title"]) for i in found] for key, found in lists.items()}
        self.broken, self.lists = set(), []

    def __call__(self, cmd, **_kw):
        done = lambda rc, out="", err="": subprocess.CompletedProcess(cmd, rc, out, err)
        if cmd[:3] == ["gh", "api", "graphql"]:
            fields = dict(a.split("=", 1) for a in cmd[3:] if "=" in a)
            repo = "%s/%s" % (fields["owner"], fields["name"])
            self.lists.append(repo)
            if repo in self.broken:
                return done(1, err="HTTP 502")
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.issues.get(repo, [])}
            return done(0, json.dumps({"data": {"repository": {"issues": page}}}))
        login = cmd[2].split("/")[-2]
        return done(0, {"owner-person": "admin", "helper": "write"}.get(login, "read") + "\n")


def fake_github(test, **lists):
    """Every listed issue is open and written by a project person; li.main never reaches the real gh."""
    patch = mock.patch.object(li.trusted_issue, "RUN", OpenIssues({key.replace("_", "-"): found for key, found in lists.items()}))
    patch.start()
    test.addCleanup(patch.stop)


class StartListIsProjectPeopleOnly(unittest.TestCase):
    """Jonathan, 26 Dec 2026: the hub's start list holds a stranger's issue."""
    def setUp(self):
        mine = [issue(1, title="owner job"), issue(2, title="stranger wrote"), issue(3, title="stranger edited"),
                issue(4, title="stranger renamed"), issue(5, title="bot wrote"), issue(6, title="helper job")]
        self.gh = OpenIssues({"claude-commandz": mine, "harmonic-egg": [issue(8, title="client job")]})
        self.repo = li._source_repo("claude-commandz", li.load_rules())
        self.other = li._source_repo("harmonic-egg", li.load_rules())
        self.gh.issues[self.repo] = [written(1, "owner job"), written(2, "stranger wrote", "stranger"),
                                     written(3, "stranger edited", edited_by="stranger"), written(4, "stranger renamed", renamed_by="stranger"),
                                     written(5, "bot wrote", "some-bot", kind="Bot"), written(6, "helper job now", "helper")]
        tickets = [{"ready": True, "flag": "P2", "source": "claude-commandz", "ref": "#%d" % i["number"], "title": i["title"]} for i in mine]
        tickets.append({"ready": True, "flag": "P2", "source": "harmonic-egg", "ref": "#8", "title": "client job"})
        tickets.append({"ready": True, "flag": "P2", "source": "deck", "ref": "card 9", "title": "card job"})
        for n, t in enumerate(tickets):
            t["id"] = "t%d" % n
        self.block = {"slots": 10, "working": 0, "tickets": tickets, "next_jobs": ["P2 claude-commandz #2 stranger wrote"]}
        patch = mock.patch.object(li.trusted_issue, "RUN", self.gh)
        patch.start()
        self.addCleanup(patch.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Path(folder.name) / "model.json"

    def run_it(self, command="start-list", block=None):
        self.model.write_text(json.dumps({"built_at": NOW, "intake": block or self.block}))
        argv = [command, "--model", str(self.model)]
        if command == "start-wake":
            argv += ["--state", str(self.model.with_name("s.json")), "--now", str(NOW)]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"AFA_MACHINE": "NX-01"}), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(li.main(argv), 0)
        return out.getvalue(), err.getvalue()

    def test_an_outsiders_issue_is_never_named_and_the_title_is_githubs(self):
        out, err = self.run_it()
        self.assertEqual(sorted(out.splitlines()), ["P2 claude-commandz #1 owner job", "P2 claude-commandz #6 helper job now",
                                                    "P2 deck card 9 card job", "P2 harmonic-egg #8 client job"])
        for number in (2, 3, 4, 5):
            self.assertIn("HELD %s #%d" % (self.repo, number), err)
        self.assertNotIn("stranger wrote", err)

    def test_the_wake_line_counts_only_what_passed(self):
        out, _ = self.run_it("start-wake")
        self.assertIn("4 ready job(s) have no lane", out)

    def test_a_repo_that_cannot_be_read_gives_no_job_and_the_rest_still_show(self):
        self.gh.broken.add(self.repo)
        out, err = self.run_it()
        self.assertNotIn("claude-commandz", out)
        self.assertIn("harmonic-egg #8", out)
        self.assertIn("could not check who wrote", err)

    def test_an_issue_that_is_not_open_is_not_named(self):
        self.gh.issues[self.other] = []
        self.assertNotIn("harmonic-egg", self.run_it()[0])

    def test_the_answer_is_reused_until_a_new_number_shows_up(self):
        self.run_it()
        self.run_it()
        self.assertEqual(self.gh.lists, [self.repo, self.other])
        self.gh.issues[self.other].append(written(11, "stranger again", "stranger"))
        block = dict(self.block, tickets=self.block["tickets"] + [{"ready": True, "flag": "P2", "source": "harmonic-egg", "ref": "#11", "title": "x", "id": "t11"}])
        self.assertNotIn("#11", self.run_it(block=block)[0])
        self.assertEqual(self.gh.lists, [self.repo, self.other, self.other])

    def test_a_source_the_rules_do_not_list_is_never_passed_unchecked(self):
        with mock.patch.object(li, "load_rules", lambda *a, **k: {"sources": []}):      # what the built-in defaults hold
            out, err = self.run_it()
        self.assertEqual(out, "")
        self.assertIn("the rules do not list that source", err)
        self.assertNotIn("stranger", out + err)

    def test_with_no_free_slot_nothing_is_named_and_github_is_not_asked(self):
        self.assertEqual(self.run_it(block=dict(self.block, working=10))[0], "")
        self.assertEqual(self.gh.lists, [])


class RuleFile(unittest.TestCase):
    def test_the_shipped_rule_file_has_every_flag_and_every_source(self):
        r = li.load_rules()
        self.assertEqual(set(r["flags"]), set(li.FLAGS))
        self.assertEqual([s["key"] for s in r["sources"]], ["harmonic-egg", "claude-commandz", "deck", "deadlines"])
        self.assertEqual(r["lane_slots"], 10)          # PR 478: the lane filler runs ten slots
        self.assertEqual(r["console_day_ceiling_usd"], 100)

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

    def test_session_prime_and_next_session_issues_are_excluded_from_tickets(self):
        """session-prime: roadmap issues and next-session labeled issues are never lane work."""
        issues = [
            issue(1, title="session-prime: roadmap + orient-fast prompt for new sessions", labels=["documentation", "next-session", "housekeeping"]),
            issue(2, title="session-prime: weekly review", labels=["documentation"]),
            issue(3, title="Regular issue", labels=["next-session"]),
            issue(4, title="Another regular issue"),
        ]
        t = {x["ref"]: x for x in self.one(issues=issues)}
        self.assertEqual(set(t.keys()), {"#4"}, "only the plain issue without session-prime prefix or next-session label appears")
        self.assertEqual(t["#4"]["title"], "Another regular issue")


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

    def p4_block(self, n_client, n_p4, working=0):
        """Made-up board: n_client ready client issues (P2), n_p4 ready non-client issues (P4, from the Claude_Commandz source)."""
        lists = {"harmonic-egg": ([issue(i, title="client job %d" % i) for i in range(1, n_client + 1)], NOW - 60),
                 "claude-commandz": ([issue(i, title="tool job %d" % i) for i in range(500, 500 + n_p4)], NOW - 60)}
        return li.build_intake(NOW, rules(), lists, [], [], [{"group": "working"}] * working)

    def test_open_slots_are_slots_minus_working_and_ready_jobs_do_not_use_them_up(self):
        out = build(issues=[issue(i) for i in range(1, 127)], lanes=[])        # 5 slots, 0 working, 126 ready client jobs
        self.assertEqual((out["slots"], out["working"], out["ready_client"], out["opening"]), (5, 0, 126, 5))
        out = build(issues=[issue(i) for i in range(1, 127)], lanes=[{"group": "working"}] * 2)
        self.assertEqual((out["working"], out["ready_client"], out["opening"]), (2, 126, 3))
        out = build(issues=[issue(i) for i in range(1, 127)], lanes=[{"group": "working"}] * 5)
        self.assertEqual((out["working"], out["opening"]), (5, 0))

    def test_idle_lanes_do_not_use_a_slot(self):
        out = build(issues=[issue(1), issue(2), issue(3, ["blocked:client"])], lanes=self.lanes(2))
        self.assertEqual((out["slots"], out["working"], out["ready_client"], out["opening"]), (5, 2, 2, 3))

    def test_waiting_tickets_and_non_client_tickets_are_not_ready_client_jobs(self):
        out = build(issues=[issue(3, ["blocked:client"])], lanes=self.lanes(1))
        self.assertEqual((out["ready_client"], out["opening"]), (0, 4))
        out = self.p4_block(2, 3)
        self.assertEqual((out["ready_client"], out["counts"]["P4"]["ready"]), (2, 3))     # P4 is not counted as client work

    def test_the_opening_never_goes_below_zero(self):
        out = build(issues=[issue(i) for i in range(1, 9)], lanes=self.lanes(7))
        self.assertEqual((out["working"], out["opening"]), (7, 0))

    def test_p4_jobs_are_offered_only_after_p0_to_p2_jobs(self):
        out = self.p4_block(2, 3)
        jobs = out["next_jobs"]
        self.assertEqual([j.split(" ", 1)[0] for j in jobs], ["P2", "P2", "P4", "P4", "P4"])
        out = self.p4_block(2, 3, working=3)           # two free slots: both go to client work, P4 waits
        self.assertEqual([j.split(" ", 1)[0] for j in out["next_jobs"]], ["P2", "P2"])

    def test_p4_jobs_fill_the_slots_when_no_client_job_is_ready(self):
        out = self.p4_block(0, 7, working=1)
        self.assertEqual((out["opening"], out["ready_client"]), (4, 0))
        self.assertEqual([j.split(" ", 1)[0] for j in out["next_jobs"]], ["P4"] * 4)
        self.assertIn("P4", out["fills"])

    def test_the_rule_file_says_which_flags_fill_a_slot(self):
        r = rules()
        self.assertEqual(r["fills_slots"], ["P0", "P1", "P2", "P4"])
        r["fills_slots"] = ["P0", "P1"]
        out = build(issues=[issue(i) for i in range(1, 9)], lanes=self.lanes(1), rule=r)   # all P2: they no longer count as ready client jobs
        self.assertEqual((out["fills"], out["ready_client"], out["opening"]), (["P0", "P1"], 0, 4))
        self.assertEqual(build(issues=[issue(1)])["fills"], ["P0", "P1", "P2", "P4"])
        r["fills_slots"] = ["nonsense"]
        self.assertEqual(build(rule=r)["fills"], ["P0", "P1", "P2", "P4"])

    def test_counts_hold_the_full_totals_per_flag_and_the_model_is_capped(self):
        out = build(issues=[issue(i) for i in range(1, 201)])
        self.assertEqual(out["counts"]["P2"], {"all": 200, "ready": 200, "held": 0})
        self.assertEqual(out["tickets_total"], 200)
        self.assertEqual(len(out["tickets"]), li.TICKET_CAP)


class MachineScope(unittest.TestCase):
    """Issue 309: a source that belongs to one machine (harmonic-egg is NX-01's) is never named as filler on the other machine."""
    def block(self):
        return build(issues=[issue(1, ["outage"], title="fixture outage"), issue(2, age=20, title="older fixture job")], lanes=[{"group": "working"}])

    def test_the_rule_file_gives_harmonic_egg_to_nx01(self):
        by = {s["key"]: s for s in rules()["sources"]}
        self.assertEqual(by["harmonic-egg"]["machine"], "nx-01")
        self.assertNotIn("machine", by["claude-commandz"])
        self.assertEqual(self.block()["source_machines"], {"harmonic-egg": "nx-01"})

    def test_the_tower_names_none_of_nx01s_jobs_and_nx01_still_names_them(self):
        block = self.block()
        self.assertEqual(li.start_list(block, machine="NCC-74656"), [])
        self.assertEqual(len(li.start_list(block, machine="NX-01")), 2)
        with TemporaryDirectory() as folder:
            tower_state, nx_state = Path(folder) / "tower.json", Path(folder) / "nx.json"
            self.assertIsNone(li.start_wake(block, tower_state, NOW, built_at=NOW, machine="NCC-74656"))
            self.assertFalse(tower_state.exists())
            self.assertIn("2 ready job(s) have no lane: P0 harmonic-egg x1, P2 harmonic-egg x1", li.start_wake(block, nx_state, NOW, built_at=NOW, machine="NX-01"))

    def test_a_peers_jobs_do_not_use_up_the_free_slots_of_this_machines_own(self):
        lists = {"harmonic-egg": ([issue(1, title="peer job one"), issue(2, title="peer job two")], NOW), "claude-commandz": ([issue(9, title="own job")], NOW)}
        rule = rules()
        rule["sources"] = [dict(s, client=True) if s["key"] == "claude-commandz" else s for s in rule["sources"]]   # a ready P2 job of this machine's own
        block = li.build_intake(NOW, rule, lists, [], [], [{"group": "working"}] * 3)     # two free slots, three ready jobs
        lists["harmonic-egg"] = ([issue(n, age=30, title="peer job") for n in range(1, 4)], NOW)     # older, so they sort first and would fill both slots
        block = li.build_intake(NOW, rule, lists, [], [], [{"group": "working"}] * 3)
        self.assertEqual([j.split(" ")[1] for j in li.start_list(block, machine="NX-01")], ["harmonic-egg", "harmonic-egg"])
        self.assertEqual(li.start_list(block, machine="NCC-74656"), ["P2 claude-commandz #9 own job"])

    def test_an_unknown_machine_takes_nothing_that_belongs_to_a_peer(self):
        self.assertEqual(li.start_list(self.block(), machine=""), [])

    def test_the_command_reads_this_machine_from_the_environment(self):
        fake_github(self, harmonic_egg=[issue(1, title="fixture outage"), issue(2, title="older fixture job")])
        with TemporaryDirectory() as folder:
            model = Path(folder) / "model.json"
            model.write_text(json.dumps({"built_at": NOW, "intake": self.block()}))
            argv = ["start-wake", "--model", str(model), "--state", str(Path(folder) / "s.json"), "--now", str(NOW)]
            for machine, quiet in (("NCC-74656", True), ("NX-01", False)):
                out = io.StringIO()
                with mock.patch.dict(os.environ, {"AFA_MACHINE": machine}), redirect_stdout(out):
                    self.assertEqual(li.main(argv), 0)
                self.assertEqual(out.getvalue() == "", quiet, machine)


class CardAsks(unittest.TestCase):
    """2 Jan 2027: cards 206 and 275 waited on a person and read "ready to start". The card's own ASK FOR heading says who; the board keeps since when."""
    DECK = {"key": "deck", "name": "Co-op Deck", "client": True}

    def ticket(self, c, snap, now=NOW):
        li.card_ask_marks([c], snap, now)
        return li.card_tickets(self.DECK, [c], now, rules())[0]

    def test_a_card_that_asks_someone_says_who_and_since_when_never_ready(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "card-asks.json"
            c = dict(card(206, stack="Blocked", changed="2026-12-08"), asks=["Rowan"])
            t = self.ticket(c, snap)
            self.assertEqual((t["ready"], t["flag"]), (False, "P3"))
            self.assertEqual(t["waiting_on"], "Rowan since 8 Dec")
            self.assertEqual(t["why"], "waiting on Rowan since 8 Dec")
            self.assertNotIn("ready to start", json.dumps(t))
            # a later edit of the card does not restart the wait
            later = dict(card(206, stack="Blocked", changed="2026-12-10"), asks=["Rowan"])
            self.assertEqual(self.ticket(later, snap)["waiting_on"], "Rowan since 8 Dec")
            # the heading comes off the card: the wait is over and forgotten
            done = card(206, stack="Next", changed="2026-12-10")
            self.assertTrue(self.ticket(done, snap)["ready"])
            self.assertEqual(json.loads(snap.read_text()), {})

    def test_others_open_punch_steps_join_an_ask_and_our_own_do_not(self):
        with TemporaryDirectory() as folder:
            steps = [{"owner": "Mine", "text": "a", "done": False}, {"owner": "**Rowan", "text": "b", "done": False},
                     {"owner": "Lee", "text": "c", "done": True}]
            c = dict(card(275, stack="Pending", changed="2026-12-08"), asks=["Sam"], punch=steps)
            self.assertEqual(self.ticket(c, Path(folder) / "a.json")["waiting_on"], "Sam and Rowan since 8 Dec")

    def test_a_card_with_no_step_of_ours_left_waits_on_the_others(self):
        with TemporaryDirectory() as folder:
            steps = [{"owner": "Mine", "text": "a", "done": True}, {"owner": "Rowan", "text": "b", "done": False}]
            c = dict(card(9, changed="2026-12-08"), punch=steps)
            self.assertEqual(self.ticket(c, Path(folder) / "a.json")["waiting_on"], "Rowan since 8 Dec")
            ours = dict(card(10, changed="2026-12-08"), punch=[{"owner": "Mine", "text": "a", "done": False},
                                                                {"owner": "Rowan", "text": "b", "done": False}])
            self.assertTrue(self.ticket(ours, Path(folder) / "b.json")["ready"])

    def test_a_card_in_a_blocked_column_is_not_ready_even_with_nobody_named(self):
        with TemporaryDirectory() as folder:
            t = self.ticket(card(11, stack="Blocked", changed="2026-12-08"), Path(folder) / "a.json")
            self.assertEqual((t["ready"], t["waiting_on"]), (False, "someone (Blocked column) since 8 Dec"))

    def test_a_board_that_failed_to_read_keeps_its_since_dates(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "a.json"
            self.ticket(dict(card(206, changed="2026-12-08"), asks=["Rowan"]), snap)
            li.card_ask_marks([dict(card(5), board=11)], snap, NOW)
            self.assertEqual(self.ticket(dict(card(206, changed="2026-12-10"), asks=["Rowan"]), snap)["waiting_on"], "Rowan since 8 Dec")


class CardWaits(unittest.TestCase):
    """17 Dec 2026: a card whose open inbox line waits on someone, and that has not changed since, is a wait (P3), so it never fills a slot or wakes the hub."""
    LINE = "- [ ] 2026-12-09 09:00 | Hub: Waiting on Greg: reply for card %d | detail | 18c2f0a1b2c3d4e5\n"

    def run_marks(self, cards, inbox, snap):
        li.card_waits_on(cards, inbox)
        return li.card_wait_marks(cards, snap)

    def test_a_card_that_waits_on_a_person_is_p3_until_the_card_changes(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "card-waits.json"
            cards = [card(7, changed="2026-12-08")]
            marks = self.run_marks(cards, self.LINE % 7, snap)
            self.assertEqual(marks, {(2, 7): "greg"})
            t = li.card_tickets({"key": "deck", "name": "Co-op Deck", "client": True}, cards, NOW, rules(), waits=marks)[0]
            self.assertEqual((t["flag"], t["ready"]), ("P3", False))
            self.assertIn("greg", t["waiting"] if isinstance(t.get("waiting"), str) else json.dumps(t))
            # the Deck card moves: the wait is lifted, and stays lifted on the next build
            moved = [card(7, changed="2026-12-11")]
            self.assertEqual(self.run_marks(moved, self.LINE % 7, snap), {})
            self.assertEqual(self.run_marks(moved, self.LINE % 7, snap), {})
            t = li.card_tickets({"key": "deck", "name": "Co-op Deck", "client": True}, moved, NOW, rules(), waits={})[0]
            self.assertTrue(t["ready"])

    def test_a_newer_line_or_another_person_starts_a_fresh_wait_and_a_closed_line_forgets_it(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "card-waits.json"
            self.run_marks([card(7, changed="2026-12-08")], self.LINE % 7, snap)
            moved = [card(7, changed="2026-12-11")]
            newer = "- [ ] 2026-12-12 09:00 | Hub: Waiting on Greg: reply for card 7 | detail\n"
            self.assertEqual(self.run_marks(moved, newer, snap), {(2, 7): "greg"})
            other = "- [ ] 2026-12-12 09:00 | Hub: Waiting on William: reply for card 7 | detail\n"
            self.assertEqual(self.run_marks([card(7, changed="2026-12-13")], other, snap), {(2, 7): "william"})
            self.assertEqual(self.run_marks([card(7, changed="2026-12-13")], "", snap), {})
            self.assertEqual(json.loads(snap.read_text()), {})

    def test_a_line_that_waits_on_nobody_or_on_the_fleet_is_no_wait(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "card-waits.json"
            inbox = ("- [ ] 2026-12-09 09:00 | Job: card 7 fix | x\n"
                     "- [ ] 2026-12-09 09:00 | Hub: waiting on hub: card 8 | x\n"
                     "- [x] 2026-12-09 09:00 | Hub: waiting on Greg: card 9 | x\n")
            self.assertEqual(self.run_marks([card(7), card(8), card(9)], inbox, snap), {})

    def test_a_waiting_card_does_not_fill_a_slot_or_start_a_wake(self):
        with TemporaryDirectory() as folder:
            snap = Path(folder) / "card-waits.json"
            cards = [card(7, changed="2026-12-08"), card(8, changed="2026-12-08")]
            marks = self.run_marks(cards, self.LINE % 7, snap)
            block = li.build_intake(NOW, rules(), {"harmonic-egg": ([], NOW), "claude-commandz": ([], NOW)}, cards, [], [], card_waits=marks)
            self.assertEqual([j for j in li.start_list(block) if " card 7" in j], [])
            self.assertTrue(any(" card 8" in j for j in li.start_list(block)))


class StartWake(unittest.TestCase):
    """Issue 211: a free lane slot with a ready P0 to P2 job and no lane on it makes one "filler:" line for the hub."""
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"AFA_MACHINE": "NX-01"})     # these jobs are Harmonic Egg's: NX-01 takes them
        patch.start()
        self.addCleanup(patch.stop)

    def block(self, working=1, issues=None):
        return build(issues=issues if issues is not None else [issue(1, ["outage"], title="fixture outage"), issue(2, age=20, title="older fixture job")],
                     lanes=[{"group": "working"}] * working)

    def test_a_free_slot_and_a_ready_job_names_the_jobs_once(self):
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            line = li.start_wake(self.block(), state, NOW, built_at=NOW)
            self.assertTrue(line.startswith("filler: 4 lane slot(s) free (1 of 5 working) and 2 ready job(s) have no lane: P0 harmonic-egg x1, P2 harmonic-egg x1."))
            self.assertNotIn("fixture outage", line)   # a title is outside text: counts only
            self.assertIsNone(li.start_wake(self.block(), state, NOW + 7200, built_at=NOW + 7200))   # the same list is named once

    def test_a_changed_list_waits_for_the_gap(self):
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            li.start_wake(self.block(), state, NOW, built_at=NOW)
            other = self.block(issues=[issue(3, title="a different fixture job")])
            self.assertIsNone(li.start_wake(other, state, NOW + 600, built_at=NOW + 600))             # 10 minutes: too soon
            self.assertIn("1 ready job(s) have no lane: P2 harmonic-egg x1", li.start_wake(other, state, NOW + 1900, built_at=NOW + 1900))

    def test_the_same_ready_set_is_named_once_even_when_the_free_slots_cut_it_differently(self):
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            issues = [issue(n, age=10 + n, title="made-up job %d" % n) for n in (1, 2, 3)]
            self.assertIsNotNone(li.start_wake(self.block(working=3, issues=issues), state, NOW, built_at=NOW))          # two free slots: the cut holds two jobs
            self.assertIsNone(li.start_wake(self.block(working=2, issues=issues), state, NOW + 3600, built_at=NOW + 3600))  # three free: the cut moved, the set did not
            self.assertIsNone(li.start_wake(self.block(working=4, issues=issues), state, NOW + 7200, built_at=NOW + 7200))
            more = issues + [issue(4, age=50, title="made-up job 4")]
            self.assertIsNotNone(li.start_wake(self.block(working=3, issues=more), state, NOW + 10800, built_at=NOW + 10800))   # a new job is news

    def test_no_free_slot_no_ready_job_or_a_stale_board_say_nothing(self):
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            self.assertIsNone(li.start_wake(self.block(working=5), state, NOW, built_at=NOW))
            self.assertIsNone(li.start_wake(self.block(issues=[]), state, NOW, built_at=NOW))
            self.assertIsNone(li.start_wake(self.block(), state, NOW, built_at=NOW - 3600))
            self.assertFalse(state.exists())

    def test_only_the_flags_that_fill_slots_count(self):
        block = self.block()
        block["next_jobs"] = ["P3 harmonic-egg #9 a low job"]
        with TemporaryDirectory() as folder:
            self.assertIsNone(li.start_wake(block, Path(folder) / "filler.json", NOW, built_at=NOW))

    def test_a_ready_p4_job_wakes_the_hub_when_no_client_job_is_ready(self):
        block = self.block()
        block["next_jobs"] = ["P4 harmonic-egg #10 a tooling job"]
        with TemporaryDirectory() as folder:
            line = li.start_wake(block, Path(folder) / "filler.json", NOW, built_at=NOW)
        self.assertIn("1 ready job(s) have no lane: P4 harmonic-egg x1", line)

    def test_a_job_that_gets_a_lane_clears_the_memory_but_not_the_gap(self):
        # 16 Dec 2026: the list went empty for one poll and came back, and the same "P2 harmonic-egg x1" line printed twice in 4 minutes.
        # Emptying the list forgets WHICH list was named (a later new one is news) but never when a line was last printed.
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            self.assertIsNotNone(li.start_wake(self.block(), state, NOW, built_at=NOW))
            self.assertIsNone(li.start_wake(self.block(issues=[]), state, NOW + 60, built_at=NOW + 60))
            self.assertIsNone(li.start_wake(self.block(), state, NOW + 120, built_at=NOW + 120))        # the same list back after a flicker: still inside the gap
            self.assertIsNone(li.start_wake(self.block(issues=[]), state, NOW + 180, built_at=NOW + 180))
            self.assertIsNone(li.start_wake(self.block(), state, NOW + 240, built_at=NOW + 240))        # 4 minutes after the first line: quiet
            self.assertIsNotNone(li.start_wake(self.block(), state, NOW + 1900, built_at=NOW + 1900))   # a list that is still there after the gap is named again

    def test_a_flickering_list_never_prints_twice_inside_the_gap(self):
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            lines = []
            for minute in range(0, 29):
                block = self.block(issues=[] if minute % 2 else None)
                got = li.start_wake(block, state, NOW + minute * 60, built_at=NOW + minute * 60)
                lines.append(got)
            self.assertEqual(1, len([x for x in lines if x]))

    def test_two_polls_at_once_print_one_line(self):
        from concurrent.futures import ThreadPoolExecutor
        with TemporaryDirectory() as folder:
            state = Path(folder) / "filler.json"
            block = self.block()
            with ThreadPoolExecutor(max_workers=8) as pool:
                got = list(pool.map(lambda _: li.start_wake(block, state, NOW, built_at=NOW), range(8)))
            self.assertEqual(1, len([x for x in got if x]))

    def test_the_command_prints_the_line_and_nothing_when_quiet(self):
        fake_github(self, harmonic_egg=[issue(1, title="fixture outage"), issue(2, title="older fixture job")])
        with TemporaryDirectory() as folder:
            model = Path(folder) / "model.json"
            model.write_text(json.dumps({"built_at": NOW, "intake": self.block()}))
            argv = ["start-wake", "--model", str(model), "--state", str(Path(folder) / "s.json"), "--now", str(NOW)]
            first, second = io.StringIO(), io.StringIO()
            with redirect_stdout(first):
                self.assertEqual(li.main(argv), 0)
            with redirect_stdout(second):
                self.assertEqual(li.main(argv), 0)
        self.assertTrue(first.getvalue().startswith("filler: "))
        self.assertEqual(second.getvalue(), "")


class LaneOwnsIssue(unittest.TestCase):
    """16 Dec 2026: harmonic-egg #225 and #232 were listed as ready with no lane while lanes he-auth-225 and he-playback-232 worked them."""

    def setUp(self):
        patch = mock.patch.dict(os.environ, {"AFA_MACHINE": "NX-01"})
        patch.start()
        self.addCleanup(patch.stop)
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def lane(self, name, repo="harmonic-egg", prompt=None, group="working"):
        folder = "2026-12-16-" + name
        if prompt is not None:
            (Path(self.dir.name) / folder).mkdir(parents=True, exist_ok=True)
            (Path(self.dir.name) / folder / "prompt.md").write_text(prompt, encoding="utf-8")
        return {"name": name, "repo": repo, "folder": folder, "group": group}

    def ready(self, lanes, numbers=(225, 232, 238)):
        out = li.build_intake(NOW, rules(), {"harmonic-egg": ([issue(n) for n in numbers], NOW - 60), "claude-commandz": ([], NOW - 60)},
                              [], [], lanes, lanes_dir=self.dir.name)
        return [t["ref"] for t in out["tickets"] if t["ready"] and t["source"] == "harmonic-egg"], out

    def test_a_working_lane_named_with_the_number_owns_the_issue(self):
        refs, out = self.ready([self.lane("he-auth-225"), self.lane("he-playback-232")])
        self.assertEqual(refs, ["#238"])
        owned = {t["ref"]: t.get("lane") for t in out["tickets"]}
        self.assertEqual(owned["#225"], "he-auth-225")
        self.assertEqual(owned["#232"], "he-playback-232")
        self.assertNotIn("#225", " ".join(out["next_jobs"]))
        self.assertNotIn("#232", " ".join(out["next_jobs"]))

    def test_the_prompt_names_the_issue_when_the_lane_name_does_not(self):
        lanes = [self.lane("auth-fix", prompt="# Lane auth-fix: harmonic-egg #225\n\nSee https://github.com/TortoiseWolfe/harmonic-egg/issues/232 and issue 474.\n")]
        refs, _ = self.ready(lanes, numbers=(225, 232, 238, 474))
        self.assertEqual(refs, ["#238", "#474"])      # #225 by the title line, #232 by the link; "issue 474" in the middle of the prompt owns nothing

    def test_a_number_inside_another_number_never_matches(self):
        lanes = [self.lane("he-auth-2250", prompt="# Lane x\n\nhttps://github.com/TortoiseWolfe/harmonic-egg/issues/2320 and #2250 and p2-fix-1225\n"),
                 self.lane("he-v2-fix")]
        refs, _ = self.ready(lanes)
        self.assertEqual(refs, ["#225", "#232", "#238"])
        self.assertEqual(li.lane_issue_numbers(lanes[0], "TortoiseWolfe/harmonic-egg", self.dir.name), {2250, 2320})

    def test_a_lane_in_another_repo_with_the_same_number_owns_nothing_here(self):
        other = self.lane("cc-fix-225", repo="Claude_Commandz", prompt="# Lane cc-fix-225: Claude_Commandz #225\n\nhttps://github.com/TortoiseWolfe/Claude_Commandz/issues/232\n")
        refs, _ = self.ready([other])
        self.assertEqual(refs, ["#225", "#232", "#238"])
        # but a lane in another folder that links this repo's issue does own it
        linked = self.lane("hub-side", repo="workspace", prompt="Work https://github.com/TortoiseWolfe/harmonic-egg/issues/238\n")
        refs, _ = self.ready([other, linked])
        self.assertEqual(refs, ["#225", "#232"])

    def test_only_a_working_lane_owns_an_issue(self):
        refs, _ = self.ready([self.lane("he-auth-225", group="idle"), self.lane("he-playback-232", group="waiting")])
        self.assertEqual(refs, ["#225", "#232", "#238"])

    def test_a_blocked_stopped_or_windowless_lane_never_owns_an_issue(self):
        # Jonathan, 21 Dec 2026: "a stopped lane never counts as working on a card". The group alone is not enough: each lane here says "working".
        for extra in ({"window": False}, {"report_line1": "BLOCKED | waits on a person"}, {"state": "stopped"}, {"state": "no window"},
                      {"state": "done"}, {"state": "exit1"}):
            refs, _ = self.ready([dict(self.lane("he-auth-225"), **extra)])
            self.assertEqual(refs, ["#225", "#232", "#238"], extra)
        for extra in ({"window": True, "state": "idle", "report_line1": "WORKING | on it"}, {"window": None, "state": "working"}):
            refs, _ = self.ready([dict(self.lane("he-auth-225"), **extra)])
            self.assertEqual(refs, ["#232", "#238"], extra)

    def test_start_wake_does_not_name_an_owned_issue(self):
        _, out = self.ready([self.lane("he-auth-225"), self.lane("he-playback-232")])
        with TemporaryDirectory() as folder:
            line = li.start_wake(out, Path(folder) / "filler.json", NOW, built_at=NOW)
        self.assertIsNotNone(line)
        self.assertIn("1 ready job(s)", line)


class StartList(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"AFA_MACHINE": "NX-01"})     # these jobs are Harmonic Egg's: NX-01 takes them
        patch.start()
        self.addCleanup(patch.stop)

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
        self.assertEqual(out["opening"], 3)  # open slots are slots minus working: ready jobs fill them, they do not use them up
        self.assertEqual(out["next_jobs"], expected)  # so the list is as long as the open slots, three here
        fake_github(self, harmonic_egg=[issue(1, title="fixture outage"), issue(2, title="older fixture job"), issue(3, title="newer fixture job")])
        with TemporaryDirectory() as folder:
            model = Path(folder) / "model.json"
            model.write_text(json.dumps({"intake": out}))
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = li.main(["start-list", "--model", str(model)])
        self.assertEqual(status, 0)
        self.assertEqual(stdout.getvalue().splitlines(), expected)

    def test_co_op_deck_cards_take_p2_slots_ahead_of_older_harmonic_egg_issues(self):
        # Jonathan, 16 Dec 2026: co-op cards take lane slots ahead of everything except a Harmonic Egg production problem.
        out = build(issues=[issue(2, age=40, title="oldest fixture job"), issue(3, age=1, title="newer fixture job")],
                    cards=[card(7), card(8)], lanes=[{"group": "working"}] * 3)
        self.assertEqual(out["opening"], 2)
        self.assertEqual([t["source"] for t in out["tickets"] if t["flag"] == "P2"], ["deck", "deck", "harmonic-egg", "harmonic-egg"])
        self.assertEqual([line.split()[:2] for line in out["next_jobs"]], [["P2", "deck"], ["P2", "deck"]])

    def test_a_harmonic_egg_production_problem_is_still_first(self):
        out = build(issues=[issue(1, ["outage"], title="fixture outage")], cards=[card(7)], lanes=[{"group": "working"}] * 4)
        self.assertEqual([t["flag"] + " " + t["source"] for t in out["tickets"]][:2], ["P0 harmonic-egg", "P2 deck"])
        self.assertEqual(out["next_jobs"], ["P0 harmonic-egg #1 fixture outage"])

    def test_in_p1_a_deck_card_comes_ahead_of_a_harmonic_egg_job_even_when_the_other_is_due_sooner(self):
        r = rules()
        he = li._ticket("he", "harmonic-egg", "#5", "fixture", "", True, [], "2026-12-11", 30, r, NOW)
        deck = li._ticket("deck", "deck", "card 5", "fixture", "", True, [], "2026-12-14", 1, r, NOW)
        self.assertEqual((he["flag"], deck["flag"]), ("P1", "P1"))
        self.assertEqual([t["id"] for t in sorted([he, deck], key=li.sort_key)], ["deck", "he"])
        self.assertEqual([t["id"] for t in sorted([deck, he], key=li.sort_key)], ["deck", "he"])

    def test_the_first_rule_is_per_flag_and_p4_keeps_its_old_order(self):
        r = rules()
        self.assertEqual(r["source_first"], {"P1": ["deck"], "P2": ["deck"]})
        r["source_first"] = {}
        out = build(issues=[issue(2, age=40)], cards=[card(7)], rule=r)
        self.assertEqual([t["source"] for t in out["tickets"]], ["harmonic-egg", "deck"])   # without the rule, the older job comes first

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

    def test_a_tile_that_counts_more_than_the_in_list_says_how_many_it_left_out_and_why(self):
        out = self.intake(issues=[issue(1), issue(2, title="session-prime: roadmap")],
                          cards=[card(1), card(2, lanes=["a-lane"]), card(3, stack="Completed")])
        by = {s["key"]: s for s in out["sources"]}
        self.assertEqual((by["harmonic-egg"]["count"], by["harmonic-egg"]["in_list"]), (2, 1))
        self.assertIn("session-prime", by["harmonic-egg"]["left_out_why"])
        self.assertEqual((by["deck"]["count"], by["deck"]["in_list"]), (3, 1))
        self.assertEqual(by["deck"]["left_out_why"], "1 a lane is already working, 1 already in Completed")
        counts = {s["key"]: s["n"] for s in out["movement"]["by_source"]}
        self.assertEqual((counts["harmonic-egg"], counts["deck"]), (by["harmonic-egg"]["in_list"], by["deck"]["in_list"]), "the In breakdown is the listed count")

    def test_the_deck_tile_week_is_the_activity_feed_count_the_finished_line_shows(self):
        feed = {"v": [{"at": NOW - 3600, "id": n, "board": 2, "title": "made-up card"} for n in range(8)]}
        out = li.build_intake(NOW, rules(), {"harmonic-egg": ([], NOW - 60), "claude-commandz": ([], NOW - 60)}, [card(1)], [], [], hist={}, today={}, flows={},
                              out_in={"deck": feed})
        deck = next(s for s in out["sources"] if s["key"] == "deck")
        week = {p["key"]: p["n"] for p in out["movement"]["closed"]["week"]["parts"]}
        self.assertEqual((deck["closed_week"], week["deck"]), (8, 8), "no 'week: no reading' beside an 8-card week")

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


# Jonathan, 12 Dec 2026: "the lane board shows me 78 lanes done ... I should see the incoming 223 going down and the output stacking up finished jobs?"
# The Out side: finished jobs (issues closed, pull requests merged, Deck cards completed, client mail sent, dated items done), today and over 7 days,
# each listed newest first with its link, and the week's issues opened against closed.
def at(hours_ago):
    return NOW - hours_ago * 3600


def found(n, hours_ago, repo="TortoiseWolfe/made-up", title="made-up finished job"):
    return {"ref": "%s#%d" % (repo, n), "title": title, "url": "https://example.test/%s/%d" % (repo, n), "at": at(hours_ago)}


def gh_part(items=None, total=None, as_of=NOW):
    return {"v": items if items is not None else total, "as_of": as_of}


class FakeGh:
    """gh api search/issues answered by the words in its query; mail answered from messages-list lines."""
    def __init__(self, closed=(), merged=(), opened=7, code=0, mail_lines=()):
        self.closed, self.merged, self.opened, self.code, self.mail_lines = list(closed), list(merged), opened, code, list(mail_lines)
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if "messages-list" in cmd:
            return SimpleNamespace(returncode=self.code, stdout="\n".join(self.mail_lines))
        q = next((c for c in cmd if c.startswith("q=")), None)
        if q is None:
            return SimpleNamespace(returncode=0, stdout="[]")
        if self.code:
            return SimpleNamespace(returncode=self.code, stdout="")
        if "--paginate" not in cmd:
            return SimpleNamespace(returncode=0, stdout=str(self.opened))
        items = self.merged if "is:pr" in q else self.closed
        lines = [json.dumps({"number": i["number"], "title": i["title"], "url": "https://example.test/%d" % i["number"],
                             "repo": "TortoiseWolfe/made-up", "at": datetime.fromtimestamp(i["at"], li.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}) for i in items]
        return SimpleNamespace(returncode=0, stdout="\n".join(lines))


def raw(n, hours_ago, title="made-up title"):
    return {"number": n, "title": title, "at": at(hours_ago)}


class OutSide(unittest.TestCase):
    def out(self, gh=None, mail=None, cards=(), rows=(), hist=None, now=NOW):
        r = rules()
        lists = {"harmonic-egg": ([], now - 60), "claude-commandz": ([], now - 60)}
        return li.build_intake(now, r, lists, list(cards), list(rows), [], hist=hist, out_in={"gh": gh, "mail": mail},
                               deck="https://deck.test/board/{board}/card/{id}")["out"]

    def kinds(self, out):
        return {k["key"]: k for k in out["kinds"]}

    def test_the_five_kinds_come_in_the_order_issues_prs_cards_mail_dated(self):
        out = self.out()
        self.assertEqual([k["key"] for k in out["kinds"]], ["issues", "prs", "cards", "drafts", "dated"])
        self.assertEqual([k["label"] for k in out["kinds"]],
                         ["Issues closed", "Pull requests merged", "Deck cards completed", "Client mail sent", "Dated items done"])

    def test_github_kinds_count_today_and_the_week_and_list_newest_first_with_links(self):
        gh = {"issues_closed": gh_part([found(1, 30), found(2, 2), found(3, 100), found(4, 5)]),
              "prs_merged": gh_part([found(10, 1), found(11, 60)]), "issues_opened": gh_part(total=9)}
        k = self.kinds(self.out(gh=gh))
        self.assertEqual((k["issues"]["today"], k["issues"]["week"]), (2, 4), "midnight is 12:00 AM Eastern; NOW is noon, so 2 h and 5 h ago are today")
        self.assertEqual([i["ref"].split("#")[1] for i in k["issues"]["items"]], ["2", "4", "1", "3"], "newest first")
        self.assertEqual([i["today"] for i in k["issues"]["items"]], [True, True, False, False])
        self.assertTrue(all(i["url"].startswith("https://") for i in k["issues"]["items"]))
        self.assertEqual((k["prs"]["today"], k["prs"]["week"]), (1, 2))

    def test_an_item_older_than_seven_days_is_dropped_from_a_cached_list(self):
        gh = {"issues_closed": gh_part([found(1, 24 * 6), found(2, 24 * 8)]), "prs_merged": gh_part([]), "issues_opened": gh_part(total=0)}
        k = self.kinds(self.out(gh=gh))
        self.assertEqual(k["issues"]["week"], 1)

    def test_a_long_list_keeps_the_newest_and_the_count_holds_them_all(self):
        n = li.OUT_LIST_CAP + 12
        gh = {"issues_closed": gh_part([found(i, i) for i in range(1, n + 1)]), "prs_merged": gh_part([]), "issues_opened": gh_part(total=0)}
        k = self.kinds(self.out(gh=gh))["issues"]
        self.assertEqual((k["week"], len(k["items"]), k["more"]), (n, li.OUT_LIST_CAP, 12))
        self.assertEqual(k["items"][0]["ref"].split("#")[1], "1")

    def test_opened_against_closed_for_the_same_seven_days_with_the_net(self):
        gh = {"issues_closed": gh_part([found(i, i) for i in range(1, 56)]), "prs_merged": gh_part([found(i, 1) for i in range(1, 159)]),
              "issues_opened": gh_part(total=148)}
        out = self.out(gh=gh)
        self.assertEqual(out["pile"], {"days": 7, "opened": 148, "closed": 55, "merged": 158, "net": 93})
        shrinking = self.out(gh={"issues_closed": gh_part([found(1, 1), found(2, 1)]), "prs_merged": gh_part([]), "issues_opened": gh_part(total=1)})
        self.assertEqual(shrinking["pile"]["net"], -1)

    def test_a_kind_with_no_reading_says_none_never_zero_and_the_totals_are_partial(self):
        out = self.out(gh={"issues_closed": gh_part([found(1, 2)])})
        k = self.kinds(out)
        self.assertEqual((k["issues"]["week"], k["prs"]["week"], k["prs"]["today"]), (1, None, None))
        self.assertIsNone(out["pile"]["opened"])
        self.assertIsNone(out["pile"]["net"])
        self.assertTrue(out["partial"])
        self.assertEqual((out["today_total"], out["week_total"]), (1, 1), "only what was read is added up")

    def test_the_totals_add_every_kind_that_was_read(self):
        hist = {}
        self.out(now=NOW - 5 * 3600, cards=[card(1), card(2)], rows=[row("d1"), row("d2")], hist=hist)
        gh = {"issues_closed": gh_part([found(1, 2), found(2, 40)]), "prs_merged": gh_part([found(5, 3)]), "issues_opened": gh_part(total=4)}
        mail = {"v": [{"ref": "mail", "title": "made-up reply", "url": "https://example.test/m", "at": at(1)}], "as_of": NOW}
        out = self.out(gh=gh, mail=mail, cards=[card(1), card(2, stack="Completed")], rows=[row("d1", "done"), row("d2")], hist=hist)
        k = self.kinds(out)
        self.assertEqual([(key, k[key]["today"], k[key]["week"]) for key in ("issues", "prs", "cards", "drafts", "dated")],
                         [("issues", 1, 2), ("prs", 1, 1), ("cards", 1, 1), ("drafts", 1, 1), ("dated", 1, 1)])
        self.assertEqual((out["today_total"], out["week_total"]), (5, 6))
        self.assertTrue(out["partial"], "the Deck and dated weeks are still learning on a board 5 hours old")

    def test_a_completed_deck_card_is_listed_with_its_title_and_a_link_and_a_vanished_one_says_so(self):
        hist = {}
        self.out(now=NOW - 5 * 3600, cards=[card(1), card(2), card(3)], hist=hist)
        out = self.out(cards=[card(1), card(2, stack="Completed")], hist=hist)
        items = {i["ref"]: i for i in self.kinds(out)["cards"]["items"]}
        self.assertEqual(set(items), {"card 2", "card 3"})
        self.assertEqual(items["card 2"]["title"], "made-up card 2")
        self.assertTrue(items["card 2"]["url"].startswith("https://"))
        self.assertEqual((items["card 3"]["title"], items["card 3"]["url"]), ("left the board", ""))

    def test_a_dated_row_set_done_is_listed_by_name(self):
        hist = {}
        self.out(now=NOW - 5 * 3600, rows=[row("d1"), row("d2")], hist=hist)
        out = self.out(rows=[row("d1", "done"), row("d2")], hist=hist)
        d = self.kinds(out)["dated"]
        self.assertEqual([(i["ref"], i["title"]) for i in d["items"]], [("d1", "made-up dated work d1")])

    def test_a_young_board_marks_the_card_and_dated_weeks_as_learning_not_exact(self):
        hist = {}
        self.out(now=NOW - 5 * 3600, cards=[card(1)], rows=[row("d1")], hist=hist)
        out = self.out(cards=[card(1, stack="Completed")], rows=[row("d1", "done")], hist=hist)
        k = self.kinds(out)
        self.assertFalse(k["cards"]["exact"])
        self.assertFalse(k["dated"]["exact"])
        self.assertTrue(out["partial"])

    def test_the_shipped_rule_file_names_the_github_owner_and_turns_mail_on(self):
        self.assertEqual(rules()["out"], {"github_owner": "TortoiseWolfe", "mail": True})


class OutReads(unittest.TestCase):
    def test_github_asks_for_issues_closed_prs_merged_and_issues_opened_since_seven_days_ago_for_the_owner(self):
        run = FakeGh(closed=[raw(1, 2), raw(2, 30)], merged=[raw(9, 1)], opened=148)
        parts = li.github_out("TortoiseWolfe", NOW, {}, runner=run)
        qs = [next(c for c in cmd if c.startswith("q=")) for cmd in run.calls]
        since = li._iso(NOW - 7 * DAY)
        self.assertEqual(qs, ["q=user:TortoiseWolfe is:issue closed:>=" + since, "q=user:TortoiseWolfe is:pr is:merged merged:>=" + since,
                              "q=user:TortoiseWolfe is:issue created:>=" + since])
        self.assertEqual((len(parts["issues_closed"]["v"]), len(parts["prs_merged"]["v"]), parts["issues_opened"]["v"]), (2, 1, 148))
        self.assertEqual(parts["issues_closed"]["v"][0]["ref"], "TortoiseWolfe/made-up#1")
        self.assertEqual(parts["issues_closed"]["v"][0]["url"], "https://example.test/1")

    def test_github_is_asked_once_an_hour_and_a_failed_part_keeps_its_last_good_value(self):
        cache, run = {}, FakeGh(closed=[raw(1, 2)], merged=[], opened=3)
        li.github_out("o", NOW, cache, runner=run)
        n = len(run.calls)
        li.github_out("o", NOW + 600, cache, runner=run)
        self.assertEqual(len(run.calls), n, "inside the hour nothing is asked")
        broken = FakeGh(code=1)
        parts = li.github_out("o", NOW + 7200, cache, runner=broken)
        self.assertEqual(len(parts["issues_closed"]["v"]), 1, "the last good list stays")
        self.assertEqual(parts["issues_closed"]["as_of"], NOW, "and keeps its old time")
        self.assertEqual(li.github_out("fresh", NOW, {}, runner=FakeGh(code=1)), {}, "a part never read is missing, not zero")

    def senders(self, tmp, text):
        p = Path(tmp) / "senders.tsv"
        p.write_text(text, encoding="utf-8")
        return p

    def test_only_mail_kind_addresses_are_client_senders(self):
        with TemporaryDirectory() as tmp:
            p = self.senders(tmp, "client\trepo_dir\tkind\tgmail_from\nA\t~/a\tmail\tOne@Example.test\nA\t~/a\talerts\tbot@example.test\nB\t~/b\tmail\ttwo@example.test\n")
            self.assertEqual(li.read_senders(p), ["one@example.test", "two@example.test"])
            self.assertIsNone(li.read_senders(Path(tmp) / "none.tsv"))
            self.assertIsNone(li.read_senders(self.senders(tmp, "a\tb\n1\t2\n")))

    def test_sent_mail_lines_become_dated_items_with_a_thread_link_even_when_the_subject_holds_a_bar(self):
        lines = ["MSG m1 | me@example.test | Me <me@example.test> | Re: made-up | subject | Thu, 10 Dec 2026 11:00:00 -0500 | SENT | t111",
                 "not a message line"]
        run = FakeGh(mail_lines=lines)
        got = li.run_sent_mail(["one@example.test"], NOW - 7 * DAY, runner=run)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "Re: made-up | subject")
        self.assertEqual(got[0]["url"], "https://mail.google.com/mail/u/0/#all/t111")
        self.assertEqual(got[0]["at"], datetime(2026, 12, 10, 11, 0, tzinfo=ET).timestamp())
        query = next(c for c in run.calls[0] if c.startswith("in:sent"))
        self.assertIn("to:one@example.test", query)
        self.assertEqual(li.run_sent_mail(["x@example.test"], NOW, runner=FakeGh(code=1)), None)
        self.assertEqual(li.run_sent_mail([], NOW, runner=FakeGh()), [], "no client addresses means nothing to count, not a failure")

    def test_mail_is_read_every_ten_minutes_and_a_failed_read_keeps_the_last_list(self):
        line = "MSG m1 | me@example.test | Me | made-up | Thu, 10 Dec 2026 11:00:00 -0500 | SENT | t1"
        with TemporaryDirectory() as tmp:
            p = self.senders(tmp, "client\trepo_dir\tkind\tgmail_from\nA\t~/a\tmail\tone@example.test\n")
            cache, run = {}, FakeGh(mail_lines=[line])
            self.assertEqual(len(li.mail_for(p, NOW, cache, runner=run)["v"]), 1)
            li.mail_for(p, NOW + 300, cache, runner=run)
            self.assertEqual(len(run.calls), 1)
            li.mail_for(p, NOW + 900, cache, runner=run)
            self.assertEqual(len(run.calls), 2)
            kept = li.mail_for(p, NOW + 5000, cache, runner=FakeGh(code=1))
            self.assertEqual((len(kept["v"]), kept["as_of"]), (1, NOW + 900))
            self.assertIsNone(li.mail_for(p, NOW, {}, runner=FakeGh(code=1)))
            self.assertIsNone(li.mail_for(Path(tmp) / "none.tsv", NOW, {}, runner=run), "no senders file, no reading")
            self.assertIsNone(li.mail_for(None, NOW, {}, runner=run))

    def test_collect_intake_reads_the_out_side_through_the_same_fake_gh_and_mail_reader(self):
        line = "MSG m1 | me@example.test | Me | made-up reply | Thu, 10 Dec 2026 11:00:00 -0500 | SENT | t1"
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "senders.tsv"
            p.write_text("client\trepo_dir\tkind\tgmail_from\nA\t~/a\tmail\tone@example.test\n", encoding="utf-8")
            run = FakeGh(closed=[raw(1, 2), raw(2, 3)], merged=[raw(7, 1)], opened=11, mail_lines=[line])
            out = li.collect_intake(NOW, {}, False, [], [], [], deadlines_path=HERE / "no-deadlines.tsv", runner=run, senders_path=p)["out"]
        k = {x["key"]: x for x in out["kinds"]}
        self.assertEqual((k["issues"]["week"], k["prs"]["week"], k["drafts"]["week"]), (2, 1, 1))
        self.assertEqual(out["pile"], {"days": 7, "opened": 11, "closed": 2, "merged": 1, "net": 9})

    def test_collect_intake_notes_a_failed_github_read_and_never_shows_a_zero(self):
        problems = []
        out = li.collect_intake(NOW, {}, False, [], [], problems, deadlines_path=HERE / "no-deadlines.tsv", runner=FakeGh(code=1))["out"]
        k = {x["key"]: x for x in out["kinds"]}
        self.assertIsNone(k["issues"]["week"])
        self.assertTrue(any("Out read failed" in p for p in problems))

def act(aid, hours_ago, tmpl, card=None, board=2, stack="Done", before="In progress", title="made-up deck card"):
    par = {"card": {"id": card, "name": title, "link": "https://deck.test/apps/deck/#/board/%d/card/%d" % (board, card)}, "board": {"id": board, "name": "b"},
           "stack": {"name": stack}, "stackBefore": {"name": before}}
    return {"activity_id": aid, "datetime": datetime.fromtimestamp(at(hours_ago), li.UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00"), "subject_rich": [tmpl, par]}


MOVED = "{user} has moved the card {card} from list {stackBefore} to {stack}"


class FakeFeed:
    """Nextcloud's Activity feed for Deck, newest first, 200 an page, answered by the since= the caller sends."""
    def __init__(self, rows, status=200):
        self.rows, self.status, self.calls = sorted(rows, key=lambda r: -r["activity_id"]), status, []

    def __call__(self, path):
        self.calls.append(path)
        if self.status != 200:
            return self.status, None
        m = re.search(r"since=(\d+)", path)
        page = [r for r in self.rows if not m or r["activity_id"] < int(m.group(1))][:200]
        return 200, {"ocs": {"data": page}}


class DeckActivity(unittest.TestCase):
    def test_a_card_moved_into_a_done_stack_or_marked_done_counts_with_its_title_even_when_not_assigned_to_anyone_we_track(self):
        feed = FakeFeed([act(1, 2, MOVED, 10), act(2, 30, MOVED, 11, stack="Completed"), act(3, 50, "{user} has marked card {card} as done in list {stack} on board {board}", 12, stack="Backlog"),
                         act(4, 60, MOVED, 13, stack="In progress", before="Backlog"), act(5, 24 * 9, MOVED, 14)])
        got = li.run_deck_closed(NOW - 7 * DAY, feed)
        self.assertEqual([(g["id"], g["board"]) for g in got], [(10, 2), (11, 2), (12, 2)], "newest first; a plain move and a card outside the week are not closed")
        self.assertEqual(got[0]["title"], "made-up deck card")

    def test_a_card_reopened_after_closing_is_not_counted_and_one_closed_again_counts_once(self):
        feed = FakeFeed([act(1, 20, MOVED, 10), act(2, 10, MOVED, 10, stack="In progress", before="Done"),
                         act(3, 20, MOVED, 11), act(4, 15, "{user} has marked the card {card} as undone in list {stack} on board {board}", 11, stack="Done"),
                         act(5, 12, MOVED, 11), act(6, 40, MOVED, 12), act(7, 5, MOVED, 12, stack="Finished", before="Backlog")])
        self.assertEqual(sorted(g["id"] for g in li.run_deck_closed(NOW - 7 * DAY, feed)), [11, 12])

    def test_a_board_we_do_not_follow_is_left_out_and_a_long_feed_is_paged(self):
        rows = [act(i, 1 + i / 1000, "{user} has commented on card {card}", 90) for i in range(1, 450)] + [act(1000, 3, MOVED, 20, board=2), act(1001, 3, MOVED, 21, board=99)]
        feed = FakeFeed(rows)
        got = li.run_deck_closed(NOW - 7 * DAY, feed)
        self.assertEqual([g["id"] for g in got], [20])
        self.assertGreater(len(feed.calls), 1, "more than 200 entries means more than one page")
        self.assertIn("since=", feed.calls[1])

    def test_an_unreadable_feed_is_no_reading(self):
        self.assertIsNone(li.run_deck_closed(NOW - 7 * DAY, FakeFeed([], status=401)))
        self.assertIsNone(li.run_deck_closed(NOW - 7 * DAY, lambda path: (_ for _ in ()).throw(OSError("down"))))

    def test_deck_is_read_once_an_hour_and_a_failed_read_keeps_the_last_good_list(self):
        cache, feed = {}, FakeFeed([act(1, 2, MOVED, 10)])
        self.assertEqual(len(li.deck_closed_for(NOW, cache, fetch=feed)["v"]), 1)
        n = len(feed.calls)
        li.deck_closed_for(NOW + 600, cache, fetch=feed)
        self.assertEqual(len(feed.calls), n)
        kept = li.deck_closed_for(NOW + 7200, cache, fetch=FakeFeed([], status=500))
        self.assertEqual((len(kept["v"]), kept["as_of"]), (1, NOW))
        self.assertIsNone(li.deck_closed_for(NOW, {}, fetch=FakeFeed([], status=500)))

    def test_out_and_the_in_total_both_count_the_cards_the_feed_shows_not_the_snapshot_zero(self):
        feed = FakeFeed([act(i, 3 + i, MOVED, 100 + i) for i in range(13)])
        out = li.collect_intake(NOW, {}, False, [card(1)], [], [], deadlines_path=HERE / "no-deadlines.tsv", runner=FakeGh(), deck_fetch=feed)
        kinds = {k["key"]: k for k in out["out"]["kinds"]}
        self.assertEqual((kinds["cards"]["week"], kinds["cards"]["today"]), (13, 10), "midnight is 12 hours back at noon: 3 to 12 hours ago is today")
        self.assertTrue(kinds["cards"]["exact"])
        parts = {p["key"]: p for p in out["movement"]["closed"]["week"]["parts"]}
        self.assertEqual(parts["deck"]["n"], 13)
        self.assertTrue(parts["deck"]["exact"])

    def test_when_the_feed_cannot_be_read_cards_say_no_reading_and_the_problem_is_listed(self):
        problems = []
        out = li.collect_intake(NOW, {}, False, [], [], problems, deadlines_path=HERE / "no-deadlines.tsv", runner=FakeGh(), deck_fetch=FakeFeed([], status=500))["out"]
        self.assertIsNone({k["key"]: k for k in out["kinds"]}["cards"]["week"])
        self.assertTrue(any("Deck Activity feed" in p for p in problems))


# Issue 278: dated rows that a lane already owns, or that wait for a production window, counted as ready and took every free lane slot, so the
# ready tickets behind them never reached a lane.
class HeldRows(unittest.TestCase):
    def held_rows(self):
        owned = [dict(row("owned-%d" % i, days=2), owner="fixture-lane-%d (NX-01)" % i) for i in range(2)]
        windowed = [dict(row("window-%d" % i, days=3), owner="", next_step="Change it in the Sunday afternoon window, then close") for i in range(2)]
        return owned + windowed

    def build_with(self, rows, issues):
        lists = {"harmonic-egg": (issues, NOW - 60), "claude-commandz": ([], NOW - 60)}
        return li.build_intake(NOW, rules(), lists, [], rows, [{"group": "working"}])

    def test_start_list_skips_four_held_p1_rows_and_returns_the_p2_tickets(self):
        out = self.build_with(self.held_rows(), [issue(n, title="fixture ready job %d" % n) for n in range(1, 8)])
        self.assertEqual(sum(1 for t in out["tickets"] if t["flag"] == "P1"), 4)
        self.assertEqual(len(out["next_jobs"]), 4)
        self.assertTrue(all(j.startswith("P2 harmonic-egg #") for j in out["next_jobs"]), out["next_jobs"])

    def test_a_held_row_is_not_ready_and_says_why(self):
        out = self.build_with(self.held_rows(), [])
        by = {t["item_id"]: t for t in out["tickets"]}
        self.assertFalse(by["owned-0"]["ready"])
        self.assertTrue(by["owned-0"]["held"])
        self.assertIn("fixture-lane-0", by["owned-0"]["held_why"])
        self.assertFalse(by["window-0"]["ready"])
        self.assertIn("Sunday afternoon window", by["window-0"]["held_why"])
        self.assertEqual(out["counts"]["P1"]["ready"], 0)

    def test_held_rows_are_counted_as_held_not_as_waiting_on_a_person(self):
        # 18 Dec 2026: P1 read "0 ready, 13 waiting on a person" with every row owned by a lane; the page needs the held count to tell them apart
        out = self.build_with(self.held_rows() + [dict(row("person-1", days=2), owner="hub", next_step="Say yes")], [])
        p1 = out["counts"]["P1"]
        self.assertEqual((p1["all"], p1["ready"], p1["held"]), (5, 1, 4))

    def test_a_row_with_no_owner_and_no_window_still_starts(self):
        out = self.build_with([dict(row("free-1", days=2), owner="", next_step="Write it up")], [])
        t = out["tickets"][0]
        self.assertTrue(t["ready"])
        self.assertNotIn("held", t)
        self.assertEqual(len(out["next_jobs"]), 1)

    def test_the_hub_as_owner_does_not_hold_a_row(self):
        out = self.build_with([dict(row("mine-1", days=2), owner="hub", next_step="Decide")], [])
        self.assertTrue(out["tickets"][0]["ready"])

    # Issue 410, case 1 (21 Dec 2026): a row whose owner is Jonathan or Hatch was offered as a P1 filler job though no lane can do it.
    def test_a_row_owned_by_jonathan_or_hatch_is_held_by_that_person_and_not_listed_as_a_job(self):
        for owner in ("Jonathan", "jonathan", "Hatch", " HATCH "):
            out = self.build_with([dict(row("mine-1", days=2), owner=owner, next_step="Talk to the client")], [])
            t = out["tickets"][0]
            self.assertFalse(t["ready"], owner)
            self.assertTrue(t["held"], owner)
            self.assertIn(owner.strip().capitalize(), t["held_why"])
            self.assertEqual(out["next_jobs"], [], owner)
            self.assertEqual(out["counts"]["P1"]["ready"], 0, owner)
            self.assertEqual(out["counts"]["P1"]["held"], 1, owner)

    # 27 Dec 2026: 28 of 32 urgent rows were held by lanes that had finished days before, and the slots stood empty all night.
    def owned(self, line1=None, lane=None, minutes=600, owner="fixture-lane", step="Write it up"):
        """The one ticket for a row owned by fixture-lane. line1: its report's first line, minutes old (None: no lane folder at all)."""
        with TemporaryDirectory() as d:
            if line1 is not None:
                report = Path(d) / "2026-12-01-fixture-lane" / "report.md"
                report.parent.mkdir()
                report.write_text(line1 + "\n", encoding="utf-8")
                os.utime(report, (NOW - minutes * 60, NOW - minutes * 60))
            lanes = [dict({"name": "fixture-lane", "group": "idle", "state": "idle", "window": True, "live": False}, **lane)] if lane is not None else []
            [t] = li.deadline_tickets({"key": "deadlines"}, [dict(row("r", days=2), owner=owner, next_step=step)], NOW, rules(), lanes=lanes, lanes_dir=d)
            return t

    def test_a_row_whose_lane_finished_or_died_is_free_and_names_that_lane(self):
        for line1, lane in (("QUEUE EMPTY | items 3", {}), ("DONE", {}), ("WORKING 9:00 AM", {"group": "failed", "state": "stopped", "window": False}),
                            ("QUEUE EMPTY", None), ("WORKING 9:00 AM", None), ("PARKED until 27 Dec", None)):
            t = self.owned(line1, lane)
            self.assertTrue(t["ready"], (line1, lane))
            self.assertNotIn("held", t)
            self.assertEqual(t["last_lane"], "2026-12-01-fixture-lane")
        self.assertTrue(self.owned("DONE", {}, owner="fixture-lane (NX-01)")["ready"])

    def test_a_row_whose_lane_is_at_it_or_waits_on_somebody_stays_held(self):
        for line1, lane, minutes in (("WORKING", {"group": "working", "state": "working"}, 600), ("BLOCKED: old", {"group": "failed", "state": "working"}, 600),
                                     ("WORKING", {"live": True}, 600), ("QUEUE EMPTY", {"state": "dialog", "group": "waiting"}, 600),
                                     ("BLOCKED: a key", {"group": "failed"}, 600), ("STEP-FOR-JONATHAN", None, 600), ("PARKED until 30 Dec", {}, 600),
                                     ("QUEUE EMPTY", {}, 10)):
            t = self.owned(line1, lane, minutes)
            self.assertTrue(t.get("held"), (line1, lane, minutes))
            self.assertFalse(t["ready"])

    def test_an_owner_with_no_lane_folder_is_a_person_and_keeps_the_row(self):
        for owner in ("Pat", "NX-01 hub", "hub-nx01", "fixture-lane"):
            self.assertTrue(self.owned(None, None, owner=owner).get("held"), owner)

    def test_a_row_freed_from_its_lane_still_waits_for_its_production_window(self):
        t = self.owned("QUEUE EMPTY", {}, step="Change it in the Sunday afternoon window, then close")
        self.assertFalse(t["ready"])
        self.assertIn("Sunday afternoon window", t["held_why"])

    def test_a_busy_lane_with_an_old_blocked_line_takes_a_slot(self):
        busy = {"name": "a", "group": "failed", "state": "working", "window": True}
        out = build(issues=[issue(1)], lanes=[busy, {"name": "b", "group": "failed", "state": "idle", "window": True}])
        self.assertEqual((out["working"], out["opening"]), (1, 4))

    def test_start_list_prints_nothing_when_the_only_dated_row_is_owned_by_jonathan(self):
        out = self.build_with([dict(row("mine-1", days=2), owner="Jonathan", next_step="Call them")], [])
        self.assertEqual(out["next_jobs"], [])


# Dated holds on issues: an issue is not ready when (a) an open deadline row references it,
# or (b) it carries a "latent"/"banked" label or a "not before <date>" line.
class DatedHolds(unittest.TestCase):
    def build_with(self, issues, deadline_rows=None):
        lists = {"harmonic-egg": (issues, NOW - 60), "claude-commandz": ([], NOW - 60)}
        return li.build_intake(NOW, rules(), lists, [], deadline_rows or [], [{"group": "working"}])

    def deadline_row(self, rid, next_step, days=2):
        due = (datetime.fromtimestamp(NOW + days * DAY, ET)).strftime("%Y-%m-%dT%H:%M:%S%z")
        due = due[:-2] + ":" + due[-2:]
        return {"id": rid, "due": due, "name": "dated work " + rid, "kind": "client", "owner": "hub",
                "next_step": next_step, "source": "", "state": "open", "check_by": "", "_bad": "", "_due": datetime.fromtimestamp(NOW + days * DAY, ET)}

    def test_issue_referenced_by_open_deadline_row_is_held(self):
        rows = [self.deadline_row("dl-1", "Work on TortoiseWolfe/harmonic-egg#42 and then close")]
        issues = [issue(42, title="referenced issue"), issue(43, title="free issue")]
        out = self.build_with(issues, rows)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#42"]["ready"])
        self.assertTrue(by["#42"]["held"])
        self.assertIn("referenced by an open dated work row", by["#42"]["held_why"])
        self.assertTrue(by["#43"]["ready"])
        self.assertNotIn("held", by["#43"])

    def test_issue_with_latent_label_is_held(self):
        issues = [issue(10, ["latent"], title="latent issue"), issue(11, title="normal issue")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#10"]["ready"])
        self.assertTrue(by["#10"]["held"])
        self.assertIn("label latent", by["#10"]["held_why"])
        self.assertTrue(by["#11"]["ready"])

    def test_issue_with_banked_label_is_held(self):
        issues = [issue(20, ["banked"], title="banked issue"), issue(21, title="normal issue")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#20"]["ready"])
        self.assertTrue(by["#20"]["held"])
        self.assertIn("label banked", by["#20"]["held_why"])
        self.assertTrue(by["#21"]["ready"])

    def test_issue_with_not_before_in_title_is_held_until_date(self):
        future = (datetime.fromtimestamp(NOW, ET) + timedelta(days=5)).date().isoformat()
        issues = [issue(30, title=f"not before {future}"), issue(31, title="normal issue")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#30"]["ready"])
        self.assertTrue(by["#30"]["held"])
        self.assertIn(f"not before {future}", by["#30"]["held_why"])
        self.assertTrue(by["#31"]["ready"])

    def test_issue_with_not_before_in_body_is_held(self):
        future = (datetime.fromtimestamp(NOW, ET) + timedelta(days=3)).date().isoformat()
        issues = [issue(40, title="has body hold", body=f"must not merge before {future}"), issue(41, title="normal")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#40"]["ready"])
        self.assertTrue(by["#40"]["held"])
        self.assertIn(f"not before {future}", by["#40"]["held_why"])
        self.assertTrue(by["#41"]["ready"])

    def test_not_before_date_in_past_lifts_hold(self):
        past = (datetime.fromtimestamp(NOW, ET) - timedelta(days=2)).date().isoformat()
        issues = [issue(50, title=f"not before {past}"), issue(51, title="normal")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertTrue(by["#50"]["ready"])
        self.assertNotIn("held", by["#50"])
        self.assertTrue(by["#51"]["ready"])

    def test_not_before_today_is_held(self):
        today = datetime.fromtimestamp(NOW, ET).date().isoformat()
        issues = [issue(60, title=f"not before {today}"), issue(61, title="normal")]
        out = self.build_with(issues)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#60"]["ready"])
        self.assertTrue(by["#60"]["held"])
        self.assertTrue(by["#61"]["ready"])

    def test_deadline_row_with_full_owner_repo_matches(self):
        rows = [self.deadline_row("dl-2", "Check TortoiseWolfe/harmonic-egg#100 status")]
        issues = [issue(100, title="full ref")]
        out = self.build_with(issues, rows)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#100"]["ready"])
        self.assertIn("referenced by an open dated work row", by["#100"]["held_why"])

    def test_deadline_row_with_short_repo_matches(self):
        rows = [self.deadline_row("dl-3", "See harmonic-egg#200 for details")]
        issues = [issue(200, title="short ref")]
        out = self.build_with(issues, rows)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertFalse(by["#200"]["ready"])
        self.assertIn("referenced by an open dated work row", by["#200"]["held_why"])

    def test_done_deadline_row_does_not_hold(self):
        rows = [dict(self.deadline_row("dl-4", "Work on harmonic-egg#300"), state="done")]
        issues = [issue(300, title="done row")]
        out = self.build_with(issues, rows)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertTrue(by["#300"]["ready"])

    def test_bad_deadline_row_does_not_hold(self):
        rows = [dict(self.deadline_row("dl-5", "Work on harmonic-egg#400"), _bad="bad row")]
        issues = [issue(400, title="bad row")]
        out = self.build_with(issues, rows)
        by = {t["ref"]: t for t in out["tickets"]}
        self.assertTrue(by["#400"]["ready"])

    def test_held_issue_shows_in_tip(self):
        future = (datetime.fromtimestamp(NOW, ET) + timedelta(days=2)).date().isoformat()
        issues = [issue(70, title=f"not before {future}")]
        out = self.build_with(issues)
        t = out["tickets"][0]
        self.assertIn("Held: not before", t["tip"])



def pr(n, title="made-up change", body="", branch="made-up-branch", fork=False):
    return {"number": n, "title": title, "body": body, "headRefName": branch, "isCrossRepository": fork}


class AlreadyHandled(unittest.TestCase):
    """Issue 539 (also 418 first half): start-list and the filler wake must not offer an issue that an open pull request, a running lane or a
    waiting label already holds. gh is a fake; a failed gh read means "unknown" and lists the job as before."""

    def setUp(self):
        patch = mock.patch.dict(os.environ, {"AFA_MACHINE": "NX-01"})
        patch.start()
        self.addCleanup(patch.stop)

    def block(self, issues, prs=None, lanes=None, jonathan=None, working=0):
        lists = {"harmonic-egg": ([], NOW - 60), "claude-commandz": (issues, NOW - 60)}
        lanes = (lanes if lanes is not None else []) + [{"group": "working"}] * working
        return li.build_intake(NOW, rules(), lists, [], [], lanes, open_prs={"claude-commandz": prs}, jonathan_list=jonathan)

    def listed(self, block):
        return sorted((j for j in li.start_list(block) if "claude-commandz" in j), key=lambda j: int(j.split()[2][1:]))

    def test_an_open_pull_request_that_links_the_issue_holds_it(self):
        issues = [issue(n) for n in (47, 48, 49, 50, 51, 60, 61)]
        prs = [pr(535, title="secret-guard corpus (issue 47)", body="Closes #48"),
               pr(537, body="Part of issue 49 and fixes #50, #51.\n"),
               pr(540, branch="cc-60-fix"),
               pr(541, title="made-up (#541)", body="see https://github.com/TortoiseWolfe/Claude_Commandz/issues/61")]
        block = self.block(issues, prs)
        self.assertEqual(self.listed(block), [])
        held = {t["ref"]: t for t in block["tickets"]}
        self.assertTrue(all(not t["ready"] for t in held.values()))
        self.assertEqual(held["#47"]["held_why"], "open pull request 535")
        self.assertEqual(held["#60"]["held_why"], "open pull request 540")

    def test_an_issue_no_pull_request_names_is_still_listed(self):
        prs = [pr(535, title="made-up (issue 47)", body="Follows #530; fixed in 2026", branch="lane/x-1218c")]
        block = self.block([issue(47), issue(48), issue(530), issue(1218)], prs)
        self.assertEqual([j.split()[2] for j in self.listed(block)], ["#48", "#530", "#1218"])

    def test_a_pull_request_from_a_fork_or_without_the_field_holds_nothing(self):
        prs = [pr(603, body="Closes #49", fork=True), {"number": 604, "title": "x", "body": "Closes #50", "headRefName": "b"}, pr(605, body="Closes #51")]
        block = self.block([issue(n) for n in range(49, 52)], prs)
        self.assertEqual([j.split()[2] for j in self.listed(block)], ["#49", "#50"])

    def test_one_pull_request_holds_at_most_twenty_issues(self):
        body = "Closes " + ", ".join("#%d" % n for n in range(100, 140))
        owners = li.pr_owners([pr(700, body=body)], "TortoiseWolfe/Claude_Commandz")
        self.assertEqual(sorted(owners), list(range(100, 120)))

    def test_a_pull_request_never_holds_an_issue_by_its_own_number(self):
        block = self.block([issue(540)], [pr(540, title="made-up (#540)")])
        self.assertIn("#540", " ".join(self.listed(block)))

    def test_a_failed_pull_request_read_lists_the_job_as_before(self):
        self.assertIn("#47", " ".join(self.listed(self.block([issue(47)], prs=None))))

    def test_a_lane_whose_report_line_names_the_issue_holds_it(self):
        lane = {"name": "cc-20-40@NCC-74656", "repo": "Claude_Commandz--cc-52", "group": "working",
                "report_line1": "WORKING | PRs 534-537 and 538 (issue 52) open; issues 47, 49 and 50 queued"}
        block = self.block([issue(n) for n in (20, 40, 47, 49, 50, 52, 53)], lanes=[lane])
        self.assertEqual([j.split()[2] for j in self.listed(block)], ["#20", "#40", "#53"])
        held = {t["ref"]: t for t in block["tickets"]}
        self.assertEqual(held["#47"]["lane"], "cc-20-40@NCC-74656")

    def test_a_lane_in_another_repo_or_a_stopped_lane_holds_nothing_here(self):
        other = {"name": "he-x", "repo": "harmonic-egg", "group": "working", "report_line1": "WORKING | issue 47 and #48"}
        link = {"name": "ws", "repo": "workspace", "group": "working", "report_line1": "WORKING | https://github.com/TortoiseWolfe/Claude_Commandz/issues/49"}
        idle = {"name": "cc", "repo": "Claude_Commandz", "group": "idle", "report_line1": "DONE | issue 50 merged"}
        block = self.block([issue(n) for n in (47, 48, 49, 50)], lanes=[other, link, idle])
        self.assertEqual([j.split()[2] for j in self.listed(block)], ["#47", "#48", "#50"])

    def test_a_waiting_label_or_jonathans_list_holds_the_issue(self):
        issues = [issue(2, ["question"]), issue(3, ["needs-decision"]), issue(4), issue(5)]
        block = self.block(issues, jonathan={("tortoisewolfe/claude_commandz", 4)})
        self.assertEqual([j.split()[2] for j in self.listed(block)], ["#5"])
        held = {t["ref"]: t for t in block["tickets"]}
        self.assertEqual(held["#4"]["waiting_on"], "Jonathan")

    def test_the_filler_wake_stays_quiet_when_every_candidate_is_handled(self):
        issues = [issue(47), issue(48), issue(2, ["question"])]
        lane = {"name": "cc", "repo": "Claude_Commandz--cc", "group": "working", "report_line1": "WORKING | issue 48"}
        block = self.block(issues, [pr(535, body="Closes #47")], lanes=[lane])
        with TemporaryDirectory() as folder:
            self.assertIsNone(li.start_wake(block, Path(folder) / "filler.json", NOW, built_at=NOW))
            more = self.block(issues + [issue(99)], [pr(535, body="Closes #47")], lanes=[lane])
            self.assertIn("1 ready job(s)", li.start_wake(more, Path(folder) / "filler.json", NOW, built_at=NOW))


class PullRequestRead(unittest.TestCase):
    """One gh pr list per repo per run; a failed read is unknown, never a crash."""

    def runner(self, code=0, out="[]", raises=None):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            if raises:
                raise raises
            return SimpleNamespace(returncode=code, stdout=out)
        run.calls = calls
        return run

    def test_one_call_reads_every_open_pull_request(self):
        run = self.runner(out=json.dumps([pr(5, body="Closes #1"), pr(6)]))
        got = li.run_pr_list("TortoiseWolfe/Claude_Commandz", run)
        self.assertEqual([p["number"] for p in got], [5, 6])
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(run.calls[0][:3], ["gh", "pr", "list"])
        self.assertIn("number,title,body,headRefName,isCrossRepository", run.calls[0])

    def test_a_failed_read_is_unknown(self):
        self.assertIsNone(li.run_pr_list("a/b", self.runner(code=1)))
        self.assertIsNone(li.run_pr_list("a/b", self.runner(out="not json")))
        self.assertIsNone(li.run_pr_list("a/b", self.runner(raises=OSError("no gh"))))

    def test_the_list_is_cached_and_a_failed_refresh_keeps_the_last_good_one(self):
        cache, good = {}, self.runner(out=json.dumps([pr(5)]))
        self.assertEqual(len(li.prs_for("a/b", NOW, cache, runner=good)), 1)
        li.prs_for("a/b", NOW + 60, cache, runner=good)
        self.assertEqual(len(good.calls), 1)                                  # inside the interval: no second call
        bad = self.runner(code=1)
        self.assertEqual(len(li.prs_for("a/b", NOW + 3000, cache, runner=bad)), 1)   # failed refresh: last good list
        self.assertIsNone(li.prs_for("a/b", NOW + 10 * 3600, {}, runner=bad))      # nothing known: None

    def test_collect_intake_survives_a_failing_gh(self):
        block = li.collect_intake(NOW, {}, False, [], [], [], rules=rules(), runner=self.runner(code=1))
        self.assertIsInstance(block, dict)


class JonathansList(unittest.TestCase):
    def test_open_lines_that_name_a_repo_issue_are_his(self):
        body = ("- [ ] **Decide** https://github.com/TortoiseWolfe/Claude_Commandz/issues/2 by Friday\n"
                "- [x] done https://github.com/TortoiseWolfe/Claude_Commandz/issues/3\n"
                "- [ ] other repo https://github.com/TortoiseWolfe/harmonic-egg/issues/4 and Claude_Commandz#5\n")
        got = li.jonathan_list_issues(body)
        self.assertEqual(got, {("tortoisewolfe/claude_commandz", 2), ("tortoisewolfe/harmonic-egg", 4), ("tortoisewolfe/claude_commandz", 5)})


class SkippedTurn(unittest.TestCase):
    """A turn gh_room skips must not let an old list expire into "unknown": held work would then read as free."""

    def setUp(self):
        def skipped(cmd, **kw):
            raise AssertionError("a skipped turn asked GitHub: %s" % cmd)
        skipped.skipped = True
        self.runner = skipped
        self.cache = {"intake_prs": {"o/r": {"prs": [{"number": 1}], "as_of": 0, "checked_at": 0}},
                      "intake_jlist": {"items": [["o/r", 7]], "as_of": 0, "checked_at": 0}}
        self.later = li.PR_KEEP * 4

    def test_pull_requests_stand_and_the_next_turn_still_asks(self):
        for full in (False, True):
            self.assertEqual(li.prs_for("o/r", self.later, self.cache, full=full, runner=self.runner), [{"number": 1}])
        self.assertEqual(self.cache["intake_prs"]["o/r"]["checked_at"], 0)

    def test_jonathans_list_stands_and_the_next_turn_still_asks(self):
        self.assertEqual(li.jonathan_list_for(self.later, self.cache, runner=self.runner), {("o/r", 7)})
        self.assertEqual(self.cache["intake_jlist"]["checked_at"], 0)

    def test_nothing_saved_stays_unknown(self):
        def refused(cmd, **kw):
            return subprocess.CompletedProcess(cmd, 75, stdout="", stderr="")
        refused.skipped = True
        self.assertIsNone(li.prs_for("o/r", self.later, {}, runner=refused))
        self.assertIsNone(li.jonathan_list_for(self.later, {}, runner=refused))


if __name__ == "__main__":
    unittest.main()

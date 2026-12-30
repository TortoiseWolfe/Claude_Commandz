"""Lanes waiting on a word from the hub (27 Dec 2026): blocked_lanes.py hub-rows, waits-due and the digest section.

The first case is the real line that sat unseen for a day on 26 December. Every other lane, pull request and date is made up and sits in a temp
folder; gh is a fake that answers from a file and writes down what it was asked.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import blocked_lanes as bl  # noqa: E402
import hub_digest as hd  # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 27, 13, 0, tzinfo=ET)
SCRIPT = HERE.parent / "blocked_lanes.py"
CLOCK = NOW.replace(tzinfo=None)   # the digest builds its page on a plain local time
REAL = "QUEUE EMPTY 12:57 PM, waiting on the hub: say no wait"

FAKE_GH = """#!%s -I
import json, pathlib, re, sys
here = pathlib.Path(__file__).parent
q = sys.argv[-1]
with open(here / "asked", "a") as fh:
    fh.write(q + "\\n")
if (here / "down").exists():
    sys.exit(1)
states = json.loads((here / "prs.json").read_text())
data, missed = {}, False
for alias, owner, name, n in re.findall(r'(p\\d+): repository\\(owner: "([^"]+)", name: "([^"]+)"\\) \\{ pullRequest\\(number: (\\d+)\\)', q):
    s = states.get("%%s/%%s#%%s" %% (owner, name, n))
    if s is None:
        data[alias], missed = None, True
        continue
    data[alias] = {"pullRequest": {"state": s[0], "isDraft": s[1], "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": s[2]}}}]}}}
print(json.dumps({"data": data}))
sys.exit(1 if missed else 0)
""" % sys.executable

# merge_gate.py's stand-in: "GREEN" for every ref but those named in gate.json, which get that word and exit 1 as the real one does.
FAKE_GATE = """import json, pathlib, sys
here = pathlib.Path(__file__).parent
ref = "%s#%s" % (sys.argv[3], sys.argv[1])
with open(here / "gated", "a") as fh:
    fh.write(ref + "\\n")
if (here / "gate-down").exists():
    sys.exit(2)
word = json.loads((here / "gate.json").read_text()).get(ref)
print(word or "GREEN 19/19 skips 0")
sys.exit(1 if word else 0)
"""


class Waits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.lanes = self.home / ".claude/state/lanes"
        self.lanes.mkdir(parents=True)
        self.state = self.home / ".claude/state/hub-waits"
        self.hub = self.home / "repos/hub"
        self.hub.mkdir(parents=True)
        (self.hub / "client-repos.txt").write_text("# clients\n~/repos/Acme-Client\n")
        (self.hub / "client-senders.tsv").write_text("a@x.test\tBeta-Client\n")
        self.fake = self.home / "fake"
        self.fake.mkdir()
        (self.fake / "gh").write_text(FAKE_GH)
        (self.fake / "gh").chmod(0o755)
        self.github({})
        (self.fake / "merge_gate.py").write_text(FAKE_GATE)
        self.gate({})
        for key, value in (("GH", self.fake / "gh"), ("LANE_WATCH_MERGE_GATE", self.fake / "merge_gate.py")):
            old = os.environ.get(key)
            os.environ[key] = str(value)
            self.addCleanup(lambda key=key, old=old: os.environ.__setitem__(key, old) if old is not None else os.environ.pop(key, None))

    def gate(self, words):
        """{ref: the verdict line the gate prints instead of GREEN}"""
        (self.fake / "gate.json").write_text(json.dumps(words))

    def gated(self):
        f = self.fake / "gated"
        return sorted(f.read_text().split()) if f.exists() else []

    def github(self, prs):
        """{ref: (state, isDraft, checks)}"""
        (self.fake / "prs.json").write_text(json.dumps(prs))

    def asked(self):
        f = self.fake / "asked"
        return f.read_text() if f.exists() else ""

    def lane(self, folder, line1, age_hours=20.0, body="", now=NOW):
        d = self.lanes / folder
        d.mkdir(exist_ok=True)
        rep = d / "report.md"
        rep.write_text(line1 + "\n" + body)
        t = now.timestamp() - age_hours * 3600
        os.utime(rep, (t, t))
        return rep

    def rows(self, at=0.0, record=False):
        return bl.wait_rows(self.lanes, NOW.timestamp() + at * 3600, record=record)[0]

    def names(self, **kw):
        return [r["name"] for r in self.rows(**kw)]

    def due(self, at=0.0):
        return bl.waits_due(self.lanes, now_ts=NOW.timestamp() + at * 3600)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args, "--lanes-dir", str(self.lanes), "--now", NOW.isoformat()],
                              capture_output=True, text=True, env=dict(os.environ, HOME=str(self.home)))


class TheRealLine(Waits):
    def test_hub_rows_lists_it(self):
        self.lane("2026-12-26-backlog", REAL)
        r = self.cli("hub-rows")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '- backlog | waited 20 h | line 1 (the lane\'s own words, unverified): "%s"' % REAL)

    def test_the_watch_line_names_it_once(self):
        self.lane("2026-12-26-backlog", REAL)
        first = self.cli("waits-due")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(first.stdout.startswith("waiting on the hub: 1 lane over 1 h, oldest first: backlog (20 h)"), first.stdout)
        self.assertEqual(self.cli("waits-due").stdout, "")

    def test_the_digest_section_lists_it(self):
        self.lane("2026-12-26-backlog", REAL)
        self.assertIn("- backlog | waited 20 h", bl.wait_section(self.lanes, NOW.timestamp())[0])

    def test_not_before_the_hour_is_up(self):
        self.lane("2026-12-27-backlog", REAL, age_hours=0.9)
        self.assertEqual(self.names(), [])
        self.assertEqual(self.due(), "")
        self.assertIn("backlog", self.due(at=0.2))


class Words(Waits):
    def test_each_way_of_saying_it(self):
        for n, line in enumerate(("QUEUE EMPTY 2:53 PM (items 12): 845 passed, waits for your merge", "DONE items 7. Hub: ask him one yes/no",
                                  "BLOCKED 7:34 PM | waiting on the hub: say go", "QUEUE EMPTY | pull request 9 is held for the hub",
                                  "BLOCKED hub: merge it", "STEP-FOR-JONATHAN https://example.com | waiting on the hub to show it")):
            self.lane("2026-12-26-l%d" % n, line)
        self.assertEqual(sorted(self.names()), ["l%d" % n for n in range(6)])

    def test_what_is_not_a_wait_on_the_hub(self):
        for n, line in enumerate(("QUEUE EMPTY 6:09 PM | Held by the hub: William deploys it", "DONE 3 items, not waiting on the hub",
                                  "PARKED until 30 Dec | waiting on the hub", "STEP-FOR-JONATHAN https://example.com | waiting for your OK",
                                  "BLOCKED | Takes it: the hub", "QUEUE EMPTY | github: all green", "WORKING | the hub asked for this")):
            self.lane("2026-12-26-n%d" % n, line)
        self.assertEqual(self.names(), [])

    def test_only_line_one_and_hub_merges_count(self):
        self.lane("2026-12-26-body", "WORKING on it", body="- it merges once you say no wait, waiting on the hub\n")
        self.assertEqual(self.names(), [])

    def test_oldest_first(self):
        self.lane("2026-12-26-young", REAL, age_hours=3)
        self.lane("2026-12-25-old", REAL, age_hours=50)
        self.lane("2026-12-26-middle", REAL, age_hours=10)
        self.assertEqual(self.names(), ["old", "middle", "young"])

    def test_only_the_newest_folder_of_a_lane_counts(self):
        self.lane("2026-12-25-x", REAL, age_hours=40)
        self.lane("2026-12-26-x", "DONE 2 items")
        self.assertEqual(self.names(), [])

    def test_a_lane_the_board_ended_is_not_waiting(self):
        rep = self.lane("2026-12-26-gone", REAL)
        self.assertEqual(bl.wait_rows(self.lanes, NOW.timestamp(), over={"gone": {"ended": True, "as_of": rep.stat().st_mtime}})[0], [])


class HubMerges(Waits):
    URL = "https://github.com/TortoiseWolfe/app/pull/%d"

    def merges(self, folder, *numbers, **kw):
        body = "\n## Hub merges\n" + "".join("- [a change](%s): `gh pr merge %d -R TortoiseWolfe/app --merge`\n" % (self.URL % n, n) for n in numbers)
        return self.lane(folder, "QUEUE EMPTY items 2", body=body, **kw)

    def test_a_green_open_pull_request_is_a_wait(self):
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "SUCCESS"), "TortoiseWolfe/app#2": ("MERGED", False, "SUCCESS"),
                     "TortoiseWolfe/app#3": ("OPEN", False, "FAILURE"), "TortoiseWolfe/app#4": ("OPEN", True, "SUCCESS"), "TortoiseWolfe/app#5": ("OPEN", False, "PENDING")})
        self.merges("2026-12-26-a", 1, 2, 3, 4, 5, 6)
        rows = self.rows()
        self.assertEqual([(r["name"], r["prs"]) for r in rows], [("a", ["TortoiseWolfe/app#1"])])
        self.assertIn("merge_gate.py says GREEN under Hub merges: TortoiseWolfe/app#1", bl.wait_line(rows[0]))

    def test_a_merge_command_alone_and_a_deeper_heading_are_read(self):
        text = ("x\n## Hub merges and card writes\n### today\n845, plugin update:\n    gh pr merge 845 -R TortoiseWolfe/app --merge\n"
                "## Needs Jonathan\nhttps://github.com/TortoiseWolfe/app/pull/9\n")
        self.assertEqual(bl.hub_merge_prs(text), ["TortoiseWolfe/app#845"])

    def test_a_merged_pull_request_is_never_asked_again_and_an_open_one_not_for_ten_minutes(self):
        self.github({"TortoiseWolfe/app#1": ("MERGED", False, "SUCCESS"), "TortoiseWolfe/app#2": ("OPEN", False, "SUCCESS")})
        self.merges("2026-12-26-a", 1, 2)
        self.rows()
        self.rows(at=0.1)
        self.assertEqual(self.asked().count("query="), 1)
        self.rows(at=0.5)
        self.assertEqual(self.asked().count("query="), 2)
        self.assertEqual(self.asked().splitlines()[-1].count("pullRequest("), 1)

    def test_github_down_is_said_and_an_old_answer_lists_nothing(self):
        self.merges("2026-12-26-a", 1)
        (self.fake / "down").write_text("")
        self.assertEqual(bl.wait_section(self.lanes, NOW.timestamp()), ["- 1 pull request under Hub merges not checked: GitHub or the merge gate did not answer"])
        (self.fake / "down").unlink()
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "SUCCESS")})
        self.assertIn("TortoiseWolfe/app#1", self.due())
        (self.fake / "down").write_text("")
        self.assertEqual(self.names(at=1), [])

    def test_green_on_github_but_refused_by_the_gate_is_not_listed_as_ready(self):
        refused = {"TortoiseWolfe/app#1": "STALE: checks started 1:00 PM, main is now abc1234",
                   "TortoiseWolfe/app#2": "PENDING 2/8 skips 0", "TortoiseWolfe/app#3": "WAIT: pull request #9 is ahead of this one",
                   "TortoiseWolfe/app#4": "SKIPS 7/8 skips 1", "TortoiseWolfe/app#5": "GREEN 7/8 skips 0"}
        self.github({r: ("OPEN", False, "SUCCESS") for r in refused})
        self.gate(refused)
        self.merges("2026-12-26-a", 1, 2, 3, 4, 5)
        self.assertEqual(self.names(), [])
        self.assertEqual(bl.wait_section(self.lanes, NOW.timestamp()), [])
        self.assertEqual(self.due(), "")
        self.assertEqual(self.gated(), sorted(refused))

    def test_only_what_github_calls_green_is_put_to_the_gate(self):
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "PENDING"), "TortoiseWolfe/app#2": ("MERGED", False, "SUCCESS"),
                     "TortoiseWolfe/app#3": ("OPEN", False, "SUCCESS")})
        self.merges("2026-12-26-a", 1, 2, 3)
        self.assertEqual(self.rows()[0]["prs"], ["TortoiseWolfe/app#3"])
        self.assertEqual(self.gated(), ["TortoiseWolfe/app#3"])

    def test_a_gate_that_does_not_answer_lists_nothing_and_is_asked_again(self):
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "SUCCESS")})
        self.merges("2026-12-26-a", 1)
        (self.fake / "gate-down").write_text("")
        self.assertEqual(bl.wait_section(self.lanes, NOW.timestamp()), ["- 1 pull request under Hub merges not checked: GitHub or the merge gate did not answer"])
        (self.fake / "gate-down").unlink()
        self.assertEqual(self.names(at=0.01), ["a"])

    def test_one_pull_request_in_two_lanes_is_one_wait(self):
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "SUCCESS")})
        self.merges("2026-12-25-first", 1, age_hours=30)
        self.merges("2026-12-26-second", 1, age_hours=5)
        self.assertEqual(self.names(), ["first"])

    def test_dr_hills_organizations_are_never_listed_or_asked_about(self):
        self.lane("2026-12-26-h", "DONE", body="## Hub merges\nhttps://github.com/TechJoySoftware/site/pull/3\n")
        self.assertEqual(self.names(), [])
        self.assertEqual(self.asked(), "")
        self.assertEqual(bl.NEVER_MERGE_ORGS, hd.EMILY_HILL_ORGS)

    def test_a_client_repo_or_anyone_elses_is_never_asked_about(self):
        refs = ["TortoiseWolfe/Acme-Client", "TortoiseWolfe/beta-client", "PM-Beer/scout-connector"]
        self.lane("2026-12-26-c", "DONE", body="## Hub merges\n" + "".join("https://github.com/%s/pull/3\n" % r for r in refs))
        self.github({r + "#3": ("OPEN", False, "SUCCESS") for r in refs})
        self.assertEqual(self.names(), [])
        self.assertEqual(self.asked(), "")

    def test_unreadable_client_lists_ask_about_nothing(self):
        (self.hub / "client-senders.tsv").unlink()
        self.github({"TortoiseWolfe/app#1": ("OPEN", False, "SUCCESS")})
        self.merges("2026-12-26-a", 1)
        self.assertEqual(self.names(), [])
        self.assertEqual(self.asked(), "")

    def test_a_client_lane_that_says_it_waits_is_still_listed(self):
        self.lane("2026-12-26-c", REAL, body="## Hub merges\nhttps://github.com/TortoiseWolfe/Acme-Client/pull/3\n")
        self.assertEqual([(r["name"], r["prs"]) for r in self.rows()], [("c", [])])
        self.assertEqual(self.asked(), "")


class Once(Waits):
    def test_a_report_rewritten_while_it_waits_keeps_its_age_and_is_not_named_again(self):
        self.lane("2026-12-27-a", REAL, age_hours=0.9)
        self.assertEqual(self.due(), "")   # first seen here
        self.lane("2026-12-27-a", REAL + " (again)", age_hours=-0.2)   # rewritten 12 minutes later
        line = self.due(at=0.2)   # 1.1 h after it began, 0 h after the rewrite
        self.assertIn("a (1 h)", line)
        self.assertEqual(self.due(at=0.4), "")

    def test_a_wait_that_ends_and_starts_again_is_named_again(self):
        self.lane("2026-12-26-a", REAL)
        self.assertIn("a (", self.due())
        self.lane("2026-12-26-a", "WORKING on the answer", age_hours=0)
        self.assertEqual(self.due(), "")
        self.lane("2026-12-26-a", REAL, age_hours=-1)
        self.assertIn("a (", self.due(at=3))

    def test_one_line_names_every_new_wait_oldest_first(self):
        for n in range(12):
            self.lane("2026-12-26-l%02d" % n, REAL, age_hours=40 - n)
        line = self.due()
        self.assertNotIn("\n", line)
        self.assertIn("12 lanes over 1 h", line)
        self.assertEqual([line.index("l%02d (" % n) for n in range(12)], sorted(line.index("l%02d (" % n) for n in range(12)))

    def test_no_mark_marks_nothing(self):
        self.lane("2026-12-26-a", REAL)
        self.assertIn("a (", self.cli("waits-due", "--no-mark").stdout)
        self.assertFalse(self.state.exists())


class Page(Waits):
    def test_the_section_is_on_the_page_above_the_blocked_lanes_and_keeps_to_the_cap(self):
        for n in range(12):
            self.lane("2026-12-26-lane-with-a-long-name-%02d" % n, REAL + " " + "and more words " * 8)
        lines = bl.wait_section(self.lanes, NOW.timestamp())
        self.assertEqual(len(lines), 7)
        self.assertEqual(lines[-1], "- and 6 more (blocked_lanes.py hub-rows)")
        sections = hd.build_sections(roadmap_body="", lane_status="", lanes_dir=str(self.lanes), inbox_text="", git_log="", tidy_text="",
                                     budget="", now=CLOCK, blocked=["- b"], waiting=lines)
        titles = [t for t, _ in sections]
        self.assertLess(titles.index(hd.WAITING_TITLE), titles.index(hd.BLOCKED_TITLE))
        whole = hd.render(sections, CLOCK, "NX-01", hd.CAP_DEFAULT)
        for line in lines:
            self.assertIn(line[:60], whole)
        tight = hd.render(sections, CLOCK, "NX-01", len(whole.encode()) - 200)
        self.assertIn("## " + hd.WAITING_TITLE, tight)
        self.assertIn(lines[0][:60], tight)

    def test_no_waits_no_section(self):
        sections = hd.build_sections(roadmap_body="", lane_status="", lanes_dir=str(self.lanes), inbox_text="", git_log="", tidy_text="",
                                     budget="", now=CLOCK, waiting=[])
        self.assertNotIn(hd.WAITING_TITLE, [t for t, _ in sections])


if __name__ == "__main__":
    unittest.main()

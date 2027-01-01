"""Tests for lane_board_about.py: made-up lanes, a made-up home, a fake git and a fake Gmail lister only."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import lane_board_about as a  # noqa: E402
import tmpdirs  # noqa: E402


def flat(segs):
    return "".join(s[0] for s in segs)


def links(segs):
    return {s[0]: s[1] for s in segs if len(s) > 1}


class LinkifyTest(unittest.TestCase):
    def test_text_survives_whole(self):
        text = "Opened PR 85 and issue #134, see https://example.com/x. Draft r1880295012243619665 and 1a25c87d0a70281f."
        self.assertEqual(flat(a.linkify(text, "Own/Repo")), text)

    def test_pull_request_and_issue_numbers_use_the_lane_repo(self):
        got = links(a.linkify("PR 85, pull request 7, issue 134 and #9", "Own/Repo"))
        self.assertEqual(got["PR 85"], "https://github.com/Own/Repo/pull/85")
        self.assertEqual(got["pull request 7"], "https://github.com/Own/Repo/pull/7")
        self.assertEqual(got["issue 134"], "https://github.com/Own/Repo/issues/134")
        self.assertEqual(got["#9"], "https://github.com/Own/Repo/issues/9")

    def test_no_repo_means_no_guessed_link(self):
        self.assertEqual(links(a.linkify("PR 85", "")), {})

    def test_address_loses_its_trailing_full_stop(self):
        segs = a.linkify("see https://github.com/Own/Repo/pull/85.", "")
        self.assertEqual(links(segs), {"https://github.com/Own/Repo/pull/85": "https://github.com/Own/Repo/pull/85"})
        self.assertEqual(flat(segs), "see https://github.com/Own/Repo/pull/85.")

    def test_number_inside_an_address_is_not_linked_twice(self):
        segs = a.linkify("https://github.com/Own/Repo/pull/85", "Own/Repo")
        self.assertEqual(len([s for s in segs if len(s) > 1]), 1)

    def test_gmail_ids(self):
        got = links(a.linkify("message 1a25c87d0a70281f and draft r1880295012243619665", "", {"r1880295012243619665": "1a25cd3063213b27"}))
        self.assertEqual(got["1a25c87d0a70281f"], "https://mail.google.com/mail/u/0/#all/1a25c87d0a70281f")
        self.assertEqual(got["r1880295012243619665"], "https://mail.google.com/mail/u/0/#all/1a25cd3063213b27")

    def test_unknown_draft_opens_the_drafts_folder(self):
        got = links(a.linkify("r1880295012243619665", ""))
        self.assertEqual(got["r1880295012243619665"], "https://mail.google.com/mail/u/0/#drafts")

    def test_deck_card_is_plain_text_until_an_address_is_given(self):
        self.assertEqual(links(a.linkify("card 113", "")), {})
        self.assertEqual(links(a.linkify("card 113", "", deck="https://deck.example/card/{id}"))["card 113"], "https://deck.example/card/113")

    def test_deck_board_and_card_form_uses_both_numbers(self):
        deck = "https://deck.example/board/{board}/card/{id}"
        self.assertEqual(links(a.linkify("see b2/208 now", "", deck=deck))["b2/208"], "https://deck.example/board/2/card/208")
        # a bare card number names no board, so it is not guessed
        self.assertEqual(links(a.linkify("card 208", "", deck=deck)), {})
        # a path segment is not a card
        self.assertEqual(links(a.linkify("/x/b2/208", "", deck=deck)), {})

    def test_a_served_screenshot_path_becomes_its_copy(self):
        p = "/tmp/claude-1000/x/shot.png"
        self.assertEqual(links(a.linkify("see " + p, "", files={p: "data/files/l/shot.png"}))["shot.png"], "data/files/l/shot.png")
        self.assertEqual(links(a.linkify("see " + p, "")), {})


class ReadingTest(unittest.TestCase):
    def test_title_drops_the_lane_prefix(self):
        self.assertEqual(a.purpose("# Lane fleet-finish: finish the review\n\nbody"), "finish the review")
        self.assertEqual(a.purpose("\nPlain first line\n"), "Plain first line")
        self.assertEqual(a.purpose(""), "")

    def test_a_lane_name_with_a_hyphen_and_a_digit_is_not_cut_at_its_hyphen(self):
        # issue 133: "# Lane he-board-2 (harmonic-egg, ...)" came out as "2 (harmonic-egg, ...)"
        head = "# Lane he-board-2 (harmonic-egg, sonnet, worktree ~/repos/.worktrees/harmonic-egg--board-2)"
        self.assertEqual(a.purpose(head), head.lstrip("# "))
        self.assertEqual(a.purpose(head + "\n\n## Why\nThe board card shows the wrong text.\n\n## Next\nx"), "The board card shows the wrong text.")
        self.assertEqual(a.purpose("# Lane he-board-2 - fix the card"), "fix the card")

    def test_a_purpose_in_short_lines_is_read_to_the_end_of_its_paragraph(self):
        text = "# Lane kites\n\n## Why\nThe shop wrote that the page is\nslow on phones, and asked for\na smaller picture.\n\n- first step\n"
        self.assertEqual(a.purpose(text), "The shop wrote that the page is slow on phones, and asked for a smaller picture.")
        self.assertEqual(a.purpose("Make the kite page\nquicker on phones\n- step one\n"), "Make the kite page quicker on phones")
        self.assertEqual(a.purpose("# Lane kites: make it quick\nmore words"), "make it quick")

    def test_an_order_to_read_a_file_is_not_the_job(self):
        self.assertEqual(a.purpose("Read /home/x/lanes/kites-common.md first: it binds you.\n\nMove the kite shop to its\nnew page."), "Move the kite shop to its new page.")
        self.assertEqual(a.purpose("Read ~/lanes/kites-common.md first: it binds you. Move the kite shop."), "Move the kite shop.")
        self.assertEqual(a.purpose("Read L/kites/common.md first:\nit binds you.\n## Task\nMove the shop"), "Move the shop")
        self.assertEqual(a.purpose("Read /home/x/lanes/kites-common.md first."), "Read /home/x/lanes/kites-common.md first.")
        self.assertEqual(a.purpose("Read the two letters and answer them"), "Read the two letters and answer them")

    def test_doing_is_the_last_doing_line(self):
        self.assertEqual(a.doing("- Doing: first\nnoise\n- **Doing:** second one\n"), "second one")
        self.assertEqual(a.doing("nothing here"), "")

    def test_hands_is_the_first_sentence_under_the_proof_heading(self):
        text = "# t\n## Limits\n- x\n## Proof for DONE\nPer item: the PR link. Then more.\n\n## Other\nno"
        self.assertEqual(a.hands(text), "Per item: the PR link.")
        self.assertEqual(a.hands("# t\nbody"), "")

    def test_owner_repo_from_origin(self):
        d = tmpdirs.fresh_dir(self)
        run = lambda argv: SimpleNamespace(stdout="git@github.com:Own/Repo.git\n")  # noqa: E731
        self.assertEqual(a.owner_repo(d, run), "Own/Repo")
        run = lambda argv: SimpleNamespace(stdout="https://example.com/x/y\n")  # noqa: E731
        self.assertEqual(a.owner_repo(d, run), "")
        self.assertEqual(a.owner_repo("/no/such/folder", run), "")


def listed_nothing(case, root, lines=""):
    """A readable no-AI list in the made-up home, read by the wall's own reader; the machine's root copy is never looked at."""
    path = Path(root) / "no-ai-paths.txt"
    path.write_text(lines)
    wall = a.load_wall()
    real_loader = a.load_wall
    a.load_wall = lambda: wall          # one module for the whole test, so the made-up root list below holds
    real_root_list = wall.ROOT_LIST
    wall.ROOT_LIST = str(Path(root) / "no-root-copy")
    os.environ["NO_AI_PATHS_FILE"] = str(path)

    def undo():
        wall.ROOT_LIST = real_root_list
        a.load_wall = real_loader
        os.environ.pop("NO_AI_PATHS_FILE", None)

    case.addCleanup(undo)
    return path


class RefusalTest(unittest.TestCase):
    """Issue 550: nothing on the no-AI list and nothing from a co-op or client lane is copied."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        os.environ["LANE_BOARD_HOME"] = str(self.root)
        self.addCleanup(lambda: os.environ.pop("LANE_BOARD_HOME", None))
        self.lanes = self.root / ".claude" / "state" / "lanes"
        self.web = self.root / "web"
        self.walled = self.root / "repos" / "demo" / "private"
        self.walled.mkdir(parents=True)
        (self.walled / "notes.txt").write_text("made up")
        self.list = listed_nothing(self, self.root, str(self.walled) + "\n")
        self.rows = []

    def lane(self, name, repo, *files):
        folder = self.lanes / ("2026-12-09-" + name)
        folder.mkdir(parents=True)
        (self.root / "repos" / repo).mkdir(parents=True, exist_ok=True)
        (folder / "prompt.md").write_text("# Lane %s: made up\n" % name)
        (folder / "report.md").write_text("WORKING | see %s\n" % " ".join(map(str, files)))
        self.rows.append("\t".join(["2026-12-09", name, str(self.root / "repos" / repo), "sonnet", "-",
                                    str(folder / "prompt.md"), str(folder / "report.md")]))
        (self.lanes / "index.tsv").write_text("\n".join(self.rows) + "\n")
        return folder

    def plain(self, repo="demo", name="plain.txt"):
        path = self.root / "repos" / repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("made up")
        return path

    def build(self, *names):
        model = {"lanes": [{"name": n, "group": "working", "report_line1": "WORKING", "report_time": time.time()} for n in names]}
        return a.build(model, self.web, self.root, git=lambda argv: SimpleNamespace(stdout=""), mail=None)

    def copied(self):
        files = self.web / "files"
        return sorted(str(p.relative_to(files)) for p in files.rglob("*") if p.is_file()) if files.is_dir() else []

    def test_ordinary_lane_file_is_still_copied(self):
        self.lane("tidy", "demo", self.plain())
        self.build("tidy")
        self.assertEqual(self.copied(), ["tidy/plain.txt", "tidy/report.md"])

    def test_listed_folder_inside_an_allowed_root_is_refused(self):
        self.lane("tidy", "demo", self.walled / "notes.txt")
        out = self.build("tidy")
        self.assertEqual(self.copied(), ["tidy/report.md"])
        self.assertEqual(out["tidy"]["files"], [])

    def test_symlink_into_a_listed_folder_is_refused(self):
        link = self.root / "repos" / "demo" / "innocent.txt"
        link.symlink_to(self.walled / "notes.txt")
        folder = self.root / "repos" / "demo" / "door"
        folder.symlink_to(self.walled)
        self.lane("tidy", "demo", link, folder / "notes.txt")
        self.build("tidy")
        self.assertEqual(self.copied(), ["tidy/report.md"])
        gate = a.Gate(self.root)
        repo = str(self.root / "repos" / "demo")
        self.assertFalse(gate.may_copy(link, "tidy", repo))
        self.assertFalse(gate.may_copy(folder / "notes.txt", "tidy", repo))

    def test_coop_and_client_lanes_copy_nothing_not_even_the_report(self):
        cases = [("coop-mail", "demo"), ("tidy", "Chattanooga-Digital"), ("tally", "CD"), ("sort", "CD/inner"),
                 ("fold", ".worktrees/cd-thing--topic"), ("pack", ".worktrees/Chattanooga-Digital--topic"), ("he-mail", "demo")]
        for name, repo in cases:
            self.lane(name, repo, self.plain())
        out = self.build(*[name for name, _ in cases])
        self.assertEqual(self.copied(), [])
        for name, _ in cases:
            self.assertEqual((out[name]["report"], out[name]["files"]), ("", []), name)

    def test_coop_file_named_by_another_lane_is_refused(self):
        theirs = self.lane("coop-notes", "demo")
        (theirs / "theirs.txt").write_text("made up")
        client_file = self.plain("CD/inner", "theirs.md")
        no_row = self.lanes / "2026-12-09-unknown" / "lost.txt"
        no_row.parent.mkdir(parents=True)
        no_row.write_text("made up")
        self.lane("tidy", "demo", theirs / "theirs.txt", client_file, no_row)
        self.rows[-1] = self.rows[-1].replace(str(self.root / "repos" / "demo") + "\t", str(self.root / "repos") + "\t")
        (self.lanes / "index.tsv").write_text("\n".join(self.rows) + "\n")
        self.build("tidy")
        self.assertEqual(self.copied(), ["tidy/report.md"])

    def test_scratch_file_is_copied_only_from_the_lanes_own_session_folder(self):
        lane = ("tidy", "11111111-mine")
        gate_row = ["2026-12-09", lane[0], str(self.root / "repos" / "demo"), "sonnet", "-", str(self.lanes / "2026-12-09-tidy" / "prompt.md"),
                    str(self.lanes / "2026-12-09-tidy" / "report.md"), lane[1]]
        self.lane("tidy", "demo")
        (self.lanes / "index.tsv").write_text("\t".join(gate_row) + "\n")
        gate = a.Gate(self.root)
        repo = gate_row[2]
        self.assertTrue(gate.may_copy(self.root / "scratch" / lane[1] / "shot.png", "tidy", repo))
        self.assertFalse(gate.may_copy(self.root / "scratch" / "22222222-theirs" / "shot.png", "tidy", repo))
        self.assertFalse(gate.may_copy(self.root / "scratch" / "shot.png", "tidy", repo))

    def test_unreadable_list_copies_nothing(self):
        self.lane("tidy", "demo", self.plain())
        for bad in ("not an absolute path\n", None):
            if bad is None:
                self.list.unlink()   # no list at all
            else:
                self.list.write_text(bad)
            self.build("tidy")
            self.assertEqual(self.copied(), [], repr(bad))

    def test_lane_of_unknown_kind_copies_nothing(self):
        self.lane("tidy", "demo", self.plain())
        self.rows[-1] = self.rows[-1].replace(str(self.root / "repos" / "demo") + "\t", "-\t")
        (self.lanes / "index.tsv").write_text("\n".join(self.rows) + "\n")
        self.build("tidy")
        self.assertEqual(self.copied(), [])

    def test_earlier_copies_are_neither_updated_nor_removed(self):
        self.lane("coop-mail", "demo", self.plain())
        old = self.web / "files" / "coop-mail"
        old.mkdir(parents=True)
        (old / "report.md").write_text("earlier")
        (old / "earlier.txt").write_text("earlier")
        self.build("coop-mail")
        self.assertEqual(self.copied(), ["coop-mail/earlier.txt", "coop-mail/report.md"])
        self.assertEqual((old / "report.md").read_text(), "earlier")

    def test_copy_file_without_a_check_copies_nothing(self):
        path = self.plain()
        self.assertEqual(a.copy_file(str(path), self.web, [self.root], lambda t, n: (t, 0)), "")


class CopyNoAiListTest(unittest.TestCase):
    """Issue 550: copy_file() must not copy out of a folder on the no-AI list (the copy lands where the wall's path rules no longer cover it)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.repo = self.root / "repo"
        (self.repo / "members").mkdir(parents=True)
        (self.repo / "docs").mkdir()
        self.listed = self.repo / "members" / "roster.txt"
        self.listed.write_text("a name and a phone number\n")
        self.plain = self.repo / "docs" / "notes.txt"
        self.plain.write_text("ordinary notes\n")
        self.dest = self.root / "out"
        self.listfile = self.root / "no-ai-paths.txt"
        self.listfile.write_text("%s\n" % (self.repo / "members"))
        self.scrub = lambda text, level=2: (text, 0)
        self._saved = a.no_ai_list
        self.addCleanup(setattr, a, "no_ai_list", self._saved)

    def use_list(self, path):
        wall = a.load_wall()
        self.assertIsNotNone(wall, "the wall's list reader must load from this repo")
        a.no_ai_list = lambda: wall.load_paths(path=str(path))

    def copy(self, src):
        return a.copy_file(str(src), self.dest, [self.repo], self.scrub, {}, allow=lambda path: True)

    def test_a_file_inside_a_listed_folder_is_not_copied(self):
        self.use_list(self.listfile)
        self.assertEqual(self.copy(self.listed), "")
        self.assertFalse(self.dest.exists() and any(self.dest.iterdir()))

    def test_a_file_outside_the_listed_folder_is_still_copied(self):
        self.use_list(self.listfile)
        self.assertEqual(self.copy(self.plain), "notes.txt")
        self.assertEqual((self.dest / "notes.txt").read_text(), "ordinary notes\n")

    def test_an_unreadable_list_copies_nothing(self):
        bad = self.root / "bad.txt"
        bad.write_text("not an absolute path\n")
        self.use_list(bad)
        self.assertEqual(self.copy(self.plain), "")
        self.assertEqual(self.copy(self.listed), "")

    def test_a_list_that_cannot_be_loaded_copies_nothing(self):
        a.no_ai_list = lambda: None
        self.assertEqual(self.copy(self.plain), "")
        self.assertFalse(self.dest.exists() and any(self.dest.iterdir()))

    def test_a_missing_list_copies_nothing(self):
        self.use_list(self.root / "no-such-list.txt")
        self.assertEqual(self.copy(self.plain), "")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        os.environ["LANE_BOARD_HOME"] = str(self.root)
        self.addCleanup(lambda: os.environ.pop("LANE_BOARD_HOME", None))
        self.addCleanup(self.tmp.cleanup)
        lanes = self.root / ".claude" / "state" / "lanes"
        self.folder = lanes / "2026-12-09-demo"
        self.folder.mkdir(parents=True)
        shot = self.folder / "shot.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n fake")
        (self.folder / "prompt.md").write_text("# Lane demo: tidy the demo repo\n\n## Proof\nA merged PR link. More.\n")
        (self.folder / "report.md").write_text("WORKING | PR 85 open, see %s\n" % shot)
        # after the report: a status written even a moment before it counts as stale
        (self.folder / "status.md").write_text("- Doing: running the tests\n")
        repo = self.root / "repos" / "demo"
        repo.mkdir(parents=True)
        listed_nothing(self, self.root)
        (lanes / "index.tsv").write_text("\t".join(["2026-12-09", "demo", str(repo), "sonnet", "-", str(self.folder / "prompt.md"),
                                                     str(self.folder / "report.md")]) + "\n")
        self.web = self.root / "web"
        self.now = time.time()
        self.model = {"lanes": [
            {"name": "demo", "group": "working", "report_line1": "WORKING | PR 85 open, see %s" % shot, "report_time": self.now - 60},
            {"name": "old", "group": "done", "report_line1": "DONE | x", "report_time": self.now - 30 * 86400},
        ]}
        self.git = lambda argv: SimpleNamespace(stdout="https://github.com/Own/Repo.git\n")
        self.mail = lambda argv: SimpleNamespace(returncode=1, stdout="")

    def test_working_lane_says_what_it_is_for_and_is_doing(self):
        out = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)
        self.assertEqual(sorted(out), ["demo"])  # the 30-day-old done lane is not described
        d = out["demo"]
        self.assertEqual(d["for"], "tidy the demo repo")
        self.assertEqual(d["now"], "running the tests")
        self.assertEqual(d["hands"], "A merged PR link.")
        self.assertEqual(d["repo_full"], "Own/Repo")
        self.assertEqual(links(d["line1"])["PR 85"], "https://github.com/Own/Repo/pull/85")

    def test_a_doing_line_older_than_the_report_gives_way_to_line_1(self):
        os.utime(self.folder / "status.md", (self.now - 3600, self.now - 3600))
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertTrue(d["now"].startswith("WORKING | PR 85 open"))

    def test_without_a_doing_line_report_line_1_stands_in_then_the_title_then_it_says_so(self):
        (self.folder / "status.md").unlink()
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertTrue(d["now"].startswith("WORKING | PR 85 open"))
        self.model["lanes"][0]["report_line1"] = ""
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["now"], "tidy the demo repo")
        (self.folder / "prompt.md").unlink()
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual((d["for"], d["now"], d["hands"]), ("does not say", "does not say", "does not say"))

    def test_report_and_screenshot_are_copied_for_the_page_to_serve(self):
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["report"], "data/files/demo/report.md")
        self.assertTrue((self.web / "files" / "demo" / "report.md").is_file())
        self.assertEqual(d["files"], [{"name": "shot.png", "url": "data/files/demo/shot.png"}])
        self.assertTrue((self.web / "files" / "demo" / "shot.png").is_file())
        self.assertIn("data/files/demo/shot.png", links(d["line1"]).values())

    def test_a_path_outside_the_allowed_folders_is_not_copied(self):
        outside = Path(tmpdirs.fresh_dir(self)) / "secret.png"
        outside.write_bytes(b"x")
        (self.folder / "report.md").write_text("WORKING | see %s\n" % outside)
        self.model["lanes"][0]["report_line1"] = (self.folder / "report.md").read_text().splitlines()[0]
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["files"], [])
        self.assertFalse((self.web / "files" / "demo" / "secret.png").exists())

    def test_a_symlink_named_like_an_image_is_never_followed(self):
        target = self.root / ".claude" / "state" / "private-notes.html"
        target.write_text("<script>steal()</script>")
        link = self.folder / "innocent.png"
        link.symlink_to(target)
        (self.folder / "report.md").write_text("WORKING | see %s\n" % link)
        self.model["lanes"][0]["report_line1"] = (self.folder / "report.md").read_text().splitlines()[0]
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["files"], [])
        self.assertEqual(list((self.web / "files" / "demo").glob("*.html")), [])
        self.assertFalse((self.web / "files" / "demo" / "innocent.png").exists())

    def test_a_file_named_like_an_image_but_not_one_is_not_copied(self):
        fake = self.folder / "page.png"
        fake.write_text("<html><script>x()</script></html>")
        (self.folder / "report.md").write_text("WORKING | see %s\n" % fake)
        self.model["lanes"][0]["report_line1"] = (self.folder / "report.md").read_text().splitlines()[0]
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["files"], [])

    def test_a_folder_on_the_path_that_is_a_symlink_is_refused(self):
        real = self.root / "elsewhere"
        real.mkdir()
        (real / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n z")
        (self.folder / "pics").symlink_to(real)
        (self.folder / "report.md").write_text("WORKING | see %s\n" % (self.folder / "pics" / "x.png"))
        self.model["lanes"][0]["report_line1"] = (self.folder / "report.md").read_text().splitlines()[0]
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)["demo"]
        self.assertEqual(d["files"], [])

    def test_copies_of_lanes_no_longer_described_are_removed(self):
        stale = self.web / "files" / "gone"
        stale.mkdir(parents=True)
        (stale / "report.md").write_text("x")
        a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=self.mail)
        self.assertFalse(stale.exists())

    def test_draft_ids_are_looked_up_once_and_only_ids_are_kept(self):
        calls = []

        def mail(argv):
            calls.append(argv)
            return SimpleNamespace(returncode=0, stdout="r1880295012243619665\t1a25cd3063213b27\tsomeone@example.com\tA subject\n")
        self.model["lanes"][0]["report_line1"] = "READY | draft r1880295012243619665"
        d = a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=mail)["demo"]
        self.assertEqual(links(d["line1"])["r1880295012243619665"], "https://mail.google.com/mail/u/0/#all/1a25cd3063213b27")
        a.build(self.model, self.web, self.root, now=self.now + 5, git=self.git, mail=mail)
        self.assertEqual(len(calls), 1)
        cache = (self.root / ".claude" / "state" / "lane-board" / "gmail-drafts.json").read_text()
        self.assertNotIn("example.com", cache)
        self.assertNotIn("subject", cache)

    def build_demo(self, line1, report=None, mail=None, nextinfo=None):
        (self.folder / "report.md").write_text(report if report is not None else line1 + "\n")
        self.model["lanes"][0]["report_line1"] = line1
        return a.build(self.model, self.web, self.root, now=self.now, git=self.git, mail=mail or self.mail, nextinfo=nextinfo)["demo"]

    def test_a_pdf_in_a_subfolder_is_served_and_the_link_reads_as_its_file_name(self):
        (self.folder / "deck").mkdir()
        pdf = self.folder / "deck" / "Deck-v2.pdf"
        pdf.write_bytes(b"%PDF-1.4\n made up deck")
        d = self.build_demo("STEP-FOR-JONATHAN | new PDF %s ready" % pdf)
        self.assertEqual(d["files"], [{"name": "Deck-v2.pdf", "url": "data/files/demo/Deck-v2.pdf"}])
        self.assertEqual((self.web / "files" / "demo" / "Deck-v2.pdf").read_bytes(), pdf.read_bytes())
        self.assertEqual(links(d["line1"]), {"Deck-v2.pdf": "data/files/demo/Deck-v2.pdf"})
        self.assertIn({"kind": "file", "label": "Deck-v2.pdf", "url": "data/files/demo/Deck-v2.pdf"}, d["links"])

    def test_a_file_that_is_not_a_pdf_but_says_so_is_not_copied(self):
        fake = self.folder / "deck.pdf"
        fake.write_text("<html><script>x()</script></html>")
        d = self.build_demo("READY | see %s" % fake)
        self.assertEqual(d["files"], [])
        self.assertEqual(links(d["line1"]), {})
        self.assertIn(str(fake), flat(d["line1"]))  # a path we do not serve stays as written

    def test_links_come_from_the_whole_report_labelled_and_without_repeats(self):
        report = ("WORKING | PR 85 open\n\nDraft r1880295012243619665 is staged. Form: https://example.com/form?id=1.\n"
                  "Again https://example.com/form?id=1 and PR 85 and issue #7 and https://github.com/Own/Repo/pull/9 and %s.\n"
                  % (self.folder / "shot.png"))
        mail = lambda argv: SimpleNamespace(returncode=0, stdout="r1880295012243619665\t1a25cd3063213b27\tx\tz\n")  # noqa: E731
        d = self.build_demo("WORKING | PR 85 open", report, mail)
        got = [(l["kind"], l["label"], l["url"]) for l in d["links"]]
        self.assertEqual(got, [
            ("pr", "PR 85", "https://github.com/Own/Repo/pull/85"),
            ("draft", "draft r1880295\u2026", "https://mail.google.com/mail/u/0/#all/1a25cd3063213b27"),
            ("page", "example.com/form", "https://example.com/form?id=1"),
            ("issue", "issue 7", "https://github.com/Own/Repo/issues/7"),
            ("pr", "PR 9", "https://github.com/Own/Repo/pull/9"),
            ("file", "shot.png", "data/files/demo/shot.png"),
        ])

    def test_a_file_in_the_lanes_repo_or_its_worktree_is_served_but_not_another_repo_or_the_home_folder(self):
        wt = self.root / "repos" / ".worktrees" / "demo--topic"
        (wt / "docs").mkdir(parents=True)
        mine = wt / "docs" / "plan.md"
        mine.write_text("# plan\n")
        other = self.root / "repos" / "other" / "plan.md"
        other.parent.mkdir(parents=True)
        other.write_text("# not mine\n")
        loose = self.root / "notes.md"
        loose.write_text("# loose\n")
        d = self.build_demo("READY | %s %s %s" % (mine, other, loose))
        self.assertEqual([f["name"] for f in d["files"]], ["plan.md"])
        self.assertEqual((self.web / "files" / "demo" / "plan.md").read_text(), "# plan\n")

    def test_dotenv_and_git_files_are_never_served_even_inside_the_lane_folder(self):
        (self.folder / ".git").mkdir()
        (self.folder / ".git" / "config.txt").write_text("x")
        (self.folder / ".env.json").write_text("{}")
        d = self.build_demo("READY | %s %s" % (self.folder / ".git" / "config.txt", self.folder / ".env.json"))
        self.assertEqual(d["files"], [])

    def test_text_files_go_through_the_secret_scrubber(self):
        note = self.folder / "notes.txt"
        note.write_text("token ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8" + " end\n")
        d = self.build_demo("READY | %s" % note)
        self.assertEqual([f["name"] for f in d["files"]], ["notes.txt"])
        self.assertNotIn("ghp_a1B2", (self.web / "files" / "demo" / "notes.txt").read_text())

    def test_two_files_with_the_same_name_get_two_copies_and_a_dropped_file_loses_its_copy(self):
        for sub in ("a", "b"):
            (self.folder / sub).mkdir()
            (self.folder / sub / "deck.pdf").write_bytes(b"%PDF-1.4 " + sub.encode())
        d = self.build_demo("READY | %s and %s" % (self.folder / "a" / "deck.pdf", self.folder / "b" / "deck.pdf"))
        self.assertEqual(sorted(f["name"] for f in d["files"]), ["deck-2.pdf", "deck.pdf"])
        d = self.build_demo("READY | %s only" % (self.folder / "a" / "deck.pdf"))
        self.assertEqual(sorted(p.name for p in (self.web / "files" / "demo").iterdir()), ["deck.pdf", "report.md"])

    def test_write_makes_about_json(self):
        (self.root / ".claude" / "state" / "lane-board").mkdir(parents=True)
        (self.root / ".claude" / "state" / "lane-board" / "model.json").write_text(json.dumps(self.model))
        self.assertEqual(a.write(root=self.root, nextinfo={}), 1)
        data = json.loads((self.root / ".claude" / "state" / "lane-board" / "web" / "about.json").read_text())
        self.assertIn("demo", data["lanes"])


if __name__ == "__main__":
    unittest.main()

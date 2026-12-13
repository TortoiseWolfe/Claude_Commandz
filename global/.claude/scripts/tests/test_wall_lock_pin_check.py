"""wall_lock_pin_check.py: a stale pin is refused, a current one passes, and a newer commit that touches none of the installer's files does not refuse.

Every commit here is made up; a fake fetch stands in for GitHub."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import install_wall_lock as iwl  # noqa: E402
import wall_lock_pin_check as pc  # noqa: E402

A = "a" * 40   # an old commit that touched the installer
B = "b" * 40   # a newer commit that touched the installer
C = "c" * 40   # a newest commit that touched none of its files
D = "d" * 40   # the head of main
REPO = "o/r"


def fake(touch, compare=None, head=D, on_main=True):
    """touch: {path: (sha, date)} for the paths a commit touched; compare: {(base, head): status}; head: main's tip; on_main: the pin is a commit of main."""
    calls = []
    compare = compare or {}

    def fetch(url):
        calls.append(url)
        if "/commits?" in url:
            path = url.split("path=")[1].split("&")[0]
            return [{"sha": touch[path][0], "commit": {"committer": {"date": touch[path][1]}}}] if path in touch else []
        if url.endswith("/commits/main"):
            return {"sha": head}
        if "/compare/" in url:
            base, tip = url.split("/compare/")[1].split("...")
            if tip == "main":
                return {"status": "ahead" if on_main else "diverged"}
            return {"status": compare[(base, tip)]}
        raise AssertionError(url)
    fetch.calls = calls
    return fetch


INSTALLER = pc.PATHS[0]
MERGE_GATE = pc.PATHS[-1]
NEW = "2026-12-13T10:00:00Z"
OLD = "2026-12-01T10:00:00Z"


class PinCheck(unittest.TestCase):
    def test_a_pin_equal_to_the_newest_change_passes(self):
        ok, msg = pc.check(fake({INSTALLER: (B, NEW)}), REPO, "main", B)
        self.assertTrue(ok, msg)
        self.assertIn("PIN CHECK ok", msg)

    def test_a_pin_after_the_newest_change_passes(self):
        fetch = fake({INSTALLER: (B, NEW)}, {(B, C): "ahead"})
        ok, msg = pc.check(fetch, REPO, "main", C)
        self.assertTrue(ok, msg)

    def test_an_older_pin_is_refused_with_both_commits_and_the_re_pin_line(self):
        fetch = fake({INSTALLER: (B, NEW)}, {(B, A): "behind"})
        ok, msg = pc.check(fetch, REPO, "main", A)
        self.assertFalse(ok)
        self.assertIn(A[:7], msg)
        self.assertIn(B[:7], msg)
        self.assertIn("re-pin: sed -i 's/^c=.*/c=%s/'" % D, msg)  # the re-pin names main's head, which holds every change
        self.assertIn("Nothing was changed", msg)

    def test_a_diverged_pin_is_refused(self):
        fetch = fake({INSTALLER: (B, NEW)}, {(B, A): "diverged"})
        self.assertFalse(pc.check(fetch, REPO, "main", A)[0])

    def test_a_newer_main_commit_that_touches_none_of_the_files_does_not_refuse(self):
        # main's tip is C, which touches nothing listed; the newest listed change is B and the pin is B
        fetch = fake({INSTALLER: (B, NEW)}, head=C)
        self.assertTrue(pc.check(fetch, REPO, "main", B)[0])
        self.assertFalse([u for u in fetch.calls if C in u], "the unrelated tip is never looked at")

    def test_the_pin_must_hold_every_file_not_only_the_latest_dated_commit(self):
        # reviewer's case: A (older date) changed the installer on a side line, B (newer date) changed merge_gate, and the pin is B, which does not contain A
        touch = {INSTALLER: (A, OLD), MERGE_GATE: (B, NEW)}
        fetch = fake(touch, {(A, B): "diverged"})
        ok, msg = pc.check(fetch, REPO, "main", B)
        self.assertFalse(ok, "a pin that lacks the installer's own commit must not pass")
        self.assertIn(A[:7], msg)
        self.assertIn(INSTALLER, msg)

    def test_a_pin_that_has_every_listed_commit_passes_even_when_the_dates_disagree(self):
        touch = {INSTALLER: (A, OLD), MERGE_GATE: (B, NEW)}
        fetch = fake(touch, {(A, B): "ahead"})
        self.assertTrue(pc.check(fetch, REPO, "main", B)[0])

    def test_a_commit_that_touched_two_files_is_asked_about_once(self):
        touch = {INSTALLER: (B, NEW), MERGE_GATE: (B, NEW)}
        fetch = fake(touch)
        self.assertTrue(pc.check(fetch, REPO, "main", B)[0])
        self.assertEqual([u for u in fetch.calls if "/compare/" in u], [])

    def test_every_listed_file_is_asked_about(self):
        fetch = fake({INSTALLER: (B, NEW)})
        pc.check(fetch, REPO, "main", B)
        asked = [u.split("path=")[1].split("&")[0] for u in fetch.calls if "/commits?" in u]
        self.assertEqual(sorted(asked), sorted(pc.PATHS))

    def test_the_list_holds_every_file_the_installer_copies(self):
        for name in iwl.WALL_FILES:
            self.assertIn("global/.claude/" + iwl.src_rel(name), pc.PATHS, name + " is copied by the installer but the check does not watch it")
        self.assertIn("global/.claude/scripts/install_wall_lock.py", pc.PATHS)

    def test_a_pin_that_is_not_on_main_is_refused(self):
        # a commit of an unmerged branch or a fork that sits after the newest change would compare "ahead" of it
        fetch = fake({INSTALLER: (B, NEW)}, {(B, C): "ahead"}, on_main=False)
        ok, msg = pc.check(fetch, REPO, "main", C)
        self.assertFalse(ok)
        self.assertIn("not a commit on main", msg)

    def test_a_failed_lookup_is_a_refusal_not_a_pass(self):
        def broken(url):
            raise pc.LookupFailed(url)
        ok, msg = pc.check(broken, REPO, "main", A)
        self.assertFalse(ok)
        self.assertIn("could not check the pin", msg)

    def test_an_answer_with_no_status_is_a_refusal(self):
        fetch = fake({INSTALLER: (B, NEW)}, {(B, A): "weird"})
        self.assertFalse(pc.check(fetch, REPO, "main", A)[0])

    def test_no_listed_file_on_main_is_a_refusal(self):
        ok, msg = pc.check(fake({}), REPO, "main", A)
        self.assertFalse(ok)

    def test_a_pin_that_is_not_a_full_commit_id_is_refused_before_any_lookup(self):
        self.assertEqual(pc.main(["--pin", "2739884"]), 1)


if __name__ == "__main__":
    unittest.main()

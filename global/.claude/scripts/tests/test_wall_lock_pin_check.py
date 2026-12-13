"""wall_lock_pin_check.py: a stale pin is refused, a current one passes, and a newer commit that touches none of the installer's files does not refuse.

Every commit here is made up; a fake fetch stands in for GitHub."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import wall_lock_pin_check as pc  # noqa: E402

A = "a" * 40   # an old commit that touched the installer
B = "b" * 40   # a newer commit that touched the installer
C = "c" * 40   # a newest commit that touched none of its files
REPO = "o/r"


def fake(touch, compare=None):
    """touch: {path: (sha, date)} for the paths a commit touched; compare: {(base, head): status}."""
    calls = []

    def fetch(url):
        calls.append(url)
        if "/commits?" in url:
            path = url.split("path=")[1].split("&")[0]
            return [{"sha": touch[path][0], "commit": {"committer": {"date": touch[path][1]}}}] if path in touch else []
        if "/compare/" in url:
            base, head = url.split("/compare/")[1].split("...")
            return {"status": compare[(base, head)]}
        raise AssertionError(url)
    fetch.calls = calls
    return fetch


INSTALLER = pc.PATHS[0]
MERGE_GATE = pc.PATHS[-1]


class PinCheck(unittest.TestCase):
    def test_a_pin_equal_to_the_newest_change_passes(self):
        ok, msg = pc.check(fake({INSTALLER: (B, "2026-12-13T10:00:00Z")}), REPO, "main", B)
        self.assertTrue(ok, msg)
        self.assertIn("PIN CHECK ok", msg)

    def test_a_pin_after_the_newest_change_passes(self):
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")}, {(B, C): "ahead"})
        ok, msg = pc.check(fetch, REPO, "main", C)
        self.assertTrue(ok, msg)

    def test_an_older_pin_is_refused_with_both_commits_and_the_re_pin_line(self):
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")}, {(B, A): "behind"})
        ok, msg = pc.check(fetch, REPO, "main", A)
        self.assertFalse(ok)
        self.assertIn(A[:7], msg)
        self.assertIn(B[:7], msg)
        self.assertIn("re-pin: sed -i 's/^c=.*/c=%s/'" % B, msg)
        self.assertIn("Nothing was changed", msg)

    def test_a_diverged_pin_is_refused(self):
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")}, {(B, A): "diverged"})
        self.assertFalse(pc.check(fetch, REPO, "main", A)[0])

    def test_a_newer_main_commit_that_touches_none_of_the_files_does_not_refuse(self):
        # main's tip is C, which touches nothing listed; the newest listed change is B and the pin is B
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")})
        self.assertTrue(pc.check(fetch, REPO, "main", B)[0])
        self.assertFalse([u for u in fetch.calls if C in u], "the unrelated tip is never looked at")

    def test_the_newest_of_several_files_is_the_one_compared(self):
        touch = {INSTALLER: (A, "2026-12-01T10:00:00Z"), MERGE_GATE: (B, "2026-12-13T10:00:00Z")}
        fetch = fake(touch, {(B, A): "behind"})
        ok, msg = pc.check(fetch, REPO, "main", A)
        self.assertFalse(ok)
        self.assertIn(B[:7], msg)

    def test_every_listed_file_is_asked_about(self):
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")})
        pc.check(fetch, REPO, "main", B)
        asked = [u.split("path=")[1].split("&")[0] for u in fetch.calls if "/commits?" in u]
        self.assertEqual(sorted(asked), sorted(pc.PATHS))

    def test_a_failed_lookup_is_a_refusal_not_a_pass(self):
        def broken(url):
            raise pc.LookupFailed(url)
        ok, msg = pc.check(broken, REPO, "main", A)
        self.assertFalse(ok)
        self.assertIn("could not read GitHub", msg)

    def test_an_answer_with_no_status_is_a_refusal(self):
        fetch = fake({INSTALLER: (B, "2026-12-13T10:00:00Z")}, {(B, A): "weird"})
        self.assertFalse(pc.check(fetch, REPO, "main", A)[0])

    def test_no_listed_file_on_main_is_a_refusal(self):
        ok, msg = pc.check(fake({}), REPO, "main", A)
        self.assertFalse(ok)

    def test_a_pin_that_is_not_a_full_commit_id_is_refused_before_any_lookup(self):
        self.assertEqual(pc.main(["--pin", "2739884"]), 1)


if __name__ == "__main__":
    unittest.main()

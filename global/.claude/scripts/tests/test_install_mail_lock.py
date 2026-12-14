"""install_mail_lock.py: the sudo installer that makes the mail token's folder an empty root-owned 0700 placeholder. Everything that touches the machine is a
fake System here, so nothing is created and no root is needed; the owner and home are made up."""

import io
import os
import pwd
import stat
import sys
import unittest
from collections import namedtuple
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import install_mail_lock as iml  # noqa: E402

PW = namedtuple("PW", "pw_name pw_uid pw_gid pw_dir")
OWNER = PW("madeupowner", 4242, 4242, "/home/madeupowner")
FOLDER = os.path.join(OWNER.pw_dir, iml.REL)


def st(mode, uid=0, kind=stat.S_IFDIR):
    return os.stat_result((kind | mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))


class Fake:
    """A system with at most one folder at FOLDER."""

    def __init__(self, state=None, euid=0, proof=(0, "DENIED"), listing=(), parent_is_file=False):
        self.state, self.root, self.proof, self.listing, self.parent_is_file = state, euid, proof, list(listing), parent_is_file
        self.calls = []

    def lstat(self, path):
        if path == FOLDER:
            if self.state is None:
                raise FileNotFoundError(path)
            return self.state
        if self.parent_is_file:
            return st(0o644, kind=stat.S_IFREG)
        raise FileNotFoundError(path)

    def listdir(self, path):
        return list(self.listing)

    def euid(self):
        return self.root

    def make_locked_folder(self, home, uid, gid):
        self.calls.append(("make", home, uid, gid))
        self.state = st(0o700, 0)

    def chattr(self, flag, path):
        self.calls.append(("chattr", flag, path))
        return True

    def lsattr_immutable(self, path):
        return True

    def rmdir(self, path):
        self.calls.append(("rmdir", path))
        self.state = None

    def as_owner(self, owner, code, arg):
        self.calls.append(("as_owner", owner, arg))
        return self.proof


def run(system, *argv):
    out = io.StringIO()
    with mock.patch.object(pwd, "getpwnam", lambda n: OWNER if n == OWNER.pw_name else (_ for _ in ()).throw(KeyError(n))), redirect_stdout(out):
        code = iml.main(["--owner", OWNER.pw_name, *argv], system=system)
    return code, out.getvalue()


class Check(unittest.TestCase):
    def test_no_folder_is_ready_and_changes_nothing(self):
        s = Fake(euid=1000)
        code, out = run(s)
        self.assertEqual(code, 0)
        self.assertIn("MAIL LOCK ready", out)
        self.assertEqual(s.calls, [])

    def test_the_placeholder_is_installed(self):
        code, out = run(Fake(st(0o700, 0), euid=1000))
        self.assertEqual(code, 0)
        self.assertIn("MAIL LOCK installed", out)

    def test_a_folder_holding_files_is_left_alone_and_reported(self):
        for state, listing in ((st(0o700, OWNER.pw_uid), ["token.json"]), (st(0o700, 0), ["token.json"]), (st(0o755, 0), []), (st(0o700, OWNER.pw_uid), [])):
            s = Fake(state, euid=1000, listing=listing)
            code, out = run(s)
            self.assertEqual(code, 1, (state, listing))
            self.assertIn("MAIL LOCK problem", out)
            self.assertEqual(s.calls, [])

    def test_a_plain_file_in_the_way_is_a_problem(self):
        code, out = run(Fake(st(0o600, OWNER.pw_uid, stat.S_IFREG), euid=1000))
        self.assertEqual(code, 1)
        self.assertIn("MAIL LOCK problem", out)

    def test_a_parent_that_is_a_file_is_a_problem(self):
        code, out = run(Fake(euid=1000, parent_is_file=True))
        self.assertEqual(code, 1)
        self.assertIn("is not a folder", out)

    def test_root_as_owner_is_refused(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = iml.main(["--owner", "root"], system=Fake(euid=1000))
        self.assertEqual(code, 1)
        self.assertIn("owner is root", out.getvalue())


class Apply(unittest.TestCase):
    def test_a_proof_that_cannot_run_takes_the_placeholder_back(self):
        s = Fake()

        def broken(owner, code, arg):
            raise OSError("runuser missing")
        s.as_owner = broken
        code, out = run(s, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("taken back", out)
        self.assertIsNone(s.state)

    def test_apply_needs_root(self):
        s = Fake(euid=1000)
        code, out = run(s, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("need root", out)
        self.assertEqual(s.calls, [])

    def test_apply_makes_the_folder_marks_it_and_proves_the_refusal(self):
        s = Fake()
        code, out = run(s, "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("MAIL LOCK OK locked; immutable mark on", out)
        self.assertEqual([c[0] for c in s.calls], ["make", "chattr", "as_owner"])
        self.assertEqual(s.calls[0][2:], (OWNER.pw_uid, OWNER.pw_gid))
        self.assertEqual(s.calls[1], ("chattr", "+i", FOLDER))

    def test_no_immutable_skips_the_mark(self):
        s = Fake()
        code, out = run(s, "--apply", "--no-immutable")
        self.assertEqual(code, 0)
        self.assertIn("not available here", out)
        self.assertNotIn("chattr", [c[0] for c in s.calls])

    def test_a_kernel_that_does_not_refuse_the_owner_undoes_the_install(self):
        s = Fake(proof=(1, "LISTED"))
        code, out = run(s, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("MAIL LOCK FAILED the kernel did not refuse the owner (LISTED) after undoing itself", out)
        self.assertIsNone(s.state)
        self.assertIn(("rmdir", FOLDER), s.calls)

    def test_a_second_apply_has_nothing_to_do(self):
        s = Fake(st(0o700, 0))
        code, out = run(s, "--apply")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)
        self.assertEqual(s.calls, [])

    def test_a_real_token_folder_is_never_touched_by_apply(self):
        s = Fake(st(0o700, OWNER.pw_uid), listing=["client.json", "token.json"])
        code, out = run(s, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("MAIL LOCK FAILED", out)
        self.assertEqual(s.calls, [])


class Undo(unittest.TestCase):
    def test_undo_removes_only_the_placeholder(self):
        s = Fake(st(0o700, 0))
        code, out = run(s, "--undo")
        self.assertEqual(code, 0)
        self.assertIn("MAIL LOCK UNDONE removed the placeholder", out)
        self.assertEqual(s.calls, [("chattr", "-i", FOLDER), ("rmdir", FOLDER)])

    def test_undo_leaves_a_real_folder_alone(self):
        s = Fake(st(0o700, OWNER.pw_uid), listing=["token.json"])
        code, out = run(s, "--undo")
        self.assertEqual(code, 1)
        self.assertEqual(s.calls, [])

    def test_undo_with_no_folder_has_nothing_to_do(self):
        code, out = run(Fake(), "--undo")
        self.assertEqual(code, 0)
        self.assertIn("nothing to undo", out)

    def test_apply_and_undo_together_are_refused(self):
        s = Fake()
        code, out = run(s, "--apply", "--undo")
        self.assertEqual(code, 1)
        self.assertEqual(s.calls, [])


if __name__ == "__main__":
    unittest.main()

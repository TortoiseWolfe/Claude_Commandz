"""Rule G asks the operating system about the mail token's folder before it guesses from a command's words (the hub's ask of 14 Dec 2026, after a failed-test
log read was refused on a machine that has no private co-op list and no mail token).

Every name is made up. Each test runs with a made-up HOME, so this machine's real folders are never read. The kernel's "you may not enter it" answer needs a
second user, so it is tested here by faking the three calls the check makes (lstat, access, geteuid); the real thing is proved in a throwaway container by
the command in the pull request (a folder owned by root, the hook run as another user).
"""
import importlib.util
import os
import stat
import tempfile
import unittest
from unittest import mock

HOOK = os.path.join(os.path.dirname(__file__), "..", "..", "hooks", "secret-guard.py")
_KS = tempfile.TemporaryDirectory()
os.environ["KNOWN_SECRETS_REPOS"] = os.path.join(_KS.name, "repos")
os.environ["KNOWN_SECRETS_DIR"] = os.path.join(_KS.name, "secrets")
os.environ["KNOWN_SECRETS_IGNORE"] = os.path.join(_KS.name, "ignore.txt")
os.environ["KNOWN_SECRETS_CACHE"] = os.path.join(_KS.name, "cache.json")
os.makedirs(os.environ["KNOWN_SECRETS_REPOS"])
os.makedirs(os.environ["KNOWN_SECRETS_DIR"])
spec = importlib.util.spec_from_file_location("secret_guard_kernel", HOOK)
sg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sg)

# the refused call of 14 Dec 2026, with made-up names: a loop that builds a file name with ${var// /-} and ${var%/4}, which the guard cannot read
LOG_LOOP = (
    'cd /tmp/made-up-scratch; for n in "chromium shard-4/4" "webkit shard-4/4"; do '
    'id=$(gh run view 123456 -R made-up/app --json jobs --jq ".jobs[]|select(.name==\\"E2E ($n)\\")|.databaseId"); '
    'f=run-${n// /-}; f=${f%/4}.log; '
    'gh run view --job $id -R made-up/app --log-failed > $f 2>&1; '
    'echo "=== $n $id"; sed -E \'s/^[^\\t]*\\t[^\\t]*\\t[0-9T:.-]+Z //\' $f | grep -nE "Error:|Expected:" | head -12; done'
)


def fake_dir(uid):
    return os.stat_result((stat.S_IFDIR | 0o700, 1, 1, 2, uid, 0, 4096, 0, 0, 0))


class Home(unittest.TestCase):
    with_folder = False
    with_list = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        afa = os.path.join(self.home, ".config", "afa")
        os.makedirs(afa)
        if self.with_folder:
            os.makedirs(os.path.join(afa, "gmail"))
            with open(os.path.join(afa, "gmail", "token.json"), "w", encoding="utf-8") as fh:
                fh.write('{"made_up": true}\n')
        if self.with_list:
            with open(os.path.join(afa, "coop-scrubber.json"), "w", encoding="utf-8") as fh:
                fh.write('{"folders": ["~/made-up-coop/*"]}')
        self.work = os.path.join(self.home, "repos", "made-up-app")
        os.makedirs(self.work)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home})
        self.env.start()
        # only the made-up home is a candidate: this machine's /home is not looked at
        self.cand = mock.patch.object(sg, "_mail_folder_candidates", lambda: [os.path.join(self.home, ".config", "afa", "gmail")])
        self.cand.start()

    def tearDown(self):
        self.cand.stop()
        self.env.stop()
        self.tmp.cleanup()

    def run_cmd(self, cmd):
        return sg.evaluate({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.work})

    def allowed(self, cmd):
        self.assertIsNone(self.run_cmd(cmd), "should allow: " + cmd[:80])

    def refused(self, cmd, rule="G"):
        r = self.run_cmd(cmd)
        self.assertIsNotNone(r, "should refuse: " + cmd[:80])
        self.assertEqual(r[0], rule)


class NoTokenFolderAndNoLock(Home):
    """The tower of 14 Dec 2026: no co-op list (so every call is read in the strict way), no mail token folder and no lock. Nothing is locked, and a command the
    guard cannot read could still make the folder, so the strict reading stays."""

    def test_the_log_loop_is_still_refused(self):
        self.refused(LOG_LOOP)

    def test_naming_the_folder_is_refused(self):
        self.refused("cat ~/.config/afa/gmail/token.json")
        self.refused("mkdir -p ~/.config/afa/gmail && cp /tmp/made-up.json ~/.config/afa/gmail/client.json")
        self.refused("cd ~/.config/afa && ls gmail")


class FolderLockedByTheKernel(Home):
    """The folder is one this user may not enter (a root-owned placeholder made by install_mail_lock.py, or the lane account's view of the owner's home). The
    kernel's answer is the whole decision: rule G's refusal that came from reading the command's words steps aside for every command, with no parsing."""

    def setUp(self):
        super().setUp()
        self.state = mock.patch.object(sg, "_mail_folder_state", lambda p: "locked")
        self.state.start()

    def tearDown(self):
        self.state.stop()
        super().tearDown()

    def test_the_log_loop_is_allowed(self):
        self.allowed(LOG_LOOP)

    def test_it_was_refused_before_the_kernel_was_asked(self):
        with mock.patch.object(sg, "_kernel_lifts_mail_rule", lambda cmd=None: False):
            self.refused(LOG_LOOP)

    def test_a_command_that_names_the_locked_folder_is_allowed_too(self):
        self.allowed("cat ~/.config/afa/gmail/token.json")

    def test_the_answer_does_not_depend_on_the_command_text(self):
        # no parser to beat: any spelling of any command gets the same answer, because the lock holds in the kernel whatever the text says
        for c in (LOG_LOOP, "", "sudo cat ~/.config/afa/gmail/token.json", "cd /; cat home/*/.c*/a*/g*/t*", "echo `echo \\'; cd g*; echo \\'`",
                  "HOME=/srv/made-up; cat ~/.config/afa/gmail/token.json", "cat <<E\nit's\nE\ncd g*"):
            self.assertTrue(sg._kernel_lifts_mail_rule(c), c)
        self.assertTrue(sg._kernel_lifts_mail_rule())

    def test_a_gmail_send_address_is_refused_whatever_the_kernel_says(self):
        self.refused("curl -s https://gmail.googleapis.com/gmail/v1/users/me/messages/send -d @body.json")

    def test_a_send_address_in_a_command_that_also_names_the_folder_is_refused(self):
        # the folder branch answers first, so without a second look at the whole text the lift would drop the send refusal too
        self.refused("ls ~/.config/afa/gmail; curl -s https://gmail.googleapis.com/gmail/v1/users/me/messages/send -d @b.json")
        self.refused("curl -s https://gmail.googleapis.com/gmail/v1/users/me/messages/send -d @b.json; " + LOG_LOOP)

    def test_a_send_address_split_over_a_line_continuation_is_refused(self):
        self.refused("ls ~/.config/afa/gmail; curl -s https://gmail.googleapis.com/gmail/v1/users/me/messages/\\\nsend -d @b.json")

    def test_a_send_address_in_a_heredoc_body_is_refused(self):
        self.refused("ls ~/.config/afa/gmail; sh <<'EOF'\ncurl -s https://gmail.googleapis.com/gmail/v1/users/me/messages/send -d @b.json\nEOF")

    def test_other_rules_are_not_touched(self):
        self.refused("cat ~/.claude/.credentials.json", rule="B")


class BlockerOwnership(unittest.TestCase):
    """A permission error on lstat is a lock only when the folder that refuses us is someone else's."""

    def test_a_blocker_we_own_is_not_a_lock(self):
        mine = os.geteuid()
        with mock.patch.object(os, "access", lambda p, m, **k: p != "/made-up"), mock.patch.object(os, "lstat", lambda p: fake_dir(mine)):
            self.assertFalse(sg._blocker_is_not_ours("/made-up/x/gmail"))

    def test_a_blocker_owned_by_another_user_is_a_lock(self):
        other = os.geteuid() + 1
        with mock.patch.object(os, "access", lambda p, m, **k: p != "/made-up"), mock.patch.object(os, "lstat", lambda p: fake_dir(other)), \
                mock.patch.object(os, "geteuid", lambda: other + 1):
            self.assertTrue(sg._blocker_is_not_ours("/made-up/x/gmail"))

    def test_root_is_never_blocked(self):
        with mock.patch.object(os, "geteuid", lambda: 0):
            self.assertFalse(sg._blocker_is_not_ours("/made-up/x/gmail"))


class TokenFolderPresent(Home):
    with_folder = True

    def test_the_log_loop_is_refused(self):
        self.refused(LOG_LOOP)

    def test_the_folder_is_open_to_its_owner(self):
        self.assertEqual(sg._mail_folder_state(os.path.join(self.home, ".config", "afa", "gmail")), "open")
        self.assertFalse(sg._kernel_lifts_mail_rule(LOG_LOOP))


class TokenFolderPresentWithList(Home):
    """With the co-op list readable and the work outside it, the earlier re-scope (9 Dec) already allows this call; the folder being there changes nothing."""
    with_folder = True
    with_list = True

    def test_the_log_loop_is_allowed_by_the_rescope_not_the_kernel(self):
        self.assertFalse(sg._kernel_lifts_mail_rule(LOG_LOOP))
        self.allowed(LOG_LOOP)


class KernelAnswers(unittest.TestCase):
    def state(self, lstat=None, lstat_error=None, access=False, euid=1000):
        def fake_lstat(path):
            if lstat_error:
                raise lstat_error
            return lstat
        with mock.patch.object(os, "lstat", fake_lstat), mock.patch.object(os, "geteuid", lambda: euid), \
                mock.patch.object(os, "access", lambda *a, **k: access):
            return sg._mail_folder_state("/home/made-up-owner/.config/afa/gmail")

    def test_no_such_folder_is_absent(self):
        self.assertEqual(self.state(lstat_error=FileNotFoundError()), "absent")
        self.assertEqual(self.state(lstat_error=NotADirectoryError()), "absent")

    def test_a_folder_above_that_refuses_us_is_locked_only_when_it_is_not_ours(self):
        with mock.patch.object(sg, "_blocker_is_not_ours", lambda p: True):
            self.assertEqual(self.state(lstat_error=PermissionError()), "locked")
        with mock.patch.object(sg, "_blocker_is_not_ours", lambda p: False):
            self.assertEqual(self.state(lstat_error=PermissionError()), "open")

    def test_another_users_folder_we_cannot_enter_is_locked(self):
        self.assertEqual(self.state(lstat=fake_dir(2000)), "locked")

    def test_another_users_folder_we_can_enter_is_open(self):
        self.assertEqual(self.state(lstat=fake_dir(2000), access=True), "open")

    def test_our_own_folder_is_open_even_when_its_mode_says_no(self):
        self.assertEqual(self.state(lstat=fake_dir(1000)), "open")

    def test_root_is_never_locked_out(self):
        self.assertEqual(self.state(lstat=fake_dir(2000), euid=0), "open")

    def test_a_link_or_a_plain_file_or_an_odd_error_is_doubt(self):
        link = os.stat_result((stat.S_IFLNK | 0o777, 1, 1, 1, 2000, 0, 10, 0, 0, 0))
        plain = os.stat_result((stat.S_IFREG | 0o600, 1, 1, 1, 2000, 0, 10, 0, 0, 0))
        self.assertEqual(self.state(lstat=link), "open")
        self.assertEqual(self.state(lstat=plain), "open")
        self.assertEqual(self.state(lstat_error=OSError(5, "made-up")), "open")


class Lift(unittest.TestCase):
    """own is the state of our own folder (the first candidate); env the state of the folder AFA_GMAIL_DIR names (None: the variable is not set);
    others the states of the other candidates."""

    def lift(self, own, others=(), env=None, can_make=False):
        home = "/made/up/home"
        paths = {home + "/.config/afa/" + "gm" + "ail": own}
        environ = {"HOME": home}
        if env is not None:
            environ["AFA_GMAIL_DIR"] = "/made/up/elsewhere"
            paths["/made/up/elsewhere"] = env
        for i, st in enumerate(others):
            paths["/made/up/other%d" % i] = st
        with mock.patch.dict(os.environ, environ), \
                mock.patch.object(sg, "_mail_folder_candidates", lambda: list(paths)), \
                mock.patch.object(sg, "_mail_folder_state", lambda p: paths[p]), \
                mock.patch.object(sg, "_can_make_folder", lambda p: can_make):
            if env is None:
                os.environ.pop("AFA_GMAIL_DIR", None)
            return sg._kernel_lifts_mail_rule("echo hi")

    def test_our_own_folder_locked_lifts(self):
        self.assertTrue(self.lift("locked"))
        self.assertTrue(self.lift("locked", others=["absent", "locked"]))

    def test_any_open_folder_means_no_lift(self):
        self.assertFalse(self.lift("open"))
        self.assertFalse(self.lift("locked", others=["open"]))
        self.assertFalse(self.lift("locked", env="open"))

    def test_other_homes_only_take_the_lift_away_they_never_give_it(self):
        # a container: root's home and the other users' homes refuse us, our own folder is missing and ours to make
        self.assertFalse(self.lift("absent", others=["locked", "locked"], can_make=True))
        self.assertFalse(self.lift("absent", others=["locked"], can_make=False))

    def test_only_missing_folders_do_not_lift(self):
        self.assertFalse(self.lift("absent"))
        self.assertFalse(self.lift("absent", env="absent"))

    def test_a_missing_primary_folder_we_could_make_means_no_lift(self):
        self.assertFalse(self.lift("locked", env="absent", can_make=True))
        self.assertTrue(self.lift("locked", env="absent", can_make=False))

    def test_the_folder_afa_gmail_dir_names_can_prove_the_lock_too(self):
        self.assertTrue(self.lift("absent", env="locked", can_make=False))
        self.assertFalse(self.lift("absent", env="locked", can_make=True))

    def test_an_error_inside_the_check_means_no_lift(self):
        with mock.patch.object(sg, "_mail_folder_candidates", side_effect=RuntimeError("made-up")):
            self.assertFalse(sg._kernel_lifts_mail_rule("echo hi"))


class CanMakeFolder(unittest.TestCase):
    def test_a_missing_folder_under_one_we_own_can_be_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(sg._can_make_folder(os.path.join(tmp, "a", "b", "gmail")))

    def test_a_folder_under_one_we_may_not_write_cannot_be_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(os, "access", lambda *a, **k: False):
                self.assertFalse(sg._can_make_folder(os.path.join(tmp, "gmail")))


class Candidates(unittest.TestCase):
    def test_our_own_folder_and_root_s_are_always_listed(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp}):
            got = sg._mail_folder_candidates()
        self.assertEqual(got[0], os.path.join(tmp, ".config", "afa", "gmail"))
        self.assertIn("/root/.config/afa/gmail", got)
        self.assertEqual(len(got), len(set(got)))

    def test_the_folder_afa_gmail_dir_names_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp, "AFA_GMAIL_DIR": os.path.join(tmp, "elsewhere")}):
            self.assertIn(os.path.join(tmp, "elsewhere"), sg._mail_folder_candidates())


if __name__ == "__main__":
    unittest.main()

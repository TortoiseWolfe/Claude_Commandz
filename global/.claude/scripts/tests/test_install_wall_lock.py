"""install_wall_lock.py without root (4 Dec 2026, rule-g lane): the check-only run, the settings round trip and the refusals of --apply. Temporary folders and made-up
names only. The real install (root-owned folder, an unprivileged user, the kernel's refusals, the undo) is proved in Docker by tests/run_wall_lock_docker.sh."""
import contextlib
import importlib.util
import io
import json
import os
import pwd
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GLOBAL = os.path.abspath(os.path.join(HERE, "..", ".."))  # global/.claude
spec = importlib.util.spec_from_file_location("install_wall_lock", os.path.join(HERE, "..", "install_wall_lock.py"))
iwl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iwl)

ME = pwd.getpwuid(os.getuid()).pw_name
OLD_CMD = "python3 -I /home/someone/.claude/no-ai-wall/no-ai-wall-guard.py"


def settings_text(with_old=True, indent=2, ascii_=False, nl="\n"):
    pre = [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /home/someone/.claude/hooks/other-guard.py"}]}]
    if with_old:
        pre.append({"hooks": [{"type": "command", "command": OLD_CMD, "timeout": 10}]})
    return json.dumps({"note": "café", "hooks": {"PreToolUse": pre}}, indent=indent, ensure_ascii=ascii_) + nl


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test-install-wall-lock.")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude", "no-ai-wall"))
        self.settings = os.path.join(self.home, ".claude", "settings.json")
        self.lib = os.path.join(self.tmp, "lib", "afa-wall")
        self.managed = os.path.join(self.tmp, "etc", "claude-code", "managed-settings.json")
        self.write_settings(settings_text())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_settings(self, text):
        with open(self.settings, "w", encoding="utf-8") as fh:
            fh.write(text)

    def args(self, *extra):
        return ["--from-dir", GLOBAL, "--home", self.home, "--user", ME, "--lib-dir", self.lib, "--managed", self.managed, "--backup-root", os.path.join(self.tmp, "backups"),
                "--owner-uid", str(os.getuid()), "--owner-gid", str(os.getgid())] + list(extra)

    def run_main(self, *extra, argv=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = iwl.main(argv if argv is not None else self.args(*extra))
        lines = out.getvalue().splitlines()
        return rc, lines

    def make_lib_like_commit(self):
        os.makedirs(self.lib)
        for name, data in iwl.read_sources(self.ns()).items():
            with open(os.path.join(self.lib, name), "wb") as fh:
                fh.write(data)

    def ns(self):
        class A:
            from_dir = GLOBAL
            repo = None
            commit = None
        return A()

    def write_managed(self, cfg):
        os.makedirs(os.path.dirname(self.managed), exist_ok=True)
        with open(self.managed, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(cfg, indent=2) + "\n")


class RoundtripStyle(unittest.TestCase):
    def test_each_style_is_recognised(self):
        for indent in (2, 4):
            for ascii_ in (False, True):
                for nl in ("\n", ""):
                    self.assertEqual(iwl.roundtrip_style(settings_text(indent=indent, ascii_=ascii_, nl=nl)), (indent, ascii_, nl))

    def test_odd_text_gives_none(self):
        self.assertIsNone(iwl.roundtrip_style('{"a":1}'))  # compact, not one of the styles
        self.assertIsNone(iwl.roundtrip_style("{ not json"))
        self.assertIsNone(iwl.roundtrip_style(json.dumps({"a": 1}, indent=3) + "\n"))
        self.assertIsNone(iwl.roundtrip_style(json.dumps({"b": 1, "a": 2}, indent=2, sort_keys=True).replace("\n", "\r\n") + "\n"))


class WithoutOldEntry(unittest.TestCase):
    def test_only_the_wall_hook_goes_and_empty_groups_are_dropped(self):
        cfg, n = iwl.without_old_entry(json.loads(settings_text()))
        self.assertEqual(n, 1)
        pre = cfg["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 1)
        self.assertIn("other-guard.py", pre[0]["hooks"][0]["command"])

    def test_a_group_with_other_hooks_keeps_them(self):
        cfg = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": OLD_CMD}, {"type": "command", "command": "python3 keep-me.py"}]}]}}
        cfg, n = iwl.without_old_entry(cfg)
        self.assertEqual(n, 1)
        self.assertEqual([h["command"] for h in cfg["hooks"]["PreToolUse"][0]["hooks"]], ["python3 keep-me.py"])

    def test_nothing_to_take_out(self):
        cfg, n = iwl.without_old_entry(json.loads(settings_text(with_old=False)))
        self.assertEqual(n, 0)
        self.assertEqual(len(cfg["hooks"]["PreToolUse"]), 1)

    def test_no_hooks_at_all(self):
        self.assertEqual(iwl.without_old_entry({"a": 1}), ({"a": 1}, 0))

    def test_the_new_location_is_not_taken_out(self):
        cfg = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": iwl.hook_command("/usr/local/lib/afa-wall")}]}]}}
        self.assertEqual(iwl.without_old_entry(cfg)[1], 0)


class ManagedHasEntry(Fixture):
    def test_missing_file_and_bad_json(self):
        self.assertFalse(iwl.managed_has_entry(self.managed, self.lib))
        os.makedirs(os.path.dirname(self.managed))
        with open(self.managed, "w") as fh:
            fh.write("{ nope")
        self.assertFalse(iwl.managed_has_entry(self.managed, self.lib))

    def test_entry_present_and_absent(self):
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}})
        self.assertTrue(iwl.managed_has_entry(self.managed, self.lib))
        self.write_managed({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 other.py"}]}]}})
        self.assertFalse(iwl.managed_has_entry(self.managed, self.lib))


class CheckOnly(Fixture):
    def test_ready_when_nothing_is_installed(self):
        rc, lines = self.run_main()
        self.assertEqual(rc, 0)
        self.assertEqual(lines[-1], "LOCK CHECK ready dir")
        self.assertTrue(any("absent" in l for l in lines))
        self.assertTrue(os.path.isfile(self.settings) and not os.path.exists(self.lib) and not os.path.exists(self.managed), "check-only changes nothing")

    def test_check_only_reports_the_old_entry_and_folder(self):
        _, lines = self.run_main()
        joined = "\n".join(lines)
        self.assertIn("has the old wall hook entry (it will be taken out)", joined)
        self.assertIn("is there (it will move to the backup folder)", joined)

    def test_installed_when_everything_is_in_place(self):
        self.make_lib_like_commit()
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}})
        self.write_settings(settings_text(with_old=False))
        shutil.rmtree(os.path.join(self.home, ".claude", "no-ai-wall"))
        rc, lines = self.run_main()
        self.assertEqual((rc, lines[-1]), (0, "LOCK CHECK installed dir"))

    def test_installed_needs_the_old_folder_gone(self):
        self.make_lib_like_commit()
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}})
        self.write_settings(settings_text(with_old=False))
        self.assertEqual(self.run_main()[1][-1], "LOCK CHECK ready dir")

    def test_a_lib_folder_that_differs_is_ready_not_installed(self):
        self.make_lib_like_commit()
        with open(os.path.join(self.lib, "no_ai_wall.py"), "ab") as fh:
            fh.write(b"# changed\n")
        rc, lines = self.run_main()
        self.assertEqual((rc, lines[-1]), (0, "LOCK CHECK ready dir"))
        self.assertIn("differs from the commit", "\n".join(lines))

    def test_an_extra_file_in_the_lib_folder_is_ready_not_installed(self):
        self.make_lib_like_commit()
        with open(os.path.join(self.lib, "extra.py"), "w") as fh:
            fh.write("x")
        self.assertEqual(self.run_main()[1][-1], "LOCK CHECK ready dir")

    def test_unreadable_settings_is_a_problem(self):
        os.unlink(self.settings)
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("LOCK CHECK problem:", lines[-1])
        self.assertIn("cannot be read", lines[-1])

    def test_settings_that_do_not_round_trip_is_a_problem(self):
        self.write_settings('{"hooks":{"PreToolUse":[]}}')
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("byte for byte", lines[-1])

    def test_bad_managed_json_is_a_problem(self):
        os.makedirs(os.path.dirname(self.managed))
        with open(self.managed, "w") as fh:
            fh.write("{ nope")
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("is not valid JSON", lines[-1])

    def test_a_managed_file_that_is_not_an_object_is_a_problem(self):
        os.makedirs(os.path.dirname(self.managed))
        with open(self.managed, "w") as fh:
            fh.write("[1, 2]")
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("is not a JSON object", lines[-1])

    def test_a_managed_file_with_hooks_that_cannot_be_merged_is_a_problem(self):
        for bad in ({"hooks": []}, {"hooks": {"PreToolUse": "x"}}):
            self.write_managed(bad)
            rc, lines = self.run_main()
            self.assertEqual(rc, 1, bad)
            self.assertIn("cannot merge into", lines[-1])
        self.write_managed({"hooks": {"PostToolUse": []}})
        self.assertEqual(self.run_main()[0], 0)

    def test_no_commit_and_no_dir(self):
        rc, lines = self.run_main(argv=["--user", ME, "--home", self.home])
        self.assertEqual(rc, 1)
        self.assertIn("name the commit with --commit", lines[-1])
        self.assertIn("nothing has been changed", lines[-1])

    def test_unknown_user(self):
        rc, lines = self.run_main(argv=["--from-dir", GLOBAL, "--user", "no-such-user-xyz"])
        self.assertEqual(rc, 1)
        self.assertIn("no such user", lines[-1])

    def test_a_file_missing_from_the_source_names_it(self):
        src = os.path.join(self.tmp, "src")
        shutil.copytree(os.path.join(GLOBAL, "no-ai-wall"), os.path.join(src, "no-ai-wall"))
        os.makedirs(os.path.join(src, "hooks"))
        shutil.copy2(os.path.join(GLOBAL, "hooks", "secret_resolve.py"), os.path.join(src, "hooks"))
        os.unlink(os.path.join(src, "no-ai-wall", "wall_cleanup.py"))
        rc, lines = self.run_main(argv=self.args()[2:] + ["--from-dir", src])
        self.assertEqual(rc, 1)
        self.assertIn("no-ai-wall/wall_cleanup.py is not in", lines[-1])
        self.assertIn("nothing has been changed", lines[-1])

    def test_a_source_that_does_not_compile(self):
        src = os.path.join(self.tmp, "src")
        shutil.copytree(os.path.join(GLOBAL, "no-ai-wall"), os.path.join(src, "no-ai-wall"))
        os.makedirs(os.path.join(src, "hooks"))
        shutil.copy2(os.path.join(GLOBAL, "hooks", "secret_resolve.py"), os.path.join(src, "hooks"))
        with open(os.path.join(src, "no-ai-wall", "no_ai_wall.py"), "w") as fh:
            fh.write("def broken(:\n")
        rc, lines = self.run_main(argv=self.args()[2:] + ["--from-dir", src])
        self.assertEqual(rc, 1)
        self.assertIn("no_ai_wall.py does not compile", lines[-1])


class ApplyRefusals(Fixture):
    """--apply as someone who is not the lock's owner changes nothing."""

    def snapshot(self):
        with open(self.settings, "rb") as fh:
            return fh.read(), os.path.exists(self.lib), os.path.exists(self.managed), os.path.isdir(os.path.join(self.home, ".claude", "no-ai-wall")), os.path.exists(os.path.join(self.home, ".claude", "state"))

    def test_apply_as_a_non_owner_changes_nothing(self):
        before = self.snapshot()
        argv = self.args("--apply")
        argv[argv.index("--owner-uid") + 1] = str(os.getuid() + 12345)
        rc, lines = self.run_main(argv=argv)
        self.assertEqual(rc, 1)
        self.assertIn("must run as the owner of the lock", lines[-1])
        self.assertIn("nothing has been changed", lines[-1])
        self.assertEqual(self.snapshot(), before)

    def test_apply_with_a_problem_changes_nothing(self):
        self.write_settings('{"hooks":{"PreToolUse":[]}}')
        before = self.snapshot()
        rc, lines = self.run_main("--apply")
        self.assertEqual(rc, 1)
        self.assertIn("nothing has been changed", lines[-1])
        self.assertEqual(self.snapshot(), before)

    def test_apply_with_a_missing_source_file_changes_nothing(self):
        before = self.snapshot()
        rc, lines = self.run_main(argv=["--from-dir", os.path.join(self.tmp, "empty"), "--home", self.home, "--user", ME, "--lib-dir", self.lib, "--managed", self.managed, "--apply"])
        self.assertEqual(rc, 1)
        self.assertIn("nothing has been changed", lines[-1])
        self.assertEqual(self.snapshot(), before)

    def test_apply_with_a_non_object_managed_file_refuses_before_changing_anything(self):
        os.makedirs(os.path.dirname(self.managed))
        with open(self.managed, "w") as fh:
            fh.write("[1, 2]")
        argv = self.args("--apply")
        # as root, --user ME is root, which --apply refuses first; either refusal changes nothing
        before = self.snapshot()
        rc, lines = self.run_main(argv=argv)
        self.assertEqual(rc, 1)
        self.assertIn("nothing has been changed", lines[-1])
        self.assertEqual(self.snapshot(), before)


class ApplyRollbackAndLinks(Fixture):
    """The undo runs on a failed proof, and the installer, which runs as root, never follows a link in the user's folder (blind review, 4 Dec 2026)."""

    def user_args(self, *extra):
        # as root the "user" must be someone else (--apply refuses to lock a wall against root); as anyone else it is that same person
        user = "nobody" if os.getuid() == 0 else ME
        return self.args("--apply", "--user", user, *extra)

    def tree(self):
        out = {}
        for base, _dirs, files in os.walk(self.home):
            for f in files:
                p = os.path.join(base, f)
                out[os.path.relpath(p, self.home)] = open(p, "rb").read()
        return out, os.path.exists(self.lib), os.path.exists(self.managed)

    def test_a_failed_proof_runs_the_undo_and_puts_everything_back(self):
        with open(os.path.join(self.home, ".claude", "no-ai-wall", "old.py"), "w") as fh:
            fh.write("old wall file\n")
        before = self.tree()
        real = iwl.prove

        def failing(args, sources):
            # the new layout is really in place when the proof runs: the undo has something to undo
            self.assertTrue(os.path.isdir(self.lib))
            self.assertTrue(os.path.exists(self.managed))
            raise iwl.Stop("made-up proof failure")
        iwl.prove = failing
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
                iwl.main(self.user_args())
        finally:
            iwl.prove = real
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("WALL LOCK FAILED made-up proof failure after undoing itself", out.getvalue().splitlines()[-1])
        self.assertEqual(self.tree(), before)
        # the backup and its undo script are root's folder and file, owner-only, and not under the user's home
        bks = os.listdir(os.path.join(self.tmp, "backups"))
        self.assertEqual(len(bks), 1)
        undo = os.path.join(self.tmp, "backups", bks[0], "undo.sh")
        self.assertEqual(os.stat(undo).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.dirname(undo)).st_mode & 0o777, 0o700)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "state")))

    def test_a_symlinked_settings_file_is_refused_before_anything_changes(self):
        real = os.path.join(self.tmp, "elsewhere.json")
        os.rename(self.settings, real)
        os.symlink(real, self.settings)
        rc, lines = self.run_main(argv=self.user_args())
        self.assertEqual(rc, 1)
        self.assertIn("symlink", lines[-1])
        self.assertIn("nothing has been changed", lines[-1])
        self.assertFalse(os.path.exists(self.lib))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "backups")))

    def test_a_symlinked_old_wall_folder_is_refused(self):
        folder = os.path.join(self.home, ".claude", "no-ai-wall")
        os.rmdir(folder)
        os.symlink(self.tmp, folder)
        rc, lines = self.run_main(argv=self.user_args())
        self.assertEqual(rc, 1)
        self.assertIn("symlink", lines[-1])
        self.assertFalse(os.path.exists(self.lib))

    def test_a_backup_root_others_can_write_is_refused(self):
        root = os.path.join(self.tmp, "backups")
        os.makedirs(root)
        os.chmod(root, 0o777)
        with self.assertRaises(iwl.Stop):
            iwl.apply(self.parse(self.user_args()), iwl.read_sources(self.ns()))
        self.assertFalse(os.path.exists(self.lib))

    def test_a_symlinked_backup_root_is_refused(self):
        os.symlink(self.tmp, os.path.join(self.tmp, "backups"))
        with self.assertRaises(iwl.Stop):
            iwl.apply(self.parse(self.user_args()), iwl.read_sources(self.ns()))
        self.assertFalse(os.path.exists(self.lib))

    def parse(self, argv):
        """The namespace main() builds, for calling apply() directly."""
        import argparse
        captured = {}
        orig = iwl.apply

        def grab(args, sources):
            captured["args"] = args
        iwl.apply = grab
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                iwl.main(argv)
        finally:
            iwl.apply = orig
        return captured["args"]


class GitSources(unittest.TestCase):
    """The five files are read from a commit and every object on the way is hashed again (blind review, 4 Dec 2026: a rewritten loose object or a replace ref
    would otherwise come through as the named commit's text)."""

    def setUp(self):
        import subprocess
        self.subprocess = subprocess
        self.tmp = tempfile.mkdtemp(prefix="test-wall-git.")
        self.repo = os.path.join(self.tmp, "repo")
        for name in iwl.WALL_FILES:
            dest = os.path.join(self.repo, "global", ".claude", iwl.src_rel(name))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy(os.path.join(GLOBAL, iwl.src_rel(name)), dest)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "made up")
        self.sha = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *a):
        env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        return self.subprocess.run(["git", "-C", self.repo] + list(a), capture_output=True, text=True, check=True, env=env).stdout

    def args(self, sha=None):
        class A:
            from_dir = None
            repo = self.repo
            commit = sha or self.sha
            home = self.tmp
            user_uid, user_gid = os.getuid(), os.getgid()
        return A()

    def test_every_file_comes_out_equal_to_the_source(self):
        got = iwl.read_sources(self.args())
        for name in iwl.WALL_FILES:
            with open(os.path.join(GLOBAL, iwl.src_rel(name)), "rb") as fh:
                self.assertEqual(got[name], fh.read())

    def test_an_abbreviated_commit_is_refused(self):
        with self.assertRaises(iwl.Stop) as cm:
            iwl.read_sources(self.args(self.sha[:10]))
        self.assertIn("40-character", str(cm.exception))

    def test_an_unknown_commit_is_refused(self):
        with self.assertRaises(iwl.Stop):
            iwl.read_sources(self.args("0" * 40))

    def test_a_loose_object_rewritten_by_hand_is_refused(self):
        blob = self.git("rev-parse", "HEAD:global/.claude/no-ai-wall/no_ai_wall.py").strip()
        path = os.path.join(self.repo, ".git", "objects", blob[:2], blob[2:])
        import zlib
        data = b"# a session wrote this instead\n"
        os.chmod(path, 0o644)
        with open(path, "wb") as fh:
            fh.write(zlib.compress(b"blob %d\0" % len(data) + data))
        with self.assertRaises(iwl.Stop) as cm:
            iwl.read_sources(self.args())
        self.assertIn("does not match its own name", str(cm.exception))

    def test_a_replace_ref_is_not_followed(self):
        blob = self.git("rev-parse", "HEAD:global/.claude/no-ai-wall/no_ai_wall.py").strip()
        other = self.subprocess.run(["git", "-C", self.repo, "hash-object", "-w", "--stdin"], input=b"# replaced\n", capture_output=True, check=True).stdout.decode().strip()
        self.git("replace", blob, other)
        got = iwl.read_sources(self.args())
        with open(os.path.join(GLOBAL, "no-ai-wall", "no_ai_wall.py"), "rb") as fh:
            self.assertEqual(got["no_ai_wall.py"], fh.read())


class Helpers(unittest.TestCase):
    def test_hook_command_names_the_locked_copy(self):
        # the interpreter is an absolute path: a bare python3 is found through the user's PATH (blind review, 4 Dec 2026)
        self.assertEqual(iwl.hook_command("/usr/local/lib/afa-wall"), "/usr/bin/python3 -I /usr/local/lib/afa-wall/no-ai-wall-guard.py")
        self.assertEqual(iwl.hook_command("/x/lib", "/opt/py"), "/opt/py -I /x/lib/no-ai-wall-guard.py")

    def test_the_resolver_is_read_from_hooks_and_the_rest_from_the_wall_folder(self):
        self.assertEqual(iwl.src_rel("secret_resolve.py"), "hooks/secret_resolve.py")
        for name in iwl.WALL_FILES:
            if name != "secret_resolve.py":
                self.assertEqual(iwl.src_rel(name), "no-ai-wall/" + name)

    def test_the_five_files_are_the_five_the_wall_expects(self):
        wall = importlib.util.spec_from_file_location("no_ai_wall_for_names", os.path.join(GLOBAL, "no-ai-wall", "no_ai_wall.py"))
        mod = importlib.util.module_from_spec(wall)
        wall.loader.exec_module(mod)
        self.assertEqual(sorted(iwl.WALL_FILES), sorted(mod._WALL_FILES))

    def test_make_undo_puts_everything_back(self):
        tmp = tempfile.mkdtemp(prefix="test-undo.")
        try:
            class A:
                lib_dir, managed, home = "/x/lib", "/x/etc/managed.json", "/x/home"
                user_uid, user_gid = os.getuid(), os.getgid()
                owner_uid, owner_gid = os.getuid(), os.getgid()
            path = iwl.make_undo(tmp, A, True, True, True, True)
            text = open(path).read()
            self.assertIn("rm -rf /x/lib /x/lib.new", text)
            self.assertIn("mv %s/lib-before /x/lib" % tmp, text)
            self.assertIn("cp -p %s/managed-settings.before.json /x/etc/managed.json" % tmp, text)
            # root only reads the backup; everything inside the user's home is written by the ordinary user (setpriv), so a link swapped in
            # while undo runs as root can only make the user change the user's own files, and mv -T replaces a link instead of writing through it
            who = "setpriv --reuid=%d --regid=%d --clear-groups" % (os.getuid(), os.getgid())
            self.assertIn('if [ "$(id -u)" = 0 ]; then AS="%s"; fi' % who, text)
            self.assertIn("$AS sh -c", text)
            self.assertIn("< %s/settings.before.json" % tmp, text)
            self.assertIn("mv -fT", text)
            self.assertIn("/x/home/.claude/settings.json", text)
            self.assertIn("tar -C %s -cf - no-ai-wall-before | $AS" % tmp, text)
            self.assertIn("/x/home/.claude/no-ai-wall", text)
            for line in text.splitlines():
                if "/x/home/" in line:
                    self.assertIn("$AS", line)     # no line touches the home as root
                    self.assertNotIn("chown", line)
                    self.assertFalse(line.startswith(("cp ", "rm ", "mv ", "chown ")))
            self.assertTrue(os.access(path, os.X_OK))
            # root's script: nobody but its owner can read or change it
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o700)
            path2 = iwl.make_undo(tmp, A, False, False, False, True)
            text2 = open(path2).read()
            self.assertIn("rm -f /x/etc/managed.json", text2)
            self.assertNotIn("lib-before", text2)
            self.assertNotIn("no-ai-wall-before", text2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

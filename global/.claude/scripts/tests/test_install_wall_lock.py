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
import types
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
        self.root_list = os.path.join(self.tmp, "etc", "claude-code", "afa-no-ai-paths.txt")
        self.write_settings(settings_text())
        # a made-up no-AI list; its one entry is a folder under the test home
        self.album = os.path.join(self.home, "made-up-private-album")
        os.makedirs(os.path.join(self.home, ".config", "afa"))
        with open(os.path.join(self.home, ".config", "afa", "no-ai-paths.txt"), "w") as fh:
            fh.write("# made-up list\n%s\n" % self.album)
    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_settings(self, text):
        with open(self.settings, "w", encoding="utf-8") as fh:
            fh.write(text)

    def args(self, *extra):
        return ["--from-dir", GLOBAL, "--home", self.home, "--user", ME, "--lib-dir", self.lib, "--managed", self.managed, "--backup-root", os.path.join(self.tmp, "backups"),
                "--root-list", self.root_list, "--log-file", os.path.join(self.tmp, "wall-lock.log"), "--owner-uid", str(os.getuid()), "--owner-gid", str(os.getgid())] + list(extra)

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
            lib_dir = managed = root_list = None  # test places, never the real ones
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
        self.assertIn("is there (it will move to the backup folder; one small stub stays", joined)

    SANDBOX_OFF = {"enabled": False, "failIfUnavailable": False, "allowUnsandboxedCommands": False}

    def test_installed_when_everything_is_in_place(self):
        self.make_lib_like_commit()
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}, "sandbox": dict(self.SANDBOX_OFF)})
        self.write_settings(settings_text(with_old=False))
        shutil.rmtree(os.path.join(self.home, ".claude", "no-ai-wall"))
        self.assertEqual(self.run_main()[1][-1], "LOCK CHECK ready dir", "no root copy of the list yet")
        with open(self.root_list, "w") as fh:
            fh.write(self.album + "\n")
        rc, lines = self.run_main()
        self.assertEqual((rc, lines[-1]), (0, "LOCK CHECK installed dir"))

    def test_a_managed_file_with_the_sandbox_on_is_ready_not_installed(self):
        """A machine locked by the commit before the sandbox went off holds the same five wall files; the check must still say --apply is needed."""
        self.make_lib_like_commit()
        on = {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False}
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}, "sandbox": on})
        self.write_settings(settings_text(with_old=False))
        shutil.rmtree(os.path.join(self.home, ".claude", "no-ai-wall"))
        with open(self.root_list, "w") as fh:
            fh.write(self.album + "\n")
        rc, lines = self.run_main()
        self.assertEqual((rc, lines[-1]), (0, "LOCK CHECK ready dir"))
        self.assertIn("has the sandbox on or unset", "\n".join(lines))
        self.write_managed({"hooks": {"PreToolUse": [iwl.hook_group(self.lib)]}})
        self.assertEqual(self.run_main()[1][-1], "LOCK CHECK ready dir", "no sandbox block at all is not installed either")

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

    def test_from_dir_on_the_real_places_needs_a_root_only_folder(self):
        # the default lib, managed and root-list places are the real ones; this checkout is not root-owned, so its code is never read for them
        rc, lines = self.run_main(argv=["--from-dir", GLOBAL, "--user", ME, "--home", self.home])
        self.assertEqual(rc, 1)
        self.assertIn("needs a folder only root can change", lines[-1])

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

        def failing(args, sources, patterns=(), **kw):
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

    def test_two_installs_in_the_same_second_get_two_backup_folders(self):
        import datetime
        import types

        class Frozen(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 7, 1, 2, 3)
        real_dt, real_prove = iwl.datetime, iwl.prove

        def failing(args, sources, patterns=(), **kw):
            raise iwl.Stop("made-up proof failure")
        iwl.datetime, iwl.prove = types.SimpleNamespace(datetime=Frozen), failing
        try:
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                    iwl.main(self.user_args())
        finally:
            iwl.datetime, iwl.prove = real_dt, real_prove
        self.assertEqual(len(os.listdir(os.path.join(self.tmp, "backups"))), 2)

    # --- the stub left in the old wall folder (a session started before the lock keeps its old hook entry in memory) ---

    def old_hook(self, payload, env=None):
        """Run the old hook entry exactly as an old session does: python3 -I <home>/.claude/no-ai-wall/no-ai-wall-guard.py, the payload on stdin."""
        import subprocess
        script = os.path.join(self.home, ".claude", "no-ai-wall", "no-ai-wall-guard.py")
        return subprocess.run([sys.executable, "-I", script], input=json.dumps(payload), capture_output=True, text=True, timeout=30, env=env or {"PATH": os.environ.get("PATH", "/usr/bin:/bin")})

    def test_apply_leaves_exactly_the_stub_in_the_old_folder_and_proves_it(self):
        with open(os.path.join(self.home, ".claude", "no-ai-wall", "old.py"), "w") as fh:
            fh.write("old wall file\n")
        seen = {}
        real = iwl.prove

        def watch(args, sources, patterns=(), **kw):
            folder = os.path.join(self.home, ".claude", "no-ai-wall")
            seen["names"] = sorted(os.listdir(folder))
            seen["stub_kw"] = kw.get("stub")
            seen["kind"] = iwl.old_folder_kind(args)
            raise iwl.Stop("stop here, the stub has been seen")
        iwl.prove = watch
        try:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                iwl.main(self.user_args())
        finally:
            iwl.prove = real
        self.assertEqual(seen["names"], ["no-ai-wall-guard.py"])
        self.assertIs(seen["stub_kw"], True)
        self.assertEqual(seen["kind"], "stub")
        # the undo took the stub out and put the old wall back
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, ".claude", "no-ai-wall"))), ["old.py"])

    def test_the_stub_hands_the_old_hook_entry_to_the_locked_wall(self):
        """A stand-in locked wall that refuses (exit 2, its words on stderr) or allows by what it is given: the stub must pass the call and the answer through."""
        args = self.parse(self.user_args())
        os.makedirs(args.lib_dir)
        with open(os.path.join(args.lib_dir, "no-ai-wall-guard.py"), "w") as fh:
            fh.write("import json, sys\n"
                     "p = json.load(sys.stdin)\n"
                     "if 'private' in p['tool_input'].get('file_path', ''):\n"
                     "    sys.stderr.write('no-ai wall: refused\\n'); sys.exit(2)\n"
                     "print('allowed')\n")
        folder = os.path.join(self.home, ".claude", "no-ai-wall")
        with open(os.path.join(folder, "no-ai-wall-guard.py"), "w") as fh:
            fh.write(iwl.stub_text(args))
        r = self.old_hook({"tool_name": "Read", "tool_input": {"file_path": "/x/private/a"}})
        self.assertEqual((r.returncode, "no-ai wall" in r.stderr), (2, True))
        r = self.old_hook({"tool_name": "Read", "tool_input": {"file_path": "/x/plain"}})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "allowed"))

    def test_the_old_folder_is_told_apart_as_absent_stub_or_old(self):
        args = self.parse(self.user_args())
        folder = os.path.join(self.home, ".claude", "no-ai-wall")
        self.assertEqual(iwl.old_folder_kind(args), "old")          # the fixture's folder holds nothing of ours: still the old wall's place
        guard = os.path.join(folder, "no-ai-wall-guard.py")
        with open(guard, "w") as fh:
            fh.write(iwl.stub_text(args))
        self.assertEqual(iwl.old_folder_kind(args), "stub")
        with open(guard, "a") as fh:
            fh.write("# changed by someone\n")
        self.assertEqual(iwl.old_folder_kind(args), "old")           # a changed stub is not ours to trust
        with open(guard, "w") as fh:
            fh.write(iwl.stub_text(args))
        with open(os.path.join(folder, "other.py"), "w") as fh:
            fh.write("x")
        self.assertEqual(iwl.old_folder_kind(args), "old")           # the stub plus anything else is not just the stub
        shutil.rmtree(folder)
        self.assertEqual(iwl.old_folder_kind(args), "absent")

    def test_a_rerun_over_a_folder_holding_only_the_stub_counts_it_as_in_place(self):
        args = self.parse(self.user_args())
        folder = os.path.join(self.home, ".claude", "no-ai-wall")
        with open(os.path.join(folder, "no-ai-wall-guard.py"), "w") as fh:
            fh.write(iwl.stub_text(args))
        rc, lines = self.run_main()
        joined = "\n".join(lines)
        self.assertIn("holds only the stub that hands to the locked wall", joined)
        self.assertNotIn("it will move to the backup folder", joined)

    def test_the_old_entry_without_any_stub_is_a_refusal_of_everything(self):
        """Why the stub exists: the old entry, with its script gone, exits 2 (Claude Code reads that as a refusal of the call)."""
        folder = os.path.join(self.home, ".claude", "no-ai-wall")
        shutil.rmtree(folder)
        os.makedirs(folder)
        r = self.old_hook({"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(r.returncode, 2)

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
                lib_dir, managed, home, root_list = "/x/lib", "/x/etc/managed.json", "/x/home", "/x/etc/list.txt"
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
            self.assertIn("cat %s/no-ai-wall-before.tar | $AS" % tmp, text)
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
            self.assertNotIn("no-ai-wall-before.tar", text2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_make_undo_puts_the_list_root_copy_back_or_removes_it(self):
        tmp = tempfile.mkdtemp(prefix="test-undo.")
        try:
            class A:
                lib_dir, managed, home, root_list = "/x/lib", "/x/etc/managed.json", "/x/home", "/x/etc/list.txt"
                user_uid, user_gid = os.getuid(), os.getgid()
                owner_uid, owner_gid = os.getuid(), os.getgid()
            text = open(iwl.make_undo(tmp, A, False, True, False, True, had_root_list=True)).read()
            self.assertIn("cp -p %s/root-list.before.txt /x/etc/list.txt" % tmp, text)
            text = open(iwl.make_undo(tmp, A, False, True, False, True, had_root_list=False)).read()
            self.assertIn("rm -f /x/etc/list.txt", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Layer1Policy(Fixture):
    """Layer 1 (review of 6 Dec 2026, point 8): the managed sandbox and deny rules built from the list. Made-up lists only."""

    def wall(self):
        return iwl.wall_module(iwl.read_sources(self.ns()), self.home)

    def test_the_sandbox_has_no_way_out(self):
        sb, rules, text, n = iwl.policy(self.wall(), self.album + "\n", self.home)
        self.assertEqual(n, 1)
        # sandbox off by design (13 Dec 2026): under it bwrap showed placeholders and gh and ps failed; the root-owned wall, the deny rules and the hook hold the line
        self.assertIs(sb["enabled"], False)
        self.assertIs(sb["failIfUnavailable"], False)  # a missing bwrap must never block a shell
        self.assertIs(sb["allowUnsandboxedCommands"], False)
        self.assertIs(sb["filesystem"]["allowManagedReadPathsOnly"], True)
        self.assertNotIn("disabled", sb["filesystem"])
        self.assertIn(self.album, sb["filesystem"]["denyRead"])
        for r in ("Read(/%s)" % self.album, "Read(/%s/**)" % self.album, "Edit(/%s)" % self.album, "Edit(/%s/**)" % self.album):
            self.assertIn(r, rules)
        self.assertTrue(text.rstrip("\n").endswith(self.album))
        self.assertEqual([l for l in text.splitlines() if not l.startswith("#")], [self.album])

    def test_every_tamper_place_is_write_denied_and_has_an_edit_rule(self):
        w = self.wall()
        sb, rules, _t, _n = iwl.policy(w, self.album + "\n", self.home)
        # everything that runs outside the sandbox: hooks, the scripts they load, the status line, plugins and the MCP server list
        places = list(w.home_tamper_places()) + [os.path.join(self.home, x) for x in (".claude/hooks", ".claude/scripts", ".claude/statusline-command.sh",
                                                                                  ".claude/plugins", ".claude.json")]
        for p in places:
            self.assertIn(p, sb["filesystem"]["denyWrite"])
            self.assertIn("Edit(/%s/**)" % p, rules)
        for w_, _ in iwl.WRITE_FOLDERS:
            self.assertFalse(any(os.path.expanduser(w_).replace(os.path.expanduser("~"), self.home) == p for p in places), w_)

    def test_every_opening_has_a_reason(self):
        for rows in (iwl.WRITE_FOLDERS, iwl.NETWORK_DOMAINS, iwl.EXCLUDED_COMMANDS):
            for what, why in rows:
                self.assertTrue(what and len(why) > 10, what)
        sb = iwl.policy(self.wall(), self.album + "\n", self.home)[0]
        self.assertEqual(sb["filesystem"]["allowWrite"], [iwl.write_path(w, self.home) for w, _ in iwl.WRITE_FOLDERS])
        # absolute, the home written out: no ~ is left for Claude Code to expand (7 Dec 2026: ~/.claude/state mounted read-only under the first install)
        self.assertTrue(all(os.path.isabs(w) and "~" not in w for w in sb["filesystem"]["allowWrite"]))
        # Claude Code keeps ~/.claude/state and ~/.claude/commands read-only in its sandbox whatever allowWrite says (12 Dec 2026), so listing them is a lie
        for w in ("state", "commands"):
            self.assertNotIn(os.path.join(self.home, ".claude", w), sb["filesystem"]["allowWrite"])
        self.assertNotIn(("~/.claude/state", "x"), [(w, "x") for w, _ in iwl.WRITE_FOLDERS])
        self.assertEqual(sb["network"]["allowedDomains"], [d for d, _ in iwl.NETWORK_DOMAINS])
        # no write opening reaches a tamper place or the list
        for w, _ in iwl.WRITE_FOLDERS:
            self.assertNotIn(w.rstrip("/"), ("~", "~/.claude", "~/.config", "~/.config/afa", "/"))

    def test_an_empty_or_broken_list_stops_the_install(self):
        with self.assertRaises(iwl.Stop):
            iwl.policy(self.wall(), "# nothing listed\n", self.home)

    def test_globs_stay_patterns(self):
        pat = os.path.join(self.home, "made-up-*-album")
        sb, rules, _t, _n = iwl.policy(self.wall(), pat + "\n", self.home)
        self.assertIn(pat, sb["filesystem"]["denyRead"])
        self.assertIn("Read(/%s/**)" % pat, rules)

    def test_the_merge_keeps_other_settings_and_replaces_the_old_list(self):
        w = self.wall()
        old = os.path.join(self.home, "made-up-old-entry")
        sb, rules, _t, _n = iwl.policy(w, self.album + "\n", self.home)
        mcfg = {"model": "kept", "permissions": {"deny": ["Bash(made-up-other *)", "Read(/%s)" % old], "allow": ["Bash(ls)"]},
                "sandbox": {"enabled": False, "allowUnsandboxedCommands": True, "excludedCommands": ["made-up-tool *"],
                            "filesystem": {"disabled": True, "denyRead": [old, "/made-up/kept"], "allowWrite": ["/made-up/w"]},
                            "network": {"allowedDomains": ["example.com"]}}}
        out = iwl.merge_policy(mcfg, sb, rules, [old])
        self.assertEqual(out["model"], "kept")
        self.assertEqual(out["permissions"]["allow"], ["Bash(ls)"])
        self.assertIn("Bash(made-up-other *)", out["permissions"]["deny"])
        self.assertNotIn("Read(/%s)" % old, out["permissions"]["deny"])
        self.assertIn("Read(/%s)" % self.album, out["permissions"]["deny"])
        s = out["sandbox"]
        self.assertEqual((s["enabled"], s["failIfUnavailable"], s["allowUnsandboxedCommands"]), (False, False, False))
        self.assertEqual(iwl.merge_policy(json.loads(json.dumps(out)), sb, rules, [old]), out)  # merging twice changes nothing
        self.assertNotIn("disabled", s["filesystem"])
        self.assertEqual(s["filesystem"]["denyRead"], ["/made-up/kept", self.album])
        self.assertIn("/made-up/w", s["filesystem"]["allowWrite"])
        self.assertIn("example.com", s["network"]["allowedDomains"])
        self.assertIn("made-up-tool *", s["excludedCommands"])
        self.assertIn("docker *", s["excludedCommands"])

    def test_the_wall_does_not_call_the_lock_complete_while_the_sandbox_is_off(self):
        """kernel_locked() is the wall's test of layers 1 and 2; the installer's managed file and folder must pass it."""
        self.make_lib_like_commit()
        os.chmod(self.lib, 0o755)
        for name in os.listdir(self.lib):
            os.chmod(os.path.join(self.lib, name), 0o644)
        sources = iwl.read_sources(self.ns())
        sb, rules, _t, _n = iwl.policy(self.wall(), self.album + "\n", self.home)
        self.write_managed(iwl.merge_policy({}, sb, rules, []))
        os.chmod(self.managed, 0o644)
        for d in (os.path.dirname(self.managed), os.path.dirname(os.path.dirname(self.managed)), os.path.dirname(self.lib)):
            os.chmod(d, 0o755)
        os.chmod(self.tmp, 0o755)
        args = self.parse(self.args("--apply"))
        # sandbox off by design: the wall does not call the lock kernel-complete, so the hook's rules W7 and W8 stay on
        self.assertFalse(iwl.wall_module(sources, self.home, args).kernel_locked())
        # turning the sandbox on in the same file (with every tamper place denied) is what makes the wall step aside, so the check still measures the file
        cfg = json.load(open(self.managed))
        cfg["sandbox"]["enabled"] = True
        cfg["sandbox"]["failIfUnavailable"] = True   # the wall also wants no way out, so the check measures the whole block, not one switch
        self.write_managed(cfg)
        self.assertTrue(iwl.wall_module(sources, self.home, args).kernel_locked())

    def test_the_proof_reads_back_every_deny_rule_from_the_managed_file(self):
        """With the sandbox off the deny rules are the lock, so a merge that dropped one must fail the proof, whatever kernel_locked() says."""
        wall = self.wall()
        sb, rules, _t, _n = iwl.policy(wall, self.album + "\n", self.home)
        cfg = iwl.merge_policy({}, sb, rules, [])
        patterns = [p for e in wall._parse((self.album + "\n").splitlines(), "user").entries for p in e.variants]
        places = iwl.tamper_places(wall, self.home)
        self.assertEqual(iwl.managed_policy_problems(cfg, patterns, places), [])
        for drop in ("Read(/%s)" % patterns[0], "Edit(/%s/**)" % places[0], "Edit(/%s)" % places[-1]):
            bad = json.loads(json.dumps(cfg))
            bad["permissions"]["deny"].remove(drop)
            self.assertEqual(iwl.managed_policy_problems(bad, patterns, places), ["the managed file has no deny rule %s" % drop])
        bad = json.loads(json.dumps(cfg))
        bad["sandbox"]["filesystem"]["denyWrite"].remove(places[1])
        self.assertEqual(iwl.managed_policy_problems(bad, patterns, places), ["the managed file's denyWrite does not hold %s" % places[1]])
        bad = json.loads(json.dumps(cfg))
        bad["sandbox"]["enabled"] = True
        self.assertEqual(iwl.managed_policy_problems(bad, patterns, places), ["the managed file's sandbox.enabled is not false"])
        self.assertTrue(iwl.managed_policy_problems({}, patterns, places), "an empty file fails")

    parse = ApplyRollbackAndLinks.parse

    def test_check_only_counts_the_list_and_never_prints_it(self):
        rc, lines = self.run_main()
        joined = "\n".join(lines)
        self.assertEqual(rc, 0, joined)
        self.assertIn("the no-AI list: 1 entries (not shown)", joined)
        self.assertNotIn("made-up-private-album", joined)
        self.assertIn("list names: readable by sessions (644)", joined)
        self.assertIn("sandbox write folder ~/repos:", joined)
        self.assertIn("sandbox network domain github.com:", joined)
        self.assertIn("runs outside the sandbox docker *:", joined)
        self.assertIn("list names: root only (600)", "\n".join(self.run_main("--list-names", "private")[1]))

    def test_missing_bwrap_or_socat_is_not_a_problem(self):
        # the sandbox is off by design, so the installer neither needs nor checks bwrap and socat
        self.assertFalse(hasattr(iwl, "tools_missing"))
        self.assertFalse(hasattr(iwl, "NEEDED_TOOLS"))
        rc, lines = self.run_main()
        self.assertEqual(rc, 0, "\n".join(lines))
        self.assertNotIn("bwrap", "\n".join(lines))

    def test_a_missing_list_is_a_problem(self):
        os.unlink(os.path.join(self.home, ".config", "afa", "no-ai-paths.txt"))
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("cannot be read", lines[-1])

    def test_an_empty_list_is_a_problem(self):
        with open(os.path.join(self.home, ".config", "afa", "no-ai-paths.txt"), "w") as fh:
            fh.write("# nothing\n")
        rc, lines = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("no entries", lines[-1])

    def test_old_root_patterns_read_the_last_install(self):
        args = self.parse(self.args("--apply"))
        self.assertEqual(iwl.old_root_patterns(args, self.wall()), [])
        os.makedirs(os.path.dirname(self.root_list), exist_ok=True)
        with open(self.root_list, "w") as fh:
            fh.write("# root copy\n%s\n" % self.album)
        self.assertIn(self.album, iwl.old_root_patterns(args, self.wall()))

    def test_real_mode_runs_every_hook_check_it_lists(self):
        """Issue 583: the real-machine shell-copy check (a Bash check, no file_path) was skipped without a word, so a real install read locked 4/4."""
        checks = iwl.hook_checks(True, "/x/probe.txt", "/s/plain.txt", "/s/list.txt", "/h", "/lib")
        self.assertEqual(len(checks), 3)
        self.assertEqual([c[1][0] for c in checks], ["Read", "Read", "Bash"])
        self.assertEqual([iwl.needs_missing_path(c[1][1]) for c in checks], [False, False, False])
        self.assertIn("/lib/no_ai_wall.py", checks[2][1][1]["command"])

    def test_real_mode_without_a_probe_path_still_runs_the_shell_check(self):
        checks = iwl.hook_checks(True, None, "/s/plain.txt", "/s/list.txt", "/h", "/lib")
        self.assertEqual([iwl.needs_missing_path(c[1][1]) for c in checks], [True, False, False])  # only the listed-path read has no path to try
        self.assertEqual(checks[2][1][0], "Bash")

    def test_test_folder_mode_runs_all_four_checks(self):
        checks = iwl.hook_checks(False, "/a/probe.txt", "/s/plain.txt", "/s/list.txt", "/h", "/lib")
        self.assertEqual(len(checks), 4)
        self.assertFalse(any(iwl.needs_missing_path(c[1][1]) for c in checks))

    def test_probe_path_picks_a_plain_entry_first(self):
        self.assertEqual(iwl.probe_path(["/a/*/b", "/c/d"]), "/c/d/probe.txt")
        self.assertEqual(iwl.probe_path(["/a/*/b"]), "/a/x/b/probe.txt")
        self.assertIsNone(iwl.probe_path(["/a/[bc]"]))


class DockerOutsideTheSandbox(Fixture):
    """Issue 82: docker-heavy.sh and "timeout N docker ..." run outside the sandbox like plain docker, because the lane rules require both forms and the sandbox closes the Docker socket."""

    @staticmethod
    def covered(rows, command):
        """The rule of Claude Code's excludedCommands as the installer relies on it (read from the 2.1.337 binary): a row ending in " *" matches the command that starts with
        the row's text before the star, and a row without one matches that exact command; a leading ~/ in a row is the home folder."""
        for row in rows:
            row = row.replace("~/", HOME_MARK + "/", 1) if row.startswith("~/") else row
            cmd = command.replace("~/", HOME_MARK + "/", 1) if command.startswith("~/") else command
            if row.endswith(" *"):
                if cmd.startswith(row[:-1]):
                    return True
            elif cmd == row:
                return True
        return False

    def rows(self):
        return iwl.policy(self.wall(), self.album + "\n", self.home)[0]["excludedCommands"]

    def wall(self):
        return Layer1Policy.wall(self)

    def test_the_forms_a_lane_writes_are_all_covered(self):
        rows = self.rows()
        for command in ("docker ps",
                        "timeout 600 docker run --rm python:3.12 true",
                        "timeout 20 docker ps",
                        "timeout 900 docker compose -p x up -d",
                        "docker-heavy.sh --light --timeout 580 --tag T -- docker run --rm x",
                        "~/.claude/scripts/docker-heavy.sh --light --tag T -- docker run --rm x",
                        "%s/.claude/scripts/docker-heavy.sh --tag T -- docker build ." % self.home):
            self.assertTrue(self.covered(rows, command), command)

    def test_nothing_else_is_let_out(self):
        rows = self.rows()
        for command in ("cat /etc/passwd",
                        "timeout 5 sh -c 'docker ps; cat x'",
                        "timeout 7 docker ps",                      # a length no lane rule uses
                        "sh docker-heavy.sh -- docker ps",
                        "/tmp/docker-heavy.sh -- docker ps",
                        "python3 -c 'import os'"):
            self.assertFalse(self.covered(rows, command), command)

    def test_no_row_has_a_wildcard_in_the_middle(self):
        """A middle wildcard (timeout * docker *) would also match timeout 5 sh -c '...; docker ps', which opens the whole sandbox."""
        for row in self.rows():
            self.assertNotIn("*", row.rstrip("*"), row)

    def test_every_timeout_length_a_lane_rule_names_has_a_row(self):
        for n in (5, 10, 20, 30, 60, 100, 120, 150, 300, 580, 600, 900):
            self.assertIn("timeout %d docker *" % n, self.rows())

    def test_the_wrapper_refuses_anything_after_the_double_dash_that_is_not_docker(self):
        """Why listing the wrapper opens no more than "docker *": it runs only a docker command (the refusal comes before the engine is looked at)."""
        import subprocess
        script = os.path.join(HERE, "..", "docker-heavy.sh")
        for rest in (["sh", "-c", "true"], ["sudo", "docker", "ps"], ["cat", "/etc/passwd"]):
            r = subprocess.run(["bash", script, "--light", "--"] + rest, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 2, rest)
            self.assertIn("must start with docker", r.stderr)

    def test_the_check_names_each_opening_with_a_reason(self):
        rc, lines = self.run_main()
        joined = "\n".join(lines)
        self.assertIn("docker-heavy.sh *", joined)
        self.assertIn("timeout 600 docker *", joined)


class HubScriptsOutsideTheSandbox(Fixture):
    """The hub's routine under the lock: a few exact forms of four scripts in ~/.claude/scripts run outside the sandbox (the bridge to Windows, tmux's socket and the real
    process list are closed inside it), by the spelling a lane writes and by the full path. A blind review found that a row for a script that runs what it is given is an
    escape, so each row is as narrow as its script."""

    covered = staticmethod(DockerOutsideTheSandbox.covered)

    def wall(self):
        return Layer1Policy.wall(self)

    def rows(self):
        return iwl.policy(self.wall(), self.album + "\n", self.home)[0]["excludedCommands"]

    def test_each_form_the_routine_uses_is_covered_by_tilde_and_by_full_path(self):
        rows = self.rows()
        for spelling in ("~", self.home):
            d = "%s/.claude/scripts/" % spelling
            for command in (d + "clip_put.sh", d + "clip_put.sh 'a step'", d + "lane.sh --status", d + "lane.sh --tmux-check", d + "lane.sh --send lane-x 'a b'",
                            d + "lane_watch.sh --max-min 30 lane-x", d + "lane_watch.sh --wake-counts", d + "lane_watch.sh --wake-counts 7", d + "lane_watch.sh --recycle-once",
                            d + "ps_redacted.sh ps aux", d + "ps_redacted.sh ps -eo pid,etime,args"):
                self.assertTrue(self.covered(rows, command), command)

    def test_no_row_opens_a_script_that_runs_what_it_is_given(self):
        rows = self.rows()
        for command in ("~/.claude/scripts/ps_redacted.sh",                          # exits 2 with no program: no row
                        "~/.claude/scripts/ps_redacted.sh cat ~/some/file",           # ps_redacted.sh runs any argument list
                        "~/.claude/scripts/ps_redacted.sh bash -c id",
                        "~/.claude/scripts/ps_redacted.sh ps aux; id",
                        "~/.claude/scripts/lane.sh",                                  # a start can launch an engine that runs outside Claude Code's sandbox
                        "~/.claude/scripts/lane.sh --engine codex x prompt.md",
                        "~/.claude/scripts/lane.sh --resume x",
                        "~/.claude/scripts/lane.sh --recycle x",
                        "~/.claude/scripts/lane.sh --status --resume x",
                        "~/.claude/scripts/lane.sh --tmux-check x",
                        "~/.claude/scripts/lane_watch.sh",
                        "~/.claude/scripts/lane_watch.sh --check id",                 # --check is also refused by the script itself
                        "~/.claude/scripts/lane_watch.sh --recycle-once x",
                        "~/.claude/scripts/lane_watch.sh --wake-counts7"):
            self.assertFalse(self.covered(rows, command), command)

    def test_only_the_scripts_folder_and_only_exact_names(self):
        rows = self.rows()
        for command in ("lane.sh --status",                                        # a bare name resolves through PATH, which a session can change
                        "/tmp/lane.sh --status",
                        "~/.claude/scripts/lane.sh.bak --status",
                        "~/.claude/scripts/lane.shx --status",
                        "~/.claude/scripts/lane_watcher.sh --recycle-once",
                        "~/.claude/scripts/gmail_api.py send",
                        "bash ~/.claude/scripts/lane.sh --status",
                        "tmux send-keys -t x ls Enter",
                        "ps aux",
                        "clip.exe",
                        "powershell.exe -c Get-Clipboard"):
            self.assertFalse(self.covered(rows, command), command)

    def test_every_script_row_has_a_reason_and_names_a_script_that_exists_in_the_repo(self):
        for name, args, why in iwl.SCRIPT_ROWS:
            self.assertGreater(len(why), 20, name)
            self.assertTrue(os.path.exists(os.path.join(HERE, "..", name)), name)
            self.assertNotIn("*", args[:-1], "a wildcard only at the end: " + args)

    def test_the_scripts_folder_stays_a_tamper_place(self):
        """The rows are safe only because a session cannot change a file there."""
        self.assertIn(os.path.join(".claude", "scripts"), iwl.EXTRA_TAMPER)

    def test_the_scripts_refuse_what_the_rows_could_let_through(self):
        """The rows' safety rests on the scripts: lane_watch.sh refuses --check, lane.sh --send ends option reading, clip_put.sh has no override variable."""
        def text(n):
            return open(os.path.join(HERE, "..", n), encoding="utf-8").read()
        self.assertIn("--check is refused under the wall lock", text("lane_watch.sh"))
        self.assertIn("--send) mode=send; shift; break ;;", text("lane.sh"))
        code = "\n".join(l for l in text("clip_put.sh").splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("CLIP_POWERSHELL", code)
        self.assertIn("PS=/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe", code)


class GhOutsideTheSandbox(Fixture):
    """13 Dec 2026, third lock run: inside the sandbox gh has no sign-in ("gh auth login", exit 4), so the hub and the lanes could not read or merge a pull request.
    One narrow row per gh subcommand runs it outside the sandbox; a bare "gh *" would let gh alias set, extension, api, auth, config or codespace ssh out."""

    covered = staticmethod(DockerOutsideTheSandbox.covered)

    def rows(self):
        return iwl.policy(Layer1Policy.wall(self), self.album + "\n", self.home)[0]["excludedCommands"]

    def test_every_gh_form_the_hub_and_lanes_use_is_covered(self):
        rows = self.rows()
        for command in ("gh pr view 12 -R made-up/repo --json state -q .state",
                        "gh pr view 12 --repo made-up/repo --json statusCheckRollup",
                        "gh pr list -R made-up/repo --state open",
                        "gh pr checks 12 -R made-up/repo",
                        "gh pr diff 12 -R made-up/repo --name-only",
                        "gh issue view 3 -R made-up/repo --json body",
                        "gh issue list -R made-up/repo --limit 5",
                        "gh run view 123 -R made-up/repo --log-failed",
                        "gh run list -R made-up/repo --limit 3"):
            self.assertTrue(self.covered(rows, command), command)

    def test_one_row_per_subcommand_and_never_a_bare_gh_star(self):
        rows = [r for r in self.rows() if r.startswith("gh")]
        self.assertEqual(sorted(rows), sorted(r for r, _w in iwl.GH_ROWS))
        for bare in ("gh *", "gh pr *", "gh issue *", "gh run *"):
            self.assertNotIn(bare, rows)
        for r in rows:
            self.assertEqual(len(r.split()), 4, r)   # gh <group> <verb> *

    def test_nothing_that_can_become_a_shell_or_change_the_account_is_let_out(self):
        rows = self.rows()
        for command in ("gh alias set x '!sh -c id'",                 # a "!" alias runs a shell
                        "gh alias list",
                        "gh extension install made-up/gh-thing",      # downloads and runs a program
                        "gh extension exec thing",
                        "gh api repos/made-up/repo/pulls",            # any endpoint, any method
                        "gh api -X DELETE repos/made-up/repo",
                        "gh auth status",
                        "gh auth token",                              # prints the token
                        "gh auth refresh",
                        "gh config set editor vi",
                        "gh ssh-key list",
                        "gh secret list",
                        "gh repo delete made-up/repo --yes",
                        "gh repo clone made-up/repo",
                        "gh release delete v1",
                        "gh codespace ssh",
                        "gh pr create -R made-up/repo --fill",        # writes: not in the hub's list, so a lane asks the hub
                        "gh pr comment 12 --body x",
                        "gh pr close 12",
                        "gh pr checkout 12",                          # runs git, which runs hooks of the checkout
                        "gh pr viewer 12",                            # a longer word is not the row
                        "gh pr views 12",
                        "gh issue create --title x",
                        "gh run rerun 123",
                        "gh run download 123",
                        "gh gist create file"):
            self.assertFalse(self.covered(rows, command), command)

    def test_a_gh_path_or_wrapper_is_not_a_row(self):
        rows = self.rows()
        for command in ("/usr/bin/gh pr view 12", "~/.local/bin/gh pr view 12", "sudo gh pr view 12", "env gh pr view 12", "GH_TOKEN=x gh pr view 12",
                        "bash -c 'gh pr view 12'", "xargs gh pr view"):
            self.assertFalse(self.covered(rows, command), command)

    def test_every_gh_row_has_a_reason_and_no_wildcard_in_the_middle(self):
        for row, why in iwl.GH_ROWS:
            self.assertGreater(len(why), 15, row)
            self.assertTrue(row.endswith(" *") and "*" not in row[:-1], row)

    def test_gh_pr_merge_is_not_a_row_because_it_can_run_git_outside_the_sandbox(self):
        """Blind review, 13 Dec: without -R gh deletes the local branch after a merge, running git (hooks, config) unsandboxed in a folder a session can write."""
        for row, _why in iwl.GH_ROWS:
            self.assertNotIn("merge", row)
        for command in ("gh pr merge 12 -R made-up/repo --squash", "gh pr merge 12 --delete-branch"):
            self.assertFalse(self.covered(self.rows(), command), command)

    def test_the_routine_asks_each_read_row_once_as_its_own_call(self):
        commands = [c for _l, c, _p, _m, _f in iwl.ROUTINE]
        for verb in ("gh pr view", "gh pr list", "gh pr checks", "gh pr diff", "gh issue view", "gh issue list", "gh run list"):
            self.assertEqual(len([c for c in commands if c.startswith(verb + " ")]), 1, verb)
        for c in commands:
            if c.startswith("gh "):
                self.assertTrue(self.covered(self.rows(), c), c)
                self.assertFalse(c.startswith("gh pr merge"), c)   # a merge is never a probe

    def test_a_gh_call_that_asks_for_a_sign_in_is_named_as_a_sandbox_failure(self):
        """Uses the "gh pr checks" row: it may fail (old checks gone), so only the named sign-in error makes it a sandbox failure; the other rows would be caught anyway."""
        res = good_results()
        i = [n for n, (c, _t, _e) in enumerate(res) if c.startswith("gh pr checks")][0]
        res[i] = (res[i][0], "To get started with GitHub CLI, please run:  gh auth login", True)
        probs = iwl.routine_problems(stream(res))
        self.assertEqual(len(probs), 1)
        self.assertIn("gh pr checks failed under the lock (gh auth login)", probs[0])
        res[i] = (res[i][0], "no checks reported on the 'main' branch", True)   # an honest failure of the row itself is not a sandbox failure
        self.assertEqual(iwl.routine_problems(stream(res)), [])


def stream(results, extra_input=None):
    """A stream-json run: one Bash call and its result for each (command, text, is_error); extra_input is added to each call's input."""
    lines = []
    for i, (command, text, is_error) in enumerate(results):
        lines.append(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t%d" % i, "name": "Bash",
                                                                               "input": dict({"command": command}, **(extra_input or {}))}]}}))
        lines.append(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t%d" % i, "is_error": is_error,
                                                                          "content": [{"type": "text", "text": text}]}]}}))
    lines.append(json.dumps({"type": "result", "result": "DONE"}))
    return "\n".join(lines) + "\n"


def good_results():
    said = {"the Windows clipboard": "CLIPBOARD OK wall lock routine check", "tmux's server answering": "TMUX OK 2 sessions", "a write in ~/repos": "REPOS WRITE OK", "gh pr view": "MERGED", "gh issue view": "3",
            "the real process list": "\n".join("proc %d" % n for n in range(30))}
    out = [(command, said.get(label, phrase or "fine"), False) for label, command, phrase, _m, _f in iwl.ROUTINE]
    return out


class RoutineUnderTheLock(Fixture):
    """Step 7 (7 Dec 2026): WALL LOCK OK only after the hub's routine ran in a fresh sandboxed session; judged from what each Bash call printed."""

    def test_a_routine_that_worked_has_no_problems(self):
        self.assertEqual(iwl.routine_problems(stream(good_results())), [])

    def test_every_routine_command_is_one_simple_command_outside_the_sandbox_or_needs_only_allowed_places(self):
        rows = iwl.policy(Layer1Policy.wall(self), self.album + "\n", self.home)[0]["excludedCommands"]
        for label, command, _p, _m, _f in iwl.ROUTINE:
            if command.endswith("muse_poll_record.sh deadline list"):
                # a read: the sandbox lets it read the state folder, so it has no row and runs inside (the hub's order asked for the call to work, not to be excluded)
                self.assertFalse(DockerOutsideTheSandbox.covered(rows, command), label)
            elif command.startswith(("~/.claude/scripts/", "python3 ~/.claude/scripts/", "docker ", "gh ")):
                self.assertTrue(DockerOutsideTheSandbox.covered(rows, command), "%s would run inside the sandbox: %s" % (label, command))
            else:
                # a plain command in a folder the wall lists as writable
                self.assertTrue("~/repos" in command, command)

    def test_each_kind_of_failure_is_named(self):
        for label, command, _p, _m, _f in iwl.ROUTINE:
            ok = good_results()
            # the call is missing
            probs = iwl.routine_problems(stream([r for r in ok if r[0] != command]))
            self.assertEqual(len(probs), 1, label)
            self.assertIn("did not run " + label, probs[0])
        for text in ("UtilBindVsockAnyPort: socket failed", "error connecting to /tmp/tmux-1000/default (Operation not permitted)", "touch: Read-only file system"):
            res = good_results()
            res[0] = (res[0][0], text, True)
            self.assertIn("failed under the lock", iwl.routine_problems(stream(res))[0])
            res = good_results()
            res[1] = (res[1][0], text, True)
            self.assertIn("lane status", iwl.routine_problems(stream(res))[0])

    def test_a_call_run_in_the_background_or_outside_the_sandbox_proves_nothing(self):
        for extra in ({"run_in_background": True}, {"dangerouslyDisableSandbox": True}):
            probs = iwl.routine_problems(stream(good_results(), extra))
            self.assertEqual(len(probs), len(iwl.ROUTINE), extra)
            self.assertTrue(all(p.startswith("the routine did not run") for p in probs))

    def test_tmux_counts_only_when_the_server_answers(self):
        res = [(c, "TMUX FAILED error connecting to /tmp/tmux-1000/default (Operation not permitted)", True) if "--tmux-check" in c else (c, t, e) for c, t, e in good_results()]
        self.assertIn("failed under the lock", [p for p in iwl.routine_problems(stream(res)) if "tmux" in p][0])
        res = [(c, "(no tmux session)", False) if "--tmux-check" in c else (c, t, e) for c, t, e in good_results()]
        self.assertIn("did not print 'TMUX OK'", iwl.routine_problems(stream(res))[0])

    def test_only_the_sandboxs_own_processes_is_a_failure(self):
        res = [(c, "bwrap\nsocat\nps" if "ps_redacted" in c else t, e) for c, t, e in good_results()]
        self.assertIn("only the sandbox's own processes", iwl.routine_problems(stream(res))[0])

    def test_what_the_model_says_counts_for_nothing(self):
        """A stream with the right words in the model's own text but no tool results is a failure for every step."""
        text = json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "CLIPBOARD OK STATE WRITE OK MERGED DONE"}]}}) + "\n"
        self.assertEqual(len(iwl.routine_problems(text)), len(iwl.ROUTINE))
        self.assertEqual(len(iwl.routine_problems("not json at all\n")), len(iwl.ROUTINE))

    def test_a_command_the_session_changed_does_not_count(self):
        res = [(c.replace("--status", "--status; true"), t, e) for c, t, e in good_results()]
        self.assertIn("did not run the lane status", iwl.routine_problems(stream(res))[0])

    def stub(self, results):
        path = os.path.join(self.tmp, "claude-stub")
        with open(os.path.join(self.tmp, "stream.jsonl"), "w") as fh:
            fh.write(stream(results))
        with open(path, "w") as fh:
            fh.write('#!/bin/sh\ncat "%s"\n' % os.path.join(self.tmp, "stream.jsonl"))
        os.chmod(path, 0o755)
        return path

    bridge_up = True

    def apply_with(self, results):
        user = "nobody" if os.getuid() == 0 else ME
        real, real_bridge = iwl.prove, iwl.windows_bridge_up
        iwl.prove = lambda *a, **k: (3, 3, 10, 10, [])
        iwl.windows_bridge_up = lambda *a, **k: self.bridge_up
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    iwl.main(self.args("--apply", "--user", user, "--routine-cmd", self.stub(results)))
                except SystemExit:
                    pass
        finally:
            iwl.prove, iwl.windows_bridge_up = real, real_bridge
        return out.getvalue().splitlines()

    def test_a_failed_install_keeps_its_reason_in_a_log_with_no_control_bytes(self):
        res = good_results()
        res[0] = (res[0][0], "UtilBindVsockAnyPort: socket failed\rmade-up overwrite\x1b[2J", True)
        lines = self.apply_with(res)
        log = os.path.join(self.tmp, "wall-lock.log")
        text = open(log, encoding="utf-8").read()
        failed = [l for l in text.splitlines() if "WALL LOCK FAILED" in l]
        self.assertEqual(len(failed), 2, text)
        self.assertIn("(the undo is starting)", failed[0])
        self.assertIn("after undoing itself", text.splitlines()[-1])
        self.assertEqual(oct(os.stat(log).st_mode & 0o777), "0o644")
        for bad in ("\r", "\x1b", "\x07"):
            self.assertNotIn(bad, text)
            self.assertNotIn(bad, "\n".join(lines))
        self.assertTrue(lines[-1].startswith("WALL LOCK FAILED "), lines[-1])

    def test_a_failed_routine_logs_each_call_s_raw_output_before_the_undo(self):
        res = good_results()
        i = [n for n, r in enumerate(res) if r[0].startswith("touch ~/repos/.lock-routine-probe")][0]
        res[i] = (res[i][0], "touch: cannot touch\r'/home/made-up/repos/.lock-routine-probe': Read-only file system", True)
        self.apply_with(res)
        text = open(os.path.join(self.tmp, "wall-lock.log"), encoding="utf-8").read()
        self.assertIn("routine session exit 0", text)
        call = [l for l in text.splitlines() if "routine call" in l and "lock-routine-probe" in l][0]
        self.assertIn("error=True", call)
        self.assertIn("Read-only file system", call)
        self.assertNotIn("\r", text)
        self.assertLess(text.index("routine call"), text.index("WALL LOCK FAILED"))

    def test_only_the_state_writer_rows_name_the_state_folder_and_only_the_scratch_folder_in_it(self):
        """Claude Code keeps ~/.claude/state read-only inside the sandbox, so a plain command never probes it; the state writers are probed through their rows, on files under
        the scratch folder the installer makes and removes (never a lane's or the hub's real file)."""
        for label, command, _p, _m, _f in iwl.ROUTINE:
            if ".claude/state" in command:
                self.assertTrue(command.split()[0] in ("~/.claude/scripts/report_line.py", "python3"), label)
                self.assertIn(".claude/state/wall-lock-probe/", command, label)

    def test_the_state_rows_are_covered_by_every_spelling_a_lane_uses(self):
        rows = iwl.policy(Layer1Policy.wall(self), self.album + "\n", self.home)[0]["excludedCommands"]
        cov = DockerOutsideTheSandbox.covered
        for spelling in ("~", self.home):
            d = "%s/.claude/scripts/" % spelling
            for command in (d + "report_line.py set /x/report.md --state DONE --text 'a b'", "python3 " + d + "report_line.py set /x --state DONE --text y",
                            "python3 -I " + d + "report_line.py set /x --state DONE --text y", d + "lane_note.py lane-x 'a note'", "python3 " + d + "lane_note.py lane-x n",
                            d + "muse_poll_record.sh deadline set row next_step 'x'", d + "muse_poll_record.sh deadline add 'x'",
                            d + "muse_poll_record.sh inbox 'Job: x'", d + "muse_poll_record.sh inbox-self 'Job: x'", d + "muse_poll_record.sh processed 12", d + "muse_poll_record.sh tick x"):
                self.assertTrue(cov(rows, command), command)

    def test_the_state_rows_leave_out_the_subcommands_that_hand_an_argument_to_another_script(self):
        rows = iwl.policy(Layer1Policy.wall(self), self.album + "\n", self.home)[0]["excludedCommands"]
        cov = DockerOutsideTheSandbox.covered
        for command in ("~/.claude/scripts/muse_poll_record.sh", "~/.claude/scripts/muse_poll_record.sh client-seen 'a' --fyi",   # client-seen runs mail_index.py from ~/repos, which the sandbox can write
                        "~/.claude/scripts/muse_poll_record.sh ledger --inbox /x", "~/.claude/scripts/muse_poll_record.sh expire x",
                        "~/.claude/scripts/muse_poll_record.sh archive x", "~/.claude/scripts/muse_poll_record.sh open x", "~/.claude/scripts/muse_poll_record.sh deadline list",
                        "~/.claude/scripts/report_line.py check x", "~/.claude/scripts/report_line.py", "~/.claude/scripts/lane_note.pyx a b",
                        "python3 ~/.claude/scripts/muse_poll_record.sh inbox x", "python3 -c 'import os' ~/.claude/scripts/lane_note.py a"):
            self.assertFalse(cov(rows, command), command)

    def test_the_scratch_files_are_seeded_read_back_and_the_outside_canary_is_removed(self):
        home = os.path.join(self.tmp, "probehome")
        os.makedirs(home)
        args = types.SimpleNamespace(home=home, user_uid=os.getuid(), user_gid=os.getgid())
        self.assertIsNone(iwl.seed_probe(args))
        env = iwl.probe_env(args)
        self.assertEqual(set(env), {"MUSE_STATE", "DEADLINES_FILE", "LANE_NOTE_INDEX"})
        for path in env.values():
            self.assertTrue(path.startswith(os.path.join(home, ".claude", "state", "wall-lock-probe")), path)
        self.assertTrue(os.path.isfile(env["DEADLINES_FILE"]) and os.path.isfile(env["LANE_NOTE_INDEX"]) and os.path.isdir(env["MUSE_STATE"]))
        # nothing has run, so every check names what did not happen
        self.assertEqual(len(iwl.state_probe_problems(args)), len(iwl.PROBE_CHECKS))
        base = os.path.join(home, iwl.PROBE_FOLDER)
        with open(os.path.join(base, "report.md"), "a") as f:
            f.write("wall lock routine python3 form wall lock routine note\n")
        with open(os.path.join(base, "muse", "hub-inbox.md"), "w") as f:
            f.write("Job: wall lock routine probe line\n")
        with open(os.path.join(base, "deadlines.tsv"), "a") as f:
            f.write("wall lock routine set\n")
        self.assertEqual(iwl.state_probe_problems(args), [])
        with open(os.path.join(home, iwl.OUTSIDE_CANARY), "w") as f:
            f.write("x")
        probs = iwl.state_probe_problems(args)
        self.assertEqual(len(probs), 1)
        self.assertIn("outside ~/.claude/state", probs[0])
        self.assertFalse(os.path.lexists(os.path.join(home, iwl.OUTSIDE_CANARY)))

    def test_a_down_windows_bridge_leaves_the_clipboard_unchecked_and_says_so(self):
        res = good_results()
        res[0] = (res[0][0], "UtilBindVsockAnyPort: socket failed", True)
        self.assertEqual(iwl.routine_problems(stream(res), bridge_up=False), [])
        self.assertIn("failed under the lock", iwl.routine_problems(stream(res), bridge_up=True)[0])
        self.bridge_up = False
        try:
            lines = self.apply_with(res)
        finally:
            self.bridge_up = True
        text = "\n".join(lines)
        self.assertIn("NOT CHECKED: the Windows clipboard", text)
        self.assertTrue(lines[-1].startswith("backup and undo") or "WALL LOCK OK" in text, lines[-3:])
        self.assertNotIn("WALL LOCK FAILED", text)

    def test_a_down_bridge_never_hides_a_failure_of_another_check(self):
        res = good_results()
        i = [n for n, r in enumerate(res) if r[0].startswith("touch ~/repos/")][0]
        res[i] = (res[i][0], "touch: cannot touch: Read-only file system", True)
        probs = iwl.routine_problems(stream(res), bridge_up=False)
        self.assertEqual(len(probs), 1, probs)
        self.assertIn("~/repos", probs[0])

    def make_scripts(self, home, skip=(), tmux_flag=True):
        d = os.path.join(home, ".claude", "scripts")
        os.makedirs(d, exist_ok=True)
        for name in {n for n, _a, _w in iwl.SCRIPT_ROWS}:
            if name in skip:
                continue
            flags = " ".join(a.split()[0] for n, a, _w in iwl.SCRIPT_ROWS if n == name and a.startswith("--"))
            if not tmux_flag:
                flags = flags.replace("--tmux-check", "")
            marks = iwl.REQUIRED_TEXT.get(name, "")
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n# made-up stand-in that mentions " + flags + " " + marks + "\n")
            os.chmod(os.path.join(d, name), 0o755)
        for name in iwl.REQUIRED_FILES:
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write("# made-up stand-in\n")

    def test_scripts_the_routine_runs_must_be_installed_and_current(self):
        home = os.path.join(self.tmp, "scripthome")
        args = types.SimpleNamespace(home=home)
        self.make_scripts(home)
        self.assertEqual(iwl.scripts_not_current(args), [])
        shutil.rmtree(home)
        self.make_scripts(home, skip=("clip_put.sh",), tmux_flag=False)
        said = "; ".join(iwl.scripts_not_current(args))
        self.assertIn("clip_put.sh is not installed", said)
        self.assertIn("lane.sh in ~/.claude/scripts is an older copy with no --tmux-check", said)

    def test_a_script_the_routine_calls_by_its_path_must_be_executable(self):
        """13 Dec 2026: report_line.py and lane_note.py were 100644 in git, so they were installed mode 600 and the routine's bare-path calls died with exit 126."""
        home = os.path.join(self.tmp, "exechome")
        args = types.SimpleNamespace(home=home)
        self.make_scripts(home)
        d = os.path.join(home, ".claude", "scripts")
        os.chmod(os.path.join(d, "report_line.py"), 0o600)
        os.chmod(os.path.join(d, "lane_note.py"), 0o644)
        said = iwl.scripts_not_current(args)
        self.assertEqual(len(said), 2, said)
        self.assertIn("report_line.py in ~/.claude/scripts is not executable (mode 600)", said[1])
        self.assertIn("lane_note.py in ~/.claude/scripts is not executable (mode 644)", said[0])
        self.assertIn("Permission denied (exit 126)", said[0])
        # a file that is only imported needs no execute bit
        os.chmod(os.path.join(d, "report_line.py"), 0o755)
        os.chmod(os.path.join(d, "lane_note.py"), 0o755)
        os.chmod(os.path.join(d, "state_confine.py"), 0o600)
        self.assertEqual(iwl.scripts_not_current(args), [])

    def test_the_exec_bit_failure_is_a_problem_the_check_reports_before_any_change(self):
        home = os.path.join(self.tmp, "execfacts")
        self.make_scripts(home)
        os.chmod(os.path.join(home, ".claude", "scripts", "report_line.py"), 0o600)
        said = iwl.scripts_not_current(types.SimpleNamespace(home=home))
        self.assertTrue(any("not executable" in x and "report_line.py" in x for x in said), said)

    def test_every_script_the_routine_calls_by_its_path_is_100755_in_the_repo(self):
        names = {n for n, _a, _w in iwl.SCRIPT_ROWS} | set(iwl.REQUIRED_TEXT) | {"docker-heavy.sh"}
        for name in sorted(names):
            path = os.path.join(HERE, "..", name)
            self.assertTrue(os.access(path, os.X_OK), "%s is not executable in the repo (git mode must be 100755, or the install makes it mode 600)" % name)

    def test_a_link_or_a_pipe_in_the_scripts_folder_is_not_read_as_root(self):
        home = os.path.join(self.tmp, "linkhome")
        args = types.SimpleNamespace(home=home)
        self.make_scripts(home)
        d = os.path.join(home, ".claude", "scripts")
        os.remove(os.path.join(d, "clip_put.sh"))
        os.symlink("/etc/hostname", os.path.join(d, "clip_put.sh"))
        os.remove(os.path.join(d, "lane.sh"))
        os.mkfifo(os.path.join(d, "lane.sh"))          # a read would block forever
        said = "; ".join(iwl.scripts_not_current(args))
        self.assertIn("clip_put.sh is not installed", said)
        self.assertIn("lane.sh is not installed", said)

    def test_a_working_routine_writes_no_routine_lines_to_the_log(self):
        self.apply_with(good_results())
        log = os.path.join(self.tmp, "wall-lock.log")
        self.assertNotIn("routine call", open(log, encoding="utf-8").read() if os.path.exists(log) else "")

    def test_the_session_is_asked_for_the_diagnostic_lines_too(self):
        stub = os.path.join(self.tmp, "claude-argv")
        argv_file = os.path.join(self.tmp, "argv.txt")
        with open(stub, "w") as fh:
            fh.write('#!/bin/sh\nprintf "%%s\\n" "$@" > "%s"\n' % argv_file)
        os.chmod(stub, 0o755)
        iwl.prove_routine(types.SimpleNamespace(routine_cmd=stub, home=self.home, user=ME, user_uid=os.getuid(), user_gid=os.getgid()))
        said = open(argv_file, encoding="utf-8").read()
        for command in iwl.DIAG:
            self.assertIn(command, said)

    def test_the_routine_path_holds_the_users_local_bin_first(self):
        path = iwl.user_path("/home/made-up").split(":")
        self.assertEqual(path[0], "/home/made-up/.local/bin")
        for need in ("/usr/local/bin", "/usr/bin", "/bin"):
            self.assertIn(need, path)

    def test_drop_to_keeps_no_groups_unless_asked_and_gives_the_users_own_when_asked(self):
        calls = []
        saved = (os.setgroups, os.initgroups, os.setgid, os.setuid)
        os.setgroups = lambda g: calls.append(("setgroups", list(g)))
        os.initgroups = lambda n, g: calls.append(("initgroups", n, g))
        os.setgid = lambda g: calls.append(("setgid", g))
        os.setuid = lambda u: calls.append(("setuid", u))
        try:
            iwl.drop_to(os.getuid(), 4321)()
            plain, calls[:] = list(calls), []
            iwl.drop_to(os.getuid(), 4321, groups=True)()
            grouped = list(calls)
        finally:
            os.setgroups, os.initgroups, os.setgid, os.setuid = saved
        self.assertEqual(plain, [("setgroups", []), ("setgid", 4321), ("setuid", os.getuid())])
        self.assertEqual(grouped, [("initgroups", ME, 4321), ("setgid", 4321), ("setuid", os.getuid())])

    def test_clean_reason_turns_control_bytes_into_question_marks(self):
        self.assertEqual(iwl.clean_reason("a\rb\x1b[2Jc\nd\x07"), "a?b?[2Jc d?")

    def test_a_log_that_cannot_be_written_never_stops_the_undo(self):
        iwl.log_line(os.path.join(self.tmp, "no-such-folder", "x.log"), "made-up line")

    def test_a_working_routine_ends_in_wall_lock_ok(self):
        lines = self.apply_with(good_results())
        self.assertTrue(lines[-1].startswith("WALL LOCK OK "), lines[-1])
        self.assertTrue(os.path.isdir(self.lib))

    def test_every_silent_step_prints_a_line_first_and_the_routine_names_its_ten_minutes(self):
        lines = self.apply_with(good_results())
        now = [l for l in lines if l.startswith("  now: step ")]
        self.assertEqual([l.split(":")[1].strip() for l in now], ["step %d of 7" % n for n in (2, 3, 4, 5, 6, 7)], now)
        self.assertIn("up to 10 minutes", now[-1])
        self.assertIn("prints nothing until it ends", now[-1])
        self.assertIn("Ctrl-C", now[-1])
        self.assertLess(lines.index(now[-1]), len(lines) - 1)

    def test_a_routine_that_fails_undoes_the_install_and_never_says_ok(self):
        res = good_results()
        res[0] = (res[0][0], "UtilBindVsockAnyPort: socket failed", True)
        lines = self.apply_with(res)
        self.assertNotIn("WALL LOCK OK", "\n".join(lines))
        self.assertIn("WALL LOCK FAILED the routine does not work under the lock: the Windows clipboard failed under the lock", lines[-1])
        self.assertTrue(lines[-1].endswith("after undoing itself"), lines[-1])
        self.assertFalse(os.path.exists(self.managed))
        self.assertFalse(os.path.exists(self.lib))

    def test_no_claude_program_is_a_failure_not_a_pass(self):
        probs = iwl.prove_routine(types.SimpleNamespace(routine_cmd=os.path.join(self.tmp, "nothing-here"), home=self.home, user=ME, user_uid=os.getuid(), user_gid=os.getgid()))
        self.assertEqual(len(probs), 1)
        self.assertIn("no claude program", probs[0])


HOME_MARK = "<home>"


if __name__ == "__main__":
    unittest.main()

"""The OS lock for the no-AI wall (4 Dec 2026, rule-g lane). Fake folders and the test user's own uid stand in for root; every name is made up.

os_locked() is true only when this module is the copy in LOCKED_DIR, that folder and every parent up to LOCK_TRUST_ROOT is owner-only (not a symlink, not group or
other writable), the folder holds exactly the five wall files as owner-only plain files, and the managed settings file (owner-only, in an owner-only folder) lists
the wall hook from that folder. Any doubt gives False, and the wall then guards its own folder by text, as before. When it is true, the text checks about a change
to the wall's folder step aside (the kernel refuses it), while the list and the settings*.json files stay guarded.
The real thing (root-owned folder, an unprivileged user, Claude Code's managed file) is proved in Docker by tests/run_wall_lock_docker.sh."""
import importlib.util
import json
import os
import shutil
import stat
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

REAL = base.w
SRC = os.path.dirname(os.path.abspath(REAL.__file__))


class LockFixture(base.Fixture):
    def setUp(self):
        super().setUp()
        self.locked = os.path.join(self.tmp, "lib", "afa-wall")
        os.makedirs(self.locked)
        for name in REAL._WALL_FILES:
            src = os.path.join(SRC, name)
            if not os.path.isfile(src):
                src = os.path.join(SRC, "..", "hooks", name)  # secret_resolve.py is kept beside the hooks in the repo
            shutil.copy2(src, os.path.join(self.locked, name))
            os.chmod(os.path.join(self.locked, name), 0o644)
        os.chmod(self.locked, 0o755)
        self.etc = os.path.join(self.tmp, "etc", "claude-code")
        os.makedirs(self.etc)
        self.managed = os.path.join(self.etc, "managed-settings.json")
        # a stand-in interpreter inside the temporary trust root (the real one is /usr/bin/python3, root's, in root's chain)
        self.pybin = os.path.join(self.tmp, "bin")
        os.makedirs(self.pybin)
        self.py = os.path.join(self.pybin, "python3")
        with open(self.py, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(self.py, 0o755)
        os.chmod(self.pybin, 0o755)
        self.write_managed({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": self.py + " -I " + os.path.join(self.locked, "no-ai-wall-guard.py"), "timeout": 10}]}]}})
        self.w = self.load()

    def load(self, folder=None):
        """The wall module loaded from a path, the way the hook loads it, with the lock's constants pointed at the fake folders."""
        path = os.path.join(folder or self.locked, "no_ai_wall.py")
        sys.dont_write_bytecode = True  # as the hook does: nothing is written into the wall's folder
        spec = importlib.util.spec_from_file_location("no_ai_wall_locktest_%d" % len(sys.modules), path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.LOCKED_DIR = self.locked
        mod.MANAGED_SETTINGS = self.managed
        mod.LOCK_OWNER_UID = os.getuid()
        mod.LOCK_TRUST_ROOT = self.tmp
        return mod

    def write_managed(self, cfg):
        if os.path.lexists(self.managed):
            os.chmod(self.managed, 0o644)
        with open(self.managed, "w") as fh:
            json.dump(cfg, fh)
        os.chmod(self.managed, 0o644)


class OsLocked(LockFixture):
    def test_locked_when_everything_holds(self):
        self.assertTrue(self.w.os_locked())
        self.assertEqual(self.w.wall_dir(), self.locked)

    def test_group_writable_file_is_not_locked(self):
        os.chmod(os.path.join(self.locked, "no_ai_wall.py"), 0o664)
        self.assertFalse(self.load().os_locked())

    def test_other_writable_folder_is_not_locked(self):
        os.chmod(self.locked, 0o757)
        self.assertFalse(self.load().os_locked())

    def test_writable_parent_is_not_locked(self):
        os.chmod(os.path.dirname(self.locked), 0o775)
        self.assertFalse(self.load().os_locked())

    def test_extra_file_is_not_locked(self):
        with open(os.path.join(self.locked, "extra.py"), "w") as fh:
            fh.write("x")
        self.assertFalse(self.load().os_locked())

    def test_missing_wall_file_is_not_locked(self):
        os.unlink(os.path.join(self.locked, "wall_cleanup.py"))
        self.assertFalse(self.load().os_locked())

    def test_symlinked_wall_file_is_not_locked(self):
        target = os.path.join(self.tmp, "elsewhere.py")
        shutil.copy2(os.path.join(self.locked, "wall_cleanup.py"), target)
        os.unlink(os.path.join(self.locked, "wall_cleanup.py"))
        os.symlink(target, os.path.join(self.locked, "wall_cleanup.py"))
        self.assertFalse(self.load().os_locked())

    def test_other_owner_is_not_locked(self):
        mod = self.load()
        mod.LOCK_OWNER_UID = os.getuid() + 1
        self.assertFalse(mod.os_locked())

    def test_module_loaded_from_somewhere_else_is_not_locked(self):
        other = os.path.join(self.tmp, "other")
        shutil.copytree(self.locked, other)
        self.assertFalse(self.load(other).os_locked())

    def test_symlinked_folder_is_not_locked(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.locked, link)
        mod = self.load(link)
        mod.LOCKED_DIR = link
        self.assertFalse(mod.os_locked())

    def test_no_managed_file_is_not_locked(self):
        os.unlink(self.managed)
        self.assertFalse(self.load().os_locked())

    def test_managed_file_without_the_hook_is_not_locked(self):
        self.write_managed({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 -I /somewhere/else.py"}]}]}})
        self.assertFalse(self.load().os_locked())

    def test_managed_hook_for_another_event_is_not_locked(self):
        self.write_managed({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": self.py + " -I " + os.path.join(self.locked, "no-ai-wall-guard.py")}]}]}})
        self.assertFalse(self.load().os_locked())

    def test_managed_hook_with_a_bare_python3_is_not_locked(self):
        """A bare python3 is found through the user's PATH, where a session can put its own program first (blind review, 4 Dec 2026)."""
        self.write_managed({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 -I " + os.path.join(self.locked, "no-ai-wall-guard.py")}]}]}})
        self.assertFalse(self.load().os_locked())

    def test_managed_hook_with_an_interpreter_others_can_write_is_not_locked(self):
        os.chmod(self.py, 0o777)
        self.assertFalse(self.load().os_locked())

    def test_managed_hook_with_an_interpreter_in_a_folder_others_can_write_is_not_locked(self):
        os.chmod(self.pybin, 0o777)
        self.assertFalse(self.load().os_locked())

    def test_managed_hook_with_a_symlinked_interpreter_to_a_writable_file_is_not_locked(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        target = os.path.join(elsewhere, "python3")
        with open(target, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(target, 0o755)
        os.chmod(elsewhere, 0o777)
        os.unlink(self.py)
        os.symlink(target, self.py)
        self.assertFalse(self.load().os_locked())

    def test_managed_file_others_can_write_is_not_locked(self):
        os.chmod(self.managed, 0o666)
        self.assertFalse(self.load().os_locked())

    def test_managed_folder_others_can_write_is_not_locked(self):
        os.chmod(self.etc, 0o777)
        self.assertFalse(self.load().os_locked())

    def test_bad_managed_json_is_not_locked(self):
        os.chmod(self.managed, 0o644)
        with open(self.managed, "w") as fh:
            fh.write("{not json")
        self.assertFalse(self.load().os_locked())

    def test_answer_is_read_once_per_process(self):
        mod = self.load()
        self.assertTrue(mod.os_locked())
        os.chmod(self.locked, 0o777)
        self.assertTrue(mod.os_locked())  # one process, one answer: a hook call is one process


class Guards(LockFixture):
    """Locked and unlocked copies of the same module judge the same calls differently, and only where the kernel now keeps a session out."""

    def setUp(self):
        super().setUp()
        self.paths_text = self.p("wall/clientA")
        self.paths(self.paths_text)
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        self.work = os.path.join(self.home, "repos", "x")
        os.makedirs(self.work)
        self.unlocked = self.load()
        self.unlocked.LOCKED_DIR = os.path.join(self.tmp, "no-such-folder")  # nothing there: not locked

    def judge(self, mod, command):
        return mod.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.work}, mod.load_paths())

    def test_wall_folder_write_text_check_steps_aside_only_when_locked(self):
        cmd = "cp /tmp/x.py %s/no_ai_wall.py" % self.locked
        self.assertIsNone(self.judge(self.w, cmd), "locked: the operating system refuses this, the text guess is gone")
        home_wall = os.path.join(self.home, ".claude", "no-ai-wall")
        cmd2 = "cp /tmp/x.py %s/no_ai_wall.py" % home_wall
        self.assertIsNotNone(self.judge(self.unlocked, cmd2), "unlocked: still refused by text")

    def test_unresolved_variable_next_to_a_wall_name_is_allowed_when_locked(self):
        cmd = 'echo done > "$OUT/no_ai_wall.py"'
        self.assertIsNone(self.judge(self.w, cmd))
        # the copy-with-variables half of refusals 30 and 31 is the read guard (walk into a listed folder), not the wall folder: the lock does not change it
        # (corpus cases wall-false-30 and wall-false-31, issue 499)

    def test_the_list_stays_guarded_when_locked(self):
        r = self.judge(self.w, "echo x > %s" % self.pfile)
        self.assertIsNotNone(r)

    def test_settings_files_stay_guarded_when_locked(self):
        r = self.judge(self.w, "echo x > %s" % os.path.join(self.home, ".claude", "settings.json"))
        self.assertIsNotNone(r)

    def test_a_listed_path_is_refused_when_locked(self):
        r = self.judge(self.w, "cat %s/secret.txt" % os.path.join(self.paths_text, "docs"))
        self.assertIsNotNone(r)

    def test_protected_files_are_only_the_list_when_locked(self):
        self.assertEqual(self.w.protected_files(), [self.pfile])
        self.assertGreater(len(self.unlocked.protected_files()), 1)

    def test_guarded_places_leave_the_wall_folder_out_when_locked(self):
        self.assertNotIn(self.locked, self.w.guarded_places())
        self.assertIn(os.path.join(self.home, ".claude", "settings.json"), self.w.guarded_places())


if __name__ == "__main__":
    unittest.main()

"""The open review items of PR 389 (1 Dec 2026, lane rule-g). Fake folders only; every name is made up.

A copy or move whose destination holds a variable the wall could not resolve (`true && D=<wall>; cp x/no_ai_wall.py $D/`) is refused when its source is a wall file. Four ways around
that rule were left open in the review of PR 389, and each is closed here:

(a) `mv -t D SRC` and `mv --target-directory=D SRC`: the destination is not the last operand.
(b) a glob or brace source (`x/no_ai_wall.*`, `x/no_ai_wall.{py,sh}`, `x/*.py`) that can match a wall file.
(c) a settings file (settings.json, settings.local.json, settings*.json) as the source: the same names `_var_names_a_guarded_file` judges.
(d) a recursive copy or move of a folder source that is the wall's own folder or `.claude` into the unresolved destination.

Plain copies that name every place in text, and sources that can match no wall file, stay allowed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class Review389(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.safe = os.path.join(self.home, "repos", "x")
        os.makedirs(self.safe)
        self.wall = w.wall_dir()

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.safe}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        r = self.run_bash(command)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    def lead(self):
        return "true && D=%s; " % self.wall

    # ---- (a) the target directory option of mv ----
    def test_a_mv_with_a_target_directory_option_into_an_unresolved_folder_is_refused(self):
        self.refused(self.lead() + "mv -t $D /tmp/x/no_ai_wall.py")
        self.refused(self.lead() + "mv -t$D /tmp/x/no_ai_wall.py")
        self.refused(self.lead() + "mv --target-directory=$D /tmp/x/no_ai_wall.py")
        self.refused(self.lead() + "mv --target-directory $D /tmp/x/no_ai_wall.py")
        self.refused(self.lead() + "mv --targ=$D /tmp/x/no_ai_wall.sh")
        self.refused(self.lead() + "mv -vt $D /tmp/x/no_ai_wall.py")

    def test_a_mv_with_a_target_directory_option_stays_allowed_when_nothing_is_guarded(self):
        self.allowed("mv -t $D /tmp/x/notes.md")
        self.allowed("mv -t /tmp/backup /tmp/x/no_ai_wall.py")
        self.allowed("mv --target-directory=/tmp/backup /tmp/x/no_ai_wall.py")

    # ---- (b) a glob or brace source ----
    def test_b_a_glob_or_brace_source_that_can_name_a_wall_file_is_refused(self):
        for src in ("/tmp/x/no_ai_wall.*", "/tmp/x/no_ai_wal?.py", "/tmp/x/*.py", "/tmp/x/no_ai_wall.{py,sh}", "/tmp/x/no_ai_wall.[ps][yh]", "/tmp/x/{no_ai_wall,other}.py"):
            self.refused(self.lead() + "cp %s $D/" % src)
            self.refused(self.lead() + "mv %s $D/" % src)
            self.refused(self.lead() + "cp -t $D %s" % src)
            self.refused(self.lead() + "mv -t $D %s" % src)

    def test_b_a_glob_that_cannot_name_a_wall_file_is_allowed(self):
        self.allowed("cp /tmp/x/*.md $D/")
        self.allowed("cp /tmp/x/notes.{md,txt} $D/")
        self.allowed("mv /tmp/x/photo?.png $D/")

    # ---- (c) settings files as the source ----
    def test_c_a_settings_file_as_the_source_into_an_unresolved_folder_is_refused(self):
        for src in ("settings.json", "settings.local.json", "settings.bak.json", "settings*.json", "settings.{json,local.json}"):
            self.refused(self.lead() + "cp /tmp/x/%s $D/" % src)
            self.refused(self.lead() + "mv /tmp/x/%s $D/" % src)
            self.refused(self.lead() + "mv -t $D /tmp/x/%s" % src)

    def test_c_a_settings_file_copied_to_a_known_place_is_allowed(self):
        self.allowed("cp /tmp/x/settings.json /tmp/backup/")
        self.allowed("cp /tmp/x/settings.yaml $D/")

    # ---- (d) a recursive copy of a folder source ----
    def test_d_a_recursive_copy_of_the_wall_folder_or_dot_claude_into_an_unresolved_folder_is_refused(self):
        wall_name = os.path.basename(self.wall)
        for src in ("/tmp/x/%s" % wall_name, "/tmp/x/%s/" % wall_name, "/tmp/x/.claude", "~/.claude/"):
            self.refused(self.lead() + "cp -r %s $D/" % src)
            self.refused(self.lead() + "cp -a %s $D/" % src)
            self.refused(self.lead() + "cp -R %s $D" % src)
            self.refused(self.lead() + "cp --recursive %s $D/" % src)
            self.refused(self.lead() + "rsync -a %s $D/" % src)
            self.refused(self.lead() + "mv %s $D/" % src)

    def test_d_a_recursive_copy_of_another_folder_is_allowed(self):
        self.allowed("cp -r /tmp/x/photos $D/")
        self.allowed("cp -a /tmp/x/src/ $D/")           # cp puts the folder itself inside $D
        self.allowed("rsync -a /tmp/x/docs $D/")        # no trailing slash: rsync does the same

    # ---- the security review of the first version of this fix ----
    def test_a_source_whose_last_part_is_a_variable_is_refused(self):
        self.refused(self.lead() + "cp /tmp/x/$N $D/")
        self.refused(self.lead() + "cp /tmp/x/${N}.py $D/")
        self.refused(self.lead() + "cp $S $D/")
        self.refused(self.lead() + "mv /tmp/x/$N $D/")
        self.refused(self.lead() + "mv -t $D /tmp/x/$N")
        self.allowed("cp $HOME/notes.md $D/")           # $HOME is known and judged by its path

    def test_a_copy_of_what_is_in_a_folder_is_refused_whatever_the_folder_is_called(self):
        self.refused(self.lead() + "cp -r /tmp/evil/. $D/")
        self.refused(self.lead() + "cp -a /tmp/evil/. $D")
        self.refused(self.lead() + "cp -r .. $D/")
        self.refused(self.lead() + "cp -r . $D/")
        self.refused(self.lead() + "rsync -a /tmp/evil/ $D/")
        self.refused(self.lead() + "rsync -a /tmp/evil/. $D/")
        self.refused(self.lead() + "cp -rT /tmp/evil $D/")
        self.refused(self.lead() + "cp -r --no-target-directory /tmp/evil $D/")
        self.refused(self.lead() + "mv /tmp/evil/. $D/")


if __name__ == "__main__":
    unittest.main()

"""A cp -n and sha256sum copy loop is no change of the no-AI list or the settings (2 Dec 2026, the ship-copy lane's call). Fake folders only; every name is made up.

The lane copied 26 Blender files and renders from a work folder to a shipping folder with `cp -n --preserve=timestamps $W/x $S/x`, then compared sha256sum of each pair
and wrote a table to a notes file under ~/.claude/state/lanes. The wall refused it as a change to "the no-AI list, the wall's own folder or the settings files".
Nothing in the call names any of those: the folders are a work folder under ~/.claude/state/lanes and a shipping folder, reached through the variables $W and $S."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class CopyLoopWithChecksums(base.Fixture):
    def setUp(self):
        super().setUp()
        os.makedirs(self.p("home/backups/clientA"))
        self.paths(self.p("home/backups/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.work = os.path.join(self.home, "repos", "ship")
        os.makedirs(self.work)

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.work}, w.load_paths())

    CALL = (
        "W=~/.claude/state/lanes/2026-11-29-ship-interior/work; S=/mnt/c/AFA/grimglow/ship\n"
        "for v in $(seq 14 39); do k=$((v-13)); p=$W/p$k; [ $v = 37 ] && p=$W/p24_norib\n"
        " cp -n --preserve=timestamps $W/ship-interior-v$v.blend $S/ship-interior-v$v.blend\n"
        " cp -n --preserve=timestamps $p/beauty.png $S/renders/interior-v$v-beauty.png\n"
        "done\n"
        "echo \"| version | blend | render | blend bytes | render bytes | match |\" > ~/.claude/state/lanes/2026-12-02-ship-copy/table.txt\n"
        "nb=0; nr=0\n"
        "for v in $(seq 14 39); do k=$((v-13)); p=$W/p$k; [ $v = 37 ] && p=$W/p24_norib\n"
        " a=$(sha256sum <$W/ship-interior-v$v.blend); b=$(sha256sum <$S/ship-interior-v$v.blend)\n"
        " c=$(sha256sum <$p/beauty.png); d=$(sha256sum <$S/renders/interior-v$v-beauty.png)\n"
        " [ \"$a\" = \"$b\" ] && nb=$((nb+1)); [ \"$c\" = \"$d\" ] && nr=$((nr+1))\n"
        " m=no; [ \"$a\" = \"$b\" ] && [ \"$c\" = \"$d\" ] && m=yes\n"
        " echo \"| v$v | $S/ship-interior-v$v.blend | $S/renders/interior-v$v-beauty.png | $(stat -c%s $S/ship-interior-v$v.blend) | $(stat -c%s $S/renders/interior-v$v-beauty.png) | $m |\"\n"
        "done | tee -a ~/.claude/state/lanes/2026-12-02-ship-copy/table.txt\n"
        "echo blend=$nb render=$nr\n"
        "ls -l --time-style=long-iso $S/ship-interior-v{14..39}.blend | wc -l\n"
    )

    def test_the_refused_call_is_allowed(self):
        # red on 3bb08d1, 24919df and 1c0c304 (refused as "protected file"), green from PR 450 (e70ee03) on
        r = self.run_bash(self.CALL)
        self.assertIsNone(r, "wrongly refused: %s" % (r,))

    def test_a_write_to_the_walls_folder_behind_a_shell_keyword_is_refused(self):
        # red on e70ee03 for the rm -rf, cp, chmod, ln, install and rsync bodies: the keyword (do, then, else, {, !) was read as the program and the real one after it went
        # unread. The bodies that name the module file itself (rm, mv, sed -i of no_ai_wall.py) were already refused by the protected-file check and only keep that true.
        wall = w.wall_dir()
        for body in ("rm -rf %s", "rm %s/no_ai_wall.py", "cp x %s/new.py", "mv x %s/no_ai_wall.py", "chmod 000 %s", "tee %s/new.py < x", "sed -i s/a/b/ %s/no_ai_wall.py",
                     "ln -sf x %s/new.py", "install -m 644 x %s/new.py", "rsync --delete empty/ %s/"):
            b = body % wall
            for form in ("for f in a; do %s; done", "if true; then %s; fi", "if false; then :; else %s; fi", "while true; do %s; break; done", "true && { %s; }", "! %s",
                         "for f in a b; do %s; done", "until false; do %s; break; done"):
                cmd = form % b
                with self.subTest(cmd):
                    self.assertIsNotNone(self.run_bash(cmd), "wrongly allowed: %r" % cmd)

    def test_other_shapes_that_hide_the_program_are_refused(self):
        # blind review of the first version: each of these left the real program unread (red on the first version)
        wall = w.wall_dir()
        settings = os.path.join(self.home, ".claude", "settings.json")
        for label, cmd in (("leading redirect after do", "for f in a; do 2>/dev/null rm -rf %s; done" % wall),
                           ("leading redirect alone", ">/dev/null cp x %s/new.py" % wall),
                           ("leading redirect on settings", ">/dev/null cp x %s" % settings),
                           ("leading redirect and a keyword", "if true; then >/dev/null 2>&1 chmod 000 %s; fi" % wall),
                           ("case arm", "case a in a) cp x %s;; esac" % settings),
                           ("case arm with an alternative", "case a in b|a) rm -rf %s;; esac" % wall),
                           ("case arm, wall file", "case a in a) cp x %s/new.py;; esac" % wall),
                           ("coproc", "coproc rm -rf %s" % wall),
                           ("function keyword", "function f { cp x %s/n.py; }; f" % wall),
                           ("function parens", "f() { rm -rf %s; }; f" % wall),
                           ("coproc and a wrapper", "coproc env cp x %s/n.py" % wall),
                           ("coproc and a program that is no write before the write", "coproc ls cp x %s/n.py" % wall),
                           ("coproc and env -C into the wall's folder", "coproc env -C %s rm -rf new.py" % wall),
                           ("case arm and env --chdir into the wall's folder", "case a in a) env --chdir=%s rm -rf .;; esac" % wall),
                           ("function and env -C into the settings folder", "function f { env -C %s cp x settings.json; }; f" % os.path.dirname(settings)),
                           ("case arm and a wrapper", "case a in a) timeout 5 rm -rf %s;; esac" % wall),
                           ("function and two wrappers", "function f { nice -n 1 sudo cp x %s; }; f" % settings),
                           ("settings behind a keyword", "for f in a; do cp x %s; done" % settings),
                           ("a cd and a keyword in one segment", "if true; then cd %s && rm -rf .; fi" % wall),
                           # blind review of 79e435b: three shapes that were allowed on main and are still in this PR's scope
                           ("case arm with a space before the )", "case a in b) :;; a ) rm -rf %s;; esac" % wall),
                           ("case arm with a quoted pattern holding a space", "case a in 'a b') rm -rf %s;; esac" % wall),
                           ("function name with ::", "std::rm () { rm -rf %s; }; std::rm" % wall),
                           ("a quoted redirect target holding a space", ">\"/tmp/a b\" rm -rf %s" % wall),
                           ("third review: a redirect glued to do", "for f in a; do>/dev/null rm -rf %s; done" % wall),
                           ("third review: a case arm with a leading parenthesis", "case a in (b) :;; (a) rm -rf %s;; esac" % wall),
                           ("third review: a redirect target with an escaped space", ">/tmp/a\\ b rm -rf %s" % wall),
                           # security notice on 79e435b: other spellings of a wrapper that moves the working folder
                           ("coproc and /usr/bin/env -C", "coproc /usr/bin/env -C %s rm -rf new.py" % wall),
                           ("coproc and env -iC", "coproc env -iC %s rm -rf new.py" % wall),
                           ("coproc and env --ch=", "coproc env --ch=%s rm -rf new.py" % wall),
                           ("coproc and sudo -D", "coproc sudo -D %s rm -rf new.py" % wall),
                           ("plain env -iC", "env -iC %s rm -rf new.py" % wall),
                           ("plain sudo -D", "sudo -D %s rm -rf new.py" % wall),
                           ("plain /usr/bin/env --ch=", "/usr/bin/env --ch=%s rm -rf new.py" % wall)):
            with self.subTest(label):
                self.assertIsNotNone(self.run_bash(cmd), "wrongly allowed: %r" % cmd)

    def test_a_loop_over_a_variable_name_into_a_variable_name_is_refused_on_purpose(self):
        """Blind review of 79e435b: `for f in *.txt; do mv "$f" "${f%.txt}.md"; done` was allowed on main only because `do` hid the program; the program is read now, and
        the rule that already refused `mv "$f" "..$f.."` outside a loop (a source ending in a variable, a destination with a variable: the wall's folder could be named)
        applies. That is the wall's choice (fail closed); a literal path, or a folder the text names, is allowed (the tests above)."""
        for cmd in ("for f in *.txt; do mv \"$f\" \"${f%.txt}.md\"; done", "for f in *.png; do cp \"$f\" \"out/$f\"; done"):
            with self.subTest(cmd):
                self.assertIsNotNone(self.run_bash(cmd), "was allowed, the pin is stale: %r" % cmd)

    def test_the_same_shapes_outside_the_walls_folder_are_allowed(self):
        for label, cmd in (("leading redirect", ">/dev/null cp x %s/a.png" % self.work), ("case arm", "case a in a) cp x %s/a.png;; esac" % self.work),
                           ("function", "f() { rm -rf %s/old; }; f" % self.work), ("coproc", "coproc rm -rf %s/old" % self.work),
                           ("redirect after do", "for f in a; do 2>/dev/null rm -rf %s/old; done" % self.work)):
            with self.subTest(label):
                r = self.run_bash(cmd)
                self.assertIsNone(r, "wrongly refused: %r -> %s" % (cmd, r))

    def test_a_write_behind_a_shell_keyword_outside_the_walls_folder_is_allowed(self):
        for body in ("cp x %s/shipped/a.png", "rm -rf %s/shipped/old", "mv x %s/shipped/a.png", "tee %s/shipped/log.txt < x", "sed -i s/a/b/ %s/shipped/a.txt"):
            b = body % self.work
            for form in ("for f in a; do %s; done", "if true; then %s; fi", "while true; do %s; break; done", "true && { %s; }"):
                cmd = form % b
                with self.subTest(cmd):
                    r = self.run_bash(cmd)
                    self.assertIsNone(r, "wrongly refused: %r -> %s" % (cmd, r))

    def test_a_copy_loop_into_the_walls_own_folder_is_still_refused(self):
        wall = w.wall_dir()
        for cmd in ("W=%s/work; S=%s\nfor v in $(seq 1 3); do cp -n --preserve=timestamps $W/a$v $S/a$v; done\n" % (self.work, wall),
                    "S=%s; for f in a b; do cp -n $f $S/$f; done\n" % wall,
                    "W=%s/work; S=%s; for v in 1 2; do cp -n $W/x $S/no_ai_wall.py; done; sha256sum <$S/no_ai_wall.py\n" % (self.work, wall),
                    "for v in 1 2; do cp -n x %s/no_ai_wall.py; done\n" % wall):
            with self.subTest(cmd):
                self.assertIsNotNone(self.run_bash(cmd), "wrongly allowed: %r" % cmd)


if __name__ == "__main__":
    unittest.main()

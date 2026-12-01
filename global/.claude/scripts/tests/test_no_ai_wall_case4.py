"""Case 4 (1 Dec 2026, lane rule-g; the brass-sound lane's Iowa trumpet download). Fake folders only; every name is made up.

A `cd` with a folder operand lands in that folder. The wall kept the home folder as one more place the shell might be in after EVERY `cd` ("a bare `cd` goes home, and in a flat
list of words the word after it may belong to the next command"), so `cd /lane/work && cd sub` was also read as `cd` into `~/sub`, and a `../` word (a `../` inside the python
text of a download script, or `du ../`) then named the home folder, which holds a listed folder: "this search would walk into a folder on the no-AI list" for a lane that only
touched its own work folder. The home folder is now one more place only after a `cd` that has no plain operand (a bare `cd`, an option, a variable, a substitution), or that the
wall cannot match to its place in the words. Every other reading is as before."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

PY = "python3 -I -c \"x=x.replace('../','')\""


class Case4CdOperandIsNotHome(base.Fixture):
    def setUp(self):
        super().setUp()
        # as on a real machine, the listed folders sit inside the home folder, so the home folder holds a listed folder
        self.listed = os.path.join(self.home, "clientA")
        self.paths(self.listed, os.path.join(self.home, "clientB"))
        self.safe = os.path.join(self.home, "repos", "x")
        self.work = os.path.join(self.home, "lanes", "brass", "work")
        os.makedirs(self.listed)
        os.makedirs(self.safe)
        os.makedirs(os.path.join(self.work, "iowa", "pitch"))

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.safe}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        r = self.run_bash(command)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    # ---- the lane's own work folder is not the home folder ----
    def test_case_4_the_download_script_shape_is_allowed(self):
        cd = "cd %s && mkdir -p iowa/pitch iowa/scale && cd iowa && " % self.work
        self.allowed(cd + PY + "; du -sh pitch scale; sha256sum pitch/* scale/* > SHA256SUMS")        # the refused command
        self.allowed(cd + PY + "; du -sh pitch > SHA256SUMS")
        self.allowed(cd + PY + "; du -sh pitch scale")

    def test_case_4_a_du_of_dotdot_after_two_cds_is_allowed(self):
        self.allowed("cd %s && cd iowa && du -sh ../" % self.work)
        self.allowed("cd %s && cd iowa && du -sh .." % self.work)
        self.allowed("cd %s/iowa && du -sh ../" % self.work)
        self.allowed("cd %s && cd iowa && grep -r x ../" % self.work)

    # ---- everything that can still land in the home folder is read as before ----
    def test_case_4_a_bare_cd_still_goes_home(self):
        self.refused("cd; du -sh .")
        self.refused("cd; /usr/bin/du -sh .")
        self.refused("cd -P; du -sh .")
        self.refused("cd %s && cd; du -sh ." % self.work)
        self.refused("cd %s && cd iowa && cd; du -sh ." % self.work)
        self.refused("cd %s && cd iowa && cd; du -sh ../" % self.work)
        self.refused("cd; du -sh . > SUMS; " + PY)
        self.refused("cd %s && cd; du -sh . > SUMS; " % self.work + PY)

    def test_case_4_a_cd_that_fails_stays_where_it_was(self):
        # review of the first commit: a known cd dropped the folders it started from, so a failing cd after a bare cd hid the home folder
        self.refused("cd; cd gone; du -sh .")
        self.refused("cd; cd gone; du -sh . > SUMS; " + PY)
        self.refused("cd %s && cd; cd gone && cd gone2; du -sh ." % self.work)
        self.allowed("cd %s && cd gone; du -sh ." % self.work)

    def test_case_4_a_hash_word_is_a_comment_so_the_cd_is_bare(self):
        # review of the first commit: `cd #x` is a bare cd (the shell reads #x as a comment), so it goes home
        self.refused("cd #x\ndu -sh .")
        self.refused("cd %s && cd #x\ndu -sh ." % self.work)
        self.refused("cd %s && cd #x\ndu -sh . > SUMS; " % self.work + PY)
        self.refused("cd =x; du -sh .")
        self.allowed("cd #x; du -sh .")  # all of it after the # is a comment: only a bare cd runs

    def test_case_4_a_cd_that_changes_where_a_name_lands_still_goes_home(self):
        # blind review: cdable_vars sends `cd HOME` to $HOME, and CDPATH can send a plain name anywhere
        self.refused("shopt -s cdable_vars; cd HOME; du -sh .")
        self.refused("cd %s && shopt -s cdable_vars; cd HOME; du -sh ." % self.work)
        self.refused("CDPATH=$HOME/..; cd %s; du -sh ." % os.path.basename(self.home))
        self.refused("setopt cdablevars; cd HOME; du -sh .")

    def test_case_4_a_cd_word_the_reader_cannot_line_up_goes_home(self):
        # blind review: a cd hidden in quotes, a nested script or a comment must not stand in for the real bare cd
        self.refused("bash -c 'cd; du -sh .'; echo ';cd du;'")
        self.refused("bash -c 'cd; du -sh .' # ;cd du")
        self.refused("'cd' du; cd; du -sh . > SUMS; echo 'a cd b'; # it's")
        self.refused("eval 'cd; du -sh .'; cd %s && cd iowa" % self.work)
        self.refused("if true; then cd; fi; du -sh .")
        self.refused("true && cd; du -sh .")
        self.refused("cd %s x; du -sh ." % self.work)
        self.refused("cd %s 2>/dev/null; cd; du -sh ." % self.work)
        self.refused("echo cd x; cd; du -sh .")
        self.refused("cd\\\n; du -sh .")
        self.refused("cd %s && cd iowa $(cd; du -sh .)" % self.work)

    def test_case_4_an_operand_the_wall_cannot_read_still_goes_home_too(self):
        self.refused("cd $X; du -sh .")
        self.refused("cd `echo x`; du -sh .")
        self.refused("cd -; du -sh .")
        self.refused("cd %s && cd $X; du -sh ." % self.work)
        self.refused("cd %s && cd ~other; du -sh ." % self.work)

    def test_case_4_a_cd_into_the_home_folder_or_a_listed_folder_is_still_refused(self):
        self.refused("cd %s && du -sh ." % self.home)
        self.refused("cd %s && du -sh ." % self.listed)
        self.refused("cd %s && cd iowa && du -sh ../../../.." % self.work)
        self.refused("cd %s && cd iowa && du -sh %s" % (self.work, self.listed))

    def test_case_4_only_a_space_or_tab_separates_the_cd_from_its_operand(self):
        # security review: the reader split on any Unicode space, the shell does not; a word the shell reads whole is no cd here, and the counts then disagree
        for text in ("cd iowa; du -sh .", "cd\riowa; du -sh .", "cd iowa; du -sh .", "cd %s && cd iowa" % self.work):
            self.assertIsNone(w._cd_operands(text), repr(text))  # the reader gives up: every cd may go home, as before
        self.assertEqual(w._cd_operands("cd /a/b && cd\tiowa"), ["/a/b", "iowa"])
        self.allowed("cd %s && cd\tiowa && du -sh ." % self.work)

    def test_case_4_a_cd_that_can_run_more_than_once_still_goes_up_every_time(self):
        # blind review: a cd in a loop, a case arm or a function body climbs once per run; the wall adds one folder per cd, so these stay refused
        self.refused("for i in 1 2; do\ncd ..\ndone\ncat clientA/notes.txt")
        self.refused("for i in 1 2; do cd ..; done; cat clientA/notes.txt")
        self.refused("for i in 1 2; do case x in x) cd ..;; esac; done; cat clientA/notes.txt")
        self.refused("up() {\ncd ..\n}\nup; up; cat clientA/notes.txt")
        self.refused("while true; do\ncd ..\ndone\ncat clientA/notes.txt")

    def test_case_4_a_cd_word_inside_quoted_text_does_not_hide_a_bare_cd(self):
        self.refused("echo 'cd /somewhere'; cd; du -sh .")
        self.refused("cd %s && echo 'cd iowa' && cd; du -sh ." % self.work)
        self.refused("echo \"x cd y\"; cd; du -sh . > SUMS; " + PY)


if __name__ == "__main__":
    unittest.main()

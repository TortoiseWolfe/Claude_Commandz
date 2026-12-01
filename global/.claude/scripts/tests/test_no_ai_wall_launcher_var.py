"""Hub case (1 Dec 2026, the roadmap post): `cd $CLAUDE_JOB_DIR/tmp && python3 x.py > facts.txt` was refused as a write into the wall's folder.

Any variable in a `cd` operand is read as "the folder cannot be worked out", and after that a relative redirect target may be anywhere, the wall's folder included. A name
the launcher sets (CLAUDE_...) is now read from the hook's own environment when the command never assigns or reads it any other way, and the folder it names is judged like
any other cd target. Every other variable, every assignment shape, an unset name and a value that names a wall folder stay refused. Fake folders only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

POST = "python3 -I ~/.claude/scripts/session_prime_facts.py > facts.txt 2>&1; echo \"exit=$?\"; wc -c facts.txt"


class LauncherVarCd(base.Fixture):
    def setUp(self):
        super().setUp()
        self.job = os.path.join(self.tmp, "job")
        os.makedirs(os.path.join(self.job, "tmp"))
        self.walldir = os.path.join(self.home, ".claude", "no-ai-wall")
        os.makedirs(self.walldir)
        self._saved = os.environ.get("CLAUDE_JOB_DIR")
        self.addCleanup(self._unset)
        os.environ["CLAUDE_JOB_DIR"] = self.job

    def _unset(self):
        if self._saved is None:
            os.environ.pop("CLAUDE_JOB_DIR", None)
        else:
            os.environ["CLAUDE_JOB_DIR"] = self._saved

    def run_bash(self, command):
        return w.bash_writes_guarded(command, self.tmp)

    def allowed(self, command):
        self.assertFalse(self.run_bash(command), "wrongly refused: %r" % command)

    def refused(self, command):
        self.assertTrue(self.run_bash(command), "wrongly allowed: %r" % command)

    def test_the_roadmap_post_is_allowed(self):
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && " + POST)
        self.allowed("cd ${CLAUDE_JOB_DIR}/tmp && echo hi > note.md")
        self.allowed("cd $CLAUDE_JOB_DIR && echo hi > note.md")

    def test_a_value_that_names_the_wall_folder_is_still_refused(self):
        os.environ["CLAUDE_JOB_DIR"] = self.walldir
        self.refused("cd $CLAUDE_JOB_DIR && echo hi > note.md")
        os.environ["CLAUDE_JOB_DIR"] = os.path.join(self.walldir, "..", "no-ai-wall")
        self.refused("cd $CLAUDE_JOB_DIR && echo hi > note.md")
        os.environ["CLAUDE_JOB_DIR"] = self.job
        self.refused("cd $CLAUDE_JOB_DIR/../home/.claude/no-ai-wall && echo hi > note.md")

    def test_an_unset_or_odd_value_is_still_refused(self):
        os.environ.pop("CLAUDE_JOB_DIR", None)
        self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")
        for bad in ("relative/dir", self.job + "/$X", self.job + " x", self.job + "/`id`", self.job + "/*"):
            os.environ["CLAUDE_JOB_DIR"] = bad
            self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")

    def test_only_a_name_the_launcher_sets_counts(self):
        os.environ["JOB_DIR"] = self.job
        self.addCleanup(os.environ.pop, "JOB_DIR", None)
        self.refused("cd $JOB_DIR/tmp && echo hi > facts.txt")
        self.refused("cd $HOMEX/tmp && echo hi > facts.txt")

    def test_a_command_that_could_set_the_name_is_still_refused(self):
        self.refused("CLAUDE_JOB_DIR=%s; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("export CLAUDE_JOB_DIR=%s; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("read CLAUDE_JOB_DIR < x; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")
        self.refused("printf -v CLAUDE_JOB_DIR %%s %s; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("cd ${CLAUDE_JOB_DIR:=%s}/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("env CLAUDE_JOB_DIR=%s cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("eval 'CLAUDE_JOB_DIR=%s'; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt" % self.walldir)
        self.refused("source x.sh; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")
        self.refused(". x.sh; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")

    def test_a_plain_dot_argument_is_not_a_dot_command(self):
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && ls . > facts.txt")

    def test_a_write_to_a_wall_file_by_name_is_still_refused(self):
        self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > %s/x.py" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR/tmp && cd %s && echo hi > x.py" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR/tmp && cd $X && echo hi > x.py")


if __name__ == "__main__":
    unittest.main()

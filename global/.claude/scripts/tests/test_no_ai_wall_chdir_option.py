"""Hub case 7 (30 Nov 2026): a `-C DIR` option that names a folder the reader can resolve is read as that folder, not as "somewhere unknown".
_list_read_by_relative_name read every `-C` word as `env -C d cat f` (a program that runs in a folder the reader does not follow) and so put the wall's own
folder among the folders the shell might be in. A file name that matches a protected file (no_ai_wall.py) then counted as a read of it, and the one-purpose
`git -C <worktree> add global/.claude/no-ai-wall/no_ai_wall.py` that stages a repo copy was refused with the "cannot be changed from a session" message.
git and make take a plain folder after -C: it is resolved like a `cd` (for that command only). Anything else that takes -C, a --chdir option, and a folder
that is built at run time keep the wide reading. Fake folders only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w
STAGE = "global/.claude/no-ai-wall/no_ai_wall.py"  # the repo copy's path, as in the refused call


class ChdirOptionTests(base.Fixture):
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.cfg = os.path.join(self.home, ".config", "afa")
        os.makedirs(self.cfg)
        self.pfile = os.path.join(self.cfg, "no-ai-paths.txt")
        os.environ["NO_AI_PATHS_FILE"] = self.pfile
        self.paths(self.p("wall/clientA"))
        self.wallfolder = os.path.join(self.home, ".claude", "no-ai-wall")
        os.makedirs(self.wallfolder)
        self.repo = self.p("repo")  # a worktree: its own copy of the wall file lives under it
        os.makedirs(os.path.join(self.repo, "global", ".claude", "no-ai-wall"))
        self.lane = self.p("lane")
        os.makedirs(self.lane)

    # ---- the misread: a literal folder after -C of git or make ----

    def test_git_dash_C_into_a_worktree_may_stage_its_copy_of_a_wall_file(self):
        r = self.repo
        for cmd in ("git -C %s add %s" % (r, STAGE),
                    "git -C %s add %s global/.claude/scripts/tests/test_x.py" % (r, STAGE),
                    "git -C %s diff -- %s" % (r, STAGE),
                    "git -C %s diff --cached -- %s" % (r, STAGE),
                    "git -C %s status --short %s" % (r, STAGE),
                    "git -C %s add global/.claude/no-ai-wall" % r,
                    "git -C %s add no_ai_wall.py" % r,
                    "git -C repo add %s" % STAGE,  # a relative folder, from the session's folder
                    "git -C %s -C global add .claude/no-ai-wall/no_ai_wall.py" % r,  # -C repeated: each is relative to the one before
                    "git -c core.quotepath=off -C %s add %s" % (r, STAGE)):
            self.allowed(cmd, self.p(""))

    def test_make_dash_C_into_a_folder_with_a_wall_file_name_is_allowed(self):
        for cmd in ("make -C %s test" % self.repo, "make -C %s test FILE=%s" % (self.repo, STAGE), "make test -C %s no_ai_wall.py" % self.repo):
            self.allowed(cmd, self.p(""))

    # ---- what stays refused ----

    def test_a_dash_C_into_the_folder_that_holds_a_protected_file_stays_refused(self):
        for cmd in ("git -C %s add no_ai_wall.py" % self.wallfolder,
                    "git -C %s add %s" % (self.cfg, "no-ai-paths.txt"),
                    "git -C %s show HEAD:no-ai-paths.txt" % self.cfg,
                    "git -C %s -C .. add afa/no-ai-paths.txt" % self.cfg,
                    "git -C ~/.config/afa add no-ai-paths.txt",
                    "make -C %s -f no-ai-paths.txt" % self.cfg,
                    "git -C %s -C %s add no_ai_wall.py" % (self.repo, self.wallfolder)):  # the last -C wins: it ends in the wall's folder
            self.refused(cmd, self.p(""))

    def test_env_dash_C_and_chdir_into_a_protected_folder_stays_refused(self):
        for cmd in ("env -C %s cat no-ai-paths.txt" % self.cfg,
                    "env --chdir=%s cat no-ai-paths.txt" % self.cfg,
                    "env --chdir %s cat no-ai-paths.txt" % self.cfg,
                    "env -C %s cat %s" % (self.wallfolder, "no_ai_wall.py"),
                    "env -C %s git add no_ai_wall.py" % self.wallfolder,
                    "env -C %s git -C . add no_ai_wall.py" % self.wallfolder):
            self.refused(cmd, self.p(""))

    def test_a_dash_C_folder_built_at_run_time_keeps_the_wide_reading(self):
        for cmd in ("git -C $(echo %s) add no_ai_wall.py" % self.wallfolder,
                    "git -C \"$D\" add no_ai_wall.py",
                    "git -C `echo %s` add no_ai_wall.py" % self.wallfolder,
                    "git -C ~root add no_ai_wall.py",
                    "git -C %s/* add no_ai_wall.py" % os.path.dirname(self.wallfolder),
                    "git -C ../.claude/no-ai-w?ll add no_ai_wall.py"):
            self.refused(cmd, self.p(""))

    def test_other_programs_that_take_dash_C_keep_the_wide_reading(self):
        for cmd in ("tar -C %s -xf a.tar no_ai_wall.py" % self.repo, "rsync -C a no_ai_wall.py", "mytool -C %s no_ai_wall.py" % self.repo):
            self.refused(cmd, self.p(""))

    def test_the_ways_the_blind_review_found_past_a_loose_reading_stay_refused(self):
        """Blind review of the case 7 fix: git and make move or change the folder in ways a word-by-word reading misses."""
        wf, cfg, r = self.wallfolder, self.cfg, self.repo
        os.symlink(os.path.join(self.home, ".claude"), self.p("lnk"))  # a link: git and make follow it before a .., a cd does not
        for cmd in ("git --git-dir %s/.git -C %s checkout -- no_ai_wall.py" % (r, wf),        # an option with its value in the next word hid the real -C
                    "git --work-tree %s -C %s checkout -- no_ai_wall.py" % (wf, r),
                    "git --git-dir=%s/.git --work-tree=%s checkout -- no_ai_wall.py" % (r, wf),  # no -C at all: it was never read on main either
                    "git --namespace x -C %s checkout -- no_ai_wall.py" % wf,
                    "git -c 'user.name=A B' --git-dir=%s/.git -C %s checkout -- no_ai_wall.py" % (r, wf),  # a quoted word with a blank split into inner words
                    "git -c core.worktree=%s -C %s checkout -- no_ai_wall.py" % (wf, r),
                    "make -C %s 'V= -C /tmp' -f no-ai-paths.txt" % cfg,
                    "make -C %s -o -C /tmp -f no-ai-paths.txt" % cfg,                          # -o takes the next word as its value
                    "make -C %s -f no-ai-paths.txt -- -C /tmp" % cfg,
                    "make -C /tmp -C%s -f no-ai-paths.txt" % cfg,                              # an attached -C is a folder change too
                    "make -C /tmp -kC %s -f no-ai-paths.txt" % cfg,
                    "make -C /tmp --directory=%s -f no-ai-paths.txt" % cfg,
                    "make -C /tmp --dir=%s -f no-ai-paths.txt" % cfg,
                    "make -C%s -f /tmp/mk no_ai_wall.py" % wf,
                    "git -C %s/../.claude/no-ai-wall add no_ai_wall.py" % self.p("lnk"),        # a .. after a link: the text says one folder, the program lands in another
                    "git -C %s/lnk/../no-ai-wall add no_ai_wall.py" % self.home):
            self.refused(cmd, self.p(""))
        self.refused("git -C '' add no_ai_wall.py", self.p(""))
        self.refused("git -C %s add no_ai_wall.py" % self.p("lnk/no-ai-wall"), self.p(""))   # a link into the wall's folder

    def test_a_git_commit_message_with_a_substitution_and_a_wall_name_is_not_widened(self):
        """git with no -C is read as before: its message may hold a $( or a wall file's name."""
        self.allowed("git -C %s commit -m 'fix no_ai_wall.py reading'" % self.repo, self.p(""))
        self.allowed("git commit -m \"$(cat msg.txt) no_ai_wall.py\"", self.repo)

    def test_the_git_dash_C_reading_does_not_reach_the_next_command(self):
        self.refused("git -C %s status; cat no-ai-paths.txt" % self.repo, self.cfg)
        self.refused("git -C %s status && cd %s && cat no-ai-paths.txt" % (self.repo, self.cfg), self.p(""))


if __name__ == "__main__":
    unittest.main()

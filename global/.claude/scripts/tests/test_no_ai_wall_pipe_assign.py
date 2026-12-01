"""A plain assignment after a pipeline is still a plain assignment (1 Dec 2026, hub item 2, the sound-gate lane's 30 Nov 10:16 PM call). Fake folders only; every name is made up.

The call: `git worktree remove X 2>&1|tail -2; git branch -D b 2>&1|tail -1`, a line `L=<lane folder>; W=<worktree>`, git -C $W fetch/merge/push, `rm -f $L/g.out`, then
`cd $L && nohup bash -c '... > g.out 2>&1' &`. Nothing in it touches the no-AI list, the wall's folder or a settings file, and the wall refused it whole. The cause:
_resolve_vars stopped trusting every later assignment at the first statement that ended in | && || or &, so the `|tail` on line one made `$L` unknown, `cd $L` landed
nowhere the wall could read, and the relative redirect that followed failed closed. A statement that ENDS in a pipe does not make the lines after the pipeline
conditional. Only an assignment that itself sits behind && || | or & (or inside a block) is conditional, and that one is still not recorded."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class AssignmentAfterAPipeline(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.lane = os.path.join(self.home, ".claude", "state", "lanes", "2026-11-30-sound-gate")
        self.wt = os.path.join(self.home, "repos", ".worktrees", "x--ask-lane")
        self.ear = os.path.join(self.home, "repos", ".worktrees", "x--ear-page")
        self.main = os.path.join(self.home, "repos", "x")
        for d in (self.lane, self.wt, self.main):
            os.makedirs(d)

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.main}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    def the_call(self, lead="cd %s && " % "{main}"):
        body = ("git worktree remove %s 2>&1|tail -2; git branch -D feat/b 2>&1|tail -1\n"
                "L=%s; W=%s\n"
                "git -C $W fetch -q origin main && git -C $W merge -q --no-edit origin/main 2>&1 | tail -3; git -C $W push -q origin HEAD 2>&1 | tail -2; git -C $W log --oneline -1\n"
                "rm -f $L/gate376.out\n"
                "cd $L && nohup bash -c 'sleep 90; until ! gh pr checks 376 -R X/Y 2>&1 | grep -q pending; do sleep 60; done; "
                "python3 ~/.claude/scripts/merge_gate.py 376 -R X/Y > gate376.out 2>&1' >/dev/null 2>&1 &" % (self.ear, self.lane, self.wt))
        return lead.format(main=self.main) + body

    def test_the_refused_call_is_allowed(self):
        self.allowed(self.the_call())
        self.allowed(self.the_call(lead=""))

    def test_a_pipeline_line_before_the_assignment_is_allowed(self):
        self.allowed("git status 2>&1|tail -1\nL=%s\ncd $L && echo x > g.out" % self.lane)
        self.allowed("git status 2>&1 | tail -1\nL=%s\ncd $L && bash -c 'echo x > g.out'" % self.lane)
        self.allowed("git status|tail -1\nL=%s\ncd \"$L\" && bash -c 'echo x > g.out'" % self.lane)
        self.allowed("git status && git log | tail -1; L=%s; cd $L && echo x > g.out" % self.lane)

    # ---- what is real stays refused ----
    def test_a_pipeline_before_a_real_change_to_the_wall_is_still_refused(self):
        wall = w.wall_dir()
        self.refused("git status 2>&1|tail -1\nW=%s; cd $W; echo x > no_ai_wall.py" % wall)
        self.refused("git status 2>&1|tail -1\nL=%s\ncd $L && bash -c 'echo x > no_ai_wall.py'" % wall)
        self.refused("git status|tail -1\nL=%s; S=$L; cd $S\necho x > no_ai_wall.sh" % wall)

    def test_an_assignment_behind_a_connector_is_still_not_recorded(self):
        wall = w.wall_dir()
        safe = self.lane
        self.refused("git status 2>&1|tail -1\nL=%s\ntrue && L=%s; cd $L; echo x > no_ai_wall.py" % (safe, wall))
        self.refused("git status 2>&1|tail -1\nL=%s\nfalse || L=%s; cd $L; echo x > no_ai_wall.py" % (safe, wall))
        self.refused("git status 2>&1|tail -1\nL=%s\nsleep 1 & L=%s; cd $L; echo x > no_ai_wall.py" % (safe, wall))
        self.refused("git status 2>&1|tail -1\nL=%s\ncat x | L=%s; cd $L; echo x > no_ai_wall.py" % (safe, wall))
        self.refused("git status 2>&1|tail -1\nL=%s\nif true; then L=%s; fi; cd $L; echo x > no_ai_wall.py" % (safe, wall))

    def test_a_connector_assignment_that_would_move_the_folder_is_not_recorded(self):
        """Blind review: the safe value comes AFTER the wall's, behind a connector. Recorded, `L=<safe>` would replace the wall's value and the cd would leave the wall
        in the text the check reads, while bash (where the && or || did not run the assignment) cds into it."""
        wall = w.wall_dir()
        safe = self.lane
        for conn in ("false &&", "true ||", "sleep 1 &", "cat x |"):
            self.refused("git status 2>&1|tail -1\nL=%s\n%s L=%s; cd $L; echo x > no_ai_wall.py" % (wall, conn, safe))
        self.refused("git status 2>&1|tail -1\nL=%s\nfalse &&\nL=%s\ncd $L; echo x > no_ai_wall.py" % (wall, safe))

    def test_a_subshell_or_substitution_that_reassigns_a_name_reads_the_inner_value(self):
        """Blind review: `(W=<wall>; cd $W; ...)` ran the substitution with the OUTER W before the inner assignment dropped it, so the cd read as the safe folder."""
        wall = w.wall_dir()
        safe = self.lane
        self.refused("git status|tail -1\nW=%s; (W=%s; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("git status|tail -1\nW=%s; X=$(W=%s; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("W=%s; (W=%s; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("W=%s; `W=%s; cd $W; echo x > no_ai_wall.py`" % (safe, wall))

    def test_a_subshell_that_rebinds_a_name_without_naming_it_is_not_substituted(self):
        """Security review of the same change: eval, read, declare -n and printf -v inside ( .. ) or `..` bind a name held in another, so no value may be written into
        that statement. $NAME stays unresolved and the write check fails closed."""
        wall = w.wall_dir()
        safe = self.lane
        self.refused("X=W; W=%s; (eval \"$X=%s\"; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("git status|tail -1\nX=W; W=%s; (eval \"$X=%s\"; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("X=W; W=%s; (read $X <<< %s; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("X=W; W=%s; (printf -v $X %%s %s; cd $W; echo x > no_ai_wall.py)" % (safe, wall))
        self.refused("X=W; W=%s; `eval \"$X=%s\"; cd $W; echo x > no_ai_wall.py`" % (safe, wall))

    def test_case_14_a_worktree_add_with_a_pipeline_then_a_read_of_the_repo_copy_is_allowed(self):
        """Case 14 (1 Dec 2026, this lane's own refused call, refused whole by the wall installed before PR 384): `git worktree add ... 2>&1 | tail -2; W=<worktree>;
        git -C $W log; sed -n 1,2p $W/global/.claude/no-ai-wall/no_ai_wall.py`. Each piece alone was allowed; the pipeline before the assignment made $W unknown. The
        file read is a copy in a repo checkout, not the live wall's folder."""
        add = "cd %s && git fetch -q origin main && git worktree add -q -b fix/b %s origin/main 2>&1 | tail -2; " % (self.main, self.wt)
        self.allowed(add + "W=%s; git -C $W log --oneline -1; sed -n 730,800p $W/global/.claude/no-ai-wall/no_ai_wall.py" % self.wt)
        self.allowed(add + "W=%s; git -C $W log --oneline -1\nsed -n 730,800p $W/global/.claude/no-ai-wall/no_ai_wall.py" % self.wt)

    def test_a_write_to_the_wall_inside_a_subshell_or_substitution_through_a_name_is_refused(self):
        """Blind review of PR 384 (second): 384 stopped writing known values into a ( .. ) or backtick statement, and the write check lets any operand that starts with `$`
        through, so these three, refused before 384, were allowed. The statement is now also read with the parent's values written in."""
        wall = w.wall_dir()
        self.refused("W=%s; (echo x > $W/no_ai_wall.py)" % wall)
        self.refused("W=%s; echo $(cp x $W/no_ai_wall.py)" % wall)
        self.refused("W=%s; `rm $W/no_ai_wall.sh`" % wall)
        self.refused("git status|tail -1\nW=%s; (echo x > $W/no_ai_wall.py)" % wall)
        self.refused("W=%s; X=$(tee $W/no_ai_wall.py < /dev/null)" % wall)

    def test_a_subshell_that_reads_a_safe_name_is_still_allowed(self):
        safe = self.lane
        self.allowed("W=%s; (echo x > $W/out.txt)" % safe)
        self.allowed("W=%s; echo $(date) > $W/out.txt" % safe)

    def test_an_unknown_name_after_a_pipeline_keeps_the_folder_unresolved(self):
        wall = w.wall_dir()
        self.refused("git status 2>&1|tail -1\nS=$W/x; cd $S; echo x > no_ai_wall.py", cwd=wall)


if __name__ == "__main__":
    unittest.main()

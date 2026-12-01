"""A lane's docker run behind docker-heavy.sh is not a change to the wall (30 Nov 2026, hub case 6, the band-tracks lane). Fake folders only; every name is made up.

The band-tracks lane's call (an assignment line, a cd into its work folder, then `timeout N docker-heavy.sh ... -- docker run ... -v $W:/out ... python3 -I clips.py
> clips4.out 2>&1`) had run fine earlier the same day and was then refused as a change to the no-AI list, the wall's folder or a settings file. Nothing in it
touched any of them. The cases here are that call and its near neighbours; the second half proves what is real is still refused."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class DockerRunBehindTheHeavyScript(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:  # the wall's own files exist on a real machine; the fake home needs them for the protected-file check
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.lane = os.path.join(self.home, ".claude", "state", "lanes", "2026-11-29-band-tracks")
        self.work = os.path.join(self.lane, "work")
        os.makedirs(os.path.join(self.work, "step11"))
        os.makedirs(os.path.join(self.home, ".claude", "scripts"), exist_ok=True)
        self.heavy = os.path.join(self.home, ".claude", "scripts", "docker-heavy.sh")
        self.clips = os.path.join(self.home, "repos", "x--score-tracks", "public", "audio", "performance", "count-me-in")

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.work}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    def the_call(self, tail="> clips4.out 2>&1; echo clips rc=$?; tail -15 clips4.out"):
        return ("W=%s; S=$W/step11; cd $S\n"
                "timeout 1200 %s --light --mem 6g --cpus 2 --timeout 1200 --tag band-tracks-clips -- \\\n"
                "  docker run --rm --network none --user 1000:1000 -e HOME=/tmp -v $W:/out -v %s:/r:ro --entrypoint python3 sound-board-ear:local -I /out/step11/clips.py %s"
                % (self.work, self.heavy, self.clips, tail))

    def test_the_refused_call_is_allowed(self):
        self.allowed(self.the_call())

    def test_the_same_call_with_literal_paths_is_allowed(self):
        self.allowed("cd %s/step11 && timeout 1200 %s --light -- docker run --rm -v %s:/out --entrypoint python3 sound-board-ear:local -I /out/step11/clips.py > clips4.out 2>&1"
                     % (self.work, self.heavy, self.work))
        self.allowed("timeout 1200 %s --light -- docker run --rm -v %s:/out --entrypoint python3 sound-board-ear:local -I /out/step11/clips.py" % (self.heavy, self.work))

    def test_a_report_line_that_quotes_the_guard_message_is_allowed(self):
        """Refused call 2 of the same lane: the --text of a report line held the guard's own words (the wall's folder, the settings files) as a quoted message."""
        report = os.path.join(self.lane, "report.md")
        text = ("hook refused the clips.py docker run: no-ai wall: the no-AI list, the wall's own folder (~/.claude/no-ai-wall) and the settings files cannot be changed "
                "from a session. Edit them outside the model. (whole-song capture rc=0)")
        self.allowed("python3 %s/.claude/scripts/report_line.py set %s --state BLOCKED --text \"%s\"; head -c 400 %s" % (self.home, report, text, report))

    # ---- what is real stays refused ----
    def test_a_real_change_to_the_wall_is_still_refused_in_the_same_shape(self):
        wall = w.wall_dir()
        self.refused("W=%s; cd $W; echo x > %s/no_ai_wall.py" % (self.work, wall))
        self.refused("cd %s && timeout 5 %s --light -- docker run --rm -v %s:/out alpine sh -c 'x'; cp /tmp/a %s/no_ai_wall.sh" % (self.work, self.heavy, self.work, wall))
        self.refused("W=%s; S=$W/step11; cd $S\ncp x %s/no-ai-wall-guard.py" % (self.work, wall))
        self.refused("cd %s && echo x > clips4.out; echo y >> %s/no_ai_wall.py" % (self.work, wall))

    def test_an_unknown_name_in_the_assignment_keeps_the_folder_unresolved(self):
        """`S=$W/step11` with $W never set must not be read as a known folder: the cd stays unresolved and a relative write stays refused."""
        wall = w.wall_dir()
        self.refused("S=$W/step11; cd $S; echo x > no_ai_wall.py", cwd=wall)
        self.refused("S=$W/step11; cd $S\necho x > no_ai_wall.py", cwd=wall)

    def test_a_home_folder_value_put_mid_word_by_a_name_keeps_the_write_refused(self):
        """Blind review of this change: bash expands the tilde where W is assigned, so S=/$W is //home/u/.claude/no-ai-wall; read as the literal /~/.claude/.. the cd
        went to a folder that is not the wall's. A tilde that is not the first character of a value built from a name is never recorded."""
        self.refused("W=~/.claude/no-ai-wall; S=/$W; cd $S; echo x > no_ai_wall.py")
        self.refused("W=~; S=/$W/.claude/no-ai-wall; cd $S; echo x > no_ai_wall.py")
        self.refused("X=/; W=~/.claude/no-ai-wall; S=$X$W; cd $S; echo x > no_ai_wall.py")

    def test_an_assignment_run_in_a_subshell_or_in_the_background_is_not_recorded(self):
        wall = w.wall_dir()
        self.refused("cd %s; S=no-ai-wall; S=/tmp & cd $S; echo x > no_ai_wall.py" % os.path.dirname(wall))
        self.refused("cd %s; W=x; S=/tmp | true; cd $S; echo x > no_ai_wall.py" % wall)

    def test_names_the_shell_sets_on_its_own_are_not_trusted(self):
        wall = w.wall_dir()
        self.refused("OLDPWD=/tmp; cd %s; cd /tmp; cd $OLDPWD; echo x > no_ai_wall.py" % wall)
        self.refused("PWD=/tmp/x; cd %s; cd $PWD; echo x > no_ai_wall.py" % wall)
        self.refused("cd %s; IFS=.; S=/tmp/a.b; cd $S; echo x > no_ai_wall.py" % wall)

    def test_a_name_that_points_at_the_wall_folder_keeps_a_relative_write_refused(self):
        wall = w.wall_dir()
        self.refused("W=%s; S=$W; cd $S; echo x > no_ai_wall.py" % wall)
        self.refused("W=%s; S=$W/; cd $S; echo x > no_ai_wall.sh" % wall)


if __name__ == "__main__":
    unittest.main()

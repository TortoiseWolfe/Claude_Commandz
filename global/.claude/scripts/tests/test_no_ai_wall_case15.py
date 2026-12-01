"""Case 15 and the connector hole (1 Dec 2026, lane rule-g). Fake folders only; every name is made up.

Case 15: `gh issue create ... --body "$(cat <<'EOF' ... EOF)"` was refused whole when the body's PROSE held `echo x > $W/no_ai_wall.py` and `cd $W`. The body is a message
handed to gh, but the wall read a command substitution as code, so the heredoc lines were judged as shell: `cd $W` (unknown folder) and a write to a `$W/<wall file>`.
A quoted-tag heredoc that `cat` prints as the one argument of gh issue|pr --body or git commit -m is data, and is now read as the message it is.
Anything else (an unquoted tag, a line after the tag, bash -c, echo, a second command) is read as before.

The connector hole (second blind review of PR 384): a write operand that starts with an unresolved `$NAME` passed whenever the name's value was not recorded (`true && W=<wall>`,
`(W=<wall>; ...)`, `export W`, a heredoc line). An unresolved `$NAME/<file>` whose last part names a wall file, the list, or a settings*.json is now refused."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

PROSE = ("Found by a review. `true && W=<wall folder>; echo x > $W/no_ai_wall.py` is allowed: _resolve_vars never records an assignment behind && || | or &, "
         "so `$W` stays as written. Only a relative operand after `cd $W` fails closed.\n\nNeeds a test per connector (&&, ||, |, &) and `cond && X=y; echo > $X`.\n\nLane: x, 1 Dec 2026.")


class Case15AndConnectorHole(base.Fixture):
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

    def sub(self, lead, body=PROSE, tag="'EOF'", end="EOF", tail=""):
        return "%s\"$(cat <<%s\n%s\n%s\n)\"%s" % (lead, tag, body, end, tail)

    # ---- case 15 ----
    def test_case_15_a_gh_issue_body_through_cat_heredoc_is_a_message(self):
        title = "--title \"x: an assignment behind && or || is dropped\" "
        self.allowed(self.sub("gh issue create -R X/Y " + title + "--body "))
        self.allowed(self.sub("gh issue create -R X/Y " + title + "--body ", tail=" 2>&1 | tail -1"))
        self.allowed(self.sub("gh pr create -R X/Y --base main " + title + "--body "))
        self.allowed(self.sub("gh issue comment 5 -R X/Y --body "))
        self.allowed(self.sub("git commit -q -m "))
        self.allowed(self.sub("cd %s && git commit -q -m " % self.safe))

    def test_case_15_a_real_write_beside_the_body_is_still_refused(self):
        wall = os.path.join(self.wall, "no_ai_wall.py")
        self.refused(self.sub("gh issue create -R X/Y --title t --body ", tail="; echo x > %s" % wall))
        self.refused("echo x > %s; " % wall + self.sub("gh issue create -R X/Y --title t --body "))
        self.refused(self.sub("gh issue create -R X/Y --title t --body ", body="x") + "\nrm %s" % wall)

    def test_case_15_only_the_plain_message_form_is_data(self):
        wall = os.path.join(self.wall, "no_ai_wall.py")
        code = "cd $W\necho x > $W/no_ai_wall.py"
        self.refused(self.sub("bash -c ", body="echo x > %s" % wall))                        # a shell runs it
        self.refused(self.sub("gh issue create -R X/Y --title t --body ", body="$(echo x > %s)" % wall, tag="EOF"))   # unquoted tag: the body expands
        self.refused(self.sub("echo ", body=code))                                           # not a message option
        self.refused(self.sub("gh issue create -R X/Y --title t --label ", body=code))      # not the body option
        self.refused(self.sub("gh issue create -R X/Y --title t --body ", body="x\nEOF\necho y > %s" % wall))  # the tag ends the heredoc early; the rest is code
        self.refused("FOO=1 " + self.sub("gh issue create -R X/Y --title t --body ", body="x") + "; echo x > %s" % wall)

    def test_case_15_a_tag_on_the_first_body_line_ends_the_heredoc_and_the_rest_is_code(self):
        wall = os.path.join(self.wall, "no_ai_wall.py")
        lead = "gh issue create -R X/Y --title t --body "
        self.refused(self.sub(lead, body="EOF\necho x > %s" % wall))      # bash ends the heredoc at once; the next line runs inside $( )
        self.refused(self.sub(lead, body="EOF\nEOF\necho x > %s" % wall))
        self.allowed("%s\"$(cat <<'EOF'\nEOF\n)\"" % lead)               # an empty message is still a message
        self.allowed(self.sub(lead, body="a\n\nEOFX\n EOF\nb"))           # lines that only contain the tag do not end it

    def test_case_15_a_fold_cannot_start_inside_another_heredoc_or_after_an_odd_quote(self):
        wall = os.path.join(self.wall, "no_ai_wall.py")
        empty = "git commit -m \"$(cat <<'EOF'\nEOF\n)\"; echo x > %s; : \"$(cat <<'EOF'\nEOF\n)\"" % wall
        self.refused(empty)                                                    # the first fold ends at the first tag line, not the last
        self.refused("cat > /dev/null <<'X'\ngit commit -m \"$(cat <<'EOF'\nX\necho x > %s; cat > /dev/null <<'Y'\nEOF\n)\"\nY" % wall)
        self.refused("echo 'a\ngit commit -m \"$(cat <<'EOF'\nx\nEOF\n)\"\n'; echo x > %s" % wall)
        self.refused("echo \\'\ngit commit -m \"$(cat <<'EOF'\nx\nEOF\n)\"; echo x > %s" % wall)

    def test_a_copy_of_a_wall_file_into_an_unresolved_folder_is_refused(self):
        self.refused("true && D=%s; cp /tmp/no_ai_wall.py $D/" % self.wall)
        self.refused("true && D=%s; mv /tmp/no_ai_wall.sh $D/" % self.wall)
        self.allowed("cp /tmp/notes.md $D/")
        self.allowed("cp /tmp/no_ai_wall.py /tmp/backup/")                     # plain, known destination outside the wall

    # ---- case 16: band-tracks, 4:05 AM 1 Dec, a refused command that names no wall folder (file refused-wall-0405.txt in that lane) ----
    def test_case_16_band_tracks_page_folder_clip_cut_and_helper_script(self):
        L = os.path.join(self.home, ".claude", "state", "lanes", "2026-11-29-band-tracks")
        G = os.path.join(self.home, "repos", ".worktrees", "scripthammer-stage-play--score-tracks", "public", "audio", "performance", "count-me-in")
        command = (
            "L=%s; D=$L/work/step14/reed-page; mkdir -p $D/site/clips $D/data/answers && chmod 777 $D/data $D/data/answers; G=%s; "
            "timeout 120 docker run --rm --cpus 1 --memory 1g --network none --user 1000:1000 -v $D/site/clips:/o -v $G:/g:ro --entrypoint ffmpeg sound-board-ear:local "
            "-y -v error -ss 26.29 -t 20.426 -i /g/reed.mp3 -c:a libmp3lame -b:a 192k -metadata comment=\"music made with AI\" /o/reed-5a6b7b3-bars9-16.mp3 "
            "&& ls -la $D/site/clips; cp $L/work/step13/switch-page/nginx.conf $D/nginx.conf\n"
            "cat > $L/work/step13/m2game.py <<'E'\nimport sys, json\nsys.path.insert(0, \"/out\"); sys.path.insert(0, \"/out/step12\")\nimport numpy as np, librosa\n"
            "import wind_meter as M, wind_meter2 as M2\nx = librosa.load(sys.argv[1], sr=M.SR, mono=True)[0]\n"
            "x = x[:int((M.T0 + 28 * M.BAR) * M.SR)] if len(sys.argv) > 2 else x\nprint(sys.argv[1], json.dumps(M2.measure(x)))\nE\n"
            "cd $L/work/step12; cp ../step13/m2game.py ./m2game.py; cp ../step13/readback.py ./readback.py 2>/dev/null; "
            "timeout 600 ./run2.sh /out/step12/m2game.py /r/reed.mp3 crop 2>&1 | grep -v Warn") % (L, G)
        self.allowed(command)

    def test_case_16_values_known_before_a_heredoc_hold_after_it_and_a_sourced_heredoc_ends_the_trust(self):
        self.allowed("L=%s; cat > $L/m.py <<'E'\nprint(1)\nE\ncd $L; cp a b" % self.safe)
        self.refused("W=%s; cat > /dev/null <<'E'\nx\nE\ncd $W; cp a b" % self.wall)                       # a known wall folder is still read after the body
        self.refused("W=%s; cat > /dev/null <<'E'\nx\nE\necho x > $W/no_ai_wall.py" % self.wall)
        self.refused("W=%s; . /dev/stdin <<'E'\nW=%s\nE\ncd $W; cp a b" % (self.safe, self.wall))            # the sourced body rebinds W; the trust ends there
        self.refused("W=%s; . /dev/stdin <<'E'\nW=%s\nE\necho x > $W/no_ai_wall.py" % (self.safe, self.wall))

    def test_case_16_a_heredoc_the_wall_cannot_read_as_bash_does_keeps_the_old_reading(self):
        # bash and the wall must agree where the body ends; where they might not, nothing after the heredoc's line is resolved and the relative write fails closed
        for head in ("echo \"<<'E'\"",                       # the marker sits inside double quotes: no heredoc at all
                     "echo hi # <<'E'",                      # in a comment
                     "cat > /dev/null <<'E'x",               # a quoted tail makes the delimiter Ex, not E
                     "cat > /dev/null <<E-F"):               # a hyphenated delimiter is E-F
            cmd = "W=%s; %s\nW=%s\nE\ncd $W\necho x > f\nE\n" % (self.safe, head, self.wall)
            self.refused(cmd)

    # ---- the connector hole ----
    def test_a_name_that_only_starts_like_home_is_another_variable(self):
        self.refused("echo x > $HOMEX/settings.json")
        self.refused("echo x > ${HOMEDIR}/no_ai_wall.py")

    def test_a_glob_brace_or_split_last_part_that_can_name_a_wall_file_is_refused(self):
        for call in ("echo x > $W/no_ai_wal?.py", "rm $W/no_ai_*.py", "rm $W/no_ai_wall.{py,sh}", "echo x > $W/no_ai_w\"\"all.py",
                     "echo x > $W/no_ai_w'a'll.sh", "rm $W/settings*.json", "rm $W/*.py", "echo x > $W/[n]o_ai_wall.py"):
            self.refused(call)

    def test_a_glob_that_cannot_name_a_wall_file_is_allowed(self):
        self.allowed("echo x > $OUT/result-*.json")
        self.allowed("rm $TMP/*.log")
        self.allowed("cp a $DEST/{a,b}.md")

    def test_a_write_through_an_unrecorded_name_to_a_wall_file_is_refused(self):
        wall = self.wall
        for call in (
            "true && W=%s; echo x > $W/no_ai_wall.py",
            "false || W=%s; rm $W/no_ai_wall.sh",
            "W=%s; (true); echo x > $W/no_ai_wall.py",
            "W=%s; export W; echo x > $W/no_ai_wall.py",
            "(W=%s; echo x > $W/no_ai_wall.py)",
            "W=%s; cat > $W/no_ai_wall.py <<EOF\nx\nEOF",
            "W=%s; cp x ${W}/no-ai-wall-guard.py",
            "W=%s; tee $W/wall_cleanup.py < /dev/null",
            "W=%s; echo x >> \"$W/no_ai_wall.py\"",
        ):
            self.refused(call % wall)
        self.refused("echo x > $UNSET/settings.json")
        self.refused("echo x > ${UNSET}/settings.local.json")

    def test_a_write_through_a_name_to_an_ordinary_file_is_allowed(self):
        self.allowed("true && W=%s; echo x > $W/out.txt" % self.safe)
        self.allowed("echo x > $OUT/result.json")
        self.allowed("cp a $DEST/notes.md")
        self.allowed("W=%s; echo x > $W/out.txt" % self.safe)

    # ---- blind review round 3 ----
    def test_a_hash_in_the_lead_or_before_a_message_heredoc_means_it_is_a_comment_and_the_body_is_code(self):
        wall = os.path.join(self.wall, "no_ai_wall.py")
        self.refused("git tag #x -m \"$(cat <<'E'\nrm %s\nE\n)\"" % wall)
        self.refused("true # ; git commit -q -m \"$(cat <<'E'\nrm %s\nE\n)\"" % wall)
        self.allowed("git commit -q -m \"$(cat <<'E'\nnotes about %s\nE\n)\"" % wall)  # the plain form stays a message

    def test_an_unquoted_heredoc_body_that_rebinds_a_name_does_not_keep_the_values_known_before_it(self):
        obf = self.wall[:-3] + "${Z}" + self.wall[-3:]
        self.refused("D=\ncat <<E\n${D:=%s}\nE\ncp /tmp/x/no_ai_wall.py $D/" % obf)
        self.refused("D=\ncat <<E\n${D:=%s}\nE\ncp /tmp/x/a $D/settings.json" % obf)

    # ---- case 17 ----
    def _lane(self):
        lane = os.path.join(self.home, ".claude", "state", "lanes", "x", "work", "step6")
        os.makedirs(os.path.join(lane, "src"), exist_ok=True)
        return lane

    def _in(self, cwd, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}, w.load_paths())

    def test_case_17_a_listing_with_dotdot_beside_a_grep_that_names_files_is_not_a_walk(self):
        lane = self._lane()
        self.paths(self.p("wall/clientA"), os.path.join(self.home, ".claude", "state", "lanes", "x", "secret"))
        for call in ("cd %s; ls ../../ | grep -n x; grep -rn q f.sh", "cd %s; ls ..; grep -rn q f.sh", "cd %s; echo ../../; grep -rn q f.sh",
                     "cd %s; ls ../../; grep -r q f.sh src/try.sh 2>/dev/null | head -3 | cut -c1-300"):
            r = self._in(lane, call % lane)
            self.assertIsNone(r, "wrongly refused: %r -> %s" % (call, r))

    def test_case_17_a_search_that_really_walks_into_the_folder_is_still_refused(self):
        lane = self._lane()
        self.paths(self.p("wall/clientA"), os.path.join(self.home, ".claude", "state", "lanes", "x", "secret"))
        for call in ("cd %s; ls ..; grep -rn q ../..", "cd %s; ls ../../ | xargs grep -rn q", "cd %s; ls ..; grep -rn q $(echo ../..)",
                     "cd %s/../..; ls ..; grep -rn q", "cd %s; grep -rn q ../../", "cd %s; ls ../..; find ../.. -name x",
                     # a later command could take its roots from stdin, a loop or a variable: the listing's words keep counting (security review)
                     "cd %s; ls ../..; du --files0-from=-", "cd %s; ls ../.. | while read d; do grep -rn q f.sh; done",
                     "cd %s; ls ../..; for d in a; do grep -rn q f.sh; done", "cd %s; ls ../..; grep -rn q f.sh $X",
                     "cd %s; ls ../..; grep -rn q f.sh < /dev/null", "cd %s; ls ../..; du --files0=- ", "cd %s; ls ../..; du --files0-f=-",
                     "cd %s; ls ../..; tar -cT - ", "cd %s; ls ../..; find -files0-from - ",
                     "cd %s; sh -c 'ls ../..; grep -rn q f.sh'", "cd %s; ls ../..; zip -@ x.zip", "cd %s; ls ../..; tar cTf - x.tar",
                     "cd %s; ls ../..; tar -I x -rn", "cd %s; ls ../..; rg -n q f.sh"):
            r = self._in(lane, call % lane)
            self.assertIsNotNone(r, "wrongly allowed: %r" % call)


if __name__ == "__main__":
    unittest.main()

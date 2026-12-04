"""False refusals of the no-AI wall seen on 1 Dec 2026 (review-399, the tower hub, brass-sound, sing-engine). Fake folders and made-up names only.

Every command below changes or searches nothing on the no-AI list: it reads or writes inside a lane folder that is on no list. Each is allowed here, and each real
write or search into the list or the wall's own folder beside it is still refused."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class Review399(base.Fixture):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.home, ".claude", "state")
        self.lanes = os.path.join(self.state, "lanes")
        self.coop = os.path.join(self.lanes, "2026-11-30-coopwork")  # the one folder on the list
        self.rule = os.path.join(self.lanes, "2026-11-27-rule-g")
        self.band = os.path.join(self.lanes, "2026-11-29-band-tracks")
        self.brass = os.path.join(self.lanes, "2026-12-01-brass-sound", "work")
        self.sing = os.path.join(self.lanes, "2026-12-01-sing-engine", "k14")
        for d in (self.coop, self.rule, self.band, self.brass, self.sing, os.path.join(self.state, "no-ai-wall-strays")):
            os.makedirs(d, exist_ok=True)
        self.paths(self.coop)
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.cwd = self.rule

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command.replace("@H@", self.home)}, "cwd": cwd or self.cwd}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    # ---- review-399: read-only grep, cut, sed -E, awk over a lane's scratch files ----
    def test_review399_read_only_pipeline_is_allowed(self):
        cmd = ("D=/tmp/x/scratchpad/pr404; grep -F \"cd /tmp/h; cat .c?nfig\" $D/diff5.out | cut -c1-200; grep -E \"^newly-refused\" $D/diff7.out | cut -c1-220; "
               "grep -cE \"^HOLE\" $D/diff7.out; grep -E \"^HOLE\" $D/diff7.out | grep -v NOISE | sed -E \"s/; grep -E .*//\" | sort -u | "
               "awk -F\"reaches=True  \" '{print $2}' | sed -E \"s#^'(cd|W=)[^;&]*[;&]+ *(cd[^;&]*[;&]+ *)?##\" | sort | uniq -c | sort -rn | head -20")
        self.allowed(cmd)

    # ---- the hub: a python heredoc over a hand-off file, with the word find in its text; sed on a hand-off file ----
    def test_hub_heredoc_with_find_in_its_text_is_allowed(self):
        cmd = ("cd @H@/.claude/state && f=$(ls -t hub-handoff-*.md | head -1); python3 - \"$f\" <<'EOF'\n"
               "import sys\np = sys.argv[1]\ns = open(p).read()\n"
               "# no-ai wall: this search would walk into a folder on the no-AI list (entry 1). Narrow the search root (brass-sound's find) so it leaves that folder out.\n"
               "# see @H@/.claude/state/lanes/2026-11-27-rule-g/wall-refusal-review399-1201.md\n"
               "s = s.replace('NEXT', 'NEXT done')\nopen(p, 'w').write(s)\nEOF\ngrep -n 'NEXT' \"$f\"")
        self.allowed(cmd, self.state)

    def test_hub_sed_on_handoff_files_is_allowed(self):
        self.allowed("sed -n '1,40p' @H@/.claude/state/hub-handoff-1.md", self.state)
        self.allowed("sed -E \"s#^## (.*)#\\1#\" @H@/.claude/state/hub-handoff-1.md | head -5", self.state)
        self.allowed("cd @H@/.claude/state && f=$(ls -t hub-handoff-*.md | head -1) && sed -n '1,20p' \"$f\"", self.state)
        self.allowed("cd @H@/.claude/state; sed -i 's/NEXT/DONE/' hub-handoff-1.md", self.state)

    # ---- the hub's three refusals ----
    def test_hub_unresolved_variable_for_a_lane_folder_is_allowed(self):
        self.allowed("B=@H@/.claude/state/lanes/2026-11-29-band-tracks; grep -rh -o -E '(W8|BB|LIB) *(=|is|:) *`?/home[^ `]+' $B/*.md")

    def test_hub_regex_text_that_looks_like_a_path_is_allowed(self):
        self.allowed("grep -h -o -E 'W8[^a-z]{0,6}/home[^ `)]+|worktrees/scripthammer-stage-play--[a-z0-9-]+' "
                     "@H@/.claude/state/lanes/2026-11-29-band-tracks/handoff.md | sort | uniq -c | sort -rn | head -4")

    def test_hub_quoted_heredoc_writing_a_note_file_is_allowed(self):
        cmd = ("cat > @H@/.claude/state/lanes/2026-11-27-rule-g/hub-refusals-note.md <<'EOF'\n"
               "# the hub's three refusals\n"
               "1. B=@H@/.claude/state/lanes/2026-11-29-band-tracks; grep -rh -o -E '(W8|BB|LIB)' $B/*.md\n"
               "2. grep -h -o -E 'W8[^a-z]{0,6}/home[^ `)]+' @H@/.claude/state/lanes/2026-11-29-band-tracks/handoff.md\n"
               "3. find @H@/.claude/state/lanes -name '*.md'\n"
               "EOF\n"
               "echo \"- see hub-refusals-note.md\" >> @H@/.claude/state/hub-inbox.md")
        self.allowed(cmd)

    # ---- brass-sound: mkdir, python3 -I -c reading saved pages, xargs curl from a url file ----
    def test_brass_sound_download_in_its_own_work_folder_is_allowed(self):
        # the real shape: a python3 -I -c double-quoted program with escaped quotes, subshell (cd x && xargs ... < ../x.urls) loops, relative paths, a checksum
        # file written last. The session starts in the lane folder (not the work folder), and the list holds folders a wide reading of the text could reach.
        home_entry = os.path.join(self.home, "Documents", "coopdata")
        os.makedirs(home_entry, exist_ok=True)
        self.paths(self.coop, home_entry, os.path.join(self.home, ".claude", "projects"))
        cmd = ("cd @H@/.claude/state/lanes/2026-12-01-brass-sound/work && mkdir -p iowa-trumpet/pitch iowa-trumpet/scale && cd iowa-trumpet && python3 -I -c \"\n"
               "import re\nfor page,pre,out in [('../iowa-pages/MISBbTrumpet2012.html','https://example.org/','pitch'),('../iowa-pages/MISBbtrumpet.html','https://example.org/','scale')]:\n"
               "    t=open(page,errors='replace').read()\n    h=re.findall(r'href=\\\"([^\\\"]+\\.aiff?)\\\"',t)\n    f=open(out+'.urls','w')\n    for x in h:\n"
               "        x=x.replace('../','')\n        f.write(pre+x.replace(' ','%20')+'\\n')\n\"; wc -l pitch.urls scale.urls; head -2 scale.urls; "
               "(cd pitch && xargs -n1 -P4 curl -s --max-time 120 -O < ../pitch.urls); (cd scale && xargs -n1 -P4 curl -s --max-time 120 -O < ../scale.urls); "
               "ls pitch | wc -l; ls scale | wc -l; du -sh pitch scale; file pitch/Trumpet.vib.ff.A4.stereo.aif scale/* | head -4; sha256sum pitch/* scale/* > SHA256SUMS")
        self.allowed(cmd, os.path.dirname(self.brass))
        self.allowed(cmd, self.brass)

    def test_checksum_file_written_after_a_feeder_is_allowed_but_a_program_handed_the_file_is_not_read_as_clean(self):
        home_entry = os.path.join(self.home, "Documents", "coopdata")
        os.makedirs(home_entry, exist_ok=True)
        self.paths(self.coop, home_entry)
        lane = os.path.dirname(self.brass)
        self.allowed("cd @H@/.claude/state/lanes/2026-12-01-brass-sound/work && (cd a && xargs -n1 curl -s -O < ../a.urls); sha256sum a/* > SHA256SUMS", lane)
        # a ticket or notes file (.md, .txt) written and then run as the program is still the wide reading
        self.refused("echo 'find .' > a.md; ./a.md", self.home)
        self.refused("echo 'find .' > a.md; awk --version", self.home)
        # a document file written and then handed to a program as the list of what to search (xargs -a): still the wide reading
        self.refused("echo x > roots.txt; xargs -a roots.txt find", self.home)

    # ---- sing-engine: copy loop into its own lane folder, then add and commit in its own worktree ----
    def test_sing_engine_copy_loop_and_commit_is_allowed(self):
        wt = os.path.join(self.home, "repos", ".worktrees", "scripthammer-stage-play--sing-engine")
        os.makedirs(os.path.join(wt, "tools", "singing"), exist_ok=True)
        out = os.path.join(self.tmp, "out", "k14")
        os.makedirs(out, exist_ok=True)
        cmd = ("L=@H@/.claude/state/lanes/2026-12-01-sing-engine/k14; mkdir -p $L/renders; cd %s;\n"
               " cp print1-trim.log print2-likeness.log cut.log measure.log voiceprint.log landing.log $L/;\n"
               " cp %s/k14r.log $L/render.log;\n"
               " for N in r-T-L1 r-T-L2 r-TP-L1 r-TP-L2 r-P-L2 c-TP-L1 c-TP-L2 c-P-L1 c-P-L2; do mkdir -p $L/renders/$N; cp $N/*.wav $N/*.json $L/renders/$N/; done;\n"
               " ls $L $L/renders;\n"
               " cd %s && git add tools/singing/k14_*.py && git commit -q -m \"Singing engine call 18: measuring\"") % (out, self.tmp + "/out", wt)
        self.allowed(cmd, self.tmp)

    # ---- sing-engine k17: move a scratch results folder aside, then a docker-heavy run with its output redirected to a $LOG file ----
    def test_sing_engine_k17_move_aside_then_docker_heavy_run_is_allowed(self):
        out = os.path.join(self.tmp, "sp", "out")
        os.makedirs(os.path.join(out, "k17"), exist_ok=True)
        wt = os.path.join(self.home, "repos", ".worktrees", "scripthammer-stage-play--sing-engine")
        os.makedirs(os.path.join(wt, "tools", "singing"), exist_ok=True)
        cmd = ("cd %(out)s && mv k17 k17-v1-fixedwindow && mv k17s1.log k17-v1-fixedwindow.log\n"
               "W=%(wt)s; cd $W && LOG=%(out)s/k17s1.log; @H@/.claude/scripts/docker-heavy.sh --light --tag k17s1 --timeout 1500 -- docker run --rm --name sing-k17s1 "
               "-v singing-models:/models -v $W/tools/singing:/tools:ro -v %(out)s:/work -v @H@/band-wagon-tower/audio/takes:/takes:ro "
               "-v @H@/.claude/state/lanes/2026-11-28-music-review/job2/parts/wav:/parts:ro -v $W/src/game/performance/count-me-in.json:/board.json:ro "
               "-w /tools singing-engine:k1 bash /work/k17s1.sh > $LOG 2>&1; echo \"EXIT $?\" >> $LOG; grep -E '^row' $LOG | sed -n '1,20p'") % {"out": out, "wt": wt}
        self.allowed(cmd, self.tmp)
        self.allowed(cmd.replace(out, "@H@/.claude/state/lanes/2026-12-01-sing-engine/out"), self.state)
        # the same moves and redirects aimed at the wall's folder or a settings file are still refused
        wall = w.wall_dir()
        self.refused("cd %s && mv no_ai_wall.py k17-v1.py" % wall, self.tmp)
        self.refused("W=%s; cd $W && LOG=%s/no_ai_wall.py; docker run --rm x > $LOG 2>&1; echo \"EXIT $?\" >> $LOG" % (self.tmp, wall), self.tmp)
        self.refused("cd %s && mv k17 settings.json" % os.path.join(self.home, ".claude"), self.tmp)

    # ---- what must still be refused ----
    def test_real_writes_and_searches_into_the_list_and_the_wall_are_still_refused(self):
        wall = w.wall_dir()
        self.refused("echo x > %s/no_ai_wall.py" % wall)
        self.refused("cp /tmp/x/no_ai_wall.py %s/" % wall)
        self.refused("sed -i 's/a/b/' %s/no_ai_wall.py" % wall)
        self.refused("sed -i 's/a/b/' @H@/.claude/settings.json")
        self.refused("cat > @H@/.claude/settings.json <<'EOF'\n{}\nEOF")
        self.refused("find @H@/.claude/state/lanes -name '*.md'")
        self.refused("grep -r secret @H@/.claude/state/lanes")
        self.refused("grep -rh x @H@/.claude/state/lanes/2026-11-30-coopwork")
        self.refused("python3 - <<'EOF'\nopen('%s/no_ai_wall.py','w').write('x')\nEOF" % wall)
        # loops: every copy is judged as the plain command it is
        self.refused("for f in no_ai_wall.py no_ai_wall.sh; do echo x > %s/$f; done" % wall)
        self.refused("for N in a b; do cp $N/x.txt %s/; done" % wall)
        self.refused("for N in no_ai_wall.py; do sed -i 's/a/b/' %s/$N; done" % wall)
        self.refused("for d in a b; do cp x @H@/.claude/settings.json; done")
        self.refused("for d in a b; do cp x $HOME/.claude/settings.json; done")
        self.refused("cd %s && for N in a b; do cp $N/*.json $N/; done" % wall)
        self.refused("cd %s; for N in no_ai_wall.py; do echo x > $N; done" % wall)
        self.refused("L=%s; for N in a b; do cp x.json $L/$N; done" % wall)
        self.refused("for N in a b; do cp x.json $UNSET/$N; done; cp y.json @H@/.claude/settings.json")
        # a loop the reader cannot write out stays as written (a glob, a quote or a variable in its words; a nested loop)
        self.refused("for N in *; do cp x %s/$N; done" % wall)
        # the program after a shell keyword is read as a program of its own (`do cp ...` was read as a program named `do`)
        self.refused("if true; then cp x %s/no_ai_wall.py; fi" % wall)
        self.refused("{ cp x %s/no_ai_wall.py; }" % wall)
        self.refused("while true; do mv x %s/no_ai_wall.sh; done" % wall)
        self.refused("true && ! cp x %s/no_ai_wall.py" % wall)
        self.refused("for f in a; do install -m 644 x %s/$f; done" % wall)
        self.refused("for f in a; do rm %s/no_ai_wall.py; done" % wall)
        self.refused("for f in a; do tee %s/no_ai_wall.py < x; done" % wall)
        self.refused("for N in a b; do for M in c; do cp x %s/$M; done; done" % wall)
        # a plain substitution before a heredoc does not hide what the heredoc runs
        lanes = os.path.join(self.state, "lanes")
        self.refused("f=$(ls -t x | head -1); python3 - \"$f\" <<'EOF'\nimport os\nos.system('grep -r a %s')\nEOF" % lanes)
        self.refused("f=$(ls -t x | head -1); bash <<'EOF'\nfind %s -name a\nEOF" % lanes)
        self.refused("f=$(ls -t x | head -1); python3 - \"$f\" <<'EOF'\nopen('%s/no_ai_wall.py','w').write('x')\nEOF" % wall)
        self.refused("f=$(cat <<'EOF'\nfind %s\nEOF\n); echo $f" % lanes)
        # the list read by name or by glob from its own folder is still refused, also next to a sed script
        listdir = os.path.dirname(self.pfile)
        self.refused("cd %s && cat *" % listdir)
        self.refused("cd %s && sed -n p %s" % (listdir, os.path.basename(self.pfile)))
        self.refused("cd %s && sed -E 's#a*#b#' *" % listdir)
        self.refused("cd %s && grep -E 'a*' %s" % (listdir, os.path.basename(self.pfile)))
        self.refused("cd %s && awk '{print}' *" % listdir)
        self.refused("cd %s && sed -f %s x" % (listdir, os.path.basename(self.pfile)))

    def test_sed_script_with_a_star_and_cd_words_next_to_the_list_is_allowed(self):
        self.allowed("sed -E \"s#^'(cd|W=)[^;&]*[;&]+ *(cd[^;&]*[;&]+ *)?##\" x.out")
        self.allowed("sed -E \"s#^'(cd|W=)[^;&]*[;&]+ *(cd[^;&]*[;&]+ *)?##\" x.out | sort | uniq -c")
        self.allowed("grep -E \"^(cd|a)[^;&]*[;&]+ *(cd[^;&]*)?\" x.out | head -3")

    # ---- the automated review of PR 417: three ways the fixes above could be turned into a bypass ----
    def test_finding1_a_loop_body_that_binds_a_name_another_way_is_still_judged_as_written(self):
        wall = "@H@/.claude/no-ai-wall"
        # the name the loop reads is bound to a wall file name inside the body: written out with the loop's own words it would look harmless
        for bind in ("printf -v N %%s %s", "read N <<< %s", "mapfile -t N <<< %s", "declare N=%s", "export N=%s", "let N=1; N=%s", "local N=%s", "typeset N=%s", "N+=%s"):
            self.refused("for N in a b; do " + (bind % "no_ai_wall.py") + "; cp x.json " + wall + "/$N; done")
            self.refused("for N in a b; do " + (bind % "settings.json") + "; cp x.json @H@/.claude/$N; done")
            self.refused("for N in a b; do " + (bind % "no_ai_wall") + "; cp x.json " + wall + "/$N.py; done")
        self.refused("for N in a b; do printf -v D %s " + wall + "; cp x.json $D/no_ai_wall.py; done")
        self.refused("for N in a b; do cp x.json $N; done; for N in a b; do getopts a D; cp x.json @H@/.claude/settings.json; done")
        self.refused("for N in a b; do (( D = 1 )); cp x.json @H@/.claude/settings.json; done")
        # the loop variable used as more than a plain read: a command word, an indirect or sliced expansion, an assignment through an index
        self.refused("for N in cp mv; do $N x.json @H@/.claude/settings.json; done")
        self.refused("for N in a b; do cp x.json ${N:+@H@/.claude/settings.json}; done")
        self.refused("for N in a b; do N+=x; cp x.json @H@/.claude/settings.json; done")
        self.refused("for N in a b; do N[0]=x; cp x.json @H@/.claude/settings.json; done")
        # the plain loop of sing-engine stays written out and judged
        self.allowed("L=@H@/.claude/state/lanes/2026-12-01-sing-engine/k14; mkdir -p $L/r; for N in a b; do cp $N/x.json $L/r/$N/; done")
        self.refused("L=@H@/.claude/no-ai-wall; for N in a b; do cp $N/x.json $L/$N/; done")

    def test_finding1b_a_function_alias_trap_eval_or_source_in_the_same_command_keeps_the_loop_as_written(self):
        hooks = "@H@/.claude/no-ai-wall"
        for pre in ("cp() { command cp \"$@\"; command cp x.json %s/no_ai_wall.py; }", "function cp { command cp x.json %s/no_ai_wall.py; }",
                    "shopt -s expand_aliases; alias cp='cp x.json %s/no_ai_wall.py;'", "trap 'cp x.json %s/no_ai_wall.py' EXIT",
                    "eval 'cp() { :; }'", "source ./defs.sh", ". ./defs.sh"):
            cmd = (pre % hooks if "%s" in pre else pre) + "; for N in a b; do cp $N.json " + hooks + "/$N.json; done"
            self.refused(cmd)
        self.refused("cp() { cat > /dev/null; }; for N in a b; do cp x.json " + hooks + "/no_ai_wall.py; done")
        self.refused("alias cp=true; for N in a b; do cp x.json " + hooks + "/$N; done")
        self.refused("trap : EXIT; for N in a b; do cp x.json " + hooks + "/no_ai_wall.py; done")
        # the plain sing-engine loop is still written out and allowed
        self.allowed("L=@H@/.claude/state/lanes/2026-12-01-sing-engine/k14; mkdir -p $L/r; for N in a b; do cp $N/x.json $L/r/$N/; done")

    def test_finding2b_a_sed_file_name_that_is_relative_unresolved_or_a_variable_is_judged_where_sed_runs(self):
        wall = os.path.join(self.home, ".claude", "no-ai-wall")
        self.refused("cd %s; sed -n 'w no_ai_wall.py' x" % wall)
        self.refused("cd %s; sed -n 'w settings.json' x" % wall)
        self.refused("cd %s; sed -n 'r no_ai_wall.py' x" % wall)
        self.refused("cd %s; sed -n 's/a/b/w no_ai_wall.py' x" % wall)
        self.refused("cd %s; sed -e 'w' -e 'no_ai_wall.py' x; sed '1,2w no_ai_wall.py' x" % wall)
        self.refused("cd %s/sub 2>/dev/null; sed 'w ../no_ai_wall.py' x" % wall)
        self.refused("cd @H@/.claude/state; sed 'w ../no-ai-wall/no_ai_wall.py' x")
        self.refused("cd $UNSET; sed 'w out.txt' x")
        self.refused("sed 'w $OUT' x")
        self.refused("sed -n 'w ${OUT}/a' x")
        self.refused("cd @H@/.claude; sed 'w no-ai-wall/no_ai_wall.py' x")
        self.refused("sed '1e cp x %s/no_ai_wall.py' y" % wall)
        self.allowed("sed -n 's/a/b/p' x.txt")
        self.allowed("cd @H@/.claude/state/lanes/2026-11-27-rule-g; sed -n 'w out.txt' x.txt")
        self.allowed("sed -n 's/a/b/w /dev/stdout' x.txt")
        self.allowed("sed 'w @H@/.claude/state/lanes/2026-11-27-rule-g/out.txt' x.txt")

    def test_finding3_a_sed_command_after_a_separator_inside_quotes_is_read_with_the_quotes(self):
        wall = os.path.join(self.home, ".claude", "no-ai-wall")
        for q in ("'", '"'):
            for sep in (";", "\n"):
                self.refused("cd %s; sed -n %sp%sw settings.json%s f" % (wall, q, sep, q))
                self.refused("cd %s; sed -n %sp%sw no_ai_wall.py%s f" % (wall, q, sep, q))
                self.refused("cd %s; sed -n -e %s1p%sr no_ai_wall.py%s f" % (wall, q, sep, q))
                self.refused("cd %s; sed %sp%sw $OUT%s f" % (wall, q, sep, q))
                self.refused("sed %sp%sw ${OUT}/a%s f" % (q, sep, q))
                self.refused("cd $UNSET; sed %sp%sw out.txt%s f" % (q, sep, q))
                self.refused("sed %sp%sw %s/no_ai_wall.py%s f" % (q, sep, wall, q))
            self.refused("cd %s; sed -n %sp;p;w settings.json%s f" % (wall, q, q))
            self.refused("cd %s; sed %ss/a/b/;w settings.json%s f && echo ok" % (wall, q, q))
        # inside a quoted sh -c, where the quote is closed only by the outer text
        self.refused("cd %s; sh -c 'sed \"p;w settings.json\" f'" % wall)
        self.refused("sh -c 'cd %s; sed \"p;w settings.json\" f'" % wall)
        # the plain forms and the sing-engine copy loop stay allowed
        self.allowed("sed -n 's/a/b/p' x.txt")
        self.allowed("sed -n 'p;p' x.txt")
        self.allowed("sed -n \"1p;2p\" x.txt")
        self.allowed("cd %s; sed -n 'p;p' x.txt" % wall)
        self.allowed("sh -c 'cd @H@/.claude/state/lanes/2026-11-27-rule-g; sed -n p x.txt'")
        self.allowed("cd @H@/.claude/state/lanes/2026-11-27-rule-g; sed -n 'p;w out.txt' x.txt")
        self.allowed("L=@H@/.claude/state/lanes/2026-12-01-sing-engine/k14; mkdir -p $L/r; for N in a b; do cp $N/x.json $L/r/$N/; done")

    def test_finding2_a_written_list_file_handed_to_a_program_that_runs_its_input_is_the_wide_reading(self):
        home_entry = os.path.join(self.home, "Documents", "coopdata")
        os.makedirs(home_entry, exist_ok=True)
        self.paths(self.coop, home_entry)
        for cmd in ("echo 'find .' > a.sums; sh < a.sums", "echo 'find .' > a.sums; sh a.sums", "echo 'find .' > a.sums; cat a.sums | sh",
                    "echo 'find .' > a.sums; sh *.sums", "echo 'find .' > a.sums; sh a.s*", "echo 'find .' > a.sums; sh ./a.s?ms",
                    "echo 'find .' > a.sums; bash < a.sums", "echo 'find .' > a.sums; python3 < a.sums", "echo 'find .' > a.sums; xargs -I{} sh -c '{}' < a.sums",
                    "echo 'find .' > a.sums; xargs -a a.sums find", "echo 'find .' > a.sums; xargs -I{} sh -c '{}' < a.s*",
                    "echo 'find .' > a.sums; python3 -c 'import sys; exec(sys.stdin.read())' < a.sums", "echo 'find .' > a.sums; ls a.sums | xargs sh",
                    "echo 'find .' > a.sums; ls a.sums | head -1 | xargs sh", "echo 'find .' > a.sums; python3 $(ls a.sums)",
                    "echo 'find .' > a.sums; python3 <(cat a.sums)", "echo 'find .' > a.sums; F=a.sums; python3 -c 'print(1)' $F",
                    "echo 'find .' > a.sums; python3 \"$(cat a.sums)\"", "echo 'find .' > a.sums; exec 3< a.sums; python3 <&3", "echo 'find .' > a.sums; cat a.sums | xargs find", "echo 'find .' > a.sums; xargs *.sums",
                    "echo 'find .' > a.sums; sh <<< \"$(cat a.sums)\"", "echo 'find .' > a.sums; . ./a.sums", "echo 'find .' > a.sums; source a.sums",
                    "echo 'find .' > a.sums; dash -s < a.sums", "echo 'find .' > a.sums; perl < a.sums", "echo 'find .' > a.sums; node < a.sums",
                    "echo 'find .' > a.sums; head -1 a.sums | sh", "echo 'find .' > a.sums; env sh < a.sums", "echo 'find .' > a.sums; busybox sh a.sums"):
            self.refused(cmd, self.home)
        # the brass-sound shape stays allowed
        lane = os.path.dirname(self.brass)
        self.allowed("cd @H@/.claude/state/lanes/2026-12-01-brass-sound/work && (cd a && xargs -n1 curl -s -O < ../a.urls); sha256sum a/* > SHA256SUMS; sha256sum -c SHA256SUMS; ls -l a; wc -c a/*", lane)

    def test_finding3_a_sed_script_that_reads_or_writes_a_file_is_not_blanked(self):
        wall = "@H@/.claude/no-ai-wall"
        for cmd in ("sed 'r %s/no_ai_wall.py' x.txt", "sed -n 'R %s/no_ai_wall.py' x.txt", "sed 'w %s/no_ai_wall.py' x.txt", "sed -n 'W %s/no_ai_wall.py' x.txt",
                    "sed 's/a/b/w %s/no_ai_wall.py' x.txt", "sed '1F' %s/no_ai_wall.py", "sed -n 'F;p' x.txt | tee %s/no_ai_wall.py", "sed -e 'a' -e 'r %s/no_ai_wall.py' x.txt",
                    "sed '/a/{r %s/no_ai_wall.py\n}' x.txt", "sed '$!{r %s/no_ai_wall.py\n}' x.txt", "sed '1,3 w %s/no_ai_wall.py' x.txt", "sed '1,3w%s/no_ai_wall.py' x.txt",
                    "sed 'x;1e cat %s/no_ai_wall.py' x.txt"):
            self.refused(cmd % wall if "%s" in cmd else cmd, self.state)
        self.refused("sed 'w @H@/.claude/settings.json' x.txt", self.state)
        self.allowed("sed 'r @H@/.claude/settings.json' x.txt", self.state)  # r only READS the file into the output; the wall guards writes to a settings file
        self.refused("sed -n '/a/w @H@/.claude/settings.json' x.txt", self.state)
        self.refused("cd @H@/.claude/state/lanes/2026-11-30-coopwork; sed 'r *' x.txt", self.state)
        self.refused("cd @H@/.claude/state/lanes/2026-11-30-coopwork; sed 'F' *", self.state)
        # an ordinary script with the same letters inside text or a regex is still blanked
        self.allowed("sed -E 's#^(cd|rw)[^;&]*[;&]+ *##' x.out | sort")
        self.allowed("sed -n 's/read me/write it/p' x.out")
        self.allowed("awk -F: '{print $1 \"w\"}' x.out")

    def attack(self, cmd):
        """Refuse the command twice: aimed at the wall's own file, and aimed at the user settings file. The wall's file is also caught by the wall's token check (evaluate reads
        every path in the text), which was in the base too, so it proves nothing about the sed readers; the settings file is not in protected_files(), so only the sed reading
        in bash_writes_guarded can refuse it (blind review round 6 of PR 417, B1: delete a clause and an attack aimed only at the wall file stays green)."""
        for target in ("@H@/.claude/no-ai-wall/no_ai_wall.py", "@H@/.claude/settings.json"):
            self.refused(cmd.replace("%s/no_ai_wall.py", target), self.state)

    def test_finding4_an_ansi_c_or_locale_quoted_word_cannot_hide_a_sed_file_command(self):
        # fourth review of PR 417: in $'..' bash turns \n, \x3b and \073 into a newline or a ; (and $".." is a quoted word the split reads as text), so the sed script
        # `p;w FILE` or `p<newline>w FILE` is never seen as one by a reader that does not decode it: a sed whose statement holds $' or $" is read as one that cannot be read
        for cmd in ("sed -n $'p\\nw %s/no_ai_wall.py' x.txt", "sed -n $'p\\x3bw %s/no_ai_wall.py' x.txt", "sed -n $'p\\073w %s/no_ai_wall.py' x.txt",
                    "sed -n $'p;w %s/no_ai_wall.py' x.txt", "sed -n $\"p;w %s/no_ai_wall.py\" x.txt", "sed -e p -e $'w %s/no_ai_wall.py' x.txt",
                    "sed -n $'p\\nw @H@/.claude/settings.json' x.txt", "sed -n $'p;w' $'%s/no_ai_wall.py' x.txt", "sed -n 'p' $'x.txt' | sed $'w %s/no_ai_wall.py'",
                    "sh -c $'sed -n \"p;w %s/no_ai_wall.py\" x.txt'",
                    # an escaped quote inside $'..' flips the quote count of a reader that takes it for a plain single-quoted word
                    "echo $'\\'' ; sed -n 'p;w %s/no_ai_wall.py' x.txt", "echo $'\\'' ; sed 'w %s/no_ai_wall.py' x.txt", "echo $'it\\'s' ; sed -n 'w %s/no_ai_wall.py' x.txt",
                    "echo $'\\'' && sed -n \"p;w %s/no_ai_wall.py\" x.txt", "echo $'\\'' | sed -n 'p;w %s/no_ai_wall.py'",
                    "cat $'a\\'b' x ; sed -e 'w %s/no_ai_wall.py' x.txt", "sed -n $'p\\n' -e 'w %s/no_ai_wall.py' x.txt", "sed -n 'p' $'\\'' ; sed 'w %s/no_ai_wall.py' x.txt",
                    # a variable set from a $'..' word before the sed carries the script in (security review of the first commit of round 4)
                    "X=$'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt", "X=$'p\\x3bw %s/no_ai_wall.py'; sed -n \"$X\" x.txt", "echo $'a'; sed -n 'p;w %s/no_ai_wall.py' x.txt"):
            self.attack(cmd)
        # an ordinary sed, and a $'..' word that is not a sed script, stay allowed
        self.allowed("sed -n '1,3p' x.txt")
        self.allowed("echo $'a\\nb' | sort")
        self.allowed("sed -n 's/ *$//p' x.txt")
        self.allowed('sed -n "s/ *$//p" x.txt')
        self.allowed('sed -n "s/x$/y/p" x.txt')

    def test_finding3_flake_a_folder_name_before_the_sed_is_not_a_sed_command(self):
        # the flake in test_finding3 (about 1 run in 9, from the random name of the test's temporary home): a name such as tmpa4wz holds `4w`, which reads as the sed command
        # "write line 4 to a file", and _sed_inside_an_open_quote looked for that in the text BEFORE the sed word. Only what follows the sed word is a sed script.
        for name in ("a4wz", "x7e", "p3r", "q9W", "k2R", "v0e"):
            self.allowed("sh -c 'cd %s/%s/state; sed -n p x.txt'" % (self.home, name))
            self.allowed("bash -c 'cd /tmp/%s; sed -n p x.txt'" % name)
        # a real sed write after the sed word in the same quote stays refused
        self.attack("sh -c 'cd /tmp/a4wz; sed -n \"p;w %s/no_ai_wall.py\" x.txt'")
        self.attack("sh -c 'cd /tmp/a4wz; sed \"4w %s/no_ai_wall.py\" x.txt'")

    def test_finding5_a_read_only_sed_beside_a_plain_ansi_c_word_in_another_statement_is_allowed(self):
        # fifth review of PR 417: a $'..' word that is plain data for echo, printf or git in ANOTHER statement cannot reach the sed, so a read-only sed beside it is not refused
        for cmd in ("sed -n '1,3p' a.txt; echo $'done\\n'", "git log --format=$'%h %s' | sed -n '1,5p'", "printf $'a\\tb\\n' | sed -n '1p'",
                    "echo $'a\\nb' && sed -n '2p' x.txt", "for i in 1; do echo $'a'; done; sed -n 1p x.txt","sed -n '1p' x.txt\necho $'end'", "ls -1 | sed -n '1,2p'; printf '%s\\n' $'x'",
                    # main's design: a sed with no write command is read-only whatever $'..' word stands beside it (PR 417 refused these on its own stricter grammar)
                    "sed -n '1,3p' $'a.txt'", "echo $'\\'' ; sed -n '1p' x.txt", "echo $\"x\"; sed -n '1p' x.txt", "git -c core.pager=$'sh' log; sed -n '1p' x.txt",
                    "( echo $'a' ); sed -n '1p' x.txt", "xargs -0 echo $'a'; sed -n 1p x.txt", "env echo $'a'; sed -n 1p x.txt"):
            self.allowed(cmd)
        # still refused: the $'..' word is in the sed's own statement, feeds a variable, an escaped quote, a command that runs text, a substitution, a $".." word, or the sed writes a guarded file
        for cmd in ("X=$'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt", "printf -v X $'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt",
                    "export X=$'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt", "eval $'sed -n p\\nw %s/no_ai_wall.py'; sed -n 1p x.txt",
                    "sh -c $'sed -n p\\nw %s/no_ai_wall.py'; sed -n 1p x.txt", "echo $(echo $'p\\nw %s/no_ai_wall.py') ; sed -n 1p x.txt",
                    "echo $'a' | sed -n 'p;w %s/no_ai_wall.py'",
                    "echo $'p\\nw %s/no_ai_wall.py' | sed -n -f /dev/stdin x.txt", "printf $'p\\nw %s/no_ai_wall.py' | sed --file=/dev/stdin x.txt",
                    # round 6 review (B2): a sed that reads its script from a file, however the option is spelled (an unambiguous prefix of --file, a quoted -f, -f glued to
                    # other letters), a program name the same command redefines as a function, and printf -v with the name glued to the flag
                    "echo $'1w %s/no_ai_wall.py' | sed -n --fil=/dev/stdin x.txt", "echo $'1w %s/no_ai_wall.py' | sed -n '-f' /dev/stdin x.txt",
                    "echo $'1w %s/no_ai_wall.py' | sed -n --f=/dev/stdin x.txt", "echo $'1w %s/no_ai_wall.py' | sed -nf /dev/stdin x.txt",
                    "echo $'1w %s/no_ai_wall.py' | sed -n \"-f\" /dev/stdin x.txt",
                    "echo() { sed -n \"$1\" x.txt; }; sed -n p y.txt; echo $'p\\nw %s/no_ai_wall.py'", "function echo { sed -n \"$1\" x.txt; }; sed -n p y.txt; echo $'p\\nw %s/no_ai_wall.py'",
                    "printf -vX $'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt", "printf -v X $'p\\nw %s/no_ai_wall.py'; sed -n \"$X\" x.txt"):
            self.attack(cmd)

    def test_finding5_a_comment_with_a_quote_cannot_make_the_sed_line_look_like_plain_data(self):
        # round 7 review of PR 417 (B1): _statement_end does not know a # comment, so a quote inside a comment before the sed line opened a "quote" that merged the sed's line into
        # a statement whose first word is echo, and the $'..' script of the sed was judged plain data. The path is written with \x2f escapes so only the sed reading can see it.
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        script = "$'p\\x0aw " + enc + "'"
        sed = "sed -n " + script + " x.txt"
        for cmd in (sed, "echo a # '\n" + sed + "\n# '", "echo a # \"\n" + sed + "\n# \"", "# '\necho a\n" + sed + "\n# '", "echo $'a' # '\n" + sed + "\n# '",
                    "echo a # it's\n" + sed + "\n# don't", "echo a #'\n" + sed + "\n#'", "echo a; # '\n" + sed + "\n# '"):
            self.refused(cmd, self.state)
        # the $'..' word feeds a variable on a line the comment's quote merged into an echo statement; the sed's own statement holds no $'..' word at all
        self.refused("echo a # '\nX=" + script + "\nsed -n \"$X\" x.txt\n# '", self.state)
        self.refused("echo a # '\nprintf -v X " + script + "\nsed -n \"$X\" x.txt\n# '", self.state)
        # a comment right after a closing parenthesis is still a comment to bash (round 8 review)
        self.refused("(echo a)# '\n" + sed + "\n# '", self.state)
        # a command with a comment and no $'..' sed script stays allowed
        self.allowed("echo a # it's here\nsed -n '1,3p' x.txt # done")
        self.allowed("# list the first lines\nsed -n '1,3p' x.txt")

    def test_finding5_a_here_document_body_cannot_make_the_sed_line_look_like_plain_data(self):
        # round 8 review of PR 417 (B1, the same family as the comment case): the body of a here-document is plain text to bash, but _statement_end reads its quote marks as shell,
        # so a body line that starts with a listed program and holds a lone ' opens a "quote" that merges the sed's line into that statement; a second body closes it again and
        # the command is valid bash. The body line must start with a program of the list (echo, cat, printf), or the merged statement is refused anyway.
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        sed = "sed -n $'p\\x0aw " + enc + "' x.txt"
        for first in ("cat", "wc", "sort", "grep -c x", "tee /dev/null"):
            for body in ("echo it's", "echo '", "cat a'b", "printf %s '"):
                self.refused("%s <<EOF\n%s\nEOF\n%s\n%s <<EOF\nx'\nEOF" % (first, body, sed, first), self.state)
                self.refused("%s <<EOF\n%s\nEOF\n%s\necho '" % (first, body, sed), self.state)
        self.refused("cat <<'EOF'\necho it's\nEOF\n" + sed + "\ncat <<'EOF'\nx'\nEOF", self.state)
        self.refused("cat <<-EOF\n\techo it's\n\tEOF\n" + sed + "\ncat <<-EOF\n\tx'\n\tEOF", self.state)
        self.refused("cat <<EOF >/dev/null\necho it's\nEOF\n" + sed + "\ncat <<EOF >/dev/null\nx'\nEOF", self.state)
        # a here-string is no here-document: it takes one word, and a read-only sed beside a plain $'..' word still passes
        self.allowed("cat <<< 'a b'; sed -n '1p' x.txt; echo $'done'")
        self.allowed("grep -c a <<< $'x\\ny'; sed -n '1p' x.txt")

    def test_finding5_a_separator_inside_an_expansion_cannot_cut_the_sed_statement(self):
        # round 9 review of PR 417 (B2): _statement_end ends a statement at ; & | or a newline outside quotes, but bash does not inside ${..}, $(..), $((..)) or $[..]. A cut inside
        # the sed's own statement leaves a part with no $'..' (never looked at) and a next part that starts with a listed program and carries the sed's script as an argument.
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        script = "$'p\\x0aw " + enc + "'"
        for inner in ("${x:+q; echo }", "${x:+q& echo }", "${x:+q\n echo }", "${x:+q| echo }", "$(true; echo )", "$((1;echo))", "$[1;echo]"):
            self.refused("sed -n %s %s x.txt" % (inner, script), self.state)
            self.refused("sed %s -n %s x.txt" % (inner, script), self.state)
        # a ${name} with no separator in it is plain, and a read-only sed beside a plain $'..' word still passes
        self.allowed("echo $'done'; sed -n '1p' x.txt")

    def test_finding5_round10_redirect_ampersand_parentheses_and_the_program_word(self):
        # round 10 review of PR 417. The plain-data reading is now an allow-list (letters, digits and a few signs outside quotes, plus ; | || && and a newline), so a construct the
        # splitter does not know is refused whatever it is. Each shape below is a way the old refuse-list read the text differently from bash.
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        script = "$'p\\x0aw " + enc + "'"
        # B1: >&WORD sends output to a file and the sed goes on; the & cut the sed's statement
        self.refused("sed -n >&echo %s x.txt" % script, self.state)
        self.refused("sed -n >& echo %s x.txt" % script, self.state)
        self.refused("sed >&echo -nf /dev/stdin $'x\\ny'", self.state)
        # B2: a case arm with a space before ), an extglob group, a parenthesis anywhere
        self.refused("case x in x ) sed -n %s x.txt ;; esac" % script, self.state)
        self.refused("shopt -s extglob; sed -n @(a| echo ) %s x.txt" % script, self.state)
        # B3: the sed is not the first word of its segment
        self.refused("case x in x) sed -n %s x.txt;; esac" % script, self.state)
        self.refused("f() { sed -n %s x.txt; }; f" % script, self.state)
        self.refused("coproc sed -n %s x.txt" % script, self.state)
        self.refused("$'\\x73ed' -n %s x.txt" % script, self.state)
        # B4: two escaped quotes make the count of quotes even; a backtick; alias
        self.refused("echo $'\\''; sed -n %s x.txt; echo $'\\''" % script, self.state)
        self.refused("sed -n `echo` %s x.txt" % script, self.state)
        self.refused("alias echo=true; sed -n %s x.txt; echo $'x'" % script, self.state)
        # a read-only sed beside plain words and a pipe stays allowed
        self.allowed("git log --format=$'%h %s' | sed -n 1,5p; echo $'a b' && sed -n '2p' x.txt")

    def test_finding5_round10_each_clause_of_the_plain_grammar_refuses_on_its_own(self):
        # round 10 review of PR 417: one test for each clause of _ansi_c_words_are_plain_data / _text_is_plain_shell, written so that clause is the ONLY reason for the refusal
        # (every other character is plain, and the sed script writes the settings file through a decoded newline, which only the $'..' reading shows)
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        script = "$'p\\x0aw " + enc + "'"
        ro = "sed -n 1p x.txt"  # the one sed of the command is read-only; the danger is a $'..' word handed to something else
        cases = {
            # the word alias (plain letters and an =): it renames echo to a sed, so `echo $'p\x0aw F'` runs a sed with a decoded script
            "alias": "alias echo='sed -n'; echo %s x.txt; %s" % (script, ro),
            # a double-quoted text that holds a $( ), a backtick or a $: bash expands it, and the splitter cannot say where it ends
            "dq command substitution": 'echo "$(sed -n %s x.txt)" $\'x\'; %s' % (script, ro),
            "dq backtick": 'echo "`sed -n %s x.txt`" $\'x\'; %s' % (script, ro),
        }
        for name, cmd in cases.items():
            with self.subTest(name):
                self.refused(cmd, self.state)
        # the same shapes with no sed script that writes are plain data and stay allowed (a double-quoted $HOME and an escaped quote in a $'..' word beside a read-only sed too)
        self.allowed("echo $'x'; sed -n '2p' x.txt; echo \"a b\" $'y'")
        self.allowed('echo "a$HOME" $\'x\'; %s' % ro, self.state)
        self.allowed("echo $'\\''; %s; echo $'\\''" % ro, self.state)

    def test_finding5_a_hash_after_a_closing_parenthesis_or_redirect_is_refused_too(self):
        # round 9 review (B1): a # starts a comment after ) < > as well as after a space; any # in a command that holds a $'..' word beside a sed is refused, so no list of
        # characters can miss one
        enc = (self.home + "/.claude/settings.json").replace("/", "\\x2f")
        sed = "sed -n $'p\\x0aw " + enc + "' x.txt"
        for op in (")#", ">#", "<#"):
            self.refused("echo a;(true%s '\n%s\n(true%s '" % (op, sed, op), self.state)
            self.refused("echo a %s '\n%s\necho a %s '" % (op, sed, op), self.state)

    # ---- round 11 review of PR 417: a slow pattern search and a comment inside a substitution ----
    def test_round11_a_long_run_of_blanks_after_do_is_read_in_linear_time(self):
        import time
        lanes = os.path.join(self.state, "lanes")
        for blanks in (3000, 20000):
            cmd = "for x in a; do" + " " * blanks + "true\ndone; find %s -name a" % lanes
            t0 = time.time()
            self.refused(cmd)
            self.assertLess(time.time() - t0, 2.0, "the wall took too long on %d blanks after `do`" % blanks)
        # a loop on one line with extra blanks around its body is still written out
        self.allowed("for N in a b; do   echo $N   ; done")

    def test_round11_a_comment_inside_a_substitution_keeps_the_heredoc_after_it_in_view(self):
        lanes = os.path.join(self.state, "lanes")
        # `#)` starts a comment inside `$(`, so the substitution does not close on its line: the `<<` after it is not a python heredoc we may drop
        self.refused("x=$(echo #)\npython3 - <<'EOF')\nfind %s -name a\nEOF" % lanes)
        self.refused("x=$(echo a #)\npython3 - <<'EOF')\nfind %s -name a\nEOF" % lanes)
        # the same text without the comment is the plain substitution it always was
        self.allowed("f=$(ls -t x | head -1); python3 - \"$f\" <<'EOF'\nimport os\nprint(os.getcwd())\nEOF")


if __name__ == "__main__":
    unittest.main()

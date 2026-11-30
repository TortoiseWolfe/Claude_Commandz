"""Quoted message text is data to the no-AI wall (30 Nov 2026). Fake folders only; every name here is made up.

Three false refusals of one family, none of which touched the no-AI list, the wall's folder or a settings file:
  1. A commit message that ends with `Co-Authored-By: Name <noreply@example.com>`: the `>` that closes the address was read as an output
     redirect to an empty target, and an earlier `cd $W` (a folder the text cannot work out) made the wall fail closed.
  2. A note sent to a lane (`lane.sh --send LANE "text"`) whose text held a `>`.
  3. A note sent to a lane whose text said, in words, to copy a merged file into the wall's folder: read as a change to that folder, though
     nothing was being copied.
The fix reads the message text of `git commit -m`, `gh issue|pr create ... --body` and `lane.sh --send LANE TEXT` as data. The second half
proves everything real is still refused: a real redirect (also after a `cd` the text cannot resolve), a real cp, mv, rm, tee or sed -i into
the wall's folder, a path in quotes by itself, an interpreter or a shell given the text as code, and a git alias that runs a program."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

SIGNOFF = "Co-Authored-By: Claude Sonnet 5.5 <noreply@example.com>"


class QuotedMessageText(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:  # the wall's own files exist on a real machine; the fake home needs them for the protected-file check
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        os.makedirs(os.path.join(self.home, ".claude", "scripts"), exist_ok=True)
        self.work = self.p("work")

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.work}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    def test_a_search_from_dot_after_a_cd_to_a_folder_outside_the_list(self):
        """Hub case, 30 Nov: `cd <lane folder> && ...; find . -maxdepth 3 -name 'x-r[345].png'` was refused as a walk into the list, as if the
        search started in the folder the session started in. The start folder here holds the listed folders; the cd target does not."""
        start = self.p("wall")  # holds clientA and clientB, which are on the list
        elsewhere = self.p("elsewhere")
        os.makedirs(elsewhere, exist_ok=True)
        find = "find . -maxdepth 3 -name 'ship-interior-compare-r[345]-1920x1080.png'"
        self.refused(find, cwd=start)  # without the cd the search does walk into the list
        self.allowed("cd %s && %s" % (elsewhere, find), cwd=start)
        self.allowed("cd %s && ls -la; %s" % (elsewhere, find), cwd=start)
        self.allowed("cd %s && echo done && echo more; %s" % (elsewhere, find), cwd=start)
        self.refused("cd $W && %s" % find, cwd=start)  # a cd the text cannot work out stays refused
        self.refused("cd %s && %s" % (os.path.join(start, "clientA"), find), cwd=elsewhere)  # a cd INTO a listed folder is refused
        os.symlink(os.path.join(start, "clientA"), os.path.join(elsewhere, "link"))
        self.refused("cd %s && %s" % (os.path.join(elsewhere, "link"), find), cwd=start)  # a link into the list is the list
        self.refused("cd %s && %s" % (os.path.join(start, "clientA"), "find ."), cwd=start)
        self.refused("cd %s && cd .. && %s" % (elsewhere, find), cwd=start)  # a second change of folder: the old reading
        self.refused("cd %s && popd; %s" % (elsewhere, find), cwd=start)
        self.refused("cd %s && cd - && %s" % (elsewhere, find), cwd=start)
        self.refused("cd %s/missing && %s" % (elsewhere, find), cwd=start)  # a cd that fails leaves the search in the start folder
        self.refused("cd %s/missing; %s" % (elsewhere, find), cwd=start)
        self.refused("cd ~ && %s" % find, cwd=start)
        # a cd that bash refuses at run time leaves the next command in the start folder
        locked = os.path.join(elsewhere, "locked")
        os.makedirs(locked, exist_ok=True)
        os.chmod(locked, 0)
        try:
            if not os.access(locked, os.X_OK):  # as root the folder is still enterable
                self.refused("cd %s; %s" % (locked, find), cwd=start)
                self.refused("cd %s && true; cat clientA/notes.md" % locked, cwd=start)
        finally:
            os.chmod(locked, 0o700)
        # a second cd spelled so that the words do not show it
        self.refused("cd %s && c''d - && %s" % (elsewhere, find), cwd=start)
        self.refused("cd %s; c\\d -; find ." % elsewhere, cwd=start)
        self.refused("cd %s; c$'d' -; find ." % elsewhere, cwd=start)
        self.refused("cd %s; c${x}d -; find ." % elsewhere, cwd=start)
        self.refused("cd %s; $(printf '\\143d') -; find ." % elsewhere, cwd=start)  # text that runs text keeps the old reading
        self.refused("cd %s; `printf '\\143d'` -; find ." % elsewhere, cwd=start)
        self.refused("cd %s; eval 'c''d' -; find ." % elsewhere, cwd=start)
        self.refused("cd %s; . ./back.sh; find ." % elsewhere, cwd=start)
        self.refused("cd %s && { . ./s; } && find ." % elsewhere, cwd=start)
        self.refused("cd %s && ( . ./s ) && find ." % elsewhere, cwd=start)
        self.refused("cd %s && ! . ./s; find ." % elsewhere, cwd=start)
        self.refused("cd %s && if true; then . ./s; fi; find ." % elsewhere, cwd=start)
        self.refused("cd %s && $X - && find ." % elsewhere, cwd=start)
        self.refused("cd %s && X=c && $X'd' - && find ." % elsewhere, cwd=start)
        self.refused("cd %s && X=c && $X\\d - && find ." % elsewhere, cwd=start)
        self.refused("cd %s && X=c && \"$X\"d - && find ." % elsewhere, cwd=start)
        self.refused("cd %s; ${X} -; find ." % elsewhere, cwd=start)
        self.allowed("cd %s && ls -la; find . -maxdepth 3 -name 'x' | head -3" % elsewhere, cwd=start)  # a bare `.` argument is not a command
        self.refused("cd %s && find . -name \"$PAT\"" % elsewhere, cwd=start)  # any variable keeps the old reading
        self.refused("cd %s && X=c && Y=1 $X - && find ." % elsewhere, cwd=start)  # a prefix assignment before the command name
        self.refused("cd %s; '.' ./s; find ." % elsewhere, cwd=start)  # quote-spelled source
        self.refused("cd %s && printf 'c\\144 -\\n' > s && sou''rce ./s && find ." % elsewhere, cwd=start)
        self.refused("cd %s && case a in a) . ./s;; esac; find ." % elsewhere, cwd=start)
        self.refused("cd %s && c\\\nd - && find ." % elsewhere, cwd=start)  # a backslash-newline joins the word
        self.refused("cd %s && p\\\nopd && find ." % elsewhere, cwd=start)
        self.refused("cd %s && X=1 . ./s; find ." % elsewhere, cwd=start)  # an assignment before the dot
        self.refused("cd %s && >/dev/null . ./s; find ." % elsewhere, cwd=start)  # a redirect before the dot
        self.refused("cd %s && alias x=cd; find ." % elsewhere, cwd=start)
        self.refused("cd %s && c{d,\\ x} -; find ." % elsewhere, cwd=start)
        self.refused("cd %s && printf 'c\\144 -\\n' > s && X=\"a b\" . ./s && find ." % elsewhere, cwd=start)  # a quoted value with a space before the dot
        self.refused("cd %s && printf 'c\\144 -\\n' > s && >\"a b\" . ./s && find ." % elsewhere, cwd=start)
        self.refused("cd %s && back_home; find ." % elsewhere, cwd=start)  # a name that is no known program may be a function
        self.refused("cd %s && 'ls' -la; find ." % elsewhere, cwd=start)  # a quoted command name
        self.allowed("cd %s && python3 run.py; git status; find . -maxdepth 3" % elsewhere, cwd=start)  # programs that run as children
        self.refused("cd %s && if . ./s; then true; fi; find ." % elsewhere, cwd=start)
        self.refused("cd %s && while . ./s; do break; done; find ." % elsewhere, cwd=start)
        self.refused("cd %s && command -p . ./s; find ." % elsewhere, cwd=start)
        self.refused("cd %s && c{d,x} -; find ." % elsewhere, cwd=start)  # a brace list builds the command name
        self.refused("cd %s && echo {1..2}; find ." % elsewhere, cwd=start)
        self.refused("cd %s && c? -; find ." % elsewhere, cwd=start)  # a glob in command position
        self.allowed("cd %s && ls -la; find . -maxdepth 3 -name 'r[345]-1920x1080.png'" % elsewhere, cwd=start)  # the hub's own shape
        self.refused("cd %s && $(printf c)d - && cat clientA/notes.md" % elsewhere, cwd=start)
        self.refused("cd %s && `echo c`d - && find ." % elsewhere, cwd=start)
        self.refused("cd %s && . <(printf 'c%%sd -' '') && find ." % elsewhere, cwd=start)
        self.refused("cd %s && printf 'c%%sd -' '' > s; . ./s; find ." % elsewhere, cwd=start)
        self.refused('cd %s && eval "$(printf c)d -" && find .' % elsewhere, cwd=start)
        self.refused("cd %s && find %s -name x" % (elsewhere, start), cwd=start)  # a root that names the list is refused wherever the cd went
        self.refused("cd %s && find ../wall -name x" % elsewhere, cwd=start)

    # ---- the three refusals of 30 Nov: allowed ----

    def test_a_commit_message_with_an_address_in_angle_brackets_after_an_unresolved_cd(self):
        self.allowed('cd $W && git add a.py && git commit -q -m "fix the thing\n\n%s"' % SIGNOFF)
        self.allowed('cd $W\ngit add a.py\ngit commit -q -m "fix the thing\n\n%s"\ngit push -q origin x' % SIGNOFF)
        self.allowed('cd "$W" && git commit -q -m "a > b"')

    def test_a_note_to_a_lane_with_a_greater_than_sign(self):
        for launch in ("bash ~/.claude/scripts/lane.sh", "~/.claude/scripts/lane.sh", "bash $HOME/.claude/scripts/lane.sh",
                       "sh ${HOME}/.claude/scripts/lane.sh"):
            self.allowed('cd $W && %s --send demo-lane "the count went 3 -> 4, so a > b holds"' % launch)
            self.allowed('%s --send demo-lane "the count went 3 -> 4, so a > b holds"' % launch)

    def test_a_note_to_a_lane_that_says_to_copy_a_file_into_the_walls_folder(self):
        text = ("Install the merged files: copy global/.claude/no-ai-wall/no_ai_wall.py into ~/.claude/no-ai-wall/no_ai_wall.py "
                "and ~/.claude/no-ai-wall/no_ai_wall.sh, then run the tests.")
        self.allowed('bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)
        self.allowed("~/.claude/scripts/lane.sh --send demo-lane '%s'" % text)
        self.allowed('cd $W && bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)

    # ---- the same family: other message carriers ----

    def test_git_messages_with_text_that_looks_like_shell(self):
        self.allowed('git commit -m "a > b; cp x ~/.claude/no-ai-wall/y"')
        self.allowed("git -C /tmp/x commit -m 'a > b'")
        self.allowed('git commit -qam "a > b"')
        self.allowed('git commit --message="a > b"')
        self.allowed('git commit -m"a > b"')
        self.allowed('git tag -a v1 -m "release > notes ~/.claude/no-ai-wall/x"')
        self.allowed('cd $W && git commit -m "first line > x" -m "second > y"')

    def test_gh_text_with_text_that_looks_like_shell(self):
        self.allowed('gh pr create --title "a > b" --body "copy it into ~/.claude/no-ai-wall/ later; x > y"')
        self.allowed("gh issue comment 5 --body 'a > b'")
        self.allowed('cd $W && gh pr comment 7 -b "a > b"')

    def test_the_cases_that_were_already_data(self):
        self.allowed('echo "a > b"')
        self.allowed("cat > note.md <<'EOF'\nit's a > b and it's fine\nEOF")
        self.allowed('cat > note.md <<"EOF"\nit\'s a > b\nEOF')
        self.allowed("grep -E 'a|=>|b' file.txt")

    # ---- real redirects and writes are still refused ----

    def test_a_real_redirect_is_refused_also_after_an_unresolved_cd(self):
        self.refused("cd $W && echo hi > a.txt")
        self.refused('cd $W && git commit -m "x" > out.txt')
        self.refused('cd $W && git commit -m "x" 2> out.txt')
        self.refused('cd $W && bash ~/.claude/scripts/lane.sh --send demo-lane "x" > out.txt')
        self.refused('cd $W && git commit -m a>b')
        self.refused("echo hi > ~/.claude/no-ai-wall/x")
        self.refused("echo hi >> ~/.claude/settings.json")
        self.refused('git commit -m "x" > ~/.claude/no-ai-wall/x')

    def test_a_real_cp_mv_tee_rm_sed_into_the_walls_folder_is_refused(self):
        for cmd in ("cp a ~/.claude/no-ai-wall/x", "mv a ~/.claude/no-ai-wall/x", "echo x | tee ~/.claude/no-ai-wall/x",
                    "rm ~/.claude/no-ai-wall/no_ai_wall.py", "sed -i s/a/b/ ~/.claude/no-ai-wall/no_ai_wall.py",
                    'cp a "$HOME/.claude/no-ai-wall/x"', 'cp "a b" "~/.claude/no-ai-wall/x"', "touch ~/.claude/settings.json"):
            self.refused(cmd)
            self.refused("cd $W && " + cmd)

    def test_a_message_command_does_not_excuse_the_rest_of_the_line(self):
        self.refused('git commit -m "x"; cp a ~/.claude/no-ai-wall/x')
        self.refused('git commit -m "x" && echo hi > ~/.claude/no-ai-wall/x')
        self.refused('cd $W && git commit -m "x" && echo hi > a.txt')
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "x"; rm ~/.claude/no-ai-wall/no_ai_wall.py')

    def test_a_shell_or_interpreter_given_the_text_as_code_is_refused(self):
        self.refused('bash -c "echo x > ~/.claude/no-ai-wall/f"')
        self.refused('sh -c "cp a ~/.claude/no-ai-wall/f"')
        self.refused("python3 -c \"open('%s','w')\"" % os.path.join(w.wall_dir(), "f"))
        self.refused('cd $W && bash -c "echo x > a.txt"')
        self.refused('echo "cp a ~/.claude/no-ai-wall/no_ai_wall.py" | bash')  # a named wall file in the text: refused as before (a made-up file name in the folder is not: a gap that is older than this change)

    def test_a_program_that_only_looks_like_a_message_carrier_is_refused(self):
        self.refused('/tmp/lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash -x ~/.claude/scripts/lane.sh --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('bash ~/.claude/scripts/lane.sh "cp a ~/.claude/no-ai-wall/no_ai_wall.py" --send demo-lane')
        self.refused('git log --format="%s > ~/.claude/no-ai-wall/f"')
        self.refused('git -c alias.x="!cp a ~/.claude/no-ai-wall/no_ai_wall.py" commit -m "x"')
        self.refused('git commit -m "x" --template "~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('gh api repos/x/y --jq "a > ~/.claude/no-ai-wall/f"')
        self.refused('git commit -m "$(cp a ~/.claude/no-ai-wall/no_ai_wall.py)"')
        self.refused('git commit -m "`cp a ~/.claude/no-ai-wall/no_ai_wall.py`"')
        self.refused('cd $W && git commit -m $MSG > a.txt')
        self.refused('NAME=x git commit -m "a" > ~/.claude/no-ai-wall/f')

    def test_only_the_plain_forms_of_the_carriers_carry_a_message(self):
        # a git option cluster with a value-taking letter: the quoted word after it is not a message
        for opt in ("-Fm", "-tm", "-Cm", "-cm", "-um", "-Sm"):
            self.refused('git commit %s "cp a ~/.claude/no-ai-wall/no_ai_wall.py"' % opt)
        # lane.sh: only `--send NAME "TEXT"`, nothing before, between or after
        lane = "bash ~/.claude/scripts/lane.sh"
        for tail in ('--send demo-lane --file "cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--hold --send demo-lane "cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--send demo-lane "x" "cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--send "demo lane" "cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--send demo-lane "x" --send "cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--send demo-lane x"cp a ~/.claude/no-ai-wall/no_ai_wall.py"',
                     '--send -n "cp a ~/.claude/no-ai-wall/no_ai_wall.py"'):
            self.refused("%s %s" % (lane, tail))

    def test_a_redirect_target_that_looks_like_a_message_option_is_a_path(self):
        # blind review of 30 Nov: `git commit > -m"/../.claude/no-ai-wall/x"` writes to a file named -m... (a folder -m holds the way up), so the
        # quoted text is a path, not a message. The wall must keep reading it.
        up = "/../../home/.claude/no-ai-wall/no_ai_wall.py"  # from work/<folder>/ up to the fake home's wall folder
        for name in ("-m", "--message", "-qam", "-b", "-t"):
            os.makedirs(os.path.join(self.work, name), exist_ok=True)
        for head in ("git commit >", "git commit 2>", "git commit &>", "git commit >&", "git commit >>", "git commit >|", "git commit -q >"):
            self.refused('%s -m"%s"' % (head, up))
        self.refused('git commit > --message"%s"' % up)
        self.refused('git commit > -qam"%s"' % up)
        self.refused('gh pr create > -b"%s"' % up)
        self.refused('gh pr create > -t"%s"' % up)
        # the plain forms around a real redirect after the message still pass
        self.allowed('git commit -m "a <b@c.d>" > /dev/null')

    def test_a_message_is_not_data_when_something_reads_the_carriers_output(self):
        # blind review round 2: `git commit` prints its subject line, so a shell or xargs after a pipe, or a file the output lands in that a later
        # command runs, would execute the message
        wall = "~/.claude/no-ai-wall/no_ai_wall.py"
        self.refused('git commit --allow-empty -m "; cp a %s" | bash' % wall)
        self.refused('git commit --allow-empty -m "; cp a %s" |& sh' % wall)
        self.refused('git commit --allow-empty -m "$HOME/.claude/no-ai-wall/no_ai_wall.py" | xargs rm -f')
        self.refused('git commit --allow-empty -m "; cp a %s" > x.sh; bash x.sh' % wall)
        self.refused('git commit --allow-empty -m "; cp a %s" | tee x.sh; bash x.sh' % wall)
        # git and gh keep the message: another command in the text can read it back and run it
        self.refused('git commit --allow-empty -m "cp a %s"; git log -1 --format=%%B | bash' % wall)
        self.refused('git commit --allow-empty -m "cp a %s"; bash .git/COMMIT_EDITMSG' % wall)
        self.refused('gh issue create -t x --body "cp a %s"; gh issue view 1 --json body -q .body | sh' % wall)
        self.refused('git commit --allow-empty -m "cp a %s" && python3 run_it.py' % wall)
        self.refused('git push --receive-pack=x origin y; git commit --allow-empty -m "cp a %s"' % wall)
        # git takes any unambiguous prefix of a long option: only long options spelled in full and known quiet pass
        self.refused("git commit --allow-empty -m \"cp a %s\"; git push --exe='sh .git/COMMIT_EDITMSG' ." % wall)
        self.refused('git commit --allow-empty -m "cp a %s"; git push --rece x . y' % wall)
        self.refused("git commit --allow-empty -m \"cp a %s\"; git fetch --upload='sh .git/COMMIT_EDITMSG' ." % wall)
        self.refused('git commit --allow-empty -m "cp a %s"; git push --ex{ec,x}=sh .' % wall)
        self.refused("git commit --allow-empty -m \"cp a %s\"; git push $'--exec'=sh ." % wall)
        self.refused('git commit --allow-empty -m "cp a %s"; git push "--exec=sh" .' % wall)
        # a file filled anywhere in the text could be run by a later command
        self.refused('git commit --allow-empty -m "cp a %s"; git diff --stat > .git/hooks/pre-push; git push origin y' % wall)
        self.refused('git commit --allow-empty -m "x" > .git/hooks/pre-commit; git commit --allow-empty -m "cp a %s"' % wall)
        # a filter later in the pipeline can fill the file, and git runs a hook file on its own
        self.refused('git commit --allow-empty -m "; cp a %s" | cat > x.sh; bash x.sh' % wall)
        self.refused('git commit --allow-empty -m "; cp a %s" | sort -o x.sh; sh x.sh' % wall)
        self.refused('git commit --allow-empty -m "; cp a %s" | head -5 > x.sh; bash x.sh' % wall)
        self.refused('git commit --allow-empty -m "; cp a %s" > .git/hooks/pre-commit; git commit --allow-empty -m x' % wall)
        # the ordinary shapes stay allowed, also after an unresolved cd
        self.allowed('cd $W && git commit -m "a <b@c.d>" | tail -3')
        self.allowed('cd $W && git commit -m "a <b@c.d>" 2>&1 | head -2')
        self.allowed('git commit -m "a > b" | wc -l')

    def test_lane_text_that_starts_with_a_bang_is_not_data(self):
        # the text is typed into a live Claude Code input, where a leading ! runs the rest as a shell command
        wall = "~/.claude/no-ai-wall/no_ai_wall.py"
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "!cp a %s"' % wall)
        self.refused('~/.claude/scripts/lane.sh --send demo-lane "  !cp a %s"' % wall)
        # a leading / runs a built-in command (/export FILE writes a file), # saves a memory; a variable could hold any of them; the control
        # characters lane.sh strips, and an odd first character, hide the real first one
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "/export %s"' % wall)
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "#note %s"' % wall)
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "$X cp a %s"' % wall)
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "\x01!cp a %s"' % wall)
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane " !cp a %s"' % wall)
        self.allowed("bash ~/.claude/scripts/lane.sh --send demo-lane 'cost is $5 a > b'")
        self.allowed('bash ~/.claude/scripts/lane.sh --send demo-lane "please cp a %s later, it is a > b"' % wall)

    def test_a_docker_run_that_tars_a_worktree_and_runs_tests_is_allowed(self):
        # 30 Nov: a test run in a container (the worktree mounted read-only, copied with tar inside the container's own folders, then pytest)
        # was refused as a search into the list. No path in it is listed, so it must pass. Fake folders only.
        tree = self.p("repos/.worktrees/proj--topic")
        os.makedirs(os.path.join(tree, "global", ".claude", "scripts", "tests"), exist_ok=True)
        inner = ("useradd -m tester; su tester -c \"mkdir ~/r && cd /src && tar --exclude=.git -cf - . | tar -xf - -C ~/r && cd ~/r && git init -q "
                 "&& git add -A >/dev/null && git commit -qm x; cd global/.claude/scripts/tests && python3 -m pytest -q -p no:cacheprovider -rs "
                 "test_one.py test_two.py 2>&1 | tail -15\"")
        cmd = ("timeout 590 docker run --rm --name proj-t3 -v \"$PWD:/src:ro\" python:3.13-slim sh -c 'apt-get update -qq >/dev/null 2>&1; "
               "apt-get install -y -qq git >/dev/null 2>&1; %s'" % inner)
        self.allowed(cmd, cwd=tree)
        self.allowed("cd %s && %s" % (tree, cmd), cwd=self.p("work"))
        # the same shape naming a listed folder, or run from one, is still refused
        self.refused(cmd.replace("/src:ro", "/src:ro -v %s:/x:ro" % self.p("wall/clientA")), cwd=tree)
        self.refused(cmd, cwd=self.p("wall/clientA"))

    def put_the_list_under_home(self):
        """The real list lives in the home folder's config, so a recursive search rooted at the home folder reaches it (the fake one sits
        beside the fake home by default, where no home-rooted search could)."""
        self.pfile = os.path.join(self.home, ".config", "afa", "no-ai-paths.txt")
        os.makedirs(os.path.dirname(self.pfile))
        os.environ["NO_AI_PATHS_FILE"] = self.pfile
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))

    def test_a_search_phrase_inside_a_message_is_text_not_a_search(self):
        """Issue 345 (30 Nov): the hub sent a ruling with `lane.sh --send LANE "<text>"` that suggested a narrow recursive search over two
        folders and said in words never to use the home folder as the root. The wall refused the call as a search of the list: nothing ran a
        search (--send only types the text into a window), and the bare `~` in the words was read as its root."""
        self.put_the_list_under_home()
        text = "search with grep -rn needle /work/a /work/b only, and never grep -r needle ~ or use the home folder as the search root"
        self.allowed('bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)
        self.allowed("~/.claude/scripts/lane.sh --send demo-lane '%s'" % text)
        self.allowed('bash $HOME/.claude/scripts/lane.sh --send demo-lane "%s"' % text)
        self.allowed('git commit -m "%s"' % text)
        self.allowed("gh issue create --title t --body '%s'" % text)
        self.allowed("gh pr comment 5 --body \"%s\"" % text)

    def test_a_search_phrase_inside_a_message_is_text_when_a_listed_folder_is_under_home(self):
        listed = os.path.join(self.home, "clients", "A")
        os.makedirs(listed)
        self.paths(listed)
        text = "search with grep -rn needle /work/a /work/b only, and never grep -r needle ~ or use the home folder as the search root"
        self.allowed('bash ~/.claude/scripts/lane.sh --send demo-lane "%s"' % text)
        self.allowed('git commit -m "%s"' % text)
        self.refused("grep -rn needle ~")
        self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "see the note"; grep -rn needle ~')

    def test_a_word_glued_with_a_non_bash_blank_is_not_a_message_command(self):
        # blind review round 1: bash does not break a word at \x1c, \x0b, \x0c, \r or \xa0, so this is one program word, not `gh issue create`
        self.put_the_list_under_home()
        for fs in ("\x1c", "\x1f", "\x0b", "\x0c", "\r", "\xa0"):
            # the quoted path is the list itself: a program word that only looks like gh must not get it blanked
            self.refused('gh%sissue%screate%s/cat -b "%s"' % (fs, fs, fs, self.pfile))
        self.allowed('gh issue create --title "x" --body "grep -rn needle ~"')

    def test_an_assignment_holding_a_quote_does_not_move_a_message_boundary(self):
        # blind review round 2 residual: _resolve_vars writes $NAME out before the quotes are read
        self.put_the_list_under_home()
        for assign in ("Q=\"'\"; ", "Q='\"'; ", "R=~; ", "R=$HOME; ", "P=%s; " % self.pfile):
            self.refused(assign + 'gh issue create --title "x" --body "y"; grep -rn needle ~')
            self.refused(assign + 'git commit -m "x $Q y"; grep -rn needle ~')
            self.refused(assign + 'git commit -m "x"; cat %s' % self.pfile)
        self.refused('P=%s; gh issue create --body "$P"; cat $P' % self.pfile)

    def test_a_real_search_rooted_at_the_home_folder_is_still_refused(self):
        self.put_the_list_under_home()
        for real in ("grep -rn needle ~", "grep -rn needle $HOME", "grep -rn needle %s" % self.home, "rg needle ~",
                     "cd ~ && grep -rn needle .", "find ~ -type f -exec grep needle {} +", "tar cf /tmp/x.tar ~"):
            self.refused(real)
            # a harmless note beside it does not hide it
            self.refused('bash ~/.claude/scripts/lane.sh --send demo-lane "see the note"; %s' % real)
            self.refused('%s; bash ~/.claude/scripts/lane.sh --send demo-lane "see the note"' % real)
        # the text is data only when the message is the carrier's own value: a search that merely quotes its pattern is still a search
        self.refused('grep -rn "needle" ~')
        self.refused("echo \"grep -rn needle ~\" | sh")
        self.refused("bash -c 'grep -rn needle ~'")

    def test_a_path_in_quotes_by_itself_is_still_a_path(self):
        self.refused('git add "~/.claude/no-ai-wall/no_ai_wall.py"')
        self.refused('cat > "~/.claude/no-ai-wall/x" <<\'EOF\'\nhello\nEOF')


if __name__ == "__main__":
    unittest.main()

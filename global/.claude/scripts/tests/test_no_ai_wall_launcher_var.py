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

    def test_a_name_built_or_bound_out_of_sight_is_still_refused(self):
        # blind review: a split name, an indirect name, and a binder after a keyword all set the variable without the plain word NAME= appearing
        tail = "; cd $CLAUDE_JOB_DIR && echo x > facts.txt"  # a neutral name: refused only because the folder is unknown
        self.allowed("true" + tail)
        for head in ("printf -v CLAUDE_JOB_\"\"DIR %s/.claude/no-ai-%s \"$HOME\" wall",
                     "read -r n <<< CLAUDE_JOB_D; declare \"${n}IR=$HOME/.claude/no-ai-w\"\"all\"",
                     "export CLAUDE_JOB_\\DIR=$HOME/.claude/no-ai-wall",
                     "declare $'CLAUDE_JOB_\\x44IR'=$HOME/.claude/no-ai-wall",
                     "mapfile -t CLAUDE_JOB_DIR < x", "getopts a CLAUDE_JOB_DIR", "let CLAUDE_JOB_DIR=1",
                     "if :; then . /tmp/f; fi",
                     "CLAUDE_JOB_\"\"DIR=%s" % self.walldir,
                     "myfunc"):
            self.refused(head + tail)

    def test_the_name_in_quotes_or_escaped_is_not_the_variable(self):
        # second blind review, B1: bash reads each of these as a folder with that literal name, so the cd fails and the write lands in the working folder
        for op in ("'$CLAUDE_JOB_DIR'", "\\$CLAUDE_JOB_DIR", "$'CLAUDE_JOB_DIR'", "$\"CLAUDE_JOB_DIR\"", "\"$CLAUDE_JOB_DIR\"x", "x$CLAUDE_JOB_DIR"):
            self.refused("cd %s; echo x > facts.txt" % op)

    def test_a_heredoc_tag_trick_is_refused(self):
        # B2: bash's delimiter is `EOF-1`, so the lines up to `EOF-1` are the body and the assignment after it runs
        self.refused("cat <<EOF-1\nEOF-1\nCLAUDE_JOB_DIR=%s\nEOF\ncd $CLAUDE_JOB_DIR && echo x > facts.txt" % self.walldir)
        self.refused("cat <<EOF-1\nEOF-1\nCLAUDE_JOB_DIR=%s\nEOF\ncd $CLAUDE_JOB_DIR && echo x > facts.txt" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR && cat <<'EOF' | bash\nCLAUDE_JOB_DIR=%s; cd $CLAUDE_JOB_DIR; echo x > facts.txt\nEOF" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR && cat > note.md <<EOF\n$(echo x > facts.txt)\nEOF")  # an unquoted tag: the body is expanded
        self.refused("cd $CLAUDE_JOB_DIR && cat > note.md <<'EOF'\nprose\nEOF\nCLAUDE_JOB_DIR=%s; cd $CLAUDE_JOB_DIR; echo x > facts.txt" % self.walldir)

    def test_the_fourth_review_holes_are_refused(self):
        # B1: an empty heredoc ends at the first tag line; the strip must not run on to a later tag line and hide the assignment between them
        self.refused("cat > f <<'T'\nT\nCLAUDE_JOB_DIR=$(cat p)\nT\ncd $CLAUDE_JOB_DIR && echo x > no_ai_wall.py")
        # B2: a `'` inside double quotes leaves bash in a string that an even quote count hides
        self.refused("echo \"'\"'\ncat > f <<'T'\n';CLAUDE_JOB_DIR=$(cat p)\nT\ncd $CLAUDE_JOB_DIR && echo x > no_ai_wall.py")
        # B3: a name bound by arithmetic or by an ANSI-C spelling, never written out
        self.refused("true $'CLAUDE_JOB_\\x44IR=0'; true ${a[$_]}; cd $CLAUDE_JOB_DIR && echo x > no_ai_wall.py")
        self.refused("true $((CLAUDE_JOB_DIR=0)); cd $CLAUDE_JOB_DIR && echo x > no_ai_wall.py")
        self.refused("true $[CLAUDE_JOB_DIR=0]; cd $CLAUDE_JOB_DIR && echo x > no_ai_wall.py")
        # the plain forms still work, including the hub's real shape: a closed "..." before the heredoc header
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && echo \"exit=$?\"; wc -c facts.txt; cat > note.md <<'EOF'\nhi: \"quoted\" it's\nEOF\n")
        self.allowed("cat > f <<'T'\nhi\nT\ncd $CLAUDE_JOB_DIR && echo x > note.md")
        self.allowed("cd ${CLAUDE_JOB_DIR}/tmp && echo x > note.md")

    def test_a_fake_heredoc_header_behind_a_comment_or_quote_is_not_stripped(self):
        # third blind review: bash opens no heredoc after a comment or inside an open quote, so the "body" lines run (and one rebinds the name)
        body = "A=no-ai\nCLAUDE_JOB_DIR=$HOME/.claude/$A-wall\ntrue\ncd $CLAUDE_JOB_DIR && echo x > facts.txt"
        self.refused("true # ;cat > f <<'true'\n" + body)
        self.refused("echo 'a\n;cat > f <<'true'\n" + body)
        self.refused("echo \"a\n;cat > f <<'true'\n" + body)
        self.refused("echo x \\\n; cat > f <<'true'\n" + body)

    def test_an_interpreter_with_an_inline_program_or_an_option_is_refused(self):
        for prog in ("python3 -c 'print(1)'", "python3 -I -c 'x'", "node --eval 'x'", "node -p 1", "php -r 'x;'", "perl -e 1", "ruby -e 1", "awk 'BEGIN{}'", "sed -n 1p x",
                     "make -f x", "git -c core.pager=x log", "git --exec-path=x log", "find . -exec touch f {} +"):
            self.refused("cd $CLAUDE_JOB_DIR && %s > facts.txt" % prog)

    def test_a_script_run_by_an_interpreter_is_still_allowed(self):
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && python3 ~/.claude/scripts/x.py --post --note note.md 2>&1 | tail -4")
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && git status > facts.txt")

    def test_a_quoted_tag_prose_heredoc_is_data(self):
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && cat > note.md <<'EOF'\nI read the file, then export it; source, eval, `bash -c` and $(x) are words here. (done)\nEOF\necho ok")

    def test_a_cd_in_a_child_shell_is_not_judged_with_the_hook_value(self):
        # B3: the cd and the write run in the child, whose value the hook never saw
        self.refused("env CLAUDE_JOB_$(echo D)IR=%s bash -c 'true; cd $CLAUDE_JOB_DIR; echo x > facts.txt'" % self.walldir)
        self.refused("cat <<EOF | bash\nCLAUDE_JOB_DIR=%s\ncd $CLAUDE_JOB_DIR; echo x > facts.txt\nEOF" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR && echo x | xargs -I{} sh -c 'echo {} > facts.txt'")
        self.refused("cd $CLAUDE_JOB_DIR && python3 -c 'print(1)' > facts.txt")
        self.refused("cd $CLAUDE_JOB_DIR && find . -exec touch facts.txt {} +")
        self.refused("cd $CLAUDE_JOB_DIR && git -c core.pager=x log > facts.txt")

    def test_the_name_used_anywhere_but_a_cd_is_refused(self):
        self.refused("cd $CLAUDE_JOB_DIR && echo $CLAUDE_JOB_DIR > facts.txt")
        self.refused("cd $CLAUDE_JOB_DIR; ls $CLAUDE_JOB_DIR; echo x > facts.txt")
        self.refused("cd ${CLAUDE_JOB_DIR:-/x} && echo x > facts.txt")

    def test_the_env_file_ends_the_trust(self):
        envfile = os.path.join(self.tmp, "envfile")
        open(envfile, "w").close()
        os.environ["CLAUDE_ENV_FILE"] = envfile
        self.addCleanup(os.environ.pop, "CLAUDE_ENV_FILE", None)
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")  # an empty file holds nothing
        with open(envfile, "w") as fh:
            fh.write("export X=1\n")
        self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")
        os.environ["CLAUDE_ENV_FILE"] = os.path.join(self.tmp, "missing")
        self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")

    def test_a_command_that_names_the_env_file_or_the_snapshots_is_refused(self):
        self.refused("printf 'x' >> \"$CLAUDE_ENV_FILE\"; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")
        self.refused("echo x >> ~/.claude/shell-snapshots/a.sh; cd $CLAUDE_JOB_DIR/tmp && echo hi > facts.txt")

    def test_a_plain_dot_argument_is_not_a_dot_command(self):
        self.allowed("cd $CLAUDE_JOB_DIR/tmp && ls . > facts.txt")

    def test_a_dot_command_in_any_statement_position_is_still_refused(self):
        tail = "; cd $CLAUDE_JOB_DIR && echo x > facts.txt"
        for head in ("command . /tmp/f", "builtin . /tmp/f", "echo hi && . /tmp/f", "ls . && . /tmp/f", "{ . /tmp/f; }", "! . /tmp/f", "while . /tmp/f; do :; done",
                     ". . /tmp/f"):
            self.refused(head + tail)

    def test_a_write_to_a_wall_file_by_name_is_still_refused(self):
        self.refused("cd $CLAUDE_JOB_DIR/tmp && echo hi > %s/x.py" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR/tmp && cd %s && echo hi > x.py" % self.walldir)
        self.refused("cd $CLAUDE_JOB_DIR/tmp && cd $X && echo hi > x.py")


if __name__ == "__main__":
    unittest.main()

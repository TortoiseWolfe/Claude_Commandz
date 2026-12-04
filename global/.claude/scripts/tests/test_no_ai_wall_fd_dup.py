"""A false refusal of the sing-engine lane on 2 Dec 2026 (k17, refused-k17-1-literal.txt): a long Docker run that ends `> $LOG 2>&1; ...; grep -E "^(WP|WPH)[A-Za-z0-9-]* \\|" $LOG | cut`
was refused as a change to the no-AI list, the wall folder or a settings file. Fake folders only.

The wall reads a quoted grep pattern as text only when it can trust every statement of the command (a file on disk is run as a child, so it cannot rebind a name). With the
pattern left as written, a `[A-Za-z0-9-]*` in it is read as a wildcard in each folder the shell might be in (after `cd /tmp/..` or `cd $W` that includes the list's own folder),
and it matches the list. Three things kept the pattern unblanked in that command, each enough alone:
1. a backslash inside the double quotes (`"... \\|"`), which the quote reader gave up on although bash keeps it literally;
2. `2>&1`: the `&` cut a statement `1` out, which is no program;
3. a program started by its path (`~/.claude/scripts/docker-heavy.sh`), which is not on the short list of known child-only names but is a file by its slash."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w
BS = "\\"

# the saved literal, with the real folder names (none of them is a listed folder here)
K17 = (
    "cd /tmp/claude-1000/sp/out && mv k17 k17-v1-fixedwindow && mv k17s1.log k17-v1-fixedwindow.log && W=/home/turtle_wolfe/repos/.worktrees/scripthammer-stage-play--sing-engine; "
    "cd $W && LOG=/tmp/claude-1000/sp/out/k17s1.log; ~/.claude/scripts/docker-heavy.sh --light --tag k17s1 --timeout 1500 -- docker run --rm --name sing-k17s1 "
    "-v singing-models:/models -v $W/tools/singing:/tools:ro -v /tmp/claude-1000/sp/out:/work -w /tools singing-engine:k1 bash /work/k17s1.sh > $LOG 2>&1; "
    'echo "EXIT $?" >> $LOG; grep -E "^(WP|WPH)[A-Za-z0-9-]*: written|^EXIT" $LOG | cut -c1-420; grep -E "^(WP|WPH)[A-Za-z0-9-]* \\|" $LOG | cut -c1-220; '
    "sed -n '/voice likeness/,$p' $LOG | cut -c1-400")

PRE = "cd /tmp/c/o && W=/home/u/r/w; cd $W && LOG=/tmp/c/o/k.log; "
GREP = 'grep -E "^(WP|WPH)[A-Za-z0-9-]* x" $LOG | cut -c1-9'          # a pattern with a wildcard in it, no backslash
GREP_BS = 'grep -E "^(WP|WPH)[A-Za-z0-9-]* %s|" $LOG | cut -c1-9' % BS  # the same, with a backslash that bash keeps


class FdDupIsNoStatement(base.Fixture):
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        self.lane = self.p("home/.claude/state/lanes/2026-01-01-demo")
        os.makedirs(self.lane)

    # ---- the false alarm: allowed ----

    def test_the_saved_k17_command_is_allowed(self):
        self.allowed(K17)
        self.allowed(K17, self.lane)

    def test_a_backslash_the_shell_keeps_in_a_double_quoted_pattern_is_text(self):
        self.allowed(PRE + GREP_BS)
        self.allowed(PRE + GREP_BS, self.lane)
        self.allowed(PRE + 'grep -E "a%s.b%sd[A-Za-z0-9-]*" $LOG' % (BS, BS))

    def test_a_fd_copy_is_a_redirect_not_a_statement(self):
        for redirect in ("> $LOG 2>&1", "2>&1 > $LOG", "&> $LOG", "&>> $LOG", "> $LOG 2>&-", ">&2", "<&3", "2>&1 |"):
            with self.subTest(redirect):
                self.allowed(PRE + "true %s; " % redirect.rstrip(" |") + GREP)

    def test_a_program_started_by_its_path_is_a_child_process(self):
        for prog in ("~/.claude/scripts/docker-heavy.sh --tag k", "./run.sh a", "/usr/local/bin/run b", "../x/y z", "~/bin/a-b_c.sh"):
            with self.subTest(prog):
                self.allowed(PRE + prog + "; " + GREP)

    # ---- the true refusals stay ----

    def test_a_wildcard_in_a_pattern_the_wall_cannot_blank_is_still_read(self):
        # a program the wall does not know, an alias, a variable that may hold `source`, a function and a pattern with an escape that can hide a quote
        for head in ("foo 2>&1", "alias grep=cat; true", "$X/run", "a/b () { read X; }; a/b", "a/b() { eval x; }; a/b", "function a/b { read X; }; a/b", "\\eval x", "read X"):
            with self.subTest(head):
                self.refused(PRE + head + "; " + GREP)

    def test_a_redirect_in_front_of_a_definer_or_a_shell_name_assignment_still_ends_the_trust(self):
        # security review of 793e6b1: `&>/dev/null alias x=y` is an alias with its output sent to a file, and `IFS=/x` or `PATH=/tmp/e` alone is a shell-acted
        # assignment; neither is a program started by its path. The target word of a redirect goes out with the redirect sign.
        for head in ("&>/dev/null alias x=y", "&>>/dev/null alias x=y", ">&/dev/null alias x=y", "&> /tmp/o alias x=y", "2>&1 alias x=y", ">&2 alias x=y",
                     "&>/dev/null eval x", "IFS=/x", "PATH=/tmp/e", "BASH_ENV=/x/y", "PROMPT_COMMAND=/x/y", "IFS=/x:y"):
            with self.subTest(head):
                self.refused(PRE + head + "; " + GREP)
        # security review of 7576af4: a digit that is the end of a word is not a descriptor number (`echo1>&2` runs the program echo1, not echo)
        # security review of c2cf462: a quote before the digit does not end the word either (`'echo'1>&2` is echo1), and a word run on after its closing quote is another word
        for head in ("echo1>&2", "cat2>&1", "ls9 >&2", "echo1&>/dev/null", "'echo'1>&2", '"cat"2>&1', "\\echo1>&2", "'echo'1", '"cat"x', "'echo''x'", "ec\\ho1"):
            with self.subTest(head):
                self.refused(PRE + head + "; " + GREP)
        self.allowed(PRE + "echo>&2; " + GREP)
        self.allowed(PRE + "echo 1>&2; " + GREP)
        self.allowed(PRE + "L=/tmp/x/y; " + GREP)  # a plain assignment of another name stays one
        self.allowed(PRE + "&>/dev/null true; " + GREP)

    def test_an_escape_that_can_hide_a_quote_mark_still_ends_the_reading(self):
        # the reader itself: `\"`, `\$`, `\\`, a backslash before a backtick or a newline or at the very end, a backtick, `$(` and `${` stay unreadable
        for pat in ('"a%s"b"' % BS, '"a%s$b"' % BS, '"a%s%sb"' % (BS, BS), '"a%s`b`"' % BS, '"a%s\nb"' % BS, '"ab%s"' % BS, '"a`b`"', '"a$(b)"', '"a${b}"'):
            with self.subTest(pat):
                self.assertIsNone(w._statement_words("grep -E %s $LOG" % pat), pat)
        for pat in ('"a%s|b"' % BS, '"a%s.b%sd"' % (BS, BS), '"a%sxb"' % BS, '"^(WP|WPH)[A-Za-z0-9-]* %s|"' % BS):
            with self.subTest(pat):
                self.assertIsNotNone(w._statement_words("grep -E %s $LOG" % pat), pat)

    def test_a_wildcard_word_that_is_no_search_pattern_is_still_read(self):
        self.refused(PRE + "true 2>&1; cat [A-Za-z0-9-]*")
        self.refused(PRE + "~/x/run.sh; cat [a-z]*")

    def test_a_fd_copy_does_not_open_the_list(self):
        listed = self.p("wall/clientA")
        self.refused("grep -r x %s 2>&1" % listed)
        self.refused("cat %s 2>&1" % w.paths_file())


if __name__ == "__main__":
    unittest.main()

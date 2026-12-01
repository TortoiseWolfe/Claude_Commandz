"""Issue 363: a python3 heredoc that only holds Python text was refused as a search of the no-AI list. Fake folders only.
The text of a dry check held `tar -x -C $L/w/h` inside a Python string. The wall read the heredoc body as shell, found the recursive reader `tar`, took the
session folder (above the list) as its search root and refused: "the no-AI list is private config and this search would read it". The body of a heredoc
fed to a plain `python3 [-I] [-]` is that interpreter's program, not a command line, so its words are not read as commands here. A program that names a way
to start another program (os.system, subprocess, popen) is still read as it was, and every other receiver (bash, sh, cat into a pipe, a command after
the heredoc, a search typed outside the body) is refused as before."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

BODY = 'head = "cd /tmp/r; L=/h/lane; "\nfor c in (head + "git archive HEAD t | tar -x -C $L/w/h", head + "grep -r x ."):\n    print(c)'


class PythonHeredocText(base.Fixture):
    """The session starts in self.tmp, a folder above the listed folders and above the list file, as in the other wall tests."""
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)

    @staticmethod
    def doc(receiver, body=BODY, tag="EOF", quote="'", tail="", after=""):
        """`after` is what follows the opening `<<'EOF'` on its own line (a pipe); `tail` follows the closing line."""
        return "%s <<%s%s%s%s\n%s\n%s%s" % (receiver, quote, tag, quote, after, body, tag, tail)

    # ---- the false alarm: allowed ----

    def test_a_python_heredoc_with_search_words_in_its_text_is_allowed(self):
        for receiver in ("python3 -I -", "python3 -", "python3", "python3 -I", "python -", "python3.12 -I -", "/usr/bin/python3 -I -", "python3 -I -B -"):
            self.allowed(self.doc(receiver), self.tmp)

    def test_the_command_word_for_word_shape_is_allowed(self):
        cmd = "cd %s && python3 -I - <<'EOF'\n%s\nEOF" % (self.p("work"), BODY)
        self.allowed(cmd, self.tmp)
        self.allowed(self.doc("python3 -I -", quote='"'), self.tmp)
        self.allowed(self.doc("python3 -I -", quote=""), self.tmp)
        self.allowed(self.doc("python3 -I -", after=" | tail -3"), self.tmp)
        self.allowed(self.doc("python3 -I -", after=" 2>&1 | tail -3"), self.tmp)

    # ---- the real refusals stay ----

    def test_a_shell_receiver_is_still_a_search(self):
        for receiver in ("bash", "sh", "bash -s", "zsh", "xargs", "cat | bash", "env bash"):
            self.refused(self.doc(receiver, body="tar -cf o.tar %s" % self.p("wall")), self.tmp)
            self.refused(self.doc(receiver, body="grep -r x ."), self.tmp)

    def test_a_program_that_can_reach_another_program_by_any_name_is_read_as_before(self):
        """Security review of the fix: a text that names a way to start a process is not exempt, whatever it does with it."""
        for body in ("import os\ngetattr(os, 'sys' + 'tem')('grep -r x .')", "__import__('os').system('grep -r x .')", "import ctypes", "import pty\npty.spawn(['grep', '-r', 'x'])",
                     "import importlib\nimportlib.import_module('subprocess')", "import os\nos.execvp('grep', ['grep', '-r', 'x', '.'])", "import runpy"):
            self.refused(self.doc("python3 -I -", body=body + "\nprint('grep -r x .')"), self.tmp)

    def test_an_end_word_that_bash_would_join_with_more_text_is_not_stripped(self):
        """Security review of the fix: `<<E"O"F` ends at a line EOF in bash, so a line `E` further down must not hide what stands between."""
        text = "python3 -I - <<E\"O\"F\nx = 1\nEOF\ngrep -r x .\nE"
        self.refused(text, self.tmp)
        self.refused(text.replace('E"O"F', "'EOF'x").replace("\nE", "\nEOFx"), self.tmp)
        self.allowed(self.doc("python3 -I -", after=" ; echo done"), self.tmp)

    def test_the_glued_end_word_is_kept_for_a_cat_receiver_too(self):
        """Second review of the fix: the same `<<E"O"F` text with a cat in front is a heredoc whose end bash and the wall read differently."""
        for receiver in ("cat", "cat -n"):
            self.refused("%s <<E\"O\"F\nx = 1\nEOF\ngrep -r x .\nE" % receiver, self.tmp)

    def test_a_backslash_in_a_double_quoted_end_word_keeps_the_body(self):
        """Second review of the fix: bash takes `<<"E\\$F"` as the end word E$F (the backslash goes), so a line E$F ends the body and `grep -r x .` after it
        runs; the wall's end word was E\\$F and swallowed that line."""
        for receiver in ("python3 -I -", "cat"):
            self.refused('%s <<"E\\$F"\nx = 1\nE$F\ngrep -r x .\nE\\$F' % receiver, self.tmp)

    def test_a_line_continuation_after_the_operator_keeps_the_body(self):
        """Second review of the fix: `python3 - <<EOF \\` continues onto the next line, so `; grep -r x .` is part of the command line and the body starts
        after it; the wall took it for body text."""
        for receiver in ("python3 -I -", "cat"):
            self.refused("%s <<EOF \\\n; grep -r x .\nprint(1)\nEOF" % receiver, self.tmp)
        self.refused("python3 -I - <<EOF \\  \n; grep -r x .\nprint(1)\nEOF", self.tmp)

    def test_a_heredoc_operator_in_a_comment_or_a_quote_is_no_heredoc(self):
        """Security review of the second fix: bash reads no heredoc in `python3 - # <<EOF` (a comment) or `echo "x <<EOF"` (a quote), so the lines below
        run as commands; the wall found the operator by pattern and dropped them as its body."""
        for head in ("python3 -I - # <<EOF", "python3 -I - #<<EOF", 'echo "x <<EOF"', "echo 'x <<EOF'", "cat # note <<EOF", "echo a; python3 - # <<EOF"):
            self.refused("%s\ngrep -r x .\nEOF" % head, self.tmp)
        self.allowed(self.doc("python3 -I -", after=" # a trailing note"), self.tmp)
        self.allowed("echo a#b; " + self.doc("python3 -I -"), self.tmp)

    def test_a_quote_opened_on_an_earlier_line_makes_the_operator_no_heredoc(self):
        """Blind review of the third round: `echo 'a` opens a quote that runs to the next one, so the `<<EOF` on the second line is inside the string and
        `grep -r x .` runs after the closing quote; the wall looked only at the operator's own line and dropped it as a python body."""
        for quote in ("'", '"'):
            self.refused("echo %sa\npython3 -I - <<EOF\n%s; grep -r x .\nEOF" % (quote, quote), self.tmp)
        self.refused("echo $'x\\'\npython3 -I - <<EOF\n'; grep -r x .\nEOF", self.tmp)

    def test_an_operator_line_that_ends_in_an_open_quote_stops_all_dropping(self):
        """Blind review of the fourth round: bash reads bodies after the first newline outside quotes, so in `cat <<A; echo 'x` the body of A is lines 4..5
        and `grep -r x .` runs; the wall took line 2 as the body, dropped the python body and let it through."""
        for first in ("cat", "python3 -I -"):
            text = "%s <<A; echo 'x\nA\ny'\npython3 -I - <<PY\nA\ngrep -r x .\nPY" % first
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))

    def test_a_second_heredoc_operator_on_one_line_stops_all_dropping(self):
        """Blind review of the fifth round: `cat <<A <<B` (or a quoted `<<A` before a real `cat <<PY`) reads its bodies in order, so a fake
        `python3 -I - <<PY` inside them is text and the `grep -r x .` after it runs; the wall saw only the first `<<` of the line."""
        for text in ("cat <<A <<B\nA\npython3 -I - <<PY\nB\ngrep -r x .\nPY",
                     'echo "<<A "; cat <<PY\nA\npython3 -I - <<Q\nPY\ngrep -r x .\nQ'):
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))
            self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))

    def test_an_operator_the_pattern_cannot_read_stops_all_dropping(self):
        """Security review of the fifth round: `cat <<1X` or a second `<<` with a word the pattern does not read still opens a body in bash, so a
        fake `python3 -I - <<PY` inside it is text and the `grep -r x .` after it runs."""
        for text in ("cat <<1X\npython3 -I - <<PY\n1X\ngrep -r x .\nPY",
                     "cat <<A <<1B\nA\npython3 -I - <<PY\n1B\ngrep -r x .\nPY",
                     "cat <<1B <<A\n1B\npython3 -I - <<PY\nA\ngrep -r x .\nPY"):
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))

    def test_a_shift_inside_arithmetic_is_no_heredoc(self):
        """Blind review of the fifth round: in `(( python3<<A ))` and `: $((python3<<A))` the `<<` is a left shift, so `grep -r x .` below runs;
        the wall took it for a python heredoc and dropped it as the body."""
        for recv in ("python3", "cat"):
            for head in ("(( %s<<A ))", ": $((%s<<A))", ": $[%s<<A]"):
                text = (head % recv) + "\ngrep -r x .\nA"
                self.refused(text, self.tmp)
                self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))
                self.assertIn("grep -r x .", w._strip_heredocs(text))

    def test_a_backslash_or_an_open_brace_before_the_operator_stops_all_dropping(self):
        """Blind review of the sixth round: `python3 -I -\\<<A` is no heredoc (`\\<` is a literal), a `<\\` newline `<A` is one, `(\\` newline `( python3<<A ))`
        is arithmetic and `: ${x:-a;python3 <<A }` keeps the `<<` inside a word; each ran `grep -r x .` while the wall dropped it as a python body."""
        for text in ("python3 -I -\\<<A\ngrep -r x .\nA", "python3\\<<A\ngrep -r x .\nA",
                     "cat <\\\n<A\npython3 -I - <<PY\nA\ngrep -r x .\nPY",
                     "(\\\n( python3<<A ))\ngrep -r x .\nA",
                     ": ${x:-a;python3 <<A }\ngrep -r x .\nA", ": ${x:-a\npython3 <<A }\ngrep -r x .\nA"):
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))
            self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))
        self.allowed(self.doc("python3 -I -", after=" 2>&1 | tail -3"), self.tmp)
        # a heredoc inside a substitution that closes on its own line has an empty body in bash (blind review of the seventh round)
        for recv in ("python3 -", "cat"):
            for text in ("echo `%s <<A `\ngrep -r x .\nA" % recv, "x=$(%s <<A )\ngrep -r x .\nA" % recv,
                         "diff <(%s <<A ) /dev/null\ngrep -r x .\nA" % recv, "tee >(%s <<A ) </dev/null\ngrep -r x .\nA" % recv):
                self.refused(text, self.tmp)
                self.assertIn("grep -r x .", w._strip_heredocs(text))
                self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))
        # a closer elsewhere pairs with no opener here, and an opener after the operator counts too (security review of the sixth round)
        for text in ('echo "))"; (( python3<<A\ngrep -r x .\nA', 'echo "}"; : ${x:-a;python3 <<A }\ngrep -r x .\nA',
                     'python3 <<A ${x:-a\nA\ngrep -r x .\n}'):
            self.refused(text, self.tmp)

    def test_an_extglob_group_or_a_double_bracket_stops_all_dropping(self):
        """Blind review of the ninth round: inside `@(..)`, `!(..)`, `+(..)`, `*(..)`, `?(..)` (extglob) and inside `[[ .. ]]` the `<<` is text, not an operator,
        so `grep -r x .` below runs; the wall took it for a python heredoc body and dropped it."""
        for text in ("shopt -s extglob\n: @(python3 - <<A )\ngrep -r x .\nA",
                     "cat @(cat <<A )\ngrep -r x .\nA",
                     "shopt -s extglob\n: !(python3 - <<A )\ngrep -r x .\nA",
                     "[[ x == @(cat <<A ) ]]\ngrep -r x .\nA",
                     "[[ python3 <<A ]]\ngrep -r x .\nA"):
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))
            self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))

    def test_an_alias_a_sourced_file_an_eval_or_a_function_stops_all_dropping(self):
        """Blind review of the tenth round: an alias, a sourced file, an eval or a function can spell `@(` or `[[` (or turn a receiver name into anything) from text
        that holds neither, so the operator's meaning is not ours to say once one of them is in the shell text."""
        for text in ("shopt -s extglob expand_aliases\nalias python3=\": @''(python3 -\"\npython3 <<A )\ngrep -r x .\nA",
                     "shopt -s expand_aliases\nalias python3=\"[\"\"[ python3\"\npython3 <<A ]]\ngrep -r x .\nA",
                     ". ./defs.sh\npython3 <<A )\ngrep -r x .\nA",
                     "source ./defs.sh\npython3 <<A )\ngrep -r x .\nA",
                     "eval \"$DEFS\"\npython3 <<A )\ngrep -r x .\nA",
                     "python3() { :; }\npython3 <<A )\ngrep -r x .\nA",
                     "function python3 { :; }\npython3 <<A )\ngrep -r x .\nA",
                     # the same words after another command word (security-guidance note on #367)
                     "echo hi && builtin source ./d.sh\npython3 <<A )\ngrep -r x .\nA",
                     "command . ./d.sh\npython3 <<A )\ngrep -r x .\nA",
                     "enable -n true\npython3 <<A )\ngrep -r x .\nA",
                     "x=1 eval \"$D\"\npython3 <<A )\ngrep -r x .\nA",
                     "shopt -s expand_aliases\npython3 <<A )\ngrep -r x .\nA"):
            self.refused(text, self.tmp)
            self.assertIn("grep -r x .", w._strip_heredocs(text))
            self.assertIn("grep -r x .", w._strip_heredocs(text, python_only=True))

    def test_an_end_line_that_is_never_found_stops_all_dropping(self):
        """Blind review of the fourth round: `cat <<E"O"F` ends at EOF in bash; the wall found no line E and went on dropping later bodies."""
        for word in ('E"O"F', "'E'\"OF\"", "E\\OF"):
            self.refused("cat <<%s\npython3 -I - <<PY\nEOF\ngrep -r x .\nPY" % word, self.tmp)

    def test_a_kept_body_is_not_fed_to_the_quote_scan(self):
        """Blind review of the fourth round: an apostrophe in an earlier kept body (cat > x.md) opened a quote in the scan, so the python operator was
        judged not live and its body was read as shell."""
        text = "cat > notes.md <<'EOF'\nDon't do this\nEOF\n" + self.doc("python3 -I -")
        # (the list-search path reads this text through _strip_heredocs(python_only=True); the full check also meets the cat line in its other readings,
        # so the proof is the stripped text: the python body is gone and the cat body stays)
        self.assertIn("Don't do this", w._strip_heredocs(text, python_only=True))
        self.assertNotIn("grep -r x .", w._strip_heredocs(text, python_only=True))

    def test_an_ansi_c_string_is_read_the_way_the_statement_splitter_reads_it(self):
        """Security review of the third round: in `$'..'` a backslash takes the next character, so `$'x\\'` leaves the string open and the `<<EOF` after it is
        inside it; the operator scan read the `\\'` as the end of a plain quote and called the operator live. `$$` is the process number, then the quote is plain."""
        for head in ("echo $'x\\'; python3 -I -", "echo $$$'x\\'; python3 -I -", "echo $'a\\\\\\'b; cat", "echo a\n# it's\necho $'x\\'; cat"):
            self.assertFalse(w._operator_is_live(head), head)  # inside the open string: no heredoc starts here
        for head in ("echo $'it\\'s'; python3 -I -", "echo $$'a'; python3 -I -", "echo $'a'\n# it's\npython3 -I -"):
            self.assertTrue(w._operator_is_live(head), head)
        self.allowed("echo $'it\\'s'\n" + self.doc("python3 -I -"), self.tmp)
        self.allowed("echo $$'a'\n" + self.doc("python3 -I -"), self.tmp)

    def test_a_closed_quote_or_a_comment_on_an_earlier_line_leaves_the_heredoc_a_heredoc(self):
        self.allowed("echo 'a'\n" + self.doc("python3 -I -"), self.tmp)
        self.allowed("echo \"it's\"\n" + self.doc("python3 -I -"), self.tmp)
        self.allowed("# don't mind this\n" + self.doc("python3 -I -"), self.tmp)

    def test_python_piped_into_a_shell_is_still_read_as_its_receiver_gets_it(self):
        for after in (" | bash", " | sh", " | xargs"):
            self.refused(self.doc("python3 -I -", after=after), self.tmp)

    def test_a_search_typed_outside_the_text_is_still_a_search(self):
        self.refused(self.doc("python3 -I -", tail="\ngrep -r x ."), self.tmp)
        self.refused(self.doc("python3 -I -", tail="; tar -cf o.tar ."), self.tmp)
        self.refused("grep -r x . && " + self.doc("python3 -I -"), self.tmp)
        self.refused("tar -cf o.tar . && " + self.doc("python3 -I -"), self.tmp)

    def test_a_python_program_that_starts_another_program_is_still_read_as_text(self):
        for body in ("import os\nos.system('tar -cf o.tar .')", "import subprocess\nsubprocess.run(['grep', '-r', 'x', '.'])", "import os\nos.popen('grep -r x .')"):
            self.refused(self.doc("python3 -I -", body=body), self.tmp)

    def test_a_python_receiver_with_an_inline_program_or_other_shape_is_not_dropped(self):
        for receiver in ("python3 -c 'import sys' -", "python3 -m http.server", "python3 x.py", "python3 -I x.py -", "python3 - tar -cf"):
            self.refused(self.doc(receiver, body="grep -r x ."), self.tmp)

    def test_a_listed_path_in_the_text_is_still_refused(self):
        self.refused(self.doc("python3 -I -", body="print(open('%s').read())" % os.path.join(self.p("wall/clientA"), "docs", "secret.txt")), self.tmp)
        self.refused(self.doc("python3 -I -", body="print(open('%s').read())" % self.pfile), self.tmp)


if __name__ == "__main__":
    unittest.main()

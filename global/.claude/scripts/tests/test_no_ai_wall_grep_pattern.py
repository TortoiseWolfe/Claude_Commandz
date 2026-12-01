"""Hub cases 1 and 2 (1 Dec 2026, lane rule-g): the pattern of a plain `grep` is text, never a path. Fake folders only; every name is made up.

Case 2: `grep -h -o -E 'W8[^a-z]{0,6}/home[^ `)]+|worktrees/x--[a-z0-9-]+' /lane/handoff.md | sort | uniq -c | sort -rn | head -4` was refused as "the no-AI list is private
config and this search would read it". The regex words `/home[^` were read as a root above the list's folder, and the backtick inside the single quotes made the whole line one
uncertain group in which `sort -rn` counted as a recursive `-r`.
Case 1: the same pattern in `grep -rh ... $B/*.md` was refused as a search that walks into a listed folder (the same `/home` word, read as a root).
Now the pattern word of a plain grep, egrep, fgrep or rg (the first word after the flags that take no value, or the value of -e / --regexp) is blanked before the checks read the
text. A real folder or file named on the command line is judged as before, and any shape the reader cannot place with certainty (a flag that takes a value, a `$` or backtick
in a double-quoted pattern, an escape, a heredoc) keeps its old reading."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class GrepPatternIsText(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        self.lane = os.path.join(self.home, "lane")
        os.makedirs(self.lane)
        with open(os.path.join(self.lane, "handoff.md"), "w") as fh:
            fh.write("x")
        self.up = self.tmp  # a folder ABOVE the listed ones and the list file: the `/home` of the real cases

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.lane}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        r = self.run_bash(command)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    # ---- the hub's two commands, with the fake folders ----
    def test_case_2_a_pipeline_with_a_path_like_regex_and_a_backtick(self):
        self.allowed("grep -h -o -E 'W8[^a-z]{0,6}%s[^ `)]+|worktrees/x--[a-z0-9-]+' %s/handoff.md | sort | uniq -c | sort -rn | head -4" % (self.up, self.lane))

    def test_case_1_a_recursive_grep_over_files_with_a_path_like_regex(self):
        self.allowed("B=%s; grep -rh -o -E '(W8|BB|LIB) *(=|is|:) *`?%s[^ `]+' $B/*.md" % (self.lane, self.up))
        self.allowed("grep -rh -o -E '(W8|BB) *(=|is) *%s[^ ]+' %s/*.md" % (self.up, self.lane))

    def test_other_ways_to_hand_grep_its_pattern(self):
        self.allowed("grep -rn -e '%s/x' %s/handoff.md" % (self.up, self.lane))
        self.allowed("grep -rn --regexp='%s/x' %s/handoff.md" % (self.up, self.lane))
        self.allowed("egrep -rh \"%s/x|y\" %s/handoff.md" % (self.up, self.lane))
        self.allowed("rg -n '%s/x' %s/handoff.md" % (self.up, self.lane))
        self.allowed("fgrep -c '%s/x' %s/handoff.md" % (self.up, self.lane))

    # ---- what still refuses ----
    def test_a_real_root_in_the_command_still_refuses(self):
        self.refused("grep -rh 'x' %s" % self.up)
        self.refused("grep -rh 'x' %s/wall/clientA" % self.tmp)
        self.refused("grep -r -e 'x' %s" % self.up)
        self.refused("grep -rh 'x' %s/wall/clientA/docs/secret.txt" % self.tmp)

    def test_a_pattern_does_not_hide_a_real_path_beside_it(self):
        self.refused("grep -rh '%s/x' %s" % (self.up, self.up))
        self.refused("cat %s/wall/clientA/docs/secret.txt | grep -h '%s/x'" % (self.tmp, self.up))
        self.refused("grep -h -f %s/wall/clientA/docs/secret.txt %s/handoff.md" % (self.tmp, self.lane))

    def test_a_pattern_that_could_be_code_is_read_as_before(self):
        # a flag that takes a value, an expansion inside double quotes and an escape leave the old reading, so the pattern stays text the checks see
        self.refused("grep -r -A 2 '%s/x' %s" % (self.up, self.up))
        self.refused("grep -r \"$(echo %s)\" %s/wall" % (self.up, self.tmp))
        self.refused("grep -r '%s/x' \\\n%s" % (self.up, self.up))

    def test_a_quoted_word_that_turns_out_to_be_a_file_or_an_option_is_not_blanked(self):
        # blind review: GNU grep and rg take options anywhere, so a word read early as the pattern can be a file once a later -e / -f / --files shows up
        p = os.path.join(self.tmp, "wall", "clientA", "docs", "secret.txt")
        for cmd in ("grep '%s' -e ''" % p, "grep '%s' -f pats.txt" % p, "rg '%s' -e ''" % p, "rg '%s' --files" % p, "grep -- '' -e '%s'" % p):
            self.refused(cmd)
        # a quoted word that starts with "-" is an option: it is never blanked (whether the wall refuses such an option itself is outside this change)
        for cmd in ("grep '-f%s' -o known.txt" % p, "grep '--file=%s' -c x" % p, "rg '--ignore-file=%s' p ." % p, "rg '--pre=%s' p ." % p):
            self.assertEqual(w._blank_search_patterns(cmd), cmd)
        self.assertEqual(w._blank_search_patterns("grep '/a/b' -e ''"), "grep '/a/b' -e ''")

    def test_an_ansi_c_or_locale_quote_is_not_read_as_a_plain_quote(self):
        # the quote reader and bash could end a $'..' string in different places
        p = os.path.join(self.tmp, "wall", "clientA", "docs", "secret.txt")
        for cmd in ("grep $'x\\'' '%s' %s" % (p, self.up), "grep $\"x\" %s -r" % p, "grep -r $'a\\' %s' %s" % (self.up, self.up)):
            self.assertEqual(w._blank_search_patterns(cmd), cmd)

    def test_a_plain_assignment_before_the_grep_is_fine_but_a_rebind_is_not(self):
        self.allowed("B=~/lane; grep -rh -o -E '%s[^ ]+' $B/*.md" % self.up)
        for head in ("hash -p /bin/bash grep", "alias grep=eval", "grep() { eval \"$2\"; }", "PATH=.:$PATH", "BASH_ENV=/tmp/e", "X=$(id)"):
            self.refused("%s; grep -rh '%s/x' %s" % (head, self.up, self.up))

    def test_a_write_in_the_same_text_is_still_judged(self):
        wall = os.path.join(self.home, ".claude", "no-ai-wall")
        os.makedirs(wall, exist_ok=True)
        self.refused("grep -h '%s/x' %s/handoff.md > %s/no_ai_wall.py" % (self.up, self.lane, wall))

    def test_the_blanking_changes_only_the_pattern_word(self):
        before = "grep -rh -o -E '(a|b) `?%s[^ `]+' %s/*.md" % (self.up, self.lane)
        after = w._blank_search_patterns(before)
        self.assertIn(self.lane + "/*.md", after)
        self.assertNotIn(self.up + "[", after)
        self.assertNotIn("`", after)
        self.assertEqual(w._blank_search_patterns("echo hi"), "echo hi")
        # a text it cannot read with certainty comes back as it was
        for odd in ("grep 'a %s' f; echo `id`" % self.up, "grep 'abc f", "grep -A 2 'x' f", "grep \"$X\" f", "cat <<EOF\ngrep 'x' f\nEOF"):
            self.assertEqual(w._blank_search_patterns(odd), odd)


if __name__ == "__main__":
    unittest.main()

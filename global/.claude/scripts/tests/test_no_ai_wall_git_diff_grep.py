"""`git diff | grep -c .` is no `git grep` (2 Dec 2026, the notes-chorus lane's gain-and-tests call). Fake folders only; every name is made up.

A heredoc (or a parenthesis) in a command makes the wall read the whole text as one group of words. In that group the check for `git grep` looked for the word grep
anywhere in the three words after git, so `git diff | grep -c .` read as a recursive `git grep`, the `.` of `grep -c .` became the folder the shell may have changed to
(home, after a `cd`), and home holds the no-AI folder: refused as "this search would walk into a folder on the no-AI list". The subcommand of git is the first word that
is not an option (or an option's value); only `git grep` is a search. The second half proves a real git grep, however its options are spelled, is still read."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class GitDiffPipedToGrepIsNoGitGrep(base.Fixture):
    def setUp(self):
        super().setUp()
        os.makedirs(self.p("home/backups/clientA"))
        self.paths(self.p("home/backups/clientA"), self.p("wall/clientB"))  # one listed folder inside the fake home, so a search rooted at home would walk into it
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.work = os.path.join(self.home, "repos", "chorus")
        os.makedirs(os.path.join(self.work, "src"))
        with open(os.path.join(self.work, "package.json"), "w") as fh:
            fh.write("{}\n")

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.work}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        r = self.run_bash(command)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    HEREDOC = "python3 - <<'E'\nimport json\np='x.json'\nd=json.load(open(p))\nd['c']=1\nE\n"

    def test_the_refused_call_is_allowed(self):
        self.allowed("cd %s; %sgit diff --stat; git diff | grep -c .; (timeout 1500 docker run --rm -v \"$PWD\":/app -w /app node:24-slim npm test > /tmp/o.out 2>&1; "
                     "echo done >> /tmp/o.out) & sleep 1; grep -n '\"test\"' package.json" % (self.work, self.HEREDOC))

    def test_the_near_neighbours_are_allowed(self):
        for tail in ("git diff | grep -c .", "git diff --stat | grep -c .", "git log | grep -c .", "git status | grep -c .", "git diff HEAD | grep -c ."):
            for head in ("cd %s; " % self.work, ""):
                with self.subTest(head + tail):
                    self.allowed("%s%s%s" % (head, self.HEREDOC, tail))
                    self.allowed("%s(true; %s)" % (head, tail))

    def test_a_real_git_grep_is_still_read(self):
        # In a whole-text group (heredoc first) a real git grep that walks the folder above the no-AI folders stays refused.
        for tail in ("git grep -n x", "git -C %s grep -n x" % self.home, "git --no-pager grep -n x", "git -c core.pager=cat grep -n x", "git --git-dir=x grep -n x",
                     "git --git-dir x grep -n x", "git -C . -P grep -n x", "git -c a=b -c c=d grep x"):
            for head in ("cd %s; " % self.home,):
                with self.subTest(head + tail):
                    self.refused("%s%s%s ." % (head, self.HEREDOC, tail))

    def test_an_option_that_takes_a_value_before_grep_is_still_read(self):
        # Review of PR 426: git 2.47 runs `git --attr-source TREE grep` and `git --shallow-file F grep`; reading TREE or F as the subcommand let the search through.
        # An option the wall does not know is read the same way, so one git adds later stays refused.
        tree = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        for tail in ("git --attr-source %s grep -n x" % tree, "git -P --attr-source %s grep -n x" % tree, "git --attr-source %s -P grep -n x" % tree,
                     "git --shallow-file /dev/null grep -n x", "git --some-new-option v grep -n x", "git -C . --attr-source %s grep -n x" % tree):
            for head in ("cd %s; " % self.home, "cd %s; %s" % (self.home, self.HEREDOC)):
                with self.subTest(head + tail):
                    self.refused("%s%s ." % (head, tail))
        # Options git knows take no value stay plain: the word after them is the subcommand.
        for tail in ("git --no-pager log grep", "git -P diff grep"):
            with self.subTest(tail):
                self.allowed("cd %s; %s%s | grep -c ." % (self.work, self.HEREDOC, tail))

    def test_a_recursive_grep_after_git_diff_is_still_read(self):
        self.refused("cd %s; %sgit diff | grep -rn x ." % (self.home, self.HEREDOC))
        self.refused("cd %s; %sgit diff --stat; grep -rn x ." % (self.home, self.HEREDOC))


if __name__ == "__main__":
    unittest.main()

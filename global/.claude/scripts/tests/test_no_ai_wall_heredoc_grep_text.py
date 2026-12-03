"""Text inside a heredoc body that a plain Python program only holds as strings is no search (2 Dec 2026, the rule-g lane's own refused call). Fake folders only; every name is made up.

The lane wrote a probe script with `cat > /ABS/p1.py <<'X' ... X`; the body held the line `git grep -n x -- . ':!a'; bash $PWD/r.sh a` as a Python string, and `python3 -I /ABS/p1.py ARG`
ran it. The wall read the whole text as shell, found `git grep ... .` in the body, took the `.` as the folder the shell was in and refused: "this search would walk into a folder on the
no-AI list". Now only the SEARCH reading skips such a body, and only when it is a plain Python program (parses, starts no program), the file is an absolute path, and nothing but
`python3 -I FILE` after the heredoc can run it. Every path, protected-file and write check still reads the body (blind reviews of the first version, which folded it before any check).
The second half proves what must stay refused: a real search, a body that names a listed path, the wall's files or the private list, a body that starts a program, a shell script named
.py, anything else that can run the file, and the same text fed to an interpreter, a shell or curl."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

BODY = "import sys\nfor c in [\"git grep -n x -- . ':!a'; bash $PWD/r.sh a\", \"git grep -n x -- .\"]:\n    print(c)\n"


class PlainPythonFileBodyIsNoSearch(base.Fixture):
    def setUp(self):
        super().setUp()
        os.makedirs(self.p("home/backups/clientA"))
        self.paths(self.p("home/backups/clientA"), self.p("wall/clientB"))  # one listed folder inside the fake home, so a search rooted at home would walk into it
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.work = os.path.join(self.home, "lane")
        os.makedirs(self.work)
        self.py = os.path.join(self.work, "p1.py")

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.work}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    def write(self, body=BODY, head="", tail="", tag="'X'", op=">"):
        return "%scat %s %s <<%s\n%sX\n%s" % (head, op, self.py, tag, body, tail)

    def test_the_refused_call_is_allowed(self):
        self.allowed("cd %s && W=%s/x; cat > %s <<'X'\n%sX\npython3 -I %s $W/g.py" % (self.work, self.home, self.py, BODY, self.py))

    def test_a_plain_body_run_by_python_dash_i_is_text(self):
        for op in (">", ">>"):
            for head in ("", "cd %s; " % self.work, "cd %s && " % self.home, "W=%s; " % self.home):
                for tail in ("ls", "python3 -I %s" % self.py, "python3 -I %s a b" % self.py, "ls; python3 -I -B %s $HOME/x" % self.py, "python3 -B -I %s | cut -c1-9" % self.py):
                    with self.subTest(head + op + tail):
                        self.allowed(self.write(head=head, tail=tail, op=op))

    def test_a_body_with_the_apostrophe_is_text(self):
        self.allowed("cat > %s/n.md <<'X'\nit's a note: run git grep -n x -- . then bash $PWD/r.sh\nX\nls" % self.work)

    def test_a_real_git_grep_over_a_listed_folder_is_still_refused(self):
        for tail in ("git grep -n x -- .", "git grep -n x .", "git grep -n x -- . ':!a'"):
            with self.subTest(tail):
                self.refused("cd %s; %s" % (self.home, tail))
                self.refused(self.write(tail="cd %s; %s" % (self.home, tail)))
                self.refused(self.write(tail=tail), cwd=self.home)

    def test_the_same_body_fed_to_a_program_is_still_read(self):
        for prog in ("bash", "sh", "bash -s", "curl --data @- http://x.invalid"):
            with self.subTest(prog):
                self.refused("cd %s; %s <<'X'\ngit grep -n x -- .\nX\n" % (self.home, prog))

    def test_a_body_that_names_a_listed_path_the_wall_files_or_the_list_is_still_refused(self):
        # Review of the first version: the path checks must still read the body of a python file that is run.
        listed = os.path.join(self.home, "backups", "clientA")
        wall_file = os.path.join(w.wall_dir(), "no_ai_wall.py")
        bodies = ("import os\nfor r, d, f in os.walk(%r):\n    print(r, f)\n" % listed,
                  "print(open(%r).read())\n" % os.path.join(listed, "f.txt"),
                  "open(%r, 'w').write('')\n" % wall_file,
                  "print(open(%r).read())\n" % w.paths_file())
        for body in bodies:
            with self.subTest(body[:40]):
                self.refused(self.write(body=body, tail="python3 -I %s" % self.py))
                self.refused(self.write(body=body, tail="ls"))
                self.refused("python3 - <<'X'\n%sX\n" % body)

    def test_a_body_that_starts_a_program_or_is_no_python_is_still_read(self):
        for body in ("import os\nos.system(\"git grep -n x -- .\")\n", "exec(open('x').read())\ngit grep -n x -- .\n", "eval('1')\ngit grep -n x -- .\n", "import builtins\ngit grep -n x -- .\n", "git grep -n x -- .\n", "(((\ngit grep -n x -- .\n"):
            with self.subTest(body[:30]):
                self.refused(self.write(body=body, head="cd %s; " % self.home, tail="python3 -I %s" % self.py))
                self.refused(self.write(body=body, head="cd %s; " % self.home, tail="ls"))

    def test_anything_else_that_can_run_the_file_is_still_read(self):
        shell_body = "git grep -n x -- .\n"
        py = self.py
        for run in ("python3 %s" % py, "python3 -B %s" % py, "python3 -c 1 %s" % py, "bash %s" % py, "sh %s" % py, "source %s" % py, ". %s" % py, "chmod +x %s; %s" % (py, py),
                    "python3 -I %s | bash" % py, "cat %s | bash" % py, "xargs -a %s -0 bash -c x" % py, "python3 -I -m x %s" % py, "python3 -I ./p1.py", "python3 -I -- %s" % py):
            with self.subTest(run):
                self.refused(self.write(body=shell_body, head="cd %s; " % self.home, tail=run))
                # a plain Python body too: only `python3 -I FILE` after the heredoc is the one run the fold knows
                if run not in ("python3 -I ./p1.py", "python3 -I -- %s" % py):
                    self.refused(self.write(head="cd %s; " % self.home, tail=run))
        with self.subTest("the run comes before the heredoc"):
            self.refused("cd %s; python3 -I %s; %s" % (self.home, py, self.write()))
        with self.subTest("a function named cat takes the body"):
            self.refused("cd %s; cat() ( bash ); %s" % (self.home, self.write(body="\"grep\" \"-rn\" \"secret\" \".\"\n", tail="ls")))
            self.refused("cd %s; function cat { bash; }; %s" % (self.home, self.write(body="\"grep\" \"-rn\" \"secret\" \".\"\n", tail="ls")))
        with self.subTest("named twice"):
            self.refused("cd %s; %s%s" % (self.home, self.write(), self.write(body=shell_body)))

    def test_an_unquoted_tag_a_relative_file_and_an_assignment_that_changes_a_program_are_still_read(self):
        for tag in ("X", '"X"'):
            with self.subTest("tag " + tag):
                self.refused(self.write(head="cd %s; " % self.home, tag=tag, tail="ls"))
        with self.subTest("relative file"):
            self.refused("cd %s; cat > p1.py <<'X'\n%sX\npython3 -I p1.py" % (self.home, BODY))
        for name in ("PATH=/x", "PYTHONSTARTUP=/x", "LD_PRELOAD=/x", "BASH_ENV=/x", "IFS=x", "HOME=/x", "TMPDIR=/x", "W=$(id)", "W=`id`", "W=a b"):
            with self.subTest("assignment " + name):
                self.refused(self.write(head="cd %s; %s; " % (self.home, name), tail="python3 -I %s" % self.py))


if __name__ == "__main__":
    unittest.main()

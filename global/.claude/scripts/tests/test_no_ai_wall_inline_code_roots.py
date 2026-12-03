"""The code of a plain `python3 -c "..."` is not a folder a recursive search beside it walks (3 Dec 2026, the rec-137 lane's layerOf search).
Fake folders only; every name is made up.

The lane's call was `for f in src/game/performance/*.json; do python3 -c "...'$f'.split('/')[-1]..."; done; grep -rn "layerOf(" src/game --include=*.js ...`. The wall reads every
word of a command that holds a recursive reader (`grep -r`) as a root that reader may walk, and the `'/'` in the python code is a root that reaches the no-AI list. The code of a plain
`python3 -c` (no way to start another program, no `$(`) is that program's text, as a plain heredoc's body already is, so it is left out of the roots.

The second half is what stays refused. That includes a `~` or a search phrase in the body of a plain python heredoc beside a `cp -r` in a `docker run`: the wall reads that whole text
widely on purpose (a python program may write a script that the next command runs, test_a_python_heredoc_that_writes_a_script_which_a_shell_then_runs), so those two calls are made
one after the other, never as one command."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class InlineCodeRoots(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"), os.path.join(self.home, "backups", "clientC"))  # a listed folder under the home folder, so `~` reaches it
        os.makedirs(os.path.join(self.home, "backups", "clientC"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.wt = os.path.join(self.home, "repos", ".worktrees", "x--topic")
        os.makedirs(os.path.join(self.wt, "src", "game", "performance"))
        for n in ("a.json", "b.json"):
            with open(os.path.join(self.wt, "src", "game", "performance", n), "w") as fh:
                fh.write("{}")
        self.scratch = os.path.join(self.home, "scratch")
        os.makedirs(self.scratch)

    def run_bash(self, command):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.wt}, w.load_paths())

    def allowed(self, command):
        r = self.run_bash(command)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command):
        self.assertIsNotNone(self.run_bash(command), "wrongly allowed: %r" % command)

    def docker_step(self):
        return ("S=%s; timeout 900 docker run --rm --name x-pr --cap-add SYS_ADMIN -v %s:/src:ro python:3.12 bash -c 'cp -r /src /w && cd /w && rm -f .git && git init -q && "
                "git add -A && python3 -m pytest -q x/test_a.py' > $S/out.txt 2>&1\ngrep -E \"passed|failed\" $S/out.txt | head\n" % (self.scratch, self.wt))

    def heredoc(self, line):
        return "python3 - <<'EOF'\np='x/a.py'\ns=open(p).read()\n%s\nopen(p,'w').write(s)\nEOF\n" % line

    # ---- the layerOf call: a '/' in the code of a python3 -c
    def test_a_slash_in_the_code_of_a_python_c_is_no_root_for_a_grep_beside_it(self):
        self.allowed("python3 -c \"print('x'.split('/')[-1])\"; grep -rn layerOf src/game --include=*.js | head")

    def test_the_loop_over_json_files_then_a_recursive_grep(self):
        self.allowed("for f in src/game/performance/*.json; do python3 -c \"\nimport json;d=json.load(open('$f'));print('$f'.split('/')[-1], sorted(d))\"; done; "
                     "grep -rn \"layerOf(\" src/game --include=*.js --include=*.jsx | grep -v \"velocityLayers.js\" | cut -c1-170 | head")

    def test_single_quotes_and_flags(self):
        self.allowed("python3 -I -B -c 'print(\"/\".join([\"a\", \"b\"]))'; grep -rn x src")

    # ---- what is still refused
    def test_a_real_root_beside_the_python_c(self):
        self.refused("python3 -c \"print(1)\"; grep -rn x /")

    def test_a_python_c_that_starts_a_program_keeps_its_words_as_roots(self):
        self.refused("python3 -c \"import os; os.system('true')\"; grep -rn x /")
        self.refused("python3 -c \"import subprocess; print('/')\"; grep -rn x src")

    def test_a_substitution_inside_the_double_quotes_is_run_by_the_shell(self):
        self.refused("python3 -c \"$(echo /)\"; grep -rn x src")

    def test_python_as_an_argument_of_another_program_is_not_blanked(self):
        # automated review of e7187c2: `python3 -c "/"` after grep's own words is grep's root, not python's code
        self.refused("grep -rn x python3 -c \"/\"")
        self.refused("echo go | grep -r x python3 -c '/'")
        self.refused("find python3 -c \"/\" -name x")
        self.allowed("cd src; python3 -c \"print('/')\"")
        self.allowed("true && python3 -c \"print('/')\"; grep -rn x src")
        self.allowed("if true; then python3 -c \"print('/')\"; fi; grep -rn x src")

    def test_a_command_name_that_can_be_rebound_blanks_nothing(self):
        # automated review of e7187c2: a function, an alias or a changed PATH can make the word python3 a grep
        self.refused("python3() { grep -r x \"$@\"; }; python3 -c \"/\"")
        self.refused("PATH=/tmp/bin:$PATH; python3 -c \"/\"; grep -rn x src")
        # automated review of 08b03b5: the other ways to change the name lookup
        self.refused("PATH+=:/tmp/bin; python3 -c \"/\"; grep -rn x src")
        self.refused("export PATH=/tmp/bin:$PATH; python3 -c \"/\"; grep -rn x src")
        self.refused("source ./defs.sh; python3 -c \"/\"; grep -rn x src")
        self.refused(". ./defs.sh; python3 -c \"/\"; grep -rn x src")
        self.refused("shopt -s expand_aliases; python3 -c \"/\"; grep -rn x src")
        self.refused("declare -x PATH=/tmp/bin; python3 -c \"/\"; grep -rn x src")

    def test_a_real_root_beside_a_plain_python_heredoc(self):
        self.refused(self.heredoc("x='~'") + "grep -rn x /\n")
        self.refused(self.heredoc("x='~'") + self.docker_step().replace("cp -r /src /w", "cp -r / /w"))

    def test_a_heredoc_program_that_starts_a_search_of_the_home_folder(self):
        self.refused("python3 - <<'EOF'\nimport os\nos.system('grep -r x /')\nEOF\n" + self.docker_step())

    def test_a_plain_heredoc_with_a_tilde_or_a_search_phrase_beside_a_docker_cp_r_is_read_widely(self):
        # not a false refusal to fix here: a python program can write the script the next command runs. Split into two calls.
        self.refused(self.heredoc("x='~'") + self.docker_step())
        self.refused(self.heredoc("y='grep -r foo /'") + self.docker_step())
        self.allowed(self.heredoc("x='~'"))
        self.allowed(self.docker_step())

    def test_a_python_heredoc_that_writes_a_script_which_a_shell_then_runs(self):
        # the body is data to python, but python writes it to a file and a shell runs that file: the search in the text is real
        self.refused("python3 - <<'EOF'\nopen('a.sh', 'w').write('grep -r x /')\nEOF\nbash a.sh\n")
        self.refused("python3 - <<'EOF'\nopen('a.sh', 'w').write('grep -r x /')\nEOF\nsh a.sh; grep -rn y src\n")

    def test_a_listed_path_named_in_a_plain_heredoc_is_still_refused(self):
        self.refused(self.heredoc("x=%r" % self.p("wall/clientA/docs")) + self.docker_step())


if __name__ == "__main__":
    unittest.main()

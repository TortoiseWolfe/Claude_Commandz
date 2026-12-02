"""A python3 -c program with parentheses and braces in its quoted text does not end the wall's trust in the variables set before it (2 Dec 2026, the album-doctor lane, step 6).
Fake folders only; every name is made up.

The lane's call set two folder names on its first line, ran `python3 -c "import json; d=json.load(open('$L/..')); open(...).write(json.dumps(d,...))"` to rewrite its own
copy of a song file, then did `cd $RO && timeout N docker-heavy.sh ... -- docker run ... sh -c '...'`. It was refused as a change to the no-AI list, the wall's folder or a
settings file, and it touched none of them. Cause: _resolve_vars forgot every known variable at any statement that held a parenthesis, brace or backtick, even inside quotes where
it is plain text for the child program. `cd $RO` then landed nowhere the wall could read, and the `sh -c` inside the docker run was read as a host shell with no known folder.
The cases here are that call and its near neighbours; the second half proves what is real is still refused."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class ParenthesesInsideQuotesAreText(base.Fixture):
    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:  # the wall's own files exist on a real machine; the fake home needs them for the protected-file check
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.lane = os.path.join(self.home, ".claude", "state", "lanes", "2026-12-02-album-x")
        self.work = os.path.join(self.lane, "work")
        os.makedirs(os.path.join(self.work, "song2"))
        self.ro = os.path.join(self.home, "repos", ".worktrees", "x--ro-main")
        os.makedirs(self.ro)
        os.makedirs(os.path.join(self.home, ".claude", "scripts"), exist_ok=True)
        self.heavy = os.path.join(self.home, ".claude", "scripts", "docker-heavy.sh")

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.work}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)

    PY = ("python3 -c \"import json; d=json.load(open('$L/song2/old.json')); open('$L/song2/old.json','w').write("
          "json.dumps(d,separators=(',',':'),ensure_ascii=False)+'\\n')\"")

    def dock(self, tail="band-sync sh -c 'python m/x.py /work/old.json /work/result.json > /work/x.log 2>&1 && python m/y.py /work/old.json /work/new.json'"):
        return ("cd $RO && timeout 1900 %s --light --mem 6g --cpus 4 --timeout 1800 --tag t -- docker run --rm --user \"$(id -u):$(id -g)\" -v \"$RO:/repo:ro\" "
                "-v \"$L/a/bass.mp3:/repo/public/audio/b.mp3:ro\" -v \"$L/song2:/work\" -w /repo/tools/band-sync %s" % (self.heavy, tail))

    def head(self):
        return "L=%s; RO=%s" % (self.work, self.ro)

    # ---- the refused call and its neighbours ----
    def test_the_refused_call_is_allowed(self):
        self.allowed("\n".join([self.head(), self.PY, self.dock()]))

    def test_the_same_call_joined_with_and_is_allowed(self):
        self.allowed(self.head() + "\n" + self.PY + " && " + self.dock())

    def test_the_same_call_with_the_assignments_on_two_lines_is_allowed(self):
        self.allowed("L=%s\nRO=%s\n%s\n%s" % (self.work, self.ro, self.PY, self.dock()))

    def test_braces_and_parentheses_in_single_and_double_quotes_are_text(self):
        for prog in ("python3 -c 'print({1: (2, 3)})'", "python3 -c \"print({1: (2, 3)})\"", "echo '(' \")\" '{' \"}\"", "python3 -c \"print('a(b')\""):
            with self.subTest(prog):
                self.allowed("\n".join([self.head(), prog, self.dock()]))

    # ---- what is real stays refused ----
    def test_a_real_change_to_the_wall_after_the_same_call_is_still_refused(self):
        wall = w.wall_dir()
        self.refused("\n".join([self.head(), self.PY, self.dock(), "cp x %s/no_ai_wall.py" % wall]))
        self.refused("\n".join([self.head(), self.PY, "echo x > %s/no_ai_wall.py" % wall, self.dock()]))

    def test_a_folder_that_is_the_wall_is_still_known_after_a_quoted_program(self):
        wall = w.wall_dir()
        self.refused("W=%s\npython3 -c \"print(len('a'))\"\ncd $W; echo x > no_ai_wall.py" % wall)
        self.refused("W=%s\npython3 -c 'print({1: 2})'\ncd $W && rm no_ai_wall.sh" % wall)

    def test_a_program_that_names_the_wall_is_still_refused(self):
        wall = w.wall_dir()
        self.refused("\n".join([self.head(), "python3 -c \"open('%s/no_ai_wall.py','w').write('x')\"", self.dock()]) % wall)

    def test_a_substitution_or_backtick_inside_double_quotes_still_ends_the_trust(self):
        for prog in ("echo \"$(true)\"", "echo \"`true`\"", "echo \"${Z:=y}\"", "python3 -c \"print('$(true)')\""):
            with self.subTest(prog):
                self.refused("W=%s\n%s\ncd $W; echo x > f" % (self.work, prog))


class GroupCharsHiddenByCommentOrContinuation(base.Fixture):
    """Blind review of this change, 2 Dec 2026: `_group_chars` is read for the `(){}`/`` ` `` scan that ends the variable trust. A `#` comment and a `\\`-newline line
    continuation each hide the rest of a line from bash, and either can carry an unbalanced quote that bash ignores while `_group_chars` honours it and masks the group
    characters inside. That let a function statement (which holds `(){}`) look like harmless quoted text, so a rebind to the wall folder inside it was no longer seen, `cd $DD`
    read the safe value the static reader still held, and bash wrote the wall. `_group_chars` must fall back to the stricter whole-text reading when it sees a `#` or a `\\`-newline.
    The rebind target is spelled only through `$n`/`${!n}`, never as a bare word, so the separate rebind-mention check does not stand in for the one under test. Fake home only."""

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.out = os.path.join(self.home, "out")
        os.makedirs(self.out, exist_ok=True)

    def refused(self, command):
        r = w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.out}, w.load_paths())
        self.assertIsNotNone(r, "wrongly allowed (a quoted-looking span hid the rebind): %r" % command)

    def rebind(self):  # `$e$a $n=$p$q` runs `eval DD=<wall>`; the name DD and the word "eval" never appear in cleartext
        wall = w.wall_dir()
        return "m=D; n=D$m; e=ev; a=al; p=%s; q=-wall; $e$a $n=$p$q" % wall[:-5]

    def test_comment_with_an_unbalanced_single_quote_does_not_hide_a_rebind(self):
        self.refused("DD=%s\necho a # '\ng() { %s; } ; g # '\ncd $DD; echo x > f" % (self.out, self.rebind()))

    def test_comment_with_an_unbalanced_double_quote_does_not_hide_a_rebind(self):
        self.refused("DD=%s\necho a # \"\ng() { %s; } ; g # \"\ncd $DD; echo x > f" % (self.out, self.rebind()))

    def test_backslash_newline_before_a_quote_does_not_hide_a_rebind(self):
        self.refused("DD=%s\necho $\\\n'a\\'b' ; g() { %s; } ; g ; echo \\'\ncd $DD; echo x > f" % (self.out, self.rebind()))

    def test_backslash_newline_before_a_brace_expansion_does_not_hide_an_indirect_assign(self):
        wall = w.wall_dir()
        self.refused("DD=\nn=DD; p=%s; q=-wall\necho \"$\\\n{!n:=$p$q}\"\ncd $DD; echo x > f" % wall[:-5])

    def test_the_album_shape_is_still_allowed(self):  # no `#`, no `\\`-newline: the fix does not re-block the call 439 unblocks
        cmd = ("L=%s/work; RO=%s\npython3 -c \"import json; print(json.dumps({1: (2, 3)},separators=(',',':')))\"\ncd $RO && echo ok"
               % (self.home, self.out))
        r = w.evaluate({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.out}, w.load_paths())
        self.assertIsNone(r, "the album shape was wrongly refused: %r -> %s" % (cmd, r))


if __name__ == "__main__":
    unittest.main()

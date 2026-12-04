"""The wall with the resolver in front of its "walk into a folder" refusal (issue 491, 4 Dec 2026). Fake folders only; every name is made up.

Refused five times in one day with no listed path anywhere in the call: `mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/` (alone, inside a docker run, and quoted as
prose in a report line). The wall reads "any command recurses" as "every word is a search root", and $HOME is a folder above a listed one. The resolver reads the call
like a shell: only `cp -r`'s source is opened. These tests keep every true block and allow only on a proof.

The layout is the real one: the list file and the listed folders stand under the home folder, so a word naming the home folder is a folder above both."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_no_ai_wall as base  # noqa: E402

w = base.w
RESOLVER = os.path.join(HERE, "..", "..", "hooks", "secret_resolve.py")


class Wall(base.Fixture):
    def setUp(self):
        super().setUp()
        for d in ("clients/clientA/docs", "clients/clientB", "open", "lane"):
            os.makedirs(os.path.join(self.home, d))
        self.shapes = os.path.join(self.tmp, "shapes.log")
        os.environ["NO_AI_SHAPE_LOG"] = self.shapes
        self.addCleanup(lambda: os.environ.pop("NO_AI_SHAPE_LOG", None))
        self.listed = self.paths(os.path.join(self.home, "clients/clientA"), os.path.join(self.home, "clients/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        for name in w._WALL_FILES:
            with open(os.path.join(w.wall_dir(), name), "w") as fh:
                fh.write("x")
        self.lane = os.path.join(self.home, "lane")
        self.script = os.path.join(self.lane, "report_line.py")
        with open(self.script, "w") as fh:
            fh.write("print(1)\n")
        self.patch = mock.patch.object(w, "_RESOLVER_PATH", os.path.realpath(RESOLVER))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        # The wall gives no proof for a command name that a folder outside the system folders could shadow. A CI runner puts its own python3 ahead of /usr/bin on PATH
        # (setup-python), so the allow tests that run python3 stood on the runner's PATH and were refused there (PR 500, run 47414415781). They run on a fixed PATH.
        env = mock.patch.dict(os.environ, {"PATH": "/usr/local/bin:/usr/bin:/bin"})
        env.start()
        self.addCleanup(env.stop)

    def run_bash(self, command, cwd=None):
        return w.evaluate({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.lane}, w.load_paths())

    def allowed(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNone(r, "wrongly refused: %r -> %s" % (command, r))

    def refused(self, command, cwd=None):
        r = self.run_bash(command, cwd)
        self.assertIsNotNone(r, "wrongly allowed: %r" % command)
        return r

    def shape_lines(self):
        try:
            with open(self.shapes) as fh:
                return fh.read().splitlines()
        except OSError:
            return []


class FalseRefusalsOfFourDecember(Wall):
    def test_a_folder_made_beside_a_recursive_copy_is_allowed(self):
        self.allowed("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        self.allowed("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/ && sed -i s/a/b/ /tmp/c/g.py")

    def test_the_same_inside_a_docker_run_is_allowed(self):
        self.allowed("docker run --rm -v %s:/w:ro python:3.13 bash -c 'mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/'" % self.lane)
        self.allowed("docker run --rm -v %s:/w:ro python:3.13 bash -c 'cd /opt && grep -r x /w'" % self.lane)

    def test_the_red_check_calls_are_allowed(self):
        self.allowed("WT=%s; OUT=%s/out.txt\n"
                     "timeout 1700 docker run --rm --name sg-res4-$$ -v \"$WT\":/w:ro python:3.13 \\\n"
                     "  bash -c 'export HOME=/tmp/h; mkdir -p $HOME; cp -r /w /tmp/w2; cd /tmp/w2 && python3 -m unittest x' > \"$OUT\" 2>&1\n"
                     "echo \"exit $?\" >> \"$OUT\"" % (self.lane, self.lane))
        self.allowed("WT=%s; timeout 900 docker run --rm -v \"$WT\":/w:ro python:3.13 bash -c 'mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/ && ls /tmp/c'" % self.lane)

    def test_a_report_line_whose_text_quotes_a_copy_command_is_allowed(self):
        self.allowed("python3 %s set %s/report.md --state BLOCKED --text \"the wall refused 'mkdir -p \\$HOME /tmp/c && cp -r /w/global /tmp/c/' twice\"" % (self.script, self.lane))

    def test_a_proved_allow_is_logged_as_a_shape_without_text_or_paths(self):
        self.allowed("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        lines = self.shape_lines()
        self.assertEqual(len(lines), 1, lines)
        when, decision, kind, shape = lines[0].split("\t")
        self.assertEqual((decision, kind), ("proved-allow", "root"))
        self.assertEqual(shape, "mkdir[p]:home,abs cp[r]:abs,abs")
        self.assertNotIn("/w/global", lines[0])
        self.assertNotIn(self.home, lines[0])

    def test_a_call_with_no_walk_is_not_logged(self):
        self.allowed("ls %s" % self.lane)
        self.assertEqual(self.shape_lines(), [])


class TrueBlocksStayRefused(Wall):
    def test_a_recursive_read_of_a_listed_folder_or_inside_or_above_it(self):
        home = self.home
        for call in ("cp -r %s/clients/clientA /tmp/x", "cp -r %s/clients/clientA/docs /tmp/x", "cp -r %s/clients /tmp/x", "cp -r %s /tmp/x",
                     "grep -r x %s/clients/clientA", "grep -r x %s/clients", "grep -r x %s", "find %s -name x", "tar -c %s/clients/clientA", "ls -R %s"):
            self.refused(call % home)
        self.refused("grep -r x $HOME")
        self.refused("grep -r x ~")
        self.refused("cp -r ~/clients/clientA /tmp/x")
        self.refused("cp -r $UNSET /tmp")
        self.refused("cd %s/clients/clientA && grep -r x ." % home)
        self.refused("grep -r x", cwd=os.path.join(home, "clients", "clientA"))
        self.refused("mkdir -p $HOME && cp -r $HOME/clients /tmp/x")
        self.refused("mkdir -p /tmp/c && cp -r $HOME /tmp/x")

    def test_a_read_of_a_listed_path_is_refused(self):
        self.refused("cat %s/clients/clientA/docs/secret.txt" % self.home)
        self.refused("mkdir -p $HOME /tmp/c && cp %s/clients/clientA/docs/secret.txt /tmp/c/" % self.home)
        self.refused("echo %s/clients/clientA; mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/" % self.home)

    def test_a_docker_mount_of_a_listed_folder_or_a_folder_above_it(self):
        for src in ("%s/clients/clientA" % self.home, "%s/clients/clientA/docs" % self.home, "%s/clients" % self.home, self.home, "$HOME", "~", "/"):
            self.refused("docker run --rm -v %s:/d python:3.13 bash -c 'cp -r /d /tmp/x'" % src)
            self.refused("docker run --rm --mount type=bind,source=%s,target=/d python:3.13 bash -c 'cp -r /d /tmp/x'" % src)

    def test_a_docker_run_that_reaches_the_host_is_refused(self):
        for opt in ("--privileged", "--volumes-from c", "--pid host", "--device /dev/sda", "-v /var/run/docker.sock:/var/run/docker.sock", "-v /var/run:/r"):
            self.refused("docker run --rm %s python:3.13 bash -c 'mkdir -p $HOME && cp -r /w /tmp/x'" % opt)

    def test_a_docker_exec_or_an_unknown_source_is_refused(self):
        self.refused("docker exec c bash -c 'mkdir -p $HOME && cp -r /w /tmp/x'")
        self.refused("docker run --rm -v $UNSET:/d python:3.13 bash -c 'mkdir -p $HOME && cp -r /d /tmp/x'")

    def test_a_listed_glob_that_can_reach_a_listed_folder_is_refused(self):
        self.refused("grep -r x %s/clients/cli*" % self.home)
        self.refused("grep -r x %s/*/clientA" % self.home)

    def test_the_other_wall_refusals_are_never_turned_into_allows(self):
        wall = w.wall_dir()
        self.refused("rm %s/no_ai_wall.py" % wall)
        self.refused("echo x > %s" % self.pfile)
        self.refused("mkdir -p $HOME && cp /tmp/x %s/no_ai_wall.py && cp -r /w /tmp/c" % wall)
        self.refused("cat %s" % self.pfile)

    def test_a_refusal_is_logged_as_a_shape_without_text_or_paths(self):
        self.refused("grep -r x %s/clients" % self.home)
        lines = self.shape_lines()
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(lines[0].split("\t")[1:3], ["refused", "root"])
        self.assertNotIn("clientA", lines[0])
        self.assertNotIn(self.home, lines[0])


class WithoutAProof(Wall):
    def test_no_resolver_beside_the_wall_leaves_the_refusal(self):
        with mock.patch.object(w, "_RESOLVER_PATH", os.path.join(self.tmp, "nowhere", "secret_resolve.py")):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")

    def test_a_link_in_place_of_the_resolver_is_not_loaded(self):
        link = os.path.join(self.tmp, "secret_resolve.py")
        os.symlink(os.path.realpath(RESOLVER), link)
        with mock.patch.object(w, "_RESOLVER_PATH", link):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")

    def test_a_resolver_that_crashes_leaves_the_refusal(self):
        broken = os.path.join(self.tmp, "broken", "secret_resolve.py")
        os.makedirs(os.path.dirname(broken))
        with open(broken, "w") as fh:
            fh.write("raise RuntimeError('x')\n")
        with mock.patch.object(w, "_RESOLVER_PATH", broken):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")

    def test_a_resolver_that_lacks_the_wall_judge_leaves_the_refusal(self):
        old = os.path.join(self.tmp, "old", "secret_resolve.py")
        os.makedirs(os.path.dirname(old))
        with open(old, "w") as fh:
            fh.write("def allow_proof(*a, **k):\n    return True, 'x'\n")
        with mock.patch.object(w, "_RESOLVER_PATH", old):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")

    def test_an_unreadable_list_refuses_everything_as_before(self):
        with open(self.pfile, "w") as fh:
            fh.write("not a path\n")
        r = w.evaluate({"tool_name": "Bash", "tool_input": {"command": "mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/"}, "cwd": self.lane}, w.load_paths())
        self.assertIsNotNone(r)

    def test_a_command_name_planted_ahead_of_the_system_one_leaves_the_refusal(self):
        plant = os.path.join(self.tmp, "plant")
        os.makedirs(plant)
        for name in ("mkdir", "cp"):
            path = os.path.join(plant, name)
            with open(path, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        with mock.patch.dict(os.environ, {"PATH": plant + ":/usr/bin:/bin"}):
            self.assertTrue(os.path.isfile("/bin/cp") or os.path.isfile("/usr/bin/cp"), "the system cp this test stands behind is missing")
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")


class ListUnderHome(Wall):
    """KNOWN OPEN, waiting on a decision (4 Dec 2026): on a real machine the list file stands under the home folder, so a recursive command beside the word $HOME also
    raises the wall's "the list is private config" refusal (deny_list_search), which the design says the proof never touches. The proof is given for these calls
    (WallJudge treats the list and the wall's files as hits), but the refusal that is not asked stands. If the hub decides the proof may lift it too, these two become
    allowed and the first one here is the 4 Dec call."""

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.home, ".config", "afa"))
        self.pfile = os.path.join(self.home, ".config", "afa", "no-ai-paths.txt")
        os.environ["NO_AI_PATHS_FILE"] = self.pfile
        self.paths(os.path.join(self.home, "clients/clientA"), os.path.join(self.home, "clients/clientB"))

    def test_the_call_is_still_refused_as_a_private_list_search(self):
        r = self.refused("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        self.assertEqual(r[1], "protected file")

    def test_a_recursive_read_of_the_folder_that_holds_the_list_is_refused(self):
        self.refused("grep -r x $HOME/.config && mkdir -p $HOME")

    def test_the_proof_itself_does_not_cover_the_list_file(self):
        proof = w.wall_judge_proof("mkdir -p /tmp/c && cp -r %s/.config /tmp/c/" % self.home, self.lane, w.load_paths())
        self.assertFalse(proof[0], proof)
        proof = w.wall_judge_proof("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/", self.lane, w.load_paths())
        self.assertTrue(proof[0], proof)


class ShapeLog(Wall):
    def test_the_shapes_command_prints_counts_only(self):
        self.allowed("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        self.allowed("mkdir -p $HOME /tmp/d && cp -r /w/global /tmp/d/")
        self.refused("grep -r x %s/clients" % self.home)
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(w.main(["shapes"]), 0)
        out = buf.getvalue()
        self.assertIn("2  proved-allow  root", out)
        self.assertIn("1  refused  root", out)
        self.assertNotIn(self.home, out)
        self.assertNotIn("clientA", out)

    def test_the_shape_of_a_command_names_flags_and_operand_classes_only(self):
        shape = w.command_shape("grep -rn secret-word-here $HOME/clients/x /tmp/y ./z https://x.test/p *.txt $V")
        self.assertEqual(shape, "grep[nr]:rel,home,abs,rel,url,glob,var")
        self.assertNotIn("secret", shape)

    def test_the_shape_never_logs_a_word_of_a_quoted_message_a_heredoc_or_a_path_used_as_a_name(self):
        for call in ('git commit -m "fix; clientA handover"', "git commit -m 'a | clientA && clientB'",
                     "cat > /tmp/x <<EOF\nclientA notes\nclientB more\nEOF", "/x/clientA/run.sh --go", "clientA --go", "echo hi; ./clientB-tool x",
                     "mkdir -p /tmp/x\nclientA-step one"):
            shape = w.command_shape(call)
            self.assertNotIn("clientA", shape, call)
            self.assertNotIn("clientB", shape, call)
            self.assertNotIn("run.sh", shape, call)
        self.assertEqual(w.command_shape('git commit -m "fix; clientA handover"'), "git[m]:rel,rel")

    # ---- a listed path named in text the proof does not read (blind review of the wall half) ----
    def test_a_listed_path_in_a_gh_body_or_a_commit_message_after_the_root_word_is_refused(self):
        listed = "%s/clients/clientA" % self.home
        for tail in ('gh pr comment 5 --body "see %s/docs"' % listed, "git commit -m 'see %s/docs'" % listed,
                     "gh issue comment 7 -b 'see %s'" % listed):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w /tmp/c; %s" % tail)
            self.refused("ls $HOME > /tmp/c/out; cp -r /w /tmp/c; %s" % tail)

    def test_a_listed_path_spelled_with_home_or_tilde_after_the_root_word_is_refused(self):
        """The wall reads $HOME and ~ as the home folder; the naming check must read the same text (automated review)."""
        for spelled in ("$HOME/clients/clientA/docs", "${HOME}/clients/clientA", "~/clients/clientA/docs"):
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w /tmp/c; gh pr comment 5 --body \"see %s\"" % spelled)
            self.refused("mkdir -p $HOME /tmp/c && cp -r /w /tmp/c; git commit -m 'see %s'" % spelled)

    def test_a_listed_path_in_a_container_program_after_the_root_word_is_refused(self):
        listed = "%s/clients/clientA" % self.home
        self.refused("mkdir -p $HOME /tmp/c && cp -r /w /tmp/c; docker run --rm -v /tmp/c:/w:ro python:3.13 bash -c 'ls %s'" % listed)

    def test_the_resolver_is_loaded_from_the_wall_own_folder_by_default(self):
        self.patch.stop()
        try:
            self.assertEqual(os.path.dirname(os.path.realpath(w._RESOLVER_PATH)), os.path.dirname(os.path.realpath(w.__file__)))
        finally:
            self.patch.start()

    def test_a_log_that_cannot_be_written_does_not_change_the_decision(self):
        with open(os.path.join(self.tmp, "afile"), "w") as fh:
            fh.write("x")
        os.environ["NO_AI_SHAPE_LOG"] = os.path.join(self.tmp, "afile", "dir", "log")  # a folder cannot be made under a file
        self.allowed("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        self.refused("grep -r x %s/clients" % self.home)


if __name__ == "__main__":
    unittest.main()

"""The resolver with the no-AI wall's judge (WallJudge) and the docker run reader (issue 491). Fake folders only; every name is made up.

The wall's own reading refuses a whole call when any command in it recurses and any word of the call is a folder above a listed one ("this search would walk
into a folder on the no-AI list"). WallJudge lets secret_resolve.allow_proof read the call like a shell and say whether any file the call really opens is on the
list. These tests are the module's side of it: PROVED means the module would turn that wall refusal into an allow; NOT PROVED means the wall's refusal stands."""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_no_ai_wall as base  # noqa: E402

w = base.w
spec = importlib.util.spec_from_file_location("secret_resolve_wall_side", os.path.join(HERE, "..", "..", "hooks", "secret_resolve.py"))
sr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sr)


class WallProof(base.Fixture):
    def setUp(self):
        super().setUp()
        self.listed = self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        self.work = self.p("work")
        self.script = os.path.join(self.work, "report_line.py")
        with open(self.script, "w") as fh:
            fh.write("print(1)\n")
        with open(os.path.join(self.work, "vars.env"), "w") as fh:
            fh.write("A=1\n")

    def proof(self, cmd, cwd=None):
        listed = self.listed
        judge = sr.WallJudge(listed, lambda t: w.text_names_listed_path(t, listed))
        return sr.allow_proof(cmd, cwd=cwd or self.work, home=self.home, judge=judge)

    def proved(self, cmd, cwd=None):
        ok, why = self.proof(cmd, cwd)
        self.assertTrue(ok, "not proved: %r -> %s" % (cmd, why))

    def not_proved(self, cmd, cwd=None):
        ok, why = self.proof(cmd, cwd)
        self.assertFalse(ok, "wrongly proved: %r -> %s" % (cmd, why))

    # ---- the false refusals of 4 Dec 2026 ----
    def test_a_folder_made_beside_a_recursive_copy_is_proved(self):
        self.proved("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/")
        self.proved("mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/ && sed -i s/a/b/ /tmp/c/g.py")

    def test_the_same_inside_a_docker_run_is_proved(self):
        self.proved("docker run --rm -v %s:/w:ro python:3.13 bash -c 'mkdir -p $HOME /tmp/c && cp -r /w/global /tmp/c/'" % self.work)
        self.proved("docker run --rm -v %s:/w:ro python:3.13 bash -c 'cd /tmp && grep -r x /w'" % self.work)

    def test_the_red_check_shape_with_a_variable_and_timeout_is_proved(self):
        self.proved("WT=%s; OUT=%s/out.txt\n"
                    "timeout 1700 docker run --rm --name sg-res4-$$ -v \"$WT\":/w:ro python:3.13 \\\n"
                    "  bash -c 'export HOME=/tmp/h; mkdir -p $HOME; cp -r /w /tmp/w2; cd /tmp/w2 && python3 -m unittest x' > \"$OUT\" 2>&1\n"
                    "echo \"exit $?\" >> \"$OUT\"" % (self.work, self.work))

    def test_a_report_line_whose_text_quotes_a_copy_command_is_proved(self):
        self.proved("python3 %s set %s/report.md --state BLOCKED --text \"the wall refused 'mkdir -p \\$HOME /tmp/c && cp -r /w/global /tmp/c/' twice\"" % (self.script, self.work))

    def test_the_container_program_may_name_a_listed_folder(self):
        """The container has its own file tree: a listed path inside its script is a container path."""
        self.proved("docker run --rm -v %s:/w:ro python:3.13 bash -c 'ls -R %s'" % (self.work, self.p("wall/clientA")))

    def test_an_env_file_and_a_named_volume_are_proved(self):
        self.proved("docker run --rm --env-file %s/vars.env -v cache:/c python:3.13 true" % self.work)
        self.proved("docker run --rm --mount type=volume,source=cache,target=/c python:3.13 true")

    # ---- what the wall must still refuse: the module gives no proof ----
    def test_a_mount_of_a_listed_folder_or_inside_or_above_it_is_not_proved(self):
        for src in (self.p("wall/clientA"), self.p("wall/clientA/docs"), self.p("wall"), self.tmp, "/"):
            self.not_proved("docker run --rm -v %s:/d python:3.13 true" % src)
            self.not_proved("docker run --rm -v %s:/d:ro python:3.13 cat /d/x" % src)
            self.not_proved("docker run --rm --mount type=bind,source=%s,target=/d python:3.13 true" % src)
            self.not_proved("docker run --rm --mount type=bind,src=%s,dst=/d python:3.13 true" % src)

    def test_a_relative_mount_that_reaches_a_listed_folder_is_not_proved(self):
        self.not_proved("docker run --rm -v ../wall:/d python:3.13 true")
        self.not_proved("docker run --rm -v ..:/d python:3.13 true")
        self.not_proved("docker run --rm -v .:/d python:3.13 true", cwd=self.p("wall"))

    def test_a_variable_source_the_module_cannot_read_is_not_proved(self):
        self.not_proved("docker run --rm -v $UNSET:/d python:3.13 true")
        self.not_proved("docker run --rm -v \"$(pwd)\":/d python:3.13 true")
        self.not_proved("docker run --rm -v %s/*:/d python:3.13 true" % self.p("wall"))
        self.not_proved("docker run --rm -v %s/{clientA,open}:/d python:3.13 true" % self.p("wall"))

    def test_options_that_open_the_host_or_that_the_module_does_not_read_are_not_proved(self):
        for opt in ("--privileged", "--volumes-from other", "--pid host", "--pid=host", "--device /dev/sda", "--cap-add SYS_ADMIN", "--security-opt seccomp=unconfined",
                    "--userns host", "--ipc host", "--someday-option 1"):
            self.not_proved("docker run --rm %s python:3.13 true" % opt)

    def test_the_docker_socket_and_the_folders_that_hold_it_are_not_proved(self):
        for src in ("/var/run/docker.sock", "/run/docker.sock", "/var/run", "/run", "/var"):
            self.not_proved("docker run --rm -v %s:/x python:3.13 true" % src)

    def test_a_volume_that_binds_a_host_path_is_not_proved(self):
        self.not_proved("docker run --rm --mount type=volume,source=v,target=/d,volume-opt=device=%s python:3.13 true" % self.p("wall/clientA"))
        self.not_proved("docker run --rm --mount type=weird,source=v,target=/d python:3.13 true")

    def test_a_mount_spelled_in_capitals_or_with_repeated_or_unknown_keys_is_not_proved(self):
        """Docker lowercases a --mount key, so Type=bind is a bind mount. A key the module does not know, or one given twice, is no proof.
        The sources never name a listed folder (the work folder's parent holds one), so only the mount reader can refuse them."""
        for up in ("..", "/"):
            for spec_ in ("Type=bind,Source=%s,target=/d" % up,
                          "TYPE=BIND,SRC=%s,DST=/d" % up,
                          " type=bind,source=%s,target=/d" % up,
                          "type=bind, source=%s,target=/d" % up,
                          "type=volume,type=bind,source=%s,target=/d" % up,
                          "type=bind,source=v,source=%s,target=/d" % up,
                          "type=volume,source=v,target=/d,Volume-Opt=device=%s" % up,
                          "type=bind,source=%s,target=/d,bogus=1" % up,
                          "source=%s,target=/d,type" % up):
                self.not_proved("docker run --rm --mount %s python:3.13 true" % spec_)
        self.not_proved("docker run --rm --mount type=volume,source=v,target=/d,bind-nonrecursive=true,bogus=1 python:3.13 true")
        # Docker reads one CSV record; a control character or a space inside the value could end it early, so none is read (automated review)
        for ch in ("\n", "\r", "\t", "\x0b", "\x00", " "):
            self.not_proved("docker run --rm --mount $'type=volume,source=v,target=/d%sbogus' python:3.13 true" % ch)
            if ch != "\n":  # a backslash before a newline is a line continuation, not part of the value
                self.not_proved("docker run --rm --mount type=volume,source=v,target=/d\\%s python:3.13 true" % ch)
        self.proved("docker run --rm --mount Type=Volume,Source=cache,Target=/c python:3.13 true")

    def test_other_docker_verbs_are_not_proved(self):
        for verb in ("exec c cat /x", "compose up", "cp c:/x /tmp", "build .", "run -f x img", "volume create v", "ps"):
            self.not_proved("docker %s" % verb)

    def test_a_substitution_in_the_container_words_is_still_read_on_the_host(self):
        self.not_proved("docker run --rm -v %s:/w python:3.13 bash -c \"$(cat %s/notes.md)\"" % (self.work, self.p("wall/clientB")))
        self.not_proved("docker run --rm python:3.13 echo $(cp -r %s /tmp/x)" % self.p("wall/clientA"))

    def test_a_here_document_fed_to_docker_is_not_proved(self):
        self.not_proved("docker run --rm -i python:3.13 python3 - <<'EOF'\nprint(1)\nEOF")

    # ---- the plain commands the module read before stay judged by the wall's list ----
    def test_a_read_of_a_listed_path_or_folder_above_it_is_not_proved(self):
        self.not_proved("cp -r %s /tmp/x" % self.p("wall/clientA"))
        self.not_proved("cp -r %s/sub /tmp/x" % self.p("wall/clientA"))
        self.not_proved("cat %s" % self.p("wall/clientA/docs/secret.txt"))
        self.not_proved("grep -r x %s" % self.p("wall/clientA"))
        self.not_proved("grep -r x %s" % self.p("wall"))
        self.not_proved("grep -r x %s" % self.tmp)
        self.not_proved("cp -r $UNSET /tmp")
        self.not_proved("cd %s && grep -r x ." % self.p("wall/clientA"))
        self.not_proved("grep -r x", cwd=self.p("wall/clientA"))

    def test_a_glob_that_can_reach_a_listed_folder_is_not_proved(self):
        self.not_proved("grep -r x %s/wall/cli*" % self.tmp)
        self.not_proved("grep -r x %s/wall/client?" % self.tmp)
        self.not_proved("grep -r x %s/*/clientA" % self.tmp)
        self.not_proved("grep -r x %s/wall/[c]lientA" % self.tmp)
        self.not_proved("grep -r x %s/wall/../wall/clientA" % self.tmp)

    def test_a_glob_that_cannot_reach_a_listed_folder_is_proved(self):
        self.proved("grep -r x %s/wall/op*" % self.tmp)
        self.proved("cp -r %s/work/a.t* /tmp/x" % self.tmp)

    def test_an_unreadable_list_proves_nothing(self):
        with open(self.pfile, "w") as fh:
            fh.write("not a path\n")
        bad = w.load_paths()
        self.assertEqual(bad.status, "bad")
        judge = sr.WallJudge(bad, lambda t: w.text_names_listed_path(t, bad))
        ok, _ = sr.allow_proof("cp -r /w/global /tmp/c/", cwd=self.work, home=self.home, judge=judge)
        self.assertFalse(ok)

    def test_a_listed_path_named_on_the_host_side_is_not_proved(self):
        self.not_proved("echo %s; mkdir -p /tmp/c" % self.p("wall/clientA"))
        self.not_proved("mkdir -p /tmp/c # %s" % self.p("wall/clientB"))

    def test_the_default_judge_does_not_read_docker(self):
        ok, why = sr.allow_proof("docker run --rm -v %s:/w python:3.13 true" % self.work, cwd=self.work, home=self.home)
        self.assertFalse(ok)
        self.assertIn("docker", why)


if __name__ == "__main__":
    unittest.main()

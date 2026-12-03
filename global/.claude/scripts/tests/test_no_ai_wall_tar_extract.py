"""3 Dec 2026 (lanewatch-flake lane, refusal 4): `git archive HEAD global .github | tar -x -C $S/orig` was refused as a search of the no-AI list. Fake folders only.
An extract reads the one archive it is handed (stdin or -f) and writes under -C; it never reads a folder's content, so it is not a search of any root. tar stays a
recursive reader for every other mode (create, list, append, update, diff, delete, or a mix with an extract), and the write checks on a guarded folder are unchanged."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w


class TarExtractIsNotASearch(base.Fixture):
    """The session starts in self.tmp, a folder above the listed folders and above the list file, as in the other wall tests."""
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)

    # ---- the false alarm: allowed ----

    def test_the_lanes_command_shape_is_allowed(self):
        cmd = "cd %s && S=%s; rm -rf $S/orig; mkdir -p $S/orig; git archive HEAD global .github | tar -x -C $S/orig; cd $S/orig/global; ls" % (self.p("work"), self.p("scratch"))
        self.allowed(cmd, self.tmp)

    def test_an_extract_in_any_spelling_is_allowed(self):
        for cmd in ("git archive HEAD t | tar -x -C %s", "tar -xzf a.tgz -C %s", "tar xzf a.tgz -C %s", "tar -xf a.tar -C %s", "tar --extract --file=a.tar -C %s",
                    "tar --get -f a.tar --directory %s", "tar -x -v -f a.tar -C %s", "tar -xvzf a.tgz --strip-components=1 -C %s", "tar -C %s -xf a.tar"):
            self.allowed(cmd % self.p("scratch/out"), self.tmp)

    # ---- still a search: refused ----

    def test_every_other_tar_mode_is_still_a_search(self):
        for cmd in ("tar -cf o.tar .", "tar cf o.tar .", "tar -czf o.tar .", "tar -tf a.tar", "tar tf a.tar", "tar -rf a.tar .", "tar -uf a.tar .", "tar --create --file=o.tar .",
                    "tar --list -f a.tar", "tar --diff -f a.tar .", "tar -df a.tar", "tar --delete -f a.tar x", "tar -Af a.tar b.tar"):
            self.refused(cmd, self.tmp)

    def test_an_extract_mixed_with_another_mode_is_still_a_search(self):
        for cmd in ("tar -xcf o.tar .", "tar -x -c -f o.tar .", "tar xtf a.tar", "tar --extract --create -f o.tar .", "tar -xrf a.tar ."):
            self.refused(cmd, self.tmp)

    def test_a_tar_with_no_mode_or_an_unreadable_option_is_still_a_search(self):
        for cmd in ("tar", "tar --help", "tar -f a.tar .", "tar -x-f a.tar", "tar --no-such-opt1 -x -f a.tar", "tar -x%f a.tar"):
            self.refused(cmd, self.tmp)

    def test_an_extract_into_a_listed_or_guarded_folder_is_still_refused(self):
        listdir = os.path.dirname(self.pfile)  # the folder that holds the list file
        for target in (self.p("wall/clientA"), self.p("wall/clientA/sub"), listdir, self.pfile, os.path.dirname(listdir)):  # (an extract into the wall's own folder is allowed on main too: noted in the PR, not changed here)
            self.refused("tar -x -C %s -f a.tar" % target, self.tmp)
            self.refused("git archive HEAD t | tar -x -C %s" % target, self.tmp)
            self.refused("tar --extract --directory=%s" % target, self.tmp)
        self.refused("tar -xf %s -C %s" % (self.pfile, self.p("scratch")), self.tmp)

    def test_the_new_value_check_is_what_refuses_an_extract_into_the_list_folder(self):
        """The list folder and the folder above it hold no listed entry, so the only check that can refuse them is the one on the extract's own -C and -f values."""
        listdir = os.path.dirname(self.pfile)
        for cmd in ("tar -x -C %s -f a.tar" % listdir, "git archive HEAD t | tar -x -C %s" % listdir, "tar --extract --directory=%s" % listdir, "tar -xf a.tar -C %s" % os.path.dirname(listdir),
                    "tar xzf a.tgz -C %s" % listdir):
            r = self.run_bash(cmd, self.tmp)
            self.assertIsNotNone(r, "wrongly allowed: %s" % cmd)
            self.assertIn("no-AI list", r[-1], cmd)  # the wall's own words for a path on or above the list, not the generic tar-is-a-search message

    def test_an_extract_option_that_runs_a_program_keeps_tar_a_search(self):
        """Blind review of the fix: an option that hands tar a program to run is not read as an extract, in any spelling, before or after an operand."""
        d = os.path.dirname(self.pfile)
        for cmd in ("tar -xf a.tar --to-command='rg . %s'" % d, "tar -xf a.tar --use-compress-program='rg . %s'" % d, "tar -xf a.tar --checkpoint=1 --checkpoint-action=exec='grep . -r %s'" % d,
                    "tar -xf a.tar --checkpoint-action 'exec=rg . %s'" % d, "tar -xf a.tar --info-script='rg . %s'" % d, "tar -xf a.tar --new-volume-script=x .", "tar -xf a.tar --rsh-command=x .",
                    "tar -x member --to-command='rg . %s'" % d, "tar -x member -I 'rg . %s'" % d, "tar -xI 'rg . %s' -f a.tar" % d, "tar -x -F x -f a.tar .", "tar -xf a.tar --some-new-option .",
                    "tar -xf a.tar --to-command=rg ."):
            self.refused(cmd, self.tmp)

    def test_program_running_letters_and_abbreviated_long_options_keep_tar_a_search(self):
        """Security review of the fix (3 Dec 2026): the old-style first word (tar xIf PROG a.tar) and any word after the operand (an abbreviated long option such as
        --to-com or --use-compress, or a short bundle with an I or F in it) are read like the dash branch and the known-safe lists, not by a name regex alone."""
        d = os.path.dirname(self.pfile)
        for cmd in ("tar xIf 'rg . %s' a.tar" % d, "tar xFf 'rg . %s' a.tar" % d, "tar xfI a.tar 'rg . %s'" % d,
                    "tar -x member --to-com='rg . %s'" % d, "tar -x member --use-compress='rg . %s'" % d, "tar -x member --checkpoint-act=exec='rg . %s'" % d,
                    "tar -x member --info-s='rg . %s'" % d, "tar -x member -xI'rg . %s'" % d, "tar -x member -F'rg . %s'" % d, "tar -x member -xvF/bin/sh .",
                    # blind review of 3ef6c53: TAR_OPTIONS is read by GNU tar in front of its own options; a -C or -f after the operand names a folder or file the value check never sees
                    "TAR_OPTIONS='--to-command=rg . %s' tar -xf a.tar ." % d, "export TAR_OPTIONS='--to-command=rg . %s'; tar -xf a.tar ." % d,
                    # automated review of 785b66a: the name split by quotes or a backslash, or built at run time, is still TAR_OPTIONS
                    "TAR_O''PTIONS='--to-command=rg . %s' tar -xf a.tar ." % d, "export \"TAR_OPT\"IONS='--to-command=rg . %s'; tar -xf a.tar ." % d,
                    "a=TAR_; b=OPTIONS; export $a$b='--to-command=rg . %s'; tar -xf a.tar ." % d, "eval \"$S\"; tar -xf a.tar .", "export TAR''_OPTIONS='--to-command=rg . %s'; tar -xf a.tar ." % d, "env TAR\\_OPTIONS='--to-command=rg . %s' tar -xf a.tar ." % d,"TAR_\\OPTIONS='--to-command=rg . %s' tar -xf a.tar ." % d,
                    # third blind review of 7b4299e: a name built by a backtick or $( ), or set by a sourced file
                    "export `printf TAR_`OPTIONS='--to-command=rg . %s'; tar -xf a.tar ." % d, "export $(printf TAR_)OPTIONS='--to-command=rg . %s'; tar -xf a.tar ." % d,
                    ". ./o.sh; tar -xf a.tar .", "source ./o.sh; tar -xf a.tar .",
                    "tar -xf a.tar keep -C %s %s" % (d, os.path.basename(self.pfile)), "tar -x keep --directory=%s ." % d, "tar -x keep -Cdir .", "tar -x keep -f a.tar ."):
            self.refused(cmd, self.tmp)  # (a search needs a root to read: the "." or the folder named is it; the helper's False is what makes tar one)
        # an operand followed by words on the known-safe lists (none of them takes a path) is still an extract
        for cmd in ("tar -x -C %s member --verbose --strip-components=1", "tar -x -C %s member --gzip -v"):
            self.allowed(cmd % self.p("scratch/out"), self.tmp)

    def test_a_tar_options_name_hidden_by_quotes_or_built_at_run_time_keeps_tar_a_search(self):
        """Automated and second blind review of 785b66a: evaluate refuses these whole commands for other reasons too (an assignment before a tar), so what decides
        tar_exempt is asked of its helper directly. Every spelling of the name, or a name built at run time, is True; a plain extract is False and still allowed."""
        out = self.p("scratch/out")
        for name in ("TAR_OPTIONS", "TAR_O''PTIONS", "TAR''_OPTIONS", "TAR\\_OPTIONS", "\"TAR_OPT\"IONS", "${TAR_OPTIONS}"):
            for cmd in ("%s=-v tar -xf a.tar -C %s" % (name, out), "export %s=-v; tar -xf a.tar -C %s" % (name, out), "env %s=-v tar -xf a.tar -C %s" % (name, out)):
                self.assertTrue(w._tar_options_possible(cmd), cmd)
        for cmd in ("a=TAR_; b=OPTIONS; export $a$b=-v; tar -xf a.tar -C %s" % out, "eval \"$S\"; tar -xf a.tar -C %s" % out, "printf -v n TAR_OPTIONS; tar -xf a.tar -C %s" % out,
                    # third blind review of 7b4299e: the name built by a backtick or $( ), or set by a sourced file, is not in this call's text
                    "export `printf TAR_`OPTIONS=-v; tar -xf a.tar -C %s" % out, "export $(printf TAR_)OPTIONS=-v; tar -xf a.tar -C %s" % out,
                    ". ./o.sh; tar -xf a.tar -C %s" % out, "source ./o.sh; tar -xf a.tar -C %s" % out, "true && . ./o.sh && tar -xf a.tar -C %s" % out):
            self.assertTrue(w._tar_options_possible(cmd), cmd)
        # fourth blind review of aed9da0 and the automated security review: a sourced file after a brace, a keyword or a prefix word; a shell startup file; a
        # NAME=value that arrives whole out of an expansion, a read or a nameref. Each is fail closed.
        for cmd in ("{ . ./o.sh; }; tar -xf a.tar -C %s" % out, "if . ./o.sh; then tar -xf a.tar -C %s; fi" % out, "command . ./o.sh; tar -xf a.tar -C %s" % out,
                    "! . ./o.sh; tar -xf a.tar -C %s" % out, "X=1 . ./o.sh; tar -xf a.tar -C %s" % out, "builtin . ./o.sh; tar -xf a.tar -C %s" % out,
                    "BASH_ENV=./o.sh bash -c 'tar -xf a.tar -C %s'" % out, "bash --rcfile f -ic 'tar -xf a.tar -C %s'" % out, "bash --init-file f -ic 'tar -xf a.tar -C %s'" % out,
                    "read -r v < o.txt; env \"$v\" tar -xf a.tar -C %s" % out, "read -r v < o.txt; export \"$v\"; tar -xf a.tar -C %s" % out,
                    "a=TAR_OPTI; b='ONS=--to-command=sh -c x'; env \"$a$b\" tar -xf a.tar -C %s" % out, "declare -n r=$n; r=--to-command=x; export \"$n\"; tar -xf a.tar -C %s" % out,
                    "mapfile -t v < o.txt; env \"${v[0]}\" tar -xf a.tar -C %s" % out):
            self.assertTrue(w._tar_options_possible(cmd), cmd)
        # fifth blind review of 4cd7e6a: a name built by printf and carried by xargs and env, and a shell startup file reached through HOME, ENV or ZDOTDIR
        for cmd in ("printf 'TAR_OPTION\\x53=--to-command=sh -c x\\n' | xargs -I X env X tar -xf a.tar -C %s" % out,
                    "echo TAR_OPTIONx | sed s/x/S=--to-command=sh/ | xargs env tar -xf a.tar -C %s" % out,
                    "HOME=. bash -ic 'tar -xf a.tar -C %s'" % out, "ENV=./o.sh sh -ic 'tar -xf a.tar -C %s'" % out, "ZDOTDIR=. zsh -ic 'tar -xf a.tar -C %s'" % out,
                    "bash -l -c 'tar -xf a.tar -C %s'" % out, "env -S 'A=1' tar -xf a.tar -C %s" % out, "nohup tar -xf a.tar -C %s" % out,
                    "tar -xf a.tar -C $HOME/out", "tar -xf a.tar -C \"$OUT\"", "tar -xf a.tar -C ~/out", "tar -xf a.tar -C out/*"):
            self.assertTrue(w._tar_options_possible(cmd), cmd)
        # a plain text of known-safe programs is still a plain extract, even a file named like a keyword
        for cmd in ("tar -xzf data.tar.gz -C %s" % out, "tar -xf readme.tar -C %s" % out, "tar -xf read.tar -C %s" % out, "mkdir -p %s && tar -xf a.tar -C %s 2>&1 | tail -3" % (out, out),
                    "cd %s && tar -xf a.tar --strip-components=1" % out, "tar -xf source.tar -C %s; ls %s" % (out, out)):
            self.assertFalse(w._tar_options_possible(cmd), cmd)
        # a long word of dollar signs is read in linear time
        import time
        t0 = time.time()
        w._tar_options_possible("tar -x " + "$" * 50000)
        self.assertLess(time.time() - t0, 3.0)
        for cmd in ("tar -xf a.tar -C %s" % out, "git archive HEAD t | tar -x -C %s" % out, "tar --directory=%s -xf a.tar" % out, "tar -xf a.tar --strip-components=1 -C %s" % out):
            self.assertFalse(w._tar_options_possible(cmd), cmd)
            self.allowed(cmd, self.tmp)  # the plain extracts are still allowed through evaluate

    def test_other_recursive_readers_beside_an_extract_are_still_refused(self):
        for cmd in ("tar -xf a.tar -C %s; grep -r x ." % self.p("scratch"), "tar -xf a.tar && rg x", "tar -xf a.tar; tar -cf o.tar .", "tar -xf a.tar; cp -r . %s" % self.p("scratch"),
                    "git archive HEAD t | tar -x -C %s | grep -r x ." % self.p("scratch")):
            self.refused(cmd, self.tmp)

    def test_other_receivers_of_the_same_words_are_still_refused(self):
        for cmd in ("bash -c 'tar -cf o.tar .'", "sh -c 'grep -r x .'", "grep -r x .", "rg x", "zip -r o.zip .", "rsync -a . %s" % self.p("scratch")):
            self.refused(cmd, self.tmp)

    def test_the_helper_reads_the_option_words(self):
        f = w._tar_only_extracts
        for words in (["-x"], ["-xf", "a.tar"], ["xzf", "a.tgz"], ["--extract"], ["-x", "-C", "d"], ["-C", "d", "-xf", "a"], ["--get", "--file=a"], ["x", "t"]):
            self.assertTrue(f(words), words)
        for words, vals in ((["-x", "-C", "d", "-f", "a"], ["d", "a"]), (["xzf", "a.tgz", "t"], ["a.tgz"]), (["-xCdir"], ["dir"]), (["--extract", "--directory=d", "--strip-components=1"], ["d"]),
                            (["-xvzf", "a", "--strip-components", "1", "-C", "o"], ["a", "o"])):
            got = []
            self.assertTrue(f(words, got), words)
            self.assertEqual(got, vals, words)
        for words in ([], ["-c"], ["-xc"], ["-t"], ["xt"],["--create"], ["-f", "a.tar", "."], ["-x%"], ["--bad_opt", "-x"], ["xIf", "p", "a"], ["xFf", "p", "a"],
                      ["-x", "m", "--to-com=p"], ["-x", "m", "--newname"], ["-x", "m", "-xIp"], ["-x", "m", "-F/bin/sh"],
                      ["-x", "m", "-C", "d"], ["-x", "m", "-Cd"], ["-x", "m", "-f", "a"], ["-x", "m", "--directory=d"], ["-x", "m", "--file", "a"], ["-x", "m", "-xvf", "a"]):
            self.assertFalse(f(words), words)


if __name__ == "__main__":
    unittest.main()

"""Item 7 (hub, 2 Dec 2026; refused-wall-fix426-review399.txt): `cp <worktree>/global/.claude/no-ai-wall/no_ai_wall.py $S/f426.py; docker run .. sh -c 'cd /w && ..'` was refused as a
change to the live wall folder, although the copy's source is a repo file and its target is a scratch folder. Fake folders only.

The check "a file's own name is written while the shell may be in that file's folder" (issue 187: `cd ~/.config/afa && cat no-ai-paths.txt`) matched the name `no_ai_wall.py` inside
the absolute path of a DIFFERENT folder. A `cd` the reader cannot place (here the one inside the quoted `sh -c` script) makes the wall's folder a possible working folder from the
start of the command, so the copy's source word counted as the wall file. A path written in full names its folder itself, and the word check judges it exactly (normalised and with
symlinks resolved), so only a name written with no folder part is read that way now."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

S = "/tmp/claude-1000/sp/scratchpad"
WT = "/home/u/repos/.worktrees/x426"
CP = "cp %s/global/.claude/no-ai-wall/no_ai_wall.py %s/f426.py" % (WT, S)
CD_SCRIPT = "docker run --rm python:3.13 sh -c 'cd /w && ls'"


class CopyOfARepoFileWithTheWallsName(base.Fixture):
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        self.lane = self.p("home/.claude/state/lanes/2026-01-01-demo")
        os.makedirs(self.lane)
        self.listdir = os.path.dirname(w.paths_file())
        self.listname = os.path.basename(w.paths_file())

    # ---- the false alarm: allowed ----

    def test_the_copy_of_a_repo_file_with_the_walls_name_before_a_quoted_cd_is_allowed(self):
        for cwd in (self.tmp, self.lane):
            self.allowed("%s; %s" % (CP, CD_SCRIPT), cwd)
            self.allowed("S=%s; W=%s; cp $W/global/.claude/no-ai-wall/no_ai_wall.py $S/f426.py; %s" % (S, WT, CD_SCRIPT), cwd)
            self.allowed("%s; timeout 900 docker run --rm -v %s:/w:ro python:3.13 sh -c 'cd /w && python3 -m unittest' > %s/u.out 2>&1" % (CP, WT, S), cwd)
            self.allowed("%s; for c in a b; do docker run --rm python:3.13 sh -c 'cd /w; echo $c'; done" % CP, cwd)
            self.allowed("%s; bash -c 'cd /w && ls'" % CP, cwd)

    def test_the_copy_of_a_repo_file_that_holds_the_lists_name_is_allowed_the_same_way(self):
        src = "%s/global/x/%s" % (WT, self.listname)
        self.allowed("cp %s %s/copy.txt; %s" % (src, S, CD_SCRIPT))

    # ---- the true refusals stay ----

    def test_the_name_with_no_folder_part_after_a_cd_that_places_the_shell_in_the_lists_folder_stays_refused(self):
        self.refused("cd %s && cat %s" % (self.listdir, self.listname))
        self.refused("sh -c 'cd %s; cat %s'" % (self.listdir, self.listname))
        self.refused("%s; sh -c 'cd %s; cat %s'" % (CP, self.listdir, self.listname))
        self.refused("%s; sh -c 'cd /w && cat %s'" % (CP, self.listname))
        self.refused("cd /w; cd %s; cp %s %s/x.txt" % (self.listdir, self.listname, S))

    def test_a_path_with_an_expansion_or_a_wildcard_or_a_relative_start_is_still_read_as_a_name(self):
        for text in ("sh -c 'cd /w; cat $X/%s'" % self.listname,
                     "sh -c 'cd /w; cat /a/*/%s'" % self.listname,
                     "sh -c 'cd /w; cat ./%s'" % self.listname,
                     "sh -c 'cd /w; cat ../%s'" % self.listname,
                     "sh -c 'cd /w; cat ~/x/../%s'" % self.listname,
                     "sh -c 'cd /w; cat \"/my dir/%s\"'" % self.listname):
            self.refused(text, self.tmp)

    def test_a_full_path_to_the_list_or_a_write_into_the_wall_folder_stays_refused(self):
        self.refused("%s; cat %s; %s" % (CP, w.paths_file(), CD_SCRIPT))
        self.refused("cp %s %s/x.txt; %s" % (w.paths_file(), S, CD_SCRIPT))
        self.refused("%s; cp %s/f426.py %s/no_ai_wall.py; %s" % (CP, S, w.wall_dir(), CD_SCRIPT))
        self.refused("%s; echo x > %s/no_ai_wall.py; %s" % (CP, w.wall_dir(), CD_SCRIPT))


if __name__ == "__main__":
    unittest.main()

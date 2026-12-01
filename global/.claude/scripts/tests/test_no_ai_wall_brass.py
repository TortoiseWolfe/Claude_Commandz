"""A quoted multi-line python body ending in `:` and a newline was refused as a search of the home folder (board 1 Dec, the brass-sound lane). Fake folders only.
The wall cuts every word of a command on `=`, `:` and `,` to see the path-shaped pieces. A double-quoted python body like "\\n    t=open(p,errors='x').read()\\nfor x in h:\\n"
ends in a piece that is only a newline. That piece expanded to the folder a `cd` may have gone to (the home folder, since the cd operand is not known with
certainty), and a later `du -sh pitch scale` made the home folder the root of a search, which holds a listed folder. A piece with nothing in it is not a path: it
is dropped. A real search of the home folder, or of a listed folder, is refused as before."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

# The python text, as the lane ran it: a line with a quoted option and a keyword, then a loop header that ends the quoted text on `:` and a newline.
BODY = "    t=open(page,errors='replace').read()\nfor x in h:\n"
TAIL = "; du -sh pitch scale; sha256sum pitch/* scale/* > SHA256SUMS"


class BlankPiece(base.Fixture):
    """The listed folder is inside the fake home folder, so a search rooted on the home folder reaches it, as it does on the real machine."""
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.listed = os.path.join(self.home, "backups", "clientA")
        os.makedirs(self.listed, exist_ok=True)
        self.paths(self.listed)
        self.work = self.p("work/proj")
        os.makedirs(os.path.join(self.work, "out", "pitch"), exist_ok=True)
        os.makedirs(os.path.join(self.work, "out", "scale"), exist_ok=True)
        os.makedirs(w.wall_dir(), exist_ok=True)

    def command(self, body=BODY, tail=TAIL):
        return 'cd %s && mkdir -p out/pitch out/scale && cd out && python3 -I -c "\n%s"%s' % (self.work, body, tail)

    # ---- the false alarm: allowed ----

    def test_the_command_word_for_word_shape_is_allowed(self):
        self.allowed(self.command(), self.work)

    def test_a_quoted_text_that_ends_on_a_colon_and_a_newline_is_allowed(self):
        for body in (BODY, "for x in h:\n", "a = [1, 2]\nfor y in a:\n", "if a:\n    pass\nelse:\n"):
            self.allowed(self.command(body), self.work)

    def test_the_whole_lane_command_shape_is_allowed(self):
        """The command as the lane ran it: python text with `.read()` and `x.replace('../','')`, subshells that cd, then du and sha256sum with a redirect.
        `()` inside the quoted text is not a function definition, so the cd operands stay readable and a `../` word does not start from the home folder."""
        body = ("import re\nfor page,pre,out in [('../pages/a.html','https://h/','pitch')]:\n    t=open(page,errors='replace').read()\n"
                "    f=open(out+'.urls','w')\n    for x in h:\n        x=x.replace('../','')\n        f.write(pre+x.replace(' ','%20')+'\\n')\n")
        tail = "; wc -l pitch.urls; (cd pitch && xargs -n1 -P4 curl -s -O < ../pitch.urls); (cd scale && xargs -n1 curl -s -O < ../scale.urls); ls pitch | wc -l" + TAIL
        self.allowed(self.command(body, tail), self.work)
        self.allowed(self.command("t=open(p).read()\nx=x.replace('../','')\n", "; du -sh pitch scale"), self.work)

    def test_a_function_definition_outside_quotes_still_makes_cd_unreadable(self):
        """A `name()` outside quotes defines a function that may cd anywhere: the text is read as before, so a `../` word may name the home folder."""
        for tail in ("; f() { cd ..; }; f; du -sh ../", "; f ( ) { cd; }; f; du -sh ../"):
            self.refused(self.command("print(1)\n", tail), self.work)
        self.refused('cd %s && cd out && echo "f() { cd; }" > /dev/null; eval "f() { cd; }"; f; du -sh ../' % self.work, self.work)

    def test_the_blank_pieces_do_not_hide_a_listed_path_in_the_same_text(self):
        self.refused(self.command(BODY + "print(open('%s').read())\n" % os.path.join(self.listed, "secret.txt")), self.work)

    # ---- the real refusals stay ----

    def test_a_search_of_the_home_folder_is_still_refused(self):
        for tail in ("; du -sh ~", "; du -sh $HOME", "; du -sh %s" % self.home, "; cd ~ && du -sh ."):
            self.refused(self.command(tail=tail), self.work)
        self.refused("cd %s && du -sh ." % self.home, self.work)

    def test_a_search_of_the_listed_folder_is_still_refused(self):
        self.refused(self.command(tail="; du -sh %s" % self.listed), self.work)
        self.refused(self.command(tail="; grep -r x %s" % self.listed), self.work)

    def test_a_search_with_no_root_from_the_home_folder_is_still_refused(self):
        self.refused("du -sh", self.home)
        self.refused(self.command(tail="; cd; du -sh"), self.work)


if __name__ == "__main__":
    unittest.main()

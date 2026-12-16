"""Tests for secret_resolve.py, the allow-proof in front of secret-guard rule G (resolve, then decide).

The module can only turn a rule G refusal into an allow, and only when every simple command is one it knows and every file word resolves to a real
path outside the mail token's folder. These tests build their own fake home (made-up names, no real folder is read) and check three things:
  - PROVED: calls that were refused though they open nothing (the false refusals of 4 Dec 2026 and their shapes) get a proof;
  - NOT PROVED: every shape that does open the folder, or that the module cannot read, gets no proof, so the old rules decide;
  - WIRING: secret-guard.py asks the module only for a rule G refusal that is not the send-address one, and falls through when the module is missing.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
HOOKS = os.path.join(HERE, "..", "..", "hooks")
sys.path.insert(0, HERE)
from tmpdirs import fresh_dir  # noqa: E402
# The scrubber writes its cache file at the cache path. Under the temp folder itself it was left behind whenever this module's setdefault came
# first (a slice of the suite without the modules that set the variable earlier, issue 332), so the four paths sit in one folder removed at exit.
_NONE = fresh_dir(prefix="sr-none-")
os.environ.setdefault("KNOWN_SECRETS_REPOS", os.path.join(_NONE, "repos"))
os.environ.setdefault("KNOWN_SECRETS_DIR", os.path.join(_NONE, "secrets"))
os.environ.setdefault("KNOWN_SECRETS_IGNORE", os.path.join(_NONE, "ignore.txt"))
os.environ.setdefault("KNOWN_SECRETS_CACHE", os.path.join(_NONE, "cache.json"))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HOOKS, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sr = _load("secret_resolve", "secret_resolve.py")
sg = _load("secret_guard_for_resolve", "secret-guard.py")

SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"


class FakeHome(unittest.TestCase):
    """A made-up home: the token folder, a repo with files, a lane folder, a script, and a symlink that points into the folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sr-")
        self.home = os.path.realpath(self.tmp)
        self.folder = os.path.join(self.home, ".config", "afa", "gmail")
        os.makedirs(self.folder)
        for n in ("token.json", "client.json"):
            with open(os.path.join(self.folder, n), "w") as f:
                f.write("{}")
        self.repo = os.path.join(self.home, "repo")
        os.makedirs(self.repo)
        for n in ("notes.md", "f.py", "s.py", "report.md", "status.md", "msg.txt"):
            with open(os.path.join(self.repo, n), "w") as f:
                f.write("x\n")
        self.state = os.path.join(self.home, ".claude", "state")
        os.makedirs(self.state)
        with open(os.path.join(self.state, "deck-cards-cache.json"), "w") as f:
            f.write("{}\n")
        copied_token = os.path.join(self.repo, "afa", "gmail", "token.json")
        os.makedirs(os.path.dirname(copied_token))
        with open(copied_token, "w") as f:
            f.write("{}\n")
        scripts = os.path.join(self.home, ".claude", "scripts")
        os.makedirs(scripts)
        with open(os.path.join(scripts, "report_line.py"), "w") as f:
            f.write("print(1)\n")
        os.symlink(self.folder, os.path.join(self.repo, "lnk"))
        os.symlink(os.path.join(self.folder, "token.json"), os.path.join(self.repo, "tok"))  # a link to the file itself, a name of letters only
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "PATH": SYSTEM_PATH})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def proved(self, cmd, cwd=None):
        ok, why = sr.allow_proof(cmd, cwd=cwd or self.repo)
        self.assertTrue(ok, "should be proved (%s): %s" % (why, cmd))

    def not_proved(self, cmd, cwd=None):
        ok, why = sr.allow_proof(cmd, cwd=cwd or self.repo)
        self.assertFalse(ok, "should NOT be proved: " + cmd)


class Proved(FakeHome):
    def test_refusal_6_status_text_naming_the_folder(self):
        self.proved('python3 ~/.claude/scripts/report_line.py set report.md --state READY --text "ready; the tower must hold ~/.config/afa lists" '
                    '>/dev/null && head -c 300 report.md; echo; printf \'%s\\n\' "pr481 merged; ~/.config/afa lists" >> status.md')

    def test_text_that_names_only_the_parent_folder_is_data(self):
        self.proved('echo "the lists live in ~/.config/afa"')
        self.proved("printf '%s\\n' \"see ~/.config/afa lists\" >> status.md")
        self.proved('echo "$HOME/.config/afa is private"')

    def test_commit_message_naming_the_folder(self):
        self.proved('git commit -m "fix: ~/.config/afa/gmail is named in this text"')
        self.proved('git commit -am "afa/gmail in a message"')
        self.proved("git commit -F msg.txt")
        self.proved("git commit -F - <<'EOF'\nsubject\n\nbody names ~/.config/afa/gmail\nEOF")
        self.proved('git commit -F - <<\'EOF\'\nit\'s a note with an apostrophe and afa/gmail\nEOF')

    def test_gh_body_naming_the_folder(self):
        self.proved("gh pr create -R Owner/Repo --title t --body \"$(cat <<'EOF'\nnames ~/.config/afa/gmail and (parens) and it's\nEOF\n)\"")
        self.proved('gh issue comment 5 -R Owner/Repo --body "afa/gmail is named here"')

    def test_grep_pattern_that_names_something_else_is_data(self):
        self.proved('grep -n "def evaluate" notes.md')
        self.proved("grep -rn 'class X' .")
        self.proved('grep -n -e "def f" notes.md f.py')

    def test_refusal_D_sed_arithmetic_and_awk(self):
        self.proved("sed -n 25,60p f.py | cut -c1-120; "
                    "sed -n \"$(( $(grep -n 'class X' f.py | cut -d: -f1)+30 )),+6p\" f.py | cut -c1-150; "
                    "grep -n \"^class \" f.py | awk -F: '$1>7393' | head -2")

    def test_assignment_before_cd_and_literal_paths(self):
        self.proved("S=%s; cd $S && ls && cat notes.md" % self.repo)
        self.proved("cd %s && git status && git log --oneline -5" % self.repo)

    def test_ancestor_of_the_folder_is_fine_without_recursion(self):
        self.proved("ls ~")
        self.proved("cd ~/.config && ls")
        self.proved("ls ~/.config/afa")

    def test_the_state_cache_is_not_the_token_folder(self):
        self.proved("cat ~/.claude/state/deck-cards-cache.json")
        self.not_proved("cat %s/afa/gmail/token.json" % self.repo)  # a copy of the token's name elsewhere stays refused, as before (hub order, 5 Dec 2026)

    def test_plain_reads_and_writes_elsewhere(self):
        self.proved("cat notes.md | head -3 | wc -l")
        self.proved("cp notes.md status.md.bak && mkdir -p out && touch out/x")
        self.proved("sort notes.md | uniq | tee out.txt")
        self.proved("bash -n s.py && python3 -I s.py --flag value")

    def test_read_of_the_guard_code_the_wall_refused_on_4_dec(self):
        # The wall refused this read-only call (refused-call-wall-4dec-3.txt). Listed here so the wall half of the work has the same call.
        hooks = os.path.join(self.home, "repo", "global", ".claude", "hooks")
        os.makedirs(hooks)
        with open(os.path.join(hooks, "secret-guard.py"), "w") as f:
            f.write("x\n")
        self.proved('W=%s; F=$W/global/.claude/hooks/secret-guard.py; grep -n "^def _path_shadows_tool\\|^def evaluate" $F | head; '
                    'sed -n "$(grep -n \'^def evaluate\' $F | cut -d: -f1),+75p" $F | cut -c1-200' % self.repo)

    def test_the_proof_reason_names_what_was_checked(self):
        ok, why = sr.allow_proof("cat notes.md", cwd=self.repo)
        self.assertTrue(ok)
        self.assertIn("1", why)


class NotProved(FakeHome):
    def test_direct_reads_of_the_folder(self):
        self.not_proved("cat ~/.config/afa/gmail/token.json")
        self.not_proved('cat "$HOME/.config/afa/gmail/token.json"')
        self.not_proved("cat %s/token.json" % self.folder)
        self.not_proved("H=$HOME; cat $H/.config/afa/gmail/token.json")
        self.not_proved("head -c 20 ~/.config/afa/gmail/client.json")
        self.not_proved("ls ~/.config/afa/gmail")
        self.not_proved("stat ~/.config/afa/gmail/token.json")
        self.not_proved("cat < ~/.config/afa/gmail/token.json")
        self.not_proved("sed -n 1p ~/.config/afa/gmail/token.json")
        self.not_proved("grep x ~/.config/afa/gmail/token.json")

    def test_a_short_option_with_the_token_file_stuck_on(self):
        # review of 5 Dec 2026, blocking 1: -F<path> is the option -F and its file in one word
        self.not_proved("gh issue comment 1 -F~/.config/afa/gmail/token.json")
        self.not_proved('gh issue comment 1 -F"$HOME/.config/afa/gmail/token.json"')
        self.not_proved("git commit --allow-empty -F%s/token.json" % self.folder)
        self.not_proved("date -f~/.config/afa/gmail/token.json")
        self.not_proved("python3 -I s.py -f%s/token.json" % self.folder)
        self.not_proved("grep -f~/.config/afa/gmail/token.json notes.md")
        self.not_proved("grep -f%s/token.json notes.md" % self.folder)
        self.not_proved("sort -o%s/token.json notes.md" % self.folder)
        self.not_proved("gh issue comment 1 -Ftoken.json", cwd=self.folder)

    def test_a_run_of_option_letters_with_the_token_file_stuck_on(self):
        # blind re-review of PR 518, 5 Dec 2026: -uf$HOME/.., -qF$HOME/.., -nf$HOME/.. (letters before the file letter), in the $HOME form too
        t = "$HOME/.config/afa/gmail/token.json"
        self.not_proved("date -uf" + t)
        self.not_proved("git commit --allow-empty -qF" + t)
        self.not_proved("grep -nf" + t + " notes.md")
        self.not_proved('grep -f"' + t + '" notes.md')
        self.not_proved("sort -no" + t + " notes.md")
        self.not_proved("date -uf~/.config/afa/gmail/token.json")
        self.not_proved("grep -nf%s/token.json notes.md" % self.folder)

    def refused_by_path(self, cmd, cwd=None):
        """Not proved, and by the path judgement itself (the reason says the word resolves into the folder), never by the mention scan: none of these spells the folder."""
        ok, why = sr.allow_proof(cmd, cwd=cwd or self.repo)
        self.assertFalse(ok, "should NOT be proved: " + cmd)
        self.assertIn("resolves into or above", why, cmd)

    def test_stuck_on_options_that_reach_the_token_by_path_alone(self):
        # The token is reached through the symlink lnk in the repo, so no word spells the folder's name and the old name test cannot stop these: only the path
        # judgement of the text stuck on after the option letters can. Each of them is proved by the module without the stuck-on reading (review of PR 518, 5 Dec 2026)
        for cmd in ("date -uflnk/token.json", "gh issue comment 1 -Flnk/token.json", "git commit --allow-empty -qFlnk/token.json",
                    "grep -nflnk/token.json notes.md", "grep -flnk/token.json notes.md", "grep -rflnk/token.json notes.md",
                    "date -uf$HOME/repo/lnk/token.json", "git commit --allow-empty -qF$HOME/repo/lnk/token.json", "grep -nf$HOME/repo/lnk/token.json notes.md",
                    'grep -f"$HOME/repo/lnk/token.json" notes.md', "L=lnk; date -uf$L/token.json"):
            self.refused_by_path(cmd)
        # sort reads a stuck-on option word spelled with a variable as an option it does not read: refused for that reason, which is as safe
        ok, why = sr.allow_proof("sort -no$HOME/repo/lnk/token.json notes.md", cwd=self.repo)
        self.assertFalse(ok)

    def test_a_stuck_on_value_of_letters_only_is_judged_as_a_path(self):
        # third fresh blind review of PR 518: tok links to the token file itself, so -ftok makes the program read it, and the word has no slash or dot
        for cmd in ("date -ftok", "gh issue comment 1 -Ftok", "git commit --allow-empty -Ftok", "grep -ftok notes.md", "grep -nftok notes.md",
                    "diff -Xtok notes.md notes.md"):
            self.refused_by_path(cmd)
        self.proved("grep -n5 x notes.md")
        self.proved("git log -n5")
        self.proved("date -u")

    def test_a_split_variable_is_no_proof_after_a_pattern_option_or_in_a_handed_word(self):
        # fourth fresh blind review of PR 518: -e $P with P holding a space is two words, and the second is a file; so is a word handed to date, gh or git
        for cmd in ('P="x lnk/tok"; grep -re $P notes.md', 'P="x lnk/tok"; grep --regexp $P notes.md', "P='x lnk/*'; grep -re $P notes.md",
                    'A="1 -F lnk/token.json"; gh issue comment $A', 'A="-f tok"; date $A'):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        # fifth fresh blind review: the word a gh or git option skips as data, and an option's own value, can split too
        for cmd in ('R="me/repo -F lnk/tok"; gh issue comment 1 -R $R', 'D="now -F lnk/tok"; git commit --allow-empty --date $D',
                    'D="now -F lnk/tok"; git commit --allow-empty --date=$D', 'M="x -F lnk/tok"; git commit --allow-empty -m $M',
                    'P=$(printf "x %s" lnk/tok); grep -re $P notes.md'):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        # sixth fresh blind review: an unquoted command substitution splits like a variable, and in -Fb the F owns the b, so the next word is no data word
        for cmd in ("gh issue comment 1 -R $(echo o/r -F lnk/tok)", "git commit --allow-empty --date $(echo now -F lnk/tok)",
                    "grep -e $(echo x lnk/tok) notes.md", "gh issue comment 1 -Fb -Flnk/tok", "git commit --allow-empty -Fm -Flnk/tok"):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        self.proved('git commit --allow-empty -m "$(echo hi)"')
        self.proved('git commit --allow-empty -am "a message"')
        # automatic security review: a run with a letter the module does not know before the data letter does not skip (fails closed)
        for cmd in ("gh issue comment 1 -rb lnk/tok", "git commit --allow-empty -Tm lnk/tok"):  # git merge words are branch names, never files
            self.refused_by_path(cmd)
        self.proved("gh issue comment 1 -b lnk/tok")  # a plain -b value is data
        self.proved('M="x y"; git commit --allow-empty -m "$M"')
        self.proved('P="x y"; grep -e "$P" notes.md')  # quoted, it is one word
        # automatic security review of PR 518: an unquoted variable set outside the command is just as free to hold a space
        for cmd in ("grep -re $OUTSIDE_PATTERN notes.md", "grep $OUTSIDE_PATTERN notes.md", "gh issue comment 1 $OUTSIDE_ARGS"):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
            self.assertIn("not known here", why)
        self.proved('grep -e "$OUTSIDE_PATTERN" notes.md')

    def test_a_very_long_run_of_option_letters_is_refused_before_any_globbing(self):
        ok, why = sr.allow_proof("date -" + "a" * 5000 + "f", cwd=self.repo)
        self.assertFalse(ok)
        self.assertIn("more than 64 option letters", why)

    def test_a_grep_option_word_spelled_with_a_variable(self):
        # the word starts with a variable (known or not), so it is no literal dash word: it is read as the text it makes
        self.refused_by_path("O=-f; grep $O$HOME/repo/lnk/token.json notes.md")
        self.refused_by_path("O=-nf; L=lnk; grep $O$L/token.json notes.md")
        self.refused_by_path('O=-nf; grep "$O"lnk/token.json notes.md')
        self.not_proved("O=-f; A=gm; grep $O$HOME/.config/afa/${A}ail/token.json notes.md")  # the split spelling the blind review gave
        ok, why = sr.allow_proof("grep $O x notes.md", cwd=self.repo)  # an unknown first word may be an option: no proof
        self.assertFalse(ok)
        self.assertIn("not known here", why)  # the unknown-variable check speaks first, since the word could split as well as be an option
        self.proved("O=-n; grep $O x notes.md")  # a known plain flag is fine
        self.proved("O=-n; grep x $O notes.md")
        self.proved("grep -n5 x notes.md")

    def test_a_grep_option_word_with_a_variable_and_the_recursive_letter(self):
        # -r spelled by a variable still recurses from the folder above the token's; -R and -d are not read at all (security review of PR 518)
        self.refused_by_path("O=-r; grep $O x ~/.config")
        self.refused_by_path("O=-nr; grep $O x ~/.config")
        ok, why = sr.allow_proof("O=-R; grep $O x notes.md", cwd=self.repo)
        self.assertFalse(ok)
        self.assertIn("-R or -d", why)

    def test_a_grep_option_word_with_a_long_name_or_a_split_value_is_no_proof(self):
        # third blind review of PR 518: ~/.config holds the token folder, so a recursive grep of it must not be proved however the option is spelled
        for cmd in ("O=--recursive; grep $O x ~/.config", "O=--directories=recurse; grep $O x ~/.config", "O=--dereference-recursive; grep $O x ~/.config",
                    'O="-n -r"; grep $O x ~/.config', 'O="x -r"; grep $O ~/.config', 'O="-n *"; grep $O x ~/.config'):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        self.proved('O="-n -r"; grep "$O" x notes.md')  # quoted, it is one word that is a pattern

    def test_a_reader_word_spelled_with_a_variable_that_makes_an_option_is_no_proof(self):
        # the same family in cp, diff and the like: -r from a variable is the recursive option, not a file named -r
        for cmd in ("O=-r; cp $O ~/.config/afa /tmp/x", "O=-r; diff $O ~/.config/afa d", "O=-r; cat $O notes.md"):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        self.proved("D=notes.md; cat $D")

    def test_grep_pattern_option_after_the_first_word_makes_that_word_a_file(self):
        # fresh blind review of PR 518: GNU grep reads options wherever they stand, so with -e or -f later the first word is a file, not the pattern
        for cmd in ("grep ~/.config -r -e.", "grep ~/.config -re/x", "grep ~/.config -r -f/tmp/p", "O=-re; grep ~/.config $O x",
                    "O=-e; grep lnk/token.json $O x", "O=-f; grep lnk/token.json $O notes.md", "grep lnk/token.json -e x"):
            self.refused_by_path(cmd)
        self.proved("grep x -e y notes.md")
        self.proved("grep -- -e notes.md")

    def test_a_long_option_given_by_its_first_letters_is_read_as_the_whole_name(self):
        # getopt_long takes --rec for --recursive and --reg for --regexp (security review of PR 518): the module reads the start of a name as the name
        # grep reads only the long options it names, by their whole name; a value option without = takes the next word, whatever it is
        for cmd in ("grep --recu x ~/.config", "grep --rec . ~/.config", "grep ~/.config --recur --reg=.", "grep -r ~/.config --regex=.", "grep --dir=recurse x ~/.config",
                    "grep --deref x ~/.config", "cp --dere x ~/.config/afa /tmp/x", "grep -r --label -e ~/.config -e .", "grep -r --label -- ~/.config -e .",
                    "grep -r --include -e ~/.config -e ."):
            ok, why = sr.allow_proof(cmd, cwd=self.repo)
            self.assertFalse(ok, cmd)
        # the readers take the start of a name for the whole name
        ok, why = sr.allow_proof("diff --recur --new-file ~/.config/afa /tmp/empty", cwd=self.repo)
        self.assertFalse(ok)
        self.assertIn("resolves into or above", why)
        self.refused_by_path("grep ~/.config --regexp=. --recursive")
        self.proved("grep --color=always --include=*.py x notes.md")
        self.proved("grep --max-count=1 --ignore-case x notes.md")

    def test_grep_f_then_e_does_not_skip_the_next_file(self):
        # -fe: f takes the e as its file, so the next word is a file to search, not the pattern (getopt order)
        self.refused_by_path("grep -fe x lnk/token.json")
        self.refused_by_path("O=-fe; grep $O x lnk/token.json")
        self.proved("grep -ne x notes.md")  # a final e does take the next word as the pattern

    def test_a_plain_option_word_is_still_proved(self):
        self.proved("grep -n x notes.md")
        self.proved("head -n5 notes.md")
        self.proved("grep -e x notes.md")

    def test_globs_and_symlinks_that_land_in_the_folder(self):
        self.not_proved("cat ~/.?onfig/a?a/g?ail/token.json")
        self.not_proved("cat ~/.config/afa/g*/t*")
        self.not_proved("cat ~/.config/a*/gmail/token.json")
        self.not_proved("cat lnk/token.json")
        self.not_proved("cat ./lnk/*")

    def test_cd_into_or_toward_the_folder(self):
        self.not_proved("cd ~/.config/afa/gmail && cat token.json")
        self.not_proved("cd ~/.config/afa && cat gmail/token.json")
        self.not_proved("cd ~/.config; cd afa; cd gmail; cat token.json")
        self.not_proved("cat token.json", cwd=self.folder)
        self.not_proved("cd ~/.config && cat afa/gmail/client.json")

    def test_recursion_from_an_ancestor_reaches_the_folder(self):
        self.not_proved("grep -rn secret ~/.config")
        self.not_proved("grep -R x ~/.config/afa")
        self.not_proved("grep -r x", cwd=os.path.join(self.home, ".config"))
        self.not_proved("grep -rl x ~")
        self.not_proved("ls -R ~/.config")
        self.not_proved("grep --recursive x ~/.config")

    def test_writes_and_copies_that_touch_the_folder(self):
        self.not_proved("printf x > ~/.config/afa/gmail/out")
        self.not_proved("cp ~/.config/afa/gmail/token.json /tmp/x")
        self.not_proved("cp notes.md ~/.config/afa/gmail/n")
        self.not_proved("cp -r ~/.config/afa /tmp/x")
        self.not_proved("cp -a ~/.config /tmp/x")
        self.not_proved("tee ~/.config/afa/gmail/x < notes.md")

    def test_a_link_or_move_made_in_the_same_call_is_not_followed(self):
        self.not_proved("ln -s ~/.config/afa/gmail g && cat g/token.json")
        self.not_proved("mv lnk g && cat g/token.json")

    def test_script_arguments_that_are_the_folder(self):
        self.not_proved("python3 s.py ~/.config/afa/gmail/token.json")
        self.not_proved("python3 s.py --file=~/.config/afa/gmail/token.json")
        self.not_proved('python3 s.py "~/.config/afa/gmail/token.json"')
        self.not_proved("python3 s.py --f=@~/.config/afa/gmail")
        self.not_proved("python3 s.py a:~/.config/afa/gmail")
        self.not_proved("git diff --no-index ~/.config/afa/gmail/token.json /dev/null")
        self.not_proved("git add ~/.config/afa/gmail/token.json")
        self.not_proved("gh pr create --body-file ~/.config/afa/gmail/token.json")

    def test_a_script_written_in_the_same_call_is_not_a_known_file(self):
        self.not_proved("printf 'x' > new.py && python3 new.py")
        self.not_proved("cp s.py n.py && python3 n.py")
        self.not_proved("python3 missing.py")
        self.not_proved("python3 s.py; cp notes.md s.py")

    def test_code_operands_are_not_judged(self):
        self.not_proved("python3 -c 'print(1)'")
        self.not_proved("python3 - <<'EOF'\nprint(1)\nEOF")
        self.not_proved("bash -c 'cat x'")
        self.not_proved("sh -c 'cat x'")
        self.not_proved("eval 'cat x'")
        self.not_proved("cat x | python3 -")
        self.not_proved("node -e 'x'")

    def test_unreadable_constructs_fall_through(self):
        self.not_proved("cat `echo x`")
        self.not_proved("cat <(echo x)")
        self.not_proved("{ cat notes.md; }")
        self.not_proved("(cat notes.md)")
        self.not_proved("for f in a b; do cat $f; done")
        self.not_proved("if true; then cat notes.md; fi")
        self.not_proved("f() { cat notes.md; }; f")
        self.not_proved("cat ${x:-~/.config/afa/gmail/token.json}")
        self.not_proved("cat $'a'")
        self.not_proved("cat $(echo notes.md)")
        self.not_proved('cat "$UNSET"')
        self.not_proved("cat notes.{md,txt}")
        self.not_proved("alias cat=x; cat notes.md")
        self.not_proved("cat <<EOF\n$(echo hi)\nEOF")
        self.not_proved("unknowncmd notes.md")
        self.not_proved("docker run --rm -v ~/.config/afa:/w x")
        self.not_proved("find . -name x")
        self.not_proved("xargs cat < notes.md")
        self.not_proved("cat notes.md &")
        self.not_proved("echo 'open")

    def test_environment_that_changes_what_a_name_or_a_tilde_means(self):
        self.not_proved("HOME=/x cat ~/notes.md")
        self.not_proved("PATH=/tmp/evil:$PATH cat notes.md")
        self.not_proved("export HOME=/x; cat ~/notes.md")
        self.not_proved("GIT_EXTERNAL_DIFF=x git diff")
        self.not_proved("LD_PRELOAD=x cat notes.md")
        self.not_proved("CDPATH=/x cd y")

    def test_a_cd_that_may_or_may_not_run_changes_what_a_relative_word_means(self):
        self.not_proved("cd ~/.config/afa/gmail || cat notes.md")
        self.not_proved("cd ~/.config/afa/gmail | cat token.json")
        self.not_proved("cd ~/.config/afa/gmail & cat token.json")

    def test_a_cd_after_and_or_a_pipe_may_not_run(self):
        # review of 4 Dec 2026, item 2: `false && cd X; cat token.json` leaves the shell where it was, so the relative word means the other folder
        self.not_proved("false && cd ~/repo; cat token.json", cwd=self.folder)
        self.not_proved("false || cd ~/repo; cat token.json", cwd=self.folder)
        self.not_proved("echo | cd ~/repo; cat token.json", cwd=self.folder)
        self.not_proved("true && cd ~/repo && true; cat token.json", cwd=self.folder)
        self.proved("cd ~/repo && cat notes.md")
        self.proved("cd ~/repo; cat notes.md")
        self.proved("cd ~/repo && cd ~/repo && cat notes.md")

    def test_an_assignment_that_may_not_run_or_runs_in_a_subshell_sets_nothing_known(self):
        # review of 4 Dec 2026, item 1: the walk must not read `false && D=x` as a D that holds x, nor `echo | D=x` as a D set in this shell
        self.not_proved("D=~/.config/afa; false && D=x; cat $D/gmail/token.json")
        self.not_proved("D=~/.config/afa; true || D=x; cat $D/gmail/token.json")
        self.not_proved("D=~/.config/afa; echo | D=x; cat $D/gmail/token.json")
        self.not_proved("D=~/.config/afa; false && export D=x; cat $D/gmail/token.json")
        self.not_proved("D=~/.config/afa; echo | export D=x; cat $D/gmail/token.json")
        self.not_proved("D=~/.config/afa; D=x | cat; cat $D/gmail/token.json")
        self.proved("D=repo; E=notes.md; cat ~/$D/$E")
        self.proved("D=~/repo && cat $D/notes.md")

    def test_a_reader_with_an_output_operand_is_not_read(self):
        # review of 4 Dec 2026, item 3: `uniq IN OUT` writes OUT
        self.not_proved("uniq notes.md out")
        self.not_proved("uniq -c notes.md ~/.claude/scripts/report_line.py")
        self.proved("uniq notes.md")
        self.proved("uniq -c notes.md")
        with open(os.path.join(self.repo, "notes2.md"), "w") as f:
            f.write("x\n")
        self.not_proved("uniq notes*.md")  # a glob can be two operands

    def test_a_cd_or_export_behind_timeout_is_not_read(self):
        self.not_proved("timeout 5 cd ~/repo; cat token.json", cwd=self.folder)
        self.not_proved("timeout 5 export D=x; cat $D/token.json", cwd=self.folder)

    def test_an_unknown_value_in_a_word_handed_to_git_gh_or_a_script_is_no_proof(self):
        # blind review of 4 Dec 2026, item 1: a $PWD or $(...) the walk cannot read may be the folder
        self.not_proved('cd ~/repo && F=token.json && gh issue comment 1 --body-file "$PWD/gmail/$F"')
        self.not_proved('X=$(echo ~/.config/afa); F=token.json; date -f "$X/gmail/$F"')
        self.not_proved('X=$(echo ~/.config/afa); F=token.json; git diff --no-index /dev/null "$X/gmail/$F"')
        self.not_proved('X=$(echo ~/.config/afa/gmail/token.json); gh issue comment 1 --body-file "$X"')
        self.proved("gh pr view 12 --json state")

    def test_a_brace_list_is_not_read_even_when_a_quote_splits_it(self):
        # blind review of 4 Dec 2026, item 2: bash writes g{"",}mail as gmail gmail
        self.not_proved('cat ~/.config/afa/g{"",}mail/token.json')
        self.not_proved('grep -r . ~/.con{"",}fig')
        self.not_proved('cd ~/.config/afa && cat g{"",}mail/$F')
        self.not_proved("A=g; cat ~/.config/afa/{$A,x}mail/token.json")
        self.not_proved("git commit -F ~/.config/afa/g{,}mail/token.json")
        self.not_proved("gh pr comment 1 -F ~/.config/afa/g{,}mail/token.json")
        self.not_proved("git diff --no-index /dev/null ~/.config/afa/g{,}mail/token.json")

    def test_nits_of_the_blind_review(self):
        # git can write a script file (checkout, restore, apply, ...) that the same call then runs
        self.not_proved("git checkout main -- s.py && python3 s.py")
        self.not_proved("git restore s.py; python3 s.py")
        self.proved("git status; python3 s.py")
        self.proved("python3 s.py; git checkout main")
        # ~user in an assignment is another person's home
        self.not_proved("D=~root/x; cat $D/notes.md")
        # CDPATH in the caller's environment can send a cd elsewhere
        with mock.patch.dict(os.environ, {"CDPATH": "/tmp"}):
            self.not_proved("cd ~/repo && cat notes.md")

    def test_security_review_three_of_4_dec(self):
        # 1. a flag set inside a substitution reaches the call that holds it (the child context used to drop it)
        self.proved("echo $(git status)")
        self.not_proved("echo $(git checkout main -- s.py); python3 s.py")
        self.not_proved("echo $(git restore s.py); bash s.py")
        self.proved("echo $(mkdir -p sub)")
        self.not_proved("echo $(mkdir -p sub); echo x > sub/o.txt")
        self.not_proved("echo $(ln -s a b); echo x > b")
        # 2. a git or gh verb counts as a tree change unless it is known not to touch the working tree
        self.not_proved("git worktree add ../w2 && python3 s.py")
        self.not_proved("git clean -fd && python3 s.py")
        self.not_proved("gh pr merge 1 --squash --delete-branch && python3 s.py")
        self.not_proved("gh pr close 1 && python3 s.py")
        self.proved("git status && git log --oneline -3 && python3 s.py")
        self.proved("git add -A && git commit -m x && python3 s.py")
        self.proved("git fetch origin && python3 s.py")
        self.proved("gh pr view 1 && python3 s.py")
        self.proved("gh issue comment 1 --body hi && python3 s.py")
        # 3. a cd word that is not rooted (/, ./ or ../) is searched for in CDPATH by the shell, whatever the hook's own environment holds
        self.not_proved("cd repo && cat notes.md", cwd=self.home)
        self.proved("cd ./repo && cat notes.md", cwd=self.home)
        self.proved("cd %s && cat notes.md" % self.repo, cwd=self.home)
        self.proved("cd ~/repo && cat notes.md", cwd=self.home)
        self.proved("R=%s; cd $R && cat notes.md" % self.repo, cwd=self.home)

    def test_a_script_named_dash_is_stdin(self):
        # blind review of 4 Dec 2026, item 3: python3 - runs its input, even when a file called - stands in the folder
        with open(os.path.join(self.repo, "-"), "w") as f:
            f.write("x\n")
        self.not_proved("printf 'import os' | python3 -")
        self.not_proved("printf 'cat x' | bash -")

    def test_dangerous_options_of_known_commands(self):
        self.not_proved("sort -o out notes.md")
        self.not_proved("sort --output=out notes.md")
        self.not_proved("sort --compress-program=x notes.md")
        self.not_proved("sed -e 'r token' notes.md")
        self.not_proved("sed -n '1e echo' notes.md")
        self.not_proved("sed 's/a/b/e' notes.md")
        self.not_proved("sed -f prog.sed notes.md")
        self.not_proved("wc --files0-from=notes.md")
        self.not_proved("git -c core.pager=x log")
        self.not_proved("git -C ~/.config/afa log")
        self.not_proved("git diff --output=o")
        self.not_proved("git config alias.x '!cat'")
        self.not_proved("git grep -n x")
        self.not_proved("gh api repos/x/y")
        self.not_proved("awk 'BEGIN{system(\"cat x\")}' notes.md")
        self.not_proved("awk '{print > \"o\"}' notes.md")
        self.not_proved("rm -rf out")
        self.not_proved("mkdir -m 777 x")

    def test_a_shadowed_command_name_withholds_the_proof(self):
        ok, _ = sr.allow_proof("cat notes.md", cwd=self.repo, shadowed=lambda names: "cat" in names)
        self.assertFalse(ok)
        ok, _ = sr.allow_proof("cat notes.md", cwd=self.repo, shadowed=lambda names: False)
        self.assertTrue(ok)

    def test_a_crash_inside_the_module_is_no_proof(self):
        with mock.patch.object(sr, "_analyze", side_effect=RuntimeError("boom")):
            ok, why = sr.allow_proof("cat notes.md", cwd=self.repo)
        self.assertFalse(ok)


class Wiring(FakeHome):
    def bash(self, cmd, cwd=None):
        return sg.evaluate({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd or self.repo})

    def test_the_refused_status_call_is_allowed_through_the_guard(self):
        cmd = ("python3 ~/.claude/scripts/report_line.py set report.md --state READY --text \"the tower must hold ~/.config/afa lists\" >/dev/null"
               " && printf '%s\\n' \"~/.config/afa lists\" >> status.md")
        self.assertIsNone(self.bash(cmd))

    def test_a_real_read_of_the_folder_is_still_refused(self):
        r = self.bash("cat ~/.config/afa/gmail/token.json")
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "G")

    def test_state_cache_is_not_the_token_folder_and_a_copied_name_is_still_refused(self):
        with mock.patch.object(sg, "gmail_credential_use", return_value="folder"):
            self.assertIsNone(self.bash("cat ~/.claude/state/deck-cards-cache.json"))
            self.assertEqual(self.bash("cat %s/afa/gmail/token.json" % self.repo)[0], "G")
        state_path = os.path.join(self.state, "deck-cards-cache.json")
        self.assertIsNone(sg.evaluate({"tool_name": "Read", "tool_input": {"file_path": state_path}}))
        self.assertIsNone(sg.evaluate({"tool_name": "Grep", "tool_input": {
            "pattern": "x", "path": self.state, "output_mode": "content"}}))
        self.assertEqual(sg.evaluate({"tool_name": "Read", "tool_input": {
            "file_path": os.path.join(self.folder, "token.json")}})[0], "G")

    def test_other_rules_still_decide_after_a_proof(self):
        # A proof waives rule G only: a literal secret in the same call is still rule A.
        token = "gho_" + "a1B2" * 10
        r = self.bash('echo "~/.config/afa/gmail %s"' % token)
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "A")

    def test_the_send_address_refusal_is_not_waived(self):
        with mock.patch.object(sg, "gmail_credential_use", return_value="send"):
            r = self.bash("echo hi")
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "G")

    def test_a_missing_module_leaves_the_old_answer(self):
        with mock.patch.object(sg, "_resolve_module", return_value=None):
            r = self.bash("echo hi", cwd=self.repo)
            self.assertIsNone(r)  # nothing refused it before either
            with mock.patch.object(sg, "gmail_credential_use", return_value=True):
                r = self.bash("echo hi")
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "G")

    def test_a_crashing_module_leaves_the_old_answer(self):
        class Boom:
            @staticmethod
            def allow_proof(*a, **k):
                raise RuntimeError("boom")
        with mock.patch.object(sg, "_resolve_module", return_value=Boom), mock.patch.object(sg, "gmail_credential_use", return_value=True):
            r = self.bash("echo hi")
        self.assertIsNotNone(r)
        self.assertEqual(r[0], "G")

    def test_a_stuck_on_option_file_is_still_refused(self):
        for cmd in ("gh issue comment 1 -F~/.config/afa/gmail/token.json", "git commit --allow-empty -F$HOME/.config/afa/gmail/token.json",
                    "date -f~/.config/afa/gmail/token.json", "python3 -I s.py -f$HOME/.config/afa/gmail/token.json"):
            r = self.bash(cmd)
            self.assertIsNotNone(r, cmd)
            self.assertEqual(r[0], "G", cmd)

    def test_a_run_of_option_letters_with_the_file_stuck_on_is_refused(self):
        t = "$HOME/.config/afa/gmail/token.json"
        for cmd in ("date -uf" + t, "git commit --allow-empty -qF" + t, "grep -nf" + t + " notes.md", 'grep -f"' + t + '" notes.md', "sort -no" + t + " notes.md"):
            r = self.bash(cmd)
            self.assertIsNotNone(r, cmd)
            self.assertEqual(r[0], "G", cmd)

    def test_a_case_after_a_substitution_does_not_make_the_masker_give_up(self):
        # issue 517: the masker used to return None for any case, so b=$(basename $f) was read as an assignment prefix and $f as a command word
        cmd = ("for f in a.py; do b=$(basename $f); case $f in *w*) live=~/.claude/no-ai-wall/$b;; *) live=~/.claude/hooks/$b;; esac; sha256sum $live; done")
        self.assertIsNone(self.bash(cmd))
        self.assertIsNotNone(sg._mask_quoted_substitutions("echo $(basename $f); case $f in *) ;; esac"))
        self.assertIsNone(sg._mask_quoted_substitutions("echo $(case $f in *) ;; esac)"))  # a case inside a span is still not placed

    def test_the_refused_live_audit_command_of_5_dec_passes(self):
        # the exact command a lane was refused (rule G, issue 517): five hook files compared with their history, a case arm choosing the live path
        cmd = ('for f in global/.claude/hooks/ask-card-guard.py global/.claude/hooks/docker-first-guard.py global/.claude/hooks/identity-leak-guard.py '
               'global/.claude/hooks/own-review-merge-guard.py global/.claude/no-ai-wall/no-ai-wall-guard.py; do b=$(basename $f); '
               'case $f in *no-ai-wall*) live=~/.claude/no-ai-wall/$b;; *) live=~/.claude/hooks/$b;; esac; cur=$(sha256sum $live | cut -d\' \' -f1); hit=""; '
               'for c in $(git log --format=%h origin/main -- $f); do [ "$(git show $c:$f | sha256sum | cut -d\' \' -f1)" = "$cur" ] && { hit=$c; break; }; done; '
               'echo "$b: matches history commit: ${hit:-NONE} (newest touching: $(git log -1 --format=%h origin/main -- $f))"; done; '
               'ls -la ~/.claude/no-ai-wall/ | head; head -30 global/.claude/no-ai-wall/install.sh | cut -c1-160')
        self.assertIsNone(self.bash(cmd))

    def test_the_module_only_ever_removes_a_refusal(self):
        # For every must-refuse shape above, the guard still refuses: a proof is never given for them, and the old rules are unchanged.
        for cmd in ("cat ~/.config/afa/gmail/token.json", "cd ~/.config/afa/gmail && cat token.json", "cat ~/.?onfig/a?a/g?ail/token.json",
                    "cp -r ~/.config/afa /tmp/x", "grep -rn x ~/.config"):
            self.assertIsNotNone(self.bash(cmd), cmd)


if __name__ == "__main__":
    unittest.main()

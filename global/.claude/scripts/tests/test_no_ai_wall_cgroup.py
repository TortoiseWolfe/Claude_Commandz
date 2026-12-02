"""Two read-only memory checks the hub ran on 2 Dec 2026 were refused by the wall (hub lane, refused-hub-cgroup-2dec.txt). Fake folders only.

1. `ls DIR | grep -E PAT | while read id; do echo "$(( $(cat DIR/$id/x) / 1048576 )) MB"; done | sort -rn | head -12` was refused as "this search would walk
   into a folder on the no-AI list". A text with a parenthesis (`$(`, `$((`) is read as one group of words, so grep's neighbour `sort -rn` gave grep an `r`
   (recursive), and the `/` of the division counted as a root that holds every listed folder. The whole-text group is now cut at each pipe outside any
   parenthesis or quote, when the text has no function, alias, eval, source or heredoc that could pass a flag across a pipe.
2. `cat > NOTE.txt <<'EOF' ... sort -rn ... / 1048576 ... EOF` followed by `grep -nE PAT FILE | head` was refused as a read of the no-AI list: the body of a
   heredoc handed to a plain data reader (cat into a document file) was read as commands by the recursive-read check. Its body is dropped there now, as the
   search reader already does. A heredoc an interpreter runs, or one piped into a shell, keeps its body."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_no_ai_wall as base  # noqa: E402

w = base.w

LS = "ls /sys/fs/cgroup/docker/"
LOOP = 'while read id; do echo "$(( $(cat /sys/fs/cgroup/docker/$id/memory.current) / 1048576 )) MB ${id:0:12}"; done'
CMD2 = LS + " | grep -E '^[0-9a-f]{64}$' | " + LOOP + " | sort -rn | head -12"
GREP_TAIL = "grep -nE 'LOG|STATE|log=|state=|\\.log|jobs' ~/.claude/scripts/docker-heavy.sh | head -12"


class CgroupChecks(base.Fixture):
    run_bash, allowed, refused = base.Issue130Tests.run_bash, base.Issue130Tests.allowed, base.Issue130Tests.refused

    def setUp(self):
        super().setUp()
        self.paths(self.p("wall/clientA"), self.p("wall/clientB"))
        os.makedirs(w.wall_dir(), exist_ok=True)
        self.lane = self.p("home/.claude/state/lanes/2026-01-01-demo")
        os.makedirs(self.lane)

    # ---- the false alarms: allowed ----

    def test_the_memory_listing_is_allowed(self):
        self.allowed(CMD2)
        self.allowed(CMD2, self.p("work"))
        self.allowed(CMD2, self.lane)

    def test_a_pipe_after_a_parenthesis_does_not_give_grep_the_next_command_flags(self):
        self.allowed("ls /d | grep x | " + LOOP + " | sort -rn")
        self.allowed("ls /d | grep x | " + LOOP + " | sort -nr | head -3")
        self.allowed("grep x f | echo $(date +%s) | sort -rn")
        self.allowed("grep -c x f | echo $(( 5 / 2 )) | sort -rn")

    def test_a_note_written_by_cat_with_search_words_in_it_is_allowed_before_a_plain_grep(self):
        body = "\n".join(["1) a read-only check", CMD2, "2) another: sort -rn and a division $(( 4 / 2 ))"])
        self.allowed("cat > %s/note.txt <<'EOF'\n%s\nEOF\n%s" % (self.lane, body, GREP_TAIL))
        self.allowed("cat > %s/note.md <<'EOF'\n%s\nEOF\n%s" % (self.lane, body, GREP_TAIL))
        self.allowed("cat <<'EOF' > %s/note.txt\n%s\nEOF\n%s" % (self.lane, body, GREP_TAIL))

    def test_the_ci_status_read_of_pr_429_is_allowed(self):
        # item 6 (hub, 2 Dec 2026; refused-wall-ci429-review399.txt): a `gh pr checks | awk | sed` read inside `$( )`, a `grep -E 'summary: [0-9]'` over a log and a
        # `| head -3`, refused as "this search would read the no-AI list". Gives no listed folder or the list a name.
        text = (r'''S=/tmp/claude-1000/-home-turtle-wolfe-repos-Claude-Commandz/0e6e4a15/scratchpad; cd /home/turtle_wolfe/repos/Claude_Commandz; gh pr checks 429 -R TortoiseWolfe/Claude_Commandz | cut -f1-2 | tr '\n' ' '; echo; '''
                r'''J=$(gh pr checks 429 -R TortoiseWolfe/Claude_Commandz | awk -F'\t' '$1=="pytest"{print $4}' | sed 's#.*/job/##'); '''
                r'''RUN=$(gh pr checks 429 -R TortoiseWolfe/Claude_Commandz | awk -F'\t' '$1=="pytest"{print $4}' | sed 's#.*/runs/##; s#/job.*##'); '''
                r'''gh run view $RUN -R TortoiseWolfe/Claude_Commandz --job $J --log 2>&1 | grep -E 'summary: [0-9]' | sed 's/.*Z //'; '''
                r'''python3 ~/.claude/scripts/merge_gate.py 429 -R TortoiseWolfe/Claude_Commandz 2>&1 | head -3''')
        repo = self.p("repo")
        os.makedirs(repo)
        self.allowed(text, repo)
        self.allowed(text, self.lane)

    # ---- the true refusals stay ----

    def test_a_grep_that_gets_a_recursive_flag_from_a_substitution_stays_refused(self):
        listed = self.p("wall/clientA")
        self.refused("grep $(echo -r) x %s | sort -rn | head -3" % listed)
        self.refused("grep -rn x %s | " % listed + LOOP + " | sort")
        self.refused('echo "$(( 1 / 2 ))"; grep -rn x %s | head -3' % listed)
        self.refused('echo "$(date)"; grep -r x / | sort -rn')
        self.refused('echo "$(( 1 / 2 ))"; grep -r x . | sort -rn', self.tmp)

    def test_a_function_alias_eval_or_source_can_still_pass_a_flag_across_a_pipe(self):
        listed = self.p("wall/clientA")
        for text in ('g() { grep "$@" %s; }; echo hi | g -r x; echo $(( 1 / 2 ))' % listed,
                     'function g { grep "$@" %s; }; echo hi | g -r x; echo $(( 1 / 2 ))' % listed,
                     'alias g=grep; echo hi | g -r x %s; echo $(( 1 / 2 ))' % listed,
                     'eval "grep -r x %s" | sort; echo $(( 1 / 2 ))' % listed):
            self.refused(text)

    def test_a_search_in_a_heredoc_that_a_shell_or_an_interpreter_runs_stays_refused(self):
        listed = self.p("wall/clientA")
        self.refused("cat <<'EOF' | bash\ngrep -r x %s\nEOF\n%s" % (listed, GREP_TAIL))
        self.refused("cat > %s/run.sh <<'EOF'\ngrep -r x %s\nEOF\n%s; bash %s/run.sh" % (self.lane, listed, GREP_TAIL, self.lane))
        self.refused("cat > %s/note.txt <<'EOF'\ngrep -r x %s\nEOF\nbash %s/note.txt; %s" % (self.lane, listed, self.lane, GREP_TAIL))
        self.refused("node <<'EOF'\nrequire('child_process').execSync('grep -r x %s')\nEOF\n%s" % (listed, GREP_TAIL))

    def test_a_real_recursive_search_after_a_note_stays_refused(self):
        listed = self.p("wall/clientA")
        self.refused("cat > %s/note.txt <<'EOF'\nhello\nEOF\ngrep -rn x %s" % (self.lane, listed))
        self.refused("cat > %s/note.txt <<'EOF'\nhello\nEOF\ngrep -rn x /" % self.lane)
        self.refused("cat > %s/note.txt <<'EOF'\nhello\nEOF\ntar -cf - /" % self.lane)

    def test_a_substitution_in_an_unquoted_heredoc_body_runs_in_the_shell_and_is_judged(self):
        # review of PR 428: with a bare end word bash expands the body first, so a `$(grep -r ..)` in it is a real search
        # (the root is the folder above the listed ones, so the path rule does not fire first: only the recursive-read check can refuse these)
        root = os.path.dirname(self.p("wall/clientA"))
        sub = "echo $(grep -r x %s)" % root
        for text in ("cat <<EOF\n%s\nEOF" % sub,
                     "cat > %s/note.txt <<EOF\n%s\nEOF\ncat %s/note.txt" % (self.lane, sub, self.lane),
                     "cat <<EOF\necho `grep -r x %s`\nEOF" % root,
                     "cat <<EOF\necho ${x:-$(grep -r x %s)}\nEOF" % root,
                     "gh --version <<EOF >/dev/null\necho $(grep -r x %s > OUT)\nEOF" % root,
                     "git commit --allow-empty -F - <<EOF\n%s\nEOF" % sub,
                     "cat <<-EOF\n\t%s\n\tEOF" % sub):
            self.refused(text)

    def test_a_heredoc_body_bash_does_not_expand_is_still_text(self):
        # a quoted or backslashed end word, or a body with no `$` and no backtick, is data: the notes the hub writes stay allowed
        root = os.path.dirname(self.p("wall/clientA"))
        body = "echo $(grep -r x %s | sort -rn)" % root
        self.allowed("cat > %s/note.txt <<'EOF'\n%s\nEOF\n%s" % (self.lane, body, GREP_TAIL))
        self.allowed('cat > %s/note.txt <<"EOF"\n%s\nEOF\n%s' % (self.lane, body, GREP_TAIL))
        self.allowed("cat > %s/note.txt <<\\EOF\n%s\nEOF\n%s" % (self.lane, body, GREP_TAIL))
        self.allowed("cat > %s/note.txt <<EOF\ngrep -r x %s | sort -rn\nEOF\n%s" % (self.lane, root, GREP_TAIL))


if __name__ == "__main__":
    unittest.main()

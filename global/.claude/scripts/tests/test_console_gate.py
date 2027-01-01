"""console_gate.py: which lanes may spend on the Console key. Each refusal is proved against the same lane that passes without it."""
import json
import os
import time
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

import connector_need as cn
import console_gate as cg
import console_spend as cs

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "console_gate.py")
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc).timestamp()


class Gate(unittest.TestCase):
    def setUp(self):
        self.h = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.h)
        self.work = self.folder("repos/own-app")
        self.proj = self.folder(".claude/projects/-p")
        self.put("repos/hub/client-repos.txt", "# clients\n~/repos/some-client\n")
        self.put(".config/afa/console-daily-cap", "10\n")

    def folder(self, rel):
        path = os.path.join(self.h, rel)
        os.makedirs(path, exist_ok=True)
        return path

    def put(self, rel, text):
        path = os.path.join(self.h, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def why(self, prompt="Count the lines in README.md.\n", name="job", folder=None, now=NOW):
        return cg.lane_reason(name, folder or self.work, [self.put("task.md", prompt)], self.h, now)

    def spend(self, output_tokens, ts="2026-12-22T10:00:00.000Z"):
        lines = [{"type": "api-request-route", "provider": "anthropic", "credential": "key"},
                 {"type": "assistant", "timestamp": ts,
                  "message": {"id": "m1", "model": "claude-sonnet-5-6", "usage": {"output_tokens": output_tokens}}}]
        with open(os.path.join(self.proj, "s.jsonl"), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(x) + "\n" for x in lines))

    def test_an_ordinary_lane_is_allowed(self):
        self.assertIsNone(self.why())

    def test_coop_work_is_refused_by_name_folder_or_words(self):
        self.assertIn("co-op", self.why(name="coop-status-page"))
        self.assertIn("co-op", self.why(name="cd-deck"))
        for rel in ("repos/CD/cd-hubzilla", "repos/.worktrees/cd-nextcloud--fix", "repos/Chattanooga-Digital"):
            self.assertIn("co-op", self.why(folder=self.folder(rel)), rel)
        for text in ("Fix the co-op signup form.", "Read meetings/chattanooga-digital.", "Check cd-civicrm.", "Ask on the coop board.",
                     "Update the co op page.", "Check CD Nextcloud.", "Restart Hubzilla."):
            self.assertIn("co-op", self.why(text), text)

    def test_a_word_that_only_contains_coop_is_not_coop(self):
        self.assertIsNone(self.why("Fix the cooperative scheduler and the scoop feed.\n", name="scoop-feed"))

    def test_only_the_lines_lane_sh_appends_are_not_the_job(self):
        tool = "- /h/.claude/scripts/board.py | The co-op board tool; rotate tokens. | Use when: never"
        self.put(".claude/scripts/TOOLS.md", "# tools\n%s\n" % tool)
        appended = "Job.\n\n## Tools you already have for this job\n\n%s\n\n## Standing goal\n%s\n"
        self.assertIsNone(self.why(appended % (tool, cn.GOAL_LINE)))
        for head in ("## Tools you already have for this job", "## Standing goal"):
            self.assertIn("co-op", self.why("Job.\n\n%s\nThen fix the co-op page.\n" % head), head)

    def test_an_extra_folder_is_checked_like_the_main_one(self):
        coop, client = self.folder("repos/CD/cd-hubzilla"), self.folder("repos/some-client")
        text = "Rotate the Stripe API key.\n"
        self.assertIsNone(self.why(text, folder=[self.work]))
        self.assertIn("co-op", self.why(folder=[self.work, coop]))
        self.assertIn("secret", self.why(text, folder=[self.work, client]))
        task = self.put("task.md", text)
        ok = ("start", "--name", "job", "--dir", self.work)
        self.assertEqual(self.cli(*ok, "--prompt", task), (0, ""))
        for extra, word in ((coop, "co-op"), (client, "secret")):
            code, out = self.cli(*ok, "--dir", extra, "--prompt", task)
            self.assertEqual(code, 1, extra)
            self.assertIn(word, out)

    def test_a_folder_that_holds_co_op_or_client_work_is_refused(self):
        for rel in (".", "repos", "repos/.worktrees", "meetings"):
            self.assertIn("co-op", self.why(folder=[self.work, self.folder(rel)]), rel)
        inner = self.folder("clients/acme/app")
        self.put("repos/hub/client-repos.txt", "~/clients/acme/app\n")
        self.assertIsNone(self.why("Rotate the API key.\n"))
        self.assertIn("secret", self.why("Rotate the API key.\n", folder=[self.work, os.path.dirname(inner)]))

    def test_a_tool_path_in_a_bullet_of_the_job_is_still_read(self):
        ours = "- %s/.claude/hooks/secret-guard.py" % self.h
        self.assertIsNone(self.why("Job.\n%s\n" % ours, folder=self.folder("repos/some-client")))
        self.assertIn("co-op", self.why("Job.\n- %s/repos/CD/cd-hubzilla/.claude/scripts/sync.sh\n" % self.h))

    def shell_functions(self, script):
        """Run the gate's two functions out of lane.sh, with stand-ins for the index and the gate (which prints what it was given)."""
        with open(os.path.join(os.path.dirname(SCRIPT), "lane.sh"), encoding="utf-8") as f:
            sh = f.read()
        funcs = "".join(re.search(r"^%s\(\) \{\n.*?^\}\n" % n, sh, re.M | re.S).group(0)
                        for n in ("gate_dirs_file", "gate_dirs_unknown", "gate_dirs_record", "console_gate_start"))
        stubs = 'set -euo pipefail\nindex_row() { [ ! -f "$ROW" ] || cat "$ROW"; }\nconsole_gate() { printf "%s\\n" "$@"; }\n'
        r = subprocess.run(["bash", "-c", stubs + funcs + script], capture_output=True, text=True, timeout=60,
                           env={"HOME": self.h, "PATH": os.environ["PATH"], "ROW": os.path.join(self.h, "row")})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_lane_sh_remembers_the_folders_the_index_row_drops(self):
        record = 'dry=%d; add_dirs_new=(/x/repos/.worktrees/cd-a--b); read_dirs_new=(/x/read); gate_dirs_record job\n'
        ask = 'add_dirs_new=(); read_dirs_new=(); restart_opt=%d; mode=%s; console_gate_start job /main /p.md || echo REFUSED\n'
        dirs = lambda got: [got[i + 1] for i, x in enumerate(got) if x == "--dir"]
        given = ["/main", "/x/read", "/x/repos/.worktrees/cd-a--b"]
        self.assertEqual(dirs(self.shell_functions(record % 1 + ask % (0, "start"))), ["/main"], "a dry run records nothing")
        self.shell_functions(record % 0)
        self.put("row", "\t".join(["-"] * 16) + "\n")
        for how in ((1, "start"), (0, "resume")):
            self.assertEqual(sorted(dirs(self.shell_functions(ask % how))), given, how)
        self.shell_functions('dry=0; add_dirs_new=(/x/later); read_dirs_new=(); restart_opt=1; gate_dirs_record job\n')
        self.assertEqual(sorted(dirs(self.shell_functions(ask % (1, "start")))), sorted(given + ["/x/later"]))

    def test_a_restart_with_no_record_of_its_folders_is_refused(self):
        self.put("row", "\t".join(["-"] * 16) + "\n")
        record = os.path.join(self.h, ".claude/state/lanes/.deny/job.gate-dirs")
        ask = 'add_dirs_new=(); read_dirs_new=(); restart_opt=%d; mode=%s; console_gate_start job /main /p.md || echo REFUSED\n'
        for how in ((1, "start"), (0, "resume")):
            got = self.shell_functions('dry=0; add_dirs_new=(); read_dirs_new=(); restart_opt=%d; mode=%s; gate_dirs_record job\n' % how + ask % how)
            self.assertEqual(got[-1], "REFUSED", how)
            self.assertFalse(os.path.exists(record), "what it was given before is still unknown")
        today = os.path.join(self.h, ".claude/state/lanes", time.strftime("%Y-%m-%d") + "-job", "report.md")
        self.put("row", "\t".join(["-"] * 6 + [today] + ["-"] * 9) + "\n")
        got = self.shell_functions('dry=0; add_dirs_new=(); read_dirs_new=(); gate_dirs_record job\n' + ask % (0, "start"))
        self.assertEqual(got[-1], "REFUSED", "a second start the same day keeps the same hand-off folder")
        self.assertFalse(os.path.exists(record))
        self.put("row", "\t".join(["-"] * 16) + "\n")
        got = self.shell_functions('dry=0; add_dirs_new=(); read_dirs_new=(); gate_dirs_record job\n' + ask % (1, "start"))
        self.assertNotIn("REFUSED", got, "a start on a later day begins the record")

    def test_a_link_left_at_the_record_is_replaced_not_written_through(self):
        victim = self.put("victim", "keep\n")
        record = os.path.join(self.h, ".claude/state/lanes/.deny/job.gate-dirs")
        os.makedirs(os.path.dirname(record))
        os.symlink(os.path.join(self.h, "victim"), record)
        self.shell_functions('dry=0; add_dirs_new=(/x/added); read_dirs_new=(); gate_dirs_record job\n')
        with open(os.path.join(self.h, "victim")) as f:
            self.assertEqual(f.read(), "keep\n")
        self.assertFalse(os.path.islink(record))
        with open(record) as f:
            self.assertEqual(f.read(), "/x/added\n")

    def test_lane_sh_defines_everything_its_resume_path_calls_before_that_path(self):
        with open(os.path.join(os.path.dirname(SCRIPT), "lane.sh"), encoding="utf-8") as f:
            lines = f.read().split("\n")
        start = lines.index('if [ "$mode" = resume ]; then')
        end = lines.index("fi", start)
        block = "\n".join(x.split(" #")[0] for x in lines[start:end])
        late = [m.group(1) for i, x in enumerate(lines) if i > start for m in [re.match(r"([A-Za-z_]\w*)\(\)\s*\{", x)] if m
                and re.search(r"(^\s*|[;&|(!]\s*|\bif\s+)%s(\s|$|\))" % m.group(1), block, re.M)]
        self.assertEqual(late, [], "bash runs top to bottom: a resume would stop on 'command not found'")

    def test_a_mail_lane_is_refused(self):
        self.assertEqual(self.why(name="acme-mail"), "a mail lane")
        self.assertEqual(self.why("Draft a reply to the landlord's email.\n"), "a mail lane")
        self.assertEqual(self.why("# Absorb lane: inbox\nSort it.\n"), "a mail lane")
        for text in ("Check my email for the invoice.", "Send an email to the vendor with the numbers.", "Triage the inbox."):
            self.assertEqual(self.why(text), "a mail lane", text)
        self.assertIsNone(self.why("Fix the typo. Do not send any email."))

    def test_client_work_that_mentions_a_secret_is_refused(self):
        client = self.folder("repos/some-client")
        tree = self.folder("repos/.worktrees/some-client--fix")
        text = "Rotate the Stripe API key.\n"
        for folder in (client, tree):
            self.assertIn("secret", self.why(text, folder=folder), folder)
            self.assertIsNone(self.why("Fix a typo.\n", folder=folder), folder)
        self.assertIn("secret", self.why("Check some-client's service role setting.\n"))
        self.assertIsNone(self.why(text), "a secret in his own repo is not client-secret work")

    def test_a_secret_written_as_a_variable_name_is_refused(self):
        client = self.folder("repos/some-client")
        for name in ("STRIPE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "RESEND_TOKEN", "DB_PASSWORD"):
            self.assertIn("touches a secret", str(self.why("Set %s in Vercel.\n" % name, folder=client)), name)
        self.assertIsNone(self.why("Fix the tokenizer and the secretary page.\n", folder=client))

    def test_no_client_list_is_a_refusal(self):
        os.remove(os.path.join(self.h, "repos/hub/client-repos.txt"))
        self.assertIn("client-repos.txt", self.why())

    def test_no_cap_is_a_refusal(self):
        os.remove(cs.cap_path(self.h))
        self.assertIn("no daily cap is set", self.why())
        self.put(".config/afa/console-daily-cap", "0\n")
        self.assertIn("no daily cap is set", self.why())

    def test_spend_at_or_over_the_cap_is_a_refusal(self):
        self.put(".config/afa/console-daily-cap", "1\n")
        self.spend(76000)                       # estimate $0.76, a bill of about $0.99
        self.assertIsNone(self.why())
        self.spend(77000)                       # estimate $0.77, a bill of about $1.00
        self.assertIn("has reached the $1.00 cap", self.why())

    def test_yesterdays_spend_does_not_count_against_today(self):
        self.put(".config/afa/console-daily-cap", "1\n")
        self.spend(900000, ts="2026-12-21T20:00:00.000Z")
        self.assertIsNone(self.why())

    def test_spend_that_cannot_be_read_is_a_refusal(self):
        shutil.rmtree(os.path.join(self.h, ".claude"))
        self.assertIn("cannot tell today's Console spend", self.why())

    def test_a_prompt_that_cannot_be_read_is_a_refusal(self):
        self.assertEqual(cg.lane_reason("job", self.work, [os.path.join(self.h, "no.md")], self.h, NOW), "the prompt cannot be read")
        self.assertEqual(cg.lane_reason("job", self.work, [], self.h, NOW), "the prompt cannot be read")

    def test_every_prompt_file_is_checked(self):
        files = [self.put("note.md", "Carry on.\n"), self.put("mission.md", "Fix the co-op page.\n")]
        self.assertIn("co-op", cg.lane_reason("job", self.work, files, self.h, NOW))

    def cli(self, *args):
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], env={"HOME": self.h, "PATH": os.environ["PATH"]},
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout

    def test_the_command_line_exits_0_to_allow_and_1_with_the_reason(self):
        ok, mission = self.put("a.md", "Count lines.\n"), self.put("b.md", "Fix the co-op page.\n")
        self.assertEqual(self.cli("start", "--name", "job", "--dir", self.work, "--prompt", ok), (0, ""))
        code, out = self.cli("start", "--name", "job", "--dir", self.work, "--prompt", ok, "--prompt", mission)
        self.assertEqual(code, 1)
        self.assertIn("co-op", out)
        self.assertEqual(self.cli("cap"), (0, ""))
        os.remove(cs.cap_path(self.h))
        code, out = self.cli("cap")
        self.assertEqual(code, 1)
        self.assertIn("no daily cap is set", out)

    def sleeper(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_two_starts_cannot_be_handed_more_than_the_cap(self):
        one, two = self.sleeper(), self.sleeper()
        code, out = self.cli("grant", "--pid", str(one.pid))
        self.assertEqual((code, out), (0, "7.69\n"))         # $10 cap / 1.3, rounded down
        code, out = self.cli("grant", "--pid", str(two.pid))
        self.assertEqual(code, 1, out)
        self.assertIn("held by a running start", out)
        self.assertIn("held by a running start", str(self.why()))
        self.assertEqual(self.cli("cap")[0], 1)
        one.kill()
        one.wait()                                          # a session that ended gives its hold back
        self.assertIsNone(self.why())
        self.assertEqual(self.cli("grant", "--pid", str(two.pid)), (0, "7.69\n"))

    def test_a_holds_file_that_cannot_be_read_is_a_refusal(self):
        self.put(".claude/state/console-budget-holds.json", "not json\n")
        self.assertIn("cannot tell", str(self.why()))
        code, out = self.cli("grant", "--pid", str(os.getpid()))
        self.assertEqual(code, 1)
        self.assertIn("cannot tell", out)

    def test_a_headless_start_is_given_a_dollar_limit(self):
        worker = os.path.join(os.path.dirname(SCRIPT), "console_worker.sh")
        os.chmod(self.put(".config/anthropic/worker-key", "not-a-real-key\n"), 0o600)
        os.chmod(self.put("bin/claude", "#!/bin/sh\nprintf '%s ' \"$@\"\n"), 0o755)
        env = {"HOME": self.h, "PATH": os.path.join(self.h, "bin") + os.pathsep + os.environ["PATH"]}

        def run(*args):
            r = subprocess.run(["bash", worker, "--inner", self.work, *args], env=env, capture_output=True, text=True, timeout=60)
            return r.returncode, r.stdout + r.stderr

        def on_a_terminal(*args):
            master, slave = os.openpty()
            try:
                subprocess.run(["bash", worker, "--inner", self.work, *args], env=env, stdin=slave, stdout=slave, stderr=slave,
                               check=True, timeout=60)
                return os.read(master, 4096).decode()
            finally:
                os.close(slave)
                os.close(master)

        self.assertEqual(on_a_terminal("Count."), "Count. ", "an interactive session has no limit to give")
        self.assertEqual(on_a_terminal("--permission-mode", "plan"), "--permission-mode plan ")
        for flag in ("-p", "--print", "-vcp"):
            self.assertEqual(on_a_terminal(flag, "Count."), "--max-budget-usd 7.69 %s Count. " % flag)
        self.assertEqual(run("Count."), (0, "--max-budget-usd 7.69 Count. "), "output into a pipe is a headless run")
        for own in (("-p", "--max-budget-usd", "500", "x"), ("-p", "--max-budget-usd=500", "x")):
            code, out = run(*own)
            self.assertEqual(code, 1, own)
            self.assertIn("not starting on the Console key", out)

    def test_running_the_worker_by_hand_meets_the_same_folder_and_wording_rules(self):
        worker = os.path.join(os.path.dirname(SCRIPT), "console_worker.sh")
        os.chmod(self.put(".config/anthropic/worker-key", "not-a-real-key\n"), 0o600)
        os.chmod(self.put("bin/claude", "#!/bin/sh\necho STARTED\n"), 0o755)
        coop = self.folder("repos/CD/cd-hubzilla")
        env = {"HOME": self.h, "PATH": os.path.join(self.h, "bin") + os.pathsep + os.environ["PATH"]}

        def run(*args):
            r = subprocess.run(["bash", worker, *args], env=env, capture_output=True, text=True, timeout=60)
            return r.returncode, r.stdout + r.stderr

        self.assertEqual(run(self.work, "Count the lines."), (0, "STARTED\n"))
        self.assertEqual(run("--inner", self.work, "Count the lines."), (0, "STARTED\n"))
        for args in ((coop,), ("--inner", coop), (self.work, "--add-dir", coop), (self.work, "Check my email for the invoice.")):
            code, out = run(*args)
            self.assertEqual(code, 1, args)
            self.assertIn("not starting on the Console key", out)
            self.assertNotIn("STARTED", out)


if __name__ == "__main__":
    unittest.main()

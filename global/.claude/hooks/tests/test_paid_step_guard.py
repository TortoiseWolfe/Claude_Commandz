"""paid-step-guard: a paid step stops at the amount in the client's own words, with a stand-in for aws.

The paid commands are built from pieces so that running this file is not itself read as a paid step.
Every run has its own HOME, so no real record or config is touched and nothing is ever billed.
"""
import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / "paid-step-guard.py"
OPEN = "aws " + "ssm start-" + "session --target mi-0123456789abcdef0"
SEND = "aws " + "ssm send-" + "command --instance-ids mi-0123456789abcdef0"
COST = "aws " + "ce get-" + "cost-and-usage"


class PaidStep(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.work = self.home / "client-repo"
        self.work.mkdir()
        self.calls = self.home / "calls.log"
        self.put("bin/aws", f'#!/bin/sh\necho "$@" >>"{self.calls}"\n')
        self.record = self.home / "yes.json"
        self.config({"accounts": [{"name": "a client", "markers": ["client-repo"], "record": "~/yes.json"}],
                     "own": ["my-own-profile"], "books_itself": ["paid.sh"]})
        self.yes()
        self.answers = self.home / ".config/afa/paid-free-way.json"
        self.answer("a client", False)  # the tests about money start with the free-way question answered

    def answer(self, account, free, why="looked, nothing free does this"):
        kinds = ("ssm:start-session", "ssm:send-command", "ce")
        self.answers.write_text(json.dumps({account: {k: {"free": free, "why": why} for k in kinds}}))

    def put(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def config(self, value):
        self.put(".config/afa/paid-guard.json", json.dumps(value))

    def yes(self, **changes):
        record = {"from": "client", "words": "Yes, up to 15 cents.", "date": "1 Jan", "place": "email",
                  "allowed_usd": 0.15, "used_usd": 0, "uses": []}
        record.update(changes)
        self.record.write_text(json.dumps({k: v for k, v in record.items() if v is not None}))

    def run_step(self, command, cwd=None, tool="Bash"):
        """What a session does: ask the hook, and run the command only if it says yes."""
        env = {"HOME": str(self.home), "PATH": f"{self.home / 'bin'}:/usr/bin:/bin"}
        payload = {"tool_name": tool, "cwd": str(cwd or self.work), "tool_input": {"command": command}}
        hook = subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(payload), env=env,
                              capture_output=True, text=True, timeout=30)
        self.said = hook.stderr
        if hook.returncode == 0 and tool == "Bash":
            subprocess.run(["bash", "-c", command], cwd=cwd or self.work, env=env, capture_output=True, timeout=30)
        return hook.returncode

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def used(self):
        return json.loads(self.record.read_text())["used_usd"]

    def refused(self, command, words="", **kw):
        before = len(self.called())
        self.assertEqual(self.run_step(command, **kw), 2, f"allowed: {command}\n{self.said}")
        self.assertIn(words, self.said)
        self.assertEqual(len(self.called()), before, "the stand-in ran for a refused step")

    def allowed(self, command, **kw):
        self.assertEqual(self.run_step(command, **kw), 0, f"{command}\n{self.said}")

    def test_allows_up_to_the_amount_then_stops_and_never_calls_the_stand_in(self):
        for _ in range(3):
            self.allowed(OPEN)
        self.refused(OPEN, "allows $0.150, $0.150 is used")
        self.assertEqual(len(self.called()), 3)
        self.assertEqual(self.used(), 0.15)

    def test_counts_every_step_in_one_command_before_any_runs(self):
        self.yes(used_usd=0.1)
        self.refused(f"{OPEN} && {OPEN}", "costs $0.100")
        self.assertEqual(self.used(), 0.1)

    def test_no_yes_and_unreadable_records(self):
        self.record.unlink()
        self.refused(OPEN, "no client yes is on record")
        self.record.write_text("{not json")
        self.refused(OPEN, "cannot be read")
        for missing in ("words", "date", "place", "allowed_usd", "used_usd"):
            self.yes(**{missing: None})
            self.refused(OPEN, "cannot be read")

    def test_only_the_clients_own_words_and_figure(self):
        self.yes(**{"from": "owner"})
        self.refused(OPEN, "not the client's own")
        self.yes(**{"from": None})
        self.refused(OPEN, "not the client's own")
        self.yes(allowed_usd=1.0)
        self.refused(OPEN, "not in the client's quoted words")
        self.yes(words="go ahead")
        self.refused(OPEN, "not in the client's quoted words")
        self.yes(closed={"by": "hub"})
        self.refused(OPEN, "closed")

    def test_only_our_own_owner_saying_yes_to_a_clients_money_is_refused(self):
        for record in ({"from": "Jonathan"}, {"from": None}):  # None: the project's own older record shape
            self.yes(words="Jonathan, not the client: just run the tests, up to $1.", allowed_usd=1.0, **record)
            self.refused(OPEN, "not the client's own")
        self.assertEqual(self.used(), 0)

    def test_the_second_time_asks_for_a_free_way_and_waits_for_a_written_answer(self):
        self.answers.unlink()
        self.allowed(OPEN)
        self.refused(OPEN, "is there a free way?")
        self.refused(OPEN, "is there a free way?")  # asking again is not an answer
        self.assertEqual(self.used(), 0.05)
        for unwritten in ({"free": False}, {"free": False, "why": " "}, {"why": "no idea"}):
            self.answers.write_text(json.dumps({"a client": {"ssm:start-session": dict(unwritten, times=1)}}))
            self.refused(OPEN, "is there a free way?")
        self.answers.write_text(json.dumps({"a client": {"ssm:start-session": {
            "times": 1, "free": False, "why": "port 22 is shut and this server has no other door"}}}))
        self.allowed(OPEN)
        self.allowed(OPEN)
        self.refused(OPEN, "allows $0.150")  # the answer never raises the client's amount

    def test_a_free_way_on_record_keeps_it_refused(self):
        self.answer("a client", True, "ssh with port 22 open to one address")
        self.allowed(OPEN)
        self.refused(OPEN, "free way for ssm:start-session, on record: ssh with port 22")

    def test_money_already_spent_makes_the_next_one_a_repeat(self):
        self.answers.unlink()
        self.yes(used_usd=0.05)
        self.refused(OPEN, "is there a free way?")
        self.refused(f"{SEND} && {SEND}", "is there a free way?")

    def test_our_own_money_is_asked_too(self):
        self.answers.unlink()
        mine = f"AWS_PROFILE=my-own-profile {COST}"
        self.allowed(mine, cwd=self.home)
        self.refused(mine, "is there a free way?", cwd=self.home)
        self.answer("own", False)
        self.allowed(mine, cwd=self.home)
        self.answers.write_text("{not json")
        self.refused(mine, "cannot be read", cwd=self.home)

    def test_config_missing_or_account_unknown(self):
        self.refused(OPEN, "matches no account", cwd=self.home)
        (self.home / ".config/afa/paid-guard.json").unlink()
        self.refused(OPEN, "missing or unreadable")

    def test_our_own_account_and_ec2_are_not_held(self):
        self.allowed(f"AWS_PROFILE=my-own-profile {COST}", cwd=self.home)
        self.allowed("aws " + "ssm start-" + "session --target i-0123456789abcdef0")
        self.assertEqual(self.used(), 0)

    def test_other_spellings_of_the_same_step(self):
        self.yes(used_usd=0.15)
        for command in (
            SEND, COST, f"cd . && timeout 60 {OPEN}", f"bash -c '{OPEN}'", f"x=$({SEND}); echo $x",
            f"flock -w 5 lock {OPEN}", f"nohup {OPEN} &", f"bash <<'EOF'\n{OPEN}\nEOF",
            "python3 - <<'EOF'\nboto3.client('x').send_" + "command(a=1)\nEOF",
            "docker run --rm img aws " + "ssm start-" + "session --target mi-0a",
            f"ssh host '{COST}'", 'T=mi-0123456789abcdef0; aws --region r ' + "ssm start-" + 'session --target "$T"',
        ):
            with self.subTest(command=command):
                self.refused(command)
        self.refused(OPEN, tool="PowerShell")

    def test_scripts_are_read_through(self):
        self.yes(used_usd=0.15)
        self.put("client-repo/s/session.sh", f'#!/bin/sh\ncase $1 in open) {OPEN};; esac\n')
        self.put("client-repo/lane.sh", '#!/bin/sh\nS=s/session.sh\n"$S" open\n')
        for command in ("bash s/session.sh open", "./s/session.sh ssh dir", "S=s/session.sh; d=$($S open)",
                        "bash lane.sh", "timeout 60 bash lane.sh"):
            with self.subTest(command=command):
                self.refused(command)
        self.allowed("bash s/session.sh close dir")

    def test_a_script_is_found_however_the_command_gets_to_it(self):
        self.yes(used_usd=0.15)
        self.put("client-repo/s/session.sh", f'#!/bin/sh\ncase $1 in open) {OPEN};; esac\n')
        self.put("client-repo/s/put.sh", '#!/bin/sh\nW=${W:-$HOME/client-repo/s}\nd=$("$W/session.sh" open | tail -1)\n'
                                         '"$W/session.sh" ssh "$d" ls\n')
        for command in (
            'flock -w 5 lock -c "bash s/session.sh open"',
            "cd s && d=$(./session.sh open)",
            f"A={self.work}/s; (cd $A && timeout 60 bash put.sh >put.log 2>&1)",
            "bash s/put.sh",
            "S=${S:-s/session.sh}; $S open",
        ):
            with self.subTest(command=command):
                self.refused(command, cwd=self.work)

    def test_lines_that_append_to_themselves_do_not_hang_it(self):
        grow = "if false; then\n" + 'list="$list $list $list"\n' * 40 + "fi\n"  # read by the hook, skipped by bash
        self.put("client-repo/grow.sh", "#!/bin/sh\n" + grow)
        self.allowed("bash grow.sh")
        self.allowed(grow)
        self.yes(used_usd=0.15)
        self.refused(grow + OPEN)

    def test_a_script_that_counts_itself_is_checked_and_not_counted_twice(self):
        self.put("client-repo/s/session.sh", f'#!/bin/sh\n# uses paid.sh\nPAID=./paid.sh\n{OPEN}\n')
        self.allowed("bash s/session.sh open")
        self.assertEqual(self.used(), 0)
        self.yes(used_usd=0.15)
        self.refused("bash s/session.sh open")
        self.allowed("bash s/session.sh ssh dir")

    def test_a_loop_cannot_be_counted(self):
        self.refused(f"for n in 1 2 3 4 5; do {OPEN}; done", "loop")

    def test_talking_about_a_paid_step_is_free(self):
        self.yes(used_usd=0.15)
        for command in (f'echo "{OPEN}"', f"grep -rn '{COST}' .", f'git commit -q -m "{SEND}"',
                        "aws " + "lightsail get-instances", "aws " + "ssm describe-sessions --state Active",
                        f"cat > note.txt <<'EOF'\n{OPEN}\nEOF"):
            with self.subTest(command=command):
                self.allowed(command)
        self.assertEqual(self.used(), 0.15)

    def refused_each(self, *commands, **kw):
        """With nothing left of the client's yes, every one of these must be refused."""
        self.yes(used_usd=0.15)
        for command in commands:
            with self.subTest(command=command):
                self.refused(command, **kw)

    def test_a_script_run_twice_in_one_command_is_counted_twice(self):
        self.put("client-repo/s.sh", f"#!/bin/sh\n{OPEN}\n")
        self.yes(used_usd=0.1)
        self.refused("bash s.sh; bash s.sh", "costs $0.100")
        self.assertEqual(self.used(), 0.1)

    def test_anything_broken_after_a_paid_step_is_found_refuses(self):
        self.record.write_text(json.dumps({"from": "client", "words": "up to 15 cents", "date": "1 Jan",
                                           "place": "email", "allowed_usd": 0.15, "used_usd": 0, "uses": None}))
        self.refused(OPEN, "cannot be read")
        self.put("client-repo/s.sh", f"#!/bin/sh\n{OPEN}\n")
        self.yes()
        account = {"name": "a client", "markers": ["client-repo"], "record": "~/yes.json"}
        for value in ({"accounts": [{k: v for k, v in account.items() if k != "record"}]},
                      {"accounts": [{k: v for k, v in account.items() if k != "markers"}]},
                      {"accounts": [account], "prices": {"ssm:start-session": "five"}}):
            self.config(value)
            with self.subTest(config=value):
                self.refused("bash s.sh", "could not be checked")
        self.config({"accounts": [account]})
        (self.home / "yes.json.lock").unlink(missing_ok=True)
        (self.home / "yes.json.lock").mkdir()  # the record cannot be locked
        self.refused("bash s.sh", "could not be checked")

    def test_the_account_is_known_from_what_the_script_says(self):
        self.put("tools/x.sh", f"#!/bin/sh\nexport AWS_PROFILE=client-repo\n{OPEN}\n")
        self.yes(used_usd=0.15)
        self.refused("bash tools/x.sh", "allows $0.150", cwd=self.home)

    def test_options_redirects_and_remote_words(self):
        start, cost = "start-" + "session", "get-" + "cost-and-usage"
        self.refused_each(
            f"aws ssm --region us-east-2 {start} --target mi-0a", f"aws ce --output json {cost}",
            f"ssh host aws ssm send-" + "command --instance-ids mi-0a > out.txt", f"ssh host '{OPEN}' 2>/dev/null",
            f"bash -c 'aws ssm --region=x {start} --target mi-0a'")

    def test_code_fed_to_an_interpreter(self):
        self.put("client-repo/s.sh", f"#!/bin/sh\n{OPEN}\n")
        self.refused_each(
            "python3 - <<'EOF' | tail -1\nc.send_" + "command(a=1)\nEOF", f"bash <<'EOF' || true\n{OPEN}\nEOF",
            f"cat <<'EOF' | sh\n{OPEN}\nEOF", f"echo '{OPEN}' | sh", f"bash <<<'{OPEN}'", "bash < s.sh",
            "cat s.sh | bash", 'echo "bash s.sh" | sh', "bash -s < s.sh 2>&1")

    def test_interpreter_options_do_not_hide_the_script(self):
        self.put("client-repo/x.sh", f"#!/bin/sh\n{OPEN}\n")
        self.put("client-repo/x.mjs", "await c.send(new SendCommand" + "Command({}))\n")
        self.put("client-repo/x.py", "c.start_" + "session()\n")
        self.put("client-repo/.env", "A=1\n")
        self.refused_each("bash x.sh open -n 3", "bash -euo pipefail x.sh", "node --env-file .env x.mjs",
                          "python3.12 x.py", "python3 -u x.py", "bash x.sh < x.py")
        self.allowed("bash -n x.sh")
        self.allowed("node --check x.mjs")

    def test_substitutions_wherever_bash_runs_them(self):
        self.refused_each(
            f'echo "id `{OPEN}`"', f'x="$(echo \')\'; {OPEN})"', f'x="$(echo ")" && {OPEN})"',
            f"cat > n.txt <<EOF\nat $({OPEN})\nEOF")
        self.allowed(f"cat > n.txt <<'EOF'\nat $({OPEN})\nEOF")
        self.allowed(f'echo "use \\`{OPEN}\\` or \\$({OPEN})"')

    def test_find_watch_parallel_and_functions(self):
        self.refused_each(
            f"find . -maxdepth 0 -exec {OPEN} ;", f"watch -n 5 {COST}", f"parallel {SEND} ::: a",
            f"echo a | xargs -n 1 {SEND}", f"f(){{ {OPEN}; }}; f; f", f"function f {{\n{OPEN}\n}}\nf")
        self.yes()
        self.refused(f"f() {{ {OPEN}; }}; f; f", "cannot be counted")

    def test_scripts_inside_docker_are_read(self):
        self.put("client-repo/s/paid.py", "c.start_" + "session()\n")
        self.refused_each(
            'docker run --rm -v "$PWD:/w" -w /w python:3.12-slim python s/paid.py',
            "docker run --rm -v $(pwd)/s:/app img python3 /app/paid.py",
            "docker compose run --rm tools python3 s/paid.py",
            f"docker run --rm img bash -c '{OPEN}'")

    def test_powershell_and_the_wrapper_through_a_shell(self):
        self.put("client-repo/s/x.ps1", f"{OPEN}\n")
        self.put("client-repo/aws.sh", '#!/bin/sh\nexec aws "$@"\n')
        start = "start-" + "session"
        self.refused_each("powershell.exe -File s/x.ps1", f"bash aws.sh ssm {start} --target mi-0a",
                          f"./aws.sh ssm {start} --target mi-0a")
        for command in ("powershell.exe -File s\\x.ps1", "& .\\s\\x.ps1"):
            with self.subTest(command=command):
                self.refused(command, tool="PowerShell")

    def test_only_a_script_that_counts_itself_is_free_on_status_or_watch(self):
        self.put("client-repo/x.sh", f"#!/bin/sh\n{OPEN}\n")
        self.put("client-repo/me.sh", f"#!/bin/sh\nPAID=./paid.sh\n{OPEN}\n")
        self.refused_each("bash x.sh status", "bash x.sh watch")
        self.allowed("bash me.sh status")
        self.allowed("bash me.sh watch")

    def test_each_kind_of_paid_call_in_a_script_is_counted(self):
        self.answers.unlink()
        self.put("client-repo/all.sh", f"#!/bin/sh\n{OPEN}\n{SEND}\n{SEND}\n{COST}\n")
        self.allowed("bash all.sh")
        self.assertEqual(self.used(), 0.062)

    def test_the_library_spellings_of_a_cost_question(self):
        self.refused_each(*(f"python3 -c 'c.{name}()'" for name in ("get_" + "cost_forecast",
                          "get_" + "dimension_values", "get_" + "cost_and_usage_with_resources")),
                          "node -e 'new GetCost" + "ForecastCommand({})'", "bash -c 'aws ce " + "get-tags'")

    def test_help_buys_nothing(self):
        self.yes(used_usd=0.15)
        self.allowed("aws " + "ce get-" + "cost-and-usage help")

    def test_a_very_long_line_does_not_stall_it(self):
        self.put("client-repo/big.sh", "#!/bin/sh\nh=" + "a1" * 150_000 + "\n: " + "b/" * 1900 + "\n")
        self.yes(used_usd=0.15)
        self.allowed("bash big.sh")
        self.refused(f"bash big.sh; {OPEN}")

    def test_a_slow_log_cannot_turn_a_refusal_into_a_pass(self):
        for name in ("paid-step-guard.py", "docker-first-guard.py"):
            self.put(f"slow/{name}", (HOOK.parent / name).read_text())
        self.put("slow/guard_log.py", "import time\ndef record_hook(*a):\n    time.sleep(60)\n")
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin"}
        payload = {"tool_name": "Bash", "cwd": str(self.home), "tool_input": {"command": OPEN}}
        hook = subprocess.run([sys.executable, "-I", str(self.home / "slow/paid-step-guard.py")],
                              input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=8)
        self.assertEqual(hook.returncode, 2)
        self.assertIn("matches no account", hook.stderr)

    def test_python_code_given_to_docker_is_read(self):
        code = "boto3.client('ce').get_" + "cost_and_usage()"
        self.refused_each(
            f'docker run --rm img python -c "{code}"', f'docker exec c python3 -c "{code}"',
            f'docker run --rm python python -c "{code}"', f'docker run --rm node:20 node -e "new GetCost' +
            'ForecastCommand({})"', f"docker run --rm --entrypoint bash img -c '{OPEN}'")

    def test_what_follows_a_wrapper_is_read(self):
        self.put("tools/heavy.sh", '#!/bin/sh\nshift 2\nexec "$@"\n')
        self.refused_each(
            "../tools/heavy.sh --light -- docker run --rm amazon/aws-cli ce get-" + "cost-and-usage",
            f"bash ../tools/heavy.sh --light -- {OPEN}")

    def test_a_loop_inside_quotes_is_still_a_loop(self):
        for command in (f"bash -c 'while true; do {COST}; sleep 60; done'",
                        f"ssh host 'for i in 1 2 3; do {COST}; done'",
                        f'docker run --rm img sh -c "until false; do {COST}; done"',
                        f"bash -c 'f() {{ {COST}; }}; f; f'",
                        f"""timeout 30 bash -c 'until [ "$({COST})" != "" ]; do sleep 5; done'""",
                        f"""bash -c 'while [ "$n" -lt 50 ]; do {COST}; done'""",
                        f"""bash -c 'while [ "$n" -lt 50 ]\ndo {COST}; done'"""):
            with self.subTest(command=command):
                self.refused(command, "cannot be counted")
        self.assertEqual(self.used(), 0)

    def test_a_mounted_script_run_by_its_own_name_is_read(self):
        self.put("client-repo/s/session.sh", f"#!/bin/sh\n{OPEN}\n")
        self.refused_each(
            'docker run --rm -v "$PWD":/w -w /w img ./s/session.sh open',
            f"docker run --rm --mount type=bind,source={self.work},target=/w img /w/s/session.sh open")
        self.allowed("docker run --rm img cat ./s/session.sh")

    def test_dockers_own_options_are_not_taken_for_the_program(self):
        self.put("client-repo/s/session.sh", f"#!/bin/sh\n{OPEN}\n")
        self.refused_each(
            f"docker exec -u node c sh -c '{OPEN}'",
            f"docker compose exec -u node app bash -c '{OPEN}'",
            f"docker run --rm -w /app/node img sh -c '{OPEN}'",
            f"docker run --rm -itu node img gosu app bash -c '{OPEN}'",
            f"docker exec c gosu node bash -c '{OPEN}'",
            f"docker run --rm -u $(id -u):$(id -g) img bash -c '{OPEN}'",
            f"x=$(date; {OPEN})", f"x=$(date && {OPEN})",
            'docker run --rm -v "$PWD":/code -w /code img ./s/session.sh open',
            'docker run --name test --rm -v "$PWD":/w -w /w img ./s/session.sh open',
            'docker compose run --rm -v "$PWD":/w -w /w test ./s/session.sh open',
            'docker-compose run --rm -v "$PWD":/w -w /w tools bash s/session.sh open',
            'docker run --rm -v "$PWD":/w img sh -c "cd /w && bash s/session.sh open"',
            f'docker run --rm --entrypoint python img -c "new GetCost' + 'ForecastCommand({})"',
            'docker run --rm -v "$PWD":/w -w /w --entrypoint /w/s/session.sh img open')

    def test_checking_a_script_in_docker_does_not_run_it(self):
        self.put("client-repo/s/session.sh", f"#!/bin/sh\n{OPEN}\n")
        self.put("client-repo/tests/test_cost.py", f"STEP = '{OPEN}'\n")
        for command in ('docker run --rm -v "$PWD":/mnt koalaman/shellcheck:stable s/session.sh',
                        'docker run --rm -v "$PWD":/w -w /w img pytest tests/test_cost.py',
                        'docker run --rm -v "$PWD":/w -w /w img chmod +x s/session.sh',
                        'docker run --rm -v "$PWD":/w -w /w img bash -n s/session.sh'):
            with self.subTest(command=command):
                self.allowed(command)
        self.assertEqual(self.used(), 0)

    def test_the_word_for_in_a_quoted_note_is_not_a_loop(self):
        self.answer("client", False)
        self.yes(allowed_usd=0.15)
        self.allowed('aws ssm send-' + 'command --comment "for the client" --document-name d')

    def test_a_script_sent_over_ssh_or_to_a_shell_with_arguments(self):
        self.put("client-repo/s/session.sh", f"#!/bin/sh\n{OPEN}\n")
        self.refused_each(
            "ssh host 'bash -s' < s/session.sh", "ssh -i k host 'bash -s' 2>&1 < s/session.sh",
            "cat s/session.sh | ssh host sh", "cat s/session.sh | bash -s open", "bash -s open < s/session.sh",
            "if ssh host 'bash -s' < s/session.sh; then :; fi",
            "timeout 60 ssh host 'bash -s' <<<'" + OPEN + "'")
        self.allowed("ssh host uptime < /dev/null")
        self.allowed("true || ssh host uptime")

    def test_other_kinds_of_script_named_by_a_script_are_followed(self):
        self.put("client-repo/cost.js", "new GetCost" + "ForecastCommand({})\n")
        self.put("client-repo/run.sh", "#!/bin/sh\nnode cost.js\n")
        self.refused_each("bash run.sh")


if __name__ == "__main__":
    unittest.main()

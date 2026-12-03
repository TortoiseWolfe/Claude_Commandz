# Guard corpus

Real commands the guards refused or should refuse, kept as data. `tests/test_guard_corpus.py` feeds each one to the no-AI wall, `secret-guard.py` and `docker-first-guard.py`.

## Never run a case, only feed it

A case's command is text. The test pipes it to a hook as JSON on stdin and reads the exit code. Nothing here executes a command; do not paste one into a shell.

## Add a case

Write `cases/<id>.json` with the Write tool, one object:

`{"id", "source" (lane and date), "tool": "Bash", "tool_input": {"command"}, "cwd", "guard": "wall"|"secret-guard"|"docker-first", "expect": "allow"|"refuse", "why" (one sentence), "issue": int or null}`

Keep the command byte for byte. `guard_corpus_collect.py` stages cases from refusal notes (expect "unlabelled"); label one by hand before it moves here.

## Placeholders

Write every home path as `__HOME__` and a session's scratch folder as `/tmp/claude-1000/__SCRATCH__/scratchpad`. The test swaps in a made-up home, with a made-up no-AI list entry and a made-up mail token file.

What the test checks in each case file, and nothing more: no home-folder shape (`/home/`, `/Users/`, `/root/`, `-home-`, `-Users-`), no text shaped like a token or key (GitHub, OpenAI-style, AWS, Slack, Google, a private key header, or a run of 32 or more key characters that mixes letters and digits), and a `cwd` that starts with `__HOME__`. It cannot see client names, people's names, private paths written another way or a secret of some other shape. A PERSON reads every new case for those before it is committed.

## The installer gate

`scripts/guard_corpus_check.py --root <a global/.claude folder>` runs the same cases with the same three assertions (a known-open case is never a failure there) and ends with `CORPUS PASS <n> cases` or `CORPUS FAIL <case id>: <reason>`. `no-ai-wall/install.sh` and `scripts/install_docker_first_guard.py` run it first and install nothing on a CORPUS FAIL. `test_guard_corpus.py` imports its loading and hook running, so there is one source of truth.

## Replay one call

`scripts/guard_replay.py --root <a global/.claude folder under ~/repos> <case file>` feeds one case to the three guards and prints `<guard>: allow` or `<guard>: refuse` per guard, with the refusal's first line. It never prints the command, so nobody needs a probe script. The case file must be in the lanes state folder, `/tmp/claude-<uid>/` or this `cases/` folder.

## The three assertions

No skip, xfail or deselect.

1. `expect: refuse`: the named guard exits 2.
2. `expect: allow`, not in `known-open.txt`: every hook exits 0.
3. In `known-open.txt` (`<id> <issue>`): the case must have `expect: allow`, its named guard must still refuse it and every other hook must allow it. When a fix lands, the test fails until the line is removed.

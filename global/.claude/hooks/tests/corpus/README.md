# Guard corpus

Real commands the guards refused or should refuse, kept as data. `tests/test_guard_corpus.py` feeds each one to the no-AI wall, `secret-guard.py` and `docker-first-guard.py`.

## Never run a case, only feed it

A case's command is text. The test pipes it to a hook as JSON on stdin and reads the exit code. Nothing here executes a command; do not paste one into a shell.

## Add a case

Write `cases/<id>.json` with the Write tool, one object:

`{"id", "source" (lane and date), "tool": "Bash", "tool_input": {"command"}, "cwd", "guard": "wall"|"secret-guard"|"docker-first", "expect": "allow"|"refuse", "why" (one sentence), "issue": int or null}`

Keep the command byte for byte. `guard_corpus_collect.py` stages cases from refusal notes (expect "unlabelled"); label one by hand before it moves here.

## Placeholders

Write every home path as `__HOME__`. The test swaps in a made-up home, with a made-up no-AI list entry and a made-up mail token file. A case never holds a real home, a real secret or a client name (the test checks).

## The three assertions

No skip, xfail or deselect.

1. `expect: refuse`: the named guard exits 2.
2. `expect: allow`, not in `known-open.txt`: every hook exits 0.
3. In `known-open.txt` (`<id> <issue>`): the case must have `expect: allow` and at least one hook must still refuse it. When a fix lands, the test fails until the line is removed.

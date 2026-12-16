#!/usr/bin/env python3
"""A suite run leaves nothing in the temp folder.

20 Oct 2026, about 3:30 AM: the disk ran out of inodes. /tmp held 3.1 million folders the tests had made and never removed (889
per suite run, 16,633 files), multiplied by the mutant runners. This test runs the whole suite with the temp folder pointed at an
empty one and fails, naming what was left, if anything is still there afterwards. The inner run skips this test.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
INNER = "TMP_LEAK_INNER"


OWN_JOB = "TMP_LEAK_OWN_JOB"
PART = "TMP_LEAK_PART"
WORKFLOW = HERE.parents[3] / ".github" / "workflows" / "scripts-tests.yml"


def slice_of(files, spec):
    """Slice I of N ("I/N", I from 0) of a sorted list: every N-th file starting at I. None for no spec; a bad spec raises, so a typo
    in the workflow stops the job and is never read as "no files"."""
    if not spec:
        return None
    sys.path.insert(0, str(HERE.parents[3] / ".github" / "scripts"))
    try:
        import ci_test_coverage
    finally:
        sys.path.pop(0)
    part = ci_test_coverage.part_of(sorted(files), spec)
    if part is None:
        raise ValueError("%s wants I/N with I from 0 to N-1, got %r" % (PART, spec))
    return part


def job_text(workflow, name):
    """The lines of one job of the workflow file: from its two-space key to the next key at that level."""
    out, inside = [], False
    for line in workflow.splitlines():
        if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":") and not line.lstrip().startswith("#"):
            inside = line.strip() == name + ":"
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


@unittest.skipIf(os.environ.get(INNER), "the inner run of the leak test")
class NothingLeftInTmp(unittest.TestCase):
    def test_a_whole_suite_run_leaves_the_temp_folder_empty(self):
        if os.environ.get(OWN_JOB) and os.environ.get("GITHUB_ACTIONS") == "true":
            # The suite job of the CI workflow does not repeat the whole suite (394 of its 1100 seconds, 5 Dec 2026, PR 510 cancelled at the 20-minute
            # limit). It sets OWN_JOB, and this test then proves the job "pytest-leak" exists, runs this test without the flag, and is required by "pytest".
            workflow = WORKFLOW.read_text(encoding="utf-8")
            leak = job_text(workflow, "pytest-leak")
            self.assertIn("tests/test_no_tmp_leak.py", leak, "no job named pytest-leak runs this test")
            self.assertNotIn(OWN_JOB, leak, "the leak job must run the whole-suite check, so it must not set " + OWN_JOB)
            required = job_text(workflow, "pytest")
            self.assertRegex(required, r"needs:\s*\[[^\]]*pytest-leak", "the required job pytest does not wait for pytest-leak")
            self.assertIn("always()", required)
            return
        box = tempfile.mkdtemp(prefix="leakcheck-")
        try:
            # The inner run gets no runner paths: a test in it must never touch the runner's own temp folder or summary file.
            env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_STEP_SUMMARY", "RUNNER_TEMP")}
            env.update(TMPDIR=box, **{INNER: "1"})
            # With TMP_LEAK_PART="I/N" the inner run takes only that slice of the test files (the CI job pytest-leak runs one slice per
            # runner: the whole suite in one run took 10 to 15 minutes against this 900-second limit, issue 332). Without it: the whole folder.
            part = slice_of([str(f) for f in HERE.glob("test_*.py")], os.environ.get(PART))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--durations=12"] + (part if part is not None else [str(HERE)]), cwd=HERE.parent,
                               env=env, capture_output=True, text=True, timeout=900)
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                # The slowest tests of this slice go on the run's summary page, so an uneven cut shows without a second run (issue 332).
                slow = [x for x in r.stdout.splitlines() if " call " in x or " setup " in x][:12]
                text = "Leak slice %s slowest tests:\n```\n%s\n```\n" % (os.environ.get(PART, "whole"), "\n".join(slow))
                try:
                    with open(summary, "a", encoding="utf-8") as fh:
                        fh.write(text)
                except OSError:
                    print(text)  # the summary page is a convenience: never fail the leak check over it
            self.assertIn(" passed", r.stdout, r.stdout[-2000:] + r.stderr[-2000:])
            left = sorted(os.listdir(box))
            shapes = ["%s: %s" % (n, ", ".join(sorted(os.listdir(os.path.join(box, n)))[:5]) if os.path.isdir(os.path.join(box, n)) else "file")
                      for n in left[:10]]
            self.assertEqual(len(left), 0, "a suite run left %d entries in the temp folder; make them with tmpdirs.fresh_dir(self):\n%s"
                             % (len(left), "\n".join(shapes)))
        finally:
            shutil.rmtree(box, ignore_errors=True)


class LeakJobIsSliced(unittest.TestCase):
    """The leak job cuts the suite into slices (issue 332: the whole suite in one run took 10 to 15 minutes against a 900-second limit)."""

    def test_the_slices_together_are_the_whole_list_and_share_no_file(self):
        files = ["f%02d.py" % i for i in range(23)]
        for n in (1, 2, 4, 5):
            flat = [f for i in range(n) for f in slice_of(files, "%d/%d" % (i, n))]
            self.assertEqual(sorted(flat), files, n)
        self.assertIsNone(slice_of(files, None))
        self.assertIsNone(slice_of(files, ""))

    def test_a_bad_slice_stops_the_run_rather_than_running_no_files(self):
        for bad in ("4/4", "x", "1", "0/0", "-1/4"):
            with self.assertRaises(ValueError, msg=bad):
                slice_of(["a.py"], bad)

    def test_the_real_slices_cover_every_test_file(self):
        files = [str(f) for f in HERE.glob("test_*.py")]
        flat = [f for i in range(4) for f in slice_of(files, "%d/4" % i)]
        self.assertEqual(sorted(flat), sorted(files))

    def test_the_workflow_runs_every_slice_it_cuts(self):
        """The slice count sits in two places: the matrix list and the "/N" in the step. If only one changes, a slice never runs."""
        if not WORKFLOW.exists():
            self.skipTest("no workflow file in this checkout")
        leak = job_text(WORKFLOW.read_text(encoding="utf-8"), "pytest-leak")
        matrix = re.findall(r"^\s+leak_part: \[([0-9, ]+)\]\s*$", leak, re.M)
        cut = re.findall(r'TMP_LEAK_PART="\$LEAK_PART/(\d+)"', leak)
        self.assertEqual((len(matrix), len(cut)), (1, 1), (matrix, cut))
        self.assertEqual(sorted(int(x) for x in matrix[0].split(",")), list(range(int(cut[0]))))
        self.assertIn("LEAK_PART: ${{ matrix.leak_part }}", leak)
        self.assertNotIn(OWN_JOB, leak)


if __name__ == "__main__":
    unittest.main()

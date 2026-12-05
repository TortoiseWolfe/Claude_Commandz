#!/usr/bin/env python3
"""A suite run leaves nothing in the temp folder.

20 Oct 2026, about 3:30 AM: the disk ran out of inodes. /tmp held 3.1 million folders the tests had made and never removed (889
per suite run, 16,633 files), multiplied by the mutant runners. This test runs the whole suite with the temp folder pointed at an
empty one and fails, naming what was left, if anything is still there afterwards. The inner run skips this test.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
INNER = "TMP_LEAK_INNER"


OWN_JOB = "TMP_LEAK_OWN_JOB"
WORKFLOW = HERE.parents[3] / ".github" / "workflows" / "scripts-tests.yml"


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
            env = dict(os.environ, TMPDIR=box, **{INNER: "1"})
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(HERE)], cwd=HERE.parent,
                               env=env, capture_output=True, text=True, timeout=900)
            self.assertIn(" passed", r.stdout, r.stdout[-2000:] + r.stderr[-2000:])
            left = sorted(os.listdir(box))
            shapes = ["%s: %s" % (n, ", ".join(sorted(os.listdir(os.path.join(box, n)))[:5]) if os.path.isdir(os.path.join(box, n)) else "file")
                      for n in left[:10]]
            self.assertEqual(len(left), 0, "a suite run left %d entries in the temp folder; make them with tmpdirs.fresh_dir(self):\n%s"
                             % (len(left), "\n".join(shapes)))
        finally:
            shutil.rmtree(box, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

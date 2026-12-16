#!/usr/bin/env python3
"""Tests for pre-push visibility logic (is_public_github_repo function).

Tests the four fixed issues:
1. Case-insensitive comparison for gh visibility output (PRIVATE/PUBLIC vs private/public)
2. Strip .git suffix from repo path before calling gh
3. Cache keyed by owner/repo instead of remote name, don't cache failures
4. Print 'public' when git remote get-url fails (fail closed)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


# Extract just the is_public_github_repo function from pre-push
PRE_PUSH_PATH = Path("/home/TurtleWolfe/repos/.worktrees/Claude_Commandz--lane-push-guard-talk/git-hooks/pre-push")
PRE_PUSH_CONTENT = PRE_PUSH_PATH.read_text()

# Extract the function (lines 34-73 in the original)
FUNCTION_START = PRE_PUSH_CONTENT.find("is_public_github_repo() {")
FUNCTION_END = PRE_PUSH_CONTENT.find("}", FUNCTION_START) + 1
# Find the matching closing brace
brace_count = 0
actual_end = FUNCTION_START
for i, ch in enumerate(PRE_PUSH_CONTENT[FUNCTION_START:], FUNCTION_START):
    if ch == '{':
        brace_count += 1
    elif ch == '}':
        brace_count -= 1
        if brace_count == 0:
            actual_end = i + 1
            break

IS_PUBLIC_FUNCTION = PRE_PUSH_CONTENT[FUNCTION_START:actual_end]


class PrePushVisibilityTest(unittest.TestCase):
    """Test the is_public_github_repo function from pre-push hook."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workdir = Path(self.tmp.name) / "repo"
        self.workdir.mkdir()
        # Initialize a git repo
        subprocess.run(["git", "init"], cwd=self.workdir, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=self.workdir, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.workdir, capture_output=True)
        # Create a stub gh in a temp bin directory that we'll prepend to PATH
        self.bin_dir = Path(self.tmp.name) / "bin"
        self.bin_dir.mkdir()
        self.old_path = os.environ["PATH"]
        os.environ["PATH"] = str(self.bin_dir) + ":" + self.old_path
        self.addCleanup(lambda: os.environ.update({"PATH": self.old_path}))
        # Cache dir for pre-push
        self.cache_dir = Path(self.tmp.name) / "cache"
        self.cache_dir.mkdir()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.tmp.name
        self.addCleanup(lambda: os.environ.update({"HOME": self.old_home}) if self.old_home else os.environ.pop("HOME", None))

    def write_gh_stub(self, behavior_dict):
        """Write a gh stub that behaves according to the given behavior dict."""
        gh_path = self.bin_dir / "gh"
        behavior_file = self.bin_dir / "gh_behavior.json"
        with open(behavior_file, "w") as f:
            json.dump(behavior_dict, f)
        
        script = f'''#!/usr/bin/env python3
import sys
import json
import os

behavior_file = "{behavior_file}"
if os.path.exists(behavior_file):
    with open(behavior_file) as f:
        behavior = json.load(f)
else:
    behavior = {{}}

if "repo" in sys.argv and "view" in sys.argv:
    if "visibility" in behavior:
        print(behavior["visibility"])
        sys.exit(0)
    elif "error" in behavior:
        print("gh: " + behavior["error"], file=sys.stderr)
        sys.exit(1)
sys.exit(1)
'''
        gh_path.write_text(script)
        gh_path.chmod(0o755)

    def write_gh_stub_capture_and_return(self, behavior_dict):
        """Write a gh stub that captures the repo path argument and returns the given visibility."""
        gh_path = self.bin_dir / "gh"
        received_file = self.bin_dir / "gh_received.txt"
        behavior_file = self.bin_dir / "gh_behavior.json"
        with open(behavior_file, "w") as f:
            json.dump(behavior_dict, f)
        
        script = f'''#!/usr/bin/env python3
import sys
import json
import os

behavior_file = "{behavior_file}"
received_file = "{received_file}"
if os.path.exists(behavior_file):
    with open(behavior_file) as f:
        behavior = json.load(f)
else:
    behavior = {{}}

if "repo" in sys.argv and "view" in sys.argv:
    # Find the repo argument
    for i, arg in enumerate(sys.argv):
        if arg == "view" and i + 1 < len(sys.argv):
            repo_arg = sys.argv[i + 1]
            with open(received_file, "w") as f:
                f.write(repo_arg)
            break
    if "visibility" in behavior:
        print(behavior["visibility"])
        sys.exit(0)
    elif "error" in behavior:
        print("gh: " + behavior["error"], file=sys.stderr)
        sys.exit(1)
sys.exit(1)
'''
        gh_path.write_text(script)
        gh_path.chmod(0o755)
        return received_file

    def run_visibility_check(self, remote_name="origin", remote_url=None):
        """Run the is_public_github_repo function logic and return the visibility."""
        # Set up remote if provided
        if remote_url:
            subprocess.run(["git", "remote", "add", remote_name, remote_url], cwd=self.workdir, capture_output=True)
        
        # Run just the function in bash (need to define G array)
        test_script = f'''
{IS_PUBLIC_FUNCTION}
# Define G array as in pre-push
G=(git -C "$ROOT" -c color.ui=false -c core.quotepath=false -c diff.noprefix=false)
ROOT="{self.workdir}"
export ROOT
# Override HOME for test
HOME="{self.tmp.name}"
export HOME
# Call the function
is_public_github_repo "{remote_name}"
'''
        result = subprocess.run(
            ["bash", "-c", test_script],
            cwd=self.workdir,
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": self.tmp.name}
        )
        return result.stdout.strip(), result.stderr.strip(), result.returncode

    def test_private_repo_visibility_caps(self):
        """Issue 1: gh prints PRIVATE in caps, should be treated as private (no --talk-rooms)."""
        self.write_gh_stub({"visibility": "PRIVATE"})
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/private-repo.git"], cwd=self.workdir, capture_output=True)
        stdout, stderr, rc = self.run_visibility_check("origin")
        self.assertEqual(stdout, "private", f"Expected 'private', got '{stdout}'. stderr: {stderr}")

    def test_public_repo_visibility_caps(self):
        """Issue 1: gh prints PUBLIC in caps, should be treated as public (--talk-rooms enabled)."""
        self.write_gh_stub({"visibility": "PUBLIC"})
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/public-repo.git"], cwd=self.workdir, capture_output=True)
        stdout, stderr, rc = self.run_visibility_check("origin")
        self.assertEqual(stdout, "public", f"Expected 'public', got '{stdout}'. stderr: {stderr}")

    def test_git_url_with_git_suffix(self):
        """Issue 2: Remote URL ends in .git, should be stripped before calling gh."""
        received_file = self.write_gh_stub_capture_and_return({"visibility": "PRIVATE"})
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/repo.git"], cwd=self.workdir, capture_output=True)
        stdout, stderr, rc = self.run_visibility_check("origin")
        self.assertEqual(stdout, "private", f"Expected 'private', got '{stdout}'. stderr: {stderr}")
        
        # Check captured repo path
        if received_file.exists():
            captured = received_file.read_text().strip()
            self.assertNotIn(".git", captured, f"gh should receive repo path without .git suffix, got: {captured}")

    def test_ssh_url_with_git_suffix(self):
        """Issue 2: SSH URL with .git suffix should also be stripped."""
        received_file = self.write_gh_stub_capture_and_return({"visibility": "PUBLIC"})
        subprocess.run(["git", "remote", "add", "origin", "git@github.com:owner/repo.git"], cwd=self.workdir, capture_output=True)
        stdout, stderr, rc = self.run_visibility_check("origin")
        self.assertEqual(stdout, "public", f"Expected 'public', got '{stdout}'. stderr: {stderr}")
        
        if received_file.exists():
            captured = received_file.read_text().strip()
            self.assertNotIn(".git", captured, f"gh should receive repo path without .git suffix, got: {captured}")

    def test_two_repos_same_remote_name_different_visibility(self):
        """Issue 3: Two repos both using 'origin' should get their own visibility answers."""
        # First repo: private
        self.write_gh_stub({"visibility": "PRIVATE"})
        repo1 = Path(self.tmp.name) / "repo1"
        repo1.mkdir()
        subprocess.run(["git", "init"], cwd=repo1, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo1, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo1, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/private-repo.git"], cwd=repo1, capture_output=True)
        
        test_script1 = (
            IS_PUBLIC_FUNCTION + '\n'
            'G=(git -C "$ROOT" -c color.ui=false -c core.quotepath=false -c diff.noprefix=false)\n'
            f'ROOT="{repo1}"\n'
            'export ROOT\n'
            f'HOME="{self.tmp.name}"\n'
            'export HOME\n'
            'is_public_github_repo "origin"\n'
        )
        result1 = subprocess.run(["bash", "-c", test_script1], cwd=repo1, capture_output=True, text=True, env={**os.environ, "HOME": self.tmp.name, "PATH": str(self.bin_dir) + ":" + os.environ["PATH"]})
        self.assertEqual(result1.stdout.strip(), "private", f"Repo1: expected 'private', got '{result1.stdout.strip()}'")
        
        # Second repo: public - change gh stub
        self.write_gh_stub({"visibility": "PUBLIC"})
        repo2 = Path(self.tmp.name) / "repo2"
        repo2.mkdir()
        subprocess.run(["git", "init"], cwd=repo2, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo2, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo2, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/public-repo.git"], cwd=repo2, capture_output=True)
        
        test_script2 = (
            IS_PUBLIC_FUNCTION + '\n'
            'G=(git -C "$ROOT" -c color.ui=false -c core.quotepath=false -c diff.noprefix=false)\n'
            f'ROOT="{repo2}"\n'
            'export ROOT\n'
            f'HOME="{self.tmp.name}"\n'
            'export HOME\n'
            'is_public_github_repo "origin"\n'
        )
        result2 = subprocess.run(["bash", "-c", test_script2], cwd=repo2, capture_output=True, text=True, env={**os.environ, "HOME": self.tmp.name, "PATH": str(self.bin_dir) + ":" + os.environ["PATH"]})
        self.assertEqual(result2.stdout.strip(), "public", f"Repo2: expected 'public', got '{result2.stdout.strip()}'")

    def test_gh_failure_returns_public_not_cached(self):
        """Issue 3 & 4: gh failure should return public and not be cached."""
        self.write_gh_stub({"error": "Could not resolve to a Repository"})
        subprocess.run(["git", "remote", "add", "origin", "https://github.com/owner/nonexistent.git"], cwd=self.workdir, capture_output=True)
        
        # First call - should return public
        stdout1, stderr1, rc1 = self.run_visibility_check("origin")
        self.assertEqual(stdout1, "public", f"First call: expected 'public', got '{stdout1}'. stderr: {stderr1}")
        
        # Change gh to succeed - if cached, it would still return public
        self.write_gh_stub({"visibility": "PRIVATE"})
        stdout2, stderr2, rc2 = self.run_visibility_check("origin")
        self.assertEqual(stdout2, "private", f"Second call (after gh fixed): expected 'private', got '{stdout2}'. stderr: {stderr2}")

    def test_git_remote_get_url_failure_returns_public(self):
        """Issue 4: When git remote get-url fails, should print 'public' (fail closed)."""
        # Don't add any remote - git remote get-url will fail
        stdout, stderr, rc = self.run_visibility_check("nonexistent")
        self.assertEqual(stdout, "public", f"Expected 'public' on git remote failure, got '{stdout}'. stderr: {stderr}")

    def test_non_github_remote_returns_non_public(self):
        """Non-GitHub remotes should not enable --talk-rooms (function returns 1)."""
        subprocess.run(["git", "remote", "add", "origin", "https://gitlab.com/owner/repo.git"], cwd=self.workdir, capture_output=True)
        stdout, stderr, rc = self.run_visibility_check("origin")
        # Function returns 1 (non-zero) for non-GitHub, which means "not public GitHub"
        # The stdout should be empty in this case
        self.assertEqual(stdout, "", f"Expected empty output for non-GitHub remote, got '{stdout}'. rc={rc}")


if __name__ == "__main__":
    unittest.main()

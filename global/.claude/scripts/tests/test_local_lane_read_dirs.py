"""local_lane.sh read-only mode (LOCAL_LANE_READ_DIRS, 6 Dec 2026).

Jonathan: Claude was locked out of files on the private never-to-an-AI list and "it needs to find a solution. We added the local AI, can't it
handle that part?" The local model runs on this machine and the wall binds Claude only, so a local lane may read those folders, and write
only in its own hand-off folder. The limit is the OpenCode permission config the script writes, not the prompt.

A stub opencode and a stub curl stand in for the real ones (no model runs, nothing is installed). Each test reads the written opencode.json and
checks the rules with a small evaluator that follows OpenCode's rule: the LAST rule whose pattern matches wins, and a call no rule matches is
not allowed. Folders are made-up temporary folders."""

import json
import os
import re
import subprocess
import unittest
from pathlib import Path

import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from tmpdirs import fresh_dir  # noqa: E402

LOCAL_LANE = HERE.parent / "local_lane.sh"

OPENCODE_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >"$STUB_DIR/opencode-args"
printf '%s\\n' "$OPENCODE_CONFIG" >"$STUB_DIR/opencode-config-path"
exit 0
"""
CURL_STUB = """#!/usr/bin/env bash
printf '{"models":[{"name":"qwen3:8b-ctx16k"}]}'
"""


def pattern_matches(pattern, text):
    """OpenCode's wildcard: * matches anything (slashes too); a trailing ' *' also matches the bare command.
    OpenCode 1.19.5 turns every backslash in the pattern and the text into "/" first (seen in its log: the rule "*\\*" matched
    "find /mnt/c/x -ls", which has no backslash), so a pattern with a backslash is a pattern with a slash."""
    pattern = pattern.replace("\\", "/")
    text = text.replace("\\", "/")
    rx = re.escape(pattern).replace(r"\*", ".*")
    if pattern.endswith(" *"):
        rx = re.escape(pattern[:-2]).replace(r"\*", ".*") + "( .*)?"
    return re.fullmatch(rx, text, re.S) is not None


def decide(rules, text):
    """rules is the config value for one tool: an action string or a dict of pattern -> action; last match wins; no match = deny."""
    if isinstance(rules, str):
        return rules
    result = "deny"
    for pat, action in rules.items():
        if pattern_matches(pat, text):
            result = action
    return result


class ReadDirs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(fresh_dir(self)).resolve()
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.hand = self.tmp / "lane"
        self.work = self.tmp / "work"
        self.repos = self.home / "repos"
        self.rd = self.repos / "readable-repo"
        self.tmpdir = self.tmp / "tmp"
        self.scratch = self.tmpdir / f"claude-{os.getuid()}"
        for d in (self.home, self.bin, self.hand, self.work, self.rd, self.scratch):
            d.mkdir(parents=True)
        self.scratch.chmod(0o700)
        for name, body in (("opencode", OPENCODE_STUB), ("curl", CURL_STUB)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        (self.tmp / "prompt.md").write_text("question\n")

    def run_lane(self, read_dirs=None, checked=None):
        env = {"PATH": f"{self.bin}:{Path(sys.executable).parent}:/usr/bin:/bin","HOME": str(self.home),
               "TMPDIR": str(self.tmpdir), "STUB_DIR": str(self.tmp)}
        if read_dirs is not None:
            env["LOCAL_LANE_READ_DIRS"] = read_dirs
        if checked is not None:
            env["LOCAL_LANE_READ_DIRS_CHECKED"] = checked
        return subprocess.run(
            ["bash", str(getattr(self, "script", LOCAL_LANE)), str(self.work), str(self.hand), "ollama/qwen3:8b-ctx16k", str(self.tmp / "prompt.md")],
            env=env, capture_output=True, text=True, timeout=60)

    def config(self):
        return json.loads((self.hand / "opencode.json").read_text())

    # --- default mode is unchanged -------------------------------------------------------------------------------------------------
    def test_no_read_dirs_keeps_the_old_config(self):
        r = self.run_lane()
        self.assertEqual(r.returncode, 0, r.stderr)
        perm = self.config()["permission"]
        self.assertEqual(perm["*"], "allow")
        self.assertNotIn("bash", perm)
        self.assertNotIn("read-only mode", r.stdout)

    # --- read-only mode ------------------------------------------------------------------------------------------------------------
    def test_read_only_mode_is_announced_and_runs(self):
        r = self.run_lane(str(self.rd))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("read-only mode", r.stdout)
        self.assertIn(str(self.rd), r.stdout)

    def test_nonempty_input_that_normalizes_to_nothing_stays_read_only(self):
        r = self.run_lane(":")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("read-only mode", r.stdout)
        perm = self.config()["permission"]
        self.assertEqual(perm["*"], "deny")
        ext = perm["external_directory"]
        self.assertEqual(decide(ext, f"{self.work}/file.txt"), "allow")
        self.assertEqual(decide(ext, f"{self.tmp}/outside/file.txt"), "deny")

    def test_may_read_the_read_dir_and_nothing_else_outside(self):
        self.run_lane(str(self.rd))
        ext = self.config()["permission"]["external_directory"]
        self.assertEqual(decide(ext, str(self.rd)), "allow")
        self.assertEqual(decide(ext, f"{self.rd}/sub/clip.mp4"), "allow")
        self.assertEqual(decide(ext, f"{self.work}/x.py"), "allow")
        self.assertEqual(decide(ext, f"{self.hand}/report.md"), "allow")
        self.assertEqual(decide(ext, f"{self.tmp}/another-folder/file.txt"), "deny")
        self.assertEqual(decide(ext, f"{self.home}/.config/afa/secret"), "deny")
        # a look-alike name next to the read folder is not the read folder
        self.assertEqual(decide(ext, f"{self.rd}-copy/file.txt"), "deny")

    def test_may_write_only_in_the_hand_off_folder(self):
        self.run_lane(str(self.rd))
        perm = self.config()["permission"]
        edit = perm["edit"]
        self.assertEqual(decide(edit, f"{self.hand}/report.md"), "allow")
        self.assertEqual(decide(edit, os.path.relpath(f"{self.hand}/report.md", self.work)), "allow")
        self.assertEqual(decide(edit, f"{self.rd}/clip.mp4"), "deny")
        self.assertEqual(decide(edit, os.path.relpath(f"{self.rd}/clip.mp4", self.work)), "deny")
        self.assertEqual(decide(edit, f"{self.work}/lane.sh"), "deny")
        self.assertEqual(decide(edit, "lane.sh"), "deny")
        self.assertEqual(decide(edit, f"{self.hand}-other/x"), "deny")
        # a working folder that is not a git repo: OpenCode's project root is "/" and the path comes without its leading slash
        self.assertEqual(decide(edit, f"{self.hand}/report.md".lstrip("/")), "allow")
        self.assertEqual(decide(edit, f"{self.rd}/clip.mp4".lstrip("/")), "deny")
        self.assertEqual(decide(edit, f"{self.hand}-other/x".lstrip("/")), "deny")

    def test_root_relative_write_rule_only_outside_a_git_checkout(self):
        (self.work / ".git").mkdir()
        self.run_lane(str(self.rd))
        edit = self.config()["permission"]["edit"]
        self.assertEqual(decide(edit, f"{self.hand}/report.md".lstrip("/")), "deny")
        self.assertEqual(decide(edit, f"{self.hand}/report.md"), "allow")
        self.assertEqual(decide(edit, os.path.relpath(f"{self.hand}/report.md", self.work)), "allow")

    def test_bash_allows_only_read_commands(self):
        self.run_lane(str(self.rd))
        bash = self.config()["permission"]["bash"]
        # a command that names a path must pass (the first live run refused every one, because a backslash rule became "*/*")
        for ok in ("ls", f"ls -la {self.rd}", f"ls -lt --time-style=long-iso {self.rd}", f"stat {self.rd}/a", f"stat {self.rd}", "pwd", "date"):
            self.assertEqual(decide(bash, ok), "allow", ok)
        # find is not on the list at all: its action options can be spelled around a text rule
        for bad in (f"find {self.rd} -iname *brass*", f"find {self.rd} -maxdepth 3 -iregex .*brass.* -ls", "find . -e\\xec rm x", "find . -\\exec rm x"):
            self.assertEqual(decide(bash, bad), "deny", bad)
        for pat in bash:
            self.assertNotIn("\\", pat, "a backslash in a pattern is read as a slash")
        for bad in ("rm -rf x", f"mv {self.rd}/a {self.rd}/b", f"cp {self.rd}/a {self.hand}/a", f"touch {self.rd}/a", "chmod 777 x",
                    "curl http://example.invalid/", "python3 -c 'print(1)'", "sed -i s/a/b/ x", "tee x", "dd if=a of=b",
                    # content-reading commands are not on the list: the read and grep tools do that inside the granted folders
                    f"head -c 100 {self.rd}/a", "tail x", "wc -l x", "file x", "du -sh x", "grep -ril timber x", "cat /etc/passwd",
                    # find's action options, with and without a path before them
                    f"find {self.rd} -delete", "find -delete", "find -exec rm {} ;", "find . -exec rm {} ;", f"find {self.rd} -name a -exec rm {{}} ;",
                    "find -execdir rm {} ;", "find -ok rm {} ;", f"find {self.rd} -fprint x", "find -fprintf x %p", "find -fls x",
                    f"ls {self.rd} > {self.rd}/out", f"ls >> x", "ls $(rm x)", "ls `rm x`", "cat <(rm x)", "sudo ls",
                    "ls; rm x", "ls && rm x", "ls | tee x", "ls &", "ls\nrm x", "ls\r\nrm x", "ls -la\ncat /etc/passwd",
                    "find . -e'xec' rm x ;", "find . -\\exec rm x", 'find . -"exec" rm x', "find . -name '*.mp4'", "ls $HOME", "ls ${HOME}",
                    "date -f /etc/passwd", "date --file=/etc/passwd", "find -files0-from /etc/passwd"):
            self.assertEqual(decide(bash, bad), "deny", bad)

    def test_everything_else_is_denied_by_default(self):
        self.run_lane(str(self.rd))
        perm = self.config()["permission"]
        self.assertEqual(perm["*"], "deny")
        for tool in ("webfetch", "websearch", "task", "skill", "question"):
            self.assertEqual(perm[tool], "deny", tool)
        for tool in ("read", "glob", "grep", "list"):
            self.assertEqual(perm[tool], "allow", tool)

    def test_several_folders(self):
        second = self.repos / "second"
        second.mkdir()
        self.run_lane(f"{self.rd}:{second}")
        ext = self.config()["permission"]["external_directory"]
        self.assertEqual(decide(ext, f"{second}/a"), "allow")
        self.assertEqual(decide(ext, f"{self.rd}/a"), "allow")

    def test_a_link_in_the_name_is_read_as_its_real_folder(self):
        link = self.tmp / "link"
        link.symlink_to(self.rd)
        self.run_lane(str(link))
        ext = self.config()["permission"]["external_directory"]
        self.assertEqual(decide(ext, f"{self.rd}/a"), "allow")

    def test_lane_scratch_folder_is_allowed(self):
        r = self.run_lane(str(self.scratch))
        self.assertEqual(r.returncode, 0, r.stderr)
        ext = self.config()["permission"]["external_directory"]
        self.assertEqual(decide(ext, f"{self.scratch}/file.txt"), "allow")

    # --- refusals ------------------------------------------------------------------------------------------------------------------
    def assert_refused(self, read_dirs):
        r = self.run_lane(read_dirs)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing read folder", r.stderr)
        self.assertFalse((self.tmp / "opencode-args").exists(), "opencode must not start")

    def test_refuses_relative_missing_wide_and_wildcard_folders(self):
        self.assert_refused("relative/path")
        self.assert_refused(str(self.tmp / "missing"))
        self.assert_refused("/")
        self.assert_refused(str(self.home))
        documents = self.home / "Documents"
        documents.mkdir()
        self.assert_refused(str(documents))
        self.assert_refused(str(self.tmp / "outside"))
        self.assert_refused(f"{self.rd}/*")
        self.assert_refused(f"{self.rd}/{{a,b}}")

    def test_refuses_repo_folder_holding_credential_files(self):
        for credential in (".netrc", ".git-credentials"):
            (self.rd / credential).touch()
            self.assert_refused(str(self.rd))
            (self.rd / credential).unlink()

    # --- a folder on the no-AI list (the call notes under ~/meetings) is readable here, and only here -----------------------------
    def use_copy_without_the_locked_wall(self):
        """local_lane.sh names the OS-locked wall folder by a fixed path, and a machine with the lock installed would read the real list
        instead of the stand-in. Run a copy of the two scripts whose one such line names a folder that does not exist (the way
        test_lane_no_ai_wall.sh does for lane.sh). The copy sits in a folder with no no-ai-wall beside it, so only the fake home is read."""
        d = self.tmp / "copy" / "scripts"
        d.mkdir(parents=True, exist_ok=True)
        for name in ("local_lane.sh", "lane_read_dir_guard.sh"):
            text = (LOCAL_LANE.parent / name).read_text()
            text = text.replace("/usr/local/lib/afa-wall/no_ai_wall.sh", str(self.tmp / "no-locked-wall" / "no_ai_wall.sh"))
            (d / name).write_text(text)
        self.script = d / "local_lane.sh"

    def put_list_stub(self, listed_root):
        """The wall's bash helper as a stand-in in the fake home (local_lane.sh finds the root-owned copy first, then this one): a path
        is 'listed' when it is the folder or under it. A path nothing lists (the probe) is not."""
        self.use_copy_without_the_locked_wall()
        wall = self.home / ".claude" / "no-ai-wall"
        wall.mkdir(parents=True)
        (wall / "no_ai_wall.sh").write_text(
            'no_ai_wall_paths_hit() { case "$1" in "%s"|"%s"/*) return 0 ;; *) return 1 ;; esac; }\n'
            "no_ai_wall_text_hit() { return 1; }\n" % (listed_root, listed_root))

    def test_a_listed_folder_outside_repos_is_read_only_for_this_lane(self):
        listed = self.tmp / "meetings" / "call-fixture"
        (listed / "notes").mkdir(parents=True)
        self.put_list_stub(listed)
        r = self.run_lane(str(listed))
        self.assertEqual(r.returncode, 0, r.stderr)
        perm = self.config()["permission"]
        self.assertEqual(decide(perm["external_directory"], f"{listed}/notes/fixture.txt"), "allow")
        self.assertEqual(decide(perm["edit"], f"{listed}/notes/fixture.txt"), "deny")
        self.assertEqual(decide(perm["edit"], os.path.relpath(f"{listed}/notes/fixture.txt", self.work)), "deny")
        self.assertEqual(decide(perm["external_directory"], f"{self.tmp}/meetings/other/x.txt"), "deny")
        self.assertEqual(perm["bash"]["*"], "deny")

    def test_the_folder_above_a_listed_one_and_other_outside_folders_stay_refused(self):
        listed = self.tmp / "meetings" / "call-fixture"
        listed.mkdir(parents=True)
        self.put_list_stub(listed)
        self.assert_refused(str(self.tmp / "meetings"))
        documents = self.home / "Documents"
        documents.mkdir()
        self.assert_refused(str(documents))

    def test_without_the_list_reader_a_listed_folder_is_just_an_outside_folder(self):
        listed = self.tmp / "meetings" / "call-fixture"
        listed.mkdir(parents=True)
        self.use_copy_without_the_locked_wall()
        self.assert_refused(str(listed))

    def test_a_reader_that_says_listed_for_everything_opens_nothing(self):
        # an unreadable list makes no_ai_wall_paths_hit say "listed" for every path, the probe included; that must not read as "readable"
        outside = self.tmp / "meetings" / "call-fixture"
        outside.mkdir(parents=True)
        self.use_copy_without_the_locked_wall()
        wall = self.home / ".claude" / "no-ai-wall"
        wall.mkdir(parents=True)
        (wall / "no_ai_wall.sh").write_text("no_ai_wall_paths_hit() { return 0; }\nno_ai_wall_text_hit() { return 0; }\n")
        self.assert_refused(str(outside))


    # --- the namespace case: inside the lane's wrapper the wall reader fails closed, so lane.sh's earlier check is vouched for -------
    def put_failing_reader(self):
        """The reader as it behaves inside the wrapper's user namespace (the machine's real root unmapped, so the list copy reads as
        'not owned by root'): it says 'listed' for every path, the probe included."""
        self.use_copy_without_the_locked_wall()
        wall = self.home / ".claude" / "no-ai-wall"
        wall.mkdir(parents=True)
        (wall / "no_ai_wall.sh").write_text("no_ai_wall_paths_hit() { return 0; }\nno_ai_wall_text_hit() { return 0; }\n")

    def test_a_folder_lane_sh_checked_is_read_only_even_when_the_reader_fails_closed(self):
        listed = self.tmp / "meetings" / "call-fixture"
        (listed / "notes").mkdir(parents=True)
        self.put_failing_reader()
        r = self.run_lane(str(listed), checked=str(listed))
        self.assertEqual(r.returncode, 0, r.stderr)
        perm = self.config()["permission"]
        self.assertEqual(decide(perm["external_directory"], f"{listed}/notes/fixture.txt"), "allow")
        self.assertEqual(decide(perm["edit"], f"{listed}/notes/fixture.txt"), "deny")
        self.assertEqual(perm["bash"]["*"], "deny")

    def test_the_vouch_covers_only_the_exact_folder_and_keeps_the_other_checks(self):
        listed = self.tmp / "meetings" / "call-fixture"
        (listed / "notes").mkdir(parents=True)
        self.put_failing_reader()
        self.assert_refused_vouched(str(listed / "notes"), str(listed))
        self.assert_refused_vouched(str(self.tmp / "meetings"), str(listed))
        documents = self.home / "Documents"
        documents.mkdir()
        self.assert_refused_vouched(str(documents), str(listed))
        # a vouch does not open the home folder, a system folder or a credential folder
        for folder in (self.home, Path("/etc"), self.home / ".ssh"):
            folder.mkdir(exist_ok=True)
            self.assert_refused_vouched(str(folder), str(folder), "refusing read folder")

    def assert_refused_vouched(self, read_dirs, checked, words="refusing read folder"):
        r = self.run_lane(read_dirs, checked=checked)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(words, r.stderr)
        self.assertFalse((self.tmp / "opencode-args").exists(), "opencode must not start")

    def test_without_a_vouch_the_failing_reader_still_refuses(self):
        listed = self.tmp / "meetings" / "call-fixture"
        listed.mkdir(parents=True)
        self.put_failing_reader()
        self.assert_refused(str(listed))


if __name__ == "__main__":
    unittest.main()

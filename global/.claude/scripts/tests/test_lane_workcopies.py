"""The lane that made a work copy removes it when it is closed, and only when nothing in it is only there (27 Dec 2026).
A real git repo with a remote, under a HOME of the test's own; the transcript records and the lane index are written by hand."""
import datetime
import json
import os
import subprocess
import time

import pytest

from test_lane_leftovers import MINE, THEIRS, TOOL, World, tmp_path  # noqa: F401  (that fixture: no pytest-of-user folder is left)


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class Repo:
    def __init__(self, tmp_path):
        self.w = World(tmp_path)
        (self.w.state / ".leftovers-since").write_text("0\n")
        self.main = self.w.home / "repos" / "proj"
        self.trees = self.w.home / "repos" / ".worktrees"
        self.trees.mkdir(parents=True)
        self.git(tmp_path, "init", "-q", "--bare", "remote.git")
        self.git(tmp_path, "init", "-q", "-b", "main", str(self.main))
        (self.main / ".gitignore").write_text(".env\n*.local\nnode_modules/\ndist/\n__pycache__/\nsecrets/\n")
        (self.main / "a.txt").write_text("a\n")
        self.git(self.main, "add", "-A")
        self.git(self.main, "commit", "-qm", "base")
        self.git(self.main, "remote", "add", "origin", str(tmp_path / "remote.git"))
        self.git(self.main, "push", "-q", "origin", "main")
        self.lane("one", MINE)
        self.lane("two", THEIRS)

    def git(self, cwd, *args):
        subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(cwd)) + args,
                       check=True, capture_output=True, env=self.w.env)

    def lane(self, name, sid):
        folder = self.w.state / ("2026-12-27-" + name)
        folder.mkdir()
        row = ["2026-12-27", name, str(self.main), "sonnet", "subscription", str(folder / "prompt.md"), str(folder / "report.md"), sid]
        with open(self.w.state / "index.tsv", "a") as f:
            f.write("\t".join(row) + "\n")
        return folder

    def copy(self, topic, sid=MINE, subagent=False, record=True):
        """A work copy, and the transcript of the session that made it."""
        wt = self.trees / ("proj--" + topic)
        start = datetime.datetime.now().timestamp()
        self.git(self.main, "worktree", "add", "-q", "-b", topic, str(wt), "main")
        end = datetime.datetime.now().timestamp()
        if record:
            projects = self.w.home / ".claude" / "projects" / "p"
            main_t = projects / (sid + ".jsonl")
            projects.mkdir(parents=True, exist_ok=True)
            if not main_t.exists():
                main_t.write_text(json.dumps({"timestamp": iso(start)}) + "\n")
            path = main_t
            if subagent:
                path = projects / sid / "subagents" / "agent-x.jsonl"
                path.parent.mkdir(parents=True)
            call = {"type": "tool_use", "id": "toolu_" + topic, "name": "Bash",
                    "input": {"command": "git -C %s worktree add -b %s %s main" % (self.main, topic, wt)}}
            with open(path, "a") as f:
                f.write(json.dumps({"timestamp": iso(start), "message": {"content": [call]}}) + "\n")
                f.write(json.dumps({"timestamp": iso(end), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "toolu_" + topic}]}}) + "\n")
        return wt

    def run(self, *args):
        p = subprocess.run(["python3", "-I", str(TOOL)] + list(args), env=self.w.env, capture_output=True, text=True, timeout=120)
        assert p.returncode == 0, p.stdout + p.stderr
        return p.stdout


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_a_finished_copy_goes_and_another_lanes_stays(repo):
    mine, theirs, main = repo.copy("mine"), repo.copy("theirs", sid=THEIRS), repo.main
    out = repo.run("close", "one")
    assert not mine.exists(), out
    assert theirs.exists() and (main / "a.txt").exists()
    assert "removed: work copy %s" % mine in out


def test_a_subagents_copy_and_one_lane_sh_marked_go(repo):
    sub = repo.copy("sub", subagent=True)
    marked = repo.copy("marked", record=False)
    (repo.main / ".git" / "worktrees" / "proj--marked" / "afa-lane").write_text("one\n")
    repo.run("close", "one")
    assert not sub.exists() and not marked.exists()


def test_what_a_build_makes_again_does_not_keep_a_copy(repo):
    wt = repo.copy("built")
    for rel in ("node_modules/pkg/.env", "dist/app.js", "__pycache__/a.pyc"):
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text("x")
    out = repo.run("close", "one")
    assert not wt.exists(), out


def put(rel):
    def change(repo, wt):
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text("only here\n")
    return change


def commit(repo, wt):
    (wt / "a.txt").write_text("new\n")
    repo.git(wt, "commit", "-qam", "not pushed")


def lock(repo, wt):
    repo.git(repo.main, "worktree", "lock", str(wt))


def hidden(repo, wt):
    repo.git(wt, "update-index", "--skip-worktree", "a.txt")
    (wt / "a.txt").write_text("changed where git does not look\n")


def merging(repo, wt):
    (repo.main / ".git" / "worktrees" / wt.name / "MERGE_HEAD").write_text("0" * 40 + "\n")


def planted(repo, wt):
    repo.git(repo.main, "config", "filter.x.clean", "touch %s; cat" % (repo.w.root / "ran"))
    (repo.main / ".git" / "info" / "attributes").write_text("* filter=x\n")
    os.utime(wt / "a.txt")


def repointed(repo, wt):
    (wt / ".git").write_text("gitdir: %s\n" % (repo.main / ".git"))


def named_by_an_open_lane(repo, wt):
    (repo.w.state / "2026-12-27-two" / "handoff.md").write_text("carry on in %s\n" % wt)


@pytest.mark.parametrize("change, why", [
    (put("a.txt"), "uncommitted or untracked"),
    (put("new.txt"), "uncommitted or untracked"),
    (put(".env"), "holds .env"),
    (put("dist/.env"), "holds dist/"),
    (put("secrets/key"), "holds secrets/"),
    (put("settings.local"), "holds settings.local"),
    (commit, "is not pushed"),
    (lock, "it is locked"),
    (hidden, "not to look at changes"),
    (merging, "half done"),
    (named_by_an_open_lane, "the open lane two names it"),
    (planted, "could run a program"),
    (repointed, "does not point at"),
], ids=["changed", "untracked", "env", "env-in-build", "ignored-dir", "ignored-file", "unpushed", "locked", "hidden", "merging",
        "named", "planted-program", "repointed"])
def test_a_copy_with_something_only_there_is_kept_and_said(repo, change, why):
    wt = repo.copy("keep")
    change(repo, wt)
    (repo.w.tmp / "one").mkdir(parents=True)
    out = repo.run("sweep", "--open", "two")   # lane one has no window, lane two is open
    assert wt.exists() and not (repo.w.root / "ran").exists(), out
    assert "kept: work copy %s" % wt in out and why in out, out
    assert why in (repo.w.state / "2026-12-27-one" / "workcopies-kept.txt").read_text()


def test_the_kept_list_replaces_a_planted_link_and_keeps_one_name_on_one_line(repo, tmp_path):
    wt = repo.copy("one")
    (wt / "odd\nname").write_text("x")
    victim = tmp_path / "victim"
    victim.write_text("untouched")
    listed = repo.w.state / "2026-12-27-one" / "workcopies-kept.txt"
    listed.symlink_to(victim)
    repo.w.run("close", "one")
    assert victim.read_text() == "untouched"
    assert not listed.is_symlink() and len(listed.read_text().splitlines()) == 1


def test_a_parked_lanes_copy_waits_until_it_is_no_longer_parked(repo):
    wt = repo.copy("parked")
    (repo.w.tmp / "one").mkdir(parents=True)
    pending = repo.w.state.parent / "fleet-up.pending"
    pending.write_text("one\t1\n")
    repo.run("sweep")
    assert wt.exists()
    pending.unlink()
    repo.run("sweep")
    assert not wt.exists()


def test_nothing_that_was_there_before_is_touched(repo):
    old = repo.copy("old")
    (repo.w.state / ".leftovers-since").write_text("%f\n" % datetime.datetime.now().timestamp())
    time.sleep(1.1)
    third = "cccccccc-0000-0000-0000-000000000003"
    with open(repo.w.state / "index.tsv", "a") as f:
        f.write("2026-12-27\tone\t/repo\tsonnet\tsubscription\t%s\tr\t%s\n" % (repo.w.state / "2026-12-27-one" / "prompt.md", third))
    new = repo.copy("new", sid=third)
    repo.run("close", "one")
    assert old.exists() and not new.exists()


def test_dry_run_removes_nothing(repo):
    wt = repo.copy("dry")
    out = repo.run("--dry-run", "close", "one")
    assert wt.exists() and "would remove: work copy %s" % wt in out, out

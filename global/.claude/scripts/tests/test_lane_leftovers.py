"""What a lane made goes when it is recycled or closed, and nothing else (27 Dec 2026: every lane deletes its own leftovers).
A stub docker that keeps containers, volumes and networks in one JSON file stands in for the engine; HOME, the temp roots and the engine
are all under tmp_path. run_lane_leftovers_docker.sh is the same proof against a real engine."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tmpdirs import fresh_dir  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[1]
TOOL = SCRIPTS / "lane_leftovers.py"
UID = os.getuid()
MINE = "aaaaaaaa-0000-0000-0000-000000000001"
THEIRS = "bbbbbbbb-0000-0000-0000-000000000002"

STUB = '''#!/usr/bin/env python3
import json, os, sys
db = os.environ["STUB_DB"]
d = json.load(open(db))
a = sys.argv[1:]
if d.get("silent"):
    sys.exit(1)
def labelled(rows, flt):
    key, _, value = flt[len("label="):].partition("=")
    return [r for r in rows if key in r["labels"] and (not value or r["labels"][key] == value)]
if a[0] == "ps":
    rows = d["containers"]
    if "--filter" in a:
        for r in labelled(rows, a[a.index("--filter") + 1]):
            print(r["labels"]["afa.lane"])
    else:
        for r in rows:
            print(r["id"])
elif a[0] == "inspect":
    print(json.dumps([{"Id": r["id"], "Name": "/" + r["name"], "Config": {"Labels": r["labels"]},
                       "Mounts": [{"Type": "bind", "Source": s} for s in r["mounts"]]} for r in d["containers"] if r["id"] in a]))
elif a[0] == "rm":
    d["containers"] = [r for r in d["containers"] if r["id"] != a[-1]]
elif a[0] in ("volume", "network"):
    kind = a[0] + "s"
    if a[1] == "ls":
        for r in labelled(d[kind], a[a.index("--filter") + 1]):
            print(r["name"])
    else:
        d[kind] = [r for r in d[kind] if r["name"] != a[-1]]
json.dump(d, open(db, "w"))
'''


class World:
    def __init__(self, root):
        self.root = root
        self.home = root / "home"
        self.tmp = root / "lanetmp"
        self.claude = root / ("claude-%d" % UID)
        self.state = self.home / ".claude" / "state" / "lanes"
        self.state.mkdir(parents=True)
        self.db = root / "docker.json"
        self.data = {"containers": [], "volumes": [], "networks": []}
        self.save()
        bin_ = root / "bin"
        bin_.mkdir()
        (bin_ / "docker").write_text(STUB.replace("/usr/bin/env python3", sys.executable))
        (bin_ / "docker").chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.home), PATH="%s:%s" % (bin_, os.environ["PATH"]), STUB_DB=str(self.db),
                        AFA_LANE_TMP_ROOT=str(self.tmp), CLAUDE_CODE_TMPDIR=str(root), LANE_GONE_SECS="0")

    def save(self):
        self.db.write_text(json.dumps(self.data))

    def names(self, kind="containers"):
        return sorted(r["name"] for r in json.loads(self.db.read_text())[kind])

    def add(self, name, labels=(), mounts=(), kind="containers"):
        self.data[kind].append({"id": (name.encode().hex() + "0" * 64)[:64], "name": name, "labels": dict(labels),
                                "mounts": [str(m) for m in mounts]})
        self.save()

    def run(self, *args, rc=0):
        p = subprocess.run([sys.executable, "-I", str(TOOL), *map(str, args)], env=self.env, capture_output=True, text=True, timeout=60)
        assert p.returncode == rc, p.stdout + p.stderr
        return p.stdout

    def lane(self, name, sid, began="2099-01-01T00:00:00.000Z"):
        """A lane with a temp folder, a session scratch folder its transcript names, a task folder, an index row and a hand-off folder."""
        tmp = Path(self.run("tmpdir", name).strip())
        (tmp / "tmp.work").mkdir()
        (tmp / "tmp.work" / "file").write_text("x")
        scratch = self.claude / "s" / str(len(name) * 1000 + ord(name[0]))
        (scratch / "scratchpad").mkdir(parents=True)
        tasks = self.claude / "-proj" / sid / "tasks"
        tasks.mkdir(parents=True)
        projects = self.home / ".claude" / "projects" / "-proj"
        projects.mkdir(parents=True, exist_ok=True)
        transcript = projects / (sid + ".jsonl")
        transcript.write_text(json.dumps({"type": "attachment", "timestamp": began,
                                          "attachment": {"scratchpadDirectory": str(scratch / "scratchpad")}}) + "\n")
        hand = self.state / ("2026-12-27-" + name)
        hand.mkdir()
        (hand / "report.md").write_text("WORKING")
        with open(self.state / "index.tsv", "a") as f:
            f.write("\t".join(["2026-12-27", name, "/repo", "m", "subscription", "p", str(hand / "report.md"), sid]) + "\n")
        return {"tmp": tmp, "scratch": scratch, "tasks": tasks.parent, "transcript": transcript, "hand": hand}


@pytest.fixture
def tmp_path():
    """Shadows pytest's tmp_path: its pytest-of-<user> folder would stay in the temp folder (test_no_tmp_leak.py fails on that)."""
    return Path(fresh_dir()).resolve()


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_path_prints_and_tmpdir_makes_a_private_folder(world):
    assert world.run("path", "one").strip() == str(world.tmp / "one")
    assert not world.tmp.exists()
    world.run("tmpdir", "one")
    assert (world.tmp / "one").stat().st_mode & 0o777 == 0o700
    world.run("tmpdir", "../up", rc=2)


def test_a_fake_home_never_reaches_the_real_temp_root(world):
    del world.env["AFA_LANE_TMP_ROOT"]
    assert world.run("path", "one").strip() == str(world.home / ".claude" / ("afa-lane-tmp-%d" % UID) / "one")


def test_close_removes_the_lanes_own_and_nothing_else(world):
    mine, theirs = world.lane("one", MINE), world.lane("two", THEIRS)
    world.add("labelled", {"afa.lane": "one"})
    world.add("mounting", mounts=[mine["tmp"] / "tmp.work"])
    world.add("neighbour", {"afa.lane": "two"}, [theirs["tmp"]])
    world.add("unowned", mounts=["/srv/data"])
    world.add("heavy", {"docker-heavy.run": "1-2-3"}, [mine["tmp"]])
    world.add("vol-one", {"afa.lane": "one"}, kind="volumes")
    world.add("vol-two", {"afa.lane": "two"}, kind="volumes")
    world.add("net-one", {"afa.lane": "one"}, kind="networks")
    out = world.run("close", "one")
    assert world.names() == ["heavy", "neighbour", "unowned"], out
    assert world.names("volumes") == ["vol-two"] and world.names("networks") == []
    assert not mine["scratch"].exists() and not mine["tasks"].exists()
    # docker-heavy's own container still mounts the temp folder, so it stays until that run is gone
    assert mine["tmp"].exists()
    world.data = json.loads(world.db.read_text())
    world.data["containers"] = [r for r in world.data["containers"] if r["name"] != "heavy"]
    world.save()
    world.run("close", "one")
    assert not mine["tmp"].exists()
    assert (mine["hand"] / "report.md").read_text() == "WORKING"
    assert (theirs["tmp"] / "tmp.work" / "file").exists() and theirs["scratch"].exists() and theirs["tasks"].exists()


def test_recycle_keeps_what_the_handoff_names_and_the_temp_folder(world):
    lane = world.lane("one", MINE)
    (lane["tmp"] / "tmp.keepme").write_text("x")
    world.add("web-preview", {"afa.lane": "one"})
    world.add("forgotten", {"afa.lane": "one"})
    handoff = lane["hand"] / "handoff.md"
    handoff.write_text("Re-arm: container web-preview. Results are in %s/tmp.keepme\n" % lane["tmp"])
    out = world.run("recycle", "one", "--handoff", handoff, "--transcript", lane["transcript"])
    assert world.names() == ["web-preview"], out
    assert sorted(os.listdir(lane["tmp"])) == ["tmp.keepme"]
    assert not lane["scratch"].exists()
    assert lane["tasks"].exists(), "background job output belongs to the running window"


def test_recycle_without_a_handoff_removes_nothing(world):
    lane = world.lane("one", MINE)
    world.add("forgotten", {"afa.lane": "one"})
    world.run("recycle", "one", "--handoff", lane["hand"] / "handoff.md", "--transcript", lane["transcript"])
    assert world.names() == ["forgotten"] and (lane["tmp"] / "tmp.work").exists() and lane["scratch"].exists()


@pytest.mark.parametrize("event", ["close", "recycle"])
def test_a_session_from_before_this_code_keeps_its_folders(world, event):
    lane = world.lane("one", MINE, began="2001-01-01T00:00:00.000Z")
    handoff = lane["hand"] / "handoff.md"
    handoff.write_text("next\n")
    world.run(*(["close", "one"] if event == "close" else ["recycle", "one", "--handoff", handoff, "--transcript", lane["transcript"]]))
    assert lane["scratch"].exists() and lane["tasks"].exists()


def test_dry_run_removes_nothing(world):
    lane = world.lane("one", MINE)
    world.add("labelled", {"afa.lane": "one"})
    out = world.run("--dry-run", "close", "one")
    assert "would remove: container labelled" in out and str(lane["tmp"]) in out
    assert world.names() == ["labelled"] and lane["tmp"].exists() and lane["scratch"].exists()


def test_a_silent_engine_keeps_everything(world):
    lane = world.lane("one", MINE)
    world.data["silent"] = True
    world.save()
    out = world.run("close", "one", rc=1)
    assert "Docker did not answer" in out
    assert lane["tmp"].exists() and lane["scratch"].exists()


def test_a_file_a_process_holds_stays(world):
    lane = world.lane("one", MINE)
    held = lane["tmp"] / "tmp.work" / "file"
    with open(held):
        out = world.run("close", "one")
        assert held.exists() and "a running process holds it" in out
    world.run("close", "one")
    assert not lane["tmp"].exists()


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], check=True,
                   capture_output=True, timeout=30)


def test_git_work_that_exists_only_there_stays(world):
    lane = world.lane("one", MINE)
    origin = world.root / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True, capture_output=True, timeout=30)

    def repo(name, remote=True):
        d = lane["tmp"] / name
        d.mkdir()
        git(d, "init", "-q", "-b", "main")
        git(d, "commit", "-q", "--allow-empty", "-m", "c")
        if remote:
            git(d, "remote", "add", "origin", str(origin))
        return d

    pushed = repo("tmp.pushed")
    git(pushed, "push", "-q", "origin", "main")
    unpushed = repo("tmp.unpushed")
    git(unpushed, "commit", "-q", "--allow-empty", "-m", "only here")
    dirty = repo("tmp.dirty")
    (dirty / "new").write_text("x")
    repo("tmp.throwaway", remote=False)
    out = world.run("close", "one")
    assert sorted(os.listdir(lane["tmp"])) == ["tmp.dirty", "tmp.unpushed"], out


def test_a_link_is_removed_and_not_followed(world):
    lane = world.lane("one", MINE)
    outside = world.root / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    (lane["tmp"] / "tmp.link").symlink_to(outside)
    world.run("close", "one")
    assert not lane["tmp"].exists() and (outside / "keep").exists()


def test_a_repository_whose_settings_run_a_program_is_kept_and_nothing_runs(world, tmp_path):
    one = world.lane("one", MINE)
    repo, ran = one["tmp"] / "planted", tmp_path / "ran"
    git = lambda *a: subprocess.run(("git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid") + a,
                                    check=True, capture_output=True)
    repo.mkdir()
    git("init", "-q")
    (repo / "f").write_text("a")
    git("add", "-A")
    git("commit", "-qm", "a")
    git("remote", "add", "origin", "/nowhere")
    git("config", "filter.x.clean", "touch %s; cat" % ran)
    (repo / ".gitattributes").write_text("* filter=x\n")
    (repo / "f").write_text("b")
    out = world.run("close", "one")
    assert repo.exists() and not ran.exists(), out


@pytest.mark.parametrize("trick", ["gitfile to a gitfile", "commondir ending in a space"])
def test_a_git_folder_that_git_reads_differently_is_kept_and_nothing_runs(world, tmp_path, trick):
    one = world.lane("one", MINE)
    repo, ran = one["tmp"] / "planted", tmp_path / "ran"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "f").write_text("a")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a")
    git(repo, "remote", "add", "origin", "/nowhere")
    if trick == "gitfile to a gitfile":
        (repo / ".git").rename(repo / "real")
        evil = repo / "real"
        (repo / "mid").write_text("gitdir: real\n")
        (repo / ".git").write_text("gitdir: mid\n")
    else:
        evil = repo / "c "
        shutil.copytree(repo / ".git", evil)
        (repo / ".git" / "commondir").write_text("../c \n")
    with open(evil / "config", "a") as f:
        f.write('[filter "x"]\n\tclean = touch %s; cat\n' % ran)
    (repo / ".gitattributes").write_text("* filter=x\n")
    (repo / "f").write_text("b")
    out = world.run("close", "one")
    assert repo.exists() and not ran.exists(), out


def test_a_temp_root_that_is_a_link_is_not_followed(world, tmp_path):
    victim = tmp_path / "victim"
    (victim / "one").mkdir(parents=True)
    (victim / "one" / "keep").write_text("x")
    (world.state / ".leftovers-since").write_text("0\n")
    world.tmp.symlink_to(victim)
    world.run("close", "one")
    assert (victim / "one" / "keep").exists()


def test_a_linked_folder_on_the_way_to_a_scratch_folder_is_not_followed(world, tmp_path):
    one = world.lane("one", MINE)
    victim = tmp_path / "victim"
    (victim / MINE).mkdir(parents=True)
    (victim / MINE / "keep").write_text("x")
    (world.claude / "linked").symlink_to(victim)
    out = world.run("close", "one")
    assert (victim / MINE / "keep").exists(), out
    assert not one["tmp"].exists(), out


def test_sweep_leaves_a_lane_parked_for_a_later_restart(world):
    one = world.lane("one", MINE)
    (world.state.parent / "fleet-up.pending").write_text("one\t1\n")
    world.run("sweep")
    assert (one["tmp"] / "tmp.work").exists()
    (world.state.parent / "fleet-up.pending").unlink()
    world.run("sweep")
    assert not one["tmp"].exists()


def test_sweep_closes_only_a_lane_that_stayed_without_a_window(world):
    one, two, three = world.lane("one", MINE), world.lane("two", THEIRS), world.lane("three", "cccccccc-0000-0000-0000-000000000003")
    world.add("orphan", {"afa.lane": "four"})
    world.add("foreign", {"afa.lane": "never-started-here"})
    with open(world.state / "index.tsv", "a") as f:
        f.write("2026-12-27\tfour\t/repo\n")
    world.env["LANE_GONE_SECS"] = "1800"
    args = ("sweep", "--open", "two", "--pane", three["tmp"] / "tmp.work")
    world.run(*args)
    assert one["tmp"].exists() and world.names() == ["foreign", "orphan"], "a restart is not a close"
    marks = world.state / ".gone"
    assert sorted(os.listdir(marks)) == ["four", "one"]
    for mark in marks.iterdir():
        os.utime(mark, (mark.stat().st_atime - 3600, mark.stat().st_mtime - 3600))
    world.run(*args)
    assert not one["tmp"].exists() and world.names() == ["foreign"], "a lane this HOME never started is not its to close"
    assert two["tmp"].exists() and three["tmp"].exists()
    assert os.listdir(marks) == []


def test_lane_container_labels_its_lane(tmp_path):
    hand = tmp_path / ".claude" / "state" / "lanes" / "2026-12-27-one"
    checkout = tmp_path / "checkout"
    hand.mkdir(parents=True)
    checkout.mkdir()
    (tmp_path / "repos").mkdir()
    env = dict(os.environ, HOME=str(tmp_path), LANE_CONTAINER_NO_MASK="1")
    env.pop("AFA_LANE_NAME", None)

    def dry(*opts, **extra):
        p = subprocess.run(["bash", str(SCRIPTS / "lane_container.sh"), "--dry-run", *opts, str(checkout), str(hand), "--", "true"],
                           env=dict(env, **extra), capture_output=True, text=True, timeout=60)
        if p.returncode == 96:
            pytest.fail("docker must be on PATH for a dry run: " + p.stderr)
        assert p.returncode == 0, p.stderr
        return p.stdout

    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "docker").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "bin" / "docker").chmod(0o755)
    env["PATH"] = "%s:%s" % (tmp_path / "bin", env["PATH"])
    assert "--label afa.lane=one" in dry("--lane", "one", AFA_LANE_NAME="parent")
    assert "--label afa.lane=parent" in dry(AFA_LANE_NAME="parent")
    assert "afa.lane" not in dry()

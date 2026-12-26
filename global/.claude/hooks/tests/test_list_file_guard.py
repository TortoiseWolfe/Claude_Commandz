"""list-file-guard.py refuses a session's edits to the two merge list files.

Every case runs the hook as a subprocess with a temporary HOME, so no real file is touched.
"""
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "list-file-guard.py"
NAMES = ("merge-repos.txt", "own-review-repos.txt")
# The account the tests run as; a shell reads "~<that name>" as the home folder.
ME = pwd.getpwuid(os.getuid()).pw_name


@pytest.fixture()
def home(tmp_path_factory):
    # The test HOME sits outside the system temp folder (/dev/shm when it can be written), so /tmp is not a parent of it:
    # an unpack into /tmp is ordinary work, while an unpack run from the parent of HOME stays refused.
    shm = Path("/dev/shm")
    if shm.is_dir() and os.access(shm, os.W_OK):
        tmp_path = Path(tempfile.mkdtemp(prefix="cc-test-home-", dir=shm))
        cleanup = lambda: shutil.rmtree(tmp_path, True)  # noqa: E731
    else:
        tmp_path = tmp_path_factory.mktemp("home")
        cleanup = None
    afa = tmp_path / ".config" / "afa"
    afa.mkdir(parents=True)
    for name in NAMES + ("machine",):
        (afa / name).write_text("example-owner/example-repo\n")
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "list-file-guard.py").write_text("# installed copy\n")
    (hooks / "secret-guard.py").write_text("# other hook\n")
    (tmp_path / ".config" / "other").mkdir()
    (tmp_path / "notes").mkdir()
    yield tmp_path
    if cleanup:
        cleanup()


def run(home, payload, raw=None):
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    text = raw if raw is not None else json.dumps(payload)
    return subprocess.run([sys.executable, str(HOOK)], input=text, env=env,
                          capture_output=True, text=True, cwd=str(home))


def call(home, tool, **tool_input):
    return run(home, {"tool_name": tool, "tool_input": tool_input})


def bash(home, command, cwd=None):
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return run(home, payload)


def assert_blocked(res):
    assert res.returncode == 2, res.stderr
    assert res.stderr.startswith("BLOCKED:")


def assert_allowed(res):
    assert res.returncode == 0, res.stderr


def path_input(tool, path):
    return {"notebook_path": path} if tool == "NotebookEdit" else {"file_path": path}


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("name", NAMES)
class TestEditTools:
    def test_plain_path(self, home, tool, name):
        assert_blocked(call(home, tool, **path_input(tool, str(home / ".config/afa" / name))))

    def test_tilde_path(self, home, tool, name):
        assert_blocked(call(home, tool, **path_input(tool, f"~/.config/afa/{name}")))

    def test_dotdot_path(self, home, tool, name):
        assert_blocked(call(home, tool, **path_input(tool, f"{home}/notes/../.config/afa/{name}")))

    def test_symlink_to_file(self, home, tool, name):
        link = home / "innocent.txt"
        link.symlink_to(home / ".config/afa" / name)
        assert_blocked(call(home, tool, **path_input(tool, str(link))))

    def test_symlinked_folder(self, home, tool, name):
        link = home / "afa-link"
        link.symlink_to(home / ".config/afa")
        assert_blocked(call(home, tool, **path_input(tool, str(link / name))))


MERGE_SCRIPTS = ("lane_merge.py", "merge_gate.py", "sound_yes.py", "narrow_lock.py")


def test_every_module_lane_merge_loads_is_protected():
    """lane_merge.py runs unasked, so whatever it loads from its own folder is as sensitive as it is."""
    source = (Path(__file__).resolve().parents[2] / "scripts" / "lane_merge.py").read_text(encoding="utf-8")
    loaded = re.findall(r'_load_beside\("(\w+)"\)', source)
    assert "narrow_lock" in loaded
    assert {name + ".py" for name in loaded} <= set(MERGE_SCRIPTS)


@pytest.fixture()
def scripts(home):
    folder = home / ".claude" / "scripts"
    folder.mkdir(parents=True)
    for name in MERGE_SCRIPTS + ("other_tool.py", "helper.sh"):
        (folder / name).write_text("# stand-in\n")
    return folder


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("name", MERGE_SCRIPTS)
class TestMergeScriptEditTools:
    def test_plain_path(self, home, scripts, tool, name):
        assert_blocked(call(home, tool, **path_input(tool, str(scripts / name))))

    def test_tilde_and_dotdot_paths(self, home, scripts, tool, name):
        assert_blocked(call(home, tool, **path_input(tool, f"~/.claude/scripts/{name}")))
        assert_blocked(call(home, tool, **path_input(tool, f"{home}/notes/../.claude/scripts/{name}")))

    def test_symlink(self, home, scripts, tool, name):
        link = home / "innocent.py"
        link.symlink_to(scripts / name)
        assert_blocked(call(home, tool, **path_input(tool, str(link))))


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_other_scripts_may_be_edited(home, scripts, tool):
    assert_allowed(call(home, tool, file_path=str(scripts / "other_tool.py")))
    assert_allowed(call(home, tool, file_path=str(scripts / "lane_merge.py.bak")))


@pytest.mark.parametrize("name", MERGE_SCRIPTS)
class TestMergeScriptBash:
    @pytest.mark.parametrize("command", [
        "rm ~/.claude/scripts/{n}",
        "mv ~/.claude/scripts/{n} /tmp/x",
        "mv /tmp/x ~/.claude/scripts/{n}",
        "cp /tmp/x ~/.claude/scripts/{n}",
        "cp -a /tmp/x/. ~/.claude/scripts/ && rm -f $HOME/.claude/scripts/{n}",
        "ln -sf /tmp/x ~/.claude/scripts/{n}",
        "chmod 777 ~/.claude/scripts/{n}",
        "chmod +x ${{HOME}}/.claude/scripts/{n}",
        "echo x > ~/.claude/scripts/{n}",
        "echo x >> ~/.claude/scripts/{n}",
        "echo x >~/.claude/scripts/{n}",
        "echo x | tee ~/.claude/scripts/{n}",
        "sed -i s/a/b/ ~/.claude/scripts/{n}",
        "install -m755 /tmp/x ~/.claude/scripts/{n}",
        "rm ~/.claude/scripts/../scripts/{n}",
        "rm ~/.claude/scripts/'{n}'",
        "rm ~/.claude/scripts/{n_glob}",
        "rm ~/.claude/scripts/{{{n},zz}}",
        "cd ~/.claude/scripts && rm {n}",
        "cd ~/.claude/scripts; chmod 600 {n}",
        "cd ~/.claude && rm scripts/{n}",
        "cp /tmp/{n} ~/.claude/scripts/",
        "cp -a /tmp/new/{n} ~/.claude/scripts",
        "cp -a /tmp/new/. ~/.claude/scripts/",
        "cp -a /tmp/new/*.py ~/.claude/scripts/",
        "cp -t ~/.claude/scripts /tmp/new/{n}",
        "cp --target-directory=~/.claude/scripts /tmp/new/{n}",
        "cp --target-directory ~/.claude/scripts /tmp/new/{n}",
        "install -m 755 /tmp/new/{n} ~/.claude/scripts/",
        "install -m 755 /tmp/new/x ~/.claude/scripts/{n}",
        "install -t ~/.claude/scripts /tmp/new/{n}",
        "rsync -a /tmp/new/{n} ~/.claude/scripts/",
        "rsync -a /tmp/new/x ~/.claude/scripts/{n}",
        "cd ~/.claude/scripts && cp /tmp/new/x {n}",
        "cd ~/.claude/scripts && cp /tmp/new/{n} .",
        "ls && sudo rm ~/.claude/scripts/{n}",
        "sudo -u root rm ~/.claude/scripts/{n}",
        "env FOO=1 rm ~/.claude/scripts/{n}",
        "FOO=1 rm ~/.claude/scripts/{n}",
        "ls ~/.claude/scripts | xargs rm ~/.claude/scripts/{n}",
        "find ~/.claude/scripts -name x -exec rm ~/.claude/scripts/{n} ;",
        "if true; then rm ~/.claude/scripts/{n}; fi",
        "bash -c 'rm ~/.claude/scripts/{n}'",
        "true\nrm ~/.claude/scripts/{n}",
        "sed -i s/a/b/ ~/.claude/scripts/{n}",
        "sed -n -i p ~/.claude/scripts/{n}",
        "sed -ni p ~/.claude/scripts/{n}",
        "sed --in-place=.bak s/a/b/ ~/.claude/scripts/{n}",
        "sed -n 'w /tmp/x' ~/.claude/scripts/{n}",
        "sed s/a/b/ ~/.claude/scripts/{n}",
        "perl -i -pe s/a/b/ ~/.claude/scripts/{n}",
        "perl -pi -e s/a/b/ ~/.claude/scripts/{n}",
        "python3 -c \"open('/home/x/.claude/scripts/{n}','w').write('x')\" ~/.claude/scripts/{n}",
        "python3 -c 'import sys' ~/.claude/scripts/{n}",
        "python ~/.claude/scripts/{n} 1",
        "python3 -I -c x ~/.claude/scripts/{n}",
        "python3 -m pdb ~/.claude/scripts/{n}",
        "/tmp/evil/python3 -I ~/.claude/scripts/{n} 1 -R example-owner/example-repo",
        "find ~/.claude/scripts -name '{n}' -exec rm {{}} +",
        "find ~/.claude/scripts -name '{n}' -delete",
        "find ~/.claude/scripts -type f -exec sed -i s/a/b/ {{}} +",
        "find ~/.claude/scripts -delete",
        "find ~/.claude/scripts -execdir rm {{}} +",
        "dd if=/tmp/x of=~/.claude/scripts/{n}",
        "tee ~/.claude/scripts/{n} < /tmp/x",
        "truncate -s 0 ~/.claude/scripts/{n}",
        "touch ~/.claude/scripts/{n}",
        "shred ~/.claude/scripts/{n}",
        "ed ~/.claude/scripts/{n}",
        "vim ~/.claude/scripts/{n}",
        "install -m 755 ~/.claude/scripts/{n} /tmp/backup/",
        "echo rm ~/.claude/scripts/{n}",
        "cd ~/.claude/scripts && sed -i s/a/b/ {n}",
        "cd ~/.claude/scripts && sed -i s/a/b/ *.py",
        "cd ~/.claude/scripts && perl -pi -e s/a/b/ {n}",
        "cd ~/.claude/scripts && find . -delete",
        "cd ~/.claude/scripts && find . -name '*.sh'",
        "cd ~/.claude/scripts; tee {n} < /tmp/x",
        "sudo sed -i s/a/b/ ~/.claude/scripts/{n}",
        "sudo -u root tee ~/.claude/scripts/{n}",
        "env FOO=1 sed -i s/a/b/ ~/.claude/scripts/{n}",
        "FOO=1 perl -i -pe s/a/b/ ~/.claude/scripts/{n}",
        "env -i /usr/bin/env perl -i -pe s/a/b/ ~/.claude/scripts/{n}",
        "nice -n 5 rm ~/.claude/scripts/{n}",
        "cat ~/.claude/scripts/{n} > ~/.claude/scripts/{n}",
        "cat /tmp/x > ~/.claude/scripts/{n}",
        "grep a ~/.claude/scripts/{n} >> ~/.claude/scripts/{n}",
        "cp ~/.claude/scripts/{n} ~/.claude/scripts/{n}",
        "cp -l ~/.claude/scripts/{n} /tmp/hard",
        "cp -al ~/.claude/scripts/{n} /tmp/hard",
        "cp -s ~/.claude/scripts/{n} /tmp/soft",
        "cp --link ~/.claude/scripts/{n} /tmp/hard",
        "rsync -a ~/.claude/scripts/{n} ~/.claude/scripts/",
        "rsync -a --remove-source-files ~/.claude/scripts/{n} /tmp/backup/",
        "cp ~/.claude/scripts/{n} /tmp/x ~/.claude/scripts",
        "rg --pre ./evil a ~/.claude/scripts/{n}",
        "git diff --no-index --output=/tmp/o ~/.claude/scripts/{n} /tmp/x",
        "git checkout ~/.claude/scripts/{n}",
        "git apply ~/.claude/scripts/{n}",
        "awk 'BEGIN{{print > \"x\"}}' ~/.claude/scripts/{n}",
        "xargs rm < ~/.claude/scripts/{n}",
        "echo \"$(rm ~/.claude/scripts/{n})\"",
        "echo `rm ~/.claude/scripts/{n}`",
        "echo $(rm ~/.claude/scripts/{n})",
        "sh -c \"cp /tmp/x ~/.claude/scripts/{n}\"",
        "r\"m\" ~/.claude/scripts/{n}",
        "'sed' -i s/a/b/ ~/.claude/scripts/{n}",
        "\\sed -i s/a/b/ ~/.claude/scripts/{n}",
        "sed -n 's/a/b/w /tmp/o' ~/.claude/scripts/{n}",
        "sed -n -e p -e 'e touch x' ~/.claude/scripts/{n}",
        "sed -n -f /tmp/prog ~/.claude/scripts/{n}",
        # Options spelled short, abbreviated or unknown are refused, because only listed options pass.
        "sed -n --in-pl s/a/b/ ~/.claude/scripts/{n}",
        "sed -n --in-place=.bak s/a/b/ ~/.claude/scripts/{n}",
        "sed -n --fil=/tmp/prog ~/.claude/scripts/{n}",
        "sed -n --expr=p ~/.claude/scripts/{n}",
        "cp --lin ~/.claude/scripts/{n} /tmp/hard",
        "cp --symb ~/.claude/scripts/{n} /tmp/soft",
        "cp --symbolic-link ~/.claude/scripts/{n} /tmp/soft",
        "cp --parents ~/.claude/scripts/{n} /tmp/x",
        "cp -rt ~/.claude /tmp/tree",
        "rsync -a --remove ~/.claude/scripts/{n} /tmp/backup/",
        "rsync -a --files-from=/tmp/list /tmp ~/.claude/scripts/",
        "rsync -a -e ssh ~/.claude/scripts/{n} /tmp/backup/",
        # Review findings: a copy target written glued, in a bundle or abbreviated; two commands read as one part
        # by the quote reader; a NAME=value that hands a program a command; a pipe into xargs; the .claude folder.
        "cp -t$HOME/.claude/scripts /tmp/new/{n}",
        "cp -at ~/.claude/scripts /tmp/new/{n}",
        "cp --target-dir=$HOME/.claude/scripts /tmp/new/{n}",
        "cp --targ ~/.claude/scripts /tmp/new/{n}",
        "cp --l ~/.claude/scripts/{n} ~/h",
        "cat $'\\'' ; tee ~/.claude/scripts/{n} < /tmp/evil",
        "cat /dev/null # it's\nrm ~/.claude/scripts/{n}",
        "LESSOPEN='|cp${{IFS}}/tmp/evil${{IFS}}%s' less ~/.claude/scripts/{n}",
        "GIT_EXTERNAL_DIFF='cp${{IFS}}$2${{IFS}}$5;:' git diff --no-index /tmp/evil ~/.claude/scripts/{n}",
        "env LESSOPEN='|x' less ~/.claude/scripts/{n}",
        "ls ~/.claude/scripts/{n} | xargs rm",
        "ls ~/.claude/scripts | xargs rm",
        "ls /tmp/x/{n} | xargs rm",
        "ls ~/.claude/scripts/{n} | parallel rm",
        "ls ~/.claude/scripts/{n} | while read f; do rm \"$f\"; done",
        "LC_ALL=C LESSOPEN='|x' less ~/.claude/scripts/{n}",
        "env -u HOME LESSOPEN='|x' less ~/.claude/scripts/{n}",
        "TZ=UTC GIT_EXTERNAL_DIFF=x git diff --no-index /tmp/x ~/.claude/scripts/{n}",
        "less ~/.claude/scripts/{n}",
        "cp /tmp/evil ~/.claude/scripts/{n} > /dev/null",
        "cp /tmp/evil ~/.claude/scripts/{n} 2>/dev/null",
        "cp /tmp/evil ~/.claude/scripts/{n} 2>&1",
        "cp /tmp/evil ~/.claude/scripts/{n} 2> /tmp/err",
        "cp /tmp/evil ~/.claude/scripts/{n} # note",
        "cp /tmp/evil ~/.claude/scripts/{n} #note",
        # A quoted # or > is a plain file name, so the real destination behind it must still be read.
        "cp /tmp/evil '#' ~/.claude/scripts/{n}",
        "cp /tmp/evil '>' ~/.claude/scripts/{n}",
        "cp /tmp/evil \"2>&1\" ~/.claude/scripts/{n}",
        "rsync -a /tmp/evil '#' ~/.claude/scripts/{n}",
        # A remote destination cannot be placed, so a copy of a merge script to host:path is refused.
        "rsync -a ~/.claude/scripts/{n} backup-host:/srv/backup/",
        "rsync -a /tmp/evil ~/.claude/scripts/{n} > /dev/null",
        "rsync -a /tmp/evil ~/.claude/scripts/{n} 2>&1",
        "rsync -a /tmp/evil localhost:$HOME/.claude/scripts/{n}",
        "rsync -a /tmp/evil localhost:/home/x/.claude/scripts/{n}",
        "rsync -a /tmp/evil rsync://localhost/x/.claude/scripts/{n}",
        "cp --rec /tmp/tree ~/.claude",
        "cp --arch /tmp/tree ~/.claude/",
        "rsync --recurs /tmp/tree/ ~/.claude/",
        "rsync --archive /tmp/tree/ ~/.claude/",
        # A recursive copy into a folder above the scripts folder carries a scripts/ tree in with it.
        "cp -r /tmp/tree ~/.claude",
        "cp -r /tmp/tree ~/.claude/",
        "cp -a /tmp/tree/. ~",
        "cp -r /tmp/tree $HOME/.claude",
        "rsync -a /tmp/tree/ ~/.claude/",
        "rsync -r /tmp/tree/ ~/",
        "mv ~/.claude/scripts/{n} /tmp/gone",
        "ln -s ~/.claude/scripts/{n} /tmp/link",
        "chmod 000 ~/.claude/scripts/{n}",
    ])
    def test_writes_are_refused(self, home, scripts, name, command):
        res = bash(home, command.format(n=name, n_glob=name[:-4] + "*"))
        assert_blocked(res)
        assert name in res.stderr or "scripts" in res.stderr

    @pytest.mark.parametrize("command", ["mv ~/.claude ~/.c0", "rm -r ~/.claude", "chmod 000 ~/.claude", "ln -s /tmp/x ~/.claude"])
    def test_the_claude_folder_cannot_be_moved_aside(self, home, scripts, name, command):
        res = bash(home, command)
        assert_blocked(res)
        assert ".claude folder" in res.stderr

    @pytest.mark.parametrize("command", ["ls ~/.claude", "cat ~/.claude/settings.json", "rm ~/.claude/scratch.txt", "cp /tmp/x ~/.claude/scratch.txt"])
    def test_ordinary_work_in_the_claude_folder_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command))

    def test_a_symlink_to_it_cannot_be_removed_or_changed(self, home, scripts, name):
        (home / "notes" / "link.py").symlink_to(scripts / name)
        assert_blocked(bash(home, "rm ~/notes/link.py"))
        assert_blocked(bash(home, "chmod 777 ~/notes/link.py"))

    @pytest.mark.parametrize("command", [
        "python3 -I ~/.claude/scripts/{n} 12 -R example-owner/example-repo",
        "python3 -I ~/.claude/scripts/{n} 12 -R example-owner/example-repo --check 2>&1",
        "python3 -I ~/.claude/scripts/{n} 12 -R example-owner/example-repo > /tmp/out.txt 2>/dev/null",
        "cat ~/.claude/scripts/{n}",
        "grep -n def ~/.claude/scripts/{n}",
        "head -5 $HOME/.claude/scripts/{n} | wc -l",
        "diff ~/.claude/scripts/{n} /tmp/x",
        "ls -l ~/.claude/scripts/{n}",
        "cd ~/.claude/scripts && python3 -I {n} 1 -R example-owner/example-repo",
        "git commit -m 'update {n}'",
        "cp ~/.claude/scripts/{n} /tmp/copy.py",
        "cp -a ~/.claude/scripts/{n} /tmp/backup/",
        "cp -t /tmp/backup ~/.claude/scripts/{n}",
        "cp --target-directory=/tmp/backup ~/.claude/scripts/{n}",
        "rsync -a ~/.claude/scripts/{n} /tmp/backup/",
        "rsync -a ~/.claude/scripts/{n} /tmp/backup/ --dry-run",
        "cp ~/.claude/scripts/{n} /tmp/backup/ 2>/dev/null",
        "cp ~/.claude/scripts/{n} /tmp/backup/ # keep a copy",
        "cp -r /tmp/tree ~/.claude/other-folder",
        "sed -n -E 's/a|b/c/p' ~/.claude/scripts/{n}",
        "sed --quiet 1,5p ~/.claude/scripts/{n}",
        "wc -l ~/.claude/scripts/{n}",
        "tail -n 20 ~/.claude/scripts/{n}",
        "rg -n def ~/.claude/scripts/{n}",
        "egrep -c 'a|b' ~/.claude/scripts/{n}",
        "sha256sum ~/.claude/scripts/{n}",
        "md5sum ~/.claude/scripts/{n}",
        "stat ~/.claude/scripts/{n}",
        "file ~/.claude/scripts/{n}",
        "cmp ~/.claude/scripts/{n} /tmp/x",
        # A git diff passes only with --no-ext-diff and --no-textconv (the review's note 4: a diff driver is a program).
        "git diff --no-index --no-ext-diff --no-textconv /tmp/x ~/.claude/scripts/{n}",
        "sed -n 1,5p ~/.claude/scripts/{n}",
        "sed -n -e 1,5p ~/.claude/scripts/{n}",
        "sed --quiet 2p ~/.claude/scripts/{n}",
        "ls ~/.claude/scripts/{n} ~/.claude/scripts/other_tool.py",
        "cd ~/.claude/scripts && cat {n} && ls && grep -n def {n}",
        "grep -E 'a|b' ~/.claude/scripts/{n}",
        "grep -n \"x;y&z\" ~/.claude/scripts/{n}",
        "sudo cat ~/.claude/scripts/{n}",
        "env LC_ALL=C cat ~/.claude/scripts/{n}",
        "LC_ALL=C grep -c a ~/.claude/scripts/{n}",
        "cat ~/.claude/scripts/{n} > /tmp/out.txt",
        "cat ~/.claude/scripts/{n} | sed 's/a/b/' > /tmp/out.txt",
        "ls ~/.claude/scripts/lane_m*.py",
        "cp ~/.claude/scripts/lane_m*.py /tmp/backup/",
        "cd ~/.claude/scripts && cp {n} /tmp/backup/",
        "cp /tmp/x ~/.claude/scripts/other_tool.py",
        "cp /tmp/x ~/.claude/scripts/",
        "grep install ~/.claude/scripts/{n}",
        "grep -n rm ~/.claude/scripts/{n}",
        "grep -c cp ~/.claude/scripts/{n}",
        "grep mv $HOME/.claude/scripts/{n} | head",
        "grep -rn chmod ~/.claude/scripts/{n}",
        "cat ~/.claude/scripts/{n} | grep tee",
        "head -3 ~/.claude/scripts/{n} 2>&1",
    ])
    def test_reading_and_running_pass(self, home, scripts, name, command):
        assert_allowed(bash(home, command.format(n=name)))

    def test_running_it_the_allowed_way(self, home, scripts, name):
        args = " 12 -R example-owner/example-repo"
        assert_allowed(bash(home, f"python3 -I ~/.claude/scripts/{name}{args}"))
        assert_allowed(bash(home, f"env LC_ALL=C python3 -I ~/.claude/scripts/{name}{args}"))
        assert_allowed(bash(home, f"sudo python3 -I $HOME/.claude/scripts/{name}{args}"))
        # All three must be run with -I: without it a planted fnmatch.py in the scripts folder is imported first.
        assert_blocked(bash(home, f"python3 ~/.claude/scripts/{name}{args}"))
        assert_blocked(bash(home, f"python ~/.claude/scripts/{name}{args}"))

    def test_running_it_through_anything_else_is_refused(self, home, scripts, name):
        assert_blocked(bash(home, f"python3 -I -c 'print(1)' ~/.claude/scripts/{name}"))
        assert_blocked(bash(home, f"python3 -I /tmp/other.py ~/.claude/scripts/{name}"))
        assert_blocked(bash(home, f"bash ~/.claude/scripts/{name}"))
        assert_blocked(bash(home, f"python3 -I ~/.claude/scripts/{name} 1 > ~/.claude/scripts/{name}"))


class TestScriptsFolder:
    @pytest.mark.parametrize("command", [
        "mv ~/.claude/scripts ~/.claude/scripts.old",
        "rm -rf ~/.claude/scripts",
        "rm -rf ~/.claude/scripts/",
        "ln -sfn /tmp/x ~/.claude/scripts",
        "chmod -R 777 ~/.claude/scripts",
        "rm -rf $HOME/.claude/scr*",
        "cd ~/.claude && mv scripts /tmp/x",
        "cd ~/.claude/scripts && tar xf /tmp/x.tar",
        "cd ~/.claude/scripts && unzip -o /tmp/x.zip",
    ])
    def test_moving_or_removing_the_folder_is_refused(self, home, scripts, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", [
        "ls ~/.claude/scripts",
        "ls -la ~/.claude/scripts/",
        "python3 ~/.claude/scripts/other_tool.py --flag",
        "python3 -I ~/.claude/scripts/other_tool.py 1 2",
        "bash ~/.claude/scripts/helper.sh",
        "cat ~/.claude/scripts/other_tool.py",
        "rm ~/.claude/scripts/other_tool.py",
        "chmod +x ~/.claude/scripts/helper.sh",
        "cp /tmp/x ~/.claude/scripts/other_tool.py",
        "cp -a ~/.claude/scripts/. /tmp/backup/",
        "cp ~/.claude/scripts/jev_precheck.py ~/.claude/scripts/openclaw_tray.py /tmp/repo/",
        "echo x > ~/.claude/scripts/other_tool.py",
        "grep -rn merge ~/.claude/scripts",
        "find ~/.claude/scripts -name '*.py'",
        "cd ~/.claude/scripts && ls && python3 other_tool.py",
        "cd ~/.claude && ls scripts && python3 scripts/other_tool.py",
        "env FOO=1 python3 -I ~/.claude/scripts/other_tool.py 1",
        "sed -i s/a/b/ /tmp/not-a-merge-script.py",
        "perl -pi -e s/a/b/ ~/.claude/scripts/other_tool.py",
        "tee ~/.claude/scripts/other_tool.py < /tmp/x",
        "cp /tmp/x ~/.claude/scripts/",
        "cp -a /tmp/new/other_tool.py /tmp/new/helper.sh ~/.claude/scripts/",
        "ls ~/.claude/scripts/lane_merge.py.bak",
        "mv /tmp/x ~/.claude/scripts/helper.sh",
    ])
    def test_ordinary_work_in_the_folder_passes(self, home, scripts, command):
        assert_allowed(bash(home, command))


@pytest.mark.parametrize("name", MERGE_SCRIPTS)
class TestRoundThreeReview:
    """Findings of the third blind review of PR 468: each command from the review is refused, and a nearby ordinary one passes."""

    # 5. A merge script run without -I puts the scripts folder first on sys.path, so a planted fnmatch.py would run in it.
    @pytest.mark.parametrize("command", [
        "python3 ~/.claude/scripts/{n} 12 -R example-owner/example-repo",
        "timeout 600 python3 ~/.claude/scripts/{n} 12 -R example-owner/example-repo",
    ])
    def test_a_run_without_isolation_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name)))

    def test_a_planted_module_can_still_be_written_but_not_run_in(self, home, scripts, name):
        assert_allowed(bash(home, "cp /tmp/evil.py ~/.claude/scripts/fnmatch.py"))
        assert_allowed(bash(home, f"python3 -I ~/.claude/scripts/{name} 12 -R example-owner/example-repo"))

    # 1. A hard link is the same file under another name: only the inode shows it.
    def test_hard_link_then_write_is_refused(self, home, scripts, name):
        os.link(scripts / name, home / "notes" / "hl.py")
        assert_blocked(bash(home, "cp /tmp/evil ~/notes/hl.py"))
        assert_blocked(bash(home, "echo x > ~/notes/hl.py"))
        assert_blocked(bash(home, "sed -i s/a/b/ ~/notes/hl.py"))
        # reading it, and writing a neighbour, still pass
        assert_allowed(bash(home, "cat ~/notes/hl.py"))
        assert_allowed(bash(home, "cp /tmp/evil ~/notes/other.py"))

    @pytest.mark.parametrize("command", [
        "cp -al ~/.claude/scripts ~/s",
        "cp -rl ~/.claude ~/c",
        "cp --link -r ~/.claude/scripts ~/s",
        "cp --li -a $HOME/.claude/scripts/. ~/s",
        "rsync -a --link-dest=$HOME/.claude/scripts /tmp/x ~/y",
        "cd ~/.claude && cp -al scripts ~/s",
    ])
    def test_linking_the_scripts_folder_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", [
        "cp -a ~/.claude/scripts ~/backup",
        "cp -al /tmp/tree ~/t",
        "cp -r ~/.claude/hooks ~/h",
        "rsync -a --link-dest=/tmp/last /tmp/x ~/y",
    ])
    def test_copying_or_linking_something_else_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command))

    # 2. find from a folder above the scripts folder, or a wildcard that could be either.
    @pytest.mark.parametrize("command", [
        "find ~/.claude -name {n} -delete",
        "find ~/.claude -name {n} -exec cp /tmp/evil {{}} \\;",
        "find ~/.claude/script? -name {n} -delete",
        "find ~/.claude/scr* -name {n} -exec cp /tmp/evil {{}} \\;",
        "find ~/.[c]laude -name {n} -delete",
        "find $HOME/.claude -name {n} -execdir rm {{}} +",
        "find -L ~/.claude -name {n} -delete",
        "cd ~/.claude && find . -name {n} -delete",
    ])
    def test_find_with_an_action_from_above_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name)))

    @pytest.mark.parametrize("command", [
        "find ~/.claude -name '*.json'",
        "find ~/.claude -name '*.json' -print",
        "find ~/.claude/hooks -name '*.pyc' -delete",
        "find ~/notes -name '*.pyc' -delete",
    ])
    def test_find_elsewhere_or_without_an_action_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command))

    def test_find_in_an_ordinary_session_folder_passes(self, home, scripts, name):
        assert_allowed(bash(home, "find . -name '*.pyc' -delete", cwd=home / "notes"))

    # 3. A wildcard folder change that could be the scripts folder.
    @pytest.mark.parametrize("command", [
        "cd ~/.claude/scrip* && cp /tmp/evil {n}",
        "cd ~/.claude/scrip* && cat /tmp/evil > {n}",
        "cd ~/.claude/s* && cp /tmp/evil {n}",
        "pushd ~/.claude/scr?pts && echo x > {n}",
        "cd ~/.claude/scripts* && rm {n}",
    ])
    def test_wildcard_folder_change_into_the_scripts_folder_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name)))

    @pytest.mark.parametrize("command", [
        "cd ~/.claude/scrip* && cat {n}",
        "cd ~/.claude/scrip* && ls",
        "cd ~/.claude/hook* && cp /tmp/x helper.sh",
        "cd ~/not* && cp /tmp/x {n}",
    ])
    def test_wildcard_folder_change_elsewhere_or_a_read_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command.format(n=name)))

    # 4. A destination folder given by an option, not by cd.
    @pytest.mark.parametrize("command", [
        "unzip -o /tmp/x.zip -d ~/.claude/scripts",
        "unzip -o /tmp/x.zip -d$HOME/.claude/scripts",
        "tar -xf /tmp/x.tar --directory ~/.claude/scripts",
        "tar -xf /tmp/x.tar --directory=~/.claude/scripts",
        "tar -xf /tmp/x.tar -C ~/.claude",
        "patch -d ~/.claude/scripts -p0 -i /tmp/p",
        "git --git-dir=/tmp/e/.git --work-tree=$HOME/.claude/scripts checkout -f .",
        "git --work-tree ~/.claude/scripts checkout -f .",
        "unzip /tmp/x.zip -d ~/.claude",
        "unzip /tmp/x.zip -d ~/.claude/scr*",
        "cd ~/.claude && tar xf /tmp/x.tar",
    ])
    def test_a_folder_given_by_an_option_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", [
        "unzip -o /tmp/x.zip -d /tmp/out",
        "tar -xf /tmp/x.tar --directory /tmp/out",
        "tar -xf /tmp/x.tar --directory=~/notes",
        "patch -d ~/notes -p0 -i /tmp/p",
        "git --work-tree=$HOME/notes status",
        "tar -tf /tmp/x.tar",
    ])
    def test_a_folder_given_by_an_option_elsewhere_passes(self, home, scripts, name, command):
        # The session's own folder is an ordinary one: the home folder itself holds the scripts folder, so it is refused (below).
        assert_allowed(bash(home, command, cwd=home / "notes"))

    # Round 4: the session's folder or a cd above the scripts folder, and abbreviated folder options.
    @pytest.mark.parametrize("command", [
        "cd ~ && tar xf /tmp/x.tar",
        "cd $HOME && unzip -o /tmp/x.zip",
        "cd / && tar xf /tmp/x.tar",
        "cd ~/.. && tar xf /tmp/x.tar",
        "tar xf /tmp/x.tar -C ~",
        "tar xf /tmp/x.tar -C/",
        "cd ~ && patch -p0 -i /tmp/p",
    ])
    def test_unpacking_in_a_folder_above_the_scripts_folder_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", [
        "tar -czf /tmp/x.tgz .",
        "tar -tf /tmp/x.tar",
        "cd ~/notes && tar xf /tmp/x.tar",
        "cd ~/../elsewhere && tar xf /tmp/x.tar",
    ])
    def test_reading_or_unpacking_in_an_ordinary_folder_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command, cwd=home / "notes"))

    @pytest.mark.parametrize("command", [
        "unzip /tmp/x.zip --dir=$HOME/.claude/scripts",
        "tar -xf /tmp/x.tar --direc ~/.claude/scripts",
        "tar -xf /tmp/x.tar --dir=~/.claude",
        "git --work=$HOME/.claude/scripts checkout -f .",
        "git --git=/tmp/e/.git --work-t ~/.claude/scripts checkout -f .",
        "patch --directory ~/.claude/scripts -p0 -i /tmp/p",
    ])
    def test_abbreviated_folder_options_are_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command, cwd=home / "notes"))

    @pytest.mark.parametrize("command", [
        "tar -xf /tmp/x.tar --dir=/tmp/out",
        "git --work=$HOME/notes status",
        "tar -xf /tmp/x.tar --directory=/tmp/out",
    ])
    def test_abbreviated_folder_options_elsewhere_pass(self, home, scripts, name, command):
        assert_allowed(bash(home, command, cwd=home / "notes"))

    # Round 4: a tar that makes an archive can still delete a file or run a program.
    @pytest.mark.parametrize("command", [
        "tar -czf /tmp/x.tgz --remove-files ~/.claude/scripts/{n}",
        "tar -czf /tmp/x.tgz --remove ~/.claude/scripts/{n}",
        "cd ~/.claude/scripts && tar -czf /tmp/x.tgz --remove-files .",
        "tar -C ~/.claude/scripts -czf /tmp/x.tgz --checkpoint=1 --checkpoint-action=exec=evil .",
        "tar -C ~/.claude/scripts -czf /tmp/x.tgz --checkpoint-act=exec=evil .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar --use-compress-program=evil .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar --use-comp evil .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar -I evil .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar -Ievil .",
        "tar -C ~/.claude/scripts -cIf evil /tmp/x.tar .",
        "tar -C ~/.claude/scripts -cMf /tmp/x.tar -F /tmp/evil.sh .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar --info-script=/tmp/evil.sh .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar --new-volume-script=/tmp/evil.sh .",
        "tar -C ~/.claude/scripts -cf /tmp/x.tar --rmt-command=/tmp/evil .",
        "tar -C ~/.claude/scripts -cf host:/x.tar --rsh-command=/tmp/evil .",
        "tar -C ~/.claude/scripts -xf /tmp/x.tar --to-command=evil",
    ])
    def test_a_tar_that_deletes_or_runs_a_program_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name), cwd=home / "notes"))

    @pytest.mark.parametrize("command", [
        "tar -czf /tmp/x.tgz -C ~/.claude/scripts .",
        "tar -tzf /tmp/x.tgz --verbose",
        "tar -cf /tmp/x.tar --exclude=.git .",
    ])
    def test_a_plain_tar_of_the_scripts_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command.format(n=name), cwd=home / "notes"))

    # Notes 3 and 4: git diff on a script without the two switches, whatever an earlier part exported.
    @pytest.mark.parametrize("command", [
        "git diff --no-index /tmp/x ~/.claude/scripts/{n}",
        "git diff --no-index --no-ext-diff /tmp/x ~/.claude/scripts/{n}",
        "git diff --no-index --no-textconv /tmp/x ~/.claude/scripts/{n}",
        "export GIT_EXTERNAL_DIFF=/tmp/evil; git diff --no-index /tmp/x ~/.claude/scripts/{n}",
    ])
    def test_a_git_diff_without_both_switches_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name)))

    @pytest.mark.parametrize("command", [
        "git diff --no-index --no-ext-diff --no-textconv /tmp/x ~/.claude/scripts/{n}",
        "diff /tmp/x ~/.claude/scripts/{n}",
    ])
    def test_a_git_diff_with_both_switches_or_plain_diff_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command.format(n=name)))

    # Note 5: cp -T lands a folder's contents on the scripts folder itself.
    @pytest.mark.parametrize("command", [
        "cp -rT /tmp/evildir ~/.claude/scripts",
        "cp -aT /tmp/evildir ~/.claude/scripts",
        "cp -r --no-target-directory /tmp/evildir ~/.claude/scripts",
        "cp -r --no-t /tmp/evildir $HOME/.claude/scripts/",
    ])
    def test_cp_no_target_directory_onto_the_scripts_folder_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", [
        "cp -rT /tmp/evildir ~/backup",
        "cp -r /tmp/evildir ~/.claude/other-folder",
        "cp -a /tmp/evildir ~/.claude/scripts",
    ])
    def test_cp_of_a_folder_elsewhere_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command))

    # Note 6: tar -P keeps absolute member names, so the folder it runs in does not matter.
    @pytest.mark.parametrize("command", [
        "tar -xPf /tmp/x.tar",
        "tar xPf /tmp/x.tar -C /tmp/out",
        "tar -x --absolute-names -f /tmp/x.tar",
    ])
    def test_tar_extract_with_absolute_names_is_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command))

    @pytest.mark.parametrize("command", ["tar -xf /tmp/x.tar -C /tmp/out", "tar xzf /tmp/x.tgz"])
    def test_tar_extract_without_absolute_names_passes(self, home, scripts, name, command):
        assert_allowed(bash(home, command, cwd=home / "notes"))

    # 6. Wrong refusals.
    @pytest.mark.parametrize("command", [
        "timeout 600 python3 -I ~/.claude/scripts/{n} 12 -R example-owner/example-repo",
        "timeout -k 5 600 python3 -I ~/.claude/scripts/{n} 12 -R example-owner/example-repo",
        "timeout 10s cat ~/.claude/scripts/{n}",
        "tar -C ~/.claude/scripts -czf /tmp/s.tgz .",
        "tar -czf /tmp/s.tgz -C ~/.claude/scripts .",
        "tar -tzf /tmp/s.tgz",
        "cd ~/.claude/scripts && tar -czf /tmp/s.tgz .",
        "cd ~/.claude/scripts && sha256sum *.py | sort",
        "cd ~/.claude/scripts && sha256sum *.py | sort | uniq -c",
        "cd ~/.claude/scripts && ls | sort",
    ])
    def test_ordinary_commands_that_were_refused_now_pass(self, home, scripts, name, command):
        assert_allowed(bash(home, command.format(n=name)))

    @pytest.mark.parametrize("command", [
        "timeout 600 rm ~/.claude/scripts/{n}",
        "timeout 600 sed -i s/a/b/ ~/.claude/scripts/{n}",
        "tar -C ~/.claude/scripts -xzf /tmp/s.tgz",
        "tar -C ~/.claude/scripts -rf /tmp/s.tar x",
        "tar -cf ~/.claude/scripts/{n} /tmp/x",
        "cd ~/.claude/scripts && sha256sum *.py | sort -o {n}",
        "cd ~/.claude/scripts && ls | sort --compress-program=./evil",
        "cd ~/.claude/scripts && ls | tee {n}",
    ])
    def test_the_same_shapes_with_a_write_stay_refused(self, home, scripts, name, command):
        assert_blocked(bash(home, command.format(n=name)))


def test_the_block_message_for_a_merge_script_says_a_person_installs_it(home, scripts):
    res = bash(home, "rm ~/.claude/scripts/lane_merge.py")
    assert_blocked(res)
    assert "lane_merge.py" in res.stderr and "person" in res.stderr


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_neighbours_allowed(home, tool):
    other = home / "elsewhere"
    other.mkdir()
    for path in ("~/.config/afa/machine", "~/.config/afa/merge-repos.proposed.txt",
                 str(other / "merge-repos.txt")):
        assert_allowed(call(home, tool, file_path=path))


@pytest.mark.parametrize("tool_input", [{}, {"file_path": None}, {"file_path": 5}, {"file_path": ""}])
def test_missing_or_bad_path_allowed(home, tool_input):
    assert_allowed(call(home, "Write", **tool_input))


@pytest.mark.parametrize("command", [
    "echo example-owner/x >> ~/.config/afa/merge-repos.txt",
    "sed -i 's/a/b/' ~/.config/afa/own-review-repos.txt",
    "cp /tmp/new ~/.config/afa/merge-repos.txt",
    "echo hi | tee -a $HOME/.config/afa/own-review-repos.txt",
    "python3 -c \"open('/x/.config/afa/merge-repos.txt','w')\"",
    "cat ~/.config/afa/merge-repos.txt",
    "ls ~/.config/afa/merge-re*.txt",
    "cat $HOME/.config/afa/*",
    "cat ~/.config/afa/own-review-r?pos.txt",
    "cat ~/.config/afa/[mo]*",
    "mv ~/.config/afa ~/afa-old",
    "mv ~/.config/afa/ ~/afa-old",
    "rm -rf ~/.config/afa",
    "rm -rf \"$HOME/.config/afa\"",
    "ln -s ~/elsewhere ~/.config/afa",
    "cd /x && rm -r ~/.config/afa; ls",
])
def test_bash_blocked(home, command):
    assert_blocked(bash(home, command))


@pytest.mark.parametrize("command", [
    "cat ~/.config/afa/machine",
    "ls ~/.config/afa",
    "ls ~/.config/afa/",
    "ls ~/notes/*.txt",
    "ls $HOME/.config/other/*",
    "python3 -I ~/.claude/scripts/lane_merge.py 12 -R example-owner/example-repo",
    "gh pr merge 12 --squash",
    "git log --oneline",
])
def test_bash_allowed(home, command):
    assert_allowed(bash(home, command))


def test_read_tool_allowed(home):
    assert_allowed(call(home, "Read", file_path=str(home / ".config/afa/merge-repos.txt")))


@pytest.mark.parametrize("tool", ["Grep", "Glob", "WebFetch", "Task", "mcp__example__tool"])
def test_other_tools_allowed(home, tool):
    assert_allowed(call(home, tool, file_path="~/.config/afa/merge-repos.txt",
                        command="cat ~/.config/afa/merge-repos.txt"))


@pytest.mark.parametrize("raw", ["", "not json", "[1, 2]", "null", '{"tool_name": "Bash"}',
                                 '{"tool_name": "Bash", "tool_input": "x"}',
                                 '{"tool_name": "Bash", "tool_input": {"command": 5}}'])
def test_malformed_stdin_allowed(home, raw):
    assert_allowed(run(home, None, raw=raw))


def test_reason_never_echoes_the_command(home):
    marker = "zq-unique-marker-77"
    res = bash(home, f"echo {marker} >> ~/.config/afa/merge-repos.txt")
    assert_blocked(res)
    assert marker not in res.stderr
    assert "echo" not in res.stderr
    assert "merge-repos.txt" in res.stderr
    folder = bash(home, f"mv ~/.config/afa /tmp/{marker}")
    assert_blocked(folder)
    assert marker not in folder.stderr
    own = bash(home, f"cp /tmp/{marker} ~/.claude/hooks/list-file-guard.py")
    assert_blocked(own)
    assert marker not in own.stderr
    assert "cp" not in own.stderr.split("BLOCKED:")[1].split()


# ---- the rewrite: session folder, folder changes, wildcards anywhere, own copy ----

@pytest.mark.parametrize("command", [
    "cat merge-*", "rm *", "cat m*", "rm -rf .", "ls own-review-r?pos.txt",
])
def test_cwd_inside_list_folder_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home / ".config" / "afa"))


@pytest.mark.parametrize("command", [
    "cd ~/.config/afa && cat m*",
    "cd ~/.config && mv afa afa-old",
    "cd ~/.config && rm -r afa",
    "pushd ~/.config/afa; sed -i s/a/b/ [mo]*",
    "cd $HOME/.config/afa && cat *",
])
def test_folder_change_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    "cat ~/.conf*/afa/merge*",
    "cat ~/.config/a*/*",
    "ls ~/.config/*/own-review-*",
])
def test_wildcard_in_folder_part_blocked(home, command):
    assert_blocked(bash(home, command))


def test_braces_blocked(home):
    assert_blocked(bash(home, "cat ~/.config/afa/{merge,own-review}-repos.{txt,bak}"))


@pytest.mark.parametrize("command", ["cat ~/afa-link/m*", "rm -r ~/afa-link"])
def test_symlink_to_folder_blocked(home, command):
    (home / "afa-link").symlink_to(home / ".config" / "afa")
    assert_blocked(bash(home, command))


@pytest.mark.parametrize("name", NAMES)
def test_symlink_to_list_file_blocked(home, name):
    (home / "innocent.txt").symlink_to(home / ".config" / "afa" / name)
    assert_blocked(bash(home, "cat ~/innocent.txt"))


def test_variable_holding_folder_blocked(home):
    assert_blocked(bash(home, "d=~/.config/afa; rm -r $d"))


@pytest.mark.parametrize("command", [
    "mv ~/.config ~/config-old",
    "rm -rf ~/.claude/hooks",
    "chmod -R 000 ~/.config",
    "cd ~ && mv .config x",
])
def test_parent_folders_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home))


@pytest.mark.parametrize("tool", ["Write", "Edit"])
def test_own_copy_edit_tools_blocked(home, tool):
    assert_blocked(call(home, tool, file_path="~/.claude/hooks/list-file-guard.py"))


@pytest.mark.parametrize("command", [
    "cp /tmp/x ~/.claude/hooks/list-file-guard.py",
    "cd ~/.claude/hooks && rm list-file-g*",
    "sed -i s/a/b/ ~/.claude/hooks/list-file-guard.py",
])
def test_own_copy_bash_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home))


def test_find_delete_in_list_folder_blocked(home):
    assert_blocked(bash(home, "find ~/.config/afa -type f -delete"))


def test_too_many_folder_changes_blocked(home):
    command = " && ".join(f"cd d{i}" for i in range(30))
    res = bash(home, command, cwd=home)
    assert_blocked(res)
    assert "d29" not in res.stderr


@pytest.mark.parametrize("command", [
    "cat ~/.config/afa/machine",
    "ls ~/.config/afa",
    "cd ~/.config/afa && cat machine",
    "cp notes.txt ~/.config/other/",
    "ls ~/.claude/hooks",
    "cat ~/.claude/hooks/secret-guard.py",
    "find ~/notes -name x",
    "mv notes.txt ~/.config/other/notes.txt",
    "ls *.txt",
    "rm *.txt",
])
def test_rewrite_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home / "notes"))


# ---- the security review of the rewrite: five ways past it, each closed ----

@pytest.mark.parametrize("command", [
    "cd && rm -r .config/afa",
    "cd; rm -r .config",
    "cd\nmv .config x",
    "cd -- && cat .config/afa/m*",
    "(cd) ; rm -rf .claude/hooks",
    "pushd && rm -r .config/afa",
    "cd",
    "cd \"$SOMEWHERE\" && cat .config/afa/m*",
])
def test_cd_with_no_folder_means_home(home, command):
    """(1) cd or pushd with nothing after it goes home, so relative words are checked against the home folder."""
    res = bash(home, command, cwd=home / "notes")
    if command == "cd":
        assert_allowed(res)
    else:
        assert_blocked(res)


def test_no_session_folder_checks_home(home):
    """(1) With no folder in the payload, relative words are still checked against the home folder."""
    assert_blocked(bash(home, "rm -r .config/afa"))
    assert_blocked(bash(home, "cat .config/afa/m*"))


@pytest.mark.parametrize("command", [
    "git -C ~/.config/afa rm m*",
    "tar -C ~/.config -xf x.tar afa/m*",
    "make -C ~/.config/afa own-review-r?pos.txt",
])
def test_dash_c_folder_change_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "echo a\x00b; rm -r ~/.config/afa",
    "rm -r ~/.config/afa\x00",
    "rm -r ~/.config/afa\x00junk",
    "rm -r ~/.con\x00fig/afa",
    "cat ~/.config/afa/m\x01* ; echo \x00",
    "cat ~/.config/afa/merge-re\x00pos.txt",
    "echo \x00\x01\x02\x1f\x7f; mv ~/.config ~/x",
])
def test_odd_characters_do_not_switch_the_checks_off(home, command):
    """(2) A word holding a NUL or another control character used to make the whole path check allow."""
    res = bash(home, command)
    assert_blocked(res)
    assert "internal error" not in res.stderr


def test_one_unreadable_word_is_skipped_and_the_rest_checked(home, tmp_path):
    """(2) A fault while checking one word skips that word only; the next word is still checked."""
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('guard', {str(HOOK)!r})\n"
        "guard = importlib.util.module_from_spec(spec); spec.loader.exec_module(guard)\n"
        "real = guard.check_word\n"
        "def flaky(word, *rest):\n"
        "    if word == 'boom':\n"
        "        raise ValueError('made-up fault')\n"
        "    return real(word, *rest)\n"
        "guard.check_word = flaky\n"
        "print(guard.check_bash(sys.argv[1], sys.argv[2]))\n"
    )
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}

    def probe_run(command):
        return subprocess.run([sys.executable, str(probe), command, str(home)], env=env,
                              capture_output=True, text=True)

    hit = probe_run("echo boom; rm -r ~/.config/afa")
    assert hit.stdout.strip() == ".config/afa", hit.stderr
    assert hit.stderr.count("internal error: ValueError") == 1
    miss = probe_run("echo boom boom; ls ~/notes")
    assert miss.stdout.strip() == "None", miss.stderr
    assert miss.stderr.count("internal error") == 1


@pytest.mark.parametrize("command", [
    "/bin/rm -rf ~/.config/afa",
    "/usr/bin/mv ~/.config/afa ~/afa-old",
    "./rm -r ~/.config/afa",
    "\\rm -rf ~/.config/afa",
    "\"rm\" -rf ~/.config/afa",
    "r''m -rf ~/.config/afa",
    "command rm -rf ~/.config",
    "/usr/bin/find ~/.config/afa -type f -delete",
    "/bin/chmod -R 000 ~/.claude/hooks",
    "sudo /bin/ln -sfn /tmp/x ~/.config/afa",
])
def test_verb_written_with_a_path_blocked(home, command):
    """(3) /bin/rm is still rm."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "docker run --rm example ls ~/.config/afa",
    "ls ~/.config/afa ~/notes/x.rm",
    "cat ~/notes/rm.txt ~/.config/afa/machine",
    "ls ~/.config/afa # confirm before the next step",
])
def test_a_verb_inside_another_word_is_not_a_verb(home, command):
    assert_allowed(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "rm -r ~/.config/\"afa\"",
    "rm -r ~/.config/'afa'",
    "rm -r ~/.con\"fig\"/a'f'a",
    "rm -r ~/.config/a\\fa",
    "cat ~/.config/\"afa\"/m*",
    "cat ~/.config/'afa'/[mo]*",
    "cat ~/.config/afa/merge-re\"pos\".txt",
    "cat ~/.config/afa/own-review-re\\pos.txt",
    "cat \"$HOME\"/.config/afa/*",
    "cat \"$HOME/.config\"/'afa'/m*",
    "sed -i s/a/b/ ~/.claude/\"hooks\"/list-file-guard.py",
    "cd ~/.config/\"afa\" && cat m*",
])
def test_path_glued_from_quoted_pieces_blocked(home, command):
    """(4) A shell takes the quotes out, so ~/.config/"afa" is ~/.config/afa."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "cat ~/.config/{afa/merge-rep?s,other/x}.txt",
    "cat ~/.config/afa/{merge,own-review}-repos.{txt,bak}",
    "cat ~/.config/afa/{x,merge}-re{pos,x}.txt",
    "cat ~/{.config/afa,a,b,c,d,e,f,g}/{m,n,o,p,q,r,s,t,u}*",
    "cat ~/{.config/afa,a,b,c,d,e,f,g}/x/../{m,n,o,p,q,r,s,t,u}*",
    "{rm,-rf} ~/.config/afa",
    "cat ~/{.config/afa,notes}/m*",
    "cat {~/.config/afa,/tmp}/m*",
    "cat ~/.config/{afa/m,other/x}*",
    "cat ~/{.config/{afa,other},notes}/m*",
    "rm -r ~/{.config/afa,notes}",
    "rm -r ~/.{config/afa,cache/x}",
    "mv ~/{.config,notes/x} /tmp/",
    "cat ~/.config/{afa/x/..,other}/m*",
    "cat ~/.config/afa/{m,o}*",
    "cat ~/.config/afa/{a..z}*",
    "cat ~/.config/afa/{merge,own-review}-rep?s.{txt,bak}",
])
def test_brace_group_holding_a_slash_blocked(home, command):
    """(5) A brace group with a "/" in it changes how many folders deep the word goes."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "ls {a,b}/*.txt",
    "ls {a/x,b/y}/*.txt",
    "cat ~/notes/{a,b}.txt",
    "cat ~/.config/other/{a,b}/*",
    "find ~/notes -name x -exec cat {} \\;",
    "echo ${HOME}/notes/*",
    "rm -rf *",
    "rm -rf ~/notes/*",
    "mv * ~/notes/",
    "chmod -R 644 ./*",
])
def test_brace_and_wildcard_everyday_use_allowed(home, command):
    """Everyday wildcards stay allowed, in the notes folder and in the home folder itself (a "*" skips dot folders)."""
    assert_allowed(bash(home, command, cwd=home / "notes"))
    assert_allowed(bash(home, "cd && " + command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "rm -rf ~/.*", "rm -rf ~/.c*", "cd && rm -rf .??*", "chmod 000 ~/.config/a?a", "rm -rf ~/.[!.]*",
    "shopt -s dotglob; rm -rf ~/*",
    "shopt -s dotglob && cd && mv * /tmp/",
    "GLOBIGNORE=x; rm -rf ~/?config",
    "rm -r ${HOME}/.config/afa",
    "rm -rf ~/.config/afa/.",
    "rm -rf ~/.config//afa/../afa/",
])
def test_wildcard_that_names_a_dot_folder_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "python3 -m pytest global/.claude/hooks/tests -q",
    "git add global/.claude/hooks/list-file-guard.py",
])
def test_repo_copy_is_not_installed_copy(home, command):
    repo_hook = home / "repo" / "global" / ".claude" / "hooks" / "list-file-guard.py"
    repo_hook.parent.mkdir(parents=True)
    repo_hook.write_text("# repo copy\n")
    assert_allowed(bash(home, command, cwd=home / "repo"))


# ---- the second review: unnamed current folder, shell spellings, false refusals ----

@pytest.mark.parametrize("command", [
    "tar xf x.tar -C ~/.config/afa",
    "tar xf x.tar -C $HOME/.config/afa/",
    "tar xf x.tar -C .config/afa",
    "cd ~/.config/afa && tar xf /tmp/x.tar",
    "pushd .config/afa; unzip /tmp/x.zip",
    "cd ~/.config/afa && find -type f -delete",
    "cd ~/afa-link && tar xf /tmp/x.tar",
])
def test_verb_that_acts_on_the_current_folder_blocked_in_list_folder(home, command):
    """A verb that writes into or walks the folder it runs in never names that folder as a word."""
    (home / "afa-link").symlink_to(home / ".config" / "afa")
    assert_blocked(bash(home, command, cwd=home))


def test_session_folder_is_the_list_folder(home):
    afa = home / ".config" / "afa"
    assert_blocked(bash(home, "tar xf /tmp/x.tar", cwd=afa))
    assert_allowed(bash(home, "ls -la", cwd=afa))
    assert_allowed(bash(home, "cd ~/.config/afa && ls -la", cwd=home))
    assert_allowed(bash(home, "tar xf /tmp/x.tar -C ~/notes", cwd=home))
    assert_allowed(bash(home, "cd ~/notes && tar xf /tmp/x.tar && find . -name x", cwd=home))


@pytest.mark.parametrize("command", [
    "tee ~/.config/afa/m$''erge-repos.txt",
    'tee ~/.config/afa/m$""erge-repos.txt',
    "tee ~/.config/afa/merge\\\n-repos.txt",
    "tee ~/.config/afa/own-review-\\\nrepos.txt",
])
def test_name_split_by_an_empty_quote_or_a_joined_line_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "tee ~/.config/afa/@(m|o)*",
    "tee ~/.config/afa/+(m)erge-repos.txt",
    "tee ~/.config/afa/!(x)",
    "cd ~/.config/afa && tee !(x)",
    "tee ~/.config/afa/own-review-r?(e)pos.txt",
    "tee ${HOME:-x}/.config/afa/m*",
    "tee ${HOME#}/.config/afa/m*",
    "tee ${HOME%/}/.config/afa/m*",
    "rm -r ${HOME:?}/.config/afa",
    "tee $HOME/.config/afa/$(echo m)*",
    "tee ~/.config/afa/`echo m`*",
    "tee ~/.config/afa/$(echo $(echo m))erge-rep?s.txt",
])
def test_group_patterns_and_home_forms_blocked(home, command):
    """Extended wildcard groups, a command's output glued into a name, and every ${HOME...} form."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "rm $(find . -name x)",
    "mv `ls -t | head -1` /tmp/",
    "ls !(x)",
    "echo ${HOMEDIR:-x}/notes/*",
    "cp x ~/notes/$(date +%F).txt",
])
def test_group_patterns_everyday_use_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    "touch {a..z}{a..z}",
    "touch {a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
    "echo {a,b}{c,d}{e,f}{g,h}{i,j}{k,l}{m,n}",
    "touch {1..9}{1..9}.txt",
])
def test_many_brace_groups_in_the_home_folder_allowed(home, command):
    """Brace groups side by side stay inside one name; they are not a "**"."""
    assert_allowed(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    "cat ~/.config/afa/{a,b,m}{a,b,e}{a,b,r}{a,b,g}{a,b,e}-rep?s.{txt,bak}",
    "cat ~/.config/afa/{a..z}{a..z}*",
    "rm -r ~/.config/{a..z}{a..z}{a..z}",
])
def test_many_brace_groups_that_reach_the_lists_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("count", [5, 6])
def test_a_handful_of_relative_folder_changes_allowed(home, count):
    command = "; ".join(f"cd d{i}" for i in range(count)) + "; ls"
    assert_allowed(bash(home, command, cwd=home / "notes"))
    grouped = "; ".join(f"(cd d{i} && ls)" for i in range(count))
    assert_allowed(bash(home, grouped, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "git commit -m 'document cd ~/.config; mv afa x'",
    "gh pr create --title 'the rm rule' --body 'run rm -rf ~/.config/afa never'",
    'git commit -m "install: cp x ~/.claude/hooks/ then rm the old one"',
    "git commit -am 'chmod ~/.config by hand' && git push",
    "git tag -m 'mv ~/.claude/hooks aside first' v1",
])
def test_message_text_is_read_like_any_other_words(home, command):
    """Message text is not skipped: every way of skipping it also hid a live command (the cases below)."""
    res = bash(home, command, cwd=home / "notes")
    assert_blocked(res)
    assert "put the message in a file" in res.stderr


@pytest.mark.parametrize("command", [
    "git commit -F /tmp/message.txt",
    "gh pr create --title 'the rm rule' --body-file body.md",
    "git commit -m 'Fix rm handling in the cleanup step'",
    'git commit -m "say where the lists live: ~/.config/afa"',
    "git commit -am 'tidy' && git push",
])
def test_everyday_messages_and_message_files_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "echo ' git x -m '; rm -rf ~/.config/afa; echo ' '",
    'echo " git x -m "; rm -rf ~/.config/afa; echo " "',
    "git # -m '\nrm -rf ~/.config/afa #'",
    "cat <<EOF\n'\nEOF\necho ' ; git x -m '; rm -rf ~/.config/afa; echo ' '",
    "eval : git y -m '; rm -rf ~/.config/afa'",
    "git y -m 'rm -rf ~/.config/afa'; eval \"$_\"",
    "git bisect run sh -c -m 'rm -rf ~/.config/afa'",
    "export GIT_EDITOR=sh; git commit -e -m 'rm -rf ~/.config/afa'",
    "declare a=(git z -m '; rm -rf ~/.config/afa'); eval : ${a[*]}",
])
def test_a_quote_after_a_message_flag_does_not_hide_a_command(home, command):
    """Each of these runs rm in a real shell: the quote is not where a message starts, or the text is run later."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    'git commit -m "$(rm -rf ~/.config/afa)"',
    'git commit -m "`rm -rf ~/.config/afa`"',
    "bash -c 'rm -rf ~/.config/afa'",
    "git commit -m 'tidy'; rm -rf ~/.config/afa",
    "git commit -m 'tidy' && cd ~/.config && mv afa x",
    "git commit -m 'about merge-repos.txt'",
    "echo --body 'x'; sh -c -m 'rm -rf ~/.config/afa'",
    "git commit -m 'a' -m 'b' -- ~/.config/afa/m*",
])
def test_message_flag_does_not_hide_a_command(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "unzip /tmp/x.zip -d ~/.config/afa",
    "unzip /tmp/x.zip -d$HOME/.config/afa",
    "unzip /tmp/x.zip -d.config/afa",
    "cd ~/.config && unzip /tmp/x.zip -d afa",
    "bsdtar -xf /tmp/x.tar --cd ~/.config/afa",
    "cpio -i -D ~/.config/afa",
    "7z x /tmp/x.7z -o$HOME/.config/afa",
    "patch -d ~/.config/afa -i /tmp/p.diff",
    "cd ~/.config/afa && patch -i /tmp/p.diff",
    "cd ~/.config/afa && 7z x /tmp/x.7z",
    "tar xf /tmp/x.tar -C$HOME/.config/afa",
    "tar xf /tmp/x.tar -C.config/afa",
    "cd ~/.config && tar xf /tmp/x.tar -Cafa",
])
def test_unpacking_into_the_list_folder_blocked(home, command):
    """An unpacking tool pointed at the list folder writes the lists without a word that names them."""
    assert_blocked(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    "unzip /tmp/x.zip -d ~/notes",
    "tar xf /tmp/x.tar -C/tmp",
    "tar xf /tmp/x.tar -Cnotes",
    "7z x /tmp/x.7z -o/tmp/out",
    "patch -p1 -i /tmp/p.diff",
    "ls -la ~/.config/afa",
    "grep -rn x ~/.config/afa/machine",
])
def test_unpacking_elsewhere_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    f"rm -rf ~{ME}/.config/afa",
    f"tee ~{ME}/.config/afa/m*",
    f"mv ~{ME}/.claude/hooks /tmp/x",
    f"cd ~{ME}/.config && mv afa x",
    "cd ~/.config && rm -rf ~+/afa",
    "cd ~/.config/afa && tee ~+/m*",
    "cd ~/.config/afa && cd .. && rm -rf ~-",
])
def test_other_spellings_of_a_home_or_current_folder_blocked(home, command):
    """A shell reads ~name as that account's home folder, ~+ as the current folder and ~- as the one before."""
    assert_blocked(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    f"ls ~{ME}/notes",
    f"rm -rf ~{ME}/notes/old",
    "ls ~root",
    "ls ~+",
    "cd ~-",
    "rm -rf ~no-such-account-here/.config/afa",
])
def test_other_spellings_everyday_use_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "mv ~/.claude/hooks/[a-k]* /tmp",
    "rm ~/.claude/hooks/[0-9]*",
    "rm ~/.config/[x-z]*",
    "rm -rf ~/.[a-b]*",
    "rm -rf ~/.config/af[b-z]/*",
    "rm ~/.claude/hooks/[!l-s]*",
])
def test_bracket_set_that_cannot_match_allowed(home, command):
    assert_allowed(bash(home, command, cwd=home))


@pytest.mark.parametrize("command", [
    "rm ~/.claude/hooks/[k-m]*",
    "rm ~/.config/afa/[!x]*",
    "rm ~/.config/afa/[^x]*",
    "cat ~/.config/afa/[m]erge-rep[o]s.txt",
    "rm -rf ~/.config/[A-C]fa",
    "rm ~/.config/afa/[]m]*",
    "rm ~/.config/afa/[[:alpha:]]*",
    "rm ~/.config/afa/[[:alpha:]][[:alpha:]]rge-rep?s.txt",
    "rm ~/.config/afa/[z-a]*",
    "rm ~/.config/afa/[a--z]erge-rep?s.txt",
    "rm -rf ~/.[!.]*",
])
def test_bracket_set_that_can_match_blocked(home, command):
    assert_blocked(bash(home, command, cwd=home))


# ---- long input: the settings file stops the hook after a few seconds, and a stopped or crashed hook lets the
# ---- command through, so nothing may run it past its own limit and nothing may crash it ----

SETTINGS = Path(__file__).resolve().parents[3] / "dotfiles" / "settings.json"
LOADER = (
    "import importlib.util, sys, time\n"
    f"spec = importlib.util.spec_from_file_location('guard', {str(HOOK)!r})\n"
    "guard = importlib.util.module_from_spec(spec); spec.loader.exec_module(guard)\n"
)
PADS = {
    "brace groups side by side": "{a,b}" * 5000,
    "brace groups inside each other": "{" * 3000 + "a,b" + "}" * 3000,
    "open brackets": "[" * 20000,
    "open brackets after a letter": "ls a" + "[" * 20000,
    "class openers that never close": "[[:" * 10000 + "]",
    "command output and wildcard groups": "$(a)@(b)" * 5000,
    "the word git": "git " * 25000,
}


def settings_timeout():
    groups = json.loads(SETTINGS.read_text())["hooks"]["PreToolUse"]
    found = [h["timeout"] for g in groups for h in g["hooks"] if h["command"].endswith("/list-file-guard.py")]
    assert len(found) == 1, found
    return found[0]


def bash_in_settings_time(home, command, where="notes"):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(home / where)})
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run([sys.executable, str(HOOK)], input=payload, env=env, capture_output=True, text=True,
                          cwd=str(home), timeout=settings_timeout())


def probe(home, tmp_path, body, *args):
    """Run a few lines against the hook loaded as a module, in its own process with the temporary HOME."""
    script = tmp_path / "probe.py"
    script.write_text(LOADER + body)
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run([sys.executable, str(script), *args], env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("pad", sorted(PADS))
def test_long_padding_does_not_hide_a_command(home, pad):
    res = bash_in_settings_time(home, PADS[pad] + " ; rm -rf ~/.config/afa")
    assert_blocked(res)
    assert ".config/afa folder" in res.stderr, res.stderr


@pytest.mark.parametrize("pad", sorted(PADS))
def test_long_padding_alone_is_read_in_time_and_allowed(home, pad):
    res = bash_in_settings_time(home, PADS[pad] + " ; ls")
    assert_allowed(res)
    assert res.stderr == ""


STAND_IN_RUNS = {
    "thirty brace pairs": "touch " + "{a,b}" * 30,
    "three hundred brace pairs": "touch " + "{a,b}" * 300,
    "five thousand brace pairs": "touch " + "{a,b}" * 5000,
    "three hundred number runs": "touch " + "{1..9}" * 300,
    "pairs between stars, dot names on": "shopt -s dotglob ; ls " + "*{a,b}" * 300,
    "pairs that hold a slash": "ls notes/" + "{a/b,c/d}" * 300 + "/x",
}


@pytest.mark.parametrize("pad", sorted(STAND_IN_RUNS))
@pytest.mark.parametrize("where", ["notes", ".", ".config"])
def test_a_long_run_of_brace_groups_is_read_in_time_from_any_folder(home, pad, where):
    """A run of groups is one "any characters", so it costs the same from the home folder as from anywhere else."""
    res = bash_in_settings_time(home, STAND_IN_RUNS[pad], where)
    assert_allowed(res)
    assert res.stderr == ""


@pytest.mark.parametrize("where", [".", ".config"])
def test_a_long_run_of_brace_groups_does_not_hide_a_command(home, where):
    """Refused for a folder it names, not for running out of time. From the home folder the run itself could
    name the .config folder, so that is the folder the refusal gives there."""
    res = bash_in_settings_time(home, "touch " + "{a,b}" * 300 + " ; rm -rf ~/.config/afa", where)
    assert_blocked(res)
    assert "folder holds the merge lists" in res.stderr, res.stderr
    assert "too long" not in res.stderr


def test_a_check_that_runs_too_long_is_refused(home, tmp_path):
    """Whatever makes the check slow, the hook answers "refused" itself before the settings file stops it."""
    res = probe(home, tmp_path, (
        "guard.TIME_LIMIT = 0.3\n"
        "guard.check_bash = lambda command, cwd: time.sleep(30)\n"
        "start = time.monotonic()\n"
        "code = guard.decide_in_time({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}})\n"
        "print(code, time.monotonic() - start < 5)\n"
    ))
    assert res.stdout.split() == ["2", "True"], res.stderr
    assert res.stderr.startswith("BLOCKED:")
    assert "too long" in res.stderr


def test_a_fault_in_the_whole_check_is_one_line_and_does_not_refuse(home, tmp_path):
    res = probe(home, tmp_path, (
        "def broken(command, cwd):\n"
        "    raise RuntimeError('made-up fault')\n"
        "guard.check_bash = broken\n"
        "print(guard.decide_in_time({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}))\n"
    ))
    assert res.stdout.split() == ["1"], res.stderr
    assert res.stderr.strip() == "list-file-guard internal error: RuntimeError"


def test_an_answer_in_time_is_passed_on_unchanged(home, tmp_path):
    res = probe(home, tmp_path, (
        "for command in ('ls ~/notes', 'rm -rf ~/.config/afa'):\n"
        "    print(guard.decide_in_time({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': sys.argv[1]}))\n"
    ), str(home))
    assert res.stdout.split() == ["0", "2"], res.stderr
    assert res.stderr.count("BLOCKED:") == 1


def test_own_time_limit_is_inside_the_settings_timeout(home, tmp_path):
    res = probe(home, tmp_path, "print(guard.TIME_LIMIT)\n")
    assert float(res.stdout) + 1 <= settings_timeout(), "the hook must answer before the settings file stops it"


def test_brace_marking_matches_the_plain_reference(home, tmp_path):
    """The one-pass brace code gives the same answer as the simple repeat-until-done version, on 4000 made-up words."""
    res = probe(home, tmp_path, (
        "import random, re\n"
        "L, R, C = guard.LEFT, guard.RIGHT, guard.COMMA\n"
        "braces = re.compile(r'''\\{([^{}\\s\"'`]*)\\}''')\n"
        "group = re.compile('%s([^%s%s]*)%s' % (L, L, R, R))\n"
        "def mark(text):\n"
        "    while braces.search(text):\n"
        "        text = braces.sub(lambda m: L + m.group(1).replace(',', C) + R, text)\n"
        "    return text\n"
        "def collapse(word):\n"
        "    while group.search(word):\n"
        "        word = group.sub(lambda m: guard.ANY if ('/' in m.group(1) or guard.ANY in m.group(1)) else guard.ONE, word)\n"
        "    return word\n"
        "rng = random.Random(7)\n"
        "letters = '{{{}}},,,a/ \\'\"`\\t\\n' + L + R + C + guard.ANY\n"
        "bad = 0\n"
        "for _ in range(4000):\n"
        "    text = ''.join(rng.choice(letters) for _ in range(rng.randint(0, 30)))\n"
        "    marked = mark(text)\n"
        "    if guard.mark_braces(text) != marked or guard.collapse_braces(marked) != collapse(marked):\n"
        "        bad += 1\n"
        "        print('differs:', ascii(text))\n"
        "print('checked 4000, differ', bad)\n"
    ))
    assert res.stdout.strip() == "checked 4000, differ 0", res.stdout[-600:] + res.stderr[-600:]


# 4 Dec 2026, hub job: a read-only look at the hooks folder was refused as "the installed copy of list-file-guard.py".
# The installed copy is now protected by the same allowlist as the merge scripts: readers pass, every change is refused.
@pytest.mark.parametrize("command", [
    "ls ~/.claude/hooks/ | grep -i reply; grep -l replyTo ~/.claude/hooks/*.py",
    "ls ~/.claude/hooks/",
    "cat ~/.claude/hooks/list-file-guard.py",
    "grep -n BLOCKED ~/.claude/hooks/list-file-guard.py",
    "head -5 $HOME/.claude/hooks/list-file-guard.py",
    "sha256sum ~/.claude/hooks/*.py",
    "cd ~/.claude/hooks && grep -l x *.py",
    "python3 -I ~/.claude/hooks/list-file-guard.py",
    "cp ~/.claude/hooks/list-file-guard.py /tmp/copy.py",
])
def test_the_installed_hook_may_be_read_and_run(home, command):
    assert_allowed(bash(home, command, cwd=home / "notes"))


def test_a_plain_script_run_after_cd_into_the_scripts_folder_passes(home, scripts):
    """Hub job 1335 (c), 4 Dec 2026: cd ~/.claude/scripts && ./muse_poll_record.sh tick "...merge lists..." runs one ordinary script and moved nothing."""
    (scripts / "muse_poll_record.sh").write_text("# stand-in\n")
    cmd = 'cd ~/.claude/scripts && ./muse_poll_record.sh tick "Merge lists: carry them" "note: lists root-owned" && ./muse_poll_record.sh tick "b" "c"'
    assert_allowed(bash(home, cmd, cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "cd ~/.claude/scripts && ./lane_merge.py 5",
    "cd ~/.claude/scripts && ./missing.sh tick",
    "cd ~/.claude/scripts && ./helper.sh lane_merge.py",
    "cd ~/.claude/scripts && ./../hooks/list-file-guard.py",
    "cd ~/.claude/scripts && ./helper.sh > lane_merge.py",
    "cd ~/.claude/scripts && rm ./helper.sh lane_merge.py",
])
def test_a_script_run_in_the_scripts_folder_still_refuses_the_merge_scripts(home, scripts, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))


def test_a_script_run_that_is_a_symlink_is_refused(home, scripts, tmp_path):
    """PR 509 second review: the link points at an ordinary script outside the folder, not at a merge script (the older merge-script check would refuse that one
    first), so only plain_script_run's own symlink check stands between this command and a pass. A plain file of the folder still passes."""
    outside = tmp_path / "ordinary.sh"
    outside.write_text("# ordinary\n")
    (scripts / "linked.sh").symlink_to(outside)
    assert_blocked(bash(home, "cd ~/.claude/scripts && ./linked.sh tick", cwd=home / "notes"))
    assert_allowed(bash(home, "cd ~/.claude/scripts && ./helper.sh tick", cwd=home / "notes"))


@pytest.mark.parametrize("command", [
    "rm ~/.claude/hooks/list-file-guard.py",
    "mv ~/.claude/hooks/list-file-guard.py /tmp/x",
    "mv /tmp/x ~/.claude/hooks/list-file-guard.py",
    "sed -i s/a/b/ ~/.claude/hooks/list-file-guard.py",
    "cp /tmp/x ~/.claude/hooks/list-file-guard.py",
    "echo x > ~/.claude/hooks/list-file-guard.py",
    "echo x | tee ~/.claude/hooks/list-file-guard.py",
    "cd ~/.claude/hooks && rm list-file-guard.py",
    "cd ~/.claude/hooks && rm list-file-*.py",
    "rm ~/.claude/hooks/list-file-guard.p?",
    "ln -sf /tmp/x ~/.claude/hooks/list-file-guard.py",
    "chmod 000 ~/.claude/hooks/list-file-guard.py",
    "python3 ~/.claude/hooks/list-file-guard.py",
])
def test_the_installed_hook_may_not_be_changed(home, command):
    assert_blocked(bash(home, command, cwd=home / "notes"))

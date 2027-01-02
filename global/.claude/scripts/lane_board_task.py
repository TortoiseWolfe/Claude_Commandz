#!/usr/bin/env python3
"""Serve the lane board at http://localhost:8421 from a container, and keep it fresh with one Windows task, \\AFA\\LaneBoard.

    lane_board_task.py build [FOLDER]   build the image lane-board:latest from the lane-board folder as it is at the commit the scripts were last
                                        installed from, archived out of git read-only into a temporary folder (the checkout and its branch are never
                                        read or touched; with no install record, the checkout's own folder)
    lane_board_task.py up               start the container lane-board (create it if missing); it only sees the web folder, read-only. When the
                                        page at the installed commit differs from the one the image was built from, it rebuilds the image and
                                        replaces the container first, so a merged page change reaches the address. When the engine does not
                                        answer and has not answered since Linux started, it asks Windows to open Docker Desktop (not elevated,
                                        through explorer.exe), at most 3 times, and never while the disk squeeze is at work or Docker Desktop is
                                        already open. Once the engine has answered, a later closure is left alone until Linux starts again
    lane_board_task.py refresh         run lane_board.py tick --full --keep-github, then copy model.json into ~/.claude/state/lane-board/web/
    lane_board_task.py run              up, then refresh: what the Windows task runs, every 5 minutes (a repeating time trigger carries on after a reboot; a logon trigger needs administrator rights)
    lane_board_task.py install          register \\AFA\\LaneBoard (idempotent, schtasks /F); xml prints the task, registers nothing
    lane_board_task.py url              print the address

Use when: installing, re-registering or checking the lane board page that opens from Edge or the terminal (Jonathan, 9 Dec 2026: "it's useless to me ... what's visual about a wall of text").

The page itself (lane-board/ in the Claude_Commandz repo) reads data/model.json every minute. The container is bound to 127.0.0.1 only and sees one
folder, ~/.claude/state/lane-board/web, which holds model.json and next.json and nothing else. Set LANE_BOARD_HOME to run against a made-up home.
"""
import contextlib
import datetime
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gh_room  # noqa: E402
TASK = "\\AFA\\LaneBoard"
CONTAINER = "lane-board"
IMAGE = "lane-board:latest"
LABEL = "lane-board.src"      # the image carries the hash of the folder it was built from, so a merged change to the page is noticed
PORT = 8421
URL = "http://localhost:%d/" % PORT
VBS_NAME = "lane_board.vbs"
VBS_DEFAULT = "%LOCALAPPDATA%\\afa\\" + VBS_NAME
TICK_TIMEOUT = 120
DOCKER_TIMEOUT = 120
PROBE_TIMEOUT = 30            # "docker version": a wedged engine hangs, so do not wait the full two minutes on it
DOCKER_APP = "C:\\Program Files\\Docker\\Docker\\Docker Desktop.exe"
START_TRIES = 3               # per Linux start, only while the engine has never answered
SQUEEZE_HOURS = 3             # a "still working" note older than this is left from a run that died
# the disk squeeze's notes in C:\AFA\state, and the words that mean "Docker is stopped on purpose"
SQUEEZE_NOTES = {"squeeze.json": ("running",), "compact-now.json": ("started",),
                 "compaction.json": ("started", "trimming", "compacting", "restarting")}


def home():
    return Path(os.environ.get("LANE_BOARD_HOME") or Path.home())


def web_dir():
    return home() / ".claude" / "state" / "lane-board" / "web"


def default_folder():
    return home() / "repos" / "Claude_Commandz" / "lane-board"


def docker(*args, timeout=DOCKER_TIMEOUT):
    return subprocess.run(["timeout", str(timeout), os.environ.get("LANE_BOARD_DOCKER", "docker"), *args], capture_output=True, text=True, errors="replace")


def repo_dir():
    return home() / "repos" / "Claude_Commandz"


def installed_ref():
    """The commit the scripts were last installed from: install_scripts.py names each backup folder <date>-<commit>, so the newest
    folder's last part is it. None when there is no such folder."""
    root = home() / ".claude" / "state" / "scripts-install-backups"
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_dir())
    except OSError:
        return None
    for name in reversed(names):
        tail = name.rsplit("-", 1)[-1]
        if len(tail) >= 7 and all(c in "0123456789abcdef" for c in tail):
            return tail
    return None


def archive_folder(dest, ref):
    """Copy the lane-board folder as it is at REF out of the repo's git objects into DEST (read-only on the repo: the checkout, its branch
    and its working files are never touched, so a main checkout on old history is no obstacle). Returns the folder, or None with a message."""
    repo = repo_dir()
    r = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", ref, "lane-board"], capture_output=True)
    if r.returncode != 0:
        print("lane_board_task: git archive %s lane-board in %s failed: %s" % (ref, repo, r.stderr.decode(errors="replace").strip()[-200:]),
              file=sys.stderr)
        return None
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if m.name.startswith("/") or ".." in parts or not (m.isfile() or m.isdir()) or parts[0] != "lane-board":
                print("lane_board_task: refusing archive member %r" % m.name, file=sys.stderr)
                return None
        tar.extractall(dest, filter="data")
    return Path(dest) / "lane-board"


@contextlib.contextmanager
def page_folder():
    """The lane-board folder the live page is built from, as a context manager yielding a Path (or None with a message printed).
    It is the folder at the commit the scripts were last installed from (see installed_ref), archived out of git into a temporary folder
    that is removed afterwards, so the page always matches the scripts: a main checkout left on an old branch (16 Dec 2026: it was on
    lane/slot-math, and the 5-minute task rebuilt the image from it and put the old page back) can never overwrite a merged page.
    With no install record, the checkout's own folder is used when it has one."""
    ref = installed_ref()
    local = default_folder()
    if ref:
        with tempfile.TemporaryDirectory(prefix="lane-board-build-") as tmp:
            yield archive_folder(tmp, ref)
        return
    if (local / "Dockerfile").is_file():
        yield local
        return
    print("lane_board_task: no install record and no Dockerfile in %s to take the page from" % local, file=sys.stderr)
    yield None


def build(folder=None):
    """Build the image. With no FOLDER: the page as page_folder() gives it."""
    if folder:
        return _build_from(Path(folder))
    with page_folder() as got:
        if got is None:
            return 2
        return _build_from(got)


def _build_from(folder):
    if not (folder / "Dockerfile").is_file():
        print("lane_board_task: no Dockerfile in %s" % folder, file=sys.stderr)
        return 2
    r = docker("build", "-t", IMAGE, "--label", "%s=%s" % (LABEL, folder_hash(folder)), str(folder), timeout=300)
    print((r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else "")
    if r.returncode == 0:
        # the running container still serves the old image's files: replace it, so the new page is what the address shows
        docker("rm", "-f", CONTAINER)
        return _start()
    return r.returncode


def folder_hash(folder):
    """A fingerprint of every file in the lane-board folder (names and bytes): what the image bakes in."""
    h = hashlib.sha256()
    root = Path(folder)
    for path in sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts):
        h.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def image_is_stale():
    """True when the page at the installed commit differs from the one the image was built from (a merged change nobody built yet)."""
    got = docker("image", "inspect", "-f", '{{index .Config.Labels "%s"}}' % LABEL, IMAGE)
    if got.returncode != 0:
        return False
    with page_folder() as folder:
        if folder is None or not (folder / "Dockerfile").is_file():
            return False
        return got.stdout.strip() != folder_hash(folder)


def windows_tool(name, default):
    """A Windows program, or its stand-in from the environment. With a made-up home and no stand-in: none, so a test never opens the real one."""
    return os.environ.get(name) or (None if os.environ.get("LANE_BOARD_HOME") else default)


def boot_note_path():
    return home() / ".claude" / "state" / "lane-board" / "docker-start.json"


def boot_note():
    """What is known since Linux last started: has the engine answered, and how often Docker Desktop was asked for."""
    try:
        boot = Path(os.environ.get("LANE_BOARD_BOOT_ID") or "/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        boot = ""
    try:
        note = json.loads(boot_note_path().read_text())
        if note["boot"] == boot:
            return {"boot": boot, "answered": bool(note["answered"]), "tries": int(note["tries"])}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"boot": boot, "answered": False, "tries": 0}


def save_boot_note(note):
    path = boot_note_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(note) + "\n")


def squeeze_at_work():
    """The name of the disk squeeze's note that says it is working now, or None."""
    folder = Path(os.environ.get("LANE_BOARD_AFA_STATE") or "/mnt/c/AFA/state")
    for name, busy in SQUEEZE_NOTES.items():
        try:
            note = json.loads((folder / name).read_text(encoding="utf-8-sig"))
            age = datetime.datetime.now() - datetime.datetime.fromisoformat(note["updated"])
            if note["status"] in busy and age < datetime.timedelta(hours=SQUEEZE_HOURS):
                return name
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def windows_processes():
    """The names of the running Windows programs in lower case, or None when the list cannot be read."""
    tool = windows_tool("LANE_BOARD_TASKLIST", "/mnt/c/Windows/System32/tasklist.exe")
    if not tool:
        return None
    r = subprocess.run(["timeout", "30", tool, "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
    names = {line[1:].split('"', 1)[0].lower() for line in r.stdout.splitlines() if line.startswith('"')}
    return names if r.returncode == 0 and names else None


def open_docker_desktop():
    """The engine does not answer. Ask Windows to open Docker Desktop, only when that cannot undo something on purpose. Returns what was done."""
    note = boot_note()
    if note["answered"]:
        return "it has answered since Linux started, so it was closed or broke after that; left as it is"
    busy = squeeze_at_work()
    if busy:
        return "the disk squeeze is at work (%s); nothing started" % busy
    names = windows_processes()
    if names is None:
        return "the Windows program list could not be read; nothing started"
    if "diskpart.exe" in names:
        return "diskpart is working on a disk; nothing started"
    if "docker desktop.exe" in names:
        return ("Docker Desktop is open but its engine does not answer; nothing started. If this lasts past a few minutes, "
                "Windows needs a restart (25 Dec 2026: WSL could not start Docker)")
    if note["tries"] >= START_TRIES:
        return "asked %d times since Linux started and it has not answered; a person has to look" % START_TRIES
    explorer = windows_tool("LANE_BOARD_EXPLORER", "/mnt/c/Windows/explorer.exe")
    if not explorer:
        return "no explorer.exe to open it with; nothing started"
    note["tries"] += 1
    save_boot_note(note)                # before the launch: a launch that hangs still counts
    # explorer.exe starts it as the signed-in user, not elevated; its exit code is 1 even when it worked, so it is not read
    subprocess.run(["timeout", "30", explorer, DOCKER_APP], capture_output=True)
    return "asked Windows to open Docker Desktop (try %d of %d)" % (note["tries"], START_TRIES)


def engine_answers():
    """True when the engine answers; remembers that it has, since Linux started."""
    if docker("version", "--format", "{{.Server.Version}}", timeout=PROBE_TIMEOUT).returncode != 0:
        return False
    note = boot_note()
    if not note["answered"]:
        save_boot_note({**note, "answered": True})
    return True


def up():
    if not engine_answers():
        print("lane_board_task: the Docker engine does not answer: %s" % open_docker_desktop(), file=sys.stderr)
        return 3
    if image_is_stale():
        print("lane_board_task: the page at the installed commit changed since the image was built; rebuilding it")
        rebuilt = build()
        if rebuilt != 0:
            return rebuilt
        return 0                        # build replaced the container and started it
    return _start()


def _start():
    web = web_dir()
    web.mkdir(parents=True, exist_ok=True)
    os.chmod(web, 0o755)
    state = docker("inspect", "-f", "{{.State.Running}}", CONTAINER)
    if state.returncode == 0:
        if state.stdout.strip() == "true":
            return 0
        return docker("start", CONTAINER).returncode
    if docker("image", "inspect", IMAGE).returncode != 0:
        print("lane_board_task: image %s is missing; run: lane_board_task.py build" % IMAGE, file=sys.stderr)
        return 2
    r = docker("run", "-d", "--name", CONTAINER, "--restart", "unless-stopped", "--read-only",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", "64m",
               "-p", "127.0.0.1:%d:8080" % PORT, "-v", "%s:/srv/data:ro" % web, IMAGE)
    if r.returncode != 0:
        print("lane_board_task: docker run failed: " + (r.stderr.strip().splitlines() or ["?"])[-1], file=sys.stderr)
    return r.returncode


def refresh():
    env = dict(os.environ)
    r = subprocess.run([sys.executable, str(HERE / "lane_board.py"), "tick", "--full", "--keep-github"], capture_output=True, text=True,
                       errors="replace", timeout=TICK_TIMEOUT, env=env)
    if r.returncode != 0:
        print("lane_board_task: tick failed: " + (r.stderr.strip().splitlines() or ["?"])[-1], file=sys.stderr)
        return r.returncode
    source = home() / ".claude" / "state" / "lane-board" / "model.json"
    if not source.is_file():
        print("lane_board_task: no model.json after the tick", file=sys.stderr)
        return 1
    web = web_dir()
    web.mkdir(parents=True, exist_ok=True)
    os.chmod(web, 0o755)
    fd, tmp = tempfile.mkstemp(prefix=".model-", dir=str(web))
    os.close(fd)
    shutil.copyfile(source, tmp)
    os.chmod(tmp, 0o644)
    os.replace(tmp, web / "model.json")
    add_next(web)
    return 0


def add_next(web):
    """Write next.json (what moves each blocked lane forward), about.json and search.json (every open item, for the search box) beside model.json. The page works without it, so a failure here is only reported."""
    import importlib.util

    def load(name):
        path = HERE / (name + ".py")
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    for name, args in (("lane_board_next", lambda m: m.write(web / "model.json", web / "next.json", home())),
                       ("lane_board_about", lambda m: m.write(web / "model.json", web, home())),
                       ("lane_board_search", lambda m: m.write(web / "model.json", web))):   # after about: it links the lane reports about copied
        try:
            mod = load(name)
            if mod:
                args(mod)
        except Exception as err:  # noqa: BLE001 - reported, never fatal
            print("lane_board_task: %s.json not written: %s" % (name.rsplit("_", 1)[1], err), file=sys.stderr)


def run():
    first = up()
    second = refresh()
    if first == 0 and second == 0:
        # After successful refresh, run the lane filler to start new lanes; on a skipped turn the board's GitHub lists are old, so none start
        _recalibrate()
        ok, why = gh_room.check(need=50)
        if ok:
            _run_filler()
        else:
            print("lane_board_task: filler %s" % why)
    return first or second


# One real start can take 180 s of lane.sh checks plus 300 s of starting; the scheduled task itself is cut off at 10 minutes (issue 642).
FILLER_TIMEOUT = 480
CALIBRATE_TIMEOUT = 60
CALIBRATE_EVERY = 600    # seconds between two fresh readings when the first one did not move the figure


def _recalibrate():
    """One fresh claude.ai usage reading when the board flags that the week looks reset early. It runs the hub's own reader,
    which takes a second reading before it accepts a lower figure. The next tick shows the result."""
    state = home() / ".claude" / "state" / "lane-board"
    script = home() / "repos" / "hub" / "scripts" / "usage_from_claude_code.py"
    stamp = state / "recalibrate-at"
    try:
        model = json.loads((state / "model.json").read_text(encoding="utf-8"))
        if not model["gauges"]["week"]["recalibrate"] or not script.is_file():
            return
        if stamp.exists() and time.time() - stamp.stat().st_mtime < CALIBRATE_EVERY:
            return
        stamp.touch()
        r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=CALIBRATE_TIMEOUT,
                           errors="replace")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        if not isinstance(exc, FileNotFoundError):
            print("lane_board_task: recalibrate failed: %s" % str(exc)[:200])
        return
    lines = (r.stdout.strip() or r.stderr.strip()).splitlines()
    print("lane_board_task: recalibrate: exit %d: %s" % (r.returncode, lines[-1][:200] if lines else ""))


def _run_filler():
    """Run lane_board_intake.py start-now to fill free lane slots."""
    try:
        r = subprocess.run([
            sys.executable, str(HERE / "lane_board_intake.py"), "start-now",
            "--model", str(home() / ".claude" / "state" / "lane-board" / "model.json")
        ], capture_output=True, text=True, timeout=FILLER_TIMEOUT, errors="replace")
        if r.returncode == 0 and r.stdout.strip():
            for line in r.stdout.strip().splitlines():
                print("lane_board_task: filler: %s" % line.strip())
        elif r.returncode != 0:
            print("lane_board_task: filler failed: %s" % (r.stderr.strip().splitlines() or ["?"])[-1], file=sys.stderr)
    except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired) as e:
        print("lane_board_task: filler error: %s" % str(e)[:200], file=sys.stderr)


XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>NX-01\\JonPo</Author>
    <URI>%(task)s</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-12-09T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Actions Context="Author">
    <Exec>
      <Command>C:\\Windows\\System32\\wscript.exe</Command>
      <Arguments>//B //Nologo "%(vbs)s"</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def vbs_text():
    """The launcher: run wsl hidden (0), wait for it (True), quit with its exit code."""
    return (
        'Dim sh, rc\r\n'
        'Set sh = CreateObject("WScript.Shell")\r\n'
        'rc = sh.Run("C:\\Windows\\System32\\wsl.exe -d Debian -- bash -lc ' + "'python3 -I " + str(HERE / "lane_board_task.py") + " run'" + '", 0, True)\r\n'
        'WScript.Quit(rc)\r\n'
    )


def xml_text(vbs=VBS_DEFAULT):
    return XML % {"task": TASK, "vbs": vbs}


def _out(cmd, timeout=30):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()


def install():
    if HERE != (Path.home() / ".claude" / "scripts").resolve():
        print("refusing: the task must run the installed script (~/.claude/scripts/lane_board_task.py), not %s;" % HERE)
        print("install the script first, then run python3 ~/.claude/scripts/lane_board_task.py install")
        return 2
    local_win = _out(["cmd.exe", "/c", "echo %LOCALAPPDATA%"])
    local = Path(_out(["wslpath", local_win], 15))
    (local / "afa").mkdir(parents=True, exist_ok=True)
    (local / "afa" / VBS_NAME).write_bytes(vbs_text().encode("ascii"))
    vbs_win = local_win + "\\afa\\" + VBS_NAME
    tmpd = Path(_out(["wslpath", _out(["cmd.exe", "/c", "echo %TEMP%"])], 15))
    xml = tmpd / "afa-laneboard.xml"
    xml.write_bytes(b"\xff\xfe" + xml_text(vbs_win).encode("utf-16-le"))
    wpath = _out(["wslpath", "-w", str(xml)], 15)
    r = subprocess.run(["schtasks.exe", "/Create", "/TN", TASK, "/XML", wpath, "/F"], timeout=60)
    xml.unlink(missing_ok=True)
    if r.returncode == 0:
        subprocess.run(["schtasks.exe", "/Query", "/TN", TASK, "/FO", "LIST"], timeout=30)
    return r.returncode


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "build":
        return build(argv[1] if len(argv) > 1 else None)
    if cmd == "up":
        return up()
    if cmd == "refresh":
        return refresh()
    if cmd == "run":
        return run()
    if cmd == "install":
        return install()
    if cmd == "xml":
        print(xml_text())
        return 0
    if cmd == "url":
        print(URL)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

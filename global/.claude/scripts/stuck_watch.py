#!/usr/bin/env python3
"""stuck_watch.py: tell Jonathan, from OUTSIDE every Claude session, when a lane or the hub is stuck. Runs every 2 minutes from the Windows task \\AFA\\StuckWatch.

Use when: a lane never started, a claude process sits stopped, a lane or the hub waits at a permission prompt, or a lane that says it is working has gone quiet
(Jonathan, 23 Dec 2026: "A lane that never starts, or a session stuck at a permission prompt, gets noticed within minutes. Tonight 7 lanes sat stopped for over
four hours and this session sat at a prompt for about four.").

  stuck_watch.py                 one pass: look, and for each new finding show a Windows toast, append a line to alerts.log and write the alert file
  stuck_watch.py --dry-run       look and print findings; write nothing, show nothing
  stuck_watch.py --notify-hook   Claude Code Notification hook (reads the hook's JSON on stdin): marks the session as waiting; the next pass alerts
                                 when its transcript has not moved for HOOK_WAIT_MIN minutes. Always exits 0 and prints nothing (a hook must not stall a session).

What it looks at (every one by reading /proc, tmux and files; no model, nothing typed into any window):
  stopped      a claude process in state T. A pause made by lane_pause.sh is allowed PAUSE_OK_MIN (30) minutes, any other stop STOP_MIN (2).
  dialog       a lane window whose screen shows a permission, trust or login question for DIALOG_MIN (3) minutes (lane.sh's LANE_DIALOG_RE plus the start-up ones).
  dead         a lane window with a bare shell where claude should be (it never came up, crashed, or was stopped and left in the background), DEAD_MIN (2) minutes
               after the lane started. The alert carries the window's last lines: they name the cause.
  silent       a lane whose report.md line 1 says WORKING (or a bare HOURLY/STATUS) while report, status.md and transcript have not changed for SILENT_MIN (30)
               minutes and claude runs no tool.
  hub-prompt   an interactive claude that is not a lane (the hub) whose transcript ends in a Bash/Edit/Write call with no answer for HUB_PROMPT_MIN (3) minutes
               and which started no program since: it is waiting at a permission or Blast Radius question.
  hook-prompt  a session the Notification hook marked as waiting, whose transcript has not moved for HOOK_WAIT_MIN (3) minutes.

A finding repeats at most every REPEAT_MIN (30) minutes while it lasts and is forgotten when it ends. Files, all in ~/.claude/state/stuck-watch/:
  alerts.log  one line per alert, newest last (12-hour clock)      alert  the newest alert's text; its modification time is the signal lane_watch.sh reads
  seen.json   first-seen and last-alerted times                     prompts/  one file per session the Notification hook marked

Env (tests): STUCK_WATCH_STATE, STUCK_WATCH_PROC, STUCK_WATCH_TMUX (tmux command, may carry -L <socket>), STUCK_WATCH_NOTIFY (command that gets title and text
as two arguments, instead of the toast), STUCK_WATCH_INDEX, STUCK_WATCH_LANES (lane folder root), STUCK_WATCH_SESSIONS (~/.claude/sessions), STUCK_WATCH_PROJECTS,
STUCK_WATCH_PAUSES, STUCK_WATCH_LANE_SESSION (tmux session, lanes), STUCK_WATCH_NOW (epoch seconds).
"""
import base64
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
STOP_MIN = float(os.environ.get("STUCK_WATCH_STOP_MIN", 2))
PAUSE_OK_MIN = float(os.environ.get("STUCK_WATCH_PAUSE_OK_MIN", 30))
DIALOG_MIN = float(os.environ.get("STUCK_WATCH_DIALOG_MIN", 3))
DEAD_MIN = float(os.environ.get("STUCK_WATCH_DEAD_MIN", 2))
SILENT_MIN = float(os.environ.get("STUCK_WATCH_SILENT_MIN", 30))
HUB_PROMPT_MIN = float(os.environ.get("STUCK_WATCH_HUB_PROMPT_MIN", 3))
HOOK_WAIT_MIN = float(os.environ.get("STUCK_WATCH_HOOK_WAIT_MIN", 3))
REPEAT_MIN = float(os.environ.get("STUCK_WATCH_REPEAT_MIN", 30))
START_GRACE_S = 90  # a window younger than this may not have started claude yet
WAIT_TOOLS = {"Bash", "Edit", "Write", "NotebookEdit", "MultiEdit"}  # the tools that can stop at a permission question; others (Agent, MCP, Web) run without a child

# lane.sh LANE_DIALOG_RE, plus the questions a fresh claude asks before it takes a prompt (folder trust, login, key). tests/test_stuck_watch.py fails if the
# first part drifts from lane.sh.
LANE_DIALOG_RE = r"Enter to select|enter to select|Do you want to proceed|Esc to cancel|· esc to cancel|Type something else|Blast Radius stopped a command|Hold, ask me again"
START_PROMPT_RE = r"trust the files in this folder|Do you trust|Yes, I trust|Select login method|Please run /login|Press Enter to continue|Paste code here|Invalid API key|Choose the text style"
DIALOG_RE = re.compile(LANE_DIALOG_RE + "|" + START_PROMPT_RE)
SECRET_PROMPT_RE = re.compile(r"Select login method|Please run /login|Paste code here|Invalid API key")  # a screen that may show a key or a login code: never recorded
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
SCREEN_LINES = 4
SCREEN_CHARS = 200


WITHHELD = "(screen text withheld: the secret scrubber could not run)"


def scrub(text):
    """The repo's own secret scrubber, so a key or token the pane happened to show is masked before it reaches the log, the toast or the hub. Raises when the
    scrubber cannot run: the caller then shows a fixed notice and none of the text."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import secret_scrubber
    return secret_scrubber.scrub_text(text)[0]


def clean_screen(screen, n=SCREEN_LINES):
    """The last n lines of a pane as untrusted data. The WHOLE captured screen is scrubbed first (a key block or a token can start above the lines kept), then the
    last n lines are cut and capped. Nothing for a login or key question; a fixed notice, never partly masked text, when the scrubber fails."""
    if SECRET_PROMPT_RE.search(screen):
        return ["(a login or key question: its text is not recorded)"]
    try:
        masked = scrub(CONTROL_RE.sub("", screen))
    except Exception:
        return [WITHHELD]
    return [l.strip()[:SCREEN_CHARS] for l in masked.splitlines() if l.strip()][-n:]


def clean_text(text, cap=300):
    """A headline or any one-line fact: control characters and newlines become spaces, so no text can start a line of its own."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()[:cap]


def tail_lines(text, n):
    return "\n".join(text.splitlines()[-n:])


def now():
    return float(os.environ.get("STUCK_WATCH_NOW") or time.time())


def clock12(t):
    return time.strftime("%-I:%M %p", time.localtime(t))


def state_dir():
    return os.environ.get("STUCK_WATCH_STATE") or os.path.join(HOME, ".claude", "state", "stuck-watch")


def tmux_cmd():
    return shlex.split(os.environ.get("STUCK_WATCH_TMUX") or "tmux")


def lane_session():
    return os.environ.get("STUCK_WATCH_LANE_SESSION") or "lanes"


def tmux(*args):
    try:
        r = subprocess.run(tmux_cmd() + list(args), capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


# ---------------------------------------------------------------- processes

class Proc:
    __slots__ = ("pid", "comm", "state", "ppid", "tty", "start", "cmdline")


def proc_root():
    return os.environ.get("STUCK_WATCH_PROC") or "/proc"


def clk_tck():
    try:
        return os.sysconf("SC_CLK_TCK")
    except (ValueError, OSError):
        return 100


def boot_time(root):
    try:
        with open(os.path.join(root, "stat")) as f:
            for line in f:
                if line.startswith("btime "):
                    return float(line.split()[1])
    except OSError:
        pass
    return 0.0


def read_procs(root=None):
    """{pid: Proc} from /proc/<pid>/stat. The command name sits in parentheses and may hold spaces, so split after the last ')'."""
    root = root or proc_root()
    bt, tck, out = boot_time(root), clk_tck(), {}
    for d in glob.glob(os.path.join(root, "[0-9]*")):
        try:
            with open(os.path.join(d, "stat")) as f:
                raw = f.read()
            head, _, rest = raw.rpartition(")")
            comm = head.split("(", 1)[1]
            f = rest.split()
            p = Proc()
            p.pid, p.comm, p.state, p.ppid, p.tty = int(os.path.basename(d)), comm, f[0], int(f[1]), int(f[4])
            p.start = bt + int(f[19]) / tck
            try:
                with open(os.path.join(d, "cmdline"), "rb") as f:
                    p.cmdline = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            except OSError:
                p.cmdline = ""
            out[p.pid] = p
        except (OSError, ValueError, IndexError):
            continue
    return out


def is_claude(p):
    return p.comm == "claude" or bool(re.fullmatch(r"\d+\.\d+\.\d+", p.comm)) or (p.comm == "node" and re.search(r"(^|/)claude(\s|$)", p.cmdline) is not None)


def children(procs, pid):
    return [q for q in procs.values() if q.ppid == pid]


def proc_cwd(pid):
    try:
        return os.readlink(os.path.join(proc_root(), str(pid), "cwd"))
    except OSError:
        return ""


# ---------------------------------------------------------------- lanes

def lane_index():
    """{lane name: {'dir','report','sid','start'}} from the newest index row of each name."""
    path = os.environ.get("STUCK_WATCH_INDEX") or os.path.join(HOME, ".claude", "state", "lanes", "index.tsv")
    rows = {}
    try:
        with open(path) as f:
            for line in f:
                c = line.rstrip("\n").split("\t")
                if len(c) >= 9:
                    try:
                        start = float(c[8])
                    except ValueError:
                        start = 0.0
                    rows[c[1]] = {"dir": c[2], "report": c[6], "sid": c[7], "start": start}
    except OSError:
        pass
    return rows


def lane_windows():
    """[(window name, pane pid, pane_current_command)] for the lanes session; [] when there is none."""
    out = tmux("list-windows", "-t", lane_session(), "-F", "#{window_name}\t#{pane_pid}\t#{pane_current_command}")
    rows = []
    for line in (out or "").splitlines():
        c = line.split("\t")
        if len(c) == 3 and c[1].isdigit():
            rows.append((c[0], int(c[1]), c[2]))
    return rows


PANE_ROWS = 60  # a screen's worth, scrubbed whole; a dialog is looked for in its last 15 lines


def pane_text(name, n=PANE_ROWS):
    out = tmux("capture-pane", "-p", "-J", "-t", "%s:%s" % (lane_session(), name))  # -J: a wrapped row is one line, so a token is never cut in two
    # tmux pads a short screen with blank lines below the text: the last n lines that say something, not the last n rows
    return "\n".join([l for l in (out or "").splitlines() if l.strip()][-n:]) if out is not None else ""


def lane_expects_claude(name):
    """lane.sh --pane says "dead <cmd>" only for a claude lane whose pane is a bare shell; "headless" (other engines, background jobs) and "?" (no index row,
    such as the fleet window) are not lanes this watcher can judge."""
    sh = os.environ.get("STUCK_WATCH_LANE_SH") or os.path.join(HOME, ".claude", "scripts", "lane.sh")
    try:
        r = subprocess.run(["bash", sh, "--pane", name], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip().startswith("dead")


def lane_claude(procs, pane_pid):
    for q in children(procs, pane_pid):
        if is_claude(q):
            return q
    return None


def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def report_line1(path):
    try:
        with open(path) as f:
            return f.readline().strip()
    except OSError:
        return ""


def transcript_for(sid):
    if not sid or not re.fullmatch(r"[0-9a-f-]{36}", sid):
        return ""
    base = os.environ.get("STUCK_WATCH_PROJECTS") or os.path.join(HOME, ".claude", "projects")
    hits = glob.glob(os.path.join(base, "*", sid + ".jsonl"))
    return hits[0] if hits else ""


def pauses():
    """{pid: (epoch, lane)} from lane_pause.sh's records."""
    d = os.environ.get("STUCK_WATCH_PAUSES") or os.path.join(HOME, ".claude", "state", "lane-pauses")
    out = {}
    for f in glob.glob(os.path.join(d, "*")):
        try:
            with open(f) as fh:
                pid, ts, lane = fh.read().strip().split("\t")[:3]
            out[int(pid)] = (float(ts), lane)
        except (OSError, ValueError):
            continue
    return out


# ---------------------------------------------------------------- the checks; each returns {key: text}

def check_lanes(procs, t):
    found, index, paused = {}, lane_index(), pauses()
    lane_pids = set()
    for name, panepid, cmd in lane_windows():
        lane_pids.add(panepid)
        cl = lane_claude(procs, panepid)
        row = index.get(name, {})
        screen = pane_text(name)
        in_shell = cmd in ("bash", "zsh", "sh", "dash", "fish")
        if cl is not None:
            lane_pids.add(cl.pid)
        if cl is not None and cl.state in ("T", "t"):
            found["stopped:%s" % name] = {
                "min": PAUSE_OK_MIN if cl.pid in paused else STOP_MIN,
                "text": "lane %s: claude (process %d) is %s%s. %s" % (
                    name, cl.pid, "paused" if cl.pid in paused else "STOPPED (nobody paused it with lane_pause.sh)",
                    " and the window shows a shell prompt" if in_shell else "",
                    "Fix: lane_pause.sh continue %s" % name)}
        elif cl is None:
            if row and t - row["start"] < START_GRACE_S:
                continue
            if not lane_expects_claude(name):
                continue
            found["dead:%s" % name] = {"min": DEAD_MIN, "screen": lambda s=screen: clean_screen(s), "text": "lane %s: no claude in its window (the window runs %s)" % (name, cmd or "nothing")}
        elif cl is not None and cmd and not (cmd in ("claude", "node") or re.fullmatch(r"\d+\.\d+\.\d+", cmd)):
            found["dead:%s" % name] = {"min": DEAD_MIN, "text": "lane %s: claude (process %d) runs in the background of its window (window shows %s), so it will stop at the terminal. Fix: lane_pause.sh continue %s" % (name, cl.pid, cmd, name)}
        if cl is not None and DIALOG_RE.search(tail_lines(screen, 15)):
            found["dialog:%s" % name] = {"min": DIALOG_MIN, "screen": lambda s=screen: clean_screen(s), "text": "lane %s is waiting at a question" % name}
        if cl is not None and cl.state not in ("T", "t") and row:
            line1 = report_line1(row["report"])
            if re.match(r"(WORKING|HOURLY|STATUS)\b", line1) or (not line1 and mtime(row["report"]) == 0):
                lane_dir = os.path.dirname(row["report"])
                last = max([mtime(row["report"]), mtime(os.path.join(lane_dir, "status.md")), mtime(transcript_for(row["sid"]) or "/nonexistent")])
                started_tool = any(q.start >= last - 2 for q in children(procs, cl.pid))
                if last and (t - last) / 60.0 >= SILENT_MIN and not started_tool and "dialog:%s" % name not in found:
                    found["silent:%s" % name] = {"min": 0, "text": "lane %s says %s but its report, status.md and transcript have not changed for %d minutes and claude runs no tool" % (name, line1.split()[0] if line1 else "WORKING", (t - last) / 60)}
    return found, lane_pids


def tool_pending(transcript, procs, claude_pid):
    """(tool name, epoch it was called) when the transcript's last message is a call to a permission-gated tool nothing has answered and no program was
    started since; else None."""
    try:
        size = os.path.getsize(transcript)
        with open(transcript, "rb") as f:
            f.seek(max(0, size - 262144))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    last = None
    for line in data.splitlines()[::-1]:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        m = d.get("message")
        if not isinstance(m, dict) or d.get("isSidechain"):
            continue
        c = m.get("content")
        if m.get("role") == "assistant" and isinstance(c, list):
            uses = [b for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]
            if uses and d.get("timestamp"):
                last = (uses[-1].get("name"), d["timestamp"])
            break
        if m.get("role") == "user":
            break
    if not last or last[0] not in WAIT_TOOLS:
        return None
    try:
        import calendar
        called = calendar.timegm(time.strptime(last[1][:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    if any(q.start >= called - 2 for q in children(procs, claude_pid)):
        return None  # the tool started a program: it is running, not asking
    return last[0], called


def check_hub(procs, lane_pids):
    found = {}
    sdir = os.environ.get("STUCK_WATCH_SESSIONS") or os.path.join(HOME, ".claude", "sessions")
    base = os.environ.get("STUCK_WATCH_PROJECTS") or os.path.join(HOME, ".claude", "projects")
    for p in procs.values():
        if not is_claude(p) or p.pid in lane_pids or p.ppid in lane_pids or p.tty == 0 or p.state in ("T", "t"):
            continue
        try:
            with open(os.path.join(sdir, "%d.json" % p.pid)) as fh:
                sess = json.load(fh)
        except (OSError, ValueError):
            continue
        if sess.get("kind") != "interactive":
            continue
        sid, cwd = sess.get("sessionId", ""), sess.get("cwd") or proc_cwd(p.pid)
        tr = os.path.join(base, re.sub(r"[^A-Za-z0-9]", "-", cwd), sid + ".jsonl")
        pend = tool_pending(tr, procs, p.pid) if os.path.exists(tr) else None
        if pend:
            found["hub-prompt:%d" % p.pid] = {"min": HUB_PROMPT_MIN, "since": pend[1], "sid": re.sub(r"[^A-Za-z0-9-]", "", sid), "screen": lambda c=cwd: clean_screen("folder: " + clean_text(c)), "text": "the hub (an interactive session, process %d) has waited %d minutes at a question before running a %s command: likely a permission or Blast Radius prompt. It needs a person at its window." % (p.pid, (now() - pend[1]) / 60, pend[0])}
    return found


def check_hook_marks(t):
    found = {}
    d = os.path.join(state_dir(), "prompts")
    for f in glob.glob(os.path.join(d, "*.json")):
        try:
            with open(f) as fh:
                m = json.load(fh)
        except (OSError, ValueError):
            continue
        tr = m.get("transcript_path", "")
        if tr and mtime(tr) > m.get("time", 0) + 1:
            os.unlink(f)  # the session went on: someone answered
            continue
        found["hook-prompt:%s" % os.path.basename(f)[:-5]] = {"min": HOOK_WAIT_MIN, "since": m.get("time", t), "screen": lambda m=m: clean_screen("folder: %s | %s" % (clean_text(m.get("cwd", "?")), clean_text((m.get("message") or "")[:120]))), "text": "a session is waiting for permission"}
    return found


# ---------------------------------------------------------------- telling

def toast(title, text):
    """A Windows toast that stays on screen until dismissed (scenario reminder), through powershell.exe. STUCK_WATCH_NOTIFY replaces it in tests."""
    custom = os.environ.get("STUCK_WATCH_NOTIFY")
    if custom:
        subprocess.run(shlex.split(custom) + [title, text], timeout=60)
        return True
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;")
    xml = ('<toast scenario="reminder"><visual><binding template="ToastGeneric"><text>%s</text><text>%s</text></binding></visual>'
           '<actions><action content="Dismiss" arguments="dismiss" activationType="system"/></actions></toast>') % (esc(title), esc(text[:400]))
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
          "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s')));"
          "$n = [Windows.UI.Notifications.ToastNotification]::new($x);"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($n)"
          ) % base64.b64encode(xml.encode()).decode()
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        # cwd on the Windows drive: from a WSL folder powershell.exe starts in a \\wsl.localhost path and takes about 28 seconds to come up (23 Dec 2026).
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], capture_output=True, timeout=60,
                           cwd="/mnt/c/Windows" if os.path.isdir("/mnt/c/Windows") else None)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def private_dir(path):
    """The state folder and the prompts folder hold screen text and paths: owner only."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def private_open(path, mode="w"):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == "a" else os.O_TRUNC), 0o600)
    return os.fdopen(fd, mode)


def tell(text, screen, t, dry):
    """text is the headline (our own words: a lane name, a process number); screen is the pane's last lines, already scrubbed, and is only ever data. The alert
    file holds the headline on line 1 and each screen line after it, so lane_watch.sh can show the screen lines the way it shows a dialog wake's."""
    text = clean_text(text)
    line = "%s %s" % (clock12(t), text)
    if dry:
        print("WOULD ALERT: " + line + "".join("\n    screen: " + l for l in screen))
        return
    sd = state_dir()
    private_dir(sd)
    with private_open(os.path.join(sd, "alerts.log"), "a") as f:
        f.write(line + "".join(" | screen: " + l for l in screen) + "\n")
    path = os.path.join(sd, "alert")
    with private_open(path) as f:
        f.write(line + "\n" + "".join(l + "\n" for l in screen))
    os.utime(path, (t, t))
    ok = toast("Tower: something is stuck", text + (". Screen: " + " | ".join(screen) if screen else ""))
    if not ok:
        with private_open(os.path.join(sd, "alerts.log"), "a") as f:
            f.write("%s (the Windows toast did not show: powershell.exe failed)\n" % clock12(t))


def run(dry=False):
    t = now()
    procs = read_procs()
    found, lane_pids = check_lanes(procs, t)
    found.update(check_hub(procs, lane_pids))
    marks = check_hook_marks(t)
    # One session at one prompt is told once: the process check already names it, so its hook mark is dropped.
    covered = {f["sid"] for f in found.values() if f.get("sid")}
    found.update({k: v for k, v in marks.items() if k.split(":", 1)[1] not in covered})
    sd = state_dir()
    sp = os.path.join(sd, "seen.json")
    try:
        with open(sp) as fh:
            seen = json.load(fh)
    except (OSError, ValueError):
        seen = {}
    new = {}
    told = 0
    for key, f in found.items():
        rec = seen.get(key) or {"first": t, "alerted": 0}
        if f.get("since"):
            rec["first"] = f["since"]  # the finding knows when the wait began
        waited = (t - rec["first"]) / 60.0
        if dry:
            print("found %s: waited %.1f of %g minutes: %s" % (key, waited, f["min"], f["text"][:160]))
        if waited >= f["min"] and (t - rec.get("alerted", 0)) / 60.0 >= REPEAT_MIN:
            scr = f.get("screen")  # cleaned (scrubbed) only when a finding is told, not on every pass
            tell(f["text"], scr() if callable(scr) else (scr or []), t, dry)
            rec["alerted"] = t
            told += 1
        new[key] = rec
    if dry:
        print("%d finding(s), %d would be told" % (len(found), told))
        return 0
    private_dir(sd)
    tmp = sp + ".tmp"
    with private_open(tmp) as f:
        json.dump(new, f)
    os.replace(tmp, sp)
    return 0


def notify_hook():
    try:
        d = json.load(sys.stdin)
        if d.get("notification_type", "permission_prompt") not in ("permission_prompt", "elicitation_dialog", "agent_needs_input"):
            return 0
        sid = re.sub(r"[^A-Za-z0-9-]", "", d.get("session_id", "") or "unknown")
        pd = os.path.join(state_dir(), "prompts")
        private_dir(os.path.dirname(pd))
        private_dir(pd)
        with private_open(os.path.join(pd, sid + ".json")) as f:
            json.dump({"time": now(), "cwd": d.get("cwd", ""), "transcript_path": d.get("transcript_path", ""), "message": d.get("message", "")}, f)
    except Exception:  # a hook must never stall or break a session
        pass
    return 0


if __name__ == "__main__":
    if "--notify-hook" in sys.argv:
        sys.exit(notify_hook())
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        sys.exit(0)
    sys.exit(run(dry="--dry-run" in sys.argv))

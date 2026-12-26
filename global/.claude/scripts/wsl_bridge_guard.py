#!/usr/bin/env python3
"""wsl_bridge_guard.py: a root loop inside Debian that keeps big free memory blocks available, so Windows can always reach WSL.

Use when: Windows cannot reach WSL under load, or large free memory blocks run out (the log says what it did and when).

Why (24 Dec 2026): every Windows-to-WSL and WSL-to-Windows session needs one contiguous 512 KB (order-7) kernel allocation
(wsl_bridge_watchdog.py tells the 19 Oct story). On 24 Dec the watchdog of that day did not stop it: it acted only under 200 free
blocks (100 MB), it ran only while a lane_watch was armed, and as a person's process its two ways to root were a Docker container
(Docker was the thing that was down) and wsl.exe (the failing link). Under the load of that morning 2,000 blocks went in 37 s.
This loop is already root inside Debian, needs no Docker and no new session, looks every 10 s and starts at 2,000 blocks.

  wsl_bridge_guard.py             the loop (root only; one instance, by a lock in /run)
  wsl_bridge_guard.py --dry-run   print what one look would do; change nothing, no root needed

Each look: put back any reserve value that drifted (a Docker start sets compaction_proactiveness to 0); under EARLY_BLOCKS compact
memory; when compaction still leaves under DROP_BLOCKS, drop clean caches and compact again, rationed so a shortage that dropping
cannot fix never becomes a stream of cache drops (1 Dec 2026). A cache that keeps refilling is bounded too: at most DROPS_PER_HOUR
drops in any hour, the critical ones included; at that ceiling it only compacts, logs it and says so in the heartbeat. It writes a line to /var/log/afa-bridge-guard.log only when it
changes something, and a heartbeat to /run/afa-bridge-guard.json at every look (wsl_bridge_watchdog.py wakes the hub when that goes
quiet). wsl_root_check.py starts it (every 15 minutes and at sign-in) from the root-owned folder /usr/local/lib/afa-root-check;
windows/install-wsl-root-check.sh puts it there. A changed copy in that folder is picked up by itself, and only a root-only copy is
ever started or picked up. To stop it: end the process
id in the heartbeat (the next root check starts it again).
"""
import argparse
import datetime
import fcntl
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wsl_reserve as w  # noqa: E402  (beside this file; standard library only)

ORDER = 7  # 2**7 pages = 512 KB, the vmbus ring allocation
EARLY_BLOCKS = 2000  # compact under this (order-7 units: 1 GiB in big blocks)
DROP_BLOCKS = 1000  # drop clean caches when compaction leaves fewer than this
CRITICAL_BLOCKS = 300  # under this, a drop that worked last time may be repeated sooner
INTERVAL_S = 10
WEAK_GAIN_BLOCKS = 300  # a compaction that brought back fewer than this was weak ...
EASY_COMPACT_GAP_S = 60  # ... and between DROP_BLOCKS and EARLY_BLOCKS the next one then waits this long
DROP_GAP_S = 60  # at most one cache drop per this ...
CRITICAL_GAP_S = 20  # ... except under CRITICAL_BLOCKS when the last drop did bring the blocks back ...
UNHELPFUL_GAP_S = 180  # ... and when the last drop did not bring them back, wait this long (at most 20 an hour, not a stream)
SLAB_DROP_MIN_KB = 2 * 1024 * 1024  # reclaimable slab at or above this is dropped too (drop_caches=3, as the watchdog does)
DROPS_PER_HOUR = 60  # the long-run ceiling on cache drops in any HOUR_S; without it a refilling cache is emptied up to 180 times an hour
HOUR_S = 3600
LOG = "/var/log/afa-bridge-guard.log"
LOCK = "/run/afa-bridge-guard.lock"
STATE = "/run/afa-bridge-guard.json"
LOG_MAX = 1024 * 1024
COMPACT = "/proc/sys/vm/compact_memory"
DROP = "/proc/sys/vm/drop_caches"


def big_blocks(buddyinfo):
    """Free blocks of order 7 or larger across all zones, in order-7 units (the same count wsl_bridge_watchdog.py makes)."""
    total = 0
    for line in buddyinfo.splitlines():
        f = line.split()
        if f[:1] == ["Node"]:
            total += sum(int(c) << (k - ORDER) for k, c in enumerate(f[4:]) if k >= ORDER)
    return total


def meminfo_kb(meminfo, key):
    for line in meminfo.splitlines():
        if line.startswith(key + ":"):
            return int(line.split()[1])
    return 0


def read_file(path):
    with open(path) as f:
        return f.read()


def write_file(path, text):
    with open(path, "w") as f:
        f.write(text)


class Guard:
    def __init__(self, read=read_file, write=write_file, log=None, now=time.time):
        self.read, self.write, self.now = read, write, now
        self.log = log or (lambda _line: None)
        self.last_compact = self.last_drop = float("-inf")
        self.drop_worked = self.weak = False
        self.compacts = self.drops = 0
        self.drop_times = []  # the drops of the last hour
        self.held, self.held_logged = 0, float("-inf")  # when the ceiling last held a drop back

    def recall(self, state):
        """Take the last hour's drops from the heartbeat, so a restart does not start the count again."""
        try:
            beat = json.loads(self.read(state))
            t = self.now()
            self.drop_times = [x for x in beat["drop_times"] if abs(t - x) < HOUR_S]
            self.held = int(beat.get("held", 0))
        except (OSError, ValueError, KeyError, TypeError):
            pass  # no heartbeat since the machine started: nothing to count

    def blocks(self):
        return big_blocks(self.read("/proc/buddyinfo"))

    def keep_reserve(self):
        for key, current in sorted(w.sysctl_drift(self.read).items()):
            try:
                self.write(w.sysctl_path(key), "%d" % w.DESIRED[key])
                self.log("reserve %s set to %d (was %s)" % (key, w.DESIRED[key], current))
            except OSError as e:
                self.log("reserve %s could not be set (%s)" % (key, e.strerror))

    def step(self):
        """One look. Returns (blocks before, blocks after, what was done)."""
        t = self.now()
        self.keep_reserve()
        before = self.blocks()
        if before >= EARLY_BLOCKS or (before >= DROP_BLOCKS and self.weak and t - self.last_compact < EASY_COMPACT_GAP_S):
            return before, before, ""
        self.write(COMPACT, "1")
        self.last_compact = t
        self.compacts += 1
        did, after = "compact", self.blocks()
        self.weak = after - before < WEAK_GAIN_BLOCKS
        gap = UNHELPFUL_GAP_S if not self.drop_worked else CRITICAL_GAP_S if after < CRITICAL_BLOCKS else DROP_GAP_S
        wanted = after < DROP_BLOCKS and t - self.last_drop >= gap
        if wanted:
            self.drop_times = [x for x in self.drop_times if abs(t - x) < HOUR_S]  # abs: the clock can step back a little
        if wanted and len(self.drop_times) >= DROPS_PER_HOUR:
            self.held = t
            if t - self.held_logged >= HOUR_S:
                self.held_logged = t
                self.log("ceiling of %d cache drops in an hour reached: compacting only until the oldest is an hour old (order7+ blocks %d)" % (DROPS_PER_HOUR, after))
        elif wanted:
            level = "3" if meminfo_kb(self.read("/proc/meminfo"), "SReclaimable") >= SLAB_DROP_MIN_KB else "1"
            self.write(DROP, level)
            self.write(COMPACT, "1")
            self.last_drop = t
            self.drops += 1
            self.drop_times.append(t)
            did, after = "compact+drop%s" % level, self.blocks()
            self.drop_worked = after >= DROP_BLOCKS
        self.log("order7+ blocks %d -> %d %s free_mb %d" % (before, after, did, meminfo_kb(self.read("/proc/meminfo"), "MemFree") // 1024))
        return before, after, did


def logger(path, now=time.time):
    def log(line):
        try:
            if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
                os.replace(path, path + ".1")
            with open(path, "a") as f:
                f.write("%s %s\n" % (datetime.datetime.fromtimestamp(now()).strftime("%F %T"), line))
        except OSError:
            pass  # a full disk must not stop the compaction
    return log


def take_lock(path):
    """The open lock file when this process now holds it, else None. Keep the file open: closing it releases the lock."""
    f = open(path, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def loop(guard, state, rounds=None, sleep=time.sleep, changed=lambda: False, restart=lambda: None):
    """Look every INTERVAL_S seconds. A look that fails is logged (once a minute at most) and the loop goes on."""
    last_error, n = float("-inf"), 0
    while rounds is None or n < rounds:
        n += 1
        if changed():
            guard.log("this file changed: starting the new copy")
            restart()
        try:
            _, after, _ = guard.step()
            write_file(state + ".tmp", json.dumps({"time": int(guard.now()), "pid": os.getpid(), "blocks": after,
                                                   "compacts": guard.compacts, "drops": guard.drops, "held": int(guard.held),
                                                   "drop_times": [int(x) for x in guard.drop_times]}) + "\n")
            os.replace(state + ".tmp", state)
        except Exception as e:  # noqa: BLE001  (the guard must outlive any one bad look)
            if guard.now() - last_error >= 60:
                last_error = guard.now()
                guard.log("look failed: %s: %s" % (type(e).__name__, e))
        sleep(INTERVAL_S)


def main(argv=None, lock=LOCK, state=STATE, log_path=LOG, rounds=None, sleep=time.sleep, owner=0):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.dry_run:
        guard = Guard(write=lambda path, text: print("would write %s to %s" % (text, path)), log=print)
        before, _, did = guard.step()
        print("dry-run: order7+ blocks %d (compacts under %d): %s" % (before, EARLY_BLOCKS, did or "nothing to do"))
        return 0
    if os.geteuid() != 0:
        print("wsl_bridge_guard: must run as root (wsl_root_check.py starts it)", file=sys.stderr)
        return 2
    os.umask(0o022)  # the log and the heartbeat are for everyone to read
    held = take_lock(lock)
    if held is None:
        return 0  # one is already running
    me = os.path.abspath(__file__)
    started = os.stat(me).st_mtime_ns

    refused = []

    def changed():
        try:
            now_at = os.stat(me).st_mtime_ns
        except OSError:
            return False
        if now_at == started:
            return False
        if all(w.root_only(f, owner) for f in (me, w.__file__)):
            return True
        if refused != [now_at]:  # once for each change
            refused[:] = [now_at]
            guard.log("this file changed but is not root-only: the running copy goes on")
        return False

    guard = Guard(log=logger(log_path))
    guard.recall(state)
    guard.log("started, blocks %d, pid %d" % (guard.blocks(), os.getpid()))
    loop(guard, state, rounds=rounds, sleep=sleep, changed=changed,
         restart=lambda: os.execv(sys.executable, [sys.executable, "-I", me]))  # the lock file closes on exec, so the new copy takes it
    return 0


if __name__ == "__main__":
    sys.exit(main())

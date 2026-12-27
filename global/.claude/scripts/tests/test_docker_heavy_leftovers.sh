#!/usr/bin/env bash
# Tests for what docker-heavy.sh removes when a run ends (27 Dec 2026: every test run deletes its own leftovers). A stub docker that keeps
# containers, volumes and networks as files stands in for the engine; nothing here touches the real one.
# run_docker_heavy_leftovers_docker.sh is the same proof against a real engine.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/closed_room_guard.sh"

SCRIPT="$(cd "$(dirname "$0")/.." && pwd -P)/docker-heavy.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/dh-left.XXXXXX")"
BIN="$TMP/bin"; HOME_T="$TMP/home"; ST="$TMP/engine"; SCRATCH="$TMP/scratch"
mkdir -p "$BIN" "$HOME_T" "$ST/containers" "$ST/volumes" "$ST/networks" "$SCRATCH"
cleanup_all() { touch "$ST/release"; wait 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup_all EXIT

# The stub engine. An object is a file named after it under containers/, volumes/ or networks/, holding one label a line.
# `run` words the stub reads after the image: hold=<name> (stay until $ST/release-<name> or $ST/release exists), fail, detach.
cat >"$BIN/docker" <<'STUB'
#!/usr/bin/env python3
import json, os, sys, time
st = os.environ["FAKE_ST"]
a = sys.argv[1:]

def values(flag):
    return [a[i + 1] for i, x in enumerate(a[:-1]) if x == flag]

def put(kind, name, labels):
    p = os.path.join(st, kind, name)
    if not os.path.exists(p):   # an existing object keeps its own labels
        open(p, "w").write("".join(l + "\n" for l in labels))

def listed(kind):
    want = [v[len("label="):] for v in values("--filter")]
    for n in sorted(os.listdir(os.path.join(st, kind))):
        have = open(os.path.join(st, kind, n)).read().split("\n")
        if all(w in have for w in want):
            print(n)

def remove(kind, names):
    for n in names:
        if not n.startswith("-"):
            try:
                os.remove(os.path.join(st, kind, n))
            except OSError:
                pass

def work(words):
    with open(os.path.join(st, "tmpdirs"), "a") as f:
        f.write(os.environ.get("DOCKER_HEAVY_TMP", "") + "\n")
    if os.environ.get("DOCKER_HEAVY_TMP"):
        open(os.path.join(os.environ["TMPDIR"], "scratch.txt"), "w").write("x")
    for w in words:
        if w.startswith("hold="):
            open(os.path.join(st, "holding-" + w[5:]), "w").close()
            for _ in range(600):
                if os.path.exists(os.path.join(st, "release-" + w[5:])) or os.path.exists(os.path.join(st, "release")):
                    break
                time.sleep(0.1)
    sys.exit(7 if "fail" in words else 0)

if a[0] == "version":
    print("29.1.5")
elif a[0] == "ps":
    listed("containers")
elif a[0] == "kill":
    pass
elif a[0] == "rm":
    remove("containers", a[1:])
elif a[0] in ("volume", "network"):
    kind = a[0] + "s"
    if a[1] == "ls":
        listed(kind)
    elif a[1] == "rm":
        remove(kind, a[2:])
    elif a[1] == "create":
        open(os.path.join(st, "created"), "a").write(a[-1] + "\n")
        put(kind, a[-1], values("--label"))
elif a[0] == "run":
    name = "c%d" % os.getpid()
    put("containers", name, values("--label"))
    for v in values("-v"):
        src = v.split(":")[0]
        put("volumes", "anon-" + name if src.startswith("/") and ":" not in v else src, []) if not (src.startswith("/") and ":" in v) else None
    work(a)
elif a[0] == "compose":
    proj = (values("-p") or [os.environ.get("FAKE_PROJECT", "")])[0]
    if "config" in a:
        print(json.dumps({"name": proj, "services": {"t": {"environment": {"PASSWORD": "stub-not-a-secret"}}}}))
        sys.exit(0)
    label = "com.docker.compose.project=" + proj
    put("containers", "c%d" % os.getpid(), [label] + values("--label"))
    put("containers", proj + "-db-1", [label])
    put("volumes", proj + "_data", [label])
    put("networks", proj + "_default", [label])
    work(a)
STUB
chmod +x "$BIN/docker"

checks=0
fail() { printf 'not ok: %s\n' "$1" >&2; find "$ST" -type f | sed "s|$ST/|  engine: |" >&2; exit 1; }
ok() { checks=$((checks + 1)); }
dh() { HOME="$HOME_T" TMPDIR="$SCRATCH" PATH="$BIN:$PATH" FAKE_ST="$ST" DOCKER_HEAVY_OLLAMA_WAIT=0 DOCKER_HEAVY_OUTSIDE_MB=0 bash "$SCRIPT" "$@"; }
wait_for() { local i; for i in $(seq 1 150); do [ -e "$1" ] && return 0; sleep 0.1; done; return 1; }
have() { [ -e "$ST/$1" ]; }
# of <tag>: how many engine objects carry the tag's label
of() { grep -rlx "docker-heavy=$1" "$ST/containers" "$ST/volumes" "$ST/networks" 2>/dev/null | wc -l; }
temps() { find "$SCRATCH" -maxdepth 1 -name 'dh-run.*' | wc -l; }
records() { find "$HOME_T/.cache/docker-heavy/jobs" -name '*.made' 2>/dev/null | wc -l; }
# until_clean <tag>: the job's containers, volumes, temp folder and record are all gone (a killed job is finished by its watcher)
until_clean() {
  local i
  for i in $(seq 1 150); do [ "$(of "$1")" = 0 ] && [ "$(temps)" = "$2" ] && [ "$(records)" = "$3" ] && return 0; sleep 0.1; done
  return 1
}

# Things that existed before any run: a stopped container with the same tag (an older run's), a volume, a compose project's volume.
printf 'docker-heavy=pass\n' >"$ST/containers/old-pass"
: >"$ST/volumes/keepme"
printf 'com.docker.compose.project=olddata\n' >"$ST/volumes/olddata_data"

# A passing run leaves nothing of its own.
dh --tag pass -- docker run -v newvol:/n -v keepme:/k --mount type=volume,src=mountvol,dst=/m img true >/dev/null 2>&1 || fail "a passing run exits 0"; ok
[ -n "$(cat "$ST/tmpdirs")" ] || fail "the run got its own temp folder"; ok
[ "$(temps)" = 0 ] || fail "the passing run's temp folder is gone"; ok
have volumes/newvol && fail "the volume -v made is gone"; ok
have volumes/mountvol && fail "the volume --mount made is gone"; ok
have volumes/keepme || fail "a volume that existed before stays"; ok
grep -qx keepme "$ST/created" && fail "a volume that existed before is never created again (its labels are not this run's to set)"; ok
grep -qx newvol "$ST/created" || fail "a new volume is created with the run's label first"; ok
have containers/old-pass || fail "a container that existed before stays, even with the same tag"; ok
[ "$(of pass)" = 1 ] || fail "only the older container is left with that tag, found $(of pass)"; ok
[ "$(records)" = 0 ] || fail "no record left"; ok
rm "$ST/containers/old-pass"

# A failing run keeps its exit status and leaves nothing.
rc=0; dh --tag bad -- docker run -v badvol:/b img fail >/dev/null 2>&1 || rc=$?
[ "$rc" = 7 ] || fail "a failing run's status comes through, got $rc"; ok
[ "$(of bad)" = 0 ] && [ "$(temps)" = 0 ] || fail "the failing run left something"; ok

# A run that times out leaves nothing.
rc=0; dh --tag slow --timeout 2 -- docker run -v slowvol:/s img hold=never >/dev/null 2>&1 || rc=$?
[ "$rc" != 0 ] || fail "a timed-out run fails"; ok
[ "$(of slow)" = 0 ] && [ "$(temps)" = 0 ] || fail "the timed-out run left something"; ok

# A neighbour runs beside; a run cancelled halfway and one killed outright leave nothing, and the neighbour keeps everything.
dh --light --tag neighbour -- docker run -v nvol:/n img hold=neighbour >/dev/null 2>&1 &
npid=$!
wait_for "$ST/holding-neighbour" || fail "the neighbour started"; ok
kept() { [ "$(of neighbour)" = 2 ] && [ "$(temps)" = 1 ] && [ "$(records)" = 1 ]; }
kept || fail "the neighbour holds a container, a volume, a temp folder and a record"; ok

dh --tag cancelled -- docker run -v cvol:/c img hold=cancelled >/dev/null 2>&1 &
cpid=$!
wait_for "$ST/holding-cancelled" || fail "the run to cancel started"; ok
[ "$(of cancelled)" = 2 ] && [ "$(temps)" = 2 ] || fail "the run to cancel holds its things"; ok
dh --cancel cancelled >/dev/null 2>&1 || fail "--cancel found it"; ok
wait "$cpid" && fail "a cancelled run fails"; ok
until_clean cancelled 1 1 || fail "the cancelled run left something"; ok
kept || fail "cancelling touched the neighbour"; ok

dh --tag killed -- docker run -v kvol:/k img hold=killed >/dev/null 2>&1 &
kpid=$!
wait_for "$ST/holding-killed" || fail "the run to kill started"; ok
target=$(cut -f1 "$HOME_T/.cache/docker-heavy/jobs/killed.job")
kill -KILL "$target"
wait "$kpid" 2>/dev/null && fail "a killed run fails"; ok
until_clean killed 1 1 || fail "the run killed with -9 left something"; ok
kept || fail "killing touched the neighbour"; ok
touch "$ST/release-neighbour"
wait "$npid" || fail "the neighbour finished"; ok
until_clean neighbour 0 0 || fail "the neighbour removed its own things when it ended"; ok

# A record left behind (a reboot: no watcher) is finished by the next job.
mkdir -p "$SCRATCH/dh-run.abc123"
printf 'docker-heavy.run=1-2-3\n' >"$ST/containers/deadc"
printf 'com.docker.compose.project=again\n' >"$ST/volumes/again_data"
printf 'run=1-2-3\nowner=999999999\nstart=1\ntmp=%s\nproject=again\n' "$SCRATCH/dh-run.abc123" >"$HOME_T/.cache/docker-heavy/jobs/1-2-3.made"
dh --tag next -- docker run img true >/dev/null 2>&1 || fail "the next job runs"; ok
have containers/deadc && fail "the dead job's container is gone"; ok
[ "$(temps)" = 0 ] && [ "$(records)" = 0 ] || fail "the dead job's temp folder and record are gone"; ok
have volumes/again_data || fail "a long-dead record removed a project that may be in use again"; ok

# A record is a file any session could write: it cannot name a folder to delete, and --after takes no file from elsewhere.
mkdir -p "$SCRATCH/dh-run./x" "$SCRATCH/real/dh-run.zzzzzz"
ln -s "$SCRATCH/real" "$SCRATCH/link"
printf 'run=4-5-6\nowner=999999999\nstart=1\ntmp=%s\n' "$SCRATCH/link/dh-run.zzzzzz" >"$HOME_T/.cache/docker-heavy/jobs/4-5-6.made"
printf 'run=7-8-9\nowner=999999999\nstart=1\ntmp=%s\n' "$SCRATCH/dh-run./x/.." >"$HOME_T/.cache/docker-heavy/jobs/7-8-9.made"
dh --tag forged -- docker run img true >/dev/null 2>&1 || fail "a job runs beside forged records"; ok
[ -d "$SCRATCH/real/dh-run.zzzzzz" ] || fail "a path through a link was deleted"; ok
[ -d "$SCRATCH/dh-run./x" ] || fail "a path with .. in it was deleted"; ok
mkdir -p "$SCRATCH/elsewhere/dh-run.qqqqqq"
printf 'run=1-1-1\nowner=999999999\nstart=1\ntmp=%s\n' "$SCRATCH/elsewhere/dh-run.qqqqqq" >"$SCRATCH/elsewhere/1-1-1.made"
rc=0; dh --after "$SCRATCH/elsewhere/1-1-1.made" >/dev/null 2>&1 || rc=$?
[ "$rc" = 2 ] && [ -d "$SCRATCH/elsewhere/dh-run.qqqqqq" ] || fail "--after took a record from outside the jobs folder (status $rc)"; ok
rm -rf "$SCRATCH/dh-run." "$SCRATCH/real" "$SCRATCH/link" "$SCRATCH/elsewhere"

# A compose project this run created goes: containers, volume, network. The project name comes from config and no value is printed.
out=$(FAKE_PROJECT=fresh dh --tag c1 -- docker compose run t true 2>&1) || fail "compose run exits 0"; ok
[[ "$out" != *stub-not-a-secret* ]] || fail "the resolved compose file was printed"; ok
[ -z "$(grep -rl 'com.docker.compose.project=fresh' "$ST" 2>/dev/null)" ] || fail "the new project is gone"; ok

# A project that existed before keeps its things; only this run's own one-off container goes.
dh --tag c2 -- docker compose -p olddata run t true >/dev/null 2>&1 || fail "compose in an existing project exits 0"; ok
have volumes/olddata_data || fail "the existing project's volume stays"; ok
have containers/olddata-db-1 || fail "the existing project's other container stays"; ok
[ "$(of c2)" = 0 ] || fail "this run's one-off container is gone"; ok

# Two runs in one new project: the first to end leaves it, the last one out removes it.
dh --tag first -- docker compose -p shared run t hold=first >/dev/null 2>&1 &
fpid=$!
wait_for "$ST/holding-first" || fail "the first compose run started"; ok
dh --light --tag second -- docker compose -p shared run t hold=second >/dev/null 2>&1 &
spid=$!
wait_for "$ST/holding-second" || fail "the second compose run started"; ok
touch "$ST/release-first"; wait "$fpid" || fail "the first compose run finished"; ok
have volumes/shared_data && have containers/shared-db-1 || fail "the first to end removed the project under the second"; ok
touch "$ST/release-second"; wait "$spid" || fail "the second compose run finished"; ok
[ -z "$(grep -rl 'com.docker.compose.project=shared' "$ST" 2>/dev/null)" ] || fail "the last one out removes the project"; ok

# A stack started detached inside a project a live run created stays up when that run ends.
dh --tag owner -- docker compose -p joined run t hold=owner >/dev/null 2>&1 &
opid=$!
wait_for "$ST/holding-owner" || fail "the owning compose run started"; ok
dh --light -- docker compose -p joined up -d >/dev/null 2>&1 || fail "up -d beside it exits 0"; ok
touch "$ST/release-owner"; wait "$opid" || fail "the owning compose run finished"; ok
have containers/joined-db-1 && have volumes/joined_data || fail "the first run removed the detached stack"; ok

# up -d that succeeds stays running; up -d that fails does not.
dh -- docker compose -p served up -d >/dev/null 2>&1 || fail "up -d exits 0"; ok
have containers/served-db-1 && have volumes/served_data || fail "a detached stack stays up"; ok
rc=0; dh -- docker compose -p broken up -d fail >/dev/null 2>&1 || rc=$?
[ "$rc" = 7 ] || fail "a failed up -d keeps its status"; ok
[ -z "$(grep -rl 'com.docker.compose.project=broken' "$ST" 2>/dev/null)" ] || fail "a failed up -d leaves nothing"; ok
# a -d that belongs to the service's own command does not count as detached
dh -- docker compose -p inner run t ls -d >/dev/null 2>&1 || fail "compose run with a command -d exits 0"; ok
have containers/inner-db-1 && fail "the command's own -d was taken for detached"; ok

# A long-dead record never hands its project to a live run that only works in it: that run would remove a stack someone started again.
printf 'com.docker.compose.project=back\n' >"$ST/volumes/back_data"
dh --tag user -- docker compose -p back run t hold=user >/dev/null 2>&1 &
upid=$!
wait_for "$ST/holding-user" || fail "the run in the restarted project started"; ok
printf 'run=2-3-4\nowner=999999999\nstart=1\nproject=back\n' >"$HOME_T/.cache/docker-heavy/jobs/2-3-4.made"
dh --light -- docker run img true >/dev/null 2>&1 || fail "the job that reads the dead record runs"; ok
touch "$ST/release-user"; wait "$upid" || fail "the run in the restarted project finished"; ok
have volumes/back_data || fail "a long-dead record gave a live run the project, and it was removed"; ok

echo "test_docker_heavy_leftovers: $checks checks passed"

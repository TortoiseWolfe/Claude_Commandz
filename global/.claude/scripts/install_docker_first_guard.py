#!/usr/bin/env python3
"""Install the Docker-first guard hook on this machine: one file copied, one settings entry added, and every already-live hook that git says is only an older copy refreshed.
Use when: a person turns the Docker-first guard on or off on a machine, or brings the live guards up to the merged main (never a blind repo-wide hook sync).

Jonathan's rule (18 Nov 2026): "always Docker first! for all our projects". This puts the hook that enforces it in place.

A person runs it in a terminal, from a checkout of this repo that has the merged hook:

  python3 global/.claude/scripts/install_docker_first_guard.py              install (safe to run again: it adds nothing twice)
  python3 global/.claude/scripts/install_docker_first_guard.py --uninstall  the off switch: remove the entry, then the file
  python3 global/.claude/scripts/install_docker_first_guard.py --dry-run    say what would change, change nothing

It does three things, in this order, and is on purpose NOT part of any repo-wide hook or script sync (install_global.py,
install_scripts.py): the public repo was scrubbed, and a whole-folder sync could arm other live guards with placeholder text. Step 3
copies other hooks, so what protects against that is the git-history rule below plus a placeholder check on the new bytes, not the
narrowness of the command.
  1. copies hooks/docker-first-guard.py (the file beside this script's own folder) to ~/.claude/hooks/ FIRST, because a settings
     entry that points at a missing file makes every Bash call fail;
  2. merges one PreToolUse entry (matcher "Bash") into ~/.claude/settings.json: the JSON is parsed, the entry added only if its
     command is not already there, and the file written back with its own indent. A settings file that is not valid JSON is
     left alone and the run stops.
  3. (one run installs every fixed guard) refreshes each other hook under global/.claude/hooks/ (.py or .sh) that is ALREADY live in
     ~/.claude/hooks/ and differs from the repo file, but only when the checkout stands exactly at origin/main (otherwise the whole step
     is skipped with a warning) and the hook passes these checks: the repo file is clean against HEAD; the live copy equals some earlier
     committed version of that same path (a live copy that matches no commit is a live-only edit); the live copy is not a symlink; and
     the new bytes carry no scrub placeholder text (@example.com, REDACTED, <redacted, PLACEHOLDER) that the live copy did not have
     (a scrub commit after real values would otherwise pass the history rule). A hook that fails a check is SKIPPED with a warning and
     never overwritten. A hook that is not live is never added, and docker-first-guard.py keeps its own flow above. No settings entry
     changes (these hooks are already registered). --hooks-src none turns this step off.
     When the whole step is skipped, the last line still starts PASS but ends "; WARNING other hooks were NOT checked: <why>".
     --require-current-hooks turns that skip into FAIL (exit 2, nothing changed); --uninstall and --hooks-src none ignore it.
     --require-hook NAME (repeatable, e.g. --require-hook secret-guard.py) names the hook the run is for: when it does not end byte-equal to the repo copy (skipped as a scrubbed
     copy or a live-only edit, not live, or not refreshed) the run is FAIL, exit 2, nothing changed, never PASS. Other hooks that are skipped stay a note; only the named ones decide.
     A repo hook that is NOT live but that a live hook's text names (as a whole word) gets a "NOT LIVE" note; the run never adds it.
Then it proves the result by running the registered command the way Claude Code does (a Bash payload on stdin, an empty HOME so no
exemption file can matter): "npm --version" must pass and "npm ci" must be refused with the quoted rule. Each refreshed hook must then
be byte-equal to the repo file and compile (bash -n for .sh); secret-guard.py is also run as Claude Code runs it (python3 -I, empty
HOME): "ls -la" must pass and "cat ~/.config/afa/gmail/token.json" must be refused. The last line is
"PASS ..." or "FAIL <exact reason>". On a failure after a change it puts both files back from the backup it took first.
Backups and an undo.sh go to ~/.claude/state/docker-first-guard-backups/<stamp>/.

No exemption file is created or read here; the hook reads ~/.config/afa/docker-first-exempt.txt itself, and only Jonathan's word adds one.
Exit 0 = PASS, 1 = FAIL (after undoing itself), 2 = could not start (nothing changed).
"""
import argparse
import datetime
import hashlib
import json
import os
import pwd
import re
import subprocess
import sys
import tempfile

HOOK_NAME = "docker-first-guard.py"
# -I: the guard starts from known code only, so a stray file or a PYTHON variable cannot change how it behaves.
COMMAND = "python3 -I ~/.claude/hooks/docker-first-guard.py"
LEGACY_COMMAND = "python3 ~/.claude/hooks/docker-first-guard.py"  # written before issue 82; upgraded in place, removed by --uninstall
ENTRY = {"matcher": "Bash", "hooks": [{"type": "command", "command": COMMAND, "timeout": 5}]}
RULE = "always Docker first! for all our projects"
# The one permission rule the install adds (auto mode sends a merge to its classifier; this narrow, path-bound rule skips it
# while lane_merge.py's own gate and the PreToolUse guards still run). The string is literal, tilde and all: Claude Code matches a
# Bash rule against the whole command text with "*" as any text and does not expand "~" or normalize the path, so it is the
# one command form a lane types. -I makes python ignore the current folder and PYTHON variables; lane_merge.py refuses without it.
# The script now runs from a root-owned folder that a person fills with sudo (issue 474), so a session cannot rewrite it.
LOCK_DIR = "/usr/local/lib/afa-merge"
ALLOW_RULE = "Bash(python3 -I /usr/local/lib/afa-merge/lane_merge.py *)"
OLD_ALLOW_RULE = "Bash(python3 -I ~/.claude/scripts/lane_merge.py *)"  # the home-folder form the install replaces and uninstall also removes
PLACEHOLDER_RE = re.compile(rb"@example\.(?:com|org|net)|REDACTED|<redacted|PLACEHOLDER", re.I)


class Stop(Exception):
    """A reason to stop; exit_code 2 = nothing changed yet, 1 = something changed and was put back."""

    def __init__(self, msg, code=2):
        super().__init__(msg)
        self.code = code


MACHINE_SKIPPED_HOOKS = {"muse-drafts.sh": {"NCC-74656"}}  # hook file -> machine names (the line in ~/.config/afa/machine) where a run never refreshes it


def machine_name():
    """The first line of ~/.config/afa/machine (the HOME of the process), or "" when there is no such file."""
    try:
        with open(os.path.expanduser("~/.config/afa/machine")) as f:
            return f.readline().strip()
    except OSError:
        return ""


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_atomic(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".dfg-new"
    with open(tmp, "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def registered(settings):
    """Every (group, hook) in hooks.PreToolUse whose command is ours."""
    found = []
    for group in settings.get("hooks", {}).get("PreToolUse", []):
        for hook in group.get("hooks", []):
            if hook.get("command") == COMMAND:
                found.append((group, hook))
    return found


def parse_settings(raw, path):
    try:
        settings = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Stop(f"{path} is not valid JSON ({e}); left alone")
    if not isinstance(settings, dict):
        raise Stop(f"{path} is not a JSON object; left alone")
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict) or not isinstance(hooks.get("PreToolUse", []), list):
        raise Stop(f"{path}: hooks or hooks.PreToolUse has an unexpected shape; left alone")
    for group in hooks.get("PreToolUse", []):
        if not isinstance(group, dict) or not isinstance(group.get("hooks", []), list):
            raise Stop(f"{path}: a PreToolUse group has an unexpected shape; left alone")
        if any(not isinstance(h, dict) for h in group.get("hooks", [])):
            raise Stop(f"{path}: a PreToolUse hook has an unexpected shape; left alone")
    perms = settings.get("permissions", {})
    if not isinstance(perms, dict) or not isinstance(perms.get("allow", []), list):
        raise Stop(f"{path}: permissions or permissions.allow has an unexpected shape; left alone")
    return settings


def add_allow(settings, rule):
    """True when the rule was added at the end of permissions.allow; one already there (or another rule kept in order) is left as is."""
    allow = settings.setdefault("permissions", {}).setdefault("allow", [])
    if rule in allow:
        return False
    allow.append(rule)
    return True


def remove_allow(settings, rule):
    """True when the rule was removed; every other string stays, in order."""
    allow = settings.get("permissions", {}).get("allow", [])
    if rule not in allow:
        return False
    allow[:] = [a for a in allow if a != rule]
    return True


def indent_of(raw):
    """The indent the file already uses (so the merge does not reformat the whole file)."""
    m = re.search(rb"\n([ \t]+)\S", raw)
    if not m:
        return 2
    ws = m.group(1)
    return "\t" if ws.startswith(b"\t") else len(ws)


def dump(settings, raw):
    text = json.dumps(settings, indent=indent_of(raw), ensure_ascii=False)
    if raw.endswith(b"\n"):
        text += "\n"
    return text.encode("utf-8")


def legacy_registered(settings):
    """Every (group, hook) still written the old plain way, without -I."""
    found = []
    for group in settings.get("hooks", {}).get("PreToolUse", []):
        for hook in group.get("hooks", []):
            if hook.get("command") == LEGACY_COMMAND:
                found.append((group, hook))
    return found


def add_entry(settings):
    """True when settings had to change. A second run finds ours and adds nothing.
    An old plain entry is upgraded in place to the -I form (a plain one beside an -I one is dropped), never duplicated."""
    old = legacy_registered(settings)
    have_new = bool(registered(settings))
    if not old:
        if have_new:
            return False
        settings.setdefault("hooks", {}).setdefault("PreToolUse", []).append(json.loads(json.dumps(ENTRY)))
        return True
    groups = settings["hooks"]["PreToolUse"]
    for i, (group, hook) in enumerate(old):
        if i == 0 and not have_new:
            hook["command"] = COMMAND
        else:
            group["hooks"].remove(hook)
            if not group["hooks"] and group in groups:
                groups.remove(group)
    return True


def remove_entry(settings):
    """True when something was removed (the -I form and the old plain form). A group left with no hooks is dropped; every other group stays."""
    removed = False
    groups = settings.get("hooks", {}).get("PreToolUse", [])
    for group in list(groups):
        before = len(group.get("hooks", []))
        group["hooks"] = [h for h in group.get("hooks", []) if h.get("command") not in (COMMAND, LEGACY_COMMAND)]
        if len(group["hooks"]) != before:
            removed = True
            if not group["hooks"]:
                groups.remove(group)
    return removed


def smoke(settings_home, settings):
    """None when the guard works, else the exact failure."""
    entries = registered(settings)
    if not entries:
        return "settings.json has no PreToolUse entry for the guard"
    command_text = entries[0][1]["command"]
    with tempfile.TemporaryDirectory(prefix="dfg-smoke-") as scratch:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": scratch}
        cmd = command_text.replace("~/.claude", settings_home)
        for text, want in (("npm --version", 0), ("npm ci", 2)):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": text}, "cwd": scratch})
            try:
                r = subprocess.run(["sh", "-c", cmd], input=payload, capture_output=True, text=True, env=env, timeout=20)
            except subprocess.TimeoutExpired:
                return f'smoke "{text}": the hook did not answer in 20 seconds'
            if r.returncode != want:
                return f'smoke "{text}": exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}'
            if want == 2 and RULE not in r.stderr:
                return f'smoke "{text}": refused, but the message does not quote the rule; stderr: {r.stderr.strip()[:200]}'
    return None


def plan_state(home):
    hook = os.path.join(home, "hooks", HOOK_NAME)
    return hook, os.path.join(home, "settings.json"), read_bytes(hook), read_bytes(os.path.join(home, "settings.json"))


def git_bytes(repo, *args):
    r = subprocess.run(["git", "--literal-pathspecs", "-C", repo] + list(args), capture_output=True, timeout=30)  # a file name with * or [ in it is that name, not a pattern
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode('utf-8', 'replace').strip()[:150]}")
    return r.stdout


def repo_not_ready(repo):
    """None when the checkout stands exactly at origin/main (the merged state the README tells a person to install from), else why the phase is skipped.
    A branch with a fix not yet merged, or a main that was never fetched, must not push its files into the live hooks."""
    try:
        head = git_bytes(repo, "rev-parse", "HEAD").strip()
        origin = git_bytes(repo, "rev-parse", "--verify", "-q", "refs/remotes/origin/main").strip()
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return "this checkout has no origin/main to compare with (run: git fetch origin main)"
    if head != origin:
        return "this checkout is not at origin/main (run: git fetch origin main, then check out origin/main)"
    return None


def introduces_placeholders(new, before):
    """True when the new bytes hold scrub placeholder text (PLACEHOLDER_RE) that the live copy did not have. Counted, not just searched: secret-guard.py itself
    names REDACTED and PLACEHOLDER, so a hit the live copy already carries is no sign of a scrub; a scrub commit that follows real values would add one."""
    def count(data):
        out = {}
        for m in PLACEHOLDER_RE.finditer(data):
            k = m.group(0).lower()
            out[k] = out.get(k, 0) + 1
        return out
    have = count(before)
    return any(n > have.get(k, 0) for k, n in count(new).items())


def hook_skip_reason(repo, path, live_bytes):
    """None when a live hook may be refreshed from the repo file at path, else why not. Rules from git, nothing guessed:
    the repo file is clean against HEAD (no edit that was never committed), and the live copy equals some committed version of that same
    path (so it is an older copy of the file, never a live-only edit that a refresh would destroy). A commit that deleted the path in
    between has no file to compare and is passed over."""
    if not repo:
        return "no git checkout found beside the hooks folder"
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(repo))
        if git_bytes(repo, "status", "--porcelain", "--", rel).strip():
            return "the repo copy has changes that are not committed"
        for h in git_bytes(repo, "log", "-n", "300", "--format=%H", "--", rel).decode().split():
            try:
                if git_bytes(repo, "show", f"{h}:{rel}") == live_bytes:
                    return None
            except RuntimeError:
                continue  # that commit deleted the file
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        return f"git could not say ({e})"
    return "the live copy matches no committed version of the file (a live-only edit); not overwritten"


def plan_hooks(home, hooks_src, repo):
    """(todo, notes, skipped_why): every tracked hook file (.py or .sh) that is live under home/hooks and differs from the repo file and passes hook_skip_reason.
    skipped_why is the repo_not_ready reason when the whole phase was skipped, else None."""
    todo, notes = [], []
    if not hooks_src or not os.path.isdir(hooks_src):
        return todo, notes, None
    if repo:
        why = repo_not_ready(repo)
        if why:
            notes.append(f"other hooks: SKIPPED, {why}")
            return todo, notes, why
    for name in sorted(os.listdir(hooks_src)):
        path = os.path.join(hooks_src, name)
        if name == HOOK_NAME or not name.endswith((".py", ".sh")) or not os.path.isfile(path):
            continue
        live = os.path.join(home, "hooks", name)
        before = read_bytes(live)
        if before is None:
            continue  # not live on this machine: nothing to refresh, and this run adds no new hook
        new = read_bytes(path)
        if new == before:
            continue
        if name in MACHINE_SKIPPED_HOOKS and machine_name() in MACHINE_SKIPPED_HOOKS[name]:
            # hub, 1 Dec 2026: the tower keeps muse-drafts.sh out of settings.json ([MUSE>CC] is NX-01's job), so a refresh there is a step nobody needs; the run says so
            notes.append(f"hook {name}: SKIPPED, this machine ({machine_name()}) keeps it out of settings.json; not refreshed")
            continue
        if os.path.islink(live):
            notes.append(f"hook {name}: SKIPPED, the live copy is a symlink (a refresh would replace the link, not the file it points to)")
            continue
        if introduces_placeholders(new, before):
            notes.append(f"hook {name}: SKIPPED, the repo copy carries placeholder text the live copy does not have (a scrubbed copy); not overwritten")
            continue
        why = hook_skip_reason(repo, path, before)
        if why:
            notes.append(f"hook {name}: SKIPPED, {why}")
            continue
        todo.append({"name": name, "live": live, "before": before, "new": new, "mode": os.stat(live).st_mode & 0o777})
    notes.extend(not_live_notes(home, hooks_src))
    return todo, notes, None


def not_live_notes(home, hooks_src):
    """Notes for repo hooks that are not live but that a live hook's repo text names as a whole word."""
    names = [n for n in sorted(os.listdir(hooks_src)) if n != HOOK_NAME and n.endswith((".py", ".sh")) and os.path.isfile(os.path.join(hooks_src, n))]
    live_names = [n for n in names if read_bytes(os.path.join(home, "hooks", n)) is not None]
    texts = {}
    for g in live_names:
        raw = read_bytes(os.path.join(hooks_src, g))
        if raw is not None:
            texts[g] = raw.decode("utf-8", errors="replace")
    out = []
    for f in names:
        if f in live_names:
            continue
        pat = re.compile(r"(?<![\w.-])" + re.escape(f) + r"(?![\w-])")
        for g, text in texts.items():
            if pat.search(text):
                out.append(f"hook {f}: NOT LIVE, but live hook {g} loads it; this run does not add hooks (a person decides: copy it beside {g})")
                break
    return out


def smoke_hook(item, home):
    """None when the refreshed hook works, else the exact failure. secret-guard.py is run the way Claude Code runs it (python3 -I, an empty HOME):
    "ls -la" must pass and a read of the mail token's folder must be refused. Any other hook: byte-equal, and it must compile (bash -n for .sh)."""
    name, live = item["name"], item["live"]
    if read_bytes(live) != item["new"]:
        return f"{name}: the file on disk is not the repo file"
    if name.endswith(".sh"):
        r = subprocess.run(["bash", "-n", live], capture_output=True, text=True, timeout=20)
        return None if r.returncode == 0 else f"{name}: bash -n failed: {r.stderr.strip()[:200]}"
    try:
        compile(item["new"], name, "exec")
    except (SyntaxError, ValueError) as e:
        return f"{name}: does not compile: {e}"
    if name != "secret-guard.py":
        return None
    with tempfile.TemporaryDirectory(prefix="dfg-smoke-") as scratch:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": scratch}
        for text, want in (("ls -la", 0), ("cat ~/.config/afa/gmail/token.json", 2)):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": text}, "cwd": scratch})
            try:
                r = subprocess.run([sys.executable, "-I", live], input=payload, capture_output=True, text=True, env=env, timeout=20)
            except subprocess.TimeoutExpired:
                return f'{name} smoke "{text}": no answer in 20 seconds'
            if r.returncode != want:
                return f'{name} smoke "{text}": exit {r.returncode}, wanted {want}; stderr: {r.stderr.strip()[:200]}'
    return None


def backup(home, stamp, hook_before, settings_before, extras=()):
    folder = os.path.join(home, "state", "docker-first-guard-backups", stamp)
    os.makedirs(folder, exist_ok=True)
    lines = ["#!/bin/sh", "# puts back the files this run touched", "set -e"]
    for item in extras:  # the other hooks refreshed in the same run
        keep = os.path.join(folder, "hooks", item["name"])
        write_atomic(keep, item["before"], item["mode"])
        lines.append(f'cp -p "{keep}" "{item["live"]}"')
    hook, settings = os.path.join(home, "hooks", HOOK_NAME), os.path.join(home, "settings.json")
    if hook_before is not None:
        write_atomic(os.path.join(folder, HOOK_NAME), hook_before)
        lines.append(f'cp -p "{os.path.join(folder, HOOK_NAME)}" "{hook}"')
    else:
        lines.append(f'rm -f "{hook}"')
    if settings_before is not None:
        write_atomic(os.path.join(folder, "settings.json"), settings_before)
        lines.append(f'cp -p "{os.path.join(folder, "settings.json")}" "{settings}"')
    write_atomic(os.path.join(folder, "undo.sh"), ("\n".join(lines) + "\n").encode(), 0o755)
    return folder


def restore(hook, settings_path, hook_before, settings_before):
    if hook_before is None:
        try:
            os.remove(hook)
        except FileNotFoundError:
            pass
    else:
        write_atomic(hook, hook_before, 0o755)
    if settings_before is not None:
        write_atomic(settings_path, settings_before)


def required_hook_problem(name, home, hooks_src, todo, notes):
    """None when the hook the run was asked for (--require-hook) ends it current: refreshed by this run, or already byte-equal to the repo copy. Otherwise the reason it is not.
    5 Dec 2026: a run for secret-guard.py printed PASS while it skipped that very hook (an unrelated word in new code looked like scrub text), so the fix looked installed and was not."""
    if name == HOOK_NAME:
        return None  # the guard this script installs keeps its own flow (copied first, proved by the smoke test)
    if not hooks_src:
        return f"{name} cannot be checked: the other-hooks step is off (--hooks-src none)"
    new, live = read_bytes(os.path.join(hooks_src, name)), read_bytes(os.path.join(home, "hooks", name))
    if new is None:
        return f"{name} is not in the repo hooks folder {hooks_src}"
    if live is None:
        return f"{name} is not live under {os.path.join(home, 'hooks')} (this run adds no hook)"
    if new == live or any(item["name"] == name for item in todo):
        return None
    for note in notes:
        if note.startswith(f"hook {name}: SKIPPED"):
            return note
    return f"{name} differs from the repo copy and this run did not refresh it"


def install(home, source, dry, hooks_src=None, repo=None, require_current=False, require_hooks=()):
    src = read_bytes(source)
    if src is None:
        raise Stop(f"the hook file is missing: {source}")
    if PLACEHOLDER_RE.search(src):
        raise Stop(f"{source} carries placeholder text from the scrub; not installing it")
    hook, settings_path, hook_before, settings_before = plan_state(home)
    if settings_before is None:
        raise Stop(f"{settings_path} is missing; this is not a set-up ~/.claude (use --home to point at one)")
    settings = parse_settings(settings_before, settings_path)
    new_settings = json.loads(json.dumps(settings))
    rule = ALLOW_RULE
    added = add_entry(new_settings)
    rule_added = add_allow(new_settings, rule)
    old_removed = remove_allow(new_settings, OLD_ALLOW_RULE)
    added = added or rule_added or old_removed
    copy_needed = hook_before != src
    print(f"hook file:      {'copy to ' + hook if copy_needed else 'already current at ' + hook}")
    print(f"settings entry: {'add to ' + settings_path if added else 'already registered in ' + settings_path}")
    print(f"allow rule:     {'add ' + rule if rule_added else 'already allowed: ' + rule}")
    if old_removed:
        print(f"old rule:       remove {OLD_ALLOW_RULE}")
    if not os.path.isfile(os.path.join(LOCK_DIR, "lane_merge.py")):
        print(f"note:           {LOCK_DIR}/lane_merge.py is not installed yet; merges stop until a person installs it (lock-steps)")
    todo, notes, skipped_why = plan_hooks(home, hooks_src, repo)
    if skipped_why and require_current:
        raise Stop(f"other hooks were not checked: {skipped_why}")
    warn = f"; WARNING other hooks were NOT checked: {skipped_why}" if skipped_why else ""
    for item in todo:
        print(f"other hook:     refresh {item['live']} from the repo copy")
    for note in notes:
        print(note)
    for name in require_hooks:  # before any write: a run asked for a hook it did not bring current is a FAIL and changes nothing
        problem = skipped_why and f"other hooks were not checked: {skipped_why}" or required_hook_problem(name, home, hooks_src, todo, notes)
        if problem:
            raise Stop(f"the hook {name} was asked for (--require-hook) and is not current: {problem}")
    if dry:
        return "DRY-RUN nothing changed" + warn
    folder = None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        if copy_needed or added or todo:
            folder = backup(home, stamp, hook_before, settings_before, todo)
        if copy_needed:
            write_atomic(hook, src, 0o755)  # the file first: an entry that points at nothing breaks every Bash call
        elif hook_before is not None:
            os.chmod(hook, 0o755)
        if added:
            write_atomic(settings_path, dump(new_settings, settings_before))
        for item in todo:  # no settings entry is needed: these hooks are already registered and live
            write_atomic(item["live"], item["new"], item["mode"])
        failure = smoke(home, parse_settings(read_bytes(settings_path), settings_path))
        for item in todo:
            failure = failure or smoke_hook(item, home)
    except Exception as e:
        failure = str(e) if isinstance(e, Stop) else f"{type(e).__name__}: {e}"
    if failure:
        # every put-back is tried on its own: one that fails must not leave the rest of the hooks as the failed run wrote them
        undo = [lambda: restore(hook, settings_path, hook_before, settings_before)]
        undo += [(lambda it=item: write_atomic(it["live"], it["before"], it["mode"])) for item in todo]
        problems = []
        for step in undo:
            try:
                step()
            except Exception as e:
                problems.append(f"{type(e).__name__}: {e}")
        if problems:
            where = f"{folder}/undo.sh" if folder else "the backup"
            raise Stop(f"{failure}; NOT every file was put back ({'; '.join(problems)}); run sh {where}", 1)
        raise Stop(f"{failure}; all files put back" + (f" (backup {folder})" if folder else ""), 1)
    extra = f"; {len(todo)} other hook(s) refreshed: {', '.join(i['name'] for i in todo)}" if todo else ""
    return f"PASS the guard is installed and refuses host npm ci{extra}" + (f" (backup {folder})" if folder else " (nothing needed changing)") + warn


def uninstall(home, dry):
    hook, settings_path, hook_before, settings_before = plan_state(home)
    if settings_before is None:
        raise Stop(f"{settings_path} is missing; nothing to remove from")
    settings = parse_settings(settings_before, settings_path)
    new_settings = json.loads(json.dumps(settings))
    rule = ALLOW_RULE
    removed = remove_entry(new_settings)
    rule_removed = remove_allow(new_settings, rule)
    old_removed = remove_allow(new_settings, OLD_ALLOW_RULE)
    removed = removed or rule_removed or old_removed
    print(f"settings entry: {'remove from ' + settings_path if removed else 'not registered in ' + settings_path}")
    print(f"allow rule:     {'remove ' + rule if rule_removed else 'not present: ' + rule}")
    print(f"hook file:      {'remove ' + hook if hook_before is not None else 'not present at ' + hook}")
    if dry:
        return "DRY-RUN nothing changed"
    folder = None
    if removed or hook_before is not None:
        folder = backup(home, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), hook_before, settings_before)
    try:
        if removed:  # the entry first: a missing file with the entry still in place breaks every Bash call
            write_atomic(settings_path, dump(new_settings, settings_before))
        if hook_before is not None:
            os.remove(hook)
        left = parse_settings(read_bytes(settings_path), settings_path)
        left_allow = left.get("permissions", {}).get("allow", [])
        if registered(left) or rule in left_allow or OLD_ALLOW_RULE in left_allow or os.path.exists(hook):
            raise Stop("the entry or the file is still there after removal")
    except Exception as e:
        restore(hook, settings_path, hook_before, settings_before)
        raise Stop(f"{e}; both files put back" + (f" (backup {folder})" if folder else ""), 1)
    return "PASS the guard is switched off: entry and file removed" + (f" (backup {folder})" if folder else "")


def file_sha256(path):
    """The file's sha256, or None when it cannot be read (the install then fails at its own read)."""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def corpus_gate(root):
    """Stop (nothing changed) unless guard_corpus_check.py says CORPUS PASS for the guards under root. Runs before any live file is touched."""
    checker = os.path.join(root, "scripts", "guard_corpus_check.py")
    if not os.path.isfile(checker):
        raise Stop(f"the guard corpus failed: {checker} is missing")
    try:
        r = subprocess.run([sys.executable, "-I", checker, "--root", root], capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Stop(f"the guard corpus failed: the check could not finish ({type(e).__name__})")
    if r.returncode != 0:
        lines = (r.stdout or "").strip().splitlines()
        raise Stop("the guard corpus failed: " + (lines[-1] if lines else "no output from the check"))


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--home", default=os.path.expanduser("~/.claude"), help="the folder to install into (default ~/.claude)")
    ap.add_argument("--source", default=os.path.join(here, "..", "hooks", HOOK_NAME), help="the hook file to copy")
    ap.add_argument("--hooks-src", default=None, help="the repo's hooks folder whose already-live, changed hooks are refreshed too "
                    "(default: the hooks folder beside this script, only when --source is not given; 'none' turns the phase off)")
    ap.add_argument("--corpus-root", default=os.path.join(here, ".."), help="the global/.claude folder whose guards the guard corpus is run against "
                    "before anything is installed (default: the folder this script is in)")
    ap.add_argument("--uninstall", action="store_true", help="the off switch: remove the entry, then the file")
    ap.add_argument("--require-current-hooks", action="store_true", help="FAIL (nothing changed) when the other-hooks step is skipped because the checkout is not at origin/main")
    ap.add_argument("--require-hook", action="append", default=[], metavar="NAME", help="FAIL (nothing changed) unless this hook (for example secret-guard.py) ends the run byte-equal to the repo copy; "
                    "a SKIPPED hook is no PASS. Repeat the flag for more than one hook")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    home = os.path.abspath(os.path.expanduser(a.home))
    hooks_src = a.hooks_src
    if hooks_src is None and a.source == ap.get_default("source"):
        hooks_src = os.path.join(here, "..", "hooks")
    hooks_src = None if hooks_src in (None, "none") else os.path.abspath(hooks_src)
    repo = None
    if hooks_src and os.path.isdir(hooks_src):
        try:
            repo = git_bytes(hooks_src, "rev-parse", "--show-toplevel").decode().strip() or None
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            repo = None
    try:
        if not a.uninstall:
            # Live means the HOME environment's .claude OR the account's own (from the password database), so setting HOME
            # to another folder cannot drop the pins below for the real one.
            live_homes = {os.path.realpath(os.path.expanduser("~/.claude")), os.path.realpath(os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".claude"))}
            live = os.path.realpath(home) in live_homes
            corpus_root = os.path.abspath(a.corpus_root)
            if live:
                # A live install is checked against the guards beside this script, and installs only hooks that check ran on.
                if os.path.realpath(corpus_root) != os.path.realpath(ap.get_default("corpus_root")):
                    raise Stop("--corpus-root is for tests only; a live install runs the corpus beside this script")
                if os.path.realpath(a.source) != os.path.realpath(os.path.join(corpus_root, "hooks", HOOK_NAME)):
                    raise Stop("a live install copies only the hook the guard corpus checked (--source must be the default)")
                if hooks_src is not None and os.path.realpath(hooks_src) != os.path.realpath(os.path.join(corpus_root, "hooks")):
                    raise Stop("a live install refreshes only hooks the guard corpus checked (--hooks-src must be the default or none)")
            source_sha = file_sha256(a.source)
            corpus_gate(corpus_root)
            if file_sha256(a.source) != source_sha:
                raise Stop("the hook changed while the guard corpus ran; run the install again")
        line = uninstall(home, a.dry_run) if a.uninstall else install(home, os.path.abspath(a.source), a.dry_run, hooks_src, repo, a.require_current_hooks, tuple(a.require_hook))
    except Stop as e:
        print(f"FAIL {e}")
        return e.code
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())

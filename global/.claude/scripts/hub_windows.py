#!/usr/bin/env python3
"""hub_windows.py: how many hub windows are open and which one is Jonathan's, and whether he has said he is away.
Use when: before and after a hub hand-off (never two hubs), when he comes back, and inside hub-next.sh.

  hub_windows.py                    count the live hub windows and name his; exit 0 only when there is exactly one
  hub_windows.py --away "<words>"   exit 0 only when those words are a line he typed saying he is away, and he has typed
                                    nothing since; else print why and exit 1

A hub window is a live interactive claude process in the workspace folder with no AFA_LANE in its environment. His is
the one holding the newest line he typed. Typed lines are read the way decision_quotes.py reads them; the lines a
machine types (a hub's or a lane's start message, the hub's words to a lane) are not his. Closes and types nothing.
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import decision_quotes as dq  # noqa: E402

PROJECTS = os.path.expanduser("~/.claude/projects/-home-TurtleWolfe-repos")
SESSIONS = os.path.expanduser("~/.claude/sessions")
REPOS = "/home/TurtleWolfe/repos"
DAYS = 7  # how far back an "I am away" can be

HUB_START = re.compile(r"^\s*(?:You are the new NX-01 hub|Linux was restarted by )")
LANE_LINE = re.compile(r"^\s*(?:Hub:|Your task is in /)")
COMMAND_NAME = re.compile(r"<command-name>\s*(\S+?)\s*</command-name>")
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)

AWAY = re.compile(
    r"\b(?:i['\u2019]?m|i am|i['\u2019]?ll be|i will be)\s+(?:(?:now|going to be)\s+)?(?:away|afk|out|gone|offline|asleep)\b"
    r"|\b(?:i['\u2019]?m|i am)\s+(?:going|heading|off)\s+(?:out|away|to bed|to sleep)\b"
    r"|\b(?:i['\u2019]?m|i am)\s+(?:leaving|stepping (?:out|away))\b"
    r"|^\s*(?:going to bed|heading (?:to bed|out)|afk|good ?night)\b", re.I)
# "when I've told you I'm away" and "I'm not going to say I am away" are not him saying it.
NOT_SAYING = re.compile(r"\b(?:when|whenever|if|once|until|unless|whether|not|never|told you|say(?:s|ing)?)\b|n['\u2019]t\b", re.I)
# All that may follow the away phrase in its sentence. "I'm out of patience", "I'm leaving that to you" and "I'm away
# tomorrow" are not him saying he is away now. Refusing is the safe side: the old hub waits at the window.
AWAY_TAIL = re.compile(
    r"(?:\s+(?:right now|now|tonight|for now|for (?:the (?:rest of the )?(?:night|day|evening)|a (?:bit|while)|"
    r"(?:about )?(?:an|a few|\d+) (?:hours?|minutes?))))*[\s.!;)\"']*", re.I)


def _slash_command(d):
    """A slash command he typed, as "/name args", else ''. /clear and /prep at his window are him being there."""
    content = (d.get("message") or {}).get("content")
    if d.get("type") != "user" or d.get("isMeta") or not isinstance(content, str) or not content.startswith("<command-"):
        return ""
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return ""
    name = COMMAND_NAME.search(content)
    args = COMMAND_ARGS.search(content)
    args = args.group(1).strip() if args else ""
    if not name or HUB_START.match(args):
        return ""
    return (name.group(1) + " " + args).strip()


def typed_lines(path):
    """([(timestamp, text)] he typed in one transcript, whether it is a lane's). OSError when it cannot be read.

    A machine types into lanes: its "Hub:" lines and start messages are never his, and in a lane's transcript (the
    first text in it is one of those) neither is a slash command (/clear, /model). Anything else counts as his.
    """
    out, slash, lane, ev = [], [], None, dq.Evidence()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            when = str(d.get("timestamp") or "")
            before = len(ev.typed)
            dq._note_card(d, ev)  # what he typed into a card's Other box, never a clicked label
            out += [(when, t) for t in ev.typed[before:]]
            text = dq._human_user_text(d)
            att = d.get("attachment")
            if not text and d.get("type") == "attachment" and isinstance(att, dict) and att.get("type") == "queued_command":
                origin = att.get("origin")
                if isinstance(origin, dict) and origin.get("kind") == "human" and isinstance(att.get("prompt"), str):
                    text = re.sub(r"</?pasted_content[^>]*>", "", att["prompt"]).strip()
            if not text:
                command = _slash_command(d)
                if command:
                    slash.append((when, command))
                continue
            machine = bool(LANE_LINE.match(text))
            if lane is None:
                lane = machine
            if not machine and not HUB_START.match(text):
                out.append((when, text))
    return out + ([] if lane else slash), bool(lane)


def says_away(words, text):
    """True when `words` sit in one sentence of `text` in which he says he is away."""
    wanted = dq.norm(words)
    if not wanted or not AWAY.search(words.strip()):
        return False
    for sentence in re.findall(r"[^.!?;\n]+[.!?;]*", text):
        sentence = sentence.strip()
        if "?" in sentence or wanted not in dq.norm(sentence):
            continue
        said = AWAY.search(sentence)
        if said and not NOT_SAYING.search(sentence[:said.start()]) and AWAY_TAIL.fullmatch(sentence[said.end():]):
            return True
    return False


def why_not_away(words, projects=PROJECTS):
    """'' when he said it and has typed nothing since, else the reason."""
    every, statements = [], []
    since = time.time() - DAYS * 86400
    for path in glob.glob(os.path.join(projects, "*.jsonl")):
        try:
            if os.path.getmtime(path) < since:
                continue
            lines, lane = typed_lines(path)
        except OSError:
            return f"cannot read the transcript {os.path.basename(path)}, so he may have typed since"
        every += lines
        if not lane:
            statements += lines
    said = max((when for when, text in statements if says_away(words, text)), default=None)
    if said is None:
        return f"no line he typed in the last {DAYS} days says he is away in these words: \"{words}\""
    later = sorted(when for when, _ in every if when > said)
    if later:
        return f"he typed again at {clock(later[-1])}, after \"{words}\": he is back"
    return ""


def clock(when):
    try:
        t = datetime.datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return "an unknown time"
    return t.strftime("%a %-I:%M %p")


def hubs(sessions=SESSIONS, projects=PROJECTS, repos=REPOS, proc="/proc"):
    """The live hub windows, the one with his newest typed line first."""
    out = []
    for record in glob.glob(os.path.join(sessions, "*.json")):
        try:
            with open(record) as f:
                d = json.load(f)
            here = os.path.join(proc, str(int(d["pid"])))
            if d.get("cwd") != repos or d.get("kind") != "interactive":
                continue
            with open(os.path.join(here, "stat")) as f:
                if f.read().rsplit(")", 1)[1].split()[19] != str(d.get("procStart")):
                    continue  # the number now belongs to another program
            with open(os.path.join(here, "environ"), "rb") as f:
                if any(e.startswith(b"AFA_LANE=") for e in f.read().split(b"\0")):
                    continue
            tty = os.readlink(os.path.join(here, "fd", "0"))
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
        sid = str(d.get("sessionId") or "")
        try:
            lines, _ = typed_lines(os.path.join(projects, sid + ".jsonl"))
        except OSError:
            lines = []  # a window with no transcript yet: nothing typed in it
        out.append({"id": sid[:8], "tty": tty, "title": str(d.get("name") or ""),
                    "typed": max((when for when, _ in lines), default="")})
    return sorted(out, key=lambda h: h["typed"], reverse=True)


def report(found):
    head = f"HUB WINDOWS {len(found)}"
    if not found:
        return head
    his = found[0] if found[0]["typed"] else None
    head += (f" | HIS \"{his['title']}\" {his['id']} on {his['tty']}, last typed {clock(his['typed'])}" if his
             else " | HIS unknown: he has typed in none of them")
    rest = [f"  other: \"{h['title']}\" {h['id']} on {h['tty']}" for h in (found[1:] if his else found)]
    return "\n".join([head, *rest])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--away", metavar="WORDS")
    ap.add_argument("--projects", default=PROJECTS)
    ap.add_argument("--sessions", default=SESSIONS)
    ap.add_argument("--repos", default=REPOS)
    ap.add_argument("--proc", default="/proc")
    a = ap.parse_args(argv)
    if a.away is not None:
        why = why_not_away(a.away, a.projects)
        print(why or "AWAY: he said it and has typed nothing since")
        return 1 if why else 0
    found = hubs(a.sessions, a.projects, a.repos, a.proc)
    print(report(found))
    return 0 if len(found) == 1 else 1


if __name__ == "__main__":
    sys.exit(main())

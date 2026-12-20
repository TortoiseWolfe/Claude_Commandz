"""Synthetic transcripts and records for the approved-text tests. Nothing here is a real message, name or room."""
import json
import os
from pathlib import Path

SESSION = "11111111-2222-3333-4444-555555555555"
ROOM = "room1abc"
DEST = f"talk:{ROOM}"
# A text the chat voice check refuses on its own ("I'll" is a promise of future work) and passes in no other way.
APPROVED = "Hey Sam, I'll send the files over on Tuesday evening. Thanks."
STAMP = "2026-12-20T01:06:47.000Z"   # 19 Dec 2026, 8:06 PM Eastern
STATED = "20 Dec, 8:31 AM, via Duet"
HUB = "-synthetic-hub-repos"   # the hub folder name the tests give through APPROVED_TEXT_HUB_FOLDER


def paste_body(text=APPROVED, stated=STATED, quotes='""'):
    """A pasted message the way Claude Code records it: his own words around a pasted block. stated '' leaves the stamp out, quotes ''
    leaves the text unquoted."""
    inner = (quotes[0] + text + quotes[1]) if quotes else text
    tail = f" ({stated})" if stated else ""
    return f'Hub: please post this.\n<pasted_content id="p1">Jonathan said: {inner}{tail}</pasted_content>'


def line(kind="typed", text=APPROVED, uuid="u-1", stamp=STAMP):
    """One transcript line. kind: paste (text is the whole message body; build it with paste_body) | typed | tool_result | card | slash | meta | blocks | tool_blocks | assistant | sidechain | noorigin."""
    base = {"type": "user", "uuid": uuid, "timestamp": stamp, "sessionId": SESSION, "isSidechain": False,
            "message": {"role": "user", "content": text}}
    if kind in ("typed", "paste"):
        base["origin"] = {"kind": "human"}
    elif kind == "noorigin":
        pass
    elif kind == "meta":
        base["origin"] = {"kind": "human"}
        base["isMeta"] = True
    elif kind == "sidechain":
        base["origin"] = {"kind": "human"}
        base["isSidechain"] = True
    elif kind == "slash":
        base["origin"] = {"kind": "human"}
        base["message"]["content"] = "<command-name>/post</command-name>\n<command-args>%s</command-args>" % text
    elif kind == "blocks":
        base["origin"] = {"kind": "human"}
        base["message"]["content"] = [{"type": "text", "text": text}]
    elif kind == "tool_blocks":
        base["origin"] = {"kind": "human"}
        base["message"]["content"] = [{"type": "text", "text": text}, {"type": "tool_result", "tool_use_id": "t1", "content": "x"}]
    elif kind == "tool_result":
        base["message"]["content"] = [{"type": "tool_result", "tool_use_id": "t1", "content": text}]
        base["toolUseResult"] = {"stdout": text}
    elif kind == "tool_result_human":
        base["origin"] = {"kind": "human"}
        base["message"]["content"] = [{"type": "tool_result", "tool_use_id": "t1", "content": text}]
        base["toolUseResult"] = {"stdout": text}
    elif kind == "card":
        base["message"]["content"] = [{"type": "tool_result", "tool_use_id": "t2",
                                       "content": 'User has answered your questions: "Which?"="%s".' % text}]
        base["toolUseResult"] = {"answers": {"Which?": text}}
    elif kind == "card_human":
        base["origin"] = {"kind": "human"}
        base["message"]["content"] = 'User has answered your questions: "Which?"="%s".' % text
    elif kind == "assistant":
        base["type"] = "assistant"
        base["origin"] = {"kind": "human"}
    else:
        raise ValueError(kind)
    return json.dumps(base)


def write_transcript(root, lines, session=SESSION, project="-proj"):
    folder = Path(root) / "projects" / project
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (session + ".jsonl")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def env_for(root):
    """Folders for one test. The machine file says NX-01 and the hub folder is HUB; tests of a paste put the transcript in HUB."""
    machine = Path(root) / "machine"
    if not machine.exists():
        machine.write_text("NX-01\n")
    return {"APPROVED_TEXT_STATE_DIR": str(Path(root) / "state"), "APPROVED_TEXT_PROJECTS": str(Path(root) / "projects"),
            "APPROVED_TEXT_HUB_FOLDER": HUB, "APPROVED_TEXT_MACHINE_FILE": str(machine)}


def set_env(root):
    """os.environ patch dict for mock.patch.dict."""
    return env_for(root)


def records_file(root):
    return Path(root) / "state" / "approved-texts.jsonl"


def edit_record(root, **changes):
    """Change fields of the only record in the records file; a value of None deletes the field."""
    path = records_file(root)
    rec = json.loads(path.read_text().splitlines()[0])
    for key, value in changes.items():
        if value is None:
            rec.pop(key, None)
        else:
            rec[key] = value
    path.write_text(json.dumps(rec) + "\n")
    os.chmod(path, 0o600)
    return rec

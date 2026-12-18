#!/usr/bin/env python3
"""hub_context_check.py: how big the hub window's context is, what tool results dominate it, and whether it is past the recycle line.
Use when: checking if the hub session needs recycling (context tokens or turn count exceeded).
  hub_context_check.py [FILE.jsonl] [--folder DIR] [--max-tokens N] [--max-turns N] [--top N] [--json]
Prints counts and tool names only, never message text.
"""
import argparse, json, os, statistics, sys
from pathlib import Path

DEFAULT_MAX_TOKENS = 100000
DEFAULT_MAX_TURNS = 150
DEFAULT_TOP = 3
DEFAULT_FOLDER = Path.home() / ".claude" / "projects" / "-home-TurtleWolfe-repos"
ENV_FOLDER_OVERRIDE = "AFA_HUB_PROJECT_DIR"


def analyse(path, max_tokens, max_turns, top_n):
    tool_use_map, tool_results, turn_contexts, cache_read_per_turn, order = {}, [], [], [], 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line: continue
                try: d = json.loads(line)
                except ValueError: continue
                if not isinstance(d, dict): continue
                msg_type, msg = d.get("type"), d.get("message") or {}
                if msg_type == "assistant":
                    usage = msg.get("usage")
                    if isinstance(usage, dict):
                        ctx = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                        turn_contexts.append(ctx)
                        cache_read_per_turn.append(int(usage.get("cache_read_input_tokens") or 0))
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            tid, name = block.get("id"), block.get("name")
                            if tid and name: tool_use_map[tid] = name
                elif msg_type == "user":
                    for block in msg.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            tid = block.get("tool_use_id")
                            tool_name = tool_use_map.get(tid, "unknown")
                            chars, rc = 0, block.get("content")
                            if isinstance(rc, str): chars = len(rc)
                            elif isinstance(rc, list):
                                for item in rc:
                                    if isinstance(item, dict) and item.get("type") == "text":
                                        txt = item.get("text")
                                        if isinstance(txt, str): chars += len(txt)
                            tool_results.append((tool_name, chars, order))
                            order += 1
    except OSError:
        return None
    if not turn_contexts:
        return {"error": "no assistant usage found"}
    turns = len(turn_contexts)
    current_tokens = turn_contexts[-1]
    median_tokens = int(statistics.median(turn_contexts))
    total_context = sum(turn_contexts)
    total_cache_read = sum(cache_read_per_turn)
    reread_share = int((total_cache_read * 100) / total_context) if total_context else 0
    tool_results.sort(key=lambda x: (-x[1], x[2]))
    top = [{"tool": t[0], "chars": t[1]} for t in tool_results[:top_n]]
    reasons = []
    if current_tokens > max_tokens: reasons.append(f"context {current_tokens} tokens is over the {max_tokens} line")
    if turns > max_turns: reasons.append(f"{turns} turns is over the {max_turns} line")
    return {"file": Path(path).name, "turns": turns, "current_tokens": current_tokens, "median_tokens": median_tokens,
            "reread_share": reread_share, "top": top, "past_line": bool(reasons), "reasons": reasons}


def find_newest_transcript(folder):
    try:
        files = list(Path(folder).glob("*.jsonl"))
        return max(files, key=lambda p: p.stat().st_mtime) if files else None
    except OSError:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?"); ap.add_argument("--folder")
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    ap.add_argument("--top", type=int, default=DEFAULT_TOP); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.file:
        path = Path(a.file)
    else:
        folder = Path(a.folder) if a.folder else Path(os.environ.get(ENV_FOLDER_OVERRIDE, DEFAULT_FOLDER))
        path = find_newest_transcript(folder)
        if path is None:
            print("no transcript found", file=sys.stderr); return 2
    result = analyse(path, a.max_tokens, a.max_turns, a.top)
    if result is None or "error" in result:
        print("no assistant usage in transcript", file=sys.stderr); return 2
    if a.json:
        print(json.dumps(result)); return 1 if result["past_line"] else 0
    print(f"hub transcript: {result['file']}")
    print(f"turns {result['turns']}, context now {result['current_tokens']} tokens (median {result['median_tokens']}, re-read share {result['reread_share']}%)")
    if result["top"]: print("biggest tool results: " + ", ".join(f"{t['tool']} {t['chars']} chars" for t in result["top"]))
    else: print("biggest tool results: (none)")
    if result["past_line"]:
        for r in result["reasons"]: print(f"RECYCLE: {r}")
        return 1
    print("ok: under both lines"); return 0


if __name__ == "__main__": sys.exit(main())

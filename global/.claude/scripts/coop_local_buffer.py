#!/usr/bin/env python3
"""coop_local_buffer.py: the local-model buffer for co-op operations text. A model on this machine reads the text first, the scrubber cleans what it wrote, and only that clean result is printed for a cloud model to read.

  coop_local_buffer.py [FILE|-] [--ask "what to pull out"] [--model qwen3.5:9b] [--url http://127.0.0.1:11434] [--max-chars 6000] [--timeout 300]

Reads FILE (or stdin when FILE is - or missing): Talk lines, Deck card text, member-adjacent mail. Prints a short bullet list to stdout, nothing else.
Tier 2 of the co-op rules (Jonathan, 9 Dec 2026): co-op operations text goes to a cloud model only after local scrubbing. Member data, recordings and
transcripts (tier 1) stay with the local model and never go through this tool to a cloud reader; this tool does not widen that.

How it keeps the promise:
  - The model call goes through coop_call_actions.py's Ollama client, which refuses any host but 127.0.0.1 or localhost, ignores proxy settings and has no hosted fallback.
  - The model is asked for facts, decisions and requests in its own words, with people written as "a member" and no emails or phone numbers. It is never trusted:
    its answer is run through coop_scrubber.py (roster, patterns, Presidio when installed) before anything is printed.
  - If Ollama or the model is missing, the answer is not usable after two tries, or the scrubber fails, the tool prints one plain error line to stderr and
    exits non-zero with nothing on stdout. The raw text is never printed, not even in an error.
  - Long text is cut into pieces of whole lines (--max-chars each); each piece is read on its own and the bullets are joined.

Exit codes: 0 clean result printed, 2 blocked (not loopback, no server, no model, nothing to read), 3 the model's answer was unusable or the scrubber failed.
Use when: a cloud session (coop-mail, coop-mine) needs the gist of co-op Talk lines, Deck card text or member-adjacent mail and must not see the raw words.
Standard library only; needs a local Ollama and the scrubber's private config and roster to be useful.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import coop_call_actions as cca  # noqa: E402  (the loopback-only Ollama client)
import coop_scrubber as cs  # noqa: E402

DEFAULT_ASK = "the facts, decisions, requests and open questions"
MAX_INPUT = 400_000

SYSTEM = (
    "You read part of a small technology co-op's internal operations text (chat lines, card text or a mail). Write a short clean summary for a reader who must not learn who anyone is.\n"
    "Rules:\n"
    "- Write short bullet points in your own words. Never copy a sentence; never quote.\n"
    "- Do not write any person's name, email address, phone number, street address or account name. Say \"a member\", \"a board member\" or \"someone\" instead.\n"
    "- Keep product names, card titles, dates, numbers of things and what has to be done.\n"
    "- Say only what the text says. If it holds nothing useful, return an empty list.\n"
    "Reply with one JSON object and nothing else: {\"bullets\": [\"...\", \"...\"]}"
)


class Unusable(Exception):
    """The model's answer or the scrubber could not be used; the message names no text."""


def split_pieces(text: str, max_chars: int) -> list[str]:
    """Pieces of whole lines, each about max_chars or less (a single longer line is cut at max_chars)."""
    pieces, cur, size = [], [], 0
    for line in text.splitlines():
        while len(line) > max_chars:
            if cur:
                pieces.append("\n".join(cur))
                cur, size = [], 0
            pieces.append(line[:max_chars])
            line = line[max_chars:]
        if cur and size + len(line) + 1 > max_chars:
            pieces.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        pieces.append("\n".join(cur))
    return [p for p in pieces if p.strip()]


def ask_piece(base: str, model: str, piece: str, ask: str, timeout: float) -> list[str]:
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": "Pull out: %s.\n\nText:\n\n%s\n\nReturn the JSON object now." % (ask, piece)},
        ],
        "stream": False,
        "format": "json",
        "think": False,
        "keep_alive": "5m",
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 1200},
    }
    reply = cca.http_json(base + "/api/chat", body, timeout)
    data = json.loads(reply["message"]["content"])
    if isinstance(data, list):
        data = {"bullets": data}
    if not isinstance(data, dict) or not isinstance(data.get("bullets"), list):
        raise ValueError("shape")
    out = []
    for b in data["bullets"]:
        if not isinstance(b, str):
            raise ValueError("shape")
        b = " ".join(b.split())
        if b:
            out.append(b)
    return out


def read_piece(base, model, piece, ask, timeout) -> list[str]:
    for _ in range(2):
        try:
            return ask_piece(base, model, piece, ask, timeout)
        except Exception:
            continue
    raise Unusable("the local model's answer could not be used after two tries (%d characters read, none printed)" % len(piece))


def make_scrubber() -> "cs.Scrubber":
    cfg = cs.load_config()
    return cs.Scrubber(cs.Roster.load(), cfg["allow"], cfg["ner"], cfg["products"])


def buffer_text(text: str, base: str, model: str, ask: str, max_chars: int, timeout: float, scrubber=None) -> str:
    """The clean result for text, or raises cca.Blocked / Unusable. Nothing is printed here."""
    pieces = split_pieces(text, max_chars)
    if not pieces:
        raise cca.Blocked("nothing to read")
    cca.check_server(base, model)
    bullets: list[str] = []
    for p in pieces:
        bullets.extend(read_piece(base, model, p, ask, timeout))
    if not bullets:
        return "(nothing worth passing on)"
    try:
        scrubber = scrubber or make_scrubber()
        clean = scrubber.scrub_strings(["- " + b for b in bullets])
        if scrubber.ner_state == "unavailable":
            sys.stderr.write("coop_local_buffer: Presidio is not available, so only the roster and patterns ran\n")
    except Exception as exc:  # the scrubber could not run: print nothing
        raise Unusable("the scrubber failed (%s), so nothing is printed" % type(exc).__name__)
    return "\n".join(clean)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Local-model buffer: a clean summary of co-op operations text, never the raw words.")
    ap.add_argument("file", nargs="?", default="-", help="a text file, or - for stdin")
    ap.add_argument("--ask", default=DEFAULT_ASK, help="what to pull out (plain words)")
    ap.add_argument("--model", default=cca.DEFAULT_MODEL)
    ap.add_argument("--url", default=cca.DEFAULT_URL, help="local Ollama only (127.0.0.1 or localhost)")
    ap.add_argument("--max-chars", type=int, default=6000)
    ap.add_argument("--timeout", type=float, default=300)
    args = ap.parse_args(argv)
    if args.max_chars < 200:
        ap.error("--max-chars is too small")
    try:
        base = cca.check_url(args.url)
    except SystemExit:
        sys.stderr.write("coop_local_buffer: refusing --url: only http://127.0.0.1[:port] or http://localhost[:port] is allowed (co-op text stays on this machine)\n")
        return 2
    try:
        if args.file == "-":
            text = sys.stdin.read(MAX_INPUT + 1)
        else:
            with open(args.file, encoding="utf-8", errors="replace") as fh:
                text = fh.read(MAX_INPUT + 1)
    except OSError as e:
        sys.stderr.write("coop_local_buffer: cannot read the input (%s)\n" % type(e).__name__)
        return 2
    if len(text) > MAX_INPUT:
        sys.stderr.write("coop_local_buffer: the input is over %d characters; cut it first\n" % MAX_INPUT)
        return 2
    try:
        out = buffer_text(text, base, args.model, args.ask, args.max_chars, args.timeout)
    except cca.Blocked as e:
        sys.stderr.write("coop_local_buffer: blocked: %s\n" % e)
        return 2
    except Unusable as e:
        sys.stderr.write("coop_local_buffer: %s\n" % e)
        return 3
    sys.stdout.write(out + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

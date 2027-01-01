"""Kanso (the Nextcloud kanban app, written against 0.51) behind the requests and shapes the Deck tools already use, so
Use when: nowhere directly. deck_board.py and deck_write.py reach for it when their one switch, deck_board.app_of(), says Kanso.

Reads go through Kanso's board export (GET /boards/{id}/export, a zip holding board.json): it is the one call that carries every
card's description, people, labels and comments. The export also carries attachment files, and needs a board member who is not a
guest. Card ids are Kanso's own, not the Deck card numbers.
"""
import base64
import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

from deck_board import NoRedirect

API = "/index.php/apps/kanso/api"
ROLE_DONE = 5   # the role Kanso gives a column whose cards count as done


def _iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds") if stamp else None


def _due(card):
    due = _iso(card.get("duedate"))
    return due[:10] if due and card.get("allDay") else due   # an all-day date is a calendar day, not a moment to shift to Eastern


def _card(card, order, labels):
    return {"id": card["id"], "title": card["title"], "description": card.get("description") or "", "type": "plain", "order": order,
            "duedate": _due(card), "done": _iso(card.get("doneAt")), "archived": False, "lastModified": card.get("lastModified"),
            "owner": {"uid": card.get("owner")},
            "assignedUsers": [{"participant": {"uid": uid}} for uid in card.get("assignees") or []],
            "labels": [{"title": labels[i]} for i in card.get("labelIds") or [] if i in labels]}


def deck_shape(document):
    """board.json -> ({"title"}, stacks as Deck's /stacks lists them: open cards only, each column in its order)."""
    board = document["board"]
    labels = {label["id"]: label["title"] for label in board.get("labels") or []}
    stacks = []
    columns = sorted((s for s in board.get("stacks") or [] if not s.get("archived")), key=lambda s: str(s.get("sortKey") or ""))
    for number, column in enumerate(columns):
        cards = sorted((c for c in board.get("cards") or [] if c.get("stackId") == column["id"] and not c.get("archived")),
                       key=lambda c: str(c.get("sortKey") or ""))
        stacks.append({"id": column["id"], "title": column["title"], "order": number, "isDoneColumn": column.get("role") == ROLE_DONE,
                       "cards": [_card(c, i, labels) for i, c in enumerate(cards)]})
    return {"title": board.get("title")}, stacks


def parse_export(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return deck_shape(json.loads(archive.read("board.json")))


def read_board(base, user, password, board):
    """(HTTP status, {"title"}, stacks) for deck_board.py. GET only."""
    req = urllib.request.Request(base.rstrip("/") + API + f"/boards/{board}/export", headers={
        "OCS-APIRequest": "true", "Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()})
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=60) as answer:
            raw = answer.read()
    except urllib.error.HTTPError as e:
        return e.code, None, None
    meta, stacks = parse_export(raw)
    return 200, meta, stacks


def as_deck(send, method, path, body=None):
    """Answers one of deck_write.py's Deck requests with Kanso's. send(method, path, body=None, raw=False) makes a Kanso request
    under API and stops on an HTTP error the way deck_write.call does. A request with no Kanso equivalent stops before anything is sent."""
    if method == "GET" and (m := re.fullmatch(r"/boards/(\d+)/stacks", path)):
        return parse_export(send("GET", f"/boards/{m[1]}/export", raw=True))[1]
    if re.fullmatch(r"/cards/\d+/comments", path):
        if method == "GET":
            return {"ocs": {"data": [{"id": item.get("id"), "message": item.get("body")} for item in send("GET", path) or []]}}
        if method == "POST":
            made = send("POST", path, {"body": body["message"]})
            return {"ocs": {"data": {"id": (made or {}).get("id")}}}
    if method == "PATCH" and re.fullmatch(r"/cards/\d+", path):
        return send("PATCH", path, body)
    if method == "PUT" and (m := re.fullmatch(r"/cards/(\d+)/reorder", path)):   # the move: to the top of the column, as on Deck
        return send("POST", f"/cards/{m[1]}/move", {"targetStackId": body["stackId"]})
    if method == "PUT" and (m := re.fullmatch(r"/boards/(\d+)/stacks/\d+/cards/(\d+)/reorder", path)):
        card = int(m[2])
        columns = as_deck(send, "GET", f"/boards/{m[1]}/stacks")
        others = [c["id"] for s in columns if s["id"] == body["stackId"] for c in s["cards"] if c["id"] != card]
        place = {"targetStackId": body["stackId"]}
        if body["order"] > 0 and others:   # Kanso places a card after another one, not at a number
            place["afterCardId"] = others[min(body["order"], len(others)) - 1]
        return send("POST", f"/cards/{card}/move", place)
    if method == "PUT" and (m := re.fullmatch(r"/boards/\d+/stacks/\d+/cards/(\d+)/assignUser", path)):
        return send("PUT", f"/cards/{m[1]}/assignees/{urllib.parse.quote(body['userId'], safe='')}")
    if method == "POST" and (m := re.fullmatch(r"/boards/\d+/stacks/(\d+)/cards", path)):
        made = send("POST", "/cards", {"stackId": int(m[1]), "title": body["title"]})
        if body.get("description"):
            try:
                send("PATCH", f"/cards/{made['id']}", {"description": body["description"]})
            except BaseException as e:   # the card exists now, so this must not look like "nothing was written" and be retried
                raise RuntimeError(f"card {made['id']} was created but its description was not saved ({e})") from None
        return {"id": made["id"]}
    raise SystemExit(f"deck_write: Kanso has no equivalent for {method} {path}; nothing sent")

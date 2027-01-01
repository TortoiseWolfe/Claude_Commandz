#!/usr/bin/env python3
"""Print a GitHub issue's text written by people on the project only. Use when: a lane reads an issue that anyone could have written on.

    trusted_issue.py owner/name number

On the project means the repo's own collaborator permission for that login is admin or write (maintain reads as write), asked live.
Read and triage are not enough: on a public repo every GitHub user has read. A bot is not a person. A name in the text counts for nothing.
The issue is HELD when its author, its last editor or whoever last renamed it is not on the project. A comment is left out when its author
or its last editor is not. When anything cannot be read, nothing of the issue is printed.

Exit 0: the text. Exit 3: HELD and why. Exit 2: could not read. Standard library only, so it runs under python3 -I.
"""

import json
import re
import subprocess
import sys

RUN = subprocess.run            # tests put a fake GitHub here
ON_PROJECT = ("admin", "write")
MAX_PAGES = 30                  # 3,000 comments; more than that is not read at all
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*)\Z")
REPO = re.compile(r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_][A-Za-z0-9_.-]*)\Z")

WHO = "{ login __typename }"
QUERY = """query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      title body state lastEditedAt author %(who)s editor %(who)s
      timelineItems(itemTypes: [RENAMED_TITLE_EVENT], last: 1) { nodes { ... on RenamedTitleEvent { actor %(who)s } } }
      comments(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes { body lastEditedAt author %(who)s editor %(who)s } }
    }
  }
}""" % {"who": WHO}
LIST_QUERY = """query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title lastEditedAt author %(who)s editor %(who)s
        timelineItems(itemTypes: [RENAMED_TITLE_EVENT], last: 1) { nodes { ... on RenamedTitleEvent { actor %(who)s } } }
      }
    }
  }
}""" % {"who": WHO}


class Held(Exception):
    """The issue is not to be worked: somebody outside the project wrote or changed its own text."""


class Unreadable(Exception):
    """GitHub did not answer. Nothing is assumed about who wrote what."""


def _gh(args):
    try:
        result = RUN(["gh"] + args, capture_output=True, text=True, timeout=60, errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        raise Unreadable("gh did not answer: %s" % type(e).__name__) from None
    if result.returncode:
        raise Unreadable("gh failed: %s" % (" ".join((result.stderr or "").split())[:160] or "no message"))
    return result.stdout


def on_project(repo, actor, known):
    """actor is GitHub's {login, __typename}. known is this run's {(repo, login): bool}; a failed read raises and is not remembered."""
    if not isinstance(actor, dict) or actor.get("__typename") != "User":
        return False
    login = str(actor.get("login") or "")
    if not LOGIN.match(login):
        return False
    key = (repo.lower(), login.lower())
    if key not in known:
        known[key] = _gh(["api", "repos/%s/collaborators/%s/permission" % (repo, login), "--jq", ".permission"]).strip() in ON_PROJECT
    return known[key]


def _pages(repo, number):
    owner_name = REPO.match(repo)
    if not owner_name:
        raise Unreadable("not an owner/name: %s" % repo)
    cursor = None
    for _ in range(MAX_PAGES):
        args = ["api", "graphql", "-f", "query=" + QUERY, "-f", "owner=" + owner_name.group(1), "-f", "name=" + owner_name.group(2),
                "-F", "number=%d" % number]
        out = _gh(args + (["-f", "cursor=" + cursor] if cursor else []))
        try:
            issue = json.loads(out)["data"]["repository"]["issue"]
            page = issue["comments"]["pageInfo"]
            more, cursor = page["hasNextPage"], page["endCursor"]
        except (ValueError, KeyError, TypeError):
            raise Unreadable("GitHub's answer for issue %d was not an issue" % number) from None
        yield issue
        if not more:
            return
    raise Unreadable("issue %d has too many comments to read" % number)


def _held_why(repo, issue, known):
    """Why the issue's own text is not from the project, or "" when its author, last editor and last renamer all are."""
    if not on_project(repo, issue["author"], known):
        return "opened by someone who is not on the project"
    if issue["lastEditedAt"] and not on_project(repo, issue["editor"], known):
        return "its text was last edited by someone who is not on the project"
    renames = issue["timelineItems"]["nodes"]
    if renames and not on_project(repo, renames[-1]["actor"], known):
        return "its title was last changed by someone who is not on the project"
    return ""


def open_from_project(repo, known=None):
    """-> (passed {number: title}, held {number: why}) over every open issue, by the same rule as read(). Raises Unreadable."""
    known = {} if known is None else known
    owner_name = REPO.match(repo)
    if not owner_name:
        raise Unreadable("not an owner/name: %s" % repo)
    passed, held, cursor = {}, {}, None
    for _ in range(MAX_PAGES):
        args = ["api", "graphql", "-f", "query=" + LIST_QUERY, "-f", "owner=" + owner_name.group(1), "-f", "name=" + owner_name.group(2)]
        out = _gh(args + (["-f", "cursor=" + cursor] if cursor else []))
        try:
            issues = json.loads(out)["data"]["repository"]["issues"]
            for issue in issues["nodes"]:
                why = _held_why(repo, issue, known)
                if why:
                    held[int(issue["number"])] = why
                else:
                    passed[int(issue["number"])] = str(issue["title"])
            more, cursor = issues["pageInfo"]["hasNextPage"], issues["pageInfo"]["endCursor"]
        except (ValueError, KeyError, TypeError, IndexError):
            raise Unreadable("GitHub's answer for the open issues was not a list of issues") from None
        if not more:
            return passed, held
    raise Unreadable("too many open issues to read")


def read(repo, number, known=None):
    """-> {title, state, body, comments: [(login, body)], left_out} of text from people on the project. Raises Held or Unreadable."""
    known = {} if known is None else known
    out = None
    for issue in _pages(repo, number):
        try:
            if out is None:
                why = _held_why(repo, issue, known)
                if why:
                    raise Held(why)
                out = {"title": issue["title"], "state": issue["state"], "body": issue["body"] or "", "comments": [], "left_out": 0}
            for c in issue["comments"]["nodes"]:
                if on_project(repo, c["author"], known) and (not c["lastEditedAt"] or on_project(repo, c["editor"], known)):
                    out["comments"].append((c["author"]["login"], c["body"] or ""))
                else:
                    out["left_out"] += 1
        except (KeyError, TypeError, IndexError):
            raise Unreadable("GitHub's answer for issue %d was missing a field" % number) from None
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or not REPO.match(argv[0]) or not argv[1].lstrip("#").isdigit():
        print("usage: trusted_issue.py owner/name number", file=sys.stderr)
        return 2
    repo, number = argv[0], int(argv[1].lstrip("#"))
    try:
        got = read(repo, number)
    except Held as e:
        print("HELD %s issue %d: %s. Do not work it." % (repo, number, e))
        return 3
    except Unreadable as e:
        print("HELD %s issue %d: could not read it (%s). Do not work it." % (repo, number, e))
        return 2
    print("%s issue %d (%s)\nTitle: %s\n\n%s" % (repo, number, got["state"].lower(), got["title"], got["body"]))
    for login, body in got["comments"]:
        print("\n--- comment by %s\n%s" % (login, body))
    if got["left_out"]:
        print("\n(%d comment(s) left out: written or last edited by someone not on the project)" % got["left_out"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Read pull requests from GitHub with the person's own `gh` (read-only: one GraphQL query per repository).

One call answers the repository's open pull requests (newest first, up to OPEN_MAX) with their checks and merge
state, plus the linked pull requests by number (aliased into the same query, the newest LINKED_MAX; older ones take
turns in a second call without the open list, poll.take_turn), plus whether
this login may change the repository (its own project, not one a ticket only names). Nothing is ever written to
GitHub here, so the hourly write limit (orch.ghlimit) is not touched.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

from . import prstate

OPEN_MAX = 50
LINKED_MAX = 40  # linked pull requests looked up by number in one query
TIMEOUT = 30
OWN = ("ADMIN", "MAINTAIN", "WRITE")  # GitHub's viewerPermission of a repository this login works in
REPO_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
NO_GH = "GitHub isn't set up on this computer: install gh and run gh auth login once."
NOT_SIGNED_IN = "GitHub isn't signed in on this computer: run gh auth login once."

FIELDS = """number title url state isDraft mergeable mergeStateStatus baseRefName headRefName headRefOid updatedAt
createdAt mergedAt
author { login }
commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { pageInfo { hasNextPage } nodes {
  __typename
  ... on CheckRun { name status conclusion startedAt checkSuite { workflowRun { databaseId workflow { name } } } }
  ... on StatusContext { context state }
} } } } } }"""


class GhError(Exception):
    """GitHub could not be read; the text is one plain sentence for the person."""


def query(numbers: list[int], with_open: bool = True) -> str:
    linked = " ".join(f"p{n}: pullRequest(number: {n}) {{ {FIELDS} }}" for n in numbers[:LINKED_MAX])
    listed = (
        f"open: pullRequests(states: OPEN, first: {OPEN_MAX}, orderBy: {{field: UPDATED_AT, direction: DESC}}) "
        f"{{ nodes {{ {FIELDS} }} }} "
    )
    return (
        "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { viewerPermission "
        f"{listed if with_open else ''}{linked} }} }}"
    )


def _gh(args: list[str]) -> subprocess.CompletedProcess:
    gh = shutil.which("gh")
    if gh is None:
        raise GhError(NO_GH)
    try:
        return subprocess.run(
            [gh, *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise GhError("GitHub did not answer in time; orch tries again in a minute.") from None
    except OSError:
        raise GhError(NO_GH) from None


def _why(stderr: str) -> str:
    low = (stderr or "").lower()
    if "auth login" in low or "not logged" in low or "authentication" in low:
        return NOT_SIGNED_IN
    if "could not resolve to a repository" in low or "not found" in low:
        return "GitHub says this repository does not exist or this login cannot see it."
    if "rate limit" in low:
        return "GitHub's read limit is used up for now; orch tries again later."
    return "GitHub could not be read just now; orch tries again in a minute."


def _only_linked(errs) -> bool:
    """True when every GraphQL error says one linked number does not exist (NOT_FOUND on repository > pN itself).
    An error on the open list, inside a pull request that exists, or of another kind (a time-out, a limit) is not."""
    if not isinstance(errs, list) or not errs:
        return False
    for e in errs:
        if not isinstance(e, dict) or e.get("type") != "NOT_FOUND":
            return False
        path = e.get("path")
        if not (isinstance(path, list) and len(path) == 2 and path[0] == "repository"):
            return False
        if not (isinstance(path[1], str) and re.fullmatch(r"p[0-9]+", path[1])):
            return False
    return True


def fetch(repo: str, numbers: list[int] | None = None, run=_gh, with_open: bool = True) -> dict:
    """{"open": [row], "linked": {number: row}, "own": bool} for one repository. Raises GhError.

    "own" is true when this login may change the repository: its open pull requests belong on the page. Another
    project's repository (read only for this login) shows only the pull requests a ticket links (ORCH-2633). with_open=False: only the numbers, "open" is empty."""
    if not REPO_RE.fullmatch(repo or ""):
        raise GhError("That is not a GitHub repository name.")
    owner, name = repo.split("/", 1)
    # newest first: past LINKED_MAX the oldest links are left out, never the pull requests just opened (#2662)
    nums = sorted({int(n) for n in numbers or [] if isinstance(n, int) and 0 < n < 10**9}, reverse=True)
    # -f, never -F: -F would turn an owner or name such as 1234, true or null into a number or a JSON value
    got = run(
        [
            "api",
            "graphql",
            "-f",
            f"query={query(nums, with_open)}",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
        ]
    )
    try:
        data = json.loads(got.stdout)
    except ValueError:
        data = None
    repo_data = ((data or {}).get("data") or {}).get("repository") if isinstance(data, dict) else None
    errs = data.get("errors") if isinstance(data, dict) else None
    if got.returncode != 0 and not (isinstance(repo_data, dict) and _only_linked(errs)):
        # gh exits 1 on any GraphQL error, even with the rest of the answer printed. Only errors on a linked
        # number (deleted, a typo, an issue's number) leave the answer whole: that number is just gone (ORCH-3814)
        raise GhError(_why(got.stderr or (json.dumps(errs) if errs else "")))
    if data is None:
        raise GhError("GitHub answered something orch cannot read.")
    if not isinstance(repo_data, dict):
        raise GhError(_why(json.dumps(errs) if errs else ""))
    rows = [prstate.row(repo, pr) for pr in ((repo_data.get("open") or {}).get("nodes") or [])]
    linked = {}
    for n in nums[:LINKED_MAX]:
        r = prstate.row(repo, repo_data.get(f"p{n}"))
        if r is not None:
            linked[n] = r
    own = repo_data.get("viewerPermission") in OWN
    return {"open": [r for r in rows if r is not None], "linked": linked, "own": own}

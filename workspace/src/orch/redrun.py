"""One ticket per red run (ORCH-6343): the one place where a role of orch looks for an open ticket about a
red run before it opens its own (the release keeper and the Development expert; no AI call).

On 27 Dec one red e2e run gave three tickets: the release's run and the nightly on the same commit each made
one, next to the ticket a person had already made. Titles cannot tell: a helper gives its ticket a better
name. So a ticket is about a run when it names it (its number or address in the title, note, summary or
links), or when a run it names failed the same way: the same workflow on the same branch, and no failed job
or failed test that the named run did not have. A failed job whose log names no test (lint, a build) is the
same only on the same commit. What cannot be read is not the same: a second ticket costs less than a hidden
fault."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

from orch import tickets
from orch.errors import Refused

DONE = frozenset({"done", "dropped", "wontdo", "archived"})
RED = ("failure", "timed_out", "startup_failure")
TEST_BRANCH = "release-test/"  # the release keeper tests a develop commit on a branch of this name
MAX_LOOK = 20  # runs named on open tickets that are read from GitHub per look-up, the newest first

_RUN_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/actions/runs/(\d+)")
_URL = re.compile(r"https?://\S+")
_NUMBER = re.compile(r"\b\d{11,12}\b")  # a run written without its address ("Run 52049448701")

_PREFIX = re.compile(r"^[^\t]*\t[^\t]*\t\S+ ?")  # gh puts "<job>\t<step>\t<time> " in front of each line
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_FAILED = (
    re.compile(r"^(?:FAILED|ERROR) (\S+\.py\S*)"),  # pytest -rfE
    re.compile(r"^not ok \d+ - (.+?)\s*$"),  # node --test
    re.compile(r"^✖ (.+?)(?: \([\d.]+ms\))?\s*$"),
    re.compile(r"^test (\S+) \.\.\. FAILED"),  # cargo test
    re.compile(r"^([A-Z][A-Z0-9-][\w-]*)\s+FAIL\b"),  # the e2e scenarios
)

Gh = Callable[[list[str]], subprocess.CompletedProcess]


def failed_tests(log: str) -> dict[str, set[str]]:
    """{job: the names of its failed tests} from the failure lines of a run's log."""
    out: dict[str, set[str]] = {}
    for line in (log or "").splitlines():
        text = _COLOUR.sub("", _PREFIX.sub("", line)).strip()
        names = {m[1] for p in _FAILED if (m := p.match(text))}
        if names:
            out.setdefault(line.split("\t", 1)[0], set()).update(names)
    return out


def run_ids(ticket: dict, repo: str) -> set[str]:
    """The runs of `repo` a ticket names."""
    links = [str(r.get("url") or "") for r in ticket.get("refs") or [] if isinstance(r, dict)]
    words = " ".join([*(str(ticket.get(k) or "") for k in ("title", "note", "summary")), *links])
    named = {m[2] for m in _RUN_URL.finditer(words) if m[1].lower() == repo.lower()}
    return named | set(_NUMBER.findall(_URL.sub(" ", words)))


def _out(gh: Gh, args: list[str]) -> str | None:
    try:
        r = gh(args)
    except (Refused, subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout or "" if r.returncode == 0 else None


def _view(gh: Gh, repo: str, rid: str) -> dict | None:
    """{"where": workflow and branch, "sha", "jobs": the failed ones} of a run; None = not known, or a run of
    a pull request (it says nothing about the branch itself). The roll-up job does not count: it says nothing
    about what failed."""
    from orch.releasekeeper import ROLLUP_JOBS  # it imports this module

    fields = "workflowName,headBranch,headSha,event,jobs"
    try:
        v = json.loads(_out(gh, ["run", "view", rid, "--repo", repo, "--json", fields]) or "null")
    except ValueError:
        return None
    if not isinstance(v, dict) or v.get("event") == "pull_request":
        return None
    branch = str(v.get("headBranch") or "")
    failed = {
        j.get("name") for j in v.get("jobs") or [] if isinstance(j, dict) and j.get("conclusion") in RED
    }
    return {
        "where": (v.get("workflowName"), "develop" if branch.startswith(TEST_BRANCH) else branch),
        "sha": v.get("headSha"),
        "jobs": failed - ROLLUP_JOBS,
    }


def _tests(gh: Gh, repo: str, rid: str) -> dict[str, set[str]] | None:
    log = _out(gh, ["run", "view", rid, "--repo", repo, "--log-failed"])
    return None if log is None else failed_tests(log)


def role_tickets(root: Path) -> set[str]:
    """The standing tickets of the roles that watch GitHub: they name runs in passing and are never about
    one, so neither role may take another's for the ticket of a red run."""
    from orch import devexpert, releasekeeper, unblock  # they import this module

    keeper = releasekeeper.Cfg(root).role
    return {ref for ref in (devexpert.role(root), unblock.role(root), keeper) if ref}


def open_ticket(rows: Iterable[dict], run_id, repo: str, gh: Gh, skip: Iterable[str] = ()) -> dict | None:
    """The open ticket (of `rows`) about the failure of this run, whoever made it, else None. `skip`: tickets
    (key or id) that name runs but are not about their failure: the role ticket, a late nightly's ticket.
    Closed tickets do not count: a fault that comes back gets a new ticket."""
    rid = str(run_id or "")
    if not rid:
        return None
    named: dict[str, dict] = {}
    not_these = {str(s).casefold() for s in skip}  # a setting may name a key in any case
    for t in rows:
        if (t.get("status") or "") in DONE or not_these & {str(t.get(k)).casefold() for k in ("id", "key")}:
            continue
        ids = run_ids(t, repo)
        if rid in ids:
            return t
        for i in ids:
            named.setdefault(i, t)
    if not named:
        return None
    mine = _view(gh, repo, rid)
    if not mine or not mine["jobs"]:
        return None
    my_tests = None
    for i in sorted(named, key=int, reverse=True)[:MAX_LOOK]:
        other = _view(gh, repo, i)
        if not other or other["where"] != mine["where"] or not mine["jobs"] <= other["jobs"]:
            continue
        if my_tests is None and (my_tests := _tests(gh, repo, rid)) is None:
            return None
        tests = _tests(gh, repo, i)
        if tests is None or not set().union(*my_tests.values()) <= set().union(*tests.values()):
            continue
        if mine["jobs"] <= my_tests.keys() or (mine["sha"] and mine["sha"] == other["sha"]):
            return named[i]
    return None


def add_run(root: Path, ticket: dict, run_id, url: str, by: str) -> None:
    """Links the run on the ticket that is about it (nothing when the link is there)."""
    tickets.ref_add(root, ticket["id"], url, by, title=f"Red run {run_id}")

"""Starting a release's runs over a connection that may drop (ORCH-6485).

A start that got no answer from GitHub (never a refusal) is made again in the same pass, after looking
whether GitHub made the run anyway, so none starts twice. Still no answer: the release stays half started
(`to_start` names what is missing, its test branch stays) and the next pass starts only that.

Which run a start made is proven by a one-time id (ORCH-6497): a workflow that declares the input ID_INPUT
and shows it in its run name gets a new random id with each release, and only a run whose name carries it is
taken. A workflow without that input proves nothing after a lost answer: it is started again.
"""

from __future__ import annotations

import re
import secrets
import subprocess
from datetime import timedelta

from orch.errors import Refused

NO_ANSWER = re.compile(
    r"dial tcp|timed out|i/o timeout|tls handshake|connection re(?:set|fused)|broken pipe|no such host"
    r"|network is unreachable|no route to host|error connecting to|context deadline exceeded|unexpected eof"
    r"|\bEOF\s*$|(?:HTTP|status code:) 50[234]\b",
    re.I | re.M,
)
REFUSAL = re.compile(r"(?:HTTP|status code:) 4\d\d\b", re.I)
PAUSES = (15, 30, 30)  # seconds before each next try: GitHub needs a moment to list a run it did make
SKEW = timedelta(minutes=2)  # this computer's clock against GitHub's
HAND_RUNS_MAX = 100  # manual runs read on one test branch; a release makes one or two
ID_INPUT = "keeper_id"  # the workflow input that carries the one-time id into the run's name
DECLARES_ID = re.compile(rf"^[ \t]+{ID_INPUT}:[ \t]*(?:#.*)?$", re.M)


def marker(key: str) -> str:
    """What a run name holds when its start was given `key` (the workflow's run-name writes it)."""
    return f"[keeper {key}]"


class NoAnswer(Refused):
    """GitHub gave no answer: the write may or may not have happened."""


def failure(what: str, r: subprocess.CompletedProcess) -> Refused:
    """The error of a gh call that failed: NoAnswer for a lost connection, else a refusal."""
    err = (r.stderr or r.stdout or "").strip()
    lost = NO_ANSWER.search(err) and not REFUSAL.search(err)
    return (NoAnswer if lost else Refused)(f"{what}: {err[:200]}")


def missing_tests(w, rel: dict) -> list[str]:
    """The test workflows of this release that are not started yet."""
    return [wf for wf, _ in w.cfg.workflows if wf in rel.get("to_start", ())]


def takes_id(w, sha: str, wf: str) -> bool:
    """The workflow at `sha` declares ID_INPUT: GitHub refuses a start with an input it does not have."""
    if w.sim is not None:
        return bool(w.sim.get("takes_id"))
    r = w._git("show", f"{sha}:.github/workflows/{wf}")
    return r.returncode == 0 and DECLARES_ID.search(r.stdout or "") is not None


def by_hand(w, wf: str, branch: str) -> list[dict]:
    """Every manual run of `wf` on the test branch. Refused when the list is full: the keeper's own run could
    be cut off, and a later copy of its one-time id be taken for it."""
    if w.sim is not None:
        return w.runs(wf, "workflow_dispatch", branch)
    rows = w._runs(wf, "workflow_dispatch", branch, HAND_RUNS_MAX)
    if len(rows) >= HAND_RUNS_MAX:
        raise Refused(f"too many manual runs of {wf} on {branch} to tell which one is the keeper's")
    return rows


def own_ids(w, wf: str, rel: dict) -> list[int] | None:
    """The run ids that may decide `wf` for this release. A run GitHub did not name is found by its one-time
    id once, then pinned: one that copies the id later, or replaces a deleted run, decides nothing. Empty:
    not listed yet. None: nothing proves the run (a workflow without ID_INPUT), the newest is judged."""
    if rel.get("runs"):
        return rel["runs"]
    named = rel.setdefault("named", {})
    if not named.get(wf):
        if not (rel.get("keys") or {}).get(wf):
            return None
        from orch import releasekeeper as rk

        named[wf] = (made(w, rk, wf, rel) or {}).get("databaseId")
    return [named[wf]] if named[wf] else []


def made(w, rk, wf: str, rel: dict) -> dict | None:
    """The run of `wf` this release's start made: on the test branch and commit, since the start, and with
    that start's one-time id in its name. The first such one: a later one can only be a copy. None without an
    id: branch and commit alone do not say who started a run."""
    key = (rel.get("keys") or {}).get(wf)
    if not key:
        return None
    try:
        rows = by_hand(w, wf, rel["test_branch"])
    except (Refused, subprocess.TimeoutExpired) as e:
        raise NoAnswer(f"could not look for the run of {wf}: {e}") from None  # unknown: never start blind
    since = rk.ts(rel.get("dispatched_at"))
    mine = [
        r
        for r in rows
        if r.get("headSha") == rel["sha"]
        and marker(key) in str(r.get("displayTitle") or "")
        and (not since or ((at := rk.ts(r.get("createdAt"))) is not None and at >= since - SKEW))
    ]
    return min(mine, key=lambda r: str(r.get("createdAt")), default=None)


def start(w, st: dict, rel: dict) -> list[str]:
    """Starts what `rel["to_start"]` names: the release's test workflows, then the build of the server
    programs. A refused test workflow drops the release and its test branch, and raises."""
    from orch import releasekeeper as rk

    extra = dict(w.cfg.workflows)
    named = rel.setdefault("named", {})  # workflow: the run id GitHub named at its start, else None
    tried = rel.setdefault("tried", [])
    keys = rel.setdefault("keys", {})  # workflow: the one-time id of its start, kept while the release lives
    out, waits = [], None
    for wf in list(rel["to_start"]):
        for pause in (0, *PAUSES):
            rk.sleep(pause)
            try:
                if wf in tried and (run := made(w, rk, wf, rel)):
                    # made although no answer came: judged by its id, but never counted as the keeper's own
                    named[wf] = run.get("databaseId")
                    break
                if wf not in tried:
                    if takes_id(w, rel["sha"], wf):
                        keys[wf] = secrets.token_hex(16)  # before the start: a lost answer still knows it
                    tried.append(wf)
                given = ["-f", f"{ID_INPUT}={keys[wf]}"] if wf in keys else []
                if wf == rk.PROGRAMS:
                    if failed := w.start_programs(rel["sha"], rel["test_branch"], given):
                        out.append(f"release {rel['n']}: {failed}")
                else:
                    named[wf] = w.dispatch(wf, [*extra[wf], *given], rel["test_branch"])
                break
            except (NoAnswer, subprocess.TimeoutExpired) as e:
                waits = e
            except (Refused, OSError):
                st["release"] = None
                w.drop_test_branch(rel["test_branch"])  # not tracked by any release: never left behind
                raise
        else:
            left = ", ".join(rk._wf_name(x) for x in rel["to_start"])
            return out + [
                f"release {rel['n']}: no answer from GitHub ({str(waits)[:160]}); kept half started, "
                f"the next pass starts what is missing: {left}"
            ]
        rel["to_start"].remove(wf)
        ids = [named.get(x) for x, _ in w.cfg.workflows]
        if ids and all(ids):  # every run is known by id: only these are judged (else each by what proves it)
            rel["runs"] = ids  # set before the program build, which may stay unanswered for passes
    for k in ("to_start", "tried"):  # named stays: a run named by id is judged by it even when another is not
        rel.pop(k, None)
    names = " and ".join(rk._wf_name(wf) for wf, _ in w.cfg.workflows)
    count = len(rel.get("unreleased") or [])
    return out + [f"release {rel['n']}: {count} pull requests waiting; started {names} on {rel['sha'][:8]}"]

"""Starting a release's runs over a connection that may drop (ORCH-6485).

A start that got no answer from GitHub (never a refusal) is made again in the same pass, after looking
whether GitHub made the run anyway, so none starts twice. Still no answer: the release stays half started
(`to_start` names what is missing, its test branch stays) and the next pass starts only that.
"""

from __future__ import annotations

import re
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


def _made(w, rk, wf: str, rel: dict) -> bool:
    """GitHub lists a run of `wf` on the test branch that this release's start made."""
    try:
        rows = w.runs(wf, "workflow_dispatch", rel["test_branch"])
    except (Refused, subprocess.TimeoutExpired) as e:
        raise NoAnswer(f"could not look for the run of {wf}: {e}") from None  # unknown: never start blind
    since = rk.ts(rel.get("dispatched_at"))
    return any(
        r.get("headSha") == rel["sha"]
        and (not since or ((at := rk.ts(r.get("createdAt"))) is not None and at >= since - SKEW))
        for r in rows
    )


def start(w, st: dict, rel: dict) -> list[str]:
    """Starts what `rel["to_start"]` names: the release's test workflows, then the build of the server
    programs. A refused test workflow drops the release and its test branch, and raises."""
    from orch import releasekeeper as rk

    extra = dict(w.cfg.workflows)
    named = rel.setdefault("named", {})  # workflow: the run id GitHub named at its start, else None
    tried = rel.setdefault("tried", [])
    out, waits = [], None
    for wf in list(rel["to_start"]):
        for pause in (0, *PAUSES):
            rk.sleep(pause)
            try:
                if wf in tried and _made(w, rk, wf, rel):
                    break  # made although no answer came: judged as the newest run, never as the keeper's own
                if wf not in tried:
                    tried.append(wf)
                if wf == rk.PROGRAMS:
                    if failed := w.start_programs(rel["sha"], rel["test_branch"]):
                        out.append(f"release {rel['n']}: {failed}")
                else:
                    named[wf] = w.dispatch(wf, extra[wf], rel["test_branch"])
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
    ids = [named.get(wf) for wf, _ in w.cfg.workflows]
    if ids and all(ids):  # gh named every run: only these are judged (else, as before: the newest)
        rel["runs"] = ids
    for k in ("to_start", "tried", "named"):
        rel.pop(k, None)
    names = " and ".join(rk._wf_name(wf) for wf, _ in w.cfg.workflows)
    count = len(rel.get("unreleased") or [])
    return out + [f"release {rel['n']}: {count} pull requests waiting; started {names} on {rel['sha'][:8]}"]

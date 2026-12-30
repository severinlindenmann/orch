"""Is this command run inside the helper run of a ticket? For what a helper may ask only for its own ticket:
the person's Mac (Personal), a computer in a customer's network."""

from __future__ import annotations

from pathlib import Path

from orch.errors import Refused


def inside(rec: dict, parents: set[int] | None) -> bool:
    """One of the claim's own processes (the wrapper, the agent, or the session that claimed the ticket by
    hand) is a parent of this command, with the start time the claim noted (a pid alone could be a reused
    one)."""
    from orch import procs, runs

    for pid_key, started_key in (
        ("pid", "pid_started"),
        ("agent_pid", "agent_pid_started"),
        ("claimant_pid", "claimant_started"),
    ):
        pid, started = rec.get(pid_key), rec.get(started_key)
        if isinstance(pid, int) and started and pid in (parents or ()):
            now = procs.pid_started(pid)
            if now and runs.same_start(now, started):
                return True
    return False


def own_run(
    root: Path, tid: str, run: str, helper: bool, refusal: str, refused: type[Refused] = Refused
) -> str:
    """The run id orch recorded for `tid`, when this command runs inside that run: any shell can set or clear
    ORCH_TICKET, ORCH_RUN and the variables that mark a helper, so the process parents decide. A person at a
    terminal is inside no run: any ticket, no run id. Where the parents cannot be read (Windows), a helper's
    named run must still be the ticket's live one."""
    from orch import record_hook, runs

    parents = record_hook._ancestors()
    if not helper:
        for f in (runs.run_dir(root) / "tickets").glob("t_*.json"):
            rec = runs.read(root, f.stem)
            if rec and inside(rec, parents):
                break
        else:
            return ""
    rec = runs.read(root, tid)
    if (
        not rec
        or runs.snapshot(root, rec=rec).state not in ("alive", "maybe-stale")
        or (run and rec.get("run") != run)
    ):
        raise refused(refusal)
    if (parents is None and run) or inside(rec, parents):
        return rec["run"]
    raise refused(refusal)

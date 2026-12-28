"""How a start was asked for, noted outside every helper's reach (ORCH-6575).

A start that waits in line stands in the ticket's pending file, a run's choices in its run record, and a
helper in the sandbox writes both. orch, outside, would then start the ticket on the saved key, the account or
the extra permissions the helper wrote there, for whoever it says asked. So the same is noted in the orch
home, in `helper-starts.json`:
{<workspace>: {<ticket>: {"line": [the queued starts], "run": {"run", "at", FIELDS},
"pressed": {"run", "at", "by"}, "procs": {"run", "at", PIDS}}}}.

The same goes for a person's Start while Prepare works (it turns that run into work) and for a run's process
numbers (a stop ends them). A waiting message is not covered: one a helper writes as a person can start its
own ticket again, with no key, account or permission.

While the sandbox is on for the workspace or any of its tickets (one helper may reach the files of another
ticket), only the note counts. With it off everywhere the files count as before; a waiting start is noted all
the same, so it is still known when a person turns the sandbox on."""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from orch.errors import Refused

FILE = "helper-starts.json"
FIELDS = ("by", "agent", "mode", "start_opts", "retry_of", "prepare", "credit", "subscription")
PIDS = ("pid", "pid_started", "agent_pid", "agent_pid_started")
KEEP_SECONDS = 14 * 86400  # a run's note is needed while it works; nothing else takes it away


def counts(root: Path) -> bool:
    """Only the note counts: a helper of this workspace may work in the sandbox."""
    from orch import sandbox

    try:
        return sandbox.any_on(root)
    except Refused:  # settings nobody can read: as if it were on
        return True


def _file() -> Path:
    from orch import addons

    return addons.home() / FILE


def _entry(root: Path, tid: str) -> dict:
    """The ticket's note; {} when there is none. Refused when the file is there and cannot be read."""
    from orch import config

    p = _file()
    try:
        got = json.loads(p.read_text(encoding="utf-8")).get(config._perm_key(root), {}).get(tid, {})
        return got if isinstance(got, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError):
        raise Refused(
            f"{p} cannot be read, so orch does not know how the ticket was started. Delete it to go on; what "
            "waits in line is then to be started again."
        ) from None


def _change(root: Path, tid: str, make=None, **parts) -> None:
    """make(old entry) gives more parts, read and written under the one lock."""
    from orch import config

    p = _file()
    with config._writing(p.with_name(".helper-starts.lock"), p):
        doc, top = config._read_for_write(p), config._perm_key(root)
        mine = dict(doc[top]) if isinstance(doc.get(top), dict) else {}
        old = mine.get(tid) if isinstance(mine.get(tid), dict) else {}
        parts = {**parts, **(make(old) if make else {})}
        mine[tid] = {k: v for k, v in {**old, **parts}.items() if v}
        since = time.time() - KEEP_SECONDS
        for t, e in list(mine.items()):
            if isinstance(e, dict):
                e = {k: v for k, v in e.items() if not (isinstance(v, dict) and v.get("at", since) < since)}
            if e:
                mine[t] = e
            else:
                del mine[t]
        if mine:
            doc[top] = mine
        else:
            doc.pop(top, None)
        config._write_private(p, doc)


def _keep(root: Path, tid: str, **parts) -> None:
    """Where only the note counts a start that cannot be noted is refused; else the note is an extra."""
    if counts(root):
        _change(root, tid, **parts)
        return
    with contextlib.suppress(Refused, OSError):
        _change(root, tid, **parts)


def queued(root: Path, tid: str, items: list[dict]) -> None:
    """The ticket's queued starts are these now (none: it left the line)."""
    with contextlib.suppress(Refused):
        if _entry(root, tid).get("line", []) == items:
            return
    if items:
        _keep(root, tid, line=items)
        return
    with contextlib.suppress(Refused, OSError):  # a helper that finishes its ticket cannot write the note
        _change(root, tid, line=[])


def over(root: Path, tid: str, prepare: bool = False) -> None:
    """A start began. prepare: it was a prepare-only run, so a start for the work still waits."""
    left: list[dict] = []
    if prepare:
        with contextlib.suppress(Refused):
            left = [i for i in _entry(root, tid).get("line") or [] if not i.get("prepare")]
    with contextlib.suppress(Refused, OSError):
        queued(root, tid, left)


def line(root: Path, tid: str, items: list[dict]) -> list[dict]:
    """Of the queued starts in the pending file those orch noted, as it noted them."""
    if not items or not counts(root):
        return items
    ids = {i.get("id") for i in items}
    noted = _entry(root, tid).get("line")
    return [i for i in noted or [] if isinstance(i, dict) and i.get("id") in ids]


def began(root: Path, tid: str, rec: dict, credit: dict | None, subscription: dict | None) -> None:
    """A run has the ticket: rec is the record orch just made, before the helper can write it."""
    if counts(root):
        got = {**rec, "credit": credit, "subscription": subscription}
        _change(root, tid, run={"run": rec["run"], "at": time.time(), **{k: got.get(k) for k in FIELDS}})


def trusted(root: Path, tid: str, rec: dict | None) -> dict:
    """The run record with the choices orch noted for that run; a key, an account or permissions that stand
    only in the record are left out."""
    rec = rec or {}
    if not rec or not counts(root):
        return rec
    noted = _entry(root, tid).get("run")
    if isinstance(noted, dict) and noted.get("run") == rec.get("run"):
        return {**rec, **{k: noted.get(k) for k in FIELDS}}
    return {k: v for k, v in rec.items() if k not in ("credit", "subscription", "start_opts")}


def pressed(root: Path, tid: str, run: str, by: str) -> None:
    """A person pressed Start while this run works. From inside a helper it cannot be noted."""
    with contextlib.suppress(Refused, OSError):
        _change(root, tid, pressed={"run": run, "by": by, "at": time.time()})


def pressed_by(root: Path, tid: str, run: str) -> str | None:
    """Who pressed Start while this run worked, as orch noted it; one of an earlier run does not count."""
    try:
        noted = _entry(root, tid).get("pressed") or {}
    except Refused:
        return None
    return noted.get("by") if noted.get("run") == run else None


def ran(root: Path, tid: str, run: str, fields: dict) -> None:
    """orch set these process numbers of the run."""
    got = {k: fields[k] for k in PIDS if k in fields}
    if not got:
        return

    def add(old: dict) -> dict:
        before = old.get("procs") or {}
        before = before if before.get("run") == run else {}
        return {"procs": {**before, **got, "run": run, "at": time.time()}}

    with contextlib.suppress(Refused, OSError):
        _change(root, tid, add)


def processes(root: Path, tid: str, run: str | None) -> dict:
    """The process numbers orch noted for this run; {} when none."""
    try:
        noted = _entry(root, tid).get("procs") or {}
    except Refused:
        return {}
    return {k: noted[k] for k in PIDS if k in noted} if noted.get("run") == run else {}

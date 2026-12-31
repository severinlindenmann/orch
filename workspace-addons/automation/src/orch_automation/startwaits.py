"""ORCH-4298: start a ticket that waits on another ticket (or on a pull request) once that wait is over.

The wake itself is core's (`orch run tend --wakes`: compare-and-clear under the ticket lock, so a ticket starts
once, the other ticket's summary and results in the first message, the question on Dropped). Before, only a full
`orch run tend` repeat set up by hand ran it, so in most workspaces a start-after wait never fired.

This is only the cheap look of each scheduler pass, on the tickets it reads anyway: is any such wait over? Then
one core call; else none (no new process every minute for a wait that is still open). It may say yes where core
then does nothing (core decides); it never says no where core would wake, except for a wait on another
workspace's ticket, which the relay event wakes on arrival (core's watch.wake_now).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

UNKNOWN_AFTER = 24 * 3600  # core's startwhen.UNKNOWN_AFTER: an unknown ticket is asked about after a day
PR_FINAL = ("merged", "closed")  # core's tickets.PR_FINAL
LINE_FILE_MAX = 4 * 1024 * 1024  # a bigger input file is not read here; core's full pass still does
STOPPED_AFTER = 30  # core's stuck.GONE_SECONDS: a helper gone for less is a start on its way
STOPPED_WITHIN = 24 * 3600  # core's tend.CONTINUE_WITHIN: older work is a person's to pick up again


def line_waits(root: Path, tickets: list[dict]) -> bool:
    """ORCH-4787: a ticket stands in line for a free helper place (core's runs_live.waiting_line, the same
    cheap look: its input file has a place that was not used). One that waits on a time, another ticket or a
    pull request has its own wake and does not count. Core decides; this only saves a process per pass."""
    later = {
        t.get("id")
        for t in tickets
        if t.get("status") == "waiting"
        and isinstance(t.get("waiting_on"), dict)
        and t["waiting_on"].get("kind") in ("time", "ticket", "pr")
    }
    for f in sorted((Path(root) / ".orch" / "run" / "pending").glob("t_*.jsonl")):
        if f.stem in later:
            continue
        if any(i.get("via") == "slots" and not i.get("delivered_at") for i in _items(f, '"slots"')):
            return True
    return False


def _items(f: Path, having: str = "") -> Iterator[dict]:
    """The entries of one of core's input files (only lines with `having`); a file or line that cannot be read
    gives none."""
    try:
        if f.stat().st_size > LINE_FILE_MAX:
            return
        rows = f.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return
    for row in rows:
        if having not in row:
            continue
        try:
            item = json.loads(row)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def inputs(root: Path, tid: str) -> list[dict]:
    """What was queued for this ticket's helper; an entry a helper got has delivered_at."""
    return list(_items(Path(root) / ".orch" / "run" / "pending" / f"{tid}.jsonl"))


def unread(root: Path) -> bool:
    """Some input of a ticket was not read yet (a place in the line is none)."""
    folder = Path(root) / ".orch" / "run" / "pending"
    return any(
        i.get("via") != "slots" and not i.get("delivered_at")
        for f in folder.glob("t_*.jsonl")
        for i in _items(f)
    )


def listed(root: Path, tid: str, mid: str) -> bool:
    """This message is an input of the ticket already (core's id for it, orch.toread.pid_of)."""
    return any(i.get("id") == "p_" + mid[2:] for i in inputs(root, tid))


def _hit(status: object, on: object) -> bool:
    """core's startwhen.hit, plus Dropped for a wait with an event (core then asks Start anyway / Drop it too)."""
    if on == "done":
        return status in ("done", "dropped")
    return status in ("review", "done", "dropped")


def _age(at: object, now: datetime) -> float | None:
    try:
        then = datetime.strptime(str(at), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return (now - then).total_seconds()


def due(tickets: list[dict], now: datetime, states: Callable[[], list[dict]] | None = None) -> list[str]:
    """The ids of waiting tickets whose ticket or pull request wait looks over now. `states`: how every ticket
    stands (id, key, status), asked only when one is waited on that is not in `tickets` (a finished one)."""
    by_ref: dict[str, dict] = {}

    def know(rows: list[dict]) -> None:
        for t in rows:
            for k in (t.get("id"), t.get("key")):
                if isinstance(k, str) and k:
                    by_ref.setdefault(k.upper(), t)

    know(tickets)
    if states and any(ref not in by_ref for t in tickets for ref in _waited_on(t)):
        know(states())
    out = []
    for t in tickets:
        if any(_over(t, x, by_ref, now) for x in _waits(t)):
            out.append(t["id"])
    return out


def _waits(t: dict) -> list[dict]:
    """What a waiting ticket waits on (ORCH-4656: several); a question is a person's."""
    w = t.get("waiting_on")
    if t.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") == "question":
        return []
    ws = t.get("waits") if isinstance(t.get("waits"), list) and t.get("waits") else [w]
    return [x for x in ws if isinstance(x, dict)]


def _waited_on(t: dict) -> list[str]:
    return [
        str(x.get("ref") or "").upper()
        for x in _waits(t)
        if x.get("kind") == "ticket" and not x.get("workspace")
    ]


def stopped(root: Path, tickets: list[dict], now: datetime) -> list[str]:
    """ORCH-5709: the started tickets whose helper looks gone with tasks open ("<id>@<last change>", so a
    ticket that stopped again later is asked about again): in To do, or still marked Working with a helper
    on record that no longer runs (it was killed), a task open, no question and no wait, last written
    between STOPPED_AFTER and STOPPED_WITHIN ago. Core decides (`orch run tend --wakes` continues such a
    ticket once by itself; a person's stop, a person's ticket, the line and the rest are its rules).
    ORCH-6868: also one with no task open whose run a restart of the computer cut (a repeat, a ticket whose tasks
    were not written yet)."""
    out = []
    for t in tickets:
        if t.get("started") is not True or t.get("status") not in ("ready", "active") or t.get("waiting_on"):
            continue
        tasks = [c for c in t.get("checklist") or [] if isinstance(c, dict)]
        left = any(not c.get("done") and not c.get("wont_do") for c in tasks)
        # with no task open, or Working with no helper on record (the computer shut down in order)
        cut = (not left or t["status"] == "active") and _restart_cut(root, t["id"])
        if not left and not cut:
            continue
        if any(isinstance(q, dict) and q.get("answer") is None for q in t.get("questions") or []):
            continue
        age = _age(t.get("updated_at"), now)
        if age is None or not STOPPED_AFTER <= age <= STOPPED_WITHIN:
            continue
        if t["status"] == "active" and not cut and not _helper_dead(root, t["id"]):
            continue
        out.append(f"{t['id']}@{t.get('updated_at')}")
    return out


def _helper_dead(root: Path, tid: str) -> bool:
    """A helper is on record for the ticket and its processes are gone (core's own rule, runs.state)."""
    try:
        from orch import runs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return False
    try:
        rec = runs.read(Path(root), tid)
        return runs.snapshot(root, rec=rec).state == "dead"
    except Exception:  # noqa: BLE001 - a record that cannot be read: core's pass decides
        return False


def _over(t: dict, w: dict, by_ref: dict[str, dict], now: datetime) -> bool:
    """One ticket or pull request wait of t looks over now (another workspace's ticket: the relay says)."""
    if w.get("workspace"):
        return False
    ref = str(w.get("ref") or "")
    if w.get("kind") == "pr":
        low = ref.lower()
        return bool(low) and any(
            isinstance(x, dict)
            and str(x.get("url") or "").strip().lower().startswith(low)
            and x.get("status") in PR_FINAL
            for x in t.get("refs") or []
        )
    if w.get("kind") != "ticket":
        return False
    other = by_ref.get(ref.upper())
    if other is None:
        age = _age(w.get("at"), now)
        return age is not None and age >= UNKNOWN_AFTER  # core asks once; then it waits on that question
    return _hit(other.get("status"), w.get("on"))


def _restart_cut(root: Path, tid: str) -> bool:
    """A restart of the computer cut the ticket's run (core's own rule, restartcut.find)."""
    try:
        from orch import restartcut
    except ImportError:  # an older core, or no orch in this Python: only the rules above
        return False
    try:
        return restartcut.find(Path(root), tid) is not None
    except Exception:  # noqa: BLE001 - a record that cannot be read: core's pass decides
        return False

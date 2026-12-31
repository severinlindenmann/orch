"""An agent session outside orch's runs that works a ticket (ORCH-2510).

A person's own terminal session (any agent tool) or a job a script started writes to a
ticket with plain `orch …` commands, but orch never started it, so it has no run record. Without a note orch
would start a helper next to it (the dashboard's Start, automation, an answer that wakes the helper) and two
sessions would do the same work.

Every ticket write the `orch` CLI makes for an agent outside a run (an agent tool in the environment, no
ORCH_RUN) with a command that works the ticket (WORK: steps, questions, history, links, waits, its summary or
status; never `orch run …`, `orch answer` or `orch ticket new`) leaves one note in `.orch/run/holders.json`
(runtime state, never in git): the ticket, who wrote (the actor label), and the agent tool's own process (its
pid and start time, found among this command's parent processes by the tool's binary name). The session holds
the ticket while that process still runs (same pid AND the same start time, so a reused pid never counts) and
it wrote to the ticket in the last HOLD_SECONDS. A note whose process cannot be found is never written: orch
only says "a live session holds it" when it can see that session.

One note per ticket (the latest writer). Reading is cheap (one small file, one process start lookup)."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from pathlib import Path

from orch import procs

HOLD_SECONDS = 4 * 3600  # a session that wrote nothing on the ticket this long no longer holds it
TOUCH_AGAIN_SECONDS = 60  # the same writer within this keeps its note (no process lookup on every write)
MAX_NOTES = 500
_CLI = False  # set by the `orch` CLI: only its writes are notes (never a dashboard or automation server)


# The commands with which a session works a ticket itself. Starting, sending, tending, answering or making
# tickets (`orch run …`, `orch answer`, `orch ticket new`) is looking after other work, never holding it.
WORK = {"check", "ask", "log", "ref", "wait"}
WORK_TICKET = {"summary", "outcome", "status", "wait", "plan", "found"}


def works_ticket(argv: list[str]) -> bool:
    words = [a for a in argv if not a.startswith("-")]
    if not words:
        return False
    if words[0] == "ticket":
        return len(words) > 1 and words[1] in WORK_TICKET
    return words[0] in WORK


def cli_mode(on: bool = True) -> None:
    global _CLI
    _CLI = on


def _path(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "holders.json"


def _read(root: Path) -> dict:
    try:
        p = _path(root)
        if p.stat().st_size > 512 * 1024:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _write(root: Path, data: dict) -> None:
    from orch import runs

    with contextlib.suppress(OSError):
        _path(root).parent.mkdir(parents=True, exist_ok=True)
        runs._atomic(_path(root), json.dumps(data, indent=1) + "\n")


def _table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, binary name) of every process, or {} when it cannot be read."""
    out: dict[int, tuple[int, str]] = {}
    if os.name == "nt":
        with contextlib.suppress(Exception):
            for pid, ppid, exe in procs._win_processes():
                out[int(pid)] = (int(ppid), str(exe))
        return out
    try:
        text = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,comm="],
            capture_output=True, text=True, errors="replace", timeout=5, check=True,
        ).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return {}
    for row in text.splitlines():
        parts = row.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return out


def _binaries(tool: str) -> set[str]:
    """The names the tool's process has: its adapter's `detect.binary`, else the tool name."""
    from orch import adapters

    names = {tool}
    with contextlib.suppress(Exception):
        b = (adapters.load(tool).get("detect") or {}).get("binary")
        if isinstance(b, str) and b:
            names.add(b)
    return {n.lower() for n in names}


def _base(name: str) -> str:
    b = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return b[:-4] if b.endswith(".exe") else b


def agent_process(tool: str, table: dict | None = None) -> int | None:
    """The nearest parent process of this one that is the agent tool itself, else None."""
    table = _table() if table is None else table
    names = _binaries(tool)
    seen: set[int] = set()
    pid = os.getpid()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid = table[pid][0]
        if pid <= 1:
            return None
        if pid in table and _base(table[pid][1]) in names:
            return pid
    return None


def touch(root: Path, tid: str, by: str) -> None:
    """Note that `by` (an agent outside a run) wrote on tid. Never raises: a note is a hint for starts."""
    if not _CLI or not by.startswith("agent:") or os.environ.get("ORCH_RUN"):
        return
    from orch import tickets

    tool = tickets.agent_tool()
    if not tool:
        return
    try:
        with procs.file_lock(_path(root).with_suffix(".lock"), 2.0) as got:
            if got:
                _touch(root, tid, by, tool)
    except Exception:  # noqa: BLE001 - a hint only; the write itself is done
        return


def _touch(root: Path, tid: str, by: str, tool: str) -> None:
    data = _read(root)
    now = time.time()
    old = data.get(tid) or {}
    if old.get("by") == by and now - float(old.get("at") or 0) < TOUCH_AGAIN_SECONDS:
        return
    pid = agent_process(tool)
    if pid is None:
        return
    data[tid] = {"by": by, "tool": tool, "pid": pid, "pid_started": procs.pid_started(pid), "at": now}
    if len(data) > MAX_NOTES:
        for k in sorted(data, key=lambda k: float(data[k].get("at") or 0))[: len(data) - MAX_NOTES]:
            data.pop(k, None)
    _write(root, data)


def _alive(note: dict) -> bool:
    pid, started = note.get("pid"), note.get("pid_started")
    if not isinstance(pid, int) or not started:
        return False
    from orch import services

    if not services.pid_alive(pid):  # Windows keeps an ended process's start time while a handle is open
        return False
    now = procs.pid_started(pid)
    return bool(now) and procs.same_start(now, started)


def holder(root: Path, tid: str, now: float | None = None) -> dict | None:
    """The live outside session that holds tid ({"by", "tool", "at"}), else None. The calling session
    itself never counts (its own `orch run start` is a hand-over it asked for)."""
    note = _live_note(root, tid, now)
    if not note or note.get("pid") == _own_agent(note):
        return None
    return {k: note.get(k) for k in ("by", "tool", "at")}


def working(root: Path, tid: str, now: float | None = None) -> bool:
    """ORCH-3558: an agent session outside orch's runs wrote on tid lately and still runs, whoever asks
    (the dispatcher and the orphan sweep leave such a ticket alone)."""
    return _live_note(root, tid, now) is not None


def _live_note(root: Path, tid: str, now: float | None = None) -> dict | None:
    note = _read(root).get(tid)
    if not note:
        return None
    now = time.time() if now is None else now
    try:
        if now - float(note.get("at") or 0) > HOLD_SECONDS:
            return None
    except (TypeError, ValueError):
        return None
    return note if _alive(note) else None


def _own_agent(note: dict) -> int | None:
    """This command's own agent process, when it runs under the same tool as the note."""
    from orch import tickets

    tool = tickets.agent_tool()
    if not tool or os.environ.get("ORCH_RUN") or tool != note.get("tool"):
        return None
    return agent_process(tool)


def forget(root: Path, tid: str) -> None:
    """Drop tid's note, under the same lock as touch (ORCH-3978): another session's note written meanwhile
    is kept. Not had in time: the note stays, and an ended session's note holds nothing anyway."""
    try:
        with procs.file_lock(_path(root).with_suffix(".lock"), 5.0) as got:
            if got:
                data = _read(root)
                if data.pop(tid, None) is not None:
                    _write(root, data)
    except OSError:
        return


QUIET_MINUTES = 30  # a holder quiet this long may be a session left open: the page offers Take over first


def _ago(at: float, now: float) -> str:
    m = max(0, int((now - at) // 60))
    if m < 1:
        return "just now"
    if m < 120:
        return f"{m} min ago"
    return f"{m // 60} h {m % 60} min ago" if m % 60 else f"{m // 60} h ago"


def line(h: dict, now: float | None = None) -> str:
    """One plain line: who holds the ticket and how old its last write is."""
    at = float(h.get("at") or 0)
    now = time.time() if now is None else now
    hm = time.strftime("%H:%M", time.localtime(at))
    return f"{h.get('by')} works on this ticket in its own session (last write {hm}, {_ago(at, now)})"


def held(h: dict, now: float | None = None) -> dict:
    """ORCH-3412: what a page needs to offer Take over on a refused start: who, the last write (unix
    seconds), how many minutes ago, and whether that is long enough to call the session quiet."""
    at = float(h.get("at") or 0)
    now = time.time() if now is None else now
    quiet = max(0, int((now - at) // 60))
    return {"by": str(h.get("by") or ""), "at": at, "quiet_minutes": quiet, "quiet": quiet >= QUIET_MINUTES}


def ended(root: Path, tid: str, now: float | None = None) -> dict | None:
    """ORCH-3412: the note of a session that wrote on tid in the last HOLD_SECONDS but whose process is gone
    (closed, crashed, the computer slept it away): {"by", "tool", "at"}, else None. holder() already lets a
    start go on then; this is so the start can say so."""
    note = _read(root).get(tid)
    if not note:
        return None
    now = time.time() if now is None else now
    try:
        if now - float(note.get("at") or 0) > HOLD_SECONDS:
            return None
    except (TypeError, ValueError):
        return None
    if _alive(note):
        return None
    return {k: note.get(k) for k in ("by", "tool", "at")}


def ended_line(h: dict, now: float | None = None) -> str:
    at = float(h.get("at") or 0)
    now = time.time() if now is None else now
    hm = time.strftime("%H:%M", time.localtime(at))
    return f"The earlier session of {h.get('by')} on this ticket has ended (last write {hm}, {_ago(at, now)})"


# ---------------------------------------------------------------- the same step on a parent or sub-ticket

_STOP = frozenset(
    "the and for with from into onto that this then than when what which your their there here have has had "
    "was were will would should could make made new old all any each every one two via per out off over "
    "under step task done also just only them they it its our not but".split()
)


def _words(text: str) -> set[str]:
    import re

    return {w for w in re.findall(r"[a-z0-9]{3,}", str(text or "").lower()) if w not in _STOP}


def at_work(root: Path, tid: str) -> str | None:
    """Who works tid live right now: orch's own helper run, else an outside session; None when nobody."""
    from orch import runs

    rec = runs.read(root, tid)
    if runs.snapshot(root, rec=rec).alive:
        if rec.get("run") and rec.get("run") == os.environ.get("ORCH_RUN"):
            return None  # ORCH-2773: the caller's own run, tracking this step, is not "someone else"
        return f"agent:{rec.get('agent') or 'helper'}"
    h = holder(root, tid)
    return str(h["by"]) if h else None


def family_warnings(root: Path, ticket: dict, step: dict) -> list[str]:
    """ORCH-2510: before a helper works a step, one line per related ticket (its parent, its sub-tickets,
    the parent's other sub-tickets) that a live session works now and that is on the same step: the step
    it marked as being worked on, or an open step with the same words (two or more in common, or the
    same text). Two helpers then do not both upload a build or both send the same release."""
    from orch import tickets

    mine = _words(step.get("text"))
    if not mine:
        return []
    try:
        everyone = tickets.list_all(root)
    except Exception:  # noqa: BLE001 - a hint only
        return []
    me, parent = ticket.get("id"), ticket.get("parent")

    def related(t: dict) -> bool:
        if t.get("id") == me or t.get("status") in tickets.CLOSED:
            return False
        return t.get("id") == parent or t.get("parent") == me or bool(parent and t.get("parent") == parent)

    near = [t for t in everyone if related(t)]
    out: list[str] = []
    for t in near[:20]:
        who = at_work(root, t["id"])
        if not who:
            continue
        for c in t.get("checklist") or []:
            if c.get("done") or c.get("wont_do"):
                continue
            theirs = _words(c.get("text"))
            if len(mine & theirs) < min(2, len(mine)) and c.get("text") != step.get("text"):
                continue
            ref = t.get("key") or t["id"]
            what = f"{c['id']} {str(c.get('text'))[:80]}"
            head = (
                f"Careful: {who} works on the same step on {ref} right now ({what})."
                if c.get("state") == "doing"
                else f"Careful: {ref} has the same step open ({what}), and {who} works on that ticket now."
            )
            out.append(
                head + f" Do not do it twice (an upload, a release, a send): read orch ticket show {ref} "
                "first and leave that step to it, or ask the person with orch ask."
            )
            break
    return out


def family_plan(root: Path, ticket: dict) -> list[str]:
    """ORCH-2510: for a helper's start prompt, the related tickets (parent, sub-tickets, the parent's other
    sub-tickets) that a live session works now, with the step it marked; empty when there are none."""
    from orch import tickets

    me, parent = ticket.get("id"), ticket.get("parent")
    try:
        everyone = tickets.list_all(root)
    except Exception:  # noqa: BLE001 - a hint only
        return []
    rows = []
    for t in everyone:
        if t.get("id") == me or t.get("status") in tickets.CLOSED:
            continue
        if not (t.get("id") == parent or t.get("parent") == me or (parent and t.get("parent") == parent)):
            continue
        who = at_work(root, t["id"])
        if not who:
            continue
        doing = next((c for c in t.get("checklist") or [] if c.get("state") == "doing"), None)
        step = f", on {doing['id']} {str(doing.get('text'))[:80]}" if doing else ""
        rows.append(f"- {t.get('key') or t['id']} ({str(t.get('title'))[:80]}): {who} works on it now{step}")
        if len(rows) >= 5:
            break
    if not rows:
        return []
    return [
        "Related tickets that a helper works on right now:\n"
        + "\n".join(rows)
        + "\nDo not do their steps too. Before a step that touches an outside system (an upload, a build "
        "for a store, a release, a deploy, a message out), read that ticket (orch ticket show <key>) and "
        "make sure the step is yours; orch check start warns you when a related ticket has the same step."
    ]

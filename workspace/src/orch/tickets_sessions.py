"""The hidden tickets (Chat, Manager, sessions without a ticket) and the agent sessions and runs a ticket
remembers (ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import json
import os
import re
from datetime import datetime
from pathlib import Path

from orch import config, net
from orch.errors import Refused
from orch.session_ids import valid_session_id


def is_general(root: Path, tid: str) -> bool:
    """True for the hidden General ticket (reads one file; a missing or unreadable ticket is not General)."""
    try:
        return json.loads(tickets.read_text(tickets.ticket_path(root, tid))).get("general") is True
    except (OSError, ValueError, Refused, AttributeError):
        return False


def general_id(root: Path) -> str | None:
    """The id of this workspace's hidden General ticket, or None before the first General text. Only the
    hidden tickets are read (the ticket index names them; ORCH-1621: every ticket was read, 1 s at 10,000)."""
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("general") is True:
            return t["id"]
    return None


def hidden_tickets(root: Path) -> list[dict]:
    """The hidden tickets (Chat, Manager, sessions) by creation time, as list_all(include_general=True) has
    them."""
    from orch import ticketindex

    return ticketindex.load_where(root, lambda r: bool(r.get("hidden")), include_hidden=True)


def is_manager(root: Path, tid: str) -> bool:
    """True for the hidden Manager ticket: the workspace's always-on helper session (ORCH-147)."""
    try:
        return json.loads(tickets.read_text(tickets.ticket_path(root, tid))).get("manager") is True
    except (OSError, ValueError, Refused, AttributeError):
        return False


def is_session(root: Path, tid: str) -> bool:
    """True for the hidden ticket of a session without a ticket (empty helper, plain terminal; ORCH-364)."""
    try:
        return json.loads(tickets.read_text(tickets.ticket_path(root, tid))).get("session") in HIDDEN_SESSIONS
    except (OSError, ValueError, Refused, AttributeError):
        return False


def manager_id(root: Path) -> str | None:
    """The id of this workspace's hidden Manager ticket, or None before the Manager was first started."""
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("manager") is True and t.get("general") is not True:
            return t["id"]
    return None


MANAGER_NOTE = (
    "The Manager's chat: a helper the person talks to in Focus or joins in a terminal. It looks after "
    "the workspace's tickets and helpers with the full rights of a normal helper. It closes when it is quiet."
)


def ensure_manager(root: Path, by: str) -> str:
    """The Manager ticket (flag manager: true, no display key so no number is used up), made once. Kept out of
    git like the Chat ticket: it is this computer's own session."""
    from orch import harness

    if tid := manager_id(root):
        return tid
    with tickets.locked(root, "once-manager"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := manager_id(root):
            return tid
        return _make_manager(root, by, harness)


def _make_manager(root: Path, by: str, harness) -> str:
    t = tickets.now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": tickets.new_id(root),
        "title": "Manager",
        "manager": True,
        "status": "open",
        "note": MANAGER_NOTE,
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    tickets.add_history(ticket, by, "Created", "cli", at=t)
    tickets.save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


# Sessions without a ticket (ORCH-364, draft D): the empty helper and the plain terminal, each a hidden ticket
# like the Manager's (flag session: <kind>, no display key, kept out of git). ORCH-3976: several of each, told
# apart by their number (flag number; absent = 1, the one every older workspace has).
SESSION_KINDS = ("empty", "terminal")
SESSION_TITLES = {"empty": "Empty helper", "terminal": "Plain terminal"}
SESSION_NOTES = {
    "empty": "A helper with no ticket and no task yet: it waits for the person's first message.",
    "terminal": "A plain terminal in this workspace, no helper.",
}
SESSION_MAX = 9  # sessions of one kind per workspace (ORCH-3976)
# The lead helper of a space (ORCH-4225, orch.spacelead): one hidden ticket per space, flag session: "space"
# and the space's id in `space`. Not a numbered session and not in the New menu; hidden like the others.
SPACE_LEAD = "space"
HIDDEN_SESSIONS = (*SESSION_KINDS, SPACE_LEAD)


def session_number(ticket: dict) -> int:
    """The number of a session without a ticket (1 when the ticket has none: made before ORCH-3976)."""
    n = ticket.get("number")
    return n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= SESSION_MAX else 1


def session_title(kind: str, number: int = 1) -> str:
    """'Plain terminal', 'Plain terminal 2', ...: the first keeps its old name."""
    return SESSION_TITLES[kind] + (f" {number}" if number > 1 else "")


def sessions_of(root: Path, kind: str) -> list[dict]:
    """Every hidden ticket of a session without a ticket of this kind, by number (one per number: the
    oldest wins when a number was made twice). Only the hidden tickets are read (ORCH-5299: every ticket
    was read, for each kind and each id of `orch session list`: 3 s at 5,000 tickets, and a terminal's
    screen in the dashboard waits for that list)."""
    out: dict[int, dict] = {}
    for t in hidden_tickets(root):
        if isinstance(t, dict) and t.get("session") == kind and tickets.hidden_kind(t) == kind:
            out.setdefault(session_number(t), t)
    return [out[n] for n in sorted(out)]


def session_id(root: Path, kind: str, number: int = 1) -> str | None:
    """The id of this workspace's hidden ticket of a session without a ticket of this kind and number, or
    None."""
    for t in sessions_of(root, kind):
        if session_number(t) == number:
            return t["id"]
    return None


def ensure_session(root: Path, kind: str, by: str, number: int = 1) -> str:
    """The hidden ticket of a session without a ticket (empty helper or plain terminal) of this number, made
    once."""
    from orch import harness

    if kind not in SESSION_KINDS:
        raise Refused(f"No such session without a ticket: {kind}.")
    if not (isinstance(number, int) and 1 <= number <= SESSION_MAX):
        raise Refused(f"Sessions are numbered 1 to {SESSION_MAX}.")
    if tid := session_id(root, kind, number):
        return tid
    with tickets.locked(root, f"once-{kind}"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := session_id(root, kind, number):
            return tid
        return _make_session(root, kind, by, harness, number)


def _make_session(root: Path, kind: str, by: str, harness, number: int = 1) -> str:
    t = tickets.now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": tickets.new_id(root),
        "title": session_title(kind, number),
        "session": kind,
        "status": "open",
        "note": SESSION_NOTES[kind],
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    if number > 1:
        ticket["number"] = number
    tickets.add_history(ticket, by, "Created", "cli", at=t)
    tickets.save(root, ticket)
    harness.protect_local(root)
    return ticket["id"]


def ensure_general(root: Path, by: str) -> str:
    """The General ticket (flag general: true, no display key so no number is used up), made once."""
    from orch import harness

    if tid := tickets.general_id(root):
        harness.protect_local(root)  # older workspaces: the Chat ticket file stays out of git from now on
        return tid
    with tickets.locked(root, "once-general"):  # two first calls at once make one ticket (ORCH-3725)
        if tid := tickets.general_id(root):
            return tid
        return _make_general(root, by, harness)


def _make_general(root: Path, by: str, harness) -> str:
    from orch import sandbox

    t = tickets.now()
    ticket = {
        "schema": "orch.ticket/1",
        "id": tickets.new_id(root),
        "title": "General",
        "general": True,
        "status": "open",
        "created_at": t,
        "updated_at": t,
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    tickets.add_history(ticket, by, "Created", "cli", at=t)
    tickets.save(root, ticket)
    sandbox.note_chat(root, ticket["id"])
    harness.protect_local(root)
    return ticket["id"]


# ---------------------------------------------------------------- agent sessions (used by the run lane)


OWN_SESSIONS_MAX = 500


def adopt_own_sessions(root: Path) -> None:
    """Run the one-time adoption of this machine's existing sessions now (if it hasn't run yet). The sync
    add-on calls this before its first fetch, so synced tickets can never take part in the adoption."""
    # nothing to adopt; don't create the folder (the lock lives there)
    if not tickets.tickets_dir(root).is_dir():
        marker = root / ".orch" / "run" / "own-sessions.adopted"
        if not marker.exists():
            net.write_json(marker, {"adopted": True})
        return
    _own_sessions(root)


def _own_sessions(root: Path) -> list[dict]:
    """Read local ownership, adopting pre-record sessions once under the writer's lock."""
    with tickets.locked(root, "own-sessions"):
        return _own_sessions_locked(root)


def _own_sessions_locked(root: Path) -> list[dict]:
    """Caller holds own-sessions. After adoption, absent or corrupt records grant nothing."""
    path = root / ".orch" / "run" / "own-sessions.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entries = []
    entries = [
        s
        for s in (entries if isinstance(entries, list) else [])
        if isinstance(s, dict)
        and valid_session_id(s.get("id"))
        and all(
            isinstance(s.get(k), str) and s[k] for k in ("id", "agent", "host", "ticket_id", "first_seen")
        )
    ]
    marker = path.with_name("own-sessions.adopted")
    if not marker.exists():
        from orch import harness, runs

        host, first_seen = runs.host(), tickets.now()
        owned = {(s["id"], s["agent"], s["host"], s["ticket_id"]) for s in entries}
        adopted = []
        # Shared tickets cannot establish local ownership, even when the hostname matches.
        # General/Chat tickets also use sessions_for and therefore have session semantics.
        candidates = []
        for p in sorted(tickets.tickets_dir(root).glob("t_*.json")):
            try:
                ticket = tickets.load(root, p.stem)  # refuses embedded id / trusted filename mismatches
            except (OSError, ValueError, Refused):
                continue
            sessions = ticket.get("sessions")
            if not isinstance(sessions, list) or not sessions:
                continue
            candidates.append((p, sessions))
        tracked = harness.tracked_ticket_paths(root) if candidates else set()
        for p, sessions in candidates:
            if tracked is None or p.relative_to(root).as_posix().casefold() in tracked:
                continue  # git failures grant no ownership
            for s in sessions:
                if (
                    not isinstance(s, dict)
                    or s.get("host") != host
                    or not valid_session_id(s.get("id"))
                    or not isinstance(s.get("agent"), str)
                    or not config.NAME_RE.fullmatch(s["agent"])
                ):
                    continue
                key = (s["id"], s["agent"], host, p.stem)
                if key not in owned:
                    adopted.append(
                        {
                            "id": s["id"],
                            "agent": s["agent"],
                            "host": host,
                            "ticket_id": p.stem,
                            "first_seen": first_seen,
                        }
                    )
                    owned.add(key)
        # Keep valid old ownership preferentially when migration reaches the cap.
        merged = {(s["id"], s["agent"], s["host"], s["ticket_id"]): s for s in adopted + entries}
        entries = list(merged.values())[-OWN_SESSIONS_MAX:]
        net.write_json(path, entries)
        net.write_json(marker, {"adopted": True})
    return entries


def _record_own_session(root: Path, tid: str, agent: str, sid: str, host: str) -> None:
    with tickets.locked(root, "own-sessions"):
        entries = _own_sessions_locked(root)
        entry = next(
            (
                s
                for s in entries
                if (s["id"], s["agent"], s["host"], s["ticket_id"]) == (sid, agent, host, tid)
            ),
            {"id": sid, "agent": agent, "host": host, "ticket_id": tid, "first_seen": tickets.now()},
        )
        entries = [s for s in entries if s != entry]
        entries.append(entry)
        # atomic temp + replace in net (never through a link); only tickets.write replaces files in here
        net.write_json(root / ".orch" / "run" / "own-sessions.json", entries[-OWN_SESSIONS_MAX:])


SESSIONS_KEPT = 10  # sessions remembered per ticket, the ones in use included (owner's choice, ORCH-363)


def _keep_last_sessions(sessions: list) -> None:
    """Forget the oldest replaced sessions so a ticket remembers at most SESSIONS_KEPT (the ones in use always
    stay; only the ids are forgotten here: the tool's own conversation file is never touched)."""
    earlier = [
        (e.get("last_used") or "", -j, i)  # same time: the earlier place in a list is the newer one
        for i, s in enumerate(sessions)
        if isinstance(s, dict)
        for j, e in enumerate(s.get("earlier") or [])
        if isinstance(e, dict)
    ]
    room = max(0, SESSIONS_KEPT - len(sessions))
    if len(earlier) <= room:
        return
    drop = {(i, -nj) for _, nj, i in sorted(earlier, reverse=True)[room:]}
    for i, s in enumerate(sessions):
        if isinstance(s, dict) and s.get("earlier"):
            s["earlier"] = [e for j, e in enumerate(s["earlier"]) if (i, j) not in drop]
            if not s["earlier"]:
                del s["earlier"]


def record_session(root: Path, tid: str, agent: str, sid: str, host: str) -> dict:
    """Remember the agent session for this agent and machine (updates last_used when it is known)."""
    if not valid_session_id(sid):
        raise Refused(
            "Invalid session id: use 1-128 letters, digits, underscores or hyphens, "
            "starting with a letter or digit."
        )

    def op(t):
        sessions = t.setdefault("sessions", [])
        for s in sessions:
            if s.get("agent") == agent and s.get("host") == host:
                if s.get("id") != sid and valid_session_id(s.get("id")):
                    # keep the replaced conversation so a person can read or continue it later
                    old = [e for e in s.get("earlier") or [] if isinstance(e, dict) and e.get("id") != sid]
                    old.insert(0, {"id": s["id"], "last_used": s.get("last_used")})
                    s["earlier"] = old
                elif s.get("earlier"):
                    s["earlier"] = [e for e in s["earlier"] if e.get("id") != sid]
                s["id"], s["last_used"] = sid, tickets.now()
                s.pop("ended", None)
                s.pop("picked", None)
                break
        else:
            sessions.append({"agent": agent, "id": sid, "host": host, "last_used": tickets.now()})
            if len(sessions) > 32:
                sessions.sort(key=lambda s: s.get("last_used", ""))
                del sessions[0 : len(sessions) - 32]
        _keep_last_sessions(sessions)

    ticket = tickets.apply_op(root, tid, op, by=tickets.SYSTEM)[0]
    _record_own_session(root, tid, agent, sid, host)
    return ticket


RUNS_KEPT = 50
RUN_ID_RE = re.compile(r"r_[a-z0-9_]{6,32}")


def _run_entry(ticket: dict, run: str) -> dict | None:
    rs = ticket.get("runs")
    if not isinstance(rs, list):
        return None
    return next((r for r in rs if isinstance(r, dict) and r.get("id") == run), None)


def run_started(root: Path, tid: str, run: str, agent: str) -> None:
    """A helper run began on the ticket: one record in `runs` (history.md 'Runs'), once per run id."""
    if not RUN_ID_RE.fullmatch(run or ""):
        return

    def op(t):
        if _run_entry(t, run) is not None:
            return tickets.NO_WRITE
        rs = t["runs"] if isinstance(t.get("runs"), list) else []
        rs.append({"id": run, "agent": agent, "started": tickets.now()})
        t["runs"] = rs[-RUNS_KEPT:]

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM, keep_revision=True)


def run_ended(root: Path, tid: str, run: str, ended: str | None = None, failed: bool = False) -> None:
    """The run ended: its record gets the end time and its whole working minutes (ORCH-4717: a live session
    that stood open over night is not work); the time from start to end where the agent tool keeps no
    conversation. A run with no record (it never got going) or one that ended already is left alone.
    ended: when it ended, when that is not now. failed: it ended with an error (ORCH-5458)."""
    ended, minutes = ended or tickets.now(), None
    with contextlib.suppress(Exception):  # read before the ticket's lock is taken: a long file takes a moment
        from orch import usage

        t = tickets.load(root, tid)
        r = _run_entry(t, run)
        if r is not None and not r.get("ended"):
            start, end = (
                datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
                for x in (r["started"], ended)
            )
            minutes = max(0, round((end - start) / 60))
            worked = usage.worked_seconds(root, t, start, end)
            if worked is not None:
                minutes = min(minutes, round(worked / 60))

    def op(t):
        r = _run_entry(t, run)
        if r is None or r.get("ended"):
            return tickets.NO_WRITE
        r["ended"] = max(ended, str(r.get("started") or ""))  # last seen before its first line: not before it
        if minutes is not None:
            r["minutes"] = minutes
        if failed:
            r["failed"] = True

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM, keep_revision=True)


def _note_run_task(t: dict, cid: str) -> None:
    """`orch check done` inside a helper run (ORCH_RUN): the step goes on that run's record of this ticket."""
    r = _run_entry(t, os.environ.get("ORCH_RUN", ""))
    if r is None or r.get("ended"):
        return
    tasks = r["tasks"] if isinstance(r.get("tasks"), list) else []
    if cid not in tasks and len(tasks) < 200:
        r["tasks"] = [*tasks, cid]


def end_sessions(root: Path, tid: str, keep_picked: bool = False) -> None:
    """ORCH-4721: the ticket is finished, so its conversations are over: the next start is fresh from the
    ticket. keep_picked: not one a person just picked to go on with (session_history.reopen)."""

    def op(t):
        if tickets.hidden_kind(t):
            return tickets.NO_WRITE  # Chat and the Manager keep their conversation
        rows = [
            s
            for s in t.get("sessions") or []
            if isinstance(s, dict) and not s.get("ended") and not (keep_picked and s.get("picked"))
        ]
        if not rows:
            return tickets.NO_WRITE
        for s in rows:
            s["ended"] = tickets.now()
            s.pop("picked", None)

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM, keep_revision=True)


def pick_session(root: Path, tid: str, agent: str, sid: str, host: str) -> None:
    """A person picked this conversation to go on with: the next start continues it, finished or not."""
    tickets.record_session(root, tid, agent, sid, host)

    def op(t):
        for s in t.get("sessions") or []:
            if s.get("agent") == agent and s.get("host") == host and s.get("id") == sid:
                s["picked"] = True

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM, keep_revision=True)


def session_row(ticket: dict, agent: str, host: str) -> dict:
    """The ticket's `sessions` row of this agent on this machine ({} when there is none)."""
    return next(
        (
            s
            for s in ticket.get("sessions") or []
            if isinstance(s, dict) and s.get("agent") == agent and s.get("host") == host
        ),
        {},
    )


def sessions_for(root: Path, tid: str, ticket: dict, agent: str, host: str) -> str | None:
    """Resume local sessions for the trusted file/resolve id, never the peer-controlled ticket id."""
    owned = {(s["id"], s["agent"], s["host"], s["ticket_id"]) for s in _own_sessions(root)}
    for s in ticket.get("sessions") or []:
        if (
            isinstance(s, dict)
            and valid_session_id(s.get("id"))
            and s.get("agent") == agent
            and s.get("host") == host
            and (s["id"], agent, host, tid) in owned
        ):
            return s.get("id")
    return None


from orch import tickets  # noqa: E402  (see the module text above)

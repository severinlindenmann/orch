"""The list of ticket chats (team chat step 1, ORCH-1167): every ticket that has chat lines or an open
question, newest first, with its last line and an unread count per reader (only what another workspace wrote
counts as unread). `orch chat list` prints it; the
dashboard data carries it for the Chats page and the app's Ticket chats list.

One thread per ticket, keyed by the ticket id: the messages are the ticket's own history lines that carry
`chat_message: true` (tickets.add_history), so there is no second store. Unread needs no sign-in yet: a read
cursor per reader (the dashboard, a paired phone, the command line) is kept on this computer under .orch/run
(machine state, never synced); step 3 moves it to the person."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from orch import history, net, tickets
from orch.errors import Refused

READER_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
DEFAULT_READER = "you"
LAST_CLIP = 160
FINISHED = ("done", "dropped")
# Lines written before core put chat_message on every line (the same cut as the dashboard's
# mobile.is_chat_entry): only a person's dashboard line counts then; a later line without the flag never.
CHAT_FLAG_SINCE = "2026-11-08T14:15:00+00:00"


def _reads_path(root: Path) -> Path:
    return root / ".orch" / "run" / "chat-reads.json"


def _reader(reader: str | None) -> str:
    r = (reader or DEFAULT_READER).strip().lower()
    if not READER_RE.fullmatch(r):
        raise Refused("A reader is 1 to 40 lowercase letters, digits, - or _.")
    return r


def _when(at) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo is not None else None


def is_chat_line(e) -> bool:
    """A history line that is a chat message (the core's chat_message flag). A line from before the flag
    existed counts only when a person wrote it on the dashboard."""
    if not isinstance(e, dict) or not isinstance(e.get("text"), str) or not e["text"].strip():
        return False
    if "chat_message" in e:
        return e["chat_message"] is True
    at = _when(e.get("at"))
    if at is None or at >= datetime.fromisoformat(CHAT_FLAG_SINCE):
        return False
    return e.get("via") == tickets.PERSON_VIA and history.is_person_line(e)


# The questions a ticket chat shows as cards: a plain question, and the owner cards of another workspace's
# request (the router's "Work on it / No", ORCH-2575), of a task it wants to give or start (Allow once /
# Always / No) and of a held webhook call (Release / Drop, ORCH-4404): owner 30 Nov, ORCH-2538: they show in
# the dashboard chat like on the phone.
CHAT_QUESTION_KINDS = (
    None,
    "plain",
    "relay:request",
    "relay:answer",
    "relay:allow",
    "relay:webhook-hold",
    "relay:loop",
)


def _open_questions(t: dict) -> list[dict]:
    return [
        q
        for q in t.get("questions") or []
        if isinstance(q, dict)
        and q.get("answer") is None
        and not q.get("taken_back")  # no longer needed: never "Waiting for your answer"
        and q.get("kind") in CHAT_QUESTION_KINDS
    ]


def _clip(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= LAST_CLIP else text[: LAST_CLIP - 1].rstrip() + "…"


def reads(root: Path, reader: str | None = None) -> dict[str, dict]:
    """{ticket id: {"at": time read up to, "lines": chat lines seen}} for one reader."""
    d = net.read_json(_reads_path(root), {})
    mine = d.get(_reader(reader)) if isinstance(d, dict) else None
    out = {}
    for k, v in (mine or {}).items() if isinstance(mine, dict) else ():
        if isinstance(v, dict) and _when(v.get("at")) and isinstance(v.get("lines"), int) and v["lines"] >= 0:
            out[k] = {"at": v["at"], "lines": v["lines"]}
    return out


def _chat_lines(root: Path, t: dict) -> list[dict]:
    """The ticket's chat lines as shown, in history order (the order they were written)."""
    return [e for e in history.lines(root, t) if is_chat_line(e) and _when(e.get("at"))]


def _name(v) -> str | None:
    """A typed name as shown: cleaned again on reading (a ticket file may be edited by hand)."""
    try:
        return tickets.clean_by_name(v) if isinstance(v, str) else None
    except Refused:
        return None


def from_other_workspace(e: dict, peers: set[str]) -> bool:
    """A chat line another workspace wrote into this ticket's chat: it came in over the relay and its writer
    is one of the chat's other workspaces. Everything else started here (the person, this workspace's helper,
    a phone, orch's own notes)."""
    return e.get("via") == "relay" and e.get("by") in peers


def _row(
    root: Path, t: dict, mark: dict | None, peers: set[str] | None = None, parked: bool = False
) -> dict | None:
    lines = _chat_lines(root, t)
    # report r-1130-1253-ws: a finished ticket asks nothing (its open questions close with it), and a parked
    # one asks nothing until it comes back (ORCH-2431), as the one Needs you number (counts.needs_you)
    asks = (
        []
        if t.get("status") in FINISHED
        else [q for q in _open_questions(t) if isinstance(q.get("text"), str)]
    )
    if not lines and not asks:
        return None
    # a question from before asked_at existed falls back to when the ticket was made: a fixed time, so a later
    # edit of the ticket never makes it new again
    events = [(_when(e["at"]), "line", e, i) for i, e in enumerate(lines)]
    events += [(_when(q.get("asked_at")) or _when(t.get("created_at")), "question", q, -1) for q in asks]
    events = [x for x in events if x[0] is not None]
    if not events:
        return None
    events.sort(key=lambda x: x[0])
    at, kind, last, _ = events[-1]
    read_at = _when(mark["at"]) if mark else None

    def new(x) -> bool:
        if mark is None:
            return True
        # a line counts by its place: times are whole seconds, so a line written in the second the reader
        # looked would hide behind the mark; a question counts by the time it was asked
        return x[3] >= mark["lines"] if x[1] == "line" else x[0] > read_at

    # unread (owner, 28 Nov, O-18): only what another workspace wrote, after the reader's mark. Nothing that
    # started in this workspace counts: not the person's lines, not its helper's, not a question (an open
    # question is in Review, and `open_questions` still says so here)
    unread = sum(
        1 for x in events if x[1] == "line" and new(x) and from_other_workspace(x[2], peers or set())
    )
    name = _name(last.get("by_name")) if kind == "line" else None
    return {
        "id": t["id"],
        "key": t.get("key") or t["id"],
        "title": t.get("title") or "",
        "status": t.get("status"),
        "last_at": at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last": {
            "kind": kind,
            "id": last.get("id"),  # a chat line's stable id, a question's q-id
            "by": last.get("by") if kind == "line" else None,
            # the typed name, shown as typed and "not signed in" (contracts/history.md, chat lines)
            **({"by_name": name} if name else {}),
            # the writer's own short line of a long message: the list shows it in place of the text's start
            **(
                {"summary": _clip(last["summary"])}
                if kind == "line" and isinstance(last.get("summary"), str)
                else {}
            ),
            "text": _clip(last["text"]),
        },
        "lines": len(lines),
        "open_questions": 0 if parked else len(asks),
        "unread": unread,
    }


def chats(root: Path, reader: str | None = None) -> list[dict]:
    """Every ticket with chat lines or an open question, newest first (last line or question), with an unread
    count for `reader`. Hidden tickets (the workspace Chat, Manager, sessions) are not ticket chats."""
    from orch import parked, ticketindex

    marks = reads(root, reader)
    peers: dict[str, set[str]] = {}
    try:  # who else writes in which ticket chat; no relay or no shared chat: nobody
        from orch import chat_groups

        peers = chat_groups.peer_writers(root)
    except Exception:  # noqa: BLE001 - an unreadable group file never hides the chat list
        peers = {}
    out = []
    status_of = parked.lookup(ticketindex.rows(root))
    # only tickets with a chat line or an open question are read (ORCH-1621: every ticket was, 2 s at 10,000)
    for t in ticketindex.load_where(root, lambda r: bool(r.get("chat_lines") or r.get("questions_open"))):
        resting = bool(parked.why(t, None, status_of))
        row = _row(root, t, marks.get(t["id"]), peers.get(t["id"]), parked=resting)
        if row:
            out.append(row)
    out.sort(key=lambda r: (r["last_at"], r["id"]), reverse=True)
    return out


def mark_read(
    root: Path, ref: str, reader: str | None = None, at: str | None = None, up_to: int | None = None
) -> dict:
    """The reader has seen the ticket's chat up to now (or `at`, or its first `up_to` chat lines: a read mark
    from a phone, message-standard.md §6.3): its unread count starts again from there."""
    r = _reader(reader)
    tid = tickets.resolve(root, ref)
    t = tickets.load(root, tid)
    if tickets.is_hidden(t):
        raise Refused("That is not a ticket chat.")
    lines = _chat_lines(root, t)
    if up_to is not None:  # never past the last line; the time is the last line read
        seen = max(0, min(up_to, len(lines)))
        if not seen:
            return {"ticket": t["id"], "key": t.get("key") or t["id"], "reader": r, "read_at": None}
        when = _when(lines[seen - 1]["at"])
    else:
        when = _when(at) if at else datetime.now(UTC)
        if when is None:
            raise Refused("A time looks like 2026-11-21T08:00:00Z.")
        seen = len(lines) if not at else sum(1 for e in lines if _when(e["at"]) <= when)
    mark = {"at": when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "lines": seen}
    with tickets.locked(root, "chat-reads"):
        d = net.read_json(_reads_path(root), {})
        d = d if isinstance(d, dict) else {}
        mine = d.get(r) if isinstance(d.get(r), dict) else {}
        old = mine.get(t["id"]) if isinstance(mine.get(t["id"]), dict) else {}
        old_at, old_lines = _when(old.get("at")), old.get("lines") if isinstance(old.get("lines"), int) else 0
        mine[t["id"]] = {  # a mark never moves back
            "at": mark["at"] if old_at is None or when > old_at else old["at"],
            "lines": max(seen, old_lines),
        }
        d[r] = mine
        net.write_json(_reads_path(root), d)
    return {"ticket": t["id"], "key": t.get("key") or t["id"], "reader": r, "read_at": mine[t["id"]]["at"]}


def mark_acted(root: Path, ref: str, *, at: str | None = None, line_id: str | None = None) -> int:
    """The person acted in the ticket's chat (answered its question, wrote a line; ORCH-3018): their chat
    counts as read up to that point, here and on every phone (chatstate sends the grown mark). Lines written
    after it stay unread. `line_id`: up to and with that chat line; else up to `at` (a question's asked_at).
    Returns the lines read by it (0: nothing moved). Never raises: an action never fails over a read mark."""
    try:
        from orch import chatstate

        t = tickets.load(root, tickets.resolve(root, ref))
        if tickets.is_hidden(t):
            return 0
        lines = _chat_lines(root, t)
        if line_id is not None:
            up = next((i + 1 for i, e in enumerate(lines) if e.get("id") == line_id), 0)
        else:
            when = _when(at) if at else None
            up = sum(1 for e in lines if when is not None and _when(e["at"]) <= when)
        if up:
            mark_read(root, t["id"], chatstate.READER, up_to=up)
        return up
    except Exception:  # noqa: BLE001 - a read mark is a convenience, never a reason to fail the action
        return 0

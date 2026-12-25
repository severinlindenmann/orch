"""One state both ways with the phones (message-standard.md §6, ORCH-2596): read marks of ticket chats.

Reading a ticket chat on the dashboard clears unread on the person's phones, and reading it on a phone clears
unread on the dashboard. Both travel as `orch.msg/2` `state` `read` messages (§6.3) through the relay:

- out: the dashboard's read mark of a ticket chat (ticketchats reader "dashboard") goes to `phones` once it
  grew (`sync`, called on every relay pull). A relay or phones that do not read v2 answer `422`; then nothing
  is sent for BACK_OFF seconds and the marks wait (they only grow, so the newest one goes later).
- in: a phone's read mark (`apply`, called by relay.inbox) moves the dashboard's mark forward, never back, and
  never past the chat's last line.

Answers and questions that no longer matter are not here: relay.sync_closed closes a phone's card when the
question was answered in the workspace or the ticket moved on, and an answer from a phone is applied as
`via: phone`, which the chat shows as "Answered on the phone".

A ticket chat this workspace hosts has a fixed chat id (`chat_id`, the same on every side that knows the
workspace and the ticket) and its items are numbered by the host: seq n = the n-th chat line of the ticket, in
the order written (ticketchats). So `read_up_to` is the number of chat lines read."""

from __future__ import annotations

import contextlib
import hashlib
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import net, tickets
from orch.errors import Refused

SCHEMA_V2 = "orch.msg/2"
READER = "dashboard"  # the person's read mark on this computer (the dashboard's ticketchats reader)
PHONE_READER = "phone"  # the newest mark a phone sent, kept apart to show where a mark came from
PERSON = "human:workspace"  # whose mark a workspace sends: its own person's (a phone takes it as its own)
BACK_OFF = 3600  # seconds without a send after the relay said the phones (or itself) do not read v2 yet
CAPS_EVERY = 6 * 3600  # seconds between two looks at what the relay knows this workspace reads
ASKS_EVERY = 600  # the same while the relay was not told yet what a phone may ask here (an older relay)
SEND_MAX = 20  # read marks per pull: a first run with many read chats sends them over a few pulls
# what this workspace reads as v2 (§7.2): state, and the commands open a chat (ORCH-2678), make a ticket and
# start a ticket with their decisions (commands.py, ORCH-2622); every other kind comes as v1, as today
READS = {"versions": [1, 2], "actions": ["open_chat", "make_ticket", "start_ticket"]}


def _path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "chat-state.json"


def _load(root: Path) -> dict:
    d = net.read_json(_path(root), {})
    return d if isinstance(d, dict) else {}


def _linked(root: Path) -> bool:
    """Never write through a link (the run folder or the file put somewhere else), as commands.py."""
    p = _path(root)
    return any(x.is_symlink() for x in (root / ".orch", p.parent.parent, p.parent, p))


def _save(root: Path, d: dict) -> None:
    if not _linked(root):
        net.write_json(_path(root), d)


def chat_id(workspace: str, tid: str) -> str:
    """The stable chat id of ticket `tid`'s chat hosted by `workspace` (message-v2.schema.json chat_id)."""
    return "c_" + hashlib.sha256(f"{workspace}/{tid}".encode()).hexdigest()[:16]


def _own(root: Path) -> str | None:
    from orch import relay

    try:
        ws = relay._cfg(root).get("workspace")
    except (Refused, OSError, ValueError, KeyError):
        return None
    return ws if isinstance(ws, str) and ws.startswith("ws_") else None


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_msg(own: str, t: dict, up_to: int) -> dict:
    from orch import relay

    return {
        "schema": SCHEMA_V2,
        "id": relay.new_id(),
        "from": own,
        "to": "phones",
        "chat": chat_id(own, t["id"]),
        "ticket": {"id": t["id"], "key": t.get("key") or t["id"], "owner": own},
        "created_at": _now_iso(),
        "kind": "state",
        "subtype": "read",
        "state": {"reader": PERSON, "read_up_to": up_to, "at": _now_iso()},
    }


def _declare(root: Path, st: dict, now: float) -> None:
    """Tell the relay once that this workspace reads v2 state (PATCH /v1/me {msg}), only when the relay knows
    the message standard (its whoami carries `msg`): an older relay would read the call as a profile edit. The
    same for what a phone may ask here (`phone_asks`)."""
    from orch import phone_find, relay

    def lately(key: str, secs: float) -> bool:
        last = st.get(key)
        return isinstance(last, (int, float)) and 0 <= now - last < secs

    own = _own(root)
    caps_due = not lately("caps_at", CAPS_EVERY)
    # ORCH-5923: right after an update of orch or of the relay the phones search here, not hours later
    if not caps_due and (st.get("asks_said") == [own, *phone_find.ASKS] or lately("asks_at", ASKS_EVERY)):
        return
    st["asks_at"] = now
    if caps_due:
        st["caps_at"] = now
    who = relay.whoami(root)
    asks = who.get("phone_asks") if isinstance(who, dict) else None
    st.pop("asks_said", None)
    if isinstance(asks, list):  # an older relay has none: it would read the call as a profile edit
        if asks != phone_find.ASKS:
            relay._api(root, "PATCH", "/v1/me", {"phone_asks": phone_find.ASKS})
        st["asks_said"] = [own, *phone_find.ASKS]
    if not caps_due:
        return
    have = who.get("msg") if isinstance(who, dict) else None
    if not isinstance(have, dict):
        return  # an older relay: nothing to say
    if sorted(have.get("versions") or []) == READS["versions"] and have.get("actions") == READS["actions"]:
        return  # with any action listed the relay would hand that kind over as v2, which is not read here
    relay._api(root, "PATCH", "/v1/me", {"msg": READS})


def sync(root: Path, now: float | None = None) -> list[str]:
    """Send the dashboard's grown read marks to the phones. Best effort; returns the ticket ids sent."""
    from orch import addons, onesend, relay, ticketchats

    if "relay" not in addons.active(root):
        return []
    at = time.time() if now is None else now
    own = _own(root)
    if own is None or _linked(root):  # linked: nothing could be remembered, so nothing is said or sent
        return []
    sent: list[str] = []
    tried = 0  # sends tried this pull, refused ones too: SEND_MAX bounds the calls, not only the successes
    with tickets._locked(root, "chat-state"):
        st = _load(root)
        try:
            # before the phone check (ORCH-3076): another workspace's orch.msg/2 command needs this too, and a
            # workspace with no phone was handed it in the old format without its envelope, so it refused it
            with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
                _declare(root, st, at)
            if relay.no_phone(root) or float(st.get("quiet_until") or 0) > at:
                return []
            done = st.get("sent") if isinstance(st.get("sent"), dict) else {}
            marks = ticketchats.reads(root, READER)
            for tid, mark in sorted(marks.items()):
                if tried >= SEND_MAX:
                    break
                n = mark.get("lines") if isinstance(mark, dict) else None
                if not isinstance(n, int) or n <= 0 or n <= int(done.get(tid) or 0):
                    continue
                try:
                    t = tickets.load(root, tid)
                except (Refused, OSError, ValueError, KeyError):
                    done[tid] = n  # gone or unreadable: never tried again for this mark
                    continue
                if tickets.is_hidden(t):
                    done[tid] = n
                    continue
                tried += 1
                try:
                    onesend.send(root, _read_msg(own, t, n))  # §12.6: once, to `person` with fan-out
                except Refused as e:
                    status = getattr(e, "status", None)
                    if status is None or status in (408, 429) or (isinstance(status, int) and status >= 500):
                        break  # not reachable now: the next pull tries again
                    if status == 404 and "No such chat" in str(e):
                        # "No such chat.": the relay knows a ticket chat only once a line of it went through,
                        # so the phones never had this one and have nothing to mark read. Never tried again
                        # for this mark, and the tickets after it still go (ORCH-3001, issue 3954).
                        done[tid] = n
                        continue
                    # 422 (an older relay, or phones that read only v1), 403: wait, then send the newest
                    st["quiet_until"] = at + BACK_OFF
                    relay.log_send_failure(root, "read mark to the phones", e)
                    break
                done[tid] = n
                sent.append(tid)
            st["sent"] = done
        finally:
            _save(root, st)
    return sent


def _ticket_of(root: Path, own: str, m: dict) -> dict | None:
    """The ticket of this workspace whose chat the message names (`ticket.id` and `chat` must agree)."""
    tk = m.get("ticket")
    tid = tk.get("id") if isinstance(tk, dict) else None
    if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,12}", tid):
        return None
    if tk.get("owner") not in (None, own) or m.get("chat") != chat_id(own, tid):
        return None
    try:
        t = tickets.load(root, tid) if tickets.ticket_path(root, tid).exists() else None
    except (Refused, OSError, ValueError, KeyError):
        return None
    return None if t is None or tickets.is_hidden(t) else t


def apply(root: Path, m: dict) -> str:
    """One arriving v2 `state` message. Returns a plain note for the debug log (bad input never raises)."""
    from orch import relay

    if m.get("kind") == "message" and m.get("subtype") == "decision":
        from orch import commands

        return commands.decide(root, m)  # a phone decided a waiting command (ORCH-2622)
    frm = str(m.get("from", ""))
    if m.get("kind") == "message" and m.get("subtype") == "answer" and frm.startswith("ph_"):
        from orch import onesend

        # §12.3: a device's answer the relay settled: checked again here (its key) before it is used
        return onesend.device_answer(root, m)[0]
    if m.get("kind") != "state":
        return "a newer kind of message this workspace does not show yet"
    sub = m.get("subtype")
    if sub == "item" and "relay" in m:
        from orch import onesend

        return onesend.note_relay_state(root, m)  # D1: the relay settled a device's answer or decision
    if sub == "grant":
        from orch import commands

        return commands.phone_ends_always(root, m)  # a phone asks to take back an Always (ORCH-2622)
    if sub != "read":
        # item and ticket state of other workspaces' items: this workspace shows none of them yet
        return f"a {clean(sub)} update for something this workspace does not show"
    frm = str(m.get("from", ""))
    if not frm.startswith("ph_") or relay._paired_phone(root, frm) is None:
        return "a read mark from someone who is not a phone of this workspace"
    own = _own(root)
    st = m.get("state") if isinstance(m.get("state"), dict) else {}
    up = st.get("read_up_to")
    if own is None or not isinstance(up, int) or isinstance(up, bool) or up < 0:
        return "a read mark this workspace could not read"
    t = _ticket_of(root, own, m)
    if t is None:
        return "a read mark for a chat that is not here"
    moved = mark_lines(root, t, up)
    from orch import ticketchats

    phone = min(up, len(ticketchats._chat_lines(root, t)))
    with tickets._locked(root, "chat-state"):  # read on the phone: not sent back to the phones
        s = _load(root)
        done = s.get("sent") if isinstance(s.get("sent"), dict) else {}
        # only what the phone read counts as known there; a further dashboard mark still goes out
        done[t["id"]] = max(int(done.get(t["id"]) or 0), phone)
        s["sent"] = done
        _save(root, s)
    return f"read on the phone: {t.get('key') or t['id']} up to message {moved}"


def clean(v) -> str:
    return re.sub(r"[^a-z_]", "", str(v or ""))[:20] or "unknown"


def mark_lines(root: Path, t: dict, up: int) -> int:
    """Move the person's mark (and the phone's) of ticket `t` to `up` chat lines read, never back and never
    past the last line. Returns the person's mark in lines after."""
    from orch import ticketchats

    for reader in (PHONE_READER, READER):
        ticketchats.mark_read(root, t["id"], reader, up_to=up)
    mark = ticketchats.reads(root, READER).get(t["id"])
    return int(mark.get("lines") or 0) if isinstance(mark, dict) else 0

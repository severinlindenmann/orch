"""ORCH-6255: the one list of what a helper still has to read.

The list is the ticket's input file (`.orch/run/pending/<ticket>.jsonl`): what a helper reads is what waits.
An entry that a helper must be started for carries `wake`: {"kind", "msg", "n", "began", "run", "held", "no"}.
`kind` is the line of startrule.RULES that is asked for it; a person's own words need none (kind "queued").
The automation's one pass asks `rows` what waits, asks the rule, starts one helper per ticket and says with
`mark` what became of it. This module starts nothing and decides nothing about who may start what.

An entry waits while it is not read (`delivered_at`), nobody took it (`run`) and it was not given up (`no`).
Reading, taking back or moving an input takes its start away with it: they are the same line.

A workspace's text also has a row in pickups.json. That row is the record of where the message landed and of
the person's OK (`hold`); it is no list of what waits any more. The text starts a helper only when its row is
there and says neither `hold` nor `not_started`.

THE OLD LISTS, for one release (delete `_adopt`, `_shadow` and `shadow` rows after it): rows an older orch
left in pickups.json get their `wake` here, and each result is written on the row as well, so an older orch
that runs again starts nothing twice. A task or webhook call that waits gets a row of its own (`shadow`),
which only an older orch reads (relay.pickups leaves it out). The automation moves its own older marks over.

Lock order: relay.lock, then the ticket's run lock. Neither is held while a helper starts.
"""

from __future__ import annotations

import argparse
import contextlib
from collections.abc import Callable
from pathlib import Path

from orch import runs, runs_live, startnote, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

BY = runs_live.AUTOMATION_BY
SWITCHED_OFF = "the ticket's automation is switched off here"
TRIES = 3  # starts for one entry before it is left for a person
TAKEN = "already running"  # a helper took it, its run is not known
NOTE_LINE = "More work arrived for this ticket: read the newest note on it."
AGAIN = "Automation asked for another run ({})."
CAME = {"peer_task": "a task from another workspace", "relay_answer": "an answer that came by relay"}
QUEUED = "queued"  # a person's own words
# told once: the first no or a failed start ends it (the automation's planned retry takes over, as before)
ONCE = ("peer_task", "webhook", "webhook_released", "relay_answer", "phone_ticket")
RELAY = ("peer_text", "peer_task", "webhook", "webhook_released", "relay_answer")
PHONE_TICKET_FOR = 24 * 3600  # an older ticket from the phone is a person's to start
STATES = ("began", "taken", "reading", "held", "queued", "off", "failed", "no")
READ_WHILE_OFF = "read or closed while the automation was switched off"


def pid_of(mid: str) -> str:
    """The input id of a relay message: the same message is never two entries."""
    return "p_" + mid[2:]


def _edit(root: Path, tid: str, fn: Callable[[list[dict]], list[dict] | None]) -> list[dict]:
    """Change the ticket's entries under its run lock. fn returns the new list (None: as it is)."""
    with runs.locked(root, tid):
        items = runs._pending_read(root, tid, True)  # noqa: SLF001 - the one reader of this file
        noted = {i["id"]: i for i in startnote.messages(root, tid, items, read=True)}
        items = [noted.get(i["id"], i) for i in items]  # what orch noted of its start, not the file's word
        new = fn(items)
        if new is None:
            return items
        runs._pending_write(root, tid, new)  # noqa: SLF001
        startnote.woke(root, tid, [i for i in new if i["id"] in noted])
        rec = runs.read(root, tid)
        if rec is not None and rec.get("pending") and all(i.get("delivered_at") for i in new):
            rec["pending"] = False
            runs._write(root, rec)  # noqa: SLF001
        return new


def set_wake(root: Path, tid: str, pid: str, kind: str, msg: str | None = None) -> bool:
    """A helper must be started for this entry, which is in the file already. False: it is not there, or read,
    or its start was settled."""
    hit = []

    def fn(items):
        i = next((x for x in items if x["id"] == pid and not x.get("delivered_at")), None)
        w = (i or {}).get("wake") or {}
        if i is None or w.get("run") or w.get("no"):
            return None
        hit.append(True)
        if w.get("kind") == kind:
            return None
        i["wake"] = {"kind": kind, **({"msg": msg} if msg else {})}
        return items

    _edit(root, tid, fn)
    return bool(hit)


def add(
    root: Path, tid: str, kind: str, mid: str, text: str, note: str | None = None, held: bool = False, **more
) -> dict:
    """Something came in whose words stand on the ticket: `note` is written there first (once per message),
    then the entry, a line that points to it. more: kept in `wake` (phone=True). held: under the lock.
    The caller marks the message as handled after this, so a stop in between brings the message again and
    nothing is written twice."""
    if note:
        _note_once(root, tid, mid, note)
    pid = pid_of(mid)
    wake = {"kind": kind, "msg": mid, **more}
    item = runs.pending_add(root, tid, BY, "event", text, None, pid, wake=wake)
    if kind in RELAY and not item.get("delivered_at"):
        _shadow_row(root, tid, mid, held, kind == "peer_task")
    return item


def take(
    root: Path, kind: str, mid: str, note: str, tid: str | None = None, also: tuple = (), phone: bool = False
) -> dict:
    """What the automation's look into the relay inbox may start: first onto the list, then handled there.
    peer_task: the allowed task gets its ticket (relay.done). webhook: `also` are the same call again.
    webhook_released: a held call its person let go. relay_answer: an answer nobody was started for."""
    from orch import relay, webhookcheck

    def first(on, held=False):
        text = NOTE_LINE if note else AGAIN.format(CAME.get(kind, "something new"))
        more = {"phone": True} if phone else {}
        add(root, on, kind, mid, text, note or None, held, **more)

    if kind == "peer_task":
        done = relay.done(root, mid, lambda on: on and first(on, True))
        if done["ticket"] and done["new"]:
            from orch import relayask

            relayask.mark_accepted(root, mid, done["ticket"])  # ORCH-6913: who gave it hears where it stands
        return {"ticket": done["ticket"]}
    if kind not in ONCE or not tid:
        raise Refused("Say what came in (--kind) and for which ticket (--ticket).")
    first(tickets.load(root, tid)["id"])
    if kind == "webhook":
        for m in (*also, mid):  # mid last: until then the call comes again, and is known by it
            relay.done(root, m)
    elif kind == "webhook_released":
        webhookcheck.started(root, mid)
    return {"ticket": tid}


def phone_ticket(root: Path, tid: str, mid: str) -> None:
    """A text from the phone made this ticket: its helper starts once (the text is its newest line)."""
    add(root, tid, "phone_ticket", mid, NOTE_LINE)


def _note_once(root: Path, tid: str, mid: str, note: str) -> None:
    def op(t):
        r = t.setdefault("ext", {}).setdefault("relay", {})
        if mid in (r.get("noted") or []):
            return tickets.NO_WRITE
        r["noted"] = [*(r.get("noted") or []), mid][-50:]
        tickets.add_history(t, BY, note)

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


# ---------------------------------------------------------------- what waits


def _waits(i: dict, *, chat: bool, held: bool) -> bool:
    """This unread entry still waits for a start. held: a helper holds the ticket. A Chat text whose helper
    ended before it read it, and one a run held, wait again once that run is over (ORCH-6216)."""
    w = i.get("wake") or {}
    unread = bool(w.get("run")) and not w.get("held")  # a helper was started and ended without reading it
    if w.get("no") or int(w.get("n") or 0) + (unread or bool(w.get("began"))) >= TRIES:
        return False
    return not w.get("run") or (not held and (w.get("held") is True or (chat and _person(i))))


def _person(i: dict) -> bool:
    return (i.get("wake") or {}).get("kind") in (None, QUEUED, "phone_text")


def points(i: dict) -> bool:
    """orch's own line that only points to a note on the ticket: no message anybody wrote, so no list and no
    count shows it."""
    return bool(i.get("wake")) and i.get("by") == BY and i.get("kind") == "event"


def _entries(root: Path, tid: str) -> list[dict]:
    """The unread entries of a ticket that may be in the list, a person's words by core's one allowlist."""
    unread = [i for i in runs.undelivered(root, tid) if i.get("via") not in ("start", "slots")]
    unread = startnote.messages(root, tid, unread)  # ORCH-6631: none a helper wrote itself
    if not unread:
        return []
    human = {i["id"] for i in runs.human_waiting(root, tid)}
    human -= set(runs_live.stop_held(root, tid, sorted(human)))  # a person's Stop: no start for them
    return [i for i in unread if i["id"] in human or not _person(i)]


def _row_of(rows: dict, i: dict) -> dict:
    return rows.get((i.get("wake") or {}).get("msg") or "") or {}


def _may_wait(tid: str, i: dict, rows: dict) -> bool:
    """A workspace's text without its row on this ticket: the person's OK may be missing (or it moved), so it
    is not offered."""
    if (i.get("wake") or {}).get("kind") != "peer_text":
        return True
    r = _row_of(rows, i)
    on = r.get("ticket") == tid and not r.get("run") and not r.get("hold")
    return on and r.get("not_started") in (None, SWITCHED_OFF)


def _too_old(i: dict) -> bool:
    if (i.get("wake") or {}).get("kind") != "phone_ticket":
        return False
    at = runs._ts(i.get("at"))  # noqa: SLF001
    return at is None or runs._ts(tickets.now()) - at > PHONE_TICKET_FOR  # noqa: SLF001


def rows(root: Path, relay: bool = False, only: str | None = None) -> list[dict]:
    """The tickets with entries that wait: {ticket, running, prepare, run, items: [{id, kind, msg, noted, off,
    began, phone}]}, a stopped-half-way move finished first. relay: also what came from other workspaces and
    webhooks (the automation asks for it only while the relay add-on is on). only: this ticket."""
    landed = _landed(root)
    if relay:
        _adopt(root, landed)
        landed = _landed(root)
    out = []
    for f in runs_live._pending_files(root):  # noqa: SLF001 - one listing for all
        tid = f.name[: -len(".jsonl")]
        if only not in (None, tid):
            continue
        items = _entries(root, tid)
        if not items:
            continue
        with contextlib.suppress(Exception):  # as `orch run status`: the record matches what is true
            runs.settle_orphan(root, tid)
            runs.check_start_timeout(root, tid)
        rec = runs.read(root, tid)
        snap = runs.snapshot(root, rec=rec)
        chat = tickets.is_general(root, tid)
        got = [
            i
            for i in items
            if _waits(i, chat=chat, held=rec is not None)
            and (relay or (i.get("wake") or {}).get("kind") not in RELAY)
            and _may_wait(tid, i, landed)
            and not _too_old(i)
            # a person's words: only when no run is on record (one that ended badly is `run tend`'s to go on)
            and (rec is None or not _person(i))
        ]
        if not got:
            continue
        out.append(
            {
                "ticket": tid,
                "running": snap.alive,
                "prepare": bool(snap.alive and rec and rec.get("prepare") is True),
                "run": str((rec or {}).get("run") or "") if snap.alive else "",
                "items": [
                    {
                        "id": i["id"],
                        "kind": (i.get("wake") or {}).get("kind") or QUEUED,
                        "msg": (i.get("wake") or {}).get("msg"),
                        "noted": points(i) and i.get("text") == NOTE_LINE,
                        "off": _row_of(landed, i).get("not_started") == SWITCHED_OFF,
                        "began": bool((i.get("wake") or {}).get("began")),
                        "phone": _person(i) or (i.get("wake") or {}).get("phone") is True,
                    }
                    for i in got
                ],
            }
        )
    return out


# ---------------------------------------------------------------- what became of it


def mark(
    root: Path, tid: str, ids: list[str], state: str, run: str | None = None, why: str | None = None
) -> dict:
    """What the pass did with these entries. Returns {"ids": the ones it changed, "spent": the ones that had
    their last try now}.
    began: a start is tried now (written before it, so a stop is seen). taken: this run has it.
    reading: as taken, but only while that run is still there (else it waits on). held: a run holds the
    ticket, look again after it. queued: words from the phone now wait as any other words. off: the ticket is
    switched off, it goes on waiting. failed: it did not start. no: given up, `why` says it."""
    if state not in STATES:
        raise Refused(f"Say what became of it: {', '.join(STATES)}.")
    want, changed, spent, msgs = set(ids), [], [], []

    def fn(items):
        rec = runs.read(root, tid)
        keep, holder = [], rec is not None
        if state == "reading" and (
            not runs.snapshot(root, rec=rec).alive or run not in (None, rec.get("run"))
        ):
            return None
        for i in items:
            w = dict(i.get("wake") or {})
            if i["id"] not in want or (i.get("delivered_at") and state in ("began", "off", "failed")):
                keep.append(i)
                continue
            if state == "began" and (w.get("no") or (w.get("run") and holder)):
                keep.append(i)  # another pass was faster: its helper has it
                continue
            changed.append(i["id"])
            if w.get("msg"):
                msgs.append(w["msg"])
            person, gone = _person(i), False
            if state == "began":
                if w.pop("run", None) and not w.pop("held", None):  # a helper ended and never read it
                    w["n"] = int(w.get("n") or 0) + 1
                elif w.get("began"):  # the pass before stopped in the middle of this start
                    w["n"] = int(w.get("n") or 0) + 1
                w["began"] = tickets.now()
            elif state in ("taken", "held", "reading"):
                w.pop("began", None)
                w["run"] = (run or TAKEN)[:40]
                if person:  # should it wait again, then by the rule for words that wait
                    w["kind"] = QUEUED
                if state == "held" and person:
                    w["held"] = True
            elif state == "queued" and person:
                w["kind"] = QUEUED
            elif state == "failed" and person:
                w.pop("began", None)
                w["n"] = int(w.get("n") or 0) + 1
                w["kind"] = QUEUED
                if w["n"] >= TRIES:
                    spent.append(i["id"])
            elif state in ("failed", "no"):
                w.pop("began", None)
                w["no"] = (why or "not started")[:200]
                # a line that only points to a note: the note stays, the line would hold the ticket back
                gone = points(i)
            if not gone:
                i["wake"] = {"kind": QUEUED, **w}
                keep.append(i)
        return keep if changed else None

    _edit(root, tid, fn)
    if msgs and state not in ("began", "queued"):
        _shadow(root, tid, msgs, "taken" if state == "reading" else state, run, why)
        if state in ("taken", "held", "reading"):
            from orch import relayask

            relayask.tell_working_quietly(root)  # ORCH-6311: who sent it hears Working
    return {"ids": changed, "spent": spent}


# ---------------------------------------------------------------- the old lists, for one release


def _landed(root: Path) -> dict:
    from orch import relay

    return {r["id"]: r for r in relay.pickups(root)}


def _rows_edit(root: Path, fn, held: bool = False) -> None:
    from orch import relay

    with contextlib.nullcontext() if held else relay.locked(root):  # not reentrant
        relay._pickups_edit(root, fn)  # noqa: SLF001


def _shadow(root: Path, tid: str, msgs: list[str], state: str, run: str | None, why: str | None) -> None:
    """The result on the row of each message: what `orch relay pickups` and the conversation show, and what
    keeps an older orch from starting it again. One that was moved to another ticket meanwhile is left."""

    def fn(data):
        for mid in msgs:
            rec = data.get(mid)
            if not isinstance(rec, dict) or rec.get("ticket") != tid:
                continue
            if rec.get("shadow") and state != "off":
                if not (rec.get("accepted") and state in ("taken", "held")):
                    del data[mid]  # settled: no row, so nothing an older orch could start
                    continue
                # ORCH-6913: a task stays until who gave it heard Working and Done (relayask.tell_working)
            if rec.get("run"):
                continue
            if state in ("taken", "held"):
                rec["run"], rec["started_at"] = (run or TAKEN)[:40], tickets.now()
                rec.pop("not_started", None)
            elif not rec.get("not_started") or rec["not_started"] == SWITCHED_OFF:
                rec["not_started"] = SWITCHED_OFF if state == "off" else (why or "not started")[:200]

    _rows_edit(root, fn)


def pickup_started(root: Path, mid: str, run: str | None, note: str | None = None) -> dict:
    """`orch relay pickups --started`: which run took a passed-on text (run), or why none could (note). An
    automation from before ORCH-6255 that still runs says it so; its entry follows with the next look."""
    from orch import relay

    relay._check_id(mid)  # noqa: SLF001
    out: dict = {}

    def fn(data):
        rec = data.get(mid)
        if not isinstance(rec, dict):
            raise Refused(f"Message {mid} was not passed on to a ticket here.")
        if run:
            rec["run"] = clean_untrusted(run, 40)
            rec["started_at"] = tickets.now()
            rec.pop("not_started", None)
        else:
            rec["not_started"] = clean_untrusted(note or "no helper could be started", 200)
        out.update({"id": mid, **rec})

    with relay.locked(root):
        try:
            relay._pickups_edit(root, fn)  # noqa: SLF001
        except OSError as e:
            raise Refused(
                f"orch could not read the pickup list just now ({e.strerror or e}). Try again in a moment."
            ) from None
    from orch import relayask

    relayask.tell_working_quietly(root)
    return out


def _shadow_row(root: Path, tid: str, mid: str, held: bool, task: bool = False) -> None:
    row = {"from": "", "ticket": tid, "general": False, "at": tickets.now(), "new": True, "receipt": True}
    row |= {"accepted": True} if task else {}
    _rows_edit(root, lambda data: data.setdefault(mid, {**row, "shadow": True}), held)


def _adopt(root: Path, landed: dict) -> None:
    """The rows of pickups.json that wait and whose entry has no `wake` yet: an older orch wrote them. The
    entry was always written before its row, so a row without an unread entry waits for nothing: they were
    read, or a person took them back."""
    from orch import inbox_chat, net, relay

    gone: dict[tuple, list[str]] = {}

    def settled(tid, state, why, mid):
        gone.setdefault((tid, state, why), []).append(mid)

    for mid, r in net.read_json(relay._pickups_path(root), {}).items():  # noqa: SLF001
        if not (isinstance(r, dict) and r.get("shadow")):
            continue
        tid = r["ticket"]
        try:
            items = runs._pending_read(root, tid, True)  # noqa: SLF001
        except OSError:
            continue  # it cannot be read right now: the next look
        i = next((i for i in items if i["id"] == pid_of(mid)), {})
        w = i.get("wake") or {}
        settled_here = not i or i.get("delivered_at") or w.get("run") or w.get("no")
        if settled_here and r.get("accepted") and r.get("run"):
            continue  # kept for what its sender still has to hear
        if r.get("run") or r.get("not_started") not in (None, SWITCHED_OFF):
            mark(root, tid, [pid_of(mid)], "taken", r.get("run"))  # an older orch started it
            settled(tid, "taken", None, mid)
        elif settled_here:
            settled(tid, "taken", None, mid)  # read, or a stop before its row was taken away
    for mid, r in landed.items():
        tid = r["ticket"]
        if r.get("run") or r.get("hold") or r.get("not_started") not in (None, SWITCHED_OFF):
            continue
        ids = inbox_chat._pids(mid, tid, 50)  # noqa: SLF001 - moved here and back: other ids
        try:
            items = runs._pending_read(root, tid, True)  # noqa: SLF001
        except OSError:
            continue
        mine = [i for i in items if i["id"] in ids or (i.get("wake") or {}).get("msg") == mid]
        unread = [i for i in mine if not i.get("delivered_at")]
        if not unread or any((i.get("wake") or {}).get("run") for i in unread):
            if r.get("not_started") == SWITCHED_OFF:
                settled(tid, "no", READ_WHILE_OFF, mid)
            elif mine:
                settled(tid, "taken", None, mid)
            else:
                settled(tid, "no", "its words were taken back", mid)
        elif not any((i.get("wake") or {}).get("kind") for i in unread):
            set_wake(root, tid, unread[-1]["id"], "peer_text", mid)
    for (tid, state, why), mids in gone.items():
        _shadow(root, tid, mids, state, None, why)


# ---------------------------------------------------------------- `orch run to-read`, for the automation


def add_arguments(x) -> None:
    """Not in the help (R1.1: it names no optional part): only the automation asks this."""
    no = argparse.SUPPRESS
    x.add_argument("--relay", action="store_true", help=no)  # also what came from others
    x.add_argument("--ticket", help=no)  # only this one
    x.add_argument("--take", metavar="MESSAGE", help=no)  # onto the list; its note comes on standard input
    x.add_argument("--kind", choices=ONCE, help=no)
    x.add_argument("--also", action="append", default=[], metavar="MESSAGE", help=no)
    x.add_argument("--phone", action="store_true", help=no)
    x.add_argument("--mark", metavar="TICKET", help=no)  # what became of the entries --ids
    x.add_argument("--ids", default="", help=no)
    x.add_argument("--as", dest="state", choices=STATES, help=no)
    x.add_argument("--wake", choices=("phone_text",), help=no)  # ask this for the entry of --ids
    x.add_argument("--run", help=no)
    x.add_argument("--why", help=no)


def command(root: Path, args, stdin) -> list | dict:
    if tickets.helper_tool():
        raise Refused("Only the automation starts helpers from this list. Yours: orch run input <ticket>")
    ids = [x for x in args.ids.split(",") if x]
    if args.take:
        return take(root, args.kind, args.take, stdin.read(), args.ticket, tuple(args.also), args.phone)
    if args.mark and args.wake:
        return {"ok": [i for i in ids if set_wake(root, args.mark, i, args.wake)]}
    if args.mark:
        return mark(root, args.mark, ids, args.state or "", args.run, args.why)
    return rows(root, args.relay, args.ticket)


def text(res: list | dict) -> str:
    if isinstance(res, dict):
        return "Noted."
    return "\n".join(f"{r['ticket']}  {len(r['items'])}" for r in res) or "Nothing waits for a helper."

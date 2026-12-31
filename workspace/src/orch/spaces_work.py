"""Helpers in a space (ORCH-4226): send a helper off on a ticket or a to-do of the space, and let the space's
lead helper hold several tickets at once.

One claim path: a sent-off helper is a normal ticket run (runs.start) and the lead holds each ticket through
runs.claim (a hand claim marked with `lead`), so the one-run-per-ticket rule and its lock decide every race
between them. A lead's claim is let go when the lead lets it go or stops, when its heartbeat
(`orch space hold`) is older than the run lease, or when the ticket is finished (runs.stale_hand_claim in
run tend, and the status hook in tickets.apply_op).

Limits: the helpers of one space (its lead counted once, however many tickets it holds) stay at or under
`spaces.max_helpers` (default 3); the workspace's own helper limit, Usage and Monitor always win. Every
refusal is a plain Refused (exit 2). Lock order: the space's send lock, then a ticket's lock, then its run
lock; the status hook runs after the ticket lock is released and never takes a space lock."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from orch import config, runs, spaces, startrule, statefile, tickets
from orch.errors import LockBusy, Refused

_BUSY = "Another helper of this space is being started. Try again in a moment."


@contextlib.contextmanager
def send_lock(root: Path, sid: str):
    """One send or hold of a space at a time: the count and the start (or claim) are one step, so two sends
    at the same moment never both pass the space's limit."""
    spaces.path(root, sid)  # a real space id before it names a lock file
    with statefile.locked(spaces.folder(root) / f".lock-send-{sid}", wait=30.0, busy=_BUSY, error=LockBusy):
        yield


def _key(root: Path, tid: str) -> str:
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001
        return tid
    return t.get("key") or tid


def held_by_lead(root: Path, sid: str) -> list[str]:
    """The tickets this space's lead holds now (claims that still count)."""
    from orch import runs_live

    return [
        r["ticket"]
        for r in runs_live.records(root)
        if runs.lead_of(r) == sid and runs.snapshot(root, rec=r).held
    ]


def helpers(root: Path, sid: str) -> dict:
    """{"lead": tickets the lead holds, "session": the lead's own session runs, "sent": tickets a helper of
    its own works on, "count": places}. The lead is one place, its session and however many tickets it holds
    together (ORCH-4337); a claim past its lease still counts until run tend frees it."""
    from orch import runs_live

    mine = {t["id"] for t in spaces.tickets_of(root, sid)}
    lead, sent, session = [], [], False
    for r in runs_live.records(root):
        if not runs.snapshot(root, rec=r).held:
            continue
        if runs.lead_of(r) == sid:
            lead.append(r["ticket"])
        elif runs.lead_space(r) == sid:
            session = True
        elif r["ticket"] in mine and not runs.lead_space(r):
            sent.append(r["ticket"])
    return {
        "lead": lead,
        "session": session,
        "sent": sent,
        "count": len(sent) + (1 if lead or session else 0),
    }


def _room(root: Path, sp: dict) -> None:
    """Refused when one more place would pass the space's limit or the workspace's."""
    from orch import runs_live

    n = config.space_max_helpers(root)
    h = helpers(root, sp["id"])
    if h["count"] >= n:
        raise Refused(
            f"{n} helper{'s work' if n != 1 else ' works'} in {sp['name']} already, "
            "the most a space has at once"
            f"{' (its lead counts as one)' if h['lead'] or h['session'] else ''}. "
            "Wait until one is finished, or let one go. "
            "To allow more: orch config set spaces.max_helpers <number>."
        )
    hit = runs_live._full(root)
    if hit:
        raise Refused(
            f"{hit} helpers are working at once in this workspace, the most you allowed. Wait until one "
            f"is finished. To allow more: {runs_live.WHERE_TO_CHANGE}."
        )


def _member(root: Path, sp: dict, ref: str) -> dict:
    t = spaces._member(root, sp, ref)
    if t.get("status") in tickets.CLOSED:
        raise Refused(f"{spaces._key(t)} is closed. Open it again first.")
    return t


def _not_taken(root: Path, sp: dict, t: dict) -> None:
    rec = runs.read(root, t["id"])
    if not runs.snapshot(root, rec=rec).held:
        return
    k = spaces._key(t)
    if runs.lead_of(rec):
        raise Refused(
            f"The lead helper of {sp['name']} holds {k}. Let it go first: orch space release {sp['id']} {k}"
        )
    if runs.snapshot(root, rec=rec).state == "maybe-stale":
        raise Refused(
            f"{k} still has a helper's claim that has been quiet for a while. "
            f"Look at it with: orch run status {k}"
        )
    raise Refused(f'A helper already works on {k}. Give it more work with: orch run send {k} "<text>"')


_LEFT_OVER = re.compile(r"^Files left over from [^:]+: ")


def _left_over(d: dict, key: str, kept: list[tuple[str, str]]) -> None:
    """The to-do whose files could not all go on its ticket: it stays, with exactly those files, and says so
    in its text and note."""
    d["files"] = [n for n, _ in kept]
    text = f"Files left over from {key}: {_LEFT_OVER.sub('', d['text'])}"  # sent again: one prefix only
    if len(text) <= spaces.MAX_TODO:  # never cut the person's own words to fit ours
        d["text"] = text
    why = "; ".join(f"{n} ({w})" for n, w in kept)
    say = f"The work is on ticket {key}. Not on the ticket, kept here: {why}"
    note = f"{say}\n\n{d.get('note') or ''}".strip()
    if len(note) <= spaces.MAX_TODO_NOTE:
        d["note"] = note


def _todo_to_ticket(root: Path, sp: dict, item: str, by: str) -> tuple[str, list[str]]:
    """A to-do becomes a ticket of the space in its place (same stage and spot, its files attached, its note
    as the ticket's note); the to-do goes. A text longer than a title goes whole into the note, before the
    to-do's own. Returns the ticket id and the names of the files that could not go on it."""
    d = spaces._todo(sp, item)
    if d["done"]:
        raise Refused(
            f"The to-do {item} is ticked off. Open it again first: orch space done {sp['id']} {item} --undo"
        )
    note = str(d.get("note") or "")
    if len(d["text"]) > 200:
        note = f"{d['text']}\n\n{note}" if note else d["text"]
    fields = {"note": note[:2000]} if note.strip() else None  # a ticket's note holds 2000 characters
    t = tickets.create(root, d["text"][:200], by, fields=fields, space=sp["id"])
    tid = t["id"]
    kept: list[tuple[str, str]] = []  # (name, why): not on the ticket, so never deleted from the space
    for name in d.get("files") or []:
        f = spaces._file(root, sp["id"], name)
        if f is None or not f.is_file():
            kept.append((name, "It is not there."))
            continue
        try:
            tickets.attach(root, tid, name, f.read_bytes(), by, originals=True)
        except (Refused, OSError) as e:
            kept.append((name, str(e) if isinstance(e, Refused) else "It could not be read."))
    key = _key(root, tid)
    gone: dict = {}

    def fn(s):
        cur = spaces._todo(s, item)
        gone["files"] = [n for n in cur.get("files") or [] if n not in {k for k, _ in kept}]
        s["stage"][tid] = cur["stage"]
        s["order"] = [tid if x == item else x for x in s["order"]]
        if tid not in s["order"]:
            s["order"].append(tid)
        if kept:  # right after its ticket
            _left_over(cur, key, kept)
            s["order"] = [x for x in s["order"] if x != item]
            s["order"].insert(s["order"].index(tid) + 1, item)
        else:
            s["todos"].remove(cur)

    try:
        spaces.update(root, sp["id"], fn, by, f"Made the to-do {item} into the ticket {t.get('key') or tid}")
    except Refused as e:
        raise Refused(f"{e} The ticket {t.get('key') or tid} was made; the to-do {item} stays.") from None
    for name in gone.get("files") or []:
        spaces._drop_file(root, sp["id"], name)
    if kept:
        with contextlib.suppress(Exception):  # the helper reads it on its ticket
            why = "; ".join(f"{n} ({w})" for n, w in kept)
            tickets.log(root, tid, f"Not on this ticket, still on the space's to-do {item}: {why}"[:900], by)
    return tid, [n for n, _ in kept]


def kept_words(item: str, kept: list[str]) -> str:
    """ "" or what the person is told about files that stayed on the to-do."""
    if not kept:
        return ""
    return f" Not on the ticket, still on the to-do {item}: {', '.join(kept)}."


def send(root: Path, ref, item: str, by: str, *, model: str | None = None, agent: str | None = None) -> dict:
    """Send a helper off on a ticket or a to-do (d1, ...) of the space: a normal ticket run, so its steps,
    questions and evidence stay on its own ticket. A to-do becomes a ticket first. Returns
    {"ticket", "key", "made": bool, "kept": files that could not go on a made ticket, "start": runs.start's
    result}."""
    from orch import modelpick

    if model is not None and model not in modelpick.MODELS:
        raise Refused(f"The model is one of: {', '.join(modelpick.MODELS)}.")
    sp = spaces.resolve(root, ref)
    spaces._open(sp)
    item = str(item or "").strip()
    is_todo = bool(spaces.TODO_RE.match(item))
    with send_lock(root, sp["id"]):
        sp = spaces.load(root, sp["id"])  # again under the lock
        spaces._open(sp)
        if is_todo:
            spaces._todo(sp, item)  # it exists
        else:
            _not_taken(root, sp, _member(root, sp, item))
        _room(root, sp)
        made, kept = False, []
        if is_todo:
            (tid, kept), made = _todo_to_ticket(root, sp, item, by), True
        else:
            tid = _member(root, sp, item)["id"]
        key = _key(root, tid)
        try:
            r = runs.start(root, tid, by, model=model, agent=agent, addons_win=True)
        except runs.Busy as e:
            # it waits in line (a start at the workspace's limit, a start no person made): said as it is
            raise Refused(
                str(e) + (f" The to-do is now the ticket {key}.{kept_words(item, kept)}" if made else "")
            ) from None
        except Refused as e:
            if made:
                raise Refused(
                    f"{e} The to-do is now the ticket {key}; send it again later.{kept_words(item, kept)}"
                ) from None
            raise
    with contextlib.suppress(Exception):
        spaces.update(root, sp["id"], lambda s: None, by, f"Sent a helper off on {key}")
    return {"ticket": tid, "key": key, "made": made, "kept": kept, "start": r}


def hold(root: Path, ref, items: list[str], by: str, agent: str, *, claimant=None) -> dict:
    """The lead takes these tickets (through runs.claim, one lock per ticket) and renews every ticket it holds
    already: calling it is the lead's heartbeat. A ticket another helper works on is refused with its reason;
    the others are still taken. Returns {"held": [...], "renewed": [...], "lost": [...], "refused": [...]}."""
    sp = spaces.resolve(root, ref)
    spaces._open(sp)
    out: dict = {"held": [], "renewed": [], "lost": [], "refused": []}
    with send_lock(root, sp["id"]):
        sp = spaces.load(root, sp["id"])  # again under the lock: finished meanwhile
        spaces._open(sp)
        want = []
        for ref_t in items:  # every ticket is looked at before anything is renewed or taken
            try:
                t = _member(root, sp, ref_t)
                if t.get("status") == "review":
                    raise Refused(f"{spaces._key(t)} is in Review. Send it back for more work first.")
            except Refused as e:
                out["refused"].append({"ticket": str(ref_t), "why": str(e)})
                continue
            if t["id"] not in {x["id"] for x in want}:
                want.append(t)
        before = held_by_lead(root, sp["id"])
        for tid in before:
            (out["renewed"] if runs.lead_renew(root, tid, sp["id"]) else out["lost"]).append(_key(root, tid))
        want = [t for t in want if t["id"] not in before]
        h = helpers(root, sp["id"])
        if want and not h["lead"] and not h["session"]:
            _room(root, sp)  # the lead's first ticket takes its one place (a running session has it already)
        for t in want:
            k = spaces._key(t)
            try:
                _not_taken(root, sp, t)
                runs.claim(root, t["id"], by, agent, "oneshot", hand=True, claimant=claimant, lead=sp["id"])
            except runs.Busy:
                out["refused"].append({"ticket": k, "why": f"A helper already works on {k}."})
                continue
            except Refused as e:
                out["refused"].append({"ticket": k, "why": str(e)})
                continue
            out["held"].append(k)
    return out


def release(root: Path, ref, items: list[str], by: str) -> list[str]:
    """The lead lets these tickets go (none named: every ticket it holds, as when it stops). Only this space's
    lead's claims are touched. Returns the keys let go."""
    sp = spaces.resolve(root, ref)
    if items:
        ids = [spaces._member(root, sp, r)["id"] for r in items]
    else:
        ids = held_by_lead(root, sp["id"])
    out = []
    for tid in ids:
        if runs.lead_release(root, tid, sp["id"]):
            runs.settle(root, tid, by, say=False, ignore_input=True)
            out.append(_key(root, tid))
    return out


# ---- Run now (ORCH-4502, draft D): several at once, some after others, the rest when a place frees -------

MAX_RUN = 20
FREE_WORDS = "waits for a free helper"


def _has_room(root: Path, sp: dict) -> bool:
    try:
        _room(root, sp)
    except Refused:
        return False
    return True


def _line(sp: dict) -> list[dict]:
    return [x for x in sp.get("line") or [] if isinstance(x, dict)]


def _picked(agent: str | None) -> dict:
    """The tool a person picked, for runs.start and a line entry; nothing when none was."""
    return {"agent": agent} if agent else {}


def _entry(tid: str, by: str, model: str | None, agent: str | None) -> dict:
    """One place in the line. `agent` only when the person picked a tool: an older orch does not know it.
    The background pass starts it later with no helper tool around it, so who asked is settled here: asked for
    from inside a helper it is the helper's, whatever name came with it, and counts toward the daily limit."""
    if by.startswith("human:") and (tool := tickets.agent_tool()):
        by = f"agent:{tool}"  # as runs._pending_add_locked does for the workspace's own line
    return {
        "ticket": tid,
        "by": by,
        "model": model,
        **_picked(agent),
        "at": tickets.now(),
    }


def _put_in_line(root: Path, sid: str, entries: list[dict], by: str, *, say: bool = True) -> None:
    """Add tickets to the space's line (after the ones there; one already in it keeps its place).
    say=False: no line in the space's history (run_now says at its end which ones wait)."""
    if not entries:
        return

    def fn(s):
        have = {x["ticket"] for x in _line(s)}
        new = [e for e in entries if e["ticket"] not in have]
        if not new:
            return False
        if len(_line(s)) + len(new) > spaces.MAX_LINE:
            raise Refused(f"At most {spaces.MAX_LINE} tickets can wait for a free helper in one space.")
        s["line"] = _line(s) + new

    keys = ", ".join(_key(root, e["ticket"]) for e in entries)
    spaces.update(root, sid, fn, by, f"{keys} {FREE_WORDS}" if say else None)


def _drop_from_line(root: Path, sid: str, ids: set[str], by: str, text: str | None) -> list[str]:
    gone: list[str] = []

    def fn(s):
        keep = [x for x in _line(s) if x["ticket"] not in ids]
        if len(keep) == len(_line(s)):
            return False
        gone.extend(x["ticket"] for x in _line(s) if x["ticket"] in ids)
        if keep:
            s["line"] = keep
        else:
            s.pop("line", None)

    spaces.update(root, sid, fn, by, text)
    return gone


def _parse_items(sp: dict, items) -> list[dict]:
    """[{"item", "after"}] checked for shape: 1 to MAX_RUN, each once, every after another item of the same
    call, no loop. The items themselves are checked under the lock."""
    if not isinstance(items, list) or not items:
        raise Refused("Name at least one to-do or ticket to run.")
    if len(items) > MAX_RUN:
        raise Refused(f"Run at most {MAX_RUN} at once.")
    out, seen = [], set()
    for x in items:
        item = str((x or {}).get("item") or "").strip()
        after = (x or {}).get("after")
        after = str(after).strip() if after not in (None, "") else None
        if not item:
            raise Refused("Name each to-do or ticket to run.")
        if item.casefold() in seen:
            raise Refused(f"{item} is named twice.")
        seen.add(item.casefold())
        out.append({"item": item, "after": after})
    names = {x["item"].casefold(): x for x in out}
    for x in out:
        if x["after"] is None:
            continue
        if x["after"].casefold() == x["item"].casefold():
            raise Refused(f"{x['item']} cannot run after itself.")
        if x["after"].casefold() not in names:
            raise Refused(
                f"{x['item']} should run after {x['after']}, but {x['after']} is not one of the ones to run."
            )
        cur, steps = x, 0
        while cur["after"] is not None and steps <= len(out):
            cur, steps = names[cur["after"].casefold()], steps + 1
        if steps > len(out):
            raise Refused(f"{x['item']} and the ones it runs after wait on each other: nothing would start.")
    return out


def _check_item(root: Path, sp: dict, item: str) -> dict:
    """Refused when the item cannot be run now. Returns {"todo": id} or {"ticket": ticket}."""
    if spaces.TODO_RE.match(item):
        d = spaces._todo(sp, item)
        if d["done"]:
            raise Refused(f"The to-do {item} is ticked off.")
        return {"todo": item}
    t = _member(root, sp, item)
    k = spaces._key(t)
    if t.get("status") == "review":
        raise Refused(f"{k} is in Review. Send it back for more work first.")
    if t.get("status") == "waiting":
        raise Refused(f"{k} waits already ({t.get('waiting_on', {}).get('kind') or 'on something'}).")
    if t["id"] in {x["ticket"] for x in _line(sp)}:
        raise Refused(f"{k} {FREE_WORDS} already.")
    _not_taken(root, sp, t)
    return {"ticket": t}


def run_now(root: Path, ref, items, by: str, *, model: str | None = None, agent: str | None = None) -> dict:
    """Run several to-dos or tickets of a space at once (the Space page's Run now, ORCH-4502). Every item is
    checked first: one that cannot run refuses the whole call and nothing changes. Then each to-do becomes a
    ticket; one with an "after" waits until that one is finished (Review or Done: the start-when wait, woken
    by the background pass); the others start while the space has room and the rest wait for a free helper
    (the space's line, started by start_line). A start that fails on the way leaves that one in the line too.
    Every one that does not wait for another is on the line before the first start and leaves it after its
    own: a call stopped on the way (the dashboard's time limit) leaves no ticket behind that nothing starts.
    Returns {"items": [{"item", "ticket", "key", "made", "state": started|line|after, "after"?, "why"?}]}."""
    from orch import modelpick, startwhen

    if model is not None and model not in modelpick.MODELS:
        raise Refused(f"The model is one of: {', '.join(modelpick.MODELS)}.")
    sp = spaces.resolve(root, ref)
    spaces._open(sp)
    want = _parse_items(sp, items)
    with send_lock(root, sp["id"]):
        sp = spaces.load(root, sp["id"])  # again under the lock
        spaces._open(sp)
        found = {}
        for x in want:  # check everything before anything changes
            try:
                found[x["item"]] = _check_item(root, sp, x["item"])
            except Refused as e:
                raise Refused(f"Nothing started: {e}") from None
        if len(_line(sp)) + len(want) > spaces.MAX_LINE:  # the most that could still go on the line
            raise Refused(
                f"Nothing started: at most {spaces.MAX_LINE} tickets can wait for a free helper in one space."
            )
        tids: dict[str, str] = {}
        left: dict[str, list[str]] = {}
        for x in want:
            f = found[x["item"]]
            if "todo" in f:
                tid, left[x["item"].casefold()] = _todo_to_ticket(root, sp, f["todo"], by)
                tids[x["item"].casefold()] = tid
            else:
                tids[x["item"].casefold()] = f["ticket"]["id"]
            if x["after"] is None:
                entry = _entry(tids[x["item"].casefold()], by, model, agent)
                _put_in_line(root, sp["id"], [entry], by, say=False)
        sp = spaces.load(root, sp["id"])
        waits: list[str] = []  # the keys that stay on the line, for the history

        rows: dict[str, dict] = {}
        # the waits first: they take no time, a start does
        for x in sorted(want, key=lambda x: x["after"] is None):
            tid = tids[x["item"].casefold()]
            row = rows[x["item"]] = {
                "item": x["item"],
                "ticket": tid,
                "key": _key(root, tid),
                "made": "todo" in found[x["item"]],
            }
            if left.get(x["item"].casefold()):
                row["kept"] = left[x["item"].casefold()]
            if x["after"] is not None:
                other = tids[x["after"].casefold()]
                okey = _key(root, other)
                try:
                    startwhen.check(root, tid, okey, startwhen.DEFAULT)
                    tickets.wait(root, tid, None, f"ticket:{okey}", by, event=startwhen.DEFAULT, agent=agent)
                    row.update(state="after", after=okey)
                    if model:  # the person's model for it, kept on the ticket for the start after the wait
                        with contextlib.suppress(Refused):
                            tickets.set_model(root, tid, model, by)
                except Refused as e:  # cannot happen for a fresh chain; said in its row, never half silent
                    row.update(state="line", why=str(e))
                    _put_in_line(root, sp["id"], [_entry(tid, by, model, agent)], by, say=False)
                    waits.append(row["key"])
                continue
            if not _has_room(root, sp):
                row.update(state="line")
                waits.append(row["key"])
                continue
            try:
                runs.start(root, tid, by, model=model, agent=agent, addons_win=True)
                row.update(state="started")
            except runs.Busy as e:  # the workspace's own line has it now; it starts from there
                row.update(state="line", why=str(e))
            except Refused as e:  # it keeps its place in the space's line
                row.update(state="line", why=str(e))
                waits.append(row["key"])
                continue
            _drop_from_line(root, sp["id"], {tid}, by, None)
        out = [rows[x["item"]] for x in want]
        if waits:
            spaces.update(root, sp["id"], lambda s: None, by, f"{', '.join(waits)} {FREE_WORDS}")
    started = [r["key"] for r in out if r["state"] == "started"]
    with contextlib.suppress(Exception):
        if started:
            spaces.update(root, sp["id"], lambda s: None, by, f"Run now: started {', '.join(started)}")
    return {"space": sp["id"], "items": out}


def start_line(root: Path, sid: str | None = None) -> list[dict]:
    """Start the tickets waiting for a free helper while their space has room, first in line first. A ticket
    that is closed, out of the space, already taken or waiting on something leaves the line. Called by the
    background pass once a minute (no AI call). Returns [{"space", "ticket", "key", "done": bool, "why"?}]."""
    out: list[dict] = []
    spaces_ = [spaces.load(root, sid)] if sid else spaces.list_all(root, include_finished=False)
    for sp in spaces_:
        if not _line(sp) or sp.get("finished_at"):
            continue
        try:
            with send_lock(root, sp["id"]):
                _start_line_locked(root, sp["id"], out)
        except LockBusy:
            continue  # a send runs now: the next pass looks again
        except Exception:  # noqa: BLE001 - one space's trouble never stops the others; the next pass retries
            continue
    return out


def _start_line_locked(root: Path, sid: str, out: list[dict]) -> None:
    """Under the space's send lock. Each entry leaves the line (saved) BEFORE its start, so a failed save can
    never start it twice; a start that fails is written on the ticket and in the space's history."""
    sp = spaces.load(root, sid)
    stale: set[str] = set()
    for e in _line(sp):
        tid = e["ticket"]
        try:
            t = tickets.load(root, tid)
        except Exception:  # noqa: BLE001 - a ticket that is gone leaves the line
            stale.add(tid)
            continue
        rec = runs.read(root, tid)
        if (
            t.get("space") != sid
            or t.get("status") in tickets.CLOSED
            or t.get("status") in ("review", "waiting")
            or runs.snapshot(root, rec=rec).held
        ):
            stale.add(tid)  # finished, moved, waiting on something else, or someone works on it already
            continue
        if not _has_room(root, sp):
            break
        key = _key(root, tid)
        _drop_from_line(root, sid, stale | {tid}, "agent:automation", None)
        stale = set()
        try:
            runs.start(root, tid, e["by"], model=e.get("model"), agent=e.get("agent"), addons_win=True)
            out.append({"space": sid, "ticket": tid, "key": key, "done": True})
            line = f"Run now: started {key}, a helper was free"
        except runs.Busy as ex:  # the workspace's own line has it now and starts it from there
            out.append({"space": sid, "ticket": tid, "key": key, "done": False, "why": str(ex)})
            line = f"Run now: {key} waits for a free helper of the workspace"
        except Exception as ex:  # noqa: BLE001 - said where the person looks; Start on the ticket tries again
            out.append({"space": sid, "ticket": tid, "key": key, "done": False, "why": str(ex)})
            line = f"Run now: {key} could not start ({str(ex)[:150]})"
            with contextlib.suppress(Exception):
                tickets.log(root, tid, f"Could not start it for Run now: {ex}", e["by"])
        with contextlib.suppress(Exception):
            spaces.update(root, sid, lambda s: None, "agent:automation", line)
    if stale:
        _drop_from_line(root, sid, stale, "agent:automation", None)


def start_woken(root: Path, tid: str, by: str, w: dict, priority: str = "normal") -> str:
    """The start after a wait fired (the watcher's pass, an event from another workspace; ORCH-4850) or an
    add-on's wake (ORCH-6171): within the space's helper limit, on the tool kept with the wait.
    Returns how it went, for the history line."""
    agent = w.get("agent") if isinstance(w.get("agent"), str) else None
    if not (may := startrule.ask("woken", None)):
        return f"it could not start: {may.why}"
    try:
        got = start_or_line(root, tid, by, agent)
        if got == "line":
            return f"it {FREE_WORDS} of its space"
        if got == "started":
            return "a helper of its space"
        more = {} if priority == "normal" else {"priority": priority}
        return f"run {runs.start(root, tid, by, **_picked(agent), **more)['run']}"
    except runs.Busy:
        return "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        return f"it could not start: {e}"


def start_or_line(root: Path, tid: str, by: str, agent: str | None = None) -> str:
    """A ticket of a space whose after-wait was just cleared (tend's wake): start it when its space has room,
    else it waits for a free helper of the space. Returns "started", "line" or "free" (no open space: the
    caller starts it as before). runs.start's Busy and Refused go to the caller."""
    t = tickets.load(root, tid)
    sid = t.get("space")
    if not sid:
        return "free"
    try:
        sp = spaces.load(root, sid)
    except Refused:
        return "free"
    if sp.get("finished_at"):
        return "free"
    entry = [_entry(tid, by, None, agent)]
    try:
        with send_lock(root, sid):
            sp = spaces.load(root, sid)
            if _has_room(root, sp):
                runs.start(
                    root, tid, by, **_picked(agent)
                )  # under the lock: no other start of the space takes the place
                return "started"
            _put_in_line(root, sid, entry, by)
            return "line"
    except (
        LockBusy
    ):  # a send runs now: wait for a free helper (the line saves under the space file's own lock)
        _put_in_line(root, sid, entry, by)
        return "line"


def take_out(root: Path, ref, item: str, by: str) -> dict:
    """Take a ticket out of Run now before it starts: off the space's line, or its after-wait cleared (it is
    back in To do, in its stage). Tickets that wait for this one are taken out too. A helper already working
    is stopped with Stop, not here. Returns {"taken": [keys], "waits": {key: words}}: a taken ticket that
    still waits for something else (a time, a pull request: `orch wait --also`) starts when that is there."""
    from orch import startwhen

    sp = spaces.resolve(root, ref)
    t = _member(root, sp, item)
    taken: list[str] = []
    waits: dict[str, str] = {}
    with send_lock(root, sp["id"]):
        sp = spaces.load(root, sp["id"])
        todo = [t["id"]]
        seen: set[str] = set()
        while todo:
            cur = todo.pop()
            if cur in seen:
                continue
            seen.add(cur)
            ct = tickets.load(root, cur)
            hit = False
            if cur in {x["ticket"] for x in _line(sp)}:
                _drop_from_line(root, sp["id"], {cur}, by, f"Took {_key(root, cur)} out of Run now")
                hit = True
            refs = {str(w.get("ref") or "").casefold() for w in spaces.ticket_waits(ct)}
            if cur != t["id"]:  # one that waits for a ticket taken out: only that wait goes
                refs = {r for r in refs if (startwhen._load(root, r) or {}).get("id") in seen}
            for ref in refs:
                tickets.wait(root, cur, None, f"ticket:{ref}", by, clear=True)  # its other waits stay
                hit = True
            if hit:
                key = _key(root, cur)
                taken.append(key)
                if more := tickets.active_waits(tickets.load(root, cur)):
                    waits[key] = " and ".join(tickets.wait_words(w, root) for w in more)
                for o in spaces.tickets_of(root, sp["id"]):  # the ones that wait for this one go too
                    for ow in spaces.ticket_waits(o):
                        other = startwhen._load(root, str(ow.get("ref") or ""))
                        if other and other["id"] == cur:
                            todo.append(o["id"])
    if not taken:
        raise Refused(f"{spaces._key(t)} does not wait in Run now.")
    return {"taken": taken, "waits": waits}

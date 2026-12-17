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
from pathlib import Path

from orch import config, runs, spaces, statefile, tickets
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
        r["ticket"] for r in runs_live.records(root) if runs.lead_of(r) == sid and runs.state(r) != "dead"
    ]


def helpers(root: Path, sid: str) -> dict:
    """{"lead": tickets the lead holds, "session": the lead's own session runs, "sent": tickets a helper of
    its own works on, "count": places}. The lead is one place, its session and however many tickets it holds
    together (ORCH-4337); a claim past its lease still counts until run tend frees it."""
    from orch import runs_live

    mine = {t["id"] for t in spaces.tickets_of(root, sid)}
    lead, sent, session = [], [], False
    for r in runs_live.records(root):
        if runs.state(r) == "dead":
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
    if not rec or runs.state(rec) == "dead":
        return
    k = spaces._key(t)
    if runs.lead_of(rec):
        raise Refused(
            f"The lead helper of {sp['name']} holds {k}. Let it go first: orch space release {sp['id']} {k}"
        )
    if runs.state(rec) == "maybe-stale":
        raise Refused(
            f"{k} still has a helper's claim that has been quiet for a while. "
            f"Look at it with: orch run status {k}"
        )
    raise Refused(f'A helper already works on {k}. Give it more work with: orch run send {k} "<text>"')


def _todo_to_ticket(root: Path, sp: dict, item: str, by: str) -> str:
    """A to-do becomes a ticket of the space in its place (same stage and spot, its files attached); the
    to-do goes. Returns the ticket id."""
    d = spaces._todo(sp, item)
    if d["done"]:
        raise Refused(
            f"The to-do {item} is ticked off. Open it again first: orch space done {sp['id']} {item} --undo"
        )
    t = tickets.create(root, d["text"][:200], by, space=sp["id"])
    tid = t["id"]
    for name in d.get("files") or []:
        f = spaces._file(root, sp["id"], name)
        if f is None or not f.is_file():
            continue
        with contextlib.suppress(Refused, OSError):
            tickets.attach(root, tid, name, f.read_bytes(), by, originals=True)
    gone: dict = {}

    def fn(s):
        cur = spaces._todo(s, item)
        gone.update(cur)
        s["todos"].remove(cur)
        s["stage"][tid] = cur["stage"]
        s["order"] = [tid if x == item else x for x in s["order"]]
        if tid not in s["order"]:
            s["order"].append(tid)

    try:
        spaces.update(root, sp["id"], fn, by, f"Made the to-do {item} into the ticket {t.get('key') or tid}")
    except Refused as e:
        raise Refused(f"{e} The ticket {t.get('key') or tid} was made; the to-do {item} stays.") from None
    for name in gone.get("files") or []:
        spaces._drop_file(root, sp["id"], name)
    return tid


def send(root: Path, ref, item: str, by: str, *, model: str | None = None, agent: str | None = None) -> dict:
    """Send a helper off on a ticket or a to-do (d1, ...) of the space: a normal ticket run, so its steps,
    questions and evidence stay on its own ticket. A to-do becomes a ticket first. Returns
    {"ticket", "key", "made": bool, "start": runs.start's result}."""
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
        made = False
        if is_todo:
            tid, made = _todo_to_ticket(root, sp, item, by), True
        else:
            tid = _member(root, sp, item)["id"]
        key = _key(root, tid)
        try:
            r = runs.start(root, tid, by, model=model, agent=agent, addons_win=True)
        except runs.Busy as e:
            # it waits in line (a start at the workspace's limit, a start no person made): said as it is
            raise Refused(str(e) + (f" The to-do is now the ticket {key}." if made else "")) from None
        except Refused as e:
            if made:
                raise Refused(f"{e} The to-do is now the ticket {key}; send it again later.") from None
            raise
    with contextlib.suppress(Exception):
        spaces.update(root, sp["id"], lambda s: None, by, f"Sent a helper off on {key}")
    return {"ticket": tid, "key": key, "made": made, "start": r}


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

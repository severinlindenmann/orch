"""ORCH-6255: the one pass that starts helpers for what they still have to read.

Core keeps the one list (`orch run to-read`, orch.toread): a person's words, a workspace's text or task, a webhook
call, a phone ticket, an answer. Per ticket this pass asks core's one rule (startrule) for each entry, with the facts
it always looked at, and starts ONE helper for all of them. What became of it is said to core (`--mark`), so an entry
is never started for twice. `began` is written before the start: a stop in between is seen and tried again.

Invariants: only this host starts runs for input, the run wrapper never does; core lists only a person's own words
(never an agent's) and what a person or a pair's rule let in.

`old_marks` and `_keep_old_marks` are for one release: the marks an older automation kept in its own state are taken
over, and still written, so a workspace that goes back a version starts nothing twice."""

from __future__ import annotations

from datetime import datetime, timedelta

from orch import startrule

from . import orchcli, startwaits
from .cron import parse
from .runner import file_lock, load_state, sdir, update_state

LOCK_WAIT = 200  # seconds: longer than a start may take (orchcli.RUN_START_TIMEOUT)
TRIES = 3  # core's toread.TRIES, for the words on the ticket
REASON = {  # what the ticket's "Automation started a helper (...)" says, the first that applies
    "phone_ticket": "a text from your phone",
    "phone_text": "a text from the phone",
    "queued": "input was waiting for it",
    "relay_answer": "an answer that came by relay",
    "peer_task": "a task from another workspace",
    # ORCH-5126, ORCH-5760: no reason holds an id: a page takes ids out of a line, which left "(…, )"
    "peer_text": "a message from another workspace",
    "webhook": "a webhook call",
    "webhook_released": "a webhook call you released",
}
NOTED = ("webhook", "webhook_released", "peer_task")  # core wrote their words on the ticket
ONCE = (*NOTED, "relay_answer", "phone_ticket")  # core's toread.ONCE
PERSON = ("queued", "phone_text")
CLOSED_WHILE_OFF = "read or closed while the automation was switched off"
OLD, OLD_SEEN = ("queued_started", "queued_held", "queued_tries"), "queued_seen"


def run(s, now: datetime, skip: list[str], relay: bool = False, chat_only: bool = False) -> list[str]:
    """One look at the list; returns the tickets a helper was started for. s: the Scheduler. relay: also what other
    workspaces and webhooks brought (asked for only while the relay add-on is on). chat_only: the Chat alone, at once
    after a text (ORCH-6110)."""
    if not chat_only:
        _old_phone_tickets(s, now)
    seen = s._read_mark()  # before the question: what arrives meanwhile changes it
    if not relay and not chat_only and s._nothing_to_read == seen:
        return []  # nothing waited and no file changed since (ORCH-5741)
    rows = orchcli.call(s.root, "run", "to-read", *(["--relay"] if relay else []), by=False)
    if not isinstance(rows, list):
        return []  # could not find out: next pass
    if not chat_only:
        s._nothing_to_read = seen if not rows and not startwaits.unread(s.root) else None
    chats = {t["id"]: t for t in s.chat_stub()} if rows or chat_only else {}
    known = {} if chat_only or not rows else {t["id"]: t for t in s.rows()}
    # the Chat first: a person waits there
    rows = sorted(
        (r for r in rows if isinstance(r, dict) and orchcli.ID_RE.match(str(r.get("ticket")))),
        key=lambda r: r["ticket"] not in chats,
    )
    old = load_state(s.root) if rows else {}
    started: list[str] = []
    for r in rows:
        tid = r["ticket"]
        if tid in skip or tid in started or (chat_only and tid not in chats):
            continue
        with file_lock(sdir(s.root) / f"queued-{tid}.lock", wait=LOCK_WAIT) as got:
            if got and _one(s, r, chats.get(tid) or known.get(tid), old.get(tid) or {}, now):
                started.append(tid)
    return started


def _may(s, i: dict, t: dict | None, tid: str, running: bool):
    """The rule's answer for one entry, with the facts its kind looks at. t: None for a ticket in no list."""
    from .loop import phone_inputs, switched_on

    kind = i["kind"]
    status = None
    if kind == "queued":
        w = (t or {}).get("waiting_on") or {}
        status = t is not None and (
            t.get("status") == "ready"
            # a person answered one of several open questions: the ticket keeps waiting (on the next one),
            # but the answer still resumes the agent (it is queued and no run exists to read it)
            or (t.get("status") == "waiting" and w.get("kind") == "question")
            or i["id"] in phone_inputs(t)
        )
    sender = True  # asked when it was put on the list (an allowed task, an answer that was applied)
    if kind == "phone_ticket":
        if not startrule.ask(kind, t, sender=True):
            return startrule.Answer(False, startrule.STATUS)  # not open: it stays on the list
        marked = ((t.get("ext") or {}).get("automation") or {}).get("phone_started")
        if marked and not i.get("began"):
            return startrule.Answer(False, startrule.NEVER)  # an older automation started it
        # began first: a stop from here on is seen, and the person is asked again before the next try
        if i["id"] not in mark(s, tid, [i], "began")["ids"]:
            return None
        i["marked"] = True
        if not marked and not orchcli.set_ext(s.root, t, phone_started=True):
            return None  # the ticket changed: look again next pass
        sender = lambda: s._phone_person_may(tid)
    return startrule.ask(kind, t, status=status, switch=switched_on(t), running=running, sender=sender)


def _one(s, r: dict, t: dict | None, mine: dict, now: datetime) -> bool:
    """One ticket: ask for each entry, start one helper for all that may. True: a run started."""
    tid = r["ticket"]
    items = [i for i in r.get("items") or [] if isinstance(i, dict) and i.get("kind") in REASON]
    items = old_marks(s, tid, items, mine)
    if r.get("running"):  # no start for a phone's text now: the rule for words that wait, once that run ended
        mark(s, tid, [i for i in items if i["kind"] == "phone_text"], "queued")
    if r.get("prepare") is True:
        return False  # ORCH-6226: a run that only prepares the ticket reads no input: after it
    peers = [i for i in items if i["kind"] not in PERSON]
    on = t or (orchcli.ticket(s.root, tid) or {"id": tid} if peers else None)
    if r.get("running"):
        # the helper there reads it as its input; a person's words are looked at again when it ended
        _held_up(s, tid, peers, on)
        if any(i["kind"] == "phone_ticket" for i in peers) and on.get("status"):
            orchcli.set_ext(s.root, on, phone_started=True)
        mark(s, tid, [i for i in peers if not _switched_off(i, on)], "reading", run=r.get("run") or None)
        return False
    ok = []
    for i in items:
        if i.get("off") and (on or {}).get("status") not in startrule.OPEN:
            mark(s, tid, [i], "no", why=CLOSED_WHILE_OFF)
            continue
        may = _may(s, i, t if i["kind"] in PERSON else on, tid, False)
        if may is None:
            continue
        if may:
            ok.append(i)
        elif i["kind"] != "phone_ticket" and i["kind"] in ONCE and may.code == startrule.STATUS:
            mark(s, tid, [i], "no", why=may.why)  # closed since: opened again, no old call starts a helper
        elif i["kind"] == "phone_ticket" and may.code != startrule.STATUS:
            if may.code == startrule.SENDER:
                line = f"No helper started: {may.why}. Someone who may start work can start it."
                orchcli.log(s.root, tid, line)
            mark(s, tid, [i], "no", why=may.why)
    _held_up(s, tid, items, on)
    if not ok:
        return False
    # read or taken meanwhile: not again
    ids = mark(s, tid, [i for i in ok if not i.get("marked")], "began")["ids"]
    ok = [i for i in ok if i.get("marked") or i["id"] in ids]
    if not ok:
        return False
    first = min(ok, key=lambda i: list(REASON).index(i["kind"]))
    phone = any(i.get("phone") or i["kind"] == "phone_ticket" for i in ok)
    why = "an answer from the phone" if first["kind"] == "relay_answer" and phone else REASON[first["kind"]]
    noted = all(i.get("noted") and i["kind"] in NOTED for i in ok)
    res = s.start_run(tid, why, now, noted=noted, phone=phone)
    if res == "started" or (res == "pending" and s.last_start.get("line")):
        mark(s, tid, ok, "taken", run=s.last_start.get("run"))
    elif (
        res == "pending"
    ):  # a run holds the ticket after all: it reads the input, else it waits again after it
        mark(s, tid, ok, "held", run=s.last_start.get("run"))
    else:
        why = str(s.last_start.get("reason") or "the helper could not be started")
        if mark(s, tid, ok, "failed", why=why)["spent"]:  # said exactly once
            orchcli.log(
                s.root,
                tid,
                f"Input waiting on this ticket could not start a helper after {TRIES} tries. It stays queued.",
            )
            s.fail(tid, f"the helper could not be started for the waiting input ({TRIES} tries)")
    if res == "started":
        s.pinged(tid, now)
    return res == "started"


def _switched_off(i: dict, t: dict | None) -> bool:
    from .loop import switched_on

    return i["kind"] == "peer_text" and not switched_on(t)


def _held_up(s, tid: str, items: list[dict], t: dict | None) -> None:
    """ORCH-6226: a workspace's text on a ticket that is switched off here waits for the switch, and says so."""
    mark(s, tid, [i for i in items if _switched_off(i, t) and not i.get("off")], "off")


def mark(s, tid: str, items: list[dict], state: str, run: str | None = None, why: str | None = None) -> dict:
    none: dict = {"ids": [], "spent": []}
    if not items:
        return none
    args = ["run", "to-read", "--mark", tid, "--ids", ",".join(i["id"] for i in items), "--as", state]
    args += ["--run", run] if run else []
    args += ["--why", why[:200]] if why else []
    res = orchcli.call(s.root, *args, by=False)
    if not isinstance(res, dict) or not isinstance(res.get("ids"), list):
        return none  # core did not take it: nothing is started on that
    _keep_old_marks(s, tid, [i for i in items if i["kind"] in PERSON], state, res)
    return {**none, **res}


def take(
    s, kind: str, mid: str, tid: str | None = None, note: str = "", also=(), phone: bool = False
) -> str | None:
    """`orch run to-read --take`: onto the list, and only then handled where it came from. The ticket, or None."""
    args = ["run", "to-read", "--take", mid, "--kind", kind, *(["--ticket", tid] if tid else [])]
    args += [x for m in also for x in ("--also", m)] + (["--phone"] if phone else [])
    res = orchcli.call(s.root, *args, by=False, stdin=note)
    got = res.get("ticket") if isinstance(res, dict) else None
    return got if isinstance(got, str) and orchcli.ID_RE.match(got) else None


# -- the marks of an older automation, for one release ------------------------------------------------


def _old_phone_tickets(s, now: datetime) -> None:
    """SA-01 a: a ticket a phone text made under an older orch (ext.relay.origin = phone, no mark, not a day old)
    goes on the list. Core puts the newer ones there itself; the same message is never two entries."""
    for t in s.rows():
        relay = (t.get("ext") or {}).get("relay") or {}
        if relay.get("origin") != "phone":
            continue
        made = parse(t.get("created_at"))
        if ((t.get("ext") or {}).get("automation") or {}).get("phone_started") or made is None:
            continue
        if now - made > timedelta(days=1) or not startrule.ask("phone_ticket", t, sender=True):
            continue
        mid = str(relay.get("message") or "m_" + t["id"][2:])
        if not startwaits.listed(s.root, t["id"], mid):
            take(s, "phone_ticket", mid, t["id"])


def _strings(v) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def old_marks(s, tid: str, items: list[dict], mine: dict) -> list[dict]:
    """An older automation noted in its own state which waiting words it had started a helper for: core hears it
    once, and those that need no start any more leave the list. Marks this version wrote itself say nothing."""
    now = {k: mine.get(k) for k in OLD}
    if not any(now.values()) or mine.get(OLD_SEEN) == now:
        return items
    held, done = _strings(mine.get("queued_held")), _strings(mine.get("queued_started"))
    tries = mine.get("queued_tries") if isinstance(mine.get("queued_tries"), dict) else {}
    # held: that run is over (core lists a person's words only then), so they may start one again
    out = [i for i in items if i["kind"] in PERSON and i["id"] in done and i["id"] not in held]
    out += [i for i in items if i not in out and isinstance(n := tries.get(i["id"]), int) and n >= TRIES]
    if out:
        mark(s, tid, out, "taken")
    else:
        update_state(s.root, tid, **{OLD_SEEN: now})
    return [i for i in items if i not in out]


def _keep_old_marks(s, tid: str, items: list[dict], state: str, res: dict) -> None:
    """What an older automation would look at before it starts a helper for the same words again."""
    if not items or state not in ("began", "taken", "held", "failed"):
        return
    mine = load_state(s.root).get(tid) or {}
    ids = [i["id"] for i in items]
    done = [i for i in _strings(mine.get("queued_started")) if i not in ids]
    held = [i for i in _strings(mine.get("queued_held")) if i not in ids]
    tries = dict(mine["queued_tries"]) if isinstance(mine.get("queued_tries"), dict) else {}
    if state != "failed":
        done += ids
    if state == "held":
        held += ids
    for i in ids if state == "failed" else []:
        tries[i] = int(tries.get(i) or 0) + 1
    new = {
        "queued_started": done[-50:],
        "queued_held": held[-50:],
        "queued_tries": dict(list(tries.items())[-50:]),
    }
    update_state(s.root, tid, **new, **{OLD_SEEN: new})

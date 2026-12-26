"""Triage by rule (`orch triage`, ORCH-4983): a program tidies the ticket list, no AI call.

Three rules act by themselves. Each writes a "Triage: ..." line on the ticket and can be undone (`orch triage
--undo`); none closes or drops a ticket:
- merge_left   To do, and the only open step is the Reviewer's "pull request #N is not merged yet" while that
               pull request is green or in the merge queue: the ticket waits for the pull request.
- steps_done   To do or Waiting, every step ticked, every pull request merged, no open question: Review.
- wait_passed  a wait whose day has passed: back to To do.

Four cases need a person and end on ONE card (never one per ticket), one line each with its own answers:
- waits_backlog  waits for a ticket nobody started
- parent_closed  its parent is closed
- look_alike     two titles look alike
- stale          no change for STALE_DAYS days in Backlog, To do or Waiting

An answer that changes nothing (Leave, Keep, Different) and an undone move are remembered in
`.orch/run/triage.json`, so the next night does not ask or do it again until something changes. No second card
while one is open. Left alone always: a ticket a helper works on, one that repeats or stays open for good, one
with an open question. Every state is read from the tickets (a pull request's word on its link, kept by the
add-on that reads GitHub); nothing here calls GitHub.
"""

from __future__ import annotations

import contextlib
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import addons, brake, devexpert, mergequeue, proofcheck, reviewer, runs, tickets, triage
from orch.errors import Refused

BY = triage.BY
KIND = "triage:pick"
CARD_TITLE = "Triage: your picks"
LINES_MAX = 12  # as many lines as one card shows; the rest come on the next card
PARK_DAYS = 30
NIGHT_HOUR = 2  # the night's pass runs at the first chance after 02:00 (a laptop may sleep all night)
LEFT_MAX = 3000
MOVES_MAX = 200
GREEN = "ready to merge"  # a pull request link's words (the reference provider's statuses)
RED = ("checks failed", "conflict")
RULES = ("merge_left", "steps_done", "wait_passed")
CASES = ("waits_backlog", "parent_closed", "look_alike", "stale")
_ERRORS = (Refused, OSError, ValueError, KeyError)

_HEAD = reviewer._VERDICT_HEAD
_NOT_MERGED = re.compile(r"(?:work is missing: )?pull request #(\d+) is not merged yet")


# ---------------------------------------------------------------- what the rules see


def _open_steps(t: dict) -> list[dict]:
    return [
        c
        for c in t.get("checklist") or []
        if isinstance(c, dict) and not c.get("done") and not c.get("wont_do")
    ]


def _merge_step(t: dict) -> str | None:
    """The number N when the ticket's only open step is the Reviewer's "pull request #N is not merged yet"."""
    steps = _open_steps(t)
    text = " ".join(str(steps[0].get("text") or "").split()) if len(steps) == 1 else ""
    if not _HEAD.match(text):
        return None
    why = _HEAD.sub("", text).removesuffix(reviewer._VERDICT_TAIL).strip().rstrip(".")
    m = _NOT_MERGED.fullmatch(why)
    return m.group(1) if m else None


def _pulls(t: dict) -> dict[str, str]:
    """{pull request address: its word on the ticket's link} ("" when nothing read it yet)."""
    out = {}
    for r in t.get("refs") or []:
        u = r.get("url") if isinstance(r, dict) else None
        if isinstance(u, str) and (m := tickets.PR_WAIT_URL.match(u.strip())):
            out[m.group(0)] = str(r.get("status") or "")
    return out


def _untouched(t: dict) -> bool:
    """Tickets no rule and no card touches: one that repeats, stays open for good, or asks a person."""
    return addons.scheduled_by_addon(t) or tickets.kept_open(t) or triage._asks(t)


def _title(t: dict) -> str:
    s = triage._flat(t.get("title"), 90)
    return s if len(s) <= 60 else s[:59].rstrip() + "…"


def _named(t: dict) -> str:
    return f"{triage._name(t)} {_title(t)}"


def _rule_for(root: Path, t: dict, at: datetime, every: list[dict], queue: mergequeue.Queue) -> dict | None:
    """The one safe rule that fits this ticket now, or None: {rule, key, line, ...}."""
    status, w = t.get("status"), t.get("waiting_on")
    if status not in ("ready", "waiting") or _untouched(t):
        return None
    if status == "waiting" and w is not None and not tickets.plain_wait(w):
        return None  # sub-tickets, a sign-in, a start that is held: they end by themselves
    pulls = _pulls(t)
    done, total = tickets.checks_done(t)
    if (
        total
        and done == total
        and any(c.get("done") for c in t["checklist"])
        and all(s == "merged" for s in pulls.values())
        and not tickets.children_counts(every, t["id"]).get("open")
    ):
        merged = " and its pull request is merged" if len(pulls) == 1 else ""
        merged = " and its pull requests are merged" if len(pulls) > 1 else merged
        return {
            "rule": "steps_done",
            "sig": str(total),
            "line": f"every step is done{merged}, so it is in Review.",
        }
    if status == "ready" and (n := _merge_step(t)):
        urls = [u for u in pulls if u.rsplit("/", 1)[1] == n]
        if len(urls) == 1 and pulls[urls[0]] not in (*RED, *tickets.PR_FINAL):
            queued = pulls[urls[0]] != GREEN and urls[0].lower() in queue.waiting
            if queued or pulls[urls[0]] == GREEN:
                return {
                    "rule": "merge_left",
                    "sig": urls[0],
                    "url": urls[0],
                    "line": f"only the merge of pull request #{n} is left, so it waits for that.",
                }
    if status == "waiting":
        for x in tickets.active_waits(t):
            until = triage._parse(x.get("until")) if x.get("kind") == "time" else None
            if until and until <= at:
                return {
                    "rule": "wait_passed",
                    "sig": str(x["until"]),
                    "wait": x,
                    "line": "the day it waited for has passed, so it is back in To do.",
                }
    return None


def _cases(root: Path, rows: list[dict], every: list[dict], at: datetime, left: dict) -> list[dict]:
    """The lines for the card: [{case, sigs, line, answers, ...}]. A ticket is on one line at most. The last
    answer of every line changes nothing (picks_of and after_answer build on that)."""
    by_ref = {str(k).upper(): t for t in every for k in (t.get("id"), t.get("key")) if k}
    out: list[dict] = []
    used: set[str] = set()

    def fresh(case: str, *parts) -> str | None:
        sig = ":".join([case, *map(str, parts)])
        return None if sig in left else sig

    blocked: dict[str, list[tuple[dict, str]]] = {}
    for t in rows:
        ws = tickets.active_waits(t)
        others = [
            by_ref.get(str(w.get("ref") or "").upper())
            for w in ws
            if w.get("kind") == "ticket" and not w.get("workspace")
        ]
        if ws and len(others) == len(ws) and all(o and o.get("status") == "open" for o in others):
            sig = fresh("waits_backlog", t["id"], others[0]["id"])
            if sig:
                blocked.setdefault(others[0]["id"], []).append((t, sig))
    for bid, waiters in blocked.items():
        b = by_ref[bid.upper()]
        used |= {t["id"] for t, _ in waiters}
        names = ", ".join(triage._name(t) for t, _ in waiters[:4])
        names += f" and {len(waiters) - 4} more" if len(waiters) > 4 else ""
        out.append(
            {
                "case": "waits_backlog",
                "sigs": [s for _, s in waiters],
                "tickets": [t["id"] for t, _ in waiters],
                "other": bid,
                "line": f"{names} {'waits' if len(waiters) == 1 else 'wait'} for {_named(b)}, "
                "which is in Backlog",
                "answers": [f"Move {triage._name(b)} to To do", "Stop waiting", "Leave"],
            }
        )
    for t in rows:
        p = by_ref.get(str(t.get("parent") or "").upper())
        if t["id"] in used or not p or p.get("status") not in tickets.CLOSED:
            continue
        if sig := fresh("parent_closed", t["id"], p["id"]):
            used.add(t["id"])
            out.append(
                {
                    "case": "parent_closed",
                    "sigs": [sig],
                    "tickets": [t["id"]],
                    "other": p["id"],
                    "line": f"{_named(t)} is part of {triage._name(p)}, which is closed",
                    "answers": ["Move it up", "Close it too", "Leave"],
                }
            )
    for d in devexpert.duplicates(rows):
        pair = [by_ref.get(str(k or "").upper()) for k in d["tickets"]]
        if None in pair or used & {t["id"] for t in pair}:
            continue
        pair.sort(key=lambda t: (str(t.get("created_at") or ""), t["id"]))
        if sig := fresh("look_alike", *sorted(t["id"] for t in pair)):
            used |= {t["id"] for t in pair}
            old, new = pair
            out.append(
                {
                    "case": "look_alike",
                    "sigs": [sig],
                    "tickets": [new["id"]],
                    "other": old["id"],
                    "line": f"{_named(new)} looks like {_named(old)}",
                    "answers": ["Same ticket", "Different"],
                }
            )
    until = at.astimezone() + timedelta(days=PARK_DAYS)
    for t in rows:
        if t["id"] in used or any(
            (u := triage._parse(w.get("until"))) and u > at for w in tickets.active_waits(t)
        ):
            continue  # parked until a day that is still to come: that is the person's answer already
        last = triage._last_work(root, t)
        days = triage._days(last, at)
        if (days or 0) >= triage.STALE_DAYS and (sig := fresh("stale", t["id"], last)):
            out.append(
                {
                    "case": "stale",
                    "sigs": [sig],
                    "tickets": [t["id"]],
                    "until": until.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "line": f"{_named(t)} had no change for {days} days",
                    "answers": [f"Park until {until.day} {until:%b}", "Drop", "Keep"],
                }
            )
    return out


def look(root: Path, at: datetime | None = None) -> dict:
    """Read-only: {"acts": what the rules would do, "asks": the card's lines, "counts": {rule or case:
    tickets}, "tickets": tickets to act on or ask about, "open": open tickets, "card", "on_card": {case:
    tickets the open card already asks about}, "last"}."""
    at = at or datetime.now(UTC)
    state = triage.read_state(root)
    left = state.get("left") if isinstance(state.get("left"), dict) else {}
    every = tickets.list_all(root)
    card = _card(root, state)
    mine = {str(state.get("ticket")), card["ticket"] if card else None}
    rows = [t for t in every if not mine & {t.get("id"), t.get("key")}]
    queue = mergequeue.Queue(root)
    acts: list[dict] = []
    for t in rows:
        try:
            r = _rule_for(root, t, at, every, queue)
        except _ERRORS:  # one odd ticket, or a merge queue that cannot be read, never stops the rest
            continue
        if r and f"{r['rule']}:{t['id']}:{r['sig']}" not in left and not runs.snapshot(root, t["id"]).held:
            acts.append({**r, "id": t["id"], "key": triage._name(t), "title": _title(t)})
    acting = {a["id"] for a in acts}
    quiet = [
        t
        for t in rows
        if t.get("status") in ("open", "ready", "waiting")
        and t["id"] not in acting
        and not _untouched(t)
        and not (t.get("status") == "waiting" and t.get("waiting_on") and not tickets.active_waits(t))
        and not runs.snapshot(root, t["id"]).held
    ]
    asks = _cases(root, quiet, every, at, left)
    counts = dict.fromkeys((*RULES, *CASES), 0)
    for a in acts:
        counts[a["rule"]] += 1
    for a in asks:
        counts[a["case"]] += len(a["tickets"])
    asked = _asked(root, card)
    on_card = dict.fromkeys(CASES, 0)
    for a in asks:
        if asked.issuperset(a["sigs"]):
            on_card[a["case"]] += len(a["tickets"])
    last = _last_moves(root, state)
    return {
        "acts": acts,
        "asks": asks,
        "counts": counts,
        "tickets": sum(counts.values()),
        "open": sum(1 for t in rows if t.get("status") in triage.OPEN),
        "card": card,
        "on_card": on_card,
        "last": {"at": last[0]["at"], "tickets": [m["key"] for m in last]} if last else None,
    }


# ---------------------------------------------------------------- the pass


def _card(root: Path, state: dict) -> dict | None:
    """The card still waiting for the person: {ticket, key, question}, or None."""
    c = state.get("card")
    if not isinstance(c, dict):
        return None
    try:
        t = tickets.load(root, str(c.get("ticket")))
    except _ERRORS:
        return None
    q = next((q for q in t.get("questions") or [] if q.get("id") == c.get("question")), None)
    if t.get("status") in tickets.CLOSED or not q or q.get("answer") is not None:
        return None
    return {"ticket": t["id"], "key": triage._name(t), "question": q["id"]}


def _asked(root: Path, card: dict | None) -> set[str]:
    """What the open card asks about already (the sigs of its lines)."""
    if not card:
        return set()
    q = next(q for q in tickets.load(root, card["ticket"])["questions"] if q["id"] == card["question"])
    lines = (q.get("action") or {}).get("triage") or []
    return {s for x in lines for s in x.get("sigs") or []}


def _move(root: Path, a: dict) -> dict:
    """Do one rule's change through the same calls a person's click uses, and say it on the ticket. Returns
    what Undo needs. Raises Refused when the ticket may not move (evidence is missing, someone took it)."""
    t = tickets.load(root, a["id"])
    if runs.snapshot(root, t["id"]).held:
        raise Refused("a helper works on it now")
    back = {k: t.get(k) for k in ("status", "waiting_on", "waits") if t.get(k) is not None}
    line = "Triage: " + a["line"]
    if a["rule"] == "wait_passed":
        if not tickets.clear_wait_if(root, t["id"], a["wait"], BY, line=line):
            raise Refused("it does not wait any more")
    elif a["rule"] == "merge_left":
        tickets.wait(root, t["id"], None, f"pr:{a['url']}", BY)
        tickets.log(root, t["id"], line, BY)
    else:
        if not proofcheck.by_program(root, t, BY) and (gone := proofcheck.check(root, t)["missing"]):
            # asked before the move: a refused move counts as a round of the Reviewer's, every night
            points = "1 point" if len(gone) == 1 else f"{len(gone)} points"
            raise Refused(f"every step is done, but evidence is missing ({points})")
        tickets.set_status(root, t["id"], "review", BY)
        tickets.log(root, t["id"], line, BY)
    now = tickets.load(root, t["id"])
    return {
        "id": t["id"],
        "key": a["key"],
        "rule": a["rule"],
        "sig": a["sig"],
        "back": back,
        "to": now["status"],
        "wait": now.get("waiting_on"),
    }


def run(root: Path, by: str, at: datetime | None = None) -> dict:
    """One pass: the three rules act, the rest goes on one card. {"moved", "kept" (with why), "card",
    "asked" (lines put on a new card), "more" (lines for a later card)}."""
    at = at or datetime.now(UTC)
    with tickets._locked(root, "triage", wait=15.0):  # one pass at a time: never two cards
        found = look(root, at)
        stamp = at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        moved, kept = [], []
        for a in found["acts"]:
            try:
                moved.append({**_move(root, a), "at": stamp, "title": a["title"], "line": a["line"]})
            except _ERRORS as e:
                kept.append({"key": a["key"], "rule": a["rule"], "why": triage._flat(e, 200)})
        if moved:
            state = triage.read_state(root)
            rows = [{k: v for k, v in m.items() if k not in ("title", "line")} for m in moved]
            triage._write_state(root, {**state, "moves": [*_moves(state), *rows][-MOVES_MAX:]})
        card, asked = found["card"], 0
        if not card and found["asks"]:
            card = _ask(root, found["asks"][:LINES_MAX], at)
            asked = len(found["asks"][:LINES_MAX])
    return {
        "moved": moved,
        "kept": kept,
        "card": card,
        "asked": asked,
        "more": max(0, len(found["asks"]) - LINES_MAX) if asked else 0,
    }


def _ask(root: Path, lines: list[dict], at: datetime) -> dict:
    """The one card, on a ticket of its own (closed again by the answer)."""
    n = sum(len(x["tickets"]) for x in lines)
    text = f"Triage: what should happen with {'this ticket' if n == 1 else f'these {n} tickets'}?"
    facts = ["A later card asks again about lines you do not answer."]
    if any(x["case"] == "stale" for x in lines):
        facts.append("A parked ticket starts again on its day.")
    said = [x["line"] for x in lines]
    try:
        tickets.no_secret(root, {"ideas": said}, "question")
        bad = {i for i, s in enumerate(said) if tickets._asks_for_secret(s)}
    except Refused:
        bad = set(range(len(said)))
    if bad:  # a ticket's own title reads like a secret or asks for one: the card names the number only
        by_id = {t["id"]: t for t in tickets.list_all(root)}
        for i in bad:
            for tid in (*lines[i]["tickets"], lines[i].get("other")):
                if tid in by_id:
                    said[i] = said[i].replace(_named(by_id[tid]), triage._name(by_id[tid]))
    note = "orch's nightly look at the ticket list. No helper works on this ticket; your answer closes it."
    t = tickets.create(root, CARD_TITLE, BY, fields={"note": note})
    try:
        _, q = tickets.ask(
            root,
            t["id"],
            text,
            [],
            None,
            BY,
            kind=KIND,
            facts=facts,
            ideas=said,
            idea_words=[x["answers"] for x in lines],
            triage=[{k: v for k, v in x.items() if k not in ("line", "answers")} for x in lines],
        )
    except BaseException:
        with contextlib.suppress(*_ERRORS):  # no empty ticket stays behind
            tickets.set_status(root, t["id"], "dropped", BY)
        raise
    card = {"ticket": t["id"], "key": triage._name(t), "question": q["id"]}
    triage._write_state(root, {**triage.read_state(root), "card": card})
    return card


def nightly(root: Path, at: datetime | None = None) -> dict:
    """The automation's call (once an hour): one pass a night, none while automation is paused."""
    at = at or datetime.now(UTC)
    if brake.paused(root) is not None:
        return {"due": False, "paused": True}
    local = at.astimezone()
    day = local.date().isoformat()
    if local.hour < NIGHT_HOUR or triage.read_state(root).get("night") == day:
        return {"due": False, "paused": False}
    triage._write_state(root, {**triage.read_state(root), "night": day})  # first: never twice
    return {"due": True, "paused": False, **run(root, BY, at)}


# ---------------------------------------------------------------- undo


def _moves(state: dict) -> list[dict]:
    return [m for m in state.get("moves") or [] if isinstance(m, dict) and m.get("id") and m.get("at")]


def _is_there(root: Path, m: dict) -> bool:
    """The ticket still is as triage left it."""
    try:
        t = tickets.load(root, m["id"])
    except _ERRORS:
        return False
    return t.get("status") == m.get("to") and t.get("waiting_on") == m.get("wait")


def _last_moves(root: Path, state: dict) -> list[dict]:
    """The newest pass's changes that can still be undone."""
    rows = _moves(state)
    return [m for m in rows if m["at"] == rows[-1]["at"] and _is_there(root, m)] if rows else []


def _remember(state: dict, sigs: list[str], at: datetime) -> dict:
    left = dict(state.get("left") or {})
    left.update(dict.fromkeys(sigs, at.date().isoformat()))
    return {**state, "left": dict(list(left.items())[-LEFT_MAX:])}


def undo(root: Path, by: str, tid: str | None = None, at: datetime | None = None) -> dict:
    """Take back the last pass's changes, or the last change of one ticket. The rule leaves that ticket alone
    until something about it changes. {"undone": [keys], "kept": [{key, why}]}."""
    at = at or datetime.now(UTC)
    with tickets._locked(root, "triage", wait=15.0):
        state = triage.read_state(root)
        rows = [m for m in _moves(state) if m["id"] == tid][-1:] if tid else _last_moves(root, state)
        if not rows:
            raise Refused(
                "Triage changed nothing on this ticket that can be undone."
                if tid
                else "There is nothing of the last triage to undo."
            )
        undone, kept = [], []
        for m in rows:

            def op(ticket, m=m):
                if ticket.get("status") != m["to"] or ticket.get("waiting_on") != m.get("wait"):
                    raise Refused("it moved on since")
                old = ticket["status"]
                for k in ("status", "waiting_on", "waits"):
                    if k in m["back"]:
                        ticket[k] = m["back"][k]
                    elif k == "waiting_on":
                        ticket[k] = None
                    else:
                        ticket.pop(k, None)
                if old != ticket["status"]:
                    tickets.add_history(ticket, by, f"Status {old} -> {ticket['status']}")
                tickets.add_history(ticket, by, "Triage: undone, it is where it was before.")

            try:
                if runs.snapshot(root, m["id"]).held:
                    raise Refused("a helper works on it now")
                tickets.apply_op(root, m["id"], op, by=by)
                undone.append(m)
            except _ERRORS as e:
                kept.append({"key": m["key"], "why": triage._flat(e, 200)})
        gone = [(m["id"], m["at"]) for m in undone]
        state = _remember(state, [f"{m['rule']}:{m['id']}:{m['sig']}" for m in undone], at)
        state["moves"] = [m for m in _moves(state) if (m["id"], m["at"]) not in gone]
        triage._write_state(root, state)
    return {"undone": [m["key"] for m in undone], "kept": kept}


# ---------------------------------------------------------------- the person's answers


_WORDS = re.compile(r"\s*(?:\d{1,2}\s*[a-c][\s,;.]*)+", re.I)


def picks_of(q: dict) -> dict[int, int]:
    """{line from 0: answer from 0}: the clicks on the card, or words like "1a 2c" (terminal, phone)."""
    words = q.get("idea_words") or []
    d = q.get("decision") if isinstance(q.get("decision"), dict) else None
    if d is not None and d.get("action") in ("dont", "none_of_these"):
        return {i: len(w) - 1 for i, w in enumerate(words)}  # no to the whole card: leave them all
    if d is not None and isinstance(d.get("picks"), dict):
        got = {int(n) - 1: words[int(n) - 1].index(w) for n, w in d["picks"].items()}
    else:
        ans = str(q.get("answer") or "")
        pairs = re.findall(r"(\d{1,2})\s*([a-c])", ans, re.I) if _WORDS.fullmatch(ans) else []
        got = {int(n) - 1: "abc".index(c.lower()) for n, c in pairs}
    return {i: k for i, k in got.items() if 0 <= i < len(words) and k < len(words[i])}


def _still(root: Path, tid: str) -> dict:
    """The ticket, still open and free to change."""
    t = tickets.load(root, tid)
    if t.get("status") not in ("open", "ready", "waiting"):
        raise Refused("it moved on since")
    if runs.snapshot(root, tid).held:
        raise Refused("a helper works on it now")
    return t


def _do(root: Path, x: dict, k: int, by: str) -> list[str]:
    """One answered line (never the last answer: that one changes nothing). Returns the tickets it changed."""
    case, other = x["case"], x.get("other")
    if case == "waits_backlog" and k == 0:
        if tickets.load(root, other).get("status") != "open":
            raise Refused("it is not in Backlog any more")
        tickets.set_status(root, other, "ready", by)
        return [other]
    did = []
    for tid in x["tickets"]:
        t = _still(root, tid)
        if case == "waits_backlog":
            o = tickets.load(root, other)
            refs = {str(v).upper() for v in (o["id"], o.get("key")) if v}
            if not any(str(w.get("ref") or "").upper() in refs for w in tickets.active_waits(t)):
                continue
            tickets.wait(root, tid, None, None, by, clear=True)
        elif case == "parent_closed" and k == 0:
            tickets.set_parent(root, tid, _open_above(root, other), by)
        elif case == "look_alike":
            tickets.set_status(root, tid, "dropped", by, superseded_by=other)
        elif case == "stale" and k == 0:
            tickets.wait(root, tid, x["until"], None, by)
        else:  # Close it too, Drop
            tickets.set_status(root, tid, "dropped", by)
        did.append(tid)
    return did


def _open_above(root: Path, pid: str) -> str | None:
    """The first open ticket above a closed parent, or None (the ticket stands on its own)."""
    seen: set[str] = set()
    while pid and pid not in seen and len(seen) < tickets.PARENT_DEPTH:
        seen.add(pid)
        p = tickets.load(root, pid)
        if p.get("status") not in tickets.CLOSED:
            return p["id"]
        pid = p.get("parent")
    return None


def after_answer(root: Path, tid: str, q: dict, by: str) -> None:
    """Act on the person's answers, line by line, then close the card's ticket. A line that cannot be done is
    said on the card's ticket and never stops the others."""
    act = q.get("action") if isinstance(q.get("action"), dict) else {}
    lines, words = act.get("triage"), q.get("idea_words")
    if not isinstance(lines, list) or not isinstance(words, list) or not str(by).startswith("human:"):
        return
    picks, key = picks_of(q), triage._name(tickets.load(root, tid))
    sigs, changed, failed = [], 0, []
    for i, k in sorted(picks.items()):
        x = lines[i]
        if k == len(words[i]) - 1:
            sigs += x["sigs"]  # Leave, Different, Keep: nothing changes, and it is not asked again
            continue
        try:
            did = _do(root, x, k, by)
            for one in did:
                tickets.log(root, one, f"Triage: picked “{words[i][k]}” on {key}.", by)
            changed += len(did)
        except _ERRORS as e:
            failed.append(f"line {i + 1} ({words[i][k]}): {triage._flat(e, 160)}")
    if sigs:
        with tickets._locked(root, "triage", wait=15.0):
            now = datetime.now(UTC)
            triage._write_state(root, _remember(triage.read_state(root), sigs, now))
    for f in failed:
        tickets.log(root, tid, f"Triage: could not do {f.rstrip('.')}.", BY)
    left = len(lines) - len(picks)
    said = f"{changed} ticket{'' if changed == 1 else 's'} changed"
    said += f", {len(failed)} could not be changed" if failed else ""
    said += f", {left} line{'' if left == 1 else 's'} not answered" if left else ""

    def op(ticket):
        if ticket.get("status") in tickets.CLOSED:
            return
        old = ticket["status"]
        ticket["status"], ticket["waiting_on"] = "done", None
        ticket["summary"] = f"Your picks are done: {said}."
        tickets.add_history(ticket, tickets.SYSTEM, f"Status {old} -> done")

    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)


# ---------------------------------------------------------------- words for the terminal


def text(res: dict, root: Path) -> str:
    out = []
    if res["moved"]:
        n = len(res["moved"])
        out.append(f"Triage changed {n} ticket{'' if n == 1 else 's'}:")
        out += [f"- {m['key']} {m['title']}: {m['line']}" for m in res["moved"]]
    else:
        out.append("Triage changed nothing.")
    out += [f"Left alone: {k['key']}, {k['why']}" for k in res["kept"]]
    card = res["card"]
    if card and res["asked"]:
        out += ["", f"One card for you, {card['key']}:", *card_lines(root, card)]
        if res["more"]:
            out.append(f"{res['more']} more come on the next card.")
    elif card:
        out.append(f"The card {card['key']} still waits for your answer; no new one was made.")
    return "\n".join(out)


def card_lines(root: Path, card: dict) -> list[str]:
    q = next(q for q in tickets.load(root, card["ticket"])["questions"] if q["id"] == card["question"])
    return [
        f"{i}. {line} ({', '.join(f'{c} {w}' for c, w in zip('abc', ws, strict=False))})"
        for i, (line, ws) in enumerate(zip(q["ideas"], q["idea_words"], strict=True), 1)
    ]

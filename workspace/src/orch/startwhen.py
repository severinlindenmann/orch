"""Start a ticket when another ticket is in Review or Done (ORCH-4055 phase 1, ORCH-4060).

The wait is the existing one, `waiting_on {kind: ticket, ref}`, with two more fields:
- `on`: review | done. review fires on Review or Done (a ticket accepted at once still fires), done only on
  Done. A wait stored before `on` existed keeps its old meaning: Review, Done and also Dropped wake it.
- `at`: when the wait was set (UTC), so a ref that no longer resolves is raised after UNKNOWN_AFTER.

Dropped is never a hit for a wait with `on`: the waiting ticket stays Waiting and gets one question with
"Start anyway" and "Drop it too" (kind QUESTION_KIND). An unknown ref gives the same question after a day,
with "Start anyway" and "Remove the wait". Once asked, the ticket waits on that question, so the watcher
never asks twice. The answer is acted on here (after_answer), never by a helper. An answer in the person's own
words (none of the answers) does nothing: the ticket keeps waiting and the same question is asked again, with
one line that says so (ORCH-5397).

Setting a wait refuses: waiting on itself, on a Dropped ticket, a loop (the other ticket already waits on
this one, directly or through others), and a wait whose event already happened (nothing to wait for).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from orch.errors import Refused

EVENTS = ("review", "done")
DEFAULT = "review"
WORDS = {"review": "in Review", "done": "Done", "dropped": "Dropped"}
UNKNOWN_AFTER = 24 * 3600
QUESTION_KIND = "wait:start-when"
START = "Start anyway"
DROP = "Drop it too"
REMOVE = "Remove the wait"
SUMMARY_MAX = 600
RESULTS_MAX = 8
CHAIN_MAX = 200  # a wait chain longer than this is refused as a loop (never walked forever)


def hit(status: object, w: dict) -> bool:
    """True when the other ticket's status is the event this wait waits for."""
    on = w.get("on")
    if on is None:  # a wait set before events existed: today's meaning, Dropped included
        return status in ("review", "done", "dropped")
    if on == "done":
        return status == "done"
    return status in ("review", "done")


def event_words(w: dict) -> str:
    return WORDS.get(str(w.get("on") or ""), "finished")


def _load(root: Path, ref: str) -> dict | None:
    from orch import tickets

    try:
        return tickets.load(root, tickets.resolve(root, ref))
    except Exception:  # noqa: BLE001 - an unknown ref is None
        return None


def _key(t: dict) -> str:
    return t.get("key") or t["id"]


def check(root: Path, tid: str | None, ref: str, on: str) -> dict | None:
    """Refuse a wait that can never fire right; returns the other ticket (None when the ref is not known
    here: then the line after a day says so). tid None = a ticket that is being made (no loop possible)."""
    if on not in EVENTS:
        raise Refused(f"--event is one of: {', '.join(EVENTS)}.")
    other = _load(root, ref)
    if other is None:
        return None
    me = None
    if tid is not None:
        from orch import tickets

        me = tickets.load(root, tid)
        if other["id"] == me["id"]:
            raise Refused("A ticket cannot wait on itself. Pick the other ticket it should start after.")
    if other.get("status") == "dropped":
        raise Refused(f"{_key(other)} is dropped: it will never be in Review or Done. Pick another ticket.")
    if me is not None:
        seen, cur = {me["id"]}, other
        for _ in range(CHAIN_MAX):
            w = next((x for x in tickets.active_waits(cur) if x.get("kind") == "ticket"), None)  # ORCH-4656
            if not isinstance(w, dict) or w.get("kind") != "ticket":
                break
            nxt = _load(root, str(w.get("ref") or ""))
            if nxt is None:
                break
            if nxt["id"] == me["id"]:
                via = "" if cur is other else f" (through {_key(cur)})"
                raise Refused(
                    f"{_key(other)} already waits on this ticket{via}: they would wait on each other forever."
                )
            if nxt["id"] in seen:
                break  # a loop among other tickets: not this wait's to refuse
            seen.add(nxt["id"])
            cur = nxt
        else:
            raise Refused(f"The tickets {_key(other)} waits on form a chain too long to follow.")
    if hit(other.get("status"), {"on": on}):
        now = (
            f"Start it now: orch run start {_key(me)}" if me is not None else "Make it without --start-when."
        )
        raise Refused(f"{_key(other)} is already {WORDS[other['status']]}: nothing to wait for. {now}")
    return other


def value(ref: str, on: str) -> dict:
    from orch import tickets

    w = tickets.waiting_value("ticket", ref)
    w["on"] = on
    w["at"] = tickets.now()
    return w


def note(w: dict, root: Path | None = None) -> str:
    """The history line. With root it names the other ticket by its key: a page hides bare ids (ORCH-4061)."""
    if w.get("workspace") and root is not None:
        from orch import watch

        return watch.note(root, w)
    other = _load(root, str(w["ref"])) if root is not None else None
    name = _key(other) if other else w["ref"]
    starts = "starts" if root is None or starts_waits(root) else "can start"
    return f"Waiting on ticket {name}: {starts} when it is {event_words(w)}"


# ---------------------------------------------------------------- who starts it (ORCH-5105)


def starts_waits(root: Path) -> bool:
    """True while an add-on that is on here starts waiting tickets (manifest `starts_waiting`). Without one
    nothing looks at the waits, so no words may promise a start."""
    from orch import addons

    try:
        return any(m.get("starts_waiting") is True for m in addons.active_manifests(root).values())
    except Exception:  # noqa: BLE001 - unreadable: promise nothing
        return False


def ready_why(root: Path, t: dict) -> str | None:
    """Why this waiting ticket can start now ("PIL-6 is in Review"), by the watcher's own rule, else None."""
    from orch import runs, tend, tickets

    ws = [w for w in tickets.active_waits(t) if w.get("kind") in ("ticket", "pr")]
    if not ws or runs.read(root, t["id"]):
        return None
    rows = [r for r in (tend._wake_row(root, t, w) for w in ws) if r is not None]
    row = next((r for r in rows if r["action"] == "wake"), rows[0] if rows else None)
    return None if row is None else over_words(row)


def over_words(row: dict) -> str:
    """A wait that is over (a row of tend._wake_row) in words: "PIL-6 is in Review"."""
    if row["action"] == "ask":
        return f"{row['other']} " + ("was dropped" if row["why"] == "dropped" else "is not found")
    word = row["other_status"] if row.get("kind") == "pr" else WORDS.get(row["other_status"], "finished")
    return f"{row['other']} is {word}"


def start_line(root: Path, t: dict) -> str | None:
    """What a person or helper does about a ticket that waits on a ticket or a pull request, or None while
    an add-on starts it (or it waits on nothing of the kind; another workspace's ticket starts on arrival)."""
    from orch import tickets

    ws = [w for w in tickets.active_waits(t) if w.get("kind") in ("ticket", "pr") and not w.get("workspace")]
    if not ws or starts_waits(root):
        return None
    why = ready_why(root, t)
    if why:
        return f"It can start now, {why}: orch run start {_key(t)}"
    return f"Nothing starts it by itself here, so start it then: orch run start {_key(t)}"


# ---------------------------------------------------------------- the watcher's pass


def _ts(s: object) -> float | None:
    try:
        return datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def look(root: Path, t: dict, w: dict, now: float | None = None) -> dict | None:
    """What the watcher does with a ticket waiting on another ticket: {"action": "wake"|"ask", ...}, or
    None."""
    now = time.time() if now is None else now
    if w.get("workspace"):  # another workspace's ticket (ORCH-4062): only an event that came by relay counts
        from orch import watch

        return watch.look(t, w)
    other = _load(root, str(w.get("ref") or ""))
    if other is None:
        since = _ts(w.get("at"))
        if since is None or now - since < UNKNOWN_AFTER:
            return None  # an old wait has no time: an unknown ticket wakes nothing, as before
        return {"action": "ask", "why": "unknown", "other": str(w.get("ref") or "")}
    st = other.get("status")
    if hit(st, w):
        return {"action": "wake", "other": _key(other), "other_status": st, "o": other}
    if st == "dropped":  # only a wait with `on` gets here (hit() wakes an old one)
        return {"action": "ask", "why": "dropped", "other": _key(other)}
    return None


def wake_text(root: Path, row: dict) -> str:
    """The waiting helper's first message: what came out of the other ticket, so it need not search."""
    if row.get("foreign"):  # ORCH-4062: the other workspace's words stay quoted data
        from orch import watch

        return watch.wake_text(row)
    o = row.get("o") or {}
    word = WORDS.get(row["other_status"], "finished")
    title = " ".join(str(o.get("title") or "").split())
    name = f"{row['other']} «{title}»" if title else row["other"]
    out = f"The helper watcher: {name}, the ticket you waited on, is {word} now."
    summary = " ".join(str(o.get("summary") or "").split())
    if summary:
        if len(summary) > SUMMARY_MAX:
            summary = summary[: SUMMARY_MAX - 1].rstrip() + "…"
        out += f" Its summary: {summary}"
    links = results(root, o)
    if links:
        out += " Results: " + ", ".join(links) + "."
    return out + f" Go on with {row['key']}."


def results(root: Path, o: dict) -> list[str]:
    """The other ticket's result links: its web references (pull requests, pages), then its files."""
    out: list[str] = []
    for r in o.get("refs") or []:
        u = r.get("url") if isinstance(r, dict) else None
        if isinstance(u, str) and u.startswith(("https://", "http://")) and u not in out:
            out.append(u)
    if isinstance(o.get("id"), str):
        from orch import tickets

        try:
            out += [a["path"] for a in tickets.artifacts_list(root, o["id"])]
        except Exception:  # noqa: BLE001, S110 - files are a bonus, never a reason not to start
            pass
    return out[:RESULTS_MAX]


def question(t: dict, why: str, other: str) -> tuple[str, list[str]]:
    key = _key(t)
    if why == "dropped":
        return f"{other} was dropped. Start {key} anyway, or drop it too?", [START, DROP]
    return f"{other} is not found. Start {key} anyway, or remove the wait?", [START, REMOVE]


NOTHING_STARTED = "Nothing was started"


def nothing_started(t: dict, q: dict) -> str:
    """ORCH-5397: the line for an answer that is none of the question's answers (tickets.answer asks the
    same question again as `q`): what happened, and which answers do something."""
    a, b = q["options"]
    return (
        f"{NOTHING_STARTED}: {_key(t)} still waits. "
        f'Only "{a}" or "{b}" do something; asked again as {q["id"]}.'
    )


def ask(root: Path, t: dict, w: dict, why: str, other: str, by: str) -> bool:
    """Put the one question on the waiting ticket, under its lock only if it still waits on the same ref.
    Returns True when asked."""
    from orch import tickets

    text, options = question(t, why, other)
    tickets.ask(
        root,
        t["id"],
        text,
        options,
        None,
        by,
        kind=QUESTION_KIND,
        start_when={"ref": str(w.get("ref") or ""), "why": why, "expect": w},  # checked under the lock
    )
    return True


def _wait_again(root: Path, tid: str, by: str) -> bool:
    """ORCH-4850: the wait the question was about is gone and nothing starts now, so the ticket waits on its
    other waits at once, not only after a run (tickets._keep_waits_after_question). False: it has none."""
    from orch import tickets

    def op(ticket):
        left = tickets.waits_of(ticket) if "waits" in ticket else []
        if not left or ticket.get("status") != "ready":
            return tickets.NO_WRITE
        ticket["status"], ticket["waiting_on"] = "waiting", tickets.wait_head(left)
        words = "; ".join(tickets.wait_words(w, root) for w in left)
        tickets.add_history(ticket, by, f"Waiting again {words}")
        return True

    return tickets.apply_op(root, tid, op, by=by)[1] is True


def after_answer(root: Path, tid: str, q: dict, by: str) -> str | None:
    """Act on a person's answer to the start-when question. Returns the history line, if any."""
    act = q.get("action") if isinstance(q.get("action"), dict) else {}
    sw = act.get("start_when")
    from orch import runs, runs_live, startrule, tickets

    if not isinstance(sw, dict) or not startrule.ask(
        "answer", None, sender=not str(by).startswith("agent:")
    ):
        return None

    ans = q.get("answer")
    ref = str(sw.get("ref") or "")
    t = tickets.load(root, tid)
    rec = runs.read(root, tid)
    if t.get("status") in ("review", "done", "dropped") or runs.snapshot(root, rec=rec).alive:
        # a late answer: someone started or finished it meanwhile; never drop or start it a second time
        tickets.log(root, tid, f'Your answer "{ans}" changed nothing: the ticket moved on meanwhile.', "orch")
        return None
    if ans == DROP:
        tickets.set_status(root, tid, "dropped", by)
        return None
    if ans == REMOVE:
        if _wait_again(root, tid, by):
            return None
        t = tickets.load(root, tid)
        if t.get("status") == "waiting":
            tickets.wait(root, tid, None, None, by, clear=True)
        return None
    if ans != START:
        return None
    t = tickets.load(root, tid)
    if t.get("status") == "waiting":
        tickets.wait(root, tid, None, None, by, clear=True)
    word = "was dropped" if sw.get("why") == "dropped" else "is not found"
    runs.pending_add(
        root, tid, by, "event", f"{ref}, the ticket this waited on, {word}. The person said: start "
        f"{_key(t)} anyway. Go on with it.", "start-when",
    )  # fmt: skip
    try:
        r = runs.start(root, tid, runs_live.AUTOMATION_BY)
        how = f"run {r['run']}"
    except runs.Busy:
        how = "it waits in line for a free slot"
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        how = f"it could not start: {e}"
    line = f"Started the helper: you said start anyway ({how})."
    tickets.log(root, tid, line, "orch")
    return line

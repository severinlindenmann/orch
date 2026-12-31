"""The ONE source for every count and step a page shows (ORCH-476).

Every page counted on its own, so the same thing showed different numbers (4 vs 5 vs 6 "need you",
"Step 4 of 4" vs "Step 3 of 3", "4 working" vs "Running now (1)", "1 skipped" vs "won't do").
Every surface now reads these functions: Python directly, a page through the `counts` block its
server puts next to its data, the CLI through `orch counts --json`.

Pure functions over ticket dicts and run status dicts (`orch run status --json` per ticket);
nothing is stored.

- needs_you: one per open question plus one per ticket in Review, the same items the Review page shows as
  cards (review.stack), plus one per ticket whose helper could not start (ORCH-1687: Home lists it with Try
  again, so the number counts it too); the hidden General conversation and finished tickets never count.
  ORCH-1741: a ticket in Review whose pull request the merge queue (or a working helper) still holds is not
  counted (its id is listed under "queue"), and a ticket's Check card gives way to its other card (an open
  question, a pull request to merge), so one ticket never shows two cards (`quiet`).
  #2385: plus one per row of work that stopped (stuck.rows: a pull request left open, an idle helper, a helper
  that is gone with tasks open (ORCH-5709), a stuck ticket, a ticket the Reviewer was not sure about), as
  Home lists them; a "Reviewer not sure" row stands in for that ticket's Check card, so the ticket is counted
  once, as a result to review (ORCH-5711).
  ORCH-2431: a parked ticket (parked.py: in Backlog, or waiting on a time, a ticket or something outside) is
  never counted; it is In progress or Not started until it comes back.
  ORCH-4412: an item of a ticket in a Space carries that Space (`space`, read from the ticket, so a ticket
  moved into or out of a Space moves its items at once). `count` stays every item; `outside` is the number
  the main Review, its menu badge and Home's own rows show, `spaces` {space id: n} the number of each Space.
- progress / step: every task counts, a won't-do task too (it is finished, never "skipped"); the step is the
  task being done, else the first open one, "Step n of total".
- helper / working: the helper state of a LIVE run only (runwatch's one helper state); a ticket marked Working
  with no live process has no helper and is not working.
- stuck: the ticket rule (tickets.stuck_why) or a stuck helper, one reason.
- in_progress / not_started (ORCH-2140, Home and `orch counts`): the open tickets that do not need the person
  now. Not started = Backlog or Ready, no task finished, no live helper and no Send back open; in progress =
  every other one (Working, Waiting, a Send back, a ticket with a task finished). In Review, finished,
  and a ticket that needs you are in neither.
"""

from __future__ import annotations

from datetime import datetime

from orch import ticketindex

OPEN_DONE = ("done", "dropped")
WONT_DO = "won't do"  # the one word for a task that will not be done (never "skipped")
HELPER_STATES = ("working", "starting", "you", "waiting", "idle", "stuck", "limit")
WORKING = ("working", "starting")  # what "N working" counts
UNSURE = "reviewer:unsure"  # a result the Reviewer left for the person: a result to review, not stopped work
# the needs rows of work that stopped (stuck.rows) and UNSURE; each is one of the needs-you number (#2385)
STOPPED_KINDS = (
    "helper:unmerged",
    "helper:idle",
    "helper:gone",  # ORCH-5709: a started ticket whose helper is gone with tasks open
    "helper:permission",
    "helper:failing",
    UNSURE,
)


def _tasks(ticket: dict) -> list[dict]:
    return [c for c in ticket.get("checklist") or [] if isinstance(c, dict)]


def progress(ticket: dict) -> dict:
    """{done, wont_do, doing, todo, finished, total}: done = finished with proof, wont_do = will not be done,
    finished = done + wont_do (the "3 of 4 tasks" of every page), doing = being worked on now."""
    tasks = _tasks(ticket)
    done = sum(1 for c in tasks if c.get("done") and not c.get("wont_do"))
    wont = sum(1 for c in tasks if c.get("wont_do"))
    doing = sum(1 for c in tasks if not c.get("done") and not c.get("wont_do") and c.get("state") == "doing")
    total = len(tasks)
    return {
        "done": done,
        "wont_do": wont,
        "doing": doing,
        "todo": total - done - wont - doing,
        "finished": done + wont,
        "total": total,
    }


def step(ticket: dict) -> dict | None:
    """{n, of}: the task being done, else the first open one, counted among ALL tasks (a won't-do one too, so
    "Step 4 of 4" sits beside "3 of 4 tasks"). None when no task is open or the ticket is finished."""
    if ticket.get("status") in OPEN_DONE:
        return None
    tasks = _tasks(ticket)
    open_ = [i for i, c in enumerate(tasks) if not c.get("done") and not c.get("wont_do")]
    at = next((i for i in open_ if tasks[i].get("state") == "doing"), open_[0] if open_ else None)
    return {"n": at + 1, "of": len(tasks)} if at is not None else None


def task_word(task: dict) -> str:
    """The one word of a task: Done, won't do, Working or To do."""
    if task.get("wont_do"):
        return WONT_DO
    if task.get("done"):
        return "Done"
    return "Working" if task.get("state") == "doing" else "To do"


def _counts(ticket: dict) -> bool:
    return isinstance(ticket.get("id"), str) and ticket.get("general") is not True


def space_of(ticket) -> str | None:
    """The Space a ticket is in (ORCH-4412: its questions belong there), None when it is in none. A sub-ticket
    carries its parent's Space on itself (spaces.py), so the ticket alone says it."""
    sid = ticket.get("space") if isinstance(ticket, dict) else None
    return sid if isinstance(sid, str) and sid else None


def quiet(root, tickets: list[dict]) -> dict:
    """ORCH-1741: {"queue": [ids], "folded": [ids], "queue_since": time or None}: the tickets in Review
    whose Check card does not show. queue = a linked pull request is open and waits or runs in the merge
    queue, or a helper is at work on it (the queue woke it to repair the pull request), or its checks only
    just passed (FX-04: it waits to be merged); it comes back once the queue gives up on it or the usual
    wait is over. folded = the ticket has another card already: an open question (the Check card follows
    once it is answered) or the "passed its checks but was not merged" row. Never raises: what cannot be
    read shows its card."""
    from orch import mergequeue, stuck
    from orch import tickets as core

    out: dict = {"queue": [], "folded": [], "queue_since": None}
    queue = mergequeue.Queue(root)
    try:
        ready = stuck.unmerged_ids(root, tickets, queue)
    except Exception:  # noqa: BLE001 - no cache, no row: the Check card shows
        ready = set()
    try:
        merging = stuck.merging_ids(root, tickets, queue)  # FX-04: checks only just passed, on its way in
    except Exception:  # noqa: BLE001 - as above
        merging = set()
    for t in tickets:
        if not isinstance(t, dict) or not _counts(t) or t.get("status") != "review":
            continue
        try:
            pulls = stuck.open_pulls(t)  # every open one in the queue: one left out still needs the person
            held = bool(pulls) and (
                all(u.lower() in queue.waiting for u in pulls) or stuck.helper_busy(root, t)
            )
        except Exception:  # noqa: BLE001 - a broken run record or ref: the Check card shows
            held = False
        if held or t["id"] in merging:
            out["queue"].append(t["id"])
            since = [queue.added[u.lower()] for u in pulls if u.lower() in queue.added] if held else []
            out["queue_since"] = min([*since, *filter(None, [out["queue_since"]])], default=None)
        elif t["id"] in ready or core.open_questions(t):
            out["folded"].append(t["id"])
    return out


def stopped_rows(rows) -> list[dict]:
    """The needs rows (`orch needs`, stuck.rows) of work that stopped on a ticket, one per row id."""
    out, seen = [], set()
    for r in rows or []:
        if not isinstance(r, dict) or r.get("source") != "core" or r.get("kind") not in STOPPED_KINDS:
            continue
        if not isinstance(r.get("ticket"), str) or not isinstance(r.get("id"), str) or r["id"] in seen:
            continue
        seen.add(r["id"])
        out.append(r)
    return out


def needs_you_items(
    tickets: list[dict], hidden: dict | None = None, stopped: list | None = None
) -> list[dict]:
    """[{ticket, question}] per open question, [{ticket, question: None, stopped: kind, row: id}] per row of
    work that stopped (`stopped`: needs rows, see stopped_rows), [{ticket, question: None}] per ticket in
    Review
    (the Review page's cards, review.stack) and [{ticket, question: None, start: True}] per failed start, in
    ticket order. hidden: `quiet` (the Check cards not shown)."""
    skip = set((hidden or {}).get("queue") or ()) | set((hidden or {}).get("folded") or ())
    from orch import parked
    from orch import tickets as core

    awake = {t["id"] for t in parked.without([t for t in tickets if isinstance(t, dict) and _counts(t)])}
    by_ticket: dict[str, list[dict]] = {}
    for r in stopped_rows(stopped):
        by_ticket.setdefault(r["ticket"], []).append(r)
    out = []
    for t in tickets:
        if not isinstance(t, dict) or not _counts(t) or t["id"] not in awake:
            continue  # ORCH-2431: a parked ticket asks nothing now; its questions come back with it
        start = len(out)
        asked = 0
        if t.get("status") not in OPEN_DONE:
            for q in t.get("questions") or []:
                if core.asked_elsewhere(q):
                    continue
                if isinstance(q, dict) and q.get("answer") is None and isinstance(q.get("id"), str):
                    out.append({"ticket": t["id"], "question": q["id"]})
                    asked += 1
        # ORCH-2431, one row per ticket: its own question is the row; else its first row of work that stopped
        rows = by_ticket.get(t["id"], [])[:1] if t.get("status") not in OPEN_DONE and not asked else []
        for r in rows:
            out.append({"ticket": t["id"], "question": None, "stopped": r["kind"], "row": r["id"]})
        unsure = any(r["kind"] == UNSURE for r in rows)  # that row is its Check card
        if t.get("status") == "review" and t["id"] not in skip and not unsure:
            out.append({"ticket": t["id"], "question": None})
        elif failed_start(t) and not asked:  # its question is the row then, as on Home
            out.append({"ticket": t["id"], "question": None, "start": True})
        sid = space_of(t)
        if sid:  # ORCH-4412: every item of a Space ticket belongs to that Space's Review
            for i in out[start:]:
                i["space"] = sid
    return out


def work_stopped(item: dict) -> bool:
    """This item is work that stopped; a result the Reviewer left for the person is not (ORCH-5711)."""
    return bool(item.get("stopped")) and item["stopped"] != UNSURE


def failed_start(ticket: dict) -> bool:
    """The ticket waits because its helper could not start (tickets.wait_for_start)."""
    w = ticket.get("waiting_on")
    return ticket.get("status") == "waiting" and isinstance(w, dict) and w.get("start") is True


def needs_you(tickets: list[dict], hidden: dict | None = None, stopped: list | None = None) -> dict:
    """{count, questions, results, failed, stopped, tickets, items, outside, spaces}: the one "N things need
    you" number, its parts and the items it counts (a page that hides a row for a moment, an answer being
    sent, takes that item off). outside: the items of tickets in no Space (the main Review's number); spaces:
    {space id: n} for each Space with items (ORCH-4412)."""
    items = needs_you_items(tickets, hidden, stopped)
    questions = sum(1 for i in items if i["question"])
    failed = sum(1 for i in items if i.get("start"))
    halted = sum(1 for i in items if work_stopped(i))
    seen: list[str] = []
    per_space: dict[str, int] = {}
    for i in items:
        if i["ticket"] not in seen:
            seen.append(i["ticket"])
        if i.get("space"):
            per_space[i["space"]] = per_space.get(i["space"], 0) + 1
    return {
        "count": len(items),
        "outside": len(items) - sum(per_space.values()),
        "spaces": per_space,
        "questions": questions,
        "results": len(items) - questions - failed - halted,
        "failed": failed,
        "stopped": halted,
        "tickets": seen,
        "items": items,
        "queue": list((hidden or {}).get("queue") or []),  # ORCH-1741: in the merge queue, not waiting on you
        "queue_since": (hidden or {}).get("queue_since"),  # ORCH-4920: since when the longest of them waits
    }


def helper(run: dict | None) -> str | None:
    """The helper state key of a live run (orch run status "helper"), None when no process runs. A record with
    running false (or no record) never has a helper, whatever the ticket status says."""
    if not isinstance(run, dict):
        return None
    if run.get("running") is not True and run.get("state") != "maybe-stale":
        return None
    h = run.get("helper")
    if isinstance(h, dict) and h.get("state") in HELPER_STATES:
        return h["state"]
    return "stuck" if run.get("state") == "maybe-stale" else "working"


def stuck(ticket: dict, run: dict | None = None, now: datetime | None = None) -> str | None:
    """One reason: "helper" (its helper is stuck) or the ticket rule's "question" | "quiet" | "overdue"."""
    if not _counts(ticket) or ticket.get("status") in (*OPEN_DONE, "review"):
        return None  # a ticket in Review waits for the person's check, never stuck (as tickets.stuck_why)
    if helper(run) == "stuck":
        return "helper"
    from orch import tickets as core

    try:
        return core.stuck_why(ticket, now)
    except (TypeError, ValueError, AttributeError):
        return None


def started(ticket: dict, helper_state: str | None = None) -> bool:
    """ORCH-2140: work on an open ticket began: Working or Waiting, a live helper, a task finished
    or a Send back."""
    from orch import tickets as core

    if ticket.get("status") not in ("open", "ready"):
        return True
    return bool(helper_state) or progress(ticket)["finished"] > 0 or core.changes_asked(ticket)


LOGIN_STOPPED = ("renew", "unreachable")  # a login or tool that stopped (Home: needWarnings().stopped)
_LOGIN_KINDS = ("login", "connection", "key", "tool")


def _login_name(item: dict) -> str:
    """ "GitHub login", "Company wiki connection": as Home names it (DashHelpers.needName)."""
    kind = item.get("kind") if item.get("kind") in _LOGIN_KINDS else "login"
    label = str(item.get("label") or item.get("name") or "").strip()
    low = label.lower()
    return label if low == kind or low.endswith(" " + kind) else f"{label} {kind}".strip()


def _login_words(item: dict) -> str:
    """The Blocked now row of a stopped login: "The Team portal login stopped working."
    (DashHelpers.needStoppedWord). The helper tool's own sign-in says "Your helper", never the tool's name,
    as Home does (home.js loginStoppedRow, R7.5): Usage and the phone show these words too (ORCH-4755)."""
    if item.get("helper") and item.get("helper") == item.get("name") and not item.get("approve"):
        from orch.health import never_signed_in

        if item.get("state") == "unreachable":
            return "Your helper cannot be reached."
        if never_signed_in(item):
            return "Your helper is not signed in yet."
        return "Your helper's sign-in stopped working."
    if item.get("approve") in ("new", "changed"):
        tail = " waits for you to allow it"
    elif item.get("approve") == "broken":
        tail = " cannot be read"
    elif item.get("state") == "unreachable":
        tail = " cannot be reached"
    else:
        from orch.health import never_signed_in

        if never_signed_in(item):  # ORCH-4159: as Home says it (ORCH-3402), never "stopped working"
            return (
                f"{str(item.get('label') or item.get('name') or 'Your helper').strip()} is not signed in yet."
            )
        tail = " stopped working"
    return f"The {_login_name(item)}{tail}."


def stopped_logins(doc) -> list[dict]:
    """The logins and tools that stopped, from the last login check (health.last): a helper tool's own
    only when it is the chosen one (Home: blockedLogins), so a workspace never hears about a tool it does not
    run."""
    items = doc.get("items") if isinstance(doc, dict) else doc
    out = []
    for i in items if isinstance(items, list) else []:
        if not isinstance(i, dict) or i.get("state") not in LOGIN_STOPPED:
            continue
        if i.get("helper") and not i.get("chosen"):
            continue
        out.append(i)
    return out


def stopped_services(rows) -> list[str]:
    """The background add-ons that should run but do not (one turned off on purpose is idle, not stopped)."""
    return [
        r["addon"]
        for r in rows or []
        if isinstance(r, dict)
        and isinstance(r.get("addon"), str)
        and r.get("running") is False
        and not r.get("idle")
    ]


def _broken_addon_rows(rows) -> list[dict]:
    """An add-on's own needs row that says something is broken and offers the fix (Home: W-054 A)."""
    import re

    return [
        r
        for r in rows or []
        if isinstance(r, dict)
        and isinstance(r.get("id"), str)
        and r.get("source") != "core"
        and re.fullmatch(r"[a-z][a-z0-9-]{1,31}", str(r.get("source") or ""))
        and r.get("tone") == "bad"
        and isinstance(r.get("actions"), list)
        and r["actions"]
    ]


def blocked(
    need: dict,
    stuck_ids: list[str],
    logins=None,
    services=None,
    rows=None,
    why: dict | None = None,
    signins=None,
    line: dict | None = None,
) -> dict:
    """ORCH-3401, the ONE Blocked count: Home's Blocked now card and its "N blocked", Insights' "Blocked
    now" and `orch counts` "Blocked:" all read it. One item per thing that stops work, in Home's order: a
    login or tool that stopped (logins: the last login check), the background add-ons that stopped (one item,
    as Home's one row), the helper line that stands still (line: standstill.line), an add-on's broken row, a
    helper that could not start, work that stopped (need: needs_you), then each
    blocked ticket (stuck_ids) that is not already one of those. A ticket is counted once.
    {count, items: [{kind, text?, ticket?, why?, row?, names?}], tickets: [the blocked tickets' ids]}."""
    items: list[dict] = []
    for i in stopped_logins(logins):
        items.append({"kind": "login", "name": str(i.get("name") or ""), "text": _login_words(i)})
    for r in signins or []:  # a service helpers use whose sign-in ran out (mcpwaits.rows, ORCH-4619)
        text = f"{r['label']} needs you to sign in again."
        items.append({"kind": "signin", "name": r["name"], "text": text})
    names = stopped_services(services)
    if names:
        items.append({"kind": "service", "names": names})
    if line:
        items.append({"kind": "line", "text": line["title"]})
    for r in _broken_addon_rows(rows):
        items.append({"kind": "addon", "row": r["id"], "text": str(r.get("text") or "")})
    held: set[str] = set()
    for i in need.get("items") or []:
        if i.get("start"):
            items.append({"kind": "start", "ticket": i["ticket"]})
        elif work_stopped(i):  # a result the Reviewer left is a card of Review
            items.append({"kind": "stopped", "ticket": i["ticket"], "row": i.get("row")})
        else:
            continue
        held.add(i["ticket"])
    for tid in stuck_ids:
        if tid not in held:
            items.append({"kind": "ticket", "ticket": tid, "why": (why or {}).get(tid)})
            held.add(tid)
    return {"count": len(items), "items": items, "tickets": [i["ticket"] for i in items if i.get("ticket")]}


@ticketindex.reuse()  # Monitor asks every few seconds: one look at the ticket files for all runs (ORCH-5790)
def live_runs(root) -> dict:
    """{ticket id: {running, state, helper}} for every run this workspace knows (runwatch.list_runs)."""
    from orch import runwatch

    out: dict = {}
    for r in runwatch.list_runs(root):
        st = r.get("state")
        out.setdefault(r["ticket"], {"running": st == "alive", "state": st, "helper": r.get("helper")})
    return out


def working_now(root) -> int:
    """ORCH-4161: the "N working" of every page (Live, the menu, Monitor), from the live runs alone: the
    helpers whose state is working or starting, as summary()["working"] counts them."""
    return sum(1 for r in live_runs(root).values() if helper(r) in WORKING)


@ticketindex.reuse()  # one look at the ticket files for the whole count
def now(root) -> dict:
    """summary over every ticket (as shown) and every live run of this workspace: `orch counts`."""
    from orch import history, needs, stuck, tickets

    shown = history.shown_json(root, tickets.list_all(root))
    try:
        rows = needs.needs(root)  # every needs row, as Home draws them: work that stopped and broken add-ons
    except Exception:  # noqa: BLE001 - an add-on that cannot answer: the core rows alone
        rows = stuck.rows(root, shown)
    c = summary(shown, live_runs(root), hidden=quiet(root, shown), stopped=rows, **blocked_inputs(root))
    return {**c, "broken_files": tickets.broken_files(root)}  # what these numbers leave out (ORCH-5108)


def blocked_inputs(root) -> dict:
    """{logins, services, signins, line}: the last login check, the background add-ons, the services helpers
    use whose sign-in ran out and the standing helper line of this workspace, the parts of the Blocked count
    no ticket holds (ORCH-3401). What cannot be read counts nothing."""
    from orch import health, mcpwaits, services, standstill

    logins = running = signins = line = None
    try:
        signins = mcpwaits.rows(root)
    except Exception:  # noqa: BLE001 - as below
        pass
    try:
        logins = health.last(root)
    except Exception:  # noqa: BLE001 - never checked or a broken file: no login counts
        pass
    try:
        running = services.workspace_rows(root)
    except Exception:  # noqa: BLE001 - as above
        pass
    try:
        line = standstill.now_standing(root)
    except Exception:  # noqa: BLE001 - as above
        pass
    return dict(logins=logins, services=running, signins=signins, line=line)  # keywords of summary()


def _on_screen(tickets: list[dict], per: dict, need: dict, rows) -> list[str]:
    """ORCH-1358: the tickets in no Space whose helper needs the person on its screen (an OK in the
    terminal) and that no item or needs row stands for already: Home counts them too (home.js needsToday)."""
    from orch import parked

    known = set(need["tickets"]) | {r.get("ticket") for r in rows or [] if isinstance(r, dict)}
    return [
        t["id"]
        for t in parked.without([t for t in tickets if isinstance(t, dict) and t.get("id") in per])
        if per[t["id"]]["helper"] == "you"
        and t["id"] not in known
        and t.get("status") not in (*OPEN_DONE, "review")
        and not space_of(t)
    ]


def summary(
    tickets: list[dict],
    runs: dict | None = None,
    now: datetime | None = None,
    hidden: dict | None = None,
    stopped: list | None = None,
    logins=None,
    services: list | None = None,
    line: dict | None = None,
    signins: list | None = None,
) -> dict:
    """Everything a page counts, from one pass: {needs_you, home, helpers: {state: n}, working, running,
    stuck, blocked, in_progress: [ids], not_started: [ids], tickets: {id: {step, progress, helper, stuck}}}.
    runs: {ticket id: run status dict}; stopped: the needs rows (stuck.rows, or every row of `orch needs`);
    logins: the last login check (health.last); services: the background add-ons (services.workspace_rows);
    line: the helper line when it stands still.
    home (ORCH-5469): {count, screen}: the number Home and the workspace switcher show, needs_you's outside
    plus the helpers that wait on their screen (_on_screen).
    stuck counts the blocked tickets only; blocked (ORCH-3401) is the one Blocked number every page shows."""
    runs = runs or {}
    per: dict[str, dict] = {}
    helpers = dict.fromkeys(HELPER_STATES, 0)
    stuck_ids: list[str] = []
    for t in tickets:
        if not isinstance(t, dict) or not _counts(t):
            continue
        run = runs.get(t["id"])
        h = helper(run)
        if h in ("idle", "stuck") and t.get("status") == "review":
            h = None  # a left-over session of a ticket in Review: its "Test results" row (ORCH-407)
        if h:
            helpers[h] += 1
        why = stuck(t, run, now)
        if why:
            stuck_ids.append(t["id"])
        per[t["id"]] = {"step": step(t), "progress": progress(t), "helper": h, "stuck": why}
    from orch import tickets as core

    need = needs_you(tickets, hidden, stopped)
    screen = _on_screen(tickets, per, need, stopped)
    waits = set(need["tickets"])
    in_progress, not_started = [], []
    for t in tickets:
        if not isinstance(t, dict) or t.get("id") not in per or t["id"] in waits:
            continue
        if t.get("status") in (*OPEN_DONE, "review") or core.is_hidden(t):
            continue
        (in_progress if started(t, per[t["id"]]["helper"]) else not_started).append(t["id"])
    return {
        "needs_you": need,
        "home": {"count": need["outside"] + len(screen), "screen": screen},
        "in_progress": in_progress,
        "not_started": not_started,
        "helpers": helpers,
        "working": sum(helpers[k] for k in WORKING),
        "running": sum(helpers.values()),  # every live helper process, whatever its state
        "stuck": len(stuck_ids),
        "stuck_tickets": stuck_ids,
        "blocked": blocked(
            need,
            stuck_ids,
            logins,
            services,
            stopped,
            {tid: per[tid]["stuck"] for tid in stuck_ids},
            signins=signins,
            line=line,
        ),
        "tickets": per,
    }

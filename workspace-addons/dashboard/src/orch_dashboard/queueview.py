"""The Queue tab of the Tickets page (ORCH-4520, owner approved draft B3 on ORCH-4507): what runs now, what starts
next and about when, the chains of tickets that start after another one, and the start settings.

Two parts, so the page's numbers can be tested without a workspace:
- `gather(root)` reads the facts from core once (the live helpers, the waiting line, the dispatcher's picks and
  its target, the tickets, the settings, the budget). Read only: it changes nothing.
- `build(facts)` is a pure function of those facts: the groups the page shows and one schedule for every start.

The schedule (`schedule`) is the one honest estimate: each helper that gets free takes one ticket, never more
helpers than the limits allow (the helper limit for every start, Helpers working at once and the budget start's target
for the starts orch makes by itself). A running ticket's time left comes from its own estimate minus the time it
has run; a ticket without one, or past it, has no time, and nothing after it gets one either ("time not known
yet" shows nothing). A ticket that starts after another one joins when that one is in Review; one that waits for
Done waits for a person, so it has no time.

Every unfinished ticket has one place (ORCH-4982): working, built (only the merge is left), in line, after another
ticket, at a set time, waiting for something else, needs you, or won't start by itself. What "built" means and what
a ticket waits for come from core (orch.standing), the one rule every page uses.
"""

from __future__ import annotations

import contextlib
import math
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from .actions import TICKET_REF

PRIORITIES = ("high", "normal", "low")
OPEN = ("open", "ready", "active", "waiting", "blocked", "review")  # a ticket nobody finished
STEP = 5  # minutes: every time is "about", so it is rounded to this
ID = re.compile(r"t_[a-z0-9]+")  # a ticket's internal id: never shown
MAX_ROWS = 200  # a page never lists more rows than this in one group


def _ts(v: object) -> float | None:
    if not isinstance(v, str) or not v:
        return None
    with contextlib.suppress(ValueError, TypeError):
        d = datetime.fromisoformat(v)
        return (d if d.tzinfo else d.replace(tzinfo=UTC)).timestamp()
    return None


def _open_q(t: dict) -> str | None:
    for q in t.get("questions") or []:
        if isinstance(q, dict) and q.get("answer") is None and not q.get("taken_back"):
            return q.get("id") if isinstance(q.get("id"), str) else ""
    return None


def _estimate(t: dict) -> float | None:
    """The ticket's own estimate in minutes: the middle of its range, else its one number."""
    e = t.get("estimate")
    if not isinstance(e, dict):
        return None
    hi, lo = e.get("minutes"), e.get("minutes_low")
    if not isinstance(hi, int | float) or isinstance(hi, bool) or hi <= 0:
        return None
    if isinstance(lo, int | float) and not isinstance(lo, bool) and 0 < lo <= hi:
        return (lo + hi) / 2
    return float(hi)


def _repeat(t: dict) -> dict | None:
    """A repeat an add-on runs ({cron, next_run}), as data.py reads it for Ongoing; None when it has none."""
    for b in (t.get("ext") or {}).values():
        if isinstance(b, dict) and b.get("recurring") is True:
            if b.get("paused") is True:
                return None
            return {
                k: b[k] for k in ("cron", "next_run", "tz") if isinstance(b.get(k), str) and len(b[k]) <= 100
            }
    return None


def _paused(t: dict) -> bool:
    return any(
        isinstance(b, dict) and b.get("recurring") is True and b.get("paused") is True
        for b in (t.get("ext") or {}).values()
    )


def _elsewhere(root: Path, t: dict) -> str | None:
    """A Working ticket none of orch's helpers holds a place for: 'own' (a session outside orch's runs, or a run
    that does not count, works on it), 'person' (a person does), None (nobody: its helper is gone)."""
    from orch import holders, runs

    if runs.snapshot(root, t["id"]).held or holders.working(root, t["id"]):
        return "own"
    owner = t.get("owner")
    return "person" if isinstance(owner, str) and owner.strip() and not owner.startswith("agent:") else None


# a start held until a time (startask.hold) comes back as a wait for that time (ORCH-6729)
TIME_WAIT = {"kind", "until", "ref", "hold", "at", "was"}


def _put_back(t: dict) -> list[dict] | None:
    """What sets every wait of this Waiting ticket again, for the Undo of Don't start by itself (ORCH-4846): the
    time first ({until, ref?}: ticket.patch), then each ticket ({on, event, workspace?}: ticket.wait). None when one
    of them cannot be set again from the page (a pull request, something outside, a field not known here); the
    page then offers no Undo."""
    head = t.get("waiting_on")
    waits = t.get("waits") if isinstance(t.get("waits"), list) and t.get("waits") else [head]
    times, others = [], []
    for w in waits:
        if not isinstance(w, dict):
            return None
        if w.get("kind") == "time" and set(w) <= TIME_WAIT and isinstance(w.get("until"), str):
            times.append({k: w[k] for k in ("until", "ref") if w.get(k)})
        elif (
            w.get("kind") == "ticket"
            and set(w) <= {"kind", "ref", "on", "at", "workspace"}
            and w.get("on") in ("review", "done")
            and TICKET_REF.fullmatch(str(w.get("ref") or ""))
        ):
            others.append(
                {"on": w["ref"], "event": w["on"]}
                | ({"workspace": w["workspace"]} if w.get("workspace") else {})
            )
        else:
            return None
    return times + others if len(times) <= 1 else None


# ---------------------------------------------------------------- reading


def gather(root: Path, now: float | None = None) -> dict | None:
    """Every fact the Queue tab needs, read once from core. None with an older core."""
    try:
        from orch import config, dispatcher, mergequeue, runs_live, standing
        from orch import tickets as core
    except ImportError:
        return None
    now = time.time() if now is None else now
    alive = runs_live.helpers_alive(root)
    quiet = set()
    for r in alive:
        with contextlib.suppress(Exception):
            if runs_live.quiet_long(root, r, now):
                quiet.add(r.get("ticket"))
    running = []
    for r in alive:
        live = r.get("live") or {}
        running.append(
            {
                "id": r.get("ticket"),
                "state": "quiet" if r.get("ticket") in quiet else str(live.get("state") or "working"),
                "since": live.get("since"),
                "started_at": r.get("started_at"),
            }
        )
    line = []
    for tid, prio in runs_live.waiting_line(root):
        line.append({"id": tid, "priority": prio, "by_hand": runs_live.by_hand(root, tid)})
    picks = []
    with contextlib.suppress(Exception):
        picks = [{"id": c["ticket"], "rank": c.get("rank")} for c in dispatcher.candidates(root)]
    on = config.dispatcher_on(root)
    target = None
    with contextlib.suppress(Exception):
        target = dispatcher.target(root, now)
    budget = None
    with contextlib.suppress(Exception):
        budget = dispatcher.budget_summary(root, now)
        if budget is not None:
            resets = [
                x
                for a in dispatcher.in_use(dispatcher.budget_accounts(root, now))
                if (x := _ts(a.get("week_resets_at"))) is not None and x > now
            ]
            budget = {**budget, "resets_at": _iso(min(resets)) if resets else None}
    held_line = None
    with contextlib.suppress(Exception):
        st = runs_live.line_status(root)
        held_line = st.get("why") if st else None
    shown = {r["id"] for r in running} | {x["id"] for x in line} | {x["id"] for x in picks}
    rows, unlisted = [], []
    for t in core.list_all(root):
        if not isinstance(t, dict):
            continue
        if t.get("status") not in OPEN and t.get("id") not in shown:
            unlisted.append(t)
            continue
        why = by = None
        if t["id"] not in shown and t.get("status") == "active":
            by = "own"  # unreadable run facts never say that a helper is gone
            with contextlib.suppress(Exception):
                by = _elsewhere(root, t)
        if t["id"] not in shown and t.get("status") in ("ready", "open"):
            with contextlib.suppress(Exception):
                why = dispatcher.why_not(root, t, {x["id"] for x in line})
                if why == getattr(dispatcher, "KEPT_OPEN", ""):
                    unlisted.append(t)  # a standing ticket with nothing to do is no work (Tickets: Ongoing)
                    continue
        rows.append(
            {
                "id": t["id"],
                "key": t.get("key") or t["id"],
                "title": str(t.get("title") or "")[:300],
                "status": t.get("status"),
                "priority": core.priority(t),
                "revision": t.get("revision"),
                "due": t.get("due") if isinstance(t.get("due"), str) else None,
                "waiting_on": t.get("waiting_on") if isinstance(t.get("waiting_on"), dict) else None,
                "waits": t.get("waits") if isinstance(t.get("waits"), list) else None,
                "question": _open_q(t),
                "estimate": _estimate(t),
                "repeat": _repeat(t),
                "why_not": why,
                "built": standing.built(t),
                "trouble": standing.pull_trouble(t),
                "reason": standing.wait_reason(t),
                "by": by,
                "paused": _paused(t),
            }
        )
    runs_here = None  # ORCH-5761: something here starts tickets by itself; None: an older core
    with contextlib.suppress(Exception):
        from orch import ownpasses

        runs_here = ownpasses.runs_here(root)
    came = (
        False  # ORCH-5821: the switch came with the files: it starts nothing until a person turns it on here
    )
    with contextlib.suppress(Exception):
        came = "workflow.dispatcher" in ownpasses.not_here(root)
    starts = None  # #6484: an add-on here starts a waiting ticket (ORCH-5105); None: an older core
    with contextlib.suppress(Exception):
        from orch import startwhen

        starts = startwhen.starts_waits(root)
    merges = False
    with contextlib.suppress(Exception):  # two queues at once: no word about who merges
        merges = mergequeue.Queue(root).provider is not None
    # a Done or Dropped ticket that a listed one waits for: only its name and state are needed (ORCH-4959, ORCH-5291)
    waited = {str((r["waiting_on"] or {}).get("ref") or "").lower() for r in rows}
    others = [
        {
            "id": t["id"],
            "key": t.get("key") or t["id"],
            "title": str(t.get("title") or "")[:300],
            "status": t.get("status"),
        }
        for t in unlisted
        if isinstance(t.get("id"), str) and {t["id"], str(t.get("key")).lower()} & waited
    ]
    return {
        "now": now,
        "settings": {
            "dispatcher": on,
            "auto_max": config.auto_max(root),
            "live_max": runs_live.max_live(root),
            "budget_cap": config.budget_cap_percent(root),
            "prepare_on_save": config.prepare_on_save_on(root),
            "runs": runs_here,
            **({"not_here": ["workflow.dispatcher"]} if came else {}),
        },
        "target": target,
        "budget": budget,
        "line_why": held_line,
        "running": running,
        "line": line,
        "picks": picks,
        "tickets": rows,
        "others": others,
        "merge_queue": merges,
        "starts_waits": starts,
    }


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------- the schedule


def schedule(running: list[dict], pend: list[dict], all_max: float, auto_max: float) -> dict[str, int]:
    """Minutes from now each waiting start begins, for the ones that have a time.
    running: [{"id", "left": minutes or None, "auto": counts for the starts orch makes by itself}]
    pend: in the order they start, [{"id", "ready": minutes it may start from, "auto": started by orch itself,
    "cap": the budget start's own target or None}]. A helper that gets free takes the first pending start
    that may go; nothing ever goes above the helper limit (all_max) or, for orch's own starts, Helpers working at once
    (auto_max) and its target. A start whose helper's time is not known frees nobody later."""
    ends = sorted((r["left"], bool(r.get("auto", True))) for r in running if r.get("left") is not None)
    all_n = len(running)
    auto_n = sum(1 for r in running if r.get("auto", True))
    times = sorted({0, *(e[0] for e in ends), *(p["ready"] for p in pend)})
    out: dict[str, int] = {}
    i = 0
    for t in times:
        while i < len(ends) and ends[i][0] <= t:
            all_n -= 1
            auto_n -= 1 if ends[i][1] else 0
            i += 1
        went = True
        while went:
            went = False
            for p in pend:
                if p["id"] in out or p["ready"] > t or all_n >= all_max:
                    continue
                if p.get("auto"):
                    most = min(auto_max, p["cap"]) if p.get("cap") is not None else auto_max
                    if auto_n >= most:
                        continue
                all_n += 1
                auto_n += (
                    1  # Helpers working at once counts every helper at work, a person's own too (ORCH-4530)
                )
                out[p["id"]] = int(t)
                went = True
                break
    return out


def _rank(p: object) -> int:
    """0 high, 1 normal, 2 low; anything else counts as normal."""
    return PRIORITIES.index(p) if p in PRIORITIES else 1


def _about(m: float) -> int:
    """Minutes rounded to STEP, at least STEP: every time is an estimate."""
    return max(STEP, int(math.ceil(m / STEP) * STEP))


# ---------------------------------------------------------------- the page


def build(f: dict) -> dict:
    """The Queue tab's data from gather()'s facts. Pure: the same facts give the same page."""
    now = float(f.get("now") or time.time())
    s = dict(f.get("settings") or {})
    tg = f.get("target") or {}
    by_id = {t["id"]: t for t in f.get("tickets") or []}
    by_key = {str(t.get("key")).lower(): t["id"] for t in f.get("tickets") or []}

    def ref(t: dict | None) -> dict:
        t = t or {}
        return {k: t.get(k) for k in ("id", "key", "title", "revision", "priority")}

    # ---- working now
    run_rows, left_of = [], {}
    for r in f.get("running") or []:
        t = by_id.get(r.get("id"))
        if t is None:  # an unreadable ticket still holds a helper place
            t = {"id": r.get("id"), "key": r.get("id"), "title": r.get("id"), "estimate": None}
        left, quiet_min = None, None
        if r.get("state") == "quiet":
            since = _ts(r.get("since"))
            quiet_min = int((now - since) // 60) if since else None
        else:
            est, began = t.get("estimate"), _ts(r.get("started_at"))
            if est is not None and began is not None:
                rest = est - (now - began) / 60
                left = _about(rest) if rest > 0 else None
        left_of[t["id"]] = left
        run_rows.append({**ref(t), "state": r.get("state"), "left": left, "quiet_min": quiet_min})
    running_ids = {r["id"] for r in run_rows}

    # ---- the waiting line (starts that wait for a place), then the dispatcher's picks
    st_on = bool(s.get("dispatcher"))
    held = tg.get("held")
    # on, but nothing here looks for the next ticket (ORCH-5761), or no person turned it on here (ORCH-5821)
    idle = ("idle" if s.get("runs") is False else "here" if s.get("not_here") else "") if st_on else ""
    aim = tg.get("target") if st_on and not held and not idle else 0
    line_rows = []
    for x in f.get("line") or []:
        t = by_id.get(x["id"])
        if t is None or x["id"] in running_ids:
            continue
        line_rows.append(
            {**ref(t), "source": "line", "by_hand": bool(x.get("by_hand")), "priority": x["priority"]}
            | ({"trouble": t["trouble"]} if t.get("trouble") else {})
        )
    in_line = {x["id"] for x in line_rows}
    for x in f.get("picks") or []:
        t = by_id.get(x["id"])
        if t is None or x["id"] in in_line or x["id"] in running_ids:
            continue
        line_rows.append(
            {**ref(t), "source": "pick", "by_hand": False, "run": x.get("rank") == "run", "due": t.get("due")}
            | ({"trouble": t["trouble"]} if t.get("trouble") else {})
        )
    in_line |= {x["id"] for x in line_rows}

    # ---- start after another ticket, at a set time, needs you, won't start by itself
    after_rows, timed_rows, need_rows, wont_rows, backlog = [], [], [], [], 0
    built_rows, wait_rows, own_rows = [], [], []

    def waits(t: dict, reason: str) -> None:
        w = t.get("waiting_on") or {}
        row = {**ref(t), "reason": reason, "trouble": t.get("trouble")}
        # its own words, but never a hold's (they carry raw numbers) and never a link or an id
        if reason == "other" and w.get("kind") == "external" and not w.get("hold"):
            row["what"] = str(w.get("ref") or "")[:120]
        if reason == "pr":
            m = re.search(r"/pull/(\d+)", str(w.get("ref") or ""))
            row["number"] = int(m.group(1)) if m else None
        wait_rows.append(row)

    for t in f.get("tickets") or []:
        tid, w = t["id"], t.get("waiting_on") or {}
        if tid in running_ids or tid in in_line:
            continue
        # a question in Backlog asks nothing now (ORCH-5633): the ticket counts under Backlog, as the list says
        asks = t.get("status") not in ("open", "review") or (t.get("status") == "review" and t.get("built"))
        if t.get("question") is not None and asks:
            need_rows.append({**ref(t), "why": "question", "question": t.get("question")})
            continue
        if t.get("built"):
            built_rows.append(ref(t))
            continue
        if t.get("status") == "review":
            waits(t, "pr" if t.get("trouble") else "review")
            continue
        if t.get("status") == "waiting" and w.get("kind") == "ticket":
            on = str(w.get("ref") or "")
            on_id = on if on in by_id else by_key.get(on.lower())
            after_rows.append(
                {
                    **ref(t),
                    "on": on_id,
                    "on_key": on,
                    "event": w.get("on") or "review",
                    # ORCH-5474: a change of this wait keeps its workspace and the other waits of the ticket
                    "workspace": w.get("workspace") or None,
                    "more": sum(1 for x in t.get("waits") or [] if isinstance(x, dict) and x != w),
                    "put_back": _put_back(t),
                }
            )
            continue
        if t.get("status") == "waiting" and w.get("kind") == "time":
            timed_rows.append({**ref(t), "at": w.get("until"), "repeat": None, "put_back": _put_back(t)})
            continue
        if t.get("repeat") is not None:
            timed_rows.append(
                {**ref(t), "at": t["repeat"].get("next_run"), "repeat": t["repeat"].get("cron")}
            )
            continue
        why = t.get("why_not")
        if t.get("status") == "open":
            backlog += 1
        elif t.get("status") == "active":
            if t.get("by") == "own":
                own_rows.append({**ref(t), "state": "own", "left": None, "quiet_min": None})
            elif t.get("by") == "person" or t.get("paused"):
                kind = "person" if t.get("by") == "person" else "paused"
                wont_rows.append({**ref(t), "why": "", "kind": kind})
            else:
                need_rows.append({**ref(t), "why": "gone"})
        elif t.get("status") == "ready":
            # no reason and still not in line: it changed while the page was read, the next read has it
            wont_rows.append({**ref(t), "why": why or "", "kind": _wont_kind(why or "")})
        elif t.get("reason") in ("start", "signin"):
            need_rows.append({**ref(t), "why": t["reason"]})
        else:
            waits(t, t.get("reason") or "other")
    for r in run_rows:
        if r["state"] == "quiet":
            # the row itself, not by_id: the ticket may be one the list cannot read (ORCH-4846)
            need_rows.append({**ref(r), "why": "quiet", "quiet_min": r["quiet_min"]})

    # ---- the name of the ticket each one waits for, also when it is not on this page: never a bare id (ORCH-4959)
    named = {t["id"]: t for t in [*(f.get("others") or []), *by_id.values()]}
    id_of = {str(t.get("key")).lower(): i for i, t in named.items()}
    for a in after_rows:
        on = a["on_key"]
        if (by_id[a["id"]].get("waiting_on") or {}).get("workspace"):
            a["on"] = None  # a ticket of another workspace: the same number here is a different ticket
        else:
            a["on"] = on if on in named else id_of.get(on.lower())
        t = named.get(a["on"]) or {}
        a["on_backlog"] = t.get("status") == "open"  # nothing starts it, so nothing after it starts either
        a["on_revision"] = t.get("revision")  # for its Move to To do, also before the state lists it
        key = str(t.get("key") or "")
        a["on_ticket"] = None if not key or ID.fullmatch(key) else key  # the key a person knows, never the id
        a["on_title"] = t.get("title") or a["on_ticket"] or ("" if ID.fullmatch(on) else on)
        a["on_status"] = t.get("status")

    # ---- one schedule for every start
    limit = s.get("live_max") or math.inf
    auto_max = s.get("auto_max") or 3
    pend, first_auto_normal = [], None
    for i, x in enumerate(line_rows):
        if x["source"] == "pick" and not aim:
            x["off"] = "auto_off" if not st_on else idle or "held"
            continue
        if first_auto_normal is None and not x["by_hand"] and _rank(x.get("priority")) >= 1:
            first_auto_normal = i
        pend.append(
            {
                "id": x["id"],
                "ready": 0,
                "auto": not x["by_hand"],
                "cap": aim if x["source"] == "pick" else None,
                "pos": i,
            }
        )
    base = len(line_rows) if first_auto_normal is None else first_auto_normal
    for a in after_rows:
        left = left_of.get(a["on"]) if a["event"] == "review" else None
        if left is not None and f.get("starts_waits") is not False:  # nothing starts it: no time (#6484)
            pend.append(
                {"id": a["id"], "ready": left, "auto": True, "cap": None, "pos": base - 0.5 + left / 100000}
            )
    pend.sort(key=lambda p: p["pos"])
    run_auto = [
        {"id": r["id"], "left": left_of.get(r["id"]), "auto": r["state"] != "quiet"} for r in run_rows
    ]
    at = schedule(run_auto, pend, limit, auto_max)
    for x in line_rows + after_rows:
        if x["id"] in at:
            x["at"] = max(1, at[x["id"]])

    # a built ticket has its own card, also while orch would give it a helper again (which counts above, so the
    # times stay true); a person's own start of one stays in line: they asked for it
    is_built = {x["id"] for x in line_rows if by_id[x["id"]].get("built") and not x["by_hand"]}
    built_rows = [ref(by_id[x["id"]]) for x in line_rows if x["id"] in is_built] + built_rows
    line_rows = [x for x in line_rows if x["id"] not in is_built]
    for i, x in enumerate(line_rows):
        x["place"] = i + 1
    chained = {a["id"] for a in after_rows}
    nxt = min(
        (x for x in line_rows + after_rows if x.get("at") is not None), key=lambda x: x["at"], default=None
    )
    return {
        "settings": s,
        "target": {k: tg.get(k) for k in ("target", "helpers", "most", "held", "why", "pace")}
        if tg
        else None,
        "budget": f.get("budget"),
        "line_why": f.get("line_why"),
        "full": bool(s.get("live_max")) and len(run_rows) >= s["live_max"],
        "running": (run_rows + own_rows)[:MAX_ROWS],
        "built": built_rows[:MAX_ROWS],
        "merge_queue": bool(f.get("merge_queue")),
        "waits": wait_rows[:MAX_ROWS],
        "line": line_rows[:MAX_ROWS],
        "after": after_rows[:MAX_ROWS],
        "timed": sorted(timed_rows, key=lambda x: x.get("at") or "9")[:MAX_ROWS],
        "needs": need_rows[:MAX_ROWS],
        "wont": wont_rows[:MAX_ROWS],
        "backlog": backlog,
        "next": {"id": nxt["id"], "at": nxt["at"]} if nxt else None,
        "follow": len(chained),
    }


WONT = {
    "a person stopped its helper": "stopped",
    "a person holds it": "person",
    "its run is not active": "run",
    "it runs on its own schedule": "schedule",
}


def _wont_kind(why: str) -> str:
    return WONT.get(why, "other")


def load_queue(root: Path) -> dict | None:
    """GET /api/queue: the Queue tab's data, or None with an older core."""
    f = gather(root)
    return None if f is None else build(f)

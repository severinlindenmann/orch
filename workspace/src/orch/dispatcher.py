"""The dispatcher (ORCH-507): keep a target number of helpers working, without an AI call.

Off until the owner turns it on (`orch config set workflow.dispatcher on`). Each `orch run tend` pass then:

1. Works out the target. Settings > Limits > Helpers working at once (`workspace.auto_max`, N, default 3:
   ORCH-4530, one number in place of the dispatcher's own `workflow.dispatcher_helpers` that auto_max used to
   cap silently) helpers work while the weekly budget is on pace or behind. The pace is the budget left
   divided by the share of the week left, over the subscription helpers use now (the row marked active;
   every row an add-on reports when none is marked), aiming at `workflow.budget_cap_percent` (default 100 %)
   at each reset (ORCH-4211): ahead of pace the target falls below N; the active account's week used up to
   the cap makes it 0, and so do every account's 5-hour window full or every account at a limit (helpers
   may switch to any account, so these look at all rows at their own caps). Unknown budget: N. Never more
   than N, the helper limit (`workspace.live_max`) or 20 (config.HELPERS_MOST).
2. Holds every new start while automation is paused, a usage-limit stop is noted, the computer is busy
   (runs_live.busy_words, the one rule) or the disk is almost full.
3. Starts tickets while fewer helpers work than the target: the ticket's priority first (high, normal,
   low; ORCH-813), then work of a started Factory run, then Ready; inside each, the earliest due date,
   then the oldest. Without a priority set the order is as before. A ticket in Backlog is never picked
   (ORCH-2502: people keep work for later there on purpose; it starts when a person starts it or moves
   it to Ready), except the work of a Factory run a person started. A ticket with an open question, a
   wait, its own schedule, a person as owner, a person's stop or a place in the line is never picked. It
   never stops a helper: above the target, helpers finish on their own.

With more pull requests in the merge queue than `workflow.queue_builds` (default 30), builds are left out of
that line; reviews, cause-finding and work already begun go on (ORCH-5932, worklimits.py).

Before that, only when the owner set `workflow.ready_low` (ORCH-4652, default 0 = off): with fewer tickets
than that ready to start, up to `workflow.ready_fill` (default 8) move from Backlog to Ready, see refill().

Budget numbers come from any add-on that writes `.orch/addons/<name>/budget.json` (the Usage add-on does,
from its 30-second look); core never reads an add-on's own files. Schema `orch.budget/1`:

    {"schema": "orch.budget/1", "at": "<UTC ISO>", "accounts": [
        {"week_used": 40.0, "week_cap": 100.0, "week_resets_at": "<UTC ISO>",
         "short_used": 12.0, "short_cap": 100.0, "short_resets_at": "<UTC ISO>", "active": true,
         "account": "<label>", "provider": "<name>", "read_at": "<UTC ISO>"}],
     "tools": [{"agent": "<helper tool>", "used": 27.0, "read_at": "<UTC ISO>"}],
     "more": [{"account": "<label>"}]}

`account`, `provider`, `read_at` (when the numbers were read at the provider) and `tools` (helper tools on
their own login, their fullest window) are optional (ORCH-4784): they end a usage-limit hold early
(limitstop._room) and never change the pace. `more` (accounts without a week, such as an API credit, that a
helper can run on) keeps budget_hold from holding every start while one of them may have room.
`short_resets_at` is optional (ORCH-2878). A window whose reset time has passed has room again until the next
reading says otherwise, so starts resume by themselves at the reset even when the numbers lag.
A file older than BUDGET_FRESH_SECONDS counts as unknown. Every start is a line in the ticket's history.

A build ticket that waits because every place here is taken goes to a spare computer when the person set one
up (run, spare_auto; ORCH-5363).

While every account is at its weekly or 5-hour limit, no helper starts by itself at all (budget_hold,
runs_live._held): starts wait in line and go by themselves after the first reset. A person's own start is not
held (R8.6). The Usage add-on says it once on the dashboard and the phone (its all-at-limit card).
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import time
from datetime import datetime
from pathlib import Path

from orch import brake, config, history, holders, runs, runs_live, startnote, startrule, tickets, worklimits
from orch.errors import Refused

BY = "agent:dispatcher"
WEEK_HOURS = 168.0
BUDGET_FRESH_SECONDS = 15 * 60
BUDGET_AHEAD_SECONDS = 60  # written after the caller took its `now` (it may wait for a lock): still counts
BUDGET_MAX_BYTES = 64 * 1024
MAX_STARTS = 2  # at most this many new helpers per pass: the load of a new helper shows a little later
HARD_MAX = config.HELPERS_MOST
PICKABLE = ("ready", "open")  # Ready; Backlog only for the work of a started Factory run (candidates)


def _ts(iso: object) -> float | None:
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _num(v: object) -> float | None:
    """A finite number, else None (a bool, text, NaN, infinity or an int too big for a float is no number)."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


# ---------------------------------------------------------------- budget


def budget_accounts(root: Path, now: float | None = None, part: str = "accounts") -> list[dict]:
    """Every fresh account row from `.orch/addons/*/budget.json`; [] when none is fresh (budget unknown).
    part "tools" (helper tools on their own login) and "more" (other accounts a helper can run on): rows that
    never count for the pace."""
    now = time.time() if now is None else now
    out: list[dict] = []
    base = root / ".orch" / "addons"
    for f in sorted(base.glob("*/budget.json")) if base.is_dir() else []:
        try:
            if f.is_symlink() or f.stat().st_size > BUDGET_MAX_BYTES:
                continue
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("schema") != "orch.budget/1":
            continue
        at = _ts(data.get("at"))
        if at is None or not -BUDGET_AHEAD_SECONDS <= now - at <= BUDGET_FRESH_SECONDS:
            continue
        rows = data.get(part)
        number = {"accounts": "week_used", "tools": "used"}.get(part)
        for a in rows if isinstance(rows, list) else []:
            if isinstance(a, dict) and (number is None or _num(a.get(number)) is not None):
                out.append(a)
    return out


def at_limit(a: dict) -> bool:
    """The account row's last reading is at its weekly or 5-hour limit."""
    for used, cap in (("week_used", "week_cap"), ("short_used", "short_cap")):
        u, c = _num(a.get(used)), _num(a.get(cap))
        if u is not None and u >= (100.0 if c is None or c <= 0 else min(c, 100.0)):
            return True
    return False


def in_use(accounts: list[dict]) -> list[dict]:
    """ORCH-4211: the accounts helpers run on now (a row the add-on marks `"active": true`), else every row
    (an add-on that does not say which is active). A parked account's spare budget is not the active one's."""
    active = [a for a in accounts if a.get("active") is True]
    return active or accounts


def pace(accounts: list[dict], now: float, cap_percent: float = 100.0) -> dict | None:
    """{"ratio": budget left / budget the time left would use on pace, "used": combined week %, "short_full":
    every account reports its 5-hour window used up, "none_free": every account is at its week or 5-hour
    limit}, or None when nothing is known. ratio 1.0 = on pace. `cap_percent` (workflow.budget_cap_percent)
    lowers every account's weekly cap: the pace then aims at that much by each reset."""
    left = want = cap_sum = used_sum = full_sum = 0.0
    short_full = blocked = 0
    for a in accounts:
        used = max(0.0, _num(a.get("week_used")) or 0.0)
        cap = _num(a.get("week_cap"))
        cap = 100.0 if cap is None or cap <= 0 else min(cap, 100.0)
        full, cap = cap, min(cap, cap_percent)
        reset = _ts(a.get("week_resets_at"))
        week_over = reset is not None and reset <= now  # the week reset already: room again (ORCH-2878)
        share = 1.0 if reset is None else min(1.0, max(0.0, (reset - now) / 3600.0 / WEEK_HOURS))
        if week_over:
            # a reading from before that reset says nothing about the new week: none of it is used, as for the
            # 5-hour window below (a lagging 100 % read "used up" and the target was 0 until the next reading)
            used = 0.0
        left += max(0.0, cap - used)
        want += cap * share
        cap_sum += cap
        full_sum += full
        used_sum += min(used, full)  # "used" stays the week % people see, the cap only moves the aim
        s_used, s_cap = _num(a.get("short_used")), _num(a.get("short_cap"))
        s_reset = _ts(a.get("short_resets_at"))
        if s_used is not None and s_reset is not None and s_reset <= now:
            s_used = 0.0  # the 5-hour window reset already
        s_full = False
        if s_used is not None:
            s_cap = 100.0 if s_cap is None or s_cap <= 0 else s_cap
            s_full = s_used >= s_cap
            short_full += s_full
        blocked += s_full or (used >= cap and not week_over)  # this account cannot take a helper now
    if not cap_sum:
        return None
    if left <= 0:
        ratio = 0.0
    elif want <= 0:
        ratio = float("inf")  # every reset is now: whatever is left is free to use
    else:
        ratio = left / want
    return {
        "ratio": ratio,
        "used": round(100.0 * used_sum / full_sum, 1),
        "short_full": short_full == len(accounts),  # an account with no 5-hour number may still have room
        # every account at one of its limits (one at its week, another at its 5 hours): none can run a helper
        "none_free": blocked == len(accounts),
    }


def free_at(accounts: list[dict], now: float) -> float | None:
    """When the first account has room again (its blocking windows all reset), or None when unknown."""
    best = None
    for a in accounts:
        used, cap = _num(a.get("week_used")) or 0.0, _num(a.get("week_cap"))
        cap = 100.0 if cap is None or cap <= 0 else min(cap, 100.0)
        s_used, s_cap = _num(a.get("short_used")), _num(a.get("short_cap"))
        s_cap = 100.0 if s_cap is None or s_cap <= 0 else s_cap
        at = []
        if used >= cap:
            at.append(_ts(a.get("week_resets_at")))
        if s_used is not None and s_used >= s_cap:
            at.append(_ts(a.get("short_resets_at")))
        if not at or None in at:
            continue
        t = max(at)  # type: ignore[type-var]
        if t > now and (best is None or t < best):
            best = t
    return best


def _more(root: Path, now: float) -> bool:
    """ORCH-4784: an add-on has more than the accounts it reports (an API credit a helper can run on): it says
    at the start itself whether that one has room."""
    return bool(budget_accounts(root, now, "more"))


def budget_hold(root: Path, now: float | None = None, own_login: bool = False) -> str | None:
    """ORCH-2878: why no helper may start by itself now because every account is at its weekly or 5-hour limit
    (plain words, with the first reset when known), else None. Unknown budget never holds.
    own_login: the start asks no add-on (Prepare), so an account beside the subscriptions is no way out."""
    now = time.time() if now is None else now
    accounts = budget_accounts(root, now)
    p = pace(accounts, now)
    if p is None or not p["none_free"] or (not own_login and _more(root, now)):
        return None
    when = free_at(accounts, now)
    tail = f" until {datetime.fromtimestamp(when).astimezone().strftime('%a %H:%M')}" if when else ""
    return f"every account is at its weekly or 5-hour limit{tail}"


def budget_summary(root: Path, now: float | None = None) -> dict | None:
    """Budget for this workspace (Settings > Limits, ORCH-4150): the week of the accounts helpers use now, as
    the dispatcher paces it: {"used": combined week %, "word": "on pace" | "behind pace" | "ahead of pace" |
    "used up", "accounts": n}. None while no add-on reports a fresh budget (then each account keeps its own
    limit). Read only: the limits themselves are set in Usage."""
    now = time.time() if now is None else now
    rows = in_use(budget_accounts(root, now))
    p = pace(rows, now, float(config.budget_cap_percent(root)))
    if p is None:
        return None
    r = p["ratio"]
    word = (
        "used up" if r <= 0 else "on pace" if 0.9 <= r <= 1.1 else "behind pace" if r > 1 else "ahead of pace"
    )
    return {"used": round(float(p["used"]), 1), "word": word, "accounts": len(rows)}


def target(root: Path, now: float | None = None, load=None) -> dict:
    """{"target": n, "helpers": H, "most": cap, "pace": ratio or None, "used": % or None, "held": plain
    reason a new start waits or None, "why": one plain line}."""
    now = time.time() if now is None else now
    h = config.auto_max(root)
    most = min(h, HARD_MAX, runs_live.max_live(root) or HARD_MAX)
    accounts = budget_accounts(root, now)
    p = pace(in_use(accounts), now, float(config.budget_cap_percent(root)))
    if p is not None:  # the limits: any account helpers could switch to still has room
        whole = pace(accounts, now)
        if whole is not None:
            p["short_full"], p["none_free"] = whole["short_full"], whole["none_free"]
    if p is None:
        n, why = h, f"budget unknown: {h} helpers"
    elif p["short_full"]:
        n, why = 0, "every 5-hour window is used up"
    elif p["none_free"]:
        n, why = 0, "every account is at its weekly or 5-hour limit"
    elif p["ratio"] <= 0:
        n, why = 0, f"the weekly budget is used up ({p['used']:g} %)"
    else:
        n = most if p["ratio"] == float("inf") else int(round(h * p["ratio"]))  # inf: the reset is now
        word = "on pace" if 0.9 <= p["ratio"] <= 1.1 else "behind pace" if p["ratio"] > 1 else "ahead of pace"
        why = f"weekly budget {p['used']:g} % used, {word}"
    n = max(0, min(n, most))
    held = None
    if brake.paused(root) is not None:
        held = "automation is paused"
    else:
        from orch import limitstop

        held = (
            limitstop.held_words(root)
            or runs_live._pressure(root)
            or runs_live.busy_words(own=True, load=load)
        )
    return {
        "target": n,
        "helpers": h,
        "most": most,
        "pace": None if p is None else (None if p["ratio"] == float("inf") else round(p["ratio"], 2)),
        "used": None if p is None else p["used"],
        "held": held,
        "why": why,
    }


# ---------------------------------------------------------------- the line


def _factory_work(t: dict, root: Path) -> bool:
    """Work of a running order. A crew's cached role alone never restarts an order kept for later."""
    for namespace, v in (t.get("ext") or {}).items():
        if not isinstance(v, dict):
            continue
        if v.get("role") == "order":
            if t.get("status") in ("ready", "active") and v.get("stage") == "running":
                return True
        elif v.get("role") == "crew":
            try:
                order = tickets.load(root, v.get("order"))
            except (Refused, OSError, ValueError, TypeError):
                continue
            state = (order.get("ext") or {}).get(namespace) or {}
            if (
                order.get("status") in ("ready", "active")
                and isinstance(state, dict)
                and state.get("role") == "order"
                and state.get("stage") == "running"
                and history.status_here(root, order)  # ORCH-5298: an order sync moved starts no crew here
            ):
                return True
    return False


def _scheduled(t: dict) -> bool:
    """An add-on starts this ticket on its own schedule (a repeat or a script)."""
    from orch import addons

    return addons.scheduled_by_addon(t)


def _open_question(t: dict) -> bool:
    return any(
        isinstance(q, dict) and q.get("answer") is None and not q.get("taken_back")
        for q in t.get("questions") or []
    )


def _person_owner(t: dict) -> bool:
    o = t.get("owner")
    return isinstance(o, str) and bool(o.strip()) and not o.startswith("agent:")


def _held_by_person(root: Path, tid: str) -> bool:
    with contextlib.suppress(Exception):
        mark = runs_live._held_mark(root, tid)  # a stop no run followed, or one that still holds input
        return mark is not None and (mark.get("ran") is not True or bool(mark.get("ids")))
    return False


NOT_HERE = "it was not put there on this computer (start it here, or set its status here again)"
IN_BACKLOG = "it is in Backlog"
IN_LINE = "it already waits in line for a helper"
KEPT_OPEN = "it is kept open and has no open task"


def _nothing_left(t: dict) -> bool:
    """A standing ticket (tickets.kept_open) with no task left: it stays in To do for good, so being there
    is no work by itself (#5826)."""
    return tickets.kept_open(t) and not any(
        isinstance(c, dict) and not c.get("done") and not c.get("wont_do") for c in t.get("checklist") or []
    )


def why_not(
    root: Path, t: dict, queued: set[str] | None = None, *, came: bool = False, cut: bool = False
) -> str | None:
    """Why orch may not start this ticket by itself (plain words), or None when it may. The one rule for every
    start orch makes on its own: the dispatcher's picks and an inbox item (ORCH-3061, inbox_place).
    came: something came in for the ticket, which is work on a standing one too.
    cut: a restart of the computer cut its helper (restartcut): that run goes on, also on a repeat, on a
    standing ticket and on one with a person as its owner."""
    tid = t.get("id")
    if not isinstance(tid, str):
        return "it is not a ticket"
    if t.get("status") not in PICKABLE:
        return "it is not in To do"
    if tid in (queued if queued is not None else {x for x, _ in runs_live.waiting_line(root)}):
        return IN_LINE
    if t.get("waiting_on") or _open_question(t):
        return "it waits for an answer"
    if not cut and _scheduled(t):
        return "it runs on its own schedule"
    if not (came or cut) and _nothing_left(t):
        return KEPT_OPEN
    if not cut and _person_owner(t):
        return "a person holds it"
    if _held_by_person(root, tid):
        return "a person stopped its helper"
    if runs.snapshot(root, tid).held:  # a dead record is no helper (ORCH-3720)
        return "a helper is on it"
    if holders.holder(root, tid):  # ORCH-3558: the same check that refuses its start, on every pass
        return "a session of its own works on it"
    if any(isinstance(v, dict) and v.get("role") == "crew" for v in (t.get("ext") or {}).values()):
        if not _factory_work(t, root):
            return "its run is not active"
    if t["status"] == "open" and not _factory_work(t, root):
        return IN_BACKLOG  # ORCH-2502: Backlog is kept for later on purpose; nothing starts by itself
    if not history.status_here(root, t):
        # ORCH-5298: with sync on, only a ticket this computer put where it is starts by itself; one that
        # arrived or was moved through sync waits for a person (asked last: it reads the local record)
        return NOT_HERE
    return None


def candidates(root: Path, every: list[dict] | None = None) -> list[dict]:
    """Tickets the dispatcher may start, in the order it starts them."""
    queued = {tid for tid, _ in runs_live.waiting_line(root)}
    rows = []
    for t in tickets.list_all(root) if every is None else every:
        tid = t.get("id")
        if not startrule.ask("dispatcher", t, line=lambda t=t: why_not(root, t, queued)):
            continue
        factory = _factory_work(t, root)
        prio = runs_live.PRIORITIES.index(tickets.priority(t))
        rank = 0 if factory else 1
        due = t.get("due") if isinstance(t.get("due"), str) else "9999-99-99"
        rows.append((prio, rank, due, t.get("created_at") or "", tid, t))
    rows.sort(key=lambda r: r[:5])
    return [{"ticket": r[4], "key": r[5].get("key") or r[4], "rank": ("run", "ready")[r[1]]} for r in rows]


# ---------------------------------------------------------------- Backlog to Ready (ORCH-4652)

_KEPT = re.compile(r"\W*(later|draft|plan|experiment|feature wish)\b", re.I)  # a title that says: not now
_MOVED = "Moved to To do by the dispatcher:"
_MOVED_ALL = (_MOVED, "Moved to Ready by the dispatcher:")  # the second: lines written before 24 Dec 2026


def _from_outside(t: dict, own: set[str]) -> bool:
    """Someone outside asked for it or their words are on it (another workspace, a mail, a webhook, a tool):
    a person here says when it starts (R3.2). `own`: the received items that are the person's own; an item
    that is not one of them, or that this computer cannot look up, counts as from outside."""
    r = (t.get("ext") or {}).get("relay")
    if not isinstance(r, dict):
        return False
    # outside: written with the ticket or the item; stays when the item is taken back
    return bool(r.get("outside")) or outside_words(r, own)


def outside_words(r: dict, fine: set[str]) -> bool:
    """What a ticket's ext.relay itself names from outside, but for the received items `fine`."""
    frm = str(r.get("from") or "")
    return bool(
        r.get("origin") == "workspace"
        or (frm and not frm.startswith("ph_"))
        or r.get("group")  # other workspaces write in its chat
        or any(m not in fine for m in r.get("messages") or [])
    )


def _own_items(root: Path) -> set[str]:
    from orch import inbox_drop, inbox_sorted

    return {e["id"] for e in inbox_sorted.items(root) if inbox_drop.is_own(e)}


def _plan_waits(root: Path, t: dict) -> bool:
    """The person has not said yes to this ticket's plan yet (a yes a limited helper wrote is none)."""
    t = startnote.plan_ticket(root, t)
    return runs._plan_open(t) or any(
        isinstance(q, dict)
        and q.get("answer") is None
        and not q.get("taken_back")
        and (
            str(q.get("text") or "").startswith(runs.PLAN_READY)
            or (isinstance(q.get("card"), dict) and q["card"].get("kind") == "plan")
        )
        for q in t["questions"]
    )


def _held_above(root: Path, t: dict, by_id: dict[str, dict], own: set[str]) -> bool:
    """A ticket above it has a plan the person has not said yes to, came from outside and still sits in
    Backlog, or cannot be read (then nobody knows)."""
    seen = set()
    up = t.get("parent")
    while isinstance(up, str) and up not in seen:
        if up not in by_id:
            return True
        seen.add(up)
        above = by_id[up]
        if _plan_waits(root, above) or (above.get("status") == "open" and _from_outside(above, own)):
            return True
        up = above.get("parent")
    return False


def _moved_before(root: Path, t: dict) -> bool:
    """The dispatcher moved it once already, so a person put it back: it stays in Backlog."""
    return any(
        h.get("by") == BY and str(h.get("text") or "").startswith(_MOVED_ALL) for h in history.lines(root, t)
    )


def _may_move(root: Path, t: dict, by_id: dict[str, dict], queued: set[str], own: set[str]) -> bool:
    return (
        t.get("status") == "open"
        and bool(t.get("key"))  # a hidden session ticket has none
        and not _KEPT.match(str(t.get("title") or ""))
        and not any(
            isinstance(v, dict) and v.get("role") in ("order", "crew") for v in (t.get("ext") or {}).values()
        )  # a Factory run and its work start when a person presses Start
        and not _from_outside(t, own)
        and not _held_above(root, t, by_id, own)
        and why_not(root, t, queued) == IN_BACKLOG  # nothing else holds it
        and history.status_here(root, t)  # ORCH-5298: sync put it in Backlog: it is not moved here
        and not _moved_before(root, t)
    )


def _to_ready(t: dict, line: str) -> None:
    """The move and its line in one write: _moved_before reads the line."""
    t["status"] = "ready"
    t.pop("waits", None)  # as tickets.set_status does: no old wait comes back
    tickets.add_history(t, BY, "Status open -> ready")
    tickets.add_history(t, BY, line)


def refill(root: Path, dry_run: bool = False) -> list[dict]:
    """With fewer than `workflow.ready_low` tickets ready to start, move up to `workflow.ready_fill` from
    Backlog to Ready (priority, then due date, then the oldest). Left alone: a person's ticket, a title that
    starts with later, draft, plan, experiment or feature wish, anything under a plan that waits for a yes,
    work from outside (another workspace, a mail, a webhook, a tool), a ticket sync put there, a Factory run,
    whatever why_not holds, and a ticket it moved before. While the Manager is on it is one of its tasks: only
    on Alone does it move tickets here (managerparts)."""
    from orch import managerparts

    if not config.ready_low(root) or managerparts.holds(root, "low"):
        return []
    return _refill(root, dry_run)


def next_up(root: Path) -> list[dict]:
    """The tickets refill would move now; it moves none."""
    return _refill(root, True)


def _refill(root: Path, dry_run: bool) -> list[dict]:
    from orch import managerparts

    low = config.ready_low(root)
    if not low or brake.paused(root) is not None:
        return []
    every = tickets.list_all(root)
    if len(candidates(root, every)) >= low:
        return []
    by_id = {t["id"]: t for t in every if isinstance(t.get("id"), str)}
    queued = {tid for tid, _ in runs_live.waiting_line(root)}
    backlog = [t for t in every if t.get("status") == "open"]
    backlog.sort(
        key=lambda t: (
            runs_live.PRIORITIES.index(tickets.priority(t)),
            t["due"] if isinstance(t.get("due"), str) else "9999-99-99",
            t.get("created_at") or "",
            str(t.get("id")),
        )
    )
    out: list[dict] = []
    own = _own_items(root)
    most = config.ready_fill(root)
    for t in backlog:
        if len(out) >= most:
            break
        if not _may_move(root, t, by_id, queued, own):
            continue
        if not dry_run:
            line = f"{_MOVED} fewer than {low} ticket{'s were' if low != 1 else ' was'} ready to start."
            try:
                now_t = tickets.load(root, t["id"])
                if not _may_move(root, now_t, by_id, queued, own):
                    continue  # changed since the list was read
                tickets.apply_op(
                    root, t["id"], lambda tk, line=line: _to_ready(tk, line), by=BY,
                    if_revision=now_t.get("revision"),
                )  # fmt: skip
            except Exception:  # noqa: BLE001 - one ticket that cannot move never stops the pass
                continue
            managerparts.did(root, "low", "Moved to To do", t["id"], f"Fewer than {low} were ready to start.")
        out.append({"ticket": t["id"], "key": t["key"]})
    return out


# ---------------------------------------------------------------- the pass


def working(root: Path) -> int:
    """Helpers that count: live sessions that hold a slot plus one-turn runs alive (helpers_alive), except a
    session long quiet at its prompt (runs_live.quiet_long, ORCH-4530): it does no work, and counted it kept
    the dispatcher from starting anything until it closed an hour later."""
    return len(runs_live.auto_alive(root))  # the very count Helpers working at once is checked against


NOT_STARTED = "The dispatcher could not start a helper here:"
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\b\d+ h(?: \d+ min)? ago\b|\b\d+ min ago\b|\bjust now\b")


def _same(a: str, b: str) -> bool:
    """The same reason, whatever clock time and age it names ("last write 15:48, 16 min ago"); any other
    number (a count, a limit, a ticket key) is part of the reason."""
    return _CLOCK.sub("#", a) == _CLOCK.sub("#", b)


def _said(root: Path, tid: str, line: str) -> bool:
    """ORCH-3558: the dispatcher's last line on the ticket already says this, so a ticket refused on every
    pass gets the line once (on 13 Dec one ticket got the same line every five minutes)."""
    for h in reversed(history.lines(root, tickets.load(root, tid))):
        if h.get("by") == BY:
            return _same(str(h.get("text") or ""), line)
    return False


def _without_builds(root: Path, every: list[dict], found: list[dict], res: dict) -> list[dict]:
    """ORCH-5932: while the merge queue is long, no build starts by itself. The work of a Factory run a person
    started goes on. The queue is read only when a build could start; an unreadable one holds nothing."""
    by_id = {t.get("id"): t for t in every}
    builds = {
        c["ticket"]
        for c in found
        if c["rank"] != "run" and worklimits.is_new_build(by_id.get(c["ticket"]) or {})
    }
    held = worklimits.queue_long(root) if builds else None
    if held is None:
        return found
    res["builds_held"] = {**held, "tickets": len(builds)}
    return [c for c in found if c["ticket"] not in builds]


def run(root: Path, dry_run: bool = False, now: float | None = None, load=None) -> dict:
    """One pass (_pass), then a build ticket that still waits because this computer has no place for it goes
    to a spare computer (spare_auto, ORCH-5363; off until the person sets it up): res["spare"]."""
    res = _pass(root, dry_run, now, load)
    if not res.get("on") or dry_run or res["target"] < res["most"]:  # fewer by budget: nothing more starts
        return res
    if res["held"] or res["running"] + len(res["started"]) >= res["target"]:
        from orch import spare_auto

        try:
            res["spare"] = spare_auto.offer(root, {c["ticket"] for c in res["started"]})
        except Exception as e:  # noqa: BLE001 - an extra: it never breaks the pass, but it says why
            res["spare_error"] = str(e)
    return res


def _pass(root: Path, dry_run: bool, now: float | None, load) -> dict:
    """One pass: {"on", "running", "target", ..., "started": [{"ticket", "key", "rank"}], "would": [...],
    "promoted": [{"ticket", "key"}], "tried": [ticket ids]} (promoted: moved from Backlog to Ready, refill;
    tried: every start asked for, also a refused one)."""
    if not config.dispatcher_on(root):
        return {"on": False}
    promoted: list[dict] = []
    with contextlib.suppress(Exception):  # filling Ready is extra: a problem there never holds the starts
        promoted = refill(root, dry_run)
    running = working(root)
    tg = target(root, now, load)
    res = {
        "on": True,
        "running": running,
        **tg,
        "started": [],
        "would": [],
        "tried": [],
        "promoted": promoted,
    }
    free = tg["target"] - running
    if free <= 0 or tg["held"]:
        return res
    want = min(free, MAX_STARTS)
    from orch import ownpasses

    lately = ownpasses.tried_lately(root, now)  # ORCH-5761: tried in the last minutes: the others go first
    every = tickets.list_all(root)
    found = sorted(candidates(root, every), key=lambda c: c["ticket"] in lately)
    found = _without_builds(root, every, found, res)
    if dry_run:
        res["would"] = found[:want]
        return res
    # a ticket refused on every pass (its daily cap, a login) no longer keeps its place: the next one in line
    # is tried in its stead, up to a few tries a pass (ORCH-3725)
    for c in found[: want * 3]:
        if len(res["started"]) >= want:
            break
        if runs_live.may_start(root, c["ticket"], BY):
            break  # a start now would only wait in line
        res["tried"].append(c["ticket"])
        try:
            runs.start(root, c["ticket"], BY)
        except runs.Busy as e:
            if e.extra.get("hold"):
                continue  # an add-on holds this one (it waits in line now); the next pick may start
            break
        except Exception as e:  # noqa: BLE001 - the reason goes into the history; the next pick may start
            with contextlib.suppress(Exception):
                line = f"{NOT_STARTED} {e}"
                if not _said(root, c["ticket"], line):
                    tickets.log(root, c["ticket"], line, BY)
            continue
        res["started"].append(c)
        with contextlib.suppress(Exception):
            tickets.log(
                root,
                c["ticket"],
                f"Started by the dispatcher: {running + len(res['started'])} of {tg['target']} helpers "
                f"working ({tg['why']}).",
                BY,
            )
    return res


def text(res: dict, dry_run: bool = False) -> str:
    """One or two plain lines for `orch run tend`; "" when the dispatcher is off."""
    if not res.get("on"):
        return ""
    head = f"Dispatcher: {res['running']} of {res['target']} helpers working ({res['why']})"
    if res.get("promoted"):
        verb = "would move to To do: " if dry_run else "moved to To do: "
        head += f"; {verb}" + ", ".join(c["key"] for c in res["promoted"])
    if res.get("spare"):
        head += f"; offered to a spare computer: {res['spare']['key']}"
    if res.get("spare_error"):
        head += f"; nothing sent to a spare computer: {res['spare_error'].rstrip('.')}"
    if res["held"]:
        return f"{head}; no new helper: {res['held']}."
    picked = res["would"] if dry_run else res["started"]
    if picked:
        verb = "would start" if dry_run else "started"
        head += f"; {verb} " + ", ".join(c["key"] for c in picked)
    if res.get("builds_held"):
        return f"{head}; {worklimits.held_words(res['builds_held'])}."
    if picked:
        return f"{head}."
    if res["running"] >= res["target"]:
        return f"{head}."
    return f"{head}; nothing to start in To do or Backlog."


def helpers_now(root: Path, now: float | None = None, load=None) -> dict:
    """Settings > Limits (ORCH-4530): what Helpers working at once means right now, in one line.
    {"working": helpers counted, "most": the number, "waiting": tickets in line, "aim": the budget start's
    target now or None while it is off, "line": "Now: 2 of 3 working, 1 in line: <why>."}"""
    most = config.auto_max(root)
    n = working(root)
    queued = runs_live.line_status(root) or {}
    waiting = len(queued.get("waiting") or [])
    why = queued.get("why") if waiting else None
    aim = None
    if config.dispatcher_on(root):
        tg = target(root, now, load)
        aim = tg["target"]
        if why is None and tg["held"]:
            why = f"no new start: {tg['held']}"
        elif why is None and aim < most:
            why = f"the budget start aims at {aim} now ({tg['why']})"
    line = f"Now: {n} of {most} working" + (f", {waiting} in line" if waiting else "")
    line += f": {why}." if why else "."
    return {"working": n, "most": most, "waiting": waiting, "aim": aim, "line": line}

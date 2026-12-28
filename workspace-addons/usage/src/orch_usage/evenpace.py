"""Order by pace (ORCH-4653, ORCH-4831; `orch usage pace on|off`, on until a person turns it off): the subscription
that loses more at its weekly reset is used first, with no person moving it.

What it loses: the part of its week's limit (the account's own, else 100 %) that is not used yet, per hour left to its
own weekly reset. 80 % unused with 26 hours left is 3.1 % per hour, 73 % with 40 hours left is 1.8 % per hour.

Every look of the Usage loop (switching.look) compares the first subscription in the order with the one that loses
most. It moves that one to the first subscription's place only when it loses LEAD times as much per hour or more, or
when the first one has no room now, so the order does not go back and forth. An account with no room (its 5 hours at
SHORT_FULL or more, or at a limit) is never moved up. Numbers that are missing, old or past their reset count for
nothing; when the first account's numbers are, the order stays. API credits, gateways and helper tools keep their
places. A place a person set until a date wins until that date.

The pace line (ORCH-5930, `orch usage pace`): per subscription what is used, the time to its reset, what it needs per
hour to be used up by then, what it really uses per hour (forecast.week_per_hour, else this week's average) and what
will lapse. Beside it the pull requests that wait to merge: with a long line there, a lapse is not a loss.

Both at once (ORCH-5933): while two or more subscriptions are behind that pace and have room, helper starts take
turns on them (split), each up to its own stop. Only with order by pace on, helpers started each on their own
account, and all of orch's own work limits on (orch.worklimits: findings, Review cards, the long merge queue).
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from pathlib import Path

from . import forecast, store, switching
from .readers import SubscriptionUse

LEAD = 1.25  # the order changes only when another one loses this many times as much per hour
SHORT_FULL = 85.0  # % of the 5 hours that counts as no room for being first
WEEK = timedelta(days=7)
LAPSE_PCT = 20.0  # the person is told when at least this much of a week will lapse ...
LAPSE_CLEAR = 10.0  # ... and until it is under this
LAPSE_HOURS = 24.0  # ... in the last hours before the reset, when it can no longer be spread over days
MIN_HOURS = 1.0  # right before a reset the hours left are near 0: count at least this many
# said after a person moves a subscription (command line and Usage page): else the next look moves it back and
# nobody knows why (ORCH-5411)
KEEP_ORDER = "Usage orders subscriptions by itself. To keep your order: orch usage pace off"


def is_on(root: Path) -> bool:
    return switching._read(switching.settings_path(root)).get("pace_order") is not False


def set_on(root: Path, who: str, on: bool) -> bool:
    """Turn it on or off for this computer; True when it changed. Written in the history."""
    with store._lock(root):
        cur = is_on(root)
        if cur == on:
            return False
        s = switching._read(switching.settings_path(root))
        s["pace_order"] = on
        switching._write(switching.settings_path(root), s)
        row = {
            "what": f"order by pace turned {'on' if on else 'off'}",
            "account": None,
            "label": "Usage",
            "before": cur,
            "after": on,
        }
        store._append_history(root, [{"at": store.now(), "who": who, **row}])
    return True


def next_first(root: Path, found: list[SubscriptionUse], at: datetime) -> dict | None:
    """The order's next move by pace, not made: its history row. None when the order stays."""
    accounts, rows = copy.deepcopy(store.load(root)["accounts"]), []
    return rows[-1] if reorder(accounts, found, rows, at) else None


def move(root: Path, who: str, found: list[SubscriptionUse], at: datetime, account: str) -> dict | None:
    """Make that move once, after a person's yes in the Manager (ORCH-4698), while it is still this account's."""
    row = next_first(root, found, at)
    if row is None or row["account"] != account:
        return None
    with store.change(root) as (accounts, rows):
        if not reorder(accounts, found, rows, at) or rows[-1]["account"] != account:
            raise store.Refused("The order changed in this moment.")
        rows[-1]["who"] = who
        return rows[-1]


def loses(a: dict, use: SubscriptionUse, at: datetime) -> float | None:
    """The unused percent of the account's week per hour left to its reset; None when the numbers cannot say."""
    week = use.windows.get("week")
    if week is None or week.pct is None or not week.resets_at or switching.stale(use, at):
        return None
    try:
        left = datetime.fromisoformat(week.resets_at) - at
    except (TypeError, ValueError):  # unreadable, or a time without its zone
        return None
    if not timedelta(0) < left <= WEEK:
        return None  # the week already started again (the use is the old week's), or a clock that jumped
    cap = next(full for w, _, full in switching._limits(a) if w == "week")
    return max(cap - week.pct, 0.0) / max(left / timedelta(hours=1), MIN_HOURS)


def _hours_left(use: SubscriptionUse, at: datetime) -> float:
    return (datetime.fromisoformat(use.windows["week"].resets_at) - at) / timedelta(hours=1)


def line(a: dict, use: SubscriptionUse, memory: dict, at: datetime) -> dict | None:
    """The pace of one subscription, in percent of its week; None when its numbers cannot say."""
    needed = loses(a, use, at)
    if needed is None:
        return None
    hours, used = _hours_left(use, at), float(use.windows["week"].pct)
    real = forecast.week_per_hour(memory, use.key, at)
    measured = real is not None
    if real is None:
        real = used / max(WEEK / timedelta(hours=1) - hours, MIN_HOURS)
    cap = next(full for w, _, full in switching._limits(a) if w == "week")
    return {
        "account": a["label"],
        "id": a["id"],
        "used": round(used, 1),
        "stop": cap,
        # orch's own form: the switcher says +00:00, sometimes with fractions, which store.to_time cannot read
        "resets_at": store.utc_text(datetime.fromisoformat(use.windows["week"].resets_at)),
        "hours_left": round(hours, 1),
        "needed_per_hour": round(needed, 2),
        "real_per_hour": round(real, 2),
        "measured": measured,  # false: this week's average, the last day is not counted yet
        "will_lapse": round(max(cap - used - real * hours, 0.0), 1),
    }


def lines(accounts: list[dict], found: list[SubscriptionUse], memory: dict, at: datetime) -> list[dict]:
    """The pace line of every subscription that is on, in the order Usage uses them."""
    by_key = {f.key: f for f in found}
    out = []
    for a in sorted(accounts, key=lambda x: x["order"]):
        f = by_key.get((a.get("source") or {}).get("key"))
        if a["type"] == "subscription" and a["on"] and f is not None and not f.disabled:
            got = line(a, f, memory, at)
            if got:
                out.append(got)
    return out


def queue_waiting(root: Path) -> int | None:
    """Pull requests waiting to merge here; None without a merge queue or when it cannot be read."""
    try:
        from orch import worklimits
    except ImportError:  # an older orch
        return None
    return worklimits.queue_length(root)


def lapsing(rows: list[dict], before: list[str]) -> list[dict]:
    """The lines the person is told about: the reset is near and much of the week will lapse at a measured pace.
    One already named stays until it is clearly less, so the warning does not come and go."""
    return [
        r
        for r in rows
        if r["measured"]
        and r["hours_left"] <= LAPSE_HOURS
        and r["will_lapse"] >= (LAPSE_CLEAR if r["id"] in before else LAPSE_PCT)
    ]


def split(
    root: Path, usable: list[dict], found: list[SubscriptionUse], last: dict[str, str], at: datetime
) -> list[dict]:
    """`usable` with the subscriptions that are behind pace taking turns: the one whose last start is the longest
    ago is tried first. They trade places only among themselves, and the caller still asks each for its room and
    its stop. Unchanged when fewer than two are behind, a person set an order, or a limit of orch is off."""
    if not is_on(root):
        return usable
    by_key = {f.key: f for f in found}
    memory = switching._read(switching.memory_path(root))
    behind = []
    for i, a in enumerate(usable):
        if a["type"] != "subscription":
            continue
        if "order" in a["rule"]:
            return usable
        f = by_key.get((a.get("source") or {}).get("key"))
        got = line(a, f, memory, at) if f is not None and not f.disabled else None
        if got and got["needed_per_hour"] > got["real_per_hour"] and _room(a, f):
            behind.append((i, f.key))
    if len(behind) < 2 or not _limits_on(root):
        return usable
    turn = sorted(behind, key=lambda x: last.get(x[1], ""))  # never started: first, in the order they have
    out = list(usable)
    for (place, _), (frm, _) in zip(behind, turn, strict=True):
        out[place] = usable[frm]
    return out


def _limits_on(root: Path) -> bool:
    try:
        from orch import worklimits
    except ImportError:  # an older orch without the limits: never split
        return False
    return worklimits.in_force(root)


def _room(a: dict, use: SubscriptionUse) -> bool:
    short = use.windows.get("5h")
    if short is not None and short.pct is not None and short.pct >= SHORT_FULL:
        return False
    return switching.judge(a, use, {}, 0.0).under


def reorder(accounts: list[dict], found: list[SubscriptionUse], rows: list[dict], at: datetime) -> bool:
    """Put the subscription that loses most at its weekly reset first among the subscriptions (inside store.change).
    True when it moved one; the history row says both numbers."""
    by_key = {f.key: f for f in found}
    subs = []
    for a in sorted(accounts, key=lambda x: x["order"]):
        f = by_key.get((a.get("source") or {}).get("key"))
        if a["type"] == "subscription" and a["on"] and f is not None and not f.disabled:
            subs.append((a, f, loses(a, f, at)))
    if len(subs) < 2 or any("order" in a["rule"] for a, _, _ in subs):
        return False
    first, first_use, first_loses = subs[0]
    ready = [(a, r) for a, f, r in subs if r is not None and _room(a, f)]
    if first_loses is None or not ready:
        return False
    best, most = max(ready, key=lambda x: x[1])  # the same: the earlier one in the order
    if best is first or (_room(first, first_use) and most < first_loses * LEAD):
        return False
    old, place = best["order"], first["order"]
    # only these subscriptions trade places among themselves: every other account keeps its own
    ahead = [a for a, _, _ in subs if a["order"] < old]
    places = [a["order"] for a in ahead] + [old]
    for x, to in zip([best, *ahead], places, strict=True):
        x["order"] = to
    row = store._line(store.USAGE, f"order {old} to {place}, by pace", best, old, place, at)
    row["why"] = (
        f"{best['label']} loses {most:.1f}% per hour left to its weekly reset, {first['label']} {first_loses:.1f}%"
        + ("" if _room(first, first_use) else " and it has no room now")
    )
    rows.append(row)
    return True

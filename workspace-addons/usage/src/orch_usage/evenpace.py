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
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from pathlib import Path

from . import store, switching
from .readers import SubscriptionUse

LEAD = 1.25  # the order changes only when another one loses this many times as much per hour
SHORT_FULL = 85.0  # % of the 5 hours that counts as no room for being first
WEEK = timedelta(days=7)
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

"""Order by pace (ORCH-4653, `orch usage pace on|off`, off until a person turns it on): the subscription furthest
behind its even pace is used first, with no person moving it.

Even pace: a week's limit (the account's own, else 100 %) used evenly from one weekly reset of that account to the
next. An account's pace is its use divided by the even use at this moment: under 1 is behind, over 1 is ahead.

Every look of the Usage loop (switching.look) compares the first subscription in the order with the one furthest
behind. It moves that one to the first subscription's place only when the two paces differ by GAP or more, or when the
first one has no room now, so the order does not go back and forth. An account with no room (its 5 hours at
SHORT_FULL or more, or at a limit) is never moved up. Numbers that are missing, old or past their reset count for
nothing; when the first account's numbers are, the order stays. API credits, gateways and helper tools keep their
places. A place a person set until a date wins until that date.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from . import store, switching
from .readers import SubscriptionUse

GAP = 0.15  # the order changes only when the paces differ by this much
SHORT_FULL = 85.0  # % of the 5 hours that counts as no room for being first
WEEK = timedelta(days=7)
MIN_SHARE = (
    0.01  # right after a reset the even use is near 0: count at least this share of the week (1.7 hours)
)


def is_on(root: Path) -> bool:
    return switching._read(switching.settings_path(root)).get("pace_order") is True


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


def ratio(a: dict, use: SubscriptionUse, at: datetime) -> float | None:
    """The account's week use divided by its even use now; None when the numbers cannot say."""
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
    return week.pct / max(cap, 1.0) / max((WEEK - left) / WEEK, MIN_SHARE)


def _room(a: dict, use: SubscriptionUse) -> bool:
    short = use.windows.get("5h")
    if short is not None and short.pct is not None and short.pct >= SHORT_FULL:
        return False
    return switching.judge(a, use, {}, 0.0).under


def reorder(accounts: list[dict], found: list[SubscriptionUse], rows: list[dict], at: datetime) -> bool:
    """Put the subscription furthest behind its even pace first among the subscriptions (inside store.change).
    True when it moved one; the history row says both paces."""
    by_key = {f.key: f for f in found}
    subs = []
    for a in sorted(accounts, key=lambda x: x["order"]):
        f = by_key.get((a.get("source") or {}).get("key"))
        if a["type"] == "subscription" and a["on"] and f is not None and not f.disabled:
            subs.append((a, f, ratio(a, f, at)))
    if len(subs) < 2 or any("order" in a["rule"] for a, _, _ in subs):
        return False
    first, first_use, first_pace = subs[0]
    ready = [(a, r) for a, f, r in subs if r is not None and _room(a, f)]
    if first_pace is None or not ready:
        return False
    best, pace = min(ready, key=lambda x: x[1])  # the same pace: the earlier one in the order
    if best is first or (_room(first, first_use) and first_pace - pace < GAP):
        return False
    old, place = best["order"], first["order"]
    # only these subscriptions trade places among themselves: every other account keeps its own
    ahead = [a for a, _, _ in subs if a["order"] < old]
    places = [a["order"] for a in ahead] + [old]
    for x, to in zip([best, *ahead], places, strict=True):
        x["order"] = to
    row = store._line(store.USAGE, f"order {old} to {place}, by pace", best, old, place, at)
    row["why"] = (
        f"{best['label']} used {pace:.0%} of its even pace to its weekly reset, {first['label']} {first_pace:.0%}"
        + ("" if _room(first, first_use) else " and it has no room now")
    )
    rows.append(row)
    return True

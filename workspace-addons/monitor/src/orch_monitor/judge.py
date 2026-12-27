"""The rules engine: pure, no files, no clock of its own (tests feed recorded sequences).

A rule fires on a target when its number has been past the threshold for `for` seconds (Prometheus `for`, Monit
`for N cycles`), and, with a trend, while that number moves the right way. It clears only on the safe side of its
clear level (hysteresis: fire at 90, clear at 80), so it never flaps. A missing number (the OS did not say) neither
fires nor clears.

A rule may name a second number of the same target (`when.and`, ORCH-4861): it counts only while both are past their
thresholds, and clears as soon as either is back on its safe side.

Episode state per rule x target (kept by the loop in state.json):
    {"since": t | None, "firing": bool, "fired_at": t | None, "vals": [[t, v], ...],
     "spoke_value": v (set by act.handle when a tell or suggest spoke)}
"""

from __future__ import annotations

from .targets import slope

TREND_S = 1800  # a trend looks at the last 30 minutes
VALS_KEEP = 40  # at most one value a minute is kept: enough for a 30-minute trend
VAL_EVERY_S = 50


def threshold(when: dict) -> tuple[str, float]:
    return ("over", when["over"]) if "over" in when else ("under", when["under"])


def clear_level(when: dict) -> float:
    _, lim = threshold(when)
    return when.get("clear", lim)


def met(when: dict, v: float) -> bool:
    op, lim = threshold(when)
    return v > lim if op == "over" else v < lim


def cleared(when: dict, v: float) -> bool:
    op, _ = threshold(when)
    c = clear_level(when)
    return v <= c if op == "over" else v >= c


def trending(when: dict, vals: list, now: float) -> bool:
    want = when.get("trend")
    if not want:
        return True
    pts = [(t, v) for t, v in vals if t >= now - TREND_S]
    s = slope(pts)
    if not s:
        return False
    return s[0] > 0 if want == "rising" else s[0] < 0


def readings(when: dict, values: dict) -> tuple[float | None, float | None]:
    """The rule's number and its second one (None without `when.and`), from a target's values."""
    second = when.get("and")
    return values.get(when["metric"]), values.get(second["metric"]) if second else None


def met_all(when: dict, value: float | None, second: float | None) -> bool:
    """Past the threshold now, and the second number past its own when the rule has one. A missing number: no."""
    also = when.get("and")
    if value is None or (also and second is None):
        return False
    return met(when, value) and (not also or met(also, second))


def step(
    rule: dict,
    value: float | None,
    ep: dict | None,
    now: float,
    second: float | None = None,
    eased: float | None = None,
) -> tuple[str | None, dict]:
    """(event, new episode). event: "fire" (just started counting), "still" (fired before and still past the
    threshold), "clear" (back on the safe side of the clear level), or None. `second` is the number of `when.and`.
    `eased` stands in for a missing `value` on the safe side only: it ends a wait or a warning, never starts one."""
    when = rule["when"]
    also = when.get("and")
    ep = dict(ep or {})
    ep.setdefault("since", None)
    ep.setdefault("firing", False)
    ep.setdefault("fired_at", None)
    vals = [x for x in ep.get("vals", []) if isinstance(x, list) and len(x) == 2][-VALS_KEEP:]
    if value is None:
        ep["vals"] = vals
        if eased is None or not cleared(when, eased):
            return None, ep
        was_firing = ep["firing"]
        ep.update(firing=False, since=None)
        if not was_firing:
            return None, ep
        ep["cleared_at"] = now
        ep.pop("spoke_value", None)
        ep.pop("value", None)
        return "clear", ep
    if not vals or now - vals[-1][0] >= VAL_EVERY_S:
        vals.append([now, value])
    ep["vals"] = vals[-VALS_KEEP:]
    ep["value"] = value
    if ep["firing"]:
        if cleared(when, value) or (also and second is not None and cleared(also, second)):
            ep.update(firing=False, since=None, cleared_at=now)
            ep.pop("spoke_value", None)
            return "clear", ep
        return "still", ep
    if also and second is None and met(when, value):
        return None, ep  # unknown: neither starts nor breaks the wait (a calm first number still does)
    if met_all(when, value, second) and trending(when, ep["vals"], now):
        if ep["since"] is None:
            ep["since"] = now
        if now - ep["since"] >= when.get("for", 0):
            ep.update(firing=True, fired_at=now)
            ep.pop("spoke_value", None)
            return "fire", ep
        return None, ep
    ep["since"] = None
    return None, ep


def worse(rule: dict, ep: dict, value: float) -> bool:
    """Noticeably worse than when Monitor last spoke (20% further past the threshold): a tell or suggest may speak
    again. The caller keeps ep["spoke_value"] at each speak; without it (state from before) the value at firing counts.
    Comparing with the first value only would stay true on every tick once it was passed (ORCH-3809)."""
    op, lim = threshold(rule["when"])
    first = ep.get("spoke_value")
    if not isinstance(first, (int, float)):
        first = next((v for t, v in reversed(ep.get("vals", [])) if t <= (ep.get("fired_at") or 0)), None)
    if first is None:
        return False
    gap0 = (first - lim) if op == "over" else (lim - first)
    gap1 = (value - lim) if op == "over" else (lim - value)
    return gap1 > max(gap0 * 1.2, gap0 + abs(lim) * 0.2) and gap1 > 0


def pick(members: list[dict], how: str, keep: int) -> list[dict]:
    """Which programs a stop takes: all, oldest, newest or biggest first, leaving `keep` running.
    oldest/newest/biggest take one at a time (one action, then a post-check: concept §10)."""
    if keep >= len(members):
        return []
    if how == "all":
        order = sorted(members, key=lambda m: m.get("start") or 0)
        return order[: len(members) - keep]
    key = {
        "oldest": lambda m: m.get("start") or 0,
        "newest": lambda m: -(m.get("start") or 0),
        "biggest": lambda m: -(m.get("memory_gb") or 0),
    }[how]
    return sorted(members, key=key)[:1]

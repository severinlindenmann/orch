"""The Monitor tab's charts and its "What Monitor did" list (ORCH-3681, plan approved on ORCH-3675).

Blocks of `orch.addon-view/1` built from the sample history (`store.series`) and the audit (`store.actions`):
- How busy, last 24 hours: one bar per hour, the busiest processor and memory reading of that hour.
- Disk free, last 30 days: one bar per day, the lowest free space of that day.
- What Monitor did lately: the newest actions in plain words.

Hours and days without a reading are left out (never drawn as zero); a short history says since when.
"""

from __future__ import annotations

import calendar
import math
import time
from collections.abc import Callable
from pathlib import Path

from . import page, store, words

HOURS = 24
DAYS = 30
ACTIONS_SHOWN = 8
DID = (
    "tell",
    "suggest",
    "hold_starts",
    "lower",
    "raise",
    "stop",
    "clean",
)  # what a rule did; rule edits and checks are left out


def _num(v) -> float | None:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0
    return float(v) if ok else None


def _buckets(points: list[dict], key: Callable[[float], str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for p in points:
        out.setdefault(key(p["t"]), []).append(p)
    return out  # insertion order = oldest first (points come oldest first)


def _day(t: float) -> str:
    """'7 Dec' on every platform (strftime's day without a leading zero differs on Windows)."""
    lt = time.localtime(t)
    return f"{lt.tm_mday} {time.strftime('%b', lt)}"


def _since(points: list[dict], span_s: int, now: float, days: bool) -> str | None:
    if not points or points[0]["t"] - (now - span_s) < 3600:
        return None
    t = points[0]["t"]
    return "Since " + (_day(t) if days else time.strftime("%H:%M", time.localtime(t)))


def busy_chart(points: list[dict], now: float) -> dict:
    # bucket on the hour since the epoch, not the local clock: a DST night keeps every hour its own bar
    hours = _buckets([p for p in points if p["t"] >= now - HOURS * 3600], lambda t: str(int(t // 3600)))
    labels, cpu, mem = [], [], []
    for rows in hours.values():
        c = [v for r in rows if (v := _num(r.get("cpu"))) is not None]
        m = [v for r in rows if (v := _num(r.get("mem"))) is not None]
        if not c or not m:  # an hour shows only with both readings: a missing one is never drawn as 0
            continue
        start = int(rows[0]["t"] // 3600) * 3600  # the hour's real start: '13:30' where the zone is half an hour off
        labels.append(time.strftime("%H:%M", time.localtime(start)))
        cpu.append(round(max(c)))
        mem.append(round(max(m)))
    labels, cpu, mem = labels[-HOURS:], cpu[-HOURS:], mem[-HOURS:]
    return {
        "type": "chart",
        "title": "How busy, last 24 hours",
        "meta": _since(points, 86400, now, False) or "busiest reading per hour, in %",
        "span": "half",
        "labels": labels or ["Now"],
        "series": [
            {"name": "Processor", "tone": "neutral", "values": cpu or [0]},
            {"name": "Memory", "tone": "needs-you", "values": mem or [0]},
        ],
        "empty": {"title": "No readings yet", "text": "Each hour shows here once Monitor has checked this computer."},
    }


def disk_chart(points: list[dict], now: float) -> dict:
    days = _buckets(points, lambda t: time.strftime("%Y%m%d", time.localtime(t)))
    today = time.strftime("%Y%m%d", time.localtime(now))
    labels, free = [], []
    for day, rows in days.items():
        f = [v for r in rows if (v := _num(r.get("disk_free_gb"))) is not None]
        if not f:
            continue
        labels.append("Today" if day == today else _day(rows[0]["t"]))
        free.append(round(min(f), 1))
    labels, free = labels[-DAYS:], free[-DAYS:]
    return {
        "type": "chart",
        "title": "Disk free, last 30 days",
        "meta": _since(points, DAYS * 86400, now, True) or "lowest free space per day, in GB",
        "span": "half",
        "labels": labels or ["Today"],
        "series": [{"name": "Free GB", "tone": "good", "values": free or [0]}],
        "empty": {"title": "No readings yet", "text": "Each day shows here once Monitor has checked the disk."},
    }


KEYS = ("cpu", "mem", "helpers", "disk_free_gb")
LOWEST = {"disk_free_gb"}  # free space: the lowest of a bucket; the rest: the highest (busiest)


def _bucket_point(t: float, rows: list[dict]) -> dict:
    p: dict = {"t": round(t)}
    for k in KEYS:
        vs = [v for r in rows if (v := _num(r.get(k))) is not None]
        p[k] = (min(vs) if k in LOWEST else max(vs)) if vs else None
    return p


def ranges(minutes: list[dict], quarters: list[dict], now: float) -> dict:
    """The live card's three spans for the Monitor page (ORCH-3681, owner 10 Dec: charts on the live numbers):
    hour = every reading of the last hour, day = the busiest reading per hour (lowest free disk), month = the same per
    day. Each: {start, end, first (the oldest reading's time or None), points: [{t, cpu, mem, helpers, disk_free_gb}]}.
    Points sit at their true time; a span with a short history is drawn from where it starts, never stretched."""

    def span(points: list[dict], span_s: int, step: int, key: Callable[[float], float] | None) -> dict:
        start = now - span_s
        pts = [p for p in points if isinstance(p.get("t"), (int, float)) and start <= p["t"] <= now + 60]
        if key is None:
            out = [{"t": round(p["t"]), **{k: _num(p.get(k)) for k in KEYS}} for p in pts]
        else:  # a bucket's point sits at the bucket's start and covers `step` seconds
            # the oldest bucket starts before the window: it sits at the window's start, or a chart would drop it
            out = [
                _bucket_point(max(key(rows[0]["t"]), start), rows)
                for rows in _buckets(pts, lambda t: str(key(t))).values()
            ]
        first = round(pts[0]["t"]) if pts else None
        return {"start": round(start), "end": round(now), "step": step, "first": first, "points": out[-200:]}

    def local_midnight(t: float) -> float:
        lt = time.localtime(t)
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))

    return {
        "hour": span(minutes, 3600, 0, None),
        "day": span(minutes, 86400, 3600, lambda t: int(t // 3600) * 3600),
        "month": span(quarters or minutes, DAYS * 86400, 86400, local_midnight),
    }


def action_line(a: dict, titles: dict) -> str:
    """One action of the audit in plain words, the same on the dashboard tab and on the Monitor page."""
    target = str(a.get("target") or "")
    if target.startswith("computer:"):  # 'computer:this' says nothing; another computer by its name
        other = None if target == "computer:this" else target.split(":", 1)[1]
        a = {**a, "target": other, "other": other}
    elif target.startswith("folders:"):  # a clean names its entry in plain words ('test folders'), not the id
        a = {**a, "entry": a.get("entry") or target.split(":", 1)[1], "target": None}
    return _row_text(a, titles)[:200]


def _row_text(a: dict, titles: dict) -> str:
    """The rule's title and only what it adds: rule titles already say what happens ('... new helpers wait')."""
    if a.get("try") or a.get("skipped") or a.get("do") == "stop":
        return page._action_text(a, titles)
    if a.get("do") in ("lower", "raise"):
        return page._action_text({**a, "target": a.get("other")}, titles)
    title = titles.get(a.get("rule")) or a.get("title") or page.RULE_GONE
    tail = f" ({a['other']})" if a.get("other") else ""  # only another computer's name, never an internal id
    if a.get("do") == "clean":
        freed = a.get("freed_gb") or a.get("gb")
        return f"{title}: {words.gb(freed)} freed." if freed else f"{title}: done."
    if a.get("do") == "suggest":
        return f"{title}{tail}: suggested on Home."
    return f"{title}{tail}."


def actions_list(actions: list[dict], titles: dict) -> dict:
    items = []
    for a in actions:
        if a.get("do") not in DID or not a.get("rule") or a.get("intent"):
            continue  # intent: the line written before acting, the result follows
        at = a.get("at") or ""
        when = None
        try:
            t = calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ"))
            when = f"{_day(t)} {time.strftime('%H:%M', time.localtime(t))}"
        except ValueError:
            pass
        it = {"title": action_line(a, titles)}
        if when:
            it["subtitle"] = when
        items.append(it)
        if len(items) >= ACTIONS_SHOWN:
            break
    return {
        "type": "list",
        "title": "What Monitor did lately",
        "items": items,
        "empty": {"title": "Nothing done yet", "text": "When a rule tells, waits, cleans or suggests, it shows here."},
    }


def blocks(root: Path, rules: list[dict], now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    titles = {r.get("id"): r.get("title") or r.get("id") for r in rules}
    return [
        busy_chart(store.series(root, 86400), now),
        disk_chart(store.series(root, DAYS * 86400), now),
        actions_list(store.actions(root, 1000), titles),  # checks and clears may fill the newest rows,
    ]

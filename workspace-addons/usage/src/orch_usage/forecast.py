"""How long each kind of work lasts at today's pace (ORCH-3065, stage 4 of the Usage order ORCH-83).

Today's pace:
- Subscriptions: every look of the Usage loop (switching.look) adds what each subscription's use went up since the
  last look to one bucket per hour (`today` in the loop's memory, switching.json), per window (5 hours, week). The
  pace is what was used over the last 24 hours (or since Usage started counting, at least one hour), in percent
  per hour. The same work moves with a switch, so the use of every subscription counts together. Counted for less
  than an hour: this week's use so far, per hour of the week (said as "from this week").
- API credits and helper tools: dollars spent over the last 24 hours (their spend log and `orch usage spent`),
  per hour.

The forecast plays the next HORIZON_DAYS forward from event to event: the subscriptions are used one after the
other in their order at that pace (each switches early at its rule, as the loop does), each window starts again at
its reset; each API credit spends at its own pace until nothing is left of the amount set or of its limit (a
monthly limit starts again on its day). A kind of work runs out at the first step where no account it may use
(`for` empty or holding the kind, on, not ended) has room; it is back at the first step after that where one has.

Only numbers, labels and times: never a login or key. Not counted: a limit over several accounts of a provider
(`together`), which kind of work spends a shared subscription, and spend leaving a rolling weekly $ limit (the
forecast keeps it spent, so it may say a credit runs out early, never late).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from . import left, store, switching, when

HORIZON_DAYS = 7
DAY_HOURS = 24  # today's pace: the last this many hours
MIN_HOURS = 1.0  # counted for less than this: this week's use so far instead
WARN_HOURS = 6.0  # a kind of work that runs out within this many hours: a warning on Home and the phone
CLEAR_FACTOR = 1.5  # ... that clears only once it lasts this much longer again (no warning per flicker)
PERIOD_HOURS = {"5h": 5.0, "week": 7 * 24.0}


# ---------------------------------------------------------------- today's pace (written by the loop)


def _hour(at: datetime) -> str:
    return at.astimezone(UTC).replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def track(memory: dict, found: list, at: datetime) -> None:
    """Add what every subscription used since the last look to this hour's bucket (memory["today"]).

    A window that started again (a new reset time, or use that went down) counts its new use from 0. A first look
    of an account only remembers where it stands. Each subscription's own use is kept beside the sum, under
    "<key>|<window>", with the time it was first counted in "each" (ORCH-5930)."""
    today = memory.get("today") if isinstance(memory.get("today"), dict) else {}
    last = today.get("last") if isinstance(today.get("last"), dict) else {}
    hours = today.get("hours") if isinstance(today.get("hours"), dict) else {}
    since = today.get("since") if isinstance(today.get("since"), str) else switching._iso(at)
    each = today.get("each") if isinstance(today.get("each"), dict) else {}
    bucket = hours.setdefault(_hour(at), {})
    for f in found or []:
        if getattr(f, "disabled", False):
            continue
        for name, w in (f.windows or {}).items():
            if name not in PERIOD_HOURS or w.pct is None:
                continue
            k = f"{f.key}|{name}"
            before = last.get(k)
            each.setdefault(k, switching._iso(at))
            pct = float(w.pct)
            if isinstance(before, list) and len(before) == 2 and isinstance(before[0], (int, float)):
                if before[1] == w.resets_at and pct >= before[0]:
                    went = pct - float(before[0])
                else:
                    went = pct  # started again: what is used of the new window is all new
                if went > 0:
                    bucket[name] = round(float(bucket.get(name, 0.0)) + went, 4)
                    bucket[k] = round(float(bucket.get(k, 0.0)) + went, 4)
            last[k] = [pct, w.resets_at]
    cutoff = _hour(at - timedelta(hours=DAY_HOURS))
    hours = {h: v for h, v in hours.items() if isinstance(v, dict) and h > cutoff}
    try:
        if store.to_time(since) < at - timedelta(hours=DAY_HOURS):
            since = switching._iso(at - timedelta(hours=DAY_HOURS))
    except ValueError:
        since = switching._iso(at)
    memory["today"] = {"since": since, "last": last, "hours": hours, "each": each}


def week_per_hour(memory: dict, key: str, at: datetime) -> float | None:
    """Percent of its week this one subscription used per hour over the last day (ORCH-5930); None when it was
    counted for under MIN_HOURS."""
    today = memory.get("today") if isinstance(memory, dict) and isinstance(memory.get("today"), dict) else {}
    k = f"{key}|week"
    try:
        span = (at - store.to_time(str((today.get("each") or {}).get(k)))).total_seconds() / 3600
    except ValueError:
        return None
    span = min(span, DAY_HOURS)
    if span < MIN_HOURS:
        return None
    cutoff = _hour(at - timedelta(hours=DAY_HOURS))
    went = (v.get(k) for h, v in (today.get("hours") or {}).items() if h > cutoff and isinstance(v, dict))
    return sum(float(x) for x in went if isinstance(x, (int, float))) / span


@dataclass
class Pace:
    per_hour: dict[str, float] = field(default_factory=dict)  # subscription window -> percent per hour
    hours: float = 0.0  # over how many hours it was measured (0: from this week's use)
    from_week: bool = False


def sub_pace(memory: dict, use: dict[str, dict], at: datetime) -> Pace:
    """The subscriptions' pace: measured by the loop over the last day, else this week's use so far."""
    today = memory.get("today") if isinstance(memory, dict) and isinstance(memory.get("today"), dict) else {}
    try:
        span = (at - store.to_time(str(today.get("since")))).total_seconds() / 3600
    except ValueError:
        span = 0.0
    span = min(span, DAY_HOURS)
    if span >= MIN_HOURS:
        cutoff = _hour(at - timedelta(hours=DAY_HOURS))
        total: dict[str, float] = {}
        for h, v in (today.get("hours") or {}).items():
            if h <= cutoff or not isinstance(v, dict):
                continue
            for name, x in v.items():
                if name in PERIOD_HOURS and isinstance(x, (int, float)):
                    total[name] = total.get(name, 0.0) + float(x)
        return Pace({k: total.get(k, 0.0) / span for k in PERIOD_HOURS}, round(span, 1))
    # not counted long enough: what each subscription used of its window so far, per hour of that window
    per: dict[str, float] = {}
    for windows in use.values():
        for name, w in windows.items():
            pct, resets = w.get("pct"), w.get("resets_at")
            if name not in PERIOD_HOURS or not isinstance(pct, (int, float)) or not isinstance(resets, str):
                continue
            try:
                start = when.to_utc(resets) - timedelta(hours=PERIOD_HOURS[name])
            except ValueError:
                continue
            gone = (at - start).total_seconds() / 3600
            if gone >= MIN_HOURS:
                per[name] = per.get(name, 0.0) + float(pct) / gone
    return Pace(per, 0.0, True)


def credit_pace(root: Path | None, a: dict, at: datetime) -> float:
    """Dollars per hour an API credit spent over the last day (0 when nothing is known)."""
    since = switching._iso(at - timedelta(hours=DAY_HOURS))
    spent = left.credit_use(root, a, since).spent
    return float(spent) / DAY_HOURS if isinstance(spent, (int, float)) and spent > 0 else 0.0


# ---------------------------------------------------------------- the accounts' use now


def use_from_found(accounts: list[dict], found: list) -> dict[str, dict]:
    """{account id: {window: {"pct", "resets_at"}}} from the switcher's answer (the loop)."""
    by_key = {f.key: f for f in found or [] if not getattr(f, "disabled", False)}
    out = {}
    for a in accounts:
        f = by_key.get((a.get("source") or {}).get("key")) if a["type"] == "subscription" else None
        if f is not None:
            out[a["id"]] = {n: {"pct": w.pct, "resets_at": w.resets_at} for n, w in f.windows.items()}
    return out


def use_from_rows(rows: list[dict]) -> dict[str, dict]:
    """The same from `cli.gather()` rows (the page)."""
    out = {}
    for r in rows:
        if r["type"] == "subscription" and r.get("use") and not r.get("missing"):
            out[r["id"]] = {
                n: {"pct": w.get("pct"), "resets_at": w.get("resets_at")} for n, w in r["use"].items()
            }
    return out


# ---------------------------------------------------------------- playing the days forward


@dataclass
class _Sub:
    id: str
    windows: dict  # name -> [pct, reset datetime | None, early, full]
    # a temporary rule (rule.ends): at that time the rule before it comes back: (time, {window: (early, full)})
    swap: tuple | None = None


@dataclass
class _Credit:
    id: str
    rate: float  # dollars per hour
    left: float | None  # of the amount the person set; None: not set
    limits: list  # [value, spent in period, period end | None]
    ends: datetime | None = None  # the credit's own end (credit_ends): no room from then on
    swap: tuple | None = None  # a temporary rule's end: (time, [[value, spent in period, period end]])


def _subs(accounts: list[dict], use: dict[str, dict]) -> list[_Sub]:
    out = []
    for a in sorted(accounts, key=lambda x: x["order"]):
        if a["type"] != "subscription" or a["id"] not in use:
            continue
        limits = {w: (early, full) for w, early, full in switching._limits(a)}
        ws = {}
        for name, w in use[a["id"]].items():
            if name not in PERIOD_HOURS or not isinstance(w.get("pct"), (int, float)):
                continue
            try:
                reset = when.to_utc(w["resets_at"]) if isinstance(w.get("resets_at"), str) else None
            except ValueError:
                reset = None
            early, full = limits.get(name, (100.0, 100.0))
            ws[name] = [float(w["pct"]), reset, early, full]
        if ws:
            out.append(
                _Sub(
                    a["id"], ws, _rule_end(a, lambda prev: {w: (e, f) for w, e, f in switching._limits(prev)})
                )
            )
    return out


def _rule_end(a: dict, marks):
    """(when the temporary rule ends, marks(the account with the rule before it)) or None. No rule before it: the
    empty rule, as store.expire does."""
    ends = a["rule"].get("ends")
    if not ends:
        return None
    try:
        at = store.to_time(str(ends))
    except ValueError:
        return None
    prev = {**a, "rule": a.get("prev") or store.empty_rule()}
    return at, marks(prev)


def _credit(root: Path | None, a: dict, at: datetime) -> _Credit:
    from .cli import _period_start

    lv = left.view(root, a, at) if isinstance(a.get("left"), dict) else {}

    def dollar_limits(acc: dict) -> list:
        out = []
        for lim in acc["rule"]["limits"]:
            if lim.get("unit") != "$" or store.limit_over(lim, at):
                continue
            spent = left.credit_use(root, a, _period_start(lim["period"], lim, at)).spent or 0.0
            end = store.month_window(lim, at)[1].astimezone(UTC) if lim["period"] == "month" else None
            out.append([float(lim["value"]), float(spent), end])
        return out

    lims = dollar_limits(a)
    swap = _rule_end(a, dollar_limits)
    try:
        ends = store.to_time(str(a["credit_ends"])) if a.get("credit_ends") else None
    except ValueError:
        ends = None
    return _Credit(a["id"], credit_pace(root, a, at), lv.get("left"), lims, ends, swap)


_EPS = 1e-6


def _dollars(c: _Credit) -> float | None:
    """Dollars a credit may still spend now (None: no amount set and no limit)."""
    rooms = [value - spent for value, spent, _ in c.limits]
    if c.left is not None:
        rooms.append(c.left)
    return min(rooms) if rooms else None


def _room(c: _Credit) -> bool:
    d = _dollars(c)
    return d is None or d > _EPS


def _full(s: _Sub) -> bool:
    return any(pct >= full - _EPS for pct, _, _, full in s.windows.values())


def _early(s: _Sub) -> bool:
    return any(pct >= early - _EPS for pct, _, early, _ in s.windows.values())


def timeline(
    subs: list[_Sub], credits: list[_Credit], pace: Pace, at: datetime
) -> list[tuple[datetime, set]]:
    """[(time, ids of the accounts with room from then on)], one entry now and one per change, up to HORIZON_DAYS.

    Played from event to event (a limit reached, a window or monthly limit that starts again), so the work moves on
    to the next account at the very minute the last one is full, not at the end of a step."""
    out: list[tuple[datetime, set]] = []
    active = None
    t = at
    end = at + timedelta(days=HORIZON_DAYS)
    for _ in range(20_000):  # a guard: a week has far fewer events
        for s in subs:  # a temporary rule ends: the rule before it comes back
            if s.swap and s.swap[0] <= t:
                for name, w in s.windows.items():
                    w[2], w[3] = s.swap[1].get(name, (100.0, 100.0))
                s.swap = None
        for c in credits:
            if c.swap and c.swap[0] <= t:
                c.limits = c.swap[1]  # counted along the way, so the spend in its period still counts
                c.swap = None
        for s in subs:  # a window starts again at its reset
            for name, w in s.windows.items():
                while w[1] is not None and w[1] <= t:
                    w[0] = 0.0
                    w[1] = w[1] + timedelta(hours=PERIOD_HOURS[name])
        for c in credits:  # a monthly limit starts again on its day (the rule's before too)
            for lim in [*c.limits, *(c.swap[1] if c.swap else [])]:
                if lim[2] is not None and lim[2] <= t:
                    lim[1], lim[2] = 0.0, None  # one month ahead is past the horizon
        room = {s.id for s in subs if not _full(s)} | {
            c.id for c in credits if _room(c) and (c.ends is None or c.ends > t)
        }
        if not out or out[-1][1] != room:
            out.append((t, room))
        if t >= end:
            break
        # the switch the loop makes: the first in order under its early mark, else stay while not full
        cur = next((s for s in subs if s.id == active), None)
        pick = next((s for s in subs if not _early(s)), None)
        if pick is None:
            pick = (
                cur if cur is not None and not _full(cur) else next((s for s in subs if not _full(s)), None)
            )
        active = pick.id if pick else None
        nxt = [end]
        nxt += [w[1] for s in subs for w in s.windows.values() if w[1] is not None and w[1] > t]
        nxt += [
            lim[2]
            for c in credits
            for lim in [*c.limits, *(c.swap[1] if c.swap else [])]
            if lim[2] is not None and lim[2] > t
        ]
        nxt += [c.ends for c in credits if c.ends is not None and c.ends > t]
        nxt += [x.swap[0] for x in [*subs, *credits] if x.swap and x.swap[0] > t]
        if pick is not None:
            for name, w in pick.windows.items():
                rate = pace.per_hour.get(name, 0.0)
                mark = w[2] if w[0] < w[2] - _EPS else w[3]
                if rate > 0 and w[0] < mark - _EPS:
                    nxt.append(t + timedelta(hours=(mark - w[0]) / rate))
        for c in credits:
            d = _dollars(c)
            if c.rate > 0 and d is not None and d > _EPS:
                nxt.append(t + timedelta(hours=d / c.rate))
        t2 = max(min(nxt), t + timedelta(seconds=1))
        hours = (t2 - t).total_seconds() / 3600
        if pick is not None:
            for name, w in pick.windows.items():
                w[0] += pace.per_hour.get(name, 0.0) * hours
        for c in credits:
            if c.rate > 0 and _room(c):
                spend = c.rate * hours
                if c.left is not None:
                    c.left -= spend
                for lim in [*c.limits, *(c.swap[1] if c.swap else [])]:
                    lim[1] += spend
        t = t2
    return out


# ---------------------------------------------------------------- per kind of work


def serves(a: dict, kind: str) -> bool:
    return not a["rule"].get("for") or kind in a["rule"]["for"]


def _open(accounts: list[dict], at: datetime, tz) -> list[dict]:
    return [a for a in accounts if not store.closed(a, at, tz)]


def compute(
    root: Path | None,
    accounts: list[dict],
    use: dict[str, dict],
    memory: dict,
    at: datetime | None = None,
    credits: dict[str, _Credit] | None = None,
) -> dict:
    """{"pace": {...}, "kinds": [one row per kind of work]}. Nothing is written."""
    at = (at or datetime.now(UTC)).replace(microsecond=0)
    tz = when.zone(root) if root is not None else UTC
    live = _open(accounts, at, tz)
    pace = sub_pace(memory, {k: v for k, v in use.items() if any(a["id"] == k for a in live)}, at)
    subs = _subs(live, use)
    money = [a for a in live if a["type"] in store.MONEY_TYPES]
    cr = [credits[a["id"]] if credits and a["id"] in credits else _credit(root, a, at) for a in money]
    rates = {c.id: c.rate for c in cr}
    # the credits the caller counted are kept as they were (the what-if plays the same numbers twice)
    cr = [
        _Credit(
            c.id,
            c.rate,
            c.left,
            [list(x) for x in c.limits],
            c.ends,
            (c.swap[0], [list(x) for x in c.swap[1]]) if c.swap else None,
        )
        for c in cr
    ]
    line = timeline(subs, cr, pace, at)
    known = {s.id for s in subs} | {c.id for c in cr}
    sub_ids = {s.id for s in subs}
    rows = []
    for kind in store.KINDS:
        mine = [a for a in live if serves(a, kind)]
        none_set = not mine
        if none_set:  # nothing set for this kind: it starts on the subscriptions as before (routing)
            mine = [a for a in live if a["type"] == "subscription"]
        ids = {a["id"] for a in mine} & known
        out_at = back = None
        for t, room in line:
            if out_at is None and not (room & ids):
                out_at = t
            elif out_at is not None and room & ids:
                back = t
                break
        busy = (any(pace.per_hour.get(w, 0) > 0 for w in PERIOD_HOURS) and bool(ids & sub_ids)) or any(
            rates.get(i, 0) > 0 for i in ids
        )
        unlimited = any(a["id"] in ids and a["type"] in store.MONEY_TYPES and _no_limit(a) for a in mine)
        if not ids:
            state = "unknown"
        elif out_at is not None and out_at <= at:
            state = "out"
        elif out_at is not None:
            state = "soon" if (out_at - at) <= timedelta(hours=WARN_HOURS) else "ok"
        elif not busy:
            state = "idle"
        else:
            state = "ok"
        rows.append(
            {
                "kind": kind,
                "word": store.KIND_WORDS[kind],
                "accounts": [a["label"] for a in sorted(mine, key=lambda x: x["order"])],
                "none_set": none_set,
                "state": state,
                "until": switching._iso(out_at) if out_at else None,
                "back": switching._iso(back) if back else None,
                "hours": round((out_at - at).total_seconds() / 3600, 2) if out_at else None,
                "unlimited": unlimited,
            }
        )
    for r in rows:
        r["words"] = words(r, at, tz)
    return {
        "at": switching._iso(at),
        "pace": {
            "per_hour": {k: round(v, 3) for k, v in pace.per_hour.items()},
            "hours": pace.hours,
            "from_week": pace.from_week,
            "words": pace_words(pace),
        },
        "horizon_days": HORIZON_DAYS,
        "kinds": rows,
    }


def _no_limit(a: dict) -> bool:
    return not isinstance(a.get("left"), dict) and not any(x.get("unit") == "$" for x in a["rule"]["limits"])


def for_root(root: Path, accounts: list[dict] | None = None, use: dict | None = None, at=None) -> dict:
    """The forecast with what Usage knows now (the page and the commands)."""
    from .readers import cswap

    at = at or datetime.now(UTC)
    accounts = accounts if accounts is not None else store.load(root)["accounts"]
    if use is None:
        try:
            found = cswap.read() or []
        except cswap.ReaderError:
            found = []
        use = use_from_found(accounts, found)
    memory = switching._read(switching.memory_path(root))
    return compute(root, accounts, use, memory, at)


# ---------------------------------------------------------------- words


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def span_words(hours: float) -> str:
    """'about 40 minutes', 'about 1 hour', 'about 5 hours', 'about 2 days'."""
    if hours < 1:
        return f"about {plural(max(10, round(hours * 6) * 10), 'minute')}"
    if hours < 48:
        return f"about {plural(round(hours), 'hour')}"
    return f"about {plural(round(hours / 24), 'day')}"


def short_when(iso: str, at: datetime, tz: tzinfo | None) -> str:
    """'today 21:00', 'tomorrow 09:00', 'Tue 21:00', '12 Dec'."""
    t = store.to_time(iso).astimezone(tz)
    now = at.astimezone(tz)
    days = (t.date() - now.date()).days
    if days == 0:
        return f"today {t:%H:%M}"
    if days == 1:
        return f"tomorrow {t:%H:%M}"
    if days < 7:
        return f"{t:%a %H:%M}"
    return f"{t.day} {t:%b}"


def words(r: dict, at: datetime, tz: tzinfo | None) -> str:
    """The pill on the page: how long the kind of work lasts."""
    if r["state"] == "unknown":
        return NOT_READ
    if r["state"] == "out":
        return f"waits until {short_when(r['back'], at, tz)}" if r.get("back") else "waits: no room left"
    if r["state"] in ("soon", "ok") and r.get("until"):
        return f"lasts until {short_when(r['until'], at, tz)}"
    if r["state"] == "idle":
        return "not used today"
    return f"lasts more than {plural(HORIZON_DAYS, 'day')}"


def pace_words(p: Pace) -> str:
    if p.from_week:
        return "at this week's pace so far"
    return f"at the pace of the last {plural(round(p.hours), 'hour')}"


def change_lines(before: dict, after: dict, tz: tzinfo | None = None) -> list[str]:
    """What a change means for how long the work lasts: one sentence per group of kinds of work it moves.
    'Lead lasts until Mon 14:00 instead of Tue 21:00.' An empty list: nothing moves."""
    old = {r["kind"]: r for r in before["kinds"]}
    groups: dict[tuple[str, str], list[str]] = {}
    for r in after["kinds"]:
        o = old.get(r["kind"])
        if o is None or o["words"] == r["words"]:
            continue  # the same words (also moved by minutes inside them): nothing to tell
        groups.setdefault((r["words"], o["words"]), []).append(r["word"])
    out = []
    for (now, was), names in groups.items():
        out.append(_change_line(_and(names), len(names) > 1, now, was))
    return out


NOT_READ = "use not read yet"
# the pill's words (words()) inside a sentence: (the pill's start, for one kind, for more, after "instead of")
_IN_A_SENTENCE = (
    ("lasts ", "lasts ", "last ", "lasting "),
    ("waits: no room left", "waits with no room left", "wait with no room left", "waiting with no room left"),
    ("waits ", "waits ", "wait ", "waiting "),
    ("not used today", "is not used today", "are not used today", "not being used today"),
)


def _change_line(who: str, many: bool, now: str, was: str) -> str:
    """'Lead lasts until Mon 14:00 instead of Tue 21:00.' or '... instead of lasting more than 7 days.'"""
    if now == NOT_READ:
        return f"How long {who} {'last' if many else 'lasts'} is not known yet."
    said = f"{who} {_said(now, 2 if many else 1)}"
    if was == NOT_READ:
        return said + "."
    for same in ("lasts until ", "waits until "):
        if now.startswith(same) and was.startswith(same):
            return f"{said} instead of {was.removeprefix(same)}."
    return f"{said} instead of {_said(was, 3)}."


def _said(w: str, form: int) -> str:
    for row in _IN_A_SENTENCE:
        if w.startswith(row[0]):
            return row[form] + w[len(row[0]) :]
    return w


def summary_line(fc: dict) -> str:
    """One line for `orch usage list`: 'Lead lasts until Tue 21:00; Code not used today; ...'."""
    return "; ".join(f"{r['word']} {r['words']}" for r in fc["kinds"])


# ---------------------------------------------------------------- the warning (Home and phone)


def warn_hours(root: Path) -> float:
    """[usage] warn_hours in .orch/config.toml (1 to 72), else WARN_HOURS."""
    p = root / ".orch" / "config.toml"
    try:
        import tomllib

        v = tomllib.loads(p.read_text(encoding="utf-8-sig")).get("usage", {}).get("warn_hours")
    except (OSError, ValueError, ImportError, AttributeError):
        return WARN_HOURS
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 1 <= v <= 72:
        return float(v)
    return WARN_HOURS


def running_out(fc: dict, before: list[str], hours: float) -> list[str]:
    """The kinds of work the warning names now: running out within `hours` (not out already: a kind that waits
    has its own row). A kind already named stays named until it lasts CLEAR_FACTOR times longer again, so a
    forecast that moves around the mark never warns, clears and warns again."""
    if (fc.get("pace") or {}).get("from_week"):
        return []  # the pace is not measured yet (under an hour of looks): shown on the page, never warned
    at = store.to_time(fc["at"])
    out = []
    for r in fc["kinds"]:
        if not r.get("until") or r["state"] == "out":
            continue
        left_h = (store.to_time(r["until"]) - at).total_seconds() / 3600
        mark = hours * CLEAR_FACTOR if r["kind"] in before else hours
        if 0 < left_h <= mark:
            out.append(r["kind"])
    return out


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def warning_text(fc: dict, kinds: list[str], tz: tzinfo | None) -> tuple[str, str]:
    """(title, text) of the warning: the kinds in their usual order; the one that runs out first with how long it
    lasts; the others by when they run out (kinds with the same time share it); the way out."""
    at = store.to_time(fc["at"])
    named = [r for r in fc["kinds"] if r["kind"] in kinds]  # fc keeps the kinds' usual order
    title = f"Usage: {_and([r['word'] for r in named])} {'runs' if len(named) == 1 else 'run'} out soon"
    first = min(named, key=lambda r: r["until"])
    text = (
        f"At today's pace {first['word']} lasts {span_words(first['hours'] or 0)}, "
        f"until {short_when(first['until'], at, tz)}"
        + (f", and waits until {short_when(first['back'], at, tz)}" if first.get("back") else "")
        + "."
    )
    by_time: dict[str, list[str]] = {}
    for r in sorted((r for r in named if r is not first), key=lambda r: r["until"]):
        by_time.setdefault(short_when(r["until"], at, tz), []).append(r["word"])
    if by_time:
        text += " " + "; ".join(f"{_and(n)}: until {w}" for w, n in by_time.items()) + "."
    text += " Raise a stop or limit, turn on another account or give the work more accounts in Usage."
    return title[:200], text[:500]


# ---------------------------------------------------------------- what a change would do (the page, before Save)


def what_if(root: Path, verb: str, target: str) -> dict:
    """{"text"}: what one rule change would mean for how long the work lasts, tried on a copy of the accounts the
    same way a rule card is (sentence.preview, store.dry): nothing is written. Refused for anything but a rule
    change, and with the same words as the click when the change itself would be refused."""
    from . import sentence

    if verb not in sentence.VERBS:
        raise store.Refused("Only a change of a rule can be tried before it is saved.")
    try:
        view = sentence.preview(root, [(verb, target)])
    except store.Refused as e:
        if "nothing would change" in str(e):
            return {"text": "That is the rule now: nothing changes."}
        raise
    return {"text": view.get("lasts") or "How long the work lasts cannot be worked out now."}

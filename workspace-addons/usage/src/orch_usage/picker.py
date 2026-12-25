"""Usage picks the tool, the account and the model for one helper start, by the owner's share (ORCH-658).

    pick(root, request, share, sources, at)  -> Pick   (a source, or wait with a reason)
    started(root, start) / failed(root, start) / finished(root, start, spent)
    spread(root, day)                        -> starts and dollars per source that day

The request (one helper start):
    {"start": "<id, the same on every retry of this start>", "ticket": "ORCH-12",
     "kind": "lead|code|reviews|builds|scripts|helpers", "model": "opus|sonnet" (orch's pick)}

The share (what the owner sets, ORCH-657; every field may be missing):
    {"order": ["a_sub001", "a_key001", "a_cdx001"],   # fallback order; sources not named follow in their own order
     "week": {"wed": 70, "fri": 95},                  # subscriptions: percent of the week used allowed by the end of
                                                      #   that weekday (a straight line between the marks, 0 at the
                                                      #   start of the week, 100 at its end)
     "credit_kinds": ["reviews"],                     # kinds of work that go to an API key first
     "one_in": {"tool": "<a helper tool's registry name>", "every": 4},
                                                      # one in N code starts goes to that tool first
     "ahead_dollars_day": 10,                         # subscriptions ahead of the week line: up to N dollars a day
                                                      #   of new starts go to API keys instead
     "ahead_to": "api|tool|both", "ahead_tool": "<a helper tool's registry name>"}
                                                      # where those go: API keys, that tool (no dollar cap), or API
                                                      #   keys then that tool (default: API keys and helper tools)
The share the owner keeps (share.json, ORCH-657) has its own words; `sources.picker_share` turns it into this.

A source (one per account, built by the caller from accounts.json and the readers; labels and numbers only):
    {"id", "label", "tool": "<helper tool's registry name>", "tool_label": "<its name for people>", "type": "subscription|api-key|helper-tool", "on": bool,
     "at_limit": bool, "resets": "<UTC time it has room again>" | None,
     "week_used": percent (subscription) | None, "week_start": "<UTC start of its own week>" | None,
     "left": dollars left | None (unknown), "left_at": "<UTC time that number was read>" | None,
     "day_limit": dollars a day | None, "spent_today": dollars | None (a reader may lag: Usage counts the larger of
     it and the finished starts it knows of),
     "models": {"opus": "<the tool's model name>", ...} | None, "model": "<default model of the tool>" | None}

Money is held before the start: a pick writes a hold of the start's estimated dollars into starts.json under the
Usage lock, and every later pick counts the open holds against what is left and against the day limit, so two starts
at once cannot both take the last dollars. finished() replaces the hold with what the start really spent, failed()
gives the money back; both are final. Each start id is in the file once: a retry of a held, started or finished start gets the same
answer and no second hold; a retry after failed() picks again into the same entry, so it still counts once.
A hold that never started within HOLD_HOURS is treated as failed (the starter crashed); a start that never finished
within STARTED_HOURS too (the helper crashed): what it really spent is in the readers' numbers, not in the hold.

Days and weeks are UTC (the day starts at 00:00, the week on Monday 00:00). Entries older than KEEP_DAYS go.
Only labels, numbers and times: never a key or login.
"""

from __future__ import annotations

import itertools
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import computer, store

STARTS = "starts.json"
SCHEMA = "orch.usage-starts/1"
HOLD_HOURS = 2
STARTED_HOURS = (
    24  # a started helper that never said finished or failed (it crashed) gives its hold back then
)
KEEP_DAYS = 8
MONEY_TYPES = ("api-key", "helper-tool")
OPEN = ("held", "started")
# ORCH-4397: "routed" (not counted here) is a helper start the core's before-start question sent to an account
# (routing.decide). It holds no money, never expires as crashed and never counts toward a share or a day's starts; it
# only says which account the start ran on and why (spread.build lists it under Started today).
# ORCH-5433: until the core says that start began it is "asked", which counts nowhere: a start that waits in line is
# asked about again each time, and one taken out of the line never began.
ASKED_HOURS = 1  # the core says it within seconds of the answer; an older question began nothing
COUNTED = ("held", "started", "done")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_WORDS = dict(zip(DAYS, ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")))
# Dollars held for one start until its real spend is known: medians per ticket from our own records (ORCH-656).
ESTIMATE = {"opus": 3.70, "sonnet": 1.05, "haiku": 0.40}
ESTIMATE_DEFAULT = 2.40
KIND_WORDS = {
    "lead": "lead work",
    "code": "code work",
    "reviews": "review work",
    "builds": "build work",
    "scripts": "script work",
    "helpers": "helper work",
}


@dataclass
class Pick:
    start: str
    wait: bool = False
    source: str | None = None
    label: str | None = None
    tool: str | None = None
    account_type: str | None = None
    model: str | None = None
    dollars: float = 0.0
    why: str = ""
    until: str | None = None
    repeat: bool = False
    skipped: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---- the file ------------------------------------------------------------------------------------------------


def _path(root: Path) -> Path:
    return store.ensure(root) / STARTS


def _load(root: Path) -> dict:
    """The starts on file. No file yet: none. A file that cannot be read is refused, never overwritten: it holds
    money other starts count on."""
    try:
        text = _path(root).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise store.Refused(f"Usage cannot read its list of helper starts ({e.strerror}).") from None
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    starts = data.get("starts") if isinstance(data, dict) else None
    if isinstance(data, dict) and "schema" not in data and isinstance(starts, list):
        # the per-start route kept its starts in flight in this file until it got its own (route.STARTS): a list
        # of {key, at}, no money in it. Read as no starts, so the next save makes the file whole again.
        return {}
    if not isinstance(starts, dict):
        raise store.Refused(
            f"Usage's list of helper starts is damaged; fix or remove {_path(root).name} in the Usage folder."
        )
    return {k: v for k, v in (starts or {}).items() if isinstance(k, str) and isinstance(v, dict)}


def _save(root: Path, starts: dict) -> None:
    from orch import statefile  # the core, imported when used (Usage starts fast)

    d = store.ensure(root)
    d.mkdir(parents=True, exist_ok=True)
    body = (
        json.dumps({"schema": SCHEMA, "starts": starts}, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    )
    # a failed write leaves no temp file; Windows: a reader holding the file open is waited out
    statefile.write_text(_path(root), body)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%d")


def _tidy(starts: dict, at: datetime) -> None:
    """Old entries go; a hold that never started within HOLD_HOURS, or a start that never finished within
    STARTED_HOURS (its helper crashed), gives its money back."""
    keep_from = _day(at - timedelta(days=KEEP_DAYS))
    for sid in list(starts):
        e = starts[sid]
        if str(e.get("day", "")) < keep_from:
            del starts[sid]
            continue
        if e.get("state") == "asked":
            try:
                if at - store.to_time(e["at"]) > timedelta(hours=ASKED_HOURS):
                    del starts[sid]
            except (KeyError, TypeError, ValueError):
                del starts[sid]
            continue
        hours = {"held": HOLD_HOURS, "started": STARTED_HOURS}.get(e.get("state"))
        if hours is None:
            continue
        try:
            since = store.to_time((e["state"] == "started" and e.get("started_at")) or e["at"])
        except (KeyError, TypeError, ValueError):
            since = at
        if at - since > timedelta(hours=hours):
            e["note"] = "never started" if e["state"] == "held" else "never finished"
            e["state"] = "failed"


# ---- what is used ---------------------------------------------------------------------------------------------


def _money(e: dict) -> float:
    if e.get("state") in OPEN:
        return float(e.get("dollars") or 0)
    if e.get("state") == "done":
        spent = e.get("spent")
        return float(spent if spent is not None else e.get("dollars") or 0)
    return 0.0


def _open_holds(starts: dict, s: dict) -> float:
    """Dollars not yet in what is left: open holds, and finished starts that ended after `left_at` (the time the
    number left was read). Without `left_at` the number already counts every finished start."""
    since = s.get("left_at")
    total = 0.0
    for e in starts.values():
        if e.get("source") != s["id"]:
            continue
        if e.get("state") in OPEN:
            total += float(e.get("dollars") or 0)
        elif e.get("state") == "done" and since and str(e.get("ended") or "") > str(since):
            total += _money(e)
    return round(total, 4)


def _used_today(starts: dict, s: dict, day: str) -> float:
    """Dollars of the day on this source: what the reader saw or what this file knows of finished starts, whichever
    is more (a reader can lag behind a start that just ended), plus the open holds."""
    holds = sum(
        float(e.get("dollars") or 0)
        for e in starts.values()
        if e.get("source") == s["id"] and e.get("day") == day and e.get("state") in OPEN
    )
    done = sum(
        _money(e)
        for e in starts.values()
        if e.get("source") == s["id"] and e.get("day") == day and e.get("state") == "done"
    )
    seen = s.get("spent_today")
    return round(max(float(seen or 0), done) + holds, 4)


def _ahead_used(starts: dict, day: str) -> float:
    return round(sum(_money(e) for e in starts.values() if e.get("day") == day and e.get("ahead")), 4)


def _code_starts(starts: dict, day: str) -> int:
    return sum(
        1
        for e in starts.values()
        if e.get("day") == day and e.get("kind") == "code" and e.get("state") in COUNTED
    )


def week_line(week: dict | None, at: datetime, start: str | None = None) -> float | None:
    """Percent of the week a subscription may have used by `at` (straight line between the owner's marks).
    Without `start` the week is Monday to Sunday (UTC) and "wed" is Wednesday; with `start` (the subscription's own
    week start, its reset minus 7 days) "wed" is the end of day 3 of that week."""
    marks = []
    for k, v in (week or {}).items():
        if k in DAYS and isinstance(v, (int, float)) and 0 <= v <= 100:
            marks.append(((DAYS.index(k) + 1) * 24.0, float(v)))  # by the END of that day
    if not marks:
        return None
    t = at.astimezone(UTC)
    hours = t.weekday() * 24 + t.hour + t.minute / 60
    if start:
        try:
            hours = min(max((t - store.to_time(start)).total_seconds() / 3600, 0.0), 168.0)
        except ValueError:
            pass
    points = [(0.0, 0.0), *sorted(marks), (168.0, 100.0)]
    for (h0, v0), (h1, v1) in itertools.pairwise(points):
        if h0 <= hours <= h1:
            return v0 if h1 == h0 else round(v0 + (v1 - v0) * (hours - h0) / (h1 - h0), 1)
    return 100.0


def estimate(request: dict) -> float:
    return ESTIMATE.get(str(request.get("model") or ""), ESTIMATE_DEFAULT)


# ---- the choice -----------------------------------------------------------------------------------------------


def _fmt(v: float) -> str:
    return store.fmt_value(round(v, 2), "$")


def _ordered(sources: list[dict], share: dict) -> list[dict]:
    order = [x for x in (share.get("order") or []) if isinstance(x, str)]
    named = {x: i for i, x in enumerate(order)}
    return sorted(sources, key=lambda s: (0, named[s["id"]]) if s["id"] in named else (1, sources.index(s)))


def _room(s: dict, need: float, starts: dict, day: str) -> tuple[bool, str]:
    if not s.get("on", True):
        return False, "off"
    if s.get("at_limit"):
        return False, "at its limit" if s.get("type") in MONEY_TYPES else "at its stop"
    if s.get("type") in MONEY_TYPES:
        left = s.get("left")
        if left is not None:
            free = float(left) - _open_holds(starts, s)
            if float(left) <= 0:
                return False, "empty"
            if free < need:
                return False, f"only {_fmt(max(free, 0))} left"
        lim = s.get("day_limit")
        if lim is not None and _used_today(starts, s, day) + need > float(lim):
            return False, f"at its day limit of {_fmt(float(lim))}"
    return True, ""


def _model(s: dict, request: dict) -> str | None:
    want = request.get("model")
    models = s.get("models") or {}
    if want in models:
        return models[want]
    if s.get("model"):
        return s["model"]
    return want  # a tool that takes orch's own model names


def _wake(sources: list[dict], at: datetime, day_limited: bool) -> str | None:
    times = []
    for s in sources:
        if s.get("on", True) and s.get("resets"):
            try:
                t = store.to_time(s["resets"])
            except ValueError:
                continue
            if t > at:
                times.append(t)
    if day_limited:
        u = at.astimezone(UTC)
        times.append(datetime(u.year, u.month, u.day, tzinfo=UTC) + timedelta(days=1))
    return _iso(min(times)) if times else None


def _choose(request: dict, share: dict, sources: list[dict], starts: dict, at: datetime) -> tuple[Pick, bool]:
    """(the pick, counted against the ahead budget)."""
    day = _day(at)
    kind = str(request.get("kind") or "helpers")
    need = estimate(request)
    ordered = _ordered([s for s in sources if isinstance(s, dict) and s.get("id")], share)
    subs = [s for s in ordered if s.get("type") == "subscription"]
    money = [s for s in ordered if s.get("type") in MONEY_TYPES]

    first: list[dict] = []
    reason = "first in the order"
    ahead = False
    one_in = share.get("one_in") if isinstance(share.get("one_in"), dict) else {}
    n, tool = one_in.get("every"), one_in.get("tool")
    lines = {}
    for s in subs:
        if s.get("week_used") is not None:
            ln = week_line(share.get("week"), at, s.get("week_start"))
            if ln is not None:
                lines[s["id"]] = ln
    # a subscription ahead of its week line goes after the ones on pace: the owner wants it saved
    behind = [s for s in subs if s["id"] in lines and float(s["week_used"]) > lines[s["id"]]]
    on_pace = [s for s in subs if s.get("on", True) and s not in behind]
    if behind and on_pace:  # only among the subscriptions: they move after the last one on pace
        rest_ = [s for s in ordered if s not in behind]
        at_ = rest_.index(on_pace[-1]) + 1
        ordered = rest_[:at_] + behind + rest_[at_:]
    else:
        behind = []
    keys = [s for s in money if s.get("type") == "api-key"]
    if kind in (share.get("credit_kinds") or []):
        first = keys  # API credit first; a helper tool only as a fallback
        reason = f"{KIND_WORDS.get(kind, kind)} goes to API credit"
    elif (
        kind == "code" and tool and isinstance(n, int) and n > 0 and (_code_starts(starts, day) + 1) % n == 0
    ):
        same = [s for s in ordered if s.get("tool") == tool]
        first = sorted(same, key=lambda s: s.get("type") != "subscription")  # flat price first, then a key
        name = next((s.get("tool_label") for s in same if s.get("tool_label")), tool)
        reason = f"one in {n} code starts goes to {name}"
    else:
        cap = share.get("ahead_dollars_day")
        to, ahead_tool = share.get("ahead_to"), share.get("ahead_tool")
        on_subs = [s for s in subs if s.get("on", True) and s["id"] in lines]
        same = sorted(
            [s for s in ordered if ahead_tool and s.get("tool") == ahead_tool],
            key=lambda s: s.get("type") != "subscription",
        )  # flat price first, then a key
        targets = {"api": keys, "tool": same, "both": keys + [s for s in same if s not in keys]}.get(
            to, money
        )
        room = to == "tool" or (cap and _ahead_used(starts, day) + need <= float(cap))
        if on_subs and targets and room and all(float(s["week_used"]) > lines[s["id"]] for s in on_subs):
            first = targets
            ahead = True
            least = min(on_subs, key=lambda s: float(s["week_used"]) - lines[s["id"]])
            used, line = float(least["week_used"]), lines[least["id"]]
            reason = f"subscriptions are ahead of the week ({used:g}% used, {line:g}% planned by now)"
            if to != "tool":
                reason += f", {_fmt(_ahead_used(starts, day))} of {_fmt(float(cap))} for that used today"
    rest = [s for s in ordered if s not in first]
    skipped = []
    day_limited = False
    for s in [*first, *rest]:
        ok, why = _room(s, need, starts, day)
        if not ok:
            skipped.append(f"{s.get('label') or s['id']} {why}")
            day_limited = day_limited or why.startswith("at its day limit")
            continue
        chosen_reason = reason if s in first else ("first with room" if skipped else "first in the order")
        if s not in first and s.get("type") == "subscription" and behind and s not in behind:
            chosen_reason += "; " + ", ".join(
                f"{b.get('label') or b['id']} is ahead of its week ({float(b['week_used']):g}% used, "
                f"{lines[b['id']]:g}% planned by now)"
                for b in behind
            )
        text = f"runs on {s.get('label') or s['id']}: {chosen_reason}"
        if s.get("type") in MONEY_TYPES:
            lim = s.get("day_limit")
            used = _used_today(starts, s, day)
            text += f"; {_fmt(used + need)} of {_fmt(float(lim))} today" if lim is not None else ""
        if skipped:
            text += f" (skipped: {', '.join(skipped)})"
        return (
            Pick(
                start=request["start"],
                source=s["id"],
                label=s.get("label") or s["id"],
                tool=s.get("tool"),
                account_type=s.get("type"),
                model=_model(s, request),
                dollars=need if s.get("type") in MONEY_TYPES else 0.0,
                why=text,
                skipped=skipped,
            ),
            ahead and s in first,
        )
    why = "waits: no account has room" + (f" ({', '.join(skipped)})" if skipped else " (none is set up)")
    return Pick(
        start=request["start"], wait=True, why=why, until=_wake(ordered, at, day_limited), skipped=skipped
    ), False


def pick(
    root: Path, request: dict, share: dict | None, sources: list[dict], at: datetime | None = None
) -> Pick:
    """Pick a source for this start and hold its money, or say wait. Same start id = same answer, counted once."""
    at = at or datetime.now(UTC)
    sid = str(request.get("start") or "").strip()
    if not sid:
        raise store.Refused("A helper start needs its start id.")
    request = {**request, "start": sid}
    with store._lock(root):
        starts = _load(root)
        _tidy(starts, at)
        old = starts.get(sid)
        if old and old.get("state") in COUNTED:
            _save(root, starts)
            return Pick(
                start=sid,
                source=old.get("source"),
                label=old.get("label"),
                tool=old.get("tool"),
                account_type=old.get("type"),
                model=old.get("model"),
                dollars=float(old.get("dollars") or 0),
                why=old.get("why", ""),
                repeat=True,
            )
        p, ahead = _choose(request, share or {}, sources, starts, at)
        if not p.wait:
            starts[sid] = {
                "state": "held",
                "at": _iso(at),
                "day": _day(at),
                "ticket": request.get("ticket"),
                "kind": request.get("kind") or "helpers",
                "source": p.source,
                "label": p.label,
                "tool": p.tool,
                "type": p.account_type,
                "model": p.model,
                "dollars": p.dollars,
                "ahead": ahead,
                "why": p.why,
                "tries": int((old or {}).get("tries", 0)) + 1,
                "workspace": computer.label(root),  # ORCH-943: the split per workspace on the page
            }
        _save(root, starts)
        return p


def _set(root: Path, sid: str, state: str, spent: float | None = None, at: datetime | None = None) -> bool:
    with store._lock(root):
        starts = _load(root)
        e = starts.get(sid)
        if not e:
            return False
        if state == "started" and e.get("state") != "held":
            return False
        if state in ("failed", "done") and e.get("state") not in OPEN:
            return False  # failed and finished are final; a second call changes nothing
        e["state"] = state
        if state == "started":
            e["started_at"] = _iso(at or datetime.now(UTC))
        if state == "done":
            e["spent"] = None if spent is None else round(float(spent), 4)
            e["ended"] = _iso(at or datetime.now(UTC))
        _save(root, starts)
        return True


def started(root: Path, start: str, at: datetime | None = None) -> bool:
    """The helper is running: its hold stays until finished() or failed(), or STARTED_HOURS (it crashed)."""
    return _set(root, start, "started", at=at)


def failed(root: Path, start: str) -> bool:
    """The start did not happen: the money goes back and it does not count. A retry picks again."""
    return _set(root, start, "failed")


def finished(root: Path, start: str, spent: float | None = None, at: datetime | None = None) -> bool:
    """The helper ended: its real spend replaces the hold (unknown spend keeps the hold as the number)."""
    return _set(root, start, "done", spent, at)


def routed(
    root: Path,
    req: dict,
    a: dict,
    kind: str,
    model: str | None,
    why: str,
    at: datetime | None = None,
    own: bool = True,
) -> str | None:
    """ORCH-4397: write down that the before-start answer sent this helper start to account `a`, and why, so the
    Usage page can show which account each helper started on today. Never raises: a start never waits on this.
    ORCH-5433: a core that says when the start began (`tells`) gets the entry's id for that and the entry is only
    "asked" until began(); an older core says nothing more, so its start is written at the question. own: the
    start runs on the login in use or the tool's own, not on a key or subscription the core opens for it."""
    at = at or datetime.now(UTC)
    ticket = req.get("ticket") if isinstance(req.get("ticket"), str) else None
    try:
        with store._lock(root):
            starts = _load(root)
            _tidy(starts, at)
            tells = req.get("tells") is True
            sid = f"route:{ticket or '-'}:{uuid.uuid4().hex[:12] if tells else _iso(at)}"
            starts[sid] = {
                "state": "asked" if tells else "routed",
                "at": _iso(at),
                "day": _day(at),
                "ticket": ticket,
                "key": str(req.get("key") or "")[:20] or None,
                "title": str(req.get("title") or "")[:80] or None,
                "kind": kind,
                "source": a["id"],
                "label": a["label"],
                "type": a["type"],
                "tool": a.get("tool") or req.get("agent"),
                "model": model,
                "why": why[:200],
                "workspace": computer.label(root),
                **({"own": own} if tells else {}),
            }
            _save(root, starts)
            return sid if tells else None
    except (store.Refused, OSError):
        return None


def began(root: Path, msg: dict, used: dict | None, at: datetime | None = None) -> bool:
    """ORCH-5433: the start of an "asked" entry (`tell`) has begun, on account `used` (None: not known, and the
    entry goes: no account rather than the wrong one). Once per entry. A start orch tried once more because its
    first helper never came up (`retry_of`) takes the first one's place."""
    at = at or datetime.now(UTC)
    sid = msg.get("tell")
    with store._lock(root):
        starts = _load(root)
        e = starts.get(sid) if isinstance(sid, str) else None
        if not e or e.get("state") != "asked":
            return False
        first = msg.get("retry_of")
        if isinstance(first, str) and first:
            for k in [k for k, x in starts.items() if x.get("state") == "routed" and x.get("run") == first]:
                del starts[k]
        if used is None:
            del starts[sid]
        else:
            if used["id"] != e.get("source") and msg.get("why"):
                e["why"] = str(msg["why"])[:200]
            e.pop("own", None)
            e.update(
                state="routed", at=_iso(at), day=_day(at), run=str(msg.get("run") or "")[:64] or None,
                source=used["id"], label=used["label"], type=used["type"],
            )  # fmt: skip
        _tidy(starts, at)
        _save(root, starts)
        return used is not None


def asked(root: Path, sid: object) -> dict | None:
    """The entry of a start the core asked about and has not said began."""
    e = _load(root).get(sid) if isinstance(sid, str) else None
    return e if e and e.get("state") == "asked" else None


def spread(root: Path, day: str) -> dict[str, dict]:
    """Per source that day: {"label", "starts", "dollars"} over held, started and finished starts."""
    out: dict[str, dict] = {}
    for e in _load(root).values():
        if e.get("day") != day or e.get("state") not in COUNTED:
            continue
        row = out.setdefault(e.get("source"), {"label": e.get("label"), "starts": 0, "dollars": 0.0})
        row["starts"] += 1
        row["dollars"] = round(row["dollars"] + _money(e), 4)
    return out

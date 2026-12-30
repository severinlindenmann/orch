"""Early switching: every 30 seconds read the subscriptions' use and keep the first account in order that is under
its limits and would not reach one within 10 minutes at the current pace. Switches through the account switcher.

Without the switcher, or with switching turned off (`orch usage switching off`), Usage only shows and warns: it
works out the same choice and writes "would switch" in the history, but never switches.

Pace: how fast the work uses a subscription (percent per minute per window), measured on the active account over
the last minutes and applied to every candidate (the same work moves with the switch).

An account left near its stop is not taken back until that window starts again or its use drops (`left` in the memory,
ORCH-4830); until then it is used only when no other account has room. The loop, a helper start and an ask share the
one check (judge).

Files in the Usage folder of this computer (computer.py): `settings.json` {"switching": bool, "pace_order": bool} (written by the command; switching is
off until the person turns it on, pace_order is on until they turn it off) and `switching.json` (the loop's own memory: samples, pace, the last choice). Each look also writes `budget.json`
in this workspace's .orch/addons/usage/ (the week and 5-hour use of every subscription that is on, read by orch's
dispatcher, ORCH-507). Only labels, numbers and times.

Another program that switches accounts (ORCH-612): Usage remembers the account it put in use. When the account in
use changes without Usage, it writes that in the history and switches away once more; when the other program
switches back again, Usage stops switching away from that account and asks the person once which rule should win
(`orch usage needs`: Usage's rules win = `switching on`, the other program wins = `switching off`).
"""

from __future__ import annotations

import contextlib
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import computer, store, when
from .readers import SubscriptionUse, cswap

EVERY_SECONDS = 30
AHEAD_MINUTES = 10
PACE_MINUTES = 10  # samples older than this do not count for the pace
MIN_SPAN_SECONDS = (
    300  # the pace needs samples this far apart: the switcher refreshes its numbers only every few
)
# minutes, so a shorter look reads one refresh as a burst of use (ORCH-93 finding 8)
TRUST_SPAN_SECONDS = 300  # a lower pace replaces a higher remembered one only when measured over this long
PACE_FORGET_MINUTES = 30  # a remembered pace older than this is dropped
WINDOW_LENGTH = {"5h": timedelta(hours=5), "week": timedelta(days=7)}  # for a window with no reset time
RESET_SLACK = timedelta(minutes=5)  # a reset time that moved by less than this is the same window
RETRY_MINUTES = 10  # a failed switch to the same account is tried again (and written down) after this
WINDOW_OF = {"5h": "5h", "week": "week"}  # rule period -> switcher window
# ORCH-642: a window the account's rule sets no limit for: switch early at this percent (the account still counts
# as having room up to 100 %). Without it an account with only a weekly limit was left only AT 100 % of its
# 5 hours, after every helper had stopped on it.
DEFAULT_EARLY = {"5h": 90.0, "week": 100.0}
SWITCH_TIMEOUT = 30
FIGHT_MINUTES = 60  # outside switches back to the same account this close together count as one fight
FIGHT_TRIES = 1  # after an outside switch Usage switches away this many times more, then stops and asks
# ORCH-3841: the account a helper start ran on (its kind's 'for' rule picked it) is kept by the loop this long after
# the last such start, while it stays good. Without it the loop went back to the first account in order 30 s later
# and the next start of that kind switched again: every flip a real account switch.
SERVED_MINUTES = 30


CLEAR_MINUTES = 10  # a warning counts as cleared only after it was gone this long (no new card per flicker)
FRESH_MINUTES = 15  # a warning from an older look is not shown: the loop stopped, so it may be out of date
WARNINGS = ("all-at-limit", "switch-failed", "runs-out", "lapses")
FORECAST_SECONDS = 300  # the forecast (forecast.py) is played forward at most this often by the loop


# ---------------------------------------------------------------- files


def _read(p: Path) -> dict:
    """{} when missing or unreadable (the core's shared state-file helper: utf-8, a byte order mark skipped)."""
    from orch import statefile  # the core, imported when used (Usage starts fast)

    return statefile.read_json(p)


def _write(p: Path, data: dict) -> None:
    """New file + rename; on Windows a reader holding the file open is waited out (shared helper)."""
    from orch import statefile  # the core, imported when used (Usage starts fast)

    statefile.write_json(p, data, indent=1)


def settings_path(root: Path) -> Path:
    return store.ensure(root) / "settings.json"


def budget_path(root: Path) -> Path:
    """`budget.json`: the use of every subscription that is on, for orch's dispatcher (schema orch.budget/1)."""
    from . import computer

    return computer.local_dir(root) / "budget.json"  # the dispatcher reads .orch/addons/*/budget.json


def budget(cands: list[Candidate], at: datetime) -> dict:
    """The orch.budget/1 document: per subscription that is on, its week and 5-hour use and limits. Only
    numbers and times; an account whose week use is unknown is left out."""
    rows = []
    for c in cands:
        if c.use.disabled:
            continue
        caps = {w: full for w, _, full in _limits(c.account)}  # the full mark (rule value, else 100 %)
        week, short = c.use.windows.get("week"), c.use.windows.get("5h")
        if week is None or week.pct is None:
            continue
        row = {
            "week_used": float(week.pct),
            "week_cap": caps.get("week", 100.0),
            "week_resets_at": week.resets_at,
            "active": c.use.active is True,  # ORCH-4211: the dispatcher paces only the account helpers use
            # ORCH-4784: whose numbers these are and when they were read: room after a stop ends its hold
            "account": c.account["label"][:64],
            "provider": c.account.get("provider"),
            "read_at": c.use.fetched_at,
        }
        if short is not None and short.pct is not None:
            row.update(short_used=float(short.pct), short_cap=caps.get("5h", 100.0))
            if short.resets_at:  # ORCH-2878: orch's held starts go on by themselves at this reset
                row["short_resets_at"] = short.resets_at
        rows.append(row)
    return {"schema": "orch.budget/1", "at": _iso(at), "accounts": rows}


def _beside(root: Path, accounts: list[dict], at: datetime | None = None) -> dict:
    """ORCH-4784, for budget.json: "tools" = helper tools on their own login that the person has shown here, with
    their fullest window; "more" = API credits and helper tools a helper can run on (not removed, off or past
    their own end: the same check as a helper start, store.closed). Never raises."""
    from . import apikey, gateway, others
    from .readers import chatgpt

    try:
        tools = []
        tool = chatgpt.tool()  # reads the tool's own files here, never the network
        r = others.read_one(tool["name"]) if tool and others.shown(root).get(tool["name"]) else None
        used = [w["pct"] for w in r["use"].values() if w.get("pct") is not None] if r else []
        if r and r["status"] == "ok" and used:
            tools.append({"agent": r["id"], "used": float(max(used)), "read_at": r["fetched_at"]})
        more = [
            {"account": a["label"][:64]}
            for a in accounts
            if not store.closed(a, at or datetime.now(UTC))
            and a["type"] != "subscription"
            and a.get("tool")
            and (not a.get("gateway") or gateway.has_key(root, a))
            and (not a.get("keyname") or apikey.has_key(root, a))
        ]
    except Exception:  # noqa: BLE001 - numbers beside the budget never stop the look
        return {}
    return {**({"tools": tools} if tools else {}), **({"more": more} if more else {})}


def memory_path(root: Path) -> Path:
    return store.ensure(root) / "switching.json"


def switching_on(root: Path) -> bool:
    return _read(settings_path(root)).get("switching") is True


def set_switching(root: Path, who: str, on: bool) -> bool:
    """Turn switching on or off; True when it changed. Written in the history.

    `on` while Usage holds still because another program kept switching back (see held()) is the person's answer
    "Usage's rules win": Usage switches by itself again (True). Any answer settles the hold: it counts up `answers`
    in settings.json, which the loop reads (the loop alone writes its memory, so this never races with a look)."""
    with store._lock(root):
        cur = switching_on(root)
        hold = held(root) if on else None
        if cur == on and not hold:
            return False
        s = _read(settings_path(root))
        s["switching"] = on
        s["answers"] = answers(root) + 1
        _write(settings_path(root), s)
        if cur == on:
            row = {
                "what": "switching again: Usage's rules win",
                "account": hold.get("account"),
                "label": hold.get("label") or "Usage",
                "before": "stopped",
                "after": True,
            }
        else:
            row = {
                "what": "switching turned on" if on else "switching turned off",
                "account": None,
                "label": "Usage",
                "before": cur,
                "after": on,
            }
        store._append_history(root, [{"at": store.now(), "who": who, **row}])
    return True


def answers(root: Path) -> int:
    n = _read(settings_path(root)).get("answers")
    return n if isinstance(n, int) and not isinstance(n, bool) else 0


def _live_hold(memory: dict, root: Path) -> dict | None:
    hold = memory.get("hold")
    if not isinstance(hold, dict) or hold.get("answers") != answers(root):
        return None  # answered since (or a broken entry)
    return hold


def held(root: Path) -> dict | None:
    """Usage stopped switching because another program keeps switching back, and nobody answered yet."""
    if not switching_on(root):
        return None
    return _live_hold(_read(memory_path(root)), root)


WARNING_WORDS = {
    "all-at-limit": "every account is full or near its stop",
    "switch-failed": "could not switch to an account",
    "runs-out": "a kind of work runs out soon",
    "lapses": "part of a subscription's week will lapse",
}


def seen(root: Path) -> dict:
    """{warning: since} the person said Got it to (settings.json); that warning stays hidden until it comes back."""
    s = _read(settings_path(root)).get("seen")
    return {k: v for k, v in s.items() if k in WARNINGS and isinstance(v, str)} if isinstance(s, dict) else {}


def mark_seen(root: Path, who: str, warning: str, since: str | None = None) -> bool:
    """Got it: hide this warning until it clears and comes back. `since` (from the card) must be the warning that
    is showing now, so a late click never hides a newer one. True when it changed. Written in the history."""
    if warning not in WARNINGS:
        raise store.Refused(f"Usage has no warning '{warning}'. Warnings: {', '.join(WARNINGS)}.")
    with store._lock(root):
        live = _read(memory_path(root)).get("warnings")
        cur = live.get(warning) if isinstance(live, dict) else None
        if not isinstance(cur, dict) or cur.get("cleared") or not isinstance(cur.get("since"), str):
            raise store.Refused("That warning is not showing any more.")
        if since is not None and since != cur["since"]:
            raise store.Refused("That warning changed since. Reload the page and look again.")
        s = _read(settings_path(root))
        marks = s.get("seen") if isinstance(s.get("seen"), dict) else {}
        if marks.get(warning) == cur["since"]:
            return False
        s["seen"] = {**{k: v for k, v in marks.items() if k in WARNINGS}, warning: cur["since"]}
        _write(settings_path(root), s)
        store._append_history(
            root,
            [
                {
                    "at": store.now(),
                    "who": who,
                    "what": f"warning seen: {WARNING_WORDS[warning]}",
                    "account": cur.get("to"),
                    "label": cur.get("label") or "Usage",
                    "before": "shown",
                    "after": "hidden until it comes back",
                }
            ],
        )
    return True


def _episodes(old, now: dict, at: datetime) -> dict:
    """Each warning keeps the time it started (`since`) while it lasts. Gone, it is kept `cleared` for CLEAR_MINUTES:
    back within that time it is the same warning (same since); after that it is forgotten, so it starts anew."""
    old = old if isinstance(old, dict) else {}
    out = {}
    for k in WARNINGS:
        prev = old.get(k) if isinstance(old.get(k), dict) else None
        if prev and not isinstance(prev.get("since"), str):
            prev = None
        gone = prev and isinstance(prev.get("cleared"), str) and at - store.to_time(prev["cleared"])
        if gone and gone >= timedelta(minutes=CLEAR_MINUTES):
            prev = None  # gone long enough (also when no look came between): it starts anew
        if k in now:  # the same warning while it lasts, also when another account is the one that fails now
            out[k] = {**now[k], "since": prev["since"] if prev else _iso(at)}
        elif prev:
            cleared = prev.get("cleared") or _iso(at)
            if at - store.to_time(cleared) < timedelta(minutes=CLEAR_MINUTES):
                out[k] = {**prev, "cleared": cleared}
    return out


def config(root: Path) -> dict:
    """[usage] in .orch/config.toml: every_seconds, ahead_minutes (defaults 30 and 10)."""
    out = {"every_seconds": EVERY_SECONDS, "ahead_minutes": AHEAD_MINUTES}
    p = root / ".orch" / "config.toml"
    try:
        import tomllib

        t = tomllib.loads(p.read_text(encoding="utf-8-sig")).get("usage", {})
    except (OSError, ValueError, ImportError):
        return out
    if not isinstance(t, dict):
        return out
    for k, lo, hi in (("every_seconds", 10, 3600), ("ahead_minutes", 1, 600)):
        v = t.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi:
            out[k] = v
    return out


def _tell_manager(root: Path, row: dict) -> None:
    """The order moved by itself: on the record of this workspace's Manager while it is on (ORCH-4698)."""
    try:
        from orch import managerparts
    except ImportError:  # no orch core, or an older one
        return
    managerparts.did(root, "usage-pace", f"{row['label']} is used first now", why=str(row.get("why") or ""))


# ---------------------------------------------------------------- pace


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- the loop's last look, for a start (ORCH-3870)

FOUND_FRESH_SECONDS = 90  # a start uses the loop's last look up to this old (3 looks at the default 30 s)
STALE_MINUTES = 30  # the switcher's own numbers of an account (fetched_at) older than this are not used


def _found_row(f: SubscriptionUse) -> dict:
    """What a look read, kept for the next starts: the hash key, label and numbers, never an address."""
    return {
        "key": f.key,
        "label": f.label,
        **({"full": f.full} if f.full else {}),
        "slot": f.slot,
        "active": f.active,
        "windows": {
            n: {"pct": w.pct, "resets_at": w.resets_at, "lasts_to_reset": w.lasts_to_reset}
            for n, w in f.windows.items()
        },
        "models": {n: {"pct": w.pct, "resets_at": w.resets_at} for n, w in f.models.items()},
        "fetched_at": f.fetched_at,
        "status": f.status,
        "disabled": f.disabled,
    }


def _from_row(r) -> SubscriptionUse | None:
    from .readers import Window

    if not isinstance(r, dict) or not isinstance(r.get("key"), str) or not isinstance(r.get("slot"), int):
        return None
    windows = {}
    for n, w in (r.get("windows") or {}).items():
        if n in ("5h", "week") and isinstance(w, dict):
            pct = w.get("pct")
            windows[n] = Window(
                pct=float(pct) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None,
                resets_at=w.get("resets_at") if isinstance(w.get("resets_at"), str) else None,
                lasts_to_reset=w.get("lasts_to_reset") if isinstance(w.get("lasts_to_reset"), bool) else None,
            )
    models = {}
    for n, w in (r.get("models") if isinstance(r.get("models"), dict) else {}).items():
        if n in store.MODEL_FAMILIES and isinstance(w, dict):
            pct = w.get("pct")
            models[n] = Window(
                pct=float(pct) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None,
                resets_at=w.get("resets_at") if isinstance(w.get("resets_at"), str) else None,
            )
    return SubscriptionUse(
        key=r["key"],
        label=str(r.get("label") or "")[:40],
        full=r["full"][:200] if isinstance(r.get("full"), str) else None,
        slot=r["slot"],
        active=r.get("active") is True,
        windows=windows,
        models=models,
        fetched_at=r.get("fetched_at") if isinstance(r.get("fetched_at"), str) else None,
        status=str(r.get("status") or "ok")[:20],
        disabled=r.get("disabled") is True,
    )


def last_found(root: Path, at: datetime) -> list[SubscriptionUse] | None:
    """What the Usage loop read at its last look, when that look is at most FOUND_FRESH_SECONDS old (a start then
    runs no switcher of its own); None when there is none that fresh."""
    seen = _read(memory_path(root)).get("found")
    if not isinstance(seen, dict) or not isinstance(seen.get("accounts"), list):
        return None
    try:
        age = (at - store.to_time(str(seen.get("at")))).total_seconds()
    except (TypeError, ValueError):
        return None
    if not -5 <= age <= FOUND_FRESH_SECONDS:  # a look from the future is a clock that jumped: not trusted
        return None
    rows = [_from_row(r) for r in seen["accounts"]]
    return [r for r in rows if r is not None]


def mark_active(memory: dict, key: str) -> None:
    """The loop or a start switched to the account with this key: the kept look says so until the loop reads again."""
    seen = memory.get("found")
    if isinstance(seen, dict) and isinstance(seen.get("accounts"), list):
        for r in seen["accounts"]:
            if isinstance(r, dict):
                r["active"] = r.get("key") == key


def stale(use: SubscriptionUse, at: datetime) -> bool:
    """The switcher fetched this account's numbers more than STALE_MINUTES ago (an unreadable time: not stale)."""
    if not use.fetched_at:
        return False
    try:
        t = datetime.fromisoformat(use.fetched_at)
        if t.tzinfo is None:
            t = t.replace(tzinfo=UTC)
        return at - t > timedelta(minutes=STALE_MINUTES)
    except (TypeError, ValueError):
        return False


def update_pace(memory: dict, active: SubscriptionUse | None, at: datetime) -> dict[str, float]:
    """Add the active account's use to the samples and return the pace per window (percent per minute).

    Samples belong to one account and one window period (its reset time): a switch or a reset starts them anew,
    but the last measured pace stays remembered for a while."""
    samples = memory.setdefault("samples", {})
    paces = memory.setdefault("pace", {})
    if active is not None:
        for name, w in active.windows.items():
            if w.pct is None:
                continue
            cur = samples.get(name)
            if (
                not isinstance(cur, dict)
                or cur.get("key") != active.key
                or cur.get("resets_at") != w.resets_at
            ):
                cur = {"key": active.key, "resets_at": w.resets_at, "points": []}
            pts = [p for p in cur.get("points", []) if isinstance(p, list) and len(p) == 2]
            if pts and w.pct < pts[-1][1]:  # use went down: a reset the reset time did not show
                pts = []
            pts.append([_iso(at), float(w.pct)])
            cutoff = at - timedelta(minutes=PACE_MINUTES)
            pts = [p for p in pts if store.to_time(p[0]) >= cutoff]
            cur["points"] = pts
            samples[name] = cur
            span = (store.to_time(pts[-1][0]) - store.to_time(pts[0][0])).total_seconds()
            if span >= MIN_SPAN_SECONDS:
                rate = max(0.0, (pts[-1][1] - pts[0][1]) / (span / 60))
                old = paces.get(name)
                if (
                    span < TRUST_SPAN_SECONDS
                    and isinstance(old, dict)
                    and isinstance(old.get("per_minute"), (int, float))
                    and old["per_minute"] > rate
                ):
                    rate = float(old["per_minute"])  # a fresh, short look (the switcher reads use only now
                    # and then) must not undo the pace that moved us: that would switch back and forth
                paces[name] = {"per_minute": round(rate, 4), "at": _iso(at)}
    out = remembered_pace(memory, at)
    for name in [n for n in paces if n not in out]:
        paces.pop(name, None)
    return out


def remembered_pace(memory: dict, at: datetime) -> dict[str, float]:
    """The pace per window (percent per minute) kept in the loop's memory, still fresh at `at`. The memory holds
    {"per_minute", "at"} per window; judge needs the number (ORCH #2740: the before-start ask got the dict)."""
    paces = memory.get("pace") if isinstance(memory, dict) else None
    out: dict[str, float] = {}
    for name, p in paces.items() if isinstance(paces, dict) else ():
        if not isinstance(p, dict) or not isinstance(p.get("per_minute"), (int, float)):
            continue
        try:
            age = at - store.to_time(str(p.get("at")))
        except ValueError:
            continue
        if age > timedelta(minutes=PACE_FORGET_MINUTES):
            continue
        out[name] = float(p["per_minute"])
    return out


# ---------------------------------------------------------------- the accounts left near a stop (ORCH-4830)


def _when(text) -> datetime | None:
    try:
        t = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def note_left(memory: dict, active: Candidate | None, at: datetime) -> None:
    """Remember which windows of the account in use are near or at their stop, so that whoever switches away (the
    loop or a start) leaves this behind. In use with room again: forgotten."""
    left = live_left(memory, at)
    if active is not None:
        left.pop(active.use.key, None)
        rows = {}
        for name, stop in active.near.items():
            w = active.use.windows[name]
            until = _when(w.resets_at) or at + WINDOW_LENGTH[name]
            rows[name] = {"pct": w.pct, "stop": stop, "until": _iso(until)}
        if rows:
            left[active.use.key] = rows
    memory["left"] = left


def live_left(memory: dict, at: datetime) -> dict[str, dict]:
    """{account key: {window: {"pct", "stop", "until"}}} of the windows that did not start again by `at`."""
    left = memory.get("left")
    out: dict[str, dict] = {}
    for key, rows in left.items() if isinstance(left, dict) else ():
        keep = {}
        for name, r in rows.items() if isinstance(rows, dict) else ():
            until = _when(r.get("until")) if isinstance(r, dict) else None
            if name in WINDOW_LENGTH and until and at < until and isinstance(r.get("pct"), (int, float)):
                keep[name] = r
        if keep:
            out[key] = keep
    return out


def _still_left(rows: dict, use: SubscriptionUse, stops: dict[str, float]) -> str | None:
    """The window this account was left for, while it did not start again, its use did not drop and its stop is
    the same; None when the account may be taken back."""
    for name, r in rows.items():
        w = use.windows.get(name)
        if w is None or w.pct is None or w.pct < r["pct"] or stops.get(name) != r.get("stop"):
            continue
        reset = _when(w.resets_at)
        if reset and reset > _when(r["until"]) + RESET_SLACK:
            continue
        return name
    return None


# ---------------------------------------------------------------- the choice


@dataclass
class Candidate:
    account: dict
    use: SubscriptionUse
    under: bool  # under every limit now
    good: bool  # under every limit and would not reach one within the look-ahead
    why: str = ""  # plain words when not good
    near: dict[str, float] = field(default_factory=dict)  # window -> its stop, near or reached now
    left: bool = False  # has room, but it was left near a stop: only when no other account has room


@dataclass
class Choice:
    target: Candidate | None  # the account to be on (None: nothing usable)
    active: Candidate | None
    candidates: list[Candidate] = field(default_factory=list)
    all_at_limit: bool = False
    why: str = ""


def _limits(a: dict) -> list[tuple[str, float, float]]:
    """(window, switch at, full at) per window: the account's rule (both the same), else DEFAULT_EARLY and 100 %
    (a subscription can never go past 100 %)."""
    out = [
        (WINDOW_OF[x["period"]], float(x["value"]), float(x["value"]))
        for x in a["rule"]["limits"]
        if x.get("unit") == "%" and x.get("period") in WINDOW_OF
    ]
    seen = {w for w, _, _ in out}
    out += [(w, DEFAULT_EARLY[w], 100.0) for w in ("5h", "week") if w not in seen]
    return out


def _model_stop(a: dict, use: SubscriptionUse, model: str | None) -> str | None:
    """ORCH-2382: plain words when the start's model is at its stop on this account (rule `model_stops`, a percent
    of the switcher's week window of that model). A model window the switcher does not report never blocks."""
    stop = (a["rule"].get("model_stops") or {}).get(model) if model else None
    w = use.models.get(model) if stop is not None else None
    if w is None or w.pct is None or w.pct < float(stop):
        return None
    return f"{model.capitalize()} {w.pct:g}%, stops at {float(stop):g}%"


def judge(
    a: dict,
    use: SubscriptionUse,
    pace: dict[str, float],
    ahead: float,
    model: str | None = None,
    left: dict[str, dict] | None = None,
) -> Candidate:
    """model: the start's model family (a before-start answer); the Usage loop passes none, so a model's stop only
    keeps that model's starts off the account and never draws a switch of the whole computer.
    left: the accounts left near a stop (live_left); the account in use is judged by its own use alone."""
    under, good, why = True, True, ""
    near: dict[str, float] = {}
    if use.disabled:
        return Candidate(a, use, False, False, "turned off in the account switcher")
    if not any(w.pct is not None for w in use.windows.values()):
        return Candidate(a, use, False, False, "use unknown")
    for window, limit, full in _limits(a):
        w = use.windows.get(window)
        word = store.PERIOD_WORDS[window]
        if w is None:
            continue  # the switcher reports no such window for this account (read fine): nothing to reach
        if w.pct is None:
            if window in {
                WINDOW_OF[x["period"]] for x in a["rule"]["limits"] if x.get("period") in WINDOW_OF
            }:
                under = good = False  # a limit Usage cannot check counts as reached
                why = why or f"{word} use unknown"
            continue
        if w.pct >= full:
            under = good = False
            near[window] = limit
            why = why or (
                f"{word} {w.pct:g}%, stops at {full:g}%" if full < 100 else f"{word} {w.pct:g}% of 100%"
            )
        elif w.pct >= limit:
            good = False  # past the early switch, not full: left when another has room, else kept
            near[window] = limit
            why = why or f"{word} {w.pct:g}%, stops at {limit:g}%"
        elif w.pct + pace.get(window, 0.0) * ahead >= limit:
            good = False
            near[window] = limit
            why = (
                why or f"{word} {w.pct:g}%, stops at {limit:g}%, reached in under {ahead:g} min at this pace"
            )
    stopped = _model_stop(a, use, model)
    if stopped:
        under = good = False
        why = why or stopped
    was_left = False
    if good and not use.active and left and use.key in left:
        stops = {w: limit for w, limit, _ in _limits(a)}
        window = _still_left(left[use.key], use, stops)
        if window:
            good, was_left = False, True
            pct = use.windows[window].pct
            why = (
                f"{store.PERIOD_WORDS[window]} {pct:g}% of {stops[window]:g}%, "
                "left near its stop until it starts again"
            )
    return Candidate(a, use, under, good, why, near, was_left)


def choose(
    accounts: list[dict],
    found: list[SubscriptionUse],
    pace: dict[str, float],
    ahead: float,
    skip: frozenset[str] = frozenset(),
    left: dict[str, dict] | None = None,
) -> Choice:
    """The first account in order that is good; else stay on the active one while it is under its limits; else the
    first one under its limits. all_at_limit when no account is good. An account left out only because a switch to it
    failed (`skip`) still has room: the choice says that the switch failed, never that every account is full. With
    no account to judge (none known yet, or none turned on) nothing is full either (ORCH-5289)."""
    by_key = {f.key: f for f in found}
    cands: list[Candidate] = []
    for a in accounts:  # store.load keeps them in order
        if a["type"] != "subscription" or not a["on"]:
            continue
        f = by_key.get(a.get("source", {}).get("key"))
        if f is None:
            continue
        cands.append(judge(a, f, pace, ahead, left=left))
    if not cands:
        return Choice(None, None, why="no account to use yet")
    active = next((c for c in cands if c.use.active), None)
    good = [c for c in cands if c.good and c.account["id"] not in skip]  # skip: a switch to it just failed
    if good:
        return Choice(
            good[0],
            active,
            cands,
            False,
            "the first account in order that has room",
        )
    failed = [c.account["label"] for c in cands if c.account["id"] in skip and c.under and not c.use.active]
    full, near = not failed, "every account is full or near its stop"
    if failed:
        near = f"could not switch to {_names(failed)}"
    if active and active.under:
        return Choice(active, active, cands, full, f"{near}; staying")
    under = [c for c in cands if c.under and c.account["id"] not in skip]
    if under:
        return Choice(under[0], active, cands, full, f"{near}; this one has room")
    return Choice(None, active, cands, full, near if failed else "every account is full or at its stop")


def note_served(root: Path, account_id: str, word: str, at: datetime) -> None:
    """A helper start for `word` work runs on this subscription: the loop keeps it for SERVED_MINUTES."""
    with store._lock(root):
        memory = _read(memory_path(root))
        memory["served"] = {"to": account_id, "for": word, "at": _iso(at)}
        _write(memory_path(root), memory)


def _keep_served(memory: dict, ch: Choice, at: datetime) -> Choice:
    """The choice with the account a recent helper start ran on kept, while it is active and good; else `ch`.
    A served note that no longer applies (too old, another account in use) is forgotten."""
    s = memory.get("served")
    if not isinstance(s, dict):
        memory.pop("served", None)
        return ch
    try:
        recent = at - store.to_time(str(s.get("at"))) < timedelta(minutes=SERVED_MINUTES)
    except (TypeError, ValueError):
        recent = False
    a = ch.active
    if not recent or a is None or a.account["id"] != s.get("to"):
        memory.pop("served", None)
        return ch
    if not a.good or ch.target is None or ch.target.use.key == a.use.key:
        return ch  # near a limit: the order decides again; or the order already stays
    why = f"{a.account['label']} runs {s.get('for') or 'helper'} work started at {s.get('at')}; kept while it has room"
    return Choice(a, a, ch.candidates, False, why)


# ---------------------------------------------------------------- one look


def _nowhere_to_go(ch: Choice) -> bool:
    """Every account is at or near a limit and Usage has no other account to go to. A choice that leaves the active
    account for one that has room is not stuck: the warning would say "no account to switch to" while it switches."""
    leaving = ch.target is not None and (ch.active is None or ch.target.use.key != ch.active.use.key)
    return ch.all_at_limit and not leaving


def _switch(slot: int, timeout: float = SWITCH_TIMEOUT, left=None) -> bool:
    """`timeout`: seconds for each switcher call. `left`: seconds left of a caller's time (a before-start answer),
    read before each call; a call that would not fit is not made and the switch fails."""
    cmd = cswap.command()
    if not cmd:
        return False

    def fits() -> float | None:
        if left is None:
            return timeout
        rest = left()
        return min(timeout, rest) if rest >= 1.0 else None

    try:
        t = fits()
        if t is None:
            return False
        subprocess.run(
            [cmd, "enable", str(slot)], capture_output=True, timeout=t, check=False
        )  # a held-out account is put back first, like the guard did
        t = fits()
        if t is None:
            return False
        p = subprocess.run([cmd, "switch", str(slot)], capture_output=True, timeout=t, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0


def _stuck(key: str, read=cswap.read) -> bool:
    """After a switch: is the account really the one in use now? (exit 0 is not proof: another program can switch
    back at once, or the switcher can answer yes and change nothing)."""
    try:
        return any(f.active and f.key == key for f in read() or [])
    except cswap.ReaderError:
        return False


def _recent_failures(memory: dict, at: datetime) -> dict[str, str]:
    """Accounts a switch failed to within RETRY_MINUTES: {account id: when}. (An older memory kept one {to, at}.)"""
    raw = memory.get("failed") or {}
    if "to" in raw and "at" in raw:
        raw = {raw["to"]: raw["at"]}
    out = {}
    for k, v in raw.items():
        try:
            if isinstance(v, str) and at - store.to_time(v) < timedelta(minutes=RETRY_MINUTES):
                out[k] = v
        except (ValueError, TypeError):
            pass
    return out


ALL_AT_LIMIT_ALERT = "Every account is full or near its stop."


def _names(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def _failed_alert(label: str) -> str:
    return f"Could not switch to {label}; Usage tries the next account in order."


def check_words(labels: list[str]) -> str:
    """What the person can do after a failed switch: the same words in needs, the history, list and status."""
    return (
        f"Check that the account switcher works and that {_names(labels)} {'is' if len(labels) == 1 else 'are'} "
        "still signed in."
    )


def failed_help(warnings: list[str]) -> str | None:
    """The one line that goes under the "Could not switch to X" warnings; None when there is none."""
    before, after = _failed_alert("\n").split("\n")
    labels = [w[len(before) : -len(after)] for w in warnings if w.startswith(before) and w.endswith(after)]
    return check_words(labels) if labels else None


def switch_worked(memory: dict, a: dict) -> None:
    """Account `a` is in use: an earlier failed switch to it is over, and so is its warning."""
    if isinstance(memory.get("failed"), dict):
        memory["failed"].pop(a["id"], None)
    if isinstance(memory.get("alerts"), list):
        memory["alerts"] = [w for w in memory["alerts"] if w != _failed_alert(a["label"])]


def _cannot_read(root: Path, why: str, at: datetime) -> None:
    """The numbers cannot be read: nobody knows whether every account is at its limit, so that warning goes until a
    look reads them again. `unread` keeps what this look found (status shows it) and that the warning was there, so
    a short gap does not write it in the history a second time."""
    with store._lock(root):
        memory = _read(memory_path(root))
        if not memory:
            return  # nothing was ever read here: nothing to take back
        full = bool(memory.get("all_at_limit")) or bool((memory.get("unread") or {}).get("was_full"))
        memory["unread"] = {"at": _iso(at), "did": "nothing", "why": why, "was_full": full}
        memory["all_at_limit"] = False
        memory["alerts"] = [w for w in memory.get("alerts") or [] if w != ALL_AT_LIMIT_ALERT]
        live = memory.get("warnings") if isinstance(memory.get("warnings"), dict) else {}
        still = {
            k: w
            for k, w in live.items()
            if k != "all-at-limit" and isinstance(w, dict) and not w.get("cleared")
        }
        memory["warnings"] = _episodes(live, still, at)
        _write(memory_path(root), memory)


def last_look(memory: dict) -> dict:
    """The loop's last look for status: the newest one, also when it could not read the numbers."""
    last = memory.get("last") if isinstance(memory.get("last"), dict) else {}
    unread = memory.get("unread")
    if not isinstance(unread, dict):
        return last
    return {**last, **{k: unread.get(k) for k in ("at", "did", "why")}, "all_at_limit": False}


def alerts(accounts: list[dict], ch: Choice, failed: dict[str, str]) -> list[str]:
    """What the person should see now (list, status, the page), in plain words; empty when all is well."""
    out = []
    if _nowhere_to_go(ch):
        out.append(ALL_AT_LIMIT_ALERT)
    names = {a["id"]: a["label"] for a in accounts}
    for k in failed:
        out.append(_failed_alert(names.get(k, k)))
    return out


def _row(what: str, a: dict | None, before, after, why: str, at: datetime) -> dict:
    return {
        "at": _iso(at),
        "who": store.USAGE,
        "what": what,
        "account": a["id"] if a else None,
        "label": a["label"] if a else "Usage",
        "before": before,
        "after": after,
        "why": why,
    }


def _use_words(c: Candidate) -> str:
    bits = [f"{store.PERIOD_WORDS[n]} {w.pct:g}%" for n, w in c.use.windows.items() if w.pct is not None]
    return f"{c.account['label']}: " + ", ".join(bits) if bits else c.account["label"]


def following(root: Path, shared: Path) -> str | None:
    """The name of the workspace whose Usage loop switches the accounts now, when it is not this one."""
    o = computer.owner(shared)
    if o.get("workspace") in (None, computer.key(root)):
        return None
    if o.get("running") or computer.just_taken(o, shared):  # a person just moved it there: never in between
        return o.get("name") or "another workspace"
    return None


LOCK_WAIT = (
    90  # the loop waits this long for the computer's switch lock (a switch holds it up to 3 x SWITCH_TIMEOUT)
)


def _switch_once(
    root: Path,
    shared: Path | None,
    switch,
    t: Candidate,
    before: str | None,
    wait: float = LOCK_WAIT,
    read=cswap.read,
) -> str:
    """One switch under the computer's switch lock, with the switcher checked again inside it (a take-over waits
    for it). Returns "switched", "failed" or "follow" (another workspace switches now: nothing was done).
    `wait` and `read`: a before-start switch waits and reads for less (routing: it answers inside the core's time)."""
    if shared is None:
        return "switched" if switch(t.use.slot) and _stuck(t.use.key, read) else "failed"
    with computer.held(shared / "switch.lock", wait=wait, busy="Another switch is running."):
        if following(root, shared):
            return "follow"
        if not (switch(t.use.slot) and _stuck(t.use.key, read)):
            return "failed"
        computer.note_switch(shared, root, before, t.account["label"])
    return "switched"


def look(root: Path, at: datetime | None = None, switch=_switch) -> dict:
    """One pass: read, choose, switch (or say what it would do), write the history, then end the waits that are over
    (routing.settle). Returns what happened."""
    at = at or datetime.now(UTC)
    done = _look(root, at, switch)
    _settle(root, at)
    return done


def _settle(root: Path, at: datetime) -> None:
    from . import routing  # routing reads this module

    with contextlib.suppress(store.Refused, OSError):  # a busy file: the next look does it
        routing.settle(root, at)


def _look(root: Path, at: datetime, switch) -> dict:
    shared = computer.shared_dir(root)
    if shared is not None:
        computer.note_workspace(root, shared)
        other = following(root, shared)
        if other:
            return {
                "at": _iso(at),
                "switcher": True,
                "switching": switching_on(root),
                "did": "follow",
                "owner": other,
            }
    cfg = config(root)
    ahead = float(cfg["ahead_minutes"])
    # what Usage switched to last, before the switcher is read: a before-start switch (routing._switch_for) that
    # writes it while this look runs is seen at the write and wins (ORCH-3842)
    read_mine = _read(memory_path(root)).get("mine")
    try:
        found = cswap.read()
        error = None
    except cswap.ReaderError as e:
        found, error = None, str(e)
    if found is None:
        _cannot_read(root, error or "no account switcher", at)
        return {
            "at": _iso(at),
            "switcher": cswap.command() is not None,  # installed but not answering is not "missing"
            "did": "nothing",
            "note": error or "no account switcher",
        }

    from . import evenpace  # it reads this module's files

    tz = when.zone(root)
    with store.change(root) as (accounts, rows):
        store.expire(accounts, rows, at, say=lambda ends: when.words(ends, tz))
        store.sync_found(accounts, rows, found, provider="anthropic", reader="cswap")
        # ORCH-4653: the order below, and every start's, is by pace
        moved = evenpace.is_on(root) and evenpace.reorder(accounts, found, rows, at)
        moved = rows[-1] if moved else None
    if moved:
        _tell_manager(root, moved)
    accounts = store.load(root)["accounts"]

    memory = _read(memory_path(root))
    active_use = next((f for f in found if f.active), None)
    pace = update_pace(memory, active_use, at)
    from . import forecast

    forecast.track(memory, found, at)  # today's pace: what every subscription used, per hour
    from . import route  # route reads this module's files

    per = route.per_start(root, at)  # ORCH-4396: each start gets its own account; the computer's login stays
    on = switching_on(root) and not per
    unread = memory.pop("unread", None) or {}  # the numbers are read again
    failed = _recent_failures(memory, at)  # account id -> when a switch to it failed, within RETRY_MINUTES
    in_use = next(
        (a["id"] for a in accounts if active_use and a.get("source", {}).get("key") == active_use.key), None
    )
    if failed.pop(in_use, None):  # it is in use by now: that switch is no longer a failed one
        memory["failed"] = dict(failed)
    left = live_left(memory, at) if on else {}
    ch = choose(accounts, found, pace, ahead, frozenset(failed), left)
    if on:
        note_left(memory, ch.active, at)
    else:
        memory.pop("left", None)  # Usage switches nothing: nothing to take back
    served0 = memory.get("served")  # what this look saw: a different note on disk at the end is a start's
    if on:
        ch = _keep_served(memory, ch, at)
    else:
        memory.pop("served", None)
    hist: list[dict] = []
    did = "stay"

    # all at a limit: one warning when it starts, none while it lasts
    # a look that switches to an account with room warns about nothing, and neither does a failed switch to one
    stuck = _nowhere_to_go(choose(accounts, found, pace, ahead, left=left) if failed else ch)
    if stuck and not memory.get("all_at_limit") and not unread.get("was_full"):
        state = "; ".join(_use_words(c) for c in ch.candidates) or "no account to read"
        hist.append(
            _row(
                "warning: every account is full or near its stop",
                None,  # about every account, not the one in use
                None,
                state,
                "",
                at,
            )
        )
    memory["all_at_limit"] = stuck

    t = ch.target
    why = ch.why
    wants = bool(t and (ch.active is None or t.use.key != ch.active.use.key))
    label_of = {a["id"]: a["label"] for a in accounts}

    # another program changed the account in use (ORCH-612): say so once per change
    outside_row = None
    mine = memory.get("mine")
    if not on:
        for k in ("mine", "outside", "hold"):
            memory.pop(k, None)  # switching off: Usage only shows; it fights nothing
    elif isinstance(mine, dict) and ch.active and ch.active.account["id"] != mine.get("to"):
        now_id, now_label = ch.active.account["id"], ch.active.account["label"]
        mine_label = label_of.get(mine.get("to"), "another account")
        prev = memory.get("outside") or {}
        same = (
            prev.get("to") == now_id
            and isinstance(prev.get("at"), str)
            and at - store.to_time(prev["at"]) < timedelta(minutes=FIGHT_MINUTES)
        )
        count = int(prev.get("count", 0)) + 1 if same else 1
        memory["outside"] = {"to": now_id, "at": _iso(at), "count": count}
        memory.pop("mine", None)
        outside_row = _row(
            f"another program switched to {now_label}",
            ch.active.account,
            mine_label,
            now_label,
            f"Usage had chosen {mine_label}",
            at,
        )
    memory.pop("switched", None)  # ORCH-591's memory, replaced by mine / outside

    hold = _live_hold(memory, root) if on else None
    answered = on and isinstance(memory.get("hold"), dict) and hold is None  # the person answered: start anew
    if answered or (hold and not (wants and ch.active and ch.active.account["id"] == hold.get("account"))):
        hold = None  # answered, or nothing to fight about any more (a reset, a new rule, the person switched)
        memory.pop("outside", None)
    if not hold:
        memory.pop("hold", None)

    while t and (ch.active is None or t.use.key != ch.active.use.key):
        before = ch.active.account["label"] if ch.active else None
        if ch.active and not ch.active.good and ch.active.why:
            why = f"{ch.active.account['label']}: {ch.active.why}"  # the account left, not the new one
        else:
            why = ch.why
        plan = {"to": t.account["id"], "from": ch.active.account["id"] if ch.active else None}
        outside = memory.get("outside") or {}
        fights = (
            ch.active is not None
            and outside.get("to") == ch.active.account["id"]
            and int(outside.get("count", 0)) > FIGHT_TRIES
        )
        if per:
            did = "per start"  # starts go to the account with room one by one: nothing to switch, nothing to say
            break
        if not on:
            did = "would switch"
            if memory.get("would") != plan:  # once per choice, not every 30 seconds
                hist.append(
                    _row(
                        f"would switch to {t.account['label']}",
                        t.account,
                        before,
                        t.account["label"],
                        why,
                        at,
                    )
                )
            memory["would"] = plan
            break
        elif hold:
            did = "held"  # asked the person once (orch usage needs); quiet until they answer
            break
        elif fights:
            did = "held"
            memory["hold"] = {
                "account": ch.active.account["id"],
                "label": before,
                "target": t.account["id"],
                "target_label": t.account["label"],
                "since": _iso(at),
                "why": why,
                "answers": answers(root),
            }
            outside_row = None  # this row says it
            hist.append(
                _row(
                    f"stopped switching: another program keeps switching back to {before}",
                    ch.active.account,
                    t.account["label"],
                    before,
                    f"Usage would leave it ({ch.active.why or ch.why}) and was switched back {outside.get('count')} "
                    "times. Which rule should win? Usage asks once and waits for the answer",
                    at,
                )
            )
            break
        else:
            memory.pop("would", None)
            done = _switch_once(root, shared, switch, t, before)
            if done == "follow":
                did = "follow"
                break
            if done == "switched":
                did = "switched"
                memory.pop("failed", None)
                failed = {}
                memory["mine"] = {"to": t.account["id"], "at": _iso(at)}
                hist.append(
                    _row(
                        f"switched to {t.account['label']}",
                        t.account,
                        before,
                        t.account["label"],
                        why,
                        at,
                    )
                )
                break
            else:
                did = "switch failed"
                failed[t.account["id"]] = _iso(at)
                memory["failed"] = dict(failed)
                hist.append(
                    _row(
                        f"could not switch to {t.account['label']}",
                        t.account,
                        before,
                        t.account["label"],
                        f"{why}. {check_words([t.account['label']])}",
                        at,
                    )
                )
                # try the next good account now, not the same one again in RETRY_MINUTES
                ch = choose(accounts, found, pace, ahead, frozenset(failed), left)
                t = ch.target
    else:
        memory.pop("would", None)
        if did == "stay" and failed and ch.active and not ch.active.good:
            did = "waiting to try again"  # the accounts to go to just failed; tried again after RETRY_MINUTES
        if on and ch.active:
            memory["mine"] = {"to": ch.active.account["id"], "at": _iso(at)}  # staying is a choice too
            memory.pop("outside", None)  # an outside change Usage is happy with ends that fight
    if outside_row:
        hist.insert(0, outside_row)

    # the warnings `orch usage needs` tells the person about, once each (ORCH-644)
    # at a limit = by the limits alone: an account left out only because a switch to it failed still has room
    limits = choose(accounts, found, pace, ahead, left=left) if failed else ch
    warn_now: dict = {}
    if _nowhere_to_go(limits):
        warn_now["all-at-limit"] = {}
    if failed:
        first = min(failed, key=lambda k: failed[k])  # the account that failed first names the warning
        label = next((a["label"] for a in accounts if a["id"] == first), first)
        warn_now["switch-failed"] = {"to": first, "label": label}
    # ORCH-3065: a kind of work that runs out within a few hours at today's pace (not while every account is
    # already at its limit: that warning says it). Named until it lasts clearly longer again (no flicker).
    fc = _forecast(root, memory, accounts, found, at)
    old = (memory.get("warnings") or {}).get("runs-out") if isinstance(memory.get("warnings"), dict) else None
    before = old.get("kinds") if isinstance(old, dict) and not old.get("cleared") else None
    named = (
        forecast.running_out(fc, before if isinstance(before, list) else [], forecast.warn_hours(root))
        if fc
        else []
    )
    if named and "all-at-limit" not in warn_now:
        warn_now["runs-out"] = {"kinds": named}
    _note_lapses(root, memory, evenpace.lines(accounts, found, memory, at), warn_now, at)
    memory["warnings"] = _episodes(memory.get("warnings"), warn_now, at)

    memory["alerts"] = alerts(accounts, limits, failed)
    memory["found"] = {"at": _iso(at), "accounts": [_found_row(f) for f in found]}  # a start's last look
    if did == "switched":
        mark_active(
            memory, t.use.key
        )  # read before the switch: a start must not switch once more (ORCH-4830)
    memory["last"] = {
        "at": _iso(at),
        "did": did,
        "switching": on,
        "active": ch.active.account["id"] if ch.active else None,
        "target": t.account["id"] if t else None,
        "all_at_limit": ch.all_at_limit,
        "why": why,
    }
    stop_row = next((h for h in hist if h["what"].startswith("stopped switching")), None)
    beside = _beside(root, accounts, at)
    with store._lock(root):
        disk = _read(memory_path(root))  # a start may have written to the memory during this look
        now = disk.get("served")
        if isinstance(now, dict) and now != served0:
            memory["served"] = now
        _keep_a_start_switch(memory, disk, read_mine, hist, (outside_row, stop_row), accounts)
        _write(memory_path(root), memory)
        store._append_history(root, hist)
        _write(budget_path(root), {**budget(ch.candidates, at), **beside})
    return {
        "at": _iso(at),
        "switcher": True,
        "switching": on,
        "did": did,
        "active": ch.active.account["label"] if ch.active else None,
        "target": t.account["label"] if t else None,
        "failed": [
            label_of[k] for k in failed if k in label_of
        ],  # a switch to these failed in the last minutes
        "all_at_limit": ch.all_at_limit,
        "pace": pace,
    }


def _keep_a_start_switch(
    memory: dict, disk: dict, read_mine, hist: list[dict], stale_rows: tuple, accounts: list[dict]
) -> None:
    """ORCH-3842: a before-start switch (routing._switch_for) wrote `mine` while this look ran, between the look's
    reads and its write. That switch is newer than what the look read: keep it, and drop what the look made of the
    account in use (an outside switch, a fight, a hold), which it judged from the old account. Called under the
    lock with the memory as it is on disk now."""
    if disk.get("mine") == read_mine:
        return  # nobody else wrote: the look's memory is the newest
    for k in ("mine", "would", "outside", "hold"):
        if k in disk:
            memory[k] = disk[k]
        else:
            memory.pop(k, None)
    to = (disk.get("mine") or {}).get("to")
    for a in accounts:
        if a["id"] == to:
            switch_worked(memory, a)  # the start's switch to it worked
    seen = disk.get("found") if isinstance(disk.get("found"), dict) else {}
    now = next(
        (r.get("key") for r in seen.get("accounts") or [] if isinstance(r, dict) and r.get("active")), None
    )
    if now:
        mark_active(memory, now)  # the look's new numbers, with the account the start switched to in use
    hist[:] = [h for h in hist if not any(h is r for r in stale_rows if r is not None)]


def _forecast(root: Path, memory: dict, accounts: list[dict], found: list, at: datetime) -> dict | None:
    """The loop's forecast, played forward again every FORECAST_SECONDS (kept in its memory for the warning)."""
    from . import forecast

    fc = memory.get("forecast") if isinstance(memory.get("forecast"), dict) else None
    try:
        fresh = fc is not None and (at - store.to_time(fc["at"])).total_seconds() < FORECAST_SECONDS
    except (KeyError, TypeError, ValueError):
        fresh = False
    if fresh:
        return fc
    try:
        fc = forecast.compute(root, accounts, forecast.use_from_found(accounts, found), memory, at)
    except (store.Refused, OSError, ValueError, KeyError, TypeError):
        return None  # a forecast that cannot be made never stops a look
    memory["forecast"] = fc
    return fc


def _note_lapses(root: Path, memory: dict, rows: list[dict], warn_now: dict, at: datetime) -> None:
    """ORCH-5930: the subscriptions whose week will partly lapse, for the warning. Another subscription that joins
    is a new warning, so Got it on the first never hides it. The merge queue is read at most every
    FORECAST_SECONDS, and only while there is something to tell."""
    from . import evenpace

    live = memory.get("warnings") if isinstance(memory.get("warnings"), dict) else {}
    old = live.get("lapses") if isinstance(live.get("lapses"), dict) else {}
    was = old.get("lines") if isinstance(old.get("lines"), list) else []
    before = [] if old.get("cleared") else [r.get("id") for r in was if isinstance(r, dict)]
    named = evenpace.lapsing(rows, before)
    if not named:
        return
    read = old.get("queue_at")
    if store.is_time(read) and at - store.to_time(read) < timedelta(seconds=FORECAST_SECONDS):
        queue = old.get("queue")
    else:
        queue, read = evenpace.queue_waiting(root), _iso(at)
    if before and any(r["id"] not in before for r in named):
        memory["warnings"] = {k: v for k, v in live.items() if k != "lapses"}
    warn_now["lapses"] = {"lines": named, "queue": queue, "queue_at": read}


def _lapse_text(w: dict) -> str:
    from . import forecast

    out = [
        f"{r['account']} starts its week again in {forecast.span_words(r['hours_left'])}, and about "
        f"{r['will_lapse']:.0f}% of it will lapse at today's pace."
        for r in w.get("lines") or []
    ]
    n = w.get("queue")
    if isinstance(n, int) and n:
        out.append(
            f"{n} pull request{'s wait' if n != 1 else ' waits'} to merge, so more builds may only make that line longer."
        )
    return " ".join(out) + " To use it, start more work. The numbers: orch usage pace."


def needs_rows(root: Path, at: datetime | None = None) -> list[dict]:
    """`orch usage needs --json` (needs.schema.json): the outside-switch question (ORCH-612), then one row per Usage
    warning (ORCH-644)."""
    return hold_rows(root) + warning_rows(root, at)


def hold_rows(root: Path) -> list[dict]:
    """`orch usage needs --json` (needs.schema.json): one question while Usage holds still because another program
    keeps switching back. The two buttons are the two answers; either one settles it (set_switching)."""
    hold = held(root)
    if not hold:
        return []
    acc, target = hold.get("label") or "an account", hold.get("target_label") or "another account"
    text = (
        f"Another program keeps switching back to {acc}, which Usage counts as at its stop "
        f"({hold.get('why') or 'its stop'}). Usage stopped switching to {target} and waits for you. "
        "Which rule should win?"
    )
    return [
        {
            "id": f"usage:outside-switch:{hold['since']}",
            "source": "usage",
            "kind": "usage:outside-switch",
            "ticket": None,
            "title": "Usage: which rule should win?",
            "text": text[:500],
            "tone": "needs-you",
            "since": hold["since"],
            "cli": "orch usage switching on   (Usage's rules win)   or   orch usage switching off",
            "actions": [
                {
                    "label": "Usage's rules win",
                    "verb": "switching",
                    "target": "on",
                    "review": {"done": "Usage switches by itself again. Stop the other program first."},
                },
                {
                    "label": "The other program wins",
                    "verb": "switching",
                    "target": "off",
                    "review": {"done": "Usage only shows and warns; it does not switch."},
                },
            ],
        }
    ]


def _all_at_limit_text(root: Path, memory: dict, at: datetime) -> str:
    """ORCH-4918: when work goes on and a fix that is possible now, from what the last look read."""
    from . import near

    seen = memory.get("found") if isinstance(memory.get("found"), dict) else {}
    by_key = {f.key: f for r in seen.get("accounts") or [] if (f := _from_row(r)) is not None}
    rows = []
    for a in store.load(root)["accounts"]:
        if a["type"] != "subscription":
            continue  # Usage switches between subscriptions only
        f = by_key.get((a.get("source") or {}).get("key"))
        use = {n: {"pct": w.pct, "resets_at": w.resets_at} for n, w in f.windows.items()} if f else {}
        rows.append({**a, "use": use, "missing": f is None, "held_out": bool(f and f.disabled)})
    return near.needs_text(rows, root, at)


def warning_rows(root: Path, at: datetime | None = None) -> list[dict]:
    """One row per live warning. Its id carries the time the warning started, so a surface that remembers what it
    showed tells the person once; a warning that cleared and came back is a new row. Got it hides it until then."""
    at = at or datetime.now(UTC)
    memory = _read(memory_path(root))
    last = memory.get("last") if isinstance(memory.get("last"), dict) else {}
    try:
        fresh = at - store.to_time(last["at"]) < timedelta(minutes=FRESH_MINUTES)
    except (KeyError, TypeError, ValueError):
        fresh = False
    live = memory.get("warnings")
    if not fresh or not isinstance(live, dict):
        return []
    hidden = seen(root)
    rows = []
    for k in WARNINGS:
        w = live.get(k)
        if not isinstance(w, dict) or w.get("cleared") or not isinstance(w.get("since"), str):
            continue
        if hidden.get(k) == w["since"]:
            continue
        if k == "all-at-limit":
            title, tone = "Usage: every account is full or near its stop", "bad"
            text = _all_at_limit_text(root, memory, at)
        elif k == "runs-out":
            from . import forecast

            fc = memory.get("forecast")
            kinds = [x for x in w.get("kinds") or [] if x in store.KINDS]
            rows_fc = {r["kind"]: r for r in fc.get("kinds") or []} if isinstance(fc, dict) else {}
            kinds = [x for x in kinds if (rows_fc.get(x) or {}).get("until")]
            if not kinds:
                continue
            title, text = forecast.warning_text(fc, kinds, when.zone(root))
            tone = "warn"
        elif k == "lapses":
            title, tone = "Usage: part of a subscription's week will lapse", "warn"
            text = _lapse_text(w)
        else:
            label = w.get("label") or "the next account"
            title, tone = f"Usage: could not switch to {label}", "warn"
            text = (
                f"Usage could not switch to {label} and tries the next account in order; {label} is tried again "
                f"after {RETRY_MINUTES} minutes. {check_words([label])}"
            )
        rows.append(
            {
                "id": f"usage:{k}:{w['since']}",
                "source": "usage",
                "kind": f"usage:{k}",
                "ticket": None,
                "title": title[:200],
                "text": text[:500],
                "tone": tone,
                "since": w["since"],
                "cli": f"orch usage list; hide it with: orch usage seen {k}",
                # ORCH-3065: the phone hears about it too, once per warning (orch's phone_needs.py)
                # ORCH-4150: under Settings > Notifications > Budget nearly used
                **({"phone": True, "notify": "budget"} if k in ("all-at-limit", "runs-out") else {}),
                "actions": [
                    {
                        "label": "Got it",
                        "verb": "seen",
                        "target": f"{k}:{w['since']}",
                        "review": {"done": "Hidden until it comes back."},
                    }
                ],
            }
        )
    return rows


# ---------------------------------------------------------------- the loop


def addon_on(root: Path) -> bool | None:
    """Is Usage turned on in this workspace? None = could not find out (keep running)."""
    try:
        from orch import addons

        if addons.list_problem(root):  # a damaged add-on list reads as "off": not known, keep running
            return None
        return "usage" in addons.active(root)
    except Exception:  # noqa: BLE001
        return None


def run_forever(root: Path, once: bool = False, clock=None, sleep=None, log=print, active=addon_on) -> None:
    """Look every `every_seconds` until Usage is turned off here (or once). clock/sleep: tests pass fakes.
    One loop per computer looks and switches (computer.Switcher); the others follow it."""
    import time

    clock = clock or (lambda: datetime.now(UTC))
    sleep = sleep or time.sleep
    shared = computer.shared_dir(root)
    lease = computer.Switcher(root, shared) if shared is not None else None
    was: bool | None = None
    try:
        while True:
            if active(root) is False:
                log("Usage is turned off in this workspace; stopping.")
                return
            try:
                from . import sentence

                for d in sentence.act_on_answers(
                    root
                ):  # every workspace acts on its own cards, follower or not
                    log(f"rule card {d['proposal']}: {d['state']}")
            except Exception as e:  # noqa: BLE001 - a card must never stop the switching loop
                log(f"rule cards skipped: {type(e).__name__}: {e}")
            try:
                if lease is not None:
                    mine = lease.hold()
                    if mine != was:
                        who = following(root, shared)
                        log(
                            "This workspace switches the accounts."
                            if mine
                            else f"{who or 'Another workspace'} switches the accounts; following."
                        )
                    was = mine
                    if (
                        not mine
                    ):  # only the switcher's loop looks and switches; a follower only says it is here
                        computer.note_workspace(root, shared)
                        _settle(root, clock())  # its own waits: the switcher's loop does not see them
                        if once:
                            return
                        sleep(config(root)["every_seconds"])
                        continue
                r = look(root, clock())
                if r["did"] not in (
                    "stay",
                    "nothing",
                    "follow",
                    "held",
                    "per start",
                ):  # held: said once in the history
                    log(f"{r['at']} {r['did']}: {r.get('active')} -> {r.get('target')}")
            except store.Refused as e:
                log(f"skipped: {e}")
            except Exception as e:  # noqa: BLE001 - one bad look must not end the loop
                log(f"skipped: {type(e).__name__}: {e}")
            if once:
                return
            sleep(config(root)["every_seconds"])
    finally:
        if lease is not None:
            lease.release()

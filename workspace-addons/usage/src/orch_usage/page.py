"""What the Usage page shows (GET /api/page): accounts with their use and rule, switching, the all-at-limit
warning, the day's spread of helper starts (spread.py) and the history. Only labels, numbers and times: never a login, token, key or address (R5.2)."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import (
    apikey,
    batch,
    computer,
    gateway,
    onebox,
    routing,
    share,
    signedin,
    spread,
    store,
    switching,
    when,
)
from .store import PERIOD_WORDS

HISTORY_DAYS = 30
HISTORY_MAX = 50
FLAP_HOURS = 3  # this many switches within this many hours is a back and forth
FLAP_MIN = 6
# how the loop's history line for a switch it did not make starts (switching.look: "another program switched to X")
OUTSIDE_SWITCH = "another program switched"
# The page's words for a use window (subscription) or a limit's period (API key, helper tool).
WINDOW_WORDS = {"5h": "Last 5 hours", "week": "This week", "month": "This month", "until": "Until the date"}


def who_words(who: str) -> str:
    if who == store.USAGE:
        return "Usage"
    if who.startswith("human:"):
        return "You"
    return "A helper"


LEASE_LINE = re.compile(r"^(.+) switches the accounts now( \(.+ stopped\))?$")


def history_rows(root: Path, at: datetime | None = None) -> list[dict]:
    """The last 30 days, newest first, at most 50 lines, each one plain sentence. Repeated lines next to each other
    fold into one with `count` (how many) and `since` (the first one's time); `at` is the newest one's."""
    since = (at or datetime.now(UTC)) - timedelta(days=HISTORY_DAYS)
    here = computer.label(root)
    on = switching.switching_on(root)
    out: list[dict] = []
    keys: list[tuple] = []
    tos: list = []  # each kept line's account switched to: a fold with another one is a back and forth
    for r in store.history(root, limit=500):
        when = r.get("at")
        try:
            if store.to_time(str(when)) < since:
                continue
        except ValueError:
            continue
        what = str(r.get("what") or "").strip()
        if not what:
            continue
        label = str(r.get("label") or "Usage")
        lease = LEASE_LINE.match(what) if not on and "switching" not in r else None
        if lease:
            # ORCH-3740: a lease line from before the fix (no 'switching' field) must not say switching happens while
            # Switch by itself is off; newer lines carry the state they were written in and are shown as they are
            what = computer.lease_words(lease.group(1), False) + (lease.group(2) or "")
        text = store.history_words({**r, "what": what})
        ws = r.get("workspace")
        if isinstance(ws, str) and ws and ws != here and what.startswith("switched to"):
            text = f"{computer.words(ws)['switched']}: {r.get('before') or '?'} → {r.get('after') or label}"
        why = r.get("why")
        if isinstance(why, str) and why.strip():
            text += f" ({why.strip()})"
        who = who_words(str(r.get("who") or ""))
        if isinstance(ws, str) and ws and ws != here and who != "Usage":
            who = f"{who} in {ws}"  # a change made in another workspace on this computer says where
        key = _fold_key(r, who, what)
        last = out[-1] if out else None
        if last is not None and keys[-1] == key:
            # ORCH-640: the same line again just before: one line that says how often, from the first one on
            last["count"] += 1
            last["since"] = when
            if key[0] == "switch" and r.get("after") != tos[-1]:
                a, b = sorted(key[2])
                last["text"] = f"Switched back and forth between {a} and {b}"
            continue
        if len(out) >= HISTORY_MAX:
            break
        out.append({"at": when, "who": who, "text": text[:300], "count": 1, "since": when})
        keys.append(key)
        tos.append(r.get("after"))
    return out


def _fold_key(r: dict, who: str, what: str) -> tuple:
    """Lines with the same key next to each other fold into one (ORCH-640). A switch between the same two accounts
    folds whichever way it went; any other line folds when only its reason differs."""
    if what.startswith(("switched to", OUTSIDE_SWITCH)):
        pair = frozenset(str(x) for x in (r.get("before"), r.get("after") or r.get("label")) if x)
        if len(pair) == 2:
            return ("switch", who, pair, str(r.get("workspace") or ""))
    return ("line", who, str(r.get("label") or ""), what, str(r.get("workspace") or ""))


# ORCH-640: the status line's words for the window that has the least left
LEFT_WORDS = {
    "5h": "in this 5-hour window",
    "week": "this week",
    "month": "this month",
    "until": "until its end",
}
LOW_LEFT = 10.0  # this share left or less: the line asks for attention


def _left(bar: dict) -> tuple[float, str, float] | None:
    """What is left in one bar: (amount, unit, share of the whole in %), or None when nothing is known."""
    used = bar.get("used")
    if not isinstance(used, (int, float)):
        return None
    if bar.get("unit") == "%":
        lim = bar.get("limit")  # an own % limit is what counts: the card says "51% of 98%", so 47% is left
        cap = (
            float(lim)
            if bar.get("limit_unit") == "%" and isinstance(lim, (int, float)) and 0 < lim < 100
            else 100.0
        )
        left = max(0.0, cap - used)
        return left, "%", left / cap * 100
    lim = bar.get("limit")
    if bar.get("limit_unit") == "$" and isinstance(lim, (int, float)) and lim > 0:
        left = max(0.0, lim - used)
        return left, "$", left / lim * 100
    return None


def _amount(value: float, unit: str) -> str:
    if unit == "$":
        return f"${value:.2f}"
    return f"{value:.0f}%"


NO_ACCOUNT = "No helper account yet. When your helper is signed in, its use shows here."
NO_SUBSCRIPTION = "No helper subscription yet. Helpers use the accounts below."


PER_HELPER = "One account per helper"  # ORCH-4911: the page's name for `[usage] route = start`


def _tightest(acc: dict) -> tuple[tuple[float, str, float], dict] | None:
    """The bar of an account that has the least left: (what is left, the bar), or None when nothing is read."""
    tight = None
    for b in acc["bars"]:
        left = _left(b)
        if left is None:
            continue
        rank = (left[2], str(b.get("resets_at") or "9"))
        if tight is None or rank < tight[0]:
            tight = (rank, left, b)
    return (tight[1], tight[2]) if tight else None


def _window(b: dict) -> str:
    return LEFT_WORDS.get(b["period"], str(b.get("label") or "").lower())


def starts_line(accounts: list[dict], starts: dict) -> dict:
    """The top line with one account per helper (ORCH-4911): the way, and where the next helper starts. It asks for
    attention only when no account has room, or the last one with room has little left."""
    line = {"tone": "ok", "head": PER_HELPER, "account": None, "resets_at": None}
    nxt = next((a for a in accounts if a["id"] == starts["account"]), None)
    if nxt is None:
        if starts["until"]:
            text = f"{PER_HELPER} · no account has room now"
            return {**line, "tone": "attn", "text": text, "resets_at": starts["until"]}
        return {**line, "text": f"{PER_HELPER} · each helper starts on the first account with room"}
    text = f"{PER_HELPER} · the next helper starts on {nxt['label']}"
    line["account"] = nxt["label"]
    tight = _tightest(nxt)
    if tight:
        (value, unit, share), b = tight
        text += f" · {_amount(value, unit)} left {_window(b)}"
        if starts["rooms"] == 1 and share <= LOW_LEFT:
            line.update(tone="attn", resets_at=b.get("resets_at") or b.get("until"))
    return {**line, "text": text}


def status_line(
    accounts: list[dict], starts: dict | None = None, signed_in: dict | None = None
) -> dict | None:
    """The one plain line at the top of the page (ORCH-640): the account in use, what is left and when it resets.

    `text` is the sentence without the time; `resets_at` is the time the page writes after it (UI.stamp, R7.5).
    `tone`: ok, attn (little left, full, over its limit) or none (no account in use).
    Always a line, so the page opens with it (ORCH-3740): with no subscription it says what is missing."""
    subs = [a for a in accounts if a["type"] == "subscription"]
    if not subs and signed_in:  # ORCH-4729: the helper tool's own sign-in, shown only
        text = f"Helpers run on the account {signed_in['label']} is signed in to"
        return {"tone": "none", "account": None, "text": text, "resets_at": None}
    if not subs:
        text = NO_SUBSCRIPTION if accounts else NO_ACCOUNT
        return {"tone": "none", "account": None, "text": text, "resets_at": None}
    if starts is not None:
        return starts_line(accounts, starts)
    cur = next((a for a in subs if a.get("active")), None)
    if cur is None:
        return {"tone": "none", "account": None, "text": "No account in use right now", "resets_at": None}
    tight = _tightest(cur)
    head = f"{cur['label']} in use"
    if tight is None:
        return {
            "tone": "ok",
            "account": cur["label"],
            "text": head,  # its use shows from the next look; no 'not read yet' words (ORCH-3740)
            "resets_at": None,
        }
    (value, unit, share), b = tight
    low = share <= LOW_LEFT or cur["state"] in ("full", "limit")
    return {
        "tone": "attn" if low else "ok",
        "account": cur["label"],
        "text": f"{head} · {_amount(value, unit)} left {_window(b)}",
        "resets_at": b.get("resets_at") or b.get("until"),
    }


def _bars(row: dict, tz=None) -> list[dict]:
    """One bar per use window or limit: how far it is, against which limit, and when it starts again."""
    limits = {lim["period"]: lim for lim in row["rule"]["limits"]}
    bars = []
    for name, u in row.get("use", {}).items():
        lim = limits.get(name)
        bar = {"period": name, "label": WINDOW_WORDS.get(name, PERIOD_WORDS.get(name, name))}
        if "pct" in u:
            bar.update(unit="%", used=u.get("pct"), resets_at=u.get("resets_at"))
        else:
            bar.update(unit="$", used=u.get("spent"), estimated=bool(u.get("estimated")), note=u.get("note"))
            if lim and lim["period"] == "until":
                bar["until"] = lim.get("until")
                bar["until_local"] = store.last_day(lim.get("until"), tz)  # the day typed, never the UTC day
            elif lim and lim["period"] == "month":  # when the month's credit starts again (its reset day)
                bar["resets_at"] = store.utc_text(store.month_window(lim, datetime.now(UTC))[1])
        if lim:
            bar["limit"] = lim["value"]
            bar["limit_unit"] = lim["unit"]
        elif "pct" in u and switching.DEFAULT_EARLY.get(name, 100.0) < 100.0:
            # ORCH-643: no own limit for this window: Usage still switches early here (the default)
            bar["early"] = switching.DEFAULT_EARLY[name]
        bars.append(bar)
    return bars


def _model_bars(row: dict) -> list[dict]:
    """ORCH-4397: one bar per model week the switcher reports for a subscription, with its stop (rule
    `model_stops`). A model the switcher does not report gets no bar: no stop can be judged for it."""
    stops = row["rule"].get("model_stops") or {}
    out = []
    for m in store.MODEL_FAMILIES:
        u = (row.get("model_use") or {}).get(m)
        if u is None:
            continue
        out.append(
            {
                "model": m,
                "label": m.capitalize() + " this week",
                "unit": "%",
                "used": u.get("pct"),
                "resets_at": u.get("resets_at"),
                "stop": stops.get(m),
            }
        )
    return out


def others_view(rows: list[dict], root: Path) -> dict:
    """The shown-only subscriptions (others.py) as page tiles, and the ones a person can still turn on."""
    from . import others

    tiles = []
    for o in rows:
        bars = []
        for name, u in (o.get("use") or {}).items():
            bars.append(
                {
                    "period": name,
                    "label": WINDOW_WORDS.get(name, PERIOD_WORDS.get(name, name)),
                    "unit": "%",
                    "used": u.get("pct"),
                    "resets_at": u.get("resets_at"),
                }
            )
        tiles.append(
            {
                "id": o["id"],
                "label": o["label"],
                "status": o["status"],
                "note": o.get("note"),
                "fetched_at": o.get("fetched_at"),
                "bars": bars,
            }
        )
    on = others.shown(root)
    can = [{"id": n, "label": r["label"]} for n, r in others.readers().items() if not on[n]]
    return {"tiles": tiles, "can_show": can}


def _full_until(row: dict) -> str | None:
    """When an account that has used all of its 5 hours or its week starts again (None when it is not full): the
    last reset of the full ones, since both must be open."""
    full = [
        u.get("resets_at") or ""
        for u in (row.get("use", {}).get(w) or {} for w in ("5h", "week"))
        if isinstance(u.get("pct"), (int, float)) and u["pct"] >= 100
    ]
    return max(full) if full else None


def _stop_until(acc: dict) -> str | None:
    """When a subscription at a stop of its own takes helpers again: the last reset of the windows at their stop, since
    all must be open. None when none is at its stop, or a reset is not known."""
    at_stop = [
        str(b.get("resets_at") or "")
        for b in acc["bars"]
        if b.get("limit_unit") == "%"
        and isinstance(b.get("used"), (int, float))
        and isinstance(b.get("limit"), (int, float))
        and b["used"] >= b["limit"]
    ]
    return max(at_stop) if at_stop and all(at_stop) else None


def _state(row: dict) -> str:
    """The pill: in use now, full (its 5 hours or week are used up), ready, off, or not found by the switcher.

    build() turns a ready account that is over its own limit into "limit" (Today skips it for that)."""
    if not row["on"]:
        return "off"
    if row.get("missing"):
        return "missing"
    if row.get("active"):
        return "in-use"
    if _full_until(row) is not None:
        return "full"
    return "ready"


def switch_flapping(root: Path, at: datetime | None = None) -> dict | None:
    """One warning when the account was switched many times in a short while (back and forth)."""
    since = (at or datetime.now(UTC)) - timedelta(hours=FLAP_HOURS)
    times = []
    for r in store.history(root, limit=500):
        what = str(r.get("what") or "")
        if not what.startswith(("switched to", OUTSIDE_SWITCH)):  # another program's switch counts too
            continue
        try:
            t = store.to_time(str(r.get("at")))
        except ValueError:
            continue
        if t >= since:
            times.append(t)
    if len(times) < FLAP_MIN:
        return None
    return {
        "count": len(times),
        "from": min(times).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "to": max(times).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _together(data: dict, accounts: list[dict]) -> list[dict]:
    have = {t["provider"]: t for t in data.get("together") or []}
    providers = []
    for a in accounts:
        if a["type"] in store.MONEY_TYPES and a["provider"] and a["provider"] not in providers:
            providers.append(a["provider"])
    out = []
    for p in providers:
        t = have.get(p)
        row = {
            "provider": p,
            "label": store.together_label(p),
            "limit": None,
            "spent": None,
            "resets_at": None,
        }
        if t:
            row.update(limit=t["limit"]["value"], period=t["limit"]["period"], spent=t["spent"])
            row["resets_at"] = t.get("resets_at")
        row["accounts"] = [
            a["label"] for a in accounts if a["type"] in store.MONEY_TYPES and a["provider"] == p
        ]
        out.append(row)
    return out


_SKILL = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_CREDIT_FIELDS = ("left", "set", "set_at", "spent_since", "spent_today", "spent_month", "over")


def skill_name(v) -> str | None:
    """The name of the skill that declared a credit, or None: a plain lowercase name only; anything key-shaped
    (sk-, a long token) is dropped, so it never reaches `orch usage list` or the page."""
    if isinstance(v, str) and _SKILL.fullmatch(v) and not store._SECRETISH.search(v):
        return v
    return None


def _credit(row: dict) -> dict | None:
    """An API credit's amounts for the page (ORCH-628): what is left (the person's figure minus the spend since),
    spent today and this month, and its end. Numbers and times only; never the skill's key name, path or log."""
    if row["type"] != "api-key":
        return None
    v = row.get("credit") if isinstance(row.get("credit"), dict) else {}
    out = {k: v.get(k) for k in _CREDIT_FIELDS}
    # the credit's own end (ORCH-627 refuses a call past it); without one the rule's end
    out["ends"] = row.get("credit_ends") or row["rule"].get("ends")
    out["skill"] = skill_name(row.get("skill"))
    return out


# ORCH-3732: the dashboard's one sentence for a helper tool that is not signed in (helpers.js SIGN_IN_WHY); Usage shows
# it with the same Sign in, which opens the dashboard's sign-in window (#sign-in)
SIGN_IN_WHY = "Helpers start no new work until you sign in."


def _signed_out(root: Path) -> dict | None:
    """The chosen helper tool's failed login from orch's last check: {label, never, text}, else None."""
    try:
        from orch import health

        doc = health.last(root)
    except Exception:  # noqa: BLE001  an older orch or a broken result never breaks the page
        return None
    for r in (doc or {}).get("items") or []:
        if not (
            isinstance(r, dict)
            and r.get("helper")
            and r.get("chosen")
            and r.get("state") in ("renew", "unreachable")
        ):
            continue
        label = str(r.get("label") or r.get("name") or "").strip()
        if r.get("state") == "renew" and r.get("worked") is False:
            # ORCH-3743 (R7.5): "Your helper", never the tool's name; the same words as the dashboard (helpers.js)
            return {"label": label, "never": True, "text": f"Your helper is not signed in yet. {SIGN_IN_WHY}"}
        stopped = " cannot be reached." if r.get("state") == "unreachable" else "'s sign-in stopped working."
        return {"label": label, "never": False, "text": f"Your helper{stopped}"}
    return None


def _forecast(root: Path, data: dict) -> dict | None:
    from . import forecast

    try:
        return forecast.for_root(root, use=forecast.use_from_rows(data["accounts"]))
    except (store.Refused, OSError, ValueError, KeyError, TypeError):
        return None  # the page shows the rest; the forecast comes with the next look


def _runs_out(root: Path, fc: dict | None) -> dict | None:
    """The loop's "runs out soon" warning while it is live (and not hidden by Got it), worded from the page's own
    forecast so the box and the Kinds of work card say the same times. Home and the phone get the loop's words."""
    from . import forecast

    for r in switching.warning_rows(root):
        if r["kind"] != "usage:runs-out":
            continue
        mem = switching._read(switching.memory_path(root)).get("warnings") or {}
        named = (mem.get("runs-out") or {}).get("kinds") or []
        rows = {x["kind"]: x for x in (fc or {}).get("kinds") or []}
        kinds = [k for k in named if (rows.get(k) or {}).get("until") and rows[k]["state"] != "out"]
        if not kinds:
            return {"title": r["title"].removeprefix("Usage: "), "text": r["text"], "since": r["since"]}
        title, text = forecast.warning_text(fc, kinds, when.zone(root))
        return {"title": title.removeprefix("Usage: "), "text": text, "since": r["since"]}
    return None


def _route(root: Path) -> str:
    from . import route

    return route.shown(root)


def _route_blocked(root: Path) -> bool:
    """One account per helper is set but the switcher here cannot run one helper alone: the login is switched."""
    from . import route

    return route.setting(root) == "start" and not route.probe(root)


def build(data: dict, root: Path) -> dict:
    """The page model from `cli.gather()` (accounts with use) plus switching, the one box and the history."""
    tz, now = when.zone(root), datetime.now(UTC)
    accounts, removed = [], []
    checks = gateway.last_checks(root)
    for row in data["accounts"]:
        rule = row["rule"]
        if row.get("removed"):  # kept with its rule, amount left and history; the page offers Bring back
            removed.append({"id": row["id"], "label": row["label"], "type": row["type"]})
            continue
        reset = when.next_reset(row, now, tz)
        # an API credit or helper tool ends itself (credit_ends, ORCH-626); a subscription's rule ends
        ends = (row.get("credit_ends") if row["type"] in store.MONEY_TYPES else None) or rule.get("ends")
        accounts.append(
            {
                "id": row["id"],
                "label": row["label"],
                "full": row.get("full"),  # the whole name when the label is a shortened one
                "type": row["type"],
                "on": row["on"],
                "active": bool(row.get("active")),  # the account helpers use now (the status line, ORCH-640)
                "order": row["order"],
                "state": _state(row),
                "missing": bool(row.get("missing")),  # gone from the switcher, also while it is off
                "bars": _bars(row, tz),
                "model_bars": _model_bars(row),
                "model_stops": dict(
                    rule.get("model_stops") or {}
                ),  # also of a model the switcher does not report
                # where a window without a stop of its own stops anyway (ORCH-4848); Change rules shows it in the field
                "default_stops": {p: v for p, v in switching.DEFAULT_EARLY.items() if v < 100.0}
                if row["type"] == "subscription"
                else {},
                # a limit until a date also says its last day in the workspace's zone: the date field shows that
                # day and sends it back, so a Save of a new amount keeps the end (ORCH-5396)
                "limits": [
                    {**lim, "until_local": store.last_day(lim.get("until"), tz)}
                    if lim.get("period") == "until"
                    else dict(lim)
                    for lim in rule["limits"]
                ],
                "periods": list(store.allowed_periods(row)),
                "unit": store.default_unit(row),
                "ends": ends,
                # the workspace's wall clock ('YYYY-MM-DD' = to the end of that day); the page writes it with UI.stamp
                "ends_local": when.local(ends, tz) if ends else None,
                "next_reset_local": when.local(reset, tz) if reset else None,
                "full_until": _full_until(row),
                "for": list(rule.get("for") or []),
                "model": rule.get("model"),
                "provider": row.get("provider") or "",
                "provider_label": store.provider_words(row.get("provider") or "")
                if row.get("provider")
                else "",
                "credit": _credit(row),
                "removable": row["type"] in store.MONEY_TYPES,
                "falls_back": bool(row.get("prev")),
                "fetched_at": row.get("fetched_at"),
            }
        )
        if row.get(
            "gateway"
        ):  # a model gateway (ORCH-2795): set up here or not, its last check, its models, its Save item
            accounts[-1]["gateway"] = gateway.page_view(root, row, checks)
        elif row["type"] == "api-key":  # ORCH-2747: an API credit's own key in this workspace (never the key)
            accounts[-1]["key"] = {
                "set": bool(row.get("keyname")),
                "here": apikey.has_key(root, row),
                "item": apikey.item(row["id"]),
                "can": not row.get("admin")  # ORCH-4315: the admin's key is never set here
                and (bool(row.get("keyname")) or bool(apikey.tool_for(root, row.get("provider") or ""))),
                "admin": bool(row.get("admin")),
            }
        acc = accounts[-1]
        # ORCH-1468: one state per account across the page: a ready account Today skips for its limit says so here too
        # ORCH-1837: also the account in use (Today skipped ALTYCA for its limit while Subscriptions said In use now)
        if acc["state"] in ("ready", "in-use") and spread.skipped(acc):
            acc["state"] = "limit" if acc["full_until"] is None else "full"
        acc["stop_until"] = _stop_until(acc) if acc["state"] == "limit" else None  # the pill says until when
    fc = _forecast(root, data)  # ORCH-3065: how long each kind of work lasts at today's pace
    subs = [a for a in accounts if a["type"] == "subscription"]
    tool = signedin.row(root, data["accounts"])
    owner = computer.view(root, computer.shared_dir(root))
    starts = data.get(
        "starts"
    )  # ORCH-4911: one account per helper: where the next one starts (routing.next_start)
    per_start = starts is not None
    shown = starts if len(subs) > 1 else None  # with one account there is no choice to name
    model = {
        "schema": "orch.usage-page/1",
        "at": store.now(),
        "signed_out": _signed_out(root),
        "switcher": bool(data["switcher"]),
        "switching": switching.switching_on(root),
        "route": _route(root),  # ORCH-5019: the page's choice How helpers get an account (start | switch)
        "route_blocked": _route_blocked(root),
        # helpers start on their own account here, so the login is never switched and Switch by itself does nothing
        "per_start": per_start,
        "starts": {"account": shown["account"], "until": shown["until"]} if shown else None,
        "way": PER_HELPER if shown else None,
        # ORCH-943: the one workspace on this computer that switches (None: the workspace keeps Usage alone)
        "switcher_owner": owner,
        "one_account": len(subs) <= 1,
        "flapping": None if per_start else switch_flapping(root),
        "near": data.get("near"),  # the same line `orch usage list` prints (near.look)
        "near_fix": data.get(
            "near_fix"
        ),  # the click that raises that limit (near.look): the page shows a button
        "warnings": list(data["warnings"]),
        # kinds of work whose starts wait now (routing): one line each, in the kinds' order
        "waiting": [
            {"kind": store.KIND_WORDS[k], "why": h.get("why") or "", "tickets": len(h.get("tickets") or [])}
            for k, h in sorted(routing.held(root).items(), key=lambda kv: store.KINDS.index(kv[0]))
        ],
        "accounts": accounts,
        "status": status_line(accounts, shown, tool),
        "removed": removed,
        "spread": spread.build(root, accounts),
        # one money limit over every account of a provider (one row per provider with a money account)
        "together": _together(data, accounts),
        "providers": [{"id": p, "label": store.provider_words(p)} for p in store.PROVIDERS],
        # ORCH-83: the page's one Save of every change, the item and the revision it must match
        "rules_save": {"item": batch.item(), "revision": batch.revision(root)},
        # adding a model gateway (ORCH-2795): the dashboard's Save item and the revision it must match
        "gateway_new": {"item": gateway.item(None), "revision": gateway.revision(root)},
        # adding an API credit with its own key (ORCH-2747): the providers a helper tool here can start on
        "key_new": {
            "item": apikey.item(None),
            "revision": apikey.revision(root),
            "providers": [{"id": p, "label": store.provider_words(p)} for p in apikey.providers(root)],
        },
        # ORCH-2746: subscriptions are the computer user's; API credits and helper tools belong to one workspace
        "computer_wide": store.computer_wide(root),
        # ORCH-3065: how long each kind of work lasts at today's pace (store accounts: their readers count credits)
        "forecast": fc,
        # the loop's "runs out soon" warning, as on Home and the phone (also hidden by Got it there)
        "runs_out": _runs_out(root, fc),
        "history": history_rows(root),
        # hidden until helper starts use it (owner, ORCH-4914): the saved choice stays, `orch usage share` shows it
        "share": share.view(root, data["accounts"]) if share.APPLIED else None,
        # ORCH-4398: a ChatGPT plan and GitHub Copilot shown only (never a start's account), and the ones that can be turned on
        "others": others_view(data.get("others") or [], root),
        "signed_in": tool,  # ORCH-4729: no switcher, but the tool is signed in
        "prepare": data.get("prepare"),  # preparing tickets on Save: used today of the daily limit (ORCH-741)
    }
    # ORCH-4912: at most one box above the accounts; a full account whose work moved on is said in the top line only
    moves = per_start or computer.work_moves(root, owner)
    model["box"] = box = onebox.pick(model, now, moves, starts)
    if box and (
        box["kind"] == "all-full"
        or box["kind"] == "unread"
        and not shown
        and not any(a["active"] for a in subs)
    ):
        model["status"] = None  # the box says it; a line about the account in use would say it twice or guess
    elif not shown:
        model["status"]["full"] = onebox.moved_on(model, now, moves)
    return model


def stops(data: dict, root: Path) -> dict:
    """`orch usage stops` (ORCH-4397): every account in its order; a subscription
    with one row per window (5 hours, week) and per model week the switcher reports, each with how far it is, when
    it starts again and its stop (None: no stop of its own; `default_stop` is where new helpers then go elsewhere,
    None: nowhere, ORCH-4848); an API credit or helper tool as one line. Labels, numbers and
    times only (R5.2)."""
    view = build(data, root)
    out = []
    for a in sorted(view["accounts"], key=lambda x: x["order"]):
        row = {"id": a["id"], "label": a["label"], "type": a["type"], "on": a["on"], "state": a["state"]}
        if a["type"] == "subscription" and not a.get("gateway"):
            row["rows"] = [
                {
                    "window": b["period"],
                    "label": b["label"],
                    "used": b.get("used"),
                    "resets_at": b.get("resets_at"),
                    "stop": b.get("limit"),
                    "default_stop": early if early < 100.0 else None,
                }
                for b in a["bars"]
                if b.get("unit") == "%" and (early := switching.DEFAULT_EARLY.get(b["period"])) is not None
            ]
            row["rows"] += [
                {
                    "model": m["model"],
                    "label": m["model"].capitalize(),
                    "used": m.get("used"),
                    "resets_at": m.get("resets_at"),
                    "stop": m.get("stop"),
                }
                for m in a.get("model_bars") or []
            ]
        else:
            c = a.get("credit") or {}
            row["spent_month"] = c.get("spent_month")
            row["limits"] = [
                {"value": lim["value"], "unit": lim.get("unit"), "period": lim["period"]}
                for lim in a["limits"]
            ]
        out.append(row)
    return {"accounts": out}

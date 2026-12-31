"""Usage answers the core's start question (`orch usage before-start --json`, contracts/before-start.schema.json).

1. The ticket's kind of work (first match wins):
   - the Manager or the Chat ticket, or a Factory order: Lead;
   - a Factory crew ticket by its crew role: REVIEW_ROLES -> Reviews, CODE_ROLES -> Code, BUILD_ROLES -> Builds,
     any other role -> Helpers;
   - an automation ticket that runs a script: Scripts;
   - any other ticket: Helpers.
2. The accounts that count for it: on, and `for` empty (every kind) or holding the kind, in their order, and able to
   run a helper: a subscription, or an account with a `tool` (a helper tool's registry name, data in accounts.json)
   while that tool is set up here. An API key or credit without a tool (an Anthropic API credit, the OpenAI credit
   before its helper tool ships) cannot run a helper: credit skills and scripts ask Usage for it themselves
   (asking.py), so it never holds a start back.
3. The first one with room wins. A subscription has room by the same judgement as early switching (its limits and the
   pace); when it is not the one in use, Usage switches to it first (with switching on). An API key or helper tool
   has room while its credit reader says it is under its limits and under a limit over all accounts of its provider
   (`together`: spending on any of them counts). A number Usage cannot read never blocks.
4. Nothing allowed for the kind has room: the start waits, in plain words, until the earliest reset Usage knows.
   One history line and one row for `orch usage needs` per kind, not per ticket; both go when the kind has room.
5. Whatever the kind: a start whose helper tool runs on a subscription (the request's `providers` names the tool's
   provider) waits while every subscription of that provider that is on is at its limit (same words, same warning).
6. A model gateway account (gateway.py: an API credit with `gateway` and `tool`) can run a helper while its key is in
   this workspace's key store; the answer then names that key (`keyname`) and the core runs the tool through it.
7. An API credit with its own key (apikey.py, ORCH-2747: `keyname` and `tool`) works the same way: it can run a
   helper while its key is in this workspace's key store, and the answer names that key.
8. The account's rule may narrow the model (`model`: small = the small model only; first = small first, the big one
   once orch or the helper moved the ticket up). Never wider than orch's pick; a model a person set always wins.

9. Time (ORCH-3870): the core waits 15 s for the answer (orch startask.TIMEOUT), Python's own start included. A start
   uses the Usage loop's last look when it is fresh (switching.last_found) and runs no switcher then; else one read
   of at most READ_SECONDS. A switch before a start waits at most LOCK_SECONDS for the computer's switch lock and
   gives each switcher call at most SWITCH_SECONDS, all inside START_SECONDS from the start of the answer; what does
   not fit is not done (the account in use stays). Numbers the switcher fetched more than switching.STALE_MINUTES
   ago count as unreadable: they never hold a start back and never draw a switch.

10. Only API keys (ORCH-4314, `[usage] only_keys = true` in .orch/config.toml, `orch usage only-keys on`): this
   workspace's helpers never start on a subscription or on a helper tool's own sign-in. Only accounts that start
   on a key in this workspace's key store (`keyname` or `gateway`) are in the choice; when none has room the start
   waits (it never goes on as usual). The manifest names the switch (`before_start_required`), so the core also
   waits when this answer does not come (a crash, over the time limit; ORCH-5454).

Only labels, numbers and times: never a key or login.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import apikey, computer, gateway, left, picker, route, store, switching, when
from .readers import cswap

REVIEW_ROLES = ("reviewer", "checker", "challenger", "critic", "review", "challenge")
CODE_ROLES = ("builder", "coder", "developer", "implementer", "fixer", "code")
BUILD_ROLES = ("build", "release", "packager", "ci")
_TOOL = re.compile(r"[a-z][a-z0-9_-]{0,31}")
HELD = "held.json"
ASKING = "held-tickets.json"  # {ticket: {"kind", "asked"}}: what each held ticket's start asked (ORCH-6729)
START_SECONDS = 10.0  # the whole answer's own time; the core waits 15 s and Python's start comes on top
BEGAN_READ_SECONDS = 2.0  # the core waits 5 s for start-began, Python's own start included
READ_SECONDS = 5.0  # one switcher read when the loop has no fresh look
LOCK_SECONDS = 2.0  # the computer's switch lock, held by the loop for a whole switch: a start does not wait
SWITCH_SECONDS = 3.0  # each switcher call of a switch before a start (enable, switch, the proving read)
PROOF_SECONDS = 1.5  # a switch call is made only while this much is left for the read that proves it


class _Clock:
    """Seconds left of START_SECONDS, counted from the start of the answer."""

    def __init__(self, total: float = START_SECONDS, now=time.monotonic):
        self.now = now
        self.end = now() + total

    def left(self) -> float:
        return max(0.0, self.end - self.now())

    def give(self, most: float) -> float:
        return max(0.0, min(most, self.left()))


ONLY_KEYS_WHY = "this workspace starts helpers only on its API keys"


def only_keys(root: Path) -> bool:
    """[usage] only_keys in .orch/config.toml: true = helpers here never start on a subscription (ORCH-4314)."""
    try:
        text = (root / ".orch" / "config.toml").read_text(encoding="utf-8-sig")
    except OSError:
        return False
    try:
        import tomllib

        v = tomllib.loads(text).get("usage", {})
    except (ValueError, ImportError):
        return "only_keys" in text  # a broken file that names it: closed, never a subscription by mistake
    return isinstance(v, dict) and v.get("only_keys") is True


POLICIES = ("direct", "gateway", "fallback")


def gateway_policy(root: Path) -> str | None:
    """[usage] gateway_policy in .orch/config.toml (ORCH-3949): how helper starts here use model gateways.
    direct: never a gateway; gateway: only gateways (a gateway that does not answer holds the start);
    fallback: gateways first, and a gateway that does not answer gives the start to the next account, said on
    the ticket. None (not set): accounts in their order; a gateway that does not answer holds the start (never a
    silent switch to another provider)."""
    try:
        import tomllib

        v = tomllib.loads((root / ".orch" / "config.toml").read_text(encoding="utf-8-sig")).get("usage", {})
    except (OSError, ValueError, ImportError):
        return None
    p = v.get("gateway_policy") if isinstance(v, dict) else None
    return p if p in POLICIES else None


HEALTH_OK_SECONDS = 60  # a gateway that answered is not asked again for a minute (twenty starts, one ask)


# What a failed health check says on the ticket: fixed words by state, never the gateway's host or address
# (ticket text syncs; the host is only a part of the hidden address, so it may not be hidden).
HEALTH_SAY = {
    "key": "the key was refused",
    "busy": "it is at its rate limit",
    "down": "no answer",
    "address": "the address is wrong",
}


def _health(root: Path, a: dict, at: datetime) -> dict:
    """The gateway's health right before a start (orch.gateway.health: its model list, nothing spent). A
    healthy answer is kept a minute per account (never the key); a failed one is never kept."""
    from orch import gateway as core
    from orch.errors import Refused

    seen = gateway.last_health(root).get(a["id"])
    if isinstance(seen, (int, float)) and 0 <= at.timestamp() - seen < HEALTH_OK_SECONDS:
        return {"ok": True, "state": "ok", "fact": ""}
    try:
        cfg = core.read(root, a["gateway"]["keyname"])
    except (Refused, OSError) as e:
        return {"ok": False, "state": "key", "fact": str(e)}
    r = gateway.health_of(cfg)
    gateway.remember_health(root, a["id"], at.timestamp() if r["ok"] else None)
    return r


def kind_of(req: dict) -> str:
    ext = req.get("ext") if isinstance(req.get("ext"), dict) else {}
    fac = ext.get("factory") if isinstance(ext.get("factory"), dict) else {}
    auto = ext.get("automation") if isinstance(ext.get("automation"), dict) else {}
    if req.get("manager") is True or req.get("chat") is True or fac.get("role") == "order":
        return "lead"
    if fac.get("role") == "crew":
        role = str(fac.get("crew_role") or "").lower()
        if role in REVIEW_ROLES:
            return "reviews"
        if role in CODE_ROLES:
            return "code"
        if role in BUILD_ROLES:
            return "builds"
        return "helpers"
    if auto.get("script"):
        return "scripts"
    return "helpers"


def _held_path(root: Path) -> Path:
    """In the workspace's own Usage folder: the tickets that wait and their Home row belong to this workspace only
    (#2692: in the computer's folder every workspace's tickets piled up, and room in one cleared another's)."""
    return computer.local_dir(root) / HELD


def held(root: Path) -> dict:
    data = switching._read(_held_path(root))
    return {k: v for k, v in data.items() if k in store.KINDS and isinstance(v, dict)}


def together_spent(accounts: list[dict], t: dict, at: datetime, root: Path | None = None) -> float | None:
    """Dollars spent over every money account of the provider in the limit's period; None when none can be read."""
    from .cli import _period_start

    lim = t["limit"]
    total = None
    for m in store.money_accounts(accounts, t["provider"]):
        c = left.credit_use(root, m, _period_start(lim["period"], lim, at))
        if c.spent is not None:
            total = round((total or 0.0) + c.spent, 4)
    return total


def _together_room(
    a: dict, at: datetime, accounts: list[dict], together: list[dict], root: Path | None = None
) -> tuple[bool, str, str | None]:
    if a["type"] not in store.MONEY_TYPES:
        return True, "", None
    for t in together:
        if t["provider"] != a.get("provider") or store.limit_over(t["limit"], at):
            continue
        spent = together_spent(accounts, t, at, root)
        lim = t["limit"]
        if spent is not None and spent >= lim["value"]:
            word = store.PERIOD_WORDS[lim["period"]]
            return (
                False,
                f"{store.together_label(t['provider'])} reached {store.fmt_value(lim['value'], '$')} ({word})",
                _next(lim, at),
            )
    return True, "", None


def _credit_room(
    a: dict,
    at: datetime,
    accounts: list[dict] | None = None,
    together: list[dict] | None = None,
    root: Path | None = None,
) -> tuple[bool, str, str | None]:
    """(room, why when not, next start) for an API key or helper tool. Unknown spend = room; nothing left of the
    amount the person set (the same rule as `orch usage ask`, asking.stopped) = no room."""
    from .asking import left_now
    from .cli import _period_start

    rest = left_now(root, a, at)
    if rest is not None and rest <= 0:
        return False, f"{a['label']} has nothing left (set what is left on the Usage page)", None
    if together:
        room = _together_room(a, at, accounts or [a], together, root)
        if not room[0]:
            return room
    for lim in a["rule"]["limits"]:
        if lim.get("unit") != "$" or store.limit_over(lim, at):
            continue
        c = left.credit_use(root, a, _period_start(lim["period"], lim, at))
        if c.spent is not None and c.spent >= lim["value"]:
            word = store.PERIOD_WORDS[lim["period"]]
            return (
                False,
                f"{a['label']} reached {store.fmt_value(lim['value'], '$')} ({word})",
                _next(lim, at),
            )
    return True, "", None


def _next(lim: dict, at: datetime) -> str | None:
    if lim["period"] == "month":
        return store.utc_text(store.month_window(lim, at)[1])
    if lim["period"] == "until":
        return None  # the limit holds until its date passes; no wake time to give
    return None


def _sub_resets(c: switching.Candidate, model: str | None = None) -> str | None:
    """When the subscription has room again: the last reset of the windows at their limit (a weekly limit reached
    waits for the weekly reset, not the next 5-hour one); none at a limit yet (only near it): the first reset."""
    limits = {window: full for window, _, full in switching._limits(c.account)}  # full at

    def norm(ws):
        out = []
        for w in ws:
            try:
                out.append(datetime.fromisoformat(w.resets_at).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
            except (TypeError, ValueError):
                continue
        return out

    reached = norm(
        w
        for name, w in c.use.windows.items()
        if w.resets_at and w.pct is not None and name in limits and w.pct >= limits[name]
    )
    stop = (c.account["rule"].get("model_stops") or {}).get(model) if model else None
    mw = c.use.models.get(model) if stop is not None else None
    if mw is not None and mw.resets_at and mw.pct is not None and mw.pct >= float(stop):
        reached += norm([mw])  # the model's own week resets: the start's model has room again
    if reached:
        return max(reached)
    every = norm(w for w in c.use.windows.values() if w.resets_at)
    return min(every) if every else None


def _words_time(iso: str, tz=None) -> str:
    """A stored UTC time on the workspace's clock (`tz`: when.zone) for a sentence."""
    return store.to_time(iso).astimezone(tz).strftime("%a %d %b %H:%M")


def _empties(req: dict, at: datetime) -> list[dict]:
    """The request's `empty` entries still in force."""
    out = []
    for e in req.get("empty") if isinstance(req.get("empty"), list) else []:
        try:
            if isinstance(e, dict) and store.to_time(e["until"]) > at:
                out.append(e)
        except (KeyError, TypeError, ValueError):
            continue
    return out


def empty_now(root: Path, at: datetime) -> tuple[list[dict], dict]:
    """(the entries of `empty`, {tool: provider}) read from the core itself, for `orch usage ask`, which gets no
    request. Nothing when the core is not importable here."""
    try:
        from orch import adapters, limitstop

        rows = [
            {**e, "until": store.utc_text(datetime.fromtimestamp(e["until"], UTC))}
            for e in limitstop.empties(root, at.timestamp())
            if e["agent"]
        ]
        return rows, adapters.providers([e["agent"] for e in rows], root)
    except Exception:  # noqa: BLE001 - asking goes on by the numbers
        return [], {}


def _empty_words(a: dict) -> str:
    return f"{a['label']} said it is used up"


class _Subs:
    """The switcher's view, once per answer: the loop's last look when fresh, else one short read.
    check(): (go, why, wake, candidate) for a subscription."""

    def __init__(self, root: Path, at: datetime, clock: _Clock | None = None, sure: bool = False):
        self.sure = sure  # numbers that cannot be read count as no room (a start is never held back by them)
        self.root = root
        self.at = at
        self.clock = clock or _Clock()
        self.found = None
        self.starts: list[dict] | None = (
            None  # per-start route (ORCH-4396): starts sent lately, counted as use
        )
        self.empty: list[dict] = []  # accounts that just said they are used up (the request's `empty`)
        self.providers: dict = {}
        self.stale = False  # an account was passed over because its numbers are too old
        self.cfg = switching.config(root)
        memory = switching._read(switching.memory_path(root))
        self.pace = switching.remembered_pace(memory, at)
        self.left = switching.live_left(memory, at)

    def _read(self) -> list:
        found = switching.last_found(self.root, self.at)
        if found is not None:
            return found  # the loop read it moments ago: no switcher of our own
        t = self.clock.give(READ_SECONDS)
        if t < 1.0:
            return []
        try:
            return cswap.read(timeout=t) or []
        except cswap.ReaderError:
            return []

    def said_empty(self, a: dict, f=None) -> str | None:
        """ORCH-4784: until when the account is used up by the helper tool's own words, or None. An entry without
        an account is the tool's own login: the subscription in use, or an account that runs that tool."""
        for e in self.empty:
            if e.get("account"):
                mine = str(e["account"]).lower() == a["label"][:64].lower()
            elif a["type"] == "subscription":
                # no switcher here says which login is in use: the provider's subscription is the one
                here = f.active if f is not None else not any(x.active for x in self.found or [])
                whose = self.providers.get(e.get("agent"))
                mine = here and whose is not None and whose == a.get("provider")
            else:
                mine = a.get("tool") == e.get("agent") and not a.get("keyname") and not a.get("gateway")
            if mine:
                return e["until"]
        return None

    def stuck(self, a: dict, c) -> bool:
        """The login in use is used up and Usage may not switch it: a start sent to `a` would run on it anyway."""
        if c is None or c.use.active or switching.switching_on(self.root):
            return False
        now = next((x for x in self.found or [] if x.active), None)
        used = {"type": "subscription", "label": "", "provider": a.get("provider")}
        return now is not None and self.said_empty(used, now) is not None

    def check(
        self, a: dict, model: str | None = None
    ) -> tuple[bool, str, str | None, switching.Candidate | None]:
        if self.found is None:
            self.found = self._read()
        f = next((x for x in self.found if x.key == a.get("source", {}).get("key")), None)
        said = self.said_empty(a, f)
        if said:
            return False, _empty_words(a), said, None
        if f is None or (f.active and switching.stale(f, self.at)):
            return not self.sure, "", None, None  # use cannot be read (or is too old): never block on it
        if switching.stale(f, self.at):
            self.stale = True  # too old to switch to: the next account; never a reason to wait
            return False, "", None, None
        if self.starts:
            f = route.inflight(f, self.starts)  # starts sent here since the switcher read it count as use
        c = switching.judge(a, f, self.pace, float(self.cfg["ahead_minutes"]), model=model, left=self.left)
        if c.good or (c.under and f.active):
            return True, "", None, c
        return False, (f"{a['label']}: {c.why}" if c.why else a["label"]), _sub_resets(c, model), c


def _model(a: dict, req: dict) -> str | None:
    """The model this start may use by the account's rule, only ever narrower than orch's pick."""
    m = a["rule"].get("model")
    if m not in store.MODELS or (req.get("chosen") or {}).get("model"):
        return None  # no model part, or a person set the ticket's model: theirs wins
    if m == "first" and req.get("model_up") is True:
        return None  # orch or the helper moved this ticket up: the big one is allowed now
    if req.get("model") == "haiku":
        return None  # already smaller
    return "sonnet"


def _family(model) -> str | None:
    """The model family of a start's model (`opus`, or a full model name holding `fable`), for a model stop."""
    m = str(model or "").lower()
    return next((f for f in store.MODEL_FAMILIES if f in m), None)


def _full_subscriptions(
    accounts: list[dict], req: dict, tool: str | None, subs: _Subs
) -> tuple[list[str], list[str]] | None:
    """When the start's helper tool runs on a subscription and every subscription of that provider that is on is at
    its limit: (reasons, wake times). None when the start may go (one has room, or it does not run on one)."""
    providers = req.get("providers") if isinstance(req.get("providers"), dict) else {}
    provider = providers.get(tool)
    if not isinstance(provider, str) or not provider:
        return None
    mine = [a for a in accounts if a["on"] and a["type"] == "subscription" and a.get("provider") == provider]
    if not mine:
        return None
    reasons, wakes = [], []
    for a in mine:
        ok, why, wake, c = subs.check(a)
        if ok or (c is not None and c.left):  # left near its stop, but it has room
            return None
        reasons.append(why)
        if wake:
            wakes.append(wake)
    return reasons, wakes


def credit_start(root: Path, req: dict, at: datetime | None = None) -> dict:
    """A start on an API key (`credit` in the request: the credit a person or orch picked). Only a refusal when that
    credit is removed, off, ended or has nothing left (asking.stopped); never a switch, a hold or another tool."""
    from .asking import stopped

    at = at or datetime.now(UTC)
    label = str((req.get("credit") or {}).get("account") or "").strip().lower()
    doc = store.load(root)
    a = next(
        (
            x
            for x in doc["accounts"]
            if x["type"] in store.MONEY_TYPES
            and (x["label"].lower() == label or label in {n.lower() for n in store.credit_names(x)})
        ),
        None,
    )
    if a is None:
        return {"go": True}  # a credit Usage does not list: not Usage's to refuse
    why = stopped(root, a, at)
    return {"go": False, "why": why[:200]} if why else {"go": True, "account": a["label"][:64]}


@contextlib.contextmanager
def _choosing(root: Path, per: bool):
    """Per-start route (ORCH-4396): one choice at a time on this computer, so starts at the same moment see each
    other (route.inflight). Yields whether the lock is held; a busy lock never holds a start back."""
    if not per:
        yield False
        return
    try:
        cm = route.lock(root)
        cm.__enter__()
    except store.Refused:
        yield False
        return
    try:
        yield True
    finally:
        cm.__exit__(None, None, None)


def _more_rooms(rest: list[dict], req: dict, subs: _Subs) -> list[tuple[dict, switching.Candidate]]:
    """The next subscriptions not in use with room, in the person's order (at most two): the core tries them
    when it cannot open the first."""
    out = []
    for a in rest:
        if len(out) == 2:
            break
        if a["type"] != "subscription":
            continue
        ok, _, _, c = subs.check(a, _model(a, req) or _family(req.get("model")))
        if ok and c is not None and not c.use.active:
            out.append((a, c))
    return out


def _usable(
    root: Path, accounts: list[dict], kind: str, req: dict, at: datetime, tz
) -> tuple[list[dict], str | None, bool]:
    """The accounts a start for this kind of work may run on, in the order they are tried, with the gateway policy
    and whether only API keys count: one list for the start (decide) and the page's preview (next_start)."""
    agents = [x for x in req.get("agents") or [] if isinstance(x, str)]
    given = bool((req.get("chosen") or {}).get("agent"))
    allowed = [
        a
        for a in accounts
        if not store.closed(a, at, tz)  # removed, off or past its own end: the same check as `orch usage ask`
        and (not a["rule"].get("for") or kind in a["rule"]["for"])
    ]
    usable = []
    for a in allowed:
        tool = a.get("tool")
        if a["type"] != "subscription" and tool is None:
            continue  # a credit without a helper tool: used by skills and scripts, not by a helper start
        if tool is not None and (
            not isinstance(tool, str) or not _TOOL.fullmatch(tool) or tool not in agents
        ):
            continue  # its helper tool is not set up here
        if given and tool and tool != req.get("agent"):
            continue  # the tool for this start was chosen: an account of another tool cannot serve it
        if a.get("gateway") and not gateway.has_key(root, a):
            continue  # a model gateway set up in another workspace: its key is not in this one's key store
        if a.get("keyname") and not apikey.has_key(root, a):
            continue  # an API credit whose key is not in this workspace's key store
        usable.append(a)
    only = only_keys(root)
    if only:
        usable = [a for a in usable if a.get("keyname") or a.get("gateway")]  # a key, never a sign-in
    policy = gateway_policy(root)
    if policy == "direct":
        usable = [a for a in usable if not a.get("gateway")]
    elif policy == "gateway":
        usable = [a for a in usable if a.get("gateway")]
    elif policy == "fallback":
        usable = [a for a in usable if a.get("gateway")] + [a for a in usable if not a.get("gateway")]
    return usable, policy, only


def _turns(root: Path, usable: list[dict], subs: _Subs, at: datetime) -> list[dict]:
    """ORCH-5933: while behind pace, helper starts take turns on the subscriptions (evenpace.split)."""
    if sum(a["type"] == "subscription" for a in usable) < 2:
        return usable
    from . import evenpace

    if subs.found is None:
        subs.found = subs._read()
    return evenpace.split(root, usable, subs.found, route.last_starts(root), at)


def next_start(root: Path, found: list | None, at: datetime | None = None) -> dict | None:
    """ORCH-4911: with one account per helper, where the next helper (an ordinary ticket) would start: the same
    accounts, order and judgement as decide(), but nothing is written, switched or asked over the network.
    None: helpers do not start this way here. Else {account: id or None, rooms, until}: `rooms` counts the accounts
    with room; no account and `until` None means it cannot be told now."""
    if not route.in_use(root, at):
        return None
    from orch import adapters

    at = at or datetime.now(UTC)
    doc = store.load(root)
    # the helper tools set up here count only for an account that has one: no lookup without it
    req = {"agents": adapters.found_names(root) if any(a.get("tool") for a in doc["accounts"]) else []}
    usable, policy, _ = _usable(root, doc["accounts"], "helpers", req, at, when.zone(root))
    unknown = {"account": None, "rooms": 0, "until": None}
    subs = _Subs(root, at)
    subs.found = list(found or [])
    subs.starts = route.recent(root, at)
    usable = _turns(root, usable, subs, at)
    checks = gateway.last_checks(root)
    first, rooms, wakes = None, 0, []
    for a in usable:
        if a.get("gateway"):
            if (checks.get(a["id"]) or {}).get("ok") is False:
                if first or policy in ("fallback", "gateway"):
                    continue
                return unknown  # its last check failed: the start asks it again and waits when it fails again
            ok, _, wake = _credit_room(a, at, doc["accounts"], doc["together"], root)
        elif a["type"] == "subscription":
            use = next((f for f in subs.found if f.key == (a.get("source") or {}).get("key")), None)
            if use is None:
                if not first:
                    return unknown  # not read: the start goes, and where it runs cannot be told
                rooms += 1  # never a reason to say that `first` is the last one with room
                continue
            ok, _, wake, _ = subs.check(a, _model(a, req))
        else:
            ok, _, wake = _credit_room(a, at, doc["accounts"], doc["together"], root)
        if ok:
            rooms += 1
            first = first or a["id"]
        elif wake:
            wakes.append(wake)
    until = min(wakes) if wakes and not first and not subs.stale else None
    return {"account": first, "rooms": rooms, "until": until}


def answer_sign_in(root: Path, req: dict, at: datetime | None = None) -> dict:
    """The gateway for one short answer without tools (`answer: true` in the request, ORCH-6478), by the same policy,
    accounts, limits and health check as a helper start. Nothing is held, switched or written down for it. Without a
    gateway to use: refused with policy gateway, the tool's own sign-in with fallback."""
    at = at or datetime.now(UTC)
    if gateway_policy(root) not in ("gateway", "fallback"):
        return {"go": True}
    gateway.from_admin(root)
    doc = store.load(root)
    usable, policy, only = _usable(root, doc["accounts"], "helpers", req, at, when.zone(root))
    reasons: list[str] = []
    for a in usable:
        if not a.get("gateway"):
            continue
        ok, why, _ = _credit_room(a, at, doc["accounts"], doc["together"], root)
        if ok:
            h = _health(root, a, at)
            if h["ok"]:
                return {"go": True, "account": a["label"][:64], "keyname": a["gateway"]["keyname"]}
            why = f"{a['label']} did not answer ({HEALTH_SAY.get(h['state'], 'no answer')})"
        if why:
            reasons.append(why)
    if policy == "fallback" and not only:
        return {"go": True}
    reasons.append("the gateway policy allows only model gateways, and none can run this work here")
    return {"go": False, "why": f"No room for {store.KIND_WORDS['helpers']}: {reasons[0]}."[:200]}


def decide(
    root: Path,
    req: dict,
    at: datetime | None = None,
    switch=None,
    clock: _Clock | None = None,
    probe: str | None = None,
) -> dict:
    """The answer for one start. Writes history and held.json; never raises for missing data.
    `probe` (settle, below): only tell whether this kind of work has room; nothing starts, switches or is written
    down, and numbers that cannot be read are no room.
    switch: tests pass a fake; by default the switcher's own, inside the answer's time (`clock`)."""
    clock = clock or _Clock()
    if switch is None:

        def switch(slot: int) -> bool:  # keeps PROOF_SECONDS for the read that proves the switch
            return switching._switch(slot, timeout=SWITCH_SECONDS, left=lambda: clock.left() - PROOF_SECONDS)

    if isinstance(req.get("credit"), dict):
        return credit_start(root, req, at)
    if req.get("answer") is True:
        return answer_sign_in(root, req, at)
    at = at or datetime.now(UTC)
    kind = probe or kind_of(req)
    go, hold, room_again = _go, _hold, _room_again
    if probe:
        go, hold, room_again = (lambda *_a, **_kw: {"go": True}), _nothing, _nothing
    word = store.KIND_WORDS[kind]
    tz = when.zone(root)
    gateway.from_admin(root)  # ORCH-4377: a gateway the relay admin shares with this workspace, or took back
    apikey.from_admin(root)  # ORCH-4315: a key the relay admin gave this workspace, with nothing typed
    with store.change(root) as (accounts, rows):
        store.expire(accounts, rows, at, say=lambda ends: when.words(ends, tz))
    doc = store.load(root)
    accounts = doc["accounts"]
    usable, policy, only = _usable(root, accounts, kind, req, at, tz)
    subs = _Subs(root, at, clock, sure=bool(probe))
    # a look asks what is used up now, not what was when the start was held (ORCH-4784)
    subs.empty = empty_now(root, at)[0] if probe else _empties(req, at)
    subs.providers = req["providers"] if isinstance(req.get("providers"), dict) else {}
    per = any(a["type"] == "subscription" for a in usable) and route.per_start(
        root, at, seconds=clock.give(route.PROBE_SECONDS)
    )
    reasons: list[str] = []
    wakes: list[str] = []
    spare: tuple[dict, switching.Candidate] | None = (
        None  # left near its stop: only when nothing else has room
    )
    passed: list[str] = []  # the gateways that did not answer, said on the start that went elsewhere
    with _choosing(root, per) as locked:
        if locked:
            subs.starts = route.recent(root, at)
            usable = _turns(root, usable, subs, at)
        for i, a in enumerate(usable):
            said = subs.said_empty(a) if a["type"] != "subscription" else None
            if said:
                reasons.append(_empty_words(a))
                wakes.append(said)
                continue
            if a.get("gateway"):
                ok, why, wake = _credit_room(a, at, accounts, doc["together"], root)
                if not ok:
                    reasons += [why] if why else []
                    wakes += [wake] if wake else []
                    continue
                h = _health(root, a, at)
                if h["ok"]:
                    out = go(root, kind, a, req, at, skipped=reasons)
                    return _passed_say(out, passed)
                if policy in ("fallback", "gateway"):  # the next account (gateway: only another gateway)
                    passed.append(f"{a['label']} did not answer ({HEALTH_SAY.get(h['state'], 'no answer')})")
                    continue
                why = f"{a['label']} does not answer now: {HEALTH_SAY.get(h['state'], 'no answer')}."
                again = store.utc_text(at + timedelta(seconds=HEALTH_OK_SECONDS))
                hold(root, kind, req, why, again, at, recheck=True)
                return {"go": False, "why": why[:200], "until": again}
            if a["type"] == "subscription":
                ok, why, wake, c = subs.check(a, _model(a, req) or _family(req.get("model")))
                if ok and not per and subs.stuck(a, c):
                    ok, why = False, f"{a['label']} has room, but switching is off"
                if ok:
                    more = _more_rooms(usable[i + 1 :], req, subs) if per and c and not c.use.active else []
                    out = go(
                        root, kind, a, req, at, sub=c, found=subs.found, switch=switch, clock=clock,
                        per=per, more=more, counted=locked, skipped=reasons,
                    )  # fmt: skip
                    return _passed_say(out, passed)
                if c is not None and c.left and spare is None:
                    spare = (a, c)
            else:
                ok, why, wake = _credit_room(a, at, accounts, doc["together"], root)
                if ok:  # its helper tool runs on this credit, not a subscription
                    return _passed_say(go(root, kind, a, req, at, skipped=reasons), passed)
            if why:
                reasons.append(why)
            if wake:
                wakes.append(wake)
    if spare:
        a, c = spare
        out = _go(
            root, kind, a, req, at, sub=c, found=subs.found, switch=switch, clock=clock, skipped=reasons
        )
        return _passed_say(out, passed)
    reasons += passed
    if policy == "gateway":  # only gateways: never a subscription start as usual, whatever else is open
        if not usable:
            reasons.append("the gateway policy allows only model gateways, and none can run this work here")
        why = f"No room for {word}: {reasons[0]}." if reasons else f"No room for {word}."
        hold(root, kind, req, why, min(wakes) if wakes else None, at)
        return {"go": False, "why": why[:200], **({"until": min(wakes)} if wakes else {})}
    if (
        subs.stale and not only
    ):  # no account had room, but one Usage cannot judge (old numbers): it never holds a start back
        room_again(root, kind, at)
        return {"go": not probe}
    if not usable and only:
        reasons.append(ONLY_KEYS_WHY + ", and none can run this work")
    elif not usable:
        full = _full_subscriptions(accounts, req, req.get("agent"), subs)
        if full is None:
            room_again(root, kind, at)
            return {"go": True}  # nothing set for this kind of work and room on the subscriptions: as usual
        why, wake = _every_full(full)
        reasons.append(why)
        wakes += [wake] if wake else []
    until = min(wakes) if wakes else None
    why = f"No room for {word}: {reasons[0]}." if reasons else f"No room for {word}."
    if until:
        why += f" Waits until {_words_time(until, tz)}."
    hold(root, kind, req, why, until, at)
    return {"go": False, "why": why[:200], **({"until": until} if until else {})}


def _nothing(*_a, **_kw) -> None:
    """In place of a write while decide only probes."""


def _passed_say(out: dict, passed: list[str]) -> dict:
    """A fallback start (gateway_policy fallback) names the gateway it passed over, on the ticket."""
    if passed:
        said = f"{passed[0]}, so it started on {out.get('account') or 'the usual account'}."
        out["say"] = (said + (" " + out["say"] if out.get("say") else ""))[:300]
    return out


def _every_full(full: tuple[list[str], list[str]]) -> tuple[str, str | None]:
    reasons, wakes = full
    why = "every subscription is full or at its stop" + (f" ({reasons[0]})" if reasons else "")
    return why, (min(wakes) if wakes else None)


def _go(
    root: Path,
    kind: str,
    a: dict,
    req: dict,
    at: datetime,
    sub: switching.Candidate | None = None,
    found=None,
    switch=switching._switch,
    clock: _Clock | None = None,
    per: bool = False,
    more: list | None = None,
    counted: bool = False,
    skipped: list[str] | None = None,
) -> dict:
    _room_again(root, kind, at)
    out: dict = {"go": True, "account": a["label"][:64]}
    tool = a.get("tool")
    if tool and tool != req.get("agent") and not (req.get("chosen") or {}).get("agent"):
        out["agent"] = tool
    model = _model(a, req)
    if model:
        out["model"] = model
    if a.get("gateway"):  # ORCH-2795: the start runs through the gateway kept under this key-store name
        out["keyname"] = a["gateway"]["keyname"]
        if not model and req.get("model") == "fable" and not (req.get("chosen") or {}).get("model"):
            out["model"] = "opus"  # the gateway names opus, sonnet and haiku
        out["say"] = f"Runs on {a['label']} for {store.KIND_WORDS[kind]}."
    elif a.get("keyname"):  # ORCH-2747: the start runs on this credit's own API key
        out["keyname"] = a["keyname"]
        out["say"] = f"Runs on {a['label']} for {store.KIND_WORDS[kind]}."
    if sub is not None and per:  # ORCH-4396: never a switch; a start in flight counts on its account
        if counted:
            with contextlib.suppress(OSError):
                route.note_start(root, sub.use.key, at)
        if not sub.use.active:
            word = store.KIND_WORDS[kind]
            out["subscriptions"] = [_sub_entry(x, c) for x, c in [(a, sub), *(more or [])]]
            before = next((x.label for x in found or [] if x.active), None)
            stays = f"; the computer's login stays on {before}" if before else ""
            out["say"] = f"Runs on {a['label']} for {word}{stays}."[:200]
    elif sub is not None and not sub.use.active:
        word = store.KIND_WORDS[kind]
        before = next((x.label for x in found or [] if x.active), None)
        out["say"] = _switch_for(root, a, word, sub, before, at, switch, clock)
    elif sub is not None and switching.switching_on(root):
        switching.note_served(
            root, a["id"], store.KIND_WORDS[kind], at
        )  # ORCH-3841: the loop keeps it a while
    # ORCH-4397: which account this start ran on and why, for the Usage page's Started today
    ran, why = a, why_words(skipped, a)
    if (
        sub is not None
        and not per
        and not sub.use.active
        and not str(out.get("say", "")).startswith("Switched")
    ):
        here = _in_use(root, found)  # no switch: it runs on the account in use, and the answer names that one
        ran, why = here or a, out.get("say") or why
        if here:
            out["account"] = here["label"][:64]
        else:
            out.pop("account")  # an account Usage does not know: say none rather than the wrong one
    own = "keyname" not in out and "subscriptions" not in out
    tell = picker.routed(root, req, ran, kind, model or _family(req.get("model")), why, at, own)
    if tell:
        out["tell"] = tell  # ORCH-5433: the core says when the start began, and on which account (began)
    return out


def began(root: Path, msg: dict, at: datetime | None = None) -> bool:
    """The core says a start it asked about has begun (contracts/before-start.schema.json, `began`): Started today
    names the account the run really uses. No account in it: the login in use, or the tool's own."""
    e = picker.asked(root, msg.get("tell"))
    if e is None:
        return False
    at = at or datetime.now(UTC)
    accounts = store.load(root)["accounts"]
    label = str(msg.get("account") or "").lower()
    if msg.get("key"):
        used = next((a for a in accounts if (a.get("source") or {}).get("key") == msg["key"]), None)
    elif label:
        used = next((a for a in accounts if a["label"][:64].lower() == label), None)
    elif e.get("own"):
        used = next((a for a in accounts if a["id"] == e.get("source")), None)
    else:
        used = _own_login(root, msg.get("agent"), at)
    return picker.began(root, msg, used, at)


def _own_login(root: Path, tool: object, at: datetime) -> dict | None:
    """The account a helper tool's own login is, when the core could not open the one the answer named: the
    subscription in use, if it is of the tool's provider."""
    found = switching.last_found(root, at)
    if found is None:
        try:
            found = cswap.read(timeout=BEGAN_READ_SECONDS)
        except cswap.ReaderError:
            return None
    here = _in_use(root, found)
    try:
        from orch import adapters

        provider = adapters.providers([str(tool)], root).get(str(tool))
    except Exception:  # noqa: BLE001 - unknown tool: no account named
        return None
    return here if here and provider and here.get("provider") == provider else None


def _in_use(root: Path, found) -> dict | None:
    """The subscription account the computer is signed in to now (the switcher's active row), if Usage knows it."""
    key = next((x.key for x in found or [] if x.active), None)
    if key is None:
        return None
    return next((x for x in store.load(root)["accounts"] if (x.get("source") or {}).get("key") == key), None)


_STOP = re.compile(
    r"(?P<acc>.+?): (?P<what>.+?) (?P<pct>[\d.]+)%(?:,)? (?:of|stops at|switches early at) (?P<stop>[\d.]+)%(?P<soon>, (?:reached in under|left near its stop) .*)?"
)
_WIN = {"5 hours": "5-hour", "week": "week"}


def why_words(skipped: list[str] | None, a: dict | None = None) -> str:
    """Why a start went to its account, in one or two short sentences for the Usage page (ORCH-4397): the first
    account in the order it passed over and why, then that this one was next; else that it was first with room."""
    if not skipped:
        return "First in your order, and it had room."
    m = _STOP.fullmatch(skipped[0])
    if m:
        what = _WIN.get(m["what"], m["what"])
        verb = "is close to" if m["soon"] else "reached"
        text = f"{m['acc']} {verb} its {what} stop at {m['stop']}% ({m['pct']}% used)."
    else:
        text = skipped[0].rstrip(".") + "."
        text = text[0].upper() + text[1:]
    nxt = f" {a['label']} is next and had room." if a else ""
    return (text + nxt)[:200]


def _sub_entry(a: dict, c: switching.Candidate) -> dict:
    """One subscription of the answer: its label, the switcher's number now and the stable key (no address)."""
    return {"account": a["label"][:64], "slot": c.use.slot, "key": c.use.key}


def _switch_for(
    root: Path,
    a: dict,
    word: str,
    sub: switching.Candidate,
    before: str | None,
    at: datetime,
    switch,
    clock: _Clock | None = None,
) -> str:
    """Switch to `a` before a start with the same guards as the Usage loop (switching.look): switching on, no
    outside-switch hold waiting for the person, this workspace is the computer's switcher (a follower never
    switches), and one switch at a time under the computer's switch lock, proved by reading the switcher again."""
    if not switching.switching_on(root):
        return f"{a['label']} has room for {word}; switching is off, so the account in use stays."
    if switching.held(root):
        return f"{a['label']} has room for {word}; Usage waits for your answer before it switches again."
    shared = computer.shared_dir(root)
    other = switching.following(root, shared) if shared is not None else None
    if other:
        return (
            f"{a['label']} has room for {word}; {other} switches the accounts, so the account in use stays."
        )
    clock = clock or _Clock()

    def read():  # the read that proves the switch, inside the answer's time
        t = clock.give(SWITCH_SECONDS)
        if t < 1.0:
            raise cswap.ReaderError("no time left")
        return cswap.read(timeout=t)

    try:
        done = switching._switch_once(
            root, shared, switch, sub, before, wait=clock.give(LOCK_SECONDS), read=read
        )
    except store.Refused:
        done = "failed"  # another switch holds the lock (the loop's): a start does not wait for it
    if done == "follow":
        return f"{a['label']} has room for {word}; another workspace switches the accounts now."
    if done != "switched":
        return f"Could not switch to {a['label']}; the account in use stays."
    row = switching._row(f"switched to {a['label']}", a, before, a["label"], f"for {word}", at)
    with store._lock(root):
        memory = switching._read(switching.memory_path(root))
        memory["mine"] = {
            "to": a["id"],
            "at": switching._iso(at),
        }  # Usage's own switch, not another program's
        memory["served"] = {
            "to": a["id"],
            "for": word,
            "at": switching._iso(at),
        }  # the loop keeps it (ORCH-3841)
        memory.pop("would", None)
        switching.switch_worked(memory, a)
        switching.mark_active(memory, sub.use.key)  # the next start's last look knows it (ORCH-3870)
        switching._write(switching.memory_path(root), memory)
        store._append_history(root, [row])
    return f"Switched to {a['label']} for {word}."


ADDON = "usage"  # the name in orch-addon.toml: the core's start holds carry it (startask.hold)
WAITING_KEPT = 50  # tickets kept per wait
ROUTES = ("start", "ask")  # who waits: a helper start (decide) or a skill's or subagent's ask (asking.ask)


# what of a start's question decides whether it has room: kept with its wait, so a look can ask it again (settle)
ASKED = ("agent", "agents", "providers", "model", "model_up", "chosen")


def _routes(entry: dict) -> dict:
    """{route: {"why", "until", "tickets"}} of the routes that wait for this kind of work; {} for an entry from
    before routes were kept, which room on any route clears, as it did then."""
    r = entry.get("routes")
    if not isinstance(r, dict):
        return {}
    return {k: v for k, v in r.items() if k in ROUTES and isinstance(v, dict)}


def _shown(routes: dict, since: str) -> dict:
    """What Home and the page show for the kind: the reason and end of the route that waits longest, and the
    tickets of every route that still waits."""
    first = max(routes.values(), key=lambda v: str(v.get("until") or "9999"))
    tickets: list[str] = []
    for k in ROUTES:
        for t in (routes.get(k) or {}).get("tickets") or []:
            if t not in tickets:
                tickets.append(t)
    return {
        "since": since,
        "why": first["why"],
        "until": first.get("until"),
        "tickets": tickets[-WAITING_KEPT:],
        "routes": {k: routes[k] for k in ROUTES if k in routes},
    }


def _starts_anyway(req: dict) -> bool:
    """A person's own start: the core goes on with the note "Started anyway" and holds nothing (the core's one
    person check, runs._ask_addons), so the ticket is not one that waits. An automatic start is held."""
    from orch import brake  # the core, imported when used (Usage starts fast)

    by = req.get("by")
    return isinstance(by, str) and brake.is_person(by)


def _hold(
    root: Path,
    kind: str,
    req: dict,
    why: str,
    until: str | None,
    at: datetime,
    route: str = "start",
    recheck: bool = False,
) -> None:
    """`recheck`: `until` is only when to ask again, not when there is room, so its passing ends nothing (settle)."""
    entry: dict = {"why": why[:200], "until": until}
    if recheck or (until and store.to_time(until) <= at):
        entry["recheck"] = True
    if route == "start":
        entry["asked"] = {k: req[k] for k in ASKED if k in req}
    with store._lock(root):
        data = held(root)
        cur = data.get(kind)
        first = cur is None
        routes = _routes(cur) if cur else {}
        mine = routes.get(route) or {}
        tickets = list(mine.get("tickets", []))
        tid = req.get("ticket")
        if isinstance(tid, str) and _starts_anyway(req):
            tickets = [t for t in tickets if t != tid]  # ORCH-5370: its helper works, so it does not wait
        elif isinstance(tid, str) and tid not in tickets:
            tickets.append(tid)
        if route == "start" and isinstance(tid, str) and not _starts_anyway(req):
            path = computer.local_dir(root) / ASKING
            switching._write(path, {**switching._read(path), tid: {"kind": kind, "asked": entry["asked"]}})
        routes[route] = {**entry, "tickets": tickets[-WAITING_KEPT:]}
        data[kind] = _shown(routes, cur.get("since") if cur else switching._iso(at))
        switching._write(_held_path(root), data)
        if first:  # one warning per kind of work, not one per ticket or per try
            row = {
                "at": switching._iso(at),
                "who": store.USAGE,
                "what": f"warning: work for {store.KIND_WORDS[kind]} waits",
                "account": None,
                "label": "Usage",
                "before": None,
                "after": None,
                "why": why[:200],
            }
            store._append_history(root, [row])


def _room_again(root: Path, kind: str, at: datetime, route: str = "start", seen: dict | None = None) -> None:
    """Room for this kind of work on one route. The warning goes only when nothing waits any more: a credit
    skill or subagent that gets room does not clear a helper start that still waits for a full subscription
    (stage 2 test), and the other way round. What still shows is the route that still waits.
    `seen`: the wait a look judged; one written since then stays."""
    if kind not in held(root):
        return
    with store._lock(root):
        data = held(root)
        cur = data.get(kind)
        if cur is None:
            return
        routes = _routes(cur)
        if routes and route not in routes:
            return  # this route was not waiting: the warning stays as it is
        if seen is not None and (routes.get(route) if routes else cur) != seen:
            return
        routes.pop(route, None)
        if routes:
            data[kind] = _shown(routes, cur.get("since") or switching._iso(at))
            switching._write(_held_path(root), data)
            return
        data.pop(kind)
        switching._write(_held_path(root), data)
        row = {
            "at": switching._iso(at),
            "who": store.USAGE,
            "what": f"room again for {store.KIND_WORDS[kind]}",
            "account": None,
            "label": "Usage",
            "before": None,
            "after": None,
        }
        store._append_history(root, [row])


def settle(root: Path, at: datetime) -> None:
    """Every look (30 s): end the waits that are over, though nobody asks again (ORCH-4909: a subagent that gave up,
    a ticket closed while it waited). Over = its time has passed, or the same question has room now."""
    for kind, entry in held(root).items():
        for name, wait in (_routes(entry) or {"start": entry}).items():
            if _over(root, kind, name, wait, at):
                _room_again(root, kind, at, name, seen=wait)
    _lift_waits(root, at)


def _lift_waits(root: Path, at: datetime) -> None:
    """ORCH-6729: a ticket held until a full account's reset goes on as soon as its own start would find room.
    Only the warning went before, and the ticket stood still until the day it named. Its place in line starts it;
    the start asks again. Each ticket is asked about with its own tool and model: room for another ticket of the
    same kind of work says nothing about this one. A hold from before the questions were kept goes on when no kind
    of work lists it any more. The tickets are read first: a start writes its hold here before its ticket waits."""
    from orch import startask

    waits = [t for t, name, _ in startask.held(root, {ADDON}) if name == ADDON]
    waits = [t for t in waits if (t.get("waiting_on") or {}).get("kind") == "time"]
    path = computer.local_dir(root) / ASKING
    asking = switching._read(path)
    if asking and not waits:
        with store._lock(root):  # nothing is held: forget old questions, but not one a start wrote just now
            now = switching._read(path)
            switching._write(path, {k: v for k, v in now.items() if asking.get(k) != v})
    if not waits:
        return
    still = [(_routes(e) or {"start": e}).get("start") or {} for e in held(root).values()]
    lists = [w.get("tickets") or [] for w in still]
    cut = any(len(x) >= WAITING_KEPT for x in lists)  # a ticket missing in a cut list may still wait
    room: dict[str, bool] = {}  # one look per question, however many tickets ask the same
    for t in waits:
        own = asking.get(t["id"])
        if isinstance(own, dict) and own.get("kind") in store.KINDS and isinstance(own.get("asked"), dict):
            key = json.dumps(own, sort_keys=True)
            if key not in room:
                room[key] = decide(root, own["asked"], at, probe=own["kind"])["go"]
            go = room[key]
        else:
            go = not cut and not any(t["id"] in x for x in lists)
        if go:
            startask.lift(root, t["id"], ADDON, "an account has room again")


def _over(root: Path, kind: str, name: str, wait: dict, at: datetime) -> bool:
    from . import asking  # it reads this module

    with contextlib.suppress(TypeError, ValueError):  # no time, or one edited by hand: only room ends it
        if not wait.get("recheck") and store.to_time(wait.get("until")) <= at:
            return True
    asked = wait.get("asked")
    if name == "start" and isinstance(asked, dict):
        return decide(root, asked, at, probe=kind)["go"]
    return asking.ask(root, kind, at=at, probe=True)["go"]  # also a start's wait from before `asked` was kept


def needs_rows(root: Path) -> list[dict]:
    """One row per kind of work that waits (contracts/needs.schema.json), for Home and the phone."""
    out = []
    for kind, h in sorted(held(root).items(), key=lambda kv: store.KINDS.index(kv[0])):
        n = len(h.get("tickets") or [])
        title = f"No room for {store.KIND_WORDS[kind]}"
        text = str(h.get("why") or "").removeprefix(title + ": ")  # the title says it already
        text += f" {n} ticket{'s' if n != 1 else ''} wait{'s' if n == 1 else ''}." if n else ""
        text += " Raise a stop or limit, or allow another account for it on the Usage page."
        out.append(
            {
                "id": f"usage:no-room-{kind}",
                "source": "usage",
                "kind": "usage:no-room",
                "ticket": None,
                "title": title,
                "text": text.strip()[:500],
                "tone": "warn",
                "since": h.get("since") or store.now(),
            }
        )
    return out

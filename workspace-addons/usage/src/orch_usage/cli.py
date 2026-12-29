"""orch usage list|needs|seen|history|limit|period|order|on|off|end|left|spent|for|model|together|add|remove|restore|ask|
share|pick|switching|pace|manager|act|run|start|stop|status|before-start|gateway|gateway-policy|check
(store: store.py; readers: readers/; early switching: switching.py; background process: service.py)."""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sys
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import (
    apikey,
    batch,
    gateway,
    left,
    near,
    others,
    page,
    picker,
    routing,
    signedin,
    store,
    switching,
    when,
)
from . import share as share_mod
from .readers import cswap
from .store import PERIOD_WORDS, Refused

try:  # the core's refusal (e.g. its secret check on a card's words, ORCH-3055); the service runs without it
    from orch.errors import Refused as CoreRefused
except ImportError:  # pragma: no cover
    CoreRefused = Refused

SAVED = "Saved. It is in the history (orch usage history)."
NO_SWITCHER = (
    "The account switcher is not installed: Usage shows the accounts it knows and warns, but does not switch."
)


def _root(start: str) -> Path:
    p = Path(start).absolute()
    for q in (p, *p.parents):
        if (q / ".orch").is_dir():
            return q
    raise Refused("No orch workspace here. Run orch init first, or go to your workspace folder.")


def _helper_run() -> bool:
    """Is this command run by a helper (inside an orch run or a helper tool), whatever --by says?"""
    if os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT"):
        return True
    try:
        from orch import tickets

        return bool(tickets.agent_tool())
    except Exception:  # noqa: BLE001 - no core to ask: the environment said no
        return False


def _actor(explicit: str | None) -> str:
    if explicit is not None and (explicit.startswith("-") or explicit.partition(":")[2].startswith("-")):
        # `--by --json` or `--by=-x`: an option where a name belongs, never a name (ORCH-3870)
        raise Refused(
            "--by needs a name after it, such as human:anna or agent:<tool>; it cannot start with '-'."
        )
    if explicit:
        if not store.valid_actor(explicit) or explicit == store.USAGE:
            raise Refused(f"'{explicit}' is not a valid name. Use agent:<tool> or human:<name>.")
        return explicit
    inside_run = os.environ.get("ORCH_RUN") or os.environ.get("ORCH_AGENT")
    try:
        from orch import tickets

        tool = tickets.agent_tool()
    except Exception:  # noqa: BLE001 - no core to ask: fall back to the environment
        tool = None
    if inside_run or tool:
        name = re.sub(r"[^A-Za-z0-9_.@-]", "_", os.environ.get("ORCH_AGENT") or tool or "helper")[:64]
        return f"agent:{name or 'helper'}"
    try:
        import getpass

        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    return store.login_actor(user)


# ---------------------------------------------------------------- input words


def parse_value(text: str) -> tuple[float | None, str | None]:
    """'90', '90%', '$100', '100$', 'none' -> (value, unit or None). Any positive number."""
    t = (text or "").strip().replace(" ", "")
    if t.lower() in ("none", "off", "no"):
        return None, None
    unit = None
    if t.endswith("%"):
        unit, t = "%", t[:-1]
    elif t.startswith("$"):
        unit, t = "$", t[1:]
    elif t.endswith("$"):
        unit, t = "$", t[:-1]
    try:
        v = float(t)
    except ValueError:
        raise Refused(
            f"'{text}' is not a number. Write a stop like 90%, a limit like $100, or none."
        ) from None
    if not (v > 0 and math.isfinite(v)):
        raise Refused("Write a number above 0. To take a stop or limit away, write none.")
    return (int(v) if v.is_integer() else round(v, 4)), unit


def parse_money(text: str, *, allow_none: bool = True) -> float | None:
    """'$74', '74', '74.50', '0' -> dollars; 'none' -> None (take the amount away). Never a percent."""
    t = (text or "").strip().replace(" ", "").replace(",", "")
    if allow_none and t.lower() in ("none", "unset", "no"):
        return None
    if t.endswith("%"):
        raise Refused("An API credit counts in dollars, like $74, not in %.")
    t = t.removeprefix("$").removesuffix("$")
    try:
        v = float(t)
    except ValueError:
        raise Refused(f"'{text}' is not an amount. Write it like $74 or 0.") from None
    if not (math.isfinite(v) and v >= 0):
        raise Refused("An amount is a number of dollars, 0 or more.")
    return int(v) if v.is_integer() else round(v, 6)


def find_credit(accounts: list[dict], ref: str, provider: str | None = None) -> dict:
    """An API credit or helper tool by its label, id or the name its credit skill uses (`main`, `key-1`)."""
    money = [a for a in accounts if a["type"] in store.MONEY_TYPES]
    if provider:
        money = [a for a in money if a.get("provider") == provider.strip().lower()]
    try:
        return store.find(money, ref)
    except Refused:
        hits = [a for a in money if (ref or "").strip() in store.credit_names(a)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise Refused(
                f"More than one credit uses the name '{ref}'. Add --provider, or use its label from orch usage list."
            ) from None
        raise


_PERIOD_IN = {
    "5h": "5h",
    "5hours": "5h",
    "5-hours": "5h",
    "five-hours": "5h",
    "week": "week",
    "weekly": "week",
    "7d": "week",
    "month": "month",
    "monthly": "month",
    "until": "until",
    "date": "until",
}


def parse_period(text: str | None) -> str | None:
    if text is None:
        return None
    p = _PERIOD_IN.get(text.strip().lower().replace(" ", ""))
    if not p:
        raise Refused(f"'{text}' is not a period. Use 5h, week, month or until.")
    return p


# ---------------------------------------------------------------- share words (ORCH-657)

_KIND_IN = {
    "lead": "lead",
    "leads": "lead",
    "code": "code",
    "coding": "code",
    "review": "reviews",
    "reviews": "reviews",
    "challenge": "reviews",
    "challenges": "reviews",
    "build": "builds",
    "builds": "builds",
    "script": "scripts",
    "scripts": "scripts",
    "helper": "helpers",
    "helpers": "helpers",
}
_AHEAD_IN = {
    "api": "api",
    "credit": "api",
    "api-credit": "api",
    "apicredit": "api",
    "tool": "tool",
    "helper-tool": "tool",
    "both": "both",
    "api-then-tool": "both",
    "none": "none",
    "no": "none",
    "subscriptions": "none",
    "subscription": "none",
    "stay": "none",
}


def parse_pct(text: str) -> int:
    t = (text or "").strip().replace(" ", "").rstrip("%")
    if not t.isdigit() or not share_mod.MIN_PCT <= int(t) <= share_mod.MAX_PCT:
        raise Refused(f"'{text}' is not a percent of the week. Write a whole number from 10 to 100, like 70.")
    return int(t)


def parse_day(text: str) -> str:
    t = (text or "").strip().lower()
    hits = [d for d in share_mod.DAYS if len(t) >= 2 and d.startswith(t)]
    if len(hits) != 1:
        raise Refused(f"'{text}' is not a weekday. Write it like wed or wednesday.")
    return hits[0]


def parse_kinds(text: str) -> list[str]:
    t = (text or "").strip().lower()
    if t in ("none", "nothing", "no", ""):
        return []
    out = []
    for w in re.split(r"[,\s]+|\band\b", t):
        if not w:
            continue
        k = _KIND_IN.get(w)
        if not k:
            raise Refused(f"'{w}' is not a kind of work. Use " + ", ".join(store.KINDS) + ", or none.")
        if k not in out:
            out.append(k)
    return out


def parse_one_in(text: str) -> int:
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    if t in ("none", "no", "0", "never"):
        return 0
    if t in ("all", "1", "every", "1 in 1", "one in 1"):
        return 1
    m = re.fullmatch(r"(?:(?:1|one) in )?(\d{1,2})", t)
    if not m or not 2 <= int(m.group(1)) <= share_mod.MAX_ONE_IN:
        raise Refused(
            f"'{text}' is not a share of Code tickets. Write 'one in 4' (2 to {share_mod.MAX_ONE_IN}), all or none."
        )
    return int(m.group(1))


def parse_ahead(text: str) -> str:
    a = _AHEAD_IN.get((text or "").strip().lower().replace(" ", "-"))
    if not a:
        raise Refused(
            f"'{text}' is not a choice. Use api, tool (the helper tool), both (API credit, then the helper tool) or none."
        )
    return a


def parse_dollars(text: str) -> float:
    t = (text or "").strip().replace(" ", "").lower()
    if t in ("none", "no", "0", "$0"):
        return 0
    t = t.removeprefix("$").removesuffix("$")
    try:
        v = float(t)
    except ValueError:
        raise Refused(f"'{text}' is not an amount. Write dollars a day like 10 or $10.") from None
    if not (math.isfinite(v) and 0 <= v <= share_mod.MAX_DOLLARS):
        raise Refused(f"Dollars a day are from 0 to {share_mod.MAX_DOLLARS}.")
    return int(v) if v.is_integer() else round(v, 2)


def _share_cmd(args, root: Path) -> int:
    changes: dict = {}
    if args.week is not None:
        changes["week_pct"] = parse_pct(args.week)
    if args.day is not None:
        changes["by_day"] = parse_day(args.day)
    if args.api is not None:
        changes["api_for"] = parse_kinds(args.api)
    if args.tool is not None:
        changes["tool_one_in"] = parse_one_in(args.tool)
    if args.ahead is not None:
        changes["when_ahead"] = parse_ahead(args.ahead)
    if args.dollars is not None:
        changes["day_dollars"] = parse_dollars(args.dollars)
    preset = args.preset.strip().lower() if args.preset else None
    if args.clear and (changes or preset or args.order):
        raise Refused("--clear removes the share; it does not go with other changes.")
    changed = False
    names = [n.strip() for n in (args.order or "").split(",") if n.strip()]
    if names:  # check the order before anything is saved, so a refused command changes nothing
        gather(root)
        known = store.load(root)["accounts"]
        ids = [store.find(known, n)["id"] for n in names]
        if len(set(ids)) != len(ids):
            raise Refused("An account is named twice in --order. Name each one once.")
    if changes or preset or args.clear:
        who = _actor(args.by)
        changed = share_mod.apply(root, who, changes, preset=preset, clear=args.clear)["changed"]
    if names:
        who = _actor(args.by)
        with store.change(root) as (accounts, rows):
            picked = [store.find(accounts, i) for i in ids]
            for place, a in enumerate(picked, 1):
                store.set_order(accounts, a, rows, who, place)
            changed = changed or bool(rows)
    view = share_mod.view(root, gather(root)["accounts"])
    view["changed"] = changed
    did = bool(changes or preset or args.clear or args.order)
    nxt = (
        (SAVED if changed else "Already like that. Nothing changed.")
        if did
        else (
            "Change it: orch usage share --preset even|save|sub, or --week 70 --day wed --api reviews,scripts "
            "--tool 'one in 4' --ahead api --dollars 10"
        )
    )
    view["next"] = nxt
    lines = [view["sentence"], *view["counts"], *[f"Warning: {w}" for w in view["warnings"]]]
    if view["preset"]:
        lines.insert(0, f"Ready-made spread: {share_mod.PRESETS[view['preset']]['name']}.")
    lines.append(nxt)
    return _emit(args, view, "\n".join(lines))


def parse_resets_day(text: str) -> str:
    """YYYY-MM-DD, past or future: the start of that day, this computer's time, as UTC."""
    t = (text or "").strip()
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", t):
        raise Refused(f"'{text}' is not a day. Write it like 2026-11-17.")
    try:
        d = datetime.strptime(t, "%Y-%m-%d").astimezone()
    except ValueError:
        raise Refused(f"'{text}' is not a day. Write it like 2026-11-17.") from None
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- reading use


def _period_start(period: str, lim: dict, at: datetime) -> str | None:
    if period == "month":
        return store.utc_text(store.month_window(lim, at)[0])
    if period == "week":
        return (at - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return lim.get("since")


def declared(root: Path) -> list[dict]:
    """The API credits skills and add-ons declare (orch core reader, ORCH-625). Empty when this orch has no reader
    or it fails: a declaration never breaks the list. Only labels, providers, names and paths come back; the
    reader never resolves a key."""
    try:
        from orch import apicredits
    except ImportError:
        return []
    try:
        return apicredits.declared(root)["credits"]
    except Exception:  # noqa: BLE001 - a broken skill folder must not take the Usage list down
        return []


PREPARE_DEFAULT_LIMIT = 30  # = orch.config.DEFAULT_PREPARE_DAILY_LIMIT (this add-on does not import orch)


def prepare_use(root: Path, now: float | None = None) -> dict:
    """Preparing tickets on Save (ORCH-741): {"on", "used" in the last 24 hours, "limit" per day}. Read from
    the files orch core writes (.orch/config.toml [workflow], .orch/run/prepare-starts.json)."""
    import time
    import tomllib

    now = time.time() if now is None else now
    try:
        wf = tomllib.loads((root / ".orch" / "config.toml").read_text(encoding="utf-8-sig")).get(
            "workflow", {}
        )
    except (OSError, ValueError):
        wf = {}
    wf = wf if isinstance(wf, dict) else {}
    lim = wf.get("prepare_daily_limit")
    ok = isinstance(lim, int) and not isinstance(lim, bool) and 0 <= lim <= 1000
    try:
        starts = json.loads((root / ".orch" / "run" / "prepare-starts.json").read_text(encoding="utf-8"))
        starts = starts.get("starts") if isinstance(starts, dict) else []
    except (OSError, ValueError):
        starts = []
    day = sorted(x for x in starts or [] if isinstance(x, (int, float)) and 0 <= now - x < 24 * 3600)
    limit = lim if ok else PREPARE_DEFAULT_LIMIT
    out = {"on": wf.get("prepare_on_save", True) is True, "used": len(day), "limit": limit}
    if limit and len(day) >= limit:
        # full: the next ticket can be prepared once enough of these are older than a day (ORCH-811)
        out["free_at"] = datetime.fromtimestamp(day[len(day) - limit] + 24 * 3600, UTC).isoformat(
            timespec="seconds"
        )
    return out


def prepare_text(p: dict) -> str:
    if not p["on"]:
        return "Preparing tickets on Save: off (Settings)"
    return f"Preparing tickets on Save: {p['used']} of {p['limit']} in the last 24 hours"


def _now() -> datetime:
    """The clock (a test sets a fixed one)."""
    return datetime.now(UTC)


def _ender(root: Path):
    tz = when.zone(root)
    return lambda ends: when.words(ends, tz)


def gather(root: Path, recent: bool = False) -> dict:
    """Sync what the readers see, let ended rules fall back, and return accounts with their use. recent: take the
    Usage loop's last look when it is fresh (Settings, ORCH-4397), so no switcher runs while a page loads."""
    from . import computer

    warnings: list[str] = []
    found = switching.last_found(root, _now()) if recent else None
    try:
        found = found if found is not None else cswap.read(routing.READ_SECONDS if recent else cswap.TIMEOUT)
    except cswap.ReaderError as e:
        warnings.append(str(e))
    if found is None and not warnings:
        warnings.append(NO_SWITCHER)
    gateway.from_admin(root)  # ORCH-4377: a gateway the relay admin shares with this workspace, or took back
    at = _now()
    apikey.from_admin(root)  # ORCH-4315: a key the relay admin gives this workspace becomes a credit
    with store.change(root) as (accounts, rows):
        store.expire(accounts, rows, at, say=_ender(root))
        if found:
            store.sync_found(accounts, rows, found, provider="anthropic", reader="cswap")
        store.sync_declared(accounts, rows, declared(root))
    d = store.load(root)
    by_key = {f.key: f for f in (found or [])}
    out = []
    for a in d["accounts"]:
        row = {k: v for k, v in a.items() if k != "source"}
        row["reader"] = a.get("source", {}).get("reader", "none")
        row["skill"] = page.skill_name(
            a.get("source", {}).get("skill")
        )  # the declaring skill's name, never a key
        use: dict = {}
        src = a.get("source", {})
        if a["type"] == "subscription":
            f = by_key.get(src.get("key"))
            if f:
                row["active"] = f.active
                if f.full and a["label"] == f.label:
                    row["full"] = f.full  # the whole name of a shortened one, for the hover
                if f.disabled:
                    row["held_out"] = True  # turned off in the account switcher: it takes no work (ORCH-4918)
                use = {name: asdict(w) for name, w in f.windows.items()}
                row["model_use"] = {m: asdict(w) for m, w in f.models.items()}  # ORCH-4397: per model week
                row["fetched_at"] = f.fetched_at
            else:
                row["active"] = False
                row["missing"] = found is not None
        else:
            for lim in a["rule"]["limits"] or [{"period": "month"}]:
                c = left.credit_use(root, a, _period_start(lim["period"], lim, at))
                use[lim["period"]] = asdict(c)
            row["credit"] = left.view(root, a, at)
        row["use"] = use
        out.append(row)
    if d["unreadable"]:
        warnings.append(
            f"{d['unreadable']} account(s) in the Usage folder could not be read and are skipped."
        )
    together = []
    for t in d["together"]:
        lim = t["limit"]
        spent = routing.together_spent(d["accounts"], t, at, root)
        row = {
            "provider": t["provider"],
            "label": store.together_label(t["provider"]),
            "limit": lim,
            "spent": spent,
        }
        if lim["period"] == "month":
            row["resets_at"] = store.utc_text(store.month_window(lim, at)[1])
        row["accounts"] = [a["label"] for a in store.money_accounts(d["accounts"], t["provider"])]
        together.append(row)
    starts = routing.next_start(
        root, found, at
    )  # ORCH-4911: one account per helper: where the next one starts
    warn = near.look(out, root, starts, computer.work_moves(root), at)
    mem = switching._read(switching.memory_path(root))  # what the loop's last look found (ORCH-620)
    kept = [w for w in mem.get("alerts") or [] if isinstance(w, str)]
    if found is None:  # ORCH-4917: without the numbers nobody knows that every account is at its limit
        kept = [w for w in kept if w != switching.ALL_AT_LIMIT_ALERT]
    warnings += kept
    return {
        "accounts": out,
        "together": together,
        "switcher": cswap.command() is not None,
        # the line below says the same with the time: never two warnings for one thing (ORCH-4918)
        "warnings": [
            w for w in warnings if not (warn and warn.all_full and w == switching.ALL_AT_LIMIT_ALERT)
        ],
        # one line when an account is past 80% of a limit, with the fix; the Usage page shows the same words
        "near": near.line(warn),
        "near_fix": warn.button if warn else None,
        "starts": starts,
        "prepare": prepare_use(root),
    }


# ---------------------------------------------------------------- output


def _local(at: str, root: Path | None = None) -> str:
    """A stored UTC time in the workspace's zone (this computer's without a root) with the zone, minutes only."""
    return store.local_text(at, when.zone(root) if root is not None else None)


def _rule_text(rule: dict, tz=None, subscription: bool = False) -> str:
    text = store.limits_words(rule, subscription, tz)
    text += f", for {store.kinds_text(rule.get('for') or [])}"
    if rule.get("model"):
        text += f", {store.MODEL_WORDS[rule['model']]}"
    if rule.get("ends"):
        text += f" (ends {when.words(rule['ends'], tz)})"
    return text


def _used_words(used) -> str:
    # whole percents, and 99.6 is not yet "100% used"
    return "not read yet" if used is None else f"{int(used)}% used"


def _stop_words(r: dict) -> str:
    """One row of `orch usage stops` in the page's words: 'stops at 40%', 'stops at 90% (default)' or 'no stop'."""
    if r.get("stop") is not None:
        return f"stops at {store.fmt_value(r['stop'], '%')}"
    if r.get("default_stop") is not None:
        return f"stops at {store.fmt_value(r['default_stop'], '%')} (default)"
    return "no stop"


def _use_text(row: dict) -> str:
    bits = []
    for name, u in row["use"].items():
        word = PERIOD_WORDS.get(name, name)
        if "pct" in u:
            if u["pct"] is not None:
                bits.append(f"{word} {u['pct']:g}% used")
        elif u.get("spent") is not None:
            bits.append(
                f"{word} ${u['spent']:g} spent"
                + (" (estimated)" if u.get("estimated") else "")
                + (f", {u['note']}" if u.get("note") else "")
            )
        elif u.get("note"):
            bits.append(u["note"])
    return "; ".join(bits)


def _propose_cmd(args, root: Path) -> int:
    """A rule the person said is applied at once, with one line and Undo (sentence.py, ORCH-4904)."""
    from . import sentence

    if args.dry_run:
        view = sentence.preview(root, [sentence.parse_change(c) for c in args.change])
        lines = [f"Now: {x}" for x in view["now"]] + [f"After: {x}" for x in view["after"]]
        return _emit(args, view, "\n".join(lines))
    ticket = args.ticket or os.environ.get("ORCH_TICKET") or None  # Chat or none: the Usage rules ticket
    out = sentence.propose(root, args.said, args.change, _actor(args.by), ticket)
    lines = [f"Now: {x}" for x in out["now"]] + [f"After: {x}" for x in out["after"]]
    text = (
        "\n".join(lines) + "\nApplied. The person can undo it on Review under Answered. Say so in one line."
    )
    return _emit(args, out, text)


def others_text(o: dict) -> str:
    """One shown-only subscription (ORCH-4398) for `orch usage list`."""
    head = f"- {o['label']} (shown only, not used for helper starts)"
    if o["status"] != "ok":
        return f"{head}: not readable. {o.get('note') or ''}".rstrip()
    bits = [
        f"{PERIOD_WORDS.get(k, k)} {u['pct']:g}% used"
        for k, u in o["use"].items()
        if u.get("pct") is not None
    ]
    when_ = f", as of {_local(o['fetched_at'])}" if o.get("fetched_at") else ""
    note = f" {o['note']}" if o.get("note") else ""
    return f"{head}: {', '.join(bits) or 'no use read'}{when_}.{note}"


def _show_cmd(args, root: Path) -> int:
    """`orch usage show <tool>|copilot on|off`: list that subscription's use on the Usage page, or stop."""
    if args.state not in ("on", "off"):
        raise Refused(f"'{args.state}' is not on or off. Write: orch usage show {args.name} on, or off.")
    on = args.state == "on"
    changed = others.set_shown(root, args.name, on, _actor(args.by))
    label = others.readers()[args.name]["label"]
    row = others.read_one(args.name) if on else None
    text = (
        f"{label} is shown on the Usage page now (read only; helpers never start on it)."
        if on
        else f"{label} is no longer shown."
    )
    if row:
        text += "\n" + others_text(row)
    return _emit(args, {"name": args.name, "shown": on, "changed": changed, "row": row}, text)


def _emit(args, data: dict, text: str) -> int:
    print(json.dumps(data, ensure_ascii=False) if args.json else text)
    return 0


def _fail(args, msg: str) -> int:
    if args.json:
        print(json.dumps({"error": msg}, ensure_ascii=False))
    else:
        print(f"Refused: {msg}", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- commands


def _pick_cmd(args, root: Path) -> int:
    """One helper start: which tool, account and model, and why; or wait, with the reason and until when."""
    from . import sources

    kind = (args.kind or "helpers").strip().lower()
    if kind not in store.KINDS:
        raise Refused(f"'{args.kind}' is not a kind of work. Use {', '.join(store.KINDS)}.")
    request = {"start": args.start, "ticket": args.ticket, "kind": kind, "model": args.model}
    p = sources.pick(root, request)
    if args.json:
        print(json.dumps(p.to_dict(), ensure_ascii=False))
    else:
        line = p.why[:1].upper() + p.why[1:]
        if p.wait and p.until:
            line += f" Tries again at {_local(p.until, root)}."
        print(line)
    return 3 if p.wait else 0


def _start_state_cmd(args, root: Path) -> int:
    """The starter tells Usage what became of a picked start: started, failed (money back) or finished."""
    spent = None
    if args.cmd == "finished" and args.spent not in (None, "", "unknown"):
        try:
            spent = float(str(args.spent).lstrip("$"))
        except ValueError:
            spent = math.nan
        if not math.isfinite(spent) or spent < 0:
            raise Refused(f"'{args.spent}' is not an amount of dollars. Use a number like 1.20 or unknown.")
    fn = {"started": picker.started, "failed": picker.failed}.get(args.cmd)
    ok = fn(root, args.start) if fn else picker.finished(root, args.start, spent)
    text = "Saved." if ok else "Nothing changed: Usage has no open start with that id."
    if args.json:
        print(json.dumps({"ok": ok, "start": args.start, "state": args.cmd}, ensure_ascii=False))
    else:
        print(text)
    return 0


def run(args) -> int:
    root = _root(args.dir)
    cmd = args.cmd
    if cmd == "list":
        data = gather(root)
        data["others"] = others.read_all(root)  # shown only, never a start's account (ORCH-4398)
        data["signed_in"] = signedin.row(root, data["accounts"])  # ORCH-4729: shown only too
        if args.json:
            print(json.dumps(data, ensure_ascii=False))
            return 0
        lines = []
        gone = [r["label"] for r in data["accounts"] if r.get("removed")]
        for r in data["accounts"]:
            if r.get("removed"):
                continue
            state = "on" if r["on"] else "off"
            if r.get("active"):
                state += ", in use"
            if r.get("credit_ends"):
                ended = store.to_time(r["credit_ends"]) <= datetime.now(UTC)
                state += f", {'ended' if ended else 'ends'} {_local(r['credit_ends'], root)}"
            lines.append(
                f"{r['order']}. {r['label']} ({state}): {_rule_text(r['rule'], when.zone(root), r['type'] == 'subscription')}"
            )
            credit = left.text(r["credit"], when.zone(root)) if r.get("credit") else ""
            use = (
                _use_text(r) if r["rule"]["limits"] or not credit else ""
            )  # no limit: the credit line says it
            if use:
                lines.append(f"   {use}")
            if credit:
                lines.append(f"   {credit}")
            key = apikey.status(root, r)
            if key:
                lines.append(f"   {key}")
        mine = data["signed_in"]
        if mine:  # ORCH-4729: no switcher, but the helper tool is signed in to an account
            lines.append(signedin.text(mine))
        if not lines:
            lines = ["No accounts yet."]
        elif store.computer_wide(root):  # ORCH-2746: say which accounts are whose
            lines.append(
                "Subscriptions are shared by every workspace on this computer; API credits and helper tools "
                "added here belong to this workspace."
            )
        if gone:
            lines.append(f"Removed: {', '.join(gone)} (bring one back: orch usage restore <name>)")
        for t in data["together"]:
            lim = t["limit"]
            spent = f"${t['spent']:g} spent, " if t["spent"] is not None else ""
            lines.append(
                f"{t['label']} ({', '.join(t['accounts']) or 'none listed'}): {spent}limit "
                f"{store.fmt_value(lim['value'], '$')} per {PERIOD_WORDS[lim['period']]}"
            )
        lines += [others_text(o) for o in data["others"]]
        lines.append(prepare_text(data["prepare"]))
        if data["near"]:
            lines.append(f"Warning: {data['near']}")
        lines += [f"Warning: {w}" for w in data["warnings"]]
        todo = switching.failed_help(data["warnings"])
        lines += [todo] if todo else []
        lines.append(
            "Next: orch usage limit <account> <number>  (or for / period / order / on / off / end / left)"
        )
        print("\n".join(lines))
        return 0
    if cmd == "show":
        return _show_cmd(args, root)
    if cmd in ("follow", "take-over"):
        return _switcher_cmd(args, root)
    if cmd == "setup-check":  # ORCH-4729: this add-on's row in `orch doctor workspace`
        r = signedin.setup_row(root)
        return _emit(args, r, r["fact"])
    if cmd == "stops":  # ORCH-4397: Settings > Your helper, Subscriptions
        view = page.stops(gather(root, recent=True), root)
        if args.json:
            print(json.dumps(view, ensure_ascii=False))
            return 0
        for a in view["accounts"]:
            print(
                f"{a['label']}: "
                + ", ".join(
                    f"{r['label']} {_used_words(r['used'])}, {_stop_words(r)}" for r in a.get("rows", [])
                )
                if a.get("rows")
                else f"{a['label']}: {a['type']}"
            )
        print("Next: orch usage limit <account> 90% --period week  (none takes a stop away)")
        return 0
    if cmd == "history":
        only = None  # one account: its own newest lines, not its share of the newest lines of all
        if args.account and args.account.strip().lower() in (share_mod.ACCOUNT, share_mod.LABEL.lower()):
            only = share_mod.ACCOUNT
        elif args.account:
            only = store.find(store.load(root)["accounts"], args.account)["id"]
        rows = store.history(root, only)
        if args.json:
            print(json.dumps({"history": rows}, ensure_ascii=False))
            return 0
        from . import computer

        here = computer.label(root)
        out = [
            f"{_local(r.get('at', ''), root)}  {store.history_words(r)}"
            + (f" ({r['why']})" if r.get("why") else "")
            + f"  (by {str(r.get('who', '')).split(':', 1)[-1]}"
            + (f" in {r['workspace']}" if r.get("workspace") and r["workspace"] != here else "")
            + ")"
            for r in rows
        ] or ["No changes yet."]
        print("\n".join([*out, "Next: orch usage list"]))
        return 0

    if cmd in ("run", "start", "stop", "status", "switching"):
        return _loop_cmd(args, root)
    if cmd == "week":
        return _week(args, root)
    if cmd == "needs":
        rows = switching.needs_rows(root) + routing.needs_rows(root)
        said = [f"{r['title']}: {r['text']}" for r in rows] or ["Nothing needs you here."]
        nxt = "Next: orch usage list" + (
            "  (the accounts, and how to change where each stops)" if rows else ""
        )
        return _emit(args, rows, "\n".join([*said, nxt]))
    if cmd == "propose":
        return _propose_cmd(args, root)
    if cmd == "seen":
        changed = switching.mark_seen(root, _actor(args.by), args.warning, args.since)
        return _emit(
            args,
            {"warning": args.warning, "changed": changed},
            "Hidden until it comes back." if changed else "Already hidden until it comes back.",
        )
    if cmd == "share":
        return _share_cmd(args, root)
    if cmd == "pick":
        return _pick_cmd(args, root)
    if cmd in ("started", "failed", "finished"):
        return _start_state_cmd(args, root)

    if cmd == "before-start":  # the core's start question (contracts/before-start.schema.json)
        try:
            req = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            raise Refused("The start question was not JSON.") from None
        if not isinstance(req, dict):
            raise Refused("The start question was not a JSON object.")
        print(json.dumps(routing.decide(root, req), ensure_ascii=False))
        return 0
    if cmd == "start-began":  # the core: a start it asked about has begun (before-start.schema.json)
        try:
            msg = json.loads(sys.stdin.read() or "{}")
        except ValueError:
            raise Refused("The message was not JSON.") from None
        if not isinstance(msg, dict):
            raise Refused("The message was not a JSON object.")
        print(json.dumps({"noted": routing.began(root, msg)}))
        return 0
    if cmd == "ask":  # a credit skill or a helper's own subagent, before it spends (asking.py)
        from . import asking

        known = None
        if args.known is not None:
            if args.known != "-":
                raise Refused("Give the known credits on stdin: --known -")
            if not args.provider:
                raise Refused("Known credits need --provider anthropic or openai.")
            try:
                raw = json.loads(sys.stdin.read() or "[]")
            except ValueError:
                raise Refused("The known credits were not JSON.") from None
            if not isinstance(raw, list) or len(raw) > 10:
                raise Refused("The known credits must be a list of at most 10.")
            known = [store.check_known(k) for k in raw]
        kind = store.parse_kinds([args.kind])
        if not kind or len(kind) != 1:
            raise Refused("Ask for one kind of work: " + ", ".join(store.KIND_WORDS.values()) + ".")
        ans = asking.ask(root, kind[0], args.provider, args.name, known)
        if args.json:
            print(json.dumps(ans, ensure_ascii=False))
        elif ans["go"] and ans.get("account"):
            room = f" (${ans['left']:g} left)" if ans.get("left") is not None else ""
            print(f"Use {ans['account']}{room}.\nNext: start the work on {ans['account']}")
        elif ans["go"]:
            print("Nothing is set for this kind of work in Usage.\nNext: go ahead as usual")
        else:
            print(f"{ans['why']}\nNext: ask again later, or see who has room: orch usage list")
        return 0 if ans["go"] else 3
    if cmd == "check":
        return _check_cmd(args, root)
    who = _actor(args.by)
    if cmd == "spent":  # a credit skill reports what one call cost; the amount left counts down from it
        a = find_credit(store.load(root)["accounts"], args.account, args.provider)
        amount = parse_money(args.amount, allow_none=False)
        if not amount:
            raise Refused("Say what was spent as an amount above 0, like 0.42.")
        left.record(root, a, amount, who)
        v = left.view(root, a)
        line = left.text(v, when.zone(root))
        return _emit(
            args,
            {"account": a["label"], "spent": amount, "credit": v},
            f"{a['label']}: {left.money(amount)} written down." + (f"\n{line}" if line else ""),
        )
    if cmd in ("add", "together"):
        return _whole_file_cmd(args, root, who)
    if cmd == "gateway":
        return _gateway_cmd(args, root, who)
    if cmd == "key":
        return _key_cmd(args, root, who)
    if cmd == "only-keys":
        return _only_keys_cmd(args, root, who)
    if cmd == "route":
        return _route_cmd(args, root, who)
    if cmd == "manager":
        return _manager_cmd(args, root, who)
    if cmd == "pace":
        return _pace_cmd(args, root, who)
    if cmd == "gateway-policy":
        return _gateway_policy_cmd(args, root, who)
    tz, at = when.zone(root), _now()
    end_words = getattr(args, "end", None) or getattr(args, "when", None)
    reset, wants_reset = None, when.is_reset(end_words)
    try:
        known = bool(store.find(store.load(root)["accounts"], args.account))
    except Refused:
        known = False
    if not known or wants_reset:
        # a fresh workspace, or an end at the next reset: let the readers find the accounts and their resets first
        data = gather(root)
        if wants_reset:
            reset = when.next_reset(store.find(data["accounts"], args.account), at, tz)
    end = when.parse_end(args.end, at, tz, reset, args.account) if getattr(args, "end", None) else None
    with store.change(root) as (accounts, rows):
        store.expire(accounts, rows, at, say=_ender(root))
        a = store.find(accounts, args.account)
        if cmd == "limit" and getattr(args, "model", None):
            value, unit = parse_value(args.value)
            if unit not in (None, "%") or args.period or args.until or args.resets:
                raise Refused("A model stop is a percent of that model's week, for example 48%.")
            store.set_model_stop(a, rows, who, args.model.strip().lower(), value, end)
        elif cmd == "limit":
            value, unit = parse_value(args.value)
            until = when.parse_end(args.until, at, tz) if args.until else None
            store.set_limit(a, rows, who, value, unit, parse_period(args.period), until, end)
            if args.resets:
                store.set_resets(a, rows, who, parse_resets_day(args.resets))
            if until:
                for lim in a["rule"]["limits"]:
                    if lim["period"] == "until" and "since" not in lim:
                        lim["since"] = store.now()
        elif cmd == "period":
            until = when.parse_end(args.until, at, tz) if args.until else None
            store.set_period(a, rows, who, parse_period(args.new), parse_period(args.of), until, end)
            for lim in a["rule"]["limits"]:
                if lim["period"] == "until" and "since" not in lim:
                    lim["since"] = store.now()
        elif cmd == "for":
            store.set_for(a, rows, who, store.parse_kinds(args.kinds), end)
        elif cmd == "order":
            if not re.fullmatch(r"\d+", args.place.strip()):
                raise Refused(f"'{args.place}' is not a place. Write a number such as 1 or 2.")
            store.set_order(accounts, a, rows, who, int(args.place), end, tz)
        elif cmd == "model":
            word = args.model.strip().lower()
            store.set_model(a, rows, who, None if word in store.ANY else word, end)
        elif cmd == "remove":
            store.remove_account(accounts, a, rows, who)
        elif cmd in ("on", "off"):
            store.set_on(a, rows, who, cmd == "on")
        elif cmd == "left":
            store.set_left(a, rows, who, parse_money(args.amount))
        elif cmd == "end":
            ends = (
                None
                if args.when.strip().lower() in ("none", "never", "no")
                else when.parse_end(args.when, at, tz, reset, a["label"])
            )
            if (
                a["type"] in store.MONEY_TYPES
            ):  # an API credit or helper tool itself ends (asking refuses it then)
                store.set_credit_end(a, rows, who, ends)
            else:
                store.set_end(a, rows, who, ends, when.words(ends, tz) if ends else "", tz)
        elif cmd == "restore":
            store.restore_account(a, rows, who)
        else:
            raise Refused(f"Unknown command {cmd}.")
        changed = bool(rows)
        result = {k: v for k, v in a.items() if k != "source"}
    if cmd == "remove":
        back = f'Bring it back: orch usage restore "{result["label"]}"'
        return _emit(
            args,
            {"removed": result["label"], "changed": changed, "next": f"{SAVED} {back}"},
            f"{result['label']} is removed and not used. Its history stays.\n{back}\n{SAVED}",
        )
    if cmd == "left":
        a = store.find(store.load(root)["accounts"], result["id"])
        v = left.view(root, a)
        line = left.text(v, when.zone(root)) or f"{result['label']}: no amount left set."
        return _emit(
            args, {"account": result, "credit": v, "changed": changed, "next": SAVED}, f"{line}\n{SAVED}"
        )
    nxt = SAVED if changed else "Already like that. Nothing changed."
    credit_end = cmd == "end" and result["type"] in store.MONEY_TYPES
    rule_cmd = cmd in ("limit", "period", "end", "for", "model", "order")
    if changed and rule_cmd and not credit_end and result["rule"].get("ends"):
        nxt = SAVED + f" When it ends it falls back to the rule before it, {store.after_end(result, tz)}."
    hint = None  # for the Usage page, which shows no "next" line (ORCH-5411)
    if cmd == "order" and changed and result["type"] == "subscription" and not result["rule"].get("ends"):
        from . import evenpace

        if evenpace.is_on(root):  # else the next look moves it back and nobody knows why
            hint = evenpace.KEEP_ORDER
            nxt += " " + hint
    ends = f", ends {_local(result['credit_ends'], root)}" if result.get("credit_ends") else ""
    if credit_end and changed:
        nxt = SAVED + (" From then on it is not used." if ends else "")
    return _emit(
        args,
        {"account": result, "changed": changed, "next": nxt, **({"hint": hint} if hint else {})},
        f"{result['label']}: {_rule_text(result['rule'], tz, result['type'] == 'subscription')}, {'on' if result['on'] else 'off'}{ends}, "
        f"place {result['order']}.\n{nxt}",
    )


def _whole_file_cmd(args, root: Path, who: str) -> int:
    """`add` (an API credit or helper tool, by a person) and `together` (one money limit over all accounts of a
    provider)."""
    if args.cmd == "add" and (args.key is not None or not args.name):
        value, unit = parse_value(args.limit) if args.limit else (None, None)
        if unit == "%":
            raise Refused("The limit of an API credit is in dollars, like $100.")
        return _add_keyed(args, root, who, value)
    with store.change_all(root) as (doc, rows):
        store.expire(doc["accounts"], rows)
        if args.cmd == "add":
            value, unit = parse_value(args.limit) if args.limit else (None, None)
            if unit == "%":
                raise Refused("The limit of an API credit or helper tool is in dollars, like $100.")
            a = store.add_account(
                doc["accounts"],
                rows,
                who,
                label=args.label,
                provider=args.provider,
                type_=args.type,
                name=args.name,
                kinds=store.parse_kinds(args.kinds) if args.kinds else [],
                limit=value,
                period=parse_period(args.period) or "month",
                since=parse_resets_day(args.resets) if args.resets else None,
                tool=args.tool,
                first=args.first,
                **({} if args.shared else store.owner(root)),
            )
            if args.left is not None:
                store.set_left(a, rows, who, parse_money(args.left))
            result = {k: v for k, v in a.items() if k != "source"}
            text = f"{a['label']} added: {_rule_text(a['rule'])}, place {a['order']}."
            if a.get("left"):
                text += f" Left: {left.money(a['left']['value'])}."
            data: dict = {"account": result}
        else:
            value, unit = parse_value(args.value)
            if unit == "%":
                raise Refused("A limit over several accounts is in dollars, like $100.")
            period = parse_period(args.period) or "month"
            store.set_together(
                doc,
                rows,
                who,
                args.provider,
                value,
                period,
                parse_resets_day(args.resets) if args.resets else None,
            )
            label = store.together_label(args.provider.strip().lower())
            text = f"{label}: " + (
                f"limit {store.fmt_value(value, '$')} per {PERIOD_WORDS[period]}." if value else "no limit."
            )
            data = {"together": doc["together"]}
        changed = bool(rows)
    nxt = SAVED if changed else "Already like that. Nothing changed."
    return _emit(args, {**data, "changed": changed, "next": nxt}, f"{text}\n{nxt}")


def _read_key(args, word: str = "API key") -> str | None:
    """An API key: from stdin with `--key -`, or typed (hidden) in a terminal. Never a word on the command line."""
    if args.key not in (None, "", "-"):
        raise Refused(
            "Never put the key on the command line. Pipe it in with --key - or leave the value out to type it."
        )
    if args.key == "-":
        return sys.stdin.read(8192).strip() or None
    if sys.stdin.isatty():
        import getpass

        return getpass.getpass(f"{word} (not shown): ").strip() or None
    return None


def _person_only(who: str) -> None:
    if who.startswith("agent:") or _helper_run():
        raise Refused(apikey.WHO)


def _add_keyed(args, root: Path, who: str, value: float | None) -> int:
    """`orch usage add <label> --provider anthropic --key [-]`: an API credit of this workspace with its key."""
    if args.key is None:
        raise Refused(
            "Give the credit's API key with --key (typed, or piped in with --key -), or the name its credit skill "
            "uses with --name."
        )
    if args.type != "api-key" or args.shared:
        raise Refused("An API key belongs to one workspace: add it as an API credit, without --shared.")
    _person_only(who)
    notes: list[str] = []
    a = apikey.add(
        root,
        who,
        label=args.label,
        provider=args.provider,
        key=_read_key(args),
        kinds=store.parse_kinds(args.kinds) if args.kinds else [],
        limit=value,
        period=parse_period(args.period) or "month",
        since=parse_resets_day(args.resets) if args.resets else None,
        tool=args.tool,
        notes=notes,
        no_limit=bool(args.limit) and value is None,  # a typed `--limit none`
    )
    if args.left is not None:
        with store.change(root) as (accounts, rows):
            store.set_left(store.find(accounts, a["id"]), rows, who, parse_money(args.left))
    return _key_done(args, root, a, True, "added", notes)


def _key_done(args, root: Path, a: dict, first: bool, word: str, notes: list[str] | None = None) -> int:
    a = store.find(store.load(root)["accounts"], a["id"])
    result = {k: v for k, v in a.items() if k != "source"}
    text = f"{a['label']} {word}: {_rule_text(a['rule'])}, place {a['order']}.\n{apikey.status(root, a)}"
    for line in notes or []:
        text += f"\n{line}"
    nxt = SAVED + " Spend of the helpers that run on it counts here; see it with: orch usage list"
    out = {"account": result, "first": first, "next": nxt}
    if notes:
        out["limit_note"] = notes[0]
    return _emit(args, out, f"{text}\n{nxt}")


def _key_cmd(args, root: Path, who: str) -> int:
    """`orch usage key <account> [--key -]`: give an API credit listed here its key, or a new one (ORCH-2747)."""
    _person_only(who)
    a, first = apikey.set_key(root, who, args.account, _read_key(args))
    return _key_done(args, root, a, first, "API key saved" if first else "API key replaced")


ROUTE_DID = {  # the history's words
    "start": "each helper starts on an account with room by itself",
    "switch": "the computer's login is switched for helpers",
}


def _route_cmd(args, root: Path, who: str) -> int:
    """`orch usage route [start|switch]` (ORCH-4396): start = each helper starts on a subscription with room by
    itself and the computer's login stays; switch = the computer's login is switched (every running session
    moves with it). A person's choice; without a value it only says how it is set."""
    from . import route

    if args.value is not None:
        _person_only(who)
        route.set_route(root, args.value)
        store._append_history(
            root,
            [
                {
                    "at": store.now(),
                    "who": who,
                    "what": ROUTE_DID[args.value],
                    "account": None,
                    "label": "Usage",
                    "before": None,
                    "after": args.value,
                }
            ],
        )
    value = route.ensure(root)
    works = route.probe(root)
    if value == "start" and works:
        text = "Each helper starts on a subscription with room; the computer's login stays as it is."
    elif value == "start":
        text = (
            "Each helper should start on a subscription with room, but the account switcher here cannot run one "
            "helper alone (update it), so the computer's login is switched as before."
        )
    else:
        text = "The computer's login is switched to a subscription with room; running sessions move with it."
    other = "switch" if value == "start" else "start"
    nxt = f"Next: orch usage list  (change it: orch usage route {other}, a person only)"
    return _emit(args, {"route": value, "per_start": value == "start" and works}, f"{text}\n{nxt}")


def _setting_line(root: Path, who: str, what: str, before: str, after: str) -> None:
    """One history line for a setting of how helpers start that really changed: Usage's history and, through it,
    the workspace's rules log (ORCH-4334)."""
    if before == after:
        return
    row = {"at": store.now(), "who": who, "what": what, "account": None, "label": "Usage"}
    store._append_history(root, [{**row, "before": before, "after": after}])


def _only_keys_cmd(args, root: Path, who: str) -> int:
    """`orch usage only-keys [on|off]` (ORCH-4314): helpers here never start on a subscription login; when no API
    credit has room their starts wait. A person's choice; without on or off it only says how it is set."""
    if args.state is not None:
        _person_only(who)
        from orch import config

        before = "on" if routing.only_keys(root) else "off"
        config.set_key(root, "usage", "only_keys", True if args.state == "on" else None)
        _setting_line(root, who, f"start only on API keys: {args.state}", before, args.state)
    on = routing.only_keys(root)
    keyed = [a for a in store.load(root)["accounts"] if a.get("keyname") or a.get("gateway")]
    if on:
        text = "Helpers here start only on this workspace's API keys, never on a subscription."
        if not keyed:
            text += ' No API key is set up here yet, so helpers wait: orch usage key "<account>"'
    else:
        text = "Helpers here start on an API key while it has room, else on a subscription."
    nxt = f"Next: orch usage list  (change it: orch usage only-keys {'off' if on else 'on'}, a person only)"
    return _emit(args, {"only_keys": on, "keys": len(keyed)}, f"{text}\n{nxt}")


POLICY_WORDS = {
    "direct": "Helpers here never run through a model gateway.",
    "gateway": "Helpers here run only through a model gateway; when it does not answer, the start waits.",
    "fallback": "Helpers here run through a model gateway first; when it does not answer, they start on the "
    "next account and the ticket says so.",
    None: "Helpers here use the accounts in their order; when a gateway does not answer, the start waits.",
}


def _gateway_policy_cmd(args, root: Path, who: str) -> int:
    """`orch usage gateway-policy [direct|gateway|fallback|off]` (ORCH-3949): how helper starts here use model
    gateways. A person's choice; without one it only says how it is set. Never changes a run that is going."""
    if args.state is not None:
        _person_only(who)
        from orch import config

        before = routing.gateway_policy(root) or "off"
        config.set_key(root, "usage", "gateway_policy", None if args.state == "off" else args.state)
        _setting_line(root, who, f"gateway policy: {args.state}", before, args.state)
    policy = routing.gateway_policy(root)
    return _emit(args, {"gateway_policy": policy}, POLICY_WORDS[policy])


def _token(args) -> str | None:
    """The gateway token (with --client-id: the service principal's client secret): from stdin with `--token -`,
    or typed (hidden) in a terminal. Never a word on the command line: it would stay in the shell's history and
    the process list."""
    if args.token is not None and args.token != "-":
        raise Refused(
            "Never put the token on the command line. Pipe it in with --token - or leave --token out to type it."
        )
    if args.token == "-":
        return sys.stdin.read(8192).strip() or None
    if sys.stdin.isatty():
        import getpass

        what = "Client secret" if getattr(args, "client_id", None) else "Gateway token"
        return getpass.getpass(f"{what} (not shown): ").strip() or None
    return None


def _gateway_cmd(args, root: Path, who: str) -> int:
    """`orch usage gateway <label> --url <workspace address>`: add a model gateway account, or set a new address,
    token, model names or allowed models on one (gateway.py). `--models`: list the gateway's models."""
    if args.list_models:
        return _gateway_models(args, root)
    if who.startswith("agent:") or _helper_run():
        raise Refused("A person sets up a gateway (its token goes into the key store). Ask them to run this.")
    value, unit = parse_value(args.limit) if args.limit else (None, None)
    if unit == "%":
        raise Refused("The limit of a gateway is in dollars, like $100.")
    models = {"opus": args.opus, "sonnet": args.sonnet, "haiku": args.haiku}
    gateway.check_address(root, args.label, args.url, args.kind)  # before the token is asked for
    a, added = gateway.setup(
        root,
        who,
        args.label,
        args.url,
        _token(args),
        models,
        kinds=store.parse_kinds(args.kinds) if args.kinds else None,
        limit=value,
        first=args.first,
        allowed=_allow(args.allow),
        client_id=args.client_id,
        kind=args.kind,
    )
    r = gateway.check(root, a)
    result = {k: v for k, v in a.items() if k != "source"}
    text = (
        f"{a['label']} {'added' if added else 'set again'}: {_rule_text(a['rule'])}, place {a['order']}."
        + f"\n{'Works' if r['ok'] else 'Does not work yet'}: {r['fact']}"
        + (f" {r['next']}" if r.get("next") else "")
    )
    nxt = SAVED + " Helpers start on it by its place in the order; check it again with: orch usage check"
    return _emit(args, {"account": result, "added": added, "check": r, "next": nxt}, f"{text}\n{nxt}")


def _allow(words: list[str] | None) -> list[str] | None:
    """--allow <model> ...: the only models the gateway may pick; `--allow all`: every model again."""
    if words is None:
        return None
    names = [w.strip() for word in words for w in word.split(",") if w.strip()]
    return [] if [n.lower() for n in names] == ["all"] else names


def _gateway_models(args, root: Path) -> int:
    """`orch usage gateway <label> --models`: the names the gateway lists, the picked and allowed ones marked."""
    gateway.check_address(root, args.label, args.url, args.kind)
    token = _token(args) if args.token is not None or args.url or args.client_id else None
    r = gateway.listing(root, args.label, args.url, token, args.client_id, args.kind)
    by_name = {}
    for fam, name in r["picked"].items():
        by_name.setdefault(name, []).append(fam)
    lines = []
    for name in r["models"]:
        marks = list(by_name.get(name, []))
        if r["allowed"] and name not in r["allowed"]:
            marks.append("not allowed")
        lines.append(f"  {name}" + (f"  ({', '.join(marks)})" if marks else ""))
    nxt = f'Pick: orch usage gateway "{args.label}" --opus <name> --sonnet <name> --haiku <name> --allow <name> ...'
    text = f"The models {args.label} lists:\n" + "\n".join(lines) + f"\n{nxt}"
    return _emit(args, {**r, "next": nxt}, text)


def _check_cmd(args, root: Path) -> int:
    """`orch usage check [<account>]`: does each model gateway answer (one tiny message each)."""
    accounts = [a for a in store.load(root)["accounts"] if a.get("gateway") and not a.get("removed")]
    if args.account:
        accounts = [store.find(accounts, args.account)] if accounts else []
        if not accounts:
            raise Refused(f"No gateway called '{args.account}'. Run `orch usage list` to see the accounts.")
    rows = [gateway.check(root, a) for a in accounts]
    if not rows:
        return _emit(
            args,
            {"checks": [], "next": "Add one: orch usage gateway <name> --url <workspace address>"},
            "No gateway is set up.\nNext: orch usage gateway <name> --url <workspace address>",
        )
    text = "\n".join(
        f"{'ok     ' if r['ok'] else 'problem'}  {r['account']}: {r['fact']}"
        + (f" {r['next']}" if r["next"] else "")
        for r in rows
    )
    bad = [r for r in rows if not r["ok"]]
    nxt = "Next: orch usage list" if not bad else "Next: fix it, then run orch usage check again"
    _emit(args, {"checks": rows, "next": nxt}, f"{text}\n{nxt}")
    return 0 if not bad or args.json else 3  # JSON (the page's Check): the answer says it, the click worked


def _pace_cmd(args, root: Path, who: str) -> int:
    """`orch usage pace [on|off]` (ORCH-4653): the subscription that loses more at its weekly reset is used first. A
    person's choice, on until they turn it off; without a value it says how it is set and the pace of each
    subscription, with the pull requests that wait to merge beside it (ORCH-5930). No AI call."""
    from . import evenpace

    changed = False
    if args.state is not None:
        if who.startswith("agent:") or _helper_run():
            raise Refused("Only a person can turn the order by pace on or off. Ask them to run the command.")
        changed = evenpace.set_on(root, who, args.state == "on")
    on = evenpace.is_on(root)
    if on:
        text = "Usage puts the subscription that loses more at its weekly reset first, by itself."
        if not cswap.command():
            text += " " + NO_SWITCHER
    else:
        text = "The order stays as a person set it."
    text += " This setting counts for every workspace on this computer."
    nxt = "Next: orch usage list" if on else "Next: orch usage order <account> <place>"
    said = "" if args.state is None else SAVED + " " if changed else "Already like that. "
    data = {"pace_order": on, "changed": changed}
    if args.state is None:
        data |= _pace_lines(root)
        text = "\n".join([*_pace_text(data, root), text])
    return _emit(args, {**data, "next": nxt}, f"{said}{text}\n{nxt}")


def _pace_lines(root: Path) -> dict:
    from . import evenpace

    at = _now()
    found = switching.last_found(root, at)
    if found is None:
        with contextlib.suppress(cswap.ReaderError):
            found = cswap.read()
    memory = switching._read(switching.memory_path(root))
    return {
        "subscriptions": evenpace.lines(store.load(root)["accounts"], found or [], memory, at),
        "waiting_to_merge": evenpace.queue_waiting(root),
    }


def _pace_text(data: dict, root: Path) -> list[str]:
    from . import forecast

    at, tz = _now(), when.zone(root)
    out = []
    for r in data["subscriptions"]:
        lapse = f"about {r['will_lapse']:.0f}% will lapse" if r["will_lapse"] >= 1 else "nothing will lapse"
        out.append(
            f"{r['account']}: {r['used']:.0f}% of the week used, starts again in "
            f"{forecast.span_words(r['hours_left'])} ({forecast.short_when(r['resets_at'], at, tz)}); needs "
            f"{r['needed_per_hour']:.1f}% per hour, uses {r['real_per_hour']:.1f}% per hour"
            f"{'' if r['measured'] else ' (average of this week)'}; {lapse}."
        )
    if not out:
        out.append("The pace of the subscriptions cannot be told now: their numbers are missing or old.")
    n = data["waiting_to_merge"]
    if n is not None:
        out.append(f"Waiting to merge: {n} pull request{'' if n == 1 else 's'}.")
    return out


def _manager_cmd(args, root: Path, who: str) -> int:
    """`orch usage manager look | first <account>` (ORCH-4698): what the Manager's task "Account order" finds,
    and the move once a person said yes to it."""
    from . import evenpace

    try:
        found = cswap.read()
    except cswap.ReaderError as e:
        if args.what == "first":
            raise Refused(f"The accounts cannot be read now: {e}") from None
        found = None  # no switcher here, or no answer: nothing is known, so nothing is found
    if args.what == "look":
        row = evenpace.next_first(root, found, _now()) if found is not None else None
        line = f"Use {row['label']} first: {row['why']}" if row else ""
        print(
            json.dumps({"found": [{"key": row["account"], "line": line}] if row else []}, ensure_ascii=False)
        )
        return 0
    if who.startswith("agent:") or _helper_run():
        raise Refused("Only a person says yes to this. The Manager asks them.")
    if not args.account:
        raise Refused("Name the account: orch usage manager first <account>")
    row = evenpace.move(root, who, found, _now(), args.account)
    if row is None:
        raise Refused("The order is right already.")
    return _emit(args, {"first": row["label"]}, f"{row['label']} is used first now")


def _week(args, root: Path) -> int:
    """`orch usage week`: the last 7 days from ticket history; --json is the answer the Work part reads."""
    from . import weekly

    try:
        answer = weekly.collect(root)
    except Exception:  # noqa: BLE001 - a broken record is said in one line, never a traceback
        raise Refused(weekly.ERROR + " Run `orch doctor`.") from None
    print(json.dumps(answer, ensure_ascii=False) if args.json else weekly.text(weekly.view(answer)))
    return 0


def _loop_cmd(args, root: Path) -> int:
    from . import service, switching

    cmd = args.cmd
    if cmd == "run":
        from orch.procs import end_on_stop_signal

        end_on_stop_signal()
        if args.once:
            from . import sentence

            cards = sentence.act_on_answers(root)  # answered rule cards, as every pass of the loop
            r = switching.look(root)
            if cards:
                r = {**r, "cards": cards}
            return _emit(args, r, "\n".join([_look_text(r), *(c["note"] for c in cards)]))
        print(f"orch usage for {root.name} started {store.now()}", flush=True)
        from . import server

        page = server.serve_in_background(root, args.port or service.preferred_port())
        port = page.server_address[1] if page else None
        if page is None:
            print("The Usage page could not start: no free port.", flush=True)
        # background run: record pid, start time and the page's port in .orch/run/usage/
        nonce = service.announce(root, port)
        try:
            switching.run_forever(root, log=lambda m: print(m, flush=True))
        except KeyboardInterrupt:
            pass
        finally:
            if page:
                page.shutdown()
            service.forget(root, nonce)
        return 0
    if cmd == "start":
        try:
            pid = service.start(root)
        except RuntimeError as e:
            raise Refused(str(e)) from None
        url = service.page_url(root)
        data = {"running": True, "pid": pid, **({"url": url} if url else {})}
        return _emit(args, data, f"Usage is running: {url}" if url else f"Usage is running (pid {pid}).")
    if cmd == "stop":
        try:
            res = service.stop(root)
        except RuntimeError as e:  # it is ours and still runs: orch stop keeps its record (ORCH-3361)
            _emit(args, {"stopped": False, "error": str(e)}, str(e))
            return 1
        if res in ("stopped", "not running"):
            return _emit(
                args,
                {"stopped": res == "stopped"},
                "Usage stopped." if res == "stopped" else "Usage was not running.",
            )
        note = (
            "A file in .orch/run/usage/ names a process that is not the Usage loop; nothing was stopped."
            if res == "not verified"
            else res
        )
        return _emit(args, {"stopped": False, "note": note}, note)
    if cmd == "status":
        pid = service.running_pid(root)
        memory = switching._read(switching.memory_path(root))
        last = switching.last_look(memory)
        on = switching.switching_on(root)
        data = {
            "running": bool(pid),
            "pid": pid,
            "switching": on,
            "switcher": bool(cswap.command()),
            "last": last,
        }
        url = service.page_url(root) if pid else None
        if url:
            data["url"] = url
        line = f"Usage is running (pid {pid})." if pid else "Usage is not running. Start it: orch start."
        if not data["switcher"]:
            line += " " + NO_SWITCHER
        else:
            line += " Switching is " + ("on." if on else "off: Usage only shows what it would switch.")
        alerts = [w for w in memory.get("alerts") or [] if isinstance(w, str)]
        line += "".join(f"\nWarning: {w}" for w in alerts)
        todo = switching.failed_help(alerts)
        line += f"\n{todo}" if todo else ""
        owner_line = _owner_line(root)
        if owner_line:
            line += "\n" + owner_line
        if last:
            line += f"\nLast look {_local(last.get('at', ''), root)}: {last.get('did')} ({last.get('why')})."
        print(json.dumps(data, ensure_ascii=False) if args.json else line)
        return 0 if pid else 1
    # switching [on|off]
    if args.state is None:  # only says how it is set, like route and pace
        on = switching.switching_on(root)
        text = "Switching is " + (
            "on: Usage switches by itself when an account reaches its stop."
            if on
            else "off: Usage only shows and warns."
        )
        text += " This setting counts for every workspace on this computer."
        nxt = f"Next: orch usage list  (change it: orch usage switching {'off' if on else 'on'})"
        return _emit(args, {"switching": on, "changed": False, "next": nxt}, f"{text}\n{nxt}")
    who = _actor(args.by)
    if args.state not in ("on", "off"):
        raise Refused(f"'{args.state}' is not on or off. Write: orch usage switching on, or off.")
    on = args.state == "on"
    changed = switching.set_switching(root, who, on)
    if on and not cswap.command():
        nxt = NO_SWITCHER
    elif on:
        nxt = "Usage now switches by itself when an account reaches its stop."
    else:
        nxt = "Usage only shows and warns; it does not switch."
    nxt += " This setting counts for every workspace on this computer."
    owner_line = _owner_line(root)
    if owner_line and on:
        nxt += " " + owner_line
    return _emit(
        args,
        {"switching": on, "changed": changed, "next": nxt},
        (SAVED + " " if changed else "Already like that. ") + nxt,
    )


def _owner_line(root: Path) -> str | None:
    """'<workspace> switches the accounts on this computer' when another workspace's loop switches, else None."""
    from . import computer

    v = computer.view(root, computer.shared_dir(root))
    if not v or v["mine"] or not v.get("running"):
        return None
    w = v["words"]
    return f"{w['title']}. {w['text']} To switch from here: orch usage take-over."


def _switcher_cmd(args, root: Path) -> int:
    from . import computer

    shared = computer.shared_dir(root)
    if shared is None:
        raise Refused(
            "Usage keeps its settings in this workspace only here; there is no other workspace to follow."
        )
    who = _actor(args.by)
    if args.cmd == "follow":
        changed = computer.follow(root, shared, who)
        v = computer.view(root, shared)
        return _emit(
            args,
            {"changed": changed, "switcher": v},
            (SAVED + " " if changed else "Already like that. ") + (v["words"]["tag"] + "."),
        )
    if _helper_run():  # a helper may name a person with --by; the take-over is the person's own click
        raise Refused("Only a person can move account switching to another workspace.")
    changed = computer.take_over(root, shared, who)
    text = (
        "This workspace switches the accounts now. The other workspace follows from its next look (within a minute)."
        if changed
        else "This workspace already switches the accounts."
    )
    return _emit(args, {"changed": changed, "switcher": computer.view(root, shared)}, text)


def _look_text(r: dict) -> str:
    if not r.get("switcher"):
        return NO_SWITCHER
    if r.get("did") == "follow":
        return f"{r.get('owner')} switches the accounts on this computer; this workspace follows."
    if r.get("did") == "nothing":  # installed, but it did not answer: say so, Usage looks again by itself
        return (r.get("note") or "The account switcher did not answer.") + " Usage looks again in a minute."
    # the account a failed switch went to: after the last one failed there is no target left to name
    missed = switching._names(r["failed"]) if r.get("failed") else r.get("target")
    text = {
        "stay": f"Staying on {r['active']}." if r.get("active") else "No account is in use.",
        "switched": f"Switched from {r.get('active')} to {r.get('target')}.",
        "would switch": f"Would switch from {r.get('active')} to {r.get('target')} (switching is off).",
        "per start": (
            f"Staying on {r.get('active')}: each helper starts on an account with room by itself, "
            "so the computer's login is not switched."
        ),
        "switch failed": f"Could not switch to {missed}. It is tried again in 10 minutes.",
        "waiting to try again": f"Waiting to try {missed} again.",
        "held": (
            f"Staying on {r.get('active')}: another program keeps switching back to it. "
            "Which rule should win? See orch usage needs."
        ),
    }.get(r["did"], r["did"])
    if r.get("all_at_limit"):
        text += " Warning: every account is full or near its stop."
    return text


class _Parser(argparse.ArgumentParser):
    """A wrong word is refused in plain words, never with argparse's raw "error: argument ..." line."""

    def error(self, message):
        m = re.search(r"argument (\S+): invalid choice: '([^']*)' \(choose from (.*)\)", message)
        if m:
            what, word, allowed = m.groups()
            allowed = ", ".join(a.strip().strip("'") for a in allowed.split(","))
            if what in ("command", "cmd") or what.startswith("{"):  # the command word itself
                self.exit(2, f'Refused: "{word}" is not an {self.prog} command. Run {self.prog} --help.\n')
            self.exit(2, f'Refused: "{word}" is not a {what} here. Use one of: {allowed}.\n')
        m = re.search(r"required: (.*)", message)
        if m:
            usage = self.format_usage().replace("usage: ", "").strip()
            self.exit(2, f"Refused: missing {m.group(1)}. Usage: {usage}\n")
        self.exit(2, f"Refused: {message}. Run {self.prog} --help.\n")


def _rules_read(argv) -> int | None:
    """`orch usage rules now|past` (ORCH-4334): the two reads of the rules page. Hidden: not a parser command, so
    help never lists it. None when argv is something else."""
    a = list(sys.argv[1:] if argv is None else argv)
    d = os.environ.get("ORCH_ROOT", ".")
    if len(a) >= 2 and a[0] == "--dir":
        d, a = a[1], a[2:]
    if len(a) != 2 or a[0] != "rules" or a[1] not in ("now", "past"):
        return None
    from . import rulelines

    root = _root(d)
    print(
        json.dumps(
            {"line": rulelines.now_line(root)} if a[1] == "now" else rulelines.past(root), ensure_ascii=False
        )
    )
    return 0


def main(argv=None) -> int:
    done = _rules_read(argv)
    if done is not None:
        return done
    ap = _Parser(prog="orch usage")
    ap.add_argument(
        "--dir",
        default=os.environ.get("ORCH_ROOT", "."),
        help="the workspace folder (default: where you are)",
    )
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=_Parser, metavar="command")

    def p(name, help_text, **kw):
        s = sub.add_parser(name, help=help_text, description=help_text, **kw)
        s.add_argument("--json", action="store_true", help="print the answer as JSON")
        return s

    ACC = "the account: its name, or its number from `orch usage list`"
    BY = "who makes the change, for the history (default: you)"
    END = "make the rule temporary: it ends then (YYYY-MM-DD or YYYY-MM-DDTHH:MM) and the old rule returns"

    p("list", "The accounts, how far each is used, and where each one stops")
    p("week", "The last 7 days: tickets done, how long they took, and what is blocked now")
    p("needs", "What needs a person now: a warning, an account at its stop, a kind of work with no room")
    p("before-start", "The core's question before a helper starts (JSON on stdin): tool, model or wait")
    p("start-began", "The core says a start it asked about has begun (JSON on stdin)")
    s = p("ask", "A credit skill or a helper's subagent asks before it spends: go or wait")
    s.add_argument("kind", help="the kind of work: lead, code, reviews, builds, scripts or helpers")
    s.add_argument("--provider", help="anthropic or openai")
    s.add_argument("--name", help="the name the credit skill uses for its credit (never the key)")
    s.add_argument("--known", help="the credits the skill knows, on stdin: --known -")
    s = p("seen", "Mark a warning as seen so it stops showing")
    s.add_argument("warning", choices=switching.WARNINGS, help="which warning")
    s.add_argument("--since", help="the time of the warning that was seen")
    s.add_argument("--by", help=BY)
    s = p("propose", "Apply a rule the person said, with one line and Undo on Review")
    s.add_argument("--said", required=True, help="the person's own words")
    s.add_argument(
        "--change",
        action="append",
        default=[],
        help='one change as the page makes it, e.g. "limit lindenmann:week:20%%" or "end lindenmann:reset"',
    )
    s.add_argument(
        "--ticket",
        help="the ticket the line goes on (default: this run's; from Chat: the Usage rules ticket)",
    )
    s.add_argument("--message", help=argparse.SUPPRESS)  # quoted on the card before ORCH-4904; not used
    s.add_argument("--dry-run", action="store_true", help="only show the rule now and after; change nothing")
    s.add_argument("--by", help=BY)
    p("setup-check", "Does the account helpers run on show here? (for orch doctor workspace)")
    p("stops", "Where each subscription stops taking new helpers: per window and per model, with its use now")
    s = p("history", "Every rule change and switch, newest first")
    s.add_argument("--account", help="only this account (name or number)")
    s = p("limit", "Set where an account stops: a %% of a subscription, or a limit in dollars")
    s.add_argument("account", help=ACC)
    s.add_argument(
        "value", help="where it stops: 90 or 90%% (subscription), $100 (credit), or none to remove it"
    )
    s.add_argument(
        "--period", help="what it counts over: 5h, week, month or until (needed when there are two)"
    )
    s.add_argument("--until", help="for an until limit: the last day it counts (YYYY-MM-DD)")
    s.add_argument("--resets", help="the day a monthly credit starts again, e.g. 2026-11-17")
    s.add_argument(
        "--model", help="a stop for one model of a subscription (haiku, sonnet, opus, fable): %% of its week"
    )
    s.add_argument("--end", help=END)
    s.add_argument("--by", help=BY)
    s = p("period", "Change the time a stop or limit counts over")
    s.add_argument("account", help=ACC)
    s.add_argument("new", help="the new period: 5h, week, month or until")
    s.add_argument("--of", help="which one to change: 5h, week, month or until (needed when there are two)")
    s.add_argument("--until", help="for until: the last day it counts (YYYY-MM-DD)")
    s.add_argument("--end", help=END)
    s.add_argument("--by", help=BY)
    s = p("for", "Set the kinds of work an account is used for")
    s.add_argument("account", help=ACC)
    s.add_argument("kinds", nargs="+", help="lead, code, reviews, builds, scripts, helpers, or any")
    s.add_argument("--end", help=END)
    s.add_argument("--by", help=BY)
    s = p("order", "Move an account to a place in the order")
    s.add_argument("account", help=ACC)
    s.add_argument("place", help="the new place: 1 is used first, up to the number of accounts")
    s.add_argument("--end", help="the place holds until then, then the account goes back to its place before")
    s.add_argument("--by", help=BY)
    s = p("model", "Narrow the model an account runs")
    s.add_argument("account", help=ACC)
    s.add_argument(
        "model", help="small (the small model only), first (small first, the big one when needed), any"
    )
    s.add_argument("--end", help=END)
    s.add_argument("--by", help=BY)
    s = p("together", "One money limit over all API credits and helper tools of a provider")
    s.add_argument(
        "provider", help="every API credit and helper tool of this provider, e.g. anthropic or openai"
    )
    s.add_argument("value", help="$100, or none")
    s.add_argument("--period", help="month (default) or week")
    s.add_argument("--resets", help="the day the month starts again, e.g. 2026-11-17")
    s.add_argument("--by", help=BY)
    s = p("add", "Add an API credit or helper tool")
    s.add_argument("label", help="what to call it on the page")
    s.add_argument("--provider", required=True, help="anthropic or openai")
    s.add_argument("--type", choices=store.MONEY_TYPES, default="api-key", help="api-key or helper-tool")
    s.add_argument("--name", help="the name the credit skill uses to find its key (never the key)")
    s.add_argument(
        "--key",
        nargs="?",
        const="",
        help="the credit's own API key for this workspace's helpers: - reads it from stdin, alone it is typed "
        "(never the key here)",
    )
    s.add_argument(
        "--shared",
        action="store_true",
        help="keep it for every workspace on this computer (default: this one)",
    )
    s.add_argument(
        "--for", dest="kinds", nargs="+", help="the kinds of work it is used for (default: every kind)"
    )
    s.add_argument("--limit", help="$100")
    s.add_argument("--period", help="month (default) or week")
    s.add_argument("--resets", help="the day the month starts again, e.g. 2026-11-17")
    s.add_argument("--tool", help="the helper tool it runs, as named in Settings")
    s.add_argument("--first", action="store_true", help="use it first")
    s.add_argument("--left", help="what is left on it now, as read at the provider, e.g. $74")
    s.add_argument("--by", help=BY)
    s = p(
        "gateway",
        "Add a model gateway helpers run through (Databricks, Foundry, any address), or set it again",
    )
    s.add_argument("label", help="what to call it on the page, e.g. 'Databricks EU'")
    s.add_argument(
        "--kind",
        choices=gateway.KINDS,
        help="databricks (default), anthropic (any Anthropic-style address), foundry (Microsoft Foundry), "
        "openai (any OpenAI-style address); kept when it is set again",
    )
    s.add_argument(
        "--url",
        help="the address: a Databricks workspace (https://adb-123.azuredatabricks.net), "
        "a gateway (https://gateway.example.com, OpenAI-style with /v1), "
        "or Foundry (https://<resource>.services.ai.azure.com/anthropic)",
    )
    s.add_argument(
        "--token", help="- to read the token from stdin (leave it out to type it; never the token here)"
    )
    s.add_argument(
        "--client-id",
        help="sign in as this service principal (OAuth); its secret comes like the token: --token - or typed",
    )
    s.add_argument("--opus", help="the gateway's name for Opus (default: the newest the workspace lists)")
    s.add_argument("--sonnet", help="the gateway's name for Sonnet (default: the newest the workspace lists)")
    s.add_argument("--haiku", help="the gateway's name for Haiku (default: the newest the workspace lists)")
    s.add_argument(
        "--allow", nargs="+", help="the only models it may pick (all: every model the gateway lists)"
    )
    s.add_argument(
        "--models", dest="list_models", action="store_true", help="list the gateway's models and stop"
    )
    s.add_argument(
        "--for", dest="kinds", nargs="+", help="the kinds of work it is used for (default: every kind)"
    )
    s.add_argument("--limit", help="a monthly limit in dollars, e.g. $100")
    s.add_argument("--first", action="store_true", help="use it first")
    s.add_argument("--by", help=BY)
    s = p("key", "Give an API credit its own API key in this workspace; helpers here then start on it")
    s.add_argument("account", help=ACC)
    s.add_argument(
        "--key",
        nargs="?",
        const="",
        help="- reads the key from stdin (leave it out to type it; never the key here)",
    )
    s.add_argument("--by", help=BY)
    s = p(
        "only-keys",
        "Helpers here start only on this workspace's API keys, never on a subscription (on or off)",
    )
    s.add_argument(
        "state", nargs="?", choices=("on", "off"), help="on or off (leave it out to see how it is set)"
    )
    s.add_argument("--by", help=BY)
    s = p(
        "route",
        "How a helper gets a subscription with room: start (that helper alone) or switch (the computer's login)",
    )
    s.add_argument(
        "value",
        nargs="?",
        choices=("start", "switch"),
        help="start or switch (leave it out to see how it is set)",
    )
    s.add_argument("--by", help=BY)
    s = p(
        "gateway-policy",
        "How helpers here use model gateways: direct, gateway (only), fallback (gateway first) or off",
    )
    s.add_argument(
        "state",
        nargs="?",
        choices=("direct", "gateway", "fallback", "off"),
        help="leave it out to see how it is set",
    )
    s.add_argument("--by", help=BY)
    s = p("check", "Does each model gateway answer (one tiny message each)")
    s.add_argument("account", nargs="?", help="only this gateway")
    s = p("left", "Write down what is left on an API credit now")
    s.add_argument("account", help=ACC)
    s.add_argument("amount", help="what is left now, as read at the provider: $74, 0, or none")
    s.add_argument("--by", help=BY)
    s = p("spent", "A credit skill reports what one call cost")
    s.add_argument("account", help="the credit's label, or the name its credit skill uses")
    s.add_argument("amount", help="what one call or job cost, in dollars: 0.42")
    s.add_argument("--provider", help="anthropic or openai, when two credits share a name")
    s.add_argument("--by", help=BY)
    s = p("remove", "Take an API credit or helper tool off the list")
    s.add_argument("account", help=ACC)
    s.add_argument("--by", help=BY)
    s = p("restore", "Bring back an API credit or helper tool that was removed")
    s.add_argument("account", help=ACC)
    s.add_argument("--by", help=BY)
    for name, word in (("on", "Use an account again"), ("off", "Stop using an account")):
        s = p(name, word)
        s.add_argument("account", help=ACC)
        s.add_argument("--by", help=BY)
    s = p("end", "Make a rule end at a time")
    s.add_argument("account", help=ACC)
    s.add_argument("when", help="when it ends (YYYY-MM-DD or YYYY-MM-DDTHH:MM), or none to keep the rule")
    s.add_argument("--by", help=BY)
    s = p("share", "How helper work is spread: read it back, or change it")
    s.add_argument("--preset", help="save, even or sub: a ready-made spread")
    s.add_argument("--week", help="at most this %% of a subscription's week ...")
    s.add_argument("--day", help="... by the end of this weekday (wed)")
    s.add_argument("--api", help="kinds of work on API credit: reviews,scripts or none")
    s.add_argument("--tool", help="Code tickets on the helper tool: 'one in 4', all or none")
    s.add_argument("--ahead", help="a subscription ahead of its pace: api, tool, both or none")
    s.add_argument("--dollars", help="dollars a day on API credit while ahead")
    s.add_argument("--order", help="all or the first accounts in order: 'Personal 1, Company'")
    s.add_argument("--clear", action="store_true", help="remove the share")
    s.add_argument("--by", help=BY)
    s = p("pick", "Which tool, account and model one helper start uses, and why")
    s.add_argument("--start", required=True, help="the start's id, the same on every retry")
    s.add_argument("--ticket", help="the ticket the start is for")
    s.add_argument("--kind", help="lead, code, reviews, builds, scripts or helpers")
    s.add_argument("--model", help="orch's model pick: opus, sonnet or haiku")
    for name in ("started", "failed", "finished"):
        s = p(name, f"Tell Usage a picked start {name}")
        s.add_argument("start", help="the start's id")
        if name == "finished":
            s.add_argument("--spent", help="what the helper really spent, in dollars, or unknown")
    s = p(
        "show",
        "Show a ChatGPT plan or GitHub Copilot subscription's use on the Usage page (read only), or stop",
    )
    s.add_argument("name", help="the helper tool on a ChatGPT plan, or copilot (orch usage list names them)")
    s.add_argument("state", help="on or off")
    s.add_argument("--by", help=BY)
    s = p("pace", "Use the subscription that loses more at its weekly reset first, by itself (a person only)")
    s.add_argument("state", nargs="?", choices=("on", "off"), help="leave out to see how it is set")
    s.add_argument("--by", help=BY)
    s = p("manager", "What the Manager's task about the account order finds, and its move after a yes")
    s.add_argument(
        "what", choices=("look", "first"), help="look: what it finds; first: use this account first"
    )
    s.add_argument("account", nargs="?", help="the account's id, as look names it")
    s.add_argument("--by", help=BY)
    s = p("switching", "Turn switching accounts by itself on or off")
    s.add_argument("state", nargs="?", help="on or off (leave it out to see how it is set)")
    s.add_argument("--by", help=BY)
    for name in ("follow", "take-over"):
        s = p(name, "another workspace switches the accounts: follow it, or switch from here (a person only)")
        s.add_argument("--by", help=BY)
    s = p("act", "A change from the Usage page (the page uses it)")
    s.add_argument("verb", help="limit, period, order, on, off, end or switching")
    s.add_argument("target", help="what to change, for example main:90")
    s.add_argument("--value", help=argparse.SUPPRESS)  # save: the revision the page loaded
    s.add_argument("--by", help=BY)
    s = p("run", "Run the Usage page and the switcher in this window")
    s.add_argument("--once", action="store_true", help="look once and stop")
    s.add_argument("--port", type=int, default=None, help=argparse.SUPPRESS)
    for name, word in (
        ("start", "Start the Usage page and the switcher in the background"),
        ("stop", "Stop them"),
        ("status", "Say whether they run and where the page is"),
    ):
        p(name, word)
    args = ap.parse_args(argv)
    args.json = bool(getattr(args, "json", False)) or "--json" in (argv if argv is not None else sys.argv)
    try:
        if args.cmd == "act" and args.verb == "save":  # a gateway form from the page: the form on stdin only
            root, who = _root(args.dir), _actor(args.by)
            if who.startswith("agent:") or _helper_run():
                if batch.is_item(args.target):
                    raise Refused(
                        "A person saves the changes of the Usage page; a helper uses the usage commands."
                    )
                raise Refused("A person sets up a gateway or an API key (it goes into the key store).")
            form = sys.stdin.read(64 * 1024)
            if batch.is_item(args.target):  # every change of the page at once, from its one Save (ORCH-83)
                out = batch.save(root, who, args.value or "", form, batch.runner(main, args.dir))
            elif apikey.is_item(root, args.target):  # an API key form (ORCH-2747)
                out = apikey.save(root, who, args.target, args.value or "", form)
            else:
                out = gateway.save(root, who, args.target, args.value or "", form)
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.cmd == "act":
            from . import acts

            words = acts.argv_for(_root(args.dir), args.verb, args.target, args.by)
            return main(["--dir", args.dir, *words, "--json"])
        return run(args)
    except (Refused, CoreRefused) as e:  # core: e.g. the secret check on a card's words (ORCH-3055)
        with contextlib.suppress(Exception):  # the core counts it with its words and its command (#6821)
            from orch import refusals

            refusals.hand(e, ap, argv)
        return _fail(args, str(e))

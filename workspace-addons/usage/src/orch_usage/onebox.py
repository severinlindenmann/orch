"""The one box above the accounts on the Usage page (ORCH-4912, owner picked A): at most one, the most important, and
only when the person can do something or must know that work waits. The page draws what `pick` returns, nothing else.

"Full" is read from the numbers on the cards, never from a flag the loop kept: a failed switch or numbers that cannot
be read are not "every account is full". A full account whose work moved on is no box: the top line says it."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from . import spread, store, switching

COULD_NOT = re.compile(r"^Could not switch to (.+); Usage tries the next account in order\.$")
NO_SWITCHER = "The account switcher is not installed"  # said next to the subscriptions, never a box


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def many_full(n: int) -> str:
    return "Both accounts are full" if n == 2 else f"All {n} accounts are full"


def to_time(value: object) -> datetime | None:
    try:  # the switcher writes +00:00 and parts of a second, Usage's own times end in Z
        t = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    return t if t is None or t.tzinfo else t.replace(tzinfo=UTC)


def _second(value: object) -> str | None:
    """A time as Usage writes it, to the second: two sources of the same reset then read the same."""
    t = to_time(value)
    return store.utc_text(t) if t else None


def full(acc: dict, at: datetime) -> bool:
    """The account is on, here, and has used all it may. A window that started again since the last look is not full."""
    if not acc.get("on") or acc.get("missing") or not spread.skipped(acc):
        return False
    return any(_bar_full(b, at) for b in acc.get("bars") or [])


def _bar_full(b: dict, at: datetime) -> bool:
    used = b.get("used")
    cap = b["limit"] if b.get("limit") is not None else 100.0 if b.get("unit") == "%" else None
    if not isinstance(used, (int, float)) or not isinstance(cap, (int, float)) or used < cap:
        return False
    back = to_time(b.get("resets_at"))
    return back is None or back > at


def free_at(acc: dict, at: datetime) -> str | None:
    """When a full account starts again: the last of its full windows to reset; None when that is not known."""
    times = [to_time(b.get("resets_at")) for b in acc.get("bars") or [] if _bar_full(b, at)]
    return store.utc_text(max(times)) if times and all(times) else None


def first_back(accounts: list[dict], at: datetime) -> tuple[dict, str] | None:
    """(the full account that starts again first, when), or None when it is not known: a subscription without a time
    may be the first. A credit without one never starts again by itself."""
    if any(a["type"] == "subscription" and not free_at(a, at) for a in accounts):
        return None
    known = [(t, a) for a in accounts if (t := free_at(a, at))]
    if not known:
        return None
    t, a = min(known, key=lambda x: x[0])
    return a, t


def _room(acc: dict, at: datetime) -> bool:
    """On, here, its use was read, and it is under its limits."""
    return bool(acc.get("on") and not acc.get("missing") and acc.get("bars") and not full(acc, at))


def pick(m: dict, at: datetime | None = None, moves: bool = False, starts: dict | None = None) -> dict | None:
    """The one box for the page model `m`, or None. `moves`: work goes to another account by itself.
    `starts`: with one account per helper, where the next one starts (routing.next_start, ORCH-4911).

    {kind, tone, title, text, until?, button?}: `until` is a time the page writes after the title; `button` is
    {do, words, value?}, one click (the page knows each `do`)."""
    at = at or datetime.now(UTC)
    out = m.get("signed_out")
    if out:
        return {
            "kind": "sign-in",
            "tone": "error",
            "title": None,
            "text": out["text"],
            "button": {"do": "sign-in", "words": "Sign in" if out.get("never") else "Renew"},
        }
    subs = [a for a in m["accounts"] if a["type"] == "subscription" and a["on"] and not a["missing"]]
    in_use = next((a for a in subs if a.get("active")), None)
    failed, unread = [], []
    for w in m.get("warnings") or []:
        hit = COULD_NOT.match(w)
        if hit:
            if not (in_use and in_use["label"] == hit[1]):  # it is in use by now: the switch worked after all
                failed.append(hit[1])
        elif w != switching.ALL_AT_LIMIT_ALERT and not w.startswith(NO_SWITCHER):
            unread.append(w)
    box = _none_has_room(m, subs, starts, at) if starts is not None else _all_full(m, subs, in_use, at, moves)
    if box:
        return box
    if unread:
        again = {"do": "again", "words": "Try again"}
        return {"kind": "unread", "tone": "attn", "title": None, "text": " ".join(unread), "button": again}
    waiting = m.get("waiting") or []
    if waiting:
        kinds = _names([w["kind"] for w in waiting])
        return {
            "kind": "waiting",
            "tone": "attn",
            "title": f"Work for {kinds} waits",
            "text": f"{' '.join(dict.fromkeys(w['why'] for w in waiting))} Raise a stop or limit, or allow another account for {kinds} with Change rules.".strip(),
        }
    stuck = in_use is None or full(in_use, at)  # nothing takes the work until the person or a reset helps
    room = [a for a in subs if a is not in_use and _room(a, at)]
    if stuck and failed and starts is None:
        who = _names(failed)
        still = "it is" if len(failed) == 1 else "they are"
        return {
            "kind": "switch-failed",
            "tone": "attn",
            "title": f"Could not switch to {who}",
            "text": f"Usage tries again by itself. Check that {still} still signed in.",
        }
    if in_use and full(in_use, at) and room and not moves:
        return {
            "kind": "switch-off",
            "tone": "attn",
            "title": f"{in_use['label']} is full",
            "until": free_at(in_use, at),
            "text": f"{room[0]['label']} has room, but Switch by itself is off.",
            "button": {"do": "switch-on", "words": "Turn it on"},
        }
    fix = m.get("near_fix")
    if fix and m.get("near") and not any(_room(a, at) for a in subs if a["id"] != fix["account"]):
        return {
            "kind": "near",
            "tone": "attn",
            "title": None,
            "text": re.sub(r" Fix: .*$", "", m["near"]),
            "button": {"do": "raise", "words": f"Raise the stop to {fix['value']}", "value": fix},
        }
    soon = m.get("runs_out")
    if soon:
        return {
            "kind": "runs-out",
            "tone": "attn",
            "title": soon["title"],
            "text": soon["text"],
            "button": {"do": "seen", "words": "Got it", "value": soon.get("since")},
        }
    if m.get("flapping"):
        return {"kind": "flapping", "tone": "attn", "title": None, "text": None, "value": m["flapping"]}
    return None


def _all_full(m: dict, subs: list[dict], in_use: dict | None, at: datetime, moves: bool) -> dict | None:
    fulls = [a for a in subs if full(a, at)]
    if not fulls or len(fulls) < len(subs):
        return None
    money = [a for a in m["accounts"] if a["type"] != "subscription" and a["on"] and not a["missing"]]
    if any(not full(a, at) for a in money):
        # a credit or helper tool may still take work: full only when no kind of work has an account left
        kinds = [k for k in (m.get("forecast") or {}).get("kinds") or [] if k.get("state") != "unknown"]
        if not kinds or any(k["state"] != "out" for k in kinds):
            return None
    else:
        fulls += money
    if not moves and in_use:  # nothing switches: work goes on when the account in use starts again
        back = (in_use, t) if (t := free_at(in_use, at)) else None
        fulls = [in_use]
    else:
        back = first_back(fulls, at)
    return _full_box(m, fulls, back[0]["label"] if back else None, back[1] if back else None)


def _none_has_room(m: dict, subs: list[dict], starts: dict, at: datetime) -> dict | None:
    """One account per helper: the start's own judgement says that none has room and when the first has again."""
    if starts["account"] or not starts["until"]:
        return None
    until = _second(starts["until"])
    first = next(
        (
            a["label"]
            for a in subs
            if until and until in [_second(b.get("resets_at")) for b in a.get("bars") or []]
        ),
        None,
    )
    here = [a for a in m["accounts"] if a["on"] and not a["missing"]]
    # a credit or helper tool with money left is not full: helpers just do not start on it
    fulls = [a for a in here if a["type"] == "subscription" or full(a, at)] or here
    return _full_box(m, fulls, first or "one", until)


def _full_box(m: dict, fulls: list[dict], first: str | None, until: str | None) -> dict:
    one = len(fulls) == 1
    if until:
        when = "it" if one else first
        text = f"Helpers wait and go on by themselves when {when} starts again. Nothing to do."
    else:
        text = "Helpers wait until an account has room again."
    can_add = bool((m.get("key_new") or {}).get("providers"))
    return {
        "kind": "all-full",
        "tone": "attn",
        "title": f"{fulls[0]['label']} is full" if one else many_full(len(fulls)),
        "until": until,
        "text": text,
        "button": {"do": "add-key", "words": "Add an API key"} if can_add else None,
    }


def moved_on(m: dict, at: datetime | None = None, moves: bool = False) -> dict | None:
    """For the top line: the full subscriptions while the one in use has room: {names, until, by_itself}."""
    at = at or datetime.now(UTC)
    subs = [a for a in m["accounts"] if a["type"] == "subscription"]
    in_use = next((a for a in subs if a.get("active")), None)
    if in_use is None or not _room(in_use, at):
        return None
    fulls = [a for a in subs if a is not in_use and full(a, at)]
    if not fulls:
        return None
    back = first_back(fulls, at)
    return {
        "names": _names([a["label"] for a in fulls]),
        "many": len(fulls) > 1,
        "first": back[0]["label"] if back else None,
        "until": back[1] if back else None,
        "by_itself": moves,
    }

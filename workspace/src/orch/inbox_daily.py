"""ORCH-3063: the daily card of what was sorted (inbox plan, approach A plus the daily card of C).

Once a day orch writes one line in Chat: what came in the day before, where each item went or was suggested,
and why; what still waits; and the right/wrong count of the guesses. The count is what the owner needs to turn
sorting on step by step (`workflow.sort_on`, a person only): the card names the next step when a source's
guesses look right, and the way back when they go wrong. No AI call: the card is read from the stored list
(inbox_sorted), so it costs nothing.

- `card(root, day)`: the numbers and lines for one Chat day (chat.day_key: the workspace's local day).
- `post(root)`: yesterday's card into Chat, once (`.orch/inbox/sorted/daily.json` keeps the last day
  posted). Only while guessing is on (`workflow.sort` suggest): a workspace that never turned the inbox on
  gets no card.
  A day where nothing came in posts nothing. The automation add-on calls it on each inbox pass
  (`orch chat daily --post`); a person can show any day with `orch chat daily [--day YYYY-MM-DD]`.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from orch import config, inbox_keeper, inbox_sorted, net, procs

SHOWN = 8  # item lines on the card; the rest are one `orch chat sorted --since` away
MIN_CHECKED = 10  # checked guesses of a source before the card proposes sorting it by itself
GOOD_WRONG = 0.1  # at most this share wrong: "looks right"
BAD_WRONG = 0.2  # more than this share wrong (of at least BAD_MIN checked) while sorting: the way back
BAD_MIN = 5
STATE = "daily.json"


def _state_file(root: Path) -> Path:
    return root.joinpath(".orch", *inbox_sorted.DIR, STATE)


def _day_of(root: Path, at: str) -> str:
    from orch import chat

    try:
        return chat.day_key(root, at)
    except (ValueError, TypeError):
        return str(at)[:10]


BIN = ("deleted", "expired")


def _how(e: dict) -> str:
    """How the item got where it is now: rules (on a ticket by the program on arrival), guess (on a ticket by
    a guess), hand (put on a ticket by a person or a helper), suggested (a guess it was not moved for), bin
    (deleted, or nobody touched it), refused (not let in), waits (no ticket, no guess). Only an item that is
    on a ticket counts as rules, guess or hand: one a person deleted or kept in Chat is on none."""
    g = e.get("guess") or {}
    t = e.get("ticket") or {}
    on = bool(t.get("key") or t.get("id"))
    if e.get("reason") in BIN:
        return "bin"
    if e.get("reason") == "refused":
        return "refused"
    if on and e.get("decision") == "place":
        return "guess" if e.get("reason") == "guess" else "hand"
    if g.get("ticket"):
        return "suggested"
    return "rules" if on else "waits"


def _item_line(e: dict) -> str:
    who = e.get("from_name") or e.get("source", "?")
    where = inbox_sorted.where(e)
    why = inbox_sorted.REASONS.get(e.get("reason"), e.get("reason", ""))
    how = _how(e)
    g = e.get("guess") or {}
    gt = g.get("ticket") or {}
    if how == "suggested":
        to = gt.get("key") or gt.get("id")
        out = f"- {who}: {e.get('summary', '')} -> stays in {where}, suggested {to} ({g.get('score', 0)}%)"
    elif how == "guess":
        out = f"- {who}: {e.get('summary', '')} -> {where}: {why} ({g.get('score', 0)}%)"
    else:
        out = f"- {who}: {e.get('summary', '')} -> {where}: {why}"
    if g.get("right") is False:
        out += ", guess was wrong"
    return out


def counts_by_source(rows: list[dict]) -> dict:
    """The right/wrong count of the guesses per source (every day, not only the card's)."""
    per: dict[str, list[dict]] = {}
    for e in rows:
        if e.get("guess"):
            per.setdefault(str(e.get("source") or "other"), []).append(e)
    return {s: inbox_sorted.guess_counts(v) for s, v in sorted(per.items())}


def advice(root: Path, by_source: dict) -> str:
    """The one next step the card names: the way back for a source sorting badly, else sorting on for a source
    whose guesses look right, else checking the guesses that wait."""
    on = config.sort_on(root)
    for s in on:
        c = by_source.get(s) or {}
        checked = c.get("right", 0) + c.get("wrong", 0)
        if checked >= BAD_MIN and c.get("wrong", 0) > BAD_WRONG * checked:
            rest = ",".join(x for x in on if x != s) or "none"
            return (
                f"Guesses for {s} items went wrong {c['wrong']} of {checked} times. Back to suggest only: "
                f"orch config set workflow.sort_on {rest}"
            )
    for s in config.SORT_ON_SOURCES:
        c = by_source.get(s) or {}
        checked = c.get("right", 0) + c.get("wrong", 0)
        if s not in on and checked >= MIN_CHECKED and c.get("wrong", 0) <= GOOD_WRONG * checked:
            want = ",".join(x for x in config.SORT_ON_SOURCES if x in on or x == s)
            return (
                f"Guesses for {s} items were right {c['right']} of {checked} times. Let orch put sure "
                f"ones on their ticket (a person turns it on): orch config set workflow.sort_on {want}"
            )
    if any(c.get("unchecked") for c in by_source.values()):
        return (
            "Check a guess: orch chat guess <id> right|wrong, "
            "or put it where it belongs: orch chat put <id> <ticket>"
        )
    return "See everything: orch chat sorted"


def card(root: Path, day: str, rows: list[dict] | None = None) -> dict:
    """The card for one Chat day: {day, came, counts (rules, guess, hand, suggested, waits, bin, refused),
    items (newest first, at most SHOWN), more, guesses (every day), by_source, sort {mode, on}, next}."""
    rows = inbox_sorted.items(root) if rows is None else rows
    mine = [e for e in rows if _day_of(root, e["came_at"]) == day]
    counts = {k: 0 for k in ("rules", "guess", "hand", "suggested", "waits", "bin", "refused")}
    for e in mine:
        counts[_how(e)] += 1
    by_source = counts_by_source(rows)
    # ORCH-6223: the card goes into Chat, where a helper reads it: nothing an unchecked or blocked item says
    shown = mine[:SHOWN]
    lines = {e["id"]: _item_line(e) for e in inbox_keeper.for_helper(root, shown)}
    return {
        "day": day,
        "came": len(mine),
        "counts": counts,
        "items": [
            {
                "id": e["id"],
                "line": lines[e["id"]],
                "how": _how(e),
                "where": inbox_sorted.where(e),
                "source": e.get("source"),
            }
            for e in shown
        ],
        "more": max(0, len(mine) - SHOWN),
        "guesses": inbox_sorted.guess_counts(rows),
        "by_source": by_source,
        "sort": {"mode": config.sort_mode(root), "on": config.sort_on(root)},
        "next": advice(root, by_source),
    }


def _nice_day(day: str) -> str:
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return day
    return f"{d.strftime('%a')} {d.day} {d.strftime('%b')}"


def text(c: dict) -> str:
    """The card in plain words (the Chat line and `orch chat daily`)."""
    when = _nice_day(c["day"])
    if not c["came"]:
        return f"What came in on {when}: nothing."
    n = c["counts"]
    on_tickets = n["rules"] + n["guess"] + n["hand"]
    parts = [f"{on_tickets} on tickets" if on_tickets else ""]
    if n["guess"]:
        parts.append(f"{n['guess']} of them sorted by a guess")
    if n["suggested"]:
        parts.append(f"{n['suggested']} suggested only")
    if n["waits"]:
        parts.append(f"{n['waits']} wait{'s' if n['waits'] == 1 else ''} in Chat")
    if n.get("bin"):
        parts.append(f"{n['bin']} in the bin")
    if n.get("refused"):
        parts.append(f"{n['refused']} not let in")
    head = f"What came in on {when}: {c['came']} item{'s' if c['came'] != 1 else ''}"
    head += "".join(f", {p}" for p in parts if p) + "."
    lines = [head, *(i["line"] for i in c["items"])]
    if c["more"]:
        lines.append(f"and {c['more']} more: orch chat sorted --since {c['day']}")
    g = c["guesses"]
    if any(g.values()):
        per = c["by_source"]
        g_line = f"Guesses so far: {g['right']} right, {g['wrong']} wrong, {g['unchecked']} not checked"
        if len(per) > 1:
            g_line += (
                " (" + "; ".join(f"{s} {v['right']} right, {v['wrong']} wrong" for s, v in per.items()) + ")"
            )
        lines.append(g_line + ".")
    on = c["sort"]["on"]
    lines.append(
        "Sorting by itself: " + (" and ".join(on) + " items." if on else "off, suggest only.")
        if c["sort"]["mode"] == "suggest"
        else "Guessing is off."
    )
    lines.append("Next: " + c["next"])
    return "\n".join(lines)


def yesterday(root: Path, now: str | None = None) -> str:
    from orch import chat

    today = dt.date.fromisoformat(chat.day_key(root, now))
    return (today - dt.timedelta(days=1)).isoformat()


def post(root: Path, now: str | None = None) -> dict:
    """Yesterday's card into Chat, once. {posted: bool, day, why?, card?}."""
    from orch import addons, chat, relay

    day = yesterday(root, now)
    if config.sort_mode(root) != "suggest":
        return {"posted": False, "day": day, "why": "guessing is off"}
    path = _state_file(root)
    with procs.file_lock(path.parent / ".daily.lock", wait=0) as got:
        if not got:
            return {"posted": False, "day": day, "why": "another pass is posting it"}
        last = net.read_json(path, {}) if path.exists() else {}
        if isinstance(last, dict) and str(last.get("posted") or "") >= day:
            return {"posted": False, "day": day, "why": "posted already"}
        c = card(root, day)
        out: dict = {"posted": False, "day": day, "card": c}
        if c["came"]:
            ws = addons.workspace_id(root) or "workspace"
            # its lines show the words of what came in: a ticket made from the card is marked as from outside
            chat.record(root, relay.new_id(), ws, "orch", text(c), now, outside=True)
            out["posted"] = True
        else:
            out["why"] = "nothing came in"
        path.parent.mkdir(parents=True, exist_ok=True)
        net.write_atomic(path, json.dumps({"posted": day}).encode("utf-8"))
    return out

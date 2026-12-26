"""Which waits on a pull request can no longer end by themselves (ORCH-6170). Decides only: it wakes nobody,
shows nothing and writes no ticket. No AI call, no GitHub call (the poll's prs.json and the merge queue file).

A ticket's wait on a pull request ends when it is merged or closed. It is stuck when that pull request is open,
read in the last minutes, not in the merge queue and in the same state on the same commit for STUCK_SECS:

- "conflict", "checks failed": act "wake" (its helper can fix it);
- "draft", "not queued" (nothing fails, nobody added it), "taken out" (someone ran `queue remove`): act "show".

Neither, while the wait is held on purpose (the ticket has another wait that can still fire: a time, a ticket,
something outside, a pull request that is not stuck) or another open ticket is in charge of the pull request.

stuck.json in the add-on's folder keeps since when each pull request has its state: {"schema", "seen":
{"<owner/name#n>": {"head", "state", "since"}}}.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from . import poll, store
from .runner import pr_key

STUCK_SECS = 1800
SCHEMA = "orch.pull-requests-stuck/1"
WAKE = ("conflict", "checks failed")
# a Backlog ticket that only names a pull request is not in charge of it
IN_CHARGE = ("active", "ready", "waiting", "review")


def state_of(row: dict, entry: dict | None) -> str | None:
    """The stuck state of an open pull request from its poll row and its newest queue entry, else None (in the
    queue, checks running, not known yet). A removal by hand holds whatever is wrong with it."""
    if row.get("state") != "OPEN" or (entry and entry.get("state") not in store.FINISHED):
        return None
    word = row.get("status")
    checks = (row.get("checks") or {}).get("word")
    if word == "draft":
        return "draft"
    if word in ("conflict", "checks failed"):
        state = word
    elif word == "ready to merge" or (word in ("behind", "blocked") and checks in ("passed", "none")):
        state = "not queued"
    else:
        return None
    if entry and entry.get("state") == store.OUT and str(entry.get("why")).startswith("taken out by "):
        return "taken out"
    return state


def _waited(ticket: dict) -> dict[str, str]:
    """{pull request key: address} of the pull requests the ticket waits on now."""
    from orch import tickets

    out = {}
    for w in tickets.active_waits(ticket):
        key = pr_key(str(w.get("ref") or "")) if w.get("kind") == "pr" else None
        if key:
            out[key] = str(w["ref"]).strip()  # what pr_key matched: nothing else reaches the message
    return out


def _linked(ticket: dict) -> dict[str, str]:
    """{pull request key: when the ticket linked it}."""
    out = {}
    for r in ticket.get("refs") or []:
        key = pr_key(str(r.get("url") or "")) if isinstance(r, dict) else None
        if key:
            out[key] = str(r.get("at") or "")
    return out


def _in_charge(all_tickets: list[dict], queue: dict[str, dict]) -> dict[str, str]:
    """{pull request key: the one open ticket in charge of it}: the ticket the queue entry names, else one that
    links it and does not wait on it (its work goes on there), else the one that linked it first. A review
    ticket orch made reads a pull request and is never in charge."""
    from orch import tickets

    found: dict[str, list[tuple]] = {}
    for t in all_tickets:
        if t.get("status") not in IN_CHARGE or tickets.reads_a_pull(t):
            continue
        waited = _waited(t)
        for key, at in _linked(t).items():
            queued_by = (queue.get(key) or {}).get("ticket") == t["id"]
            rank = (not queued_by, key in waited, at, str(t.get("created") or ""), t["id"])
            found.setdefault(key, []).append(rank)
    return {key: min(ranks)[-1] for key, ranks in found.items()}


def _held(root: Path, ticket: dict, stuck: set[str], now: float) -> bool:
    """True when another wait of the ticket can still wake it."""
    from orch import startwhen, tickets

    for w in tickets.active_waits(ticket):
        kind = w.get("kind")
        if kind == "pr":
            if pr_key(str(w.get("ref") or "")) not in stuck:
                return True
        elif kind == "ticket":
            got = startwhen.look(root, ticket, w, now)
            if got is None or got["action"] == "wake":  # "ask": that ticket is gone or dropped
                return True
        else:  # a time, or something outside
            return True
    return False


def decide(
    root: Path, all_tickets: list[dict], rows: dict[str, dict], queue: dict[str, dict], seen: dict, now: float
) -> tuple[list[dict], dict]:
    """(the stuck waits, what to remember). rows: poll.fresh; queue: the newest entry per pull request key;
    seen: what the last pass remembered. One row per ticket and pull request: {"ticket", "key", "url", "pr",
    "head", "state", "act", "since"}."""
    waiting = [(t, w) for t in all_tickets if (w := _waited(t))]
    memo: dict = {}
    for key in {k for _, waited in waiting for k in waited}:
        row, prev = rows.get(key), seen.get(key)
        if row is None:  # not read just now: nothing is said about it, its clock stays
            if prev:
                memo[key] = prev
            continue
        state = state_of(row, queue.get(key))
        if state is None:
            continue
        head = row.get("head_sha")
        same = isinstance(prev, dict) and prev.get("head") == head and prev.get("state") == state
        memo[key] = {"head": head, "state": state, "since": prev["since"] if same else now}
    stuck = {k for k, m in memo.items() if k in rows and now - m["since"] >= STUCK_SECS}
    owners = _in_charge(all_tickets, queue)
    out = []
    for t, waited in waiting:
        if _held(root, t, stuck, now):
            continue
        for key, url in waited.items():
            if key not in stuck or owners.get(key, t["id"]) != t["id"]:
                continue
            m = memo[key]
            out.append(
                {
                    "ticket": t["id"],
                    "key": t.get("key") or t["id"],
                    "url": url,
                    "pr": key,
                    "head": m["head"],
                    "state": m["state"],
                    "act": "wake" if m["state"] in WAKE else "show",
                    "since": m["since"],
                }
            )
    return out, memo


def _file(root: Path) -> Path:
    return store.folder(root) / "stuck.json"


def _read_seen(root: Path) -> dict:
    """What the last pass remembered; a missing or damaged file starts the clocks again."""
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
        seen = data["seen"] if data["schema"] == SCHEMA else {}
        return {k: v for k, v in seen.items() if isinstance(v.get("since"), (int, float))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write_seen(root: Path, seen: dict) -> None:
    from orch import procs

    d = poll._safe_dir(root, create=True)  # never through a planted link
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".stuck-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"schema": SCHEMA, "seen": seen}, f, indent=1)
    procs.replace(tmp, _file(root))


def look(root: Path, now: float | None = None) -> list[dict]:
    """One pass over the workspace: the stuck waits (decide). Refused when the merge queue file cannot be read:
    a queued pull request must not look left alone."""
    from orch import ticketindex
    from orch.tickets import CLOSED

    now = time.time() if now is None else now
    entries = store.read(root, strict=True)
    queue = {pr_key(r["url"]): store.find(entries, r["url"]) for r in entries}
    all_tickets = ticketindex.load_where(root, lambda row: row["status"] not in CLOSED)
    seen = _read_seen(root)
    out, memo = decide(root, all_tickets, poll.fresh(root, now), queue, seen, now)
    if memo != seen:
        _write_seen(root, memo)
    return out

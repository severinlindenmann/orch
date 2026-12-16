"""GET /api/activity (ORCH-4231): the workspace's activity since a time, from `orch activity --json`
(orch.feed/1, contracts/feed.md), and with follow=1 the new lines as server-sent events.

The core answers for the owner (the terminal on this computer is the owner). Phone and sign-in lines are the
owner's alone until the owner says otherwise (q2 of ORCH-4231): for anyone else they are taken out here, except
a person's own sign-in lines. One read is shared by every open page for a short while, so ten pages following
cost what one does."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .data import run_orch

PRIVATE_KINDS = ("phone", "signin")
POLL_SECONDS = 2.0
PING_SECONDS = 15.0
SHARE_SECONDS = 1.5  # a read this young is given to the next page that asks the same
OVERLAP = timedelta(minutes=2)
MAX_STREAMS = 8
_SINCE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})|\d{1,4}(?:s|m|min|h|d)|today"
)
_TICKET = re.compile(r"t_[a-z0-9]{6,16}|[A-Za-z][A-Za-z0-9]{0,9}-\d{1,6}")

_lock = threading.Lock()
_shared: dict[tuple, tuple[float, object]] = {}
_open = {"n": 0}


class Bad(ValueError):
    """A request this endpoint refuses, in plain words (400)."""


def params(query: dict) -> tuple[str | None, str | None, bool]:
    """(since, ticket, follow) from the query, checked; Bad when one cannot be used."""
    since = (query.get("since") or [""])[0].strip() or None
    ticket = (query.get("ticket") or [""])[0].strip() or None
    follow = (query.get("follow") or [""])[0] == "1"
    if since is not None and (len(since) > 40 or not _SINCE.fullmatch(since)):
        raise Bad("Give since like 2026-12-16T09:00:00Z, 10m, 2h, 3d or today.")
    if ticket is not None and not _TICKET.fullmatch(ticket):
        raise Bad("That ticket is not known.")
    return since, ticket, follow


def _args(since: str | None, ticket: str | None) -> list[str]:
    return [
        "activity",
        *(["--since", since] if since else []),
        *(["--ticket", ticket] if ticket else []),
        "--json",
    ]


def read(orch_bin, root, since: str | None, ticket: str | None, *, clock=time.monotonic) -> dict | None:
    """The core's answer (shared for SHARE_SECONDS between pages asking the same), or None when it failed."""
    key = (str(orch_bin), str(root), since, ticket)
    with _lock:
        hit = _shared.get(key)
        if hit and clock() - hit[0] < SHARE_SECONDS:
            return hit[1]
    out = run_orch(orch_bin, _args(since, ticket), root, timeout=15.0)
    if not isinstance(out, dict) or not isinstance(out.get("events"), list):
        return None
    with _lock:
        for k in [k for k, v in _shared.items() if clock() - v[0] >= SHARE_SECONDS]:
            _shared.pop(k)
        _shared[key] = (clock(), out)
    return out


def for_viewer(answer: dict, owner: bool, person: str | None) -> dict:
    """The answer as this viewer may see it: the owner everything; anyone else no phone lines and only their
    own sign-in lines."""
    if owner:
        return answer
    keep = [
        e
        for e in answer["events"]
        if e.get("kind") not in PRIVATE_KINDS
        or (person and e.get("kind") == "signin" and (e.get("data") or {}).get("about") == person)
    ]
    return {**answer, "events": keep}


def join() -> bool:
    with _lock:
        if _open["n"] >= MAX_STREAMS:
            return False
        _open["n"] += 1
        return True


def leave() -> None:
    with _lock:
        _open["n"] = max(0, _open["n"] - 1)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stream(
    orch_bin,
    root,
    since: str | None,
    ticket: str | None,
    view: Callable[[dict], dict],
    write: Callable[[bytes], None],
    gone: Callable[[], bool],
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Server-sent events: `event: activity` with one event as data (its `id:` its time, so a page that comes
    back sends Last-Event-ID and is given what it missed), `event: problem` when the core cannot answer, and
    a `: ping` comment every 15 s. Each round reads 2 minutes back again and sends only what was not sent
    (by id): a line written late is sent late, never lost and never twice."""
    sent: dict[str, str] = {}
    asked = since
    last_ping = clock()
    told = False
    floor = ""  # lines older than this were pruned from `sent`: they are never sent (again)
    while not gone():
        started = now()
        answer = read(orch_bin, root, asked, ticket)
        if answer is None:
            if not told:
                write(b'event: problem\ndata: {"text": "The activity cannot be read just now."}\n\n')
                told = True
        else:
            told = False
            fresh = [
                e
                for e in view(answer)["events"]
                if isinstance(e, dict) and e.get("id") not in sent and str(e.get("at")) >= floor
            ]
            for e in fresh:
                sent[str(e.get("id"))] = str(e.get("at"))
                write(
                    f"id: {e.get('at')}\nevent: activity\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode()
                )
            if fresh:
                last_ping = clock()
        if clock() - last_ping >= PING_SECONDS:
            write(b": ping\n\n")
            last_ping = clock()
        back = started - OVERLAP
        # to 10 s: pages that follow at the same time ask the same, and share one read
        asked = _iso(back.replace(second=back.second - back.second % 10, microsecond=0))
        floor = _iso(started - 2 * OVERLAP)
        for k in [k for k, at in sent.items() if at < floor]:
            sent.pop(k)
        waited = 0.0
        while waited < POLL_SECONDS and not gone():
            sleep(0.5)
            waited += 0.5

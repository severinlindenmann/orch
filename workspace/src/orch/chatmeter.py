# ruff: noqa: E501
"""What the Chat helper used: the Memory meter of draft E (ORCH-4588, ORCH-4569 round 6).

All chats talk to the one helper session of the hidden Chat ticket, so its memory is shared by every chat. The
numbers come from the conversation file its tool keeps (adapters.transcript_path, the file usage.py reads), never
from a guess: a tool that keeps none, or a session that has not answered yet, shows no meter.

- memory: how full the helper's context is: the tokens the newest main-line answer read (new + cached + written to
  the cache) against the context size of its model. Side chains (the helper's own helpers) are left out.
- fast replies: the helper's cache is warm until the newest answer + the time it was written for (1 hour or 5
  minutes, read from the answer's own cache fields); without those fields nothing is said.
- cost: each Chat answer keeps what the session spent since the answer before it (`use`, at list price); a chat's
  cost is the sum of its answers'.
"""

from __future__ import annotations

import contextlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import usage

TAIL = 2 * 1024 * 1024  # bytes read from the end of the file for the newest answer
FULL_READ = 64 * 1024 * 1024  # a bigger file is not summed for the cost
CONTEXT = 200_000
CONTEXT_1M = 1_000_000
WARN = 80  # "A new chat soon"
FULL = 90  # "Almost full": the warning with "Start a fresh chat"


def context_size(model: object) -> int:
    """The context size of a model: 1M when its id says so ([1m] or -1m), else 200k."""
    low = str(model or "").lower()
    return CONTEXT_1M if "[1m]" in low or low.endswith("-1m") else CONTEXT


def _stamp(d: dict) -> float | None:
    return usage._stamp(d)


def _fam(model: str) -> str | None:
    """haiku, sonnet, opus or fable for a model id; None for one orch does not know."""
    f = usage.family(model)
    return None if f == "other" else f


def _turn(d: dict) -> dict | None:
    """One main-line assistant line with usage: {model, at, read, out, ttl, msg}."""
    if d.get("type") != "assistant" or d.get("isSidechain") is True:
        return None
    m = d.get("message")
    u = m.get("usage") if isinstance(m, dict) else None
    if not isinstance(u, dict):
        return None
    plain, write = usage._n(u, "input_tokens"), usage._n(u, "cache_creation_input_tokens")
    cached, out = usage._n(u, "cache_read_input_tokens"), usage._n(u, "output_tokens")
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else None
    ttl = None
    if cc is not None:
        h1, m5 = usage._n(cc, "ephemeral_1h_input_tokens"), usage._n(cc, "ephemeral_5m_input_tokens")
        ttl = 3600 if h1 else 300 if m5 or write or cached else None
    return {
        "model": str(m.get("model") or ""),
        "at": _stamp(d),
        "read": plain + write + cached,
        "out": out,
        "ttl": ttl,
        "msg": str(m.get("id") or ""),
    }


def newest(path: Path) -> dict | None:
    """The newest main-line answer of a conversation file, read from its end."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - TAIL))
            data = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(data.splitlines()):
        with contextlib.suppress(ValueError):
            d = json.loads(line)
            if isinstance(d, dict) and (t := _turn(d)) and t["model"] != "<synthetic>":
                return t
    return None


def spent(path: Path) -> dict:
    """What the whole conversation cost so far: {usd, tokens} at list price (each message once)."""
    try:
        if path.stat().st_size > FULL_READ:
            return {"usd": None, "tokens": None}
    except OSError:
        return {"usd": None, "tokens": None}
    d = usage._read_file(path)
    toks = sum(v.get("in", 0) + v.get("out", 0) for v in d.get("use", {}).values())
    return {"usd": round(float(d.get("cost") or 0.0), 6), "tokens": int(toks)}


def session_file(root: Path) -> tuple[str, Path] | None:
    """(session id, conversation file) of the Chat helper's newest session on this computer, or None."""
    from orch import adapters, runs, tickets

    gid = tickets.general_id(root)
    if not gid:
        return None
    try:
        t = tickets.load(root, gid)
    except Exception:  # noqa: BLE001
        return None
    rec = runs.read(root, gid) or {}
    name = rec.get("agent") or adapters.chosen(root)
    sid = tickets.sessions_for(root, gid, t, name, runs.host())
    if not sid:
        return None
    with contextlib.suppress(Exception):
        p = adapters.transcript_path(name, sid, root, folder=runs.workdir_for(root, rec or None, gid))
        if p is not None and p.is_file():
            return sid, p
    return None


def reading(root: Path, now: float | None = None) -> dict | None:
    """The meter: {pct, level, model, fast: {left_s|ago_s} | None, tokens, ctx, session} or None when there is
    nothing true to show."""
    f = session_file(root)
    if f is None:
        return None
    sid, path = f
    t = newest(path)
    if not t or not t["read"]:
        return None
    ctx = context_size(t["model"])
    if (
        t["read"] > ctx
    ):  # the turn read more than 200k: the session runs with the large memory (its id may not say)
        ctx = CONTEXT_1M
    pct = max(1, min(100, round(t["read"] * 100 / ctx)))
    now = time.time() if now is None else now
    fast = None
    if t["ttl"] and t["at"]:
        left = t["at"] + t["ttl"] - now
        fast = {"left_s": int(left)} if left > 0 else {"ago_s": int(-left)}
    return {
        "pct": pct,
        "level": "full" if pct >= FULL else "soon" if pct >= WARN else "ok",
        "model": _fam(t["model"]),
        "fast": fast,
        "tokens": t["read"],
        "ctx": ctx,
        "session": sid,
    }


def answer_use(root: Path, last: dict | None) -> tuple[dict | None, dict | None]:
    """At a Chat answer: (use of this answer, the new running totals). `last` = the totals kept at the answer
    before ({session, usd, tokens}); a new session starts from 0. use = {usd, tokens, model} or None when the
    tool keeps no file."""
    f = session_file(root)
    if f is None:
        return None, last
    sid, path = f
    now = spent(path)
    t = newest(path)
    if now["usd"] is None:
        return ({"model": _fam(t["model"])} if t else None), last
    before = last if isinstance(last, dict) and last.get("session") == sid else {"usd": 0.0, "tokens": 0}
    use = {
        "usd": round(max(0.0, now["usd"] - float(before.get("usd") or 0.0)), 6),
        "tokens": max(0, now["tokens"] - int(before.get("tokens") or 0)),
    }
    if t:
        use["model"] = _fam(t["model"])
    return use, {
        "session": sid,
        "usd": now["usd"],
        "tokens": now["tokens"],
        "at": datetime.now(UTC).isoformat(),
    }

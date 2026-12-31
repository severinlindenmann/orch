"""Give a program less of the processor instead of stopping it, and give it back (ORCH-6863).

macOS only: the background band (what `taskpolicy -b -p` sets) is the one way a normal user can undo from outside. nice
cannot be raised again without root; on Linux a systemd scope can, but it takes the program out of its own service.
Children a lowered program starts later are low too.

The list of lowered programs is `lowered` in state.json ({"pid:start": {pid, start, name, ticket, rule, by, at}}), saved
before the first change. `tend` compares it with the rules on every look, so a crash, a removed rule or a rule that was
switched off leaves nothing low for good. Undo never follows the rule's own number: a lowered program uses less, and
the rule would switch on and off. `kept_up` names the programs that were given full speed by hand: never lowered twice.
`by` is who ordered it (the rule's yes, or who pressed the button): a helper takes back only what a helper ordered.

A program that is low already is left out: somebody else lowered it, so nothing here may raise it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import owned, store

_DARWIN_PROCESS = 4  # PRIO_DARWIN_PROCESS (sys/resource.h)
_DARWIN_BG = 0x1000  # PRIO_DARWIN_BG
_BAND_MAX = 4  # what `ps -o pri` shows in the band; an app has 31, a launchd job 20
CANNOT = "Monitor can slow programs down only on a Mac. Use --then tell, suggest or stop here."


def cannot() -> str | None:
    """Why programs cannot be lowered on this computer, or None."""
    return None if sys.platform == "darwin" else CANNOT


# ---------------------------------------------------------------- the system (patched in tests)


def _low(pids: list[int]) -> dict[int, bool]:
    """{pid: in the background band} for the programs that still run. Read from `ps`: getpriority answers 0 for
    another program even when it is in the band."""
    if not pids:
        return {}
    try:
        r = subprocess.run(
            ["/bin/ps", "-o", "pid=,pri=", "-p", ",".join(map(str, pids))],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    rows = [line.split() for line in r.stdout.splitlines()]
    return {int(w[0]): int(w[1]) <= _BAND_MAX for w in rows if len(w) == 2 and w[0].isdigit() and w[1].isdigit()}


def _set(pid: int, low: bool) -> bool:
    try:
        os.setpriority(_DARWIN_PROCESS, pid, _DARWIN_BG if low else 0)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- lower


def _key(m: dict) -> str:
    return f"{m['pid']}:{m['start']}"


def _known(rows: dict, pid: int, start: float) -> bool:
    return any(r["pid"] == pid and abs(r["start"] - start) <= owned.START_SLACK_S for r in rows.values())


def _group(members: list[dict], table, helper_pids: set, now: float) -> list[dict]:
    """These programs and all they started, each once, without anything protected (as for a stop)."""
    out: dict[int, dict] = {}
    by_pid = {p.pid: p for p in table}
    for m in members:
        for p in [by_pid.get(m["pid"]), *owned.below([m["pid"]], table)]:
            if p is None or p.pid in out or owned.protected(p, helper_pids):
                continue
            if not m.get("ticket") and owned.open_app(p):
                continue
            start = owned.started_at(p, now)
            if start is not None:
                out[p.pid] = {"pid": p.pid, "start": start, "name": p.name, "ticket": m.get("ticket")}
    return list(out.values())


def _helpers(by: str) -> bool:
    """Ordered by a helper: its own rule for its own run (`allowed_by`), or its press of a suggestion."""
    return str(by).startswith(("own run:", "agent:"))


def apply(
    root: Path, st: dict, rule: str, members: list[dict], table, helper_pids: set, now: float, by: str
) -> list[dict]:
    """Lower these programs and what they started; the ones already done, or given full speed by hand, are left out (a
    helper's own full speed does not hold against a person's order). Returns the programs lowered now."""
    if cannot():
        return []
    rows, kept = st.setdefault("lowered", {}), st.setdefault("kept_up", {})
    if not _helpers(by):
        kept = {k: r for k, r in kept.items() if not _helpers(r.get("by", ""))}
    new = [
        g
        for g in _group(members, table, helper_pids, now)
        if not _known(rows, g["pid"], g["start"]) and not _known(kept, g["pid"], g["start"])
    ]
    low = _low([g["pid"] for g in new])
    new = [g for g in new if low.get(g["pid"]) is False and owned.still_same(g["pid"], g["start"])]
    if not new:
        return []
    for g in new:
        rows[_key(g)] = {**g, "rule": rule, "by": by, "at": now}
    store.save_state(root, st)  # written down first: a crash right after can still be undone
    done = []
    for g in new:
        if _set(g["pid"], True):
            done.append(g)
        else:
            rows.pop(_key(g), None)
    return done


# ---------------------------------------------------------------- give it back


def lift(st: dict, keys: list[str], table) -> list[dict]:
    """Full speed again for these entries of the list and for what they started since. Returns the entries lifted."""
    rows = st.get("lowered") or {}
    todo = [rows.pop(k) for k in keys if k in rows]
    todo = [r for r in todo if owned.still_same(r["pid"], r["start"])]
    stay = {r["pid"] for r in rows.values()}
    pids = [r["pid"] for r in todo]
    pids += [p.pid for p in owned.below(pids, table) if p.pid not in stay and p.pid not in pids]
    done = {p for p, low in _low(pids).items() if low and _set(p, False)}
    return [r for r in todo if r["pid"] in done]


def tend(root: Path, st: dict, rules: list[dict], table, now: float) -> None:
    """One look: forget programs that ended, lift those whose rule is gone or not on any more."""
    live = {}
    for p in table:
        live.setdefault(p.pid, owned.started_at(p, now))

    def runs(r: dict) -> bool:
        s = live.get(r["pid"])
        return s is not None and abs(s - r["start"]) <= owned.START_SLACK_S

    for name in ("lowered", "kept_up"):
        st[name] = {k: r for k, r in (st.get(name) or {}).items() if runs(r)}
    on = {r["id"] for r in rules if r["state"] == "on"}
    keys = [k for k, r in st["lowered"].items() if r["rule"] not in on]
    if keys:
        _said(root, lift(st, keys, table), "its rule is off or gone")


def lift_all(root: Path, table, why: str) -> int:
    """Monitor stops: nothing stays low without somebody who watches it."""
    st = store.state(root)
    if not st["lowered"]:
        return 0
    done = lift(st, list(st["lowered"]), table)
    store.save_state(root, st)
    _said(root, done, why)
    return len(done)


def by_hand(root: Path, st: dict, ticket: str | None, everything: bool, table, by: str) -> list[dict]:
    """A person (or the helper, for what a helper ordered on its own ticket) gives programs full speed again."""
    keys = [
        k
        for k, r in st["lowered"].items()
        if (everything or r.get("ticket") == ticket) and (by.startswith("human:") or _helpers(r.get("by", "")))
    ]
    done = lift(st, keys, table)
    for r in done:
        st["kept_up"][_key(r)] = {"pid": r["pid"], "start": r["start"], "by": by}
    _said(root, done, None, by)
    return done


def what(rows: list[dict]) -> dict:
    return {"names": sorted({r["name"] for r in rows}), "count": len(rows)}


def _said(root: Path, done: list[dict], why: str | None, by: str | None = None) -> None:
    for rid in sorted({r["rule"] for r in done}):
        mine = [r for r in done if r["rule"] == rid]
        tickets = sorted({r["ticket"] for r in mine if r.get("ticket")})
        row = {"rule": rid, "do": "raise", **what(mine), "ticket": tickets[0] if tickets else None}
        store.audit(root, {**row, **({"why": why} if why else {}), **({"by": by} if by else {})})


def groups(st: dict) -> list[dict]:
    """What is low now, by ticket, for the status document."""
    out: dict = {}
    for r in (st.get("lowered") or {}).values():
        g = out.setdefault(r.get("ticket"), {"ticket": r.get("ticket"), "names": set(), "count": 0, "since": r["at"]})
        g["names"].add(r["name"])
        g["count"] += 1
        g["since"] = min(g["since"], r["at"])
    return [{**g, "names": sorted(g["names"])[:5]} for g in out.values()]

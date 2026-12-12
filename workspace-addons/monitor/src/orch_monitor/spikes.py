"""Load spikes with their cause (ORCH-4025). On 11-12 Dec the 1-min load jumped to 263 and 309 on 12 cores and was
gone two minutes later; nobody could say what ran. When the load per core is over SPIKE_PER_CORE, the loop writes
one record (at most one a minute) to spikes.jsonl: the load, the programs by name and by processor, the helper
ticket of each program orch started, other users' programs (the Mac CI runner), and who holds a host slot. No AI,
no command line text stored: names only (args stay in memory, sample.Proc)."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from pathlib import Path

from . import store
from .owned import owner_of

SPIKE_PER_CORE = 2.5
EVERY_S = 60
KEEP = 200
FILE = "spikes.jsonl"


def path(root: Path) -> Path:
    return store.base(root) / FILE


def _slots() -> dict:
    try:
        from orch import hostslots
    except ImportError:
        return {}
    try:
        return {k: [h.get("tag") for h in hostslots.holders(k)] for k in hostslots.KINDS}
    except Exception:  # noqa: BLE001 - extra information only
        return {}


def record(smp, owned: dict, now: float) -> dict:
    """One spike record of this sample."""
    me = os.getuid() if hasattr(os, "getuid") else None
    procs = smp.procs
    by_name = Counter(p.name for p in procs)
    tickets: Counter = Counter()
    for p in procs:
        rec = owner_of(p, owned, now)
        if rec and rec.get("ticket"):
            tickets[rec["ticket"]] += 1
    others = Counter(p.uid for p in procs if me is not None and p.uid is not None and p.uid not in (me, 0))
    busy = sorted(procs, key=lambda p: -p.cpu)[:10]
    return {
        "t": round(now),
        "load": [round(x, 1) for x in (smp.load or ())],
        "per_core": smp.load_per_core,
        "programs": len(procs),
        "by_name": by_name.most_common(12),
        "by_cpu": [[p.name, round(p.cpu, 1)] for p in busy],
        "tickets": tickets.most_common(8),
        "other_users": sum(others.values()),
        "slots": _slots(),
    }


def maybe_record(root: Path, smp, owned: dict, now: float, last: float) -> float:
    """Write a record when the load per core is over the line and the last one is a minute old; returns the time
    of the last record (the loop keeps it in memory)."""
    pc = smp.load_per_core
    if pc is None or pc < SPIKE_PER_CORE or now - last < EVERY_S:
        return last
    try:
        store._append_capped(path(root), record(smp, owned, now), KEEP)
    except OSError:
        return last
    return now


def read(root: Path, n: int = 10) -> list[dict]:
    try:
        lines = path(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-n:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def words(r: dict) -> str:
    """One line: 'Sat 12 Dec 13:28 load 263 (21.9 a core), 942 programs: python x45, pytest x40 | helpers: ...'."""
    when = time.strftime("%a %d %b %H:%M", time.localtime(r.get("t", 0)))
    load = (r.get("load") or [0])[0]
    names = ", ".join(f"{n} x{c}" for n, c in (r.get("by_name") or [])[:6])
    line = f"{when} load {load:g} ({r.get('per_core')} a core), {r.get('programs')} programs: {names}"
    if r.get("tickets"):
        line += " | helpers: " + ", ".join(f"{t} {c}" for t, c in r["tickets"])
    if r.get("other_users"):
        line += f" | other users (CI runner): {r['other_users']}"
    held = [f"{k}: {', '.join(str(t) for t in v)}" for k, v in (r.get("slots") or {}).items() if v]
    if held:
        line += " | slots " + "; ".join(held)
    return line

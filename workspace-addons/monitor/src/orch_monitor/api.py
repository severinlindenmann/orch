"""The JSON documents the Monitor page, the phone and helpers read (docs/monitor.md, contracts/addons/monitor).
One implementation for every surface (R4.3): the page server, `orch monitor now|rules|log|history --json` and the
dashboard view all build from here.

    orch.monitor.status/1    now: the sentence, the four numbers per computer, disks, helpers by ticket, alerts
    orch.monitor.rules/1     every rule with what it does, its state, its episodes and its last try run
    orch.monitor.actions/1   the audit log, newest first
    orch.monitor.history/1   sample rows over 1 hour, 1 day or 30 days
"""

from __future__ import annotations

import calendar
import platform
import socket
import time
from pathlib import Path

from . import catalogue, lower, rules, store

SCHEMA_STATUS = "orch.monitor.status/1"
FRESH_FACTOR = 3  # now.json counts as live while younger than 3 looks


def iso(t: float | None) -> str | None:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def _os() -> str:
    s = platform.system()
    return {"Darwin": "macOS"}.get(s, s or "unknown")


def row(smp, ctx) -> dict:
    """One sample line for the history tiers (numbers only)."""
    od = next((d for d in smp.disks if d.id == ctx.orch_disk), None)
    return {
        "t": round(smp.t, 1),
        "cpu": smp.cpu_pct,
        "mem": smp.memory_pct,
        "load": smp.load[0] if smp.load else None,
        "helpers": ctx.helpers,
        "disk_free_gb": round(od.free_gb, 1) if od else None,
        "disks": {d.id: round(d.free_gb, 2) for d in smp.disks}
        | {
            f"{n}/{d.id}": round(d.free_gb, 2)
            for n, look in (getattr(ctx, "looks", None) or {}).items()
            if look.get("state") == "up" and look.get("sample") is not None
            for d in look["sample"].disks
        },
    }


def _ticket_info(root: Path, tid: str | None) -> dict:
    if not tid:
        return {}
    try:
        from orch import tickets

        t = tickets.load(root, tid)
        return {"key": t.get("key"), "title": str(t.get("title") or "")[:120], "status": t.get("status")}
    except Exception:  # noqa: BLE001 - a ticket that can not be read shows its id only
        return {}


def helpers_by_ticket(root: Path, ctx) -> list[dict]:
    """Programs helpers started, grouped by ticket (page C: 'helpers by ticket')."""
    from .owned import owner_of

    groups: dict = {}
    for p in ctx.sample.procs:
        rec = owner_of(p, ctx.owned, ctx.now)
        if not rec:
            continue
        g = groups.setdefault(
            rec["ticket"],
            {"ticket": rec["ticket"], "count": 0, "memory_gb": 0.0, "cpu_pct": 0.0, "programs": {}, "ended": False},
        )
        g["count"] += 1
        g["memory_gb"] += p.rss_mb / 1024
        g["cpu_pct"] += p.cpu
        g["ended"] = g["ended"] or bool(rec.get("run_ended"))
        pr = g["programs"].setdefault(p.name, {"name": p.name, "count": 0, "memory_gb": 0.0})
        pr["count"] += 1
        pr["memory_gb"] += p.rss_mb / 1024
    out = []
    for g in groups.values():
        progs = sorted(g["programs"].values(), key=lambda x: -x["memory_gb"])[:10]
        for pr in progs:
            pr["memory_gb"] = round(pr["memory_gb"], 2)
        out.append(
            {
                **g,
                **_ticket_info(root, g["ticket"]),
                "memory_gb": round(g["memory_gb"], 2),
                "cpu_pct": round(g["cpu_pct"], 1),
                "programs": progs,
            }
        )
    return sorted(out, key=lambda g: -g["memory_gb"])[:50]


def sentence(doc: dict) -> tuple[str, str]:
    """(one plain line first, its tone): page C's sentence."""
    holds = doc.get("holding") or []
    if holds:
        return f"New helpers wait: {holds[0]['why']}.", "bad"
    alerts = doc.get("alerts") or []
    if alerts:
        a = alerts[0]
        more = f" (and {len(alerts) - 1} more)" if len(alerts) > 1 else ""
        return f"{a['title']}{more}.", "warn"
    c = (doc.get("computers") or [{}])[0].get("four", {})
    bits = []
    if c.get("disk_free_gb") is not None:
        bits.append(f"{c['disk_free_gb']:.0f} GB free")
    if c.get("helpers"):
        bits.append(f"{c['helpers']} helper{'s' if c['helpers'] != 1 else ''} running")
    return "All fine" + (f": {', '.join(bits)}." if bits else "."), "good"


def _working(root: Path) -> int | None:
    """The core's one count of helpers working (ORCH-4161); None with an older core or unreadable runs."""
    try:
        from orch import counts

        return counts.working_now(root)
    except Exception:  # noqa: BLE001 - an older core: Monitor says the programs it sees
        return None


def status_doc(
    root: Path, smp, ctx, st: dict, live: bool, folders: dict | None = None, services: dict | None = None
) -> dict:
    od = next((d for d in smp.disks if d.id == ctx.orch_disk), None)
    disks = []
    for d in smp.disks:
        from .targets import days_to_full

        disks.append(
            {
                **d.to_dict(),
                "orch": d.id == ctx.orch_disk,
                "days_to_full": days_to_full(ctx.history, d.id, d.free_gb, ctx.now, d.free_pct),
            }
        )
    od_row = next((x for x in disks if x["orch"]), None)
    computer = {
        "id": "this",
        "name": socket.gethostname()[:60] or "This computer",
        "os": _os(),
        "up": True,
        "last_seen": iso(smp.t),
        "four": {
            "cpu_pct": smp.cpu_pct,
            "memory_pct": smp.memory_pct,
            "disk_free_gb": round(od.free_gb, 1) if od else None,
            "days_to_full": od_row["days_to_full"] if od_row else None,
            "helpers": ctx.helpers,
            # ORCH-4161: the helpers working (core counts.working_now), the "N working" of Live and the menu; helpers
            # above counts every helper program open (a quiet one too), for the chart
            "working": _working(root),
        },
        "details": {
            "cores": smp.cores,
            "load": list(smp.load) if smp.load else None,
            "load_per_core": smp.load_per_core,
            "memory_total_gb": round(smp.memory_total_gb, 1) if smp.memory_total_gb else None,
            "memory_available_gb": round(smp.memory_available_gb, 1) if smp.memory_available_gb is not None else None,
            "pressure_level": smp.pressure_level,
            "swap_gb": round(smp.swap_used_gb, 2) if smp.swap_used_gb is not None else None,
            "processes": len(smp.procs),
        },
        "disks": disks,
    }
    alerts = [
        {"id": k, **{x: v for x, v in a.items()}, "since": iso(a.get("since"))}
        for k, a in sorted((st.get("alerts") or {}).items(), key=lambda kv: kv[1].get("since") or 0)
    ]
    for a in alerts:
        a.update({f"ticket_{k}": v for k, v in _ticket_info(root, a.get("ticket")).items() if k in ("key", "title")})
    holding = [
        {"rule": h["rule"], "target": k.split("|", 1)[-1], "why": h["why"], "since": iso(h.get("since"))}
        for k, h in (st.get("holds") or {}).items()
    ]
    doc = {
        "schema": SCHEMA_STATUS,
        "generated_at": iso(time.time()),
        "live": live,
        "paused": _paused(root),
        "computers": [computer] + _others(ctx),
        "holding": holding,
        "alerts": alerts[:50],
        "helpers": helpers_by_ticket(root, ctx),
        "lowered": [{**g, "since": iso(g["since"])} for g in lower.groups(st)],
        "folders": [
            {
                "entry": e,
                "label": catalogue.ALL[e],
                "cleanable": e in catalogue.ENTRIES,
                **{k: v for k, v in m.items() if k != "measured_at"},
                "measured_at": iso(m.get("measured_at")),
            }
            for e, m in (folders or {}).items()
        ],
        "services": [{"name": n, "up": bool(u)} for n, u in (services or {}).items()],
        "problems": list(st.get("problems") or [])[:20],
    }
    doc["sentence"], doc["tone"] = sentence(doc)
    return doc


def _others(ctx) -> list[dict]:
    """The other computers (ORCH-3578), after this one, in the order they were added."""
    from .remote import doc_entry

    return [doc_entry(c, ctx.looks.get(c["name"]), ctx.history, ctx.now) for c in getattr(ctx, "computers", [])]


def silent(root: Path, st: dict, now: float) -> bool:
    """The loop has not looked in 3 rounds and no long clean runs: its holds count no more (before-start lets every
    helper go then), so nothing may say that helpers wait."""
    return now - max(st.get("checked_at") or 0, store.busy_at(root)) > stale_after(root)


def stale_after(root: Path) -> float:
    from . import config
    from .loop import HEARTBEAT_S

    every_s = config.read(root)[0]["every_s"]
    return max(every_s * 3 + 30, 2 * HEARTBEAT_S + every_s)  # state.json is saved every 30 s


def _paused(root: Path) -> bool:
    from .act import paused

    return paused(root)


def status(root: Path, every_s: int | None = None) -> dict:
    """The status document: the loop's last one while it runs, else one fresh look that changes nothing. How fresh
    the loop's one must be follows the configured `monitor.every_s` (ORCH-3825: a slow loop is still running)."""
    doc = store.now_doc(root)
    if doc and doc.get("schema") == SCHEMA_STATUS:
        if every_s is None:
            from . import config

            every_s = config.read(root)[0]["every_s"]
        try:
            t = calendar.timegm(time.strptime(doc["generated_at"], "%Y-%m-%dT%H:%M:%SZ"))
        except (KeyError, ValueError):
            t = 0
        if time.time() - t <= every_s * FRESH_FACTOR + 5:
            return doc
    return snapshot(root)


def snapshot(root: Path) -> dict:
    """One fresh read-only look: numbers, disks, helpers; no rule acts, nothing is written."""
    from . import owned, remote, sample, targets

    smp = sample.take()
    st = store.state(root)
    runs_now = owned.live_runs(root)
    ow = owned.update(st["owned"], runs_now, smp.procs, smp.t)
    od = sample.orch_disk(root, smp.disks)
    ctx = targets.Ctx(
        sample=smp,
        now=smp.t,
        owned=ow,
        helpers=len(runs_now),
        history=store.series(root, targets.TREND_WINDOW_S),
        orch_disk=od.id if od else None,
        computers=remote.load(root)[0],
        looks=remote.saved(root),  # the loop's last looks: a read-only look never reaches out over the network
    )
    if silent(root, st, time.time()):
        st = {**st, "holds": {}}
    doc = status_doc(root, smp, ctx, st, live=False)
    last = store.now_doc(root) or {}
    doc["folders"] = last.get("folders") or []  # sizes come from the loop's last measure (never walked here)
    doc["services"] = last.get("services") or []
    return doc


def rules_doc(root: Path) -> dict:
    all_rules, bad = store.all_rules(root)
    st = store.state(root)
    now = time.time()
    out = []
    for r in all_rules:
        rs = st["rules"].get(r["id"], {})
        eps = [
            {
                "target": k.split("|", 1)[1],
                "firing": bool(e.get("firing")),
                "since": iso(e.get("since")),
                "value": e.get("value"),
            }
            for k, e in (st.get("episodes") or {}).items()
            if k.split("|", 1)[0] == r["id"]
        ]
        out.append(
            {
                **{k: v for k, v in r.items() if k not in ("schema",)},
                "describe": rules.describe(r),
                "episodes": eps[:20],
                "tries": rs.get("tries", 0),
                "last_try": {**rs["last_try"], "at": iso(rs["last_try"].get("at"))} if rs.get("last_try") else None,
                "actions_last_hour": len([t for t in rs.get("actions", []) if now - t < 3600]),
            }
        )
    return {
        "schema": "orch.monitor.rules/1",
        "generated_at": iso(now),
        "rules": out,
        "problems": [f"{b['file']}: {b['error']}" for b in bad],
    }


def actions_doc(root: Path, limit: int = 100, rule: str | None = None, ticket: str | None = None) -> dict:
    return {
        "schema": "orch.monitor.actions/1",
        "generated_at": iso(time.time()),
        "actions": store.actions(root, limit, rule, ticket),
    }


SPANS = {"1h": 3600, "1d": 86400, "30d": 30 * 86400}


def history_doc(root: Path, span: str = "1h") -> dict:
    s = SPANS.get(span, 3600)
    pts = store.series(root, s)
    if len(pts) > 500:  # at most 500 points per answer
        step = len(pts) / 500
        pts = [pts[int(i * step)] for i in range(500)]
    for p in pts:
        p.pop("disks", None)  # per-disk free space is in the status document; history keeps the orch disk
    return {
        "schema": "orch.monitor.history/1",
        "generated_at": iso(time.time()),
        "span": span if span in SPANS else "1h",
        "span_s": s,
        "points": pts,
    }

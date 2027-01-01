"""One target model for every kind of thing Monitor watches (owner q8/q13, concept §11.1).

A target is {key, kind, label, values, members?, ticket?}. Its kind brings its numbers (rules.METRICS) and what may
be done to it (rules.ALLOWED_DO). Nothing else in the code knows about Simulators, VMs or the relay: a program group
is a pattern, a folder group is a catalogue entry, a disk is any mounted volume.
"""

from __future__ import annotations

import math
import re
import socket
from dataclasses import dataclass, field

from .owned import LEFTOVER_AFTER_S, deleted_copy_programs, open_app, owner_of, protected, started_at
from .rules import kind_of
from .sample import Disk, Sample

TREND_WINDOW_S = 6 * 3600


@dataclass
class Ctx:
    sample: Sample
    now: float
    owned: dict = field(default_factory=dict)
    helper_pids: set = field(default_factory=set)
    helpers: int = 0
    folders: dict = field(default_factory=dict)  # entry -> {size_gb, count, can_go_gb}
    services: dict = field(default_factory=dict)  # name -> True (answers) / False
    history: list = field(default_factory=list)  # minute rows, oldest first
    orch_disk: str | None = None
    computers: list = field(default_factory=list)  # other computers (remote.load), in their order
    looks: dict = field(default_factory=dict)  # name -> their last look (remote.Board / remote.saved)
    copy_roots: list = field(default_factory=list)  # folders of throwaway copies (owned.copy_roots)
    cache: dict = field(default_factory=dict)  # asked once per look and shared by the rules (act._cwds)


def slope(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """(per-second slope, r squared) of a least-squares line, or None with fewer than 2 distinct times."""
    n = len(points)
    if n < 2:
        return None
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    if sxx == 0:
        return None
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points)
    syy = sum((p[1] - my) ** 2 for p in points)
    b = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy else 1.0
    return b, r2


ROOMY_PCT = 25  # no "full in N days" while more than this much of the disk is free (ORCH-3888)


def days_to_full(
    history: list[dict], disk_id: str, free_now: float, now: float, free_pct: float | None = None
) -> float | None:
    """Days until the disk is full at the last 6 hours' pace; None unless it shrinks steadily (at least 12 points
    over an hour or more, r^2 >= 0.5) and at most ROOMY_PCT of it is free: one big build on a roomy disk is a
    steep line, not a full disk (10 Dec: "full within 2 days" at 171 GB free). Otherwise the page shows only
    'x GB free' (concept §10)."""
    if free_pct is not None and free_pct > ROOMY_PCT:
        return None
    s = _trend(history, disk_id, free_now, now)
    if not s or s[0] >= 0 or s[1] < 0.5:
        return None
    return round(free_now / (-s[0] * 86400), 1)


def _trend(history: list[dict], disk_id: str, free_now: float, now: float) -> tuple[float, float] | None:
    """slope() of the free space over the last 6 hours, or None with too little history to say anything."""
    pts = [
        (r["t"], r["disks"][disk_id])
        for r in history
        if r.get("t", 0) >= now - TREND_WINDOW_S and isinstance((r.get("disks") or {}).get(disk_id), (int, float))
    ]
    pts.append((now, free_now))
    if len(pts) < 12 or pts[-1][0] - pts[0][0] < 3600:
        return None
    return slope(pts)


UNSTEADY_CALM_DAYS = 14  # an unsteady line ends a warning only when it points this far out


def days_eased(
    history: list[dict], disk_id: str, free_now: float, now: float, free_pct: float | None = None
) -> float | None:
    """What may END a "full in N days" warning when days_to_full has no number (ORCH-6304: a warning of 23 Dec
    stayed for three days, "no guess" counted as "not known"): infinity when the disk is roomy or does not shrink,
    also when it shrinks unsteadily but UNSTEADY_CALM_DAYS or more out. None otherwise: an unsteady line near the
    limit would end a real warning and raise it again minutes later. It never starts a warning."""
    if free_pct is not None and free_pct > ROOMY_PCT:
        return math.inf
    s = _trend(history, disk_id, free_now, now)
    if not s:
        return None
    if s[0] >= 0:
        return math.inf
    days = free_now / (-s[0] * 86400)
    return days if s[1] >= 0.5 or days >= UNSTEADY_CALM_DAYS else None


def computer_values(ctx: Ctx) -> dict:
    s = ctx.sample
    return {
        "cpu_pct": s.cpu_pct,
        "memory_pct": s.memory_pct,
        "load_per_core": s.load_per_core,
        "helpers": ctx.helpers,
        "swap_gb": round(s.swap_used_gb, 2) if s.swap_used_gb is not None else None,
        "file_events_gb": s.file_events_gb,
        "down": 0,
    }


def remote_values(look: dict | None) -> dict:
    """An other computer's numbers. Down: only `down` = 1, every other number None (its rules neither fire nor
    clear). A stopped VM (never started by Monitor) or one not looked at yet: nothing at all."""
    state = (look or {}).get("state")
    s = (look or {}).get("sample")
    if state == "up" and s is not None:
        return {
            "cpu_pct": s.cpu_pct,
            "memory_pct": s.memory_pct,
            "load_per_core": s.load_per_core,
            "helpers": None,
            "swap_gb": round(s.swap_used_gb, 2) if s.swap_used_gb is not None else None,
            "down": 0,
        }
    none = dict.fromkeys(("cpu_pct", "memory_pct", "load_per_core", "helpers", "swap_gb"))
    return {**none, "down": 1 if state == "down" else None}


def disk_values(d: Disk, ctx: Ctx) -> dict:
    return {
        "free_gb": round(d.free_gb, 1),
        "free_pct": d.free_pct,
        "days_to_full": days_to_full(ctx.history, d.id, d.free_gb, ctx.now, d.free_pct),
    }


def disk_eases(d: Disk, ctx: Ctx, history_id: str) -> dict:
    return {"days_to_full": days_eased(ctx.history, history_id, d.free_gb, ctx.now, d.free_pct)}


def _disks_for(sel: str, ds: list[Disk], orch_id: str | None) -> list[Disk]:
    if sel == "orch":
        return [d for d in ds if d.id == orch_id][:1]
    if sel == "*":
        return list(ds)
    if sel == "external":
        return [d for d in ds if d.external]
    return [d for d in ds if d.id == sel]


ARGS_SEARCHED = 1000  # ORCH-3995: a rule's pattern reads at most this much of each command line, every tick


def program_members(rule: dict, ctx: Ctx) -> list[dict]:
    """The programs a program rule sees now, each {pid, start, name, memory_gb, cpu, age_s, ticket, run, ended}.
    Protected programs are never members. started_by orch: only programs with a launch record."""
    w = rule["watch"]
    pat = re.compile(w["programs"])
    only_ticket = w.get("ticket")
    out = []
    for p in ctx.sample.procs:
        if not pat.search(p.name) and not pat.search(p.args[:ARGS_SEARCHED]):
            continue
        if protected(p, ctx.helper_pids):
            continue
        rec = owner_of(p, ctx.owned, ctx.now)
        if rec is None and (w.get("started_by", "orch") == "orch" or open_app(p)):
            continue  # a wider rule still never touches the person's open apps (owner's guard rails, ORCH-3577)
        if only_ticket and (rec or {}).get("ticket") != only_ticket:
            continue
        out.append(
            {
                "pid": p.pid,
                "start": started_at(p, ctx.now),
                "name": p.name,
                "memory_gb": round(p.rss_mb / 1024, 2),
                "cpu": p.cpu,
                "age_s": p.age_s,
                "ticket": (rec or {}).get("ticket"),
                "run": (rec or {}).get("run"),
                "ended": (rec or {}).get("run_ended"),
            }
        )
    return out


def gone_members(rule: dict, ctx: Ctx, have: set) -> list[dict]:
    """Leftovers without a launch record: programs that run from a deleted helper copy or test folder
    (owned.deleted_copy_programs, ORCH-4025), as members of the "deleted copy" group (ticket None). A rule that
    watches one ticket gets none: such a program has no ticket, so it is never that ticket's (ORCH-5480)."""
    if not ctx.copy_roots or rule["watch"].get("ticket"):
        return []
    pat = re.compile(rule["watch"]["programs"])
    out = []
    for p, gone in deleted_copy_programs(ctx.sample.procs, ctx.helper_pids, ctx.copy_roots, ctx.now):
        if p.pid in have or not (pat.search(p.name) or pat.search(p.args)):
            continue
        out.append(
            {
                "pid": p.pid,
                "start": started_at(p, ctx.now),
                "name": p.name,
                "memory_gb": round(p.rss_mb / 1024, 2),
                "cpu": p.cpu,
                "age_s": p.age_s,
                "ticket": None,
                "run": None,
                "ended": ctx.now - (p.age_s or 0),
                "gone": gone,
            }
        )
    return out


def busiest(ctx: Ctx, st: dict, at_least: float = 150.0) -> dict | None:
    """The ticket whose helper programs use the most processor now (percent of one core, together), when that is
    more than `at_least`: {ticket, members, cpu_pct, names}. A rule on the whole computer offers to slow it down.
    Programs that are slowed down, or were given full speed by hand, are not offered again."""
    rule = {"watch": {"programs": ".", "started_by": "orch"}}
    done = {r["pid"] for k in ("lowered", "kept_up") for r in (st.get(k) or {}).values()}
    by: dict = {}
    for m in program_members(rule, ctx):
        if m["pid"] in done:
            continue
        by.setdefault(m["ticket"], []).append(m)
    top = max(by.items(), key=lambda kv: sum(m["cpu"] for m in kv[1]), default=None)
    if top is None or sum(m["cpu"] for m in top[1]) < at_least:
        return None
    ms = sorted(top[1], key=lambda m: -m["cpu"])
    names = list(dict.fromkeys(m["name"] for m in ms))[:3]
    return {"ticket": top[0], "members": ms, "cpu_pct": round(sum(m["cpu"] for m in ms)), "names": names}


def program_values(members: list[dict], now: float) -> dict:
    left = [m for m in members if m.get("ended") and now - m["ended"] >= LEFTOVER_AFTER_S]
    return {
        "count": len(members),
        "memory_gb": round(sum(m["memory_gb"] for m in members), 2),
        "cpu_pct": round(sum(m["cpu"] for m in members), 1),
        "oldest_min": round(max((m["age_s"] or 0 for m in members), default=0) / 60, 1),
        "leftover": len(left),
    }


def remote_targets(rule: dict, ctx: Ctx) -> list[dict]:
    """A rule on other computers ("others" or one name): their computer or their disks. A computer that does not
    answer has no disk targets, so their alerts go quiet until it answers again (only `down` speaks)."""
    comp = rule.get("computer")
    kind = kind_of(rule["watch"])
    out = []
    for c in ctx.computers:
        name = c["name"]
        if comp not in ("others", name):
            continue
        look = ctx.looks.get(name)
        if kind == "computer":
            if (look or {}).get("state") == "down" and rule["when"]["metric"] != "down":
                continue  # quiet while it does not answer: its episode and alert end (loop: targets that went away)
            out.append({"key": f"computer:{name}", "kind": kind, "label": name, "computer": name,
                        "values": remote_values(look)})  # fmt: skip
            continue
        s = (look or {}).get("sample")
        if kind != "disk" or (look or {}).get("state") != "up" or s is None:
            continue
        for d in _disks_for(rule["watch"]["disk"], s.disks, None):
            hid = f"{name}/{d.id}"
            out.append(
                {
                    "key": f"disk:{hid}",
                    "kind": kind,
                    "label": f"{name} {d.label}",
                    "computer": name,
                    "values": {
                        "free_gb": round(d.free_gb, 1),
                        "free_pct": d.free_pct,
                        "days_to_full": days_to_full(ctx.history, hid, d.free_gb, ctx.now, d.free_pct),
                    },
                    "eases": disk_eases(d, ctx, hid),
                }
            )
    return out


def build(rule: dict, ctx: Ctx) -> list[dict]:
    """The targets one rule looks at now."""
    w = rule["watch"]
    kind = kind_of(w)
    if rule.get("computer", "this") != "this":
        return remote_targets(rule, ctx)
    if kind == "computer":
        return [{"key": "computer:this", "kind": kind, "label": "This computer", "values": computer_values(ctx)}]
    if kind == "disk":
        return [
            {
                "key": f"disk:{d.id}",
                "kind": kind,
                "label": d.label,
                "values": disk_values(d, ctx),
                "eases": disk_eases(d, ctx, d.id),
            }
            for d in _disks_for(w["disk"], ctx.sample.disks, ctx.orch_disk)
        ]
    if kind == "folders":
        m = ctx.folders.get(w["folders"])
        if m is None:
            return []
        return [{"key": f"folders:{w['folders']}", "kind": kind, "label": w["folders"], "values": dict(m)}]
    if kind == "service":
        up = ctx.services.get(w["service"])
        if up is None:
            return []
        return [
            {"key": f"service:{w['service']}", "kind": kind, "label": w["service"], "values": {"down": 0 if up else 1}}
        ]
    members = program_members(rule, ctx)
    if rule["when"]["metric"] == "leftover":
        members = [m for m in members if m.get("ended") and ctx.now - m["ended"] >= LEFTOVER_AFTER_S]
        members += gone_members(rule, ctx, {m["pid"] for m in members})
    if w.get("started_by", "orch") == "orch" and rule.get("tell", "starter") == "starter":
        groups: dict = {}
        for m in members:
            groups.setdefault(m["ticket"], []).append(m)
        return [
            {
                "key": f"programs:{rule['id']}:{t}",
                "kind": kind,
                "label": w["programs"],
                "ticket": t,
                "values": program_values(ms, ctx.now)
                | ({"leftover": len(ms)} if rule["when"]["metric"] == "leftover" else {}),
                "members": ms,
            }
            for t, ms in sorted(groups.items(), key=lambda x: str(x[0]))
        ]
    return [
        {
            "key": f"programs:{rule['id']}",
            "kind": kind,
            "label": w["programs"],
            "values": program_values(members, ctx.now),
            "members": members,
        }
    ]


def needs_programs(rule: dict) -> bool:
    """A rule on this computer's programs: without the program list it can not be judged."""
    return rule.get("computer", "this") == "this" and kind_of(rule["watch"]) == "programs"


def service_up(svc: dict, procs) -> bool | None:
    """Does this service answer? procs None: the program list could not be read, so a service known by its
    program is unknown (None) unless its port answers."""
    unread = "process" in svc and procs is None
    if "process" in svc:
        pat = re.compile(svc["process"])
        if any(pat.search(p.name) or pat.search(p.args) for p in procs or ()):
            return True
        if "port" not in svc:
            return None if unread else False
    try:
        with socket.create_connection(("127.0.0.1", svc["port"]), timeout=1):
            return True
    except OSError:
        return None if unread else False

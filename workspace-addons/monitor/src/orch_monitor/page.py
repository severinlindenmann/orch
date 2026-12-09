"""The Monitor page's model (ORCH-3562, M2, owner pick: page C, Lean numbers).

`build(status)` turns the plain status (`orch monitor status --json`, schema orch.monitor.status/1, docs/monitor.md)
into what `web/monitor.js` draws, words included, so the page only places text (textContent) and never words
anything itself. Per computer: the one sentence first, the four numbers (processor busy, memory pressure, disk free
with days to full, helpers), the rest behind Details (load, swap, processes, every disk inside and external), the
helpers by ticket, what can go, what happened; then the rules with their last action and the every-computer overview.

Pure: no files, no clock, no processes. Stops and rule switches are clicks the dashboard runs as the person
(`orch monitor act <verb> --by <person> -- <target>`): verbs `stop` (a group id), `clean` (a computer:entry),
`on` / `off` (a rule id).
"""

from __future__ import annotations

from typing import Any

from . import words as w

SCHEMA = "orch.monitor.page/1"
FEED_MAX = 8
HELPERS_SHOWN = 6

KIND_LINE = {
    "this": "this computer",
    "vm": "virtual computer",
    "server": "server",
}
REACH_LINE = {"ssh": "reached with SSH", "winvm": "reached with winvm"}
MAY_LINE = {
    "own": "Rules may: stop and clean what helpers started",
    "wider": "Rules may: stop and clean by your rules",
    "tell": "Rules may: only warn and suggest",
}
STATE_PILL = {"on": ("On", "done"), "trying": ("Trying", "needs"), "off": ("Off", "")}


def _pct(v: float | int | None) -> int:
    return max(0, min(100, round(float(v or 0))))


def _number(label: str, value: str, pct: float, tone: str, trend, note: str | None = None, spark: str = "") -> dict:
    n = {"label": label, "value": value, "pct": _pct(pct), "tone": tone}
    if trend:
        n["trend"] = [round(float(x), 1) for x in trend][-60:]
        n["trend_label"] = spark or f"{label}, last hour"
    if note:
        n["note"] = note
    return n


def numbers(c: dict[str, Any]) -> list[dict[str, Any]]:
    """The Lean four (q11): processor busy, memory pressure, disk free (+ days to full), helpers."""
    cpu, mem = c.get("cpu") or {}, c.get("memory") or {}
    disk = w.main_disk(c)
    total = float(mem.get("total_gb") or 0)
    mem_pct = 100.0 * float(mem.get("used_gb") or 0) / total if total else 0
    pressure = {"high": "under pressure", "medium": "a bit tight"}.get(mem.get("pressure") or "", None)
    out = [
        _number("Processor", f"{_pct(cpu.get('busy'))}%", cpu.get("busy") or 0, w.cpu_tone(cpu.get("busy")),
                cpu.get("trend")),
        _number("Memory", w.memory_value(mem) if total else "—", mem_pct, w.memory_tone(mem), mem.get("trend"),
                note=f"Memory is {pressure}" if pressure else None),
    ]
    if disk:
        days = w.days_word(disk.get("full_in_days"))
        out.append(_number("Disk", w.disk_value(disk), 100 - w.disk_free_pct(disk), w.disk_tone(disk), disk.get("trend"),
                           note=f"Full {days} at this pace" if days else None, spark="Disk, last week"))
    h = c.get("helpers") or {}
    wait = int(h.get("waiting") or 0)
    out.append({"label": "Helpers", "value": w.helpers_value(h), "tone": w.FULL if wait else w.CALM,
                "note": "New helper starts wait" if wait else None})
    if not out[-1]["note"]:
        out[-1].pop("note")
    if h.get("trend"):
        out[-1]["trend"] = [int(x) for x in h["trend"]][-60:]
        out[-1]["trend_label"] = "Helpers running, last hour"
    return out


def details(c: dict[str, Any]) -> list[dict[str, str]]:
    """Behind Details: load, swap, processes, then every disk of the computer (inside and external, q13)."""
    cpu, mem = c.get("cpu") or {}, c.get("memory") or {}
    facts = []
    if cpu.get("load") is not None:
        facts.append({"label": "Load", "value": f"{cpu['load']:g} of {cpu.get('cores') or '?'} cores"})
    if mem.get("swap_gb") is not None:
        facts.append({"label": "Swap in use", "value": w.gb(mem["swap_gb"])})
    if c.get("processes") is not None:
        facts.append({"label": "Programs running", "value": f"{int(c['processes'])}"})
    for d in c.get("disks") or []:
        label = (d.get("label") or d.get("name") or d.get("mount") or "Disk") + (" (external)" if d.get("external") else "")
        days = w.days_word(d.get("full_in_days"))
        value = f"{w.gb(d.get('free_gb'))} free of {w.gb(d.get('total_gb'))}" + (f", full {days}" if days else "")
        facts.append({"label": label, "value": value, "tone": w.disk_tone(d)})
    return facts


def _share(used, free) -> float:
    """How much of what is left on the disk a ticket's helpers took: used / (used + free)."""
    u = float(used or 0)
    return 100 * u / (u + free) if u + free > 0 else 0


def helpers(status: dict[str, Any], cid: str) -> dict[str, Any]:
    groups = [g for g in status.get("groups") or [] if g.get("computer") == cid]
    groups.sort(key=lambda g: (not g.get("can_stop"), -float(g.get("memory_gb") or 0)))
    comp = next((c for c in status.get("computers") or [] if c.get("id") == cid), {})
    mem_total = float((comp.get("memory") or {}).get("total_gb") or 0)
    disk = w.main_disk(comp) or {}
    free = float(disk.get("free_gb") or 0)
    rows = []
    for g in groups[:HELPERS_SHOWN]:
        mem = float(g.get("memory_gb") or 0)
        mem_pct = 100 * mem / mem_total if mem_total else 0
        row = {
            "id": g["id"],
            "ticket": g.get("ticket"),
            "title": g.get("title") or "",
            "programs": w.group_programs(g),
            "since": g.get("since"),
            "left_over": bool(g.get("run_done")),
            "bars": [
                {"label": "Processor", "value": f"{_pct(g.get('cpu'))}%", "pct": _pct(g.get("cpu")),
                 "tone": w.cpu_tone(g.get("cpu"))},
                {"label": "Memory", "value": w.gb(mem), "pct": _pct(mem_pct),
                 "tone": w.NEAR if mem_pct >= 40 else w.CALM},
                {"label": "Disk", "value": w.gb(g.get("disk_gb")), "pct": _pct(_share(g.get("disk_gb"), free)),
                 "tone": w.CALM},
            ],
        }
        if g.get("can_stop"):
            row["action"] = {"label": w.stop_label(g, short=True), "verb": "stop", "target": g["id"]}
        rows.append(row)
    others = next((o for o in status.get("others") or [] if o.get("computer") == cid), None)
    other = None
    if others:
        names = list(others.get("names") or [])[:2]
        rest = int(others.get("count") or 0) - len(names)
        who = ", ".join(names) + (f" and {rest} other programs" if rest > 0 else "") if names else w.count_word(rest, "program")
        other = {"title": "Not from orch", "text": f"{who} · {w.gb(others.get('memory_gb'))} memory", "tag": "yours"}
    meta = f"{w.count_word(len(groups), 'ticket')}" + (f" · {len(rows)} shown" if len(groups) > len(rows) else "")
    return {"rows": rows, "other": other, "meta": meta}


def can_go(status: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    out = []
    for e in status.get("can_go") or []:
        if e.get("computer") != cid:
            continue
        what = w.ENTRY_WORDS.get(e.get("entry"), "orch folders")
        row = {"id": f"{cid}:{e.get('entry')}", "text": f"{int(e.get('count') or 0)} {what}", "size": w.gb(e.get("gb")),
               "note": "Monitor removes these by itself" if e.get("auto") else "Removed only when you say so"}
        if not e.get("auto"):
            row["action"] = {"label": "Remove", "verb": "clean", "target": f"{cid}:{e.get('entry')}"}
        out.append(row)
    return out


def feed(status: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    acts = [a for a in status.get("actions") or [] if a.get("computer") in (cid, None)]
    acts.sort(key=lambda a: a.get("at") or "", reverse=True)
    return [{"at": a.get("at"), "text": a.get("text") or "", "ticket": a.get("ticket")} for a in acts[:FEED_MAX]]


def rules(status: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for r in status.get("rules") or []:
        state = r.get("state") or "off"
        pill, tone = STATE_PILL.get(state, STATE_PILL["off"])
        row = {
            "id": r["id"],
            "title": r.get("title") or r["id"],
            "state": state,
            "pill": pill,
            "pill_tone": tone,
            "then": f"When {r.get('when')}: {r.get('then')}." if r.get("when") and r.get("then") else "",
            "who": "Built in" if r.get("builtin") else (f"Set up by the helper on {r['made_by']}" if r.get("made_by") else ""),
        }
        last = r.get("last")
        if last and last.get("text"):
            row["last"] = {"at": last.get("at"), "text": last["text"]}
        if state == "trying":
            row["action"] = {"label": "Turn on", "verb": "on", "target": r["id"]}
        elif state == "on":
            row["action"] = {"label": "Turn off", "verb": "off", "target": r["id"]}
        else:
            row["action"] = {"label": "Turn on", "verb": "on", "target": r["id"]}
        rows.append(row)
    on = sum(1 for r in rows if r["state"] == "on")
    trying = sum(1 for r in rows if r["state"] == "trying")
    meta = f"{on} on" + (f", {trying} trying" if trying else "")
    return {"rows": rows, "meta": meta, "count": len(rows)}


def overview(status: dict[str, Any]) -> list[dict[str, Any]]:
    """One card per computer (draft monitor-computers): state pill, how it is reached, three bars, what rules may do."""
    cards = []
    for c in status.get("computers") or []:
        kind = c.get("kind") or "this"
        reach = REACH_LINE.get((c.get("reach") or "").split(":")[0], "")
        line = " · ".join(x for x in (KIND_LINE.get(kind, kind), reach, "production" if c.get("production") else "") if x)
        card = {"id": c["id"], "name": c.get("name") or c["id"], "line": line, "up": bool(c.get("up", True))}
        may = c.get("may") or ("tell" if c.get("production") else "own")
        card["may"] = MAY_LINE.get(may, MAY_LINE["tell"])
        if not card["up"]:
            card["pill"], card["tone"] = "Off", w.CALM
            card["note"] = "Not answering."
            card["last_seen"] = c.get("last_seen")
            cards.append(card)
            continue
        cpu, mem = c.get("cpu") or {}, c.get("memory") or {}
        total = float(mem.get("total_gb") or 0)
        mem_pct = 100 * float(mem.get("used_gb") or 0) / total if total else 0
        bars = [
            {"label": "Processor", "value": f"{_pct(cpu.get('busy'))}%", "pct": _pct(cpu.get("busy")), "tone": w.cpu_tone(cpu.get("busy"))},
            {"label": "Memory", "value": f"{_pct(mem_pct)}%", "pct": _pct(mem_pct), "tone": w.memory_tone(mem)},
        ]
        for d in c.get("disks") or []:
            used = 100 - w.disk_free_pct(d)
            name = "Disk" if len(c.get("disks") or []) == 1 else f"Disk {d.get('label') or d.get('name') or d.get('mount')}"
            bars.append({"label": name, "value": f"{_pct(used)}%", "pct": _pct(used), "tone": w.disk_tone(d)})
        card["bars"] = bars
        tone = w.worst(*(b["tone"] for b in bars))
        card["tone"] = tone
        if tone == w.CALM:
            card["pill"] = "Working"
        else:
            worst_bar = next(b for b in bars if b["tone"] == tone)
            card["pill"] = f"{worst_bar['label']} {worst_bar['value']}"
        cards.append(card)
    return cards


def build(status: dict[str, Any]) -> dict[str, Any]:
    comps = status.get("computers") or []
    views = {}
    for c in comps:
        cid = c["id"]
        views[cid] = {
            "sentence": w.sentence(status, c),
            "numbers": numbers(c) if c.get("up", True) else [],
            "details": details(c) if c.get("up", True) else [],
            "helpers": helpers(status, cid),
            "can_go": can_go(status, cid),
            "feed": feed(status, cid),
        }
    return {
        "schema": SCHEMA,
        "generated_at": status.get("generated_at"),
        "paused": bool(status.get("paused")),
        "computers": [{"id": c["id"], "name": c.get("name") or c["id"]} for c in comps],
        "views": views,
        "rules": rules(status),
        "overview": overview(status) if len(comps) > 1 else [],
    }

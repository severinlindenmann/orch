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


def _pct(v: float | None) -> int:
    return max(0, min(100, round(float(v or 0))))


def _number(label: str, value: str, pct: float, tone: str, trend, note: str | None = None, spark: str = "") -> dict:
    n = {"label": label, "value": value, "pct": _pct(pct), "tone": tone}
    if trend:
        n["trend"] = [round(float(x), 1) for x in trend][-60:]
        n["trend_label"] = spark or f"{label}, last hour"
    if note:
        n["note"] = note
    return n


STATE = {
    "Processor": {w.CALM: "Fine", w.NEAR: "Busy", w.FULL: "Very busy"},
    "Memory": {w.CALM: "Fine", w.NEAR: "Getting tight", w.FULL: "Nearly full"},
    "Disk": {w.CALM: "Fine", w.NEAR: "Getting full", w.FULL: "Nearly full"},
    "Helpers": {w.CALM: "Fine", w.NEAR: "Fine", w.FULL: "New ones wait"},
}
PCT_LIMIT = 90  # the built-in hold rules: processor and memory above 90 for 5 minutes
DISK_LIMIT_GB = 20  # the built-in "Disk getting full" rule: under 20 GB free


def _tile(n: dict[str, Any], big: str, unit: str, sub: str | None, chart: dict[str, Any]) -> dict[str, Any]:
    """The live card's tile (ORCH-3681): a big number with its unit, one state word, a line under it and what its
    chart draws (`chart.key` in the page's `ranges`, a fixed scale `max`, the rule's `limit`)."""
    n.update(big=big, unit=unit, state=STATE[n["label"]].get(n["tone"], "Fine"), chart=chart)
    if sub:
        n["sub"] = sub
    return n


def numbers(c: dict[str, Any], hold: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The Lean four (q11): processor busy, memory pressure, disk free (+ days to full), helpers.

    While new helpers wait for the processor or the memory, that tile says so: the hold has its own rule (load per
    core, pressure), so the number on the tile alone can look fine."""
    cpu, mem = c.get("cpu") or {}, c.get("memory") or {}
    disk = w.main_disk(c)
    busy, mem_pct = cpu.get("busy"), w.memory_pct(mem)
    pressure = {"high": "under pressure", "medium": "a bit tight"}.get(mem.get("pressure") or "", None)
    out = [
        _number(
            "Processor",
            "—" if busy is None else f"{_pct(busy)}%",
            busy or 0,
            w.cpu_tone(busy),
            cpu.get("trend"),
        ),
        _number(
            "Memory",
            "—" if mem_pct is None else w.memory_value(mem),
            mem_pct or 0,
            w.memory_tone(mem),
            mem.get("trend"),
            note=f"Memory is {pressure}" if pressure else None,
        ),
    ]
    if disk:
        days = w.days_word(disk.get("full_in_days"))
        out.append(
            _number(
                "Disk",
                w.disk_value(disk),
                100 - w.disk_free_pct(disk),
                w.disk_tone(disk),
                disk.get("trend"),
                note=f"Full {days} at this pace" if days else None,
                spark="Disk, last week",
            )
        )
    h = c.get("helpers") or {}
    wait = int(h.get("waiting") or 0)
    out.append(
        {
            "label": "Helpers",
            "value": w.helpers_value(h),
            "tone": w.FULL if wait else w.CALM,
            "note": "New helper starts wait" if wait else None,
        }
    )
    if not out[-1]["note"]:
        out[-1].pop("note")
    if h.get("trend"):
        out[-1]["trend"] = [int(x) for x in h["trend"]][-60:]
        out[-1]["trend_label"] = "Helpers running, last hour"
    _tile(
        out[0],
        "—" if busy is None else str(_pct(busy)),
        "" if busy is None else "%",
        None if busy is None else "busy",
        {"key": "cpu", "max": 100, "limit": PCT_LIMIT},
    )
    _tile(
        out[1],
        "—" if mem_pct is None else str(_pct(mem_pct)),
        "" if mem_pct is None else "%",
        None if mem_pct is None else w.memory_value(mem) + " used",
        {"key": "mem", "max": 100, "limit": PCT_LIMIT},
    )
    for tile, value in ((out[0], busy), (out[1], mem_pct)):
        if value is None and tile["tone"] == w.CALM:  # memory pressure alone still warns
            tile["state"] = w.UNKNOWN
    if disk:
        size = float(disk.get("total_gb") or 0)
        free = float(disk.get("free_gb") or 0)
        days = w.days_word(disk.get("full_in_days"))
        sub = (f"of {w.gb(size)}" if size else "") + (f" · full {days}" if days else "")
        _tile(
            out[2],
            w.gb(free).removesuffix(" GB"),
            "GB free",
            sub.strip(" ·") or None,
            {
                "key": "disk_free_gb",
                "max": round(size or max(free, 1), 1),
                "limit": DISK_LIMIT_GB,
                "now": round(free, 1),
            },
        )
    run = int(h.get("running") or 0)
    _tile(
        out[-1],
        str(run),
        "running",
        f"{wait} wait to start" if wait else None,
        {"key": "helpers", "max": 4, "limit": None},
    )
    if (hold or {}).get("on") and c.get("id") == "this" and hold.get("why") != "disk":
        tile = out[0 if hold.get("why") == "processor" else 1]
        if tile["tone"] != w.FULL:  # "Nearly full" already explains it
            tile.update(tone=w.FULL, state="Helpers wait")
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
        label = (d.get("label") or d.get("name") or d.get("mount") or "Disk") + (
            " (external)" if d.get("external") else ""
        )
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
                {
                    "label": "Processor",
                    "value": f"{_pct(g.get('cpu'))}%",
                    "pct": _pct(g.get("cpu")),
                    "tone": w.cpu_tone(g.get("cpu")),
                },
                {
                    "label": "Memory",
                    "value": w.gb(mem),
                    "pct": _pct(mem_pct),
                    "tone": w.NEAR if mem_pct >= 40 else w.CALM,
                },
                {
                    "label": "Disk",
                    "value": w.gb(g.get("disk_gb")),
                    "pct": _pct(_share(g.get("disk_gb"), free)),
                    "tone": w.CALM,
                },
            ],
        }
        if g.get("slowed"):
            row["note"] = "Slowed down"
            row["action"] = {"label": "Full speed again", "verb": "raise", "target": g["slowed"]}
        elif g.get("can_lower"):
            row["action"] = {"label": "Slow down", "verb": "lower", "target": g["can_lower"]}
        elif g.get("can_stop"):
            row["action"] = {"label": w.stop_label(g, short=True), "verb": "stop", "target": g["id"]}
        rows.append(row)
    others = next((o for o in status.get("others") or [] if o.get("computer") == cid), None)
    other = None
    if others:
        names = list(others.get("names") or [])[:2]
        rest = int(others.get("count") or 0) - len(names)
        who = (
            ", ".join(names) + (f" and {rest} other programs" if rest > 0 else "")
            if names
            else w.count_word(rest, "program")
        )
        other = {"title": "Not from orch", "text": f"{who} · {w.gb(others.get('memory_gb'))} memory", "tag": "yours"}
    meta = f"{w.count_word(len(groups), 'ticket')}" + (f" · {len(rows)} shown" if len(groups) > len(rows) else "")
    return {"rows": rows, "other": other, "meta": meta}


def can_go(status: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    out = []
    for e in status.get("can_go") or []:
        if e.get("computer") != cid:
            continue
        what = w.ENTRY_WORDS.get(e.get("entry"), "orch folders")
        target = e.get("target") or f"{cid}:{e.get('entry')}"
        row = {
            "id": target,
            "text": f"{int(e.get('count') or 0)} {what}",
            "size": w.gb(e.get("gb")),
            "note": "Monitor removes these by itself" if e.get("auto") else "Removed only when you say so",
        }
        if not e.get("auto"):
            row["action"] = {"label": "Remove", "verb": "clean", "target": target}
        out.append(row)
    return out


def feed(status: dict[str, Any], cid: str) -> list[dict[str, Any]]:
    acts = [a for a in status.get("actions") or [] if a.get("computer") in (cid, None)]
    acts.sort(key=lambda a: a.get("at") or "", reverse=True)
    out: list[dict[str, Any]] = []
    for a in acts:
        text = a.get("text") or ""
        if out and out[-1]["text"] == text:  # the same line again right after: one row with "2×"
            out[-1]["times"] = out[-1].get("times", 1) + 1
            continue
        out.append({"at": a.get("at"), "text": text, "ticket": a.get("ticket")})
        if len(out) >= FEED_MAX:
            break
    return out


def rules(status: dict[str, Any]) -> dict[str, Any]:
    """The Rules card. A rule for another computer shows only when that computer is connected (ORCH-5054); the card
    says in one line how many wait."""
    others = {c.get("id") for c in status.get("computers") or []} - {"this"}
    rows, hidden = [], 0
    for r in status.get("rules") or []:
        comp = r.get("computer") or "this"
        if comp != "this" and not (others if comp == "others" else comp in others):
            hidden += 1
            continue
        state = r.get("state") or "off"
        pill, tone = STATE_PILL.get(state, STATE_PILL["off"])
        row = {
            "id": r["id"],
            "title": r.get("title") or r["id"],
            "state": state,
            "pill": pill,
            "pill_tone": tone,
            "then": (
                f"When {r.get('when')}: {r.get('then')}."
                if isinstance(r.get("when"), str) and isinstance(r.get("then"), str)
                else str(r.get("describe") or "")
            ),
            "who": "" if r.get("builtin") or not r.get("made_by") else f"Set up by the helper on {r['made_by']}",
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
    out = {"rows": rows, "meta": meta, "count": len(rows)}
    if hidden:
        one = hidden == 1
        out["more"] = (
            f"{hidden} more {'rule is' if one else 'rules are'} for another computer. "
            f"{'It shows' if one else 'They show'} here once one is connected."
        )
    return out


def overview(status: dict[str, Any]) -> list[dict[str, Any]]:
    """One card per computer (draft monitor-computers): state pill, how it is reached, three bars, what rules may do."""
    cards = []
    for c in status.get("computers") or []:
        kind = c.get("kind") or "this"
        reach = REACH_LINE.get((c.get("reach") or "").split(":")[0], "")
        line = " · ".join(
            x for x in (KIND_LINE.get(kind, kind), reach, "production" if c.get("production") else "") if x
        )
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
        busy, mem_pct = cpu.get("busy"), w.memory_pct(mem)
        bars = [
            {
                "label": "Processor",
                "value": w.UNKNOWN if busy is None else f"{_pct(busy)}%",
                "pct": None if busy is None else _pct(busy),
                "tone": w.cpu_tone(busy),
            },
            {
                "label": "Memory",
                "value": w.UNKNOWN if mem_pct is None else f"{_pct(mem_pct)}%",
                "pct": None if mem_pct is None else _pct(mem_pct),
                "tone": w.memory_tone(mem),
            },
        ]
        for d in c.get("disks") or []:
            used = 100 - w.disk_free_pct(d)
            name = (
                "Disk"
                if len(c.get("disks") or []) == 1
                else f"Disk {d.get('label') or d.get('name') or d.get('mount')}"
            )
            bars.append({"label": name, "value": f"{_pct(used)}%", "pct": _pct(used), "tone": w.disk_tone(d)})
        card["bars"] = bars
        tone = w.worst(*(b["tone"] for b in bars))
        card["tone"] = tone
        if tone == w.CALM and w.missing_numbers(c):
            card["pill"], card["tone"] = "Numbers missing", "unknown"
        elif tone == w.CALM:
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
            "numbers": numbers(c, status.get("hold")) if c.get("up", True) else [],
            "details": details(c) if c.get("up", True) else [],
            "helpers": helpers(status, cid),
            "can_go": can_go(status, cid),
            "feed": feed(status, cid),
        }
        if c.get("ranges"):
            views[cid]["ranges"] = c["ranges"]
    return {
        "schema": SCHEMA,
        "generated_at": status.get("generated_at"),
        "paused": bool(status.get("paused")),
        "computers": [{"id": c["id"], "name": c.get("name") or c["id"]} for c in comps],
        "views": views,
        "rules": rules(status),
        "overview": overview(status) if len(comps) > 1 else [],
    }


# ---- M1's documents (api.py: status, rules, actions, history) -> the page's input above ----

PRESSURE = {"normal": "low", "warn": "medium", "critical": "high"}
DO_WORDS = {
    "lower": "Slowed down",
    "raise": "Full speed again",
    "stop": "Stopped",
    "clean": "Removed",
    "hold_starts": "New helper starts wait",
    "tell": "Told",
    "suggest": "Suggested",
    "clear": "Cleared",
    "post-check": "Checked after",
}


RULE_GONE = "A rule that was removed"  # its name is in no line any more; never its id (ORCH-6729)


def _rule_titles(rules_doc: dict | None) -> dict:
    return {r.get("id"): r.get("title") or r.get("id") for r in (rules_doc or {}).get("rules") or []}


def _action_text(a: dict, titles: dict) -> str:
    """M1's audit rows carry numbers; a row without words gets plain ones here."""
    if a.get("text"):
        return str(a["text"])
    title = titles.get(a.get("rule")) or a.get("title") or RULE_GONE
    if a.get("skipped"):
        return f"{title}: nothing done ({a['skipped']})."
    what = DO_WORDS.get(a.get("do"), str(a.get("do") or "Acted").capitalize())
    names = ", ".join(a.get("names") or [])
    n = a.get("stopped") or a.get("count")
    if a.get("do") in ("lower", "raise") and names:
        what += f": {names}"
    elif a.get("do") == "stop" and (names or n):
        what = f"Stopped {n or ''} {names}".replace("  ", " ").strip()
        if a.get("memory_gb"):
            what += f", {w.gb(a['memory_gb'])} memory"
    elif a.get("do") == "clean" and (a.get("freed_gb") or a.get("gb")):
        what = f"Removed {w.ENTRY_WORDS.get(a.get('entry'), 'orch folders')}, {w.gb(a.get('freed_gb') or a.get('gb'))}"
    if a.get("try"):
        what = "Try run, would have: " + what[0].lower() + what[1:]
    tail = f" ({a['target']})" if a.get("target") not in (None, "", "this") else ""
    return f"{title}: {what}{tail}."


def from_api(
    status: dict,
    rules_doc: dict | None = None,
    actions_doc: dict | None = None,
    history: dict | None = None,
    ranges: dict | None = None,
) -> dict:
    """M1's `orch.monitor.status/1` + `rules/1` + `actions/1` (+ `history/1` for the trend lines) -> build()'s input.

    Tolerant: a field M1 leaves out shows as nothing on the page, never as an alarm."""
    titles = _rule_titles(rules_doc)
    pts = (history or {}).get("points") or (history or {}).get("rows") or []
    trend = {k: [p.get(k) for p in pts if p.get(k) is not None] for k in ("cpu", "mem", "helpers")}
    free = [p.get("disk_free_gb") for p in pts if p.get("disk_free_gb") is not None]
    # a stop needs M1's suggestion: the alert of that ticket with a proposal and verb stop
    stops = {
        a.get("ticket"): a.get("proposal")
        for a in status.get("alerts") or []
        if a.get("proposal") and a.get("verb") == "stop" and a.get("ticket")
    }
    lowers = {a.get("ticket"): a.get("proposal") for a in status.get("alerts") or [] if a.get("verb") == "lower"}
    slowed = {g.get("ticket") for g in status.get("lowered") or []}
    holding = status.get("holding") or []
    held = {h.get("target") for h in holding}
    comps = []
    for c in status.get("computers") or []:
        mine = (c.get("id") or "this") == "this"  # the history is this computer's: another one shows no trend
        if not mine:
            trend_c, free_c = {"cpu": [], "mem": [], "helpers": []}, []
        else:
            trend_c, free_c = trend, free
        four, det = c.get("four") or {}, c.get("details") or {}
        total, avail = det.get("memory_total_gb"), det.get("memory_available_gb")
        load = det.get("load")
        comp = {
            "id": c.get("id") or "this",
            "name": c.get("name") or "This computer",
            "kind": c.get("kind") or "this",
            "reach": c.get("reach"),
            "production": bool(c.get("production")),
            "up": c.get("up", True),
            "last_seen": c.get("last_seen"),
            "may": c.get("may") or "own",
            "cpu": {
                "busy": four.get("cpu_pct"),
                "cores": det.get("cores"),
                "load": (load[0] if isinstance(load, list) and load else load),
                "trend": trend_c["cpu"],
            },
            "memory": {
                "used_gb": round(total - avail, 1) if total is not None and avail is not None else None,
                "total_gb": total,
                "pressure": PRESSURE.get(det.get("pressure_level") or "", None),
                "swap_gb": det.get("swap_gb"),
                "trend": trend_c["mem"],
            },
            "disks": [
                {
                    **d,
                    "full_in_days": d.get("full_in_days", d.get("days_to_full")),
                    **(
                        {"trend": [round(float(d.get("total_gb") or 0) - f, 1) for f in free_c]}
                        if d.get("orch") and free_c
                        else {}
                    ),
                    "held": f"disk:{d.get('id')}" in held if mine else f"disk:{c.get('name')}/{d.get('id')}" in held,
                }
                for d in c.get("disks") or []
            ],
            "helpers": {
                "running": four.get("helpers") or 0,
                "working": four.get("working") if isinstance(four.get("working"), int) else None,
                "waiting": int(status.get("waiting") or 0),
                "trend": trend_c["helpers"],
            },
            "processes": det.get("processes"),
        }
        if mine and ranges:
            comp["ranges"] = ranges
        if comp["memory"]["pressure"] is None and comp["memory"]["used_gb"] is not None and total:
            comp["memory"].pop("pressure")
        comps.append(comp)
    hold = {"on": bool(holding)}
    if holding:
        why = str(holding[0].get("why") or "")
        hold.update(
            why=w.hold_cause(why),
            since=holding[0].get("since"),
            waiting=int(status.get("waiting") or 0),
        )
    groups = []
    for g in status.get("helpers") or []:
        progs = [{"name": p.get("name"), "count": p.get("count") or 1} for p in g.get("programs") or []]
        top = progs[0] if progs else None
        proposal = stops.get(g.get("ticket"))
        groups.append(
            {
                "id": proposal or g.get("ticket"),
                "computer": g.get("computer") or "this",
                "ticket": g.get("key") or g.get("ticket"),
                "title": g.get("title") or "",
                "programs": progs,
                "cpu": g.get("cpu_pct"),
                "memory_gb": g.get("memory_gb"),
                "disk_gb": g.get("disk_gb"),
                "since": g.get("since"),
                "run_done": bool(g.get("ended")),
                "can_stop": bool(top and proposal),
                "can_lower": lowers.get(g.get("ticket")),
                "slowed": g.get("ticket") if g.get("ticket") in slowed else None,
                "stop": top,
            }
        )
    by_itself = {  # the folders a rule cleans now: only a rule that is on, never one on a try run
        (r.get("then") or {}).get("entry")
        for r in (rules_doc or {}).get("rules") or []
        if (r.get("then") or {}).get("do") == "clean"
        and (r.get("state") or "on") == "on"
        and (r.get("computer") or "this") == "this"
    }
    can = [
        {
            "computer": "this",
            "entry": f.get("entry"),
            "target": f.get("entry"),
            "count": f.get("count") or 0,
            "gb": f.get("can_go_gb") or 0,
            "auto": f.get("entry") in by_itself,
        }
        for f in status.get("folders") or []
        if f.get("cleanable") and (f.get("can_go_gb") or 0) > 0
    ]
    from . import charts

    acts = list((actions_doc or {}).get("actions") or [])
    last: dict = {}
    for a in sorted(acts, key=lambda a: a.get("at") or ""):
        if a.get("do") in charts.DID and not a.get("intent"):
            last[a.get("rule")] = {"at": a.get("at"), "text": charts.action_line(a, titles)}
    rules_in = []
    for r in (rules_doc or {}).get("rules") or []:
        rules_in.append(
            {
                "id": r["id"],
                "title": r.get("title") or r["id"],
                "builtin": str(r["id"]).startswith("b-"),
                "state": r.get("state") or "on",
                # the page never shows the command line's technical line (`rules.describe`) of a real rule
                "describe": w.rule_sentence(r) if "watch" in r else r.get("describe"),
                "computer": r.get("computer") or "this",
                "made_by": r.get("made_by_ticket") or None,
                "last": last.get(r["id"]),
            }
        )
    return {
        "schema": "orch.monitor.status/1",
        "generated_at": status.get("generated_at"),
        "paused": status.get("paused"),
        "computers": comps,
        "hold": hold,
        "groups": groups,
        "others": [],
        "can_go": can,
        "rules": rules_in,
        "actions": [
            {
                "at": a.get("at"),
                "computer": "this",
                "rule": a.get("rule"),
                "do": a.get("do"),
                "ticket": a.get("ticket_key") or None,
                "text": charts.action_line(a, titles),
            }
            for a in acts
            if a.get("do") in charts.DID and a.get("rule") and not a.get("intent")
        ],
    }

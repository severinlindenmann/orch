"""Monitor's words: one place for every sentence a person reads about this computer (ORCH-3562, M2).

The same news shows in four places (owner pick, drafts monitor-c and monitor-cards): the Monitor page's first sentence,
the Home row (`orch monitor needs --json`, which a paired phone also hears as one plain text), the line on the ticket
that caused it, and the plan card for a rule that waits for a person's yes. All of them are made here from the plain
status numbers, so the page, Home, the ticket and the phone never say it differently (R4.3, R7.5).

Pure functions: no file, clock or process access. Words follow docs/wording.md: helper, ticket, computer, disk; never
"this computer" as a place a person must go (R4.1a) and never a command to type on a page.
"""

from __future__ import annotations

import re
from typing import Any

# The tones a number takes (the page's bar colour and the overview's pill): calm, near the limit, at the limit.
CALM, NEAR, FULL = "calm", "near", "full"

# where a computer's numbers turn amber / red (the built-in rules' own levels, concept §3 and §11.2)
CPU_NEAR, CPU_FULL = 75, 90
DISK_NEAR_PCT, DISK_FULL_PCT = 10, 3  # percent free
DISK_RESERVE_GB = 5  # under this much free the disk is full whatever its size
DAYS_NEAR = 2.0

# what a clean catalogue entry is called on screen (concept §5); unknown entries say "orch folders"
ENTRY_WORDS = {
    "test-homes": "old test folders",
    "pytest-temp": "test temp folders",
    "helper-worktrees": "finished helper folders",
    "run-logs": "old run logs",
    "simulators": "unused Simulators",
    "browser-profiles": "test browser profiles",
    "vm-run-logs": "old Windows test run folders",
    "simulators-unavailable": "unused Simulators",
    "simulator-systems": "unused Simulator systems",
    "xcode-build-data": "old Xcode build data",
    "orch-data": "old orch data",
    "uv-cache": "unused Python packages",
    "npm-cache": "unused npm packages",
}


def gb(value: float | None) -> str:
    """6.0 -> '6 GB', 9.15 -> '9.2 GB', 412 -> '412 GB'; 0.04 -> '0.1 GB' (never '0 GB' for something there)."""
    v = float(value or 0)
    if v <= 0:
        return "0 GB"
    if v < 10:
        return f"{max(v, 0.1):.1f}".replace(".0", "") + " GB"
    return f"{round(v):d} GB"


def count_word(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def program_word(name: str, n: int) -> str:
    """'Simulator', 3 -> '3 Simulators'; long command names keep their own words: '6 python -m pytest'."""
    if " " in name or name.endswith("s"):
        return f"{n} {name}"
    return count_word(n, name)


def days_word(days: float | None) -> str | None:
    """Time to full only when the trend is steady (M1 sends None otherwise): 'today', 'in about 2 days'."""
    if days is None:
        return None
    if days < 1:
        return "today"
    d = round(days)
    return "in about 1 day" if d == 1 else f"in about {d} days"


UNKNOWN = "Not known"  # a number the computer did not give: never shown as 0% or "Fine" (ORCH-5503)


def memory_pct(memory: dict[str, Any]) -> float | None:
    """Share of memory in use, or None when the computer gave no numbers."""
    total, used = (memory or {}).get("total_gb"), (memory or {}).get("used_gb")
    return 100.0 * float(used) / float(total) if total and used is not None else None


def missing_numbers(computer: dict[str, Any]) -> str | None:
    """'processor or memory numbers', 'processor number', 'memory number', or None when both are there."""
    cpu = (computer.get("cpu") or {}).get("busy") is None
    mem = memory_pct(computer.get("memory") or {}) is None
    if cpu and mem:
        return "processor or memory numbers"
    return "processor number" if cpu else "memory number" if mem else None


def cpu_tone(busy: float | None) -> str:
    b = float(busy or 0)
    return FULL if b >= CPU_FULL else NEAR if b >= CPU_NEAR else CALM


def memory_tone(memory: dict[str, Any]) -> str:
    """Tone from memory pressure, never from 'used' (used is not short, concept §11.2)."""
    p = (memory or {}).get("pressure")
    return FULL if p == "high" else NEAR if p == "medium" else CALM


def disk_free_pct(disk: dict[str, Any]) -> float:
    total = float(disk.get("total_gb") or 0)
    return 100.0 * float(disk.get("free_gb") or 0) / total if total > 0 else 100.0


def disk_tone(disk: dict[str, Any]) -> str:
    free_pct, free = disk_free_pct(disk), float(disk.get("free_gb") or 0)
    # ORCH-5390: a rule holds new helpers for this disk (the built-in one under 10 GB free, until 12): never "Fine"
    if disk.get("held") or free_pct < DISK_FULL_PCT or free < DISK_RESERVE_GB:
        return FULL
    days = disk.get("full_in_days")
    if free_pct < DISK_NEAR_PCT or (days is not None and days <= DAYS_NEAR):
        return NEAR
    return CALM


def main_disk(computer: dict[str, Any]) -> dict[str, Any] | None:
    """The disk orch is on, else the first one."""
    disks = computer.get("disks") or []
    return next((d for d in disks if d.get("orch")), disks[0] if disks else None)


def worst(*tones: str) -> str:
    return FULL if FULL in tones else NEAR if NEAR in tones else CALM


def memory_value(memory: dict[str, Any]) -> str:
    """'18.4 of 20 GB': memory keeps one decimal up to 100 GB (a whole GB is a big step there)."""
    used = float(memory.get("used_gb") or 0)
    shown = f"{used:.1f}".removesuffix(".0") if used < 100 else f"{round(used)}"
    return f"{shown} of {gb(memory.get('total_gb'))}"


def disk_value(disk: dict[str, Any]) -> str:
    return f"{gb(disk.get('free_gb'))} free"


def helpers_value(helpers: dict[str, Any]) -> str:
    run, wait = int(helpers.get("running") or 0), int(helpers.get("waiting") or 0)
    text = f"{run} running"
    return text + (f", {wait} wait" if wait else "")


def group_programs(group: dict[str, Any], limit: int = 3) -> str:
    """'Simulator ×3, xcodebuild' (the meta line under a ticket)."""
    parts = []
    for p in (group.get("programs") or [])[:limit]:
        n = int(p.get("count") or 1)
        parts.append(p["name"] + (f" ×{n}" if n > 1 else ""))
    more = len(group.get("programs") or []) - limit
    return ", ".join(parts) + (f" and {more} more" if more > 0 else "")


def stop_label(group: dict[str, Any], short: bool = False) -> str:
    """'Stop the 3 Simulators' (sentence) or 'Stop the Simulators' (on the ticket's row)."""
    stop = group.get("stop") or {}
    name, n = stop.get("name") or "programs", int(stop.get("count") or 0)
    if short or n < 1:
        return f"Stop the {program_word(name, 2).split(' ', 1)[1]}"
    return f"Stop the {program_word(name, n)}"


def can_go_gb(can_go: list[dict[str, Any]], computer: str) -> float:
    return round(sum(float(c.get("gb") or 0) for c in can_go if c.get("computer") == computer), 1)


# ---- the first sentence of the page (draft C): one bold line, one quiet line, at most two buttons ----


def sentence(status: dict[str, Any], computer: dict[str, Any]) -> dict[str, Any]:
    """{'say', 'more', 'tone', 'actions': [{'label', 'verb'?, 'target'?, 'show'?, 'primary'}]}"""
    cid = computer.get("id")
    hold = status.get("hold") or {}
    groups = [g for g in status.get("groups") or [] if g.get("computer") == cid]
    stoppable = sorted((g for g in groups if g.get("can_stop")), key=lambda g: -float(g.get("memory_gb") or 0))
    slow = next((g for g in groups if g.get("can_lower") and not g.get("slowed")), None)
    disk = main_disk(computer)
    d_tone = disk_tone(disk) if disk else CALM
    m_tone = memory_tone(computer.get("memory") or {})
    can_go = can_go_gb(status.get("can_go") or [], cid)
    actions: list[dict[str, Any]] = []
    more: list[str] = []

    if not computer.get("up", True):
        return {
            "say": f"{computer.get('name') or 'This computer'} does not answer.",
            "more": "Its other warnings are quiet until it answers again. Monitor keeps trying every minute.",
            "tone": FULL,
            "actions": [],
        }

    waiting = int(hold.get("waiting") or (computer.get("helpers") or {}).get("waiting") or 0)
    if hold.get("on") and cid == "this":
        why = {"disk": "the disk is nearly full", "processor": "the processor is overloaded"}.get(
            hold.get("why"), "memory is nearly full"
        )
        who = count_word(waiting, "helper") + (" waits" if waiting == 1 else " wait") if waiting else "New helpers wait"
        say, tone = f"{who} to start: {why}.", FULL
    elif d_tone == FULL:
        say, tone = f"The disk is nearly full: {gb(disk.get('free_gb'))} free.", FULL
    elif m_tone == FULL:
        say, tone = "Memory is under pressure.", FULL
    elif d_tone == NEAR:
        say, tone = f"The disk is getting full: {gb(disk.get('free_gb'))} free.", NEAR
    elif slow:
        say, tone = f"The programs of {slow.get('ticket')} use a lot of the processor.", NEAR
    elif m_tone == NEAR or cpu_tone((computer.get("cpu") or {}).get("busy")) != CALM:
        say, tone = f"{computer.get('name') or 'The computer'} is busy, but nothing needs you.", NEAR
    elif missing_numbers(computer) and not (cid == "this" and missing_numbers(computer) == "processor number"):
        # this computer has no processor number only until its first look ends
        say, tone = f"{computer.get('name') or cid} gives no {missing_numbers(computer)}.", CALM
        more.append("Monitor cannot tell whether it is busy.")
    else:
        say, tone = "All fine: nothing needs you.", CALM

    held = hold.get("why") if hold.get("on") and cid == "this" else None
    if slow and (held == "processor" or say.startswith("The programs of ")):
        if held:
            more.append(f"The programs of {slow.get('ticket')} use a lot of it.")
        more.append("Slowed down, they go on running and other programs go first.")
        actions.append({"label": "Slow down", "verb": "lower", "target": slow["can_lower"], "primary": True})
    if tone != CALM and stoppable and not actions and (m_tone != CALM or hold.get("why") == "memory"):
        g = stoppable[0]
        stop = g.get("stop") or {}
        n = int(stop.get("count") or 0)
        what = program_word(stop.get("name") or "program", n) if n else "Programs"
        more.append(f"{what} for {g.get('ticket')} use {gb(g.get('memory_gb'))} of it.")
        actions.append({"label": stop_label(g), "verb": "stop", "target": g["id"], "primary": True})
    if disk and d_tone != CALM:
        days = days_word(disk.get("full_in_days"))
        bit = f"The disk is full {days} at this pace" if days else f"The disk has {gb(disk.get('free_gb'))} free"
        more.append(bit + (f"; {gb(can_go)} of finished helper folders can go." if can_go else "."))
    # removing folders frees disk only: offered when the disk is what hurts, never for a busy processor or memory
    if can_go and (d_tone != CALM or held == "disk"):
        actions.append({"label": f"See what can go ({gb(can_go)})", "show": "can-go", "primary": not actions})
    if hold.get("on") and cid == "this" and held != "disk" and not actions:
        more.append("They start by themselves when it calms down.")
    if status.get("paused"):
        more.append("orch pause is on: Monitor tells and suggests; it stops and removes nothing.")
    if tone == CALM and not more:
        h = computer.get("helpers") or {}
        # ORCH-4161: the helpers working, the number of Live and the menu (an older Monitor doc: the programs it sees)
        run = h["working"] if isinstance(h.get("working"), int) else int(h.get("running") or 0)
        more.append(f"{count_word(run, 'helper')} at work. Monitor says here and on Home when something needs you.")
    return {"say": say, "more": " ".join(more), "tone": tone, "actions": actions[:2]}


# ---- Home row (needs), phone text, ticket notices and the plan card ----

NEEDS_TITLE_MAX, NEEDS_TEXT_MAX = 200, 500
PHONE_TITLE_MAX, PHONE_TEXT_MAX = 60, 178


def needs_rows(status: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows for `orch monitor needs --json` (needs.schema.json): Home's "Blocked now" and, with `phone`, one phone text.

    Only symptoms that need a person or hold work: helpers wait, a disk nearly full or full soon, a computer down.
    A computer that is down silences its own other rows (concept §11.1, inhibition)."""
    rows: list[dict[str, Any]] = []
    since = status.get("generated_at")
    hold = status.get("hold") or {}
    for c in status.get("computers") or []:
        cid, name = c.get("id"), c.get("name") or "This computer"
        if not c.get("up", True):
            rows.append(
                _row(
                    f"monitor:down:{cid}",
                    "monitor:down",
                    f"{name}: does not answer",
                    "Monitor keeps trying every minute; its other warnings are quiet until then.",
                    "warn",
                    c.get("last_seen") or since,
                    phone=c.get("kind") != "this",
                )
            )
            continue
        s = sentence(status, c)
        stop = next((a for a in s["actions"] if a.get("verb") == "stop"), None)
        if cid == "this" and hold.get("on"):
            title = f"{name}: " + {"disk": "disk full", "processor": "processor overloaded"}.get(
                hold.get("why"), "memory full"
            )
            text = " ".join(x for x in (s["say"], s["more"]) if x)
            rows.append(
                _row(
                    f"monitor:hold:{cid}",
                    "monitor:hold",
                    title,
                    text,
                    "bad",
                    hold.get("since") or since,
                    actions=[_act(stop)] if stop else None,
                    # ORCH-4565 (owner): helpers that wait are Home-only news, never a phone message
                )
            )
            continue
        disk = main_disk(c)
        if disk and disk_tone(disk) != CALM:
            days = days_word(disk.get("full_in_days"))
            full = disk_tone(disk) == FULL
            title = (
                f"{name}: disk nearly full"
                if full
                else f"{name}: disk full {days}"
                if days
                else f"{name}: disk getting full"
            )
            can = can_go_gb(status.get("can_go") or [], cid)
            text = f"{gb(disk.get('free_gb'))} free." + (
                f" {gb(can)} of finished helper folders can go." if can else ""
            )
            rows.append(
                _row(
                    f"monitor:disk:{cid}",
                    "monitor:disk",
                    title,
                    text,
                    "bad" if full else "warn",
                    since,
                    phone=full or bool(days),
                )
            )
    return rows


def _act(a: dict[str, Any]) -> dict[str, Any]:
    return {"label": a["label"][:40], "verb": a["verb"], "target": a["target"]}


def _row(rid, kind, title, text, tone, since, actions=None, phone=False) -> dict[str, Any]:
    row = {
        "id": rid,
        "source": "monitor",
        "kind": kind,
        "ticket": None,
        "title": title[:NEEDS_TITLE_MAX],
        "text": text[:NEEDS_TEXT_MAX],
        "tone": tone,
        "since": since,
    }
    if actions:
        row["actions"] = actions
    if phone:
        row["phone"] = True
    return row


def phone_text(row: dict[str, Any]) -> dict[str, str]:
    """The phone's notification for a row: a short title and one or two short lines (draft monitor-cards, 4).

    'This Mac: memory full' / '3 Simulators for ORCH-1234 use 9.1 GB. New helpers wait. Tap to stop them.'"""
    title = row["title"]
    text = row["text"]
    if row.get("kind") == "monitor:hold":
        first = text.split(". ", 2)
        # the reason sits in the title already; keep what uses it and what waits
        body = first[1] if len(first) > 1 else first[0]
        text = body.split(";")[0].rstrip(".").removesuffix(" of it") + ". New helpers wait."
        if row.get("actions"):
            text += " Tap to stop them."
    elif row.get("kind") == "monitor:disk":
        text = text + " Tap to see them." if "can go" in text else text
    return {"title": _clip(title, PHONE_TITLE_MAX), "text": _clip(text, PHONE_TEXT_MAX)}


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def stopped_notice(action: dict[str, Any]) -> str:
    """The line on the ticket whose helper started what was stopped (draft monitor-cards, 2).

    action: {'count', 'name', 'started' (HH:MM), 'memory_gb', 'cpu', 'by' ('rule' | a person's name),
             'after' (e.g. 'memory back to 71%'), 'started_waiting' (helpers that started after it)}"""
    n = int(action.get("count") or 1)
    what = program_word(action.get("name") or "program", n) + (" process" if n == 1 else " processes")
    if action.get("name") and " " not in action["name"]:
        what = f"{n} {action['name']} {'process' if n == 1 else 'processes'}"
    line = f"Monitor stopped {what} started by this ticket's helper"
    if action.get("started"):
        line += f" at {action['started']}"
    used = []
    if action.get("memory_gb"):
        used.append(f"{gb(action['memory_gb'])} memory")
    if action.get("cpu"):
        used.append(f"{round(action['cpu'])}% processor")
    line += "." + (
        f" They used {' and '.join(used)}." if used and n > 1 else f" It used {' and '.join(used)}." if used else ""
    )
    by = action.get("by")
    if by and by != "rule":
        line += f" Stopped by {by}."
    else:
        rule = action.get("rule_title")
        line += f" Rule: {rule}." if rule else ""
    if action.get("after"):
        line += f" {action['after'][0].upper()}{action['after'][1:]}."
    if action.get("started_waiting"):
        line += f" The {count_word(int(action['started_waiting']), 'waiting helper')} started."
    return line + " The helper sees this on its next step."


def hold_cause(why: str) -> str:
    """What a hold waits for, read from its own line ("Memory is busy: this computer memory is 94 %")."""
    if "disk" in why.lower():
        return "disk"
    return "processor" if re.search(r"\b(processor|cpu|load)\b", why, re.IGNORECASE) else "memory"


def hold_notice(why: str = "memory") -> str:
    """The short history line when new helper starts begin to wait (draft monitor-cards, 2, second line)."""
    return (
        "Monitor: memory under pressure, new helper starts wait."
        if why != "disk"
        else ("Monitor: the disk is nearly full, new helper starts wait.")
    )


def cleaned_notice(entry: str, count: int, size_gb: float) -> str:
    what = ENTRY_WORDS.get(entry, "orch folders")
    return f"Monitor removed {count} {what} of finished runs ({gb(size_gb)}). Never your own files."


def plan_card(rule: dict[str, Any], trial: dict[str, Any]) -> dict[str, Any]:
    """The Review card for a rule that stops or removes and waits for a person's yes (draft monitor-cards, 3).

    trial: {'since' (HH:MM), 'would': ['23 test folders of orch older than 3 hours (4.2 GB)', ...], 'own_only': bool}
    Returns the words `orch ask --plan` puts on the ticket: question, lines, the consequence line, options."""
    title = rule.get("title") or rule.get("id") or "this rule"
    who = rule.get("made_by")
    lead = f"The helper on {who} set up this rule." if who else "This rule is new."
    since = trial.get("since")
    body = [
        lead
        + (f" In a try run since {since} it would have" if since else " In a try run it would have")
        + {"clean": " removed:", "lower": " slowed down:"}.get(rule.get("do"), " stopped:")
    ]
    lines = list(trial.get("would") or [])
    if rule.get("do") == "clean":
        lines.append("Only folders orch made under its test folder; never your files")
    elif trial.get("own_only", True):
        lines.append("Only programs helpers of orch started; never your own programs")
    per_hour = int((rule.get("limits") or {}).get("per_hour") or 3)
    then = (
        f"If you turn it on: it runs at most {per_hour} times an hour and writes each "
        f"{'removal' if rule.get('do') == 'clean' else 'stop'} on this ticket."
    )
    if rule.get("do") == "lower":
        then = "If you turn it on: these programs go on running, slower while the computer is full. You can undo it."
    return {
        "question": f"Turn on “{title}”?",
        "body": " ".join(body),
        "lines": lines,
        "then": then,
        "options": ["Turn on", "Keep trying", "Later"],
        "recommended": "Turn on",
    }


# ---- one plain sentence per rule (the page's Rules card, ORCH-5054) ----

_FOLDERS = {
    "test-homes": "finished test folders",
    "pytest-temp": "old test temp folders",
    "vm-run-logs": "old Windows test run folders",
    "simulators-unavailable": "Simulator devices that no longer work",
    "simulator-systems": "Simulator systems nobody uses",
    "xcode-build-data": "old Xcode build data",
    "orch-data": "orch's own old data",
    "uv-cache": "the uv download cache",
    "npm-cache": "the npm cache",
    "helper-worktrees": "helper copies",
    "orch-folders": "orch's own folder",
}
_CLEANS = {
    "uv-cache": "Monitor removes unused packages",
    "npm-cache": "Monitor removes broken and unused entries",
}


def _span(value: Any) -> str:
    """'5m' or 300 -> '5 minutes'; '' for no wait."""
    m = re.match(r"^(\d+)([smhd])$", str(value or ""))
    s = int(m[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]] if m else int(value or 0)
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second")):
        if s and s % size == 0:
            return count_word(s // size, word)
    return ""


def _programs(rule_id: str, watch: dict[str, Any]) -> str:
    """What the rule matches, in full: a person turns a stop rule on by reading this. Only orch's own long list of
    test and build programs gets a short word."""
    pattern = str(watch["programs"])
    names = pattern.split("|")
    if pattern == ".":
        what = "programs"
    elif rule_id == "b-heavy-programs":
        what = "heavy programs"
    elif all(re.fullmatch(r"[A-Za-z0-9 _-]+", n) for n in names):
        what = (", ".join(names[:-1]) + " or " if len(names) > 1 else "") + names[-1] + " programs"
    else:
        what = f'programs matching "{pattern}"'
    if watch.get("started_by") == "anyone":
        what += " (also ones helpers did not start)"
    return what


def rule_sentence(rule: dict[str, Any]) -> str:
    """'When memory is over 90 % for 5 minutes, new helpers wait.' made from the rule's own numbers, so a changed
    number changes the sentence. '' when the rule does not say enough (never the command line's technical line)."""
    watch, when, then = rule.get("watch"), rule.get("when"), rule.get("then")
    if not (isinstance(watch, dict) and isinstance(when, dict) and isinstance(then, dict)):
        return ""
    kind = next((k for k in ("computer", "disk", "folders", "programs", "service") if k in watch), None)
    metric, do = when.get("metric"), then.get("do")
    over = "over" in when
    n = when.get("over" if over else "under")
    if kind is None or not metric or not isinstance(n, (int, float)):
        return ""
    num = f"{n:g}"
    comp = rule.get("computer") or "this"
    place = "" if comp == "this" else " on another computer" if comp == "others" else f" on {comp}"
    above, more = ("over", "more than") if over else ("under", "fewer than")  # never turn a rule's direction around
    held = _span(when.get("for"))
    tail = f" for {held}" if held else ""
    target = str(watch[kind])
    cond = ""
    if kind == "computer":
        who = "another computer" if comp == "others" else comp if comp != "this" else "the computer"
        cond = {
            "cpu_pct": f"the processor{place} is {above} {num} % busy",
            "memory_pct": f"memory{place} is {above} {num} %",
            "load_per_core": f"processor load{place} is {above} {n * 100:g} %",
            "helpers": f"{more} {num} helpers run{place}",
            "swap_gb": f"{above} {num} GB of swap is in use{place}",
            "file_events_gb": f"the macOS service that notes file changes holds {above} {num} GB of memory{place}",
            "down": f"{who} does not answer",
        }.get(metric, "")
    elif kind == "disk":
        disk = ("a disk" if target == "*" else "the disk" if target == "orch" else f"the disk {target}") + place
        tail = "" if metric == "days_to_full" else tail  # "full within 2 days for 30 minutes" reads wrong
        cond = {
            "free_gb": f"{'more' if over else 'less'} than {num} GB is free on {disk}",
            "free_pct": f"{'more' if over else 'less'} than {num} % of {disk} is free",
            "days_to_full": f"{disk} will {'not ' if over else ''}be full within {num} {'day' if n == 1 else 'days'}",
        }.get(metric, "")
    elif kind == "folders":
        what = _FOLDERS.get(target, "these folders")
        one = what.startswith(("the ", "orch's "))
        cond = {
            "size_gb": f"{what} {'is' if one else 'are'} {above} {num} GB",
            "count": f"there are {what}" if over and n == 0 else f"there are {more} {num} {what}",
            "can_go_gb": f"{above} {num} GB of {what} can go",
        }.get(metric, "")
    elif kind == "programs":
        what = _programs(str(rule.get("id") or ""), watch)
        if metric == "leftover" and over:
            cond = f"{what} a finished helper left behind still run" + (f" after {held}" if held else "")
            tail = ""
        else:
            cond = {
                "count": f"{more} {num} {what} run",
                "memory_gb": f"{what} use {above} {num} GB of memory",
                "cpu_pct": f"{what} use {above} {num} % of a processor core",
                "oldest_min": f"{what} run {'longer' if over else 'shorter'} than {num} minutes",
            }.get(metric, "")
    elif metric == "down":
        cond = f"the service {target} does not answer"
    also = when.get("and")
    if also and cond:  # never half a rule: a second number without words here gives no sentence
        over2 = "over" in also
        n2 = also.get("over" if over2 else "under")
        if kind != "computer" or also.get("metric") != "cpu_pct" or not isinstance(n2, (int, float)):
            return ""
        cond += f" and the processor{place} is {'over' if over2 else 'under'} {n2:g} % busy"
    if do == "stop":
        keep = then.get("keep")
        first = {"oldest": "oldest", "newest": "newest", "biggest": "biggest"}.get(then.get("pick"))
        act = "Monitor stops them"
        if keep:
            act = f"Monitor stops the {first} until {keep} are left" if first else f"Monitor stops all but {keep}"
    elif do == "lower":
        act = "Monitor slows them down"
    elif do == "suggest" and then.get("offer") == "lower":
        act = f"Monitor suggests slowing {'them' if kind == 'programs' else 'the busiest helper programs'} down"
    elif do == "clean":
        entry = then.get("entry")
        # "them" only when the rule removes what it watches; else say what goes
        other = "Monitor removes them" if entry == target else f"Monitor removes {_FOLDERS.get(entry, 'orch folders')}"
        act = _CLEANS.get(entry, other)
    else:
        act = {
            "tell": "Monitor tells you",
            "suggest": "Monitor suggests stopping them" if kind == "programs" else "Monitor suggests what to do",
            "hold_starts": "new helpers wait",
        }.get(do, "")
    return f"When {cond}{tail}, {act}." if cond and act else ""

"""Does the helper line stand still? (ORCH-4920) One answer, read by Home, `orch status` and the watchdog.

The line stands when tickets wait in it, a place is free and no helper has started for LINE_AFTER. The time
counts from the last start, or from when the oldest ticket joined the line when that was later: a ticket
that joined a minute ago after a quiet day waits a minute. Paused automation is a person's choice, not a
standstill.

An add-on says the same of its own work with a `[[watch]]` check in its manifest; with `status = true` that
check also gives `orch status` its line (status_lines). No AI call, nothing is stored.
"""

from __future__ import annotations

import time
from pathlib import Path

LINE_AFTER = 15 * 60  # fixed (R4.4)
STATUS_TIMEOUT = 5  # seconds for one add-on's line in `orch status`


def words(secs: float) -> str:
    """How long, in a sentence: '40 min', '1 h 40 min', '19 h', '3 days'."""
    m = max(0, int(secs)) // 60
    h = m // 60
    if m < 1:
        return "under 1 min"
    if h < 1:
        return f"{m} min"
    if h < 10:
        return f"{h} h {m % 60} min" if m % 60 else f"{h} h"
    return f"{h} h" if h < 48 else f"{h // 24} days"


def short(secs: float) -> str:
    """How long, on a chip: '12 min', '3 h', '3 days'."""
    return words(secs if secs < 3600 else secs // 3600 * 3600)


def _time(stamp) -> float | None:
    from orch import runs

    try:
        return runs._parse(stamp)
    except (TypeError, ValueError, AttributeError):
        return None


def _eligible(root: Path, waiting: list[str]) -> list[tuple[str, float, str]]:
    """(ticket, since when it waits, who asked) of the tickets only a place holds up, in the order they
    start. One that a session outside orch works on starts after that session, not when a place is free."""
    from orch import holders, runs

    out = []
    for tid in waiting:
        items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
        at = _time(items[0].get("at")) if items else None
        if at is not None and holders.holder(root, tid) is None:
            out.append((tid, at, str(items[0].get("by") or "")))
    return out


def _places(root: Path, own: bool) -> tuple[int, int] | None:
    """(free, of) for the next start, None = no limit. own: every ticket in line was put there by orch
    itself, so its own limit (Helpers working at once) counts too."""
    from orch import config, runs_live

    caps = []
    most = runs_live.max_live(root)
    if most is not None:
        caps.append((most - len(runs_live.helpers_alive(root)), most))
    if own:
        most = config.auto_max(root)
        caps.append((most - len(runs_live.auto_alive(root)), most))
    return min(caps) if caps else None


def _last_start(root: Path) -> float:
    from orch import runs_live, tickets

    return max(
        (
            _time(r.get("started_at")) or 0.0
            for r in runs_live.records(root)
            if not tickets.is_general(root, r["ticket"]) and not tickets.is_manager(root, r["ticket"])
        ),
        default=0.0,
    )


def line(root: Path, waiting: list[str], why: str | None, now: float | None = None) -> dict | None:
    """The standing line, None while it moves: {"since", "waiting", "next" (the ticket that starts next),
    "title", "text"}. For runs_live.line_status, which knows who waits and orch's reason."""
    from orch import brake

    now = time.time() if now is None else now
    if not waiting or brake.paused(root) is not None:
        return None
    able = _eligible(root, waiting)
    if not able or now - min(at for _, at, _ in able) < LINE_AFTER:
        return None
    places = _places(root, own=not any(by.startswith("human:") for _, _, by in able))
    if places is not None and places[0] < 1:
        return None
    since = max(min(at for _, at, _ in able), _last_start(root))
    if now - since < LINE_AFTER:
        return None
    n = len(waiting)
    facts = [f"{n} ticket{' waits' if n == 1 else 's wait'} in line"]
    if places is not None:
        facts.append(f"{places[0]} of {places[1]} places {'is' if places[0] == 1 else 'are'} free")
    if why:
        facts.append(f"orch says: {why}")
    return {
        "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since)),
        "waiting": n,
        "next": able[0][0],
        "title": f"No helper has started for {words(now - since)}.",
        "text": " · ".join(facts),
    }


def now_standing(root: Path) -> dict | None:
    from orch import runs_live

    return (runs_live.line_status(root) or {}).get("stands")


def passes_by_itself(root: Path) -> bool:
    """The line waits for something one more helper cannot fix or would make worse: a usage limit, a busy
    computer or an add-on that holds every start in it (ORCH-4807). Home still says it; the watchdog starts
    nobody on it."""
    from orch import dispatcher, limitstop, procs, runs_live

    line = [tid for tid, _ in runs_live.waiting_line(root)]
    return bool(
        (line and all(runs_live._start_held_by(root, t) or runs_live._line_limit(root, t) for t in line))
        # an add-on that picks the account: any reached limit; else each ticket's own above (ORCH-4784)
        or (limitstop.picks_account(root) and limitstop.held_words(root))
        or dispatcher.budget_hold(root)
        or runs_live._load_words()
        or procs.helpers_busy(root) is not None
    )


def helpers(root: Path) -> dict:
    """{"label": "Helpers: 4 working, 2 in line", "stands": the standing line or None}."""
    from orch import counts, runs_live

    st = runs_live.line_status(root) or {}
    n, waits = counts.working_now(root), len(st.get("waiting") or [])
    label = f"Helpers: {n or 'none'} working" + (f", {waits} in line" if waits else "")
    return {"label": label, "stands": st.get("stands")}


def status_lines(root: Path, run=None) -> list[str]:
    """The lines of `orch status`: the helpers, then each add-on check that is on and says `status = true`."""
    from orch import addons, selfcheck, watchdog

    run = run or (lambda argv, at: selfcheck.run_orch(argv, at, STATUS_TIMEOUT))
    got = helpers(root)
    up = got["stands"]
    out = [f"Helpers: {up['title']} {up['text']}" if up else got["label"]]
    for name, m in sorted(addons.active_manifests(root).items()):
        for w in m.get("watch") or []:
            if w.get("status") is not True:
                continue
            rc, text = run([name, *w["args"]], root)
            said = watchdog.plain((text.strip().splitlines() or [""])[0])
            if rc in (watchdog.FINE, watchdog.PROBLEM) and said:
                out.append(f"{w['label']}: {said}")
    return out

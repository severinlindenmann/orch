"""Monitor's place on the page of who changed what helpers may do (ORCH-4334, orch.rulelog, area "computer").

`record` is called by store.audit for every audit line: a rule changed by a person or helper (added, removed, on,
off, wide) is a "change"; a rule acting by itself (holding helper starts, stopping, cleaning, ending) is a "did"
line by `orch:computer`, at most one per rule per hour (the loop repeats them every tick). `now_line` and `past`
are the hidden `orch monitor rules now|past`. Texts are plain; program names only, never command lines.
"""

from __future__ import annotations

import calendar
import time
from pathlib import Path

AREA = "computer"
BY = "orch:" + AREA
CHANGES = {
    "added": "added",
    "removed": "removed",
    "on": "turned on",
    "off": "turned off",
    "wide": "allowed to match any program",
}
DID = {
    "hold_starts": "held new helper starts",
    "lower": "slowed down programs",
    "stop": "stopped programs",
    "clean": "cleaned up",
    "ended": "ended by itself",
}
HOUR = 3600


def _title(root: Path, e: dict) -> str:
    t = e.get("title")
    if not t:
        try:
            from . import store

            r = store.find_rule(root, str(e.get("rule")))
            t = r.get("title") if r else None
        except Exception:  # noqa: BLE001
            t = None
    return str(t or e.get("rule"))


def to_record(root: Path, e: dict) -> dict | None:
    """One audit entry as a rules-log row, or None when it is not a rule's change or action."""
    if not e.get("rule"):
        return None  # a computer added or removed, a clean by hand, lifted holds: not a rule change
    do = e.get("do")
    title = _title(root, e)
    if do in CHANGES and e.get("by"):
        out = {"kind": "change", "by": str(e["by"]), "what": f"Rule \u201c{title}\u201d {CHANGES[do]}"}
        if do in ("on", "off"):
            out["after"] = do
        return out
    if do in DID and not e.get("by") and not e.get("intent"):
        if e.get("try") or e.get("skipped") or e.get("stopped") == 0 or e.get("cleaned") == 0:
            return None  # a try run, a skipped go or one that took nothing: the rule did not do it
        what = f"Rule \u201c{title}\u201d {DID[do]}"
        names = e.get("names")
        if do in ("lower", "stop") and isinstance(names, list) and names:
            what += ": " + ", ".join(str(n) for n in names[:3])
        return {"kind": "did", "by": BY, "what": what}
    return None


def _marker(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "monitor-rulelog.json"


def _once_an_hour(root: Path, rule: str, do: str) -> bool:
    """True when this rule's did line may be written now; the time is kept in a tiny marker file."""
    from orch import statefile

    p = _marker(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with statefile.locked(p.with_name(p.name + ".lock"), wait=2.0, stale_after=30):
        return _once_locked(p, rule, do)


def _once_locked(p: Path, rule: str, do: str) -> bool:
    from orch import statefile

    seen = statefile.read_json(p, default={}) if p.exists() else {}
    if not isinstance(seen, dict):
        seen = {}
    key = f"{rule}|{do}"
    now = time.time()
    if now - float(seen.get(key) or 0) < HOUR:
        return False
    seen = {k: v for k, v in seen.items() if now - float(v or 0) < HOUR}
    seen[key] = now
    p.parent.mkdir(parents=True, exist_ok=True)
    statefile.write_json(p, seen)
    return True


def record(root: Path, entry: dict) -> None:
    """Never raises: the audit line itself is already written."""
    try:
        from orch import rulelog

        d = to_record(root, entry)
        if not d:
            return
        if d["kind"] == "did" and not _once_an_hour(root, str(entry.get("rule")), str(entry.get("do"))):
            return
        rulelog.record(root, AREA, d["what"], d["by"], after=d.get("after"), kind=d["kind"], ticket=entry.get("ticket"))
    except Exception:  # noqa: BLE001, S110 - the rule is already saved; the log line is extra
        pass


def past(root: Path) -> list[dict]:
    """Older changes from actions.jsonl, oldest first, at most 500 (did lines: one per rule per hour)."""
    from . import store

    out, last = [], {}
    for e in reversed(store.actions(root, limit=1000)):  # actions() is newest first
        d = to_record(root, e)
        if not d or not e.get("at"):
            continue
        if d["kind"] == "did":
            k = (e.get("rule"), e.get("do"))
            t = _epoch(e["at"])
            if t is not None and t - last.get(k, -HOUR) < HOUR:
                continue
            last[k] = t if t is not None else 0
        out.append({"at": str(e["at"]), **{k: v for k, v in d.items() if v is not None}})
    return out[-500:]


def _epoch(at: str) -> float | None:
    try:
        return float(calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def now_line(root: Path) -> str:
    from . import store

    rules, _ = store.all_rules(root)
    on = [r for r in rules if r.get("state") == "on"]
    if not on:
        return "No rule is on: helpers start whatever this computer is doing."
    n = len(on)
    holds = [r for r in on if (r.get("then") or {}).get("do") == "hold_starts"]
    line = f"{n} rule{'s' if n != 1 else ''} on"
    if holds:
        line += ": new helpers wait while memory, processor or disk is nearly full"
    return line + "."

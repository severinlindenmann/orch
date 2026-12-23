"""Usage's place on the page of who changed what helpers may do (ORCH-4334, orch.rulelog, area "spending").

`record_rows` is called by store._append_history for every history line it writes; `now_line` and `past` are the
two hidden commands `orch usage rules now|past` (read-only, fast). Texts are short plain summaries: an account's
label, a limit as "100% per week", never a key or a file.
"""

from __future__ import annotations

from pathlib import Path

from . import store, when

AREA = "spending"
BY = "orch:" + AREA
# Lines that are not a rule changing or acting: a person saw a warning (nothing changed).
SKIP = ("warning seen",)
PERIOD = {"5h": "5 hours", "week": "week", "month": "month", "until": "until a date"}


def _limit(lim: dict, tz=None) -> str:
    try:
        v = store.fmt_value(lim["value"], lim["unit"])
        p = lim["period"]
        return (
            f"{v} until {store.last_day(lim.get('until') or '', tz)}"
            if p == "until"
            else f"{v} per {PERIOD.get(p, p)}"
        )
    except (KeyError, TypeError, ValueError):
        return "a limit"


def plain(v, tz=None) -> str | None:
    """A before or after value of a history line as a short plain phrase; None when there is nothing to say.
    `tz`: the workspace's zone (when.zone), so a limit until a date names the day `orch usage list` names."""
    if v is None:
        return None
    if v is True:
        return "on"
    if v is False:
        return "off"
    if isinstance(v, dict):
        if "limits" in v:
            return ", ".join(_limit(x, tz) for x in v["limits"] if isinstance(x, dict)) or "none set"
        if "value" in v and "period" in v:
            return _limit(v, tz)
        if "label" in v:
            return str(v["label"])
        if "name" in v:
            return str(v["name"])
        return None
    if isinstance(v, (str, int, float)):
        return str(v)
    return None


def to_record(r: dict, tz=None) -> dict | None:
    """One history line as the rules log's row (what, by, kind, before, after, at); None for a line to skip."""
    what = str(r.get("what") or "").strip()
    if not what or what.lower().startswith(SKIP):
        return None
    label = str(r.get("label") or "Usage")
    text = what[:1].upper() + what[1:] if label == "Usage" else f"{label}: {what}"
    who = str(r.get("who") or "")
    auto = who == store.USAGE
    out = {
        "what": text,
        "by": BY if auto else (who or "agent:unknown"),
        "kind": "did" if auto else "change",
        "before": plain(r.get("before"), tz),
        "after": plain(r.get("after"), tz),
    }
    if r.get("at"):
        out["at"] = str(r["at"])
    return out


def record_rows(root: Path, rows: list[dict]) -> None:
    """Never raises: the change is already made and written in Usage's own history."""
    try:
        from orch import rulelog

        tz = when.zone(root)
        for r in rows:
            d = to_record(r, tz)
            if d:
                rulelog.record(
                    root, AREA, d["what"], d["by"], before=d["before"], after=d["after"], kind=d["kind"]
                )
    except Exception:  # noqa: BLE001, S110 - already in Usage's own history; the log line is extra
        pass


def past(root: Path) -> list[dict]:
    """Older changes, oldest first, at most 500."""
    out, tz = [], when.zone(root)
    for r in reversed(store.history(root, limit=500)):  # history() is newest first
        d = to_record(r, tz)
        if d and d.get("at"):
            out.append({k: v for k, v in d.items() if v is not None})
    return out


def now_line(root: Path) -> str:
    accounts = [a for a in store.load(root)["accounts"] if not a.get("removed") and a.get("on", True)]
    if not accounts:
        return "No account is listed, so helpers have no spending limit to stay within."
    with_limit = [a for a in accounts if (a.get("rule") or {}).get("limits")]
    free = [a["label"] for a in accounts if a not in with_limit]
    n = len(with_limit)
    head = f"{n} account{'s' if n != 1 else ''} {'has' if n == 1 else 'have'} a stop or limit"
    if n == 0:
        head = "No account has a stop or limit of its own"
    if not free or n == 0:
        return head + "."
    names = ", ".join(free[:2]) + (f" and {len(free) - 2} more" if len(free) > 2 else "")
    return f"{head}; {names} {'has' if len(free) == 1 else 'have'} none."

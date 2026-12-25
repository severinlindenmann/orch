"""By person: tickets, helper time and cost at list price of each person, everyone together, and the tickets that
cost most, from `orch tokens`."""

import json

ERROR = "Usage could not read the time and cost of your helpers."

TOP = 3  # tickets under Cost most


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _seconds_words(seconds):
    m = round(_count(seconds) / 60)
    if not _count(seconds):
        return "–"
    if m < 1:
        return "under 1 min"
    return (f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")) if m >= 60 else f"{m} min"


def _money(cost):
    """Dollars at list price; "–" when nothing was recorded (never "$0.00", which reads as free)."""
    v = cost if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0 else 0
    return f"${v:,.2f}" if round(v, 2) > 0 else "–"


def _person(owner, me=None):
    owner = owner if isinstance(owner, str) else ""
    if not owner:
        return me or "No owner"
    kind, _, rest = owner.partition(":")
    if kind == "agent":
        return "A helper"
    return rest if kind == "human" and rest else owner


def _number(v):
    return v if isinstance(v, int | float) and not isinstance(v, bool) else None


def _row(name, m):
    return {
        "name": name,
        "finished": m["finished"],
        "open": m["open"],
        "time": _seconds_words(m["seconds"]),
        "cost": _money(m["cost"]),
    }


def build(answer, me=None) -> dict:
    """{"people", "everyone", "tickets"}; {"error"} when the answer cannot be read (never a row of zeros).
    ORCH-410: tickets nobody owns count for the person chosen as "You" (me); the same name is one row."""
    if not isinstance(answer, dict) or answer.get("schema") != "orch.usage/1" or "seconds" not in answer:
        return {"error": ERROR}
    fields = ("finished", "open", "seconds", "cost")
    merged: dict = {}
    for row in answer.get("team") or []:
        if not isinstance(row, dict):
            continue
        m = merged.setdefault(_person(row.get("owner"), me), dict.fromkeys(fields, 0))
        for k in ("finished", "open", "seconds"):
            m[k] += _count(row.get(k))
        m["cost"] += max(0, _number(row.get("cost")) or 0)
    everyone = {k: sum(m[k] for m in merged.values()) for k in fields}
    tickets = [t for t in answer.get("tickets") or [] if isinstance(t, dict) and _money(t.get("cost")) != "–"]
    tickets.sort(key=lambda t: -t["cost"])
    return {
        "people": [_row(name, m) for name, m in merged.items()],
        "everyone": _row("Everyone", everyone),
        "tickets": [
            {
                "id": str(t.get("id") or ""),
                "key": str(t.get("key") or ""),
                "title": str(t.get("title") or "")[:200],
                "cost": _money(t["cost"]),
            }
            for t in tickets[:TOP]
        ],
    }


def chosen_person(root):
    """The name picked as "You" in the dashboard (ORCH-410), kept in the orch home keyed by this workspace; None
    when nobody is chosen or it cannot be read. Tickets without an owner are shown under it."""
    try:
        from orch import addons
        from orch.config import _perm_key

        d = json.loads((addons.home() / "people.json").read_text(encoding="utf-8"))
        name = d.get(_perm_key(root)) if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001 - no usable orch home: nobody chosen
        return None
    return " ".join(name.split())[:40] if isinstance(name, str) and name.strip() else None

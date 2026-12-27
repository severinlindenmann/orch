"""Skills and connections used: the three choices of the Work part's table, from one counts answer."""

from .counted import ERROR, LABELS, TABS, lost_view, order, prepare

NEEDS_KEY = "Its key is missing"


def _row(kind, inventory, row):
    if kind == "mcp" and inventory.get("state") == "missing-key":
        return {**row, "health": "look", "state": LABELS["look"], "note": row["note"] or NEEDS_KEY}
    return row


def build(answer) -> dict:
    """{"skills": [...], "connections": [...], "keys": [...]}, what needs a look first; {"error"} when the counts
    cannot be read (fail closed, never a table of zeros)."""
    ready = prepare(answer)
    if "error" in ready:
        return {"error": ready["error"] or ERROR}
    counts = ready["counts"]
    out: dict = {}
    for kind, tab in TABS.items():
        rows = [
            _row(kind, ready["inventory"].get(key, {}), ready["rows"][key])
            for key in ready["entries"]
            if key[0] == kind
        ]
        out[tab] = sorted(rows, key=order)
    lost = lost_view(counts)
    return {
        **out,
        "partial": ready["partial"],
        "lost": lost["text"] if lost else None,
        # without the list of connections only the ones a helper used are known: never a false "none" (ORCH-72)
        "connections_known": bool(counts["inventory"]["connections"]),
        "first_day": counts["runs"] == 0 and not any(item["uses"] for item in counts["items"]),
    }

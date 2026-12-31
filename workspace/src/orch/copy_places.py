"""Which ticket copies take a place under workflow.copies_max (counted by worktrees.count)."""

from __future__ import annotations

from pathlib import Path

from orch import config, tickets, worktrees


def report(root: Path) -> dict:
    """For a problem report: the limit, who set it and what holds the places. Ids, states and
    counts only, never a folder name."""
    rows, held = [], {}
    for ticket, v in sorted(worktrees.registry(root).items()):
        folders = sum(Path(e["path"]).is_dir() for e in v["paths"])
        if not folders:
            continue
        try:
            status = str(tickets.load(root, ticket).get("status"))
        except Exception:  # noqa: BLE001
            status = "unknown"
        takes = not holds_none(root, ticket)
        held[status] = held.get(status, 0) + 1
        rows.append({"id": ticket, "status": status, "takes_place": takes, "folders": folders})
    return {
        "mode": config.copies_mode(root),
        "limit": config.copies_max(root),
        "number_set": config.copies_max_set(root),
        "set_by_person": config.copies_max_by_person(root),
        "places_taken": worktrees.count(root, places=True),
        "spare_places_taken": worktrees.count(root, places=True, spare=True),
        "held": held,
        "tickets": rows,
    }


def holds_none(root: Path, ticket: str) -> bool:
    """No helper is on the ticket and it is closed, or it waits or is in Review (ORCH-6786: such tickets
    filled every place while helpers were free). The second only while the limit follows the helpers at
    once: a number the person set counts every open ticket's copy."""
    if worktrees._alive_here(root, ticket):
        return False
    if worktrees._ticket_closed(root, ticket):
        return True
    if config.copies_max_set(root):
        return False
    try:
        t = tickets.load(root, ticket)
    except Exception:  # noqa: BLE001
        return False
    return isinstance(t, dict) and t.get("status") in ("waiting", "review")

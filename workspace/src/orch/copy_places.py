"""Which ticket copies take a place under workflow.copies_max (counted by worktrees.count)."""

from __future__ import annotations

from pathlib import Path

from orch import config, tickets, worktrees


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

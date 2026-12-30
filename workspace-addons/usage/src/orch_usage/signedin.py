"""ORCH-4729: the account the helper tool is signed in to, when Usage knows no subscription of its own.

Subscriptions come from the account switcher. Without that program Usage said "No accounts yet" although helpers
ran. Now it shows one row for the tool's own sign-in. It is shown only: no rule, no limit, nothing is stored, and no
start is sent to it or held by it. How much is used is not known, and the row says so."""

from __future__ import annotations

from pathlib import Path

NOTE = "Helpers run on the account this tool is signed in to. How much of it is used is not known here."


def row(root: Path, accounts: list[dict]) -> dict | None:
    """{"label", "note"}, or None: a subscription is listed already, or the tool is not signed in for sure."""
    if any(a.get("type") == "subscription" and not a.get("removed") for a in accounts):
        return None
    try:
        from orch import health

        items = (health.last(root) or {}).get("items") or []
    except Exception:  # noqa: BLE001  an older orch or a broken result never breaks the page
        return None
    for r in items:
        if (
            isinstance(r, dict)
            and r.get("helper")
            and r.get("chosen")
            and r.get("state") in ("works", "soon")
        ):
            return {"label": str(r.get("label") or r["helper"])[:60], "note": NOTE}
    return None


def text(r: dict) -> str:
    return f"- {r['label']} (signed in): {r['note']}"


def setup_row(root: Path) -> dict:
    """The setup check's row (`orch doctor workspace`): does Usage show the account helpers run on?"""
    from . import store

    accounts = [a for a in store.load(root)["accounts"] if not a.get("removed")]
    if accounts or row(root, accounts):
        return {"ok": True, "fact": "Usage shows the account helpers run on.", "next": None}
    return {
        "ok": False,
        "fact": "No account shows yet.",
        "next": "Sign in to the helper tool; its account then shows by itself.",
    }

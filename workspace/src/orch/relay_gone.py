"""A ticket that waits on a workspace this one is no longer linked with (ORCH-6634).

The admin removed the link, so no answer will come, and the ticket stood on "Waits: Archive." for ever. After
ten minutes (an admin may be linking it again) its person gets the question about the missing answer,
not after three days, with "Go on without Archive" (relay.ask_no_answer). Local files only."""

from __future__ import annotations

from pathlib import Path

from orch import tickets
from orch.net import Refused

GONE_AFTER_S = 10 * 60
KEEP_WAITING = "Keep waiting"


def _name(e: dict) -> str:
    from orch import relay_view

    return relay_view.plain(str(e.get("to_name") or ""), 60)


def unlinked(root: Path) -> dict[str, str | None]:
    """The workspaces we wrote to that the list we fetched no longer has: {id: since when, noted by `mark`}.
    A workspace linked again under a new id (the same name in the list) is not one of them, nor is any while
    the list is missing or empty (nothing is linked yet: this workspace was just connected)."""
    from orch import relay, relay_view

    listed = relay._read_dir(root).get("workspaces")
    if not isinstance(listed, list) or not listed:
        return {}
    ids = {w.get("id") for w in listed if isinstance(w, dict)}
    names = {str(w.get("name") or "").casefold() for w in listed if isinstance(w, dict)}
    noted = relay.receipts(root)["gone"]
    return {
        e["to"]: noted.get(e["to"])
        for e in relay_view._sent(root)
        if e["to"].startswith("ws_") and e["to"] not in ids and _name(e) and _name(e).casefold() not in names
    }


def mark(root: Path) -> set[str]:
    """Note since when each one is gone, and return those gone for GONE_AFTER_S. Under relay.lock."""
    from orch import relay

    now = unlinked(root)
    if set(now) != set(relay.receipts(root)["gone"]):
        relay._receipts_edit(
            root, lambda data: data.update(gone={k: v or tickets.now() for k, v in now.items()})
        )
    return {k for k, v in now.items() if (relay._age_seconds(v) or 0) >= GONE_AFTER_S}


def waits_on(root: Path, gone: set[str]) -> list[dict]:
    """Per ticket that waits on such a workspace by its name: our newest message to it, with no answer yet."""
    from orch import relay, relay_view

    newest: dict[tuple, dict] = {}
    for e in relay_view._sent(root):
        if e["to"] in gone and isinstance(e.get("ticket"), str) and isinstance(e.get("id"), str):
            if not e.get("update"):
                newest[(e["ticket"], e["to"])] = e
    out, picked = [], None
    for e in newest.values():
        try:
            t = tickets.load(root, e["ticket"])
        except (Refused, ValueError, OSError):
            continue
        if t.get("status") != "waiting" or t.get("general") is True:
            continue
        refs = {
            str(w.get("ref") or "").strip().casefold()
            for w in tickets.waits_of(t)
            if isinstance(w, dict) and w.get("kind") == "external"
        }
        if _name(e).casefold() not in refs:
            continue
        picked = relay.pickups(root) if picked is None else picked
        if not relay._answered(root, e, picked):
            out.append(e)
    return out


def question(e: dict) -> tuple[str, list[str], str]:
    """(text, options, recommended) of the question about message `e` to a workspace that is gone."""
    from orch import relay

    who, said = _name(e), relay._line(e.get("preview") or "", 120)
    text = f"{who} is no longer linked with this workspace, so no answer will come."
    if said and said != "-":
        text += f' You wrote: "{said}".'
    go_on = f"Go on without {who}"
    return text + " What now?", [go_on, KEEP_WAITING], go_on

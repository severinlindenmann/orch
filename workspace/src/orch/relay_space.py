"""ORCH-6223: what another workspace sent, on its way to a space: how often it was passed on by itself, and
the Inbox as the place where a person's rule, or a person, takes it from. A part of relay.py, in its own file."""

from __future__ import annotations

from pathlib import Path


def hops(body: dict) -> int:
    """How often a message was passed on by itself (body.hops); anything odd counts as none."""
    n = body.get("hops")
    return min(n, 99) if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


def drop(root: Path, msg: dict, who: str, words: str) -> tuple[str, None] | None:
    """ORCH-6223: a new request of a workspace that fits a person's rule goes to the Inbox for that space, and
    so does one passed on by itself too often (it waits there for a person). Only from a workspace that may
    give tasks: any other keeps the OK card."""
    from orch import inbox_drop, inbox_space, relay

    mid, frm = msg["id"], msg["from"]
    if not relay.may_give_tasks(root, frm):
        return None
    looped = hops(msg["body"]) >= inbox_space.HOPS_MAX
    if not looped:
        cfg = inbox_space.settings(root)
        ruled = inbox_space.rule_for(cfg, {"source": "workspace", "from": frm})
        if not ruled or msg.get("type") == "file":
            return None
    if msg.get("type") == "file":
        return relay._peer_file_drop(root, msg, who, words)
    r = inbox_drop.drop(
        root,
        [],
        text=words,
        source="workspace",
        frm=frm,
        from_name=who,
        by=relay._by_relay(frm),
        batch=relay._inbox_batch(msg),
        _relay_message=mid,
        _hops=hops(msg["body"]),
    )
    n = len(r["items"])
    return f"in the Inbox from outside: {n} item{'s' if n != 1 else ''}", None

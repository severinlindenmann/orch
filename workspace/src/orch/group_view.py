"""The groups as lists, for the CLI and the dashboard: hosted and joined ones. Read only; the state and the
rules stay in chat_groups."""

from __future__ import annotations

from pathlib import Path

from orch import group_authors, group_own, groupquestions, relay


def connectable(root: Path, g: dict) -> list[dict]:
    """Connected workspaces (text both ways) that are not in the group: who the host may still add."""
    from orch import chat_groups as cg

    held = set(cg._active(g, True))
    out = []
    for w in relay._read_dir(root).get("workspaces", []):
        cs, af = w.get("can_send") or {}, w.get("accepts_from") or {}
        if w.get("id") not in held and cs.get("text") and af.get("text"):
            out.append({"ws": w["id"], "name": cg._line(w.get("name") or w["id"], 60)})
    return out


def view(root: Path) -> dict:
    """Read-only data for the dashboard and `orch relay group list --json`: hosted and joined groups. A joined
    group whose question waits for this person names it (`asks`, ORCH-6913)."""
    from orch import chat_groups as cg

    st = cg._load(root)
    asks = groupquestions.waiting(root) if st["joined"] else {}
    hosted = []
    for g in st["hosted"].values():
        hosted.append(
            {
                "id": g["id"],
                "ticket": g["ticket"],
                "title": g["title"],
                "seq": g["seq"],
                "closed": g["closed"],
                "members": [
                    {
                        "ws": ws,
                        "name": m.get("name"),
                        "look": m.get("look"),
                        "joined_at": m.get("joined_at"),
                        "left_at": m.get("left_at"),
                        "reason": m.get("reason"),
                        "removed_by": m.get("removed_by"),
                        "seen": g["seen"].get(ws),
                        "host": ws == g["host"],
                        "added_by": m.get("added_by") if ws != g["host"] else None,
                        # chat groups version 1 when the member never reported one ("older orch")
                        "orch_version": m.get("orch_version"),
                        "chat_groups": None if ws == g["host"] else m.get("chat_groups", 1),
                    }
                    for ws, m in g["members"].items()
                ],
                "tasks": [{"delegate": d, **{k: v for k, v in r.items()}} for d, r in g["tasks"].items()],
                "connectable": connectable(root, g),
                "not_picked_up": cg._not_picked(root, g),
            }
        )
    joined = []
    known = group_authors.known_names(root)
    unsent = relay.not_sent(root) if any(j.get("mine") for j in st["joined"].values()) else {}
    for j in st["joined"].values():
        joined.append(
            {
                "host": j["host"],
                "id": j["id"],
                "ticket": j.get("ticket"),
                "title": j["title"],
                "members": group_authors.shown_members(known, j["members"]),
                "closed": j["closed"],
                "left": j["left"],
                "card": j.get("card"),
                "chat_before": group_authors.shown_before(known, j),
                "seq_max": j.get("seq_max", 0),
                "log": group_own.shown(
                    j, [group_authors.shown_line(known, j, x) for x in j["log"]], unsent
                ),
                "asks": asks.get((j["host"], j["id"])),
            }
        )
    return {"hosted": hosted, "joined": joined}

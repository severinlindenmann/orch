"""The Always list (message-standard.md §5.5, ORCH-2536): every live "Always" this workspace gave, with Take
back.

A grant says: this sender (a workspace, a phone or a webhook) may do this action here, in this scope,
without asking the person again. New grants live in `allows.json → grants` (guarded `.orch/secrets/`); a
v1 permanent allow (`allows.json → given`, mode permanent) is shown in the same list as a grant of scope
workspace, and Take back works the same for it (its token is removed, so its sender's next delegate or
start asks again).

Only a person gives or takes back a grant: a helper never widens its own sender's rights (§5.4). Taken-
back grants are kept with `taken_back_at` / `taken_back_by` for the history, never deleted. A person gives
one with `orch relay always add`, or with Always on a command's card (dashboard or phone, commands.give);
takes one back with `orch relay always take-back`, the dashboard, or from a paired phone (ORCH-2622).

"May have orch updated" (`update_orch`, ORCH-3016) lets that workspace's update requests run without asking:
orch then updates itself at a quiet moment (orch.updaterequest).

"May open new requests here" (the ORCH-2575 router) is a grant for `make_ticket`: `may_open_requests()` is
the router's lookup (a read, no AI call).
"""

from __future__ import annotations

import hashlib
import re
import secrets
from pathlib import Path

from orch import relay, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

ACTIONS = ("open_chat", "make_ticket", "start_ticket", "update_orch", "watch_ticket")
ACTION_WORDS = {
    "open_chat": "open a chat",
    "make_ticket": "open new requests",
    "start_ticket": "start tickets",
    "update_orch": "have orch updated",
    "watch_ticket": "watch tickets",
}
# what a person may type for an action besides its id and its words (`orch relay always add`)
ACTION_ALIASES = {
    "chat": "open_chat",
    "task": "make_ticket",
    "tasks": "make_ticket",
    "request": "make_ticket",
    "requests": "make_ticket",
    "start": "start_ticket",
    "work": "start_ticket",
    "watch": "watch_ticket",
}
# update_orch (ORCH-3016, orch.updaterequest): an update request of that workspace runs without asking; this
# workspace's own rule, never told to the phones (message-v2.schema.json knows the command actions only)
LOCAL_ACTIONS = ("update_orch", "watch_ticket")
# watch_ticket (ORCH-4062, orch.watch): that workspace may wait on a ticket here and hears when it is in
# Review or Done (title and status only); off until a person gives it, for the whole workspace or one ticket
V1_ACTION = {"delegate": "make_ticket", "start": "start_ticket"}
SENDER = re.compile(r"(ws_[a-z0-9]{10}|ph_[a-z0-9]{10}|webhook:wh_[a-z0-9]{10})")
CHAT = re.compile(r"c_[a-z0-9]{16}")
TICKET = re.compile(r"t_[a-z0-9]{4,16}")


def plain(value, limit: int) -> str:
    """A name from the relay, or typed text, as one cleaned line for a sentence."""
    return " ".join(clean_untrusted(str(value or ""), limit).split())


def _me(root: Path) -> str:
    return str(relay._read_dir(root).get("self") or "self")


def _v1_id(token: str) -> str:
    return "g_" + hashlib.sha256(token.encode()).hexdigest()[:16]


def _from_v1(g: dict, me: str) -> dict | None:
    """A v1 permanent allow as a grant of scope workspace (the start key stays in the title, §5.5)."""
    if g.get("mode") != "permanent" or g.get("kind") not in V1_ACTION:
        return None
    gid = g.get("grant_id") or (_v1_id(str(g["token"])) if g.get("token") else None)
    if not gid:
        return None
    out = {
        "id": gid,
        "sender": g.get("peer"),
        "receiver": me,
        "action": V1_ACTION[g["kind"]],
        "scope": {"of": "workspace"},
        "created_by": g.get("by") or "unknown",
        "v1": True,
    }
    if g.get("key"):
        out["key"] = g["key"]
    for k in ("created_at", "taken_back_at", "taken_back_by"):
        if g.get(k):
            out[k] = g[k]
    return out


def all_grants(root: Path) -> list[dict]:
    """Every grant, live and taken back, newest last."""
    a = relay.allows(root)
    me = _me(root)
    out = [dict(g) for g in a.get("grants", []) if isinstance(g, dict)]
    out += [x for g in a["given"] if isinstance(g, dict) and (x := _from_v1(g, me))]
    return out


def live(g: dict, now: str | None = None) -> bool:
    now = now or tickets.now()
    return not g.get("taken_back_at") and (not g.get("expires_at") or str(g["expires_at"]) > now)


def listing(root: Path, sender: str | None = None, all_: bool = False) -> list[dict]:
    """The Always list: live grants (with `all_` also the taken-back ones), optionally of one sender."""
    return [
        g for g in all_grants(root) if (all_ or live(g)) and (sender is None or g.get("sender") == sender)
    ]


def _person(by: str | None) -> str:
    """Only a person gives or takes back (§5.4, §5.5): a helper, a script or a phone's message never does."""
    from orch import msgtrust

    who = tickets.current_actor(by)
    if not str(who).startswith("human:") or msgtrust.current_origin() != "person":
        raise Refused(
            "Only a person gives or takes back an Always: at a terminal on this computer, or on the "
            "dashboard's Relay page."
        )
    return who


def _scope(scope: str) -> dict:
    if scope == "workspace":
        return {"of": "workspace"}
    kind, _, val = scope.partition(":")
    if kind == "chat" and CHAT.fullmatch(val):
        return {"of": "chat", "chat": val}
    if kind == "ticket" and TICKET.fullmatch(val):
        return {"of": "ticket", "ticket": val}
    raise Refused("Scope is workspace, chat:c_… or ticket:t_….")


def action_id(typed: str) -> str:
    """The action id for what a person typed: the id, its words ("open new requests") or a short word."""
    t = " ".join(str(typed).split()).casefold()
    words = {w: a for a, w in ACTION_WORDS.items()}
    act = t if t in ACTIONS else words.get(t) or ACTION_ALIASES.get(t)
    if act:
        return act
    known = "; ".join(f"{a} ({ACTION_WORDS[a]})" for a in ACTIONS)
    raise Refused(f"There is no action '{plain(typed, 40)}'. Type one of: {known}.")


def sender_id(root: Path, typed: str) -> str:
    """The sender's id for what a person typed: the id, or the name of one workspace or phone in the list."""
    if SENDER.fullmatch(typed):
        return typed
    d = relay._read_dir(root)
    rows = [
        w
        for kind in ("workspaces", "phones")
        for w in (d.get(kind) if isinstance(d.get(kind), list) else [])
        if isinstance(w, dict) and SENDER.fullmatch(str(w.get("id") or ""))
    ]
    wanted = typed.strip().casefold()
    hits = [w for w in rows if str(w.get("name") or "").strip().casefold() == wanted]
    # unlike `orch relay send`, a workspace never wins over a phone of the same name: an Always is a standing
    # right, and a workspace can be named like the person's phone
    if len(hits) == 1:
        return hits[0]["id"]
    if hits:
        ids = ", ".join(w["id"] for w in hits)
        raise Refused(f"More than one is called {plain(typed, 40)}. Type the id instead: {ids}.")
    known = ", ".join(f'"{plain(w.get("name"), 40)}" ({w["id"]})' for w in rows[:20])
    raise Refused(
        f"No workspace or phone is called {plain(typed, 40)}. "
        + (
            f"Type a name or id from this list: {known}."
            if known
            else "The list is empty: orch relay refresh."
        )
        + " A webhook is typed as webhook:wh_…."
    )


def give(root: Path, sender: str, action: str, scope: str = "workspace", by: str | None = None) -> dict:
    """Store one Always (a person's choice). `sender` and `action` may be names (sender_id, action_id). The
    same live grant again changes nothing and returns it."""
    who = _person(by)
    return record(root, sender_id(root, sender), action_id(action), _scope(scope), who)


def record(root: Path, sender: str, action: str, sc: dict, who: str) -> dict:
    """Write one Always for a person the caller has checked (`give` at this computer; a proven Always answer
    on a command's card, commands.give). The same live grant again changes nothing and returns it."""
    if not str(who).startswith("human:") or not SENDER.fullmatch(sender) or action not in ACTIONS:
        raise Refused("Only a person gives an Always, for a known sender and action.")
    for g in listing(root, sender):
        if g["action"] == action and g["scope"] == sc and not g.get("v1"):
            return g
    g = {
        "id": "g_" + secrets.token_hex(8),
        "sender": sender,
        "receiver": _me(root),
        "action": action,
        "scope": sc,
        "created_by": who,
        "created_at": tickets.now(),
    }
    relay.edit_allows(root, lambda a: a.setdefault("grants", []).append(g))
    return g


def end(root: Path, gid: str, by: str | None = None) -> dict:
    """Take one Always back. Kept for the history; a v1 allow also loses its token. Twice: same answer."""
    return end_as(root, gid, _person(by))


def end_as(root: Path, gid: str, who: str) -> dict:
    """Take one Always back for a person the caller has checked (`end` at this computer; a paired phone whose
    person may decide here, commands.phone_ends_always). Under the commands lock, so a command the grant let
    through and that has not started never starts after this (message-standard.md section 5.5)."""
    from orch import commands

    if not str(who).startswith("human:"):
        raise Refused("Only a person takes an Always back.")
    at = tickets.now()
    me = _me(root)

    def back(a):
        for g in a.get("grants", []):
            if isinstance(g, dict) and g.get("id") == gid:
                if not g.get("taken_back_at"):
                    g["taken_back_at"], g["taken_back_by"] = at, who
                return dict(g)
        for g in a["given"]:
            x = _from_v1(g, me) if isinstance(g, dict) else None
            if x and x["id"] == gid:
                if not g.get("taken_back_at"):
                    g["grant_id"] = gid  # the id stays once the token is gone
                    g.pop("token", None)
                    g["taken_back_at"], g["taken_back_by"] = at, who
                return _from_v1(g, me) or x
        return None

    with commands.lock(root):
        out = relay.edit_allows(root, back)
        if out is not None:
            d = commands._load(root)
            commands.grant_taken_back(root, d, gid)
            commands._save(root, d)
    if out is None:
        raise Refused(f"No Always {gid} here. See them with: orch relay always")
    return out


def covers(g: dict, chat: str | None = None, ticket: str | None = None) -> bool:
    """Does the grant's scope cover this chat / ticket (ms_grant_covers; an unknown scope never matches)."""
    sc = g.get("scope") or {}
    if sc.get("of") == "workspace":
        return True
    if sc.get("of") == "chat":
        return chat is not None and sc.get("chat") == chat
    if sc.get("of") == "ticket":
        return ticket is not None and sc.get("ticket") == ticket
    return False


def fits(
    root: Path, sender: str, action: str, chat: str | None = None, ticket: str | None = None
) -> dict | None:
    """The live grant that lets `sender` do `action` here (in that chat / on that ticket), else None."""
    for g in listing(root, sender):
        if g.get("action") == action and covers(g, chat, ticket) and not (g.get("v1") and g.get("key")):
            return g
    return None


def may_open_requests(root: Path, sender: str, chat: str | None = None) -> bool:
    """The router's lookup (ORCH-2575): may this sender open new requests here without asking? = a make_ticket
    grant that covers the chat."""
    return fits(root, sender, "make_ticket", chat) is not None


def start_rule(root: Path, sender: str) -> dict:
    """Settings > Relay (ORCH-6262): {"starts": requests of this workspace start here without asking,
    "grants": [the id of every live Always that lets them]}. An older standing allow for tasks counts too.
    Take back ends all of them, so the next request asks again."""
    ids = [
        str(g["id"])
        for g in listing(root, sender)
        if g.get("action") == "make_ticket" and (g.get("scope") or {}).get("of") == "workspace"
    ]
    return {"starts": relay.may_give_tasks(root, sender), "grants": ids}


def line(root: Path, g: dict) -> str:
    """One plain line for the list: 'Management may start tickets here (whole workspace). Taken back …'"""
    who = relay._shown_name(root, str(g.get("sender")), str(g.get("sender")))
    sc = g.get("scope") or {}
    where = {
        "workspace": "whole workspace",
        "chat": f"chat {sc.get('chat')}",
        "ticket": f"ticket {sc.get('ticket')}",
    }
    words = ACTION_WORDS.get(g.get("action"), str(g.get("action")))
    if g.get("key"):
        words += f" named {g['key']}"
    out = f"{g['id']}  {who} may {words} here ({where.get(sc.get('of'), 'unknown scope')})"
    if g.get("taken_back_at"):
        out += f", taken back {g['taken_back_at']}"
    return out

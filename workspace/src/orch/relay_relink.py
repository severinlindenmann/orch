"""Messages that waited while this workspace was linked to the relay again (ORCH-6634).

A workspace the admin links again gets a new id. What still waits in .orch/outbox/ names the old one, and the
relay takes a message only from the workspace that sends it: every waiting message was lost with "`from` must
be the authenticated workspace". `connect` notes the id it had on the same relay, and the flush makes such a
message again with the new id: the same message id and words, sealed again only when our own current key
sealed it before. A message written for another relay never goes to this one, and a group's line belongs to
the old member."""

from __future__ import annotations

import re
from pathlib import Path

from orch import msgsig, net
from orch.net import Refused

EARLIER = "relay-earlier.json"  # in .orch/secrets/: {schema, links: [{url, workspace}]}, newest last
SCHEMA = "orch.relay-earlier/1"
KEEP = 8
_WS = re.compile(r"ws_[a-z0-9]{10}")

OTHER_LINK = "It was written before this workspace was linked to this relay. Send it again."
GROUP_LINE = (
    "This workspace was linked again while this group line waited, and the group knows it by its old link. "
    "Once it is back in the group, write the line again."
)
FILE = (
    "This workspace was linked again while this file waited, and the relay kept it for the old link. "
    "Send it again."
)
MAYBE = (
    "It was sent just before this workspace was linked again and may have arrived. "
    "Look there before you repeat it."
)
NO_KEY = "This workspace's own key could not be read right now. orch tries again."
NOT_OURS = (
    "This workspace was linked again while it waited, and orch could not check who wrote it. Send it again."
)


def _links(root: Path) -> list[dict]:
    d = net.read_json(net.secrets_dir(root) / EARLIER, None)
    links = d.get("links") if isinstance(d, dict) and d.get("schema") == SCHEMA else None
    return [
        x
        for x in (links if isinstance(links, list) else [])
        if isinstance(x, dict) and isinstance(x.get("url"), str) and _WS.fullmatch(str(x.get("workspace")))
    ]


def note(root: Path, before) -> None:
    """Called by `connect` once the new link stands: `before` is the relay.json it replaced."""
    now = net.read_json(net.secrets_dir(root) / "relay.json", None)
    if not isinstance(before, dict) or not isinstance(now, dict):
        return
    old = {"url": before.get("url"), "workspace": before.get("workspace")}
    me = {"url": now.get("url"), "workspace": now.get("workspace")}
    if old == me or not isinstance(old["url"], str) or not _WS.fullmatch(str(old["workspace"])):
        return
    links = [x for x in _links(root) if x not in (old, me)]
    net.write_json(net.secrets_dir(root) / EARLIER, {"schema": SCHEMA, "links": [*links, old][-KEEP:]}, True)


def _renamed(value, old: str, new: str):
    """`value` with every field that IS the old id set to the new one (`from`, a ticket's `owner`, ...)."""
    if isinstance(value, dict):
        return {k: _renamed(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_renamed(v, old, new) for v in value]
    return new if value == old else value


def _own_chat(root: Path, chat, ticket, old: str, new: str):
    """A chat id is made from the workspace's id: our General chat and our tickets' chats get their new one.
    Any other chat is another workspace's and stays."""
    from orch import chatstate, commands, tickets

    if chat == commands.general_chat(old):
        return commands.general_chat(new)
    tids = [ticket["id"]] if isinstance(ticket, dict) and isinstance(ticket.get("id"), str) else []
    for tid in tids or [t["id"] for t in tickets.list_all(root)]:
        if chat == chatstate.chat_id(old, tid):
            return chatstate.chat_id(new, tid)
    return chat


def twice(root: Path, e: Refused) -> Refused:
    """The relay says it has this message id already. After a new link that can be the same message, taken
    under the old one: its words must not make the person send a task a second time."""
    if getattr(e, "status", None) != 409 or not _links(root):
        return e
    err = Refused(MAYBE)
    err.status = 409
    return err


def _later() -> Refused:
    err = Refused(NO_KEY)
    err.unchecked = True  # nothing is wrong with the message: it waits (relay_send._flush_outbox)
    return err


def remake(root: Path, msg: dict) -> dict | None:
    """`_remake`; a file that is no whole message (damaged, written by hand) is refused, never a crash that
    keeps every message behind it waiting."""
    try:
        return _remake(root, msg)
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise Refused(NOT_OURS) from e


def _remake(root: Path, msg: dict) -> dict | None:
    """The waiting message `msg` as this workspace sends it now. None: it already names this workspace. Raises
    Refused, in words for the person, when it cannot go out under the new link."""
    from orch import commands, msgtrust, relay, signkey

    if msg.get("from") is None:
        return None  # it names no link, old or new: the relay says what is wrong with it, as before
    cfg = relay._cfg(root)
    me, old = cfg["workspace"], msg.get("from")
    if old == me:
        return None
    if {"url": cfg["url"], "workspace": old} not in _links(root):
        raise Refused(OTHER_LINK)
    env, v2 = msg.get("envelope"), msg.get("schema") == msgtrust.V2_SCHEMA
    said = {k: v for k, v in msg.items() if k != "envelope"}
    signed = None
    if env is not None:
        try:
            pub = signkey.public_key(root)
        except Refused:
            pub = None
        if pub is None:
            raise _later()
        try:  # only what our own key signed is signed again, read from the signed bytes
            e = msgsig.read_envelope(env)
            signed = msgsig.read_strict_json(e.signed)
            ours = (
                e.key_id == msgsig.key_id(pub)
                and msgsig.verify_raw(pub, msgsig.signature_input("msg", e.signed), e.sig)
                and signed.get("from") == old
                and signed.get("id") == msg.get("id")
            )
        except (msgsig.SigError, ValueError, AttributeError):
            ours = False
        if not ours:
            raise Refused(NOT_OURS)
    body = (signed or said).get("body")
    if isinstance(body, dict) and isinstance(body.get("group"), dict):
        raise Refused(GROUP_LINE)
    if (signed or said).get("type") == "file" or (signed or said).get("attachments"):
        raise Refused(FILE)
    if v2:
        if signed is not None:  # the host's `seq` stands outside the signed bytes (msgtrust.seal_v2)
            said = {**signed, **({"seq": msg["seq"]} if "seq" in msg else {})}
        out = _renamed(said, old, me)
        out["chat"] = _own_chat(root, said.get("chat"), said.get("ticket"), old, me)
        if commands.is_command(out) and "params_sha256" in (out.get("command") or {}):
            out["command"]["params_sha256"] = commands.params_sha(out)  # an Allow is bound to the chat too
        try:
            sealed = msgtrust.seal_v2(root, out) if signed is not None else out
        except Refused:
            raise _later() from None
        if signed is not None and "envelope" not in sealed:
            raise _later()
        return sealed
    out = _renamed(said, old, me)
    if signed is None:
        return out
    try:
        fresh = msgtrust.sign_again(root, env, _renamed(signed, old, me))
    except Refused:
        raise _later() from None
    if fresh is None:
        raise Refused(NOT_OURS)
    if out.get("type") == "question":
        relay._note_signed_question(root, out["id"], fresh)  # its answer names these bytes
    return {**out, "envelope": fresh}

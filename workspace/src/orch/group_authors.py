"""A group line shows whose it is, and what happens when it does not (ORCH-6736).

The host hands on a member's text, file and answer with the member's own envelope, unchanged; every other
member checks it (msgtrust). Here: the file message with that envelope, which file may still be handed to
a member who joins later, what a member keeps and says about a copy it did not take, and the stop for a
key in what is written into a group. The numbering, the state and the sends stay in chat_groups."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from orch import msgsig, msgtrust, phone_view

REFUSED_TOLD_S = 3600  # the group hears at most once an hour that something of one member is not taken here


def no_secret(root: Path, body: dict, what: str) -> None:
    """R5.2: a key or password in what is written into a group stops the send and the writer is told, as for
    one workspace. It is not sent with the key hidden: the others would read [hidden] and the writer never
    knew (ORCH-6736). redact stays the second net, and what only it would hide counts too."""
    from orch import chat_groups, secretscan

    secretscan.refuse_if_secret_in(root, body, what)
    for text in body.values():
        if phone_view.redact(text).count(phone_view.HIDDEN) > text.count(phone_view.HIDDEN):
            raise chat_groups.Refused(
                f"The {what} has something that looks like a key or password, so nothing was sent. "
                "Take it out and send it again."
            )


def file_body(
    g: dict, gw: dict, oid: str, origin_from: str, blob_id: str, name: str, size: int, sha: str, mime: str,
    ttl: str, at: str, author: dict | None = None,
) -> dict:  # fmt: skip
    """The `file` message a member gets."""
    from orch import chat_groups

    by, via, phone = chat_groups._by_via(origin_from, g["host"])
    body = {
        "blob_id": blob_id,
        "name": name,
        "size": size,
        "sha256": sha,
        "text": ttl,
        "group": gw,
        "by": by,
        "via": via,
        "share": {"kind": "image" if mime.startswith("image/") else "file", "title": ttl, "mime": mime},
        "origin": {"id": oid, "from": origin_from, "at": at},
    }
    if phone:
        body["phone"] = phone
    if author:
        body["author"] = author
    return body


def file_goes(g: dict, f: dict) -> bool:
    """May a file shared before still be handed on? A member's own only with its envelope, while it is in the
    group and before the envelope is too old: the receiver refuses anything else."""
    from orch import chat_groups

    if not f["origin_from"].startswith("ws_") or f["origin_from"] == g["host"]:
        return True
    try:
        at = datetime.fromisoformat(str(f["at"]).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    fresh = chat_groups._now_epoch() - at < msgsig.MAX_AGE_MS / 1000 - 86400
    return bool(f.get("author")) and f["origin_from"] in chat_groups._active(g) and fresh


def not_passed_on(gw: dict, names: list[str]) -> dict:
    """What a member who joined later is told about files shared before that cannot go on: never silent."""
    from orch import chat_groups

    text = f"Shared before you came and not passed on: {', '.join(names)}. Ask for it to be shared again."
    return {
        "text": text[: chat_groups.TEXT_MAX],
        "group": gw,
        "by": gw["host"],
        "via": "helper",
        "update": {"kind": "note"},
    }


def passed_via(m: dict) -> str:
    """The `via` a host puts on a member's text: "written by the person" only when it is proven, because every
    receiver refuses the copy otherwise (ORCH-6836)."""
    from orch import msgtrust, tickets

    by_person = (m.get("body") or {}).get("via") == tickets.PERSON_VIA and msgtrust.from_person(m)
    return tickets.PERSON_VIA if by_person else "helper"


def refused_notice(m: dict, code: str) -> dict | None:
    """What is kept of a group copy the host sent (its own envelope checked out) but whose author could not be
    checked (msgtrust): a line of our own words with the copy's id and number, so the later lines do not wait
    behind it (ORCH-6736). Nothing the message carried is in it, and it names no origin: the member's message
    still counts as new when it comes again. `refused` is ours alone (check_incoming
    takes it off every message that comes in)."""
    from orch import chat_groups

    if not chat_groups.is_group_message(m):
        return None
    gw, o = m["body"]["group"], m["body"].get("origin")
    frm = o.get("from") if isinstance(o, dict) else None
    names = {x["ws"]: chat_groups._line(x.get("name") or x["ws"], 60) for x in gw["members"]}
    if m["from"] != gw["host"] or not chat_groups._opt(chat_groups.WS_RE, frm):
        return None
    who, host = names.get(frm, frm), names.get(gw["host"], gw["host"])
    what = "a file" if m["type"] == "file" else "a message"
    why = (
        f"{host} passed it on without what shows that it is from {who}. {host} needs an orch update, then "
        f"{who} can send it again."
        if code == msgtrust.NO_ENVELOPE
        else f"It could not be shown that it is from {who}. {who} can send it again."
    )
    body = {
        "text": f"{what.capitalize()} from {who} was not taken here. {why}",
        "group": gw,
        "by": gw["host"],
        "via": "helper",
        "update": {"kind": "note"},
    }
    kept = {k: m[k] for k in ("schema", "id", "from", "to", "created_at", "ticket") if k in m}
    note = {**kept, "type": "text", "body": body}
    # the rules are for what is kept: news the copy should not carry must not hold the later lines back
    if chat_groups.message_errors(note):
        return None
    told = {"from": frm, "text": f"did not take {what} from {who}. {why}"}
    return {**note, "refused": told}


def tell_refused(root: Path, st: dict, m: dict) -> None:
    """The group hears it too, so the writer and the host know. Bounded per writer: two workspaces never
    answer each other's notes without end."""
    from orch import chat_groups

    gw, r = m["body"]["group"], m["refused"]
    j = st["joined"].get(chat_groups._jkey(gw["host"], gw["id"]))
    if j is None or j["left"] or j["closed"]:
        return
    now, told = chat_groups._now_epoch(), j.setdefault("refused_told", {})
    if now - float(told.get(r["from"], 0)) < REFUSED_TOLD_S:
        return
    told[r["from"]] = now
    me = chat_groups._me(root)
    body = {
        "text": f"{chat_groups._own_name(root, st) or me} {r['text']}"[: chat_groups.TEXT_MAX],
        "group": chat_groups._wire_joined(j),
        "by": me,
        "via": "helper",
        "update": {"kind": "note"},
    }
    chat_groups._own_sent(j, chat_groups._send(root, j["host"], "text", body, j.get("ticket")))

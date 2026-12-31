"""A group line shows whose it is, and what happens when it does not (ORCH-6736).

The host hands on a member's text, file and answer with the member's own envelope, unchanged; every other
member checks it (msgtrust). Here: the file message with that envelope, which file may still be handed to
a member who joins later, what a member keeps and says about a copy it did not take, what the host notes
about a member's answer it did not apply, and the stop for a key in what is written into a group. The
numbering, the state and the sends stay in chat_groups."""

from __future__ import annotations

import contextlib
from datetime import datetime
from pathlib import Path

from orch import history, msgsig, msgtrust, phone_view, relay, tickets
from orch.errors import LockBusy, Refused
from orch.text import clean_untrusted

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
    by_person = (m.get("body") or {}).get("via") == tickets.PERSON_VIA and msgtrust.from_person(m)
    return tickets.PERSON_VIA if by_person else "helper"


def refused_notice(m: dict, code: str, kept: dict | None = None) -> dict | None:
    """What is kept of a group copy the host sent (its own envelope checked out) but whose author could not be
    checked (msgtrust), or that cannot be read: a line of our own words with the copy's id and number, so the
    later lines do not wait behind it (ORCH-6736). Nothing the message carried is in it, and it names no
    origin: the member's message still counts as new when it comes again. `refused` is ours alone
    (check_incoming takes it off every message that comes in).
    kept: the group as we know it. A line that cannot be read says nothing but its number (ORCH-6807)."""
    from orch import chat_groups

    if not chat_groups.is_group_message(m):
        return None
    unread = code == msgtrust.UNREADABLE
    gw, o = m["body"]["group"], m["body"].get("origin")
    if unread:
        if kept is None:
            return None
        gw = {**chat_groups._wire_joined(kept), "seq": gw.get("seq")}
    frm = gw["host"] if unread else o.get("from") if isinstance(o, dict) else None
    names = {x["ws"]: chat_groups._line(x.get("name") or x["ws"], 60) for x in gw["members"]}
    if m["from"] != gw["host"] or not chat_groups._opt(chat_groups.WS_RE, frm):
        return None
    who, host = names.get(frm, frm), names.get(gw["host"], gw["host"])
    what = "a file" if m["type"] == "file" else "a message"
    if unread:
        why = relay.NOT_READABLE
    elif code == msgtrust.NO_ENVELOPE:
        why = (
            f"{host} passed it on without what shows that it is from {who}. {host} needs an orch update, "
            f"then {who} can send it again."
        )
    else:
        why = f"It could not be shown that it is from {who}. {who} can send it again."
    body = {
        "text": f"{what.capitalize()} from {who} was not taken here. {why}",
        "group": gw,
        "by": gw["host"],
        "via": "helper",
        "update": {"kind": "note"},
    }
    note = {k: m[k] for k in ("schema", "id", "from", "to", "created_at", "ticket") if k in m}
    if unread:
        note["ticket"] = gw["id"].removeprefix("grp_")
    note |= {"type": "text", "body": body}
    # the rules are for what is kept: news the copy should not carry must not hold the later lines back
    if chat_groups.message_errors(note):
        return None
    told = {"from": frm, "text": f"did not take {what} from {who}. {why}"}
    return {**note, "refused": told}


def notice_for(root: Path, m: dict, v: msgtrust.Verdict) -> dict | None:
    """The line of ours for a refused group copy, on arrival and when a held one is refused later. Never
    fails the pull or the refresh. One that cannot be read leaves only the group and its number: the words
    come when it is its turn (`put_aside`), the group may still be on its way in the same pull."""
    from orch import chat_groups

    if v.kind != "refused" or not v.group_copy:
        return None
    try:
        with contextlib.suppress(KeyError, TypeError, ValueError, AttributeError):
            if v.code != msgtrust.UNREADABLE and (notice := refused_notice(m, v.code)):
                return notice
        gw = m["body"]["group"]
        gid = chat_groups._opt(chat_groups.GID_RE, gw.get("id"))
        if not gid or gw.get("host") != m["from"] or not chat_groups.valid_seq(gw.get("seq")):
            return None
        body = {"group": {"id": gid, "host": m["from"], "seq": gw["seq"]}}
        kept = {k: m[k] for k in ("schema", "id", "from", "to", "created_at") if k in m}
        return {**kept, "type": "text", "body": body, "refused": {"unreadable": True}}
    except (Refused, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
        relay.log_send_failure(root, "the note that a group message was not taken", e)
        return None


def put_aside(root: Path, m: dict) -> bool:
    """A line of the host that cannot be read, or that the group rules refused: our own line takes its number.
    Only a number that is still open: a line taken before (a copy sent twice) leaves no second one. False: it
    has no place in a group we are in."""
    from orch import chat_groups

    try:
        gw = m["body"]["group"]
        j = chat_groups._load(root)["joined"].get(f"{m['from']}/{gw.get('id')}")
        seq = gw.get("seq")
        if j is None or j["left"] or j["closed"] or not chat_groups.valid_seq(seq):
            return False
        if str(seq) in (j.get("buf") or {}) or seq < (j.get("next_seq") or seq):
            return True
        notice = refused_notice(m, msgtrust.UNREADABLE, j)
        if notice is None:
            return False
        chat_groups.receive(root, notice)
        return True
    except LockBusy:
        raise  # not handled yet: the next pull takes the message again
    except (Refused, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
        relay.log_send_failure(root, "the note that a group message was not taken", e)
        return False


def apply_line(st: dict, j: dict, m: dict, me: str, **how) -> dict:
    """`chat_groups._member_apply`, whole or not at all. When the line cannot be read, our own takes its
    place: it never breaks the message that filled the gap before it, nor holds back the ones after it
    (ORCH-6807)."""
    from orch import chat_groups

    before = dict(j)  # _member_apply replaces values of `j`, it changes none in place before it can fail
    try:
        return chat_groups._member_apply(st, j, m, me, **how)
    except (KeyError, TypeError, ValueError, AttributeError):
        j.clear()
        j.update(before)
        note = refused_notice(m, msgtrust.UNREADABLE, j)
        if note is None:
            return chat_groups._drop(st, m, "it could not be read")
        return chat_groups._member_apply(st, j, note, me, **how)


def tell_refused(root: Path, st: dict, m: dict) -> None:
    """The group hears it too, so the writer and the host know. Bounded per writer: two workspaces never
    answer each other's notes without end. The host makes the member list, so every writer that is not a
    workspace we know counts as one: invented ones do not each bring a note (ORCH-6807)."""
    from orch import chat_groups

    gw, r = m["body"]["group"], m["refused"]
    j = st["joined"].get(chat_groups._jkey(gw["host"], gw["id"]))
    if j is None or j["left"] or j["closed"]:
        return
    now, told = chat_groups._now_epoch(), j.setdefault("refused_told", {})
    writer = r["from"] if chat_groups._entry(root, r["from"]) else "unknown"
    if now - float(told.get(writer, 0)) < REFUSED_TOLD_S:
        return
    told[writer] = now
    me = chat_groups._me(root)
    body = {
        "text": f"{chat_groups._own_name(root, st) or me} {r['text']}"[: chat_groups.TEXT_MAX],
        "group": chat_groups._wire_joined(j),
        "by": me,
        "via": "helper",
        "update": {"kind": "note"},
    }
    msg = chat_groups._send(root, j["host"], "text", body, j.get("ticket"))
    chat_groups._own_sent(j, msg, show=False)  # orch's own note, not something said here


def note_answer_refused(root: Path, asked: dict, m: dict, why: str) -> None:
    """A member's answer to our question was refused. A real, current member within its rate limit, for a
    still open question: one line in the ticket's history (once per question and sender). Anybody else (not a
    member, closed group, over the rate limit, unknown question): the debug log only, never the ticket."""
    from orch import chat_groups, diag

    frm = str(m.get("from"))
    short = clean_untrusted(why.removeprefix("not applied: "), 200)
    with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
        g = chat_groups._load(root)["hosted"].get(asked.get("group"))
        ok = g is not None and not g["closed"] and frm in chat_groups._active(g)
        if ok:  # the member rate limit comes before any ticket write
            ok = (
                chat_groups._host_ctx(g)["host_state"]["last_minute"].get(frm, {}).get("msgs", 0)
                < chat_groups.RATE["msgs_per_min"]
            )
        q = next(
            (x for x in tickets.load(root, asked["ticket"])["questions"] if x["id"] == asked["question_id"]),
            None,
        )
        if not ok or q is None or q.get("answer") is not None:
            diag.log("relay.group_answer_refused", "warn", root=root, frm=frm, why=short)
            return
        who = "agent:relay"
        qid = chat_groups._line(str(asked["question_id"]), 20)
        line = f"Answer from {chat_groups._line(frm, 60)} to {qid} not applied: {short}"

        def add(t):
            q2 = next((x for x in t["questions"] if x["id"] == asked["question_id"]), None)
            if q2 is None or q2.get("answer") is not None:  # answered meanwhile: nothing to say
                return
            if any(h.get("text") == line for h in history.lines(root, t)):  # once per question and sender
                return
            tickets.add_history(t, who, line, "relay")

        tickets.apply_op(root, asked["ticket"], add, by=who)

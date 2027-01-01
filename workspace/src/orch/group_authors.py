"""A group line shows whose it is, and what happens when it does not (ORCH-6736).

The host hands on a member's text, file and answer with the member's own envelope, unchanged; every other
member checks it (msgtrust). Here: the file message with that envelope, which file may still be handed to
a member who joins later, what a member keeps and says about a copy it did not take, what the host notes
about a member's answer it did not apply, and the stop for a key in what is written into a group. The
numbering, the state and the sends stay in chat_groups."""

from __future__ import annotations

import contextlib
import re
from datetime import datetime
from pathlib import Path

from orch import history, msgsig, msgtrust, phone_view, relay, tickets
from orch.errors import LockBusy, Refused
from orch.text import clean_untrusted

REFUSED_TOLD_S = 3600  # the group hears at most once an hour that something of one member is not taken here


# ---- our own names ----------------------------------------------------------------------------------------
# In a group of another workspace a workspace we know shows under the name WE have for it (ORCH-6914). Only
# where a line is shown: what is stored, and with it everything that is sent, keeps the names the owner gave.


def known_names(root: Path) -> dict[str, str]:
    """{ws id: our name for it}, from this workspace's own list."""
    rows = relay._read_dir(root).get("workspaces", [])
    named = {
        w["id"]: " ".join(clean_untrusted(str(w.get("name") or ""), 60).split())
        for w in (rows if isinstance(rows, list) else [])
        if isinstance(w, dict) and isinstance(w.get("id"), str)
    }
    return {ws: name for ws, name in named.items() if name}


def names_in_line(j: dict, m: dict, item: dict) -> dict:
    """{ws: the owner's name for it} for the workspaces that a line written by orch speaks of: our own note
    about a refused copy, and the group's news. {} for what somebody wrote: words are never changed."""
    if isinstance(own := m.get("refused"), dict):
        return dict(own.get("names") or {})
    ev = item.get("event") or {}
    if not ev.get("ws"):
        return {}
    said = {x["ws"]: x["name"] for x in j["members"] if isinstance(x, dict) and x.get("name")}
    if ev.get("name"):
        said[ev["ws"]] = ev["name"]
    return {ws: said[ws] for ws in (ev["ws"], j["host"]) if ws in said}


def _renamed(text: str, names: dict, known: dict[str, str]) -> str:
    """`text` with each name in `names` as we call that workspace; all in one pass, the longest first."""
    swap = {said: known[ws] for ws, said in names.items() if ws in known and said}
    if not swap:
        return text
    words = "|".join(re.escape(s) for s in sorted(swap, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{words})(?!\w)", lambda hit: swap[hit.group()], text)


def shown_members(known: dict[str, str], members: list) -> list:
    return [{**x, "name": known.get(x["ws"], x.get("name"))} for x in members if isinstance(x, dict)]


def shown_line(known: dict[str, str], j: dict, item: dict) -> dict:
    """One kept line of a group as it is shown here."""
    out = {k: v for k, v in item.items() if k != "names"}
    by = item.get("by")
    if by == "you" and j["host"] in known:
        out["shown"] = f"{known[j['host']]} (person)"
    elif by in known:
        out["shown"] = known[by]
    if item.get("names"):
        out["text"] = _renamed(str(item.get("text") or ""), item["names"], known)
    if (ev := item.get("event")) and ev.get("ws") in known:
        out["event"] = {**ev, "name": known[ev["ws"]]}
    return out


def shown_before(known: dict[str, str], j: dict) -> dict | None:
    """The chat before we came: a member's line there has a name only, so it is ours when that name is the
    one of a single member."""
    before = j.get("chat_before")
    if not isinstance(before, dict):
        return before
    said = [x.get("name") for x in j["members"] if isinstance(x, dict)]
    ours = {
        x["name"]: known[x["ws"]]
        for x in j["members"]
        if isinstance(x, dict) and x["ws"] in known and said.count(x.get("name")) == 1
    }
    lines = [
        {**x, "name": ours[x["name"]]} if x.get("who") == "member" and x.get("name") in ours else x
        for x in before.get("lines") or []
    ]
    return {**before, "lines": lines}


def named_both_ways(root: Path, j: dict) -> list[dict]:
    """The members for an @ in our own words: by our name; by the owner's name too where that is nobody
    else's."""
    known = known_names(root)
    rows = shown_members(known, j["members"])
    taken = {str(x.get("name") or "").casefold() for x in rows}
    more = [
        {"ws": x["ws"], "name": x["name"]}
        for x in j["members"]
        if isinstance(x, dict) and x.get("name") and x["name"].casefold() not in taken
    ]
    return rows + more


def own_note(root: Path, j: dict | None, m: dict, res: dict) -> None:
    """What the inbox says about a group line ("group Studio - Archive: ...") with our own names in front;
    the words after them stay, unless they are orch's own about a refused line."""
    head, colon, words = str(res.get("note") or "").partition(": ")
    if j is None or not head.startswith(("group ", "ticket card from ")):
        return
    by = m["body"].get("by")
    names = {x["ws"]: x.get("name") for x in j["members"] if x.get("ws") in (by, j["host"])}
    known, told = known_names(root), m.get("refused")
    if isinstance(told, dict):
        words = _renamed(words, told.get("names") or {}, known)
    res["note"] = _renamed(head, names, known) + colon + words


def member_marker(root: Path, ticket: dict):
    """(line, entry) -> the line of a ticket page for the person's devices, with `member` {ws, name} when a
    member of the ticket's group wrote it: a push can then say who (ORCH-6914). Only for a relay that takes
    it: an older one refuses a page with a field it does not know."""
    from orch import chat_groups, onesend

    def plain(line: dict, entry: dict) -> dict:
        return line

    rel = (ticket.get("ext") or {}).get("relay") if isinstance(ticket.get("ext"), dict) else None
    if not (isinstance(rel, dict) and rel.get("group")) or not onesend.serves(root, onesend.PUSH_GROUP):
        return plain
    g = chat_groups._load(root)["hosted"].get(f"grp_{ticket.get('id')}")
    if not isinstance(g, dict):
        return plain
    writers: dict[str, list[dict]] = {}
    for ws, m in g["members"].items():
        if ws != g["host"]:
            name = chat_groups._line(m.get("name") or ws, 60) or ws
            writers.setdefault(chat_groups._by_name(g, ws), []).append({"ws": ws, "name": name})

    def named(line: dict, entry: dict) -> dict:
        who = writers.get(str(entry.get("by")), [])
        from_group = str(entry.get("text") or "").startswith(("Group: ", "Group file: "))
        if len(who) == 1 and from_group and line.get("chat") is True and line.get("role") == "agent":
            line["member"] = who[0]  # two members with one name: nobody is named
        return line

    return named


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
    # names: whom our line speaks of, as the owner calls them; the page shows our own names (shown_line)
    told = {
        "from": frm,
        "text": f"did not take {what} from {who}. {why}",
        "names": {frm: who, gw["host"]: host},
    }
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

"""The Relay tab's "Send a message", group chats and the Contacts clicks are what the dashboard shows of the relay add-on. Everything that names the add-on lives
in this file (the other dashboard sources name no add-on; a test keeps it that way)."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path


def _actions():
    from . import actions  # imported late: actions builds its op table from this file

    return actions


def _bad(msg):
    return _actions().BadRequest(msg)


PEER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def _relay_send(a):
    """Send a text to a workspace or phone from the Relay tab: `orch relay send <peer> -- <text>`."""
    acts = _actions()
    acts._only(a, ("workspace", "text"))
    peer = a.get("workspace")
    if not (isinstance(peer, str) and PEER.fullmatch(peer)):
        raise _bad("Choose who to send to.")
    return ["relay", "send", peer], [], [acts._text(a.get("text"), "message")]


def _message_id(v):
    if not isinstance(v, str) or not re.fullmatch(r"m_[a-z0-9]{16}", v):
        raise _bad("That is not a message id.")
    return v


def _relay_reply(a):
    acts = _actions()
    acts._only(a, ("to", "message", "text"))
    words, flags, tail = _relay_send({"workspace": a.get("to"), "text": a.get("text")})
    return words, [*flags, "--reply-to", _message_id(a.get("message"))], tail


def _relay_topic(a):
    acts = _actions()
    acts._only(a, ("message", "title"))
    return (
        ["relay", "topic"],
        ["--from", _message_id(a.get("message"))],
        [acts._text(a.get("title"), "title")],
    )


MOBILE_REQUIRED_ADDONS = {"relay.reply": "relay", "relay.topic": "relay", "webhook.off": "relay"}


def _group_ticket(a):
    acts = _actions()
    return acts._tid(a.get("ticket"))


GROUP_ID = re.compile(r"grp_t_[a-z0-9]{6,16}")


def _group_to(a) -> list[str]:
    """`to`: the workspaces picked from the @ list (ids only, at most 7): one `--to` each. None named: the
    helpers stay quiet."""
    to = a.get("to", [])
    if not (
        isinstance(to, list) and len(to) <= 7 and all(isinstance(x, str) and PEER.fullmatch(x) for x in to)
    ):
        raise _bad("Choose who to ask from the list.")
    return [f for x in to for f in ("--to", x)]


def _group_say(a):
    """Write into a group chat. As the host (`ticket`): `orch relay group say <ticket> --dashboard -- <text>`.
    In a group this workspace was invited to (`group` + `host`): a member message to the host,
    `orch relay group reply <host> <group> -- <text>`. `to` (optional): the helpers asked with @."""
    acts = _actions()
    if "ticket" in a:
        acts._only(a, ("ticket", "text", "to"))
        return (
            ["relay", "group", "say", _group_ticket(a)],
            ["--dashboard", *_group_to(a)],
            [acts._text(a.get("text"), "message")],
        )
    acts._only(a, ("group", "host", "text", "to"))
    host, group = a.get("host"), a.get("group")
    if not (isinstance(host, str) and PEER.fullmatch(host)):
        raise _bad("Choose the group's host.")
    if not (isinstance(group, str) and GROUP_ID.fullmatch(group)):
        raise _bad("Choose a group.")
    return (
        ["relay", "group", "reply", host, group],
        ["--dashboard", *_group_to(a)],
        [acts._text(a.get("text"), "message")],
    )


# one file name of the ticket's artifacts: any letters, spaces and umlauts (R1.6, ORCH-3709), never a folder, a drive,
# a control character, or a name an option or Windows would read otherwise
ARTIFACT_NAME = re.compile(r"[^\x00-\x1f\x7f/\\:\-. ][^\x00-\x1f\x7f/\\:]{0,199}")


def _artifact_name_ok(name) -> bool:
    return isinstance(name, str) and bool(ARTIFACT_NAME.fullmatch(name)) and not name.endswith((" ", "."))


def _group_share(a):
    """Share one of the ticket's artifacts with its group, a person's click: `orch relay group share <ticket>
    .orch/tickets/<ticket>/artifacts/<file> --click`. A file orch could not check for passwords is refused with a
    plain line; the page asks the person and repeats with `confirm: true` (`--unchecked-ok`), which the CLI honours
    only for a person, never for an agent session."""
    acts = _actions()
    acts._only(a, ("ticket", "file", "confirm"))
    tid, name = _group_ticket(a), a.get("file")
    if not _artifact_name_ok(name):
        raise _bad("Choose a file of this ticket.")
    flags = ["--click"] + (["--unchecked-ok"] if acts._flag(a.get("confirm")) else [])
    return ["relay", "group", "share", tid, f".orch/tickets/{tid}/artifacts/{name}"], flags, []


def _group_member(verb):
    def op(a):
        acts = _actions()
        acts._only(a, ("ticket", "workspace"))
        peer = a.get("workspace")
        if not (isinstance(peer, str) and PEER.fullmatch(peer)):
            raise _bad("Choose a workspace.")
        return ["relay", "group", verb, _group_ticket(a), peer], [], []

    op.__doc__ = (
        f"{verb.title()} a workspace in a ticket's group: `orch relay group {verb} <ticket> <workspace>`."
    )
    return op


CONTACT_PEER = re.compile(r"(ws|ph)_[a-z0-9]{10}")
FINGERPRINT = re.compile(r"[0-9A-Z]{4}( [0-9A-Z]{4}){7}")


def _contact_peer(v) -> str:
    if not (isinstance(v, str) and CONTACT_PEER.fullmatch(v)):
        raise _bad("That is not a workspace or phone.")
    return v


def _contact_accept(a):
    """Contacts (ORCH-1203): accept a workspace or phone by the fingerprint the person was shown, with their own
    name for it (empty keeps the relay's name). A signed-in person's click only (PERSON_GRANT_OPS)."""
    _actions()._only(a, ("peer", "fingerprint", "name"))
    fp = a.get("fingerprint")
    if not (isinstance(fp, str) and FINGERPRINT.fullmatch(fp)):
        raise _bad("Open the page again: the fingerprint is missing.")
    name = a.get("name", "")
    if not isinstance(name, str) or len(name) > 60 or _actions().HIDDEN_CHARS.search(name):
        raise _bad("A name is one line of at most 60 characters.")
    flags = [f"--fingerprint={fp}", f"--name={name.strip()}"]
    return ["relay", "contacts", "accept"], flags, [_contact_peer(a.get("peer"))]


GRANT_ID = re.compile(r"g_[a-z0-9]{16}")


def _contact_take_back(a):
    """Chat info, who may do what here (ORCH-2538): Take back one Always of the Always list
    (`orch relay always take-back <grant id>`, ORCH-2536). A signed-in person's click only (PERSON_GRANT_OPS)."""
    _actions()._only(a, ("grant",))
    gid = a.get("grant")
    if not (isinstance(gid, str) and GRANT_ID.fullmatch(gid)):
        raise _bad("Choose what to take back.")
    return ["relay", "always", "take-back"], [], [gid]


def _request_reason(a):
    """ORCH-6261: "Add a reason" under a request declined here: `orch relay reason <ticket> "<line>"` (the owner)."""
    acts = _actions()
    acts._only(a, ("ticket", "text"))
    text = acts._text(a.get("text"), "reason")
    if len(text) > 200:
        raise _bad("A reason is one line of up to 200 characters.")
    return ["relay", "reason", acts._tid(a.get("ticket"))], [], [text]


# the two rights of a workspace card on the Relay page, as actions of the Always list
ALWAYS_ACTIONS = ("make_ticket", "start_ticket")


def _contact_give_always(a):
    """Relay page, what a workspace may do here (ORCH-4462): `orch relay always add <ws> <action>` for one
    workspace and one of the card's two rights. A signed-in person's click only (PERSON_GRANT_OPS)."""
    _actions()._only(a, ("peer", "action"))
    action = a.get("action")
    if not (isinstance(action, str) and action in ALWAYS_ACTIONS):
        raise _bad("Choose what to allow.")
    return ["relay", "always", "add"], [], [_contact_peer(a.get("peer")), action]


def _contact_withdraw(a):
    """Contacts (ORCH-1203): Stop trusting a contact at once; its messages wait again."""
    _actions()._only(a, ("peer",))
    return ["relay", "contacts", "withdraw"], [], [_contact_peer(a.get("peer"))]


# Settings > Relay paste box (ORCH-1693): the admin's whole text goes on stdin to `orch relay connect --paste`,
# the same path as the terminal (ORCH-2748: the token is never in an argv, so never in the process list).
def _relay_connect(root, orch_bin, args, session):
    return _actions().paste_connect(root, orch_bin, args, session, "relay", "line")


def workspace_name(root: Path, ws_id: str) -> str:
    """The name of a connected workspace from the saved list (no network), "" when it is not known (ORCH-5470).
    A name from the relay is data: one cleaned line."""
    try:
        from orch import relay
        from orch.text import clean_untrusted

        name = " ".join(clean_untrusted(relay.name_of(root, ws_id), 60).split())
    except Exception:  # noqa: BLE001 - an older orch core or an unreadable list: no name
        return ""
    return "" if name == ws_id else name


def relay_refused(root: Path, name: str) -> str:
    """Settings > Relay (ORCH-5547): why the relay does not accept this workspace here any more (it moved to another
    computer, or was unlinked), as the last call heard it (no network). "" while it is accepted."""
    if name != "relay":
        return ""
    try:
        from orch import relay

        return (relay.key_refused(root) or "")[:300]
    except Exception:  # noqa: BLE001 - an older orch core: it cannot say
        return ""


def start_rule(root: Path, name: str, w: dict) -> dict:
    """Settings > Relay, one workspace's row (ORCH-6262): its id, whether it may ask this workspace at all, whether
    its requests start by themselves, and the ids Take back ends. {} when that cannot be read: a row with no choice."""
    ws = w.get("id")
    if name != "relay" or not (isinstance(ws, str) and PEER.fullmatch(ws)):
        return {}
    try:
        from orch import grants

        rule = grants.start_rule(root, ws)
    except Exception:  # noqa: BLE001 - an older orch core or an unreadable list
        return {}
    may = w.get("accepts_from") if isinstance(w.get("accepts_from"), dict) else {}
    return {
        "id": ws,
        "may_ask": any(may.get(k) for k in ("text", "files", "delegate")),
        "starts": rule["starts"] is True,
        "grants": [g for g in rule["grants"] if GRANT_ID.fullmatch(g)],
    }


def peer_file(root: Path, mid: str) -> tuple[str, bytes] | None:
    """ORCH-5126: the file another workspace sent with message `mid`: (the name to save it under, its bytes),
    or None when it cannot be had (not a file, gone from the relay, not what the message says). Core's one
    fetch, the one behind `orch relay download`; nothing is written into the workspace for a click."""
    try:
        from orch import relay
        from orch.errors import Refused
    except ImportError:
        return None
    try:
        return relay.received_file(root, mid)
    except (Refused, OSError, ValueError, KeyError):
        return None


def web_app_detail(root: Path, name: str) -> dict | None:
    """Settings > Relay, the Web app row (ORCH-4190): what the relay last said, read from the saved answer (no
    network). None until the relay says the Web app is on here or this workspace turned it off: invisible otherwise."""
    if name != "relay":
        return None
    try:
        from orch import relay

        state = relay.web_app_state(root)
    except Exception:  # noqa: BLE001 - an older orch core: no row
        return None
    if not state or not (state["on"] or state["off_here"]):
        return None
    url = state.get("url") if isinstance(state.get("url"), str) else ""
    return {
        "on": state["on"],
        "off_here": state["off_here"],
        "at": (state.get("at") or "")[:10],
        "address": re.sub(r"^https?://", "", url)[:200],
    }


def _web_app(root, orch_bin, args, session):
    """One click on the Web app row: turn it off for this workspace alone, or on again (`off`: true or false).
    The relay answers; the answer is kept for the row. Only a click with a page session counts."""
    acts = _actions()
    if not isinstance(args, dict):
        raise _bad("The arguments must be an object.")
    acts._only(args, ("off",))
    if not session:
        raise acts.NeedsPerson(acts.SIGNIN)
    if not isinstance(args.get("off"), bool):
        raise _bad("Choose to turn the Web app off or on again.")
    try:
        from orch import relay
        from orch.errors import Refused

        try:
            relay.web_app_off(root, args["off"])
        except Refused as e:
            return 422, str(e)[:500], None
        except OSError:
            return 422, "The relay can’t be reached. Try again in a moment.", None
    except ImportError:
        raise acts.Unavailable("The orch command is not available here.") from None
    acts._audit(root, "relay.web_app", {"on": not args["off"]})  # who turned it off or on, in the actions log
    acts.forget_static()  # the settings read the saved answer again
    return 200, "", web_app_detail(root, "relay") or {"on": False, "off_here": False, "at": "", "address": ""}


# The Web app switch of this workspace (ORCH-4190): who can reach it in a browser from outside, so the owner's alone,
# from the sign-in link's session (security review of ORCH-4190). actions.run_op and the server refuse it otherwise.
OWNER_ONLY_OPS = frozenset({"relay.web_app"})
WEB_APP_OWNER_ONLY = (
    "Only the owner can turn the Web app off or on for this workspace. Ask the owner to do it in Settings."
)


# ORCH-4577: the Webhooks page. The list is `orch relay webhook view --json` (the core joins the relay's lists with the
# local records); the relay is asked at most once a minute, a write skips the kept answer. Turn off deletes the address.
WEBHOOKS_TTL = 60.0
_WEBHOOKS: dict = {}
WEBHOOK_ID = re.compile(r"wh_[a-z0-9]{10}")


def _webhooks_made(root: Path) -> int:
    """When this workspace last made a webhook (orch relay webhook new): the kept lists then lack it."""
    from orch import webhooklog

    return webhooklog.made_at(root)


def load_webhooks(root: Path, orch_bin: str | None, fresh: bool = False) -> dict | None:
    from .data import run_orch  # late: data imports this file

    key = (orch_bin, str(root))
    hit = _WEBHOOKS.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < WEBHOOKS_TTL and hit[2] == _webhooks_made(root):
        return hit[1]
    made = _webhooks_made(root)  # before the read: one made during it is asked for again
    d = run_orch(orch_bin, ["relay", "webhook", "view", "--json"], root, timeout=20.0)
    if not isinstance(d, dict):
        return (
            hit[1] if hit else None
        )  # the relay took too long: the last answer, if any, rather than nothing
    _WEBHOOKS[key] = (time.monotonic(), d, made)
    return d


def forget_webhooks() -> None:
    """After a write (Turn off): every page's next read asks again, not only the page that clicked (it sends
    `fresh`); another open page was given the kept list with the deleted webhook for up to a minute."""
    _WEBHOOKS.clear()


def _webhook_off(a):
    """Turn off on the Webhooks page: `orch relay webhook delete <id>` (the address is deleted at once)."""
    _actions()._only(a, ("id",))
    wid = a.get("id")
    if not (isinstance(wid, str) and WEBHOOK_ID.fullmatch(wid)):
        raise _bad("That is not a webhook.")
    return ["relay", "webhook", "delete"], [], [wid]


MOBILE_STDIN_OPS = {
    "relay.connect": _relay_connect,
    "relay.web_app": _web_app,
}


# ORCH-4980: talking to phones and connected workspaces is work on tickets; the connection itself, who is trusted and
# the webhooks are the owner's (actions.EVERYONE_OPS).
EVERYONE_MOBILE_OPS = frozenset(
    {
        *("message.send", "relay.reply", "relay.topic"),
        *("group.say", "group.share", "group.add", "group.remove"),
    }
)


MOBILE_REPLY_OPS = ("relay.reply",)  # an answer to one of their messages, written by the person
MOBILE_OPS = {
    "group.say": _group_say,
    "group.share": _group_share,
    "group.add": _group_member("add"),
    "group.remove": _group_member("remove"),
    "relay.reply": _relay_reply,
    "relay.topic": _relay_topic,
    "webhook.off": _webhook_off,
    "message.send": _relay_send,
    "contact.accept": _contact_accept,  # the Contacts block (ORCH-1203)
    "contact.withdraw": _contact_withdraw,
    "request.reason": _request_reason,
    "contact.take_back": _contact_take_back,  # chat info: Take back an Always (ORCH-2538)
    "contact.give_always": _contact_give_always,  # the Relay page's Always allow (ORCH-4462)
}


def _short(v, n=200):
    return v[:n] if isinstance(v, str) else None


_WORD = re.compile(r"[a-z0-9-]{1,24}")


def _look(v):
    """Icon and colour ids only (a host-controlled look must never carry style or markup)."""
    if (
        isinstance(v, dict)
        and isinstance(v.get("icon"), str)
        and isinstance(v.get("color"), str)
        and _WORD.fullmatch(v["icon"])
        and _WORD.fullmatch(v["color"])
    ):
        return {"icon": v["icon"], "color": v["color"]}
    return None


def _num(v, hi=2**31 - 1):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= hi else None


def _strs(d, keys, n=200):
    return (
        {k: _short(d.get(k), n) for k in keys if isinstance(d.get(k), str)} if isinstance(d, dict) else None
    )


def _card(c):
    """The host's ticket card, field by field: short strings, small numbers, a short checklist."""
    if not isinstance(c, dict):
        return None
    q = c.get("question") if isinstance(c.get("question"), dict) else None
    return {
        **_strs(c, ("ticket", "key", "status"), 40),
        "title": _short(c.get("title"), 120),
        "summary": _short(c.get("summary"), 280),
        "question": _strs(q, ("question_id", "text"), 500) if q else None,
        "checklist": [
            {"text": _short(i.get("text"), 200), "done": bool(i.get("done"))}
            for i in (c.get("checklist") or [])[:20]
            if isinstance(i, dict)
        ],
        "done": _num(c.get("done"), 9999),
        "total": _num(c.get("total"), 9999),
        "rev": _num(c.get("rev")) or 0,
    }


def load_groups(root: Path, orch_bin: str | None) -> dict | None:
    """Group chats across workspaces from `orch relay group list --json`: the groups this workspace hosts (members,
    seen, task cards) and those it was invited to (members as the host listed them, the ticket card, the last
    messages). Read only; None when the add-on is not on here or there is no group."""
    from .data import run_orch  # late: data imports this file

    d = run_orch(orch_bin, ["relay", "group", "list", "--json"], root)
    if not isinstance(d, dict) or not (d.get("hosted") or d.get("joined")):
        return None

    def members(rows):
        return [
            {
                "ws": _short(x.get("ws"), 20),
                "name": _short(x.get("name"), 60),
                "look": _look(x.get("look")),
                "host": bool(x.get("host")),
                "joined_at": _short(x.get("joined_at"), 30),
                "left_at": _short(x.get("left_at"), 30),
                "reason": _short(x.get("reason"), 12),
                "added_by": _short(x.get("added_by"), 20),
                "removed_by": _short(x.get("removed_by"), 20),
                "orch_version": _short(x.get("orch_version"), 40),
                "chat_groups": x.get("chat_groups") if type(x.get("chat_groups")) is int else None,
                "seen": x.get("seen") if isinstance(x.get("seen"), int) else None,
            }
            for x in rows
            if isinstance(x, dict)
        ]

    hosted = [
        {
            "id": _short(g.get("id"), 30),
            "ticket": _short(g.get("ticket"), 20),
            "title": _short(g.get("title"), 120),
            "closed": bool(g.get("closed")),
            "seq": g.get("seq") if isinstance(g.get("seq"), int) else 0,
            "members": members(g.get("members") or []),
            "connectable": [
                {"ws": _short(c.get("ws"), 20), "name": _short(c.get("name"), 60)}
                for c in g.get("connectable") or []
                if isinstance(c, dict)
            ],
            "tasks": [
                {
                    k: _short(v, 120)
                    for k, v in t.items()
                    if k in ("delegate", "ws", "ticket", "key", "title", "status")
                }
                for t in g.get("tasks") or []
                if isinstance(t, dict)
            ],
        }
        for g in d.get("hosted") or []
        if isinstance(g, dict)
    ]
    joined = [
        {
            "host": _short(g.get("host"), 20),
            "id": _short(g.get("id"), 30),
            "title": _short(g.get("title"), 120),
            "closed": bool(g.get("closed")),
            "left": bool(g.get("left")),
            "seq_max": g.get("seq_max") if isinstance(g.get("seq_max"), int) else 0,
            "members": members(g.get("members") or []),
            "card": _card(g.get("card")),
            # ORCH-6913: the question that waits for this workspace's person, with what its answer needs
            "asks": _strs(g.get("asks"), ("ticket", "question", "digest", "text", "note"), 2000),
            "log": [
                {
                    "id": _short(x.get("id"), 20),
                    "seq": _num(x.get("seq")),
                    "type": _short(x.get("type"), 12),
                    "at": _short(x.get("at"), 32),
                    "shown": _short(x.get("shown"), 80),
                    "text": _short(x.get("text"), 600),
                    "authority": False,
                    "you": x.get("you") is True,  # our own line, from our own kept copy (ORCH-6634)
                    "late": bool(x.get("late")),
                    "task": _strs(x.get("task"), ("delegate", "ws", "ticket", "key", "title", "status"), 120),
                    "event": _strs(x.get("event"), ("kind", "ws", "name", "reason", "mode"), 60),
                    "file": _strs(x.get("file"), ("blob_id", "name", "sha256", "title"), 200),
                }
                for x in (g.get("log") or [])[-50:]
                if isinstance(x, dict)
            ],
        }
        for g in d.get("joined") or []
        if isinstance(g, dict)
    ]
    return {"hosted": hosted, "joined": joined}


CHAT_FLAG_SINCE = "2026-11-08T14:15:00+00:00"  # when the core began writing chat_message on every line


def is_chat_entry(e: dict) -> bool:
    """A history line that is a real Chat message: the core's `chat_message: true` flag. Lines written before the
    flag existed (no key at all) count only when they came from a person on the dashboard (human:) or from the
    relay for a phone text ("agent:relay from ph_..."); `via` alone is env-controlled and never enough."""
    if not isinstance(e, dict):
        return False
    if str(e.get("text", "")).startswith(
        "A phone text in the General conversation is waiting for you. Answer it: orch relay send "
    ) and str(e.get("by", "")).startswith("agent:"):
        return False
    if "chat_message" in e:
        return e["chat_message"] is True
    try:
        at = datetime.fromisoformat(str(e.get("at", "")))
    except ValueError:
        return False
    if at.tzinfo is None or at >= datetime.fromisoformat(CHAT_FLAG_SINCE):
        return False  # new lines always carry the flag: a missing one is never a message
    by, via = str(e.get("by", "")), e.get("via")
    return (via == "dashboard" and _person(by)) or (via == "phone" and by.startswith("agent:relay from ph_"))


# agent: labels the relay add-on gives to others (a phone, a peer): never a plain agent's (orch.history
# is_agent_history_author has the same list; data._demote_all uses it without the core)
NOT_PLAIN_AGENTS = ("relay", "phone", "ph_")


def _person(by: str) -> bool:
    """`by` of a SHOWN line (data.shown) is the person: orch.history.is_person_line. Without the core: no."""
    try:
        from orch.history import is_person_line
    except ImportError:
        return False
    return is_person_line(by)


def mark_chat_history(t: dict) -> None:
    """`in_chat: true` on the history entries that are real Chat/group messages, so the Chat page shows messages
    only: never run, task, status or instruction rows."""
    for e in t["history"]:
        if is_chat_entry(e):
            e["in_chat"] = True


def settled_labels(root: Path | None, tid: str) -> dict[str, str]:
    """{question id: label} for a ticket's questions a device answered and the relay settled, before this
    workspace checked the answer itself (message-standard.md §12.4: "Answered on the phone · sent").
    Empty with an older core or no relay add-on."""
    if root is None:
        return {}
    try:
        from orch import onesend
    except ImportError:
        return {}
    try:
        return {qid: text for (t, qid), text in onesend.question_labels(root).items() if t == tid}
    except Exception:  # noqa: BLE001 - a label is extra: never fails the page
        return {}

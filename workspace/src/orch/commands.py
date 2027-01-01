"""Commands in the new message format (message-standard.md §5, §6.4, §6.5, ORCH-2622).

A `command` (make a ticket, start a ticket) from another workspace or from one of this workspace's phones
arrives as `orch.msg/2`. This module is the thin part that is new; everything else is today's path:

- in: `receive` checks the command (target, hash, sender, expiry), writes its execution record (one per
  sender and command id, before anything is done) and saves it in the inbox in the form the allow path reads
  (`delegate` / `start`, the envelope kept under `v2`). From there relay.py asks the person or runs it, as for
  every hand-over: one implementation (R4.3).
- allow: `allowed` says whether it may run (the person's Allow for this message, or a live Always whose scope
  covers it); `give` records the person's Allow, and for Always the scoped grant.
- a phone's decision (`decide`) answers the same allow question a dashboard click answers.
- out: `sync` tells the phones the state of each command (waiting, allowed, started, finished, failed, not
  allowed, no longer needed) and every Always given or taken back, as `state` messages.
- Stop from a phone (`stop_run`, ORCH-5928): the run the phone names ends at once, without a card, for a
  person who may start work here.
- Take back from a phone (`phone_ends_always`): a paired phone whose person may decide here asks; this
  workspace keeps the grant and takes it back itself (grants.end_as).

One lock (`commands.lock`) covers decide, take back and start (§5.5): a command let through by an Always that
is taken back before it started becomes "No longer needed" and never starts.

Inbound content is data (R3.2): a command never runs by itself, only with the person's Allow or their Always.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from pathlib import Path

from orch import net, tickets
from orch.errors import LockBusy, Refused

SCHEMA_V2 = "orch.msg/2"
TAKES = (
    "open_chat",
    "make_ticket",
    "start_ticket",
)  # what this workspace tells the relay it takes as v2 (chatstate.READS)
# open_chat (ORCH-2678) goes the make-a-ticket way: its card, its Allow, one ticket (the new chat, or the
# ticket whose chat it names); orch itself then adds the members, no helper is needed for that
V1_TYPE = {"open_chat": "delegate", "make_ticket": "delegate", "start_ticket": "start"}
MAX_MEMBERS = 8  # a chat has at most 8 members (chat_groups.MAX_MEMBERS)
OPEN = ("received", "waiting")
NEXT = {
    "received": ("waiting", "allowed", "refused", "expired"),
    "waiting": ("allowed", "refused", "expired"),
    "allowed": ("started", "expired"),
    "started": ("finished", "failed"),
}
VALUE = {"waiting": "open", "refused": "refused"}  # the wire word of a state where it differs (§6.2)
WORDS = {
    "received": "it just came",
    "waiting": "it waits for your answer",
    "allowed": "allowed",
    "started": "started",
    "finished": "finished",
    "failed": "failed",
    "refused": "not allowed",
    "expired": "no longer needed",
}
KEEP = 500  # execution records kept; the oldest settled ones go first
SEND_MAX = 20  # state messages per pull
BACK_OFF = 3600  # seconds without a send after the relay said the phones do not read v2 yet
BEHIND_MAX = 3  # passes a command state may meet a newer one on the relay (409) before the relay's stands
TAKEN_BACK = "Always was taken back"
PUT_ASIDE = "Put aside in the workspace"
NO_TICKET = "Its ticket was closed before it could start"
STOP = "stop_ticket"
NOT_RUNNING = "The helper had already finished"
NOT_ITS_CHAT = "That chat is not the chat of this ticket: send it from the ticket's own chat"
_SENDER = re.compile(r"(ws_[a-z0-9]{10}|ph_[a-z0-9]{10})")


def _path(root: Path) -> Path:
    return root / ".orch" / "run" / "relay" / "commands.json"


def _load(root: Path) -> dict:
    d = net.read_json(_path(root), {})
    d = d if isinstance(d, dict) else {}
    if not isinstance(d.get("runs"), dict):
        d["runs"] = {}
    if not isinstance(d.get("grants_told"), dict):
        d["grants_told"] = {}
    return d


def _linked(root: Path) -> bool:
    """Never write through a link (the run folder or the file put somewhere else)."""
    p = _path(root)
    return any(x.is_symlink() for x in (root / ".orch", p.parent.parent, p.parent, p))


def _save(root: Path, d: dict) -> None:
    if _linked(root):
        return
    runs = d["runs"]
    if len(runs) > KEEP:
        settled = [
            k for k, r in runs.items() if r.get("state") in ("finished", "failed", "refused", "expired")
        ]
        for k in settled[: len(runs) - KEEP]:
            runs.pop(k)
    net.write_json(_path(root), d)


def lock(root: Path):
    """The one lock for decide, take back and start (§5.5). Never taken twice by the same caller."""
    from orch import relay

    return relay.locked(root, name="commands.lock")


def params_sha(m: dict) -> str:
    """SHA-256 of the canonical JSON of what an Allow is bound to (§5.3, validate.py ms_params_sha)."""
    c = m["command"]
    p = {"subtype": m["subtype"], "target": c["target"], "chat": m["chat"]}
    for k in ("title", "task", "ticket", "members", "limits", "run"):
        if k in c:
            p[k] = c[k]
    raw = json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def is_command(m: dict) -> bool:
    return m.get("schema") == SCHEMA_V2 and m.get("kind") == "command"


def _own(root: Path) -> str | None:
    from orch import chatstate

    return chatstate._own(root)


def _key(msg: dict) -> str:
    return f"{msg.get('from')}/{msg.get('id')}"


def _late(rec: dict, now: str | None = None) -> bool:
    return bool(rec.get("expires_at")) and str(rec["expires_at"]) <= (now or tickets.now())


def _move(rec: dict, state: str, **more) -> bool:
    """Move a record forward (never back, never sideways). Each change gets the next `rev` (§6.2)."""
    if state not in NEXT.get(rec.get("state"), ()):
        return False
    rec["state"], rec["rev"], rec["at"] = state, int(rec.get("rev") or 0) + 1, tickets.now()
    for k, v in more.items():
        if v is not None:
            rec[k] = v
    return True


def _known_sender(root: Path, frm: str) -> bool:
    from orch import relay

    if not _SENDER.fullmatch(frm):
        return False
    if frm.startswith("ph_"):
        return relay._paired_phone(root, frm) is not None
    return any(isinstance(w, dict) and w.get("id") == frm for w in relay._directory(root))


def _own_open_ticket(root: Path, own: str, ref) -> str | None:
    """The id of the open ticket here a `start_ticket` names (`command.ticket`, owner = this workspace)."""
    if not isinstance(ref, dict) or ref.get("owner") != own:
        return None
    tid = ref.get("id")
    if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid):
        return None
    try:
        t = tickets.load(root, tid) if tickets.ticket_path(root, tid).exists() else None
    except (Refused, OSError, ValueError, KeyError):
        return None
    if t is None or tickets.is_hidden(t) or t.get("status") in tickets.CLOSED:
        return None
    return tid


def _chat_fits(root: Path, rec: dict) -> bool:
    """A command on a ticket here must name that ticket's own chat (chatstate.chat_id, message-standard.md
    §6.3): a chat it names never gives it rights over another ticket (ORCH-2843). A grant for chat A then only
    covers ticket A's chat. A command without a ticket (New chat, make a ticket) fits: it makes a new one."""
    from orch import chatstate

    tid = rec.get("ticket")
    if not tid:
        return True
    own = _own(root)
    return own is not None and rec.get("chat") == chatstate.chat_id(own, str(tid))


def _v1(m: dict, own: str) -> dict:
    """The command in the form the allow path reads (§7.3 ms_down), the envelope kept under `v2`."""
    from orch import relay

    c, mid = m["command"], m["id"]
    title = " ".join(relay.clean_untrusted(str(c.get("title") or ""), 120).split()) or "a task"
    body = {"title": title, "text": str(c.get("task") or "")[:8000] or title}
    if m["subtype"] == "start_ticket":
        body["key"] = "ms-" + mid[2:]  # one per command: no older standing allow ever matches it
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": m["from"],
        "to": own,
        "type": V1_TYPE[m["subtype"]],
        "created_at": m.get("created_at"),
        "body": body,
        "v2": m,
    }


def receive(root: Path, m: dict) -> tuple[dict | None, str]:
    """One arriving v2 command. Returns (the message in the allow path's form, "") when it goes on, else
    (None, a plain note). The execution record is written first (§6.4); the same sender and id again returns
    the record that is there, and the same id with other content is never used."""
    from orch import relay

    own = _own(root)
    cmd = m.get("command") if isinstance(m.get("command"), dict) else {}
    frm, sub, mid = str(m.get("from", "")), m.get("subtype"), str(m.get("id", ""))
    if own is None or m.get("to") != own or cmd.get("target") != own:
        return None, "a command for another workspace: not used"
    if sub not in TAKES:
        return None, "a kind of command this workspace does not take yet"
    if not _known_sender(root, frm):
        return None, "a command from someone this workspace does not know: not used"
    try:
        sha = params_sha(m)
    except (KeyError, TypeError, ValueError):
        return None, "a command this workspace could not read"
    if cmd.get("params_sha256") != sha or not isinstance(cmd.get("title"), str):
        return None, "a command whose content does not fit its check: not used"
    on = cmd.get("ticket")
    tid = _own_open_ticket(root, own, on) if on is not None else None
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(m))
        if rec is not None and rec.get("sha") != sha:
            return None, "the same command came again with other content: not used"
        if rec is None:
            rec = {
                "id": mid,
                "sender": frm,
                "action": sub,
                "sha": sha,
                "chat": m.get("chat"),
                "ticket": tid,
                "title": " ".join(relay.clean_untrusted(cmd["title"], 120).split()),
                "state": "received",
                "rev": 0,
                "told": 0,
                "at": tickets.now(),
            }
            if cmd.get("expires_at"):
                rec["expires_at"] = str(cmd["expires_at"])
            if sub == "open_chat":
                rec["members"] = _members(cmd.get("members"), own)
            if _late(rec):
                _move(rec, "expired", by="orch", where="orch", reason="It came too late")
            elif on is not None and (tid is None or sub not in ("start_ticket", "open_chat")):
                _move(rec, "expired", by="orch", where="orch", reason="That ticket is not open here")
            elif not _chat_fits(root, rec):  # chat A naming ticket B: never recorded as allowable (ORCH-2843)
                _move(rec, "expired", by="orch", where="orch", reason=NOT_ITS_CHAT)
            d["runs"][_key(m)] = rec
            _save(root, d)
    if rec["state"] in ("expired", "refused"):
        return None, f"a command that is {WORDS[rec['state']]}: {rec.get('reason') or 'not used'}"
    v1 = _v1(m, own)
    net.write_json(root / ".orch" / "inbox" / f"{mid}.json", v1)  # the allow path reads it from here
    return v1, ""


def is_stop(m: dict) -> bool:
    return is_command(m) and m.get("subtype") == STOP


def stop_run(root: Path, m: dict) -> str:
    """A phone's Stop (message-standard.md §5.7): ends exactly the run it names, when the phone's person may
    start work here. Never a question, never an Always. The record says how it went and `sync` tells the
    phones. Called outside relay.lock (ending a helper takes seconds). The same Stop again changes nothing:
    its run is gone. Returns a plain note; bad input never raises."""
    from orch import relay, runs, runs_live, startnote

    own = _own(root)
    cmd = m.get("command") if isinstance(m.get("command"), dict) else {}
    frm, run = str(m.get("from", "")), str(cmd.get("run") or "")
    if own is None or m.get("to") != own or cmd.get("target") != own:
        return "a command for another workspace: not used"
    if not relay.from_device(root, m):
        return "a Stop that is not from a phone of this workspace: not used"
    try:
        sha = params_sha(m)
    except (KeyError, TypeError, ValueError):
        return "a command this workspace could not read"
    if cmd.get("params_sha256") != sha or not run:
        return "a command whose content does not fit its check: not used"
    by, no = "orch", None
    try:
        by, _ = _phone(root, m, "start")
    except Refused as e:
        no = str(e)
    tid = _own_open_ticket(root, own, cmd.get("ticket"))
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(m))
        if rec is not None and rec.get("sha") != sha:
            return "the same command came again with other content: not used"
        if rec is None:
            rec = d["runs"][_key(m)] = {
                "id": str(m["id"]),
                "sender": frm,
                "action": STOP,
                "sha": sha,
                "chat": m.get("chat"),
                "ticket": tid,
                "title": "Stop the helper",
                "state": "received",
                "rev": 0,
                "told": 0,
                "at": tickets.now(),
            }
        if rec["state"] == "received":
            now = runs.read(root, tid) if tid else None
            if no:
                _move(rec, "refused", by="orch", where="orch", reason=no)
            elif tid is None:
                _move(rec, "expired", by="orch", where="orch", reason="That ticket is not open here")
            elif not _chat_fits(root, rec):
                _move(rec, "expired", by="orch", where="orch", reason=NOT_ITS_CHAT)
            elif not now or now.get("run") != run:
                startnote.ended(root, tid, run)  # a Stop holds whatever the record says (ORCH-6868)
                _move(rec, "expired", by="orch", where="orch", reason=NOT_RUNNING)
            else:
                _move(rec, "allowed", by=by, where="phone")
                _move(rec, "started")
        go = rec["state"] == "started"
        _save(root, d)
    if not go:
        return f"a Stop that is {WORDS[rec['state']]}"
    # the helper first: a slow relay never holds the Stop back (the caller tells the phones after it)
    try:
        ended = runs_live.stop(root, tid, hold=True, run=run)
    except Exception as e:  # noqa: BLE001 - the phone always hears how it ended
        why = str(e)[:200] or "The helper could not be stopped"
        note(root, m, "failed", by="orch", where="orch", reason=why)
        return "the helper could not be stopped"
    # not ended: it finished by itself between the two looks, so the phone's Stop came true all the same.
    # A second reader of the same message finds the record moved: one line in the history.
    if note(root, m, "finished", by=by, where="phone") and ended:
        with contextlib.suppress(Refused, OSError, ValueError):
            tickets.log(root, tid, "Stopped the helper from the phone", by)
    return f"stopped the helper on {tid}"


def _members(v, own: str) -> list[str]:
    """The workspaces an open_chat asks to have in the chat: shape-checked ids, this workspace left out,
    each once, at most MAX_MEMBERS - 1 (this workspace hosts the chat)."""
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, str) and re.fullmatch(r"ws_[a-z0-9]{10}", x) and x != own and x not in out:
            out.append(x)
    return out[: MAX_MEMBERS - 1]


def record(root: Path, msg: dict) -> dict | None:
    rec = _load(root)["runs"].get(_key(msg))
    return dict(rec) if isinstance(rec, dict) else None


def note(root: Path, msg: dict, state: str, **more) -> bool:
    """Move the record of `msg` to `state` when that is a step forward. True when it moved."""
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(msg))
        if not isinstance(rec, dict) or not _move(rec, state, **more):
            return False
        _save(root, d)
        return True


def _allowed(root: Path, msg: dict, rec: dict | None) -> tuple[str | None, str | None]:
    """(once | permanent | None, the grant's id when an Always lets it through)."""
    from orch import grants, relay

    if rec is None or rec.get("state") in ("refused", "expired", "finished", "failed") or _late(rec):
        return None, None
    if not _chat_fits(root, rec):  # a record written before ORCH-2843: no Allow or Always lets it run
        return None, None
    for g in relay.live_given(root):
        if g.get("message_id") == msg["id"] and g.get("peer") == msg.get("from") and not g.get("used"):
            return "once", None
    g = grants.fits(root, str(msg.get("from")), rec["action"], rec.get("chat"), rec.get("ticket"))
    return ("permanent", str(g["id"])) if g is not None else (None, None)


def allowed(root: Path, msg: dict) -> str | None:
    """'once', 'permanent' or None for a v2 command: the person's Allow for exactly this message, or a live
    Always for this sender and action whose scope covers the command's chat or ticket (§5.5). Without its
    execution record, after its end or after a refusal: never."""
    return _allowed(root, msg, record(root, msg))[0]


def arrived(root: Path, msg: dict) -> None:
    """Right after `receive`: a command a live Always covers is allowed by that grant (no question)."""
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(msg))
        if not isinstance(rec, dict) or rec.get("state") != "received":
            return
        mode, gid = _allowed(root, msg, rec)
        if mode == "permanent" and _move(rec, "allowed", by="orch", where="orch", grant=gid):
            _save(root, d)


def _person(by: str | None) -> str:
    who = str(by or "")
    if not who.startswith("human:") or len(who) <= 6:
        raise Refused("Only a person allows a command. Answer its question on the dashboard or the phone.")
    return who[:66]


def _scope(rec: dict, want=None) -> dict:
    """The scope of an Always for this command: the one the card showed (`want`, from a phone's decision) when
    it covers the command, else this chat (§5.5 default). A scope that does not cover it is refused."""
    chat = rec.get("chat")
    if want is None:
        return {"of": "chat", "chat": chat} if chat else {"of": "workspace"}
    of = want.get("of") if isinstance(want, dict) else None
    if of == "workspace":
        return {"of": "workspace"}
    if of == "chat" and chat and want.get("chat") == chat:
        return {"of": "chat", "chat": chat}
    if of == "ticket" and rec.get("ticket") and want.get("ticket") == rec["ticket"]:
        return {"of": "ticket", "ticket": rec["ticket"]}
    raise Refused("That Always does not cover this command.")


def give(root: Path, msg: dict, mode: str, by: str | None, via: str | None, proven: bool = False) -> dict:
    """The person's Allow for one waiting command (relay.give_allow for a v2 command): once for this message,
    or Always as a grant in the scope the card showed. `proven`: the answer was checked as a person's own
    (relay.apply_allow_answers); otherwise a CLI call counts only at a terminal outside a helper."""
    from orch import grants, msgtrust, relay

    who = _person(by)
    if not proven and via == "cli" and msgtrust.current_origin() != "person":
        raise Refused("Only a person allows a command. Answer its question on the dashboard or the phone.")
    where = "phone" if via == "phone" else "workspace"
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(msg))
        if not isinstance(rec, dict):
            raise Refused("This command has no record here, so it is not allowed. See: orch relay inbox")
        if rec.get("state") not in OPEN:
            raise Refused(f"This command was already decided: {WORDS.get(rec.get('state'), 'decided')}.")
        if _late(rec):
            _move(rec, "expired", by="orch", where="orch", reason="It was not answered in time")
            _save(root, d)
            raise Refused("This command is no longer needed: it was not answered in time.")
        gid = None
        if mode == "permanent":
            # the scope a phone's card showed counts only for that person's own Always from that phone;
            # every other Always is for this chat (the scope the question names)
            picked = rec.get("always") if isinstance(rec.get("always"), dict) else {}
            want = picked.get("scope") if via == "phone" and picked.get("by") == who else None
            gid = grants.record(root, rec["sender"], rec["action"], _scope(rec, want), who)["id"]
        entry = {
            "peer": msg["from"],
            "kind": msg["type"],
            "key": None,
            "mode": "once",  # the Always itself is the grant above; this entry lets exactly this message run
            "message_id": msg["id"],
            "used": False,
            "created_at": tickets.now(),
            "by": who,
            "via": via,
            "v2": True,
        }
        relay.edit_allows(root, lambda a: a["given"].append(entry))
        rec.pop("always", None)
        _move(rec, "allowed", by=who, where=where, grant=gid)
        _save(root, d)
    return {"id": msg["id"], "to": msg["from"], "body": {"mode": mode, "kind": msg["type"]}, "grant": gid}


def start(root: Path, msg: dict) -> bool:
    """Right before the command's ticket is made: the Allow is checked again under the lock (§5.5). False =
    it does not start (never allowed, or its Always was taken back meanwhile: then it is no longer needed)."""
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(msg))
        if not isinstance(rec, dict):
            return False
        if not _chat_fits(root, rec):  # chat A naming ticket B (a record from before ORCH-2843): never runs
            if _move(rec, "expired", by="orch", where="orch", reason=NOT_ITS_CHAT) or _move(
                rec, "failed", by="orch", where="orch", reason=NOT_ITS_CHAT
            ):
                _save(root, d)
            return False
        if rec.get("state") == "started":
            return True  # a second run after a crash finds the same ticket (relay._ticket_for)
        mode, gid = _allowed(root, msg, rec)
        if mode is None:
            if rec.get("state") == "allowed" and _move(
                rec, "expired", by="orch", where="orch", reason=TAKEN_BACK
            ):
                _save(root, d)
            return False
        if rec.get("state") in OPEN:  # an Always given after it came (orch relay always add)
            _move(rec, "allowed", by="orch", where="orch", grant=gid)
        ok = _move(rec, "started")
        _save(root, d)
        return ok


def started(root: Path, msg: dict, tid: str | None) -> None:
    """Remember the ticket the command became, so its end can be told (finished / failed). A start that
    made no ticket (the ticket was closed meanwhile) has failed: nothing would ever end it (ORCH-5611)."""
    if not tid:
        if not is_open_chat(root, msg):  # an open_chat tells its own reason (open_chat_done)
            note(root, msg, "failed", by="orch", where="orch", reason=NO_TICKET)
        return
    with lock(root):
        d = _load(root)
        rec = d["runs"].get(_key(msg))
        if isinstance(rec, dict) and rec.get("ticket_here") != tid:
            rec["ticket_here"] = tid
            _save(root, d)


def grant_taken_back(root: Path, d: dict, gid: str) -> None:
    """Called by grants under `lock`, with the loaded records: what the grant let through and has not started
    is no longer needed (§5.5). Work already running keeps running."""
    for rec in d["runs"].values():
        if rec.get("grant") == gid and rec.get("state") == "allowed":
            _move(rec, "expired", by="orch", where="orch", reason=TAKEN_BACK)


# ---- a phone's decision and Take back ----------------------------------------------------------------


def _phone(root: Path, m: dict, action: str = "allow"):
    """(the person as the history names them, the people-list entry or None) for a paired phone that may
    decide and start work here; raises Refused with a plain reason otherwise."""
    from orch import people, relay

    frm = str(m.get("from", ""))
    if not frm.startswith("ph_") or relay._paired_phone(root, frm) is None:
        raise Refused("it is not from a phone of this workspace")
    pseudo = {"from": frm, "body": {"answered_by": f"human:{frm}"}}
    try:
        who = relay._people_check(root, pseudo, action)
    except people.PhoneRefused as e:
        raise Refused(str(e)) from None
    with people.acting(who):
        by, _ = relay._answer_by(pseudo, None, root)
    return by, who


def decide(root: Path, m: dict) -> str:
    """A phone's v2 decision on a waiting command: it answers the command's allow question as that phone's
    person (the same question a dashboard click answers; relay.apply_allow_answers then applies it with its
    own checks). Returns a plain note; bad input never raises. Only a busy ticket raises (LockBusy): the
    caller leaves the message for its next pull."""
    from orch import onesend, people, relay

    dec = m.get("decision") if isinstance(m.get("decision"), dict) else {}
    try:
        by, who = _phone(root, m)
    except Refused as e:
        # Only a paired device with a valid envelope may close a command. Its person's refusal must
        # reach the devices too, not just the local people log (ORCH-3091).
        if relay._paired_phone(root, str(m.get("from", ""))) and onesend.checked_decision(root, m) is None:
            with lock(root):
                d = _load(root)
                recs = [r for r in d["runs"].values() if r.get("id") == m.get("reply_to")]
                if (
                    len(recs) == 1
                    and recs[0].get("state") in OPEN
                    and dec.get("params_sha256") == recs[0].get("sha")
                ):
                    _move(
                        recs[0],
                        "refused",
                        by="orch",
                        where="orch",
                        reason=onesend.not_accepted(f"refused: {e}", onesend._where_of(m)),
                    )
                    _save(root, d)
        return f"a decision that is not used: {e}"
    if (why := onesend.checked_decision(root, m)) is not None:
        # §12.3: an Allow runs nothing unless the device's key checks here. The command is refused here
        # too (one state everywhere); `sync` tells every device why, above the relay's rev
        with lock(root):
            d = _load(root)
            recs = [r for r in d["runs"].values() if r.get("id") == m.get("reply_to")]
            if len(recs) == 1 and recs[0].get("state") in OPEN:
                _move(recs[0], "refused", by="orch", where="orch", reason=onesend.CHECK_FAILED)
                _save(root, d)
        return why
    with lock(root):
        d = _load(root)
        recs = [r for r in d["runs"].values() if r.get("id") == m.get("reply_to")]
        if len(recs) != 1:
            return "a decision for a command that is not here"
        rec = recs[0]
        if dec.get("params_sha256") != rec.get("sha"):
            return "a decision for another version of the command: not used"
        if rec.get("state") not in OPEN:
            return f"a decision that came too late: the command is {WORDS.get(rec.get('state'), 'decided')}"
        choice = dec.get("choice")
        if choice not in ("allow_once", "always", "no"):
            return "a decision this workspace could not read"
        if choice == "always":
            try:
                want = dec.get("grant", {}).get("scope") if dec.get("grant") else None
                rec["always"] = {"scope": _scope(rec, want), "by": by}
            except (Refused, AttributeError):
                return "a decision whose Always does not cover the command: not used"
            _save(root, d)
    tid = relay._allow_ticket(root, rec["id"])
    try:
        t = tickets.load(root, tid) if tid else None
        q = next(x for x in t["questions"] if x.get("kind") == "relay:allow" and x.get("answer") is None)
    except (Refused, OSError, StopIteration, TypeError, KeyError):
        _forget_scope(root, rec)
        return "a decision for a command that does not wait for an answer here"
    label = q["options"][{"allow_once": 0, "always": 1, "no": 2}[choice]]
    if who is not None:
        people.remember_answer(root, t["id"], q["id"], who[1])
    try:
        with people.acting(who):
            tickets.answer(root, t["id"], q["id"], label, by, "phone")
    except LockBusy:
        raise  # the ticket is busy, not refused: the decision is not used up, the next pull applies it
    except Refused as e:
        _forget_scope(root, rec)  # the answer was not taken: its scope must not serve a later Always
        return f"a decision that could not be used: {relay.clean_untrusted(str(e), 200)}"
    return f"decided on the phone ({choice}): {rec.get('title') or rec['id']}"


def _forget_scope(root: Path, rec: dict) -> None:
    with lock(root):
        d = _load(root)
        cur = d["runs"].get(_key({"from": rec["sender"], "id": rec["id"]}))
        if isinstance(cur, dict) and cur.pop("always", None) is not None:
            _save(root, d)


def phone_ends_always(root: Path, m: dict) -> str:
    """Take back from a phone (ORCH-2622): a paired phone whose person may decide here asks to take back one
    Always of this workspace. This workspace keeps the grant: it is taken back here (kept for the history),
    what it let through and has not started is no longer needed, and the phones hear it with the next `sync`.
    A phone never gives an Always this way. Returns a plain note; bad input never raises."""
    from orch import grants

    st = m.get("state") if isinstance(m.get("state"), dict) else {}
    g = st.get("grant") if isinstance(st.get("grant"), dict) else {}
    if not g.get("taken_back_at"):
        return "an Always from a phone: not used (an Always is given on the command's card)"
    try:
        by, _ = _phone(root, m)
    except Refused as e:
        return f"a Take back that is not used: {e}"
    mine = next((x for x in grants.all_grants(root) if x.get("id") == g.get("id")), None)
    if mine is None or mine.get("sender") != g.get("sender") or g.get("receiver") != _own(root):
        return "a Take back for an Always that is not here"
    try:
        out = grants.end_as(root, str(mine["id"]), by)
    except Refused as e:
        return f"a Take back that could not be used: {e}"
    return f"taken back on the phone: {grants.line(root, out)}"


# ---- state to the phones -----------------------------------------------------------------------------


def _now_iso() -> str:
    return tickets.now()


def _item_msg(own: str, rec: dict) -> dict:
    st = {
        "of": rec["id"],
        "value": VALUE.get(rec["state"], rec["state"]),
        "rev": int(rec["rev"]),
        "at": str(rec.get("at") or _now_iso()),
    }
    if rec.get("where") and rec["state"] != "waiting":
        st["where"] = rec["where"]
    # who settled it, from this workspace's own record (written from a checked person, or "orch")
    actor = _actor(rec.get("by"))
    if rec["state"] != "waiting" and actor:
        st["by"] = actor
    if rec.get("reason") and rec["state"] in ("expired", "failed", "refused"):
        st["reason"] = str(rec["reason"])[:200]
    return _state_msg(own, rec.get("chat"), "item", st)


# the run states a device must have heard before this one: the relay folds an item's states forward one step
# at a time (§6.2, message-standard.md §12.4) and refuses a jump, e.g. open -> started
_BEFORE = {"started": ("allowed",), "finished": ("allowed", "started"), "failed": ("allowed", "started")}


def _item_chain(own: str, rec: dict, relay_has: str | None = None) -> list[dict]:
    """The state messages that tell `rec` from what the devices last heard: the states it passed between
    two passes first (an Always lets a command go received -> allowed -> started at once), then its own. A
    step the relay settled itself (a device decided, `relay_has`) is not told again. Each gets a rev above
    the last one told (onesend lifts it above every rev seen, the relay's too)."""
    heard = rec.get("told_value") or ("open" if not int(rec.get("told") or 0) else None)
    if heard is not None and RANK.get(str(relay_has), -1) > RANK.get(heard, 9):
        heard = str(relay_has)
    steps = [x for x in _BEFORE.get(rec["state"], ()) if heard is not None and RANK.get(heard, 9) < RANK[x]]
    told, rev = int(rec.get("told") or 0), int(rec["rev"])
    first = max(told + 1, rev - len(steps))
    out = [_item_msg(own, {**rec, "state": x, "rev": first + i}) for i, x in enumerate(steps)]
    return [*out, _item_msg(own, {**rec, "rev": first + len(steps)})]


RANK = {"open": 0, "read": 1, "allowed": 2, "started": 3, "finished": 4, "failed": 4}


def _actor(v) -> str | None:
    """`orch` or `human:<name>` as the state message carries it, else None."""
    s = str(v or "")
    return s[:66] if s == "orch" or (s.startswith("human:") and len(s) > 6) else None


def _state_msg(own: str, chat, subtype: str, state: dict) -> dict:
    from orch import relay

    m = {
        "schema": SCHEMA_V2,
        "id": relay.new_id(),
        "from": own,
        "to": "phones",
        "created_at": _now_iso(),
        "kind": "state",
        "subtype": subtype,
        "state": state,
    }
    # every chat item names its chat; a grant for the whole workspace has none of its own
    m["chat"] = chat if isinstance(chat, str) and re.fullmatch(r"c_[a-z0-9]{16}", chat) else general_chat(own)
    return m


def general_chat(own: str) -> str:
    """The workspace's General chat id (the same rule as a ticket chat's id, chatstate.chat_id)."""
    return "c_" + hashlib.sha256(f"{own}/general".encode()).hexdigest()[:16]


def _human(v) -> str:
    s = str(v or "unknown")
    return (s if s.startswith("human:") and len(s) > 6 else f"human:{s}")[:66]


def grant_wire(g: dict, own: str) -> dict | None:
    """A grant in the shape the phones get (message-v2.schema.json `grant`): no token, no local fields. A
    local rule (grants.LOCAL_ACTIONS: update requests) is not a command action and is never told."""
    from orch import grants

    if g.get("action") in grants.LOCAL_ACTIONS:
        return None
    if not _SENDER.fullmatch(str(g.get("sender"))) or not re.fullmatch(
        r"g_[a-z0-9]{12,16}", str(g.get("id"))
    ):
        return None
    sc = g.get("scope") if isinstance(g.get("scope"), dict) else {}
    if sc.get("of") not in ("workspace", "chat", "ticket"):
        return None
    out = {
        "id": g["id"],
        "sender": g["sender"],
        "receiver": own,
        "action": g.get("action"),
        "scope": {k: sc[k] for k in ("of", "chat", "ticket") if k in sc},
        "created_at": str(g.get("created_at") or g.get("taken_back_at") or _now_iso()),
        "created_by": _human(g.get("created_by")),
    }
    for k in ("expires_at", "taken_back_at"):
        if g.get(k):
            out[k] = str(g[k])
    if g.get("taken_back_at"):
        out["taken_back_by"] = _human(g.get("taken_back_by"))
    return out


def _closed_allow_tickets(root: Path) -> set[str]:
    """The ids of the messages whose Allow ticket is closed (Done or Won't do). Its question is never
    applied then (relay.apply_allow_answers), so a command still waiting on it waits for nothing."""
    out: set[str] = set()
    with contextlib.suppress(Refused, OSError, ValueError):
        for t in tickets.list_all(root):
            r = t.get("ext", {}).get("relay") if isinstance(t.get("ext"), dict) else None
            if isinstance(r, dict) and r.get("allow_message") and t.get("status") in tickets.CLOSED:
                out.add(str(r["allow_message"]))
    return out


def _settle(root: Path, d: dict) -> None:
    """What time and the tickets changed since the last look: a waiting command whose end passed is no longer
    needed, and one whose Allow ticket the person closed without an answer is not allowed (ORCH-5611); a
    started one whose ticket reached Review or Done is finished, a dropped one failed."""
    now = tickets.now()
    closed = _closed_allow_tickets(root) if any(r.get("state") in OPEN for r in d["runs"].values()) else ()
    for rec in d["runs"].values():
        if rec.get("state") in OPEN and _late(rec, now):
            _move(rec, "expired", by="orch", where="orch", reason="It was not answered in time")
        elif rec.get("state") in OPEN and rec.get("id") in closed:
            _move(rec, "refused", where="workspace", reason=PUT_ASIDE)
        elif rec.get("state") == "started" and rec.get("ticket_here"):
            try:
                status = tickets.load(root, rec["ticket_here"]).get("status")
            except (Refused, OSError, ValueError, KeyError):
                continue
            if status in ("review", "done"):
                _move(rec, "finished", by="orch", where="orch")
            elif status == "dropped":
                _move(rec, "failed", by="orch", where="orch", reason="Stopped in the workspace")


def sync(root: Path, now: float | None = None) -> list[str]:
    """Tell the phones what changed: the state of each command and every Always given or taken back. Best
    effort, called on every relay pull; returns the ids told. Nothing is sent while the lock is held."""
    from orch import addons, grants, onesend, relay

    if "relay" not in addons.active(root):
        return []
    own = _own(root)
    if own is None:
        return []
    at = time.time() if now is None else now
    if _linked(root) or (not _path(root).exists() and not grants.all_grants(root)):
        return []  # no command ever came and no Always was given: nothing to tell, nothing written
    with lock(root):
        d = _load(root)
        before = json.dumps(d, sort_keys=True)
        _settle(root, d)
        if json.dumps(d, sort_keys=True) != before:
            _save(root, d)
        quiet = float(d.get("quiet_until") or 0) > at
        items = [dict(r) for r in d["runs"].values() if _untold(r, "told") or _to_sender(r)]
        told = dict(d["grants_told"])
    todo: list[tuple[str, str, dict]] = []  # (what, id, message)
    settled_here = onesend._items(root)  # what the relay settled itself (§12.3): never told again
    back: list[tuple[str, dict]] = []  # (id, message): the state for the workspace that sent the command
    for rec in items:
        if rec.get("state") == "received":
            continue
        key, m = _key({"from": rec["sender"], "id": rec["id"]}), _item_msg(own, rec)
        if _untold(rec, "told"):
            relay_has = (settled_here.get(rec["id"]) or {}).get("value")
            todo += [("item", key, x) for x in _item_chain(own, rec, relay_has)]
        if _to_sender(rec):
            back.append((key, {**m, "id": relay.new_id(), "to": rec["sender"]}))
    marks: dict[str, str] = {}
    for g in grants.all_grants(root):
        gid, want = str(g.get("id")), "back" if g.get("taken_back_at") else "live"
        if told.get(gid) == want:
            continue
        wire = grant_wire(g, own)
        if wire is None or (want == "back" and told.get(gid) != "live"):
            marks[gid] = want  # nothing a phone was told about (or could be): only remembered
            continue
        sc = wire["scope"]
        todo.append(
            ("grant", gid, _state_msg(own, sc.get("chat"), "grant", {"grant": wire, "at": _now_iso()}))
        )
        marks[gid] = want
    sent: list[str] = []
    ok: set[int] = set()  # positions in todo that reached the relay
    behind: set[str] = set()  # items the relay still holds a newer state of after one lifted try (409)
    stop = quiet or relay.no_phone(root)
    back_off = False
    if not stop:
        for i, (what, ident, msg) in enumerate(todo[:SEND_MAX]):
            try:
                _send_state(root, msg)
            except Refused as e:
                status = getattr(e, "status", None)
                if status == 409:
                    # only this item is behind the relay; every other item is still told (no back-off)
                    if what == "item":
                        behind.add(ident)
                    else:
                        ok.add(i)  # the relay holds a newer grant state: nothing left to tell
                    continue
                if not (
                    status is None or status in (408, 429) or (isinstance(status, int) and status >= 500)
                ):
                    back_off = True  # 422: the phones (or the relay) read only v1; wait, then tell the newest
                    relay.log_send_failure(root, "a command's state to the phones", e)
                break
            ok.add(i)
            sent.append(f"{what}:{ident}")
    told_back = _tell_senders(root, back[:SEND_MAX])
    sent += [f"sender:{k}" for k, _ in told_back]
    if not (todo or marks or back_off or told_back):
        return sent
    with lock(root):
        d = _load(root)
        for ident, rev in told_back:
            if ident in d["runs"]:
                r = d["runs"][ident]
                r["told_sender"] = max(int(r.get("told_sender") or 0), rev)
        if back_off:
            d["quiet_until"] = at + BACK_OFF
        for i, (what, ident, msg) in enumerate(todo):
            done = i in ok
            if what == "item" and done and ident in d["runs"]:
                r = d["runs"][ident]
                if int(msg["state"]["rev"]) >= int(r.get("told") or 0):
                    r["told_value"] = msg["state"]["value"]
                r["told"] = max(int(r.get("told") or 0), int(msg["state"]["rev"]))
            elif what == "grant" and not done:
                marks.pop(ident, None)  # not sent: told with a later pull
        for ident in behind & d["runs"].keys():
            r = d["runs"][ident]
            r["behind"] = int(r.get("behind") or 0) + 1
            if r["behind"] >= BEHIND_MAX:  # the relay's state stands: this rev is never told
                r["told"], r["behind"] = int(r.get("rev") or 0), 0
        for ident in {ident for i, (what, ident, _) in enumerate(todo) if i in ok} - behind:
            if ident in d["runs"]:
                d["runs"][ident].pop("behind", None)
        d["grants_told"].update(marks)
        _save(root, d)
    return sent


def _send_state(root: Path, msg: dict) -> None:
    """Send one state (§12.8: once to `person` when the relay fans out). A `409` means the relay holds a newer
    rev of the item: a device settled it there before this pass read that (§12.3). The same state goes once
    more as a new message, which takes a rev above every rev claimed so far (onesend._claim_rev)."""
    from orch import onesend, relay

    try:
        onesend.send(root, msg)
    except Refused as e:
        if getattr(e, "status", None) != 409 or msg.get("subtype") != "item":
            raise
        onesend.send(root, {**msg, "id": relay.new_id()})


def _untold(rec: dict, field: str) -> bool:
    return int(rec.get(field) or 0) < int(rec.get("rev") or 0)


def _to_sender(rec: dict) -> bool:
    """A command from another workspace: that workspace hears its state too (ORCH-2678), not only phones."""
    return (
        str(rec.get("sender", "")).startswith("ws_")
        and rec.get("state") != "received"
        and _untold(rec, "told_sender")
    )


def _tell_senders(root: Path, back: list[tuple[str, dict]]) -> list[tuple[str, int]]:
    """Send each command's state to the workspace that sent it (§6.5: the target writes it). Returns
    (record key, rev) of what is done with: sent, or refused for good (that workspace does not read v2 state
    yet: its v1 receipts still tell it, and nothing is tried again). A relay that is not reachable now: the
    next pull tries again."""
    from orch import relay

    done: list[tuple[str, int]] = []
    for ident, msg in back:
        try:
            relay.post_v2(root, msg)  # the one v2 post, as for the phones (ORCH-2872: _api sent it bare)
        except Refused as e:
            status = getattr(e, "status", None)
            if status is None or status in (408, 429) or (isinstance(status, int) and status >= 500):
                break  # not reachable now
            relay.log_send_failure(root, "a command's state to the workspace that sent it", e)
        done.append((ident, int(msg["state"]["rev"])))
    return done


# ---- words for the allow question --------------------------------------------------------------------


def peer_name(root: Path, msg: dict) -> str:
    """Who the card names: the workspace's name, or "your phone <name>" (Allow this phone, §5.7)."""
    from orch import relay

    frm = str(msg.get("from", ""))
    if frm.startswith("ph_"):
        name = (relay._paired_phone(root, frm) or {}).get("name")
        name = " ".join(relay.clean_untrusted(str(name or ""), 40).split())
        return f"your phone {name}".strip()
    return relay._shown_name(root, frm, "another workspace")


def options(root: Path, msg: dict) -> list[str]:
    """The three buttons of a v2 command's card. Always names its scope before the tap (§5.5): this chat."""
    from orch import relay

    frm = str(msg.get("from", ""))
    who = "this phone" if frm.startswith("ph_") else relay.clean_untrusted(peer_name(root, msg), 40)
    rec = record(root, msg) or {}
    where = " in this chat" if rec.get("chat") else ""
    if rec.get("action") == "open_chat":
        return ["Allow this chat", f"Always allow chats from {who or 'this workspace'}{where}", "Decline"]
    return ["Allow this task", f"Always allow tasks from {who or 'this workspace'}{where}", "Decline"]


def question_text(root: Path, msg: dict, tid: str) -> str:
    """The card's words: the exact action, who asks, the title and the full task (§5.3). `tid`: the card's
    ticket, which keeps a task too long for the card in full (ORCH-5278)."""
    from orch import relay

    b = msg.get("body", {})
    peer = peer_name(root, msg)
    rec = record(root, msg) or {}
    if rec.get("action") == "open_chat":
        return _open_chat_text(root, msg, rec, peer, tid)
    does = "start a ticket here" if msg.get("type") == "start" else "make a ticket here"
    if rec.get("ticket"):
        does = "start a ticket that is already here"
    title = relay._task_of(msg)
    task, whole = relay.short_words(root, tid, msg["id"], b.get("text"), 600, lines=True)
    text = f"{peer[:1].upper()}{peer[1:]} wants to {does}: {title}"
    if task and task != title:
        text += f'\n\nTask: "{task}"'
    if whole:
        text += f"\n\n({relay.shortened(whole)})"
    text += (
        "\n\nIf you allow it, a helper here works on it as a ticket, with this workspace's files and tools."
    )
    return text


def declined(root: Path, mid: str, by: str | None, via: str | None) -> None:
    """The person said No on the card: the command is not allowed (told to the phones with the next sync)."""
    from orch import relay

    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        msg = relay.load_message(root, mid)
        if isinstance(msg.get("v2"), dict):
            who = str(by or "")
            note(
                root,
                msg,
                "refused",
                by=who[:66] if who.startswith("human:") else None,
                where="phone" if via == "phone" else "workspace",
            )


# ---- open_chat: New chat, and Add to this chat (ORCH-2678, ORCH-2814) -----------------------------------


def _names(root: Path, ids: list[str]) -> str:
    from orch import relay

    names = [
        " ".join(relay.clean_untrusted(relay._shown_name(root, w, "a workspace"), 40).split()) for w in ids
    ]
    return ", ".join(n or "a workspace" for n in names)


def _open_chat_text(root: Path, msg: dict, rec: dict, peer: str, tid: str) -> str:
    """The card of an open_chat: who asks, the exact change (a new chat here, or who joins which chat), the
    title and the full text (§5.3)."""
    from orch import relay

    b = msg.get("body", {})
    title = relay._task_of(msg)
    who = _names(root, rec.get("members") or [])
    if rec.get("ticket"):
        text = f"{peer[:1].upper()}{peer[1:]} wants to add {who or 'a workspace'} to this chat: {title}"
        after = f"If you allow it, {who or 'they'} join this ticket's chat and see what is written in it."
    else:
        text = f"{peer[:1].upper()}{peer[1:]} wants to open a chat here: {title}"
        after = "If you allow it, a new chat starts here and a helper here answers in it"
        after += f", with {who} in it too." if who else "."
    task, whole = relay.short_words(root, tid, msg["id"], b.get("text"), 600, lines=True)
    if task and task != title:
        text += f'\n\nText: "{task}"'
    if whole:
        text += f"\n\n({relay.shortened(whole)})"
    return text + "\n\n" + after


def is_open_chat(root: Path, msg: dict) -> bool:
    v2 = msg.get("v2")
    return isinstance(v2, dict) and v2.get("subtype") == "open_chat"


def open_chat_done(root: Path, msg: dict, tid: str | None) -> None:
    """Right after `relay.done` made (or found) the ticket of an allowed open_chat: orch adds the workspaces
    it names to that ticket's chat (the host adds them, chat_groups.add_member, with the same pair rules as
    every Add) and the command ends: finished, or failed with the reason when a workspace could not join
    the chat it was asked into. A new chat that started is finished even when a member could not join; the
    reason stands in its chat."""
    from orch import chat_groups, relay

    rec = record(root, msg)
    if rec is None or rec.get("state") != "started":
        return
    if not _chat_fits(root, rec) or (rec.get("ticket") and tid != rec["ticket"]):  # ORCH-2843: only its own
        note(root, msg, "failed", by="orch", where="orch", reason=NOT_ITS_CHAT)
        return
    if not tid:
        note(root, msg, "failed", by="orch", where="orch", reason="The chat could not be opened")
        return
    by = "agent:relay"
    why = None
    for ws in rec.get("members") or []:
        try:
            chat_groups.add_member(root, tid, ws, by)
        except Refused as e:
            said = relay.clean_untrusted(str(e), 200)
            why = why or said
            with contextlib.suppress(Refused, OSError):
                chat_groups._history(root, tid, by, f"Could not add the workspace: {said}", chat=True)
    if why and rec.get("ticket"):
        note(root, msg, "failed", by="orch", where="orch", reason=why)
    else:
        note(root, msg, "finished", by="orch", where="orch")


INTERRUPTED = "Interrupted"


def _fail_interrupted(root: Path) -> None:
    """An open_chat is started and ended in one step under relay.lock (relay.done). One still `started`
    while nobody holds that lock was cut off after its start (a crash, a file that could not be written):
    it becomes failed and is never run again by itself (message-standard.md §6.4, ORCH-5606)."""
    from orch import relay

    with relay.locked(root), lock(root):
        d = _load(root)
        moved = [
            _move(r, "failed", by="orch", where="orch", reason=INTERRUPTED)
            for r in d["runs"].values()
            if r.get("action") == "open_chat" and r.get("state") == "started"
        ]
        if any(moved):
            _save(root, d)


def run_allowed(root: Path) -> list[str]:
    """An open_chat that is allowed (the person's Allow, or an Always) is done by orch at once: no helper
    has to pick it up. Returns the ids done. Called by every relay pull, outside relay.lock."""
    from orch import relay

    if not _path(root).exists() or _linked(root):
        return []
    _fail_interrupted(root)
    with lock(root):
        d = _load(root)
        ids = [
            str(r["id"])
            for r in d["runs"].values()
            if r.get("action") == "open_chat" and r.get("state") in ("received", "waiting", "allowed")
        ]
    out = []
    for mid in ids:
        try:
            msg = relay.load_message(root, mid)
        except (Refused, OSError, ValueError, KeyError, TypeError):
            continue
        if not is_open_chat(root, msg) or relay.allowed(root, msg) is None:
            continue
        with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
            relay.done(root, mid)
            out.append(mid)
    return out

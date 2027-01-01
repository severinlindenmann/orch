"""What comes in: the pull, what was seen or set aside, the allows and their questions, and the ticket of a
message (ORCH-4927, moved out of relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import collections
import contextlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
from pathlib import Path

from orch import diag, history, net, people, relay_space, secretscan, startnote, tickets
from orch import home as orch_home
from orch.errors import LockBusy, Refused, SecretInTicket
from orch.text import clean_untrusted

# ---- local state --------------------------------------------------------------------------------


def _seen_path(root: Path) -> Path:
    return root / ".orch" / "inbox-seen.json"


def seen(root: Path, strict: bool = True) -> dict:
    """{message id: when it was handled}. A missing file is empty. A file that is there but cannot be read
    right now (antivirus, OneDrive, a half-synced copy) refuses (ORCH-3722): read as empty, the next
    _mark_seen wrote one id over the whole list and every saved message ran again. strict=False (a view that
    only shows): empty instead."""
    p = _seen_path(root)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        if not strict:
            return {}
        why = e.strerror if isinstance(e, OSError) and e.strerror else "it is not valid JSON"
        raise Refused(
            f"orch could not read {p} just now ({why}), so it handles no message this time. If a program "
            "holds it, try again in a moment; if it stays broken, put back a copy from your backup."
        ) from None
    return doc if isinstance(doc, dict) else {}


def _mark_seen(root: Path, mid: str) -> bool:
    """Returns True when the id was new. Caller holds the relay lock."""
    s = seen(root)
    if mid in s:
        return False
    s[mid] = tickets.now()
    net.write_json(_seen_path(root), s)
    return True


# ORCH-3722 (owner, 10 Dec: prune after 30 days): a handled message leaves inbox-seen.json and .orch/inbox
# 30 days after it was handled. A signed message older than 30 days is refused anyway (msgsig "too_old"),
# and the time it was handled is never before it was made, so a pruned one can never come in again; the
# extra 10 minutes cover a sender clock ahead of ours (msgtrust.SEEN_KEEP_MS).
INBOX_KEEP = 30 * 24 * 3600 + 600  # seconds


# ORCH-4802: a message orch can never handle (its words are refused, or its form is one orch cannot read) is
# set aside: it counts as handled, so the messages behind it go on, and the person is told once which and why
# (a Home row for SET_ASIDE_DAYS, gone at once with `orch relay done <id>`). The file stays in
# .orch/inbox/. A busy lock or an unreachable relay is never a reason to set aside: the next pull tries again.
SET_ASIDE = ("run", "relay", "set-aside.json")  # under .orch/ (not tracked by git)
SET_ASIDE_KEEP = 500
SET_ASIDE_PER_SENDER = 10
SET_ASIDE_DAYS = 7


def set_aside(root: Path) -> dict[str, dict]:
    """{message id: {at, from, type, why}}."""
    data = net.read_json(root.joinpath(".orch", *SET_ASIDE), {})
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _edit_set_aside(root: Path, fn) -> None:
    """Its own lock: some callers hold relay.lock already. Never fails the caller."""
    try:
        with relay.locked(root, name="set-aside.lock"):
            data = set_aside(root)
            fn(data)
            p = root.joinpath(".orch", *SET_ASIDE)
            p.parent.mkdir(parents=True, exist_ok=True)
            net.write_json(p, _trim_set_aside(data))
    except (Refused, OSError) as e:
        relay.log_send_failure(root, "noting a message that was set aside", e)


def _trim_set_aside(data: dict) -> dict:
    """Old rows go, then each sender keeps its newest few (a webhook address is a sender)."""
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - SET_ASIDE_DAYS * 86400))
    kept, per = [], {}
    for mid, rec in reversed(list(data.items())):
        frm = str(rec.get("from"))
        per[frm] = per.get(frm, 0) + 1
        if str(rec.get("at")) >= old and per[frm] <= SET_ASIDE_PER_SENDER:
            kept.append((mid, rec))
    return dict(reversed(kept[:SET_ASIDE_KEEP]))


def _note_set_aside(root: Path, m: dict, why: str) -> None:
    rec = {
        "at": tickets.now(),
        "from": str(m.get("from") or ""),
        "type": str(m.get("type") or ""),
        "why": why,
    }
    diag.log("relay.message_set_aside", "warn", root=root, id=str(m.get("id")), why=why)
    _edit_set_aside(root, lambda data: data.__setitem__(str(m.get("id")), rec))


# What says "this message itself is wrong": its form cannot be read, or its words are refused. Everything else
# (our own bug, a full disk, a relay or program that fails just now) is tried again and set aside only after
# SET_ASIDE_TRIES pulls and SET_ASIDE_AFTER seconds, counted on disk.
_BAD_MESSAGE = (SecretInTicket, KeyError, TypeError, ValueError, AttributeError, StopIteration)
TRIES = ("run", "relay", "inbox-tries.json")  # under .orch/
SET_ASIDE_TRIES = 5
SET_ASIDE_AFTER = 600


def _bad_form(e: BaseException) -> bool:
    """The message is not in a form orch can read. The message itself is parsed before it gets here, so a
    JSON or text decoding error is a damaged file on this computer, never the message."""
    return isinstance(e, _BAD_MESSAGE) and not isinstance(e, (json.JSONDecodeError, UnicodeDecodeError))


def _temporary(e: BaseException) -> bool:
    """A busy lock, a relay that does not answer, 429 or 5xx: the same message works on a later pull."""
    return isinstance(e, (LockBusy, relay.Transient)) or (
        isinstance(e, Refused) and hasattr(e, "status") and relay._unreachable(e)
    )


def _bad_message(e: BaseException) -> bool:
    """For the steps that always closed a refused message at once: a form nothing can read, or orch's own
    "no" to its content (a plain Refused; busy, unreachable and relay answers are not that)."""
    return _bad_form(e) or (type(e) is Refused and not hasattr(e, "status"))


def _tried_enough(root: Path, mid: str) -> bool:
    """Counts one failed pull of a message. False while it is to be tried again, also when the count cannot
    be saved."""
    try:
        with relay.locked(root, name="set-aside.lock"):
            p = root.joinpath(".orch", *TRIES)
            data = net.read_json(p, {})
            data = data if isinstance(data, dict) else {}
            rec = data.get(mid) if isinstance(data.get(mid), dict) else {}
            n, first = int(rec.get("n", 0)) + 1, float(rec.get("first") or time.time())
            data[mid] = {"n": n, "first": first}
            p.parent.mkdir(parents=True, exist_ok=True)
            net.write_json(p, dict(list(data.items())[-relay.V3_STATE_KEEP :]))
    except (Refused, OSError, ValueError, TypeError) as e:
        relay.log_send_failure(root, "counting a try of a received message", e)
        return False
    return n >= SET_ASIDE_TRIES and time.time() - first >= relay.SET_ASIDE_AFTER


def held_back(root: Path) -> int:
    """How many saved messages failed and are tried again at the next pull (not set aside, not handled)."""
    data = net.read_json(root.joinpath(".orch", *TRIES), {})
    if not isinstance(data, dict) or not data:
        return 0
    done_ids = seen(root)
    folder = root / ".orch" / "inbox"
    return sum(1 for mid in data if mid not in done_ids and (folder / f"{mid}.json").is_file())


def _tell_not_taken(root: Path, m: dict) -> None:
    """R3.1: a task that was set aside does not keep reading Delivered to its sender. Once."""
    frm, mid = str(m.get("from") or ""), str(m.get("id"))
    if m.get("type") not in ("delegate", "start") or not frm.startswith("ws_") or relay.msg_group(m):
        return
    fid = relay._result_id("set-aside", mid, 0, frm)
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        if fid not in relay.posted_ids(root) and not (relay._outbox(root) / f"{fid}.json").exists():
            relay._message(
                root, frm, "text", {"text": NOT_TAKEN, "update": {"kind": "failure"}}, None, mid, mid=fid
            )


NOT_TAKEN = "Not started: their orch could not take this task in. Ask them, or send it again in other words."


NOT_READABLE = "It is not in a form orch can read."


def _why_not_used(e: BaseException) -> str:
    """The reason in words for the person: orch's own refusal (it names a kind and a field, never a value),
    else one plain line (another error's text may quote the message)."""
    if not isinstance(e, Refused):
        return NOT_READABLE
    extra = getattr(e, "extra", None)
    said = extra.get("plain") if isinstance(extra, dict) else None
    return " ".join(clean_untrusted(str(said or e), 300).split())


def _still_needed(root: Path) -> set[str]:
    """ORCH-5497: the handled messages something here still reads from .orch/inbox, however old. A ticket
    that is not closed names its hand-over and the messages it was made from in ext.relay: without the file
    its result never goes back (_handed_over_here, _asked_here). An Inbox item on no ticket yet (not refused,
    not in the bin) has its full words only there; the list keeps one line of them (inbox_place._words)."""
    from orch import inbox_sorted

    out: set[str] = set()
    for t in tickets.list_all(root, include_general=True, ext="relay"):
        r = (t.get("ext") or {}).get("relay")
        if not isinstance(r, dict) or t.get("status") in tickets.CLOSED:
            continue
        asks = r.get("asks") if isinstance(r.get("asks"), list) else []
        out.update(
            x["message"] for x in (r, *asks) if isinstance(x, dict) and isinstance(x.get("message"), str)
        )
    for e in inbox_sorted.items(root):
        if not (e.get("ticket") or {}).get("id") and e.get("reason") not in ("refused", "deleted", "expired"):
            out.add(e["id"])
    return out


def prune_inbox(root: Path) -> int:
    """Drop handled messages older than INBOX_KEEP from inbox-seen.json and .orch/inbox, together. Their file
    goes first: an id whose file cannot be removed (a program holds it) stays seen, so it never looks new.
    An entry without a time orch can read stays, and so does a message something still needs
    (_still_needed), seen entry and file. Returns how many entries left. Takes the relay lock."""
    from datetime import UTC, datetime, timedelta

    cutoff = (datetime.now(UTC) - timedelta(seconds=INBOX_KEEP)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
    d = root / ".orch" / "inbox"
    with relay.locked(root):
        s = seen(root)
        old = [k for k, v in s.items() if isinstance(v, str) and stamp.fullmatch(v) and v < cutoff]
        if not old:
            return 0
        needed = _still_needed(root)
        old = [k for k in old if k.rsplit("/", 1)[-1] not in needed]
        if not old:
            return 0
        drop = set(old)
        keep_ids = {k.rsplit("/", 1)[-1] for k in s if k not in drop}  # a newer entry still names it
        gone = []
        for k in old:
            mid = k.rsplit("/", 1)[-1]
            if mid not in keep_ids and re.fullmatch(r"m_[a-z0-9]{16}", mid):
                try:
                    (d / f"{mid}.json").unlink(missing_ok=True)
                except OSError:
                    continue  # still there: it stays seen
            gone.append(k)
        if gone:
            for k in gone:
                s.pop(k, None)
            net.write_json(_seen_path(root), s)
    return len(gone)


def _allows_path(root: Path) -> Path:
    return net.secrets_dir(root) / "allows.json"


def allows(root: Path) -> dict:
    a = net.read_json(_allows_path(root), {})
    a.setdefault("given", [])
    a.setdefault("received", [])
    return a


def _save_allows(root: Path, a: dict) -> None:
    net.write_json(_allows_path(root), a, True)


def edit_allows(root: Path, fn):
    """Read, change and write allows.json under its own lock, so a Take back and a new allow never undo each
    other (`fn(a)` changes `a` in place; its result is returned)."""
    with relay.locked(root, name="allows.lock"):
        a = allows(root)
        out = fn(a)
        _save_allows(root, a)
        return out


def _check_id(mid: str) -> str:
    if not re.fullmatch(r"m_[a-z0-9]{16}", mid):
        raise Refused(f"{mid} is not a message id (m_ and 16 letters or digits).")
    return mid


def load_message(root: Path, mid: str) -> dict:
    p = root / ".orch" / "inbox" / f"{_check_id(mid)}.json"
    if not p.is_file():
        raise Refused(f"Message {mid} is not in .orch/inbox/. Run: orch relay inbox")
    return json.loads(p.read_text(encoding="utf-8"))


# ---- allows (local-files.md, inbox rule 3) -------------------------------------------------------


def allowed(root: Path, msg: dict) -> str | None:
    """'once', 'permanent' or None for a delegate/start message."""
    if msg.get("type") not in ("delegate", "start"):
        return None
    if isinstance(msg.get("v2"), dict):  # a v2 command: its record, the person's Allow or a scoped Always
        from orch import commands

        return commands.allowed(root, msg)
    kind, key = msg["type"], msg.get("body", {}).get("key")
    tok = msg.get("body", {}).get("allow_token")
    again = relay_space.looped(
        root, msg
    )  # ORCH-6254: then only the person's own Allow of this message counts
    for g in live_given(root):
        if g.get("peer") != msg.get("from") or g.get("kind") != kind:
            continue
        if g.get("taken_back_at"):
            continue  # taken back on the Always list (grants.py): every message asks again
        if g.get("message_id") == msg["id"] and not g.get("used"):
            # the message the human just allowed runs once, for --once and --permanent alike
            return "once" if g.get("mode") == "once" else "permanent"
        if (
            not again
            and g.get("mode") == "permanent"
            and (kind != "start" or g.get("key") == key)
            and isinstance(tok, str)
            and g.get("token")
            and hmac.compare_digest(tok, str(g.get("token", "")))
        ):
            return "permanent"
    # an Always for the whole workspace given on the Always list (grants.py) covers a v1 delegate / start too;
    # a v1 sender has no chat, so only the workspace scope fits
    from orch import grants

    g = None if again else grants.fits(root, str(msg.get("from")), grants.V1_ACTION[kind])
    if g is not None and not g.get("v1") and (g.get("scope") or {}).get("of") == "workspace":
        return "permanent"
    return None


def live_given(root: Path) -> list[dict]:
    """The allows this workspace gave that still count: one taken back stays in the file for the history
    (taken_back_at / taken_back_by, message-standard.md §5.5) but never lets anything in again."""
    return [g for g in allows(root)["given"] if isinstance(g, dict) and not g.get("taken_back_at")]


def give_allow(
    root: Path,
    mid: str,
    mode: str,
    by: str | None = None,
    via: str | None = None,
    name: str | None = None,
    proven: bool = False,
) -> dict:
    msg = load_message(root, mid)
    if msg.get("type") not in ("delegate", "start"):
        raise Refused("Only a delegate or start message can be allowed.")
    if isinstance(msg.get("v2"), dict):
        # a v2 command (ORCH-2622): no token goes back; the Allow is bound to this command, an Always is a
        # scoped grant, and the phones hear the state (commands.sync)
        from orch import commands

        out = commands.give(root, msg, mode, by, via, proven=proven)
        _settle_allow_question(root, msg, mid, mode, by, via, name or by)
        return out
    if not proven:
        _person_allows(by, via)
    if proven and not _a_person(by):
        # ORCH-5295: `proven` says "checked as a person's own answer"; an answer of anyone else never is
        raise Refused(ONLY_A_PERSON_ALLOWS)
    kind = msg["type"]
    key = msg.get("body", {}).get("key") if kind == "start" else None
    token = "ora_" + secrets.token_urlsafe(16)[:22]
    who = name or by  # the name the history shows; `by` stays the actor, for the person mark below
    entry = {
        "token": token,
        "peer": msg["from"],
        "kind": kind,
        "key": key,
        "mode": mode,
        "message_id": mid,
        "used": False,
        "created_at": tickets.now(),  # the Always list shows when it was given (grants._from_v1)
    }
    if by:
        entry["by"], entry["via"] = who, via
    body = {"mode": mode, "kind": kind, "token": token}
    if key:
        body["key"] = key
    # save the allow first: a second attempt (slow relay, stale lock) must see it and not give another
    edit_allows(root, lambda a: a["given"].append(entry))
    from orch import msgtrust

    # marked as a person's action only when a person gave it (answered_by is proven; the CLI only at a
    # terminal outside a helper): a receiver refuses an allow marked as a helper's (ORCH-1202)
    person = str(by or "").startswith("human:") and (via != "cli" or msgtrust.current_origin() == "person")
    try:
        with msgtrust.as_person(person):
            out = relay._message(root, msg["from"], "allow", body, reply_to=mid)
    except Refused:  # the relay said no: nothing was given

        def drop(a):
            a["given"] = [g for g in a["given"] if g.get("token") != token]

        edit_allows(root, drop)
        raise
    _settle_allow_question(root, msg, mid, mode, by, via, who)
    return out


def _person_allows(by: str | None, via: str | None) -> None:
    """Only a person gives the Allow for a task or start request (R3.2, ORCH-5162), once or for always. An
    answer on the dashboard or the phone is checked as the person's own before it comes here (`proven`);
    the plain command counts only from a person at a terminal: never inside a helper (its tool, or a mark
    of a helper run, in the environment), whatever name `--by` gives."""
    from orch import renew

    at_terminal = (
        via == "cli"
        and str(by or "").startswith("human:")
        and tickets.agent_tool() is None
        and not any(os.environ.get(k) for k in renew.RUN_MARKS)
        and tickets.attended()
    )
    if not at_terminal:
        raise Refused(
            "Only a person allows a task or a start request. Ask the person to answer its question on the "
            "dashboard or the phone, or to run this at a terminal."
        )


def _settle_allow_question(root: Path, msg: dict, mid: str, mode: str, by, via, who) -> None:
    """Allowed from any surface: the allow question of this message is settled (answered when the CLI did
    it), with one history line."""
    if (atid := _allow_ticket(root, mid)) is not None:
        who = who if who else "someone"
        if isinstance(msg.get("v2"), dict):
            from orch import commands

            word = commands.options(root, msg)[0 if mode == "once" else 1]
        else:
            word = allow_options(relay._shown_name(root, msg["from"], "this workspace"))[
                0 if mode == "once" else 1
            ]

        def settle(tk):
            q = next((x for x in tk["questions"] if x.get("kind") == "relay:allow"), None)
            if q is not None and q["answer"] is None:  # allowed by the CLI, not by answering the question
                said = q["options"][0] if q.get("request") else word  # ORCH-6254: the card says Do it
                q["answer"], q["answered_by"], q["via"] = said, by or "unknown", via or "cli"
                tk["waiting_on"] = None
                if tk["status"] == "waiting":
                    tk["status"] = "active"
            tickets.add_history(tk, "agent:relay", f"Allowed by {who} ({via or 'cli'})", "relay")

        tickets.apply_op(root, atid, settle, by=tickets.SYSTEM)
        # the ticket stays: `relay done` turns it into the task's ticket (one delegate = one ticket)


def _use_once(root: Path, msg: dict) -> None:
    def use(a):
        for g in a["given"]:
            if g.get("message_id") == msg["id"]:
                g["used"] = True

    edit_allows(root, use)


def _arrivals_path(root: Path) -> Path:
    return root / ".orch" / "inbox" / "arrivals.jsonl"


def _read_arrivals(root: Path) -> list[dict]:
    try:
        lines = _arrivals_path(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("seq"), int) and isinstance(e.get("id"), str):
            out.append(e)
    return out


def _journal(root: Path, msgs: list[dict]) -> None:
    """Append every id not yet in arrivals.jsonl: {seq, id, type, from, at}. Under the lock, an id once."""
    with relay.locked(root):
        have = _read_arrivals(root)
        known = {e["id"] for e in have}
        seq = max((e["seq"] for e in have), default=0)
        new = []
        for m in msgs:
            if m["id"] in known:
                continue
            known.add(m["id"])
            seq += 1
            new.append(
                {"seq": seq, "id": m["id"], "type": m.get("type"), "from": m.get("from"), "at": tickets.now()}
            )
        if not new:
            return
        path = _arrivals_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        if len(have) + len(new) > relay.ARRIVALS_MAX:  # rotate: keep the newest half
            keep = (have + new)[-(relay.ARRIVALS_MAX // 2) :]
            data = "".join(json.dumps(e) + "\n" for e in keep)
            net.write_atomic(path, data.encode("utf-8"))
        else:
            # a last line cut off by a crash has no line end: the next entry was glued onto it and lost
            # (not valid JSON any more), so watchers never heard of that message
            with open(path, "a+b") as f:
                f.seek(0, os.SEEK_END)
                cut = False
                if f.tell():
                    f.seek(-1, os.SEEK_END)
                    cut = f.read(1) != b"\n"
                    f.seek(0, os.SEEK_END)
                f.write(("\n" * cut + "".join(json.dumps(e) + "\n" for e in new)).encode("utf-8"))


def _saved_here(root: Path, m: dict) -> bool:
    return (root / ".orch" / "inbox" / f"{m.get('id', '')}.json").exists()


def _handled_here(root: Path, m: dict) -> bool:
    mid = str(m.get("id", ""))
    s = seen(root)
    return mid in s or f"{m.get('from')}/{mid}" in s


def _kept_here(root: Path, m: dict) -> bool:
    """The message is saved in .orch/inbox or was handled already (handled ones leave after 30 days:
    prune_inbox; msgtrust refuses a message that old)."""
    return _saved_here(root, m) or _handled_here(root, m)


SETTLE_AGAIN = 300  # seconds


def _settle_due(root: Path, peer: str | None) -> bool:
    """Refresh a held sender at most once per five minutes, measured from the last attempt.
    New messages must not push the next attempt back. The timestamp shares the contact's locked state.
    """
    from orch import msgtrust

    if not peer:
        return True
    try:
        waiting = [h for h in msgtrust.held(root, peer) if h.get("why") == "not_accepted"]
        now = int(time.time() * 1000)
        with msgtrust._state(root) as st:
            contact = msgtrust._contact(st, peer)
            previous = contact.get("settle_at")
            if previous is None and waiting:
                previous = min(int(h.get("at") or 0) for h in waiting)
            if waiting and previous is not None and 0 <= now - int(previous) < relay.SETTLE_AGAIN * 1000:
                return False
            contact["settle_at"] = now
        return True
    except (Refused, OSError, ValueError, TypeError):
        return True


# One pull reads at most this much of the inbox (ORCH-2885): the relay hands 100 per page, so a big backlog
# takes a few pulls, and a relay that keeps sending new cursors cannot make a pull run or grow without end.
INBOX_MAX_PAGES = 20
INBOX_MAX_ITEMS = 2000
ACK_BATCH = 200


def _inbox_pages(root: Path, wait: int) -> tuple[list, bool]:
    """(messages, cut): every inbox page within the budget, in the relay's order. cut = the relay had more
    (the rest stays on the relay for the next pull). A repeated cursor or an empty page ends the read."""
    _, resp = relay._api(root, "GET", f"/v1/inbox?wait={wait}", timeout=wait + 30)
    messages = list(net.items(resp))[: relay.INBOX_MAX_ITEMS]
    cursors = set()
    pages = 1
    # Collect every page before processing: the state settling an answer can be on the next page.
    while isinstance(resp, dict):
        cursor = resp.get("next")
        if not isinstance(cursor, str) or not cursor or cursor in cursors:
            return messages, False
        if pages >= relay.INBOX_MAX_PAGES or len(messages) >= relay.INBOX_MAX_ITEMS:
            return messages, True
        cursors.add(cursor)
        after = urllib.parse.quote(cursor, safe="")
        _, resp = relay._api(root, "GET", f"/v1/inbox?wait=0&after={after}", timeout=30)
        pages += 1
        page = list(net.items(resp))
        if not page:  # a page with nothing on it moves nothing forward
            return messages, False
        messages.extend(page[: relay.INBOX_MAX_ITEMS - len(messages)])
    return messages, False


def _unsettled_device_writes(root: Path, messages: list) -> set[str]:
    """Ids of device answers and decisions whose relay-written state (§12.3, stored right after the write) is
    not among `messages`: in a pull cut short by the budget they stay on the relay, unsaved and not acked,
    so the next pull reads them together with their state. Only a write the device really signed (a key a
    person accepted here) can wait: anything else is handled now, so a relay cannot park junk in front of
    the inbox. When that would leave the pull nothing to save or ack, nothing waits (forward progress under
    a fixed budget): the writes are handled in arrival order, as in an uncut pull."""
    from orch import onesend

    settled = {
        str(m["state"].get("of"))
        for m in messages
        if isinstance(m, dict)
        and m.get("kind") == "state"
        and isinstance(m.get("relay"), dict)
        and isinstance(m.get("state"), dict)
    }
    later = {
        str(m.get("id"))
        for m in messages
        if isinstance(m, dict)
        and m.get("schema") == onesend.SCHEMA_V2
        and m.get("subtype") in ("answer", "decision")
        and onesend._PHONE.fullmatch(str(m.get("from") or ""))
        and str(m.get("reply_to")) not in settled
        and onesend.device_signature(root, m) == "ok"
    }
    ids = {
        str(m["id"])
        for m in messages
        if isinstance(m, dict) and re.fullmatch(r"m_[a-z0-9]{16}", str(m.get("id", "")))
    }
    return later if ids - later else set()


def _pull(root: Path, wait: int) -> tuple[list[dict], dict[str, int]]:
    """Download, save every message first, journal the new ids, then ack. Marks nothing seen."""
    wait = max(0, min(30, wait))
    with net.server_time() as clock:
        messages, cut = relay._inbox_pages(root, wait)
    relay_ms = max(clock, default=None)  # our own clock may be behind: a laptop that just woke (ORCH-5840)
    later = _unsettled_device_writes(root, messages) if cut else set()
    from orch import group_authors, keepkey, msgtrust

    d = root / ".orch" / "inbox"
    ok = []
    acked = []
    arrival = {}
    held_at = {}  # held in this pull: its place in the relay's order, kept when the refresh lets it in
    rejournal = []  # saved by an earlier pull that failed before its journal: watchers still hear of it
    late = []  # signed, but arrived after its hour (ORCH-3711): the sender hears it after the ack
    settle = False  # a first contact waits for the keys a refresh keeps (ORCH-2349)
    for n, m in enumerate(messages):
        if not isinstance(m, dict) or not re.fullmatch(r"m_[a-z0-9]{16}", str(m.get("id", ""))):
            continue
        if m["id"] in later:  # its state is beyond this pull's budget: the next pull takes both
            continue
        # the decisive check, here and not on the relay: only a verified (or, before the cut-over, unsigned)
        # message is ever saved where the rest of orch reads it (ORCH-1202)
        try:
            v = msgtrust.check_incoming(root, m, hold_unlisted=True, relay_ms=relay_ms)
        except (Refused, ValueError) as e:  # a list of ours cannot be read: left there for the next pull
            relay.log_send_failure(root, "check of a received message", e)
            continue
        if v.kind == "held" and msgtrust.holds_kept_key(m):
            # ORCH-3550: a key kept on a phone is never held (held messages are saved whole): refused, the
            # phone says Not sent and the person types it again once this phone is trusted
            acked.append(m["id"])
            diag.log(
                "relay.key_refused",
                "warn",
                root=root,
                id=str(m["id"]),
                sender=str(m.get("from")),
                code="not_trusted_yet",
            )
            continue
        if v.kind == "held":
            due = v.code == "not_accepted" and _settle_due(root, v.peer)  # before this one is kept
            try:
                msgtrust.hold(root, v)
            except (Refused, OSError) as e:  # not kept: left on the relay, never acked and lost
                relay.log_send_failure(root, "keeping a held message", e)
                continue
            acked.append(m["id"])
            held_at[m["id"]] = n
            # a key our list does not know yet: the sender may have joined after our last refresh (ORCH-2749)
            settle = settle or due or v.code == msgtrust.NOT_LISTED
            continue
        acked.append(m["id"])
        if v.kind == "refused":  # never silent: the debug log and reports show what was refused (ORCH-2749)
            who = str(m.get("from"))
            diag.log("relay.message_refused", "warn", root=root, id=str(m["id"]), sender=who, code=v.code)
            if v.code == "expired":
                late.append(m)
            # its number in the group is used up: a line of ours says so in its place
            notice = group_authors.notice_for(root, m, v)
            if notice is not None and not _saved_here(root, notice):
                v = msgtrust.Verdict("notice", v.code, notice)
            elif v.code == msgtrust.UNREADABLE and notice is None:  # no group to say it in: on Home
                _note_set_aside(root, m, NOT_READABLE)
        # refused, or the same exact message again (a lost ack or a replay): never saved or handled twice.
        # The replay list marks a message before it is saved: when that save failed, the relay's next
        # delivery of the same bytes is the only copy left, so it is saved now (R3.1, nothing is lost).
        lost_save = v.kind == "duplicate" and v.code != "dropped" and not _kept_here(root, v.message)
        if v.kind in ("refused", "duplicate") and not lost_save:
            if v.kind == "duplicate" and v.code != "dropped" and _saved_here(root, v.message):
                if not _handled_here(root, v.message):
                    rejournal.append(v.message)
            continue
        m = v.message
        if not msgtrust.inbox_slot_free(d / f"{m['id']}.json", m):
            continue  # another sender's message already has this id
        # ORCH-3550: a key kept on the person's own phone goes to the workspace keys; its value is never saved
        try:
            m = keepkey.from_phone(root, m, verified=v.kind in ("ok", "duplicate"))
        except Exception as e:  # noqa: BLE001 - never stops the pull; the value is still never saved
            m = (
                {**msgtrust.without_kept_key(m)[0], "key_refused": "not_stored"}
                if msgtrust.holds_kept_key(m)
                else m
            )
            relay.log_send_failure(root, "keeping a key from the phone", e)
        try:
            net.write_json(d / f"{m['id']}.json", m)
        except OSError as e:  # ORCH-3981: a Windows lock; not acked, the relay delivers it again next pull
            relay.log_send_failure(root, "saving a received message", e)
            acked.remove(m["id"])
            continue
        except (ValueError, TypeError, RecursionError):  # no file can hold it: the ones behind it go on
            _note_set_aside(root, m, NOT_READABLE)
            continue
        arrival[m["id"]] = n
        ok.append(m)
    if ok or rejournal:
        relay._journal(root, ok + rejournal)  # an id already journaled is skipped
    for m in late:  # before the ack: the note is in the outbox first, so a crash never loses it
        _tell_expired(root, m)
    for i in range(0, len(acked), relay.ACK_BATCH):
        relay._api(root, "POST", "/v1/inbox/ack", {"ids": acked[i : i + relay.ACK_BATCH]})
    if not settle:  # an earlier pull could not refresh: those still wait (ORCH-2749)
        with contextlib.suppress(Refused, OSError, ValueError, TypeError):
            settle = bool(msgtrust.not_listed(root))
    if settle:
        # the list in the workspace folder and the kept keys disagree, or nothing was kept yet (an install
        # from before ORCH-2349), or a sender's key is not listed yet: ask the relay now. The refresh hands
        # the held ones on when the key is right and refuses a not_listed one the new list still does not
        # vouch for; not reachable: they stay held, the next pull or refresh settles them.
        waited = set()
        with contextlib.suppress(Refused, OSError, ValueError, TypeError):
            waited = {x["id"] for x in msgtrust.held(root)}
        with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
            relay.refresh(root)
        # let in by the refresh, which journaled them (so does a refresh outside a pull, ORCH-5606). One
        # held in THIS pull keeps its place in the relay's order: a new browser's Allow held for its key
        # must not be handled before the command it answers, which came earlier and was not held (ORCH-2966)
        released = []
        for mid in sorted(waited, key=lambda x: (held_at.get(x, -1), x)):
            r = net.read_json(d / f"{mid}.json", None)
            if isinstance(r, dict) and r.get("id") == mid and mid not in arrival:
                released.append(r)
                if mid in held_at:
                    arrival[mid] = held_at[mid]
        if released:
            relay._journal(root, released)
            ok += released
    from orch import chat

    chat.dm_import_on_pull(root, ok)  # a saved workspace text reaches its Chat thread within this pull cycle
    return ok, arrival


# ---- a delegate, start or allow that arrived after its hour (ORCH-3711) ---------------------------

NOT_STARTED_LATE = (
    "Not started: it reached this workspace more than an hour after it was sent, so it was not run here. "
    "Send it again."
)


def _tell_expired(root: Path, m: dict) -> None:
    """Never silent (R3.1): a delegate or start that came too late is answered with a failure update, so the
    sender's ticket says Not started (one id per message: a second pull of the same message is dropped by the
    relay). A late allow: the task runs on their side; our ticket says Allowed and, for an Always, that the
    next task asks again (its token is not kept from a message refused here). Never fails the pull."""
    from orch import msgtrust

    try:
        s = msgtrust.late_signed(root, m)
        if s is None:
            return
        frm, mid = s["from"], s["id"]
        if s["type"] in ("delegate", "start"):
            fid = relay._result_id("expired", mid, 0, frm)
            if fid in relay.posted_ids(root) or (relay._outbox(root) / f"{fid}.json").exists():
                return  # the relay delivered the same late message again: told once
            body = {"text": NOT_STARTED_LATE, "update": {"kind": "failure"}}
            relay._message(root, frm, "text", body, None, mid, mid=fid)
            return
        reply_to = s.get("reply_to")
        if not isinstance(reply_to, str):
            return
        late = {"from": frm, "reply_to": reply_to}
        ours = relay._receipt_for(root, late)
        if ours is None or ours.get("type") not in ("delegate", "start"):
            return
        before = relay.receipts(root)["got"].get(ours["id"])
        if isinstance(before, dict) and before.get("state") in ("allowed", "failed", "result", "declined"):
            return  # already said (the same late allow again, or the task went on)
        with relay.locked(root):
            relay._note_task_state(root, late, "allowed")
        body = s.get("body") if isinstance(s.get("body"), dict) else {}
        if body.get("mode") == "permanent" and isinstance(ours.get("ticket"), str):
            who = relay._shown_name(root, frm, "the other workspace")
            line = (
                f"{who} chose Always, but it reached us after more than an hour: "
                "the next task asks them again"
            )
            tickets.apply_op(
                root,
                ours["ticket"],
                lambda t: tickets.add_history(t, relay.RECEIPT_BY, line, "relay"),
                by=tickets.SYSTEM,
            )
    except Refused as e:
        if not relay._unreachable(e):
            relay.log_send_failure(root, "the note that a message came too late", e)
    except (OSError, ValueError, KeyError, TypeError) as e:
        relay.log_send_failure(root, "the note that a message came too late", e)


# ---- phone texts and the allow question (SA-01, SA-12, UX-02) -----------------------------------

# RP4 A (owner, 25 Nov 2026): three buttons that each say what they do. The middle one names the sender,
# so the options are made per question (allow_options); old answers (Allow once, Always, Ignore, No) count.
ALLOW_OPTIONS = ("Allow this task", "Always allow tasks from {peer}", "Decline")
_ALWAYS_PREFIX = "always allow tasks from "
_ALWAYS_CHATS = "always allow chats from "  # New chat and Add to this chat (open_chat, ORCH-2678)


def allow_options(peer: str) -> list[str]:
    """The buttons of a 1:1 allow question; the name is cut so an option stays within 80 characters."""
    return [o.format(peer=clean_untrusted(peer, 50) or "this workspace") for o in ALLOW_OPTIONS]


def allow_choice(answer) -> str | None:
    """once | always | no for an allow answer in today's words or the old ones; None when it is not one."""
    from orch import chat_groups

    text = " ".join(str(answer or "").split()).casefold()
    if text in (
        "do it",
        "allow this task",
        "allow this chat",
    ):  # chat: an open_chat's card (commands.options)
        return "once"
    for pre in (_ALWAYS_PREFIX, _ALWAYS_CHATS):
        if text.startswith(pre) and len(text) > len(pre):
            return "always"
    if text == "decline":
        return "no"
    return chat_groups.parse_allow_answer(answer)


def _task_of(msg: dict) -> str:
    b = msg.get("body", {})
    return clean_untrusted(str(b.get("title") or b.get("key") or "a task"), 120)


def _allow_ticket(root: Path, mid: str) -> str | None:
    for t in tickets.list_all(root):
        r = t.get("ext", {}).get("relay", {})
        if (
            isinstance(r, dict)
            and r.get("allow_message") == mid
            and startnote.from_here(root, t, r.get("from"), mid, startnote.ALLOW)
        ):
            return t["id"]
    return None


NOT_SHOWN = "(Their words are not shown: they look like they hold a password or token.)"


def _ensure_allow_question(root: Path, msg: dict, notify: bool = True) -> str:
    """A delegate/start without an allow becomes a waiting ticket with the relay:allow question, once. A
    ticket an earlier pull made whose question was never asked (refused, or busy just then) gets it now."""
    tid = _allow_ticket(root, msg["id"])
    if tid is not None and not _unasked(root, tid):
        return tid
    v2 = isinstance(msg.get("v2"), dict)  # a command in the new format (commands.py, ORCH-2622)
    if v2:
        from orch import commands

        peer = commands.peer_name(root, msg)
    else:
        peer = relay._shown_name(root, msg["from"], "another workspace")
    me = relay._shown_name(root, relay._cfg(root)["workspace"], "")
    task, by = _task_of(msg), relay._by_relay(msg["from"])
    b = msg.get("body", {})
    # unasked: our own note that the question is still to be asked; a question a person discards stays gone
    ext = {"origin": "workspace", "from": msg["from"], "allow_message": msg["id"], "unasked": True}
    if named := relay._shown_name(root, msg["from"], ""):
        ext["from_name"] = named  # shown as who asked (Home: "<Name> asked"); a label only, never checked
    # who asked is in the ticket's first write: it never looks like the person's own ticket
    if tid is None:
        tid = tickets.create(root, f"{peer} wants to: {task}"[:200], by, ext={"relay": ext})["id"]
        startnote.made_for(root, tid, msg["from"], msg["id"], startnote.ALLOW)
    else:
        tickets.ext_set(root, tid, "relay", json.dumps(ext), by)
    action = {
        "message": msg["id"],
        "peer": msg["from"],
        "kind": msg["type"],
        "key": b.get("key") if msg["type"] == "start" else None,
    }
    grouped = relay.msg_group(msg) and msg["type"] == "delegate"
    card = None
    if v2:  # the exact action, who asks, the full task; Always names its scope (message-standard.md 5.3)
        text = commands.question_text(root, msg, tid)
    elif grouped:  # a group's question keeps its words: the phone's card reads them (chat-groups.md)
        text = f"{peer} wants {me or 'this workspace'} to: {task}. Allow it?"
    else:  # ORCH-6254: the same card as a request: who it is from, the task, their words, what a choice does
        said, whole = relay.short_words(root, tid, msg["id"], b.get("text") or b.get("note"), 300, lines=True)
        if said:  # ORCH-4802: words the secret check refuses are left out, so the person can still answer
            try:
                secretscan.refuse_if_secret_in(root, {"text": said}, "question", verb="saved")
            except Refused:
                said = NOT_SHOWN
        from orch import relayask

        card = relayask.task_card(peer, task, said if said != task else "", whole and relay.shortened(whole))
        if said != NOT_SHOWN:
            words = b.get("text") or b.get("note")
            if relayask.first_and_whole(root, words):  # long: the task's name stays the line the card shows
                card |= relayask.first_and_whole(root, f"{b.get('title') or task}\n\n{words}")
        text = relayask.task_words(card)
    options = (
        ["once", "always", "no"] if grouped else [relay.REQUEST_YES, relay.REQUEST_NO]
    )  # G11 wire words for a group
    if v2:
        options = commands.options(root, msg)
    _, q = tickets.ask(
        root, tid, text, options, None, by, kind="relay:allow", action=json.dumps(action), request=card
    )
    with contextlib.suppress(Refused, OSError):
        tickets.ext_set(root, tid, "relay", json.dumps({"unasked": False}), by)
    if v2:
        with contextlib.suppress(Refused, OSError):
            commands.note(root, msg, "waiting")  # its card now waits for the person, here and on the phones
    # the binding (guarded home) of this question to this message: ext.relay is synced, a peer can change it.
    # Sync-free: nothing is written (no peer; allow_message decides, as before; enabling sync adopts it, see
    # history.adopt_local_objects). Not written: the question is not "ours" and its answer is never applied
    # (apply_allow_answers says so on the ticket): fail closed.
    if history.sync_enabled(root):
        orch_home.relay_allow_set(root, tid, q["id"], msg["id"])
    if (
        grouped and notify
    ):  # a task from a group: the host hears "waiting for approval", our phones the question
        _group_waiting(root, msg, tid)
    return tid


def _unasked(root: Path, tid: str) -> bool:
    """An open ticket made for a message's allow question that never got it (ORCH-4802). Not the ticket of a
    task that was allowed: that one has the message under `message`."""
    t = tickets.load(root, tid)
    ext = t.get("ext", {}).get("relay") or {}
    return (
        ext.get("unasked") is True
        and t.get("status") not in tickets.CLOSED
        and "message" not in ext
        and not any(q.get("kind") == "relay:allow" for q in t.get("questions") or [])
    )


def _group_waiting(root: Path, msg: dict, tid: str) -> None:
    """The group side of a new allow question (host: waiting_approval; phones: the question). Never inside
    relay.lock. Safe to call twice: the group side records the allow ticket and sends once."""
    if not (relay.msg_group(msg) and msg.get("type") == "delegate" and tid):
        return
    from orch import chat_groups

    with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError, StopIteration):
        t = tickets.load(root, tid)
        q = next(x for x in t["questions"] if x.get("kind") == "relay:allow")
        chat_groups.waiting_approval(root, msg, tid, q["id"])


def _drop_note(root: Path, mid: str, note: str) -> None:
    p = root / ".orch" / "inbox-notes.json"
    notes = net.read_json(p, {})
    notes[mid] = {"at": tickets.now(), "note": note}
    net.write_json(p, notes)


def _person(answered_by) -> str:
    s = str(answered_by or "someone")
    return s[6:] if s.startswith("human:") else s


ONLY_A_PERSON_ALLOWS = (
    "Only a person allows a task or a start request. Ask the person to answer its question on the dashboard "
    "or the phone."
)


def _a_person(answered_by) -> bool:
    """A person's label (orch gives a helper its own, whatever --by says: tickets.acting_actor)."""
    s = str(answered_by or "")
    return s.startswith("human:") and len(s) > 6


def apply_allow_answers(root: Path) -> list[str]:
    """Apply each answered relay:allow question once (any surface answered it). Returns notes."""
    notes: list[str] = []
    denied: list[str] = []
    with relay.locked(root):
        synced = history.sync_enabled(root)
        for raw in tickets.list_all(root, ext="relay"):
            t = history.shown_ticket(root, raw)  # answered_by: as proven
            r = t.get("ext", {}).get("relay", {})
            mid = r.get("allow_message") if isinstance(r, dict) else None
            if not mid or t.get("status") in ("done", "dropped"):
                continue
            i, q = next(
                (
                    (i, x)
                    for i, x in enumerate(t["questions"])
                    if x.get("kind") == "relay:allow" and x.get("answer") is not None
                ),
                (None, None),
            )
            if q is None:
                continue
            # Which message a question allows, and whether it was applied, come from this machine's binding
            # (guarded home, made when the question was asked here), never from the synced ext.relay: a peer
            # can swap allow_message or reset allow_applied. Without sync (no peer) a question asked before
            # the binding existed still goes by allow_applied, as before.
            bound = orch_home.relay_allow_get(root, t["id"], q["id"])
            if (bound or {}).get("applied") or (not synced and r.get("allow_applied") == q["id"]):
                continue

            def skip(text, qid=q["id"], tid=t["id"], r=r):
                if r.get("allow_note") != qid:  # said once

                    def op(tk):
                        tk["ext"]["relay"]["allow_note"] = qid
                        tickets.add_history(tk, "agent:relay", text, "relay")

                    tickets.apply_op(root, tid, op, by=tickets.SYSTEM)

            if startnote.counts(root):  # ORCH-6679: a helper writes allow_message and allow_applied
                if startnote.was_used(root, t["id"], q):
                    continue
                if (q.get("action") or {}).get("message") != mid:
                    skip(
                        "This ticket now names another message than the question you answered, so the answer "
                        "is not applied - see: orch relay inbox"
                    )
                    continue
            ids = [str(x.get("id")) if isinstance(x, dict) else "" for x in raw["questions"]]
            # which one was answered here cannot be told: none counts (only with sync; without it there is no
            # peer, and a sync-free workspace keeps its old behaviour)
            if synced and len(ids) != len(set(ids)):
                skip(
                    "Two questions on this ticket have the same id, so no answer is applied - run: "
                    f"orch relay allow {mid} --once (or --permanent), or: orch relay done {mid} to ignore it"
                )
                continue
            # the proof is for the raw question at the SAME place, with the same kind and the same answer word
            raw_q = raw["questions"][i] if i < len(raw["questions"]) else None
            same = (
                isinstance(raw_q, dict)
                and raw_q.get("id") == q["id"]
                and raw_q.get("kind") == "relay:allow"
                and raw_q.get("answer") == q["answer"]
            )
            ours = bound["message"] == mid if bound is not None else not synced  # asked here about mid
            if not ours:
                skip(
                    "This question was not asked on this computer for this message, so its answer is not "
                    "applied - see: orch relay inbox"
                )
                continue
            # ORCH-5295: only a person's answer decides (R3.2), as for a new request (apply_request_answers).
            # answer_proven alone says where the answer was written, not who wrote it: a helper that
            # answered the card itself was taken for the person, and its Allow or Always was given.
            person = same and _a_person(raw_q.get("answered_by"))
            if not (person and history.answer_proven(root, raw, raw_q)):
                if any(g.get("message_id") == mid for g in allows(root)["given"]):
                    # allowed here already (orch relay allow): the binding is marked applied, nothing more; an
                    # allow given here never proves this (maybe synced) answer word
                    if synced or bound is not None:
                        orch_home.relay_allow_set(root, t["id"], q["id"], mid, applied=True)
                    continue
                if same and not person:
                    skip(
                        "Only a person's answer counts here, so this one is not applied - run: orch relay "
                        f"allow {mid} --once (or --permanent), or: orch relay done {mid} to ignore it"
                    )
                    continue
                # an answer this machine cannot prove (e.g. synced from another computer) decides nothing here
                skip(
                    "Answer not given on this computer, so not applied - run: "
                    f"orch relay allow {mid} --once (or --permanent), or: orch relay done {mid} to ignore it"
                )
                continue

            choice = {"once": "once", "always": "permanent", "no": "ignore"}.get(allow_choice(q["answer"]))
            if choice is None:
                if r.get("allow_note") != q["id"]:
                    ans = clean_untrusted(str(q["answer"]), 100)

                    def note(tk, qid=q["id"], ans=ans, mid=mid):
                        tk["ext"]["relay"]["allow_note"] = qid
                        tickets.add_history(
                            tk,
                            "agent:relay",
                            f"Answer not understood: {ans} - run: orch relay allow {mid} --once "
                            f"(or --permanent), or: orch relay done {mid} to ignore it",
                            "relay",
                        )

                    tickets.apply_op(root, t["id"], note, by=tickets.SYSTEM)
                continue
            who, via, by = (
                _person(q.get("answered_by")),
                q.get("via") or "cli",
                q.get("answered_by") or "unknown",
            )
            still = people.answer_still_ok(root, t["id"], q["id"], by, "decide", "start", via=via)
            if choice != "ignore" and not still:
                # ORCH-1161: an allow answered by a person of the list is checked again when it takes effect
                # (removed, or a right taken away since): not applied, said once
                who_now = people.show(root, by)
                skip(f"Not applied: {who_now} (or that phone) may not decide and start work here now")
                continue
            # applied once: recorded in the binding FIRST (the synced allow_applied below is shown, never
            # trusted); what cannot be recorded is not applied (else it would be applied again each pass).
            # Sync-free: no binding is written (allow_applied decides, as before).
            if (synced or bound is not None) and not orch_home.relay_allow_set(
                root, t["id"], q["id"], mid, applied=True
            ):
                notes.append(f"could not record that the answer to {mid} is applied, so it was not applied")
                continue
            if choice == "ignore":
                denied.append(mid)  # told to the group after relay.lock is released
                from orch import commands

                commands.declined(root, mid, by, via)  # a v2 command: not allowed, told to the phones
                _drop_note(root, mid, f"ignored by {who} ({via})")
                if mid not in seen(root):
                    relay._mark_seen(root, mid)
                label, status = "Declined", "dropped"  # the button's word; who is the line's own name
            else:
                try:
                    if not any(g.get("message_id") == mid for g in allows(root)["given"]):
                        # ORCH-2530: the actor (human:...), not the bare name: with the name alone the allow
                        # was never marked as a person's, so the other workspace refused it, kept showing
                        # "Waiting for <name>" and never got the token of an "Always allow"
                        relay.give_allow(root, mid, choice, by, via, name=who, proven=True)
                except Refused as e:
                    notes.append(f"could not allow {mid}: {e}")
                    skip(f"{q['answer']} could not take effect: {e}")  # never a yes with nothing after it
                    continue
                label, status = f"Allowed by {who} ({via})", None  # give_allow wrote the history line

            def op(tk, qid=q["id"], label=label, status=status, by=by):
                tk["ext"]["relay"]["allow_applied"] = qid
                if status:  # ignored: the ticket is dropped
                    tickets.add_history(tk, by, label, "relay")
                    tk["status"], tk["waiting_on"] = status, None

            tickets.apply_op(root, t["id"], op, by=by)
            # last: stopped before this, the next pass does the same for the same message again, never another
            startnote.answer_used(root, t["id"], q["id"])
            notes.append(label)
    for mid in denied:  # outside relay.lock
        _group_denied(root, mid)
        relay._tell_declined(root, mid)
    return notes


def _allow_history(root: Path, msg: dict) -> str | None:
    for g in allows(root)["given"]:
        if g.get("message_id") == msg["id"] and g.get("by"):
            return f"Allowed by {g['by']} ({g.get('via') or 'cli'})"
    return None


def inbox(root: Path, wait: int = 0) -> list[dict]:
    """Pull, save, journal, ack, then handle the ones not seen. Returns [{message, note, allowed}]."""
    # one span per phase (ORCH-2928): a report then shows which step of a slow inbox waits
    with diag.span("relay.inbox.allow_answers", root=root, min_ms=diag.SLOW_MS), contextlib.suppress(Refused):
        relay.apply_allow_answers(root)
    with (
        diag.span("relay.inbox.request_answers", root=root, min_ms=diag.SLOW_MS),
        contextlib.suppress(Refused, OSError),
    ):
        relay.apply_request_answers(root)
    with diag.span("relay.inbox.release", root=root, min_ms=diag.SLOW_MS):
        relay.notice_upgrade(root)  # after a relay upgrade: what it serves now (ORCH-3266)
    with diag.span("relay.inbox.phone_views", root=root, min_ms=diag.SLOW_MS):
        relay.sync_phone_views(root)
    with (
        diag.span("relay.inbox.peer_results", root=root, min_ms=diag.SLOW_MS),
        contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError),
    ):
        relay.sync_peer_results(root)
    with (
        diag.span("relay.inbox.watches", root=root, min_ms=diag.SLOW_MS),
        contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError),
    ):
        from orch import watch

        watch.sync(root)  # ORCH-4062: tell watchers of other workspaces, take back watches no longer needed
    with diag.span("relay.inbox.groups", root=root, min_ms=diag.SLOW_MS):
        relay.sync_groups(root)
    with contextlib.suppress(Refused, OSError, ValueError, TypeError):
        prune_inbox(root)  # handled messages older than 30 days leave (ORCH-3722)
    with diag.span("relay.inbox.pull", root=root, min_ms=diag.SLOW_MS):
        _, arrival = relay._pull(root, wait)
    d = root / ".orch" / "inbox"
    pending = []
    done_ids = seen(root)  # read once for the whole folder (ORCH-3722: once per file was seconds)
    for f in d.glob("m_*.json"):  # everything saved and not yet seen, also from earlier pulls
        if f.stem in done_ids:
            continue  # handled: not even read again
        m = net.read_json(f, None)
        if isinstance(m, dict) and m.get("type") == "drop":
            continue  # ORCH-4172: an Inbox drop waits for a person, never for a helper (a second guard)
        if isinstance(m, dict) and m.get("id") == f.stem and f"{m.get('from')}/{f.stem}" not in done_ids:
            pending.append(m)
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        from orch import commands

        commands.run_allowed(root)  # an open_chat allowed since the last pull (on the dashboard or phone)
    out = []
    for m in sorted(
        pending,
        # earlier pulls first, then this pull in the relay's order (created_at has 1 s resolution: ties
        # must not be broken by the random id)
        # a state the relay wrote itself (§12.3) before the device write it settled, though the relay
        # stored the write first: the owner's own state then goes above the relay's rev
        key=lambda m: (
            m["id"] in arrival,
            not (
                m.get("schema") == "orch.msg/2"
                and m.get("kind") == "state"
                and isinstance(m.get("relay"), dict)
            ),
            arrival.get(m["id"], 0),
            str(m.get("created_at")),
            m["id"],
        ),
    ):
        note, auto, applied = "", False, None
        try:
            from orch import commands

            if commands.is_stop(m):
                _stop_now(root, m)
                continue
            if commands.is_command(m):
                # a v2 command (ORCH-2622): checked and recorded, then it goes on in the form the allow path
                # reads, so the person is asked or an Always lets it run exactly as for every hand-over
                try:
                    with relay.locked(root):
                        if m["id"] in seen(root):
                            continue  # another reader handled it meanwhile
                        conv, why = commands.receive(root, m)
                        if conv is None:
                            relay._mark_seen(root, m["id"])  # last
                except (Refused, OSError):
                    continue  # busy right now: not marked seen, the next pull takes it (the record is kept)
                if conv is None:
                    diag.log("relay.command_not_used", root=root, id=str(m["id"]), note=why)
                    continue
                m = conv
                with contextlib.suppress(Refused, OSError):
                    commands.arrived(root, m)
            typ = m.get("type")
            if typ == "webhook":
                from orch import webhooklog

                with contextlib.suppress(Exception):  # ORCH-4577: the page record never stops intake
                    webhooklog.note(root, m)
            gres = relay._group_step(root, m) if m.get("schema") != "orch.msg/2" else None
            if m.get("schema") == "orch.msg/2":
                # message-standard.md v2: this workspace lists only state (chatstate.READS); the relay sends
                # every other kind as v1. A read mark from a phone clears unread here (ORCH-2596)
                from orch import chatstate

                with relay.locked(root):
                    if m["id"] in seen(root):
                        continue  # another reader handled it meanwhile
                    if m.get("subtype") == "answer" and tickets.agent_tool() and relay._person_asked(root, m):
                        # ORCH-5607: as below for the old format. A review round or a ticket proposal is the
                        # person's decision, never applied from an agent session (not marked seen, no state)
                        continue
                    try:
                        note = chatstate.apply(root, m)
                    except LockBusy:
                        # a phone's Allow or No while a helper holds the ticket: not marked seen, the next
                        # pull applies it (before, it counted as handled and the person's answer was gone)
                        continue
                    except (Refused, OSError) as e:
                        note = f"could not use this update: {clean_untrusted(str(e), 200)}"
                    if m.get("subtype") == "answer":
                        relay._drop_pasted_key(root, m)
                    relay._mark_seen(root, m["id"])  # last
                diag.log("relay.state_applied", root=root, id=str(m["id"]), note=note)
                if m.get("subtype") == "decision":  # a phone decided a command: applied now, not a pull later
                    with contextlib.suppress(Refused):
                        relay.apply_allow_answers(root)
                continue  # a state is never a message in the list (§6.1)
            elif gres is not None and gres.get("handled"):
                note, applied, auto = gres["note"], gres.get("applied"), bool(gres.get("auto"))
                if auto:
                    with relay.locked(root):  # keyed by sender too: a refused forgery can't use up a real id
                        relay._mark_seen(root, f"{m.get('from')}/{m['id']}")
                else:
                    out.append(
                        {"message": m, "note": note, "auto": False, "applied": applied, "allowed": None}
                    )
                    continue
            elif typ in ("answer", "allow"):
                after = None  # group hooks run after relay.lock is released (lock order: relay, never inside)
                with relay.locked(root):
                    if m["id"] not in seen(root):  # another reader may have handled it meanwhile
                        if typ == "answer" and tickets.agent_tool() and relay._person_asked(root, m):
                            # accepting is the person's decision: never applied from an agent session; the
                            # workspace's own process picks the saved answer up (not marked seen)
                            note = "a review answer waits for the workspace to apply it"
                        else:
                            if typ == "answer":
                                try:
                                    note, applied = relay._apply_answer(
                                        root, m, relay._phone_final(root, m["id"])
                                    )
                                except (
                                    relay.Transient
                                ):  # a file of the phone's answer: the next pull tries again
                                    relay._phone_try_again(root, m["id"])
                                    continue
                                if note.startswith("refused: "):  # never dropped in silence (ORCH-6954)
                                    relay._tell_not_accepted(root, m, note)
                                if applied:
                                    relay._drop_pasted_key(root, m)
                                if applied and relay.msg_group(m):
                                    after = "answer"
                            else:
                                note = relay._store_allow(root, m)
                                after = "allow"
                                with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                                    relay._note_task_state(root, m, "allowed")
                            auto = True
                            relay._mark_seen(root, m["id"])  # last
                if after == "answer":
                    _group_after_answer(root, m, applied)
                elif after == "allow":
                    _group_allow(root, m)
            elif relay.is_inbox_webhook(m):
                with relay.locked(root):  # ORCH-4006: a file sent to an Inbox address waits in the Inbox
                    if m["id"] not in seen(root):
                        try:
                            note, applied = relay._webhook_drop(root, m, relay._phone_final(root, m["id"]))
                        except relay.Transient:
                            relay._phone_try_again(root, m["id"])
                            continue  # not marked seen: the next pull tries again (the last one finishes it)
                        except (Refused, OSError, ValueError, KeyError, TypeError) as e:
                            if not _bad_message(e):
                                raise  # not a bad message: tried again
                            note = f"not saved in the Inbox: {clean_untrusted(str(e), 200)}"
                            _note_set_aside(root, m, _why_not_used(e))
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if not auto:
                    continue  # another reader handled it meanwhile
            elif typ == "text" and str(m.get("from", "")).startswith("ph_"):
                with relay.locked(root):
                    if m["id"] not in seen(root):
                        try:
                            note, applied = relay._phone_text(root, m, relay._phone_final(root, m["id"]))
                        except LockBusy:
                            continue  # a helper holds the ticket right now: the next pull tries again
                        except relay.Transient:
                            relay._phone_try_again(root, m["id"])
                            continue  # not marked seen: the next pull tries again (the last one finishes it)
                        except (Refused, OSError, ValueError, KeyError, TypeError) as e:
                            # one bad message never blocks the ones behind it: it is marked seen with a note
                            if not _bad_message(e):
                                raise  # not a bad message: tried again
                            note = f"could not use this phone message: {clean_untrusted(str(e), 200)}"
                            _note_set_aside(root, m, _why_not_used(e))
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
            elif typ == "text" and relay._is_watch(m):
                todo: list = []
                # ORCH-4062: a ticket of one workspace waits on a ticket of the other
                with relay.locked(root):
                    if m["id"] not in seen(root):
                        from orch import watch

                        try:
                            note, applied, todo = watch.receive(root, m)
                        except (OSError, LockBusy):
                            continue  # not marked seen: the next pull tries again (idempotent)
                        except (Refused, ValueError, KeyError, TypeError) as e:
                            if not _bad_message(e):
                                raise  # not a bad message: tried again
                            note = f"could not use this watch text: {clean_untrusted(str(e), 200)}"
                            _note_set_aside(root, m, _why_not_used(e))
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if not auto:
                    continue  # another reader handled it meanwhile
                from orch import watch

                watch.after(root, todo)  # after relay.lock is released: the ack, and a start
            elif typ == "control" and m.get("body", {}).get("control") == "not_delivered":
                with relay.locked(root):  # ORCH-4802: the relay dropped a message of ours never confirmed
                    if m["id"] not in seen(root):
                        note = relay._apply_not_delivered(root, m)
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if not auto:
                    continue  # another reader handled it meanwhile
            elif relay._is_receipt(m):
                with relay.locked(root):  # ORCH-2348: what the other workspace did with a message of ours
                    if m["id"] not in seen(root):
                        sent_line = relay._receipt_for(root, m)
                        if sent_line is None:  # not ours to that workspace (or long gone): nothing to show
                            note = "a receipt for a message this workspace did not send there"
                        else:
                            note = relay._apply_receipt(root, m, sent_line)
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if not auto:
                    continue  # another reader handled it meanwhile
            elif typ in ("text", "file") and relay.is_peer_message(root, m):
                with relay.locked(root):
                    if m["id"] not in seen(root):  # another reader may have handled it meanwhile
                        try:
                            note, applied = relay._route_peer_text(root, m)
                        except (OSError, LockBusy):
                            # not marked seen: the next pull tries again (every step is idempotent); a ticket
                            # a helper holds right now is no bad message (ORCH-3710)
                            continue
                        except (Refused, ValueError, KeyError, TypeError) as e:
                            # one bad message never blocks the ones behind it: it is marked seen with a note
                            if not _bad_message(e):
                                raise  # not a bad message: tried again
                            note = f"could not pass on this message: {clean_untrusted(str(e), 200)}"
                            _note_set_aside(root, m, _why_not_used(e))
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if auto and applied:  # after relay.lock is released: the sender hears where it went
                    rec = next((p for p in relay.pickups(root) if p["id"] == m["id"]), None)
                    if rec is not None:
                        general = bool(rec.get("general"))
                        from orch import relayask

                        state = None if general else relayask.request_state(root, applied, rec)
                        relay._give_receipt(root, m, applied, general, passed=True, state=state)
                elif auto and applied == "":  # ORCH-4711: a file that waits in the Inbox here
                    relay._give_receipt(root, m, None, False, passed=False, words=relay.IN_INBOX)
            elif typ == "text" and relay.is_peer_status(root, m):
                with relay.locked(root):
                    if m["id"] not in seen(root):  # another reader may have handled it meanwhile
                        try:
                            note, applied = relay._note_peer_status(root, m)
                        except (OSError, LockBusy):
                            continue  # not marked seen: the next pull tries again (idempotent by id)
                        except (Refused, ValueError, KeyError, TypeError) as e:
                            if not _bad_message(e):
                                raise  # not a bad message: tried again
                            note = f"could not note this status: {clean_untrusted(str(e), 200)}"
                            _note_set_aside(root, m, _why_not_used(e))
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
            elif relay._is_partner_failure(m):
                with relay.locked(root):  # ORCH-3386: a text of ours to another company did not arrive
                    if m["id"] not in seen(root):
                        note = relay._note_partner_failure(root, m)
                        auto = True
                        relay._mark_seen(root, m["id"])  # last
                if not auto:
                    continue  # another reader handled it meanwhile
            elif typ == "refresh-hint" and (
                relay._hint_applied(root, m) or m["id"] in seen(root) or relay.auto_refresh(root)
            ):
                with relay.locked(root):
                    relay._mark_seen(root, m["id"])  # the settings are up to date: nothing to tell
                continue
            elif typ in ("delegate", "start") and not _allowed_or_made(root, m):
                with relay.locked(root):
                    applied = relay._ensure_allow_question(root, m, notify=False)
                _group_waiting(root, m, applied)  # after relay.lock is released
                note = f"waiting for your answer on {applied}"
                auto = True
                if not relay.msg_group(m) and str(m.get("from", "")).startswith("ws_"):
                    asks = "waiting" if relay._from_workspace(root, m) and "v2" not in m else None
                    relay._give_receipt(
                        root, m, applied, False, passed=False, state=asks
                    )  # it is here and waits for the person
            elif typ in ("delegate", "start") and not relay.msg_group(m) and relay._from_workspace(root, m):
                # ORCH-2549: allowed already (a standing allow): no card, so no receipt was given and the
                # sender read "Sent" until the result came. Once per message, as every receipt.
                relay._give_receipt(root, m, None, False, passed=False)
            if not auto and (
                typ in ("answer", "allow")
                or typ == "text"
                and str(m.get("from", "")).startswith("ph_")
                or typ in ("text", "file")
                and relay.is_peer_message(root, m)
                or typ == "text"
                and relay.is_peer_status(root, m)
            ):
                continue  # another reader handled it meanwhile
        except LockBusy:
            continue  # another writer holds it right now: not marked seen, the next pull tries again
        except relay.Transient:  # e.g. a group's file the relay cannot serve just now
            relay._phone_try_again(root, m["id"])
            continue
        except OSError as e:
            # ORCH-3981: a file it needs is locked right now (inbox-seen.json, a ticket): not marked seen, the
            # next pull handles it (every step is idempotent by id); the messages behind it still go
            relay.log_send_failure(root, "handling a received message", e)
            continue
        except Exception as e:  # noqa: BLE001 - ORCH-4802: no message ever stops the ones behind it
            if _temporary(e):
                continue  # the relay did not answer while it was handled: the next pull tries again
            if not _bad_form(e) and not _tried_enough(root, m["id"]):
                relay.log_send_failure(root, "handling a received message", e)
                continue  # not marked seen: the next pull tries again
            why = _why_not_used(e)
            note, auto, applied = f"set aside, not handled: {why}", True, None
            try:
                with relay.locked(root):
                    relay._mark_seen(root, m["id"])
            except (Refused, OSError, KeyError, TypeError) as later:
                relay.log_send_failure(root, "setting a received message aside", later)
                continue  # not noted as handled: the next pull meets it again
            _note_set_aside(root, m, why)
            _tell_not_taken(root, m)
        allowed_now = None
        with contextlib.suppress(Refused, OSError, AttributeError, KeyError, TypeError, ValueError):
            allowed_now = _allowed_or_made(root, m)
        out.append(
            {
                "message": m,
                "note": note,
                "auto": auto,
                "applied": applied,
                "allowed": allowed_now,
            }
        )
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        from orch import commands

        commands.run_allowed(root)  # an open_chat an Always let in with this pull: orch does it now
    if out:
        # ORCH-6422: a message of this pull that the person's answer already covers is let go now. A pass
        # later, the helper started in between had read it and a second one was started for it
        with contextlib.suppress(Refused, OSError):
            relay.apply_request_answers(root)
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError, TimeoutError):
        from orch import phone_find, phone_view

        phone_find.sync_finds(root)  # ORCH-5923: a search of this pull is answered now
        phone_view.sync_loads(root)  # ORCH-3541: a load of this pull is answered now
        phone_view.sync_requests(root)  # ORCH-5815: a request of this pull reaches the phones now
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        relay.ask_no_answer(root)  # last: an answer that came with this pull is counted first
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        relay.tell_placed(root)
    return out


def _group_step(root: Path, m: dict) -> dict | None:
    """The group rules before the normal ones: None (not a group message, or an answer or delegate the normal
    rules go on with), or {"handled", "auto", "note", "applied"}. An allow that carries body.group is dropped
    (the host matches an allow by reply_to, never by group content: G10)."""
    from orch import chat_groups, group_authors

    if m.get("type") == "allow" and relay.msg_group(m):
        with relay.locked(root):
            relay._mark_seen(root, f"{m.get('from')}/{m['id']}")
        return {
            "handled": True,
            "auto": True,
            "note": "dropped: an allow never comes from group content",
            "applied": None,
        }
    if not chat_groups.is_group_message(m):
        return None
    if isinstance(m.get("refused"), dict) and m["refused"].get("unreadable"):  # ours (notice_for)
        if not group_authors.put_aside(root, m):  # no group to say it in: on Home
            _note_set_aside(root, m, NOT_READABLE)
        return {
            "handled": True,
            "auto": True,
            "note": f"set aside, not handled: {NOT_READABLE}",
            "applied": None,
        }
    try:
        res = chat_groups.receive(root, m)
    except (relay.Transient, LockBusy):
        raise
    except (Refused, OSError, KeyError, TypeError, ValueError, AttributeError) as e:
        if not _bad_message(e):
            raise
        why = clean_untrusted(str(e), 200) if isinstance(e, Refused) else NOT_READABLE
        res = {"handled": True, "auto": True, "dropped": True, "note": f"dropped: {why}", "applied": None}
    if res and res.get("dropped") and m["body"].get("own_seq") is not True:
        # its number is used up: the later lines do not wait (ORCH-6807). An own_seq stub is only a number:
        # the line itself may still come
        group_authors.put_aside(root, m)
    if res and m.get("type") == "question" and res.get("handled") and not res.get("auto"):
        from orch import groupquestions

        # ORCH-6913: it stands under Needs you now, so no helper has to find it in the inbox
        with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
            if tid := groupquestions.came_in(root, m):
                res = {**res, "auto": True, "note": f"{res['note']} (waits for your person on {tid})"}
    return None if res is None or res.get("pass") else res


def _group_denied(root: Path, mid: str) -> None:
    from orch import chat_groups

    with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
        chat_groups.denied(root, mid)


def _group_after_answer(root: Path, m: dict, ticket: str | None) -> None:
    from orch import chat_groups

    with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
        chat_groups.after_answer(root, m, ticket)


def _group_allow(root: Path, m: dict) -> None:
    from orch import chat_groups

    with contextlib.suppress(Refused, OSError, KeyError, TypeError, ValueError):
        chat_groups.on_allow(root, m)


def _listed(root: Path, m: dict, what: str, fn):
    """One flag of the listing: an unreadable message gets None for it and never stops the whole list (the
    automation listener reads it, and a crash here stalls every later arrival)."""
    try:
        return fn(root, m)
    except (Refused, OSError, TypeError, ValueError, KeyError, AttributeError) as e:
        diag.error("relay.listing_unreadable", e, root=root, id=str(m.get("id")), what=what)
        return None


def _applied_or_none(root: Path, m: dict) -> str | None:
    return _listed(root, m, "applied", relay._applied_ticket)


def _is_load(m: dict) -> bool:
    """A phone opened a ticket and asks for its full page (Load on open, ORCH-3541), or searches the tickets
    (ORCH-5923): the person looks at the screen and waits."""
    body = m.get("body")
    phone = m.get("type") == "text" and str(m.get("from", "")).startswith("ph_")
    return phone and isinstance(body, dict) and (body.get("load") is True or "find" in body)


def _answer_loads(root: Path, msgs: list[dict]) -> bool:
    """The loads and searches of this pull, answered now: a person looks at "Loading…" and the phone gives
    up after 30 s, while the next automation pass can be a minute away in a busy workspace. Only these:
    every other message is left to the pass. What fails here stays not seen, so inbox() takes it.
    True: they came, nothing else, and all of them were answered."""
    loads = [m for m in msgs if _is_load(m)]
    if not loads:
        return False
    from orch import phone_find, phone_view

    for m in loads:
        with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError), relay.locked(root):
            if m["id"] not in seen(root):
                relay._phone_text(root, m)
                relay._mark_seen(root, m["id"])  # last
    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError, TimeoutError):
        phone_find.sync_finds(root)
        phone_view.sync_loads(root)
    left = phone_view.load_state(root)
    if len(loads) != len(msgs) or left.get("loads") or left.get("finds"):
        return False  # something else came too, or a load still waits (more than LOAD_MAX at once)
    done = seen(root)
    return all(m["id"] in done for m in loads)


def from_device(root: Path, m: dict) -> bool:
    """The message is from a phone or browser this workspace knows, and that device's own key wrote it."""
    from orch import onesend
    from orch.commands import _known_sender

    frm = str(m.get("from", ""))
    return (
        frm.startswith("ph_") and bool(_known_sender(root, frm)) and onesend.device_signature(root, m) == "ok"
    )


def _stop_now(root: Path, m: dict) -> None:
    """A phone's Stop (ORCH-5928): done in the call that got it, and the phones hear at once how it went. What
    cannot be written now stays not seen, so the next pull takes it (the same Stop twice stops once)."""
    from orch import commands

    with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
        if m["id"] in seen(root):
            return
        why = commands.stop_run(root, m)
        diag.log("relay.stop_from_phone", root=root, id=str(m["id"]), note=why)
        with relay.locked(root):
            relay._mark_seen(root, m["id"])  # last
    with contextlib.suppress(Refused, OSError, ValueError, TimeoutError):
        commands.sync(root)


def _take_stops(root: Path, msgs: list[dict]) -> None:
    from orch import commands

    for m in msgs:
        if commands.is_stop(m):
            _stop_now(root, m)


def _is_words(m: dict) -> bool:
    """A phone's text with words for a ticket or Chat: no opened ticket, search, Move, Inbox action, share."""
    body = m.get("body")
    phone = m.get("type") == "text" and str(m.get("from", "")).startswith("ph_")
    asks = ("load", "find", "move", "inbox", "drop")
    return phone and isinstance(body, dict) and not any(k in body for k in asks)


def _take_texts(root: Path, msgs: list[dict]) -> None:
    """The phone texts of this pull, on their ticket and confirmed now (ORCH-5826): the next automation pass
    can be half a minute away in a busy workspace. They stay not seen on purpose: the pass takes them again
    (idempotent by message id, _phone_text) and starts the helper. What fails here is left to it too."""
    for m in msgs:
        if _is_words(m):
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError), relay.locked(root):
                if m["id"] not in seen(root):
                    relay._phone_text(root, m)


def _texts_now(root: Path) -> bool:
    """What a phone sent up to now, taken at once. False: the relay did not answer, so do not ask again."""
    try:
        got, _ = relay._pull(root, 0)
    except (Refused, OSError):
        return False
    _take_stops(root, got)
    _answer_loads(root, got)
    _take_texts(root, got)
    return True


def since(root: Path, seq: int, wait: int = 0) -> dict:
    """Every arrival after `seq`, seen or not: {"next", "items": [{seq, id, type, from, at, seen, applied,
    allowed}]}. Pulls (waiting up to `wait` s when nothing newer is journaled) but marks nothing seen,
    except a ticket opened on a phone: that is answered here (_answer_loads). A phone's text is confirmed here
    too, and stays not seen for the pass that starts its helper (_take_texts).
    The journal is a hint: the flags come from the saved message file and the local state."""
    warning = None
    phones = not relay.no_phone(root)  # without one there is no text to look for between the steps

    def look() -> None:
        nonlocal phones
        phones = phones and _texts_now(root)

    # each step can take seconds with many tickets: a phone's text never waits for all of them (ORCH-5826)
    for step in (
        relay.apply_allow_answers,
        relay.apply_request_answers,
        lambda r: relay.sync_phone_views(r, look),
        relay.sync_groups,
    ):
        look()
        with contextlib.suppress(Refused, OSError):
            step(root)
    try:
        end = time.monotonic() + wait
        left = 0 if [e for e in _read_arrivals(root) if e["seq"] > seq] else wait
        while True:
            got, _ = relay._pull(root, left)
            _take_stops(root, got)
            only_loads = _answer_loads(root, got)
            _take_texts(root, got)
            # a person opens one ticket after the other: listen on, without the seconds of work above again
            left = min(left, int(end - time.monotonic()))
            if not only_loads or left <= 0:
                break
    except Refused as e:  # best effort: the journal on disk is still true
        warning = str(e)
    have = _read_arrivals(root)
    if have and seq < have[0]["seq"] - 1:
        seq = have[0]["seq"] - 1  # the cursor is older than what was kept: start from the oldest kept
    done_ids = seen(root)
    items = []
    for e in have:
        if e["seq"] <= seq:
            continue
        m = net.read_json(root / ".orch" / "inbox" / f"{e['id']}.json", None)
        if not isinstance(m, dict) or m.get("id") != e["id"]:
            continue
        items.append(
            {
                "seq": e["seq"],
                "id": e["id"],
                "type": m.get("type") or m.get("kind"),  # a v2 state message has a kind, no type
                "from": m.get("from"),
                "at": e.get("at"),
                "seen": e["id"] in done_ids,
                "applied": _applied_or_none(root, m) if m.get("type") == "answer" else None,
                "allowed": bool(_listed(root, m, "allowed", _allowed_or_made)),
            }
        )
    out = {"next": have[-1]["seq"] if have else seq, "items": items}
    if warning:
        out["warning"] = warning
    return out


def _ticket_by_message(root: Path, mid: str) -> str | None:
    for t in tickets.list_all(root, include_general=True, ext="relay"):
        r = t.get("ext", {}).get("relay", {})
        if r.get("message") == mid or mid in r.get("messages", []):
            return t["id"]
    return None


def _allowed_or_made(root: Path, msg: dict) -> str | None:
    """An allow for this message, or 'once' when its ticket exists already (the allow was spent)."""
    mode = allowed(root, msg)
    if mode is None and msg.get("type") in ("delegate", "start") and _ticket_by_message(root, msg["id"]):
        return "once"
    return mode


def done(root: Path, mid: str, first=None) -> dict:
    """Under the lock: an allowed delegate/start gets its ticket (the one for this message if it exists),
    then the id is written to seen LAST. Running it twice gives the same ticket (inbox rule 2).
    first(ticket id or None): called before that (the automation: its helper still has to read it, toread).
    A message that was set aside is handled already: only its note goes (ORCH-4802)."""
    if mid in set_aside(root):
        _edit_set_aside(root, lambda data: data.pop(mid, None))
        return {"id": mid, "new": False, "ticket": None}
    msg = load_message(root, mid)
    with contextlib.suppress(Refused):
        relay.apply_allow_answers(root)
    with relay.locked(root):
        res: dict = {"id": mid, "new": mid not in seen(root), "ticket": None}
        if msg.get("type") in ("delegate", "start"):
            from orch import commands

            tid = _ticket_by_message(root, mid)
            v2 = isinstance(msg.get("v2"), dict)
            # a v2 command: the Allow is checked again under the commands lock right before the start, so an
            # Always taken back meanwhile never starts it (message-standard.md 5.5)
            if tid is None and (commands.start(root, msg) if v2 else allowed(root, msg)):
                try:
                    tid = relay._ticket_for(root, msg)
                    _use_once(root, msg)
                except tickets.ClosedRefused:  # its allow ticket was closed meanwhile: drop this message
                    tid = None  # (seen below: no retry storm), the rest of the inbox goes on
                    with contextlib.suppress(Refused, OSError):
                        _use_once(root, msg)  # a once-allow is spent: the message is not offered again
                if v2:
                    commands.started(root, msg, tid)
            elif tid is None and v2:
                # put aside while it waited: its card closes on the phones too
                commands.note(root, msg, "refused", where="workspace", reason=commands.PUT_ASIDE)
            if v2 and commands.is_open_chat(root, msg):
                commands.open_chat_done(root, msg, tid)  # orch adds the members itself (ORCH-2678)
            res["ticket"] = tid
        if first:
            first(res["ticket"])
        relay._mark_seen(root, mid)
    return res


def _ticket_for(root: Path, msg: dict) -> str:
    """A start reuses a ticket only for the same sender and key while it is open; else a new one."""
    b, by = msg["body"], f"agent:relay from {msg['from']}"
    peer = clean_untrusted(relay.name_of(root, msg["from"]), 60) or msg["from"]
    v2 = isinstance(msg.get("v2"), dict)
    # the lasting mark beside the message id, which drops off the list; the person's own phone needs none
    mark = {} if msg["from"].startswith("ph_") else tickets.outside_ext()["relay"]
    if v2:  # a v2 command (commands.py): a phone is named as the person's phone, never by its id
        from orch import commands

        peer = clean_untrusted(commands.peer_name(root, msg), 60) or msg["from"]
        on = (commands.record(root, msg) or {}).get("ticket")
        if on:  # start_ticket on a ticket that is already here: that ticket, with one line saying who asked
            t = tickets.load(root, on)
            if t.get("status") in tickets.CLOSED:
                raise tickets.ClosedRefused(f"{on} is closed.")
            if (atid := _allow_ticket(root, msg["id"])) is not None and atid != on:
                relay._merge_allow(root, atid, on, by)
            said = " ".join(clean_untrusted(str(b.get("title") or ""), 200).split()) or "a task"
            line = f"{peer} asked to start this: {said}"
            if commands.is_open_chat(root, msg):  # Add to this chat (ORCH-2814)
                who = commands._names(root, (commands.record(root, msg) or {}).get("members") or [])
                line = f"{peer} asked to add {who or 'a workspace'} to this chat"
            if mark:
                tickets.mark_outside(root, on)  # before their words are on it
            tickets.apply_op(
                root,
                on,
                lambda tk: tickets.add_history(tk, by, line[:300], "relay"),
                by=by,
            )
            more = [*t.get("ext", {}).get("relay", {}).get("messages", []), msg["id"]]
            tickets.ext_set(root, on, "relay", json.dumps({"messages": more[-20:]}), by)
            return on
    if msg["type"] == "start" and not v2:
        for t in tickets.list_all(root):
            r = t.get("ext", {}).get("relay", {})
            if (
                r.get("start_key") == b["key"]
                and r.get("from") == msg["from"]
                and t.get("status") not in tickets.CLOSED
            ):  # remember this message too, so a second `done` finds the same ticket
                if mark:
                    tickets.mark_outside(root, t["id"])
                if (atid := _allow_ticket(root, msg["id"])) is not None and atid != t["id"]:
                    relay._merge_allow(root, atid, t["id"], by)  # before the record below: safe to run twice
                more = [*r.get("messages", []), msg["id"]]
                tickets.ext_set(root, t["id"], "relay", json.dumps({"messages": more[-20:]}), by)
                return t["id"]
        # outside text is data: the key is cleaned and cut as the inbox line and the allow question show it
        title = f"Relay task {' '.join(clean_untrusted(str(b['key']), 48).split()) or 'without a name'}"
    elif v2:  # the command's own title, framed with who sent it (its key is only its id)
        said = " ".join(clean_untrusted(str(b.get("title") or ""), 200).split()) or "a task"
        title = f"From {peer}: {said}"[:200]
    else:
        if copy := relay._linked_copy(root, msg):
            # the sender's ticket was handed over before: this ticket is the copy, its title, checklist and
            # status are not touched. The message is remembered and said once in the history.
            r = copy.get("ext", {}).get("relay", {})
            if (atid := _allow_ticket(root, msg["id"])) is not None and atid != copy["id"]:
                relay._merge_allow(root, atid, copy["id"], by)
            if mark:
                tickets.mark_outside(root, copy["id"])
            more = [*r.get("messages", []), msg["id"]]
            tickets.apply_op(
                root,
                copy["id"],
                lambda tk: tickets.add_history(tk, by, f"{peer} handed this task over again", "relay"),
                by=by,
            )
            upd: dict = {"messages": more[-20:]}
            if card := relay._shared_card(msg):
                upd["shared_card"] = card
                relay._note_shared(root, copy["id"], by)
            tickets.ext_set(root, copy["id"], "relay", json.dumps(upd), by)
            return copy["id"]
        # outside text is data: cleaned, one line, framed with who sent it, never longer than a title
        peer = clean_untrusted(relay.name_of(root, msg["from"]), 60) or msg["from"]
        said = " ".join(clean_untrusted(b["title"], 200).split()) or "a task"
        title = f"From {peer}: {said}"[:200]
    atid = _allow_ticket(root, msg["id"])  # the allow question's ticket becomes the task's ticket
    if atid is not None:
        tid = atid
        if mark:
            tickets.mark_outside(root, tid)

        def retitle(tk):
            tk["title"] = title
            tk["waiting_on"] = None
            if tk["status"] in ("waiting", "dropped"):
                tk["status"] = "active"

        tickets.apply_op(root, tid, retitle, by=tickets.SYSTEM)
    else:
        # a re-run after a crash finds this ticket (allow_message) and reuses it, never makes a second
        first = {"allow_message": msg["id"], "from": msg["from"], **mark}
        tid = tickets.create(root, title, by, ext={"relay": first})["id"]
        startnote.made_for(root, tid, msg["from"], msg["id"], startnote.ALLOW)
        if line := _allow_history(root, msg):
            tickets.apply_op(root, tid, lambda tk: tickets.add_history(tk, by, line, "relay"), by=by)
        # a New chat an Always let in has no card that shows the sender's first text: it opens the chat
        # (ORCH-5606). Outside text is data: cleaned and cut like the card's
        said = (
            clean_untrusted(str(b.get("text") or ""), 600) if v2 and commands.is_open_chat(root, msg) else ""
        )
        if said:
            tickets.apply_op(
                root, tid, lambda tk: tickets.add_history(tk, by, said, "relay", chat=True), by=by
            )
    now = tickets.load(root, tid)
    if ((now.get("ext") or {}).get("relay") or {}).get("message") != msg["id"]:
        # not finished for this message yet (ext.relay.message is written below, after the list): a run cut
        # off between two items left a shorter list, so the missing ones are added, each once
        have = collections.Counter(str(i.get("text")) for i in now["checklist"] if isinstance(i, dict))
        for item in b.get("checklist", []) if msg["type"] == "delegate" else []:
            said = " ".join(clean_untrusted(str(item), 200).split()) or "(empty)"
            text = f"From {peer}: {said}"[:200]
            if have[text] > 0:
                have[text] -= 1
                continue
            tickets.check_add(root, tid, text, by)
    ext = {"from": msg["from"], "message": msg["id"]}
    if msg["type"] == "start":
        ext["start_key"] = b["key"]
    if msg["type"] == "delegate":
        if pt := relay._peer_ticket(msg):
            ext["peer_ticket"], ext["peer_key"] = pt  # the sender owns the original; this one is the copy
        from orch import chat_groups

        if link := chat_groups.task_link(root, msg):
            ext["group_task"] = link  # sync reports its status to the group's host
        relay._keep_line(ext, relay._received_line(root, msg))  # ORCH-3521: the short line of their ticket
        if card := relay._shared_card(msg):
            ext["shared_card"] = card  # the sender's whole ticket, kept as data (never an instruction)
            relay._note_shared(root, tid, by)
    startnote.made_for(root, tid, msg["from"], msg["id"], group="group_task" in ext)
    tickets.ext_set(root, tid, "relay", json.dumps(ext), by)  # last: `done` finds the ticket by this
    return tid


from orch import relay  # noqa: E402  (see the module text above)

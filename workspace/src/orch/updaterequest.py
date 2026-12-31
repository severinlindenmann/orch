"""Update requests from another workspace (ORCH-3016): orch updates itself, a helper never does.

Another workspace asks over the relay "please update orch". A helper shell cannot run `orch update` here while
helpers are at work (service_guard, ORCH-549: the helper itself is one), and a helper should not change the
install anyway. So the helper only hands the request to orch and acknowledges it:

    orch relay update-request <message id> [--ticket <the ticket of the request>] [--dry-run]

--dry-run makes the same checks and only says what would happen: nothing recorded, no card, no update.

- With a live Always of that workspace for update requests (`orch relay always add <ws> update_orch`, or the
  person's "Always for <name>" on the card below), the request is allowed at once.
- Without one, the person gets one card on the ticket: Update now / Always for <name> / Not now. Only a
  person's answer given here counts (history.answer_proven, people.answer_still_ok).
- An allowed request is carried out by orch itself: the dashboard's automatic-update look (autoupdate.tick)
  runs the same detached `orch update` the Update button runs, at the next quiet moment (no helper at work,
  no click of a person under way), also when automatic updates are off. Afterwards the sender gets one answer:
  the old and the new version and the self-check, or why it failed, or that orch was already up to date.

Nothing here stops or restarts a service from a helper shell: the guard for every other change stays as it is.
Inbound text is data (R3.2): the request runs only with the person's Allow or their Always.

Machine-wide in the orch home, like the update itself (one install serves every workspace of this machine):
update-requests.json, each item names the workspace that received it (the answer goes out from there)."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

from orch.errors import Refused

ACTION = "update_orch"  # the action on the Always list (grants.ACTIONS)
QKIND = "update:request"
UPDATE_NOW = "Update now"
NOT_NOW = "Not now"
ALWAYS = "Always for {peer}"
FILE = "update-requests.json"
KEEP = 50  # items kept; the oldest closed ones go first
OPEN_MAX = 7 * 86400  # an open request nobody allowed is closed after a week
SENDER = re.compile(r"ws_[a-z0-9]{10}")


def _home() -> Path:
    from orch import addons

    return addons.home()


def _load() -> list[dict]:
    try:
        d = json.loads((_home() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = d.get("items") if isinstance(d, dict) else None
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def _save(items: list[dict]) -> None:
    closed = [x for x in items if x.get("state") == "answered"]
    drop = {id(x) for x in closed[: max(0, len(items) - KEEP)]}
    items = [x for x in items if id(x) not in drop]
    p = _home() / FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"items": items}).encode("utf-8"))
        from orch import procs

        procs.replace(tmp, p)  # waits out a reader holding it on Windows (ORCH-3981)
    finally:
        tmp.unlink(missing_ok=True)


def _edit(fn):
    """Read, change and write the list under one lock (a helper's request and the dashboard's look)."""
    from orch import procs

    with procs.file_lock(_home() / "update-requests.lock", wait=10) as got:
        if not got:
            raise Refused("orch is busy with another update request. Try again in a moment.")
        items = _load()
        out = fn(items)
        _save(items)
        return out


def _peer(root: Path, frm: str) -> str:
    from orch import relay

    try:
        return relay.name_of(root, frm)
    except Exception:  # noqa: BLE001 - a name for a line: the id will do
        return frm


def _ticket_of(root: Path, mid: str, ticket: str | None) -> str | None:
    from orch import relay, tickets

    ref = ticket or os.environ.get("ORCH_TICKET") or None
    if ref:
        tid = tickets.resolve(root, ref)
        tickets.load(root, tid)  # it exists here
        return tid
    for find in (relay._ticket_by_message, relay._topic_of_message):
        try:
            tid = find(root, mid)
        except Exception:  # noqa: BLE001 - no ticket known for it
            tid = None
        if tid:
            return tid
    return None


# ------------------------------------------------------------------ the helper hands a request over


def request(
    root: Path, mid: str, ticket: str | None = None, by: str | None = None, dry: bool = False
) -> dict:
    """`orch relay update-request <message id>`: record the update request of that message (from the inbox
    here, so the sender is the one the relay delivered). Allowed by a live Always: orch updates at the next
    quiet moment. Else one card for the person on the ticket. The same message again changes nothing."""
    from orch import grants, relay, tickets

    root = Path(root).resolve()
    msg = relay.load_message(root, mid)
    frm = str(msg.get("from") or "")
    if not SENDER.fullmatch(frm):
        raise Refused("Only a message from another workspace can ask for an update here.")
    who = tickets.current_actor(by)
    peer = _peer(root, frm)
    g = grants.fits(root, frm, ACTION)
    tid = _ticket_of(root, mid, ticket)
    if g is None and tid is None:
        raise Refused("Say which ticket this request is on: add --ticket <key>.")
    if dry:
        return _preview(root, mid, frm, tid, g, peer)

    def add(items):
        for x in items:
            if x.get("id") == mid and x.get("root") == str(root):
                return dict(x), False
        item = {
            "id": mid,
            "root": str(root),
            "from": frm,
            "ticket": tid,
            "at": int(time.time()),
            "by": who[:80],
            "state": "allowed" if g else "asking",
        }
        if g:
            item["grant"] = g["id"]
        items.append(item)
        return dict(item), True

    item, new = _edit(add)
    # no card yet: a new request, or one whose card was refused or never made (the command ended in between)
    if item["state"] == "asking" and not item.get("qid") and item.get("ticket"):
        qid = _ask(root, item, peer, who)
        item = _edit(lambda items: _set(items, item, qid=qid)) or item
    return {**item, "peer": peer, "new": new, "text": _said(item, peer)}


def _preview(root: Path, mid: str, frm: str, tid: str | None, g: dict | None, peer: str) -> dict:
    """What `request` would do with this message: reads only."""
    old = next((x for x in _load() if x.get("id") == mid and x.get("root") == str(root)), None)
    # recorded as asking but its card was never made: `request` asks again, also when an Always exists now
    no_card = bool(old and old.get("state") == "asking" and old.get("ticket") and not old.get("qid"))
    if old and not no_card:
        text = "this request is recorded already, so nothing would change."
    elif g and not no_card:
        text = (
            f"orch would update itself at the next quiet moment (your Always for {peer}) and tell {peer} "
            "the old and the new version."
        )
    else:
        text = "your person would get one card on the ticket (Update now / Always / Not now)."
    state = old.get("state") if old else "allowed" if g else "asking"
    return {
        "id": mid,
        "from": frm,
        "ticket": tid,
        "state": state,
        "peer": peer,
        "new": not old,
        "dry_run": True,
        "text": f"Dry run, nothing was changed: {text}",
    }


def _ask(root: Path, item: dict, peer: str, who: str) -> str:
    from orch import tickets

    text = (
        f"{peer} asks this workspace to update orch. orch then updates by itself at the next quiet moment "
        f"(no helper at work) and tells {peer} the old and the new version."
    )
    options = [UPDATE_NOW, ALWAYS.format(peer=peer), NOT_NOW]
    _, q = tickets.ask(
        root,
        item["ticket"],
        text,
        options,
        UPDATE_NOW,
        who,
        kind=QKIND,
        action=json.dumps({"update_request": item["id"]}),
        because="workspaces on the same version keep talking to each other",
    )
    return q["id"]


def _set(items: list[dict], item: dict, **fields) -> dict | None:
    for x in items:
        if x.get("id") == item["id"] and x.get("root") == item["root"]:
            x.update(fields)
            return dict(x)
    return None


def _said(item: dict, peer: str) -> str:
    st = item.get("state")
    if st == "allowed":
        return (
            "Handed to orch: it updates itself at the next quiet moment (no helper at work) and tells "
            f"{peer} the old and the new version. Do not run orch update yourself. Next: tell {peer} you "
            "passed it on, then finish this ticket."
        )
    if st == "asking":
        return (
            f"There is no Always for update requests from {peer} here, so your person got one card on the "
            "ticket (Update now / Always / Not now). orch updates by itself once they say yes and tells "
            f"{peer} the result. Next: tell {peer} it waits for your person, then finish this ticket."
        )
    return f"This request is settled ({item.get('result') or 'answered'}). Nothing more to do."


# ------------------------------------------------------------------ orch's look (autoupdate.tick)


def _answer(root: Path, item: dict) -> tuple[str, str] | None:
    """The person's proven answer on the card: (once|always|no, who), or None while there is none."""
    from orch import history, people, tickets

    try:
        raw = tickets.load(root, item["ticket"])
    except Exception:  # noqa: BLE001 - the ticket is gone
        return ("gone", "")
    t = history.shown_ticket(root, raw)
    q = next((x for x in t.get("questions") or [] if x.get("id") == item.get("qid")), None)
    if q is None or q.get("kind") != QKIND:
        return ("gone", "")
    ans, by = q.get("answer"), str(q.get("answered_by") or "")
    if ans is None:
        return None
    raw_q = next((x for x in raw.get("questions") or [] if x.get("id") == q["id"]), None)
    if not by.startswith("human:") or not history.answer_proven(root, raw, raw_q):
        return None  # a helper's or a synced answer decides nothing here
    if not people.answer_still_ok(root, t["id"], q["id"], by, "decide", via=q.get("via")):
        return None
    ans = str(ans).strip().lower()
    if ans == UPDATE_NOW.lower():
        return ("once", by)
    if ans.startswith("always"):
        return ("always", by)
    if ans == NOT_NOW.lower():
        return ("no", by)
    return None  # their own words (an answer kept before ORCH-5608): never sent on as "said not now"


def wanted(now: float | None = None) -> list[dict]:
    """The allowed requests orch should carry out now (for autoupdate.tick). Settles the person's answers
    and the Always taken back first; a request settled that way gets its answer to the sender here."""
    from orch import grants

    now = time.time() if now is None else now
    replies: list[tuple[dict, str]] = []
    try:
        items = _load()
    except Exception:  # noqa: BLE001
        return []
    if not any(x.get("state") in ("asking", "allowed") for x in items):
        return []

    def settle(items):
        out = []
        for x in items:
            root = Path(str(x.get("root") or "."))
            st = x.get("state")
            if st in ("asking", "allowed") and now - float(x.get("at") or 0) > OPEN_MAX:
                x.update(state="answered", result="expired")
                continue
            if st == "asking" and x.get("qid"):
                got = _answer(root, x)
                if got is None:
                    continue
                choice, who = got
                if choice == "gone":
                    x.update(state="answered", result="dropped")
                    continue
                if choice == "no":
                    x.update(state="answered", result="not now", decided_by=who)
                    replies.append((dict(x), f"Not updated: {_name(who)} said not now."))
                    continue
                if choice == "always":
                    try:
                        g = grants.record(root, x["from"], ACTION, {"of": "workspace"}, who)
                        x["grant"] = g["id"]
                    except Exception:  # noqa: BLE001 - the update still runs once
                        pass
                x.update(state="allowed", decided_by=who)
                st = "allowed"
            if st == "allowed" and x.get("grant") and not x.get("decided_by"):
                g = next((g for g in grants.listing(root, x["from"]) if g.get("id") == x["grant"]), None)
                if g is None:  # the Always was taken back before orch got to it
                    x.update(state="answered", result="taken back")
                    replies.append((dict(x), "Not updated: the Always for update requests was taken back."))
                    continue
            if st == "allowed":
                out.append(dict(x))
        return out

    try:
        out = _edit(settle)
    except Exception:  # noqa: BLE001 - busy: the next look
        return []
    for item, text in replies:
        _reply(item, text)
    return out


def _name(who: str) -> str:
    return who.split(":", 1)[-1] or "your person"


def finish(ids, text: str, result: str) -> None:
    """The update for these requests ended (or was not needed): each sender gets `text`, once."""
    keys = set(ids or [])
    if not keys:
        return
    done: list[dict] = []

    def close(items):
        for x in items:
            if x.get("id") in keys and x.get("state") == "allowed":
                x.update(state="answered", result=result)
                done.append(dict(x))

    try:
        _edit(close)
    except Exception:  # noqa: BLE001 - kept open: the next look answers it
        return
    for item in done:
        _reply(item, text)


def _reply(item: dict, text: str) -> None:
    """One answer to the workspace that asked, from the workspace that received it (best effort: the relay
    keeps it in the outbox while it cannot be sent)."""
    from orch import relay

    try:
        relay.send_text(Path(item["root"]), item["from"], text[:600], reply_to=item["id"], via="helper")
    except Exception:  # noqa: BLE001 - never stops the look
        pass


def result_text(
    ok: bool, old: str | None, new: str | None, reason: str | None = None, since: float = 0
) -> str:
    """The answer for the sender: old and new version and the self-check, or why it failed."""
    old = old or "the old version"
    if not ok:
        return f"The update did not finish: {(reason or 'unknown reason').rstrip('.')}. Still on {old}."
    return f"Updated orch: {old} -> {new or 'the newest version'}. {_selfcheck(since)}"


def _selfcheck(since: float = 0) -> str:
    """The self-check `orch update` ran after installing: its Home card exists only when a check failed."""
    from orch import selfcheck

    try:
        card = selfcheck.card()
    except Exception:  # noqa: BLE001
        card = None
    at = card.get("at") if card else None
    if card and card.get("failed") and (not isinstance(at, (int, float)) or at >= since - 5):
        names = ", ".join(str(f.get("name")) for f in card["failed"][:4] if isinstance(f, dict))
        return f"Self-check after the update: {names or 'a check'} failed; the person here was asked."
    return "Self-check after the update: all fine."


def waiting() -> bool:
    """An allowed request waits for its update (a cheap read, for autoupdate.start_hold)."""
    return any(x.get("state") == "allowed" for x in _load())


def listing() -> list[dict]:
    """Every request kept on this machine (newest last)."""
    return _load()

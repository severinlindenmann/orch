"""A ticket's plain fields: edit, release, priority, pins, parent, order, plan, summary, outcome and patch
(ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import json
import re
from pathlib import Path

from orch import history, net
from orch.errors import Refused, SecretInTicket

# ------------------------------------------------------- plain fields (owner, due, note, done_when, summary)


# orch writes these itself
PROTECTED_FIELDS = (
    "title_auto",
    "plan_first",
    "epic",
    "release",
    "human_review",
    "pinned",
    "description",
    "description_by",
    "model",
    "kind",
)


def no_secret(root: Path, body, what: str) -> None:
    """R5.2: text a person or agent writes into a ticket runs the one scanner (secretscan) first; a hit
    refuses with the kind and the field, never the value, and nothing is written."""
    from orch import secretscan

    try:
        secretscan.refuse_if_secret_in(root, body, what, verb="saved")
    except Refused as e:
        hint = app_link_hint(root, body)
        if hint and "could not" not in str(e):
            raise Refused(f"{e} {hint}") from None
        if what != "ticket" or "could not" in str(e):  # a scan that could not run has no key to keep
            raise
        err = SecretInTicket(str(e), KEEP_AS_KEY)
        err.extra = {"code": "secret_in_ticket", "plain": str(e)}
        name = _keep_name(root, body)
        if (
            name
        ):  # the one value can be kept with one click (ORCH-3022): the name it would get, never the value
            err.extra["keep_name"] = name
        raise err from None


def app_link_hint(root: Path, body) -> str:
    """ORCH-6708: where this workspace's own private app link goes, "" when `body` holds none. The link stays
    refused here (R5.2); only chat takes it (ORCH-3593). Names no token. Never fails."""
    try:
        path = net.secrets_dir(root) / "apps" / "view-tokens.json"
        saved = net.read_json(path, {}) if path.is_file() else {}
        text = json.dumps(body, default=str)
        if not any(isinstance(v, str) and len(v) >= 16 and v in text for v in saved.values()):
            return ""
    except Exception:  # noqa: BLE001 - the advice is extra; the refusal stands without it
        return ""
    return (
        "For this workspace's own app link with ?token=: send the whole link with "
        'orch chat reply --ticket <ticket> "<link>", and record the address here without ?token=.'
    )


def _keep_name(root: Path, body) -> str | None:
    """The name Keep it as a key offers for this ticket text (keepkey.pick_name), or None. Never fails."""
    from orch import keepkey

    try:
        texts = {k: v for k, v in body.items() if isinstance(v, str)} if isinstance(body, dict) else {}
        return keepkey.pick_name(root, texts)
    except Exception:  # noqa: BLE001 - the offer is extra; the refusal stands without it
        return None


KEEP_AS_KEY = (
    "To give a helper a password or token, keep it as a key: save the ticket without it, then run "
    "orch secret add <name> --type token --ticket <ticket> and write [key <name>] in the note."
)


def clean_field(key: str, value):
    """Validate a plain field (None or empty clears it); returns the value to store."""
    if key in PROTECTED_FIELDS:
        raise Refused(f"{key} is written by orch itself (orch ticket title), not set like a field.")
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise Refused(f"{key} must be text.")
    v = value if key in ("note", "done_when") else value.strip()
    if key == "owner" and len(v) > 64:
        raise Refused("An owner is at most 64 characters.")
    if key == "note" and len(v) > 2000:
        raise Refused(
            f"A note is at most 2000 characters; this one has {len(v)}. Nothing was changed. "
            "Shorten it, or keep the full text as a file on the ticket: "
            "orch ticket attach <ticket> --name note.md < note.md"
        )
    if key == "done_when" and len(v) > 2000:
        raise Refused(
            f"The done criteria are at most 2000 characters; these have {len(v)}. Nothing was changed. "
            "Shorten them to one plain line and keep the details in the note."
        )
    if key == "summary" and len(v) > 200:
        raise Refused(
            f"A summary is at most 200 characters; this one has {len(v)}. Nothing was changed. "
            "Shorten it to one or two plain sentences; put the details in a step note "
            '(orch check note <ticket> <step> "<details>") or a file on the ticket.',
            hint='orch ticket summary <ticket> "<one or two plain sentences>"',
        )
    if key == "due":
        v = tickets.clean_due(v)
    return v


def _set_field(ticket: dict, key: str, value) -> None:
    v = clean_field(key, value)
    if v is None:
        ticket.pop(key, None)
    else:
        ticket[key] = v


def _edit_snip(value, limit: int = 200) -> str:
    """The old or new text of an edited field in one short line for the Activity (ORCH-185)."""
    text = " ".join(str(value or "").split())
    if not text:
        return "(empty)"
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def edit(
    root: Path,
    tid: str,
    title: str | None,
    by: str,
    fields: dict | None = None,
    if_revision: int | None = None,
) -> dict:
    """Rename and/or set owner, due, note, done_when (`fields`)."""
    if title is not None:
        title = title.strip()
        if not title or len(title) > 200:
            raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    fields = fields or {}
    for k, v in fields.items():
        clean_field(k, v)
    no_secret(
        root,
        {"title": title, **{k: v for k, v in fields.items() if isinstance(v, str)}},
        "ticket",
    )

    def op(ticket):
        if title is not None:
            before = ticket.get("title")
            if title != before:
                ticket.pop("title_auto", None)  # a person's (or anyone's) own title is final
            ticket["title"] = title
            # ORCH-240: the Activity shows what the title was and is now
            line = "Title changed"
            if title != before:
                line += f" (was: {_edit_snip(before)} | now: {_edit_snip(title)})"
            tickets.add_history(ticket, by, line)
        was = {k: ticket.get(k) for k in fields}
        for k, v in fields.items():
            _set_field(ticket, k, v)
        if fields:
            text = "Edited " + ", ".join(sorted(fields))
            # ORCH-240: owner and due keep their old and new value too
            if len(fields) == 1 and next(iter(fields)) in ("note", "done_when", "owner", "due"):
                k = next(iter(fields))
                text += f" (was: {_edit_snip(was[k])} | now: {_edit_snip(ticket.get(k))})"  # ORCH-185
            tickets.add_history(ticket, by, text)

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


def set_release(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-37: mark a ticket as a release (the epics and tickets that ship together sit under it, put there
    with set_parent) or take the mark off. Its sub-tickets stay where they are either way."""
    me = tickets.load(root, tid)
    if bool(me.get("release")) == on:
        return me  # nothing changes: no write, no history line

    def op(ticket):
        if on:
            ticket["release"] = True
        else:
            ticket.pop("release", None)
        tickets.add_history(ticket, by, "Marked as a release" if on else "No longer a release")

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


def human_review(ticket: dict) -> bool:
    """ORCH-424: the Human review needed switch. On unless a person turned it off (the field is False only
    then), so a ticket made before the switch existed counts as on. While it is on, the Auto Reviewer and Away
    mode leave the ticket alone (ownerpick.refuse_auto; owner 18 Nov). The plain Reviewer ignores it."""
    return ticket.get("human_review") is not False


HUMAN_REVIEW_ON = "I review the result: on"
HUMAN_REVIEW_OFF = "I review the result: off"


def set_human_review(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-424: turn the Human review needed switch on or off. Who may turn it off is checked by the caller
    (only a person: `orch ticket edit --human-review no`, the dashboard, a paired phone)."""
    me = tickets.load(root, tid)
    if human_review(me) == on and history.review_off_here(root, me) != on:
        return me  # nothing changes, also not whether it was said here: no write, no history line

    def op(ticket):
        if on:
            ticket.pop("human_review", None)
        else:
            ticket["human_review"] = False
            history.created("review_off", ticket)  # ORCH-5835: turned off on this computer
        tickets.add_history(ticket, by, HUMAN_REVIEW_ON if on else HUMAN_REVIEW_OFF)

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PRIORITIES = ("high", "normal", "low")  # ORCH-813: the order waiting tickets start in (then the oldest first)


def priority(ticket: dict) -> str:
    """ORCH-813: the ticket's priority, high, normal or low. No field means normal (older tickets too)."""
    p = ticket.get("priority")
    return p if p in tickets.PRIORITIES else "normal"


def set_priority(root: Path, tid: str, value: str, by: str, if_revision: int | None = None) -> dict:
    """ORCH-813: set the ticket's priority. Higher priority tickets start first when helpers wait for a free
    slot (runs_live.waiting_line). Normal is stored as no field."""
    if value not in tickets.PRIORITIES:
        raise Refused("The priority is high, normal or low.")
    me = tickets.load(root, tid)
    if priority(me) == value and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if priority(ticket) == value:
            return
        if value == "normal":
            ticket.pop("priority", None)
        else:
            ticket["priority"] = value
        tickets.add_history(ticket, by, f"Priority: {value}")

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


KEPT_OPEN_ON = "Kept open"
KEPT_OPEN_OFF = "No longer kept open"


def kept_open(ticket: dict) -> bool:
    """ORCH-2581: a ticket that stays open for good (a role kept by hand). The Tickets page shows it under
    Ongoing, beside the repeating tickets, not among the work. No field means off."""
    return ticket.get("kept_open") is True


def set_kept_open(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-2581: mark a ticket as kept open, or take the mark off. Off is stored as no field."""
    me = tickets.load(root, tid)
    if kept_open(me) == on and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if kept_open(ticket) == on:
            return
        if on:
            ticket["kept_open"] = True
        else:
            ticket.pop("kept_open", None)
        tickets.add_history(ticket, by, KEPT_OPEN_ON if on else KEPT_OPEN_OFF)

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PINNED_ON = "Pinned"
PINNED_OFF = "Unpinned"


def pinned(ticket: dict) -> bool:
    """ORCH-6227: a ticket the person follows. It is listed with the pinned ones until it is unpinned, also
    after it is closed. A pin never changes how the ticket runs or who accepts its result. No field = off."""
    return ticket.get("pinned") is True


def set_pinned(root: Path, tid: str, on: bool, by: str, if_revision: int | None = None) -> dict:
    """ORCH-6227: pin a ticket or unpin it, whatever its status. Off is stored as no field."""
    me = tickets.load(root, tid)
    if pinned(me) == on and (if_revision is None or me.get("revision") == if_revision):
        return me  # nothing changes: no write, no history line (a stale revision is still refused below)

    def op(ticket):
        if pinned(ticket) == on:
            return
        if on:
            ticket["pinned"] = True
        else:
            ticket.pop("pinned", None)
        tickets.add_history(ticket, by, PINNED_ON if on else PINNED_OFF)

    return tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]


PARENT_DEPTH = 50  # a parent chain longer than this is broken data: never followed further


def set_parent(root: Path, tid: str, parent: str | None, by: str, if_revision: int | None = None) -> dict:
    """ORCH-156: put a ticket that already exists under another one (an epic, a release) or take it out
    (`parent` None or empty). Refused: itself, a ticket that does not exist, or one of its own sub-tickets
    (a loop). One history line on the ticket and one on each parent it joins or leaves. One move at a time
    in the workspace: two at once (A under B, B under A) each passed the loop check (ORCH-3725)."""
    with tickets.locked(root, "parents", wait=15.0):
        return _set_parent(root, tid, parent, by, if_revision)


def _set_parent(root: Path, tid: str, parent: str | None, by: str, if_revision: int | None) -> dict:
    me = tickets.load(root, tid)
    new = None
    if isinstance(parent, str) and parent.strip():
        if parent.strip() in (me["id"], me.get("key")):
            raise Refused("A ticket cannot be part of itself.")
        new = tickets.load(root, parent.strip())
        by_id = {t["id"]: t for t in tickets.list_all(root)}
        seen, cur = set(), new
        while cur is not None and cur["id"] not in seen and len(seen) < PARENT_DEPTH:
            if cur["id"] == me["id"]:
                raise Refused(
                    f"{tickets._parent_words(new)} is inside this ticket already, "
                    "so it cannot hold this ticket."
                )
            seen.add(cur["id"])
            cur = by_id.get(str(cur.get("parent") or ""))
    old_id = me.get("parent")
    if (new["id"] if new else None) == (old_id or None):
        return me  # nothing changes: no write, no history line
    join = None
    if new is not None:  # ORCH-4222: a sub-ticket is always in its parent's space
        from orch import spaces

        join = spaces.check_new_parent(me, new)
    try:
        old = tickets.load(root, old_id) if old_id else None
    except (Refused, OSError, ValueError):
        old = None  # a parent that is gone: taking the ticket out still works

    def op(ticket):
        if new is None:
            ticket.pop("parent", None)
            tickets.add_history(
                ticket, by, "Taken out of " + (tickets._parent_words(old) if old else str(old_id))
            )
        else:
            ticket["parent"] = new["id"]
            tickets.add_history(ticket, by, "Put under " + tickets._parent_words(new))

    t = tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]
    if join:  # it joins the parent's space, with its own sub-tickets
        from orch import spaces

        sp_words = spaces.join_words(root, join)
        for kid in spaces.family_ids(root, tid):
            spaces.set_space_of(root, kid, join, by, f"Added to the space {sp_words} with its parent")
        t = tickets.load(root, tid)
    me_words = tickets._parent_words(t)
    for other, words in ((old, f"{me_words} moved out"), (new, f"{me_words} added")):
        if other is None:
            continue
        try:  # the parent's line is a courtesy: the ticket itself is already saved
            tickets.apply_op(root, other["id"], lambda p, w=words: tickets.add_history(p, by, w), by=by)
        except (Refused, OSError, ValueError):
            pass
    if old is not None:  # ORCH-5011: its last open sub-ticket left: an epic that waited for them goes on
        tickets.kids_finished(root, old["id"])
    return t


LANE_RE = re.compile(r"^[a-z][a-z_]{0,23}$")
MAX_ORDER = 500


def set_lane_order(root: Path, lane: str, ids: list[str], by: str) -> list[dict]:
    """ORCH-156: the order of the tickets inside one board lane (To do, Backlog ...), first to last. Each
    listed ticket keeps {lane, n}; the board uses it only while the ticket is still in that lane, so a ticket
    that moves on needs no clean-up. Only tickets whose place changed are written (no history line: the order
    is how the board shows them, not news about the work). Returns the tickets that changed."""
    if not isinstance(lane, str) or not LANE_RE.match(lane):
        raise Refused("A lane is a short name such as todo or backlog.")
    if not ids:
        raise Refused("Name the tickets of the lane, first to last.")
    if len(ids) > MAX_ORDER:
        raise Refused(f"At most {MAX_ORDER} tickets can be put in order at once.")
    if len(set(ids)) != len(ids):
        raise Refused("A ticket is named twice; name each ticket once.")
    # every ticket exists before any write
    now_at = [tickets.load(root, tid).get("lane_order") for tid in ids]
    changed = []
    for n, (tid, was) in enumerate(zip(ids, now_at, strict=True), start=1):
        want = {"lane": lane, "n": n}
        if was != want:
            changed.append(
                tickets.apply_op(root, tid, lambda t, w=want: t.__setitem__("lane_order", w), by=by)[0]
            )
    return changed


def set_plan(root: Path, tid: str, goal: str, not_included: str | None, by: str) -> dict:
    """The agent's goal and 'Not included' of a plan, in its own field (never the person's note)."""
    goal = goal.strip()
    ni = (not_included or "").strip()
    if not goal or len(goal) > 500 or len(ni) > 500:
        raise Refused("The goal needs 1 to 500 characters, 'Not included' at most 500.")
    no_secret(root, {"goal": goal, "not included": ni}, "plan")  # R5.2

    def op(ticket):
        ticket["plan"] = {"goal": goal, **({"not_included": ni} if ni else {}), "by": by[:100]}
        tickets.add_history(ticket, by, "Plan written")

    return tickets.apply_op(root, tid, op, by=by)[0]


def set_summary(root: Path, tid: str, text: str, by: str) -> dict:
    """No history line: it would double the history on every run. An empty text is refused (ORCH-4802): an
    empty shell variable would replace the handover with nothing and no history keeps the old one. A page
    clears a summary through `edit`."""
    if not str(text or "").strip():
        raise Refused(
            "The summary is empty, so the one on the ticket stays. Write what was done and what is left: "
            f'orch ticket summary {tid} "<what was done and what is left>"'
        )
    clean_field("summary", text)
    no_secret(root, {"summary": text}, "summary")
    from orch import copyfiles

    copyfiles.gather(root, tid)  # ORCH-4726: files made in a working copy show on the ticket

    def op(t):
        _set_field(t, "summary", text)
        tickets.note_results(root, t, tickets._result_by(by))

    return tickets.apply_op(root, tid, op, by=by)[0]


# Short plain-text fields on a ticket (outcome parts); the schema maxLength matches.
TEXT_FIELD_MAX = 300
OUTCOME_KEYS = ("changed", "why", "not_included")


def set_outcome(root: Path, tid: str, by: str, **parts) -> dict:
    """What changed and why (outcome). Given parts replace theirs, empty clears one. No history line."""
    clean = {}
    for k, v in parts.items():
        if k not in OUTCOME_KEYS:
            raise Refused(f"An outcome has only: {', '.join(OUTCOME_KEYS)}.")
        if v is None:
            continue
        if not isinstance(v, str):
            raise Refused(f"{k} must be text.")
        v = v.strip()
        if len(v) > TEXT_FIELD_MAX:
            raise Refused(f"'{k}' is at most {TEXT_FIELD_MAX} characters.")
        clean[k] = v
    if not clean:
        raise Refused("Say what to record: --changed, --why or --not-included.")
    no_secret(root, clean, "outcome")

    def op(ticket):
        out = dict(ticket.get("outcome") or {})
        for k, v in clean.items():
            if v:
                out[k] = v
            else:
                out.pop(k, None)
        if out:
            ticket["outcome"] = out
        else:
            ticket.pop("outcome", None)

    return tickets.apply_op(root, tid, op, by=by)[0]


def patch(root: Path, tid: str, if_revision: int, data: str, by: str, *, person: bool = False) -> dict:
    """Atomic change of several fields; refused (exit 2 + current values) when `revision` changed."""
    try:
        obj = json.loads(data)
    except ValueError:
        raise Refused('A patch is a JSON object, e.g. \'{"title": "New"}\'.') from None
    if not isinstance(obj, dict) or not obj:
        raise Refused("A patch is a JSON object with at least one field.")
    if "status" in obj:
        from orch import chat

        if chat.is_helper(root):
            raise Refused("The Chat helper does not change a ticket's status.")
    bad = sorted(set(obj) - set(tickets.PATCH_FIELDS))
    if bad:
        raise Refused(f"A patch can change only: {', '.join(tickets.PATCH_FIELDS)} (not {bad[0]}).")
    if "title" in obj:
        t = obj["title"]
        if not isinstance(t, str) or not t.strip() or len(t.strip()) > 200:
            raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    for k in ("owner", "due", "note", "done_when", "summary"):
        if k in obj:
            clean_field(k, obj[k])
    texts = {
        k: obj[k] for k in ("title", "owner", "note", "done_when", "summary") if isinstance(obj.get(k), str)
    }
    if texts:  # R5.2: the same texts `orch ticket edit` scans; a patch of the status alone scans nothing
        no_secret(root, texts, "ticket")
    tickets._no_secret_in_wait(root, obj.get("waiting_on"))  # as given: its shape is checked just below
    w = obj.get("waiting_on")
    if "waiting_on" in obj and w is not None:
        if not isinstance(w, dict) or set(w) - {"kind", "until", "ref"}:
            raise Refused("waiting_on is {kind, until} or {kind, ref}, or null.")
        w = tickets.waiting_value(str(w.get("kind")), w.get("ref"), w.get("until"))
        if w["kind"] == "ticket":
            try:  # a ticket that is not known here is taken, as before (the watcher asks about it later)
                itself = tickets.resolve(root, w["ref"]) == tickets.load(root, tid)["id"]
            except Refused:
                itself = False
            if itself:  # ORCH-5120: as `orch wait` refuses it (startwhen.check): nothing would ever wake it
                raise Refused("A ticket cannot wait on itself. Pick the other ticket it should start after.")
    if obj.get("superseded_by") and obj.get("status", "dropped") != "dropped":
        raise Refused("superseded_by goes with the status dropped (Won't do).")
    other = tickets.superseded_value(root, tid, obj.get("superseded_by")) if "superseded_by" in obj else None

    def op(ticket):
        if other and "status" not in obj and ticket["status"] != "dropped":
            raise Refused("superseded_by goes with the status dropped (Won't do).")
        if "title" in obj:
            if obj["title"].strip() != ticket.get("title"):
                ticket.pop("title_auto", None)
            ticket["title"] = obj["title"].strip()
        status = obj.get("status", ticket["status"])
        if status not in tickets.STATUSES:
            raise Refused(
                f"Status must be one of: {', '.join(tickets.STATUSES)}. Pick one of them and try again."
            )
        actor = by
        if "status" in obj:
            status, actor = tickets.finish_status(root, ticket, status, by, person)
            if status in ("open", "ready") and not actor.startswith("agent:"):
                ticket.pop("started", None)
        for k in ("owner", "due", "note", "done_when", "summary"):
            if k in obj:
                _set_field(ticket, k, obj[k])
        if "waiting_on" in obj:
            if w is not None and status != "waiting":
                # ORCH-5120: it was dropped in silence two lines below, and the patch still said "changed"
                raise Refused(
                    'waiting_on goes with the status waiting: add "status": "waiting" to the patch.'
                )
            ticket["waiting_on"] = w
            history.created("waits", w)  # ORCH-5175: set on this computer (None is not recorded)
        if status != "waiting":
            ticket["waiting_on"] = None
        if status in ("open", "ready"):  # ORCH-4656: moved out of waiting by hand: no wait comes back
            ticket.pop("waits", None)
        tickets._keep_superseded(ticket, status, other, "superseded_by" in obj)
        old, ticket["status"] = ticket["status"], status
        if "status" in obj:
            history.created("status", ticket)  # ORCH-5298: set on this computer
        note = f" (status {old} -> {status})" if old != status else ""
        tickets.add_history(ticket, actor, "Patched " + ", ".join(sorted(obj)) + note)
        if status == "done" and old != "done":
            tickets._note_agent_finish(ticket, actor)
        if status in ("review", "done") and old not in ("review", "done"):
            moved["finished"] = True

    moved: dict = {}
    t = tickets.apply_op(root, tid, op, if_revision=if_revision, by=by)[0]
    if moved:  # as set_status does: the space's lead hears of a finish, however it was made
        tickets.space_report(root, t, "finished")
    return t


from orch import tickets  # noqa: E402  (see the module text above)

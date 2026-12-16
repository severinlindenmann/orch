"""What the person's phone is told about, and when (ORCH-4150, Settings > Notifications).

Each kind of warning the phone gets has a switch (config.NOTIFY_KINDS, all on by default): questions that
wait for the person, budget nearly used (the Usage add-on's own warnings) and logins that run out. A
switched-off kind is never sent. During quiet hours (config.quiet_hours, this computer's time, off by default)
nothing is sent, except a login that runs out today; what was held is counted here, and the first pass after
quiet hours sends ONE summary text instead of the held warnings. The senders (phone_alerts, phone_needs) ask
`gate` before each send.

Questions (owner, ORCH-4150 q4) stay off the phone until later: while their switch is off or in quiet hours
a new question is not sent (`hold_question`; cards wait in phone_view.sync_cards by themselves), and once
allowed again every held question that is still open goes out as itself, so they are not in the summary.

Held: .orch/secrets/notify-held.json, {"kinds": {kind: n}, "since": time, "questions": [[ticket, question]]}.
`sync` runs on every relay inbox pull (relay.sync_phone_views), after the senders.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from orch import config, net

SEND, SKIP, HOLD = "send", "skip", "hold"
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_WORDS = {
    "budget": ("budget warning", "budget warnings"),
    "logins": ("login warning", "login warnings"),
    "other": ("other warning", "other warnings"),
}


def in_quiet(root: Path, now: datetime | None = None) -> bool:
    """True while quiet hours are on and the computer's clock is inside them (a span past midnight wraps)."""
    q = config.quiet_hours(root)
    if q is None:
        return False
    t = (now or datetime.now(UTC)).astimezone()  # this computer's time
    m = t.hour * 60 + t.minute
    a, b = q
    return a <= m < b if a < b else (m >= a or m < b)


def gate(root: Path, kind: str, now: datetime | None = None, urgent: bool = False) -> str:
    """SEND, SKIP (its switch is off: never sent) or HOLD (quiet hours: counted for the summary).
    `urgent` (a login that runs out today) is sent in quiet hours too. `kind` "other" (another add-on's
    warning) has no switch but is held in quiet hours."""
    if kind in config.NOTIFY_KINDS and not config.notify_on(root, kind):
        return SKIP
    if not urgent and in_quiet(root, now):
        return HOLD
    return SEND


def _path(root: Path) -> Path:
    return net.secrets_dir(root) / "notify-held.json"


def _held(root: Path) -> dict:
    doc = net.read_json(_path(root), {})
    if not isinstance(doc, dict) or not isinstance(doc.get("kinds"), dict):
        return {"kinds": {}}
    return doc


def hold(root: Path, kind: str, now: datetime | None = None) -> None:
    """Count one held warning of `kind` for the summary after quiet hours."""
    doc = _held(root)
    kinds = doc["kinds"]
    kinds[kind] = int(kinds.get(kind) or 0) + 1
    doc.setdefault("since", (now or datetime.now(UTC)).strftime(_TIME))
    net.write_json(_path(root), doc, private=True)


def questions_allowed(root: Path, now: datetime | None = None) -> bool:
    return gate(root, "questions", now) == SEND


def hold_question(root: Path, ticket: str, question: str) -> None:
    """A question not sent now (its switch is off or quiet hours): `sync` sends it once allowed again."""
    doc = _held(root)
    held = [x for x in doc.get("questions") or [] if isinstance(x, list) and len(x) == 2]
    if [ticket, question] not in held:
        held.append([ticket, question])
    doc["questions"] = held
    net.write_json(_path(root), doc, private=True)


def _send_questions(root: Path, doc: dict) -> None:
    """Every held question still open goes to the phones as itself (relay.send_question)."""
    from orch import relay, tickets

    for tid, qid in [x for x in doc.get("questions") or [] if isinstance(x, list) and len(x) == 2]:
        try:
            t = tickets.load(root, str(tid))
            q = next(x for x in t["questions"] if x.get("id") == qid)
            if q.get("answer") is None and not isinstance(q.get("card"), dict):  # a card goes by sync_cards
                relay.send_question(root, t, q)
        except Exception as exc:  # noqa: BLE001  gone or refused: logged, not tried again
            relay.log_send_failure(root, f"held question {tid}:{qid} not sent", exc)
    doc.pop("questions", None)


def summary_text(kinds: dict) -> str:
    """ "While it was quiet: 2 questions wait for you, 1 budget warning. Open orch to see them." """
    parts = []
    for k in ("budget", "logins", "other"):  # held questions arrive as themselves
        n = int(kinds.get(k) or 0)
        if n > 0:
            one, many = _WORDS[k]
            parts.append(f"{n} {one if n == 1 else many}")
    return f"While it was quiet: {', '.join(parts)}. Open orch to see them." if parts else ""


def sync(root: Path, now: datetime | None = None) -> str | None:
    """After quiet hours: send the one summary of what was held, then forget the counts. Returns the
    message id. Nothing while still quiet, while nothing was held, or while the relay is off or no phone is
    paired (the counts then stay for the next pass)."""
    if in_quiet(root, now):
        return None
    doc = _held(root)
    from orch import addons, phone_view, relay  # relay calls this: keep it lazy

    if "relay" not in addons.active(root) or not phone_view._paired(root):
        return None
    if doc.get("questions") and questions_allowed(root, now):
        _send_questions(root, doc)
        net.write_json(_path(root), doc, private=True)
    text = summary_text(doc["kinds"])
    if not text:
        if not doc.get("questions"):
            _path(root).unlink(missing_ok=True)
        return None
    now = now or datetime.now(UTC)
    mid = doc.get("id") or relay.new_id()
    doc["id"] = mid
    net.write_json(_path(root), doc, private=True)  # fixed before the send: a retry is the same message
    try:
        relay.scan_outgoing(root, {"text": text})
        relay._message(root, "phones", "text", {"text": text}, mid=mid, created_at=now.strftime(_TIME))
    except Exception as exc:  # noqa: BLE001  logged; the counts stay, the next pass tries the same message
        relay.log_send_failure(root, f"quiet hours summary {mid} failed", exc)
        return None
    rest = {"kinds": {}, "questions": doc["questions"]} if doc.get("questions") else None
    if rest:
        net.write_json(_path(root), rest, private=True)
    else:
        _path(root).unlink(missing_ok=True)
    return mid

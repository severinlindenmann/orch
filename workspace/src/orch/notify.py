"""What the person's phone is told about, and when (ORCH-4150, Settings > Notifications).

Each kind of warning the phone gets has a switch (config.NOTIFY_KINDS, all on by default): questions that
wait for the person, budget nearly used (the Usage add-on's own warnings) and logins that run out. A
switched-off kind is never sent. During quiet hours (config.quiet_hours, this computer's time, off by default)
nothing is sent, except a login that runs out today; what was held is counted here, and the first pass after
quiet hours sends ONE summary text instead of the held warnings. The senders (phone_alerts, phone_needs) ask
`may_send` before each send.

Questions (owner, ORCH-4150 q4) stay off the phone until later: while their switch is off or in quiet hours
a new question is not sent (`hold_question`; cards wait in phone_view.sync_cards and review questions in
phone_view.sync_reviews by themselves, stuck tickets in phone_stuck.sync in quiet hours), and once
allowed again every held question that is still open goes out as itself, so they are not in the summary.

Held: .orch/secrets/notify-held.json, {"kinds": {kind: n}, "since": time, "questions": [[ticket, question]]}.
`sync` runs on every relay inbox pull (relay.sync_phone_views), after the senders.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from pathlib import Path

from orch import config, net, statefile
from orch.errors import Refused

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


def may_send(root: Path, kind: str, now: datetime | None = None, urgent: bool = False) -> str:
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
    doc = doc if isinstance(doc, dict) else {}
    if not isinstance(doc.get("kinds"), dict):
        doc["kinds"] = {}
    doc["questions"] = [x for x in doc.get("questions") or [] if isinstance(x, list) and len(x) == 2]
    return doc


@contextlib.contextmanager
def _changing(root: Path):
    """The held file under its lock (`orch ask` and the relay pull may change it at once): read, change, then
    saved, or removed when nothing is held any more."""
    with statefile.locked(root / ".orch" / "run" / "notify.lock", wait=10.0, stale_after=60.0):
        doc = _held(root)
        yield doc
        if any(int(v or 0) > 0 for v in doc["kinds"].values()) or doc["questions"]:
            net.write_json(_path(root), doc, private=True)
        else:
            _path(root).unlink(missing_ok=True)


def hold(root: Path, kind: str, now: datetime | None = None) -> None:
    """Count one held warning of `kind` for the summary after quiet hours."""
    with _changing(root) as doc:
        doc["kinds"][kind] = int(doc["kinds"].get(kind) or 0) + 1
        doc.setdefault("since", (now or datetime.now(UTC)).strftime(_TIME))


def questions_allowed(root: Path, now: datetime | None = None) -> bool:
    return may_send(root, "questions", now) == SEND


def hold_question(root: Path, ticket: str, question: str) -> None:
    """A question not sent now (its switch is off or quiet hours): `sync` sends it once allowed again."""
    with _changing(root) as doc:
        if [ticket, question] not in doc["questions"]:
            doc["questions"].append([ticket, question])


def _send_questions(root: Path, held: list) -> list:
    """Every held question still open goes to the phones as itself (relay.send_question). Returns the entries
    that are done (sent, answered, a card, or gone); one whose send failed stays for the next pass."""
    from orch import relay, tickets

    done = []
    for tid, qid in held:
        try:
            t = tickets.load(root, str(tid))
            q = next((x for x in t["questions"] if x.get("id") == qid), None)
        except (Refused, OSError, ValueError, KeyError):
            done.append([tid, qid])  # the ticket is gone
            continue
        if q is None or q.get("answer") is not None or isinstance(q.get("card"), dict):
            done.append([tid, qid])  # answered, gone, or a card (sync_cards sends those)
            continue
        try:
            # sent False = it waits in the outbox, which sends it once the relay takes posts again: done
            # here too, or every pass queues one more copy of the question (ORCH-5067, R3.1)
            relay.send_question(root, t, q)
            done.append([tid, qid])
        except Exception as exc:  # noqa: BLE001  logged; kept, the next pass tries again
            relay.log_send_failure(root, f"held question {tid}:{qid} not sent yet", exc)
    return done


def summary_text(kinds: dict) -> str:
    """ "While it was quiet: 2 budget warnings, 1 login warning. Open orch to see them." """
    parts = []
    for k in ("budget", "logins", "other"):  # held questions arrive as themselves
        n = int(kinds.get(k) or 0)
        if n > 0:
            one, many = _WORDS[k]
            parts.append(f"{n} {one if n == 1 else many}")
    return f"While it was quiet: {', '.join(parts)}. Open orch to see them." if parts else ""


def sync(root: Path, now: datetime | None = None) -> str | None:
    """After quiet hours: send the held questions that are still open, then ONE summary of the held warnings.
    Returns the summary's message id. Nothing while still quiet, or while the relay is off or no phone is
    paired (what is held then stays for the next pass)."""
    if in_quiet(root, now):
        return None
    if not _path(root).exists():
        return None
    from orch import addons, phone_view, relay  # relay calls this: keep it lazy

    if "relay" not in addons.active(root) or not phone_view._paired(root):
        return None
    held = _held(root)
    if held["questions"] and questions_allowed(root, now):
        done = _send_questions(root, held["questions"])
        with _changing(root) as doc:
            doc["questions"] = [x for x in doc["questions"] if x not in done]
    kinds = {k: int(v or 0) for k, v in held["kinds"].items() if int(v or 0) > 0}
    text = summary_text(kinds)
    if not text:
        return None
    now = now or datetime.now(UTC)
    with _changing(root) as doc:  # one message id per text: a retry of the same text is the same message
        if doc.get("text") != text or not doc.get("id"):
            doc["id"], doc["text"] = relay.new_id(), text
        mid = doc["id"]
    try:
        relay.scan_outgoing(root, {"text": text})
        relay._message(root, "phones", "text", {"text": text}, mid=mid, created_at=now.strftime(_TIME))
    except Exception as exc:  # noqa: BLE001  logged; the counts stay, the next pass tries again
        relay.log_send_failure(root, f"quiet hours summary {mid} failed", exc)
        return None
    with _changing(root) as doc:  # what was counted after this read stays for the next summary
        for k, n in kinds.items():
            doc["kinds"][k] = max(0, int(doc["kinds"].get(k) or 0) - n)
        doc["kinds"] = {k: v for k, v in doc["kinds"].items() if v > 0}
        for k in ("id", "text", "since"):
            doc.pop(k, None)
    return mid

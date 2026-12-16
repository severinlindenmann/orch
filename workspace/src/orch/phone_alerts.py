"""The phone warns when a tool login, connection or key a helper needs runs out soon or stopped (ORCH-47).

The same warning as dashboard Home, as one text to `phones` per change (contracts/tool-alert.md,
vectors/tool-alert-v1.json). It is built from the last check (`orch logins`, health.py) and carries only the
tool's name, its state, the end date and the display keys of the tickets whose helpers it stops: never a
secret, an account, a command or a ticket title.

Sent only while the relay add-on is on and a phone is paired with this workspace; otherwise nothing is sent
and nothing is remembered. What was sent: .orch/secrets/tool-alerts.json, {name: {state, ends_at, id, at}}.
`sync` runs on every relay inbox pull (relay.sync_phone_views) and never runs a check itself.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from orch import health, net, notify

FRESH = timedelta(hours=1)  # an older check is not sent: the warning could be out of date
WARN = ("soon", "renew", "unreachable")
KINDS = ("login", "connection", "key")
STOPS_MAX = 20
LABEL_MAX = 60
TEXT_MAX = 500
_KEY = re.compile(r"[A-Z0-9]{2,4}-[1-9][0-9]{0,8}")
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
# an e-mail address or a host name inside a label (a self-written check label could carry one to the phone)
_PRIVATE = re.compile(
    r"\S+@\S+|(?:https?://)?(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?::\d+)?(?:/\S*)?|\b\d{1,3}(?:\.\d{1,3}){3}\b",
    re.I,
)
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def _line(text: str, n: int) -> str:
    """One plain line: control, line-break, zero-width and bidi characters become spaces, then cut to n."""
    t = re.sub(r"[\x00-\x1f\x7f-\x9f؜​-‏  ‪-‮⁠-⁤⁦-⁩﻿]", " ", text)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def label(item: dict) -> str:
    """The tool's name as dashboard Home says it (helpers.js needName): "GitHub login", "Payments key"."""
    kind = item.get("kind") if item.get("kind") in KINDS else "login"
    base = _line(
        _PRIVATE.sub(" ", _line(str(item.get("label") or ""), 200)), LABEL_MAX
    )  # no address or host name
    base = base or _line(str(item.get("name") or ""), LABEL_MAX)
    low = base.lower()
    name = base if low == kind or low.endswith(" " + kind) else f"{base} {kind}".strip()
    return _line(name, LABEL_MAX)


def _when(ends_at: str, tz: tzinfo | None) -> str:
    """ "Friday 20 November at 21:24" in the computer's local time (tz None) or the given one."""
    d = datetime.strptime(ends_at, _TIME).replace(tzinfo=UTC).astimezone(tz)
    return f"{_DAYS[d.weekday()]} {d.day} {_MONTHS[d.month - 1]} at {d:%H:%M}"


def _tickets(n: int) -> str:
    return f"{n} ticket" if n == 1 else f"{n} tickets"


def alert(item: dict) -> dict | None:
    """body.tool_alert for one health item, or None when it is not one (unknown state, bad name)."""
    name, state = str(item.get("name") or ""), item.get("state")
    if not _NAME.fullmatch(name) or state not in (*WARN, "works"):
        return None
    ends = item.get("ends_at")
    try:
        ends = datetime.strptime(ends, _TIME).strftime(_TIME) if ends else None
    except (TypeError, ValueError):
        ends = None
    keys: list[str] = []
    if state != "works":
        for t in item.get("stops") or []:
            k = t.get("key") if isinstance(t, dict) else None
            if isinstance(k, str) and _KEY.fullmatch(k) and k not in keys:
                keys.append(k)
    return {
        "name": name,
        "label": label(item),
        "kind": item.get("kind") if item.get("kind") in KINDS else "login",
        "state": state,
        "ends_at": ends,
        "stops": keys[:STOPS_MAX],
        "no_new_work": bool(item.get("chosen")) and state == "renew",
    }


def known(root: Path, items: list) -> list[dict]:
    """The rows of the last check, limited to the checks this workspace really has, with the label and kind
    taken from those checks (never from the saved row: it only supplies name, state, end date, tickets)."""
    by_name = {r["name"]: r for r in health.recipes(root)}
    out = []
    for item in items:
        r = by_name.get(item.get("name")) if isinstance(item, dict) else None
        kind = "login" if r and r.get("kind") == "tool" else (r or {}).get("kind")  # the phone knows 3 kinds
        if r and isinstance(r.get("label"), str) and kind in KINDS:
            sign_in = r.get("sign_in") if health.sign_in_ok(r.get("sign_in")) and not r.get("renew") else None
            out.append({**item, "label": r["label"], "kind": kind, "sign_in": sign_in})
    return out


def text(a: dict, tz: tzinfo | None = None, sign_in: str | None = None) -> str:
    """The warning in the words of dashboard Home (contracts/tool-alert.md, The words). With the check's
    sign-in command (ORCH-218) the last sentence names it instead of a plain 'Renew it'."""
    lab, keys, state = a["label"], a["stops"], a["state"]
    renew = f" Sign in again on your computer: {sign_in}" if sign_in else " Renew it on your computer."
    if state == "works":
        return _line(f"The {lab} works again.", TEXT_MAX)
    if state == "soon":
        out = f"The {lab} ends on {_when(a['ends_at'], tz)}." if a["ends_at"] else f"The {lab} runs out soon."
        if keys:
            out += f" After that helpers stop on {_tickets(len(keys))}: {', '.join(keys)}."
        return _line(out + renew, TEXT_MAX)
    out = f"The {lab} " + ("cannot be reached." if state == "unreachable" else "stopped working.")
    if keys:
        more = " and start no new work" if a["no_new_work"] else ""
        out += f" Helpers stopped on {_tickets(len(keys))}{more}: {', '.join(keys)}."
    elif a["no_new_work"]:
        out += " Helpers start no new work."
    out += " Check it on your computer." if state == "unreachable" else renew
    return _line(out, TEXT_MAX)


def due(items: list, sent: dict, tz: tzinfo | None = None) -> list[dict]:
    """The bodies to send now, in item order: a warning that is new or changed (state or end date), and works
    once after a warning. A changed list of stopped tickets alone sends nothing."""
    out = []
    for item in items:
        a = alert(item) if isinstance(item, dict) else None
        if a is None:
            continue
        before = sent.get(a["name"]) if isinstance(sent.get(a["name"]), dict) else None
        if before and before.get("state") == a["state"] and before.get("ends_at") == a["ends_at"]:
            continue
        if a["state"] == "works" and not (before and before.get("state") in WARN):
            continue
        out.append({"text": text(a, tz, item.get("sign_in")), "tool_alert": a})
    return out


def _state_path(root: Path) -> Path:
    return net.secrets_dir(root) / "tool-alerts.json"


def _fresh(doc: dict | None, now: datetime) -> bool:
    try:
        at = datetime.strptime(doc["checked_at"], _TIME).replace(tzinfo=UTC)  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return False
    return now - at <= FRESH


def _today(ends_at: object, now: datetime, tz: tzinfo | None) -> bool:
    """The login runs out (or ran out) by the end of today, in the computer's time (or `tz`)."""
    try:
        end = datetime.strptime(str(ends_at), _TIME).replace(tzinfo=UTC).astimezone(tz)
    except ValueError:
        return False
    return end.date() <= now.astimezone(tz).date()


def sync(root: Path, now: datetime | None = None, tz: tzinfo | None = None) -> list[str]:
    """Send the warnings that changed since the last send. Nothing at all while the relay add-on is off or no
    phone is paired. Returns the sent message ids."""
    from orch import addons, phone_view, relay  # relay imports this module's caller; keep it lazy

    if "relay" not in addons.active(root) or not phone_view._paired(root):
        return []
    now = now or datetime.now(UTC)
    doc = health.last(root)
    if not doc or not _fresh(doc, now):
        return []
    path = _state_path(root)
    sent = net.read_json(path, {})
    sent = sent if isinstance(sent, dict) else {}
    # ORCH-4150: a warning kept back is sent on its own once it may go: a skipped one when the switch is on
    # again, a held one when the login now stopped or runs out today (the summary counted it too)
    for n, r in list(sent.items()):
        if not isinstance(r, dict) or not r.get("held"):
            continue
        urgent = r.get("state") == "renew" or _today(r.get("ends_at"), now, tz)
        if notify.may_send(root, "logins", now, urgent=urgent) == notify.SEND and (
            r["held"] == notify.SKIP or urgent
        ):
            sent.pop(n)
    ids = []
    for body in due(known(root, doc["items"]), sent, tz):
        a = body["tool_alert"]
        try:
            relay.scan_outgoing(root, body)  # never a secret leaves (R5.2); refused before anything is kept
        except Exception as exc:  # noqa: BLE001
            relay.log_send_failure(root, f"tool warning {a['name']} not sent", exc)
            continue
        # Settings > Notifications (ORCH-4150): "Logins that run out" off = never sent; in quiet hours only a
        # login that stopped or runs out today goes out, the others are counted for the summary after.
        g = notify.may_send(
            root, "logins", now, urgent=a["state"] == "renew" or _today(a.get("ends_at"), now, tz)
        )
        if g != notify.SEND:
            sent[a["name"]] = {
                "state": a["state"],
                "ends_at": a["ends_at"],
                "id": None,
                "at": now.strftime(_TIME),
                "held": g,
            }
            net.write_json(path, sent, private=True)
            if g == notify.HOLD:
                notify.hold(root, "logins", now)
            continue
        rec = {"state": a["state"], "ends_at": a["ends_at"], "id": relay.new_id(), "at": now.strftime(_TIME)}
        sent[a["name"]] = rec
        net.write_json(path, sent, private=True)  # fixed before the send: a retry is the same message
        try:
            msg = relay._message(root, "phones", "text", body, mid=rec["id"], created_at=rec["at"])
            if not msg.get("sent", True):
                relay.log_send_failure(
                    root, f"tool warning {rec['id']} not sent yet", "kept for the next try"
                )
        except Exception as exc:  # noqa: BLE001  a refusal is only logged; the next change sends again
            relay.log_send_failure(root, f"tool warning {rec['id']} failed", exc)
            continue
        ids.append(rec["id"])
    return ids

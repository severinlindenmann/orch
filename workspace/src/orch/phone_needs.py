"""The phone hears about an add-on's own Home row when the add-on asks for it (ORCH-3065).

An active add-on's `needs --json` row (contracts/needs.schema.json) with `"phone": true` goes to `phones` as
one plain `text` message the first time its id is seen; the id carries the time the row started, so a row that
cleared and came back is a new message, and a row that was only missing for a moment and is back with the same
id is the same message (ORCH-5595). Read from the add-on's last saved answer (needs.py's cache, which Home
and every `orch needs` keep fresh): an inbox pull never waits for an add-on; a saved answer older than
needs.STALE_AFTER starts one background refresh for the next pull and is not sent from (it may be old).

Sent only while the relay add-on is on and a phone is paired with this workspace; otherwise nothing is sent
and nothing is remembered. The text is the row's title and text in plain words (never a command, a ticket
title or a file). What was sent: .orch/secrets/needs-alerts.json, {row id: {id, at}}; a row gone from a fresh
answer gets `gone` (the time it was first missing) and is forgotten FORGET_AFTER later. `sync` runs on every relay inbox pull (relay.sync_phone_views).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import net, notify

TEXT_MAX = 500
PER_PASS = 3  # at most this many new texts per inbox pull
# ORCH-5595: a sent row missing from a fresh answer is remembered this long. An add-on may leave a row out for
# one answer and bring it back with the same id (Usage: one look that cannot read the numbers); forgetting it at
# once sent the same text twice. A row that really starts anew has a new id, so this only bounds the file.
FORGET_AFTER = timedelta(hours=24)
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _line(text: str, n: int) -> str:
    """One plain line: control, line-break, zero-width and bidi characters become spaces, then cut to n."""
    t = re.sub(r"[\x00-\x1f\x7f-\x9f؜​-‏  ‪-‮⁠-⁤⁦-⁩﻿]", " ", text)
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def text(row: dict) -> str:
    """ "Usage: Lead runs out soon. At today's pace Lead lasts about 3 hours, until today 21:00. ..." """
    title = _line(str(row.get("title") or ""), 200).rstrip(".")
    return _line(f"{title}. {row.get('text') or ''}", TEXT_MAX)


def _kind(row: dict) -> str:
    """The Settings > Notifications switch a row falls under: its `notify` ("budget", "logins"), else "other"
    (no switch; it still waits in quiet hours). A row never claims the questions switch."""
    k = row.get("notify")
    return k if k in ("budget", "logins") else "other"


def _state_path(root: Path) -> Path:
    return net.secrets_dir(root) / "needs-alerts.json"


def rows(root: Path) -> tuple[list[dict], set[str]]:
    """(the rows marked for the phone from fresh saved answers, the add-ons whose saved answer was fresh)."""
    from orch import addons, needs

    out, fresh = [], set()
    for name, m in sorted(addons.active_manifests(root).items()):
        if not m.get("needs"):
            continue
        saved = needs._read_cache(root, name)
        age = needs._cache_age(root, name)
        if saved is None or age is None or age > needs.STALE_AFTER:
            needs._spawn_refresh(root, name)  # for the next pull; never sent from an old answer
            continue
        fresh.add(name)
        out += [r for r in saved if r.get("phone") is True and r.get("ticket") is None]
    return out, fresh


def _forget(sent: dict, live: set[str], fresh: set[str], now: datetime) -> bool:
    """Mark what is gone from a fresh answer and drop it FORGET_AFTER later; back with the same id it is the same
    row, so the phone does not hear it again. True when `sent` changed."""
    changed = False
    for k, v in list(sent.items()):
        if not isinstance(v, dict):
            sent.pop(k)
        elif k in live:
            if v.pop("gone", None) is None:
                continue
        elif k.split(":", 1)[0] not in fresh:
            continue  # its add-on gave no fresh answer: nothing is known about the row
        elif not isinstance(v.get("gone"), str):
            v["gone"] = now.strftime(_TIME)
        else:
            try:
                since = datetime.strptime(v["gone"], _TIME).replace(tzinfo=UTC)
            except ValueError:
                since = None
            if since is not None and now - since < FORGET_AFTER:
                continue
            sent.pop(k)
        changed = True
    return changed


def sync(root: Path, now: datetime | None = None) -> list[str]:
    """Send the marked rows the phone has not heard about. Nothing at all while the relay add-on is off or no
    phone is paired. Returns the sent message ids."""
    from orch import addons, phone_view, relay  # relay calls this: keep it lazy

    if "relay" not in addons.active(root) or not phone_view._paired(root):
        return []
    now = now or datetime.now(UTC)
    found, fresh = rows(root)
    path = _state_path(root)
    sent = net.read_json(path, {})
    sent = sent if isinstance(sent, dict) else {}
    live = {r["id"] for r in found}
    if _forget(sent, live, fresh, now):
        net.write_json(path, sent, private=True)
    # ORCH-4150: a row kept off while its switch was off goes out once the switch is on again (still live)
    for k in [k for k, v in sent.items() if isinstance(v, dict) and v.get("held") == notify.SKIP]:
        if notify.may_send(root, str(sent[k].get("kind") or "other"), now) == notify.SEND:
            sent.pop(k)
    ids = []
    for r in [r for r in found if r["id"] not in sent][:PER_PASS]:
        body = {"text": text(r)}
        try:
            # the whole row first: a key the cut would split in half must not slip past the scan (R5.2)
            relay.scan_outgoing(root, {"text": f"{r.get('title') or ''}\n{r.get('text') or ''}"})
            relay.scan_outgoing(root, body)  # and what is sent; refused before anything is kept
        except Exception as exc:  # noqa: BLE001
            relay.log_send_failure(root, f"warning {r['id']} not sent", exc)
            continue
        # Settings > Notifications (ORCH-4150): the row says which switch it falls under (`notify`); any
        # warning waits in quiet hours. Not sent now = never sent on its own (the summary counts it).
        kind = _kind(r)
        g = notify.may_send(root, kind, now)
        if g != notify.SEND:
            sent[r["id"]] = {"id": None, "at": now.strftime(_TIME), "held": g, "kind": kind}
            net.write_json(path, sent, private=True)
            if g == notify.HOLD:
                notify.hold(root, kind, now)
            continue
        rec = {"id": relay.new_id(), "at": now.strftime(_TIME)}
        sent[r["id"]] = rec
        net.write_json(path, sent, private=True)  # fixed before the send: a retry is the same message
        try:
            msg = relay._message(root, "phones", "text", body, mid=rec["id"], created_at=rec["at"])
            if not msg.get("sent", True):
                relay.log_send_failure(root, f"warning {rec['id']} not sent yet", "kept for the next try")
        except Exception as exc:  # noqa: BLE001  logged; forgotten, so the next pull tries it again
            relay.log_send_failure(root, f"warning {rec['id']} failed", exc)
            sent.pop(r["id"], None)
            net.write_json(path, sent, private=True)
            continue
        ids.append(rec["id"])
    return ids

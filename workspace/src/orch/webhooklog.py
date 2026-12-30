"""The Webhooks page's data (ORCH-4577): every webhook call this workspace took in, and one view of its
webhooks.

`note` keeps a short local record of each `webhook` message from the relay (once per message id): when,
which address, its size and a short preview of what was sent. The preview is outside text: cleaned,
anything that looks like a key, token or password hidden, cut to PREVIEW characters, links never made
clickable. Records stay KEEP_SECS (the page shows three days) and at most MAX; the file is private and
never leaves the computer.

`page` joins the relay's lists (this workspace's webhooks, and the subscribers that listen to it) with the
local records, the check results and the held calls (webhookcheck), so the dashboard reads one JSON. The
relay lists are read with a short timeout; when the relay cannot be reached the last good lists are shown,
marked offline.
"""

from __future__ import annotations

import concurrent.futures
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import net, tickets, webhookcheck
from orch.errors import Refused
from orch.text import clean_untrusted

LOG = "webhook-log.json"
GONE = "webhook-gone.json"  # webhooks turned off here: {id: {at, ticket}}
MADE = "webhook-made.json"  # when a webhook was last made here
SEEN = "webhook-lists.json"  # the last good relay lists, for an offline page
LOCK = "webhook-log.lock"
KEEP_SECS = 3 * 24 * 3600
GONE_SECS = 30 * 24 * 3600
MAX = 500
PREVIEW = 600
TIMEOUT = 3.0


def _p(root: Path, name: str) -> Path:
    return root.joinpath(*webhookcheck.STATE, name)


def _now() -> float:
    return time.time()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _secs(iso) -> float:
    try:
        return datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return 0.0


def _locked(root: Path):
    from orch import relay

    return relay.locked(root, name=LOCK)


def preview(raw) -> str:
    """What the page may show of outside text: cleaned, secrets hidden, cut, links defanged."""
    from orch import phone_view

    text = phone_view.redact(clean_untrusted(str(raw), PREVIEW * 2))
    cut = text[:PREVIEW]
    return webhookcheck.defang(cut + ("…" if len(text) > PREVIEW else ""))


def _read(root: Path, name: str) -> dict:
    d = net.read_json(_p(root, name), {})
    return d if isinstance(d, dict) else {}


def _edit(root: Path, name: str, fn) -> None:
    """Change one of this module's files under its lock (atomic, private)."""
    p = _p(root, name)
    with _locked(root):
        data = net.read_json_for_write(p, {})
        data = data if isinstance(data, dict) else {}
        fn(data)
        p.parent.mkdir(parents=True, exist_ok=True)
        net.write_json(p, data, private=True)


def _webhook_id(m: dict) -> str | None:
    """The webhook a relay message came from: only `from` (the relay writes it), never the body."""
    frm = str(m.get("from") or "")
    if m.get("type") != "webhook" or not frm.startswith("webhook:wh_"):
        return None
    return frm.split(":", 1)[1]


def note(root: Path, m: dict) -> None:
    """Keep a record of one webhook call (idempotent per message id). Never raises: the page is a view."""
    wid = _webhook_id(m)
    mid = str(m.get("id") or "")
    if not wid or not mid:
        return
    body = m.get("body") if isinstance(m.get("body"), dict) else {}
    rec: dict = {"webhook": wid, "at": _iso(_now())}
    f = body.get("file")
    if body.get("inbox") is True and isinstance(f, dict):
        rec["kind"] = "file"
        size = f.get("size")
        rec["size"] = size if isinstance(size, int) and not isinstance(size, bool) else None
        rec["file"] = clean_untrusted(str(f.get("name") or "file"), 200)
        if body.get("text"):
            rec["preview"] = preview(body.get("text"))
    else:
        rec["kind"] = "call"
        payload = body.get("payload")
        raw = payload if isinstance(payload, str) else "" if payload is None else str(payload)
        rec["size"] = len(raw.encode("utf-8", "replace"))
        if raw:
            rec["preview"] = preview(raw)

    def put(d: dict) -> None:
        if mid in d:
            return
        d[mid] = rec
        cutoff = _now() - KEEP_SECS
        keep = sorted(
            ((k, v) for k, v in d.items() if isinstance(v, dict) and _secs(v.get("at")) >= cutoff),
            key=lambda kv: str(kv[1].get("at")),
        )[-MAX:]
        d.clear()
        d.update(keep)

    try:
        _edit(root, LOG, put)
    except Exception:  # noqa: BLE001 - the page's record never stops the relay intake
        pass


def forget(root: Path, wid: str, ticket: str | None = None) -> None:
    """A webhook turned off here: its previews go at once, the page shows it as turned off."""

    def drop(d: dict) -> None:
        for v in d.values():
            if isinstance(v, dict) and v.get("webhook") == wid:
                v.pop("preview", None)

    def mark(d: dict) -> None:
        d[wid] = {"at": _iso(_now()), "ticket": ticket}
        cutoff = _now() - GONE_SECS
        for k in [k for k, v in d.items() if not isinstance(v, dict) or _secs(v.get("at")) < cutoff]:
            d.pop(k, None)

    _edit(root, LOG, drop)
    _edit(root, GONE, mark)


# ------------------------------------------------------------------ the page


def _relay_lists(root: Path) -> tuple[str, list | None, list | None, bool]:
    """(relay state, incoming, outgoing, outgoing shown). Both lists are read at once with a short timeout."""
    from orch import relay

    # no setup at all = never connected: nothing to reach, so not "offline". A setup that cannot be
    # read is not that: the calls below refuse and it reads as "offline", with the last lists
    if not (net.secrets_dir(root) / "relay.json").exists():
        return "not-connected", [], [], False

    def subs():
        try:
            return net.items(relay._api(root, "GET", "/v1/subscribers", timeout=TIMEOUT)[1])
        except Refused as e:
            if getattr(e, "status", None) == 404:
                return None  # a relay without the route: Going out is not shown yet
            raise

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        fin = ex.submit(lambda: net.items(relay._api(root, "GET", "/v1/webhooks", timeout=TIMEOUT)[1]))
        fout = ex.submit(subs)
        try:
            incoming = fin.result()
            outgoing = fout.result()
        except (Refused, OSError, ValueError, KeyError):
            seen = _read(root, SEEN)
            return "offline", seen.get("incoming"), seen.get("outgoing"), seen.get("outgoing") is not None
    try:
        _edit(root, SEEN, lambda d: d.update(incoming=incoming, outgoing=outgoing, at=_iso(_now())))
    except (Refused, OSError):
        pass
    return "ok", incoming, outgoing, outgoing is not None


def made(root: Path) -> None:
    """A webhook was just made here: the dashboard reads the relay's lists again. Never stops the command."""
    try:
        _edit(root, MADE, lambda d: d.update(at=_iso(_now()), n=int(d.get("n") or 0) + 1))
    except (Refused, OSError, ValueError, TypeError):
        pass


def made_at(root: Path) -> int:
    try:
        return _p(root, MADE).stat().st_mtime_ns
    except OSError:
        return 0


def _ticket(root: Path, tid) -> dict:
    if not isinstance(tid, str) or not tid:
        return {}
    try:
        t = tickets.load(root, tid)
    except (Refused, OSError, ValueError, KeyError):
        return {"ticket": tid}
    return {"ticket": tid, "ticket_key": t.get("key"), "ticket_title": t.get("title")}


def _outcome(rec: dict | None, checked: bool, kind: str) -> tuple[str, str]:
    """(check, did) of one call: check safe | suspicious | failed | none | unknown;
    did woke | held | released | dropped | stopped | inbox | arrived | unknown."""
    if kind == "file":
        return "none", "inbox"
    if not isinstance(rec, dict):
        return ("unknown", "unknown") if checked else ("none", "arrived")
    st = rec.get("state")
    if st == "safe":
        return "safe", "woke"
    if st == "failed":
        return "failed", "stopped"
    did = {"held": "held", "released": "released", "started": "released", "dropped": "dropped"}.get(
        st, "unknown"
    )
    return "suspicious", did


def page(root: Path, relay_on: bool = True) -> dict:
    """The Webhooks page in one JSON (see the module note)."""
    state, incoming, outgoing, out_shown = _relay_lists(root) if relay_on else ("off", None, None, False)
    checked = webhookcheck.checked_ids(root)
    flags = webhookcheck._flags(root) or {}
    checks = webhookcheck._calls(root)
    # ORCH-6731: an answered call is decided at once; settle acts on it with the next look at the relay
    for mid, rec in list(checks.items()):
        if isinstance(rec, dict) and rec.get("state") == "held" and (now := webhookcheck.decision(root, rec)):
            checks[mid] = {**rec, "state": now}
    log = _read(root, LOG)
    gone = _read(root, GONE)
    cutoff = _now() - KEEP_SECS

    hooks: dict[str, dict] = {}
    for h in incoming or []:
        if not isinstance(h, dict) or not isinstance(h.get("id"), str):
            continue
        kind = "inbox" if h.get("inbox") else "once" if h.get("mode") == "once" else "every"
        used = kind == "once" and bool(h.get("last_call_at"))
        hooks[h["id"]] = {
            "id": h["id"],
            "kind": kind,
            "state": "used" if used else "active",
            "check_first": h["id"] in checked,
            "verify": h.get("verify"),
            "created_at": h.get("created_at"),
            "last_call_at": h.get("last_call_at"),
            **_ticket(root, h.get("ticket")),
        }
    for wid, g in gone.items():
        if wid not in hooks and isinstance(g, dict):
            hooks[wid] = {
                "id": wid,
                "kind": None,
                "state": "off",
                "off_at": g.get("at"),
                **_ticket(root, g.get("ticket")),
            }

    calls = []
    for n, (mid, r) in enumerate(log.items()):
        if not isinstance(r, dict) or _secs(r.get("at")) < cutoff:
            continue
        wid = r.get("webhook")
        # a call from before the webhook was set to check first was never checked (not "unknown")
        since = (flags.get(wid) or {}).get("at") if isinstance(flags.get(wid), dict) else None
        was_checked = wid in checked and (since is None or _secs(r.get("at")) > _secs(since))
        check, did = _outcome(checks.get(mid), was_checked, r.get("kind"))
        rec = checks.get(mid) if isinstance(checks.get(mid), dict) else {}
        calls.append(
            {
                "id": mid,
                "webhook": wid,
                "at": r.get("at"),
                "kind": r.get("kind"),
                "size": r.get("size"),
                "file": r.get("file"),
                "preview": r.get("preview"),
                "check": check,
                "did": did,
                "reasons": rec.get("reasons") or [],
                "question": rec.get("question") if did == "held" else None,
                "_n": n,
            }
        )
        if wid not in hooks:  # a call of a webhook the relay no longer lists and we did not turn off
            hooks[wid] = {"id": wid, "kind": None, "state": "gone"}
    calls.sort(key=lambda c: (str(c["at"]), c.pop("_n")), reverse=True)  # same second: the later record first

    held = []
    for h in webhookcheck.held(root):
        rec = checks.get(h["message"]) if isinstance(checks.get(h["message"]), dict) else {}
        if rec.get("state") != "held":
            continue
        held.append(
            {
                **h,
                "preview": preview(rec.get("text") or "")
                if rec.get("text")
                else (log.get(h["message"]) or {}).get("preview"),
                **{k: v for k, v in _ticket(root, h.get("ticket")).items() if k != "ticket"},
            }
        )

    return {
        "relay": state,
        "outgoing_shown": out_shown,
        "incoming": list(hooks.values()),
        "outgoing": outgoing or [],
        "calls": calls,
        "held": held,
        "at": _iso(_now()),
    }

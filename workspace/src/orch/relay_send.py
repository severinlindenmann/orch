"""Sending: the outbox, posting, texts, files, tasks and starts (ORCH-4927, moved out of relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import contextvars
import copy
import hashlib
import json
import os
import re
import time
import unicodedata
from pathlib import Path

from orch import diag, history, net, relay_space, secretscan, startnote, tickets
from orch.errors import Refused
from orch.text import clean_untrusted

POST_TIMEOUT = 15  # seconds; a message is small (files go as blobs) and stays in the outbox when cut


_post_timeout: contextvars.ContextVar[float] = contextvars.ContextVar("orch_relay_post_timeout", default=0)


def _with_push_copy(root: Path, raw: bytes) -> bytes:
    """`raw` with `push_envelope` (ORCH-5809) for a relay that takes it. Built at each post, never saved: the
    outbox keeps the message as it was sealed."""
    from orch import msgtrust, onesend

    if not onesend.serves(root, onesend.PUSH_COPY):
        return raw
    try:
        msg = json.loads(raw)
    except ValueError:
        return raw
    names = onesend.serves(root, onesend.PUSH_GROUP)
    env = msgtrust.push_copy(root, msg, names) if isinstance(msg, dict) else None
    return raw if env is None else json.dumps({**msg, "push_envelope": env}).encode("utf-8")


def _post_message(root: Path, raw: bytes) -> None:
    raw = _with_push_copy(root, raw)
    cfg = relay._cfg(root)
    headers = {**net.auth_headers(cfg), "Content-Type": "application/json"}
    wait = _post_timeout.get() or POST_TIMEOUT
    from orch import signkey

    try:
        with net.server_time() as clock:
            url = cfg["url"] + "/v1/messages"
            signkey.with_own_key(root, wait, lambda: net.call_json("POST", url, headers, raw, wait))
    except Refused as e:
        if not (why := relay.key_refusal(e)):
            raise
        relay._set_key_refused(root, why)
        err = Refused(why)  # not about this message: it stays in the outbox (ORCH-5605)
        err.status, err.blocked = 401, True
        raise err from None
    relay._set_key_refused(root, None)
    _refuse_wrong_clock(raw, max(clock, default=None))


def _refuse_wrong_clock(raw: bytes, relay_ms: int | None) -> None:
    """ORCH-5859: a signed message to another workspace whose time is more than 5 minutes ahead of the relay's
    is refused there as from the future, while here it read Delivered. The sender hears it instead: it counts
    as not sent, with what to do. Nothing is resent by itself: the clock comes first."""
    from orch import msgsig

    if relay_ms is None:
        return
    try:
        m = json.loads(raw)
        if not str(m["to"]).startswith("ws_") or not isinstance(m.get("envelope"), dict):
            return
        s = msgsig.read_strict_json(msgsig.read_envelope(m["envelope"]).signed)
        ahead = s["created_ms"] - relay_ms
    except (ValueError, KeyError, TypeError, msgsig.SigError):
        return
    if ahead <= msgsig.FUTURE_SKEW_MS:
        return
    err = Refused(
        f"This computer's clock is {round(ahead / 60000)} minutes ahead, so the other workspace does not "
        "take the message. Set the clock right, then send it again."
    )
    err.status = 422  # an answer about this message: it does not wait in the outbox
    raise err


def _outbox(root: Path) -> Path:
    return root / ".orch" / "outbox"


CUT_OFF_AFTER = 5.0  # seconds: a younger file may be another command writing it right now


def _cut_off(p: Path, mid: str) -> bool:
    """The outbox file of `mid` is not that message (empty or half written) and nobody is writing it now."""
    try:
        if p.is_symlink() or abs(time.time() - p.lstat().st_mtime) < CUT_OFF_AFTER:
            return False
    except OSError:
        return False
    m = net.read_json(p, None)
    return not (isinstance(m, dict) and m.get("id") == mid)


def _replace_outbox(p: Path, raw: bytes) -> None:
    """New bytes for a waiting message (signed again, ORCH-3711), keeping its place in the send order (its
    write time): a crash before the post sends these same bytes next time. Not written: the old file stays,
    and the post below still sends the new bytes."""
    tmp = p.with_name(f".{p.stem}.reseal")
    try:
        st = p.lstat()
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        from orch import procs

        procs.replace(tmp, p)  # waits out a reader holding it on Windows (ORCH-3981)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _newest_saved_ns(d: Path, skip: Path) -> int:
    newest = 0
    for f in d.glob("m_*.json"):
        if f != skip:
            with contextlib.suppress(OSError):
                newest = max(newest, f.lstat().st_mtime_ns)
    return newest


def _own_key(root: Path, tid: str) -> str | None:
    try:
        return tickets.load(root, tid).get("key")
    except (Refused, OSError, ValueError):
        return None


_DRY_RUN: contextvars.ContextVar[bool] = contextvars.ContextVar("orch_relay_dry_run", default=False)


@contextlib.contextmanager
def dry_run():
    """Inside: every send builds its message the normal way and returns it with dry_run=True. Nothing is
    written (no outbox file, no history record, no ticket change) and nothing goes over the network."""
    tok = _DRY_RUN.set(True)
    try:
        yield
    finally:
        _DRY_RUN.reset(tok)


def _build_message(
    root: Path,
    to: str,
    type_: str,
    body: dict,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    created_at: str | None = None,
) -> dict:
    """The one place a message is made (a real send and --dry-run share it)."""
    msg = {
        "schema": "orch.msg/1",
        "id": mid or relay.new_id(),
        "from": relay._cfg(root)["workspace"],
        "to": to,
        "type": type_,
        "created_at": created_at or tickets.now(),
        "body": body,
    }
    if ticket:
        msg["ticket"] = ticket
        key = _own_key(root, ticket) if type_ != "answer" else None  # an answer's ticket is the asker's
        if key:
            msg["key"] = key  # display key next to the id (relay-api.md): phones show it
    if reply_to:
        msg["reply_to"] = reply_to
    return msg


def _message(
    root: Path,
    to: str,
    type_: str,
    body: dict,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    created_at: str | None = None,
    by: str | None = None,
) -> dict:
    """Save the exact bytes first, then post. When the relay can't be reached the file stays in
    .orch/outbox/ and the result carries sent=False: the next orch relay command sends the same bytes."""
    msg = relay._build_message(root, to, type_, body, ticket, reply_to, mid, created_at)
    relay.scan_outgoing(
        root, _for_scan(root, body, to)
    )  # before the outbox: a secret is never even kept on disk for a retry
    relay.scan_outgoing(root, {k: v for k, v in msg.items() if k != "body"})  # envelope fields too (#915)
    if _DRY_RUN.get():
        return {**msg, "dry_run": True}
    from orch import msgtrust, onesend

    out = onesend.wire(root, msg)  # §12.8: for the person's devices, once as orch.msg/2 to `person`
    if out is not msg:
        relay.scan_outgoing(root, _for_scan(root, out, out.get("to")))
        sealed = onesend.signed(root, out)
    else:
        sealed = msgtrust.seal_outgoing(root, msg)  # every message carries its envelope (ORCH-1202)
        if type_ == "question" and isinstance(sealed.get("envelope"), dict):
            relay._note_signed_question(root, msg["id"], sealed["envelope"])
    raw = json.dumps(sealed).encode("utf-8")
    try:
        path = relay._write_outbox(root, msg["id"], raw)
    except FileExistsError:  # this id waits in the outbox already: the next flush sends it (ORCH-3724)
        path = _outbox(root) / f"{msg['id']}.json"
        if not _cut_off(path, msg["id"]):
            return {**msg, "sent": False}
        # a write that was cut off (a crash, a full disk) left a file that is no message: the flush skips
        # it, so this id "waited" for ever. It gets its bytes now and goes out like a new one
        _replace_outbox(path, raw)
    from orch import relay_view

    relay_view.record_sent(root, cut_links(root, msg), by)  # the sent log never keeps a link's key or token
    if any(x["id"] != msg["id"] for x in relay.outbox_list(root)):
        return _send_after_older(root, msg)
    try:
        relay._post_message(root, raw)
    except Refused as e:
        if relay._unreachable(e):
            # kept in the outbox; a problem to fix first (certificate, broken install) is said in words
            if getattr(e, "blocked", False):
                _set_problem(root, str(e))
                return {**msg, "sent": False, "problem": str(e)}
            return {**msg, "sent": False}
        path.unlink(missing_ok=True)  # the relay said no: nothing to retry
        raise relay._said_no(root, msg["id"], to, e) from None
    _record_posted(root, msg["id"])
    path.unlink(missing_ok=True)
    _set_problem(root, None)  # it went out: whatever blocked it is fixed
    return {**msg, "sent": True}


def _posted_path(root: Path) -> Path | None:
    """relay-posted.json, or None when .orch or the file is a link (never follow one)."""
    p = root / ".orch" / "relay-posted.json"
    return None if (root / ".orch").is_symlink() or p.is_symlink() else p


def posted_ids(root: Path) -> list[str]:
    p = _posted_path(root)
    data = net.read_json(p, []) if p else []
    return [x for x in data if isinstance(x, str)] if isinstance(data, list) else []


def _record_posted(root: Path, mid: str) -> None:
    """Only called after the relay accepted a post, never when merely queued. Bookkeeping: a failure here must
    never turn a delivered message into a failed one or stop the outbox flush."""
    with contextlib.suppress(Exception):
        p = _posted_path(root)
        if p is None:
            return
        with tickets.locked(root, "relay-posted"):
            ids = [x for x in posted_ids(root) if x != mid]
            net.write_json(p, (ids + [mid])[-5000:], True)
    with contextlib.suppress(Exception):  # a question that waited in the outbox is on its way only now
        if mid in net.read_json(relay._asked_path(root), {}):
            relay._set_asked(root, mid, sent_at=tickets.now())


def _problem_path(root: Path) -> Path:
    return _outbox(root) / ".problem"


def outbox_problem(root: Path) -> str | None:
    """The problem that keeps the outbox from going out (a certificate, a broken install), else None."""
    try:
        return _problem_path(root).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _set_problem(root: Path, text: str | None) -> None:
    p = _problem_path(root)
    if text:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    else:
        p.unlink(missing_ok=True)


def log_send_failure(root: Path, what: str, why: object) -> None:
    """One `relay.send_failed` event in the debug log (diag.md) for a phone send that failed and was
    not shown to anybody (the proposal question): what, the exception class, its message.
    Never fails the caller, never printed."""
    reason = type(why).__name__ if isinstance(why, BaseException) else ""
    status = getattr(why, "status", None)
    diag.log(
        "relay.send_failed", "warn", root=root, what=" ".join(str(what).split()), reason=reason,
        why=" ".join(str(why).split()), status=status if isinstance(status, int) else None,
    )  # fmt: skip
    from orch import diag_incident

    diag_incident.note_failure(root, f"{what}:{reason}")  # the same failure a third time freezes an incident


def outbox_list(root: Path) -> list[dict]:
    """Messages saved but not taken by the relay yet, in the order they were saved (each file is written once,
    so its write time is the send order; created_at alone is whole seconds and a group copy keeps its
    origin's time): [{id, to, type, created_at}]."""
    rows: list[tuple[int, dict]] = []
    d = _outbox(root)
    if d.is_symlink() or not d.is_dir():
        return []
    for f in sorted(d.glob("m_*.json")):
        if f.is_symlink() or not re.fullmatch(r"m_[a-z0-9]{16}", f.stem):
            continue
        m = net.read_json(f, None)
        try:
            written = f.stat().st_mtime_ns
        except OSError:
            continue
        if isinstance(m, dict) and m.get("id") == f.stem:
            rows.append((written, {k: m.get(k) for k in ("id", "to", "type", "created_at")}))
    rows.sort(key=lambda x: (x[0], str(x[1]["created_at"]), x[1]["id"]))
    return [x[1] for x in rows]


def drop_from_outbox(root: Path, drop) -> list[str]:
    """Delete the messages still waiting in .orch/outbox/ for which `drop(message)` is true (e.g. copies for
    a workspace that was removed from a group). Returns the ids deleted. Unreadable entries are left alone."""
    from orch import procs

    gone = []
    for item in relay.outbox_list(root):
        p = _outbox(root) / f"{item['id']}.json"
        m = net.read_json(p, None)
        if isinstance(m, dict) and drop(m):
            procs.unlink(p)
            gone.append(item["id"])
    return gone


def _send_after_older(root: Path, msg: dict) -> dict:
    """Older messages wait in the outbox: a new one never overtakes them (R3.1, the receiver gets them in the
    order they were written). The whole outbox goes out in order; the result is this message's own."""
    res, errors = relay._flush_outbox(root)
    mid = msg["id"]
    if mid in errors:
        raise errors[mid]  # the relay said no to this very message, as a direct post would
    for d in res["dropped"] + res["failed"]:
        if d["id"] == mid:
            raise Refused(d["reason"])
    if mid in res["sent"] or mid in posted_ids(root):  # posted_ids: another command sent it meanwhile
        return {**msg, "sent": True}
    if res.get("problem"):
        return {**msg, "sent": False, "problem": res["problem"]}
    return {**msg, "sent": False}


def _not_sent_path(root: Path) -> Path:
    return _outbox(root) / ".not-sent.json"


def not_sent(root: Path) -> dict[str, str]:
    """{id: reason} of saved messages that were taken out of the outbox without going out (the relay refused
    one, a secret was found): what Chat shows as "Not sent." long after the command that found it."""
    p = _not_sent_path(root)
    data = net.read_json(p, {}) if not p.is_symlink() else {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def _record_not_sent(root: Path, mid: str, reason: str, went_out: bool = False) -> None:
    """Bookkeeping like _record_posted: never fails the flush."""
    with contextlib.suppress(Exception):
        p = _not_sent_path(root)
        if _outbox(root).is_symlink() or p.is_symlink():
            return
        with tickets.locked(root, "relay-not-sent"):
            data = {k: v for k, v in not_sent(root).items() if k != mid}
            data[mid] = clean_untrusted(reason, 200)
            net.write_json(p, dict(list(data.items())[-500:]), True)
    if not went_out:
        from orch import relay_view

        relay_view.not_sent(root, mid, reason)  # ORCH-5122: and it is no line of the sent log any more


def resend_outbox(root: Path, timeout: float | None = None) -> dict:
    """Post what is left in .orch/outbox/, byte for byte (same id: the relay never makes a second message).
    Returns {"sent": [ids], "waiting": [ids], "dropped": [{id, reason}], "failed": [{id, reason}]}.
    Stops at the first unreachable. R5.2: an entry written before the send-time scan is scanned here too;
    a hit is not sent, is removed from disk and reported as failed (one sentence, never the value).
    `timeout`: seconds one post may take (the page's own try keeps it short); None = POST_TIMEOUT."""
    with contextlib.suppress(Refused):
        relay.apply_allow_answers(root)  # the next orch relay command applies an answered allow question
    token = _post_timeout.set(timeout or 0)
    try:
        return relay._flush_outbox(root)[0]
    finally:
        _post_timeout.reset(token)


OUTBOX_TRIED = (
    "run",
    "relay",
    "outbox-tried",
)  # under .orch/: when a try from the page left messages waiting
OUTBOX_TRY_EVERY = 15.0  # seconds between two tries from the page while the relay stays away
OUTBOX_TRY_TIMEOUT = 4.0  # the page's `view` has 10 s in all: a relay that never answers must not cost them


def send_waiting(root: Path) -> None:
    """ORCH-2312: what the Contacts page promises ("goes out by itself"). The page asks for its view while it
    is open, and that look sends what waits in .orch/outbox/. Before, only the next `orch relay` command did,
    so a person who uses the page alone waited for ever. While the relay stays away there is one short try
    every OUTBOX_TRY_EVERY seconds. Never raises: the view is shown whatever happens here. A helper run of
    another workspace that looks sends nothing (ORCH-5873)."""
    from orch import service_guard

    with contextlib.suppress(Exception):
        if service_guard.visiting(root) or not relay.outbox_list(root):
            return
        stamp = root.joinpath(".orch", *OUTBOX_TRIED)
        # the stamp holds the try's own time.time(), not its file time: the kernel stamps files with its
        # own clock, which can differ from the one we read (a fake clock in CI, a clock set back), and a
        # stamp from the "future" never counted as recent, so the page tried on every look
        with contextlib.suppress(OSError, ValueError):
            if 0 <= time.time() - float(stamp.read_text(encoding="utf-8")) < relay.OUTBOX_TRY_EVERY:
                return
        net.load_service(root, "relay")
        res = relay.resend_outbox(root, OUTBOX_TRY_TIMEOUT)
        if res["waiting"]:
            net.write_atomic(stamp, repr(time.time()).encode(), True)
        else:
            stamp.unlink(missing_ok=True)


def _scan_view(msg: dict) -> dict:
    """What the outbox scan reads of a saved message: its envelope's signature bytes swapped for what they
    carry. `sig` is 64 random bytes and `signed` the message itself, both in base64url; read as text, about
    3 in 10,000 looked like an API key (a "-sk_" run, ORCH-2733) and the flush dropped a good message. The
    signed bytes are scanned decoded, so a secret inside them is still caught; an envelope that does not
    read as one (or bytes that are not JSON) is scanned as it is."""
    env = msg.get("envelope")
    if not isinstance(env, dict):
        return msg
    from orch import msgsig

    try:
        signed = json.loads(msgsig.read_envelope(env).signed)
    except (msgsig.SigError, ValueError):
        return msg
    rest = {k: v for k, v in env.items() if k not in ("signed", "sig")}
    return {**msg, "envelope": {**rest, "signed": signed}}


def _flush_outbox(root: Path) -> tuple[dict, dict[str, Refused]]:
    """resend_outbox without applying allow answers; also returns the relay's refusal per dropped id."""
    from orch import procs

    res: dict = {"sent": [], "waiting": [], "dropped": [], "failed": []}
    errors: dict[str, Refused] = {}
    items = relay.outbox_list(root)
    for n, m in enumerate(items):
        p = _outbox(root) / f"{m['id']}.json"
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        try:
            try:
                msg = json.loads(raw)
            except ValueError:
                msg = None
            if isinstance(msg, dict):
                from orch import chat_groups

                if why := chat_groups.stale_copy(root, msg):  # removed from the group while it waited
                    if why == chat_groups.HELD:  # membership can't be checked now: kept, tried again later
                        res["waiting"].append(m["id"])
                        continue
                    res["dropped"].append({"id": m["id"], "reason": why})
                    procs.unlink(p)
                    continue
                from orch import relay_relink

                if (fresh := relay_relink.remake(root, msg)) is not None:  # linked again (ORCH-6634)
                    raw = json.dumps(fresh).encode("utf-8")
                    _replace_outbox(p, raw)
                    msg = fresh
                # every field, as decoded (escapes, signed bytes)
                relay.scan_outgoing(root, _for_scan(root, _scan_view(msg), msg.get("to")))
                from orch import msgtrust

                # waited past its hour (ORCH-3711): signed again, else the receiver drops it as expired
                try:
                    queued = p.lstat().st_mtime_ns // 1_000_000  # first saved: kept by every re-signing
                except FileNotFoundError:
                    continue  # ORCH-6818: another command sent or removed it since it was read
                if (fresh := msgtrust.reseal_expiring(root, msg, queued_ms=queued)) is not None:
                    raw = json.dumps(fresh).encode("utf-8")
                    _replace_outbox(p, raw)
                    msg = fresh
            else:
                secretscan.refuse_if_secret(raw, "message", root)  # not a message we know: scan the bytes
        except Refused as e:
            if not p.exists():
                continue  # ORCH-6818: another command dealt with it meanwhile; nothing to report here
            if getattr(e, "unchecked", False) and _queued_recently(p):
                # the check itself could not run (nothing was found): it waits for the next try, as its
                # own words say ("Try again"). Before, it was deleted like a message with a secret in it
                res["waiting"].append(m["id"])
                continue
            res["failed"].append({"id": m["id"], "reason": str(e)})
            _record_not_sent(root, m["id"], str(e))
            procs.unlink(p)  # a secret is not kept on disk for another try
            continue
        try:
            relay._post_message(root, raw)
        except Refused as e:
            if relay._unreachable(e):
                res["waiting"] += [x["id"] for x in items[n:]]
                if getattr(e, "blocked", False):
                    res["problem"] = str(e)  # not the network: needs fixing before anything goes out
                    _set_problem(root, res["problem"])
                break
            from orch import relay_relink

            e = relay._said_no(root, m["id"], m.get("to"), relay_relink.twice(root, e), queued=True)
            res["dropped"].append(
                {
                    "id": m["id"],
                    "reason": str(e),
                    "to": m.get("to"),
                    "summary": relay.message_summary(msg or {}),
                }
            )
            errors[m["id"]] = e
        else:
            _record_posted(root, m["id"])
            res["sent"].append(m["id"])
        procs.unlink(p)
    if not res["waiting"] and "problem" not in res:
        _set_problem(root, None)  # nothing is blocked any more
    return res, errors


UNCHECKED_KEEP = 7 * 24 * 3600  # seconds a message waits for a secret check that could not run


def _queued_recently(p: Path) -> bool:
    """Saved less than UNCHECKED_KEEP ago (its write time is when it was first saved). Older, or not
    readable: no, so a message the check can never read does not wait for ever."""
    try:
        return 0 <= time.time() - p.lstat().st_mtime < UNCHECKED_KEEP
    except OSError:
        return False


UPDATE_KINDS = ("ack", "working", "note", "result", "question", "failure", "stopped")


def _update_title(root: Path, ticket: str, outside: bool = False) -> str | None:
    """The ticket's title as the phone's one-line title (letters, numbers, punctuation, symbols, spaces), with
    secrets and stored key values hidden like every text of the ticket view (send_text itself hides nothing).
    No value hider: no title (fail closed). outside: it goes to another workspace (startnote.shown_title)."""
    try:
        t = tickets.load(root, ticket)
        title = startnote.shown_title(root, t) if outside else t["title"]
    except (Refused, ValueError, KeyError):
        return None
    return _phone_line(root, title)


def _phone_line(root: Path, raw_text, limit: int = 120) -> str | None:
    """One line of ticket text for a phone, hidden and cut like the title (fail closed: None)."""
    from orch import phone_results, phone_view

    if (h := phone_results.value_hider(root)) is None:
        return None
    # no cut before hiding (a cut ahead of a collapse can leave a prefix of a stored value inside the
    # shown 120): titles are short, a huge one gets no title. Then clean, collapse and filter (these can
    # join or split text into a secret), then hide the stored values and redact; the result must be a
    # fixed point of both, else no title (fail closed)
    raw = str(raw_text)
    if len(raw) > 4000:
        return None
    hidden = h.hide_text(raw)
    lim = len(hidden) * 3 + 64  # cleaning only drops characters (NFC grows a text at most threefold)
    cleaned = clean_untrusted(hidden, lim + 1)
    if len(cleaned) > lim:  # never true; if it ever is, a cut happened: no title
        return None
    line = " ".join(cleaned.split())
    line = "".join(c for c in line if unicodedata.category(c)[0] in "LMNPS" or c == " ")

    def stable(t: str) -> bool:
        return h.hide_text(t) == t and phone_view.redact(t) == t

    line = h.hide_text(phone_view.redact(h.hide_text(line)))
    if not stable(line):
        return None
    line = line[:limit].strip()  # a cut can only drop text, never join: but check the cut text as well
    return line if line and stable(line) else None


def _topic_of_message(root: Path, mid: str) -> str | None:
    """The ticket that `relay topic --from <mid>` (or a new-topic text) started, else None."""
    for t in tickets.list_all(root):
        if relay._relay_ext(root, t["id"]).get("message") == mid:
            return t["id"]
    return None


def _hand_over_of(root: Path, ticket: str | None, to: str) -> str | None:
    """ORCH-6414: the hand-over from `to` this ticket was made from. What we write to them on it answers
    that message: it lands on the ticket they handed over from, also when more of theirs wait on us."""
    if not ticket or not to.startswith("ws_"):
        return None
    try:
        r = relay._relay_ext(root, ticket)
    except (Refused, ValueError, OSError):
        return None
    return r["message"] if r.get("from") == to and relay._handed_over_here(root, r) else None


def _joined_topic(root: Path, msg: dict) -> str | None:
    """ORCH-3546: the ticket the new-topic text named by reply_to started here, when that text came from the
    same phone; else None."""
    first = msg.get("reply_to")
    if not isinstance(first, str) or not first:
        return None
    tid = _topic_of_message(root, first)
    if tid is None or relay._relay_ext(root, tid).get("from") != msg.get("from") or _is_general(root, tid):
        return None
    return tid


def _is_general(root: Path, ticket: str | None) -> bool:
    if not ticket:
        return False
    try:
        return tickets.load(root, ticket).get("general") is True
    except (Refused, ValueError, OSError):
        return False


_DE_WORDS = re.compile(
    r"\b(der|die|das|und|nicht|ist|ich|wir|ein|eine|f\u00fcr|mit|auf|den|dem|von|zu|wurde|haben|bitte|sind|auch|noch)\b",
    re.I,
)
_EN_WORDS = re.compile(r"\b(the|and|is|to|of|for|with|that|this|you|are|was|have|it|in|on|please)\b", re.I)


def guess_lang(text: str) -> str:
    """de or en from the words of a text (simple on purpose)."""
    de = len(_DE_WORDS.findall(text)) + len(re.findall("[\u00e4\u00f6\u00fc\u00df]", text, re.I))
    return "de" if de > len(_EN_WORDS.findall(text)) else "en"


def speak_hint(root: Path, ticket: str | None, text: str, summary: str | None = None) -> dict:
    """body.speak = {lang, summary?}; lang: the ticket's last voice message (de-CH is de), else guessed"""
    lang = None
    if ticket:
        last = str(relay._v3_state(root, strict=False).get("lang", {}).get(ticket, ""))[:2]
        lang = last if last in ("de", "en") else None
    hint = {"lang": lang or guess_lang(f"{text} {summary or ''}")}
    if summary is not None:
        summary = " ".join(clean_untrusted(summary, 600).split())
        if not summary:
            raise Refused("The spoken summary is empty.")
        hint["summary"] = summary[:600]
    return hint


TICKET_LINE_MAX = 280  # the summary part of a ticket line (R3.3: a short summary, never the whole ticket)


def ticket_line(root: Path, tid: str | None) -> dict | None:
    """ORCH-3521 (owner 9 Dec: "short line always"): the short line of one of our tickets that goes with every
    message to another workspace sent for it (body.ticket_line): key, title, status and one summary line, the
    short summary R3.3 allows by default. The whole ticket stays opt-in (--full). None for General, a ticket
    that cannot be read, or a line with something that looks like a secret (the text still goes, the line
    not: a ticket summary never blocks a send)."""
    if not tid:
        return None
    try:
        t = tickets.load(root, tid)
    except (Refused, OSError, ValueError):
        return None
    if t.get("general") is True:
        return None
    line: dict = {
        "title": relay._line(startnote.shown_title(root, t), 200) or "Ticket",
        "status": str(t.get("status") or "open"),
    }
    if t.get("key"):
        line["key"] = relay._line(t["key"], 20)
    full = str(t.get("summary") or "")  # the summary only (written to be read): never the description
    about = relay._line(full, TICKET_LINE_MAX)
    if about and not startnote.words_wait(root, t):  # ORCH-6697: a group task's words wait for the accept
        line["summary"] = about
    try:  # the whole texts: a secret cut at the end still counts
        relay.scan_outgoing(root, {**line, "title": str(t.get("title") or ""), "summary": full})
    except Refused:
        return None
    return line


def chat_wire(root: Path, to: str, text: str) -> tuple[str, str]:
    """(to, words) for a chat text to the person's phones (ORCH-4718, owner 22 Dec: no chat is refused).
    The words as written when the outgoing scan (R5.2) takes them. An app link of this workspace goes whole to
    a paired phone; with the relay's fan-out (§12) one phone's address reaches all of the person's devices.
    A subscriber gets only the first line, and the relay cuts the link's token there (ORCH-5632). Any other
    password or key leaves this computer only as [hidden]: the chat here keeps the words."""
    from orch import onesend, phone_results, phone_view

    def clean(words: str, target: str) -> bool:
        try:
            relay.scan_outgoing(root, _for_scan(root, {"text": words}, target))
        except Refused:
            return False
        return True

    if clean(text, to):
        return to, text
    if to == "phones" and onesend.serves(root):
        phone = next(iter(sorted(phone_view._paired(root))), None)
        if phone and clean(text, phone):
            return phone, text
    hider = phone_results.value_hider(root)
    words = phone_view.redact(hider.hide_text(text) if hider is not None else text)
    return to, words if clean(words, to) else phone_view.HIDDEN


def _question_wire(root: Path, body: dict) -> tuple[str, dict]:
    """(to, body) of a question to the phones: as chat_wire does for a chat text (ORCH-4718). A card's own
    parts are hidden where they are built (phone_view.sync_cards). Options stay different from each other."""
    from orch import onesend, phone_view

    def clean(b: dict, to: str) -> bool:
        try:
            relay.scan_outgoing(root, _for_scan(root, b, to))
        except Refused:
            return False
        return True

    if clean(body, "phones"):
        return "phones", body
    phone = next(iter(sorted(phone_view._paired(root))), None) if onesend.serves(root) else None
    if phone and clean(body, phone):
        return phone, body

    def hide(v):
        if isinstance(v, str):
            return chat_wire(root, "phones", v)[1]
        return [hide(x) for x in v] if isinstance(v, list) else v

    out = {k: v if k in ("card", "card_files") else hide(v) for k, v in body.items()}
    if isinstance(body.get("request_card"), dict):  # ORCH-6261: their words in it, as in the text
        rc = body["request_card"]
        out["request_card"] = {k: v if isinstance(v, dict) else hide(v) for k, v in rc.items()}
    seen: list[str] = []
    for shown in out["options"]:
        n, name = 2, shown
        while name in seen:
            name, n = f"{shown} ({n})", n + 1
        seen.append(name)
    real = dict(zip(body["options"], seen, strict=True))
    out["options"], out["recommended"] = seen, real.get(body["recommended"], out["recommended"])
    if isinstance(body.get("previews"), dict):
        out["previews"] = {real.get(k, k): v for k, v in body["previews"].items()}
    return "phones", out


_OWN_SEND: contextvars.ContextVar[bool] = contextvars.ContextVar("orch_relay_own_send", default=False)


@contextlib.contextmanager
def own_send():
    """orch sends what a person released (Send, Decline): not a helper's own send (relayask.py)."""
    token = _OWN_SEND.set(True)
    try:
        yield
    finally:
        _OWN_SEND.reset(token)


def _guard_send(root: Path, to: str, ticket: str | None, reply_to: str | None) -> None:
    """ORCH-6261: nothing goes to a workspace from a helper for a request that waits for the person."""
    if _OWN_SEND.get() or not to.startswith("ws_"):
        return
    from orch import relayask

    relayask.refuse_helper_send(root, ticket, reply_to)


def check_reply_to(reply_to: str | None) -> None:
    """A reply names the message it answers. Anything else (a person's or a ticket's id) the relay refuses,
    and the ticket proposal only logs that: refuse it here, before anything is sent or saved."""
    from orch import msgsig

    if reply_to and not msgsig._RE_MSG.fullmatch(reply_to):
        raise Refused(
            "--reply-to takes the id of the message you answer (it starts with m_), not a person or a "
            "ticket. Leave it out when you have none."
        )


def send_text(
    root: Path,
    target: str,
    text: str,
    ticket: str | None = None,
    update: str | None = None,
    reply_to: str | None = None,
    view: bool | dict | None = None,
    general: bool = False,
    speak: dict | None = None,
    refs: list[dict] | None = None,
    sender: str | None = None,
    via: str | None = None,
    mid: str | None = None,
    wire: str | None = None,
    request_state: str | None = None,
    by: str | None = None,
    hops: int | None = None,
) -> dict:
    """wire: the words that leave this computer when not `text` (chat_wire); the History keeps `text`.
    by: the caller's --by, for who wrote a text to another workspace (the dashboard names its person so).
    hops: how often it was passed on by itself (body.hops, ORCH-6223); 0 is said too (ORCH-6416).
    view: add the ticket snapshot for the phone (body.ticket_view); default for result, failure,
    stopped and question updates to a phone. A snapshot the relay refuses never blocks the text:
    it goes again without one. general (or a General ticket): the text goes to the General conversation
    (body.general, no ticket, only the ack and working updates). speak: body.speak.
    Chat texts carry body.by / via / day (chat-groups.md section 1): by = this workspace (its helper)
    unless sender is "you" (the person, from the dashboard), via = helper for an agent, else dashboard.
    A plain text to another workspace carries body.via the same way (who wrote it, ORCH-2458).
    refs: cards for the History (local only, never on the wire)."""
    from orch import chat, onesend, phone_view

    check_reply_to(reply_to)
    out = text if wire is None else wire
    body: dict = {"text": out}
    try:
        to = relay.resolve(root, target)
    except Refused:
        relay.scan_outgoing(root, {"text": out})  # a secret is named first, as before
        raise
    relay.scan_outgoing(
        root, _for_scan(root, {"text": out}, to)
    )  # also for the paths that only record locally first (proposal)
    _guard_send(root, to, ticket, reply_to)
    if request_state:  # ORCH-6261: where their request stands
        body["request_state"] = request_state
    if not reply_to and update not in ("ack", "working"):
        reply_to = _hand_over_of(root, ticket, to)
    # ORCH-3539 (A1): the person's own phones get every link this workspace shared or published whole
    if not _DRY_RUN.get() and own_phone(root, to):
        body["text"] = phone_view.whole_links(root, out)
    if not ticket and not general and reply_to and not update:
        ticket = _topic_of_message(root, reply_to)  # answers a text that started a topic: stays in that topic
    general = general or _is_general(root, ticket)
    if general:
        ticket = None
        body["general"] = True
        body["day"] = chat.day_key(root)
        if not update:
            actor = tickets.current_actor()
            body["by"] = "you" if sender == "you" else relay._cfg(root)["workspace"]
            body["via"] = via or ("helper" if actor.startswith("agent:") else tickets.PERSON_VIA)
    tells = not to.startswith("ws_") or relay.ticket_words_for(root, to)
    if to.startswith("ws_") and not general and tells and (tl := ticket_line(root, ticket)):
        body["ticket_line"] = tl  # ORCH-3521: the other workspace reads what the ticket is about
    if to.startswith("ws_") and not general and not update:
        # ORCH-2458: a text to another workspace says who wrote it (body.via, relay-api.md "Who wrote a
        # text"): the receiver's Chat shows a person's long text as written and folds only a helper's
        # ORCH-5614: the acting by, so a person's text from the dashboard (no terminal, --by human:<name>)
        # is the person's; a detected helper stays a helper whatever --by it passes
        helper = tickets.acting_actor(by).startswith("agent:")
        body["via"] = via or ("helper" if helper else tickets.PERSON_VIA)
    if speak:
        body["speak"] = speak
    helper_reply = to.startswith("ws_") and not request_state and update not in ("ack", "working", "note")
    counts = helper_reply and hops is None and not _OWN_SEND.get()
    if counts and tickets.acting_actor(by).startswith("agent:"):
        hops = relay_space.next_hops(root, to, ticket, reply_to)  # ORCH-6254
    if hops is not None:
        body["hops"] = hops
    if update:
        if update not in UPDATE_KINDS:
            raise Refused(f"--update is one of: {', '.join(UPDATE_KINDS)}.")
        if general and update not in ("ack", "working"):
            raise Refused("In General only the updates ack and working exist.")
        if not ticket and not general:
            raise Refused("An update belongs to a ticket. Add --ticket <id>.")
        body["update"] = {"kind": update}
        if ticket and tells and (title := _update_title(root, ticket, to.startswith("ws_"))):
            body["update"]["title"] = title
    to_phone = to == "phones" or to.startswith("ph_")
    if general and not update and sender != "you" and to_phone:
        if not _DRY_RUN.get() and (
            proposal := next((r for r in chat.clean_refs(root, refs or []) if r["kind"] == "proposal"), None)
        ):
            # the proposal is kept locally first: never with an app token (ORCH-3539)
            cut = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, text)
            sent = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, out)
            return _send_proposal(root, to, cut, proposal, {**body, "text": sent}, reply_to, refs)
    if _DRY_RUN.get():
        view = False  # the phone page of a ticket is built (and uploaded) only for a real send
    elif view is None:
        view = to_phone and update in phone_view.SEND_KINDS
    # ORCH-5925: a PDF, video or sound file goes along only to the own phones (as the link keys below)
    own = to_phone and (own_phone(root, to) or onesend.serves(root))
    if isinstance(view, dict):  # a ready (light) snapshot
        tv = view
    else:
        tv = view and update and ticket and phone_view.view_for(root, ticket, own=own)
    note = ""  # why a wanted ticket page is not in this message (the sender is told; never on the wire)
    if view and not isinstance(view, dict) and update and ticket and not tv:
        note = "orch could not read the ticket or check the stored keys"
    # ORCH-2540: the keys of this workspace's shared links go only to ONE paired phone (`ph_…`): the relay
    # shows a send to all `phones` to the admin's subscribers too (relay-api.md), never a send to one phone
    # §12 (D3): with the relay fanning out, the one item to `person` goes to the person's own devices only;
    # subscriber events never carry a body (message-standard.md §12.7), so the keys ride in it, no copies
    fanout = to_phone and onesend.serves(root)
    if own and tv and not isinstance(view, dict) and not (own_phone(root, to) or fanout):
        tv = phone_view.view_for(root, ticket)  # the relay stopped fanning out while the files went up
    if tv and (own_phone(root, to) or fanout):
        # A1: whole links (also in text, app tokens) only to the own phones; with fan-out a send to all
        # `phones` keeps the ORCH-2540 file keys in link addresses (subscriber events carry no body)
        tv = phone_view.with_link_keys(root, tv, whole=own_phone(root, to))
    if update and ticket and tv:
        mid = mid or relay.new_id()  # the fallback reuses it: the relay drops a message it already stored
        try:
            msg = relay._message(root, to, "text", {**body, "ticket_view": tv}, ticket, reply_to, mid)
        except Refused as e:
            # only an explicit refusal by the relay (4xx, not 408/429) may drop the view; a timeout, 5xx or
            # connection error is ambiguous (the relay may have stored it) and is never sent a second time
            if isinstance(view, dict) or relay._unreachable(e) or getattr(e, "status", None) is None:
                raise  # a light update without its view says nothing: refused means refused
            note = "the relay refused it"
            # the relay does not have a blob the view names (another relay, or it expired it): forget those
            # cached ids, upload again and send the same message once WITH its view before any fallback
            msg = None
            if getattr(e, "status", None) == 404 and re.search(r"blob|attachment", str(e), re.I):
                msg = _retry_with_fresh_blobs(root, to, body, tv, ticket, reply_to, mid)
            if msg is not None:
                note = ""
            else:
                try:
                    if tv.get(
                        "results"
                    ):  # an older relay does not know results: the same update once without them
                        try:
                            msg = relay._message(
                                root,
                                to,
                                "text",
                                {**body, "ticket_view": {k: v for k, v in tv.items() if k != "results"}},
                                ticket,
                                reply_to,
                                mid,
                            )
                        except Refused as e1:
                            if relay._unreachable(e1) or getattr(e1, "status", None) is None:
                                raise
                            if getattr(e1, "status", None) == 409:
                                raise
                            msg = relay._message(root, to, "text", body, ticket, reply_to, mid)
                    else:
                        msg = relay._message(root, to, "text", body, ticket, reply_to, mid)
                except Refused as e2:
                    if getattr(e2, "status", None) != 409:
                        raise
                    # 409: the relay has this id already (stored): that is a send, not a failure
                    msg = {
                        "schema": "orch.msg/1",
                        "id": mid,
                        "to": to,
                        "type": "text",
                        "body": body,
                        "created_at": tickets.now(),
                        "ticket": ticket,
                        "sent": True,
                    }
    else:
        msg = relay._message(root, to, "text", body, ticket, reply_to, mid)
    if _DRY_RUN.get():
        return msg
    if note:
        msg["view_note"] = note
    if update in PHONE_CHAT_UPDATES and ticket and to_phone:
        # before remember(): the line is part of what the phone has, so no second quiet snapshot follows
        _record_phone_update(root, ticket, text, msg)
    if update and ticket and to_phone and not isinstance(view, dict):  # a light update follows nothing new
        phone_view.remember(root, ticket, to)
    sent_view = msg.get("body", {}).get("ticket_view")
    # a light view has no links; the update is sent already: a copy never fails it
    if to == "phones" and update and ticket and sent_view and not isinstance(view, dict) and not fanout:
        with contextlib.suppress(Refused, OSError, ValueError):
            _key_copies(root, ticket, body, sent_view)
    if general and not update and not sender == "you":
        # a real text to the General conversation: kept in its history: the dashboard shows both ways
        try:
            relay._record_general(root, msg, text, body, reply_to, refs)
        except (Refused, OSError):
            pass  # the text is sent; a missing history line never fails the send
    return msg


def own_phone(root: Path, to) -> bool:
    """ORCH-3539 (A1): `to` reaches only this workspace's own paired phones: one `ph_…` in its list, or
    `person` (§12 fan-out: the person's own devices only; subscriber events carry no body, and the relay
    cuts a key or token from the summary they keep, ORCH-5632). Never `phones`:
    without fan-out the admin's subscribers read it, and a message the fan-out does not rewrite (an older
    type, a fallback) goes out to `phones` as it is."""
    from orch import onesend, phone_view

    if not isinstance(to, str):
        return False
    if to.startswith("ph_"):
        return to in phone_view._paired(root)
    return to == onesend.PERSON and onesend.serves(root)


def _for_scan(root: Path, body, to):
    """What the outgoing scan (R5.2) reads. To the own phones only (A1), the view token of an app this
    workspace published is left out where it sits inside a link to exactly that app; every other secret is
    refused as always."""
    if own_phone(root, to):
        from orch import phone_view

        return phone_view.mask_own_links(root, body)
    return body


def cut_links(root: Path, msg: dict) -> dict:
    """`msg` for a local log: every link key and app token cut, as in a ticket file (R5.1)."""
    raw = json.dumps(msg)
    if not any(x in raw for x in ("#k", "%23", "apv_")):
        return msg
    return tickets.drop_link_keys(copy.deepcopy(msg), tickets.own_link_secrets(root))


def _key_copies(root: Path, ticket: str, body: dict, tv: dict) -> None:
    """ORCH-2540 (owner q2, 30 Nov): an update to all `phones` carries no link keys (the admin's subscribers
    read it too). When its view names a file this workspace shared, each paired phone gets a quiet copy of its
    own: the same text as kind note (never pushed, no chat line on the phone) with the keys in the view. A
    copy that fails is left out: the phone keeps the update and opens the link once a later copy comes."""
    from orch import phone_view

    phones = phone_view._paired(root)
    keyed = phone_view.with_link_keys(root, tv) if phones else tv
    if keyed == tv:
        return
    copy = {k: v for k, v in body.items() if k != "speak"}
    copy["update"] = {**body.get("update", {}), "kind": "note"}
    for ph in phones:
        with contextlib.suppress(Refused, OSError, ValueError):
            relay._message(root, ph, "text", {**copy, "ticket_view": keyed}, ticket, None, relay.new_id())


def _retry_with_fresh_blobs(root, to, body, tv, ticket, reply_to, mid) -> dict | None:
    """After a 404 for a missing blob: drop the cached ids of this view, build it again (uploads) and send
    it once. None when there is nothing to retry or the retry is refused too (the caller falls back)."""
    from orch import onesend, phone_view

    ids = phone_view.blob_ids_in(tv)
    if not ids:
        return None
    phone_view.forget_blobs(root, blob_ids=ids)
    to_phone = to == "phones" or str(to).startswith("ph_")
    own = own_phone(root, to) or (to_phone and onesend.serves(root))
    fresh = phone_view.view_for(root, ticket, own=own)
    if not fresh:
        return None
    if own and not (own_phone(root, to) or onesend.serves(root)):
        own, fresh = False, phone_view.view_for(root, ticket)  # as send_text: no longer fanning out
        if not fresh:
            return None
    if own:
        # as send_text (ORCH-3994): a fan-out send keeps the file keys too; whole links only to the own phones
        fresh = phone_view.with_link_keys(root, fresh, whole=own_phone(root, to))
    try:
        return relay._message(root, to, "text", {**body, "ticket_view": fresh}, ticket, reply_to, mid)
    except Refused as e:
        if relay._unreachable(e):
            raise  # no answer is ambiguous: never sent a third time
        return None


# The updates the phone shows as bubbles in a ticket chat (message-standard.md §8: message result / update).
# Each one sent to the phones is also a chat line of the ticket, with the message id as the line id, so the
# dashboard's ticket chat shows the same messages as the phone (ORCH-2538) and the phone shows it once (it
# skips a chat line whose id it already has as a relay message).
PHONE_CHAT_UPDATES = ("result", "failure", "stopped")


SAME_UPDATE_SECONDS = 300


def _seconds_since(at) -> float:
    from datetime import datetime

    try:
        then = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    if then.tzinfo is None:
        return float("inf")
    return (datetime.now(then.tzinfo) - then).total_seconds()


def _record_phone_update(root: Path, tid: str, text: str, msg: dict) -> None:
    """One chat line per message id (a message kept in the outbox goes out later with the same id); a retry
    with the same id writes nothing. No short line: orch never writes one (the views fold to the first line).
    Never fails the send (the text is out already)."""
    mid = _line_mid(msg)
    if mid is None:
        return

    def put(t):
        hist = [e for e in history.lines(root, t) if isinstance(e, dict)]
        if any(e.get("id") == mid for e in hist):
            return tickets.NO_WRITE
        # the same update sent to two phones one by one (two message ids) is one message in the chat
        last = next((e for e in reversed(hist) if e.get("chat_message") is True), None)
        if (
            last is not None
            and last.get("text") == text
            and _seconds_since(last.get("at")) < SAME_UPDATE_SECONDS
        ):
            return tickets.NO_WRITE
        tickets.add_history(t, tickets.current_actor(), text, chat=True, mid=mid)

    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        tickets.apply_op(root, tid, put, by=tickets.current_actor())


def _line_mid(msg: dict) -> str | None:
    """The relay message id as the chat line's id (one id for the message everywhere), if it has that form."""
    mid = msg.get("id")
    return mid if isinstance(mid, str) and tickets.CHAT_LINE_ID_RE.fullmatch(mid) else None


def _record_general(root: Path, msg: dict, text: str, body: dict, reply_to, refs) -> None:
    from orch import chat

    gid = tickets.ensure_general(root, tickets.current_actor())
    tickets.apply_op(
        root,
        gid,
        lambda t: tickets.add_history(t, tickets.current_actor(), text, chat=True, mid=_line_mid(msg)),
        by=tickets.current_actor(),
    )
    text = tickets.VIEW_TOKEN_RE.sub(tickets.LINK_SECRET_KEPT, text)  # ORCH-3539: never a token in a log
    chat.record(root, msg["id"], body["by"], body["via"], text, msg["created_at"], reply_to, refs=refs)


PROPOSAL_OPTIONS = ["make", "not_now"]
PROPOSAL_NOT_NOW = "ticket proposal: not now"  # the note of a used "not_now" answer (onesend.device_answer)


def _send_proposal(
    root: Path, to: str, text: str, proposal: dict, general_body: dict, reply_to, refs
) -> dict:
    """The General helper's ticket proposal on the phones (relay-api.md 'Ticket proposal question'):
    ONE question
    instead of the text, bound to its own message id. The asked record is written BEFORE the send."""
    mid = relay.new_id()
    # the very string chat.make_ticket gives the ticket (and the ack): what the person sees is what is made
    title = tickets.placeholder_title(str(proposal["title"]))
    body = {
        "question_id": f"proposal-{mid}",
        "title": title,
        "text": general_body["text"],
        "options": PROPOSAL_OPTIONS,
        "recommended": None,
        "proposal": "make_ticket",
    }
    # LOCAL FIRST: the proposal (chat entry + dashboard Make ticket card) exists whatever the relay says. The
    # phone question is best effort afterwards: a refusal (an older relay without the proposal rule) or an
    # outage never reaches the helper or the person and never removes the card.
    local = {
        "schema": "orch.msg/1",
        "id": mid,
        "to": to,
        "type": "question",
        "created_at": tickets.now(),
        "body": body,
    }
    with contextlib.suppress(Refused, OSError):
        relay._record_general(root, local, text, general_body, reply_to, refs)
    rec = {"ticket": None, "question_id": body["question_id"], "to": to, "proposal": True, "title": title}
    relay._asked_edit(root, lambda asked: asked.__setitem__(mid, rec))
    # The caller (the helper's command) always gets "sent": relay trouble is not its business; a message that
    # is only waiting offline goes out later from the outbox, the same bytes.
    try:
        return {
            **relay._message(root, to, "question", body, None, reply_to, mid),
            "sent": True,
            "problem": None,
        }
    except (
        Refused,
        OSError,
    ) as e:  # a refusal, or the outbox could not be written: no card the phone never had
        relay._asked_edit(root, lambda asked: asked.pop(mid, None))
        relay.log_send_failure(root, f"proposal question {mid} to {to} failed", e)
    try:  # the phone still hears the helper, as a plain text (no card), under the same message id
        return {
            **relay._message(root, to, "text", general_body, None, reply_to, mid),
            "sent": True,
            "problem": None,
        }
    except (Refused, OSError) as e:
        relay.log_send_failure(root, f"proposal text {mid} to {to} failed", e)
        return {**local, "sent": True}


def _file_bytes(root: Path, path: Path) -> bytes:
    """The file to send. Where a limited helper may have put a link to a file that is closed to it, none is
    followed (safefile.helpers_place)."""
    from orch import safefile

    if not (place := safefile.helpers_place(path, root)):
        return path.read_bytes()
    try:
        data = safefile.read_unlinked(*place, relay.MAX_BLOB)
    except safefile.TooLarge:
        raise Refused(TOO_BIG) from None
    if data is None:
        raise Refused(
            f"{path} can't be sent: it is a link, or lies behind one. Name the file by its real place."
        )
    return data


TOO_BIG = "The file is bigger than 100 MB."


def send_file(
    root: Path,
    target: str,
    path: Path,
    text: str | None,
    ticket: str | None = None,
    reply_to: str | None = None,
    mid: str | None = None,
    extra: dict | None = None,
) -> dict:
    """extra: more body fields (ORCH-6211 `forward`).

    A file (with an optional text). With reply_to it answers that message, and stays in the topic that
    message started, as a text reply does. mid: a fixed message id (a send that may be tried twice)."""
    if not path.is_file():
        raise Refused(f"{path} is not a file.")
    if path.stat().st_size > relay.MAX_BLOB:
        raise Refused(TOO_BIG)
    to = relay.resolve(root, target)
    if not ticket and reply_to:
        ticket = _topic_of_message(root, reply_to)  # answers a text that started a topic: stays in that topic
    _guard_send(root, to, ticket, reply_to)
    reply_to = reply_to or _hand_over_of(root, ticket, to)
    data = _file_bytes(root, path)
    if _DRY_RUN.get():  # nothing is uploaded: the body shows the file's name, size and fingerprint
        # the preview blocks what the real upload would (R5.2)
        relay.scan_blob(data, root=root, name=path.name)
        body = {"name": path.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        body.update(extra or {})
        if text:
            body["text"] = text
        return relay._message(root, to, "file", body, ticket, reply_to)
    blob = relay._api(root, "POST", "/v1/blobs", data, 300, name=path.name)[1]
    body = {"blob_id": blob["blob_id"], "name": path.name, "size": len(data), "sha256": blob["sha256"]}
    if blob["sha256"] != hashlib.sha256(data).hexdigest() or blob["size"] != len(data):
        raise Refused("The relay stored something different from the file. Not sent.")
    body.update(extra or {})
    if text:
        body["text"] = text
    if to.startswith("ws_") and not _OWN_SEND.get() and tickets.acting_actor().startswith("agent:"):
        if (n := relay_space.next_hops(root, to, ticket, reply_to)) is not None:
            body["hops"] = n
    return relay._message(root, to, "file", body, ticket, reply_to, mid)


def send_delegate(
    root: Path,
    target: str,
    title: str,
    text: str,
    checklist: list[str],
    ticket: str | None,
    group: bool = False,
    full: bool = False,
    by: str | None = None,
) -> dict:
    """by: who hands it over (the command's --by, or the detected helper): the ticket's line names them."""
    if full and not ticket:
        raise Refused("--full needs --ticket <id>.")
    if full and group:
        raise Refused("--full and --group do not go together. Use one.")
    to = relay.resolve(root, target)
    _guard_send(root, to, ticket, None)
    if group and ticket and _DRY_RUN.get():
        raise Refused("--dry-run does not preview --group (the group card). Preview without --group.")
    hops = 0  # before the group opens: a talk that waits refuses with nothing done
    if to.startswith("ws_") and tickets.acting_actor(by).startswith("agent:"):
        hops = relay_space.next_hops(root, to, ticket, None) or 0  # a new task answers nothing
    if group and ticket and to.startswith("ws_") and not tickets.is_general(root, ticket):
        # only when asked for (--group): the ticket's group opens and its card is shared with the workspace
        # (chat-groups.md); a workspace that can't join gets the plain delegate, and is not left a member
        from orch import chat_groups

        try:
            return chat_groups.delegate(root, ticket, to, title, text, checklist, hops=hops)
        except Refused:
            pass  # any group-setup refusal: the task still goes, as a plain delegate
    body: dict = {"title": title, "text": text}
    if checklist:
        body["checklist"] = checklist
    if full and ticket:
        # opt-in per send (R3.3): the whole ticket as the same card the group shares, never more
        from orch import chat_groups

        card = chat_groups.card_of_ticket(root, ticket)
        if card is None:
            raise Refused(f"Ticket {ticket} could not be read. Nothing was sent.")
        body["ticket_card"] = chat_groups.fit_card(card)
    elif to.startswith("ws_") and (tl := ticket_line(root, ticket)):
        body["ticket_line"] = tl  # ORCH-3521: the short line by default; the whole card only with --full
    tok = relay._received_token(root, to, "delegate", None)
    if tok:
        body["allow_token"] = tok
    if hops:
        body["hops"] = hops
    m = relay._message(root, to, "delegate", body, ticket, by=tickets.acting_actor(by))
    if ticket and not _DRY_RUN.get():
        _note_delegated(root, ticket, to, m, by)
    return m


def _note_delegated(root: Path, tid: str, to: str, m: dict, by: str | None = None) -> None:
    """The sender's ticket stays the owner: it records who holds a linked copy (ext.relay.delegated) and one
    history line. Bookkeeping: the message goes either way, so an unwritable ticket never fails it.
    by: who handed it over. ORCH-5126: without it a helper that said --by stood there as agent:unknown."""
    who = clean_untrusted(relay.name_of(root, to), 60) or to
    by = by or tickets.current_actor()

    def op(tk):
        r = tk.setdefault("ext", {}).setdefault("relay", {})
        done = r.get("delegated") if isinstance(r.get("delegated"), list) else []
        done.append({"to": to, "message": m["id"], "at": m["created_at"]})
        r["delegated"] = done[-20:]
        tickets.add_history(tk, by, f"Handed to {who}", "relay")

    with contextlib.suppress(Refused, OSError):
        tickets.apply_op(root, tid, op, by=by)


def send_start(
    root: Path, target: str, key: str, text: str, ticket: str | None, by: str | None = None
) -> dict:
    if not re.fullmatch(r"[a-z0-9-]{1,48}", key):
        raise Refused("A start key has lowercase letters, digits and dashes (max 48).")
    to = relay.resolve(root, target)
    _guard_send(root, to, ticket, None)
    body = {"key": key, "text": text}
    tok = relay._received_token(root, to, "start", key)
    if tok:
        body["allow_token"] = tok
    if to.startswith("ws_") and tickets.acting_actor().startswith("agent:"):
        if n := relay_space.next_hops(root, to, ticket, None):
            body["hops"] = n
    return relay._message(root, to, "start", body, ticket, by=tickets.acting_actor(by))


from orch import relay  # noqa: E402  (see the module text above)

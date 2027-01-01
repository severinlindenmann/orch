"""Signed messages on the workspace side: sign what we send, check what we get (ORCH-1202, design ORCH-1198).

The receiver is the decisive gate. It never trusts the relay's own check:

- `seal_outgoing` adds the `envelope` (relay-api.md "Signed messages (v1)") to every message this workspace
  sends, when it has a signing key. `origin` is set here by orch itself: `person` only inside `as_person()`
  (a person's own action) or from the CLI at a terminal outside a helper; everything else is `helper`.
- `gate` runs on every message the relay hands over, before it is saved to .orch/inbox, so nothing downstream
  (inbox handling, Chat import, phone views) ever sees a refused or held message. It verifies the exact signed
  bytes with a key a person accepted, checks that the outer fields equal the signed ones, the `to`, freshness
  and
  the replay list, and for a group copy the author's own signature.
- First contact is trusted (RP3 A, 25 Nov 2026): the relay delivers only between workspaces the admin paired,
  so a valid signature from the key the relay lists for a workspace nobody accepted yet is accepted
  on the spot (by `relay-pairing`) and the message goes through the same checks. The key that is pinned is
  the one `orch relay refresh` took straight from the relay's answer and kept in the guarded home
  (`listed.json`, ORCH-2349), never the copy in the workspace folder (workspaces.json), which helpers and
  other tools can write: when the two differ, or no kept copy exists yet, the message is held and the next
  refresh settles it. A key that CHANGES later,
  or a contact a person took back (`withdraw`), is still held inert in the guarded home until a person
  presses Accept (`accept`). A wrong, missing or invalid signature is never held:
  refused, counted and shown as Not valid.
- The same holds for the writer of a group's line (ORCH-6634): a line the group's owner passes on is let in
  from the first one when the admin lets that writer send texts to this workspace, as for its direct messages.
  A writer the admin did not link to us, a changed key and a contact taken back stay held.
- Everything lives in the guarded orch home (keys/<workspace>/trust.json and held/), outside the workspace
  folder, so no helper, sync or relay can change who is accepted. Seen ids are kept 30 days.

Signed only is on by default (ORCH-2764, the owner: signing is not an option). Every workspace, new or
existing, refuses an unsigned message from another workspace: each one makes and registers its key by itself
when it connects (ORCH-1200), so only an old peer still sends unsigned, and that is refused and counted on its
contact as "needs an orch update", never as forged. Phones are let in unsigned by default for now: a phone
has a key only after it paired again, and it cannot sign an `orch.msg/2` message yet. A person on this
computer can refuse every unsigned message (`orch relay contacts unsigned refuse`, phones too) or let them
in again (`allow`); that choice is kept with `signed_only_by`. No relay flag or message can change it; only a
person (`set_refuse_unsigned`). What the relay itself makes (`RELAY_MADE_TYPES`) always goes through.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import diag, msgsig
from orch.errors import Refused
from orch.text import clean_untrusted

SCHEMA = "orch.trust/1"
# seen ids cover the whole time a message is taken: 30 days of age plus the 5 minutes it may be ahead
SEEN_KEEP_MS = msgsig.MAX_AGE_MS + 2 * msgsig.FUTURE_SKEW_MS
HELD_PER_CONTACT = 50
HELD_TOTAL = 500
# held until the next refresh: the sender's key is not (yet) in our copy of the relay's list (ORCH-2749)
NOT_LISTED = "not_listed"
# a validly signed message from a newer orch with a field this one does not know (ORCH-3713): refused, but
# this side is old, nothing was forged; counted as such, never as Not valid
NEWER_FORMAT = "newer_format"
NO_ENVELOPE = "missing_signature"  # the message carries no envelope of its author
# a sender we know wrote it, but its form breaks the check (ORCH-6807): put aside, never counted as Not valid
UNREADABLE = "unreadable"
_BAD_FORM = (KeyError, TypeError, ValueError, AttributeError, RecursionError)
REFUSED_KEEP = 100
# Made by the relay itself, never signed: a closed list (relay-api.md). None of them is an allow, a person's
# answer, a start or a trust change (test_msgtrust.py checks each).
RELAY_MADE_TYPES = ("refresh-hint", "webhook", "control")
# a held one is never run by itself on Accept: the sender sends it again (start and delegate start work, so
# they count too; outside review, ORCH-1206)
PERSON_ACTIONS = ("allow", "answer", "start", "delegate")
# a refusal that means "forged or changed on the way": counted and shown as Not valid on the contact
NOT_VALID_CODES = {
    "bad_signature",
    "bad_envelope",
    "bad_json",
    "bad_field",
    "wrong_sender",
    "signed_mismatch",
    "missing_signature",
    "author_mismatch",
}
_WS = re.compile(r"ws_[a-z0-9]{10}")
_PEER = re.compile(r"(ws|ph)_[a-z0-9]{10}")
_HIDDEN = re.compile(r"[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]")

_ORIGIN: contextvars.ContextVar[str | None] = contextvars.ContextVar("orch_msg_origin", default=None)


# ---------------------------------------------------------------- origin: person or helper


@contextlib.contextmanager
def as_person(on: bool = True):
    """Inside: what this process signs is a person's own action (dashboard click on this computer, CLI at a
    terminal, an answer proven to come from a person). Helpers have no way to enter it."""
    tok = _ORIGIN.set("person" if on else "helper")
    try:
        yield
    finally:
        _ORIGIN.reset(tok)


def current_origin() -> str:
    o = _ORIGIN.get()
    if o:
        return o
    from orch import tickets

    if tickets.agent_tool() is None and _is_tty():
        return "person"
    return "helper"


def _is_tty() -> bool:
    from orch import term

    return term.is_terminal(sys.stdin)


# ---------------------------------------------------------------- the trust store (guarded orch home)


def _dir(root: Path, create: bool = True) -> Path:
    from orch import home as orch_home

    return orch_home.key_dir(root, create=create)


def _path(root: Path) -> Path:
    return _dir(root) / "trust.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _empty(root: Path | None = None) -> dict:
    # floor: when this list is new on a workspace that already handled messages (a reinstall, a restore, a
    # lost guarded home), anything that acts and was made before now is refused, so an old allow or start
    # cannot be played again. A brand-new workspace has nothing to replay.
    used = root is not None and (root / ".orch" / "inbox-seen.json").exists()
    return {
        "schema": SCHEMA,
        "floor_ms": _now_ms() if used else 0,
        "signed_only": False,  # read only once a person chose (signed_only_by); else the default
        "contacts": {},
        "seen": {},
        "refused": [],
    }


def _load(root: Path) -> dict:
    from orch import home as orch_home

    p = _path(root)
    try:
        raw = orch_home._read_guarded(p)
    except FileNotFoundError:
        return _empty(root)
    except orch_home.LooseFile:
        raise Refused("The list of accepted workspaces has the wrong rights. Fix: orch doctor") from None
    try:
        st = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("The list of accepted workspaces is damaged. Fix: orch doctor") from None
    if not isinstance(st, dict) or st.get("schema") != SCHEMA:
        raise Refused("The list of accepted workspaces is damaged. Fix: orch doctor")
    for k, v in _empty().items():
        # one of ours in the wrong shape is never taken for a fault of the message that is checked
        if type(st.setdefault(k, v)) is not type(v):
            raise Refused("The list of accepted workspaces is damaged. Fix: orch doctor")
    return st


def _save(root: Path, st: dict) -> None:
    from orch import home as orch_home

    orch_home._write_private(_path(root), json.dumps(st, sort_keys=True, separators=(",", ":")) + "\n")


@contextlib.contextmanager
def _state(root: Path):
    """Read-modify-write of trust.json under the key folder's lock."""
    from orch import home as orch_home

    with orch_home._key_lock(_dir(root)):
        st = _load(root)
        yield st
        _save(root, st)


def _contact(st: dict, peer: str) -> dict:
    return st["contacts"].setdefault(peer, {"keys": [], "not_valid": 0})


# a refusal code in plain words, with what to do (orch relay contacts refused)
REFUSED_WORDS = {
    "missing_signature": "unsigned: the sender needs an orch update",
    NEWER_FORMAT: "from a newer orch: update orch on this computer",
    UNREADABLE: "not in a form orch can read",
}

# The shipped default (ORCH-2764). tests/conftest.py turns it off for the older tests that hand over unsigned
# messages; the tests of the default turn it back on.
SIGNED_ONLY_DEFAULT = True


def _refuses_unsigned(st: dict, m: dict) -> bool:
    """Whether an unsigned message `m` is refused here: what a person chose on this computer, else the default
    (refused from a workspace; a phone is let in until phones sign everything)."""
    if st.get("signed_only_by") is not None:
        return bool(st.get("signed_only"))
    return SIGNED_ONLY_DEFAULT and str(m.get("from", "")).startswith("ws_")


def refuse_unsigned(root: Path) -> bool:
    """True when unsigned messages from workspaces are refused (the default, or a person's choice)."""
    try:
        st = _load(root)
    except Refused:
        return True  # a damaged list never opens the door
    return _refuses_unsigned(st, {"from": "ws_"})


def unsigned_choice(root: Path) -> bool | None:
    """What a person chose on this computer (True refuse, False let in), or None: the default."""
    try:
        st = _load(root)
    except Refused:
        return True
    return None if st.get("signed_only_by") is None else bool(st.get("signed_only"))


def set_refuse_unsigned(root: Path, on: bool, by: str) -> dict:
    """This computer's own switch. Only a person changes it (the CLI checks that)."""
    with _state(root) as st:
        st["signed_only"] = bool(on)
        st["signed_only_by"] = {"by": by, "at": _iso(_now_ms())}
    try:
        from orch import rulelog

        rulelog.record(
            root,
            "contacts",
            "Messages that cannot be checked " + ("refused" if on else "let in"),
            by,
            after="Refused" if on else "Let in",
            home=True,
        )
    except Exception:  # noqa: BLE001 - the switch stays set
        pass
    return {"refuse_unsigned": bool(on)}


# ---------------------------------------------------------------- keys: accepted and hinted


def _entry_key(w: dict) -> bytes | None:
    """The usable ed25519 key of one directory entry, else None."""
    sk = w.get("signing_key")
    if not isinstance(sk, dict) or sk.get("alg") != "ed25519":
        return None
    try:
        raw = msgsig.b64url_decode_strict(sk.get("public_key"))
    except ValueError:
        return None
    return raw if msgsig.public_key_ok(raw) else None


def _hint_key(root: Path, peer: str) -> bytes | None:
    """The key the relay lists for `peer` (workspaces.json signing_key). A HINT: only to tell a valid first
    contact (held) from a forgery (refused), and as the key a person accepts after seeing its fingerprint.
    It is never pinned by itself: the file is in the workspace folder (see `_listed_key`)."""
    from orch import relay

    for w in relay._directory(root):
        if w.get("id") == peer:
            return _entry_key(w)
    return None


LISTED = "listed.json"  # in the guarded home's key folder: {schema, at, keys: {<peer>: <hex>}, texts_from}
LISTED_SCHEMA = "orch.listed/1"


def _listed_key(root: Path, peer: str) -> bytes | None:
    """The key the relay listed for `peer` at the last refresh, from the copy in the guarded home. The only
    key first contact pins (ORCH-2349). None: no copy yet, an unreadable one, or no key for this peer."""
    from orch import home as orch_home

    try:
        data = json.loads(orch_home._read_guarded(_dir(root) / LISTED).decode("utf-8"))
        raw = bytes.fromhex(data["keys"][peer])
    except (OSError, ValueError, KeyError, TypeError, Refused):
        return None
    return raw if data.get("schema") == LISTED_SCHEMA and msgsig.public_key_ok(raw) else None


def _listed_texts_from(root: Path) -> list[str] | None:
    """The workspaces the admin lets send texts to this one, as the relay said at the last refresh (guarded
    home, never workspaces.json, which helpers can write). None: no copy that says so yet."""
    from orch import home as orch_home

    try:
        data = json.loads(orch_home._read_guarded(_dir(root) / LISTED).decode("utf-8"))
        ids = data["texts_from"]
    except (OSError, ValueError, KeyError, TypeError, Refused):
        return None
    if data.get("schema") != LISTED_SCHEMA or not isinstance(ids, list):
        return None
    return [x for x in ids if isinstance(x, str)]


def _first_line_key(root: Path, st: dict, author: str, hint: bytes) -> bytes | str:
    """The key to pin for the writer of a group's line nobody accepted yet, whose envelope just verified with
    `hint`, or why the line is held. The relay delivers a direct message only between linked workspaces; here
    the group's owner passes the line on, so the link itself is looked up. A workspace of another company is
    never in a group (only plain texts go there), so it is never pinned by one."""
    c = st["contacts"].get(author) or {}
    if c.get("keys") or c.get("withdrawn"):
        return "author_not_accepted"  # a changed key or a contact taken back: a person decides
    linked = _listed_texts_from(root)
    listed = _listed_key(root, author)
    if linked is None or listed is None or listed != hint:
        return "not_accepted"  # our kept copy does not say it (yet): the next refresh settles it
    return listed if author in linked else "author_not_accepted"


def _pin_first_contact(st: dict, peer: str, key: bytes, now_ms: int) -> None:
    c = _contact(st, peer)
    c["keys"] = [{"pub": key.hex(), "accepted_at": _iso(now_ms), "by": "relay-pairing", "via": "pairing"}]
    c["accepted_after_bad"] = int(c.get("not_valid", 0))


def keep_listed(root: Path, directory: dict, notes: list[dict] | None = None) -> list[dict]:
    """Called by `orch relay refresh` with the directory exactly as the relay answered it (not read back from
    the workspace folder): keep every listed signing key in the guarded home, replacing the last copy. Then
    the first-contact messages that waited for this (held as not_accepted) are checked again from the start.
    Returns the release notes; `notes` gets them one by one, so the caller has them when a later one fails."""
    from orch import home as orch_home

    keys = {}
    for w in [*(directory.get("workspaces") or []), *(directory.get("phones") or [])]:
        if isinstance(w, dict) and _PEER.fullmatch(str(w.get("id", ""))):
            raw = _entry_key(w)
            if raw is not None:
                keys[w["id"]] = raw.hex()
    texts_from = [
        w["id"]
        for w in directory.get("workspaces") or []
        if isinstance(w, dict)
        and _WS.fullmatch(str(w.get("id", "")))
        and isinstance(w.get("accepts_from"), dict)
        and w["accepts_from"].get("text") is True
        and not w.get("partner")
    ]
    d = _dir(root)
    with orch_home._key_lock(d):
        rec = {"schema": LISTED_SCHEMA, "at": _iso(_now_ms()), "keys": keys, "texts_from": texts_from}
        orch_home._write_private(d / LISTED, json.dumps(rec, sort_keys=True) + "\n")
    notes = [] if notes is None else notes
    waiting = held(root)
    for peer in sorted({x["peer"] for x in waiting if x["why"] == "not_accepted" and x["peer"] in keys}):
        release(root, peer, only="not_accepted", notes=notes)
    # group lines held before the admin linked their writer to us, or by an older orch (ORCH-6634)
    st = _load(root)
    for peer in sorted({x["peer"] for x in waiting if x["why"] == "author_not_accepted"} & set(texts_from)):
        # its key may be accepted by now (a direct message came first): each line is checked again as it is
        if peer in keys and not (st["contacts"].get(peer) or {}).get("withdrawn"):
            release(root, peer, only="author_not_accepted", notes=notes)
    # the list is new now: every message that waited for it gets its answer (let in, held for a person, or
    # refused as a forgery), never a second wait (ORCH-2749)
    for peer in sorted({x["peer"] for x in waiting if x["why"] == NOT_LISTED and x["peer"]}):
        start = len(notes)
        for n in release(root, peer, only=NOT_LISTED, notes=notes)[start:]:
            if n["result"] == "refused":  # never silent (relay._pull logs the ones refused on arrival)
                diag.log(
                    "relay.message_refused", "warn", root=root, id=n["id"], sender=peer, code=n.get("why")
                )
    return notes


def not_listed(root: Path) -> list[dict]:
    """Held messages that wait for a refresh of the relay's list (ORCH-2749)."""
    return [x for x in held(root) if x["why"] == NOT_LISTED]


def _accepted(st: dict, peer: str) -> list[bytes]:
    c = st["contacts"].get(peer) or {}
    if c.get("withdrawn"):
        return []
    out = []
    for k in c.get("keys", []):
        with contextlib.suppress(ValueError, TypeError):
            raw = bytes.fromhex(k["pub"])
            if msgsig.public_key_ok(raw):
                out.append(raw)
    return out


def own_id(root: Path) -> str:
    from orch import relay

    return relay._cfg(root)["workspace"]


# ---------------------------------------------------------------- sending


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms_of(created_at: str | None) -> int:
    if created_at:
        with contextlib.suppress(ValueError):
            t = created_at[:-1] + "+00:00" if created_at.endswith("Z") else created_at
            return int(datetime.fromisoformat(t).timestamp() * 1000)
    return _now_ms()


def _question_hash(root: Path, reply_to: str | None) -> tuple[str, str] | None:
    """(question id, sha256 of its signed bytes) of a question we received signed, for an answer."""
    if not reply_to or not re.fullmatch(r"m_[a-z0-9]{16}", reply_to):
        return None
    from orch import net

    q = net.read_json(root / ".orch" / "inbox" / f"{reply_to}.json", None)
    if not isinstance(q, dict) or not isinstance(q.get("envelope"), dict):
        return None
    try:
        signed = msgsig.read_envelope(q["envelope"]).signed
    except msgsig.SigError:
        return None
    qid = (q.get("body") or {}).get("question_id") or (q.get("body") or {}).get("qid")
    if not isinstance(qid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", qid):
        return None
    return qid, hashlib.sha256(signed).hexdigest()


def signed_object(root: Path, msg: dict, origin: str | None = None) -> dict | None:
    """The `msg` object to sign for an outgoing message, or None when this message cannot be signed (then it
    goes out unsigned and a receiver with signed_only refuses it)."""
    o = {
        "v": 1,
        "id": msg["id"],
        "from": msg["from"],
        "to": msg["to"],
        "type": msg["type"],
        "created_ms": _ms_of(msg.get("created_at")),
        "origin": origin or current_origin(),
        "body": msg["body"],
    }
    for k in ("ticket", "reply_to"):
        if msg.get(k):
            o[k] = msg[k]
    b = msg["body"] if isinstance(msg.get("body"), dict) else {}
    if msg["type"] == "file" and {"blob_id", "size", "sha256"} <= set(b):
        o["files"] = [{"blob_id": b["blob_id"], "size": b["size"], "sha256": b["sha256"]}]
    if msg["type"] in msgsig.EXPIRING_TYPES:
        o["expires_ms"] = o["created_ms"] + msgsig.MAX_EXPIRY_MS
    if msg["type"] == "answer":
        qh = _question_hash(root, msg.get("reply_to"))
        if qh is None:
            return None
        o["question_id"], o["question_sha256"] = qh
    return o


def _encode(o: dict) -> bytes | None:
    """The exact bytes, or None when they would not pass the receiver's strict reading (a float, a lone
    surrogate, a too-big body)."""
    try:
        b = json.dumps(o, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        msgsig.check_fields(msgsig.read_strict_json(b))
    except (ValueError, UnicodeEncodeError, msgsig.SigError):
        return None
    return b if len(b) <= msgsig.MAX_SIGNED_BYTES else None


def seal_outgoing(root: Path, msg: dict, origin: str | None = None) -> dict:
    """`msg` with its `envelope`, or unchanged when this workspace has no signing key yet or the message
    cannot be signed. The private key is only touched inside signkey.sign_bytes."""
    from orch import signkey

    try:
        pub = signkey.public_key(root)
    except Refused:
        return msg
    if pub is None:
        return msg
    o = signed_object(root, msg, origin)
    data = _encode(o) if o is not None else None
    if data is None:
        return msg
    sig = signkey.sign_bytes(root, msgsig.signature_input("msg", data))
    env = {"sig_v": 1, "key_id": msgsig.key_id(pub), "signed": msgsig.b64url(data), "sig": msgsig.b64url(sig)}
    return {**msg, "envelope": env}


RESEAL_BEFORE_MS = (
    10 * 60 * 1000
)  # an expiring message this close to its end is signed again before it goes out
RESEAL_MAX_AGE_MS = (
    7 * 24 * 60 * 60 * 1000
)  # older than this in the outbox: not sent, the person sends it again
TOO_OLD_TO_SEND = "It waited too long to go out (more than 7 days). Send it again."


def reseal_expiring(
    root: Path, msg: dict, now_ms: int | None = None, queued_ms: int | None = None
) -> dict | None:
    """ORCH-3711: a delegate, start or allow that waited in .orch/outbox/ (the relay was away) past its hour
    would be refused as expired by the receiver and lost without a word. At flush it is signed again: the
    same signed fields (id, body, origin, reply_to, ...) with only created_ms and expires_ms new. Only bytes
    this workspace's own current key signed are re-signed, read from the signed bytes and never from the
    unsigned outer fields, so this never vouches for anything the key did not sign before; the receiver's
    replay list (from, id) still refuses one it already took. Returns the new message, or None when nothing
    is to change (not expiring, still fresh, not ours to re-sign). Raises Refused(TOO_OLD_TO_SEND) when it
    waited longer than RESEAL_MAX_AGE_MS since `queued_ms` (when it was first saved; a re-signing keeps that
    time, so the age never starts again), else since its signed created_ms."""
    from orch import signkey

    env = msg.get("envelope")
    if not isinstance(env, dict) or msg.get("schema") == V2_SCHEMA:
        return None
    now = _now_ms() if now_ms is None else now_ms
    try:
        e = msgsig.read_envelope(env)
        s = msgsig.read_strict_json(e.signed)
        msgsig.check_fields(s)
    except (msgsig.SigError, ValueError):
        return None
    if s.get("type") not in msgsig.EXPIRING_TYPES or not isinstance(s.get("expires_ms"), int):
        return None
    if now < s["expires_ms"] - RESEAL_BEFORE_MS:
        return None
    try:
        pub = signkey.public_key(root)
    except Refused:
        return None
    if (
        pub is None
        or e.key_id != msgsig.key_id(pub)
        or not msgsig.verify_raw(pub, msgsig.signature_input("msg", e.signed), e.sig)
    ):
        return None
    if (
        min(s["created_ms"], queued_ms if queued_ms is not None else s["created_ms"])
        < now - RESEAL_MAX_AGE_MS
    ):
        raise Refused(TOO_OLD_TO_SEND)
    o = {**s, "created_ms": now, "expires_ms": now + msgsig.MAX_EXPIRY_MS}
    new_env = sign_again(root, env, o)
    return None if new_env is None else {**msg, "created_at": _iso(now), "envelope": new_env}


def sign_again(root: Path, env: dict, fields: dict) -> dict | None:
    """The envelope `env` over new signed `fields`. The caller has checked that our own current key made `env`
    (reseal_expiring, relay_relink.remake). None: they cannot be written in the strict signed form."""
    from orch import signkey

    pub, data = signkey.public_key(root), _encode(fields)
    if pub is None or data is None:
        return None
    sig = signkey.sign_bytes(root, msgsig.signature_input("msg", data))
    return {**env, "key_id": msgsig.key_id(pub), "signed": msgsig.b64url(data), "sig": msgsig.b64url(sig)}


V2_SCHEMA = "orch.msg/2"


def seal_v2(root: Path, msg: dict) -> dict:
    """An `orch.msg/2` message (a read mark, a command's state to the phones) with its `envelope`: the signed
    bytes are the message itself, exactly as sent without the envelope and the host's `seq`
    (contracts/msgsig.md, Signed v2 messages, ORCH-2743; message-standard.md §12.11). Unchanged when this
    workspace has no signing key yet or the message cannot be written in the strict signed form (then a relay
    or phone with signed only refuses it)."""
    from orch import signkey

    if msg.get("schema") != V2_SCHEMA or "envelope" in msg:
        return msg
    try:
        pub = signkey.public_key(root)
    except Refused:
        return msg
    if pub is None:
        return msg
    # the host's `seq` goes on top of the signed bytes, like what a relay adds (message-standard.md §12.11)
    body = {k: v for k, v in msg.items() if k != "seq"}
    try:
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        msgsig.read_strict_json(data)
    except (ValueError, UnicodeEncodeError, msgsig.SigError):
        return msg
    if len(data) > msgsig.MAX_SIGNED_BYTES:
        return msg
    sig = signkey.sign_bytes(root, msgsig.signature_input("msg", data))
    env = {"sig_v": 1, "key_id": msgsig.key_id(pub), "signed": msgsig.b64url(data), "sig": msgsig.b64url(sig)}
    return {**msg, "envelope": env}


PUSH_SCHEMA = "orch.push/1"


def push_group(said: dict) -> dict | None:
    """Who wrote a line of a group, and the group's name (ORCH-6914, contracts/msgsig.md "Who wrote in a
    group"): of a group's message, or of a ticket page whose newest chat line a member wrote. Names only."""
    body = said.get("body") if isinstance(said.get("body"), dict) else {}
    if said.get("kind") == "state":
        state = said.get("state") if isinstance(said.get("state"), dict) else {}
        page = state.get("ticket_view") if isinstance(state.get("ticket_view"), dict) else {}
        lines = [x for x in page.get("history_tail") or [] if isinstance(x, dict) and x.get("chat") is True]
        if said.get("subtype") != "ticket" or not lines or lines[-1].get("role") != "agent":
            return None
        title, who = page.get("title"), lines[-1].get("member")
    else:
        g = body.get("group") if isinstance(body.get("group"), dict) else {}
        title, members = g.get("title"), [x for x in g.get("members") or [] if isinstance(x, dict)]
        who = next((x for x in members if x.get("ws") == body.get("by")), None)
    out = {"title": title, "ws": who.get("ws"), "name": who.get("name")} if isinstance(who, dict) else {}
    return out if out and all(isinstance(x, str) for x in out.values()) else None


def push_copy(root: Path, msg: dict, names: bool = False) -> dict | None:
    """The envelope over what a push may show of a sealed `orch.msg/2` message (ORCH-5809, contracts/msgsig.md
    "Push copy"): the summary and an update's title, nothing else, for the purpose `push` so it can never pass
    as a message. The words are read from the message's signed bytes, and only when this workspace's own key
    made that envelope: a saved outbox file is never taken on its word. None otherwise, or when the message is
    not one the relay pushes. names: the relay takes who wrote in which group too (push_group); a ticket page
    then gets a copy of these names alone."""
    from orch import signkey

    try:
        pub = signkey.public_key(root)
        if pub is None:
            return None
        e = msgsig.read_envelope(msg.get("envelope"))
        if e.key_id != msgsig.key_id(pub) or not msgsig.verify_raw(
            pub, msgsig.signature_input("msg", e.signed), e.sig
        ):
            return None
        said = msgsig.read_strict_json(e.signed)
        group = push_group(said) if names else None
        page = said.get("kind") == "state" and group is not None  # the names alone, never a line's words
        if said.get("schema") != V2_SCHEMA or not (page or said.get("kind") in ("message", "request")):
            return None
        fields = ("id", "from", "created_at", "kind", *(() if page else ("summary",)))
        copy = {"schema": PUSH_SCHEMA, **{k: said.get(k) for k in fields}}
        if group:
            copy["group"] = group
        body = said.get("body")
        upd = body.get("update") if isinstance(body, dict) else None
        if isinstance(upd, dict) and isinstance(upd.get("title"), str):
            copy["update_title"] = upd["title"]
        data = json.dumps(copy, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        msgsig.read_strict_json(data)
        sig = signkey.sign_bytes(root, msgsig.signature_input("push", data))
    except (Refused, ValueError, UnicodeEncodeError, msgsig.SigError):
        return None  # no words on the phone, the message itself still goes
    return {
        "sig_v": 1,
        "key_id": msgsig.key_id(pub),
        "signed": msgsig.b64url(data),
        "sig": msgsig.b64url(sig),
    }


# ---------------------------------------------------------------- receiving: the gate


class Verdict:
    """kind: ok (signed and checked) | plain (unsigned, let through: relay-made, or signed_only is off) |
    duplicate (the same signed message again: ignore) | held (valid first contact, kept until Accept) |
    refused (never handled)."""

    def __init__(self, kind: str, code: str = "", message: dict | None = None, peer: str | None = None):
        self.kind, self.code, self.message, self.peer = kind, code, message, peer
        self.group_copy = (
            False  # refused, but the group's host did send it: only its author did not check out
        )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Verdict({self.kind!r}, {self.code!r})"


def _same_json(a, b) -> bool:
    """Equal as JSON, type for type: Python's True == 1 and 1.0 == 1 never count as the same value."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def _outer_matches(m: dict, s: dict) -> bool:
    """relay-api.md: outer id, from, type, ticket, reply_to, body and a string `to` equal the signed ones."""
    for k in ("id", "from", "type", "ticket", "reply_to", "body"):
        if not _same_json(m.get(k), s.get(k)):
            return False
    return not isinstance(s["to"], str) or m.get("to") == s["to"]


# Fields the signed bytes speak for: what is delivered is the signed value, never the relay's outer copy, and
# an outer copy the signed bytes do not have is dropped (outside review, ORCH-1206).
_SIGNED_SAYS = (
    "v",
    "id",
    "from",
    "type",
    "ticket",
    "reply_to",
    "body",
    "question_id",
    "question_sha256",
    "expires_ms",
    "files",
    "origin",
    "created_ms",
    "ext",  # only the signed one goes on, never an `ext` the relay's JSON carries
)


def _from_signed(m: dict, s: dict, me: str) -> dict:
    out = dict(m)
    for k in _SIGNED_SAYS:
        if k in s:
            out[k] = s[k]
        else:
            out.pop(k, None)
    # a string `to` was compared above; a group's signed `to` names the group, so the copy here is ours
    out["to"] = s["to"] if isinstance(s.get("to"), str) else me
    return out


_CHAT = re.compile(r"c_[a-z0-9]{16}")
_MID = re.compile(r"m_[a-z0-9]{16}")
# what the relay adds to an `orch.msg/2` message on delivery, outside the sender's signed bytes
# (message-standard.md §3.2, §12.3; the same list as onesend.RELAY_ADDED)
_RELAY_ADDED_V2 = ("envelope", "via", "relay", "seq")


def _is_ws_v2(m: dict) -> bool:
    """An `orch.msg/2` message another workspace wrote (a command, or the state of an item or a command)."""
    return m.get("schema") == V2_SCHEMA and bool(_WS.fullmatch(str(m.get("from", ""))))


def _created_ms_v2(s: dict) -> int:
    at = s.get("created_at")
    if not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z", at):
        raise msgsig.SigError("bad_field", "created_at")
    try:
        return int(datetime.fromisoformat(at[:-1] + "+00:00").timestamp() * 1000)
    except ValueError:
        raise msgsig.SigError("bad_field", "created_at") from None


def _check_v2(m: dict, env, keys: dict[str, list[bytes]], now_ms: int, me: str) -> dict:
    """The receiver's checks for a workspace's signed `orch.msg/2` message (contracts/msgsig.md, Signed v2
    messages; ORCH-2872): the signed bytes are the message itself, exactly as sent without `envelope`. In the
    order of the v1 table: envelope, a key a person accepted, the signature, the strict reading, `schema` and
    `id`, signed `from` = the contact whose key verified, never from ourselves, a `to` that is ours, and
    freshness. Then the outer message must say exactly what was signed; only what the relay adds on delivery
    may come on top. A `state` may also be a copy the relay fanned out (§12.1: `to` is `person` or the chat);
    it only updates what is shown and never asks for anything. Returns the signed message and `created_ms`."""
    e = msgsig.read_envelope(env)
    cands = [(o, k) for o, ks in keys.items() for k in ks if msgsig.key_id(k) == e.key_id]
    if not cands:
        raise msgsig.SigError("unknown_key")
    data = msgsig.signature_input("msg", e.signed)
    owners = {o for o, k in cands if msgsig.verify_raw(k, data, e.sig)}
    if not owners:
        raise msgsig.SigError("bad_signature")
    try:
        s = msgsig.read_strict_json(e.signed)
    except ValueError as err:
        raise msgsig.SigError("bad_json", str(err)) from None
    if s.get("schema") != V2_SCHEMA:
        raise msgsig.SigError("bad_field", "schema")  # a v1 signed object never passes as v2
    if not isinstance(s.get("id"), str) or not _MID.fullmatch(s["id"]):
        raise msgsig.SigError("bad_field", "id")
    if s.get("from") not in owners:
        raise msgsig.SigError("wrong_sender")
    if s["from"] == me:
        raise msgsig.SigError("from_self")
    to = s.get("to")
    fanned = s.get("kind") == "state" and (to == "person" or (isinstance(to, str) and _CHAT.fullmatch(to)))
    if to != me and not fanned:
        raise msgsig.SigError("wrong_to")
    created_ms = _created_ms_v2(s)
    if created_ms > now_ms + msgsig.FUTURE_SKEW_MS:
        raise msgsig.SigError("future")
    if created_ms < now_ms - msgsig.MAX_AGE_MS:
        raise msgsig.SigError("too_old")
    if not _same_json({k: v for k, v in m.items() if k not in _RELAY_ADDED_V2}, s):
        raise msgsig.SigError("signed_mismatch")
    return {**s, "created_ms": created_ms}


def _check(root: Path, st: dict, m: dict, env, keys: dict[str, list[bytes]], now_ms: int, me: str) -> dict:
    """msgsig.receiver_check with our own replay rule (done by the caller) + the outer-field rule. A
    workspace's `orch.msg/2` message has its own checks (`_check_v2`): its signed bytes are not a v1 `msg`."""
    if _is_ws_v2(m):
        return _check_v2(m, env, keys, now_ms, me)
    s = msgsig.receiver_check(env, me=me, accepted=keys, now_ms=now_ms)
    if not _outer_matches(m, s):
        raise msgsig.SigError("signed_mismatch")
    if s["type"] == "allow" and s["origin"] != "person":
        raise msgsig.SigError("not_person")  # an allow is a person's action, never a helper's
    if s["type"] in msgsig.EXPIRING_TYPES and s["created_ms"] < st.get("floor_ms", 0):
        raise msgsig.SigError("before_floor")
    return s


LATE = "expired"  # _try_hint: the listed key signed it, but its hour is over


def _try_hint(root: Path, st: dict, m: dict, env, peer: str, now_ms: int, me: str) -> str | None:
    """A key not accepted: does it verify with the key the relay lists for `peer`? Returns the held reason,
    LATE (then it is refused as expired), or None (then it is refused as an unknown key)."""
    hint = _hint_key(root, peer)
    if hint is None:
        return None
    c = st["contacts"].get(peer) or {}
    try:
        _check(root, st, m, env, {peer: [hint]}, now_ms, me)
    except msgsig.SigError as e:
        # a first contact made with the listed key, only too late: refused as late like an accepted
        # sender's, so the sender hears Not started (ORCH-5606); never for a changed key or a withdrawn one
        return LATE if e.code == "expired" and not c.get("keys") and not c.get("withdrawn") else None
    if c.get("withdrawn"):
        return "withdrawn"
    # ORCH-2154 (owner): every key change reads Changed, like the phone. The workspace cannot tell a change
    # the old key vouched for from one without it (the relay keeps that statement), so it never says which.
    return "changed" if c.get("keys") else "not_accepted"


def _read_fine(st: dict, peer: str, *hints: str) -> None:
    """ORCH-5613: the "needs an orch update" and "from a newer orch" hints end once they are no longer true:
    a message of `peer` verified and was read (both sides are up to date), or a person accepted its key (it
    has one, so it signs). The refusals themselves stay on the refused list."""
    c = st["contacts"].get(peer)
    for h in hints if c else ():
        c.pop(h, None)
        c.pop(f"last_{h}", None)


def _refuse(
    st: dict, m: dict, code: str, peer: str | None = None, newer: bool = False, host_old: bool = False
) -> Verdict:
    """`host_old`: a group's host, which is known, left the author's envelope out. Nobody forged anything and
    the author did nothing wrong: the host needs the update (ORCH-6736)."""
    frm = str(m.get("from", ""))
    who = frm if host_old else peer or frm
    if code == "bad_field" and newer:
        code = NEWER_FORMAT
    rec = {
        "at": _iso(_now_ms()),
        "from": clean_untrusted(frm, 40),
        "id": clean_untrusted(str(m.get("id")), 40),
    }
    rec["code"] = code
    if peer and peer != frm:
        rec["author"] = peer
    st["refused"] = [*st.get("refused", []), rec][-REFUSED_KEEP:]
    if code == "missing_signature" and _PEER.fullmatch(who) and (host_old or not _accepted(st, who)):
        # an old peer that does not sign yet (ORCH-2764): it needs an update, it forged nothing. A peer whose
        # key was accepted and that suddenly sends unsigned stays Not valid (the signature may be stripped).
        c = _contact(st, who)
        c["unsigned"] = int(c.get("unsigned", 0)) + 1
        c["last_unsigned"] = rec["at"]
        return Verdict("refused", code, m, who)
    if code == NEWER_FORMAT and _PEER.fullmatch(who):
        # only reached after the signature verified with a key this side accepted for `who` (the fields are
        # read after the signature; a first contact's key that fails is unknown_key): the sender signed it
        c = _contact(st, who)
        c["newer"] = int(c.get("newer", 0)) + 1
        c["last_newer"] = rec["at"]
        return Verdict("refused", code, m, who)
    if code in NOT_VALID_CODES and _PEER.fullmatch(frm):
        # a group's line that does not fit its writer's envelope: the owner signed that line, so it counts
        # against the owner, never against the member it names (ORCH-6807)
        c = _contact(st, frm)
        c["not_valid"] = int(c.get("not_valid", 0)) + 1
        c["last_bad"] = {"at": rec["at"], "code": code}
    return Verdict("refused", code, m, who)


def _group_author(root: Path, st: dict, m: dict, now_ms: int, hold_unlisted: bool = False) -> Verdict | None:
    """A group copy the host passed on from a member: the member's own envelope rides in body.author and must
    verify with a key we accepted for that member (or, for its first line, the listed key of a member linked
    with us: _first_line_key), name the host as `to`, carry the same group, text and id, and the member must
    be in the member list the host signed. None = fine (or not a member's copy)."""
    from orch import chat_groups, phone_view

    b = m.get("body") or {}
    g = b.get("group") if isinstance(b.get("group"), dict) else None
    if g is None:
        return None
    o = b.get("origin") if isinstance(b.get("origin"), dict) else None
    host, by = m.get("from"), b.get("by")
    # a copy that names a member as its author is that member's words: `by` and `origin.from` must agree, and
    # a copy cannot drop `origin` to dodge the author check
    if isinstance(by, str) and _WS.fullmatch(by) and by != host and (o is None or o.get("from") != by):
        return _refuse(st, m, "author_mismatch", by)
    if "members" in g and not _members_readable(g["members"]):
        return _refuse(st, m, UNREADABLE)
    if o is None:
        return None
    author = o.get("from")
    if isinstance(author, str) and _WS.fullmatch(author) and author != host and by != author:
        return _refuse(st, m, "author_mismatch", author)
    if not isinstance(author, str) or not _WS.fullmatch(author) or author == host:
        return None  # the host's own words (its signature is the outer one) or a phone's (relay-made today)
    if b.get("own_seq") is True and m.get("type") == "text" and chat_groups.valid_seq(g.get("seq")):
        if author == own_id(root):
            # the host's stub for our own message (chat-groups.md §2): only the number it took counts, its
            # words are never shown (chat_groups._own_seq), so it needs no author signature (ORCH-6617)
            return None
    env = b.get("author")
    if env is None:
        return _refuse(st, m, "missing_signature", author, host_old=True)
    keys, first = _accepted(st, author), None
    try:
        if not keys:
            raise msgsig.SigError("unknown_key")
        s = msgsig.verify(env, "msg", [(author, k) for k in keys])[1]
    except msgsig.SigError as e:
        if e.code == "unknown_key":
            hint = _hint_key(root, author)
            try:
                if hint is None:
                    raise
                s = msgsig.verify(env, "msg", [(author, hint)])[1]
            except msgsig.SigError:
                if hold_unlisted:  # a member that joined after our last refresh (ORCH-2749)
                    return Verdict("held", NOT_LISTED, m, author)
                return _refuse(st, m, "unknown_key", author)
            if not _author_bound(s, m, host, author, g, o, chat_groups, phone_view):
                return _refuse(st, m, "author_mismatch", author)
            stale = _author_stale(s, now_ms)
            if stale:
                return _refuse(st, m, stale, author)
            first = _first_line_key(root, st, author, hint)
            if isinstance(first, str):
                return Verdict("held", first, m, author)
        else:
            return _refuse(st, m, e.code, author, e.newer)
    if not _author_bound(s, m, host, author, g, o, chat_groups, phone_view):
        return _refuse(st, m, "author_mismatch", author)
    stale = _author_stale(s, now_ms)
    if stale:
        return _refuse(st, m, stale, author)
    # one member message is one group copy for us: the host cannot hand the same words over again under a
    # new copy id
    akey = f"author:{author}/{s['id']}"
    if st["seen"].get(akey, [0, m.get("id")])[1] != m.get("id"):
        return _refuse(st, m, "replayed", author)
    st["seen"][akey] = [s["created_ms"], m.get("id"), now_ms]
    if first is not None:
        _pin_first_contact(st, author, first, now_ms)  # last: only a line that passed every check
    _read_fine(st, author, "unsigned", "newer")
    return None


def from_person(m: dict) -> bool:
    """Whether a checked message was signed as its sender's person's own words (`signed` is set only by
    check_incoming)."""
    return (m.get("signed") or {}).get("origin") == "person"


def _members_readable(members) -> bool:
    return isinstance(members, list) and all(
        isinstance(x, dict) and isinstance(x.get("ws"), str) for x in members
    )


def _author_stale(s: dict, now_ms: int) -> str | None:
    if s["created_ms"] > now_ms + msgsig.FUTURE_SKEW_MS:
        return "future"
    if "expires_ms" in s and now_ms >= s["expires_ms"]:
        return "expired"
    if s["created_ms"] < now_ms - msgsig.MAX_AGE_MS:
        return "too_old"
    return None


def _author_fields_match(s: dict, b: dict, chat_groups) -> bool:
    """The member's own fields the host passes on (`via`, `task`, `update`) come from its signed body."""
    from orch import tickets

    sb = s.get("body") or {}
    # news about members, the ticket card and the rest only the host says: it says them in its own name, never
    # on a line a member signed (ORCH-6757)
    if any(k in b for k in chat_groups.HOST_ONLY if k != "origin"):
        return False
    if b.get("via") == tickets.PERSON_VIA and (
        sb.get("via") != tickets.PERSON_VIA or s["origin"] != "person"
    ):
        return False  # "written by the person" only when the member signed it as its person's own words
    if s["type"] == "answer":  # passed on as a quiet text: the host marks it, nothing else is added
        added = [k for k in ("task", "mentions") if b.get(k) is not None]
        return not added and b.get("update") == {"kind": "note"}
    named, signed = b.get("mentions"), sb.get("mentions")
    if named is not None:  # the host may leave out who is gone, never name one more
        if not isinstance(named, list) or not isinstance(signed, list) or any(x not in signed for x in named):
            return False
    t, st_ = b.get("task"), sb.get("task")
    if t is not None:
        if not isinstance(t, dict) or not isinstance(st_, dict):
            return False
        # whose task it is and its ticket there are the member's too; only a title it left out is the host's
        if any(
            t.get(k) != st_.get(k) for k in ("delegate", "status", "ws", "ticket", "key", "question_message")
        ):
            return False
        if st_.get("title") and t.get("title") != chat_groups._line(st_["title"], chat_groups.TITLE_MAX):
            return False
    u, su = b.get("update"), sb.get("update")
    if u is not None:
        if not isinstance(u, dict) or not isinstance(su, dict) or u.get("kind") != su.get("kind"):
            return False
        if "title" in u and u["title"] != chat_groups._line(su.get("title") or "", chat_groups.TITLE_MAX):
            return False
    return True


def _author_file_match(s: dict, b: dict, phone_view) -> bool:
    """A member's file the host passes on: the very bytes, name and title the member signed. Only the blob is
    another one (the host's own upload: a blob is open to its receivers only)."""
    from orch import relay

    sb, share = s.get("body") or {}, b.get("share")
    try:
        name = relay.safe_name(phone_view.redact(str(sb.get("name", "file"))))[:120] or "file"
    except Refused:
        return False
    return (
        _same_json([b.get("sha256"), b.get("size")], [sb.get("sha256"), sb.get("size")])
        and isinstance(b.get("sha256"), str)
        and b.get("name") == name
        and isinstance(share, dict)
        and share.get("title") == b.get("text")
    )


def _author_bound(s, m, host, author, g, o, chat_groups, phone_view) -> bool:
    sb = s.get("body") or {}
    sg = sb.get("group") if isinstance(sb.get("group"), dict) else {}
    members = {x.get("ws") for x in g.get("members", []) if isinstance(x, dict)}
    # a member's answer to a question of the group goes on as a text with the answer's words
    answer = s["type"] == "answer" and m.get("type") == "text"
    said = str(sb.get("answer" if answer else "text", ""))
    shown = phone_view.redact(clean_untrusted(said, chat_groups.TEXT_MAX))[: chat_groups.TEXT_MAX]
    return (
        s["from"] == author
        and (answer or s["type"] == m.get("type"))
        and (s["type"] != "file" or _author_file_match(s, m.get("body") or {}, phone_view))
        and s["to"] == host
        and s["id"] == o.get("id")
        and sg.get("id") == g.get("id")
        and author in members
        and (shown or "-") == (m.get("body") or {}).get("text")
        and _author_fields_match(s, m.get("body") or {}, chat_groups)
    )


_DEVICE = re.compile(r"ph_[a-z0-9]{10}")
# a device's v2 write the owner checks again itself before it acts (onesend.device_answer, commands.decide)
_RECHECKED = (("message", "answer"), ("message", "decision"))


def _fanout_v2(root: Path, m: dict, env) -> str | None:
    """Two `orch.msg/2` messages of the relay fan-out (message-standard.md §12, ORCH-2833) the v1 checks below
    cannot read. Only when the relay serves §12 (else None: the v1 gate decides, as before):

    - a device's signed write: its `envelope` is the device's own signature (purpose `msg`) over the message
      itself (relay-api.md "Device signature"), not a workspace's v1 envelope. An answer or decision goes
      on with its envelope intact to the owner's re-check (§12.3: checked against the device key a person
      accepted here before anything is used; a failed check is told to every device). Any other write is
      checked here the same way and refused when it fails.
    - a `state` `item` the relay wrote itself (`relay: {settled}`, D1): the relay is its author, like
      RELAY_MADE_TYPES; no sender may write `relay` (the relay refuses it). About an item this workspace owns
      it only shows "· sent" until this workspace's own state replaces it. About another
      workspace's item (a copy the relay fans out to the chat's other workspaces, §12.1) nothing here uses
      it (onesend.note_relay_state); it is not that workspace's message, so it never counts against its
      contact as unsigned or Not valid (ORCH-2872).
    """
    if m.get("schema") != "orch.msg/2":
        return None
    from orch import onesend

    if not onesend.serves(root):
        return None
    frm = str(m.get("from", ""))
    if isinstance(env, dict) and _DEVICE.fullmatch(frm):
        if (m.get("kind"), m.get("subtype")) in _RECHECKED:
            return "device_v2"
        why = onesend.device_signature(root, m)
        return "device_v2" if why == "ok" else f"refused:{why}"
    if (
        env is None
        and m.get("kind") == "state"
        and m.get("subtype") == "item"
        and isinstance(m.get("relay"), dict)
        and _WS.fullmatch(frm)
    ):
        return "relay_state"
    return None


def _device_first_contact(root: Path, m: dict, env, now_ms: int) -> str | None:
    """A device's signed `orch.msg/2` write when nobody accepted a key for that device yet (ORCH-2949): the
    same first-contact rule as for a workspace (RP3 A). The admin's pairing tied the key to the device, so the
    key the relay listed at our last refresh (kept in the guarded home, ORCH-2349) is accepted on the spot,
    but only when the signature verifies with it. Returns "pinned", NOT_LISTED (our kept list does not vouch
    for this key yet: the device may have paired after our last refresh), or None (nothing to do: a key is
    accepted, changed or withdrawn, or the signature is not valid; the usual checks refuse it)."""
    frm = str(m.get("from", ""))
    try:
        e = msgsig.read_envelope(env)
    except msgsig.SigError:
        return None
    with _state(root) as st:
        c = st["contacts"].get(frm) or {}
        if c.get("keys") or c.get("withdrawn"):
            return None
        listed = _listed_key(root, frm)
        if listed is None or listed != _hint_key(root, frm) or msgsig.key_id(listed) != e.key_id:
            return NOT_LISTED
        if not msgsig.verify_raw(listed, msgsig.signature_input("msg", e.signed), e.sig):
            return None
        _pin_first_contact(st, frm, listed, now_ms)
        return "pinned"


def check_incoming(
    root: Path,
    m: dict,
    now_ms: int | None = None,
    *,
    hold_unlisted: bool = False,
    relay_ms: int | None = None,
) -> Verdict:
    """The receiver's whole decision for one message from the relay (`_check_incoming`). A message whose form
    breaks the check is refused as UNREADABLE: it never stops the ones behind it (ORCH-6807)."""
    try:
        return _check_incoming(root, m, now_ms, hold_unlisted=hold_unlisted, relay_ms=relay_ms)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise  # a damaged file on this computer, never the message
    except _BAD_FORM as e:
        diag.error("relay.message_unreadable", e, root=root, id=str(m.get("id")))
        with _state(root) as st:
            return _refuse(st, {k: v for k, v in m.items() if k != "refused"}, UNREADABLE)


def _check_incoming(
    root: Path, m: dict, now_ms: int | None, *, hold_unlisted: bool, relay_ms: int | None
) -> Verdict:
    """The decision itself (see the module text).
    hold_unlisted (the relay pull only): a message whose key our copy of the relay's list does not vouch for
    yet is held as `not_listed` instead of refused. The sender may have joined after our last refresh
    (ORCH-2749): the pull refreshes at once and the refresh checks it again from the start (`keep_listed`),
    then it is let in or refused. Nothing in a not_listed message is verified, so nothing reads or runs it.
    relay_ms: the relay's own time when it handed the message over. A computer that just woke can be an hour
    behind (ORCH-5840), so a message is judged by the later of the two clocks; everything written down here
    keeps our own, so a wrong time from a relay never empties the replay list."""
    now_ms = _now_ms() if now_ms is None else now_ms
    judged_ms = max(now_ms, relay_ms or 0)
    # our own mark for a line we did not take (group_authors.refused_notice): never from outside, on no way in
    m = {k: v for k, v in m.items() if k != "refused"}
    typ, frm = m.get("type"), str(m.get("from", ""))
    env = m.get("envelope")
    fan = _fanout_v2(root, m, env)
    if fan is not None and isinstance(env, dict) and _DEVICE.fullmatch(frm):
        # a newly paired device: learn its key before anything checks it (ORCH-2949, like ORCH-2749)
        first = _device_first_contact(root, m, env, now_ms)
        if first == NOT_LISTED and hold_unlisted:
            return Verdict("held", NOT_LISTED, m, frm)
        if first == "pinned":
            fan = _fanout_v2(root, m, env)
    if fan is not None:
        if fan.startswith("refused:"):
            with _state(root) as st:
                return _refuse(st, m, fan.split(":", 1)[1])
        return Verdict("plain", fan, {k: v for k, v in m.items() if k != "signed"})
    me = own_id(root) if env is not None else ""
    with _state(root) as st:
        # nothing unverified may look verified downstream: no `signed` and no group author on a plain message
        plain = {k: v for k, v in m.items() if k != "signed"}
        if isinstance(plain.get("body"), dict) and "author" in plain["body"]:
            plain["body"] = {k: v for k, v in plain["body"].items() if k != "author"}
        if typ in RELAY_MADE_TYPES and env is None:
            return Verdict("plain", "relay_made", plain)
        if env is None:
            if _refuses_unsigned(st, m):
                return _refuse(st, m, "missing_signature")
            return Verdict("plain", "unsigned", plain)
        if not _PEER.fullmatch(frm):
            return _refuse(st, m, "wrong_sender")
        try:
            s = _check(root, st, m, env, {frm: _accepted(st, frm)}, judged_ms, me)
        except msgsig.SigError as e:
            if e.code != "unknown_key":
                return _refuse(st, m, e.code, newer=e.newer)
            why = _try_hint(root, st, m, env, frm, judged_ms, me)
            if why == LATE:
                return _refuse(st, m, "expired")
            if why is None and hold_unlisted:
                return Verdict("held", NOT_LISTED, m, frm)
            if why is None:
                return _refuse(st, m, e.code)
            if why != "not_accepted":
                return Verdict("held", why, m, frm)  # a changed key or a withdrawn contact stays held
            # First contact: the admin paired the two workspaces on the relay (the relay delivers only between
            # paired ones), so the key it lists is trusted at once (RP3 A, 25 Nov 2026). The signature was
            # just verified with that key; the same checks (to, freshness, replay) run on it below.
            # Pinned is only the key refresh kept in the guarded home (ORCH-2349): a workspaces.json that
            # says another key, or no kept copy yet, holds the message until the next refresh.
            hint = _listed_key(root, frm)
            if hint is None or hint != _hint_key(root, frm):
                return Verdict("held", "not_accepted", m, frm)
            _pin_first_contact(st, frm, hint, now_ms)
            try:
                s = _check(root, st, m, env, {frm: [hint]}, judged_ms, me)
            except msgsig.SigError as e2:  # pragma: no cover - verified a moment ago by _try_hint
                return _refuse(st, m, e2.code)
        signed = msgsig.read_envelope(env).signed
        digest = hashlib.sha256(signed).hexdigest()
        if _is_ws_v2(m):
            # what goes on is what was signed, plus the relay's own delivery notes. Never `relay`: only the
            # relay's own unsigned state carries it (`_fanout_v2`), a workspace's signed message never does
            out = {k: v for k, v in s.items() if k != "created_ms"}
            out.update({k: m[k] for k in ("via", "seq") if k in m})
        else:
            out = _from_signed(m, s, me)
            # a phone whose clock is ahead (ORCH-5840): its text stands at the time it came, not in the future
            ahead = s["created_ms"] > judged_ms + msgsig.FUTURE_SKEW_MS
            out["created_at"] = _iso(judged_ms if ahead else s["created_ms"])
            out["signed"] = {
                "origin": s["origin"],
                "created_ms": s["created_ms"],
                "key_id": env.get("key_id"),
            }
            if "expires_ms" in s:
                out["signed"]["expires_ms"] = s["expires_ms"]
            if s["type"] == "answer":  # the question it answers, by id and signed bytes (relay._answer_asked)
                out["signed"]["question_id"] = s.get("question_id")
                out["signed"]["question_sha256"] = s.get("question_sha256")
        key = f"{frm}/{s['id']}"
        old = st["seen"].get(key)
        if old is not None:
            if old[1] == digest:
                # the relay sent it again (a lost ack); "dropped": a held person action that is never run
                return Verdict("duplicate", "dropped" if old[3:] == ["dropped"] else "seen", out, frm)
            return _refuse(st, m, "replayed")
        try:
            ga = _group_author(root, st, m, judged_ms, hold_unlisted)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise
        except _BAD_FORM as e:  # the owner's envelope checked out: the line's number in the group counts
            diag.error("relay.message_unreadable", e, root=root, id=str(m.get("id")))
            ga = _refuse(st, m, UNREADABLE)
        if ga is not None:
            ga.group_copy = ga.kind == "refused"
            return ga
        st["seen"][key] = [s["created_ms"], digest, now_ms]  # marked before anything acts
        cut = now_ms - SEEN_KEEP_MS
        st["seen"] = {k: v for k, v in st["seen"].items() if max(v[0], v[2]) >= cut}
        _read_fine(st, frm, "unsigned", "newer")
        return Verdict("ok", "", out, frm)


# ---------------------------------------------------------------- held messages


def _held_dir(root: Path) -> Path:
    from orch import home as orch_home

    d = _dir(root) / "held"
    if not d.exists():
        d.mkdir(mode=0o700)
    if d.is_symlink():
        raise Refused("The held messages folder is a link. Not using it.")
    orch_home._check_dir(d)
    return d


def hold(root: Path, v: Verdict) -> None:
    """Keep a held message inert in the guarded home (bounded per contact and in total, oldest dropped)."""
    from orch import home as orch_home

    m = v.message or {}
    mid = str(m.get("id", ""))
    if not re.fullmatch(r"m_[a-z0-9]{16}", mid):
        return
    d = _held_dir(root)
    f = d / f"{mid}.json"
    if f.exists():
        with contextlib.suppress(OSError, ValueError, Refused):
            old = json.loads(orch_home._read_guarded(f).decode("utf-8"))
            if (old.get("message") or {}).get("from") != m.get("from"):
                return  # an id another sender's held message already has: never overwritten
    rec = {"peer": v.peer, "why": v.code, "at": _now_ms(), "message": m}
    orch_home._write_private(f, json.dumps(rec) + "\n")
    items = held(root)
    mine = [x for x in items if x["peer"] == v.peer]
    for x in mine[: max(0, len(mine) - HELD_PER_CONTACT)] + items[: max(0, len(items) - HELD_TOTAL)]:
        with contextlib.suppress(OSError):
            (d / f"{x['id']}.json").unlink()


def held(root: Path, peer: str | None = None) -> list[dict]:
    """Held messages, oldest first: [{id, peer, why, at, type}] (the content stays inert, not shown here)."""
    from orch import home as orch_home

    out = []
    try:
        d = _held_dir(root)
    except Refused:
        return out
    for f in d.glob("m_*.json"):
        try:
            rec = json.loads(orch_home._read_guarded(f).decode("utf-8"))
        except (OSError, ValueError, Refused):
            continue
        if peer and rec.get("peer") != peer:
            continue
        msg = rec.get("message") or {}
        out.append(
            {
                "id": f.stem,
                "peer": rec.get("peer"),
                "why": rec.get("why"),
                "at": rec.get("at", 0),
                "type": msg.get("type"),
            }
        )
    return sorted(out, key=lambda x: (x["at"], x["id"]))


def release(root: Path, peer: str, only: str | None = None, notes: list[dict] | None = None) -> list[dict]:
    """After Accept: every held message of `peer` is checked again from the start (signature, to, freshness,
    replay). The ones that pass are saved to .orch/inbox for the normal handling; a held person action (an
    allow or an answer) is dropped, never run by itself: the sender sends it again. Returns notes.
    only: just the ones held for this reason (a refresh settles first contacts, nothing a person must see)."""
    from orch import group_authors, net
    from orch import home as orch_home

    notes = [] if notes is None else notes
    d = _held_dir(root)
    for x in held(root):
        f = d / f"{x['id']}.json"
        try:
            rec = json.loads(orch_home._read_guarded(f).decode("utf-8"))
        except (OSError, ValueError, Refused):
            continue
        m = rec.get("message") if isinstance(rec, dict) else None
        if not isinstance(m, dict):
            continue
        # body and body.origin are the sender's JSON: any shape, never a crash of another contact's Accept
        body = m.get("body") if isinstance(m.get("body"), dict) else {}
        origin = body.get("origin") if isinstance(body.get("origin"), dict) else {}
        author = origin.get("from")
        if rec.get("peer") != peer and author != peer:
            continue
        if only is not None and rec.get("why") != only:
            continue
        # settled by a refresh a moment after it came (only): the same as pinned on arrival, nothing is stale
        # a held v2 command starts work like a delegate or start: the same rule
        command = m.get("schema") == V2_SCHEMA and m.get("kind") == "command"
        if only is None and (m.get("type") in PERSON_ACTIONS or command):
            _tombstone(root, m)  # the same signed bytes sent again later are a duplicate, never run
            f.unlink(missing_ok=True)
            notes.append(
                {"id": x["id"], "result": "dropped", "why": "a held person action is never run by itself"}
            )
            continue
        v = check_incoming(root, m)
        # "plain" here is only a device's v2 write (device_v2): the owner re-checks it when it handles it
        if v.kind == "ok" or (v.kind == "plain" and v.code == "device_v2"):
            dest = root / ".orch" / "inbox" / f"{x['id']}.json"
            if not inbox_slot_free(dest, m):
                notes.append({"id": x["id"], "result": "refused", "why": "id_taken"})
            else:
                net.write_json(dest, v.message)
                notes.append({"id": x["id"], "result": "released"})
            f.unlink(missing_ok=True)
        elif v.kind == "held":
            f.unlink(missing_ok=True)
            hold(root, v)  # another key still missing (a group copy whose author nobody accepted)
            notes.append({"id": x["id"], "result": "still held", "why": v.code})
        else:
            f.unlink(missing_ok=True)
            notes.append({"id": x["id"], "result": v.kind, "why": v.code})
            notice = group_authors.notice_for(root, m, v)
            dest = root / ".orch" / "inbox" / f"{x['id']}.json"
            if notice is not None and not dest.exists():  # its number is used up, as on arrival (ORCH-6807)
                net.write_json(dest, notice)
                notes[-1]["notice"] = True
            if only is not None and v.kind == "refused" and v.code == "expired":
                notes[-1]["message"] = m  # the refresh tells its sender Not started (relay._after_release)
    return notes


def _tombstone(root: Path, m: dict) -> None:
    """Mark a dropped held message seen (by its signed bytes), so a resend of it is only a duplicate."""
    env = m.get("envelope")
    try:
        signed = msgsig.read_envelope(env).signed
    except msgsig.SigError:
        return
    now = _now_ms()
    with _state(root) as st:
        st["seen"].setdefault(
            f"{m.get('from')}/{m.get('id')}", [now, hashlib.sha256(signed).hexdigest(), now, "dropped"]
        )


def inbox_slot_free(dest: Path, m: dict) -> bool:
    """A saved message with this id from another sender is never replaced (ids are not per sender on disk)."""
    from orch import net

    old = net.read_json(dest, None) if dest.exists() else None
    return not isinstance(old, dict) or old.get("from") == m.get("from")


# ---------------------------------------------------------------- Accept, withdraw, the list


def _own_name(name: str | None) -> str | None:
    """The person's own name for a contact (ORCH-1203): one plain line, at most 60 characters; empty = the
    relay's name."""
    if name is None:
        return None
    if _HIDDEN.search(str(name)):
        raise Refused("Use plain text for the name, on one line.")
    n = " ".join(str(name).split())
    if len(n) > 60:
        raise Refused("A name has at most 60 characters.")
    return n


def accept(
    root: Path, peer: str, by: str, via: str, fingerprint: str | None = None, name: str | None = None
) -> dict:
    """A person accepts `peer`'s key: the one the relay lists now, after they saw its fingerprint. With
    `fingerprint` it must be that one (so a key swapped meanwhile is never the one accepted). `name` is the
    person's own name for the contact (empty keeps the relay's name)."""
    own = _own_name(name)
    if not _PEER.fullmatch(peer):
        raise Refused("Accept takes a workspace or phone id (ws_… or ph_…).")
    if peer == own_id(root):
        raise Refused("This is this workspace itself.")
    raw = _hint_key(root, peer)
    if raw is None:
        raise Refused("This workspace has no signing key on the relay yet. Run: orch relay refresh")
    fp = msgsig.fingerprint(raw)
    if fingerprint is not None and _norm_fp(fingerprint) != _norm_fp(fp):
        raise Refused("The fingerprint does not match the key the relay lists now. Nothing was accepted.")
    with _state(root) as st:
        c = _contact(st, peer)
        old = [k for k in c.get("keys", []) if k.get("pub") != raw.hex()]
        if old:
            c["old_keys"] = [*c.get("old_keys", []), *old][-10:]
        c["keys"] = [{"pub": raw.hex(), "accepted_at": _iso(_now_ms()), "by": by, "via": via}]
        c.pop("withdrawn", None)
        c["accepted_after_bad"] = int(c.get("not_valid", 0))
        _read_fine(st, peer, "unsigned")
        if own is not None:
            if own:
                c["name"] = own
            else:
                c.pop("name", None)
    _record(root, peer, "allowed", by)
    notes = release(root, peer)
    return {"peer": peer, "fingerprint": fp, "state": "accepted", "released": notes}


def withdraw(root: Path, peer: str, by: str, via: str) -> dict:
    """Take back our own Accept at once (choice B1): its messages are held again, none is handled."""
    with _state(root) as st:
        c = _contact(st, peer)
        c["withdrawn"] = {"by": by, "via": via, "at": _iso(_now_ms())}
    _record(root, peer, "removed", by)
    return {"peer": peer, "state": "withdrawn"}


def _record(root: Path, peer: str, did: str, by: str) -> None:
    """Who allowed or removed a contact (ORCH-4334): the rule changes log, here and in the orch home, since
    contacts are shared by every workspace of this computer. Never fails the change."""
    try:
        from orch import relay, rulelog

        kind = "Phone" if peer.startswith("ph_") else "Workspace"
        name = relay.name_of(root, peer) or peer
        rulelog.record(
            root,
            "contacts",
            f"{kind} “{name}” {did}",
            by,
            before="Allowed" if did == "removed" else "Not allowed",
            after="Allowed" if did == "allowed" else "Removed",
            home=True,
        )
    except Exception:  # noqa: BLE001 - the contact change stays made
        pass


def _norm_fp(fp: str) -> str:
    return re.sub(r"\s+", "", str(fp)).upper()


def state_of(st: dict, peer: str, hint: bytes | None) -> str:
    """accepted | not_accepted | changed | not_valid | withdrawn (design note section 6). A key the relay
    lists that is not the accepted one is `changed` (ORCH-2154): Changed, like the phone shows it."""
    c = st["contacts"].get(peer) or {}
    if c.get("withdrawn"):
        return "withdrawn"
    if int(c.get("not_valid", 0)) > int(c.get("accepted_after_bad", 0)):
        return "not_valid"
    keys = [k.get("pub") for k in c.get("keys", [])]
    if not keys:
        return "not_accepted"
    if hint is not None and hint.hex() not in keys:
        return "changed"
    return "accepted"


def _kept_fp(c: dict) -> str | None:
    """The fingerprint of the key a person accepted, kept while withdrawn or not valid (ORCH-1203: the page
    still shows a key swap then)."""
    try:
        pub = bytes.fromhex(str((c.get("keys") or [{}])[0].get("pub") or ""))
    except (ValueError, AttributeError):
        return None
    return msgsig.fingerprint(pub) if len(pub) == 32 else None


def contacts(root: Path) -> list[dict]:
    """Every workspace and phone we know (directory + trust store): id, name, fingerprint (of the key the
    relay
    lists, or of the accepted key), state, held count. For `orch relay contacts` and the Relay page."""
    from orch import relay

    st = _load(root)
    ids = {w.get("id") for w in relay._directory(root) if _PEER.fullmatch(str(w.get("id", "")))}
    ids |= set(st["contacts"])
    me = own_id(root)
    counts: dict[str, int] = {}
    for x in held(root):
        counts[x["peer"]] = counts.get(x["peer"], 0) + 1
    # a sender our list does not have yet still shows with its held message (ORCH-2749: never invisible)
    ids |= {p for p in counts if isinstance(p, str) and _PEER.fullmatch(p)}
    out = []
    for peer in sorted(i for i in ids if i and i != me):
        hint = _hint_key(root, peer)
        acc = _accepted(st, peer)
        shown = hint or (acc[0] if acc else None)
        c = st["contacts"].get(peer) or {}
        relay_name = relay._shown_name(root, peer, peer)
        keys = c.get("keys") or [{}]
        out.append(
            {
                "id": peer,
                "name": c.get("name") or relay_name,
                "relay_name": relay_name,
                "kind": "phone" if peer.startswith("ph_") else "workspace",
                "accepted_at": keys[0].get("accepted_at"),
                "accepted_by": keys[0].get("by"),  # relay-pairing: taken in on first contact (RP3 A)
                "withdrawn_at": (c.get("withdrawn") or {}).get("at"),
                "fingerprint": msgsig.fingerprint(shown) if shown else None,
                "accepted_fingerprint": msgsig.fingerprint(acc[0]) if acc else _kept_fp(c),
                "state": state_of(st, peer, hint),
                "held": counts.get(peer, 0),
                "not_valid": int((st["contacts"].get(peer) or {}).get("not_valid", 0)),
                "unsigned": int(c.get("unsigned", 0)),  # refused unsigned: it needs an update (ORCH-2764)
                "newer": int(c.get("newer", 0)),  # from a newer orch: this side needs an update (ORCH-3713)
            }
        )
    return out


def refused(root: Path) -> list[dict]:
    return list(_load(root).get("refused", []))


def late_signed(root: Path, m: dict) -> dict | None:
    """ORCH-3711: the signed object of a 1:1 delegate, start or allow from a workspace that check_incoming
    refused as `expired` (the signature, sender and `to` are checked before the time), but only when it
    also passes every check that comes after the time there (outer fields as signed, an allow is a
    person's, not before the floor) and that (from, id) was not taken here before (a copy the relay handed
    over again late). Else None: nothing is said about it."""
    try:
        s = msgsig.read_strict_json(msgsig.read_envelope(m.get("envelope")).signed)
        msgsig.check_fields(s)
    except (msgsig.SigError, ValueError):
        return None
    if s.get("type") not in msgsig.EXPIRING_TYPES or not isinstance(s.get("to"), str):
        return None  # a group's copy has its own notes
    if not str(s.get("from", "")).startswith("ws_") or not _outer_matches(m, s):
        return None
    if s["type"] == "allow" and s.get("origin") != "person":
        return None
    st = _load(root)
    if s["created_ms"] < st.get("floor_ms", 0) or f"{s['from']}/{s['id']}" in (st.get("seen") or {}):
        return None
    return s


def require_person(what: str, root: Path | None = None, by: str | None = None) -> None:
    require_person_via(what, root, by)


def require_person_via(what: str, root: Path | None = None, by: str | None = None) -> bool:
    """Accept, withdraw and the signed-only switch are a person's own action: never from a helper. The proof
    is the one-time grant the dashboard's signed-in page session hands this call (the Contacts page,
    ORCH-1203), or a terminal. The grant is always used up first, so no child inherits it. True = the
    dashboard's grant."""
    import os

    from orch import ownerpick, renew, tickets

    if root is not None and ownerpick.person_granted(root, by):
        return True
    if (
        tickets.agent_tool() is not None
        or (by or "").startswith("agent:")
        or any(os.environ.get(k) for k in renew.RUN_MARKS)  # inside a helper run, a terminal is no proof
        or not _is_tty()
    ):
        raise Refused(f"Only a person can do this ({what}), on the Relay page or at a terminal.")
    return False


# ---------------------------------------------------------------- a key kept on the phone (ORCH-3550)


def without_kept_key(m: dict) -> tuple[dict, dict | None]:
    """(the message without the kept key's value, the `ext.keep_key` the phone signed: a dict, {} when it is
    not one, None when there is none). The copy has no `ext.keep_key` and no signed bytes in its envelope
    (their SHA-256 stays), so the value is never saved in .orch/inbox or the held messages. Every other
    message comes back as it is."""
    ext = m.get("ext")
    top = ext.get("keep_key") if isinstance(ext, dict) else None
    env = m.get("envelope")
    inner = _inner_keep_key(env) if isinstance(env, dict) else None
    if top is None and inner is None:
        return m, None
    out = dict(m)
    if isinstance(ext, dict):
        rest = {k: v for k, v in ext.items() if k != "keep_key"}
        if rest:
            out["ext"] = rest
        else:
            out.pop("ext", None)
    if isinstance(env, dict):
        out["envelope"] = envelope_without_bytes(env)
    kk = top if top is not None else inner  # a verified message's ext is its signed one: the same
    return out, kk if isinstance(kk, dict) else {}


def envelope_without_bytes(env: dict) -> dict:
    """The envelope with no signed bytes, only their SHA-256: for a saved message a value was taken out of."""
    e = {k: v for k, v in env.items() if k != "signed"}
    with contextlib.suppress(msgsig.SigError, TypeError, ValueError):
        e["bytes_sha256"] = hashlib.sha256(msgsig.read_envelope(env).signed).hexdigest()
    return e


def _inner_keep_key(env: dict):
    """The `ext.keep_key` inside an envelope's signed bytes (also of a held or refused message), else None."""
    try:
        s = json.loads(msgsig.read_envelope(env).signed)
    except (msgsig.SigError, TypeError, ValueError, RecursionError):
        return None
    ext = s.get("ext") if isinstance(s, dict) else None
    return ext.get("keep_key") if isinstance(ext, dict) else None


def holds_kept_key(m: dict) -> bool:
    """Whether a received message carries a kept key, in its fields or in its signed bytes."""
    return without_kept_key(m)[1] is not None

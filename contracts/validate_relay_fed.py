"""relay-partners.md section 9 (ORCH-3385): a second, independent Python reading of signed calls, signed answers,
sealed items (HPKE, RFC 9180) and opened items. Called by contracts/validate.py (kind relay-partners); kept in its
own file because it names the protocol's header words.
"""

from __future__ import annotations

import base64
import hashlib
import re
import struct

_rp_b64 = _rp_json = _expect = None


_FED_CALL_RE = re.compile(
    r'fed=\("@method" "@authority" "@path" "@query" "content-digest"\);created=(0|[1-9][0-9]{0,11});'
    r'nonce="([A-Za-z0-9_-]{22})";keyid="([0-9a-f]{16})";alg="ed25519";tag="orch-relay-call"')
_FED_ANS_RE = re.compile(
    r'fed=\("@status" "content-digest" "signature";req;key="fed"\);created=(0|[1-9][0-9]{0,11});'
    r'nonce="([A-Za-z0-9_-]{22})";keyid="([0-9a-f]{16})";alg="ed25519";tag="orch-relay-answer"')


def _fed_sig(header):
    m = re.fullmatch(r"fed=:([A-Za-z0-9+/]+={0,2}):", header or "")
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=True)
    except ValueError:
        return None
    return raw if len(raw) == 64 and base64.b64encode(raw).decode() == m.group(1) else None


def _fed_digest(b):
    return "sha-256=:" + base64.b64encode(hashlib.sha256(b).digest()).decode() + ":"


def _fed_verify(key, data, sig):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(key).verify(sig, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def rp_fed_call(c):
    body = _rp_b64(c["body"])
    if c["content_digest"] != _fed_digest(body):
        return "bad_digest"
    m = _FED_CALL_RE.fullmatch(c["signature_input"])
    sig = _fed_sig(c["signature"])
    nonce = _rp_b64(m.group(2)) if m else None
    if not m or sig is None or nonce is None or len(nonce) != 16:
        return "bad_signature"
    base = "\n".join([
        '"@method": POST', f'"@authority": {c["authority"]}', '"@path": /fed/v1/deliver', '"@query": ?',
        f'"content-digest": {c["content_digest"]}', '"@signature-params": ' + c["signature_input"][len("fed="):]])
    if c.get("base") is not None and base != c["base"]:
        return "other_base"
    return "ok" if _fed_verify(_rp_b64(c["key"]), base.encode(), sig) else "unknown_key"


def rp_fed_answer(c):
    body = _rp_b64(c["body"])
    m = _FED_ANS_RE.fullmatch(c["signature_input"])
    sig = _fed_sig(c["signature"])
    if c["content_digest"] != _fed_digest(body) or not m or sig is None:
        return "bad"
    base = "\n".join([
        f'"@status": {c["status"]}', f'"content-digest": {c["content_digest"]}',
        f'"signature";req;key="fed": {c["call_signature"]}',
        '"@signature-params": ' + c["signature_input"][len("fed="):]])
    return "ok" if _fed_verify(_rp_b64(c["key"]), base.encode(), sig) else "bad"


def _fed_hpke_open(sk, enc, info, aad, ct):
    import hmac

    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    def ext(salt, ikm):
        return hmac.new(salt, ikm, hashlib.sha256).digest()

    def exp(prk, info, n):
        out, t = b"", b""
        for i in range(1, 2 + n // 32):
            t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
            out += t
        return out[:n]

    kem, hp = b"KEM\x00\x20", b"HPKE\x00\x20\x00\x01\x00\x02"
    lx = lambda s, salt, lab, ikm: ext(salt, b"HPKE-v1" + s + lab + ikm)  # noqa: E731
    le = lambda s, prk, lab, inf, n: exp(prk, struct.pack(">H", n) + b"HPKE-v1" + s + lab + inf, n)  # noqa: E731
    priv = X25519PrivateKey.from_private_bytes(sk)
    try:
        dh = priv.exchange(X25519PublicKey.from_public_bytes(enc))  # refuses an all-zero result
    except ValueError:
        return None
    pk_r = priv.public_key().public_bytes_raw()
    ss = le(kem, lx(kem, b"", b"eae_prk", dh), b"shared_secret", enc + pk_r, 32)
    ctx = b"\x00" + lx(hp, b"", b"psk_id_hash", b"") + lx(hp, b"", b"info_hash", info)
    secret = lx(hp, ss, b"secret", b"")
    try:
        return AESGCM(le(hp, secret, b"key", ctx, 32)).decrypt(le(hp, secret, b"base_nonce", ctx, 12), ct, aad)
    except Exception:  # noqa: BLE001 (InvalidTag)
        return None


def rp_fed_seal(c):
    z = lambda *p: b"".join(b"\x00" + x.encode() for x in p)  # noqa: E731
    info = b"orch-fed-v1 item" + z(c["from_relay"], c["to_relay"], c["box_key_id"])
    aad = b"orch-fed-v1" + z(c["from_relay"], c["to_relay"], c["id"])
    got = _fed_hpke_open(_rp_b64(c["box_secret"]), _rp_b64(c["enc"]), info, aad, _rp_b64(c["ct"]))
    if got is None:
        return "bad_seal"
    return "ok" if got == _rp_b64(c["plain"]) else "other_plain"


def rp_fed_item(c, fields):
    b = _rp_b64(c["plain"])
    m = _rp_json(b) if len(b) <= 65536 else None
    if m is None or set(m) != set(fields) or len(m) != len(fields):
        return "bad_item"
    if type(m["v"]) is not int or m["v"] != 1 or m["id"] != c["id"] or not isinstance(m["envelope"], dict):
        return "bad_item"
    if type(m["created_ms"]) is not int or m["created_ms"] < 0:
        return "bad_item"
    if m["reply_to"] is not None and not (isinstance(m["reply_to"], str) and re.fullmatch(r"fx_[a-z0-9]{20}", m["reply_to"])):
        return "bad_item"
    for k, rl in (("from", c["from_relay"]), ("to", c["to_relay"])):
        if not isinstance(m[k], str) or not re.fullmatch(r"ws_[a-z0-9]{10}@" + re.escape(rl), m[k]):
            return "wrong_address"
    if m["type"] != "text":
        return "type_not_allowed"
    now = c["now_ms"]
    if m["created_ms"] < now - 7 * 86400 * 1000 or m["created_ms"] > now + 300 * 1000:
        return "too_old"
    return "ok"


def check(f, expect, b64, read_json):
    """Replay the `fed` vectors; `expect(label, got, want)` records a failure."""
    global _rp_b64, _rp_json, _expect
    _rp_b64, _rp_json, _expect = b64, read_json, expect
    r = f["hpke_rfc9180"]
    h = bytes.fromhex
    _expect("relay-partners fed hpke rfc9180", _fed_hpke_open(h(r["skRm"]), h(r["enc"]), h(r["info"]), h(r["aad"]),
                                                              h(r["ct"])), h(r["pt"]))
    for c in f["seals"]:
        _expect(f"relay-partners fed seal {c['name']}", rp_fed_seal(c), c["result"])
    for c in f["items"]:
        _expect(f"relay-partners fed item {c['name']}", rp_fed_item(c, f["item_fields"]), c["result"])
    for c in f["calls"]:
        _expect(f"relay-partners fed call {c['name']}", rp_fed_call(c), c["result"])
    for c in f["answers"]:
        _expect(f"relay-partners fed answer {c['name']}", rp_fed_answer(c), c["result"])

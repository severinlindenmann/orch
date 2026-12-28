"""Sealed messages with a computer that has a P-256 key (ORCH-4452): the pieces of contracts/mac.md §1
and msgsig.md "Version 2". In the core since ORCH-5233: a person's Mac and a computer in a customer's network
(contracts/reach.md) seal the same way, each with its own label.

- ECDSA P-256 / SHA-256 signatures of a Mac (`sig_v` 2): 64 bytes r||s, low S only, 33-byte compressed keys.
- HPKE (RFC 9180) base mode, DHKEM(P-256, HKDF-SHA256) / HKDF-SHA256 / AES-256-GCM, single shot, empty aad, in
  the `OMS1` frame, bound to its message by `info`.
- The two 6-digit codes of the key check (commit, transcript, code A and code B).

Nothing here touches files or the network. HPKE is written from the primitives of `cryptography` (ECDH, HMAC,
AES-GCM) exactly as scripts/gen_mac_vectors.py does, and Personal's tests/test_mac_crypto.py proves it against
the CFRG vector of this suite and every case of contracts/vectors/mac-seal-v1.json, mac-check-v1.json and
msgsig-v2-p256.json.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from orch import msgsig

CURVE = ec.SECP256R1()
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
HALF_N = N // 2
CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
MAGIC = b"OMS1"
ENC_LEN = 65
TAG_LEN = 16
INLINE_MAX = 64 * 1024  # plaintext bytes that go inline (mac.md §1.1)
FILE_MAX = 25 * 1024 * 1024  # plaintext bytes of one sealed file


class Bad(Exception):
    """Something does not verify or does not open. `code` is the msgsig code where there is one."""

    def __init__(self, code: str, why: str = ""):
        super().__init__(f"{code}: {why}" if why else code)
        self.code = code


# ---------------------------------------------------------------- ids


def new_id(prefix: str) -> str:
    """prefix + 26 Crockford base32 characters of 128 random bits (mac.md §2.2)."""
    n = int.from_bytes(secrets.token_bytes(16), "big")
    out = []
    for _ in range(26):
        out.append(CROCK[n & 31])
        n >>= 5
    return prefix + "".join(reversed(out))


def is_id(prefix: str, s: Any) -> bool:
    return (
        isinstance(s, str)
        and s.startswith(prefix)
        and len(s) == len(prefix) + 26
        and all(c in CROCK for c in s[len(prefix) :])
    )


# ---------------------------------------------------------------- P-256 keys


def load_pub33(raw: bytes) -> ec.EllipticCurvePublicKey:
    if not isinstance(raw, bytes) or len(raw) != 33 or raw[0] not in (2, 3):
        raise Bad("bad_key", "a sign key is 33 bytes compressed")
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(CURVE, raw)
    except ValueError:
        raise Bad("bad_key", "not on the curve") from None


def load_pub65(raw: bytes) -> ec.EllipticCurvePublicKey:
    if not isinstance(raw, bytes) or len(raw) != 65 or raw[0] != 4:
        raise Bad("bad_key", "a seal key is 65 bytes uncompressed")
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(CURVE, raw)
    except ValueError:
        raise Bad("bad_key", "not on the curve") from None


def pub65(sk: ec.EllipticCurvePrivateKey) -> bytes:
    return sk.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def pub33(sk: ec.EllipticCurvePrivateKey) -> bytes:
    return sk.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint
    )


def private_from_int(d: int) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(d, CURVE)


def private_bytes(sk: ec.EllipticCurvePrivateKey) -> bytes:
    return sk.private_numbers().private_value.to_bytes(32, "big")


def private_from_bytes(raw: bytes) -> ec.EllipticCurvePrivateKey:
    d = int.from_bytes(raw, "big")
    if not 0 < d < N:
        raise Bad("bad_key", "private key out of range")
    return private_from_int(d)


def new_seal_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(CURVE)


def _key_hash(pub: bytes) -> bytes:
    return hashlib.sha256(b"p256" + pub).digest()


def key_id(pub: bytes) -> str:
    """The v2 key id: the first 8 bytes of SHA-256("p256" || key) as 16 lowercase hex."""
    return _key_hash(pub)[:8].hex()


def fingerprint(pub: bytes) -> str:
    """The first 160 bits of the same hash in Crockford base32, 8 groups of 4."""
    n = int.from_bytes(_key_hash(pub)[:20], "big")
    chars = []
    for _ in range(32):
        chars.append(CROCK[n & 31])
        n >>= 5
    s = "".join(reversed(chars))
    return " ".join(s[i : i + 4] for i in range(0, 32, 4))


# ---------------------------------------------------------------- signatures (sig_v 2)


def sig_input(purpose: str, signed: bytes) -> bytes:
    """The signing input of msgsig ("orch-sig-v1" 0x00 purpose 0x00 bytes), with the purpose `seal-key` of
    msgsig.md "Version 2" next to the core's own purposes."""
    if purpose not in (*msgsig.PURPOSES, "seal-key"):
        raise ValueError(f"unknown purpose {purpose!r}")
    return msgsig.SIG_TAG + b"\x00" + purpose.encode("ascii") + b"\x00" + signed


def verify_raw(pub: bytes, data: bytes, sig: bytes) -> bool:
    """ECDSA P-256 / SHA-256 over `data`, 64 bytes r||s, r and s in 1..n-1 and s low. Never raises."""
    if not isinstance(sig, bytes) or len(sig) != 64:
        return False
    try:
        key = load_pub33(pub)
    except Bad:
        return False
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if not (0 < r < N and 0 < s <= HALF_N):
        return False
    try:
        key.verify(encode_dss_signature(r, s), data, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def sign_raw(sk: ec.EllipticCurvePrivateKey, data: bytes) -> bytes:
    """64 bytes r||s with a low s. The workspace never signs with P-256; the test Mac does."""
    r, s = decode_dss_signature(sk.sign(data, ec.ECDSA(hashes.SHA256())))
    if s > HALF_N:
        s = N - s
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def envelope_v2(sk: ec.EllipticCurvePrivateKey, purpose: str, signed: bytes) -> dict:
    sig = sign_raw(sk, sig_input(purpose, signed))
    return {
        "sig_v": 2,
        "key_id": key_id(pub33(sk)),
        "signed": msgsig.b64url(signed),
        "sig": msgsig.b64url(sig),
    }


def read_envelope_v2(env: Any) -> tuple[str, bytes, bytes]:
    """(key_id, signed bytes, sig) of a strict v2 envelope: exactly sig_v, key_id, signed, sig."""
    if not isinstance(env, dict) or set(env) != {"sig_v", "key_id", "signed", "sig"}:
        raise Bad("bad_envelope", "fields")
    if env["sig_v"] != 2 or isinstance(env["sig_v"], bool):
        raise Bad("bad_envelope", "sig_v")
    kid = env["key_id"]
    if not isinstance(kid, str) or len(kid) != 16 or any(c not in "0123456789abcdef" for c in kid):
        raise Bad("bad_envelope", "key_id")
    try:
        signed = msgsig.b64url_decode_strict(env["signed"])
        if not isinstance(env["sig"], str) or len(env["sig"]) != 86:
            raise ValueError("sig length")
        sig = msgsig.b64url_decode_strict(env["sig"])
    except ValueError as e:
        raise Bad("bad_envelope", str(e)) from None
    if not 2 <= len(signed) <= msgsig.MAX_SIGNED_BYTES or len(sig) != 64:
        raise Bad("bad_envelope", "size")
    return kid, signed, sig


def verify_v2(env: Any, purpose: str, pub: bytes) -> dict:
    """The strict JSON object signed in `env` by the computer's sign key `pub`, in msgsig's order: envelope,
    key id, signature, strict reading."""
    kid, signed, sig = read_envelope_v2(env)
    if kid != key_id(pub):
        raise Bad("unknown_key")
    if not verify_raw(pub, sig_input(purpose, signed), sig):
        raise Bad("bad_signature")
    try:
        return msgsig.read_strict_json(signed)
    except ValueError as e:
        raise Bad("bad_json", str(e)) from None


def compact(obj: dict) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def mac_seal_statement_ok(m: dict, device: str) -> bytes:
    """A Mac's signed seal-key statement (already verified) -> its 65-byte seal key."""
    if set(m) != {"v", "device", "seal", "created_ms"} or m["v"] != 1 or m["device"] != device:
        raise Bad("bad_field", "seal statement")
    if not isinstance(m["created_ms"], int) or isinstance(m["created_ms"], bool) or m["created_ms"] <= 0:
        raise Bad("bad_field", "created_ms")
    try:
        seal = msgsig.b64url_decode_strict(m["seal"])
    except ValueError:
        raise Bad("bad_field", "seal") from None
    load_pub65(seal)
    return seal


# ---------------------------------------------------------------- HPKE (RFC 9180)

KEM_ID, KDF_ID, AEAD_ID = 0x0010, 0x0001, 0x0002
_NK, _NN, _NH = 32, 12, 32
_KEM = b"KEM" + KEM_ID.to_bytes(2, "big")
_HPKE = b"HPKE" + KEM_ID.to_bytes(2, "big") + KDF_ID.to_bytes(2, "big") + AEAD_ID.to_bytes(2, "big")


def _extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt or bytes(_NH), ikm, hashlib.sha256).digest()


def _expand(prk: bytes, info: bytes, length: int) -> bytes:
    out, t, i = b"", b"", 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:length]


def _lx(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    return _extract(salt, b"HPKE-v1" + suite + label + ikm)


def _le(suite: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    return _expand(prk, length.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info, length)


def derive_key_pair(ikm: bytes) -> ec.EllipticCurvePrivateKey:
    prk = _lx(_KEM, b"", b"dkp_prk", ikm)
    for counter in range(256):
        d = int.from_bytes(_le(_KEM, prk, b"candidate", bytes([counter]), 32), "big")
        if 0 < d < N:
            return private_from_int(d)
    raise Bad("derive", "DeriveKeyPair failed")  # pragma: no cover - probability 2^-256


def _ecdh(sk: ec.EllipticCurvePrivateKey, pk: bytes) -> bytes:
    return sk.exchange(ec.ECDH(), load_pub65(pk))


def _schedule(shared: bytes, info: bytes) -> tuple[bytes, bytes]:
    ctx = b"\x00" + _lx(_HPKE, b"", b"psk_id_hash", b"") + _lx(_HPKE, b"", b"info_hash", info)
    secret = _lx(_HPKE, shared, b"secret", b"")
    return _le(_HPKE, secret, b"key", ctx, _NK), _le(_HPKE, secret, b"base_nonce", ctx, _NN)


def hpke_seal(
    pk_r: bytes, info: bytes, aad: bytes, pt: bytes, ikm_e: bytes | None = None
) -> tuple[bytes, bytes]:
    """(enc, ciphertext). `ikm_e` only for the test vectors; a real seal takes 32 fresh random bytes."""
    sk_e = derive_key_pair(ikm_e if ikm_e is not None else secrets.token_bytes(32))
    enc = pub65(sk_e)
    dh = _ecdh(sk_e, pk_r)
    shared = _le(_KEM, _lx(_KEM, b"", b"eae_prk", dh), b"shared_secret", enc + pk_r, 32)
    key, nonce = _schedule(shared, info)
    return enc, AESGCM(key).encrypt(nonce, pt, aad)


def hpke_open(enc: bytes, sk_r: ec.EllipticCurvePrivateKey, info: bytes, aad: bytes, ct: bytes) -> bytes:
    dh = _ecdh(sk_r, enc)
    shared = _le(_KEM, _lx(_KEM, b"", b"eae_prk", dh), b"shared_secret", enc + pub65(sk_r), 32)
    key, nonce = _schedule(shared, info)
    return AESGCM(key).decrypt(nonce, ct, aad)


def seal_info(
    direction: str, mid: str, frm: str, to: str, action: str, label: str = "orch-mac-seal-v1"
) -> bytes:
    """mac.md §1.1: label 0x00 req|res 0x00 id 0x00 from 0x00 to 0x00 action. A label per kind of message, so
    the body of one never opens as another."""
    return b"\x00".join(x.encode() for x in (label, direction, mid, frm, to, action))


def frame(obj: dict, file: bytes = b"") -> bytes:
    j = compact(obj)
    return len(j).to_bytes(4, "big") + j + file


def unframe(pt: bytes) -> tuple[dict, bytes]:
    if len(pt) < 4:
        raise Bad("bad_frame", "short")
    n = int.from_bytes(pt[:4], "big")
    if n < 2 or 4 + n > len(pt):
        raise Bad("bad_frame", "length")
    try:
        obj = msgsig.read_strict_json(pt[4 : 4 + n])
    except ValueError as e:
        raise Bad("bad_frame", str(e)) from None
    return obj, pt[4 + n :]


def seal(pk_r: bytes, info: bytes, obj: dict, file: bytes = b"", ikm_e: bytes | None = None) -> bytes:
    pt = frame(obj, file)
    if len(pt) > FILE_MAX:
        raise Bad("too_large", "more than 25 MB")
    enc, ct = hpke_seal(pk_r, info, b"", pt, ikm_e)
    return MAGIC + enc + ct


def open_sealed(sk_r: ec.EllipticCurvePrivateKey, info: bytes, sealed: bytes) -> bytes:
    """The plaintext, or Bad("does_not_open") for a wrong magic, a cut, a flipped bit or another key."""
    if not isinstance(sealed, bytes) or len(sealed) < 4 + ENC_LEN + TAG_LEN or sealed[:4] != MAGIC:
        raise Bad("does_not_open", "frame")
    try:
        return hpke_open(sealed[4 : 4 + ENC_LEN], sk_r, info, b"", sealed[4 + ENC_LEN :])
    except Exception:  # noqa: BLE001 - InvalidTag, a bad point: all mean "does not open"
        raise Bad("does_not_open") from None


# ---------------------------------------------------------------- the key check (mac.md §1.2)


def _h(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


def check_commit(round_id: str, mac_key: bytes, ws_key: bytes, nm: bytes) -> bytes:
    return _h(b"orch-mac-commit-v1", round_id.encode(), mac_key, _h(ws_key), nm)


def check_transcript(round_id: str, ws_key: bytes, mac_key: bytes, nm: bytes, nw: bytes) -> bytes:
    return _h(b"orch-mac-check-v1", round_id.encode(), ws_key, mac_key, nm, nw)


def check_code(letter: str, transcript: bytes) -> str:
    return f"{int.from_bytes(_h(letter.encode(), transcript)[:8], 'big') % 10**6:06d}"

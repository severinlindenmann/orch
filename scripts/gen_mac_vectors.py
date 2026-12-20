"""Write the shared test vectors of "Companion uses my Mac" (ORCH-4450, design note ORCH-4449).

Run from the repo root:
  uv run --with cryptography python scripts/gen_mac_vectors.py

Writes (never edit by hand):
  contracts/vectors/msgsig-v2-p256.json  sig_v 2 (ECDSA P-256 / SHA-256, 64 byte r||s, low S only), the signed Mac
                                         requests (X-Orch-Mac-Sig), the sign-in proof, the seal-key statements
  contracts/vectors/mac-seal-v1.json     HPKE (RFC 9180) sealing of Mac requests and results
  contracts/vectors/mac-check-v1.json    the two 6-digit codes of the key check

Independent of the relay, the workspace and the phone on purpose: the expected results are written per case, so each
implementation is tested against the contract and not against another implementation. Output is deterministic (RFC 6979
signatures, fixed HPKE ephemeral keys). The keys are TEST keys made from public labels; they sign nothing real.

HPKE is written here from primitives (ECDH, HKDF, AES-GCM) and proved before anything is written against the official
CFRG vector for this exact suite (mode 0, kem 16 = DHKEM(P-256, HKDF-SHA256), kdf 1 = HKDF-SHA256, aead 2 =
AES-256-GCM), embedded below from https://github.com/cfrg/draft-irtf-cfrg-hpke test-vectors.json (first encryption,
sequence 0).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "contracts" / "vectors"
GENERATED_BY = "scripts/gen_mac_vectors.py (ORCH-4450): do not edit by hand"

CURVE = ec.SECP256R1()
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
B_COEF = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
HALF_N = N // 2
CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def sha256(*parts: bytes) -> bytes:
    return hashlib.sha256(b"".join(parts)).digest()


# ---------------------------------------------------------------- P-256 keys and signatures


def scalar(label: str) -> int:
    """A valid P-256 private scalar from a public label (sha256, reduced into 1..n-1)."""
    return int.from_bytes(sha256(b"orch mac vectors test key " + label.encode()), "big") % (N - 1) + 1


def priv(d: int) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(d, CURVE)


def pub33(d: int) -> bytes:
    return priv(d).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)


def pub65(d: int) -> bytes:
    return priv(d).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def key_hash(pub: bytes) -> bytes:
    return sha256(b"p256", pub)


def key_id(pub: bytes) -> str:
    return key_hash(pub)[:8].hex()


def fingerprint(pub: bytes) -> str:
    n = int.from_bytes(key_hash(pub)[:20], "big")
    s = "".join(CROCK[(n >> (155 - 5 * i)) & 31] for i in range(32))
    return " ".join(s[i : i + 4] for i in range(0, 32, 4))


def sign_low_s(d: int, data: bytes) -> bytes:
    """ECDSA P-256 / SHA-256, RFC 6979 deterministic, 64 bytes r||s with low S."""
    der = priv(d).sign(data, ec.ECDSA(hashes.SHA256(), deterministic_signing=True))
    r, s = decode_dss_signature(der)
    if s > HALF_N:
        s = N - s
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify_raw(pub: bytes, data: bytes, sig: bytes) -> bool:
    """The rule the vectors state: 33 byte compressed key on the curve, 64 byte sig, 0 < r < n, 0 < s <= n/2."""
    if len(pub) != 33 or pub[0] not in (2, 3) or len(sig) != 64:
        return False
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if not (0 < r < N and 0 < s <= HALF_N):
        return False
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(CURVE, pub)
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

        key.verify(encode_dss_signature(r, s), data, ec.ECDSA(hashes.SHA256()))
        return True
    except (ValueError, InvalidSignature):
        return False


def off_curve_pub() -> bytes:
    """A 33 byte compressed encoding whose x has no y on the curve."""
    for x in range(1, 1000):
        rhs = (pow(x, 3, P) - 3 * x + B_COEF) % P
        if pow(rhs, (P - 1) // 2, P) == P - 1:  # non-residue: no point
            blob = b"\x02" + x.to_bytes(32, "big")
            try:
                ec.EllipticCurvePublicKey.from_encoded_point(CURVE, blob)
            except ValueError:
                return blob
    raise AssertionError("no off-curve x found")


def sig_input(purpose: str, signed: bytes) -> bytes:
    return b"orch-sig-v1\x00" + purpose.encode() + b"\x00" + signed


def compact(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


PARTY_NAMES = ["mac", "mac2", "mallory"]
D = {name: scalar(name) for name in PARTY_NAMES}
PUB = {name: pub33(d) for name, d in D.items()}
PUB65 = {name: pub65(d) for name, d in D.items()}

# the workspace side: an Ed25519 msgsig key (v1) and a P-256 seal key
WS_SEED = sha256(b"orch mac vectors test key ws_pilatus ed25519")
WS_ED = Ed25519PrivateKey.from_private_bytes(WS_SEED)
WS_ED_PUB = WS_ED.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
WS_SEAL_D = scalar("ws_pilatus seal")
MAC_SEAL_D = scalar("mac seal")


def ed_key_id(pub: bytes) -> str:
    return sha256(b"ed25519", pub)[:8].hex()


def ed_fingerprint(pub: bytes) -> str:
    n = int.from_bytes(sha256(b"ed25519", pub)[:20], "big")
    s = "".join(CROCK[(n >> (155 - 5 * i)) & 31] for i in range(32))
    return " ".join(s[i : i + 4] for i in range(0, 32, 4))


def envelope_v2(party: str, purpose: str, signed: bytes) -> dict:
    return {
        "sig_v": 2,
        "key_id": key_id(PUB[party]),
        "signed": b64u(signed),
        "sig": b64u(sign_low_s(D[party], sig_input(purpose, signed))),
    }


def envelope_v1(purpose: str, signed: bytes) -> dict:
    return {
        "sig_v": 1,
        "key_id": ed_key_id(WS_ED_PUB),
        "signed": b64u(signed),
        "sig": b64u(WS_ED.sign(sig_input(purpose, signed))),
    }


def build_msgsig() -> dict:
    parties = {
        name: {
            "d": D[name].to_bytes(32, "big").hex(),
            "pub": PUB[name].hex(),
            "pub_uncompressed": PUB65[name].hex(),
            "key_id": key_id(PUB[name]),
            "fingerprint": fingerprint(PUB[name]),
        }
        for name in PARTY_NAMES
    }
    # Ed25519 party for the workspace statement (msgsig v1, unchanged rules); kept apart from "parties" so that
    # every entry of "parties" has the same P-256 shape.
    ed_parties = {
        "ws_pilatus": {
            "seed": WS_SEED.hex(),
            "pub": WS_ED_PUB.hex(),
            "key_id": ed_key_id(WS_ED_PUB),
            "fingerprint": ed_fingerprint(WS_ED_PUB),
        }
    }

    # ---- raw
    raw = []

    def raw_case(name, pub, msg, sig, note):
        ok = verify_raw(pub, msg, sig)
        raw.append({"name": name, "note": note, "pub": pub.hex(), "msg_hex": msg.hex(), "sig_hex": sig.hex(), "ok": ok})
        return ok

    msg = b"orch mac vectors: raw message"
    sig = sign_low_s(D["mac"], msg)
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    assert s <= HALF_N

    def rs(r_, s_):
        return r_.to_bytes(32, "big") + s_.to_bytes(32, "big")

    expect = {
        "good": True,
        "good_empty_message": True,
        "good_other_key": True,
        "high_s": False,
        "r_zero": False,
        "s_zero": False,
        "r_equals_n": False,
        "r_above_n": False,
        "sig_63_bytes": False,
        "sig_65_bytes": False,
        "message_bit_flipped": False,
        "wrong_key": False,
        "pub_not_on_curve": False,
        "pub_uncompressed_65": False,
        "pub_bad_prefix": False,
        "pub_32_bytes": False,
        "sig_all_zero": False,
    }
    got = {}
    got["good"] = raw_case("good", PUB["mac"], msg, sig, "a low-S signature that verifies")
    got["good_empty_message"] = raw_case(
        "good_empty_message", PUB["mac"], b"", sign_low_s(D["mac"], b""), "empty message"
    )
    got["good_other_key"] = raw_case(
        "good_other_key", PUB["mac2"], msg, sign_low_s(D["mac2"], msg), "second key, same message"
    )
    got["high_s"] = raw_case("high_s", PUB["mac"], msg, rs(r, N - s), "the same signature with s replaced by n-s: refused")
    got["r_zero"] = raw_case("r_zero", PUB["mac"], msg, rs(0, s), "r = 0")
    got["s_zero"] = raw_case("s_zero", PUB["mac"], msg, rs(r, 0), "s = 0")
    got["r_equals_n"] = raw_case("r_equals_n", PUB["mac"], msg, rs(N, s), "r = n")
    got["r_above_n"] = raw_case("r_above_n", PUB["mac"], msg, rs(2**256 - 1, s), "r = 2^256-1, above n")
    got["sig_63_bytes"] = raw_case("sig_63_bytes", PUB["mac"], msg, sig[:63], "one byte short")
    got["sig_65_bytes"] = raw_case("sig_65_bytes", PUB["mac"], msg, sig + b"\x00", "one byte too long")
    flipped = bytes([msg[0] ^ 1]) + msg[1:]
    got["message_bit_flipped"] = raw_case("message_bit_flipped", PUB["mac"], flipped, sig, "first message bit flipped")
    got["wrong_key"] = raw_case("wrong_key", PUB["mac2"], msg, sig, "signed by another key")
    got["pub_not_on_curve"] = raw_case("pub_not_on_curve", off_curve_pub(), msg, sig, "02||x with no y on the curve")
    got["pub_uncompressed_65"] = raw_case(
        "pub_uncompressed_65", PUB65["mac"], msg, sig, "the right key as 65 byte SEC1: only 33 byte compressed is accepted on the wire"
    )
    got["pub_bad_prefix"] = raw_case("pub_bad_prefix", b"\x05" + PUB["mac"][1:], msg, sig, "prefix 05")
    got["pub_32_bytes"] = raw_case("pub_32_bytes", PUB["mac"][1:], msg, sig, "x only, no prefix")
    got["sig_all_zero"] = raw_case("sig_all_zero", PUB["mac"], msg, bytes(64), "r = s = 0")
    assert got == expect, {k: (got[k], expect[k]) for k in expect if got[k] != expect[k]}

    # ---- envelopes
    seal_statement = compact(
        {"v": 1, "device": "ph_macdevice01", "seal": b64u(pub65_of(MAC_SEAL_D)), "created_ms": 1766236800000}
    )
    msg_signed = compact(
        {
            "v": 1,
            "id": "ma_0000000000000001",
            "from": "ph_macdevice01",
            "to": "ws_aaaaaaaaaa",
            "type": "mac_result",
            "reply_to": "mq_00000000000000000000000000",
            "status": "done",
            "decided": "rule",
            "created_ms": 1766236800000,
        }
    )
    envelopes = []

    def env_case(name, party, purpose, envelope, expect_, note):
        envelopes.append(
            {"name": name, "note": note, "party": party, "purpose": purpose, "envelope": envelope, "expect": expect_}
        )

    good = envelope_v2("mac", "msg", msg_signed)
    env_case("good_msg", "mac", "msg", good, "ok", "a Mac result signed with purpose msg")
    env_case(
        "good_seal_key", "mac", "seal-key", envelope_v2("mac", "seal-key", seal_statement), "ok", "the seal key statement"
    )
    env_case("sig_v_1", "mac", "msg", dict(good, sig_v=1), "bad_envelope", "sig_v other than 2 for a P-256 key id")
    env_case("sig_v_3", "mac", "msg", dict(good, sig_v=3), "bad_envelope", "sig_v 3")
    env_case("unknown_key", "mac", "msg", dict(good, key_id="00" * 8), "unknown_key", "key_id of no party")
    # `party` = the one key the receiver checks with (a Mac has exactly one sign key)
    env_case(
        "key_id_of_other_party_wrong_sig",
        "mac2",
        "msg",
        dict(good, key_id=key_id(PUB["mac2"])),
        "bad_signature",
        "checked with mac2's key (its key_id), the signature is mac's",
    )
    env_case(
        "key_id_of_other_party",
        "mac",
        "msg",
        dict(good, key_id=key_id(PUB["mac2"])),
        "unknown_key",
        "checked with mac's key, the key_id names mac2",
    )
    wrong = envelope_v2("mallory", "msg", msg_signed)
    env_case("wrong_signature", "mac", "msg", dict(good, sig=wrong["sig"]), "bad_signature", "signature of another key")
    env_case(
        "wrong_purpose", "mac", "seal-key", good, "bad_signature", "signed for purpose msg, checked as seal-key"
    )
    env_case(
        "signed_bytes_changed",
        "mac",
        "msg",
        dict(good, signed=b64u(msg_signed.replace(b"done", b"fail"))),
        "bad_signature",
        "signed bytes changed after signing",
    )
    high = bytearray(base64.urlsafe_b64decode(good["sig"] + "=="))
    hr, hs = int.from_bytes(high[:32], "big"), int.from_bytes(high[32:], "big")
    env_case(
        "high_s", "mac", "msg", dict(good, sig=b64u(rs(hr, N - hs))), "bad_signature", "valid ECDSA but high S: refused"
    )
    env_case("sig_85_chars", "mac", "msg", dict(good, sig=good["sig"][:85]), "bad_envelope", "sig not 86 chars")
    env_case("sig_87_chars", "mac", "msg", dict(good, sig=good["sig"] + "A"), "bad_envelope", "sig not 86 chars")
    env_case(
        "sig_with_padding",
        "mac",
        "msg",
        dict(good, sig=good["sig"] + "=="),
        "bad_envelope",
        "padding is not base64url without padding",
    )
    env_case("sig_not_base64url", "mac", "msg", dict(good, sig="+" * 86), "bad_envelope", "characters outside base64url")
    env_case("key_id_uppercase", "mac", "msg", dict(good, key_id=good["key_id"].upper()), "bad_envelope", "key_id not lowercase hex")
    env_case("key_id_short", "mac", "msg", dict(good, key_id=good["key_id"][:14]), "bad_envelope", "key_id not 16 hex")
    extra = dict(good)
    extra["extra"] = 1
    env_case("unknown_field", "mac", "msg", extra, "bad_envelope", "unknown envelope field")

    # ---- Mac request signatures (X-Orch-Mac-Sig)
    origin = "https://relay.example"
    t0 = 1766236800

    def req_text(origin_, method, path, body, time):
        return b"\x00".join(
            [
                b"orch-mac-req",
                origin_.encode(),
                method.encode(),
                path.encode(),
                hashlib.sha256(body).hexdigest().encode(),
                str(time).encode(),
            ]
        )

    mac_req = []

    def req_case(name, party, orig, method, path, body, time, sign_text, note):
        text = req_text(orig, method, path, body, time)
        sig_ = sign_low_s(D[party], sign_text)
        ok = verify_raw(PUB[party], text, sig_)
        mac_req.append(
            {
                "name": name,
                "note": note,
                "party": party,
                "origin": orig,
                "method": method,
                "path": path,
                "body_hex": body.hex(),
                "time": time,
                "text_hex": text.hex(),
                "header": f"t={time},sig={b64u(sig_)}",
                "ok": ok,
            }
        )

    get_text = req_text(origin, "GET", "/v1/computer/places", b"", t0)
    post_body = b'{"id":"mq_00000000000000000000000000","at":1766236801}'
    post_text = req_text(origin, "POST", "/v1/computer/ack?x=1", post_body, t0)
    req_case("good_get_empty_body", "mac", origin, "GET", "/v1/computer/places", b"", t0, get_text, "empty body hashes to e3b0c442...")
    req_case("good_post", "mac", origin, "POST", "/v1/computer/ack?x=1", post_body, t0, post_text, "path keeps its query")
    req_case("other_method", "mac", origin, "PUT", "/v1/computer/ack?x=1", post_body, t0, post_text, "signed as POST, sent as PUT")
    req_case("other_path", "mac", origin, "POST", "/v1/computer/ack?x=2", post_body, t0, post_text, "other query")
    req_case("other_path_prefix", "mac", origin, "POST", "/v1/computer/nack?x=1", post_body, t0, post_text, "other path")
    req_case("other_body", "mac", origin, "POST", "/v1/computer/ack?x=1", post_body + b" ", t0, post_text, "body changed")
    req_case("other_time", "mac", origin, "POST", "/v1/computer/ack?x=1", post_body, t0 + 1, post_text, "time changed")
    req_case("other_origin", "mac", "https://relay.example:8443", "POST", "/v1/computer/ack?x=1", post_body, t0, post_text, "other relay origin")
    req_case("other_key", "mac2", origin, "POST", "/v1/computer/ack?x=1", post_body, t0, post_text, "checked against the key that signed it: good")
    # the same text signed by mac2 but claimed by mac: false
    sig_other = sign_low_s(D["mac2"], post_text)
    mac_req.append(
        {
            "name": "signed_by_another_key",
            "note": "text and header are right but the signature is another device's",
            "party": "mac",
            "origin": origin,
            "method": "POST",
            "path": "/v1/computer/ack?x=1",
            "body_hex": post_body.hex(),
            "time": t0,
            "text_hex": post_text.hex(),
            "header": f"t={t0},sig={b64u(sig_other)}",
            "ok": verify_raw(PUB["mac"], post_text, sig_other),
        }
    )
    hi = sign_low_s(D["mac"], post_text)
    hr2, hs2 = int.from_bytes(hi[:32], "big"), int.from_bytes(hi[32:], "big")
    mac_req.append(
        {
            "name": "high_s",
            "note": "valid ECDSA with high S: refused",
            "party": "mac",
            "origin": origin,
            "method": "POST",
            "path": "/v1/computer/ack?x=1",
            "body_hex": post_body.hex(),
            "time": t0,
            "text_hex": post_text.hex(),
            "header": f"t={t0},sig={b64u(rs(hr2, N - hs2))}",
            "ok": verify_raw(PUB["mac"], post_text, rs(hr2, N - hs2)),
        }
    )
    byname = {c["name"]: c["ok"] for c in mac_req}
    assert byname["good_get_empty_body"] and byname["good_post"] and byname["other_key"]
    assert not any(v for k, v in byname.items() if k not in ("good_get_empty_body", "good_post", "other_key")), byname

    # ---- sign-in proof
    verifier = "orch-mac-vectors-code-verifier-0123456789abcdef"
    challenge = b64u(sha256(verifier.encode()))
    state = b64u(sha256(b"orch mac vectors state")[:16])
    assert len(challenge) == 43 and len(state) == 22

    def proof_text(orig, ch, st):
        return b"\x00".join([b"orch-mac-signin", orig.encode(), ch.encode(), st.encode()])

    signin_proof = []

    def proof_case(name, party, orig, ch, st, signed_for, note):
        text = proof_text(orig, ch, st)
        sig_ = sign_low_s(D[party], proof_text(*signed_for))
        signin_proof.append(
            {
                "name": name,
                "note": note,
                "party": party,
                "origin": orig,
                "code_challenge": ch,
                "state": st,
                "text_hex": text.hex(),
                "proof": b64u(sig_),
                "ok": verify_raw(PUB[party], text, sig_),
            }
        )

    base = (origin, challenge, state)
    proof_case("good", "mac", *base, base, "a proof over origin, challenge and state")
    proof_case("other_origin", "mac", "https://other.example", challenge, state, base, "proof made for another relay")
    other_ch = b64u(sha256(b"another verifier"))
    proof_case("other_challenge", "mac", origin, other_ch, state, base, "proof made for another code_challenge")
    proof_case("other_state", "mac", origin, challenge, b64u(sha256(b"x")[:16]), base, "proof made for another state")
    proof_case("signed_by_other_key", "mac", *base, base, "placeholder replaced below")
    signin_proof.pop()
    sig_m2 = sign_low_s(D["mac2"], proof_text(*base))
    signin_proof.append(
        {
            "name": "signed_by_other_key",
            "note": "a flow cannot carry a key the caller does not hold",
            "party": "mac",
            "origin": origin,
            "code_challenge": challenge,
            "state": state,
            "text_hex": proof_text(*base).hex(),
            "proof": b64u(sig_m2),
            "ok": verify_raw(PUB["mac"], proof_text(*base), sig_m2),
        }
    )
    assert [c["ok"] for c in signin_proof] == [True, False, False, False, False]

    # ---- seal key statements
    seal_statements = []

    def stmt_case(name, signer, party, signed_text, envelope, ok, note):
        seal_statements.append(
            {
                "name": name,
                "note": note,
                "signer": signer,
                "party": party,
                "signed": signed_text,
                "envelope": envelope,
                "ok": ok,
            }
        )

    mac_stmt = {"v": 1, "device": "ph_macdevice01", "seal": b64u(pub65_of(MAC_SEAL_D)), "created_ms": 1766236800000}
    mac_text = compact(mac_stmt)
    mac_env = envelope_v2("mac", "seal-key", mac_text)
    stmt_case("mac_good", "mac", "mac", mac_text.decode(), mac_env, True, "the Mac's seal key, signed by its sign key")
    tampered = compact(dict(mac_stmt, created_ms=1766236800001))
    stmt_case(
        "mac_changed_after_signing",
        "mac",
        "mac",
        tampered.decode(),
        dict(mac_env, signed=b64u(tampered)),
        False,
        "created_ms changed: the signature no longer fits",
    )
    stmt_case(
        "mac_signed_by_other_device",
        "mac",
        "mac",
        mac_text.decode(),
        envelope_v2("mac2", "seal-key", mac_text),
        False,
        "signed by mac2, claimed by mac (key_id is mac2's)",
    )
    short_stmt = compact(dict(mac_stmt, seal=b64u(PUB["mac"])))
    stmt_case(
        "mac_seal_compressed",
        "mac",
        "mac",
        short_stmt.decode(),
        envelope_v2("mac", "seal-key", short_stmt),
        False,
        "signature fine, but the seal key is 33 bytes: a seal key is 65 byte SEC1 uncompressed",
    )
    off = bytearray(pub65_of(MAC_SEAL_D))
    off[-1] ^= 1
    off_stmt = compact(dict(mac_stmt, seal=b64u(bytes(off))))
    stmt_case(
        "mac_seal_not_on_curve",
        "mac",
        "mac",
        off_stmt.decode(),
        envelope_v2("mac", "seal-key", off_stmt),
        False,
        "signature fine, but the point is not on the curve",
    )
    wrong_purpose = compact(mac_stmt)
    stmt_case(
        "mac_wrong_purpose",
        "mac",
        "mac",
        wrong_purpose.decode(),
        envelope_v2("mac", "msg", wrong_purpose),
        False,
        "signed with purpose msg: a statement must be signed for seal-key",
    )
    ws_stmt = {
        "v": 1,
        "ws": "ws_aaaaaaaaaa",
        "name": "Pilatus",
        "seal": b64u(pub65_of(WS_SEAL_D)),
        "created_ms": 1766236800000,
    }
    ws_text = compact(ws_stmt)
    ws_env = envelope_v1("seal-key", ws_text)
    stmt_case("workspace_good", "workspace", "ws_pilatus", ws_text.decode(), ws_env, True, "workspace seal key, Ed25519 sig_v 1")
    ws_tampered = compact(dict(ws_stmt, name="Rigi"))
    stmt_case(
        "workspace_name_swapped",
        "workspace",
        "ws_pilatus",
        ws_tampered.decode(),
        dict(ws_env, signed=b64u(ws_tampered)),
        False,
        "name changed after signing: the relay cannot rename a workspace",
    )
    stmt_case(
        "workspace_signed_by_p256",
        "workspace",
        "ws_pilatus",
        ws_text.decode(),
        envelope_v2("mac", "seal-key", ws_text),
        False,
        "a workspace statement must be sig_v 1 (Ed25519) by the workspace key",
    )

    return {
        "generated_by": GENERATED_BY,
        "constants": {"tag": "orch-sig-v1", "sig_v": 2, "key_id_tag": "p256", "pub_len": 33, "sig_len": 64},
        "parties": parties,
        "ed25519_parties": ed_parties,
        "raw": raw,
        "envelopes": envelopes,
        "mac_req": mac_req,
        "signin_proof": signin_proof,
        "seal_statements": seal_statements,
    }


def pub65_of(d: int) -> bytes:
    return pub65(d)


# ---------------------------------------------------------------- HPKE (RFC 9180, base mode, P-256 / HKDF-SHA256 / AES-256-GCM)

KEM_ID, KDF_ID, AEAD_ID = 0x0010, 0x0001, 0x0002
NK, NN, NH = 32, 12, 32
KEM_SUITE = b"KEM" + KEM_ID.to_bytes(2, "big")
HPKE_SUITE = b"HPKE" + KEM_ID.to_bytes(2, "big") + KDF_ID.to_bytes(2, "big") + AEAD_ID.to_bytes(2, "big")


def hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt if salt else bytes(NH), ikm, hashlib.sha256).digest()


def hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    out, t, i = b"", b"", 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:length]


def labeled_extract(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    return hkdf_extract(salt, b"HPKE-v1" + suite + label + ikm)


def labeled_expand(suite: bytes, prk: bytes, label: bytes, info: bytes, length: int) -> bytes:
    return hkdf_expand(prk, length.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info, length)


def derive_key_pair(ikm: bytes) -> tuple[int, bytes]:
    dkp_prk = labeled_extract(KEM_SUITE, b"", b"dkp_prk", ikm)
    for counter in range(256):
        cand = bytearray(labeled_expand(KEM_SUITE, dkp_prk, b"candidate", bytes([counter]), 32))
        cand[0] &= 0xFF
        sk = int.from_bytes(cand, "big")
        if 0 < sk < N:
            return sk, pub65(sk)
    raise AssertionError("DeriveKeyPair failed")


def ecdh(sk: int, pk_bytes: bytes) -> bytes:
    pk = ec.EllipticCurvePublicKey.from_encoded_point(CURVE, pk_bytes)
    return priv(sk).exchange(ec.ECDH(), pk)


def key_schedule(shared_secret: bytes, info: bytes) -> tuple[bytes, bytes, bytes]:
    psk_id_hash = labeled_extract(HPKE_SUITE, b"", b"psk_id_hash", b"")
    info_hash = labeled_extract(HPKE_SUITE, b"", b"info_hash", info)
    context = b"\x00" + psk_id_hash + info_hash
    secret = labeled_extract(HPKE_SUITE, shared_secret, b"secret", b"")
    key = labeled_expand(HPKE_SUITE, secret, b"key", context, NK)
    base_nonce = labeled_expand(HPKE_SUITE, secret, b"base_nonce", context, NN)
    return key, base_nonce, context


def encap(ike: bytes, pk_r: bytes) -> tuple[bytes, bytes, int]:
    sk_e, enc = derive_key_pair(ike)
    dh = ecdh(sk_e, pk_r)
    eae_prk = labeled_extract(KEM_SUITE, b"", b"eae_prk", dh)
    shared = labeled_expand(KEM_SUITE, eae_prk, b"shared_secret", enc + pk_r, 32)
    return shared, enc, sk_e


def decap(enc: bytes, sk_r: int) -> bytes:
    dh = ecdh(sk_r, enc)
    eae_prk = labeled_extract(KEM_SUITE, b"", b"eae_prk", dh)
    return labeled_expand(KEM_SUITE, eae_prk, b"shared_secret", enc + pub65(sk_r), 32)


def hpke_seal(ikm_e: bytes, pk_r: bytes, info: bytes, aad: bytes, pt: bytes) -> tuple[bytes, bytes]:
    shared, enc, _ = encap(ikm_e, pk_r)
    key, nonce, _ = key_schedule(shared, info)
    return enc, AESGCM(key).encrypt(nonce, pt, aad)  # sequence number 0: nonce = base_nonce


def hpke_open(enc: bytes, sk_r: int, info: bytes, aad: bytes, ct: bytes) -> bytes:
    shared = decap(enc, sk_r)
    key, nonce, _ = key_schedule(shared, info)
    return AESGCM(key).decrypt(nonce, ct, aad)


# RFC 9180 / CFRG test-vectors.json, mode 0, kem_id 16, kdf_id 1, aead_id 2 (first encryption, seq 0).
RFC9180_VECTOR = {
    "info": "4f6465206f6e2061204772656369616e2055726e",
    "ikmR": "a0ce15d49e28bd47a18a97e147582d814b08cbe00109fed5ec27d1b4e9f6f5e3",
    "ikmE": "a90d3417c3da9cb6c6ae19b4b5dd6cc9529a4cc24efb7ae0ace1f31887a8cd6c",
    "skRm": "317f915db7bc629c48fe765587897e01e282d3e8445f79f27f65d031a88082b2",
    "skEm": "90345e3a1d116c1dd39ae76d95ab858c142223a63e44f8f85318cfa91a84858e",
    "pkRm": "04abc7e49a4c6b3566d77d0304addc6ed0e98512ffccf505e6a8e3eb25c685136f853148544876de76c0f2ef99cdc3a05ccf5ded7860c7c021238f9e2073d2356c",
    "pkEm": "04c06b4f6bebc7bb495cb797ab753f911aff80aefb86fd8b6fcc35525f3ab5f03e0b21bd31a86c6048af3cb2d98e0d3bf01da5cc4c39ff5370d331a4f1f7d5a4e0",
    "shared_secret": "48893fecd82f7c3456af6a42d8f56325d21e08c10fa81299986aaff54cde7b49",
    "key_schedule_context": "008fc3aeb832490a4b5ab3e42023287db29a1f4bc7c222c0df228727b70a4021127f1ff3fd1aa97af7e5d473e1cb01ba74831133d9659b6c26b03a038a49a84074",
    "secret": "520da82c752ee6e0be7aafbad57a62535d266b6333513d3eb94cb497dceaf94e",
    "key": "ee16802a936d5f544771131900ee6973d0551de9e852ece2ef34bf0d5f9e1d1d",
    "base_nonce": "9bc50980832a7b4b58c40161",
    "aad": "436f756e742d30",
    "ct": "58c61a45059d0c5704560e9d88b564a8b63f1364b8d1fcb3c4c6ddc1d291742465e902cd216f8908da49f8f96f",
    "pt": "4265617574792069732074727574682c20747275746820626561757479",
}


def prove_hpke() -> None:
    v = {k: bytes.fromhex(x) for k, x in RFC9180_VECTOR.items()}
    sk_e, pk_e = derive_key_pair(v["ikmE"])
    assert sk_e.to_bytes(32, "big") == v["skEm"], "DeriveKeyPair (ephemeral) differs from RFC 9180"
    assert pk_e == v["pkEm"]
    sk_r, pk_r = derive_key_pair(v["ikmR"])
    assert sk_r.to_bytes(32, "big") == v["skRm"] and pk_r == v["pkRm"], "DeriveKeyPair (recipient) differs"
    shared, enc, _ = encap(v["ikmE"], v["pkRm"])
    assert enc == v["pkEm"] and shared == v["shared_secret"], "KEM differs from RFC 9180"
    assert decap(enc, sk_r) == shared
    key, nonce, context = key_schedule(shared, v["info"])
    assert context == v["key_schedule_context"], "key schedule context differs"
    assert key == v["key"] and nonce == v["base_nonce"], "key schedule differs from RFC 9180"
    enc2, ct = hpke_seal(v["ikmE"], v["pkRm"], v["info"], v["aad"], v["pt"])
    assert enc2 == v["pkEm"] and ct == v["ct"], "seal differs from RFC 9180"
    assert hpke_open(enc2, sk_r, v["info"], v["aad"], ct) == v["pt"]


def seal_info(direction: str, rid: str, frm: str, to: str, action: str) -> bytes:
    return b"\x00".join([b"orch-mac-seal-v1", direction.encode(), rid.encode(), frm.encode(), to.encode(), action.encode()])


def plaintext(obj: dict, file: bytes = b"") -> bytes:
    j = compact(obj)
    return len(j).to_bytes(4, "big") + j + file


def build_seal() -> dict:
    d_mac, d_ws = MAC_SEAL_D, WS_SEAL_D
    RID = "mq_0123456789ABCDEFGHJKMNPQRS"
    RES = "ma_0123456789ABCDEFGHJKMNPQRS"
    MAC, WS, WS2 = "ph_macdevice01", "ws_aaaaaaaaaa", "ws_bbbbbbbbbb"
    cases = []

    def ikm(label: str) -> bytes:
        return sha256(b"orch mac vectors ikmE " + label.encode())

    def make(name, note, direction, d_recipient, info_seal, info_open, pt, label, tamper=None, opens=True):
        pk = pub65(d_recipient)
        enc, ct = hpke_seal(ikm(label), pk, info_seal, b"", pt)
        sealed = b"OMS1" + enc + ct
        if tamper == "flip_ct":
            sealed = sealed[:-1] + bytes([sealed[-1] ^ 1])
        elif tamper == "flip_ct_first":
            i = 4 + 65
            sealed = sealed[:i] + bytes([sealed[i] ^ 0x80]) + sealed[i + 1 :]
        elif tamper == "magic":
            sealed = b"OMS2" + sealed[4:]
        elif tamper == "truncated":
            sealed = sealed[: 4 + 65 + 8]
        # check with this file's own opener
        magic_ok = sealed[:4] == b"OMS1" and len(sealed) >= 4 + 65 + 16
        got = None
        if magic_ok:
            try:
                got = hpke_open(sealed[4 : 4 + 65], d_recipient, info_open, b"", sealed[4 + 65 :])
            except Exception:
                got = None
        assert (got == pt) == opens, name
        cases.append(
            {
                "name": name,
                "note": note,
                "direction": direction,
                "recipient_sk": d_recipient.to_bytes(32, "big").hex(),
                "recipient_pk": pk.hex(),
                "ikmE": ikm(label).hex(),
                "sealed_with_info_hex": info_seal.hex(),
                "info_hex": info_open.hex(),
                "plaintext_hex": pt.hex(),
                "sealed": b64u(sealed),
                "opens": opens,
            }
        )

    req_json = {"v": 1, "ticket": {"id": "t_abc123", "title": "Weekly report"}, "run": "r_run0001", "args": {"display": 1}}
    req_pt = plaintext(req_json)
    info_req = seal_info("req", RID, WS, MAC, "mac.screenshot")
    make("request_inline", "a request to the Mac, JSON only", "req", d_mac, info_req, info_req, req_pt, "req")
    res_json = {"v": 1, "status": "done", "file": {"name": "screen.png", "size": 40}}
    file_bytes = bytes(range(40))
    res_pt = plaintext(res_json, file_bytes)
    info_res = seal_info("res", RES, MAC, WS, "mac.screenshot")
    make("result_with_file", "a result to the workspace with a small file", "res", d_ws, info_res, info_res, res_pt, "res")
    big_file = hashlib.sha256(b"orch mac vectors file").digest() * 8
    make(
        "result_with_larger_file",
        "256 byte file",
        "res",
        d_ws,
        info_res,
        info_res,
        plaintext({"v": 1, "status": "done", "file": {"name": "a.bin", "size": 256}}, big_file),
        "res2",
    )
    make("request_empty_args", "smallest request", "req", d_mac, info_req, info_req, plaintext({"v": 1}), "req-empty")

    bad = [
        ("info_other_id", seal_info("req", "mq_ZZZZZZZZZZZZZZZZZZZZZZZZZZ", WS, MAC, "mac.screenshot")),
        ("info_other_from", seal_info("req", RID, WS2, MAC, "mac.screenshot")),
        ("info_other_to", seal_info("req", RID, WS, "ph_macdevice02", "mac.screenshot")),
        ("info_other_action", seal_info("req", RID, WS, MAC, "mac.clipboard_get")),
        ("info_other_direction", seal_info("res", RID, WS, MAC, "mac.screenshot")),
        ("info_other_tag", b"orch-mac-seal-v2" + info_req[len(b"orch-mac-seal-v1") :]),
    ]
    for nm, wrong_info in bad:
        make(
            "wrong_" + nm,
            "sealed for the right message, opened with " + nm.replace("_", " "),
            "req",
            d_mac,
            info_req,
            wrong_info,
            req_pt,
            "req",
            opens=False,
        )
    make("flipped_ciphertext_last_byte", "last byte (the tag) flipped", "req", d_mac, info_req, info_req, req_pt, "req", "flip_ct", False)
    make("flipped_ciphertext_first_byte", "first ciphertext byte flipped", "req", d_mac, info_req, info_req, req_pt, "req", "flip_ct_first", False)
    make("wrong_magic", "OMS2 instead of OMS1", "req", d_mac, info_req, info_req, req_pt, "req", "magic", False)
    make("truncated", "cut short, shorter than enc plus tag", "req", d_mac, info_req, info_req, req_pt, "req", "truncated", False)
    # wrong recipient key
    pk = pub65(d_mac)
    enc, ct = hpke_seal(ikm("req"), pk, info_req, b"", req_pt)
    sealed = b"OMS1" + enc + ct
    other = scalar("mallory")
    try:
        hpke_open(enc, other, info_req, b"", ct)
        raise AssertionError("opened with the wrong key")
    except AssertionError:
        raise
    except Exception:
        pass
    cases.append(
        {
            "name": "wrong_recipient_key",
            "note": "another device's seal key",
            "direction": "req",
            "recipient_sk": other.to_bytes(32, "big").hex(),
            "recipient_pk": pub65(other).hex(),
            "ikmE": ikm("req").hex(),
            "sealed_with_info_hex": info_req.hex(),
            "info_hex": info_req.hex(),
            "plaintext_hex": req_pt.hex(),
            "sealed": b64u(sealed),
            "opens": False,
        }
    )

    v = RFC9180_VECTOR
    return {
        "generated_by": GENERATED_BY,
        "constants": {
            "suite": "DHKEM(P-256, HKDF-SHA256) 0x0010 / HKDF-SHA256 0x0001 / AES-256-GCM 0x0002, base mode, seq 0, empty aad",
            "magic": "OMS1",
            "enc_len": 65,
            "info": "orch-mac-seal-v1 0x00 (req|res) 0x00 request id 0x00 from 0x00 to 0x00 action",
            "plaintext": "4-byte big-endian JSON length, JSON, file bytes",
        },
        "rfc9180": {
            "note": "CFRG test-vectors.json, mode 0, kem_id 16, kdf_id 1, aead_id 2, first encryption (seq 0); the generator asserts its own HPKE against it before writing",
            "info": v["info"],
            "ikmE": v["ikmE"],
            "ikmR": v["ikmR"],
            "pkRm": v["pkRm"],
            "enc": v["pkEm"],
            "shared_secret": v["shared_secret"],
            "key": v["key"],
            "base_nonce": v["base_nonce"],
            "aad": v["aad"],
            "pt": v["pt"],
            "ct": v["ct"],
        },
        "cases": cases,
    }


# ---------------------------------------------------------------- key check codes


def code(letter: bytes, t: bytes) -> str:
    return "%06d" % (int.from_bytes(sha256(letter, t)[:8], "big") % 10**6)


def build_check() -> dict:
    ws_sign = WS_ED_PUB
    mac_sign = PUB["mac"]
    cases = []

    def make(name, note, round_id, mac_key, ws_key, nm, nw):
        commit = sha256(b"orch-mac-commit-v1", round_id.encode(), mac_key, sha256(ws_key), nm)
        t = sha256(b"orch-mac-check-v1", round_id.encode(), ws_key, mac_key, nm, nw)
        cases.append(
            {
                "name": name,
                "note": note,
                "round_id": round_id,
                "round_id_hex": round_id.encode().hex(),
                "mac_sign_key": mac_key.hex(),
                "ws_sign_key": ws_key.hex(),
                "ws_sign_key_sha256": sha256(ws_key).hex(),
                "nm": nm.hex(),
                "nw": nw.hex(),
                "commit": commit.hex(),
                "transcript": t.hex(),
                "code_a": code(b"A", t),
                "code_b": code(b"B", t),
            }
        )

    def search(want_a_zero: bool, want_b_zero: bool, round_id: str, mac_key: bytes, ws_key: bytes):
        for i in range(100000):
            nm = sha256(b"orch mac vectors nm", round_id.encode(), str(i).encode())
            nw = sha256(b"orch mac vectors nw", round_id.encode(), str(i).encode())
            t = sha256(b"orch-mac-check-v1", round_id.encode(), ws_key, mac_key, nm, nw)
            a0, b0 = code(b"A", t)[0] == "0", code(b"B", t)[0] == "0"
            if a0 == want_a_zero and b0 == want_b_zero:
                return nm, nw
        raise AssertionError("no nonces found")

    rounds = [
        ("kr_00000000000000000000000001", True, False, "code A has a leading zero"),
        ("kr_00000000000000000000000002", False, True, "code B has a leading zero"),
        ("kr_00000000000000000000000003", False, False, "neither code has a leading zero"),
    ]
    for round_id, az, bz, note in rounds:
        nm, nw = search(az, bz, round_id, mac_sign, ws_sign)
        make(f"round_{round_id[-1]}", note, round_id, mac_sign, ws_sign, nm, nw)
    assert cases[0]["code_a"][0] == "0" and cases[1]["code_b"][0] == "0"
    # one more: a different Mac key and the same workspace, to show the codes depend on the key
    nm, nw = search(False, False, "kr_00000000000000000000000004", PUB["mac2"], ws_sign)
    make("other_mac_key", "same workspace, another Mac sign key", "kr_00000000000000000000000004", PUB["mac2"], ws_sign, nm, nw)
    return {
        "generated_by": GENERATED_BY,
        "constants": {
            "commit": "SHA-256('orch-mac-commit-v1' || round id || Mac sign key (33) || SHA-256(ws sign key (32)) || Nm (32))",
            "transcript": "SHA-256('orch-mac-check-v1' || round id || ws sign key (32) || Mac sign key (33) || Nm || Nw)",
            "code": "first 8 bytes of SHA-256('A' or 'B' || T), big-endian unsigned, mod 10^6, six digits with leading zeros",
        },
        "cases": cases,
    }


def write(name: str, obj: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    prove_hpke()
    write("msgsig-v2-p256.json", build_msgsig())
    write("mac-seal-v1.json", build_seal())
    write("mac-check-v1.json", build_check())
    print("wrote", ", ".join(["msgsig-v2-p256.json", "mac-seal-v1.json", "mac-check-v1.json"]))


if __name__ == "__main__":
    main()

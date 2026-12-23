"""Write contracts/vectors/relay-partners-v1.json (relay keys and the relay card, contracts/relay-partners.md).

Run from the repo root:
  uv run --with cryptography python scripts/gen_relay_partners_vectors.py

Independent of relay/src/relaycard.rs on purpose: the expected result of every case is written here by hand, so
the relay (relay/tests/partners_vectors.rs) and contracts/validate.py are tested against the contract, not against
each other. The seeds below are TEST keys made from public labels; they sign nothing real.
ORCH-3383 writes the card part, ORCH-3384 the invite text and the hello, accept and state statements, ORCH-3385
the signed calls and answers and the sealed items (`fed`); ORCH-3386 the link statements.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "contracts" / "vectors" / "relay-partners-v1.json"

T0 = 1795000000000  # created_ms (Nov 2026)
CROCK = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
FIELDS = ["v", "type", "relay_id", "name", "origin", "sign_key", "box_key", "created_ms", "seq"]
P = 2**255 - 19


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def seed(label: str) -> bytes:
    return hashlib.sha256(b"orch relay-partners-v1 test key " + label.encode()).digest()


def raw(pub) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def sign_pub(sd: bytes) -> bytes:
    return raw(Ed25519PrivateKey.from_private_bytes(sd).public_key())


def box_pub(sd: bytes) -> bytes:
    return raw(X25519PrivateKey.from_private_bytes(sd).public_key())


def fpr(pub: bytes) -> str:
    n = int.from_bytes(hashlib.sha256(b"ed25519" + pub).digest()[:20], "big")
    s = "".join(CROCK[(n >> (155 - 5 * i)) & 31] for i in range(32))
    return " ".join(s[i : i + 4] for i in range(0, 32, 4))


def sig_input(purpose: str, signed: bytes) -> bytes:
    return b"orch-sig-v1\x00" + purpose.encode() + b"\x00" + signed


def le(n: int) -> bytes:
    return n.to_bytes(32, "little")


# --- Ed25519 point arithmetic, only to check the signing key rule (on the curve, no torsion part)
_Q = 2**255 - 19
_D = -121665 * pow(121666, _Q - 2, _Q) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)
_L = 2**252 + 27742317777372353535851937790883648493


def _ed_add(p, q):
    (x1, y1), (x2, y2) = p, q
    t = _D * x1 * x2 * y1 * y2 % _Q
    return ((x1 * y2 + x2 * y1) * pow(1 + t, _Q - 2, _Q) % _Q, (y1 * y2 + x1 * x2) * pow(1 - t, _Q - 2, _Q) % _Q)


def _ed_mul(n, p):
    r = (0, 1)
    while n:
        if n & 1:
            r = _ed_add(r, p)
        p, n = _ed_add(p, p), n >> 1
    return r


def _ed_decode(k):
    """The point of a 32-byte key, or None when it is not on the curve or not written the canonical way."""
    y = int.from_bytes(k, "little") & ((1 << 255) - 1)
    sign = k[31] >> 7
    if y >= _Q:
        return None
    xx = (y * y - 1) * pow(_D * y * y + 1, _Q - 2, _Q) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q:
        x = x * _I % _Q
    if (x * x - xx) % _Q:
        return None
    if x == 0 and sign:
        return None
    if x & 1 != sign:
        x = _Q - x
    return (x, y)


def _ed_encode(pt):
    x, y = pt
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


# a real key plus a point of order 8: on the curve, canonical, not small-order, but with a torsion part
_A_PT = _ed_decode(sign_pub(seed("relay_a_sign")))
_T8 = next(pt for pt in (_ed_decode(le(y)) for y in range(2, 400)) if pt and _ed_mul(8, _ed_mul(_L, pt)) == (0, 1)
           and _ed_mul(_L, pt) != (0, 1) and _ed_mul(4, _ed_mul(_L, pt)) != (0, 1))
TORSION_KEY = _ed_encode(_ed_add(_A_PT, _ed_mul(_L, _T8)))
OFF_CURVE_KEY = next(le(y) for y in range(2, 400) if _ed_decode(le(y)) is None)


RELAYS = {
    "a": {"relay_id": "rl_aaaaaaaaaa", "name": "Acme AG", "origin": "https://relay.acme.example"},
    "b": {"relay_id": "rl_bbbbbbbbbb", "name": "orch dev", "origin": "https://relay-b.example:8443"},
}


def card_obj(who: str, **over) -> dict:
    r = RELAYS[who]
    c = {
        "v": 1,
        "type": "relay-card",
        "relay_id": r["relay_id"],
        "name": r["name"],
        "origin": r["origin"],
        "sign_key": b64u(sign_pub(seed(f"relay_{who}_sign"))),
        "box_key": b64u(box_pub(seed(f"relay_{who}_box"))),
        "created_ms": T0,
        "seq": 1,
    }
    c.update(over)
    return c


def compact(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def body(card: bytes, who="a", purpose="relay-card", sig: bytes | None = None, extra=None) -> str:
    if sig is None:
        sig = Ed25519PrivateKey.from_private_bytes(seed(f"relay_{who}_sign")).sign(sig_input(purpose, card))
    o = {"card": b64u(card), "sig": b64u(sig)}
    if extra:
        o.update(extra)
    return json.dumps(o, separators=(",", ":"))


def expect(who="a", **over) -> dict:
    e = {"origin": RELAYS[who]["origin"], "fingerprint": fpr(sign_pub(seed(f"relay_{who}_sign")))}
    e.update(over)
    return e


cases = []


def case(name, b, exp, result):
    cases.append({"name": name, "body": b, "expect": exp, "result": result})


A = compact(card_obj("a"))
B = compact(card_obj("b"))
FA = fpr(sign_pub(seed("relay_a_sign")))

# --- cards that pass
case("ok_card_a", body(A), expect("a"), "ok")
case("ok_card_b_with_port", body(B, "b"), expect("b"), "ok")
case("ok_no_expectations", body(A), {}, "ok")
case("ok_fingerprint_lowercase_no_spaces", body(A), expect(fingerprint=FA.replace(" ", "").lower()), "ok")
case("ok_expected_origin_written_differently", body(A), expect(origin="HTTPS://Relay.Acme.Example:443/"), "ok")
case("ok_fields_in_another_order", body(compact(dict(reversed(list(card_obj("a").items()))))), expect(), "ok")
case("ok_higher_seq_new_name", body(compact(card_obj("a", seq=2, name="Acme AG Zürich"))), expect(), "ok")

# --- signature
case("bad_signature_flipped_byte", body(A, sig=bytes([1]) + b"\x00" * 63), expect(), "bad_signature")
_good = Ed25519PrivateKey.from_private_bytes(seed("relay_a_sign")).sign(sig_input("relay-card", A))
case("bad_signature_one_bit", body(A, sig=bytes([_good[0] ^ 1]) + _good[1:]), expect(), "bad_signature")
case("wrong_purpose_msg", body(A, purpose="msg"), expect(), "bad_signature")
case("wrong_purpose_relay_hello", body(A, purpose="relay-hello"), expect(), "bad_signature")
case("signed_by_relay_b_key", body(A, who="b"), expect(), "bad_signature")
case("signature_over_other_card", body(A, sig=Ed25519PrivateKey.from_private_bytes(seed("relay_a_sign")).sign(
    sig_input("relay-card", compact(card_obj("a", seq=2))))), expect(), "bad_signature")

# --- outer body
case("outer_extra_field", body(A, extra={"x": "1"}), expect(), "bad_field")
case("outer_sig_short", json.dumps({"card": b64u(A), "sig": b64u(_good[:63])}, separators=(",", ":")), expect(),
     "bad_field")
case("outer_card_padded_base64", json.dumps({"card": b64u(A) + "=", "sig": b64u(_good)}, separators=(",", ":")),
     expect(), "bad_field")
case("outer_not_json", "card=" + b64u(A), expect(), "bad_json")
_dup = f'{{"card":"{b64u(A)}","card":"{b64u(A)}","sig":"{b64u(_good)}"}}'
case("outer_duplicate_key", _dup, expect(), "bad_json")
case("too_big", body(compact(card_obj("a", name="x" * 5000))), expect(), "too_big")

# --- card fields (each signed correctly, so only the field rule refuses it)
def signed_variant(label, result, **over):
    o = card_obj("a", **over)
    case(label, body(compact(o)), expect(), result)


c = card_obj("a")
c["extra"] = 1
case("card_extra_field", body(compact(c)), expect(), "bad_field")
c = card_obj("a")
del c["box_key"]
case("card_missing_box_key", body(compact(c)), expect(), "bad_field")
case("card_duplicate_key", body(compact(card_obj("a"))[:-1] + b',"seq":1}'), expect(), "bad_json")
signed_variant("card_v2", "bad_field", v=2)
signed_variant("card_v_string", "bad_field", v="1")
signed_variant("card_type_other", "bad_field", type="relay-hello")
signed_variant("card_relay_id_upper", "bad_field", relay_id="rl_AAAAAAAAAA")
signed_variant("card_relay_id_short", "bad_field", relay_id="rl_aaaa")
signed_variant("card_name_empty", "bad_field", name="")
signed_variant("card_name_control_char", "bad_field", name="Acme\nAG")
signed_variant("card_name_spaces_around", "bad_field", name=" Acme AG")
signed_variant("card_name_81_chars", "bad_field", name="a" * 81)
# ORCH-3668: no name can pass for another partner's or show reversed
signed_variant("card_name_zero_width_space", "bad_field", name="Acme\u200b AG")
signed_variant("card_name_zero_width_joiner", "bad_field", name="Acme\u200dAG")
signed_variant("card_name_bidi_override", "bad_field", name="Acme \u202eGA")
signed_variant("card_name_bidi_isolate", "bad_field", name="Acme \u2067AG\u2069")
signed_variant("card_name_byte_order_mark", "bad_field", name="\ufeffAcme AG")
signed_variant("card_name_soft_hyphen", "bad_field", name="Ac\u00adme AG")
signed_variant("card_name_word_joiner", "bad_field", name="Acme\u2060 AG")
signed_variant("card_name_tag_char", "bad_field", name="Acme AG\U000e0041")
signed_variant("card_name_no_break_space", "bad_field", name="Acme\u00a0AG")
signed_variant("card_name_ideographic_space", "bad_field", name="Acme\u3000AG")
signed_variant("card_name_line_separator", "bad_field", name="Acme\u2028AG")
signed_variant("card_name_private_use", "bad_field", name="Acme \ue000AG")
signed_variant("card_name_variation_selector", "bad_field", name="Acme\ufe0f AG")
signed_variant("card_name_hangul_filler", "bad_field", name="Acme \u3164AG")
signed_variant("card_name_combining_grapheme_joiner", "bad_field", name="Acme\u034f AG")
signed_variant("card_name_not_nfc", "bad_field", name="Acme Zu\u0308rich")
signed_variant("card_name_unassigned_invisible", "bad_field", name="Acme\u2065 AG")
signed_variant("card_name_unassigned_specials", "bad_field", name="Acme\ufff0 AG")
signed_variant("card_name_variation_selector_last", "bad_field", name="Acme\U000e01ef AG")
signed_variant("card_name_paragraph_separator", "bad_field", name="Acme\u2029AG")
signed_variant("card_name_private_use_plane_15", "bad_field", name="Acme \U000f0000AG")
signed_variant("card_name_musical_invisible", "bad_field", name="Acme\U0001d173 AG")
signed_variant("ok_name_nfc_umlaut", "ok", name="Acme Z\u00fcrich")
signed_variant("ok_name_other_scripts", "ok", name="\u682a\u5f0f\u4f1a\u793e \u0645\u062b\u0627\u0644 \u041f\u0440\u0438\u043c\u0435\u0440")
signed_variant("card_origin_http", "bad_field", origin="http://relay.acme.example")
signed_variant("card_origin_with_path", "bad_field", origin="https://relay.acme.example/relay")
signed_variant("card_origin_uppercase", "bad_field", origin="https://Relay.acme.example")
signed_variant("card_origin_default_port", "bad_field", origin="https://relay.acme.example:443")
signed_variant("card_origin_trailing_slash", "bad_field", origin="https://relay.acme.example/")
signed_variant("card_origin_user_info", "bad_field", origin="https://x@relay.acme.example")
signed_variant("card_origin_empty_label", "bad_field", origin="https://relay..acme.example")
signed_variant("card_origin_kelvin_sign", "bad_field", origin="https://relay.\u212aelvin.example")
case("card_name_lone_surrogate_escape", body(compact(card_obj("a", name="Acme X")).replace(b"Acme X", b"Acme \\ud800")),
     expect(), "bad_json")
signed_variant("card_seq_zero", "bad_field", seq=0)
signed_variant("card_created_negative", "bad_field", created_ms=-1)
signed_variant("card_created_too_big", "bad_json", created_ms=2**53)  # strict reading: whole numbers within 2^53 - 1
signed_variant("card_sign_key_short", "bad_field", sign_key=b64u(b"\x01" * 31))
signed_variant("card_box_key_padded", "bad_field", box_key=b64u(box_pub(seed("relay_a_box"))) + "=")

# --- bad keys: a key that fails its rule is refused before the signature is looked at
case("sign_key_identity_small_order", body(compact(card_obj("a", sign_key=b64u(le(1))))), expect(), "bad_key")
case("sign_key_zero_small_order", body(compact(card_obj("a", sign_key=b64u(le(0))))), expect(), "bad_key")
case("sign_key_torsion_part", body(compact(card_obj("a", sign_key=b64u(TORSION_KEY))), sig=_good), expect(),
     "bad_key")
case("sign_key_off_curve", body(compact(card_obj("a", sign_key=b64u(OFF_CURVE_KEY))), sig=_good), expect(), "bad_key")
case("sign_key_not_canonical", body(compact(card_obj("a", sign_key=b64u(le(P + 1))))), expect(), "bad_key")
LOW_ORDER_U = [
    0,
    1,
    0x00B8495F16056286FDB1329CEB8D09DA6AC49FF1FAE35616AEB8413B7C7AEBE0,
    0x57119FD0DD4E22D8868E1C58C45C44045BEF839C55B1D0B1248C50A3BC959C5F,
    P - 1,
]
for u in LOW_ORDER_U:  # a low-order point gives an all-zero shared secret
    try:
        X25519PrivateKey.from_private_bytes(seed("probe")).exchange(X25519PublicKey.from_public_bytes(le(u)))
        raise SystemExit(f"not low order: {u:x}")
    except ValueError:
        pass
for i, u in enumerate(LOW_ORDER_U):
    case(f"box_key_low_order_{i}", body(compact(card_obj("a", box_key=b64u(le(u))))), expect(), "bad_box_key")
case("box_key_not_canonical_p", body(compact(card_obj("a", box_key=b64u(le(P))))), expect(), "bad_box_key")
case("box_key_not_canonical_p_plus_1", body(compact(card_obj("a", box_key=b64u(le(P + 1))))), expect(), "bad_box_key")
_hb = bytearray(box_pub(seed("relay_a_box")))
_hb[31] |= 0x80
case("box_key_high_bit_set", body(compact(card_obj("a", box_key=b64u(bytes(_hb))))), expect(), "bad_box_key")

# --- what the reader expects
case("wrong_origin", body(A), expect(origin="https://relay.other.example"), "wrong_origin")
case("wrong_origin_port", body(B, "b"), expect("b", origin="https://relay-b.example"), "wrong_origin")
case("wrong_fingerprint", body(A), expect(fingerprint=fpr(sign_pub(seed("relay_b_sign")))), "wrong_fingerprint")
case("wrong_fingerprint_one_char", body(A), expect(fingerprint=("1" if FA[0] != "1" else "2") + FA[1:]),
     "wrong_fingerprint")
case("wrong_relay_id", body(A), expect(relay_id="rl_bbbbbbbbbb"), "wrong_relay")

box_keys = [{"name": "relay_a_box", "key": b64u(box_pub(seed("relay_a_box"))), "ok": True},
            {"name": "relay_b_box", "key": b64u(box_pub(seed("relay_b_box"))), "ok": True}]
box_keys += [{"name": f"low_order_{i}", "key": b64u(le(u)), "ok": False} for i, u in enumerate(LOW_ORDER_U)]
box_keys += [{"name": "u_is_p", "key": b64u(le(P)), "ok": False},
             {"name": "u_is_p_plus_1", "key": b64u(le(P + 1)), "ok": False},
             {"name": "high_bit", "key": b64u(bytes(_hb)), "ok": False}]

fingerprints = [
    {"name": f"relay_{w}", "sign_key": b64u(sign_pub(seed(f"relay_{w}_sign"))),
     "key_id": hashlib.sha256(b"ed25519" + sign_pub(seed(f"relay_{w}_sign"))).digest()[:8].hex(),
     "fingerprint": fpr(sign_pub(seed(f"relay_{w}_sign")))}
    for w in ("a", "b")
]

origins = [
    {"in": "https://relay.acme.example", "out": "https://relay.acme.example"},
    {"in": "HTTPS://Relay.Acme.Example:443/", "out": "https://relay.acme.example"},
    {"in": "https://relay.acme.example.", "out": "https://relay.acme.example"},
    {"in": "https://relay-b.example:8443", "out": "https://relay-b.example:8443"},
    {"in": "http://127.0.0.1:80", "out": "http://127.0.0.1"},
    {"in": "https://relay.acme.example/path", "out": None},
    {"in": "https://x@relay.acme.example", "out": None},
    {"in": "https://relay.acme.example:0", "out": None},
    {"in": "https://relay.acme.example:08443", "out": None},
    {"in": "ftp://relay.acme.example", "out": None},
    {"in": "https://[::1]:8443", "out": None},
    {"in": "https://relay.acme.example//", "out": None},
    {"in": "https://relay..acme.example", "out": None},
    {"in": "https://-relay.acme.example", "out": None},
    {"in": "https://relay-.acme.example", "out": None},
    {"in": "https://relay.\u212aelvin.example", "out": None},
]


# ---------------------------------------------------------------- ORCH-3384: invite text and statements (5-7)

HELLO = ["v", "type", "invite_id", "a_relay_id", "a_sign_key", "b_card_sha256", "created_ms", "nonce"]
ACCEPT = ["v", "type", "conn_id", "invite_id", "from_relay", "to_relay", "a_card_sha256", "b_card_sha256",
          "created_ms"]
STATE = ["v", "type", "conn_id", "from_relay", "to_relay", "state", "created_ms"]
SECRET = b64u(hashlib.sha256(b"invite secret").digest())
INVITE_ID = "pi_cccccccccc"


def ordered(fields, obj) -> bytes:
    return b"{" + b",".join(compact(k) + b":" + compact(obj[k]) for k in fields) + b"}"


def signed(who, purpose, b: bytes) -> str:
    return b64u(Ed25519PrivateKey.from_private_bytes(seed(f"relay_{who}_sign")).sign(sig_input(purpose, b)))


A_SHA = b64u(hashlib.sha256(A).digest())
B_SHA = b64u(hashlib.sha256(B).digest())
hello_obj = {"v": 1, "type": "relay-hello", "invite_id": INVITE_ID, "a_relay_id": RELAYS["a"]["relay_id"],
             "a_sign_key": b64u(sign_pub(seed("relay_a_sign"))), "b_card_sha256": B_SHA, "created_ms": T0,
             "nonce": b64u(hashlib.sha256(b"nonce").digest()[:16])}
HB = ordered(HELLO, hello_obj)
CONN = b64u(hashlib.sha256(HB).digest())
accept_obj = {"v": 1, "type": "relay-accept", "conn_id": CONN, "invite_id": INVITE_ID,
              "from_relay": RELAYS["a"]["relay_id"], "to_relay": RELAYS["b"]["relay_id"], "a_card_sha256": A_SHA,
              "b_card_sha256": B_SHA, "created_ms": T0 + 60000}
state_obj = {"v": 1, "type": "relay-state", "conn_id": CONN, "from_relay": RELAYS["b"]["relay_id"],
             "to_relay": RELAYS["a"]["relay_id"], "state": "paused", "created_ms": T0 + 120000}
LINK = ["v", "type", "conn_id", "from_relay", "to_relay", "link_id", "ver", "ws", "ws_name", "ws_key", "peer_ws",
        "send", "recv", "created_ms"]
link_obj = {"v": 1, "type": "relay-link", "conn_id": CONN, "from_relay": RELAYS["b"]["relay_id"],
            "to_relay": RELAYS["a"]["relay_id"], "link_id": "fl_" + "d" * 20, "ver": T0 + 180000,
            "ws": "ws_eeeeeeeeee", "ws_name": "Procurement", "ws_key": b64u(sign_pub(seed("workspace_e_sign"))),
            "peer_ws": "", "send": "text", "recv": "", "created_ms": T0 + 180000}
KINDS = {"relay-hello": (HELLO, hello_obj, "b"), "relay-accept": (ACCEPT, accept_obj, "a"),
         "relay-state": (STATE, state_obj, "b"), "relay-link": (LINK, link_obj, "b")}

statements = []


def stmt(name, purpose, b: bytes, result, signer=None, sign_as=None):
    fields, _, who = KINDS[purpose]
    statements.append({"name": name, "purpose": purpose, "fields": fields,
                       "key": b64u(sign_pub(seed(f"relay_{who}_sign"))), "bytes": b64u(b),
                       "sig": signed(signer or who, sign_as or purpose, b), "result": result})


for purpose, (fields, obj, who) in KINDS.items():
    short = purpose.removeprefix("relay-")
    good = ordered(fields, obj)
    stmt(f"{short}_ok", purpose, good, "ok")
    stmt(f"{short}_signed_by_the_other_relay", purpose, good, "bad_signature", signer="b" if who == "a" else "a")
    stmt(f"{short}_signed_for_another_purpose", purpose, good, "bad_signature",
         sign_as="relay-card" if purpose != "relay-card" else "relay-hello")
    stmt(f"{short}_extra_field", purpose, compact({**obj, "x": "y"}), "bad_field")
    stmt(f"{short}_missing_field", purpose, compact({k: v for k, v in obj.items() if k != fields[2]}), "bad_field")
    stmt(f"{short}_v2", purpose, ordered(fields, {**obj, "v": 2}), "bad_field")
    stmt(f"{short}_other_type", purpose, ordered(fields, {**obj, "type": "relay-card"}), "bad_field")
    stmt(f"{short}_negative_time", purpose, ordered(fields, {**obj, "created_ms": -1}), "bad_field")
    stmt(f"{short}_number_as_id", purpose, ordered(fields, {**obj, fields[2]: 5}), "bad_field")
    stmt(f"{short}_duplicate_key", purpose, good[:-1] + b',"v":1}', "bad_json")
    stmt(f"{short}_fraction", purpose, ordered(fields, {**obj, "created_ms": 1.5}).replace(b"1.5", b"1.5"),
         "bad_json")
# ORCH-3386: the number of a link statement is a whole number from 1
for name, ver in (("zero", 0), ("negative", -1), ("as_text", "7"), ("true", True)):
    stmt(f"link_ver_{name}", "relay-link", ordered(LINK, {**link_obj, "ver": ver}), "bad_field")
stmt("link_ver_too_big", "relay-link", ordered(LINK, {**link_obj, "ver": 2**53}), "bad_json")
# field order does not matter for the reading (the signature covers the bytes as sent)
stmt("state_other_order_ok", "relay-state", compact(dict(reversed(list(state_obj.items())))), "ok")

INVITE = f"orch-partner:1:{RELAYS['a']['origin']}:{RELAYS['a']['relay_id']}:{FA.replace(' ', '')}:{INVITE_ID}:{SECRET}"
INVITE_B = f"orch-partner:1:{RELAYS['b']['origin']}:{RELAYS['b']['relay_id']}:{fpr(sign_pub(seed('relay_b_sign'))).replace(' ', '')}:{INVITE_ID}:{SECRET}"
invites = [
    {"text": INVITE, "ok": True, "origin": RELAYS["a"]["origin"], "relay_id": RELAYS["a"]["relay_id"],
     "fingerprint": FA.replace(" ", ""), "invite_id": INVITE_ID, "secret": SECRET},
    {"text": "  " + INVITE_B + "\n", "ok": True, "origin": RELAYS["b"]["origin"], "relay_id": RELAYS["b"]["relay_id"],
     "fingerprint": fpr(sign_pub(seed("relay_b_sign"))).replace(" ", ""), "invite_id": INVITE_ID, "secret": SECRET},
    {"text": INVITE.replace("orch-partner:1:", "orch-partner:2:"), "ok": False},
    {"text": INVITE.replace(RELAYS["a"]["origin"], "https://Relay.Acme.Example"), "ok": False},
    {"text": INVITE.replace(RELAYS["a"]["origin"], RELAYS["a"]["origin"] + "/x"), "ok": False},
    {"text": INVITE.replace(RELAYS["a"]["relay_id"], "rl_AAAAAAAAAA"), "ok": False},
    {"text": INVITE.replace(INVITE_ID, "pi_ccc"), "ok": False},
    {"text": INVITE.replace(SECRET, SECRET[:-2]), "ok": False},
    {"text": INVITE.replace(FA.replace(" ", ""), FA.replace(" ", "").lower()), "ok": False},
    {"text": INVITE.replace(FA.replace(" ", ""), FA.replace(" ", "")[:-1]), "ok": False},
]

# ------------------------------------------------------------------------------------------------------------------
# ORCH-3385, section 9: signed calls (RFC 9421 profile), signed answers, sealed items (HPKE, RFC 9180), opened items.
# HPKE here is written from RFC 9180 with the cryptography primitives only; the official vector of the suite is
# replayed first, so the Rust and Python readers are both tied to the RFC, not to each other.
import hmac as _hmac
import struct as _struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _hx(salt: bytes, ikm: bytes) -> bytes:
    return _hmac.new(salt, ikm, hashlib.sha256).digest()


def _hexp(prk: bytes, info: bytes, n: int) -> bytes:
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = _hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:n]


KEM_SUITE = b"KEM" + _struct.pack(">H", 0x20)
HPKE_SUITE = b"HPKE" + _struct.pack(">HHH", 0x20, 1, 2)


def _lx(suite, salt, label, ikm):
    return _hx(salt, b"HPKE-v1" + suite + label + ikm)


def _le(suite, prk, label, info, n):
    return _hexp(prk, _struct.pack(">H", n) + b"HPKE-v1" + suite + label + info, n)


def _x(sk: bytes, pk: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(sk).exchange(X25519PublicKey.from_public_bytes(pk))


def hpke_derive(ikm: bytes):
    sk = _le(KEM_SUITE, _lx(KEM_SUITE, b"", b"dkp_prk", ikm), b"sk", b"", 32)
    return sk, box_pub(sk)


def _schedule(pk_e, pk_r, dh, info):
    ss = _le(KEM_SUITE, _lx(KEM_SUITE, b"", b"eae_prk", dh), b"shared_secret", pk_e + pk_r, 32)
    ctx = b"\x00" + _lx(HPKE_SUITE, b"", b"psk_id_hash", b"") + _lx(HPKE_SUITE, b"", b"info_hash", info)
    secret = _lx(HPKE_SUITE, ss, b"secret", b"")
    return _le(HPKE_SUITE, secret, b"key", ctx, 32), _le(HPKE_SUITE, secret, b"base_nonce", ctx, 12)


def hpke_seal(pk_r: bytes, info: bytes, aad: bytes, pt: bytes, ikm_e: bytes):
    sk_e, pk_e = hpke_derive(ikm_e)
    key, nonce = _schedule(pk_e, pk_r, _x(sk_e, pk_r), info)
    return pk_e, AESGCM(key).encrypt(nonce, pt, aad)


RFC = {  # CFRG test-vectors.json: mode 0, kem 0x0020, kdf 0x0001, aead 0x0002
    "ikmE": "2cd7c601cefb3d42a62b04b7a9041494c06c7843818e0ce28a8f704ae7ab20f9",
    "skRm": "497b4502664cfea5d5af0b39934dac72242a74f8480451e1aee7d6a53320333d",
    "pkRm": "430f4b9859665145a6b1ba274024487bd66f03a2dd577d7753c68d7d7d00c00c",
    "info": "4f6465206f6e2061204772656369616e2055726e",
    "aad": "436f756e742d30",
    "pt": "4265617574792069732074727574682c20747275746820626561757479",
    "enc": "6c93e09869df3402d7bf231bf540fadd35cd56be14f97178f0954db94b7fc256",
    "ct": "e5d84cd531cfb583096e7cfa9641bd3079cf3a91cda813c52deb5f512be9931980a41de125a925cdad859d5b7a",
}
_e, _c = hpke_seal(bytes.fromhex(RFC["pkRm"]), bytes.fromhex(RFC["info"]), bytes.fromhex(RFC["aad"]),
                   bytes.fromhex(RFC["pt"]), bytes.fromhex(RFC["ikmE"]))
assert (_e.hex(), _c.hex()) == (RFC["enc"], RFC["ct"]), "HPKE does not match RFC 9180"

RA, RB = RELAYS["a"]["relay_id"], RELAYS["b"]["relay_id"]
B_BOX_SK = seed("relay_b_box")
B_BOX = box_pub(B_BOX_SK)
A_BOX = box_pub(seed("relay_a_box"))


def box_kid(pk: bytes) -> str:
    return hashlib.sha256(b"x25519" + pk).hexdigest()[:16]


def item_info(fr, to, kid):
    return b"orch-fed-v1 item" + b"".join(b"\x00" + p.encode() for p in (fr, to, kid))


def item_aad(fr, to, iid):
    return b"orch-fed-v1" + b"".join(b"\x00" + p.encode() for p in (fr, to, iid))


ITEM = ["v", "type", "id", "from", "to", "created_ms", "reply_to", "envelope"]
IID = "fx_" + "a" * 20
item_obj = {"v": 1, "type": "text", "id": IID, "from": f"ws_aaaa000001@{RA}", "to": f"ws_bbbb000002@{RB}",
            "created_ms": T0, "reply_to": None, "envelope": {"v": 1, "msg": {"text": "Offer v3 is ready"}}}
PLAIN = ordered(ITEM, item_obj)

seals = []


def seal_case(name, result, info_kid=None, aad_to=RB, aad_id=IID, box=B_BOX, flip=False, enc_zero=False,
              wire_id=IID, wire_to=RB):
    enc, ct = hpke_seal(box, item_info(RA, RB, info_kid or box_kid(B_BOX)), item_aad(RA, aad_to, aad_id), PLAIN,
                        hashlib.sha256(b"ikm " + name.encode()).digest())
    if flip:
        ct = ct[:-1] + bytes([ct[-1] ^ 1])
    if enc_zero:
        enc = bytes(32)
    seals.append({"name": name, "box_secret": b64u(B_BOX_SK), "box_key_id": box_kid(B_BOX), "from_relay": RA,
                  "to_relay": wire_to, "id": wire_id, "enc": b64u(enc), "ct": b64u(ct),
                  "plain": b64u(PLAIN) if result == "ok" else None, "result": result})


seal_case("seal_ok", "ok")
seal_case("seal_other_id_in_aad", "bad_seal", aad_id="fx_" + "b" * 20)
seal_case("seal_moved_to_another_id", "bad_seal", wire_id="fx_" + "c" * 20)
seal_case("seal_other_receiver_in_aad", "bad_seal", aad_to="rl_zzzzzzzzzz")
seal_case("seal_other_box_key_id_in_info", "bad_seal", info_kid="0000000000000000")
seal_case("seal_to_another_box_key", "bad_seal", box=A_BOX)
seal_case("seal_ct_changed", "bad_seal", flip=True)
seal_case("seal_enc_all_zero", "bad_seal", enc_zero=True)

items = []


def item_case(name, obj_or_bytes, result, now=T0, iid=IID):
    b = obj_or_bytes if isinstance(obj_or_bytes, bytes) else ordered(ITEM, obj_or_bytes)
    items.append({"name": name, "plain": b64u(b), "id": iid, "from_relay": RA, "to_relay": RB, "now_ms": now,
                  "result": result})


item_case("item_ok", item_obj, "ok")
item_case("item_reply_ok", {**item_obj, "reply_to": "fx_" + "b" * 20}, "ok")
item_case("item_other_id", item_obj, "bad_item", iid="fx_" + "b" * 20)
item_case("item_v2", {**item_obj, "v": 2}, "bad_item")
item_case("item_extra_field", compact({**item_obj, "x": 1}), "bad_item")
item_case("item_missing_envelope", compact({k: v for k, v in item_obj.items() if k != "envelope"}), "bad_item")
item_case("item_envelope_string", {**item_obj, "envelope": "x"}, "bad_item")
item_case("item_duplicate_key", PLAIN[:-1] + b',"v":1}', "bad_item")
item_case("item_bad_reply_to", {**item_obj, "reply_to": "fx_x"}, "bad_item")
item_case("item_from_other_relay", {**item_obj, "from": "ws_aaaa000001@rl_zzzzzzzzzz"}, "wrong_address")
item_case("item_to_other_relay", {**item_obj, "to": "ws_bbbb000002@rl_zzzzzzzzzz"}, "wrong_address")
item_case("item_to_not_a_workspace", {**item_obj, "to": f"ph_bbbb000002@{RB}"}, "wrong_address")
item_case("item_task", {**item_obj, "type": "delegate"}, "type_not_allowed")
item_case("item_eight_days_old", item_obj, "too_old", now=T0 + 8 * 86400 * 1000)
item_case("item_ten_minutes_ahead", item_obj, "too_old", now=T0 - 600 * 1000)
item_case("item_too_big", {**item_obj, "envelope": {"pad": "x" * 65536}}, "bad_item")

CALL_C = '("@method" "@authority" "@path" "@query" "content-digest")'
ANS_C = '("@status" "content-digest" "signature";req;key="fed")'
AUTH_B = RELAYS["b"]["origin"].removeprefix("https://")
A_SK = Ed25519PrivateKey.from_private_bytes(seed("relay_a_sign"))
B_SK = Ed25519PrivateKey.from_private_bytes(seed("relay_b_sign"))
T0S = T0 // 1000


def kid(pub: bytes) -> str:
    return hashlib.sha256(b"ed25519" + pub).hexdigest()[:16]


def digest(b: bytes) -> str:
    return "sha-256=:" + base64.b64encode(hashlib.sha256(b).digest()).decode() + ":"


def params(comp, created, nonce, keyid, tag):
    return f'{comp};created={created};nonce="{nonce}";keyid="{keyid}";alg="ed25519";tag="{tag}"'


def call_base(auth, dg, p, method="POST", path="/fed/v1/deliver"):
    return (f'"@method": {method}\n"@authority": {auth}\n"@path": {path}\n"@query": ?\n'
            f'"content-digest": {dg}\n"@signature-params": {p}')


def answer_base(status, dg, call_sig, p):
    return f'"@status": {status}\n"content-digest": {dg}\n"signature";req;key="fed": {call_sig}\n"@signature-params": {p}'


def sv(sig: bytes) -> str:
    return ":" + base64.b64encode(sig).decode() + ":"


CALL_BODY = compact({"v": 1, "from_relay": RA, "to_relay": RB, "items": [
    {"id": IID, "enc": seals[0]["enc"], "ct": seals[0]["ct"]}]})
NONCE = b64u(hashlib.sha256(b"call nonce").digest()[:16])
calls = []


def call_case(name, result, body=CALL_BODY, auth=AUTH_B, signer=A_SK, keyid=None, tag="orch-relay-call",
              comp=CALL_C, created=T0S, nonce=NONCE, label="fed", input_over=None, sig_over=None, dg_over=None,
              method="POST", base_body=None):
    keyid = keyid or kid(sign_pub(seed("relay_a_sign")))
    p = params(comp, created, nonce, keyid, tag)
    dg = digest(base_body if base_body is not None else body)
    base = call_base(auth, dg, p, method=method)
    sig = signer.sign(base.encode())
    calls.append({"name": name, "key": b64u(sign_pub(seed("relay_a_sign"))), "authority": AUTH_B,
                  "body": b64u(body), "content_digest": dg_over or digest(body),
                  "signature_input": input_over or f"{label}={p}", "signature": sig_over or f"{label}={sv(sig)}",
                  "base": base if result == "ok" else None, "created": created, "result": result})


call_case("call_ok", "ok")
call_case("call_body_changed_after_signing", "bad_digest", base_body=CALL_BODY,
          body=CALL_BODY.replace(b'"v":1', b'"v":2'), dg_over=digest(CALL_BODY))
call_case("call_digest_fixed_but_not_signed_again", "unknown_key", body=CALL_BODY.replace(b'"v":1', b'"v":2'),
          base_body=CALL_BODY)
call_case("call_digest_sha512", "bad_digest", dg_over="sha-512=:AAAA:")
call_case("call_signed_by_another_key", "unknown_key", signer=B_SK)
call_case("call_signed_for_another_relay", "unknown_key", auth="relay.other.example")
call_case("call_signed_as_get", "unknown_key", method="GET")
call_case("call_other_label", "bad_signature", label="sig1")
call_case("call_answer_tag", "bad_signature", tag="orch-relay-answer")
call_case("call_extra_component", "bad_signature",
          comp='("@method" "@authority" "@path" "@query" "content-digest" "content-type")')
call_case("call_components_reordered", "bad_signature",
          comp='("@authority" "@method" "@path" "@query" "content-digest")')
call_case("call_params_reordered", "bad_signature", input_over="fed=" + CALL_C + f';nonce="{NONCE}";created={T0S};'
          f'keyid="{kid(sign_pub(seed("relay_a_sign")))}";alg="ed25519";tag="orch-relay-call"')
call_case("call_short_nonce", "bad_signature", nonce=b64u(b"12345678"))
call_case("call_keyid_upper_case", "bad_signature", keyid=kid(sign_pub(seed("relay_a_sign"))).upper())
call_case("call_created_leading_zero", "bad_signature",
          input_over="fed=" + params(CALL_C, f"0{T0S}", NONCE, kid(sign_pub(seed("relay_a_sign"))), "orch-relay-call"))
call_case("call_signature_63_bytes", "bad_signature", sig_over="fed=" + sv(bytes(63)))
call_case("call_signature_not_base64", "bad_signature", sig_over="fed=:not base64:")
call_case("call_second_signature_member", "bad_signature",
          sig_over="fed=" + sv(bytes(64)) + ", fed2=" + sv(bytes(64)))

answers = []
GOOD_CALL_SIG = calls[0]["signature"].removeprefix("fed=")


def answer_case(name, result, status=200, body=b'{"results":[{"id":"' + IID.encode() + b'","result":"accepted"}]}',
                signer=B_SK, call_sig=GOOD_CALL_SIG, bound=GOOD_CALL_SIG, tag="orch-relay-answer", sig_status=None):
    p = params(ANS_C, T0S + 1, b64u(hashlib.sha256(b"answer nonce").digest()[:16]), kid(sign_pub(seed("relay_b_sign"))),
               tag)
    base = answer_base(sig_status or status, digest(body), bound, p)
    answers.append({"name": name, "key": b64u(sign_pub(seed("relay_b_sign"))), "status": status, "body": b64u(body),
                    "content_digest": digest(body), "signature_input": f"fed={p}",
                    "signature": "fed=" + sv(signer.sign(base.encode())), "call_signature": call_sig,
                    "base": base if result == "ok" else None, "result": result})


answer_case("answer_ok", "ok")
answer_case("answer_refusal_ok", "ok", status=403, body=b'{"error":"paused","message":"The partnership is paused."}')
answer_case("answer_for_another_call", "bad", bound=sv(bytes(64)))
answer_case("answer_signed_by_the_caller", "bad", signer=A_SK)
answer_case("answer_with_call_tag", "bad", tag="orch-relay-call")
answer_case("answer_status_changed", "bad", status=403, sig_status=200)

FED = {
    "hpke_rfc9180": RFC,
    "seals": seals,
    "items": items,
    "item_fields": ITEM,
    "calls": calls,
    "answers": answers,
}

doc = {
    "about": "Relay keys and the relay card (contracts/relay-partners.md). Generated by "
    "scripts/gen_relay_partners_vectors.py; do not edit by hand.",
    "version": 1,
    "card_fields": FIELDS,
    "purposes": ["relay-card", "relay-hello", "relay-accept", "relay-call", "relay-answer", "relay-link",
                 "relay-withdraw", "relay-state"],
    "cards": cases,
    "box_keys": box_keys,
    "fingerprints": fingerprints,
    "origins": origins,
    "connect": {"card_a_sha256": A_SHA, "card_b_sha256": B_SHA, "hello_bytes": b64u(HB), "conn_id": CONN},
    "statements": statements,
    "invites": invites,
    "fed": FED,
}
OUT.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {OUT.relative_to(ROOT)}: {len(cases)} card cases")

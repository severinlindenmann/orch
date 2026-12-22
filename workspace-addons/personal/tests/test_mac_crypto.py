"""This Mac's crypto against the shared contract vectors (ORCH-4452): every case of mac-seal-v1.json,
mac-check-v1.json and msgsig-v2-p256.json, and the CFRG HPKE vector of this suite."""

import json

import pytest
from conftest import CONTRACTS
from orch import msgsig

from orch_personal import maccrypto as mc

V = CONTRACTS / "vectors"
SEAL = json.loads((V / "mac-seal-v1.json").read_text())
CHECK = json.loads((V / "mac-check-v1.json").read_text())
SIG = json.loads((V / "msgsig-v2-p256.json").read_text())


def test_hpke_matches_the_cfrg_vector_of_this_suite():
    v = {k: bytes.fromhex(x) for k, x in SEAL["rfc9180"].items() if k != "note"}
    enc, ct = mc.hpke_seal(v["pkRm"], v["info"], v["aad"], v["pt"], ikm_e=v["ikmE"])
    assert enc == v["enc"] and ct == v["ct"]
    sk_r = mc.derive_key_pair(v["ikmR"])
    assert mc.pub65(sk_r) == v["pkRm"]
    assert mc.hpke_open(enc, sk_r, v["info"], v["aad"], ct) == v["pt"]


@pytest.mark.parametrize("case", SEAL["cases"], ids=lambda c: c["name"])
def test_seal_cases(case):
    sk = mc.private_from_bytes(bytes.fromhex(case["recipient_sk"]))
    sealed = msgsig.b64url_decode_strict(case["sealed"])
    info_open = bytes.fromhex(case["info_hex"])
    if case["opens"]:
        assert mc.open_sealed(sk, info_open, sealed) == bytes.fromhex(case["plaintext_hex"])
    else:
        with pytest.raises(mc.Bad):
            mc.open_sealed(sk, info_open, sealed)
    if case["name"] in (
        "request_inline",
        "result_with_file",
        "request_empty_args",
    ):  # same bytes from our seal
        pk = bytes.fromhex(case["recipient_pk"])
        obj, file = mc.unframe(bytes.fromhex(case["plaintext_hex"]))
        again = mc.seal(
            pk, bytes.fromhex(case["sealed_with_info_hex"]), obj, file, ikm_e=bytes.fromhex(case["ikmE"])
        )
        assert again == sealed


def test_info_is_built_as_the_contract_says():
    c = SEAL["cases"][0]
    assert mc.seal_info(
        "req", "mq_0123456789ABCDEFGHJKMNPQRS", "ws_aaaaaaaaaa", "ph_macdevice01", "mac.screenshot"
    ) == bytes.fromhex(c["info_hex"])


@pytest.mark.parametrize("case", CHECK["cases"], ids=lambda c: c["name"])
def test_key_check_codes(case):
    b = {k: bytes.fromhex(case[k]) for k in ("mac_sign_key", "ws_sign_key", "nm", "nw")}
    assert (
        mc.check_commit(case["round_id"], b["mac_sign_key"], b["ws_sign_key"], b["nm"]).hex()
        == case["commit"]
    )
    t = mc.check_transcript(case["round_id"], b["ws_sign_key"], b["mac_sign_key"], b["nm"], b["nw"])
    assert t.hex() == case["transcript"]
    assert (mc.check_code("A", t), mc.check_code("B", t)) == (case["code_a"], case["code_b"])


@pytest.mark.parametrize("case", SIG["raw"], ids=lambda c: c["name"])
def test_raw_signatures(case):
    assert (
        mc.verify_raw(
            bytes.fromhex(case["pub"]), bytes.fromhex(case["msg_hex"]), bytes.fromhex(case["sig_hex"])
        )
        is case["ok"]
    )


@pytest.mark.parametrize("case", SIG["envelopes"], ids=lambda c: c["name"])
def test_envelopes(case):
    pub = bytes.fromhex(SIG["parties"][case["party"]]["pub"])
    if case["expect"] == "ok":
        assert isinstance(mc.verify_v2(case["envelope"], case["purpose"], pub), dict)
    else:
        with pytest.raises(mc.Bad) as e:
            mc.verify_v2(case["envelope"], case["purpose"], pub)
        assert e.value.code == case["expect"]


def test_key_id_and_fingerprint():
    for p in SIG["parties"].values():
        pub = bytes.fromhex(p["pub"])
        assert mc.key_id(pub) == p["key_id"] and mc.fingerprint(pub) == p["fingerprint"]


@pytest.mark.parametrize(
    "case", [c for c in SIG["seal_statements"] if c["signer"] == "mac"], ids=lambda c: c["name"]
)
def test_mac_seal_statements(case):
    pub = bytes.fromhex(SIG["parties"]["mac"]["pub"])
    device = (
        json.loads(SIG["seal_statements"][0]["signed"])["device"]
        if isinstance(SIG["seal_statements"][0]["signed"], str)
        else SIG["seal_statements"][0]["signed"]["device"]
    )
    try:
        m = mc.verify_v2(case["envelope"], "seal-key", pub)
        mc.mac_seal_statement_ok(m, device)
        ok = True
    except mc.Bad:
        ok = False
    assert ok is case["ok"]


def test_sign_raw_is_low_s_and_verifies():
    sk = mc.new_seal_key()
    for i in range(20):
        sig = mc.sign_raw(sk, b"x%d" % i)
        assert int.from_bytes(sig[32:], "big") <= mc.HALF_N
        assert mc.verify_raw(mc.pub33(sk), b"x%d" % i, sig)


def test_ids():
    i = mc.new_id("mq_")
    assert mc.is_id("mq_", i) and not mc.is_id("mq_", i.lower()) and not mc.is_id("ma_", i)


def test_seal_round_trip_and_frame():
    sk = mc.new_seal_key()
    info = mc.seal_info("res", mc.new_id("ma_"), "ph_0123456789", "ws_0123456789", "mac.files_get")
    sealed = mc.seal(mc.pub65(sk), info, {"name": "a.pdf"}, b"%PDF-1.7 hello")
    assert mc.unframe(mc.open_sealed(sk, info, sealed)) == ({"name": "a.pdf"}, b"%PDF-1.7 hello")
    with pytest.raises(mc.Bad):
        mc.open_sealed(sk, info + b"x", sealed)

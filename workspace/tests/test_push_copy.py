"""ORCH-5809: the signed copy of a push's words (contracts/msgsig.md "Push copy"). The vectors are
replayed by the relay too (relay/tests/push_copy.rs)."""

import json
from pathlib import Path

import pytest

from orch import msgsig, msgtrust, onesend, relay, signkey

CASES = json.loads(
    (Path(__file__).parents[2] / "contracts" / "vectors" / "push-copy-v1.json").read_text(encoding="utf-8")
)["cases"]
SEED = bytes([7]) * 32


@pytest.fixture
def key(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    priv = Ed25519PrivateKey.from_private_bytes(SEED)
    pub = priv.public_key().public_bytes_raw()
    monkeypatch.setattr(signkey, "public_key", lambda root: pub)
    monkeypatch.setattr(signkey, "sign_bytes", lambda root, data: priv.sign(data))
    return pub


def sealed(tmp_path, message):
    """`message` as the outbox holds it: with this workspace's envelope over it."""
    out = msgtrust.seal_v2(tmp_path, message)
    assert "envelope" in out
    return out


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_copy_says_the_words_alone_and_is_signed_for_push(tmp_path, key, case):
    env = msgtrust.push_copy(tmp_path, sealed(tmp_path, case["message"]))
    signed = msgsig.read_envelope(env).signed
    assert json.loads(signed) == case["copy"]
    keys = [(case["message"]["from"], key)]
    assert msgsig.verify(env, "push", keys)[1] == case["copy"]
    with pytest.raises(msgsig.SigError):
        msgsig.verify(env, "msg", keys)  # never a message's signature


def test_only_a_relay_that_serves_it_gets_the_copy(tmp_path, key, monkeypatch):
    raw = json.dumps(sealed(tmp_path, CASES[0]["message"])).encode("utf-8")
    monkeypatch.setattr(onesend, "serves", lambda root, what=onesend.FANOUT: False)
    assert relay._with_push_copy(tmp_path, raw) == raw
    monkeypatch.setattr(onesend, "serves", lambda root, what=onesend.FANOUT: what == onesend.PUSH_COPY)
    sent = json.loads(relay._with_push_copy(tmp_path, raw))
    copy = sent.pop("push_envelope")
    assert sent == json.loads(raw)
    assert json.loads(msgsig.read_envelope(copy).signed) == CASES[0]["copy"]


def test_a_state_or_an_unsigned_message_has_no_copy(tmp_path, key):
    m = CASES[0]["message"]
    assert msgtrust.push_copy(tmp_path, m) is None
    assert msgtrust.push_copy(tmp_path, {**m, "envelope": {}}) is None
    assert msgtrust.push_copy(tmp_path, sealed(tmp_path, {**m, "kind": "state"})) is None


def test_words_changed_beside_the_signature_are_never_signed(tmp_path, key):
    changed = {**sealed(tmp_path, CASES[0]["message"]), "summary": "Other words"}
    assert json.loads(msgsig.read_envelope(msgtrust.push_copy(tmp_path, changed)).signed) == CASES[0]["copy"]
    forged = sealed(tmp_path, CASES[0]["message"])
    other = sealed(tmp_path, {**CASES[0]["message"], "summary": "Other words"})
    forged["envelope"] = {**forged["envelope"], "signed": other["envelope"]["signed"]}
    assert msgtrust.push_copy(tmp_path, forged) is None

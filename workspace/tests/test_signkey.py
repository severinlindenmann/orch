"""ORCH-1200: each workspace makes its own Ed25519 key pair at relay connect, shows its fingerprint, keeps
the private key only in the guarded orch home (never in any output) and registers the public key."""

import base64
import json
import os
import stat
from pathlib import Path

import pytest
from fakes import WS
from test_relay_client import PEER

from orch import relay, secretscan, signkey

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "vectors" / "signing-key-v1.json").read_text(
        encoding="utf-8"
    )
)


@pytest.fixture
def signkey_home(proj, monkeypatch):
    """A usable guarded orch home for the proj workspace (pairing rules: test_secret_store.py)."""
    from orch import home as orch_home
    from orch import winacl

    h = proj.parent / f"{proj.name}_signkey_home"
    h.mkdir(mode=0o700)
    winacl.allow_home(h)
    monkeypatch.setattr(orch_home, "guarded_home", lambda root: h)
    return h


def _connect(run, rel):
    return run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)


def _key_file(home):
    files = list(home.glob("keys/*/signing.key"))
    assert len(files) == 1, files
    return files[0]


def _forms(home) -> list[str]:
    """The private key in every text form it could leak in."""
    stored = _key_file(home).read_text().strip()
    seed = base64.urlsafe_b64decode(stored[len("ors_") :] + "=")
    return [stored, signkey.b64url(seed), base64.b64encode(seed).decode(), seed.hex()]


def _assert_nowhere(texts, forms):
    for t in texts:
        for f in forms:
            assert f not in t


# ---------------------------------------- shared vectors


@pytest.mark.parametrize("g", VECTORS["good"], ids=lambda g: g["name"])
def test_vectors_good(g):
    raw = signkey.parse_public(g["public_key"])
    assert signkey.key_id(raw) == g["key_id"]
    assert signkey.fingerprint(raw) == g["fingerprint"]


@pytest.mark.parametrize("b", VECTORS["bad"], ids=lambda b: b["name"])
def test_vectors_bad_refused(b):
    with pytest.raises(signkey.Refused):
        signkey.parse_public(b["public_key"])


def test_fingerprint_shape():
    fp = signkey.fingerprint(bytes(32))
    groups = fp.split(" ")
    assert len(groups) == 8 and all(len(g) == 4 for g in groups)
    assert not set(fp.replace(" ", "")) & set("ILOU")  # Crockford: no look-alikes


# ---------------------------------------- made at connect, registered, shown


def test_connect_makes_key_registers_and_shows_fingerprint(proj, run, rel, signkey_home):
    code, out, err = _connect(run, rel)
    assert code == 0, err
    f = _key_file(signkey_home)
    if os.name == "posix":
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert signkey.STORED_RE.fullmatch(f.read_text().strip())
    raw = signkey.public_key(proj)
    assert rel.sign_key == signkey.b64url(raw)  # the test relay stores the public key
    fp = signkey.fingerprint(raw)
    assert f"Fingerprint: {fp}" in out
    # shown again later, from this computer's own key
    for argv in (("relay", "key"), ("relay", "status"), ("relay", "whoami")):
        code, o, e = run(*argv)
        assert code == 0, e
        assert fp in o, argv
    code, o, _ = run("relay", "key", "--json")
    shown = json.loads(o)
    assert shown["fingerprint"] == fp and shown["state"] == "unchanged" and shown["made"] is False
    assert json.loads(run("relay", "whoami", "--json")[1])["fingerprint"] == fp


def test_private_key_never_in_output_workspace_or_relay(proj, run, rel, signkey_home):
    outs = list(_connect(run, rel)[1:])
    for argv in (
        ("relay", "key"),
        ("relay", "key", "--json"),
        ("relay", "status", "--json"),
        ("relay", "whoami", "--json"),
    ):
        outs += list(run(*argv)[1:])
    forms = _forms(signkey_home)
    _assert_nowhere(outs, forms)
    # never in a request to the relay
    _assert_nowhere([b.decode("utf-8", "replace") + json.dumps(h) for _, _, h, b in rel.calls], forms)
    # never in the workspace folder
    for p in proj.rglob("*"):
        if p.is_file() and not p.is_symlink():
            _assert_nowhere([p.read_bytes().decode("utf-8", "replace")], forms)


def test_key_made_once_and_kept(proj, run, rel, signkey_home):
    _connect(run, rel)
    first = _key_file(signkey_home).read_text()
    _connect(run, rel)
    assert _key_file(signkey_home).read_text() == first
    assert signkey.ensure(proj)[1] is False


def test_already_connected_workspace_gets_its_key_once(proj, run, rel, signkey_home, monkeypatch):
    # connected before signing keys existed: no key, nothing registered
    with monkeypatch.context() as m:
        m.setattr(signkey, "register", lambda root: (_ for _ in ()).throw(signkey.Refused("old orch")))
        _connect(run, rel)
    assert not list(signkey_home.glob("keys/*/signing.key")) and rel.sign_key is None
    code, out, err = run("relay", "outbox")  # a command without the once-step: still nothing
    assert rel.sign_key is None
    code, out, err = run("relay", "inbox")
    assert code == 0
    assert rel.sign_key == signkey.b64url(signkey.public_key(proj))
    assert "Signing key ready" in err
    puts = [c for c in rel.calls if c[0] == "PUT"]
    run("relay", "inbox")
    assert [c for c in rel.calls if c[0] == "PUT"] == puts  # once: no second registration


def test_relay_holding_another_key_is_said_plainly(proj, run, rel, signkey_home):
    rel.sign_key = "A" * 43
    code, out, err = _connect(run, rel)
    assert code == 0, err
    assert "already holds a different signing key" in out
    assert rel.sign_key == "A" * 43
    n = len(rel.calls)
    run("relay", "inbox")
    assert not [c for c in rel.calls[n:] if c[0] == "PUT"]  # settled: not retried on every command


def test_older_relay_without_the_route_still_connects(proj, run, rel, signkey_home):
    rel.routes = [r for r in rel.routes if r[1] != "/v1/me/signing-key"]
    code, out, err = _connect(run, rel)
    assert code == 0, err
    assert "cannot store it yet" in out
    assert _key_file(signkey_home).is_file()


def test_sign_bytes_verifies_with_the_public_key(proj, run, rel, signkey_home):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _connect(run, rel)
    sig = signkey.sign_bytes(proj, b"orch-sig-v1\x00msg\x00{}")
    Ed25519PublicKey.from_public_bytes(signkey.public_key(proj)).verify(sig, b"orch-sig-v1\x00msg\x00{}")


def test_loose_key_file_is_refused_not_used(proj, run, rel, signkey_home):
    if os.name != "posix":
        pytest.skip("POSIX rights")
    _connect(run, rel)
    f = _key_file(signkey_home)
    f.chmod(0o644)
    with pytest.raises(signkey.Refused, match="wrong rights"):
        signkey.public_key(proj)
    assert run("relay", "status")[0] == 0  # status still answers, just without a fingerprint


# ---------------------------------------- the secret scan covers it


def test_secret_scan_catches_the_private_key(proj, run, rel, signkey_home):
    _connect(run, rel)
    forms = _forms(signkey_home)
    # the stored form is caught by pattern anywhere, even without this workspace's keys
    assert any(x["kind"] == "orch-token" for x in secretscan.find(f"key: {forms[0]}"))
    # every text form of the seed is caught as this workspace's stored key
    for form in forms:
        kinds = {x["kind"] for x in secretscan.find(f"here it is {form} ok", proj)}
        assert kinds & {"stored-key", "orch-token", "secret-value", "api-token"}, form
    # and refused on the way out to the relay
    code, out, err = run("relay", "send", "ws_reports001", f"look {forms[3]}")
    assert code == 2 and not [m for m in rel.sent if forms[3] in json.dumps(m)]


def test_guard_failure_is_not_read_as_no_key(proj, run, rel, signkey_home, monkeypatch):
    from orch import home as orch_home

    _connect(run, rel)

    def refuse(root):
        raise orch_home.HomeRefused("does not pair")

    monkeypatch.setattr(orch_home, "guarded_home", refuse)
    with pytest.raises(signkey.Refused):
        signkey.needles(proj)  # the hider fails closed, never "nothing to hide"


def test_no_key_folder_yet_means_no_key(proj, signkey_home):
    assert signkey.public_key(proj) is None and signkey.needles(proj) == {}


# ---------------------------------------- the own public part and the secret scan (ORCH-6316)


SEED = 155  # its public part holds "-pk-" and enough characters after it: the scan reads it as an API key


@pytest.fixture
def odd_key(proj, signkey_home):
    """This workspace's pair, whose public part looks like an API key (about 1 in 36,000 workspaces)."""
    from orch import home as orch_home

    signkey.ensure(proj)
    stored = signkey.PREFIX + signkey.b64url(SEED.to_bytes(32, "big")) + "\n"
    orch_home._write_private(_key_file(signkey_home), stored)
    public = signkey.b64url(signkey.public_key(proj))
    assert secretscan.find(public, None)
    return public


@pytest.fixture
def key_needed(rel):
    """The relay takes no message of a workspace whose signing key it does not have (signgate.rs)."""
    at, (_, _, post) = next((n, r) for n, r in enumerate(rel.routes) if r[:2] == ("POST", "/v1/messages"))

    def checked(m, q, body):
        if rel.sign_key is None:
            words = "This workspace has no signing key at the relay yet."
            return 422, {"error": "unknown_key", "message": words}
        return post(m, q, body)

    rel.routes[at] = ("POST", "/v1/messages", checked)
    return rel


def _calls(rel, method, path):
    return [c for c in rel.calls if c[0] == method and c[1].split("?")[0] == path]


def test_an_own_public_part_that_looks_like_an_api_key_is_registered(proj, run, rel, odd_key):
    code, out, err = _connect(run, rel)
    assert code == 0, err
    assert rel.sign_key == odd_key and "Fingerprint: " in out


def test_only_the_own_public_part_passes_the_scan(proj, run, rel, odd_key, monkeypatch):
    _connect(run, rel)
    n = len(rel.calls)
    with pytest.raises(signkey.Refused):  # the same text anywhere else is still an API key
        relay._api(proj, "PUT", "/v1/me/web-app", {"off": odd_key})
    seed = SEED.to_bytes(32, "big")
    other = signkey.parse_public(VECTORS["good"][0]["public_key"])
    for raw in (seed, other):  # the private part, another workspace's public part
        monkeypatch.setattr(signkey, "ensure", lambda root, raw=raw: (raw, False))
        with pytest.raises(signkey.Refused, match="not this workspace's own public key"):
            signkey.register(proj)
    assert len(rel.calls) == n, "nothing left"


def test_a_send_registers_a_missing_key_and_goes_out(proj, run, rel, signkey_home, key_needed):
    _connect(run, rel)
    rel.sign_key = None  # the relay lost it, or it was never registered
    m = relay.send_text(proj, PEER, "Which plant?", None)
    assert m["sent"] is True and rel.sign_key == signkey.b64url(signkey.public_key(proj))
    assert [x["id"] for x in rel.sent] == [m["id"]], "once"


def test_a_send_says_why_the_key_is_not_registered_and_what_to_do(proj, run, rel, signkey_home, key_needed):
    _connect(run, rel)
    rel.sign_key = None
    at = next(n for n, r in enumerate(rel.routes) if r[1] == "/v1/me/signing-key")
    answers = [
        ((422, {"error": "invalid", "message": "Bad signing key."}), "Bad signing key.", "orch relay key"),
        ((409, {"error": "key_exists", "message": "x"}), "holds a different one", "Ask the relay admin"),
    ]
    for answer, why, step in answers:
        rel.routes[at] = ("PUT", "/v1/me/signing-key", lambda m, q, b, answer=answer: answer)
        n = len(_calls(rel, "POST", "/v1/messages"))
        with pytest.raises(signkey.Refused) as e:
            relay.send_text(proj, PEER, "Which plant?", None)
        assert why in str(e.value) and step in str(e.value)
        assert len(_calls(rel, "POST", "/v1/messages")) == n + 1, "no second try without a key"
    assert not relay.outbox_list(proj)


def test_a_send_waits_when_the_relay_goes_away_while_registering(proj, run, rel, signkey_home, key_needed):
    _connect(run, rel)
    rel.sign_key = None
    at = next(n for n, r in enumerate(rel.routes) if r[1] == "/v1/me/signing-key")
    put = rel.routes[at]
    rel.routes[at] = ("PUT", "/v1/me/signing-key", lambda m, q, b: (503, {"error": "busy", "message": "x"}))
    m = relay.send_text(proj, PEER, "Which plant?", None)
    assert m["sent"] is False and len(relay.outbox_list(proj)) == 1
    rel.routes[at] = put
    assert relay.resend_outbox(proj)["sent"] == [m["id"]]


def test_a_send_waits_and_says_so_when_the_key_store_is_busy(
    proj, run, rel, signkey_home, key_needed, monkeypatch
):
    _connect(run, rel)
    rel.sign_key = None

    def busy(root):
        raise signkey.Refused("The key store is busy. Try again.")

    with monkeypatch.context() as mp:
        mp.setattr(signkey, "ensure", busy)
        m = relay.send_text(proj, PEER, "Which plant?", None)
    assert m["sent"] is False and "The key store is busy" in m["problem"] and "orch relay key" in m["problem"]
    assert relay.resend_outbox(proj)["sent"] == [m["id"]]

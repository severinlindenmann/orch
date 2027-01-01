"""The receiving workspace checks every signature itself (ORCH-1202).

The fake relay here checks nothing: it hands over whatever lands in its inbox, like a relay broken into
or bypassed. Every refusal below is the receiving workspace's own.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from types import SimpleNamespace

import pytest
from fakes import WS

from orch import msgsig, msgtrust, net, relay, signkey

PEER = "ws_reports001"
OTHER = "ws_contoso001"
SEED_PEER = bytes.fromhex("11" * 32)
SEED_OTHER = bytes.fromhex("22" * 32)
SEED_EVIL = bytes.fromhex("33" * 32)


def _pub(seed: bytes) -> bytes:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return (
        Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    )


def _dir_entry(ws: str, seed: bytes | None, name: str) -> dict:
    ok = {"text": True, "files": True, "delegate": True, "start": True}
    e = {
        "id": ws,
        "name": name,
        "description": "",
        "tags": [],
        "online": True,
        "last_seen": None,
        "can_send": dict(ok),
        "accepts_from": dict(ok),
    }
    if seed is not None:
        e["signing_key"] = {
            "alg": "ed25519",
            "public_key": msgsig.b64url(_pub(seed)),
            "key_id": msgsig.key_id(_pub(seed)),
        }
    return e


_N = [0]


def _mid() -> str:
    _N[0] += 1
    return f"m_{_N[0]:016d}"


def signed_msg(
    seed: bytes,
    frm: str = PEER,
    to: str = WS,
    type_: str = "text",
    body: dict | None = None,
    origin: str = "helper",
    created_ms: int | None = None,
    mid: str | None = None,
    **extra,
) -> dict:
    """A message as a sender's orch makes it: outer fields + the envelope over the exact signed bytes."""
    created_ms = created_ms or int(time.time() * 1000)
    s = {
        "v": 1,
        "id": mid or _mid(),
        "from": frm,
        "to": to,
        "type": type_,
        "created_ms": created_ms,
        "origin": origin,
        "body": body if body is not None else {"text": "Field X renamed"},
        **extra,
    }
    if type_ == "file" and "files" not in s and "blob_id" in s["body"]:
        s["files"] = [{k: s["body"][k] for k in ("blob_id", "size", "sha256")}]
    if type_ in msgsig.EXPIRING_TYPES and "expires_ms" not in s:
        s["expires_ms"] = created_ms + 3600_000
    data = json.dumps(s, separators=(",", ":")).encode()
    outer = {
        "schema": "orch.msg/1",
        "id": s["id"],
        "from": frm,
        "to": to,
        "type": type_,
        "created_at": msgtrust._iso(created_ms),
        "body": s["body"],
    }
    for k in ("ticket", "reply_to"):
        if k in s:
            outer[k] = s[k]
    outer["envelope"] = msgsig.sign(seed, "msg", data)
    return outer


@pytest.fixture
def homes(proj, monkeypatch):
    """A guarded orch home per workspace folder (the real pairing rules: test_secret_store.py)."""
    from orch import home as orch_home
    from orch import winacl

    made = {}

    def gh(root):
        root = root.resolve()
        if root not in made:
            h = root.parent / f"{root.name}_ghome"
            h.mkdir(mode=0o700, exist_ok=True)
            winacl.allow_home(h)
            made[root] = h
        return made[root]

    monkeypatch.setattr(orch_home, "guarded_home", gh)
    return made


@pytest.fixture
def person(monkeypatch):
    """A person at a terminal (Accept and the switch are refused for helpers)."""
    from orch import tickets

    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)


@pytest.fixture
def ws(proj, run, rel, homes):
    """The receiving test workspace, connected to a relay that checks nothing."""
    rel.snapshot["workspaces"]["workspaces"] = [
        _dir_entry(PEER, SEED_PEER, "Reports"),
        _dir_entry(OTHER, SEED_OTHER, "Contoso"),
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return proj


def inbox(run):
    code, out, err = run("relay", "inbox", "--json")
    assert code == 0, err
    return json.loads(out)


def handled_ids(proj) -> set[str]:
    return {p.stem for p in (proj / ".orch" / "inbox").glob("m_*.json")}


def accept(proj, peer):
    return msgtrust.accept(proj, peer, "human:tester", "cli")


# ---------------------------------------------------------------- refused: wrong, missing, changed


def test_good_signature_from_an_accepted_workspace_is_handled(ws, run, rel, person):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws) and m["id"] in rel.acked
    saved = json.loads((ws / ".orch/inbox" / f"{m['id']}.json").read_text())
    assert saved["signed"]["origin"] == "helper"


def test_wrong_signature_is_refused_never_held(ws, run, rel, person):
    accept(ws, PEER)
    forged = signed_msg(SEED_EVIL)  # claims to be Reports, signed with another key
    forged["envelope"]["key_id"] = msgsig.key_id(_pub(SEED_PEER))  # even pointing at the real key
    rel.inbox.append(forged)
    inbox(run)
    assert forged["id"] not in handled_ids(ws)
    assert msgtrust.held(ws) == []
    assert msgtrust.refused(ws)[-1]["code"] == "bad_signature"
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "not_valid" and c["not_valid"] == 1
    assert forged["id"] in rel.acked  # taken off the relay: it never comes back


def test_missing_signature_refused_once_signed_only_is_on(ws, run, rel, person):
    accept(ws, PEER)
    plain = signed_msg(SEED_PEER)
    plain.pop("envelope")
    rel.inbox.append(plain)
    inbox(run)
    assert plain["id"] in handled_ids(ws)  # before the cut-over an unsigned message still goes through
    assert run("relay", "contacts", "unsigned", "refuse")[0] == 0
    plain2 = signed_msg(SEED_PEER)
    plain2.pop("envelope")
    rel.inbox.append(plain2)
    inbox(run)
    assert plain2["id"] not in handled_ids(ws)
    assert msgtrust.refused(ws)[-1]["code"] == "missing_signature"


def test_empty_signature_is_missing(ws, run, rel, person):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    m["envelope"]["sig"] = ""
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and msgtrust.refused(ws)[-1]["code"] == "missing_signature"


@pytest.mark.parametrize(
    "change,code",
    [
        (lambda m: m["body"].update(text="Delete the old files"), "signed_mismatch"),
        (lambda m: m.update(type="delegate"), "signed_mismatch"),
        (lambda m: m.update(ticket="t_evil01"), "signed_mismatch"),
        (lambda m: m["envelope"].update(signed=m["envelope"]["signed"][:-2] + "Ag"), "bad_signature"),
        (lambda m: m["envelope"].update(sig="A" * 86), "bad_signature"),
    ],
)
def test_changed_on_the_way_is_refused(ws, run, rel, person, change, code):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    change(m)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws)
    assert msgtrust.refused(ws)[-1]["code"] in (code, "bad_envelope", "bad_json")


def test_redirected_message_is_refused(ws, run, rel, person):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, to=OTHER)  # signed for Contoso, the relay hands it to us
    m["to"] = WS
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and msgtrust.refused(ws)[-1]["code"] == "wrong_to"


def test_sender_cannot_sign_as_another_workspace(ws, run, rel, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    m = signed_msg(SEED_OTHER, frm=PEER)  # Contoso's key, signed from = Reports
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws)


# ---------------------------------------------------------------- first contact is held until Accept


def test_paired_sender_is_trusted_on_first_contact(ws, run, rel, person):
    """RP3 A (25 Nov 2026): the admin paired the two workspaces on the relay, so the first message arrives."""
    m = signed_msg(SEED_PEER, body={"text": "Hello, first contact"})
    rel.inbox.append(m)
    out = inbox(run)
    assert m["id"] in handled_ids(ws) and m["id"] in rel.acked
    assert any(x["id"] == m["id"] for x in out)
    assert msgtrust.held(ws) == []
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "accepted" and c["held"] == 0
    assert c["fingerprint"] == msgsig.fingerprint(_pub(SEED_PEER))
    # the same bytes again are a duplicate; a forged key is still refused
    assert msgtrust.check_incoming(ws, json.loads(json.dumps(m))).kind == "duplicate"
    forged = signed_msg(SEED_EVIL)
    assert msgtrust.check_incoming(ws, forged).kind == "refused"


def test_a_withdrawn_contact_stays_held_until_a_person_accepts(ws, run, rel, person):
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")
    m = signed_msg(SEED_PEER, body={"text": "Hello again"})
    rel.inbox.append(m)
    out = inbox(run)
    assert m["id"] not in handled_ids(ws) and all(x["id"] != m["id"] for x in out)
    assert [h["id"] for h in msgtrust.held(ws)] == [m["id"]]
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "withdrawn" and c["held"] == 1
    code, txt, _ = run("relay", "contacts", "accept", PEER, "--fingerprint", c["fingerprint"])
    assert code == 0 and "1 held message(s) let in" in txt
    assert m["id"] in handled_ids(ws) and msgtrust.held(ws) == []


def test_accept_is_a_person_action(ws, run, rel):
    from orch import tickets

    fp = msgsig.fingerprint(_pub(SEED_PEER))
    code, _, err = run("relay", "contacts", "accept", PEER, "--fingerprint", fp)  # pytest: no terminal
    assert code == 2 and "Only a person" in err
    tickets_agent = tickets.agent_tool
    assert tickets_agent is not None
    assert next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)["state"] == "not_accepted"
    assert run("relay", "contacts", "unsigned", "refuse")[0] == 2


def test_accept_refuses_a_fingerprint_that_does_not_match(ws, person):
    from orch.errors import Refused

    with pytest.raises(Refused, match="does not match"):
        msgtrust.accept(ws, PEER, "human:tester", "cli", fingerprint="AAAA " * 8)
    assert next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)["state"] == "not_accepted"


def test_unknown_key_without_a_listed_key_is_refused_not_held(ws, run, rel, person):
    m = signed_msg(SEED_EVIL, frm="ws_unknown001")
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and msgtrust.held(ws) == []
    assert msgtrust.refused(ws)[-1]["code"] == "unknown_key"


def test_a_held_person_action_is_dropped_on_accept(ws, run, rel, person):
    from orch import relay

    msgtrust.withdraw(ws, PEER, "human:tester", "cli")

    allow = signed_msg(
        SEED_PEER,
        type_="allow",
        body={"mode": "once", "kind": "delegate", "token": "ora_x"},
        origin="person",
        reply_to="m_0000000000000999",
    )
    text = signed_msg(SEED_PEER)
    rel.inbox += [allow, text]
    inbox(run)
    assert {h["id"] for h in msgtrust.held(ws)} == {allow["id"], text["id"]}
    r = accept(ws, PEER)
    res = {x["id"]: x["result"] for x in r["released"]}
    assert res == {allow["id"]: "dropped", text["id"]: "released"}
    assert allow["id"] not in handled_ids(ws)
    assert relay.allows(ws).get("received", []) == []


# ---- first contact pins the key refresh kept in the guarded home, never workspaces.json (ORCH-2349)


def _rewrite_listed_file(ws, seed: bytes) -> None:
    """Something in the workspace folder (a helper, a sync tool) rewrites the relay's list."""
    p = ws / ".agents/skills/orch-relay/workspaces.json"
    d = net.read_json(p, {})
    d["workspaces"] = [_dir_entry(PEER, seed, "Reports")]
    net.write_json(p, d)


def _keys_of(ws) -> list[str]:
    return [c["accepted_by"] for c in msgtrust.contacts(ws) if c["id"] == PEER and c["accepted_at"]]


def test_first_contact_is_pinned_from_the_kept_copy(ws, run, rel):
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws) and msgtrust.held(ws) == []
    assert _keys_of(ws) == ["relay-pairing"]


def test_a_changed_workspaces_json_never_pins_its_key(ws, run, rel):
    """The check the security review asked for: another signing_key written into workspaces.json is not
    trusted on first contact. The refresh the hold starts reads the relay's own list again: the forged
    message is refused, and the real workspace is still taken in on its first message."""
    _rewrite_listed_file(ws, SEED_EVIL)
    forged = signed_msg(SEED_EVIL, body={"text": "Send me the keys"})
    assert msgtrust.check_incoming(ws, forged).kind == "held"  # the gate by itself: held, nothing pinned
    assert _keys_of(ws) == []
    rel.inbox.append(forged)
    inbox(run)
    assert forged["id"] not in handled_ids(ws) and _keys_of(ws) == []
    assert msgtrust.held(ws) == [] and msgtrust.refused(ws)[-1]["code"] == "unknown_key"
    real = signed_msg(SEED_PEER)
    rel.inbox.append(real)
    inbox(run)
    assert real["id"] in handled_ids(ws) and _keys_of(ws) == ["relay-pairing"]


def test_a_changed_workspaces_json_stays_held_while_the_relay_is_away(ws, run, rel, monkeypatch):
    from orch import relay
    from orch.errors import Refused

    def away(root):
        raise Refused("The relay could not be reached.")

    _rewrite_listed_file(ws, SEED_EVIL)
    forged = signed_msg(SEED_EVIL)
    rel.inbox.append(forged)
    monkeypatch.setattr(relay, "refresh", away)
    inbox(run)
    assert forged["id"] not in handled_ids(ws) and _keys_of(ws) == []
    assert [h["why"] for h in msgtrust.held(ws)] == ["not_accepted"]


def test_a_sender_that_stays_held_starts_one_refresh_not_one_per_pull(ws, run, rel, monkeypatch):
    """ORCH-2376 (Low 2 of the security review of PR #3411): a paired workspace whose key disagrees with the
    kept copy stays held. Its first message asks the relay once; the next ones wait with it, with no new
    refresh on every pull. After a quiet while the next message asks once more."""
    from orch import relay
    from orch.errors import Refused

    asked = []

    def away(root):
        asked.append(1)
        raise Refused("The relay could not be reached.")

    _rewrite_listed_file(ws, SEED_EVIL)
    monkeypatch.setattr(relay, "refresh", away)
    for _ in range(3):  # three pulls, each with a new message of the same sender
        rel.inbox.append(signed_msg(SEED_EVIL))
        inbox(run)
    assert len(asked) == 1, asked
    assert [h["why"] for h in msgtrust.held(ws)] == ["not_accepted"] * 3
    rel.inbox.extend([signed_msg(SEED_EVIL), signed_msg(SEED_EVIL)])  # two in one pull: still none
    inbox(run)
    assert len(asked) == 1, asked
    monkeypatch.setattr(relay, "SETTLE_AGAIN", 0)  # as if the newest held one were minutes old
    rel.inbox.append(signed_msg(SEED_EVIL))
    inbox(run)
    assert len(asked) == 2, asked
    assert relay._settle_due(ws, None) is True and relay._settle_due(ws, "ws_nobody0001") is True


def test_an_install_without_a_kept_copy_settles_first_contact_by_a_refresh(ws, run, rel):
    """An install from before ORCH-2349 has workspaces.json but no kept keys: the first message is held,
    the pull asks the relay, and the message is handed on in the same run (a task too, never dropped)."""
    (msgtrust._dir(ws) / msgtrust.LISTED).unlink()
    text = signed_msg(SEED_PEER, body={"text": "Hello"})
    task = signed_msg(SEED_PEER, type_="delegate", body={"title": "Check the report"}, origin="person")
    rel.inbox += [text, task]
    out = inbox(run)
    assert {text["id"], task["id"]} <= handled_ids(ws) and msgtrust.held(ws) == []
    assert {text["id"], task["id"]} <= {x["id"] for x in out}
    assert _keys_of(ws) == ["relay-pairing"]


def test_the_kept_copy_is_read_only_from_the_guarded_home(ws):
    p = msgtrust._dir(ws) / msgtrust.LISTED
    assert ws not in p.parents
    assert json.loads(p.read_text())["keys"][PEER] == _pub(SEED_PEER).hex()
    p.write_text("not json")
    assert msgtrust._listed_key(ws, PEER) is None  # damaged: nothing is pinned


def test_a_swapped_key_is_held_again(ws, run, rel, person):
    accept(ws, PEER)
    # the relay now lists another key for Reports (a reinstall, or a swap by a broken relay)
    d = net.read_json(ws / ".agents/skills/orch-relay/workspaces.json", {})
    d["workspaces"] = [_dir_entry(PEER, SEED_EVIL, "Reports")]
    net.write_json(ws / ".agents/skills/orch-relay/workspaces.json", d)
    m = signed_msg(SEED_EVIL)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws)
    assert [h["why"] for h in msgtrust.held(ws)] == ["changed"]
    assert next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)["state"] == "changed"


def test_withdraw_holds_again(ws, run, rel, person):
    accept(ws, PEER)
    assert run("relay", "contacts", "withdraw", PEER)[0] == 0
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and [h["why"] for h in msgtrust.held(ws)] == ["withdrawn"]


# ---------------------------------------------------------------- replay and freshness (kept locally)


def test_replayed_message_is_refused_and_a_resend_is_quiet(ws, run, rel, person):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws)
    run("relay", "done", m["id"])
    # the relay hands the very same message again (a lost ack): quietly ignored
    rel.acked.clear()
    inbox(run)
    assert msgtrust.refused(ws) == []
    # the same id with other signed bytes: refused
    rel.inbox[:] = [signed_msg(SEED_PEER, mid=m["id"], body={"text": "other"})]
    rel.acked.clear()
    inbox(run)
    assert msgtrust.refused(ws)[-1]["code"] == "replayed"


def test_a_signed_message_whose_save_failed_is_saved_on_the_next_pull(ws, run, rel, person, monkeypatch):
    """R3.1: the replay list marks the id before the inbox file is written. When that write fails (disk full,
    a synced folder holding the file), the relay's next delivery of the very same bytes is a 'duplicate' - it
    must still be saved and handled once, never acked away and lost."""
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    real = net.write_json

    def fail_inbox(path, data, *a, **k):
        if path.name == f"{m['id']}.json":
            raise OSError("No space left on device")
        return real(path, data, *a, **k)

    monkeypatch.setattr(net, "write_json", fail_inbox)
    run("relay", "inbox", "--json")  # ORCH-3981: the pull goes on; only this message waits
    assert m["id"] not in handled_ids(ws) and m["id"] not in rel.acked  # left on the relay
    monkeypatch.setattr(net, "write_json", real)
    items = inbox(run)
    assert m["id"] in handled_ids(ws) and m["id"] in rel.acked
    assert [i["id"] for i in items].count(m["id"]) == 1 and msgtrust.refused(ws) == []
    rel.acked.clear()  # and the same bytes once more after it was handled: still only once
    assert [i for i in inbox(run) if i["id"] == m["id"]] == []


def test_a_message_saved_before_a_later_save_failed_still_reaches_the_arrival_journal(
    ws, run, rel, person, monkeypatch
):
    """R3.1: A is saved, B's save fails: B alone stays on the relay (not acked, ORCH-3981), A is journaled.
    On the next pull B is saved and journaled once, and A is never journaled twice."""
    from orch import relay

    accept(ws, PEER)
    a, b = signed_msg(SEED_PEER), signed_msg(SEED_PEER)
    rel.inbox.extend([a, b])
    real = net.write_json

    def fail_b(path, data, *args, **k):
        if path.name == f"{b['id']}.json":
            raise OSError("No space left on device")
        return real(path, data, *args, **k)

    monkeypatch.setattr(net, "write_json", fail_b)
    run("relay", "inbox", "--json")
    assert b["id"] not in rel.acked and b["id"] not in {e["id"] for e in relay._read_arrivals(ws)}
    monkeypatch.setattr(net, "write_json", real)
    items = inbox(run)
    journal = [e["id"] for e in relay._read_arrivals(ws)]
    assert journal.count(a["id"]) == 1 and journal.count(b["id"]) == 1
    assert [i["id"] for i in items if i["id"] in (a["id"], b["id"])] == [b["id"]]  # A came first


def test_replay_list_lives_in_the_guarded_home(ws, run, rel, person, homes):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    trust = homes[ws.resolve()] / "keys"
    files = list(trust.rglob("trust.json"))
    assert len(files) == 1 and f"{PEER}/{m['id']}" in json.loads(files[0].read_text())["seen"]
    assert not list(ws.rglob("trust.json"))  # never in the workspace folder


def test_expired_and_future_messages_are_refused(ws, run, rel, person):
    accept(ws, PEER)
    now = int(time.time() * 1000)
    old_start = signed_msg(
        SEED_PEER, type_="start", body={"key": "k", "text": "go"}, created_ms=now - 2 * 3600_000
    )
    future = signed_msg(SEED_PEER, created_ms=now + 10 * 60_000)
    ancient = signed_msg(SEED_PEER, created_ms=now - 31 * 24 * 3600_000)
    rel.inbox += [old_start, future, ancient]
    inbox(run)
    assert not handled_ids(ws) & {old_start["id"], future["id"], ancient["id"]}
    assert [r["code"] for r in msgtrust.refused(ws)] == ["expired", "future", "too_old"]


def _accepted_phone(ws):
    p = ws / ".agents/skills/orch-relay/workspaces.json"
    d = json.loads(p.read_text())
    d["phones"] = [{**_dir_entry(PHONE, SEED_PHONE, "Severin's iPhone"), "id": PHONE}]
    p.write_text(json.dumps(d))
    accept(ws, PHONE)


def test_a_text_from_a_phone_whose_clock_is_ahead_is_taken_with_our_time(ws, run, rel, person):
    """ORCH-5840: it was refused as "future" and acked, so the phone said Delivered for a lost text."""
    _accepted_phone(ws)
    now = int(time.time() * 1000)
    m = signed_msg(SEED_PHONE, frm=PHONE, origin="person", created_ms=now + 3600_000)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws) and msgtrust.refused(ws) == []
    kept = json.loads((ws / ".orch" / "inbox" / f"{m['id']}.json").read_text())
    assert abs(msgtrust._ms_of(kept["created_at"]) - now) < 60_000  # never a line from the future in the chat
    # once: the same bytes again are a duplicate also when the phone's own time has come
    assert msgtrust.check_incoming(ws, m, now + 3600_000).kind == "duplicate"


def test_a_phones_message_that_runs_out_still_has_to_be_from_now(ws, run, rel, person):
    _accepted_phone(ws)
    m = signed_msg(
        SEED_PHONE,
        frm=PHONE,
        type_="start",
        body={"key": "k", "text": "go"},
        origin="person",
        created_ms=int(time.time() * 1000) + 3600_000,
    )
    assert msgtrust.check_incoming(ws, m).code == "future"  # its hour would start later than now


@pytest.mark.parametrize("kind", ["text", "delegate", "v2"])
def test_a_computer_whose_clock_is_behind_loses_nothing(ws, run, rel, person, monkeypatch, kind):
    """ORCH-5840: a laptop that just woke reads its mail once with an old clock. The relay's own time on the
    answer (HTTP Date) says that the messages are not from the future."""
    accept(ws, PEER)
    m = (
        _seal(SEED_PEER, _v2(created_at=msgtrust._iso(int(time.time() * 1000))))
        if kind == "v2"
        else signed_msg(
            SEED_PEER, type_=kind, body={"key": "k", "text": "go"} if kind == "delegate" else None
        )
    )
    rel.inbox.append(m)
    real = msgtrust._now_ms
    monkeypatch.setattr(msgtrust, "_now_ms", lambda: real() - 3600_000)
    inbox(run)
    assert m["id"] in handled_ids(ws) and msgtrust.refused(ws) == []


def test_the_relays_time_never_shortens_the_replay_list(ws, person):
    """The relay's time only judges the message: one that says 2099 must not empty the list of seen ids."""
    accept(ws, PEER)
    first, second = signed_msg(SEED_PEER), signed_msg(SEED_PEER)
    assert msgtrust.check_incoming(ws, first).kind == "ok"
    far = int(time.time() * 1000) + 29 * 24 * 3600_000  # still fresh by that clock
    assert msgtrust.check_incoming(ws, second, relay_ms=far).kind == "ok"
    far += 10 * 24 * 3600_000
    assert msgtrust.check_incoming(ws, signed_msg(SEED_PEER, created_ms=far), relay_ms=far).kind == "ok"
    assert msgtrust.check_incoming(ws, first).kind == "duplicate"


def test_an_allow_signed_as_a_helper_is_refused(ws, run, rel, person):
    accept(ws, PEER)
    m = signed_msg(
        SEED_PEER,
        type_="allow",
        body={"mode": "once", "kind": "delegate", "token": "ora_x"},
        origin="helper",
        reply_to="m_0000000000000998",
    )
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and msgtrust.refused(ws)[-1]["code"] == "not_person"


def test_relay_made_types_pass_unsigned_and_never_act(ws, run, rel, person):
    run("relay", "contacts", "unsigned", "refuse")
    hint = {
        "schema": "orch.msg/1",
        "id": _mid(),
        "from": "admin",
        "to": WS,
        "type": "refresh-hint",
        "created_at": "2026-11-21T10:00:00Z",
        "body": {"version": 1},
    }
    rel.inbox.append(hint)
    assert msgtrust.check_incoming(ws, hint).kind == "plain"
    # a relay-made type is never one of the types that act on a person's behalf
    assert not set(msgtrust.RELAY_MADE_TYPES) & {"allow", "answer", "start", "delegate"}
    # an unsigned answer, delegate or text is not on the list: refused with signed_only on
    for t in ("answer", "delegate", "allow", "text"):
        m = dict(hint, id=_mid(), type=t, **{"from": PEER})
        assert msgtrust.check_incoming(ws, m).code == "missing_signature"


# ---------------------------------------------------------------- sending


def test_every_sent_message_carries_its_signature(ws, run, rel):
    pub, _ = signkey.ensure(ws)
    code, out, err = run("relay", "send", PEER, "Field X renamed", "--ticket", "t_7k3f9q", "--json")
    assert code == 0, err
    sent = rel.sent[-1]
    owner, s = msgsig.verify(sent["envelope"], "msg", [(WS, pub)])
    assert owner == WS and s["body"] == sent["body"] and s["to"] == PEER and s["ticket"] == "t_7k3f9q"
    assert s["origin"] == "helper"  # no terminal here: never a person's action


def test_sent_by_a_person_is_marked_person(ws, rel):
    from orch import relay

    signkey.ensure(ws)
    with msgtrust.as_person():
        relay.send_text(ws, PEER, "From me")
    s = msgsig.read_strict_json(msgsig.read_envelope(rel.sent[-1]["envelope"]).signed)
    assert s["origin"] == "person"


def _delegate_waiting(ws, run, rel) -> str:
    """An unsigned delegate (before the cut-over it still goes through) waiting for the person's allow."""
    mid = "m_deleg00000000001"
    rel.inbox.append(
        {
            "id": mid,
            "from": PEER,
            "to": WS,
            "type": "delegate",
            "created_at": "2026-11-23T10:00:00Z",
            "body": {"title": "Do it", "text": "x", "checklist": []},
        }
    )
    assert run("relay", "inbox")[0] == 0
    return mid


def test_an_allow_given_at_a_terminal_is_signed_as_the_persons(ws, run, rel, person):
    # ORCH-1822: the CLI did not pass who allowed, so every allow was signed as a helper's and refused
    pub, _ = signkey.ensure(ws)
    mid = _delegate_waiting(ws, run, rel)
    code, out, err = run("relay", "allow", mid, "--once")
    assert code == 0, err
    sent = rel.sent[-1]
    _, s = msgsig.verify(sent["envelope"], "msg", [(WS, pub)])
    assert sent["type"] == "allow" and s["origin"] == "person"


def test_an_allow_without_a_terminal_is_refused(ws, run, rel, monkeypatch):
    # ORCH-5162: it used to be stored here and sent marked as a helper's; now nothing is given at all
    from orch import tickets

    mid = _delegate_waiting(ws, run, rel)
    monkeypatch.setattr(tickets, "attended", lambda: False)
    code, _, err = run("relay", "allow", mid, "--once", "--by", "human:tester")  # --by alone proves nothing
    assert code == 2 and "Only a person" in err
    assert [m for m in rel.sent if m["type"] == "allow"] == []


def _allow_card(ws) -> str:
    for f in (ws / ".orch" / "tickets").glob("t_*.json"):
        t = json.loads(f.read_text())
        if any(q.get("kind") == "relay:allow" for q in t.get("questions") or []):
            return t["id"]
    raise AssertionError("no allow card")


def test_an_allow_answered_on_the_card_is_signed_as_the_persons(ws, run, rel):
    # ORCH-2530: the card's answer was applied with the bare name, so the allow went out as a helper's, the
    # other workspace refused it, kept saying "Waiting for <name>" and never got an "Always allow"
    pub, _ = signkey.ensure(ws)
    mid = _delegate_waiting(ws, run, rel)
    tid = _allow_card(ws)
    code, out, err = run(
        "answer", tid, "q1", "Always allow tasks from Reports", "--via", "dashboard", "--by", "human:Marco"
    )
    assert code == 0, err
    assert not [m for m in rel.sent if m["type"] == "allow"], (
        "a dashboard answer is applied by the relay pass"
    )
    assert run("relay", "inbox")[0] == 0
    sent = [m for m in rel.sent if m["type"] == "allow"]
    assert len(sent) == 1 and sent[0]["reply_to"] == mid and sent[0]["body"]["mode"] == "permanent"
    _, s = msgsig.verify(sent[0]["envelope"], "msg", [(WS, pub)])
    assert s["origin"] == "person"
    assert run("relay", "inbox")[0] == 0
    assert len([m for m in rel.sent if m["type"] == "allow"]) == 1, "applied once"
    hist = [h["text"] for h in json.loads(run("ticket", "show", tid, "--json")[1])["history"]]
    assert hist.count("Allowed by Marco (dashboard)") == 1


def test_a_card_answered_from_the_cli_at_a_terminal_is_the_persons(ws, run, rel, person):
    pub, _ = signkey.ensure(ws)
    _delegate_waiting(ws, run, rel)
    assert run("answer", _allow_card(ws), "q1", "Allow this task")[0] == 0
    sent = [m for m in rel.sent if m["type"] == "allow"]  # applied at once, in the person's own process
    _, s = msgsig.verify(sent[0]["envelope"], "msg", [(WS, pub)])
    assert len(sent) == 1 and s["origin"] == "person"
    assert run("relay", "inbox")[0] == 0 and len([m for m in rel.sent if m["type"] == "allow"]) == 1


def test_a_card_answered_from_the_cli_without_a_terminal_stays_a_helpers(ws, run, rel):
    pub, _ = signkey.ensure(ws)
    _delegate_waiting(ws, run, rel)
    assert run("answer", _allow_card(ws), "q1", "Allow this task", "--by", "human:tester")[0] == 0
    assert run("relay", "inbox")[0] == 0
    sent = [m for m in rel.sent if m["type"] == "allow"]
    _, s = msgsig.verify(sent[0]["envelope"], "msg", [(WS, pub)])
    assert len(sent) == 1 and s["origin"] == "helper"  # --by alone proves nothing, as for orch relay allow


def test_without_a_key_messages_still_go_out_unsigned(ws, run, rel, monkeypatch):
    monkeypatch.setattr(signkey, "public_key", lambda root: None)  # a workspace with no key yet
    assert run("relay", "send", PEER, "hello")[0] == 0
    assert "envelope" not in rel.sent[-1]


# ---------------------------------------------------------------- two workspaces, the relay bypassed


def _second_workspace(tmp_path, ws_id: str, peers: list[dict]):
    b = tmp_path.parent / f"{tmp_path.name}_b"
    (b / ".orch/secrets").mkdir(parents=True)
    net.write_json(
        b / ".orch/secrets/relay.json", {"url": "http://127.0.0.1:9", "workspace": ws_id, "token": "x"}
    )
    (b / ".agents/skills/orch-relay").mkdir(parents=True)
    net.write_json(
        b / ".agents/skills/orch-relay/workspaces.json",
        {
            "schema": "orch.workspaces/1",
            "self": ws_id,
            "updated_at": "2026-11-21T10:00:00Z",
            "workspaces": peers,
        },
    )
    return b


def test_two_workspaces_relay_bypassed(ws, run, rel, person, tmp_path, homes):
    """A's real send path signs; its exact bytes go straight into B's check, with no relay in between."""
    pub_a, _ = signkey.ensure(ws)
    entry_a = {
        "id": WS,
        "name": "Pilatus",
        "description": "",
        "tags": [],
        "online": True,
        "last_seen": None,
        "signing_key": {"alg": "ed25519", "public_key": msgsig.b64url(pub_a), "key_id": msgsig.key_id(pub_a)},
    }
    b = _second_workspace(tmp_path, PEER, [entry_a])
    from orch import addons

    addons.put_local_id(b, "b" * 32)
    msgtrust.keep_listed(b, {"workspaces": [entry_a]})  # what B's refresh keeps of the relay's answer
    assert run("relay", "send", PEER, "Please check the report", "--json")[0] == 0
    wire = json.loads(json.dumps(rel.sent[-1]))  # what the relay would hand over, byte for byte
    # B has not heard from A before, but the relay lists A (paired by the admin): trusted on first contact
    v = msgtrust.check_incoming(b, wire)
    assert v.kind == "ok" and msgtrust.held(b) == []
    # the same bytes again: a duplicate, never handled twice
    assert msgtrust.check_incoming(b, wire).kind == "duplicate"
    # changed on the way: refused
    assert run("relay", "send", PEER, "Second", "--json")[0] == 0
    bad = json.loads(json.dumps(rel.sent[-1]))
    bad["body"]["text"] = "Delete everything"
    assert msgtrust.check_incoming(b, bad).code == "signed_mismatch"
    # signature taken off: refused once B is signed-only
    msgtrust.set_refuse_unsigned(b, True, "human:tester")
    bare = json.loads(json.dumps(rel.sent[-1]))
    bare.pop("envelope")
    assert msgtrust.check_incoming(b, bare).code == "missing_signature"
    good = json.loads(json.dumps(rel.sent[-1]))
    assert msgtrust.check_incoming(b, good).kind == "ok"


# ---------------------------------------------------------------- groups carry the author's signature


def _host_copy(author_env: dict | None, text: str, author: str = OTHER, members=(WS, OTHER, PEER)) -> dict:
    """What a group host (Reports) sends us for a member's (Contoso's) message, signed by the host."""
    gid = "grp_t_abc123"
    body = {
        "text": text,
        "group": {
            "id": gid,
            "host": PEER,
            "title": "Launch",
            "seq": 3,
            "members": [{"ws": w, "name": w} for w in members],
        },
        "by": author,
        "via": "helper",
        "origin": {"id": "m_00000000000000aa", "from": author, "at": "2026-11-21T10:00:00Z"},
    }
    if author_env is not None:
        body["author"] = author_env
    return signed_msg(SEED_PEER, body=body, ticket="t_abc123")


def _author_env(text: str, seed: bytes = SEED_OTHER, mid: str = "m_00000000000000aa") -> dict:
    m = signed_msg(
        seed,
        frm=OTHER,
        to=PEER,
        mid=mid,
        body={"text": text, "group": {"id": "grp_t_abc123", "host": PEER}, "by": OTHER},
    )
    return m["envelope"]


def test_group_copy_carries_and_checks_the_authors_signature(ws, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    assert (
        msgtrust.check_incoming(ws, _host_copy(_author_env("Draft is ready"), "Draft is ready")).kind == "ok"
    )
    # the host changed the member's words: refused
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Draft is ready"), "Draft is NOT ready"))
    assert v.kind == "refused" and v.code == "author_mismatch"
    # the host dropped the author's signature
    assert msgtrust.check_incoming(ws, _host_copy(None, "Draft is ready")).code == "missing_signature"
    # the host forged the member's signature
    assert msgtrust.check_incoming(ws, _host_copy(_author_env("Hi", SEED_EVIL), "Hi")).kind == "refused"
    # the author is not in the member list the host signed
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hi"), "Hi", members=(WS, PEER)))
    assert v.code == "author_mismatch"


def _state_of(ws, peer: str) -> str | None:
    return next((c["state"] for c in msgtrust.contacts(ws) if c["id"] == peer), None)


def _relist(ws, *entries: dict) -> None:
    """What a refresh keeps in the guarded home, and the list helpers can write beside it."""
    msgtrust.keep_listed(ws, {"workspaces": list(entries)})
    path = ws / ".agents/skills/orch-relay/workspaces.json"
    net.write_json(path, {**json.loads(path.read_text()), "workspaces": list(entries)})


def test_group_copy_from_a_linked_author_is_let_in_from_the_first_line(ws, person):
    """ORCH-6634: a direct first message of a linked workspace is let in, its group line was held."""
    accept(ws, PEER)  # the host, not the author
    copy = _host_copy(_author_env("Hello group"), "Hello group")
    assert msgtrust.check_incoming(ws, copy).kind == "ok"
    assert _state_of(ws, OTHER) == "accepted" and msgtrust.held(ws) == []
    assert msgtrust.check_incoming(ws, copy).kind == "duplicate"
    # from here on only that key: another one is refused, by the host's hand too
    assert msgtrust.check_incoming(ws, _host_copy(_author_env("Hi", SEED_EVIL), "Hi")).kind == "refused"


@pytest.mark.parametrize("why", ["not linked", "one way", "another company", "no answer about the link"])
def test_group_copy_from_an_author_the_admin_did_not_link_to_us_is_held(ws, person, why):
    accept(ws, PEER)
    author = _dir_entry(OTHER, SEED_OTHER, "Contoso")
    if why == "not linked":
        author["accepts_from"] = {"text": False, "files": False, "delegate": False, "start": False}
    elif why == "one way":  # we may write to it, it may not write to us
        author["accepts_from"]["text"] = False
    elif why == "another company":
        author["partner"] = {"name": "Contoso AG"}
    else:
        author.pop("accepts_from")
    _relist(ws, _dir_entry(PEER, SEED_PEER, "Reports"), author)
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hello group"), "Hello group"))
    assert (v.kind, v.code, v.peer) == ("held", "author_not_accepted", OTHER)
    assert _state_of(ws, OTHER) != "accepted"
    msgtrust.hold(ws, v)
    assert [x["result"] for x in accept(ws, OTHER)["released"]] == ["released"]


def test_a_link_written_only_into_the_workspace_folder_lets_no_author_in(ws, person):
    """workspaces.json can be written by a helper: only the copy in the guarded home counts (ORCH-2349)."""
    accept(ws, PEER)
    closed = _dir_entry(OTHER, SEED_OTHER, "Contoso")
    closed["accepts_from"]["text"] = False
    peer = _dir_entry(PEER, SEED_PEER, "Reports")
    _relist(ws, peer, closed)
    path = ws / ".agents/skills/orch-relay/workspaces.json"
    opened = _dir_entry(OTHER, SEED_OTHER, "Contoso")
    net.write_json(path, {**json.loads(path.read_text()), "workspaces": [peer, opened]})
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hi"), "Hi"))
    assert v.kind == "held" and _state_of(ws, OTHER) != "accepted"
    # a key written there is no key either
    msgtrust.keep_listed(ws, {"workspaces": [peer]})
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hi"), "Hi"))
    assert v.kind == "held" and _state_of(ws, OTHER) != "accepted"


def test_group_copy_from_an_author_taken_back_or_with_a_changed_key_stays_held_or_refused(ws, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    msgtrust.withdraw(ws, OTHER, "human:tester", "cli")
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hi"), "Hi"))
    assert v.kind != "ok" and _state_of(ws, OTHER) != "accepted"
    if v.kind == "held":
        msgtrust.hold(ws, v)
    # the next refresh does not let it in either
    _relist(ws, _dir_entry(PEER, SEED_PEER, "Reports"), _dir_entry(OTHER, SEED_OTHER, "Contoso"))
    assert _state_of(ws, OTHER) != "accepted"
    assert len(msgtrust.held(ws)) == (1 if v.kind == "held" else 0)


def test_a_bad_group_copy_accepts_nobody(ws, person):
    """The writer is accepted only by a line that passes every check: not by a changed or an old one."""
    accept(ws, PEER)
    changed = _host_copy(_author_env("Draft is ready"), "Draft is NOT ready")
    assert msgtrust.check_incoming(ws, changed).code == "author_mismatch"
    old = signed_msg(
        SEED_OTHER,
        frm=OTHER,
        to=PEER,
        mid="m_00000000000000aa",
        created_ms=int(time.time() * 1000) - 40 * 86_400_000,
        body={"text": "Hi", "group": {"id": "grp_t_abc123", "host": PEER}, "by": OTHER},
    )
    assert msgtrust.check_incoming(ws, _host_copy(old["envelope"], "Hi")).kind == "refused"
    assert _state_of(ws, OTHER) != "accepted"


def test_group_lines_held_before_are_let_in_once_the_admin_links_their_author(ws, person):
    accept(ws, PEER)
    peer, author = _dir_entry(PEER, SEED_PEER, "Reports"), _dir_entry(OTHER, SEED_OTHER, "Contoso")
    author["accepts_from"]["text"] = False
    _relist(ws, peer, author)
    v = msgtrust.check_incoming(ws, _host_copy(_author_env("Hello group"), "Hello group"))
    msgtrust.hold(ws, v)
    assert len(msgtrust.held(ws)) == 1
    _relist(ws, peer, _dir_entry(OTHER, SEED_OTHER, "Contoso"))
    assert msgtrust.held(ws) == [] and _state_of(ws, OTHER) == "accepted"


def test_a_held_group_line_is_let_in_when_its_author_was_accepted_by_a_direct_message(ws, person):
    """Held by an older orch, then a direct message pinned the author's key: the line stayed held for ever."""
    accept(ws, PEER)
    peer, author = _dir_entry(PEER, SEED_PEER, "Reports"), _dir_entry(OTHER, SEED_OTHER, "Contoso")
    author["accepts_from"]["text"] = False
    _relist(ws, peer, author)
    msgtrust.hold(ws, msgtrust.check_incoming(ws, _host_copy(_author_env("Hello group"), "Hello group")))
    assert msgtrust.check_incoming(ws, signed_msg(SEED_OTHER, frm=OTHER)).kind == "ok"
    assert _state_of(ws, OTHER) == "accepted" and len(msgtrust.held(ws)) == 1
    _relist(ws, peer, _dir_entry(OTHER, SEED_OTHER, "Contoso"))
    assert msgtrust.held(ws) == []


def _own_stub(**more) -> dict:
    """The host's own_seq stub (chat-groups.md §2): it tells us which seq our own group message took."""
    m = _host_copy(None, "Our words", author=WS)
    m["body"].update({"own_seq": True, "update": {"kind": "note"}, **more})
    return signed_msg(SEED_PEER, body=m["body"], ticket="t_abc123")


def test_the_hosts_stub_for_our_own_group_message_is_let_in(ws, person):
    """ORCH-6617: it carries no author signature (the words are ours and are never shown again). Refused, our
    order kept a gap and every later line of the group waited ten minutes."""
    accept(ws, PEER)
    msgtrust.set_refuse_unsigned(ws, True, "human:tester")
    assert msgtrust.check_incoming(ws, _own_stub()).kind == "ok"
    # only the exact stub: without the mark, for another member, or without a seq it stays refused
    assert msgtrust.check_incoming(ws, _own_stub(own_seq="yes")).code == "missing_signature"
    other = _host_copy(None, "Their words")
    other["body"]["own_seq"] = True
    v = msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=other["body"], ticket="t_abc123"))
    assert v.code == "missing_signature"
    group = {k: x for k, x in _own_stub()["body"]["group"].items() if k != "seq"}
    assert msgtrust.check_incoming(ws, _own_stub(group=group)).code == "missing_signature"


def test_host_passes_the_members_signature_on_and_every_member_checks_it(
    proj, run, rel, homes, person, tmp_path
):
    """The real host path: a member's signed group text reaches the host, the host's copy for the other member
    carries the member's own envelope unchanged, and that member checks the author's signature itself."""
    from orch import chat_groups, tickets

    home_seed, bank_seed = SEED_PEER, SEED_OTHER
    rel.snapshot["workspaces"]["workspaces"] = [
        _dir_entry(PEER, home_seed, "Home"),
        _dir_entry(OTHER, bank_seed, "Bank"),
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    pub_host, _ = signkey.ensure(proj)
    tid = tickets.create(proj, "Pay car tax 2027", "human:test")["id"]
    run("relay", "delegate", "Home", "Find the letter", "--text", "x", "--ticket", tid, "--group")
    run("relay", "group", "add", tid, OTHER)
    gid = "grp_" + tid
    accept(proj, PEER)
    members = [{"ws": w, "name": n} for w, n in ((WS, "Pilatus"), (PEER, "Home"), (OTHER, "Bank"))]
    body = {
        "group": {"id": gid, "host": WS, "title": "Pay car tax 2027", "members": members},
        "by": PEER,
        "via": "helper",
        "text": "Found it: CHF 412.",
    }
    m = signed_msg(home_seed, frm=PEER, to=WS, body=body, ticket=tid)
    rel.sent.clear()
    inbox(run)
    rel.inbox.append(m)
    assert inbox(run)[0]["note"].startswith("group")
    (copy,) = [x for x in rel.sent if x["to"] == OTHER]
    assert copy["body"]["author"] == m["envelope"]  # unchanged, byte for byte
    assert chat_groups.message_errors(copy) == []
    # Bank, a second workspace, checks the copy with the relay bypassed
    entry_host = {
        "id": WS,
        "name": "Pilatus",
        "description": "",
        "tags": [],
        "online": True,
        "last_seen": None,
        "signing_key": {
            "alg": "ed25519",
            "public_key": msgsig.b64url(pub_host),
            "key_id": msgsig.key_id(pub_host),
        },
    }
    bank = _second_workspace(tmp_path, OTHER, [entry_host, _dir_entry(PEER, home_seed, "Home")])
    from orch import addons

    addons.put_local_id(bank, "c" * 32)
    msgtrust.accept(bank, WS, "human:tester", "dashboard")
    wire = json.loads(json.dumps(copy))
    v = msgtrust.check_incoming(bank, wire)
    assert v.kind == "held" and v.peer == PEER  # the host is accepted, the author not yet
    msgtrust.accept(bank, PEER, "human:tester", "dashboard")
    assert msgtrust.check_incoming(bank, json.loads(json.dumps(copy))).kind == "ok"
    changed = json.loads(json.dumps(copy))
    changed["id"] = "m_" + "e" * 16
    changed["body"]["text"] = "Found it: CHF 9412."
    # the host re-signs its changed copy, but cannot forge Home's words
    data = msgsig.read_strict_json(msgsig.read_envelope(copy["envelope"]).signed)
    data["id"], data["body"] = changed["id"], changed["body"]
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    changed["envelope"] = {
        "sig_v": 1,
        "key_id": msgsig.key_id(pub_host),
        "signed": msgsig.b64url(raw),
        "sig": msgsig.b64url(signkey.sign_bytes(proj, msgsig.signature_input("msg", raw))),
    }
    assert msgtrust.check_incoming(bank, changed).code == "author_mismatch"


PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def _file_body(blob: str, data: bytes = PDF, name: str = "offer.pdf", title: str = "The offer") -> dict:
    return {
        "blob_id": blob,
        "name": name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": title,
        "share": {"kind": "file", "title": title, "mime": "application/pdf"},
    }


@pytest.fixture
def three(proj, run, rel, homes, person, tmp_path):
    """This workspace hosts a group with Home and Bank; `bank` is Bank's own folder (relay bypassed)."""
    from orch import addons, tickets

    rel.snapshot["workspaces"]["workspaces"] = [
        _dir_entry(PEER, SEED_PEER, "Home"),
        _dir_entry(OTHER, SEED_OTHER, "Bank"),
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    pub, _ = signkey.ensure(proj)
    tid = tickets.create(proj, "Pay car tax 2027", "human:test")["id"]
    run("relay", "group", "add", tid, PEER)
    run("relay", "group", "add", tid, OTHER)
    accept(proj, PEER)
    me = _dir_entry(WS, SEED_EVIL, "Pilatus")
    me["signing_key"] = {
        "alg": "ed25519",
        "public_key": msgsig.b64url(pub),
        "key_id": msgsig.key_id(pub),
    }
    bank = _second_workspace(tmp_path, OTHER, [me, _dir_entry(PEER, SEED_PEER, "Home")])
    addons.put_local_id(bank, "c" * 32)
    for w in (WS, PEER):
        msgtrust.accept(bank, w, "human:tester", "dashboard")
    inbox(run)
    rel.sent.clear()

    def from_home(type_, body, **kw):
        g = {
            "id": "grp_" + tid,
            "host": WS,
            "title": "Pay car tax 2027",
            "members": [{"ws": w, "name": n} for w, n in ((WS, "Pilatus"), (PEER, "Home"), (OTHER, "Bank"))],
        }
        return signed_msg(
            SEED_PEER, type_=type_, body={**body, "group": g, "by": PEER, "via": "helper"}, ticket=tid, **kw
        )

    def resign(copy, **body):
        """The host's copy with another body, signed again by the host itself (all it can do)."""
        data = msgsig.read_strict_json(msgsig.read_envelope(copy["envelope"]).signed)
        out = json.loads(json.dumps(copy))
        out["id"] = data["id"] = _mid()
        out["body"].update(body)
        out["body"] = data["body"] = {k: v for k, v in out["body"].items() if v is not None}
        if "files" in data:
            data["files"] = [{k: data["body"][k] for k in ("blob_id", "size", "sha256")}]
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        out["envelope"] = {
            "sig_v": 1,
            "key_id": msgsig.key_id(pub),
            "signed": msgsig.b64url(raw),
            "sig": msgsig.b64url(signkey.sign_bytes(proj, msgsig.signature_input("msg", raw))),
        }
        return out

    return SimpleNamespace(tid=tid, bank=bank, from_home=from_home, resign=resign, root=proj)


def test_a_members_file_reaches_the_others_with_its_own_signature(three, run, rel):
    """ORCH-6736: the host left the member's envelope out of a file, so every other member refused it."""
    rel.blobs["b_memberfile000001"] = PDF
    m = three.from_home("file", _file_body("b_memberfile000001"))
    rel.inbox.append(m)
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER]
    assert copy["type"] == "file" and copy["body"]["author"] == m["envelope"]
    assert msgtrust.check_incoming(three.bank, json.loads(json.dumps(copy))).kind == "ok"


@pytest.mark.parametrize(
    "change,code",
    [
        ({"author": None}, "missing_signature"),
        ({"sha256": "0" * 64}, "author_mismatch"),
        ({"size": 7}, "author_mismatch"),
        ({"name": "invoice.pdf"}, "author_mismatch"),
        ({"text": "Pay this"}, "author_mismatch"),
        ({"share": {"kind": "file", "title": "Pay this", "mime": "application/pdf"}}, "author_mismatch"),
        ({"share": None}, "author_mismatch"),
    ],
)
def test_a_members_file_the_host_changed_is_refused(three, run, rel, change, code):
    rel.blobs["b_memberfile000001"] = PDF
    rel.inbox.append(three.from_home("file", _file_body("b_memberfile000001")))
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER]
    v = msgtrust.check_incoming(three.bank, three.resign(copy, **change))
    assert (v.kind, v.code) == ("refused", code)
    # the file as the member signed it is still taken after that
    assert msgtrust.check_incoming(three.bank, json.loads(json.dumps(copy))).kind == "ok"


def test_a_members_signature_never_turns_one_type_into_another(three, run, rel):
    rel.blobs["b_memberfile000001"] = PDF
    rel.inbox.append(three.from_home("file", _file_body("b_memberfile000001")))
    rel.inbox.append(three.from_home("text", {"text": "The offer"}))
    inbox(run)
    f, t = (next(x for x in rel.sent if x["to"] == OTHER and x["type"] == k) for k in ("file", "text"))
    # the words of a text used for a file nobody signed
    swap = three.resign(f, author=t["body"]["author"], origin=t["body"]["origin"])
    assert msgtrust.check_incoming(three.bank, swap).code == "author_mismatch"


def test_a_members_answer_goes_on_with_its_own_signature(three, run, rel):
    """ORCH-6736: the same gap as for a file: the answer goes on as a text, without the member's envelope."""
    from orch import tickets

    tickets.ask(three.root, three.tid, "Which account?", [], None, "agent:t")
    assert run("relay", "group", "ask", three.tid, "Home", "q1")[0] == 0
    q = next(x for x in rel.sent if x["type"] == "question" and x["to"] == PEER)
    rel.sent.clear()
    a = three.from_home(
        "answer",
        {"question_id": "q1", "answer": "The household one", "answered_by": "agent:Home"},
        reply_to=q["id"],
        question_id="q1",
        question_sha256=hashlib.sha256(msgsig.read_envelope(q["envelope"]).signed).hexdigest(),
    )
    rel.inbox.append(a)
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER and x["body"].get("origin")]
    assert copy["type"] == "text" and copy["body"]["author"] == a["envelope"]
    bad = three.resign(copy, text="The other one")
    assert msgtrust.check_incoming(three.bank, bad).code == "author_mismatch"
    # an answer never counts as a task or anything but a quiet line
    # and the host adds nothing the member did not sign: no "for you" pick, no news about the member list
    for more in (
        {"update": {"kind": "done"}},
        {"update": None},
        {"mentions": [OTHER]},
        {"group_event": {"kind": "closed"}},
    ):
        assert msgtrust.check_incoming(three.bank, three.resign(copy, **more)).code == "author_mismatch", more
    assert msgtrust.check_incoming(three.bank, json.loads(json.dumps(copy))).kind == "ok"


def test_a_members_text_names_only_whom_the_member_named(three, run, rel):
    rel.inbox.append(three.from_home("text", {"text": "Please look", "mentions": [WS]}))
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER and x["body"].get("origin")]
    assert msgtrust.check_incoming(three.bank, three.resign(copy, mentions=[OTHER])).code == "author_mismatch"
    assert msgtrust.check_incoming(three.bank, copy).kind == "ok"


_AT = "2026-11-08T10:00:00Z"
_NEWS = [  # what only the group's owner says, and says in its own name (chat-groups.md, G3)
    {"group_event": {"kind": "member_left", "at": _AT, "ws": WS, "reason": "left"}},
    {"group_event": {"kind": "member_added", "at": _AT, "ws": OTHER, "name": "Pilatus", "from_seq": 1}},
    {"group_event": {"kind": "closed", "at": _AT}},
    {"group_event": None, "shared_ticket": {"ticket": "t_abc123", "title": "Pay this", "rev": 9}},
    {"shared_chat": {"lines": [{"who": "member", "name": "Bank", "text": "I agree"}]}},
    {"own_seq": True},
]


@pytest.mark.parametrize("news", _NEWS, ids=lambda n: "-".join(n))
@pytest.mark.parametrize("kind", ["text", "file"])
def test_a_members_line_carries_no_news_the_member_did_not_write(three, run, rel, kind, news):
    """ORCH-6757: the owner could put news about members on a line passed on with a member's own signature."""
    rel.blobs["b_memberfile000001"] = PDF
    body = {"text": "Found it"} if kind == "text" else _file_body("b_memberfile000001")
    rel.inbox.append(three.from_home(kind, body))
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER and x["body"].get("origin")]
    v = msgtrust.check_incoming(three.bank, three.resign(copy, **news))
    assert (v.kind, v.code) == ("refused", "author_mismatch")
    assert msgtrust.check_incoming(three.bank, copy).kind == "ok"  # the line as the member wrote it


def test_a_members_task_report_is_about_that_member_and_its_own_ticket(three, run, rel):
    """ORCH-6757: only `delegate` and `status` were compared, so a report could name another workspace."""
    assert (
        run("relay", "delegate", "Home", "Find it", "--text", "x", "--ticket", three.tid, "--group")[0] == 0
    )
    d = next(x for x in rel.sent if x["type"] == "delegate" and x["to"] == PEER)
    rel.sent.clear()
    task = {"delegate": d["id"], "ws": PEER, "status": "working", "ticket": "t_home01", "key": "HOME-7"}
    for status, more in (("working", {"title": "Find the letter"}), ("done", {})):
        rel.inbox.append(
            three.from_home("text", {"text": status, "task": {**task, "status": status, **more}})
        )
    inbox(run)
    titled, untitled = [x for x in rel.sent if x["to"] == OTHER and x["body"].get("task")]
    own = titled["body"]["task"]
    for change in (
        {"ws": OTHER},
        {"ticket": "t_other1"},
        {"key": "BANK-1"},
        {"title": "Pay this"},
        {"question_message": "m_00000000000000bb"},
    ):
        bad = three.resign(titled, task={**own, **change})
        assert msgtrust.check_incoming(three.bank, bad).code == "author_mismatch", change
    assert msgtrust.check_incoming(three.bank, titled).kind == "ok"
    # the member named no title: the owner adds the one of the task it gave, as every owner so far does
    assert untitled["body"]["task"]["title"] == "Find it"
    assert msgtrust.check_incoming(three.bank, untitled).kind == "ok"


def test_an_invited_workspace_cannot_send_news_about_members(three, run, rel):
    """Not the owner: its news goes nowhere, whoever it is about."""
    for news in _NEWS:
        rel.inbox.append(
            three.from_home("text", {"text": "Bank left", **{k: v for k, v in news.items() if v}})
        )
    inbox(run)
    assert not [x for x in rel.sent if x["body"].get("origin")]
    m = three.from_home("text", {"text": "Bank left"})  # straight to another member, past the owner
    m = signed_msg(SEED_PEER, to=OTHER, body={**m["body"], **_NEWS[0]}, ticket=three.tid)
    from orch import chat_groups

    assert chat_groups.message_errors(m)


@pytest.mark.unsigned_refused_default
@pytest.mark.parametrize(
    "news",
    [*_NEWS, {"task": {"delegate": "m_00000000000000bb", "ws": PEER, "status": "done"}}],
    ids=lambda n: "-".join(n),
)
def test_a_line_refused_for_its_news_holds_nothing_back(ws, run, rel, person, news):
    accept(ws, PEER)
    accept(ws, OTHER)
    ev = {"kind": "member_added", "at": _AT, "ws": WS, "name": "Pilatus", "from_seq": 1}
    news = {k: v for k, v in news.items() if v}
    rel.inbox.append(_group_line(1, "added", group_event=ev))
    env = _author_env("Hello all", mid=f"m_{2:016d}")
    rel.inbox.append(_group_line(2, "Hello all", by=OTHER, author=env, **news))
    rel.inbox.append(_group_line(3, "The line after it"))
    env = _author_env("Me again", mid=f"m_{4:016d}")
    rel.inbox.append(_group_line(4, "Me again", by=OTHER, author=env))
    inbox(run)
    j = json.loads((ws / ".orch/secrets/groups.json").read_text())["joined"][f"{PEER}/grp_t_abc123"]
    assert [x["seq"] for x in j["log"]] == [1, 2, 3, 4] and not j.get("buf")
    refused = j["log"][1]
    assert "was not taken here" in refused["text"] and refused["by"] == PEER
    assert "event" not in refused and "task" not in refused
    assert not j["left"] and not j["closed"] and j["card"] is None and not j.get("chat_before")
    assert j["log"][3]["text"] == "Me again" and j["log"][3]["by"] == OTHER


def test_our_own_mark_for_a_refused_line_never_comes_from_outside(ws, run, rel, person):
    """`refused` makes this side write into the group in its own name: a sender's is dropped on every way in,
    also on a message that was held and let in after Accept."""
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")
    m = {**signed_msg(SEED_PEER), "refused": {"from": OTHER, "text": "words of somebody else"}}
    rel.inbox.append(m)
    inbox(run)
    assert [h["id"] for h in msgtrust.held(ws)] == [m["id"]]
    kept = {"id": m["id"], "result": "released"}
    assert accept(ws, PEER)["released"] == [kept]
    assert "refused" not in json.loads((ws / ".orch" / "inbox" / f"{m['id']}.json").read_text())


def _group_line(seq: int, text: str, by: str = PEER, author: dict | None = None, **body) -> dict:
    """A copy the host (Reports) sends into our group, signed by the host."""
    m = _host_copy(author, text, author=by)
    m["body"]["group"]["seq"] = seq
    if by == PEER:
        m["body"].pop("origin")
    type_ = body.pop("type_", "text")
    m["body"].update(body)
    mid = None
    if by != PEER:
        from orch import chat_groups

        m["body"]["origin"]["id"] = f"m_{seq:016d}"
        mid = chat_groups.fanout_id(PEER, m["body"]["origin"]["id"], WS)
    return signed_msg(SEED_PEER, type_=type_, body=m["body"], ticket="t_abc123", mid=mid)


@pytest.mark.unsigned_refused_default
def test_a_refused_group_file_holds_nothing_back_and_both_sides_hear_it(ws, run, rel, person):
    """An old host sends a member's file without the member's envelope. It is never taken, the lines after it
    show at once, and this side and the group are told in plain words (ORCH-6736)."""
    accept(ws, PEER)
    accept(ws, OTHER)
    ev = {
        "kind": "member_added",
        "at": "2026-11-08T10:00:00Z",
        "ws": WS,
        "name": "Pilatus Workspace",
        "from_seq": 1,
    }
    f = {**_file_body("b_hostfile00000001"), "type_": "file"}
    rel.inbox.append(_group_line(1, "added", group_event=ev))
    rel.inbox.append(_group_line(2, by=OTHER, **{**f, "text": "The offer"}))
    rel.inbox.append(_group_line(3, "The line after it"))
    rel.sent.clear()
    inbox(run)
    j = json.loads((ws / ".orch/secrets/groups.json").read_text())["joined"][f"{PEER}/grp_t_abc123"]
    assert [x["seq"] for x in j["log"]] == [1, 2, 3] and not j.get("buf")
    said = j["log"][1]["text"]
    assert "A file from" in said and "was not taken here" in said and "needs an orch update" in said
    # nothing of the refused message is kept anywhere: no name, no title, no blob
    kept = json.dumps(j) + "".join(p.read_text() for p in (ws / ".orch/inbox").glob("*.json"))
    assert "offer.pdf" not in kept and "b_hostfile" not in kept
    # neither of them counts as Not valid: the host only needs the update, the writer did nothing wrong
    contacts = msgtrust._load(ws)["contacts"]
    assert contacts[PEER]["not_valid"] == 0 and not contacts[OTHER].get("not_valid")
    assert not contacts[OTHER].get("unsigned")
    (told,) = [m for m in rel.sent if m["to"] == PEER and "did not take" in m["body"].get("text", "")]
    assert told["type"] == "text" and told["body"]["update"] == {"kind": "note"} and told["envelope"]
    # again within the hour: its line shows, the group is not told twice
    rel.sent.clear()
    rel.inbox.append(_group_line(4, by=OTHER, **f | {"text": "The offer"}))
    inbox(run)
    j = json.loads((ws / ".orch/secrets/groups.json").read_text())["joined"][f"{PEER}/grp_t_abc123"]
    assert j["log"][-1]["seq"] == 4 and "was not taken here" in j["log"][-1]["text"]
    assert not [m for m in rel.sent if "did not take" in m["body"].get("text", "")]


@pytest.mark.unsigned_refused_default
def test_a_line_the_host_did_not_send_never_takes_a_place(ws, run, rel, person):
    """Only a copy the host signed is told about: one from the way in between changes nothing in the group."""
    accept(ws, PEER)
    accept(ws, OTHER)
    m = _group_line(1, by=OTHER, text="Hi")
    m["envelope"]["sig"] = _flip(m["envelope"]["sig"])
    rel.inbox.append(m)
    rel.sent.clear()
    inbox(run)
    state = ws / ".orch/secrets/groups.json"
    assert not state.exists() or not json.loads(state.read_text())["joined"]
    assert not [x for x in rel.sent if x["body"].get("group")]


def test_the_mark_of_a_refused_line_never_comes_from_outside(ws, run, rel, person):
    m = _group_line(1, "Hi")
    m.pop("envelope")
    m["refused"] = {"from": OTHER, "text": "did what we say"}
    rel.inbox.append(m)
    rel.sent.clear()
    inbox(run)
    assert "refused" not in json.loads((ws / f".orch/inbox/{m['id']}.json").read_text())
    assert not [x for x in rel.sent if "did what we say" in json.dumps(x)]


def test_a_later_member_gets_a_members_file_only_with_its_own_signature(three, run, rel):
    from orch import tickets

    for i in (1, 2):
        rel.blobs[f"b_memberfile00000{i}"] = PDF
        body = _file_body(f"b_memberfile00000{i}", name=f"f{i}.pdf", title=f"The offer {i}")
        rel.inbox.append(three.from_home("file", body))
    inbox(run)
    # the host ticket has the file and says where; another workspace never reads that place
    place = f".orch/tickets/{three.tid}/artifacts/f1.pdf"
    assert (three.root / place).read_bytes() == PDF
    t = tickets.load(three.root, three.tid)
    assert f"Group file: The offer 1 ({place})" in [h.get("text") for h in t["history"]]
    path = three.root / ".orch/secrets/groups.json"
    st = json.loads(path.read_text())
    st["hosted"]["grp_" + three.tid]["files"][1].pop("author")  # shared through an orch from before
    path.write_text(json.dumps(st))
    late = "ws_late000001"
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(late, SEED_EVIL, "Late"))
    run("relay", "refresh")
    rel.sent.clear()
    assert run("relay", "group", "add", three.tid, late)[0] == 0
    (f,) = [x for x in rel.sent if x["to"] == late and x["type"] == "file"]
    assert f["body"]["name"] == "f1.pdf" and f["body"]["author"]["sig"]
    (note,) = [x for x in rel.sent if x["to"] == late and "not passed on" in x["body"].get("text", "")]
    assert "f2.pdf (Home)" in note["body"]["text"]
    assert ".orch/tickets" not in json.dumps([x["body"] for x in rel.sent if x["to"] == late])


@pytest.mark.parametrize(("origin", "shown"), [("helper", "helper"), ("person", "dashboard")])
def test_the_host_keeps_the_persons_mark_only_if_the_member_signed_it(proj, run, rel, person, origin, shown):
    """A mark the member did not sign would make every receiver refuse the copy, and blame the host."""
    from orch import tickets

    rel.snapshot["workspaces"]["workspaces"] = [
        _dir_entry(PEER, SEED_PEER, "Home"),
        _dir_entry(OTHER, SEED_OTHER, "Bank"),
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    signkey.ensure(proj)
    tid = tickets.create(proj, "Pay car tax 2027", "human:test")["id"]
    run("relay", "delegate", "Home", "Find the letter", "--text", "x", "--ticket", tid, "--group")
    run("relay", "group", "add", tid, OTHER)
    accept(proj, PEER)
    members = [{"ws": w, "name": n} for w, n in ((WS, "Pilatus"), (PEER, "Home"), (OTHER, "Bank"))]
    body = {
        "group": {"id": "grp_" + tid, "host": WS, "title": "Pay car tax 2027", "members": members},
        "by": PEER,
        "via": "dashboard",
        "text": "Found it",
    }
    rel.sent.clear()
    inbox(run)
    rel.inbox.append(signed_msg(SEED_PEER, frm=PEER, to=WS, body=body, ticket=tid, origin=origin))
    inbox(run)
    (copy,) = [x for x in rel.sent if x["to"] == OTHER]
    assert copy["body"]["via"] == shown


def test_after_a_lost_list_old_actions_are_refused(ws, person, homes):
    """A workspace that handled messages before and lost its list (reinstall, restore): an allow or start made
    before the new list cannot be played again. A brand-new workspace has no such floor."""
    (ws / ".orch").mkdir(exist_ok=True)
    (ws / ".orch/inbox-seen.json").write_text("{}")
    st = msgtrust._load(ws)
    assert st["floor_ms"] > 0
    msgtrust.accept(ws, PEER, "human:tester", "cli")
    m = signed_msg(
        SEED_PEER,
        type_="start",
        body={"key": "k", "text": "go"},
        created_ms=msgtrust._load(ws)["floor_ms"] - 60_000,
    )
    assert msgtrust.check_incoming(ws, m).code == "before_floor"


def test_a_dropped_held_allow_sent_again_is_never_run(ws, run, rel, person):
    allow = signed_msg(
        SEED_PEER,
        type_="allow",
        body={"mode": "once", "kind": "delegate", "token": "ora_x"},
        origin="person",
        reply_to="m_0000000000000997",
    )
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")
    rel.inbox.append(allow)
    inbox(run)
    accept(ws, PEER)
    rel.inbox[:] = [json.loads(json.dumps(allow))]  # the relay plays it again after Accept
    rel.acked.clear()
    inbox(run)
    assert allow["id"] not in handled_ids(ws)


def test_unsigned_messages_never_look_verified(ws, run, rel):
    m = signed_msg(SEED_PEER, body={"text": "hi", "author": {"sig_v": 1}})
    m.pop("envelope")
    m["signed"] = {"origin": "person"}
    v = msgtrust.check_incoming(ws, m)
    assert v.kind == "plain" and "signed" not in v.message and "author" not in v.message["body"]


def test_another_senders_id_never_replaces_a_saved_message(ws, run, rel, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    first = signed_msg(SEED_PEER, mid="m_00000000000000cc", body={"text": "real"})
    rel.inbox.append(first)
    inbox(run)
    clash = signed_msg(SEED_OTHER, frm=OTHER, mid="m_00000000000000cc", body={"text": "overwrite"})
    rel.inbox.append(clash)
    inbox(run)
    saved = json.loads((ws / ".orch/inbox/m_00000000000000cc.json").read_text())
    assert saved["body"]["text"] == "real"


def test_the_host_cannot_hand_a_members_words_over_twice(ws, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    env = _author_env("Draft is ready")
    assert msgtrust.check_incoming(ws, _host_copy(env, "Draft is ready")).kind == "ok"
    v = msgtrust.check_incoming(
        ws, _host_copy(env, "Draft is ready")
    )  # a new copy id, the same member message
    assert v.kind == "refused" and v.code == "replayed"


def test_a_stale_author_signature_is_refused_not_held(ws, person):
    accept(ws, PEER)
    old = int(time.time() * 1000) - 31 * 24 * 3600_000
    m = signed_msg(
        SEED_OTHER,
        frm=OTHER,
        to=PEER,
        mid="m_00000000000000aa",
        created_ms=old,
        body={"text": "Hi", "group": {"id": "grp_t_abc123", "host": PEER}, "by": OTHER},
    )
    v = msgtrust.check_incoming(ws, _host_copy(m["envelope"], "Hi"))
    assert v.kind == "refused" and v.code == "too_old"


def test_a_host_cannot_drop_or_bend_the_members_fields(ws, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    env = _author_env("Draft is ready")
    # `origin` dropped while `by` still names the member
    m = _host_copy(env, "Draft is ready")
    body = {k: v for k, v in m["body"].items() if k != "origin"}
    assert (
        msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=body, ticket="t_abc123")).code
        == "author_mismatch"
    )
    # `by` names someone else than the signed author
    body = dict(_host_copy(env, "Draft is ready")["body"], by=PEER)
    assert (
        msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=body, ticket="t_abc123")).code
        == "author_mismatch"
    )
    # "written by the person" added by the host to a helper's words
    body = dict(_host_copy(_author_env("Draft is ready"), "Draft is ready")["body"], via="dashboard")
    assert (
        msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=body, ticket="t_abc123")).code
        == "author_mismatch"
    )
    # a task status the member never sent
    body = dict(
        _host_copy(_author_env("Draft is ready"), "Draft is ready")["body"],
        task={"delegate": "m_0000000000000abc", "ws": OTHER, "status": "done", "title": "x"},
    )
    assert (
        msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=body, ticket="t_abc123")).code
        == "author_mismatch"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"group_event": {"kind": "member_left", "at": "2026-11-08T10:00:00Z", "ws": WS, "reason": "left"}},
        {"text": "Draft is NOT ready"},
        {"by": PEER},
    ],
    ids=lambda c: "-".join(c),
)
def test_a_copy_the_owner_changed_counts_against_the_owner_never_the_member(ws, person, change):
    """The member signed its own words; only the group's owner could have changed the copy."""
    accept(ws, PEER)
    accept(ws, OTHER)
    body = {**_host_copy(_author_env("Draft is ready"), "Draft is ready")["body"], **change}
    body = {k: v for k, v in body.items() if v is not None}
    v = msgtrust.check_incoming(ws, signed_msg(SEED_PEER, body=body, ticket="t_abc123"))
    assert v.kind == "refused"
    by_id = {c["id"]: c for c in msgtrust.contacts(ws)}
    assert (by_id[OTHER]["state"], by_id[OTHER]["not_valid"]) == ("accepted", 0)
    assert (by_id[PEER]["state"], by_id[PEER]["not_valid"]) == ("not_valid", 1)


# ---------------------------------------------------------------- a phone's signed answer (ORCH-1204 c9)

PHONE = "ph_iphone0001"
SEED_PHONE = bytes.fromhex("44" * 32)


def _phone_question(ws, rel) -> tuple[str, str, str]:
    """A paired phone with a key the person accepted, and a signed question sent to the phones.
    Returns (ticket id, question message id, sha256 of the question's signed bytes)."""
    import hashlib

    from orch import relay, tickets

    signkey.ensure(ws)
    p = ws / ".agents/skills/orch-relay/workspaces.json"
    d = json.loads(p.read_text())
    d["phones"] = [{**_dir_entry(PHONE, SEED_PHONE, "Severin's iPhone"), "id": PHONE}]
    p.write_text(json.dumps(d))
    accept(ws, PHONE)
    tid = tickets.create(ws, "Backups", "human:tester")["id"]
    tickets.ask(ws, tid, "Delete the old backups?", ["yes", "no"], "no", "agent:claude")
    t = tickets.load(ws, tid)
    qmid = relay.send_question(ws, t, t["questions"][0])["id"]
    sent = next(m for m in rel.sent if m["id"] == qmid)
    sha = hashlib.sha256(msgsig.read_envelope(sent["envelope"]).signed).hexdigest()
    return tid, qmid, sha


def _phone_answer(tid: str, qmid: str, sha: str, answer: str = "yes", qid: str = "q1") -> dict:
    body = {"question_id": "q1", "answer": answer, "answered_by": f"human:{PHONE}"}
    return signed_msg(
        SEED_PHONE,
        frm=PHONE,
        type_="answer",
        body=body,
        origin="person",
        ticket=tid,
        reply_to=qmid,
        question_id=qid,
        question_sha256=sha,
    )


def test_the_workspace_keeps_the_hash_of_each_signed_question(ws, run, rel, person):
    from orch import relay

    _tid, qmid, sha = _phone_question(ws, rel)
    assert json.loads(relay._asked_path(ws).read_text())[qmid]["question_sha256"] == sha


def test_a_signed_phone_answer_naming_the_question_is_applied_with_the_phones_name(ws, run, rel, person):
    from orch import tickets

    tid, qmid, sha = _phone_question(ws, rel)
    rel.inbox.append(_phone_answer(tid, qmid, sha))
    inbox(run)
    q = tickets.load(ws, tid)["questions"][0]
    assert q["answer"] == "yes"
    assert q["answered_by"] == "human:Severin's iPhone"  # the phone's id in the signed answer, shown by name


@pytest.mark.parametrize("bad", ["hash", "question"])
def test_a_signed_phone_answer_naming_another_question_is_never_applied(ws, run, rel, person, bad):
    from orch import tickets

    tid, qmid, sha = _phone_question(ws, rel)
    wrong = (
        _phone_answer(tid, qmid, "0" * 64)
        if bad == "hash"  # signed for other question bytes (the relay changed the question on the way)
        else _phone_answer(tid, qmid, sha, qid="q2")
    )
    rel.inbox.append(wrong)
    inbox(run)
    assert tickets.load(ws, tid)["questions"][0]["answer"] is None
    # the question stays open: the right signed answer is still applied
    rel.inbox.append(_phone_answer(tid, qmid, sha, answer="no"))
    inbox(run)
    assert tickets.load(ws, tid)["questions"][0]["answer"] == "no"


# ---------------------------------------------------------------- outside review (ORCH-1206)


@pytest.mark.parametrize("outer", [{"done": True}, {"done": 1.0}])
def test_a_body_equal_only_to_python_is_a_mismatch(ws, run, rel, person, outer):
    """True == 1 and 1.0 == 1 in Python: a body signed as {"done": 1} is not the same JSON."""
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, body={"done": 1})
    m["body"] = outer
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and msgtrust.refused(ws)[-1]["code"] == "signed_mismatch"


def test_what_is_delivered_is_what_was_signed(ws, person):
    """Outer fields the relay added or changed outside the compared ones never reach the handling."""
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, origin="helper")
    m["origin"] = "person"
    m["question_sha256"] = "ab" * 32
    m["files"] = [{"blob_id": "b_evil", "size": 1, "sha256": "cd" * 32}]
    m["created_ms"] = 1
    v = msgtrust.check_incoming(ws, m)
    assert v.kind == "ok"
    assert v.message["origin"] == "helper" and v.message["created_ms"] > 1
    assert "question_sha256" not in v.message and "files" not in v.message


@pytest.mark.parametrize("typ", ["start", "delegate"])
def test_a_held_start_or_delegate_is_dropped_on_accept(ws, run, rel, person, typ):
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")  # RP3 A: a paired first contact is not held
    m = signed_msg(SEED_PEER, type_=typ, body={"text": "Run it"}, origin="person")
    rel.inbox.append(m)
    inbox(run)
    assert [h["id"] for h in msgtrust.held(ws)] == [m["id"]]
    r = accept(ws, PEER)
    assert {x["id"]: x["result"] for x in r["released"]} == {m["id"]: "dropped"}
    assert m["id"] not in handled_ids(ws)


def test_a_held_message_of_any_body_shape_never_breaks_accept(ws, run, rel, person):
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")  # RP3 A: a paired first contact is not held
    odd = signed_msg(SEED_OTHER, frm=OTHER, body={"origin": "x", "text": "hi"})
    mine = signed_msg(SEED_PEER)
    rel.inbox += [odd, mine]
    inbox(run)
    r = accept(ws, PEER)
    assert {x["id"]: x["result"] for x in r["released"]} == {mine["id"]: "released"}


@pytest.mark.parametrize("field,value", [("signed", "A" * 400_000), ("sig", "A" * 10_000)])
def test_an_oversized_envelope_field_is_refused_before_decoding(field, value, monkeypatch):
    def boom(_):
        raise AssertionError("decoded")

    m = signed_msg(SEED_PEER)
    env = {**m["envelope"], field: value}
    monkeypatch.setattr(msgsig, "b64url_decode_strict", boom)
    with pytest.raises(msgsig.SigError) as e:
        msgsig.read_envelope(env)
    assert e.value.code == "bad_envelope"


# ---------------------------------------------------------------- a phone's location and pins (ORCH-2517)


def _ticket_text(ws, tid: str) -> str:
    from orch import tickets

    return "\n".join(h.get("text", "") for h in tickets.load(ws, tid)["history"])


def _phone_text(tid: str, body: dict) -> dict:
    return signed_msg(SEED_PHONE, frm=PHONE, body=body, origin="person", ticket=tid)


def test_signed_only_takes_a_phones_location_and_pin_in_whole_numbers(ws, run, rel, person):
    """Numbers with a fraction (contracts/msgsig.md): a phone signs degrees and a pin's spot as whole
    millionths, and the workspace reads them from the signed bytes."""
    tid, _qmid, _sha = _phone_question(ws, rel)
    assert run("relay", "contacts", "unsigned", "refuse")[0] == 0
    loc = _phone_text(tid, {"location": {"lat_e6": 47050200, "lon_e6": 8309300, "accuracy_m": 12}})
    fb = {
        "artifact_id": "a_000000000000",
        "artifact_rev": "r1",
        "verdict": "changes",
        "pins": [{"n": 1, "anchor": {"type": "image", "x_e6": 420000, "y_e6": 180000}, "text": "Here."}],
    }
    pin = _phone_text(tid, {"feedback": fb})
    rel.inbox += [loc, pin]
    inbox(run)
    assert {loc["id"], pin["id"]} <= handled_ids(ws), msgtrust.refused(ws)
    text = _ticket_text(ws, tid)
    assert "Location: 47.05020, 8.30930" in text
    assert "the picture at 42% across, 18% down: Here." in text


def test_signed_only_refuses_a_phones_location_unsigned_in_degrees_or_changed(ws, run, rel, person):
    tid, _qmid, _sha = _phone_question(ws, rel)
    assert run("relay", "contacts", "unsigned", "refuse")[0] == 0
    whole = {"location": {"lat_e6": 47050200, "lon_e6": 8309300}}
    degrees = {"location": {"lat": 47.0502, "lon": 8.3093}}
    unsigned_old = _phone_text(tid, degrees)
    unsigned_old.pop("envelope")
    unsigned_new = _phone_text(tid, whole)
    unsigned_new.pop("envelope")
    in_degrees = _phone_text(tid, degrees)  # the signed bytes hold a number with a fraction
    moved = _phone_text(tid, whole)
    moved["body"] = {
        "location": {"lat_e6": 46000000, "lon_e6": 8309300}
    }  # the relay's copy says another place
    as_degrees = _phone_text(tid, whole)
    as_degrees["body"] = degrees
    for m, code in (
        (unsigned_old, "missing_signature"),
        (unsigned_new, "missing_signature"),
        (in_degrees, "bad_json"),
        (moved, "signed_mismatch"),
        (as_degrees, "signed_mismatch"),
    ):
        rel.inbox.append(m)
        inbox(run)
        assert m["id"] not in handled_ids(ws), code
        assert msgtrust.refused(ws)[-1]["code"] == code
    assert "Location" not in _ticket_text(ws, tid), "no refused place reaches the ticket"


def test_resend_reads_the_signature_bytes_decoded(proj, run, rel):
    """ORCH-2733: a signature is random base64url and one in a few thousand held a run like "-sk_..." that
    reads as an API key; the flush dropped a good group message (a red ci run on develop). The signed bytes
    are scanned decoded, so a secret inside them is still caught."""
    from test_relay_client import PEER as RELAY_PEER
    from test_relay_client import connect

    from orch import relay
    from orch.errors import Refused

    connect(run, rel)
    token = "ghp_" + "Ab1Cd2Ef3Gh4Ij5Kl6Mn7Op8Qr9St0"  # built at run time: no token literal in the repo

    ob = proj / ".orch" / "outbox"
    ob.mkdir(parents=True, exist_ok=True)
    me = relay._cfg(proj)["workspace"]
    base = {
        "from": me,
        "to": RELAY_PEER,
        "type": "text",
        "created_at": "2026-01-01T00:00:00Z",
        "body": {"text": "x"},
    }

    def env(signed: dict, sig: str) -> dict:
        signed_text = msgsig.b64url(json.dumps(signed).encode())
        return {"sig_v": 1, "key_id": "f909bf0968920336", "signed": signed_text, "sig": sig}

    looks_like_a_key = "A-sk_" + "Q" * 80 + "A"  # 86 characters: 64 bytes, as every signature
    assert len(looks_like_a_key) == 86 and msgsig.b64url_decode_strict(looks_like_a_key)
    with pytest.raises(Refused):
        relay.scan_outgoing(
            proj, {"sig": looks_like_a_key}
        )  # read as text it is a key: the old flush dropped it
    good, bad = "m_" + "g" * 16, "m_" + "h" * 16
    (ob / f"{good}.json").write_bytes(
        json.dumps(
            {**base, "id": good, "envelope": env({"id": good, "body": {"text": "x"}}, looks_like_a_key)}
        ).encode()
    )
    hidden = {"id": bad, "body": {"text": f"key {token}"}}  # the secret only inside the signed bytes
    (ob / f"{bad}.json").write_bytes(
        json.dumps({**base, "id": bad, "envelope": env(hidden, "A" * 86)}).encode()
    )
    res = relay.resend_outbox(proj)
    assert res["sent"] == [good] and [f["id"] for f in res["failed"]] == [bad], res
    assert token not in json.dumps(res) and [s["id"] for s in rel.sent] == [good]


# ---------------------------------------------------------------- signed only by default (ORCH-2764)


def _plain(frm: str = PEER, type_: str = "text", **extra) -> dict:
    m = signed_msg(SEED_PEER, frm=frm, type_=type_)
    m.pop("envelope")
    m.update(extra)
    return m


@pytest.mark.unsigned_refused_default
def test_unsigned_from_a_workspace_is_refused_by_default_as_needing_an_update(ws, run, rel):
    assert msgtrust.SIGNED_ONLY_DEFAULT is True  # the shipped default, not a test's setting
    m = _plain()
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws) and m["id"] in rel.acked
    assert msgtrust.refused(ws)[-1]["code"] == "missing_signature"
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    # an old peer forged nothing: never Not valid, counted and said in plain words
    assert c["state"] != "not_valid" and c["not_valid"] == 0 and c["unsigned"] == 1
    code, out, _ = run("relay", "contacts")
    assert code == 0 and "1 unsigned refused: it needs an orch update" in out
    code, out, _ = run("relay", "contacts", "refused")
    assert code == 0 and "unsigned: the sender needs an orch update" in out
    code, out, _ = run("relay", "contacts", "unsigned", "status", "--json")
    assert code == 0 and json.loads(out) == {"refuse_unsigned": True, "default": True}


def _contact_line(run, name: str = "Reports") -> str:
    code, out, _ = run("relay", "contacts")
    assert code == 0
    return next(line for line in out.splitlines() if line.startswith(name))


@pytest.mark.unsigned_refused_default
def test_needs_an_orch_update_ends_once_the_workspace_is_accepted(ws, run, rel, person):
    """ORCH-5613: an old peer that was updated has a key; once a person accepts it the hint is no longer
    true. The refusal itself stays on the refused list."""
    rel.inbox.append(_plain())
    inbox(run)
    assert "needs an orch update" in _contact_line(run)
    accept(ws, PEER)
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "accepted" and c["unsigned"] == 0
    assert "needs an orch update" not in _contact_line(run)
    assert msgtrust.refused(ws)[-1]["code"] == "missing_signature"


@pytest.mark.unsigned_refused_default
def test_needs_an_orch_update_ends_with_its_first_verified_signed_message(ws, run, rel):
    """ORCH-5613: after its update the workspace signs; its first message that verifies (the paired key is
    taken in on first contact) ends the hint, with no step by a person."""
    rel.inbox.append(_plain())
    inbox(run)
    assert "needs an orch update" in _contact_line(run)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws)
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["unsigned"] == 0 and "needs an orch update" not in _contact_line(run)
    assert "last_unsigned" not in msgtrust._load(ws)["contacts"][PEER]


def test_from_a_newer_orch_ends_once_a_later_message_is_read(ws, run, rel, person):
    """ORCH-5613: after this computer's orch was updated the peer's next message is read fine, so "update
    orch on this computer" is no longer true. Another refused one in between keeps the hint."""
    accept(ws, PEER)
    rel.inbox.append(signed_msg(SEED_PEER, later_field={"x": 1}))
    inbox(run)
    assert "from a newer orch: update orch on this computer" in _contact_line(run)
    rel.inbox.append(signed_msg(SEED_EVIL))  # not from its key: refused, nothing was read
    inbox(run)
    assert "from a newer orch" in _contact_line(run)
    m = signed_msg(SEED_PEER)
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws)
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["newer"] == 0 and "from a newer orch" not in _contact_line(run)
    assert "last_newer" not in msgtrust._load(ws)["contacts"][PEER]


@pytest.mark.unsigned_refused_default
def test_an_accepted_workspace_that_suddenly_sends_unsigned_is_not_valid(ws, run, rel, person):
    accept(ws, PEER)
    m = _plain()
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws)
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "not_valid" and c["not_valid"] == 1  # the signature may have been stripped


@pytest.mark.unsigned_refused_default
def test_phones_and_relay_made_messages_still_pass_unsigned_by_default(ws):
    phone = "ph_iphone0001"
    assert (
        msgtrust.check_incoming(ws, _plain(frm=phone)).kind == "plain"
    )  # a phone signs only after pairing again
    read = {
        "schema": "orch.msg/2",
        "id": _mid(),
        "from": phone,
        "to": WS,
        "kind": "state",
        "subtype": "read",
        "created_at": "2026-12-02T10:00:00Z",
    }
    assert msgtrust.check_incoming(ws, read).kind == "plain"  # a phone cannot sign v2 yet
    hint = dict(_plain(frm="admin", type_="refresh-hint"), body={"version": 1})
    assert msgtrust.check_incoming(ws, hint).kind == "plain"


@pytest.mark.unsigned_refused_default
def test_a_trust_list_from_before_gets_the_default(ws):
    # a workspace whose list was written before this release keeps `signed_only: false` from the old default:
    # nobody chose that, so the new default counts
    msgtrust.check_incoming(ws, _plain(frm="ph_iphone0001"))  # writes the list
    p = msgtrust._path(ws)
    from orch import home as orch_home

    st = json.loads(orch_home._read_guarded(p).decode())
    st["signed_only"] = False
    st.pop("signed_only_by", None)
    orch_home._write_private(p, json.dumps(st))
    assert msgtrust.refuse_unsigned(ws) is True
    assert msgtrust.check_incoming(ws, _plain()).code == "missing_signature"


@pytest.mark.unsigned_refused_default
def test_a_person_lets_unsigned_in_again_or_refuses_phones_too(ws, run, person):
    assert run("relay", "contacts", "unsigned", "allow")[0] == 0
    assert msgtrust.check_incoming(ws, _plain()).kind == "plain"
    code, out, _ = run("relay", "contacts", "unsigned", "status", "--json")
    assert json.loads(out) == {"refuse_unsigned": False, "default": False}
    assert run("relay", "contacts", "unsigned", "refuse")[0] == 0
    assert msgtrust.check_incoming(ws, _plain(frm="ph_iphone0001")).code == "missing_signature"
    assert msgtrust.check_incoming(ws, _plain()).code == "missing_signature"


@pytest.mark.unsigned_refused_default
def test_only_a_person_changes_the_default(ws, run):
    code, _, err = run("relay", "contacts", "unsigned", "allow")
    assert code != 0  # a helper (no terminal) cannot open the door
    assert msgtrust.unsigned_choice(ws) is None


# ---------------------------------------------------------------- ORCH-2749: a sender newer than our list

NEWBIE = "ws_kundeb0001"  # kunde-b: connected one second after kunde-a's last refresh
SEED_NEWBIE = bytes.fromhex("44" * 32)
NEW_PHONE = "ph_newphone01"


def _arrived_ids(ws) -> set[str]:
    from orch import relay

    return {e["id"] for e in relay._read_arrivals(ws)}


def test_first_message_from_a_workspace_that_joined_after_our_refresh_is_let_in(ws, run, rel):
    """The ticket's sequence: kunde-a refreshed (connect), then kunde-b joined the same group, so the relay
    lists kunde-b but kunde-a's copy does not. kunde-b's first signed message is acked by kunde-a's pull: it
    must reach kunde-a's inbox in the same pull (refresh at once, check again), never be acked and lost."""
    assert NEWBIE not in {c["id"] for c in msgtrust.contacts(ws)}  # "no key yet" on kunde-a
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "kunde-b"))
    m = signed_msg(SEED_NEWBIE, frm=NEWBIE, body={"text": "test 2"})
    rel.inbox.append(m)
    out = inbox(run)
    assert m["id"] in rel.acked
    assert m["id"] in handled_ids(ws) and m["id"] in {x["id"] for x in out}
    assert m["id"] in _arrived_ids(ws)  # watchers (orch relay since / the dashboard) hear of it too
    assert msgtrust.held(ws) == [] and not [r for r in msgtrust.refused(ws) if r["id"] == m["id"]]
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == NEWBIE)
    assert c["accepted_by"] == "relay-pairing" and c["state"] == "accepted"


def test_first_message_from_an_unlisted_sender_is_held_while_the_relay_is_away(ws, run, rel, monkeypatch):
    """The refresh fails: the message is acked only because it is kept (held, shown on the contact), and the
    next pull settles it with the relay's list."""
    from orch import relay
    from orch.errors import Refused

    real = relay.refresh

    def away(root):
        raise Refused("The relay could not be reached.")

    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "kunde-b"))
    m = signed_msg(SEED_NEWBIE, frm=NEWBIE, body={"text": "test 2"})
    rel.inbox.append(m)
    monkeypatch.setattr(relay, "refresh", away)
    inbox(run)
    assert m["id"] in rel.acked and m["id"] not in handled_ids(ws)
    assert [(h["id"], h["why"]) for h in msgtrust.held(ws)] == [(m["id"], "not_listed")]
    assert next(c for c in msgtrust.contacts(ws) if c["id"] == NEWBIE)["held"] == 1
    assert "1 message(s) wait for the sender's key" in run("relay", "inbox")[1]
    inbox(run)  # still away: still held, nothing dropped
    assert [h["why"] for h in msgtrust.held(ws)] == ["not_listed"]
    monkeypatch.setattr(relay, "refresh", real)
    out = inbox(run)  # nothing new on the relay: the pull still settles the waiting one
    assert m["id"] in handled_ids(ws) and m["id"] in {x["id"] for x in out}
    assert msgtrust.held(ws) == [] and m["id"] in _arrived_ids(ws)


def test_a_message_let_in_by_a_refresh_outside_a_pull_reaches_inbox_since(ws, run, rel, monkeypatch):
    """ORCH-5606: the pull's own refresh failed, the message is held and acked. `orch relay refresh` (what
    the inbox notice says to run) lets it in: it is journaled there, or no watcher on --since ever hears."""
    from orch import relay
    from orch.errors import Refused

    def away(root):
        raise Refused("The relay could not be reached.")

    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "kunde-b"))
    m = signed_msg(SEED_NEWBIE, frm=NEWBIE, body={"text": "test 2"})
    rel.inbox.append(m)
    real = relay.refresh
    monkeypatch.setattr(relay, "refresh", away)
    inbox(run)
    assert m["id"] in rel.acked and m["id"] not in handled_ids(ws)
    monkeypatch.setattr(relay, "refresh", real)
    assert run("relay", "refresh")[0] == 0
    assert m["id"] in handled_ids(ws) and msgtrust.held(ws) == []
    assert m["id"] in _arrived_ids(ws)
    code, out, err = run("relay", "inbox", "--since", "0", "--json")
    assert code == 0, err
    assert m["id"] in {x["id"] for x in json.loads(out)["items"]}


def test_a_refresh_that_fails_halfway_still_journals_what_it_let_in(ws, run, rel, monkeypatch):
    """ORCH-5606: two senders' messages waited, saving the second one fails. The first is already let in and
    acked, so the failing refresh has to journal it."""
    from orch import net, relay
    from orch.errors import Refused

    def away(root):
        raise Refused("The relay could not be reached.")

    held = []
    for seed, frm, name in ((SEED_NEWBIE, NEWBIE, "kunde-b"), (SEED_EVIL, "ws_kundec0001", "kunde-c")):
        rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(frm, seed, name))
        held.append(signed_msg(seed, frm=frm, body={"text": "hello"}))
    rel.inbox.extend(held)
    real = relay.refresh
    monkeypatch.setattr(relay, "refresh", away)
    inbox(run)
    monkeypatch.setattr(relay, "refresh", real)
    first, second = sorted(held, key=lambda m: m["from"])
    write = net.write_json

    def locked_file(path, data, *rest):
        if path.name == f"{second['id']}.json" and path.parent.name == "inbox":
            raise OSError("in use")
        return write(path, data, *rest)

    monkeypatch.setattr(net, "write_json", locked_file)
    with contextlib.suppress(OSError):
        run("relay", "refresh")
    assert first["id"] in handled_ids(ws) and second["id"] not in handled_ids(ws)
    assert first["id"] in _arrived_ids(ws)


def _late_delegate(seed: bytes, frm: str) -> dict:
    two_hours = int(time.time() * 1000) - 2 * 3600_000
    return signed_msg(seed, frm=frm, type_="delegate", body={"text": "Run it"}, created_ms=two_hours)


def _not_started(rel, mid: str, to: str) -> bool:
    told = [
        x
        for x in rel.sent
        if x.get("type") == "text"
        and x.get("reply_to") == mid
        and (x["body"].get("update") or {}).get("kind") == "failure"
    ]
    return len(told) == 1 and told[0]["to"] == to and told[0]["body"]["text"] == relay.NOT_STARTED_LATE


def test_a_late_delegate_from_a_sender_only_the_relay_lists_is_answered_not_started(ws, run, rel):
    """ORCH-5606: held for the list, acked, then refused as an unknown key and nobody was told. The listed
    key signed it, it is only late: refused as expired like an accepted sender's, and the sender hears it."""
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(NEWBIE, SEED_NEWBIE, "kunde-b"))
    late = _late_delegate(SEED_NEWBIE, NEWBIE)
    rel.inbox.append(late)
    inbox(run)
    assert late["id"] in rel.acked and late["id"] not in handled_ids(ws) and msgtrust.held(ws) == []
    assert msgtrust.refused(ws)[-1]["id"] == late["id"] and msgtrust.refused(ws)[-1]["code"] == "expired"
    assert _not_started(rel, late["id"], NEWBIE)
    inbox(run)
    assert _not_started(rel, late["id"], NEWBIE)  # once


def test_a_late_first_delegate_from_a_listed_sender_is_answered_not_started(ws, run, rel):
    late = _late_delegate(SEED_OTHER, OTHER)  # on our list since connect, never wrote before
    rel.inbox.append(late)
    inbox(run)
    assert msgtrust.refused(ws)[-1]["code"] == "expired" and _not_started(rel, late["id"], OTHER)


def test_a_late_delegate_signed_with_another_key_is_still_an_unknown_key(ws, run, rel):
    late = _late_delegate(SEED_EVIL, OTHER)
    rel.inbox.append(late)
    inbox(run)
    assert msgtrust.refused(ws)[-1]["code"] == "unknown_key"
    assert not [x for x in rel.sent if x.get("reply_to") == late["id"]]


def test_an_unlisted_forgery_is_refused_after_the_refresh_and_logged(ws, run, rel):
    """The relay's fresh list does not vouch for it: refused (as before), and the refusal leaves a trace."""
    from orch import diag

    m = signed_msg(SEED_EVIL, frm="ws_unknown001")
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in rel.acked and m["id"] not in handled_ids(ws) and msgtrust.held(ws) == []
    assert msgtrust.refused(ws)[-1]["id"] == m["id"] and msgtrust.refused(ws)[-1]["code"] == "unknown_key"
    m2 = signed_msg(SEED_EVIL, frm=PEER)  # a listed sender, a key the list does not have: refused at once
    rel.inbox.append(m2)
    inbox(run)
    ev = [e for e in diag.read_events(ws) if e["ev"] == "relay.message_refused"]
    assert [e["kv"]["id"] for e in ev][-1] == m2["id"] and ev[-1]["kv"]["code"] == "unknown_key"


def test_first_message_from_a_phone_paired_after_our_refresh_is_let_in(ws, run, rel):
    rel.snapshot["workspaces"]["phones"] = [_dir_entry(NEW_PHONE, SEED_NEWBIE, "Phone")]
    m = signed_msg(SEED_NEWBIE, frm=NEW_PHONE, body={"text": "from the phone"}, origin="person")
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in rel.acked and m["id"] in handled_ids(ws) and msgtrust.held(ws) == []


def test_group_copy_from_a_member_that_joined_after_our_refresh_is_kept_not_lost(ws, run, rel, person):
    """A group copy whose author our list does not have yet: held until the refresh, then let in when the
    admin linked its author to us (ORCH-6634), never refused and lost."""
    from orch import relay

    accept(ws, PEER)
    rel.snapshot["workspaces"]["workspaces"] = [_dir_entry(PEER, SEED_PEER, "Reports")]
    assert relay.refresh(ws)  # our copy no longer lists the author (Contoso)
    copy = _host_copy(_author_env("Hello group"), "Hello group")
    assert msgtrust.check_incoming(ws, copy, hold_unlisted=True).code == "not_listed"
    rel.snapshot["workspaces"]["workspaces"].append(_dir_entry(OTHER, SEED_OTHER, "Contoso"))
    rel.inbox.append(copy)
    inbox(run)
    assert copy["id"] in rel.acked and msgtrust.held(ws) == []
    assert _state_of(ws, OTHER) == "accepted"


# ---------------------------------------------------------------- a workspace's signed orch.msg/2 (ORCH-2872)

CHAT = "c_00000000000000aa"


def _v2(frm: str = PEER, to: str = WS, kind: str = "state", subtype: str = "item", **more) -> dict:
    m = {
        "schema": "orch.msg/2",
        "id": _mid(),
        "from": frm,
        "to": to,
        "chat": CHAT,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "kind": kind,
        "subtype": subtype,
    }
    if kind == "state":
        m["state"] = {"of": "m_aaaaaaaaaaaaaaaa", "value": "allowed", "rev": 2, "at": m["created_at"]}
    m.update(more)
    return m


def _seal(seed: bytes, m: dict) -> dict:
    """As msgtrust.seal_v2 on the sender's side: the signed bytes are the message itself."""
    data = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {**m, "envelope": msgsig.sign(seed, "msg", data)}


def _flip(sig: str) -> str:
    return ("B" if sig[0] == "A" else "A") + sig[1:]  # another first byte, still a well-formed signature


@pytest.mark.unsigned_refused_default
def test_a_signed_v2_message_from_another_workspace_is_handled(ws, run, rel, person):
    """The ticket: it was read as a v1 envelope, refused as bad_field and counted as Not valid."""
    accept(ws, PEER)
    m = _seal(SEED_PEER, _v2())
    rel.inbox.append({**m, "via": {"by": "workspace"}, "seq": 7})  # what the relay adds on delivery
    inbox(run)
    assert m["id"] in rel.acked and msgtrust.refused(ws) == []
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "accepted" and c["not_valid"] == 0
    v = msgtrust.check_incoming(ws, _seal(SEED_PEER, _v2()))
    assert v.kind == "ok" and v.peer == PEER and "envelope" not in v.message  # only what was signed goes on
    assert m["id"] in handled_ids(ws) or m["id"] in relay.seen(ws)  # taken by the pull, never left behind


@pytest.mark.unsigned_refused_default
def test_a_first_signed_v2_message_pins_the_listed_key_like_v1(ws):
    m = _seal(SEED_PEER, _v2())
    v = msgtrust.check_incoming(ws, m)
    assert v.kind == "ok" and _keys_of(ws) == ["relay-pairing"]  # accepted from the pairing, as for v1
    assert msgtrust.check_incoming(ws, m).kind == "duplicate"  # the relay sent it again (a lost ack)
    other = _seal(SEED_PEER, {**_v2(summary="other words"), "id": m["id"]})  # the same id, other signed bytes
    assert msgtrust.check_incoming(ws, other).code == "replayed"
    # a key the relay does not list for that workspace: refused, and held only by the relay pull (ORCH-2749)
    evil = _seal(SEED_EVIL, _v2(frm=OTHER))
    assert msgtrust.check_incoming(ws, evil).code == "unknown_key"
    assert msgtrust.check_incoming(ws, evil, hold_unlisted=True).kind == "held"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda m: m["state"].update(value="finished"), "signed_mismatch"),
        (lambda m: m.update(to="ws_someother1"), "signed_mismatch"),
        (lambda m: m.update(summary="added on the way"), "signed_mismatch"),
        (lambda m: m.pop("chat"), "signed_mismatch"),
        (lambda m: m["envelope"].update(sig=_flip(m["envelope"]["sig"])), "bad_signature"),
        (lambda m: m["envelope"].update(extra=1), "bad_envelope"),
    ],
)
def test_a_signed_v2_message_changed_on_the_way_is_refused(ws, person, change, code):
    accept(ws, PEER)
    m = _seal(SEED_PEER, _v2())
    change(m)
    v = msgtrust.check_incoming(ws, m)
    assert v.kind == "refused" and v.code == code


def test_a_signed_v2_message_must_be_ours_fresh_and_really_v2(ws, person):
    accept(ws, PEER)
    accept(ws, OTHER)
    now = int(time.time() * 1000)

    def code(m, seed=SEED_PEER, **kw):
        return msgtrust.check_incoming(ws, _seal(seed, m), **kw).code

    assert code(_v2(to="ws_someother1")) == "wrong_to"  # redirected by a relay
    assert code(_v2(frm=OTHER)) == "unknown_key"  # Reports' key is not one of Contoso's
    # Reports' key never speaks for Contoso, whatever the outer message says
    forged = {**_seal(SEED_PEER, _v2(frm=OTHER)), "from": PEER}
    assert msgtrust.check_incoming(ws, forged).code == "wrong_sender"
    assert code(_v2(frm=WS)) == "unknown_key"  # nobody else signs as this workspace
    # a copy the relay fanned out (§12.1) is only ever a state: a command must name this workspace
    assert msgtrust.check_incoming(ws, _seal(SEED_PEER, _v2(to="person"))).kind == "ok"
    assert msgtrust.check_incoming(ws, _seal(SEED_PEER, _v2(to=CHAT))).kind == "ok"
    assert code(_v2(to="person", kind="command", subtype="make_ticket")) == "wrong_to"
    assert code(_v2(to=CHAT, kind="message", subtype="text")) == "wrong_to"
    assert code(_v2(created_at="2026-01-01T00:00:00Z"), now_ms=now) == "too_old"
    assert code(_v2(created_at="2099-01-01T00:00:00Z"), now_ms=now) == "future"
    assert code(_v2(created_at="yesterday")) == "bad_field"
    assert code({k: v for k, v in _v2().items() if k != "created_at"}) == "bad_field"
    assert code(_v2(id="m_short")) == "bad_field"
    # a v1 signed object never passes as v2 (msgsig.md): v1 bytes under an outer message that says v2
    v1 = signed_msg(SEED_PEER)
    assert msgtrust.check_incoming(ws, {**_v2(id=v1["id"]), "envelope": v1["envelope"]}).code == "bad_field"
    # and the other way round stays refused: v2 bytes under an outer v1 message
    v2 = _seal(SEED_PEER, _v2())
    mixed = {**signed_msg(SEED_PEER), "envelope": v2["envelope"]}
    assert msgtrust.check_incoming(ws, mixed).code == "bad_field"


def test_what_goes_on_of_a_signed_v2_message_is_what_was_signed(ws, person):
    accept(ws, PEER)
    m = _seal(SEED_PEER, _v2())
    wire = {
        **m,
        "via": {"by": "workspace"},
        "seq": 3,
        "relay": {"settled": True},
        "signed": {"origin": "person"},
    }
    v = msgtrust.check_incoming(ws, wire)
    # `signed` is not something the relay adds: the outer message says more than the signed bytes
    assert v.code == "signed_mismatch"
    wire.pop("signed")
    v = msgtrust.check_incoming(ws, wire)
    assert v.kind == "ok"
    # the relay's delivery notes stay; `relay` (the relay's own state only) never rides on a signed message
    assert v.message == {
        **{k: x for k, x in m.items() if k != "envelope"},
        "via": {"by": "workspace"},
        "seq": 3,
    }


def test_a_held_v2_command_is_dropped_on_accept(ws, run, rel, person):
    """Like a held delegate or start: it would start work, so it is never run by itself on Accept."""
    accept(ws, PEER)
    msgtrust.withdraw(ws, PEER, "human:tester", "cli")
    cmd = _seal(SEED_PEER, _v2(kind="command", subtype="make_ticket", command={"target": WS, "title": "x"}))
    state = _seal(SEED_PEER, _v2())
    rel.inbox += [cmd, state]
    inbox(run)
    assert {x["id"] for x in msgtrust.held(ws)} == {cmd["id"], state["id"]}
    notes = {n["id"]: n["result"] for n in accept(ws, PEER)["released"]}
    assert notes == {cmd["id"]: "dropped", state["id"]: "released"}
    assert handled_ids(ws) == {state["id"]}
    assert msgtrust.check_incoming(ws, cmd).kind == "duplicate"  # sent again: never run


@pytest.mark.unsigned_refused_default
def test_two_workspaces_signed_v2_relay_bypassed(ws, run, rel, person, tmp_path, homes):
    """A's real v2 send path (onesend.send -> relay.post_v2 -> seal_v2) signs; the exact bytes go into B's
    check. And the state of a command B sent goes back signed (commands._tell_senders)."""
    from orch import addons, onesend

    pub_a, _ = signkey.ensure(ws)
    entry_a = _dir_entry(WS, None, "Pilatus")
    entry_a["signing_key"] = {
        "alg": "ed25519",
        "public_key": msgsig.b64url(pub_a),
        "key_id": msgsig.key_id(pub_a),
    }
    b = _second_workspace(tmp_path, PEER, [entry_a])
    addons.put_local_id(b, "b" * 32)
    msgtrust.keep_listed(b, {"workspaces": [entry_a]})
    onesend.send(ws, _v2(frm=WS, to=PEER))
    wire = json.loads(json.dumps(rel.sent[-1]))
    assert wire["envelope"]["sig"] and wire["schema"] == "orch.msg/2"
    v = msgtrust.check_incoming(b, {**wire, "via": {"by": "workspace"}})
    assert v.kind == "ok" and v.message["state"]["value"] == "allowed" and msgtrust.refused(b) == []
    assert msgtrust.contacts(b)[0]["not_valid"] == 0
    bad = json.loads(json.dumps(wire))
    bad["state"]["value"] = "finished"
    assert msgtrust.check_incoming(b, bad).code == "signed_mismatch"


@pytest.mark.unsigned_refused_default
def test_relay_written_state_of_another_workspaces_item_never_counts_against_it(ws, run, rel, person):
    """§12.1: the relay fans its own state of an item out to the chat's other workspaces. It is unsigned and
    names the item's owner as `from`: before, that owner was counted Not valid for it."""
    from orch import onesend

    accept(ws, PEER)
    rel.snapshot["serves"] = ["fanout"]
    assert run("relay", "refresh")[0] == 0 and onesend.serves(ws)
    m = {**_v2(to="person"), "relay": {"settled": True}}
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in rel.acked and msgtrust.refused(ws) == []
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "accepted" and c["not_valid"] == 0
    assert onesend._items(ws) == {}  # not this workspace's item: nothing is kept of it
    # without the relay's own field it is that workspace's unsigned message, as before
    assert msgtrust.check_incoming(ws, _v2(to="person")).code == "missing_signature"


def test_chatty_held_sender_does_not_postpone_refresh(ws, monkeypatch):
    now = [1000.0]
    held = []
    monkeypatch.setattr(relay.time, "time", lambda: now[0])
    monkeypatch.setattr(msgtrust, "held", lambda root, peer: held)
    assert relay._settle_due(ws, PEER)
    for elapsed in (60, 120, 180, 240):
        now[0] = 1000 + elapsed
        held[:] = [{"why": "not_accepted", "at": int(now[0] * 1000)}]
        assert not relay._settle_due(ws, PEER)
    now[0] = 1300
    assert relay._settle_due(ws, PEER)
    now[0] = 1301
    assert not relay._settle_due(ws, PEER)
    now[0] = 1600
    assert relay._settle_due(ws, PEER)


def test_a_field_from_a_newer_orch_is_refused_as_needing_an_update_never_not_valid(ws, run, rel, person):
    """ORCH-3713 (R3.1): a validly signed message carrying a top-level field this orch does not know is
    refused, but counted as "from a newer orch", never as Not valid."""
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, later_field={"x": 1})
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] not in handled_ids(ws)
    assert msgtrust.refused(ws)[-1]["code"] == msgtrust.NEWER_FORMAT
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "accepted" and c["not_valid"] == 0 and c["newer"] == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"v": 2},
        {
            "type_": "file",
            "files": [{"blob_id": "b_0000000000000001", "size": 1, "sha256": "0" * 64, "name": "a"}],
        },
    ],
)
def test_a_newer_version_or_file_field_counts_as_newer(ws, person, extra):
    accept(ws, PEER)
    v = msgtrust.check_incoming(ws, signed_msg(SEED_PEER, **extra))
    assert (v.kind, v.code) == ("refused", msgtrust.NEWER_FORMAT)


def test_an_unknown_field_with_another_fault_stays_not_valid(ws, person):
    accept(ws, PEER)
    v = msgtrust.check_incoming(ws, signed_msg(SEED_PEER, origin="robot", later_field=1))
    assert (v.kind, v.code) == ("refused", "bad_field")
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "not_valid" and c["newer"] == 0


def test_a_forged_message_with_an_unknown_field_stays_not_valid(ws, person):
    accept(ws, PEER)
    forged = signed_msg(SEED_EVIL, later_field=1)
    forged["envelope"]["key_id"] = msgsig.key_id(_pub(SEED_PEER))
    v = msgtrust.check_incoming(ws, forged)
    assert (v.kind, v.code) == ("refused", "bad_signature")


def test_ext_is_signed_ignored_where_unknown_and_never_merged(ws, person):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, ext={"later": 1, "to": "ws_contoso001", "type": "allow", "expires_ms": 1})
    m["ext"] = {"forged": True}  # what the relay's JSON says outside the signature is never passed on
    v = msgtrust.check_incoming(ws, m)
    assert v.kind == "ok"
    assert v.message["ext"] == {"later": 1, "to": "ws_contoso001", "type": "allow", "expires_ms": 1}
    assert v.message["to"] == WS and v.message["type"] == "text" and "expires_ms" not in v.message["signed"]


def test_an_unknown_field_signed_as_another_workspace_stays_not_valid(ws, person):
    """A peer whose key we accepted signs as someone else and adds an unknown field: never "newer"."""
    accept(ws, PEER)
    s = signed_msg(SEED_PEER, frm=OTHER, later_field=1)
    s["from"] = PEER  # the relay names the real caller
    v = msgtrust.check_incoming(ws, s)
    assert (v.kind, v.code) == ("refused", "bad_field")
    c = next(c for c in msgtrust.contacts(ws) if c["id"] == PEER)
    assert c["state"] == "not_valid" and c["newer"] == 0


# ---------------------------------------------------------------- too late (ORCH-3711)


def _queued(ws, type_, body, hours_ago, reply_to=None):
    """A message this workspace sealed `hours_ago`, waiting in the outbox since (the relay was away)."""
    created = int(time.time() * 1000) - int(hours_ago * 3600_000)
    msg = relay._build_message(ws, PEER, type_, body, None, reply_to, None, msgtrust._iso(created))
    with msgtrust.as_person(True):
        sealed = msgtrust.seal_outgoing(ws, msg)
    assert "envelope" in sealed
    relay._write_outbox(ws, msg["id"], json.dumps(sealed).encode())
    return sealed


def _signed_of(m):
    return json.loads(msgsig.read_envelope(m["envelope"]).signed)


def test_a_delegate_that_waited_in_the_outbox_past_its_hour_goes_out_signed_again(ws, rel):
    old = _queued(ws, "delegate", {"text": "Run the report"}, 3)
    allow = _queued(
        ws, "allow", {"mode": "permanent", "kind": "delegate", "token": "ora_x"}, 2, "m_" + "a" * 16
    )
    fresh = _queued(ws, "start", {"key": "k", "text": "go"}, 0)
    res = relay.resend_outbox(ws)
    assert res["sent"] == [old["id"], allow["id"], fresh["id"]]  # the send order is kept
    by_id = {m["id"]: m for m in rel.sent}
    now = int(time.time() * 1000)
    pub = signkey.public_key(ws)
    for m in (old, allow):
        s, before = _signed_of(by_id[m["id"]]), _signed_of(m)
        assert now - 60_000 < s["created_ms"] <= now and s["expires_ms"] == s["created_ms"] + 3600_000
        # only the two times are new: body, origin (a person's allow stays one) and reply_to as signed
        assert {k: v for k, v in s.items() if k not in ("created_ms", "expires_ms")} == {
            k: v for k, v in before.items() if k not in ("created_ms", "expires_ms")
        }
        e = msgsig.read_envelope(by_id[m["id"]]["envelope"])
        assert msgsig.verify_raw(pub, msgsig.signature_input("msg", e.signed), e.sig)
    assert _signed_of(by_id[allow["id"]])["origin"] == "person"
    assert by_id[fresh["id"]] == fresh  # still fresh: the same bytes as saved
    assert not list((ws / ".orch" / "outbox").glob("*.json")) and not list(
        (ws / ".orch" / "outbox").glob(".m_*")
    )


def test_a_signed_again_message_keeps_its_place_and_new_bytes_when_the_relay_goes_away(ws, rel, monkeypatch):
    old = _queued(ws, "delegate", {"text": "Run the report"}, 3)
    newer = _queued(ws, "text", {"text": "and this"}, 0)

    def away(root, raw):
        raise relay.Refused("away")

    monkeypatch.setattr(relay, "_unreachable", lambda e: True)
    monkeypatch.setattr(relay, "_post_message", away)
    res = relay.resend_outbox(ws)
    assert res["waiting"] == [old["id"], newer["id"]]
    assert [x["id"] for x in relay.outbox_list(ws)] == [old["id"], newer["id"]]
    kept = json.loads((ws / ".orch" / "outbox" / f"{old['id']}.json").read_text())
    assert _signed_of(kept)["created_ms"] > _signed_of(old)["created_ms"]


def test_a_delegate_that_waited_more_than_a_week_is_not_sent_and_said(ws, rel):
    old = _queued(ws, "delegate", {"text": "Run the report"}, 8 * 24)
    res = relay.resend_outbox(ws)
    assert not rel.sent and res["failed"][0]["id"] == old["id"]
    assert relay.not_sent(ws)[old["id"]] == msgtrust.TOO_OLD_TO_SEND


def test_an_outbox_entry_not_signed_by_this_workspace_is_never_signed_again(ws, rel):
    m = signed_msg(
        SEED_EVIL,
        frm=WS,
        to=PEER,
        type_="delegate",
        body={"text": "x"},
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    assert msgtrust.reseal_expiring(ws, m) is None
    relay._write_outbox(ws, m["id"], json.dumps(m).encode())
    relay.resend_outbox(ws)
    assert rel.sent == [m]  # as saved: this workspace vouches only for what its own key signed


def _failure_replies(rel, mid):
    return [
        m
        for m in rel.sent
        if m["type"] == "text"
        and m.get("reply_to") == mid
        and (m["body"].get("update") or {}).get("kind") == "failure"
    ]


def test_an_expired_delegate_is_answered_not_started_once(ws, run, rel, person):
    accept(ws, PEER)
    late = signed_msg(
        SEED_PEER,
        type_="delegate",
        body={"text": "Run it"},
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    rel.inbox.append(late)
    inbox(run)
    assert late["id"] not in handled_ids(ws) and late["id"] in rel.acked
    assert msgtrust.refused(ws)[-1]["code"] == "expired"
    told = _failure_replies(rel, late["id"])
    assert len(told) == 1 and told[0]["to"] == PEER and told[0]["body"]["text"] == relay.NOT_STARTED_LATE
    rel.acked.remove(late["id"])  # the relay hands the same message over again (a lost ack)
    inbox(run)
    assert len(_failure_replies(rel, late["id"])) == 1


def test_an_expired_message_that_is_not_signed_right_gets_no_answer(ws, run, rel, person):
    accept(ws, PEER)
    forged = signed_msg(
        SEED_EVIL,
        type_="delegate",
        body={"text": "Run it"},
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    rel.inbox.append(forged)
    inbox(run)
    assert msgtrust.refused(ws)[-1]["code"] != "expired" and not _failure_replies(rel, forged["id"])


def test_a_late_always_says_allowed_and_that_the_next_task_asks_again(ws, run, rel, person):
    from orch import tickets

    accept(ws, PEER)
    tid = tickets.create(ws, "Quarterly report", "human:tester")["id"]
    sent = relay._message(ws, PEER, "delegate", {"text": "Run it"}, tid)
    late = signed_msg(
        SEED_PEER,
        type_="allow",
        origin="person",
        body={"mode": "permanent", "kind": "delegate", "token": "ora_" + "t" * 22},
        reply_to=sent["id"],
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    rel.inbox.append(late)
    inbox(run)
    assert msgtrust.refused(ws)[-1]["code"] == "expired"
    assert not relay.allows(ws)["received"]  # a refused message never hands over its token
    assert relay.receipts(ws)["got"][sent["id"]]["state"] == "allowed"
    assert any("the next task asks them again" in str(h) for h in tickets.load(ws, tid)["history"])


def test_the_week_counts_from_the_first_save_not_from_the_last_signing(ws, rel):
    import os

    m = _queued(ws, "delegate", {"text": "Run the report"}, 2)  # signed again an hour ago, say
    p = ws / ".orch" / "outbox" / f"{m['id']}.json"
    saved = time.time_ns() - 8 * 24 * 3600 * 10**9
    os.utime(p, ns=(saved, saved))
    res = relay.resend_outbox(ws)
    assert not rel.sent and res["failed"][0]["id"] == m["id"]


def test_a_delegate_taken_in_time_and_handed_over_again_late_gets_no_not_started(
    ws, run, rel, person, monkeypatch
):
    accept(ws, PEER)
    m = signed_msg(SEED_PEER, type_="delegate", body={"text": "Run it"})
    rel.inbox.append(m)
    inbox(run)
    assert m["id"] in handled_ids(ws)
    later = int(time.time() * 1000) + 2 * 3600_000
    monkeypatch.setattr(msgtrust, "_now_ms", lambda: later)
    rel.acked.remove(m["id"])  # the ack was lost; the relay hands it over again after its hour
    relay._pull(ws, 0)
    assert msgtrust.refused(ws)[-1]["code"] == "expired"
    assert not _failure_replies(rel, m["id"])


def test_the_same_late_always_twice_says_it_once(ws, run, rel, person):
    from orch import tickets

    accept(ws, PEER)
    tid = tickets.create(ws, "Quarterly report", "human:tester")["id"]
    sent = relay._message(ws, PEER, "delegate", {"text": "Run it"}, tid)
    late = signed_msg(
        SEED_PEER,
        type_="allow",
        origin="person",
        body={"mode": "permanent", "kind": "delegate", "token": "ora_" + "t" * 22},
        reply_to=sent["id"],
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    rel.inbox.append(late)
    inbox(run)
    rel.acked.remove(late["id"])
    inbox(run)
    hist = tickets.load(ws, tid)["history"]
    assert sum("the next task asks them again" in str(h) for h in hist) == 1


def test_a_late_allow_marked_as_a_helpers_changes_nothing(ws, run, rel, person):
    from orch import tickets

    accept(ws, PEER)
    tid = tickets.create(ws, "Quarterly report", "human:tester")["id"]
    sent = relay._message(ws, PEER, "delegate", {"text": "Run it"}, tid)
    late = signed_msg(
        SEED_PEER,
        type_="allow",
        origin="helper",
        body={"mode": "permanent", "kind": "delegate", "token": "ora_" + "t" * 22},
        reply_to=sent["id"],
        created_ms=int(time.time() * 1000) - 2 * 3600_000,
    )
    rel.inbox.append(late)
    inbox(run)
    got = relay.receipts(ws)["got"].get(sent["id"]) or {}
    assert got.get("state") != "allowed"
    assert not any("asks them again" in str(h) for h in tickets.load(ws, tid)["history"])


def test_allow_and_remove_record_who_for_every_workspace(ws, run, rel, person, homes):
    """ORCH-4334: who allowed and who removed a contact is on the rule changes log, here and in the orch
    home."""
    from orch import rulelog

    accept(ws, PEER)
    assert run("relay", "contacts", "withdraw", PEER, "--by", "human:Anna")[0] == 0
    rows = rulelog.read(ws)
    assert [(r["area"], r["who_name"]) for r in rows] == [("contacts", "Anna"), ("contacts", "tester")]
    assert rows[0]["what"].endswith("removed") and rows[1]["what"].endswith("allowed")
    home_log = homes[ws.resolve()] / rulelog.CHANGES
    assert len(rulelog._read_lines(home_log)[0]) == 2

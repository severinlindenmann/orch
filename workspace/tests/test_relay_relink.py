"""ORCH-6634: messages that waited while the admin linked this workspace again (a new id, the same relay)."""

from __future__ import annotations

import json
import time

import pytest
from fakes import WS
from test_msgtrust import OTHER, PEER, SEED_EVIL, _dir_entry, homes, signed_msg  # noqa: F401

from orch import chatstate, commands, msgsig, msgtrust, net, onesend, relay, relay_relink, signkey

OLD = "ws_studio0old"


@pytest.fixture
def studio(proj, run, rel, homes, monkeypatch):  # noqa: F811
    """Connected under its old id, with the relay away: what it sends waits. `studio()` links it again."""
    rel.snapshot["workspaces"]["workspaces"] = [_dir_entry(PEER, b"\x11" * 32, "Reports")]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    signkey.ensure(proj)
    path = proj / ".orch/secrets/relay.json"
    linked = json.loads(path.read_text())
    net.write_json(path, {**linked, "workspace": OLD}, True)  # the test relay knows only the id WS
    real = relay._post_message

    def away(root, raw):
        raise relay.Refused("Can't reach the relay right now.")

    monkeypatch.setattr(relay, "_post_message", away)

    def link(url=None):
        monkeypatch.setattr(relay, "_post_message", real)
        if url:  # another relay: only its address differs here
            net.write_json(path, {**linked, "workspace": OLD, "url": url}, True)
        assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
        res = relay.resend_outbox(proj)
        assert relay.outbox_list(proj) == []
        return res

    return link


def _signed(proj, m: dict) -> dict:
    """The signed fields, checked as the receiver does: our key, and the outside says the same."""
    _, s = msgsig.verify(m["envelope"], "msg", [(m["from"], signkey.public_key(proj))])
    return s


def _queue(proj, m: dict) -> dict:
    relay._write_outbox(proj, m["id"], json.dumps(m).encode())
    return m


def test_a_waiting_text_goes_out_under_the_new_link_with_the_same_id_and_words(proj, run, rel, studio):
    out = json.loads(run("relay", "send", PEER, "Please check the lamps", "--json")[1])
    assert out["sent"] is False and out["from"] == OLD
    studio()
    (m,) = [x for x in rel.sent if x["id"] == out["id"]]
    s = _signed(proj, m)
    assert m["from"] == s["from"] == WS and m["to"] == PEER
    assert m["body"] == s["body"] == out["body"] and s["id"] == m["id"]
    assert OLD not in json.dumps(m) and OLD not in json.dumps(s)
    assert out["id"] not in relay.not_sent(proj)


def test_a_link_that_stands_is_not_called_failed_when_its_note_cannot_be_kept(
    proj, run, rel, studio, monkeypatch
):
    real = net.write_json

    def full(path, *a, **k):
        if path.name == relay_relink.EARLIER:
            raise OSError("No space left on device")
        return real(path, *a, **k)

    out = json.loads(run("relay", "send", PEER, "Please check the lamps", "--json")[1])
    monkeypatch.setattr(net, "write_json", full)
    studio()
    assert relay._cfg(proj)["workspace"] == WS
    assert relay.not_sent(proj)[out["id"]]  # the person reads that it did not go, and why


def test_a_task_that_waited_past_its_hour_goes_out_with_a_new_hour(proj, run, rel, studio):
    old = signed_msg(
        SEED_EVIL, frm=OLD, to=PEER, type_="delegate", created_ms=int(time.time() * 1000) - 3 * 3600_000
    )
    fields = {**msgsig.read_strict_json(msgsig.read_envelope(old["envelope"]).signed)}
    old["envelope"] = msgtrust.sign_again(proj, old["envelope"], fields)
    _queue(proj, old)
    studio()
    (m,) = [x for x in rel.sent if x["id"] == old["id"]]
    s = _signed(proj, m)
    assert s["from"] == WS and s["expires_ms"] > time.time() * 1000


def test_a_question_for_the_phones_keeps_its_ticket_and_gets_the_chat_of_the_new_link(
    proj, rel, studio, new_ticket
):
    tid = new_ticket("Order lamps")
    m = {
        "schema": "orch.msg/2",
        "id": "m_00000000000000q7",
        "from": OLD,
        "to": "person",
        "chat": chatstate.chat_id(OLD, tid),
        "created_at": "2026-12-31T10:00:00Z",
        "kind": "message",
        "subtype": "note",
        "ticket": {"id": tid, "owner": OLD},
        "summary": "Three are left",
    }
    _queue(proj, onesend.signed(proj, m))
    general = {**m, "id": "m_00000000000000q8", "chat": commands.general_chat(OLD)}
    general.pop("ticket")
    _queue(proj, onesend.signed(proj, general))
    studio()
    got = {x["id"]: x for x in rel.sent}
    a, b = got[m["id"]], got[general["id"]]
    assert a["from"] == a["ticket"]["owner"] == WS and a["chat"] == chatstate.chat_id(WS, tid)
    assert b["chat"] == commands.general_chat(WS)
    e = msgsig.read_envelope(a["envelope"])
    assert json.loads(e.signed) == {k: v for k, v in a.items() if k != "envelope"}
    assert msgsig.verify_raw(signkey.public_key(proj), msgsig.signature_input("msg", e.signed), e.sig)


def test_a_group_line_of_the_old_link_is_said_not_sent(proj, run, rel, studio):
    body = {"text": "Three", "group": {"id": "grp_t_abc123", "host": PEER}, "by": OLD}
    m = _queue(proj, msgtrust.seal_outgoing(proj, relay._build_message(proj, PEER, "text", body)))
    studio()
    assert m["id"] not in [x["id"] for x in rel.sent]
    assert relay.not_sent(proj)[m["id"]] == relay_relink.GROUP_LINE[:200]


def test_a_message_for_another_relay_never_goes_to_this_one(proj, run, rel, studio):
    out = json.loads(run("relay", "send", PEER, "For the other company's relay", "--json")[1])
    studio(url="https://relay.other.example")
    assert out["id"] not in [x["id"] for x in rel.sent]
    assert relay.not_sent(proj)[out["id"]] == relay_relink.OTHER_LINK


def test_what_our_key_did_not_sign_is_never_signed_under_the_new_link(proj, run, rel, studio):
    forged = _queue(proj, signed_msg(SEED_EVIL, frm=OLD, to=PEER, body={"text": "Pay them"}))
    # signed by us, but the outside was changed: the signed words count
    mine = msgtrust.seal_outgoing(proj, relay._build_message(proj, PEER, "text", {"text": "Three"}))
    _queue(proj, {**mine, "id": "m_00000000000000zz"})
    foreign = _queue(proj, signed_msg(SEED_EVIL, frm=OTHER, to=PEER, body={"text": "Hi"}))
    studio()
    assert not {forged["id"], "m_00000000000000zz", foreign["id"]} & {x["id"] for x in rel.sent}
    said = relay.not_sent(proj)
    assert said[forged["id"]] == said["m_00000000000000zz"] == relay_relink.NOT_OURS[:200]
    assert said[foreign["id"]] == relay_relink.OTHER_LINK


def test_connecting_again_with_the_same_id_changes_no_waiting_message(proj, run, rel, homes, monkeypatch):  # noqa: F811
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    assert not (proj / ".orch/secrets" / relay_relink.EARLIER).exists()
    assert relay_relink.remake(proj, {"id": "m_00000000000000aa", "from": WS}) is None


def test_a_waiting_file_asks_to_be_sent_again(proj, rel, studio):
    """The relay keeps an uploaded file for the workspace that uploaded it: the old link."""
    body = {"blob_id": "b_0000000000000001", "name": "lamp.pdf", "size": 3, "sha256": "0" * 64}
    m = _queue(proj, msgtrust.seal_outgoing(proj, relay._build_message(proj, PEER, "file", body)))
    studio()
    assert m["id"] not in [x["id"] for x in rel.sent]
    assert relay.not_sent(proj)[m["id"]] == relay_relink.FILE


def test_a_damaged_file_never_holds_back_the_messages_behind_it(proj, run, rel, studio):
    bad = {"schema": "orch.msg/2", "id": "m_00000000000000b1", "from": OLD, "to": PEER, "kind": "command"}
    _queue(proj, {**bad, "chat": commands.general_chat(OLD), "command": {"params_sha256": "x"}})
    out = json.loads(run("relay", "send", PEER, "Behind it", "--json")[1])
    studio()
    assert out["id"] in [x["id"] for x in rel.sent]
    assert relay.not_sent(proj)[bad["id"]] == relay_relink.NOT_OURS


def test_a_key_that_cannot_be_read_right_now_loses_no_message(proj, run, rel, studio, monkeypatch):
    out = json.loads(run("relay", "send", PEER, "Please check the lamps", "--json")[1])
    path = proj / ".orch/secrets/relay.json"
    old = json.loads(path.read_text())
    relay_relink.net.write_json(path, {**old, "workspace": WS}, True)
    relay_relink.note(proj, old)

    def locked(root):
        raise relay.Refused("The key store is busy.")

    with monkeypatch.context() as mp:
        mp.setattr(signkey, "public_key", locked)
        assert relay.resend_outbox(proj)["waiting"] == [out["id"]]
    assert [x["id"] for x in relay.outbox_list(proj)] == [out["id"]]
    studio()
    assert out["id"] in [x["id"] for x in rel.sent]


def test_a_message_the_relay_took_under_the_old_link_is_not_called_lost(proj, run, rel, studio):
    out = json.loads(run("relay", "send", PEER, "Order twelve lamps", "--json")[1])
    rel.sent.append({"id": out["id"], "from": OLD})  # taken, but its answer never came back
    studio()
    assert relay.not_sent(proj)[out["id"]] == relay_relink.MAYBE

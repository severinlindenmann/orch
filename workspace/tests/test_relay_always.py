"""The Always list with Take back (message-standard.md §5.5, ORCH-2536): grants, v1 permanent allows in the
same list, the router's "may open new requests here" lookup, and only a person changes it."""

import json

import pytest

from orch import grants, msgtrust, relay
from orch.errors import Refused

ME = "ws_orchdev001"
MGMT = "ws_mgmtwks001"
PHONE = "ph_iphone0001"
CHAT = "c_secondserver0001"


@pytest.fixture
def ws(proj):
    d = proj / ".agents" / "skills" / "orch-relay"
    d.mkdir(parents=True, exist_ok=True)
    (d / "workspaces.json").write_text(
        json.dumps({"self": ME, "workspaces": [{"id": MGMT, "name": "Management"}]})
    )
    return proj


def _allows(root):
    return json.loads((root / ".orch/secrets/allows.json").read_text())


def test_a_person_gives_and_takes_back_an_always(ws):
    with msgtrust.as_person():
        g = grants.give(ws, MGMT, "start_ticket", f"chat:{CHAT}", by="human:Severin")
        assert g["receiver"] == ME and g["scope"] == {"of": "chat", "chat": CHAT}
        assert g["created_by"] == "human:Severin"
        # the same Always again changes nothing
        assert grants.give(ws, MGMT, "start_ticket", f"chat:{CHAT}", by="human:Severin")["id"] == g["id"]
        assert grants.fits(ws, MGMT, "start_ticket", chat=CHAT)["id"] == g["id"]
        # the scope is exact: another chat, another action, another sender ask again
        assert grants.fits(ws, MGMT, "start_ticket", chat="c_otherchat000000a") is None
        assert grants.fits(ws, MGMT, "make_ticket", chat=CHAT) is None
        assert grants.fits(ws, "ws_fernscout1", "start_ticket", chat=CHAT) is None
        gone = grants.end(ws, g["id"], by="human:Severin")
        assert gone["taken_back_by"] == "human:Severin" and gone["taken_back_at"]
        # twice = the same answer; kept for the history, out of the live list
        assert grants.end(ws, g["id"], by="human:Severin")["taken_back_at"] == gone["taken_back_at"]
    assert grants.fits(ws, MGMT, "start_ticket", chat=CHAT) is None
    assert grants.listing(ws) == []
    assert [x["id"] for x in grants.listing(ws, all_=True)] == [g["id"]]


def test_phones_are_in_the_same_list(ws):
    with msgtrust.as_person():
        g = grants.give(ws, PHONE, "start_ticket", by="human:Severin")
    assert grants.fits(ws, PHONE, "start_ticket", chat=CHAT, ticket="t_any01")["id"] == g["id"]
    assert [x["sender"] for x in grants.listing(ws)] == [PHONE]


def test_only_a_person_changes_the_list(ws):
    with msgtrust.as_person(False), pytest.raises(Refused, match="Only a person"):
        grants.give(ws, MGMT, "make_ticket", by="human:Severin")
    with msgtrust.as_person(), pytest.raises(Refused, match="Only a person"):
        grants.give(ws, MGMT, "make_ticket", by="agent:claude")
    with msgtrust.as_person():
        g = grants.give(ws, MGMT, "make_ticket", by="human:Severin")
    with msgtrust.as_person(False), pytest.raises(Refused, match="Only a person"):
        grants.end(ws, g["id"], by="human:Severin")
    assert grants.listing(ws)[0]["id"] == g["id"]


def test_bad_input_is_refused(ws):
    with msgtrust.as_person():
        with pytest.raises(Refused, match="sender"):
            grants.give(ws, "admin", "make_ticket", by="human:Severin")
        with pytest.raises(Refused, match="action"):
            grants.give(ws, MGMT, "spend_money", by="human:Severin")
        with pytest.raises(Refused, match="Scope"):
            grants.give(ws, MGMT, "make_ticket", "everywhere", by="human:Severin")
        with pytest.raises(Refused, match="No Always"):
            grants.end(ws, "g_0000000000000000", by="human:Severin")


def test_may_open_new_requests_is_a_make_ticket_grant(ws):
    assert grants.may_open_requests(ws, MGMT, CHAT) is False
    with msgtrust.as_person():
        g = grants.give(ws, MGMT, "make_ticket", f"chat:{CHAT}", by="human:Severin")
    assert grants.may_open_requests(ws, MGMT, CHAT) is True
    assert grants.may_open_requests(ws, MGMT, "c_otherchat000000a") is False
    with msgtrust.as_person():
        grants.end(ws, g["id"], by="human:Severin")
    assert grants.may_open_requests(ws, MGMT, CHAT) is False


def test_v1_permanent_allow_is_listed_and_taken_back(ws):
    tok = "ora_" + "x" * 22
    relay._save_allows(
        ws,
        {
            "given": [
                {
                    "token": tok,
                    "peer": MGMT,
                    "kind": "delegate",
                    "key": None,
                    "mode": "permanent",
                    "message_id": "m_deleg00000000001",
                    "used": True,
                    "by": "human:Severin",
                },
                {
                    "token": "ora_once",
                    "peer": MGMT,
                    "kind": "start",
                    "key": "k",
                    "mode": "once",
                    "message_id": "m_start00000000001",
                    "used": True,
                },
            ],
            "received": [],
        },
    )
    later = {"id": "m_deleg00000000002", "type": "delegate", "from": MGMT, "body": {"allow_token": tok}}
    assert relay.allowed(ws, later) == "permanent"
    [g] = grants.listing(ws)
    assert g["v1"] and g["action"] == "make_ticket" and g["scope"] == {"of": "workspace"}
    assert grants.may_open_requests(ws, MGMT) is True
    with msgtrust.as_person():
        gone = grants.end(ws, g["id"], by="human:Severin")
    assert gone["id"] == g["id"] and gone["taken_back_by"] == "human:Severin"
    # the token is gone: the sender's next delegate asks the person again
    given = _allows(ws)["given"][0]
    assert "token" not in given and given["grant_id"] == g["id"]
    assert relay.allowed(ws, later) is None
    assert relay.allowed(ws, {**later, "body": {"allow_token": ""}}) is None
    assert grants.listing(ws) == [] and grants.listing(ws, all_=True)[0]["id"] == g["id"]


def test_cli_lists_and_refuses_a_helper(ws, run, rel):
    from fakes import WS

    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    d = ws / ".agents" / "skills" / "orch-relay" / "workspaces.json"
    d.write_text(json.dumps({"self": ME, "workspaces": [{"id": MGMT, "name": "Management"}]}))
    code, out, err = run("relay", "always")
    assert code == 0, out + err
    assert "No Always given here." in out
    code, out, err = run("relay", "always", "add", MGMT, "make_ticket")
    assert code == 2 and "Only a person" in out + err
    with msgtrust.as_person():
        grants.give(ws, MGMT, "make_ticket", by="human:Severin")
    code, out, _ = run("relay", "always")
    assert code == 0 and "Management may open new requests here (whole workspace)" in out
    code, out, _ = run("relay", "always", "--json")
    assert json.loads(out)["items"][0]["action"] == "make_ticket"


def test_take_back_also_stops_the_message_it_was_given_for(ws):
    relay._save_allows(
        ws,
        {
            "given": [
                {
                    "token": "ora_" + "y" * 22,
                    "peer": MGMT,
                    "kind": "start",
                    "key": "k",
                    "mode": "permanent",
                    "message_id": "m_start00000000001",
                    "used": False,
                },
            ],
            "received": [],
        },
    )
    first = {"id": "m_start00000000001", "type": "start", "from": MGMT, "body": {"key": "k"}}
    assert relay.allowed(ws, first) == "permanent"
    with msgtrust.as_person():
        grants.end(ws, grants.listing(ws)[0]["id"], by="human:Severin")
    assert relay.allowed(ws, first) is None


def test_a_workspace_wide_always_lets_a_v1_hand_over_run(ws):
    deleg = {
        "id": "m_deleg00000000003",
        "type": "delegate",
        "from": MGMT,
        "body": {"title": "t", "text": "x"},
    }
    assert relay.allowed(ws, deleg) is None
    with msgtrust.as_person():
        chat_only = grants.give(ws, MGMT, "make_ticket", f"chat:{CHAT}", by="human:Severin")
    assert relay.allowed(ws, deleg) is None  # a v1 hand-over has no chat: only the workspace scope fits
    with msgtrust.as_person():
        g = grants.give(ws, MGMT, "make_ticket", by="human:Severin")
    assert relay.allowed(ws, deleg) == "permanent"
    assert relay.allowed(ws, {**deleg, "from": "ws_fernscout1"}) is None
    assert relay.allowed(ws, {**deleg, "type": "start", "body": {"key": "k"}}) is None
    with msgtrust.as_person():
        grants.end(ws, g["id"], by="human:Severin")
        grants.end(ws, chat_only["id"], by="human:Severin")
    assert relay.allowed(ws, deleg) is None


# ---- ORCH-3980: an Always with an end time -------------------------------------------------------------


def test_live_leaves_out_a_grant_past_its_end_and_keeps_a_future_one():
    now = "2026-12-11T12:00:00Z"
    assert grants.live({"id": "g1", "expires_at": "2026-12-11T11:59:59Z"}, now) is False
    assert grants.live({"id": "g2", "expires_at": "2026-12-11T12:00:00Z"}, now) is False  # ends then
    assert grants.live({"id": "g3", "expires_at": "2026-12-11T12:00:01Z"}, now) is True
    assert grants.live({"id": "g4", "expires_at": "2027-01-01T00:00:00Z"}, now) is True
    assert grants.live({"id": "g5"}, now) is True  # no end time: lives until taken back
    assert grants.live({"id": "g6", "taken_back_at": "2026-12-10T00:00:00Z"}, now) is False


def test_live_reads_the_clock_when_no_time_is_given(monkeypatch):
    from orch import tickets

    monkeypatch.setattr(tickets, "now", lambda: "2026-12-11T12:00:00Z")
    assert grants.live({"expires_at": "2026-12-11T11:00:00Z"}) is False
    assert grants.live({"expires_at": "2026-12-11T13:00:00Z"}) is True

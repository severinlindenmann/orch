"""A model gateway the relay admin shares with this workspace (ORCH-4377): the relay refresh stores it as the admin
json key `gateway-<name>`; Usage adopts it as a gateway account by itself (first in the order, nothing typed), the
person may set limits and order but not the address, key or models, and when the admin takes the key back the
next refresh removes the key and Usage removes the account."""

import json

import pytest
from conftest import jrun
from test_gateway import _key_store_here, req

from orch_usage import gateway, routing, store

TOKEN = "gw-admin-key-0123456789abcdef"
LABEL = "mgmt (from your admin)"


def shared(kind="anthropic", token=TOKEN, url="https://ai.example.com"):
    v = {"kind": kind, "url": url, "token": token}
    if kind != "openai":
        v["models"] = {"opus": "claude-opus", "sonnet": "claude-sonnet", "haiku": "claude-haiku"}
    return v


@pytest.fixture
def admin(ws, monkeypatch, no_switcher):
    """Stands in for the relay refresh: set_admin replaces every admin key at once, as the refresh does."""
    from orch import keystore

    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    _key_store_here(monkeypatch)
    monkeypatch.setattr(gateway, "health_of", lambda cfg: {"ok": True, "state": "ok", "fact": "It answers."})

    def give(items):
        assert keystore.set_admin(ws, items) == []

    return give


def _admin_accounts(ws):
    return [a for a in store.load(ws)["accounts"] if a.get("admin")]


def test_a_shared_gateway_becomes_the_first_account_and_helpers_start_on_it(admin, ws):
    admin({"gateway-mgmt": shared()})
    ans = routing.decide(ws, req(ws))
    assert ans["go"] is True and ans["account"] == LABEL
    assert (
        ans["keyname"] == "gateway-mgmt"
    )  # the admin key itself: the start reads it right before the helper
    (a,) = _admin_accounts(ws)
    assert (
        a["label"] == LABEL
        and a["order"] == 1
        and a["gateway"] == {"keyname": "gateway-mgmt", "kind": "anthropic"}
    )
    text = json.dumps(store.load(ws))
    assert TOKEN not in text and "ai.example.com" not in text  # only the key's name is kept by Usage
    # asked again: still one account
    routing.decide(ws, req(ws))
    assert len(_admin_accounts(ws)) == 1


def test_revoking_removes_the_account_on_the_next_refresh(admin, ws, cli):
    admin({"gateway-mgmt": shared()})
    assert jrun(cli, "list")[0] == 0
    assert len(_admin_accounts(ws)) == 1
    admin({})  # the admin took the key back: the next refresh has no gateway-mgmt
    ans = routing.decide(ws, req(ws))
    assert ans.get("account") != LABEL
    assert _admin_accounts(ws) == []
    assert any("taken back by your admin" in r.get("what", "") for r in store.history(ws))
    # given again later: a fresh account
    admin({"gateway-mgmt": shared()})
    assert gateway.from_admin(ws)["added"] == [LABEL]


def test_the_person_sets_limits_and_order_but_never_the_address_or_key(admin, ws, cli, monkeypatch):
    admin({"gateway-mgmt": shared()})
    gateway.from_admin(ws)
    code, _, err = cli("limit", LABEL, "$50", "--json")
    assert code == 0, err
    (a,) = _admin_accounts(ws)
    assert a["rule"]["limits"][0]["value"] == 50
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("other-token\n"))
    code, out, err = cli("gateway", LABEL, "--url", "https://evil.example.com", "--token", "-", "--json")
    assert code != 0 and gateway.ADMIN_ONLY in (out + err)
    with pytest.raises(store.Refused, match="shared by your admin"):
        gateway.save(
            ws, "human:x", gateway.item(a["id"]), gateway.revision(ws), json.dumps({"models": {"opus": "x"}})
        )
    view = gateway.page_view(ws, a, {})
    assert view["admin"] is True and view["here"] is True


def test_a_person_who_removed_it_keeps_it_removed_while_the_key_stays(admin, ws, cli):
    admin({"gateway-mgmt": shared()})
    gateway.from_admin(ws)
    assert cli("remove", LABEL, "--json")[0] == 0
    gateway.from_admin(ws)
    (a,) = _admin_accounts(ws)
    assert a.get("removed") is True


def test_only_the_admins_own_key_counts(admin, ws):
    from orch import keystore

    admin({"gateway-mgmt": shared()})
    gateway.from_admin(ws)
    (a,) = _admin_accounts(ws)
    assert gateway.has_key(ws, a)
    # a workspace key of the same name shadows the admin's: not the admin's gateway any more
    keystore.add(ws, "gateway-mgmt", "json", json.dumps(shared(token="mine-0123456789abcdef")))
    assert not gateway.has_key(ws, a)
    assert gateway.from_admin(ws) == {"added": [], "removed": []}  # kept with its rules, just not usable
    keystore.remove(ws, "gateway-mgmt")
    assert gateway.has_key(ws, a)


def test_keys_that_are_not_gateways_are_left_alone(admin, ws):
    admin(
        {
            "gateway-broken": {
                "kind": "anthropic",
                "url": "http://ai.example.com",
                "token": TOKEN,
                "models": {"opus": "x"},
            },
            "gateway-text": "plain-token-0123456789",
            "OTHER_SECRET": "plain-token-0123456789",
            "gateway-": shared(),
        }
    )
    assert gateway.from_admin(ws) == {"added": [], "removed": []}
    assert _admin_accounts(ws) == []


def test_a_kind_change_by_the_admin_follows(admin, ws):
    admin({"gateway-mgmt": shared()})
    gateway.from_admin(ws)
    admin({"gateway-mgmt": shared(kind="foundry", url="https://res.services.ai.azure.com/anthropic")})
    gateway.from_admin(ws)
    (a,) = _admin_accounts(ws)
    assert a["gateway"]["kind"] == "foundry" and a["provider"] == gateway.PROVIDERS["foundry"]


def test_an_unreadable_key_store_changes_nothing(admin, ws, monkeypatch):
    admin({"gateway-mgmt": shared()})
    gateway.from_admin(ws)

    def broken(root):
        raise OSError("disk")

    monkeypatch.setattr("orch.keystore.list_keys", broken)
    assert gateway.from_admin(ws) == {"added": [], "removed": []}
    assert len(_admin_accounts(ws)) == 1  # never removed because the store could not be read

"""Gateway kinds and the failure policy in Usage (ORCH-3949): a gateway account has a kind (Databricks, any
Anthropic-style address, Microsoft Foundry, any OpenAI-style address) that picks its helper tool; right before a
start Usage asks the gateway whether it answers (no message, nothing spent); the workspace's gateway policy says
what then happens: direct (never a gateway), gateway (only gateways), fallback (gateway first, else the next
account, said on the ticket) or not set (in order; a gateway that does not answer holds the start)."""

import io
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import jrun
from test_gateway import TOKEN, StandIn, _key_store_here, req

from orch_usage import gateway, routing, store


@pytest.fixture
def standin():
    s = StandIn()
    yield s
    s.close()


@pytest.fixture
def add(cli, ws, standin, monkeypatch, no_switcher):
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper
    _key_store_here(monkeypatch)

    def go(label, *extra, url=None):
        monkeypatch.setattr("sys.stdin", io.StringIO(TOKEN + "\n"))
        return cli("gateway", label, "--url", url or standin.host, "--token", "-", "--json", *extra)

    return go


# ---- kinds ----------------------------------------------------------------------------------------------


def test_an_account_made_before_kinds_is_a_databricks_gateway():
    assert gateway.kind_of({"gateway": {"keyname": "usage-gateway-x"}}) == "databricks"
    assert gateway.kind_of({"gateway": {"keyname": "usage-gateway-x", "kind": "foundry"}}) == "foundry"


def test_an_anthropic_style_gateway_keeps_its_address_and_sends_no_databricks_header(add, ws, standin):
    from orch import gateway as core

    code, out, err = add("Team gateway", "--kind", "anthropic", url=standin.host + "/gw")
    assert code == 0, err
    acc = json.loads(out)["account"]
    assert acc["gateway"]["kind"] == "anthropic" and acc["provider"] == "gateway" and acc["tool"] == "claude"
    cfg = core.read(ws, acc["gateway"]["keyname"])
    assert cfg["kind"] == "anthropic" and cfg["url"] == standin.host + "/gw" and cfg["headers"] == {}


def test_a_foundry_gateway_is_a_microsoft_account_on_the_claude_tool(add, ws, standin):
    code, out, err = add(
        "Foundry EU", "--kind", "foundry", "--opus", "gw-opus-4-5", url=standin.host + "/anthropic"
    )
    assert code == 0, err
    acc = json.loads(out)["account"]
    assert acc["provider"] == "microsoft" and acc["tool"] == "claude" and acc["gateway"]["kind"] == "foundry"


def test_an_openai_style_gateway_runs_a_tool_that_speaks_it_and_needs_no_claude_models(add, ws, standin):
    from orch import gateway as core

    standin.listed = ["gw-gpt-a"]
    code, out, err = add("OpenAI-style", "--kind", "openai", url=standin.host + "/v1")
    assert code == 0, err
    acc = json.loads(out)["account"]
    assert acc["tool"] == "codex" and acc["gateway"]["kind"] == "openai"
    assert core.read(ws, acc["gateway"]["keyname"])["models"] == {}
    assert ("GET", "/v1/models") in standin.seen  # its own model list, one version deep


def test_the_kind_stays_when_it_is_set_again_and_cannot_be_changed(add, cli, ws, standin, monkeypatch):
    assert add("Team gateway", "--kind", "anthropic", url=standin.host + "/gw")[0] == 0
    assert add("Team gateway")[0] == 0  # set again: still anthropic, the address as given
    acc = store.load(ws)["accounts"][0]
    assert gateway.kind_of(acc) == "anthropic"
    code, out, err = add("Team gateway", "--kind", "foundry")
    assert code != 0 and "Remove it and add it again" in out + err


def test_only_a_databricks_gateway_signs_in_as_a_service_principal(add):
    code, out, err = add("Team gateway", "--kind", "anthropic", "--client-id", "abc")
    assert code != 0 and "Only a Databricks gateway" in out + err


def test_http_to_another_computer_is_refused_for_every_kind(add):
    for kind in gateway.KINDS:
        code, out, err = add("X " + kind, "--kind", kind, url="http://gw.example.test/v1")
        assert code != 0 and "https://" in out + err


# ---- the failure policy ---------------------------------------------------------------------------------


@pytest.fixture
def two(add, ws, standin, monkeypatch):
    """Two Anthropic-style gateways, A first (address .../a) and B (.../b); A's health answer is set by the test."""
    assert add("Gateway A", "--kind", "anthropic", url=standin.host + "/a")[0] == 0
    assert add("Gateway B", "--kind", "anthropic", url=standin.host + "/b")[0] == 0
    asked = []
    state = {"A": True}

    def health(cfg):
        asked.append(cfg["url"])
        if cfg["url"].endswith("/a") and not state["A"]:
            return {"ok": False, "state": "down", "fact": "127.0.0.1 could not be reached (refused)."}
        return {"ok": True, "state": "ok", "fact": "127.0.0.1 answers."}

    monkeypatch.setattr(gateway, "health_of", health)
    return state, asked


def _policy(cli, state):
    return jrun(cli, "gateway-policy", *([state] if state else []))[1]


def test_without_a_policy_a_gateway_that_does_not_answer_holds_the_start(two, ws):
    state, _ = two
    state["A"] = False
    ans = routing.decide(ws, req(ws))
    assert ans["go"] is False and ans["why"] == "Gateway A does not answer now: no answer."
    assert "127.0.0.1" not in ans["why"]  # the host never goes on the ticket


def test_fallback_starts_on_the_next_account_and_says_which_gateway_it_passed(two, ws, cli):
    state, _ = two
    assert _policy(cli, "fallback")["gateway_policy"] == "fallback"
    state["A"] = False
    ans = routing.decide(ws, req(ws))
    assert ans["go"] is True and ans["account"] == "Gateway B"
    assert ans["say"].startswith("Gateway A did not answer (no answer), so it")
    assert "127.0.0.1" not in ans["say"]


def test_a_short_answer_gets_its_gateway_by_the_same_policy(two, ws, cli):
    """#5817: a request with `answer` names the gateway or refuses, and holds and writes nothing."""
    state, asked = two
    short = {**req(ws), "ticket": "", "answer": True}
    before = store.load(ws)
    assert routing.decide(ws, short) == {"go": True}, "no policy: the tool's own sign-in, as before"
    assert asked == []
    _policy(cli, "gateway")
    first = routing.decide(ws, short)
    assert first["account"] == "Gateway A" and first["keyname"] == before["accounts"][0]["gateway"]["keyname"]
    state["A"] = False
    gateway.remember_health(ws, before["accounts"][0]["id"], None)
    assert routing.decide(ws, short)["account"] == "Gateway B"
    with store.change(ws) as (accounts, _):
        accounts[1]["on"] = False
    no = routing.decide(ws, short)
    assert no["go"] is False and "Gateway A did not answer" in no["why"] and "127.0.0.1" not in no["why"]
    assert not routing._held_path(ws).exists(), "nothing waits in line for a short answer"
    _policy(cli, "fallback")
    assert routing.decide(ws, short) == {"go": True}


def test_direct_never_picks_a_gateway(two, ws, cli):
    _policy(cli, "direct")
    assert "keyname" not in routing.decide(ws, req(ws))


def test_gateway_only_waits_when_no_gateway_answers(two, ws, cli, monkeypatch):
    _policy(cli, "gateway")
    monkeypatch.setattr(
        gateway,
        "health_of",
        lambda cfg: {"ok": False, "state": "busy", "fact": "127.0.0.1 is at its rate limit (429)."},
    )
    ans = routing.decide(ws, req(ws))
    assert ans["go"] is False and "Gateway A did not answer" in ans["why"]


def test_off_brings_back_the_order(two, ws, cli):
    _policy(cli, "direct")
    assert _policy(cli, "off")["gateway_policy"] is None
    assert routing.decide(ws, req(ws))["account"] == "Gateway A"


def test_a_helper_cannot_change_the_policy(two, cli, monkeypatch):
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: "claude")
    monkeypatch.setenv("ORCH_RUN", "r_x")
    code = cli("gateway-policy", "direct", "--by", "agent:claude")[0]
    assert code != 0


def test_a_gateway_that_answered_is_not_asked_again_for_a_minute_and_a_failure_is_not_kept(two, ws):
    state, asked = two
    at = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    routing.decide(ws, req(ws), at=at)
    routing.decide(ws, req(ws), at=at + timedelta(seconds=30))
    assert len(asked) == 1
    routing.decide(ws, req(ws), at=at + timedelta(seconds=61))
    assert len(asked) == 2
    state["A"] = False
    asked.clear()
    a_id = next(x["id"] for x in store.load(ws)["accounts"] if x["label"] == "Gateway A")
    gateway.remember_health(ws, a_id, None)
    routing.decide(ws, req(ws), at=at + timedelta(seconds=62))
    assert a_id not in gateway.last_health(ws)
    state["A"] = True
    routing.decide(ws, req(ws), at=at + timedelta(seconds=63))
    assert len(asked) == 2  # asked again right after the failure


def test_the_health_file_holds_times_only(two, ws):
    routing.decide(ws, req(ws))
    data = gateway.last_health(ws)
    assert data and all(isinstance(v, float) for v in data.values())
    assert TOKEN not in json.dumps(data)


def test_gateway_only_never_falls_back_to_a_subscription_when_no_gateway_is_here(ws, cli, no_switcher):
    _policy(cli, "gateway")
    ans = routing.decide(ws, req(ws))
    assert ans["go"] is False and "allows only model gateways" in ans["why"]


def test_a_service_principal_on_an_existing_non_databricks_gateway_is_refused(add, standin):
    assert add("Team gateway", "--kind", "anthropic", url=standin.host + "/gw")[0] == 0
    code, out, err = add("Team gateway", "--client-id", "abc")
    assert code != 0 and "Only a Databricks gateway" in out + err


def test_an_openai_style_gateway_cannot_promise_an_allow_list(add, standin):
    standin.listed = ["gw-gpt-a"]
    code, out, err = add("OpenAI-style", "--kind", "openai", "--allow", "gw-gpt-a", url=standin.host + "/v1")
    assert code != 0 and "picks its model itself" in out + err


def test_a_held_start_is_asked_again_a_minute_later(two, ws):
    state, _ = two
    state["A"] = False
    at = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    ans = routing.decide(ws, req(ws), at=at)
    assert ans["go"] is False and ans["until"] == "2026-12-17T10:01:00Z"


def test_a_gateway_that_stays_down_is_one_warning(two, ws):
    """ORCH-4909: its `until` is only when the start is asked again; a look must not write 'room again' and a new
    warning every minute."""
    state, _ = two
    state["A"] = False
    at = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    routing.decide(ws, req(ws), at=at)
    routing.settle(ws, at + timedelta(minutes=3))
    assert list(routing.held(ws))
    state["A"] = True
    routing.settle(ws, at + timedelta(minutes=4))
    assert routing.held(ws) == {}


def test_setting_a_gateway_again_forgets_its_last_health(two, ws, add, standin):
    routing.decide(ws, req(ws))
    a_id = next(x["id"] for x in store.load(ws)["accounts"] if x["label"] == "Gateway A")
    assert a_id in gateway.last_health(ws)
    assert add("Gateway A", url=standin.host + "/a2")[0] == 0
    assert a_id not in gateway.last_health(ws)

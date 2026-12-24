"""One-time connect codes (ORCH-4461): another computer joins the relay with no copied key file."""

import io
import json
import urllib.error

import pytest
from fakes import ADMIN_TOKEN, WS, make_admin, make_relay

from orch import net, secretscan, signkey

CODE = "orcc_" + "C" * 43


@pytest.fixture(autouse=True)
def _on(proj, run):
    assert run("addon", "add", "relay", "--yes")[0] == 0


@pytest.fixture
def rel():
    r = make_relay()
    r.redeemed, r.answers = [], []

    def redeem(m, q, body):
        req = json.loads(body)
        r.redeemed.append(req)
        if r.answers:
            return r.answers.pop(0)
        r.token = req["token"]
        return 200, {"workspace": WS, "name": "Remote"}

    r.route("POST", "/v1/connect", redeem)
    r.start()
    yield r
    r.stop()


@pytest.fixture
def adm(monkeypatch):
    a = make_admin("orn_" + "B" * 43)
    a.code = CODE
    monkeypatch.setenv("ORCH_RELAY_ADMIN_TOKEN", ADMIN_TOKEN)
    yield a
    a.stop()


def use(run, monkeypatch, url, code=CODE):
    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    return run("relay", "connect", url, "--code")


def test_the_other_computer_makes_its_own_keys(proj, run, rel, monkeypatch):
    code, out, err = use(run, monkeypatch, rel.url)
    assert code == 0, err
    cfg = json.loads((proj / ".orch/secrets/relay.json").read_text())
    assert cfg == {"url": rel.url, "workspace": WS, "token": rel.redeemed[0]["token"]}
    assert rel.sign_key == signkey.b64url(signkey.public_key(proj))  # registered, made here
    assert CODE not in out + err and cfg["token"] not in out + err
    assert not (proj / ".orch/secrets/relay-code.json").exists()


def test_a_lost_answer_is_asked_for_again_with_the_same_key(proj, run, rel, monkeypatch):
    rel.answers = [(502, {})]
    code, _, err = use(run, monkeypatch, rel.url)
    assert code == 2 and "same code" in err
    assert not (proj / ".orch/secrets/relay.json").exists()
    assert use(run, monkeypatch, rel.url)[0] == 0
    first, second = rel.redeemed
    assert first == second


def test_an_ended_code_says_so_and_keeps_nothing(proj, run, rel, monkeypatch):
    rel.answers = [
        (410, {"error": "gone", "message": "This connect code was already used. Ask for a new one."})
    ]
    code, _, err = use(run, monkeypatch, rel.url)
    assert code == 2 and "Ask for a new one" in err
    assert not list((proj / ".orch/secrets").glob("relay*.json"))
    rel.answers = [(404, {"error": "not_found", "message": "No such route."})]
    assert "does not know connect codes" in use(run, monkeypatch, rel.url)[2]


def test_the_code_goes_only_to_a_safe_address(proj, run, rel, monkeypatch):
    code, _, err = use(run, monkeypatch, "http://relay.example.com")
    assert code == 2 and "https" in err
    assert "whole connect code" in use(run, monkeypatch, rel.url, "orcc_short")[2]
    assert "only the relay's address" in run("relay", "connect", rel.url, "--code", "--workspace", WS)[2]
    assert rel.redeemed == []


def test_a_code_is_a_secret():
    assert secretscan.find(f"my code {CODE}")


def test_invite_code_prints_the_lines_for_the_other_computer(proj, run, adm):
    code, out, err = run("relay", "invite", "Remote", "--code", "--group", "Team", "--admin-url", adm.url)
    assert code == 0, err
    assert adm.made == [{"name": "Remote", "description": "", "tags": [], "group": "grp_team0001"}]
    assert adm.code_calls == [(f"/admin/api/workspaces/{WS}/connect-code", {"move": False})]
    assert "orch relay connect https://relay.example.com --code" in out and out.count(CODE) == 1
    assert ADMIN_TOKEN not in out + err
    assert not (proj / ".orch/secrets/relay.json").exists()  # this folder stays as it was


def test_invite_code_moves_a_workspace_by_name_or_id(proj, run, adm):
    adm.workspaces = [
        {"id": WS, "name": "Remote"},
        {"id": "ws_two", "name": "Twin"},
        {"id": "ws_3", "name": "Twin"},
    ]
    for who in ("Remote", WS):
        code, out, err = run("relay", "invite", who, "--code", "--move", "--admin-url", adm.url)
        assert code == 0 and "old computer is disconnected" in out, err
    assert adm.made == [] and adm.code_calls[-1][1] == {"move": True}
    for who, why in (("Twin", "more than one"), ("Nobody", "no workspace Nobody")):
        code, _, err = run("relay", "invite", who, "--code", "--move", "--admin-url", adm.url)
        assert code == 2 and why in err


def test_invite_code_on_an_older_relay_takes_the_workspace_back(proj, run, adm):
    adm.code = None
    code, _, err = run("relay", "invite", "Remote", "--code", "--admin-url", adm.url)
    assert code == 2 and "too old" in err and "taken back" in err
    assert adm.deleted == [WS]


def test_invite_needs_one_place(proj, run, adm):
    for more in ([], ["--code", "--folder", "x"], ["--folder", "x", "--move"]):
        code, _, err = run("relay", "invite", "Remote", *more, "--admin-url", adm.url)
        assert code == 2 and "--folder" in err and "--code" in err
    assert adm.made == []


def test_orch_5547_a_replaced_computer_is_told_the_relay_refuses_it(proj, run, rel, monkeypatch):
    assert use(run, monkeypatch, rel.url)[0] == 0
    assert "Connected to" in run("relay", "status")[1]
    rel.token = "orn_" + "Z" * 43  # another computer used a connect code: this one's token is no longer good
    code, out, _ = run("relay", "status")
    assert code == 0 and "does not accept this computer's sign-in any more" in out
    assert "Can't reach" not in out and "go out by themselves" not in out
    assert "check again later" not in out and "orch relay connect <address> --code" in out
    st = json.loads(run("relay", "status", "--json")[1])
    assert st["reachable"] is False and st["refused"] is True

    def no_answer(*args, **kwargs):
        raise urllib.error.URLError(ConnectionRefusedError())

    monkeypatch.setattr(net, "_send", no_answer)  # no answer at all: waiting does help
    out = run("relay", "status")[1]
    assert "Can't reach" in out and "sign-in" not in out

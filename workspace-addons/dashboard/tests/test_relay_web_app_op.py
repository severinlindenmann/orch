"""ORCH-4190: Settings > Relay, the Web app row. The row reads the answer the relay last gave (no network) and shows
only when the relay admin turned the Web app on here or this workspace turned it off. One click (`relay.web_app`)
turns it off for this workspace alone, or on again, in this process through orch.relay."""

import pytest
from orch import relay
from orch.errors import Refused

from orch_dashboard import actions, data, mobile

ON = {
    "on": True,
    "by": "admin",
    "at": "2026-12-14T09:30:00Z",
    "off_here": False,
    "url": "https://relay.example.org/app",
}
# the relay's real answer after an off here: `on` is the admin's switch and stays on (ORCH-5464)
OFF = {**ON, "off_here": True, "workspace_off": True, "workspace_off_at": "2026-12-14T10:00:00Z"}


def _keep(root, state):
    relay.note_web_app(root, {"web_app": state})


def test_no_row_for_a_relay_without_the_web_app(tmp_path):
    assert mobile.web_app_detail(tmp_path, "relay") is None
    _keep(tmp_path, {**ON, "on": False})  # not turned on by the admin, not turned off here
    assert mobile.web_app_detail(tmp_path, "relay") is None


def test_the_row_says_day_and_address_without_https(tmp_path):
    _keep(tmp_path, ON)
    assert mobile.web_app_detail(tmp_path, "relay") == {
        "on": True,
        "off_here": False,
        "at": "2026-12-14",
        "address": "relay.example.org/app",
    }
    _keep(tmp_path, OFF)
    assert mobile.web_app_detail(tmp_path, "relay")["off_here"] is True


@pytest.mark.parametrize("older", [False, True])
def test_after_an_off_the_row_is_off_with_the_relays_real_answer(tmp_path, monkeypatch, older):
    """The page shows "Off for this workspace" and "Turn on again" from off_here. older: a relay that says only
    workspace_off, without the address."""
    answer = {k: v for k, v in OFF.items() if not older or k not in ("off_here", "url")}
    monkeypatch.setattr(relay, "_api", lambda *a, **k: (200, answer))
    code, _, out = actions.run_op(tmp_path, "orch", "relay.web_app", {"off": True}, session=True)
    assert code == 200 and out["off_here"] is True
    assert out["address"] == ("" if older else "relay.example.org/app")
    assert mobile.web_app_detail(tmp_path, "relay") == out


def test_only_the_relay_has_the_row(tmp_path):
    _keep(tmp_path, ON)
    assert mobile.web_app_detail(tmp_path, "publish") is None


def test_the_connection_detail_carries_the_row_only_when_connected(tmp_path):
    (tmp_path / ".orch" / "secrets").mkdir(parents=True)
    (tmp_path / ".orch" / "secrets" / "relay.json").write_text('{"url": "https://relay.example.org"}')
    assert "web_app" not in data._addon_detail(tmp_path, "relay")
    _keep(tmp_path, ON)
    assert data._addon_detail(tmp_path, "relay")["web_app"]["on"] is True


@pytest.mark.parametrize("off", [True, False])
def test_one_click_asks_the_relay(tmp_path, monkeypatch, off):
    seen = []

    def put(root, value):
        seen.append(value)
        _keep(root, OFF if value else ON)
        return OFF if value else ON

    monkeypatch.setattr(relay, "web_app_off", put)
    code, msg, out = actions.run_op(tmp_path, "orch", "relay.web_app", {"off": off}, session=True)
    assert (code, msg) == (200, "") and seen == [off]
    assert out["off_here"] is off and out["address"] == "relay.example.org/app"


def test_watch_only_asks_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(relay, "web_app_off", lambda *a: pytest.fail("the relay was asked"))
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(tmp_path, "orch", "relay.web_app", {"off": True})


@pytest.mark.parametrize("args", [{}, {"off": "yes"}, {"off": 1}, {"off": True, "x": 1}, "off"])
def test_bad_arguments_are_refused(tmp_path, monkeypatch, args):
    monkeypatch.setattr(relay, "web_app_off", lambda *a: pytest.fail("the relay was asked"))
    with pytest.raises(actions.BadRequest):
        actions.run_op(tmp_path, "orch", "relay.web_app", args, session=True)


def test_a_refusal_of_the_relay_is_one_plain_line(tmp_path, monkeypatch):
    def refuse(root, off):
        raise Refused("The relay refused this.")

    monkeypatch.setattr(relay, "web_app_off", refuse)
    code, msg, out = actions.run_op(tmp_path, "orch", "relay.web_app", {"off": True}, session=True)
    assert (code, msg, out) == (422, "The relay refused this.", None)


def test_only_the_owner_turns_the_web_app_off_or_on(tmp_path):
    # a token-login browser is never the owner: the switch says who can reach this workspace from outside
    tok = actions.REQUEST_PERSON.set("human:pw.p_guest")
    try:
        with pytest.raises(actions.NeedsPerson):
            actions.run_op(tmp_path, None, "relay.web_app", {"off": False}, session=True)
    finally:
        actions.REQUEST_PERSON.reset(tok)

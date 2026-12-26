"""ORCH-4190: the relay's Web app. whoami says whether the relay admin turned it on for this workspace; the
answer is kept for the dashboard, and `web_app_off` turns it off (or on again) for this workspace alone."""

from __future__ import annotations

import pytest

from orch import relay
from orch.errors import Refused

ON = {
    "on": True,
    "by": "admin",
    "at": "2026-12-14T09:30:00Z",
    "off_here": False,
    "url": "https://relay.example.org/app",
}


def _api(monkeypatch, answers):
    calls = []

    def api(root, method, path, body=None, timeout=60, name=None):
        calls.append((method, path, body))
        return 200, answers(method, path, body)

    monkeypatch.setattr(relay, "_api", api)
    return calls


def test_whoami_keeps_the_web_app_of_the_relay(tmp_path, monkeypatch):
    _api(monkeypatch, lambda m, p, b: {"workspace": "ws_x", "web_app": ON})
    assert relay.whoami(tmp_path)["web_app"] == ON
    assert relay.web_app_state(tmp_path) == ON


def test_an_older_relay_has_no_web_app_and_nothing_is_kept(tmp_path, monkeypatch):
    _api(
        monkeypatch, lambda m, p, b: {"web_app": ON} if p == "/v1/whoami" and not b else {"workspace": "ws_x"}
    )
    relay.whoami(tmp_path)
    assert relay.web_app_state(tmp_path) == ON
    monkeypatch.setattr(relay, "_api", lambda *a, **k: (200, {"workspace": "ws_x"}))
    relay.whoami(tmp_path)
    assert relay.web_app_state(tmp_path) is None


def test_a_strange_web_app_is_not_kept(tmp_path, monkeypatch):
    _api(monkeypatch, lambda m, p, b: {"web_app": {"on": "yes", "url": 5}})
    relay.whoami(tmp_path)
    assert relay.web_app_state(tmp_path) is None


def test_off_here_puts_to_the_relay_and_keeps_the_answer(tmp_path, monkeypatch):
    off = {**ON, "on": False, "off_here": True}
    calls = _api(monkeypatch, lambda m, p, b: off)
    assert relay.web_app_off(tmp_path, True) == off
    assert calls == [("PUT", "/v1/me/web-app", {"off": True})]
    assert relay.web_app_state(tmp_path) == off


# what a relay answers after this workspace's own off: `on` is the admin's switch and stays on (ORCH-5464)
OLD_RELAY_OFF = {
    "on": True,
    "by": "admin",
    "at": "2026-12-14T09:30:00Z",
    "workspace_off": True,
    "workspace_off_at": "2026-12-14T10:00:00Z",
}


def test_an_older_relay_that_says_only_workspace_off_is_read_as_off(tmp_path, monkeypatch):
    _api(monkeypatch, lambda m, p, b: OLD_RELAY_OFF)
    assert relay.web_app_off(tmp_path, True)["off_here"] is True
    assert relay.web_app_state(tmp_path)["off_here"] is True
    _api(monkeypatch, lambda m, p, b: {"web_app": {**OLD_RELAY_OFF, "workspace_off": False}})
    relay.whoami(tmp_path)
    assert relay.web_app_state(tmp_path)["off_here"] is False


def test_on_again_sends_off_false(tmp_path, monkeypatch):
    calls = _api(monkeypatch, lambda m, p, b: ON)
    assert relay.web_app_off(tmp_path, False)["on"] is True
    assert calls[0][2] == {"off": False}


@pytest.mark.parametrize("bad", [None, "yes", 1])
def test_only_a_true_or_false_is_sent(tmp_path, monkeypatch, bad):
    calls = _api(monkeypatch, lambda m, p, b: ON)
    with pytest.raises(Refused):
        relay.web_app_off(tmp_path, bad)
    assert calls == []


def test_an_answer_without_web_app_is_refused(tmp_path, monkeypatch):
    _api(monkeypatch, lambda m, p, b: {"ok": True})
    with pytest.raises(Refused):
        relay.web_app_off(tmp_path, True)

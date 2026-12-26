"""ORCH-5547: the relay accepts this computer no more (the workspace moved to another one). Settings, Relay says so and
asks for a new text instead of "Connected", and the open page hears it at once."""

from pathlib import Path

from orch import relay

from orch_dashboard import data, events


def _connect(root: Path) -> None:
    (root / ".orch" / "secrets").mkdir(parents=True)
    (root / ".orch" / "secrets" / "relay.json").write_text('{"url": "https://relay.example.org"}')


def test_a_refused_connection_is_not_called_connected(tmp_path):
    _connect(tmp_path)
    detail = data._addon_detail(tmp_path, "relay")
    assert detail["connected"] is True and "refused" not in detail
    rev = events.Revisions(tmp_path)
    before = rev.fingerprint()
    relay._set_key_refused(tmp_path, relay.KEY_REFUSED)
    detail = data._addon_detail(tmp_path, "relay")
    assert detail["connected"] is False and detail["refused"] == relay.KEY_REFUSED
    assert detail["address"] == "https://relay.example.org"
    assert rev.fingerprint() != before, "the open page is told at once"
    relay._set_key_refused(tmp_path, None)
    assert data._addon_detail(tmp_path, "relay")["connected"] is True
    assert rev.fingerprint() == before


def test_only_the_relay_is_asked(tmp_path):
    _connect(tmp_path)
    (tmp_path / ".orch" / "secrets" / "publish.json").write_text('{"url": "https://publish.example.org"}')
    relay._set_key_refused(tmp_path, relay.KEY_REFUSED)
    assert data._addon_detail(tmp_path, "publish")["connected"] is True


def test_each_workspace_has_its_rule_and_a_change_reaches_the_open_page(tmp_path):
    """ORCH-6262: Settings > Relay reads the rule from the Always list, an older standing allow included."""
    import json

    _connect(tmp_path)
    skill = tmp_path / ".agents" / "skills" / "orch-relay"
    skill.mkdir(parents=True)
    rows = [
        {"id": "ws_fernscout1", "name": "Fernscout", "accepts_from": {"text": True}},
        {"id": "ws_kitchen001", "name": "Kitchen", "online": True},
        {"name": "No id"},
    ]
    (skill / "workspaces.json").write_text(json.dumps({"self": "ws_abcdefghij", "workspaces": rows}))
    rev = events.Revisions(tmp_path)
    before = rev.fingerprint()
    old = {
        "token": "ora_x0000000000000000000",
        "peer": "ws_kitchen001",
        "kind": "delegate",
        "mode": "permanent",
    }
    relay.edit_allows(tmp_path, lambda a: a["given"].append(old))
    fern, kitchen, odd = data._addon_detail(tmp_path, "relay")["workspaces"]
    assert (fern["starts"], fern["may_ask"], fern["grants"]) == (False, True, [])
    assert (kitchen["starts"], kitchen["may_ask"], len(kitchen["grants"])) == (True, False, 1)
    assert odd == {"name": "No id", "online": False}
    assert "ora_" not in repr(kitchen), "never a token"
    assert rev.fingerprint() != before

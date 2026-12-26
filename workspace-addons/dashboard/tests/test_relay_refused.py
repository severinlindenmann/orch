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

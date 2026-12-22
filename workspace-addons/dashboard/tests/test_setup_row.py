"""ORCH-4729: the dashboard's row in the setup check: only while other computers may open it."""

from orch_dashboard import cli, remote


def test_no_row_while_it_is_off(monkeypatch, tmp_path):
    monkeypatch.setattr(remote, "settings", lambda root: None)
    assert cli._setup_row(tmp_path) == {}


def test_the_address_or_what_is_missing(monkeypatch, tmp_path):
    s = {"listen": "0.0.0.0", "port": 8791, "name": "my-server", "url": None}
    monkeypatch.setattr(remote, "settings", lambda root: s)
    r = cli._setup_row(tmp_path)
    assert r["ok"] is True and "http://my-server:8791" in r["fact"]
    s["name"] = None
    assert cli._setup_row(tmp_path)["ok"] is False


def test_a_setting_that_cannot_be_used(monkeypatch, tmp_path):
    def bad(root):
        raise remote.Invalid("Remote listening needs a fixed port: set listen_port.")

    monkeypatch.setattr(remote, "settings", bad)
    assert "listen_port" in cli._setup_row(tmp_path)["next"]

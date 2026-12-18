"""ORCH-4249: relay calls name this workspace's running dashboard port (X-Orch-Local-Port), so the person's
own browser on the relay web app can link to it on this computer. No dashboard, another workspace's
dashboard or a link that is not to this computer: no header, and the call still goes."""

from pathlib import Path

from orch import net, relay, services


def _running(monkeypatch, entries):
    monkeypatch.setattr(services, "running", lambda strict=False: entries)


def test_own_dashboard_port_is_sent(monkeypatch, tmp_path: Path):
    _running(
        monkeypatch, [{"workspace": str(tmp_path), "addon": "dashboard", "url": "http://127.0.0.1:64381/"}]
    )
    assert relay.local_port(tmp_path) == 64381
    h = relay._headers(tmp_path, {"workspace": "ws_a", "token": "k"})
    assert h["X-Orch-Local-Port"] == "64381"
    assert h["Authorization"] == "Bearer k"


def test_no_port_without_an_own_page(monkeypatch, tmp_path: Path):
    other = tmp_path / "other"
    _running(
        monkeypatch,
        [
            {"workspace": str(other), "addon": "dashboard", "url": "http://127.0.0.1:64381/"},
            {"workspace": str(tmp_path), "addon": "watcher"},
        ],
    )
    assert relay.local_port(tmp_path) is None
    assert "X-Orch-Local-Port" not in relay._headers(tmp_path, {"workspace": "ws_a", "token": "k"})


def test_only_links_to_this_computer_in_range(monkeypatch, tmp_path: Path):
    for url in ("https://example.com:8443/", "http://127.0.0.1:80/", "http://127.0.0.1:99999/", None):
        _running(monkeypatch, [{"workspace": str(tmp_path), "addon": "dashboard", "url": url}])
        assert relay.local_port(tmp_path) is None, url


def test_broken_running_list_never_fails_the_call(monkeypatch, tmp_path: Path):
    def boom(strict=False):
        raise OSError("locked")

    monkeypatch.setattr(services, "running", boom)
    seen = {}

    def call_json(method, url, hdrs, body, timeout):
        seen.update(hdrs)
        return 200, {"ok": True}

    monkeypatch.setattr(
        relay, "_cfg", lambda root: {"url": "https://relay.test", "workspace": "ws_a", "token": "k"}
    )
    monkeypatch.setattr(net, "call_json", call_json)
    assert relay._call(tmp_path, "GET", "/v1/whoami", None, 5) == (200, {"ok": True})
    assert "X-Orch-Local-Port" not in seen
    assert seen["X-Orch-Workspace"] == "ws_a"


def test_first_page_by_name_like_orch_start(monkeypatch, tmp_path: Path):
    _running(
        monkeypatch,
        [
            {"workspace": str(tmp_path), "addon": "zeta", "url": "http://127.0.0.1:64390/"},
            {"workspace": str(tmp_path), "addon": "alpha", "url": "http://127.0.0.1:64381/"},
        ],
    )
    assert relay.local_port(tmp_path) == 64381

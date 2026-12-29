"""ORCH-5419: `orch login --status` and `--setup` never send a person to an address the running dashboard
could not open, and they say the address `remote on` without --name listens on."""

import argparse
import json
import os

import pytest

from orch import cli_status, config, pagelaunch, signin
from orch.errors import Refused

FACT = "The dashboard could not listen on 100.64.0.7:8791 for other computers: x (pid 1) already uses it."
NEXT = "Stop that program or choose another port, then restart the dashboard: orch stop, then orch start."


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch" / "run" / "dashboard").mkdir(parents=True)
    for key, value in (("listen", "100.64.0.7"), ("listen_port", 8791), ("listen_name", "studio")):
        config.set_key(root, "dashboard", key, value)
    _record(root, os.getpid())
    monkeypatch.setattr(cli_status, "_relay_door", lambda r: None)
    monkeypatch.setattr(signin, "setup_link", lambda r: "tok")
    return root


def _record(root, pid):
    path = root / ".orch" / "run" / "dashboard" / "server.json"
    path.write_text(json.dumps({"pid": pid}), encoding="utf-8")


def _problem(root, address="100.64.0.7", pid=None):
    row = {"address": address, "port": 8791, "fact": FACT, "next": NEXT}
    path = root / ".orch" / "run" / "dashboard" / "problems.json"
    path.write_text(json.dumps({"pid": pid or os.getpid(), "problems": [row]}), encoding="utf-8")


def _setup(root, capsys):
    cli_status._setup(argparse.Namespace(json=False), root)
    return capsys.readouterr().out


def test_status_and_setup_say_the_address_did_not_open(ws, capsys, monkeypatch):
    open_lines, open_setup = cli_status.login_lines(ws), _setup(ws, capsys)
    _problem(ws)
    line = cli_status.login_lines(ws)[1]
    assert line == f"Network address: http://studio:8791 does not open on other devices now. {FACT} {NEXT}"
    monkeypatch.setattr(signin, "setup_link", lambda r: pytest.fail("no setup link for a closed address"))
    with pytest.raises(Refused) as no:
        _setup(ws, capsys)
    assert str(no.value) == (
        "No setup link: other devices cannot open the dashboard now."
        f" {FACT} {NEXT} Then run orch login --setup again."
    )
    monkeypatch.setattr(signin, "setup_link", lambda r: "tok")
    # an earlier process's problem and an older setting's extra 127.0.0.1 socket change nothing
    for other in ({"pid": 1}, {"address": "127.0.0.1"}):
        _problem(ws, **other)
        assert cli_status.login_lines(ws) == open_lines and _setup(ws, capsys) == open_setup


def test_a_stopped_dashboard_says_nothing(ws):
    open_lines = cli_status.login_lines(ws)
    _record(ws, 2**22 + 1)  # no such process
    _problem(ws, pid=2**22 + 1)
    assert cli_status.login_lines(ws) == open_lines


def test_behind_a_gateway_the_local_socket_is_the_address(ws):
    config.set_key(ws, "dashboard", "listen", "127.0.0.1")
    config.set_key(ws, "dashboard", "listen_url", "https://dash.example")
    _problem(ws, address="127.0.0.1")
    assert "does not open on other devices now" in cli_status.login_lines(ws)[1]


def test_without_a_name_the_one_listen_address_is_said(ws, capsys):
    config.set_key(ws, "dashboard", "listen_name", None)
    assert "open http://100.64.0.7:8791 on the other device" in cli_status.login_lines(ws)[1]
    assert "http://100.64.0.7:8791/#setup=tok" in _setup(ws, capsys)
    for several in ("0.0.0.0", "127.0.0.1", "not an address"):
        config.set_key(ws, "dashboard", "listen", several)
        assert pagelaunch.remote_base(ws, "dashboard") is None

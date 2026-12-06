"""ORCH-3034 (Login 4): `orch dashboard token new|list|revoke` is retired. Every form says how to sign in now and
makes, lists or changes nothing."""

import json

import pytest

pytest.importorskip("orch")

from orch import home as home_mod
from orch import tickets

from orch_dashboard import cli


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A test workspace with a test orch home (never the real one)."""
    from orch import addons

    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    return root


@pytest.mark.parametrize(
    "argv",
    [
        ["token"],
        ["token", "new"],
        ["token", "list"],
        ["token", "revoke", "abcd1234"],
        ["token", "new", "--label", "x"],
    ],
)
def test_every_token_command_is_retired(ws, capsys, argv):
    assert cli.main(["--dir", str(ws), *argv]) == 2
    err = capsys.readouterr().err
    assert "orch dashboard token was retired" in err and "orch login" in err and "odt_" not in err
    assert not (home_mod.key_dir(ws) / "dashboard-tokens.json").exists()


def test_the_retired_answer_is_json_with_json(ws, capsys):
    assert cli.main(["--dir", str(ws), "token", "new", "--json"]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "error": "retired",
        "text": cli.RETIRED_TEXT.format("orch dashboard token"),
    }


def test_no_help_names_a_retired_command(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "token" not in out
    with pytest.raises(SystemExit):
        cli.main(["remote", "--help"])
    out = capsys.readouterr().out
    assert "link" not in out and "bookmark" not in out
    with pytest.raises(SystemExit):
        cli.main(["open", "--help"])
    assert "--print" not in capsys.readouterr().out

"""Bugs found by reading, second round (ORCH-5035 was the first). Each test failed before its fix."""

# ruff: noqa: F811  (the fixtures clock and orch come from test_watch)

import json

from conftest import jrun
from test_watch import T0, _check, _make_failing, _state, clock, orch  # noqa: F401  (fixtures)


def test_a_restart_the_computer_refuses_with_its_own_error_is_asked_again(
    cli, fake, ws, clock, orch, monkeypatch
):
    """The person answers Restart and the computer's own error stops it (an entry that can not be written, a tool
    that is not there): the answer was used up, the whole check failed for every service after it and orch never asked
    again while the service kept failing. Now it is the same as a refused answer: said on the ticket, asked again."""
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Restart")

    def broken(spec):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(fake, "restart", broken)
    clock["t"] = T0 + 300
    res = _check(cli)
    assert "Could not restart Budget guard" in res["did"]
    logs = [c for c in orch.calls() if c["args"][0] == "log"]
    assert logs and "Permission denied" not in json.dumps(logs)  # the computer's words stay off the ticket
    assert len(orch.asks()) == 2
    q = _state(ws)["watch"]["question"]
    assert q["open"] is True and q["id"] != "q1"


def test_one_log_that_can_not_be_read_does_not_take_the_page_down(cli, monkeypatch):
    """A log the person may not read (an adopted job's log owned by another user, a protected folder) raised
    PermissionError out of the page: `orch services view` gave an error for every service instead of the list."""
    from orch_services import cli as services_cli

    code, out = jrun(
        cli, "add", "Budget guard", "--id", "budget", "--", "python3", "-m", "http.server", "8000"
    )
    assert code == 0, out

    def denied(root, path, lines):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(services_cli, "tail_masked", denied)
    code, out, _ = cli("view", "--json")
    assert code == 0, out
    items = [i for g in json.loads(out)["blocks"][0]["groups"] for i in g["items"]]
    assert [i["id"] for i in items] == ["budget"]

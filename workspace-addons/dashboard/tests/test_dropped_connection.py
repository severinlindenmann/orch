"""ORCH-6621: a browser that closes a connection leaves no traceback in the dashboard's log (on Windows every closed
tab wrote one: 156 in a single walk through the pages). Any other failure still is written."""

from __future__ import annotations

import pytest

from orch_dashboard import server


def _said(cls, error: BaseException, capfd) -> str:
    try:
        raise error
    except type(error):
        cls.handle_error(cls.__new__(cls), None, ("127.0.0.1", 50000))
    return capfd.readouterr().err


@pytest.mark.parametrize("cls", [server._Server, server._RemoteServer])
@pytest.mark.parametrize(
    "error", [ConnectionAbortedError(10053, "aborted"), ConnectionResetError(), BrokenPipeError()]
)
def test_a_closed_connection_is_not_written(cls, error, capfd):
    assert _said(cls, error, capfd) == ""


@pytest.mark.parametrize("cls", [server._Server, server._RemoteServer])
def test_any_other_failure_is_written(cls, capfd):
    assert "ValueError: broken page" in _said(cls, ValueError("broken page"), capfd)

"""ORCH-6942: a refused file upload whose answer is lost must not say publish is unreachable."""

from __future__ import annotations

import os
import sys

import pytest
import test_publish_deploy_answer as deploy

from orch import publish
from orch.errors import Refused

BUSY, SIZE = deploy.BUSY, 8 * 1024 * 1024
ws, server = deploy.ws, deploy.server  # its fixtures: the same made-up publish server


@pytest.fixture
def files(server, monkeypatch):
    monkeypatch.setattr(server, "do_POST", deploy._Server.do_PUT, raising=False)
    who = {"rights": {"raw": True}, "raw_max_mb": 100}
    monkeypatch.setattr(server, "do_GET", lambda self: self._say(200, who))
    return server


def _file(ws, size=SIZE):
    f = ws / "big.bin"
    f.write_bytes(os.urandom(size))
    return f


def _share(ws, how):
    f = _file(ws)
    if how == "raw":
        return publish.share_raw(ws, f, None, None, True)
    if how == "replace":  # a link this workspace shared: its key is kept here
        publish._keep(publish._keys_path(ws), "f_abc123", publish.b64u(os.urandom(32)))
        return publish.share_file(ws, f, None, False, replace="f_abc123")
    return publish.share_file(ws, f, None, False)


@pytest.mark.parametrize("how", ["share", "replace", "raw"])
def test_a_lost_answer_to_a_file_upload_is_not_called_unreachable(ws, files, monkeypatch, how):
    monkeypatch.setattr(files, "mode", "reset")
    with pytest.raises(Refused) as e:
        _share(ws, how)
    assert "can't be reached" not in str(e.value) and "Can't reach" not in str(e.value), str(e.value)


@pytest.mark.parametrize("how", ["share", "replace", "raw"])
def test_the_servers_words_reach_the_person_when_they_arrive(ws, files, monkeypatch, how):
    monkeypatch.setattr(files, "mode", "busy")
    with pytest.raises(Refused) as e:
        _share(ws, how)
    if sys.platform == "win32" and str(e.value) != BUSY:
        assert "can't be reached" not in str(e.value)
        return
    assert str(e.value) == BUSY and e.value.status == 429

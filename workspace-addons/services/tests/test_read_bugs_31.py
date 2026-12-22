"""A bug found by reading Services (sprint job 31-f-factory); the test failed before its fix.

`orch services add` with an id used before moves the earlier service's log aside. When that could not be done
(Windows: a program still has the log open), the add was refused with "try again", but its record was already
written with no job behind it: the next try said "There is already a service web"."""

import os

from conftest import jrun

from orch_services import store


def _add(cli):
    return jrun(cli, "add", "Web preview", "--id", "web", "--", "python3", "-m", "http.server", "8000")


def test_an_add_refused_for_the_old_log_leaves_no_record_behind(cli, ws, fake, monkeypatch):
    assert _add(cli)[0] == 0
    log = ws / ".orch/addons/services/logs/web.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("lines of the earlier service\n", encoding="utf-8")
    assert jrun(cli, "remove", "web")[0] == 0
    installs = fake.calls.count(("install", "web"))

    real = os.replace

    def held(src, dst, *a, **kw):
        if str(src) == str(log):
            raise PermissionError(13, "The file is used by another program")
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(store.os, "replace", held)
    code, out = _add(cli)
    assert code == 2 and "could not be moved aside" in out["error"] and "try again" in out["error"]
    assert not store.exists(ws, "web")  # nothing half-added: no record without a job
    assert jrun(cli, "list")[1]["services"] == []
    assert fake.calls.count(("install", "web")) == installs

    monkeypatch.setattr(store.os, "replace", real)  # the program let the log go: the same line works now
    code, out = _add(cli)
    assert code == 0 and out["service"]["state"] == "stopped" and "empty log" in out["next"]

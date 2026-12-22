"""ORCH-4590: Show and Copy on a connection or key card in Chat. POST /api/chat/key answers the owner's own session
only, never cached; the value comes from `orch chat kept <id> show|copy --json` run with the person's grant, and a
click's op never carries it (Delete and Undo are ops with the grant)."""

import functools
import json
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from orch_dashboard import actions
from orch_dashboard.server import make_server

CID = "ck_0123456789abcdef"


class Person:
    revoked = False

    def __init__(self, ok):
        self.ok = ok

    def can_act(self, headers, port):
        return self.ok and headers.get("X-Orch-Page") == "secret"

    def authed(self, headers, port):
        return self.can_act(headers, port)

    def cookie_ok(self, headers, port):
        return self.ok


def serve(tmp_path, session):
    srv = make_server(tmp_path, 0, orch_bin=None)
    srv.RequestHandlerClass = functools.partial(srv.RequestHandlerClass, session=session)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def post(base, body, secret="secret", origin=True):
    h = {"Content-Type": "application/json", "X-Orch-Page": secret, **({"Origin": base} if origin else {})}
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(base + "/api/chat/key", data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), dict(e.headers)


@pytest.fixture
def kept(monkeypatch):
    calls = []

    def chat_key(root, orch_bin, args, session):
        calls.append((args, session))
        return 200, "", {"value": "not-a-real-password"}

    monkeypatch.setattr(actions, "chat_key", chat_key)
    return calls


def test_the_value_comes_back_for_the_owner_only_and_is_never_cached(tmp_path, kept):
    srv, base = serve(tmp_path, Person(True))
    try:
        code, body, headers = post(base, {"id": CID, "how": "show"})
        assert code == 200 and json.loads(body) == {"value": "not-a-real-password"}
        assert headers.get("Cache-Control") == "no-store"
        assert (
            post(base, {"id": CID, "how": "show"}, secret="wrong")[0] == 403
        )  # a script without the page secret
        assert post(base, {"id": CID, "how": "show"}, origin=False)[0] == 403  # not the page
        assert post(base, b"{not json")[0] == 400
        assert len(kept) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_watch_only_page_gets_nothing(tmp_path, kept):
    srv, base = serve(tmp_path, Person(False))
    try:
        assert post(base, {"id": CID, "how": "copy"})[0] == 403 and not kept
    finally:
        srv.shutdown()
        srv.server_close()


def test_chat_key_runs_the_core_with_the_grant_and_hands_back_the_value(tmp_path, monkeypatch):
    seen = {}

    def run(cmd, fds, **kw):
        seen["cmd"], seen["fds"] = cmd, fds
        return subprocess.CompletedProcess(
            cmd, 0, json.dumps({"id": CID, "value": "not-a-real-password"}), ""
        )

    monkeypatch.setattr(
        actions, "_person_env", lambda root, b, op, s: (seen.setdefault("op", op) and {}, (7,))
    )
    monkeypatch.setattr(actions, "_run_with_fds", run)
    code, _, out = actions.chat_key(tmp_path, "orch", {"id": CID, "how": "copy"}, session=True)
    assert code == 200 and out == {"value": "not-a-real-password"}
    assert seen["op"] == "chat.key.show" and seen["fds"] == (7,)
    assert seen["cmd"][-6:-3] == ["kept", CID, "copy"] and seen["cmd"][-1] == "--json"
    with pytest.raises(actions.NeedsPerson):
        actions.chat_key(tmp_path, "orch", {"id": CID, "how": "copy"}, session=False)
    for bad in (
        {"id": "ck_x", "how": "show"},
        {"id": CID, "how": "print"},
        {"id": CID, "how": "show", "x": 1},
    ):
        with pytest.raises(actions.BadRequest):
            actions.chat_key(tmp_path, "orch", bad, session=True)


def test_delete_and_undo_are_person_ops_without_a_value():
    assert "chat.key.delete" in actions.PERSON_GRANT_OPS and "chat.key.show" in actions.PERSON_GRANT_OPS
    assert actions.build_argv("chat.key.delete", {"id": CID}, None)[:4] == ["chat", "kept", CID, "delete"]
    assert actions.build_argv("chat.key.delete", {"id": CID, "undo": True}, None)[:4] == [
        "chat",
        "kept",
        CID,
        "undo",
    ]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("chat.key.show", {"id": CID}, None)  # never an op: its answer would be kept

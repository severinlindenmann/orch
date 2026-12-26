"""Sign in to an MCP server from the dashboard's window (ORCH-4619): held until the person confirms."""

import base64
import json
import threading
import time

import pytest
from test_mcpsignin import AS, _q, _routes, person, two, web  # noqa: F401 - fixtures

from orch import mcpoauth, mcpsignin, mcpweb, procs, renew
from orch.errors import Refused


def _jwt(claims):
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"e30.{part}.sig"


TOKEN = {
    "access_token": "at-22222222",
    "refresh_token": "rt-22222222",
    "expires_in": 3600,
    "token_type": "Bearer",
}


@pytest.fixture
def page(two, web, monkeypatch):  # noqa: F811
    """A signed-in page; the worker runs as a thread here, with the token a start handed over."""
    monkeypatch.setattr(renew, "person_only", lambda *a, **k: None)
    box = {}
    monkeypatch.setattr(renew, "hand_over", lambda env, key, secret: box.__setitem__("t", secret))
    monkeypatch.setattr(renew, "_take_secret", lambda key: box.pop("t", ""))
    workers = []

    def go(root, argv, **k):
        at = argv[argv.index("--at") + 1] if "--at" in argv else None
        name = argv[argv.index("signin") + 1]
        w = threading.Thread(target=mcpweb.work, args=(root, name, "--another" in argv, at), daemon=True)
        workers.append(w)
        w.start()
        return True

    monkeypatch.setattr(procs, "background_start", go)
    yield two
    mcpweb.start(two, "docs")  # the last worker of the test sees a newer attempt and ends
    st = _until(two, "link", "failed")
    mcpweb.cancel(two, "docs", st["id"])
    for w in workers:
        w.join(5)
        assert not w.is_alive()


def _until(root, *states):
    end = time.time() + 5
    while time.time() < end:
        got = mcpweb.status(root, "docs")
        if got["state"] in states:
            return got
        time.sleep(0.02)
    raise AssertionError(f"still {got}")


def _answer(link, code="c0de"):
    q = _q(link)
    return f"{q['redirect_uri']}?code={code}&state={q['state']}"


def _begin(root, another=False):
    mcpweb.start(root, "docs", another=another)
    return _until(root, "link")


def test_the_browser_comes_back_and_nothing_is_kept_before_the_person_confirms(page, web):  # noqa: F811
    import urllib.request

    web({("POST", AS + "/token"): (200, {}, {**TOKEN, "id_token": _jwt({"email": "anna@example.ch"})})})
    st = _begin(page)
    with urllib.request.urlopen(_answer(st["link"]), timeout=5) as r:
        assert b"confirm the account" in r.read()
    st = _until(page, "confirm")
    assert st["account"] == "anna@example.ch" and "link" not in st and "host" not in st
    assert mcpsignin.read(page, "docs") is None  # held, not used
    assert "at-2222" not in json.dumps(st)
    assert mcpweb.keep(page, "docs", st["id"])["state"] == "done"
    rec = mcpsignin.read(page, "docs")
    assert rec["access_token"] == "at-22222222" and rec["account"] == "anna@example.ch"
    assert not (mcpweb._dir(page, "docs") / "held.json").exists()
    with pytest.raises(Refused, match="no longer waiting"):
        mcpweb.keep(page, "docs", st["id"])


def test_the_window_learns_where_the_sign_in_page_is(page, web):  # noqa: F811
    web()
    assert _begin(page)["host"] == "auth.example"  # ORCH-5830: not docs.example, the server's own


def test_a_pasted_address_works_and_a_wrong_one_can_be_tried_again(page, web):  # noqa: F811
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    st = _begin(page)
    with pytest.raises(Refused, match="another page"):
        mcpweb.paste(page, "docs", st["id"], "https://auth.example/done")
    with pytest.raises(Refused, match="does not belong"):
        mcpweb.paste(page, "docs", st["id"], "http://127.0.0.1:1/callback?code=c&state=forged")
    assert mcpweb.status(page, "docs")["state"] == "link"
    got = mcpweb.paste(page, "docs", st["id"], "  " + _answer(st["link"]) + "\n")
    assert got["state"] == "confirm" and "account" not in got  # this one does not say whose it is


def test_cancel_and_a_newer_window_throw_the_held_sign_in_away(page, web):  # noqa: F811
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    one = _begin(page)
    mcpweb.paste(page, "docs", one["id"], _answer(one["link"]))
    two_ = _begin(page, another=True)
    assert _q(two_["link"])["prompt"] == "select_account" and "prompt" not in _q(one["link"])
    for call in (
        lambda: mcpweb.keep(page, "docs", one["id"]),
        lambda: mcpweb.paste(page, "docs", one["id"], "x"),
    ):
        with pytest.raises(Refused, match="replaced by a newer one"):
            call()
    mcpweb.cancel(page, "docs", one["id"])  # an old window never ends the newer sign-in
    assert mcpweb.status(page, "docs")["state"] == "link"
    mcpweb.paste(page, "docs", two_["id"], _answer(two_["link"]))
    assert mcpweb.cancel(page, "docs", two_["id"])["state"] == "stopped"
    with pytest.raises(Refused, match="no longer waiting"):
        mcpweb.keep(page, "docs", two_["id"])
    assert mcpsignin.read(page, "docs") is None


def test_a_held_sign_in_runs_out_and_a_moved_server_is_refused(page, web, monkeypatch):  # noqa: F811
    from test_mcpsignin import _ws

    from orch import mcplist

    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    st = _begin(page)
    mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))
    held = mcpweb._dir(page, "docs") / "held.json"
    before = held.read_text()
    _ws(page, {"docs": {"url": "https://other.example/mcp"}})
    mcplist.approve(page, "docs")
    with pytest.raises(Refused, match="changed during"):
        mcpweb.keep(page, "docs", st["id"])
    _ws(page, {"docs": {"url": "https://docs.example/mcp"}})
    mcplist.approve(page, "docs")
    held.write_text(json.dumps({**json.loads(before), "at": time.time() - 601}))
    with pytest.raises(Refused, match="no longer waiting"):
        mcpweb.keep(page, "docs", st["id"])
    assert mcpsignin.read(page, "docs") is None


def test_a_server_that_cannot_start_says_why(page, web):  # noqa: F811
    web({("POST", "https://docs.example/mcp"): (200, {}, {})})
    mcpweb.start(page, "docs")
    assert "needs none" in _until(page, "failed")["error"]
    web()
    with pytest.raises(Refused, match="needs a key"):
        mcpweb.start(page, "files")


def test_only_the_signed_in_page_and_its_own_worker(two, web, monkeypatch):  # noqa: F811
    web()
    for call in (
        lambda: mcpweb.start(two, "docs"),
        lambda: mcpweb.status(two, "docs"),
        lambda: mcpweb.paste(two, "docs", "x", "y"),
        lambda: mcpweb.keep(two, "docs", "x"),
        lambda: mcpweb.cancel(two, "docs", "x"),
        lambda: mcpweb.work(two, "docs"),
    ):
        with pytest.raises(Refused):
            call()


def test_the_account_is_asked_for_only_where_it_is_offered(two, web):  # noqa: F811
    meta = _routes()[("GET", AS + "/.well-known/oauth-authorization-server")][2]
    more = {**meta, "scopes_supported": ["openid", "email", "read"], "userinfo_endpoint": AS + "/me"}
    f = web(
        {
            ("GET", AS + "/.well-known/oauth-authorization-server"): (200, {}, more),
            ("GET", AS + "/me"): (200, {}, {"email": "bo@example.ch"}),
        }
    )
    got = mcpoauth.start(two, "docs", port=40123)
    assert _q(got["url"])["scope"] == "read write openid email"
    mcpoauth.finish(two, "docs", _answer(got["url"]))
    assert mcpsignin.read(two, "docs")["account"] == "bo@example.ch"
    f.routes[("GET", AS + "/.well-known/oauth-authorization-server")] = (
        200, {}, {**more, "userinfo_endpoint": "https://elsewhere.example/me"},
    )  # fmt: skip
    got = mcpoauth.start(two, "docs", port=40123)
    mcpoauth.finish(two, "docs", _answer(got["url"]))
    assert mcpsignin.read(two, "docs")["account"] is None  # the token never goes to another host
    assert not any("elsewhere" in c[1] for c in f.calls)


def test_a_held_sign_in_is_hidden_ends_by_itself_and_with_a_sign_out(page, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mcpweb, "GUARD_LOOK", 0.02)
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    held = mcpweb._dir(page, "docs") / "held.json"
    st = _begin(page)
    mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))
    assert {"at-22222222", "rt-22222222"} <= set(
        mcpsignin.needles(page).values()
    )  # never in a helper's output
    mcpsignin.forget(page, "docs")
    assert not held.exists() and mcpweb.status(page, "docs")["state"] == "none"
    st = _begin(page)
    mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))
    f = mcpweb._dir(page, "docs") / "state.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "at": time.time() - 601}))
    end = time.time() + 5
    while held.exists() and time.time() < end:
        time.sleep(0.02)
    assert not held.exists()  # the worker dropped it, nobody asked
    st = _begin(page)
    mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))
    held.write_text(json.dumps({**json.loads(held.read_text()), "at": time.time() - 601}))
    assert mcpweb.held(page) == [] and not held.exists()  # its worker was killed: the next look removes it


def test_a_slow_old_attempt_never_touches_the_newer_one(page, web, monkeypatch):  # noqa: F811
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    real, hold, inside = mcpoauth.start, threading.Event(), threading.Event()

    def slow(root, name, **k):
        save = k.pop("save")

        def late(*a):  # its sign-in server took long: the person pressed Sign in again meanwhile
            inside.set()
            hold.wait(5)
            save(*a)

        return real(root, name, save=late, **k)

    monkeypatch.setattr(mcpoauth, "start", slow)
    monkeypatch.setattr(mcpweb, "LINK_WAIT", 0)
    mcpweb.start(page, "docs")
    assert inside.wait(5)
    monkeypatch.setattr(mcpoauth, "start", real)
    st = _begin(page)
    mine = mcpsignin.pending_read(page, "docs")["state"]
    hold.set()
    time.sleep(0.2)
    assert mcpsignin.pending_read(page, "docs")["state"] == mine
    mcpsignin.pending_drop(page, "docs", "another")
    assert mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))["state"] == "confirm"


def test_an_exchange_that_breaks_leaves_nothing(page, web, monkeypatch):  # noqa: F811
    web({})
    st = _begin(page)

    def broken(*a, **k):
        raise ValueError("boom")

    monkeypatch.setattr(mcpoauth, "_token_call", broken)
    with pytest.raises(ValueError):
        mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))
    assert mcpweb.status(page, "docs")["state"] == "failed"
    assert mcpsignin.pending_read(page, "docs") is None


def test_a_refused_sign_in_does_not_say_almost_done(page, web):  # noqa: F811
    import urllib.request

    web({})
    st = _begin(page)
    said = urllib.request.urlopen(_answer(st["link"]).replace("code=c0de", "error=access_denied")).read()
    assert b"did not finish" in said
    assert "not allowed" in _until(page, "failed")["error"]

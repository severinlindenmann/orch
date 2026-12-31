"""ORCH-4621: the answer of an MCP sign-in comes back over https, to the own name or through the relay."""
# ruff: noqa: F811 - fixtures of the other test files

import json
import threading
import time

import pytest
from test_mcpreturn import NAME, VEC, WS, _https_name, _meta, _relay
from test_mcpsignin import AS, _q, _ws, person, two, web  # noqa: F401 - fixtures
from test_mcpweb import TOKEN, _answer, _until, page  # noqa: F401 - fixture

from orch import mcpback, mcplist, mcpoauth, mcpreturn, mcpsignin, mcpweb
from orch.errors import Refused

SERVER_ID = mcpreturn.server_id(AS)
AWAY = "http://my-laptop.example:8791"


class Relay:
    """The relay's /v1/mcp/returns (relay/src/mcpreturn.rs) in memory."""

    def __init__(self):
        self.open, self.calls, self.lock = {}, [], threading.Lock()

    def __call__(self, root, method, path, body=None, timeout=15):
        key = path.partition("?")[0].lstrip("/")
        with self.lock:
            self.calls.append((method, key))
            if method == "POST":
                self.open[body["state_hash"]] = {"server": body["server"], "query": None}
                return 201, {"expires_in": 600}
            if key not in self.open:
                raise self.no(404)
            if method == "DELETE":
                del self.open[key]
                return 204, None
            q = self.open[key]["query"]
        time.sleep(0 if q else 0.02)
        return (200, {"query": q}) if q else (204, None)

    @staticmethod
    def no(status):
        e = Refused("no")
        e.status = status
        return e


@pytest.fixture
def relay(monkeypatch):
    r = Relay()
    monkeypatch.setattr(mcpback, "_relay", r)
    return r


@pytest.fixture(autouse=True)
def browser(monkeypatch):
    monkeypatch.setenv(mcpweb.SESSION_ENV, "a" * 32)


def _start(root, at, name="docs"):
    mcpweb.start(root, name, at=at)
    end = time.time() + 5
    while time.time() < end:
        got = mcpweb.status(root, name)
        if got["state"] in ("link", "failed"):
            return got
        time.sleep(0.02)
    raise AssertionError(got)


def test_what_counts_as_an_answer_is_the_same_as_on_the_relay():
    v = VEC["answers"]
    assert mcpback._hash(v["state"]) == v["state_hash"]
    for q in v["taken"]:
        assert mcpreturn.answer_state(q) == v["state"], q
    for q in v["refused"]:
        assert mcpreturn.answer_state(q) != v["state"], q
    assert mcpreturn.answer_state(f"{v['taken'][0]}&x={'a' * 8192}") is None


def test_the_way_back_follows_where_the_page_is_open(proj):
    own, relay_ = mcpreturn.WORKSPACE, mcpreturn.RELAY
    assert mcpback.ways(proj, AWAY) == [None]
    _https_name(proj)
    assert mcpback.ways(proj, NAME) == [own, None]
    _relay(proj)
    assert mcpback.ways(proj, NAME) == [own, relay_, None]  # the browser is there now: it works
    assert mcpback.ways(proj, AWAY) == [relay_, own, None]
    for here in (None, "", "http://127.0.0.1:8791", "http://localhost:8791", "http://[::1]:8791"):
        assert mcpback.ways(proj, here) == [None]


def test_through_the_relay_until_the_person_confirms(page, web, relay):
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _relay(page)
    st = _start(page, AWAY)
    q = _q(st["link"])
    assert st["direct"] is True
    assert q["redirect_uri"] == f"https://relay.example.org/mcp/return/{WS}/{SERVER_ID}"
    key = mcpback._hash(q["state"])
    assert relay.open[key]["server"] == SERVER_ID and q["state"] not in json.dumps(relay.calls)
    relay.open[key]["query"] = f"code=c0de&state={q['state']}"
    st = _until(page, "confirm")
    assert ("DELETE", key) in relay.calls and not relay.open
    assert mcpsignin.read(page, "docs") is None
    mcpweb.keep(page, "docs", st["id"])
    assert mcpsignin.read(page, "docs")["access_token"] == TOKEN["access_token"]


def test_a_relay_that_forgot_it_ends_the_sign_in(page, web, relay):
    web()
    _relay(page)
    _start(page, AWAY)
    relay.open.clear()
    assert "Press Sign in again" in _until(page, "failed")["error"]


def test_cancel_takes_it_off_the_relay(page, web, relay):
    web()
    _relay(page)
    st = _start(page, AWAY)
    mcpweb.cancel(page, "docs", st["id"])
    end = time.time() + 5
    while relay.open and time.time() < end:
        time.sleep(0.02)
    assert not relay.open


def test_an_old_relay_or_a_server_without_pkce_word_falls_back_to_pasting(page, web, relay, monkeypatch):
    f = web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _relay(page)
    _https_name(page)
    _meta(f, code_challenge_methods_supported=None)
    st = _start(page, NAME)
    assert _q(st["link"])["redirect_uri"].startswith("http://127.0.0.1:") and "direct" not in st
    assert not relay.calls
    _meta(f, code_challenge_methods_supported=["S256"])
    (page / ".orch" / "config.toml").unlink()

    def old(*a, **k):
        raise Relay.no(404)

    monkeypatch.setattr(mcpback, "_relay", old)
    st = _start(page, AWAY)
    assert _q(st["link"])["redirect_uri"].startswith("http://127.0.0.1:") and "direct" not in st
    assert mcpweb.paste(page, "docs", st["id"], _answer(st["link"]))["state"] == "confirm"


def test_the_https_name_takes_one_answer_for_the_sign_in_that_waits(page, web):
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _https_name(page)
    st = _start(page, NAME)
    q = _q(st["link"])
    assert q["redirect_uri"] == f"{NAME}/mcp/return/{SERVER_ID}" and st["direct"] is True
    # not hex: the sign-in's random id holds four hex letters in a row now and then
    good = f"code=one-time-code&state={q['state']}"
    for server, query in (
        ("0" * 32, good),  # another sign-in server's address
        (SERVER_ID, "code=c0de&state=forged"),
        (SERVER_ID, good + "&code=other"),
        (SERVER_ID, f"state={q['state']}"),
        (SERVER_ID, ""),
    ):
        assert mcpback.arrive(page, server, query) is False
    assert mcpweb.status(page, "docs")["state"] == "link"
    assert mcpback.arrive(page, SERVER_ID, good) is True
    assert mcpback.arrive(page, SERVER_ID, good) is False  # a replay, at once or later
    st = _until(page, "confirm")
    assert mcpback.arrive(page, SERVER_ID, good) is False
    assert not (mcpweb._dir(page, "docs") / mcpback.ANSWER).exists()
    assert "one-time-code" not in json.dumps(st)


def test_a_replay_before_the_exchange_and_a_dead_worker_leave_nothing(page, web, monkeypatch):
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _https_name(page)
    began, go = threading.Event(), threading.Event()
    real = mcpweb._take

    def slow(*a):  # the worker has read the answer and did not begin the exchange yet
        began.set()
        assert go.wait(5)
        real(*a)

    monkeypatch.setattr(mcpweb, "_take", slow)
    good = f"code=c0de&state={_q(_start(page, NAME)['link'])['state']}"
    left = mcpweb._dir(page, "docs") / mcpback.ANSWER
    assert mcpback.arrive(page, SERVER_ID, good) is True
    assert began.wait(5) and mcpweb.status(page, "docs")["state"] == "link"
    assert mcpback.arrive(page, SERVER_ID, good) is False and not left.exists()
    go.set()
    _until(page, "confirm")
    good = f"code=c0de&state={_q(_start(page, NAME)['link'])['state']}"
    monkeypatch.setattr(mcpweb, "_alive", lambda d: False)
    assert mcpweb.status(page, "docs")["state"] == "failed"
    assert mcpback.arrive(page, SERVER_ID, good) is False and not left.exists()


def test_without_a_known_browser_the_answer_comes_back_here_only(page, web, monkeypatch):
    web()
    _https_name(page)
    monkeypatch.delenv(mcpweb.SESSION_ENV)
    assert _q(_start(page, NAME)["link"])["redirect_uri"].startswith("http://127.0.0.1:")


def test_the_iss_of_another_sign_in_server_ends_it(page, web):
    web()
    _https_name(page)
    q = _q(_start(page, NAME)["link"])
    mcpback.arrive(page, SERVER_ID, f"code=c&state={q['state']}&iss=https%3A%2F%2Fevil.example")
    assert "another sign-in server" in _until(page, "failed")["error"]


def test_two_servers_of_one_sign_in_server_get_their_own_answer(page, web):
    f = web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _https_name(page)
    _ws(page, {"docs": {"url": "https://docs.example/mcp"}, "mail": {"url": "https://docs.example/mcp"}})
    mcplist.approve(page, "docs")
    mcplist.approve(page, "mail")
    docs, mail = _start(page, NAME), _start(page, NAME, "mail")
    assert _q(docs["link"])["redirect_uri"] == _q(mail["link"])["redirect_uri"]
    assert mcpback.arrive(page, SERVER_ID, f"code=m&state={_q(mail['link'])['state']}")
    end = time.time() + 5
    while mcpweb.status(page, "mail")["state"] != "confirm" and time.time() < end:
        time.sleep(0.02)
    assert mcpweb.status(page, "mail")["state"] == "confirm"
    assert mcpweb.status(page, "docs")["state"] == "link"
    assert sum(c[1].endswith("/token") for c in f.calls) == 1
    mcpweb.cancel(page, "mail", mail["id"])


def test_a_late_answer_and_one_after_cancel_are_refused(page, web):
    web()
    _https_name(page)
    st = _start(page, NAME)
    good = f"code=c&state={_q(st['link'])['state']}"
    pend = mcpsignin.pending_read(page, "docs")
    mcpsignin.pending_write(page, "docs", {**pend, "created": time.time() - mcpoauth.PENDING_SECONDS - 1})
    assert mcpback.arrive(page, SERVER_ID, good) is False
    mcpsignin.pending_write(page, "docs", pend)
    mcpweb.cancel(page, "docs", st["id"])
    assert mcpback.arrive(page, SERVER_ID, good) is False


def test_only_the_browser_that_started_it_says_yes(page, web, monkeypatch):
    web({("POST", AS + "/token"): (200, {}, dict(TOKEN))})
    _https_name(page)
    monkeypatch.setenv(mcpweb.SESSION_ENV, "a" * 32)
    st = _start(page, NAME)
    mcpback.arrive(page, SERVER_ID, f"code=c&state={_q(st['link'])['state']}")
    _until(page, "confirm")
    for other in ("b" * 32, None):
        monkeypatch.setenv(mcpweb.SESSION_ENV, other) if other else monkeypatch.delenv(mcpweb.SESSION_ENV)
        with pytest.raises(Refused, match="another browser"):
            mcpweb.keep(page, "docs", st["id"])
    assert mcpsignin.read(page, "docs") is None
    monkeypatch.setenv(mcpweb.SESSION_ENV, "a" * 32)
    assert mcpweb.keep(page, "docs", st["id"])["state"] == "done"

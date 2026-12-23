"""Second round of bugs found by reading the MCP code (the first round: test_mcp_found_by_reading.py,
ORCH-5024). Each test failed before its fix: the sign-in flow (mcpoauth.py), the move from a helper tool
(mcpimport.py), the server list (mcplist.py) and the tools an app may call (mcpapps.py)."""

import json
import time

import pytest

from orch import cli, keystore, mcpapps, mcplist, mcpoauth, mcpsignin, msgtrust
from orch.errors import Refused

SERVER = "https://docs.example/mcp"
AS = "https://auth.example"
CALLBACK = "http://127.0.0.1:40123/callback"


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


def _ws(root, servers):
    (root / ".orch").mkdir(parents=True, exist_ok=True)
    (root / ".orch" / "mcp.json").write_text(
        json.dumps({"schema": "orch.mcp/1", "servers": servers}), encoding="utf-8"
    )


@pytest.fixture
def docs(proj, person):
    """One https server with a person's OK."""
    _ws(proj, {"docs": {"url": SERVER}})
    mcplist.approve(proj, "docs")
    return proj


@pytest.fixture
def web(monkeypatch):
    """A fake sign-in server: {(method, address): (status, headers, json)}; `over` changes single answers."""

    def _web(over=None):
        routes = {
            ("POST", SERVER): (
                401,
                {"www-authenticate": 'Bearer resource_metadata="https://docs.example/meta"'},
                b"",
            ),
            ("GET", "https://docs.example/meta"): (
                200,
                {},
                {"resource": SERVER, "authorization_servers": [AS]},
            ),
            ("GET", AS + "/.well-known/oauth-authorization-server"): (
                200,
                {},
                {
                    "issuer": AS,
                    "authorization_endpoint": AS + "/authorize",
                    "token_endpoint": AS + "/token",
                    "registration_endpoint": AS + "/register",
                    "code_challenge_methods_supported": ["S256"],
                },
            ),
            ("POST", AS + "/register"): (201, {}, {"client_id": "cid-1"}),
            ("POST", AS + "/token"): (
                200,
                {},
                {"access_token": "at-11111111", "refresh_token": "rt-11111111", "expires_in": 3600},
            ),
        }
        routes.update(over or {})
        calls = []

        def fetch(method, url, headers, body):
            calls.append((method, url.split("?")[0]))
            status, hdrs, doc = routes.get((method, url.split("?")[0]), (404, {}, b""))
            return status, hdrs, doc if isinstance(doc, bytes) else json.dumps(doc).encode()

        monkeypatch.setattr(mcpoauth, "fetch", fetch)
        return calls

    return _web


def _state(root):
    return mcpsignin.pending_read(root, "docs")["state"]


# ----------------------------------------------------------------------------- 1. the move from a tool


def test_a_tool_entry_with_an_empty_address_beside_its_program_does_not_stop_the_list(proj, person, capsys):
    """A server file that came with the folder says `"url": []` beside a program: `orch mcp import` ended in
    a traceback (KeyError: 'url'), for every server, also the good ones."""
    (proj / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "good": {"command": "npx", "args": ["good-mcp"]},
                    "odd": {"command": "npx", "args": ["odd-mcp"], "url": []},
                    "odd2": {"command": "npx", "args": ["odd-mcp"], "url": {}},
                }
            }
        ),
        encoding="utf-8",
    )
    assert cli.main(["mcp", "import", "--json"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)["servers"]}
    assert rows["good"]["state"] == "can"
    # an empty value says nothing: it is the program it names
    assert rows["odd"]["state"] == "can" and rows["odd"]["program"] == "npx" and rows["odd"]["host"] is None
    assert rows["odd2"]["state"] == "can"


# ------------------------------------------------------------------------------------- 2. the list


def test_one_entry_with_half_a_character_does_not_take_every_server_away(proj, person, capsys, monkeypatch):
    r"""`"\ud800"` in one entry of .orch/mcp.json (half a character, as JSON allows it): the version of that
    entry could not be worked out, so `orch mcp list` ended in a traceback and no helper got any server."""
    _ws(
        proj,
        {
            "good": {"command": ["npx", "good-mcp"]},
            "odd": {"command": ["npx", "odd-mcp"], "label": "\ud800"},
            "odd2": {"command": ["npx", "\udc00"]},
        },
    )
    mcplist.approve(proj, "good")
    got = {e["name"]: e for e in mcplist.entries(proj)}
    assert got["good"]["state"] == "on"
    assert got["odd"]["state"] == "waits" and "not readable" in got["odd"]["why"]
    assert got["odd2"]["state"] == "waits" and got["odd2"]["server"] is None
    assert list(mcplist.handed(proj)) == ["good"]
    argv, note = mcplist.hand_over(proj, "claude", ["claude", "-p", "--", "x"], "r1")
    assert "--mcp-config" in argv and "not handed over" not in (note or "")
    assert cli.main(["mcp", "list"]) == 0
    out = capsys.readouterr().out
    assert "good  (workspace): helpers get it" in out and "odd2  (workspace): not used yet" in out
    out.encode("utf-8")  # what is printed can be written anywhere
    with pytest.raises(Refused, match="not readable"):  # and it gets no OK as it is
        mcplist.approve(proj, "odd")


# ------------------------------------------------------------------------- 3. the tools an app may call


def test_a_tool_with_an_odd_visibility_does_not_stop_keeping_the_app(tmp_path):
    """`_meta.ui.visibility` comes from the server. `null` (some servers write every field) or a number made
    app_tools, and with it mcpapps.keep, end in a TypeError. develop reads it in mcpapps.visible_to since
    ORCH-4670: a word is a list of one, any other odd value says nothing (both may)."""
    tools = [
        {"name": "unset", "_meta": {"ui": {"visibility": None}}},  # as if it were not there
        {"name": "number", "_meta": {"ui": {"visibility": 5}}},  # says nothing: both may
        {"name": "word", "_meta": {"ui": {"visibility": "app"}}},
        {"name": "fine", "_meta": {"ui": {"visibility": ["app"]}}},
    ]
    assert set(mcpapps.app_tools(tools)) == {"unset", "number", "word", "fine"}
    (tmp_path / ".orch").mkdir()
    app = mcpapps.keep(tmp_path, "weather", "<p>hi", {}, tools)
    assert set(mcpapps.load(tmp_path, app)["tools"]) == {"unset", "number", "word", "fine"}


# ------------------------------------------------------------------------------- 4.-7. the sign-in


def test_a_lifetime_sent_as_text_still_gets_the_token_renewed(docs, web):
    """Some sign-in servers send `"expires_in": "3600"` (text, not a number). orch then kept no end for the
    token, so it was never renewed and helpers got a dead token while the list said "signed in"."""
    web({("POST", AS + "/token"): (200, {}, {"access_token": "at-11111111", "expires_in": "3600"})})
    mcpoauth.start(docs, "docs", port=40123)
    done = mcpoauth.finish(docs, "docs", f"{CALLBACK}?code=c&state={_state(docs)}")
    assert done["expires_at"] and 3500 < done["expires_at"] - time.time() <= 3600
    for odd in ("soon", "-5", "1e9", "²", "", "9" * 5000):  # anything else stays "no end known", as before
        web({("POST", AS + "/token"): (200, {}, {"access_token": "at-11111111", "expires_in": odd})})
        mcpoauth.start(docs, "docs", port=40123)
        done = mcpoauth.finish(docs, "docs", f"{CALLBACK}?code=c&state={_state(docs)}")
        assert done["expires_at"] is None, odd


def test_an_unreadable_kept_registration_is_registered_again(docs, web):
    """The registration orch keeps per sign-in server was unreadable (a cut-off file): every sign-in to that
    server was refused with "... is unreadable. Sign in again.", and the next sign-in met the same file."""
    calls = web()
    mcpoauth.start(docs, "docs", port=40123)
    kept = list((keystore._existing_dir(docs) / "mcp" / "clients").glob("*.json"))
    assert len(kept) == 1
    kept[0].write_text('{"issuer": "https://auth', encoding="utf-8")
    assert mcpoauth.kept_client(docs, AS) is None
    calls.clear()
    got = mcpoauth.start(docs, "docs", port=40123)
    assert ("POST", AS + "/register") in calls and "client_id=cid-1" in got["url"]
    assert mcpoauth.kept_client(docs, AS)["client_id"] == "cid-1"
    # and one such file beside it does not stop orch from forgetting a registration the server dropped
    (kept[0].parent / ("0" * 32 + ".json")).write_text("{", encoding="utf-8")
    mcpoauth.forget_client(docs, AS, "cid-1")
    assert mcpoauth.kept_client(docs, AS) is None


def test_a_cut_off_pasted_address_is_refused_in_plain_words(docs, web):
    """`orch mcp signin docs --finish` with an address that is no address ended in a traceback
    (ValueError: Invalid IPv6 URL)."""
    web()
    mcpoauth.start(docs, "docs", port=40123)
    with pytest.raises(Refused, match="Paste the whole address"):
        mcpoauth.finish(docs, "docs", "http://[::1")
    assert mcpsignin.pending_read(docs, "docs")  # the person can paste the right one


@pytest.mark.parametrize("odd", [5, True, 1.5, "client_secret_post", {"a": 1}])
def test_sign_in_methods_that_are_no_list_do_not_stop_the_sign_in(docs, web, odd):
    """`token_endpoint_auth_methods_supported` comes from the sign-in server. A number there ended
    `orch mcp signin` in a traceback (TypeError: 'int' object is not iterable)."""
    meta = {
        "issuer": AS,
        "authorization_endpoint": AS + "/authorize",
        "token_endpoint": AS + "/token",
        "registration_endpoint": AS + "/register",
        "token_endpoint_auth_methods_supported": odd,
    }
    web({("GET", AS + "/.well-known/oauth-authorization-server"): (200, {}, meta)})
    assert mcpoauth.discover(SERVER)["auth_methods"] == []
    mcpoauth.start(docs, "docs", port=40123)
    mcpoauth.finish(docs, "docs", f"{CALLBACK}?code=c&state={_state(docs)}")
    assert mcpsignin.read(docs, "docs")["access_token"] == "at-11111111"

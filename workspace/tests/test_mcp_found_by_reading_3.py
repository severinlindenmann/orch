"""Third round of bugs found by reading the MCP code (round one: test_mcp_found_by_reading.py, ORCH-5024;
round two: test_mcp_found_by_reading_2.py, ORCH-5139). Each test failed before its fix: the one-time
listener and the answer of a sign-in (mcpoauth.py), the move from a helper tool (mcpimport.py), the address
of a server (mcplist.py) and a kept app (mcpapps.py)."""

import hashlib
import json
import socket
import threading
import time

import pytest

from orch import mcpapps, mcpimport, mcplist, mcpoauth, mcpsignin, msgtrust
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


# ---------------------------------------------------------------------------- 1. the one-time listener


def test_an_odd_request_does_not_end_the_wait_for_the_browser():
    """Anything on this computer can knock on the one-time port while `orch mcp signin` waits. A request
    whose address cannot be read (`//[`) ended the wait in a traceback (ValueError: Invalid IPv6 URL), and
    the sign-in with it. It gets 404 like any other wrong request, and the browser's answer still counts."""
    sock, port = mcpoauth.listen(0)
    got: dict = {}

    def wait():
        try:
            got["address"] = mcpoauth.wait_callback(sock, time.time() + 10, "st-1")
        except Exception as e:  # noqa: BLE001 - the test says what ended the wait
            got["error"] = e

    t = threading.Thread(target=wait)
    t.start()

    def ask(target: str) -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            c.sendall(f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
            return c.recv(4096)

    try:
        first = ask("//[")
        answer = ask("/callback?code=c-1&state=st-1")
    except OSError:
        first = answer = b""
    t.join(15)
    assert "error" not in got, got
    assert first.startswith(b"HTTP/1.1 404")
    assert answer.startswith(b"HTTP/1.1 200")
    assert got["address"] == f"http://127.0.0.1:{port}/callback?code=c-1&state=st-1"


# ------------------------------------------------------------------------- 2. the answer of a sign-in


def test_the_sign_in_servers_error_word_is_shown_without_control_characters(docs, web):
    """`error=` in the address the browser came back with is the sign-in server's text. It was put into the
    message as it came: an escape sequence or a line break reached the person's terminal."""
    web()
    mcpoauth.start(docs, "docs", port=40123)
    bad = "access_denied%1b%5b2J%0d%0aSigned+in+to+docs."
    with pytest.raises(Refused) as e:
        mcpoauth.finish(docs, "docs", f"{CALLBACK}?state={_state(docs)}&error={bad}")
    text = str(e.value)
    assert "access_denied" in text
    assert text.isprintable(), repr(text)


def test_sign_in_details_that_name_the_usual_port_are_this_servers(docs, web):
    """`https://docs.example:443/mcp` is `https://docs.example/mcp`: the details a server publishes with the
    usual https port in them were refused as "for another address"."""
    web({("GET", "https://docs.example/meta"): (
        200,
        {},
        {"resource": "https://docs.example:443/mcp", "authorization_servers": [AS]},
    )})  # fmt: skip
    got = mcpoauth.discover(SERVER)
    assert got["token_endpoint"] == AS + "/token"
    # another port is still another address
    web({("GET", "https://docs.example/meta"): (
        200,
        {},
        {"resource": "https://docs.example:8443/mcp", "authorization_servers": [AS]},
    )})  # fmt: skip
    with pytest.raises(Refused, match="another address"):
        mcpoauth.discover(SERVER)


# ------------------------------------------------------------------------------ 3. the move from a tool


def test_an_empty_list_of_turned_off_tools_is_no_limit(proj, person):
    """Codex writes `disabled_tools = []` for a server none of whose tools is turned off. orch read it as a
    limit it cannot keep and refused to move the server."""
    got = mcpimport.plan(proj, "notes", {"command": "npx", "args": ["notes-mcp"], "disabled_tools": []}, {})
    assert got["why"] is None and got["entry"] == {"command": ["npx", "notes-mcp"]}
    # a tool turned off moves with the server as a blocked tool (ORCH-5410)
    got = mcpimport.plan(
        proj, "notes", {"command": "npx", "args": ["notes-mcp"], "disabled_tools": ["rm"]}, {}
    )
    assert got["entry"] == {"command": ["npx", "notes-mcp"], "blocked_tools": ["rm"]}
    # a list of the allowed tools is a limit orch cannot keep
    got = mcpimport.plan(proj, "notes", {"command": "npx", "args": ["notes-mcp"], "enabled_tools": []}, {})
    assert got["entry"] is None and "limits" in got["why"]


def test_a_variable_inside_a_longer_value_is_filled_not_kept_as_the_key(proj, person):
    """A tool fills `${VAR}` wherever it stands in a value. orch filled it only when it was the whole value:
    `"X-Api-Key": "v1.${NOTES_KEY}"` moved the text `v1.${NOTES_KEY}` into the key store as the key."""
    raw = {"url": "https://notes.example/mcp", "headers": {"X-Api-Key": "v1.${NOTES_KEY}"}}
    got = mcpimport.plan(proj, "notes", raw, {"NOTES_KEY": "abcdefgh12345678"})
    assert got["key"] == {"value": "v1.abcdefgh12345678", "header": "X-Api-Key"}
    # not set here: the key is named as missing, the text with the variable is never the key
    got = mcpimport.plan(proj, "notes", raw, {})
    assert got["key"] is None and got["need"] == "X-Api-Key"
    raw = {"command": "npx", "args": ["notes-mcp"], "env": {"NOTES_API_KEY": "v1.${NOTES_KEY:-}"}}
    got = mcpimport.plan(proj, "notes", raw, {})
    assert got["key"] is None and got["need"] == "NOTES_API_KEY"


# --------------------------------------------------------------------------------- 4. a server's address


@pytest.mark.parametrize(
    "url",
    ["https://docs.example:99999/mcp", "https://docs.example:port/mcp", "https://docs.example/a b"],
)
def test_an_address_no_program_can_open_is_not_handed_over(proj, person, url):
    """A port that is no port, or a blank inside: the list took it as an https address, helpers got it, and
    `orch mcp signin` then blamed the sign-in server ("named an address that is not an https address")."""
    got, why = mcplist.shape({"url": url})
    assert got is None and why == "its address is not an https address"


def test_blanks_around_an_address_are_not_handed_over(proj, person):
    """`" https://docs.example/mcp "` in .orch/mcp.json: the sign-in was bound to the address without the
    blanks, the helper tool got it with them."""
    got, why = mcplist.shape({"url": "  https://docs.example/mcp  "})
    assert why is None and got == {"url": "https://docs.example/mcp"}


# -------------------------------------------------------------------------------------- 5. a kept app


@pytest.mark.parametrize(
    "content",
    [
        b"[]",
        b'"text"',
        b'{"html": "<p>hi</p>"}',
        b"not json",
        pytest.param(b"[" * 100_000, id="nested too deep"),
        b'{"html": "", "server": "s", "tools": {"show": 1}, "ui": {}}',
    ],
)
def test_a_kept_app_file_of_another_shape_is_no_app(tmp_path, content):
    """A file in .orch/local/mcp-apps whose name fits its content but that orch did not write (a helper can
    write there): `load` gave it back or ended in a traceback, and a call of it ended in a TypeError or
    KeyError instead of "not kept here"."""
    app = hashlib.sha256(content).hexdigest()
    p = mcpapps._file(tmp_path, app)
    p.parent.mkdir(parents=True)
    p.write_bytes(content)
    assert mcpapps.load(tmp_path, app) is None
    with pytest.raises(mcpapps.Refused, match="not kept here"):
        mcpapps.call(tmp_path, app, "tools/call", "show")

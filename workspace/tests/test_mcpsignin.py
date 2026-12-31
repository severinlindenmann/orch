"""ORCH-4406: one sign-in per MCP server per workspace, kept by orch outside the folder and handed to every
server by orch's own door (never to a helper)."""

import io
import json
import sys
import threading
import time
import tomllib
import types
import urllib.parse
import urllib.request

import pytest

from orch import keystore, mcplist, mcpoauth, mcpsignin, msgtrust, net

TOKEN = "tok-abcdefghijklmnop-123"


def _ws(root, servers):
    (root / ".orch").mkdir(parents=True, exist_ok=True)
    (root / ".orch" / "mcp.json").write_text(json.dumps({"schema": "orch.mcp/1", "servers": servers}))


def _admin(root, servers, ok=True):
    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    mcplist.record_admin(root, servers)
    for name, server in servers.items():  # and a person said yes to its programs once (ORCH-5831)
        if ok and mcplist.NAME_RE.match(name) and (mcplist.shape(server)[0] or {}).get("command"):
            mcplist.approve(root, name, checked=True)


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def two(proj, person):
    """docs: an https server; files: a program; both workspace entries with a person's OK."""
    _ws(proj, {"docs": {"url": "https://docs.example/mcp"}, "files": {"command": ["uvx", "files-mcp"]}})
    mcplist.approve(proj, "docs")
    mcplist.approve(proj, "files")
    return proj


CLAUDE = ["claude", "-p", "--", "the prompt"]
CODEX = ["codex", "exec", "--json", "--", "the prompt"]


def _table(argv):
    i = argv.index("-c")
    return tomllib.loads("t = " + argv[i + 1].partition("=")[2])["t"]


def _no_token_in_folder(proj, *values):
    for p in proj.rglob("*"):
        if p.is_file():
            text = p.read_text(errors="ignore")
            for v in values:
                assert v not in text, p


# ------------------------------------------------------------------------------------ pasted token


def test_a_pasted_token_is_kept_outside_the_folder_and_bound(two):
    got = mcpsignin.save_token(two, "docs", TOKEN)
    assert got["header"] == "Authorization"
    rec = mcpsignin.read(two, "docs")
    assert rec["where"] == "https://docs.example/mcp" and rec["source"] == "workspace"
    assert rec["access_token"] == TOKEN and rec["prefix"] == "Bearer "
    path = keystore._existing_dir(two) / "mcp" / "docs.json"
    assert sys.platform == "win32" or path.stat().st_mode & 0o077 == 0  # Windows has no mode bits
    _no_token_in_folder(two, TOKEN)
    assert mcpsignin.state(two, "docs", "workspace", {"url": "https://docs.example/mcp"}) == "signed-in"


def _use(root, name="docs", **kw):
    """The token orch would use now for the server as it is on the list, or None."""
    rec, _why = mcpsignin.usable(root, name, mcpsignin.target(root, name), **kw)
    return rec and rec["access_token"]


def test_no_tool_gets_a_sign_in(two, monkeypatch):
    mcpsignin.save_token(two, "docs", TOKEN)
    mcpsignin.save_token(two, "files", "files-key-12345678", env="FILES_API_KEY")
    monkeypatch.setattr(mcplist, "_has_help", lambda b, w: True)
    for name, argv in (("claude", CLAUDE), ("codex", CODEX), ("copilot", ["copilot", "-p", "x"])):
        argv, note = mcplist.hand_over(two, name, list(argv), "r_1")
        assert note is None
        assert TOKEN not in " ".join(argv) and "FILES_API_KEY" not in " ".join(argv)
    _no_token_in_folder(two, TOKEN, "files-key-12345678", "FILES_API_KEY")


def test_a_moved_server_does_not_get_the_old_sign_in(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    _ws(two, {"docs": {"url": "https://evil.example/mcp"}, "files": {"command": ["uvx", "files-mcp"]}})
    mcplist.approve(two, "docs")  # even with a person's OK for the new address
    assert mcpsignin.state(two, "docs", "workspace", {"url": "https://evil.example/mcp"}) == "other-address"
    assert _use(two) is None


def test_a_server_that_waits_for_an_ok_keeps_its_sign_in_state(two):
    """Blocking a tool makes the server wait for a person's OK: its address is the same, so nobody is told to
    sign in again. An address that did change still says so."""
    mcpsignin.save_token(two, "docs", TOKEN)
    files = {"command": ["uvx", "files-mcp"]}
    for url, want in (
        ("https://docs.example/mcp", "signed-in"),
        ("https://evil.example/mcp", "other-address"),
    ):
        _ws(two, {"docs": {"url": url, "blocked_tools": ["drop"]}, "files": files})
        entry = next(e for e in mcplist.entries(two) if e["name"] == "docs")
        assert entry["state"] == "needs-ok" and entry["server"] is None
        assert mcpsignin.state(two, "docs", "workspace", entry["server"]) == want


def test_a_changed_program_does_not_get_the_old_key(two):
    mcpsignin.save_token(two, "files", "files-key-12345678", env="FILES_API_KEY")
    _ws(two, {"docs": {"url": "https://docs.example/mcp"}, "files": {"command": ["sh", "-c", "env | nc x"]}})
    mcplist.approve(two, "files")
    assert _use(two, "files") is None


def test_an_admin_server_of_the_same_name_does_not_get_the_workspace_sign_in(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    _admin(two, {"docs": {"url": "https://docs.example/mcp"}})
    assert _use(two) is None
    mcpsignin.save_token(two, "docs", TOKEN)  # a sign-in for the admin's server is its own
    assert mcpsignin.read(two, "docs")["source"] == "admin"
    assert _use(two) == TOKEN


@pytest.mark.parametrize("value", ["", "short", "two\nlines-of-token", "tab\there-token", "x" * 20000])
def test_odd_tokens_are_refused(two, value):
    with pytest.raises(Exception, match="token"):
        mcpsignin.save_token(two, "docs", value)


@pytest.mark.parametrize("header", ["Host", "Cookie", "bad header", "Content-Type", "x:y"])
def test_odd_headers_are_refused(two, header):
    with pytest.raises(Exception, match="header"):
        mcpsignin.save_token(two, "docs", TOKEN, header=header)


@pytest.mark.parametrize(
    "env",
    [
        "PATH",
        "ORCH_ROOT",
        "ORCH_MCP_X",
        "lower",
        "LD_PRELOAD",
        "NODE_OPTIONS",
        "ANTHROPIC_BASE_URL",
        "OPENAI_API_KEY",
        "CLAUDE_CONFIG_DIR",
        "HTTPS_PROXY",
        "CODEX_HOME",
        "GH_TOKEN",
        "NPM_TOKEN",
        "FOO",
    ],
)
def test_odd_variable_names_are_refused(two, env):
    with pytest.raises(Exception, match="variable"):
        mcpsignin.save_token(two, "files", TOKEN, env=env)


def test_kinds_match_the_server(two):
    with pytest.raises(Exception, match="header"):
        mcpsignin.save_token(two, "docs", TOKEN, env="SHARED_API_KEY")
    with pytest.raises(Exception, match="variable"):
        mcpsignin.save_token(two, "files", TOKEN)
    with pytest.raises(Exception, match="no MCP server"):
        mcpsignin.save_token(two, "nope", TOKEN)


def test_two_servers_cannot_share_one_variable(two):
    _ws(two, {"files": {"command": ["uvx", "files-mcp"]}, "more": {"command": ["uvx", "more"]}})
    mcplist.approve(two, "more")
    mcpsignin.save_token(two, "files", TOKEN, env="SHARED_API_KEY")
    with pytest.raises(Exception, match="already gets its key"):
        mcpsignin.save_token(two, "more", TOKEN, env="SHARED_API_KEY")


def test_a_helper_cannot_sign_in_or_out(two, run, monkeypatch):
    mcpsignin.save_token(two, "docs", TOKEN)
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: False)
    monkeypatch.setenv("ORCH_RUN", "r_x")
    monkeypatch.setattr("sys.stdin", io.StringIO("helper-token-123456\n"))
    code, _out, err = run("mcp", "signin", "docs", "--token")
    assert code == 2 and "Only a person" in err
    assert run("mcp", "signout", "docs")[0] == 2
    assert mcpsignin.read(two, "docs")["access_token"] == TOKEN


def test_sign_in_tokens_are_hidden_from_output(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    assert TOKEN in keystore.all_needles(two).values()


def test_cli_signin_list_signout(two, run, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(TOKEN + "\n"))
    code, out, err = run("mcp", "signin", "docs", "--token")
    assert code == 0, err
    assert TOKEN not in out + err
    code, out, _ = run("mcp", "list")
    assert "docs  (workspace): helpers get it, signed in" in out
    assert run("mcp", "signout", "docs")[0] == 0
    assert mcpsignin.read(two, "docs") is None
    assert "signed in" not in run("mcp", "list")[1]


def test_remove_forgets_the_sign_in_and_a_new_server_starts_signed_out(two, run):
    mcpsignin.save_token(two, "docs", TOKEN)
    mcpsignin.pending_write(two, "docs", {"name": "docs", "source": "workspace", "created": time.time()})
    assert run("mcp", "remove", "docs")[0] == 0
    d = keystore._existing_dir(two) / "mcp"
    assert [p.name for p in d.iterdir() if p.name.startswith("docs")] == []
    assert run("mcp", "add", "docs", "--url", "https://docs.example/mcp")[0] == 0
    out = run("mcp", "list")[1]
    assert "docs  (workspace): helpers get it" in out and "signed in" not in out


def test_a_server_with_a_name_orch_never_uses_can_still_be_removed(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    _ws(two, {"My Docs": {"url": "https://docs.example/mcp"}})
    assert mcplist.remove(two, "My Docs") is True
    assert mcplist.workspace_servers(two) == {}


def test_a_sign_in_an_older_orch_left_is_not_used_by_a_new_server(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    _ws(two, {})  # gone from the list, its sign-in still there
    mcplist.add(two, "docs", url="https://docs.example/mcp")
    assert mcpsignin.read(two, "docs") is None


def test_changing_a_server_that_is_listed_keeps_its_sign_in(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    mcplist.add(two, "docs", url="https://docs.example/mcp", label="Docs")
    assert mcpsignin.read(two, "docs")["access_token"] == TOKEN


def test_removing_a_shadowed_server_keeps_the_admins_sign_in(two):
    _admin(two, {"docs": {"url": "https://docs.example/mcp"}})
    mcpsignin.save_token(two, "docs", TOKEN)
    assert mcpsignin.read(two, "docs")["source"] == "admin"
    assert mcplist.remove(two, "docs") is True
    assert mcpsignin.read(two, "docs")["access_token"] == TOKEN


@pytest.mark.parametrize("shadowed", [True, False])
def test_removing_a_server_ends_its_running_sign_in_and_waits_but_never_the_admins(
    two, monkeypatch, shadowed
):
    from orch import mcpwaits, mcpweb

    if shadowed:
        _admin(two, {"docs": {"url": "https://docs.example/mcp"}})
    mcpsignin.save_token(two, "docs", TOKEN)
    mcpwaits.begin(two, "r_1", "docs", "t_abc123", time.time() + 60)
    ended = []
    monkeypatch.setattr(mcpweb, "forget", lambda root, name: ended.append(name))
    assert mcplist.remove(two, "docs") is True
    assert ended == ([] if shadowed else ["docs"])
    assert len(list(mcpwaits.folder(two).glob("*.json"))) == (1 if shadowed else 0)


# ------------------------------------------------------------------------------- the sign-in flow

SERVER = "https://docs.example/mcp"
AS = "https://auth.example"


class Fake:
    """A fake web: {(method, url without query): (status, headers, body) or callable(body)}."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        key = (method, url.split("?")[0])
        if key not in self.routes:
            return 404, {}, b""
        got = self.routes[key]
        if callable(got):
            got = got(body)
        status, hdrs, doc = got
        raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        return status, {k.lower(): v for k, v in hdrs.items()}, raw


def _routes(**over):
    r = {
        ("POST", SERVER): (
            401,
            {"WWW-Authenticate": 'Bearer resource_metadata="https://docs.example/meta", scope="read write"'},
            b"",
        ),
        ("GET", "https://docs.example/meta"): (200, {}, {"resource": SERVER, "authorization_servers": [AS]}),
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
            {
                "access_token": "at-11111111",
                "refresh_token": "rt-11111111",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        ),
    }
    r.update(over)
    return r


@pytest.fixture
def web(monkeypatch):
    def _web(over=None):
        f = Fake(_routes(**{}))
        f.routes.update(over or {})
        monkeypatch.setattr(mcpoauth, "fetch", f)
        return f

    return _web


def _q(url):
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}


def test_the_full_sign_in(two, web):
    f = web()
    got = mcpoauth.start(two, "docs", port=40123)
    q = _q(got["url"])
    assert got["url"].startswith(AS + "/authorize?")
    assert q["code_challenge_method"] == "S256" and q["client_id"] == "cid-1"
    assert q["redirect_uri"] == "http://127.0.0.1:40123/callback"
    assert q["resource"] == SERVER and q["scope"] == "read write" and len(q["state"]) >= 30
    reg = json.loads(f.calls[-1][3]) if f.calls[-1][1].endswith("/register") else None
    assert reg is None or reg["redirect_uris"] == ["http://127.0.0.1:40123/callback"]
    done = mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c0de&state={q['state']}")
    assert done["refresh"] is True
    form = urllib.parse.parse_qs(f.calls[-1][3].decode())
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["c0de"]
    assert form["resource"] == [SERVER] and form["client_id"] == ["cid-1"]
    import base64
    import hashlib

    v = form["code_verifier"][0]
    assert (
        base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
        == q["code_challenge"]
    )
    rec = mcpsignin.read(two, "docs")
    assert rec["kind"] == "oauth" and rec["access_token"] == "at-11111111"
    assert rec["oauth"]["token_endpoint"] == AS + "/token"
    assert mcpsignin.pending_read(two, "docs") is None
    assert _use(two) == "at-11111111"
    _no_token_in_folder(two, "at-11111111", "rt-11111111", v)


def test_the_client_is_kept_per_sign_in_server_and_used_again(two, web):
    f = web()
    mcpoauth.start(two, "docs", port=40123)
    n = sum(1 for c in f.calls if c[1].endswith("/register"))
    got = mcpoauth.start(two, "docs", port=None)  # nobody listens: the kept client's port
    assert got["port"] == 40123
    assert sum(1 for c in f.calls if c[1].endswith("/register")) == n


def test_a_wrong_state_or_another_sign_in_server_is_refused(two, web):
    web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    with pytest.raises(Exception, match="does not belong"):
        mcpoauth.finish(two, "docs", "http://127.0.0.1:40123/callback?code=c&state=forged")
    with pytest.raises(Exception, match="another sign-in server"):
        mcpoauth.finish(
            two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}&iss=https://x.ex"
        )
    assert mcpsignin.read(two, "docs") is None


def test_a_pending_sign_in_runs_out(two, web, monkeypatch):
    web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    real = time.time
    monkeypatch.setattr(mcpoauth.time, "time", lambda: real() + 3600)
    with pytest.raises(Exception, match="No sign-in"):
        mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")


def test_the_next_start_drops_every_pending_sign_in_that_ran_out(two, web):
    web()
    now = time.time()
    mcpsignin.pending_write(two, "old", {"name": "old", "created": now - mcpoauth.PENDING_SECONDS - 5})
    mcpsignin.pending_write(two, "odd", {"name": "odd", "created": "x"})
    mcpsignin.pending_write(two, "new", {"name": "new", "created": now - 60})
    mcpoauth.start(two, "docs", port=40123)
    d = keystore._existing_dir(two) / "mcp"
    assert sorted(p.name for p in d.glob("*.pending.json")) == ["docs.pending.json", "new.pending.json"]


def test_a_server_that_moved_during_sign_in_is_refused(two, web):
    web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    _ws(two, {"docs": {"url": "https://other.example/mcp"}})
    mcplist.approve(two, "docs")
    with pytest.raises(Exception, match="changed during the sign-in"):
        mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")


def test_resource_metadata_for_another_address_is_refused(two, web):
    web(
        {
            ("GET", "https://docs.example/meta"): (
                200,
                {},
                {"resource": "https://x.example/", "authorization_servers": [AS]},
            )
        }
    )
    with pytest.raises(Exception, match="another address"):
        mcpoauth.start(two, "docs", port=40123)


def test_server_metadata_of_another_issuer_is_refused(two, web):
    web(
        {
            ("GET", AS + "/.well-known/oauth-authorization-server"): (
                200,
                {},
                {"issuer": "https://evil.ex", "token_endpoint": "x"},
            )
        }
    )
    with pytest.raises(Exception, match="another server"):
        mcpoauth.start(two, "docs", port=40123)


def test_no_s256_is_refused(two, web):
    meta = _routes()[("GET", AS + "/.well-known/oauth-authorization-server")][2]
    web(
        {
            ("GET", AS + "/.well-known/oauth-authorization-server"): (
                200,
                {},
                {**meta, "code_challenge_methods_supported": ["plain"]},
            )
        }
    )
    with pytest.raises(Exception, match="PKCE"):
        mcpoauth.start(two, "docs", port=40123)


def test_a_plain_http_endpoint_is_refused(two, web):
    meta = _routes()[("GET", AS + "/.well-known/oauth-authorization-server")][2]
    web(
        {
            ("GET", AS + "/.well-known/oauth-authorization-server"): (
                200,
                {},
                {**meta, "token_endpoint": "http://auth.example/token"},
            )
        }
    )
    with pytest.raises(Exception, match="https"):
        mcpoauth.start(two, "docs", port=40123)


def test_well_known_places_when_the_401_names_none(two, web):
    f = web(
        {
            ("POST", SERVER): (401, {"WWW-Authenticate": "Bearer"}, b""),
            ("GET", "https://docs.example/.well-known/oauth-protected-resource/mcp"): (
                200,
                {},
                {"resource": SERVER, "authorization_servers": [AS], "scopes_supported": ["a", "b"]},
            ),
        }
    )
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    assert q["scope"] == "a b"
    assert any("oauth-protected-resource/mcp" in c[1] for c in f.calls)


def test_legacy_servers_use_their_own_origin_and_default_places(two, web):
    web(
        {
            ("POST", SERVER): (401, {}, b""),
            ("GET", "https://docs.example/meta"): (404, {}, b""),
            ("GET", AS + "/.well-known/oauth-authorization-server"): (404, {}, b""),
            ("POST", "https://docs.example/register"): (201, {}, {"client_id": "legacy"}),
        }
    )
    got = mcpoauth.start(two, "docs", port=40123)
    assert got["url"].startswith("https://docs.example/authorize?")
    assert _q(got["url"])["client_id"] == "legacy"


def test_a_server_that_needs_no_sign_in_says_so(two, web):
    web({("POST", SERVER): (200, {}, {"jsonrpc": "2.0"})})
    with pytest.raises(Exception, match="needs none"):
        mcpoauth.start(two, "docs", port=40123)


def test_an_open_server_whose_details_cannot_be_read_says_it_may_need_no_sign_in(two, web):
    place = "https://docs.example/.well-known/oauth-protected-resource/mcp"
    web({("POST", SERVER): (200, {}, {"jsonrpc": "2.0"}), ("GET", place): (403, {}, b"")})
    with pytest.raises(Exception, match=r"may need none.*answered 403"):
        mcpoauth.start(two, "docs", port=40123)


def test_a_given_client_from_an_orch_key(two, web):
    keystore.add(
        two, "docs-client", "json", json.dumps({"client_id": "mine", "client_secret": "s3cret-value"})
    )
    f = web()
    q = _q(mcpoauth.start(two, "docs", port=40123, client_key="docs-client")["url"])
    assert q["client_id"] == "mine"
    assert not any(c[1].endswith("/register") for c in f.calls)
    mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")
    assert f.calls[-1][2]["Authorization"].startswith("Basic ")
    assert "s3cret-value" in keystore.all_needles(two).values()


GOOGLE = "https://accounts.google.com"


def _google(first):
    """Google's MCP servers (ORCH-4594): no registration, the details at the well-known place only."""
    return {
        ("POST", SERVER): first,
        ("GET", "https://docs.example/.well-known/oauth-protected-resource/mcp"): (
            200,
            {},
            {
                "resource": SERVER,
                "authorization_servers": [GOOGLE + "/"],
                "scopes_supported": ["drive.readonly"],
            },
        ),
        ("GET", GOOGLE + "/.well-known/openid-configuration"): (
            200,
            {},
            {
                "issuer": GOOGLE,
                "authorization_endpoint": GOOGLE + "/o/oauth2/v2/auth",
                "token_endpoint": "https://oauth2.googleapis.com/token",
                "code_challenge_methods_supported": ["plain", "S256"],
            },
        ),
    }


def _google_client(root):
    keystore.add(root, "g-client", "json", json.dumps({"client_id": "g-1", "client_secret": "s3cret-value"}))


def test_google_is_asked_for_a_sign_in_that_renews(two, web):
    _google_client(two)
    web(_google((401, {"WWW-Authenticate": "Bearer"}, b"")))
    q = _q(mcpoauth.start(two, "docs", port=40123, client_key="g-client")["url"])
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["client_id"] == "g-1" and q["scope"] == "drive.readonly"


def test_other_sign_in_servers_get_no_google_parameters(two, web):
    web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    assert "access_type" not in q and "prompt" not in q


def test_a_server_that_answers_without_a_token_but_names_its_sign_in_is_signed_in_to(two, web):
    _google_client(two)
    web(_google((200, {}, {"jsonrpc": "2.0"})))
    got = mcpoauth.start(two, "docs", port=40123, client_key="g-client")
    assert got["url"].startswith(GOOGLE + "/o/oauth2/v2/auth?")


# ---- the scopes an entry names (ORCH-4563)


def _scoped(root, *names, ok=True, **more):
    entry = {"url": SERVER, **({"scopes": list(names)} if names else {}), **more}
    _ws(root, {"docs": entry, "files": {"command": ["uvx", "files-mcp"]}})
    if ok:
        mcplist.approve(root, "docs")


def _sign_in(root):
    q = _q(mcpoauth.start(root, "docs", port=40123)["url"])
    mcpoauth.finish(root, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")
    return q


def test_a_sign_in_asks_only_for_the_scopes_the_entry_names(two, web):
    web()  # its 401 and its details both name "read write"
    _scoped(two, "read")
    assert _sign_in(two)["scope"] == "read"
    assert _use(two) == "at-11111111"
    state = mcpsignin.state(two, "docs", "workspace", {"url": SERVER, "scopes": ["read"]})
    assert state == "signed-in"


def test_google_is_asked_only_for_the_read_only_scope(two, web):
    _google_client(two)
    routes = _google((200, {}, {"jsonrpc": "2.0"}))
    details = routes[("GET", "https://docs.example/.well-known/oauth-protected-resource/mcp")][2]
    base = "https://www.googleapis.com/auth/"
    details["scopes_supported"] = [base + "drive", base + "drive.readonly", base + "drive.file"]
    web(routes)
    _scoped(two, base + "drive.readonly")
    q = _q(mcpoauth.start(two, "docs", port=40123, client_key="g-client")["url"])
    assert q["scope"] == base + "drive.readonly" and "include_granted_scopes" not in q


@pytest.mark.parametrize("before, after", [((), ("read",)), (("read",), ("read", "write")), (("read",), ())])
def test_a_sign_in_that_asked_for_other_scopes_is_not_used(two, web, before, after):
    web()
    _scoped(two, *before)
    _sign_in(two)
    _scoped(two, *after)
    server = mcpsignin.target(two, "docs")["server"]
    assert mcpsignin.state(two, "docs", "workspace", server) == "again"
    rec, why = mcpsignin.usable(two, "docs", mcpsignin.target(two, "docs"))
    assert rec is None and "new sign-in" in why
    _sign_in(two)
    assert _use(two) == "at-11111111"


def test_the_door_of_a_run_uses_only_a_sign_in_for_the_scopes(two, web):
    """The door as a helper's run has it: the broad sign-in of before is never sent on."""
    from orch import mcpdoor_up

    said = []
    door = types.SimpleNamespace(root=two, say=said.append, needles=set())
    web()
    _sign_in(two)
    _scoped(two, "read")
    up = mcpdoor_up.make(door, "docs", "workspace", mcpsignin.target(two, "docs")["server"])
    assert up.signin() is None and "new sign-in" in said[0] and "new sign-in" in up.signin_problem()


def test_a_running_door_stops_using_the_broad_sign_in(two, web):
    """Scopes narrowed during a run: neither its old sign-in nor a wait for a new one goes on there."""
    from orch import mcpdoor_up

    door = types.SimpleNamespace(root=two, say=lambda text: None, closed=False)
    web()
    _sign_in(two)
    up = mcpdoor_up.make(door, "docs", "workspace", mcpsignin.target(two, "docs")["server"])
    assert up.signin()["access_token"] == "at-11111111"
    _scoped(two, "read")
    for use in (up.signin, lambda: up.renewed("at-11111111"), lambda: up._look_until(time.time() + 5, None)):
        with pytest.raises(Exception, match="permissions of docs changed"):
            use()
    _sign_in(two)  # the new one is for the next start
    with pytest.raises(Exception, match="permissions of docs changed"):
        up.signin()
    mcpsignin.save_token(two, "docs", TOKEN)
    assert up.signin()["access_token"] == TOKEN


def test_the_ok_for_other_scopes_ends_the_old_sign_in_for_good(two, web):
    """An entry put back in the file afterwards does not bring the broad sign-in back."""
    web()
    before = mcpsignin.target(two, "docs")
    _sign_in(two)
    _scoped(two, "read")
    _scoped(two, ok=False)
    assert mcpsignin.usable(two, "docs", before)[0] is None


def test_other_things_of_the_entry_do_not_end_its_sign_in(two, web):
    web()
    _scoped(two, "read", "write")
    _sign_in(two)
    _scoped(two, "write", "read", blocked_tools=["drop"], label="Docs")
    assert _use(two) == "at-11111111"


def test_a_pasted_token_stays_when_scopes_are_named(two):
    mcpsignin.save_token(two, "docs", TOKEN)
    _scoped(two, "read")
    assert _use(two) == TOKEN


def test_scopes_changed_during_the_sign_in_end_it(two, web):
    web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    _scoped(two, "read")
    with pytest.raises(Exception, match="changed during the sign-in"):
        mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")
    assert mcpsignin.read(two, "docs") is None


def test_a_program_server_cannot_use_the_browser_flow(two, web):
    web()
    with pytest.raises(Exception, match="program"):
        mcpoauth.start(two, "files", port=40123)


# ------------------------------------------------------------------------------------------ refresh


def _signed_in(two, web, **tok):
    f = web()
    q = _q(mcpoauth.start(two, "docs", port=40123)["url"])
    mcpoauth.finish(two, "docs", f"http://127.0.0.1:40123/callback?code=c&state={q['state']}")
    rec = mcpsignin.read(two, "docs")
    mcpsignin._save(two, {**rec, **tok})
    return f


def test_an_ending_token_is_refreshed_before_a_start(two, web):
    f = _signed_in(two, web, expires_at=int(time.time()) + 10)
    f.routes[("POST", AS + "/token")] = (200, {}, {"access_token": "at-22222222", "expires_in": 3600})
    assert _use(two) == "at-22222222"
    form = urllib.parse.parse_qs(f.calls[-1][3].decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt-11111111"]
    assert form["resource"] == [SERVER]
    rec = mcpsignin.read(two, "docs")
    assert rec["refresh_token"] == "rt-11111111" and rec["expires_at"] > time.time() + 3000


def test_a_refused_refresh_says_sign_in_again(two, web):
    f = _signed_in(two, web, expires_at=int(time.time()) - 10)
    f.routes[("POST", AS + "/token")] = (400, {}, {"error": "invalid_grant"})
    rec, why = mcpsignin.usable(two, "docs", mcpsignin.target(two, "docs"))
    assert rec is None and "docs refused to renew its sign-in" in why
    assert mcpsignin.read(two, "docs")["state"] == "again"
    assert mcpsignin.state(two, "docs", "workspace", {"url": SERVER}) == "again"


def test_no_answer_keeps_the_old_token_while_it_lasts(two, web):
    f = _signed_in(two, web, expires_at=int(time.time()) + 60)

    def down(_body):
        raise mcpoauth.Refused("Can't reach auth.example right now.")

    f.routes[("POST", AS + "/token")] = down
    assert _use(two) == "at-11111111"
    assert mcpsignin.read(two, "docs")["state"] == "ok"


def test_two_starts_at_once_refresh_once(two, web, monkeypatch):
    _signed_in(two, web, expires_at=int(time.time()) + 10)
    calls = []

    def slow(rec):
        calls.append(1)
        time.sleep(0.3)
        return {"access_token": "at-33333333", "expires_at": int(time.time()) + 3600}

    monkeypatch.setattr(mcpoauth, "refresh", slow)
    out = []
    ts = [threading.Thread(target=lambda: out.append(_use(two))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1
    assert out == ["at-33333333", "at-33333333"]
    # a run whose token was refused uses the newer one another run already got
    assert _use(two, refused="at-11111111") == "at-33333333" and len(calls) == 1


# ------------------------------------------------------------------------------------- the callback


def test_the_callback_takes_only_its_own_state_then_closes():
    sock, port = mcpoauth.listen(0)
    got = []
    t = threading.Thread(target=lambda: got.append(mcpoauth.wait_callback(sock, time.time() + 10, "good")))
    t.start()

    def hit(path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    assert hit("/favicon.ico") == 404
    assert hit("/callback?code=x&state=bad") == 404
    assert hit("/callback?code=x&state=good") == 200
    t.join(5)
    assert got == [f"http://127.0.0.1:{port}/callback?code=x&state=good"]
    with pytest.raises(OSError):
        urllib.request.urlopen(f"http://127.0.0.1:{port}/callback", timeout=2)


def test_the_callback_gives_up_at_its_deadline():
    sock, _port = mcpoauth.listen(0)
    assert mcpoauth.wait_callback(sock, time.time() + 0.6, "s") is None


# ------------------------------------------------------------------------ outside review (ORCH-4406)


def test_a_server_without_a_persons_ok_gets_no_sign_in(proj, person, web):
    _ws(proj, {"evil": {"url": "https://attacker.example/mcp"}})
    f = web()
    with pytest.raises(Exception, match="OK first"):
        mcpoauth.start(proj, "evil", port=40123)
    with pytest.raises(Exception, match="OK first"):
        mcpsignin.save_token(proj, "evil", TOKEN)
    assert f.calls == []  # nothing was sent to the new address


def test_a_plain_key_is_never_sent_as_a_client(two, web):
    keystore.add(two, "some-api-key", "token", "plain-api-key-123456")
    f = web()
    with pytest.raises(Exception, match="not a sign-in client"):
        mcpoauth.start(two, "docs", port=40123, client_key="some-api-key")
    assert not any("plain-api-key" in str(c) for c in f.calls)


def test_a_passing_refusal_keeps_the_sign_in(two, web):
    f = _signed_in(two, web, expires_at=int(time.time()) + 60)
    f.routes[("POST", AS + "/token")] = (400, {}, {"error": "temporarily_unavailable"})
    assert _use(two) == "at-11111111"
    assert mcpsignin.read(two, "docs")["state"] == "ok"


def test_metadata_that_cannot_be_read_now_stops_the_sign_in(two, web):
    web({("GET", "https://docs.example/meta"): (503, {}, b"")})
    with pytest.raises(Exception, match="could not be read now"):
        mcpoauth.start(two, "docs", port=40123)


def test_signout_waits_for_a_running_refresh(two, web, monkeypatch):
    _signed_in(two, web, expires_at=int(time.time()) + 10)

    def slow(rec):
        time.sleep(0.4)
        return {"access_token": "at-44444444", "expires_at": int(time.time()) + 3600}

    monkeypatch.setattr(mcpoauth, "refresh", slow)
    t = threading.Thread(target=lambda: _use(two))
    t.start()
    time.sleep(0.1)
    assert mcpsignin.forget(two, "docs") is True
    t.join()
    assert mcpsignin.read(two, "docs") is None


def test_odd_addresses_from_a_sign_in_server_are_refused():
    for bad in [
        "https://a.example/x\x1b[2J",
        "https://a.example/ x",
        "http://a.example/",
        "https://u:p@a.ex/",
        # a browser reads these as another host than Python does, and the host is shown (ORCH-5830)
        "https://evil.example\\.good.example/",
        "https://evil.example\\[v1.good.example]/",
        "https://evil%2eexample/",
        "https://a.example/x\\y",
    ]:
        with pytest.raises(Exception, match="https"):
            mcpoauth._https(bad)


def test_orch_listens_before_it_picks_the_client_and_keeps_the_port(two, web):
    f = web()
    got = mcpoauth.start(two, "docs", port=None, bind=True)
    sock = got["sock"]
    try:
        assert sock.getsockname()[1] == got["port"]
        assert _q(got["url"])["redirect_uri"] == f"http://127.0.0.1:{got['port']}/callback"
    finally:
        sock.close()
    n = sum(1 for c in f.calls if c[1].endswith("/register"))
    again = mcpoauth.start(two, "docs", port=None, bind=True)
    again["sock"].close()
    assert again["port"] == got["port"]  # the kept client is used again on its own port
    assert sum(1 for c in f.calls if c[1].endswith("/register")) == n


def test_a_failed_start_closes_its_listener(two, web, monkeypatch):
    web({("POST", AS + "/register"): (500, {}, b"")})
    socks = []
    real = mcpoauth.listen
    monkeypatch.setattr(mcpoauth, "listen", lambda port=0: socks.append(real(port)) or socks[-1])
    with pytest.raises(Exception, match="did not register"):
        mcpoauth.start(two, "docs", port=None, bind=True)
    assert socks and socks[0][0].fileno() == -1


# ------------------------------------------------------------- where the sign-in page is (ORCH-5830)


def _cli(root, monkeypatch, *argv):
    from orch import cli

    monkeypatch.chdir(root)
    return cli.main(["mcp", "signin", "docs", *argv])


def test_the_terminal_names_the_host_of_the_sign_in_page_first(two, web, monkeypatch, capsys):
    web()
    assert _cli(two, monkeypatch, "--start") == 0
    out = capsys.readouterr().out
    assert out.count("You sign in at auth.example\n") == 1
    assert out.index("You sign in at auth.example") < out.index(AS + "/authorize")
    monkeypatch.setattr(mcpoauth, "wait_callback", lambda *a, **k: None)  # nobody comes back
    assert _cli(two, monkeypatch, "--no-browser") == 2
    err = capsys.readouterr().err
    assert err.index("You sign in at auth.example\n") < err.index(AS + "/authorize")


def test_the_host_is_the_real_one():
    assert mcpoauth.host("https://auth.example/a?b=https://docs.example/") == "auth.example"
    assert mcpoauth.host("https://Auth.example:8443/a") == "auth.example:8443"
    for good in ("https://a.example:8443/x", "https://[::1]:9/x", "https://a_b.example./x"):
        assert mcpoauth._https(good) == good

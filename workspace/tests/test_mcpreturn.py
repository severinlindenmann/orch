"""ORCH-4620: the https return address of an MCP sign-in (contracts/mcp-return.md)."""

import json
import socket
from pathlib import Path

import pytest
from test_mcpsignin import AS, SERVER, _google, _google_client, _q, person, two, web  # noqa: F401 - fixtures

from orch import mcpoauth, mcpreturn, mcpsignin, net
from orch.errors import Refused

VEC = json.loads(
    (Path(__file__).parents[2] / "contracts" / "vectors" / "mcp-return-v1.json").read_text(encoding="utf-8")
)
NAME = "https://ws-orch.internal.example.org"
WS = "ws_abc1234567"
META = ("GET", AS + "/.well-known/oauth-authorization-server")


def _https_name(root, url=NAME):
    (root / ".orch").mkdir(exist_ok=True)
    (root / ".orch" / "config.toml").write_text(
        f'[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\nlisten_url = "{url}"\n'
    )


def _relay(root, url="https://relay.example.org"):
    net.write_json(net.secrets_dir(root) / "relay.json", {"url": url, "workspace": WS, "token": "t"}, True)


def _meta(f, **over):
    status, hdrs, doc = f.routes[META]
    f.routes[META] = (status, hdrs, {k: v for k, v in {**doc, **over}.items() if v is not None})


def _registrations(f):
    return [json.loads(c[3]) for c in f.calls if c[1].endswith("/register")]


def test_the_ids_and_the_workspace_descriptions_match_the_contract(proj):
    for v in VEC["servers"]:
        assert mcpreturn.server_id(v["issuer"]) == v["server"]
    for v in VEC["workspace"]:
        _https_name(proj, v["base"])
        assert mcpreturn.document(proj, v["path"]) == v["document"]
    for path in VEC["workspace_404"]:
        assert mcpreturn.document(proj, path) is None, path


def test_no_https_name_no_description_and_no_way_back(two, web):  # noqa: F811
    web()
    path = VEC["workspace"][0]["path"]
    assert mcpreturn.document(two, path) is None
    with pytest.raises(Refused, match="no https address of its own"):
        mcpoauth.start(two, "docs", via="workspace")
    with pytest.raises(Refused, match="not connected to a relay"):
        mcpoauth.start(two, "docs", via="relay")
    _relay(two, "http://127.0.0.1:19000")
    with pytest.raises(Refused, match="no https address"):
        mcpoauth.start(two, "docs", via="relay")


def test_the_relay_address_is_the_one_the_relay_describes(proj):
    for v in VEC["relay"]:
        _relay(proj, v["base"])
        issuer = next(s["issuer"] for s in VEC["servers"] if v["path"].endswith(s["server"]))
        at = mcpreturn.address(proj, "relay", issuer)
        assert at == {"client": v["document"]["client_id"], "return": v["document"]["redirect_uris"][0]}


def test_a_new_return_address_registers_again_and_the_old_one_stays(two, web):  # noqa: F811
    f = web()
    mcpoauth.start(two, "docs", port=40123)
    _https_name(two)
    got = mcpoauth.start(two, "docs", via="workspace")
    want = f"{NAME}/mcp/return/{mcpreturn.server_id(AS)}"
    assert got["redirect"] == want == _q(got["url"])["redirect_uri"]
    assert got["port"] is None and got["sock"] is None
    assert [r["redirect_uris"] for r in _registrations(f)] == [["http://127.0.0.1:40123/callback"], [want]]
    mcpoauth.start(two, "docs", via="workspace")
    assert mcpoauth.start(two, "docs", port=None)["port"] == 40123
    assert len(_registrations(f)) == 2  # both kept
    _https_name(two, "https://new.example.org")
    mcpoauth.start(two, "docs", via="workspace")
    assert _registrations(f)[-1]["redirect_uris"][0].startswith("https://new.example.org/")


def test_through_the_relay_the_description_is_the_client_when_the_server_reads_it(two, web):  # noqa: F811
    f = web()
    _relay(two)
    _meta(f, client_id_metadata_document_supported=True)
    q = _q(mcpoauth.start(two, "docs", via="relay")["url"])
    tail = f"{WS}/{mcpreturn.server_id(AS)}"
    assert q["client_id"] == f"https://relay.example.org/mcp/client/{tail}"
    assert q["redirect_uri"] == f"https://relay.example.org/mcp/return/{tail}"
    assert _registrations(f) == []
    mcpoauth.finish(two, "docs", f"{q['redirect_uri']}?code=c&state={q['state']}")
    # renewed later with the client it was made with
    assert mcpsignin.read(two, "docs")["oauth"]["client_id"] == q["client_id"]


def test_through_the_relay_open_registration_is_the_second_choice(two, web):  # noqa: F811
    f = web()
    _relay(two)
    assert _q(mcpoauth.start(two, "docs", via="relay")["url"])["client_id"] == "cid-1"
    assert len(_registrations(f)) == 1


@pytest.mark.parametrize(
    "found, ok",
    [(["100.80.1.2"], False), (["10.0.0.4"], False), (["8.8.8.8", "10.0.0.4"], False), (["8.8.8.8"], True)],
)
def test_the_workspace_description_only_counts_where_it_can_be_read(two, web, monkeypatch, found, ok):  # noqa: F811
    f = web()
    _https_name(two)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda h, p, **k: [(socket.AF_INET, 1, 6, "", (a, p)) for a in found]
    )
    _meta(f, client_id_metadata_document_supported=True)
    assert _q(mcpoauth.start(two, "docs", via="workspace")["url"])["client_id"] == "cid-1"  # registers first
    _meta(f, registration_endpoint=None)
    if ok:
        q = _q(mcpoauth.start(two, "docs", via="workspace")["url"])
        assert q["client_id"] == f"{NAME}/mcp/client/{mcpreturn.server_id(AS)}"
    else:
        with pytest.raises(Refused, match="on a private network"):
            mcpoauth.start(two, "docs", via="workspace")


def test_an_answer_at_another_address_is_refused(two, web):  # noqa: F811
    web()
    _https_name(two)
    got = mcpoauth.start(two, "docs", via="workspace")
    state = _q(got["url"])["state"]
    other = f"{NAME}/mcp/return/{mcpreturn.server_id('https://evil.example')}"
    for at in (other, got["redirect"] + "/", "http://127.0.0.1:1/callback"):
        with pytest.raises(Refused, match="does not belong"):
            mcpoauth.finish(two, "docs", f"{at}?code=c&state={state}")
    assert mcpoauth.finish(two, "docs", f"{got['redirect']}?code=c&state={state}")["name"] == "docs"


def test_a_registration_with_another_return_address_is_refused(two, web):  # noqa: F811
    web(
        {
            ("POST", AS + "/register"): (
                201,
                {},
                {"client_id": "x", "redirect_uris": ["https://evil.example/"]},
            )
        }
    )
    _https_name(two)
    with pytest.raises(Refused, match="another return address"):
        mcpoauth.start(two, "docs", via="workspace")


@pytest.mark.parametrize("https", [True, False])
def test_a_registration_the_server_forgot_is_made_again(two, web, https):  # noqa: F811
    f = web({("POST", AS + "/token"): (401, {}, {"error": "invalid_client"})})
    _https_name(two)
    how = {"via": "workspace"} if https else {"port": 40123}
    got = mcpoauth.start(two, "docs", **how)
    with pytest.raises(mcpoauth.Denied):
        mcpoauth.finish(two, "docs", f"{got['redirect']}?code=c&state={_q(got['url'])['state']}")
    mcpoauth.start(two, "docs", **how)
    assert len(_registrations(f)) == 2


def test_a_registration_forgotten_before_a_renewal_is_made_again(two, web):  # noqa: F811
    f = web()
    _https_name(two)
    got = mcpoauth.start(two, "docs", via="workspace")
    mcpoauth.finish(two, "docs", f"{got['redirect']}?code=c&state={_q(got['url'])['state']}")
    f.routes[("POST", AS + "/token")] = (401, {}, {"error": "invalid_client"})
    rec = mcpsignin.read(two, "docs")
    mcpsignin._save(two, {**rec, "expires_at": 1})
    assert mcpsignin.usable(two, "docs", mcpsignin.target(two, "docs"))[0] is None
    mcpoauth.start(two, "docs", via="workspace")
    assert len(_registrations(f)) == 2


def test_a_refused_code_keeps_the_registration(two, web):  # noqa: F811
    f = web({("POST", AS + "/token"): (400, {}, {"error": "invalid_grant"})})
    _https_name(two)
    got = mcpoauth.start(two, "docs", via="workspace")
    with pytest.raises(mcpoauth.Denied):
        mcpoauth.finish(two, "docs", f"{got['redirect']}?code=c&state={_q(got['url'])['state']}")
    mcpoauth.start(two, "docs", via="workspace")
    assert len(_registrations(f)) == 1


def test_a_registration_whose_secret_ran_out_is_made_again(two, web):  # noqa: F811
    reg = {"client_id": "x", "client_secret": "s", "client_secret_expires_at": 1000}
    f = web({("POST", AS + "/register"): (201, {}, reg)})
    _https_name(two)
    mcpoauth.start(two, "docs", via="workspace")
    mcpoauth.start(two, "docs", via="workspace")
    assert len(_registrations(f)) == 2
    reg["client_secret_expires_at"] = 0  # 0: never runs out
    mcpoauth.start(two, "docs", via="workspace")
    mcpoauth.start(two, "docs", via="workspace")
    assert len(_registrations(f)) == 3


def test_google_uses_the_persons_web_client_at_the_https_address(two, web):  # noqa: F811
    f = web(_google((200, {}, {})))
    _google_client(two)
    _https_name(two)
    q = _q(mcpoauth.start(two, "docs", via="workspace", client_key="g-client")["url"])
    assert q["redirect_uri"] == f"{NAME}/mcp/return/{mcpreturn.server_id('https://accounts.google.com')}"
    assert q["access_type"] == "offline" and _registrations(f) == []
    with pytest.raises(Refused, match="set up by hand"):
        mcpoauth.start(two, "docs", via="workspace")

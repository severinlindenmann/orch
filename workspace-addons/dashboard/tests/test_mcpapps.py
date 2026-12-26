"""ORCH-4671: an MCP server's app page in Chat. The policy is built from the server's declared domains only (plain
https host names), the page is served by hash and only to the Chat page's own frame, always sandboxed."""

import functools
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("orch")
from orch import mcpapps as core

from orch_dashboard import actions, mcpapps
from orch_dashboard.server import make_server

FIX = Path(__file__).parent / "fixtures" / "mcp-app-csp.json"
APP = "<!doctype html><title>Weather</title><script>parent.postMessage({jsonrpc:'2.0',id:1,method:'ping'},'*')</script>"


@pytest.mark.parametrize(
    "entry,want",
    [
        ("https://maps.example.org", "https://maps.example.org"),
        ("maps.example.org", "https://maps.example.org"),
        ("https://*.example.org", "https://*.example.org"),
        ("HTTPS://CDN.Example.org/", "https://cdn.example.org"),
        ("http://maps.example.org", None),
        ("wss://maps.example.org", None),
        ("https://maps.example.org:8443", None),
        ("https://maps.example.org/path", None),
        ("https://user@maps.example.org", None),
        ("https://maps.example.org; script-src *", None),  # policy injection
        ("https://a.example.org https://b.example.org", None),
        ("https://a.example.org,b.example.org", None),
        ("'unsafe-eval'", None),
        ("*", None),
        ("*.com", None),
        ("https://127.0.0.1", None),
        ("https://10.0.0.8", None),
        ("https://localhost", None),
        ("https://printer.local", None),
        ("https://db.internal", None),
        ("https://xn--exmple-cua.org", None),  # punycode look-alike
        ("https://exämple.org", None),
        ("", None),
        (None, None),
        (42, None),
    ],
)
def test_domain_takes_only_plain_https_host_names(entry, want):
    assert core.domain(entry) == want


@pytest.mark.parametrize("entry", ["0x7f.0x1", "https://0x7f.0.0.0x1", "https://0xa9.0xfe.0xa9.0xfe", "a.0x"])
def test_an_address_written_as_hex_numbers_is_no_name(entry):
    """A browser reads a name that ends in a number, also a hex one, as an address: 0x7f.0x1 is 127.0.0.1. It passed
    as a name, so a server could declare this computer (or the network's own addresses) for its app (ORCH-5024,
    second round)."""
    assert core.domain(entry) is None
    assert core.domain("0x7f.example.org") == "https://0x7f.example.org"  # a name that only starts so
    assert "0x" not in mcpapps.policy({"csp": {"connectDomains": [entry]}})
    assert mcpapps.allowlist({"csp": {"resourceDomains": [entry]}}) == "()"


def test_domains_caps_and_drops():
    many = [f"https://h{i}.example.org" for i in range(20)] + ["https://h1.example.org", "nope"]
    taken, dropped = core.domains(many)
    assert len(taken) == core.MAX_DOMAINS and len(set(taken)) == len(taken)
    assert "nope" in dropped and "https://h19.example.org" in dropped


def test_policy_matches_the_shared_fixture():
    for case in json.loads(FIX.read_text())["cases"]:
        assert mcpapps.policy(case["ui"]) == case["csp"], case["name"]


def test_policy_without_declared_domains_reaches_nothing_outside():
    p = mcpapps.policy({})
    assert p.startswith("sandbox allow-scripts;")
    assert "connect-src 'none'" in p and "frame-src 'none'" in p and "object-src 'none'" in p
    assert "allow-same-origin" not in p and "http" not in p
    assert mcpapps.policy(None) == p == mcpapps.policy({"csp": "junk"})


def test_the_connection_list_holds_the_declared_domains_only():
    """ORCH-4754: the page policy does not stop a prerender link, this list does."""
    assert mcpapps.allowlist({}) == mcpapps.allowlist(None) == mcpapps.allowlist({"csp": "junk"}) == "()"
    ui = {
        "csp": {
            "connectDomains": ["https://api.example.org", 'https://x.example.org" "https://evil.example'],
            "resourceDomains": ["https://*.cdn.example.org", "https://api.example.org"],
            "frameDomains": ["https://frame.example.org"],
        }
    }
    assert mcpapps.allowlist(ui) == (
        '("https://*.cdn.example.org" "wss://*.cdn.example.org" "https://api.example.org" "wss://api.example.org")'
    )


def test_policy_ignores_frame_and_base_domains():
    p = mcpapps.policy(
        {"csp": {"frameDomains": ["https://x.example.org"], "baseUriDomains": ["https://x.example.org"]}}
    )
    assert "x.example.org" not in p


def test_page_answers_a_kept_app_with_its_own_policy(tmp_path):
    app = core.keep(tmp_path, "weather", APP, {"csp": {"connectDomains": ["https://api.example.org"]}})
    code, body, ctype, extra, csp = mcpapps.page(tmp_path, app)
    assert code == 200 and body.decode() == mcpapps.OPENING + APP and ctype.startswith("text/html")
    assert extra["Referrer-Policy"] == "no-referrer" and extra["Cache-Control"] == "no-store"
    assert "camera=()" in extra["Permissions-Policy"]
    assert extra["Connection-Allowlist"] == '("https://api.example.org" "wss://api.example.org")'
    assert "connect-src https://api.example.org wss://api.example.org" in csp
    assert mcpapps.page(tmp_path, "../" + app)[0] == 404
    assert mcpapps.page(tmp_path, "0" * 64)[0] == 404


def test_a_page_cannot_declare_a_closed_shadow_tree(tmp_path):
    html = "<div><template ShadowRootMode=closed><iframe srcdoc=x></iframe></template></div>"
    body = mcpapps.page(tmp_path, core.keep(tmp_path, "weather", html))[1].decode()
    assert "shadowrootmode" not in body.lower() and body.startswith("<!doctype html><script>")


def test_the_click_passes_the_core_answer_on_and_needs_the_person(tmp_path, monkeypatch):
    app = core.keep(tmp_path, "weather", APP, {}, [{"name": "book", "title": "Book a trip"}])
    monkeypatch.setattr("orch.mcplist.handed", lambda root: {"weather": {}})
    monkeypatch.setattr(core, "VIA", lambda root, server, method, params: {"content": [], "of": server})
    aid = (
        "0" * 20 + "-" + "a" * 8
    )  # as core.answer keeps it (it needs the computer's saved keys to compare with)
    kept = tmp_path / ".orch" / "local" / "mcp-answers" / "t_chat01" / f"{aid}.json"
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"server": "weather", "tool": "x", "app": app}), encoding="utf-8")
    args = {"app": app, "method": "tools/call", "name": "book", "arguments": {}}
    args |= {"ticket": "t_chat01", "answer": aid}
    with pytest.raises(actions.BadRequest, match="not allowed"):  # no yes to the app itself yet
        actions.run_op(tmp_path, None, "mcp-app.call", args, session=True)
    core.choose(tmp_path, "t_chat01", aid, "once", "human:anna")
    run = lambda a, session=True: actions.run_op(tmp_path, None, "mcp-app.call", a, session=session)
    with pytest.raises(actions.NeedsPerson):
        run(args, session=False)
    assert run(args) == (200, "", {"ask": {"tool": "book", "title": "Book a trip"}})
    assert run({**args, "yes": "true"})[2].get("ask")  # only a real yes counts
    monkeypatch.setattr(actions, "actor", lambda root: "human:anna")
    assert run({**args, "yes": True})[2] == {"result": {"content": [], "of": "weather"}}
    log = (tmp_path / ".orch" / "local" / "mcp-calls.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["yes_by"] == "human:anna"
    for bad in (
        {**args, "name": "other"},
        {**args, "app": "x"},
        {**args, "answer": None},
        {**args, "ticket": "../x"},
        {},
        "text",
    ):
        with pytest.raises(actions.BadRequest):
            run(bad)


@pytest.mark.parametrize(
    "headers,ok",
    [
        ({"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin"}, True),
        ({"Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "none"}, False),  # opened in a tab
        ({"Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "same-origin"}, False),  # a link
        ({"Sec-Fetch-Dest": "empty", "Sec-Fetch-Site": "same-origin"}, False),  # fetch() from a script
        ({"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site"}, False),  # a frame inside an app
        ({}, True),  # plain http to another computer sends none: the page still runs only sandboxed
    ],
)
def test_frame_request_ok(headers, ok):
    assert mcpapps.frame_request_ok(headers) is ok


@pytest.mark.parametrize(
    "agent,ok",
    [
        ("Mozilla/5.0 AppleWebKit/537.36 Chrome/151.0.0.0 Safari/537.36", False),
        ("Mozilla/5.0 AppleWebKit/537.36 Chrome/99.0.0.0 Safari/537.36 Edg/99.0.0.0", False),
        ("Mozilla/5.0 AppleWebKit/537.36 Chrome/152.0.0.0 Safari/537.36", True),
        ("Mozilla/5.0 AppleWebKit/537.36 HeadlessChrome/156.0.8078.4 Safari/537.36", True),
        ("Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15", True),  # no Chromium
    ],
)
def test_a_chromium_without_the_connection_list_gets_no_app(agent, ok):
    frame = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "same-origin", "user-agent": agent}
    assert mcpapps.frame_request_ok(frame) is ok
    assert mcpapps.frame_request_ok({"user-agent": agent}) is ok


@pytest.mark.parametrize(
    "agent,ok",
    [
        ("Mozilla/5.0 AppleWebKit/537.36 Chrome/151.0.0.0 Safari/537.36", False),
        ("Mozilla/5.0 AppleWebKit/537.36 Chrome/152.0.0.0 Safari/537.36 Edg/152.0.0.0", True),
        ("Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/26.0 Safari/605.1.15", False),
        ("Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 CriOS/156.0 Mobile/15E148 Safari/604.1", False),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:148.0) Gecko/20100101 Firefox/148.0", False),
        ("", False),
    ],
)
def test_chat_shows_apps_only_in_a_browser_that_was_tried(tmp_path, agent, ok):
    assert mcpapps.browser_ok({"user-agent": agent}) is ok
    code, doc = mcpapps.answer(tmp_path, "t_chat01", "0" * 20 + "-" + "a" * 8, {"user-agent": agent})
    assert (code, doc["why"]) == ((403, "gone") if ok else (403, "browser"))


def test_the_choice_needs_the_person_and_names_one_app(tmp_path, monkeypatch):
    got = []
    monkeypatch.setattr(core, "choose", lambda root, *a: got.append(a))
    monkeypatch.setattr(actions, "actor", lambda root: "human:anna")
    args = {"ticket": "t_chat01", "id": "x", "choice": "always"}
    run = lambda a, session=True: actions.run_op(tmp_path, None, "mcp-app.choose", a, session=session)
    with pytest.raises(actions.NeedsPerson):
        run(args, session=False)
    assert run(args) == (200, "", None) and got == [("t_chat01", "x", "always", "human:anna")]
    for bad in ({**args, "ticket": "../x"}, {**args, "by": "human:other"}, "text"):
        with pytest.raises(actions.BadRequest):
            run(bad)


class Person:
    revoked = False

    def can_act(self, headers, port):
        return False

    def authed(self, headers, port):
        return True

    def cookie_ok(self, headers, port):
        return True


def _serve(root):
    srv = make_server(root, 0, orch_bin=None)
    srv.RequestHandlerClass = functools.partial(srv.RequestHandlerClass, session=Person())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_route_serves_the_page_sandboxed_only_to_a_frame(tmp_path):
    (tmp_path / ".orch").mkdir()
    sha = core.keep(tmp_path, "weather", APP)
    srv, base = _serve(tmp_path)
    try:
        frame = {
            "Sec-Fetch-Dest": "iframe",
            "Sec-Fetch-Site": "same-origin",
            "Host": base[7:],
            "User-Agent": "Chrome/156.0.0.0",
        }
        code, hdr, body = _get(f"{base}/api/mcp-app/{sha}", frame)
        assert code == 200 and body.decode() == mcpapps.OPENING + APP
        assert hdr["Content-Security-Policy"].startswith("sandbox allow-scripts;")
        assert hdr["Referrer-Policy"] == "no-referrer" and hdr["Cache-Control"] == "no-store"
        assert hdr["Cross-Origin-Resource-Policy"] == "same-origin"
        assert hdr["Connection-Allowlist"] == "()"
        safari = {**frame, "User-Agent": "Version/26.0 Safari/605.1.15"}
        assert _get(f"{base}/api/mcp-app/{sha}", safari)[0] == 403
        tab = {"Sec-Fetch-Dest": "document", "Sec-Fetch-Site": "none", "Host": base[7:]}
        assert _get(f"{base}/api/mcp-app/{sha}", tab)[0] == 403
        inside = {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Site": "cross-site", "Host": base[7:]}
        assert _get(f"{base}/api/mcp-app/{sha}", inside)[0] == 403
        code, hdr, _ = _get(f"{base}/api/mcp-app/{'1' * 64}", frame)
        assert code == 404 and "sandbox" in hdr["Content-Security-Policy"]
    finally:
        srv.shutdown()


def test_an_own_page_has_the_same_lock_with_nothing_declared(monkeypatch, tmp_path):
    """ORCH-4744: orch's own opening and bridge first, no address at all, shadow trees taken out."""
    from orch import addonown

    monkeypatch.setattr(
        addonown, "page_html", lambda *a: "<b>hi</b><template shadowrootmode=open></template>"
    )
    code, body, ctype, headers, csp = mcpapps.own_page(tmp_path, "printer", "page.html")
    text = body.decode()
    assert code == 200 and ctype.startswith("text/html")
    assert (
        text.startswith(mcpapps.OPENING + mcpapps.BRIDGE) and "shadowrootmode" not in text.split("<b>hi")[1]
    )
    assert headers["Connection-Allowlist"] == "()" and headers["Referrer-Policy"] == "no-referrer"
    assert csp == mcpapps.policy(None) and "connect-src 'none'" in csp and "sandbox allow-scripts;" in csp
    monkeypatch.setattr(addonown, "page_html", lambda *a: None)
    assert mcpapps.own_page(tmp_path, "printer", "page.html")[0] == 404

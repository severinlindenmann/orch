"""Remote listening (ORCH-106): the dashboard answers other computers itself, opt-in, with no proxy in front.

The second socket shares the loopback server's sign-in (one cookie name, one session). On it no name of this
computer is trusted: every read and action needs the person's session from a sign-in link."""

import contextlib
import http.client
import json
import os
import socket
import threading
from pathlib import Path

import pytest

pytest.importorskip("orch")
from orch import addons, pagelaunch, pagesession

from orch_dashboard import actions, cli, data, remote
from orch_dashboard.server import Handler, make_server

NAME = "dash.example.org"
ANS = {"ticket": "t_abc123", "question": "q1", "digest": "a" * 64, "answer": "x"}


def _outside_ip() -> str | None:
    """An address of this computer that is not loopback (no packet is sent), or None."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") or ip == "0.0.0.0" else ip
    return None


@pytest.fixture
def ws(tmp_path, monkeypatch):
    acct = tmp_path / "acct"
    (acct / ".orch-test" / "home").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    import os

    for k in list(os.environ):
        if k.startswith("CODEX_") or k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ORCH_AGENT"):
            monkeypatch.delenv(k, raising=False)
    root = acct / ".orch-test" / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)

    import subprocess

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    return root


@pytest.fixture
def live(ws):
    """A real dashboard with remote listening on all addresses at a fixed port."""
    srv = make_server(
        ws, 0, orch_bin=pagesession.SELF, remote=("0.0.0.0", 0)
    )  # the OS picks the port, no race
    assert srv.remote_server is not None, srv.remote_error
    rport = srv.remote_server.server_address[1]
    for s in (srv, srv.remote_server):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield ws, srv.server_address[1], rport
    srv.remote_server.shutdown()
    srv.shutdown()
    srv.server_close()


def req(port, method, path, headers, body=None, at="127.0.0.1"):
    c = http.client.HTTPConnection(at, port, timeout=10)
    c.request(method, path, json.dumps(body) if body is not None else None, headers)
    r = c.getresponse()
    return r.status, r.getheader("Set-Cookie"), r.read()


def outside(port, cookie=None, secret=None, host=None):
    """What a browser on another computer sends straight to the dashboard (no proxy, no forwarded headers)."""
    h = {"Host": host or f"{NAME}:{port}", "Origin": f"http://{host or f'{NAME}:{port}'}"}
    h["Content-Type"] = "application/json"
    h["Sec-Fetch-Site"] = "same-origin"
    if cookie:
        h["Cookie"] = cookie
    if secret:
        h["X-Orch-Page"] = secret
    return h


def sign_in(root, rport, at="127.0.0.1"):
    url = pagelaunch.printable_launch_url(root, "dashboard", f"http://{NAME}:{rport}")
    token = url.split("#launch=")[1]
    st, ck, body = req(rport, "POST", "/session", outside(rport), {"token": token}, at=at)
    assert st == 200, body
    return ck.split(";")[0], json.loads(body)["secret"]


def test_sign_in_link_opens_the_dashboard_on_the_remote_port_with_no_proxy(live, monkeypatch):
    root, port, rport = live
    ran = []

    class R:
        returncode, stdout, stderr = 0, "{}", ""

    monkeypatch.setattr(actions, "_run", lambda argv, **kw: ran.append(argv) or R())
    cookie, secret = sign_in(root, rport)
    # one session for both sockets: the cookie is named after the loopback port
    assert cookie.startswith(f"orch_page_dashboard_{port}=")
    assert req(rport, "GET", "/api/state", outside(rport, cookie))[0] == 200
    st, _, body = req(
        rport, "POST", "/api/act", outside(rport, cookie, secret), {"op": "answer", "args": ANS}
    )
    assert st == 200 and ran, body
    st, _, body = req(rport, "POST", "/api/act", outside(rport, cookie), {"op": "answer", "args": ANS})
    assert st == 403 and body.decode().startswith("Sign in to ")  # the cookie alone is no session


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]", NAME])
def test_nothing_is_trusted_on_the_remote_port_before_sign_in(live, host):
    """A name of this computer in Host proves nothing on the remote port: any computer can send it."""
    _root, _port, rport = live
    h = outside(rport, host=f"{host}:{rport}")
    assert req(rport, "GET", "/api/state", h)[0] == 401
    assert req(rport, "GET", "/view/t_abc123/x.png", h)[0] == 401
    forged = {**h, "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "image"}
    assert req(rport, "GET", "/view/t_abc123/artifacts/x.png", forged)[0] == 401
    assert req(rport, "GET", "/", h)[0] == 200  # the page shell (no data), so the sign-in can run
    st, _, body = req(rport, "POST", "/api/act", h, {"op": "answer", "args": ANS})
    assert st == 403 and body.decode().startswith("Sign in to ")
    assert req(rport, "POST", "/api/diag", h, {"events": []})[0] == 403


def test_the_loopback_port_reads_only_after_the_sign_in_too(live):
    """This computer's own address is no sign-in either (ORCH-481): the same rule on both ports."""
    root, port, rport = live
    h = {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"}
    assert req(port, "GET", "/api/state", h)[0] == 401
    cookie, _secret = sign_in(root, rport)
    assert req(port, "GET", "/api/state", {**h, "Cookie": cookie})[0] == 200


def test_a_session_from_the_remote_port_also_counts_on_the_loopback_port(live):
    root, port, rport = live
    cookie, _secret = sign_in(root, rport)
    assert req(port, "GET", "/api/state", outside(port, cookie, host=f"{NAME}:{port}"))[0] == 200


def test_reached_from_an_outside_address(live):
    """The real path: a connection to an address of this computer that is not loopback."""
    root, _port, rport = live
    if os.environ.get("ORCH_EDGE_RUNNER") == "1":
        # scripts/edge-runner/nft-orch-ci.nft drops every packet of the CI user to the machine's own local address
        # (security review ORCH-1233): the connection would only time out. GitHub's machines still run it.
        pytest.skip("the orch edge runner may not reach this computer's own local address")
    ip = _outside_ip()
    if ip is None:
        pytest.skip("this computer has no address besides loopback")
    try:  # a firewall can close this user's way to the computer's own address (the orch edge CI runner does)
        socket.create_connection((ip, rport), timeout=3).close()
    except OSError:
        pytest.skip(f"this user cannot reach this computer's own address {ip}")
    cookie, _ = sign_in(root, rport, at=ip)
    assert req(rport, "GET", "/api/state", outside(rport, cookie), at=ip)[0] == 200
    assert req(rport, "GET", "/api/state", outside(rport, host=f"127.0.0.1:{rport}"), at=ip)[0] == 401


def test_a_busy_remote_port_leaves_the_dashboard_local_and_says_why(ws):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        rport = busy.getsockname()[1]
        srv = make_server(ws, 0, orch_bin=pagesession.SELF, remote=("127.0.0.1", rport))
        try:
            assert srv.remote_server is None and f"port {rport}" in srv.remote_error
        finally:
            srv.server_close()


def test_off_by_default_no_second_socket(ws):
    srv = make_server(ws, 0, orch_bin=pagesession.SELF)
    try:
        assert srv.remote_server is None and srv.remote_error is None
    finally:
        srv.server_close()
    assert remote.settings(ws) is None and cli._listen(ws) == (None, None)


def test_the_setting_turns_on_and_off(ws, capsys):
    argv = ["remote", "on", "--port", "8791", "--name", "My-Server.example", "--listen", "0.0.0.0"]
    assert cli.main(["--dir", str(ws), *argv]) == 0
    out = capsys.readouterr().out
    assert "after the sign-in" in out and "all addresses, also the local network" in out
    assert remote.settings(ws) == {
        "listen": "0.0.0.0",
        "port": 8791,
        "name": "my-server.example",
        "url": None,
    }
    assert cli._listen(ws) == (("0.0.0.0", 8791), None)
    assert pagelaunch.remote_base(ws, "dashboard") == "http://my-server.example:8791"
    assert pagelaunch.remote_base(ws, "focus") is None
    assert cli.main(["--dir", str(ws), "remote", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "http://my-server.example:8791"
    assert cli.main(["--dir", str(ws), "remote", "off"]) == 0
    assert remote.settings(ws) is None and pagelaunch.remote_base(ws, "dashboard") is None
    assert "[dashboard]" in (ws / ".orch" / "config.toml").read_text()  # the table stays, the keys go
    assert "listen_all" not in (ws / ".orch" / "config.toml").read_text()


PRIVATE = "100.73.60.197"


@pytest.fixture
def private_net(monkeypatch):
    """This computer's interface list and names, faked: one private network address it can bind, a home LAN one."""
    got = {"ifaces": ["127.0.0.1", "192.168.1.20", PRIVATE, "255.0.0.0"], "names": {}}
    monkeypatch.setattr(remote, "_interface_addresses", lambda: list(got["ifaces"]))
    monkeypatch.setattr(remote, "_name_addresses", lambda name: got["names"].get(name, []))
    monkeypatch.setattr(remote, "_bindable", lambda ip: ip in ("127.0.0.1", "192.168.1.20", *got["ifaces"]))
    return got


def test_remote_on_listens_on_the_private_network_address_by_default(ws, private_net, capsys):
    """MGMT-118: never all addresses by default; the home network (192.168.x) is not the private network."""
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791"]) == 0
    assert remote.settings(ws)["listen"] == PRIVATE
    assert cli._listen(ws) == ((PRIVATE, 8791), None)
    assert pagelaunch.remote_base(ws, "dashboard") == f"http://{PRIVATE}:8791"  # no name: the address itself
    assert f"http://{PRIVATE}:8791" in capsys.readouterr().out
    assert "listen_all" not in (ws / ".orch" / "config.toml").read_text()


def test_the_name_picks_the_private_address_it_stands_for(ws, private_net):
    private_net["ifaces"].append("100.64.9.9")  # a second private address: the name says which
    private_net["names"]["dev.nb.example"] = ["100.64.9.9"]
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--name", "dev.nb.example"]) == 0
    assert remote.settings(ws)["listen"] == "100.64.9.9"
    assert pagelaunch.remote_base(ws, "dashboard") == "http://dev.nb.example:8791"


@pytest.mark.parametrize(
    "ifaces,why",
    [
        (["127.0.0.1", "192.168.1.20"], "No private network address"),
        (["100.64.0.5", "100.73.60.197"], "several private network addresses (100.64.0.5, 100.73.60.197)"),
    ],
)
def test_no_single_private_address_is_refused_never_all_addresses(ws, private_net, capsys, ifaces, why):
    private_net["ifaces"] = ifaces
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791"]) == 2
    err = capsys.readouterr().err
    assert why in err
    assert remote.settings(ws) is None


def test_an_old_all_addresses_default_now_means_the_private_network_and_loopback(ws, private_net, capsys):
    """A 0.0.0.0 that an older orch saved as its default (no listen_all) is read as the private address and
    127.0.0.1 on the same port (ORCH-4391: a gateway on this computer proxied to 127.0.0.1:<port>); with no
    private address, 127.0.0.1 alone. Never the home network. Typed explicitly (listen_all), all addresses stay."""
    cfg = ws / ".orch" / "config.toml"
    cfg.write_text('[dashboard]\nlisten = "0.0.0.0"\nlisten_port = 8791\n')
    assert cli._listen(ws) == ([(PRIVATE, 8791), ("127.0.0.1", 8791)], None)
    assert cli.main(["--dir", str(ws), "remote", "status"]) == 0
    said = capsys.readouterr().out
    assert f"now listens on {PRIVATE} and 127.0.0.1 only" in said
    assert "orch dashboard remote on --port 8791 --url https://<gateway address>" in said
    assert cli.main(["--dir", str(ws), "remote", "status", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["older_setting"] is True and got["also"] == ["127.0.0.1"]
    private_net["ifaces"] = ["192.168.1.20"]
    assert cli._listen(ws) == (("127.0.0.1", 8791), None)
    note = remote.older_note(remote.settings(ws))
    assert "listens on 127.0.0.1 only" in note and "(private network)" not in note
    cfg.write_text('[dashboard]\nlisten = "0.0.0.0"\nlisten_port = 8791\nlisten_all = true\n')
    assert cli._listen(ws) == (("0.0.0.0", 8791), None)
    assert remote.older_note(remote.settings(ws)) == ""


def test_an_old_all_addresses_setting_answers_a_gateway_on_loopback_after_the_update(ws):
    """ORCH-4391 (MGMT-156): both sockets of an older setting answer, and 127.0.0.1 trusts nothing either."""
    srv = make_server(ws, 0, orch_bin=pagesession.SELF, remote=[("127.0.0.1", 0), ("127.0.0.1", 0)])
    try:
        assert srv.remote_error is None and len(srv.remote_servers) == 2
        assert srv.remote_server is srv.remote_servers[0]
        for s in (srv, *srv.remote_servers):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        for other in srv.remote_servers:
            rport = other.server_address[1]
            st, _, _ = req(rport, "GET", "/api/state", outside(rport))
            assert st == 401
            cookie, secret = sign_in(ws, rport)
            st, _, _ = req(rport, "GET", "/api/state", outside(rport, cookie, secret))
            assert st == 200
    finally:
        for other in srv.remote_servers:
            other.shutdown()
        srv.shutdown()
        srv.server_close()


def test_one_busy_socket_of_an_older_setting_keeps_the_other(ws):
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen(1)
        busy = held.getsockname()[1]
        srv = make_server(ws, 0, orch_bin=pagesession.SELF, remote=[("127.0.0.1", busy), ("127.0.0.1", 0)])
        try:
            assert len(srv.remote_servers) == 1 and f"port {busy}" in srv.remote_error
        finally:
            srv.server_close()


GATEWAY = "https://dash.example.org"


def test_loopback_behind_a_gateway_and_every_link_uses_the_gateway(ws, capsys):
    """MGMT-118 (2): --listen 127.0.0.1 --url <gateway>: the gateway on this computer is the way in, and every
    printed or sent link (status, login --status, setup link, link for another device) names it."""
    argv = [
        "remote",
        "on",
        "--port",
        "8791",
        "--listen",
        "127.0.0.1",
        "--url",
        "HTTPS://Dash.Example.org:443/",
    ]
    assert cli.main(["--dir", str(ws), *argv]) == 0
    out = capsys.readouterr().out
    assert GATEWAY in out and "127.0.0.1" in out
    assert remote.settings(ws) == {"listen": "127.0.0.1", "port": 8791, "name": None, "url": GATEWAY}
    assert cli._listen(ws) == (("127.0.0.1", 8791), None)
    assert pagelaunch.remote_base(ws, "dashboard") == GATEWAY
    assert pagelaunch.printable_launch_url(ws, "dashboard", GATEWAY).startswith(GATEWAY + "/#launch=")
    assert cli.main(["--dir", str(ws), "remote", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == GATEWAY
    assert cli.main(["--dir", str(ws), "remote", "off"]) == 0
    assert "listen_url" not in (ws / ".orch" / "config.toml").read_text()
    assert pagelaunch.remote_base(ws, "dashboard") is None


def test_a_gateway_alone_listens_on_this_computer_only(ws, capsys):
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--url", GATEWAY + ":8443"]) == 0
    s = remote.settings(ws)
    assert s["listen"] == "127.0.0.1" and remote.url(s) == GATEWAY + ":8443"


IP_OUT = """1: lo    inet 127.0.0.1/8 scope host lo
3: wt0    inet 100.73.60.197/16 brd 100.73.255.255 scope global wt0
2: eth0    inet 192.168.1.20/24 brd 192.168.1.255 scope global eth0
"""
IFCONFIG_OUT = """utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.73.60.197 --> 100.73.60.198 netmask 0xffff0000
en0: flags=8863<UP,BROADCAST> mtu 1500
\tinet 192.168.1.20 netmask 0xffffff00 broadcast 100.64.255.255
"""
IPCONFIG_OUT = """   IPv4 Address. . . . . . . . . . . : 100.73.60.197
   Subnet Mask . . . . . . . . . . . : 255.255.0.0
   Default Gateway . . . . . . . . . : 100.64.0.1
"""


@pytest.mark.parametrize("out", [IP_OUT, IFCONFIG_OUT, IPCONFIG_OUT])
def test_only_the_computers_own_addresses_are_read_never_broadcast_peer_or_gateway(out):
    got = remote.own_addresses(out)
    assert PRIVATE in got
    assert not {"100.73.255.255", "100.73.60.198", "100.64.255.255", "100.64.0.1", "255.255.0.0"} & set(got)


@pytest.mark.parametrize("listen", ["0.0.0.0", PRIVATE])
def test_a_gateway_goes_with_loopback_only(ws, private_net, listen):
    argv = ["remote", "on", "--port", "8791", "--listen", listen, "--url", GATEWAY]
    assert cli.main(["--dir", str(ws), *argv]) == 2
    assert remote.settings(ws) is None
    (ws / ".orch" / "config.toml").write_text(
        f'[dashboard]\nlisten = "{listen}"\nlisten_port = 8791\nlisten_all = true\nlisten_url = "{GATEWAY}"\n'
    )
    assert cli._listen(ws)[0] is None and pagelaunch.remote_base(ws, "dashboard") is None


def test_status_of_all_addresses_has_no_link(ws, capsys):
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--listen", "0.0.0.0"]) == 0
    capsys.readouterr()
    assert cli.main(["--dir", str(ws), "remote", "status", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["on"] and got["url"] is None and got["listen"] == "0.0.0.0"


def test_a_loopback_setting_without_a_gateway_stays_local(ws):
    (ws / ".orch" / "config.toml").write_text('[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\n')
    listen, why = cli._listen(ws)
    assert listen is None and "listen_url" in why


@pytest.fixture
def gateway(ws):
    """The dashboard with its port for other computers on 127.0.0.1, as behind a gateway on this computer."""
    srv = make_server(ws, 0, orch_bin=pagesession.SELF, remote=("127.0.0.1", 0))
    assert srv.remote_server is not None, srv.remote_error
    rport = srv.remote_server.server_address[1]
    for s in (srv, srv.remote_server):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield ws, srv.server_address[1], rport
    srv.remote_server.shutdown()
    srv.shutdown()
    srv.server_close()


def test_behind_a_gateway_the_loopback_remote_port_still_trusts_nothing(gateway):
    """The gateway connects from 127.0.0.1 and sends forwarded headers: neither is a sign-in."""
    root, _port, rport = gateway
    host = "dash.example.org"
    h = {
        "Host": host,
        "Origin": f"https://{host}",
        "Content-Type": "application/json",
        "Sec-Fetch-Site": "same-origin",
        "X-Forwarded-For": "127.0.0.1",
        "X-Forwarded-Host": "127.0.0.1",
        "X-Forwarded-Proto": "https",
    }
    assert req(rport, "GET", "/api/state", h)[0] == 401
    assert req(rport, "GET", "/api/state", {**h, "Host": f"127.0.0.1:{rport}"})[0] == 401
    st, _, body = req(rport, "POST", "/api/act", h, {"op": "answer", "args": ANS})
    assert st == 403 and body.decode().startswith("Sign in to ")
    # the sign-in link names the gateway and opens the session there (Origin https://<gateway>)
    url = pagelaunch.printable_launch_url(root, "dashboard", f"https://{host}")
    st, ck, body = req(rport, "POST", "/session", h, {"token": url.split("#launch=")[1]})
    assert st == 200, body
    assert req(rport, "GET", "/api/state", {**h, "Cookie": ck.split(";")[0]})[0] == 200


@pytest.mark.parametrize(
    "argv",
    [
        ["remote", "on"],  # no port
        ["remote", "on", "--port", "80"],
        ["remote", "on", "--port", "8791", "--listen", "not-an-address"],
        ["remote", "on", "--port", "8791", "--listen", "127.0.0.1"],  # this computer only, no gateway
        ["remote", "on", "--port", "8791", "--listen", "::"],
        ["remote", "on", "--port", "8791", "--listen", "localhost"],
        ["remote", "on", "--port", "8791", "--url", "http://dash.example"],  # a gateway speaks https
        ["remote", "on", "--port", "8791", "--url", "https://u@dash.example"],
        ["remote", "on", "--port", "8791", "--url", "https://dash.example/sub"],
        ["remote", "on", "--port", "8791", "--url", "https://dash.example?x=1"],
        ["remote", "on", "--port", "8791", "--url", "https://bad name"],
        ["remote", "on", "--port", "8791", "--name", "evil.example:1/x"],
        ["remote", "on", "--port", "8791", "--name", "bad name"],
    ],
)
def test_a_bad_setting_is_refused_and_nothing_is_saved(ws, argv):
    assert cli.main(["--dir", str(ws), *argv]) == 2
    assert remote.settings(ws) is None


def test_a_broken_file_setting_keeps_the_dashboard_local(ws):
    (ws / ".orch" / "config.toml").write_text('[dashboard]\nlisten = "0.0.0.0"\nlisten_port = "x"\n')
    listen, why = cli._listen(ws)
    assert listen is None and "port" in why
    assert pagelaunch.remote_base(ws, "dashboard") is None


def test_only_a_person_lets_other_computers_in(ws, monkeypatch):
    from orch import tickets

    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: False)
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--listen", "0.0.0.0"]) == 2
    assert remote.settings(ws) is None
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: True)  # a test folder may (e2e lane)
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--listen", "0.0.0.0"]) == 0


def _go(port, secret, host):
    return req(port, "GET", f"/go/{secret}", {"Host": host})


@pytest.mark.parametrize("sent", ["", "x", "a" * 43, "../../etc"])
def test_an_old_bookmark_opens_the_sign_in_page_on_both_ports_and_logs_nobody_in(live, sent):
    """ORCH-3034: the standing /go/ bookmark is retired. Every /go/ address, on the port for other computers and
    on the loopback one, leads to the sign-in page with a note; no one-time link is made."""
    root, port, rport = live
    for p, host in ((rport, f"{NAME}:{rport}"), (port, f"127.0.0.1:{port}")):
        c = http.client.HTTPConnection("127.0.0.1", p, timeout=10)
        c.request("GET", f"/go/{sent}", headers={"Host": host})
        r = c.getresponse()
        r.read()
        assert r.status == 303 and r.getheader("Location") == "/#signin=bookmark"
        assert r.getheader("Set-Cookie") is None
    assert not (Path(pagelaunch.key_dir(root)) / "launch-dashboard.token").exists()


def test_remote_link_is_retired_and_says_how_to_sign_in_now(ws, capsys):
    for extra in ([], ["--new"], ["--remove"]):
        assert cli.main(["--dir", str(ws), "remote", "link", *extra]) == 2
        err = capsys.readouterr().err
        assert "orch dashboard remote link was retired" in err and "orch login" in err
    assert cli.main(["--dir", str(ws), "remote", "link", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "retired"
    assert not (Path(pagelaunch.key_dir(ws)) / "go-dashboard.key").exists()  # nothing was made


def test_an_old_bookmark_secret_never_reaches_the_debug_log(live, monkeypatch):
    from orch_dashboard import server

    logged = []

    class fake:
        bind = staticmethod(lambda *a: None)
        new_trace = staticmethod(lambda *a: None)
        log = staticmethod(lambda *a, **k: logged.append(k))

    monkeypatch.setattr(server, "diag", fake)
    _root, _port, rport = live
    secret = "s" * 43
    assert _go(rport, secret, f"{NAME}:{rport}")[0] == 303
    assert logged and all(secret not in json.dumps(k) for k in logged)


# ORCH-3616: a separate process opens n connections one after another (a proxy that speaks HTTP/2 to the browser opens
# one per script file), says "connected", waits for a line on stdin, then sends every request, reads every answer and
# prints "<answered> <failed> <first error>".
_CLIENT = """
import socket, sys
port, n = int(sys.argv[1]), int(sys.argv[2])
socks = []
for _ in range(n):
    s = socket.socket()
    s.settimeout(5)
    try:
        s.connect(("127.0.0.1", port))
        socks.append((s, None))
    except OSError as e:
        socks.append((s, e))
print("connected", flush=True)
sys.stdin.readline()
sent = []
for s, err in socks:
    if err is None:
        try:
            s.settimeout(30)
            s.sendall(b"GET /app.js HTTP/1.0\\r\\nHost: x\\r\\n\\r\\n")
        except OSError as e:
            err = e
    sent.append((s, err))
ok, bad, first = 0, 0, ""
for s, err in sent:
    try:
        if err is not None:
            raise err
        got = b""
        while chunk := s.recv(65536):
            got += chunk
        if got.startswith((b"HTTP/1.0 200", b"HTTP/1.1 200")):  # ORCH-3907: answered as 1.1, closed for 1.0
            ok += 1
        else:
            bad, first = bad + 1, first or repr(got[:40])
    except OSError as e:
        bad, first = bad + 1, first or repr(e)
    finally:
        s.close()
print(ok, bad, first)
"""


def test_150_connections_to_the_remote_port_are_taken_while_its_loop_is_held(live, monkeypatch):
    """ORCH-3616: through Caddy 55 script files answered 502 in bursts of up to 22: a busy dashboard started no
    connection, so it took none, and macOS reset every one past 128. The accept thread takes them while the serving
    loop is held (a busy process taken to the extreme); every one is answered once it goes on."""
    import subprocess
    import sys

    from orch_dashboard import server

    _, _, rport = live
    go = threading.Event()
    plain = server._RemoteServer.process_request

    def held(self, request, client_address):
        go.wait(60)
        plain(self, request, client_address)

    monkeypatch.setattr(server._RemoteServer, "process_request", held)
    p = subprocess.Popen(
        [sys.executable, "-I", "-c", _CLIENT, str(rport), "150"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = p.stdout.readline()
        assert line.startswith("connected"), line + p.stderr.read()
        go.set()
        out, err = p.communicate("go\n", timeout=120)
    finally:
        go.set()
        if p.poll() is None:
            p.kill()
            p.wait()
    assert p.returncode == 0, err
    assert out.split(" ", 2)[:2] == ["150", "0"], out  # before: 128-131 answered


def test_the_mcp_client_description_needs_no_sign_in_and_an_https_name(live):
    """ORCH-4620: a sign-in server reads it, whatever host it says it asked."""
    root, port, rport = live
    vec = json.loads(
        (Path(__file__).parents[3] / "contracts" / "vectors" / "mcp-return-v1.json").read_text(
            encoding="utf-8"
        )
    )
    v = vec["workspace"][0]
    ask = {"Host": "evil.example"}
    assert req(rport, "GET", v["path"], ask)[0] == 404
    (root / ".orch" / "config.toml").write_text(
        f'[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\nlisten_url = "{v["base"]}"\n'
    )
    for at in (port, rport):
        st, cookie, body = req(at, "GET", v["path"], ask)
        assert st == 200 and cookie is None and json.loads(body) == v["document"]
        for path in vec["workspace_404"]:
            assert req(at, "GET", path, ask)[0] != 200, path


def test_the_mcp_way_back_needs_no_sign_in_and_shows_nothing_of_the_address(live, monkeypatch):
    """ORCH-4621: the browser comes from the provider without our cookie (SameSite=Strict)."""
    from orch import mcpback

    _root, port, rport = live
    took = []

    def arrive(root, server, query):
        took.append((server, query))
        if "boom" in query:
            raise RuntimeError(query)
        return "good" in query

    monkeypatch.setattr(mcpback, "arrive", arrive)
    at = "/mcp/return/" + "0a" * 16
    for where in (port, rport):
        c = http.client.HTTPConnection("127.0.0.1", where, timeout=20)
        for query, want in (
            ("code=SECRET&state=good", 200),
            ("code=SECRET&state=x", 410),
            ("SECRET=boom", 410),
        ):
            c.request(
                "GET",
                f"{at}?{query}",
                headers={"Host": "ws-orch.example.org", "Sec-Fetch-Site": "cross-site"},
            )
            r = c.getresponse()
            text = r.read().decode()
            assert r.status == want and took.pop() == ("0a" * 16, query)
            assert "SECRET" not in text and "<script" not in text
            assert ("Go back to orch</h1>" in text) is (want == 200)
            assert r.headers["Referrer-Policy"] == "no-referrer" and r.headers["Cache-Control"] == "no-store"
            assert "default-src 'none'" in r.headers["Content-Security-Policy"]
            assert r.headers["Set-Cookie"] is None and r.headers["Location"] is None
        c.close()
        for method, path in (
            ("HEAD", at),
            ("POST", at),
            ("GET", at + "/"),
            ("GET", at[:-1]),
            ("GET", at.upper()),
        ):
            assert req(where, method, path + "?code=c&state=good", {})[0] not in (200, 410), (method, path)
    assert took == []


def test_the_browser_tag_differs_per_browser_and_is_no_cookie(tmp_path):
    from types import SimpleNamespace

    from orch import dashlogin

    name = dashlogin.cookie_name(tmp_path)

    def tag(cookie):
        me = SimpleNamespace(session=None, root=tmp_path, headers={"Cookie": cookie})
        return Handler._browser_tag(me)

    one = tag(f"{name}=aaa; other=1")
    assert one == tag(f"other=2; {name}=aaa") != tag(f"{name}=bbb") and "aaa" not in one and len(one) == 32
    assert tag("other=1") == tag("") == ""


@pytest.mark.parametrize("order", ["keep then remote on", "remote on then keep"])
def test_the_kept_port_and_the_port_for_other_computers_must_differ_in_both_orders(ws, capsys, order):
    """ORCH-5601: behind a gateway both sockets sit on 127.0.0.1, so one port for both left other computers
    out after the next start. Each way of saving the second one is refused, and nothing of it is saved."""
    from orch import config

    from orch_dashboard import service

    def keep():  # what `orch dashboard start --port 28513` saves
        return service.keep_port(ws, 28513)

    on = ["--dir", str(ws), "remote", "on", "--url", "https://gw.example.com", "--port", "28513"]
    if order == "keep then remote on":
        assert keep() == 28513
        assert cli.main(on) == 2
        err = capsys.readouterr().err
        # one sentence that names both ways out: another port, or let the dashboard give its port up
        assert "Port 28513" in err and "--port <number>" in err and "orch dashboard start --port auto" in err
        assert remote.settings(ws) is None
        assert config.read(ws)["dashboard"] == {"port": 28513}
        # the second way out works: forget the kept port, then the same line is taken
        assert service.keep_port(ws, "auto") is None and cli.main(on) == 0
    else:
        assert cli.main(on) == 0
        before = config.read(ws)["dashboard"]
        with pytest.raises(remote.Invalid, match="other computers use"):
            keep()
        assert service.kept_port(ws) is None and config.read(ws)["dashboard"] == before
    table = config.read(ws)["dashboard"]
    assert table.get("port") is None and table["listen_port"] == 28513

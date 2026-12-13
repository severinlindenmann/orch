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
from orch_dashboard.server import make_server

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
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791", "--name", "My-Server.example"]) == 0
    assert "after the sign-in" in capsys.readouterr().out
    assert remote.settings(ws) == {"listen": "0.0.0.0", "port": 8791, "name": "my-server.example"}
    assert cli._listen(ws) == (("0.0.0.0", 8791), None)
    assert pagelaunch.remote_base(ws, "dashboard") == "http://my-server.example:8791"
    assert pagelaunch.remote_base(ws, "focus") is None
    assert cli.main(["--dir", str(ws), "remote", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "http://my-server.example:8791"
    assert cli.main(["--dir", str(ws), "remote", "off"]) == 0
    assert remote.settings(ws) is None and pagelaunch.remote_base(ws, "dashboard") is None
    assert "[dashboard]" in (ws / ".orch" / "config.toml").read_text()  # the table stays, the keys go


@pytest.mark.parametrize(
    "argv",
    [
        ["remote", "on"],  # no port
        ["remote", "on", "--port", "80"],
        ["remote", "on", "--port", "8791", "--listen", "not-an-address"],
        ["remote", "on", "--port", "8791", "--listen", "127.0.0.1"],  # this computer only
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
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791"]) == 2
    assert remote.settings(ws) is None
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: True)  # a test folder may (e2e lane)
    assert cli.main(["--dir", str(ws), "remote", "on", "--port", "8791"]) == 0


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

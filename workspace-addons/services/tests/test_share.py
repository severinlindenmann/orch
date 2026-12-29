"""orch services share (ORCH-684): the port pick, the file server and the link check, with real sockets.

The platform driver is the fake one, but its start really runs the folder's server in a thread, so the link check
talks to a real server. Report r-1118-2103-ws: a server listening on every address must never be shared behind.
"""

import json
import socket
import sys
import threading
from contextlib import contextmanager

import pytest
from conftest import FakeDriver, jrun


class RunningDriver(FakeDriver):
    """start/stop really run the share server (in this process) for share services."""

    def __init__(self):
        super().__init__()
        self.servers = {}

    def start(self, spec):
        super().start(spec)
        argv = spec.argv
        if "orch_services.share_server" in argv:
            from orch_services import share_server

            a = dict(zip(argv[argv.index("--dir") :: 2], argv[argv.index("--dir") + 1 :: 2], strict=False))
            try:
                srv = share_server.make(__import__("pathlib").Path(a["--dir"]), int(a["--port"]), a["--mark"])
            except OSError:  # like the real service: the port was taken, the server ends at once
                self.entries[spec.sid]["running"] = False
                return
            # else a finished link check holds the port for a minute after the stop
            if sys.platform == "linux":
                srv.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.servers[spec.sid] = srv

    def stop(self, spec):
        super().stop(spec)
        srv = self.servers.pop(spec.sid, None)
        if srv:
            srv.shutdown()
            srv.server_close()

    def uninstall(self, spec):
        self.stop(spec) if spec.sid in self.servers else None
        super().uninstall(spec)


@pytest.fixture
def fake(monkeypatch):
    from orch_services import drivers

    d = RunningDriver()
    monkeypatch.setattr(drivers, "get", lambda: d)
    yield d
    for srv in list(d.servers.values()):
        srv.shutdown()
        srv.server_close()


def _free_block(n=4):
    """n consecutive ports nothing uses right now (for the share range)."""
    import random

    for _ in range(200):
        base = random.randrange(40000, 60000)
        socks = []
        try:
            for p in range(base, base + n):
                s = socket.socket()
                s.bind(("0.0.0.0", p))
                socks.append(s)
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("no free ports")


@pytest.fixture
def base(ws):
    b = _free_block()
    (ws / ".orch" / "config.toml").write_text(
        f'[services]\nshare_ports = "{b}-{b + 3}"\nshare_name = "my-server.example"\n', encoding="utf-8"
    )
    return b


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "share mé"
    d.mkdir()
    (d / "index.html").write_text("<h1>hello share</h1>", encoding="utf-8")
    return d


@contextmanager
def listener(host, port, family=socket.AF_INET, v6only=None, reuse=False):
    s = socket.socket(family, socket.SOCK_STREAM)
    if reuse:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if v6only is not None:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1 if v6only else 0)
    s.bind((host, port))
    s.listen()
    try:
        yield s
    finally:
        s.close()


def _get(url):
    import urllib.request

    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(url, timeout=3) as r:
        return r.status, r.headers, r.read().decode()


# ---- the port pick


def test_a_listener_on_every_address_is_skipped(base):
    """THE case of the report: a dashboard on *:<port>; a 127.0.0.1 server could still bind next to it with
    SO_REUSEADDR, and the owner's link reached the dashboard."""
    from orch_services import share

    cfg = {"ports": [base, base + 1], "skip": set()}
    with listener("0.0.0.0", base, reuse=True):
        assert share.port_free(base) is False
        assert share.pick_port(cfg, set()) == base + 1


def test_a_listener_on_loopback_is_skipped(base):
    from orch_services import share

    with listener("127.0.0.1", base):
        assert share.port_free(base) is False


def test_a_dual_stack_listener_on_every_address_is_skipped(base):
    if not socket.has_ipv6:
        pytest.skip("no IPv6 here")
    from orch_services import share

    try:
        cm = listener("::", base, socket.AF_INET6, v6only=False)
        cm.__enter__()
    except OSError:
        pytest.skip("no dual-stack IPv6 here")
    try:
        assert share.port_free(base) is False
    finally:
        cm.__exit__(None, None, None)


def test_a_listener_on_another_single_address_does_not_hold_the_port(base):
    """The forwarder listens on the private network address of each port; the port stays usable for 127.0.0.1."""
    import sys

    if sys.platform == "win32":
        pytest.skip("Windows has no second loopback address by default")
    from orch_services import share

    other = "127.0.0.2"
    try:
        cm = listener(other, base)
        cm.__enter__()
    except OSError:
        pytest.skip("no second loopback address here (macOS without an alias)")
    try:
        assert share.port_free(base) is True
    finally:
        cm.__exit__(None, None, None)


def test_kept_ports_and_ports_of_other_services_are_skipped(base):
    from orch_services import share

    cfg = {"ports": [base, base + 1, base + 2], "skip": {base}}
    assert share.pick_port(cfg, {base + 1}) == base + 2
    assert share.pick_port(cfg, {base + 1, base + 2}) is None


def test_the_server_never_binds_next_to_a_listener_on_every_address(base, folder):
    from orch_services import share_server

    with listener("0.0.0.0", base, reuse=True), pytest.raises(OSError):
        share_server.make(folder, base, "m")


# ---- the command


def test_share_prints_a_working_link_and_keeps_a_service_on_the_ticket(cli, ws, fake, base, folder):
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0, out
    assert out["url"] == f"http://my-server.example:{base}/" and out["port"] == base
    assert out["checked_outside"] is False
    rec = json.loads(
        (ws / ".orch/addons/services/services" / f"{out['service']['id']}.json").read_text("utf-8")
    )
    assert rec["made_by"] == {"ticket": "DM1-12"} and rec["port"] == base
    assert rec["share"]["dir"] == str(folder.resolve())
    assert "127.0.0.1" not in out["url"]
    status, headers, body = _get(f"http://127.0.0.1:{base}/")
    assert status == 200 and "hello share" in body and headers["X-Orch-Share"] == rec["share"]["mark"]


def test_a_share_record_matches_the_schema(cli, ws, fake, base, folder):
    from conftest import CONTRACTS, validator

    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0, out
    rec = json.loads(
        (ws / ".orch/addons/services/services" / f"{out['service']['id']}.json").read_text("utf-8")
    )
    v = validator(CONTRACTS / "addons" / "services" / "service.schema.json")
    assert not [e.message for e in v.iter_errors(rec)]


def test_share_skips_a_dashboard_on_every_address(cli, fake, base, folder):
    with listener("0.0.0.0", base, reuse=True):
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0, out
    assert out["port"] == base + 1


def test_share_skips_kept_ports(cli, ws, fake, base, folder):
    cfg = ws / ".orch" / "config.toml"
    cfg.write_text(cfg.read_text("utf-8") + f"share_skip = [{base}, {base + 1}]\n", encoding="utf-8")
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0 and out["port"] == base + 2


def test_share_skips_the_dashboard_port_for_other_computers(cli, ws, fake, base, folder):
    cfg = ws / ".orch" / "config.toml"
    cfg.write_text(cfg.read_text("utf-8") + f"[dashboard]\nlisten_port = {base}\n", encoding="utf-8")
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0 and out["port"] == base + 1


def test_the_same_folder_again_gives_the_same_link(cli, fake, base, folder):
    code, first = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    code2, again = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == code2 == 0 and again["again"] is True and again["url"] == first["url"]
    assert len(fake.servers) == 1


def test_two_folders_get_two_ports(cli, fake, base, folder, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    _, a = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    _, b = jrun(cli, "share", str(other), "--ticket", "DM1-12")
    assert a["port"] != b["port"]


def test_a_foreign_server_on_the_check_address_fails_and_leaves_nothing(
    cli, ws, fake, base, folder, monkeypatch
):
    """The check must see THIS share's mark: a 200 from another server (a dashboard) is not a working link."""
    from orch_services import share

    monkeypatch.setattr(share, "CHECK_SECONDS", 1.0)
    monkeypatch.setattr(share, "TRIES", 1)
    real = share.check_link

    def other_mark(host, port, mark, running=None, seconds=1.0):
        return real(host, port, "not-" + mark, running, seconds=1.0)

    monkeypatch.setattr(share, "check_link", other_mark)
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and "did not work" in out["error"] and "Nothing was left running" in out["error"]
    assert not list((ws / ".orch/addons/services/services").glob("*.json"))
    assert fake.servers == {} and fake.entries == {}


def test_a_port_lost_between_pick_and_start_tries_the_next(cli, fake, base, folder, monkeypatch):
    from orch_services import share

    monkeypatch.setattr(share, "CHECK_SECONDS", 1.0)
    real_free = share.port_free
    grabbed = {}

    def free_then_grab(port):  # says free, then another server takes it before ours starts
        ok = real_free(port)
        if ok and port == base and "s" not in grabbed:
            s = socket.socket()
            s.bind(("127.0.0.1", port))
            s.listen()
            grabbed["s"] = s
        return ok

    monkeypatch.setattr(share, "port_free", free_then_grab)
    try:
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    finally:
        grabbed.get("s") and grabbed["s"].close()
    assert code == 0, out
    assert out["port"] == base + 1


def test_a_taken_port_given_with_port_is_refused(cli, fake, base, folder):
    with listener("0.0.0.0", base, reuse=True):
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12", "--port", str(base))
    assert code == 2 and "taken" in out["error"]


def test_a_port_outside_the_range_is_refused(cli, fake, base, folder):
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12", "--port", "8000")
    assert code == 2 and "share_ports" in out["error"]


def test_not_set_up_says_how(cli, ws, fake, folder):
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and "share_name" in out["error"] and "share_ports" in out["error"]


@pytest.mark.parametrize(
    "lines,word",
    [
        ('share_ports = "9000-8000"\nshare_name = "a.example"', "low to high"),
        ('share_ports = "80-90"\nshare_name = "a.example"', "between 1024"),
        ('share_ports = "8780-8799"\nshare_name = "a b/"', "not a computer name"),
        ('share_ports = "8780-8799"\nshare_name = "a.example"\nshare_skip = "8786"', "list of ports"),
    ],
)
def test_bad_settings_are_refused_in_plain_words(cli, ws, fake, folder, lines, word):
    (ws / ".orch" / "config.toml").write_text(f"[services]\n{lines}\n", encoding="utf-8")
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and word in out["error"]


def test_wide_or_private_folders_are_refused(cli, ws, fake, base, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home" / ".ssh").mkdir(parents=True)
    for p, word in [
        (tmp_path / "home", "too wide"),
        (tmp_path, "too wide"),
        (ws, ".orch"),
        (ws / ".orch", ".orch"),
        (tmp_path / "home" / ".ssh", "private"),
        (tmp_path / "missing", "does not exist"),
    ]:
        code, out = jrun(cli, "share", str(p), "--ticket", "DM1-12")
        assert code == 2 and word in out["error"], (p, out)


def test_a_ticket_is_required(cli, fake, base, folder):
    with pytest.raises(SystemExit):
        cli("share", str(folder))


def test_the_server_never_serves_files_outside_the_folder(base, folder, tmp_path):
    from orch_services import share_server

    secret = tmp_path / "outside.txt"
    secret.write_text("private", encoding="utf-8")
    try:
        (folder / "link.txt").symlink_to(secret)
        (folder / "up").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here")
    srv = share_server.make(folder, base, "m")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        import urllib.error

        for path in ("link.txt", "up/outside.txt", "../outside.txt", "%2e%2e/outside.txt"):
            with pytest.raises(urllib.error.HTTPError) as e:
                _get(f"http://127.0.0.1:{base}/{path}")
            assert e.value.code == 404, path
        status, headers, _ = _get(f"http://127.0.0.1:{base}/index.html")
        assert status == 200 and headers["X-Orch-Share"] == "m"
    finally:
        srv.shutdown()
        srv.server_close()


def test_many_connections_at_once_all_get_an_answer(base, folder):
    """#7000: two browsers that load a page with many files at once open more connections than the server has
    taken yet. Here they all come in before it takes the first one, so the test does not depend on speed."""
    from orch_services import share_server

    srv = share_server.make(folder, base, "m")
    socks = []
    try:
        for _ in range(50):
            socks.append(socket.create_connection(("127.0.0.1", base), timeout=3))
        for s in socks:
            s.sendall(f"GET /index.html HTTP/1.0\r\nHost: 127.0.0.1:{base}\r\n\r\n".encode())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for s in socks:
            s.settimeout(10)
            assert s.recv(12) == b"HTTP/1.0 200"
        srv.shutdown()
    finally:
        for s in socks:
            s.close()
        srv.server_close()


def test_the_server_is_read_only(base, folder):
    import urllib.error
    import urllib.request

    from orch_services import share_server

    srv = share_server.make(folder, base, "m")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{base}/x", data=b"1", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3)
        assert e.value.code == 405
    finally:
        srv.shutdown()
        srv.server_close()


# ---- after the outside review (Codex): index links, private folders, the real process, a failed clean-up


def _serve(folder, base):
    from orch_services import share_server

    srv = share_server.make(folder, base, "m")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _code(url):
    import urllib.error

    try:
        return _get(url)[0]
    except urllib.error.HTTPError as e:
        return e.code


def test_an_index_page_that_links_outside_is_not_served(base, folder, tmp_path):
    secret = tmp_path / "outside.html"
    secret.write_text("private", encoding="utf-8")
    (folder / "index.html").unlink()
    try:
        (folder / "index.html").symlink_to(secret)
    except OSError:
        pytest.skip("no symlinks here")
    srv = _serve(folder, base)
    try:
        assert _code(f"http://127.0.0.1:{base}/") == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_private_folders_inside_are_never_served_or_listed(base, folder):
    for name in (".orch", ".ssh", ".git"):
        d = folder / "project" / name
        d.mkdir(parents=True)
        (d / "config").write_text("private", encoding="utf-8")
    (folder / "project" / "page.html").write_text("ok", encoding="utf-8")
    srv = _serve(folder, base)
    try:
        for name in (".orch", ".ssh", ".git", ".ORCH"):
            assert _code(f"http://127.0.0.1:{base}/project/{name}/config") == 404, name
        assert _code(f"http://127.0.0.1:{base}/project/.orch/") == 404
        status, _, listing = _get(f"http://127.0.0.1:{base}/project/")
        assert status == 200 and "page.html" in listing
        assert ".orch" not in listing and ".ssh" not in listing and ".git" not in listing
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_service_keeps_this_python_unresolved(cli, fake, base, folder):
    """A virtual environment's python is a link; its resolved target lacks the add-on (the service then fails)."""
    import os
    import sys

    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0, out
    argv = fake.entries[out["service"]["id"]]["spec"].argv
    assert argv[0] == os.path.abspath(sys.executable)
    assert argv[1:5] == ["-I", "-P", "-m", "orch_services.share_server"]


def test_the_real_service_command_serves_the_link(cli, ws, fake, base, folder, monkeypatch):
    """The service's own command line, started as its own process the way the computer's service tool does."""
    import subprocess

    procs = {}

    def start(spec):
        FakeDriver.start(fake, spec)
        procs[spec.sid] = subprocess.Popen(spec.argv, cwd=spec.cwd, stderr=subprocess.PIPE)

    def stop(spec):
        FakeDriver.stop(fake, spec)
        p = procs.pop(spec.sid, None)
        if p:
            p.terminate()
            p.wait(5)

    monkeypatch.setattr(fake, "start", start)
    monkeypatch.setattr(fake, "stop", stop)
    try:
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
        assert code == 0, out
        status, _, body = _get(f"http://127.0.0.1:{out['port']}/")
        assert status == 200 and "hello share" in body
    finally:
        for p in procs.values():
            p.terminate()
            p.wait(5)


def test_a_share_that_cannot_be_stopped_keeps_its_record(cli, ws, fake, base, folder, monkeypatch):
    from orch_services import share
    from orch_services.store import Refused

    monkeypatch.setattr(share, "check_link", lambda *a, **k: (False, "nothing answered"))

    def refuse(spec):
        raise Refused("the service tool said no")

    monkeypatch.setattr(fake, "uninstall", refuse)
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and "could not be stopped" in out["error"] and "orch services remove" in out["error"]
    assert len(list((ws / ".orch/addons/services/services").glob("*.json"))) == 1


def test_a_start_that_fails_and_cannot_be_undone_says_how_to_end_it(cli, ws, fake, base, folder, monkeypatch):
    # #2301: the start raised, the clean-up failed too, and only the start's error was shown
    from orch_services.store import Refused

    def broken_start(spec):
        raise Refused("The service tool refused to start it.")

    def refuse(spec):
        raise Refused("the service tool said no")

    monkeypatch.setattr(fake, "start", broken_start)
    monkeypatch.setattr(fake, "uninstall", refuse)
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and out["error"].startswith("The service tool refused to start it.")
    assert "could not be stopped" in out["error"] and "orch services remove share-" in out["error"]
    assert len(list((ws / ".orch/addons/services/services").glob("*.json"))) == 1


# ---- after the security review: every dot name and key files, in any case; the server checks the folder too


def test_dot_names_and_key_files_are_never_served_or_listed(base, folder):
    for name in (".env.local", ".npmrc", "id_rsa", "id_ed25519.pub", "server.PEM", "tls.key"):
        (folder / name).write_text("private", encoding="utf-8")
    (folder / "page.html").write_text("ok", encoding="utf-8")
    srv = _serve(folder, base)
    try:
        for name in (".env.local", ".npmrc", "id_rsa", "id_ed25519.pub", "server.PEM", "tls.key"):
            assert _code(f"http://127.0.0.1:{base}/{name}") == 404, name
        status, _, listing = _get(f"http://127.0.0.1:{base}/")
        assert status == 200  # index.html
        (folder / "index.html").unlink()
        status, _, listing = _get(f"http://127.0.0.1:{base}/")
        assert status == 200 and "page.html" in listing
        assert not any(n in listing for n in (".env", ".npmrc", "id_rsa", "id_ed25519", ".PEM", "tls.key"))
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(sys.platform == "win32", reason="file links need admin rights on Windows")
def test_a_link_with_a_private_name_to_an_allowed_file_is_not_served_or_listed(base, folder):
    # #2301: only the resolved file was checked, so a link called .env (or id_rsa) to page.html was served
    (folder / "page.html").write_text("ok", encoding="utf-8")
    for name in (".env", "id_rsa", "secret.key"):
        (folder / name).symlink_to(folder / "page.html")
    (folder / "index.html").unlink(missing_ok=True)
    srv = _serve(folder, base)
    try:
        for name in (".env", "id_rsa", "secret.key"):
            assert _code(f"http://127.0.0.1:{base}/{name}") == 404, name
        assert _code(f"http://127.0.0.1:{base}/page.html") == 200
        _, _, listing = _get(f"http://127.0.0.1:{base}/")
        assert "page.html" in listing and not any(n in listing for n in (".env", "id_rsa", "secret.key"))
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_folder_in_a_dot_folder_is_refused_in_any_case(cli, fake, base, tmp_path):
    for parts in ((".Orch", "x"), (".SSH",), (".config", "site")):
        d = tmp_path.joinpath(*parts)
        d.mkdir(parents=True)
        code, out = jrun(cli, "share", str(d), "--ticket", "DM1-12")
        assert code == 2 and "private" in out["error"], parts


def test_the_server_itself_refuses_a_private_folder(base, tmp_path):
    from orch_services import share_server

    d = tmp_path / ".ssh"
    d.mkdir()
    with pytest.raises(ValueError):
        share_server.make(d, base, "m")


# ---- the server's own start-up errors and names with spaces and umlauts (coverage run)


def test_the_server_start_says_why_it_cannot_run(base, folder, tmp_path, capsys):
    from orch_services import share_server

    assert share_server.main(["--dir", str(tmp_path / "gone ü"), "--port", str(base), "--mark", "m"]) == 2
    assert "does not exist" in capsys.readouterr().err
    private = tmp_path / ".config" / "site"
    private.mkdir(parents=True)
    assert share_server.main(["--dir", str(private), "--port", str(base), "--mark", "m"]) == 2
    assert "never shared" in capsys.readouterr().err
    with listener("127.0.0.1", base):
        assert share_server.main(["--dir", str(folder), "--port", str(base), "--mark", "m"]) == 3
    assert f"Port {base} is taken" in capsys.readouterr().err


def test_names_with_spaces_and_umlauts_are_listed_and_served(base, folder):
    import urllib.parse

    sub = folder / "Bericht März"
    sub.mkdir()
    (sub / "Jörg & Söhne <1>.txt").write_text("grüezi", encoding="utf-8")
    srv = _serve(folder, base)
    try:
        status, headers, listing = _get(f"http://127.0.0.1:{base}/{urllib.parse.quote('Bericht März')}/")
        assert status == 200 and headers["X-Orch-Share"] == "m" and headers["Cache-Control"] == "no-store"
        assert "Jörg &amp; Söhne &lt;1&gt;.txt" in listing  # escaped in the page
        href = listing.split('href="', 1)[1].split('"', 1)[0]
        assert "<" not in href and " " not in href
        status, _, body = _get(f"http://127.0.0.1:{base}/{urllib.parse.quote('Bericht März')}/{href}")
        assert status == 200 and body == "grüezi"
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_folder_that_cannot_be_read_is_not_found(base, folder, monkeypatch):
    from orch_services import share_server

    (folder / "index.html").unlink()

    def denied(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(share_server.os, "listdir", denied)
    srv = _serve(folder, base)
    try:
        assert _code(f"http://127.0.0.1:{base}/") == 404
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("given", [True, False])
def test_a_share_without_the_core_serves_nothing_once_there_is_a_mac_list(tmp_path, given, monkeypatch):
    from orch_services import share_server

    monkeypatch.setitem(__import__("sys").modules, "orch", None)  # import orch fails, as in a bare Python
    (tmp_path / ".orch" / "local").mkdir(parents=True)
    f = tmp_path / "ok.txt"
    f.write_bytes(b"fine")
    if given:
        (tmp_path / ".orch" / "local" / "mac-held.json").write_text("{}", encoding="utf-8")
    assert share_server.from_mac(tmp_path, f) is given
    assert share_server.from_mac(None, f) is False


@pytest.mark.parametrize("given", [True, False])
def test_a_file_from_the_mac_is_not_shared(base, tmp_path, given):
    """mac.md §2.1: a shared folder answers 404 for it, also as the folder's index page."""
    import urllib.error

    from orch import macheld

    from orch_services import share_server

    ws = tmp_path / "ws"
    site = ws / "site"
    (site / "sub").mkdir(parents=True)
    (ws / ".orch").mkdir()
    (site / "shot.png").write_bytes(b"from the mac")
    (site / "sub" / "index.html").write_bytes(b"<p>from the mac</p>")
    (site / "ok.txt").write_bytes(b"fine")
    (site / "two" / "index.html").mkdir(parents=True)  # a folder of that name: the server sends index.htm
    (site / "two" / "index.htm").write_bytes(b"from the mac")
    srv = share_server.make(site, base, "m", ws if given else None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for path in ("shot.png", "sub/", "ok.txt"):
            assert _get(f"http://127.0.0.1:{base}/{path}")[0] == 200
        macheld.add(ws, b"from the mac")
        macheld.add(ws, b"<p>from the mac</p>")
        for path in ("shot.png", "sub/", "sub/index.html", "two/", "two/index.htm"):
            with pytest.raises(urllib.error.HTTPError) as e:
                _get(f"http://127.0.0.1:{base}/{path}")
            assert e.value.code == 404, path
        assert _get(f"http://127.0.0.1:{base}/ok.txt")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_another_website_cannot_read_a_share_by_pointing_its_name_here(tmp_path):
    """ORCH-4802 (DNS rebinding): only this computer's names are answered."""
    import http.client

    from orch_services import share_server

    ws, folder = tmp_path / "ws", tmp_path / "ws" / "out"
    folder.mkdir(parents=True)
    (ws / ".orch").mkdir()
    (ws / ".orch" / "config.toml").write_text(
        '[services]\nshare_name = "develop.nb.severin.io"\n', encoding="utf-8"
    )
    (folder / "customers.txt").write_text("secret list", encoding="utf-8")
    srv = share_server.make(folder, _free_block(1), "mark", ws)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:

        def ask(host):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            c.request("GET", "/customers.txt", headers={"Host": host} if host else {})
            r = c.getresponse()
            return r.status, r.read()

        for host in ("attacker.example", "attacker.example:8780", "localhost.attacker.example"):
            status, body = ask(host)
            assert status == 421 and b"secret list" not in body, host
        for host in (
            "127.0.0.1:8780",
            "localhost",
            "[::1]:8780",
            "192.168.64.4:8780",
            "DEVELOP.nb.severin.io:8780",  # the name in the link orch prints
            "my-mac.local:8780",
            "develop:8780",
            socket.gethostname(),
        ):
            assert ask(host) == (200, b"secret list"), host
    finally:
        srv.shutdown()
        srv.server_close()


# ---- another program took a share's port (ORCH-5305)


def test_a_share_whose_port_another_program_took_moves_to_a_free_port(cli, ws, fake, base, folder):
    """Seen on ORCH-4569: the stopped share kept its port, another program took it, and share only refused."""
    code, first = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0 and first["port"] == base
    sid = first["service"]["id"]
    assert cli("stop", sid)[0] == 0
    with listener("127.0.0.1", base, reuse=True):  # reuse: the port is still closing after the share's stop
        code, out, _ = cli("share", str(folder), "--ticket", "DM1-12")
        assert code == 0, out
        assert f"Another program holds the old port {base}" in out and f"moved to port {base + 1}" in out
        assert f"http://my-server.example:{base + 1}/" in out
        code, again = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
        assert code == 0 and again["again"] is True and again["port"] == base + 1
        status, _, body = _get(f"http://127.0.0.1:{base + 1}/")
        assert status == 200 and "hello share" in body
    code, rows = jrun(cli, "list")
    assert [(r["id"], r["port"], r["state"]) for r in rows["services"]] == [(sid, base + 1, "running")]


def test_a_helper_does_not_move_the_share_of_another_ticket(cli, ws, fake, base, folder, monkeypatch):
    """ORCH-6228: sharing the same folder again must not stop another ticket's share and hand it to this one."""
    from orch import service_guard

    (ws / ".orch/tickets/t_def456.json").write_text(
        json.dumps({"id": "t_def456", "key": "DM1-13"}), encoding="utf-8"
    )
    code, first = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0
    sid = first["service"]["id"]
    assert cli("stop", sid)[0] == 0
    monkeypatch.setattr(service_guard, "isolated", lambda root: False)
    monkeypatch.setattr(service_guard, "_helpers_run", lambda root: True)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_TICKET", "t_def456")
    before = list(fake.calls)
    with listener("127.0.0.1", base, reuse=True):
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-13")
        assert code == 2 and "its own ticket" in out["error"], out
        assert fake.calls == before
        monkeypatch.setenv("ORCH_TICKET", "t_abc123")  # the share's own ticket may still move it
        code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
        assert code == 0 and out["port"] == base + 1, out


def test_a_stopped_share_whose_port_is_free_is_not_moved(cli, fake, base, folder):
    code, first = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    sid = first["service"]["id"]
    assert cli("stop", sid)[0] == 0
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 2 and f"orch services start {sid}" in out["error"]


@contextmanager
def serving(folder):
    """The share server on a free port; yields ask(path, method="GET", **headers) -> (status, headers, body)."""
    import http.client

    from orch_services import share_server

    srv = share_server.make(folder, 0, "m")
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def ask(path, method="GET", **headers):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        try:
            c.request(method, path, headers={k.replace("_", "-"): v for k, v in headers.items()})
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    try:
        yield ask
    finally:
        srv.shutdown()
        srv.server_close()


CLIP = bytes(range(256)) * 1000  # longer than one read of the copy loop


@pytest.mark.parametrize(
    "asked, first, last",
    [
        ("bytes=0-1", 0, 1),  # what Safari asks first
        ("bytes=100-199999", 100, 199999),
        ("bytes=255000-", 255000, 255999),
        ("bytes=-10", 255990, 255999),
        ("bytes=255999-999999", 255999, 255999),
        ("bytes=-999999", 0, 255999),
        ("Bytes=0-1", 0, 1),
    ],
)
def test_a_part_of_a_video_is_answered_with_only_that_part(folder, asked, first, last):
    (folder / "clip.mp4").write_bytes(CLIP)
    with serving(folder) as ask:
        status, headers, body = ask("/clip.mp4", Range=asked)
    assert (status, body) == (206, CLIP[first : last + 1])
    assert headers["Content-Range"] == f"bytes {first}-{last}/{len(CLIP)}"
    assert headers["Content-Length"] == str(len(body))
    assert headers["Content-Type"] == "video/mp4"
    assert headers["Accept-Ranges"] == "bytes"
    assert headers["X-Orch-Share"] == "m"


@pytest.mark.parametrize("asked", ["bytes=256000-", "bytes=999999-1000000", "bytes=-0"])
def test_a_part_past_the_end_is_refused(folder, asked):
    (folder / "clip.mp4").write_bytes(CLIP)
    with serving(folder) as ask:
        status, headers, body = ask("/clip.mp4", Range=asked)
    assert (status, body) == (416, b"")
    assert headers["Content-Range"] == f"bytes */{len(CLIP)}"


@pytest.mark.parametrize("asked", ["bytes=0-1,5-6", "bytes=5-1", "bytes=-", "items=0-1", "bytes=a-b"])
def test_a_range_that_is_not_one_part_gets_the_whole_file(folder, asked):
    (folder / "clip.mp4").write_bytes(CLIP)
    with serving(folder) as ask:
        status, headers, body = ask("/clip.mp4", Range=asked)
    assert (status, body) == (200, CLIP)
    assert headers["Content-Range"] is None


def test_without_a_range_the_file_says_it_can_be_asked_in_parts(folder):
    (folder / "clip.mp4").write_bytes(CLIP)
    with serving(folder) as ask:
        status, headers, body = ask("/clip.mp4")
        head = ask("/clip.mp4", "HEAD", Range="bytes=0-1")
        changed = headers["Last-Modified"]
        same = ask("/clip.mp4", Range="bytes=0-1", If_Range=changed)
        other = ask("/clip.mp4", Range="bytes=0-1", If_Range="Mon, 01 Jan 2001 00:00:00 GMT")
        page = ask("/", Range="bytes=0-1")
    assert (status, headers["Accept-Ranges"], body) == (200, "bytes", CLIP)
    assert (head[0], head[1]["Content-Length"], head[2]) == (200, str(len(CLIP)), b"")
    assert (same[0], same[2]) == (206, CLIP[:2])
    assert (other[0], other[2]) == (200, CLIP)
    assert (page[0], page[1]["Accept-Ranges"]) == (200, None)


def test_a_part_of_a_private_or_outside_file_is_not_served(folder, tmp_path):
    (folder / ".env").write_text("x", encoding="utf-8")
    (tmp_path / "outside.mp4").write_bytes(CLIP)
    try:
        (folder / "out.mp4").symlink_to(tmp_path / "outside.mp4")
    except OSError:
        pytest.skip("no symlinks here")
    with serving(folder) as ask:
        for path in ("/.env", "/out.mp4", "/../outside.mp4", "/nothing.mp4"):
            status, headers, _ = ask(path, Range="bytes=0-0")
            assert (status, headers["Content-Range"], headers["Accept-Ranges"]) == (404, None, None), path
        assert ask("/index.html", Range="bytes=0-0", Host="evil.example.com")[0] == 421


def test_a_player_that_hangs_up_is_no_error(monkeypatch):
    from http.server import SimpleHTTPRequestHandler

    from orch_services import share_server

    def gone(self):
        raise BrokenPipeError

    monkeypatch.setattr(SimpleHTTPRequestHandler, "handle", gone)
    share_server.Handler.__new__(share_server.Handler).handle()  # nothing is raised


# ---- a restart while the old server's connections are still closing (ORCH-5743)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps the port for itself (SO_EXCLUSIVEADDRUSE)")
@pytest.mark.parametrize("player", ["gone", "stalled"])
def test_a_share_starts_again_while_old_connections_close(folder, base, player):
    """Seen in report r-1224-1306-ws: nothing listened, yet each start said the port is taken."""
    from orch_services import share_server

    old = share_server.make(folder, base, "old")
    client = socket.create_connection(("127.0.0.1", base))
    conn, _ = old.socket.accept()
    if player == "stalled":  # a paused video: the answer is not read to its end
        conn.setblocking(False)
        with pytest.raises(BlockingIOError):
            while True:
                conn.send(b"x" * 65536)
    conn.close()  # the server's side closes first
    old.server_close()
    try:
        share_server.make(folder, base, "new").server_close()
    finally:
        client.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_a_share_never_starts_next_to_a_listening_server(folder, base, host):
    from orch_services import share_server

    with listener(host, base, reuse=True), pytest.raises(OSError):
        share_server.make(folder, base, "m")


def test_the_share_names_are_read_past_a_byte_order_mark_without_the_core(tmp_path, monkeypatch):
    """ORCH-5500: the share server runs alone (`-I`) and reads config.toml itself then."""
    from orch_services import share_server

    monkeypatch.setitem(sys.modules, "orch", None)  # import orch fails, as with -I
    (tmp_path / ".orch").mkdir()
    text = '[services]\nshare_name = "Desk.example.test"\n'
    (tmp_path / ".orch" / "config.toml").write_text(text, encoding="utf-8-sig")
    assert share_server.set_names(tmp_path) == {"desk.example.test"}

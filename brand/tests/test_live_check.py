"""The live check of relay and publish (scripts/live_check.py, ORCH-950) says the right thing.

No network: a local HTTP server stands in for the sites, a fake runner for gh.
"""

import datetime as dt
import http.server
import importlib.util
import json
import socket
import subprocess
import textwrap
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("live_check", ROOT / "scripts" / "live_check.py")
lc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lc)


def serve(routes: dict[str, tuple[int, bytes]]):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            code, body, *extra = routes.get(self.path, (404, b"not found"))
            self.send_response(code)
            for k, v in (extra[0] if extra else {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}"


@pytest.fixture(autouse=True)
def no_retry_wait(monkeypatch):
    monkeypatch.setattr(lc, "RETRY_S", 0)


@pytest.fixture
def site():
    servers = []

    def make(routes):
        s, url = serve(routes)
        servers.append(s)
        return url

    yield make
    for s in servers:
        s.shutdown()


def test_health_needs_ok(site):
    assert "ok" in lc.health(site({"/health": (200, b"ok\n")}))
    with pytest.raises(AssertionError):
        lc.health(site({"/health": (502, b"bad gateway")}))
    assert "ok b3b88f76" in lc.health(site({"/health": (200, b"ok b3b88f76\n")}))  # the release (#1208)
    with pytest.raises(AssertionError):
        lc.health(site({"/health": (200, b"okay")}))


def test_admin_on_public_site_must_be_404(site):
    assert "404" in lc.admin_closed_on_site(site({}))
    with pytest.raises(AssertionError, match="/admin answered 200"):
        lc.admin_closed_on_site(site({"/admin": (200, b"portal")}))
    # a login wall is not enough: the public site must not have the admin page at all
    with pytest.raises(AssertionError, match="401"):
        lc.admin_closed_on_site(site({"/admin/api/workspaces": (401, b"")}))


def test_redirects_are_not_followed(site):
    # a public /admin that redirects to a missing page must not read as 404
    url = site({"/admin": (302, b"", {"Location": "/gone"})})
    with pytest.raises(AssertionError, match="/admin answered 302"):
        lc.admin_closed_on_site(url)
    # a private gateway that redirects to a page answering 200 must not read as 200
    ok = site({"/elsewhere": (200, b"login")})
    gw = site({"/admin": (307, b"", {"Location": ok + "/elsewhere"})})
    with pytest.raises(AssertionError, match="answered 307"):
        lc.admin_gateway(gw + "/admin")
    host, port = gw.removeprefix("http://").split(":")
    with pytest.raises(AssertionError, match="answered 307"):
        lc.admin_open_private(host, int(port))
    assert lc.http_status(gw + "/admin")[0] == 307


def test_admin_open_private(site):
    url = site({"/admin": (200, b"portal")})
    host, port = url.removeprefix("http://").split(":")
    assert "200" in lc.admin_open_private(host, int(port))
    with pytest.raises(OSError):  # nothing listens: check() turns it into a red line
        lc.admin_open_private(host, _free_port())


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_admin_ports_closed(monkeypatch):
    monkeypatch.setattr(lc, "port_open", lambda h, p, timeout=5: False)
    assert "closed" in lc.admin_ports_closed("192.0.2.1")
    monkeypatch.setattr(lc, "port_open", lambda h, p, timeout=5: p == 8412)
    with pytest.raises(AssertionError, match="relay admin"):
        lc.admin_ports_closed("192.0.2.1")


def test_every_public_address_is_checked(monkeypatch):
    v4, v4b, v6 = "192.0.2.1", "192.0.2.2", "2001:db8::1"
    infos = {
        "relay.example": [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (v4, 443)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (v6, 443, 0, 0)),
        ],
        "publish.example": [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (v4, 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (v4b, 443)),
        ],
    }
    monkeypatch.setattr(lc.socket, "getaddrinfo", lambda h, *a, **k: infos[h])
    addrs = lc.public_addresses("https://relay.example", "https://publish.example")
    assert addrs == [v4, v6, v4b]
    # open on IPv6 only, or on the second IPv4 address only: both fail
    for bad in (v6, v4b):
        monkeypatch.setattr(lc, "port_open", lambda h, p, timeout=5, bad=bad: h == bad and p == 8411)
        with pytest.raises(AssertionError, match=f"publish admin \\(8411\\) on {bad}"):
            lc.admin_ports_closed(addrs)
    # no IPv6 on this machine: said in the line, the reachable addresses still count
    monkeypatch.setattr(lc, "port_open", lambda h, p, timeout=5: None if ":" in h else False)
    line = lc.admin_ports_closed(addrs)
    assert f"{v6} not reachable from here" in line and v4b in line
    monkeypatch.setattr(lc, "port_open", lambda h, p, timeout=5: None)
    with pytest.raises(ConnectionError, match="no public address reachable"):
        lc.admin_ports_closed(addrs)


def test_port_open_tells_no_route_from_closed(monkeypatch):
    import errno

    def refuse(code):
        def f(addr, timeout):
            raise OSError(code, "x")

        return f

    monkeypatch.setattr(lc.socket, "create_connection", refuse(errno.ECONNREFUSED))
    assert lc.port_open("192.0.2.1", 8411) is False
    monkeypatch.setattr(lc.socket, "create_connection", refuse(errno.ENETUNREACH))
    assert lc.port_open("2001:db8::1", 8411) is None


def gh(conclusion="success", created="2026-11-19T21:17:00Z", code=200, runs=True):
    data = {
        "workflow_runs": [{"conclusion": conclusion, "created_at": created, "html_url": "u"}] if runs else []
    }
    return lambda repo: (code, data if code == 200 else {})


NOW = dt.datetime(2026, 11, 19, 22, 0, tzinfo=dt.UTC)


def test_outside_result():
    assert "passed" in lc.outside_result("r", NOW, gh())
    with pytest.raises(AssertionError, match="failure"):
        lc.outside_result("r", NOW, gh("failure"))
    with pytest.raises(AssertionError, match="old"):
        lc.outside_result("r", NOW, gh(created="2026-11-19T10:00:00Z"))
    with pytest.raises(lc.Skip, match="default branch"):
        lc.outside_result("r", NOW, gh(code=404))
    with pytest.raises(lc.Skip, match="no finished"):
        lc.outside_result("r", NOW, gh(runs=False))
    with pytest.raises(AssertionError, match="403"):
        lc.outside_result("r", NOW, gh(code=403))


def test_outside_result_waits_for_the_run_it_started():
    """2 Dec: this computer was off for 8 hours, so the first hourly run read an 8 h old outside result and
    alerted, although the outside run it had just started passed a minute later."""
    stale = gh(created="2026-11-19T14:00:00Z")("r")
    fresh = gh(created="2026-11-19T21:59:00Z")("r")
    reads, slept = iter([stale, stale, fresh]), []
    assert "waited 60 s" in lc.outside_result(
        "r", NOW, lambda repo: next(reads), wait_s=240, sleep=slept.append
    )
    assert slept == [lc.OUTSIDE_POLL_S] * 2
    # the started run never finishes: fails after the wait, naming it
    slept.clear()
    with pytest.raises(AssertionError, match="did not finish within 240 s"):
        lc.outside_result("r", NOW, lambda repo: stale, wait_s=240, sleep=slept.append)
    assert sum(slept) == 240
    # a failed outside run that never gets a newer one: fails after the wait, naming the failed run
    slept.clear()
    with pytest.raises(AssertionError, match="failure: u, and the run started again did not finish"):
        lc.outside_result("r", NOW, gh("failure"), wait_s=240, sleep=slept.append)
    assert sum(slept) == 240
    # without a started run nothing waits
    with pytest.raises(AssertionError, match="h old: u"):
        lc.outside_result("r", NOW, lambda repo: stale, sleep=lambda s: pytest.fail("waited"))


def run_at(url, conclusion="success", created="2026-11-19T21:58:00Z"):
    return 200, {"workflow_runs": [{"conclusion": conclusion, "created_at": created, "html_url": url}]}


def test_one_failed_outside_run_gets_a_second_try():
    """4 Dec 22:00 UTC: the GitHub runner had no network ("Network is unreachable" on every site), its run
    failed and the next hourly check alerted the owner, although relay and publish were fine. A failed run
    is started once more and the next finished run counts; two failures in a row still alert."""
    bad = run_at("u1", "failure", "2026-11-19T21:00:00Z")
    started, slept = [], []
    reads = iter([bad, bad, run_at("u2")])
    got = lc.outside_result(
        "r", NOW, lambda repo: next(reads), sleep=slept.append, restart=lambda: started.append(1)
    )
    assert started == [1] and "passed" in got and "the run before failed: u1" in got
    # the hourly check started a run already: that one is waited for, nothing more is started
    reads = iter([bad, run_at("u2")])
    got = lc.outside_result(
        "r",
        NOW,
        lambda repo: next(reads),
        wait_s=240,
        sleep=slept.append,
        restart=lambda: pytest.fail("started twice"),
    )
    assert "passed" in got
    # the second run fails as well: a real alert, naming both
    reads = iter([bad, run_at("u2", "failure")])
    with pytest.raises(AssertionError, match="twice in a row: u2 \\(before: u1\\)"):
        lc.outside_result("r", NOW, lambda repo: next(reads), sleep=slept.append, restart=lambda: None)

    # gh cannot start it again: the failed run counts at once
    def refuse():
        raise lc.Skip("gh could not start the outside run (no login)")

    with pytest.raises(AssertionError, match="failure: u1 \\(no second try: gh could not start"):
        lc.outside_result("r", NOW, lambda repo: bad, sleep=lambda s: pytest.fail("waited"), restart=refuse)
    # a run by hand (no restart) fails at once, as before
    with pytest.raises(AssertionError, match="outside run failure: u1$"):
        lc.outside_result("r", NOW, lambda repo: bad, sleep=lambda s: pytest.fail("waited"))


def test_orch_still_updating_is_waited_out(monkeypatch):
    """4 Dec 18:00: orch updated itself during the hourly run, both round trips failed with "orch is still
    updating, try again in a moment." and the owner got a question. That is waited out; when the update
    takes longer than UPDATING_WAIT_S the part is skipped, never failed."""
    answers = []

    def fake_run(argv, **kw):
        code, out, err = (
            answers.pop(0) if answers else (1, "", "orch is still updating, try again in a moment.")
        )
        return lc.subprocess.CompletedProcess(argv, code, out, err)

    slept = []
    monkeypatch.setattr(lc.subprocess, "run", fake_run)
    monkeypatch.setattr(lc.time, "sleep", slept.append)
    answers[:] = [(1, "", "orch is still updating. Try again in a moment."), (0, '{"configured": true}', "")]
    assert lc.orch("ws", "relay", "status") == {"configured": True}
    assert slept == [lc.UPDATING_POLL_S]
    slept.clear()
    with pytest.raises(lc.Skip, match="still updating after 5 min"):
        lc.orch("ws", "relay", "status")
    assert sum(slept) == lc.UPDATING_WAIT_S
    # any other refusal is a failure at once
    answers[:] = [(1, "", "not connected")]
    with pytest.raises(AssertionError, match="relay status failed: not connected"):
        lc.orch("ws", "relay", "status")


@pytest.fixture(autouse=True)
def by_hand(monkeypatch):
    monkeypatch.delenv("ORCH_ROOT", raising=False)  # a run by hand unless a test says otherwise


def ran(code=0, out="", err=""):
    return lc.subprocess.CompletedProcess([], code, out, err)


def test_start_outside_only_when_github_dropped_its_run():
    calls = []

    def fake(created=None, list_code=0, run_code=0):
        def run(*args):
            calls.append(args[:2])
            if args[:2] == ("run", "list"):
                return ran(
                    list_code,
                    json.dumps([{"createdAt": created}] if created else []),
                    "no login",
                )
            return ran(run_code, err="refused")

        return run

    with pytest.raises(lc.Skip, match="not needed"):
        lc.start_outside("r", NOW, fake("2026-11-19T21:17:00Z"))  # the cron ran 43 min ago
    assert ("workflow", "run") not in calls
    assert "started" in lc.start_outside("r", NOW, fake("2026-11-19T18:17:00Z"))  # three slots dropped
    assert calls[-1] == ("workflow", "run")
    assert "started" in lc.start_outside("r", NOW, fake())  # no run yet
    with pytest.raises(lc.Skip, match="could not list"):
        lc.start_outside("r", NOW, fake(list_code=1))
    with pytest.raises(lc.Skip, match="could not start"):
        lc.start_outside("r", NOW, fake("2026-11-19T18:17:00Z", run_code=1))


def test_scheduled_run_writes_its_result_and_fails_loudly(site, tmp_path, monkeypatch, capsys):
    """The hourly automation run: fake sites, TLS about to end and a broken /health on relay."""
    ws = tmp_path / "ws"
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    relay = site({"/health": (502, b"bad gateway")})
    publish = site({"/health": (200, b"ok")})
    monkeypatch.setattr(lc, "cert_days", lambda host, port=443, now=None: 5)
    monkeypatch.setattr(lc, "hsts", lambda b: "Strict-Transport-Security max-age 365 days")
    monkeypatch.setattr(lc, "admin_open_private", lambda h, p: "200")
    waits, again = [], []
    monkeypatch.setattr(
        lc,
        "outside_result",
        lambda repo, wait_s=0, restart=None: (
            waits.append(wait_s) or again.append(restart) or "outside run passed 0.7 h ago"
        ),
    )
    started = []
    monkeypatch.setattr(
        lc, "start_outside", lambda repo, force=False: started.append((repo, force)) or "started"
    )
    out = ws / ".orch" / "tickets" / "t_x" / "artifacts" / "live-check.json"
    argv = [
        "--where",
        "inside",
        "--relay",
        relay,
        "--publish",
        publish,
        "--private-host",
        "127.0.0.1",
    ]
    argv += ["--outside-from", "o/r", "--out", str(out)]
    assert lc.main(argv) == 1
    res = json.loads(out.read_text())
    failed = {c["name"] for c in res["checks"] if c["ok"] is False}
    assert failed == {"relay health", "relay TLS", "publish TLS"}
    assert res["ok"] is False and res["summary"].startswith("3 failed")
    assert "FAIL relay TLS: AssertionError: TLS ends in 5 days" in capsys.readouterr().out
    assert started == [("o/r", False)]  # the scheduled run starts the outside job itself
    assert waits == [lc.OUTSIDE_WAIT_S]  # ... and may wait for it when the newest result is too old
    again[0]()  # a failed outside run is started once more, past the 50-minute rule
    assert started[-1] == ("o/r", True)
    names = [c["name"] for c in res["checks"]]
    assert names.index("check from outside the private network") < names.index("start the next outside check")

    monkeypatch.setattr(lc, "cert_days", lambda host, port=443, now=None: 80)
    monkeypatch.setattr(lc, "health", lambda b: "/health answered ok")
    assert lc.main(argv) == 0
    assert json.loads(out.read_text())["ok"] is True


def test_scheduled_run_honours_pause_and_run_cap(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    monkeypatch.setattr(lc, "run", lambda a: pytest.fail("no check may run"))
    out = tmp_path / "r.json"
    (ws / ".orch" / "run").mkdir(parents=True)
    (ws / ".orch" / "run" / "paused.json").write_text('{"by": "human:x"}')
    assert lc.main(["--where", "inside", "--out", str(out)]) == 0
    assert "paused" in capsys.readouterr().out and not out.exists()

    (ws / ".orch" / "run" / "paused.json").unlink()
    now = lc.time.time()
    runs = ws / ".orch" / "run" / "live-check-runs.json"
    runs.write_text(json.dumps([now - 60 * i for i in range(lc.RUNS_PER_DAY)]))
    assert lc.main(["--where", "inside", "--out", str(out)]) == 1
    assert f"ran {lc.RUNS_PER_DAY} times" in capsys.readouterr().out and not out.exists()
    # older runs leave the 24 h window, so the hourly plan carries on by itself
    assert lc.count_run(ws, now + 86400) is True
    assert json.loads(runs.read_text()) == [now + 86400]


def test_round_trips_skip_when_not_set_up():
    with pytest.raises(lc.Skip):
        lc.relay_round_trip("", "")
    with pytest.raises(lc.Skip):
        lc.publish_round_trip("")


def test_check_turns_errors_into_lines():
    good = lc.check("x", lambda: "fine")
    assert good["ok"] is True and isinstance(good["ms"], int) and good["ms"] >= 0
    assert lc.check("x", lambda: (_ for _ in ()).throw(lc.Skip("later")))["ok"] is None
    bad = lc.check("x", lambda: 1 / 0)
    assert bad["ok"] is False and "ZeroDivisionError" in bad["detail"]


def test_result_and_exit_code(site, tmp_path, monkeypatch):
    up = site({"/health": (200, b"ok")})
    monkeypatch.setattr(lc, "tls", lambda b: "TLS valid, 80 days left")
    monkeypatch.setattr(lc, "hsts", lambda b: "Strict-Transport-Security max-age 365 days")
    out = tmp_path / "r.json"
    assert (
        lc.main(
            [
                "--where",
                "inside",
                "--relay",
                up,
                "--publish",
                up,
                "--private-host",
                "127.0.0.1",
                "--out",
                str(out),
            ]
        )
        == 1
    )  # nothing answers /admin on the private side
    res = json.loads(out.read_text())
    assert res["schema"] == "orch.livecheck/1" and res["ok"] is False
    assert {c["name"] for c in res["checks"] if c["ok"] is False} == {
        "publish admin open over the private network",
        "relay admin open over the private network",
    }
    assert [c["ok"] for c in res["checks"] if "round trip" in c["name"]] == [None, None]
    monkeypatch.setattr(lc, "admin_open_private", lambda h, p: "200")
    monkeypatch.setattr(lc, "admin_gateway", lambda u: "200")
    assert lc.main(["--where", "inside", "--relay", up, "--publish", up, "--out", str(out)]) == 0
    assert json.loads(out.read_text())["summary"] == "All checks passed."


def test_relay_round_trip_finds_the_message(monkeypatch):
    sent = {}

    def orch(ws, *args):
        if args[:2] == ("relay", "status"):
            return {"configured": True, "workspace": "ws_b"}
        if args[:2] == ("relay", "send"):
            sent["to"], sent["text"] = args[2], args[3]
            return {}
        # the shape `orch relay inbox --json` prints: message fields at the top level
        return [{"type": "text", "from": "ws_a", "body": {"text": sent["text"]}, "allowed": True}]

    monkeypatch.setattr(lc, "orch", orch)
    assert "arrived" in lc.relay_round_trip("a", "b", wait_s=5)
    assert sent["to"] == "ws_b"


def test_publish_round_trip(monkeypatch):
    state = {"deleted": False}
    monkeypatch.setattr(
        lc, "orch", lambda ws, *a: state.update(deleted=True) if a[1] == "delete" else {"id": "f_1"}
    )

    def status(url):
        if state["deleted"]:
            return state["after"], b""
        return state.get("blob", 200) if url.endswith("/blob") else 200, b"x"

    monkeypatch.setattr(lc, "http_status", status)
    state["after"] = 404
    assert "deleted" in lc.publish_round_trip("ws")
    state.update(deleted=False, after=502)
    with pytest.raises(AssertionError, match="502"):
        lc.publish_round_trip("ws")
    state.update(deleted=False, after=404, blob=500)
    with pytest.raises(AssertionError, match="blob"):
        lc.publish_round_trip("ws")
    assert state["deleted"]  # deleted even when the fetch failed


def test_network_error_is_tried_once_more(monkeypatch):
    calls = []

    class Resp:
        status = 200

        def read(self, n):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def urlopen(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("lost")
        return Resp()

    monkeypatch.setattr(lc, "urlopen", urlopen)
    assert lc.http_status("http://x/health") == (200, b"ok")
    calls.clear()
    monkeypatch.setattr(lc, "urlopen", lambda req, timeout: (_ for _ in ()).throw(OSError("down")))
    with pytest.raises(OSError):
        lc.http_status("http://x/health")
    with pytest.raises(lc.Skip, match="GitHub not reachable"):
        lc.github_runs("r")


def test_hsts_needs_a_long_max_age(monkeypatch):
    def fake(value):
        def f(req, timeout, tries=2, headers=None):
            if value is not None:
                headers["strict-transport-security"] = value
            return 200, b"ok"

        return f

    monkeypatch.setattr(lc, "fetch", fake("max-age=31536000"))
    assert "365 days" in lc.hsts("https://x")
    monkeypatch.setattr(lc, "fetch", fake("max-age=31536000; includeSubDomains"))
    assert "365 days" in lc.hsts("https://x")
    for good in ("MAX-AGE=31536000", 'max-age="31536000"', "max-age=31536000 ; preload"):
        monkeypatch.setattr(lc, "fetch", fake(good))
        assert "365 days" in lc.hsts("https://x")
    for bad in (None, "max-age=300", "includeSubDomains", "max-age=abc", "max-age=31536000; max-age=0"):
        monkeypatch.setattr(lc, "fetch", fake(bad))
        with pytest.raises(AssertionError, match="Strict-Transport-Security"):
            lc.hsts("https://x")


def test_first_header_counts(monkeypatch):
    class Resp:
        status = 200
        headers = type(
            "H",
            (),
            {
                "items": lambda self: [
                    ("Strict-Transport-Security", "max-age=0"),
                    ("strict-transport-security", "max-age=31536000"),
                ]
            },
        )()

        def read(self, n):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(lc, "urlopen", lambda req, timeout: Resp())
    with pytest.raises(AssertionError, match="max-age=0"):
        lc.hsts("https://x")


def test_admin_gateway(site):
    assert "200" in lc.admin_gateway(site({"/admin": (200, b"portal")}) + "/admin")
    with pytest.raises(AssertionError, match="502"):
        lc.admin_gateway(site({"/admin": (502, b"")}) + "/admin")


def test_github_call_limit_is_a_skip(monkeypatch):
    def limited(remaining):
        def urlopen(req, timeout):
            raise lc.urllib.error.HTTPError(
                req.full_url, 403, "rate limit", {"X-RateLimit-Remaining": remaining}, None
            )

        return urlopen

    monkeypatch.setattr(lc, "urlopen", limited("0"))
    with pytest.raises(lc.Skip, match="call limit"):
        lc.github_runs("r")
    monkeypatch.setattr(lc, "urlopen", limited("12"))
    assert lc.github_runs("r") == (403, {})  # a 403 with calls left is a real refusal


def test_relay_round_trip_names_a_held_message(monkeypatch):
    def orch(ws, *args):
        if args[:2] == ("relay", "status"):
            return {"configured": True, "workspace": "ws_b" if ws == "b" else "ws_a"}
        if args[:2] == ("relay", "contacts"):
            item = {"id": "ws_a", "state": "not_accepted", "held": 1, "fingerprint": "AAAA BBBB"}
            return {"items": [item]}
        return [] if args[:2] == ("relay", "inbox") else {}

    monkeypatch.setattr(lc, "orch", orch)
    with pytest.raises(
        AssertionError, match="has not accepted.*contacts accept ws_a --fingerprint 'AAAA BBBB'"
    ):
        lc.relay_round_trip("a", "b", wait_s=0)


def test_unreachable_error_is_no_connection_only():
    import errno
    import ssl
    import urllib.error

    assert lc.unreachable_error(TimeoutError("timed out"))
    assert lc.unreachable_error(urllib.error.URLError(OSError(errno.ENETUNREACH, "Network is unreachable")))
    assert lc.unreachable_error(ConnectionRefusedError())
    assert lc.unreachable_error(socket.gaierror(-2, "Name or service not known"))
    assert lc.unreachable_error(OSError(errno.ENETUNREACH, "Network is unreachable"))
    # an answer, a TLS fault or a wrong body is a real failure
    assert not lc.unreachable_error(urllib.error.HTTPError("u", 502, "bad", None, None))
    assert not lc.unreachable_error(ssl.SSLCertVerificationError("has expired"))
    assert not lc.unreachable_error(urllib.error.URLError(ssl.SSLCertVerificationError("expired")))
    assert not lc.unreachable_error(AssertionError("/health answered 502"))
    assert lc.check("x", lambda: (_ for _ in ()).throw(TimeoutError()))["unreachable"] is True
    assert "unreachable" not in lc.check("x", lambda: 1 / 0)


def _outside(monkeypatch, tmp_path, fail, ports=lambda hosts: "8410, 8411, 8412 closed"):
    def down(*a, **k):
        raise fail()

    for f in ("health", "tls", "hsts", "admin_closed_on_site"):
        monkeypatch.setattr(lc, f, down)
    monkeypatch.setattr(lc, "public_addresses", lambda *b: ["192.0.2.1", "2001:db8::1"])
    monkeypatch.setattr(lc, "admin_ports_closed", ports)
    monkeypatch.setattr(
        lc, "reach", lambda h, port=443, timeout=8: "reached" if h in lc.CONTROL else "timed out"
    )
    monkeypatch.setattr(lc, "own_address", lambda: "198.51.100.7")
    out = tmp_path / "r.json"
    rc = lc.main(["--where", "outside", "--out", str(out)])
    return rc, json.loads(out.read_text())


def test_outside_machine_without_connection_exits_3(monkeypatch, tmp_path, capsys):
    # 12 Dec 22:20: every IPv4 connection from the GitHub machine timed out, the next run passed
    import errno

    rc, res = _outside(monkeypatch, tmp_path, lambda: OSError(errno.ENETUNREACH, "Network is unreachable"))
    assert rc == lc.EXIT_UNREACHABLE == 3
    assert res["ok"] is False and res["unreachable"] is True
    assert res["network"].startswith("this machine's address 198.51.100.7 at 20")
    assert res["network"].endswith(
        "; port 443 from here: 192.0.2.1 timed out, 2001:db8::1 timed out, "
        "other site 1.1.1.1 reached, other site 9.9.9.9 reached"
    )
    said = capsys.readouterr().out
    assert "three other machines try at once" in said and "192.0.2.1 timed out" in said


def test_own_address_from_the_trace_page(monkeypatch):
    seen = []

    def fetch(req, timeout, tries=2, headers=None):
        seen.append((req.full_url, tries))
        return 200, b"fl=1\nh=1.1.1.1\nip=198.51.100.7\nts=1\n"

    monkeypatch.setattr(lc, "fetch", fetch)
    assert lc.own_address() == "198.51.100.7"
    assert seen == [(lc.OWN_ADDRESS_URL, 1)]
    monkeypatch.setattr(lc, "fetch", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    assert lc.own_address() == "unknown"
    monkeypatch.setattr(lc, "fetch", lambda *a, **k: (200, b"no address here"))
    assert lc.own_address() == "unknown"


def test_server_that_takes_the_connection_and_hangs_stays_exit_1(monkeypatch, tmp_path):
    # a read timeout after the server accepted is the server, not the GitHub machine
    monkeypatch.setattr(lc, "reach", lambda h, port=443, timeout=8: "reached")
    monkeypatch.setattr(lc, "own_address", lambda: "198.51.100.7")
    for f in ("health", "tls", "hsts", "admin_closed_on_site"):
        monkeypatch.setattr(lc, f, lambda b: (_ for _ in ()).throw(TimeoutError("read timed out")))
    monkeypatch.setattr(lc, "public_addresses", lambda *b: ["192.0.2.1"])
    monkeypatch.setattr(lc, "admin_ports_closed", lambda hosts: "closed")
    out = tmp_path / "r.json"
    assert lc.main(["--where", "outside", "--out", str(out)]) == 1
    res = json.loads(out.read_text())
    assert res["unreachable"] is False and "192.0.2.1 reached" in res["network"]


def test_outside_real_failure_stays_exit_1(monkeypatch, tmp_path):
    rc, res = _outside(monkeypatch, tmp_path, lambda: AssertionError("/health answered 502"))
    assert rc == 1 and "unreachable" not in res

    # one real failure among network ones is red too: the second machine would hide nothing
    def open_(hosts):
        raise AssertionError("open on the public address: relay admin (8412)")

    rc, res = _outside(monkeypatch, tmp_path, lambda: TimeoutError(), ports=open_)
    assert rc == 1


def test_no_public_address_reachable_is_no_connection(monkeypatch):
    monkeypatch.setattr(lc, "port_open", lambda h, p: None)
    r = lc.check("ports", lambda: lc.admin_ports_closed(["192.0.2.1"]))
    assert r["ok"] is False and r["unreachable"] is True


def test_inside_never_exits_3(monkeypatch, tmp_path):
    for f in ("health", "tls", "hsts", "admin_closed_on_site", "admin_open_private", "admin_gateway"):
        monkeypatch.setattr(lc, f, lambda *a: (_ for _ in ()).throw(TimeoutError()))
    assert lc.main(["--where", "inside", "--out", str(tmp_path / "r.json")]) == 1


AMAZON, MICROSOFT = "Amazon EC2", "Microsoft Corporation"


def _live_check_jobs() -> tuple[str, str, str]:
    y = (ROOT / ".github" / "workflows" / "live-check.yml").read_text()
    first, rest = y.split("  outside-again:\n")
    again, verdict = rest.split("  outside-verdict:\n")
    return first, again, verdict


def _step(job: str, tmp_path: Path, rc: int = 0, maker: str = "", **env: str) -> tuple[int, str]:
    """Run the job's own shell step with a python3 that ends with `rc`, on a machine made by `maker`:
    (exit code, step outputs)."""
    script = textwrap.dedent(job.split("run: |\n")[1].split("        shell:")[0])
    fake = tmp_path / "python3"
    fake.write_text(f"#!/bin/sh\nexit {rc}\n")
    fake.chmod(0o755)
    cat = tmp_path / "cat"  # the step only reads the machine's maker with it
    cat.write_text(f"#!/bin/sh\n[ \"$1\" = /sys/class/dmi/id/sys_vendor ] && echo '{maker}'\n")
    cat.chmod(0o755)
    out = tmp_path / "output"
    out.write_text("")
    r = subprocess.run(
        ["bash", "-c", script],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "GITHUB_OUTPUT": str(out),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
            **env,
        },
        capture_output=True,
        text=True,
    )
    return r.returncode, out.read_text()


def test_workflow_tries_more_machines_only_on_exit_3(tmp_path):
    first, again, _ = _live_check_jobs()
    assert _step(first, tmp_path, 0) == (0, "")
    assert _step(first, tmp_path, 1) == (1, "")
    assert _step(first, tmp_path, 3, AMAZON) == (0, "again=true\n")
    for maker in (MICROSOFT, ""):  # a maker nobody knows counts like Microsoft: red rather than silent
        assert _step(first, tmp_path, 3, maker) == (0, "again=true\nblocked=true\n")
    assert "blocked: ${{ steps.check.outputs.blocked }}" in first
    assert "needs: outside\n" in again and "needs.outside.outputs.again == 'true'" in again


def test_workflow_second_try_is_three_machines_at_once(tmp_path):
    _, again, _ = _live_check_jobs()
    assert "machine: [1, 2, 3]" in again and "fail-fast: false" in again and "max-parallel" not in again
    assert _step(again, tmp_path, 0, MACHINE="2") == (0, "connected_2=true\n")
    assert _step(again, tmp_path, 1, MACHINE="2") == (1, "connected_2=true\n")  # a real fault is red at once
    assert _step(again, tmp_path, 3, AMAZON, MACHINE="2") == (0, "")
    assert _step(again, tmp_path, 3, MICROSOFT, MACHINE="2") == (0, "blocked_2=true\n")
    for n in (1, 2, 3):  # a matrix job's outputs need one name per machine, or the last one wins
        assert f"connected_{n}: ${{{{ steps.check.outputs.connected_{n} }}}}" in again
        assert f"blocked_{n}: ${{{{ steps.check.outputs.blocked_{n} }}}}" in again
    assert "name: live-check-again-${{ matrix.machine }}" in again


def test_workflow_verdict_when_no_machine_got_through(tmp_path):
    _, _, verdict = _live_check_jobs()
    assert "needs: [outside, outside-again]" in verdict and "always()" in verdict
    assert "needs.outside.outputs.blocked }}" in verdict and "needs.outside-again.result }}" in verdict
    for n in (1, 2, 3):
        assert f"needs.outside-again.outputs.connected_{n} }}}}" in verdict
        assert f"needs.outside-again.outputs.blocked_{n} }}}}" in verdict

    def ends(again: str, connected: str, blocked: str) -> int:
        return _step(verdict, tmp_path, AGAIN=again, CONNECTED=connected, BLOCKED=blocked)[0]

    assert ends("success", "true", "") == 0
    assert ends("success", "true", "true") == 0
    assert ends("success", "", "true") == 1  # one that was not Amazon's got no connection
    assert ends("success", "", "") == 0  # only Amazon machines: a warning (owner, 22 Dec)
    for again in ("failure", "cancelled"):  # a machine that never got to the check proves nothing
        assert ends(again, "", "") == 1

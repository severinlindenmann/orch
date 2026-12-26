"""orch fleet check with fakes: a good installation passes, each break fails clearly, test items always go."""

import json
import subprocess
from pathlib import Path

import pytest
from test_apply import _ff

from orch_fleet import checks, fleetcheck, store
from orch_fleet.fleetfile import Refused

PRIV = "100.64.0.7"
PUB = "203.0.113.9"


class FakeUser:
    """One workspace user's orch: relay, publish and the files it makes."""

    def __init__(self, world, name):
        self.world, self.name, self.sysm = world, name, world
        self.orch = Path("/opt/orch/bin/orch")

    def run(self, argv, cwd=None, stdin=None, check=True):
        self.world.ran.append((self.name, list(argv)))
        if argv[0] == "rm":
            self.world.removed.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, "", "")

    def orch_cmd(self, folder, *args, stdin=None, check=True):
        self.world.ran.append((self.name, ["orch", *args]))
        if args[:2] == ("publish", "delete"):
            self.world.items.discard(args[2])
            stuck = self.world.stuck == args[2]
            return subprocess.CompletedProcess(
                args, int(stuck), "", '{"error": "server said 500"}' if stuck else ""
            )
        return subprocess.CompletedProcess(args, 0, "", "")

    def orch_json(self, folder, *args):
        w = self.world
        w.ran.append((self.name, ["orch", *args, "--json"]))
        if args[:2] == ("relay", "send"):
            if w.relay_down or w.blip:
                w.inbox[args[2]] = "m_0123456789abcdef"
                return {"sent": False, "id": "m_0123456789abcdef"}
            w.inbox[args[2]] = "m_1111111111111111"
            return {"sent": True, "id": "m_1111111111111111"}
        if args[:2] == ("relay", "outbox"):
            if w.relay_down:
                return {
                    "sent": [],
                    "waiting": [{"id": "m_0123456789abcdef"}],
                    "problem": "relay not reachable",
                }
            return {"sent": ["m_0123456789abcdef"], "waiting": []}
        if args[:2] == ("relay", "inbox"):
            return {"items": [{"id": w.inbox[self.name]}] if self.name in w.inbox else []}
        if args[:2] == ("publish", "file"):
            w.items.add("f_1")
            return {"id": "f_1", "url": "https://publish.kunde-x.example/f/f_1"}
        if args[:2] == ("publish", "new"):
            return {"name": Path(args[3]).name}
        if args[:2] == ("publish", "app"):
            name = Path(args[2]).name
            w.items.add(name)
            return {"name": name, "status": "running", "link": f"https://publish.kunde-x.example/a/{name}/"}
        raise AssertionError(args)


class World:
    def __init__(self):
        self.ran, self.removed, self.inbox, self.items = [], [], {}, set()
        self.relay_down = False
        self.blip = False
        self.stuck = None
        self.release = "0.9.3"
        self.answers = {}
        self.key_status = 200
        self.open_ports = set()
        self.keys_seen = []

    def sleep(self, s):
        pass

    def get(self, url, follow=False):
        if url in self.answers:
            return self.answers[url]
        if "/a/" in url and not follow:
            return 302, ""  # publish moves an app link to the app's own address
        if url.endswith("/health"):
            return 200, "ok b3b88f76"  # the build id, as the released programs answer
        if "/admin/api" in url:
            return 404, ""
        return 200, "page"

    def get_json(self, url, headers):
        self.keys_seen.append(headers["x-api-key"])
        assert url == fleetcheck.MODELS_URL  # a list call: no tokens spent
        return self.key_status, {}

    def tcp_open(self, host, port):
        return port in self.open_ports


@pytest.fixture
def world(monkeypatch):
    w = World()
    # the version comes from the program (--version); /health only says ok and the build id
    monkeypatch.setattr(
        fleetcheck, "program", lambda role, sysm: (w.release if role == "relay" else "0.7.1", "b3b88f76")
    )
    monkeypatch.setattr(checks, "run", lambda *a, **k: [{"check": "isolation", "ok": True, "line": "x"}])
    monkeypatch.setattr(
        fleetcheck, "firewall_drift", lambda *a: {"check": "firewall as set up", "ok": True, "line": ""}
    )
    return w


@pytest.fixture
def st(tmp_path):
    s = store.FileStore(tmp_path / "store")
    s.put("model-key-kunde-a", "sk-test-a")
    s.put("model-key-kunde-b", "sk-test-b")
    return s


def _inside(world, st, **kw):
    return fleetcheck.inside(
        _ff(), world, st, lambda w: FakeUser(world, w["name"]), PRIV, "fc12180000abcd", **kw
    )


def test_a_good_installation_passes_and_leaves_nothing(world, st):
    lines = _inside(world, st)
    assert fleetcheck.summary(lines)["ok"], [x for x in lines if not x["ok"]]
    names = {x["check"] for x in lines}
    assert {"relay answers with 0.9.3", "message round trip", "kunde-a: file share", "kunde-a: app",
            "kunde-a: dashboard opens", "kunde-b: helper model answers", "test items removed"} <= names  # fmt: skip
    assert "kunde-b: app" not in names  # its file says apps: false
    assert world.items == set() and "/home/kunde-a/fc12180000abcd" in world.removed
    assert world.keys_seen == ["sk-test-a", "sk-test-b"]
    assert "sk-test" not in json.dumps(lines)


@pytest.mark.parametrize(
    ("broken", "check"),
    [
        (lambda w: setattr(w, "release", "0.9.2"), "relay answers with 0.9.3"),
        (lambda w: setattr(w, "relay_down", True), "message round trip"),
        (
            lambda w: w.answers.update({"https://publish.kunde-x.example/f/f_1/meta": (404, "")}),
            "kunde-a: file share",
        ),
        (lambda w: w.answers.update({f"http://{PRIV}:8421/": (None, "refused")}), "kunde-a: dashboard opens"),
        (lambda w: setattr(w, "key_status", 401), "kunde-a: helper model answers"),
        (lambda w: setattr(w, "stuck", "f_1"), "test items removed"),
    ],
)
def test_each_break_fails_clearly(world, st, broken, check):
    broken(world)
    lines = _inside(world, st)
    assert check in [x["check"] for x in lines if x["ok"] is False], lines
    assert not fleetcheck.summary(lines)["ok"]


def test_an_item_that_stays_is_named_with_why(world, st):
    world.stuck = "f_1"
    lines = _inside(world, st)
    x = next(x for x in lines if x["check"] == "test items removed")
    assert x["ok"] is False and "could not be removed: " in x["line"]
    assert "kunde-a: file share (server said 500)" in x["line"]


def test_no_agent_says_not_checked(world, st):
    lines = _inside(world, st, with_agent=False)
    assert world.keys_seen == []
    x = next(x for x in lines if x["check"] == "kunde-a: helper model answers")
    assert x["ok"] is None and fleetcheck.summary(lines)["not_checked"] >= 2


def test_a_check_that_breaks_is_a_failed_line_and_items_still_go(world, st, monkeypatch):
    monkeypatch.setattr(fleetcheck, "dashboard", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    lines = _inside(world, st)
    bad = {x["check"]: x["line"] for x in lines if x["ok"] is False}
    assert bad == {"kunde-a: dashboard opens": "OSError: boom", "kunde-b: dashboard opens": "OSError: boom"}
    assert world.items == set() and "kunde-a: app" in {x["check"] for x in lines}


def test_the_message_is_marked_done(world, st):
    _inside(world, st)
    assert ("kunde-b", ["orch", "relay", "done", "m_1111111111111111"]) in world.ran


def test_the_release_must_match_exactly(world, st):
    world.release = "0.9.31"
    assert "relay answers with 0.9.3" in [x["check"] for x in _inside(world, st) if x["ok"] is False]


@pytest.mark.parametrize("rid", ["../..", "fc0001", "fc12180000abcd; rm -rf /", ""])
def test_only_real_run_ids(world, st, rid):
    with pytest.raises(Refused, match="not a run id"):
        fleetcheck.inside(_ff(), world, st, lambda w: FakeUser(world, w["name"]), PRIV, rid)


def test_confirm_only_when_the_server_part_really_ran():
    ok = [
        {"check": "firewall as set up", "ok": True, "line": ""},
        {"check": "test items removed", "ok": True, "line": ""},
    ]
    assert fleetcheck.may_confirm(ok + [{"check": "x: helper model answers", "ok": None, "line": "skipped"}])
    assert not fleetcheck.may_confirm(ok + [{"check": "x", "ok": False, "line": ""}])
    assert not fleetcheck.may_confirm([{"check": "server part over ssh", "ok": None, "line": ""}])
    assert not fleetcheck.may_confirm([{"check": "firewall as set up", "ok": None, "line": "off"}, ok[1]])


def test_outside_sees_open_admin_ports_and_public_admin(world):
    assert all(x["ok"] for x in fleetcheck.outside(_ff(), world, PUB))
    world.open_ports = {8412, 22}
    world.answers["https://publish.kunde-x.example/admin/api/workspaces"] = (200, "")
    bad = {x["check"]: x["line"] for x in fleetcheck.outside(_ff(), world, PUB) if not x["ok"]}
    assert bad["closed to the world"] == f"open on {PUB}: 8412, 22"
    assert "publish admin not public" in bad


def test_relay_down_fails_even_with_the_right_program(world, st):
    world.answers["http://127.0.0.1:8103/health"] = (None, "refused")
    bad = [x for x in _inside(world, st) if x["ok"] is False]
    assert [x["check"] for x in bad] == ["relay answers with 0.9.3"]
    assert "program says 0.9.3" in bad[0]["line"]


def test_real_get_follows_only_redirects_to_the_same_server():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from orch_fleet import serversetup

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            to = {"/a/x/": "/a/x/~cap/", "/away": "http://192.0.2.1/"}.get(self.path)
            self.send_response(302 if to else 200)
            if to:
                self.send_header("Location", to)
            self.end_headers()
            if not to:
                self.wfile.write(b"app page")

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        sysm = serversetup.RealSystem()
        assert sysm.get(base + "/a/x/") == (302, "")
        assert sysm.get(base + "/a/x/", follow=True) == (200, "app page")
        assert sysm.get(base + "/away", follow=True)[0] == 302  # another server: not followed
    finally:
        srv.shutdown()


def test_firewall_put_back_by_its_timer_says_so(tmp_path, monkeypatch):
    from orch_fleet import firewall

    monkeypatch.setattr(firewall, "settings", lambda ff: {"enabled": True})
    monkeypatch.setattr(firewall, "live_matches", lambda sysm, want: False)
    (tmp_path / "firewall.json").write_text(json.dumps({"rules": [["allow", "22/tcp"]]}))
    off = type(
        "Sys", (), {"run": lambda self, argv, check=True: subprocess.CompletedProcess(argv, 0, "", "")}
    )()
    plain = fleetcheck.firewall_drift(_ff(), off, tmp_path)
    assert plain["ok"] is False and plain["line"] == "ufw is off"
    (tmp_path / "firewall-rolled-back").write_text("2026-12-20T05:20:11Z\n")
    back = fleetcheck.firewall_drift(_ff(), None, tmp_path)
    assert back["ok"] is False
    assert "came back at 2026-12-20T05:20:11Z" in back["line"] and "never confirmed" in back["line"]


def test_an_unsent_test_message_leaves_the_outbox(world, st):
    world.relay_down = True
    lines = _inside(world, st)
    by = {x["check"]: x for x in lines}
    assert by["message round trip"]["ok"] is False
    assert by["test items removed"]["ok"] is True
    assert "/home/kunde-a/workspace/.orch/outbox/m_0123456789abcdef.json" in world.removed
    # the relay may have kept it after all: a best-effort done on the receiver, never counted as left behind
    assert ("kunde-b", ["orch", "relay", "done", "m_0123456789abcdef"]) in world.ran
    assert by["message round trip"]["line"] == "kunde-a could not send in 30 s: relay not reachable"


def test_a_short_relay_blip_is_tried_again(world, st):
    world.blip = True
    by = {x["check"]: x for x in _inside(world, st)}
    assert by["message round trip"]["ok"] is True
    assert by["test items removed"]["ok"] is True
    assert any(a[1:4] == ["relay", "done", "m_0123456789abcdef"] for _, a in world.ran)


def test_the_ticket_gets_one_task_a_record_per_check_and_the_run_last(tmp_path):
    from orch_fleet import cli

    class Sys:
        def __init__(self):
            self.ran = []

        def run(self, argv, stdin=None, check=True):
            self.ran.append(argv)
            out = "Added [c7]\n" if argv[1:3] == ["check", "add"] else ""
            return subprocess.CompletedProcess(argv, 0, out, "")

    lines = [fleetcheck._line("relay answers with 0.9.3", True, "ok"),
             fleetcheck._line("firewall as set up", False, "rules or defaults changed")]  # fmt: skip
    result = {"run": "fc12200534a135", **fleetcheck.summary(lines)}
    report = tmp_path / "fleet-check-x.json"
    report.write_text("{}")
    sysm = Sys()
    assert cli._to_ticket("WS-1", _ff(), "fc12200534a135", result, report, sysm) == ""
    records = [a for a in sysm.ran if a[1:3] == ["check", "record"]]
    assert [r[r.index("--exit") + 1] for r in records] == ["0", "1", "1"]
    assert records[-1][records[-1].index("--cmd") + 1] == (
        "fleet check fc12200534a135: 1 passed, 1 failed, 0 not checked"
    )
    assert all(r[3:5] == ["WS-1", "c7"] for r in records)
    assert sysm.ran[-1][1:3] == ["ticket", "attach"]


@pytest.mark.parametrize(
    ("status", "added", "says"),
    [
        ("Status: inactive\n", "", "ufw is off"),
        (
            "Status: active\nDefault: allow (incoming), allow (outgoing), deny (routed)\n",
            "",
            "default policies changed: Default: allow (incoming), allow (outgoing), deny (routed)",
        ),
        (
            "Status: active\nDefault: deny (incoming), allow (outgoing), deny (routed)\n",
            "B",
            "1 of 2 rules missing: allow 22/tcp",
        ),
        (
            "Status: active\nDefault: deny (incoming), allow (outgoing), deny (routed)\n",
            "BA",
            "rules moved out of their order or doubled",
        ),
    ],
)
def test_firewall_drift_says_what_differs(tmp_path, monkeypatch, status, added, says):
    from orch_fleet import firewall

    want = [["allow", "22/tcp"], ["deny", "8412/tcp"]]
    lines = {
        "A": f"ufw allow 22/tcp comment '{firewall.COMMENT}'",
        "B": f"ufw deny 8412/tcp comment '{firewall.COMMENT}'",
    }

    class Sys:
        def run(self, argv, check=True):
            out = status if argv[1:2] == ["status"] else "\n".join(lines[c] for c in added)
            return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(firewall, "settings", lambda ff: {"enabled": True})
    (tmp_path / "firewall.json").write_text(json.dumps({"rules": want}))
    got = fleetcheck.firewall_drift(_ff(), Sys(), tmp_path)
    assert got["ok"] is False and got["line"] == says


def test_no_forwarding_yet_counts_as_the_right_defaults():
    from orch_fleet import firewall

    off = "Status: active\nDefault: deny (incoming), allow (outgoing), disabled (routed)\n"
    assert firewall.defaults_ok(off, '"DROP"')
    assert not firewall.defaults_ok(off, '"ACCEPT"')  # forwarding once on would route
    assert firewall.defaults_ok(
        "Status: active\nDefault: deny (incoming), allow (outgoing), deny (routed)\n", ""
    )
    assert not firewall.defaults_ok(
        "Status: active\nDefault: deny (incoming), allow (outgoing), allow (routed)\n", ""
    )
    assert not firewall.defaults_ok(
        "Status: active\nDefault: allow (incoming), allow (outgoing), disabled (routed)\n", '"DROP"'
    )


def test_the_program_says_version_and_build_id():
    class Sys:
        def __init__(self, out, rc=0):
            self.out, self.rc = out, rc

        def run(self, argv, check=True):
            assert argv == ["/opt/orch/bin/orch-relay", "--version"]
            return subprocess.CompletedProcess(argv, self.rc, self.out, "")

    assert fleetcheck.program("relay", Sys("orch-relay 0.3.0 (ad28f56b)\n")) == ("0.3.0", "ad28f56b")
    assert fleetcheck.program("relay", Sys("orch-relay 0.3.0 (dev)\n")) == ("0.3.0", "dev")
    assert fleetcheck.program("relay", Sys("", 127)) == (None, None)
    assert fleetcheck.program("relay", Sys("something else\n")) == (None, None)


def test_a_program_replaced_but_not_restarted_fails(world, st, monkeypatch):
    monkeypatch.setattr(
        fleetcheck, "program", lambda role, sysm: ("0.9.3" if role == "relay" else "0.7.1", "c0ffee12")
    )
    bad = [x for x in _inside(world, st) if x["ok"] is False]
    assert {x["check"] for x in bad} == {"relay answers with 0.9.3", "publish answers with 0.7.1"}
    assert "ok b3b88f76" in bad[0]["line"] and "(c0ffee12)" in bad[0]["line"]


def test_a_message_id_of_another_form_is_never_passed_on(world, st, monkeypatch):
    real = FakeUser.orch_json

    def odd(self, folder, *args):
        got = real(self, folder, *args)
        return {**got, "id": "--all"} if args[:2] == ("relay", "send") else got

    monkeypatch.setattr(FakeUser, "orch_json", odd)
    by = {x["check"]: x for x in _inside(world, st)}
    assert by["message round trip"]["ok"] is False
    assert not any("--all" in a for _, a in world.ran if a[1:3] == ["relay", "done"])


def test_a_dashboard_still_starting_gets_a_moment(world, st):
    url = f"http://{PRIV}:8421/"
    answers = iter([(None, "refused"), (None, "refused"), (200, "page")])
    real = world.get
    world.get = lambda u, follow=False: next(answers) if u == url else real(u, follow)
    by = {x["check"]: x for x in _inside(world, st)}
    assert by["kunde-a: dashboard opens"]["ok"] is True


@pytest.mark.parametrize("second", [(0, ""), (2, "Refused: No such app.")])
def test_a_removal_that_timed_out_is_tried_once_more(second):
    """The first delete may run out of time although publish finishes it, or needs a second go (ORCH-4486)."""
    answers = [(2, "Refused: Publish can't be reached right now."), second]
    left = fleetcheck.remove_items(
        [("a: app", lambda: subprocess.CompletedProcess([], *_rc(answers.pop(0))))]
    )
    assert left == [] and answers == []


def test_no_such_item_on_the_first_try_still_counts_as_left():
    r = subprocess.CompletedProcess([], 2, "", "Refused: No such app.")
    assert fleetcheck.remove_items([("a: app", lambda: r)]) == ["a: app (Refused: No such app.)"]


def _rc(x):
    return x[0], "", x[1]


@pytest.mark.parametrize("url", ["file:///etc/shadow", "http://169.254.169.254/", "https://evil.example/f/1",
                                 "https://publish.kunde-x.example@evil.example/", ""])  # fmt: skip
def test_a_link_a_workspace_program_printed_is_opened_only_on_the_publish_host(url):
    class Never:
        def get(self, url, follow=False):
            raise AssertionError(url)

    assert fleetcheck._open(Never(), url, "publish.kunde-x.example") is None

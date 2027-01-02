"""The browser add-on's live view in the dashboard (ORCH-1493): stream and Stop behind the terminal's checks."""

import functools
import http.client
import json
import sys
import threading
import types

import pytest

from orch_dashboard import browseview, framepass
from orch_dashboard.server import make_server

TID = "t_abc123"


class Person:
    def __init__(self, ok=True):
        self.ok = ok

    def can_act(self, headers, port):
        return self.ok and headers.get("X-Orch-Page") == "secret"

    def authed(self, headers, port):
        return self.can_act(headers, port)

    def cookie_ok(self, headers, port):
        return self.ok

    revoked = False


@pytest.fixture
def fake_browse(monkeypatch):
    """A stand-in for the browse add-on's channel module: no browser, scripted messages."""
    calls = {"stop": [], "watch": 0, "pages": [], "person": []}
    msgs = [
        {"type": "hello", "generation": "0123456789abcdef", "ticket": TID},
        {"type": "tabs", "tabs": [{"title": "<b>Shop</b>", "url": "https://shop.example/", "current": True}]},
        {"type": "frame", "jpeg": "AAAA", "w": 1280, "h": 800, "at": 1.0},
        {"type": "secret-ish", "key": "never relayed"},
        {"type": "end", "why": "stopped by a person"},
    ]

    def watch(d, stop_after=None, person=False):
        calls["watch"] += 1
        calls["pages"].append(person)
        for m in msgs:  # the broker mints a person's page id itself
            yield {**m, "page": f"minted{calls['watch']}"} if person and m["type"] == "hello" else m

    def person(d, cmd, args):
        calls["person"].append((d.name, cmd, args))
        if args[1] == "not-mine":
            return {"ok": False, "out": "Another page has control of this browser."}
        return {
            "ok": True,
            "out": json.dumps({"state": "person", "epoch": 4, "mine": True, "page": "x", "sent": 2}),
        }

    def stop(d, gen):
        calls["stop"].append((d.name, gen))
        return {"ok": True, "out": "Stopped."}

    pkg = types.ModuleType("orch_browse")
    ch = types.ModuleType("orch_browse.channel")
    ch.watch, ch.stop, ch.person = watch, stop, person
    pkg.channel = ch
    monkeypatch.setitem(sys.modules, "orch_browse", pkg)
    monkeypatch.setitem(sys.modules, "orch_browse.channel", ch)
    return calls


@pytest.fixture
def ws(tmp_path):
    (tmp_path / ".orch" / "tickets").mkdir(parents=True)
    (tmp_path / ".orch" / "tickets" / f"{TID}.json").write_text(json.dumps({"id": TID, "title": "T"}))
    run = tmp_path / ".orch" / "addons" / "browse" / "run" / TID
    run.mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"state": "ready", "generation": "0123456789abcdef"}))
    (run / "channel.json").write_text(json.dumps({"address": "x", "family": "AF_UNIX", "key": "ab" * 32}))
    return tmp_path


@pytest.fixture
def server(ws):
    made = []

    def start(person=None):
        srv = make_server(ws, 0, orch_bin=sys.executable)
        srv.RequestHandlerClass = functools.partial(srv.RequestHandlerClass, session=person or Person())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        made.append(srv)
        return srv.server_address[1]

    yield start
    for srv in made:
        srv.shutdown()
        srv.server_close()


def get(port, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    r = conn.getresponse()
    return r.status, r.read().decode()


def post(port, path, body, secret="secret", origin=None, extra=None, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {
        "Content-Type": "application/json",
        "Origin": origin or f"http://127.0.0.1:{port}",
        "X-Orch-Page": secret,
        **(extra or {}),
    }
    conn.request("POST", path, raw if raw is not None else json.dumps(body).encode(), h)
    r = conn.getresponse()
    return r.status, r.read().decode()


def events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((lines.get("event"), json.loads(lines.get("data", "{}"))))
    return out


def test_signed_in_page_gets_the_stream_and_odd_messages_are_dropped(fake_browse, server):
    port = server()
    code, text = get(port, f"/api/browse/stream?ticket={TID}")
    assert code == 200
    ev = events(text)
    assert [e[0] for e in ev] == ["hello", "tabs", "frame", "end"]
    assert ev[2][1]["jpeg"] == "AAAA" and ev[3][1]["final"] is True
    assert "never relayed" not in text and "ab" * 32 not in text  # the broker's key never reaches the page


def test_a_full_room_is_not_the_end_of_the_browser(fake_browse, server, monkeypatch):
    def busy(d, stop_after=None, **_kw):
        yield {"type": "end", "why": "Too many people are watching.", "busy": True}

    monkeypatch.setattr(sys.modules["orch_browse.channel"], "watch", busy)
    port = server()
    code, text = get(port, f"/api/browse/stream?ticket={TID}")
    assert code == 200 and events(text) == [("end", {"why": "Too many people are watching.", "final": False})]


def test_stream_needs_sign_in_and_same_origin(fake_browse, server):
    port = server(Person(False))
    assert get(port, f"/api/browse/stream?ticket={TID}")[0] == 401  # no session: no read at all (ORCH-481)
    assert get(port, f"/api/browse/state?ticket={TID}")[0] == 401
    port = server()
    assert get(port, f"/api/browse/stream?ticket={TID}", {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert get(port, f"/api/browse/stream?ticket={TID}", {"Origin": "http://evil.example"})[0] == 403
    assert fake_browse["watch"] == 0


def test_unknown_ticket_or_odd_folder_is_no_browser(fake_browse, server, ws):
    port = server()
    for ref in ("../etc", "t_nothere", "%2e%2e%2f"):
        code, text = get(port, f"/api/browse/stream?ticket={ref}")
        assert code == 200 and events(text) == [("end", {"why": browseview.NO_BROWSER, "final": False})]
    assert fake_browse["watch"] == 0


def test_state_says_open_without_the_key(fake_browse, server):
    port = server()
    code, text = get(port, f"/api/browse/state?ticket={TID}")
    assert code == 200 and json.loads(text) == {"open": True, "generation": "0123456789abcdef"}


def test_stop_needs_the_persons_session_and_names_the_generation(fake_browse, server):
    port = server()
    body = {"ticket": TID, "generation": "0123456789abcdef"}
    assert post(port, "/api/browse/stop", body, secret="wrong")[0] == 403
    assert post(port, "/api/browse/stop", body, origin="http://evil.example")[0] == 403
    assert post(port, "/api/browse/stop", {"ticket": TID})[0] == 400
    assert post(port, "/api/browse/stop", {"ticket": TID, "generation": "../../x"})[0] == 404
    assert fake_browse["stop"] == []
    code, text = post(port, "/api/browse/stop", body)
    assert code == 200 and json.loads(text)["ok"] is True
    assert fake_browse["stop"] == [(TID, "0123456789abcdef")]


def test_without_the_add_on_it_says_so(server, monkeypatch):
    monkeypatch.setitem(sys.modules, "orch_browse", None)
    port = server()
    _code, text = get(port, f"/api/browse/stream?ticket={TID}")
    assert events(text) == [("end", {"why": browseview.NOT_ON, "final": True})]
    assert json.loads(get(port, f"/api/browse/state?ticket={TID}")[1]) == {"open": False}


def test_no_add_on_frame_may_watch_or_stop_a_browser():
    assert not framepass.ALL_ROOT_PATHS & {"/api/browse/stream", "/api/browse/state", "/api/browse/stop"}


# ---- every ticket's browser in one list (ORCH-1494: the Browser page and the small previews) ----


def _run(ws, tid, doc, channel=True, age=0.0):
    import os
    import time

    d = ws / ".orch" / "addons" / "browse" / "run" / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps(doc))
    if channel:
        (d / "channel.json").write_text(json.dumps({"key": "cd" * 32}))
    if age:
        t = time.time() - age
        os.utime(d / "state.json", (t, t))
    return d


def test_list_shows_open_and_recently_ended_without_keys(fake_browse, server, ws, monkeypatch):
    monkeypatch.setattr(browseview, "_on", lambda root: True)
    _run(
        ws,
        "t_old0001",
        {"state": "ended", "why": "closed after 15 minutes without a command"},
        False,
        age=2 * 86400,
    )
    _run(ws, "t_end0001", {"state": "ended", "why": "stopped by a person"}, False, age=600)
    _run(ws, "t_dead001", {"state": "ready", "generation": "ffffffffffffffff", "pid": 2**22 + 12345}, True)
    port = server()
    code, text = get(port, "/api/browse/list")
    assert code == 200
    doc = json.loads(text)
    assert doc["on"] is True
    rows = {r["ticket"]: r for r in doc["browsers"]}
    assert rows[TID]["open"] is True and rows[TID]["generation"] == "0123456789abcdef"
    assert rows[TID]["title"] == "T" and rows["t_end0001"]["title"] == ""  # no ticket file: no title
    assert rows["t_end0001"]["open"] is False and rows["t_end0001"]["why"] == "stopped by a person"
    assert "t_old0001" not in rows, "a browser that ended days ago is not listed"
    assert "t_dead001" not in rows or rows["t_dead001"]["open"] is False, "a broker that is gone is not live"
    assert doc["browsers"][0]["open"] is True, "open browsers come first"
    assert "ab" * 32 not in text and "cd" * 32 not in text and "address" not in text


def test_list_skips_links_and_odd_folders(fake_browse, ws, tmp_path, monkeypatch):
    monkeypatch.setattr(browseview, "_on", lambda root: True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "state.json").write_text(json.dumps({"state": "ready", "generation": "1" * 16}))
    (elsewhere / "channel.json").write_text("{}")
    base = ws / ".orch" / "addons" / "browse" / "run"
    (base / "t_link0001").symlink_to(elsewhere, target_is_directory=True)
    _run(ws, "not-a-ticket", {"state": "ready"})
    (base / "t_bad00001").mkdir()
    (base / "t_bad00001" / "state.json").write_text("[1, 2")
    tickets = [r["ticket"] for r in browseview.listing(ws)["browsers"]]
    assert tickets == [TID]


def test_list_needs_sign_in_and_says_off_without_the_add_on(server, monkeypatch):
    monkeypatch.setitem(sys.modules, "orch_browse", None)
    port = server(Person(False))
    assert get(port, "/api/browse/list")[0] == 401  # no session: no read at all (ORCH-481)
    port = server()
    assert get(port, "/api/browse/list", {"Origin": "http://evil.example"})[0] == 403
    assert json.loads(get(port, "/api/browse/list")[1]) == {"on": False, "browsers": []}


def test_list_is_off_while_the_add_on_is_not_turned_on(fake_browse, ws):
    assert browseview.listing(ws) == {
        "on": False,
        "browsers": [],
    }  # installed (the stand-in) but not turned on here


def test_no_add_on_frame_may_list_browsers():
    assert "/api/browse/list" not in framepass.ALL_ROOT_PATHS


# ---- take over and give back (ORCH-1495) ----

GEN = "0123456789abcdef"


def test_a_persons_stream_asks_the_broker_for_a_page_id(fake_browse, server):
    port = server()
    a = events(get(port, f"/api/browse/stream?ticket={TID}")[1])[0][1]["page"]
    b = events(get(port, f"/api/browse/stream?ticket={TID}")[1])[0][1]["page"]
    assert (a, b) == ("minted1", "minted2") and fake_browse["pages"] == [True, True]


def test_take_give_input_pass_on_to_the_broker(fake_browse, server):
    port = server()
    code, text = post(
        port,
        "/api/browse/take",
        {"ticket": TID, "generation": GEN, "page": "p1", "epoch": 3, "action": "take"},
    )
    assert code == 200 and json.loads(text) == {"state": "person", "epoch": 4, "mine": True, "sent": 2}
    events_ = [{"t": "down", "x": 1, "y": 2, "button": "left", "count": 1}]
    body = {
        "ticket": TID,
        "generation": GEN,
        "page": "p1",
        "epoch": 4,
        "w": 1280,
        "h": 800,
        "events": events_,
    }
    assert post(port, "/api/browse/input", body)[0] == 200
    assert (
        post(port, "/api/browse/give", {"ticket": TID, "generation": GEN, "page": "p1", "epoch": 4})[0] == 200
    )
    sent = fake_browse["person"]
    assert [c[1] for c in sent] == ["take", "input", "give"]
    assert sent[0][2] == [GEN, "p1", "3", "take"]
    assert json.loads(sent[1][2][3]) == {"w": 1280, "h": 800, "events": events_}
    code, text = post(
        port, "/api/browse/give", {"ticket": TID, "generation": GEN, "page": "not-mine", "epoch": 4}
    )
    assert code == 409 and "Another page" in text


@pytest.mark.parametrize(
    "path", ["/api/browse/take", "/api/browse/give", "/api/browse/input", "/api/browse/send"]
)
def test_take_over_routes_need_the_fence_the_session_and_json(fake_browse, server, path):
    port = server()
    body = {"ticket": TID, "generation": GEN, "page": "p1", "epoch": 1}
    if path.endswith("take"):
        body["action"] = "take"
    if path.endswith("input"):
        body.update(w=1280, h=800, events=[{"t": "move", "x": 1, "y": 1}])
    if path.endswith("send"):
        body["site"] = "portal.example"
    assert post(port, path, body, secret="wrong")[0] == 403  # the page secret: the person's own session
    assert post(port, path, body, origin="http://evil.example")[0] == 403
    assert post(port, path, body, extra={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert post(port, path, body, extra={"Content-Type": "text/plain"})[0] in (403, 415)
    # an add-on frame (its pass header, origin null) never reaches them
    assert post(port, path, body, origin="null", extra={"X-Orch-Frame": "a" * 30})[0] in (401, 403)
    assert post(port, path, {**body, "more": 1})[0] == 400
    assert post(port, path, {**body, "epoch": True})[0] == 400
    assert post(port, path, {**body, "epoch": -1})[0] == 400
    assert post(port, path, {**body, "generation": "../x"})[0] == 400
    assert post(port, path, {**body, "page": ""})[0] == 400
    assert post(port, path, {**body, "page": "p" * 65})[0] == 400
    assert post(port, path, body, raw=b"[1,")[0] == 400
    assert post(port, path, body, raw=b"{" + b" " * 40000 + b"}")[0] == 400  # too big
    assert fake_browse["person"] == []
    assert post(port, path, {**body, "ticket": "t_nothere"})[0] == 404


def test_input_and_take_values_are_checked(fake_browse, server):
    port = server()
    base = {"ticket": TID, "generation": GEN, "page": "p1", "epoch": 1}
    assert post(port, "/api/browse/take", {**base, "action": "steal"})[0] == 400
    assert (
        post(port, "/api/browse/take", {**base, "action": "send"})[0] == 400
    )  # only through /send, with a site
    for site in (None, 3, "Portal.example", "a b", "x/y", "a" * 254):
        assert post(port, "/api/browse/send", {**base, "site": site})[0] == 400
    for w, h, ev in ((0, 800, []), (1280, 5000, []), (1280, 800, {"t": "move"}), ("1280", 800, [])):
        assert post(port, "/api/browse/input", {**base, "w": w, "h": h, "events": ev})[0] == 400
    assert fake_browse["person"] == []


def test_no_add_on_frame_may_take_over():
    assert not framepass.ALL_ROOT_PATHS & {
        "/api/browse/take",
        "/api/browse/give",
        "/api/browse/input",
        "/api/browse/send",
    }


def test_send_passes_the_ticked_site_to_the_broker(fake_browse, server):
    """Owner pick A (q1): /api/browse/send is the broker's take command, action send, with the site ("" = none)."""
    port = server()
    base = {"ticket": TID, "generation": GEN, "page": "p1", "epoch": 4}
    assert post(port, "/api/browse/send", {**base, "site": "portal.example"})[0] == 200
    assert post(port, "/api/browse/send", {**base, "site": ""})[0] == 200
    sent = fake_browse["person"]
    assert [c[1] for c in sent] == ["take", "take"]
    assert sent[0][2] == [GEN, "p1", "4", "send", "portal.example"]
    assert sent[1][2] == [GEN, "p1", "4", "send", ""]


def test_list_says_who_drives_and_what_the_helper_asks(fake_browse, ws, monkeypatch):
    monkeypatch.setattr(browseview, "_on", lambda root: True)
    _run(
        ws,
        TID,
        {"state": "ready", "generation": GEN, "control": {"state": "paused", "asking": "Please sign in"}},
    )
    row = browseview.listing(ws)["browsers"][0]
    assert row["control"] == "paused" and row["asking"] == "Please sign in"
    _run(ws, TID, {"state": "ready", "generation": GEN, "control": {"state": "helper"}})
    row = browseview.listing(ws)["browsers"][0]
    assert "control" not in row and "asking" not in row


# ---- O-20, O-21 (owner, 28 Nov): allowed sites on the Browser page, and a browser the person opens ----
@pytest.fixture
def real_browse(monkeypatch, ws):
    """The browse add-on's own paths and filter (from its source folder), turned on in this workspace."""
    from pathlib import Path

    for name in [m for m in sys.modules if m == "orch_browse" or m.startswith("orch_browse.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "browse" / "src"))
    monkeypatch.setattr(browseview, "_on", lambda root: True)
    import importlib

    _sites_through_the_cli(monkeypatch, ws)
    return importlib.import_module("orch_browse.paths")


def _sites_through_the_cli(monkeypatch, ws):
    """The page's save runs `orch browse sites ... --by <person>` (ORCH-4334, one write path): here that command is
    the add-on's own main() in this process, with the stdin and the workspace the real run would have."""
    import contextlib
    import importlib
    import io
    from types import SimpleNamespace

    from orch_dashboard import actions

    cli = importlib.import_module("orch_browse.cli")
    ran = []
    mute = threading.Lock()

    def fake_run(argv, **kw):
        ran.append(list(argv))
        out = io.StringIO()
        with mute, monkeypatch.context() as m:
            m.setenv("ORCH_ROOT", str(ws))
            m.setattr(sys, "stdin", io.StringIO(kw.get("input") or ""))
            with contextlib.redirect_stdout(out):
                code = cli.main(list(argv)[1:] if argv[1] != "browse" else list(argv)[2:])
        return SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr="")

    monkeypatch.setattr(actions, "_run", fake_run)
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    return ran


def _sites_post(port, **body):
    doc = {"scope": "workspace", "ticket": None, "add": "", "remove": [], "check": False, **body}
    return post(port, "/api/browse/sites", doc)


def test_the_page_reads_the_workspace_list_and_each_open_tickets_own(real_browse, server, ws):
    paths = real_browse
    paths.save_workspace_sites(ws, ["20min.ch", "sbb.ch"])
    paths.save_sites(ws, TID, ["docs.python.org", "sbb.ch"])
    (ws / ".orch" / "tickets" / "t_done01.json").write_text(json.dumps({"id": "t_done01", "status": "done"}))
    paths.save_sites(ws, "t_done01", ["old.example.org"])
    port = server()
    code, text = get(port, "/api/browse/sites")
    doc = json.loads(text)
    assert code == 200 and doc["on"] is True and doc["workspace"] == ["20min.ch", "sbb.ch"]
    # a site on both lists is the workspace's; a finished ticket's list is not shown
    assert doc["tickets"] == [{"ticket": TID, "title": "T", "sites": ["docs.python.org"], "all": False}]
    assert get(server(Person(False)), "/api/browse/sites")[0] == 401
    assert get(port, "/api/browse/sites", {"Origin": "http://evil.example"})[0] == 403


def test_a_pasted_list_is_checked_first_then_saved_as_read(real_browse, server, ws):
    paths = real_browse
    paths.save_workspace_sites(ws, ["sbb.ch"])
    port = server()
    paste = "*.20min.ch\nhttps://www.NZZ.ch/zuerich, sbb.ch\n10.0.0.1"
    code, text = _sites_post(port, add=paste, check=True)
    doc = json.loads(text)
    assert (
        code == 200
        and doc["saved"] is False
        and doc["new"] == ["20min.ch", "www.nzz.ch"]
        and doc["known"] == 1
    )
    assert {"entry": "*.20min.ch", "site": "20min.ch"} in doc["changed"]
    assert [r["entry"] for r in doc["refused"]] == ["10.0.0.1"] and doc["refused_count"] == 1
    assert paths.load_workspace_sites(ws) == ["sbb.ch"]  # a check writes nothing
    code, text = _sites_post(port, add=paste)  # with an entry that cannot be a site nothing is half added
    assert code == 200 and json.loads(text)["saved"] is False and paths.load_workspace_sites(ws) == ["sbb.ch"]
    code, text = _sites_post(port, add=doc["new"])  # the person adds the ones that can
    assert code == 200 and json.loads(text)["saved"] is True
    assert paths.load_workspace_sites(ws) == ["20min.ch", "sbb.ch", "www.nzz.ch"]
    assert paths.load_sites(ws, TID) == ["20min.ch", "sbb.ch", "www.nzz.ch"]  # holds for every ticket
    code, text = _sites_post(port, remove=["sbb.ch"])
    assert json.loads(text)["removed"] == 1 and paths.load_workspace_sites(ws) == ["20min.ch", "www.nzz.ch"]


def test_a_save_goes_through_the_add_on_command_and_is_written_down(real_browse, server, ws, monkeypatch):
    from orch import rulelog

    paths = real_browse
    ran = _sites_through_the_cli(monkeypatch, ws)
    port = server()
    code, text = _sites_post(port, add="*.20min.ch\nsbb.ch")
    assert code == 200 and json.loads(text)["saved"] is True
    assert paths.load_workspace_sites(ws) == ["20min.ch", "sbb.ch"]
    assert len(ran) == 1 and ran[0][-5:-2] == ["--workspace", "add", "-"] and ran[0][-2] == "--by"
    assert ran[0][-1].startswith("human:")
    rows = rulelog.read(ws, area="web")
    assert len(rows) == 1 and rows[0]["by"] == ran[0][-1] and rows[0]["kind"] == "change"
    assert rows[0]["what"] == "2 sites allowed for every ticket: 20min.ch, sbb.ch"
    code, text = _sites_post(port, remove=["sbb.ch"])  # a check or an unchanged list writes nothing
    assert code == 200 and len(rulelog.read(ws, area="web")) == 2
    _sites_post(port, add="20min.ch")
    _sites_post(port, add="20min.ch", check=True)
    assert len(rulelog.read(ws, area="web")) == 2


def test_a_tickets_own_site_is_removed_on_the_same_path(real_browse, server, ws):
    paths = real_browse
    paths.save_sites(ws, TID, ["docs.python.org", "example.com"])
    port = server()
    code, _text = _sites_post(port, scope="ticket", ticket=TID, remove=["example.com"])
    assert code == 200 and paths.load_ticket_sites(ws, TID) == ["docs.python.org"]
    assert _sites_post(port, scope="ticket", ticket="t_nothere")[0] == 404
    assert _sites_post(port, scope="everything")[0] == 400
    assert _sites_post(port, ticket=TID)[0] == 400  # the workspace's list names no ticket


def test_a_thousand_sites_save_and_read_back(real_browse, server, ws):
    paths = real_browse
    port = server()
    paste = "\n".join(f"*.site{i}.example.org" for i in range(1000))
    code, text = _sites_post(port, add=paste)
    assert code == 200 and json.loads(text)["saved"] is True and len(json.loads(text)["new"]) == 1000
    assert len(json.loads(get(port, "/api/browse/sites")[1])["workspace"]) == 1000
    assert len(paths.load_sites(ws, TID)) == 1000


def test_all_sites_is_the_star_in_the_same_request(real_browse, server, ws):
    """ORCH-6376: adding or removing "*" is the switch; the list is kept, and the change is one line in the rules log."""
    paths, port = real_browse, server()
    paths.save_workspace_sites(ws, ["sbb.ch"])
    assert json.loads(get(port, "/api/browse/sites")[1])["all"] is False
    code, text = _sites_post(port, add="*, *.20min.ch", check=True)
    doc = json.loads(text)
    assert code == 200 and doc["all"] is True and doc["new"] == ["20min.ch"] and doc["refused"] == []
    assert paths.all_sites(ws) is None  # a check writes nothing
    code, text = _sites_post(port, add=["*"])
    assert code == 200 and json.loads(text)["saved"] is True
    doc = json.loads(get(port, "/api/browse/sites")[1])
    assert doc["all"] is True and doc["workspace"] == ["sbb.ch"]
    assert _sites_post(port, remove=["*"])[0] == 200
    assert _sites_post(port, remove=["*"])[0] == 200  # off already: nothing to do, no refusal
    doc = json.loads(get(port, "/api/browse/sites")[1])
    assert doc["all"] is False and doc["workspace"] == ["sbb.ch"]
    assert _sites_post(port, scope="ticket", ticket=TID, add=["*"])[0] == 200
    doc = json.loads(get(port, "/api/browse/sites")[1])
    assert doc["all"] is False and doc["tickets"] == [{"ticket": TID, "title": "T", "sites": [], "all": True}]


def test_with_all_sites_on_the_persons_own_browser_opens_any_site(real_browse, server, ws, monkeypatch):
    import importlib

    cli, opened = importlib.import_module("orch_browse.cli"), []
    monkeypatch.setattr(cli, "_browser", lambda root, tid, cmd, rest: (opened.append(rest), (0, "ok"))[1])
    port = server()
    real_browse.save_sites(ws, TID, [], True)  # a ticket's own switch is not the person's
    assert post(port, "/api/browse/open", {"address": "example.com"})[0] == 409
    real_browse.save_workspace_sites(ws, [], True)
    assert post(port, "/api/browse/open", {"address": "example.com"})[0] == 200
    assert opened == [["https://example.com"]]
    for inside in ("127.0.0.1", "localhost", "169.254.169.254", "*"):
        assert post(port, "/api/browse/open", {"address": inside})[0] == 409
    assert len(opened) == 1


@pytest.mark.parametrize("path", ["/api/browse/sites", "/api/browse/open", "/api/browse/locked"])
def test_only_a_persons_own_session_changes_sites_or_opens_a_browser(real_browse, server, ws, path):
    body = {
        "/api/browse/sites": {
            "scope": "workspace",
            "ticket": None,
            "add": "example.com",
            "remove": [],
            "check": False,
        },
        "/api/browse/open": {"address": "example.com"},
        "/api/browse/locked": {"on": True},
    }[path]
    port = server()
    assert post(port, path, body, secret="wrong")[0] == 403
    assert post(port, path, body, origin="http://evil.example")[0] == 403
    assert post(port, path, {**body, "extra": 1})[0] == 400
    assert post(port, path, body, extra={"Content-Type": "text/plain"})[0] == 415
    assert path not in framepass.ALL_ROOT_PATHS  # no add-on page reaches it
    assert real_browse.load_workspace_sites(ws) == []
    if path.endswith("sites"):  # nor "All sites" (ORCH-6376)
        for kw in ({"secret": "wrong"}, {"origin": "http://evil.example"}):
            assert post(port, path, {**body, "add": "*"}, **kw)[0] == 403
        assert real_browse.all_sites(ws) is None


def test_locked_mode_is_switched_through_the_one_command(real_browse, server, ws, monkeypatch):
    import importlib
    from types import ModuleType

    package = importlib.import_module("orch_browse")
    realbrowser = importlib.import_module("orch_browse.realbrowser")
    state = {"on": False}
    shared = ModuleType(
        "orch_browse.shared"
    )  # a stand-in: the real one needs websockets, not in this environment
    shared.Refused = type("Refused", (Exception,), {})
    shared.locked = lambda _root: state["on"]
    shared.set_locked = lambda _root, on: state.update(on=on) or True
    monkeypatch.setitem(sys.modules, "orch_browse.shared", shared)
    monkeypatch.setattr(package, "shared", shared, raising=False)
    ran = _sites_through_the_cli(monkeypatch, ws)
    port = server()
    monkeypatch.setattr(realbrowser, "supported", lambda: False)
    assert json.loads(get(port, "/api/browse/sites")[1])["locked"] is None  # no shared browser: no switch
    assert post(port, "/api/browse/locked", {"on": True})[0] == 404 and ran == []
    monkeypatch.setattr(realbrowser, "supported", lambda: True)
    assert json.loads(get(port, "/api/browse/sites")[1])["locked"] is False
    assert post(port, "/api/browse/locked", {"on": "yes"})[0] == 400
    code, text = post(port, "/api/browse/locked", {"on": True})
    assert (code, json.loads(text)) == (200, {"locked": True})
    assert ran[-1][-4:-1] == ["locked", "on", "--by"] and ran[-1][-1].startswith("human:")

    def busy(_root, _on):
        raise shared.Refused("The browser is still closing.")

    monkeypatch.setattr(shared, "set_locked", busy)
    code, text = post(port, "/api/browse/locked", {"on": True})
    assert code == 409 and "has not ended yet" in text


def test_open_a_browser_only_on_an_allowed_site(real_browse, server, ws, monkeypatch):
    paths = real_browse
    import importlib

    cli = importlib.import_module("orch_browse.cli")
    opened = []
    monkeypatch.setattr(
        cli, "_browser", lambda root, tid, cmd, rest: (opened.append((tid, cmd, rest)), (0, "ok"))[1]
    )
    port = server()
    code, text = post(port, "/api/browse/open", {"address": "example.com"})
    assert code == 409 and "No site is allowed yet" in text and opened == []
    paths.save_workspace_sites(ws, ["20min.ch"])
    code, text = post(port, "/api/browse/open", {"address": "https://evil.example/x"})
    assert code == 409 and "evil.example is not on the allowed sites" in text and opened == []
    code, text = post(port, "/api/browse/open", {"address": "10.0.0.1"})
    assert code == 409 and opened == []
    code, text = post(port, "/api/browse/open", {"address": "www.20min.ch"})
    own = browseview.OWN_RUN  # the person's own run: never a ticket, so no helper command can name it
    assert code == 200 and json.loads(text) == {"ticket": own, "site": "www.20min.ch"}
    assert opened == [(own, "open", ["https://www.20min.ch"])]
    code, text = post(port, "/api/browse/open", {"address": "https://20min.ch/zuerich"})
    assert code == 200 and opened[-1] == (own, "open", ["https://20min.ch/zuerich"])
    # ORCH-5654: an address typed without https:// keeps its path and query (it used to open the front page)
    code, text = post(port, "/api/browse/open", {"address": "20min.ch/docs/page?id=7"})
    assert code == 200 and json.loads(text)["site"] == "20min.ch"
    assert opened[-1] == (own, "open", ["https://20min.ch/docs/page?id=7"])
    code, text = post(port, "/api/browse/open", {"address": " WWW.20min.ch?id=7#top "})
    assert code == 200 and opened[-1] == (own, "open", ["https://www.20min.ch?id=7#top"])
    monkeypatch.setattr(
        cli,
        "_browser",
        lambda *a: (2, "The browser is not downloaded yet. A person runs once: orch browse setup"),
    )
    code, text = post(port, "/api/browse/open", {"address": "20min.ch"})
    assert code == 409 and "orch browse setup" in text  # the add-on's own words say what to do


def test_the_persons_own_browser_is_its_own_run_that_no_ticket_can_be(
    fake_browse, real_browse, server, ws, monkeypatch
):
    """O-20: the person's browser is held by a run that is not a ticket id, so `orch browse --ticket` (a helper's
    only way in) can never name it; the page reaches it through the person's own stream and Stop."""
    import re

    paths = real_browse
    own = browseview.OWN_RUN
    assert own == paths.OWN_RUN and not re.fullmatch(
        r"t_[a-z0-9]{6,16}", own
    )  # ticket.schema.json tid: never a ticket
    run = paths.run_dir(ws, own)
    (run / "state.json").write_text(json.dumps({"state": "ready", "generation": "f" * 16}))
    (run / "channel.json").write_text(json.dumps({"address": "x", "family": "AF_UNIX", "key": "ab" * 32}))
    rows = {r["ticket"]: r for r in browseview.listing(ws)["browsers"]}
    assert rows[own]["own"] is True and "own" not in rows[TID]
    assert browseview.run_dir(ws, own) == run and browseview.state(ws, own)["open"] is True
    paths.save_workspace_sites(ws, ["20min.ch"])
    paths.save_sites(ws, TID, ["docs.python.org"])
    assert paths.load_sites(ws, own) == ["20min.ch"]  # the workspace's list only, never a ticket's extras
    cli = __import__("importlib").import_module("orch_browse.cli")
    with pytest.raises(cli.Refused):
        cli._ticket(ws, own)  # what every `orch browse ... --ticket` goes through


# ---- ORCH-4537: the signed-in sites of the workspace's one browser ----
def test_the_owner_reads_the_signed_in_sites(real_browse, server, ws, monkeypatch):
    # the add-on's browser process needs its own libraries; here only what the dashboard asks of it
    shared = types.SimpleNamespace(signed_in=lambda _r: ["example.com"])
    part = browseview._part
    monkeypatch.setattr(browseview, "_part", lambda name: shared if name == "shared" else part(name))
    monkeypatch.setattr(browseview.sys, "platform", "linux")
    port = server()
    code, text = get(port, "/api/browse/signins")
    assert code == 200 and json.loads(text) == {
        "on": True,
        "shared": True,
        "locked": False,
        "sites": ["example.com"],
    }
    with monkeypatch.context() as m:  # locked mode: that browser is off, its logins are kept (ORCH-4538)
        m.setattr(browseview, "locked", lambda _r: True)
        assert json.loads(get(port, "/api/browse/signins")[1])["locked"] is True
    assert "/api/browse/signins" not in framepass.ALL_ROOT_PATHS  # no add-on page reads it
    monkeypatch.setattr(browseview.sys, "platform", "win32")
    assert json.loads(get(port, "/api/browse/signins")[1])["sites"] == ["example.com"]
    monkeypatch.setattr(browseview.sys, "platform", "freebsd14")  # no shared browser there
    assert json.loads(get(port, "/api/browse/signins")[1]) == {"on": True, "shared": False, "sites": []}


def test_only_a_persons_own_session_forgets_a_sign_in(real_browse, server, ws, monkeypatch):
    from orch_dashboard import actions

    ran = []

    def run(argv, **_kw):
        ran.append(argv[argv.index("browse") :])
        return types.SimpleNamespace(returncode=0, stdout='{"sites": ["b.example"]}\n', stderr="")

    monkeypatch.setattr(actions, "_run", run)
    port = server()
    one = {"site": "a.example", "all": False}
    assert post(port, "/api/browse/signins", one, secret="wrong")[0] == 403
    assert post(port, "/api/browse/signins", one, origin="http://evil.example")[0] == 403
    assert post(port, "/api/browse/signins", {**one, "extra": 1})[0] == 400
    for odd in (
        {"site": "", "all": False},
        {"site": "a.example", "all": True},
        {"site": "--all", "all": False},
    ):
        assert post(port, "/api/browse/signins", odd)[0] == 400, odd
    assert ran == []
    code, text = post(port, "/api/browse/signins", one)
    assert code == 200 and json.loads(text) == {"sites": ["b.example"]}
    assert post(port, "/api/browse/signins", {"site": "", "all": True})[0] == 200
    assert ran == [
        ["browse", "signins", "forget", "a.example", "--json"],
        ["browse", "signins", "forget", "--all", "--json"],
    ]

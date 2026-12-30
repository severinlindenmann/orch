"""The read-only Factory page server: API shapes, fences, file route, kit fallback, service url."""

import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import jsonschema
import pytest
from conftest import CONTRACTS, needs_links, posix_only
from orch import runfiles
from test_flow import (
    ask_stop,
    autopilot_order,
    core,
    finish_crew,
    started,
    waiting_stop,
)
from test_handover import directory, handed, set_status  # noqa: F401

from orch_factory import pageapi, server, service
from orch_factory.store import Store

PNG = b"\x89PNG\r\n\x1a\nfake"


@pytest.fixture(autouse=True)
def _vouch_key(monkeypatch):
    """The workspace's private vouch key, without a real key folder (its own tests: test_vouched_for in core)."""
    from orch import pagesession

    monkeypatch.setattr(
        pagesession, "vouch_key", lambda root, create=False: "workspace-vouch-key-" + "k" * 30
    )


def reader():
    """What the dashboard sends for a signed-in person who only reads."""
    from orch import pagesession

    return {pagesession.READ_VOUCH_HEADER: pagesession.read_vouch_key(Path())}


def request(srv, path, method="GET", headers=None, host=None, signed_in=True):
    port = srv.server_address[1]
    h = {"Host": host or f"127.0.0.1:{port}", **(reader() if signed_in else {}), **(headers or {})}
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, headers=h)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body, r


def get(srv, path, **kw):
    status, body, r = request(srv, path, **kw)
    ctype = r.getheader("Content-Type") or ""
    return status, (json.loads(body) if ctype.startswith("application/json") else body), r


@pytest.fixture
def srv(ws):
    s = server.make_server(ws)
    server.serve_in_thread(s)
    yield s
    s.shutdown()
    s.server_close()


def put_file(ws, rel, data=PNG):
    p = Store(ws).base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


# ---- API shapes ---------------------------------------------------------------------------------------------

ORDER_KEYS = {
    "id",
    "title",
    "kind",
    "phase",
    "stage",
    "line",
    "budget",
    "eta",
    "due",
    "open",
    "owner_min",
    "working",
    "draft_v",
}


def test_home_lists_orders_in_every_phase(ws, run, srv, proposal):
    draft = run("idea", "Just an idea")["order"]
    proposed = run("idea", "Proposed one")["order"]
    run("propose", proposed, "--file", "-", data=proposal)
    order, _ = started(ws, run)
    code, home, r = get(srv, "/api/home")
    assert code == 200 and r.getheader("Cache-Control") == "no-store"
    assert set(home) == {"generated_at", "orders", "autopilot", "day_limit", "watcher", "paused", "workspace"}
    assert home["autopilot"] is None and home["day_limit"] is None and home["watcher"] is False
    assert home["paused"] is None
    by = {o["id"]: o for o in home["orders"]}
    assert all(ORDER_KEYS <= set(o) for o in by.values())
    assert by[draft]["phase"] == "draft" and by[draft]["open"] is None and by[draft]["line"] == []
    p = by[proposed]
    assert (
        p["phase"] == "proposed"
        and p["open"]["kind"] == "start"
        and p["open"]["options"]
        == [
            "Start",
            "Edit",
            "Not now",
        ]
    )
    assert p["title"] == "Online booking page" and p["due"] == "2026-11-20" and p["owner_min"] == 3
    assert p["eta"] == "2026-11-13T19:30:00Z" and p["budget"] == {"used": 0, "cap": 150, "warn": False}
    assert [x["state"] for x in p["line"]] == ["todo", "todo", "todo"]
    assert by[order]["phase"] == "started" and by[order]["stage"] == "build" and by[order]["open"] is None


def test_line_label_comes_from_the_proposal(run, srv, proposal):
    import json

    data = json.loads(proposal)
    data["line"][0]["label"] = "Build the booking page"
    order = run("idea", "Labelled line")["order"]
    run("propose", order, "--file", "-", data=json.dumps(data).encode())
    _, o, _ = get(srv, f"/api/order/{order}")
    assert [x.get("label") for x in o["line"]] == ["Build the booking page", None, None]


def test_order_detail_shape(ws, run, srv):
    order, q = waiting_stop(ws, run, {"title": "Button colour", "tag": "taste"})
    run("tiny", order, "--minutes", "5", "--what", "Fix a typo")
    code, o, _ = get(srv, f"/api/order/{order}")
    assert code == 200
    assert ORDER_KEYS <= set(o) and {
        "proposal",
        "drafts",
        "crew",
        "changes",
        "tiny",
        "stops",
        "activity",
    } <= set(o)
    assert o["phase"] == "started" and o["stage"] == "build"
    assert o["open"] == {
        "q": q,
        "kind": "stop",
        "text": o["open"]["text"],
        "options": ["Continue", "Send back"],
        "data": o["open"]["data"],  # the structured stop: the page titles the card from it
    }
    assert o["open"]["data"]["stage"] == "build" and "before" not in o["open"]["text"]
    assert [x["state"] for x in o["line"]] == ["waiting", "todo"]
    assert o["proposal"]["kind"] == "run" and o["tiny"] == [{"what": "Fix a typo", "minutes": 5}]
    assert [(c["title"], c["role"], c["agent"], c["status"]) for c in o["crew"]] == [
        ("Booking form", "builder", "codex", "done"),
        ("Prepare the release", "builder", "codex", "todo"),
    ]
    assert o["crew"][1]["ticket"] is None and o["crew"][0]["ticket"].startswith("t_")
    stop = o["stops"][0]
    assert (stop["n"], stop["stage"], stop["state"], stop["answer"], stop["by"]) == (
        1,
        "build",
        "open",
        None,
        None,
    )
    assert stop["data"]["items"][0]["title"] == "Button colour"
    assert o["drafts"] == [{"v": 1, "at": o["drafts"][0]["at"]}] and o["drafts"][0]["at"].endswith("Z")
    assert o["changes"] == []


def test_stop_answered_and_change_states(ws, run, srv):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    change = json.loads(
        (__import__("conftest").CONTRACTS / "examples/factory-proposal/valid-change.json").read_text()
    )
    change["lands_in"] = "ship"
    change.pop("adds_tasks", None)
    run("change", order, "--file", "-", data=json.dumps(change).encode())
    o = get(srv, f"/api/order/{order}")[1]
    assert o["stops"][0]["state"] == "answered" and o["stops"][0]["answer"] == "Continue"
    assert o["stops"][0]["by"] == "human:anna"
    assert [c["state"] for c in o["changes"]] == ["open"] and o["open"]["kind"] == "change"
    cq = core(ws, "ticket", "show", order)["questions"][-1]["id"]
    core(ws, "answer", order, cq, "Accept", "--by", "human:anna")
    o = get(srv, f"/api/order/{order}")[1]
    assert [c["state"] for c in o["changes"]] == ["accepted"]
    assert o["changes"][0]["adds_min"] == change["adds_min"]


def test_unknown_or_bad_order_is_404(ws, run, srv):
    assert get(srv, "/api/order/t_zzzzzz")[0] == 404
    assert get(srv, "/api/order/not-an-id")[0] == 404
    assert get(srv, "/api/order/t_zzzzzz/draft/1")[0] == 404


def test_a_new_proposal_is_listed_by_the_running_server_without_a_restart(ws, run, srv, proposal):
    """Release-22 walk: proposed while the server ran, /api/home must list it on the next read (no cache anywhere)."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    assert next(o for o in get(srv, "/api/home")[1]["orders"] if o["id"] == order)["phase"] == "draft"
    run("propose", order, "--file", "-", data=proposal)
    row = next(o for o in get(srv, "/api/home")[1]["orders"] if o["id"] == order)
    assert row["phase"] == "proposed" and row["open"]
    assert get(srv, f"/api/order/{order}")[1]["phase"] == "proposed"


def test_an_open_page_follows_the_workspace_without_disturbing_you(srv):
    """The page re-reads home every 15 s while visible and redraws only on a change, never while you type or wait."""
    js = get(srv, "/web/factory.js")[1].decode()
    assert "setInterval(follow, 15000)" in js and "document.visibilityState !== 'visible'" in js
    assert "JSON.stringify({...data, generated_at: null}) !== lastHome" in js
    assert "asked.size > 0" in js and "t.value.trim()" in js  # a request waiting / a box with your text


def test_the_idea_box_never_cuts_text_silently_and_an_empty_draft_says_so(srv):
    """Bug hunt 17 Nov: a 15000-character paste was cut to 500 without a word; a 0-byte draft showed an empty box."""
    js = get(srv, "/web/factory.js")[1].decode()
    box = js[js.index("function ideaBox()") : js.index("let idea = null")]
    assert "field.maxLength" not in box  # the browser would cut the paste without a word
    assert "go.disabled = !field.value.trim() || over" in box and "fallback.hidden = !over" in box
    assert "'Too long for an idea here: ' + n + ' of ' + IDEA_MAX" in box
    assert (
        "draft.text.trim() ? group('card f-draft', draftText(draft.text)) : card('This draft is empty'" in js
    )


def test_draft_route(ws, run, srv):
    order = run("idea", "Idea", "--file", "-", data=b"# Hello <b>x</b>")["order"]
    code, body, _ = get(srv, f"/api/order/{order}/draft/1")
    assert code == 200 and body == {"v": 1, "text": "# Hello <b>x</b>"}
    assert get(srv, f"/api/order/{order}/draft/2")[0] == 404
    assert get(srv, f"/api/order/{order}/draft/0")[0] == 404
    assert get(srv, f"/api/order/{order}/draft/1x")[0] == 404
    put_file(ws, f"drafts/{order}/v7.md", b"a" * (pageapi.MAX_DRAFT + 10))
    body = get(srv, f"/api/order/{order}/draft/7")[1]
    assert len(body["text"]) == pageapi.MAX_DRAFT and body["truncated"] is True


def test_a_draft_says_whether_an_agent_works_on_it_and_its_newest_version(ws, run, srv):
    """Drafts waiting for you = phase draft and no agent working (core: Working while a run is on the ticket)."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    run("draft", order, "--file", "-", data=b"v2")
    o = get(srv, f"/api/order/{order}")[1]
    assert o["phase"] == "draft" and o["working"] is False and o["draft_v"] == 2
    assert o["agent_draft"] is True  # filed by an agent with `orch factory idea`: its v1 already counts
    path = ws / "fake-tickets" / f"{order}.json"
    t = json.loads(path.read_text())
    t["status"] = "active"
    path.write_text(json.dumps(t))
    (ws / "live-runs").write_text(order)  # a one-step run is on it
    row = next(x for x in get(srv, "/api/home")[1]["orders"] if x["id"] == order)
    assert row["working"] is True


def test_a_done_order_is_closed_and_its_draft_does_not_wait(ws, run, srv):
    """Same rule as needs(): the page's draftWaiting skips an order whose ticket is done or dropped."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    assert _home_row(srv, order)["closed"] is False
    _set_status(ws, order, "done")
    assert _home_row(srv, order)["closed"] is True
    assert run("needs") == []
    assert "o.agent_draft === true && !o.working && !o.closed" in _page_js()


def test_an_empty_draft_never_waits_for_you(ws, run, srv):
    """Persona test 18 Nov: an order from before ORCH-231 kept an empty v1, so Factory counted it as waiting and offered
    Plan the run on "This draft is empty". An empty newest draft is not the agent's draft; a written one is."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    put_file(ws, f"drafts/{order}/v1.md", b"  \n")  # the old empty file
    assert _home_row(srv, order)["agent_draft"] is False
    assert get(srv, f"/api/order/{order}")[1]["agent_draft"] is False
    run("draft", order, "--file", "-", data=b"v2 written")
    assert _home_row(srv, order)["agent_draft"] is True


def test_an_empty_draft_is_refused(ws, run):
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    r = run("draft", order, "--file", "-", data=b" \n", code=2)
    assert r["code"] == "invalid", r
    assert not (Store(ws).path(f"drafts/{order}/v2.md")).exists()


def _set_status(ws, order, status):
    path = ws / "fake-tickets" / f"{order}.json"
    t = json.loads(path.read_text())
    t["status"] = status
    path.write_text(json.dumps(t))


def _home_row(srv, order):
    return next(x for x in get(srv, "/api/home")[1]["orders"] if x["id"] == order)


def test_one_click_order_waits_for_you_as_soon_as_the_helpers_turn_ends(ws, srv):
    """Release-21 walk: the helper filed draft v2, asked its questions and left the ticket Working with its LIVE session idle
    at the prompt. The draft must wait for you (Plan the run) right after that one turn, on home and on the order."""
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "orch_factory",
            "act",
            "idea",
            "--by",
            "human:alex",
            "--json",
            "--",
            "Opening hours page",
        ],
        cwd=ws,
        capture_output=True,
        check=False,
        env=os.environ,
        timeout=30,
    )
    order = json.loads(r.stdout)["order"]
    _set_status(
        ws, order, "active"
    )  # the run the click started: no claim yet (starting up), then idle at the prompt
    row = _home_row(srv, order)
    assert (
        row["agent_draft"] is False and row["draft_v"] == 1
    )  # v1 = the person's words: never "waiting" (release-21)
    (ws / "live-runs").write_text(order)
    (ws / "live-state").write_text(json.dumps({order: "idle"}))
    assert (
        _home_row(srv, order)["agent_draft"] is False
    )  # an idle session before any agent draft: still not waiting
    (ws / "live-state").write_text(json.dumps({order: "working"}))
    assert _home_row(srv, order)["working"] is True  # the helper is writing
    subprocess.run(
        [sys.executable, "-m", "orch_factory", "draft", order, "--file", "-", "--json"],
        cwd=ws,
        input=b"v2 with 3 questions",
        capture_output=True,
        check=True,
        env=os.environ,
        timeout=30,
    )
    for state in ("idle", "attention"):  # its turn ended / it asks you: the ticket stays Working
        (ws / "live-state").write_text(json.dumps({order: state}))
        row = _home_row(srv, order)
        assert row["phase"] == "draft" and row["working"] is False and row["draft_v"] == 2, state
        assert row["agent_draft"] is True, state
        o = get(srv, f"/api/order/{order}")[1]
        assert o["working"] is False and o["draft_v"] == 2
    (ws / "live-state").write_text(json.dumps({order: "starting"}))
    assert _home_row(srv, order)["working"] is True
    (ws / "live-runs").write_text("")  # Working but no run on it (core settles it to Ready soon)
    assert _home_row(srv, order)["working"] is False


def test_an_order_whose_helper_ended_without_a_draft_offers_start_helper(ws, srv):
    """ORCH-5051: the helper stopped before the first draft and the page said only "Waiting for your helper" for ever."""
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "orch_factory",
            "act",
            "idea",
            "--by",
            "human:alex",
            "--json",
            "--",
            "Hours page",
        ],
        cwd=ws,
        capture_output=True,
        check=False,
        env=os.environ,
        timeout=30,
    )
    order = json.loads(r.stdout)["order"]
    path = ws / "fake-tickets" / f"{order}.json"

    def says(status, waiting_on=None):
        t = json.loads(path.read_text())
        t.update(status=status, waiting_on=waiting_on)
        path.write_text(json.dumps(t))
        row = _home_row(srv, order)["needs_helper"]
        assert get(srv, f"/api/order/{order}")[1]["needs_helper"] is row
        return row

    (ws / "live-runs").write_text(order)
    assert says("active") is False  # the helper writes
    assert says("ready") is False  # a run is still on it
    (ws / "live-runs").write_text("")
    assert says("ready") is True  # core: the helper stopped, the ticket is Ready again
    assert says("open") is True  # it never started
    assert says("waiting", {"kind": "external", "ref": "It did not start", "start": True}) is True
    assert says("waiting", {"kind": "time", "until": "2030-01-01T00:00:00Z"}) is False  # goes on by itself
    assert says("waiting", {"kind": "external", "ref": "Sign in", "signin": True}) is False
    (ws / "line-runs").write_text(order)
    assert says("ready") is False  # its start waits in line for a free place
    (ws / "line-runs").unlink()
    assert says("done") is False
    says("ready")
    subprocess.run(
        [sys.executable, "-m", "orch_factory", "draft", order, "--file", "-", "--json"],
        cwd=ws,
        input=b"v2",
        capture_output=True,
        check=True,
        env=os.environ,
        timeout=30,
    )
    assert _home_row(srv, order)["needs_helper"] is False  # the draft waits for the person instead


def test_a_draft_says_when_your_helper_plans_the_run(ws, run, srv):
    """ORCH-5116: after Plan the run the card said the helper works on the draft."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    _set_status(ws, order, "active")
    (ws / "live-runs").write_text(order)
    plan, change = "Now plan the run: propose the whole run", "Change the draft: shorter"
    for sent, planning in (
        ([], False),
        ([plan], True),
        ([plan, "And a map please"], True),
        ([plan, change], False),
        ([change, plan], True),
    ):
        (ws / "sent-input").write_text(json.dumps(sent))
        row = _home_row(srv, order)
        assert row["working"] is True and row["planning"] is planning, sent
    (ws / "live-runs").write_text("")  # its run ended: nobody plans
    assert _home_row(srv, order)["planning"] is False
    js = _page_js()  # the server reads the words the page sends
    assert f"'{pageapi.PLAN_WORDS} " in js and f"'{pageapi.CHANGE_WORDS} '" in js


def test_working_is_only_looked_up_for_drafts(ws, run, srv, proposal):
    """A proposed or started order keeps core's word (Working = an agent on it): no extra run status call."""
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    run("propose", order, "--file", "-", data=proposal)
    _set_status(ws, order, "active")
    before = (ws / "calls.jsonl").read_text().count('"status"')
    assert _home_row(srv, order)["working"] is True
    assert (ws / "calls.jsonl").read_text().count('"status"') == before


def test_draft_page_and_home_offer_plan_and_changes_inside_the_dashboard_only(srv):
    js = get(srv, "/web/factory.js")[1].decode()
    assert (
        "['drafts', orders.filter(draftWaiting)" in js and "draftActions(o, render)" in js
    )  # in "Needs you"
    assert "'Plan the run'" in js and "'Ask for changes'" in js
    assert "...(draftWaiting(order) ? [draftActions(order)]" in js  # the draft page
    assert (
        "o.phase === 'draft' && o.agent_draft === true && !o.working" in js
    )  # one rule: the agent's draft, turn ended
    assert "d.delivered === true || d.queued === true" in js  # "Sent" only when orch confirmed it
    assert "card('Your draft is ready'" in js and "if (order.phase === 'draft') {" in js  # the order page
    assert (
        "if (!embedded()) { box.append(" in js
    )  # outside the dashboard: a link to the ticket, nothing is sent


def test_autopilot_route_and_home_block(ws, run, srv):
    assert get(srv, "/api/autopilot")[1] == {"grants": [], "decisions": []}
    autopilot_order(ws, run)
    order, _ = started(ws, run)
    run("next", order)
    finish_crew(ws, run, order, "booking-form")
    q = ask_stop(ws, run, order, "build", {"title": "Wording", "tag": "routine"})
    run("decide", order, q, "--answer", "Continue", "--why", "Routine wording")
    code, a, _ = get(srv, "/api/autopilot")
    assert code == 200 and len(a["grants"]) == 1
    g = a["grants"][0]
    assert set(g) == {"order", "until", "may", "limits", "live"} and g["live"] is True
    assert g["may"] == ["routine", "taste"] and g["limits"]["days"] == 3
    assert [(d["order"], d["q"], d["answer"], d["why"]) for d in a["decisions"]] == [
        (order, q, "Continue", "Routine wording")
    ]
    home = get(srv, "/api/home")[1]
    assert home["autopilot"] == {"on": True, "until": g["until"], "decided_today": 1}
    o = get(srv, f"/api/order/{order}")[1]
    assert o["stops"][0]["state"] == "decided" and o["stops"][0]["by"] == "agent:factory"
    assert any(x["text"].startswith("Decided by agent:factory") for x in o["activity"])


def test_autopilot_order_summary(ws, run, srv):
    a, _ = autopilot_order(ws, run)
    o = get(srv, f"/api/order/{a}")[1]
    assert o["kind"] == "autopilot" and o["phase"] == "started" and o["crew"] == [] and o["stops"] == []
    assert o["proposal"]["kind"] == "autopilot"


def test_agent_start_never_reports_started(ws, run, srv):
    order, _ = started(ws, run, by="agent:worker")
    o = get(srv, f"/api/order/{order}")[1]
    assert o["phase"] == "proposed" and o["stage"] is None
    assert o["open"] is None or o["open"]["kind"] == "start"
    home = get(srv, "/api/home")[1]
    assert [x["phase"] for x in home["orders"]] == ["proposed"]
    assert o["crew"] == [] and o["stops"] == []


def test_agent_autopilot_start_never_reports_started(ws, run, srv):
    a, _ = autopilot_order(ws, run, by="agent:worker")
    assert get(srv, f"/api/order/{a}")[1]["phase"] == "proposed"
    assert get(srv, "/api/autopilot")[1]["grants"] == []
    assert get(srv, "/api/home")[1]["autopilot"] is None


def test_shipped_and_parked_phases(ws, run, srv, proposal):
    order, _ = started(ws, run)
    parked = run("idea", "Parked")["order"]
    q = run("propose", parked, "--file", "-", data=proposal)["question"]
    core(ws, "answer", parked, q, "Not now", "--by", "human:anna")
    by = {o["id"]: o["phase"] for o in get(srv, "/api/home")[1]["orders"]}
    assert by == {order: "started", parked: "parked"}


def test_broken_order_does_not_hide_the_others(ws, run, srv, proposal):
    good, _ = started(ws, run)
    bad = run("idea", "Bad")["order"]
    q = run("propose", bad, "--file", "-", data=proposal)["question"]
    t = json.loads((ws / "fake-tickets" / f"{bad}.json").read_text())
    t["questions"][0]["action"]["hash"] = "0" * 64
    (ws / "fake-tickets" / f"{bad}.json").write_text(json.dumps(t))
    by = {o["id"]: o for o in get(srv, "/api/home")[1]["orders"]}
    assert by[good]["phase"] == "started" and by[bad]["phase"] == "broken" and by[bad]["problem"]
    assert q


def test_reads_do_not_write(ws, run, srv):
    order, _ = waiting_stop(ws, run)
    store = Store(ws)
    snap = lambda: {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.base.rglob("*") if p.is_file()}
    calls = (ws / "calls.jsonl").read_text().count('"by": "agent:factory"')
    before = snap()
    for path in ("/api/home", f"/api/order/{order}", "/api/autopilot", "/"):
        get(srv, path)
    assert snap() == before
    assert (ws / "calls.jsonl").read_text().count('"by": "agent:factory"') == calls  # no write call to orch


# ---- stale answers ------------------------------------------------------------------------------------------


def test_slow_orch_returns_last_good_answer_stale(ws, run, monkeypatch):
    started(ws, run)
    s = server.make_server(ws, budget=0.3)
    server.serve_in_thread(s)
    try:
        good = get(s, "/api/home")[1]
        assert "stale" not in good
        real = pageapi.orchcli.own_tickets  # the page reads only Factory's own tickets (ORCH-1621)
        monkeypatch.setattr(pageapi.orchcli, "own_tickets", lambda root: (time.sleep(1.2), real(root))[1])
        t0 = time.time()
        code, body, _ = get(s, "/api/home")
        assert code == 200 and body["stale"] is True and body["orders"] == good["orders"]
        assert time.time() - t0 < 1.0
    finally:
        s.shutdown()
        s.server_close()


def test_slow_orch_without_any_good_answer_is_503(ws, run, monkeypatch):
    started(ws, run)
    monkeypatch.setattr(pageapi.orchcli, "own_tickets", lambda root: time.sleep(1.0))
    s = server.make_server(ws, budget=0.2, first=0.3)
    server.serve_in_thread(s)
    try:
        code, body, _ = get(s, "/api/home")
        assert code == 503 and body["stale"] is True and body["error"]
    finally:
        s.shutdown()
        s.server_close()


# ORCH-3293: on a large workspace the first build of the home or of an order took over the 2 s budget, the server
# answered 503 (no good answer to fall back on) and the page showed "Factory could not load this page".
def test_first_answer_waits_longer_than_the_budget(ws, run, monkeypatch):
    started(ws, run)
    real = pageapi.orchcli.own_tickets
    monkeypatch.setattr(pageapi.orchcli, "own_tickets", lambda root: (time.sleep(0.8), real(root))[1])
    s = server.make_server(ws, budget=0.2, first=5.0)
    server.serve_in_thread(s)
    try:
        code, body, _ = get(s, "/api/home")
        assert code == 200 and "stale" not in body and isinstance(body["orders"], list)
        t0 = time.time()  # once a good answer exists, a slow build gives it back at the short budget
        code, body, _ = get(s, "/api/home")
        assert code == 200 and body["stale"] is True and time.time() - t0 < 0.7
    finally:
        s.shutdown()
        s.server_close()


def test_first_answer_wait_stays_under_the_page_and_proxy_limits():
    assert (
        server.BUDGET < server.FIRST_BUDGET < 15
    )  # factory.js aborts a read after 15 s, the dashboard proxy at 20 s


# ---- fences ---------------------------------------------------------------------------------------------------


def test_bad_host_is_403(srv):
    for host in ("evil.example", "127.0.0.1", "evil.example:80", "127.0.0.1.evil.example:80", "[::1]:80"):
        assert request(srv, "/api/home", host=host)[0] == 403, host
        assert request(srv, "/", host=host)[0] in (200, 403)  # pages follow the shared rule; api never passes
    assert request(srv, "/api/home", host=f"localhost:{srv.server_address[1]}")[0] == 200


def test_reads_need_the_dashboards_word_on_this_computer_too(srv):
    """ORCH-4975: a program on this computer sets Host and Sec-Fetch-Site freely; only the vouch opens /api/."""
    order = "/api/order/t_abc123"
    paths = ("home", "autopilot", "reach")
    for path in (*("/api/" + p for p in paths), order, order + "/draft/1", order + "/file/a.png",
                 order + "/stop/1/scan", order + "/result/t_abc124/a.png"):  # fmt: skip
        code, body, _ = request(srv, path, signed_in=False)
        assert code == 403 and body.startswith(b"Sign in to "), path
        guess = {"X-Orch-Reader": "guess", "X-Orch-Person": "guess"}
        assert request(srv, path, headers=guess, signed_in=False)[0] == 403, path
        assert request(srv, path)[0] != 403, path
    for path in ("/", "/web/factory.js", "/kit/tokens.css"):
        assert request(srv, path, signed_in=False)[0] == 200, path


def test_cross_site_api_read_is_403(srv):
    assert request(srv, "/api/home", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(srv, "/api/home", headers={"Sec-Fetch-Site": "same-origin"})[0] == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
def test_only_get(srv, method):
    assert request(srv, "/api/home", method=method)[0] == 405
    assert request(srv, "/", method=method)[0] == 405


def test_write_methods_with_foreign_origin_are_403(srv):
    port = srv.server_address[1]
    assert request(srv, "/api/home", method="POST", headers={"Origin": "http://evil.example"})[0] == 403
    assert request(srv, "/api/home", method="POST", headers={"Origin": f"http://127.0.0.1:{port}"})[0] == 405


def test_no_cors_headers_and_security_headers(srv):
    _, _, r = request(srv, "/api/home")
    names = {k.lower() for k, _ in r.getheaders()}
    assert not any(n.startswith("access-control-") for n in names)
    assert r.getheader("Content-Security-Policy").startswith("default-src 'self'")
    assert r.getheader("Cross-Origin-Resource-Policy") == "same-origin"
    assert r.getheader("X-Content-Type-Options") == "nosniff" and r.getheader("Cache-Control") == "no-store"


def test_fallback_fence_matches_shared_rules(monkeypatch, srv):
    monkeypatch.setitem(sys.modules, "orch_ui", None)
    monkeypatch.setitem(sys.modules, "orch_ui.origin", None)
    assert request(srv, "/api/home", host="evil.example:80")[0] == 403
    assert request(srv, "/api/home", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(srv, "/api/home", method="POST")[0] == 405
    assert request(srv, "/api/home")[0] == 200


def test_unknown_paths_are_404(srv):
    for path in (
        "/nope",
        "/api/",
        "/api/order",
        "/web/../index.html",
        "/web/secret.py",
        "/kit/other.css",
        "/ready",
    ):
        assert request(srv, path)[0] == 404, path


# ---- index, prefix, assets ------------------------------------------------------------------------------------


def test_index_prefix_replacement(srv):
    code, plain, r = get(srv, "/")
    assert code == 200 and r.getheader("Content-Type").startswith("text/html") and b"__P__" not in plain
    code, body, _ = get(srv, "/", headers={"X-Forwarded-Prefix": "/addon/factory"})
    assert b"/addon/factory/web/factory.js" in body and b"__P__" not in body
    for bad in ("/addon/factory/../x", "//evil.example", "/addon/Factory", 'x"><script>', "/addon/factory/"):
        body = get(srv, "/", headers={"X-Forwarded-Prefix": bad})[1]
        assert b"__P__" not in body and bad.encode() not in body, bad


def test_web_files_from_a_fixed_list(srv):
    for name, ctype in (
        ("factory.css", "text/css"),
        ("factory.js", "text/javascript"),
        ("index.html", "text/html"),
    ):
        code, body, r = get(srv, f"/web/{name}")
        assert code == 200 and body and r.getheader("Content-Type").startswith(ctype), name
    assert get(srv, "/web/__init__.py")[0] == 404 and get(srv, "/web/")[0] == 404


def test_kit_missing_everywhere_is_404(srv, monkeypatch):
    monkeypatch.setitem(sys.modules, "orch_ui", None)
    monkeypatch.setitem(sys.modules, "orch_dashboard", None)
    assert get(srv, "/kit/tokens.css")[:2] == (404, b"not found")
    assert get(srv, "/web/factory.css")[0] == 200


def test_kit_from_orch_ui(srv, monkeypatch, tmp_path):
    static = tmp_path / "ui" / "static"
    static.mkdir(parents=True)
    (static / "components.js").write_bytes(b"1")
    fake = type(sys)("orch_ui")
    fake.__file__ = str(tmp_path / "ui" / "__init__.py")
    monkeypatch.setitem(sys.modules, "orch_ui", fake)
    monkeypatch.setitem(sys.modules, "orch_ui.origin", None)
    code, body, r = get(srv, "/kit/components.js")
    assert (code, body) == (200, b"1") and r.getheader("Content-Type").startswith("text/javascript")


# ---- image route ----------------------------------------------------------------------------------------------


def test_file_route_serves_stop_images(ws, run, srv):
    order, _ = waiting_stop(ws, run)
    put_file(ws, f"stops/{order}/before.png")
    put_file(ws, f"stops/{order}/s1/after.webp", b"RIFFxxxxWEBP")
    put_file(ws, f"stops/{order}/shot.jpg", b"\xff\xd8\xff")
    code, body, r = get(srv, f"/api/order/{order}/file/before.png")
    assert (code, body) == (200, PNG) and r.getheader("Content-Type") == "image/png"
    code, body, r = get(srv, f"/api/order/{order}/file/s1/after.webp")
    assert code == 200 and r.getheader("Content-Type") == "image/webp"
    assert get(srv, f"/api/order/{order}/file/s1%2Fafter.webp")[0] == 200  # as the page sends it
    assert get(srv, f"/api/order/{order}/file/shot.jpg")[2].getheader("Content-Type") == "image/jpeg"
    assert get(srv, f"/api/order/{order}/file/missing.png")[0] == 404


@needs_links
def test_file_route_refuses_everything_else(ws, run, srv, tmp_path):
    a, _ = waiting_stop(ws, run)
    b, _ = started(ws, run)
    put_file(ws, f"stops/{b}/secret.png", b"other order")
    put_file(ws, f"stops/{a}/notes.txt", b"text")
    put_file(ws, f"stops/{a}/page.svg", b"<svg/>")
    put_file(ws, f"stops/{a}/s1/deep/x.png")
    put_file(ws, f"stops/{a}/.hidden", b"x")
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    (Store(ws).base / "stops" / a / "link.png").symlink_to(outside)
    (Store(ws).base / "stops" / a / "s2").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "x.png").write_bytes(PNG)
    bad = [
        "notes.txt",
        "page.svg",
        ".hidden",
        "link.png",
        "s2/x.png",
        "s1/deep/x.png",
        f"../{b}/secret.png",
        f"..%2F{b}%2Fsecret.png",
        f"s1/../../{b}/secret.png",
        f"%2e%2e/{b}/secret.png",
        "..",
        "..%2f..%2fjournal.jsonl",
        "journal.jsonl",
        "before.png%00.txt",
        "a" * 90 + ".png",
        "s1/",
        "/etc/passwd",
        "S1/x.png",
        "x.png/",
    ]
    for name in bad:
        code, *_ = get(srv, f"/api/order/{a}/file/{name}")
        assert code == 404, name
    # another order's file only through its own id
    assert get(srv, f"/api/order/{b}/file/secret.png")[0] == 200
    assert get(srv, f"/api/order/{a}/file/secret.png")[0] == 404


def test_file_route_size_cap(ws, run, srv, monkeypatch):
    order, _ = waiting_stop(ws, run)
    monkeypatch.setattr(pageapi, "MAX_IMAGE", 100)
    put_file(ws, f"stops/{order}/ok.png", b"x" * 100)
    put_file(ws, f"stops/{order}/big.png", b"x" * 101)
    assert get(srv, f"/api/order/{order}/file/ok.png")[0] == 200
    assert get(srv, f"/api/order/{order}/file/big.png")[0] == 404


@posix_only
def test_file_route_refuses_a_fifo_and_a_linked_folder(ws, run, srv, tmp_path):
    order, _ = waiting_stop(ws, run)
    fifo = Store(ws).base / "stops" / order / "pipe.png"
    os.mkfifo(fifo)
    assert pageapi.image(ws, order, "pipe.png") is None  # never opened for reading (it would block)
    other = tmp_path / "other"
    other.mkdir()
    (other / "z.png").write_bytes(PNG)
    folder = Store(ws).base / "stops" / "t_linked1"
    folder.symlink_to(other, target_is_directory=True)
    assert get(srv, "/api/order/t_linked1/file/z.png")[0] == 404


# ---- service ----------------------------------------------------------------------------------------------------


def test_status_and_start_return_the_page_url(ws, run, monkeypatch):
    out = run("start")
    try:
        assert out["running"] is True and out["url"].startswith("http://127.0.0.1:")
        status = run("status")
        assert status["url"] == out["url"] and status["pid"] == out["pid"]
        assert service.page_url(ws) == out["url"]
        assert http_get(out["url"], "/api/home") == 403  # its own address, no sign-in (ORCH-4975)
        assert pageapi.home(ws)["watcher"] is True
        view = run("view")
        assert any(
            b.get("title") == "Factory page" and b["items"][0]["link"] == "addon:" for b in view["blocks"]
        )
    finally:
        run("stop")
    assert run("status", code=1) == {"running": False}
    assert service.page_url(ws) is None
    assert not any(b.get("title") == "Factory page" for b in run("view")["blocks"])


def http_get(url, path):
    host = url.removeprefix("http://")
    c = http.client.HTTPConnection(host, timeout=10)
    c.request("GET", path, headers={"Host": host})
    return c.getresponse().status


def test_page_url_needs_a_verified_watcher(ws):
    d = runfiles.run_dir(ws, "factory")
    runfiles.write_json(
        d / "factory.json", {"pid": os.getpid(), "nonce": "0" * 32, "started": "x", "port": 8431}
    )
    assert service.page_url(ws) is None  # a record that is not our watcher gives no address
    runfiles.write_json(d / "factory.json", {"pid": 1, "nonce": "0" * 32, "started": "x", "port": "8431"})
    assert service.page_url(ws, clean=False) is None


def test_server_binds_loopback_on_a_free_port(ws):
    a, b = server.make_server(ws), server.make_server(ws)
    try:
        assert a.server_address[0] == "127.0.0.1" and a.server_address[1] != b.server_address[1]
    finally:
        a.server_close()
        b.server_close()


def test_manifest_has_the_page():
    import tomllib
    from pathlib import Path

    import orch_factory

    m = tomllib.loads((Path(orch_factory.__file__).parent / "orch-addon.toml").read_text())
    assert m["page"] == {"path": "/", "label": "Open Factory"} and m["background"] is True


def test_threads_do_not_block_each_other(ws, run, srv):
    started(ws, run)
    results = []
    threads = [threading.Thread(target=lambda: results.append(get(srv, "/api/home")[0])) for _ in range(5)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert results == [200] * 5


def test_page_script_never_writes_html():
    """API text reaches the DOM only as text; links stay inside the allowlist (static check of web/factory.js)."""
    import re
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/orch_factory/web/factory.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacent|document\.write|srcdoc|eval\(|new Function", js)
    for target in re.findall(r"""['"](/#[a-z-]+)""", js):
        assert target in ("/#ticket", "/#chat", "/#settings", "/#sign-in", "/#home"), target
    assert js.count("/#home") == 1  # the paused notice: Home has the Turn on (ORCH-5113)
    # the one Settings link goes to Factory's own part of Settings (D6, ORCH-2315)
    assert "'/#settings/addons/factory'" in js


def test_page_decisions_only_post_the_open_question():
    """Inside the dashboard a decision posts {orch.question, ticket, question} to the parent (same origin); the page never sends an answer."""
    import re
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/orch_factory/web/factory.js").read_text(encoding="utf-8")
    posts = re.findall(r"postMessage\(([^;]*)\);", js)
    assert len(posts) == 3 and all("location.origin" in x for x in posts)
    assert sum("'orch.question'" in x for x in posts) == 1 and sum("'orch.say'" in x for x in posts) == 1
    # the idea box only NAMES the text: the dashboard files it as the person's click (orch.idea), the page writes nothing
    assert (
        sum(x.startswith("{...message, id, chan:") for x in posts) == 1
    )  # askDashboard: orch.idea and orch.send only (with the per-frame code the dashboard checks, ORCH-186)
    assert all("chan: (window.OrchFrame || {}).chan" in x for x in posts)
    assert "askDashboard({type: 'orch.idea', text: textValue})" in js
    assert "askDashboard({type: 'orch.send', ticket: order, text: words})" in js
    assert "d.type === 'orch.idea.done' && validId(d.order)" in js and "e.source !== window.parent" in js
    assert "d.type === 'orch.send.done' && validId(d.ticket)" in js
    assert "window.top !== window" in js
    assert not re.search(r"fetch\([^)]*method|method:\s*['\"]POST", js)


def test_page_has_no_frame_header_and_an_idea_box_with_the_pauses_row(srv):
    html = get(srv, "/")[1]
    assert b'id="navigation"' not in html and b"New idea in Chat" not in html
    assert b"/kit/widgets.css" in html
    js = get(srv, "/web/factory.js")[1].decode()
    assert "Start with this idea" in js and "setting-row f-pauses" in js
    # ORCH-2065: the row only opens Chat, so it is a Change in Chat button, never a switch that rolls back
    assert "'Change in Chat'" in js and "'switch'" not in js and "Ask me at every pause" not in js
    assert "run to the end" not in js
    assert "Open Chat" not in js


# ---- #816 B: hand-over on the order page --------------------------------------------------------------------


@pytest.mark.usefixtures("directory")
def test_handover_proposal_lines_carry_name_minutes_files_and_no_percentage(ws, run, srv):
    order, _tid = handed(ws, run)
    _, o, _ = get(srv, f"/api/order/{order}")
    (line,) = o["handover"]
    assert line["name"] == "Design" and line["workspace"] == "ws_design0001" and line["minutes"] == 40
    assert line["title"] == "Header picture for the price list"
    assert line["files"] == ["brief/header.md", "brief/old-header.png"]
    assert "%" not in json.dumps(o["handover"])


@pytest.mark.usefixtures("directory")
def test_handover_crew_rows_use_one_plain_word_mapping(ws, run, srv):
    order, tid = handed(ws, run)
    _, o, _ = get(srv, f"/api/order/{order}")
    row = next(c for c in o["crew"] if c["ticket"] == tid)
    assert row["with"]["words"] == "Goes to Design" and row["with"]["state"] is None
    run("crew", "start", order, "header-picture")
    expect = {
        "waiting_start": "Waiting for Design to start",
        "waiting_allow": "Waiting for Design to allow",
        "queued": "Queued at Design",
        "working": "Working at Design",
        "review": "Ready for review at Design",
        "done": "Done",
        "denied": "Design said no",
        "failed": "Failed at Design",
    }
    for state, words in expect.items():
        set_status(ws, state)
        run("next", order)
        _, o, _ = get(srv, f"/api/order/{order}")
        row = next(c for c in o["crew"] if c["ticket"] == tid)
        assert (row["with"]["state"], row["with"]["words"]) == (state, words), state
    assert row["with"]["since"] and not any(
        c["with"] for c in o["crew"] if c["ticket"] != tid and "with" in c
    )


# ---- fix wave b5: the page frame first, the newest draft, the draft's questions as cards ----------------------


def test_opened_without_the_sign_in_the_page_says_where_to_open_it():
    """ORCH-4975: a 403 is not "did not answer in time" with a Try again that can never work."""
    js = _page_js()
    assert "{status: response.status}" in js and "error.status === 403" in js
    assert "'Sign in to see Factory'" in js


def _page_js():
    from pathlib import Path

    return (Path(__file__).resolve().parents[1] / "src/orch_factory/web/factory.js").read_text(
        encoding="utf-8"
    )


def test_home_draws_the_frame_and_the_idea_box_before_the_order_list_is_read():
    js = _page_js()
    early = js.index(
        "view.replaceChildren(heading('Factory', 'Loading your runs…', ...settingsButton()), theIdea()"
    )
    assert early < js.index("await read('/api/home', signal)")
    # the same box (and its typed text) stays when the list comes
    assert "const box = theIdea()" in js and "view.append(box, askRow(auto))" in js


def test_empty_factory_is_the_idea_box_alone():
    """D4 (26 Nov, owner pick A): with nothing in Factory yet the idea box is the page, in the master's empty-page look
    (.page-empty: one sentence, the first step right there); no switch and no lines about what is missing."""
    js = _page_js()
    assert "el.classList.add('f-idea', 'page-empty')" in js and "group('page-empty-step')" in js
    assert "const empty = !orders.length && !auto?.on;" in js
    assert "if (empty) { view.append(box); return; }" in js
    assert js.index("if (empty) { view.append(box); return; }") < js.index(
        "Budget health: shows here once an order runs."
    )


def test_the_newest_draft_opens_without_a_click():
    js = _page_js()
    assert "'/draft')" in js and "'/draft/' + order.draft_v" not in js  # "Read draft" always means the newest
    assert "location.hash = '#/order/' + result.order + '/draft'" in js
    assert "match[6] || String(newest || 1)" in js


def test_draft_questions_are_cards_with_options_and_a_suggestion(ws, run, srv):
    order = run("idea", "Idea", "--file", "-", data=b"v1")["order"]
    run("draft", order, "--file", "-", data=b"v2")
    path = ws / "fake-tickets" / f"{order}.json"
    t = json.loads(path.read_text())
    t["questions"] = [
        {
            "id": "q1",
            "text": "Who uses it?",
            "options": ["Customers", "Staff"],
            "recommended": "Customers",
            "answer": None,
        },
        {
            "id": "q2",
            "text": "Old",
            "options": [],
            "recommended": None,
            "answer": "x",
            "answered_by": "human:a",
        },
        {"id": "q3", "text": "Ship?", "kind": "factory:stop", "options": [], "answer": None},
    ]
    path.write_text(json.dumps(t))
    o = get(srv, f"/api/order/{order}")[1]
    assert o["questions"] == [
        {"q": "q1", "text": "Who uses it?", "options": ["Customers", "Staff"], "recommended": "Customers"}
    ]
    js = _page_js()
    assert "...questionCards(order)" in js and "decide(order, 'Answer', true, x.q)" in js


def test_results_waiting_for_your_looks_good_are_one_card_on_factory(ws, run, srv):
    from test_flow import edit

    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    edit(ws, tid, lambda t: t.update(status="review"))
    row = _home_row(srv, order)
    assert row["results"] == [{"ticket": tid, "title": "Booking form"}]
    assert [r["tickets"] for r in row["reviews"]] == [[tid]]
    js = _page_js()
    assert (
        "orders.filter(o => o.open || draftWaiting(o) || reviews(o).length)" in js
    )  # not "nothing waits for you"
    assert (
        "['results', orders.filter(o => reviews(o).length), o => reviews(o).map(r => of(o, reviewCard(o, r, true)))]"
        in js
    )  # in "Needs you": one review per stage


def _built(ws, tid, *, picture=True, demo=True, exits=(0,), pulls=(("merged", 1),)):
    """A built crew task in review with its proof: a screenshot, a demo, recorded runs and pull requests."""
    from test_flow import edit

    files = (["home.png"] if picture else []) + (["demo.gif"] if demo else [])
    folder = ws / ".orch" / "tickets" / tid / "evidence"
    folder.mkdir(parents=True, exist_ok=True)
    for name in files:
        (folder / name).write_bytes(PNG)

    def fill(t):
        evidence = [
            {"type": "file", "ref": f".orch/tickets/{tid}/evidence/{n}", "title": "Home at 1280"}
            for n in files
        ]
        evidence += [{"type": "command", "ref": "pytest -q", "exit": x} for x in exits[:1]]
        t["checklist"] = [{"id": "c1", "text": "Build the form", "done": True, "evidence": evidence}]
        t["checklist"] += [
            {
                "id": f"c{i + 2}",
                "text": f"Step {i + 2}",
                "done": True,
                "evidence": [{"type": "command", "ref": "t", "exit": x}],
            }
            for i, x in enumerate(exits[1:])
        ]
        t["refs"] = [
            {"kind": "url", "url": f"https://github.com/o/r/pull/{n}", "status": state} for state, n in pulls
        ]
        t["status"] = "review"

    edit(ws, tid, fill)


def test_one_review_per_stage_shows_the_built_result(ws, run, srv):
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid, exits=(0, 1), pulls=(("merged", 1), ("open", 2)))
    o = get(srv, f"/api/order/{order}")[1]
    (review,) = o["reviews"]
    assert review["stage"] == "build" and review["tickets"] == [tid]
    assert review["pictures"] == [
        {"ticket": tid, "name": "home.png", "title": "Home at 1280", "task": "Booking form"}
    ]
    assert review["demo"] == {"ticket": tid, "name": "demo.gif", "title": "Home at 1280"}
    assert review["tests"] == {
        "passed": 1,
        "failed": 1,
        "failing": [{"task": "Booking form", "step": "Step 2"}],
    }
    assert review["code"] == {"merged": 1, "waiting": 1}
    assert review["tasks"][0]["tests"] == {"passed": 1, "failed": 1}
    assert _home_row(srv, order)["reviews"] == o["reviews"]  # Factory home shows the same review


def test_a_pull_request_closed_without_merging_is_not_waiting(ws, run, srv):
    """ORCH-419: a task with one merged and one closed (replaced) pull request reads Merged, not Not merged yet."""
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid, pulls=(("merged", 1), ("closed", 2)))
    (review,) = get(srv, f"/api/order/{order}")[1]["reviews"]
    assert review["code"] == {"merged": 1, "waiting": 0}
    assert review["tasks"][0]["code"] == {"merged": 1, "waiting": 0}


def test_needs_lists_the_stage_review_with_the_commands_that_answer_it(ws, run):
    """ORCH-419: `orch factory needs` lists the same stage review the page shows (needs contract), answered in a
    terminal by moving each built task to done; a change goes to the helper on the order."""
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid)
    rows = run("needs")
    jsonschema.validate(rows, json.loads((CONTRACTS / "needs.schema.json").read_text()))
    (row,) = rows
    assert row["id"] == f"factory:review:{order}:build" and row["kind"] == "factory:review"
    assert row["ticket"] == order and row["tickets"] == [tid] and row["tone"] == "needs-you"
    assert row["cli"] == f"orch ticket status {tid} done"
    assert "1 task waits for your Looks good" in row["text"] and f"orch run send {order}" in row["text"]
    from test_flow import edit

    edit(ws, tid, lambda t: t.update(status="done"))  # Looks good given: nothing waits any more
    assert run("needs") == []


def test_needs_reads_only_the_factory_tickets(ws, run):
    """ORCH-603: at 10,000 tickets a full ticket list took 43 s and needs gave no answer in its 2 s: needs asks
    core only for the tickets with Factory's data (orders, crew); an older core without that falls back."""
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid)
    (ws / "no-full-list").touch()
    (row,) = run("needs")
    assert row["id"] == f"factory:review:{order}:build" and row["tickets"] == [tid]
    (ws / "no-full-list").unlink()
    (ws / "old-core").touch()
    (row,) = run("needs")
    assert row["id"] == f"factory:review:{order}:build"


def test_a_review_without_proof_says_nothing_was_recorded(ws, run, srv):
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid, picture=False, demo=False, exits=(), pulls=())
    (review,) = get(srv, f"/api/order/{order}")[1]["reviews"]
    assert review["pictures"] == [] and review["demo"] is None
    assert review["tests"] == {"passed": 0, "failed": 0, "failing": []} and review["code"] == {
        "merged": 0,
        "waiting": 0,
    }


def test_a_built_task_picture_and_demo_are_served_only_for_the_order(ws, run, srv):
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid)
    status, body, r = get(srv, f"/api/order/{order}/result/{tid}/home.png")
    assert status == 200 and body == PNG and r.getheader("Content-Type") == "image/png"
    assert get(srv, f"/api/order/{order}/result/{tid}/demo.gif")[0] == 200
    (ws / ".orch" / "tickets" / tid / "evidence" / "other.png").write_bytes(PNG)  # not named in its evidence
    assert get(srv, f"/api/order/{order}/result/{tid}/other.png")[0] == 404
    assert get(srv, f"/api/order/t_zzzzzzz/result/{tid}/home.png")[0] == 404  # another order
    assert get(srv, f"/api/order/{order}/result/{tid}/..%2Fx.png")[0] == 404
    assert get(srv, f"/api/order/{order}/result/{tid}/notes.txt")[0] == 404


@needs_links
def test_a_linked_result_file_is_never_served(ws, run, srv, tmp_path):
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    _built(ws, tid)
    target = ws / ".orch" / "tickets" / tid / "evidence" / "home.png"
    target.unlink()
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    target.symlink_to(outside)
    assert get(srv, f"/api/order/{order}/result/{tid}/home.png")[0] == 404


def test_the_next_stage_says_it_is_starting(ws, run, srv, monkeypatch):
    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: True)  # with the watcher off, that is the reason
    order, _ = started(ws, run)
    run("next", order)
    row = _home_row(srv, order)  # the first stage too (ORCH-277): right after Start nothing else says it
    assert row["starting"] == "build" and row["waiting"] == {"kind": "starting"}
    finish_crew(ws, run, order, "booking-form")
    q = ask_stop(ws, run, order, "build")
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    row = _home_row(srv, order)
    assert row["phase"] == "started" and row["stage"] == "ship" and row["starting"] == "ship"
    assert "'Starting the ' + stageName(order, order.starting) + ' stage…'" in _page_js()


def test_no_eta_or_due_line_without_a_time():
    js = _page_js()
    assert "...(o.eta ? [meta('Ready around ' + when(o.eta))] : [])" in js
    assert "...(order.due ? [meta('Due ' + when(order.due))] : [])" in js


def test_a_missing_picture_says_so_in_plain_words():
    js = _page_js()
    assert "'No picture for this one yet.'" in js and "No image supplied" not in js


def test_stop_page_carries_and_links_the_preview(ws, run, srv):
    order, _ = waiting_stop(ws, run, {"title": "Typo", "tag": "routine", "preview": "http://127.0.0.1:5173/"})
    item = get(srv, f"/api/order/{order}")[1]["stops"][0]["data"]["items"][0]
    assert item["preview"] == "http://127.0.0.1:5173/"
    js = _page_js()
    assert "'Open the preview'" in js and "noopener noreferrer" in js and "/^https?:\\/\\/\\S+$/" in js


def test_the_stage_review_has_one_looks_good_and_change_and_no_look_at_buttons():
    """ORCH-335 (owner 17 Nov): one review per stage with the result itself; no per-task Look at button."""
    js = _page_js()
    assert "Look at" not in js and "Looks good, all" not in js
    assert "askDashboard({type: 'orch.looksgood', tickets}, 20000)" in js
    assert "say('Saving…')" in js  # the click shows at once (ORCH-419)
    assert "toAgent(order.id, 'Change at ' + stageName(order, review.stage) + ': ' + words)" in js
    assert "'Looks good'" in js and "'Change'" in js and "'What should change?'" in js
    assert (
        "UI.resultOverlay(items, index)" in js and "'Play the demo'" in js
    )  # pictures open big in the kit overlay
    assert (
        "'details'" not in js[js.index("function reviewCard") : js.index("function reviewActions")]
    )  # no toggles
    assert "'Nothing to show: no pictures or demo were added to this stage.'" in js
    assert "'Tests passed'" in js and "'Not merged yet'" in js and "'Merged'" in js
    assert "d.type === 'orch.looksgood.done'" in js and "d.type === 'orch.looksgood.failed'" in js


def test_the_page_loads_the_kit_result_widget(srv):
    html = get(srv, "/")[1].decode()
    assert "/kit/results.js" in html and "/kit/results.css" in html and "/kit/icons.js" in html
    assert {"results.js", "results.css", "icons.js"} <= set(server.KIT_FILES)  # served from the master kit


def test_home_has_no_empty_sections():
    """ORCH-72 (owner 16 Nov): what waits comes first, an empty kind gets no section of its own; the missing kinds are
    named once in one quiet line ("Nothing else in Factory right now: no drafts, stops ... They show here when they come")."""
    import shutil
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/orch_factory/web/factory.js").read_text(encoding="utf-8")
    home = js[js.index("function home(data)") : js.index("function line(items)")]
    for old in (
        "No drafts waiting",
        "No proposals waiting",
        "No stops waiting",
        "No results waiting",
        "No running orders",
        "No shipped work",
        "No saved ideas",
        "planned runs are below",
    ):
        assert old not in home, old
    assert "if (!rows.length) return;" in home and "badge('Needs you')" in home
    assert "'Nothing else in Factory right now: no '" in home and "They show here when they come." in home
    if not shutil.which("node"):
        return
    start = js.index("const listWords")
    words = subprocess.run(
        [
            "node",
            "-e",
            js[start : js.index("\n", start)] + "\nconsole.log(JSON.stringify([[], ['drafts'],"
            " ['drafts', 'stops'], ['drafts', 'stops', 'running orders']].map(listWords)))",
        ],
        capture_output=True,
        encoding="utf-8",  # node writes UTF-8; Windows reads cp1252 by default
        check=True,
    ).stdout
    assert json.loads(words) == ["", "drafts", "drafts or stops", "drafts, stops or running orders"]


def test_home_names_budget_health_once_when_no_order_runs():
    """ORCH-480 (owner 18 Nov): Budget health lives on running order cards; with none running the home page shows
    one quiet line instead, and a running order keeps its card's Budget health as before."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "src/orch_factory/web/factory.js").read_text(encoding="utf-8")
    home = js[js.index("function home(data)") : js.index("function line(items)")]
    line = "if (!running.length) view.append(meta('Budget health: shows here once an order runs.'));"
    assert home.count("Budget health: shows here once an order runs.") == 1 and line in home
    assert "budget(o), ...(o.next_stop_at" in home  # running cards still carry their Budget health


# ORCH-277: a started order that says Running while nobody works says why instead


def test_a_started_order_says_why_nothing_works(ws, run, srv, monkeypatch):
    from test_flow import edit

    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: True)
    order, _ = started(ws, run)
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    edit(ws, tid, lambda t: t.update(status="active"))
    assert _home_row(srv, order)["waiting"] is None  # a crew helper works on it
    edit(ws, tid, lambda t: t.update(status="ready"))
    assert _home_row(srv, order)["waiting"] == {"kind": "idle"}
    until = "2026-11-17T20:25:00+01:00"
    edit(ws, tid, lambda t: t.update(status="waiting", waiting_on={"kind": "time", "until": until}))
    assert _home_row(srv, order)["waiting"] == {"kind": "time", "task": "Booking form", "until": until}
    edit(ws, tid, lambda t: t.update(status="waiting", waiting_on={"kind": "external", "ref": "a reply"}))
    assert _home_row(srv, order)["waiting"] == {"kind": "ticket", "task": "Booking form"}
    edit(ws, tid, lambda t: t.update(questions=[{"id": "q1", "text": "Which colour?", "answer": None}]))
    assert _home_row(srv, order)["waiting"] == {"kind": "you", "task": "Booking form"}
    assert get(srv, f"/api/order/{order}")[1]["waiting"] == {"kind": "you", "task": "Booking form"}


def test_a_start_core_refused_says_why_and_the_watcher_off_says_so(ws, run, srv, monkeypatch):
    from orch_factory import watch

    order, _ = started(ws, run)
    (ws / "fail-run").write_text(
        "t_x waits in line: the computer is very busy. It starts by itself when that passes."
    )
    assert watch.once(ws) == []
    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: True)
    w = _home_row(srv, order)["waiting"]
    assert w["kind"] == "held" and w["since"]
    assert w["why"] == "the computer is very busy. It starts by itself when that passes."  # no ticket id
    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: False)
    assert _home_row(srv, order)["waiting"]["kind"] == "held"  # the refusal is the better reason
    (ws / "fail-run").unlink()
    assert len(watch.once(ws)) == 1  # started now: the reason is gone
    assert watch.held(Store(ws)) == {}
    assert _home_row(srv, order)["waiting"] == {"kind": "watcher", "workspace": ws.name}


def test_a_stopped_factory_names_the_workspace_and_viewing_starts_nothing(ws, run, srv):
    """ORCH-1857: Factory's process is off. The list and the order give the same reason and name the workspace where
    `orch factory start` is run again; reading the page starts no run and no Factory process."""
    order, _ = started(ws, run)

    def calls():
        return [json.loads(x)["args"] for x in (ws / "calls.jsonl").read_text().splitlines()]

    before = len(calls())
    code, home, _r = get(srv, "/api/home")
    assert code == 200 and home["watcher"] is False and home["workspace"] == ws.name
    stopped = {"kind": "watcher", "workspace": ws.name}
    assert _home_row(srv, order)["waiting"] == stopped
    assert get(srv, f"/api/order/{order}")[1]["waiting"] == stopped
    seen = calls()[before:]
    assert seen and all(not c or c[0] not in ("run", "start", "factory", "addon") for c in seen)  # reads only
    assert service.running_pid(ws) is None


def test_the_workspace_s_own_name_is_shown_when_it_has_one(ws, run, srv, monkeypatch):
    from orch import config

    order, _ = started(ws, run)
    monkeypatch.setattr(config, "workspace_name", lambda root: "Acme marketing")
    assert get(srv, "/api/home")[1]["workspace"] == "Acme marketing"
    assert _home_row(srv, order)["waiting"] == {"kind": "watcher", "workspace": "Acme marketing"}


def test_other_waits_and_a_running_factory_never_name_the_workspace(ws, run, srv, monkeypatch):
    from test_flow import edit

    order, _ = started(ws, run)
    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: True)  # started again: the reason is gone
    assert _home_row(srv, order)["waiting"] == {"kind": "starting"}
    assert get(srv, f"/api/order/{order}")[1]["waiting"] == {"kind": "starting"}
    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: False)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    edit(ws, tid, lambda t: t.update(questions=[{"id": "q1", "text": "Which colour?", "answer": None}]))
    assert _home_row(srv, order)["waiting"] == {
        "kind": "you",
        "task": "Booking form",
    }  # your answer comes first


def test_a_paused_workspace_says_so_at_once_on_the_list_and_the_order(ws, run, srv, monkeypatch):
    """ORCH-5113: while automation is paused the page said Factory starts the helper again in a few minutes, and after
    the first refused start a terminal command."""
    from test_flow import edit

    from orch_factory import watch

    monkeypatch.setattr(pageapi, "_watcher_on", lambda root: True)
    paused = {"reason": "Disk almost full"}
    monkeypatch.setattr(pageapi, "_paused", lambda root: paused)
    order, _ = started(ws, run)
    both = lambda: [_home_row(srv, order)["waiting"], get(srv, f"/api/order/{order}")[1]["waiting"]]
    assert both() == [{"kind": "paused"}] * 2  # at once, before any start was refused
    assert get(srv, "/api/home")[1]["paused"] == paused
    assert _home_row(srv, order)["next_stop_at"] is None
    (ws / "fail-run").write_text("Automation is paused in this workspace. Turn it back on with: orch resume.")
    assert watch.once(ws) == [] and watch.held(Store(ws))
    assert both() == [{"kind": "paused"}] * 2  # never the terminal command
    run("next", order)
    tid = run("crew", "add", order, "booking-form")["ticket"]
    until = "2026-11-17T20:25:00+01:00"
    edit(ws, tid, lambda t: t.update(status="waiting", waiting_on={"kind": "time", "until": until}))
    assert both() == [{"kind": "paused"}] * 2  # the time alone does not move it on
    edit(ws, tid, lambda t: t.update(questions=[{"id": "q1", "text": "Which colour?", "answer": None}]))
    assert both() == [{"kind": "you", "paused": True, "task": "Booking form"}] * 2
    edit(ws, tid, lambda t: t.update(status="active", questions=[], waiting_on=None))
    assert both() == [None, None]  # a helper that works already goes on
    edit(ws, tid, lambda t: t.update(status="ready"))
    paused = None  # turned on again: the old refusal is no reason any more
    assert both() == [{"kind": "idle"}] * 2
    assert get(srv, "/api/home")[1]["paused"] is None


def test_the_pause_is_read_from_the_core(tmp_path, monkeypatch):
    import sys
    from types import ModuleType

    brake = ModuleType("orch.brake")
    orch = ModuleType("orch")
    orch.brake = brake
    monkeypatch.setitem(sys.modules, "orch", orch)
    monkeypatch.setitem(sys.modules, "orch.brake", brake)
    for rec, said in (
        (None, None),
        ({"by": "human:a"}, {"reason": ""}),
        ({"reason": "Disk almost full."}, {"reason": "Disk almost full"}),
    ):
        brake.paused = lambda root, rec=rec: rec
        assert pageapi._paused(tmp_path) == said
    del brake.paused  # an older core
    assert pageapi._paused(tmp_path) is None


def test_the_pause_notice_leads_to_the_dashboards_own_turn_on():
    js = _page_js()
    assert "if (homeData.paused) next.push(pausedNotice(homeData.paused));" in js
    body = js[js.index("function pausedNotice(paused)") : js.index("function showNotices(")]
    assert "'Automation is paused'" in body and "link('Turn it on from Home', '/#home')" in body
    assert "orch resume" not in js


def test_a_stopped_factory_says_where_and_who_starts_it_with_no_button():
    js = _page_js()
    body = js[js.index("function stopped(workspace)") : js.index("function showNotices(")]
    assert "Whoever runs orch for that workspace can start it again there with " in body
    assert "node('code', 'orch factory start')" in body
    assert "Factory then starts helpers again on its started runs." in body
    assert "button" not in body and "act(" not in body  # deliberate: no one-click start from a view
    assert (
        "this computer"
        not in (body + js[js.index("function waitWords(") : js.index("const waitNote")]).lower()
    )
    assert "if (homeData.watcher === false) next.push(stopped(homeData.workspace))" in js


def test_the_page_words_why_nothing_works():
    js = _page_js()
    assert "function waitWords(order)" in js
    assert "card(o.title, stages(o), ...waitNote(o), ...startingNote(o)" in js  # Factory home
    assert "card('Stages', stages(order), ...waitNote(order)" in js  # the order page
    assert "(waitWords(order) ? 'Waiting' : 'Running')" in js
    for words in (
        "Nothing moves on until you answer",
        "'Waiting until ' + when(w.until)",
        "Your helper has not started yet",
        "The workspace's Factory process is not running, so the run cannot advance.",
        "No helper is working on it right now",
    ):
        assert words in js


# ORCH-277: a parked order can be started from its page


def test_a_parked_order_is_asked_again_and_the_persons_start_starts_it(ws, run, srv, proposal):
    parked = run("idea", "Parked")["order"]
    q = run("propose", parked, "--file", "-", data=proposal)["question"]
    core(ws, "answer", parked, q, "Not now", "--by", "human:anna")
    assert _home_row(srv, parked)["phase"] == "parked"
    out = run("act", "start", parked, "--by", "human:anna")
    assert out["order"] == parked and out["question"] != q
    row = _home_row(srv, parked)
    assert row["phase"] == "proposed" and row["open"]["q"] == out["question"]
    run("act", "start", parked, "--by", "human:anna", code=2)  # not parked any more
    core(ws, "answer", parked, out["question"], "Start", "--by", "human:anna")
    assert _home_row(srv, parked)["phase"] == "started"
    assert run("next", parked)["step"] == "start-crew"


def test_an_order_says_when_it_is_ready_only_while_it_waits_for_start_or_runs(ws, run, srv, proposal):
    order = run("idea", "Later")["order"]
    q = run("propose", order, "--file", "-", data=proposal)["question"]
    planned = json.loads(proposal)["time"]["eta_to"]
    assert _home_row(srv, order)["eta"] == planned
    core(ws, "answer", order, q, "Not now", "--by", "human:anna")
    assert _home_row(srv, order)["phase"] == "parked" and _home_row(srv, order)["eta"] is None
    q = run("act", "start", order, "--by", "human:anna")["question"]
    core(ws, "answer", order, q, "Start", "--by", "human:anna")
    row = _home_row(srv, order)
    assert row["phase"] == "started" and row["eta"] == planned


def test_only_a_person_starts_a_parked_order_and_only_a_parked_one(ws, run, proposal):
    parked = run("idea", "Parked")["order"]
    q = run("propose", parked, "--file", "-", data=proposal)["question"]
    assert (
        run("act", "start", parked, "--by", "human:anna", code=2)["code"] == "conflict"
    )  # still waits for you
    core(ws, "answer", parked, q, "Not now", "--by", "human:anna")
    assert run("act", "start", parked, "--by", "agent:worker", code=2)["code"] == "refused"
    assert run("act", "start", parked, code=2)["code"] == "refused"


def test_a_parked_order_page_has_a_start_button():
    js = _page_js()
    assert "if (order.phase === 'parked') aside.append(parkedCard(order));" in js
    assert "askDashboard({type: 'orch.start', order: order.id})" in js
    assert "card('Saved for later'" in js


def test_manifest_declares_the_start_act():
    import tomllib
    from pathlib import Path

    m = tomllib.loads((Path(pageapi.__file__).with_name("orch-addon.toml")).read_text())
    assert m["acts"]["start"]["who"] == "people"


def test_held_words_carry_no_ticket_ids():
    assert pageapi._held_words("ORCH-12 waits in line: the disk is almost full. It starts by itself.") == (
        "the disk is almost full. It starts by itself."
    )
    assert "ORCH-3" not in pageapi._held_words(
        "3 helpers are working at once. ORCH-3 waits in line and starts."
    )


def test_the_line_also_says_what_moves_the_order_on():
    js = _page_js()
    for words in (
        "Your answer moves it on.",
        "It goes on by itself then.",
        "can start it again there with ",
        "Factory starts your helper again in a few minutes.",
        "starting it again did not help",
    ):
        assert words in js


def test_budget_health_is_measured_when_the_page_reads_it(ws, run, srv):
    """ORCH-411: with no watcher and no `next`, a started order still shows the active minutes really used."""
    from test_flow import record

    order, _ = started(ws, run)
    pageapi._measured.clear()
    record(ws, order, minutes=12, gap=4)
    code, home, _ = get(srv, "/api/home")
    by = {o["id"]: o for o in home["orders"]}
    assert code == 200 and by[order]["budget"]["used"] == 12


def test_an_old_measurement_is_shown_while_it_is_measured_again(ws, run, srv, monkeypatch):
    """ORCH-3584: a home read measured every started order again after MEASURE_TTL (about a second on a big record)
    and the page waited for it; now the last measured time is shown and one thread measures again."""
    from orch_factory import flow

    order, _ = started(ws, run)
    old = (time.monotonic() - pageapi.MEASURE_TTL - 1, 7)
    monkeypatch.setattr(pageapi, "_measured", {(str(w), order): old for w in (ws, ws.resolve())})
    measured, go = threading.Event(), threading.Event()

    def slow(root, d):
        go.wait(5)  # the answer must not wait for this
        d.update(used=9, measured=True)
        measured.set()

    monkeypatch.setattr(flow, "_measure", slow)
    by = {o["id"]: o for o in get(srv, "/api/home")[1]["orders"]}
    assert by[order]["budget"]["used"] == 7 and not measured.is_set()
    go.set()
    assert measured.wait(5)
    for _ in range(100):
        if 9 in [v[1] for v in pageapi._measured.values()]:
            break
        time.sleep(0.02)
    assert 9 in [v[1] for v in pageapi._measured.values()]


def test_needs_lists_a_draft_that_waits_for_you_by_the_page_rule(ws, run):
    """ORCH-479: Home and Review list (and count) a ready draft like the Factory page does: the same draftWaiting rule,
    one row per order and version, in the needs contract's shape."""
    import jsonschema
    from conftest import CONTRACTS

    schema = json.loads((CONTRACTS / "needs.schema.json").read_text())
    idea_box = run("idea", "Mine", "--file", "-", data=b"v1")["order"]
    assert len(run("needs")) == 1  # an agent filed v1 with `orch factory idea` and no run is on it: it waits
    _set_status(ws, idea_box, "active")
    (ws / "live-runs").write_text(idea_box)
    (ws / "live-state").write_text(json.dumps({idea_box: "working"}))
    assert run("needs") == []  # the agent writes: nothing waits
    (ws / "live-state").write_text(json.dumps({idea_box: "idle"}))
    rows = run("needs")
    jsonschema.validate(rows, schema, format_checker=jsonschema.FormatChecker())
    assert [(r["id"], r["kind"], r["ticket"], r["tone"], r["draft"]) for r in rows] == [
        (f"factory:draft:{idea_box}:v1", "factory:draft", idea_box, "needs-you", 1)
    ]
    assert rows[0]["title"] == "Mine" and "plan the run or ask for changes" in rows[0]["text"]
    run("draft", idea_box, "--file", "-", data=b"v2")
    assert run("needs")[0]["id"] == f"factory:draft:{idea_box}:v2"  # a new version is a new row
    _set_status(ws, idea_box, "done")
    assert run("needs") == []


# Report r-1119-2059 (ORCH-965): the proposal's Time + budget card showed "AI cost about $—", "Ready around —" and
# repeated your time from the summary line above it.


def test_proposal_time_and_budget_show_only_values_and_your_time_once():
    import shutil

    js = _page_js()
    body = js[js.index("  function proposal(order) {") : js.index("  // A task handed to another workspace")]
    assert "Your time" not in body and "'~' + duration(time.active_min)];" not in body
    # the builder words of the report are gone from the proposal; its top button says Run details (owner, ORCH-965 q1)
    for word in (
        "API target",
        "'ETA '",
        "Budget preset",
        "card('The line'",
        "Crew + what it needs",
        "Active time cap",
    ):
        assert word not in body, word
    assert "orderLink(order, 'Run details')" in body
    if not shutil.which("node"):
        return
    names = (
        "const text",
        "const capital",
        "function parseWhen",
        "function dayWord",
        "function hhmm",
        "function when(",
        "function whenRange",
        "function duration",
        "function timeBudget",
    )
    src = []
    for name in names:
        if name not in js:
            continue
        start = js.index(name)
        end = js.index("\n  }\n", start) + 4 if name.startswith("function") else js.index("\n", start)
        src.append(js[start:end])
    cases = (
        "[[{}, {}], [{active_min: 45}, {preset: 'small', active_min_cap: 60}],"
        " [{active_min: 90, owner_min: 5}, {api_usd_target: 12, preset: 'standard', active_min_cap: 120}]]"
    )
    out = subprocess.run(
        [
            "node",
            "-e",
            "\n".join(src) + f"\nconsole.log(JSON.stringify({cases}.map(([t, b]) => timeBudget(t, b))))",
        ],
        capture_output=True,
        encoding="utf-8",  # node writes UTF-8; Windows reads cp1252 by default
        check=True,
    ).stdout
    empty, no_cost, full = json.loads(out)
    assert empty == [["meta", "Time and budget are not planned yet."]]
    assert no_cost == [
        ["p", "~45 min active"],
        ["meta", "Budget · Small"],
        ["meta", "Time limit (active time): 1 h."],
    ]
    assert full == [
        ["p", "~1 h 30 min active · AI cost about $12"],
        ["meta", "Budget · Standard"],
        ["meta", "Time limit (active time): 2 h. AI cost is a target, not a limit."],
    ]
    assert "—" not in out and "Your time" not in out


def test_proposal_names_tools_and_putting_live_in_plain_words(srv):
    """Report r-1118-0907: the proposal said "Manager · claude" and "What Ship does"."""
    js = get(srv, "/web/factory.js")[1].decode()
    assert "What Ship does" not in js and "node('h3','What putting it live does')" in js
    assert "roleName(c.role) + ' · ' + toolName(c.agent)" in js
    assert "const toolName = agent => capital(text(agent));" in js  # "claude" shows as "Claude"


# ---- #956: about when the next pause needs you, from the plan and the measured time (no AI call) ----------------


def _at(monkeypatch, iso):
    from datetime import datetime

    monkeypatch.setattr(pageapi, "clock", lambda: datetime.fromisoformat(iso))


def test_next_pause_time_comes_from_the_plan_and_the_measured_pace(ws, run, srv, monkeypatch):
    monkeypatch.setattr(
        pageapi, "_watcher_on", lambda root: True
    )  # with the watcher off nothing moves: no time
    _at(monkeypatch, "2026-11-25T10:02:00+00:00")
    order, _ = started(ws, run)  # plan: 120 active min over 2 tasks, the first pause after build (1 task)
    assert _home_row(srv, order)["next_stop_at"] == "2026-11-25T11:05:00Z"  # 60 min, rounded up to 5 min
    assert get(srv, f"/api/order/{order}")[1]["next_stop_at"] == "2026-11-25T11:05:00Z"
    finish_crew(ws, run, order, "booking-form")
    q = ask_stop(ws, run, order, "build")
    assert _home_row(srv, order)["next_stop_at"] is None  # the pause is here: it waits for you, no estimate
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    from orch_factory import flow

    monkeypatch.setattr(flow, "_measure", lambda root, d: d.update(used=90, measured=True))
    monkeypatch.setattr(pageapi, "_measured", {})
    # one task done in 90 min against 60 planned: the last one is expected 1.5x slower too
    row = _home_row(srv, order)
    assert row["stage"] == "ship" and row["next_stop_at"] == "2026-11-25T11:35:00Z"


def test_no_next_pause_time_for_an_order_that_is_not_started(ws, run, srv):
    draft = run("idea", "Only an idea")["order"]
    assert _home_row(srv, draft)["next_stop_at"] is None


def test_next_pause_estimate_keeps_the_pace_in_bounds_and_waits_for_nothing_else():
    d = {
        "proposal": {"time": {"active_min": 100}, "budget": {"active_min_cap": 120}},
        "cap": 140,  # an accepted change added 20 min: 120 planned over 4 tasks, 30 each
        "tasks": {
            s: {"stage": st} for s, st in [("a", "build"), ("b", "build"), ("c", "check"), ("d", "ship")]
        },
        "crew": {"a": {"status": "done"}},
        "line": [
            {"stage": "build", "stop": False, "state": "doing"},
            {"stage": "check", "stop": True, "state": "todo"},
            {"stage": "ship", "stop": True, "state": "todo"},
        ],
        "used": 1,
        "open": None,
        "shipped": False,
    }
    from datetime import datetime

    now = datetime.fromisoformat("2026-11-25T10:00:00+00:00")
    import orch_factory.pageapi as pa

    old = pa.clock
    pa.clock = lambda: now
    try:
        assert pa._next_stop_at(d, None) == "2026-11-25T10:30:00Z"  # 2 tasks x 30 min x pace 0.5 (the floor)
        assert pa._next_stop_at({**d, "used": 1000}, None) == "2026-11-25T13:00:00Z"  # pace 3 at most
        assert pa._next_stop_at(d, {"kind": "starting"}) == "2026-11-25T10:30:00Z"
        for kind in ("you", "time", "ticket", "paused", "held", "watcher", "stuck", "idle"):
            assert pa._next_stop_at(d, {"kind": kind}) is None, kind
        assert pa._next_stop_at({**d, "open": {"n": 1}}, None) is None
        done = [{**x, "state": "done"} if x["stop"] else x for x in d["line"]]
        assert pa._next_stop_at({**d, "line": done}, None) is None  # no pause ahead
    finally:
        pa.clock = old


def test_the_page_says_when_the_next_pause_comes():
    js = _page_js()
    assert "const at = order.next_stop_at ? 'around ' + when(order.next_stop_at) : '';" in js
    assert "['Next pause: ' + stageLabel(stop), at, need].filter(Boolean).join(' · ')" in js
    assert "...(o.next_stop_at ? [meta('Next pause around ' + when(o.next_stop_at))] : [])" in js


# ---- #949: a taste item offers 2-3 looks as picture cards; the pick is the helper's plain question -----------------

LOOKS = [{"title": "Calm", "picture": "calm.png"}, {"title": "Bold", "picture": "bold.png"}]


def test_a_taste_item_carries_its_looks_and_their_pictures_are_served(ws, run, srv):
    order, _ = waiting_stop(ws, run, {"title": "Page colour", "tag": "taste", "looks": LOOKS})
    core(ws, "ask", order, "Which look for the page?", "--option", "Calm", "--option", "Bold")
    o = get(srv, f"/api/order/{order}")[1]
    assert o["stops"][0]["data"]["items"][0]["looks"] == LOOKS
    assert [x["options"] for x in o["questions"]] == [["Calm", "Bold"]]
    put_file(ws, f"stops/{order}/calm.png")
    code, body, r = get(srv, f"/api/order/{order}/file/calm.png")
    assert code == 200 and body == PNG and r.getheader("Content-Type") == "image/png"


@pytest.mark.parametrize(
    ("item", "words"),
    [
        ({"title": "Typo", "tag": "routine", "looks": LOOKS}, "only a taste item may"),
        ({"title": "Colour", "tag": "taste", "looks": [LOOKS[0], LOOKS[0]]}, "need different titles"),
        (
            {
                "title": "Colour",
                "tag": "taste",
                "looks": [LOOKS[0], {"title": "B", "picture": "b" * 81 + ".png"}],
            },
            "at most 80",
        ),
    ],
)
def test_looks_are_refused_off_taste_items_twice_named_or_too_long(ws, run, item, words):
    order, _ = started(ws, run)
    finish_crew(ws, run, order, "booking-form")
    data = {"schema": "orch.factory.proposal/1", "kind": "stop", "stage": "build", "items": [item]}
    assert words in run("stop", order, "--file", "-", data=json.dumps(data).encode(), code=2)["error"]


@pytest.mark.parametrize(
    "name",
    [
        "look-cards-dom.test.mjs",
        "draft-actions-dom.test.mjs",
        "order-page-dom.test.mjs",
        "start-helper-dom.test.mjs",
    ],
)
def test_the_page_on_a_tiny_dom(name):
    import shutil
    from pathlib import Path

    if not shutil.which("node"):
        pytest.skip("node is not installed")
    test = Path(__file__).with_name(name)
    out = subprocess.run(["node", "--test", str(test)], check=False, capture_output=True, encoding="utf-8")
    assert out.returncode == 0, out.stdout + out.stderr


def test_warm_builds_the_home_answer_once_as_the_page_starts(ws, monkeypatch):
    """ORCH-3584: the first open finds a good answer, never the first build (the stale banner)."""
    calls = []
    monkeypatch.setattr(
        server.pageapi, "home", lambda root: calls.append(root) or {"orders": [], "warm": True}
    )
    s = server.make_server(ws, budget=0.2)
    server.serve_in_thread(s)
    try:
        server.warm(s, ws)
        for _ in range(50):
            if s.answers.last.get("home"):
                break
            time.sleep(0.02)
        assert calls == [ws.resolve()] and s.answers.last["home"]["warm"] is True
    finally:
        s.shutdown()
        s.server_close()


def test_an_idea_while_the_helper_is_signed_out_says_so_and_starts_no_run(ws, srv):
    """ORCH-4755: Factory said "Your helper is writing the first draft" with no helper signed in; the run failed about
    three minutes later. Now nothing starts, the ticket waits for the sign-in, and every line says that."""
    (ws / "signed-out").write_text("1")
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "orch_factory",
            "act",
            "idea",
            "--by",
            "human:alex",
            "--json",
            "--",
            "Hours page",
        ],
        cwd=ws,
        capture_output=True,
        check=False,
        env=os.environ,
        timeout=30,
    )
    got = json.loads(r.stdout)
    assert got["started"] is False and "not signed in yet" in got["text"] and "is writing" not in got["text"]
    assert not (ws / "runs.jsonl").exists()
    row = _home_row(srv, got["order"])
    assert row["signin"] is True and row["working"] is False
    assert get(srv, f"/api/order/{got['order']}")[1]["signin"] is True
    _set_status(ws, got["order"], "active")  # signed in: core started the helper
    assert _home_row(srv, got["order"])["signin"] is False
    js = _page_js()
    assert "if (!o.signin) return meta(" in js and "'Your helper is not signed in yet. It writes" in js


def test_the_activity_lists_start_answers_changes_and_the_end(ws, run, srv):
    """ORCH-6729: it said "No activity recorded." from Start to Shipped."""
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    finish_crew(ws, run, order, "release")
    core(ws, "answer", order, ask_stop(ws, run, order, "ship"), "Ship it", "--by", "human:anna")
    run("next", order)
    core(ws, "ticket", "summary", order, "The booking page is live.")
    run("ship", order)
    lines = get(srv, f"/api/order/{order}")[1]["activity"]
    texts = [x["text"] for x in lines if not x["text"].startswith("Factory")]
    assert texts[0] == "Run started" and texts[-1] == "Shipped"
    assert texts[-2] == "Put it live: Ship it" and texts[1].endswith(": Continue")
    assert [x["at"][:19] for x in lines] == sorted(x["at"][:19] for x in lines)


def test_a_held_start_shows_no_command_that_does_not_exist():
    why = (
        "No helper started: your helper works on this ticket in its own session (last write 15:33, 5 min ago). "
        "Tell that session, or start a helper anyway: orch run start STU-9 --take-over"
    )
    said = pageapi._held_words(why)
    assert "orch run" not in said and said.endswith("Tell that session, or take over on its ticket.")

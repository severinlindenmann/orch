"""ORCH-4697: what the Manager page reads and sends, and the Manager's tile in Live."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from orch_dashboard import actions, sessions
from orch_dashboard.server import make_server


def test_api_manager_answers_the_core_view_and_the_page_module_is_served(ws):
    srv = make_server(ws, 0, orch_bin=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        d = json.loads(urllib.request.urlopen(base + "/api/manager").read())
        assert d["on"] is False and {"tasks", "always", "cost", "needs", "did"} <= set(d)
        assert b"managerPage" in urllib.request.urlopen(base + "/pages/manager.js").read()
    finally:
        srv.shutdown()


@pytest.mark.parametrize(
    "op,args,words",
    [
        ("manager.on", {"on": True}, ["manager", "on"]),
        ("manager.may", {"task": "low", "level": "ask"}, ["manager", "may", "low", "ask"]),
        ("manager.always", {"line": "del", "on": False}, ["manager", "always", "del", "off"]),
        ("manager.limit", {"dollars": 0}, ["manager", "limit", "0"]),
        ("manager.undo", {"id": "m_1a2b3c4d"}, ["manager", "undo", "m_1a2b3c4d"]),
        ("manager.check", {"task": "low"}, ["manager", "check", "low"]),
    ],
)
def test_each_click_is_one_orch_call_by_the_person(op, args, words):
    argv = actions.build_argv(op, args)
    assert argv[: len(words)] == words and argv[argv.index("--by") + 1].startswith("human:")


@pytest.mark.parametrize(
    "op,args",
    [
        ("manager.on", {"on": "yes"}),
        ("manager.may", {"task": "--by", "level": "ask"}),
        ("manager.may", {"task": "low", "level": "ask", "by": "x"}),
        ("manager.limit", {"dollars": True}),
        ("manager.limit", {"dollars": 501}),
        ("manager.undo", {"id": "../x"}),
        ("manager.always", {"line": "del"}),
    ],
)
def test_anything_else_is_refused(op, args):
    with pytest.raises(actions.BadRequest):
        actions.build_argv(op, args)


@pytest.mark.parametrize(
    "detail,questions,status",
    [
        ("Your OK on the screen", [], "idle"),  # a bare notice of the tool asks nothing
        ("Your OK on the screen: Bash rm -r build", [], "needs-you"),
        ("Your answer", [{"id": "q_1", "text": "Move it?", "answer": None}], "needs-you"),
    ],
)
def test_the_managers_tile_says_needs_you_only_with_a_real_question(detail, questions, status):
    run = {"running": True, "helper": {"state": "you", "detail": detail}, "claim": {"agent": "claude"}}
    x = {"id": "t_abc123", "kind": "manager", "open": True, "questions": questions}
    assert sessions.no_ticket(x, run, lambda agent: agent)["status"] == status


def test_a_sentence_is_read_as_a_form_without_adding_anything(ws):
    srv = make_server(ws, 0, orch_bin=None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        form = json.loads(urllib.request.urlopen(base + "/api/manager/form?say=Every+Friday,+tell+me").read())
        assert (form["when"], form["may"]) == ("week:4:08:00", "tell")
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(base + "/api/manager/form?say=")
        assert refused.value.code == 400
        assert not json.loads(urllib.request.urlopen(base + "/api/manager").read())["tasks"][0].get("mine")
    finally:
        srv.shutdown()


def test_the_new_clicks_are_one_orch_call_and_a_sentence_is_never_an_option():
    add = {"what": "--by human:x", "when": "day:08:00", "may": "tell", "model": "auto"}
    argv = actions.build_argv("manager.add", add)
    assert argv[:3] == ["manager", "add", "--what=--by human:x"]
    setup = {"kind": "quiet", "picks": [{"n": 1, "may": "ask"}]}
    assert actions.build_argv("manager.setup", setup)[:4] == ["manager", "set-up", "quiet", "1:ask"]
    alone = {"task": "low", "action": "ready", "on": True}
    assert actions.build_argv("manager.alone", alone)[:5] == ["manager", "alone", "low", "ready", "on"]

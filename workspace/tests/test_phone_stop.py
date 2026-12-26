"""Stop a working helper from the phone (ORCH-5928, message-standard.md §5.7 `stop_ticket`): the phone names
the run it sees, the workspace stops exactly that one for a person who may start work here, never asks, and
tells the phones. A Stop that waited while the computer was off never stops later work."""

import json
import subprocess
import sys

import pytest
from fakes import WS
from test_phone_proposal import PHONE
from test_phone_proposal import conn as phone_conn  # noqa: F401
from test_relay_commands import _pull, _rec, _valid, _values, command, conn  # noqa: F401

from orch import chatstate, commands, onesend, people, phone_view, relay, runs, runs_live, tickets

REAL_CHECK = relay.from_device


@pytest.fixture
def helper(proj, new_ticket):
    """A helper at work on a ticket: a real process under a real claim."""
    tid, procs = new_ticket("Rename the product photos"), []

    def begin():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        procs.append(p)
        return p, runs.claim(proj, tid, "agent:claude", "claude", "external", pid=p.pid)["run"]

    yield tid, begin
    for p in procs:
        p.kill()
        p.wait()


@pytest.fixture
def ready(proj, conn):  # noqa: F811
    onesend.note_serves(proj, {"serves": ["fanout", "stop_ticket"]})
    chatstate._save(proj, {"caps_said": [WS, *chatstate.reads(proj)["actions"]]})
    return conn


@pytest.fixture(autouse=True)
def device(monkeypatch):
    """These phones wrote with their own key; the cases `no key` and `workspace` run the real check."""
    monkeypatch.setattr(relay, "from_device", lambda root, m: True)


def stop(mid, tid, run, frm=PHONE, chat=None):
    m = command(
        mid, frm, "stop_ticket", chat or chatstate.chat_id(WS, tid), ticket={"id": tid, "owner": WS}, run=run
    )
    del m["command"]["limits"]
    m["command"].update(title="Stop the helper", task="")
    m["command"]["params_sha256"] = commands.params_sha(m)
    _valid({k: v for k, v in m.items() if k != "via"})
    return m


def test_stop_ends_the_run_the_phone_saw_and_says_so(proj, ready, helper):
    tid, begin = helper
    p, run = begin()
    m = stop("m_stop00000000001a", tid, run)
    _pull(proj, ready, m)
    p.wait(timeout=10)
    assert runs.read(proj, tid) is None
    assert _rec(proj, m)["state"] == "finished"
    commands.sync(proj)
    assert _values(ready, m) == ["allowed", "started", "finished"]
    assert runs_live.person_stopped(proj, tid)  # nothing starts it again by itself
    assert not tickets._open_questions(tickets.load(proj, tid))  # it never asks


def test_a_slow_relay_never_holds_the_stop_back(proj, ready, helper, monkeypatch):
    tid, begin = helper
    _, run = begin()
    at_work = []
    monkeypatch.setattr(commands, "sync", lambda root, **k: at_work.append(runs.read(root, tid) is not None))
    m = stop("m_stop00000000001b", tid, run)
    assert commands.stop_run(proj, m).startswith("stopped")
    assert _rec(proj, m)["state"] == "finished"
    assert True not in at_work  # the phones hear of it once the helper has ended


def test_two_readers_of_one_stop_write_one_line(proj, ready, helper, monkeypatch):
    tid, begin = helper
    _, run = begin()
    m, real = stop("m_stop00000000001d", tid, run), runs_live.stop

    def second_reader_first(root, t, **k):
        monkeypatch.setattr(runs_live, "stop", real)
        commands.stop_run(root, m)
        return True  # this reader ended the same run at the same moment

    monkeypatch.setattr(runs_live, "stop", second_reader_first)
    commands.stop_run(proj, m)
    assert (
        sum("Stopped the helper from the phone" in json.dumps(h) for h in tickets.load(proj, tid)["history"])
        == 1
    )


def test_a_stop_for_an_earlier_run_stops_nothing(proj, ready, helper):
    tid, begin = helper
    p, run = begin()
    m = stop("m_stop00000000002a", tid, "r_earlier1")
    _pull(proj, ready, m)
    assert p.poll() is None and runs.read(proj, tid)["run"] == run
    assert _rec(proj, m)["state"] == "expired"
    assert "already" in _rec(proj, m)["reason"]


def test_the_same_stop_twice_leaves_the_next_run_alone(proj, ready, helper):
    tid, begin = helper
    _, run = begin()
    m = stop("m_stop00000000003a", tid, run)
    _pull(proj, ready, m)
    p2, run2 = begin()
    commands.stop_run(proj, m)
    assert p2.poll() is None and runs.read(proj, tid)["run"] == run2


@pytest.mark.parametrize("why", ["person", "chat", "sha", "no key", "workspace"])
def test_stops_that_do_not_count(proj, ready, helper, monkeypatch, why):
    tid, begin = helper
    p, run = begin()
    m = stop("m_stop00000000004a", tid, run, chat="c_00000000000000bb" if why == "chat" else None)
    if why == "person":

        def refuse(root, phone, action, paired=True):
            if action != "start":
                return None
            raise people.PhoneRefused("Nina may not start work here")

        monkeypatch.setattr(people, "who_sent", refuse)
    elif why == "sha":
        m["command"]["run"], m["command"]["params_sha256"] = run, "0" * 64
    elif why in ("no key", "workspace"):
        monkeypatch.setattr(relay, "from_device", REAL_CHECK)
        m["from"] = "ws_mgmtwks001" if why == "workspace" else PHONE
    _pull(proj, ready, m)
    assert p.poll() is None and runs.read(proj, tid)["run"] == run
    rec = _rec(proj, m)
    if why == "person":
        assert rec["state"] == "refused" and "may not start" in rec["reason"]
    elif why == "chat":
        assert rec["state"] == "expired"
    else:
        assert rec is None


def test_a_stop_is_done_in_the_call_that_waits_for_the_relay(proj, ready, helper):
    tid, begin = helper
    p, run = begin()
    m = stop("m_stop00000000005a", tid, run)
    ready.inbox += [m]
    relay.since(proj, 0)
    p.wait(timeout=10)
    assert m["id"] in relay.seen(proj)
    assert _values(ready, m)[-1] == "finished"  # told at once, not with the next pass


def test_a_helper_that_cannot_be_stopped_is_said(proj, ready, helper, monkeypatch):
    tid, begin = helper
    _, run = begin()
    monkeypatch.setattr(runs, "kill_tree", lambda pid: False)
    m = stop("m_stop00000000006a", tid, run)
    _pull(proj, ready, m)
    assert _rec(proj, m)["state"] == "failed" and _rec(proj, m)["reason"]


def test_the_ticket_page_names_the_run_and_the_task(proj, ready, helper, run):
    tid, begin = helper
    assert "run" not in phone_view.view_for(proj, tid)
    run("check", "add", tid, "Rename photos")
    run("check", "start", tid, "c1")
    _, rid = begin()
    for view in (phone_view.view_for(proj, tid), phone_view.light_view(proj, tickets.load(proj, tid))):
        assert view["run"]["id"] == rid and view["run"]["doing"] == "Rename photos"
        assert view["run"]["since"].endswith("Z")


@pytest.mark.parametrize("missing", ["relay", "said"])
def test_an_older_relay_gets_no_run(proj, ready, helper, missing):
    tid, begin = helper
    begin()
    if missing == "relay":
        onesend.note_serves(proj, {"serves": ["fanout"]})
    else:
        chatstate._save(proj, {})
    assert "run" not in phone_view.view_for(proj, tid)
    assert "run" not in phone_view.light_view(proj, tickets.load(proj, tid))


def test_the_workspace_lists_stop_only_to_a_relay_that_knows_it(proj, conn, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr(relay, "whoami", lambda root: {"msg": {"versions": [1], "actions": []}})
    monkeypatch.setattr(
        relay, "_api", lambda root, verb, path, body=None, **k: said.append(json.loads(json.dumps(body)))
    )
    st = {}
    chatstate._declare(proj, st, 1000.0)
    assert "stop_ticket" not in said[-1]["msg"]["actions"]
    onesend.note_serves(proj, {"serves": ["fanout", "stop_ticket"]})
    chatstate._declare(proj, st, 1010.0)  # right after the relay's update, not six hours later
    assert "stop_ticket" in said[-1]["msg"]["actions"] and len(said) == 2
    chatstate._declare(proj, st, 1020.0)
    assert len(said) == 2

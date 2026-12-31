"""ORCH-3976: several plain terminals and empty helpers without a ticket (numbered), each on the tool, model
and permission picked, and binding one to a ticket by a click (`orch session bind`) or from inside it
(`orch ticket new --bind`)."""

import json
import os
import threading

import pytest

from orch import adapters, runs, runs_live, sessionmode, sessions, tickets
from orch.errors import Refused


@pytest.fixture
def fake_start(monkeypatch):
    """Helpers start without a real tool: a start writes a live claim held by this test's own process (alive),
    a stop drops it. Plain terminals run no shell."""
    started: list[tuple[str, dict]] = []
    shells: set[str] = set()
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: tid in shells)
    monkeypatch.setattr(sessions, "start_shell", lambda root, tid: shells.add(tid) is None)
    monkeypatch.setattr(
        sessions, "stop_shell", lambda root, tid: tid in shells and shells.discard(tid) is None
    )

    def start(root, tid, by, fresh=False, mode=None, agent=None, **kw):
        started.append((tid, {"agent": agent, "mode": mode}))
        rec = runs.claim(root, tid, by, agent or "claude", "live", pid=os.getpid())
        runs.set_process_fields(root, tid, rec["run"], session="11111111-2222-3333-4444-555555555555")
        return {"run": rec["run"], "notes": []}

    def stop(root, tid, hold=False, **kw):
        rec = runs.read(root, tid)
        if rec:
            runs.release(root, tid, rec["run"])
        return True

    monkeypatch.setattr(runs, "start", start)
    monkeypatch.setattr(runs_live, "stop", stop)
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid: 0)
    return started


def _work(proj, title="Fix the export"):
    return tickets.create(proj, title, "human:t")


# ---------------------------------------------------------------- several plain terminals


def test_new_terminal_goes_to_the_open_one_and_another_opens_the_next_number(proj, fake_start):
    one = sessions.new(proj, "terminal", "human:t")
    assert one["started"] and one["number"] == 1 and one["title"] == "Plain terminal"
    again = sessions.new(proj, "terminal", "human:t")
    assert again["started"] is False and again["id"] == one["id"]  # unchanged: goes to the open one
    two = sessions.new(proj, "terminal", "human:t", another=True)
    three = sessions.new(proj, "terminal", "human:t", another=True)
    assert (two["number"], two["title"], two["started"]) == (2, "Plain terminal 2", True)
    assert three["number"] == 3 and len({one["id"], two["id"], three["id"]}) == 3
    assert [r["title"] for r in sessions.listing(proj) if r["kind"] == "terminal"] == [
        "Plain terminal",
        "Plain terminal 2",
        "Plain terminal 3",
    ]
    # ending number 2 frees it: the next one reuses its hidden ticket, number 3 stays open
    sessions.close(proj, "terminal", "human:t", 2)
    assert sessions.one(proj, "terminal", 2)["open"] is False and sessions.one(proj, "terminal", 3)["open"]
    again2 = sessions.new(proj, "terminal", "human:t", another=True)
    assert again2["number"] == 2 and again2["id"] == two["id"] and again2["open"]
    # a number by name
    five = sessions.new(proj, "terminal", "human:t", number=5)
    assert five["title"] == "Plain terminal 5" and tickets.load(proj, five["id"])["number"] == 5


def test_old_workspaces_terminal_without_a_number_is_number_one(proj, fake_start):
    tid = tickets.ensure_session(proj, "terminal", "human:t")
    assert "number" not in tickets.load(proj, tid)
    assert tickets.session_id(proj, "terminal", 1) == tid
    assert sessions.new(proj, "terminal", "human:t")["id"] == tid


def test_another_refuses_past_the_cap_and_numbers_are_checked(proj, fake_start):
    for _ in range(tickets.SESSION_MAX):
        sessions.new(proj, "terminal", "human:t", another=True)
    with pytest.raises(Refused, match="are open"):
        sessions.new(proj, "terminal", "human:t", another=True)
    for bad in (0, tickets.SESSION_MAX + 1):
        with pytest.raises(Refused, match="numbered 1 to"):
            sessions.new(proj, "terminal", "human:t", number=bad)
    with pytest.raises(Refused, match="only one Chat helper"):
        sessions.new(proj, "chat", "human:t", number=2)
    with pytest.raises(Refused, match="only one Manager"):
        sessions.new(proj, "manager", "human:t", another=True)
    with pytest.raises(Refused, match="not both"):
        sessions.new(proj, "terminal", "human:t", number=2, another=True)


def test_two_news_at_once_get_two_numbers(proj, fake_start):
    out: list[dict] = []
    errs: list[BaseException] = []

    def go():
        try:
            out.append(sessions.new(proj, "terminal", "human:t", another=True))
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=go) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errs
    assert sorted(d["number"] for d in out) == [1, 2, 3]


def test_cli_terminal_numbers(proj, fake_start, run):
    run("session", "new", "terminal")
    code, out, _ = run("session", "new", "terminal", "--another")
    assert code == 0 and "Plain terminal 2" in out
    code, out, _ = run("session", "list", "--json")
    rows = json.loads(out)["sessions"]
    assert [(r["kind"], r["number"], r["open"]) for r in rows] == [
        ("terminal", 1, True),
        ("terminal", 2, True),
    ]
    code, out, _ = run("session", "end", "terminal", "2")
    assert code == 0 and "Ended the Plain terminal 2" in out
    hidden = rows[0]["id"]
    code, out, _ = run("session", "end", hidden)  # by its id, as the dashboard names it
    assert code == 0 and "Ended the Plain terminal." in out
    code, out, err = run("session", "end", "t_nosuch1")
    assert code == 2


# ---------------------------------------------------------------- several agent sessions


def test_several_empty_helpers_each_on_its_own_tool_model_and_permission(proj, fake_start, monkeypatch):
    monkeypatch.setattr(
        adapters, "load", lambda name, root=None: {"name": name, "label": name, "capabilities": {}}
    )
    monkeypatch.setattr(sessionmode, "resolve", lambda root, kind, mode, person: mode)
    a = sessions.new(proj, "empty", "human:t", model="opus", agent="claude", mode="edits")
    b = sessions.new(proj, "empty", "human:t", another=True, model="haiku", agent="codex", mode="ask")
    assert (a["number"], b["number"]) == (1, 2) and a["id"] != b["id"]
    assert [x[1]["agent"] for x in fake_start] == ["claude", "codex"]
    assert all(x[1]["mode"] == "live" for x in fake_start)
    assert tickets.load(proj, a["id"])["model"]["name"] == "opus"
    assert tickets.load(proj, b["id"])["model"]["name"] == "haiku"
    assert b["title"] == "Empty helper 2" and b["agent"] == "codex" and b["model"] == "haiku"
    assert "opening_at" not in tickets.load(proj, b["id"])  # the hold ends once it started
    rows = [r for r in sessions.listing(proj) if r["kind"] == "empty"]
    assert [(r["number"], r["open"], r["agent"]) for r in rows] == [(1, True, "claude"), (2, True, "codex")]
    # a third goes to the lowest free number after one ends
    sessions.close(proj, "empty", "human:t", 1)
    c = sessions.new(proj, "empty", "human:t", another=True)
    assert c["number"] == 1 and c["id"] == a["id"]


def test_orch_stop_finds_every_empty_helper(proj, fake_start, monkeypatch):
    sessions.new(proj, "empty", "human:t")
    sessions.new(proj, "empty", "human:t", another=True)
    ids = {t["id"] for t in tickets.sessions_of(proj, "empty")}
    seen = []
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: "/bin/true")
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: seen.append(tid) or False)
    runs_live.stop_hidden(proj)
    assert ids <= set(seen)


# ---------------------------------------------------------------- binding


def test_bind_an_empty_helper_by_a_click_takes_the_claim_and_tells_the_helper(proj, fake_start):
    s = sessions.new(proj, "empty", "human:t", another=True)
    work = _work(proj)
    d = sessions.bind(proj, "empty", s["number"], work["key"], "human:t")
    assert d["changed"] and d["bound"]["id"] == work["id"] and d["bound"]["key"] == work["key"]
    claim = runs.read(proj, work["id"])
    assert claim["via_session"] == s["id"] and claim["pid"] == os.getpid() and claim["hand"] is True
    assert runs.state(claim) == "alive"
    t = tickets.load(proj, work["id"])
    assert t["status"] == "active"  # Working: a helper works on it now
    assert any("bound to this ticket" in h["text"] for h in t["history"])
    assert any(x.get("id") == "11111111-2222-3333-4444-555555555555" for x in t.get("sessions") or [])
    told = runs.undelivered(proj, s["id"])
    assert told and work["key"] in told[-1]["text"] and "orch check add" in told[-1]["text"]
    assert sessions.one(proj, "empty", s["number"])["bound"]["id"] == work["id"]
    # the same again changes nothing
    assert sessions.bind(proj, "empty", s["number"], work["id"], "human:t")["changed"] is False


def test_a_bound_ticket_gets_no_second_helper(proj, fake_start):
    sessions.new(proj, "empty", "human:t")
    work = _work(proj)
    sessions.bind(proj, "empty", 1, work["id"], "human:t")
    with pytest.raises(runs.Busy):
        runs.claim(proj, work["id"], "agent:dispatcher", "claude", "live")


def test_bind_refuses_a_busy_finished_hidden_ticket_or_a_closed_session(proj, fake_start):
    work = _work(proj)
    with pytest.raises(Refused, match="not open"):
        sessions.bind(proj, "empty", 1, work["id"], "human:t")
    sessions.new(proj, "empty", "human:t")
    busy = _work(proj, "Busy one")
    runs.claim(proj, busy["id"], "agent:x", "claude", "live", pid=os.getpid())
    with pytest.raises(Refused, match="works on .* already"):
        sessions.bind(proj, "empty", 1, busy["id"], "human:t")
    done = _work(proj, "Done one")
    tickets.set_status(proj, done["id"], "dropped", "human:t")
    with pytest.raises(Refused, match="is finished"):
        sessions.bind(proj, "empty", 1, done["id"], "human:t")
    other = tickets.ensure_session(proj, "terminal", "human:t")
    with pytest.raises(Refused, match="only be bound to a ticket"):
        sessions.bind(proj, "empty", 1, other, "human:t")
    with pytest.raises(Refused, match="not bound to a ticket"):
        sessions.bind(proj, "chat", None, work["id"], "human:t")


def test_rebind_lets_go_of_the_first_ticket_and_end_lets_go_of_all(proj, fake_start):
    s = sessions.new(proj, "empty", "human:t")
    a, b = _work(proj, "A"), _work(proj, "B")
    sessions.bind(proj, "empty", 1, a["id"], "human:t")
    sessions.bind(proj, "empty", 1, b["id"], "human:t")
    assert runs.read(proj, a["id"]) is None
    assert runs.read(proj, b["id"])["via_session"] == s["id"]
    sessions.close(proj, "empty", "human:t", 1)
    assert runs.read(proj, b["id"]) is None and "bound_to" not in tickets.load(proj, s["id"])


def test_a_dead_session_is_bound_to_nothing(proj, fake_start, monkeypatch):
    s = sessions.new(proj, "empty", "human:t")
    work = _work(proj)
    sessions.bind(proj, "empty", 1, work["id"], "human:t")
    monkeypatch.setattr(runs, "state", lambda rec, at=None: "dead")
    assert sessions.bound(proj, s["id"]) is None


def test_a_restart_keeps_the_binding_with_the_new_process(proj, fake_start, monkeypatch):
    """A new permission mode restarts the helper (same conversation): it holds the ticket again."""
    monkeypatch.setattr(sessionmode, "resolve", lambda root, kind, mode, person: mode)
    monkeypatch.setattr(sessionmode, "tool_mode", lambda name, mode, root=None: mode)
    s = sessions.new(proj, "empty", "human:t")
    work = _work(proj)
    sessions.bind(proj, "empty", 1, work["id"], "human:t")
    first = runs.read(proj, work["id"])["run"]
    runs.set_process_fields(proj, work["id"], first, pid=2**22 + 12345)  # the old process is gone
    assert sessions.bound(proj, s["id"]) is None
    d = sessions.new(proj, "empty", "human:t", mode="full")
    assert d["started"] and len(fake_start) == 2
    rec = runs.read(proj, work["id"])
    assert rec["via_session"] == s["id"] and rec["run"] != first
    assert sessions.bound(proj, s["id"])["id"] == work["id"]


def test_terminal_binding_is_a_link_only(proj, fake_start):
    s = sessions.new(proj, "terminal", "human:t", another=True)
    work = _work(proj)
    d = sessions.bind(proj, "terminal", s["number"], work["id"], "human:t")
    assert d["bound"]["id"] == work["id"] and runs.read(proj, work["id"]) is None
    sessions.close(proj, "terminal", "human:t", s["number"])
    assert sessions.bound(proj, s["id"]) is None
    again = sessions.new(proj, "terminal", "human:t", number=s["number"])
    assert again["bound"] is None  # opened again: without a ticket


def test_cli_bind_by_kind_and_number_and_unbind(proj, fake_start, run):
    run("session", "new", "empty")
    run("session", "new", "empty", "--another")
    work = _work(proj)
    code, out, _ = run("session", "bind", work["key"], "--session", "empty", "2")
    assert code == 0 and f"Empty helper 2 is bound to {work['key']}" in out
    code, out, _ = run("session", "list")
    assert "Empty helper 2: open" in out and f"bound to {work['key']}" in out
    code, out, _ = run("session", "unbind", "empty", "2")
    assert code == 0 and "no longer bound" in out and runs.read(proj, work["id"]) is None
    code, out, err = run("session", "bind", work["key"])  # not inside a session: say which
    assert code == 2 and "Say which session" in (out + err)


def test_inside_the_session_ticket_new_bind_binds_that_session(proj, fake_start, run, monkeypatch):
    s = sessions.new(proj, "empty", "human:t", another=True)
    monkeypatch.setenv("ORCH_TICKET", s["id"])
    code, out, _ = run("ticket", "new", "Make a report", "--bind", "--json")
    assert code == 0
    t = json.loads(out)
    assert t["bound_session"] == s["id"]
    assert runs.read(proj, t["id"])["via_session"] == s["id"]
    # and orch session bind with no session names this one
    other = _work(proj, "Other")
    code, out, _ = run("session", "bind", other["key"])
    assert code == 0 and runs.read(proj, other["id"])["via_session"] == s["id"]


def test_ticket_new_bind_outside_a_session_is_refused_before_anything_is_made(proj, run, monkeypatch):
    monkeypatch.delenv("ORCH_TICKET", raising=False)
    before = len(tickets.list_all(proj))
    code, out, err = run("ticket", "new", "Nope", "--bind")
    assert code == 2 and "inside an empty helper" in (out + err)
    assert len(tickets.list_all(proj)) == before


def test_the_empty_helper_is_told_how_to_bind():
    text = sessions.empty_prompt({"id": "t_abc123"})
    assert "orch ticket new" in text and "--bind" in text and "orch session bind" in text


def test_a_refused_permission_mode_holds_no_number(proj, fake_start, monkeypatch):
    def refuse(root, kind, mode, person):
        raise Refused("not allowed here")

    monkeypatch.setattr(sessionmode, "resolve", refuse)
    with pytest.raises(Refused, match="not allowed"):
        sessions.new(proj, "empty", "human:t", another=True, mode="full")
    assert sessions.free_number(proj, "empty") == 1 and fake_start == []


def test_a_restart_that_finds_the_ticket_taken_starts_without_it(proj, fake_start, monkeypatch):
    monkeypatch.setattr(sessionmode, "resolve", lambda root, kind, mode, person: mode)
    monkeypatch.setattr(sessionmode, "tool_mode", lambda name, mode, root=None: mode)
    s = sessions.new(proj, "empty", "human:t")
    work = _work(proj)
    sessions.bind(proj, "empty", 1, work["id"], "human:t")
    runs.release(proj, work["id"], runs.read(proj, work["id"])["run"])
    runs.claim(proj, work["id"], "agent:other", "claude", "live", pid=os.getpid())  # another helper took it
    d = sessions.new(proj, "empty", "human:t", mode="full")
    assert any("without a ticket" in n for n in d["notes"])
    assert "bound_to" not in tickets.load(proj, s["id"]) and d["bound"] is None


# ------------------------------------------------- ORCH-5536: number 2 is named, never number 1


def test_a_new_mode_by_its_id_restarts_only_that_empty_helper(proj, fake_start):
    one = sessions.new(proj, "empty", "human:t")
    two = sessions.new(proj, "empty", "human:t", another=True)
    run_one = runs.read(proj, one["id"])["run"]
    kind, number = sessions.find(proj, two["id"])  # what `orch session new <id> --permission-mode` names
    assert (kind, number) == ("empty", 2)
    d = sessions.new(proj, kind, "human:t", mode="ask", person=True, number=number)
    assert d["id"] == two["id"] and d["started"] and d["number"] == 2
    assert runs.read(proj, one["id"])["run"] == run_one  # number 1 was left alone
    assert [tid for tid, _ in fake_start] == [one["id"], two["id"], two["id"]]


def test_the_next_step_names_the_number(proj, run, fake_start, monkeypatch):
    work = _work(proj)
    tickets.ensure_session(proj, "empty", "human:t", 2)
    with pytest.raises(Refused, match=r"Open it first: orch session new empty 2$"):
        sessions.bind(proj, "empty", 2, work, "human:t")
    with pytest.raises(Refused, match=r"Open it first: orch session new empty$"):
        sessions.bind(proj, "empty", None, work, "human:t")
    with pytest.raises(Refused, match=r"orch session end terminal 2$"):
        sessions.interrupt(proj, "terminal", 2)
    with pytest.raises(Refused, match=r"orch session end terminal$"):
        sessions.interrupt(proj, "terminal")
    code, out, err = run("session", "stop", "empty", "2")
    assert code == 2 and "Open it: orch session new empty 2" in (out + err)
    code, out, err = run("session", "stop", "empty")
    assert code == 2 and (out + err).rstrip().splitlines()[0].endswith("Open it: orch session new empty")
    # the Next line after end and stop
    run("session", "new", "empty")
    run("session", "new", "empty", "--another")
    monkeypatch.setattr(runs_live, "interrupt", lambda root, tid: True)
    code, out, err = run("session", "stop", "empty", "2")
    assert code == 2 and "Open it: orch session new empty 2" in (out + err)  # its terminal is gone: no "stopped"
    two = tickets.session_id(proj, "empty", 2)
    rec = runs.read(proj, two)
    rec["live"] = {"state": "idle", "since": tickets.now()}  # the tool is up, in a terminal of its own
    runs._write(proj, rec)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: tid == two)
    code, out, err = run("session", "stop", "empty", "2")
    assert code == 0 and "orch session end empty 2" in (out + err)
    code, out, err = run("session", "end", "empty", "2")
    assert code == 0 and "start it again any time: orch session new empty 2" in (out + err)
    code, out, err = run("session", "end", "empty")
    assert code == 0 and (out + err).rstrip().endswith("start it again any time: orch session new empty")

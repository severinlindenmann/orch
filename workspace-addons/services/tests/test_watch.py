"""Health check, failing and the one question (`orch services check`), with the fake driver, a fake clock and a fake
orch CLI (no sleeping, no real ticket)."""

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import jrun

from orch_services import watch
from orch_services.watch import _lsof as REAL_LSOF
from orch_services.watch import listeners as REAL_LISTENERS  # the autouse fixture replaces it in every test

T0 = 1_800_000_000.0


@pytest.fixture
def clock(monkeypatch):
    from orch_services import watch

    now = {"t": T0}
    monkeypatch.setattr(watch, "clock", lambda: now["t"])
    return now


@pytest.fixture
def orch(ws, tmp_path, monkeypatch):
    """The fake orch CLI; DM1-12 is the ticket that made the service."""
    script = tmp_path / "orch"
    script.write_text(f"#!{sys.executable}\n" + Path(__file__).with_name("fake_orch.py").read_text())
    script.chmod(0o755)
    monkeypatch.setenv("ORCH_BIN", str(script))
    folder = ws / "fake-tickets"
    folder.mkdir()
    (folder / "t_abc123.json").write_text(
        json.dumps({"id": "t_abc123", "key": "DM1-12", "title": "Budget", "questions": [], "history": []})
    )

    def stored(root, ref):  # the check reads the ticket in its own process: here the fake's files
        try:
            return Fake().ticket(ref)
        except KeyError:
            raise watch.Refused(f"Ticket {ref} doesn't exist.") from None

    monkeypatch.setattr(watch, "_stored_ticket", stored, raising=False)

    class Fake:
        def ticket(self, ref="t_abc123"):
            for p in folder.glob("*.json"):
                t = json.loads(p.read_text())
                if ref in (t["id"], t["key"]):
                    return t
            raise KeyError(ref)

        def answer(self, ref, qid, text):
            t = self.ticket(ref)
            next(q for q in t["questions"] if q["id"] == qid)["answer"] = text
            (folder / f"{t['id']}.json").write_text(json.dumps(t))

        def calls(self):
            f = ws / "calls.jsonl"
            return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

        def asks(self):
            return [c for c in self.calls() if c["args"][0] == "ask" and "--take-back" not in c["args"]]

    return Fake()


def _add(cli, *extra, ticket=True):
    t = ("--ticket", "DM1-12") if ticket else ()
    code, out = jrun(
        cli, "add", "Budget guard", "--id", "budget", *t, *extra, "--start", "--", "python3", "-V"
    )
    assert code == 0, out


def _check(cli):
    code, out = jrun(cli, "check")
    assert code == 0, out
    return out["checked"][0]


def _crash(fake, sid="budget"):
    """The service died and the computer's service tool started it again by itself (launchd KeepAlive)."""
    fake.run_counts[sid] = fake.run_counts.get(sid, 1) + 1


def _state(ws, sid="budget"):
    return json.loads((ws / ".orch/addons/services/state" / f"{sid}.json").read_text(encoding="utf-8"))


def test_three_failures_in_ten_minutes_raise_exactly_one_question(cli, fake, ws, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    assert fake.run_counts["budget"] == 1  # the start through orch is the baseline, not a failure
    for i in range(2):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        res = _check(cli)
        assert res["failing"] is False and not orch.asks()
    clock["t"] = T0 + 180
    _crash(fake)
    res = _check(cli)
    assert res["failing"] is True
    asks = orch.asks()
    assert len(asks) == 1 and asks[0]["by"] == "agent:services"
    # ORCH-614: an add-on kind keeps the answer with Services; a plain question would start a helper on the ticket
    assert asks[0]["args"][asks[0]["args"].index("--kind") + 1] == "services:health"
    q = orch.ticket()["questions"][0]
    assert (
        q["text"] == "Budget guard keeps stopping: it failed 3 times in the last 10 minutes."
        " Restart, Stop or Look into it?"
    )
    assert q["options"] == ["Restart", "Stop", "Look into it"] and q["recommended"] == "Restart"

    # a fourth failure: still one question
    clock["t"] = T0 + 240
    _crash(fake)
    _check(cli)
    assert len(orch.asks()) == 1 and len(orch.ticket()["questions"]) == 1

    # list --json shows it for the page
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "failing" and row["failing"] is True
    assert row["question"] == {
        "ticket": "DM1-12",
        "id": "q1",
        "title": "Budget guard keeps stopping",
        "text": "It failed 4 times in the last 10 minutes. Suggested: Restart.",
        "suggested": "Restart",
    }
    assert row["depends"] == [] and row["stale"] is False and row["recovered"] is None
    assert row["health"] == {"ok": True, "how": "process alive", "text": "Process alive"}


def test_failures_spread_over_more_than_ten_minutes_do_not_count(cli, fake, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    for i in range(4):
        clock["t"] = T0 + 400 * (i + 1)  # one failure every 6 to 7 minutes: never 3 in 10 minutes
        _crash(fake)
        assert _check(cli)["failing"] is False
    assert not orch.asks()


def test_failed_health_checks_count_and_the_health_line_says_it(cli, fake, ws, clock, orch, monkeypatch):
    from orch_services import watch

    monkeypatch.setattr(watch, "port_answers", lambda port: False)
    _add(cli, "--port", "5173")
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        res = _check(cli)
    assert res["health"] == {
        "ok": False,
        "how": "answers on its address",
        "text": "Alive, but does not answer on its address",
    }
    assert res["failing"] is True and len(orch.asks()) == 1
    _code, out = jrun(cli, "list")
    assert out["services"][0]["health"]["text"] == (
        "Alive, but does not answer on its address: it failed 3 times in the last 10 minutes"
    )


def test_healthy_ten_minutes_takes_the_question_back(cli, fake, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        _check(cli)
    assert len(orch.asks()) == 1
    clock["t"] = T0 + 240
    _check(cli)  # healthy from here
    clock["t"] = T0 + 240 + 599
    assert _check(cli)["failing"] is True
    clock["t"] = T0 + 240 + 600
    res = _check(cli)
    assert res["failing"] is False
    back = [c for c in orch.calls() if "--take-back" in c["args"]]
    assert len(back) == 1 and back[0]["args"][:2] == ["ask", "DM1-12"] and "q1" in back[0]["args"]
    assert orch.ticket()["questions"][0]["taken_back"]
    _code, out = jrun(cli, "list")
    assert out["services"][0]["state"] == "running" and out["services"][0]["question"] is None
    _check(cli)
    assert len([c for c in orch.calls() if "--take-back" in c["args"]]) == 1


def _make_failing(cli, fake, clock):
    fake.run_counts["budget"] = 1
    _add(cli)
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        _check(cli)


def test_the_log_of_a_failing_service_with_an_empty_log_says_why_and_the_next_step(
    cli, fake, ws, clock, orch
):
    # ORCH-5664: the page said it (ORCH-2525), `orch services log` still said only "has not written anything yet"
    from orch_services.view import build

    _make_failing(cli, fake, clock)
    code, out, _ = cli("log", "budget")
    why = "Budget guard is not running and wrote no log, so no reason is known. "
    assert code == 0 and out.strip() == why + "Try: orch services restart budget"
    code, rows = jrun(cli, "list")
    row = next(r for r in rows["services"] if r["id"] == "budget")
    page = build(ws, ([row], 0, None))["blocks"][0]["groups"][0]["items"][0]["panel"]["log"]["empty"]
    assert page == why + "Try Restart."  # the same words, the page names its button
    code, out = jrun(cli, "log", "budget")
    assert out == {"id": "budget", "lines": []}


def test_the_log_of_a_service_that_runs_fine_and_wrote_nothing_stays_plain(cli, fake, ws, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    code, out, _ = cli("log", "budget")
    assert code == 0 and out.strip() == "Budget guard has not written anything yet."


def test_answer_restart_restarts_once(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Restart")
    before = [c for c in fake.calls if c[0] == "restart"]
    clock["t"] = T0 + 300
    res = _check(cli)
    assert "Restarted Budget guard" in res["did"]
    clock["t"] = T0 + 360
    _check(cli)
    _check(cli)
    assert len([c for c in fake.calls if c[0] == "restart"]) == len(before) + 1
    assert res["failing"] is False and len(orch.asks()) == 1


def test_answer_stop_stops_once_and_look_into_it_changes_nothing(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Stop")
    clock["t"] = T0 + 300
    res = _check(cli)
    assert "Stopped" in res["did"] and fake.entries["budget"]["running"] is False
    assert res["health"]["text"] == "Stopped, so not checked" and res["failing"] is False
    _check(cli)
    assert [c[0] for c in fake.calls].count("stop") == 1


def test_answer_look_into_it_only_notes_it_and_asks_no_second_question(cli, fake, clock, orch):
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Look into it")
    n = len(fake.calls)
    clock["t"] = T0 + 300
    _crash(fake)
    res = _check(cli)
    assert "look into" in res["did"]
    assert fake.calls[n:] == []  # nothing restarted or stopped
    notes = orch.ticket()["history"]
    assert len(notes) == 1 and "Look into it" in notes[0]["text"] and notes[0]["by"] == "agent:services"
    clock["t"] = T0 + 360
    _crash(fake)
    assert _check(cli)["failing"] is True
    assert len(orch.asks()) == 1


def test_a_service_without_a_ticket_gets_one_kept_ticket(cli, fake, ws, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli, ticket=False)
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        _check(cli)
    tickets = [json.loads(p.read_text()) for p in (ws / "fake-tickets").glob("*.json")]
    own = [t for t in tickets if t["title"] == "Services: Budget guard keeps stopping"]
    assert len(own) == 1 and len(own[0]["questions"]) == 1
    assert _state(ws)["watch"]["question"]["ticket"] == own[0]["id"]


def test_services_with_the_same_name_each_get_their_own_question(cli, fake, ws, clock, orch):
    # ORCH-1683: two services named alike failed alike, got one question word for word, and one Stop stopped both
    for sid in ("quick1", "quick2"):
        fake.run_counts[sid] = 1
        code, out = jrun(cli, "add", "Quick exit", "--id", sid, "--start", "--", "python3", "-V")
        assert code == 0, out
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake, "quick1")
        _crash(fake, "quick2")
        code, out = jrun(cli, "check")
        assert code == 0, out
    own = next(
        t
        for t in (json.loads(p.read_text()) for p in (ws / "fake-tickets").glob("*.json"))
        if t["title"] == "Services: Quick exit keeps stopping"
    )
    texts = sorted(q["text"] for q in own["questions"])
    assert len(texts) == 2 and texts[0].startswith("Quick exit (quick1) keeps stopping:")
    assert texts[1].startswith("Quick exit (quick2) keeps stopping:")
    q1, q2 = (_state(ws, sid)["watch"]["question"]["id"] for sid in ("quick1", "quick2"))
    assert q1 != q2
    _code, out = jrun(cli, "list")
    assert {r["id"]: r["question"]["title"] for r in out["services"]} == {
        "quick1": "Quick exit (quick1) keeps stopping",
        "quick2": "Quick exit (quick2) keeps stopping",
    }
    orch.answer(own["id"], q1, "Stop")
    clock["t"] = T0 + 300
    jrun(cli, "check")
    assert fake.entries["quick1"]["running"] is False and fake.entries["quick2"]["running"] is True


def test_a_question_asked_before_a_crash_is_taken_over_not_asked_again(cli, fake, ws, clock, orch):
    # #1401: the pass stopped between `orch ask` and saving the id; the next pass (one failure more, so other
    # words) asked a second question on the ticket
    _make_failing(cli, fake, clock)
    assert [q["id"] for q in orch.ticket()["questions"]] == ["q1"]
    state = ws / ".orch/addons/services/state/budget.json"
    d = _state(ws)
    d["watch"]["question"] = None  # as if the pass had ended right after asking
    state.write_text(json.dumps(d), encoding="utf-8")
    clock["t"] = T0 + 240
    _crash(fake)
    res = _check(cli)
    assert res["failing"] is True
    assert [q["id"] for q in orch.ticket()["questions"]] == ["q1"] and len(orch.asks()) == 1
    assert _state(ws)["watch"]["question"]["id"] == "q1"
    orch.answer("DM1-12", "q1", "Stop")  # the answer to the taken-over question is acted on
    clock["t"] = T0 + 300
    assert "Stopped" in _check(cli)["did"] and fake.entries["budget"]["running"] is False


def test_an_answered_question_is_not_taken_over(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Look into it")
    state = ws / ".orch/addons/services/state/budget.json"
    d = _state(ws)
    d["watch"]["question"] = None
    state.write_text(json.dumps(d), encoding="utf-8")
    clock["t"] = T0 + 240
    _crash(fake)
    _check(cli)
    assert [q["id"] for q in orch.ticket()["questions"]] == ["q1", "q2"]
    assert _state(ws)["watch"]["question"]["id"] == "q2"


def test_state_and_question_never_carry_log_text(cli, fake, ws, clock, orch):
    log = ws / ".orch/addons/services/logs/budget.log"
    _make_failing(cli, fake, clock)
    log.write_text("token loaded: sk-live-abcdef\ncould not read the budget file\n", encoding="utf-8")
    _check(cli)
    text = (ws / ".orch/addons/services/state/budget.json").read_text(encoding="utf-8")
    text += json.dumps(orch.ticket())
    assert "sk-live" not in text and "budget file" not in text
    assert _state(ws)["running"] is True  # the start / stop record is kept next to the watch numbers


def test_a_service_stopped_by_the_person_is_not_watched(cli, fake, clock, orch):
    _add(cli)
    jrun(cli, "stop", "budget")
    for i in range(4):
        clock["t"] = T0 + 60 * (i + 1)
        res = _check(cli)
    assert res["failing"] is False and res["health"]["ok"] is False and not orch.asks()


def test_port_answers_with_a_real_listener():
    from orch_services import watch

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert watch.port_answers(port) is True
    finally:
        srv.close()
    assert watch.port_answers(port) is False


def test_check_with_no_services_says_so(cli, orch):
    code, out = jrun(cli, "check")
    assert code == 0 and out["checked"] == []
    code, text, _ = cli("check")
    assert "No services yet." in text


def _spec():
    from orch_services.drivers import Spec

    return Spec(
        sid="budget",
        name="Budget guard",
        workspace_id="w" * 32,
        argv=["/bin/true"],
        cwd=Path("/"),
        log=Path("/tmp/x.log"),
        auto=False,
    )


def test_launchd_runs_reads_the_count_from_print(monkeypatch):
    import subprocess

    from orch_services.drivers.launchd import Launchd

    d = Launchd()
    out = "gui/501/ch.orch.svc.x = {\n\tstate = running\n\truns = 7\n\tpid = 42\n}\n"
    monkeypatch.setattr(d, "_print", lambda spec: subprocess.CompletedProcess([], 0, out, ""))
    assert d.runs(_spec()) == 7
    monkeypatch.setattr(d, "_print", lambda spec: subprocess.CompletedProcess([], 113, "", "Could not find"))
    assert d.runs(_spec()) is None


def test_systemd_runs_reads_nrestarts(monkeypatch):
    import subprocess

    from orch_services.drivers.systemd import Systemd

    d = Systemd()
    seen = []

    def run(*args):
        seen.append(args)
        return subprocess.CompletedProcess([], 0, "NRestarts=4\n", "")

    monkeypatch.setattr(d, "_run", run)
    assert d.runs(_spec()) == 4
    assert seen[0][1].startswith("orch-svc-") and seen[0][2] == "--property=NRestarts"
    monkeypatch.setattr(d, "_run", lambda *a: subprocess.CompletedProcess([], 0, "NRestarts=\n", ""))
    assert d.runs(_spec()) is None


def test_an_answer_that_cannot_be_carried_out_is_asked_again(cli, fake, ws, clock, orch, monkeypatch):
    # review ORCH-378: a refused Stop used the answer up and orch never asked again while the service kept failing
    from orch_services.store import Refused

    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Stop")

    def refuse(spec):
        raise Refused("Could not stop it (busy). Run orch services list and try again.")

    monkeypatch.setattr(fake, "stop", refuse)
    clock["t"] = T0 + 300
    res = _check(cli)
    assert "Could not stop Budget guard" in res["did"] and fake.entries["budget"]["running"] is True
    logs = [c for c in orch.calls() if c["args"][0] == "log"]
    assert logs and "busy" not in json.dumps(logs)  # the tool's words stay off the ticket
    assert len(orch.asks()) == 2  # the same pass asks again, once
    q = _state(ws)["watch"]["question"]
    assert q["open"] is True and q["id"] != "q1"
    clock["t"] = T0 + 360
    _check(cli)
    assert len(orch.asks()) == 2


def test_one_bad_pass_counts_once_even_when_it_was_also_started_again(
    cli, fake, ws, clock, orch, monkeypatch
):
    # ORCH-371 bug 5: "not alive" and a restart by the computer in the same pass counted as two failures
    from orch_services import watch

    monkeypatch.setattr(watch, "port_answers", lambda port: False)
    _add(cli, "--port", "5173")
    for i in range(2):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        assert _check(cli)["failing"] is False and not orch.asks()
    clock["t"] = T0 + 180
    _crash(fake)
    assert _check(cli)["failing"] is True and len(orch.asks()) == 1
    assert "3 times" in orch.ticket()["questions"][0]["text"]


def test_many_failures_recommend_look_into_it_not_restart(cli, fake, ws, clock, orch):
    # ORCH-623: a job that failed 8 times in 10 minutes is not helped by one more restart
    fake.run_counts["budget"] = 1
    _add(cli)
    clock["t"] = T0 + 60
    for _ in range(8):
        _crash(fake)
    res = _check(cli)
    assert res["failing"] is True
    q = orch.ticket()["questions"][0]
    assert "failed 8 times" in q["text"] and q["recommended"] == "Look into it"
    _code, out = jrun(cli, "list")  # the page suggests the same answer as the ticket question (R2.5)
    assert out["services"][0]["question"]["suggested"] == "Look into it"
    assert out["services"][0]["question"]["text"].endswith("Suggested: Look into it.")


# ---------------------------------------------------------------- what it affects, fresh or out of date (ORCH-1854)


def _depends(ws, lines, sid="budget"):
    """The record's own `depends` lines, as a person or the ticket's helper writes them (a plain file, R1.3)."""
    p = ws / ".orch/addons/services/services" / f"{sid}.json"
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec["depends"] = lines
    p.write_text(json.dumps(rec), encoding="utf-8")


def test_known_dependents_are_said_first_on_the_question_and_the_row(cli, fake, ws, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    _depends(ws, ["Every helper run that has a budget", "  ", 7, "x" * 90])
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        _check(cli)
    q = orch.ticket()["questions"][0]
    assert "10 minutes. Affected: Every helper run that has a budget, " in q["text"]
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["depends"] == ["Every helper run that has a budget", "x" * 79 + "…"]
    text = row["question"]["text"]
    assert text.startswith("Affected: Every helper run that has a budget, xxx") and len(text) <= 200
    assert text.endswith("It failed 3 times in the last 10 minutes. Suggested: Restart.")


def test_running_fine_again_is_said_for_an_hour_after_a_fresh_check(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    clock["t"] = T0 + 240
    _check(cli)  # healthy from here
    clock["t"] = T0 + 840
    assert _check(cli)["failing"] is False
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "running" and row["recovered"] == {"since": "2027-01-15T08:04:00Z"}
    clock["t"] = T0 + 840 + 3600
    _check(cli)
    _code, out = jrun(cli, "list")
    assert out["services"][0]["recovered"] == {"since": "2027-01-15T08:04:00Z"}
    clock["t"] = T0 + 840 + 3601
    _check(cli)
    _code, out = jrun(cli, "list")
    assert out["services"][0]["recovered"] is None


def test_a_check_that_is_out_of_date_is_never_recovery(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    clock["t"] = T0 + 180 + 301  # the regular check stopped; the process happens to be alive now
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "failing" and row["stale"] is True and row["recovered"] is None
    assert row["checked_at"] == "2027-01-15T08:03:00Z"
    assert row["question"]["text"] == (
        "It was failing at the last check and orch has not checked it since. Suggested: Restart."
    )
    # ran fine again, then the check stopped: the page no longer says it runs fine
    clock["t"] = T0 + 240
    _check(cli)
    clock["t"] = T0 + 840
    _check(cli)
    clock["t"] = T0 + 840 + 301
    _code, out = jrun(cli, "list")
    assert out["services"][0]["stale"] is True and out["services"][0]["recovered"] is None


def test_failing_again_or_a_stop_forgets_running_fine_again(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    clock["t"] = T0 + 240
    _check(cli)
    clock["t"] = T0 + 840
    _check(cli)
    assert _state(ws)["watch"]["recovered"]["since"] == "2027-01-15T08:04:00Z"
    for i in range(3):
        clock["t"] = T0 + 900 + 60 * i
        _crash(fake)
        _check(cli)
    assert _state(ws)["watch"]["recovered"] is None
    clock["t"] = T0 + 1080
    _check(cli)
    clock["t"] = T0 + 1680
    _check(cli)
    assert _state(ws)["watch"]["recovered"] is not None
    code, _out = jrun(cli, "stop", "budget")
    assert code == 0
    _check(cli)
    assert _state(ws)["watch"]["recovered"] is None


# ---------------------------------------------------------------- who answers on the port (r-1119-1255-ws-6)


def test_another_program_on_the_port_is_not_healthy_and_check_says_so(
    cli, fake, ws, clock, orch, monkeypatch
):
    from orch_services import watch

    monkeypatch.setattr(watch, "port_answers", lambda port: True)
    monkeypatch.setattr(watch, "listeners", lambda port: {9999})
    monkeypatch.setattr(watch, "parents", lambda: {9999: 1, 4242: 1})
    _add(cli, "--port", "5173")
    clock["t"] = T0 + 60
    res = _check(cli)
    assert res["health"]["ok"] is False and res["unhealthy"] is True
    assert res["health"]["text"] == "Another program holds its port 5173 (process 9999)"  # named: ORCH-5305
    code, out, _ = cli("check")
    assert code == 0 and "all as expected" not in out and "Another program holds its port 5173" in out


def test_a_child_of_the_service_listening_is_its_own(cli, fake, ws, clock, orch, monkeypatch):
    from orch_services import watch

    monkeypatch.setattr(watch, "port_answers", lambda port: True)
    monkeypatch.setattr(watch, "listeners", lambda port: {5001})
    monkeypatch.setattr(watch, "parents", lambda: {5001: 5000, 5000: 4242, 4242: 1})  # uv run -> python
    _add(cli, "--port", "5173")
    clock["t"] = T0 + 60
    res = _check(cli)
    assert res["health"] == {"ok": True, "how": "answers on its address", "text": "Answers on its address"}
    code, out, _ = cli("check")
    assert code == 0 and "all as expected" in out


def test_no_listener_of_this_account_means_someone_else(monkeypatch):
    from orch_services import watch

    monkeypatch.setattr(watch, "listeners", lambda port: set())
    assert watch.owns_port(4242, 5173) is False
    monkeypatch.setattr(watch, "listeners", lambda port: None)  # cannot tell: the connect alone counts
    assert watch.owns_port(4242, 5173) is None


def test_lsof_is_found_outside_the_path(monkeypatch):
    from orch_services import watch

    monkeypatch.setenv("PATH", "/nonexistent")
    got = watch._lsof()
    assert got == "lsof" or Path(got).is_file()  # /usr/sbin/lsof on a Mac even when PATH lacks /usr/sbin


@pytest.mark.skipif(sys.platform == "win32" or not Path(REAL_LSOF()).is_file(), reason="lsof reads listeners")
def test_owns_port_with_a_real_listener(monkeypatch):
    import os
    import socket

    from orch_services import watch

    monkeypatch.setattr(watch, "listeners", REAL_LISTENERS)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert os.getpid() in watch.listeners(port)
        assert watch.owns_port(os.getpid(), port) is True
        other = subprocess.Popen(["sleep", "30"])  # a process that neither listens nor started this one
        try:
            assert watch.owns_port(other.pid, port) is False
        finally:
            other.kill()
            other.wait()


def test_only_a_listener_the_probe_reaches_counts():
    # Codex review: the service on ::1 and another program on 127.0.0.1 must not look healthy
    from orch_services import watch

    text = "p4242\nn[::1]:5173\np9999\nn127.0.0.1:5173\np7000\nn*:5173\np7001\nn192.168.1.5:5173\nn*:80\n"
    assert watch.parse_lsof(text, 5173) == {9999}  # the exact 127.0.0.1 listener takes the connect
    assert watch.parse_lsof("p7000\nn*:5173\np7001\nn192.168.1.5:5173\n", 5173) == {7000}
    assert watch.parse_lsof("p1\nn[::]:8000\n", 8000) == {1}
    assert watch.parse_lsof("", 8000) == set()


def test_a_service_on_ipv6_only_does_not_answer_for_another_program_on_ipv4():
    # #2301: lsof shows both wildcards as `*`; the service on IPv6 only made health pass while another program
    # answered on 127.0.0.1
    from orch_services import watch

    both = "p4242\nf3\ntIPv6\nn*:5173\np9999\nf4\ntIPv4\nn127.0.0.1:5173\n"
    assert watch.parse_lsof(both, 5173) == {9999}
    wild = "p4242\nf3\ntIPv6\nn*:5173\np9999\nf4\ntIPv4\nn*:5173\n"
    assert watch.parse_lsof(wild, 5173) == {9999}
    alone = "p4242\nf3\ntIPv6\nn*:5173\n"  # dual stack takes the IPv4 connect when nobody else listens
    assert watch.parse_lsof(alone, 5173) == {4242}
    mixed = "p4242\nf3\ntIPv6\nn*:5173\nf4\ntIPv4\nn*:5173\n"  # one process, both families
    assert watch.parse_lsof(mixed, 5173) == {4242}


def test_a_silent_port_just_after_a_start_is_starting_not_a_failure(monkeypatch):
    """ORCH-639: Restart on a web preview showed 'does not answer' while it was only starting."""
    from orch_services import watch

    rec = {"id": "web", "port": 59999}
    st = watch.drivers.Status(running=True, pid=1)
    monkeypatch.setattr(watch, "port_answers", lambda port: False)
    h = watch.health(rec, st, True, starting=True)
    assert h["text"] == "Starting…" and h["starting"] is True and h["ok"] is False
    h = watch.health(rec, st, True, starting=False)
    assert h["text"] == "Alive, but does not answer on its address" and not h.get("starting")


def test_just_started_is_true_only_in_the_grace_after_a_start(ws, clock):
    from orch_services import store, watch

    store.mark(ws, "web", True)
    since = store.last_change(ws, "web")
    from datetime import UTC, datetime

    t = datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    clock["t"] = t + 30
    assert watch.just_started(ws, "web") is True
    clock["t"] = t + watch.START_GRACE + 5
    assert watch.just_started(ws, "web") is False


def test_starting_is_not_counted_as_running_fine_again(monkeypatch):
    """A failing service restarted through orch reads Starting… for a while: that is no recovery yet (ORCH-1130)."""
    from types import SimpleNamespace

    from orch_services import watch

    q = {"id": "q1", "open": True}
    w = {"events": [1, 2, 3], "failing": True, "healthy_since": None, "runs": None, "question": q}
    monkeypatch.setattr(watch, "clock", lambda: 700)
    monkeypatch.setattr(watch, "read_state", lambda *a: {"running": True, "watch": w})
    monkeypatch.setattr(watch, "_act_on_answer", lambda *a: None)
    monkeypatch.setattr(watch, "just_started", lambda *a: True)
    monkeypatch.setattr(watch, "port_answers", lambda port: False)
    monkeypatch.setattr(watch, "_save_watch", lambda root, sid, state, seen=None: w.update(state))
    monkeypatch.setattr(watch, "_ticket_for", lambda *a: "T-1")
    monkeypatch.setattr(watch, "orch", lambda *a, **k: {})
    drv = SimpleNamespace(status=lambda spec: watch.drivers.Status(running=True, pid=1))
    r = watch.check_one(None, drv, {"id": "web", "name": "Web", "port": 8000}, None)
    assert r["health"]["starting"] is True and r["failing"] is True and r["did"] is None
    assert w["healthy_since"] is None and w["question"] is q


# ---------------------------------------------------------------- failing-service impact text, unit edges


def test_depends_lines_are_plain_capped_text():
    from orch_services.watch import depends_of

    assert depends_of({"depends": "Every run"}) == [] and depends_of({}) == []
    assert depends_of({"depends": ["<b>Demo</b>\n  for   Lea", "", None]}) == ["‹b›Demo‹/b› for Lea"]
    assert depends_of({"depends": [f"job {i}" for i in range(9)]}) == [f"job {i}" for i in range(6)]
    assert depends_of({"depends": ["x" * 80]}) == ["x" * 80]


def test_affected_text_cuts_only_past_the_limit():
    from orch_services.watch import AFFECTED_CHARS, affected_text

    assert affected_text([]) == ""
    assert affected_text(["Demo for Lea", "Nightly run"]) == "Affected: Demo for Lea, Nightly run."
    exact = "x" * AFFECTED_CHARS
    assert affected_text([exact]) == f"Affected: {exact}."
    cut = affected_text([exact + "y"])
    assert cut == f"Affected: {'x' * (AFFECTED_CHARS - 1)}…."


def test_a_question_without_a_count_or_with_a_bad_check_stamp_still_names_the_impact(
    cli, fake, ws, clock, orch
):
    from orch_services import store, watch

    _make_failing(cli, fake, clock)
    _depends(ws, ["Demo for Lea"])
    rec = store.load_all(ws)[0][0]
    state = watch.read_state(ws, "budget")
    w = dict(state["watch"])
    w["checked_at"] = "not a time"
    w["question"] = dict(w["question"], open=True, suggested="Explode")
    store.update_state(ws, "budget", watch=w)
    row = watch.row_extra(ws, rec, None)
    assert row["stale"] is False
    assert row["question"]["suggested"] == "Restart"
    assert row["question"]["text"].startswith("Affected: Demo for Lea.")
    assert row["question"]["text"].endswith("Suggested: Restart.")


def test_a_job_that_ended_cleanly_once_is_not_failing_and_gets_no_question(cli, fake, ws, clock, orch):
    """ORCH-2328 (issue 3362): `-- /bin/sh -c "exit 0"` ran once and ended with exit 0; the computer does not
    start it again. Every check found it not alive and counted one more failure, then asked 'keeps stopping'."""
    fake.run_counts["budget"] = 1
    _add(cli)
    fake.entries["budget"]["running"] = False  # it ended by itself; launchd `runs` stays 1
    fake.exit_codes["budget"] = 0
    for i in range(5):
        clock["t"] = T0 + 60 * (i + 1)
        res = _check(cli)
        assert res["failing"] is False and res["unhealthy"] is False
        assert res["health"]["text"] == "Ended by itself without an error"
    assert not orch.asks() and not orch.ticket()["questions"]
    assert watch.read_state(ws, "budget")["watch"]["events"] == []
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["failing"] is False and row["question"] is None
    assert row["health"]["text"] == "Ended by itself without an error"


def test_a_job_that_ended_with_an_error_or_was_started_again_still_counts(cli, fake, ws, clock, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    fake.entries["budget"]["running"] = False
    fake.exit_codes["budget"] = 3  # ended with an error: a failure on every check, as before
    clock["t"] = T0 + 60
    assert _check(cli)["unhealthy"] is True
    assert len(watch.read_state(ws, "budget")["watch"]["events"]) == 1
    fake.exit_codes["budget"] = 0  # exit 0, but the computer started it again: it keeps stopping
    fake.run_counts["budget"] = 2
    clock["t"] = T0 + 120
    assert _check(cli)["health"]["text"] == "Not alive"
    assert len(watch.read_state(ws, "budget")["watch"]["events"]) == 2
    clock["t"] = T0 + 180
    fake.run_counts["budget"] = 3
    assert _check(cli)["failing"] is True and len(orch.asks()) == 1


def test_systemd_last_exit_reads_the_code_of_a_run_that_exited(monkeypatch):
    import subprocess

    from orch_services.drivers.systemd import Systemd

    d = Systemd()
    out = {"text": "ExecMainCode=1\nExecMainStatus=0\n"}
    monkeypatch.setattr(d, "_run", lambda *a: subprocess.CompletedProcess([], 0, out["text"], ""))
    assert d.last_exit(_spec()) == 0
    out["text"] = "ExecMainCode=2\nExecMainStatus=15\n"  # killed by a signal: not an exit code
    assert d.last_exit(_spec()) is None
    out["text"] = "ExecMainCode=0\nExecMainStatus=0\n"  # never ran to an end
    assert d.last_exit(_spec()) is None


# ---------------------------------------------------------------- not loaded, folder gone, closed ticket (ORCH-3659)


def _record(ws, sid="budget", **fields):
    p = ws / ".orch/addons/services/services" / f"{sid}.json"
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec.update(fields)
    p.write_text(json.dumps(rec), encoding="utf-8")


def _set_ticket(ws, tid, **fields):
    p = ws / "fake-tickets" / f"{tid}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t.update(fields)
    p.write_text(json.dumps(t), encoding="utf-8")


def test_a_job_that_is_not_loaded_is_shown_once_as_stopped_not_failing_n_times(cli, fake, ws, clock, orch):
    _add(cli)
    fake.not_loaded.add("budget")  # e.g. after a login with auto off: launchd does not know the label
    said = []
    for i in range(12):
        clock["t"] = T0 + 60 * (i + 1)
        code, out = jrun(cli, "check")
        assert code == 0
        res = out["checked"][0]
        assert res["failing"] is False and res["health"]["text"] == watch.NOT_LOADED_TEXT
        said.append(res.get("did"))
    assert [d for d in said if d] == [f"Budget guard: {watch.NOT_LOADED_TEXT}."]  # said once, not every pass
    assert not orch.asks() and _state(ws)["watch"]["events"] == []
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "stopped" and row["failing"] is False and row["question"] is None
    assert row["health"]["text"] == watch.NOT_LOADED_TEXT  # no "it failed 9 times in the last 10 minutes"


def test_an_old_failing_count_of_a_job_that_is_not_loaded_is_not_shown(cli, fake, ws, clock, orch):
    _add(cli)
    fake.not_loaded.add("budget")
    p = ws / ".orch/addons/services/state/budget.json"
    st = json.loads(p.read_text(encoding="utf-8"))
    st["watch"] = {"events": [T0 - 60 * i for i in range(9)], "failing": True, "checked_at": watch._iso(T0)}
    p.write_text(json.dumps(st), encoding="utf-8")  # what an older orch left: failing, 9 invented events
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "stopped" and row["health"]["text"] == watch.NOT_LOADED_TEXT


def test_a_missing_folder_stops_the_restart_loop_once_and_asks_nothing(cli, fake, ws, clock, orch, tmp_path):
    fake.run_counts["budget"] = 1
    _add(cli)
    gone = tmp_path / "removed working copy"
    _record(ws, share={"dir": str(gone), "mark": "x"})
    fake.entries["budget"]["running"] = False
    for i in range(6):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)  # launchd starts it again and again, it exits at once: the folder is not there
        res = _check(cli)
        assert res["failing"] is False
        assert res["health"]["text"] == f"Its folder {gone} is missing"
    assert [c for c in fake.calls if c[0] == "stop"] == [
        ("stop", "budget")
    ]  # taken off the computer's list once
    assert not orch.asks()
    _code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["state"] == "stopped" and row["health"]["text"] == f"Its folder {gone} is missing"
    # the folder is back: the job is not loaded any more, so it is stopped (not failing) until it is started
    gone.mkdir()
    clock["t"] = T0 + 600
    res = _check(cli)
    assert res["failing"] is False and res["health"]["text"] == watch.NOT_LOADED_TEXT
    assert len([c for c in fake.calls if c[0] == "stop"]) == 1 and not orch.asks()


def test_a_folder_orch_may_not_look_at_is_not_called_missing(ws, monkeypatch):
    def denied(path, *a, **k):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(watch, "_stat", denied)
    assert watch.missing_folder(ws, {"id": "x", "cwd": ".", "share": {"dir": "/Volumes/Private/x"}}) is None


def test_a_closed_ticket_gets_no_question_the_services_ticket_gets_it_once(cli, fake, ws, clock, orch):
    _set_ticket(ws, "t_abc123", status="done")
    _make_failing(cli, fake, clock)
    asks = orch.asks()
    assert len(asks) == 1 and asks[0]["args"][1] != "DM1-12"  # never on the closed ticket
    own = orch.ticket(asks[0]["args"][1])
    assert own["title"] == "Services: Budget guard keeps stopping" and len(own["questions"]) == 1
    for i in range(5):
        clock["t"] = T0 + 240 + 60 * i
        _crash(fake)
        _check(cli)
    assert len(orch.asks()) == 1  # the open question stays the one question
    _code, out = jrun(cli, "list")
    assert out["services"][0]["question"]["ticket"] == own["id"]


def test_an_open_question_moves_when_its_ticket_is_closed(cli, fake, ws, clock, orch):
    """ORCH-4727: the ticket was finished while the question was open; nobody sees it there any more."""
    _make_failing(cli, fake, clock)
    assert orch.asks()[0]["args"][1] == "DM1-12"
    _set_ticket(ws, "t_abc123", status="done")
    clock["t"] = T0 + 240
    _crash(fake)
    res = _check(cli)
    old = orch.ticket()["questions"][0]
    assert old["taken_back"]["reason"] == "This ticket is closed, so orch asks on an open one."
    asks = orch.asks()
    assert len(asks) == 2 and asks[1]["args"][1] != "DM1-12" and res["failing"] is True
    own = orch.ticket(asks[1]["args"][1])
    assert own["title"] == "Services: Budget guard keeps stopping"
    clock["t"] = T0 + 300
    _crash(fake)
    _check(cli)
    assert len(orch.asks()) == 2  # moved once
    orch.answer(own["id"], own["questions"][0]["id"], "Restart")  # and it works from there
    fake.calls.clear()
    clock["t"] = T0 + 360
    _check(cli)
    assert ("restart", "budget") in fake.calls


def test_a_question_answered_before_its_ticket_closed_is_still_acted_on(cli, fake, ws, clock, orch):
    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", orch.ticket()["questions"][0]["id"], "Restart")
    _set_ticket(ws, "t_abc123", status="done")
    fake.calls.clear()
    clock["t"] = T0 + 240
    _check(cli)
    assert ("restart", "budget") in fake.calls and len(orch.asks()) == 1


def test_a_refused_question_is_not_asked_again_on_every_pass(cli, fake, ws, clock, orch):
    (ws / "refuse-asks").write_text(
        "", encoding="utf-8"
    )  # every ticket refuses (closed, or the core says no)
    _make_failing(cli, fake, clock)
    assert len(orch.asks()) == 1
    for i in range(50):  # 50 more minutes of passes: no second try within the hour
        clock["t"] = T0 + 240 + 60 * i
        _crash(fake)
        code, out = jrun(cli, "check")
        assert code == 0 and "error" not in out["checked"][0]
    assert len(orch.asks()) == 1
    clock["t"] = T0 + 180 + watch.ASK_PAUSE
    _check(cli)
    assert len(orch.asks()) == 2  # tried again after an hour, not 58 times an hour


def test_a_missing_folder_on_a_tool_that_cannot_say_loaded_is_stopped_and_said_once(
    cli, fake, ws, clock, orch, tmp_path, monkeypatch
):
    """systemd and Windows never say `loaded`: after the stop the job still reads not loaded=None (review)."""
    _add(cli)
    _record(ws, share={"dir": str(tmp_path / "gone"), "mark": "x"})
    fake.entries["budget"]["running"] = False
    real_stop = fake.stop

    def stop_like_systemd(spec):
        real_stop(spec)
        fake.not_loaded.discard(spec.sid)

    monkeypatch.setattr(fake, "stop", stop_like_systemd)
    did = []
    for i in range(5):
        clock["t"] = T0 + 60 * (i + 1)
        did.append(_check(cli).get("did"))
    assert [c for c in fake.calls if c[0] == "stop"] == [("stop", "budget")]
    assert len([d for d in did if d]) == 1 and not orch.asks()


# ---------------------------------------------------------------- a start through orch during a check (ORCH-3846)


def test_a_restart_during_a_check_is_kept_and_never_counted_as_a_failure(
    cli, fake, ws, clock, orch, monkeypatch
):
    """The check reads the numbers, then waits on the service tool and orch; a person's restart in that time
    rebased the restart count. The check used to save its old copy over it, so the restart counted as the
    computer's own restart: after 3 the service showed failing and a question was raised."""
    fake.run_counts["budget"] = 1
    _add(cli)
    real_status = fake.status
    restart_now = {"on": False}

    def status(spec):
        if restart_now["on"]:  # the person runs `orch services restart budget` while the check is under way
            restart_now["on"] = False
            fake.run_counts["budget"] += 1  # the service tool counts a restart (launchd kickstart -k)
            code, out, _err = cli("restart", "budget")
            assert code == 0, out
        return real_status(spec)

    monkeypatch.setattr(fake, "status", status)
    for i in range(4):
        clock["t"] = T0 + 60 * (i + 1)
        restart_now["on"] = True
        res = _check(cli)
        assert res["failing"] is False, i
        w = _state(ws)["watch"]
        assert w["events"] == [] and w["runs"] == fake.run_counts["budget"], (i, w)
    assert not orch.asks()
    assert _state(ws)["running"] is True

    # the computer's own restart after that is still counted
    clock["t"] = T0 + 600
    _crash(fake)
    _check(cli)
    assert len(_state(ws)["watch"]["events"]) == 1


def test_a_stop_during_a_check_keeps_the_stop(cli, fake, ws, clock, orch, monkeypatch):
    """A person's stop while the check waits: the service is not shown failing and stays wanted stopped."""
    fake.run_counts["budget"] = 1
    _add(cli)
    real_down = watch.down_reason

    stop_now = {"on": True}

    def down_reason(root, rec, st, held=False):  # after the check decided the service should run
        if stop_now["on"]:
            stop_now["on"] = False
            code, out, _err = cli("stop", "budget")
            assert code == 0, out
        return real_down(root, rec, st, held)

    monkeypatch.setattr(watch, "down_reason", down_reason)
    clock["t"] = T0 + 60
    fake.entries["budget"]["running"] = True
    _crash(fake)  # the check sees one restart by the computer: counted, but the stop came after it
    _check(cli)
    st = _state(ws)
    # a stopped service is never counted failing
    assert st["running"] is False and st["watch"]["events"] == []
    monkeypatch.setattr(watch, "down_reason", real_down)
    clock["t"] = T0 + 120
    res = _check(cli)
    assert res["failing"] is False and _state(ws)["watch"]["events"] == []


def test_the_state_lock_makes_a_second_writer_wait(ws):
    """Two writers of one state file (a person's stop and the check) never lose each other's change."""
    import threading
    import time

    from orch_services import store

    store.update_state(ws, "web", watch={"runs": 3})
    done = threading.Event()

    def stop():
        store.mark(ws, "web", False)
        done.set()

    with store.state_lock(ws, "web"):
        t = threading.Thread(target=stop)
        t.start()
        time.sleep(0.2)
        assert not done.is_set()  # waits for the holder
        d = store.read_state(ws, "web")
        d["watch"] = {"runs": 4}
        store.write_json(store.state_path(ws, "web"), d)
    t.join(30)
    st = store.read_state(ws, "web")
    assert st["running"] is False and st["watch"] == {"runs": 4} and st["gen"] == 1
    assert not (store.state_path(ws, "web").with_name(".web.lock")).exists()


def test_a_state_lock_left_by_a_dead_writer_is_taken_over(ws):
    import os
    import time

    from orch_services import service, store

    lock = store.state_path(ws, "web").with_name(".web.lock")
    lock.mkdir(parents=True)  # no owner file: the writer died before it wrote one
    old = time.time() - service.STALE_SECS - 5
    os.utime(lock, (old, old))
    store.mark(ws, "web", True)
    assert store.read_state(ws, "web")["running"] is True and not lock.exists()


def test_a_state_lock_held_by_a_live_writer_is_never_taken_over(ws):
    from orch_services import store

    with store.state_lock(ws, "web"), pytest.raises(store.Refused), store.state_lock(ws, "web", wait=0.2):
        pass
    store.mark(ws, "web", True)
    assert store.read_state(ws, "web")["running"] is True


def test_the_page_reuses_the_checks_answer_on_who_owns_the_port(cli, fake, ws, clock, orch, monkeypatch):
    """ORCH-3853: a page poll does not run lsof and ps per port service while the last check still fits."""
    from orch_services import watch

    monkeypatch.setattr(watch, "port_answers", lambda port: True)
    monkeypatch.setattr(watch, "listeners", lambda port: {9999})
    monkeypatch.setattr(watch, "parents", lambda: {9999: 1, 4242: 1})
    _add(cli, "--port", "5173")
    clock["t"] = T0 + 60
    _check(cli)
    asked = []
    monkeypatch.setattr(watch, "listeners", lambda port: asked.append(port) or set())
    code, out = jrun(cli, "list")
    assert code == 0 and asked == []  # the checker's answer was used
    assert out["services"][0]["health"]["text"] == "Another program holds its port 5173 (process 9999)"
    clock["t"] = T0 + 60 + watch.STALE + 1  # the check is out of date: look again
    code, out = jrun(cli, "list")
    assert asked == [5173]


@pytest.mark.parametrize("adopted", [False, True])
def test_remove_takes_the_open_question_back(cli, fake, ws, clock, orch, adopted):
    """ORCH-5049: the question of a removed service stayed open on its ticket and on Home."""
    from orch_services import store

    fake.run_counts["budget"] = 1
    _add(cli)
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        _crash(fake)
        _check(cli)
    assert len(orch.asks()) == 1 and orch.ticket()["questions"][0]["answer"] is None
    if adopted:
        rec = store.get(ws, "budget")
        rec["adopted"] = {"label": "com.example.budget"}
        store.save(ws, rec)
    code, out = jrun(cli, "remove", "budget")
    assert code == 0, out
    assert orch.ticket()["questions"][0]["taken_back"]["reason"] == "Budget guard was removed."
    assert not (ws / ".orch/addons/services/state/budget.json").exists()


def test_remove_without_a_question_asks_the_core_nothing(cli, fake, orch):
    fake.run_counts["budget"] = 1
    _add(cli)
    before = len(orch.calls())
    assert jrun(cli, "remove", "budget")[0] == 0
    assert not [c for c in orch.calls()[before:] if "--take-back" in c["args"]]


def test_a_service_orch_stopped_for_its_missing_folder_is_not_failing_when_the_folder_is_back(
    cli, fake, ws, clock, orch, tmp_path, monkeypatch
):
    """systemd and Windows never say `loaded`: orch stopped the job itself, so once the folder was back it said
    "keeps stopping: it failed 3 times" about its own stop. A start through orch counts again from there."""
    _add(cli)
    gone = tmp_path / "gone"
    _record(ws, share={"dir": str(gone), "mark": "x"})
    fake.entries["budget"]["running"] = False
    real_stop = fake.stop

    def stop_like_systemd(spec):
        real_stop(spec)
        fake.not_loaded.discard(spec.sid)

    monkeypatch.setattr(fake, "stop", stop_like_systemd)
    clock["t"] = T0 + 60
    _check(cli)
    gone.mkdir()
    did = []
    for i in range(5):
        clock["t"] = T0 + 60 * (i + 2)
        res = _check(cli)
        assert res["failing"] is False and res["health"]["text"] == watch.NOT_LOADED_TEXT
        did.append(res.get("did"))
    assert len([d for d in did if d]) == 1 and not orch.asks()
    _code, out = jrun(cli, "list")
    assert out["services"][0]["state"] == "stopped"
    # started through orch, then it dies on its own: that is a failure again
    clock["t"] = T0 + 1000
    assert jrun(cli, "start", "budget")[0] == 0
    fake.entries["budget"]["running"] = False
    for i in range(4):
        clock["t"] = T0 + 1200 + 60 * i
        res = _check(cli)
    assert res["failing"] is True and len(orch.asks()) == 1


# ---------------------------------------------------------------- another program took the port (ORCH-5305)


def _port_taken(monkeypatch, name="python3.12"):
    monkeypatch.setattr(watch, "port_answers", lambda port: True)
    monkeypatch.setattr(watch, "listeners", lambda port: {9999})
    monkeypatch.setattr(watch, "parents", lambda: {9999: 1, 4242: 1})
    monkeypatch.setattr(watch, "program_name", lambda pid: name)


def test_a_taken_port_names_the_program_and_never_recommends_restart(cli, fake, ws, clock, orch, monkeypatch):
    """Seen on ORCH-4569: a share failed 20 times with 'Port 8784 is taken'; the question recommended Restart."""
    _port_taken(monkeypatch)
    fake.run_counts["budget"] = 1
    _add(cli, "--port", "8784")
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        fake.entries["budget"]["running"] = False  # it ends at once: it cannot bind its port
        _crash(fake)
        res = _check(cli)
    assert res["failing"] is True
    assert res["health"]["text"] == "Another program holds its port 8784 (python3.12, process 9999)"
    q = orch.ticket()["questions"][0]
    assert (
        "Another program holds its port 8784 (python3.12, process 9999), so Restart cannot help." in q["text"]
    )
    assert q["recommended"] == "Look into it"
    code, out = jrun(cli, "list")
    row = out["services"][0]
    assert row["health"]["text"].startswith("Another program holds its port 8784 (python3.12, process 9999)")
    assert row["question"]["suggested"] == "Look into it"
    assert "so Restart cannot help. Suggested: Look into it." in row["question"]["text"]
    code, page = jrun(cli, "view")
    assert code == 0 and "Restart cannot help" in json.dumps(page)
    assert "Suggested: Restart." not in json.dumps(page)

    def questions(x):
        if isinstance(x, dict):
            if "buttons" in x and "keeps stopping" in str(x.get("title")):
                yield x
            for v in x.values():
                yield from questions(v)
        elif isinstance(x, list):
            for v in x:
                yield from questions(v)

    (asked,) = questions(page)
    assert asked["buttons"][0]["label"] == "Look into it"  # the filled button: never Restart here

    monkeypatch.setattr(watch, "port_answers", lambda port: False)  # the other program is gone: as before
    clock["t"] = T0 + 240
    assert _check(cli)["health"]["text"] == "Not alive"
    assert "holder" not in _state(ws)["watch"]


def test_a_restart_question_is_asked_again_when_the_port_gets_taken(cli, fake, ws, clock, orch, monkeypatch):
    """A question from before the other program took the port must not keep recommending Restart."""
    fake.run_counts["budget"] = 1
    _add(cli, "--port", "8784")
    for i in range(3):
        clock["t"] = T0 + 60 * (i + 1)
        fake.entries["budget"]["running"] = False
        _crash(fake)
        _check(cli)
    assert orch.ticket()["questions"][0]["recommended"] == "Restart"
    _port_taken(monkeypatch)
    for i in range(2):  # asked again once, not on every pass
        clock["t"] = T0 + 240 + 60 * i
        fake.entries["budget"]["running"] = False
        _check(cli)
    old, new = orch.ticket()["questions"]
    assert "so Restart cannot help." in old["taken_back"]["reason"]
    assert new["recommended"] == "Look into it" and "so Restart cannot help." in new["text"]


def test_a_taken_port_of_a_share_says_how_to_move_it():
    held = {"port": 8784, "pid": None, "name": None, "service": "Decision page (decision-page)"}
    text = watch.question_text("Share out", 3, None, held, share=True)
    assert "The service Decision page (decision-page) holds its port 8784, so Restart cannot help." in text
    assert "orch services share" in text
    assert "orch services share" not in watch.question_text("Budget guard", 3, None, held)
    assert (
        watch.taken_text({"port": 8784, "pid": None, "name": None}) == "Another program holds its port 8784"
    )


def test_the_holder_is_named_as_a_service_when_it_is_one(cli, fake, ws, monkeypatch):
    from orch_services import store

    _add(cli, "--port", "8784")
    code, out = jrun(cli, "add", "Decision page", "--id", "decision", "--start", "--", "python3", "-V")
    assert code == 0, out
    monkeypatch.setattr(
        watch, "parents", lambda: {7001: 4242, 4242: 1}
    )  # 7001: a child of the service's 4242
    fake.entries["budget"]["running"] = False
    name = watch.holder_service(ws, fake, store.get(ws, "budget"), 7001)
    assert name == "Decision page (decision)"
    assert watch.holder_service(ws, fake, store.get(ws, "budget"), 8888) is None


def test_a_question_whose_ticket_is_gone_is_asked_on_another_one(cli, fake, ws, clock, orch):
    """ORCH-5043: the ticket of the open question was deleted: every pass was refused there, so the service was
    never checked or asked about again."""
    _make_failing(cli, fake, clock)
    assert _state(ws)["watch"]["question"]["open"] is True
    (ws / "fake-tickets" / "t_abc123.json").unlink()
    clock["t"] = T0 + 300
    res = _check(cli)
    assert res["failing"] is True
    q = _state(ws)["watch"]["question"]
    assert q["open"] is True and orch.ticket(q["ticket"])["title"] == "Services: Budget guard keeps stopping"


def test_a_question_is_kept_while_orch_cannot_answer(cli, fake, ws, clock, orch, monkeypatch):
    """Only a ticket that is really gone drops its question: a busy or unreachable orch says nothing about it."""
    from orch_services import watch

    _make_failing(cli, fake, clock)
    before = _state(ws)["watch"]["question"]
    monkeypatch.setenv("ORCH_BIN", str(ws / "no-orch"))
    clock["t"] = T0 + 300
    cli("check", "--json")
    assert _state(ws)["watch"]["question"] == before
    assert not watch._ticket_gone(ws, before["ticket"])


def test_a_restart_a_limited_helper_wrote_restarts_nothing(cli, fake, clock, orch, monkeypatch):
    """ORCH-6679: with the sandbox on an answer orch did not record is none. The question stays open."""
    from orch import startnote

    _make_failing(cli, fake, clock)
    orch.answer("DM1-12", "q1", "Restart")
    monkeypatch.setattr(startnote, "counts", lambda root: True)
    before = [c for c in fake.calls if c[0] == "restart"]
    clock["t"] = T0 + 300
    _check(cli)
    assert [c for c in fake.calls if c[0] == "restart"] == before and len(orch.asks()) == 1


# ---------------------------------------------------------------- the first minutes after a restart (ORCH-6868)


def _boot(monkeypatch, bid, at):
    from orch_services import store

    monkeypatch.setattr(store, "boot_id", lambda: bid)
    monkeypatch.setattr(store, "boot_time", lambda: at)


def _crashes(cli, fake, clock, start, n):
    for i in range(n):
        clock["t"] = start + 60 * i
        _crash(fake)
        res = _check(cli)
    return res


def test_no_question_in_the_first_ten_minutes_after_a_restart(cli, fake, ws, clock, orch, monkeypatch):
    _boot(monkeypatch, "boot-1", T0 - 86400)
    fake.run_counts["budget"] = 1
    _add(cli)
    _crashes(cli, fake, clock, T0, 2)  # two failures right before the restart: dropped
    # the person signs in an hour after the computer started: the time runs from the first check
    _boot(monkeypatch, "boot-2", T0 + 200)
    up = T0 + 3800
    assert _crashes(cli, fake, clock, up, 10)["failing"] is False and not orch.asks()
    # still failing after it: three new failures ask, the earlier ones do not count
    assert _crashes(cli, fake, clock, up + 600, 2)["failing"] is False and not orch.asks()
    assert _crashes(cli, fake, clock, up + 720, 1)["failing"] is True and len(orch.asks()) == 1


def test_a_service_added_long_after_the_start_has_no_quiet_time(cli, fake, ws, clock, orch, monkeypatch):
    _boot(monkeypatch, "boot-1", T0 - 86400)
    fake.run_counts["budget"] = 1
    _add(cli)
    assert _crashes(cli, fake, clock, T0 + 60, 3)["failing"] is True and len(orch.asks()) == 1


def test_an_open_question_stays_open_over_a_restart(cli, fake, ws, clock, orch, monkeypatch):
    _boot(monkeypatch, "boot-1", T0 - 86400)
    fake.run_counts["budget"] = 1
    _add(cli)
    _crashes(cli, fake, clock, T0 + 60, 3)
    _boot(monkeypatch, "boot-2", T0 + 300)
    clock["t"] = T0 + 400
    assert _check(cli)["failing"] is True and len(orch.asks()) == 1
    clock["t"] = T0 + 400 + 660  # fine for 10 minutes: taken back as always
    assert _check(cli)["failing"] is False and len(orch.asks()) == 1


def test_watching_an_open_question_starts_no_orch_program(cli, fake, ws, clock, orch):
    """ORCH-7069: one `orch ticket show` was started every minute for each open question."""
    _make_failing(cli, fake, clock)
    before = len(orch.calls())
    for minute in (4, 5, 6):
        clock["t"] = T0 + minute * 60
        _check(cli)
    assert orch.calls()[before:] == []


def test_an_open_question_is_read_from_the_real_ticket_without_a_program(ws, monkeypatch):
    """ORCH-7069, against the core's own ticket files (the tests above fake the reader)."""
    from orch import tickets

    t = tickets.create(ws, "Budget", "human:t")
    _, q = tickets.ask(ws, t["id"], "Restart it?", ["Restart", "Stop"], "Restart", "agent:services")

    def no_program(*a, **k):
        raise AssertionError(f"orch was started: {a[1:]}")

    monkeypatch.setattr(watch, "orch", no_program)
    got, closed = watch._question(ws, t["key"], q["id"])  # by key, as the made_by ticket is kept
    assert got["answer"] is None and closed is False
    tickets.answer(ws, t["id"], q["id"], "Stop", "human:t", "cli")
    got, _closed = watch._question(ws, t["id"], q["id"])
    assert got["answer"] == "Stop"
    with pytest.raises(watch.Refused):
        watch._question(ws, "t_zzzzzz", q["id"])

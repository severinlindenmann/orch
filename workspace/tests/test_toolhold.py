"""ORCH-4729: work no person started waits in line while the helper tool is missing or signed out, and goes on
by itself. The tool is a small stand-in program; no real tool is asked."""

import json
import shlex
import sys

import pytest

from orch import adapters, config, health, procs, runs, runs_live, tickets, toolhold

AUTO = runs_live.AUTOMATION_BY
ME = "human:tester"
NAME = "claude"


@pytest.fixture
def tool(proj, monkeypatch, tmp_path):
    """The chosen helper tool with an answer the test sets: works (True, False, None) and found or not."""
    s = {"works": False, "found": True, "asked": 0}

    def ask(binary, recipe, **kw):
        s["asked"] += 1
        return s["works"], None

    monkeypatch.delenv("ORCH_NO_HEALTH_CHECK", raising=False)
    monkeypatch.setattr(health, "ask", ask)
    monkeypatch.setattr(health, "soon", lambda *a, **k: False)  # no background process
    monkeypatch.setattr(health, "connection_rows", lambda *a, **k: [])
    monkeypatch.setattr(health.shutil, "which", lambda b, **k: f"/x/{b}" if s["found"] else None)
    monkeypatch.setattr(adapters, "find_binary", lambda b: f"/x/{b}" if s["found"] and b else None)
    config.set_key(proj, "workspace", "agent", NAME)
    return s


@pytest.fixture
def went(proj, monkeypatch):
    """Starts that got past the hold: the claim is where a start becomes real."""
    out = []

    def claim(root, tid, by, *a, **k):
        out.append((tid, by))
        runs_live.leave_line(root, tid)
        raise runs.Refused("claimed (the test ends here)")

    monkeypatch.setattr(runs, "claim_routed", claim)
    monkeypatch.setattr(runs_live, "available", lambda a: False)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_load", lambda: (0.1, 8))  # ORCH-4929: the one rule for a busy computer
    return out


def _start(proj, tid, by=AUTO, **kw):
    try:
        runs.start(proj, tid, by, mode="oneshot", **kw)
    except runs.Busy as e:
        return e
    except runs.Refused as e:
        assert "claimed" in str(e), e
        return None


def _line(proj):
    return [t for t, _ in runs_live.waiting_line(proj)]


def test_a_signed_out_tool_holds_an_automatic_start_in_line(proj, new_ticket, tool, went):
    tid = new_ticket("Send the report")
    e = _start(proj, tid)
    assert e is not None and e.extra["pending"] is True and "is not signed in yet" in e.extra["held"]
    assert went == [] and _line(proj) == [tid]
    assert "is not signed in yet" in runs_live.line_hold(proj, tid)  # run status and Home say why
    said = [h["text"] for h in tickets.load(proj, tid)["history"] if "No helper started" in h["text"]]
    assert len(said) == 1
    _start(proj, tid)  # due again: one place, said once
    said = [h["text"] for h in tickets.load(proj, tid)["history"] if "No helper started" in h["text"]]
    assert len(said) == 1 and _line(proj) == [tid]


def test_a_persons_own_start_is_never_held(proj, new_ticket, tool, went):
    tid = new_ticket("Mine")
    assert _start(proj, tid, by=ME) is None
    assert went == [(tid, ME)]


@pytest.mark.parametrize("works", [True, None])
def test_a_tool_that_works_or_gives_no_clear_answer_starts_as_before(proj, new_ticket, tool, went, works):
    tool["works"] = works
    tid = new_ticket("Go")
    assert _start(proj, tid) is None and went == [(tid, AUTO)]


def test_a_missing_tool_holds_too_and_is_not_asked(proj, new_ticket, tool, went):
    tool["found"] = False
    tid = new_ticket("Go")
    e = _start(proj, tid)
    assert "is not found on this computer" in e.extra["held"] and tool["asked"] == 0 and went == []


def test_the_saved_answer_is_used_and_nothing_is_asked_again(proj, new_ticket, tool, went):
    tool["works"] = True
    health.check(proj)
    n = tool["asked"]
    assert _start(proj, new_ticket("Go")) is None
    assert tool["asked"] == n


def test_it_goes_on_by_itself_after_the_sign_in(proj, new_ticket, tool, went):
    tid = new_ticket("Go")
    _start(proj, tid)
    assert toolhold.release(proj, look=True) == [] and went == [] and _line(proj) == [tid]
    tool["works"] = True
    toolhold.release(proj, look=True)  # the automation host, once a minute
    assert went == [(tid, AUTO)]
    toolhold.release(proj, look=True)
    assert went == [(tid, AUTO)]  # once
    assert not toolhold._mark(proj).exists()


def test_it_goes_on_after_any_login_check_and_after_an_install(proj, new_ticket, tool, went):
    tool["found"] = False
    tid = new_ticket("Go")
    _start(proj, tid)
    tool.update(found=True, works=True)
    health.check(proj)
    assert went == [(tid, AUTO)]


def test_a_ticket_that_waits_for_something_else_keeps_its_wait(proj, new_ticket, tool, went):
    tid = new_ticket("Go")
    tickets.wait(proj, tid, None, "external:the other workspace", ME)
    before = tickets.load(proj, tid)["waiting_on"]
    _start(proj, tid, text="The other workspace answered: yes")
    assert tickets.load(proj, tid)["waiting_on"] == before
    items = [i for i in runs.undelivered(proj, tid) if i.get("via") == "slots"]
    assert [i["text"] for i in items] == ["The other workspace answered: yes"]


def test_nothing_held_looks_at_nothing(proj, tool):
    assert toolhold.release(proj, look=True) == [] and tool["asked"] == 0


def test_a_custom_command_is_never_held(proj, new_ticket, tool, went):
    config.add_agent(proj, "mine", f"{shlex.quote(sys.executable)} -c pass {{prompt}}", approve=True)
    assert _start(proj, new_ticket("Go"), agent="mine") is None and len(went) == 1


def test_the_automations_own_start_command_is_held(proj, run, new_ticket, tool, went):
    """What the automation add-on really runs: `orch run start <id> --by agent:automation`."""
    tid = new_ticket("Every morning")
    code, out, err = run("run", "start", tid, "--json", "--by", AUTO, "--mode", "oneshot")
    assert json.loads(out)["pending"] is True and went == [] and _line(proj) == [tid], (code, err)


def test_the_look_of_the_automation_host(proj, run, new_ticket, tool, went):
    tid = new_ticket("Go")
    _start(proj, tid)
    tool["works"] = True
    assert run("doctor", "soon", "--json")[0] == 0
    assert went == [(tid, AUTO)]


def _item(proj, tid):
    return next(i for i in runs.undelivered(proj, tid) if i.get("via") == "slots")


def test_the_mode_is_settled_before_it_waits(proj, new_ticket, tool, went):
    tid = new_ticket("Go")
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, AUTO)  # no mode named; no live session is possible here
    assert _item(proj, tid)["start"]["mode"] == "oneshot"


def test_the_model_the_start_named_waits_with_it(proj, new_ticket, tool, went):
    """ORCH-5395: a start held for its tool keeps the model it asked for (the security review's)."""
    tid = new_ticket("Go")
    assert _start(proj, tid, model="opus") is not None
    assert _item(proj, tid)["start"]["model"] == "opus"


@pytest.mark.parametrize("broken", ["lock", "check"])
def test_trouble_while_asking_never_loses_the_start(proj, new_ticket, tool, went, monkeypatch, broken):
    tid = new_ticket("Go")
    if broken == "lock":
        import contextlib

        real = procs.file_lock

        def lock(path, *a, **k):  # only the tool's own lock is never free
            return contextlib.nullcontext(False) if path.name == "tool-ask.lock" else real(path, *a, **k)

        monkeypatch.setattr(procs, "file_lock", lock)
    else:
        monkeypatch.setattr(health, "check", lambda *a, **k: 1 / 0)
    assert _start(proj, tid) is None and went == [(tid, AUTO)]


def test_a_place_in_line_for_another_reason_asks_no_tool(proj, new_ticket, tool, went):
    health.check(proj)
    n, tid = tool["asked"], new_ticket("Full")
    runs_live._queue_for_slot(proj, tid, AUTO, "x", start=runs_live.again("oneshot"))
    toolhold.note(proj)
    assert toolhold.item_why(proj, _item(proj, tid)) is None
    assert toolhold.release(proj, look=True) == [] and tool["asked"] == n
    assert not toolhold._mark(proj).exists()


def test_a_start_that_comes_while_the_mark_goes_keeps_it(proj, new_ticket, tool, went, monkeypatch):
    tid = new_ticket("Go")
    _start(proj, tid)
    real, looks = toolhold._held, []

    def held(root):
        looks.append(1)
        return [] if len(looks) == 1 else real(root)  # the first look was just before it came

    monkeypatch.setattr(toolhold, "_held", held)
    toolhold.release(proj)
    assert toolhold._mark(proj).exists() and _line(proj) == [tid]


def test_asking_one_tool_leaves_the_other_checks_due(proj, new_ticket, tool, went):
    _start(proj, new_ticket("Go"))
    assert tool["asked"] == 1 and health.due(proj)  # the full check still comes in the background
    health.check(proj)
    assert not health.due(proj)
    health.check(proj, only=health.helper_recipes()[0]["name"])
    assert not health.due(proj)


def test_with_the_checks_off_a_missing_tool_holds_nothing(proj, new_ticket, tool, went, monkeypatch):
    """The other tests start faked helpers on computers without the tool: those starts never wait."""
    tool["found"] = False
    monkeypatch.setenv("ORCH_NO_HEALTH_CHECK", "1")
    tid = new_ticket("Go")
    assert _start(proj, tid) is None and went == [(tid, AUTO)] and tool["asked"] == 0

"""Bugs found by reading (fourth round, ORCH-5134): each test fails on develop without its fix."""

from test_flow import (
    ask_stop,
    autopilot_order,
    change_file,
    core,
    edit,
    finish_crew,
    run_proposal,
    started,
    stop_file,
    waiting_stop,
)
from test_watch import _clock, runs

from orch_factory import watch
from orch_factory.store import Store


def test_the_standstill_limit_holds_while_the_woken_manager_works(ws, run, monkeypatch):
    """The count started again as soon as the woken manager worked for a moment: an order nobody could move on
    started its manager every few minutes, without an end, instead of STILL_MAX times."""
    now = _clock(monkeypatch)
    order, _ = started(ws, run)
    watch.once(ws)
    run("next", order)
    for _ in range(watch.STILL_MAX + 3):
        edit(ws, order, lambda t: t.update(status="ready"))
        watch.once(ws)
        now[0] += watch.STILL_AGAIN
        watch.once(ws)
        edit(ws, order, lambda t: t.update(status="active"))  # the woken manager works, then ends
        now[0] += 60
        watch.once(ws)
    assert len(runs(ws)) == 1 + watch.STILL_MAX
    assert watch.stuck(Store(ws)) == {order}


def test_a_change_accepted_after_continue_still_gets_its_tasks_done(ws, run):
    """The stop and a change were both open. Continue closed the stage, so the tasks of the change the person then
    accepted were never started."""
    order, stop = waiting_stop(ws, run)
    change = run("change", order, "--file", "-", data=change_file())["question"]
    core(ws, "answer", order, stop, "Continue", "--by", "human:anna")
    core(ws, "answer", order, change, "Accept", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "start-crew" and step["stage"] == "build"
    assert [t["slug"] for t in step["tasks"]] == ["waitlist"]
    finish_crew(ws, run, order, "waitlist")
    assert run("next", order)["step"] == "stop"  # the person has not seen the new part yet
    again = ask_stop(ws, run, order, "build")
    core(ws, "answer", order, again, "Continue", "--by", "human:anna")
    assert run("next", order)["stage"] == "ship"


def test_own_words_at_a_stop_reach_the_helper(ws, run):
    """Words of the person's own instead of a button were read as no answer: the same stop was asked again."""
    order, stop = waiting_stop(ws, run)
    core(ws, "answer", order, stop, "Make the button green", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "work" and step["comments"] == ["Make the button green"]


def test_what_should_change_reaches_the_helper_and_never_counts_as_a_yes(ws, run):
    """ORCH-6916: the card's field sends "Send back: <words>"; the helper reads the words only."""
    order, stop = waiting_stop(ws, run)
    core(ws, "answer", order, stop, "Send back: continue", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "work" and step["comments"] == ["continue"]


def test_own_words_on_start_reach_the_helper_and_start_nothing(ws, run):
    order = run("idea", "Booking page")["order"]
    q = run("propose", order, "--file", "-", data=run_proposal())["question"]
    core(ws, "answer", order, q, "Leave out the waiting list", "--by", "human:anna")
    step = run("next", order)
    assert step["step"] == "edit" and step["comments"] == ["Leave out the waiting list"]


def test_a_stop_a_person_took_back_is_no_word_to_the_helper(ws, run):
    order, stop = waiting_stop(ws, run)
    core(ws, "ask", order, "Not needed", "--take-back", stop, "--by", "human:anna")
    assert run("next", order)["step"] == "stop"


def test_the_same_stop_file_is_asked_again_after_autopilot_sent_it_back(ws, run):
    """Core knows no answer to a stop the autopilot decided, so the old question counted as still open: the order
    named it again and asked nothing."""
    autopilot_order(ws, run)
    order, stop = waiting_stop(ws, run, {"title": "Wording", "tag": "routine"})
    run("decide", order, stop, "--answer", "Send back", "--why", "Not our words")
    assert run("next", order)["step"] == "work"
    same = stop_file("build", {"title": "Wording", "tag": "routine"})
    new = run("stop", order, "--file", "-", data=same)["question"]
    assert new != stop
    assert run("next", order)["step"] == "wait"
    assert run("stop", order, "--file", "-", data=same)["question"] == new  # an open one is not asked twice

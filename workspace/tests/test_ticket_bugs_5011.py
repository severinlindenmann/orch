"""ORCH-5011: six bugs in tickets, waits and questions, found by reading. Each test failed before its fix."""

import json

import pytest

from orch import parked, review, tickets

FAR = "9999-12-31T23:59:59-05:00"  # in UTC this is year 10000: no date Python can hold


def _ask(run, tid, *args):
    code, out, err = run("ask", tid, *args, "--json", "--by", "agent:x")
    assert code == 0, out + err
    return json.loads(out)


# 1 -------------------------------------------------------------------------------------------------------


def test_an_early_year_keeps_four_digits():
    assert tickets.parse_time("0500-01-01T00:00:00Z") == "0500-01-01T00:00:00Z"


@pytest.mark.parametrize("when", [FAR, "0001-01-01T00:00:00+05:00"])
def test_a_time_no_calendar_holds_is_refused_in_plain_words(proj, run, new_ticket, when):
    tid = new_ticket()
    code, _, err = run("wait", tid, "--until", when, "--by", "agent:x")
    assert code == 2 and "is not a time" in err
    assert tickets.load(proj, tid)["status"] != "waiting"
    code, _, err = run(
        "ask", tid, "Which?", "--option", "a", "--option", "b", "--due", when, "--by", "agent:x"
    )
    assert code == 2 and "is not a time" in err
    assert tickets.load(proj, tid)["questions"] == []


# 2 -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wait",
    [{"kind": "time", "until": 5}, {"kind": "time", "until": "2099-01-05T08:00:00Z", "ref": 5}],
)
def test_a_patched_wait_that_is_not_text_is_refused_in_plain_words(proj, run, new_ticket, wait):
    tid = new_ticket()
    rev = str(tickets.load(proj, tid)["revision"])
    patch = json.dumps({"status": "waiting", "waiting_on": wait})
    code, _, err = run("ticket", "patch", tid, "--if-revision", rev, patch, "--by", "human:tester")
    assert code == 2 and err.startswith("Refused:")
    assert tickets.load(proj, tid)["status"] != "waiting"


# 3 -------------------------------------------------------------------------------------------------------


def test_a_helper_never_closes_a_draft_card_in_the_conversation(proj, run, new_ticket):
    tid = new_ticket()
    (proj / "draft.md").write_text("# One\n\nfirst words\n", encoding="utf-8")
    q = _ask(
        run, tid, "Is this text right?", "--draft", "The text", "--file", "draft.md", "--then", "I send it"
    )
    code, _, err = run("ask", tid, "They said it is fine", "--in-conversation", q["id"], "--by", "agent:x")
    assert code == 2 and "Only a person picks a draft" in err
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None


def test_a_helper_never_closes_a_run_card_in_the_conversation(proj, run, new_ticket):
    from orch import runcard

    tid = new_ticket()
    q = _ask(run, tid, "Turn the Reviewer on?", "--run", "orch config set workflow.reviewer on")
    assert q["card"]["kind"] == "run"
    code, _, err = run("ask", tid, "I ran it", "--in-conversation", q["id"], "--by", "agent:x")
    assert code == 2 and runcard.OK_REFUSAL in err
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None


# 4 -------------------------------------------------------------------------------------------------------


def _waiting_epic(proj, run, new_ticket):
    epic, kid = new_ticket("Epic"), new_ticket("Kid")
    assert run("ticket", "edit", kid, "--parent", epic, "--by", "human:tester")[0] == 0
    assert run("ticket", "status", epic, "review", "--by", "agent:x")[0] == 0
    assert tickets.waits_for_kids(tickets.load(proj, epic))
    return epic, kid


def test_an_epic_goes_on_when_its_last_open_sub_ticket_is_taken_out(proj, run, new_ticket):
    epic, kid = _waiting_epic(proj, run, new_ticket)
    assert run("ticket", "edit", kid, "--parent", "", "--by", "human:tester")[0] == 0
    t = tickets.load(proj, epic)
    assert (t["status"], t["waiting_on"]) == ("review", None)
    assert t["history"][-1]["text"] == tickets.KIDS_DONE


def test_an_epic_goes_on_when_its_last_open_sub_ticket_moves_to_another(proj, run, new_ticket):
    epic, kid = _waiting_epic(proj, run, new_ticket)
    other = new_ticket("Other epic")
    assert run("ticket", "edit", kid, "--parent", other, "--by", "human:tester")[0] == 0
    assert tickets.load(proj, epic)["status"] == "review"
    assert tickets.load(proj, other)["status"] != "review"


def test_an_epic_keeps_waiting_while_another_sub_ticket_is_open(proj, run, new_ticket):
    epic, kid = _waiting_epic(proj, run, new_ticket)
    second = new_ticket("Second kid")
    assert run("ticket", "edit", second, "--parent", epic, "--by", "human:tester")[0] == 0
    assert run("ticket", "edit", kid, "--parent", "", "--by", "human:tester")[0] == 0
    assert tickets.waits_for_kids(tickets.load(proj, epic))


# 5 -------------------------------------------------------------------------------------------------------


def test_a_ticket_held_for_a_sign_in_keeps_its_open_question_in_sight(proj, run, new_ticket):
    tid = new_ticket()
    _ask(run, tid, "Which?", "--option", "a", "--option", "b")
    second = _ask(run, tid, "And which of these?", "--option", "c", "--option", "d")
    assert run("answer", tid, "q1", "a", "--by", "human:tester")[0] == 0
    # the answer would start the helper, its tool is signed out: runs_live._start_for_answer
    assert tickets.wait_for_signin(proj, tid, "Claude is signed out. Sign in: orch login claude", "orch")
    t = tickets.load(proj, tid)
    assert t["waiting_on"]["signin"] is True
    assert parked.why(t) is None  # it needs the person (a sign-in): not parked
    assert [c["key"] for c in review.stack(proj) if c["ticket"] == tid] == [second["id"]]
    code, out, _ = run("needs")
    assert code == 0 and "And which of these?" in out and "parked" not in out


# 6 -------------------------------------------------------------------------------------------------------


def test_a_card_asked_again_after_its_draft_changed_is_a_new_card(proj, run, new_ticket):
    tid = new_ticket()
    draft = proj / "draft.md"
    args = ("Is this text right?", "--draft", "The text", "--file", "draft.md", "--then", "I send it")
    draft.write_text("# One\n\nfirst words\n", encoding="utf-8")
    first = _ask(run, tid, *args)
    assert _ask(run, tid, *args)["id"] == first["id"]  # the same card is still not asked twice
    draft.write_text("# Two\n\nbetter words\n", encoding="utf-8")
    again = _ask(run, tid, *args)
    assert again["id"] != first["id"]
    assert "better words" in json.dumps(again["card"]) and "first words" not in json.dumps(again["card"])
    assert [q["id"] for q in tickets.load(proj, tid)["questions"]] == [first["id"], again["id"]]

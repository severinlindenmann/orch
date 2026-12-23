"""Scratch proof tests (questions, cards, waits). Each asserts the correct behaviour."""

import json
import time
from datetime import UTC, datetime, timedelta

from orch import askwhen, attention, cardcontext, needs, startask, tickets


def _path(proj, tid):
    return next((proj / ".orch" / "tickets").rglob(f"{tid}.json"))


def _edit(proj, tid, fn):
    p = _path(proj, tid)
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d), encoding="utf-8")


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ask_due(run, tid):
    due = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    code, out, err = run(
        "ask", tid, "Send it now?", "--option", "Yes", "--option", "No", "--recommend", "Yes",
        "--due", due, "--by", "agent:helper",
    )  # fmt: skip
    assert code == 0, out + err


def test_week_answered_in_time_is_not_a_missed_deadline(proj, run, new_ticket):
    tid = new_ticket()
    _ask_due(run, tid)
    code, out, err = run("answer", tid, "q1", "Yes", "--by", "human:lea")
    assert code == 0, out + err
    w = attention.week(proj, now=datetime.now(UTC) + timedelta(days=3))
    assert w["missed_deadlines"] == 0


def test_week_taken_back_in_time_is_not_a_missed_deadline(proj, run, new_ticket):
    tid = new_ticket()
    _ask_due(run, tid)
    code, out, err = run("ask", tid, "--take-back", "q1", "no longer needed", "--by", "agent:helper")
    assert code == 0, out + err
    w = attention.week(proj, now=datetime.now(UTC) + timedelta(days=3))
    assert w["missed_deadlines"] == 0


def test_needs_does_not_offer_orch_answer_for_a_draft_card(proj, run, new_ticket):
    tid = new_ticket()
    (proj / "offer.md").write_text("The offer.\n", encoding="utf-8")
    code, out, err = run(
        "ask", tid, "Send this offer?", "--draft", "The offer", "--file", "offer.md",
        "--then", "I send it", "--by", "agent:helper",
    )  # fmt: skip
    assert code == 0, out + err
    text = run("needs")[1]
    if "you answer: orch answer" in text:  # the suggested command must work
        code, out, err = run("answer", tid, "q1", "OK", "--by", "human:lea")
        assert code == 0, "orch needs suggests a command that is refused: " + err


def test_needs_survives_a_time_wait_without_until(proj, run, new_ticket):
    tid = new_ticket()
    _edit(proj, tid, lambda d: d.update(status="waiting", waiting_on={"kind": "time", "ref": "Monday"}))
    code, out, err = run("needs")
    assert code == 0, err


def test_hold_takes_the_new_wake_time(proj, run, new_ticket):
    tid = new_ticket()
    startask.hold(proj, tid, startask.Wait("usage", "Limit reached.", "2020-01-01T08:00:00Z"))
    startask.hold(proj, tid, startask.Wait("usage", "Limit reached.", "2999-01-01T08:00:00Z"))
    assert tickets.load(proj, tid)["waiting_on"]["until"] == "2999-01-01T08:00:00Z"


def test_ask_when_file_with_bom_keeps_the_first_rule(proj, run):
    run("init")
    askwhen.path(proj).write_bytes(b"\xef\xbb\xbf- Never email customers\r\n- Costs money\r\n")
    assert askwhen.read(proj)["lines"] == ["Never email customers", "Costs money"]


def test_a_status_click_after_the_comment_is_not_newer_words(proj, run, new_ticket):
    tid = new_ticket()
    time.sleep(1.1)  # the line's time stamp must be its own
    tickets.apply_op(
        proj, tid, lambda t: tickets.add_history(t, "human:lea", "Keep Windows 10."), by="human:lea"
    )
    at = tickets.load(proj, tid)["history"][-1]["at"]
    time.sleep(1.1)
    code, out, err = run("ticket", "status", tid, "ready", "--by", "human:lea")
    assert code == 0, out + err
    t = tickets.load(proj, tid)
    said = cardcontext.quote(proj, t, f"history:{at}")
    assert cardcontext.check(proj, t, said) is None


def test_needs_survives_hand_edited_card(proj, run, new_ticket):
    tid = new_ticket()
    run("ask", tid, "Send it?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--by", "agent:h")
    _edit(proj, tid, lambda d: d["questions"][0].update(card="see above"))
    assert needs.core_rows(proj)

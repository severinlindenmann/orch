"""ORCH-4700: a sentence becomes a task the owner confirms; a new workspace gets a proposal it can change;
enough yes answers the Manager offers to do one action alone; one no or Undo starts the count again."""

from datetime import datetime

import pytest

from orch import (
    config,
    managerearn,
    managerrights,
    managerruns,
    managerservice,
    managertasks,
    managerview,
    tickets,
)
from orch.errors import Refused

ME = "human:t"


@pytest.fixture
def on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, True, ME)
    return proj


def _at(*a):
    return datetime(*a).timestamp()


@pytest.mark.parametrize(
    "sentence, when, may, model",
    [
        ("Every Friday, tell me which tickets nobody touched", "week:4:08:00", "tell", "auto"),
        ("On the first of the month, list customers without an answer", "month:1:08:00", "tell", "auto"),
        ("Every day at 15:30 check the links carefully", "day:15:30", "ask", "big"),
        ("Every 30 minutes move urgent tickets up", "every:30", "ask", "auto"),
        ("Sort new requests", "day:08:00", "ask", "auto"),
        ("Jeden Montag um 9 Uhr sag mir was fällig ist", "week:0:09:00", "tell", "auto"),
        ("Do it by yourself on mondays in the evening", "week:0:18:00", "ask", "auto"),  # never alone
    ],
)
def test_a_sentence_becomes_the_form(sentence, when, may, model):
    f = managertasks.read(sentence)
    assert (f["when"], f["may"], f["model"], f["what"]) == (when, may, model, sentence)
    assert f["choices"][0] == {"id": when, "words": f["when_words"]}


def test_only_the_owner_adds_and_a_line_by_hand_does_nothing(on, monkeypatch):
    d = managertasks.add(on, "Every day at 08:00, tell me what is due", "day:08:00", "tell", "auto", ME)
    task = managerservice.find(on, d["id"])
    assert task.title == "Tell me what is due" and managerrights.level(on, task) == "tell"
    assert d["id"] in managerservice.tasks(on)
    with pytest.raises(Refused):
        managertasks.add(on, "Delete everything", "day:08:00", "alone", "auto", "agent:claude")
    config.set_key(on, "manager", "own_abcdef", '{"what":"x","when":"day:08:00","model":"auto","since":1}')
    assert [s["id"] for s in managertasks.specs(on)] == [d["id"]]
    managertasks.remove(on, d["id"], ME)
    assert managertasks.specs(on) == [] and managerservice.find(on, d["id"]) is None


def test_it_runs_when_its_time_has_come_and_tells(on, monkeypatch):
    d = managertasks.add(
        on, "Every day at 08:00, tell me what is due", "day:08:00", "tell", "small", ME,
        now=_at(2026, 12, 26, 9),
    )  # fmt: skip
    check = managerservice.find(on, d["id"]).check
    assert check(on, _at(2026, 12, 26, 10)) == []  # today's time was before it was added
    assert check(on, _at(2026, 12, 27, 8, 1))
    asked = []

    def ask(root, text, model=None):
        asked.append((text, model))
        return '{"wishes": [{"action": "tell", "say": "Send the offer: due Monday"}], "sure": false}', 0.01

    monkeypatch.setattr(managerruns.inbox_suggest, "ask", ask)
    from orch import managercost

    managercost.set_limit(on, 5, ME)
    entry = managerservice.look(on, d["id"], "clock", _at(2026, 12, 27, 8, 1))
    assert [(r["how"], r["text"]) for r in entry["did"]] == [("note", "Send the offer: due Monday")]
    assert [m for _, m in asked] == ["haiku"] and "tell me what is due" in asked[0][0]
    assert check(on, _at(2026, 12, 27, 12)) == []  # once a day
    assert managerservice.look(on, d["id"], "you", _at(2026, 12, 27, 12))["count"] == 1  # "Look now"


def test_a_new_workspace_gets_a_proposal_it_can_change(on):
    for title in ("Offer for a customer", "Invoice for the new client"):
        tickets.create(on, title, ME)
    p = managertasks.proposal(on)
    assert p["kind"] == "office" and {s["id"] for s in p["sets"]} == set(managertasks.SETS)
    added = managertasks.set_up(on, "office", [(1, "ask"), (3, "off")], ME)
    levels = [managerrights.level(on, d["id"]) for d in added]
    assert levels == ["ask", "off"] and managertasks.proposal(on) is None
    for d in added:
        managertasks.remove(on, d["id"], ME)
    assert managertasks.proposal(on) is None  # answered once


def test_no_thanks_ends_the_proposal(on):
    assert managertasks.set_up(on, "none", [], ME) == [] and managertasks.proposal(on) is None


def _yes(root, task, answer=None):
    """One question of the task on a new ticket, answered."""
    n = len(tickets.list_all(root))
    t = tickets.create(root, f"Price list {n}", ME)
    wish = {"action": "ready", "ticket": t["key"], "why": "Only 1 is ready."}
    rows = managerrights.handle(root, task, [wish], outside=False)
    if rows[0]["how"] != "asked":
        return rows[0], t
    q = next(q for q in tickets.load(root, t["id"])["questions"] if q["answer"] is None)
    tickets.answer(root, t["id"], q["id"], answer or q["options"][0], ME, "cli", person=True)
    return rows[0], t


def _state(root, task="low"):
    return [(r["action"], r["state"]) for r in managerearn.rows(root, managerservice.find(root, task))]


def test_the_offer_appears_after_enough_yes_and_a_no_starts_again(on):
    managerrights.set_level(on, "low", "ask", ME)
    for _ in range(managerearn.NEEDED - 1):
        _yes(on, "low")
    assert _state(on) == []
    with pytest.raises(Refused):
        managerearn.allow(on, "low", "ready", True, ME)
    _yes(on, "low", "Not now")
    assert managerearn.count(on, "low", "ready") == 0
    for _ in range(managerearn.NEEDED):
        _yes(on, "low")
    assert _state(on) == [("ready", "offer")]
    row = next(t for t in managerview.view(on)["tasks"] if t["id"] == "low")
    assert row["earned"][0]["yes"] == managerearn.NEEDED
    with pytest.raises(Refused):
        managerearn.allow(on, "low", "ready", True, "agent:claude")
    managerearn.allow(on, "low", "ready", True, ME)
    row, t = _yes(on, "low")
    assert row["how"] == "alone" and tickets.load(on, t["id"])["status"] == "ready"
    managerrights.undo(on, _keep(on, row), ME)
    assert _state(on) == [] and _yes(on, "low")[0]["how"] == "asked"


def _keep(root, row):
    managerservice.note(root, {"why": "clock", "task": row["task"], "did": [row]})
    return row["id"]


def test_never_for_what_always_asks(on):
    managerrights.set_level(on, "low", "ask", ME)
    for n in range(managerearn.NEEDED + 1):
        t = tickets.create(on, f"Deploy to production {n}", ME)
        managerrights.handle(on, "low", [{"action": "ready", "ticket": t["key"]}], outside=False)
        q = tickets.load(on, t["id"])["questions"][-1]
        tickets.answer(on, t["id"], q["id"], q["options"][0], ME, "cli", person=True)
    assert managerearn.count(on, "low", "ready") == 0 and _state(on) == []


def test_setting_the_task_takes_an_earned_permission_back(on):
    managerrights.set_level(on, "low", "ask", ME)
    for _ in range(managerearn.NEEDED):
        _yes(on, "low")
    managerearn.allow(on, "low", "ready", True, ME)
    managerrights.set_level(on, "low", "ask", ME)
    assert not managerearn.granted(on, "low", "ready") and managerearn.count(on, "low", "ready") == 0


def test_the_cli_reads_adds_lists_proposes_and_removes(proj, run, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    code, out, _ = run("manager", "read", "Every Friday, tell me what is open")
    assert code == 0 and "Every Friday at 08:00" in out and "Tells me" in out
    assert run("manager", "set-up", "quiet", "1:ask", "--by", ME)[0] == 0
    code, out, _ = run("manager", "add", "--what=- sort new requests", "--may", "ask", "--by", ME)
    assert code == 0 and "Asks first" in out
    ids = [s["id"] for s in managertasks.specs(proj)]
    assert len(ids) == 2 and ids[0] in run("manager", "tasks")[1]
    assert run("manager", "earned")[1].startswith("Nothing is offered yet.")
    assert "Task added by" in run("manager", "record")[1]
    assert run("manager", "remove", ids[0], "--by", ME)[0] == 0
    assert run("manager", "add", "--what=x y", "--by", "agent:claude")[0] == 2


def test_a_no_takes_the_permission_back_also_when_the_file_line_was_changed(on):
    managerrights.set_level(on, "low", "ask", ME)
    for _ in range(managerearn.NEEDED):
        _yes(on, "low")
    managerearn.allow(on, "low", "ready", True, ME)
    config.set_key(on, "manager", "alone_low_ready", False)  # by hand
    managerearn.reset(on, "low", "ready")
    config.set_key(on, "manager", "alone_low_ready", True)  # and back
    assert not managerearn.granted(on, "low", "ready")

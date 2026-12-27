"""ORCH-5833: a card that a person's click acts on (a command, a merge, a workspace to add) says so when it
came with files from another computer. The mark is this computer's own record, never part of the ticket or
its digest."""

from orch import arrived, review, tickets

ME = "human:me"


def _q(qid="q1", **more):
    return {"id": qid, "text": "Run it?", "options": [], "answer": None, **more}


def _card(qid="q1", command="orch config list"):
    return _q(qid, card={"kind": "run", "title": "Run it", "run": {"command": command, "class": "orch"}})


def test_a_new_card_is_marked_and_a_card_of_this_computer_is_not(tmp_path):
    arrived.note(
        tmp_path, "t_abc123", {"questions": [_card("q1")]}, {"questions": [_card("q1"), _card("q2")]}
    )
    assert arrived.words(tmp_path, "t_abc123", _card("q1")) is None
    assert arrived.words(tmp_path, "t_abc123", _card("q2")) == arrived.WORDS
    assert arrived.words(tmp_path, "t_other1", _card("q2")) is None


def test_a_card_changed_on_the_other_computer_is_marked_and_a_later_one_made_here_is_not(tmp_path):
    arrived.note(tmp_path, "t_abc123", {"questions": [_card()]}, {"questions": [_card(command="orch stop")]})
    assert arrived.words(tmp_path, "t_abc123", _card(command="orch stop")) == arrived.WORDS
    assert arrived.words(tmp_path, "t_abc123", _card(command="orch start")) is None


def test_the_three_kinds_and_nothing_else(tmp_path):
    merge = _q("q2", action={"merge": "https://example.org/pull/1", "head": "a" * 40})
    add = _q("q3", action={"add_workspace": "anna"})
    answered = {**_card("q5"), "answer": "Yes"}
    arrived.note(
        tmp_path, "t_abc123", None, {"questions": [_card(), merge, add, _q("q4"), answered, None, 3]}
    )
    said = [
        arrived.words(tmp_path, "t_abc123", q) is not None for q in (_card(), merge, add, _q("q4"), answered)
    ]
    assert said == [True, True, True, False, False]


def test_a_broken_record_or_ticket_marks_nothing_and_stops_nothing(tmp_path):
    for doc in (None, [], {"questions": "x"}):
        arrived.note(tmp_path, "t_abc123", doc, doc)
    arrived.path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    arrived.path(tmp_path).write_text("not json")
    assert arrived.words(tmp_path, "t_abc123", _card()) is None
    arrived.note(tmp_path, "t_abc123", None, {"questions": [_card()]})
    assert arrived.words(tmp_path, "t_abc123", _card()) == arrived.WORDS


def test_the_record_stays_small(tmp_path, monkeypatch):
    monkeypatch.setattr(arrived, "KEEP", 3)
    arrived.note(tmp_path, "t_abc123", None, {"questions": [_card(f"q{i}") for i in range(5)]})
    assert [arrived.words(tmp_path, "t_abc123", _card(f"q{i}")) is None for i in range(5)] == [True] * 2 + [
        False
    ] * 3


def test_review_and_its_list_say_it(proj, run):
    tid = tickets.create(proj, "Home layout", ME)["id"]
    card, shown = review.prepare_card(
        proj,
        tid,
        {"kind": "run", "title": "List it", "then": "It lists.", "run": {"command": "orch config list"}},
    )
    _, q = tickets.ask(proj, tid, "Run it?", [], None, "agent:claude", card=card, shown=shown)
    [row] = review.stack(proj)
    assert "arrived" not in row
    assert "another computer" not in run("review", "list")[1]
    arrived.note(proj, tid, None, tickets.load(proj, tid))
    [now] = review.stack(proj)
    assert now["arrived"] == arrived.WORDS
    assert now["digest"] == row["digest"] == tickets.question_digest(q)
    assert "(came from another computer)" in run("review", "list")[1]

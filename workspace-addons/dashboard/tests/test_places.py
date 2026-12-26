"""ORCH-4985: where a ticket stands in the Tickets list. The core's rule and the page's (tests/tickets_places.test.js)
give the same place for the same cases, and the list's numbers are the Queue tab's."""

import json
from pathlib import Path

from orch import standing

from orch_dashboard import data, queueview

CASES = json.loads((Path(__file__).parent / "places.json").read_text(encoding="utf-8"))


def _row(t):
    return {**t, "stands": standing.facts(t)}


def test_the_core_places_every_case():
    got = {c["name"]: standing.place(_row(c["ticket"]), c["busy"]) for c in CASES}
    assert got == {c["name"]: c["place"] for c in CASES}


def test_a_list_row_says_where_it_stands_after_its_links_are_cut():
    t = {**next(c for c in CASES if c["place"] == "built")["ticket"], "history": [], "questions": []}
    data.add_stands([t])
    row = data.slim_row(t)
    assert "refs" not in row and row["stands"] == {"pull": 7, "built": True}


def test_a_wait_that_cannot_end_names_the_backlog_ticket_and_only_changed_rows_are_new():
    a = {"id": "t_a", "key": "ORCH-1", "title": "Later", "status": "open"}
    b = {"id": "t_b", "key": "ORCH-2", "status": "waiting", "waiting_on": {"kind": "ticket", "ref": "ORCH-1"}}
    got = data.with_dead_ends([a, b])
    assert got[1]["held_by"] == {"id": "t_a", "key": "ORCH-1", "title": "Later"} and got[0] is a
    after = data.with_dead_ends([{**a, "status": "ready"}, got[1]])
    assert "held_by" not in after[1]


def test_the_numbers_are_the_queue_tabs():
    """The same tickets through the Queue tab's page data and through the list's places."""
    tickets = []
    for i, c in enumerate(c for c in CASES if c["place"] and not c["busy"]):
        tickets.append({**c["ticket"], "id": f"t_{i:06d}", "key": f"X-{i}"})
    rows = [
        {
            **{k: t.get(k) for k in ("id", "key", "title", "status", "waiting_on")},
            "question": "?" if t.get("questions") else None,
            "built": standing.built(t),
            "trouble": standing.pull_trouble(t),
            "reason": standing.wait_reason(t),
        }
        for t in tickets
    ]
    q = queueview.build({"now": 1.0, "settings": {}, "tickets": rows})
    places = {t["id"]: standing.place(_row(t)) for t in tickets}
    assert sorted(x["id"] for x in q["built"]) == sorted(i for i, p in places.items() if p == "built")
    busy = {x["id"] for x in q["waits"] if x["reason"] == "computer"}
    assert busy == {t["id"] for t in tickets if standing.facts(t).get("waits") == "computer"}
    assert q["backlog"] == sum(p == "open" for p in places.values())


PULL = [{"kind": "github-pr", "url": "https://github.com/o/r/pull/7", "status": "draft"}]


def test_a_built_ticket_a_person_sent_back_is_not_built_and_orch_s_own_start_is():
    t = _row({"id": "t_a", "status": "ready", "refs": PULL})
    assert standing.place(t) == "built" and standing.place(t, asked=True) == "ready"
    f = {"id": "t_a", "key": "X-1", "title": "T", "status": "ready", "built": True}
    for by_hand, n in ((False, 1), (True, 0)):
        line = [{"id": "t_a", "priority": "normal", "by_hand": by_hand}]
        assert len(queueview.build({"now": 1.0, "settings": {}, "tickets": [f], "line": line})["built"]) == n


def test_a_built_result_with_an_open_question_needs_the_person_on_both():
    t = _row({"id": "t_a", "status": "review", "refs": PULL, "questions": [{"id": "q1", "text": "?"}]})
    assert standing.place(t) == "needs"
    row = {"id": "t_a", "key": "X-1", "title": "T", "status": "review", "built": True, "question": "?"}
    assert queueview.build({"now": 1.0, "settings": {}, "tickets": [row]})["built"] == []


def test_a_question_counts_again_once_the_ticket_it_waited_for_is_finished():
    wait = {"kind": "ticket", "ref": "X-9", "on": "done"}
    t = {"id": "t_a", "status": "waiting", "waiting_on": wait, "questions": [{"id": "q1", "text": "?"}]}
    assert standing.place(t, status_of=lambda ref: "active") == "waiting"
    assert standing.place(t, status_of=lambda ref: "done") == "needs"

"""ORCH-5833: a card that came with the files of another computer says so here, and not where it was asked."""

from orch import arrived
from test_step import at, success, tracked
from test_two_machines import both, edit, load, machines  # noqa: F401 - a fixture


def _merge_card(qid="q1"):
    action = {"merge": "https://example.org/pull/1", "head": "a" * 40}
    q = {
        "id": qid,
        "text": "Merge it?",
        "options": ["Merge", "Not now"],
        "recommended": None,
        "action": action,
    }
    return {**q, "answer": None, "answered_by": None, "via": None}


def _says(root, qid="q1"):
    doc = load(root)
    return arrived.words(root, doc["id"], next(q for q in doc["questions"] if q["id"] == qid))


def test_a_card_says_it_came_only_where_it_was_not_asked(machines):  # noqa: F811
    a, b, _ = both(machines)
    edit(a, questions=[_merge_card()], updated_at=at(15))
    for root in (a, b, a):
        success(root)
    assert _says(a) is None and _says(b) == arrived.WORDS
    edit(b, questions=[*load(b)["questions"], _merge_card("q2")], updated_at=at(16))
    for root in (b, a, b):
        success(root)
    assert (_says(a, "q1"), _says(a, "q2")) == (None, arrived.WORDS)
    assert (_says(b, "q1"), _says(b, "q2")) == (arrived.WORDS, None)
    assert not any("arrived" in p for p in tracked(b))

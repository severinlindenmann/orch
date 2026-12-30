"""Same-worded questions of one ticket are one card (ORCH-5197, pick A of ORCH-5059): which ones join, and
which never do. The rule must never join two different questions."""

import pytest

from orch import jointcards, review, tickets

HOLD = "The security review of pull request #{} found a problem. Release anyway?"
OPTS = ["Keep waiting for the fix", "Release anyway"]


def _q(n, text, **kw):
    return {"id": f"q{n}", "text": text, "options": OPTS, "recommended": OPTS[0], "answer": None, **kw}


def _tag(*qs, kinds=None, attention=None):
    t = {"id": "t_aaaaaa", "key": "PIL-7", "questions": list(qs)}
    items = [
        {
            "ticket": "t_aaaaaa",
            "key": q["id"],
            "card_kind": {"kind": (kinds or {}).get(q["id"], "question")},
            "waits": {"group": "work"},
            "attention": {"group": (attention or {}).get(q["id"], "short")},
        }
        for q in qs
    ]
    return jointcards.tag(items, {"t_aaaaaa": t})


def _joined(*qs, **kw):
    return [bool(i.get("joint")) for i in _tag(*qs, **kw)]


def test_the_same_words_about_other_pull_requests_join_with_a_row_each():
    got = _tag(
        _q(1, HOLD.format(5903), facts=["Medium: a"]), _q(2, HOLD.format(5899)), _q(3, "Which colour?")
    )
    a, b, other = (i.get("joint") for i in got)
    assert other is None
    assert a["key"] == b["key"] and a["key"].startswith("t_aaaaaa:")
    assert (a["name"], b["name"], a["noun"]) == ("Pull request #5903", "Pull request #5899", "pull request")
    assert a["words"]["text"] == ["The security review of ", " found a problem. Release anyway?"]


def test_an_issue_a_ticket_and_an_address_can_be_the_thing_that_differs():
    issues = [i["joint"] for i in _tag(_q(1, "Close issue #4 now?"), _q(2, "Close issue #5 now?"))]
    assert [(j["name"], j["noun"]) for j in issues] == [
        ("GitHub issue #4", "GitHub issue"),
        ("GitHub issue #5", "GitHub issue"),
    ]
    shared = _tag(_q(1, "Close PIL-4 for issue #9?"), _q(2, "Close PIL-5 for issue #9?"))
    assert shared[0]["joint"]["words"]["text"] == ["Close ", " for GitHub issue #9?"]
    assert _tag(_q(1, "Drop PIL-4?"), _q(2, "Drop PIL-5?"))[1]["joint"]["name"] == "PIL-5"
    url = "Look at https://github.com/a/{}/pull/{} first?"
    got = _tag(_q(1, url.format("b", 4)), _q(2, url.format("c", 4)))
    assert [i["joint"]["name"] for i in got] == ["Pull request #4 of a/b", "Pull request #4 of a/c"]


def test_what_every_question_names_stays_in_the_words():
    text = "Merge pull request #{} after PIL-9?"
    got = _tag(_q(1, text.format(4)), _q(2, text.format(5)))
    assert got[0]["joint"]["words"]["text"] == ["Merge ", " after PIL-9?"]


def test_exactly_the_same_words_join_without_a_name():
    got = _tag(_q(1, "Did it arrive?", facts=["Monday"]), _q(2, "Did it arrive?", facts=["Tuesday"]))
    assert [i["joint"]["name"] for i in got] == ["", ""]
    assert got[0]["joint"]["words"]["text"] == ["Did it arrive?"]


@pytest.mark.parametrize(
    "one,two",
    [
        ("Buy 2 seats for 30 EUR?", "Buy 5 seats for 80 EUR?"),
        ("Mark step c3 as won't do?", "Mark step c4 as won't do?"),
        ("Mark step c3 as won't do?", "Mark step c3 as won't do?"),
        ("Release 50 changed the server. Deploy it?", "Release 51 changed the server. Deploy it?"),
        ("Use SHA-256?", "Use SHA-512?"),
        ("May I issue 50 vouchers?", "May I issue 500 vouchers?"),
        ("Should we issue 1 000 refunds?", "Should we issue 9 000 refunds?"),
        ("Close pull request 4?", "Close pull request 5?"),
        ("Is #4 ready?", "Is #5 ready?"),  # a bare number: orch cannot name it
        ("Merge pull request #4 after pull request #5?", "Merge pull request #6 after pull request #7?"),
        ("Merge pull request #4?", "Close pull request #5?"),
        ("Close pull request #4?", "Close issue #5?"),
        ("Release PR 4.5 now?", "Release PR 4.6 now?"),
        ("Delete the old list?", "Delete the old lists?"),
    ],
)
def test_two_different_questions_never_join(one, two):
    assert _joined(_q(1, one), _q(2, two)) == [False, False]


@pytest.mark.parametrize(
    "extra",
    [
        {"options": ["Release anyway", "Keep waiting for the fix"]},
        {"recommended": "Release anyway"},
        {"recommended": None},
        {"asked_by": "agent:other"},
        {"check": "c2"},
        {"due": "2026-12-24T09:00:00Z"},
        {"because": "The fix is small."},
        {"if_wait": "Nothing goes out."},
        {"kind": "usage:rule"},
        {"action": {"merge": {}}},
        {"card": {"kind": "choice"}},
        {"links": [{"label": "Mockup", "url": "https://example.com"}]},
        {"said": {"src": "chat"}},
        {"ideas": ["a", "b"]},
        {"something_new": 1},
    ],
)
def test_anything_else_that_differs_keeps_a_question_alone(extra):
    assert _joined(_q(1, HOLD.format(4)), _q(2, HOLD.format(5), **extra)) == [False, False]


@pytest.mark.parametrize(
    "extra", [{"kind": "relay:request"}, {"action": {"merge": {}}}, {"something_new": 1}]
)
def test_some_questions_never_join_even_when_both_have_it(extra):
    assert _joined(_q(1, HOLD.format(4), **extra), _q(2, HOLD.format(5), **extra)) == [False, False]


@pytest.mark.parametrize("kind", ["put_live", "run_it", "choice", "pictures", "result", "stuck", "ideas"])
def test_kinds_that_need_a_look_each_never_join(kind):
    qs = _q(1, HOLD.format(4)), _q(2, HOLD.format(5))
    assert _joined(*qs, kinds={"q1": kind, "q2": kind}) == [False, False]


def test_reason_and_if_you_wait_join_when_they_name_their_own_pull_request():
    def q(n, pr, waits):
        return _q(
            n,
            HOLD.format(pr),
            because=f"PR #{pr} has a fix on its way.",
            if_wait=f"Pull request #{waits} waits.",
        )

    got = _tag(q(1, 4, 4), q(2, 5, 5))
    assert got[0]["joint"]["words"]["if_wait"] == ["", " waits."]
    assert [i.get("joint") for i in _tag(q(1, 4, 4), q(2, 5, 6))] == [None, None], "it names two things"


def test_one_attention_group_the_one_that_needs_most_time():
    got = _tag(_q(1, HOLD.format(4)), _q(2, HOLD.format(5)), attention={"q1": "quick", "q2": "time"})
    assert [i["attention"]["group"] for i in got] == ["time", "time"]


def test_the_list_carries_it_and_each_question_keeps_its_own_digest(tmp_path):
    (tmp_path / ".orch").mkdir()
    tid = tickets.create(tmp_path, "Releases", "agent:standin")["id"]
    other = tickets.create(tmp_path, "Another", "agent:standin")["id"]
    for t, n in ((tid, 4), (tid, 5), (other, 6)):
        tickets.ask(tmp_path, t, HOLD.format(n), OPTS, OPTS[0], "agent:standin")
    cards = {(c["ticket"], c["key"]): c for c in review.stack(tmp_path)}
    a, b, c = cards[(tid, "q1")], cards[(tid, "q2")], cards[(other, "q1")]
    assert a["joint"]["key"] == b["joint"]["key"] and "joint" not in c, "never across tickets"
    assert a["digest"] != b["digest"]
    assert a["digest"] == tickets.question_digest(tickets.load(tmp_path, tid)["questions"][0])

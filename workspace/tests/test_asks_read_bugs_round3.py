"""ORCH-5067 third round: questions, cards and answers, bugs found by reading. Each test fails on develop
before its fix (numbers are those of the list in ORCH-5067's note)."""

import json

import pytest
from conftest import ensure_keys
from test_review import DRAFT, ME, _ask

from orch import review, tickets


@pytest.fixture
def tk(proj):
    ensure_keys(proj)
    t = tickets.create(proj, "Home layout", ME)
    return proj, t["id"]


def _q(root, tid, qid):
    return next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)


def _person(monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)


def _cli_ask(run, tid, *args):
    code, out, err = run("ask", tid, *args, "--json", "--by", "agent:x")
    assert code == 0, out + err
    return json.loads(out)


# 13 ---------------------------------------------------------------- a run card's other answer


def _run_card(root, tid):
    card = {"kind": "run", "title": "Run it", "then": "The helper goes on.", "ok_label": "I ran it",
            "no_label": "Leave it off for now",
            "run": {"command": "orch config set workflow.reviewer_look on", "class": "orch"}}  # fmt: skip
    _, q = tickets.ask(root, tid, "Run it", ["Leave it off for now"], None, "agent:claude", card=card,
                       shown=review.copy_reviewed(root, tid, [], card))  # fmt: skip
    return q


def test_run_cards_other_answer_keeps_its_own_words(tk):
    root, tid = tk
    q = _run_card(root, tid)
    review.decide(root, tid, q["id"], "no", by=ME, via="dashboard")
    saved = _q(root, tid, q["id"])
    assert saved["answer"].rstrip(".") == "Leave it off for now"  # was "None of these"
    assert saved["decision"]["action"] == "dont"


def test_a_choice_still_answers_none_of_these(tk):
    root, tid = tk
    _, q = tickets.ask(root, tid, "Which?", ["a", "b"], None, "agent:claude")
    review.decide(root, tid, q["id"], "no", by=ME, via="dashboard")
    assert _q(root, tid, q["id"])["decision"]["action"] == "none_of_these"


# 14 ---------------------------------------------------------------- an ideas answer changed twice


def test_changing_an_ideas_answer_twice_keeps_the_sorting(tk, monkeypatch):
    root, tid = tk
    _person(monkeypatch)
    _, q = tickets.ask(root, tid, "Which ideas?", [], None, "agent:claude", ideas=["Alpha", "Beta"])
    review.decide(root, tid, q["id"], "ok", note={"ideas": {"keep": [1], "no": [2]}}, by=ME, via="dashboard")
    second = review.change(
        root, tid, q["id"], "ok", note={"ideas": {"keep": [2], "no": [1]}}, by=ME, via="dashboard"
    )
    assert second["answer"] == "Keep: Beta. No: Alpha."
    third = review.change(
        root, tid, second["id"], "ok", note={"ideas": {"keep": [1], "no": [2]}}, by=ME, via="dashboard"
    )
    assert third["answer"] == "Keep: Alpha. No: Beta."  # was "Approved": the new entry had no ideas


# 15 ---------------------------------------------------------------- a long comment


def test_a_long_comment_on_a_card_is_accepted(tk):
    root, tid = tk
    q = _ask(root, tid, DRAFT)
    text = "Please change the heading and the intro. " * 15  # about 600 characters; words take 2000
    out = review.decide(
        root, tid, q["id"], "talk", note={"text": text, "pins": []}, by=ME, via="dashboard", person=True
    )
    assert out["decision"]["action"] == "send_back"
    assert out["decision"]["words"]["text"] == text.strip()
    assert out["decision"]["changes"] == [text.strip()]  # nothing of it is cut


def test_a_comment_over_the_words_limit_is_still_refused(tk):
    root, tid = tk
    q = _ask(root, tid, DRAFT)
    with pytest.raises(review.BadVerdict):
        review.decide(
            root, tid, q["id"], "talk", note={"text": "x" * 2001}, by=ME, via="dashboard", person=True
        )


# 16 ---------------------------------------------------------------- a web address in an option title


@pytest.mark.parametrize("url", ["https://example.com/README.md", "https://example.com:8080/a.md"])
def test_an_option_title_that_ends_in_a_web_address_is_a_title(tk, run, url):
    root, tid = tk
    code, out, err = run(
        "ask", tid, "Which page?", "--choose", "Which page?", "--then", "I link it.",
        "--option", f"A=Link {url}", "--option", "B=No link",
        "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err  # was refused: "//example.com/README.md" read as a file
    opts = tickets.load(root, tid)["questions"][0]["card"]["preview"]["options"]
    assert opts[0]["title"] == f"Link {url}" and "preview" not in opts[0]


# 21 ---------------------------------------------------------------- empty and repeated options


@pytest.mark.parametrize("opts", [("", "b"), ("  ", "b"), ("Yes", "yes"), ("a", "a"), ("a", "a ")])
def test_empty_or_repeated_option_is_refused(proj, run, new_ticket, opts):
    tid = new_ticket()
    code, out, err = run("ask", tid, "Which?", "--option", opts[0], "--option", opts[1], "--by", "agent:x")
    assert code == 2, out + err
    assert "option" in err.lower()
    assert tickets.load(proj, tid)["questions"] == []


# 22 ---------------------------------------------------------------- a space at an option's end


def test_option_with_a_trailing_space_is_still_the_stored_answer(proj, run, new_ticket):
    tid = new_ticket()
    q = _cli_ask(run, tid, "Which?", "--option", "Keep it ", "--option", "Drop it", "--recommend", "Keep it ")
    assert q["options"] == ["Keep it", "Drop it"] and q["recommended"] == "Keep it"
    assert run("answer", tid, q["id"], "Keep it ", "--by", "human:tester")[0] == 0
    a = tickets.load(proj, tid)["questions"][0]
    assert a["answer"] in a["options"], (a["answer"], a["options"])


def test_an_option_stored_with_a_space_is_matched_by_its_answer(proj, run, new_ticket):
    tid = new_ticket()
    q = _cli_ask(run, tid, "Which?", "--option", "Keep it", "--option", "Drop it")
    p = tickets.ticket_path(proj, tid)  # a ticket asked before options were stripped
    data = json.loads(p.read_text(encoding="utf-8"))
    data["questions"][0]["options"] = ["Keep it ", "Drop it"]
    p.write_text(json.dumps(data), encoding="utf-8")
    assert run("answer", tid, q["id"], "keep it", "--by", "human:tester")[0] == 0
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "Keep it "


# 23 ---------------------------------------------------------------- asked again with a new suggestion


def test_a_plain_question_asked_again_with_a_new_recommendation_shows_it(proj, run, new_ticket):
    tid = new_ticket()
    first = _cli_ask(
        run, tid, "Which?", "--option", "a", "--option", "b", "--recommend", "a", "--because", "old"
    )
    q = _cli_ask(run, tid, "Which?", "--option", "a", "--option", "b", "--recommend", "b", "--because", "new")
    assert (q["id"], q["recommended"], q["because"]) == (first["id"], "b", "new")
    t = tickets.load(proj, tid)
    assert len(t["questions"]) == 1  # still one open question, with the new suggestion
    assert (t["questions"][0]["recommended"], t["questions"][0]["because"]) == ("b", "new")
    assert t["history"][-1]["text"] == f"Asked {first['id']} again, suggestion: a -> b"


def test_a_new_suggestion_starts_the_reviewers_wait_again(proj, run, new_ticket):
    tid = new_ticket()
    _cli_ask(run, tid, "Which?", "--option", "a", "--option", "b", "--recommend", "a")
    p = tickets.ticket_path(proj, tid)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["questions"][0]["asked_at"] = "2026-01-01T00:00:00Z"  # asked long ago: the wait would be over
    p.write_text(json.dumps(data), encoding="utf-8")
    _cli_ask(run, tid, "Which?", "--option", "a", "--option", "b", "--recommend", "b")
    assert tickets.load(proj, tid)["questions"][0]["asked_at"] > "2026-12-01"


def test_the_same_question_asked_again_writes_nothing(proj, run, new_ticket):
    tid = new_ticket()
    args = ("Which?", "--option", "a", "--option", "b", "--recommend", "a", "--because", "old")
    _cli_ask(run, tid, *args)
    before = tickets.load(proj, tid)
    _cli_ask(run, tid, *args)
    after = tickets.load(proj, tid)
    assert after["revision"] == before["revision"] and len(after["history"]) == len(before["history"])

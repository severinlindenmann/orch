"""Questions, cards and waits: six bugs found by reading (ORCH-5067). Each test failed before its fix."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import ensure_keys
from test_phone_cards import conn  # noqa: F401 - a fixture
from test_review import CHOICE, ME, _ask, _in_review

from orch import attention, ghmerge, notify, relay, review, tickets
from orch.errors import Refused

URL = "https://github.com/o/r/pull/12"


@pytest.fixture
def tk(proj):
    ensure_keys(proj)
    t = tickets.create(proj, "Home layout", ME)
    return proj, t["id"]


# ---- 1. review.change: an answer that was already replaced is refused BEFORE the pull request is merged


def test_change_of_a_replaced_answer_does_not_merge(tk, monkeypatch):
    root, tid = tk
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    merged = []
    monkeypatch.setattr(
        ghmerge, "merge", lambda url, head, **kw: merged.append(url) or {"login": "pat", "already": False}
    )
    card = {"kind": "link", "title": "Merge it", "then": "It goes live.", "open": URL, "ok_label": "Merge",
            "preview": {"type": "doc", "paras": ["x"]}}  # fmt: skip
    card, shown = review.prepare_card(root, tid, card)
    _, q = tickets.ask(root, tid, "Merge?", [], None, "agent:claude", card=card, shown=shown,
                       action=json.dumps({"merge": URL, "head": "a" * 40}))  # fmt: skip
    review.decide(root, tid, q["id"], "no", by=ME, via="dashboard")  # Don't do
    review.change(root, tid, q["id"], "talk", note={"text": "Not this week"}, by=ME, via="dashboard")
    with pytest.raises(Refused, match="already replaced"):  # a stale tab still shows the first answer
        review.change(root, tid, q["id"], "ok", by=ME, via="dashboard")
    assert merged == []  # refused, so nothing may have been merged


# ---- 2. review._check_files: an evidence line written by hand (text, not an object) keeps the list


def test_review_card_with_a_hand_written_evidence_line_still_lists(tk):
    root, tid = tk
    _in_review(root, tid)
    p = tickets.ticket_path(root, tid)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["checklist"][0]["evidence"] = ["checked by hand"]
    p.write_text(json.dumps(data), encoding="utf-8")
    assert [c["ticket"] for c in review.stack(root)] == [tid]


# ---- 3. orch review wait: the answer the person changed it to, not the first one


def test_wait_on_a_changed_answer_prints_what_applies_now(tk, run):
    root, tid = tk
    q = _ask(root, tid, CHOICE)
    review.decide(root, tid, q["id"], "ok", "A", by=ME, via="dashboard")
    code, out, err = run("review", "wait", tid, q["id"], "--timeout", "0")
    assert code == 0 and out.startswith("Use A"), out + err
    review.change(root, tid, q["id"], "ok", "B", by=ME, via="dashboard")
    code, out, err = run("review", "wait", tid, q["id"], "--timeout", "0")
    assert code == 0, out + err
    assert out.startswith("Use B")


# ---- 4. notify: a held question that waits in the outbox is not queued again on the next pass


def test_held_question_is_queued_once_while_posts_fail(proj, new_ticket, conn, monkeypatch):  # noqa: F811
    tid = new_ticket()
    _, q = tickets.ask(proj, tid, "Which one?", ["a", "b"], "a", "agent:claude")
    notify.hold_question(proj, tid, q["id"])
    real = relay._post_message

    def post(root, raw):
        e = Refused("Too many requests.")
        e.status = 429
        raise e

    monkeypatch.setattr(relay, "_post_message", post)
    notify.sync(proj)  # two inbox pulls while the relay takes no posts
    notify.sync(proj)
    monkeypatch.setattr(relay, "_post_message", real)
    notify.sync(proj)
    rows = relay.net.read_json(relay._asked_path(proj), {}).values()
    asked = [r for r in rows if r.get("question_id") == q["id"]]
    assert len(asked) == 1, f"{len(asked)} copies of one question were queued for the phones"


# ---- 5. orch ask --run ... --suggest ok|no: the suggestion its own help names is taken


@pytest.mark.parametrize("verdict", ["ok", "no"])
def test_a_run_card_takes_the_suggest_it_documents(proj, run, new_ticket, verdict):
    tid = new_ticket()
    code, out, err = run(
        "ask", tid, "Turn the Reviewer on?", "--run", "orch config set workflow.reviewer on",
        "--suggest", verdict, "--json", "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][-1]
    assert q["card"]["kind"] == "run" and q["recommended"] == verdict


def test_a_plain_question_still_needs_a_recommendation_from_its_options(proj, new_ticket):
    with pytest.raises(Refused, match="must be one of the options"):
        tickets.ask(proj, new_ticket(), "Which one?", ["a", "b"], "ok", "agent:x")


# ---- 6. attention.week: answered or taken back before its due time is not a missed deadline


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
    assert attention.week(proj, now=datetime.now(UTC) + timedelta(days=3))["missed_deadlines"] == 0


def test_week_taken_back_in_time_is_not_a_missed_deadline(proj, run, new_ticket):
    tid = new_ticket()
    _ask_due(run, tid)
    code, out, err = run("ask", tid, "--take-back", "q1", "no longer needed", "--by", "agent:helper")
    assert code == 0, out + err
    assert attention.week(proj, now=datetime.now(UTC) + timedelta(days=3))["missed_deadlines"] == 0


def test_week_still_counts_an_open_and_a_late_question(proj, run, new_ticket):
    first = new_ticket()
    _ask_due(run, first)
    _ask_due(run, new_ticket())
    p = tickets.ticket_path(proj, first)
    data = json.loads(p.read_text(encoding="utf-8"))
    q = data["questions"][0]
    q["answer"], q["answered_by"] = "Yes", "human:lea"
    q["answered_at"] = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    p.write_text(json.dumps(data), encoding="utf-8")
    assert attention.week(proj, now=datetime.now(UTC) + timedelta(days=3))["missed_deadlines"] == 2


def test_applies_now_follows_only_a_replacement_that_points_back():
    first = {"id": "q1", "answer": "Use A", "decision": {"replaced_by": "q2"}}
    other = {"id": "q2", "answer": "Use B", "decision": {"replaces": None}}  # another question, no back link
    assert review.applies_now({"questions": [first, other]}, first) is first
    other["decision"]["replaces"] = "q1"
    assert review.applies_now({"questions": [first, other]}, first) is other
    other["answer"] = None  # not answered: nothing applies from it
    assert review.applies_now({"questions": [first, other]}, first) is first

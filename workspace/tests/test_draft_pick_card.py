"""ORCH-3548: every ticket of kind draft ends with a pick card, on any model.

The start text of a draft ticket on Sonnet or Opus carries the short pick-card lines (Fable keeps its longer
drafts way), `orch ticket status <id> done|waiting` on a draft ticket with no card warns (never refuses), and
a plain question that points at a file for its options gets the hint to use a card.
"""

from __future__ import annotations

import pytest

from orch import cardkinds, review, runs, tickets


def _start_text(proj, tid):
    return runs.plan(proj, tid, agent="claude", mode="oneshot")["argv"][-1]


@pytest.mark.parametrize("model", ["sonnet", "opus"])
def test_a_draft_ticket_on_sonnet_or_opus_gets_the_pick_card_lines(proj, model):
    t = tickets.create(proj, "New look for the Home list", "human:t")
    tickets.set_kind(proj, t["id"], "draft", "human:t")
    tickets.set_model(proj, t["id"], model, "human:t")
    text = _start_text(proj, t["id"])
    assert "This ticket is of kind draft" in text and "ONE card" in text
    assert f'orch ask {t["id"]} "<question>" --choose' in text and "--before" in text
    assert "Build after the pick." in text and "runs on Fable" not in text


def test_a_draft_ticket_on_fable_keeps_the_long_drafts_way(proj):
    t = tickets.create(proj, "New look for the Home list", "human:t")
    tickets.set_kind(proj, t["id"], "draft", "human:t")
    tickets.set_model(proj, t["id"], "fable", "human:t")
    text = _start_text(proj, t["id"])
    assert "runs on Fable" in text and "This ticket is of kind draft" not in text


def test_a_ticket_of_another_kind_gets_no_pick_card_lines(proj):
    t = tickets.create(proj, "Fix a crash on save", "human:t")
    tickets.set_kind(proj, t["id"], "bug", "human:t")
    assert "This ticket is of kind draft" not in _start_text(proj, t["id"])


def _choice_card(proj, run, model):
    t = tickets.create(proj, "New look for the Home list", "human:t")
    tid = t["id"]
    tickets.set_kind(proj, tid, "draft", "human:t")
    tickets.set_model(proj, tid, model, "human:t")
    (proj / "a.md").write_text("A\n")
    (proj / "b.md").write_text("B\n")
    code = run("ask", tid, "Which Home list?", "--choose", "Home list", "--option", "A=Cards:a.md",
               "--option", "B=List:b.md", "--suggest", "A", "--then", "I build it.",
               "--by", "agent:claude")[0]  # fmt: skip
    assert code == 0
    return tid


def _decide(proj, tid, verdict, picked=None, note=None):
    row = next(r for r in review.stack(proj) if r["ticket"] == tid and r["key"].startswith("q"))
    review.decide(proj, tid, row["key"], verdict, picked, note, by="human:t", via="dashboard",
                  digest=row.get("digest"), person=True)  # fmt: skip


@pytest.mark.parametrize("model", ["opus", "fable"])
def test_after_the_pick_the_start_text_says_build_it_and_asks_for_no_new_card(proj, run, model):
    """ORCH-5511: the start after the person's pick still told the helper to put the drafts on a card."""
    tid = _choice_card(proj, run, model)
    assert "ONE card" in _start_text(proj, tid)  # the card is open: nothing picked yet
    _decide(proj, tid, "ok", "B")
    text = _start_text(proj, tid)
    assert "the person picked on the card (q1)" in text and "Build what they picked" in text
    assert "Put no new card" in text and "Answered q1: Use B" in text
    for old in ("ONE card", "--choose", "Build after the pick", "runs on Fable", "Build at least"):
        assert old not in text, old


def test_a_no_to_all_options_still_asks_for_a_new_card(proj, run):
    tid = _choice_card(proj, run, "opus")
    _decide(proj, tid, "no")
    text = _start_text(proj, tid)
    assert "ONE card" in text and "Build what they picked" not in text


def test_picked_card_reads_the_newest_card_that_counts():
    card = {"kind": "choice", "title": "Home list"}
    use = {"action": "use", "picked": "B", "replaced_by": None}
    t = {"questions": [{"id": "q1", "card": card, "answer": "Use B", "decision": use}]}
    assert tickets.picked_card(t)["id"] == "q1"
    t["questions"].append({"id": "q2", "text": "Which colour?", "answer": "Blue"})  # a plain question
    assert tickets.picked_card(t)["id"] == "q1"
    t["questions"].append({"id": "q3", "card": card, "answer": None})  # a newer card, still open
    assert tickets.picked_card(t) is None
    t["questions"][-1]["taken_back"] = {"at": "now", "by": "agent:claude", "reason": "not needed"}
    assert tickets.picked_card(t)["id"] == "q1"
    # the person changed their answer to "none of these": the first pick no longer applies
    t["questions"][0]["decision"] = {**use, "replaced_by": "q4"}
    none = {"action": "none_of_these", "picked": None, "replaces": "q1", "replaced_by": None}
    t["questions"].append({"id": "q4", "card": card, "answer": "None of these", "decision": none})
    assert tickets.picked_card(t) is None
    plan = {"id": "q1", "card": {"kind": "plan"}, "answer": "ok", "decision": {"action": "approve"}}
    assert tickets.picked_card({"questions": [plan]}) is None  # a plan is no pick of a draft
    assert tickets.picked_card({}) is None


def _draft_ticket(proj):
    t = tickets.create(proj, "New look for the Home list", "human:t")
    tickets.set_kind(proj, t["id"], "draft", "human:t")
    return t["id"]


def _plain_question(run, tid):
    code = run("ask", tid, "Cards or a list?", "--option", "Cards", "--option", "List", "--recommend",
               "Cards", "--by", "agent:claude")[0]  # fmt: skip
    assert code == 0


def test_waiting_on_a_draft_ticket_without_a_card_warns_and_goes_through(proj, run):
    tid = _draft_ticket(proj)
    _plain_question(run, tid)  # a plain question is no card for the person
    code, _, err = run("ticket", "status", tid, "waiting", "--by", "agent:claude")
    assert code == 0 and tickets.load(proj, tid)["status"] == "waiting"
    assert "Warning: This draft ticket has no card for the person" in err and "--choose" in err


def test_done_on_a_draft_ticket_without_a_card_warns(proj, run):
    tid = _draft_ticket(proj)  # a small look fix: done goes through, with the warning
    assert run("ticket", "summary", tid, "Moved the Home list button.", "--by", "agent:claude")[0] == 0
    code, _, err = run("ticket", "status", tid, "done", "--by", "agent:claude")
    assert code == 2 and "no task shows a picture of the result" in err  # ORCH-4328: a draft is visual
    pic = proj / "home-list-1280.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    assert run("check", "add", tid, "Move the button", "--by", "human:t")[0] == 0
    assert run("check", "done", tid, "c1", "--file", "home-list-1280.png", "--by", "human:t")[0] == 0
    code, _, err = run("ticket", "status", tid, "done", "--by", "agent:claude")
    assert code == 0 and tickets.load(proj, tid)["status"] == "review"
    assert "Warning: This draft ticket has no card for the person" in err


@pytest.mark.parametrize("flag", ["--draft", "--choose"])
def test_a_draft_or_choice_card_open_or_answered_means_no_warning(proj, run, flag):
    tid = _draft_ticket(proj)
    (proj / "a.md").write_text("A\n")
    (proj / "b.md").write_text("B\n")
    extra = (
        ["--draft", "Home list", "--file", "a.md"]
        if flag == "--draft"
        else ["--choose", "Home list", "--option", "A=One:a.md", "--option", "B=Two:b.md", "--suggest", "A"]
    )
    code = run("ask", tid, "Which Home list?", *extra, "--then", "I build it.", "--by", "agent:claude")[0]
    assert code == 0
    code, _, err = run("ticket", "status", tid, "waiting", "--by", "agent:claude")
    assert code == 0 and "no card for the person" not in err


def test_a_person_or_another_kind_gets_no_warning(proj, run):
    tid = _draft_ticket(proj)
    _plain_question(run, tid)
    assert "no card for the person" not in run("ticket", "status", tid, "waiting", "--by", "human:pat")[2]
    other = tickets.create(proj, "Fix a crash on save", "human:t")
    tickets.set_kind(proj, other["id"], "bug", "human:t")
    _plain_question(run, other["id"])
    assert "no card" not in run("ticket", "status", other["id"], "waiting", "--by", "agent:claude")[2]


def test_draft_without_card_reads_the_questions():
    t = {"kind": {"name": "draft", "by": "human:t"}, "questions": []}
    assert tickets.draft_without_card(t)
    t["questions"] = [{"id": "q1", "card": {"kind": "plan"}, "answer": "ok"}]
    assert not tickets.draft_without_card(t)
    t["questions"][0]["taken_back"] = {"at": "now", "by": "agent:claude", "reason": "not needed"}
    assert tickets.draft_without_card(t)  # a card taken back is no card for the person
    t["questions"] = [{"id": "q1", "text": "Which one?", "answer": None}]
    assert tickets.draft_without_card(t)
    assert not tickets.draft_without_card({"kind": {"name": "bug", "by": "human:t"}})


@pytest.mark.parametrize(
    ("text", "options", "want"),
    [
        ("Which option? Options A, B, C explained in the attached file", ["A", "B", "C"], True),
        ("Which layout?", ["A: see artifacts/layouts.md", "B"], True),
        ("Which layout do you want?", ["Cards", "List"], False),
        ("Shall I fix the typo in the file?", ["Yes", "No"], False),
        # ORCH-3599: German, and answers naming a file of their own
        ("Welches Banner? Optionen A und B stehen in der angehängten Datei.", ["A", "B"], True),
        ("Welche Variante? Siehe Anhang.", ["A: entwurf/plakat-optionen.md", "B"], True),
        ("Which poster? Two options.", ["A: plakat-optionen.md", "B"], True),
        ("Soll ich den Tippfehler in der Datei beheben?", ["Ja", "Nein"], False),
        ("Shall I update the readme?", ["Update README.md", "Leave it"], False),
        ("Which source?", ["https://example.com/a.md", "None"], False),
        ("Which file should I edit?", ["docs/a.md", "docs/b.md"], False),
        ("Soll ich es ändern?", ["Ja, im Dokument ändern", "Nein"], False),
    ],
)
def test_options_in_a_file_are_spotted(text, options, want):
    assert cardkinds.options_in_file(text, options) is want


def test_a_plain_question_pointing_at_a_file_gets_the_card_hint(proj, run):
    t = tickets.create(proj, "Pick a layout", "human:t")
    code, out, _ = run(
        "ask", t["id"], "Which layout? Options A, B, C are in the attached file.",
        "--option", "A", "--option", "B", "--recommend", "A", "--by", "agent:claude",
    )  # fmt: skip
    assert code == 0 and "Hint: the options sit in a file" in out and "--choose" in out

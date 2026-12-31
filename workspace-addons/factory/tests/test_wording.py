"""A change of card words never disowns a question asked before it (report r-1117-2230-ws, ORCH-372).

authority compares every Factory question with what render() makes from its frozen file. Release 33 renamed four
Start labels and every Start question asked by release 32 was refused as tampered, which broke every running
order. These tests load questions in the previous release's words and pin today's words, so the next change of
words must keep the old set in render.EARLIER_START_LABELS."""

import hashlib
import json
import re
import time
from pathlib import Path

import pytest
from conftest import CONTRACTS
from test_flow import ask_stop, core, edit, finish_crew, run_proposal, started, waiting_stop

from orch_factory import authority, render
from orch_factory.store import Store

# The Start card exactly as release 32 wrote its labels (render.py before commit d3041f4c).
RELEASE_32 = {
    "Pauses: ": "Stops: ",
    "Tasks: ": "Steps: ",
    "Team: ": "Crew: ",
    "Time limit: ": "Cap: ",
    "Goes live: ": "Ship: ",
    "AI cost about $": "target $",
}


def old_marks(text):
    """The Start card's punctuation until ORCH-5114, for the example proposal."""
    for new, old in {
        "free time; A": "free time.; A",
        "confirmation; The": "confirmation.; The",
        "develop (undo: A revert task)": "develop. (undo: A revert task.)",
        "No payments; No": "No payments.; No",
    }.items():
        assert new in text, new
        text = text.replace(new, old)
    return text


def edit_question(ws, order, fn):
    path = ws / "fake-tickets" / f"{order}.json"
    t = json.loads(path.read_text())
    fn(t["questions"][0])
    path.write_text(json.dumps(t))


def as_release_32(q):
    for new, old in RELEASE_32.items():
        assert new in q["text"], new
        q["text"] = q["text"].replace(new, old)
    q["text"] = old_marks(q["text"])


def propose(run, proposal, title="Booking page"):
    order = run("idea", title)["order"]
    return order, run("propose", order, "--file", "-", data=proposal)


def test_start_question_asked_by_the_previous_release_still_counts(ws, run, proposal):
    order, p = propose(run, proposal)
    edit_question(ws, order, as_release_32)
    assert "Stops: " in core(ws, "ticket", "show", order)["questions"][0]["text"]
    assert run("show", order)["questions"][0]["id"] == p["question"]
    assert run("list")[0].get("broken") is None
    core(ws, "answer", order, p["question"], "Start", "--by", "human:anna")
    assert run("show", order)["started"] is True
    assert run("next", order)["step"] != "broken"


def test_other_text_is_still_refused(ws, run, proposal):
    order, _ = propose(run, proposal)

    def forged(q):
        as_release_32(q)
        q["text"] = q["text"].replace("Stops: ", "Pauses: ")

    edit_question(ws, order, forged)
    assert run("show", order, code=2)["code"] == "tampered"


def test_one_broken_order_does_not_hide_the_others(ws, run, proposal):
    good, _ = propose(run, proposal, "Good order")
    bad, p = propose(run, proposal.replace(b'"title": "', b'"title": "Other ', 1), "Bad order")
    Store(ws).path(p["file"]).write_bytes(Store(ws).read(p["file"]) + b" ")
    listed = {x["order"]: x for x in run("list")}
    assert listed[good].get("broken") is None and listed[good]["questions"]
    assert "frozen" in listed[bad]["broken"] and listed[bad]["questions"] == []
    run("view")


# Today's words of every card, as a hash of the rendered text from the contract examples. When this fails you
# changed what a card says: questions already asked show the old words, so add the old labels to
# render.EARLIER_START_LABELS (or that card's old words to render.earlier_renders) before you update the hash here.
SHIP = {"does": "Merges the reviewed page into develop.", "undo": "A revert task."}
PINNED = {
    "factory:start": "0973b622214be06a",
    "factory:autopilot": "69d8e3b493c86e3f",
    "factory:change": "8484a2c2cb8a602c",
    "factory:stop": "5d5d8d73178b7f8b",
}
EXAMPLES = {
    "factory:start": "valid-run.json",
    "factory:autopilot": "valid-autopilot.json",
    "factory:change": "valid-change.json",
    "factory:stop": "valid-stop.json",
}


def test_card_words_are_pinned():
    seen = {}
    for kind, name in EXAMPLES.items():
        data = json.loads((CONTRACTS / "examples/factory-proposal" / name).read_text())
        text, options = render.render(kind, data, 1, SHIP if kind == "factory:stop" else None)
        seen[kind] = hashlib.sha256(json.dumps([text, options]).encode()).hexdigest()[:16]
    assert seen == PINNED, (
        "A Factory card's words changed. Keep the old words in render.py (EARLIER_START_LABELS) so questions "
        "asked before this release still count, then update PINNED."
    )


def test_every_earlier_wording_differs_from_today():
    data = json.loads((CONTRACTS / "examples/factory-proposal/valid-run.json").read_text())
    today = render.start_text(data, 1)
    olds = [text for text, _ in render.earlier_renders("factory:start", data, 1)]
    assert today not in olds and len(set(olds)) == len(olds)
    assert all(set(labels) == set(render.START_LABELS) for labels in render.EARLIER_START_LABELS)


# ORCH-5114: what Ship it does, a plain local time, no doubled marks

# Every card exactly as asked before ORCH-5114 (the hashes PINNED had then).
PINNED_BEFORE_5114 = {
    "factory:start": "9eecdb6b439bd7d1",
    "factory:autopilot": "69d8e3b493c86e3f",
    "factory:change": "471baa7e5747fd32",
    "factory:stop": "190c04dc7b10fc9c",
}


def example(kind):
    return json.loads((CONTRACTS / "examples/factory-proposal" / EXAMPLES[kind]).read_text())


@pytest.mark.parametrize("kind", EXAMPLES)
def test_every_card_asked_before_5114_still_counts(kind):
    data = example(kind)
    old = [
        (text, options)
        for text, options in render.earlier_renders(kind, data, 1)
        if hashlib.sha256(json.dumps([text, options]).encode()).hexdigest()[:16] == PINNED_BEFORE_5114[kind]
    ]
    assert len(old) == 1
    q = {"text": old[0][0], "options": old[0][1]}
    today = render.render(kind, data, 1, SHIP if kind == "factory:stop" else None)
    if kind != "factory:autopilot":  # its example has no end marks or time, so its words stayed
        assert today != old[0]
    assert authority.asked_as_frozen(q, kind, data, 1, *today)


@pytest.mark.parametrize("kind", EXAMPLES)
def test_no_doubled_marks_and_no_raw_time(kind):
    data = example(kind)
    if kind == "factory:change":
        data["adds_tasks"] = [{"slug": "a", "title": "A list.", "role": "builder", "stage": "build"}]
        data["adds_done_means"] = ["One.", "Two."]
    if kind == "factory:stop":
        data["items"][0]["title"] = "Final page."
        data["checked"] = ["Keyboard.", "Phone."]
    text = render.render(kind, data, 1, SHIP)[0]
    assert not re.search(r"\.;|[?!]\.|\.\)|\.\.", text), text
    assert not re.search(r"\d{4}-\d\d-\d\dT", text), text


def test_the_ship_card_says_what_ship_it_does_and_how_to_undo_it(ws, run):
    order, q = waiting_stop(ws, run)
    core(ws, "answer", order, q, "Continue", "--by", "human:anna")
    run("next", order)
    finish_crew(ws, run, order, "release")
    q = ask_stop(ws, run, order, "ship", {"title": "Booking page", "tag": "cant-undo"})
    asked = next(x for x in core(ws, "ticket", "show", order)["questions"] if x["id"] == q)
    says = "Ship it: Merges the reviewed page into develop. Undo: A revert task"
    assert says in asked["text"]
    assert run("next", order)["step"] == "wait"

    def before_5114(t):
        t["questions"][-1]["text"] = "Stop at ship. Decide: Booking page (can't be undone) (Stop 2)"

    def other_promise(t):
        t["questions"][-1]["text"] = asked["text"].replace("A revert task", "Nothing to do")

    edit(ws, order, other_promise)  # only the started proposal's own words count
    assert run("next", order, code=2)["code"] == "tampered"
    edit(ws, order, before_5114)  # a question asked by the release before
    core(ws, "answer", order, q, "Ship it", "--by", "human:anna")
    assert run("next", order)["step"] == "ship"


def test_the_stop_of_another_stage_does_not_talk_about_ship_it(ws, run):
    order, _ = waiting_stop(ws, run)
    assert "Ship it" not in core(ws, "ticket", "show", order)["questions"][-1]["text"]


def change_file(eta):
    return json.dumps({**example("factory:change"), "new_eta": eta}).encode()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Windows does not take its time zone from TZ")
def test_the_change_card_says_the_time_of_this_computer_and_keeps_it(ws, run, monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Zurich")
    order, _ = started(ws, run, data=run_proposal())
    asked = run("change", order, "--file", "-", data=change_file("2026-12-23T07:33:28Z"))
    text = core(ws, "ticket", "show", order)["questions"][-1]["text"]
    assert "new ETA 23 Dec 08:33 · lands in build" in text
    # the same change again is the same question; read in another time zone the question still counts
    assert run("change", order, "--file", "-", data=change_file("2026-12-23T07:33:28Z")) == asked
    monkeypatch.setenv("TZ", "America/New_York")
    assert run("next", order)["step"] == "wait"


def test_one_day_and_one_order_read_right_and_the_card_asked_before_still_counts():
    data = json.loads((CONTRACTS / "examples/factory-proposal/valid-autopilot.json").read_text())
    data["limits"].update(days=1, max_orders=1)
    text, options = render.render("factory:autopilot", data, 1, None)
    assert "1 day" in text and "1 order" in text and "1 days" not in text and "1 orders" not in text
    before, options = render.autopilot_text(data, 1, plural=True), list(render.START_OPTIONS)
    assert "1 days" in before and "up to 1 orders" in before
    q = {"text": before, "options": options}
    assert authority.asked_as_frozen(q, "factory:autopilot", data, 1, text, options)


def test_a_new_eta_no_clock_can_show_is_refused(ws, run):
    order, _ = started(ws, run, data=run_proposal())
    refused = run("change", order, "--file", "-", data=change_file("0001-01-01T00:00:00+14:00"), code=2)
    assert "must be a date and time" in refused["error"]


def test_the_dashboard_reads_todays_start_card_as_a_list_of_facts(proposal):
    """ORCH-6599: a change of the card's words here must reach helpers.js (factoryStartFacts) too, else the person
    reads one block of text again."""
    import shutil
    import subprocess

    helpers = Path(__file__).parents[2] / "dashboard/src/orch_dashboard/web/helpers.js"
    if not shutil.which("node") or not helpers.exists():
        pytest.skip("node or the dashboard is not here")
    data = json.loads(proposal)
    data["handovers"] = [{"task": "Texts", "workspace": "Studio", "sends": {"files": ["plan.md"]}}]
    code = "console.log(JSON.stringify(require(process.argv[1]).factoryStartFacts(process.argv[2])))"
    out = subprocess.run(
        ["node", "-e", code, str(helpers), render.start_text(data, 1)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )  # fmt: skip
    rows = dict(json.loads(out.stdout)["rows"])
    assert rows["Takes"] == ["About 2 hours, about $12, 3 minutes of you"]
    assert rows["Asks you"] == ["Before it goes live"]
    assert rows["Not included"] == ["Payments, customer accounts"]
    assert rows["Goes to another workspace"] == ["Texts → Studio (they get: plan.md)"]
    assert rows["Unsure"] == ["Bookings go to Anna's calendar"]

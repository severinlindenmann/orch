"""A rule said in Chat or on the phone is applied at once, with one line and Undo (ORCH-4904). A card from before
(Apply / Drop) is still acted on: `_old_card` makes one."""

import hashlib
import json
from datetime import date, timedelta

import pytest
from conftest import jrun

from orch_usage import computer, sentence, store

SAID = "lindenmann only 20 % now, until the weekly reset"
# a rule's end must lie ahead: counted from today, so the tests do not expire
END = date.today() + timedelta(days=30)


def _files(ws):
    """Every Usage file of the test home and the workspace, with its contents: a preview writes none of them."""
    out = {}
    for d in (store.usage_dir(ws), computer.local_dir(ws)):
        if d.is_dir():
            for f in sorted(d.rglob("*")):
                if f.is_file() and not f.name.startswith("."):
                    out[str(f)] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


@pytest.fixture
def ticket(ws, monkeypatch):
    from orch import tickets

    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    return tickets.create(ws, "Usage rules you said", "human:owner")["id"]


@pytest.fixture
def rules(cli, fake_switcher):
    """17 Nov: the first subscription up to 85 % a week; the others as found."""
    jrun(cli, "list")
    jrun(cli, "limit", "first", "85%", "--period", "week")


def _answer(ws, tid, qid, option, by="human:owner"):
    from orch import tickets

    tickets.answer(ws, tid, qid, option, by, "dashboard", person=by.startswith("human:"))


def _old_card(ws, ticket, *changes, said=SAID):
    """A card as `orch usage propose` made it before ORCH-4904."""
    from orch import tickets

    pairs = [sentence._by_id(ws, *sentence.parse_change(c)) for c in changes]
    view = sentence.preview(ws, pairs)
    props = sentence._read(ws)
    pid = f"p_old{len(props)}"
    _t, q = tickets.ask(
        ws, ticket, f'Change the Usage rule as you said ("{said}")?', ["Apply", "Drop"], "Apply", "agent:claude",
        kind="usage:rule", action=json.dumps({"proposal": pid}),
    )  # fmt: skip
    props[pid] = {"said": said, "changes": [list(p) for p in pairs], **view, "hash": sentence._hash(ws, view["ids"]),
                  "ticket": ticket, "question": q["id"], "at": store.now(), "by": "agent:claude",
                  "state": "asked"}  # fmt: skip
    sentence._write(ws, props)
    return q["id"]


def _undo(ws, tid, qid, by="human:owner"):
    from orch import tickets

    return tickets.take_back_itself(ws, tid, qid, by)


def _limit(ws, name="first"):
    return store.find(store.load(ws)["accounts"], name)["rule"]["limits"][0]["value"]


def test_a_preview_shows_now_and_after_and_writes_nothing(cli, ws, rules):
    before = _files(ws)
    code, view = jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--dry-run")
    assert code == 0, view
    assert view["now"] == [
        "first: stops at 90% (5 hours, default), 85% (week), for every kind of work, on, place 1."
    ]
    assert view["after"] == [
        "first: stops at 90% (5 hours, default), 20% (week), for every kind of work, on, place 1."
    ]
    assert _files(ws) == before  # the accounts file and the history are untouched
    assert store.find(store.load(ws)["accounts"], "first")["rule"]["limits"][0]["value"] == 85


def test_a_rule_is_applied_at_once_with_one_line_and_undo(cli, ws, rules, ticket):
    from orch import tickets

    before = store.load(ws)["accounts"]
    status = tickets.load(ws, ticket)["status"]
    code, out = jrun(
        cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket, "--by", "agent:claude"
    )  # fmt: skip
    assert code == 0 and out["question"] == "q1" and _limit(ws) == 20
    t = tickets.load(ws, ticket)
    (q,) = t["questions"]
    assert q["answer"] == "Apply" and q["answered_by"] == "agent:usage" and q["options"] == ["Apply", "Undo"]
    assert q["text"] == f'Usage rule changed as you said: "{SAID}".' and q["facts"][0].startswith(
        "Before: first: stops at 90% (5 hours, default), 85% (week)"
    )
    assert t["status"] == status  # nothing waits for the person
    top = store.history(ws)[0]
    assert top["what"] == "rule changed as said" and top["why"] == SAID and top["who"] == "agent:claude"
    assert sentence.act_on_answers(ws) == [] and _limit(ws) == 20
    _undo(ws, ticket, "q1")
    (done,) = sentence.act_on_answers(ws)
    assert done["state"] == "undone" and store.load(ws)["accounts"] == before
    assert store.history(ws)[0]["who"] == "human:owner"
    assert "Usage rule undone" in tickets.load(ws, ticket)["history"][-1]["text"]
    assert sentence.act_on_answers(ws) == []  # never twice


def test_an_old_card_is_still_applied_by_a_person(cli, ws, rules, ticket):
    _old_card(ws, ticket, "limit first:week:20%")
    assert sentence.act_on_answers(ws) == [] and _limit(ws) == 85
    _answer(ws, ticket, "q1", "Apply")
    assert sentence.act_on_answers(ws)[0]["state"] == "applied" and _limit(ws) == 20


def test_undo_gives_back_places_ends_and_shared_limits(cli, ws, rules, ticket):
    from orch import tickets

    before = store.load(ws)["accounts"]
    code, out = jrun(cli, "propose", "--said", "first last until 2027", "--change", "order first:3",
                     "--change", "limit first:week:20%", "--change", f"end first:{END}", "--ticket", ticket)  # fmt: skip
    assert code == 0, out
    # a part that stays the same is not said again after "then back to": the line fits (ORCH-4914)
    (line,) = [f for f in tickets.load(ws, ticket)["questions"][0]["facts"] if f.startswith("first: ")]
    assert "85% (week)" in line and line.endswith("; then back to 85% (week), for every kind of work.")
    assert store.load(ws)["accounts"] != before
    _undo(ws, ticket, "q1")
    assert sentence.act_on_answers(ws)[0]["state"] == "undone"
    assert store.load(ws)["accounts"] == before


def test_undo_never_overwrites_a_newer_change(cli, ws, rules, ticket):
    from orch import tickets
    from orch.errors import Refused as CoreRefused

    jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    jrun(cli, "limit", "first", "50%", "--period", "week")
    _undo(ws, ticket, "q1")  # pressed before Usage looked again
    (done,) = sentence.act_on_answers(ws)
    assert done["state"] == "changed" and "changed since" in done["note"] and _limit(ws) == 50
    jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:30%", "--ticket", ticket)
    jrun(cli, "limit", "first", "60%", "--period", "week")
    sentence.act_on_answers(ws)  # looked: the line loses its Undo
    assert tickets.load(ws, ticket)["questions"][1]["itself"]["why"] == "the rule changed since"
    with pytest.raises(CoreRefused):
        _undo(ws, ticket, "q2")
    assert _limit(ws) == 60


def test_undo_ends_after_two_days(cli, ws, rules, ticket):
    from datetime import UTC, datetime, timedelta

    from orch import tickets

    jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    sentence.act_on_answers(ws, datetime.now(UTC) + timedelta(days=1))
    assert tickets.itself_open(tickets.load(ws, ticket)["questions"][0])
    sentence.act_on_answers(ws, datetime.now(UTC) + timedelta(days=3))
    assert not tickets.itself_open(tickets.load(ws, ticket)["questions"][0]) and _limit(ws) == 20


def test_a_helper_cannot_undo(cli, ws, rules, ticket):
    from orch.errors import Refused as CoreRefused

    jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    with pytest.raises(CoreRefused):
        _undo(ws, ticket, "q1", by="agent:claude")
    assert sentence.act_on_answers(ws) == [] and _limit(ws) == 20


def test_a_rule_that_cannot_be_taken_back_half_way_is_said(cli, ws, rules, ticket, monkeypatch):
    from orch import tickets

    def no(*a, **k):
        jrun(cli, "limit", "first", "60%", "--period", "week")  # the page changed it in that moment
        raise sentence.Refused("the ticket is closed")

    monkeypatch.setattr(tickets, "did_itself", no)
    monkeypatch.setattr(sentence, "_give_back", lambda *a: (_ for _ in ()).throw(sentence.Refused("changed")))
    with pytest.raises(sentence.Refused, match="closed"):
        sentence.propose(ws, SAID, ["limit first:week:20%"], "agent:claude", ticket)
    assert "Usage stopped while it changed a rule" in tickets.load(ws, ticket)["history"][-1]["text"]


def test_a_refused_line_leaves_the_rule_as_it_was(cli, ws, rules, ticket, monkeypatch):
    from orch import tickets
    from orch.errors import Refused as CoreRefused

    before = store.load(ws)["accounts"]

    def no(*a, **k):
        raise CoreRefused("the ticket is closed")

    monkeypatch.setattr(tickets, "did_itself", no)
    with pytest.raises(CoreRefused):
        sentence.propose(ws, SAID, ["limit first:week:20%"], "agent:claude", ticket)
    assert store.load(ws)["accounts"] == before


def test_a_temporary_rule_shows_its_end_and_what_comes_back(cli, ws, rules, ticket):
    _, out = jrun(
        cli,
        "propose",
        "--said",
        SAID,
        "--change",
        "limit first:week:20%",
        "--change",
        f"end first:{END}",
        "--ticket",
        ticket,
    )
    (after,) = out["after"]
    assert after.startswith(
        "first: stops at 90% (5 hours, default), 20% (week), for every kind of work "
        f"(ends at the end of {END.day} {END:%b %Y})"
    )
    assert after.endswith(
        "; then back to stops at 90% (5 hours, default), 85% (week), for every kind of work."
    )


def test_drop_or_an_agent_answer_to_an_old_card_changes_nothing(cli, ws, rules, ticket):
    _old_card(ws, ticket, "limit first:week:20%")
    _old_card(ws, ticket, "off first", said="first off")
    _answer(ws, ticket, "q1", "Drop")
    _answer(ws, ticket, "q2", "Apply", by="agent:claude")
    states = sorted(d["state"] for d in sentence.act_on_answers(ws))
    assert states == ["dropped", "refused"]
    a = store.find(store.load(ws)["accounts"], "first")
    assert a["rule"]["limits"][0]["value"] == 85 and a["on"] is True


def test_a_rule_changed_since_an_old_card_is_not_applied(cli, ws, rules, ticket):
    _old_card(ws, ticket, "limit first:week:20%")
    jrun(cli, "limit", "first", "50%", "--period", "week")  # changed on the page meanwhile
    _answer(ws, ticket, "q1", "Apply")
    (done,) = sentence.act_on_answers(ws)
    assert done["state"] == "changed" and "changed since" in done["note"] and _limit(ws) == 50


def test_several_changes_at_once(cli, ws, rules, ticket):
    _, out = jrun(
        cli,
        "propose",
        "--said",
        "altyca up to 50 %, first 90 %",
        "--change",
        "limit TEAMCO:week:50%",
        "--change",
        "limit first:week:90%",
        "--ticket",
        ticket,
    )
    assert len(out["now"]) == 2 and len(out["after"]) == 2
    acc = store.load(ws)["accounts"]
    assert store.find(acc, "TEAMCO")["rule"]["limits"][-1]["value"] == 50
    assert store.find(acc, "first")["rule"]["limits"][0]["value"] == 90


@pytest.mark.parametrize(
    "change, words",
    [
        ("remove first", "not a rule change a sentence can make"),
        ("switching off", "not a rule change a sentence can make"),
        ("limit first:week:twenty", "not something Usage can change"),
        ("limit first:week:85%", "already the rule"),
    ],
)
def test_refusals_in_plain_words(cli, ws, rules, ticket, change, words):
    code, out = jrun(cli, "propose", "--said", "x", "--change", change, "--ticket", ticket)
    assert code == 2 and words in out["error"]
    from orch import tickets

    assert tickets.load(ws, ticket).get("questions") in (None, [])


def test_from_chat_the_line_goes_on_the_one_usage_rules_ticket(cli, ws, rules, monkeypatch):
    # owner 4 Dec (q1 on ORCH-3037): A, Home and the phone, on one Usage rules ticket
    from orch import tickets

    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    chat = tickets.ensure_general(ws, "human:owner")
    code, out = jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", chat)
    assert code == 0 and out["ticket"] != chat
    t = tickets.load(ws, out["ticket"])
    assert t["title"] == "Usage rules" and not tickets.is_hidden(t) and "applies at once" in t["note"]
    assert tickets.load(ws, chat).get("questions") in (None, [])
    # the next card from the phone (no ticket) goes on the same one; a closed one is made again
    monkeypatch.delenv("ORCH_TICKET", raising=False)
    _, again = jrun(cli, "propose", "--said", "first off", "--change", "off first")
    assert again["ticket"] == out["ticket"] and again["question"] == "q2"
    tickets.set_status(ws, out["ticket"], "dropped", "human:owner")
    _, fresh = jrun(cli, "propose", "--said", "first on 30", "--change", "limit first:week:30%")
    assert fresh["ticket"] not in (out["ticket"], chat)


def test_until_the_weekly_reset_writes_nothing_until_applied(cli, ws, ticket, fake_switcher, monkeypatch):
    from test_end_time import NOW, _with_resets

    from orch_usage import cli as usage_cli

    (ws / ".orch" / "config.toml").write_text('[workspace]\ntz = "Europe/Zurich"\n', encoding="utf-8")
    monkeypatch.setattr(usage_cli, "_now", lambda: NOW)  # a fixed clock: the reset is tomorrow 07:59

    _with_resets(fake_switcher)
    jrun(cli, "list")
    jrun(cli, "limit", "TEAMCO", "85%", "--period", "week")
    before = _files(ws)
    code, view = jrun(
        cli,
        "propose",
        "--said",
        "altyca only 20 % until the weekly reset",
        "--change",
        "limit TEAMCO:week:20%",
        "--change",
        "end TEAMCO:reset",
        "--dry-run",
    )
    assert code == 0, view
    (after,) = view["after"]
    assert after.startswith(
        "TEAMCO: stops at 90% (5 hours, default), 20% (week), for every kind of work (ends 19 Nov 2026, 07:59 CET)"
    )
    assert after.endswith(
        "; then back to stops at 90% (5 hours, default), 85% (week), for every kind of work."
    )
    assert _files(ws) == before


def test_a_helper_writing_a_persons_name_does_not_apply_or_undo(cli, ws, rules, ticket, monkeypatch):
    from orch import tickets
    from orch.errors import Refused as CoreRefused

    _old_card(ws, ticket, "limit first:week:20%")
    jrun(cli, "propose", "--said", "second off", "--change", "limit second:week:40%", "--ticket", ticket)
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: "claude")  # a helper's terminal
    tickets.answer(ws, ticket, "q1", "Apply", "human:owner", "cli")
    with pytest.raises(CoreRefused):
        _undo(ws, ticket, "q2")
    (done,) = sentence.act_on_answers(ws)
    assert done["state"] == "refused" and _limit(ws) == 85


def test_an_account_named_but_unchanged_still_counts_as_changed_since(cli, ws, rules, ticket):
    jrun(cli, "on", "second")
    jrun(
        cli,
        "propose",
        "--said",
        "x",
        "--change",
        "on second",
        "--change",
        "limit first:week:20%",
        "--ticket",
        ticket,
    )
    jrun(cli, "off", "second")  # the person turns it off on the page meanwhile
    _undo(ws, ticket, "q1")
    assert sentence.act_on_answers(ws)[0]["state"] == "changed"
    assert store.find(store.load(ws)["accounts"], "second")["on"] is False and _limit(ws) == 20


def test_two_moves_down_are_shown_as_they_are_applied(cli, ws, rules, ticket):
    _, out = jrun(
        cli,
        "propose",
        "--said",
        "first last",
        "--change",
        "order first:down",
        "--change",
        "order first:down",
        "--ticket",
        ticket,
    )
    assert any(line.startswith("first:") and "place 3." in line for line in out["after"])
    assert store.find(store.load(ws)["accounts"], "first")["order"] == 3


def test_an_apply_cut_off_is_said_once_and_never_redone(cli, ws, rules, ticket):
    from datetime import UTC, datetime, timedelta

    _, out = jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    props = sentence._read(ws)
    props[out["proposal"]].update(state="applying", done_at="2026-12-04T10:00:00Z")
    sentence._write(ws, props)
    later = datetime(2026, 12, 4, 10, 0, tzinfo=UTC) + timedelta(minutes=11)
    (done,) = sentence.act_on_answers(ws, later)
    assert done["state"] == "stopped" and sentence.act_on_answers(ws, later) == []


def test_over_100_percent_and_the_same_rule_twice_are_refused(cli, ws, rules, ticket):
    code, out = jrun(
        cli, "propose", "--said", "first 120%", "--change", "limit first:week:120%", "--ticket", ticket
    )
    assert code == 2 and "at most 100%" in out["error"]
    assert (
        jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)[0] == 0
    )
    code, out = jrun(cli, "propose", "--said", SAID, "--change", "limit first:week:20%", "--ticket", ticket)
    assert code == 2 and "already the rule" in out["error"]


# ORCH-3055: the stage 3 test's must-fix points


def test_three_accounts_show_now_and_after_for_each(cli, ws, rules, ticket):
    from orch import tickets

    code, out = jrun(
        cli,
        "propose",
        "--said",
        "first 50, second 60, teamco 70",
        "--change",
        "limit first:week:50%",
        "--change",
        "limit second:week:60%",
        "--change",
        "limit TEAMCO:week:70%",
        "--ticket",
        ticket,
    )
    assert code == 0, out
    facts = tickets.load(ws, ticket)["questions"][0]["facts"]
    assert facts[:3] == [
        "first: 85% (week) → 50% (week).",
        "second: stops at 90% (5 hours, default) → stops at 90% (5 hours, default), 60% (week).",
        "TEAMCO: " + facts[2].split(": ", 1)[1],
    ]
    # ORCH-3065: the last line says what it means for how long the work lasts
    assert facts[3:] == [] or facts[3].startswith("Then: ")
    assert facts[2].endswith("70% (week).")
    assert not any("more lines" in f for f in facts)


def test_more_than_four_accounts_share_lines_and_none_is_hidden():
    now = [f"acct{i}: 90% per week, on, place {i}." for i in range(1, 7)]
    after = [f"acct{i}: 80% per week, on, place {i}." for i in range(1, 7)]
    facts = sentence._facts(now, after)
    assert len(facts) <= 4 and all(len(f) <= 200 for f in facts)
    joined = " ".join(facts)
    assert all(f"acct{i}: 90% per week → 80% per week." in joined for i in range(1, 7))


def test_one_or_two_accounts_keep_the_before_and_after_lines():
    assert sentence._facts(["a: 1% per week."], ["a: 2% per week."]) == [
        "Before: a: 1% per week.",
        "After: a: 2% per week.",
    ]


def test_an_order_change_names_the_places():
    assert (
        sentence._pair("a: 90% per week, on, place 1.", "a: 90% per week, on, place 3.")
        == "a: place 1 → place 3."
    )


def test_a_long_sentence_is_cut_at_a_word():
    said = "please keep lindenmann at most at twenty percent until the weekly reset and then let altyca take over"
    q = sentence._words(said, ["x"])
    short = q.split('"', 1)[1].rsplit('"', 1)[0]
    assert short.endswith("…") and len(short) <= 80
    assert said.startswith(short[:-1]) and said[len(short) - 1] == " "  # the cut ends a whole word


def test_a_key_in_the_words_is_refused_plainly_and_kept_nowhere(cli, ws, rules, ticket):
    from orch import tickets

    key = "sk-ant-api03-" + "Ab3dE6gH9jK2mN5pQ8rS1tV4wX7yZ0" * 3
    code, out, err = cli(
        "propose", "--said", f"api key 2 is {key} use it for reviews", "--change", "limit first:week:50%",
        "--ticket", ticket,
    )  # fmt: skip
    assert code == 2 and "Refused: The sentence has an API key" in err and "Traceback" not in err
    assert key not in out + err
    assert not tickets.load(ws, ticket).get("questions") and sentence._read(ws) == {}
    code, out = jrun(
        cli, "propose", "--said", f"api key is {key}", "--change", "limit first:week:50%", "--ticket", ticket
    )
    assert code == 2 and key not in json.dumps(out) and "nothing was saved" in out["error"]


def test_a_limit_and_a_place_change_show_only_what_changes():
    now = "Claude API credit: $120 per month, for every kind of work, on, place 1."
    after = "Claude API credit: $100 per month, for every kind of work, on, place 2."
    assert (
        sentence._pair(now, after) == "Claude API credit: $120 per month, place 1 → $100 per month, place 2."
    )


def test_a_card_too_long_to_show_whole_is_refused_not_cut():
    labels = [f"Account {i} " + "x" * 54 for i in range(6)]
    now = [f"{v}: 90% per week, for every kind of work, on, place {i}." for i, v in enumerate(labels)]
    after = [
        f"{v}: 20% per 5 hours, 90% per week, for every kind of work, on, place {i}."
        for i, v in enumerate(labels)
    ]
    with pytest.raises(sentence.Refused, match="Say it in two parts"):
        sentence._facts(now, after)


def test_a_catch_keeps_other_threads_prints_and_never_sticks(capsys):
    """ORCH-3839: overlapping catches (two 'what if' requests, the loop printing meanwhile) each get only their
    own lines, leave in any order, and later prints reach the real stream again."""
    import sys
    import threading

    from orch_usage import capture

    entered, first_out = threading.Barrier(3), threading.Event()
    got = {}

    def catch(name, leave_first):
        with capture.printed() as out:
            print(f"answer {name}")
            entered.wait(timeout=10)
            if not leave_first:
                first_out.wait(timeout=10)  # leave after the other one: the order that used to stick
        if leave_first:
            first_out.set()
        got[name] = out.getvalue()

    threads = [threading.Thread(target=catch, args=(n, n == "a")) for n in ("a", "b")]
    for t in threads:
        t.start()
    entered.wait(timeout=10)
    print("loop line while both catch")
    for t in threads:
        t.join(timeout=10)
    print("loop line after")
    sys.stdout.flush()
    assert got == {"a": "answer a\n", "b": "answer b\n"}
    assert capsys.readouterr().out == "loop line while both catch\nloop line after\n"


def test_previews_at_once_each_get_their_own_answer(cli, ws, rules, capsys, monkeypatch):
    """ORCH-3839: two 'what if' previews from page threads at once, the loop printing meanwhile: each gets its
    own answer and the loop's line reaches the real stream."""
    import threading

    from orch_usage import cli as usage_cli

    real, inside = usage_cli.main, threading.Barrier(3)

    def main(argv):
        inside.wait(timeout=10)  # both previews are catching, the loop prints now
        inside.wait(timeout=10)
        return real(argv)

    monkeypatch.setattr(usage_cli, "main", main)
    results, errors = {}, []

    def ask(value):
        try:
            results[value] = sentence.preview(ws, [("limit", f"first:week:{value}%")])
        except Exception as e:  # noqa: BLE001 - collected and asserted below
            errors.append(e)

    threads = [threading.Thread(target=ask, args=(v,)) for v in (20, 30)]
    for t in threads:
        t.start()
    inside.wait(timeout=10)
    print("loop line")
    inside.wait(timeout=10)
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    for value in (20, 30):
        assert results[value]["after"] == [
            f"first: stops at 90% (5 hours, default), {value}% (week), for every kind of work, on, place 1."
        ]
    assert "loop line" in capsys.readouterr().out

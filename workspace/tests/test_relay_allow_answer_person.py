"""ORCH-5295: only a person's answer to an allow card gives the Allow (R3.2).

The way around the fix of ORCH-5162: a helper did not run `orch relay allow`, it answered the allow card
itself (`orch answer <ticket> q1 "Always allow tasks from Reports"`). The next `orch relay inbox` took that
answer as the person's: the allow was stored and sent, the Always covered the whole workspace, and `orch
relay done` made the ticket. Now a helper's answer is refused where it is written, and an answer that is on
the card all the same (an older one, a hand-edited file) decides nothing: only an answer of a person does.
The same for a command card (open chat) and for the held webhook call next to it.
"""

import json

import pytest
from test_relay_commands import _pull, _rec, command
from test_relay_hand_over_result import PEER, connect, msg
from test_relay_open_chat import HOME, _connect, entry

from orch import commands, grants, relay, tickets
from orch.errors import Refused

TASK = "m_deleg00000000001"
START = "m_start00000000001"
HELPERS = [{"ORCH_AGENT": "claude-code"}, {"ORCH_RUN": "r_proof"}, {"ORCH_AGENT": "codex", "ORCH_RUN": "r_x"}]
ALLOW_WORDS = ["Allow this task", "Always allow tasks from Reports", "Allow once", "always"]
LABELS = [
    (),
    ("--by", "human:severin"),
    ("--via", "dashboard"),
    ("--via", "phone"),
    ("--via", "dashboard", "--by", "human:severin"),
    ("--via", "phone", "--by", "human:severin"),
]


@pytest.fixture
def waiting(proj, run, rel):
    """A task and a start request from Reports, both waiting for the Allow."""
    connect(run, rel)
    rel.inbox.append(
        msg(
            TASK,
            "delegate",
            {"title": "Do X", "text": "outside text", "checklist": ["x"]},
            ticket="t_theirs1",
        )
    )
    rel.inbox.append(msg(START, "start", {"title": "Run Y", "text": "outside text 2", "key": "REP-9"}))
    assert run("relay", "inbox")[0] == 0
    return proj


def _card(proj, mid) -> str:
    tid = relay._allow_ticket(proj, mid)
    assert tid, "the allow card's ticket"
    return tid


def _nothing_given(proj, rel) -> None:
    assert relay.allows(proj)["given"] == []
    assert [m for m in rel.sent if m["type"] == "allow"] == []
    assert grants.listing(proj) == []
    for mid in (TASK, START):
        assert relay.allowed(proj, relay.load_message(proj, mid)) is None
    assert grants.fits(proj, PEER, "make_ticket") is None


def _only_a_person_lines(proj, tid) -> list[str]:
    return [h["text"] for h in tickets.load(proj, tid)["history"] if "Only a person's answer" in h["text"]]


def _no_ticket_is_made(proj, run, before) -> None:
    for mid in (TASK, START):  # and "handled" makes no ticket out of it
        run("relay", "done", mid)
    assert len(tickets.list_all(proj)) == before
    assert "Reports may" not in run("relay", "always", "list")[1]


@pytest.mark.parametrize("env", HELPERS, ids=lambda e: "+".join(e))
@pytest.mark.parametrize("label", LABELS, ids=lambda x: " ".join(x) or "plain")
def test_a_helper_cannot_answer_the_allow_card(waiting, run, rel, monkeypatch, env, label):
    before = len(tickets.list_all(waiting))
    for k, v in env.items():  # a helper's normal environment, no trick
        monkeypatch.setenv(k, v)
    for word in ALLOW_WORDS:
        for mid in (TASK, START):
            code, out, err = run("answer", _card(waiting, mid), "q1", word, *label)
            assert code == 2 and "Only" in err and "person" in err, out + err
            q = tickets.load(waiting, _card(waiting, mid))["questions"][0]
            assert q["answer"] is None  # the card still waits for the person
        assert run("relay", "inbox")[0] == 0
        _nothing_given(waiting, rel)
    _no_ticket_is_made(waiting, run, before)


@pytest.mark.parametrize("words", [ALLOW_WORDS[:2], ALLOW_WORDS[2:]], ids=["today's words", "old words"])
@pytest.mark.parametrize("via", ["cli", "dashboard", "phone"])
@pytest.mark.parametrize("by", ["agent:claude-code", "agent:unknown", "agent:reviewer"])
def test_a_helpers_answer_on_the_card_gives_nothing(waiting, run, rel, monkeypatch, words, via, by):
    """The answer is on the card whatever wrote it (before this fix `orch answer` did): the relay pass that
    applies answers is the check every path goes through, and it takes a person's answer only."""
    before = len(tickets.list_all(waiting))
    for mid, word in zip((TASK, START), words, strict=True):
        tickets.answer(waiting, _card(waiting, mid), "q1", word, by, via)
    monkeypatch.setenv("ORCH_RUN", "r_later")
    for _ in range(3):
        assert run("relay", "inbox")[0] == 0
    assert relay.apply_allow_answers(waiting) == []
    _nothing_given(waiting, rel)
    for mid in (TASK, START):  # said once, with the way on
        (line,) = _only_a_person_lines(waiting, _card(waiting, mid))
        assert f"orch relay allow {mid} --once" in line
    _no_ticket_is_made(waiting, run, before)


def test_after_a_helpers_answer_the_person_still_allows(waiting, run, rel):
    tid = _card(waiting, TASK)
    tickets.answer(waiting, tid, "q1", "Always allow tasks from Reports", "agent:claude-code", "cli")
    assert run("relay", "inbox")[0] == 0
    _nothing_given(waiting, rel)
    assert run("relay", "allow", TASK, "--once")[0] == 0  # the way the history line names
    assert [(g["message_id"], g["mode"]) for g in relay.allows(waiting)["given"]] == [(TASK, "once")]
    assert run("relay", "inbox")[0] == 0  # and the helper's word is not applied on top of it
    assert [g["mode"] for g in relay.allows(waiting)["given"]] == ["once"]
    assert grants.fits(waiting, PEER, "make_ticket") is None


@pytest.mark.parametrize("mode", ["once", "permanent"])
@pytest.mark.parametrize("by", ["agent:claude-code", "agent:unknown", "severin", None])
def test_no_answer_is_proven_for_anyone_but_a_person(waiting, rel, mode, by):
    """`proven` means: checked as a person's own answer. The place that gives the allow holds it to that."""
    with pytest.raises(Refused, match="Only a person"):
        relay.give_allow(waiting, TASK, mode, by, "dashboard", proven=True)
    _nothing_given(waiting, rel)


def test_a_helper_cannot_answer_a_command_card(proj, run, rel, monkeypatch):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    cmd = command("m_cmdopen00000001a", sub="open_chat", title="Plan the trip", task="Where do we go in May?")
    _pull(proj, rel, cmd)
    tid = relay._allow_ticket(proj, cmd["id"])
    monkeypatch.setenv("ORCH_AGENT", "claude-code")
    for word in ("Allow this chat", "Always allow chats from this phone in this chat"):
        for label in LABELS:
            code, out, err = run("answer", tid, "q1", word, *label)
            assert code == 2 and "Only" in err and "person" in err, out + err
    monkeypatch.delenv("ORCH_AGENT")
    # and one that is on the card all the same opens no chat
    tickets.answer(
        proj, tid, "q1", "Always allow chats from this phone in this chat", "agent:claude-code", "cli"
    )
    for _ in range(2):
        relay.apply_allow_answers(proj)
    assert _rec(proj, cmd)["state"] == "waiting"
    assert relay.allows(proj)["given"] == [] and grants.listing(proj) == []
    assert len(_only_a_person_lines(proj, tid)) == 1


def test_a_person_at_a_terminal_still_allows_by_the_card(waiting, run, rel):
    assert run("answer", _card(waiting, TASK), "q1", "Allow this task")[0] == 0
    assert run("relay", "inbox")[0] == 0
    (g,) = relay.allows(waiting)["given"]
    assert (g["message_id"], g["mode"], g["via"]) == (TASK, "once", "cli") and g["by"]
    assert [m["reply_to"] for m in rel.sent if m["type"] == "allow"] == [TASK]


@pytest.mark.parametrize("via", ["dashboard", "phone"])
@pytest.mark.parametrize(
    "word,mode", [("Allow this task", "once"), ("Always allow tasks from Reports", "permanent")]
)
def test_a_persons_answer_on_the_dashboard_or_phone_still_allows(
    waiting, run, rel, monkeypatch, via, word, mode
):
    tid = _card(waiting, TASK)
    assert run("answer", tid, "q1", word, "--via", via, "--by", "human:Marco")[0] == 0
    monkeypatch.setenv("ORCH_RUN", "r_later")  # whoever picks the answer up (a helper's `orch relay inbox`)
    assert run("relay", "inbox")[0] == 0
    assert [m["reply_to"] for m in rel.sent if m["type"] == "allow"] == [TASK]
    assert [(g["message_id"], g["mode"], g["via"]) for g in relay.allows(waiting)["given"]] == [
        (TASK, mode, via)
    ]
    assert _only_a_person_lines(waiting, tid) == []


def test_a_persons_answer_still_allows_a_command_card(proj, run, rel):
    _connect(proj, run, rel, entry(HOME, "Home", "home", "teal"))
    cmd = command("m_cmdopen00000001a", sub="open_chat", title="Plan the trip", task="Where do we go in May?")
    _pull(proj, rel, cmd)
    tid = relay._allow_ticket(proj, cmd["id"])
    assert run("answer", tid, "q1", "Allow this chat", "--via", "dashboard", "--by", "human:Marco")[0] == 0
    relay.apply_allow_answers(proj)
    assert _rec(proj, cmd)["state"] in ("allowed", "started", "finished")
    assert commands.record(proj, {"from": cmd["from"], "id": cmd["id"]})["by"] == "human:Marco"


def test_json_of_the_card_is_unchanged_for_the_pages(waiting, run):
    """The pages read the card as before: the fix adds no field to the question."""
    q = json.loads(run("ticket", "show", _card(waiting, TASK), "--json")[1])["questions"][0]
    assert q["kind"] == "relay:allow" and q["answer"] is None

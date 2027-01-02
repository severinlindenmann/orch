"""ORCH-2551: with several people, a Chat answer to one person's phone text reaches that person's phones
only, together with the question; the helper's prompt names one way to answer (orch chat reply)."""

import json

from test_relay_client import msg
from test_relay_people import LEA, MAX, team  # noqa: F401 - the fixture

from orch import msgsummary, people, runs, tickets

LEA2 = "ph_lea00000002"
ASK = "m_leaask0000000001"


def _ask(proj, run, rel, mid=ASK, frm=LEA, text="How many plants are checked?"):
    rel.inbox.append(msg(mid, "text", {"text": text, "general": True}, frm=frm))
    assert run("relay", "inbox")[0] == 0
    gid = tickets.general_id(proj)
    assert gid
    return gid


def _helper(monkeypatch, gid):
    for k, v in (("CLAUDECODE", "1"), ("ORCH_TICKET", gid), ("ORCH_RUN", "r_helper0001")):
        monkeypatch.setenv(k, v)


def _texts(rel, since=0):
    return [m for m in rel.sent[since:] if m["type"] == "text" and "update" not in m["body"]]


def test_the_prompt_names_one_way_to_answer(proj, run, rel, team, monkeypatch):  # noqa: F811
    gid = _ask(proj, run, rel)
    queued = runs.pending_path(proj, gid).read_text()
    assert f'To answer in Chat: orch chat reply \\"<answer>\\" --ticket {gid} --reply-to {ASK}.' in queued
    assert "orch relay send ph_" not in queued
    assert json.dumps(msgsummary.HINT)[1:-1] in queued  # ORCH-6135: a long answer is not refused first


def test_an_answer_reaches_only_the_person_who_wrote(proj, run, rel, team, monkeypatch):  # noqa: F811
    gid = _ask(proj, run, rel)
    _helper(monkeypatch, gid)
    n = len(rel.sent)
    code, _, err = run("chat", "reply", "Twelve of twenty.", "--ticket", gid, "--reply-to", ASK)
    assert code == 0, err
    (one,) = _texts(rel, n)
    assert one["to"] == LEA and one["reply_to"] == ASK and one["body"]["general"] is True
    assert not [m for m in rel.sent[n:] if m["to"] in ("phones", MAX)], "Max's phone must not list it"


def test_the_writers_other_phone_gets_the_answer_with_the_question(proj, run, rel, team, monkeypatch):  # noqa: F811
    phones = rel.snapshot["workspaces"]["phones"]
    lea = next(p for p in phones if p["id"] == LEA)
    phones.append({**lea, "id": LEA2, "name": "Lea tablet"})
    assert run("relay", "refresh")[0] == 0
    gid = _ask(proj, run, rel)
    _helper(monkeypatch, gid)
    n = len(rel.sent)
    assert run("chat", "reply", "Twelve of twenty.", "--ticket", gid, "--reply-to", ASK)[0] == 0
    got = {m["to"]: m["body"]["text"] for m in _texts(rel, n)}
    assert got == {
        LEA: "Twelve of twenty.",
        LEA2: 'You asked: "How many plants are checked?"\n\nTwelve of twenty.',
    }
    # one line in the Chat history, not one per phone
    lines = [h for h in tickets.load(proj, gid)["history"] if h.get("text") == "Twelve of twenty."]
    assert len(lines) == 1
    # a phone that is cut gets nothing
    monkeypatch.delenv("CLAUDECODE")  # the owner cuts it, not the helper
    people.cut(proj, LEA2)
    _helper(monkeypatch, gid)
    n = len(rel.sent)
    assert run("chat", "reply", "Still twelve.", "--ticket", gid, "--reply-to", ASK)[0] == 0
    assert [m["to"] for m in _texts(rel, n)] == [LEA]


def test_without_a_message_to_answer_it_goes_to_the_phones(proj, run, rel, team, monkeypatch):  # noqa: F811
    gid = _ask(proj, run, rel)
    _helper(monkeypatch, gid)
    n = len(rel.sent)
    assert run("chat", "reply", "The check is done for today.", "--ticket", gid)[0] == 0
    assert [m["to"] for m in _texts(rel, n)] == ["phones"]


def test_one_person_keeps_every_phone(proj, run, rel, monkeypatch):
    """The list off (one person, maybe two phones): the answer goes to the phones, as before."""
    from test_relay_client import connect

    rel.snapshot["workspaces"]["phones"] = [
        {"id": LEA, "name": "iPhone", "online": True},
        {"id": MAX, "name": "iPad", "online": True},
    ]
    connect(run, rel)
    gid = _ask(proj, run, rel)
    _helper(monkeypatch, gid)
    n = len(rel.sent)
    assert run("chat", "reply", "Twelve.", "--ticket", gid, "--reply-to", ASK)[0] == 0
    assert [m["to"] for m in _texts(rel, n)] == ["phones"]
    assert json.loads(runs.pending_path(proj, gid).read_text())


def test_a_helper_of_any_tool_answers_this_way(proj, run, rel, team, monkeypatch):  # noqa: F811
    """R1.5: the helper is a command. Inside an orch run it answers with orch chat reply whatever tool it
    is; a person at the terminal still does not."""
    gid = _ask(proj, run, rel)
    code, _, err = run("chat", "reply", "Twelve.", "--ticket", gid, "--reply-to", ASK)
    assert code == 2 and "Only the helper answers with this" in err
    monkeypatch.setenv("ORCH_RUN", "r_helper0001")
    monkeypatch.setenv("ORCH_TICKET", gid)
    n = len(rel.sent)
    code, _, err = run("chat", "reply", "Twelve.", "--ticket", gid, "--reply-to", ASK)
    assert code == 0, err
    assert [m["to"] for m in _texts(rel, n)] == [LEA]

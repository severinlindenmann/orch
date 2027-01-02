"""ORCH-7021: the Chat helper's words while it writes them (livewords.py) and `orch chat reply --said`."""

import io
import json
import sys
import time

import pytest

from orch import adapters, chat, livewords, runs, runs_live, tickets
from orch.errors import Refused

ME = "human:tester"
RUN = "r_abcd1234"


@pytest.fixture
def talk(proj, monkeypatch):
    """The Chat with one question of a person, taken by the live helper of this run."""
    gid = tickets.ensure_general(proj, ME)
    mid = chat.say(proj, "What is open?")["id"]
    livewords.begin(proj, gid, RUN, [{"id": "p_" + mid[2:], "by": ME}])
    env = {"ORCH_ROOT": str(proj), "ORCH_TICKET": gid, "ORCH_RUN": RUN, "ORCH_AGENT": "claude"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(livewords, "LAST_WAIT", 0.2)
    return gid, mid


def _hook(monkeypatch, **payload):
    stdin = io.TextIOWrapper(
        io.BytesIO(json.dumps({"hook_event_name": "MessageDisplay", **payload}).encode())
    )
    monkeypatch.setattr(sys, "stdin", stdin)
    assert livewords.main() == 0


def _line(monkeypatch, i, text, final=False, m="a"):
    _hook(monkeypatch, message_id=m, index=i, delta=text, final=final)


def _answers(proj):
    return [m for m in chat.read_day(proj, chat.day_key(proj))["messages"] if m["by"] != "you"]


def test_the_page_reads_each_line_while_the_helper_writes(proj, talk, monkeypatch):
    gid, mid = talk
    assert livewords.read(proj, gid)["text"] == ""
    _line(monkeypatch, 0, "Two tickets are open.\n")
    now = livewords.read(proj, gid)
    assert now["text"] == "Two tickets are open." and now["to"] == [mid] and not now["done"]
    _line(monkeypatch, 2, "Third.", True)  # its hook was faster than the one before
    _line(monkeypatch, 1, "Second.\n")
    now = livewords.read(proj, gid)
    assert now["text"] == "Two tickets are open.\nSecond.\nThird." and now["done"]


def test_said_saves_the_words_once(proj, talk, monkeypatch, run):
    gid, mid = talk
    _line(monkeypatch, 0, "Two tickets are open.", True)
    code, out, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", mid, "--json")
    assert code == 0, err
    assert [m["text"] for m in _answers(proj)] == ["Two tickets are open."]
    assert livewords.read(proj, gid)["saved"] == json.loads(out)["id"]
    _line(monkeypatch, 0, "Answered.", True, m="b")  # a last word after the reply is no second answer
    assert livewords.read(proj, gid)["text"] == ""
    _hook(monkeypatch, hook_event_name="Stop")
    assert len(_answers(proj)) == 1
    code, out, err = run("chat", "reply", "--said", "--ticket", gid)
    assert code != 0 and "no new words of yours" in err


def test_the_reply_waits_for_the_last_line(proj, talk, monkeypatch):
    """The hook of a line is its own process: it may begin only after the helper runs its next command."""
    gid, mid = talk
    monkeypatch.setattr(livewords, "LAST_WAIT", 5.0)
    naps = []

    def nap(s):
        naps.append(s)
        if len(naps) == 3:
            _line(monkeypatch, 0, "Late, but there.", True)

    monkeypatch.setattr(livewords.time, "sleep", nap)
    assert livewords.said(proj, gid, RUN) == [[[mid], "Late, but there."]]


def test_a_turn_without_a_reply_is_saved_as_the_answer(proj, talk, monkeypatch):
    gid, mid = talk
    _line(monkeypatch, 0, "First line.\n")
    _line(monkeypatch, 1, "word " * 100, True)
    _hook(monkeypatch, hook_event_name="Stop")
    got = _answers(proj)
    assert len(got) == 1 and got[0]["text"].startswith("First line.") and got[0]["summary"] == "First line."
    _hook(monkeypatch, hook_event_name="Stop")
    assert len(_answers(proj)) == 1


def test_half_an_answer_is_never_saved_as_the_whole(proj, talk, monkeypatch, run):
    gid, _ = talk
    _line(monkeypatch, 0, "First.\n")
    _line(monkeypatch, 2, "Third.", True)  # the second line never came
    code, _, err = run("chat", "reply", "--said", "--ticket", gid)
    assert code != 0 and "Give them" in err
    _hook(monkeypatch, hook_event_name="Stop", last_assistant_message="First.\nSecond.\nThird.")
    assert [m["text"] for m in _answers(proj)] == ["First.\nSecond.\nThird."]


def test_a_message_in_between_loses_no_words_and_a_stopped_turn_is_over(proj, talk, monkeypatch):
    from orch import stopstep

    gid, mid = talk
    _line(monkeypatch, 0, "The first answer.", True)
    livewords.begin(proj, gid, RUN, [{"id": "p_bbbbbbbbbbbbbbbb", "by": ME}])
    now = livewords.read(proj, gid)
    assert now["to"] == [mid, "m_bbbbbbbbbbbbbbbb"] and now["text"] == "The first answer."
    time.sleep(1.1)  # the stop is kept in whole seconds
    at = tickets.now()
    monkeypatch.setattr(stopstep, "stopped_at", lambda *a: at)
    livewords.begin(proj, gid, RUN, [{"id": "p_cccccccccccccccc", "by": ME}])
    now = livewords.read(proj, gid)
    assert now["to"] == ["m_cccccccccccccccc"] and now["text"] == ""


def _next(proj, monkeypatch, gid, by="human:marco"):
    """Somebody else writes, and the helper takes it in the middle of its turn."""
    with monkeypatch.context() as person:
        for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
            person.delenv(k)
        mid = chat.say(proj, "And mine?", by=by)["id"]
    livewords.begin(proj, gid, RUN, [{"id": "p_" + mid[2:], "by": by}])
    return mid


def _phones_of(monkeypatch, who):
    """Each message came from its own person's phone; what is sent is kept as (text, phones)."""
    sent = []
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: ([who[mid]] if mid else ["phones"], ""))
    real = chat.reply

    def reply(root, text, ticket, reply_to=None, *a, send=True, **k):
        sent.append((text, who.get(reply_to, "phones") if send else None))
        return real(root, text, ticket, reply_to, *a, send=send, **k)

    monkeypatch.setattr(chat, "reply", reply)
    return sent


def test_words_for_two_people_at_once_go_to_no_phone(proj, talk, monkeypatch, run):
    """Both wait before the first word: nobody knows whose answer it is. It stays in the Chat."""
    gid, lea = talk
    marco = _next(proj, monkeypatch, gid)
    sent = _phones_of(monkeypatch, {lea: "ph_lea", marco: "ph_marco"})
    assert livewords.read(proj, gid)["open"] == [lea, marco]
    _line(monkeypatch, 0, "For one of you.", True)
    code, _, err = run("chat", "reply", "--said", "--ticket", gid)
    assert code != 0 and "Several people wait" in err and not sent
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For one of you.", None)] and _answers(proj)[0].get("reply_to") is None


def test_said_gives_each_person_only_their_own_words(proj, talk, monkeypatch, run):
    gid, lea = talk
    _line(monkeypatch, 0, "For Lea.", True)
    marco = _next(proj, monkeypatch, gid)
    sent = _phones_of(monkeypatch, {lea: "ph_lea", marco: "ph_marco"})
    _line(monkeypatch, 0, "For Marco.", True, m="b")
    code, _, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", "m_zzzzzzzzzzzzzzzz")
    assert code != 0 and "for that message" in err and not sent
    assert run("chat", "reply", "--said", "--ticket", gid, "--reply-to", lea)[0] == 0
    assert sorted(sent) == [("For Lea.", "ph_lea"), ("For Marco.", "ph_marco")]


def test_an_answer_that_cannot_be_sent_stays_in_the_chat(proj, talk, monkeypatch):
    gid, _ = talk
    real = chat.reply

    def reply(*a, send=True, **k):
        if send:
            raise Refused("The relay said no.")
        return real(*a, send=False, **k)

    monkeypatch.setattr(chat, "reply", reply)
    _line(monkeypatch, 0, "Two tickets are open.", True)
    _hook(monkeypatch, hook_event_name="Stop")
    assert [m["text"] for m in _answers(proj)] == ["Two tickets are open."]
    assert livewords.read(proj, gid)["open"] == []


def test_who_waited_first_still_gets_an_answer(proj, talk, monkeypatch, run):
    """Marco is answered first, with --reply-to; Lea's plain answer after it is still hers."""
    gid, lea = talk
    marco = _next(proj, monkeypatch, gid)
    sent = _phones_of(monkeypatch, {lea: "ph_lea", marco: "ph_marco"})
    _line(monkeypatch, 0, "For Marco.", True)
    assert run("chat", "reply", "--said", "--ticket", gid, "--reply-to", marco)[0] == 0
    _line(monkeypatch, 0, "Done", True, m="b")
    _line(monkeypatch, 0, "For Lea.", True, m="c")
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For Marco.", "ph_marco"), ("For Lea.", "ph_lea")]
    later = _next(proj, monkeypatch, gid)  # the turn is over: nobody waits from before
    assert livewords.read(proj, gid)["open"] == [later]


@pytest.mark.parametrize("way", ["the turn ends", "--said"])
def test_an_answer_never_goes_to_the_next_writer(proj, talk, monkeypatch, run, way):
    """Lea's answer stands there when Marco writes: Lea's words answer Lea, Marco's answer Marco."""
    gid, lea = talk
    _line(monkeypatch, 0, "For Lea.", True)
    marco = _next(proj, monkeypatch, gid)
    _line(monkeypatch, 0, "For Marco.", True, m="b")
    assert livewords.read(proj, gid)["text"] == "For Lea.\n\nFor Marco."
    if way == "--said":
        code, _, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", marco)
        assert code == 0, err
    _hook(monkeypatch, hook_event_name="Stop")
    assert [(m["text"], m["reply_to"]) for m in _answers(proj)] == [("For Lea.", lea), ("For Marco.", marco)]


def test_a_turn_that_goes_on_after_its_end_says_more(proj, talk, monkeypatch):
    _line(monkeypatch, 0, "One.", True)
    _hook(monkeypatch, hook_event_name="Stop")
    _line(monkeypatch, 0, "Two.", True, m="b")
    _hook(monkeypatch, hook_event_name="Stop")
    assert [m["text"] for m in _answers(proj)] == ["One.", "Two."]


def test_only_the_run_that_took_the_message_writes(proj, talk, monkeypatch):
    gid, _ = talk
    monkeypatch.setenv("ORCH_RUN", "r_other123")
    _line(monkeypatch, 0, "Not mine.", True)
    assert livewords.read(proj, gid)["text"] == "" and livewords.said(proj, gid, "r_other123") == []
    monkeypatch.setenv("ORCH_RUN", RUN)
    monkeypatch.setenv("ORCH_TICKET", "../../x")
    _line(monkeypatch, 0, "No.", True)
    assert livewords.read(proj, gid)["text"] == ""


def test_text_or_said_never_both_or_none(proj, talk, run):
    for more in (["Hello", "--said"], []):
        code, _, err = run("chat", "reply", *more, "--ticket", talk[0])
        assert code != 0 and "--said" in err


def test_the_hook_runs_for_the_chat_only(proj, monkeypatch):
    from orch import reminder_settings

    monkeypatch.setattr(reminder_settings, "can_import_cached", lambda: True)

    def groups(**kw):
        doc = adapters.hooks_doc("claude", "r_1", proj, **kw)["hooks"]
        return [h["command"] for g in doc.get("MessageDisplay", []) + doc["Stop"] for h in g["hooks"]]

    assert not any("livewords" in c for c in groups())
    mine = [c for c in groups(words=True) if c.endswith("-m orch.livewords")]
    assert len(mine) == 2 and all(" -I -P " in c for c in mine)
    assert not adapters.live_words("codex", proj)


def test_the_helper_is_told_to_write_once_only_when_its_tool_can(proj):
    gid = tickets.ensure_general(proj, ME)
    t = tickets.load(proj, gid)
    with_words, without = (chat.helper_prompt(proj, t, [], "", words=w) for w in (True, False))
    assert "orch chat reply --said" in with_words and "before any command" in with_words
    assert "--said" not in without and 'Answer with: orch chat reply "<answer>"' in without
    assert len(with_words) <= 12000


def test_a_taken_message_begins_the_turn(proj, monkeypatch):
    gid = tickets.ensure_general(proj, ME)
    mid = chat.say(proj, "Hello")["id"]
    run = runs.claim(proj, gid, ME, "claude", "live")["run"]
    runs_live.read_input(proj, gid, run, True)
    now = livewords.read(proj, gid)
    assert now["to"] == [mid] and now["run"] == run
    with pytest.raises(Refused):
        runs_live.read_input(proj, gid, "r_other123", True)

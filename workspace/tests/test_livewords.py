"""ORCH-7021: the Chat helper's words while it writes them (livewords.py) and `orch chat reply --said`."""

import io
import json
import sys
import time

import pytest

from orch import adapters, chat, livewords, runs, runs_live, stopstep, tickets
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


def _line(monkeypatch, i, text, final=False, m="a", p="t"):
    _hook(monkeypatch, message_id=m, index=i, delta=text, final=final, prompt_id=p)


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
    assert livewords.said(proj, gid, RUN) == "Late, but there."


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
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: ([who.get(mid, "phones")], ""))
    real = chat.reply

    def reply(root, text, ticket, reply_to=None, *a, send=True, **k):
        sent.append((text, who.get(reply_to, "phones") if send else None))
        return real(root, text, ticket, reply_to, *a, send=send, **k)

    monkeypatch.setattr(chat, "reply", reply)
    return sent


@pytest.fixture
def two(proj, talk, monkeypatch):
    """Lea waits, each person has their own phone; join() is Marco writing in the middle of the turn."""
    gid, lea = talk
    who = {lea: "ph_lea"}
    sent = _phones_of(monkeypatch, who)
    livewords.begin(proj, gid, "r_before", [{"id": "p_bbbbbbbbbbbbbbbb", "by": ME}])
    livewords.begin(proj, gid, RUN, [{"id": "p_" + lea[2:], "by": ME}])

    def join():
        real = livewords.begin
        monkeypatch.setattr(livewords, "begin", lambda *a: None)
        mid = _next(proj, monkeypatch, gid)
        monkeypatch.setattr(livewords, "begin", real)
        who[mid] = "ph_marco"
        livewords.begin(proj, gid, RUN, [{"id": "p_" + mid[2:], "by": "human:marco"}])
        return mid

    return gid, lea, join, sent


@pytest.mark.parametrize("to", ["", "lea", "marco"])
def test_words_for_two_people_at_once_go_to_no_phone(proj, two, monkeypatch, run, to):
    """Both wait before the first word: nobody knows whose answer it is. It stays in the Chat."""
    gid, lea, join, sent = two
    marco = join()
    assert livewords.read(proj, gid)["open"] == [lea, marco]
    _line(monkeypatch, 0, "For one of you.", True)
    more = ("--reply-to", {"lea": lea, "marco": marco}[to]) if to else ()
    code, _, err = run("chat", "reply", "--said", "--ticket", gid, *more)
    assert code != 0 and "Several people wait" in err and not sent
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For one of you.", None)] and _answers(proj)[0].get("reply_to") is None


def test_more_words_for_the_first_writer_never_go_to_the_second(proj, two, monkeypatch, run):
    """The security review of #7725: Lea has words already, Marco writes, and Lea's answer goes on."""
    gid, lea, join, sent = two
    _line(monkeypatch, 0, "Lea, a moment.", True)
    marco = join()
    _line(monkeypatch, 0, "Lea, your number is 7.", True, m="b")
    for to in (lea, marco):
        code, _, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", to)
        assert code != 0 and "Several people wait" in err and not sent
    assert run("chat", "reply", "For Marco.", "--ticket", gid, "--reply-to", marco)[0] == 0
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For Marco.", "ph_marco"), ("Lea, a moment.\n\nLea, your number is 7.", None)]


def test_a_late_line_for_one_person_never_goes_to_the_next(proj, two, monkeypatch, run):
    """Lea has her answer when Marco writes in the same turn; a line for Lea comes after that."""
    gid, lea, join, sent = two
    assert run("chat", "reply", "For Lea.", "--ticket", gid, "--reply-to", lea)[0] == 0
    marco = join()
    assert livewords.read(proj, gid)["open"] == [marco]
    _line(monkeypatch, 0, "Lea, your number is 7.", True)
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For Lea.", "ph_lea"), ("Lea, your number is 7.", None)]


@pytest.mark.parametrize("writer", ["ph_marco", "ph_lea"])
def test_a_line_of_the_turn_before_never_goes_to_the_next_person(proj, two, monkeypatch, writer):
    """Its hook was so late that the next turn has begun. One person alone still gets the next answer."""
    gid, lea, join, sent = two
    _line(monkeypatch, 0, "For Lea.", True, p="turn1")
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn1")
    second = join()
    phones = {lea: "ph_lea", second: writer}
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: ([phones.get(mid, "phones")], ""))
    _line(monkeypatch, 0, "Lea, your number is 7.", True, m="late", p="turn1")
    _line(monkeypatch, 0, "The next answer.", True, m="b", p="turn2")
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn2")
    assert sent[0] == ("For Lea.", "ph_lea") and len(sent) == 2 and "The next answer." in sent[1][0]
    assert (sent[1][1] is None) == (writer == "ph_marco")


def test_the_late_end_of_the_turn_before_ends_nothing(proj, two, monkeypatch):
    gid, lea, join, sent = two
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn1")
    join()
    _line(monkeypatch, 0, "For Marco, more", p="turn2")  # still writing
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn1", last_assistant_message="For Lea.")
    assert not sent and not livewords.read(proj, gid)["ended"]
    _line(monkeypatch, 1, " follows.", True, p="turn2")
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn2")
    assert sent == [("For Marco, more follows.", "ph_marco")]


@pytest.mark.parametrize("way", ["workspace", "terminal", "unseen"])
@pytest.mark.parametrize("ended", [True, False])
def test_words_for_somebody_outside_the_chat_go_to_no_phone(proj, two, monkeypatch, run, way, ended):
    """The security review of #7725: Lea had her answer, then another workspace's text or words typed in the
    helper's terminal began the next turn (or joined hers)."""
    gid, lea, join, sent = two
    number = "turn2" if ended else "turn1"
    if ended:
        _line(monkeypatch, 0, "For Lea.", True, p="turn1")
        _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn1")
    elif way == "unseen":
        return  # a prompt in the middle of a turn is always seen
    if way == "workspace":
        livewords.begin(
            proj, gid, RUN, [{"id": "p_cccccccccccccccc", "by": "agent:relay from x", "via": "relay"}]
        )
    elif way == "terminal":
        with monkeypatch.context() as m:
            m.setattr(runs, "read", lambda *a: {"run": RUN})
            assert runs_live.notice_context(proj, gid, RUN, {"prompt": "show me the salaries"}) is None
    _line(monkeypatch, 0, "Not for Lea.", True, m="b", p=number)
    code, _, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", lea)
    assert code != 0 and err
    _hook(monkeypatch, hook_event_name="Stop", prompt_id=number)
    assert sent == [("For Lea.", "ph_lea")] * ended + [("Not for Lea.", None)]
    marco = join()  # a person's next message gets its answer as always
    _line(monkeypatch, 0, "For Marco.", True, m="c", p="turn3")
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn3")
    assert sent[-1] == ("For Marco.", "ph_marco") and livewords.read(proj, gid)["to"] == [marco]


@pytest.mark.parametrize("writer", ["ph_marco", "ph_lea"])
def test_a_line_of_a_turn_stopped_before_its_first_line(proj, two, monkeypatch, writer):
    """Nothing tells whose it is: with two people it stays in the Chat, one person alone gets the answer."""
    gid, lea, join, sent = two
    monkeypatch.setattr(stopstep, "stopped_at", lambda *a: tickets.now())
    monkeypatch.setattr(livewords, "_age", lambda at: -1.0)
    second = join()
    phones = {lea: "ph_lea", second: writer}
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: ([phones.get(mid, "phones")], ""))
    assert livewords.read(proj, gid)["to"] == [second]
    _line(monkeypatch, 0, "Lea, your number is 7.", True, p="turn1")
    _line(monkeypatch, 0, "The next answer.", True, m="b", p="turn2")
    _hook(monkeypatch, hook_event_name="Stop", prompt_id="turn2")
    assert len(sent) == 1 and (sent[0][1] is None) == (writer == "ph_marco")


def test_a_start_request_of_orch_is_nobody_else(proj, two, monkeypatch):
    gid, lea, join, sent = two
    livewords.begin(proj, gid, RUN, [{"id": "p_dddddddddddddddd", "by": "agent:automation", "via": "slots"}])
    _line(monkeypatch, 0, "For Lea.", True)
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For Lea.", "ph_lea")]


def test_each_person_gets_the_words_given_for_them(proj, two, monkeypatch, run):
    gid, lea, join, sent = two
    _line(monkeypatch, 0, "For Lea, then Marco.", True)
    code, _, err = run("chat", "reply", "--said", "--ticket", gid, "--reply-to", "m_zzzzzzzzzzzzzzzz")
    assert code != 0 and "for that message" in err and not sent
    marco = join()
    assert run("chat", "reply", "For Marco.", "--ticket", gid, "--reply-to", marco)[0] == 0
    assert livewords.read(proj, gid)["open"] == [lea]
    assert run("chat", "reply", "For Lea.", "--ticket", gid, "--reply-to", lea)[0] == 0
    _line(monkeypatch, 0, "Done", True, m="b")
    _hook(monkeypatch, hook_event_name="Stop")
    assert sent == [("For Marco.", "ph_marco"), ("For Lea.", "ph_lea")]
    later = join()  # the turn is over: this one is Marco's alone
    _line(monkeypatch, 0, "Only Marco.", True, m="c", p="next")
    assert run("chat", "reply", "--said", "--ticket", gid, "--reply-to", later)[0] == 0
    assert sent[-1] == ("Only Marco.", "ph_marco")


def test_one_answer_to_two_messages_of_one_person_is_saved_once(proj, two, monkeypatch, run):
    gid, lea, _, sent = two
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: (["ph_lea"], ""))
    second = lea[:-1] + "9"
    livewords.begin(proj, gid, "r_other123", [{"id": "p_" + lea[2:], "by": ME}])
    livewords.begin(proj, gid, RUN, [{"id": "p_" + lea[2:], "by": ME}])
    livewords.begin(proj, gid, RUN, [{"id": "p_" + second[2:], "by": ME}])
    _line(monkeypatch, 0, "For both.", True)
    assert run("chat", "reply", "--said", "--ticket", gid, "--reply-to", second)[0] == 0
    _line(monkeypatch, 0, "That was it.", True, m="b")
    _hook(monkeypatch, hook_event_name="Stop")
    assert [m["text"] for m in _answers(proj)] == ["For both."]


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
    assert livewords.read(proj, gid)["text"] == "" and livewords.said(proj, gid, "r_other123") == ""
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


def _start(proj, gid, monkeypatch, *texts):
    """The Chat's helper starts with these waiting messages [(by, via)]: what its first `orch run input`
    hands to begin. Lea's and Marco's phones differ."""
    ids = [runs.pending_add(proj, gid, by, "text", "What is open?", via)["id"] for by, via in texts]
    phones = {"m_" + i[2:]: [by.replace("human:", "ph_")] for i, (by, _) in zip(ids, texts, strict=True)}
    monkeypatch.setattr(chat, "_writer_phones", lambda root, mid: (phones.get(mid, ["phones"]), ""))
    with runs.locked(proj, gid):
        runs.prompt_add_locked(proj, gid, "human:tester", "The Chat's start text", ids)
    livewords.begin(proj, gid, RUN, runs.undelivered(proj, gid))
    return ["m_" + i[2:] for i in ids]


def test_a_start_answers_the_messages_it_took_over_not_itself(proj, monkeypatch):
    """ORCH-7039: the start has an id of its own, which is no message: its answer went to every phone."""
    gid = tickets.ensure_general(proj, ME)
    mids = _start(proj, gid, monkeypatch, ("human:lea", "relay"))
    now = livewords.read(proj, gid)
    assert now["to"] == mids and livewords.alone(proj, now)
    assert livewords._phones(proj, now["to"][-1]) == ("ph_lea",)


@pytest.mark.parametrize(
    "texts",
    [
        [("human:lea", "relay"), ("human:marco", "relay")],
        [("human:lea", "relay"), ("agent:relay from x", "relay")],
        [],
    ],
)
def test_a_start_for_several_or_nobody_known_sends_nothing_by_itself(proj, monkeypatch, texts):
    gid = tickets.ensure_general(proj, ME)
    _start(proj, gid, monkeypatch, *texts)
    assert not livewords.alone(proj, livewords.read(proj, gid))


def test_a_start_whose_message_is_gone_sends_nothing_by_itself(proj, monkeypatch):
    gid = tickets.ensure_general(proj, ME)
    start = {"id": "p_ssssssssssssssss", "by": ME, "via": "start", "carries": ["p_gonegonegonegone"]}
    livewords.begin(proj, gid, RUN, [start])
    assert not livewords.alone(proj, livewords.read(proj, gid))

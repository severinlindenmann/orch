"""ORCH-7021: the Chat helper's words on the phone that asked, while it writes them (orch.wordsend)."""

import json
import threading
import time

import pytest

from orch import addons, chat, livewords, net, procs, tickets, wordsend
from orch.errors import Refused

ME, RUN = "human:lea", "r_words123"
PH = "ph_lealealeal"


@pytest.fixture
def turn(proj, monkeypatch):
    """A phone wrote in the Chat, the helper of this run took its text. `calls`: what the relay got."""
    gid = tickets.ensure_general(proj, ME)
    mid = "m_aaaaaaaaaaaaaaaa"
    wrote = {mid: PH}
    calls, started = [], []
    monkeypatch.setattr(wordsend, "phone_of", lambda root, m: wrote.get(m))
    monkeypatch.setattr(chat, "_writer_phones", lambda root, m: ([wrote.get(m, "phones")], ""))
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    monkeypatch.setattr(procs, "background_start", lambda root, argv, **k: started.append(argv) or True)
    monkeypatch.setattr(wordsend, "_post", lambda root, *a: calls.append(a))
    monkeypatch.setattr(wordsend, "LOOK", 0.01)
    monkeypatch.setattr(wordsend, "GAP", 0.02)
    livewords.begin(proj, gid, RUN, [{"id": "p_" + mid[2:], "by": ME}])
    return gid, mid, wrote, calls, started


def _say(proj, gid, text, i=0, final=True, m="a"):
    livewords.piece(
        proj, gid, RUN, {"delta": text, "index": i, "final": final, "message_id": m, "prompt_id": "t"}
    )


def _wait(what):
    end = time.monotonic() + 5
    while not what():
        assert time.monotonic() < end, "nothing came"
        time.sleep(0.01)


@pytest.fixture
def sender(proj, turn):
    t = threading.Thread(target=wordsend.run, args=(proj, turn[0]), daemon=True)
    t.start()
    yield t
    livewords._add(livewords.path(proj, turn[0]), {"end": True})
    t.join(5)
    assert not t.is_alive()


def test_a_text_from_a_phone_starts_one_sender_a_text_from_the_page_none(proj, turn):
    gid, mid, wrote, _, started = turn
    assert len(started) == 1 and started[0][-3:] == ["orch.wordsend", str(proj), gid]
    livewords.begin(proj, gid, RUN, [{"id": "p_bbbbbbbbbbbbbbbb", "by": ME}])
    livewords.begin(proj, gid, RUN, [])
    assert len(started) == 1


def test_without_the_relay_nothing_starts(proj, turn, monkeypatch):
    monkeypatch.setattr(addons, "active", lambda root: {})
    assert wordsend.start(proj, turn[0], turn[1]) is False and len(turn[4]) == 1


def test_each_line_goes_to_the_phone_that_asked_and_the_end_too(proj, turn, sender):
    gid, mid, _, calls, _ = turn
    _say(proj, gid, "Two are open.\n", final=False)
    _wait(lambda: calls)
    _say(proj, gid, "Flour first.", i=1)
    _wait(lambda: len(calls) == 2)
    livewords.saved(proj, gid, "m_answer", mid)
    _wait(lambda: len(calls) == 3)
    assert calls == [(PH, mid, "Two are open."), (PH, mid, "Two are open.\nFlour first."), (PH, mid, "")]


@pytest.mark.parametrize("who", ["another person", "another workspace"])
def test_when_somebody_else_joins_the_phone_reads_nothing_more(proj, turn, sender, who):
    gid, mid, wrote, calls, _ = turn
    _say(proj, gid, "For Lea.")
    _wait(lambda: calls)
    wrote["m_bbbbbbbbbbbbbbbb"] = "ph_marcomarco"
    other = {"id": "p_bbbbbbbbbbbbbbbb", "by": "human:marco"}
    if who == "another workspace":
        other = {"id": "p_cccccccccccccccc", "by": "agent:relay from x", "via": "relay"}
    livewords.begin(proj, gid, RUN, [other])
    _say(proj, gid, "Not for Lea.", m="b")
    _wait(lambda: len(calls) == 2)
    time.sleep(0.1)
    assert calls == [(PH, mid, "For Lea."), (PH, mid, "")]


def test_a_line_waits_for_the_lines_before_it(proj, turn, sender):
    """Two hooks may end in the wrong order, and a key's body is not known as one without its start."""
    gid, mid, _, calls, _ = turn
    _say(proj, gid, "BODY-OF-A-KEY\n", i=1, final=False)
    _say(proj, gid, "Another message.", m="b")
    time.sleep(0.15)
    assert calls == [] and "BODY" in livewords.read(proj, gid)["text"]
    _say(proj, gid, "The start\n", final=False)
    _wait(lambda: calls)
    assert calls[-1] == (PH, mid, "The start\nBODY-OF-A-KEY")
    _say(proj, gid, "The end", i=2)
    _wait(lambda: len(calls) == 2)
    assert calls[-1][2] == "The start\nBODY-OF-A-KEY\nThe end\n\nAnother message."


def test_the_next_turn_has_its_own_sender(proj, turn):
    gid, mid, wrote, calls, _ = turn
    first = threading.Thread(target=wordsend.run, args=(proj, gid), daemon=True)
    first.start()
    _say(proj, gid, "For Lea.")
    _wait(lambda: calls)
    wrote["m_bbbbbbbbbbbbbbbb"] = "ph_marcomarco"
    wordsend._mark(proj, gid).write_text("newer", encoding="utf-8")
    first.join(5)
    assert not first.is_alive() and calls[0] == (PH, mid, "For Lea.")
    assert len(calls) == 1  # the same phone: the newer sender goes on with its words


def test_an_older_relay_ends_it_a_busy_one_only_waits(proj, turn, monkeypatch):
    gid, mid, _, _, _ = turn
    monkeypatch.setattr(wordsend, "PAUSE", 0.05)
    asked = []

    def post(root, phone, m, text):
        asked.append(text)
        err = Refused("no")
        err.status = (429, None, 503, 404)[len(asked) - 1]
        raise err

    monkeypatch.setattr(wordsend, "_post", post)
    _say(proj, gid, "Two are open.")
    assert wordsend.run(proj, gid) == 0 and len(asked) == 4


def test_what_the_relay_gets(proj, monkeypatch):
    from orch import relay

    sent = []
    cfg = {"url": "https://relay.test", "workspace": "ws_aaaaaaaaaa", "token": "orn_" + "x" * 30}
    monkeypatch.setattr(relay, "_cfg", lambda root: cfg)
    monkeypatch.setattr(net, "call_json", lambda *a, **k: sent.append((a, k)))
    key = "-----BEGIN PRIVATE " + "KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n"  # its end is not written yet
    for text in ("Two are open.", "The key:\n" + key, ""):
        wordsend._post(proj, PH, "m_aaaaaaaaaaaaaaaa", text)
    words, hidden, end = (a[3] for a, _ in sent)
    assert sent[0][0][:2] == ("POST", "https://relay.test/v1/live-words") and sent[0][1]["retry"] is False
    assert (words["to"], words["reply_to"], words["type"]) == (PH, "m_aaaaaaaaaaaaaaaa", "text")
    assert words["body"]["text"] == "Two are open." and words["body"]["general"] is True
    assert "MIIEvQ" not in json.dumps(hidden)
    assert end["body"]["live"]["end"] is True and end["body"]["live"]["n"] >= words["body"]["live"]["n"]


def test_push_times_in_plain_words(proj, monkeypatch):
    from orch import relay

    web = {"count": 12, "median_ms": 840, "p90_ms": 2100, "max_ms": 9000}
    monkeypatch.setattr(relay, "_api", lambda root, *a: {"days": 30, "web": web, "app": {"count": 0}})
    assert relay.push_times_text(relay.push_times(proj)).split("\n") == [
        "Until a notification reached the phone, last 30 days:",
        "Browser page: 12 notifications, half within 0.8 s, 9 of 10 within 2.1 s, longest 9.0 s.",
        "Phone app: not measured yet.",
    ]

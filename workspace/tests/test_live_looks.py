"""ORCH-4764: the wrapper of a live session reads the screen (a tmux program each time) only when something
new stands on it. Its terminal's own time says when the tool last drew, with no program: a tool that draws is
working, and a screen that did not change since the last look still shows the same."""

import json
import os
import subprocess
import time

import pytest

from orch import runs, runs_live, tickets

PROMPT = "Bash command\n\n  ls\n\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n"


@pytest.fixture
def live(proj, run, monkeypatch):
    """A working run, a fake pane whose looks are counted, and the time it was last drawn."""
    tid = json.loads(run("ticket", "new", "Look less", "--json", "--by", "human:t")[1])["id"]
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "working", "since": tickets.now()}
    rec["up"] = True
    runs._write(proj, rec)
    pane = {
        "text": "● Working on it\n",
        "drawn": 1000.0,
        "looks": 0,
        "root": proj,
        "tid": tid,
        "run": rec["run"],
    }

    def fake(root, *a, **k):
        if a[0] == "capture-pane":
            pane["looks"] += 1
            tail = "\n@@orch 0 0 0 0 1 120\n" if "@@orch" in a[-1] else ""
            return subprocess.CompletedProcess(a, 0, pane["text"] + tail, "")
        return subprocess.CompletedProcess(a, 0, "0 0\n", "")

    monkeypatch.setattr(runs_live, "tmux", fake)
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: "tmux")  # the pane is there on Windows too
    monkeypatch.setattr(runs_live, "_pane_drawn", lambda: pane["drawn"])
    monkeypatch.setattr(runs_live, "PANE_GRAIN", 0.0)
    return pane


def _confirm(live, memo, now):
    return runs_live.check_confirm(live["root"], live["tid"], live["run"], memo, now=now)


def test_a_tool_that_keeps_drawing_is_looked_at_rarely(live):
    memo = {}
    for i in range(60):  # half a minute of polls, the spinner drew just before each one
        now = 1000.0 + i / 2
        live["drawn"] = now - 0.1
        _confirm(live, memo, now)
    assert live["looks"] == 3  # 60 polls: at 0, 10 and 20 seconds


def test_a_still_screen_is_read_once_then_only_now_and_then(live):
    memo = {}
    for i in range(116):  # 58 seconds, nothing drawn
        _confirm(live, memo, 1002.0 + i / 2)
    assert live["looks"] == 2


def test_a_question_on_the_screen_is_still_found_within_seconds(live):
    memo = {}
    _confirm(live, memo, 1002.0)
    live["text"], live["drawn"] = PROMPT, 1005.0
    asked = next(t / 2 for t in range(2010, 2040) if _confirm(live, memo, t / 2))
    assert asked - 1005.0 <= runs_live.SCREEN_QUIET + runs_live.CONFIRM_SECONDS + 0.5
    assert runs.read(live["root"], live["tid"])["live"]["state"] == "attention"


def test_a_question_under_a_moving_screen_is_found_too(live):
    memo = {}
    _confirm(live, memo, 1000.0)
    live["text"] = PROMPT
    for i in range(1, 30):
        now = 1000.0 + i / 2
        live["drawn"] = now - 0.1
        if _confirm(live, memo, now):
            break
    assert now - 1000.0 <= runs_live.SCREEN_BUSY + runs_live.CONFIRM_SECONDS + 0.5


def test_on_linux_a_question_the_terminals_time_does_not_show_is_still_found(live, monkeypatch):
    monkeypatch.setattr(runs_live, "PANE_GRAIN", 8.0)  # the time moves only once per 8 seconds there
    memo = {}
    _confirm(live, memo, 1002.0)
    live["text"] = PROMPT  # drawn at 1003, and the terminal's time still says 1000
    asked = next(t / 2 for t in range(2007, 2060) if _confirm(live, memo, t / 2))
    assert asked - 1003.0 <= 2 * runs_live.CONFIRM_SECONDS + 0.5
    live["text"] = "● Working on it\n"
    rec = runs.read(live["root"], live["tid"])
    rec["live"] = {"state": "working", "since": tickets.now()}
    runs._write(live["root"], rec)
    live["looks"] = 0
    for i in range(50):  # long still: the looks get rare there too
        _confirm(live, memo, 1010.0 + i / 2)
    assert live["looks"] == 1


def test_without_a_terminal_every_look_happens_as_before(live, monkeypatch):
    monkeypatch.setattr(runs_live, "_pane_drawn", lambda: None)  # Windows, a pipe
    memo = {}
    for i in range(10):
        _confirm(live, memo, 1000.0 + i)
    assert live["looks"] == 10


def test_a_dialog_that_waits_for_a_person_is_not_read_twice_a_second(live, monkeypatch):
    rec = runs.read(live["root"], live["tid"])
    rec["live"] = {"state": "attention", "since": tickets.now()}
    runs._write(live["root"], rec)
    asked = {"n": 0, "why": "dialog"}

    def reason(*a, **k):
        asked["n"] += 1
        return asked["why"]

    monkeypatch.setattr(runs_live, "_hold_reason", reason)
    memo = {}
    args = (live["root"], live["tid"], live["run"], memo)
    for i in range(40):
        assert runs_live.check_attention(*args, now=1002.0 + i / 2) is False
    assert asked["n"] == 1
    asked["why"], live["drawn"] = None, 1022.0  # answered: the tool drew, the dialog is gone
    assert any(runs_live.check_attention(*args, now=1022.0 + i / 2) for i in range(12))


def test_the_account_question_is_looked_for_only_on_a_new_screen(live, monkeypatch):
    looks, found = [], {"q": None}

    def question(root, rec):
        looks.append(1)
        return found["q"]

    monkeypatch.setattr(runs_live, "account_question", question)
    monkeypatch.setattr(runs_live, "_client_idle", lambda *a: 0.0)  # a person is at the keyboard
    clock = {"t": 1002.0}
    monkeypatch.setattr(time, "time", lambda: clock["t"])
    memo = {}

    def look():
        clock["t"] += runs_live.ACCOUNT_EVERY
        runs_live.check_account(live["root"], live["tid"], live["run"], memo, now=clock["t"])

    for _ in range(5):
        look()
    assert len(looks) == 1
    found["q"], live["drawn"] = {"on": True, "held": False}, clock["t"]
    for _ in range(3):  # the question stands there: every look counts until it is answered
        look()
    assert len(looks) == 4


@pytest.mark.skipif(os.name == "nt", reason="no terminal devices on Windows")
def test_the_terminals_time_moves_when_the_tool_draws(monkeypatch):
    import pty

    a, b = pty.openpty()
    try:
        monkeypatch.setattr(runs_live, "_PANE_FD", b)
        before = time.time()
        os.write(b, b"x")
        assert runs_live._pane_drawn() >= before - 1.0
    finally:
        os.close(a)
        os.close(b)
    r, w = os.pipe()
    try:
        monkeypatch.setattr(runs_live, "_PANE_FD", w)
        assert runs_live._pane_drawn() is None
    finally:
        os.close(r)
        os.close(w)

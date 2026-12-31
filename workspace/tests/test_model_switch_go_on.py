"""The move to another model in a live session: the go-on message always goes in, a session at an empty
prompt with a message in line is not left "working", and the computer's default model is never changed.

31 Dec: two helpers stood still for hours. orch typed `/model opus` (which saves the default) and the notice
one second later; the notice was lost, and the identical notice of the turn before, still on screen, made it
look delivered."""

import os
import subprocess

from test_live_submit import _at, _screen, _stuck, _ticket
from test_modelpick import _sonnet_ticket

from orch import runs, runs_live, runs_switch, tickets

ROWS = [
    "Default (recommended)  Opus 5.6 · x",
    "Opus 5.6   x",
    "Fable 5.2   x",
    "Sonnet 5.6 ✔   x",
    "Haiku 5.5   x",
]


def _picker(cursor):
    rows = [f"  {'❯' if i == cursor else ' '} {i + 1}.  {r}" for i, r in enumerate(ROWS)]
    foot = "  ↑/↓ to navigate · s to use this session only · enter to save · esc to cancel"
    return "\n".join(["  Select model", *rows, foot])


def _claude(proj, monkeypatch, picker=True, confirm=False, cursor=3):
    """A fake tmux that behaves like Claude Code's prompt and model picker."""
    tid = _sonnet_ticket(proj)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "idle", "since": tickets.now()}
    rec["up"] = True
    rec["model_switch"] = {"to": "opus", "at": tickets.now()}
    runs._write(proj, rec)
    sent, ui = [], {"typed": "", "open": False, "cursor": cursor}

    def fake(root, *a, **k):
        if a[0] == "send-keys":
            key = a[-1]
            sent.append(key)
            if key == "Enter" and ui.get("ask"):
                ui["ask"] = False
            elif key == "Enter":
                ui["open"] = picker and ui["typed"] == "/model"
                ui["typed"] = ""
            elif key in ("Up", "Down") and ui["open"]:
                ui["cursor"] += -1 if key == "Up" else 1
            elif key == "s" and ui["open"] and confirm:
                ui["open"], ui["ask"] = False, True
            elif key in ("s", "Escape") and ui["open"]:
                ui["open"] = False
            else:
                ui["typed"] += key
        if a[0] == "capture-pane":
            pane = _picker(ui["cursor"]) if ui["open"] else _screen("")
            if ui.get("ask"):
                pane = "  Switch model?\n\n  ❯ 1. Yes, switch to Opus 5.6\n    2. No, go back"
            return subprocess.CompletedProcess(a, 0, pane, "")
        return subprocess.CompletedProcess(a, 0, "", "")

    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", fake)
    for mod, name in (
        (runs_live, "PASTE_DELAY"),
        (runs_switch, "MODEL_SWITCH_DELAY"),
        (runs_live, "CALM_SECONDS"),
    ):
        monkeypatch.setattr(mod, name, 0)
    monkeypatch.setattr(runs_switch, "PICKER_WAIT", 0)
    monkeypatch.setattr(runs_live, "_hold_reason", lambda *a, **k: None)
    runs.pending_add(proj, tid, "orch", "message", "Model moved up to Opus. Go on with the ticket.")
    return tid, sent


def _switch(proj, tid):
    """The watcher's two looks: the screen stands still, then the model changes. Nothing else goes in."""
    return [runs_live.deliver(proj, tid, watcher=True) for _ in range(2)]


def _deliver_until_sent(proj, tid):
    for _ in range(4):
        if runs_live.deliver(proj, tid, watcher=True):
            return True
    return False


def test_the_model_changes_for_this_session_only_and_the_go_on_message_follows(proj, monkeypatch):
    tid, sent = _claude(proj, monkeypatch)
    line = runs_live.notice_line(tid, False)
    assert _switch(proj, tid) == [0, 0]  # the change alone: the notice never goes in on its heels
    assert sent == ["/model", "Enter", "Up", "Up", "s"]  # "s": this session only, no saved default
    assert runs.read(proj, tid)["model"] == "opus"
    assert _deliver_until_sent(proj, tid)
    assert sent[5:] == [line, "Enter"]


def test_the_question_whether_to_switch_is_answered_before_the_go_on_message(proj, monkeypatch):
    """A conversation with history: Claude Code asks "Switch model?" after the choice (seen on 2.1.358)."""
    tid, sent = _claude(proj, monkeypatch, confirm=True)
    monkeypatch.setattr(runs_switch, "PICKER_WAIT", 2)
    assert _switch(proj, tid) == [0, 0]
    assert sent == ["/model", "Enter", "Up", "Up", "s", "Enter"]
    assert runs.read(proj, tid)["model"] == "opus"
    assert _deliver_until_sent(proj, tid)


def test_the_cursor_may_start_on_the_default_row(proj, monkeypatch):
    tid, sent = _claude(proj, monkeypatch, cursor=0)
    assert _switch(proj, tid) == [0, 0]
    assert sent == ["/model", "Enter", "Down", "s"] and runs.read(proj, tid)["model"] == "opus"


def test_a_hook_never_drives_the_model_list(proj, monkeypatch):
    """The tool waits for its own end-of-turn hook: only the wrapper's watcher changes the model."""
    tid, sent = _claude(proj, monkeypatch)
    assert runs_live.deliver(proj, tid) == 0 and sent == []
    assert runs.read(proj, tid)["model_switch"]["to"] == "opus"


def test_a_working_screen_that_keeps_drawing_is_never_typed_into(proj, run, monkeypatch):
    tid, rn, item, sent, screen = _stuck(proj, run, monkeypatch, pane=_screen(""))
    seen, before = iter(range(1000)), list(sent)
    screen["pane"] = lambda: _screen("", above=f"working {next(seen)}")
    for sec in range(100, 900, 50):
        assert _at(proj, tid, rn, sec) is None
    assert sent == before


def test_a_picker_that_never_shows_does_not_hold_the_go_on_message(proj, monkeypatch):
    tid, sent = _claude(proj, monkeypatch, picker=False)
    assert _deliver_until_sent(proj, tid)
    assert "/model opus" not in sent and sent[-2:] == [runs_live.notice_line(tid, False), "Enter"]
    assert "model_switch" not in runs.read(proj, tid)


def test_the_same_line_from_the_turn_before_does_not_hide_a_lost_notice(proj, run, monkeypatch):
    tid = _ticket(run)
    before = _screen("", above="❯ " + runs_live.notice_line(tid, False))
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "idle", "since": tickets.now()}
    rec["up"] = True
    runs._write(proj, rec)
    sent = []

    def fake(root, *a, **k):
        if a[0] == "send-keys":
            sent.append(a[-1])
        if a[0] == "capture-pane":
            out = before + ("\n@@orch 0 3 2 0 1 200\n" if ";" in a else "")
            return subprocess.CompletedProcess(a, 0, out, "")
        if a[0] == "display-message":
            return subprocess.CompletedProcess(a, 0, "0 3\n", "")
        return subprocess.CompletedProcess(a, 0, "", "")

    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "tmux", fake)
    monkeypatch.setattr(runs_live, "PASTE_DELAY", 0)
    monkeypatch.setattr(runs_live, "_hold_reason", lambda *a, **k: None)
    runs.pending_add(proj, tid, "human:lume", "message", "go on")
    assert runs_live.deliver(proj, tid, watcher=True) == 1
    did = [_at(proj, tid, rec["run"], s) for s in (3, 5)]
    assert did == [None, "typed_again"] and sent.count(runs_live.notice_line(tid, False)) == 2


def test_an_empty_prompt_with_a_message_in_line_counts_as_idle_and_gets_it_again(proj, run, monkeypatch):
    tid, rn, item, sent, screen = _stuck(proj, run, monkeypatch, pane=_screen(""))
    screen["pane"] = _screen("", above="> " + runs_live.notice_line(tid, False))  # looks delivered
    ended, line = [], runs_live.notice_line(tid, False)
    assert _at(proj, tid, rn, 100) is None  # first look at this pane
    assert _at(proj, tid, rn, 150) == "not_taken"
    assert runs.read(proj, tid)["live"]["state"] == "idle"
    assert runs_live.retry_deliver(proj, tid, rn, {}) == "sent" and sent.count(line) == 2
    # lost again: the helper is started again (one step at a time), inside the five minutes
    assert _at(proj, tid, rn, 100) is None
    assert _at(proj, tid, rn, 140) == "not_taken"
    assert runs_live.retry_deliver(proj, tid, rn, {}) is None
    assert _at(proj, tid, rn, 1, end=lambda: ended.append(1)) == "gave_up" and ended == [1]
    assert [i["id"] for i in runs.undelivered(proj, tid)][0] == item["id"]


def test_a_notice_the_tool_took_is_never_typed_again(proj, run, monkeypatch):
    tid, rn, item, sent, screen = _stuck(proj, run, monkeypatch, pane=_screen(""))
    runs_live.event(proj, "working", rn, tid, None)  # the tool's own "a prompt went in" hook
    before = list(sent)
    for sec in (100, 150, 300):
        assert _at(proj, tid, rn, sec) is None
    assert sent == before and runs.read(proj, tid)["live"]["state"] == "working"


def test_working_at_an_empty_prompt_that_stands_still_becomes_idle(proj, run, monkeypatch):
    tid, rn, item, sent, screen = _stuck(proj, run, monkeypatch, pane=_screen(""))
    rec = runs.read(proj, tid)
    rec.pop("submit")  # no notice out, yet "working" and a message in line
    runs._write(proj, rec)
    memo = {}
    assert runs_live.retry_deliver(proj, tid, rn, memo, now=1000.0) is None
    assert runs_live.retry_deliver(proj, tid, rn, memo, now=1100.0) is None
    assert runs_live.retry_deliver(proj, tid, rn, memo, now=1260.0) == "sent"

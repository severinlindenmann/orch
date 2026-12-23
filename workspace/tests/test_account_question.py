"""ORCH-4650: Claude's "This session belongs to another account" question in a live helper session is answered
by orch (the owner's hand-made manager-tick script did it before): in the wrapper's own look and in one
`orch run tend` pass. The screen is the real one of 5 Dec 2026 (ORCH-3267), with example accounts."""

import os
import secrets
import shutil
import subprocess
import sys
import time

import pytest

from orch import adapters, brake, runs, runs_live, runwatch, tend, tickets

B = "─" * 60
OPTIONS = [
    "Exit Claude Code",
    "Change login",
    "Copy to b@example.com and continue",
    "Continue, and don't ask again for a@example.com (TEAM) →",
]


def _question(at, options=OPTIONS, below=()):
    rows = [f"{'❯' if i == at else ' '} {o}" for i, o in enumerate(options)]
    return "\n".join(
        ["❯ New input on orch ticket", B, "  This session belongs to another account", ""]
        + ["  Started as    a@example.com (TEAM)", "  Logged in as  b@example.com", ""]
        + ["  " + r for r in rows]
        + ["    b@example.com", "", "  Enter to confirm · Esc to exit", *below]
    )


def _prompt(box=""):
    return "\n".join(["ready", B, f"❯ {box}", B, "  auto mode on", ""])


class Screen:
    """The tool behind a fake tmux: the question, then its prompt; Up brings the held-back message back."""

    def __init__(self):
        self.at, self.asking, self.box, self.sent, self.keys = 0, True, "", [], []
        self.options, self.lose, self.idle, self.resends, self.pane = OPTIONS, 0, None, False, None

    def text(self):
        if self.pane is not None:
            return self.pane
        return _question(self.at, self.options) if self.asking else _prompt(self.box)

    def key(self, k):
        self.keys.append(k)
        if self.lose:
            self.lose -= 1
        elif self.asking and k == "Down":
            self.at = min(self.at + 1, len(self.options) - 1)
        elif self.asking and k == "Enter":
            self.asking = False
            self.chose = self.options[self.at]
            if self.resends:
                self.box = "the held message"
        elif k == "Up":
            self.box = "the held message"
        elif k == "Enter" and self.box:
            self.sent.append(self.box)
            self.box = ""

    def tmux(self, root, *a, **k):
        out = ""
        if a[0] == "send-keys":
            self.key(a[-1])
        elif a[0] == "capture-pane":
            out = self.text()
            if ";" in a:
                rows = out.split("\n")
                cy = next((i for i, r in enumerate(rows) if r.startswith("❯") and not self.asking), 0)
                out += f"\n@@orch 0 {cy} {2 + len(self.box)} 0 1 200\n"
        elif a[0] == "list-clients" and self.idle is not None:
            out = f"{int(time.time() - self.idle)}\n"
        return subprocess.CompletedProcess(a, 0, out, "")


@pytest.fixture
def screen(monkeypatch):
    s = Screen()
    monkeypatch.setattr(runs_live, "tmux", s.tmux)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: True)
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    for name in ("PASTE_DELAY", "ACCOUNT_SETTLE", "ACCOUNT_WAIT"):
        monkeypatch.setattr(runs_live, name, 0)
    return s


@pytest.fixture
def helper(proj, new_ticket):
    def make(state="idle", agent="claude"):
        tid = new_ticket()
        rec = runs.claim(proj, tid, "human:t", agent, "live", pid=os.getpid())
        rec["live"] = {"state": state, "since": tickets.now()}
        rec["up"] = True
        runs._write(proj, rec)
        return tid, rec["run"]

    return make


def _said(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"] if "account question" in h["text"]]


@pytest.mark.parametrize("state", ["idle", "working", "attention"])
def test_one_tend_pass_answers_the_question_and_sends_the_held_message(proj, helper, screen, state):
    tid, _ = helper(state)
    res = tend.run(proj)
    assert [(a["ticket"], a["action"], a["done"]) for a in res["actions"]] == [(tid, "account", True)]
    assert screen.keys == ["Down", "Down", "Down", "Enter", "Up", "Enter"]  # what the script pressed
    assert screen.chose.startswith("Continue, and don't ask again")
    assert screen.sent == ["the held message"]
    assert len(_said(proj, tid)) == 1
    assert "account" not in [a["action"] for a in tend.run(proj)["actions"]]  # gone: nothing more
    assert screen.keys[6:] == []


def test_a_dry_run_only_says_it(proj, helper, screen):
    helper()
    res = tend.run(proj, dry_run=True)
    assert [(a["action"], a["done"]) for a in res["actions"]] == [("account", False)]
    assert "would be sent on" in tend.text(res, dry_run=True) and screen.keys == []


def test_a_lost_key_never_confirms_the_wrong_row(proj, helper, screen):
    """The script pressed Down three times blind; one key lost there would have chosen another row."""
    tid, run = helper()
    screen.lose = 2
    assert runs_live.answer_account(proj, tid, run)
    assert screen.keys[:6] == ["Down"] * 5 + ["Enter"] and screen.chose.startswith("Continue, and")


def test_keys_that_never_arrive_press_no_enter(proj, helper, screen):
    tid, run = helper()
    screen.lose = 99
    assert runs_live.answer_account(proj, tid, run) is None
    assert set(screen.keys) == {"Down"} and _said(proj, tid) == []


def test_no_old_message_is_sent_again_when_none_was_held_back(proj, helper, screen, monkeypatch):
    tid, run = helper()
    real = screen.text
    monkeypatch.setattr(screen, "text", lambda: real().replace("❯ New input on orch ticket", "● All done."))
    assert runs_live.answer_account(proj, tid, run)
    assert screen.keys == ["Down", "Down", "Down", "Enter"] and screen.sent == []


def test_a_message_still_in_the_box_is_sent_without_up(proj, helper, screen):
    tid, run = helper()
    screen.resends = True
    assert runs_live.answer_account(proj, tid, run)
    assert screen.keys[3:] == ["Enter", "Enter"] and screen.sent == ["the held message"]


def test_nothing_is_sent_again_when_the_tool_went_on_by_itself(proj, helper, screen, monkeypatch):
    tid, run = helper()
    real = screen.key

    def key(k):
        real(k)
        if k == "Enter":  # its prompt hook says it works now
            rec = runs.read(proj, tid)
            rec["live"] = {"state": "working", "since": "2026-12-22T10:00:00Z"}
            runs._write(proj, rec)

    monkeypatch.setattr(screen, "key", key)
    assert runs_live.answer_account(proj, tid, run)
    assert screen.keys == ["Down", "Down", "Down", "Enter"]


@pytest.mark.parametrize(
    "pane",
    [
        _question(0, OPTIONS[:2]),  # the row to choose is not offered
        _question(0, below=[B, "❯ ", B, "  auto mode on"]),  # quoted in the output, the prompt is below
        _prompt("This session belongs to another account"),
        "Do you want to proceed?\n❯ 1. Yes\n  2. No\n\nEnter to confirm",
    ],
)
def test_any_other_screen_gets_no_key(proj, helper, screen, pane):
    tid, run = helper("working")
    screen.pane = pane
    assert runs_live.answer_account(proj, tid, run) is None
    assert "account" not in [a["action"] for a in tend.plan(proj)] and screen.keys == []


def test_a_person_at_the_keyboard_is_left_to_answer(proj, helper, screen):
    tid, run = helper()
    screen.idle = 2
    assert runs_live.answer_account(proj, tid, run) is None and screen.keys == []
    screen.idle = 60
    assert runs_live.answer_account(proj, tid, run)


def test_the_sessions_own_wrapper_answers_without_a_repeat(proj, helper, screen):
    tid, run = helper("working")
    memo = {}
    assert runs_live.check_account(proj, tid, run, memo, now=100.0) is True
    assert len(_said(proj, tid)) == 1
    screen.asking, screen.at = True, 0
    assert runs_live.check_account(proj, tid, run, memo, now=102.0) is False  # within ACCOUNT_EVERY
    assert runs_live.check_account(proj, tid, run, memo, now=106.0) is True


def test_the_wrapper_looks_also_while_a_notice_waits_to_be_taken(proj, helper, screen, monkeypatch):
    """The question comes up when orch's notice goes in, so the look may not wait for the notice's check; and
    the time at the question does not count against the notice."""
    tid, run = helper("working")
    rec = runs.read(proj, tid)
    rec["submit"] = {"at": "2026-12-22T08:00:00Z", "line": "the held message", "unknown": 3}
    runs._write(proj, rec)
    checked = []
    monkeypatch.setattr(runs_live, "SUBMIT_POLL", 0)
    monkeypatch.setattr(runs_live, "check_submit", lambda *a, **k: checked.append(screen.asking))

    class Proc:
        looks = 0

        def poll(self):
            self.looks += 1
            return 0 if checked or self.looks > 50 else None

        def terminate(self):
            raise AssertionError("the session was ended")

    runs_live.watch_submit(proj, tid, run, Proc())
    assert checked == [False] and screen.sent == ["the held message"]
    s = runs.read(proj, tid)["submit"]
    assert s["at"] > "2026-12-22T08:00:00Z" and s["unknown"] == 0


def test_nothing_is_answered_while_automation_is_paused(proj, helper, screen, monkeypatch):
    tid, run = helper()
    monkeypatch.setattr(brake, "paused", lambda root: {"by": "human:t"})
    assert runs_live.check_account(proj, tid, run, {}, now=100.0) is False
    assert tend.run(proj)["actions"] == [] and screen.keys == []


def test_only_a_tool_that_names_the_question_is_looked_at(proj, helper, screen):
    assert "account_question" not in (adapters.load("generic", proj).get("live") or {})
    tid, run = helper(agent="generic")
    assert runs_live.answer_account(proj, tid, run) is None and screen.keys == []


# The same question drawn by a real program in a real terminal session.
FAKE = r"""
import os, sys, tty
out = sys.argv[1]
OPTIONS = ["Exit Claude Code", "Change login", "Copy to b@example.com and continue",
           "Continue, and don't ask again for a@example.com"]
B = "─" * 60
tty.setraw(0)
at, asking, box = 0, True, ""
def draw():
    if asking:
        rows = ["❯ held message", B, "  This session belongs to another account", ""]
        rows += [("  ❯ " if i == at else "    ") + o for i, o in enumerate(OPTIONS)]
        rows += ["", "  Enter to confirm · Esc to exit"]
        put = ""
    else:
        rows = ["ready", B, "❯ " + box, B, "  auto mode on"]
        put = f"\x1b[3;{3 + len(box)}H"
    os.write(1, ("\x1b[2J\x1b[H" + "\r\n".join(rows) + put).encode())
def note(text):
    with open(out, "a") as f:
        f.write(text + "\n")
draw()
while True:
    data = os.read(0, 64)
    if not data:
        break
    if asking and data in (b"\x1b[B", b"\x1bOB"):
        at = min(at + 1, 3)
    elif asking and data == b"\r":
        note("chose " + OPTIONS[at])
        if at == 0:
            break
        asking = False
    elif not asking and data in (b"\x1b[A", b"\x1bOA"):
        box = "held message"
    elif not asking and data == b"\r" and box:
        note("sent " + box)
        box = ""
    draw()
"""


@pytest.mark.slow
@pytest.mark.skipif(os.name == "nt" or not shutil.which("tmux"), reason="needs tmux")
def test_a_real_terminal_session_goes_on_after_one_pass(proj, helper, tmp_path, monkeypatch):
    sock = "orch-test-" + secrets.token_hex(4)
    monkeypatch.setattr(runs_live, "socket_name", lambda root: sock)
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    script, out = tmp_path / "fake.py", tmp_path / "out.txt"
    script.write_text(FAKE, encoding="utf-8")
    tid, _ = helper()
    try:
        r = runs_live.tmux(
            proj, "new-session", "-d", "-x", "160", "-y", "40", "-s", tid,
            "--", sys.executable, str(script), str(out),
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        end = time.monotonic() + 10
        while runs_live.account_question(proj, runs.read(proj, tid)) is None and time.monotonic() < end:
            time.sleep(0.05)
        assert [a["action"] for a in tend.run(proj)["actions"]] == ["account"]
        end = time.monotonic() + 5
        while "sent" not in out.read_text() and time.monotonic() < end:
            time.sleep(0.05)
        assert out.read_text().splitlines() == [
            "chose Continue, and don't ask again for a@example.com",
            "sent held message",
        ]
    finally:
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, timeout=20)

"""ORCH-6911: Stop really stops the answer, and the helper is free for the next message right after it."""

import json
import os
import secrets
import shutil
import subprocess
import sys
import time

import pytest

from orch import chat, runs, runs_live, stopstep, tend, tickets

_tmux = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("tmux"), reason="needs tmux (not on Windows, not installed here)"
)

# A boxed tool at work: its clock moves until Escape, then it stands still. `back`: it puts this text back into
# its box when it is stopped (Ctrl+U empties it). `deaf`: it does not hear Escape.
TOOL = r"""
import os, select, sys, time, tty
back, deaf, log = sys.argv[1], sys.argv[2] == "deaf", sys.argv[3]
tty.setraw(0)
work, box, n = True, "", 0
def draw():
    line = "─" * 60
    rows = [f"Working {n}" if work else "Interrupted", line, "> " + box, line, "  auto mode on"]
    os.write(1, b"\x1b[2J\x1b[H" + "\r\n".join(rows).encode() + f"\x1b[3;{3 + len(box)}H".encode())
draw()
while True:
    if not select.select([0], [], [], 0.2)[0]:
        if work:
            n += 1
            draw()
        continue
    data = os.read(0, 4096)
    if not data:
        break
    with open(log, "ab") as f:
        f.write(data)
    if data == b"\x1b" and not deaf:
        work, box = False, back
    elif data == b"\x15":
        box = ""
    elif not work and data not in (b"\r", b"\x1b"):
        box += data.decode()
    draw()
"""


@pytest.fixture
def tool(proj, tmp_path, monkeypatch):
    sock = "orch-test-" + secrets.token_hex(4)
    monkeypatch.setattr(runs_live, "socket_name", lambda root: sock)
    script, log = tmp_path / "tool.py", tmp_path / "keys"
    script.write_text(TOOL, encoding="utf-8")

    def start(tid, back="", deaf=False):
        r = runs_live.tmux(
            proj, "new-session", "-d", "-x", "200", "-y", "50", "-s", tid, "--",
            sys.executable, str(script), back, "deaf" if deaf else "", str(log),
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        end = time.monotonic() + 10
        while "Working" not in runs_live._pane_text(proj, tid):
            assert time.monotonic() < end, "the tool is not up"
            time.sleep(0.05)
        return _claim(proj, tid, "live", state="working")

    yield start, log
    subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, timeout=20)


def _claim(proj, tid, mode, state=None, **more):
    rec = runs.claim(proj, tid, "human:t", "claude", mode, pid=os.getpid())
    if state:
        rec["live"] = {"state": state, "since": tickets.now()}
        rec["up"] = state != "starting"
    rec.update(more)
    runs._write(proj, rec)
    return rec


@_tmux
@pytest.mark.slow
def test_a_stopped_chat_answer_leaves_the_helper_free_for_the_next_message(proj, tool):
    start, log = tool
    gid = tickets.ensure_general(proj, "human:t")
    rec = start(gid)
    assert chat._helper_busy(proj, gid)
    assert stopstep.stop(proj, gid) == "step"
    assert "Interrupted" in runs_live._pane_text(proj, gid) and log.read_bytes() == b"\x1b"
    now = runs.read(proj, gid)
    assert now["run"] == rec["run"] and now["live"]["state"] == "idle"  # the session stays, at its prompt
    assert not chat._helper_busy(proj, gid) and stopstep.by_person(now)
    assert chat.status(proj)["stopped_at"] == now["live"]["since"]
    runs.pending_add(proj, gid, "human:t", "message", "Something else")
    assert runs_live.deliver(proj, gid) == 1  # the next message goes in
    assert chat.status(proj)["stopped_at"] is None  # and the helper is at work again


@_tmux
@pytest.mark.slow
def test_orchs_own_line_put_back_into_the_box_is_cleared_a_persons_text_is_not(proj, tool):
    start, log = tool
    tid = tickets.ensure_general(proj, "human:t")
    start(tid, back=runs_live.notice_line(tid, False))
    assert stopstep.stop(proj, tid) == "step"
    assert log.read_bytes() == b"\x1b\x15" and runs.read(proj, tid)["live"]["state"] == "idle"
    other = tickets.ensure_session(proj, "empty", "human:t")
    log.unlink()
    start(other, back="my own half sentence")
    stopstep.stop(proj, other)
    assert log.read_bytes() == b"\x1b" and "my own half sentence" in runs_live._pane_text(proj, other)


@_tmux
@pytest.mark.slow
def test_a_tool_that_goes_on_is_never_called_free(proj, tool, monkeypatch):
    monkeypatch.setattr(stopstep, "SETTLE_SECONDS", 2.5)
    start, _ = tool
    tid = tickets.ensure_general(proj, "human:t")
    start(tid, deaf=True)
    stopstep.stop(proj, tid)
    assert chat._helper_busy(proj, tid)


@pytest.mark.parametrize(
    "mode, state, more",
    [
        ("oneshot", None, {}),  # one turn at a time: the turn is the whole answer
        ("live", "starting", {}),  # not up yet: the stop key would reach nothing
        ("live", "working", {"submit": {"at": "2026-12-31T10:00:00Z", "line": "x"}}),  # its task not read yet
        ("live", "working", {"agent": "generic"}),  # a tool without a stop key
    ],
)
def test_a_helper_with_no_step_to_stop_ends(proj, run, monkeypatch, mode, state, more):
    gid = tickets.ensure_general(proj, "human:t")
    rec = _claim(proj, gid, mode, state, **more)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: mode == "live")
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: pytest.fail("no key goes out"))
    ended = []
    monkeypatch.setattr(
        runs_live, "stop", lambda root, t, hold=False, run=None: ended.append((t, hold, run)) or True
    )
    code, out, err = run("run", "interrupt", gid, "--json")
    assert code == 0 and json.loads(out)["ended"] is True, err
    assert ended == [(gid, True, rec["run"])]  # held: what waited does not start it again by itself


def test_a_claim_made_by_hand_is_never_ended(proj, run, new_ticket):
    tid = new_ticket()
    assert run("run", "claim", tid, "--session", "mine")[0] == 0
    before = runs.read(proj, tid)
    assert before.get("hand")
    code, _, err = run("run", "interrupt", tid)
    assert code == 2 and "no step to stop" in err and runs.read(proj, tid)["run"] == before["run"]


def test_the_watcher_leaves_a_helper_a_person_stopped(proj, run, new_ticket, monkeypatch):
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: False)
    monkeypatch.setattr(runs_live, "deliver", lambda root, t, stop=None: 0)
    tid = new_ticket()
    run("check", "add", tid, "Write the page")
    run("ticket", "status", tid, "active")
    long_ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 90))
    rec = _claim(proj, tid, "live", "idle", started_at="2026-12-01T10:00:00Z")
    rec["live"]["since"] = long_ago
    runs._write(proj, rec)
    assert "nudge" in [r["action"] for r in tend.plan(proj)]  # quiet by itself: sent on
    rec["stopped_since"] = long_ago
    runs._write(proj, rec)
    assert "nudge" not in [r["action"] for r in tend.plan(proj)]

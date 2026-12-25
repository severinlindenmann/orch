"""The terminal server after a tmux update (ORCH-5231): the next live start goes to a fresh server, running
helpers stay, a start that dies at once says why, doctor names the old server."""

import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

from orch import cli_leave, runs, runs_live, termserver, tickets


def _tmux_answers():
    """A real tmux says its version; the stand-in of the fake-clock check (clock.yml) refuses everything."""
    exe = None if os.name == "nt" else shutil.which("tmux")
    return bool(exe) and subprocess.run([exe, "-V"], capture_output=True, timeout=30).returncode == 0


needs_tmux = pytest.mark.skipif(
    not _tmux_answers(), reason="needs a real tmux (not on Windows, not installed here, or CI's fake clock)"
)


def _until(fn, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if v := fn():
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


@pytest.fixture
def servers(proj):
    yield proj
    for sock in {*termserver.servers(proj), runs_live.socket_name(proj)}:
        runs_live.tmux(proj, "kill-server", server=sock)


def _old_server(proj, tmp_path, name="t_old001"):
    """A server started from a tmux of its own, which an update then removes."""
    exe = tmp_path / "cellar" / "tmux"
    exe.parent.mkdir()
    shutil.copy(os.path.realpath(shutil.which("tmux")), exe)
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    base = runs_live.socket_name(proj)
    subprocess.run(
        [str(exe), "-L", base, "new-session", "-d", "-s", name, "--", "sleep", "300"], env=env, check=True
    )
    return exe


def _session(proj, name, *cmd, server=None):
    r = runs_live.tmux(proj, "new-session", "-d", "-s", name, "--", *(cmd or ("sleep", "300")), server=server)
    assert r.returncode == 0, r.stderr


@needs_tmux
def test_a_good_server_is_kept(servers):
    base = runs_live.socket_name(servers)
    assert termserver.ready(servers) == base  # none runs yet
    _session(servers, "t_aaa111")
    assert termserver.problem(servers, base) is None
    assert termserver.ready(servers) == base
    assert not termserver._file(servers).exists() and termserver.doctor(servers) == []


@needs_tmux
def test_after_tmux_is_removed_the_next_start_gets_a_fresh_server_and_the_old_helper_stays(servers, tmp_path):
    base = runs_live.socket_name(servers)
    exe = _old_server(servers, tmp_path)
    assert termserver.problem(servers, base) is None
    exe.unlink()
    assert termserver.problem(servers, base) == "removed"

    new = termserver.ready(servers)
    assert new == termserver._name(servers, 2) != base and termserver.servers(servers) == [new, base]
    assert termserver.ready(servers) == new  # and stays there
    _session(servers, "t_new001")
    # each command finds the server its session is in
    assert runs_live.session_exists(servers, "t_old001") and runs_live.session_exists(servers, "t_new001")
    assert termserver.where(servers, "t_old001") == base and termserver.where(servers, "t_new001") == new

    rows = [r for r in cli_leave.install_checks(servers) if r["name"] == "terminal server"]
    assert len(rows) == 1 and not rows[0]["ok"] and "removed" in rows[0]["fact"] and rows[0]["next"]

    runs_live.tmux(servers, "kill-session", "-t", runs_live.target("t_old001"))  # its last helper ends
    _until(lambda: termserver._identity(servers, base) is None)
    termserver.tidy(servers)
    assert termserver.servers(servers) == [new] and termserver.doctor(servers) == []
    assert runs_live.session_exists(servers, "t_new001")


@needs_tmux
def test_a_server_whose_programs_cannot_read_the_folder_is_left(servers, monkeypatch):
    """macOS cannot be made to refuse a folder in a test: the server looks at a folder that is not there."""
    base = runs_live.socket_name(servers)
    _session(servers, "t_aaa111")
    real = runs_live.tmux

    def refused(root, *a, **k):
        if a[0] == "run-shell":
            script = a[1].split(" ", 1)[1].strip("'")
            with open(script, encoding="utf-8") as f:
                text = f.read()
            with open(script, "w", encoding="utf-8") as f:
                f.write(text.replace(str(root), str(root) + "-refused"))
        return real(root, *a, **k)

    monkeypatch.setattr(runs_live, "tmux", refused)
    assert termserver.problem(servers, base) == "blind"
    assert termserver.ready(servers) != base


@needs_tmux
def test_a_server_that_does_not_answer_is_not_judged(proj, monkeypatch):
    def slow(root, *a, **k):
        raise subprocess.TimeoutExpired("tmux", 5)

    monkeypatch.setattr(runs_live, "tmux", slow)
    assert termserver.ready(proj) == runs_live.socket_name(proj)
    assert not termserver._file(proj).exists()


def _says(rc, err="", out=""):
    return lambda root, *a, **k: subprocess.CompletedProcess(a, rc, out, err)


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_a_server_todays_tmux_cannot_talk_to_is_left_but_not_forgotten(proj, monkeypatch):
    termserver._save(proj, 2, [1])
    monkeypatch.setattr(runs_live, "tmux", _says(1, "protocol version mismatch (client 9, server 8)"))
    assert termserver.problem(proj, runs_live.socket_name(proj)) == "replaced"
    termserver.tidy(proj)
    assert termserver._numbers(proj) == (2, [1])
    monkeypatch.setattr(runs_live, "tmux", _says(1, "no server running on /tmp/x"))
    termserver.tidy(proj)
    assert termserver._numbers(proj) == (2, [])


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_a_folder_no_server_can_read_does_not_make_ever_more_servers(proj, monkeypatch):
    monkeypatch.setattr(termserver, "problem", lambda root, sock: "blind")
    monkeypatch.setattr(termserver, "_identity", lambda root, sock: None)
    monkeypatch.setattr(termserver, "tidy", lambda root: None)
    names = {termserver.ready(proj) for _ in range(8)}
    assert len(names) == 2 and len(termserver.servers(proj)) == 3


@needs_tmux
def test_ctrl_c_with_a_window_number_never_reaches_another_session(servers):
    _session(servers, "t_aaa111")
    win = runs_live.tmux(servers, "display-message", "-p", "-t", "=t_aaa111:", "#{window_id}").stdout.strip()
    assert runs_live.tmux(servers, "send-keys", "-t", f"=t_bbb222:{win}", "C-c").returncode != 0
    assert runs_live.tmux(servers, "send-keys", "-t", f"=t_aaa111:{win}", "C-c").returncode == 0


@needs_tmux
def test_a_start_tried_again_during_cleanup_keeps_its_new_session(servers, new_ticket, monkeypatch):
    tid = new_ticket()
    _dead_start(servers, tid, "sh", "-c", "sleep 0.2")

    def again(root, t, at=None):
        p = runs.record_path(root, t)
        doc = json.loads(p.read_text(encoding="utf-8"))
        p.write_text(json.dumps({**doc, "run": "r_again01"}), encoding="utf-8")

    monkeypatch.setattr(runs, "check_start_timeout", again)
    runs_live.cleanup(servers)
    assert runs_live.session_exists(servers, tid)


def test_replaced_goes_by_the_servers_own_file_not_the_tmux_on_path(proj, monkeypatch, tmp_path):
    if os.name == "nt":
        pytest.skip("no tmux on Windows")
    exe = tmp_path / "tmux"
    exe.write_text("#!/bin/sh\necho tmux 3.8a\n")
    exe.chmod(0o755)
    monkeypatch.setattr(termserver, "_program", lambda pid: (str(exe), False))
    monkeypatch.setattr(termserver, "_blind", lambda root, sock: False)
    monkeypatch.setattr(termserver, "_identity", lambda root, sock: (1, "3.8"))
    assert termserver.problem(proj, "orch-x") == "replaced"
    monkeypatch.setattr(termserver, "_identity", lambda root, sock: (1, "3.8a"))
    assert termserver.problem(proj, "orch-x") is None


def test_every_server_name_is_one_the_dashboards_terminal_opens(proj):
    names = {termserver._name(proj, n) for n in range(1, 6)}
    assert len(names) == 5 and all(re.fullmatch(r"orch-[0-9a-f]{8}", n) for n in names)


@pytest.mark.parametrize(
    "text", ["", "[]", "{}", '{"current": "x", "older": []}', '{"current": 0, "older": [1]}']
)
def test_a_broken_state_file_means_the_one_usual_server(proj, text):
    termserver._save(proj, 3, [1])
    assert len(termserver.servers(proj)) == 2
    termserver._file(proj).write_text(text, encoding="utf-8")
    assert termserver.servers(proj) == [runs_live.socket_name(proj)]


def _dead_start(proj, tid, *cmd):
    """A live start as start_live leaves it, whose program ended before it was up."""
    rec = runs.claim(proj, tid, "human:tester", "claude", pid=os.getpid())
    r = runs_live.tmux(
        proj, "new-session", "-d", "-P", "-F", "#{pane_pid}", "-x", "200", "-y", "50", "-s", tid, "--", *cmd,
        ";", "set-option", "-w", "-t", runs_live.target(tid), "remain-on-exit", "on",
    )  # fmt: skip
    pid = int(r.stdout)
    p = runs.record_path(proj, tid)
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc.update(mode="live", pid=pid, pid_started=None, live={"state": "starting", "since": tickets.now()},
               tmux={"socket": runs_live.socket_name(proj), "session": tid})  # fmt: skip
    p.write_text(json.dumps(doc), encoding="utf-8")
    _until(lambda: runs.state(runs.read(proj, tid)) == "dead")
    return rec


@needs_tmux
@pytest.mark.parametrize(
    ("says", "reason"),
    [
        ("PermissionError: [Errno 1] Operation not permitted", "not allowed to read a file or folder"),
        ("No module named orch", "a program or file it needs is missing"),
        ("something else", "its terminal closed at once (exit code 3)"),
    ],
)
def test_a_start_that_dies_at_once_says_why_right_away(servers, new_ticket, monkeypatch, says, reason):
    monkeypatch.setattr(runs, "_retry_start", lambda *a, **k: pytest.fail("not a timeout"))
    tid = new_ticket()
    rec = _dead_start(servers, tid, "sh", "-c", f"echo '{says}' >&2; exit 3")
    runs_live.cleanup(servers)  # the look every `orch run` call takes: no 3 minutes, and not lost here
    t = tickets.load(servers, tid)
    assert t["status"] == "waiting" and reason in t["waiting_on"]["ref"]
    assert says not in t["waiting_on"]["ref"]  # never text from the screen
    log = servers / ".orch" / "run" / "logs" / f"{rec['run']}-start.log"
    assert says in log.read_text(encoding="utf-8")
    assert any(log.name in h.get("text", "") for h in t["history"])
    assert runs.read(servers, tid) is None and not runs_live.session_exists(servers, tid)


@needs_tmux
def test_a_run_being_stopped_did_not_fail_to_start(servers, new_ticket):
    tid = new_ticket()
    _dead_start(servers, tid, "false")
    p = runs.record_path(servers, tid)
    doc = json.loads(p.read_text(encoding="utf-8"))
    p.write_text(json.dumps({**doc, "stop_requested": tickets.now()}), encoding="utf-8")
    assert runs.check_start_timeout(servers, tid) is None


@pytest.mark.skipif(sys.platform == "win32", reason="no tmux on Windows")
def test_the_program_of_a_running_process_is_found():
    path, gone = termserver._program(os.getpid())
    assert path and not gone
    assert termserver._program(2**22 + 12345)[1] is False  # no such process: nothing claimed

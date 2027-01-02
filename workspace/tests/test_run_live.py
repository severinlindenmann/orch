"""Live runs in tmux: start, input only when idle, hooks, attach, stop, idle close, crash, limit, fallback."""

import json
import os
import secrets
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import jsonschema
import pytest
from conftest import CONTRACTS

from orch import addons, chat, cli_addons, config, procs, runs, runs_live, tickets

AGENT = Path(__file__).resolve().parents[2] / "e2e" / "fixtures" / "generic-agent" / "agent.py"
SID = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
_no_tmux = pytest.mark.skipif(
    os.name == "nt" or not shutil.which("tmux"), reason="live runs need tmux (not on Windows)"
)


def needs_tmux(fn):
    return pytest.mark.slow(_no_tmux(fn))


@pytest.fixture
def lab(proj, monkeypatch):
    """Own env: the fake agents log what reaches them; the workspace's tmux server is removed at the end."""
    log = proj.parent / f"{proj.name}-agent.log"
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    # Children (the wrapper, the fake agent) must find the approval store, and they only trust an
    # ORCH_HOME under the real account home: so this lab uses its own temp folder there (removed at the end).
    from conftest import _REAL_HOME_FN

    base = _REAL_HOME_FN() / ".orch-test"
    base.mkdir(exist_ok=True)
    lab_home = Path(tempfile.mkdtemp(prefix="lab-", dir=base))
    monkeypatch.setattr(addons, "real_home", _REAL_HOME_FN)
    monkeypatch.setenv("ORCH_HOME", str(lab_home / ".orch-tool"))
    monkeypatch.setenv("ORCH_TEST_AGENT_LOG", str(log))
    yield log
    if shutil.which("tmux"):
        runs_live.tmux(proj, "kill-server")
    if lab_home.name.startswith("lab-") and lab_home.parent == base:  # only our own temp folder
        shutil.rmtree(lab_home, ignore_errors=True)


def _until(fn, timeout=20.0, what=""):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out: {what}")


def _lines(log, kind):
    if not log.exists():
        return []
    return [
        ln.split(": ", 1)[1]
        for ln in log.read_text(encoding="utf-8").splitlines()
        if ln.startswith(kind + ":")
    ]


def _generic_live(proj):
    py = shlex.quote(sys.executable)
    config.add_agent(
        proj,
        "fake",
        f"{py} {shlex.quote(str(AGENT))} {{prompt}}",
        f"{py} {shlex.quote(str(AGENT))} --interactive",
        approve=True,
    )
    config.set_key(proj, "workspace", "agent", "fake")


def _fake_claude(tmp_path, monkeypatch):
    """A `claude` that logs its argv, and everything typed into it."""
    d = tmp_path / "clbin"
    d.mkdir(exist_ok=True)
    calls, typed = tmp_path / "claude-calls.txt", tmp_path / "claude-typed.txt"
    f = d / "claude"
    f.write_text(
        f'#!/bin/sh\necho "$@" >> {shlex.quote(str(calls))}\n'
        # a boxed tool: border, empty prompt, border (the adapter says claude draws a box)
        + f"printf '%s\\n> \\n%s\\n' {'─' * 60} {'─' * 60}\n"
        f"exec cat >> {shlex.quote(str(typed))}\n",
        encoding="utf-8",
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    return calls, typed


def _ticket(run, title="Do the thing"):
    tid = json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]
    run("check", "add", tid, "Step one", "--by", "human:t")
    return tid


def _claude_live(proj):
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no flag, and no `claude --help` probe in the fake's call log


def _notices(typed, tid):
    """How many notice lines orch typed into the fake tool (never a person's text)."""
    return typed.read_text().count(f"orch run input {tid}") if typed.exists() else 0


def _take(run, tid, proj):
    """What the agent reads after a notice: `orch run input` as the run that holds the ticket (marks it
    delivered)."""
    old = os.environ.get("ORCH_RUN")
    os.environ["ORCH_RUN"] = runs.read(proj, tid)["run"]
    try:
        return run("run", "input", tid)[1]
    finally:
        if old is None:
            os.environ.pop("ORCH_RUN", None)
        else:
            os.environ["ORCH_RUN"] = old


def _hook(run, *args, stdin=None, monkeypatch=None):
    return run("run", "event", *args)


# ---------------------------------------------------------------- start, input, idle


@needs_tmux
def test_a_start_after_tmux_was_updated_runs_in_a_fresh_server(proj, run, lab, tmp_path):
    """ORCH-5231: the server's own program is deleted under it (a Homebrew update). The next helper starts by
    itself, the one in the old server is not touched."""
    from orch import termserver

    exe = tmp_path / "old-tmux"
    shutil.copy(os.path.realpath(shutil.which("tmux")), exe)
    base = runs_live.socket_name(proj)
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    old = [str(exe), "-L", base, "new-session", "-d", "-s", "t_old001", "--", "sleep", "300"]
    subprocess.run(old, env=env, check=True)
    exe.unlink()
    try:
        _generic_live(proj)
        tid = _ticket(run)
        code, out, _ = run("run", "start", tid, "--json")
        assert code == 0 and json.loads(out)["tmux"] == {"socket": termserver._name(proj, 2), "session": tid}
        _until(lambda: _lines(lab, "input"), what="first prompt")  # the wrapper finds its own server too
        rec = runs.read(proj, tid)
        assert rec["tmux"]["socket"] == termserver._name(proj, 2)
        schema = json.loads((CONTRACTS / "run.schema.json").read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator(schema).validate(
            rec
        )  # the dashboard's terminal takes only this shape
        # the helper is up: its terminal closes with it, as always
        opt = runs_live.tmux(proj, "show-options", "-w", "-t", runs_live.target(tid), "remain-on-exit")
        assert opt.stdout.strip() == ""
        assert runs_live.session_exists(proj, "t_old001")
        assert runs_live.stop(proj, tid)
        _until(lambda: not runs_live.session_exists(proj, tid), what="stopped")
        assert runs_live.session_exists(proj, "t_old001")
    finally:
        for sock in termserver.servers(proj):
            runs_live.tmux(proj, "kill-server", server=sock)


@needs_tmux
def test_live_start_pastes_the_prompt_and_input_only_when_idle(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    code, out, _ = run("run", "start", tid, "--json")
    r = json.loads(out)
    assert (
        code == 0
        and r["mode"] == "live"
        and r["tmux"] == {"socket": runs_live.socket_name(proj), "session": tid}
    )
    rec = runs.read(proj, tid)
    schema = json.loads((CONTRACTS / "run.schema.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(rec)
    pane = runs_live.tmux(proj, "display-message", "-p", "-t", runs_live.target(tid), "#{pane_pid}")
    assert rec["mode"] == "live" and rec["pid"] == int(pane.stdout.strip())  # the claim's pid is the pane pid
    # ORCH-707: orch's own server passes focus events on, so the tool shows no tmux tip about them
    assert runs_live.tmux(proj, "show-options", "-gv", "focus-events").stdout.strip() == "on"
    # the agent says it is ready by itself (`orch run done`): the prompt goes in once
    _until(lambda: _lines(lab, "input"), what="first prompt")
    assert "Do the thing" in _lines(lab, "input")[0]
    _until(lambda: runs.read(proj, tid)["live"]["state"] == "idle", what="idle again")
    # input while busy waits; on idle it goes in exactly once
    rec = runs.read(proj, tid)
    rec["live"]["state"] = "working"
    runs._write(proj, rec)
    code, out, _ = run("run", "send", tid, "Use CHF", "--by", "human:anna", "--json")
    assert code == 0 and json.loads(out)["delivered"] == 0
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["Use CHF"]
    code, out, _ = run("run", "done", tid)
    # the fake agent's own late idle signal can reach the wrapper's watcher first: it types the waiting input
    # itself and this `run done` finds nothing left ("Noted." alone; failed by chance in six queue groups on
    # 20 Nov, ORCH-1132). Wait for the text, whoever sent it; it still goes in exactly once (below).
    assert code == 0 and out.startswith("Noted."), out
    _until(lambda: len(_lines(lab, "input")) == 2, what="the sent text")
    assert _lines(lab, "input")[1] == "New input: | - human:anna: |     Use CHF"
    assert runs.undelivered(proj, tid) == []
    run("run", "done", tid)
    time.sleep(0.5)
    assert len(_lines(lab, "input")) == 2  # not again


@needs_tmux
def test_send_to_an_idle_agent_goes_in_at_once(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    run("run", "start", tid)
    _until(lambda: runs.read(proj, tid)["live"]["state"] == "idle" and len(_lines(lab, "input")) == 1)
    code, out, _ = run("run", "send", tid, "Also October")
    assert out.splitlines()[0] == "Sent."
    _until(lambda: len(_lines(lab, "input")) == 2)


@needs_tmux
def test_send_is_sent_when_the_watcher_typed_the_notice_first(proj, run, lab, monkeypatch):
    """The wrapper's watcher can type the notice between our queueing and our own deliver(): the run is then
    "working" with a notice out, and the input must still be reported as sent (it was a CI flake)."""
    _generic_live(proj)
    tid = _ticket(run)
    run("run", "start", tid)
    _until(lambda: runs.read(proj, tid)["live"]["state"] == "idle" and len(_lines(lab, "input")) == 1)
    add = runs.pending_add

    def watcher_wins(*a, **kw):
        item = add(*a, **kw)
        runs_live.deliver(
            proj, tid
        )  # what retry_deliver does on its next poll; 0 when the real watcher was first
        return item

    monkeypatch.setattr(runs, "pending_add", watcher_wins)
    result = runs_live.send(proj, tid, "human:t", "Also October")
    assert result["delivered"] == 1 and runs_live.send_text(result, tid) == "Sent."
    _until(lambda: len(_lines(lab, "input")) == 2)
    assert len(_lines(lab, "input")) == 2, "typed once"


def test_send_without_a_run_is_saved_for_the_next_start(proj, run):
    tid = _ticket(run)
    code, out, _ = run("run", "send", tid, "Remember CHF", "--by", "human:anna")
    assert code == 0 and f"orch run start {tid}" in out
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["Remember CHF"]
    (proj / "note.txt").write_text("from a file")
    run("run", "send", tid, "--file", "note.txt")
    assert len(runs.undelivered(proj, tid)) == 2


def test_event_for_an_unknown_run_is_quiet(proj, run):
    code, out, err = run("run", "event", "--run", "r_nosuchrun", "--kind", "idle")
    assert code == 0 and out == "" and err == ""


# ---------------------------------------------------------------- a hook never blocks on an open stdin


@pytest.mark.parametrize("kind", ["attention", "session"])
def test_an_event_with_stdin_left_open_never_blocks(proj, run, monkeypatch, kind):
    """V2-F3 hung 300 s: its caller left stdin an open pipe (inherited, never closed), and the attention
    event read its hook input until the end of stdin. The read now gives up after HOOK_INPUT_SECONDS."""
    from orch import cli_run

    r, w = os.pipe()  # w stays open for the whole call: stdin never ends
    monkeypatch.setattr(cli_run, "HOOK_INPUT_SECONDS", 0.2)
    with os.fdopen(r, "r") as stdin:
        monkeypatch.setattr(sys, "stdin", stdin)
        t = time.monotonic()
        code, out, err = run("run", "event", "--run", "r_nosuchrun", "--kind", kind)
        took = time.monotonic() - t
        # End stdin before closing it: the given-up read is still in os.read on r, and on Windows closing an
        # fd another thread reads waits for that read (the test hung 6 h in CI). EOF lets the read finish.
        os.close(w)
    assert code == 0 and out == "" and err == "" and took < 2


def test_hook_input_that_ends_is_read_whole():
    from orch import cli_run

    r, w = os.pipe()
    os.write(w, b'{"notification_type": "idle_prompt"}')
    os.close(w)
    with os.fdopen(r, "r") as stdin:
        assert json.loads(cli_run._read_bounded(stdin)) == {"notification_type": "idle_prompt"}


@pytest.mark.slow
def test_the_event_command_exits_with_stdin_left_open(proj):
    """The real process, as a hook runner or a test harness calls it: stdin a pipe nobody closes."""
    p = subprocess.Popen(
        [sys.executable, "-m", "orch", "run", "event", "--run", "r_nosuchrun", "--kind", "attention"],
        cwd=proj, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        rc = p.wait(timeout=15)  # stdin stays open (communicate() would close it)
    finally:
        if p.poll() is None:
            p.kill()
        out, err = p.communicate()
    assert rc == 0 and out == b"" and err == b""


# ---------------------------------------------------------------- Claude: hooks file, session id, idle close


@needs_tmux
def test_claude_live_hooks_session_idle_close_and_resume(proj, run, lab, tmp_path, monkeypatch):
    calls, typed = _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    tid = _ticket(run)
    code, out, _ = run("run", "start", tid, "--json")
    r = json.loads(out)
    assert code == 0 and r["mode"] == "live" and r["resumed"] is False
    hooks = proj / ".orch" / "run" / f"hooks-{r['run']}.json"
    assert oct(hooks.stat().st_mode & 0o777) == "0o600"
    cmds = {k: v[0]["hooks"][0]["command"] for k, v in json.loads(hooks.read_text())["hooks"].items()}
    assert cmds["Stop"] == cmds["StopFailure"] == f"orch run event --run {r['run']} --kind idle"
    _until(lambda: calls.exists() and calls.read_text().strip(), what="claude argv")
    line = calls.read_text().strip()  # the fake joins argv with spaces; the allow rules contain spaces
    argv = line.split()
    assert argv[0] == "--session-id" and argv[2] == "--allowedTools" and "--permission-mode" not in argv
    assert "Bash(orch check:*)," in line and f" --settings {hooks}" in line
    # the tool's SessionStart hook: records the id on the ticket and the prompt goes in
    proc = subprocess.run(
        [sys.executable, "-m", "orch", "run", "event", "--run", r["run"], "--kind", "session"],
        input=json.dumps({"session_id": SID}), text=True, cwd=proj, capture_output=True,
    )  # fmt: skip
    assert proc.returncode == 0 and proc.stderr == ""
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host()) == SID
    _until(lambda: _notices(typed, tid) == 1, what="notice typed")
    assert "Do the thing" not in typed.read_text()  # orch types only its notice line
    assert "Do the thing" in _take(run, tid, proj)
    # an attention hook shows in status
    run("run", "event", "--run", r["run"], "--kind", "attention")
    assert "waiting for your OK" in run("run", "status", tid)[1]
    # idle for more than the limit: closed on the next `orch run` call; the session id stays
    run("run", "event", "--run", r["run"], "--kind", "idle")
    monkeypatch.setenv("ORCH_RUN_IDLE_SECONDS", "0.01")
    time.sleep(0.1)
    run("run", "status", tid)
    assert runs.read(proj, tid) is None and not runs_live.session_exists(proj, tid)
    assert not hooks.exists()
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host()) == SID
    # the next start continues that conversation
    monkeypatch.delenv("ORCH_RUN_IDLE_SECONDS")
    calls.write_text("")
    code, out, _ = run("run", "start", tid, "--json")
    assert code == 0 and json.loads(out)["resumed"] is True and json.loads(out)["session"] == SID
    _until(lambda: calls.read_text().strip(), what="resume argv")
    assert calls.read_text().split()[:2] == ["--resume", SID]


@needs_tmux
def test_a_crashed_session_is_continued_by_id(proj, run, lab, tmp_path, monkeypatch):
    calls, typed = _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    tid = _ticket(run)
    tickets.record_session(proj, tid, "claude", SID, runs.host())
    run("run", "start", tid)
    _until(lambda: calls.exists() and calls.read_text().strip())
    pid = runs.read(proj, tid)["pid"]
    runs_live.tmux(proj, "kill-session", "-t", runs_live.target(tid))  # the pane is gone, the record is left
    _until(
        lambda: runs.read(proj, tid) is None or runs.state(runs.read(proj, tid)) == "dead", what="dead claim"
    )
    assert not runs._running(pid, None)
    calls.write_text("")
    code, out, _ = run("run", "start", tid, "--json")
    assert code == 0 and json.loads(out)["resumed"] is True
    _until(lambda: calls.read_text().strip())
    assert calls.read_text().split()[:2] == ["--resume", SID]


@needs_tmux
def test_a_chat_helper_that_dies_before_it_was_up_says_so_in_chat(proj, run, lab):
    """ORCH-7021: it ended inside its own terminal, so the start limit never judged it: Chat said nothing and
    then "has not answered yet"."""
    py = shlex.quote(sys.executable)
    dies = f"{py} -c 'import sys; sys.exit(1)'"
    config.add_agent(proj, "dies", f"{dies} {{prompt}}", dies, approve=True)
    config.set_key(proj, "workspace", "agent", "dies")
    gid = tickets.ensure_general(proj, "human:tester")
    chat.say(proj, "are you there?", by="human:tester")

    def texts():
        return [m["text"] for m in chat.status(proj, by="human:tester")["messages"]]

    run("run", "start", gid)
    said = "Couldn't start the helper: it stopped with an error"
    _until(lambda: said in texts(), what="the reason in Chat")
    _until(lambda: runs.read(proj, gid) is None, what="the run ended")
    run("run", "start", gid)  # a second try that dies the same way does not say it twice
    _until(lambda: runs.read(proj, gid) is None, what="the second run ended")
    assert texts().count(said) == 1


# ---------------------------------------------------------------- stop, limit, attach, fallback


@needs_tmux
def test_stop_ends_the_session_and_the_agent_but_keeps_the_work(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    run("run", "start", tid)
    rec = _until(lambda: (r := runs.read(proj, tid)) and r.get("agent_pid") and r, what="agent pid")
    code, out, err = run("run", "stop", tid)
    assert code == 0 and "work done so far is kept" in out, err
    assert runs.read(proj, tid) is None and not runs_live.session_exists(proj, tid)
    _until(lambda: not runs._running(rec["agent_pid"], rec["agent_pid_started"]), what="agent ended")
    assert not runs._running(rec["pid"], rec["pid_started"])
    key = tickets.load(proj, tid)["key"]
    assert run("run", "stop", tid)[1].splitlines()[0] == f"Nothing is running on {key}."


@needs_tmux
def test_a_set_limit_of_four_and_the_fifth_starts_when_one_closes(proj, run, lab, tmp_path, monkeypatch):
    _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    config.set_live_max(proj, "4")  # Settings > Limits > Never more than
    ids = [_ticket(run, f"T{i}") for i in range(5)]
    for tid in ids[:4]:
        assert run("run", "start", tid)[0] == 0
    code, out, err = run("run", "start", ids[4], "--json")
    assert code == 2 and json.loads(out)["pending"] is True and "4 helpers are working at once" in err
    assert "Settings > Limits > Never more than" in err and "orch run stop" not in err
    assert runs.read(proj, ids[4]) is None
    assert [i["via"] for i in runs.undelivered(proj, ids[4])] == ["slots"]
    assert run("run", "stop", ids[0])[0] == 0  # a slot opens: the waiting ticket starts
    rec = _until(lambda: runs.read(proj, ids[4]), what="fifth started")
    assert rec["mode"] == "live" and len(runs_live.live_alive(proj)) == 4


@needs_tmux
def test_a_persons_start_of_a_ticket_that_waits_on_another_begins_when_a_place_is_free(
    proj, run, lab, tmp_path, monkeypatch
):
    """ORCH-5430, end to end: every place taken, the start is kept, the ticket says so, and it begins."""
    _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    config.set_live_max(proj, "2")
    a, c, first, b = (_ticket(run, n) for n in ("A", "C", "First", "After the first"))
    who = ("--by", "human:t")
    assert run("run", "start", a, *who)[0] == 0 and run("run", "start", c, *who)[0] == 0
    assert run("wait", b, "--on", f"ticket:{first}", *who)[0] == 0
    code, out, err = run("run", "start", b, "--json", *who)
    assert code == 2 and json.loads(out)["pending"] is True and "waits in line" in err
    assert "waits in line for a free helper place (number 1 of 1)" in run("run", "status", b)[1]
    assert runs_live.line_status(proj)["waiting"] == [b]  # Home and Tickets > Queue
    shown = run("ticket", "show", b)[1]
    assert "waits in line for a free helper place (number 1 of 1): 2 helpers are working at once" in shown
    assert run("run", "start", b, *who)[0] == 2  # pressed again: one place, said once
    assert [h["text"] for h in tickets.load(proj, b)["history"]].count(runs_live.START_KEPT) == 1
    assert run("run", "stop", a, *who)[0] == 0
    rec = _until(lambda: runs.read(proj, b), what="the waiting ticket's start began")
    assert rec["mode"] == "live" and runs_live.waiting_line(proj) == []
    assert "for a free helper place (number" not in run("ticket", "show", b)[1]


@needs_tmux
def test_an_urgent_start_goes_past_the_limit(proj, run, lab, tmp_path, monkeypatch):
    """ORCH-699: a red develop's fix ticket starts at once, also when every helper slot is taken."""
    _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    config.set_live_max(proj, "2")
    a, c, b = _ticket(run, "A"), _ticket(run, "C"), _ticket(run, "B")
    assert run("run", "start", a)[0] == 0 and run("run", "start", c)[0] == 0
    with pytest.raises(runs.Busy):
        runs.start(proj, b, "tester")
    runs.start(proj, b, "tester", over_limit=True)
    assert runs.read(proj, b) is not None and len(runs_live.live_alive(proj)) == 3


@needs_tmux
def test_no_limit_by_default_the_fifth_starts_at_once(proj, run, lab, tmp_path, monkeypatch):
    _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    ids = [_ticket(run, f"T{i}") for i in range(5)]
    for tid in ids:
        assert run("run", "start", tid)[0] == 0
    assert len(runs_live.live_alive(proj)) == 5


def test_stop_in_a_chat_without_a_session_names_no_ticket(proj, run, monkeypatch):
    """The chat's hidden ticket has no key: the page cut its raw id, "No live session on , so ..." (#5671)."""
    monkeypatch.setattr(runs_live, "interrupt", lambda root, tid: False)
    chat = tickets.ensure_general(proj, "human:tester")
    code, _, err = run("run", "interrupt", chat)
    assert code == 2 and "Nothing is running right now, so there is nothing to stop." in err
    assert chat not in err and "No live session" not in err
    gone = "t_mgr817aa"  # the page still shows a helper whose ticket is gone: the same sentence, no raw id
    code, _, err = run("run", "interrupt", gone)
    assert code == 2 and "Nothing is running right now, so there is nothing to stop." in err
    assert gone not in err
    tid = _ticket(run)
    code, _, err = run("run", "interrupt", tid)
    assert code == 2 and f"No live session on {tickets.load(proj, tid)['key']}, so" in err


@needs_tmux
def test_attach_runs_tmux_on_the_workspace_socket(proj, run, lab, monkeypatch):
    _generic_live(proj)
    tid = _ticket(run)
    run("run", "start", tid)
    _until(lambda: runs_live.session_exists(proj, tid))
    seen = []
    monkeypatch.setattr(os, "execvpe", lambda f, argv, env: seen.append((f, argv, env)))
    run("run", "attach", tid)
    run("run", "attach", tid, "--watch")
    sock = runs_live.socket_name(proj)
    assert seen[0][1] == ["tmux", "-L", sock, "attach", "-t", f"={tid}:"]
    assert seen[1][1][-1] == "-r" and "TMUX" not in seen[0][2]
    runs_live.tmux(proj, "kill-session", "-t", runs_live.target(tid))
    code, _, err = run("run", "attach", tid)
    assert code == 2 and "No live session" in err


def test_without_tmux_the_run_is_one_turn_at_a_time(proj, run, lab, monkeypatch):
    _generic_live(proj)
    real = shutil.which
    monkeypatch.setattr(
        runs_live.shutil, "which", lambda n, *a, **k: None if n == "tmux" else real(n, *a, **k)
    )
    tid = _ticket(run)
    code, out, err = run("run", "start", tid, "--json")
    assert code == 0 and json.loads(out)["mode"] == "oneshot"
    lock = runs.run_dir(proj) / "tickets" / f"{tid}.lock"
    # Windows: the record is gone a moment before the finished run lets go of its lock file
    _until(lambda: runs.read(proj, tid) is None and not lock.exists(), what="first run fully ended")
    end = time.monotonic() + 10
    while True:  # asked for live: same record, plain note
        code, out, err = run("run", "start", tid, "--mode", "live", "--json")
        if code == 0 or time.monotonic() > end:
            break
        time.sleep(0.2)
    assert code == 0 and json.loads(out)["mode"] == "oneshot" and "needs tmux" in err, (code, out, err)
    _until(lambda: runs.read(proj, tid) is None)


# ---------------------------------------------------------------- process control (no tmux needed)


@pytest.mark.skipif(os.name == "nt", reason="signals")
def test_sigterm_to_the_wrapper_ends_the_agent_through_kill_tree(proj, run, lab):
    py = shlex.quote(sys.executable)
    config.add_agent(proj, "quiet", f"{py} {shlex.quote(str(AGENT))} --silent 30 {{prompt}}", approve=True)
    config.set_key(proj, "workspace", "agent", "quiet")
    tid = _ticket(run)
    run("run", "start", tid, "--mode", "oneshot")
    rec = _until(lambda: (r := runs.read(proj, tid)) and r.get("agent_pid") and r, what="agent pid")
    os.kill(rec["pid"], signal.SIGTERM)
    _until(lambda: not runs._running(rec["agent_pid"], rec["agent_pid_started"]), what="agent ended")
    _until(lambda: runs.read(proj, tid) is None, what="claim released")


def test_sigterm_inside_the_run_lock_still_releases_the_claim(proj, run, lab, monkeypatch):
    """A SIGTERM landing while the wrapper holds the run lock (it writes its agent pid there) used to
    wait 10 s for its own lock, give up, and leave the claim behind: the flaky CI failure."""
    tid = _ticket(run)
    rec = runs.claim(proj, tid, "x", "fake", "oneshot")
    monkeypatch.setattr(runs, "_terminating", False)
    t0 = time.monotonic()
    with runs.locked(proj, tid):
        runs.term_release(proj, tid, rec["run"], {})
    assert time.monotonic() - t0 < 5
    assert runs.read(proj, tid) is None


@pytest.mark.skipif(os.name == "nt", reason="signals")
def test_stop_kills_an_agent_left_behind_by_a_killed_wrapper(proj, run, lab):
    py = shlex.quote(sys.executable)
    config.add_agent(proj, "quiet", f"{py} {shlex.quote(str(AGENT))} --silent 30 {{prompt}}", approve=True)
    config.set_key(proj, "workspace", "agent", "quiet")
    tid = _ticket(run)
    run("run", "start", tid, "--mode", "oneshot")
    rec = _until(lambda: (r := runs.read(proj, tid)) and r.get("agent_pid") and r, what="agent pid")
    os.kill(rec["pid"], signal.SIGKILL)
    os.waitpid(rec["pid"], 0)
    assert runs._running(rec["agent_pid"], rec["agent_pid_started"])  # orphaned, still working
    assert run("run", "stop", tid)[0] == 0
    _until(lambda: not runs._running(rec["agent_pid"], rec["agent_pid_started"]), what="orphan ended")
    assert runs.read(proj, tid) is None


# ---------------------------------------------------------------- review fixes (Opus, #86)


@needs_tmux
def test_each_live_run_gets_the_environment_of_its_own_starter(proj, run, lab, tmp_path, monkeypatch):
    d = tmp_path / "clbin"
    d.mkdir()
    marks = tmp_path / "marks.txt"
    f = d / "claude"
    f.write_text(
        f'#!/bin/sh\necho "$MARKER $ORCH_TICKET" >> {shlex.quote(str(marks))}\nexec cat > /dev/null\n'
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    _claude_live(proj)
    a, b = _ticket(run, "A"), _ticket(run, "B")
    tok_a, tok_b = "tok-" + secrets.token_hex(8), "tok-" + secrets.token_hex(8)
    monkeypatch.setenv("MARKER", tok_a)
    assert run("run", "start", a)[0] == 0  # this start also starts the workspace's tmux server
    _until(lambda: marks.exists() and marks.read_text().strip(), what="first agent")
    monkeypatch.setenv("MARKER", tok_b)  # a rotated key, for example
    assert run("run", "start", b)[0] == 0
    _until(lambda: len(marks.read_text().split("\n")) > 2, what="second agent")
    seen = dict(line.split()[::-1] for line in marks.read_text().strip().splitlines())
    assert seen == {a: tok_a, b: tok_b}
    assert not list((proj / ".orch" / "run").glob("env-*.json"))  # read once, removed
    ps = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True).stdout
    hit = [ln[:150] for ln in ps.splitlines() if tok_b in ln]
    assert not hit, hit  # never on a command line


def test_wrap_reads_only_its_own_env_file(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    rec = runs.claim(proj, tid, "x", "fake", "live")
    other = proj / ".orch" / "run" / "env-other.json"
    other.write_text("{}")
    code, _, _ = run("run", "_wrap", rec["run"], "--ticket", tid, "--agent", "fake", "--live",
                     "--env-file", str(other), "--", "true")  # fmt: skip
    assert code == 2 and other.exists()


def test_an_environment_file_nobody_read_is_removed(proj):
    """ORCH-5173: a session that never came up left the starter's whole environment in the run folder."""
    d = proj / ".orch" / "run"
    d.mkdir(parents=True, exist_ok=True)
    old, new, other = d / "env-r_old.json", d / "env-r_new.json", d / "hooks-r_old.json"
    for f in (old, new, other):
        f.write_text("{}")
    past = time.time() - runs_live.ENV_FILE_SECONDS - 5
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    runs_live.cleanup(proj)
    assert not old.exists() and new.exists() and other.exists()  # a start going on now keeps its own


def test_typed_text_has_no_control_characters():
    dirty = "ok\x1b[201~ rm -rf\x07 \x00done\x7f\x9b\tkeep\nline2"
    assert runs_live.clean(dirty) == "ok[201~ rm -rf done\tkeep\nline2"
    line = runs_live.notice_line("t_abc123", False)
    assert line.isascii() and "\n" not in line and line.endswith("orch run input t_abc123")


def test_lock_holder_checks_never_assume_dead_without_proof(proj, new_ticket):
    me = procs.own_token()
    assert not procs.owner_dead(me) and not procs.owner_dead("") and not procs.owner_dead("garbage here")
    assert procs.owner_dead(f"{os.getpid()} 2001-01-01T00:00:00Z")  # the pid now has another start time
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    assert procs.owner_dead(f"{dead.pid} 2001-01-01T00:00:00Z")
    tid = new_ticket()
    lock = proj / ".orch" / "run" / "tickets" / f"{tid}.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(me)  # a live holder: not taken, however long we wait
    assert runs._break_dead(lock) is False and lock.read_text() == me
    lock.write_text("not-a-pid")  # unverifiable: counts as alive
    assert runs._break_dead(lock) is False and lock.exists()
    lock.write_text(f"{dead.pid} -")  # a dead holder is released at once
    with runs.locked(proj, tid):
        assert lock.read_text() == me
    assert not lock.exists()


def test_ticket_lock_is_not_broken_from_a_live_holder_even_when_old(proj, new_ticket):
    tid = new_ticket()
    lock = proj / ".orch" / "tickets" / f".lock-{tid}"
    lock.write_text(procs.own_token())
    old = lock.stat().st_mtime - 120
    os.utime(lock, (old, old))
    assert tickets.break_stale(lock) is False and lock.exists()
    lock.write_text("999999 -")  # named, and gone
    os.utime(lock, (old, old))
    assert tickets.break_stale(lock) is True


@needs_tmux
def test_stop_leaves_a_run_that_took_over_alone(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    old = runs.claim(proj, tid, "x", "fake", "live", pid=os.getpid())
    runs.release(proj, tid, old["run"])
    new = runs.claim(proj, tid, "y", "fake", "live", pid=os.getpid())
    runs_live._close(proj, old, interrupt=False)  # a stale stop for the earlier run
    assert runs.read(proj, tid)["run"] == new["run"]


def test_a_refused_wrap_leaves_no_env_file(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    rec = runs.claim(proj, tid, "x", "fake", "live")
    secret = proj / ".orch" / "run" / f"env-{rec['run']}.json"
    secret.write_text(json.dumps({"MARKER": "secret"}))
    code, _, _ = run(
        "run",
        "_wrap",
        rec["run"],
        "--ticket",
        tid,
        "--agent",
        "fake",
        "--env-file",
        str(secret),
        "--",
        "true",
    )  # fmt: skip  (not --live: refused)
    assert code == 2 and not secret.exists()
    secret.write_text(json.dumps({"MARKER": "secret"}))
    other = str(proj / ".orch" / "run" / "env-r_nosuchrun.json")
    code, _, _ = run("run", "_wrap", "r_nosuchrun", "--ticket", tid, "--agent", "fake", "--live",
                     "--env-file", other, "--", "true")  # fmt: skip
    assert code == 2
    # a release sweeps what was made for the run
    secret.write_text("{}")
    runs.release(proj, tid, rec["run"])
    assert not secret.exists()


def test_wrap_refuses_a_traversal_run_id_without_touching_files(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    victim = proj / "keep.json"
    victim.write_text("{}")
    for bad in ("../../keep", "r_../x", "r_ab", "R_ABCDEFGH"):
        code, _, _ = run("run", "_wrap", bad, "--ticket", tid, "--agent", "fake", "--live",
                         "--env-file", str(victim), "--", "true")  # fmt: skip
        assert code == 2 and victim.exists()


@pytest.mark.skipif(os.name == "nt", reason="shell script stub")
def test_start_can_name_the_agent_for_one_run(proj, run, lab, tmp_path, monkeypatch):
    calls, _ = _fake_claude(tmp_path, monkeypatch)
    _generic_live(proj)  # the folder's agent is the generic one
    tid = _ticket(run)
    code, out, err = run("run", "start", tid, "--agent", "claude", "--mode", "oneshot", "--json")
    r = json.loads(out)
    assert code == 0 and r["agent"] == "claude" and runs.read(proj, tid)["agent"] == "claude"
    _until(lambda: calls.exists() and calls.read_text().strip(), what="claude ran")
    _until(lambda: runs.read(proj, tid) is None)
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host())
    assert config.agent_name(proj) == "fake"  # the folder's choice is unchanged
    code, _, err = run("run", "start", tid, "--agent", "nobody")
    assert code == 2 and "No helper called 'nobody'" in err


@needs_tmux
def test_the_pane_keeps_its_own_terminal_variables(proj, run, lab, tmp_path, monkeypatch):
    d = tmp_path / "clbin"
    d.mkdir()
    out = tmp_path / "term.txt"
    f = d / "claude"
    f.write_text(
        '#!/bin/sh\necho "TERM=$TERM TMUX=${TMUX:+set} X=$STARTER_VAR" >> '
        + shlex.quote(str(out))
        + "\nexec cat\n"
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("TERM", raising=False)  # started from a script with no terminal
    monkeypatch.setenv("STARTER_VAR", "from-starter")
    _claude_live(proj)
    tid = _ticket(run)
    assert run("run", "start", tid)[0] == 0
    _until(lambda: out.exists() and out.read_text().strip(), what="agent env")
    line = out.read_text().strip()
    assert "TERM=" in line and "TERM= " not in line and "TMUX=set" in line and "X=from-starter" in line


def _notice(proj, run_id, payload):
    return subprocess.run(
        [sys.executable, "-m", "orch", "run", "event", "--run", run_id, "--kind", "attention"],
        input=json.dumps(payload), text=True, cwd=proj, capture_output=True,
    )  # fmt: skip


@needs_tmux
def test_claude_turn_ended_by_an_error_counts_as_stopped(proj, run, lab, tmp_path, monkeypatch):
    """ORCH-689 (report r-1118-2325-ws): a turn ended by a usage limit or a login that changed fires Claude's
    StopFailure hook instead of Stop. orch must read it as stopped: before, the run stayed "working" for hours
    and `orch run send` waited for a Stop that never came."""
    calls, typed = _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    tid = _ticket(run)
    r = json.loads(run("run", "start", tid, "--json")[1])
    hooks = json.loads((proj / ".orch" / "run" / f"hooks-{r['run']}.json").read_text())["hooks"]
    run("run", "event", "--run", r["run"], "--kind", "session")
    _until(lambda: _notices(typed, tid) == 1, what="notice typed")
    assert "Do the thing" in _take(run, tid, proj)
    run("run", "event", "--run", r["run"], "--kind", "working")  # the helper works; then the login changes
    run("run", "send", tid, "Carry on")
    time.sleep(0.5)
    assert _notices(typed, tid) == 1 and len(runs.undelivered(proj, tid)) == 1  # still busy: it waits
    # the tool runs the hook command orch wrote for StopFailure, with its error payload on stdin
    cmd = hooks["StopFailure"][0]["hooks"][0]["command"].split()
    assert cmd[:2] == ["orch", "run"]
    proc = subprocess.run(
        [sys.executable, "-m", "orch", *cmd[1:]],
        input=json.dumps({"hook_event_name": "StopFailure", "error": "authentication_failed"}),
        text=True, cwd=proj, capture_output=True,
    )  # fmt: skip
    assert proc.returncode == 0 and proc.stderr == ""
    # read as idle: the waiting message goes in at once (and the run is working on it again)
    _until(lambda: _notices(typed, tid) == 2, what="the waiting message goes in")
    assert "Carry on" in _take(run, tid, proj)


@needs_tmux
def test_claude_idle_notice_lets_input_in_but_a_permission_notice_never_does(
    proj, run, lab, tmp_path, monkeypatch
):
    """Claude's Notification hook fires for "waiting for your input" (idle, ~60 s after a turn) and for a
    permission prompt. Only the first lets input in: a paste into a permission prompt could allow a tool."""
    # ORCH-2305: the fake tool never draws the dialog, so the run's own watcher would read "the dialog is
    # gone" and set working again after ATTENTION_CLEAR_SECONDS; on a slow machine that fell between two
    # asserts here. This test is about the hooks alone: the watcher's clearing is switched off for it.
    monkeypatch.setenv("ORCH_RUN_ATTENTION_CLEAR_SECONDS", "3600")
    calls, typed = _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    tid = _ticket(run)
    r = json.loads(run("run", "start", tid, "--json")[1])
    hooks = json.loads((proj / ".orch" / "run" / f"hooks-{r['run']}.json").read_text())["hooks"]
    assert (
        hooks["UserPromptSubmit"][0]["hooks"][0]["command"]
        == f"orch run event --run {r['run']} --kind working"
    )
    run("run", "event", "--run", r["run"], "--kind", "session")
    _until(lambda: _notices(typed, tid) == 1, what="notice typed")
    assert "Do the thing" in _take(run, tid, proj)
    run("run", "event", "--run", r["run"], "--kind", "idle")
    # a person types in the live session: the prompt hook says working; a permission notice = attention
    run("run", "event", "--run", r["run"], "--kind", "working")
    assert runs.read(proj, tid)["live"]["state"] == "working"
    run("run", "send", tid, "Use CHF")
    perm = {"notification_type": "permission_prompt", "message": "Claude needs your permission to use Bash"}
    assert _notice(proj, r["run"], perm).returncode == 0
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    time.sleep(0.5)
    assert _notices(typed, tid) == 1 and len(runs.undelivered(proj, tid)) == 1
    # even right after a Stop (state idle), a permission notice never pastes
    run("run", "event", "--run", r["run"], "--kind", "idle")  # delivers the waiting text
    _until(lambda: _notices(typed, tid) == 2, what="notice after idle")
    assert "Use CHF" in _take(run, tid, proj)
    run("run", "event", "--run", r["run"], "--kind", "idle")
    run("run", "send", tid, "Also October")  # goes in at once (idle)
    _until(lambda: _notices(typed, tid) == 3, what="sent while idle")
    assert "Also October" in _take(run, tid, proj)
    # a permission dialog opens while the agent works, then input arrives: it waits (the wrapper's watcher
    # also types a notice only for an idle agent with no dialog on screen)
    _notice(proj, r["run"], {"message": "Claude needs your permission to use Write"})
    runs.pending_add(proj, tid, "human:anna", "message", "Not into the dialog")
    time.sleep(1.0)
    assert _notices(typed, tid) == 3
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    # an idle notice while a dialog may be open (attention) changes nothing; after Stop it lets input in
    idle_note = {"notification_type": "idle_prompt", "message": "Claude is waiting for your input"}
    assert _notice(proj, r["run"], idle_note).returncode == 0
    time.sleep(0.5)
    assert _notices(typed, tid) == 3
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    # a notice type decides alone: a permission prompt whose text looks idle stays attention
    perm_idle_text = {"notification_type": "permission_prompt", "message": "Claude is waiting for your input"}
    _notice(proj, r["run"], perm_idle_text)
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    # without a type, only the whole idle message counts (outside text that merely contains it does not)
    _notice(proj, r["run"], {"message": "MCP asks: Claude is waiting for your input, allow?"})
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    # free message text never counts when the tool sent a notice type
    _notice(proj, r["run"], {"notification_type": "elicitation_dialog", "message": "waiting for your input"})
    assert runs.read(proj, tid)["live"]["state"] == "attention"
    run("run", "event", "--run", r["run"], "--kind", "idle")
    _until(lambda: _notices(typed, tid) == 4, what="notice after Stop")
    assert "Not into the dialog" in _take(run, tid, proj)
    rec = runs.read(proj, tid)  # the agent finished that turn too (idle, nothing waiting)
    rec["live"]["state"] = "idle"
    runs._write(proj, rec)
    runs.pending_add(proj, tid, "human:anna", "message", "After the notice")
    _notice(proj, r["run"], idle_note)
    _until(lambda: _notices(typed, tid) == 5, what="notice after the idle notice")
    assert "After the notice" in _take(run, tid, proj)
    assert "Use CHF" not in typed.read_text() and "October" not in typed.read_text()


@needs_tmux
def test_a_persons_answer_goes_to_the_agent_that_waits_for_it(proj, run, lab):
    _generic_live(proj)
    tid = _ticket(run)
    run("run", "start", tid)
    _until(lambda: runs.read(proj, tid)["live"]["state"] == "idle" and len(_lines(lab, "input")) == 1)
    qid = json.loads(
        run(
            "ask",
            tid,
            "Use CHF?",
            "--option",
            "Yes",
            "--option",
            "No",
            "--recommend",
            "Yes",
            "--json",
            "--by",
            "agent:fake",
        )[1]
    )["id"]
    code, out, _ = run("answer", tid, qid, "Yes", "--by", "human:anna")
    assert code == 0 and out.splitlines()[0] == "Answered: Yes"
    _until(lambda: len(_lines(lab, "input")) == 2, what="the answer")
    want = f"New input: | - human:anna: |     Answer to your question {qid} (Use CHF?): Yes"
    assert _lines(lab, "input")[1] == want
    assert runs.undelivered(proj, tid) == []


def test_an_answer_without_a_run_sends_nothing(proj, run):
    tid = _ticket(run)
    qid = json.loads(
        run(
            "ask",
            tid,
            "Use CHF?",
            "--option",
            "Yes",
            "--option",
            "No",
            "--recommend",
            "Yes",
            "--json",
            "--by",
            "agent:fake",
        )[1]
    )["id"]
    assert run("answer", tid, qid, "Yes", "--by", "human:anna")[0] == 0
    assert runs.undelivered(proj, tid) == []


@needs_tmux
def test_stop_closes_a_finished_session_that_has_no_claim(proj, run, lab):
    """A session whose run ended (claim released) but whose tmux session and idle agent are still there:
    `orch run stop` closes exactly that ticket's session, never the neighbour's."""
    tid, other = _ticket(run), _ticket(run)
    for name in (tid, other):
        r = runs_live.tmux(proj, "new-session", "-d", "-s", name, "--", "sleep", "300")
        assert r.returncode == 0, r.stderr
    assert runs.read(proj, tid) is None
    code, out, _ = run("run", "stop", tid)
    assert code == 0 and "Stopped" in out and "Nothing is running" not in out
    assert not runs_live.session_exists(proj, tid)
    assert runs_live.session_exists(proj, other)  # only its own, by exact name
    code, out, _ = run("run", "stop", tid)
    assert "Nothing is running" in out


# --- take back a waiting message (#692.2) -------------------------------------------------------
def test_take_back_removes_one_waiting_message_and_answers_its_text(proj, run):
    tid = _ticket(run)
    a = runs.pending_add(proj, tid, "human:anna", "message", "First")
    b = runs.pending_add(proj, tid, "human:anna", "message", "Second one")
    code, out, _ = run("run", "take-back", tid, b["id"], "--by", "human:anna", "--json")
    assert code == 0
    assert json.loads(out) == {"ticket": tid, "id": b["id"], "text": "Second one"}
    assert [i["id"] for i in runs.undelivered(proj, tid)] == [a["id"]]
    code, out, _ = run("run", "take-back", tid, a["id"], "--by", "human:anna")
    assert code == 0 and "Took the message back" in out and "orch run send" in out
    assert runs.undelivered(proj, tid) == []


def test_take_back_refuses_a_message_the_helper_already_read(proj, run):
    tid = _ticket(run)
    a = runs.pending_add(proj, tid, "human:anna", "message", "Read already")
    runs.mark_delivered(proj, tid, [a["id"]])
    code, out, err = run("run", "take-back", tid, a["id"], "--by", "human:anna", "--json")
    assert code != 0
    assert "The helper already read this message; send a correction instead." in out + err
    assert [i["id"] for i in runs._pending_read(proj, tid)] == [a["id"]]  # untouched


def test_take_back_unknown_id_and_start_prompt_are_refused(proj, run):
    tid = _ticket(run)
    s = runs.pending_add(proj, tid, "orch", "message", "Start prompt", via="start")
    code, out, err = run("run", "take-back", tid, "p_nothere01", "--by", "human:anna")
    assert code != 0 and "no waiting message" in out + err
    code, out, err = run("run", "take-back", tid, s["id"], "--by", "human:anna")
    assert code != 0 and "can't be taken back" in out + err
    assert len(runs.undelivered(proj, tid)) == 1


def test_take_back_is_refused_to_an_agent(proj, run):
    tid = _ticket(run)
    a = runs.pending_add(proj, tid, "human:anna", "message", "Mine")
    code, out, err = run("run", "take-back", tid, a["id"], "--by", "agent:helper")
    assert code != 0 and "Only a person can take back a message." in out + err
    assert len(runs.undelivered(proj, tid)) == 1


def test_take_back_clears_the_pending_flag_of_a_live_claim(proj, run):
    tid = _ticket(run)
    runs.claim(proj, tid, "agent:x", "generic", "oneshot", pid=os.getpid())
    a = runs.pending_add(proj, tid, "human:anna", "message", "Hold on")
    assert runs.read(proj, tid)["pending"] is True
    run("run", "take-back", tid, a["id"], "--by", "human:anna")
    assert runs.read(proj, tid)["pending"] is False


@needs_tmux
def test_uninstall_stops_every_helper_session_and_names_it(proj, run, lab, tmp_path, monkeypatch):
    """ORCH-2299 (R8.5): after `orch uninstall` a helper's live session (its tmux server and the run's own
    python process) kept running, and the output did not name it. Removing an add-on says when a session
    stays open."""
    _fake_claude(tmp_path, monkeypatch)
    _claude_live(proj)
    tid = _ticket(run)
    key = tickets.load(proj, tid)["key"]
    json.loads(run("run", "start", tid, "--json")[1])
    _until(lambda: runs_live.session_exists(proj, tid), what="the session is up")
    rec = runs.read(proj, tid)
    assert cli_addons._open_sessions(proj) == [(key, f"orch run stop {key}")]
    monkeypatch.setattr(addons, "remove", lambda root, name, purge=False: None)
    code, out, _ = run("addon", "remove", "hello")
    assert code == 0
    assert f"A helper session stays open: {key} (end it: orch run stop {key})." in out
    code, out, err = run("uninstall")
    assert code == 0, out + err
    assert f"Stopped the helper session of {key}" in out
    assert runs_live.tmux(proj, "list-sessions").returncode != 0  # no server of this workspace is left
    _until(lambda: not runs._running(rec.get("pid"), rec.get("pid_started")), what="the run's process ended")
    assert not (proj / ".orch" / "run").exists()


def test_sigterm_with_a_held_guard_kills_the_tree_first(proj, run, monkeypatch):
    """ORCH-3979: the submit watcher's check holds the guard; the SIGTERM handler ends the agent's tree at
    once and only then waits out the check before the claim goes. Waiting first (up to 30 s) left the
    agent and the claim behind when a SIGKILL came in that window."""
    import threading

    tid = _ticket(run)
    rec = runs.claim(proj, tid, "x", "fake", "oneshot")
    monkeypatch.setattr(runs, "_terminating", False)
    killed = []

    class Agent:
        pid = 424242

        def poll(self):
            return None

    monkeypatch.setattr(runs, "kill_tree", lambda pid, *a, **k: killed.append(pid))
    current = {"guard": threading.Lock(), "stop": threading.Event(), "proc": Agent()}
    current["guard"].acquire()  # the watcher's check is under way
    t = threading.Thread(target=runs.term_release, args=(proj, tid, rec["run"], current), daemon=True)
    t.start()
    end = time.monotonic() + 5
    while not killed and time.monotonic() < end:
        time.sleep(0.02)
    assert killed == [424242] and t.is_alive()  # the tree is gone while the check still runs
    assert current["stop"].is_set() and runs.read(proj, tid) is not None  # the claim waits for the check
    current["guard"].release()
    t.join(10)
    assert runs.read(proj, tid) is None

"""orch run start: a detached wrapper runs the agent, records its session, delivers pending input once."""

import json
import os
import shlex
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

from orch import config, runs, tickets

AGENT = Path(__file__).resolve().parents[2] / "e2e" / "fixtures" / "generic-agent" / "agent.py"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")


@pytest.fixture
def gen(proj, monkeypatch, subprocess_home, child_trust):
    """The generic fake agent as the folder's agent; its log says what it was told."""
    log = proj.parent / f"{proj.name}-agent.log"
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    monkeypatch.setenv("GENERIC_AGENT_LOG", str(log))

    def _set(extra="", name="fake"):
        cmd = f"{shlex.quote(sys.executable)} {shlex.quote(str(AGENT))} {extra} {{prompt}}"
        config.add_agent(proj, name, cmd, approve=True)
        config.set_key(proj, "workspace", "agent", name)
        return log

    return _set


def _wrappers(tid):
    """The detached `orch run _wrap ... --ticket <tid>` processes still alive (ps, POSIX only)."""
    import subprocess

    out = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True).stdout
    return [ln for ln in out.splitlines() if " run _wrap " in ln and f" --ticket {tid} " in ln]


def _wait(proj, tid, gone=True, timeout=25):
    """gone: the claim has ended AND the wrapper process has exited. The wrapper releases the claim and then
    still finishes (its output, its session): a test that ended at the claim left it running past the
    session's end, and the leftover-program check failed CI light (ORCH-4130)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if (runs.read(proj, tid) is None) == gone and not (gone and _wrappers(tid)):
            return
        time.sleep(0.05)
    what, left = ("end", _wrappers(tid)) if gone else ("appear", [])
    raise AssertionError(f"claim on {tid} did not {what}: {runs.read(proj, tid)} {left}")


def _lines(log, kind):
    if not log.exists():
        return []
    return [
        ln.split(": ", 1)[1]
        for ln in log.read_text(encoding="utf-8").splitlines()
        if ln.startswith(kind + ":")
    ]


def _ticket_with_check(proj, run, title="Do the thing"):
    tid = json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]
    run("check", "add", tid, "Step one", "--by", "human:t")
    return tid


def test_start_runs_the_agent_and_it_works_the_ticket(proj, run, gen):
    log = gen()
    tid = _ticket_with_check(proj, run)
    code, out, err = run("start" if False else "run", "start", tid, "--by", "agent:focus", "--json")
    assert code == 0
    r = json.loads(out)
    assert r["resumed"] is False and r["agent"] == "fake" and r["log"].startswith(".orch/run/logs/")
    assert "Using agent command from this folder's settings:" in err and "agent.py" in err
    _wait(proj, tid)
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["done"] is True  # the agent ran `orch check done` inside the run
    assert "Do the thing" in _lines(log, "prompt")[0]
    env = _lines(log, "env")[0].split()
    assert env[0] == r["run"] and env[1:] == [tid, "fake"]  # ORCH_RUN, ORCH_TICKET, ORCH_AGENT
    assert (proj / r["log"]).exists() and not t.get("sessions")  # a generic agent has no session
    rec = t["runs"][-1]  # the ticket keeps the run as a record (history.md 'Runs')
    assert rec["id"] == r["run"] and rec["agent"] == "fake" and rec["tasks"] == ["c1"]
    assert rec["ended"] >= rec["started"] and rec["minutes"] == 0


def test_second_start_gets_exit_2_and_the_event_goes_in_after_exactly_once(proj, run, gen):
    log = gen("--silent 1.5")
    tid = _ticket_with_check(proj, run)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid, gone=False)
    code, out, _ = run(
        "run",
        "start",
        tid,
        "--mode",
        "oneshot",
        "--by",
        "agent:phone",
        "--text",
        "Also add October",
        "--json",
    )
    j = json.loads(out)
    assert code == 2 and j["pending"] is True
    _wait(proj, tid)
    prompts = _lines(log, "prompt")
    assert len(prompts) == 2 and "Also add October" in prompts[1] and "Also add October" not in prompts[0]
    assert runs.undelivered(proj, tid) == []
    items = runs._pending_read(proj, tid)
    assert len(items) == 1 and items[0]["delivered_at"]


def test_killed_wrapper_with_a_live_agent_still_holds_the_ticket(proj, run, gen):
    # the agent lives until this test ends it: with 1.5 s of life it was gone on a loaded runner before the
    # second start asked, which then started a second agent (ORCH-2395, run 46063443606 try 2)
    log = gen("--silent 60")
    tid = _ticket_with_check(proj, run)
    run("run", "start", tid, "--mode", "oneshot")
    _wait(proj, tid, gone=False)
    rec = runs.read(proj, tid)
    end = time.monotonic() + 10
    while not runs.read(proj, tid).get("agent_pid") and time.monotonic() < end:
        time.sleep(0.05)
    rec = runs.read(proj, tid)
    assert rec["agent_pid"] and rec["agent_pid_started"]
    runs.pending_add(proj, tid, "phone", "message", "Use CHF")
    os.kill(rec["pid"], signal.SIGKILL)  # the wrapper we started
    os.waitpid(rec["pid"], 0)  # this test is its parent (a real `orch run start` exits and init reaps it)
    assert runs.state(runs.read(proj, tid)) == "alive"  # the agent still works: never two agents
    code, out, _ = run("run", "start", tid, "--mode", "oneshot", "--json")
    assert code == 2 and json.loads(out)["pending"] is True
    os.kill(rec["agent_pid"], signal.SIGKILL)  # the agent ends (nobody is left to collect it but init)
    end = time.monotonic() + 30
    while runs.state(runs.read(proj, tid)) != "dead" and time.monotonic() < end:
        time.sleep(0.1)
    assert runs.state(runs.read(proj, tid)) == "dead"
    gen("--silent 0.2", name="fake-short")  # the next agent is a short one
    assert "Use CHF" in " ".join(i["text"] for i in runs.undelivered(proj, tid))
    code, out, _ = run(
        "run", "start", tid, "--mode", "oneshot", "--json"
    )  # now the dead claim is taken over without asking
    assert code == 0
    _wait(proj, tid)
    told = [p for p in _lines(log, "prompt") if "Use CHF" in p]
    assert len(told) == 1 and runs.undelivered(proj, tid) == []


def _fake_claude(tmp_path, monkeypatch, resume_works):
    d = tmp_path / "clbin"
    d.mkdir()
    out = tmp_path / "claude-calls.txt"
    f = d / "claude"
    f.write_text(
        "#!/bin/sh\n"
        # orch asks which modes and which version it knows
        '[ "$1" = "--help" ] && { echo "choices: auto"; exit 0; }\n'
        '[ "$1" = "--version" ] && { echo "2.1.0 (Claude Code)"; exit 0; }\n'
        f'printf "%s " "$@" | tr "\\n" " " >> {shlex.quote(str(out))}; echo >> {shlex.quote(str(out))}\n'
        + (
            ""
            if resume_works
            else 'for a in "$@"; do [ "$a" = "--resume" ] && '
            '{ echo "No conversation found with session ID: x"; exit 1; }; done\n'
        )
        + "exit 0\n"
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    return out


def test_resume_is_used_when_there_is_a_session_and_allow_goes_to_argv_only(proj, run, tmp_path, monkeypatch):
    calls = _fake_claude(tmp_path, monkeypatch, resume_works=True)
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    old = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    tickets.record_session(proj, tid, "claude", old, runs.host())
    code, out, err = run("run", "start", tid, "--mode", "oneshot", "--allow", "Bash(git push:*)", "--json")
    assert code == 0 and json.loads(out)["resumed"] is True and err == ""
    _wait(proj, tid)
    line = calls.read_text(encoding="utf-8").splitlines()[0]
    assert f"--resume {old}" in line and "--allowedTools Bash(git push:*)" in line
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host()) == old
    # nothing was written for the allowance
    assert not (proj / ".claude").exists() and not list(proj.glob("**/settings*.json"))
    # --fresh starts a new conversation and records its id
    assert run("run", "start", tid, "--mode", "oneshot", "--fresh")[0] == 0
    _wait(proj, tid)
    second = calls.read_text(encoding="utf-8").splitlines()[1]
    assert "--session-id" in second and "--resume" not in second
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host()) != old


def test_failed_resume_falls_back_to_fresh_once_and_records_the_new_id(
    proj, run, tmp_path, monkeypatch, subprocess_home
):
    calls = _fake_claude(tmp_path, monkeypatch, resume_works=False)
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    old = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    tickets.record_session(proj, tid, "claude", old, runs.host())
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and "--resume" in lines[0] and "--session-id" in lines[1]
    new = tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host())
    assert new and new != old and new in lines[1]


def test_allow_is_ignored_with_one_notice_by_an_adapter_that_cannot_use_it(proj, run, gen):
    log = gen()
    tid = _ticket_with_check(proj, run)
    code, out, err = run("run", "start", tid, "--mode", "oneshot", "--allow", "Bash(rm:*)", "--json")
    assert code == 0 and "--allow was ignored" in err
    _wait(proj, tid)
    assert "Bash(rm:*)" not in " ".join(_lines(log, "prompt"))


def test_codex_session_comes_from_the_output(proj, run, tmp_path, monkeypatch):
    d = tmp_path / "cxbin"
    d.mkdir()
    fx = Path(__file__).resolve().parents[2] / "e2e" / "fixtures" / "agent-output" / "codex-exec-json.jsonl"
    f = d / "codex"
    f.write_text(f"#!/bin/sh\ncat {shlex.quote(str(fx))}\n")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    config.set_key(proj, "workspace", "agent", "codex")
    tid = _ticket_with_check(proj, run)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    assert (
        tickets.sessions_for(proj, tid, tickets.load(proj, tid), "codex", runs.host())
        == "01a1ad41-d898-7323-a687-0b497c12a830"
    )


def test_wrap_refuses_a_stdin_file_outside_the_run_folder(proj, run, gen):
    gen()
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "fake")
    victim = proj / "keep.txt"
    victim.write_text("data")
    code, _, err = run("run", "_wrap", rec["run"], "--ticket", tid, "--agent", "fake",
                       "--stdin-file", str(victim), "--", "true")  # fmt: skip
    assert code == 2 and victim.exists()


def test_a_plain_failure_does_not_fall_back_to_fresh(proj, run, tmp_path, monkeypatch):
    d = tmp_path / "clbin"
    d.mkdir()
    out = tmp_path / "calls.txt"
    f = d / "claude"
    f.write_text(
        '#!/bin/sh\n[ "$1" = --version ] && exit 0\n'
        f"echo x >> {shlex.quote(str(out))}\necho 'rate limit reached'\nexit 1\n"
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    old = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    tickets.record_session(proj, tid, "claude", old, runs.host())
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    assert len(out.read_text().splitlines()) == 1  # one try, no second run
    assert tickets.sessions_for(proj, tid, tickets.load(proj, tid), "claude", runs.host()) == old


def test_the_fresh_fallback_carries_the_pending_input(proj, run, tmp_path, monkeypatch, subprocess_home):
    calls = _fake_claude(tmp_path, monkeypatch, resume_works=False)
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    tickets.record_session(proj, tid, "claude", "f88ec2ca-0930-42dd-9d5e-00fbbd59067d", runs.host())
    runs.pending_add(proj, tid, "phone", "message", "Also add October")
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert "Also add October" in lines[0] and "Also add October" in lines[1]
    assert runs.undelivered(proj, tid) == []


def test_wrap_needs_the_exact_prompt_file_of_a_live_claim(proj, run, gen):
    gen()
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "fake")
    other = proj / ".orch" / "run" / "other.txt"
    other.write_text("keep")
    code, _, err = run("run", "_wrap", rec["run"], "--ticket", tid, "--agent", "fake",
                       "--stdin-file", str(other), "--", "true")  # fmt: skip
    assert code == 2 and other.exists()
    code, _, _ = run("run", "_wrap", "r_nosuchrun", "--ticket", tid, "--agent", "fake", "--", "true")
    assert code == 2 and runs.read(proj, tid)["run"] == rec["run"]


def test_prompt_file_is_private_from_the_start(proj):
    p = proj / ".orch" / "run" / "x.txt"
    runs._atomic(p, "secret", 0o600)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_a_failed_step_says_why_in_the_ticket_history(proj, run, tmp_path, monkeypatch):
    """`claude -p` not logged in prints an error result and stops: the person sees why nothing happened."""
    d = tmp_path / "clbin"
    d.mkdir()
    f = d / "claude"
    err = {"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}
    f.write_text(f"#!/bin/sh\necho '{json.dumps(err)}'\nexit 1\n")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    last = tickets.load(proj, tid)["history"][-1]
    assert last["text"] == "The helper stopped with an error: Not logged in · Please run /login"
    assert last["by"] == "agent:claude"
    assert tickets.load(proj, tid)["status"] == "waiting"  # never left Working
    (rec,) = tickets.load(proj, tid)["runs"]  # ORCH-5458: the run's own record says it too, as a field
    assert rec["failed"] is True and rec["ended"]


def test_failure_text_reads_the_tool_error_or_the_last_line():
    ok = '{"type": "result", "is_error": false, "result": "done"}'
    assert runs.failure_text(0, ok) is None and runs.failure_text(0, "all fine\n") is None
    assert runs.failure_text(1, "starting\nrate limit reached\n") == "rate limit reached"
    assert (
        runs.failure_text(0, '{"type": "result", "is_error": true, "result": "Not logged in"}')
        == "Not logged in"
    )
    assert runs.failure_text(2, '{"type": "system"}\n' + ok) == "exit code 2"
    assert runs.failure_text(3, "") == "exit code 3"


def test_failure_text_reads_an_error_event_of_a_json_stream():
    """ORCH-2946: a tool whose stream ends in an error event (no `is_error` result) is read by that event,
    not by a plain line printed before the stream started."""
    msg = (
        "You’ve hit your usage limit. Visit https://example.invalid/usage or try again at "
        "Dec 10th, 2026 8:58 AM."
    )
    out = "\n".join(
        [
            "Reading additional input from stdin...",
            '{"type":"thread.started","thread_id":"01a2"}',
            '{"type":"turn.started"}',
            json.dumps({"type": "error", "message": msg}),
            json.dumps({"type": "turn.failed", "error": {"message": msg}}),
        ]
    )
    assert runs.failure_text(1, out) == msg[:200]
    only_event = '{"type":"turn.started"}\n' + json.dumps({"type": "error", "message": "Not logged in"})
    assert runs.failure_text(1, only_event) == "Not logged in"
    assert runs.failure_text(0, '{"type":"turn.completed"}') is None  # a normal end stays no failure


def test_a_continued_conversation_counts_as_used_now(proj, run, tmp_path, monkeypatch):
    _fake_claude(tmp_path, monkeypatch, resume_works=True)
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    old = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
    tickets.record_session(proj, tid, "claude", old, runs.host())

    before = runs._iso(time.time() - 3 * 3600)  # over a day old it would start fresh (ORCH-4721)

    def stamp(t):
        t["sessions"][0]["last_used"] = before

    tickets.apply_op(proj, tid, stamp, by=tickets.SYSTEM)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    s = tickets.load(proj, tid)["sessions"][0]
    assert s["id"] == old and s["last_used"] > before


def test_a_stop_we_asked_for_is_not_logged_as_an_error(proj, run, tmp_path, monkeypatch):
    """Windows has no SIGTERM handler: a non-zero end after `orch run stop` is a normal end."""
    d = tmp_path / "clbin"
    d.mkdir()
    f = d / "claude"
    f.write_text("#!/bin/sh\nsleep 2\nexit 1\n")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    deadline = time.time() + 10
    while time.time() < deadline and not (runs.read(proj, tid) or {}).get("agent_pid"):
        time.sleep(0.05)
    with runs.locked(proj, tid):
        rec = runs.read(proj, tid)
        rec["stop_requested"] = tickets.now()
        runs._write(proj, rec)
    _wait(proj, tid)
    assert not any("stopped with an error" in h["text"] for h in tickets.load(proj, tid)["history"])


def test_run_messages_name_the_ticket_by_its_key(proj, run):
    tid = _ticket_with_check(proj, run)
    key = tickets.load(proj, tid)["key"]
    assert key and run("run", "stop", tid)[1].splitlines()[0] == f"Nothing is running on {key}."
    assert f"Claimed {key} " in run("run", "claim", tid, "--by", "agent:t")[1]


@pytest.mark.parametrize(
    "code, said", [(0, "The live session ended."), (3, "The live session ended with an error (exit code 3).")]
)
def test_a_live_session_that_ends_says_so_in_the_history(proj, run, code, said):
    """The live agent quit (or never got past its own first-run screens): the ticket says so."""
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    assert (
        runs.wrap_live(
            proj, rec["run"], tid, "claude", [sys.executable, "-c", f"raise SystemExit({code})"], None
        )
        == code
    )
    last = tickets.load(proj, tid)["history"][-1]
    assert (last["text"], last["by"]) == (said, "agent:claude")
    assert runs.read(proj, tid) is None
    (rec,) = tickets.load(proj, tid)["runs"]
    assert rec.get("failed") is (True if code else None)  # ORCH-5458: only a run that ended with an error


def test_a_live_session_we_stopped_adds_no_end_line(proj, run):
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    with runs.locked(proj, tid):
        r = runs.read(proj, tid)
        r["stop_requested"] = tickets.now()
        runs._write(proj, r)
    runs.wrap_live(proj, rec["run"], tid, "claude", [sys.executable, "-c", "raise SystemExit(1)"], None)
    assert not any("live session ended" in h["text"] for h in tickets.load(proj, tid)["history"])
    assert "failed" not in tickets.load(proj, tid)["runs"][0]  # a stop is no error


def test_the_holder_line_says_the_start_in_local_time():
    from orch import cli_run, net

    rec = {"agent": "claude", "by": "human:t", "started_at": "2026-11-06T13:57:13Z"}
    assert cli_run._holder_line(rec, "t_abc123").endswith(f"since {net.when('2026-11-06T13:57:13Z')}.")


@pytest.mark.parametrize("sid", ["bad:id", "bad.id"])
@pytest.mark.parametrize("parsed", [False, True])
def test_invalid_output_session_does_not_end_run(proj, run, monkeypatch, sid, parsed):
    from orch import adapters

    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "codex")
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda *a: (0, json.dumps({"thread_id": sid})))
    if parsed:  # defend the recording boundary even if an adapter returns an invalid ID
        monkeypatch.setattr(adapters, "parse_session", lambda *a: sid)
    assert runs.wrap(proj, rec["run"], tid, "codex", ["codex"]) == 0
    assert runs.read(proj, tid) is None
    ticket = tickets.load(proj, tid)
    assert not ticket.get("sessions")
    if parsed:
        assert "Skipped recording an invalid session id." in json.dumps(ticket)


def test_failure_text_skips_the_codex_stdin_notice_and_reads_its_error():
    # ORCH-2950: codex exec --json says it reads stdin first; the reason is its error event, not that notice
    out = (
        "Reading additional input from stdin...\n"
        '{"type":"thread.started","thread_id":"x"}\n{"type":"turn.started"}\n'
        '{"type":"error","message":"You have hit your usage limit."}\n'
        '{"type":"turn.failed","error":{"message":"You have hit your usage limit. Try again at 8:58 AM."}}\n'
    )
    assert runs.failure_text(1, out) == "You have hit your usage limit. Try again at 8:58 AM."
    assert runs.failure_text(1, "Reading additional input from stdin...\n") == "exit code 1"
    assert runs.failure_text(0, '{"type":"error","message":"stream broke"}') == "stream broke"
    assert runs.failure_text(0, '{"type":"turn.completed"}') is None


ACCOUNT_SWITCH = "CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"


def test_a_live_claude_session_never_asks_which_account_it_belongs_to(proj, run, monkeypatch):
    """ORCH-3267: Usage moves the subscription under a running session; Claude must not stop on it."""
    monkeypatch.delenv(ACCOUNT_SWITCH, raising=False)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    code = f"import os, sys; sys.exit(0 if os.environ.get({ACCOUNT_SWITCH!r}) == '1' else 5)"
    assert runs.wrap_live(proj, rec["run"], tid, "claude", [sys.executable, "-c", code], None) == 0


def test_a_one_step_claude_run_never_asks_which_account_it_belongs_to(proj, run, monkeypatch):
    monkeypatch.delenv(ACCOUNT_SWITCH, raising=False)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "claude")
    seen: list[dict] = []
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda _a, _w, _s, _l, env, *a, **k: (seen.append(env), (0, ""))[1])
    assert runs.wrap(proj, rec["run"], tid, "claude", ["claude"]) == 0
    assert seen and all(e.get(ACCOUNT_SWITCH) == "1" for e in seen)
    assert ACCOUNT_SWITCH not in os.environ  # only the helper's process gets it


def test_other_tools_get_no_claude_settings(proj, run, monkeypatch):
    monkeypatch.delenv(ACCOUNT_SWITCH, raising=False)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "codex")
    seen: list[dict] = []
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda _a, _w, _s, _l, env, *a, **k: (seen.append(env), (0, ""))[1])
    assert runs.wrap(proj, rec["run"], tid, "codex", ["codex"]) == 0
    assert seen and all(ACCOUNT_SWITCH not in e for e in seen)


CONNECTORS = "ENABLE_CLAUDEAI_MCP_SERVERS"


@pytest.mark.parametrize("setting", [None, "on"])
def test_a_claude_run_gets_no_account_connectors_unless_turned_on(proj, run, monkeypatch, setting):
    """ORCH-4407: claude.ai connectors are off in a workspace helper run; the workspace can turn them on."""
    from orch import mcplist

    monkeypatch.setenv(CONNECTORS, "true")  # orch's own environment never decides it
    if setting:
        mcplist.set_account_connectors(proj, setting)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "claude")
    seen: list[dict] = []
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda _a, _w, _s, _l, env, *a, **k: (seen.append(env), (0, ""))[1])
    assert runs.wrap(proj, rec["run"], tid, "claude", ["claude"]) == 0
    assert seen and all(e.get(CONNECTORS) == ("true" if setting else "false") for e in seen)


def test_a_live_claude_session_gets_no_account_connectors(proj, run, monkeypatch):
    monkeypatch.delenv(CONNECTORS, raising=False)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    code = f"import os, sys; sys.exit(0 if os.environ.get({CONNECTORS!r}) == 'false' else 5)"
    assert runs.wrap_live(proj, rec["run"], tid, "claude", [sys.executable, "-c", code], None) == 0


REMOVAL_SWITCH = "CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS"


@pytest.mark.parametrize("mode", ["full", "auto"])
def test_only_bypass_mode_switches_off_claudes_removal_question(proj, run, monkeypatch, mode):
    """ORCH-4209: a Claude helper in Bypass permissions (full) gets the switch, other modes do not."""
    from orch import config

    monkeypatch.delenv(REMOVAL_SWITCH, raising=False)
    config.set_permissions(proj, mode)
    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "claude")
    seen: list[dict] = []
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda _a, _w, _s, _l, env, *a, **k: (seen.append(env), (0, ""))[1])
    assert runs.wrap(proj, rec["run"], tid, "claude", ["claude"]) == 0
    assert seen and all((e.get(REMOVAL_SWITCH) == "1") is (mode == "full") for e in seen)
    assert REMOVAL_SWITCH not in os.environ


def test_the_removal_switch_follows_each_turns_planned_mode(proj, run, monkeypatch):
    """ORCH-4209: the switch is never inherited from orch's own environment, and a turn planned in another
    mode (the person lowered it during the run) drops it again."""
    from orch import config

    monkeypatch.setenv(REMOVAL_SWITCH, "1")  # orch itself was started with it: the helper must not inherit it
    config.set_permissions(proj, "auto")
    tid = _ticket_with_check(proj, run)
    base = {"PATH": "/bin", REMOVAL_SWITCH: "1"}
    assert REMOVAL_SWITCH not in runs._permission_env(proj, tid, "claude", base)
    assert runs._permission_env(proj, tid, "claude", base, "full")[REMOVAL_SWITCH] == "1"
    assert REMOVAL_SWITCH not in runs._permission_env(proj, tid, "claude", base, "auto")
    assert runs._permission_env(proj, tid, "claude", base, "auto")["PATH"] == "/bin"
    rec = runs.claim(proj, tid, "x", "claude")
    seen: list[dict] = []
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda _a, _w, _s, _l, env, *a, **k: (seen.append(env), (0, ""))[1])
    assert runs.wrap(proj, rec["run"], tid, "claude", ["claude"]) == 0
    assert seen and all(REMOVAL_SWITCH not in e for e in seen)


@pytest.mark.parametrize("where", ["plan", "record_session", "release"])
def test_a_wrapper_crash_mid_loop_leaves_no_claim_and_no_working(proj, run, monkeypatch, where):
    """ORCH-3979: plan, record_session or release raising inside the turn loop must not leave the claim on
    the ticket and the ticket Working (only a later `run status` would have set it right)."""
    from orch import adapters

    tid = _ticket_with_check(proj, run)
    rec = runs.claim(proj, tid, "x", "codex")
    tickets.mark_working(proj, tid, "human:t", "Codex")
    assert tickets.load(proj, tid)["status"] == "active"
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda *a: (0, ""))

    def boom(*a, **k):
        raise RuntimeError("disk gone")

    if where == "plan":  # turn 1 ends with input waiting, so the wrapper plans turn 2: that plan breaks
        real = runs.release
        calls = []

        def release_once_kept(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                return {"released": False, "pending": True}
            return real(*a, **k)

        monkeypatch.setattr(runs, "release", release_once_kept)
        monkeypatch.setattr(runs, "plan", boom)
    elif where == "record_session":
        monkeypatch.setattr(adapters, "parse_session", lambda *a, **k: "a1b2c3")
        monkeypatch.setattr(adapters, "transcript_exists", lambda *a, **k: None)
        monkeypatch.setattr(tickets, "record_session", boom)
    else:
        real = runs.release
        calls = []

        def release_breaks_once(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("disk gone")
            return real(*a, **k)

        monkeypatch.setattr(runs, "release", release_breaks_once)
    with pytest.raises(RuntimeError):
        runs.wrap(proj, rec["run"], tid, "codex", ["codex"])
    assert runs.read(proj, tid) is None  # the claim went with the wrapper
    assert tickets.load(proj, tid)["status"] != "active"  # and the ticket is not left Working


@pytest.mark.parametrize("got_going", [True, False])
def test_a_stop_on_the_usage_limit_is_said_once_in_orchs_words(proj, run, monkeypatch, got_going):
    """ORCH-5711: the tool's raw words (with its Upgrade link), the limit line and "The helper stopped before
    the work was finished" stood under each other for one stop."""
    said = "You've hit your usage limit. Upgrade: https://x.invalid"
    out = json.dumps({"type": "result", "is_error": True, "result": said})
    monkeypatch.setattr(runs, "_on_term", lambda *a: None)
    monkeypatch.setattr(runs, "_run_turn", lambda *a, **k: (1, out))
    tid = _ticket_with_check(proj, run)
    if got_going:  # it goes on with an earlier conversation
        tickets.record_session(proj, tid, "claude", "f88ec2ca-0930-42dd-9d5e-00fbbd59067d", runs.host())
    rec = runs.claim(proj, tid, "human:t", "claude", "oneshot")
    assert runs.wrap(proj, rec["run"], tid, "claude", ["claude"], resumed=got_going) == 1
    t = tickets.load(proj, tid)
    texts = [h["text"] for h in t["history"]]
    line = "Stopped on the usage limit; it continues by itself in about an hour."
    assert texts.count(line) == 1
    assert not any("Upgrade" in x or "stopped with an error" in x or x == tickets.STOPPED_TEXT for x in texts)
    assert t["status"] == ("ready" if got_going else "waiting")
    if not got_going:
        assert t["waiting_on"]["ref"] == line


GO_ON = "Model moved up to Opus. Go on with the ticket."


def _claude_that_moves_up(tmp_path, monkeypatch):
    """A scripted Claude: its first turn moves its ticket up and ends right there (the answer it got is kept);
    every later turn finishes the ticket. Each call's arguments are one line of the returned file."""
    d = tmp_path / "upbin"
    d.mkdir()
    calls, answer = tmp_path / "up-calls.txt", tmp_path / "up-answer.txt"
    orch, log = f"{shlex.quote(sys.executable)} -m orch", f">> {shlex.quote(str(answer))} 2>&1"
    f = d / "claude"
    f.write_text(
        "#!/bin/sh\n"
        '[ "$1" = "--help" ] && { echo "choices: auto"; exit 0; }\n'
        '[ "$1" = "--version" ] && { echo "2.1.0 (Claude Code)"; exit 0; }\n'
        f'printf "%s " "$@" | tr "\\n" " " >> {shlex.quote(str(calls))}; echo >> {shlex.quote(str(calls))}\n'
        f"if [ ! -f {shlex.quote(str(answer))} ]; then\n"
        f'  {orch} ticket model "$ORCH_TICKET" up --why "it touches the sync design" '
        f"> {shlex.quote(str(answer))} 2>&1\n"
        "  exit 0\n"
        "fi\n"
        f'{orch} check done "$ORCH_TICKET" c1 --note "done on the bigger model" {log}\n'
        f'{orch} ticket status "$ORCH_TICKET" done --summary "Step one is done." {log}\n'
        "exit 0\n"
    )
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    return calls, answer


def test_a_move_up_in_a_one_step_run_goes_on_by_itself_on_the_new_model(
    proj, run, tmp_path, monkeypatch, subprocess_home, child_trust
):
    """ORCH-5710: the helper ends its turn right after `orch ticket model <id> up`. The wrapper takes the next
    turn on Opus; before, the run ended there and the ticket lay in To do with nothing to start it again."""
    calls, answer = _claude_that_moves_up(tmp_path, monkeypatch)
    config.set_key(proj, "workspace", "agent", "claude")
    config.set_permissions(proj, "ask")  # no `claude --help` probe in the fake's call log
    tid = _ticket_with_check(proj, run)
    assert run("run", "start", tid, "--mode", "oneshot")[0] == 0
    _wait(proj, tid)
    said = answer.read_text(encoding="utf-8")
    assert "Moved up to Opus. End this reply now: orch starts the next turn on Opus by itself" in said
    assert "next start" not in said
    first, second = calls.read_text(encoding="utf-8").splitlines()
    assert "--model sonnet" in first and "--model opus" in second
    assert GO_ON in second
    t = tickets.load(proj, tid)
    assert t["checklist"][0]["done"] is True  # the work went on with no person
    assert t["status"] in runs.FINISHED, t["status"]  # not back in To do
    assert not any("stopped before the work was finished" in h["text"] for h in t["history"])


def test_only_a_one_step_run_of_orchs_takes_the_next_turn_for_a_move_up(proj, run):
    """ORCH-5710: with no run, a session by hand or a prepare run the answer stays "the next start"."""
    tid = _ticket_with_check(proj, run)
    assert runs.switch_next_turn(proj, tid, "opus") is False  # no run: nothing takes a next turn
    rec = runs.claim(proj, tid, "agent:claude", "claude")
    assert runs.switch_next_turn(proj, tid, "opus") is False  # no wrapper of orch's works under it
    runs.set_process(proj, tid, rec["run"], os.getpid(), prepare=True)
    assert runs.switch_next_turn(proj, tid, "opus") is False  # Prepare ends by itself
    assert "model_switch" not in runs.read(proj, tid)
    code, out = run("ticket", "model", tid, "up", "--why", "it touches the sync design")[:2]
    assert code == 0 and "The next start runs on Opus." in out
    runs.release(proj, tid, rec["run"])
    other = _ticket_with_check(proj, run, "Another thing")
    rec = runs.claim(proj, other, "agent:claude", "claude")
    runs.set_process(proj, other, rec["run"], os.getpid())
    code, out = run("ticket", "model", other, "up", "--why", "it touches the sync design")[:2]
    assert code == 0 and "End this reply now: orch starts the next turn on Opus by itself" in out
    assert runs.read(proj, other)["model_switch"]["to"] == "opus"
    # the turn's end: the words that send it on wait as input, once
    assert runs._switch_turn(proj, other, rec["run"]) is True
    assert [i["text"] for i in runs.undelivered(proj, other)] == [GO_ON]
    assert runs._switch_turn(proj, other, rec["run"]) is False
    runs.release(proj, other, rec["run"])

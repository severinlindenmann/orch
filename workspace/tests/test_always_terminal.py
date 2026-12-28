"""Report r-1128-1616-ws: a helper started from the dashboard on a Mac showed raw JSON in Focus instead of a
terminal. Every start mode (dashboard Start, CLI, Live/Focus, automation, API key, prepare) on every platform
ends with a live terminal, or with its own plain reason on the run and a readable log under it."""

import json
import os
import stat

import pytest
from test_run_wrap import gen  # noqa: F401 - the generic fake agent as the folder's agent

from orch import logview, runs, runs_live, runwatch

LIVE_TOOL = {"live": {"fresh": ["x"]}, "capabilities": {"interactive_tmux": True}}
ONE_STEP_TOOL = {"capabilities": {"interactive_tmux": False}}


def _fake_tmux(folder):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "tmux"
    exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_a_short_path_still_finds_an_installed_tmux(tmp_path, monkeypatch):
    """The dashboard, the automation, a phone message or cron start helpers with a short PATH: an installed
    tmux in the Homebrew folder must still give a live terminal (before: one step, raw log)."""
    exe = _fake_tmux(tmp_path / "brew" / "bin")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    assert runs_live.tmux_bin() is None and not runs_live.available(LIVE_TOOL)  # PATH only: the bug
    monkeypatch.setattr(runs_live, "TMUX_DIRS", (str(tmp_path / "nothing"), str(exe.parent)))
    assert runs_live.tmux_bin() == str(exe)
    assert runs_live.available(LIVE_TOOL)
    assert not runs_live.available(ONE_STEP_TOOL)  # a tool that cannot run interactively stays one step


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_tmux_on_path_wins(tmp_path, monkeypatch):
    on_path = _fake_tmux(tmp_path / "path")
    _fake_tmux(tmp_path / "brew")
    monkeypatch.setenv("PATH", str(on_path.parent))
    monkeypatch.setattr(runs_live, "TMUX_DIRS", (str(tmp_path / "brew"),))
    assert runs_live.tmux_bin() == str(on_path)


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_a_test_run_can_empty_the_folders_outside_path(tmp_path, monkeypatch):
    """ORCH-3161: e2e scenarios take tmux and the agent tools off PATH, but on a Mac with Homebrew orch found
    both in /opt/homebrew/bin. ORCH_NO_PERSON_DIRS empties every such fixed folder in one place; unset (every
    person's install) nothing changes."""
    from orch import adapters, launchenv

    brew = tmp_path / "brew" / "bin"
    exe = _fake_tmux(brew)
    tool = brew / "zz-agent-tool"
    tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    tool.chmod(0o755)
    short = tmp_path / "short"  # a PATH with no tmux in it on any computer (/usr/bin has one on CI's Linux)
    short.mkdir()
    monkeypatch.setenv("PATH", str(short))
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(runs_live, "TMUX_DIRS", (str(brew),))
    monkeypatch.setattr(launchenv, "TMUX_DIRS", (str(brew),))
    monkeypatch.setattr(adapters, "TOOL_DIRS", (str(brew),))
    env = {"PATH": str(short)}
    monkeypatch.delenv("ORCH_NO_PERSON_DIRS", raising=False)
    assert runs_live.tmux_bin() == str(exe)
    assert launchenv.with_tmux(env)["PATH"].endswith(str(brew))
    assert adapters.find_binary("zz-agent-tool") == str(tool)
    assert launchenv.person_dirs(("/a", "/b")) == ("/a", "/b")

    monkeypatch.setenv("ORCH_NO_PERSON_DIRS", "1")
    assert runs_live.tmux_bin() is None and not runs_live.available(LIVE_TOOL)
    assert launchenv.with_tmux(env) is env
    assert adapters.find_binary("zz-agent-tool") is None
    assert launchenv.person_dirs(("/a", "/b")) == ()


def test_windows_never_looks_for_tmux(monkeypatch, tmp_path):
    _fake_tmux(tmp_path)
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(runs_live.os, "name", "nt")
    monkeypatch.setattr(runs_live, "TMUX_DIRS", (str(tmp_path),))
    assert runs_live.tmux_bin() is None and not runs_live.available(LIVE_TOOL)


@pytest.mark.parametrize(
    "case, osname, live_ok, tool, kw, want",
    [
        ("dashboard/CLI/Focus Start on Windows", "nt", False, LIVE_TOOL, {}, "windows"),
        ("Start on Linux or macOS without tmux", "posix", False, LIVE_TOOL, {}, "no-tmux"),
        ("Start with a tool that cannot run live", "posix", False, ONE_STEP_TOOL, {}, "agent"),
        ("a live session did not take the input", "posix", True, LIVE_TOOL, {}, "retry"),
        ("scheduled automation start", "posix", True, LIVE_TOOL,
         {"asked": "oneshot", "by": runs_live.AUTOMATION_BY}, "scheduled"),
        ("CLI --mode oneshot", "posix", True, LIVE_TOOL, {"asked": "oneshot", "by": "human:a"}, "asked"),
        ("API key start", "posix", True, LIVE_TOOL, {"credit": True}, "api-key"),
        ("API key start on Windows", "nt", False, LIVE_TOOL, {"credit": True}, "api-key"),
        ("prepare (Save without starting)", "posix", True, LIVE_TOOL,
         {"prepare": True, "asked": "oneshot"}, "prepare"),
    ],
)  # fmt: skip
def test_every_one_step_start_keeps_its_reason(monkeypatch, case, osname, live_ok, tool, kw, want):
    monkeypatch.setattr(runs.os, "name", osname)
    got = runs.no_live_reason(tool, live_ok, **kw)
    assert got == want, case
    assert got in runs.NO_LIVE


def test_the_reasons_are_the_contract(proj):
    from pathlib import Path

    schema = json.loads(
        (Path(__file__).resolve().parents[2] / "contracts" / "run.schema.json").read_text(encoding="utf-8")
    )
    assert tuple(schema["properties"]["no_live"]["enum"]) == runs.NO_LIVE


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_an_automation_one_step_start_records_why(proj, run, gen, monkeypatch):  # noqa: F811
    """The automation's scheduled start asks for one step: the run says so, so Focus can say it."""
    gen("--silent 3")
    tid = json.loads(run("ticket", "new", "Nightly report", "--json", "--by", "human:t")[1])["id"]
    code, out, err = run("run", "start", tid, "--mode", "oneshot", "--by", runs_live.AUTOMATION_BY)
    assert code == 0, out + err
    rec = runs.read(proj, tid)
    assert rec["mode"] == "oneshot" and rec["no_live"] == "scheduled"
    run("run", "stop", tid)


CLAUDE_LINES = [
    json.dumps({"type": "system", "subtype": "init", "model": "claude-opus-5-5"}),
    json.dumps(
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Reading the ticket."}]}}
    ),
    json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Bash",
                        "input": {"command": "orch ticket show t_1", "description": "x"},
                    }
                ]
            },
        }
    ),
    json.dumps(
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "content": "Make the report\nline 2"}]},
        }
    ),
    json.dumps({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 12}),
    json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Done."}),
]


def test_a_claude_stream_reads_like_a_terminal():
    rows = logview.readable(CLAUDE_LINES)
    assert rows == [
        "",
        "Reading the ticket.",
        "● Bash(orch ticket show t_1)",
        "  ⎿ Make the report",
        "",
        "● Finished",
    ]
    assert not any(r.lstrip().startswith("{") for r in rows)


def test_a_claude_error_end_says_what_went_wrong():
    ev = {
        "type": "result",
        "subtype": "error_max_turns",
        "is_error": True,
        "errors": ["Reached the turn limit"],
    }
    assert logview.readable([json.dumps(ev)]) == ["", "● Stopped with an error: Reached the turn limit"]
    ev = {"type": "result", "subtype": "error_during_execution", "is_error": True}
    assert logview.readable([json.dumps(ev)])[-1] == "● Stopped with an error: error during execution"


def test_a_codex_stream_reads_like_a_terminal():
    lines = [
        json.dumps({"type": "thread.started", "thread_id": "x"}),
        json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "hmm"}}),
        json.dumps(
            {
                "type": "item.completed",
                "item": {
                    "type": "command_execution",
                    "command": "ls",
                    "aggregated_output": "a\nb",
                    "exit_code": 0,
                },
            }
        ),
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "All done."}}),
    ]
    assert logview.readable(lines) == ["● Shell(ls)", "  ⎿ a", "", "All done."]


def test_plain_output_and_half_written_events():
    """A generic tool's plain lines stay; an event still being written never shows as machine text."""
    rows = logview.readable(["plain output", '{"type":"assistant","message":{"content":[{"ty', "{not json"])
    assert rows == ["plain output", "{not json"]


def test_focus_gets_the_readable_log_of_a_one_step_run(proj):
    log = proj / ".orch" / "run" / "logs" / "t_x-r_1.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(CLAUDE_LINES) + "\n", encoding="utf-8")
    rows = runwatch.log_tail(proj, {"log": log.relative_to(proj).as_posix()}, 20)
    assert "● Bash(orch ticket show t_1)" in rows and "Reading the ticket." in rows
    assert not any('"type"' in r for r in rows)


def _log(proj):
    log = proj / ".orch" / "run" / "logs" / "t_x-r_1.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("Reading the ticket.\n", encoding="utf-8")
    return log, {"log": log.relative_to(proj).as_posix()}


def test_a_log_another_program_holds_for_a_moment_still_shows(proj, monkeypatch):
    """Windows, ORCH-6590: a virus scan holds a new file for a moment. Focus said "no log" for it."""
    log, rec = _log(proj)
    tries = []
    read = runwatch.runs.log_bytes

    def held(path, last):
        tries.append(path)
        if len(tries) < 3:
            raise PermissionError(13, "held by another program")
        return read(path, last)

    monkeypatch.setattr(runwatch.runs, "log_bytes", held)
    monkeypatch.setattr(runwatch, "LOG_HELD_WAITS", (0, 0, 0), raising=False)
    assert runwatch.log_tail(proj, rec, 20) == ["Reading the ticket."]
    tries.clear()
    monkeypatch.setattr(runwatch, "LOG_HELD_WAITS", (0,), raising=False)
    assert runwatch.log_tail(proj, rec, 20) == []  # held for longer: no log now, never an error
    log.unlink()
    tries.clear()
    monkeypatch.setattr(runwatch.runs, "log_bytes", read)
    monkeypatch.setattr(runwatch.time, "sleep", lambda s: tries.append(s))
    assert runwatch.log_tail(proj, rec, 20) == [] and not tries  # no log yet: no wait either


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to open a file another program holds")
def test_a_log_windows_really_holds_for_a_moment_still_shows(proj, monkeypatch):
    import ctypes
    import threading

    log, rec = _log(proj)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k32.CreateFileW.argtypes += [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = k32.CreateFileW(str(log), 0x80000000, 0, None, 3, 0x80, None)  # read, shared with nobody
    assert handle != ctypes.c_void_p(-1).value
    monkeypatch.setattr(
        runwatch, "LOG_HELD_WAITS", (0.1,) * 100, raising=False
    )  # a busy computer starts the timer late
    timer = threading.Timer(0.3, k32.CloseHandle, [handle])
    timer.start()
    try:
        assert runwatch.log_tail(proj, rec, 20) == ["Reading the ticket."]
    finally:
        timer.join()


@pytest.mark.skipif(os.name == "nt", reason="no tmux on Windows")
def test_tmux_runs_by_name_on_path_and_by_its_path_off_it(tmp_path, monkeypatch):
    """On PATH nothing changes (`tmux`); off PATH the found program runs by its full path."""
    exe = _fake_tmux(tmp_path / "brew")
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: "/somewhere/tmux")
    assert runs_live.tmux_prog() == "tmux"
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(runs_live, "TMUX_DIRS", (str(exe.parent),))
    assert runs_live.tmux_prog() == str(exe)

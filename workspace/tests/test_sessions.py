"""Sessions without a ticket (ORCH-364, draft D): empty helper, chat helper, plain terminal, Manager; one
start path."""

import json
import os
import shutil
import subprocess
import time

import pytest
from fakes import helper_on

from orch import conpty, manager, runs, runs_live, sessions, tend, tickets
from orch.errors import Refused


@pytest.fixture
def fake_start(monkeypatch):
    started = []
    shells: set[str] = set()  # the plain terminal's shell without a real tmux
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: tid in shells)
    monkeypatch.setattr(sessions, "start_shell", lambda root, tid: shells.add(tid) is None)
    monkeypatch.setattr(
        sessions, "stop_shell", lambda root, tid: tid in shells and shells.discard(tid) is None
    )

    def start(root, tid, by, fresh=False, mode=None, **kw):
        started.append((tid, mode))
        return {"run": "r_x", "notes": []}

    monkeypatch.setattr(runs, "start", start)
    helper_on(monkeypatch, lambda root, tid: tid in [s[0] for s in started])
    return started


def test_the_empty_helper_and_terminal_are_hidden_tickets_made_once(proj, run):
    e = tickets.ensure_session(proj, "empty", "human:t")
    term = tickets.ensure_session(proj, "terminal", "human:t")
    assert tickets.ensure_session(proj, "empty", "human:t") == e and e != term
    t = tickets.load(proj, e)
    assert t["session"] == "empty" and t["title"] == "Empty helper" and not t.get("key")
    assert tickets.is_session(proj, e) and not tickets.is_manager(proj, e) and not tickets.is_general(proj, e)
    assert tickets.manager_id(proj) is None and tickets.general_id(proj) is None
    listed = json.loads(run("ticket", "list", "--all", "--json")[1])
    assert not {e, term} & {x["id"] for x in listed}
    ignore = (proj / ".orch" / ".gitignore").read_text(encoding="utf-8")
    assert f"tickets/{e}.json" in ignore and f"tickets/{term}.json" in ignore
    with pytest.raises(Refused, match="No such session"):
        tickets.ensure_session(proj, "chat", "human:t")


@pytest.mark.parametrize("status", ["done", "review", "dropped", "open", "active"])
def test_a_session_without_a_ticket_is_never_finished_or_moved(proj, status):
    tid = tickets.ensure_session(proj, "empty", "human:t")
    with pytest.raises(Refused, match="session without a ticket is not a ticket"):
        tickets.set_status(proj, tid, status, "human:t")


def test_new_starts_each_helper_live_through_one_path(proj, fake_start, monkeypatch):
    monkeypatch.setattr(
        manager,
        "start",
        lambda root, by, fresh=False, **kw: {
            "started": True,
            "notes": [],
            "ticket": tickets.ensure_manager(root, by),
        },
    )
    d = sessions.new(proj, "empty", "human:t")
    e = tickets.session_id(proj, "empty")
    assert d["id"] == e and d["started"] and d["open"] and d["title"] == "Empty helper"
    c = sessions.new(proj, "chat", "human:t")
    assert c["id"] == tickets.general_id(proj) and c["started"]
    assert fake_start == [(e, "live"), (c["id"], "live")]
    again = sessions.new(proj, "empty", "human:t")
    assert again["started"] is False and len(fake_start) == 2  # already open: goes to it
    m = sessions.new(proj, "manager", "human:t")
    assert m["id"] == tickets.manager_id(proj) and m["kind"] == "manager"
    with pytest.raises(Refused, match="No such session"):
        sessions.new(proj, "ticket", "human:t")


def test_the_empty_helper_says_its_model_and_starts_on_the_persons_pick(proj, fake_start, run):
    """ORCH-710: the New menu shows the model the Empty helper starts on and the person can pick another."""
    from orch import modelpick

    tid = tickets.ensure_session(proj, "empty", "human:t")
    first = sessions.one(proj, "empty")
    assert (
        first["model"]
        == tickets.next_model(tickets.load(proj, tid))
        == modelpick.pick(tickets.load(proj, tid))[0]
    )
    d = sessions.new(proj, "empty", "human:t", model="haiku")
    assert d["started"] and d["model"] == "haiku"
    m = tickets.load(proj, tid)["model"]
    assert m["name"] == "haiku" and modelpick.by_person(tickets.load(proj, tid))
    assert sessions.listing(proj)[0]["model"] == "haiku"
    again = sessions.new(
        proj, "empty", "human:t", model="opus"
    )  # already running: goes to it, model unchanged
    assert again["started"] is False and tickets.load(proj, tid)["model"]["name"] == "haiku"
    with pytest.raises(Refused, match="plain terminal runs no helper"):
        sessions.new(proj, "terminal", "human:t", model="opus")


def test_new_starts_each_helper_on_the_tool_and_model_picked(proj, monkeypatch):
    """ORCH-1660/ORCH-1617: the New menu's and the wall's Runs on row: every helper without a ticket starts on
    the tool and model the person picked; one already running keeps both; a plain terminal takes neither."""
    from orch import adapters

    started = []

    def start(root, tid, by, fresh=False, mode=None, **kw):
        started.append((tid, kw.get("agent")))
        return {"run": "r_x", "notes": []}

    monkeypatch.setattr(runs, "start", start)
    helper_on(monkeypatch, lambda root, tid: tid in [s[0] for s in started])
    monkeypatch.setattr(runs_live, "running", lambda root, tid: False, raising=False)
    monkeypatch.setattr(adapters, "load", lambda name, root=None: {"name": name, "capabilities": {}})
    c = sessions.new(proj, "chat", "human:t", model="haiku", agent="codex")
    assert started == [(c["id"], "codex")] and c["model"] == "haiku"
    assert tickets.load(proj, c["id"])["model"]["name"] == "haiku"
    m = sessions.new(proj, "manager", "human:t", model="opus", agent="codex")
    assert started[-1] == (m["id"], "codex") and m["model"] == "opus"
    e = sessions.new(proj, "empty", "human:t")
    assert started[-1] == (e["id"], None)  # nothing picked: the usual tool
    again = sessions.new(proj, "chat", "human:t", model="sonnet", agent="claude")
    assert again["started"] is False and len(started) == 3
    assert tickets.load(proj, c["id"])["model"]["name"] == "haiku"  # a running one keeps its model
    with pytest.raises(Refused, match="plain terminal runs no helper"):
        sessions.new(proj, "terminal", "human:t", agent="codex")


def test_new_refuses_a_tool_nobody_knows_before_anything_starts(proj, fake_start):
    with pytest.raises(Refused):
        sessions.new(proj, "empty", "human:t", agent="no-such-tool")
    assert fake_start == []


def test_the_usual_pick_stays_orchs_choice(proj, fake_start):
    tid = tickets.ensure_session(proj, "empty", "human:t")
    usual = sessions.one(proj, "empty")["model"]
    sessions.new(proj, "empty", "human:t", model=usual)
    assert "model" not in tickets.load(proj, tid)  # same as orch's pick: no person's choice is written


def test_cli_session_new_takes_a_model(proj, run, monkeypatch):
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: {"run": "r_x", "notes": []})
    code, out, _ = run("session", "new", "empty", "--model", "sonnet", "--json")
    assert code == 0 and json.loads(out)["model"] == "sonnet"


def test_cli_session_new_takes_a_tool(proj, run, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        runs, "start", lambda root, tid, by, **kw: seen.update(kw) or {"run": "r_x", "notes": []}
    )
    code, out, err = run("session", "new", "chat", "--agent", "claude", "--json")
    assert code == 0, err
    assert seen.get("agent") == "claude"


def test_the_plain_terminal_is_a_shell_open_until_closed(proj, fake_start):
    d = sessions.new(proj, "terminal", "human:t")
    assert d["started"] and d["open"] and not d["running"] and fake_start == []  # no helper, no slot
    assert d["shell"] and d["tmux"] == {"socket": runs_live.socket_name(proj), "session": d["id"]}
    assert sessions.new(proj, "terminal", "human:t")["started"] is False
    shut = sessions.close(proj, "terminal", "human:t")
    assert shut["closed"] and not shut["open"] and not shut["shell"] and "tmux" not in shut
    assert sessions.close(proj, "terminal", "human:t")["closed"] is False
    back = sessions.new(proj, "terminal", "human:t")
    assert back["started"] and back["open"] and back["shell"] and back["id"] == d["id"]


def test_a_plain_terminal_whose_shell_ended_starts_it_again(proj, fake_start):
    d = sessions.new(proj, "terminal", "human:t")
    sessions.stop_shell(proj, d["id"])  # the person typed exit, or this computer restarted
    assert sessions.one(proj, "terminal")["open"] and not sessions.one(proj, "terminal")["shell"]
    again = sessions.new(proj, "terminal", "human:t")
    assert again["started"] and again["shell"]


def test_without_tmux_the_plain_terminal_stays_a_placeholder(proj, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    d = sessions.new(proj, "terminal", "human:t")
    assert d["started"] and d["open"] and d["shell"] is False and "tmux" not in d


@pytest.mark.skipif(os.name == "nt" or shutil.which("tmux") is None, reason="needs tmux")
@pytest.mark.skipif(
    "faketime" in os.environ.get("LD_PRELOAD", ""), reason="a real tmux hangs under libfaketime"
)
def test_the_plain_terminal_runs_a_real_shell_in_the_workspace(proj):
    sock = runs_live.socket_name(proj)
    try:
        d = sessions.new(proj, "terminal", "human:t")
        assert d["shell"] and runs_live.session_exists(proj, d["id"])
        where = runs_live.tmux(
            proj, "display-message", "-p", "-t", runs_live.target(d["id"]), "#{pane_current_path}"
        )
        assert os.path.realpath(where.stdout.strip()) == os.path.realpath(proj)
        assert sessions.close(proj, "terminal", "human:t")["closed"]
        assert not runs_live.session_exists(proj, d["id"])
    finally:
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, check=False)


def test_the_plain_terminal_on_windows_is_powershell(monkeypatch, tmp_path):
    """ORCH-2503: on Windows the plain terminal runs PowerShell 7 when installed, else the Windows PowerShell
    every Windows has, else the command prompt; a Mac and Linux keep the person's login shell."""
    found = {"pwsh": str(tmp_path / "Program Files" / "PowerShell" / "7" / "pwsh.exe")}
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: found.get(name))
    assert sessions._windows_shell() == [found["pwsh"], "-NoLogo"]
    monkeypatch.chdir(tmp_path)
    found["pwsh"] = str(tmp_path / "pwsh.exe")  # one lying in the current folder is never run
    assert sessions._windows_shell()[0] != found["pwsh"]
    found.clear()
    system = tmp_path / "Windows"
    ps = system / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    ps.parent.mkdir(parents=True)
    ps.write_text("")
    monkeypatch.setenv("SystemRoot", str(system))
    assert sessions._windows_shell() == [str(ps), "-NoLogo"]
    ps.unlink()
    monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")
    assert sessions._windows_shell() == [r"C:\Windows\System32\cmd.exe"]
    monkeypatch.setattr(sessions, "_windows_shell", lambda: ["pwsh.exe", "-NoLogo"])
    monkeypatch.setattr(sessions.os, "name", "nt")
    assert sessions.shell_argv() == ["pwsh.exe", "-NoLogo"]
    monkeypatch.setattr(sessions.os, "name", "posix")
    monkeypatch.setattr(sessions, "_login_shell", lambda: "/bin/zsh")
    assert sessions.shell_argv() == ["/bin/zsh", "-l"]


@pytest.mark.skipif(not conpty.supported(), reason="no pseudo console on this machine")
def test_the_plain_terminal_runs_in_orchs_own_terminal_host(proj, monkeypatch):
    """ORCH-2503: where orch's own terminal host stands in for tmux (Windows), the plain terminal starts its
    shell there with the same calls, takes typing, shows its screen and ends with close."""
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: runs_live.BUILTIN)
    if os.name != "nt":
        monkeypatch.setattr(sessions, "shell_argv", lambda: ["/bin/sh"])
    try:
        d = sessions.new(proj, "terminal", "human:t")
        assert d["shell"] and runs_live.session_exists(proj, d["id"])
        assert d["tmux"] == {"socket": runs_live.socket_name(proj), "session": d["id"]}
        at = runs_live.target(d["id"])
        assert runs_live.tmux(proj, "send-keys", "-t", at, "-l", "echo pl''ain-ok").returncode == 0
        runs_live.tmux(proj, "send-keys", "-t", at, "Enter")
        end = time.monotonic() + 90  # a busy Windows VM still showed a blank screen after 20 s (ORCH-4557)
        while time.monotonic() < end and "plain-ok" not in runs_live._pane_text(proj, d["id"]):
            time.sleep(0.1)
        assert "plain-ok" in runs_live._pane_text(proj, d["id"])
        assert sessions.close(proj, "terminal", "human:t")["closed"]
        assert not runs_live.session_exists(proj, d["id"])
    finally:
        runs_live.tmux(proj, "kill-server")


def test_listing_names_only_what_was_made_in_menu_order(proj, fake_start):
    assert sessions.listing(proj) == []
    sessions.new(proj, "terminal", "human:t")
    sessions.new(proj, "empty", "human:t")
    rows = sessions.listing(proj)
    assert [r["kind"] for r in rows] == ["empty", "terminal"] and all(r["open"] for r in rows)


def test_the_empty_helper_works_in_the_workspace_and_says_its_role(proj, monkeypatch):
    from orch import worktrees

    tid = tickets.ensure_session(proj, "empty", "human:t")
    monkeypatch.setattr(
        worktrees, "route", lambda *a: pytest.fail("a session without a ticket is never routed to a copy")
    )
    rec, notes = runs.claim_routed(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    assert runs.workdir_for(proj, rec, tid) == proj and notes == []
    text = sessions.empty_prompt(tickets.load(proj, tid), "- human:t: hello")
    assert tid in text and "without a task" in text
    assert "hello" in text and "never finish it" in text
    assert f"orch ticket model {tid} up" in text  # ORCH-710: it starts small and moves up when it turns hard


def test_the_empty_helper_starts_on_sonnet_and_moves_up_to_opus(proj):
    """ORCH-710 (owner 19 Nov): Sonnet by default; moved up it stays on Opus for its next starts."""
    from orch import modelpick

    tid = tickets.ensure_session(proj, "empty", "human:t")
    assert modelpick.pick(tickets.load(proj, tid)) == (
        "sonnet",
        "the Empty helper has no task yet; it moves up when the work turns hard",
    )
    assert tickets.pick_model(proj, tid, "orch") == "sonnet"
    t, moved = tickets.move_up(proj, tid, "the person asked for a new page design", "agent:claude")
    assert moved and sessions.one(proj, "empty")["model"] == "opus"


def test_the_watcher_never_nudges_the_empty_helper(proj, monkeypatch):
    tid = tickets.ensure_session(proj, "empty", "human:t")
    rec = runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    rec["live"] = {"state": "idle", "since": runs._iso(time.time() - 3600)}
    runs._write(proj, rec)
    assert tid not in [r["ticket"] for r in tend.plan(proj)]
    assert not runs.settle(proj, tid, "human:t")  # never moved to Ready: it is no piece of work


def test_cli_new_list_close(proj, run, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)  # the CLI path, without a real shell
    code, out, _ = run("session", "list")
    assert code == 0 and "No session without a ticket" in out
    code, out, _ = run("session", "new", "terminal")
    assert code == 0 and "Started the Plain terminal" in out
    d = json.loads(run("session", "list", "--json")[1])
    assert [(r["kind"], r["open"]) for r in d["sessions"]] == [("terminal", True)]
    code, out, _ = run("session", "close", "terminal")  # the older name of end still works
    assert code == 0 and "Ended the Plain terminal" in out
    monkeypatch.setattr(runs_live, "stop", lambda *a, **k: pytest.fail("nothing runs"))
    code, out, _ = run("session", "close", "empty")
    assert code == 0 and "not open" in out


# ORCH-817: Stop (the current step only) and End (the session) for every session, with a ticket or without.


def _live(proj, tid, monkeypatch, agent="claude"):
    rec = runs.claim(proj, tid, "human:t", agent, "live", pid=os.getpid())
    rec["live"], rec["up"] = {"state": "idle", "since": tickets.now()}, True  # the tool is up
    runs._write(proj, rec)
    sent = []
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: t == tid)
    monkeypatch.setattr(runs_live, "tmux", lambda root, *a, **k: sent.append(a))
    return rec, sent


def test_interrupt_sends_the_tools_keys_once_and_keeps_the_session(proj, monkeypatch):
    tid = tickets.ensure_session(proj, "empty", "human:t")
    rec, sent = _live(proj, tid, monkeypatch)
    assert runs_live.interrupt(proj, tid) is True
    assert sent == [("send-keys", "-t", runs_live.target(tid), "Escape")]  # no kill-session
    assert runs.read(proj, tid)["run"] == rec["run"]  # the claim and the session stay


def test_interrupt_without_a_live_session_does_nothing(proj, monkeypatch):
    tid = tickets.ensure_session(proj, "empty", "human:t")
    monkeypatch.setattr(runs_live, "tmux", lambda *a, **k: pytest.fail("nothing is live"))
    assert runs_live.interrupt(proj, tid) is False
    runs.claim(proj, tid, "human:t", "claude", "live", pid=os.getpid())
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: False)
    assert runs_live.interrupt(proj, tid) is False


def test_interrupt_is_refused_for_a_tool_with_no_stop_key(proj, monkeypatch):
    from orch import adapters

    tid = tickets.ensure_session(proj, "empty", "human:t")
    _live(proj, tid, monkeypatch)
    monkeypatch.setattr(adapters, "load", lambda name, root: {"live": {"interrupt_keys": []}})
    with pytest.raises(Refused, match="End the session"):
        runs_live.interrupt(proj, tid)


def test_session_stop_interrupts_the_helper_and_never_the_terminal(proj, monkeypatch):
    with pytest.raises(Refused, match="no step to stop"):
        sessions.interrupt(proj, "terminal")
    assert sessions.interrupt(proj, "empty")["interrupted"] is False  # never made
    tid = tickets.ensure_session(proj, "empty", "human:t")
    _, sent = _live(proj, tid, monkeypatch)
    helper_on(monkeypatch, lambda root, t: t == tid)
    d = sessions.interrupt(proj, "empty")
    assert d["interrupted"] and d["open"] and d["id"] == tid and len(sent) == 1


def test_cli_session_stop_and_end_and_run_interrupt(proj, run, monkeypatch):
    code, out, err = run("session", "stop", "empty")
    assert code == 2 and "The Empty helper is not open" in (out + err)
    code, out, err = run("session", "stop", "terminal")
    assert code == 2 and "no step to stop" in (out + err)
    run("session", "new", "terminal")
    code, out, _ = run("session", "end", "terminal")
    assert code == 0 and "Ended the Plain terminal." in out and "History" not in out
    tid = tickets.ensure_session(proj, "empty", "human:t")
    _, sent = _live(proj, tid, monkeypatch)
    helper_on(monkeypatch, lambda root, t: t == tid)
    code, out, _ = run("session", "stop", "empty")
    assert code == 0 and "Stopped the current step of the Empty helper" in out and len(sent) == 1
    code, out, _ = run("run", "interrupt", tid)
    assert code == 0 and "Stopped the current step" in out and len(sent) == 2
    monkeypatch.setattr(runs_live, "stop", lambda root, t, hold=False: t == tid)
    code, out, _ = run("session", "end", "empty")
    assert code == 0 and "Ended the Empty helper" in out and "History" not in out  # this tool kept nothing
    t = tickets.load(proj, tid)
    t["sessions"] = [{"id": "s1", "at": "2026-12-28T10:00:00Z"}]
    tickets.save(proj, t)
    code, out, _ = run("session", "end", "empty")
    assert code == 0 and "Ended the Empty helper" in out and "History" in out
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: False)
    code, out, err = run("run", "interrupt", tid)
    assert code == 2 and "Nothing is running right now, so there is nothing to stop." in (out + err)

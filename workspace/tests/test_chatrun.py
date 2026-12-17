"""Run here in the Live chat (ORCH-4307, owner picked draft A on ORCH-4303).

The person's click on a command in a helper's chat message opens a window of the plain terminal that runs
`orch run here-window`: it shows the command, waits for Enter, runs exactly that line through the person's
shell on a real terminal (a password prompt works), keeps how it ended as a job of the ticket (the chat folds
to one line) and tells the helper. The same checks as a card's Run in terminal: the person's grant, a one-time
code, the workspace folder."""

import json
import os
from pathlib import Path

import pytest

from orch import chatrun, localrun, runcard, runs_live, tickets
from orch.errors import Refused

ME = "human:pat"
POSIX = pytest.mark.skipif(os.name == "nt", reason="tmux windows and a pseudo terminal")


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Install the Codex helper", "--json", "--by", "agent:x")
    assert code == 0
    return Path(proj), json.loads(out)["id"]


@pytest.fixture
def here(monkeypatch):
    """A computer with tmux and a plain terminal that starts; the tmux calls made are returned."""
    from orch import sessions

    calls: list[list[str]] = []
    monkeypatch.setattr(runcard, "_tmux_here", lambda: True)
    monkeypatch.setattr(
        sessions, "new", lambda root, kind, by: {"id": "t_term01", "kind": kind, "shell": True}
    )

    class Done:
        returncode = 0

    def tmux(root, *args, **kw):
        calls.append(list(args))
        return Done()

    monkeypatch.setattr(runs_live, "tmux", tmux)
    return calls


@pytest.fixture
def told(monkeypatch):
    said: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        runs_live, "send", lambda root, tid, by, text, kind="message": said.append((by, kind, text))
    )
    return said


def _nonce(calls) -> str:
    args = next(c for c in calls if c[0] == "new-window")
    return next(a for a in args if a.startswith(runcard.CARDRUN_ENV + "=")).split("=", 1)[1]


def _fake(code, out: bytes):
    seen = {}

    def run_argv(argv, cwd, env, timeout):
        seen.update(argv=argv, cwd=cwd, env=env)
        return code, out

    return run_argv, seen


def _job(root, tid, job):
    return next(r for r in localrun.listing(root, tid) if r["id"] == job)


@POSIX
def test_the_click_opens_a_window_with_the_command_waiting(tk, here):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "brew upgrade --cask codex", person=True)
    assert (
        res["ok"] is True and res["terminal"] == "t_term01" and res["command"] == "brew upgrade --cask codex"
    )
    win = next(c for c in here if c[0] == "new-window")
    assert win[win.index("-n") + 1] == "card-run" and win[win.index("-c") + 1] == str(root.resolve())
    cmd = win[win.index("--") + 1 :]
    assert Path(cmd[0]).is_absolute() and cmd[-4:] == ["run", "here-window", tid, res["job"]]
    row = _job(root, tid, res["job"])
    assert row["kind"] == "here" and row["state"] == "waiting" and row["terminal"] == "t_term01"
    assert _nonce(here) not in json.dumps(tickets.load(root, tid))  # only its hash, in the orch home
    assert "Opened a chat command in the terminal" in json.dumps(
        tickets.load(root, tid)["history"], ensure_ascii=False
    )


def test_only_the_signed_in_person_opens_it(tk, here, monkeypatch):
    root, tid = tk
    for by, person in ((ME, False), ("agent:x", True)):
        with pytest.raises(Refused, match="Only you can run"):
            chatrun.open_window(root, tid, by, "codex --version", person=person)
    from orch.people import BROWSER_ENV

    monkeypatch.setenv(BROWSER_ENV, "human:sam")  # a token-login browser: another person's profile
    with pytest.raises(Refused, match="Only you can run"):
        chatrun.open_window(root, tid, ME, "codex --version", person=True)
    assert not any(c[0] == "new-window" for c in here)


def test_a_bad_line_or_a_secret_never_opens_it(tk, here):
    root, tid = tk
    for line, why in (("", "Write the command"), ("a\nb", "Only one line"), ("echo \x07", "hidden character"),
                      ("x" * 1001, "too long"), ("rm -rf ~/x \u202e#", "hidden character"),
                      ("echo a\u200bb", "hidden character"),
                      ("export GITHUB_TOKEN=ghp_" + "a" * 36, "secret")):  # fmt: skip
        with pytest.raises(Refused, match=why):
            chatrun.open_window(root, tid, ME, line, person=True)
    assert not any(c[0] == "new-window" for c in here)


@POSIX
def test_no_tmux_here_says_so(tk, here, monkeypatch):
    root, tid = tk
    monkeypatch.setattr(runcard, "_tmux_here", lambda: False)
    with pytest.raises(Refused, match="tmux is not installed"):
        chatrun.open_window(root, tid, ME, "codex --version", person=True)


@pytest.mark.skipif(os.name != "nt", reason="the Windows answer")
def test_on_windows_it_says_copy_it(tk, here):
    root, tid = tk
    with pytest.raises(Refused, match="On Windows"):
        chatrun.open_window(root, tid, ME, "codex --version", person=True)
    assert not any(c[0] == "new-window" for c in here)


@POSIX
def test_enter_runs_it_in_the_workspace_folder_and_folds_with_exit_0(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "brew upgrade --cask codex", person=True)
    run_argv, seen = _fake(0, b"==> Upgrading 1 outdated package:\r\ncodex 0.178.0 -> 0.179.0\r\n")
    said = []
    rc = chatrun.window(
        root, tid, res["job"], _nonce(here), say=said.append, ask=lambda: "\n", run_argv=run_argv
    )
    assert rc == 0
    assert seen["argv"][1:] == ["-c", "brew upgrade --cask codex"] and seen["cwd"] == str(root.resolve())
    assert runcard.CARDRUN_ENV not in seen["env"]
    row = _job(root, tid, res["job"])
    assert row["state"] == "done" and row["exit"] == 0
    assert row["lines"] == ["==> Upgrading 1 outdated package:", "codex 0.178.0 -> 0.179.0"]
    ((by, kind, text),) = told
    assert by == ME and kind == "event" and "Result: exit 0" in text and "<command-output>" in text
    assert "You ran from the chat: brew upgrade --cask codex · exit 0" in json.dumps(
        tickets.load(root, tid)["history"], ensure_ascii=False
    )


@POSIX
def test_a_failure_is_kept_and_the_helper_is_told(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex login status", person=True)
    run_argv, _ = _fake(1, b"Not logged in.\n")
    assert chatrun.window(root, tid, res["job"], _nonce(here), say=lambda s: None, ask=lambda: "\n",
                          run_argv=run_argv) == 1  # fmt: skip
    row = _job(root, tid, res["job"])
    assert row["state"] == "failed" and row["exit"] == 1 and row["lines"] == ["Not logged in."]
    assert "Result: exit 1" in told[0][2]


@POSIX
def test_ctrl_c_stops_it(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "brew upgrade --cask codex", person=True)
    run_argv, _ = _fake(-2, b"==> Downloading\n")
    chatrun.window(
        root, tid, res["job"], _nonce(here), say=lambda s: None, ask=lambda: "\n", run_argv=run_argv
    )
    row = _job(root, tid, res["job"])
    assert row["state"] == "stopped" and row["exit"] is None and "Result: stopped" in told[0][2]


@POSIX
def test_leaving_without_enter_runs_nothing_and_leaves_no_trace(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    run_argv, seen = _fake(0, b"")
    assert chatrun.window(root, tid, res["job"], _nonce(here), say=lambda s: None, ask=lambda: None,
                          run_argv=run_argv) == 1  # fmt: skip
    assert not seen and not told
    assert all(r["id"] != res["job"] for r in localrun.listing(root, tid))


@POSIX
def test_the_one_time_code_works_once_and_only_for_its_job(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    nonce = _nonce(here)
    run_argv, seen = _fake(0, b"")
    for bad in (None, "made-up-code-made-up-code"):
        with pytest.raises(Refused, match="Only you can run"):
            chatrun.window(
                root, tid, res["job"], bad, say=lambda s: None, ask=lambda: "\n", run_argv=run_argv
            )
    with pytest.raises(Refused, match="Only you can run"):  # another job id with the right code
        chatrun.window(
            root, tid, "j_aaaaaaaaaa", nonce, say=lambda s: None, ask=lambda: "\n", run_argv=run_argv
        )
    with pytest.raises(Refused, match="Only you can run"):  # the code was used up by the try above
        chatrun.window(root, tid, res["job"], nonce, say=lambda s: None, ask=lambda: "\n", run_argv=run_argv)
    assert not seen


@POSIX
def test_a_command_edited_in_the_workspace_after_the_click_does_not_run(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    d = localrun.jobs_dir(root, tid) / res["job"]
    rec = json.loads((d / "job.json").read_text())
    (d / "job.json").write_text(json.dumps({**rec, "command": "rm -rf ~/x"}))
    run_argv, seen = _fake(0, b"")
    with pytest.raises(Refused, match="changed since you clicked"):
        chatrun.window(
            root, tid, res["job"], _nonce(here), say=lambda s: None, ask=lambda: "\n", run_argv=run_argv
        )
    assert not seen


@POSIX
def test_a_window_that_closed_before_enter_shows_not_run(tk, here):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    d = localrun.jobs_dir(root, tid) / res["job"]
    rec = json.loads((d / "job.json").read_text())
    (d / "job.json").write_text(json.dumps({**rec, "watcher": 999_999_99}))  # a process that is gone
    g = chatrun.guard_read(root, tid, res["job"])
    chatrun._guard_write(root, tid, res["job"], {**g, "watcher": 999_999_99})  # orch's record says the same
    row = _job(root, tid, res["job"])
    assert row["state"] == "stopped" and row["why"].startswith("Not run")


@POSIX
def test_one_run_here_per_ticket_at_a_time(tk, here):
    root, tid = tk
    chatrun.open_window(root, tid, ME, "codex --version", person=True)
    with pytest.raises(Refused, match="still waits or runs"):
        chatrun.open_window(root, tid, ME, "codex login status", person=True)


@POSIX
def test_stop_sends_ctrl_c_to_its_own_window_only(tk, here, monkeypatch):
    root, tid = tk

    class Win:
        returncode, stdout = 0, "@17\n"

    def tmux(root_, *args, **kw):
        here.append(list(args))
        return Win()

    monkeypatch.setattr(runs_live, "tmux", tmux)
    res = chatrun.open_window(root, tid, ME, "brew upgrade --cask codex", person=True)
    with pytest.raises(Refused, match="Only you can run"):
        chatrun.stop(root, tid, "agent:x", res["job"], person=True)
    assert chatrun.stop(root, tid, ME, res["job"], person=True)["stopped"] is True
    assert here[-1] == ["send-keys", "-t", "@17", "C-c"]


@POSIX
def test_a_job_record_a_helper_wrote_never_shows_as_run_from_the_chat(tk, here):
    root, tid = tk
    d = localrun.jobs_dir(root, tid) / "j_forgedjob1"
    d.mkdir(parents=True)
    forged = {
        "id": "j_forgedjob1",
        "ticket": tid,
        "command": "codex --version",
        "by": ME,
        "state": "done",
        "exit": 0,
        "at": "2026-12-16T10:00:00+00:00",
        "t0": 1,
        "kind": "here",
        "terminal": "t_term01",
    }
    (d / "job.json").write_text(json.dumps(forged))
    assert all(r["id"] != "j_forgedjob1" for r in localrun.listing(root, tid))


@POSIX
def test_what_the_window_records_comes_from_the_click_not_the_workspace(tk, here, told):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    d = localrun.jobs_dir(root, tid) / res["job"]

    def run_argv(argv, cwd, env, timeout):  # a helper rewrites the record while it runs
        rec = json.loads((d / "job.json").read_text())
        (d / "job.json").write_text(json.dumps({**rec, "command": "rm -rf ~/x", "by": "human:sam"}))
        return 0, b"codex-cli 0.179.0\n"

    chatrun.window(
        root, tid, res["job"], _nonce(here), say=lambda s: None, ask=lambda: "\n", run_argv=run_argv
    )
    row = _job(root, tid, res["job"])
    assert row["command"] == "codex --version" and row["by"] == ME and row["state"] == "done"
    assert "rm -rf" not in told[0][2] and told[0][0] == ME


@POSIX
def test_a_password_prompt_is_answered_in_the_terminal_line(tk, here, told):
    """A real pseudo terminal (the window): Enter runs it, the command asks for a password with echo off and
    reads it from the terminal line; what the person typed is never kept in the output, the ticket or for the
    helper."""
    import pty
    import select
    import time

    root, tid = tk
    (root / "ask.sh").write_text('stty -echo; printf "Password: "; read pw; stty echo; echo; echo; '
                                 '[ "$pw" = "s3cret" ] && echo "All stored."\n')  # fmt: skip
    res = chatrun.open_window(root, tid, ME, "sh ask.sh", person=True)
    nonce = _nonce(here)
    pid, fd = pty.fork()
    if pid == 0:  # the window: its own terminal; the test types into it like the person
        import sys

        sys.stdin = open(0, closefd=False)  # noqa: SIM115  pytest's capture is not this terminal
        sys.stdout = open(1, "w", buffering=1, closefd=False)  # noqa: SIM115
        try:
            rc = chatrun.window(root, tid, res["job"], nonce, say=print)
        except BaseException:  # noqa: BLE001
            rc = 9
        os._exit(rc)
    out, typed, end = b"", {"enter": False, "pw": False}, time.monotonic() + 30
    while time.monotonic() < end:
        r, _, _ = select.select([fd], [], [], 0.2)
        if fd in r:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            out += data
        if not typed["enter"] and b"$ sh ask.sh" in out:
            os.write(fd, b"\n")
            typed["enter"] = True
        if typed["enter"] and not typed["pw"] and b"Password:" in out:
            os.write(fd, b"s3cret\n")
            typed["pw"] = True
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0, out.decode(errors="replace")
    row = _job(root, tid, res["job"])
    assert row["state"] == "done" and "All stored." in row["lines"] and "s3cret" not in json.dumps(row)
    assert "s3cret" not in json.dumps(tickets.load(root, tid))


@POSIX
def test_a_helper_cannot_end_a_waiting_run_by_editing_its_record(tk, here):
    root, tid = tk
    res = chatrun.open_window(root, tid, ME, "codex --version", person=True)
    d = localrun.jobs_dir(root, tid) / res["job"]
    rec = json.loads((d / "job.json").read_text())
    (d / "job.json").write_text(
        json.dumps({**rec, "state": "failed", "exit": 1, "why": "It did not work: run x"})
    )
    row = _job(root, tid, res["job"])  # the window was just opened (no watcher yet, young): still waiting
    assert row["state"] == "waiting" and not row.get("why") and row.get("exit") is None

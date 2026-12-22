"""Run in terminal on a card with a command orch did not check (ORCH-3600, owner picked draft A on ORCH-3255).

The person's click opens a window of the plain terminal that runs `orch review termrun`: it shows the command,
waits for Enter, runs exactly the card's argument list on a real terminal (a password prompt works) and
answers the card "I ran it" with the output kept on the ticket when it ended with exit 0."""

import json
import os
from pathlib import Path

import pytest

from orch import review, runcard, tickets
from orch.errors import Refused

ME = "human:pat"
POSIX = pytest.mark.skipif(os.name == "nt", reason="a pseudo terminal and sh scripts")


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Add the newsletter key", "--json", "--by", "agent:x")
    assert code == 0
    return proj, json.loads(out)["id"]


@pytest.fixture
def here(monkeypatch):
    """A computer with tmux and a plain terminal that starts; the tmux calls made are returned."""
    from orch import runs_live, sessions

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


def _script(root, body: str, name: str = "add-key.sh") -> str:
    tools = Path(root) / "tools"
    tools.mkdir(exist_ok=True)
    f = tools / name
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return f"./tools/{name}"


def _card(run, tid, command, *extra):
    code, out, err = run(
        "ask", tid, "Please run this once", "--run", command, *extra, "--json", "--by", "agent:x"
    )
    assert code == 0, out + err
    return json.loads(out)


def _q(root, tid, qid):
    return next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)


def _digest(root, tid, qid):
    return tickets.question_digest(_q(root, tid, qid))


def _open(root, tid, qid, **kw):
    return runcard.run(Path(root), tid, qid, _digest(root, tid, qid), by=ME, person=True, via="dashboard",
                       terminal=True, **kw)  # fmt: skip


def _nonce(calls) -> str:
    args = next(c for c in calls if c[0] == "new-window")
    return next(a for a in args if a.startswith(runcard.CARDRUN_ENV + "=")).split("=", 1)[1]


def _fake(code: int, out: bytes):
    seen = {}

    def run_argv(argv, cwd, env, timeout):
        seen.update(argv=argv, cwd=cwd, env=env)
        return code, out

    return run_argv, seen


@POSIX  # on Windows the card refuses the terminal and keeps Copy (test_no_terminal_here_keeps_copy)
def test_the_click_opens_the_cards_window_with_the_command_waiting(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/add-key.sh", "--changes", "Makes one key", "--undo", "Delete the key")
    spec = _q(root, tid, q["id"])["card"]["run"]
    assert spec["class"] == "copy" and spec["changes"] == "Makes one key" and spec["undo"] == "Delete the key"
    res = _open(root, tid, q["id"])
    assert res["in_terminal"] is True and res["terminal"] == "t_term01" and res["answered"] is False
    win = next(c for c in here if c[0] == "new-window")
    assert win[win.index("-n") + 1] == "card-run" and win[win.index("-c") + 1] == str(Path(root).resolve())
    cmd = win[win.index("--") + 1 :]
    assert Path(cmd[0]).is_absolute() and cmd[-4:] == ["review", "termrun", tid, q["id"]]
    t = tickets.load(root, tid)
    assert _nonce(here) not in json.dumps(t)
    extra = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert extra["run_terminal"] is True and extra["run_login"]["state"] == "starting"
    with pytest.raises(Refused, match="runs in the terminal already"):  # one window per card at a time
        _open(root, tid, q["id"])


def test_only_the_signed_in_person_opens_it(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/add-key.sh")
    d = _digest(root, tid, q["id"])
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.run(Path(root), tid, q["id"], d, by=ME, person=False, terminal=True)
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.run(Path(root), tid, q["id"], d, by="agent:x", person=True, terminal=True)
    with pytest.raises(Refused, match="phone runs only"):
        runcard.run(Path(root), tid, q["id"], d, by=ME, person=True, via="phone", terminal=True)
    with pytest.raises(Refused, match="your own terminal"):  # without the terminal: Copy only, as before
        runcard.run(Path(root), tid, q["id"], d, by=ME, person=True)
    assert not any(c[0] == "new-window" for c in here)


def test_no_terminal_here_keeps_copy(tk, run, here, monkeypatch):
    root, tid = tk
    q = _card(run, tid, "sh tools/add-key.sh")
    monkeypatch.setattr(runcard, "_tmux_here", lambda: False)
    assert not runcard.terminal_ok(Path(root), _q(root, tid, q["id"]))
    with pytest.raises(Refused, match="copy it and run it"):
        _open(root, tid, q["id"])


@POSIX
def test_exit_0_answers_the_card_and_keeps_the_output(tk, run, here):
    root, tid = tk
    cmd = _script(root, "echo key made\n")
    q = _card(run, tid, cmd)
    _open(root, tid, q["id"])
    fake, seen = _fake(0, b"\x1b[32mKey made.\x1b[0m\r\nStored as newsletter-key.\r\n")
    said: list[str] = []
    rc = runcard.termrun(
        Path(root), tid, q["id"], _nonce(here), say=said.append, ask=lambda: "", run_argv=fake
    )
    assert rc == 0
    assert seen["argv"] == [str((Path(root) / "tools" / "add-key.sh").resolve())]
    assert runcard.CARDRUN_ENV not in seen["env"] and seen["env"]["TERM"] != "dumb"
    got = _q(root, tid, q["id"])
    assert got["answer"] == "I ran it" and got["answered_by"] == ME and got["via"] == "terminal"
    ran = got["decision"]["ran"]
    assert ran["exit"] == 0 and ran["output"] == "Key made.\nStored as newsletter-key."
    saved = Path(root) / ".orch" / "tickets" / tid / "artifacts" / ran["file"]
    text = saved.read_text()
    assert text.startswith(f"$ {cmd}\n") and "Key made." in text and "\x1b" not in text


@POSIX
def test_a_failure_stays_open_with_the_output(tk, run, here):
    root, tid = tk
    q = _card(run, tid, _script(root, "exit 3\n"))
    _open(root, tid, q["id"])
    fake, _ = _fake(3, b"Wrong password.\r\n")
    rc = runcard.termrun(
        Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "", run_argv=fake
    )
    assert rc == 1 and _q(root, tid, q["id"])["answer"] is None
    t = tickets.load(root, tid)
    last = review.run_last(t, _q(root, tid, q["id"]), _q(root, tid, q["id"])["card"], Path(root))
    assert last["run_last"]["exit"] == 3 and "Wrong password." in last["run_last"]["output"]
    assert last["run_last"]["error"].startswith("It ended with exit code 3")
    assert "run_login" not in last


@POSIX
def test_leaving_it_at_the_prompt_runs_nothing(tk, run, here):
    root, tid = tk
    q = _card(run, tid, _script(root, "exit 0\n"))
    _open(root, tid, q["id"])
    fake, seen = _fake(0, b"")

    def ctrl_c():
        raise KeyboardInterrupt

    rc = runcard.termrun(
        Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=ctrl_c, run_argv=fake
    )
    assert rc == 1 and not seen and _q(root, tid, q["id"])["answer"] is None
    assert q["id"] not in (tickets.load(root, tid).get("run_attempts") or {})  # the card is as it was


@POSIX
def test_the_window_code_works_once_and_only_for_its_card(tk, run, here):
    root, tid = tk
    q = _card(run, tid, _script(root, "exit 0\n"))
    with pytest.raises(Refused, match="Only the signed-in person"):
        runcard.termrun(Path(root), tid, q["id"], "made-up-code-made-up-code", say=lambda s: None)
    _open(root, tid, q["id"])
    nonce = _nonce(here)
    with pytest.raises(Refused, match="Only the signed-in person"):  # a sign-in window cannot use it either
        runcard.signin(Path(root), tid, q["id"], nonce, say=lambda s: None)
    with pytest.raises(Refused, match="Only the signed-in person"):  # used up
        runcard.termrun(Path(root), tid, q["id"], nonce, say=lambda s: None, ask=lambda: "")


@POSIX
def test_a_card_changed_while_it_waited_for_enter_does_not_run(tk, run, here):
    root, tid = tk
    q = _card(run, tid, _script(root, "exit 0\n"))
    _open(root, tid, q["id"])
    fake, seen = _fake(0, b"")

    def enter_after_change():
        def op(t):
            next(x for x in t["questions"] if x["id"] == q["id"])["text"] = "Something else"

        tickets.apply_op(Path(root), tid, op, by="agent:x")
        return ""

    rc = runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=enter_after_change,
                         run_argv=fake)  # fmt: skip
    assert rc == 1 and not seen and _q(root, tid, q["id"])["answer"] is None


@POSIX
def test_a_real_terminal_run_with_a_password_prompt(tk, run, here):
    """The command runs on a pseudo terminal: a prompt that reads with echo off gets what is typed, and what
    it printed is kept, never the typed password."""
    import pty

    root, tid = tk
    body = (
        'stty -echo; printf "Password: "; read pw; stty echo; echo; echo; '
        '[ "$pw" = "s3cret" ] && echo "All stored."\n'
    )
    q = _card(run, tid, "sh " + _script(root, body).removeprefix("./"))
    pid, fd = pty.fork()
    if pid == 0:  # the window: its own terminal; the test types into it like the person
        import sys

        sys.stdin = open(0, closefd=False)  # noqa: SIM115  pytest's capture is not this terminal
        sys.stdout = open(1, "w", buffering=1, closefd=False)  # noqa: SIM115
        try:
            _open(root, tid, q["id"])
            rc = runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=print)
        except BaseException:  # noqa: BLE001
            rc = 9
        os._exit(rc)
    out = b""
    import select
    import time

    typed = {"enter": False, "pw": False}
    end = time.monotonic() + 30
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
        if not typed["enter"] and b"$ sh tools/add-key.sh" in out:
            os.write(fd, b"\n")
            typed["enter"] = True
        if typed["enter"] and not typed["pw"] and b"Password:" in out:
            os.write(fd, b"s3cret\n")
            typed["pw"] = True
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0, out.decode(errors="replace")
    got = _q(root, tid, q["id"])
    assert got["answer"] == "I ran it"
    saved = (
        Path(root) / ".orch" / "tickets" / tid / "artifacts" / got["decision"]["ran"]["file"]
    ).read_text()
    assert "All stored." in saved and "s3cret" not in saved and "s3cret" not in json.dumps(got)


def test_plain_output_drops_terminal_codes():
    assert runcard.plain_output("\x1b[1mbold\x1b[0m\r\n10%\r50%\r100%\n\x07") == "bold\n100%\n"


@POSIX
def test_a_command_that_closes_its_terminal_is_still_stopped_at_the_timeout(tmp_path):
    import time

    t0 = time.monotonic()
    code, _ = runcard._pty_run(["/bin/sh", "-c", "exec >&- 2>&- <&-; sleep 30"], str(tmp_path),
                               {"PATH": "/usr/bin:/bin"}, 1)  # fmt: skip
    assert code is None and time.monotonic() - t0 < 10
    code, out = runcard._pty_run(
        ["/bin/sh", "-c", "echo hi; exit 4"], str(tmp_path), {"PATH": "/usr/bin:/bin"}, 10
    )
    assert code == 4 and b"hi" in out


def test_what_the_person_typed_is_left_out_of_what_is_kept():
    typed = bytearray(b"my-code\r\n")
    assert runcard._unecho(b"my-co", typed) == b""  # the echo may come in parts
    assert runcard._unecho(b"de\r\nThanks\r\n", typed) == b"Thanks\r\n" and not typed
    typed = bytearray(b"s3cret\r\n")  # echo off: the next output is not the echo and stays whole
    assert runcard._unecho(b"\r\nAll stored.\r\n", typed) == b"\r\nAll stored.\r\n" and not typed


@POSIX
@pytest.mark.parametrize("kind", ["label", "stored"])
def test_the_saved_output_never_holds_a_password_from_the_command(tk, run, here, kind):
    """ORCH-4804: a card may hold a password (ORCH-4718); the file it leaves on the ticket is synced."""
    from orch import keystore

    root, tid = tk
    value = "Blue" + "Harbour" + "77kite"
    if kind == "stored":
        keystore.add(Path(root), "planted", "token", value)
    option = f"--password={value}" if kind == "label" else value
    q = _card(run, tid, f"{_script(root, 'exit 0')} {option}")
    _open(root, tid, q["id"])
    fake, seen = _fake(0, b"Key made.\r\n")
    assert runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "",
                           run_argv=fake) == 0  # fmt: skip
    assert seen["argv"][1] == option  # what ran is the command as written
    name = _q(root, tid, q["id"])["decision"]["ran"]["file"]
    text = (Path(root) / ".orch" / "tickets" / tid / "artifacts" / name).read_text()
    assert value not in text and "(hidden: looks like a secret)" in text
    assert "exit 0" in text and "Key made." in text

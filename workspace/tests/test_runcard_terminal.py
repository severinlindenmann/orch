"""Run in terminal on a card with a command orch did not check (ORCH-3600, owner picked draft A on ORCH-3255).

The person's click opens a window of the plain terminal that runs `orch review termrun`: it shows the command,
waits for Enter, runs exactly the card's argument list on a real terminal (a password prompt works) and
answers the card "I ran it" with the output kept on the ticket when it ended with exit 0."""

import json
import os
import shutil
import sys
import time
import venv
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
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: True)

    class Done:
        returncode, stdout = 0, ""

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
    args = next(c for c in calls if c[0] == "new-session")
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
    assert (
        res["in_terminal"] is True
        and tickets.load(root, res["terminal"])["bound_to"] == tid
        and res["answered"] is False
    )
    win = next(c for c in here if c[0] == "new-session")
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
    assert not any(c[0] == "new-session" for c in here)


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
def test_exit_0_tells_the_sub_tickets_helper_that_asked(tk, run, here, monkeypatch):
    """ORCH-5659: the helper of a sub-ticket asked the card on its parent; the answer goes to that helper."""
    from orch import runs_live

    root, tid = tk
    code, out, err = run("ticket", "new", "Upload the build", "--parent", tid, "--json", "--by", ME)
    assert code == 0, out + err
    sub = json.loads(out)["id"]
    monkeypatch.setenv("ORCH_RUN", "r_sub12345")
    monkeypatch.setenv("ORCH_TICKET", sub)
    q = _card(run, tid, _script(root, "echo key made\n"))
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.delenv("ORCH_TICKET")
    assert q["from_ticket"] == sub
    passed = []
    monkeypatch.setattr(
        runs_live,
        "pass_answer",
        lambda root, tid, entry, by, **k: passed.append((runs_live.answer_target(root, tid, entry), entry)),
    )
    _open(root, tid, q["id"])
    fake, _ = _fake(0, b"Key made.\r\n")
    rc = runcard.termrun(
        Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "", run_argv=fake
    )
    assert rc == 0
    assert [(to, e["id"], e["answer"]) for to, e in passed] == [(sub, q["id"], "I ran it")]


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
    card = _q(root, tid, q["id"])["card"]
    last = review.run_last(tickets.load(root, tid), _q(root, tid, q["id"]), card, Path(root))
    assert last["run_left"]["at"] and "run_last" not in last and "run_login" not in last  # it says so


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


# ------------------------------------------------------------------ any orch command (ORCH-4903)

FIX = "orch review security 5670 fixed-by 5728"


def _finding(root, tid):
    """Pull request 5670 has a security finding still open; its review ran on ticket `tid`."""
    from orch import runs, secreview

    sha = "a2b2c2d" + "0" * 33
    d = runs.run_dir(Path(root))
    d.mkdir(parents=True, exist_ok=True)
    state = {"security": {"prs": {"5670": {"sha": sha, "tid": tid, "key": "SEC-1"}}}}
    (d / "release-keeper.json").write_text(json.dumps(state))
    secreview.verdict(Path(root), 5670, "problems", "shared folders", "human:owner", sha[:7])


def test_a_person_only_orch_command_makes_a_run_card(tk, run, here):
    root, tid = tk
    q = _card(run, tid, FIX, "--changes", "Notes that 5728 fixes the finding of 5670")
    spec = _q(root, tid, q["id"])["card"]["run"]
    assert spec["class"] == "copy" and spec["exe"] is None and "op" not in spec
    assert spec["changes"] == "Notes that 5728 fixes the finding of 5670"
    assert not runcard.phone_ok(_q(root, tid, q["id"]))  # the phone never runs it


def test_an_orch_command_never_runs_by_a_click_alone(tk, run, here, monkeypatch):
    from orch import localrun, runonce

    root, tid = tk
    q = _card(run, tid, FIX)
    d = _digest(root, tid, q["id"])
    monkeypatch.setattr(localrun, "_start", lambda *a, **k: pytest.fail("it ran"))
    with pytest.raises(Refused, match="use Run in terminal"):
        runonce.once(Path(root), tid, q["id"], d, by=ME, person=True, via="dashboard", confirmed=True)
    # a job record written by hand is refused by the watcher too
    rec = {"kind": "once", "by": ME, "ticket": tid, "argv": FIX.split(), "card": {"q": q["id"], "digest": d}}
    with pytest.raises(Refused, match="use Run in terminal"):
        runonce.verify(Path(root), rec)
    with pytest.raises(Refused, match="your own terminal"):  # Run it now is not for it
        runcard.run(Path(root), tid, q["id"], d, by=ME, person=True, via="dashboard", confirmed=True)
    with pytest.raises(Refused, match="Only the signed-in person"):  # nor is a helper's call
        runcard.run(Path(root), tid, q["id"], d, by="agent:x", person=True, terminal=True)


@POSIX
def test_the_person_runs_the_real_command_from_the_card(tk, run, here, monkeypatch):
    """The owner's own case (ORCH-4683): his terminal carried a helper's variables, so orch took him for a
    helper. The card's window runs this orch without them; the helper's own shell stays refused."""
    from orch import secreview

    root, tid = tk
    _finding(root, tid)
    q = _card(run, tid, FIX)
    _open(root, tid, q["id"])
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_RUN", "r_somebody")
    code, out, err = run(*FIX.split()[1:])  # the helper's shell
    assert code == 2 and "Only the security review helper" in out + err and "--run" in out + err
    assert "fixed_by" not in secreview.read_verdicts(Path(root))["5670"]
    rc = runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "")
    last = (tickets.load(root, tid).get("run_attempts") or {}).get(q["id"])
    assert rc == 0, last
    assert secreview.read_verdicts(Path(root))["5670"]["fixed_by"] == 5728
    got = _q(root, tid, q["id"])
    assert got["answer"] == "I ran it" and got["answered_by"] == ME
    saved = Path(root) / ".orch" / "tickets" / tid / "artifacts" / got["decision"]["ran"]["file"]
    assert saved.read_text().startswith(f"$ {FIX}\n") and "5728" in got["decision"]["ran"]["output"]


@POSIX
def test_an_orch_command_that_fails_leaves_the_card_open(tk, run, here):
    root, tid = tk
    q = _card(run, tid, FIX)  # no security review of 5670 here: the real command refuses
    _open(root, tid, q["id"])
    rc = runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "")
    assert rc == 1 and _q(root, tid, q["id"])["answer"] is None
    assert tickets.load(root, tid)["run_attempts"][q["id"]]["exit"] == 2


def test_it_is_always_this_orch(tk, run, here):
    root, tid = tk
    spec = runcard.parse(Path(root), FIX)
    assert runcard.cardrun_argv(spec, runcard.cardrun_exe(spec)) == [*runcard._orch_argv(), *FIX.split()[1:]]


def test_a_sign_in_link_is_never_kept(tk):
    root, _ = tk
    token = "TJsGXEzm4-dKtTzPIfQFmw189PuyrTgZ"
    for line in (f"Setup part: #setup={token}", f"launch dashboard: http://127.0.0.1:8790/#launch={token}",
                 json.dumps({"fragment": f"#setup={token}"})):  # fmt: skip
        assert runcard.masked(Path(root), f"before\n{line}\nafter") == (
            "before\n(hidden: looks like a secret)\nafter"
        )


@POSIX
def test_a_tools_own_python_finds_its_packages(tk, run, here):
    """ORCH-6976: a virtual environment's python is a shortcut; started by the program it points to, it
    loses the environment's packages."""
    root, tid = tk
    env = Path(root) / "tools" / "env"
    venv.create(env, symlinks=True, with_pip=False)
    site = next(env.glob("lib/python*/site-packages"))
    (site / "only_here.py").write_text("print('found the package')\n")
    q = _card(run, tid, "./tools/env/bin/python -m only_here")
    _open(root, tid, q["id"])
    rc = runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "")
    got = _q(root, tid, q["id"])
    assert rc == 0, tickets.load(root, tid)["run_attempts"][q["id"]]
    assert "found the package" in got["decision"]["ran"]["output"]


@POSIX
def test_a_shortcut_pointed_elsewhere_after_the_click_does_not_run(tk, run, here):
    root, tid = tk
    _script(root, "exit 0\n", "one.sh")
    _script(root, "exit 0\n", "two.sh")
    link = Path(root) / "tools" / "go"
    link.symlink_to("one.sh")
    q = _card(run, tid, "./tools/go")
    _open(root, tid, q["id"])
    link.unlink()
    link.symlink_to("two.sh")
    run_argv, seen = _fake(0, b"")
    with pytest.raises(Refused, match="program changed"):
        runcard.termrun(
            Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "", run_argv=run_argv
        )
    assert not seen and _q(root, tid, q["id"])["answer"] is None


# ------------------------------------------------------------------ a terminal of its own (ORCH-7015)


def _last(root, tid, qid):
    return review.run_last(
        tickets.load(root, tid), _q(root, tid, qid), _q(root, tid, qid)["card"], Path(root)
    )


@POSIX
def test_two_cards_get_two_terminals_and_never_the_persons_own(tk, run, here):
    from orch import sessions

    root, tid = tk
    a, b = _card(run, tid, "sh tools/a.sh"), _card(run, tid, "sh tools/b.sh")
    one, two = _open(root, tid, a["id"])["terminal"], _open(root, tid, b["id"])["terminal"]
    assert one != two
    assert {tickets.load(root, x)["number"] for x in (one, two)} == {2, 3}  # 1 is the person's own
    assert not any(c[0] == "new-window" for c in here)
    row = next(s for s in sessions.listing(Path(root)) if s["id"] == one)
    assert row["title"] == "Command" and row["command"] is True and row["bound"]["id"] == tid


@POSIX
def test_the_terminal_is_free_again_when_its_command_ended(tk, run, here):
    root, tid = tk
    q = _card(run, tid, _script(root, "exit 0\n"))
    term = _open(root, tid, q["id"])["terminal"]
    fake, _ = _fake(1, b"no\n")
    runcard.termrun(Path(root), tid, q["id"], _nonce(here), say=lambda s: None, ask=lambda: "", run_argv=fake)
    assert tickets.load(root, term)["closed_at"] and "bound_to" not in tickets.load(root, term)
    assert _open(root, tid, q["id"])["terminal"] == term  # Run again: a fresh one with the same number


@POSIX
@pytest.mark.parametrize(("state", "key"), [("running", "run_last"), ("waiting", "run_left")])
def test_a_terminal_that_is_gone_does_not_stay_running(tk, run, here, monkeypatch, state, key):
    from orch import sessions

    root, tid = tk
    q = _card(run, tid, "sh tools/a.sh")
    _open(root, tid, q["id"])

    def op(t):
        t["run_attempts"][q["id"]].update(state=state, started=t["run_attempts"][q["id"]]["at"])

    tickets.apply_op(Path(root), tid, op, by=ME)
    assert _last(root, tid, q["id"])["run_login"]["state"] == state
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: False)  # closed, or the computer restarted
    got = _last(root, tid, q["id"])
    assert key in got and "run_login" not in got
    if state == "running":
        assert got["run_last"]["why"] == "interrupted" and "unknown" in got["run_last"]["error"]
    monkeypatch.setattr(sessions, "shell_on", lambda root, tid: True)


@POSIX
def test_the_prompt_closes_when_the_card_is_answered_elsewhere(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/a.sh")
    assert runcard._still_open(Path(root), tid, q["id"])
    review.decide(Path(root), tid, q["id"], "no", by=ME, via="dashboard", digest=_digest(root, tid, q["id"]),
                  person=True)  # fmt: skip
    assert not runcard._still_open(Path(root), tid, q["id"])


def test_the_person_says_it_worked_and_it_is_marked_as_their_word(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/a.sh")
    d = _digest(root, tid, q["id"])
    for who, person in ((ME, False), ("agent:x", True)):
        with pytest.raises(Refused, match="Only the signed-in person"):
            runcard.said(Path(root), tid, q["id"], d, by=who, person=person, worked=True)
    with pytest.raises(Refused):
        runcard.said(Path(root), tid, q["id"], "0" * 64, by=ME, person=True, worked=True)
    assert _q(root, tid, q["id"])["answer"] is None
    assert runcard.said(Path(root), tid, q["id"], d, by=ME, person=True, worked=True)["answered"] is True
    got = _q(root, tid, q["id"])
    assert got["answer"] == "I ran it" and got["decision"]["ran"]["said"] is True
    assert got["decision"]["ran"]["exit"] is None and "did not see" in got["decision"]["words"]["text"]


def test_the_person_says_it_did_not_work_and_the_helper_hears_it(tk, run, here, monkeypatch):
    from orch import runs_live

    root, tid = tk
    told = []
    monkeypatch.setattr(runs_live, "send", lambda root, tid, by, text, kind="message": told.append(text))
    q = _card(run, tid, "sh tools/a.sh")
    runcard.said(Path(root), tid, q["id"], _digest(root, tid, q["id"]), by=ME, person=True, worked=False)
    assert _q(root, tid, q["id"])["answer"] is None and "did not work" in told[0]
    assert _last(root, tid, q["id"])["run_last"]["why"] == "said"


@POSIX
def test_nobody_answers_a_card_while_its_command_runs(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/a.sh")
    _open(root, tid, q["id"])
    tickets.apply_op(Path(root), tid, lambda t: t["run_attempts"][q["id"]].update(
        state="running", started=t["run_attempts"][q["id"]]["at"]), by=ME)  # fmt: skip
    d = _digest(root, tid, q["id"])
    with pytest.raises(Refused, match="running now"):
        review.decide(Path(root), tid, q["id"], "no", by=ME, via="dashboard", digest=d, person=True)
    with pytest.raises(Refused, match="Stop it first"):
        runcard.said(Path(root), tid, q["id"], d, by=ME, person=True, worked=True)


@POSIX
@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_in_a_real_tmux_enter_runs_only_its_own_card_and_stop_ends_it(tk, run, child_trust, monkeypatch):
    """Two cards open at once: Enter in the first one's terminal runs the first one's command. The second
    ignores Ctrl+C; Stop ends it anyway and the card says so."""
    from orch import runs_live, sessions

    root, tid = tk
    root = Path(root)
    env = [f"{k}={os.environ[k]}" for k in ("PYTHONPATH", "ORCH_TEST_CHILD_TRUST")]
    monkeypatch.setattr(
        runcard, "_orch_argv", lambda: ["/usr/bin/env", *env, sys.executable, "-P", "-m", "orch"]
    )
    a = _card(run, tid, _script(root, "echo first > first.txt\nexit 4\n", "a.sh"))
    b = _card(
        run, tid, _script(root, "trap '' INT\necho on > second.txt\nwhile :; do sleep 0.2; done\n", "b.sh")
    )
    terms = []

    def until(what, secs=10):
        end = time.monotonic() + secs
        while not what():
            assert time.monotonic() < end, [runs_live.tmux(
                root, "capture-pane", "-p", "-t", runs_live.target(x)).stdout for x in terms]  # fmt: skip
            time.sleep(0.1)

    def state(q):
        return (_last(root, tid, q["id"]).get("run_login") or {}).get("state")

    try:
        terms += [_open(root, tid, q["id"])["terminal"] for q in (a, b)]
        until(lambda: state(a) == state(b) == "waiting")
        time.sleep(0.5)
        runs_live.tmux(root, "send-keys", "-t", runs_live.target(terms[0]), "Enter")
        until(lambda: "run_last" in _last(root, tid, a["id"]))
        assert _last(root, tid, a["id"])["run_last"]["exit"] == 4
        assert (root / "first.txt").exists() and not (root / "second.txt").exists()
        assert state(b) == "waiting"
        until(lambda: not sessions.shell_on(root, terms[0]))  # its terminal closed with it
        runs_live.tmux(root, "send-keys", "-t", runs_live.target(terms[1]), "Enter")
        until(lambda: (root / "second.txt").exists())
        runcard.stop_run(root, tid, b["id"], by=ME, person=True, wait=0.5)
        until(lambda: state(b) is None)
        until(lambda: _last(root, tid, b["id"]).get("run_last", {}).get("why") == "stopped")
        assert not sessions.shell_on(root, terms[1])
    finally:
        for x in terms:
            sessions.end_command(root, x, tickets.load(root, x).get("command_use"), kill=True)


@POSIX
def test_a_terminal_that_is_gone_does_not_hide_how_the_command_ended(monkeypatch, tmp_path):
    """Stop closes the terminal under the runner. Linux then refuses to reset or write to it; that error took
    the place of the real end and the card never said it was stopped (ORCH-7015)."""
    import termios
    import tty

    def gone(*_):
        raise termios.error(5, "Input/output error")

    write = os.write

    def no_screen(fd, data):
        if fd == 1:
            raise OSError(5, "Input/output error")
        return write(fd, data)

    monkeypatch.setattr(os, "isatty", lambda fd: True)
    monkeypatch.setattr(termios, "tcgetattr", lambda fd: [])
    monkeypatch.setattr(tty, "setraw", lambda fd: None)
    monkeypatch.setattr(termios, "tcsetattr", gone)
    monkeypatch.setattr(os, "write", no_screen)
    argv = ["/bin/sh", "-c", "echo hello; exit 3"]
    code, out = runcard._pty_run(argv, str(tmp_path), dict(os.environ), 20)
    assert code == 3 and b"hello" in out


@POSIX
def test_a_number_used_again_is_never_closed_by_the_command_before(tk, run, here):
    """The runner of a stopped command ends late: the next card may have its number by then."""
    from orch import sessions

    root, tid = tk
    a, b = _card(run, tid, "sh tools/a.sh"), _card(run, tid, "sh tools/b.sh")
    term = _open(root, tid, a["id"])["terminal"]
    old = tickets.load(root, term)["command_use"]
    sessions.end_command(Path(root), term, old)  # Stop
    assert _open(root, tid, b["id"])["terminal"] == term
    assert sessions.end_command(Path(root), term, old) is False  # the late end of the first one
    now = tickets.load(root, term)
    assert not now.get("closed_at") and now["bound_to"] == tid
    got = _last(root, tid, a["id"])  # the first card never follows the second one's terminal
    assert got.get("run_login", {}).get("state") in (None, "starting")
    tickets.apply_op(
        Path(root), tid, lambda t: t["run_attempts"][a["id"]].update(
            state="waiting", started=t["run_attempts"][a["id"]]["at"]), by=ME)  # fmt: skip
    assert "run_left" in _last(root, tid, a["id"])
    assert runcard.stop_run(Path(root), tid, a["id"], by=ME, person=True) == {"ok": True, "stopped": False}


@POSIX
def test_stop_before_its_runner_is_up_leaves_the_card_ready(tk, run, here):
    root, tid = tk
    q = _card(run, tid, "sh tools/a.sh")
    term = _open(root, tid, q["id"])["terminal"]
    assert runcard.stop_run(Path(root), tid, q["id"], by=ME, person=True, wait=0)["stopped"] is True
    assert "run_left" in _last(root, tid, q["id"]) and tickets.load(root, term)["closed_at"]
    for who, person in ((ME, False), ("agent:x", True)):
        with pytest.raises(Refused, match="Only the signed-in person"):
            runcard.stop_run(Path(root), tid, q["id"], by=who, person=person)

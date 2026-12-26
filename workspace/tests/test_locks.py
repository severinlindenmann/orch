"""ORCH-4723: helpers take turns on a shared thing, and a lock never stays stuck."""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from orch import locks, publish, refusals, tickets
from orch.errors import Refused

SRC = str(Path(locks.__file__).resolve().parents[1])


@pytest.fixture
def ws(proj, run, monkeypatch):
    assert run("init", "--yes")[0] == 0
    monkeypatch.setattr(locks, "POLL", 0.02)
    monkeypatch.setattr(locks, "session_pid", lambda: None)
    monkeypatch.setattr(locks, "is_helper", lambda: True)
    return proj


@pytest.fixture
def two(ws, run):
    titles = ("Read the mail", "Sort the mail")
    return [json.loads(run("ticket", "new", t, "--json")[1])["id"] for t in titles]


def _edit(ws, name, **fields):
    p = locks._path(ws)
    data = json.loads(p.read_text())
    data[name] |= fields
    p.write_text(json.dumps(data))


def _names(ws):
    return [r["name"] for r in locks.rows(ws)]


def test_the_second_ticket_is_told_who_has_it_and_gets_it_after_free(ws, two, run):
    a, b = two
    code, out, _ = run("lock", "take", "browser:gmail", "--ticket", a)
    assert code == 0 and "browser:gmail is yours until" in out and "orch lock free browser:gmail" in out
    code, _, err = run("lock", "take", "browser:gmail", "--ticket", b, "--wait", "0s")
    assert code == 2 and tickets.load(ws, a)["key"] in err and "at the latest" in err
    assert run("lock", "take", "mailbox:info", "--ticket", b)[0] == 0  # another thing is free
    code, out, _ = run("lock", "list")
    assert "browser:gmail" in out and "mailbox:info" in out
    assert run("lock", "free", "browser:gmail", "--ticket", b)[0] == 2  # a helper: only its own
    assert run("lock", "free", "browser:gmail", "--ticket", a)[0] == 0
    assert run("lock", "take", "browser:gmail", "--ticket", b, "--wait", "0s")[0] == 0


def test_a_waiting_ticket_gets_its_turn(ws, two):
    a, b = two
    locks.take(ws, "browser:gmail", a, "agent:x", hold=0.3)
    said = []
    t = time.monotonic()
    got = locks.take(ws, "browser:gmail", b, "agent:x", wait=10, say=said.append)
    assert got["ticket"] == b and time.monotonic() - t < 5
    assert len(said) == 1 and "Waiting for it" in said[0]


def test_one_spelling_and_taking_again_keeps_it_longer(ws, two):
    first = locks.take(ws, "Browser: Gmail ", two[0], "agent:x", hold=60)
    again = locks.take(ws, "browser:gmail", two[0], "agent:x", hold=600)
    assert first["name"] == again["name"] == "browser:gmail"
    assert again["since"] == first["since"] and again["until"] > first["until"] + 500


@pytest.mark.parametrize("bad", ["", "  ", "x" * 81, "a\x00b"])
def test_a_bad_name_is_refused(bad):
    with pytest.raises(Refused):
        locks.clean_name(bad)


@pytest.mark.parametrize("args", [("--for", "3h"), ("--wait", "2h"), ("--for", "0m"), ("--for", "soon")])
def test_too_long_or_odd_times_are_refused(ws, two, run, args):
    assert run("lock", "take", "browser:gmail", "--ticket", two[0], *args)[0] == 2
    assert _names(ws) == []


def test_a_helper_names_its_ticket(ws, two, run, monkeypatch):
    code, _, err = run("lock", "take", "browser:gmail")
    assert code == 2 and "--ticket" in err
    monkeypatch.setenv("ORCH_TICKET", two[0])
    assert run("lock", "take", "browser:gmail")[0] == 0
    assert locks.rows(ws)[0]["ticket"] == two[0]


# ---------------------------------------------------------------- a lock never stays stuck


def test_it_ends_when_its_time_is_up(ws, two):
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    _edit(ws, "browser:gmail", until=time.time() - 1)
    assert _names(ws) == []


def test_a_time_far_away_does_not_hold_it_for_ever(ws, two):  # the clock was set back, or a hand edit
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    _edit(ws, "browser:gmail", until=time.time() + 10 * 86400)
    assert _names(ws) == []


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_it_ends_with_its_ticket(ws, two, status):
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    p = next((ws / ".orch" / "tickets").glob(f"{two[0]}*.json"))
    p.write_text(json.dumps(json.loads(p.read_text()) | {"status": status}))
    assert _names(ws) == []
    locks.take(ws, "browser:gmail", two[0], "agent:x")  # taken on a finished ticket: its time counts
    assert _names(ws) == ["browser:gmail"]


def test_it_ends_when_its_ticket_is_gone(ws, two):
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    _edit(ws, "browser:gmail", ticket="t_zzzzzz")
    assert _names(ws) == []


def test_it_ends_with_the_session_that_took_it(ws, two, monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        monkeypatch.setattr(locks, "session_pid", lambda: child.pid)
        locks.take(ws, "browser:gmail", two[0], "agent:x")
        assert _names(ws) == ["browser:gmail"]
    finally:
        child.stdin.close()
        child.wait(20)
    assert _names(ws) == []


def test_a_broken_file_holds_nobody_up(ws, two, capsys):
    locks._path(ws).parent.mkdir(parents=True, exist_ok=True)
    locks._path(ws).write_text("{ not json")
    assert locks.take(ws, "browser:gmail", two[0], "agent:x", wait=0)["ticket"] == two[0]
    assert "locks.json could not be read" in capsys.readouterr().err
    assert _names(ws) == ["browser:gmail"]


def test_a_person_may_free_any_lock(ws, two, run, monkeypatch):
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    monkeypatch.setattr(locks, "is_helper", lambda: False)
    assert run("lock", "free", "browser:gmail")[0] == 0
    assert _names(ws) == []


def test_many_at_once_only_one_gets_it(ws, two):
    """Six processes ask for the same thing at the same moment: exactly one has it."""
    code = (
        "import sys; from pathlib import Path; from orch import locks; from orch.errors import Refused\n"
        "locks.session_pid = lambda: None\n"
        "sys.stdin.readline()\n"
        "root, by = Path(sys.argv[1]), 'agent:' + sys.argv[2]\n"
        "try: locks.take(root, 'browser:gmail', None, by, wait=0); print('mine')\n"
        "except Refused as e: print('taken')\n"
    )
    env = {**os.environ, "PYTHONPATH": SRC}
    ps = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(ws), str(i)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )
        for i in range(6)
    ]
    for p in ps:
        p.stdin.write("go\n")
        p.stdin.flush()
    out = [p.communicate(timeout=60)[0].strip() for p in ps]
    assert sorted(out) == ["mine"] + ["taken"] * 5


# ---------------------------------------------------------------- app deploys


@pytest.fixture
def app(ws, monkeypatch):
    d = ws / "shop"
    d.mkdir()
    (d / "app.toml").write_text('name = "shop"\nstack = "static"\nauth = false\n')
    (d / "index.html").write_text("<h1>hi</h1>")
    seen = []

    def api(root, method, path, body=None, **kw):
        seen.append([n for n in _names(ws) if n != publish.APPS_TURN])
        return {"name": "shop", "url": "https://h/a/shop", "status": "running", "expires_at": None}

    monkeypatch.setattr(publish, "_api", api)
    monkeypatch.setattr(locks, "WAIT", 0.1)
    return lambda: (publish.deploy(ws, d, None, False, None, None, False), seen)[1]


def test_a_deploy_takes_its_turn_and_gives_it_back(ws, two, app, monkeypatch):
    monkeypatch.setenv("ORCH_TICKET", two[0])
    assert app() == [["deploy:shop"]]
    assert _names(ws) == []


def test_a_deploy_waits_for_the_helper_that_edits_the_app(ws, two, app, monkeypatch):
    locks.take(ws, "deploy:shop", two[0], "agent:x")
    monkeypatch.setenv("ORCH_TICKET", two[1])
    with pytest.raises(Refused, match="deploy:shop"):
        app()
    monkeypatch.setenv("ORCH_TICKET", two[0])  # the helper that holds it deploys, and keeps it after
    assert app() == [["deploy:shop"]]
    assert _names(ws) == ["deploy:shop"]


def test_a_failed_deploy_gives_its_turn_back(ws, two, app, monkeypatch):
    def broken(*a, **k):
        raise Refused("no connection")

    monkeypatch.setattr(publish, "_api", broken)
    monkeypatch.setenv("ORCH_TICKET", two[0])
    with pytest.raises(Refused, match="no connection"):
        app()
    assert _names(ws) == []


def test_a_person_deploys_whoever_holds_it(ws, two, app, monkeypatch):
    locks.take(ws, "deploy:shop", two[0], "agent:x")
    monkeypatch.setattr(locks, "is_helper", lambda: False)
    app()
    assert locks.rows(ws)[0]["ticket"] == two[0]


def test_a_lock_file_that_cannot_be_written_never_stops_a_deploy(ws, two, app, monkeypatch, capsys):
    def no(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(locks.statefile, "write_json", no)
    monkeypatch.setenv("ORCH_TICKET", two[0])
    assert len(app()) == 1
    assert "going on without the lock" in capsys.readouterr().err


def test_a_lock_file_in_use_never_stops_a_deploy(ws, two, app, monkeypatch, capsys):
    import contextlib

    monkeypatch.setattr(locks.procs, "file_lock", lambda *a, **k: contextlib.nullcontext(False))
    monkeypatch.setattr(publish, "_api", lambda *a, **k: {"name": "shop", "url": "https://h/a/shop"})
    monkeypatch.setenv("ORCH_TICKET", two[0])
    app()
    assert "going on without the lock" in capsys.readouterr().err


def test_a_second_deploy_of_the_same_ticket_waits(ws, two, app, monkeypatch):
    monkeypatch.setenv("ORCH_TICKET", two[0])
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        with locks.during(ws, "deploy:shop"):
            _edit(ws, "deploy:shop", pid=child.pid, pid_started=locks.procs.pid_started(child.pid))
            with pytest.raises(Refused, match="deploy:shop"):
                app()
    finally:
        child.stdin.close()
        child.wait(20)
    assert app() == [["deploy:shop"]]  # that deploy ended without giving it back: free


def test_a_deploy_leaves_the_helpers_own_lock_as_it_was(ws, two, app, monkeypatch):
    before = locks.take(ws, "deploy:shop", two[0], "agent:x", hold=60)
    monkeypatch.setenv("ORCH_TICKET", two[0])
    app()
    assert locks.rows(ws)[0]["until"] == before["until"]


def test_a_person_gets_the_answer_at_once(ws, two, run, monkeypatch):
    locks.take(ws, "browser:gmail", two[0], "agent:x")
    monkeypatch.setattr(locks, "is_helper", lambda: False)
    t = time.monotonic()
    assert run("lock", "take", "browser:gmail")[0] == 2 and time.monotonic() - t < 5
    assert run("lock", "take", "mailbox:info")[0] == 0  # a person may keep helpers off a thing they use


def test_a_folder_that_cannot_be_written_says_so(ws, two, run, monkeypatch):
    def no(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(locks.statefile, "write_json", no)
    code, _, err = run("lock", "take", "browser:gmail", "--ticket", two[0])
    assert code == 2 and "could not be saved" in err and "Traceback" not in err


@pytest.mark.parametrize("change", ["auth", "name"])
def test_a_deploy_reads_the_app_again_after_its_wait(ws, two, app, monkeypatch, change):
    """The helper that had the app changed app.toml: the answer is about what went up, never the old file."""
    toml, real = ws / "shop" / "app.toml", locks._wait_turn

    def waited(*a, **k):
        old = toml.read_text()
        new = {"auth": ("auth = false", "auth = true"), "name": ('"shop"', '"store"')}[change]
        toml.write_text(old.replace(*new))
        return real(*a, **k)

    monkeypatch.setattr(locks, "_wait_turn", waited)
    monkeypatch.setenv("ORCH_TICKET", two[0])
    if change == "name":
        with pytest.raises(Refused, match="name changed"):
            app()
    else:
        assert publish.deploy(ws, ws / "shop", None, False, None, None, False)["auth"] is True
    assert _names(ws) == []


def test_the_wait_command_a_busy_lock_prints_works_as_printed(ws, two, run):
    a, b = two
    lock = locks.take(ws, "browser:gmail", a, "agent:x")
    code, _, err = run("lock", "take", "browser:gmail", "--ticket", b, "--wait", "0s")
    line = re.search(r"orch wait \S+ --until \S+", err)
    assert code == 2 and line, err
    assert run(*shlex.split(line[0])[1:])[0] == 0, line[0]
    until = datetime.fromisoformat(tickets.load(ws, b)["waiting_on"]["until"].replace("Z", "+00:00"))
    assert until.timestamp() >= lock["until"] - 1  # it wakes when the lock has ended, not before


def test_a_busy_lock_is_waiting_not_a_fault_that_gets_reported(ws, two, run):
    a, b = two
    locks.take(ws, "browser:gmail", a, "agent:x")
    assert run("lock", "take", "browser:gmail", "--ticket", b, "--wait", "0s")[0] == 2
    assert refusals.summary()["total"] == 0


def test_freeing_another_tickets_lock_says_nothing_to_free_and_is_not_a_fault(ws, two, run):
    a, b = two
    locks.take(ws, "browser:gmail", a, "agent:x")
    code, _, err = run("lock", "free", "browser:gmail", "--ticket", b)
    assert code == 2 and tickets.load(ws, a)["key"] in err and "nothing to free" in err, err
    assert "lock take" not in err  # it wanted to give the thing back, not to have it
    assert _names(ws) == ["browser:gmail"]  # its holder keeps it
    assert refusals.summary()["total"] == 0

"""orch.reads: the in-process answers the dashboard builds its state from are the JSON the commands print
(ORCH-102: one process per read made a state build take seconds while helpers ran)."""

import json
import os
import time

import pytest

from orch import reads


@pytest.fixture
def three(proj, run):
    ids = []
    for title in ("First", "Second", "Third"):
        code, out, _ = run("ticket", "new", title, "--json", "--by", "agent:x")
        assert code == 0
        ids.append(json.loads(out)["id"])
    run("ticket", "summary", ids[2], "Finished.", "--by", "agent:x")
    assert run("ticket", "status", ids[2], "done", "--by", "agent:x")[0] in (0, 2)
    code, out, err = run(
        "ask", ids[0], "Please look: New block", "--draft", "New block", "--then", "I build it.", "--json",
        "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    return proj, ids


@pytest.mark.parametrize(
    "argv",
    [
        ["ticket", "list", "--all", "--json"],
        ["ticket", "list", "--json"],
        ["review", "list", "--json"],
        ["review", "list", "--answered", "--json"],
        ["chat", "list", "--json"],
        ["chat", "list", "--reader", "dashboard", "--json"],
        ["addon", "list", "--json"],  # ORCH-1295: every Automation round and dashboard poll
        ["addon", "list", "--catalog", "--json"],
        ["chat", "id", "--json"],
    ],
)
def test_same_answer_as_the_command(three, run, argv):
    root, _ = three
    code, out, _ = run(*argv)
    assert code == 0
    assert reads.answer(root, argv) == json.loads(out)


def test_an_addons_own_tickets_same_answer(three, run):
    """`ticket list [--all] --ext <add-on>` (Factory's page and watcher) is answered here too (ORCH-2288)."""
    root, ids = three
    for i in (ids[0], ids[2]):
        assert run("ext", "set", i, "relay", json.dumps({"role": "order"}))[0] == 0
    for argv in (
        ["ticket", "list", "--all", "--ext", "relay", "--json"],
        ["ticket", "list", "--ext", "relay", "--json"],
        ["ticket", "list", "--all", "--ext", "nobody", "--json"],
    ):
        code, out, _ = run(*argv)
        assert code == 0
        assert reads.answer(root, argv) == json.loads(out), argv
    assert [r["id"] for r in reads.answer(root, ["ticket", "list", "--all", "--ext", "relay", "--json"])] == [
        ids[0],
        ids[2],
    ]


_AGES = {"seconds", "idle_seconds", "age_seconds"}


def _split_ages(value, ages, path=""):
    """A copy of value without the "how many seconds ago" counters, which are collected into ages by path."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key in _AGES and isinstance(item, (int, float)):
                ages[f"{path}/{key}"] = item
            else:
                out[key] = _split_ages(item, ages, f"{path}/{key}")
        return out
    if isinstance(value, list):
        return [_split_ages(item, ages, f"{path}/{i}") for i, item in enumerate(value)]
    return value


def test_run_status_same_answer_for_one_and_many(three, run):
    # The two reads happen a moment apart: a second boundary between them moves the age counters by one
    # (release 36 went red on last_activity.seconds 0 vs 1), so those may differ by a little.
    root, ids = three
    for argv in (["run", "status", ids[0], "--json"], ["run", "status", *ids, "--json"]):
        code, out, _ = run(*argv)
        assert code == 0
        got_ages, want_ages = {}, {}
        assert _split_ages(reads.answer(root, argv), got_ages) == _split_ages(json.loads(out), want_ages)
        assert got_ages.keys() == want_ages.keys()
        for key, want in want_ages.items():
            assert abs(got_ages[key] - want) <= 5, key


def test_ticket_show_same_answer(three, run):
    root, ids = three
    code, out, _ = run("ticket", "show", ids[0], "--json")
    assert code == 0
    assert reads.answer(root, ["ticket", "show", ids[0], "--json"]) == json.loads(out)


def test_a_missing_ticket_does_not_spoil_the_others(three):
    root, ids = three
    got = reads.answer(root, ["run", "status", ids[0], "t_nothere99", "--json"])["runs"]
    assert got[ids[0]]["ticket"] == ids[0] and "error" in got["t_nothere99"]


@pytest.mark.parametrize(
    "argv",
    [
        ["ticket", "new", "x", "--json"],  # a write is never answered here
        ["ticket", "list", "--all"],  # text, not JSON
        ["run", "status", "--json"],
        ["run", "status", "../etc", "--json"],
        ["chat", "days", "--json"],
        ["ticket", "list", "--ext", "../x", "--json"],  # not an add-on name: the command answers
        ["ticket", "list", "--ext", "relay", "--all", "--json"],
    ],
)
def test_other_argv_is_not_here(three, argv):
    with pytest.raises(reads.NotHere):
        reads.answer(three[0], argv)


def test_the_answer_shares_nothing_with_the_core(three):
    root, _ = three
    a = reads.answer(root, ["ticket", "list", "--all", "--json"])
    a[0]["title"] = "changed"
    assert reads.answer(root, ["ticket", "list", "--all", "--json"])[0]["title"] != "changed"


# --- ORCH-634: every read of a long-running caller without a new process per read ---


def _env(root):
    """The worker is a real child: it gets the test's fake home (proj patches it only in this process)."""
    import os

    home = str(root.parent / f"{root.name}_home")
    return {**os.environ, "HOME": home, "USERPROFILE": home}


def test_needs_same_answer(three, run):
    root, _ = three
    code, out, _ = run("needs", "--json")
    assert code == 0
    assert reads.answer(root, ["needs", "--json"]) == json.loads(out)
    code, out, _ = run("counts", "--json")  # ORCH-5469: the switcher reads it for every other workspace
    assert code == 0
    assert reads.answer(root, ["counts", "--json"]) == json.loads(out)


def test_call_answers_here_then_through_the_worker(three, run):
    """A read orch.reads knows is answered here; any other read goes to the ONE read worker (no new process
    per read): the same JSON as the command, and a second read reuses the same worker."""
    from orch import readworker

    root, ids = three
    readworker.stop_all()
    started = readworker.STARTS["worker"]
    try:
        assert reads.call(root, ["ticket", "show", ids[0], "--json"])[0] == 0
        assert readworker.STARTS["worker"] == started  # answered here, no worker needed
        import subprocess
        import sys

        child = subprocess.run(  # the command as its own process: what the worker must answer
            [sys.executable, "-I", "-P", "-m", "orch", "chat", "days", "--json"],
            cwd=root, env={**_env(root), "ORCH_ROOT": str(root)}, capture_output=True, text=True,
        )  # fmt: skip
        code, out = child.returncode, child.stdout
        for _ in range(3):
            got = reads.call(root, ["chat", "days", "--json"], environ=_env(root))
            assert got == (code, json.loads(out))
        assert readworker.STARTS["worker"] == started + 1
        code, value = reads.call(root, ["ticket", "show", "t_nothere99", "--json"])
        assert code == 2 and value["error"]
    finally:
        readworker.stop_all()


def test_the_worker_keeps_its_pipes_from_the_command(three, subprocess_home):
    """A command that prints, writes to stderr or starts a child cannot break the worker's answers."""
    from orch import readworker

    root, _ = three
    try:
        env = _env(root)
        # a busy Windows VM took over the 10 s default for a first command (ORCH-4557): the answer counts here
        assert readworker.run(root, ["--version"], timeout=60, environ=env)[0] == 0
        assert readworker.run(root, ["no-such-command", "--json"], timeout=60, environ=env)[0] == 2
        code, out = readworker.run(root, ["needs", "--json"], timeout=60, environ=env)
        assert code == 0 and isinstance(json.loads(out), list)
    finally:
        readworker.stop_all()


def test_a_worker_that_does_not_answer_is_ended(three):
    from orch import readworker

    root, _ = three
    env = _env(root)
    try:
        assert readworker.run(root, ["--version"], environ=env) is not None
        w = readworker.workers()[0]
        w.proc.kill()
        w.proc.wait()
        started = readworker.STARTS["worker"]
        assert readworker.run(root, ["--version"], environ=env)[0] == 0  # a dead worker is replaced first
        assert readworker.STARTS["worker"] == started + 1
        slow = readworker.workers()[0]
        assert (
            readworker.run(root, ["needs", "--json"], timeout=0.0001, environ=env) is None
        )  # no answer in time
        assert slow.proc.poll() is not None  # that worker was ended
        assert readworker.run(root, ["--version"], environ=env)[0] == 0
    finally:
        readworker.stop_all()


def test_same_orch(tmp_path):
    import sys

    assert reads.same_orch("orch:self")
    assert not reads.same_orch(None) and not reads.same_orch(str(tmp_path / "missing"))
    mine = tmp_path / "orch"
    mine.write_text(f"#!{sys.executable}\nfrom orch_entry import main\n")
    other = tmp_path / "fake"
    other.write_text(f"#!{sys.executable}\nprint('fake orch')\n")
    elsewhere = tmp_path / "old"
    elsewhere.write_text("#!/usr/bin/python3-somewhere-else\nfrom orch_entry import main\n")
    assert reads.same_orch(str(mine)) is (sys.platform != "win32")
    assert not reads.same_orch(str(other)) and not reads.same_orch(str(elsewhere))


def test_the_worker_keeps_what_a_child_of_the_command_prints(tmp_path):
    """An add-on command runs as a child process of `orch`: what it prints reaches the answer too."""
    import subprocess
    import sys

    code = (
        "import json, os, subprocess, sys\n"
        "from orch import cli, readworker\n"
        "cli.main = lambda argv: subprocess.run([sys.executable, '-c', 'print(123)']).returncode\n"
        "print(json.dumps(readworker._answer({'argv': ['x'], 'root': os.getcwd()})), file=sys.stderr)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert json.loads(r.stderr.strip().splitlines()[-1]) == {"code": 0, "out": "123\n"}


def test_every_waiting_card_of_a_ticket_is_in_the_dashboard_read(proj, run):
    """ORCH-3569: the dashboard's Review showed none of ORCH-3562's question cards that `orch review list`
    showed. Several cards of several kinds on one ticket, one answered: the dashboard's read lists the same
    waiting ones."""
    code, out, _ = run("ticket", "new", "Monitor", "--json", "--by", "agent:x")
    tid = json.loads(out)["id"]
    asks = [  # fmt: skip
        [
            "How Monitor acts",
            "--choose",
            "How Monitor acts",
            "--option",
            "a=Alone",
            "--option",
            "b=Asks first",
            "--recommend",
            "a",
            "--then",
            "I set it.",
        ],
        [
            "What it watches",
            "--choose",
            "What it watches",
            "--option",
            "a=Disk",
            "--option",
            "b=Disk and CPU",
            "--recommend",
            "a",
            "--then",
            "I set it.",
        ],
        ["Please look: Plan", "--plan", "Monitor plan", "--then", "I build it."],
        ["Please look: Words", "--draft", "Monitor words", "--then", "I use them."],
        ["Plain question", "--option", "Yes", "--option", "No", "--recommend", "Yes"],
    ]
    keys = []
    for a in asks:
        code, out, err = run("ask", tid, *a, "--json", "--by", "agent:x")
        assert code == 0, out + err
        key = json.loads(out).get("key") or json.loads(out).get("id")
        assert key, out
        keys.append(key)
    code, out, err = run("answer", tid, keys[-1], "Yes", "--by", "human:Owner")
    assert code == 0, out + err
    code, out, _ = run("review", "list", "--json")
    assert code == 0
    cli = json.loads(out)
    here = reads.answer(proj, ["review", "list", "--json"])
    assert here == cli
    cards = here["cards"] if isinstance(here, dict) else here
    assert len([c for c in cards if c.get("ticket") == tid]) >= 4


def test_a_read_in_the_worker_looks_at_the_ticket_files_once(proj, run, monkeypatch):
    """ORCH-5790: is sync on, which tickets are hidden, which rows: each looked at every file."""
    from orch import cli, readworker, ticketindex

    run("init")
    looks, real = [], ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or real(root))

    def command(argv):
        ticketindex.rows(proj)
        ticketindex.rows(proj)
        return 0

    monkeypatch.setattr(cli, "main", command)
    monkeypatch.setattr(os, "dup2", lambda *a: None)
    monkeypatch.setenv("ORCH_ROOT", str(proj))
    monkeypatch.chdir(proj)
    readworker._answer({"argv": ["review", "list", "--accepted", "--json"], "root": str(proj)})
    assert len(looks) == 1
    readworker._answer({"argv": ["relay", "inbox", "--json"], "root": str(proj)})  # it may save something
    assert len(looks) == 3


def test_only_one_worker_stays_for_a_quiet_time(monkeypatch):
    """ORCH-5790: at rest up to three workers per environment each held 60 to 100 MB."""
    from orch import readworker

    class Worker:
        def __init__(self, used):
            self.used, self.stopped = time.monotonic() - used, False

        def alive(self):
            return True

        def idle_too_long(self):
            return time.monotonic() - self.used > readworker.IDLE_SECONDS

        def stop(self):
            self.stopped = True

    old, newer, last, other = Worker(300), Worker(10), Worker(200), Worker(300)
    monkeypatch.setattr(readworker, "_IDLE", {("a",): [old, newer, last], ("b",): [other]})
    readworker.end_idle()
    assert readworker._IDLE == {("a",): [newer, last], ("b",): [other]}
    assert old.stopped and not (newer.stopped or last.stopped or other.stopped)


def test_a_callers_own_workers_end_once_the_shared_process_answers(proj, monkeypatch):
    """ORCH-5790: a dashboard starts workers of its own until the workspace's permanent process runs. Then
    nobody asked them any more, nor looked how long they were idle: three of them, 280 MB, stayed for good."""
    from orch import readworker, resident

    class Worker:
        used, stopped = time.monotonic() - 2 * readworker.SPARE_SECONDS, False

        def stop(self):
            self.stopped = True

    mine, fresh = Worker(), Worker()
    fresh.used = time.monotonic()
    monkeypatch.setattr(readworker, "_IDLE", {("a",): [mine, fresh]})
    monkeypatch.setattr(resident, "ask", lambda *a, **k: None)
    monkeypatch.setattr(readworker, "run_here", lambda *a, **k: (0, "[]"))
    readworker.run(proj, ["needs", "--json"])
    assert not mine.stopped
    monkeypatch.setattr(resident, "ask", lambda *a, **k: (0, "[]"))
    assert readworker.run(proj, ["needs", "--json"]) == (0, "[]")
    assert mine.stopped and not fresh.stopped
    assert readworker.workers() == [fresh]

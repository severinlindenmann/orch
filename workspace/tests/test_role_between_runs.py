"""ORCH-4349: a role (a ticket an add-on starts on a schedule) whose run is over sits quiet until its next start.
It is not a stuck helper: no Blocked row on Home, no reminder and no fresh start; its warm session ends."""

import subprocess
import time

import pytest

from orch import runs, runs_live, runwatch, stuck, tend, tickets


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid, stop=None: 0)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)


@pytest.fixture
def child():
    procs = []

    def make():
        p = subprocess.Popen(["sleep", "120"])
        procs.append(p)
        return p.pid

    yield make
    for p in procs:
        p.kill()
        p.wait()


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _live(proj, tid, pid, idle_for, run="r_test1234"):
    runs._write(
        proj,
        {
            "schema": "orch.run/1",
            "ticket": tid,
            "run": run,
            "by": "human:tester",
            "agent": "generic",
            "mode": "live",
            "pid": pid,
            "started_at": _since(7200),
            "renewed_at": _since(7200),
            "live": {"state": "idle", "since": _since(idle_for)},
        },
    )


def _role(proj, new_ticket, title="Agent mail into the Inbox"):
    tid = new_ticket(title)
    assert tickets.set_status(proj, tid, "active", "human:tester")

    def make(t):
        t.setdefault("ext", {})["automation"] = {"recurring": True, "cron": "*/5 * * * *"}

    tickets.apply_op(proj, tid, make, by="human:tester")
    return tid


def test_a_role_between_runs_gives_no_blocked_row(proj, new_ticket, child):
    role = _role(proj, new_ticket)
    plain = new_ticket("A plain ticket")
    assert tickets.set_status(proj, plain, "active", "human:tester")
    _live(proj, role, child(), idle_for=3 * 3600)
    _live(proj, plain, child(), idle_for=3 * 3600, run="r_plain1234")
    rows = stuck._idle_rows(proj, tickets.list_all(proj), time.time())
    assert [r["ticket"] for r in rows] == [plain]  # the plain idle helper still shows; the role does not


def test_a_quiet_role_is_never_reminded(proj, new_ticket, child):
    role = _role(proj, new_ticket)
    _live(proj, role, child(), idle_for=21 * 60)
    assert tend.run(proj)["actions"] == []
    assert not [i for i in runs.undelivered(proj, role) if i["by"] == tend.BY]


def test_a_quiet_role_session_ends_after_the_idle_limit(proj, new_ticket, child):
    role = _role(proj, new_ticket)
    _live(proj, role, child(), idle_for=61 * 60)
    res = tend.run(proj)
    assert [a["action"] for a in res["actions"]] == ["end"]
    assert "the next run starts on schedule" in res["actions"][0]["text"]
    assert runs.read(proj, role) is None

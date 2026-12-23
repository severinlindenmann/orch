"""Dashboard server bugs found by reading, second round (the first round is test_dashpy_read_bugs.py). Each test
failed on develop before its fix."""

import json
import os
import subprocess
from datetime import UTC, datetime

import pytest

from orch_dashboard import actions, browseview, queueview, service

NOW = 1_800_000_000.0


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


# ---- 1. the Queue tab with a quiet helper whose ticket cannot be read


def test_queue_page_lists_a_quiet_helper_whose_ticket_cannot_be_read():
    """A helper that went quiet on a ticket whose file is gone or damaged still holds a helper place. The Queue
    tab listed it under Working now but then looked its ticket up again for Needs you and ended with an error
    (KeyError), so the whole tab stayed empty."""
    facts = {
        "now": NOW,
        "settings": {"live_max": 2},
        "running": [{"id": "t_gone0001", "state": "quiet", "since": _iso(NOW - 600), "started_at": None}],
        "tickets": [],
    }
    page = queueview.build(facts)
    assert [r["id"] for r in page["running"]] == ["t_gone0001"]
    assert page["needs"] == [
        {
            "id": "t_gone0001",
            "key": "t_gone0001",
            "title": "t_gone0001",
            "revision": None,
            "priority": None,
            "why": "quiet",
            "quiet_min": 10,
        }
    ]


def test_queue_page_still_names_a_quiet_helper_by_its_ticket():
    ticket = {"id": "t_here0001", "key": "ORCH-7", "title": "Write it", "revision": 3, "priority": "high"}
    facts = {
        "now": NOW,
        "settings": {},
        "running": [{"id": "t_here0001", "state": "quiet", "since": _iso(NOW - 120), "started_at": None}],
        "tickets": [{**ticket, "status": "active"}],
    }
    assert queueview.build(facts)["needs"] == [{**ticket, "why": "quiet", "quiet_min": 2}]


# ---- 2. two starts at once in a folder whose name has a space


def _serve_line(root, ready) -> str:
    return f"/usr/bin/python3 -P -m orch_dashboard --dir {root} serve --ready-file {ready} --port 8420 --auto-port"


def test_a_start_that_still_waits_is_known_in_a_folder_with_a_space(tmp_path):
    """A dashboard another start of this workspace is still waiting for (its ready file is there) is never ended by a
    second start or stop. The ready file's path was read up to its first space, so in a folder such as "My
    Workspace" (iCloud, OneDrive) the waiting one was not known and got ended."""
    root = tmp_path / "My Workspace"
    (root / ".orch").mkdir(parents=True)
    root = root.resolve()
    ready = service._dir(root) / "ready-0123456789ab.json"
    ready.write_text("{}")
    assert service._starting(_serve_line(root, ready), root) is True
    ready.unlink()  # the start took it: the server is in server.json now, or it failed
    assert service._starting(_serve_line(root, ready), root) is False


def test_a_ready_file_outside_the_run_folder_never_counts(tmp_path):
    root = tmp_path / "My Workspace"
    (root / ".orch").mkdir(parents=True)
    root = root.resolve()
    service._dir(root)
    for other in (tmp_path / "ready-0123456789ab.json", root / "ready-0123456789ab.json"):
        other.write_text("{}")
        assert service._starting(_serve_line(root, other), root) is False
    plain = f"/usr/bin/python3 -P -m orch_dashboard --dir {root} serve --port 8420"
    assert service._starting(plain, root) is False


@pytest.mark.skipif(os.name == "nt", reason="the process list is read on POSIX only")
def test_another_start_does_not_list_the_waiting_dashboard_of_a_folder_with_a_space(tmp_path, monkeypatch):
    root = tmp_path / "My Workspace"
    (root / ".orch").mkdir(parents=True)
    root = root.resolve()
    ready = service._dir(root) / "ready-0123456789ab.json"
    ready.write_text("{}")
    old = f"/usr/bin/python3 -P -m orch_dashboard --dir {root} serve --port 8420"
    lines = f"  4101 {os.getuid()} {_serve_line(root, ready)}\n  4102 {os.getuid()} {old}\n"
    monkeypatch.setattr(service, "_run", lambda *a, **k: subprocess.CompletedProcess(a, 0, lines, ""))
    assert service.workspace_dashboards(root) == [4102]


# ---- 3. the actions log says which setting changed


@pytest.fixture
def fake_orch(monkeypatch):
    monkeypatch.setattr(actions, "_run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "{}", ""))
    monkeypatch.setattr(actions, "human_env", lambda root, orch_bin: {})
    monkeypatch.setattr(actions, "publish_connected", lambda *a: True)


def _last_line(ws) -> dict:
    return json.loads((ws / ".orch/run/dashboard/actions.log").read_text().splitlines()[-1])


@pytest.mark.parametrize(
    "op, args, kept",
    [
        ("setting.set", {"key": "workflow.dispatcher", "value": "off"}, {"key": "workflow.dispatcher", "value": "off"}),
        ("setting.set", {"key": "workspace.auto_max", "value": 4}, {"key": "workspace.auto_max", "value": 4}),
        ("live.set", {"max": 3}, {"max": 3}),
        ("live.set", {"max": None}, {"max": None}),
        ("copies.set", {"max": 5}, {"max": 5}),
        ("reviewer.kinds", {"kinds": ["bug", "other"]}, {"kinds": ["bug", "other"]}),
        ("workspace.set", {"field": "name", "text": "Shop"}, {"field": "name"}),
        ("app.domain.set", {"name": "shop", "domain": "shop.example.com"}, {"domain": "shop.example.com"}),
    ],
)  # fmt: skip
def test_the_actions_log_says_what_was_changed(ws, fake_orch, op, args, kept):
    """.orch/run/dashboard/actions.log holds one line per settings change: who, what. For the settings added
    later (Limits, Helpers at once, kinds, an app's domain) the line named the op only: `setting.set` with no key
    and no value, so nobody could tell which setting was changed."""
    assert actions.run_op(ws, "orch", op, args, session=True)[0] == 200
    line = _last_line(ws)
    assert line["op"] == op
    assert {k: line.get(k, "missing") for k in kept} == kept


def test_the_actions_log_still_holds_no_free_text_and_no_secret(ws, fake_orch):
    assert (
        actions.run_op(
            ws, "orch", "workspace.set", {"field": "description", "text": "our shop"}, session=True
        )[0]
        == 200
    )
    assert "our shop" not in (ws / ".orch/run/dashboard/actions.log").read_text()
    actions._audit(ws, "app.env.set", {"name": "shop", "var": "API_KEY", "value": "hunter2-secret"})
    assert "hunter2" not in (ws / ".orch/run/dashboard/actions.log").read_text()


# ---- 4. a ticket's browser whose broker process is gone

TID = "t_abc123"
DEAD_PID = 2**22 + 12345  # above every system's highest process id


@pytest.fixture
def browser_ws(tmp_path, monkeypatch):
    (tmp_path / ".orch" / "tickets").mkdir(parents=True)
    (tmp_path / ".orch" / "tickets" / f"{TID}.json").write_text(json.dumps({"id": TID, "title": "T"}))
    run = tmp_path / ".orch" / "addons" / "browse" / "run" / TID
    run.mkdir(parents=True)
    (run / "channel.json").write_text(json.dumps({"address": "x", "family": "AF_UNIX", "key": "ab" * 32}))
    monkeypatch.setattr(browseview, "_channel", lambda: object())
    monkeypatch.setattr(browseview, "_on", lambda root: True)

    def write(state):
        (run / "state.json").write_text(json.dumps(state))

    return tmp_path, write


@pytest.mark.skipif(os.name == "nt", reason="a process is only looked up on POSIX")
def test_a_browser_whose_broker_is_gone_is_not_open_on_its_ticket(browser_ws):
    """A killed broker leaves "ready" behind. The Browser page's list knew that (it looks whether the process
    still runs); the ticket's own state did not and said open, so the ticket page showed a browser to watch that
    never came."""
    root, write = browser_ws
    write({"state": "ready", "generation": "0123456789abcdef", "pid": DEAD_PID})
    assert not [r for r in browseview.listing(root)["browsers"] if r["open"]]
    assert browseview.state(root, TID)["open"] is False


def test_a_browser_whose_broker_runs_is_open_on_its_ticket(browser_ws):
    root, write = browser_ws
    write({"state": "ready", "generation": "0123456789abcdef", "pid": os.getpid()})
    assert browseview.state(root, TID) == {"open": True, "generation": "0123456789abcdef"}
    write({"state": "ready", "generation": "0123456789abcdef"})  # an older broker wrote no pid: trusted
    assert browseview.state(root, TID) == {"open": True, "generation": "0123456789abcdef"}


def test_a_browser_state_file_that_is_no_object_is_no_browser(browser_ws):
    root, write = browser_ws
    write(["ready"])
    assert browseview.state(root, TID) == {"open": False}

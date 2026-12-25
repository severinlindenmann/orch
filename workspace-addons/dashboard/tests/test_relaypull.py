"""ORCH-5125: with relay and dashboard only, an open page brings a new pair and a received text in by itself."""

import json
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from orch_dashboard import actions, relaypull

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workspace" / "tests"))
import fakes

PEER = "ws_reports001"


def _orch(root, *argv):
    env = actions.human_env(root, actions.SELF)
    done = subprocess.run(
        [sys.executable, "-I", "-m", "orch", *argv],
        check=False,
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.fixture
def relay_ws(tmp_path):
    """A workspace with the relay on and connected to the stand-in, before the admin paired it with anyone.
    Needs the real core in this Python (`uv run --with-editable ../../workspace`) and `--basetemp` under your home; without it the stand-in
    command below covers the same steps."""
    core = [sys.executable, "-I", "-c", "import cryptography, orch.cli"]
    if subprocess.run(core, capture_output=True, check=False, timeout=120).returncode:
        pytest.skip("the real orch command is not installed in this Python")
    rel = fakes.make_relay()
    root = tmp_path / "Pilatus"
    (root / ".orch" / "tickets").mkdir(parents=True)
    _orch(root, "addon", "add", "relay", "--yes")
    _orch(root, "relay", "connect", rel.url, "--workspace", fakes.WS, "--token", rel.token)
    # the stand-in sends without a message key: this computer lets such messages in, as a person may choose
    code = (
        "import pathlib; from orch import msgtrust;"
        " msgtrust.set_refuse_unsigned(pathlib.Path.cwd(), False, 'human:t')"
    )
    env = actions.human_env(root, actions.SELF)
    subprocess.run([sys.executable, "-I", "-c", code], cwd=root, env=env, check=True, timeout=120)
    yield root, rel
    rel.stop()


def _puller(root, seen, arrived, clock):
    return relaypull.Puller(root, actions.SELF, lambda: seen[0], arrived, clock)


def _names(root) -> list[str]:
    d = json.loads((root / ".agents/skills/orch-relay/workspaces.json").read_text())
    return [w["name"] for w in d.get("workspaces", [])]


def test_an_open_page_brings_a_new_pair_and_a_text(relay_ws):
    root, rel = relay_ws
    now, seen, came = [1000.0], [None], []
    puller = _puller(root, seen, lambda: came.append(1), lambda: now[0])
    assert _names(root) == []
    message = {"schema": "orch.msg/1", "to": fakes.WS, "created_at": "2026-11-04T10:00:00Z"}
    # another workspace writes
    text = {"text": "Hello there"}
    rel.inbox.append({**message, "id": "m_text000000000001", "from": PEER, "type": "text", "body": text})
    assert puller.step() is False and rel.acked == []  # nobody looks: nothing is asked
    seen[0] = now[0]
    assert puller.step() is True and came == [1]
    tickets = [json.loads(p.read_text()) for p in (root / ".orch/tickets").glob("t_*.json")]
    assert any("Hello there" in json.dumps(t) for t in tickets)  # on a card, as after `orch relay inbox`
    assert puller.step() is False  # not again right away
    # the admin pairs the two workspaces
    rel.snapshot["version"] = 2
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Reports"}]
    hint = {**message, "id": "m_hint000000000001", "from": "relay", "type": "refresh-hint", "body": {}}
    rel.inbox.append(hint)
    now[0] += relaypull.EVERY
    seen[0] = now[0]
    assert puller.step() is True and _names(root) == ["Reports"] and came == [1, 1]
    now[0] += relaypull.EVERY
    assert puller.step() is True and came == [1, 1]  # nothing new: no page is told
    now[0] += relaypull.OPEN_FOR + 1  # the page was closed
    assert puller.step() is False


def test_an_open_page_fetches_when_due_and_is_told_only_of_news(tmp_path, monkeypatch):
    """The same steps with a stand-in `orch`: it notes how it was called and brings what lies in `waiting`."""
    root = tmp_path / "Pilatus"
    (root / ".orch" / "inbox").mkdir(parents=True)
    calls, waiting, command = tmp_path / "calls", tmp_path / "waiting", tmp_path / "orch-stand-in"
    command.write_text(
        f"#!{sys.executable}\nimport os, pathlib, sys\n"
        f"with open({str(calls)!r}, 'a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')\n"
        f"w = pathlib.Path({str(waiting)!r})\n"
        "if w.exists():\n"
        "    with open('.orch/inbox/arrivals.jsonl', 'a') as f: f.write(w.read_text())\n"
        "    w.unlink()\n"
    )
    command.chmod(0o700)
    monkeypatch.setattr(relaypull, "wanted", lambda root: True)
    now, seen, came = [1000.0], [None], []
    puller = relaypull.Puller(root, str(command), lambda: seen[0], lambda: came.append(1), lambda: now[0])
    waiting.write_text("{}\n")
    assert puller.step() is False and not calls.exists()  # nobody looks: nothing is asked
    seen[0] = now[0]
    assert puller.step() is True and came == [1]
    assert calls.read_text() == "relay inbox --json\n"
    assert puller.step() is False  # not again right away
    now[0] += relaypull.EVERY
    assert puller.step() is True and came == [1]  # nothing new: no page is told
    now[0] += relaypull.OPEN_FOR + 1  # the page was closed
    assert puller.step() is False


def test_with_automation_on_the_dashboard_reads_nothing(tmp_path, monkeypatch):
    """Automation starts helpers from what a fetch returns: a second reader would take those starts away."""
    from orch import addons, brake

    root = tmp_path
    on = ["relay", "dashboard"]
    monkeypatch.setattr(addons, "active", lambda root: on)
    assert relaypull.wanted(root) is False  # not connected to a relay yet
    (root / ".orch" / "secrets").mkdir(parents=True)
    (root / ".orch" / "secrets" / "relay.json").write_text("{}")
    assert relaypull.wanted(root) is True
    with monkeypatch.context() as m:
        m.setattr(brake, "paused", lambda root: {"by": "human:t"})  # `orch pause`
        assert relaypull.wanted(root) is False
    monkeypatch.setattr(addons, "active", lambda root: ["relay", "dashboard", "automation"])
    assert relaypull.wanted(root) is False
    monkeypatch.setattr(addons, "active", lambda root: ["dashboard"])  # relay turned off again
    assert relaypull.wanted(root) is False


def test_a_page_asking_for_its_state_counts_as_open(tmp_path):
    from orch_dashboard.server import make_server

    (tmp_path / ".orch" / "tickets").mkdir(parents=True)
    srv = make_server(tmp_path, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert srv.puller.page_seen is None
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/state", timeout=30):
            pass
        assert srv.puller.page_seen is not None
    finally:
        srv.shutdown()
        srv.server_close()

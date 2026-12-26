import json
import os
import sys
from pathlib import Path

import pytest

# No test may touch the real ~/.orch-tool: autouse private HOME/ORCH_HOME + a session guard (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

HERE = Path(__file__).parent
CONTRACTS = HERE.parents[2] / "contracts" / "review"


def _ticket(i, title, status, **kw):
    t = json.loads((CONTRACTS / "ticket.example.json").read_text())
    t.update(id=i, title=title, status=status, **kw)
    return t


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "Pilatus"
    tdir = root / ".orch" / "tickets"
    tdir.mkdir(parents=True)
    ex = json.loads((CONTRACTS / "ticket.example.json").read_text())
    (tdir / f"{ex['id']}.json").write_text(json.dumps(ex))
    rec = _ticket(
        "t_weekly01",
        "Weekly report",
        "waiting",
        checklist=[],
        questions=[],
        waiting_on=None,
        ext={"scheduler": {"cron": "0 8 * * 1"}},
    )
    (tdir / "t_weekly01.json").write_text(json.dumps(rec))
    for i, (title, st) in enumerate(
        [("Open one", "open"), ("Done one", "done"), ("Dropped one", "dropped"), ("Active one", "active")]
    ):
        t = _ticket(f"t_other{i:03d}x", title, st, waiting_on=None, checklist=[], questions=[], ext={})
        (tdir / f"{t['id']}.json").write_text(json.dumps(t))
    (tdir / "t_broken0001.json").write_text("{not json")
    (root / ".orch" / "inbox").mkdir()
    msgs = json.loads((CONTRACTS / "message.examples.json").read_text())
    for m in msgs:
        m.pop("_note", None)
        (root / ".orch" / "inbox" / f"{m['id']}.json").write_text(json.dumps(m))
    (root / ".orch" / "inbox-seen.json").write_text(json.dumps({msgs[0]["id"]: "2026-11-04T10:00:00Z"}))
    d = root / ".agents" / "skills" / "orch-relay"
    d.mkdir(parents=True)
    (d / "workspaces.json").write_text((CONTRACTS / "workspaces.example.json").read_text())
    (root / ".orch" / "secrets").mkdir()
    (root / ".orch" / "secrets" / "relay.json").write_text('{"token": "orn_SECRET"}')
    return root


@pytest.fixture
def server(ws):
    import threading

    from orch_dashboard.server import make_server

    srv = make_server(ws, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


VIEW = CONTRACTS / "scheduler.view.example.json"


@pytest.fixture
def fake_orch(tmp_path):
    """A fake `orch` command. Behaviour per file in its folder: addons.json (list), view.json (stdout of
    `scheduler view --json`), mode.txt (ok | slow | fail | junk | big)."""
    d = tmp_path / "fakeorch"
    d.mkdir()
    (d / "addons.json").write_text(
        json.dumps(
            [
                {
                    "name": "scheduler",
                    "version": "0.2.0",
                    "description": "x",
                    "source": "built-in",
                    "active": True,
                    "dashboard": {"label": "Schedule", "icon": "clock", "order": 10},
                    "background": True,
                    "ticket_view": [
                        {"field": "cron", "label": "Repeats", "format": "cron-human"},
                        {"field": "agents", "label": "Agents", "format": "chips"},
                    ],
                },
                {
                    "name": "wiki",
                    "version": "0.1.0",
                    "description": "y",
                    "source": "built-in",
                    "active": False,
                    "dashboard": {"label": "Wiki", "icon": "book", "order": 20},
                    "background": False,
                    "ticket_view": [],
                },
                {
                    "name": "relay",
                    "version": "0.1.0",
                    "description": "z",
                    "source": "built-in",
                    "active": True,
                    "dashboard": None,
                    "background": False,
                    "ticket_view": [],
                },
            ]
        )
    )
    (d / "view.json").write_text(VIEW.read_text())
    (d / "mode.txt").write_text("ok")
    script = d / "orch"
    script.write_text(f"""#!{sys.executable}
import sys, time, pathlib
d = pathlib.Path(__file__).parent
a = sys.argv[1:]
mode = (d / "mode.txt").read_text().strip()
if a[:2] == ["addon", "list"]:
    print((d / "addons.json").read_text())
elif a[1:] == ["view", "--json"]:
    if mode == "slow": time.sleep(5)
    if mode == "fail": print('{{"error": "x"}}'); sys.exit(2)
    if mode == "junk": print("not json")
    elif mode == "big": print('{{"x": "' + "a" * 300000 + '"}}')
    else: print((d / "view.json").read_text())
elif a[1:3] == ["view", "--json"] and a[3:4] == ["--page"]:  # ORCH-3614: one page of a long list
    (d / "asked.txt").write_text(a[4])
    own = d / ("view-" + a[4] + ".json")  # ORCH-5505: a page with its own answer
    print((own if own.exists() else d / "view.json").read_text())
elif a[1:2] in (["card"], ["panel"]):  # ORCH-4320: a Home card or a ticket panel
    (d / "asked.txt").write_text(" ".join(a))
    print((d / "view.json").read_text())
else:
    sys.exit(2)
""")
    script.chmod(0o755)
    return script


# orch_ui lives in the workspace package; in this add-on's own test env it is found by path.
CORE_SRC = str(HERE.parents[2] / "workspace" / "src")
sys.path.insert(0, CORE_SRC)
# a started `python -m orch_dashboard` finds it the same way (orch.runfiles, ORCH-4756)
os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (CORE_SRC, os.environ.get("PYTHONPATH")) if p)


@pytest.fixture
def act_orch(tmp_path):
    """A fake `orch` that records its argv (one JSON line per call in calls.jsonl) and answers per mode.txt:
    ok | conflict | refuse | held | ended."""
    d = tmp_path / "actorch"
    d.mkdir()
    (d / "mode.txt").write_text("ok")
    script = d / "orch"
    script.write_text(f"""#!{sys.executable}
import json, pathlib, sys
d = pathlib.Path(__file__).parent
a = sys.argv[1:]
with open(d / "calls.jsonl", "a") as f:
    f.write(json.dumps(a) + "\\n")
if "--texts-stdin" in a:  # ORCH-3417: a new ticket's texts come on stdin
    with open(d / "stdin.jsonl", "a") as f:
        f.write(json.dumps(json.loads(sys.stdin.read())) + "\\n")
if a[:2] in (["addon", "list"], ["run", "status"]) or a[:1] in (["needs"], ["status"], ["agents"], ["ticket"]) and a[1:2] == ["list"]:
    sys.exit(2)
mode = (d / "mode.txt").read_text().strip()
if mode == "conflict":
    print(json.dumps({{"error": "Title was changed by agent:claude at 10:00.", "revision": 7, "changed_by": "agent:claude",
                       "current": "x"}}))
    sys.stderr.write("Refused: Title was changed by agent:claude at 10:00.\\n")
    sys.exit(2)
if mode == "held":  # ORCH-3412: another session holds the ticket (core runs.refuse_if_held)
    print(json.dumps({{"error": "No helper started: agent:claude works on this ticket in its own session (last write 19:46, 85 min ago).",
                       "held": {{"by": "agent:claude", "at": 1765136760.0, "quiet_minutes": 85, "quiet": True}}}}))
    sys.stderr.write("No helper started: agent:claude works on this ticket.\\n")
    sys.exit(2)
if mode == "ended" and a[:2] == ["run", "start"]:
    print(json.dumps({{"ok": True, "run": "r_abc12345", "holder_ended": "The earlier session of agent:claude on this ticket has ended (last write 19:46, 85 min ago)."}}))
    sys.exit(0)
if mode == "startfail" and a[:1] == ["start"]:  # ORCH-5109: one add-on did not start
    print(json.dumps({{"workspace": "/w", "addons": [{{"addon": "monitor", "running": False, "error": "See .orch/run/monitor/monitor.log"}},
                       {{"addon": "hello", "running": True, "pid": 5}}], "error": "monitor did not start."}}))
    sys.stderr.write("Refused: monitor did not start.\\n")
    sys.exit(2)
if mode == "refuse":
    print(json.dumps({{"error": "Nope, not allowed."}}))
    sys.stderr.write("Refused: Nope, not allowed.\\n")
    sys.exit(2)
if a[:2] == ["ticket", "new"] and "--epic" in a:  # ORCH-185: an epic answers with its id
    print(json.dumps({{"ok": True, "id": "t_epic001"}}))
    sys.exit(0)
print(json.dumps({{"ok": True}}))
""")
    script.chmod(0o755)
    return script


@pytest.fixture
def act_server(ws, act_orch):
    import threading

    from orch_dashboard.server import make_server

    srv = make_server(ws, 0, orch_bin=str(act_orch))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


# --- No server outlives its test (0909 leak fix) ------------------------------------------------
# Every data read needs the sign-in, this computer's own address too (ORCH-481). A test server made with a fake
# orch has no page session at all, so nobody could sign in to it: for those servers the test browser on this
# computer counts as signed in to READ and to click (POST /api/act), so the many tests of what a page shows
# and runs keep working. A server with the real page session (orch_bin=SELF) always gets the real rule, and a test marked `real_signin`
# gets it on any server: test_signin_reads.py proves that a read without the sign-in answers 401.
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


@pytest.fixture(autouse=True)
def _test_browser_signed_in(request, monkeypatch):
    if request.node.get_closest_marker("real_signin"):
        return
    from orch_dashboard import server

    real = server.Handler._signed_in

    def signed_in(self):
        if getattr(self, "session", None) is not None or self._remote():
            return real(self)
        raw = (self.headers.get("Host") or "").strip().lower()
        host = raw.rsplit("]", 1)[0] + "]" if raw.startswith("[") else raw.split(":", 1)[0]
        return host in LOOPBACK

    monkeypatch.setattr(server.Handler, "_signed_in", signed_in)
    real_act = server.Handler._can_act

    def can_act(self):
        """The clicks only (ORCH-4978: every op needs the page key, which such a server cannot hand out)."""
        if real_act(self):
            return True
        fake = getattr(self, "session", None) is None and getattr(self, "_frame", None) is None
        return fake and self.path.startswith("/api/act") and signed_in(self)

    monkeypatch.setattr(server.Handler, "_can_act", can_act)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_signin: the real sign-in rule for reads, also on a test server")


# Every `python -m orch_dashboard` process the tests start is recorded through its Popen handle and killed
# at teardown by its exact PID (it is our own child, never a pid read from a file). At the end of the
# session any such process still alive fails the run.
_STARTED: list = []


@pytest.fixture(autouse=True)
def _reap_started_servers(monkeypatch):
    import contextlib
    import os
    import signal
    import subprocess

    real = subprocess.Popen

    class Recording(real):
        def __init__(self, args, *a, **kw):
            super().__init__(args, *a, **kw)
            if isinstance(args, (list, tuple)) and "orch_dashboard" in [str(x) for x in args]:
                _STARTED.append(self)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    before = len(_STARTED)
    yield
    for p in _STARTED[before:]:
        if p.poll() is None:
            try:
                os.kill(p.pid, signal.SIGKILL)
            except OSError:
                pass
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(timeout=10)


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)
    alive = [p.pid for p in _STARTED if p.poll() is None]
    if alive:
        print(f"\nLEAK: orch_dashboard servers started by the tests are still alive: {alive}")
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def _no_own_terminal_host(request, monkeypatch):
    """On Windows orch's own terminal host stands in for tmux (ORCH-2483): off in tests by default, as in
    core's conftest, so a test without tmux gets no live session and no host process. Its own tests
    (test_termbridge_ownhost.py) turn it on."""
    if request.module.__name__.endswith("test_termbridge_ownhost"):
        return
    from orch import runs_live

    monkeypatch.setattr(runs_live, "builtin_host", lambda: False)

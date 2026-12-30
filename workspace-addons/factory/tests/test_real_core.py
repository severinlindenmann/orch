"""Real CLI integration; only installation discovery and account home are isolated by the harness."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orch_factory import commands, flow
from orch_factory.store import Refused, Store

REPO = Path(__file__).resolve().parents[3]
PYTHON = REPO / "workspace/.venv/bin/python"


@pytest.fixture
def real_orch(tmp_path, monkeypatch):
    """ORCH_BIN = the real core CLI with Factory turned on."""
    if not PYTHON.is_file():
        pytest.skip("Install workspace dependencies to run the real-core test.")
    package = REPO / "workspace-addons/factory/src/orch_factory"
    shim = tmp_path / "real-orch"
    # Real ticket storage, ask, ext validation and revision guards; no real user profile or consent changes.
    shim.write_text(
        f"#!{PYTHON}\n"
        "import os, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(REPO / 'workspace/src')!r})\n"
        "from orch import addons\n"
        "addons.real_home = lambda: Path(os.environ['HOME'])\n"
        f"manifest = addons.parse_manifest(Path({str(package / 'orch-addon.toml')!r}))\n"
        "addons.active = lambda root: {'factory': {}, 'relay': {}}\n"
        "addons.active_manifests = lambda root: {'factory': manifest}\n"
        "from orch.cli import main\nraise SystemExit(main())\n"
    )
    shim.chmod(0o755)
    monkeypatch.setenv("ORCH_BIN", str(shim))
    monkeypatch.setenv("ORCH_HOME", str(Path(os.environ["HOME"]) / "isolated-tool"))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    return shim


def core_py(code, *args, stdin=None):
    """Run a few lines against the real core package (the workspace venv); returns stdout."""
    env = {**os.environ, "PYTHONPATH": str(REPO / "workspace/src")}
    out = subprocess.run(
        [str(PYTHON), "-c", code, *args],
        input=stdin,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return out.stdout.strip()


@pytest.mark.slow
def test_real_core_lifecycle(ws, real_orch, proposal):
    order = commands.idea(ws, "Real booking page", b"Draft")["order"]
    commands.draft(ws, order, b"New draft")
    p = commands.propose(ws, order, proposal)
    assert commands.propose(ws, order, proposal) == p
    shown = commands.show(ws, order)
    assert shown["proposal"] == 1 and shown["started"] is False
    assert shown["questions"][0]["id"] == p["question"]


@pytest.mark.slow
def test_real_core_person_clicks_plan_send_and_start(ws, real_orch, proposal):
    """The draft's Plan the run / Ask for changes and the order's Start are plain person clicks: the dashboard runs
    `orch run send` and `orch answer` with --by human:<name>, and the real core takes both without any proof (#932)."""
    sys.path.insert(0, str(REPO / "workspace-addons/dashboard/src"))
    from orch_dashboard import actions

    def person(op, args):
        argv = [str(real_orch), *actions.build_argv(op, args)]
        out = subprocess.run(argv, cwd=ws, capture_output=True, text=True, timeout=60, check=False)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)

    order = commands.idea(ws, "Real booking page", b"Draft")["order"]
    commands.draft(ws, order, b"New draft")
    for words in (
        "Now plan the run: propose the whole run for this order (orch factory propose).",
        "Change the draft: shorter, and add a map",
    ):
        sent = person("run.send", {"ticket": order, "text": words})
        assert sent.get("id") and sent.get("state") == "none"  # queued; the page then starts an agent
    p = commands.propose(ws, order, proposal)
    assert commands.show(ws, order)["started"] is False

    q = next(x for x in commands.order_ticket(ws, order)["questions"] if x["id"] == p["question"])
    digest = core_py(
        "import json, sys; from orch import tickets; print(tickets.question_digest(json.load(sys.stdin)))",
        stdin=json.dumps(q),
    )
    person("answer", {"ticket": order, "question": q["id"], "answer": "Start", "digest": digest})
    assert commands.show(ws, order)["started"] is True

    # Start only tells the manager agent to go: the crew ticket Factory makes next is a plain sub-ticket (ORCH-29).
    crew = flow.crew_add(ws, order, "booking-form")
    assert crew["created"] is True
    assert flow.crew_add(ws, order, "booking-form") == {**crew, "created": False}


@pytest.mark.slow
@pytest.mark.parametrize(("may_finish", "status"), [(False, "review"), (True, "done")])
def test_real_core_ship_finishes_the_orders_ticket(ws, real_orch, proposal, may_finish, status):
    """ORCH-5115: a shipped order's ticket stayed Working and then To do for ever."""

    def orch(*args):
        argv = [str(real_orch), *args, "--json"]
        out = subprocess.run(argv, cwd=ws, capture_output=True, text=True, timeout=60, check=False)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)

    if may_finish:
        (ws / ".orch/config.toml").write_text("[workflow]\nagents_may_finish = true\n")
    p = json.loads(proposal)
    p["line"] = [{"stage": "ship", "stop": True, "why": "You decide whether it goes live."}]
    p["skipped"], p["handovers"] = [], []
    p["tasks"] = [{**p["tasks"][0], "stage": "ship"}]
    task = p["tasks"][0]["slug"]
    order = commands.idea(ws, "Real booking page", b"Draft")["order"]
    q = commands.propose(ws, order, json.dumps(p).encode())["question"]
    orch("answer", order, q, "Start", "--by", "human:test")
    crew = flow.crew_add(ws, order, task)["ticket"]
    orch("ticket", "status", crew, "done", "--by", "human:test")
    stop = {"schema": "orch.factory.proposal/1", "kind": "stop", "stage": "ship"}
    stop["items"] = [{"title": "Booking page", "tag": "cant-undo"}]
    q = flow.stop(ws, order, json.dumps(stop).encode())["question"]
    orch("answer", order, q, "Ship it", "--by", "human:test")
    assert flow.next_step(ws, order)["step"] == "ship"
    orch("ticket", "status", order, "active", "--by", "agent:test")

    with pytest.raises(Refused, match="recorded as shipped.*no summary.*orch factory ship"):
        flow.ship(ws, order)
    assert commands.order_ticket(ws, order)["status"] == "active"
    assert "finish" in flow.next_step(ws, order)
    orch("ticket", "summary", order, "The booking page is live.", "--by", "agent:test")
    assert flow.ship(ws, order)["status"] == status

    ticket = commands.order_ticket(ws, order)
    assert ticket["status"] == status and ticket["ext"]["factory"]["stage"] == "shipped"
    step = flow.next_step(ws, order)
    assert step["step"] == "done" and "finish" not in step
    assert commands.show(ws, order)["stage"] == "shipped"
    assert [r["type"] for r in Store(ws).journal_read()].count("shipped") == 1
    with pytest.raises(Refused, match="already shipped"):
        flow.ship(ws, order)


MAC_FILE = """
import contextlib, io, sys
from pathlib import Path
from types import SimpleNamespace
from orch import macheld
from orch_factory import cli
root, data = Path(sys.argv[1]), b'{"private": "words"}'
f = root / "from-mac.json"
f.write_bytes(data)
for held in (True, False):
    if held:
        macheld.add(root, data)
    else:
        (root / ".orch/local/mac-held.json").unlink()
    for cmd in ("idea", "draft", "propose", "autopilot", "change", "stop"):
        for source in (str(f), "-"):
            sys.stdin = SimpleNamespace(buffer=io.BytesIO(data))
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["--dir", str(root), cmd, "Some order", "--file", source])
            print(cmd, held, "came from your Mac" in err.getvalue(), code if held else "")
"""


def test_a_file_from_the_mac_is_no_order_text(ws):
    """contracts/mac.md §2.1: an order's texts go to the phone and to another workspace (review ORCH-4707)."""
    if not PYTHON.is_file():
        pytest.skip("Install workspace dependencies to run the real-core test.")
    src = REPO / "workspace-addons/factory/src"
    rows = core_py(f"import sys; sys.path.insert(0, {str(src)!r})\n" + MAC_FILE, str(ws)).splitlines()
    assert len(rows) == 24
    for row in rows:
        _cmd, held, refused, *code = row.split()
        assert held == refused and (held == "False" or code == ["2"]), row


HAND_ON = """
import json, os, sys
from pathlib import Path
from orch import addons, home, tickets
addons.real_home = lambda: Path(os.environ["HOME"])
home.install_kind = lambda: "normal"
from orch_factory import orchcli
from orch_factory.store import Refused
tickets.attended = lambda: sys.argv[2] == "terminal"
person = orchcli.person_here(sys.argv[1], sys.argv[4])
try:
    orchcli.call(sys.argv[1], "relay", "group", "add", sys.argv[3], "ws_design0001", write=True, by=sys.argv[4],
                 person=person)
    said = ""
except Refused as error:
    said = str(error)
print(json.dumps({"person": person, "said": said}))
"""


@pytest.mark.slow
@pytest.mark.parametrize(
    "where, by, helper, person",
    [
        ("terminal", "human:anna", "", True),
        ("script", "human:anna", "", False),
        ("terminal", "human:anna", "1", False),
        ("terminal", "agent:claude", "", False),
    ],
)
def test_real_core_takes_the_persons_proof_factory_hands_on(
    ws, real_orch, monkeypatch, where, by, helper, person
):
    """ORCH-6481: the command factory starts has no terminal. A person's proof reaches the real core all the same (it
    then only misses the relay connection); without one it is a helper's call."""
    # As a normal install in the test's own fake HOME: a source-tree run hands out no proof for a workspace outside
    # .orch-test, so the person's case could never pass.
    main = "from orch.cli import main\n"
    real_orch.write_text(
        real_orch.read_text().replace(
            main, "from orch import home\nhome.install_kind = lambda: 'normal'\n" + main
        )
    )
    monkeypatch.setenv("ORCH_HOME", str(Path(os.environ["HOME"]) / ".orch-tool"))
    tid = commands.orchcli.call(ws, "ticket", "new", "Ask Design", write=True)["id"]
    monkeypatch.setenv("PYTHONPATH", f"{REPO / 'workspace/src'}:{REPO / 'workspace-addons/factory/src'}")
    if helper:
        monkeypatch.setenv("CLAUDECODE", helper)
    out = subprocess.run(
        [str(PYTHON), "-c", HAND_ON, str(ws), where, tid, by],
        capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["person"] is person and got["said"]
    assert ("A helper cannot add a workspace" in got["said"]) is not person, got


@pytest.mark.slow
def test_real_core_a_start_a_limited_helper_wrote_starts_no_order(ws, real_orch, proposal):
    """ORCH-6679: with the sandbox on only an answer orch recorded counts, however the ticket's file reads."""

    def started():  # in a Python that has orch, as Factory runs in an installed one
        code = (
            "import os, sys; from pathlib import Path; sys.path.insert(0, sys.argv[3]); from orch import addons; "
            "addons.real_home = lambda: Path(os.environ['HOME']); from orch_factory import authority; "
            "print(authority.started(sys.argv[2], sys.argv[1]))"
        )
        return core_py(code, str(ws), order, str(REPO / "workspace-addons/factory/src")) == "True"

    order = commands.idea(ws, "Real booking page", b"Draft")["order"]
    q = commands.propose(ws, order, proposal)["question"]
    core_py(
        "import sys; from pathlib import Path; from orch import addons, sandbox; import os; "
        "addons.real_home = lambda: Path(os.environ['HOME']); "
        "sandbox.set_value(Path(sys.argv[1]), 'sandbox.mode', 'on', True)",
        str(ws),
    )
    path = next((ws / ".orch/tickets").glob(f"{commands.order_ticket(ws, order)['id']}.json"))
    was = path.read_text(encoding="utf-8")
    t = json.loads(was)
    said = {
        "answer": "Start",
        "answered_by": "human:test",
        "via": "cli",
        "answered_at": "2026-12-29T10:00:00Z",
    }
    next(x for x in t["questions"] if x["id"] == q).update(said)
    path.write_text(json.dumps(t), encoding="utf-8")
    assert not started()
    path.write_text(was, encoding="utf-8")
    argv = [str(real_orch), "answer", order, q, "Start", "--by", "human:test"]
    subprocess.run(argv, cwd=ws, capture_output=True, timeout=60, check=True)
    assert started()

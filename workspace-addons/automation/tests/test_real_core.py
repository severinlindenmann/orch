"""ORCH-4929: the automation loop with the real orch behind it (every other test here stands on FAKE_ORCH) and the
scripted fake agent of the end-to-end tests. Two tickets whose time came: on a busy computer none starts and both
wait in line; once it is quiet one works at a time, the other waits and starts by itself, and each does its work."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import time
import venv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from orch_automation.loop import Scheduler

REPO = Path(__file__).resolve().parents[3]
CORE = REPO / "workspace" / "src"
AGENT = REPO / "e2e" / "fixtures" / "generic-agent" / "agent.py"
pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="the launcher and the fake agent are started by a shell"
)

# the real orch; `load` next to it is the computer's load as this orch reads it
LAUNCHER = """#!{py}
import os
f = {load!r}
if os.path.exists(f):
    n = float(open(f).read()) * (os.cpu_count() or 1)
    os.getloadavg = lambda: (n, n, n)
from orch.cli import main
raise SystemExit(main())
"""


@pytest.fixture
def folder():
    """A new folder under ~/.orch-test, removed by its path: orch started as a program takes no home elsewhere."""
    import pwd

    base = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".orch-test"
    base.mkdir(exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="automation-", dir=base))
    yield d
    (d / "go").touch()  # a helper still waiting may end now
    end = time.monotonic() + 30
    while (left := _at_work(d)) and time.monotonic() < end:
        time.sleep(0.2)
    shutil.rmtree(d, ignore_errors=True)
    assert not left, f"still at work after the test: {left}"


def _at_work(folder: Path) -> list[str]:
    """The programs started from this folder (its Python, orch and agent.sh) that have not ended yet: one that
    still writes would bring the removed folder back."""
    out = subprocess.run(["ps", "-axo", "pid=,args="], capture_output=True, text=True, check=True).stdout
    return [x.strip() for x in out.splitlines() if str(folder) in x]


def _installed(folder: Path) -> str:
    """The Python of a small environment that has orch in it, as an install has: a helper's own process starts
    isolated (`python -I -P -m orch`) and reads no PYTHONPATH."""
    venv.create(folder / "py", with_pip=False, symlinks=True)
    (site,) = (folder / "py").glob("lib/python*/site-packages")
    here = {sysconfig.get_path("purelib"), sysconfig.get_path("platlib")}
    (site / "orch-under-test.pth").write_text("\n".join([str(CORE), *here]) + "\n")
    return str(folder / "py" / "bin" / "python")


@pytest.fixture
def real(folder, monkeypatch, isolated_orch_home):
    """(workspace, orch(...), load file, agent log) of a real workspace with the fake agent as its helper."""
    root, bin_ = folder / "ws", folder / "bin"
    root.mkdir()
    bin_.mkdir()
    launcher, load, log = bin_ / "orch", folder / "load", folder / "agent.log"
    launcher.write_text(LAUNCHER.format(py=_installed(folder), load=str(load)))
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("ORCH_HOME", str(folder / "home"))
    monkeypatch.setenv("ORCH_BIN", str(launcher))
    monkeypatch.setenv("ORCH_CMD", str(launcher))  # the fake agent's orch
    monkeypatch.setenv("ORCH_TEST_AGENT_LOG", str(log))
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_), "/usr/bin", "/bin"]))  # no agent tool, no tmux
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    for k in ("ORCH_RUN", "ORCH_AGENT", "ORCH_TICKET"):
        monkeypatch.delenv(k, raising=False)

    def orch(*args):
        p = subprocess.run(
            [str(launcher), *args], cwd=root, capture_output=True, text=True, timeout=60, check=False
        )
        assert p.returncode == 0, (args, p.stdout[-500:], p.stderr[-800:])
        return p.stdout

    orch("init")
    # it stays at work until the file `go` is there, so the second ticket surely meets a helper at work
    wait = f"i=0; while [ ! -e {shlex.quote(str(folder / 'go'))} ] && [ $i -lt 300 ]; do sleep 0.2; i=$((i+1)); done"
    script = folder / "agent.sh"
    script.write_text(
        f'#!/bin/sh\n{wait}\nexec {shlex.quote(sys.executable)} {shlex.quote(str(AGENT))} "$@"\n'
    )
    orch("config", "agent", "add", "fake", "--command", f"sh {shlex.quote(str(script))} {{prompt}}")
    orch("config", "agent", "fake")
    orch("config", "set", "workspace.auto_max", "1")
    return root, orch, load, log


def _ticket(root, tid):
    return json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_text())


def test_due_work_waits_for_a_busy_computer_then_runs_one_after_the_other(real, monkeypatch):
    root, orch, load, log = real
    now = datetime.now(UTC)
    tids = []
    for name in ("First", "Second"):
        t = json.loads(orch("ticket", "new", name, "--json"))["id"]
        orch("check", "add", t, "Do the work")
        orch("wait", t, "--until", (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        tids.append(t)
    loop = Scheduler(root)
    assert loop.tick(now) == []  # not due yet

    due = now + timedelta(hours=1, minutes=1)
    load.write_text("2")  # per core: over orch's own limit, a person's start would still go
    assert loop.tick(due) == [] and not log.exists()
    for t in tids:
        assert "the computer is busy (load" in orch("run", "status", t)

    load.write_text("0.1")
    monkeypatch.setenv("ORCH_NO_LOAD_HOLD", "1")  # the helper's own process reads this computer's real load
    orch("run", "tend")
    held = [t for t in tids if "1 helper is working at once" in orch("run", "status", t)]
    assert len(held) == 1  # one works, the other says why it waits
    assert not log.exists() and orch("run", "tend").count("started from the line") == 0
    (root.parent / "go").touch()

    end = time.monotonic() + 60
    while time.monotonic() < end and not all(
        c.get("done") for t in tids for c in _ticket(root, t)["checklist"]
    ):
        loop.tick(due)
        time.sleep(0.5)
    for t in tids:
        (check,) = _ticket(root, t)["checklist"]
        assert check["done"] and check["evidence"], (t, log.read_text())
    prompts = [x for x in log.read_text().splitlines() if x.startswith("prompt:")]
    assert len(prompts) == 2 and all(any(t in p for p in prompts) for t in tids)  # each started once

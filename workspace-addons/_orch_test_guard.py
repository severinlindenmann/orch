"""Shared by every add-on test tree (imported from each tests/conftest.py): no test may touch the real user's
~/.orch-tool, or the real workspace the run was started from (workspace/tests/workspace_guard.py).

* `isolated_orch_home` (autouse): HOME/USERPROFILE and ORCH_HOME point into a private temp folder and
  ORCH_HOME_STRICT=1 for EVERY test (an unset ORCH_HOME is then an error, never a fallback to the real folder).
  A test that wants its own ORCH_HOME sets it afterwards.
* `check_real_home` (called from pytest_sessionfinish): the real ~/.orch-tool must look the same after the session (listing, size, content
  hash); anything that changed fails the session and is named. Read only, controller process only.
  It also boots out every services job (launchd / systemd --user) whose files lie under the session's temp folder and
  deletes its plist or unit, then fails the session naming it: a job of a deleted test home keeps running in the
  account otherwise (ORCH-3334, workspace/tests/svc_guard.py). And it stops every program a test left running
  (a child of the test process, or one naming the session's temp folder) and fails the session
  (ORCH-4072, workspace/tests/proc_guard.py).
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import sys
from pathlib import Path

import pytest

# the core's guard against starting a real agent tool (one implementation, workspace/tests/agent_guard.py)
_spec = importlib.util.spec_from_file_location(
    "orch_agent_guard", Path(__file__).resolve().parents[1] / "workspace" / "tests" / "agent_guard.py"
)
agent_guard = sys.modules.get("orch_agent_guard") or importlib.util.module_from_spec(_spec)
if "orch_agent_guard" not in sys.modules:
    sys.modules["orch_agent_guard"] = agent_guard
    _spec.loader.exec_module(agent_guard)
agent_guard.hide_process_wide()
# no test starts the workspace's permanent process by the way (orch.resident); its own tests take this away
os.environ["ORCH_NO_RESIDENT"] = "1"

_proc_spec = importlib.util.spec_from_file_location(
    "orch_proc_guard", Path(__file__).resolve().parents[1] / "workspace" / "tests" / "proc_guard.py"
)
proc_guard = sys.modules.get("orch_proc_guard") or importlib.util.module_from_spec(_proc_spec)
if "orch_proc_guard" not in sys.modules:
    sys.modules["orch_proc_guard"] = proc_guard
    _proc_spec.loader.exec_module(proc_guard)

_svc_spec = importlib.util.spec_from_file_location(
    "orch_svc_guard", Path(__file__).resolve().parents[1] / "workspace" / "tests" / "svc_guard.py"
)
svc_guard = sys.modules.get("orch_svc_guard") or importlib.util.module_from_spec(_svc_spec)
if "orch_svc_guard" not in sys.modules:
    sys.modules["orch_svc_guard"] = svc_guard
    _svc_spec.loader.exec_module(svc_guard)

_ws_spec = importlib.util.spec_from_file_location(
    "orch_workspace_guard", Path(__file__).resolve().parents[1] / "workspace" / "tests" / "workspace_guard.py"
)
workspace_guard = sys.modules.get("orch_workspace_guard") or importlib.util.module_from_spec(_ws_spec)
if "orch_workspace_guard" not in sys.modules:
    sys.modules["orch_workspace_guard"] = workspace_guard
    _ws_spec.loader.exec_module(workspace_guard)
workspace_guard.start()  # ORCH-4788: a helper's ORCH_ROOT never reaches a test, writes there are refused


def _real_home() -> Path:
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        return Path.home()


def _watched_home(real: Path) -> Path:
    """The real home, or ORCH_TEST_GUARD_ONLY's inside the local check of a merge queue group (a throwaway
    HOME with ORCH_HOME_STRICT=1, while the production orch on the same Mac keeps writing the real home;
    ORCH-1180).
    Honoured only with ORCH_HOME_STRICT=1 and a folder under <real home>/.orch-test (same rule as
    workspace/tests/conftest.py guard_only_home)."""
    only = os.environ.get("ORCH_TEST_GUARD_ONLY")
    if not only or os.environ.get("ORCH_HOME_STRICT") != "1":
        return real
    try:
        p, top = Path(only).resolve(strict=True), (real / ".orch-test").resolve(strict=True)
    except (OSError, RuntimeError):
        return real
    return p if p.is_dir() and p != top and p.is_relative_to(top) else real


_REAL_TOOL_HOME = _watched_home(_real_home()) / ".orch-tool"


def snapshot(base: Path = _REAL_TOOL_HOME) -> dict:
    """{path: (size, sha256) | "dir" | None} of everything under `base` (read only)."""
    out: dict = {}
    if not base.exists():
        return out
    for p in (base, *base.rglob("*")):
        try:
            if p.is_dir() and not p.is_symlink():
                out[str(p)] = "dir"
            else:
                out[str(p)] = (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
        except OSError:
            out[str(p)] = None
    return out


_AT_START = snapshot()


def diff(before: dict, after: dict) -> list[str]:
    return [
        f"{k}: {'removed' if k not in after else 'created' if k not in before else 'changed'}"
        for k in sorted(set(before) | set(after))
        if before.get(k) != after.get(k)
    ]


@pytest.fixture(autouse=True)
def isolated_orch_home(tmp_path_factory, monkeypatch):
    fake = tmp_path_factory.mktemp("realhome")
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("USERPROFILE", str(fake))
    monkeypatch.setenv("ORCH_HOME", str(fake / "toolhome"))  # under the faked home = a trusted folder
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    monkeypatch.setenv("ORCH_NO_DETACHED_CLEAN", "1")  # no clean-up that outlives its test
    if "orch.addons" in sys.modules:
        monkeypatch.setattr(sys.modules["orch.addons"], "real_home", lambda: fake)
    if "orch.adapters" in sys.modules:
        agent_guard.wrap_find_binary(sys.modules["orch.adapters"])
    agent_guard.apply(monkeypatch, fake)  # never a real agent tool here (one unpacks ~350 MB per start)
    workspace_guard.hits()
    yield
    if real := workspace_guard.hits():
        pytest.fail("; ".join(real))
    bad = agent_guard.check(fake)
    if bad:
        pytest.fail(f"this test reached a real agent tool: {bad}. Stub it (a fake program on PATH).")


def check_real_home(session) -> None:
    """Call from pytest_sessionfinish (a conftest that has its own defines it and calls this)."""
    factory = getattr(session.config, "_tmp_path_factory", None)
    # every process: programs a test left running (ORCH-4072: 53 Monitor loops of temp workspaces)
    proc_guard.check(session, [factory.getbasetemp()] if factory else [])
    if hasattr(session.config, "workerinput"):  # xdist worker: the controller checks the rest
        return
    left = agent_guard.sweep(factory.getbasetemp()) if factory else []
    if left:
        print(f"\nREAL agent tool ran in the tests, removed what it unpacked: {left}", file=sys.stderr)
        session.exitstatus = 1
    jobs = svc_guard.sweep([factory.getbasetemp()]) if factory else []
    if jobs:
        print(
            f"\nA test left services jobs in the account (booted out, files removed): {jobs}. "
            "Remove them in the test's own clean-up.",
            file=sys.stderr,
        )
        session.exitstatus = 1
    changed = diff(_AT_START, snapshot())
    if changed:
        print(
            "\nREAL ~/.orch-tool CHANGED during the test session:\n  " + "\n  ".join(changed), file=sys.stderr
        )
        session.exitstatus = 1


def page_tests(tests: Path) -> list[Path]:
    """The page tests of an add-on (its own *.test.js files), for a parametrized test that calls `run_page_test`:
    so they run wherever the add-on's Python tests run, a new file too (ORCH-6577)."""
    return sorted(p for p in tests.iterdir() if p.name.endswith((".test.js", ".test.mjs", ".test.cjs")))


def run_page_test(file: Path) -> None:
    """One page test file with node. A computer without node skips it; a check on GitHub never does."""
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        assert not os.environ.get("CI"), "node is missing on this runner, so no page test would run"
        pytest.skip("node is not installed")
    out = subprocess.run(
        [node, "--test", str(file)], check=False, capture_output=True, encoding="utf-8", timeout=120
    )
    assert out.returncode == 0, out.stdout + out.stderr


# Starts a server's real command and hands the stop signal to one of its side threads, as Linux does now and
# then while that thread starts a program (ORCH-6498). Sent once the main thread stayed at one place for 1.5 s.
_SIDE_STOP = """
import runpy, signal, sys, threading, time
def side(main=threading.main_thread().ident):
    at, since = None, time.monotonic()
    while time.monotonic() - since < 1.5:
        time.sleep(0.05)
        f = sys._current_frames().get(main)
        now = (id(f), f and f.f_lasti)
        if now != at:
            at, since = now, time.monotonic()
    print("side thread got the stop signal", flush=True)
    signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
    time.sleep(3600)
threading.Thread(target=side, daemon=True).start()
sys.argv = sys.argv[1:]
runpy.run_module(sys.argv[0], run_name="__main__")
"""


def assert_ends_on_a_side_stop(module: str, root: Path, *args: str) -> None:
    """`python -m <module> <args>` ends at once, and well, when the stop signal lands on a side thread."""
    import subprocess

    # a list that cannot be read counts as "still on" for a running server: no add-on has to be installed
    (root / ".orch" / "addons.json").write_text("{", encoding="utf-8")
    env = {**os.environ, "ORCH_ROOT": str(root), "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    with subprocess.Popen(
        [sys.executable, "-c", _SIDE_STOP, module, *args],
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as p:
        out = []
        try:
            for line in p.stdout:  # ends with the server, too: then the last assert shows what it said
                out.append(line)
                if line.startswith("side thread got"):
                    break
            try:
                code = p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                code = "still running after 5 s"
        finally:
            p.kill()
    assert (code, any(x.startswith("side thread got") for x in out)) == (0, True), "".join(out)[-2000:]

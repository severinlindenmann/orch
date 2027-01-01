import contextlib
import hashlib
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import agent_guard
import ci_parts
import proc_guard
import pytest
import svc_guard
import workspace_guard

from orch import adapters, addons, addons_tested, cli, winfinish

# never the real claude/codex/copilot, from collection on (a real copilot unpacks ~350 MB into a test's home)
agent_guard.hide_process_wide()
agent_guard.wrap_find_binary(adapters)


def _own_new_files_as_this_user() -> None:
    """Windows, elevated (the CI runner, an admin SSH session): Windows makes the Administrators group the
    owner of every new file and folder, and orch rightly refuses an orch folder owned by another account. Make
    this process (and the children that inherit its token) own what it creates, as in a normal session."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    adv.OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    adv.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    adv.SetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    tok = ctypes.c_void_p()
    # TOKEN_QUERY | TOKEN_ADJUST_DEFAULT
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8 | 0x80, ctypes.byref(tok)):
        return
    try:
        n = wintypes.DWORD(0)
        adv.GetTokenInformation(tok, 1, None, 0, ctypes.byref(n))  # TokenUser: ask the size
        buf = ctypes.create_string_buffer(n.value)
        if not adv.GetTokenInformation(tok, 1, buf, n, ctypes.byref(n)):
            return
        owner = ctypes.c_void_p(ctypes.c_void_p.from_buffer(buf).value)  # TOKEN_OWNER {PSID} = the user's SID
        adv.SetTokenInformation(tok, 4, ctypes.byref(owner), ctypes.sizeof(owner))  # TokenOwner
    finally:
        k32.CloseHandle(tok)


_own_new_files_as_this_user()
_REAL_HOME_FN = addons.real_home  # the true one, before any test fakes it


def _bind_without_dns(self):
    """http.server's bind looks the host name up in DNS for a field nothing reads; on the macOS CI runners the
    first lookup in each process took 35 s (ORCH-260). Test servers skip it."""
    socketserver.TCPServer.server_bind(self)
    self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]


http.server.HTTPServer.server_bind = _bind_without_dns
_TRACE_LOG = addons._trace_log_path()  # the true fallback trace file (temp folder), before any test fakes it
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


def guard_only_home(real: Path) -> Path:
    """The home whose orch folder the guard watches: the real account home, or ORCH_TEST_GUARD_ONLY's.
    The local check of a merge queue group (scripts/check-commit.sh) runs the suites with a throwaway HOME and
    ORCH_HOME_STRICT=1 on a Mac where the production orch keeps writing the real home (health.json,
    github-writes.jsonl), so watching the real home there fails every green run (ORCH-1180). It sets
    ORCH_TEST_GUARD_ONLY to its throwaway home; CI after the merge keeps watching the real home. Honoured
    only with ORCH_HOME_STRICT=1 and a folder under <real home>/.orch-test; any other value is ignored."""
    only = os.environ.get("ORCH_TEST_GUARD_ONLY")
    if not only or os.environ.get("ORCH_HOME_STRICT") != "1":
        return real
    try:
        p, top = Path(only).resolve(strict=True), (real / ".orch-test").resolve(strict=True)
    except (OSError, RuntimeError):
        return real
    return p if p.is_dir() and p != top and p.is_relative_to(top) else real


def _guard_bases() -> list[Path]:
    """The orch homes the guard watches: the real account home (getpwuid; inside the local check its
    throwaway home, guard_only_home), plus ORCH_TEST_GUARD_HOME's when set (only tests/test_session_guard.py
    sets it). The override adds a location, never replaces."""
    bases = [guard_only_home(_REAL_HOME_FN()) / ".orch-tool"]
    extra = os.environ.get("ORCH_TEST_GUARD_HOME")
    if extra:
        bases.append(Path(extra) / ".orch-tool")
    return bases


def _snapshot_real_tool_home():
    """{path: (size, sha256, mtime_ns)} of the watched orch homes (read only); and the fallback trace lines
    (from the temp trace file: orch never writes the trace into the real home). A path that can not be read
    maps to None."""
    files, trace = {}, []
    for base in _guard_bases():
        _snapshot_one(base, files)
    try:
        if _TRACE_LOG.is_file() and not _TRACE_LOG.is_symlink():
            trace = _TRACE_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        pass
    return files, trace


def _snapshot_one(base: Path, files: dict) -> None:
    if base.exists():
        for p in (base, *base.rglob("*")):
            try:
                if p.is_dir() and not p.is_symlink():
                    files[str(p)] = "dir"  # a folder's mtime moves with its contents, which are checked
                    continue
                st = p.stat()
                digest = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
                files[str(p)] = (st.st_size, digest, st.st_mtime_ns)
            except OSError:
                files[str(p)] = None


_REAL_AT_START, _TRACE_AT_START = _snapshot_real_tool_home()
_PYTEST_TMP = Path(tempfile.gettempdir()).resolve()

# no test starts the workspace's permanent process by the way (orch.resident); its own tests take this away
os.environ["ORCH_NO_RESIDENT"] = "1"
workspace_guard.start()  # the helper's ORCH_ROOT and friends are gone; writes into its workspace are refused


def _outer_guard(found: Path, how: str) -> Path:
    if found in workspace_guard.outer:
        workspace_guard.refuse(f"orch resolved {found} ({how})")
    return found


@pytest.fixture(autouse=True, scope="session")
def _never_the_outer_workspace():
    """Every root lookup (cli._find_root, history.here) that lands on the workspace this run started from
    fails the test (pytest.fail is a BaseException: no `except Exception` in orch swallows it)."""
    from orch import history

    find, here = cli._find_root, history.here
    cli._find_root = lambda: _outer_guard(find(), "workspace root")
    history.here = lambda: _outer_guard(here(), "workspace of this command")
    yield
    cli._find_root, history.here = find, here


@pytest.fixture(autouse=True)
def _nothing_refused_was_swallowed():
    workspace_guard.hits()
    yield
    if bad := workspace_guard.hits():
        pytest.fail("; ".join(bad))


def _ours(line: dict) -> bool:
    """A trace line written by this pytest session or its children: its pid or ppid is in this session's
    registry (the controller and every xdist worker register theirs). By pid only: a path prefix would blame
    this run for a parallel session's lines (shared pytest-of-<user> folder)."""
    reg = os.environ.get("ORCH_TEST_SESSION_PIDS")
    if not reg or not Path(reg).exists():
        return False
    pids = {int(x) for x in Path(reg).read_text().split() if x.isdigit()}
    return line.get("pid") in pids or line.get("ppid") in pids


def pytest_addoption(parser):
    ci_parts.addoption(parser)


def pytest_collection_modifyitems(config, items):
    ci_parts.select_part(config, items)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    ci_parts.judge(item, outcome.get_result())


def pytest_configure(config):
    ci_parts.configure(config)
    reg = os.environ.get("ORCH_TEST_SESSION_PIDS")
    if not reg:  # the controller (or a plain run) makes the registry; xdist workers inherit the variable
        fd, reg = tempfile.mkstemp(prefix="orch-test-pids-")
        os.close(fd)
        os.environ["ORCH_TEST_SESSION_PIDS"] = reg
    with open(reg, "a") as f:
        f.write(f"{os.getpid()}\n")


@pytest.fixture(autouse=True)
def _computer_started_long_ago(monkeypatch):
    """A test machine that just started would make every dead helper one that a restart cut (ORCH-6868)."""
    from orch import boot

    monkeypatch.setattr(boot, "boot_time", lambda: 1)


@pytest.fixture(autouse=True)
def _no_source_catalog(monkeypatch):
    """orch update asks the source which add-ons the new orch ships (addons._fetch_source_catalog, a network
    read for a GitHub source): never from a test. None = unknown, the running orch's own catalog is used."""
    monkeypatch.setattr(addons, "_fetch_source_catalog", lambda r, at: None)
    monkeypatch.setattr(addons_tested, "_fetch_tested", lambda r, at: None)  # the same
    addons._source_catalog_cache.clear()
    addons_tested._tested_cache.clear()
    yield
    addons._source_catalog_cache.clear()
    addons_tested._tested_cache.clear()


@pytest.fixture(autouse=True)
def _own_debug_log_limit():
    """The debug log takes 1200 events a minute per process. Many tests share one process, so a busy minute of
    the ones before left none for a test that reads its own event back."""
    from orch import diag

    diag._rate.clear()


@pytest.fixture(autouse=True)
def _tmux_only_on_path(monkeypatch):
    """runs_live.tmux_bin also looks in the folders a person's tmux sits in (Homebrew on a Mac): a test that
    hides tmux by patching shutil.which must not find it there. The tests of that look set the folders."""
    from orch import runs_live

    monkeypatch.setattr(runs_live, "TMUX_DIRS", ())


@pytest.fixture(autouse=True)
def _no_own_terminal_host(request, monkeypatch):
    """On Windows orch's own terminal host stands in for tmux (ORCH-2483), so a test that hides tmux by
    patching shutil.which would still get a live session there, and a real host process with it. Off by
    default, as tmux's folders above; the host's own tests (test_ptyhost.py) run the real one."""
    if request.module.__name__.endswith("test_ptyhost"):
        return
    from orch import runs_live

    monkeypatch.setattr(runs_live, "builtin_host", lambda: False)


@pytest.fixture(autouse=True)
def _helpers_end_with_their_test(monkeypatch):
    """A helper's program goes on for a moment after its ticket is free (its output, its session). A test that
    waits for the ticket only left it running, and at the end of a session the leftover check then failed the
    whole run (ORCH-6169). Every helper this test started here is waited for, and stopped if it stays."""
    from orch import runs

    started = []
    real = runs.set_process

    def noted(root, tid, run, pid, **fields):
        started.append(pid)
        return real(root, tid, run, pid, **fields)

    monkeypatch.setattr(runs, "set_process", noted)
    yield
    proc_guard.end_own(started)


@pytest.fixture(autouse=True)
def _no_real_background_band(request, monkeypatch):
    """normalprio.low reads the kernel priority of a pid. Tests fake running services with made-up pids
    (100, 4242): on a Mac one of them can be a real process in the background band, and the update would then
    restart that add-on too (red develop a218ca57, ORCH-3667). Nobody is in the band by default; the tests of
    the band set normalprio.low themselves, test_normalprio.py reads the real one."""
    if request.module.__name__.endswith("test_normalprio"):
        return
    from orch import normalprio

    monkeypatch.setattr(normalprio, "low", lambda pid: False)


@pytest.fixture(autouse=True)
def _unsigned_let_in_for_older_tests(request, monkeypatch):
    """Unsigned messages from workspaces are refused by default (ORCH-2764). Most tests hand over plain
    messages from a fake peer: for them the default is off; the tests of the default (marked
    unsigned_refused_default) keep it on."""
    if request.node.get_closest_marker("unsigned_refused_default"):
        return
    from orch import msgtrust

    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", False)


@pytest.fixture(autouse=True)
def _tickets_without_init(request, monkeypatch):
    """`orch ticket new` refuses a folder where `orch init` never ran (ORCH-4888). Most tests make tickets in
    a bare folder, without the skill and agent files init writes: for them the check is off; the tests of the
    refusal (marked real_setup_check) keep it on. Child processes always have it on."""
    if request.node.get_closest_marker("real_setup_check"):
        return
    monkeypatch.setattr(cli, "_needs_setup", lambda root: False)


@pytest.fixture(autouse=True)
def _no_bundled_catalogue(request, monkeypatch):
    """The bundled manifests of the shipped add-ons (shipped_addons.json) would list six not-installed
    add-ons in every `addon list` of a test without a source folder. Off by default; the catalogue tests
    (marked real_bundle) use the real bundle."""
    if request.node.get_closest_marker("real_bundle"):
        return
    monkeypatch.setattr(addons, "bundled_manifests", lambda: {})


@pytest.fixture(autouse=True)
def _fresh_git_answers():
    """harness keeps git's "is this a work tree" answers while the repository files are unchanged; a test that
    fakes git must never meet an answer an earlier test left."""
    from orch import harness

    harness._REV_PARSE.clear()
    harness._TRACKED_SEEN.clear()
    yield
    harness._REV_PARSE.clear()
    harness._TRACKED_SEEN.clear()


@pytest.fixture(autouse=True)
def _no_secret_commands_on_windows(monkeypatch):
    """Windows: orch secret commands that start programs refuse there by design (secretrun.WINDOWS, "not on
    Windows yet"). A test that reaches that refusal is skipped with that reason instead of failing. A test of
    the refusal itself sets secretrun._windows on its own and still runs."""
    if os.name != "nt":
        return
    from orch import secretrun

    def _skip():
        pytest.skip("orch secret commands that start programs are not available on Windows yet")

    monkeypatch.setattr(secretrun, "_windows", _skip)


@pytest.fixture(autouse=True)
def _strict_orch_home(monkeypatch, tmp_path_factory):
    """Every test: a faked real home with its own ORCH_HOME (a test that never asked for `proj` used to write
    the real ~/.orch-tool/addons.json: ORCH_HOME unset = real folder); untrusted ORCH_HOME = error."""
    fake = tmp_path_factory.mktemp("realhome")
    monkeypatch.setattr(addons, "real_home", lambda: fake)
    monkeypatch.setenv("ORCH_HOME", str(fake / "toolhome"))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    monkeypatch.setenv("ORCH_UPDATE_WAIT", "0")  # a live update marker refuses at once (ORCH-3398)
    # a busy test machine never decides whether background work starts (procs.bg_busy; test_power_limit.py
    # checks the back-off with a faked load). Not ORCH_NO_LOAD_HOLD: test_busy_check.py needs that one unset.
    from orch import procs

    monkeypatch.setattr(procs, "_load_per_core", lambda: None)
    # a test that turns the fallback trace on writes its own file, never the shared one in the temp folder
    trace = tmp_path_factory.mktemp("trace") / "orch-fallback-trace.log"
    monkeypatch.setattr(addons, "_trace_log_path", lambda: trace)
    monkeypatch.delenv("ORCH_TRACE_FALLBACKS", raising=False)  # the opt-in of a dev shell: tests turn it on
    # children and Path.home()/expanduser fallbacks must not find the real home through $HOME either
    monkeypatch.setenv("HOME", str(fake))
    monkeypatch.setenv("USERPROFILE", str(fake))
    # never the real claude/codex/copilot: a real copilot unpacks ~350 MB into this fake home on every start
    agent_guard.apply(monkeypatch, fake)
    yield
    bad = agent_guard.check(fake)
    if bad:
        pytest.fail(f"this test reached a real agent tool: {bad}. Stub it (a fake program on PATH).")


def pytest_sessionfinish(session, exitstatus):
    """Read-only guard, run by the controller only. The real ~/.orch-tool must look the same after the run:
    any file that changed fails the session (the message says: content changed, or only touched). New fallback
    trace lines are printed; they fail the session when they come from this session's own processes, and only
    warn when a foreign process wrote them. Every process (workers too): programs a test left running are
    stopped and fail the session (ORCH-4072)."""
    factory = getattr(session.config, "_tmp_path_factory", None)
    controller = not hasattr(session.config, "workerinput")
    if controller:
        # the workers are gone and the last line of dots is not ended yet: without a word a long run looked
        # hung at 99% for minutes (ORCH-6984)
        print("\nall tests ran, checking what they left behind", file=sys.stderr, flush=True)
    began = time.monotonic()
    proc_guard.check(session, [factory.getbasetemp()] if factory else [])
    if not controller:
        return
    left = agent_guard.sweep(factory.getbasetemp()) if factory else []
    if left:  # a child process ran a real copilot with a test's home (removed now)
        print(f"\nREAL agent tool ran in the tests, removed what it unpacked: {left}", file=sys.stderr)
        session.exitstatus = 1
    jobs = svc_guard.sweep([factory.getbasetemp()]) if factory else []
    if jobs:  # a services job of a test home stays loaded in the account after the home is gone (ORCH-3334)
        print(
            f"\nA test left services jobs in the account (booted out, files removed): {jobs}", file=sys.stderr
        )
        session.exitstatus = 1
    stray = stray_tmux(str(_REAL_HOME_FN() / ".orch-test" / "pytest-page-"))
    if stray:  # a page test left an agent session behind: fail the run (hard), name the sockets
        print(f"\nSTRAY orch tmux servers from this suite: {stray}", file=sys.stderr)
        session.exitstatus = 1
    files, trace = _snapshot_real_tool_home()
    bad = False
    # ORCH_TEST_GUARD=warn: a changed file only warns. For the merge queue's precheck
    # (ORCH-545, scripts/ci_light.py --rules): it runs on the computer whose own orch
    # writes ~/.orch-tool all the time, so a change there says nothing about the tests;
    # their HOME and ORCH_HOME are a throw-away folder anyway. CI never sets it.
    warn = os.environ.get("ORCH_TEST_GUARD") == "warn"
    for k in sorted(set(files) | set(_REAL_AT_START)):
        before, after = _REAL_AT_START.get(k), files.get(k)
        if before != after:
            kind = (
                "content changed"
                if (before and after and before[:2] != after[:2])
                else "only touched or (re)created/removed"
            )
            print(
                f"\nREAL ~/.orch-tool CHANGED: {k}: {kind}" + (" (warning only)" if warn else ""),
                file=sys.stderr,
            )
            bad = bad or not warn
    new = [x for x in trace if x not in _TRACE_AT_START]
    for raw in new:
        try:
            line = json.loads(raw)
        except ValueError:
            line = {}
        ours = _ours(line)
        print(
            f"\nREAL ~/.orch-tool fallback trace ({'THIS SESSION' if ours else 'foreign process'}): {raw}",
            file=sys.stderr,
        )
        bad = bad or ours
    if bad:
        session.exitstatus = 1
    reg = os.environ.get("ORCH_TEST_SESSION_PIDS")
    if reg and os.path.basename(reg).startswith("orch-test-pids-"):
        try:
            os.unlink(reg)  # exact path made in pytest_configure
        except OSError:
            pass
    print(f"leftover check done in {time.monotonic() - began:.0f} s", file=sys.stderr, flush=True)


@pytest.fixture(autouse=True)
def _attended_by_default(monkeypatch):
    """pytest's stdin is never a terminal: tests speak as the person at a terminal unless they say otherwise;
    the unattended ones set tickets.attended to False (ORCH-2108)."""
    from orch import tickets as _tickets

    monkeypatch.setattr(_tickets, "attended", lambda: True)


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    for k in list(os.environ):
        if k.startswith("CODEX_"):
            monkeypatch.delenv(k)
    for k in set(os.environ) - set(adapters.human_environ(os.environ)) - set(adapters.RUN_ENV):
        monkeypatch.delenv(k)  # any other tool orch knows (a test run inside Copilot)
    fake_home = tmp_path.parent / f"{tmp_path.name}_home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setattr(addons, "real_home", lambda: fake_home)
    monkeypatch.setenv("ORCH_HOME", str(fake_home / "orchhome"))
    # an agent tool's own settings (a live start marks the folder trusted there): never the real ones
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(fake_home))
    # Windows finishes add-on installs and updates in a background process (winfinish), which tests can not
    # wait for: they run the same steps in the command itself, as on other systems. test_winfinish.py covers
    # the background path (it sets needed() itself), the Windows e2e flows cover it for real.
    monkeypatch.setattr(winfinish, "needed", lambda: False)
    # An answer starts the asking agent again (fb9). Only the tests that set up a fake agent let that happen
    # (fixture `auto_resume`); anywhere else it would start the real agent tool found on this machine.
    from orch import runs_live, tickets

    monkeypatch.setattr(runs_live, "resume_after_answer", lambda *a, **k: None)
    # ORCH-2510: a test run inside an agent tool (Claude Code) must not note that tool as a live session
    # holding the test's tickets; test_helper_routing.py sets the agent process itself.
    from orch import holders

    monkeypatch.setattr(holders, "agent_process", lambda tool, table=None: None)
    # An answer command hands that start to a detached `orch run _resume` (runs_live.resume_soon); tests run
    # it in-process, through the (stubbed) resume_after_answer above. test_cli_review.py checks the detached
    # path.
    monkeypatch.setattr(
        runs_live,
        "resume_soon",
        lambda root, tid, qid, by: runs_live.resume_after_answer(
            root, tid, next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid), by
        ),
    )
    # `orch needs` may start a detached look at a ticket's pull request (stuck.py): never the real GitHub
    monkeypatch.setenv("ORCH_NO_PULL_LOOK", "1")
    monkeypatch.setenv("ORCH_NO_HEALTH_CHECK", "1")  # never the real tool logins (test_health.py checks it)
    return tmp_path


@pytest.fixture
def collect_claude(proj):
    module = adapters.collector("claude", proj)
    assert module is not None
    return module


@pytest.fixture
def queue_manifest(monkeypatch, proj):
    """The real provider contract/reader, running only against the temporary workspace."""
    folder = CONTRACTS.parent / "workspace-addons" / "pull-requests"
    manifest = addons.folder_manifest(folder)
    sources = [folder / "src", CONTRACTS.parent / "workspace" / "src"]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(map(str, sources)))
    monkeypatch.setattr(addons, "discover", lambda: {manifest["name"]: manifest})
    return manifest


@pytest.fixture
def queue_on(queue_manifest, monkeypatch):
    monkeypatch.setattr(addons, "active", lambda root: {queue_manifest["name"]: {}})
    return queue_manifest


@pytest.fixture
def subprocess_home(proj, monkeypatch):
    """For tests that start `orch` as a child process: it cannot see the faked real_home, so ORCH_HOME must
    be a folder the child trusts too: a fresh one under ~/.orch-test (never ~/.orch-tool), removed by path."""
    import shutil
    import tempfile

    base = _REAL_HOME_FN() / ".orch-test"
    base.mkdir(exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="pytest-", dir=base))
    monkeypatch.setattr(addons, "real_home", _REAL_HOME_FN)
    monkeypatch.setenv("ORCH_HOME", str(d))
    yield d
    shutil.rmtree(d, ignore_errors=True)


_CHILD_TRUST = '''\
"""TEST-ONLY (tests/conftest.py child_trust): a child orch of the test suite uses its ORCH_HOME as the orch
home, like _legacy_trust does in the test process. Its workspace sits in pytest's temp folder, which the real
pairing refuses for a test install; without this the child cannot read its saved keys and evidence refuses."""
import os

if os.environ.get("ORCH_TEST_CHILD_TRUST") == "1" and os.environ.get("ORCH_HOME"):
    from pathlib import Path

    from orch import home as _orch_home
    from orch import winacl as _winacl

    def _test_home(root):
        home = Path(os.environ["ORCH_HOME"])
        home.mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
        _winacl.allow_home(home)
        return home

    _orch_home.guarded_home = _test_home
'''


@pytest.fixture
def child_trust(proj, tmp_path_factory, monkeypatch):  # after proj, which clears unknown env
    """For tests whose child processes (python -m orch, a fake agent that calls orch) write evidence: the
    child gets the same test home as _legacy_trust gives this process, through a sitecustomize.py on
    PYTHONPATH that only acts with ORCH_TEST_CHILD_TRUST=1. No product code has a switch for it. Returns the
    folder, for a test that builds its own PYTHONPATH."""
    d = tmp_path_factory.mktemp("childtrust")
    (d / "sitecustomize.py").write_text(_CHILD_TRUST, encoding="utf-8")
    old = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(d), *([old] if old else [])]))
    monkeypatch.setenv("ORCH_TEST_CHILD_TRUST", "1")
    return d


@pytest.fixture
def run(capsys):
    from orch import ticketindex

    def _run(*argv):
        ticketindex._KEPT.clear()  # a command is its own process: it knows only what the files say
        code = cli.main(list(argv))
        cap = capsys.readouterr()
        return code, cap.out, cap.err

    return _run


@pytest.fixture
def plant_raw(proj):
    """Put text straight into a ticket, past the scan: a ticket from before the scan (or one edited by hand)
    may hold a secret, and the views that go out must still hide it."""
    from orch import tickets

    def _plant(tid, **fields):
        t = tickets.load(proj, tid)
        t.update(fields)
        tickets.write(proj, t)

    return _plant


@pytest.fixture
def validate():
    import jsonschema

    schema = json.loads((CONTRACTS / "ticket.schema.json").read_text(encoding="utf-8"))
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())

    def _v(ticket):
        errs = sorted(v.iter_errors(ticket), key=lambda e: list(e.path))
        assert not errs, [f"{list(e.path)}: {e.message}" for e in errs]

    return _v


@pytest.fixture
def new_ticket(proj, run):
    def _n(title="Do the thing"):
        code, out, _ = run("ticket", "new", title, "--json", "--by", "human:tester")
        assert code == 0
        return json.loads(out)["id"]

    return _n


def turn_on(root, name):
    """`orch addon add <name> --yes` for the built-in publish/relay add-ons, output swallowed."""
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        addons.add(root, name, yes=True)


@pytest.fixture
def pub(proj, run):
    from fakes import make_publish

    turn_on(proj, "publish")
    srv = make_publish()
    yield srv
    srv.stop()


@pytest.fixture
def rel(proj, run):
    from fakes import make_relay

    turn_on(proj, "relay")
    srv = make_relay()
    yield srv
    srv.stop()


@pytest.fixture(autouse=True)
def _start_guard_off(request, monkeypatch):
    """Tests keep ORCH_HOME under pytest's temp folder, which the start-folder guard
    (adapters.check_start_folder) refuses for every agent. It is off here; tests of the guard itself
    ask for the real one with @pytest.mark.real_start_guard."""
    if request.node.get_closest_marker("real_start_guard"):
        return
    monkeypatch.setattr("orch.adapters.check_start_folder", lambda *a, **k: None)


LOAD_MODULES = ("test_busy_check", "test_tend", "test_power_limit", "test_helper_cap")  # they test the hold


@pytest.fixture(autouse=True)
def _quiet_machine_load(monkeypatch, request):
    """A start is held while the real machine is busy (runs_live.busy_words), so a test that starts a helper
    went red on a loaded computer. The load is fake and low here; a test of the load sets its own. An orch a
    test starts as its own process reads the real load (a start no person made waits over 1.25 per core,
    ORCH-2502): the test runners' switch turns that off for it, except in the modules that test the hold."""
    monkeypatch.setattr("os.getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)
    if request.module.__name__.rpartition(".")[2] not in LOAD_MODULES:
        monkeypatch.setenv("ORCH_NO_LOAD_HOLD", "1")


REAL_HOME_MODULES = (
    "test_secret_store",
    "test_install_kind",
    "test_winacl",
    "test_home",
)  # they test the home pairing itself


def ensure_keys(root):
    """TEST HELPER: the workspace's local id and key folder exist."""
    from orch import home as orch_home
    from orch.errors import Refused

    try:
        addons.workspace_id(root, create=True)
        orch_home.key_dir(root, create=True)
    except Refused:  # a folder a test install may not use (not under ~/.orch-test)
        pass


def key_file(root, create=True):
    """TEST HELPER: a 32-byte secret file `test.key` in the workspace key folder (rights 0600), made on
    first use. A loose or wrong-type file is never read: the protection resets and a new file is written."""
    import secrets

    from orch import home as orch_home
    from orch.errors import Refused

    d = orch_home.key_dir(root, create=create)
    f = d / "test.key"
    with orch_home._key_lock(d) if create else contextlib.nullcontext():
        try:
            try:
                raw = orch_home._read_guarded(f)
            except orch_home.LooseFile as e:
                orch_home.reset_protection(root, str(e))
                orch_home._write_private(f, secrets.token_hex(32) + "\n")
                raw = orch_home._read_guarded(f)
        except FileNotFoundError:
            if not create:
                raise Refused("There is no key here yet.") from None
            orch_home._write_private(f, secrets.token_hex(32) + "\n")
            raw = orch_home._read_guarded(f)
    return bytes.fromhex(raw.decode().strip())


def sign_done(root, tid, by="human:tester"):
    """TEST HELPER: a ticket becomes Done through a person's own Done (a plain status change)."""
    from orch import tickets

    return tickets.set_status(root, tid, "done", by)


@pytest.fixture(autouse=True)
def _legacy_trust(request, monkeypatch):
    """TEST-ONLY: these tests keep the workspace in pytest's temp folder, which the real pairing refuses (a
    test workspace must live under ~/.orch-test). Their orch home is the ORCH_HOME the fixture set. The
    pairing check itself is tested by test_home.py."""
    from orch import home as orch_home
    from orch import winacl
    from orch.errors import Refused

    def test_home(root):
        home = Path(os.environ["ORCH_HOME"]) if os.environ.get("ORCH_HOME") else None
        if home is None:
            raise Refused("no test home")
        home.mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
        winacl.allow_home(home)  # Windows: like the real guarded_home, rights may be written inside it
        return home

    if not request.module.__name__.split(".")[-1].startswith(REAL_HOME_MODULES):
        monkeypatch.setattr(orch_home, "guarded_home", test_home)


_TMUX = re.compile(r"tmux -L (orch-[0-9a-f]+) new-session .* -c (\S+)")


def stray_tmux(under: str) -> list[str]:
    """Socket names of orch tmux servers whose working folder is `under` or below (reads `ps` only).
    Windows has neither tmux nor /bin/ps: nothing can be left behind there."""
    if sys.platform == "win32" or not os.path.exists("/bin/ps"):
        return []
    out = subprocess.run(
        ["/bin/ps", "-axo", "command="], check=False, capture_output=True, text=True, errors="replace"
    ).stdout
    return sorted(
        {
            m.group(1)
            for line in out.splitlines()
            if (m := _TMUX.search(line)) and m.group(2).startswith(under)
        }
    )


def seed_profiles(root, profiles):
    """Test setup only, like `profile set`: the kind from the real file; "any command" for others."""
    import os

    from orch import keystore, secretrun

    for p in profiles.values():
        if p.get("run") and "kind" not in p and os.path.isabs(p["run"][0]):
            p["kind"] = secretrun.program_kind(os.path.realpath(p["run"][0]))
            if p["kind"] == "other" or p.get("real_home"):
                p["any_command"] = True
    keystore.write_profiles(root, profiles)


# ---------------------------------------------------------------------------------------------- record MAC

_RECORD_MODULES = re.compile(
    r"tests\.test_(record|cli_record|cli_job|collect_|insights_settings|cli_secret|run_wrap|run_live|phone_|"
    r"run_record|jobs)|test_(record|cli_record|cli_job|collect_|insights_settings|cli_secret|run_wrap|"
    r"run_live|phone_|run_record|jobs)"
)


@pytest.fixture(autouse=True)
def _record_keys(request, monkeypatch, tmp_path_factory, _legacy_trust):
    """The record test modules write in plain tmp folders that are no guarded workspace, so for them the
    guarded home (other stores they touch, e.g. the key store) falls back to a test folder. The record itself
    needs no key. This is this test package's fixture only: no product code has a switch for it."""
    if not _RECORD_MODULES.search(request.module.__name__):
        yield
        return
    from orch import home as orch_home

    orig_home = orch_home.guarded_home
    fallback = tmp_path_factory.mktemp("recordhome")

    def home(root):
        try:
            return orig_home(root)
        except orch_home.HomeRefused:
            return fallback

    # the shared monkeypatch, set up after `_legacy_trust` (so undone before it): every patch of
    # orch_home.guarded_home is undone in the reverse order, none leaks into the next test (test_winacl)
    monkeypatch.setattr(orch_home, "guarded_home", home)
    yield


def seal_lines(root, run, events, *, start=1, link=None):
    """Raw bytes of run lines for `events` (for tests that write run files by hand): seq `start`.. in order,
    one compact JSON line each. `root` and `link` are kept for the callers' sake and unused."""
    out = b""
    for n, ev in enumerate(events, start):
        out += json.dumps(dict(ev, seq=n), separators=(",", ":"), ensure_ascii=False).encode() + b"\n"
    return out


def seal_append(root, run, event):
    """Append ONE line to the run file by hand: the next seq after the file's last line."""
    from orch import record

    path = record.record_dir(root) / "runs" / f"{run}.jsonl"
    raw = path.read_bytes() if path.exists() else b""
    last = [x for x in raw.splitlines() if x][-1:]
    seq = json.loads(last[0])["seq"] + 1 if last else 1
    with path.open("ab") as f:
        f.write(seal_lines(root, run, [event], start=seq))


@pytest.fixture(autouse=True)
def _no_update_info_network(monkeypatch):
    """Update text asks the install source for release numbers and changes: never the network in tests."""
    from orch import updateinfo

    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_selfcheck_after_update(request, monkeypatch):
    """The check after an update runs the installed orch as child processes: tests of the update itself skip
    it (test_selfcheck tests it on its own)."""
    if request.module.__name__.rsplit(".", 1)[-1] == "test_selfcheck":
        return
    from orch import selfcheck

    monkeypatch.setattr(selfcheck, "after_update", lambda *a, **k: [])


@pytest.fixture
def person_grant(monkeypatch):
    """ORCH-582: hand the NEXT orch call a one-time person grant, as the signed-in dashboard does (the grant
    is used up by the call that reads it). Call it with the workspace root right before the call."""
    from orch import renew

    def _grant(root):
        monkeypatch.setenv(renew.GRANT_ENV, renew.grant(Path(root)))

    return _grant


def old_people_file(root) -> str:
    """A people list from before ORCH-6954 with one person besides the owner (every right); their id."""
    anna = "pr_annaaaaaaa"
    row = {"rights": ["write", "decide", "start"], "added_at": "2026-12-01T00:00:00Z", "removed_at": None}
    doc = {
        "schema": "orch.people/1",
        "revision": 2,
        "people": [
            {"id": "pr_ownerrrrrr", "name": "Severin", "owner": True, **row},
            {"id": anna, "name": "Anna", "owner": False, **row},
        ],
        "devices": [],
        "log": [],
    }
    p = Path(root) / ".orch" / "local" / "people.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc), encoding="utf-8")
    return anna

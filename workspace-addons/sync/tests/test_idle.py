"""ORCH-3868: an idle Backup tick runs no git (the stage cache), one problem list behind status, Needs and history,
and every pause has a way out: it clears by itself or has Look again."""

import os
import subprocess

import pytest
from test_step import NOW, configure, save, set_remote, success, tracked

from orch_sync import act, cli, history, loop, needs, pause, problems, repo, stagecache, step, view


@pytest.fixture
def no_racy_wait(monkeypatch):
    """The files a test writes are seconds old at most: the racy window would keep every cache away. Turn it off
    for good, not only to 0: the CI clock jobs (scripts/at-clock.sh) set the wall clock back, so the kernel stamps
    files with a time after the pass's own "now" and a zero window still refuses every cache."""
    monkeypatch.setattr(stagecache, "RACY_NS", -(1 << 62))


@pytest.fixture
def git_calls(monkeypatch):
    """Every git process any code starts from here on, as argument lists (subprocess.run starts them through
    Popen too, so Popen alone sees each one once)."""
    calls, popen = [], subprocess.Popen

    class CountedPopen(popen):
        def __init__(self, cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and cmd and os.path.basename(str(cmd[0])) in ("git", "git.exe"):
                calls.append([str(c) for c in cmd])
            super().__init__(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "Popen", CountedPopen)
    return calls


def tick(root):
    return step.run_once(root, "timer", now=NOW)


def until_cached(root):
    """Passes until one leaves the stage cache (the first may change files itself, e.g. adopt the counter)."""
    for _ in range(3):
        assert success(root)
        if stagecache.unchanged(root, stagecache.look(root)):
            return
    raise AssertionError("no pass left a stage cache")


GIT_VERBS = (
    "ls-remote",
    "fetch",
    "push",
    "read-tree",
    "update-index",
    "write-tree",
    "commit-tree",
    "ls-tree",
    "rev-parse",
    "config",
    "rev-list",
    "merge-base",
    "update-ref",
    "--version",
    "cat-file",
    "diff",
    "init",
)


def verbs(calls):
    return [next((a for a in c if a in GIT_VERBS), c[-1]) for c in calls]


def test_an_idle_local_tick_runs_no_git(root, no_racy_wait, git_calls):
    configure(root)
    save(root)
    save(root, "tickets/t_abc123/artifacts/a.txt", b"hello")
    until_cached(root)
    head = step.oid(root, "HEAD")
    git_calls.clear()
    state = tick(root)
    assert git_calls == []  # not one git process
    assert state["last_error"] is None and state["last_ok"] == NOW and state["reason"] == "timer"
    assert cli.read(root, "state")["last_ok"] == NOW
    assert history.read(root)[0]["text"] == "nothing new" and history.read(root)[0]["ok"] is True
    assert step.oid(root, "HEAD") == head


def test_a_changed_file_ends_the_idle_shortcut(root, no_racy_wait, git_calls):
    configure(root)
    save(root)
    art = "tickets/t_abc123/artifacts/a.txt"
    save(root, art, b"hello")
    until_cached(root)
    p = root / ".orch" / art
    p.write_bytes(b"world")  # same size: the time tells
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 5_000_000_000))
    git_calls.clear()
    assert success(root)
    assert git_calls  # a full pass
    assert step.blob(root, step.entries(root, "HEAD")[art]) == b"world"
    save(root, "tickets/t_abc123/artifacts/b.txt", b"new")  # a new file: a full pass again
    git_calls.clear()
    assert success(root)
    assert git_calls and "tickets/t_abc123/artifacts/b.txt" in tracked(root)


def test_a_control_file_or_the_repository_ends_the_idle_shortcut(root, no_racy_wait, git_calls):
    configure(root)
    save(root)
    until_cached(root)
    (root / ".orch/run/sync/left-out.json").write_text("{}")
    git_calls.clear()
    assert success(root)
    assert git_calls
    until_cached(root)
    head = root / ".orch/.git/HEAD"
    os.utime(head, ns=(head.stat().st_atime_ns, head.stat().st_mtime_ns + 5_000_000_000))
    git_calls.clear()
    assert success(root)
    assert git_calls


def test_a_file_changed_just_before_the_pass_leaves_no_cache(root, git_calls):
    configure(root)
    save(root)  # written now: inside the racy window
    for _ in range(3):
        assert success(root)
    assert not stagecache.unchanged(root, stagecache.look(root))
    git_calls.clear()
    assert success(root)
    assert git_calls


def test_a_full_pass_at_least_every_hour_and_for_a_new_process(root, no_racy_wait, git_calls, monkeypatch):
    configure(root)
    save(root)
    until_cached(root)
    step._full.clear()  # another process (`orch sync now`): it did no full pass itself
    git_calls.clear()
    assert success(root)
    assert git_calls
    git_calls.clear()
    assert success(root)
    assert git_calls == []
    real = step.time.monotonic
    monkeypatch.setattr(step.time, "monotonic", lambda: real() + step.FULL_EVERY + 1)
    git_calls.clear()
    assert success(root)
    assert git_calls  # an hour on: every check again


def test_no_file_can_stand_in_for_the_cache(root, no_racy_wait, git_calls):
    """.orch is writable by agents: the cache lives only in the loop's memory, and a file put back with its old
    times still differs (ctime), so a planted state never skips a check (ORCH-3868 security review)."""
    configure(root)
    save(root)
    until_cached(root)
    assert not list((root / ".orch/run/sync").glob("stage-cache*"))
    cfg = root / ".orch/.git/config"
    before = cfg.stat()
    cfg.write_text(cfg.read_text())  # same bytes, times set back: only ctime tells
    os.utime(cfg, ns=(before.st_atime_ns, before.st_mtime_ns))
    git_calls.clear()
    assert success(root)
    assert git_calls  # a full pass, with every check of the repository


def test_an_idle_remote_tick_only_asks_the_remote_for_its_tip(
    root, tmp_path, monkeypatch, no_racy_wait, git_calls
):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    configure(root, bare)
    save(root)
    until_cached(root)
    git_calls.clear()
    state = tick(root)
    assert state["last_error"] is None and state["last_ok"] == NOW
    # only the probe of the remote's tip: the address it goes to (`config --get remote.origin.url`), the check of
    # a local test remote (`config --file` of ITS config) and the `ls-remote`; no fetch, nothing staged here
    asked = [[a for a in c if a in GIT_VERBS or a in ("--get", "--file")] for c in git_calls]
    assert asked == [["config", "--get"], ["config", "--file"], ["ls-remote"]], asked
    # the other computer pushed: the tip differs, a full pass fetches
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", "orch-state", str(bare), str(other)], check=True)
    (other / "ticket-counter.json").write_text('{"next": 99}')
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    subprocess.run(["git", "-C", str(other), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(other), "commit", "-qm", "x"], check=True, env=env)
    subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "orch-state"], check=True)
    git_calls.clear()
    tick(root)
    assert "fetch" in verbs(git_calls)


# --- one problem list -------------------------------------------------------------------------------------------


def failing_fetch(monkeypatch, stderr):
    real = subprocess.run

    def run(cmd, **kw):
        if "ls-remote" in cmd:
            return subprocess.CompletedProcess(cmd, 128, b"", stderr)
        return real(cmd, **kw)

    monkeypatch.setattr(repo.subprocess, "run", run)


@pytest.mark.parametrize("kind", problems.KINDS)
def test_status_needs_and_history_read_the_one_list(root, monkeypatch, kind):
    monkeypatch.setenv("ORCH_SYNC_REMOTE_PREVIEW", "1")
    assert set_remote(root, "https://127.0.0.1:9/owner/private.git") == 0
    (root / ".orch/tickets").mkdir(parents=True, exist_ok=True)
    if kind == problems.TIMEOUT:
        real = subprocess.run

        def run(cmd, **kw):
            if "ls-remote" in cmd:
                raise subprocess.TimeoutExpired("git", 60)
            return real(cmd, **kw)

        monkeypatch.setattr(repo.subprocess, "run", run)
    elif kind == problems.REJECTED:
        real = subprocess.run
        porcelain = b"!\trefs/heads/x:refs/heads/orch-state\t[remote rejected] (hook declined)\n"

        def run(cmd, **kw):
            if "ls-remote" in cmd:
                return subprocess.CompletedProcess(cmd, 2, b"", b"")
            if "push" in cmd:
                return subprocess.CompletedProcess(cmd, 1, porcelain, b"")
            return real(cmd, **kw)

        monkeypatch.setattr(repo.subprocess, "run", run)
    else:
        sample = {
            problems.AUTH: b"fatal: Authentication failed for 'https://h/r.git/'\n",
            problems.NOT_FOUND: b"remote: Repository not found.\n",
            problems.OFFLINE: b"fatal: unable to access 'https://h/': Could not resolve host: h\n",
        }[kind]
        failing_fetch(monkeypatch, sample)
    state = step.run_once(root, "test")
    p = problems.LIST[kind]
    assert state["last_error"] == kind
    settings = cli.DEFAULTS | cli.read(root, "settings")
    status = act.status(root, settings)
    assert status["shown"] == p.shown
    assert status["problem"] == (None if kind == problems.OFFLINE else p.status)
    assert history.read(root)[0]["text"] == p.history
    assert view.build(root, settings)["notice"] == view.clean(
        problems.status_line(kind) or view.STATE["offline"][0]
    )
    assert loop.Loop(root).delay(state, settings) == 60
    rows = [r for r in needs.rows(root) if r["kind"] == "sync:storage"]
    if p.shown == "problem":
        assert [r["text"] for r in rows] == [p.needs]
        assert [a["label"] for a in rows[0]["actions"]] == ["Look again", "Not now"]
    else:
        assert rows == []  # waiting fixes it: no row


def test_no_other_module_keeps_its_own_problem_words():
    src = os.path.dirname(problems.__file__)
    for name in os.listdir(src):
        if name.endswith(".py") and name != "problems.py":
            with open(os.path.join(src, name), encoding="utf-8") as f:
                text = f.read()
            for p in problems.LIST.values():
                assert p.history not in text and p.status not in text, (name, p.kind)
            assert '"not-found"' not in text and '"timeout")' not in text, name


# --- Look again on every pause ----------------------------------------------------------------------------------


def removed_many(root):
    configure(root)
    save(root)
    files = [f"tickets/t_abc123/artifacts/{n}.txt" for n in range(7)]
    for path in files:
        save(root, path, b"hello")
    success(root)
    for path in files[:6]:
        (root / ".orch" / path).unlink()
    first = tick(root)
    assert sorted(first["paused"]["files"]) == files[:6]
    return files, first["paused"]


def test_look_again_ends_a_pause_whose_cause_is_gone(root):
    files, _ = removed_many(root)
    for path in files[:6]:
        save(root, path, b"hello")  # the person put them back
    assert tick(root)["paused"]  # a timer tick alone leaves a pause as it is
    result = act.look_again(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert result["paused"] is False and result["last_error"] is None, result
    assert not pause.verified_pause(root, cli.read(root, "state"))
    assert not [r for r in needs.rows(root) if r["kind"].startswith("sync:paused")]
    assert not (root / ".orch" / pause.LOOK_AGAIN).exists()  # used up


def test_look_again_with_the_cause_still_there_pauses_again_as_it_was(root, monkeypatch):
    files, first = removed_many(root)
    # a pause started a while ago keeps that start (the 7-day row counts from it)
    state = cli.read(root, "state")
    state["paused"]["since"] = "2020-01-01T00:00:00Z"
    step.write(root, "run/sync/state.json", step.encoded(state))
    assert cli.main(["--dir", str(root), "look-again"]) == 0
    again = pause.verified_pause(root, cli.read(root, "state"))
    assert again and again["files"] == first["files"] and again["reason"] == first["reason"]
    assert again["since"] == "2020-01-01T00:00:00Z"
    assert set(files) <= tracked(root)  # nothing was removed for the person


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (problems.OFFLINE, "Looked again, not synced: " + problems.LIST[problems.OFFLINE].status),
        (problems.TIMEOUT, "Looked again, not synced: " + problems.LIST[problems.TIMEOUT].status),
        (step.BUSY, "Looked again, not synced: " + step.BUSY),
        (problems.AUTH, "Still needs you."),
        (None, "Looked again: all clear."),
    ],
)
def test_look_again_says_all_clear_only_when_the_pass_went_through(root, monkeypatch, error, says):
    configure(root)
    monkeypatch.setattr(step, "run_once", lambda r, reason: {"last_error": error})
    result = act.look_again(root, cli.DEFAULTS | cli.read(root, "settings"))
    assert result == {"paused": False, "last_error": error, "text": says}


def test_a_ticket_file_goes_out_on_the_next_tick_once_the_mac_list_reads_again(root, no_racy_wait):
    """While orch cannot read its list of files from This Mac, no ticket file goes out. Repairing the list changes
    no ticket file, so the idle shortcut has to see the list itself (it hid the change for up to an hour)."""
    from orch import macheld

    art = "tickets/t_abc123/artifacts/a.txt"
    configure(root)
    save(root)
    save(root, art, b"plain")
    held = root / ".orch" / "local" / "mac-held.json"
    held.parent.mkdir(parents=True, exist_ok=True)
    held.write_text("{broken", encoding="utf-8")
    until_cached(root)
    assert art not in tracked(root)
    held.write_text("{}", encoding="utf-8")
    state = success(root)
    assert art in tracked(root)
    assert macheld.UNREADABLE_TEXT not in state["skipped"]


def test_a_running_loop_takes_look_again_on_its_next_tick(root, monkeypatch):
    removed_many(root)
    monkeypatch.setattr(loop.orchcli, "is_active", lambda r: True)
    pause.ask_look_again(root)
    ran = []
    monkeypatch.setattr(step, "run_once", lambda r, reason: ran.append(reason) or {})
    loop.Loop(root).tick()
    assert ran == ["timer"]  # without the marker a paused tick runs nothing
    (root / ".orch" / pause.LOOK_AGAIN).unlink()
    ran.clear()
    loop.Loop(root).tick()
    assert ran == []


PAUSES = [
    {"files": [], "reason": pause.EMPTY_REMOTE, "kind": pause.HISTORY},
    {"files": [], "reason": "The remote history was rewritten", "kind": pause.HISTORY},
    {"files": [], "reason": "Incoming state is not accepted"},
    {"files": ["tickets/t_abc123.json"], "reason": "Changed on both computers"},
    {"files": ["tickets/t_abc123/artifacts/k.txt"], "reason": "Found a secret: access key"},
    {
        "files": ["tickets/t_abc123.json"],
        "reason": "Two tickets have the same number",
        "key_clashes": {"ORCH-1": [{"id": "t_abc123", "title": "A"}, {"id": "t_def456", "title": "B"}]},
    },
    {
        "files": ["tickets/t_abc123/artifacts/A.txt"],
        "reason": pause.CASE_PROBLEM,
        "case_names": {"tickets/t_abc123/artifacts/A.txt": "tickets/t_abc123/artifacts/a.txt"},
    },
    {
        "files": ["tickets/t_abc123/artifacts/0.txt", "tickets/t_abc123/artifacts/1.txt"],
        "reason": pause.MANY + " (2)",
    },
]


@pytest.mark.parametrize("paused", PAUSES, ids=lambda p: p["reason"][:30])
def test_every_pause_row_has_look_again(root, paused):
    configure(root)
    save(root)
    step.write(
        root,
        "run/sync/state.json",
        step.encoded({"paused": {**paused, "since": "2020-01-01T00:00:00Z", "remote_sha": None}}),
    )
    rows = needs.rows(root)
    assert rows
    for r in rows:
        labels = [a["label"] for a in r.get("actions") or []]
        assert "Look again" in labels, r
        assert len(labels) <= 4  # needs.schema.json
        look = next(a for a in r["actions"] if a["label"] == "Look again")
        assert look["verb"] == "look-again" and look["verb"] in cli.ACT_VERBS

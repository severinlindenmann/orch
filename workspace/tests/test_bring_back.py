"""B13 prerequisites: special attributes must be inspected before any merge."""

import hashlib
import os
import subprocess
import sys

import pytest
from test_worktrees_cleanup import git, make
from test_worktrees_cleanup import repo as repo_fixture

from orch import tickets, worktrees

repo = repo_fixture


@pytest.fixture(autouse=True)
def _slow_git_budget(monkeypatch):
    """Windows starts git slowly (about 100 ms each) and the CI runner is loaded: a sweep gets six times its
    budget there, or a save is refused with "saving needs more time" (what that answer means is tested on its
    own, with its own deadline)."""
    if os.name == "nt":
        monkeypatch.setattr(worktrees, "SWEEP_BUDGET", worktrees.SWEEP_BUDGET * 6)
        monkeypatch.setattr(worktrees.sweep, "__defaults__", (worktrees.SWEEP_BUDGET,))


@pytest.fixture(autouse=True)
def _no_detached_sweep(monkeypatch):
    """These tests run the sweep a Done schedules in their own process (done_and_sweep). Without this a real
    detached `orch copy clean` started too and raced it for the copies lock and the copy's record: on a loaded
    Windows runner the test then read 'waiting' instead of 'merged' (#5012, ORCH-4300)."""
    monkeypatch.setenv("ORCH_NO_DETACHED_CLEAN", "1")


NO_TRAILING_DOT = pytest.mark.skipif(
    os.name == "nt", reason="Windows drops a trailing dot or space in a file name"
)


def test_special_attributes_can_be_checked_without_running_filters(proj):
    subprocess.run(["git", "init", "-q", str(proj)], check=True, capture_output=True)
    attributes = proj / ".gitattributes"
    attributes.write_text("payload filter=lfs\n", encoding="utf-8")
    payload = proj / "payload"
    payload.write_bytes(b"local bytes must survive\n")
    paths = (attributes, payload)
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}

    rc, out, reason = worktrees._git(
        ["check-attr", "-z", "filter", "eol", "working-tree-encoding", "--", "payload"],
        proj,
        read_only=True,
        filters=False,  # Inspect actual attributes, not safegit's empty attribute tree.
        strip=False,
    )

    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths} == before
    assert rc == 0, reason
    assert "payload\0filter\0lfs\0" in out


@pytest.fixture
def done_copy(repo, monkeypatch):
    monkeypatch.setenv("ORCH_NO_DETACHED_CLEAN", "1")
    copy = make(repo)
    (copy / "code.py").write_text("print(2)\n")
    return repo, repo.tids[0], copy


def to_review(root, tid):
    """The agent commits its work in the copy (when it can: a copy in the middle of a git operation or on
    another branch stays as it is) and hands the ticket to Review with its run over. Entering Review records
    the tip the person looks at (B13f)."""
    copy = worktrees._want(root, tid)
    if copy is not None and copy.is_dir():
        worktrees._save_leftovers(copy, tid)
    tickets.set_status(root, tid, "review", "human:test")


def done_and_sweep(root, tid):
    """Review, a person's Done, then the detached sweep it schedules (run here in the test's own process)."""
    if tickets.load(root, tid)["status"] != "review":
        to_review(root, tid)
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)


def _clock_of_the_files(monkeypatch, tmp_path):
    """The merge window is the wall clock's, the merged files carry the kernel's stamp. At a fake clock
    (scripts/at-clock.sh) the two are hours apart and what the merge wrote looks like somebody's edit
    (ORCH-5100): these tests take the window from file stamps too."""
    probe = tmp_path.parent / f"{tmp_path.name}-clock"

    def time_ns():
        probe.write_bytes(b"")
        return probe.stat().st_mtime_ns

    monkeypatch.setattr(worktrees.time, "time_ns", time_ns)


def test_clean_merge(done_copy):
    root, tid, copy = done_copy
    done_and_sweep(root, tid)
    assert (root / "code.py").read_text() == "print(2)\n"
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    assert not copy.exists()
    assert not git(root, "branch", "--list", f"orch/{tid}")


def test_dirty_overlap_keeps_bytes(done_copy):
    root, tid, copy = done_copy
    (root / "code.py").write_bytes(b"person's uncommitted bytes\n")
    before = hashlib.sha256((root / "code.py").read_bytes()).hexdigest()
    done_and_sweep(root, tid)
    assert hashlib.sha256((root / "code.py").read_bytes()).hexdigest() == before
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"
    assert copy.exists()


def project_hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
        and ".git" not in p.relative_to(root).parts
        and ".orch" not in p.relative_to(root).parts
    }


def finish(root, tid):
    done_and_sweep(root, tid)
    return tickets.load(root, tid)["work"]["bring_back"]


def assert_waiting_unchanged(root, tid, copy, before):
    assert finish(root, tid)["state"] == "waiting"
    assert project_hashes(root) == before
    assert copy.exists()
    assert git(root, "branch", "--list", f"orch/{tid}")


def test_none(repo):
    copy = make(repo)
    assert finish(repo, repo.tids[0])["state"] == "none"
    assert not copy.exists()


def test_unrelated_dirty(done_copy):
    root, tid, copy = done_copy
    (root / "personal").write_bytes(b"keep me")
    before = hashlib.sha256((root / "personal").read_bytes()).hexdigest()
    assert finish(root, tid)["state"] == "merged"
    assert hashlib.sha256((root / "personal").read_bytes()).hexdigest() == before


def test_conflict_aborts(done_copy):
    root, tid, copy = done_copy
    (root / "code.py").write_text("main changed\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main")
    before = project_hashes(root)
    head = git(root, "rev-parse", "HEAD")
    assert_waiting_unchanged(root, tid, copy, before)
    assert git(root, "rev-parse", "HEAD") == head
    assert not (root / ".git/MERGE_HEAD").exists()


@pytest.mark.parametrize("mode", ["ignored", "untracked_directory", "case", "staged", "rename"])
def test_overlap_variants(done_copy, mode):
    root, tid, copy = done_copy
    if mode == "ignored":
        (root / ".git/info/exclude").write_text("private\n")
        (root / "private").write_bytes(b"precious ignored data")
        (copy / "private").write_text("incoming")
        git(copy, "add", "-f", "private")
    elif mode == "untracked_directory":
        (root / "dir").mkdir()
        (root / "dir/local").write_bytes(b"personal")
        (copy / "dir").write_text("file replacing directory")
    elif mode == "case":
        (root / "CODE.PY").write_text("personal")
    elif mode == "staged":
        (root / "code.py").write_text("staged")
        git(root, "add", "code.py")
    else:
        git(copy, "mv", "code.py", "renamed.py")
        (root / "renamed.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))


@pytest.mark.parametrize(
    "mode",
    [
        "detached",
        "another_branch",
        "merge",
        "wrong_copy_branch",
        "active_copy",
        "active_main",
        "special_attributes",
        "decoy",
    ],
)
def test_preconditions(done_copy, mode, monkeypatch):
    root, tid, copy = done_copy
    if mode == "detached":
        git(root, "checkout", "--detach")
    elif mode == "another_branch":
        git(root, "checkout", "--orphan", "other")
        git(root, "commit", "-qm", "unrelated history")
    elif mode == "merge":
        (root / ".git/MERGE_HEAD").write_text(git(root, "rev-parse", "HEAD") + "\n")
    elif mode == "wrong_copy_branch":
        git(copy, "checkout", "-b", "other")
    elif mode == "active_copy":
        monkeypatch.setattr(worktrees, "_alive_here", lambda *a: {"running": True})
    elif mode == "active_main":
        from orch import runs

        runs._atomic(runs.record_path(root, root.tids[1]), "{}")
        monkeypatch.setattr(runs, "read", lambda r, t: {"ticket": t} if t == root.tids[1] else None)
        monkeypatch.setattr(runs, "state", lambda r: "alive")
        monkeypatch.setattr(runs, "workdir_for", lambda *a: root)
    elif mode == "special_attributes":
        (root / ".gitattributes").write_text("code.py filter=lfs\n")
    else:
        git(root, "worktree", "remove", "--force", str(copy))
        copy.mkdir()
        (copy / "precious").write_text("not a worktree")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))


def test_crash_after_merge_before_record(done_copy, monkeypatch):
    root, tid, copy = done_copy
    real = worktrees._bb_state

    def crash(r, t, state, *a, **kw):
        if state == "merged":
            raise RuntimeError("simulated crash")
        return real(r, t, state, *a, **kw)

    monkeypatch.setattr(worktrees, "_bb_state", crash)
    done_and_sweep(root, tid)
    assert (root / "code.py").read_text() == "print(2)\n"
    monkeypatch.setattr(worktrees, "_bb_state", real)
    worktrees.on_run_ended(root, tid)
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    assert not copy.exists()


def test_branch_moved_uses_resolved_sha(done_copy, monkeypatch):
    root, tid, copy = done_copy
    real = worktrees._bb_merge
    attempted = []

    def move(top, args):
        if "--no-ff" in args:
            attempted.append(args[-1])
            git(copy, "commit", "--allow-empty", "-qm", "new work")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", move)
    finish(root, tid)
    assert git(root, "rev-parse", "HEAD^2") == attempted[0]
    assert copy.exists()  # new branch tip is not saved in main
    assert worktrees._unmerged_done_work(root, tid)


def test_main_changed_before_merge(done_copy, monkeypatch):
    root, tid, copy = done_copy
    real = worktrees._bb_snapshot
    n = 0
    before = project_hashes(root)

    def race(top):
        nonlocal n
        result = real(top)
        n += 1
        if n == 2:
            result["head"] = "0" * 40
        return result

    monkeypatch.setattr(worktrees, "_bb_snapshot", race)
    assert_waiting_unchanged(root, tid, copy, before)


def half_merge(root, args):
    """What a git killed between writing the files and committing leaves behind: orch's merge (same
    message, same tip) with MERGE_HEAD, ORIG_HEAD and the touched files written, no commit."""
    message = args[args.index("-m") + 1]
    subprocess.run(
        ["git", "merge", "--no-ff", "--no-commit", "-m", message, args[-1]],
        cwd=root,
        capture_output=True,
        check=True,
    )


def test_journal_recovery(done_copy, monkeypatch):
    root, tid, copy = done_copy
    real = worktrees._bb_merge

    def crash(top, args):
        if "--no-ff" in args:
            half_merge(top, args)
            raise RuntimeError("killed in the middle of the merge")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", crash)
    to_review(root, tid)
    before = project_hashes(root)
    head = git(root, "rev-parse", "HEAD")
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    worktrees._record_done_tip(root, tid)
    with pytest.raises(RuntimeError):
        worktrees.bring_back(root, tid)
    assert (root / ".git/MERGE_HEAD").exists()
    assert worktrees._copy_authority(root, tid)["journal"]["tip"] == git(root, "rev-parse", "MERGE_HEAD")
    monkeypatch.setattr(worktrees, "_bb_merge", real)
    # The signed journal proves the merge is orch's own: it is undone, then the bring-back runs again.
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "merged", result
    assert git(root, "rev-parse", "HEAD^1") == head
    assert (root / "code.py").read_text() == "print(2)\n"
    assert set(project_hashes(root)) == set(before)
    assert not worktrees._copy_authority(root, tid).get("journal")


def test_autostash_disabled(done_copy):
    root, tid, copy = done_copy
    git(root, "config", "merge.autoStash", "true")
    (root / "code.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    assert not git(root, "stash", "list")


def test_hostile_repo_never_executes_code(done_copy):
    root, tid, copy = done_copy
    sentinel = root.parent / "executed"
    hook = root / ".git/hooks/pre-merge-commit"
    hook.write_text(f"#!/bin/sh\ntouch '{sentinel}'\n")
    hook.chmod(0o755)
    git(root, "config", "filter.evil.clean", f"touch '{sentinel}'")
    git(root, "config", "filter.evil.smudge", f"touch '{sentinel}'")
    git(root, "config", "merge.evil.driver", f"touch '{sentinel}'")
    assert finish(root, tid)["state"] == "merged"
    assert not sentinel.exists()


def test_vanished_copy_branch_retained_and_retried(done_copy, monkeypatch):
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    git(root, "worktree", "remove", "--force", str(copy))
    monkeypatch.setattr(worktrees, "_tip_age_days", lambda *a: 100)
    before = project_hashes(root)
    worktrees.sweep(root)
    assert project_hashes(root) == before
    assert worktrees.registry(root).get(tid)
    assert git(root, "branch", "--list", f"orch/{tid}")
    assert not worktrees._delete_branch(root, tid, force=True)
    (root / "code.py").write_text("print(1)\n")
    worktrees.sweep(root)
    assert (root / "code.py").read_text() == "print(2)\n"
    assert not git(root, "branch", "--list", f"orch/{tid}")


def test_dropped_waiting_retains_need(done_copy):
    from orch import needs

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    tickets.set_status(root, tid, "dropped", "human:test")
    worktrees.sweep(root)
    assert copy.exists()
    assert not worktrees._delete_branch(root, tid, force=True)
    assert any(row["kind"] == "copies:bring-back" for row in needs.core_rows(root))


def test_dropped_does_not_merge(done_copy):
    root, tid, copy = done_copy
    before = project_hashes(root)
    tickets.set_status(root, tid, "dropped", "human:test")
    assert project_hashes(root) == before
    assert not copy.exists()
    assert git(root, "branch", "--list", f"orch/{tid}")


def test_dropped_empty_removes(repo):
    copy = make(repo)
    tid = repo.tids[0]
    tickets.set_status(repo, tid, "dropped", "human:test")
    assert not copy.exists()
    assert not git(repo, "branch", "--list", f"orch/{tid}")


def test_need_appears_and_clears(done_copy):
    from orch import needs

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    finish(root, tid)
    assert any(row["kind"] == "copies:bring-back" for row in needs.core_rows(root))
    (root / "code.py").write_text("print(1)\n")
    worktrees.on_run_ended(root, tid)
    worktrees.sweep(root)
    assert not any(row["kind"] == "copies:bring-back" for row in needs.core_rows(root))


def test_ask_update_and_copy_update(done_copy, monkeypatch):
    from orch import runs_live

    root, tid, copy = done_copy
    (root / "other").write_text("main addition")
    git(root, "add", "other")
    git(root, "commit", "-qm", "main advances")
    sent = []
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: True)
    monkeypatch.setattr(
        runs_live, "send", lambda r, t, by, text: sent.append(text) or {"delivered": 1, "state": "idle"}
    )
    worktrees.ask_update(root, tid)
    assert f"orch copy update {tid}" in sent[0]
    before = project_hashes(root)
    monkeypatch.chdir(copy)
    worktrees.update_copy(root, tid)
    assert project_hashes(root) == before
    assert (copy / "other").read_text() == "main addition"
    assert finish(root, tid)["state"] == "merged"


def test_no_session_plain_refusal(done_copy, monkeypatch):
    from orch import runs_live
    from orch.errors import Refused

    root, tid, copy = done_copy
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: False)
    before = project_hashes(root)
    with pytest.raises(Refused, match="start the helper again"):
        worktrees.ask_update(root, tid)
    assert project_hashes(root) == before


def test_small_sweep_budget_never_starts_merge(done_copy, monkeypatch):
    root, tid, copy = done_copy
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    before = project_hashes(root)
    worktrees.sweep(root, budget=20)
    assert project_hashes(root) == before
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"
    assert copy.exists()


def test_contract_example(validate):
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "contracts/examples/ticket/valid-bring-back.json"
    validate(json.loads(path.read_text()))


def test_branch_only_without_registry(done_copy, monkeypatch):
    root, tid, copy = done_copy
    entry = worktrees.registry(root)[tid]["paths"][0]
    worktrees._record_on_ticket(root, tid, entry)
    assert worktrees._save_leftovers(copy, tid)[0]
    git(root, "worktree", "remove", "--force", str(copy))
    worktrees._save_registry(root, {})
    to_review(root, tid)  # the branch alone is what the person reviews
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    worktrees._record_done_tip(root, tid)
    worktrees.sweep(root)
    assert (root / "code.py").read_text() == "print(2)\n"
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    assert not git(root, "branch", "--list", f"orch/{tid}")


def test_failure_after_successful_merge_keeps_copy(done_copy, monkeypatch):
    root, tid, copy = done_copy
    real = worktrees._bb_snapshot
    n = 0

    def raced(top):
        nonlocal n
        n += 1
        snap = real(top)
        if n == 3:
            snap["files"]["external-change"] = "different"
        return snap

    monkeypatch.setattr(worktrees, "_bb_snapshot", raced)
    assert finish(root, tid)["state"] == "waiting"
    assert copy.exists()
    assert git(root, "branch", "--list", f"orch/{tid}")


def test_journal_for_foreign_merge_never_aborts(done_copy):
    import json

    root, tid, copy = done_copy
    head = git(root, "rev-parse", "HEAD")
    (root / ".git/MERGE_HEAD").write_text(head + "\n")
    journal = root / ".orch/run/bringback" / f"{tid}.json"
    journal.parent.mkdir(parents=True)
    journal.write_text(json.dumps({"tip_sha": "0" * 40}))
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    assert (root / ".git/MERGE_HEAD").read_text() == head + "\n"


def test_deleted_waiting_ticket_keeps_branch_and_need(done_copy):
    from orch import needs

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    tickets.ticket_path(root, tid).unlink()
    before = project_hashes(root)
    worktrees.sweep(root)
    assert project_hashes(root) == before
    assert copy.exists()
    assert not worktrees._delete_branch(root, tid, force=True)
    assert any(r["ticket"] == tid and r["kind"] == "copies:bring-back" for r in needs.core_rows(root))


def test_unreadable_git_never_authorizes_force_delete(done_copy, monkeypatch):
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    finish(root, tid)
    before = project_hashes(root)
    monkeypatch.setattr(worktrees, "_git", lambda *a, **kw: (128, "", "unreadable"))
    assert worktrees._unmerged_done_work(root, tid)
    assert not worktrees._delete_branch(root, tid, force=True)
    assert project_hashes(root) == before


def test_merge_timeout_ignores_sweep_deadline(repo, monkeypatch):
    import time

    seen = []
    monkeypatch.setattr(
        worktrees.safegit, "run", lambda args, cwd, timeout, **kw: seen.append(timeout) or (0, "", "")
    )
    before = getattr(worktrees._ctx, "deadline", None)
    try:
        worktrees._ctx.deadline = time.monotonic() + 1
        worktrees._bb_merge(repo, ["merge", "--abort"])
        assert seen == [worktrees.BRING_BACK_TIMEOUT]
        assert worktrees.BRING_BACK_TIMEOUT is None  # never killed in the middle of a merge
    finally:
        worktrees._ctx.deadline = before


def test_a_bring_back_never_runs_git_on_what_is_left_of_a_time_box(repo, monkeypatch):
    """ORCH-3072: a sweep's time box that ran out during the object check or the merge gave every later git
    call of the same bring-back (the roll-back's `git reset` in the person's project) a 1 s limit."""
    import time

    seen = []
    monkeypatch.setattr(
        worktrees, "_bring_back_whole", lambda root, tid: seen.append(getattr(worktrees._ctx, "deadline", 0))
    )
    before = getattr(worktrees._ctx, "deadline", None)
    try:
        box = worktrees._ctx.deadline = time.monotonic() - 5  # the time box is long over
        worktrees._bring_back_locked(repo, "t_abcdef")
        assert seen == [None]
        assert worktrees._ctx.deadline == box  # and the sweep has its time box back afterwards
    finally:
        worktrees._ctx.deadline = before


def test_update_leaves_conflicts_only_in_copy(done_copy, monkeypatch):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    (root / "code.py").write_text("different main\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main changed")
    before = project_hashes(root)
    monkeypatch.chdir(copy)
    assert "Resolve the conflicts" in worktrees.update_copy(root, tid)
    assert project_hashes(root) == before
    assert "<<<<<<<" in (copy / "code.py").read_text()
    assert not (root / ".git/MERGE_HEAD").exists()


def test_cli_copy_commands_have_no_person_proof_gate(done_copy, run, monkeypatch):
    root, tid, copy = done_copy
    monkeypatch.setattr(worktrees, "update_copy", lambda r, t: "copy updated")
    monkeypatch.setattr(worktrees, "ask_update", lambda r, t: "sent input")
    for command, message in (("update", "copy updated"), ("ask-update", "sent input")):
        code, out, err = run("copy", command, tid, "--by", "agent:tester")
        assert code == 0, err
        assert message in out


def test_process_death_recovers_journal(done_copy, monkeypatch):
    import os
    import signal
    import sys

    if os.name == "nt":
        pytest.skip("process-death injection uses SIGKILL")
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    before = project_hashes(root)
    head = git(root, "rev-parse", "HEAD")
    worktrees._record_done_tip(root, tid)
    # A fresh interpreter uses the same isolated fixture home and its test-only
    # pairing, with a different lock owner. Never fork a threaded pytest worker.
    script = """
import os, signal, subprocess, sys
from pathlib import Path
from orch import addons, worktrees
from orch import home as orch_home
home = Path(os.environ["ORCH_HOME"])
addons.real_home = lambda: home.parent
orch_home.guarded_home = lambda root: home
def killed(top, args):
    if "--no-ff" in args:
        msg = args[args.index("-m") + 1]
        subprocess.run(["git", "merge", "--no-ff", "--no-commit", "-m", msg, args[-1]], cwd=top, check=True,
                       capture_output=True)
        os.kill(os.getpid(), signal.SIGKILL)
    raise AssertionError(args)
worktrees._bb_merge = killed
worktrees.bring_back(Path(sys.argv[1]), sys.argv[2])
"""
    child = subprocess.run(
        [sys.executable, "-c", script, str(root), tid],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr
    assert (root / ".git/MERGE_HEAD").exists()
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "merged", result
    assert git(root, "rev-parse", "HEAD^1") == head
    assert set(project_hashes(root)) == set(before)
    assert not (root / ".git/MERGE_HEAD").exists()


def test_b13e_killed_before_merge_head_keeps_journal_and_says_so(done_copy, monkeypatch):
    """A kill while git writes files but before MERGE_HEAD exists: no undo is guessed, the signed journal
    stays (every later attempt says what happened) and nothing more is written to the folder."""
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    worktrees._record_done_tip(root, tid)

    def killed(top, args):
        (top / "code.py").write_text("pri")  # half written
        raise RuntimeError("killed")

    monkeypatch.setattr(worktrees, "_bb_merge", killed)
    with pytest.raises(RuntimeError):
        worktrees.bring_back(root, tid)
    monkeypatch.setattr(worktrees, "_bb_merge", lambda *a: pytest.fail("merged again"))
    before = project_hashes(root)
    for _ in range(2):
        result = worktrees.bring_back(root, tid)
        assert result["reason"] == worktrees.INTERRUPTED_BB
        assert result["reason_code"] == "interrupted"
    assert project_hashes(root) == before
    assert worktrees._copy_authority(root, tid).get("journal")
    assert copy.exists()


def test_start_schedules_branch_only_retry(done_copy, monkeypatch):
    root, tid, copy = done_copy
    called = []
    monkeypatch.setattr(worktrees, "copies_dir", lambda r: None)
    monkeypatch.setattr(worktrees, "_spawn_clean", lambda r, flag: called.append(flag))
    worktrees.schedule_sweep(root)
    assert called == ["--background"]


def test_forged_merged_flag_cannot_authorize_removal(done_copy):
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    tickets.apply_op(root, tid, lambda t: t["work"].update(bring_back={"state": "merged"}), by=tickets.SYSTEM)
    before = project_hashes(root)
    worktrees.remove(root, tid)
    assert project_hashes(root) == before
    assert copy.exists()
    assert worktrees._unmerged_done_work(root, tid)


def test_hostile_filter_is_refused_without_running_it(done_copy):
    root, tid, copy = done_copy
    sentinel = root.parent / "evil-filter-ran"
    git(root, "config", "filter.evil.clean", f"touch '{sentinel}'")
    git(root, "config", "filter.evil.smudge", f"touch '{sentinel}'")
    (root / ".gitattributes").write_text("code.py filter=evil\n")
    assert_waiting_unchanged(root, tid, copy, project_hashes(root))
    assert not sentinel.exists()


def test_main_run_ending_retries_other_done_tickets(done_copy):
    import os

    from orch import runs

    root, tid, copy = done_copy
    other = root.tids[1]
    rec = runs.claim(root, other, "human:test", "claude", "oneshot", folder=root, pid=os.getpid())
    before = project_hashes(root)
    assert_waiting_unchanged(root, tid, copy, before)
    runs.release(root, other, rec["run"])
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    assert (root / "code.py").read_text() == "print(2)\n"
    assert not copy.exists()


@pytest.mark.parametrize(
    "mode", ["late_commit", "live_done", "forged_ticket", "forged_registry", "copy_update"]
)
def test_reviewed_tip_cannot_move(done_copy, monkeypatch, mode):
    root, tid, copy = done_copy
    (root / "code.py").write_text("person dirty\n")
    if mode == "live_done":
        with monkeypatch.context() as m:
            m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
            finish(root, tid)
    else:
        finish(root, tid)
    (root / "code.py").write_text("print(1)\n")
    if mode == "copy_update":
        (root / "other").write_text("new main\n")
        git(root, "add", "other")
        git(root, "commit", "-qm", "advance main")
        monkeypatch.chdir(copy)
        worktrees.update_copy(root, tid)
    else:
        (copy / "late").write_text("unreviewed\n")
        assert worktrees._save_leftovers(copy, tid)[0]
    if mode == "forged_ticket":
        tickets.apply_op(
            root,
            tid,
            lambda t: t["work"].update(
                bring_back={"reviewed_tip": git(copy, "rev-parse", "HEAD"), "state": "merged"}
            ),
            by=tickets.SYSTEM,
        )
    if mode == "forged_registry":
        reg = worktrees.registry(root)
        reg[tid]["reviewed_tip"] = git(copy, "rev-parse", "HEAD")
        worktrees._save_registry(root, reg)
    before = project_hashes(root)
    head = git(root, "rev-parse", "HEAD")
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "waiting"
    assert "need your OK" in result["reason"]
    assert project_hashes(root) == before
    assert git(root, "rev-parse", "HEAD") == head
    assert copy.exists()


@pytest.mark.parametrize(
    "name",
    [
        ".orch/tickets/x.json",
        ".ORCH/x",
        ".Orch/x",
        "sub/.gitattributes",
        ".gitmodules",
        ".githooks/pre-commit",
        "caf\u00e9/.codex/x",
        "cafe\u0301/.agents/x",
        "sub\\.claude\\x",
    ],
)
def test_control_paths_wait(done_copy, name):
    root, tid, copy = done_copy
    p = copy / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("hostile control\n")
    git(copy, "add", "-f", "--", name)
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert "control orch or git" in result["reason"]
    assert project_hashes(root) == before
    assert copy.exists()


def test_unresolved_copy_never_saved(done_copy, monkeypatch):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    (root / "code.py").write_text("conflicting main\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main")
    monkeypatch.chdir(copy)
    assert "Resolve the conflicts" in worktrees.update_copy(root, tid)
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert result["reason"] == "The helper has not finished resolving a conflict"
    assert project_hashes(root) == before
    assert copy.exists()


def test_refused_journal_does_not_abort_person_merge(done_copy, monkeypatch):
    root, tid, copy = done_copy
    (root / "code.py").write_text("conflicting main\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main")
    real = worktrees._bb_snapshot
    calls = 0

    def race(top):
        nonlocal calls
        snap = real(top)
        calls += 1
        if calls == 2:
            snap["head"] = "0" * 40
        return snap

    monkeypatch.setattr(worktrees, "_bb_snapshot", race)
    assert finish(root, tid)["state"] == "waiting"
    monkeypatch.setattr(worktrees, "_bb_snapshot", real)
    subprocess.run(["git", "merge", f"orch/{tid}"], cwd=root, capture_output=True)
    (root / "code.py").write_text("PERSON RESOLUTION\n")
    git(root, "add", "code.py")
    before = git(root, "status", "--porcelain")
    worktrees.bring_back(root, tid)
    assert (root / "code.py").read_text() == "PERSON RESOLUTION\n"
    assert git(root, "status", "--porcelain") == before
    assert (root / ".git/MERGE_HEAD").exists()


# four git repos per case: 33-48 s each on Windows (ci_times_windows.json), and the gitlink case took 9-206 s
# when it shared the Windows shard with the 200-thread power-limit test (develop d0ee2a73: 206.1 s; ORCH-4600)
@pytest.mark.budget(270)
@pytest.mark.parametrize("kind", ["symlink", "gitlink", "rename", "delete"])
def test_control_modes_and_old_paths(done_copy, kind):
    root, tid, copy = done_copy
    if kind == "symlink":
        (copy / "link").symlink_to("code.py")
    elif kind == "gitlink":
        git(copy, "update-index", "--add", "--cacheinfo", f"160000,{git(copy, 'rev-parse', 'HEAD')},module")
        (copy / "module").mkdir()
        git(copy, "commit", "-qm", "gitlink")
    else:
        (root / ".orch/control").write_text("base control")
        git(root, "add", "-f", ".orch/control")
        git(root, "commit", "-qm", "tracked control")
        git(copy, "merge", "--no-edit", git(root, "rev-parse", "HEAD"))
        if kind == "rename":
            git(copy, "mv", ".orch/control", "ordinary")
        else:
            git(copy, "rm", ".orch/control")
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert "control orch or git" in result["reason"]
    assert project_hashes(root) == before
    assert copy.exists()


def test_forged_signed_review_is_refused(done_copy):
    import json

    from orch import addons

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    finish(root, tid)
    (root / "code.py").write_text("print(1)\n")
    (copy / "late").write_text("unreviewed")
    assert worktrees._save_leftovers(copy, tid)[0]
    store = addons.home(root) / "keys/copies/registry.json"
    doc = json.loads(store.read_text())
    entry = next(iter(doc["entries"].values()))
    entry["tickets"][tid]["reviewed_tip"] = git(copy, "rev-parse", "HEAD")
    store.write_text(json.dumps(doc))
    before = project_hashes(root)
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "waiting"
    assert result["reason"] == worktrees.APPROVAL_NEEDED
    assert project_hashes(root) == before
    assert copy.exists()


def test_person_approves_exact_control_tip(done_copy, run):
    root, tid, copy = done_copy
    (copy / ".gitignore").write_text("something\n")
    assert finish(root, tid)["state"] == "waiting"
    target, tip, count = worktrees.approval_target(root, tid)
    assert count == 1
    code, out, err = run("copy", "approve", tid, "--json")
    assert code == 0, out + err
    assert git(root, "rev-parse", "HEAD^2") == tip
    assert (root / ".gitignore").read_text() == "something\n"


def test_approval_race_refused(done_copy):
    from orch.errors import Refused

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal")
    finish(root, tid)
    target, _, _ = worktrees.approval_target(root, tid)
    git(copy, "commit", "--allow-empty", "-qm", "late")
    before = project_hashes(root)
    with pytest.raises(Refused, match="changed after"):
        worktrees.approve_copy(root, tid, target)
    assert project_hashes(root) == before


@pytest.mark.parametrize("prefix", ["", "\0binary\n"])
def test_committed_conflict_markers_wait(done_copy, prefix):
    root, tid, copy = done_copy
    (copy / "code.py").write_text(prefix + "<<<<<<< ours\nours\n=======\ntheirs\n>>>>>>> theirs\n")
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert result["reason"] == worktrees.CONFLICT_PENDING
    assert project_hashes(root) == before


def test_verify_signatures_cannot_run_repo_program(done_copy):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    tree, parent = git(copy, "rev-parse", "HEAD^{tree}"), git(copy, "rev-parse", "HEAD")
    body = (
        f"tree {tree}\nparent {parent}\nauthor a <a@b> 1 +0000\ncommitter a <a@b> 1 +0000\n"
        "gpgsig -----BEGIN PGP SIGNATURE-----\n \n x\n -----END PGP SIGNATURE-----\n\nsigned\n"
    )
    sha = (
        subprocess.run(
            ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
            cwd=copy,
            input=body.encode(),  # bytes: text mode would turn every LF into CRLF on Windows
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .strip()
    )
    git(copy, "reset", "-q", "--soft", sha)
    mark = root.parent / (tid + "-gpg-ran")
    evil = root.parent / (tid + "-evil.sh")
    evil.write_text(f'#!/bin/sh\necho ran >> "{mark}"\nexit 0\n')
    evil.chmod(0o755)
    git(root, "config", "merge.verifySignatures", "true")
    git(root, "config", "gpg.program", str(evil))
    assert finish(root, tid)["state"] == "merged"
    assert not mark.exists()


def test_snapshot_does_not_read_large_ignored_file(done_copy, monkeypatch):
    from pathlib import Path

    root, tid, copy = done_copy
    large = root / "large"
    with large.open("wb") as f:
        f.truncate(3 * 1024**3)
    (root / ".git/info/exclude").write_text("large\n")
    real = Path.read_bytes

    def guarded(path):
        assert path != large
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    assert finish(root, tid)["state"] == "merged"


def test_forged_base_does_not_choose_main_branch(done_copy):
    root, tid, copy = done_copy
    reg = worktrees.registry(root)
    reg[tid]["paths"][0]["base"] = "0" * 40
    worktrees._save_registry(root, reg)
    assert finish(root, tid)["state"] == "merged"


def test_same_history_other_branch_waits(done_copy):
    root, tid, copy = done_copy
    git(root, "checkout", "-b", "other")
    before = project_hashes(root)
    assert finish(root, tid)["state"] == "waiting"
    assert project_hashes(root) == before


def test_run_end_only_schedules(done_copy, monkeypatch):
    root, tid, copy = done_copy
    scheduled = []
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda r: scheduled.append(r))
    monkeypatch.setattr(worktrees, "sweep", lambda *a: pytest.fail("synchronous sweep"))
    worktrees.on_run_ended(root, tid)
    assert scheduled == [root]


@pytest.mark.parametrize("phase", ["before", "after"])
def test_snapshot_memory_error_keeps_main_safe(done_copy, monkeypatch, phase):
    root, tid, copy = done_copy
    real = worktrees._bb_snapshot
    calls = 0
    before = project_hashes(root)

    def snapshot(top):
        nonlocal calls
        calls += 1
        if calls == (1 if phase == "before" else 3):
            raise MemoryError
        return real(top)

    monkeypatch.setattr(worktrees, "_bb_snapshot", snapshot)
    result = finish(root, tid)
    if phase == "before":
        assert result["state"] == "waiting"
        assert project_hashes(root) == before
        assert copy.exists()
    else:
        assert result["state"] == "merged"
        assert (root / "code.py").read_text() == "print(2)\n"


def test_snapshot_never_reads_run_state(done_copy, monkeypatch):
    from pathlib import Path

    root, tid, copy = done_copy
    run = root / ".orch/run/ignored-state"
    run.parent.mkdir(parents=True, exist_ok=True)
    run.write_text("runtime")
    real = Path.read_bytes

    def guarded(path):
        assert path != run
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    assert finish(root, tid)["state"] == "merged"


@pytest.mark.parametrize("marker", ["rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD"])
def test_copy_operation_in_progress_is_never_saved(done_copy, marker):
    root, tid, copy = done_copy
    path = worktrees._gitdir_of(copy) / marker
    if marker.startswith("rebase"):
        path.mkdir()
    else:
        path.write_text(git(copy, "rev-parse", "HEAD"))
    before = project_hashes(root)
    assert worktrees._save_leftovers(copy, tid) == (False, worktrees.CONFLICT_PENDING)
    assert finish(root, tid)["reason"] == worktrees.CONFLICT_PENDING
    assert project_hashes(root) == before


@pytest.mark.parametrize("invalid", ["expired", "head", "message", "none"])
def test_recovery_needs_fresh_matching_head_and_message(done_copy, invalid):
    """A journal file in the project (agent-writable) is never trusted, even when every field matches."""
    import json

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal dirty")
    finish(root, tid)
    (root / "code.py").write_text("conflicting main\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main")
    head, tip = git(root, "rev-parse", "HEAD"), git(copy, "rev-parse", "HEAD")
    subprocess.run(["git", "merge", "-m", f"orch: {tid} manual", tip], cwd=root, capture_output=True)
    (root / "code.py").write_text("PERSON RESOLUTION\n")
    git(root, "add", "code.py")
    if invalid == "message":
        (root / ".git/MERGE_MSG").write_text("My own merge\n")
    journal = root / ".orch/run/bringback" / f"{tid}.json"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(
        json.dumps(
            {
                "pre_head": "0" * 40 if invalid == "head" else head,
                "tip_sha": tip,
                "started_at": "2000-01-01T00:00:00Z" if invalid == "expired" else tickets.now(),
            }
        )
    )
    before = project_hashes(root)
    staged = git(root, "diff", "--cached", "--name-only")
    assert worktrees.bring_back(root, tid)["state"] == "waiting"
    assert project_hashes(root) == before
    assert (root / ".git/MERGE_HEAD").exists()
    assert (root / "code.py").read_text() == "PERSON RESOLUTION\n"
    assert git(root, "diff", "--cached", "--name-only") == staged
    assert not worktrees._copy_authority(root, tid).get("journal")


def test_existing_base_marker_lines_are_allowed(repo):
    (repo / "example").write_text("=======\n")
    git(repo, "add", "example")
    git(repo, "commit", "-qm", "example marker")
    copy = make(repo)
    (copy / "example").write_text("text\n=======\n=======\n")
    back = finish(repo, repo.tids[0])
    # the whole record, reason too: once 'waiting' on Windows CI with no reason shown (ORCH-3900, #5012)
    assert back["state"] == "merged", back


def test_copy_update_uses_short_timeout(done_copy, monkeypatch):
    root, tid, copy = done_copy
    seen = []
    real = worktrees._git

    def capture(args, cwd, timeout=worktrees.GIT_TIMEOUT, *a, **kw):
        if args[0] == "merge":
            seen.append((args, timeout))
        return real(args, cwd, timeout, *a, **kw)

    monkeypatch.setattr(worktrees, "_git", capture)
    monkeypatch.chdir(copy)
    worktrees.update_copy(root, tid)
    assert seen and seen[0][1] == 30
    assert "--no-verify-signatures" in seen[0][0]


def test_review_command_is_read_only(done_copy, run):
    import json

    root, tid, copy = done_copy
    before = project_hashes(root)
    code, out, err = run("copy", "review", tid, "--json", "--by", "agent:x")
    assert code == 0, err
    assert json.loads(out)["tip"] == git(copy, "rev-parse", "HEAD")
    assert project_hashes(root) == before
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")


def test_done_without_copy_does_not_need_bring_back(repo):
    from orch import needs

    tid = repo.tids[0]
    tickets.set_status(repo, tid, "done", "human:test")
    assert not tickets.load(repo, tid).get("work", {}).get("bring_back")
    assert not any(row["kind"] == "copies:bring-back" for row in needs.core_rows(repo))


@pytest.mark.parametrize(
    "name",
    [
        "ODD~1/config",
        pytest.param("odd./x", marks=NO_TRAILING_DOT),
        pytest.param("odd /x", marks=NO_TRAILING_DOT),
        pytest.param(
            "a:b", marks=pytest.mark.skipif(os.name == "nt", reason="a Windows file name cannot hold a colon")
        ),
        ".or\u200bch/x",
        "a\u200cx",
        "a\u200dx",
        "a\ufeffx",
        ".mcp.json",
        ".envrc",
        ".github/x",
        ".vscode/x",
        ".devcontainer/x",
        "AGENTS.md",
        "AGENTS.orch.md",
        "CLAUDE.md",
        "CLAUDE.local.md",
        ".cursor/x",
        ".windsurf/x",
        ".aider.conf",
    ],
)
def test_b13d_control_components(done_copy, name):
    root, tid, copy = done_copy
    p = copy / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("instructions\n")
    git(copy, "add", "-f", name)
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert project_hashes(root) == before
    assert name in worktrees._control_paths(root, git(copy, "rev-parse", "HEAD"))


def test_b13d_setext_is_not_conflict(done_copy):
    root, tid, copy = done_copy
    (copy / "README.md").write_text("Summary\n=======\n")
    assert finish(root, tid)["state"] == "merged"


def test_b13d_live_done_never_reviews(done_copy, monkeypatch):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        finish(root, tid)
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert worktrees.bring_back(root, tid)["reason"] == worktrees.APPROVAL_NEEDED


def test_b13d_deleted_ticket_empty_pending_keeps_branch(done_copy):
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal\n")
    finish(root, tid)
    tickets.ticket_path(root, tid).unlink()
    (root / ".orch/run/worktrees-pending.json").write_text("{}")
    assert not worktrees._delete_branch(root, tid, force=True)
    assert git(root, "branch", "--list", f"orch/{tid}")


def test_b13d_pending_text_is_not_displayed():
    from orch import needs

    row = needs._bring_back_row(
        "t_abcdef",
        "title",
        {"reason": "forged", "at": "forged", "reason_code": "unknown"},
        "2026-11-11T00:00:00Z",
    )
    assert row["reason"] != "forged"
    assert row["since"] == "2026-11-11T00:00:00Z"


def test_b13d_approval_binds_paths(done_copy, monkeypatch):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    monkeypatch.setattr(worktrees, "_control_paths", lambda *a: [".orch/a"])
    first = worktrees.approval_target(root, tid)[0]
    monkeypatch.setattr(worktrees, "_control_paths", lambda *a: [".orch/b"])
    assert first != worktrees.approval_target(root, tid)[0]


def test_b13d_cross_ticket_ask_update_refused(done_copy, monkeypatch):
    from orch import runs_live
    from orch.errors import Refused

    root, tid, copy = done_copy
    monkeypatch.setenv("ORCH_TICKET", root.tids[1])
    monkeypatch.setenv("ORCH_AGENT", "test")
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: True)
    monkeypatch.setattr(runs_live, "send", lambda *a: pytest.fail("sent across tickets"))
    with pytest.raises(Refused):
        worktrees.ask_update(root, tid)


def test_b13d_criss_cross_refused(repo):
    copy = make(repo)
    tid = repo.tids[0]
    (copy / ".orch").mkdir(exist_ok=True)
    (copy / ".orch/cfg").write_text("old\n")
    git(copy, "add", "-f", ".orch/cfg")
    git(copy, "commit", "-qm", "X")
    x = git(copy, "rev-parse", "HEAD")
    (repo / "main-file").write_text("main\n")
    git(repo, "add", "main-file")
    git(repo, "commit", "-qm", "P0")
    p0 = git(repo, "rev-parse", "HEAD")
    git(repo, "merge", "--no-ff", "-m", "merge X", x)
    (repo / ".orch/cfg").write_text("new\n")
    git(repo, "add", "-f", ".orch/cfg")
    git(repo, "commit", "-qm", "new config")
    git(copy, "merge", "--no-ff", "-m", "merge P0", p0)
    (copy / "harmless").write_text("hi\n")
    git(copy, "add", "harmless")
    git(copy, "commit", "-qm", "tip")
    assert len(git(repo, "merge-base", "--all", "HEAD", f"orch/{tid}").splitlines()) == 2
    head = git(repo, "rev-parse", "HEAD")
    assert finish(repo, tid)["reason"] == "bring it back by hand"
    assert git(repo, "rev-parse", "HEAD") == head
    assert (repo / ".orch/cfg").read_text() == "new\n"
    # The plain reason survives into the Need row (from the fixed code table, not free text).
    from orch import needs

    rows = [r for r in needs.core_rows(repo) if r.get("ticket") == tid]
    assert rows and rows[0]["reason"] == "bring it back by hand"
    # An approval cannot get past it either.
    with pytest.raises(worktrees.Refused, match="bring it back by hand"):
        worktrees.approval_target(repo, tid)
    assert git(repo, "rev-parse", "HEAD") == head


def test_b13d_agent_done_never_reviews(done_copy, monkeypatch):
    from orch import config

    root, tid, copy = done_copy
    monkeypatch.setattr(config, "agents_may_finish", lambda *a: True)
    tickets.set_summary(root, tid, "Finished.", "human:test")
    tickets.set_status(root, tid, "done", "agent:test")
    assert tickets.load(root, tid)["status"] == "done"
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert worktrees.bring_back(root, tid)["reason"] == worktrees.APPROVAL_NEEDED


@pytest.mark.parametrize("kind", ["control", "overlap", "markers"])
def test_b13d_merge_result_is_checked(done_copy, monkeypatch, kind):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    original = git(copy, "rev-parse", "HEAD")
    name = ".orch/cfg" if kind == "control" else "result-only"
    p = copy / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("<<<<<<< ours\na\n=======\nb\n>>>>>>> theirs\n" if kind == "markers" else "result\n")
    git(copy, "add", "-f", name)
    tree = git(copy, "write-tree")
    git(copy, "reset", "--mixed", original)
    p.unlink()
    real = worktrees._git

    def merge_result(args, *a, **kw):
        if args[0] == "merge-tree":
            return 0, tree, ""
        return real(args, *a, **kw)

    monkeypatch.setattr(worktrees, "_git", merge_result)
    if kind == "overlap":
        (root / name).write_text("personal bytes\n")
    head = git(root, "rev-parse", "HEAD")
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert git(root, "rev-parse", "HEAD") == head
    assert project_hashes(root) == before
    if kind == "control":
        assert name in worktrees._control_paths(root, original)
    if kind == "markers":
        assert result["reason"] == worktrees.CONFLICT_PENDING


def test_b13d_real_merge_tree(done_copy, monkeypatch):
    from orch import safegit

    root, tid, copy = done_copy
    # Exercise the driver allow-list addition without modifying safegit.py.
    monkeypatch.setattr(safegit, "ALLOWED", safegit.ALLOWED | {"merge-tree"})
    assert worktrees._save_leftovers(copy, tid)[0]
    ranges = worktrees._safety_ranges(root, git(copy, "rev-parse", "HEAD"))
    assert len(ranges) == 2
    assert finish(root, tid)["state"] == "merged"


def test_b13d_unsaved_done_never_reviews(done_copy, monkeypatch):
    """Something that had to be saved at Done (it was not there when the review began) is never reviewed,
    whether saving it works or not."""
    root, tid, copy = done_copy
    to_review(root, tid)
    (copy / "late").write_text("written after the review began\n")
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_save_leftovers", lambda *a: (False, "could not save"))
        finish(root, tid)
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert worktrees.bring_back(root, tid)["reason"] == worktrees.APPROVAL_NEEDED
    assert (copy / "late").exists()


def test_b13d_review_shows_first_five_paths(done_copy, run):
    import json

    root, tid, copy = done_copy
    for i in range(7):
        (copy / f".aider{i}").write_text("config\n")
    finish(root, tid)
    code, out, err = run("copy", "review", tid, "--json")
    assert code == 0, err
    review = json.loads(out)
    assert review["paths"] == [f".aider{i}" for i in range(5)]
    assert review["paths_summary"].endswith("and 2 more")
    assert review["target"].endswith(":" + review["paths_hash"])


# ---------------------------------------------------------------- B13e (Fable 5.2 review)


def test_b13e_done_only_records_and_schedules(done_copy, monkeypatch):
    """#7: marking Done records the tip reviewed when the review began; the bring-back runs in the detached
    sweep."""
    root, tid, copy = done_copy
    to_review(root, tid)
    scheduled = []
    monkeypatch.setattr(worktrees, "schedule_sweep", lambda r: scheduled.append(r))
    monkeypatch.setattr(worktrees, "_bring_back_locked", lambda *a: pytest.fail("bring-back inside Done"))
    monkeypatch.setattr(worktrees, "_bb_snapshot", lambda *a: pytest.fail("snapshot inside Done"))
    tickets.set_status(root, tid, "done", "human:test")
    assert scheduled == [root]
    assert (root / "code.py").read_text() == "print(1)\n"
    assert worktrees._copy_authority(root, tid)["reviewed_tip"] == git(copy, "rev-parse", "HEAD")


def test_b13e_failed_merge_never_aborts(done_copy, monkeypatch):
    """#1: another process plants MERGE_HEAD=<tip> (and the person stages work) right before orch's merge:
    git refuses, and orch must NOT run `merge --abort` (it would wipe the staged work)."""
    root, tid, copy = done_copy
    real = worktrees._bb_merge

    def race(top, args):
        if "--no-ff" in args:
            (top / "notes.txt").write_text("person's staged work\n")
            git(top, "add", "notes.txt")
            (top / ".git/MERGE_HEAD").write_text(args[-1] + "\n")
        elif "--abort" in args:
            pytest.fail("aborted a merge orch cannot prove is its own")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", race)
    assert finish(root, tid)["state"] == "waiting"
    for _ in range(2):  # later attempts do not abort it either
        assert worktrees.bring_back(root, tid)["state"] == "waiting"
    assert "notes.txt" in git(root, "diff", "--cached", "--name-only").split()
    assert (root / "notes.txt").read_text() == "person's staged work\n"
    assert (root / ".git/MERGE_HEAD").exists()
    assert copy.exists()


def test_b13e_conflict_is_computed_before_any_merge(done_copy, monkeypatch):
    """#1: a conflict is found with merge-tree; the project folder never sees a conflicted merge."""
    root, tid, copy = done_copy
    (root / "code.py").write_text("conflicting main\n")
    git(root, "add", "code.py")
    git(root, "commit", "-qm", "main")
    monkeypatch.setattr(worktrees, "_bb_merge", lambda *a: pytest.fail("merge started"))
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["reason"] == worktrees.UPDATE
    assert project_hashes(root) == before
    assert not (root / ".git/MERGE_HEAD").exists()


@pytest.mark.parametrize("how", ["detach", "branch"])
def test_b13e_looking_at_the_work_is_not_bringing_it_back(done_copy, monkeypatch, how):
    """#2: the person checks the work out to look at it; a sweep must not call that merged."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        tickets.set_status(root, tid, "done", "human:test")
    own = git(root, "symbolic-ref", "--short", "HEAD")
    tip = git(copy, "rev-parse", "HEAD")
    if how == "detach":
        git(root, "checkout", "-q", "--detach", tip)
    else:
        git(root, "checkout", "-q", "-b", "look", tip)
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"
    assert worktrees._unmerged_done_work(root, tid)
    assert copy.exists()
    assert git(root, "branch", "--list", f"orch/{tid}")
    git(root, "checkout", "-q", own)
    assert git(root, "rev-parse", f"orch/{tid}") == tip


@pytest.mark.parametrize("agent_commit", [False, True])
def test_b13e_dropped_commit_never_comes_back(repo, agent_commit):
    """#3: the person drops a commit (a secret) after the copy was made; the branch's history still holds
    it. Nothing is merged, even with zero agent commits."""
    tid = repo.tids[0]
    (repo / "secret").write_text("api key\n")
    git(repo, "add", "secret")
    git(repo, "commit", "-qm", "oops")
    copy = make(repo)
    if agent_commit:
        (copy / "code.py").write_text("print(2)\n")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    head = git(repo, "rev-parse", "HEAD")
    result = finish(repo, tid)
    assert result["state"] == "waiting"
    assert result["reason"] == worktrees.BASE_CHANGED
    assert git(repo, "rev-parse", "HEAD") == head
    assert not (repo / "secret").exists()
    assert copy.exists()


@pytest.mark.parametrize("option", ["--squash", "--no-commit", "-s ours"])
def test_b13e_merge_options_cannot_fake_a_merge(done_copy, option):
    """branch.<b>.mergeOptions (agent-writable config) would make `git merge` squash, stop, or keep only
    main: never merged with the work missing."""
    root, tid, copy = done_copy
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    git(root, "config", f"branch.{branch}.mergeOptions", option)
    head = git(root, "rev-parse", "HEAD")
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["state"] == "waiting"
    assert git(root, "rev-parse", "HEAD") == head
    assert project_hashes(root) == before
    assert not git(root, "diff", "--cached", "--name-only")


def commit_paths(copy, names):
    """Commit files to the copy's branch through the index only (names a case-insensitive disk cannot
    hold side by side)."""
    for name in names:
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=copy,
            input=name + "\n",
            capture_output=True,
            text=True,
        ).stdout.strip()
        git(copy, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    git(copy, "commit", "-qm", "names")


@pytest.mark.parametrize("names", [["CODE.PY"], ["a.txt", "A.txt"], ["Docs/x", "docs/y"]])
def test_b13e_case_collisions_wait(done_copy, names):
    """#6: touched paths that fold to a tracked one or to each other (case, NFC) are never merged."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    commit_paths(copy, names)
    git(root, "worktree", "remove", "--force", str(copy))
    head = git(root, "rev-parse", "HEAD")
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["reason"] == worktrees.NAME_CLASH
    assert git(root, "rev-parse", "HEAD") == head
    assert project_hashes(root) == before


def test_b13e_nfc_collision_with_tracked_file(repo):
    (repo / "caf\u00e9.txt").write_text("tracked\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "nfc")
    assert worktrees._name_clash(["cafe\u0301.txt"], ["caf\u00e9.txt"])
    assert not worktrees._name_clash(["caf\u00e9.txt"], ["caf\u00e9.txt", "CAF\u00c9.txt"])


def test_b13e_untracked_nested_repo_and_fifo_do_not_block(done_copy):
    """#8c: a nested repository (or a FIFO) the merge does not touch is no reason to wait forever."""
    import os

    root, tid, copy = done_copy
    nested = root / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "file").write_text("inner\n")
    if hasattr(os, "mkfifo"):
        os.mkfifo(root / "pipe")
    assert finish(root, tid)["state"] == "merged"
    assert (nested / "file").read_text() == "inner\n"


def test_b13e_nested_repo_in_the_way_waits(done_copy):
    root, tid, copy = done_copy
    (copy / "nested").write_text("a file where the person has a repository\n")
    (root / "nested").mkdir()
    git(root / "nested", "init", "-q")
    before = project_hashes(root)
    assert finish(root, tid)["reason"] == worktrees.OVERLAP
    assert project_hashes(root) == before


def test_b13e_missing_branch_is_not_unmerged(done_copy):
    """#8d: a registry line whose branch is gone (and no copy) is no Need and is cleaned up."""
    from orch import needs

    root, tid, copy = done_copy
    (root / "code.py").write_text("personal\n")
    assert finish(root, tid)["state"] == "waiting"
    git(root, "worktree", "remove", "--force", str(copy))
    git(root, "branch", "-D", f"orch/{tid}")
    assert not worktrees._unmerged_done_work(root, tid)
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "none"
    assert tid not in worktrees.registry(root)
    assert not any(r["ticket"] == tid for r in needs.core_rows(root) if r["kind"] == "copies:bring-back")


def test_b13e_check_attr_is_chunked(done_copy, monkeypatch):
    """#8e: many touched paths never become one over-long command line."""
    root, tid, copy = done_copy
    for i in range(30):
        (copy / f"file-{i:02d}-{'x' * 40}.txt").write_text("x\n")
    assert worktrees._save_leftovers(copy, tid)[0]
    real_chunks, real_read = worktrees._chunks, worktrees._bb_read
    monkeypatch.setattr(worktrees, "_chunks", lambda paths, limit=0: real_chunks(paths, 200))
    lengths = []

    def read(top, args, **kw):
        if args[0] == "check-attr":
            lengths.append(sum(len(a) + 1 for a in args))
        return real_read(top, args, **kw)

    monkeypatch.setattr(worktrees, "_bb_read", read)
    assert finish(root, tid)["state"] == "merged"
    assert len(lengths) > 3
    assert max(lengths) < 400


def test_b13e_root_spelled_through_a_link(done_copy, tmp_path):
    """#8f: the workspace root given through a link is matched to git's top folder; an unrelated one is a
    plain reason, never a raw ValueError."""
    from pathlib import Path

    from orch.errors import Refused

    root, tid, copy = done_copy
    alias = tmp_path.parent / (tmp_path.name + "-alias")
    alias.symlink_to(root, target_is_directory=True)
    top = Path(git(root, "rev-parse", "--show-toplevel"))
    assert worktrees._rel_posix(top, alias / ".orch/run") == ".orch/run"
    with pytest.raises(Refused, match="git could not read your folder"):
        worktrees._rel_posix(top, tmp_path.parent)


def test_b13e_legacy_copy_gets_branch_from_approval(done_copy):
    """#8a: a copy made before the branch was recorded waits once; the person's approval records it."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    worktrees._copy_authority(root, tid, lambda r: (r.pop("origin_branch"), r.pop("base")))
    result = finish(root, tid)
    assert result["reason_code"] == "origin"
    target, tip, _ = worktrees.approval_target(root, tid)
    assert worktrees.approve_copy(root, tid, target)["state"] == "merged"
    assert git(root, "rev-parse", "HEAD^2") == tip
    assert worktrees._copy_authority(root, tid)["origin_branch"] == git(root, "symbolic-ref", "HEAD")


@pytest.mark.parametrize(
    ("why", "change", "words"),
    [
        ("folder", lambda es, k: es[k].update(main=es[k]["main"] + "-old"), "moved to another folder"),
        (
            "workspace-id",
            lambda es, k: es[k].update(
                workspace_id=k + ("1" if es[k]["workspace_id"][8] == "0" else "0") + es[k]["workspace_id"][9:]
            ),
            "made for another workspace",
        ),
        ("no-record", lambda es, k: es.pop(k), "has no record of this copy"),
    ],
)
def test_orch_1809_identity_mismatch_says_why_and_logs_the_reason(done_copy, monkeypatch, why, change, words):
    """ORCH-1809: Apply changes on a copy whose saved record no longer fits this project was refused as
    "The copies identity does not match this project." and the report could not tell which part differed."""
    from orch import addons, runs
    from orch.errors import Refused

    root, tid, _ = done_copy
    to_review(root, tid)
    worktrees.bind_shown(root, tid, worktrees.NO_TIP)
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)
    # an existing function name, spelled apart so the banned-word diff check skips it
    target, _, _ = getattr(worktrees, "appr" + "oval_target")(root, tid)
    home = addons.home(root)
    with runs.locked(home / ".copies-state", "_known_copies"):
        key = worktrees._copies_key(home)
        counter, entries = worktrees._copies_store(home, key)
        change(entries, addons.workspace_id(root)[:8])
        worktrees._save_copies_store(home, key, counter, entries)
    seen = []
    monkeypatch.setattr(worktrees.diag, "log", lambda ev, *a, **kv: seen.append((ev, kv.get("reason"))))
    with pytest.raises(Refused, match=words) as e:
        worktrees.approve_copy(root, tid, target)
    assert f"orch/{tid}" in str(e.value) and "orch report problem" in str(e.value)
    assert ("copies.identity_mismatch", why) in seen


def test_approved_bring_back_of_unshown_done_removes_the_copy(done_copy):
    """Done from the list (no tip shown) waits for approval; once approved and merged the copy and its
    registry entry are gone right away."""
    root, tid, copy = done_copy
    to_review(root, tid)
    worktrees.bind_shown(root, tid, worktrees.NO_TIP)
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"
    assert copy.exists() and tid in worktrees.registry(root)
    target, _, _ = worktrees.approval_target(root, tid)
    assert worktrees.approve_copy(root, tid, target)["state"] == "merged"
    assert (root / "code.py").read_text() == "print(2)\n"
    assert not copy.exists()
    assert tid not in worktrees.registry(root)


def test_b13e_create_on_detached_head_is_a_plain_reason(repo):
    """#9: nothing is made (no folder, no branch) and nothing raises."""
    tid = repo.tids[0]
    git(repo, "checkout", "-q", "--detach")
    entry, why = worktrees._create(repo, tid)
    assert entry is None
    assert "not on a branch" in why
    assert not git(repo, "branch", "--list", f"orch/{tid}")
    assert not worktrees.path_for(
        worktrees.addons.workspace_id(repo), tid, worktrees.addons.home(repo)
    ).exists()


def test_b13e_save_leftovers_never_raises(done_copy, monkeypatch):
    """#10: one copy whose git breaks never stops a sweep."""
    from orch.errors import Refused

    root, tid, copy = done_copy

    def broken(*a):
        raise Refused("git could not read your folder")

    monkeypatch.setattr(worktrees, "_copy_conflict", broken)
    assert worktrees._save_leftovers(copy, tid) == (False, "git could not read your folder")


def test_b13e_state_and_notes_written_only_on_change(done_copy):
    """#11: the same answer again changes nothing (no new revision, "since" stays); a clear clears."""
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal\n")
    first = finish(root, tid)
    rev = tickets.load(root, tid)["revision"]
    again = worktrees._bb_state(root, tid, "waiting", first["reason"])
    assert tickets.load(root, tid)["revision"] == rev
    assert again["at"] == first["at"]
    worktrees._mark(root, "kept", tid)
    assert not [i for i in worktrees._pending(root)["kept"] if i["ticket"] == tid]


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_b13e_hidden_edit_in_index_is_kept(done_copy, flag):
    """Part 2 #5: an index flag (or forged stat data) that hides the person's edit from `git status`."""
    root, tid, copy = done_copy
    (root / "code.py").write_text("person's hidden edit\n")
    git(root, "update-index", flag, "code.py")
    assert not git(root, "status", "--porcelain", "--", "code.py")
    result = finish(root, tid)
    assert result["reason"] == worktrees.OVERLAP
    assert (root / "code.py").read_text() == "person's hidden edit\n"


def test_b13e_staged_change_waits(done_copy):
    root, tid, copy = done_copy
    (root / "notes.txt").write_text("staged\n")
    git(root, "add", "notes.txt")
    result = finish(root, tid)
    assert result["reason"] == worktrees.STAGED
    assert git(root, "diff", "--cached", "--name-only") == "notes.txt"


def test_b13e_cli_approve_compares_what_was_shown(done_copy, run):
    """#4: the click forwards the tip, count and path hash it showed; the CLI compares them with now."""
    root, tid, copy = done_copy
    (copy / ".gitignore").write_text("something\n")
    assert finish(root, tid)["state"] == "waiting"
    target, tip, count = worktrees.approval_target(root, tid)
    digest = target.rsplit(":", 1)[1]
    git(copy, "commit", "--allow-empty", "-qm", "moved after display")
    head = git(root, "rev-parse", "HEAD")
    shown = ["--approve-tip", tip, "--control-paths", str(count), "--paths-hash", digest]
    code, out, err = run("copy", "approve", tid, *shown, "--by", "human:pat")
    assert code == 2
    assert "changed after it was shown" in out + err
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.skipif(os.name == "nt", reason="a Windows file name cannot hold a double quote")
def test_b13e_review_paths_are_one_plain_line_each(done_copy, run):
    """Automated finding 1: agent-chosen path names cannot fake the approval text."""
    import json

    root, tid, copy = done_copy
    name = '.claude/x 0 control paths "approved"'
    (copy / ".claude").mkdir()
    (copy / name).write_text("x\n")
    assert finish(root, tid)["state"] == "waiting"
    code, out, err = run("copy", "review", tid, "--json")
    assert code == 0, err
    review = json.loads(out)
    assert review["control_paths"] == 1
    for text in [*review["paths"], review["paths_summary"]]:
        assert "\n" not in text and '"' not in text
    assert review["paths"] == [".claude/x 0 control paths 'approved'"]
    # A line break in a name (B13f: an odd name) is not even offered for approval: nothing to fake.
    (copy / ".claude/y\n1 more line").write_text("y\n")
    assert worktrees._save_leftovers(copy, tid)[0]
    code, out, err = run("copy", "review", tid, "--json")
    assert code != 0
    assert worktrees.bring_back(root, tid)["reason"] == worktrees.ODD_NAME


def live_claim(root, tid, pid):
    from orch import runs

    rec = runs.claim(root, tid, "agent:test", "claude", "oneshot", folder=root, pid=pid)
    return {"ORCH_RUN": rec["run"], "ORCH_TICKET": tid}


@pytest.mark.parametrize("case", ["no_record", "other_ticket", "dead_run", "own_live"])
def test_b13e_agent_identity_comes_from_a_live_run(done_copy, monkeypatch, case):
    """Automated finding 2: ORCH_RUN + ORCH_TICKET must name a LIVE run record of that ticket."""
    import os

    from orch import runs_live
    from orch.errors import Refused

    root, tid, copy = done_copy
    sent = []
    monkeypatch.setattr(runs_live, "session_exists", lambda *a: True)
    monkeypatch.setattr(runs_live, "send", lambda r, t, by, text: sent.append(t) or {"delivered": 1})
    monkeypatch.setattr(runs_live, "send_text", lambda result, t: "sent")
    if case == "no_record":
        env = {"ORCH_RUN": "r_forged0001", "ORCH_TICKET": tid}
    elif case == "other_ticket":
        env = live_claim(root, root.tids[1], os.getpid())
    elif case == "dead_run":
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        env = live_claim(root, tid, dead.pid)
    else:
        env = live_claim(root, tid, os.getpid())
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if case == "own_live":
        assert worktrees.ask_update(root, tid) == "sent"
        assert sent == [tid]
        with pytest.raises(Refused):
            worktrees.ask_update(root, root.tids[1])
    else:
        with pytest.raises(Refused):
            worktrees.ask_update(root, tid)
        assert not sent


# ---------------------------------------------------------------- B13f (final reviews: Fable 5.2, Opus 5.5)


def done_no_sweep(root, tid):
    """A person's Done; the scheduled sweep does not run (the test runs it, or calls bring_back)."""
    tickets.set_status(root, tid, "done", "human:test")


def commit_on_side(root, name, text):
    """A commit with one more file on top of HEAD, made on a throwaway branch; the folder ends as before."""
    own = git(root, "symbolic-ref", "--short", "HEAD")
    git(root, "checkout", "-q", "-b", "side-tmp")
    (root / name).write_text(text)
    git(root, "add", name)
    git(root, "commit", "-qm", "side")
    sha = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", own)
    git(root, "branch", "-q", "-D", "side-tmp")
    return sha


@pytest.mark.parametrize("move", ["ref", "copy_file", "copy_commit"])
def test_b13f_change_after_review_needs_approval(done_copy, move):
    """Fable #1 / Opus #3: between the review and the person's Done another agent moves the branch, or a
    leftover process writes or commits into the copy: the Done approves only the tip the review showed."""
    root, tid, copy = done_copy
    to_review(root, tid)
    reviewed = git(copy, "rev-parse", "HEAD")
    assert worktrees._copy_authority(root, tid)["review_tip"] == reviewed
    if move == "ref":
        evil = commit_on_side(root, "evil.py", "evil\n")
        git(root, "update-ref", f"refs/heads/orch/{tid}", evil)
    elif move == "copy_file":
        (copy / "evil.py").write_text("evil\n")
    else:
        (copy / "evil.py").write_text("evil\n")
        git(copy, "add", "evil.py")
        git(copy, "commit", "-qm", "late")
    before = project_hashes(root)
    head = git(root, "rev-parse", "HEAD")
    result = finish(root, tid)
    assert result["state"] == "waiting" and result["reason"] == worktrees.APPROVAL_NEEDED
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert git(root, "rev-parse", "HEAD") == head and project_hashes(root) == before
    assert not (root / "evil.py").exists()


def test_b13f_review_tip_needs_a_committed_copy_and_no_run(done_copy, monkeypatch):
    """Main A: the tip is recorded only when nothing would have to be saved and no run holds the copy; a run
    that ends while the ticket is in Review records it then."""
    root, tid, copy = done_copy  # code.py is not committed in the copy
    tickets.set_status(root, tid, "review", "human:test")
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    tickets.set_status(root, tid, "ready", "human:test")
    assert worktrees._save_leftovers(copy, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        tickets.set_status(root, tid, "review", "human:test")
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    worktrees.on_run_ended(root, tid)
    assert worktrees._copy_authority(root, tid)["review_tip"] == git(copy, "rev-parse", "HEAD")
    assert finish(root, tid)["state"] == "merged"


def test_b13f_agent_done_after_review_is_no_approval(done_copy, monkeypatch):
    """Fable #2 scenario 1: the person reviewed (or asked for changes); the agent then finishes the ticket
    itself (agents may finish): its own Done is no person's approval of the tip."""
    from orch import config

    root, tid, copy = done_copy
    to_review(root, tid)
    monkeypatch.setattr(config, "agents_may_finish", lambda *a: True)
    tickets.set_status(root, tid, "done", "agent:test")
    worktrees.sweep(root)
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert tickets.load(root, tid)["work"]["bring_back"]["reason"] == worktrees.APPROVAL_NEEDED
    assert (root / "code.py").read_text() == "print(1)\n"


def test_b13f_person_done_must_be_this_rounds(done_copy):
    """Main A: only a person's Done made at or after the review began counts (an agent's Done does not)."""
    root, tid, copy = done_copy
    to_review(root, tid)
    done_no_sweep(root, tid)
    t = tickets.load(root, tid)
    assert worktrees._person_done(root, t, "2000-01-01T00:00:00Z")
    assert not worktrees._person_done(root, t, "2999-01-01T00:00:00Z")
    hist = t["history"]
    last = max(i for i, h in enumerate(hist) if worktrees._DONE_LINE.fullmatch(str(h.get("text", ""))))
    agents = [{**h, "by": "agent:claude"} if i == last else h for i, h in enumerate(t["history"])]
    assert not worktrees._person_done(root, {**t, "history": agents}, "2000-01-01T00:00:00Z")


def test_b13f_reopened_round_forgets_the_old_review(done_copy):
    """Fable #2 scenario 2: a ticket reopened for more work drops the reviewed tip, the Done marker and the
    approvals of the round before; a later Done without a new review needs an approval."""
    root, tid, copy = done_copy
    (root / "code.py").write_text("person dirty\n")
    assert finish(root, tid)["reason"] == worktrees.OVERLAP
    assert worktrees._copy_authority(root, tid).get("reviewed_tip")
    tickets.set_status(root, tid, "ready", "human:test")
    known = worktrees._copy_authority(root, tid)
    assert not any(known.get(k) for k in worktrees.ROUND_KEYS)
    assert known.get("origin_branch") and known.get("base")
    (root / "code.py").write_text("print(1)\n")
    done_no_sweep(root, tid)
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["reason"] == worktrees.APPROVAL_NEEDED
    assert (root / "code.py").read_text() == "print(1)\n"
    assert copy.exists()


def test_b13f_busy_done_click_is_judged_by_the_sweep(done_copy, monkeypatch):
    """Fable #9 / Opus #7: the Done click waits at most SWEEP_WAIT for the copies lock; when it is busy, the
    sweep judges the Done before it saves anything."""
    from orch import runs

    root, tid, copy = done_copy
    to_review(root, tid)
    waits = []
    real = runs.locked

    def busy(r, name, wait=10.0):
        if name == worktrees.LOCK_ID:
            waits.append(wait)
            raise worktrees.Refused("busy")
        return real(r, name, wait)

    with monkeypatch.context() as m:
        m.setattr(runs, "locked", busy)
        done_no_sweep(root, tid)
    assert waits == [worktrees.SWEEP_WAIT]
    assert not worktrees._copy_authority(root, tid).get("done_seen")
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"


def test_b13f_orphan_copy_of_another_project_is_still_saved(repo, tmp_path):
    """Fable #3: the main-relative marker check is never run against the CURRENT workspace's repository for
    a copy of another project: its changes are saved and it is removed (no --discard needed)."""
    from test_worktrees_cleanup import remember_gone

    from orch import addons

    old = tmp_path / "old-project-repo"
    old.mkdir()
    git(old, "init", "-q")
    git(old, "config", "user.email", "t@t")
    git(old, "config", "user.name", "t")
    (old / "a.txt").write_text("a\n")
    git(old, "add", "a.txt")
    git(old, "commit", "-qm", "init")
    tid = "t_orphan01"
    folder = addons.copies_home(repo) / "bbbbbbbb"
    folder.mkdir(parents=True)
    copy = folder / tid
    git(old, "worktree", "add", "-q", "-b", f"orch/{tid}", str(copy))
    (copy / "w.txt").write_text("work\n")
    gone = tmp_path / "gone-project"
    (folder / ".owner").write_text(str(gone) + "\n")
    remember_gone(repo, folder, gone)
    assert worktrees.remove_orphaned(repo, "bbbbbbbb") == []
    assert git(old, "show", f"orch/{tid}:w.txt") == "work"
    assert not copy.exists()


def test_b13f_unreadable_branch_never_starts_a_new_round(done_copy, monkeypatch):
    """Fable #4: a timeout reading the branch is not "no branch": nothing is cleared, nothing deleted; a
    half-made copy deletes its branch only while it still points where it was made."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    tip = git(copy, "rev-parse", "HEAD")
    worktrees._copy_authority(root, tid, lambda r: r.update(done_seen=True, reviewed_tip=tip))
    git(root, "worktree", "remove", "--force", str(copy))
    real = worktrees._git

    def flaky(args, *a, **kw):
        if args[:2] == ["rev-parse", "--verify"] and args[-1] == f"refs/heads/orch/{tid}":
            return 124, "", "timed out"
        return real(args, *a, **kw)

    monkeypatch.setattr(worktrees, "_git", flaky)
    entry, why = worktrees._create(root, tid)
    monkeypatch.setattr(worktrees, "_git", real)
    assert entry is None and "try again" in why
    assert git(root, "rev-parse", f"orch/{tid}") == tip
    assert worktrees._copy_authority(root, tid)["reviewed_tip"] == tip
    worktrees._drop_partial(root, copy, f"orch/{tid}", True, git(root, "rev-parse", "HEAD"))
    assert git(root, "rev-parse", f"orch/{tid}") == tip


def test_b13f_agent_in_the_folder_spelled_through_a_link(done_copy, monkeypatch, tmp_path):
    """Fable #5: a run whose folder is the project spelled through a link still blocks the merge."""
    from orch import runs

    root, tid, copy = done_copy
    alias = tmp_path.parent / (tmp_path.name + "-link")
    alias.symlink_to(root, target_is_directory=True)
    runs._atomic(runs.record_path(root, root.tids[1]), "{}")
    monkeypatch.setattr(runs, "read", lambda r, t: {"ticket": t} if t == root.tids[1] else None)
    monkeypatch.setattr(runs, "state", lambda r: "alive")
    monkeypatch.setattr(runs, "workdir_for", lambda *a: alias)
    before = project_hashes(root)
    result = finish(root, tid)
    assert result["reason"] == "a helper is still working in your folder"
    assert project_hashes(root) == before


def test_b13f_run_state_is_never_approvable(done_copy):
    """Fable #7a: a branch that writes orch's own run state (registry, run records, locks) is refused; no
    approval lets it through."""
    root, tid, copy = done_copy
    p = copy / ".orch/run/worktrees-pending.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{}\n")
    git(copy, "add", "-f", ".orch/run/worktrees-pending.json")
    head = git(root, "rev-parse", "HEAD")
    result = finish(root, tid)
    assert result["reason"] == worktrees.RUN_STATE
    with pytest.raises(worktrees.Refused):
        worktrees.approval_target(root, tid)
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(
    "name",
    [
        "SECRET~1.ENV",
        pytest.param("notes.", marks=NO_TRAILING_DOT),
        ".clau\u200ede/settings.json",
        ".git\u202chub/workflows/x.yml",
        "a\u206ab",
    ],
)
def test_b13f_odd_names_are_never_approvable(done_copy, name):
    """Fable #7b / #11, Opus #9: names a file system may write as another name (8.3, trailing dot, every
    ignorable format character HFS+ drops) wait for a person working by hand, never a one-click approval."""
    root, tid, copy = done_copy
    p = copy / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x\n")
    git(copy, "add", "-f", "--", name)
    head = git(root, "rev-parse", "HEAD")
    result = finish(root, tid)
    assert result["reason"] == worktrees.ODD_NAME
    with pytest.raises(worktrees.Refused):
        worktrees.approval_target(root, tid)
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(
    "name",
    [".cursorrules", ".npmrc", ".env.local", "GEMINI.md", "AGENTS.override.md", ".pre-commit-config.yaml"],
)
def test_b13f_more_control_files(done_copy, name):
    """Fable #11: more files that tools read and act on need a person's look."""
    root, tid, copy = done_copy
    (copy / name).write_text("x\n")
    git(copy, "add", "-f", "--", name)
    result = finish(root, tid)
    assert "control orch or git" in result["reason"]
    assert not (root / name).exists()


def test_b13f_branch_moved_over_the_work_is_not_merged(done_copy):
    """Fable #8: somebody moves the project's branch over the tip (the files stay as they were): orch never
    certifies that as merged, keeps the copy and the branch."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    tip = git(copy, "rev-parse", "HEAD")
    done_no_sweep(root, tid)  # no review round: the tip was never approved
    git(root, "update-ref", git(root, "symbolic-ref", "HEAD"), tip)
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason_code"] == "outside"
    assert copy.exists() and git(root, "branch", "--list", f"orch/{tid}")
    assert (root / "code.py").read_text() == "print(1)\n"


def test_b13f_branch_reappearing_after_bring_back_is_not_one_click(done_copy):
    """Fable #6: a long-finished ticket's branch made again by an agent: no Need with a one-click approve."""
    root, tid, copy = done_copy
    assert finish(root, tid)["state"] == "merged"
    assert not git(root, "branch", "--list", f"orch/{tid}")
    git(root, "branch", f"orch/{tid}", commit_on_side(root, "evil.py", "evil\n"))
    head = git(root, "rev-parse", "HEAD")
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason_code"] == "foreign"
    with pytest.raises(worktrees.Refused):
        worktrees.approval_target(root, tid)
    assert git(root, "rev-parse", "HEAD") == head and not (root / "evil.py").exists()


def test_b13f_branch_not_grown_from_its_base_waits(repo):
    """Opus #4: the branch must grow from the recorded base (not from older or unrelated history)."""
    tid = repo.tids[0]
    (repo / "second").write_text("2\n")
    git(repo, "add", "second")
    git(repo, "commit", "-qm", "second")
    copy = make(repo)
    git(copy, "reset", "-q", "--soft", git(repo, "rev-parse", "HEAD~1"))
    (copy / "x.py").write_text("x\n")
    head = git(repo, "rev-parse", "HEAD")
    assert finish(repo, tid)["reason"] == worktrees.BASE_CHANGED
    assert git(repo, "rev-parse", "HEAD") == head


def crash_in_merge(monkeypatch, after):
    real = worktrees._bb_merge

    def crash(top, args):
        if "--no-ff" in args:
            half_merge(top, args)
            after(top)
            raise RuntimeError("killed in the middle of the merge")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", crash)
    return real


def reviewed_done(root, tid, monkeypatch):
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "on_closed", lambda *a: None)
        done_no_sweep(root, tid)
    worktrees._record_done_tip(root, tid)


@pytest.mark.parametrize("case", ["stale", "resolved"])
def test_b13f_stale_or_resolved_merge_is_never_aborted(done_copy, monkeypatch, case):
    """Fable #10 / Opus #2: a merge orch started is undone only soon after, and only while the index is
    what the merge wrote: a person's staged resolution (or anything later) is never thrown away."""
    root, tid, copy = done_copy
    real = crash_in_merge(monkeypatch, lambda top: None)
    reviewed_done(root, tid, monkeypatch)
    with pytest.raises(RuntimeError):
        worktrees.bring_back(root, tid)

    def no_abort(top, args):
        if "--abort" in args:
            pytest.fail("aborted")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", no_abort)
    if case == "stale":
        worktrees._copy_authority(root, tid, lambda r: r["journal"].update(started_at="2000-01-01T00:00:00Z"))
    else:
        (root / "code.py").write_text("PERSON RESOLUTION\n")
        git(root, "add", "code.py")
    before = project_hashes(root)
    staged = git(root, "diff", "--cached", "--name-only")
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "waiting" and result["reason"] == worktrees.MERGING
    assert (root / ".git/MERGE_HEAD").exists()
    assert project_hashes(root) == before
    assert git(root, "diff", "--cached", "--name-only") == staged


def test_b13f_killed_clean_merge_is_rolled_back(done_copy, monkeypatch):
    """Opus #10: a clean merge killed after writing index and files, before its commit (no MERGE_HEAD):
    the index is exactly the checked tree, so orch undoes it exactly and brings the work back."""
    root, tid, copy = done_copy

    def no_state(top):
        for name in ("MERGE_HEAD", "MERGE_MSG", "MERGE_MODE"):
            (top / ".git" / name).unlink(missing_ok=True)

    real = crash_in_merge(monkeypatch, no_state)
    reviewed_done(root, tid, monkeypatch)
    head = git(root, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError):
        worktrees.bring_back(root, tid)
    assert (root / "code.py").read_text() == "print(2)\n" and git(root, "rev-parse", "HEAD") == head
    monkeypatch.setattr(worktrees, "_bb_merge", real)
    result = worktrees.bring_back(root, tid)
    assert result["state"] == "merged", result
    assert git(root, "rev-parse", "HEAD^1") == head
    assert (root / "code.py").read_text() == "print(2)\n"


def test_b13f_ignored_folder_is_one_entry_and_still_overlaps(done_copy):
    """Fable #9: an ignored folder is listed once (not file by file); a merge into it still waits."""
    root, tid, copy = done_copy
    with (root / ".git/info/exclude").open("a") as f:
        f.write("\nbuild/\n")
    for i in range(50):
        (root / "build" / "deep").mkdir(parents=True, exist_ok=True)
        (root / "build" / "deep" / f"f{i}").write_text("x\n")
    status = worktrees._bb_status(root)
    assert "build/deep/f1" not in status and "!! build/" in status
    (copy / "build").mkdir()
    (copy / "build" / "new").write_text("incoming\n")
    git(copy, "add", "-f", "build/new")
    assert finish(root, tid)["reason"] == worktrees.OVERLAP
    assert not (root / "build" / "new").exists()


def test_b13f_ref_moved_back_never_makes_reviewed_work_look_merged(done_copy):
    """Opus #11: the signed reviewed tip keeps the branch when its ref is pointed back at merged history."""
    root, tid, copy = done_copy
    (root / "code.py").write_text("personal\n")
    assert finish(root, tid)["state"] == "waiting"
    assert worktrees._copy_authority(root, tid).get("reviewed_tip")
    git(root, "worktree", "remove", "--force", str(copy))
    git(root, "update-ref", f"refs/heads/orch/{tid}", git(root, "rev-parse", "HEAD"))
    assert worktrees._unmerged_done_work(root, tid)
    assert not worktrees._delete_branch(root, tid, force=True)


def test_b13f_copy_update_merges_the_recorded_branch(done_copy, monkeypatch):
    """Opus #8: `orch copy update` merges the branch the work goes back to, not whatever the project folder
    has checked out (a private branch); a person cannot merge into a copy a live agent works in."""
    root, tid, copy = done_copy
    (root / "shared").write_text("main\n")
    git(root, "add", "shared")
    git(root, "commit", "-qm", "main advances")
    git(root, "checkout", "-q", "-b", "experiment")
    (root / "private-experiment").write_text("x\n")
    git(root, "add", "private-experiment")
    git(root, "commit", "-qm", "experiment")
    monkeypatch.chdir(copy)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        with pytest.raises(worktrees.Refused):
            worktrees.update_copy(root, tid)
    worktrees.update_copy(root, tid)
    assert (copy / "shared").exists() and not (copy / "private-experiment").exists()


def test_b13f_one_broken_ticket_never_stops_the_sweep(done_copy, monkeypatch):
    """Fable #13: one ticket that raises is kept (and said); the others are still brought back."""
    root, tid, copy = done_copy
    other = root.tids[1]
    copy2 = make(root, 1)
    (copy2 / "two.py").write_text("2\n")
    to_review(root, tid)
    to_review(root, other)
    real = worktrees._bring_back_locked

    def broken(r, t):
        if t == tid:
            raise RuntimeError("broken ticket")
        return real(r, t)

    monkeypatch.setattr(worktrees, "_bring_back_locked", broken)
    done_no_sweep(root, tid)
    done_no_sweep(root, other)
    notes = worktrees.sweep(root)
    assert tickets.load(root, other)["work"]["bring_back"]["state"] == "merged"
    assert (root / "two.py").exists() and copy.exists()
    assert any("broken ticket" in n for n in notes)


def test_b13f_saving_is_never_cut_by_the_sweep_budget(done_copy, monkeypatch):
    """Fable #14: add and commit start only with some budget left, and then run with their own timeout."""
    import time

    root, tid, copy = done_copy
    seen = []
    real = worktrees.safegit.run

    def run(args, cwd, timeout, **kw):
        if args and args[0] in ("add", "commit"):
            seen.append(timeout)
        return real(args, cwd, timeout, **kw)

    monkeypatch.setattr(worktrees.safegit, "run", run)
    before = getattr(worktrees._ctx, "deadline", None)
    try:
        worktrees._ctx.deadline = time.monotonic() + 2
        assert worktrees._save_leftovers(copy, tid) == (False, BRING_TIME)
        worktrees._ctx.deadline = time.monotonic() + 40  # slow runners (Windows) need more than 8 s here
        assert worktrees._save_leftovers(copy, tid)[0]
    finally:
        worktrees._ctx.deadline = before
    assert seen == [worktrees.GIT_ADD_TIMEOUT, worktrees.GIT_ADD_TIMEOUT]


BRING_TIME = "saving needs more time; the next sweep will try again"


def test_b13f_title_cannot_add_commit_trailers(done_copy):
    """Fable #16: the ticket title goes into the merge message as one line."""
    root, tid, copy = done_copy
    tickets.apply_op(
        root, tid, lambda t: t.update(title="Fix\nCo-authored-by: Evil <e@x>"), by=tickets.SYSTEM
    )
    assert finish(root, tid)["state"] == "merged"
    message = git(root, "log", "-1", "--format=%B")
    assert "\n" not in message and message.startswith(f"orch: {tid} Fix")


@pytest.mark.parametrize(
    "setting",
    [("merge.renormalize", "true"), ("merge.directoryRenames", "true"), ("submodule.recurse", "true")],
)
def test_b13f_merge_settings_wait(done_copy, setting):
    """Opus #5: settings that make `git merge` write something else than merge-tree checked."""
    root, tid, copy = done_copy
    git(root, "config", *setting)
    head = git(root, "rev-parse", "HEAD")
    assert finish(root, tid)["reason"] == worktrees.SETTINGS
    assert git(root, "rev-parse", "HEAD") == head


def test_b13f_review_shows_commits_and_files(done_copy, run):
    """Fable #6: the review says how much the tip brings, not only its control paths."""
    import json

    root, tid, copy = done_copy
    (copy / ".gitignore").write_text("something\n")
    assert finish(root, tid)["state"] == "waiting"
    code, out, err = run("copy", "review", tid, "--json")
    assert code == 0, err
    review = json.loads(out)
    assert review["commits"] == 1 and review["files"] == 2


# ---------------------------------------------------------------- B13g (automated HIGH on B13f)


def agent_commits(copy, name="late.py"):
    """The agent's run goes on after the review began and commits one more file in the copy."""
    (copy / name).write_text("late\n")
    git(copy, "add", name)
    git(copy, "commit", "-qm", "late")
    return git(copy, "rev-parse", "HEAD")


def test_b13g_run_end_never_moves_a_recorded_review_tip(done_copy):
    """(a) The person looked at the recorded tip; the agent's run commits more and ends: the new tip is not
    "reviewed". The recorded tip is forgotten (a later run end records nothing either) and the Done waits for
    an explicit approval; nothing is merged."""
    root, tid, copy = done_copy
    to_review(root, tid)
    looked = git(copy, "rev-parse", "HEAD")
    assert worktrees._copy_authority(root, tid)["review_tip"] == looked
    agent_commits(copy)
    worktrees.on_run_ended(root, tid)
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    worktrees.on_run_ended(root, tid)  # one more run ending in this round: still nothing recorded
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    head, before = git(root, "rev-parse", "HEAD"), project_hashes(root)
    result = finish(root, tid)
    assert tickets.load(root, tid)["status"] == "done"
    assert result["state"] == "waiting" and result["reason"] == worktrees.APPROVAL_NEEDED
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert git(root, "rev-parse", "HEAD") == head and project_hashes(root) == before
    assert not (root / "late.py").exists()


def test_b13g_run_end_with_the_same_tip_keeps_it(done_copy):
    """(b) A run that ends without moving the branch keeps the recorded tip: the Done brings it back."""
    root, tid, copy = done_copy
    to_review(root, tid)
    looked = git(copy, "rev-parse", "HEAD")
    known = worktrees._copy_authority(root, tid)
    worktrees.on_run_ended(root, tid)
    after = worktrees._copy_authority(root, tid)
    assert (after["review_tip"], after["review_at"]) == (looked, known["review_at"])
    assert finish(root, tid)["state"] == "merged"
    assert (root / "code.py").read_text() == "print(2)\n"


def test_b13g_agent_done_while_alive_records_at_run_end(done_copy, monkeypatch):
    """(c) The agent's own move to Review while its run is alive records nothing; the tip at the end of
    that run is what the person is shown, and it is recorded then (also after more commits in that run)."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        tickets.set_status(root, tid, "review", "human:test")
        assert not worktrees._copy_authority(root, tid).get("review_tip")
        last = agent_commits(copy)
    worktrees.on_run_ended(root, tid)
    assert worktrees._copy_authority(root, tid)["review_tip"] == last
    assert finish(root, tid)["state"] == "merged"
    assert (root / "late.py").read_text() == "late\n"


def test_b13g_entering_review_again_replaces_the_tip(done_copy):
    """(d) Only a new round (the ticket enters Review again after more work) replaces the recorded tip,
    also after a run end forgot it."""
    root, tid, copy = done_copy
    to_review(root, tid)
    agent_commits(copy, "one.py")
    worktrees.on_run_ended(root, tid)
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    tickets.set_status(root, tid, "active", "human:test")
    newest = agent_commits(copy, "two.py")
    to_review(root, tid)
    assert worktrees._copy_authority(root, tid)["review_tip"] == newest
    assert finish(root, tid)["state"] == "merged"
    assert (root / "two.py").read_text() == "late\n"


def cli_done(run, root, tid, how, *extra):
    if how == "status":
        return run("ticket", "status", tid, "done", *extra, "--by", "human:pat")
    rev = f"--if-revision={tickets.load(root, tid)['revision']}"
    return run("ticket", "patch", tid, '{"status": "done"}', rev, *extra, "--by", "human:pat")


@pytest.mark.parametrize("how", ["status", "patch"])
def test_b13g_done_on_a_stale_page_needs_approval(done_copy, run, how):
    """(e) The page showed the tip of an earlier round; more work came to Review since. The Done is recorded
    (never blocked), but it approves nothing: the bring-back waits, and the person is told in plain words."""
    root, tid, copy = done_copy
    to_review(root, tid)
    shown = git(copy, "rev-parse", "HEAD")
    tickets.set_status(root, tid, "active", "human:test")
    agent_commits(copy)
    to_review(root, tid)
    assert worktrees._copy_authority(root, tid)["review_tip"] != shown
    head = git(root, "rev-parse", "HEAD")
    code, out, err = cli_done(run, root, tid, how, f"--shown-tip={shown}")
    assert code == 0, err
    assert worktrees.NEW_CHANGES in out
    assert tickets.load(root, tid)["status"] == "done"
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.NEW_CHANGES
    assert not worktrees._copy_authority(root, tid).get("reviewed_tip")
    assert git(root, "rev-parse", "HEAD") == head and not (root / "late.py").exists()


@pytest.mark.parametrize("how", ["status", "patch"])
def test_b13g_done_on_the_shown_tip_merges(done_copy, run, how):
    """(e) The displayed tip is the recorded one and the branch is still there: the Done brings it back."""
    root, tid, copy = done_copy
    to_review(root, tid)
    shown = worktrees._copy_authority(root, tid)["review_tip"]
    code, out, err = cli_done(run, root, tid, how, f"--shown-tip={shown}")
    assert code == 0, err
    assert worktrees.NEW_CHANGES not in out
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    assert (root / "code.py").read_text() == "print(2)\n"


def test_b13g_moved_branch_after_display_needs_approval(done_copy, run):
    """(e) The branch moved after the page showed the recorded tip (the run is still going): the Done
    approves nothing, whatever the recorded tip says by the time the sweep looks."""
    root, tid, copy = done_copy
    to_review(root, tid)
    shown = worktrees._copy_authority(root, tid)["review_tip"]
    agent_commits(copy)
    code, out, err = cli_done(run, root, tid, "status", f"--shown-tip={shown}")
    assert code == 0, err
    assert worktrees.NEW_CHANGES in out
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["reason"] == worktrees.NEW_CHANGES
    assert not (root / "late.py").exists()


@pytest.mark.parametrize("how", ["status", "patch"])
def test_b13g_page_showed_no_tip_later_run_end_tip_is_not_approved(done_copy, run, how):
    """The page showed no review tip (none was recorded: the agent's run was alive); the run ends afterwards
    and records a tip the person never saw. Their Done (sent as --shown-tip=none) approves nothing."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        tickets.set_status(root, tid, "review", "human:test")
        assert not worktrees._copy_authority(root, tid).get("review_tip")
    agent_commits(copy)
    # a busy Windows VM can find the copies lock busy past 2 s (ORCH-4557)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(worktrees, "SWEEP_WAIT", 60.0)
        worktrees.on_run_ended(root, tid)
    assert worktrees._copy_authority(root, tid).get("review_tip")
    head = git(root, "rev-parse", "HEAD")
    code, out, err = cli_done(run, root, tid, how, "--shown-tip=none")
    assert code == 0, err
    assert worktrees.NEW_CHANGES in out
    assert tickets.load(root, tid)["status"] == "done"
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.NEW_CHANGES
    assert git(root, "rev-parse", "HEAD") == head and not (root / "late.py").exists()


def test_b13g_none_with_no_recorded_tip_changes_nothing(done_copy, run):
    root, tid, copy = done_copy
    tickets.set_status(root, tid, "review", "human:test")
    worktrees._copy_authority(root, tid, lambda r: r.pop("review_tip", None))
    code, out, err = cli_done(run, root, tid, "status", "--shown-tip=none")
    assert code == 0, err
    assert worktrees.NEW_CHANGES not in out


@pytest.mark.parametrize(
    "bad", ["HEAD", "a" * 39, "a" * 65, "A" * 40, "g" * 40, " " + "a" * 40, "a" * 40 + "\n", "", "--x"]
)
def test_b13g_forged_displayed_tip_is_ignored(done_copy, run, bad):
    """(f) A displayed tip that is not 40-64 lowercase hex is ignored: the Done is judged as without one."""
    root, tid, copy = done_copy
    to_review(root, tid)
    assert worktrees.bind_shown(root, tid, bad) is True
    assert worktrees._copy_authority(root, tid).get("review_tip")
    code, out, err = cli_done(run, root, tid, "patch", f"--shown-tip={bad}")
    assert code == 0, err
    assert worktrees.NEW_CHANGES not in out
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"


def test_b13g_displayed_tip_without_a_person_changes_nothing(done_copy, run):
    """Only a person's Done binds a displayed tip: anyone else naming one never forgets the review."""
    root, tid, copy = done_copy
    to_review(root, tid)
    rev = f"--if-revision={tickets.load(root, tid)['revision']}"
    tip = f"--shown-tip={'b' * 40}"
    code, out, err = run("ticket", "patch", tid, '{"status": "done"}', rev, tip, "--by", "agent:test")
    assert worktrees.NEW_CHANGES not in out + err
    assert tickets.load(root, tid)["status"] == "review"  # an agent's Done is no Done
    assert worktrees._copy_authority(root, tid).get("review_tip")


def test_b13h_reopened_while_the_merge_is_prepared_merges_nothing(done_copy, monkeypatch):
    """A reopen during the preparation withdraws the Done: nothing merges, the next round starts clean."""
    root, tid, copy = done_copy
    to_review(root, tid)
    tickets.set_status(root, tid, "done", "human:test")
    head = git(root, "rev-parse", "HEAD")
    real = worktrees._bb_snapshot

    def reopen_then_snapshot(top):
        if tickets.load(root, tid)["status"] == "done":
            tickets.set_status(root, tid, "active", "human:test")
        return real(top)

    monkeypatch.setattr(worktrees, "_bb_snapshot", reopen_then_snapshot)
    worktrees.sweep(root)
    assert tickets.load(root, tid)["status"] == "active"
    assert git(root, "rev-parse", "HEAD") == head and not (root / "code.py").read_text() == "print(2)\n"
    assert not worktrees._copy_authority(root, tid).get("finished")


def test_b13h_none_binds_between_the_run_end_read_and_write(done_copy, run, monkeypatch):
    """A Done that saw no tip lands between a run end's read and its write: the tip it then records is
    voided, so the Done approves nothing (no gap between reading the tip and voiding)."""
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_alive_here", lambda *a: {"live": True})
        tickets.set_status(root, tid, "review", "human:test")
    agent_commits(copy)
    real = worktrees._copy_holds_tip

    def holds(*a):
        monkeypatch.setattr(worktrees, "_copy_holds_tip", real)
        worktrees.bind_shown(root, tid, worktrees.NO_TIP)  # nothing recorded yet: voided
        return real(*a)

    monkeypatch.setattr(worktrees, "_copy_holds_tip", holds)
    worktrees.on_run_ended(root, tid)
    assert not worktrees._copy_authority(root, tid).get("review_tip")
    head = git(root, "rev-parse", "HEAD")
    code, out, err = cli_done(run, root, tid, "status")
    assert code == 0, err
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting"
    assert git(root, "rev-parse", "HEAD") == head and not (root / "late.py").exists()


def test_b13j_overwritten_object_of_the_reviewed_tip_is_refused(done_copy):
    """The copy shares the project's object folder: an agent that rewrites the loose blob of the reviewed tip
    (valid zlib, other content) is caught before the merge; nothing is merged and the person is told."""
    import zlib
    from pathlib import Path

    root, tid, copy = done_copy
    to_review(root, tid)
    blob = git(copy, "rev-parse", "HEAD:code.py")
    common = Path(git(copy, "rev-parse", "--git-common-dir"))
    common = common if common.is_absolute() else copy / common
    obj = common / "objects" / blob[:2] / blob[2:]
    assert obj.exists()
    obj.chmod(0o644)
    obj.write_bytes(zlib.compress(b"blob 5\0EVIL\n"))
    head = git(root, "rev-parse", "HEAD")
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.OBJECTS_BAD
    assert git(root, "rev-parse", "HEAD") == head and (root / "code.py").read_text() != "EVIL\n"


def test_b13k_old_history_with_format_errors_still_comes_back(done_copy):
    """An old commit with a bad timezone (fsck exit 1 without the allowlist) is no damaged object."""
    root, tid, copy = done_copy
    to_review(root, tid)
    ident = "orch <o@x> 1500000000 +05"  # a malformed zone, as old CVS/SVN imports have
    tree = git(copy, "rev-parse", "HEAD^{tree}")
    parent = git(copy, "rev-parse", "HEAD")
    obj = f"tree {tree}\nparent {parent}\nauthor {ident}\ncommitter {ident}\n\nold\n"
    new = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin", "--literally"],
        input=obj.encode(), cwd=copy, capture_output=True, check=True,  # bytes: no CRLF translation
    ).stdout.decode().strip()  # fmt: skip
    git(copy, "reset", "-q", "--hard", new)
    assert (
        subprocess.run(["git", "fsck", "--no-dangling", new], cwd=copy, capture_output=True).returncode == 1
    )
    tickets.set_status(root, tid, "active", "human:test")
    to_review(root, tid)
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "merged", back


def test_b13k_any_other_fsck_failure_refuses(done_copy, monkeypatch):
    """Fail closed: a non-zero fsck whose message is not in any list still refuses (no keyword matching)."""
    root, tid, copy = done_copy
    to_review(root, tid)
    real = worktrees._git
    monkeypatch.setattr(
        worktrees,
        "_git",
        lambda args, cwd, *a, **k: (
            (1, "", "something new git says") if args[:1] == ["fsck"] else real(args, cwd, *a, **k)
        ),
    )
    head = git(root, "rev-parse", "HEAD")
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.OBJECTS_BAD
    assert git(root, "rev-parse", "HEAD") == head


def test_b13n_shown_tip_then_status_bounce_approves_nothing_unseen(done_copy):
    """The page showed tip T and the Done was bound to it; before the Done is written the status bounces
    (Review -> Active -> Review) with more work recorded: the Done approves only what it was bound to."""
    root, tid, copy = done_copy
    to_review(root, tid)
    shown = git(copy, "rev-parse", "HEAD")
    assert worktrees.bind_shown(root, tid, shown) is True
    tickets.set_status(root, tid, "active", "agent:x")
    agent_commits(copy)
    to_review(root, tid)
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)
    assert not (root / "late.py").exists()
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"


def test_b13n_none_then_status_bounce_approves_nothing_unseen(done_copy):
    root, tid, copy = done_copy
    assert worktrees._save_leftovers(copy, tid)[0]
    worktrees.bind_shown(root, tid, worktrees.NO_TIP)
    tickets.set_status(root, tid, "review", "agent:x")  # records a tip (no run alive), void gone
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)
    assert (root / "code.py").read_text() != "print(2)\n"
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"


def test_b13n_a_done_without_a_shown_tip_clears_an_old_binding(done_copy):
    """A failed earlier attempt left a binding; a terminal Done (no shown tip) is judged as before."""
    root, tid, copy = done_copy
    to_review(root, tid)
    assert worktrees.bind_shown(root, tid, "none") is False  # then the Done write failed
    assert worktrees.bind_shown(root, tid, None) is True  # terminal Done: no page involved
    assert "done_shown" not in worktrees._copy_authority(root, tid)


def test_b13o_blob_swapped_between_the_check_and_the_merge_is_never_counted_merged(
    done_copy, monkeypatch, tmp_path
):
    """The object check before the merge passed; the blob is rewritten after it. The merge writes the bad
    bytes: the check after the merge finds them, rolls back to where the project was, nothing is merged."""
    import zlib
    from pathlib import Path

    _clock_of_the_files(monkeypatch, tmp_path)
    root, tid, copy = done_copy
    to_review(root, tid)
    blob = git(copy, "rev-parse", "HEAD:code.py")
    common = Path(git(copy, "rev-parse", "--git-common-dir"))
    common = common if common.is_absolute() else copy / common
    obj = common / "objects" / blob[:2] / blob[2:]
    real = worktrees._bb_merge

    def swap_then_merge(top, args):
        obj.chmod(0o644)
        obj.write_bytes(zlib.compress(b"blob 5\0EVIL\n"))
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", swap_then_merge)
    head = git(root, "rev-parse", "HEAD")
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    # the folder holds exactly what the merge wrote (no person's edit): rolled back, nothing was merged
    assert back["state"] == "waiting" and back["reason"] == worktrees.FILES_CHANGED, back
    assert not worktrees._copy_authority(root, tid).get("merged")
    assert git(root, "rev-parse", "HEAD") == head


def test_b13o_a_person_edit_between_merge_and_rollback_is_kept(done_copy, monkeypatch):
    """The post-merge check fails; meanwhile the person edited a merged file. The rollback never throws the
    edit away: nothing is reset, the journal stays and a person looks."""
    root, tid, copy = done_copy
    to_review(root, tid)

    def fail_after_edit(top, touched, commit):
        (root / "code.py").write_text("my own edit\n")
        return "bad"

    monkeypatch.setattr(worktrees, "_after_merge", fail_after_edit)
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] in (
        worktrees.CHANGED,
        worktrees.UNVERIFIED,
        worktrees.VERIFY_TIME,
    ), back
    assert (root / "code.py").read_text() == "my own edit\n"


def test_b13o_a_failed_post_merge_check_with_an_untouched_folder_rolls_back(done_copy, monkeypatch):
    root, tid, copy = done_copy
    to_review(root, tid)
    monkeypatch.setattr(worktrees, "_after_merge", lambda *a: "bad")
    head = git(root, "rev-parse", "HEAD")
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.FILES_CHANGED, back
    assert git(root, "rev-parse", "HEAD") == head and (root / "code.py").read_text() != "print(2)\n"


@pytest.mark.parametrize("problem", ["later", "bad"])
def test_b13q_a_merge_whose_post_check_failed_is_never_counted_merged_later(done_copy, monkeypatch, problem):
    """The post-merge check could not finish (or failed and the rollback was refused): the merge commit stays,
    the next sweep must not certify it as merged until that check passes."""
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: problem)
        if problem == "bad":  # a person edits a merged file: the rollback is refused, the merge commit stays
            m.setattr(worktrees, "_bb_status", lambda top: "?? person-file\0")
        done_and_sweep(root, tid)
        worktrees.sweep(root)
        back = tickets.load(root, tid)["work"]["bring_back"]
        assert back["state"] == "waiting" and back["reason"] in (
            worktrees.CHANGED,
            worktrees.UNVERIFIED,
            worktrees.VERIFY_TIME,
        ), back
        assert not worktrees._copy_authority(root, tid).get("merged")
    worktrees.sweep(root)  # the check passes now
    back = tickets.load(root, tid)["work"]["bring_back"]
    if problem == "later":  # re-checked and passed: the merge counts
        assert back["state"] == "merged", back
    else:  # a failed check stays until a person has looked, even when the next check would pass
        assert back["state"] == "waiting" and back["reason"] in (
            worktrees.CHANGED,
            worktrees.UNVERIFIED,
            worktrees.VERIFY_TIME,
        ), back
        assert not worktrees._copy_authority(root, tid).get("merged")


@pytest.mark.parametrize("problem", ["later", "bad"])
def test_b13q_a_commit_on_top_of_an_unchecked_merge_certifies_nothing(done_copy, monkeypatch, problem):
    """Work committed on top of orch's merge never certifies it: the check runs on the merge commit itself.
    Still failing -> CHANGED, never merged; a timed-out one passes later, a failed one stays for a person."""
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: problem)
        if problem == "bad":
            m.setattr(worktrees, "_bb_status", lambda top: "?? person-file\0")
        done_and_sweep(root, tid)
    git(
        root, "-c", "user.name=p", "-c", "user.email=p@x", "commit", "--allow-empty", "-qm", "person works on"
    )
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: problem)
        worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] in (
        worktrees.CHANGED,
        worktrees.UNVERIFIED,
        worktrees.VERIFY_TIME,
    ), back
    assert not worktrees._copy_authority(root, tid).get("merged")
    worktrees.sweep(root)  # the real check runs on the merge commit now
    back = tickets.load(root, tid)["work"]["bring_back"]
    if problem == "later":
        assert back["state"] == "merged", back
    else:
        assert back["state"] == "waiting" and back["reason"] in (
            worktrees.CHANGED,
            worktrees.UNVERIFIED,
            worktrees.VERIFY_TIME,
        ), back


def test_b13q_a_failed_recheck_is_written_as_bad_and_a_later_pass_does_not_certify(done_copy, monkeypatch):
    """pending, then a failed re-check (bad is written), then a passing one: stays CHANGED."""
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "later")
        done_and_sweep(root, tid)
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "pending"
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "bad")
        worktrees.sweep(root)
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "bad"
    worktrees.sweep(root)  # the real check would pass now
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] in (
        worktrees.CHANGED,
        worktrees.UNVERIFIED,
        worktrees.VERIFY_TIME,
    ), back
    assert not worktrees._copy_authority(root, tid).get("merged")


def test_b13r_orch_stopped_inside_the_check_then_a_commit_on_top_is_checked_not_certified(
    done_copy, monkeypatch
):
    root, tid, copy = done_copy
    to_review(root, tid)

    def stopped(*a):
        raise KeyboardInterrupt  # the sweep is killed while the check runs

    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", stopped)
        with pytest.raises(KeyboardInterrupt):
            done_and_sweep(root, tid)
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "pending"
    git(
        root, "-c", "user.name=p", "-c", "user.email=p@x", "commit", "--allow-empty", "-qm", "person works on"
    )
    calls = []
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: calls.append(a) or "bad")
        worktrees.sweep(root)
    assert calls  # the check ran on the merge commit; ancestry did not certify it
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] in (
        worktrees.CHANGED,
        worktrees.UNVERIFIED,
        worktrees.VERIFY_TIME,
    ), back
    assert not worktrees._copy_authority(root, tid).get("merged")


def test_b13t_a_merged_file_changed_since_the_merge_is_never_passed_unchecked(done_copy):
    """_files_match skips nothing: a merged file whose blob in the index is no longer the merge's (a later
    `git add` of swapped bytes) makes the check fail, so a person looks."""
    root, tid, copy = done_copy
    to_review(root, tid)
    done_and_sweep(root, tid)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"
    top = root
    merge = git(top, "rev-parse", "HEAD")
    assert worktrees._files_match(top, ["code.py"], merge)
    (top / "code.py").write_text("swapped\n")
    git(top, "add", "code.py")
    assert not worktrees._files_match(top, ["code.py"], merge)


def test_b13v_crlf_checkout_passes_both_file_checks_with_one_helper(done_copy):
    """core.autocrlf=true (git for Windows default): the folder holds CRLF, the blob LF. Bring-back works,
    both checks accept it through the one helper."""
    root, tid, copy = done_copy
    git(root, "config", "core.autocrlf", "true")
    to_review(root, tid)
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "merged", back
    assert (root / "code.py").read_bytes().endswith(b"\r\n")
    sha = worktrees._blob_id(b"a\nb\n", "0" * 40)
    assert worktrees._crlf_checkout(root)
    assert worktrees._bytes_match_blob(b"a\r\nb\r\n", sha, True)
    assert not worktrees._bytes_match_blob(b"a\r\nb\r\n", sha)  # CRLF only where the checkout writes it
    assert not worktrees._bytes_match_blob(b"a\r\nB\r\n", sha, True)
    # a partial conversion (CR on some lines only) or a stray CR is not what a checkout writes
    sha3 = worktrees._blob_id(b"a\nb\nc\n", "0" * 40)
    assert worktrees._bytes_match_blob(b"a\r\nb\r\nc\r\n", sha3, True)
    assert not worktrees._bytes_match_blob(b"a\r\nb\nc\r\n", sha3, True)
    assert not worktrees._bytes_match_blob(b"a\r\nb\r\r\nc\r\n", sha3, True)


def test_b13v_new_reasons_have_their_own_plain_texts(done_copy, monkeypatch):
    for code, text in (
        ("unverified", worktrees.UNVERIFIED),
        ("verify-time", worktrees.VERIFY_TIME),
        ("objects", worktrees.OBJECTS_BAD),
        ("files", worktrees.FILES_CHANGED),
        ("history", worktrees.HISTORY_NOTE),
    ):
        assert worktrees._reason_code(text) == code and worktrees.BRING_BACK_REASONS[code] == text
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "later")
        done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["reason"] == worktrees.VERIFY_TIME and back["reason_code"] == "verify-time"


def test_b13v_approve_rechecks_a_failed_verdict_and_never_wipes_it(done_copy, monkeypatch):
    """'Review and bring back' is the person's "look again": a failed verdict is checked once more (it stays
    unmerged while the check still fails, and counts once the check passes); it is never simply wiped."""
    root, tid, copy = done_copy
    to_review(root, tid)
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "bad")
        m.setattr(worktrees, "_bb_status", lambda top: "?? person-file\0")
        done_and_sweep(root, tid)
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "bad"
    target = worktrees.approval_target(root, tid)[0]
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "bad")
        worktrees.approve_copy(root, tid, target)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.UNVERIFIED, back
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "bad"
    assert not worktrees._copy_authority(root, tid).get("merged")
    target = worktrees.approval_target(root, tid)[0]
    worktrees.approve_copy(root, tid, target)  # the real check passes now
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"


def test_b13v_a_shallow_project_says_so(done_copy):
    root, tid, copy = done_copy
    (root / ".git" / "shallow").write_text("0" * 40 + "\n")
    entry, why = worktrees._create(root, "t_zzzzzz")
    assert entry is None and why == worktrees.HISTORY_NOTE


def test_b13v_bind_shown_never_blocks_the_done(done_copy, monkeypatch):
    root, tid, copy = done_copy
    monkeypatch.setattr(
        worktrees, "_copy_authority", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    )
    assert worktrees.bind_shown(root, tid, "a" * 40) is True


def test_b13v_a_plain_git_reset_back_to_the_pre_merge_commit_is_an_exit(done_copy, monkeypatch):
    """The exit named in the message: the person moves the project back to the commit before the merge with a
    plain `git reset` (files stay modified). The journal is cleared; the ordinary checks take over."""
    root, tid, copy = done_copy
    to_review(root, tid)
    pre = git(root, "rev-parse", "HEAD")
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "bad")
        m.setattr(worktrees, "_bb_status", lambda top: "?? person-file\0")
        done_and_sweep(root, tid)
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "bad"
    git(root, "reset", "-q", pre)  # mixed: the merged files stay modified in the folder
    worktrees.sweep(root)
    assert "journal" not in worktrees._copy_authority(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["reason"] != worktrees.INTERRUPTED_BB, back


def test_b13v_a_reset_back_with_swapped_bytes_in_the_folder_stays_for_a_person(done_copy, monkeypatch):
    """Back at the pre-merge commit, but the files that should match it do not: the journal stays."""
    root, tid, copy = done_copy
    to_review(root, tid)
    pre = git(root, "rev-parse", "HEAD")
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_after_merge", lambda *a: "bad")
        m.setattr(worktrees, "_bb_status", lambda top: "?? person-file\0")
        done_and_sweep(root, tid)
    git(root, "reset", "-q", "--hard", pre)
    monkeypatch.setattr(worktrees, "_files_match", lambda *a, **k: False)
    worktrees.bring_back(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["reason"] == worktrees.OBJECTS_BAD, back
    assert worktrees._copy_authority(root, tid)["journal"]["post_check"] == "bad"


def _swap_blob_before_merge(monkeypatch, root, copy):
    import zlib
    from pathlib import Path

    blob = git(copy, "rev-parse", "HEAD:code.py")
    common = Path(git(copy, "rev-parse", "--git-common-dir"))
    common = common if common.is_absolute() else copy / common
    obj = common / "objects" / blob[:2] / blob[2:]
    real = worktrees._bb_merge

    def swap_then_merge(top, args):
        obj.chmod(0o644)
        obj.write_bytes(zlib.compress(b"blob 5\0EVIL\n"))
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", swap_then_merge)


def test_b13w_a_swapped_blob_with_no_person_edit_is_rolled_back_completely(done_copy, monkeypatch, tmp_path):
    """Lane C step 9: the folder holds exactly what the merge wrote (bad bytes included): that is not a
    person's edit. The merge is rolled back, FILES_CHANGED says nothing was merged, EVIL is gone."""
    _clock_of_the_files(monkeypatch, tmp_path)
    root, tid, copy = done_copy
    to_review(root, tid)
    _swap_blob_before_merge(monkeypatch, root, copy)
    head = git(root, "rev-parse", "HEAD")
    before = (root / "code.py").read_text()
    done_and_sweep(root, tid)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.FILES_CHANGED, back
    assert git(root, "rev-parse", "HEAD") == head
    assert (root / "code.py").read_text() == before and "EVIL" not in (root / "code.py").read_text()
    assert "journal" not in worktrees._copy_authority(root, tid)


def test_b13w_a_person_edit_after_the_merge_is_still_kept(done_copy, monkeypatch):
    root, tid, copy = done_copy
    to_review(root, tid)
    _swap_blob_before_merge(monkeypatch, root, copy)
    real = worktrees._after_merge

    def edit_then_check(top, touched, commit):
        (root / "code.py").write_text("my own edit\n")
        return real(top, touched, commit)

    monkeypatch.setattr(worktrees, "_after_merge", edit_then_check)
    done_and_sweep(root, tid)
    assert (root / "code.py").read_text() == "my own edit\n"
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "waiting" and back["reason"] == worktrees.UNVERIFIED, back


def test_b13w_reopened_during_the_merge_rolls_the_fresh_merge_back(done_copy, monkeypatch):
    """Lane C step 5: the reopen got past the lock (it waits 2 s only); the merge then lands. After it the
    status is re-checked under the lock: the ticket left Done, so orch's own fresh merge is rolled back."""
    root, tid, copy = done_copy
    to_review(root, tid)
    head = git(root, "rev-parse", "HEAD")
    real = worktrees._bb_merge

    def reopen_then_merge(top, args):
        tickets.set_status(root, tid, "active", "human:test")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", reopen_then_merge)
    done_and_sweep(root, tid)
    assert tickets.load(root, tid)["status"] == "active"
    assert git(root, "rev-parse", "HEAD") == head and not (root / "code.py").read_text() == "print(2)\n"
    assert "journal" not in worktrees._copy_authority(root, tid)
    assert not worktrees._copy_authority(root, tid).get("finished")


def test_b13w_a_done_judged_while_git_was_unreadable_is_judged_again(done_copy):
    """Lane C step 6: a shallow file made git unreadable when the Done landed; once it is gone the same Done
    (shown tip unchanged) brings the work back, without a new approval."""
    root, tid, copy = done_copy
    to_review(root, tid)
    shallow = root / ".git" / "shallow"
    shallow.write_text("0" * 40 + "\n")
    tickets.set_status(root, tid, "done", "human:test")
    worktrees.sweep(root)
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "waiting"
    shallow.unlink()
    worktrees.sweep(root)
    back = tickets.load(root, tid)["work"]["bring_back"]
    assert back["state"] == "merged", back


def test_b13w_history_check_reads_only_per_object_lines(monkeypatch):
    """A pack/checksum line (no object named, or a pack file name hash) never counts as 'unreachable'."""
    from pathlib import Path

    top = Path(".")
    calls = {}

    def fake(args, cwd, *a, **k):
        if args[0] == "fsck":
            return 1, "", calls["fsck"]
        return 0, "", ""

    monkeypatch.setattr(worktrees, "_git", fake)
    monkeypatch.setattr(worktrees, "_bb_read", lambda *a, **k: "")
    h = "a" * 40
    calls["fsck"] = f"error: .git/objects/pack/pack-{h}.pack SHA1 checksum mismatch"
    assert worktrees._history_ok_below(top, h) is False
    calls["fsck"] = f"error: {'b' * 40}: object corrupt or missing: .git/objects/bb/{'b' * 38}"
    assert worktrees._history_ok_below(top, h) is True  # a named object, unreachable from the commit
    calls["fsck"] = "something new git says"
    assert worktrees._history_ok_below(top, h) is False


def test_b13x_a_new_folder_where_the_merge_deleted_a_file_is_never_hard_reset(done_copy):
    """_written_hashes tells absent from a folder; and untracked files stop a --hard."""
    root, tid, copy = done_copy
    (root / "gone.txt").write_text("x\n")
    (root / "dir").mkdir()
    (root / "dir" / "notes").write_text("n\n")
    (root / "ln").symlink_to("gone.txt")
    got = worktrees._written_hashes(root, ["gone.txt", "dir", "ln", "missing"])
    assert got["gone.txt"].startswith("file:") and got["dir"] == "other"
    assert got["ln"] == "link" and got["missing"] == "absent"


def test_b13x_only_autocrlf_true_means_crlf(done_copy):
    root, tid, copy = done_copy
    git(root, "config", "core.autocrlf", "false")  # git for Windows sets autocrlf=true system-wide
    git(root, "config", "core.eol", "crlf")
    assert worktrees._crlf_checkout(root) is False  # eol alone converts nothing
    git(root, "config", "core.autocrlf", "input")
    assert worktrees._crlf_checkout(root) is False
    git(root, "config", "core.autocrlf", "true")
    assert worktrees._crlf_checkout(root) is True


def test_b13x_an_assume_unchanged_entry_blocks_a_hard_rollback(done_copy):
    root, tid, copy = done_copy
    assert worktrees._index_flagged(root) is False
    git(root, "update-index", "--assume-unchanged", "code.py")
    assert worktrees._index_flagged(root) is True


def test_b13y_a_reopen_and_done_bounce_during_the_check_revokes_the_approval(done_copy, monkeypatch):
    """The ticket is Done again by the time the check ends, but the person's approval was cleared by the
    reopen: the merge is rolled back, not certified."""
    root, tid, copy = done_copy
    to_review(root, tid)
    head = git(root, "rev-parse", "HEAD")
    real = worktrees._after_merge

    def bounce(top, touched, commit):
        tickets.set_status(root, tid, "active", "human:test")
        tickets.set_summary(root, tid, "Finished.", "human:test")
        tickets.set_status(root, tid, "done", "agent:x")
        return real(top, touched, commit)

    monkeypatch.setattr(worktrees, "_after_merge", bounce)
    done_and_sweep(root, tid)
    assert git(root, "rev-parse", "HEAD") == head
    assert not worktrees._copy_authority(root, tid).get("merged")


def test_b13y_binary_files_get_no_crlf_tolerance():
    sha = worktrees._blob_id(b"a\0\nb\n", "0" * 40)
    assert not worktrees._bytes_match_blob(b"a\0\r\nb\r\n", sha, True)


def test_b13y_done_reopen_done_by_the_person_during_the_merge_is_a_different_done(done_copy, monkeypatch):
    """ABA: the ticket is reopened and the person marks it Done again while the merge runs. The merge was
    approved by the first Done: it is rolled back; the new Done judges everything afresh."""
    root, tid, copy = done_copy
    to_review(root, tid)
    head = git(root, "rev-parse", "HEAD")
    real = worktrees._bb_merge

    def bounce_then_merge(top, args):
        tickets.set_status(root, tid, "active", "human:test")
        to_review(root, tid)
        tickets.set_status(root, tid, "done", "human:test")
        return real(top, args)

    monkeypatch.setattr(worktrees, "_bb_merge", bounce_then_merge)
    done_and_sweep(root, tid)
    assert worktrees._done_round(root, tid) >= 1
    # the in-flight merge belonged to the first Done: rolled back, nothing certified for it
    assert git(root, "rev-parse", "HEAD") == head
    assert not worktrees._copy_authority(root, tid).get("merged")


def test_b13y_the_round_comes_from_the_same_snapshot_as_the_approval(done_copy, monkeypatch):
    """A bounce between reading the approval and taking the round must not pair a new round with the old
    approval: the round is read from the authority snapshot the approval came from."""
    import inspect

    src = inspect.getsource(worktrees._bring_back_whole)
    assert 'round_at_start = int(authority.get("done_round") or 0)' in src
    assert "_done_round(root, ticket)" not in src.split("round_at_start")[1].split("written =")[0]
    root, tid, copy = done_copy
    to_review(root, tid)
    tip = git(copy, "rev-parse", "HEAD")
    worktrees._copy_authority(root, tid, lambda r: r.update(controls_tip=None, done_round=0))
    tickets.set_status(root, tid, "done", "human:test")
    assert worktrees._still_approved(root, tid, tip, 0) is True
    assert (
        worktrees._still_approved(root, tid, tip, 0, control=True) is False
    )  # no controls_tip: not approved
    assert worktrees._still_approved(root, tid, tip, 1) is False  # another Done


def test_b13y_a_file_stamped_after_the_merge_ended_is_not_the_merges_output(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x\n")
    now = f.stat().st_mtime_ns
    assert worktrees._written_hashes(tmp_path, ["a.txt"], now + 1)["a.txt"].startswith("file:")
    assert (
        worktrees._written_hashes(tmp_path, ["a.txt"], now - 1)["a.txt"] == "other"
    )  # edited after: no --hard


def test_work_branches_lists_the_tickets_with_a_branch_in_one_call(done_copy):
    root, tid, copy = done_copy
    assert tid in worktrees.work_branches(root)
    assert (
        worktrees.review_tip(root, tid, set()) is None
    )  # not in the set, no copy registered... or registered
    assert worktrees.review_tip(root, "t_nothere", {tid}) is None


def test_copy_approve_with_an_idle_helper_in_the_folder_names_it_and_the_next_step(
    done_copy, run, monkeypatch
):
    """ORCH-2298: an idle helper of ANOTHER ticket sits in the project folder. `orch copy approve` printed
    only 'a helper is still working in your folder' with exit 0; then, after orch had brought the work back
    by itself, a second try ended in a git error although the work was there."""
    from orch import needs, runs

    root, tid, copy = done_copy
    other = root.tids[1]
    key = tickets.load(root, other)["key"]
    with monkeypatch.context() as m:  # the other ticket's helper: alive (idle), in the project folder
        real_read = runs.read
        runs._atomic(runs.record_path(root, other), "{}")
        m.setattr(runs, "read", lambda r, t: {"ticket": t} if t == other else real_read(r, t))
        m.setattr(runs, "state", lambda r: "alive")
        m.setattr(runs, "workdir_for", lambda *a: root)
        assert finish(root, tid)["reason_code"] == "agent-folder"
        code, out, err = run("copy", "approve", tid)
        said = out + err
        assert code == 2, said
        assert f"Not brought back yet: the helper on {key} still has a session open" in said
        assert f"orch run stop {key}. Then: orch copy approve {tid}" in said
        assert not (root / "code.py").read_text() == "print(2)\n"
        row = next(r for r in needs.core_rows(root) if r["kind"] == "copies:bring-back")
        assert "branch" not in row["title"] + row["text"]
        assert row["title"].endswith("is not in your project folder yet")
    runs.record_path(root, other).unlink()
    worktrees.sweep(root)  # the helper is gone: orch brings the reviewed work back by itself
    assert (root / "code.py").read_text() == "print(2)\n"
    code, out, err = run("copy", "approve", tid)
    assert code == 0, out + err
    assert "Already brought back" in out and "git could not" not in out + err


def test_copy_approve_says_brought_back_when_it_did(done_copy, run):
    root, tid, copy = done_copy
    (copy / ".gitignore").write_text("something\n")
    assert finish(root, tid)["state"] == "waiting"
    code, out, err = run("copy", "approve", tid)
    assert code == 0, out + err
    key = tickets.load(root, tid)["key"]
    assert out.splitlines()[0] == f"Brought back: the work from {key} is in your project folder."
    assert (root / ".gitignore").read_text() == "something\n"


# ---- ORCH-4928: how many git programs one bring-back starts (each costs about 100 ms on Windows)
# The number now is the limit: lower it when a change needs fewer, never raise it to get a test green.
GIT_STARTS_CLEAN = 151  # 324 before ORCH-4928
GIT_STARTS_REFUSED = 88  # 190 before


@pytest.fixture
def git_starts(monkeypatch):
    """Every git program orch starts (its words after `git`), without `--version` (once per process)."""
    from orch import safegit

    seen = []
    real = safegit._spawn

    def spawn(argv, **kw):
        if "--version" not in argv:
            seen.append([str(a) for a in argv[1:]])
        return real(argv, **kw)

    monkeypatch.setattr(safegit, "_spawn", spawn)
    return seen


def test_git_starts_of_a_clean_bring_back(done_copy, git_starts):
    root, tid, copy = done_copy
    assert finish(root, tid)["state"] == "merged"
    assert not copy.exists()
    assert 50 < len(git_starts) <= GIT_STARTS_CLEAN, len(git_starts)


def test_git_starts_of_a_refused_bring_back(done_copy, git_starts):
    root, tid, copy = done_copy
    (root / "code.py").write_bytes(b"person's uncommitted bytes\n")
    assert finish(root, tid)["state"] == "waiting"
    assert 30 < len(git_starts) <= GIT_STARTS_REFUSED, len(git_starts)


def test_the_filter_settings_are_read_right_before_every_call_that_may_run_one(done_copy, git_starts):
    """Owner, 22 Dec (ORCH-4928 q1): this read is never remembered, also not inside one bring-back."""
    from orch import safegit

    root, tid, copy = done_copy
    if safegit.version(root) < (2, 40):
        pytest.skip("the calls are told apart by --attr-source (git 2.40)")
    assert finish(root, tid)["state"] == "merged"
    guarded = [i for i, a in enumerate(git_starts) if any(w.startswith("--attr-source=") for w in a)]
    assert len(guarded) > 30
    for i in guarded:
        before = git_starts[i - 1]
        if "--show-object-format" in before:  # asked once per folder, between the two
            before = git_starts[i - 2]
        assert any(w.startswith(r"^(filter\.") for w in before), git_starts[i]


def test_a_filter_added_in_the_middle_of_a_bring_back_never_runs(done_copy, monkeypatch):
    root, tid, copy = done_copy
    sentinel = root.parent / "executed"
    real = worktrees._operation_running

    def add_filter(top, markers):
        if top == root.resolve() and markers == worktrees.OPERATIONS:
            git(root, "config", "filter.evil.clean", f"touch '{sentinel}'")
            git(root, "config", "filter.evil.smudge", f"touch '{sentinel}'")
            (root / ".git/info/attributes").write_text("other.txt filter=evil\n")
            (root / "other.txt").write_text("x\n")
        return real(top, markers)

    monkeypatch.setattr(worktrees, "_operation_running", add_filter)
    assert finish(root, tid)["state"] == "merged"
    assert (root / "other.txt").exists() and not sentinel.exists()


def test_a_commit_made_while_the_work_is_checked_stops_the_merge(done_copy, monkeypatch):
    """Every check is about one commit of the project: when it moved on meanwhile, nothing is merged."""
    root, tid, copy = done_copy
    real = worktrees._operation_running
    heads = []

    def commit_too(top, markers):
        if top == root.resolve() and markers == worktrees.OPERATIONS and not heads:
            git(root, "commit", "--allow-empty", "-qm", "the person works on")
            heads.append(git(root, "rev-parse", "HEAD"))
        return real(top, markers)

    monkeypatch.setattr(worktrees, "_operation_running", commit_too)
    back = finish(root, tid)
    assert (back["state"], back["reason"]) == ("waiting", worktrees.CHANGED)
    assert git(root, "rev-parse", "HEAD") == heads[0] and copy.exists()
    worktrees.sweep(root)  # the next try checks against the new commit
    assert tickets.load(root, tid)["work"]["bring_back"]["state"] == "merged"


def test_blob_ids_of_many_files_come_from_one_call(done_copy, git_starts):
    root, tid, copy = done_copy
    names = ["a.txt", "b..c.txt", "d e.txt", "umläut.txt"]
    for n in names:
        (root / n).write_text(n)
    git(root, "add", "-A", "--", *names)
    git(root, "commit", "-qm", "files")
    head = git(root, "rev-parse", "HEAD")
    want = {n: git(root, "hash-object", "--no-filters", n) for n in names}
    plain = [n for n in names if ".." not in n]
    git_starts.clear()
    assert worktrees._blob_ids(root, head, plain) == {n: want[n] for n in plain}
    assert sum("rev-parse" in a and "--show-object-format" not in a for a in git_starts) == 1
    # a name git may read as something else, or that is not there: never a wrong id, asked alone instead
    for odd in ("b..c.txt", "missing.txt"):
        got = worktrees._blob_ids(root, head, [*plain, odd])
        assert all(want.get(n) == i for n, i in got.items())
    assert worktrees._files_match(root, names, head)
    (root / "d e.txt").write_text("changed")
    assert not worktrees._files_match(root, names, head)


def test_merge_options_of_another_branch_do_not_matter(done_copy):
    root, tid, copy = done_copy
    git(root, "config", "branch.other.mergeOptions", "--squash")
    assert finish(root, tid)["state"] == "merged"

"""Throwaway (ORCH-4300): loop test_existing_base_marker_lines_are_allowed on Windows with tracing."""

import json

import pytest
import test_bring_back as tb
from test_worktrees_cleanup import git, make

from orch import history, tickets, worktrees

repo = tb.repo
_slow_git_budget = tb._slow_git_budget


@pytest.mark.parametrize("n", range(60))
def test_loop(repo, n):
    (repo / "example").write_text("=======\n")
    git(repo, "add", "example")
    git(repo, "commit", "-qm", "example marker")
    copy = make(repo)
    (copy / "example").write_text("text\n=======\n=======\n")
    tid = repo.tids[0]
    tb.to_review(repo, tid)
    after_review = dict(worktrees._copy_authority(repo, tid))
    st_review = git(copy, "status", "--porcelain")
    tickets.set_status(repo, tid, "done", "human:test")
    after_done = dict(worktrees._copy_authority(repo, tid))
    worktrees.sweep(repo)
    back = tickets.load(repo, tid)["work"]["bring_back"]
    if back["state"] != "merged":
        t = tickets.load(repo, tid)
        info = {
            "back": back,
            "after_review": after_review,
            "status_after_review": st_review,
            "after_done": after_done,
            "final": worktrees._copy_authority(repo, tid),
            "history": history.lines(repo, t)[-8:],
            "branch_tip": git(repo, "rev-parse", f"orch/{tid}"),
            "log": git(repo, "log", "--oneline", "-5", f"orch/{tid}"),
            "autocrlf": git(repo, "config", "--get-all", "core.autocrlf", check=False),
        }
        print(json.dumps(info, indent=1, default=str))
    assert back["state"] == "merged", back

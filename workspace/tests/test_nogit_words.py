"""ORCH-3405 (R1.3): a folder with no git hears nothing about git from `orch init`, and Settings learns
that no working copies can be made there (helpers then work in the folder itself)."""

import os
import subprocess

import pytest

from orch import adapters, worktrees

GIT_LINE = "orch files stay out of git"


@pytest.fixture(autouse=True)
def no_agent_found(monkeypatch):
    monkeypatch.setattr(adapters, "detect", lambda **_: [])


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env, check=False)
    assert p.returncode == 0, p.stderr


def test_init_in_a_folder_without_git_says_nothing_about_git(proj, run):
    for how in ([], ["--json"]):
        code, out, _ = run("init", *how)
        assert code == 0
        assert GIT_LINE not in out and ".git/info/exclude" not in out
        assert "Tickets" in out  # the other lines are still there


def test_init_in_a_git_folder_keeps_the_git_line(proj, run):
    git(proj, "init", "-q")
    code, out, _ = run("init", "--json")  # the short first words leave it out (ORCH-4900)
    assert code == 0
    assert GIT_LINE in out


def test_copies_are_not_possible_without_git(proj):
    assert worktrees.copies_possible(proj) is False


def test_copies_are_possible_in_a_git_project_with_a_commit(proj):
    git(proj, "init", "-q")
    git(proj, "config", "user.email", "t@t")
    git(proj, "config", "user.name", "t")
    (proj / "a.txt").write_text("a\n")
    git(proj, "add", "a.txt")
    git(proj, "commit", "-qm", "first")
    assert worktrees.copies_possible(proj) is True


def test_copies_are_not_possible_in_git_without_a_commit(proj):
    git(proj, "init", "-q")
    assert worktrees.copies_possible(proj) is False


def test_copies_are_possible_with_git_projects_one_folder_down(proj):
    sub = proj / "site"
    sub.mkdir()
    git(sub, "init", "-q")
    git(sub, "config", "user.email", "t@t")
    git(sub, "config", "user.name", "t")
    (sub / "a.txt").write_text("a\n")
    git(sub, "add", "a.txt")
    git(sub, "commit", "-qm", "first")
    assert worktrees.copies_possible(proj) is True

"""A helper's `git push` to a held branch is refused in plain words (orch.pushhold)."""

import json
import subprocess
import time

import pytest

from orch import protected, pushhold

WHY = "The merge queue is checking this branch right now."


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """A workspace with a held branch fix/a of acme/app, and a clone of it on that branch."""
    root = tmp_path / "ws"
    (root / ".orch" / "run").mkdir(parents=True)
    clone = tmp_path / "clone"
    clone.mkdir()
    git(clone, "init", "-q", "-b", "fix/a")
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
    git(clone, "remote", "add", "origin", "git@github.com:acme/app.git")
    git(clone, "remote", "add", "other", "https://github.com/acme/fork.git")
    hold(root, time.time() + 600)
    return root, clone


def hold(root, until):
    held = [{"repo": "acme/app", "branch": "fix/a", "why": WHY, "until": until}]
    (root / ".orch" / pushhold.FILE).write_text(json.dumps({"held": held}), encoding="utf-8")


@pytest.mark.parametrize(
    "cmd",
    [
        "git push",
        "git push origin",
        "git push -u origin fix/a",
        "git push origin HEAD",
        "git push origin other-name:fix/a",
        "git push origin +HEAD:refs/heads/fix/a",
        "git push --force-with-lease origin fix/a",
        "git push --all origin",
        "env GH=1 git -c core.x=1 push origin fix/a",
        "git fetch -q && git push origin fix/a",
    ],
)
def test_a_push_to_a_held_branch_is_refused(repo, cmd):
    root, clone = repo
    assert pushhold.verdict(root, cmd, clone) == WHY


def test_the_folder_of_the_command_counts(repo, tmp_path):
    root, clone = repo
    assert pushhold.verdict(root, f"git -C '{clone}' push", tmp_path) == WHY
    assert pushhold.verdict(root, f"cd '{clone}' && git push", tmp_path) == WHY


@pytest.mark.parametrize(
    "cmd",
    [
        "git push origin fix/b",
        "git push origin fix/a:fix/b",
        "git push other fix/a",
        "git status",
        "echo 'git push origin fix/a'",
        "git log --grep push fix/a",
    ],
)
def test_other_commands_pass(repo, cmd):
    root, clone = repo
    assert pushhold.verdict(root, cmd, clone) is None


def test_no_hold_or_an_old_one_refuses_nothing(repo):
    root, clone = repo
    hold(root, time.time() - 1)
    assert pushhold.verdict(root, "git push", clone) is None
    (root / ".orch" / pushhold.FILE).write_text("not json", encoding="utf-8")
    assert pushhold.verdict(root, "git push", clone) is None
    (root / ".orch" / pushhold.FILE).unlink()
    assert pushhold.verdict(root, "git push", clone) is None


def test_the_hook_answers_with_the_refusal(repo, monkeypatch):
    root, clone = repo
    monkeypatch.setenv("ORCH_ROOT", str(root))
    data = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": str(clone)}
    got = json.loads(protected.hook_answer(data))["hookSpecificOutput"]
    assert got["permissionDecision"] == "deny" and got["permissionDecisionReason"] == WHY

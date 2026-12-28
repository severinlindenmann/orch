"""Two pull requests that each add a decision to docs/decisions.md never clash in the merge queue (#6069)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_queue import REPO

from orch_pull_requests import store
from orch_pull_requests.group import Git

ROOT = Path(__file__).parents[3]


def _git(cwd, *args):
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    got = subprocess.run(["git", *ident, *args], cwd=cwd, capture_output=True, text=True, check=True)
    return got.stdout.strip()


def _decide(src, n, branch, attributes=None):
    """A pull request that adds a decision as the newest one, as every ticket does."""
    _git(src, "checkout", "-q", "-b", branch, "develop")
    log = src / "docs" / "decisions.md"
    head, rest = log.read_text(encoding="utf-8").split("\n- 20", 1)
    new = f"- 2026-12-28 (ORCH-{n}): **decision {n}.**\n  Why {n}."
    log.write_text(f"{head}\n{new}\n- 20{rest}", encoding="utf-8")
    if attributes:
        (src / "code.py").write_text(f"x = {n}\n")
        (src / ".gitattributes").write_text(attributes)
    _git(src, "add", ".")
    _git(src, "commit", "-qm", branch)
    _git(src, "update-ref", f"refs/pull/{n}/head", branch)


@pytest.fixture
def decisions(tmp_path):
    """A repository with this repository's own decisions and merge rules."""
    src = tmp_path / "src"
    (src / "docs").mkdir(parents=True)
    _git(src, "init", "-q", "-b", "develop")
    _git(src, "config", "uploadpack.allowFilter", "true")
    for name in ("docs/decisions.md", ".gitattributes"):
        if (ROOT / name).is_file():
            (src / name).write_bytes((ROOT / name).read_bytes())
    (src / "code.py").write_text("x = 0\n")
    _git(src, "add", ".")
    _git(src, "commit", "-qm", "base")
    return src


def test_two_pull_requests_that_each_add_a_decision_merge_in_one_group(ws, decisions):
    _decide(decisions, 1, "one")
    _decide(decisions, 2, "two")
    git = Git(store.folder(ws), REPO, url=str(decisions))
    heads = git.fetch("develop", [1, 2])
    sha, included, conflicted = git.build(heads["base"], [(1, heads["1"]), (2, heads["2"])])
    assert included == [1, 2] and conflicted == []
    merged = git.run("show", f"{sha}:docs/decisions.md").stdout
    before = (ROOT / "docs" / "decisions.md").read_text(encoding="utf-8")
    for n in (1, 2):  # each one whole, and nothing of the older ones lost
        assert merged.count(f"**decision {n}.**\n  Why {n}.\n") == 1
    assert [x for x in merged.splitlines() if "ecision 1." not in x and "ecision 2." not in x
            and x not in ("  Why 1.", "  Why 2.")] == before.splitlines()  # fmt: skip


def test_a_pull_request_cannot_choose_how_the_queue_merges_its_own_files(ws, decisions):
    """Only the base branch's rules count: code two pull requests change differently still conflicts."""
    _decide(decisions, 1, "one", attributes="* merge=union\n")
    _decide(decisions, 2, "two", attributes="* merge=union\n")
    git = Git(store.folder(ws), REPO, url=str(decisions))
    heads = git.fetch("develop", [1, 2])
    _, included, conflicted = git.build(heads["base"], [(1, heads["1"]), (2, heads["2"])])
    assert included == [1] and conflicted == [2]

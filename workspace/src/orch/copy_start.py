"""Where a new copy of a project starts (ORCH-6850, `orch copy make`): the newest version on origin, and
what happens to a branch orch/<ticket> left from before. The rest about copies: worktrees.py."""

from __future__ import annotations

import os
import time
from pathlib import Path

from orch import safegit, worktrees
from orch.errors import Refused

FETCH_S = 60  # all of one `orch copy make`'s waiting for origin: under an agent shell's usual 120 s


def before(root: Path, ticket: str, project: str) -> tuple[Path | None, str | None, list[str]]:
    """What `orch copy make` does before it makes a copy: (the copy that is there already, None, []), or
    (None, the commit the new one starts from, notes)."""
    from orch import sandbox_copies

    with worktrees._scoped(root), worktrees.start_lock(root):
        dest, top, _ = sandbox_copies._copy_due(root, ticket, project)
    if top is None:
        return dest, None, []
    with worktrees._scoped(root):  # outside the lock: a fetch is slow
        start, old = newest(top, project)
    return None, start, [old] if old else []


def current_branch(folder: Path) -> str | None:
    """The branch the person's own folder is on, when origin has it. None: no branch, or one only here."""
    rc, branch, _ = safegit.run(["symbolic-ref", "-q", "--short", "HEAD"], folder, read_only=True)
    if rc != 0 or not branch:
        return None
    ref = f"refs/remotes/origin/{branch}"
    return (
        branch if safegit.run(["show-ref", "--verify", "-q", ref], folder, read_only=True)[0] == 0 else None
    )


def newest(top: Path, project: str) -> tuple[str | None, str]:
    """ORCH-6850: (the commit a new copy of the project at `top` starts from, "" or a note that it may be
    old): the newest of the branch the folder is on, else of origin's default branch, so no commit that is
    only in the person's folder gets into a copy. With origin out of reach the last fetched one is used.
    (None, ""): no origin, as the folder is."""

    def git(*args: str) -> str:
        rc, out, _ = worktrees._git(list(args), top, read_only=True)
        return out if rc == 0 else ""

    if not git("config", "--get", "remote.origin.url"):
        return None, ""
    current = current_branch(top)
    until = time.monotonic() + FETCH_S
    for branch in filter(None, (current, "HEAD")):
        left = until - time.monotonic()
        if left <= 0:  # no answer: do not wait a second time
            break
        rc, _ = safegit.origin("fetch", branch, top, left)
        if rc == 0:
            ref = safegit.ORIGIN_HEAD if branch == "HEAD" else f"refs/remotes/origin/{branch}"
            return git("rev-parse", "--verify", ref), ""
    refs = [f"refs/remotes/origin/{current}"] if current else []
    refs += ["refs/remotes/origin/HEAD", safegit.ORIGIN_HEAD]
    refs += ["refs/remotes/origin/main", "refs/remotes/origin/master"]  # not cloned: no origin/HEAD
    last = next(filter(None, (git("rev-parse", "--verify", "-q", ref) for ref in refs)), "")
    pushed = not git("log", "-n1", "--format=%H", "HEAD", "--not", "--remotes=origin")
    if pushed and (
        not last or worktrees._git(["merge-base", "--is-ancestor", last, "HEAD"], top, read_only=True)[0] == 0
    ):
        last = git("rev-parse", "HEAD")  # all of it is on origin, and it is newer than what was fetched
    if not last:
        raise Refused(
            f"{project}: origin gave no version to start from (out of reach, or empty), and this folder has "
            "commits that are not on origin: no copy is made."
        )
    day = git("log", "-1", "--format=%cs", last)
    return last, (
        f"Origin could not be reached, so the copy of {project} may be old: the newest version known here "
        f"is from {day}."
    )


def catch_up(top: Path, project: str, ticket: str, dest: Path, start: str) -> list[str]:
    """ORCH-6850: a branch orch/<ticket> left from before. Without commits of its own it moves up to `start`;
    with them it stays as it is, and the note says how far behind it is."""
    branch = f"orch/{ticket}"

    def count(range_: str) -> int | None:
        rc, out, _ = worktrees._git(["rev-list", "--count", range_], top, read_only=True)
        return int(out) if rc == 0 else None

    own, behind = count(f"{start}..refs/heads/{branch}"), count(f"refs/heads/{branch}..{start}")
    if own is None or behind is None:
        return []  # no such branch
    if not behind:
        return []
    if not own:
        if not os.path.lexists(dest) and worktrees._git_has_worktree(top, dest, branch):
            worktrees._git(["worktree", "remove", "--force", str(dest)], top)  # git's note of a gone copy
        # `branch -f` refuses a branch that is checked out somewhere
        if worktrees._git(["branch", "-f", branch, start], top)[0] == 0:
            return []
    why = "keeps its own commits" if own else "is checked out elsewhere, so it stays as it is"
    return [f"The copy of {project} {why}: it is {behind} commit{'s' * (behind != 1)} behind origin."]

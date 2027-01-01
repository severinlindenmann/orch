"""The release keeper's git worktrees (release, fix release, revert): making one, and removing the ones
the keeper left behind, also one git never finished making (ORCH-6866). `w` is the keeper's World, whose
_git and _run start every command."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

WORKTREE_ADD_SECS = 600  # a full checkout on a busy computer can pass the 120 s other git calls get
HALF_MADE = "initializing"  # the lock reason git leaves on a worktree it did not finish making


def release_branch(part: str) -> str:
    return rf"release/part{re.escape(part)}-\d{{4}}"


def add(w, argv: list[str], wt: Path, br: str, had_branch: bool, made: dict) -> subprocess.CompletedProcess:
    """git worktree add, with what it made noted in `made` however it ended: git can make the folder and
    the branch and still fail (a hook) or run out of time (ORCH-6866)."""
    try:
        return w._run(["git", *argv], timeout=WORKTREE_ADD_SECS)
    finally:
        made["wt"] = wt.exists()
        made["branch"] = not had_branch and (
            w._git("rev-parse", "-q", "--verify", f"refs/heads/{br}").returncode == 0
        )


def row_of(w, wt: Path) -> dict[str, str]:
    """git's own entry for this worktree of the clone ({} when it has none)."""
    lst = w._git("worktree", "list", "--porcelain")
    if lst.returncode != 0:
        return {}
    me = wt.resolve()
    for block in lst.stdout.split("\n\n"):
        rows = dict(ln.split(" ", 1) for ln in block.splitlines() if " " in ln)
        if rows.get("worktree") and Path(rows["worktree"]).resolve() == me:
            return rows
    return {}


def remove(w, wt: Path) -> bool:
    """Remove a worktree the keeper made. git keeps one it did not finish locked as "initializing" and
    refuses a single --force; that lock alone is overridden, any other stays (ORCH-6866)."""
    if w._git("worktree", "remove", "--force", str(wt)).returncode == 0:
        return True
    if row_of(w, wt).get("locked") != HALF_MADE:
        return False
    return w._git("worktree", "remove", "--force", "--force", str(wt)).returncode == 0


def drop_leftover(w, wt: Path, branches: str, only_half_made: bool = False) -> bool:
    """A worktree an earlier pass left behind (stopped before it could undo): a worktree of the clone on a
    branch matching `branches` that never reached GitHub, with no change in it (#1998), or one git never
    finished making that holds nothing but what its checkout wrote (ORCH-6866). Removed with its branch,
    so later cuts go on. Anything else stays: False."""
    try:
        row = row_of(w, wt)
        br = row.get("branch", "").removeprefix("refs/heads/")
        if not br or not re.fullmatch(branches, br):
            return False
        half = row.get("locked") == HALF_MADE
        if half:
            # no commit of its own, and no file a person put or changed there
            if not any(
                w._git("merge-base", "--is-ancestor", br, x).returncode == 0
                for x in ("origin/develop", "origin/main")
            ) or (wt.exists() and not _only_checked_out(w, wt, br)):
                return False
        else:
            if only_half_made:
                return False
            clean = w._run(["git", "-C", str(wt), "status", "--porcelain", "--untracked-files=all"])
            if clean.returncode != 0 or clean.stdout.strip():
                return False
        seen = w._git("ls-remote", "--heads", "origin", br)
        if seen.returncode != 0 or seen.stdout.strip():
            return False
        if not remove(w, wt):
            return False
        w._git("branch", "-q", "-D", br)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return False
    return not wt.exists()


def _only_checked_out(w, wt: Path, br: str) -> bool:
    """Every file in a half-made worktree is the branch's own, whole or cut off while being written (a
    missing one is fine). git status cannot say this: the checkout stopped before it wrote the index."""
    tree = w._git("ls-tree", "-r", "-z", "--full-tree", br)
    if tree.returncode != 0:
        return False
    want = {}
    for entry in tree.stdout.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, _, blob = meta.split()
            want[path] = (mode, blob)
    files = []
    for top, dirs, names in os.walk(wt):
        links = [d for d in dirs if Path(top, d).is_symlink()]
        for name in names + links:
            path = Path(top, name)
            rel = path.relative_to(wt).as_posix()
            if rel == ".git":
                continue
            if rel not in want:
                return False
            if path.is_symlink():
                if os.readlink(path) != w._git("cat-file", "blob", want[rel][1]).stdout:
                    return False
            else:
                files.append(rel)
    if files and not (wt / ".git").is_file():
        return False  # git would answer for another repository
    for i in range(0, len(files), 100):
        some = files[i : i + 100]
        r = w._run(["git", "-C", str(wt), "hash-object", "--", *some])
        got = r.stdout.split()
        if r.returncode != 0 or len(got) != len(some):
            return False
        for rel, blob in zip(some, got, strict=True):
            if blob != want[rel][1]:
                whole = w._git("cat-file", "blob", want[rel][1]).stdout
                part = (wt / rel).read_text(encoding="utf-8", errors="replace").rstrip("\ufffd")
                if not whole.startswith(part):
                    return False
    return True


def run_tree(argv: list, timeout: float, **how) -> subprocess.CompletedProcess:
    """subprocess.run, but a timeout stops what the command started too: the checkout of `git worktree add`
    is a child of its own and would go on writing while the half-made folder is removed."""
    from orch.needs import _kill_tree

    p = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=os.name != "nt", **how
    )
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException:
        _kill_tree(p)
        for pipe in (p.stdout, p.stderr):
            pipe.close()
        raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err)

"""Build one group commit from several pull requests, without a work folder.

A bare, blobless copy of the repository lives in `.orch/addons/pull-requests/git/<owner>-<name>.git`. The base
branch and each pull request's head (`refs/pull/N/head`) are fetched; then each head is merged on top of the
last result with `git merge-tree --write-tree` and `git commit-tree`. A head that conflicts is left out of the
group. Nothing is checked out, so this works next to any other git work on the computer. Pushing the result is
one GitHub write. git signs in through gh (`gh auth git-credential`), so no token is written anywhere.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

from .store import Refused

SHA = re.compile(r"[0-9a-f]{40}")
NO_GIT = "The merge queue needs git (2.38 or newer) on this computer to build a group."
NAME, EMAIL = "orch merge queue", "merge-queue@orch.invalid"


_PREPARE = threading.Lock()


def commit_title(title: str | None) -> str:
    """A pull request title as one harmless line of a commit message: it closes no issue (no "#5", "GH-5" or
    address) and asks for nothing ("[skip ci]", "skip-checks:", an @mention)."""
    t = "".join(c if c.isprintable() and c not in "@`" else " " for c in str(title or ""))
    t = t.replace("[", "(").replace("]", ")")
    # characters first, then the references, each leaving a space: nothing taken out joins its neighbours to a new one
    t = re.sub(r"https?://\S*|\bGH-\d+|\S*#\d+|\bskip-checks\b", " ", t, flags=re.IGNORECASE)
    return " ".join(t.split())[:200]


class Git:
    def __init__(self, folder: Path, repo: str, url: str | None = None):
        git = shutil.which("git")
        if git is None:
            raise Refused(NO_GIT)
        self.git, self.repo = git, repo
        self.dir = folder / "git" / (repo.replace("/", "-") + ".git")
        self.url = url or f"https://github.com/{repo}.git"
        gh = shutil.which("gh")
        self.cred = ["-c", "credential.helper="] + (
            ["-c", f'credential.helper=!"{gh}" auth git-credential'] if gh else []
        )

    def run(
        self, *args: str, timeout: int = 300, ok=(0,), attributes: str = ""
    ) -> subprocess.CompletedProcess:
        # no inherited GIT_DIR / GIT_WORK_TREE / ...: they would point git at another repository
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        if attributes:  # git older than 2.41 does not know it and merges without them, as before
            env["GIT_ATTR_SOURCE"] = attributes
        try:
            got = subprocess.run(
                [self.git, *self.cred, f"--git-dir={self.dir}", *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, stdin=subprocess.DEVNULL, env=env, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            raise Refused(f"git {args[0]} did not finish in time.") from None
        except OSError:
            raise Refused(NO_GIT) from None
        if got.returncode not in ok:
            why = next((x.strip() for x in (got.stderr or got.stdout).splitlines() if x.strip()), "no reason")
            raise Refused(f"git {args[0]} failed: {why[:200]}")
        return got

    def prepare(self) -> None:
        with (
            _PREPARE
        ):  # the side look and a group may both prepare it: git refuses two writes of its config at once
            if not (self.dir / "HEAD").is_file():
                self.dir.mkdir(parents=True, exist_ok=True)
                self.run("init", "--bare", "-q", str(self.dir))
            self.run("config", "remote.origin.url", self.url)

    def fetch(self, base: str, numbers: list[int]) -> dict[str, str]:
        """Fetch the base branch and the pull request heads. Returns {"base": sha, "<n>": sha}."""
        self.prepare()
        specs = [f"+refs/heads/{base}:refs/queue/base"] + [
            f"+refs/pull/{n}/head:refs/queue/pr/{n}" for n in numbers
        ]
        self.run("fetch", "-q", "--no-tags", "--filter=blob:none", "origin", *specs, timeout=600)
        out = {"base": self._sha("refs/queue/base")}
        for n in numbers:
            out[str(n)] = self._sha(f"refs/queue/pr/{n}")
        return out

    def fetch_open(self, base: str, numbers: list[int]) -> None:
        """Fetch the base branch and these pull request heads under names of their own (own_commits), so it never
        meets a group being built."""
        self.prepare()
        specs = [f"+refs/heads/{base}:refs/queue/open-base"] + [
            f"+refs/pull/{n}/head:refs/queue/open/{n}" for n in numbers
        ]
        self.run("fetch", "-q", "--no-tags", "--filter=blob:none", "origin", *specs, timeout=600)

    def own_commits(self, number: int) -> frozenset[str]:
        """The commits of a pull request that the base branch does not have (after fetch_open)."""
        got = self.run("rev-list", f"refs/queue/open/{int(number)}", "^refs/queue/open-base")
        return frozenset(got.stdout.split())

    def _sha(self, ref: str) -> str:
        sha = self.run("rev-parse", "--verify", ref).stdout.strip()
        if not SHA.fullmatch(sha):
            raise Refused(f"git did not name a commit for {ref}.")
        return sha

    def build(
        self, base_sha: str, heads: list[tuple[int, str]], titles: dict[int, str] | None = None
    ) -> tuple[str, list[int], list[int]]:
        """Merge each (number, head sha) on top of base_sha in order. Returns (result sha, included, conflicted).
        titles: each pull request's title goes below the first line, so an update can say what changed (ORCH-6674).
        How a file is merged (.gitattributes: docs/decisions.md keeps both sides, #6069) is read from base_sha: a
        bare copy has no work folder to read it from, and a pull request must not choose it for itself."""
        cur, included, conflicted = base_sha, [], []
        ident = [] if self._has_identity() else ["-c", f"user.name={NAME}", "-c", f"user.email={EMAIL}"]
        for n, head in heads:
            got = self.run(
                "merge-tree", "--write-tree", "--no-messages", cur, head, ok=(0, 1), attributes=base_sha
            )
            tree = (got.stdout.splitlines() or [""])[0].strip()
            if got.returncode == 1 or not SHA.fullmatch(tree):
                conflicted.append(n)
                continue
            said = commit_title((titles or {}).get(n))
            msg = f"Merge queue: take in #{n}" + (f"\n\n{said}" if said else "")
            cur = self.run(*ident, "commit-tree", tree, "-p", cur, "-p", head, "-m", msg).stdout.strip()
            included.append(n)
        return cur, included, conflicted

    def sources(self, sha: str, names: list[str], most: int = 6) -> dict[str, str]:
        """{path: text} of the files in commit sha whose file name is one of names (the failed tests a red group's
        logs name, ORCH-1377), at most `most`; a file git cannot read is left out. Reads only."""
        want = {n for n in names if n}
        if not want:
            return {}
        listed = self.run("ls-tree", "-r", "--name-only", sha, timeout=120).stdout.splitlines()
        out: dict[str, str] = {}
        for path in listed:
            if path.rsplit("/", 1)[-1] in want and len(out) < most:
                got = self.run("show", f"{sha}:{path}", timeout=120, ok=(0, 128))
                if got.returncode == 0:
                    out[path] = got.stdout[:200_000]
        return out

    def _has_identity(self) -> bool:
        got = self.run("config", "--get", "user.email", ok=(0, 1))
        return bool(got.stdout.strip())

    def export(self, sha: str, dest: Path, timeout: int = 600) -> None:
        """The files of commit sha into dest, as a plain folder with no link back to this copy (precheck.py): code
        in it can never write this copy's hooks or config. Missing file contents are fetched as git reads them."""
        import tarfile
        import tempfile

        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        with tempfile.TemporaryFile() as tar:
            try:
                got = subprocess.run(
                    [self.git, *self.cred, f"--git-dir={self.dir}", "archive", "--format=tar", sha],
                    stdout=tar, stderr=subprocess.PIPE, timeout=timeout, stdin=subprocess.DEVNULL, env=env,
                    check=False,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                raise Refused("git archive did not finish in time.") from None
            except OSError:
                raise Refused(NO_GIT) from None
            if got.returncode != 0:
                why = (got.stderr or b"").decode("utf-8", "replace").strip().splitlines()
                raise Refused(f"git archive failed: {(why or ['no reason'])[0][:200]}")
            tar.seek(0)
            dest.mkdir(parents=True, exist_ok=True)
            try:
                with tarfile.open(fileobj=tar) as t:
                    if hasattr(tarfile, "data_filter"):  # no paths outside dest, no device files
                        t.extractall(dest, filter="data")
                    else:  # pragma: no cover - Python 3.11 before 3.11.4
                        t.extractall(dest)  # a tar git itself wrote from a commit tree
            except (
                tarfile.TarError,
                OSError,
            ) as e:  # e.g. a link pointing outside the tree: no copy, not red
                raise Refused(
                    f"the files of {sha[:12]} could not be unpacked: {e.__class__.__name__}"
                ) from None

    def push(self, sha: str, branch: str) -> None:
        self.run("push", "-q", "origin", f"{sha}:refs/heads/{branch}", timeout=600)

    def changes(self, base_sha: str, sha: str, paths: list[str]) -> bool:
        """True when sha changes any of these files compared with base_sha."""
        got = self.run("diff", "--quiet", base_sha, sha, "--", *paths, ok=(0, 1))
        return got.returncode == 1

    def worktree_add(self, folder: Path, sha: str) -> None:
        """A clean copy of one commit for the local check (localcheck.py); the files it lacks are fetched."""
        self.run("worktree", "add", "-q", "--detach", str(folder), sha, timeout=900)

    def worktree_remove(self, folder: Path) -> None:
        """Remove the copy again; a copy git cannot remove is pruned once its folder is gone."""
        try:
            self.run("worktree", "remove", "--force", str(folder))
        except Refused:
            shutil.rmtree(folder, ignore_errors=True)
            self.run("worktree", "prune", ok=(0, 1, 128))

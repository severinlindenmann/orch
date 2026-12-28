"""Held branches: a helper's `git push` to a branch listed in `.orch/run/held-branches.json` is refused.

Whoever holds a branch writes {"held": [{"repo", "branch", "why", "until"}]} there (an add-on that is checking
it); `why` is the whole refusal the helper reads and `until` (unix time) ends a hold nobody took back. The
before-tool guard (orch.protected.hook_answer) asks here. Light security like that guard: it stops a helper's
mistake, not a push hidden in a script; whoever holds the branch must cope with a push that gets through.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from orch import iosbuilds, safegit

FILE = "run/held-branches.json"
_GIT_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})  # git options with a value
_PUSH_VALUE = frozenset({"-o", "--push-option", "--receive-pack", "--exec", "--repo"})


def held(root: Path) -> list[dict]:
    try:
        rows = json.loads((root / ".orch" / FILE).read_text(encoding="utf-8"))["held"]
        return [r for r in rows if float(r["until"]) > time.time() and r["branch"] and r["why"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _git(cwd: Path, *args: str) -> str:
    code, out, _err = safegit.run(list(args), cwd, timeout=5, read_only=True)
    return out if code == 0 else ""


def _push(words: list[str], cwd: Path) -> tuple[Path, list[str]] | None:
    """(the folder git runs in, the words after `push`) when these words of one command are a git push."""
    name, args, _shell = iosbuilds._command(words)  # noqa: SLF001 - the one shell reader
    if os.path.basename(name) != "git":
        return None
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            cwd = cwd / os.path.expanduser(args[i + 1])
        i += 2 if args[i] in _GIT_VALUE else 1
    return (cwd, args[i + 1 :]) if args[i : i + 1] == ["push"] else None


def _targets(cwd: Path, args: list[str]) -> tuple[str, list[str] | None]:
    """(owner/name of the remote pushed to, the branch names pushed to; None = every branch)."""
    plain, every, i = [], False, 0
    while i < len(args):
        a = args[i]
        if a in ("--all", "--mirror", "--branches"):
            every = True
        if a.startswith("-"):
            i += 2 if a in _PUSH_VALUE else 1
            continue
        if not a.isdigit():  # what the reader leaves of 2>&1
            plain.append(a)
        i += 1
    here = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    remote = plain[0] if plain else _git(cwd, "config", "--get", f"branch.{here}.remote") or "origin"
    url = remote  # an address given in place of a remote's name
    if not re.search(r"[/:]", remote):
        url = _git(cwd, "config", "--get", f"remote.{remote}.pushurl") or _git(
            cwd, "config", "--get", f"remote.{remote}.url"
        )
    m = re.search(r"([^/:]+/[^/]+?)(?:\.git)?/?$", url)
    repo = m.group(1).lower() if m else ""
    if every:
        return repo, None
    out = []
    for spec in plain[1:] or ["HEAD"]:
        dst = spec.lstrip("+").rsplit(":", 1)[-1].removeprefix("refs/heads/")
        out.append(here if dst in ("HEAD", "@") else dst)
    return repo, out


def verdict(root: Path, command: str, cwd: Path) -> str | None:
    """The refusal for this command, or None when it may run."""
    if "push" not in command:
        return None
    rows = held(root)
    if not rows:
        return None
    cmds: list[list[str]] = []
    iosbuilds._scan(command, 0, cmds, [])  # noqa: SLF001
    for words in cmds:
        name, args, _shell = iosbuilds._command(words)  # noqa: SLF001
        if name == "cd" and args:
            cwd = cwd / os.path.expanduser(args[0])
            continue
        got = _push(words, cwd)
        if got is None:
            continue
        repo, branches = _targets(*got)
        for r in rows:
            if str(r.get("repo") or "").lower() == repo and (branches is None or r["branch"] in branches):
                return str(r["why"])
    return None

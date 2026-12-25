"""Signing the queue's own processes in as the set login (ORCH-6159). After a restart a login script starts orch,
gh uses its default account and the runner would not run. The sign-in gh already keeps for the set login goes
into GH_TOKEN of this process (and so of the gh and git it starts): never into a file or a log. It is marked as
handed (orch.launchenv), so a helper the queue wakes does not get it."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from orch import ghmerge, launchenv

from . import settings


def stored_token(login: str) -> str | None:
    """The token gh keeps for this login on github.com, None when it has none (or gh cannot say)."""
    gh = shutil.which("gh")
    if gh is None:
        return None
    try:
        got = subprocess.run(
            [gh, "auth", "token", "--hostname", "github.com", "--user", login],
            env=ghmerge.own_env(),  # gh's own store, not a token variable of whoever started this
            capture_output=True,
            text=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    token = (got.stdout or "").strip()
    return token if got.returncode == 0 and token and not any(c.isspace() for c in token) else None


def lend(login: str) -> bool:
    """Sign this process in as login; False when gh has no sign-in for it."""
    token = stored_token(login)
    if token is None:
        return False
    handed = os.environ.get(launchenv.HANDED, "")
    os.environ.update(launchenv.mark_handed({launchenv.HANDED: handed, "GH_TOKEN": token}, ["GH_TOKEN"]))
    return True


def use(root: Path, github) -> None:
    """When a login is set and gh uses another one here, sign in as the set one. github() makes the client."""
    want = settings.login(root)
    if want and not settings.same_login(github().login(), want):
        lend(want)


def missing(root: Path) -> str | None:
    """The set login when gh keeps no sign-in for it here (asks gh's own store only, not GitHub)."""
    want = settings.login(root)
    return want if want and stored_token(want) is None else None


def missing_text(want: str) -> str:
    return (
        f"The merge queue merges only as {want}, and gh has no sign-in for {want} on this computer. "
        "Sign in once: gh auth login"
    )

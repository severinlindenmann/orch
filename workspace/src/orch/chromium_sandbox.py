"""A Linux that blocks the browser's own sandbox (ORCH-6820). Ubuntu 23.10 and later let only programs with an
AppArmor profile make user namespaces; a downloaded Chromium has none and ends with "No usable sandbox". orch
names that and the one-time admin fix. It never starts a browser without its sandbox to get past it."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

SAID = "No usable sandbox"  # Chromium's own words in its error output

# Only a browser Playwright downloaded: the path goes into a command an admin runs, so nothing else may,
# and no character that means something to AppArmor's patterns or ends its quotes.
_DOWNLOADED = re.compile(r"(/[\w ./-]*/ms-playwright)/chromium-\d+/chrome-linux[\w-]*/chrome")


def _restricted() -> bool:
    try:
        return Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == "1"
    except OSError:
        return False


def message(program: str) -> str:
    """What the person reads when this browser ended because its sandbox is blocked."""
    first = "This Linux does not let the browser protect itself (its sandbox is blocked), so it cannot start."
    if not _restricted():
        return f"{first} Inside a container this is often switched off: run orch outside of it."
    found = _DOWNLOADED.fullmatch(os.path.realpath(program))
    if not found:
        return (
            f"{first} Ubuntu allows it only for programs it knows: someone with admin rights adds "
            f"an AppArmor profile for {program}."
        )
    lines = (
        "abi <abi/4.0>,",
        "include <tunables/global>",
        # every build, so the next update of the browser needs no new profile
        f'profile orch-chromium "{found[1]}/chromium-*/chrome-linux*/chrome" flags=(unconfined) {{',
        "  userns,",
        "}",
    )
    profile = "/etc/apparmor.d/orch-chromium"
    text = " ".join(map(shlex.quote, lines))
    return (
        f"{first} Ubuntu allows it only for programs it knows. Someone with admin rights runs "
        f"this once, then you try again:\nprintf '%s\\n' {text} "
        f"| sudo tee {profile} >/dev/null && sudo apparmor_parser -r {profile}\n"
    )


def blocked(program: str) -> str | None:
    """For a health check: message() when this browser cannot start here. Elsewhere nothing is started."""
    if not _restricted():
        return None
    with tempfile.TemporaryDirectory(prefix="orch-probe-", ignore_cleanup_errors=True) as profile:
        argv = [
            program,
            "--headless=new",
            "--use-mock-keychain",
            "--password-store=basic",
            "--no-first-run",
            f"--user-data-dir={profile}",
            "--dump-dom",
            "about:blank",
        ]
        try:
            r = subprocess.run(argv, capture_output=True, timeout=30, stdin=subprocess.DEVNULL, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None  # no answer either way: the picture or the page says it then
    return message(program) if SAID.encode() in r.stderr else None

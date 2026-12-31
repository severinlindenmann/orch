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

PROBE_SECONDS = 4  # the setup check gives an add-on 8 in all

# Below the person's own .cache only, where Playwright puts its browser: the path goes into a command an admin
# runs, and a helper can name any other program (ORCH_SHOT_BROWSER, PLAYWRIGHT_BROWSERS_PATH). No character
# that means something to AppArmor's patterns or ends its quotes.
_HOME = re.compile(r"/[\w@+ ./-]+")
_BUILD = re.compile(r"/\.cache/ms-playwright/chromium-\d+/chrome-linux[\w-]*/chrome")


def restricted() -> bool:
    try:
        return Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == "1"
    except OSError:
        return False


def _container() -> bool:
    """Docker or Podman: the host's setting shows here, and no AppArmor profile can be added from inside."""
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def _home() -> str:
    """The person's home from the system's list of users: $HOME is whatever the caller says."""
    import pwd  # not on Windows, where nothing asks

    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def message(program: str) -> str:
    """What the person reads when this browser ended because its sandbox is blocked. The first line stands
    alone: some places show only that one."""
    first = "This Linux does not let the browser protect itself (its sandbox is blocked), so it cannot start."
    if _container() or not restricted():
        return f"{first}\nIn a container this is common: run orch outside of it. Else ask who looks after it."
    home, real = _home(), os.path.realpath(program)
    known = "Ubuntu allows it only for programs it knows."
    if not (_HOME.fullmatch(home) and real.startswith(home) and _BUILD.fullmatch(real[len(home) :])):
        which = program if program.isprintable() else "it"
        return f"{first}\n{known} Someone with admin rights adds an AppArmor profile for {which}."
    name = f"orch-chromium-{os.getuid()}"  # one per person: a second one never takes the first one's place
    lines = (
        "abi <abi/4.0>,",
        "include <tunables/global>",
        # every build, so the next update of the browser needs no new profile
        f'profile {name} "{home}/.cache/ms-playwright/chromium-*/chrome-linux*/chrome" flags=(unconfined) {{',
        "  userns,",
        "}",
    )
    file = f"/etc/apparmor.d/{name}"
    text = " ".join(map(shlex.quote, lines))
    return (
        f"{first}\n{known} Someone with admin rights runs this once, then you try again:\n"
        f"printf '%s\\n' {text} | sudo tee {file} >/dev/null && sudo apparmor_parser -r {file}\n"
    )


def blocked(program: str) -> str | None:
    """For a health check: message() when this browser cannot start here. Elsewhere nothing is started."""
    if not restricted():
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
            r = subprocess.run(
                argv, capture_output=True, timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return None  # no answer either way: the picture or the page says it then
    return message(program) if SAID.encode() in r.stderr else None

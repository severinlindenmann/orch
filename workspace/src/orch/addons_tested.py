"""The package versions orch was tested with (workspace/tested-versions.txt), handed to uv by every
install and update (ORCH-5187). install.sh and install.ps1 do the same for the first install."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from orch import addons, safegit
from orch.errors import Refused

_TESTED_PATH = "workspace/tested-versions.txt"
_TESTED_LINE = re.compile(r"(#.*|[a-z0-9][a-z0-9._-]*==[A-Za-z0-9.+!]+)?")
_tested_cache: dict[tuple[str, str], str | None] = {}


def _fetch_tested(r: str, at: str) -> str | None:
    """The versions the orch at `at` was tested with (its tested-versions.txt); None when that orch has no
    such list or its host can not be asked. Refused when the list can not be read now: an update must not
    quietly take other versions. Tests replace this."""
    folder = addons.file_repo(r)
    if folder is not None:
        rc, out, _ = safegit.run(["show", f"{at}:{_TESTED_PATH}"], folder, 10, read_only=True, root=folder)
        return out if rc == 0 else None
    m = re.fullmatch(r"https://github\.com/([^/]+)/([^/]+)", r.removesuffix(".git"))
    if not m:
        return None
    from urllib.error import HTTPError
    from urllib.request import urlopen

    url = f"https://raw.githubusercontent.com/{m[1]}/{m[2]}/{at}/{_TESTED_PATH}"
    for wait in (2, 4, 8, 16, 32, 64, None):  # as install.ps1: a short outage of the host passes (ORCH-6359)
        try:
            with urlopen(url, timeout=10) as resp:  # noqa: S310 (fixed https host)
                text = resp.read(512 * 1024).decode("utf-8", "replace")
            if all(_TESTED_LINE.fullmatch(ln) for ln in text.splitlines()):
                return text
        except HTTPError as e:
            if e.code == 404:
                return None
        except OSError:
            pass
        if wait:
            time.sleep(wait)
    raise Refused(
        "Could not read the list of tested package versions from raw.githubusercontent.com, so nothing was "
        "changed. Check the internet connection and try again."
    )


def _uv_holds_versions() -> bool:
    """Does this uv know --build-constraints for a tool? An older one stops at an option it does not know."""
    uv = addons._which_uv()
    if not uv:
        return False
    try:
        r = subprocess.run([uv, "tool", "install", "--help"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return b"--build-constraints" in (r.stdout or b"")


def _tested_flags(entries: list[dict]) -> list[str]:
    """uv options that hold orch's packages at the tested versions, not the newest on PyPI (ORCH-5187)."""
    others = [e["name"] for e in entries if e["source"] != "built-in"]
    if others:  # it may need other versions than orch was tested with; orch must still update
        print(f"Note: add-on {others[0]} is not part of orch, so uv picks the package versions.")
        return []
    if addons._is_local(addons.repo()):
        path = Path(addons.repo()) / _TESTED_PATH
        if not path.is_file():
            return []
    else:
        at = (addons.repo(), addons.ref())
        if at not in _tested_cache:
            _tested_cache[at] = _fetch_tested(*at)
        text = _tested_cache[at]
        if text is None:
            return []
        # stays: on Windows uv reads it after this command has ended
        path = addons.home() / "tested-versions.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        addons._write_atomic(path, text)
    if not addons._which_uv():
        return []  # the install itself says that uv is missing
    if not _uv_holds_versions():
        print("Note: this uv is too old to hold orch's packages at the tested versions. Update uv.")
        return []
    return ["--constraints", str(path), "--build-constraints", str(path)]

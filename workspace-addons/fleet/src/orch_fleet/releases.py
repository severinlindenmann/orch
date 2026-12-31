"""The list of checksums that ships with orch (releases.json): the relay, publish and Kiri versions this orch sets up
when no fleet file names them, and which orch commit this is.

The list is made by scripts/gen_fleet_releases.py, which downloads every program and checks it. Setup compares a
download with this list AND with the release's own one, as it does for a fleet file.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .fleetfile import ARCHES, COMMIT_RE, SHA_RE, VERSION_RE, Refused

SCHEMA = "orch.fleet-releases/1"
NAMES = ("relay", "publish", "kiri")
FILE = Path(__file__).with_name("releases.json")
# GitHub writes the commit id into this file in the source download orch installs from (.gitattributes, export-subst)
COMMIT_FILE = Path(__file__).with_name("commit.txt")


def load(path: Path | None = None) -> dict:
    """The shipped list; refused when it is missing or not whole. There is no fallback: without it nothing that is
    downloaded could be checked."""
    path = path or FILE
    end = "Nothing was changed. Update orch, or give a fleet file with the versions and checksums."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused(f"This orch came without its list of checksums ({path.name}), so no download can be checked. "
                      + end) from None  # fmt: skip
    except (OSError, ValueError):
        data = None
    if (
        not isinstance(data, dict)
        or data.get("schema") != SCHEMA
        or not all(_whole(data.get(n)) for n in NAMES)
    ):
        raise Refused(f"The list of checksums of this orch ({path.name}) cannot be read, so no download can be "
                      "checked. " + end)  # fmt: skip
    return data


def _whole(rel) -> bool:
    if not isinstance(rel, dict) or not isinstance(rel.get("sha256"), dict):
        return False
    return bool(VERSION_RE.fullmatch(str(rel.get("version")))) and all(
        SHA_RE.fullmatch(str(rel["sha256"].get(a))) for a in ARCHES
    )


def orch_commit(here: Path | None = None) -> str:
    """The commit of the orch that runs, so the shared orch on the server is this same one."""
    here = here or Path(__file__).resolve().parent
    for found in (_from_download(here), _from_shared(here), _from_install(), _from_checkout(here)):
        if found:
            return found
    raise Refused("Could not tell which version of orch this is. Install orch from its release, or give a fleet "
                  "file with releases.orch.commit. Nothing was changed.")  # fmt: skip


def _commit(text) -> str | None:
    text = str(text or "").strip()
    return text if COMMIT_RE.fullmatch(text) else None


def _from_download(here: Path) -> str | None:
    try:
        return _commit((here / COMMIT_FILE.name).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _from_shared(here: Path) -> str | None:
    """The shared orch of a fleet server: its folder has the file `installed`, first line the commit."""
    for p in here.parents:
        if p.name == "venv":
            try:
                return _commit((p.parent / "installed").read_text(encoding="utf-8").partition("\n")[0])
            except (OSError, UnicodeDecodeError):
                return None
    return None


def _from_install() -> str | None:
    """A git install: uv recorded the commit (PEP 610 direct_url.json)."""
    from importlib.metadata import PackageNotFoundError, distribution

    try:
        d = json.loads(distribution("orch-fleet").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, OSError, ValueError):
        return None
    vcs = d.get("vcs_info") if isinstance(d, dict) else None
    return _commit(vcs.get("commit_id")) if isinstance(vcs, dict) else None


def _from_checkout(here: Path) -> str | None:
    """A git clone of orch, run from its folder."""
    top = next((p for p in here.parents if (p / ".git").exists()), None)
    if top is None or not re.search(r"workspace-addons/fleet/src/orch_fleet$", here.as_posix()):
        return None
    try:
        r = subprocess.run(["git", "-C", str(top), "rev-parse", "HEAD"], capture_output=True, text=True,
                           timeout=30, check=False)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _commit(r.stdout) if r.returncode == 0 else None

"""The helper tool (the agent program helpers run) at the version the fleet file pins, once for every user.

Without one no workspace on the server can take its model key (ORCH-4482: "No helper tool here can start on an
Anthropic key"). The owner's rule (19 Dec, ORCH-4567): fleet installs it, the version is written in the fleet file,
one install for all users. Like relay and publish, the download must match two checksums: the one in the fleet
file and the one the tool's own release lists (its manifest). It goes to /opt/orch/fleet/helper-tool/<version>/
(root's, readable by all) with a link in /usr/local/bin pointing at it, and its own self-update is turned off for
every user (a pinned version that updates itself is no longer pinned). Which tool, its download address and its
settings file are orch's own data (orch/agents/server.json), like everything else that names a helper tool.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from orch import agentsdata

from . import pinned
from .fleetfile import Refused

TOOL = json.loads((agentsdata.agents_dir() / "server.json").read_text(encoding="utf-8"))["tool"]
PROGRAM = TOOL["program"]
DOWNLOADS = TOOL["releases"]
BASE = pinned.TOOL_BASE / "helper-tool"
LINK = Path(TOOL["link"])
MANAGED = Path(TOOL["settings"])  # settings every user's tool reads and cannot change
PLATFORM = TOOL["platforms"]
NO_SELF_UPDATE = TOOL["no_self_update"]
MAX_TOOL = 600 * 1024 * 1024  # one file of about 330 MB (2.1.352), with room to grow
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def _manifest_pin(text: str, platform: str) -> str | None:
    try:
        sha = json.loads(text)["platforms"][platform]["checksum"]
    except (ValueError, KeyError, TypeError):
        return None
    return sha if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha) else None


def _download(sysm, version: str, platform: str, pin: str, dest: Path) -> None:
    """dest is the checked program: its checksum equals the fleet file's AND the release manifest's."""
    dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(dest.parent, 0o755)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        man = Path(tmp) / "manifest.json"
        sysm.fetch(f"{DOWNLOADS}/{version}/manifest.json", man, 1024 * 1024)
        listed = _manifest_pin(man.read_text(encoding="utf-8", errors="replace"), platform)
        if listed is None:
            raise Refused(
                f"The helper tool {version} lists no checksum for {platform}. Nothing was installed."
            )
        if listed != pin:
            raise Refused(f"The checksum of the helper tool {version} in the fleet file differs from its release's "
                          "own list. Nothing was installed: check which one is right.")  # fmt: skip
        got = Path(tmp) / PROGRAM
        sysm.fetch(f"{DOWNLOADS}/{version}/{platform}/{PROGRAM}", got, MAX_TOOL)
        if pinned.sha256_file(got) != pin:
            raise Refused(f"The downloaded helper tool {version} does not match its checksum: the file was "
                          "changed. Nothing was installed.")  # fmt: skip
        os.chmod(got, 0o755)
        os.replace(got, dest)


def _not_ours(link: Path, base: Path) -> bool:
    """A program or link someone else put there; npm -g makes a link too."""
    if link.is_symlink():
        return not Path(os.readlink(link)).is_relative_to(base)
    return link.exists()


def _point(link: Path, target: Path) -> bool:
    """link points at target (swapped in one step); True when it changed."""
    if link.is_symlink() and os.readlink(link) == str(target):
        return False
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(f".{link.name}.fleet")
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(target)
    os.replace(tmp, link)
    return True


def _settings(managed: Path) -> dict:
    """The settings all users get, as they are now."""
    try:
        data = json.loads(managed.read_text()) if managed.exists() else {}
    except ValueError:
        raise Refused(f"{managed} is not valid JSON. Fix or remove it, then run again.") from None
    if not isinstance(data, dict) or not isinstance(data.get("env", {}), dict):
        raise Refused(f"{managed} is not a settings file fleet can read. Fix or remove it, then run again.")
    return data


def _no_self_update(managed: Path, data: dict) -> bool:
    """The tool's self-update off in the settings all users get; other settings in that file are kept. True when it
    changed."""
    if NO_SELF_UPDATE.items() <= data.get("env", {}).items():
        return False
    data.setdefault("env", {}).update(NO_SELF_UPDATE)
    if not managed.parent.is_dir():
        managed.parent.mkdir(parents=True)
        os.chmod(managed.parent, 0o755)  # also under a strict umask: a user who cannot read it keeps updating
    tmp = managed.with_name(f".{managed.name}.fleet")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, managed)
    return True


def install(
    release: dict | None, sysm, steps, base: Path = BASE, link: Path = LINK, managed: Path = MANAGED
) -> str:
    """The pinned helper tool for all users; a second run with the same version changes nothing, a new version
    is one change (the old one is removed after the switch)."""
    if not release:
        return steps("helper tool", "skipped", "no releases.helper_tool in the file")
    version = release["version"]
    if not VERSION_RE.fullmatch(version):  # it names a folder: only the form the file check lets through
        raise Refused(f"releases.helper_tool.version '{version}' is not a version such as 2.1.352.")
    arch = sysm.arch()
    platform = PLATFORM.get(arch)
    if platform is None:
        raise Refused(f"The helper tool has no build for this server's processor ({arch}).")
    pin = pinned._pin("helper_tool", release["sha256"], arch)
    dest = base / version / PROGRAM
    # everything that can refuse comes before the download and before users get the new version
    if _not_ours(link, base):
        raise Refused(f"{link} is a program someone else installed. Remove it (fleet installs the pinned helper "
                      "tool there), then run again.")  # fmt: skip
    data = _settings(managed)
    did = []
    if not pinned._checked(dest, pin):
        _download(sysm, version, platform, pin, dest)
        did.append(f"installed {version}")
    os.chmod(base, 0o755)
    if _no_self_update(managed, data):
        did.append("self-update off for all users")
    if _point(link, dest):
        did.append(f"{link} points at {version}")
    for old in base.iterdir():  # versions no longer pinned
        if old.name != version and old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
            did.append(f"removed {old.name}")
    return steps("helper tool", "changed" if did else "ok", "; ".join(did) or version)

"""Services jobs a test left in the account (ORCH-3334): one implementation for every pytest tree and e2e.

A services job made inside a test home writes its plist under the test's HOME, but `launchctl bootstrap`
loads it into the account's real gui/<uid> domain: when the test home is deleted the job stays loaded and
launchd keeps starting it again (ORCH-3262: a preview job of a deleted ~/.orch-test home respawned with exit
code 2 for weeks). On Linux the unit lands in the account's real ~/.config/systemd/user.

`jobs_under(roots)` finds every orch services job whose plist, working folder or log lies under one of the
folders (loaded in launchd, or a plist / unit file in the account's real folder); `sweep(roots)` boots each
out and deletes its file by exact path. Jobs of real workspaces never match: their folders are not test
folders.

By hand, before deleting a test home: `python3 workspace/tests/svc_guard.py <test home>` (prints what it
removed).
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path

PREFIX = "ch.orch.svc."  # launchd label of a services job (orch_services.drivers.launchd.label)
UNIT_PREFIX = "orch-svc-"  # systemd unit of a services job
_FIELDS = re.compile(r"^\s*(path|working directory|stdout path|stderr path) = (.+)$", re.MULTILINE)


def _os() -> str:
    return sys.platform


def real_home() -> Path:
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        return Path.home()


def _forms(roots) -> list[str]:
    """Each folder as given and resolved (/var/folders is /private/var/folders on macOS), no end slash."""
    out: set[str] = set()
    for r in roots:
        for p in (str(r), os.path.realpath(r)):
            p = p.rstrip(os.sep)
            if p:
                out.add(p)
    return sorted(out)


def _inside(path: str, forms: list[str]) -> bool:
    path = path.strip()  # a path may end in "/" even on Windows (a unit file, a plist written elsewhere)
    return any(path == f or path.startswith((f + os.sep, f + "/")) for f in forms)


def _run(argv: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:  # no launchctl / systemctl here, or it hangs
        return subprocess.CompletedProcess(argv, 127, "", str(e))


def _uid() -> int:
    return os.getuid() if hasattr(os, "getuid") else 0  # Windows has none (only the fake tests get here)


def _loaded_labels() -> list[str]:
    cp = _run(["launchctl", "list"])
    labels = []
    for ln in cp.stdout.splitlines()[1:]:
        parts = ln.split("\t")
        if len(parts) == 3 and parts[2].startswith(PREFIX):
            labels.append(parts[2])
    return labels


def print_fields(text: str) -> list[str]:
    """The plist path, working folder and log paths in `launchctl print` output."""
    return [m.group(2) for m in _FIELDS.finditer(text)]


def plist_fields(data: bytes) -> list[str]:
    try:
        d = plistlib.loads(data)
    except Exception:  # a broken plist is not ours to judge
        return []
    if not isinstance(d, dict):
        return []
    return [str(d[k]) for k in ("WorkingDirectory", "StandardOutPath", "StandardErrorPath") if d.get(k)]


def _mac_jobs(forms: list[str], home: Path) -> dict[str, Path | None]:
    found: dict[str, Path | None] = {}
    others: set[str] = set()  # loaded by a job that is not a test's: never stopped, its file kept
    for label in _loaded_labels():
        fields = print_fields(_run(["launchctl", "print", f"gui/{_uid()}/{label}"]).stdout)
        if any(_inside(f, forms) for f in fields):
            found[label] = None
        else:
            others.add(label)
    folder = home / "Library" / "LaunchAgents"
    for p in sorted(folder.glob(f"{PREFIX}*.plist")) if folder.is_dir() else []:
        label = p.name.removesuffix(".plist")
        if label in others:
            continue
        try:
            fields = plist_fields(p.read_bytes())
        except OSError:
            continue
        if any(_inside(f, forms) for f in fields):
            found[label] = p
    return found


def _unit_values(text: str) -> list[str]:
    """WorkingDirectory and the log path of a unit file, or of `systemctl show` output."""
    out = []
    for ln in text.splitlines():
        key, _, value = ln.partition("=")
        if key == "WorkingDirectory" or key == "FragmentPath":
            out.append(value)
        elif key == "StandardOutput" and value.startswith("append:"):
            out.append(value.removeprefix("append:"))
    return out


def _linux_jobs(forms: list[str], home: Path) -> dict[str, Path | None]:
    found: dict[str, Path | None] = {}
    folder = home / ".config" / "systemd" / "user"
    for p in sorted(folder.glob(f"{UNIT_PREFIX}*.service")) if folder.is_dir() else []:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(_inside(v, forms) for v in _unit_values(text)):
            found[p.name] = p
    # loaded units too: a running one stays after its file is gone
    cp = _run(["systemctl", "--user", "list-units", f"{UNIT_PREFIX}*", "--all", "--plain", "--no-legend"])
    for ln in cp.stdout.splitlines() if cp.returncode == 0 else []:
        unit = ln.split()[0] if ln.split() else ""
        if not unit.startswith(UNIT_PREFIX) or unit in found:
            continue
        show = _run(["systemctl", "--user", "show", unit, "-p", "WorkingDirectory", "-p", "FragmentPath"])
        if any(_inside(v, forms) for v in _unit_values(show.stdout)):
            found[unit] = None
    return found


def jobs_under(roots, home: Path | None = None) -> dict[str, Path | None]:
    """{label or unit: its file in the account's real folder, or None when only loaded} of every services job
    that belongs to one of the folders."""
    forms = _forms(roots)
    if not forms:
        return {}
    home = home or real_home()
    if _os() == "darwin":
        return _mac_jobs(forms, home)
    if _os().startswith("linux"):
        return _linux_jobs(forms, home)
    return {}


NOT_LOADED = (3, 113)  # launchctl: "No such process" / "Could not find service"


def sweep(roots, home: Path | None = None) -> list[str]:
    """Boot out / stop every services job of the folders, delete its file by exact path; returns the names.
    A job that would not stop keeps its file, so the next sweep still finds it."""
    found = jobs_under(roots, home)
    for name, path in sorted(found.items()):
        if _os() == "darwin":
            cp = _run(["launchctl", "bootout", f"gui/{_uid()}/{name}"])
            stopped = cp.returncode in (0, *NOT_LOADED)
        else:
            cp = _run(["systemctl", "--user", "stop", name])
            _run(["systemctl", "--user", "disable", name])
            stopped = cp.returncode in (0, 5)  # 5: unit not loaded
        if path is not None and stopped:
            path.unlink(missing_ok=True)
    if found and _os().startswith("linux"):
        _run(["systemctl", "--user", "daemon-reload"])
    return sorted(found)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: svc_guard.py <test home or folder> ...")
    gone = sweep(sys.argv[1:])
    print("\n".join(gone) if gone else "no services job of these folders")

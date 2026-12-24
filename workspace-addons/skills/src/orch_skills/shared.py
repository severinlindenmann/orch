"""Skills your admin shares over the relay: remove one from this workspace, get it back, and see when the admin
has a newer version (ORCH-842).

Remove puts the name on the core's list `.orch/skills-removed.json` (orch.skills-removed/1, read by
`orch relay refresh`, which then does not bring it back) with the admin's version at that moment, and deletes the
workspace's copy (the admin keeps the original). Get it back takes the name off the list; the skill returns with
the next relay update, which orch starts at once when the relay is reachable.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
from pathlib import Path

from . import switches
from .switches import Refused

SCHEMA = "orch.skills-removed/1"
SHARED = Path(".orch") / "secrets" / "shared.json"
INBOX = Path(".orch") / "inbox"
MARK = ".orch-shared"


def _shared_doc(root: Path) -> dict:
    try:
        p = Path(root) / SHARED
        if switches._is_link(p) or not p.is_file() or p.stat().st_size > switches.MAX_BYTES:
            return {}
        doc = json.loads(p.read_text(encoding="utf-8-sig"))  # a byte order mark (Notepad) is skipped
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def offered(root: Path) -> dict[str, int]:
    """{name: version} the admin offers this workspace (from the last relay update)."""
    got = _shared_doc(root).get("offered")
    if not isinstance(got, dict):
        return {}
    return {k: v for k, v in got.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)}


def newer_waiting(root: Path) -> bool:
    """The admin sent a "new settings are waiting" notice newer than the last relay update here."""
    have = _shared_doc(root).get("version")
    have = have if isinstance(have, int) else -1
    try:
        files = sorted((Path(root) / INBOX).glob("m_*.json"))[-500:]
    except OSError:
        return False
    for f in files:
        with contextlib.suppress(OSError, ValueError):
            if f.stat().st_size > 64 * 1024:
                continue
            m = json.loads(f.read_text(encoding="utf-8"))
            v = (m.get("body") or {}).get("version") if isinstance(m, dict) else None
            if m.get("type") == "refresh-hint" and isinstance(v, int) and v > have:
                return True
    return False


def removed(root: Path) -> dict[str, int]:
    from orch import skills

    return skills.removed_shared(root)


def _save(root: Path, names: dict[str, int]) -> None:
    from orch import skills

    switches._write(root, skills.REMOVED_FILE, {"schema": SCHEMA, "skills": dict(sorted(names.items()))})


def _again(func, path, _exc) -> None:  # a read-only file (Windows, OneDrive): make it writable, try once more
    """shutil.rmtree's error handler. `func` is whatever failed, and not all of them take a path alone (os.open on a
    folder that cannot be read), so it is never called again: the try is chosen by what `path` is (ORCH-5495)."""
    with contextlib.suppress(OSError):
        mode = os.lstat(path).st_mode
        os.chmod(path, mode | (stat.S_IRWXU if stat.S_ISDIR(mode) else stat.S_IWRITE))  # add the bits, keep the rest
        if not stat.S_ISDIR(mode):
            os.unlink(path)
        elif os.lstat(path).st_mode != mode:  # now it can be read: once per folder, the bits are set after that
            shutil.rmtree(path, onerror=_again)
        else:
            os.rmdir(path)


def _delete(folder: Path) -> bool:
    """Delete a shared skill's folder, its mark last: a delete that stops halfway leaves the mark, so the next
    remove still knows the folder is the admin's and finishes it. True when the folder is gone."""
    if switches._is_link(folder):
        with contextlib.suppress(OSError):
            folder.unlink()
        return not os.path.lexists(folder)
    with contextlib.suppress(OSError):
        for entry in list(folder.iterdir()):
            if entry.name == MARK:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, onerror=_again)
            else:
                with contextlib.suppress(OSError):
                    entry.unlink()
                if os.path.lexists(entry):
                    _again(os.unlink, entry, None)
    with contextlib.suppress(OSError):
        if [e.name for e in folder.iterdir()] == [MARK]:
            mark = folder / MARK
            with contextlib.suppress(OSError):
                mark.unlink()
            if os.path.lexists(mark):
                _again(os.unlink, mark, None)
        folder.rmdir()
    return not os.path.lexists(folder)


def unfinished(folder: Path) -> bool:
    """A removed skill whose folder is still here: its mark is left, or only an empty folder."""
    try:
        return (folder / MARK).is_file() or (folder.is_dir() and not any(folder.iterdir()))
    except OSError:
        return False


def remove(root: Path, name: str) -> bool:
    """Take a shared skill out of this workspace for good (until Get it back). True when it changed.
    A remove whose delete stopped halfway (a file in use or read-only) keeps the name on the list and is finished
    by the next remove."""
    from orch import skills

    folder = switches.safe_path(root, Path(".agents") / "skills" / name)
    with switches._locked(root):
        names = removed(root)
        if name in names:
            if not unfinished(folder):
                return False
        elif not (folder / MARK).is_file():
            raise Refused(f"{name} is not a skill your admin shares here. Nothing was changed.")
        else:
            names[name] = offered(root).get(name, 0)
            _save(root, names)  # the list first: a refresh that runs now already skips it
        gone = _delete(folder)
    with contextlib.suppress(Refused, OSError):  # the helpers stop seeing it even when some files stay
        skills.unlink_skill(root, name)
    skills.apply_agent_files(root)
    if not gone:
        raise Refused(
            f"{name} is removed, but some of its files could not be deleted (a program may be using them, "
            f"or they are read-only). Close the program that uses them, then remove {name} again."
        )
    return True


def restore(root: Path, name: str) -> str:
    """Take the name off the list and start a relay update. Returns one plain line of what happened."""
    with switches._locked(root):
        names = removed(root)
        if name not in names:
            return f"{name} was not removed here. Nothing changed."
        del names[name]
        _save(root, names)
    try:
        from orch import relay

        relay.refresh(root)
    except Exception:  # noqa: BLE001  no relay here or not reachable: the next update brings it
        return f"{name} comes back with the next update from your admin."
    if (Path(root) / ".agents" / "skills" / name / MARK).is_file():
        return f"{name} is back in this workspace."
    return f"{name} is no longer shared with this workspace, so it did not come back."

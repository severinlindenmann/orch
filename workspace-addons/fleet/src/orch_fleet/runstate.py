"""The fleet's own files on the server: root-only state, a lock against two runs, the step journal, the result marker.

Folder: /var/lib/orch-fleet (ORCH_FLEET_STATE_DIR in tests). 0700, files 0600, owned by the user who runs fleet.
The state is a cache of names to server ids and salted fingerprints, never a secret value: the servers' admin
lists and the workspaces themselves stay the truth.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import stat
import tempfile
import time
from pathlib import Path

from .fleetfile import Refused

DEFAULT_DIR = "/var/lib/orch-fleet"
STATE_VERSION = 1


def state_dir() -> Path:
    return Path(os.environ.get("ORCH_FLEET_STATE_DIR") or DEFAULT_DIR)


def _check_private(p: Path, want_dir: bool) -> None:
    st = p.lstat()
    if stat.S_ISLNK(st.st_mode):
        raise Refused(f"{p} is a link. Remove it; the fleet keeps its own files there.")
    if want_dir != stat.S_ISDIR(st.st_mode):
        raise Refused(f"{p} is not a {'folder' if want_dir else 'file'}. Move it away and run again.")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise Refused(f"{p} belongs to another user. Only the user who runs fleet (root) may own it.")
    if st.st_mode & 0o077:
        raise Refused(f"{p} can be read by other users. Run: chmod go-rwx {p}")


def ensure_dir(d: Path | None = None) -> Path:
    d = d or state_dir()
    if not os.path.lexists(d):  # a link (also a broken one) is never followed: _check_private refuses it
        d.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        d.mkdir(mode=0o700)
        os.chmod(d, 0o700)
    _check_private(d, True)
    return d


def _write_private(p: Path, text: str) -> None:
    fd, name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)  # new file, 0600, O_EXCL
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        with contextlib.suppress(FileNotFoundError):
            tmp.unlink()


# --- state -----------------------------------------------------------------------------------------------------------


def empty_state() -> dict:
    return {"version": STATE_VERSION, "install": None, "objects": {}}


def read_state(d: Path | None = None) -> dict:
    """The saved state; an empty one when there is none yet (first run). Never creates anything."""
    d = d or state_dir()
    p = d / "state.json"
    if not d.exists() or not p.exists():
        return empty_state()
    _check_private(d, True)
    _check_private(p, False)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(
            f"{p} cannot be read. Move it away: the next run builds it again from the servers."
        ) from None
    if not isinstance(data, dict) or not isinstance(data.get("objects"), dict):
        raise Refused(f"{p} is not a fleet state file. Move it away: the next run builds it again.")
    if data.get("version", 0) > STATE_VERSION:
        raise Refused(f"{p} was written by a newer orch. Update orch on this server, then run again.")
    return data


def write_state(data: dict, d: Path | None = None) -> None:
    d = ensure_dir(d)
    _write_private(d / "state.json", json.dumps(data, indent=1, sort_keys=True) + "\n")


def fingerprint(value: str | bytes, d: Path | None = None) -> str:
    """A salted fingerprint of a secret value: shows that a key changed without keeping the key."""
    d = ensure_dir(d)
    salt_file = d / "salt"
    if not os.path.lexists(salt_file):
        _write_private(salt_file, secrets.token_hex(32) + "\n")
    _check_private(salt_file, False)
    salt = salt_file.read_text(encoding="utf-8").strip().encode()
    raw = value.encode() if isinstance(value, str) else value
    return "fp1:" + hashlib.sha256(salt + b"\0" + raw).hexdigest()[:32]


# --- lock ------------------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def lock(d: Path | None = None):
    """One fleet run at a time on this server; a second one is refused at once (never waits)."""
    import fcntl

    d = ensure_dir(d)
    p = d / "lock"
    fd = os.open(p, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            other = os.pread(fd, 32, 0).decode(errors="replace").strip() or "?"
            raise Refused(f"Another fleet run is working on this server (process {other}). "
                          "Wait for it to end, then run again.") from None  # fmt: skip
        os.ftruncate(fd, 0)
        os.pwrite(fd, str(os.getpid()).encode(), 0)
        yield
    finally:
        os.close(fd)


# --- journal and result ----------------------------------------------------------------------------------------------


class Journal:
    """One line per step in journal.jsonl; result.json says how the last run ended (cloud-init reads it)."""

    def __init__(self, run_id: str | None = None, d: Path | None = None):
        self.dir = ensure_dir(d)
        self.run_id = run_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(3)
        self.steps: list[dict] = []
        self.path = self.dir / "journal.jsonl"

    def step(self, what: str, outcome: str, line: str = "") -> dict:
        if outcome not in ("ok", "changed", "would change", "failed", "skipped"):
            raise ValueError(outcome)
        rec = {"run": self.run_id, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "step": what,
               "outcome": outcome, "line": line}  # fmt: skip
        self.steps.append(rec)
        if os.path.lexists(self.path):
            _check_private(self.path, False)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        return rec

    def finish(self, again: str) -> dict:
        failed = [s for s in self.steps if s["outcome"] == "failed"]
        result = {
            "run": self.run_id,
            "ok": not failed,
            "failed": [s["step"] for s in failed],
            "again": again if failed else "",
            "steps": len(self.steps),
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_private(self.dir / "result.json", json.dumps(result, indent=1, sort_keys=True) + "\n")
        return result

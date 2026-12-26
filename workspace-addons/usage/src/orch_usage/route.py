"""How a helper start gets a subscription with room (ORCH-4396), `[usage] route` in .orch/config.toml:

- `start`: only that helper runs on the account (the account switcher's per-start run, the core's
  account_runner); the computer's login stays, so every running session keeps its account. Usage never switches.
- `switch`: the computer's login is switched before the start (and by the Usage loop), as before this setting:
  every running session moves with it.

Exclusive: one or the other. A workspace that used Usage before this setting keeps `switch`, written as the
setting the first time this version looks; a new one gets `start`, also on a computer whose accounts Usage
already knows (computer.used_before: the workspace's own traces count, never the computer's shared files).
`start` is used only while the switcher can run one helper alone (probe(): its per-start run with the
require-session option); otherwise starts go on as with `switch`.

Starts in flight: the switcher's numbers lag behind the helpers just sent to an account, so each start Usage
sent to a subscription after the switcher last read it counts as START_PCT more use there (inflight()), under
one lock around the choice, so starts at the same moment do not all crowd onto the one account that was under
its stop.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import computer, store, switching
from .readers import cswap

ROUTES = ("start", "switch")
# The starts sent to each subscription lately (computer's Usage folder). Its own file: starts.json is the picker's
# (picker.py, a dict of starts with the money they hold); kept in one file, each start here replaced that one.
STARTS = "inflight.json"
INFLIGHT_MINUTES = 30  # a start older than this has shown in the switcher's numbers (or never will)
START_PCT = 1.0  # what one start in flight counts for in the account's windows, until the switcher reads it
PROBE_HOURS = 24  # how long a probe's yes is kept for the same switcher program
PROBE_NO_HOURS = 1  # a no is asked again sooner (an update or a slow moment)
PROBE_SECONDS = 3.0
PROBE_FILE = "route-probe.json"
_OPTIONS = ("--require-session", "--share-history")  # what the core's per-start run uses


def setting(root: Path) -> str | None:
    """The written setting, or None when none is written yet."""
    try:
        import tomllib

        t = tomllib.loads((root / ".orch" / "config.toml").read_text(encoding="utf-8-sig")).get("usage", {})
    except (OSError, ValueError, ImportError):
        return None
    v = t.get("route") if isinstance(t, dict) else None
    return v if v in ROUTES else None


def shown(root: Path) -> str:
    """The setting for a look only (the page's choice, ORCH-5019): what ensure() would answer, never written."""
    return setting(root) or ("switch" if computer.used_before(root) else "start")


def ensure(root: Path) -> str:
    """The setting, written once when missing: `switch` for a workspace that used Usage before, else `start`."""
    cur = setting(root)
    if cur is not None:
        return cur
    value = shown(root)
    from orch import config
    from orch.errors import Refused

    with contextlib.suppress(OSError, ValueError, Refused):  # cannot write: the same answer next time
        config.set_key(root, "usage", "route", value)
    return value


def set_route(root: Path, value: str) -> None:
    from orch import config

    if value not in ROUTES:
        raise store.Refused("Say start or switch.")
    config.set_key(root, "usage", "route", value)


def _probe_path(root: Path) -> Path:
    return computer.local_dir(root) / PROBE_FILE


def probe(root: Path, at: datetime | None = None, run=subprocess.run, seconds: float = PROBE_SECONDS) -> bool:
    """The switcher can run one helper alone here: its per-start run knows the require-session option. Kept a
    day for the same program (its path and change time), so a start does not ask every time. `seconds`: what
    the caller has left for asking; without any, only a kept answer counts."""
    if os.name == "nt":
        return False  # the per-start run cannot share the conversations there
    cmd = cswap.command()
    if not cmd:
        return False
    at = at or datetime.now(UTC)
    try:
        stamp = f"{cmd}:{os.stat(cmd).st_mtime_ns}"
    except OSError:
        return False
    p = _probe_path(root)
    kept = switching._read(p)
    if kept.get("program") == stamp and isinstance(kept.get("at"), str):
        try:
            keep = PROBE_HOURS if kept.get("ok") is True else PROBE_NO_HOURS
            if at - store.to_time(kept["at"]) < timedelta(hours=keep):
                return kept.get("ok") is True
        except ValueError:
            pass
    if seconds <= 0:
        return False
    try:
        out = run(
            [cmd, "run", "--help"],
            capture_output=True,
            text=True,
            timeout=min(PROBE_SECONDS, seconds),
            check=False,
            stdin=subprocess.DEVNULL,
        )
        ok = out.returncode == 0 and all(o in (out.stdout or "") for o in _OPTIONS)
    except (OSError, subprocess.SubprocessError):
        return False  # not kept: the next start asks again
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        switching._write(p, {"program": stamp, "at": switching._iso(at), "ok": ok})
    except OSError:
        pass
    return ok


def per_start(root: Path, at: datetime | None = None, seconds: float = PROBE_SECONDS) -> bool:
    """Helper starts go to a subscription with room one by one, never switching the computer."""
    return ensure(root) == "start" and probe(root, at, seconds=seconds)


def in_use(root: Path, at: datetime | None = None) -> bool:
    """per_start() for a look only (the page, a history line): never writes the setting."""
    return setting(root) == "start" and probe(root, at)


# ---------------------------------------------------------------- starts in flight


def _starts_path(root: Path) -> Path:
    return store.ensure(root) / STARTS


def lock(root: Path):
    """One choice at a time on this computer (a start does not wait long: 2 s, then it goes without)."""
    d = store.ensure(root)
    d.mkdir(parents=True, exist_ok=True)
    return computer.held(d / ".route.lock", wait=2.0)


def recent(root: Path, at: datetime) -> list[dict]:
    rows = switching._read(_starts_path(root)).get("starts")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("key"), str) or not store.is_time(r.get("at")):
            continue
        if at - store.to_time(r["at"]) < timedelta(minutes=INFLIGHT_MINUTES):
            out.append({"key": r["key"], "at": r["at"]})
    return out


def last_starts(root: Path) -> dict[str, str]:
    """Subscription key -> when a helper was last sent there, however long ago (ORCH-5933: they take turns)."""
    last = switching._read(_starts_path(root)).get("last")
    return {k: v for k, v in last.items() if store.is_time(v)} if isinstance(last, dict) else {}


def note_start(root: Path, key: str, at: datetime) -> None:
    rows = recent(root, at)[-200:]
    rows.append({"key": key, "at": switching._iso(at)})
    last = {**last_starts(root), key: switching._iso(at)}
    switching._write(_starts_path(root), {"starts": rows, "last": last})


def inflight(found, starts: list[dict]):
    """`found` (SubscriptionUse) with START_PCT more use per start sent to it after the switcher read it."""
    try:
        since = datetime.fromisoformat(found.fetched_at).astimezone(UTC) if found.fetched_at else None
    except (TypeError, ValueError):
        since = None
    n = sum(1 for r in starts if r["key"] == found.key and (since is None or store.to_time(r["at"]) > since))
    if not n:
        return found
    bump = n * START_PCT

    def up(ws: dict) -> dict:
        return {
            k: (replace(w, pct=min(100.0, w.pct + bump)) if w.pct is not None else w) for k, w in ws.items()
        }

    return replace(found, windows=up(found.windows), models=up(found.models))

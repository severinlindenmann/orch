"""One machine-wide way to ask GitHub about updates (ORCH-3044).

Every workspace on a computer runs its own dashboard, and each asked GitHub for the newest orch on its own
(three API calls every 10 minutes, kept only in its own memory). Four to six workspaces used up GitHub's 60
calls an hour per address without a sign-in: "Could not check for a newer version" on Settings, "GitHub is
busy" in the orch Companion. Now every process of this install shares one small file in the orch home
(`update-looks.json`):

- `held()`: GitHub answered with its limit (403 or 429 and no calls left). Nobody on this computer asks the
  GitHub API again before the time GitHub gave (its reset time; one hour when it gave none).
- `fixed_get` / `fixed_put`: answers that never change (a commit's history, the changes between two
  commits), kept by commit, so a look that finds nothing new costs one call.
- `shared_get` / `shared_put`: the last update answer for every workspace and command, with when it was
  asked; updateinfo decides how old it may be (a release install once a day).

Best effort: a broken or missing file is an empty one; nothing here raises but `Held` and what urlopen raises.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import time
from pathlib import Path

FILE = "update-looks.json"
LOCK = "update-looks.lock"  # held only while the file is read and written
LOOK_LOCK = "update-looks.look.lock"  # held while one process asks GitHub for the others
FIXED_MAX = 30  # answers kept by commit; the oldest goes first
HOLD_DEFAULT = 3600  # GitHub gave its limit answer but no reset time
HOLD_MAX = 24 * 3600  # never hold longer than a day, whatever the answer said
API_HOST = "https://api.github.com/"


class Held(Exception):
    """GitHub asked this computer to wait (its limit): no call is made before `until` (Unix seconds)."""

    def __init__(self, until: float):
        super().__init__(f"GitHub asked to wait until {int(until)}")
        self.until = until


def _home() -> Path:
    from orch import addons

    return addons.home()


def _read() -> dict:
    try:
        d = json.loads((_home() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(d: dict) -> None:
    p = _home() / FILE
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        with contextlib.suppress(OSError, UnboundLocalError):
            tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def looking(wait: float = 20.0):
    """One process at a time asks GitHub (the others wait for its answer). Yields False when the lock could
    not be had in `wait` seconds; the caller then goes on without it."""
    from orch import procs

    with procs.file_lock(_home() / LOOK_LOCK, wait=wait) as got:
        yield got


def _change(fn) -> None:
    """Read, change and write the file under its own short lock (an answer must not undo another's)."""
    from orch import procs

    with procs.file_lock(_home() / LOCK, wait=5.0) as got:
        if not got:  # another process holds it too long: skip, never overwrite its answer
            return
        d = _read()
        fn(d)
        _write(d)


# ---- GitHub's limit


def held(now: float | None = None) -> float | None:
    """The time until which nobody here asks the GitHub API (GitHub's limit answer), else None."""
    now = time.time() if now is None else now
    until = _read().get("hold_until")
    if isinstance(until, (int, float)) and not isinstance(until, bool) and now < until:
        return float(min(until, now + HOLD_MAX))
    return None


def hold_for(code: int, headers, now: float | None = None) -> float | None:
    """From a refused answer: until when to wait, or None when it is not GitHub's limit answer (a 403 for a
    private repository is no reason to stop asking)."""
    now = time.time() if now is None else now

    def num(name):
        try:
            v = headers.get(name) if headers is not None else None
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    after, remaining, reset = num("Retry-After"), num("X-RateLimit-Remaining"), num("X-RateLimit-Reset")
    if code not in (403, 429) or (code == 403 and remaining != 0 and after is None):
        return None
    if after is not None and after >= 0:
        until = now + after
    elif reset is not None and reset > now:
        until = reset
    else:
        until = now + HOLD_DEFAULT
    return min(until + 5, now + HOLD_MAX)  # a few seconds past the reset: GitHub's clock is not ours


def note_refused(code: int, headers) -> None:
    until = hold_for(code, headers)
    if until is not None:
        _change(lambda d: d.update(hold_until=until))


def open_api(
    url: str, accept: str = "application/vnd.github+json", timeout: float = 6, limit: int = 0
) -> bytes:
    """GET a GitHub API address and return its body (at most `limit` bytes when given). Raises Held while
    GitHub's limit holds, and notes a new limit answer for every process of this computer."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    if not url.startswith(API_HOST):
        raise ValueError("not a GitHub API address")
    until = held()
    if until is not None:
        raise Held(until)
    try:
        with urlopen(Request(url, headers={"Accept": accept}), timeout=timeout) as r:  # noqa: S310 - fixed https host
            return r.read(limit) if limit else r.read()
    except HTTPError as e:
        note_refused(e.code, e.headers)
        raise


def api_json(url: str, timeout: float = 6):
    return json.loads(open_api(url, timeout=timeout))


# ---- answers that never change, kept by commit


def fixed_get(key: str):
    got = (_read().get("fixed") or {}).get(key)
    return got.get("v") if isinstance(got, dict) else None


def fixed_put(key: str, value) -> None:
    def put(d):
        fixed = d.get("fixed") if isinstance(d.get("fixed"), dict) else {}
        fixed[key] = {"v": value, "at": time.time()}
        if len(fixed) > FIXED_MAX:
            keep = sorted(fixed.items(), key=lambda kv: (kv[1] or {}).get("at") or 0)[-FIXED_MAX:]
            fixed = dict(keep)
        d["fixed"] = fixed

    _change(put)


# ---- shared answers (the update answer, the Companion release)


def shared_get(name: str, key) -> dict | None:
    """{"at", "value", "good", "tried_at"?} of the last answer under `name` asked for `key`, else None. `at`
    is when `value` was asked; `tried_at` when a later look failed (the value is then the last good one)."""
    got = (_read().get("shared") or {}).get(name)
    if isinstance(got, dict) and got.get("key") == key and isinstance(got.get("at"), (int, float)):
        return got
    return None


def shared_put(name: str, key, value, at: float | None = None, good: bool = True) -> None:
    """Keep an answer for every process. A failed look (`good` False) keeps the last good value with its
    time and only notes when it tried (`tried_at`), so a busy GitHub never wipes a known newest version."""
    at = time.time() if at is None else at

    def put(d):
        shared = d.get("shared") if isinstance(d.get("shared"), dict) else {}
        old = shared.get(name) if isinstance(shared.get(name), dict) else {}
        if not good and old.get("key") == key and old.get("good"):
            shared[name] = {**old, "tried_at": at}
        else:
            shared[name] = {"key": key, "at": at, "value": value, "good": good}
        d["shared"] = shared

    _change(put)


def age(got: dict, now: float | None = None) -> float:
    """Seconds since the last look of a shared answer, good or failed. A look in the future (the clock went
    back) counts as old, so it never holds back a look until the clock catches up."""
    now = time.time() if now is None else now
    last = max(float(got.get("at") or 0), float(got.get("tried_at") or 0))
    return float("inf") if last > now + 60 else now - last


def failed(got: dict) -> bool:
    """The last look of this answer did not get a good one (the value may be an older good answer)."""
    return not got.get("good") or bool(got.get("tried_at"))


def forget(name: str | None = None) -> None:
    """Drop the shared answers (all, or one): the next look asks again. Fixed answers and a hold stay."""
    _change(lambda d: d.get("shared", {}).pop(name, None) if name else d.pop("shared", None))

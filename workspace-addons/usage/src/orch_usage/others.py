"""Other subscriptions, shown only (ORCH-4398): Codex on a ChatGPT plan and GitHub Copilot, with their use.

They are a person's own option: each one is off until the person turns it on (`orch usage show codex on`, or the
Usage page); settings.json keeps `"show": {"codex": true}`. They are never Usage accounts: they are not in
accounts.json, `cli.gather()` (and so every before-start answer) never reads them, and nothing routes a helper
start to them. A reader that fails says so on its row ("not-readable"), never more: it cannot block a start.

    names()                      -> the readers, in the page's order
    shown(root)                  -> {"codex": bool, "copilot": bool}
    set_shown(root, name, on, who) -> True when it changed (one history line)
    read_all(root)               -> [row]   one row per reader that is turned on

A row: {"id", "label", "provider", "status" ("ok" | "not-readable" | "missing"), "note", "fetched_at",
"use": {"5h" | "week" | "month": {"pct", "resets_at"}}}. Only labels, numbers and times: never a login or token.
Answers are kept a short while in `others.json` (Copilot's is asked of GitHub at most every COPILOT_SECONDS).
"""

from __future__ import annotations

import time
from pathlib import Path

from . import store

READERS = {
    "codex": {"label": "Codex (ChatGPT plan)", "provider": "openai", "seconds": 60},
    "copilot": {"label": "GitHub Copilot", "provider": "github", "seconds": 300},
}
MISSING = {
    "codex": "Codex is not set up on this computer.",
    "copilot": "GitHub's command line tool is not installed on this computer.",
}
FAILED = "Usage could not read it this time. It tries again in a few minutes."


def names() -> tuple[str, ...]:
    return tuple(READERS)


def _settings(root: Path) -> Path:
    from . import switching

    return switching.settings_path(root)


def _cache(root: Path) -> Path:
    return store.ensure(root) / "others.json"


def _read(p: Path) -> dict:
    from . import switching

    return switching._read(p)


def _write(p: Path, data: dict) -> None:
    from . import switching

    switching._write(p, data)


def shown(root: Path) -> dict[str, bool]:
    s = _read(_settings(root)).get("show")
    s = s if isinstance(s, dict) else {}
    return {n: s.get(n) is True for n in READERS}


def set_shown(root: Path, name: str, on: bool, who: str) -> bool:
    if name not in READERS:
        raise store.Refused(
            f'"{name}" is not a subscription Usage can show. Use one of: {", ".join(READERS)}.'
        )
    with store._lock(root):
        cur = shown(root)[name]
        if cur == on:
            return False
        s = _read(_settings(root))
        show = s.get("show") if isinstance(s.get("show"), dict) else {}
        show[name] = on
        s["show"] = show
        _write(_settings(root), s)
        row = {
            "what": "shown on the Usage page" if on else "no longer shown",
            "account": None,
            "label": READERS[name]["label"],
            "before": cur,
            "after": on,
        }
        store._append_history(root, [{"at": store.now(), "who": who, **row}])
    return True


def _reader(name: str):
    from .readers import codex, copilot

    return {"codex": codex, "copilot": copilot}[name]


def _row(name: str, use) -> dict:
    base = {"id": name, "label": READERS[name]["label"], "provider": READERS[name]["provider"]}
    if use is None:
        return {**base, "status": "missing", "note": MISSING[name], "fetched_at": None, "use": {}}
    return {
        **base,
        "label": use.label or base["label"],
        "status": use.status if use.status in ("ok", "not-readable") else "not-readable",
        "note": use.note,
        "fetched_at": use.fetched_at,
        "use": {k: {"pct": w.pct, "resets_at": w.resets_at} for k, w in use.windows.items()},
    }


def read_one(name: str) -> dict:
    """Ask one reader now; any failure becomes a not-readable row (never an exception)."""
    try:
        return _row(name, _reader(name).read())
    except Exception:  # noqa: BLE001 - a reader error never reaches a start or the page as an error
        return {**_row(name, None), "status": "not-readable", "note": FAILED}


def read_all(root: Path, fresh: bool = False) -> list[dict]:
    """Never raises: a broken settings or cache file shows nothing rather than breaking the page or the list."""
    try:
        return _read_all(root, fresh)
    except Exception:  # noqa: BLE001
        return []


def _read_all(root: Path, fresh: bool) -> list[dict]:
    on = shown(root)
    want = [n for n in READERS if on[n]]
    if not want:
        return []
    try:
        cache = _read(_cache(root))
    except Exception:  # noqa: BLE001
        cache = {}
    now, out, changed = time.time(), [], False
    for n in want:
        hit = cache.get(n) if isinstance(cache.get(n), dict) else None
        at = hit.get("at") if hit and isinstance(hit.get("row"), dict) else None
        age = now - at if isinstance(at, (int, float)) and not isinstance(at, bool) else -1
        if not fresh and 0 <= age < READERS[n]["seconds"]:
            out.append(hit["row"])
            continue
        row = read_one(n)
        cache[n] = {"at": now, "row": row}
        changed = True
        out.append(row)
    if changed:
        try:
            _write(_cache(root), cache)
        except OSError:
            pass
    return out

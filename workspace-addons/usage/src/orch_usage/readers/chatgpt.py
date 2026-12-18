"""Subscription use reader for a ChatGPT plan (ORCH-4398). Read only, no network, no login.

The helper tool of provider openai (its name, label and home folder come from its adapter: agents.json
`session.chat_files`) writes its own rate limits into its session logs (`<home>/sessions/YYYY/MM/DD/rollout-*.jsonl`):
every `token_count` event carries `rate_limits` with a `primary` and a `secondary` window (`used_percent`,
`window_minutes`, `resets_at` in epoch seconds, or `resets_in_seconds` in older versions) and the `plan_type`.
This reader takes the newest such event. It never opens the tool's sign-in file and never calls ChatGPT: the numbers
are as fresh as the tool's last session on this computer (`fetched_at` says when).

`read()` answers None when the tool is not set up here (no sessions folder), else one SubscriptionUse: status "ok"
with its windows, or "not-readable" with a plain note (never an exception: a reader error never blocks a start).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

from . import SubscriptionUse, Window

ENV = (
    "ORCH_USAGE_CHATGPT_HOME"  # where the tool keeps its files (tests, unusual installs); else its adapter's
)


_NONE = {"name": "chatgpt", "label": "ChatGPT", "dir_env": None, "home": ".chatgpt"}


@cache
def tool() -> dict | None:
    """The helper tool on a ChatGPT plan, from the adapters: {"name", "label", "dir_env", "home"}; None when the
    core is not importable here or no adapter of provider openai keeps session files."""
    try:
        from orch import agentsdata  # the core, imported when used (Usage starts fast)

        adapters = agentsdata.load()["adapters"]
    except Exception:  # noqa: BLE001 - no reader rather than a broken Usage
        return None
    for name, a in adapters.items():
        files = ((a.get("session") or {}).get("chat_files")) or {}
        if a.get("provider") == "openai" and files.get("home"):
            label = a.get("label") or name
            return {"name": name, "label": label, "dir_env": files.get("dir_env"), "home": files["home"]}
    return None


def _t() -> dict:
    return tool() or _NONE


FILES = 30  # the newest session logs looked at
TAIL = 512 * 1024  # bytes read from the end of each log (the newest events are at the end)
_WINDOWS = {300: "5h", 10080: "week"}
PLANS = {
    "free": "Free",
    "go": "Go",
    "plus": "Plus",
    "pro": "Pro",
    "prolite": "Pro Lite",
    "team": "Team",
    "business": "Business",
    "enterprise": "Enterprise",
    "edu": "Edu",
}


def not_read() -> str:
    t = _t()["label"]
    return f"{t} has not shown its limits yet. Start {t} once on this computer, then look again."


def home() -> Path:
    t = _t()
    explicit = os.environ.get(ENV) or (os.environ.get(t["dir_env"]) if t["dir_env"] else None)
    return Path(explicit) if explicit else Path.home() / t["home"]


def key_of(where: Path) -> str:
    """Stable per tool home on this computer (the logs do not name the account, and the sign-in file is never
    read)."""
    try:
        text = str(where.resolve())
    except OSError:
        text = str(where)
    return "x_" + hashlib.sha256((_t()["name"] + ":" + text).encode("utf-8")).hexdigest()[:16]


def label_of(plan) -> str:
    words = PLANS.get(str(plan or "").strip().lower())
    t = _t()["label"]
    return f"{t} (ChatGPT {words})" if words else f"{t} (ChatGPT plan)"


def _num(v) -> float | None:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    return float(v) if ok else None


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(text) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _window(w, at: datetime | None) -> tuple[str, Window] | None:
    """One of the tool's windows as Usage's ("5h", "week"); None for an empty or unknown one."""
    if not isinstance(w, dict):
        return None
    pct, minutes = _num(w.get("used_percent")), _num(w.get("window_minutes"))
    if pct is None or minutes is None:
        return None
    name = _WINDOWS.get(int(minutes))
    if name is None:
        return None
    resets = None
    at_epoch = _num(w.get("resets_at"))
    if at_epoch is not None and at_epoch > 0:
        resets = _iso(datetime.fromtimestamp(at_epoch, UTC))
    elif at is not None and _num(w.get("resets_in_seconds")) is not None:
        resets = _iso(at + timedelta(seconds=_num(w["resets_in_seconds"])))
    return name, Window(pct=max(0.0, min(pct, 100.0)), resets_at=resets)


def parse_event(line: str) -> tuple[dict[str, Window], str | None, str | None] | None:
    """One log line: (windows, plan, event time) when it is a token_count event with at least one window; None for
    any other or odd line (an older line is tried next)."""
    if '"rate_limits"' not in line:
        return None
    try:
        return _event(line)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _event(line: str):
    try:
        d = json.loads(line)
    except ValueError:
        return None
    payload = d.get("payload") if isinstance(d, dict) else None
    if not isinstance(payload, dict) or payload.get("type") != "token_count":
        return None
    rl = payload.get("rate_limits")
    if not isinstance(rl, dict) or rl.get("limit_id") not in (None, _t()["name"]):
        return None  # another limit (such as "premium") is not the plan's window
    at = _when(d.get("timestamp"))
    windows = dict(w for w in (_window(rl.get(k), at) for k in ("primary", "secondary")) if w)
    if not windows:
        return None
    return windows, rl.get("plan_type"), _iso(at) if at else None


def _logs(where: Path) -> list[Path]:
    """The newest session logs first (the folders are dated, the names start with the time)."""
    base = where / "sessions"
    try:
        found = sorted(base.glob("*/*/*/rollout-*.jsonl"), key=lambda p: p.relative_to(base).as_posix())
    except OSError:
        return []
    return found[::-1][:FILES]


def _newest(p: Path):
    try:
        with p.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL))
            body = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(body.splitlines()):
        got = parse_event(line)
        if got:
            return got
    return None


def _clock() -> datetime:
    return datetime.now(UTC)


STARTED_AGAIN = "Started again since it last ran on this computer."


def _current(windows: dict[str, Window], now: datetime) -> dict[str, Window]:
    """Drop a window whose reset is past: its percent is from before it started again."""
    out = {}
    for name, w in windows.items():
        t = _when(w.resets_at)
        if t is None or t > now:
            out[name] = w
    return out


def read(where: Path | None = None, now: datetime | None = None) -> SubscriptionUse | None:
    where = where or home()
    if not (where / "sessions").is_dir():
        return None
    base = SubscriptionUse(key=key_of(where), label=label_of(None), slot=0)
    for p in _logs(where):
        got = _newest(p)
        if got:
            windows, plan, at = got
            base.label, base.fetched_at = label_of(plan), at
            base.windows = _current(windows, now or _clock())
            if len(base.windows) < len(windows):
                base.note = STARTED_AGAIN
            return base
    base.status, base.note = "not-readable", not_read()
    return base

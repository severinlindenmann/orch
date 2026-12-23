"""MCP Apps (ORCH-4614): the small app pages connected MCP servers offer with a tool answer, and their
calls.

`keep` stores one app as one file, `.orch/local/mcp-apps/<id>.json` = {"html", "server", "tools", "ui"};
the id is the sha256 of the file itself. So the page, its server, the outside addresses it declared and
the tools it may call are one thing: changed on disk it is no longer found, and two servers that offer
the same page never share an entry (one could otherwise give the other's page its own addresses). Whoever
sees a tool answer writes it (orch's MCP door, ORCH-4670); a page that shows it reads it with `load` and
shows it locked in (the dashboard's mcpapps.py).

`call` is the only way an app reaches its server. It checks, in this order: the app is kept, its server
is still one helpers get here, the tool is one the server offers to apps, at most RATE calls a minute,
and the person's yes for a tool that is not marked read-only. Every call, also a refused one, is one line
in `.orch/local/mcp-calls.jsonl` (time, server, tool, outcome, sha256 of the arguments, and who said yes
when a yes was needed), never what was in it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

MIME = "text/html;profile=mcp-app"
MAX_PAGE = 512 * 1024  # bytes of one app page
MAX_FILE = 4 * MAX_PAGE  # the page as JSON text, with its server's facts
MAX_TOOLS = 100
MAX_ARGS = 64 * 1024  # characters of one call's arguments
MAX_ANSWER = 512 * 1024  # characters of one call's answer
RATE = 10  # calls a minute of one app
LOG_MAX = 1024 * 1024  # bytes; then the log starts over and the full one stays as mcp-calls.1.jsonl
APP_ID = re.compile(r"[0-9a-f]{64}")
TOOL = re.compile(r"[A-Za-z0-9_./-]{1,128}")

# How a call reaches the server: (root, server, "tools/call" | "resources/read", params) -> the MCP result.
# orch's MCP door sets it (ORCH-4618, ORCH-4670); without one every app call is refused, and logged.
Via = Callable[[Path, str, str, dict], dict]
VIA: Via | None = None

_LOCK = threading.Lock()
_RECENT: dict[tuple[str, str], list[float]] = {}


class Refused(ValueError):
    """An app call orch did not make; the text is for the app and the person."""


def _file(root: Path, app: str) -> Path:
    return Path(root) / ".orch" / "local" / "mcp-apps" / f"{app}.json"


def app_tools(tools) -> dict[str, dict]:
    """{name: {"title", "read_only"}} of the tools a server offers to apps, from its `tools/list` entries.

    `_meta.ui.visibility` says who may call a tool; without it both the helper and the app may."""
    out: dict[str, dict] = {}
    for t in tools if isinstance(tools, list) else []:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not TOOL.fullmatch(t["name"]):
            continue
        meta = t.get("_meta") if isinstance(t.get("_meta"), dict) else {}
        ui = meta.get("ui") if isinstance(meta.get("ui"), dict) else {}
        if "app" not in ui.get("visibility", ["model", "app"]):
            continue
        notes = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
        title = t.get("title") or notes.get("title") or t["name"]
        title = "".join(c for c in " ".join(str(title).split()) if c.isprintable())[:80]
        out[t["name"]] = {"title": title or t["name"], "read_only": notes.get("readOnlyHint") is True}
        if len(out) >= MAX_TOOLS:
            break
    return out


def keep(root: Path, server: str, html: str, ui: dict | None = None, tools: list | None = None) -> str:
    """Keep one app, return its id. `ui`: the page's `_meta.ui`, `tools`: the server's `tools/list`."""
    from orch import net

    if not isinstance(html, str) or len(html.encode()) > MAX_PAGE:
        raise ValueError("The app page is too large.")
    doc = {
        "html": html,
        "server": str(server),
        "tools": app_tools(tools),
        "ui": ui if isinstance(ui, dict) else {},
    }
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()
    if len(raw) > MAX_FILE:
        raise ValueError("The app page is too large.")
    app = hashlib.sha256(raw).hexdigest()
    p = _file(root, app)
    if not p.is_file() or load(root, app) is None:
        net.write_atomic(p, raw, private=True)
    return app


def load(root: Path, app) -> dict | None:
    """One kept app, or None: unknown, too large, or changed since it was kept."""
    if not isinstance(app, str) or not APP_ID.fullmatch(app):
        return None
    try:
        with _file(root, app).open("rb") as f:
            raw = f.read(MAX_FILE + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE or hashlib.sha256(raw).hexdigest() != app:
        return None
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):  # no json, or nested too deep to read
        return None
    # only what `keep` writes is an app: a file of another shape with a fitting name is none
    shape = {"html": str, "server": str, "tools": dict, "ui": dict}
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), t) for k, t in shape.items()):
        return None
    if not all(
        isinstance(t, dict) and isinstance(t.get("title"), str) and isinstance(t.get("read_only"), bool)
        for t in doc["tools"].values()
    ):
        return None
    return doc


# -------------------------------------------------------------------------------- an app's own calls


def _log(
    root: Path, server: str, tool: str, args: str, outcome: str, why: str = "", yes_by: str = ""
) -> None:
    """One line. A call that cannot be written down is not made (Refused)."""
    try:
        _write_line(root, server, tool, args, outcome, why, yes_by)
    except (OSError, ValueError):
        raise Refused("The call could not be written down, so it was not made.") from None


def _write_line(root: Path, server: str, tool: str, args: str, outcome: str, why: str, yes_by: str) -> None:
    p = Path(root) / ".orch" / "local" / "mcp-calls.jsonl"
    line = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "from": "app",
        "server": server,
        "tool": tool,
        "outcome": outcome,
        "arguments_sha256": hashlib.sha256(args.encode()).hexdigest(),
    }
    if why:
        line["why"] = why
    if yes_by:
        line["yes_by"] = yes_by
    with _LOCK:
        if not p.is_file():
            from orch import net

            net.write_atomic(p, b"", private=True)  # git is told to leave it alone before the first line
        elif p.stat().st_size > LOG_MAX:
            os.replace(p, p.with_name("mcp-calls.1.jsonl"))
            p.touch(mode=0o600)
        with p.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")


def _in_rate(root: Path, app: str, now: float) -> bool:
    with _LOCK:
        for k in [k for k, v in _RECENT.items() if not v or now - v[-1] > 60]:
            del _RECENT[k]
        seen = _RECENT.setdefault((str(root), app), [])
        seen[:] = [t for t in seen if now - t <= 60]
        if len(seen) >= RATE:
            return False
        seen.append(now)
        return True


def call(
    root: Path,
    app,
    method,
    name,
    args=None,
    *,
    yes: bool = False,
    by: str = "",
    via: Via | None = None,
    now=None,
) -> dict:
    """One call of an app to its own server: {"result": <MCP result>}, or {"ask": {"tool", "title"}} when the
    person must say yes first (then again with `yes`, and `by`: who said it, for the log). Raises Refused.
    `name`: the tool, or ui:// address."""
    from orch import mcplist

    via = via or VIA
    doc = load(root, app)
    if doc is None:
        raise Refused("This app is not kept here any more.")  # nothing to log it under: no server
    server = doc["server"]
    args = {} if args is None else args
    try:
        sent = json.dumps(args, ensure_ascii=False, sort_keys=True)
        sent.encode()
    except (TypeError, ValueError):
        sent = ""
    shown = "".join(c for c in name if c.isprintable())[:200] if isinstance(name, str) else ""

    def no(why: str) -> Refused:
        _log(root, server, shown, sent, "refused", why)
        return Refused(why)

    if method not in ("tools/call", "resources/read") or not isinstance(name, str):
        raise no("An app cannot ask for this.")
    if not isinstance(args, dict) or not sent or len(sent) > MAX_ARGS:
        raise no("What the app sent is not usable.")
    if server not in mcplist.handed(root):
        raise no("Its server is not connected here any more.")
    tool = doc["tools"].get(name) if method == "tools/call" else None
    if method == "tools/call" and tool is None:
        raise no("The server does not offer this tool to apps.")
    if method == "resources/read" and not (name.startswith("ui://") and shown == name):
        raise no("An app reads only its own server's app pages.")
    if via is None:
        raise no("Apps cannot call their server here yet.")
    if not _in_rate(root, app, time.monotonic() if now is None else now):
        raise no("Too many calls. Wait a minute.")
    if tool is not None and not tool["read_only"] and yes is not True:
        _log(root, server, shown, sent, "asked")
        return {"ask": {"tool": name, "title": tool["title"]}}
    said = by if tool is not None and not tool["read_only"] else ""  # only a call that needed a yes has one
    params = {"name": name, "arguments": args} if tool is not None else {"uri": name}
    # before the call: what ran is written down whatever comes after
    _log(root, server, shown, sent, "sent", yes_by=said)
    try:
        result = via(root, server, method, params)
        ok = isinstance(result, dict) and len(json.dumps(result)) <= MAX_ANSWER
    except Exception as e:  # noqa: BLE001 - whatever the server or the way there did: one logged line, a plain text
        with contextlib.suppress(Refused):
            _log(root, server, shown, sent, "failed", type(e).__name__, said)
        raise Refused("The server did not answer.") from None
    if not ok:
        with contextlib.suppress(Refused):
            _log(root, server, shown, sent, "failed", "answer not usable", said)
        raise Refused("The server's answer is not usable.")
    with contextlib.suppress(Refused):
        _log(root, server, shown, sent, "ok", yes_by=said)
    return {"result": result}

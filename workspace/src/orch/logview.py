"""A one-step run's log as a terminal shows it (report r-1128-1616-ws). Tools that stream their work as JSON
lines (the `stream-json` message format, the `exec --json` item format) write one machine line per event;
Focus showed those raw. readable() turns each into what a person reads in a terminal: the helper's words,
`● Tool(what)` for each tool it runs, `  ⎿ first line of the result`, and the end. Other lines stay as they
are (plain output, the generic tool). Pure: no files, no clock; the caller cleans and hides keys (runwatch).
"""

from __future__ import annotations

import json
import re

_EVENT_START = re.compile(r'^\{"(type|item|msg|id)"\s*:')
RESULT_CHARS = 160  # the first line of a tool result, cut
ARG_CHARS = 120  # what a tool was asked, cut
# events that carry nothing a person reads (start-up, usage, rate limits, turn markers)
_QUIET = {
    "system",
    "rate_limit_event",
    "stream_event",
    "thread.started",
    "turn.started",
    "turn.completed",
    "item.started",
    "item.updated",
}


def _cut(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _first_line(value: object) -> str:
    if isinstance(value, list):  # message-format tool results: [{"type": "text", "text": ...}, ...]
        value = " ".join(
            str(x.get("text") or "") for x in value if isinstance(x, dict) and x.get("type") == "text"
        )
    if not isinstance(value, str):
        return ""
    for line in value.splitlines():
        if line.strip():
            return _cut(line, RESULT_CHARS)
    return ""


def _tool_arg(name: str, args: object) -> str:
    if not isinstance(args, dict):
        return ""
    for key in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt", "skill"):
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            return _cut(v, ARG_CHARS)
    return ""


def _text_lines(text: object) -> list[str]:
    if not isinstance(text, str):
        return []
    return [ln.rstrip() for ln in text.strip("\n").splitlines()]


def _messages(ev: dict) -> list[str] | None:
    kind = ev.get("type")
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else None
    if kind == "assistant" and msg is not None:
        out: list[str] = []
        for part in msg.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                out += [""] + _text_lines(part.get("text"))
            elif part.get("type") == "tool_use":
                name = str(part.get("name") or "tool")
                arg = _tool_arg(name, part.get("input"))
                out.append(f"● {name}({arg})" if arg else f"● {name}")
        return out
    if kind == "user" and msg is not None:
        out = []
        for part in msg.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "tool_result":
                first = _first_line(part.get("content"))
                mark = "  ⎿ Error: " if part.get("is_error") else "  ⎿ "
                out.append(mark + (first or "(no output)"))
        return out
    if kind == "result":
        words = "Finished" if not ev.get("is_error") else "Stopped with an error"
        errs = ev.get("errors") if isinstance(ev.get("errors"), list) else []
        first = _first_line(ev.get("result")) or _first_line("\n".join(str(e) for e in errs if e))
        if not first and ev.get("is_error") and isinstance(ev.get("subtype"), str):
            first = ev["subtype"].replace("_", " ")
        return ["", f"● {words}" + (f": {first}" if first and ev.get("is_error") else "")]
    return None


def _items(ev: dict) -> list[str] | None:
    item = ev.get("item") if isinstance(ev.get("item"), dict) else None
    if ev.get("type") == "item.completed" and item is not None:
        kind = item.get("type") or item.get("item_type")
        if kind in ("agent_message", "assistant_message"):
            return [""] + _text_lines(item.get("text"))
        if kind == "reasoning":
            return []
        if kind == "command_execution":
            out = [f"● Shell({_cut(str(item.get('command') or ''), ARG_CHARS)})"]
            first = _first_line(item.get("aggregated_output"))
            out.append("  ⎿ " + (first or "(no output)"))
            return out
        if kind == "file_change":
            paths = [str(c.get("path")) for c in item.get("changes") or [] if isinstance(c, dict)]
            return [f"● Edit({_cut(', '.join(paths), ARG_CHARS)})"]
        if kind == "mcp_tool_call":
            return [f"● {item.get('server') or 'tool'}.{item.get('tool') or ''}"]
        return []
    if ev.get("type") in ("error", "turn.failed"):
        err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
        return [f"● Error: {_cut(str(err.get('message') or ev.get('message') or ''), RESULT_CHARS)}"]
    return None


def line(raw: str) -> list[str] | None:
    """The terminal lines of one log line, or None when it is not a JSON event this knows (kept as it is)."""
    s = raw.strip()
    if not s.startswith("{"):
        return None
    try:
        ev = json.loads(s)
    except ValueError:
        # an event still being written, or cut by the read: never shown as raw machine text
        return [] if _EVENT_START.match(s) else None
    if not isinstance(ev, dict) or not isinstance(ev.get("type"), str):
        return None
    if ev["type"] in _QUIET:
        return []
    got = _messages(ev)
    if got is None:
        got = _items(ev)
    return got


def readable(lines: list[str]) -> list[str]:
    """The log as terminal lines: known JSON events rendered, everything else unchanged."""
    out: list[str] = []
    for raw in lines:
        got = line(raw)
        out.extend([raw] if got is None else got)
    return out

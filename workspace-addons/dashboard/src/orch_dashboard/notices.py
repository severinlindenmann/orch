"""A helper's own subagents as one small card each in the Chat (ORCH-3564, FERN-50, the owner's pick: variant A).

The tool tells its session that a subagent it started in the background stopped by typing a notice as a "user"
line (e.g. a <task-notification> with task-id, tool-use-id, output-file, status, summary, note and result). The
Chat showed that raw text as a full-width "You" message. orch reads it into the same few fields for every engine
(name, engine, state, times, a short teaser, the report) and the page draws one card per task: the running card
of a launch turns into the finished one, and a second notice of the same task (it was resumed) updates its card.

An engine is one small adapter, a function from the notice text to the fields or None (ADAPTERS). Unknown text
gives None, never an error: the line is then shown as before.
"""

from __future__ import annotations

import re
import time

REPORT = 20000  # characters of a report shown (the secret scrub's own limit, sessiontalk.SHOW_MAX)
TEASER = 240  # characters of the two-line teaser
NAME = 80  # characters of a card's name
TECH = 400  # characters of one technical detail

# the notice format this module reads; its engine is the adapter that declares it (session.notices)
FORMAT = "task-notification"
_START = "<task-notification>"


def engine() -> str:
    """The label of the agent tool that writes these notices, from orch's adapter data (session.notices); ""
    when orch's adapters can not be read."""
    try:
        from orch.adapters import notice_label
    except ImportError:
        return ""
    try:
        return notice_label(FORMAT)
    except Exception:  # noqa: BLE001 - a broken adapter list shows a card without an engine chip, never an error
        return ""


_AGENT_NAME = re.compile(
    r'^\s*(?:Agent|Task|Subagent|Background command|Monitor event:?)\s+"(.+?)"', re.IGNORECASE
)
_EXIT = re.compile(r"\(exit code (-?\d+)\)", re.IGNORECASE)
_LEAD = re.compile(r"^\s*(?:report|result|summary)\b[^\n]{0,200}:\s*$", re.IGNORECASE)
_MD = re.compile(r"(\*\*|__|`|^#+\s*|^\s*[-*+]\s+|^\s*\d+\.\s+)", re.MULTILINE)
_FAILED = ("fail", "error", "kill", "crash", "abort")


def _tag(text: str, name: str) -> str:
    m = re.search(rf"<{name}>(.*?)</{name}>", text, re.DOTALL)
    return m.group(1).strip() if m else ""


def _result(text: str) -> str:
    """The report: from the first <result> to the last </result> (a report may quote tags itself); a notice
    cut before its end keeps what is there."""
    i = text.find("<result>")
    if i < 0:
        return ""
    rest = text[i + len("<result>") :]
    j = rest.rfind("</result>")
    return (rest[:j] if j >= 0 else rest).strip()


def state_of(status: str) -> str:
    """done | failed | stopped | running from an engine's own status word."""
    s = status.strip().lower()
    if not s or s in ("completed", "complete", "done", "finished", "success", "succeeded", "ok"):
        return "done"
    if s in ("running", "started", "in_progress", "working"):
        return "running"
    if any(w in s for w in _FAILED):
        return "failed"
    return "stopped"  # a word orch does not know is never shown as finished


def teaser(report: str, n: int = TEASER) -> str:
    """The first words of a report as plain text: a leading "Report (saved to ...):" line and markdown marks
    left out, lines joined."""
    lines = [x for x in report.splitlines() if x.strip()]
    while lines and _LEAD.match(lines[0]):
        lines = lines[1:]
    flat = " ".join(_MD.sub("", x).strip() for x in lines)
    flat = re.sub(r"\s+", " ", flat).strip()
    return flat if len(flat) <= n else flat[: n - 1].rstrip() + "…"


def _short(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def task_notification(text: str) -> dict | None:
    """A <task-notification> as the card's fields, or None when the text is no such notice."""
    if not isinstance(text, str) or not text.lstrip().startswith(_START):
        return None
    task = _tag(text, "task-id")
    tool = _tag(text, "tool-use-id")
    if not task and not tool:
        return None
    summary = _tag(text, "summary")
    m = _AGENT_NAME.match(summary)
    name = (
        m.group(1)
        if m
        else re.sub(r"\s+(finished|completed|failed|stopped)\.?$", "", summary, flags=re.IGNORECASE)
    )
    report = _result(text)
    state = state_of(_tag(text, "status"))
    code = _EXIT.search(summary)
    if state == "done" and code and code.group(1) != "0":
        state = "failed"  # a background command that ended with an error code
    report = report or _tag(text, "event")
    out = {
        "task": _short(task, TECH),
        "tool": _short(tool, TECH),
        "name": _short(name or "A helper", NAME),
        "engine": "" if summary.lower().startswith(("background command", "monitor")) else engine(),
        "state": state,
        "report": report,
        "file": _short(_tag(text, "output-file"), TECH),
        "note": _short(_tag(text, "note"), TECH),
    }
    if state == "failed" and not report:
        out["report"] = summary
    return out


ADAPTERS = (task_notification,)  # one per engine; the first that knows the text wins


def parse(text: str) -> dict | None:
    for a in ADAPTERS:
        got = a(text)
        if got:
            return got
    return None


def iso(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def card(fields: dict, at: str | None, safe) -> dict:
    """One Chat turn {w: "n", ...} of a parsed notice, the report with secrets hidden then cut."""
    report = safe(fields.get("report") or "")
    if len(report) > REPORT:
        report = report[: REPORT - 1].rstrip() + "…"
    tech = {k: safe(fields[k]) for k in ("task", "tool", "file", "note") if fields.get(k)}
    out = {
        "w": "n",
        "at": at,
        "end": at,
        "name": safe(fields["name"]),
        "engine": fields.get("engine") or "",
        "state": fields["state"],
        "teaser": teaser(report),
        "text": report,
    }
    if tech:
        out["tech"] = tech
    return out


def merge(cards: list[dict], fields: dict, at: str | None, safe) -> None:
    """Add a notice to the cards: a task (or tool use) that has a card already updates it in place (it keeps its
    place and first time; end, state and report are the newest), else a new card."""
    new = card(fields, at, safe)
    keys = {fields.get("task"), fields.get("tool")} - {None, ""}
    for c in cards:
        if keys & set(c.get("_keys", ())):
            first = c["at"] or at
            # a newer notice with no report keeps the words the card has
            c.update(
                {k: v for k, v in new.items() if k != "at" and (v or k not in ("text", "teaser", "tech"))}
            )
            c["at"] = first
            c["_keys"] = list(keys | set(c["_keys"]))
            return
    new["_keys"] = list(keys)
    new["key"] = fields.get("tool") or fields.get("task")  # the running card of the launch has the same key
    cards.append(new)


# seconds a launch with no notice is shown as running (its helper may have been stopped)
RUNNING_MAX = 4 * 3600


def running(
    cards: list[dict], agents: dict, safe, now: float | None = None, max_age: int = RUNNING_MAX
) -> None:
    """A running card for each subagent launched and not finished yet ({tool use id: {what, since}}, from
    orch.bgwork); its notice later turns the same card into the finished one."""
    now = time.time() if now is None else now
    for tool, a in agents.items():
        since = a.get("since")
        if since is not None and now - since > max_age:
            continue
        if any(tool in c.get("_keys", ()) for c in cards):
            continue
        at = iso(since)
        cards.append(
            {
                "w": "n",
                "at": at,
                "name": safe(_short(str(a.get("what") or "A helper"), NAME)),
                "engine": engine(),
                "state": "running",
                "teaser": "",
                "text": "",
                "since": at,
                "_keys": [tool],
                "key": tool,
            }
        )


def finish(cards: list[dict]) -> list[dict]:
    """The cards without the merge keys."""
    return [{k: v for k, v in c.items() if k != "_keys"} for c in cards]

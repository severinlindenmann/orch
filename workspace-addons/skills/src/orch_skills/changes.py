"""Which shared skills are new or changed since the person last looked (ORCH-4114).

Each relay update writes the admin's offered versions and the names taken here into `.orch/secrets/shared.json`
(the core; this add-on only reads it). This module keeps its own copy of what was last seen in
`.orch/addons/skills/seen.json` (orch.skills-seen/1):

    {"schema": ..., "seen": {name: version}, "logged": {name: version}, "since": "<time first noticed>"}

- seen: the versions the person said OK to; a taken skill missing there is new, a higher version is changed.
- logged: the versions already written into `orch skills history`, so each arrival is written there once.
- since: when the open changes were first noticed (the Needs row's `since`).

The first time (no seen.json) the copy is written quietly: no note for skills that were there before. A skill the
person removed here, or one refused on this computer, is not taken and so never named; removals are not news.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path

from . import model, shared
from .switches import MAX_BYTES, Refused, _is_link, safe_path

SCHEMA = "orch.skills-seen/1"
SEEN = Path(".orch") / "addons" / "skills" / "seen.json"
TARGET = "skills:changed"  # the one target of the `seen` act
SHOW = 5  # names in the note before "and N more"


def _ints(d) -> dict[str, int]:
    if not isinstance(d, dict):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)}


def taken(root: Path) -> dict[str, int]:
    """{name: version} of the shared skills the last relay update put into this workspace, without the ones the
    person removed here since: a remove writes only the removed list, the names stay until the next update."""
    doc = shared._shared_doc(root)
    names = doc.get("skills")
    offered = shared.offered(root)
    if not isinstance(names, list):
        return {}
    gone = shared.removed(root)
    return {n: offered[n] for n in names if isinstance(n, str) and n in offered and n not in gone}


def _damaged() -> dict:
    return {"seen": {}, "logged": {}, "since": None}


def _read(root: Path) -> dict | None:
    """The copy; None only when there is none yet (the quiet first look). A damaged copy counts as nothing seen,
    so every taken skill shows as new: a broken file never hides a new skill."""
    p = Path(root) / SEEN
    try:
        if not os.path.lexists(p):
            return None
        if _is_link(p) or not p.is_file() or p.stat().st_size > MAX_BYTES:
            return _damaged()
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return _damaged()
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return _damaged()
    return {"seen": _ints(doc.get("seen")), "logged": _ints(doc.get("logged")), "since": doc.get("since")}


def _write(root: Path, state: dict) -> None:
    path = safe_path(root, SEEN)
    path.parent.mkdir(parents=True, exist_ok=True)
    path = safe_path(root, SEEN)
    doc = {"schema": SCHEMA, "seen": state["seen"], "logged": state["logged"]}
    if state.get("since"):
        doc["since"] = state["since"]
    tmp = path.with_name(f".seen.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        from orch import procs  # Windows: waits out a reader holding the file (ORCH-3845)

        procs.replace(tmp, path)
    finally:  # a replace that gave up must not leave the temp file behind
        with contextlib.suppress(OSError):
            tmp.unlink()


def _diff(seen: dict[str, int], now: dict[str, int]) -> list[dict]:
    out = []
    for name in sorted(now):
        v = now[name]
        if name not in seen:
            out.append({"name": name, "what": "new", "version": v})
        elif v > seen[name]:
            out.append({"name": name, "what": "changed", "version": v, "was": seen[name]})
    return out


def look(root: Path, log=None) -> list[dict]:
    """The open changes ([] when none). Writes the quiet first copy, notes when changes were first seen, and
    writes each arrival once into the history through `log(name, what, version)`."""
    now = taken(root)
    state = _read(root)
    if state is None:
        with contextlib.suppress(OSError, Refused):  # a copy that cannot be written: the next look tries again
            _write(root, {"seen": dict(now), "logged": dict(now), "since": None})
        return []
    found = _diff(state["seen"], now)
    dirty = False
    for c in _diff(state["logged"], now):
        if log is not None:
            with contextlib.suppress(OSError, Refused):
                log(c["name"], "arrived" if c["what"] == "new" else "updated", c["version"])
        state["logged"][c["name"]] = c["version"]
        dirty = True
    if found and not state.get("since"):
        state["since"], dirty = model.now(), True
    if not found and state.get("since"):
        state["since"], dirty = None, True
    if dirty:
        with contextlib.suppress(OSError, Refused):
            _write(root, state)
    return found


def mark_seen(root: Path) -> list[dict]:
    """The person said OK: everything taken now counts as seen. Returns what was open."""
    found = look(root)
    state = _read(root) or {"seen": {}, "logged": {}}
    state["seen"] = taken(root)
    state["logged"] = {**state.get("logged", {}), **state["seen"]}
    state["since"] = None
    _write(root, state)
    return found


def tags(root: Path) -> dict[str, str]:
    """{name: "new" | "changed"} for the Skills page, without writing anything."""
    state = _read(root)
    if state is None:
        return {}
    return {c["name"]: c["what"] for c in _diff(state["seen"], taken(root))}


# The Skills page's plain name (web/skills.js `plain`, ORCH-1692), so the note and the page say the same name:
# "crm-notes" -> "CRM notes". tests/test_changes.py keeps this list equal to the page's.
WORDS = {
    "github": "GitHub", "gitlab": "GitLab", "openai": "OpenAI", "api": "API", "ui": "UI", "ux": "UX", "cli": "CLI",
    "mcp": "MCP", "ai": "AI", "pdf": "PDF", "url": "URL", "vps": "VPS", "ssh": "SSH", "css": "CSS", "html": "HTML",
    "json": "JSON", "e2e": "E2E", "ios": "iOS", "macos": "macOS", "vm": "VM", "pr": "PR", "crm": "CRM", "sql": "SQL",
    "orch": "orch",
}  # fmt: skip


def plain_name(name: str) -> str:
    w = [WORDS.get(x.lower(), x) for x in re.sub(r"[-_]+", " ", name).split()]
    if w and w[0].lower() not in WORDS:
        w[0] = w[0][0].upper() + w[0][1:]
    return " ".join(w)


def words(found: list[dict]) -> tuple[str, str]:
    """(title, text) of the note in plain words."""
    new = sum(1 for c in found if c["what"] == "new")
    changed = len(found) - new
    parts = []
    if new:
        parts.append(f"{new} new")
    if changed:
        parts.append(f"{changed} changed")
    title = "Shared skills: " + " and ".join(parts) + " since you last looked"
    names = [f"{plain_name(c['name'])} ({'new' if c['what'] == 'new' else 'changed'})" for c in found[:SHOW]]
    listed = ", ".join(names)
    if len(found) > SHOW:
        listed += f" and {len(found) - SHOW} more"
    # Home shows only the text of a row with buttons, so the text says it all
    n = len(found)
    head = f"Your admin shared {n} new or changed skill{'s' if n != 1 else ''} since you last looked: "
    return title, head + listed + ". See them on the Skills page."


def needs_rows(root: Path, log=None) -> list[dict]:
    """The Needs row (contracts/needs.schema.json): one note with a Got it button, or nothing. Not "OK": Home folds
    OK-only rows into its hidden "N notes, nothing to do" line, and this note is meant to be noticed."""
    found = look(root, log)
    if not found:
        return []
    key = hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()[:12]
    title, text = words(found)
    state = _read(root) or {}
    return [
        {
            "id": f"skills:changed:{key}",
            "source": "skills",
            "kind": "skills:changed",
            "ticket": None,
            "title": title,
            "text": text,
            "tone": "warn",
            "since": state.get("since") or model.now(),
            "cli": "orch skills seen",
            "actions": [
                {
                    "label": "Got it",
                    "verb": "seen",
                    "target": TARGET,
                    "review": {"done": "Marked as seen"},
                }
            ],
        }
    ]

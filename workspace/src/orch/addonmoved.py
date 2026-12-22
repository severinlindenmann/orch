"""An add-on that is part of another one now (ORCH-4795: Insights went into Usage and Skills).

The manifest of the add-on that took a part over says so (`[replaces.<old name>]`,
contracts/addon-manifest.md):
`commands` = the old commands it answers for one release, `title` and `text` = the words of the one Home row a
workspace gets that had the old add-on on and not this one. Only the add-ons orch ships are read (the bundled
manifests), so an add-on from elsewhere can never take another one's place. Nothing is turned on by itself.

The row lives in `.orch/addons/<old name>/moved.json` (kept out of git, like everything there) until the
person
turns the new add-on on or says Not now; then it never comes back.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
from pathlib import Path

from orch import addons, procs
from orch.errors import Refused

KIND = "addon:moved"
_REPEAT_TIMEOUT = 30


def successors(old: str) -> dict[str, dict]:
    """{add-on that took a part over: its `[replaces.<old>]`} from the manifests orch ships."""
    out = {}
    for name, m in sorted(addons.bundled_manifests().items()):
        spec = (m.get("replaces") or {}).get(old)
        if isinstance(spec, dict):
            out[name] = spec
    return out


def _title(old: str) -> str:
    return next((s["title"] for s in successors(old).values() if s.get("title")), "")


def _file(root: Path, old: str) -> Path:
    return root / ".orch" / "addons" / old / "moved.json"


def _read(root: Path, old: str) -> dict:
    p = _file(root, old)
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() and not p.is_symlink() else None
    except (OSError, ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(root: Path, old: str, data: dict) -> None:
    folder = addons._safe_addons_dir(root) / old
    folder.mkdir(parents=True, exist_ok=True)
    procs.write_text_atomic(_file(root, old), json.dumps(data, indent=2) + "\n")


def retired(root: Path, old: str, on: set[str]) -> list[str]:
    """`orch update` took `old` off this workspace; `on` = what was on here. Leaves the Home row where the
    add-on
    that shows its numbers is off, and stops a repeat only that add-on's commands could serve. Lines for the
    person; [] when nothing took its place."""
    new = successors(old)
    if not new:
        return []
    lines = [
        f"{_title(old) or f'The {old} add-on is part of other add-ons now.'} Your files stay as they are."
    ]
    for name, spec in new.items():
        if name in on or old not in on:
            continue
        if spec.get("title"):
            _write(root, old, {"to": name, "since": addons._now()})
            lines.append(f"{spec.get('text') or ''} Turn it on: orch addon add {name}".strip())
        elif _stop_repeat(root, old, on):
            what = addons.display_title(name)
            lines.append(
                f"The weekly health check stopped: it is part of {what}, which is off here. "
                f"Turn it on: orch addon add {name}"
            )
    return lines


def _stop_repeat(root: Path, old: str, on: set[str]) -> bool:
    """The weekly ticket the old add-on kept in `.orch/<old>/checkups.json`: its repeat goes off, through the
    add-on that repeats it (its `ext` part). True when one was on. Never stops an update."""
    from orch import tickets

    try:
        state = json.loads((root / ".orch" / old / "checkups.json").read_text(encoding="utf-8"))
        tid = state.get("weekly_ticket")
        ext = (tickets.load(root, tid).get("ext") or {}) if isinstance(tid, str) else {}
        found = addons.discover()
        for name, v in ext.items():
            if isinstance(v, dict) and v.get("recurring") is True and name in on and name in found:
                done = subprocess.run(
                    addons.command(found[name], "repeat", tid, "--off", "--json"),
                    cwd=root,
                    env=addons._child_env(root, name),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=_REPEAT_TIMEOUT,
                    check=False,
                )
                return done.returncode == 0
    except (OSError, ValueError, AttributeError, Refused, subprocess.SubprocessError):
        pass
    return False


def rows(root: Path, now: str) -> list[dict]:
    """The Home rows (`orch needs`): one per old add-on whose place nobody has turned on or put away."""
    out = []
    for old in addons.REMOVED_ADDONS:
        note = _read(root, old)
        name = note.get("to")
        spec = successors(old).get(name) if isinstance(name, str) and not note.get("dismissed") else None
        if not spec or name in addons.active(root):
            continue
        out.append(
            {
                "id": f"core:moved:{old}",
                "source": "core",
                "kind": KIND,
                "ticket": None,
                "title": spec["title"],
                "text": spec.get("text") or spec["title"],
                "tone": "warn",
                "since": note.get("since") if isinstance(note.get("since"), str) else now,
                "cli": f"orch addon add {name}",
                "turn_on": {"name": name, "label": addons.display_title(name), "old": old},
            }
        )
    return out


def turned_on(root: Path, name: str) -> None:
    """The add-on is on: a row that asked for it is answered for good (also after it is turned off again)."""
    for old in addons.REMOVED_ADDONS:
        note = _read(root, old)
        if note.get("to") == name and not note.get("dismissed"):
            with contextlib.suppress(OSError, Refused):
                _write(root, old, {**note, "dismissed": True})


def dismiss(root: Path, old: str) -> dict:
    """The person's Not now: the row goes and never comes back."""
    note = _read(root, old) if old in addons.REMOVED_ADDONS else {}
    if not note:
        raise Refused(f"There is no row about {old} to put away. See the add-ons: orch addon list")
    _write(root, old, {**note, "dismissed": True})
    return {"name": old, "dismissed": True, "to": note.get("to")}


def command(old: str, argv: list[str]) -> str | None:
    """The add-on that answers `orch <old> <argv>` now, or None when none does."""
    verb = argv[0] if argv else None
    return next((n for n, s in successors(old).items() if verb in s.get("commands", ())), None)


def dispatch(root: Path, old: str, argv: list[str]) -> int:
    """`orch <old> …` for one release: the same command of the add-on that has it now, which is named on
    stderr
    (stdout stays the command's own answer)."""
    import sys

    name = command(old, argv)
    if name is None:
        to = " and ".join(addons.display_title(n) for n in successors(old)) or "other add-ons"
        raise Refused(
            f"{addons.display_title(old)} is part of {to} now. See what is on here: orch addon list"
        )
    if name not in addons.active(root):
        raise Refused(
            f"`orch {old} {argv[0]}` is `orch {name} {argv[0]}` now. {addons.not_on_message(root, name)}"
        )
    print(f"`orch {old} {argv[0]}` is `orch {name} {argv[0]}` now.", file=sys.stderr)
    return addons.dispatch(root, name, argv)

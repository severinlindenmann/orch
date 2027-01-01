"""A space's own folder (issue 7511, step 2): spaces/<slug>/ with AGENTS.md (its rules), skills/<name>/
SKILL.md and docs/. Made when first needed (`orch space folder`) and remembered by the space (`folder`), so a
rename keeps it and orch only ever hands over a folder it made itself. It sorts, it does not lock: what is
read here goes into the start text of this space's helpers only; nothing is linked into a tool's skill
folder. A link anywhere on the way is not followed."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path

from orch import harness, spaces
from orch.errors import Refused

TOP = "spaces"
FOLDER_RE = re.compile(r"^spaces/[a-z0-9][a-z0-9-]{0,63}$")
SKILLS_MAX = 50
FILE_MAX = 64 * 1024
_DEVICES = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


def slug(name: str, sid: str) -> str:
    low = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        low = low.replace(a, b)
    plain = unicodedata.normalize("NFKD", low).encode("ascii", "ignore").decode()
    out = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:48].strip("-")
    out = out or sid.replace("_", "-")
    return f"{out}-space" if out in _DEVICES else out  # a name Windows refuses


def _plain_dir(p: Path) -> bool:
    return not harness.is_link(p) and p.is_dir()


def path_of(root: Path, sp: dict) -> Path | None:
    """The space's folder, or None: not made yet, moved away, or a link."""
    rel = sp.get("folder")
    if not isinstance(rel, str) or not FOLDER_RE.match(rel):
        return None
    top = Path(root) / TOP
    p = Path(root) / rel
    return p if _plain_dir(top) and _plain_dir(p) else None


def _read(p: Path) -> str:
    try:
        if harness.is_link(p) or not p.is_file() or p.stat().st_size > FILE_MAX:
            return ""
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def rules(folder: Path) -> str:
    return _read(folder / "AGENTS.md")


def rules_too_long(folder: Path) -> bool:
    """The rules are a real file, too big to be quoted. A link is never named to a helper either."""
    p = folder / "AGENTS.md"
    try:
        return not harness.is_link(p) and p.is_file() and p.stat().st_size > FILE_MAX
    except OSError:
        return False


def _skill_dirs(folder: Path) -> list[Path]:
    base = folder / "skills"
    if not _plain_dir(base):
        return []
    try:
        kids = sorted(base.iterdir())
    except OSError:
        return []
    return [
        p
        for p in kids
        if harness.safe_skill_name(p.name)
        and _plain_dir(p)
        and not harness.is_link(p / "SKILL.md")
        and (p / "SKILL.md").is_file()
    ][:SKILLS_MAX]


def skills(root: Path, sp: dict) -> list[dict]:
    """The space's skills: name, description, path, on (its switch) and clash (a skill of the workspace or
    of orch has the name, and that one is used)."""
    from orch import skillmeta
    from orch import skills as core_skills

    folder = path_of(root, sp)
    dirs = _skill_dirs(folder) if folder else []
    if not dirs:
        return []
    gone = core_skills.off_names(root)  # a workspace skill that is off takes no name
    taken = {e["name"].casefold() for e in skillmeta.list_skills(root) if e["name"] not in gone}
    off = set(sp.get("folder_off") or [])
    return [
        {
            "name": d.name,
            "description": " ".join(str(skillmeta.try_header(d).get("description") or "").split()),
            "path": d / "SKILL.md",
            "on": d.name not in off,
            "clash": d.name.casefold() in taken,
        }
        for d in dirs
    ]


def fingerprint(root: Path, sp: dict) -> str:
    """Changes when what a helper is told of the folder changes; "" without a folder."""
    folder = path_of(root, sp)
    if folder is None:
        return ""
    listed = [[s["name"], s["description"], s["on"], s["clash"]] for s in skills(root, sp)]
    body = json.dumps([str(folder), rules(folder), listed])
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def of_ticket(root: Path, tid: str) -> Path | None:
    """The folder the helpers of this ticket get; None without one, or when its space is finished or cannot
    be read (that holds up no start)."""
    from orch import tickets

    try:
        sid = tickets.load(root, tid).get("space")
        sp = spaces.load(root, str(sid)) if sid else None
        return None if sp is None or sp.get("finished_at") else path_of(root, sp)
    except Exception:  # noqa: BLE001
        return None


def make(root: Path, ref, by: str) -> tuple[dict, Path]:
    """The space's folder, made and remembered when it has none (again: the same one)."""
    from orch import skills as core_skills

    sp = spaces.resolve(root, ref)
    spaces._open(sp)
    top = Path(root) / TOP
    if harness.is_link(top) or (top.exists() and not top.is_dir()):
        raise Refused(f"{TOP} in this workspace is a link or a file. orch will not use it. Move it away.")
    with spaces._names_lock(root):  # two spaces of one name never pick one folder
        sp = spaces.load(root, sp["id"])
        rel = sp.get("folder")
        if not (isinstance(rel, str) and FOLDER_RE.match(rel)):
            used = {s.get("folder") for s in spaces.list_all(root)}
            base, n = slug(sp["name"], sp["id"]), 1
            rel = f"{TOP}/{base}"
            while rel in used or (Path(root) / rel).exists() or harness.is_link(Path(root) / rel):
                n += 1
                rel = f"{TOP}/{base}-{n}"
            top.mkdir(exist_ok=True)
            (Path(root) / rel).mkdir()

            def fn(s):
                s["folder"] = rel

            sp = spaces.update(root, sp["id"], fn, by, f"Made its folder {rel}")
        p = Path(root) / rel
        if harness.is_link(p) or (p.exists() and not p.is_dir()):
            raise Refused(f"{rel} is a link or a file. orch will not use it. Move it away.")
        top.mkdir(exist_ok=True)
        for part in (p, p / "skills", p / "docs"):
            if harness.is_link(part):
                raise Refused(f"{part.relative_to(root).as_posix()} is a link. orch will not use it.")
            part.mkdir(exist_ok=True)
    core_skills.ensure_gitignore(root)  # out of a team's git, through git's private list
    return sp, p


def set_skill(root: Path, sid: str, name: str, on: bool, by: str) -> bool:
    """The switch of one space skill (kept on the space). True when it changed."""
    sp = spaces.load(root, sid)
    if name not in {s["name"] for s in skills(root, sp)}:
        raise Refused(f"{sp['name']} has no skill {name!r}.")
    changed = False

    def fn(s):
        nonlocal changed
        off = set(s.get("folder_off") or [])
        new = off - {name} if on else off | {name}
        changed = new != off
        if not changed:
            return False
        s["folder_off"] = sorted(new)

    spaces.update(root, sid, fn, by, f"Turned {'on' if on else 'off'} its skill {name}")
    return changed


def _seen_file(root: Path, sid: str) -> Path:
    from orch import runs

    spaces.path(root, sid)  # a real space id
    return runs.run_dir(root) / "space-folder" / f"{sid}.json"


def note_change(root: Path, sid: str, seen_at: str) -> None:
    """Who changed the rules: orch cannot see an edit of a file, so the space's history says when orch first
    saw it and at whose helper. The last seen state stays on this computer (.orch/run), so a start changes
    the space file only when there is something to say. Never fails the caller."""
    from orch import runs

    try:
        now = fingerprint(root, spaces.load(root, sid))
        if not now:
            return
        p = _seen_file(root, sid)
        try:
            before = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            before = None
        if before == now:
            return
        runs._atomic(p, json.dumps(now) + "\n")
        if before is not None:
            line = f"Its rules or skills changed, seen {seen_at}"
            spaces.update(root, sid, lambda s: None, "orch", line)
    except Exception:  # noqa: BLE001 - a line in the history holds up no start
        return

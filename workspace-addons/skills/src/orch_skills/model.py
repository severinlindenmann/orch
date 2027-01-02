"""What helpers get in this workspace, for the Skills page and `orch skills list --json` (read only).

Four kinds (skill, instructions, service, login) from four places: orch (orch's own and its add-ons' skills),
workspace (this folder), admin (shared over the relay) and mine (this computer's own, outside the folder).
Every item says whether it is on, whether and why it can be turned off here, what each helper tool does with it
and what needs a look. Names and short texts only: never a key, an environment value or a server address path.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
from datetime import UTC, date, datetime
from pathlib import Path

from . import jsonswitch, shared, signin, switches, tomlswitch
from . import tools as toolsdata
from .switches import Refused

SCHEMA = "orch.skills-page/1"
DESC_MIN = 20
_DESC = re.compile(r"^description:[ \t]*(.*)$", re.MULTILINE)
_ID_PART = re.compile(r"[^A-Za-z0-9_.@-]")


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def item_id(kind: str, where: str, name: str) -> str:
    """kind:where:name, one plain line (the page's click target, at most 200 characters)."""
    return f"{kind}:{where}:{_ID_PART.sub('_', name)[:120]}"


def _is_link(p: Path) -> bool:
    return switches._is_link(p)


def _text(path: Path, limit: int = 256 * 1024) -> str:
    try:
        if _is_link(path) or not path.is_file() or path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _header(folder: Path) -> dict:
    """The skill header through the one reader (ORCH-532's orch.skillmeta); without it only the description."""
    try:
        from orch import skillmeta
    except ImportError:
        m = _DESC.search(_text(folder / "SKILL.md").split("\n---", 2)[0])
        return {"description": m.group(1).strip().strip("\"'")} if m else {}
    try:
        return skillmeta.read_header(folder)
    except skillmeta.HeaderError as e:  # the page says why orch cannot read it, not "no real description"
        return {"unreadable": str(e)}
    except Exception:  # noqa: BLE001
        return {"unreadable": "The header cannot be read."}


def _home(account_home: Path | None) -> Path:
    """The person's own home (the core's personal_home: the account's, in a test instance the test's own)."""
    if account_home:
        return Path(account_home)
    from orch.home import personal_home

    return Path(personal_home())


def _tools(root: Path) -> dict[str, dict]:
    return toolsdata.here(root)


def _fmt(t: dict) -> str:
    return t["switches"].get("format", "")


def _json_states(root: Path, tl: dict) -> dict[str, dict]:
    return {n: jsonswitch.state(root, n, t) for n, t in tl.items() if _fmt(t) == "json"}


def _by_hand(t: dict) -> str:
    return f"Turned off by hand in {t['switches']['file']}"


def _instruction_files(tl: dict) -> list[str]:
    try:
        from orch import adapters

        guide = list(adapters.GUIDE_FILES)
    except Exception:  # noqa: BLE001
        guide = ["AGENTS.md"]
    names = [
        *guide,
        *(f for t in toolsdata.all_tools().values() for f in t.get("instruction_files", [])),
        "AGENTS.local.md",
    ]
    return list(dict.fromkeys(names))


# ---- skills -------------------------------------------------------------------------------------------------


def _skill_folders(base: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    try:
        kids = sorted(base.iterdir()) if base.is_dir() and not _is_link(base) else []
    except OSError:
        kids = []
    for p in kids:
        if (p / "SKILL.md").is_file() and not p.name.startswith("."):
            out[p.name] = p
    return out


def _skill_sources(root: Path, account_home: Path | None) -> list[tuple[str, str, Path]]:
    """(where, name, folder): orch's harness skills, the workspace's own and shared ones, then this computer's."""
    found: list[tuple[str, str, Path]] = []
    harness = root / ".orch" / "harness" / "skills"
    orch_names = set(_skill_folders(harness))
    for name, folder in _skill_folders(harness).items():
        found.append(("orch", name, folder))
    seen = set(orch_names)
    for base in [root / p for p in switches.skill_places()]:
        for name, folder in _skill_folders(base).items():
            if name in seen:
                continue
            seen.add(name)
            found.append(("admin" if (folder / ".orch-shared").exists() else "workspace", name, folder))
    try:
        from orch import inventory

        dirs = inventory.harness_skill_dirs(account_home)
    except Exception:  # noqa: BLE001
        dirs = []
    for base in dirs:
        for name, folder in _skill_folders(base).items():
            if (name, "mine") not in {(n, w) for w, n, _ in found}:
                found.append(("mine", name, folder))
    return found


def _look(detail: str, say: str, fix: str) -> dict:
    """One thing that needs a look (ORCH-3741): a plain sentence for the row, how to fix it, and orch's own words."""
    return {"say": say, "fix": fix, "detail": detail}


OFF_HERE = "or turn it off here if you do not use it."
SET_UP = " on this computer (or ask whoever looks after it), "
EDIT_FIX = "Open Edit and "


def _file_fix(where: str, what: str) -> str:
    """How to fix a skill's own file, by who can change it: orch's own skills come with orch, a shared one from the
    admin; this workspace's open in Edit; one on this computer is a file only (ORCH-3741)."""
    if where == "orch":
        return "It comes with orch, so an orch update fixes it. Until then, turn it off here if it gets in the way."
    if where == "admin":
        return "Your admin shared it: ask them to fix it, or remove it from here."
    if where == "workspace":
        return EDIT_FIX + f"{what}, " + OFF_HERE
    if where == "space":
        return f"In its file in the space's folder, {what}, " + OFF_HERE
    return f"In its file on this computer, {what}, " + OFF_HERE


def _skill_looks(
    root: Path,
    head: dict,
    meta: dict,
    keys: set[str],
    where: str = "workspace",
    idle: set[str] | frozenset = frozenset(),
) -> list[dict]:
    out = []
    if meta.get("status") == "retired":
        out.append(
            _look(
                "Retired, but helpers still see it",
                "It is marked as no longer used, but helpers still get it.",
                "Turn it off, or delete it if nobody needs it any more.",
            )
        )
    if head.get("unreadable"):
        out.append(
            _look(
                "orch cannot read its header. " + head["unreadable"],
                "orch cannot read the top of its file, so helpers may not find it.",
                _file_fix(where, "fix the lines at the top (what orch saw is under Details)"),
            )
        )
    elif len((head.get("description") or "").strip()) < DESC_MIN:
        out.append(
            _look(
                "Has no real description",
                "It has no description, so helpers do not know when to use it.",
                _file_fix(where, "write one sentence on when to use it"),
            )
        )
    for prog in [p.strip() for p in (meta.get("requires") or "").split(",") if p.strip()]:
        if shutil.which(prog) is None:
            out.append(
                _look(
                    f"Not ready here: a program it needs is not installed ({prog})",
                    "It needs a program that is not installed on this computer.",
                    f"Install {prog}" + SET_UP + OFF_HERE,
                )
            )
    for login in [p.strip() for p in (meta.get("requires-logins") or "").split(",") if p.strip()]:
        if login not in keys:
            out.append(
                _look(
                    f"Needs the login {login}, which is not stored here",
                    "It needs a login that is not stored here.",
                    f"Store the login {login} with orch" + SET_UP + OFF_HERE,
                )
            )
        elif login in idle:  # stored (the admin's from the relay, or here) but helpers cannot use it yet: one click
            out.append(
                _look(
                    f"Helpers cannot use the login {login} yet",
                    "It needs a login that helpers cannot use yet.",
                    f"Turn {login} on under Logins (one click)",
                )
            )
    rb = meta.get("review-by") or ""
    try:
        if rb and date.fromisoformat(rb) < date.today():
            out.append(
                _look(
                    f"Review date passed ({rb})",
                    "Its Look again on date has passed.",
                    _file_fix(where, "check it is still right and set a new date"),
                )
            )
    except ValueError:
        pass
    return out


def _login_look() -> dict:
    return _look(
        "Its login is not stored here",
        "Its login is not stored here.",
        "Store its login with orch" + SET_UP + OFF_HERE,
    )


def _signin_look(asker: dict | None, name: str) -> dict:
    how = signin.how(asker, name)
    return _look("Needs a sign-in. " + how, "It needs a sign-in before helpers can use it.", how)


def _kept_copy(root: Path, name: str) -> bool:
    """A copy of an orch skill (no links on this computer) that holds an add-on's own file: orch keeps it."""
    try:
        from orch import harness
    except ImportError:
        return False
    for where in switches.skill_places():
        p = root / where / name
        if not _is_link(p) and p.is_dir() and harness._keep_files(p):
            return True
    return False


_COPY_WHERE = {"orch": "comes with orch", "workspace": "in this workspace", "admin": "shared by your admin",
               "mine": "on your computer"}  # fmt: skip


def _files(folder: Path, limit: int = 200) -> dict[str, bytes] | None:
    """Every file of a skill folder by its path inside it (hidden ones and links left out); None when too many,
    too big or unreadable. The walk stops at the limit and never follows a link."""
    out: dict[str, bytes] = {}
    seen = 0
    try:
        for top, dirs, names in os.walk(folder, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(names):
                seen += 1
                if seen > limit:
                    return None
                p = Path(top) / n
                if n.startswith(".") or p.is_symlink():
                    continue
                st = p.lstat()
                if not stat.S_ISREG(st.st_mode):  # a pipe or device would block the read
                    continue
                if st.st_size > 1024 * 1024:
                    return None
                out[p.relative_to(folder).as_posix()] = p.read_bytes()
    except OSError:
        return None
    return out


def _same_text(a: Path, b: Path) -> bool:
    """The two copies hold the same files with the same text (its scripts and notes too, not only SKILL.md)."""
    fa = _files(a)
    return fa is not None and fa == _files(b)


def _mark_copies(items: list[dict]) -> None:
    """A skill of this workspace (or orch's, or shared) and one of the same name on this computer: helpers can get
    both, so each row says so and the list does not look like it repeats itself (report r-1127-0540-ws)."""
    by_name: dict[str, list[dict]] = {}
    for it in items:
        by_name.setdefault(it["name"], []).append(it)
    for same in by_name.values():
        if len(same) < 2:
            continue
        for it in same:
            others = [o for o in same if o is not it]
            o = others[0]
            twin = _same_text(it["_folder"], o["_folder"])
            it["copy"] = ("Same skill also " if twin else "A different copy is also ") + _COPY_WHERE[o["where"]]
            it["copy_hint"] = "Helpers can get both copies. Keep one, so every helper gets the same."
            it["copy_row"] = "Helpers can get both: open it to keep one."  # the row's hint (r-1130-1253-ws-6)


def _own_off(root: Path, name: str) -> bool:
    """A skill of this computer that helpers here do not get, because the workspace has personal skills off. One
    whose name the workspace also has stays on: the tools switch by name only."""
    from orch import ownskills

    return not ownskills.is_on(root, name) and name not in ownskills.workspace_names(root)


def _account_skills(root: Path, tl: dict, own_tools: set[str]) -> list[dict]:
    """One row for the skills of the tool's signed-in account, while the workspace has personal skills off."""
    from orch import ownskills

    tools = [tl[n] for n in sorted(own_tools) if tl[n]["personal_skills"].get("account_off")]
    if not tools or ownskills.value(root) == "on":
        return []
    label, on = tools[0]["label"], ownskills.account_on(root)
    return [
        {
            "id": item_id("skill", "account", ACCOUNT_SKILLS),
            "kind": "skill",
            "name": f"{label} account skills",
            "where": "account",
            "from": f"In your {label} account",
            "on": on,
            "switch": "setting",
            "description": (
                f"Helpers here get the skills of your {label} account"
                if on
                else "Off for helpers here. Turn on only if this workspace needs them"
            ),
            "fields": {},
            "tools": {},
            "_folder": None,
            "problems": [],
            "looks": [],
        }
    ]


def _plugin_skills(root: Path, tl: dict, own_tools: set[str]) -> list[dict]:
    """One row for each plugin of this computer that brings skills (ORCH-7070): the tool turns only a whole
    plugin off, so its skills have one switch."""
    from orch import ownskills

    out = []
    for n in sorted(own_tools):
        label = tl[n]["label"]
        for p in (p for p in ownskills.plugins(tl[n], root) if p["enabled"]):  # what a run can get
            off = ownskills.value(root) == "off"
            on = ownskills.is_on(root, p["id"])
            names = ", ".join(p["skills"])
            row = {
                "id": item_id("skill", "plugin", p["id"]),
                "kind": "skill",
                "name": f"{p['name']} plugin skills",
                "where": "plugin",
                "from": f"In a {label} plugin",
                "plugin": p["id"],
                "on": on,
                "switch": "setting" if off else None,
                "description": names if on else f"Off for helpers here: {names}",
                "fields": {},
                "tools": {label: "on" if on else "off"},
                "_folder": None,
                "problems": [],
                "looks": [],
            }
            if not off:
                row["locked"] = f"It comes with a plugin; turn the plugin off in {label}"
            out.append(row)
    return out


def skills(
    root: Path, account_home: Path | None = None, keys: set[str] | None = None, idle: set[str] | None = None
) -> list[dict]:
    from orch import skills as core

    off = core.off_names(root)
    tl = _tools(root)
    js = _json_states(root, tl)
    skill_off = {n: js[n].get("skill", {}) for n in js if isinstance(tl[n]["switches"].get("skill"), dict)}
    home = _home(account_home)
    offered, gone = shared.offered(root), shared.removed(root)
    waiting = shared.newer_waiting(root)
    from . import changes

    fresh = changes.tags(root)
    own_tools = {n for n, t in tl.items() if t.get("personal_skills")}
    items = _account_skills(root, tl, own_tools) + _plugin_skills(root, tl, own_tools)
    for where, name, folder in _skill_sources(root, account_home):
        head = _header(folder)
        meta = head.get("metadata") if isinstance(head.get("metadata"), dict) else {}
        item = {
            "id": item_id("skill", where, name),
            "kind": "skill",
            "name": name,
            "where": where,
            "description": (head.get("description") or "").strip(),
            "fields": {k: v for k, v in meta.items() if isinstance(v, str)},
            "words": len((head.get("description") or "").split()),
            "_folder": folder,
        }
        hand = [n for n, st in skill_off.items() if st.get(name) == "hand"]
        if where in ("workspace", "mine") and _is_link(folder):
            item["link"] = True  # a link to somewhere else: orch does not delete through it
        if where in ("orch", "admin"):
            item["on"] = name not in off and not any(name in st for st in skill_off.values())
            item["switch"] = "linked"
            if name in core.ALWAYS_ON:
                item.update(on=True, locked="orch needs it to work tickets; always on")
            elif item["on"] and _kept_copy(root, name):
                item["locked"] = (
                    "On this computer it is a copy that holds its add-on's file; turn the add-on off instead"
                )
            elif hand:
                item["locked"] = _by_hand(tl[hand[0]])
            # orch's links reach every tool; a shared folder itself stays in .agents/skills, which a tool without
            # its own skills folder link reads directly
            item["tools"] = {
                t["label"]: "off" if not item["on"] and not (where == "admin" and not t.get("skills_link")) else "on"
                for t in tl.values()
            }
        else:
            seeing = tl
            if where == "mine":
                seeing = {
                    n: t
                    for n, t in tl.items()
                    if any(Path(toolsdata.fill(d, home)) == folder.parent for d in t.get("skill_dirs", []))
                } or tl
            item["on"] = not any(name in skill_off.get(n, {}) for n in seeing)
            item["switch"] = "tool" if any(n in skill_off for n in seeing) else None
            hand = [n for n in hand if n in seeing]  # a tool that does not read this folder locks nothing here
            if hand:
                item["locked"] = _by_hand(tl[hand[0]])
            item["tools"] = {t["label"]: ("off" if name in skill_off.get(n, {}) else "on") for n, t in seeing.items()}
            # off here by the workspace's setting (ORCH-4715)
            if where == "mine" and own_tools & set(seeing) and _own_off(root, name):
                item["on"] = False
                item["tools"].update({t["label"]: "off" for n, t in seeing.items() if n in own_tools})
            limits = [t for n, t in seeing.items() if n not in skill_off and t["switches"].get("skill_limit")]
            if limits and where == "workspace":
                t = limits[0]
                item["tool_limit"] = f"{t['label']} {t['switches']['skill_limit']}, so {t['label']} still sees it"
        looks = _skill_looks(root, head, meta, keys or set(), where, idle or set()) if item["on"] else []
        item["problems"], item["looks"] = [x["detail"] for x in looks], looks
        if where == "admin":
            item["actions"] = ["remove"]
            if fresh.get(name):  # new or changed since the person's last OK on the note (ORCH-4114)
                item["fresh"] = fresh[name]
            if waiting:
                item["newer"] = "Your admin has newer shared settings; they arrive with the next relay update"
        items.append(item)
    _mark_copies(items)
    still_here = {it["name"] for it in items if it["where"] == "admin"}
    for name, had in sorted(gone.items()):
        if name in still_here:  # its delete stopped before its own files: the item above offers Remove
            continue
        now_v = offered.get(name)
        item = {
            "id": item_id("skill", "admin", name),
            "kind": "skill",
            "name": name,
            "where": "admin",
            "on": False,
            "removed": True,
            "locked": "Removed from this workspace; relay updates do not bring it back",
            "description": "Removed here. Your admin still has it.",
            "fields": {},
            "tools": {},
            "problems": [],
            "actions": ["restore"],
        }
        if shared.unfinished(root / ".agents" / "skills" / name):  # its delete stopped halfway: Remove finishes it
            item["actions"] = ["remove", "restore"]
        if now_v is not None and now_v > had:
            item["newer"] = "Your admin has a newer version than the one you removed"
        elif now_v is None and offered:
            item["description"] = "Removed here. Your admin no longer shares it with this workspace."
        items.append(item)
    for it in items:
        it.pop("_folder", None)
    return items + _space_skills(root, keys or set(), idle or set())


def _space_skills(root: Path, keys: set[str], idle: set[str]) -> list[dict]:
    """The skills in the folders of the open spaces (issue 7511): only that space's helpers get them. Their
    switch is kept on the space."""
    try:
        from orch import spacefolder, spaces
    except ImportError:  # an older orch: no space folders
        return []
    out = []
    for sp in spaces.list_all(root, include_finished=False):
        for s in spacefolder.skills(root, sp):
            head = _header(s["path"].parent)
            meta = head.get("metadata") if isinstance(head.get("metadata"), dict) else {}
            item = {
                "id": item_id("skill", "space", f"{sp['id']}.{s['name']}"),
                "kind": "skill",
                "name": s["name"],
                "where": "space",
                "from": f"Space: {sp['name']}",
                "space": sp["id"],
                "file": s["path"].relative_to(root).as_posix(),
                "description": (head.get("description") or "").strip(),
                "fields": {k: v for k, v in meta.items() if isinstance(v, str)},
                "words": len((head.get("description") or "").split()),
                "on": s["on"] and not s["clash"],
                "switch": "space",
                "tools": {},
            }
            if s["clash"]:
                item["locked"] = "The workspace has a skill of this name, and that one is used"
            looks = _skill_looks(root, head, meta, keys, "space", idle) if item["on"] else []
            item["problems"], item["looks"] = [x["detail"] for x in looks], looks
            out.append(item)
    return out


# ---- instructions -------------------------------------------------------------------------------------------


def instructions(root: Path, account_home: Path | None = None) -> list[dict]:
    tl = _tools(root)
    js = _json_states(root, tl)
    home = _home(account_home)
    labels = [t["label"] for t in tl.values()]
    items = []
    for n, t in tl.items():
        spec = t["switches"].get("rules")
        if not isinstance(spec, dict) or n not in js:
            continue
        mine = Path(toolsdata.fill(spec["file"], home))
        if not mine.is_file():
            continue
        excl = js[n].get("rules", {})
        on = str(mine) not in excl
        it = {
            "id": item_id("instructions", "mine", mine.name),
            "kind": "instructions",
            "name": "Your rules for every project",
            "file": spec.get("shown", mine.name),
            "where": "mine",
            "tool": n,
            "on": on,
            "switch": "tool",
            "words": len(_text(mine).split()),
            "description": spec.get("words", "").replace("{label}", t["label"]),
            "tools": {t["label"]: "on" if on else "off"},
            "problems": [],
        }
        if excl.get(str(mine)) == "hand":
            it["locked"] = _by_hand(t)
        items.append(it)
    for fn in _instruction_files(tl):
        p = root / fn
        if not p.is_file():
            continue
        text = _text(p)
        items.append(
            {
                "id": item_id("instructions", "workspace", fn),
                "kind": "instructions",
                "name": fn,
                "file": fn,
                "where": "workspace",
                "on": True,
                "locked": "Helpers in this workspace always read it",
                "words": len(text.split()),
                "description": _first_line(text),
                "tools": {lb: "on" for lb in labels},
                "problems": [],
            }
        )
    block = root / ".orch" / "harness" / "AGENTS.orch.md"
    if block.is_file():
        text = _text(block)
        items.append(
            {
                "id": item_id("instructions", "orch", "AGENTS.orch.md"),
                "kind": "instructions",
                "name": "orch blocks",
                "file": "AGENTS.orch.md",
                "where": "orch",
                "on": True,
                "locked": "Written by orch: one block for each add-on that is on. Turn the add-on off to remove its block",
                "words": len(text.split()),
                "description": f"{text.count(chr(10) + '## ') + text.startswith('## ')} blocks, one per add-on.",
                "tools": {lb: "on" for lb in labels},
                "problems": [],
            }
        )
    return items


def _first_line(text: str) -> str:
    """The first line a person can read, never a marker (<!-- ... -->) or an @ line (ORCH-5052)."""
    lines = [x.strip() for x in re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.DOTALL).splitlines()]
    for line in lines:
        words = line.lstrip("#").strip()
        if words and not words.startswith("@"):
            return words[:160]
    return "Points your helpers to other instruction files." if any(x.startswith("@") for x in lines) else ""


# ---- connected services and logins --------------------------------------------------------------------------

WHERE_OF_SOURCE = {"workspace": "workspace", "admin": "admin", "relay": "admin", "harness": "mine"}


def _refreshed(root: Path, conns: list[dict]) -> list[dict]:
    """The relay admin's servers of the last refresh the inventory does not know: helpers get them, and a program
    among them waits for the person's OK (ORCH-5831)."""
    from orch import inventory, mcplist

    have = {c["name"] for c in conns if c.get("source") == "admin"}
    new = [inventory._entry(n, s, "admin") for n, s in mcplist.admin_servers(root).items() if n not in have]
    names = {c["name"] for c in new if c}
    for c in conns:  # the admin's server of the same name is the one helpers get
        if c["name"] in names and c.get("source") == "workspace":
            c["shadowed"] = True
    return [c for c in new if c]


def _team_servers(root: Path, conns: list[dict]) -> list[dict]:
    """The servers the relay admin signed in to once for the team (ORCH-5192): a name and a label, and their name
    wins over every other."""
    from orch import mcplist

    shared = mcplist.shared_servers(root)
    own = {c["name"] for c in conns if c["name"] in shared and c.get("source") == "workspace"}
    for c in conns:
        if c["name"] in shared and c.get("source") in ("workspace", "admin"):
            c["shadowed"] = True
    return [
        {
            "name": n,
            "source": "relay",
            "label": mcplist.plain(label),
            "says": "Web service, used through the relay"
            + (". It is used instead of this workspace's own service of that name" if n in own else ""),
        }
        for n, label in shared.items()
    ]


def services(root: Path, account_home: Path | None = None) -> list[dict]:
    try:
        from orch import inventory

        conns, _ = inventory.connections(root, account_home=account_home)
        managed = inventory.harness_manage_in(root, account_home)
        conns = [*conns, *_refreshed(root, conns)]
        conns += _team_servers(root, conns)
    except Exception:  # noqa: BLE001  no inventory: nothing listed (the page says so)
        conns, managed = [], {}
    tl = _tools(root)
    js = _json_states(root, tl)
    home = _home(account_home)
    tom = {n: tomlswitch.state(root, n, t, home) for n, t in tl.items() if _fmt(t) == "toml"}
    seen = signin.read(root)
    check = signin.checker(tl)
    asker = check[1] if check else None
    orch_list, reach = _orch_list(root, list(tl))
    own_out = _own_left_out(root)
    apps = app_states(root)
    items = []
    for c in conns:
        if c.get("shadowed"):
            continue
        listed = orch_list.get((c["name"], c.get("source")))
        states, hand, limits = {}, [], []
        manage_in = managed.get(c["name"]) if c.get("source") == "harness" else None
        for n, t in tl.items():
            spec = t["switches"].get("service")
            if not isinstance(spec, dict) or manage_in:
                continue
            if n in js:
                st = js[n].get("service", {}).get(jsonswitch.render(spec, c["name"]))
                states[t["label"]] = "off" if st else "on"
                if st == "hand":
                    hand.append(t)
            elif n in tom and c["name"] in tom[n]["service"]:
                st = tom[n]["service"][c["name"]]
                states[t["label"]] = "on" if st == "on" else "off"
                if st == "hand":
                    hand.append(t)
                if not tom[n]["trusted"]:
                    limits.append(t)
        on = all(v == "on" for v in states.values())
        # orch's own mark (ORCH-5364): off for every helper tool, also one that has no switch of its own
        marked = listed is not None and listed.get("state") == "off"
        on = on and not marked
        can_mark = listed is not None and listed.get("state") in ("on", "off")
        it = {
            "id": item_id("service", WHERE_OF_SOURCE.get(c["source"], "workspace"), c["name"]),
            "kind": "service",
            "name": c.get("label") or c["name"],
            "server": c["name"],
            "where": WHERE_OF_SOURCE.get(c["source"], "workspace"),
            "on": on,
            "switch": "tool" if states or can_mark else None,
            "description": c["says"]
            if c.get("says")
            else "Program on this computer: " + c["command"]
            if c.get("command")
            else ("Web service at " + c["host"] if c.get("host") else "Connected service"),
            "tools": states,
            "problems": ["Its login is not stored here"] if c.get("state") == "missing-key" and on else [],
            "looks": [_login_look()] if c.get("state") == "missing-key" and on else [],
        }
        if marked:
            it["off_for_all"] = True  # no "<tool> still sees it": the handover leaves it out for every tool
        if listed is not None:
            if c["name"] in apps:
                it["apps"] = apps[c["name"]]
            _orch_signin(root, it, listed, reach, on)
        elif c.get("profile"):
            it["signin"] = (
                "Its login is not stored here" if c.get("state") == "missing-key" else "Its login is stored here"
            )
            it["signin_state"] = "needs-sign-in" if c.get("state") == "missing-key" else "connected"
        elif c["name"] in seen["servers"]:
            st = seen["servers"][c["name"]]
            it["signin"], it["signin_state"] = signin.text(st, seen["checked_at"], asker, c["name"]), st
            if st == "needs-sign-in" and on:
                look = _signin_look(asker, c["name"])
                it["problems"].append(look["detail"])
                it["looks"].append(look)
        else:
            it["signin"] = "Not checked yet. The sign-in itself happens in your helper tool, not in orch"
        it["actions"] = ["check"] if check and listed is None else []
        if manage_in:
            it["manage_in"] = manage_in
        if check and listed is None:
            it["check_hint"] = check_hint(asker)
        if limits:
            t = limits[0]
            it["tool_limit"] = (
                f"{t['label']} ignores this folder's own settings until you trust this folder in {t['label']}"
            )
            if all(lb == t["label"] for lb in states) and not can_mark:  # orch's own mark needs no tool file
                it["locked"] = it["tool_limit"]
        if hand:
            it["locked"] = _by_hand(hand[0])
        if own_out and c.get("source") == "harness":
            # a tool's own server: helper runs here get only orch's list, so the row is off, with the reason
            it.update(on=False, switch=None, note=TOOL_OFF, problems=[], looks=[])
            it.pop("locked", None)
        items.append(it)
    acc = _account_switch(root, list(tl))
    # the switch covers the account services of the tool it names (the check ran with that tool)
    label = (asker or {}).get("label") or seen.get("by")
    off = bool(acc) and not acc[0]["on"] and acc[0]["name"] == f"{label} account connectors"
    return items + acc + _account_services(seen, asker, {i["server"] for i in items}, off)


# ---- orch's own server list (ORCH-4405/4406/4407): one sign-in per server, handed to every tool -------------


def app_states(root: Path) -> dict[str, dict]:
    """Apps in Chat (ORCH-4673): the servers whose answers brought a small app, {name: {on, addresses, new, code}}."""
    try:
        from orch import mcpapps

        return mcpapps.servers(root)
    except Exception:  # noqa: BLE001 - an older core has no apps: no column
        return {}


ACCOUNT_OFF = "Off for helpers here, like all account connectors"
TOOL_OFF = "Off for helpers here: not a workspace service. orch mcp import"


def _own_left_out(root: Path) -> bool:
    """True while helper runs here get only orch's list (workspace.tool_mcp off), not the tools' own servers."""
    try:
        from orch import mcplist

        return mcplist.tool_mcp(root) == "off"
    except Exception:  # noqa: BLE001 - an older core: the rows show what the files say
        return False


REACH_WORDS = {
    "version": "if its version can",
    "no": "not supported yet",
}


def _orch_list(root: Path, tools: list[str]) -> tuple[dict, dict]:
    """({(name, source): entry} of the workspace's and the admin's servers, {tool label: reach})."""
    try:
        from orch import mcplist

        return {(e["name"], e["source"]): e for e in mcplist.entries(root)}, mcplist.handover_reach(tools, root)
    except Exception:  # noqa: BLE001 - no list: the rows show what the files say
        return {}, {}


def _waits_for_ok(root: Path, e: dict) -> tuple[str, str | None]:
    """(what an entry that waits for the OK is, the version Allow says yes to). The words and the version come from
    one read. Allow stands only under the whole address or command: a person never says yes to something this page
    leaves out (other people read the page too, so an address's query and a command with a secret stay out)."""
    from urllib.parse import urlsplit

    from orch import mcpimport, mcplist

    table = mcplist.admin_servers(root) if e.get("source") == "admin" else mcplist.workspace_servers(root)
    raw = table.get(e["name"]) or {}
    where = mcplist.where(raw)
    try:  # the same look for a key as `orch mcp add` takes, a random part of an address and a stored key among them
        shape = mcplist.shape(raw)[0]
        whole = bool(where and shape) and not mcpimport.holds_key(root, shape, ids_ok=True)
    except Exception:  # noqa: BLE001 - not looked through: not shown, and no Allow
        whole = False
    if raw.get("url"):
        parts = urlsplit(where)  # an https address without a login in it: mcplist.shape took it
        # nor does this page name the scopes its sign-in asks for (ORCH-4563): orch mcp list does
        whole = whole and not (parts.query or parts.fragment or raw.get("scopes"))
        place = where.removeprefix("https://").rstrip("/") if whole else parts.netloc
        words = f"It is a web service at {place}."
    else:
        words = f"It is a program on this computer: {where}." if whole else "It is a program on this computer."
    seen = mcplist.short(mcplist.version(raw))
    if whole and seen == mcplist.short(e.get("version")):
        return words, seen
    return f"{words} See all of it in your terminal: orch mcp list. Then: orch mcp ok {e['name']}.", None


def _orch_signin(root: Path, it: dict, e: dict, reach: dict, on: bool) -> None:
    """One sign-in state per server (kept by orch, not per tool) and the tools that get it."""
    name = e["name"]
    by_page = bool((e.get("server") or {}).get("url"))  # a program takes a key, not a sign-in in the browser
    try:
        from orch import mcpsignin

        st = mcpsignin.state(root, name, e["source"], e.get("server"))
    except Exception:  # noqa: BLE001
        st = None
    if st == "signed-in":
        it["signin"], it["signin_state"] = "Signed in once with orch, for every helper tool", "connected"
        who = mcpsignin.account(root, name)
        if who:
            it["signin"] = f"Signed in as {who}"
    elif st in ("again", "other-address"):
        it["signin"] = (
            "Sign in again: the address changed since the last sign-in"
            if st == "other-address"
            else "Sign in again: the last sign-in ran out"
        )
        it["signin_state"] = "needs-sign-in"
        if on:
            fix = "Press Sign in again." if by_page else f"In your terminal: orch mcp signin {name} --token."
            look = _look(it["signin"], "Its sign-in needs renewing.", fix)
            if by_page:
                it["sign_in"] = "again"
            it["problems"].append(look["detail"])
            it["looks"].append(look)
    elif e["source"] == "relay":
        it["signin"], it["signin_state"] = "Signed in by your relay admin", "connected"
    elif e.get("own_signin"):
        it["signin"], it["signin_state"] = "Signs in on this computer", "own"
    else:
        it["signin"] = (
            "Not signed in. Some services need no sign-in."
            if by_page
            else f"No key kept by orch. If it needs one: orch mcp signin {name} --token"
        )
        if by_page and on and e.get("state") == "on":
            it["sign_in"] = "first"
    # ORCH-5410: the tools helpers do not get, as orch mcp list names them; a person's OK covers this list
    blocked = ", ".join(e.get("blocked_tools") or [])
    if blocked:
        it["blocked"] = blocked
    if e.get("state") in ("needs-ok", "waits", "bad-name"):
        it["waits"] = True  # ORCH-6733: no helper tool gets it yet, so its panel names none as seeing it
    if e.get("state") == "needs-ok":
        off = f" Blocked tools: {blocked}." if blocked else ""
        words, seen = _waits_for_ok(root, e)
        look = _look(
            "Waits for a person's OK",
            "Your relay admin shared this program. It runs here after your OK."
            if e.get("source") == "admin"
            else "Helpers get it after your OK.",
            words + off,
        )
        if seen:  # ORCH-6599: the page's Allow runs `orch mcp ok <name> --seen <version>`
            it["allow"] = {"server": name, "seen": seen}
        it["problems"].append(look["detail"])
        it["looks"].append(look)
    elif e.get("state") in ("waits", "bad-name"):
        look = _look(e.get("why") or "Not handed over", "Helpers do not get it yet.", "Fix it in .orch/mcp.json.")
        it["problems"].append(look["detail"])
        it["looks"].append(look)
    if not on or it.get("waits"):  # off here, or it waits: no helper tool gets it, so the row names none
        return
    got = [t for t, r in reach.items() if r == "yes"]
    partly = [f"{t} ({REACH_WORDS[r]})" for t, r in reach.items() if r == "version"]
    if got or partly:
        it["reach"] = ", ".join(got + partly)
    missing = [t for t, r in reach.items() if r == "no"]
    if missing:
        it["reach_not"] = ", ".join(missing) + ": " + REACH_WORDS["no"]


def _account_switch(root: Path, tools: list[str]) -> list[dict]:
    """One row per tool with account-wide connectors: the workspace switch (off by default, ORCH-4407)."""
    try:
        from orch import mcplist

        found, on = mcplist.account_tools(tools, root), mcplist.account_connectors(root) == "on"
    except Exception:  # noqa: BLE001
        return []
    if not found:
        return []
    a = found[0]  # one switch: the setting counts for every tool that has such connectors
    return [
        {
            "id": item_id("service", "account", ACCOUNT_SWITCH),
            "kind": "service",
            "name": f"{a['tool']} account connectors",
            "server": ACCOUNT_SWITCH,
            "where": "account",
            "from": f"In your {a['tool']} account",
            "on": on,
            "switch": "setting",
            "description": (
                f"Helpers here get the connectors of your {a['tool']} account ({a['label']})"
                if on
                else f"Off for helpers here ({a['label']}). Turn on only if this workspace needs them"
            ),
            "tools": {},
            "problems": [],
            "looks": [],
            "scope": PER_WORKSPACE,
        }
    ]


def check_hint(tool: dict) -> str:
    return f"Also finds the services in your {tool['label']} account. This may take a moment"


def _account_services(seen: dict, asker: dict | None, taken: set[str], off: bool = False) -> list[dict]:
    """Services of the person's account that no file has, as the last Check sign-in found them (ORCH-1819):
    read only from the cache, so a page load starts nothing. off: the workspace keeps account connectors out of
    helper runs (ORCH-4407), so none of them reaches a helper here."""
    label = (asker or {}).get("label") or seen.get("by")
    if not label:
        return []
    items = []
    for name in seen["account"]:
        if name in taken:
            continue
        st = seen["servers"][name]
        it = {
            "id": item_id("service", "account", name),
            "kind": "service",
            "name": signin.shown_name(name, asker),
            "server": name,
            "where": "account",
            "from": f"In your {label} account",
            "on": True,
            "switch": None,
            "manage_in": label,
            "description": f"In your {label} account",
            "tools": {},
            "problems": ["Needs a sign-in. " + signin.how(asker, name)] if st == "needs-sign-in" and not off else [],
            "looks": [_signin_look(asker, name)] if st == "needs-sign-in" and not off else [],
            "signin": signin.text(st, seen["checked_at"], asker, name),
            "signin_state": st,
            "actions": ["check"] if asker else [],
        }
        if off:
            it["on"] = False
            it["note"] = ACCOUNT_OFF
        if asker:
            it["check_hint"] = check_hint(asker)
        items.append(it)
    return items


PER_WORKSPACE = "This switch counts for this workspace only; your other workspaces keep their own"
ACCOUNT_SWITCH = "account-connectors"
ACCOUNT_SKILLS = "account-skills"


def _profiles(root: Path) -> dict:
    try:
        from orch import keystore

        got = keystore.read_profiles(root)
    except Exception:  # noqa: BLE001  no key store or a damaged profiles file: none (orch secret list says why)
        return {}
    return {n: p for n, p in got.items() if isinstance(n, str) and isinstance(p, dict)}


def _stored_keys(root: Path) -> list[dict]:
    """The keys in the key store here (names, types and sources, never a value); none when it cannot be read."""
    try:
        from orch import inventory

        return inventory.keys(root)
    except Exception:  # noqa: BLE001
        return []


def logins(root: Path) -> list[dict]:
    """One row per key profile (what helpers get: on = helpers may use it with any command, the switch of
    `orch secret profile agents-enable|agents-disable`, kept per workspace), then keys no profile uses."""
    keys = _stored_keys(root)
    kind = {"token": "Key", "password": "Password", "key-file": "Key file", "json": "Key file"}
    used: set[str] = set()
    items = []
    for name, prof in sorted(_profiles(root).items()):
        names = sorted(
            {v for sect in ("env", "files") if isinstance(prof.get(sect), dict) for v in prof[sect].values()}
        )
        used |= set(names)
        run = prof.get("run") if isinstance(prof.get("run"), list) else []
        prog = Path(str(run[0])).name if run else ""
        on = prof.get("agents_may_env") is True
        items.append(
            {
                "id": item_id("login", "workspace", name),
                "kind": "login",
                "name": name,
                "where": "workspace",
                "on": on,
                "switch": "profile",
                "description": "Uses " + (", ".join(names) or "no key") + ". Helpers never see the secret.",
                "off_means": (
                    f"Off: helpers can use it only through its own command ({prog})"
                    if prog
                    else "Off: helpers cannot use it; you still can"
                ),
                "on_means": "On: helpers may use it with any command",
                "scope": PER_WORKSPACE,
                "tools": {},
                "problems": [],
            }
        )
    try:
        from orch import cli_secret
    except Exception:  # noqa: BLE001  the stand-alone page without the orch package: keys stay locked
        cli_secret = None
    for k in keys:
        if k["name"] in used:
            continue
        it = {
            "id": item_id("login", "admin" if k["source"] == "admin" else "workspace", "key-" + k["name"]),
            "kind": "login",
            "name": k["name"],
            "where": "admin" if k["source"] == "admin" else "workspace",
            "on": False,
            "description": kind.get(k["type"], "Key") + ". Not given to helpers yet.",
            "tools": {},
            "problems": [],
        }
        prof = cli_secret.helper_profile_name(k["name"]) if cli_secret else None
        if prof is None or prof in _profiles(root):
            it["locked"] = "No key profile uses this key, so helpers cannot use it. A profile makes it usable"
        else:  # MGMT-137: one click makes its profile with helper use on, no terminal
            it.update(
                switch="key",
                profile=prof,
                on_means="On: helpers may use it with any command",
                off_means="Off: helpers cannot use it; you still can",
                scope=PER_WORKSPACE,
            )
        items.append(it)
    return items


def build(root: Path, account_home: Path | None = None) -> dict:
    from . import bin as skill_bin

    root = Path(root)
    if skill_bin.unfinished(root, account_home):  # ORCH-3843: the lock and the hashing only for a cut-off move
        with contextlib.suppress(Exception), skill_bin.locked(root, wait=1.0):  # it is finished or undone
            skill_bin.recover(root, account_home)  # first; while another change runs, the next look does it
    lg = logins(root)
    # `requires-logins` names a key; once a profile uses it, its row has the profile's name (google-sa-json), so
    # the stored keys count by their own names too
    known = {x["name"] for x in lg} | {k["name"] for k in _stored_keys(root)}
    data = {
        "schema": SCHEMA,
        "generated_at": now(),
        "tools": [t["label"] for t in _tools(root).values()],
        "skills": skills(root, account_home, known, {x["name"] for x in lg if x.get("switch") == "key"}),
        "instructions": instructions(root, account_home),
        "services": services(root, account_home),
        "services_checked_at": signin.read(root)["checked_at"],
        "logins": lg,
        "bin": skill_bin.rows(root, account_home),
    }
    _edit_offers(root, data)
    _needed_by(data)
    for it in data["skills"]:
        if "edit" not in it:  # no Edit button in its panel: the fix points at the file itself (ORCH-3741)
            for look in it.get("looks", []):
                if look["fix"].startswith(EDIT_FIX):
                    look["fix"] = "In its file, " + look["fix"][len(EDIT_FIX) :]
    for kind in ("skills", "instructions", "services", "logins"):
        for it in data[kind]:
            it["can_off"] = it.get("switch") is not None and "locked" not in it
            seen = [t for t, s in it.get("tools", {}).items() if s == "on"]
            it["can_delete"] = it["kind"] == "skill" and it["where"] in ("workspace", "mine") and not it.get("link")
            if not it["on"] and seen and "note" not in it and not it.get("off_for_all"):
                it["note"] = " and ".join(seen) + (" still sees it" if len(seen) == 1 else " still see it")
            it.setdefault("actions", [])
    return data


def _needed_by(data: dict) -> None:
    """A key row helpers cannot use yet names the skills that need it (their `requires-logins`, MGMT-137)."""
    rows = {it["name"]: it for it in data["logins"] if it.get("switch") == "key"}
    for sk in data["skills"]:
        for login in [p.strip() for p in (sk.get("fields", {}).get("requires-logins") or "").split(",")]:
            if login in rows:
                rows[login].setdefault("needed_by", []).append(sk["name"])
    for it in rows.values():
        if it.get("needed_by"):
            it["needed_by"] = list(dict.fromkeys(it["needed_by"]))
            # first: the list shows only the first sentence
            it["description"] = "Needed by " + ", ".join(it["needed_by"]) + ". " + it["description"]


NOT_EDITABLE = {
    "orch": "Comes with orch; orch keeps it up to date",
    "admin": "Shared by your admin; ask them to change it",
    "mine": "Editing your computer's own files comes in a later version",
    "space": "It is a file in the space's folder; change it there",
}


def orch_names(data: dict) -> set[str]:
    return {it["name"] for it in data["skills"] if it["where"] in ("orch", "admin")}


def _edit_offers(root: Path, data: dict) -> None:
    """Each skill and instruction file says whether Edit works ({"id", "mode"}) or why not ("edit_why")."""
    from . import edit

    offers = edit.offer(root, orch_names(data))
    for kind, key in (("skills", "skill"), ("instructions", "instructions")):
        for it in data[kind]:
            hit = (
                offers.get((key, it["name"] if key == "skill" else it.get("file", "")))
                if it["where"] == "workspace"
                else None
            )
            if hit and "id" in hit:
                it["edit"] = hit
            else:
                it["edit_why"] = (hit or {}).get("why") or NOT_EDITABLE.get(it["where"], "This cannot be edited here")


def find(root: Path, target: str, account_home: Path | None = None) -> dict:
    data = build(root, account_home)
    for kind in ("skills", "instructions", "services", "logins"):
        for it in data[kind]:
            if it["id"] == target:
                return it
    raise Refused("That item is not here any more. Reload the page and try again.")


def _relink(root: Path) -> None:
    """Let the core relink the skills, so the workspace's own skills reach every agent kind at once (ORCH-3309).
    A link the core cannot make is not this click's failure: `orch doctor` names it."""
    from orch import skills as core

    with contextlib.suppress(Exception):
        core.apply_agent_files(root)


def turn(root: Path, target: str, on: bool, account_home: Path | None = None, who: str = "") -> dict:
    """Turn one item off or on here. Returns {"item", "changed"}; refuses what cannot be switched."""
    it = find(root, target, account_home)
    if it.get("locked"):
        raise Refused(f"{it['name']}: {it['locked']}.")
    if it.get("switch") is None:
        raise Refused(f"{it['name']} cannot be turned off here.")
    tl = _tools(root)
    if it["kind"] == "skill" and it["switch"] == "linked":
        changed = switches.set_linked(root, it["name"], on)
    elif it["kind"] == "skill" and it["switch"] == "space":
        from orch import spacefolder

        changed = spacefolder.set_skill(root, it["space"], it["name"], on, who or "you")
    elif it["kind"] == "skill" and it["switch"] == "setting":
        from orch import ownskills

        changed = ownskills.turn(root, it.get("plugin"), on)  # no plugin: the account's skills
    elif it["kind"] == "skill" and it["where"] == "mine" and _own_switch(root, it, on):
        changed = True
    elif it["kind"] == "skill":
        changed = False
        for n, t in tl.items():
            if _fmt(t) == "json" and t["label"] in it["tools"] and isinstance(t["switches"].get("skill"), dict):
                changed = jsonswitch.set_entry(root, n, t, "skill", it["name"], on) or changed
        _relink(root)
    elif it["kind"] == "service" and it["switch"] == "setting":
        from orch import mcplist

        changed = (mcplist.account_connectors(root) == "on") != on
        mcplist.set_account_connectors(root, "on" if on else "off")
    elif it["kind"] == "service":
        changed = _turn_service(root, tl, it, on)
    elif it["kind"] == "login" and it["switch"] == "key":
        if not on:
            return {"item": it, "changed": False}  # not given to helpers: already off
        from orch import cli_secret

        made = cli_secret.let_helpers_use_key(root, it["name"], who, it.get("needed_by", []))
        return {"item": find(root, item_id("login", "workspace", made["profile"]), account_home), "changed": True}
    elif it["kind"] == "login":
        from orch import cli_secret

        changed = cli_secret.set_agents(root, it["name"], on, who)
    elif it["kind"] == "instructions" and it["where"] == "mine" and it.get("tool") in tl:
        t = tl[it["tool"]]
        path = toolsdata.fill(t["switches"]["rules"]["file"], _home(account_home))
        changed = jsonswitch.set_entry(root, it["tool"], t, "rules", path, on)
    else:
        raise Refused(f"{it['name']} cannot be turned off here.")
    return {"item": find(root, target, account_home), "changed": changed}


def _own_switch(root: Path, it: dict, on: bool) -> bool:
    """A skill of this computer while the workspace has personal skills off: its name on or off the workspace's
    list (ORCH-4715). On: a line orch wrote earlier in the tool's own settings goes too. False: not such a case,
    the tool's own switch does it."""
    from orch import ownskills

    mine = [t for t in _tools(root).values() if t.get("personal_skills") and t["label"] in it["tools"]]
    if not mine or ownskills.value(root) == "on" or it["name"] in ownskills.workspace_names(root):
        return False
    if on:
        for n, t in _tools(root).items():
            if _fmt(t) == "json" and t["label"] in it["tools"] and isinstance(t["switches"].get("skill"), dict):
                jsonswitch.set_entry(root, n, t, "skill", it["name"], True)
    ownskills.turn(root, it["name"], on)
    return True


def _turn_service(root: Path, tl: dict, it: dict, on: bool) -> bool:
    """Every tool's switch for one service: the TOML ones first (the files most likely to refuse), then the JSON
    ones; a refusal puts back what was already changed, so a refused click changes nothing."""
    done: list[tuple[str, dict]] = []
    changed = False
    marks = _on_orch_list(root, it)
    if marks and on:  # on first: a refusal below leaves it off; off last: a refused click changes nothing
        changed = _mark(root, it["server"], False)
    order = sorted(tl.items(), key=lambda nt: _fmt(nt[1]) != "toml")
    try:
        for n, t in order:
            spec = t["switches"].get("service")
            if not isinstance(spec, dict) or t["label"] not in it["tools"]:
                continue
            if _fmt(t) == "toml":
                if "tool_limit" in it and it["tool_limit"].startswith(t["label"] + " "):
                    continue
                c = tomlswitch.set_table(root, n, t, it["server"], on)
            else:
                c = jsonswitch.set_entry(root, n, t, "service", jsonswitch.render(spec, it["server"]), on)
            if c:
                done.append((n, t))
            changed = c or changed
    except Refused:
        for n, t in done:
            with contextlib.suppress(Refused, OSError):
                if _fmt(t) == "toml":
                    tomlswitch.set_table(root, n, t, it["server"], not on)
                else:
                    spec = t["switches"]["service"]
                    jsonswitch.set_entry(root, n, t, "service", jsonswitch.render(spec, it["server"]), not on)
        if marks and on and changed:
            _mark(root, it["server"], True)
        raise
    if marks and not on:
        changed = _mark(root, it["server"], True) or changed
    return changed


def _on_orch_list(root: Path, it: dict) -> bool:
    """True for a server of orch's own list that helpers get or that is off here (not one that waits)."""
    from orch import mcplist

    return any(
        e["name"] == it["server"]
        and WHERE_OF_SOURCE.get(e["source"]) == it.get("where")
        and e["state"] in ("on", "off")
        for e in mcplist.entries(root)
    )


def _mark(root: Path, server: str, off: bool) -> bool:
    """orch's own "off here" mark for one server of its list (ORCH-5364): the handover leaves it out for every
    helper tool, whatever switch the tool has itself."""
    from orch import mcplist

    return mcplist.set_off(root, server, off)


def act(root: Path, verb: str, target: str, account_home: Path | None = None) -> dict:
    """The page's other clicks: remove / restore a shared skill, check the services' sign-in."""
    it = find(root, target, account_home)
    if verb not in it.get("actions", []):
        raise Refused(f"{it['name']}: that is not possible here.")
    if verb == "remove":
        changed = shared.remove(root, it["name"])
        text = f"{it['name']} is removed from this workspace. Relay updates no longer bring it back."
    elif verb == "restore":
        text, changed = shared.restore(root, it["name"]), True
    else:
        check = signin.checker(_tools(root))
        if not check:
            raise Refused("No helper tool here can report the sign-in state.")
        names = [i["server"] for i in services(root, account_home) if i["where"] != "account"]
        doc = signin.check(root, now(), check[1], names)
        changed = True
        text = f"Checked {len(doc['servers'])} services with {check[1]['label']}."
        if doc["account"]:
            text += f" {len(doc['account'])} of them are in your {check[1]['label']} account."
    try:
        after = find(root, target, account_home)
    except Refused:
        after = {**it, "gone": True}
    return {"item": after, "changed": changed, "next": text}


def delete(root: Path, target: str, who: str, account_home: Path | None = None) -> dict:
    """Move one workspace or computer skill into its bin. Returns {"item", "bin"}."""
    from . import bin as skill_bin

    it = find(root, target, account_home)
    if not it.get("can_delete"):
        why = (
            "it is a link to somewhere else"
            if it.get("link")
            else "only this workspace's and your computer's skills can"
        )
        raise Refused(f"{it['name']} cannot be deleted here: {why}.")
    with skill_bin.locked(root):
        skill_bin.recover(root, account_home)
        row = skill_bin.delete(root, it["where"], it["name"], who, account_home)
    _relink(root)  # orch's link to the deleted folder goes
    return {"item": it, "bin": row}


def restore(root: Path, target: str, who: str, account_home: Path | None = None) -> dict:
    """Put one bin entry back where it was (a removed shared skill comes back through act "restore")."""
    from . import bin as skill_bin

    with skill_bin.locked(root):
        skill_bin.recover(root, account_home)
        back = skill_bin.restore(root, target, who, account_home)
    _relink(root)
    return {"item": {"id": target, "name": back["name"]}, "restored": back}


def new_skill(root: Path, name: str, owner: str, account_home: Path | None = None) -> dict:
    from . import bin as skill_bin

    taken = {it["name"] for it in skills(root, account_home)}
    with skill_bin.locked(root):
        skill_bin.new_skill(root, name, owner, taken)
    _relink(root)  # agents with their own skills folder see the new skill too
    return {"item": find(root, item_id("skill", "workspace", name), account_home)}

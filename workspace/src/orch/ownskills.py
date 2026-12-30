"""The person's own skills in helper runs (ORCH-4715): `workspace.personal_skills`.

A person's own skills are the ones in the agent tool's skill folder of this computer, and the ones the tool
brings from its signed-in account. In a workspace several people share they cost every helper tokens and show
one person's topics to the others, so they are off there from the moment the second person is added; a person
turns single ones on (the skill's own switch) or all of them (`orch config set workspace.personal_skills on`).

Nothing changes for a workspace that never had the setting, shared or not: no entry = everything is there.
Kept per machine in the orch home (like workspace.account_connectors), so no file in the folder decides it:

    no entry                               every own skill is there, as the tool does it by itself
    "on"                                   the same, and a person said so: it stays when others are added
    {"on": ["<name>", ...], "account": x}  off, but for these names (account true: the account's too)

Only helper runs are changed, through the settings orch gives the tool at its start (adapter
`personal_skills`). A session a person starts by hand keeps everything. A tool without such settings still
sees them.
"""

from __future__ import annotations

from pathlib import Path

from orch.errors import Refused

SETTING = "personal_skills"
CHOICES = ("on", "off")


def _state(root: Path | None) -> dict | None:
    from orch import config

    v = config._copies_get(root, SETTING)
    if not isinstance(v, dict):
        return None
    on = v.get("on")
    names = [n for n in on if isinstance(n, str)] if isinstance(on, list) else []
    return {"on": names, "account": v.get("account") is True}


def value(root: Path | None) -> str:
    return "on" if _state(root) is None else "off"


def set_value(root: Path, choice: str) -> str:
    """off: own skills are off here but for the ones a person turns on (off again keeps those). on: all."""
    from orch import config

    v = (choice or "").strip().lower()
    if v not in CHOICES:
        raise Refused("Use off (helpers here get no personal skills) or on (they get them).")
    if v == "on":
        config._copies_set(root, SETTING, "on")  # said by a person: adding someone later does not change it
    elif _state(root) is None:
        config._copies_set(root, SETTING, {"on": [], "account": False})
    return v


def default_off(root: Path) -> bool:
    """The workspace got its second person: off, unless a person chose already. True: turned off now."""
    from orch import config

    if config._copies_get(root, SETTING) is not None:
        return False
    set_value(root, "off")
    return True


def is_on(root: Path | None, name: str) -> bool:
    st = _state(root)
    return st is None or name in st["on"]


def account_on(root: Path | None) -> bool:
    st = _state(root)
    return st is None or st["account"]


def turn(root: Path, name: str | None, on: bool) -> bool:
    """One own skill (name None: the account's) on or off while the setting is off. True when it changed."""
    from orch import config

    st = _state(root)
    if st is None:
        return False
    if name is None:
        changed, st["account"] = st["account"] != on, on
    else:
        changed = (name in st["on"]) != on
        st["on"] = sorted({*st["on"], name} if on else {*st["on"]} - {name})
    if changed:
        config._copies_set(root, SETTING, st)
    return changed


def _names(folder: Path) -> set[str]:
    try:
        return {p.name for p in folder.iterdir() if not p.name.startswith(".") and (p / "SKILL.md").is_file()}
    except OSError:
        return set()


def workspace_names(root: Path) -> set[str]:
    """Names this workspace has itself (its own, shared and orch's skills). The tools switch a skill by name
    only, so an own skill of the same name stays: turning it off would hide the workspace's one too."""
    from orch import skills

    root = Path(root)
    places = (".agents/skills", ".orch/harness/skills", *skills._skills_link_paths())
    return set().union(*(_names(root / p) for p in places))


def off_settings(adapter: dict, root: Path | None) -> dict:
    """The start settings that keep the own skills out of one helper run, {} when nothing is off or the tool
    has no such settings."""
    from orch.home import personal_home

    spec = adapter.get("personal_skills")
    st = _state(root)
    if not isinstance(spec, dict) or st is None:
        return {}
    out = {} if st["account"] else dict(spec.get("account_off") or {})
    home = str(personal_home())
    mine = set().union(*(_names(Path(d.replace("{home}", home))) for d in spec["folders"]))
    names = sorted(mine - set(st["on"]) - workspace_names(root))
    if names:
        out[spec["each"]["key"]] = {n: spec["each"]["off"] for n in names}
    return out

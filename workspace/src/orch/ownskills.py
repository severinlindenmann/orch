"""The person's own skills in helper runs (ORCH-4715): `workspace.personal_skills`.

A person's own skills are the ones in the agent tool's skill folder of this computer, the ones of the
plugins the person installed in the tool (ORCH-7070), and the ones the tool brings from its signed-in
account. In a workspace several people share they cost every helper tokens and show one person's topics to
the others: a person turns them off there (`... personal_skills off`), and then turns single ones on (the
skill's own switch) or all of them (`orch config set workspace.personal_skills on`).

Nothing changes for a workspace that never had the setting, shared or not: no entry = everything is there.
Kept per machine in the orch home (like workspace.account_connectors), so no file in the folder decides it:

    no entry                               every own skill is there, as the tool does it by itself
    "on"                                   the same, and a person said so
    {"on": ["<name>", ...], "account": x}  off, but for these names (account true: the account's too)

Only helper runs are changed, through the settings orch gives the tool at its start (adapter
`personal_skills`). A session a person starts by hand keeps everything. A tool without such settings still
sees them.

Plugins: the tool turns only a whole plugin off, so a plugin that brings skills or commands is off or on as
one (its id "<plugin>@<marketplace>" on the list). A plugin that brings neither stays. One the workspace's
own team settings turn on is the workspace's and stays. Off also takes the plugin's hooks and agents; its
connected services are handed to the run by themselves where the run had them (`plugin_servers`,
workspace.tool_mcp on).
"""

from __future__ import annotations

import json
import os
import re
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
        config._copies_set(root, SETTING, "on")
    elif _state(root) is None:
        config._copies_set(root, SETTING, {"on": [], "account": False})
    return v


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
    gone = _plugins_off(spec, root, st)
    if gone:
        out[spec["plugins"]["key"]] = {p["id"]: False for p in gone}
    return out


def _json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _table(doc: dict, key: str) -> dict:
    v = doc.get(key)
    return v if isinstance(v, dict) else {}


def _tool_homes(spec: dict) -> list[Path]:
    """Every folder the tool may keep its settings in here: its usual one, the one named by its variable, and
    the ones of other subscriptions (a run may be started on any of them)."""
    from orch.home import personal_home

    home = str(personal_home())
    env = os.environ.get(spec.get("home_env") or "")
    out = [Path(env)] if env else []
    for pattern in spec.get("homes") or []:
        text = pattern.replace("{home}", home)
        if text.endswith("/*"):
            base = Path(text[:-2])
            try:
                out += sorted(p for p in base.iterdir() if p.is_dir())
            except OSError:
                continue
        else:
            out.append(Path(text))
    return out


def _skill_names(base: Path, manifests: list[str]) -> list[str]:
    """The skills and commands one plugin folder brings (its usual folders and those its manifest names)."""
    manifest: dict = {}
    for m in manifests:
        manifest = _json(base / m)
        if manifest:
            break

    def inside(p: Path) -> bool:
        return p.resolve().is_relative_to(base.resolve())

    def places(key: str) -> list[Path]:
        v = manifest.get(key)
        more = [v] if isinstance(v, str) else v if isinstance(v, list) else []
        named = [base / x for x in more if isinstance(x, str)]
        if isinstance(v, dict):  # commands given as {name: ...}
            named += [base / "commands" / f"{n}.md" for n in v]
        return [base / key, *(x for x in named if inside(x))]

    found: set[str] = set()
    try:
        if (base / "SKILL.md").is_file():
            found.add(base.name)
        for p in places("skills"):
            if (p / "SKILL.md").is_file():
                found.add(p.name)
            elif p.is_dir():
                found |= _names(p)
        for p in places("commands"):
            if p.is_file() and p.suffix == ".md":
                found.add(p.stem)
            elif p.is_dir():
                found |= {f.stem for f in p.rglob("*.md")}
        if isinstance(manifest.get("commands"), dict):
            found |= {str(n) for n in manifest["commands"]}
    except OSError:
        pass
    return sorted(found)


def plugins(adapter: dict, root: Path) -> list[dict]:
    """The plugins with skills or commands the person installed in the tool: [{"id", "name", "folder",
    "data", "skills", "enabled"}]. A plugin the workspace's team settings turn on is the workspace's own
    and is not one of them, nor is one installed for another folder only. enabled: the tool's settings
    have it on."""
    spec = (adapter.get("personal_skills") or {}).get("plugins")
    if not isinstance(spec, dict):
        return []
    team = _table(_json(Path(root) / spec["team_settings"]), spec["key"]) if spec.get("team_settings") else {}
    out: dict[str, dict] = {}
    homes = _tool_homes(spec)
    files = [h / spec.get("settings", "") for h in homes]
    files += [Path(root) / spec[k] for k in ("team_settings", "local_settings") if spec.get(k)]
    said: dict = {}  # on or off in the tool's settings: one "off" anywhere counts as off
    for f in files:
        for key, on in _table(_json(f), spec["key"]).items():
            said[key] = on is True and said.get(key, True)
    for home in homes:
        for key, installs in _table(_json(home / spec["installed"]), "plugins").items():
            if key in out or team.get(key) is True or not isinstance(installs, list):
                continue
            for inst in installs:
                path = inst.get("installPath") if isinstance(inst, dict) else None
                if not isinstance(path, str):
                    continue
                if inst.get("scope") not in (None, "user") and inst.get("projectPath") != str(
                    Path(root).resolve()
                ):
                    continue
                names = _skill_names(Path(path), spec.get("manifests") or [])
                if names:
                    data = home / spec.get("data", "") / re.sub(r"[^A-Za-z0-9_-]", "-", key)
                    out[key] = {
                        "id": key,
                        "name": key.split("@")[0],
                        "folder": Path(path),
                        "data": data,
                        "skills": names,
                        "enabled": said.get(key) is True,
                    }
                    break
    return [out[k] for k in sorted(out)]


def _plugins_off(spec: dict, root: Path, st: dict) -> list[dict]:
    if not isinstance(spec.get("plugins"), dict):
        return []
    return [p for p in plugins({"personal_skills": spec}, root) if p["id"] not in st["on"]]


def _filled(x, words: dict[str, str]):
    """`x` with every word replaced in its texts, however deep."""
    if isinstance(x, str):
        for k, v in words.items():
            x = x.replace(k, v)
        return x
    if isinstance(x, list):
        return [_filled(i, words) for i in x]
    return {k: _filled(v, words) for k, v in x.items()} if isinstance(x, dict) else x


def plugin_servers(adapter: dict, root: Path | None) -> dict[str, dict]:
    """The connected services of the plugins `off_settings` turns off, with the plugin's own folders filled
    in: the tool would start them with the plugin, so a run that may use the tool's own services gets them by
    themselves. Named "plugin_<plugin>_<server>": their tools keep the names they have inside the plugin, so a
    rule written for them still holds and no server of the same name is replaced."""
    from orch import inventory

    spec = adapter.get("personal_skills")
    st = _state(root)
    if not isinstance(spec, dict) or st is None:
        return {}
    out: dict[str, dict] = {}
    for p in (p for p in _plugins_off(spec, root, st) if p["enabled"]):  # off in the tool: never started
        named = (("folder_word", p["folder"]), ("data_word", p["data"]))
        words = {spec["plugins"][k]: str(v) for k, v in named if spec["plugins"].get(k)}

        for name, server in inventory._plugin_folder_servers(p["folder"], spec["plugins"]).items():
            if isinstance(server, dict):
                own = re.sub(r"[^A-Za-z0-9_-]", "_", f"plugin_{p['name']}_{name}")  # the tool's own spelling
                out.setdefault(own, _filled(server, words))
    return out

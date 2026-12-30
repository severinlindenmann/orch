"""Read-only inventory of skills, connections and keys (contracts/inventory.md, schema inventory.schema.json).

Three sources, winner first on one name: workspace (.orch/mcp.json), admin (the relay refresh record in the
guarded orch home, `<orch home>/keys/<ws>/connections.json`), harness (the agent tool's own settings, where
agents/connections.json says they are; read only, never changed). Anything unproven is workspace (P1).

Names only: no key, env value, header, URL path/query or argument is ever kept. A connection shows the
program's base name or the http host. Only the version is a hash of the server object
(without env and headers).
Reference functions: inv_conn_version, inv_winners, inv_classify, inv_allowed in contracts/validate.py
(vectors/inventory-v1.json).
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from orch import addons, agentsdata, config
from orch.home import leaves_test_home, personal_home

ORDER = ["workspace", "admin", "harness"]
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
COMMAND_RE = re.compile(r"^[A-Za-z0-9_.+@-]{1,64}$")
HOST_RE = re.compile(r"^[a-z0-9.-]{1,253}(:[0-9]{1,5})?$")
PROFILE_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
LABEL_RE = re.compile(r"^[^\x00-\x1f\x7f<>]{1,64}$")
MAX_BYTES = 32 * 1024 * 1024
SKILL_MAX_FILES = 2000  # a skill folder with more files is not listed (it is not a skill)


# --- small readers: a missing, unreadable or odd file means "nothing there" ---


def _read(path: Path, fmt: str = "json"):
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
        return tomllib.loads(text) if fmt == "toml" else json.loads(text)
    except (OSError, ValueError, UnicodeDecodeError):  # JSONDecodeError and TOMLDecodeError are ValueErrors
        return None


def _dig(doc, path: list[str]) -> dict:
    for key in path:
        if not isinstance(doc, dict):
            return {}
        doc = doc.get(key)
    return doc if isinstance(doc, dict) else {}


def conn_version(server: dict) -> str:
    """Same as inv_conn_version: env and headers are dropped before hashing and never shown."""
    clean = {k: v for k, v in server.items() if k not in ("env", "headers")}
    blob = json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(blob).hexdigest()


def classify(
    name: str,
    version: str,
    *,
    from_harness_settings: bool,
    refresh_items,
    shipped=None,
    marketplace_index=None,
) -> str:
    """Same as inv_classify (a connection is in practice never builtin or marketplace)."""
    if from_harness_settings:
        return "harness"
    if [name, version] in [list(i) for i in refresh_items]:
        return "admin"
    if (shipped or {}).get(name) == version:
        return "builtin"
    if (marketplace_index or {}).get(name) == version:
        return "marketplace"
    return "workspace"


def winners(entries: list[dict]) -> dict[str, str]:
    """Same as inv_winners for connections: the best source per name."""
    best: dict[str, str] = {}
    for e in entries:
        source = e["source"] if e["source"] in ORDER else "workspace"
        if e["name"] not in best or ORDER.index(source) < ORDER.index(best[e["name"]]):
            best[e["name"]] = source
    return dict(sorted(best.items()))


# --- one server object -> the shown facts ---


def _program(server: dict) -> str | None:
    """Base name of the program only (stdio): never its arguments."""
    cmd = server.get("command")
    if isinstance(cmd, list):
        cmd = cmd[0] if cmd else None
    if not isinstance(cmd, str) or not cmd.strip():
        return None
    base = re.split(r"[\\/]", cmd.strip())[-1]
    return base if COMMAND_RE.match(base) else None


def _host(server: dict) -> str | None:
    """Host (and port) of an http connection: never path, query or credentials."""
    url = server.get("url")
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if ":" in host:  # an IPv6 literal does not fit the host pattern; show nothing
        return None
    host = f"{host}:{port}" if port else host
    return host if HOST_RE.match(host) else None


def _entry(name: str, server, source: str) -> dict | None:
    if not NAME_RE.match(name or "") or not isinstance(server, dict):
        return None
    http = isinstance(server.get("url"), str) and "command" not in server
    profile, label = server.get("profile"), server.get("label")
    actions = server.get("actions")
    return {
        "name": name,
        "source": source,
        "transport": "http" if http else "stdio",
        "command": None if http else _program(server),
        "host": _host(server) if http else None,
        "profile": profile if isinstance(profile, str) and PROFILE_RE.match(profile) else None,
        "label": label if isinstance(label, str) and LABEL_RE.match(label) else None,
        "version": conn_version(server),
        "_actions": [a for a in actions if isinstance(a, str) and NAME_RE.match(a)]
        if isinstance(actions, list)
        else [],
    }


# --- the three sources ---


def workspace_servers(root: Path) -> dict[str, dict]:
    """.orch/mcp.json servers (orch.mcp/1). Only servers of the right shape; a bad file means no entries."""
    doc = _read(root / ".orch" / "mcp.json")
    if not isinstance(doc, dict) or doc.get("schema") != "orch.mcp/1":
        return {}
    return {k: v for k, v in _dig(doc, ["servers"]).items() if isinstance(v, dict)}


def workspace_allow(root: Path) -> dict:
    doc = _read(root / ".orch" / "mcp.json")
    return _dig(doc, ["allow"]) if isinstance(doc, dict) else {}


def admin_servers(root: Path, orch_home: Path | None = None) -> dict[str, dict]:
    """The last relay refresh as recorded by the core: `<orch home>/keys/<ws>/connections.json`,
    {"mcpServers": {"<name>": {command|url, profile?, label?, actions?[names]}}} (local-files.md, Refresh).
    Missing, no workspace id or a bad file: no admin entries."""
    wid = addons.workspace_id(root)
    if not wid:
        return {}
    home = addons.home(root) if orch_home is None else orch_home
    doc = _read(home / "keys" / wid / "connections.json")
    return {k: v for k, v in _dig(doc, ["mcpServers"]).items() if isinstance(v, dict)}


def _mcp_table(doc) -> dict:
    """A plugin's server file: {"mcpServers": {...}} or the servers right at the top."""
    if not isinstance(doc, dict):
        return {}
    if "mcpServers" in doc:
        return _dig(doc, ["mcpServers"])
    return {k: v for k, v in doc.items() if isinstance(v, dict) and ("command" in v or "url" in v)}


def _plugin_folder_servers(base: Path, spec: dict) -> dict[str, dict]:
    """The servers one plugin folder names: the first manifest's mcpServers (a table or file names in the
    folder), then its servers file."""
    out: dict[str, dict] = {}
    inside = base.resolve()

    def in_folder(rel: str):
        target = (base / rel).resolve()
        return _read(target) if inside in target.parents else None

    for manifest in spec.get("manifests", []):
        doc = _read(base / manifest)
        if not isinstance(doc, dict) or "mcpServers" not in doc:
            continue
        declared = doc["mcpServers"]
        for part in declared if isinstance(declared, list) else [declared]:
            if isinstance(part, str):
                part = _mcp_table(in_folder(part))
            if isinstance(part, dict):
                for name, server in part.items():
                    out.setdefault(name, server)
        break
    servers_file = spec.get("servers_file")
    if isinstance(servers_file, str) and servers_file:
        for name, server in _mcp_table(in_folder(servers_file)).items():
            out.setdefault(name, server)
    return out


def _plugin_servers(spec: dict, fill, folder: str) -> dict[str, dict]:
    """Servers of the enabled plugins (ORCH-1819): enabledPlugins -> installed_plugins.json installPath ->
    the plugin's own files. Files only; a plugin installed for another folder is left out."""
    enabled = _dig(_read(Path(fill(spec["enabled"]))), ["enabledPlugins"])
    installed = _dig(_read(Path(fill(spec["installed"]))), ["plugins"])
    out: dict[str, dict] = {}
    for key, on in enabled.items():
        installs = installed.get(key) if on is True else None
        for inst in installs if isinstance(installs, list) else []:
            if not isinstance(inst, dict) or not isinstance(inst.get("installPath"), str):
                continue
            if inst.get("scope") not in (None, "user") and inst.get("projectPath") != folder:
                continue
            for name, server in _plugin_folder_servers(Path(inst["installPath"]), spec).items():
                out.setdefault(name, server)
            break
    return out


def _harness(root: Path, account_home: Path | None) -> dict[str, tuple[dict, str | None]]:
    """{name: (server, manage_in)}: manage_in names the tool that turns it on or off (None: orch can)."""
    home = personal_home() if account_home is None else account_home
    folder = str(root.resolve())

    def fill(text: str) -> str:
        return text.replace("{home}", str(home)).replace("{folder}", folder)

    out: dict[str, tuple[dict, str | None]] = {}
    for adapter in agentsdata.load()["adapters"].values():
        for loc in adapter.get("mcp_settings", []):
            if "plugins" in loc:
                found = _plugin_servers(loc["plugins"], fill, folder)
            else:
                keys = [folder if k == "{folder}" else k for k in loc["path"]]
                found = _dig(_read(Path(fill(loc["file"])), loc["format"]), keys)
            for name, server in found.items():
                out.setdefault(name, (server, loc.get("manage_in")))
    return out


def harness_servers(root: Path, account_home: Path | None = None) -> dict[str, dict]:
    """Connections the agent tool itself lists, read only; places from agents/connections.json."""
    return {name: server for name, (server, _) in _harness(Path(root), account_home).items()}


def harness_manage_in(root: Path, account_home: Path | None = None) -> dict[str, str]:
    """{name: tool label} of the tool's servers that only that tool turns on or off (plugins, Copilot CLI)."""
    return {name: m for name, (_, m) in _harness(Path(root), account_home).items() if m}


def _grants(root: Path, orch_home: Path) -> dict:
    """[conn.allow] grants from config.toml, by connection name."""
    return config.conn_grants(root)


def _expand(x, actions: set[str]) -> set[str]:
    return set(actions) if x == "*" else {a for a in (x if isinstance(x, list) else []) if isinstance(a, str)}


def allowed(entry, grant, actions: list[str]) -> list[str]:
    """Same as inv_allowed: a file entry counts only with a matching proof-made grant."""
    if entry is None or grant is None:
        return []
    known = set(actions)
    return sorted(_expand(entry, known) & _expand(grant, known) & known)


def _profile_state(root: Path, orch_home: Path, profile: str | None) -> str:
    """missing-key when the profile (or a key it names) is not in the key folder; else not-started
    (this slice does not see use, only the files)."""
    if not profile:
        return "not-started"
    wid = addons.workspace_id(root)
    base = orch_home / "keys" / wid if wid else None
    prof = _dig(_read(base / "profiles.toml", "toml"), ["profile", profile]) if base else {}
    if not prof:
        return "missing-key"
    keys = _dig(_read(base / "keys.json"), ["keys"])
    for field in ("env", "files"):
        names = prof.get(field)
        if isinstance(names, dict) and any(v not in keys for v in names.values()):
            return "missing-key"
    return "not-started"


# --- the list ---


def connections(root: Path, *, orch_home: Path | None = None, account_home: Path | None = None, grants=None):
    """(items, also_from). items = schema `connection` objects of every source, sorted by name then source;
    the winner of a name has shadowed false, the others true. also_from = {name: [other sources]}."""
    root = Path(root)
    home = addons.home(root) if orch_home is None else orch_home
    admin = admin_servers(root, home)
    refresh = [(n, conn_version(s)) for n, s in admin.items()]
    found: list[dict] = []
    for name, server in workspace_servers(root).items():
        # name and version of a refresh item = that item (P1: otherwise workspace)
        src = classify(name, conn_version(server), from_harness_settings=False, refresh_items=refresh)
        found.append(("admin" if src == "admin" else "workspace", name, server))
    seen = {(s, n, conn_version(sv)) for s, n, sv in found}
    for name, server in admin.items():
        if ("admin", name, conn_version(server)) not in seen:
            found.append(("admin", name, server))
    for name, server in harness_servers(root, account_home).items():
        found.append(("harness", name, server))

    file_allow, grants = workspace_allow(root), (_grants if grants is None else grants)(root, home)
    entries = []
    for source, name, server in found:
        e = _entry(name, server, source)
        if e:
            if e["source"] not in ORDER:
                e["source"] = "workspace"
            entries.append(e)
    entries.sort(
        key=lambda e: (e["name"], ORDER.index(e["source"]))
    )  # stable: discovery order within a source
    win = winners(entries)
    items, also, first = [], {}, set()
    for e in entries:
        name = e["name"]
        entry, grant = file_allow.get(name), grants.get(name)
        # names from the allow list and the grant follow the same rule as names a server lists (inventory.md):
        # one odd name (`["*"]` for "*", `files:read`) must not make the whole item invalid for its readers
        named = {a for a in _expand(entry, set()) | _expand(grant, set()) if NAME_RE.match(a)}
        known = sorted(set(e.pop("_actions")) or named)
        ok = set(allowed(entry, grant, known))
        is_win = name not in first
        first.add(name)
        if not is_win and e["source"] != win[name] and e["source"] not in also.setdefault(name, []):
            also[name].append(e["source"])
        item = {
            "name": name,
            "source": e["source"],
            "transport": e["transport"],
            "command": e["command"],
            "host": e["host"],
            "profile": e["profile"],
            "actions": [{"name": a, "allowed": a in ok} for a in known],
            "allow_all": entry == "*" and grant == "*",
            "state": "unknown" if e["source"] == "harness" else _profile_state(root, home, e["profile"]),
            "shadowed": not is_win,
            "version": e["version"],
        }
        if e["label"]:
            item["label"] = e["label"]
        items.append(item)
    return items, also


# --- skills (ORCH-416) ---


def skill_version(folder: Path) -> str | None:
    """Same as inv_skill_version: every file under the folder by relative POSIX path (UTF-8 byte order), names
    starting with "." and symlinks skipped. None when the folder cannot be read or is too big."""
    files: list[tuple[bytes, Path]] = []
    stack = [(folder, "")]
    try:
        while stack:
            here, rel = stack.pop()
            for entry in here.iterdir():
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                path = f"{rel}{entry.name}"
                if entry.is_dir():
                    stack.append((entry, path + "/"))
                elif entry.is_file():
                    files.append((path.encode(), entry))
                if len(files) > SKILL_MAX_FILES:
                    return None
        h = hashlib.sha256()
        for path, entry in sorted(files, key=lambda f: f[0]):
            if entry.stat().st_size > MAX_BYTES:
                return None
            h.update(path + b"\0" + hashlib.sha256(entry.read_bytes()).hexdigest().encode() + b"\n")
    except OSError:
        return None
    return "sha256:" + h.hexdigest()


def _skill_folders(base: Path, inside: Path | None = None) -> dict[str, Path]:
    """Sub-folders of base that hold a SKILL.md, by name. With inside, a folder that leads out of it (a link
    out of the workspace) is left out."""
    out: dict[str, Path] = {}
    try:
        entries = sorted(base.iterdir(), key=lambda e: e.name)
    except OSError:
        return out
    for entry in entries:
        if not NAME_RE.match(entry.name):
            continue
        try:
            real = entry.resolve()
            if inside is not None and inside.resolve() not in real.parents:
                continue
            if real.is_dir() and (real / "SKILL.md").is_file():
                out[entry.name] = real
        except OSError:
            continue
    return out


def harness_skill_dirs(account_home: Path | None = None) -> list[Path]:
    """The agent tools' own skill folders of the account (agents/connections.json skill_dirs), read only."""
    home = personal_home() if account_home is None else account_home
    dirs: list[Path] = []
    for adapter in agentsdata.load()["adapters"].values():
        for loc in adapter.get("skill_dirs", []):
            path = Path(loc.replace("{home}", str(home)))
            if path not in dirs and not (account_home is None and leaves_test_home(path)):
                dirs.append(path)
    return dirs


def skills(root: Path, *, account_home: Path | None = None) -> list[dict]:
    """Schema `skill` objects: the workspace's .agents/skills (source workspace; unproven = workspace, P1) and
    the agent tools' own skill folders (source harness). Both entries of one name are listed; the harness one
    is shadowed by the workspace one. Names and content hashes only."""
    root = Path(root)
    found: list[tuple[str, str, Path]] = []
    for name, folder in _skill_folders(root / ".agents" / "skills", inside=root).items():
        found.append(("workspace", name, folder))
    for base in harness_skill_dirs(account_home):
        for name, folder in _skill_folders(base).items():
            found.append(("harness", name, folder))
    items, first = [], set()
    for source, name, folder in found:  # workspace first, so the first of a name wins
        version = skill_version(folder)
        if version is None:
            continue
        items.append({"name": name, "source": source, "version": version, "shadowed": name in first})
        first.add(name)
    return sorted(items, key=lambda i: (i["name"], i["source"] != "workspace"))


def keys(root: Path) -> list[dict]:
    """Schema `key` objects from the key store: name, type and source, never a value. Damaged store: none."""
    from orch import keystore
    from orch.errors import Refused

    try:
        listed = keystore.list_keys(Path(root))
    except (
        Refused,
        OSError,
        ValueError,
    ):  # a damaged key store lists nothing here; orch secret list says why
        return []
    out, seen = [], set()
    for k in listed:
        entry = (k.get("name"), k.get("type"), k.get("source"))
        if (
            entry not in seen
            and isinstance(entry[0], str)
            and NAME_RE.match(entry[0])
            and entry[1] in keystore.TYPES
            and entry[2] in ("workspace", "admin")
        ):
            seen.add(entry)
            out.append({"name": entry[0], "type": entry[1], "source": entry[2]})
    return out


def document(
    root: Path, generated_at: str, *, orch_home: Path | None = None, account_home: Path | None = None
):
    """The `orch.inventory/1` document for orch record counts (counts.md): what this workspace can use."""
    conns, _ = connections(root, orch_home=orch_home, account_home=account_home)
    return {
        "schema": "orch.inventory/1",
        "generated_at": generated_at,
        "skills": skills(root, account_home=account_home),
        "connections": conns,
        "keys": keys(root),
    }

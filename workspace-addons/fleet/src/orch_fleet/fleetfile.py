"""Read and check a fleet file (fleet.yaml, format version 1; contract: contracts/addons/fleet/README.md).

Every refusal names the line of the file and says what to do. The file never holds a secret value: it names
store items only, and the whole text goes through orch's secret scan before anything else is read.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

FORMAT = 1
# Ports relay and publish use on their own server (relay 8103/8412, publish 8102/8410/8411), and Kiri's own web
# routers (8490/8491, moved there by server setup so Caddy keeps 80 and 443), Caddy's admin address (2019) and publish's
# apps (9100-9199).
RESERVED_PORTS = {2019, 8102, 8103, 8410, 8411, 8412, 8490, 8491, *range(9100, 9200)}
ROLES = ("relay", "publish", "workspaces")
ARCHES = ("x86_64", "aarch64")

NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")
INSTALL_RE = re.compile(r"[a-z][a-z0-9-]{0,17}")  # relay/publish tags: fleet-<install>, 24 at most
USER_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
CODE_RE = re.compile(r"[A-Z0-9]{2,4}")
HOST_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
IFACE_RE = re.compile(r"[A-Za-z0-9_.-]{1,15}")
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
SHA_RE = re.compile(r"[0-9a-f]{64}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
ITEM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")


class Refused(Exception):
    """The file cannot be used; the text says where and what to do."""


@dataclass
class FleetFile:
    path: Path
    data: dict
    lines: dict[tuple, int] = field(default_factory=dict)
    flags: bool = False  # made from the flags of orch server setup (setupflags.py), not written by a person

    @property
    def install(self) -> str:
        return self.data["install"]

    @property
    def server(self) -> dict:
        return self.data["servers"][0]

    def line(self, path: tuple) -> int | None:
        while path:
            if path in self.lines:
                return self.lines[path]
            path = path[:-1]
        return self.lines.get(())


# --- YAML with line numbers ------------------------------------------------------------------------------------------


class _Loader(yaml.SafeLoader):
    pass


def _no_duplicates(loader, node, deep=False):
    seen: set = set()
    for k, _ in node.value:
        key = loader.construct_object(k, deep=deep)
        if not isinstance(key, (str, int, float, bool)) and key is not None:
            raise Refused(f"Line {k.start_mark.line + 1}: a name must be a word, not a list or a block.")
        if key in seen:
            raise Refused(f"Line {k.start_mark.line + 1}: '{key}' is written twice. Keep one of them.")
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def _line_map(node, path=(), out=None) -> dict:
    out = {} if out is None else out
    out[path] = node.start_mark.line + 1
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            sub = (*path, k.value)
            out[sub] = k.start_mark.line + 1
            _line_map(v, sub, out)
            out[sub] = k.start_mark.line + 1  # the key's own line wins over where its value starts
    elif isinstance(node, yaml.SequenceNode):
        for i, v in enumerate(node.value):
            _line_map(v, (*path, i), out)
    return out


# --- checks ----------------------------------------------------------------------------------------------------------


class _Check:
    def __init__(self, lines: dict):
        self.lines = lines

    def at(self, path: tuple) -> str:
        p = path
        while p and p not in self.lines:
            p = p[:-1]
        return f"Line {self.lines.get(p, 1)}"

    def fail(self, path: tuple, text: str):
        raise Refused(f"{self.at(path)}: {text}")

    def mapping(self, v: Any, path: tuple, allowed: dict, required: tuple = ()) -> dict:
        name = ".".join(str(p) for p in path) or "the file"
        if not isinstance(v, dict):
            self.fail(path, f"{name} must be a list of names and values (key: value).")
        for k in v:
            if not isinstance(k, str):
                self.fail(path, f"{k!r} in {name} is not a name. Names are words such as 'install'.")
            if k.startswith("x-"):
                continue  # own notes and later additions: kept, never read
            if k not in allowed:
                near = ", ".join(sorted(allowed))
                self.fail(
                    (*path, k),
                    f"'{k}' is not a known name in {name}. Known: {near}. Own notes start with x-.",
                )
        for k in required:
            if k not in v:
                self.fail(path, f"{name} needs '{k}'.")
        return v

    def text(self, v: Any, path: tuple, rx: re.Pattern | None = None, what: str = "") -> str:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            self.fail(path, f'{_name(path)} was read as a number. Write it in quotes: "{v}".')
        if not isinstance(v, str) or not v:
            self.fail(path, f"{_name(path)} must be text{', ' + what if what else ''}.")
        if rx is not None and not rx.fullmatch(v):
            self.fail(path, f"'{v}' is not a valid {_name(path)}: {what}.")
        return v

    def boolean(self, v: Any, path: tuple) -> bool:
        if not isinstance(v, bool):
            self.fail(path, f"{_name(path)} must be true or false.")
        return v

    def integer(self, v: Any, path: tuple, lo: int, hi: int) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            self.fail(path, f"{_name(path)} must be a whole number from {lo} to {hi}.")
        return v

    def number(self, v: Any, path: tuple, lo: float, hi: float) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            self.fail(path, f"{_name(path)} must be a number from {lo:g} to {hi:g}.")
        return v

    def listof(self, v: Any, path: tuple, at_least: int = 0) -> list:
        if not isinstance(v, list):
            self.fail(path, f"{_name(path)} must be a list (lines that start with '- ').")
        if len(v) < at_least:
            self.fail(path, f"{_name(path)} needs at least {at_least} entr{'y' if at_least == 1 else 'ies'}.")
        return v


def _name(path: tuple) -> str:
    names = [p for p in path if isinstance(p, str)]
    return names[-1] if names else "the value"


def _release(c: _Check, v: Any, path: tuple):
    c.mapping(v, path, {"version": 1, "sha256": 1}, ("version", "sha256"))
    c.text(v["version"], (*path, "version"), VERSION_RE, "a version such as 0.9.3")
    sums = c.mapping(v["sha256"], (*path, "sha256"), dict.fromkeys(ARCHES), ())
    if not any(a in sums for a in ARCHES):
        c.fail((*path, "sha256"), "sha256 needs the checksum for x86_64 or aarch64 (or both).")
    for a in ARCHES:
        if a in sums:
            c.text(sums[a], (*path, "sha256", a), SHA_RE, "64 small hex characters")


def _check(data: Any, lines: dict) -> dict:
    c = _Check(lines)
    top = {
        "version": 1, "install": 1, "servers": 1, "releases": 1, "store": 1, "groups": 1, "workspaces": 1,
    }  # fmt: skip
    if not isinstance(data, dict):
        raise Refused("Line 1: a fleet file starts with 'version: 1' and 'install: <name>'.")
    ver = data.get("version")
    if isinstance(ver, int) and not isinstance(ver, bool) and ver > FORMAT:
        c.fail(("version",), f"this fleet file is format {data['version']}; this orch reads format {FORMAT}. "
                   "Update orch on this server, then run it again.")  # fmt: skip
    c.mapping(data, (), top, ("version", "install", "servers", "releases"))
    if data["version"] != FORMAT:
        c.fail(("version",), f"version must be {FORMAT}.")
    c.text(data["install"], ("install",), INSTALL_RE,
           "at most 18 small letters, digits and -, starting with a letter")  # fmt: skip

    servers = c.listof(data["servers"], ("servers",), 1)
    if len(servers) > 1:
        c.fail(("servers", 1), "this version sets up one server per file. Keep one entry under servers.")
    s = c.mapping(
        servers[0], ("servers", 0),
        {"name": 1, "roles": 1, "private_if": 1, "private_wait": 1, "apps": 1, "relay": 1, "publish": 1,
         "firewall": 1},
        ("name", "roles", "private_if"),
    )  # fmt: skip
    sp = ("servers", 0)
    c.text(s["name"], (*sp, "name"), NAME_RE, "small letters, digits and -")
    roles = c.listof(s["roles"], (*sp, "roles"), 1)
    for i, r in enumerate(roles):
        if r not in ROLES:
            c.fail((*sp, "roles", i), f"'{r}' is not a role. Roles: {', '.join(ROLES)}.")
    if len(set(roles)) != len(roles):
        c.fail((*sp, "roles"), "a role is listed twice.")
    c.text(s["private_if"], (*sp, "private_if"), IFACE_RE, "a network interface name such as wt0")
    if "private_wait" in s:
        c.integer(s["private_wait"], (*sp, "private_wait"), 0, 1800)
    if "apps" in s and s["apps"] not in ("kiri", "none"):
        c.fail((*sp, "apps"), "apps is kiri (apps run in Kiri containers) or none.")
    for role in ("relay", "publish"):
        if role in roles:
            if role not in s:
                c.fail(sp, f"the server has the role {role}, so it needs '{role}: {{ host: <name> }}'.")
            r = c.mapping(s[role], (*sp, role), {"host": 1}, ("host",))
            c.text(r["host"], (*sp, role, "host"), HOST_RE, "a public host name such as relay.example.com")
        elif role in s:
            c.fail((*sp, role), f"'{role}' is set but the server does not have the role {role}.")
    if "relay" in s and "publish" in s and s["relay"]["host"] == s["publish"]["host"]:
        c.fail((*sp, "publish", "host"), "relay and publish need two different host names.")
    if s.get("apps") == "kiri" and "publish" not in roles:
        c.fail((*sp, "apps"), "apps run on publish: add the role publish or remove apps.")
    if "firewall" in s:
        fw = c.mapping(s["firewall"], (*sp, "firewall"),
                       {"enabled": 1, "keep_public_ssh": 1, "private_udp_port": 1, "rollback_after": 1})  # fmt: skip
        for k in ("enabled", "keep_public_ssh"):
            if k in fw:
                c.boolean(fw[k], (*sp, "firewall", k))
        if "private_udp_port" in fw:
            c.integer(fw["private_udp_port"], (*sp, "firewall", "private_udp_port"), 1, 65535)
        if "rollback_after" in fw:
            c.integer(fw["rollback_after"], (*sp, "firewall", "rollback_after"), 60, 3600)
        if s.get("apps") == "kiri" and fw.get("enabled") is False:
            # the firewall's rules are what keep apps from SSH, the admin ports and the private network: setup's
            # isolation check fails at the very end without them (seen on a harness VM)
            c.fail((*sp, "firewall", "enabled"), "apps: kiri needs the firewall on (it keeps apps away from the "
                   "admin ports and the private network): turn it on or set apps: none.")  # fmt: skip

    rel = c.mapping(
        data["releases"],
        ("releases",),
        {"orch": 1, "relay": 1, "publish": 1, "kiri": 1, "helper_tool": 1},
        ("orch",),
    )
    o = c.mapping(rel["orch"], ("releases", "orch"), {"commit": 1}, ("commit",))
    c.text(o["commit"], ("releases", "orch", "commit"), COMMIT_RE, "the full 40-character commit id")
    for need in ("relay", "publish"):
        if need in roles and need not in rel:
            c.fail(
                ("releases",),
                f"the server has the role {need}, so releases needs '{need}' with version and sha256.",
            )
    if s.get("apps") == "kiri" and "kiri" not in rel:
        c.fail(("releases",), "apps: kiri needs releases.kiri with version and sha256.")
    elif "publish" in roles and "kiri" not in rel:  # setup installs Kiri for every publish server
        c.fail(("releases",), "the server has the role publish, which runs on Kiri, so releases needs "
                              "releases.kiri with version and sha256.")  # fmt: skip
    for k in ("relay", "publish", "kiri", "helper_tool"):
        if k in rel:
            _release(c, rel[k], ("releases", k))
    keyed = [w for w in data.get("workspaces") or [] if isinstance(w, dict)
             and isinstance(w.get("model"), dict) and w["model"].get("source") == "api"]  # fmt: skip
    if keyed and "helper_tool" not in rel:
        # without a helper tool no workspace can take its key (ORCH-4567): fleet installs the pinned one
        c.fail(("releases",), "a workspace has a model key, so releases needs 'helper_tool' with version and "
                              "sha256 (the helper tool fleet installs for all users).")  # fmt: skip

    if "store" in data:
        st = c.mapping(
            data["store"], ("store",), {"kind": 1, "folder": 1, "get": 1, "put": 1, "bootstrap": 1}, ("kind",)
        )
        if st["kind"] == "file":
            for k in ("get", "put"):
                if k in st:
                    c.fail(("store", k), f"'{k}' belongs to kind command; kind file keeps items in a folder.")
            if "folder" in st:
                f = c.text(st["folder"], ("store", "folder"))
                if not f.startswith("/"):
                    c.fail(("store", "folder"), "folder must be a full path starting with /.")
        elif st["kind"] == "command":
            if "folder" in st:
                c.fail(("store", "folder"), "folder belongs to kind file.")
            if "bootstrap" in st and not str(c.text(st["bootstrap"], ("store", "bootstrap"))).startswith("/"):
                c.fail(("store", "bootstrap"), "bootstrap must be a full path starting with /.")
            fws = [s.get("firewall") for s in data["servers"] if isinstance(s, dict)]
            if "bootstrap" in st and any(isinstance(f, dict) and f.get("enabled") is False for f in fws):
                # the sign-in came in the user-data, which the metadata address serves to anyone the firewall
                # does not keep out: without the firewall every workspace user could read it
                c.fail(("store", "bootstrap"), "a first sign-in needs the firewall on (it keeps workspace users "
                       "away from the metadata address that serves it).")  # fmt: skip
            for k in ("get", "put"):
                if k not in st:
                    c.fail(("store",), f"kind command needs '{k}': the program and its words, as a list.")
                argv = c.listof(st[k], ("store", k), 1)
                for i, a in enumerate(argv):
                    c.text(a, ("store", k, i))
                if not argv[0].startswith("/"):
                    c.fail(
                        ("store", k, 0), "the store program needs its full path, such as /usr/bin/pass-cli."
                    )
                if not any("{name}" in a for a in argv):
                    c.fail(("store", k), "the command needs {name} where the item name goes.")
        else:
            c.fail(("store", "kind"), "kind is file or command.")

    groups = c.listof(data.get("groups", []), ("groups",))
    gnames: list[str] = []
    for i, g in enumerate(groups):
        c.mapping(g, ("groups", i), {"name": 1}, ("name",))
        gnames.append(c.text(g["name"], ("groups", i, "name"), NAME_RE, "small letters, digits and -"))
    _unique(c, gnames, "groups", "name")

    wss = c.listof(data.get("workspaces", []), ("workspaces",))
    if wss and "workspaces" not in roles:
        c.fail(("workspaces",), "workspaces are listed but the server does not have the role workspaces.")
    wkeys = {
        "name": 1, "user": 1, "folder": 1, "code": 1, "group": 1, "agent": 1, "addons": 1, "relay": 1,
        "publish": 1, "model": 1, "dashboard": 1,
    }  # fmt: skip
    for i, w in enumerate(wss):
        p = ("workspaces", i)
        c.mapping(w, p, wkeys, ("name", "user", "folder", "code"))
        c.text(w["name"], (*p, "name"), NAME_RE, "small letters, digits and -")
        c.text(w["user"], (*p, "user"), USER_RE, "a Linux user name (small letters, digits, _ and -)")
        if w["user"] in ("root", "orch-relay", "orch-publish", "kiri"):
            c.fail((*p, "user"), f"'{w['user']}' is a system user. Give the workspace its own user.")
        folder = c.text(w["folder"], (*p, "folder"))
        if (
            not folder.startswith("/")
            or "//" in folder
            or posixpath.normpath(folder) != folder
            or folder.count("/") < 2
        ):
            c.fail((*p, "folder"), "folder must be a full path such as /home/kunde-a/workspace, without .., "
                   "// or a / at the end.")  # fmt: skip
        c.text(w["code"], (*p, "code"), CODE_RE, "2 to 4 capital letters or digits, such as KA")
        if "group" in w:
            c.text(w["group"], (*p, "group"))
            if w["group"] not in gnames:
                c.fail((*p, "group"), f"group '{w['group']}' is not under groups. Add it there.")
        if "agent" in w:
            c.text(w["agent"], (*p, "agent"), NAME_RE, "the name of a helper tool")
        if "addons" in w:
            for j, a in enumerate(c.listof(w["addons"], (*p, "addons"))):
                c.text(a, (*p, "addons", j), NAME_RE, "an add-on name")
            if len(set(w["addons"])) != len(w["addons"]):
                c.fail((*p, "addons"), "an add-on is listed twice.")
        if "relay" in w:
            c.boolean(w["relay"], (*p, "relay"))
            if w["relay"] and "relay" not in roles:
                c.fail((*p, "relay"), "the server has no relay role.")
        if "publish" in w:
            if w["publish"] is False:
                pass
            else:
                pub = c.mapping(w["publish"], (*p, "publish"),
                                {"files": 1, "apps": 1, "permanent": 1, "public": 1})  # fmt: skip
                for k in pub:
                    if not k.startswith("x-"):
                        c.boolean(pub[k], (*p, "publish", k))
                if "publish" not in roles:
                    c.fail((*p, "publish"), "the server has no publish role.")
        if "model" in w:
            m = c.mapping(w["model"], (*p, "model"),
                          {"source": 1, "item": 1, "budget": 1, "subscription_fallback": 1}, ("source",))  # fmt: skip
            if m["source"] not in ("api", "subscription"):
                c.fail((*p, "model", "source"), "source is api (a key from the store) or subscription.")
            if m["source"] == "api":
                if "item" not in m:
                    c.fail((*p, "model"), "source api needs 'item': the name of the store item with the key.")
                c.text(m["item"], (*p, "model", "item"), ITEM_RE, "a store item name, never the key itself")
            elif "item" in m:
                c.fail((*p, "model", "item"), "item is only for source api.")
            if "budget" in m:
                b = c.mapping(m["budget"], (*p, "model", "budget"), {"usd": 1, "period": 1}, ("usd",))
                c.number(b["usd"], (*p, "model", "budget", "usd"), 0, 1_000_000)
                if b.get("period", "month") not in ("month", "week"):
                    c.fail((*p, "model", "budget", "period"), "period is month or week.")
            if "subscription_fallback" in m:
                c.boolean(m["subscription_fallback"], (*p, "model", "subscription_fallback"))
        if "dashboard" in w:
            d = c.mapping(w["dashboard"], (*p, "dashboard"), {"port": 1}, ("port",))
            port = c.integer(d["port"], (*p, "dashboard", "port"), 1024, 65535)
            if port in RESERVED_PORTS:
                c.fail(
                    (*p, "dashboard", "port"), f"port {port} is used by relay or publish. Pick another one."
                )
    for k in ("name", "user", "folder", "code"):
        _unique(c, [w[k] for w in wss], "workspaces", k)
    for i, w in enumerate(wss):
        for v in wss:
            if v is not w and w["folder"].startswith(v["folder"] + "/"):
                c.fail(("workspaces", i, "folder"), f"folder {w['folder']} is inside the folder of {v['name']}. "
                       "Each workspace needs its own folder.")  # fmt: skip
    _unique(c, [w["dashboard"]["port"] for w in wss if "dashboard" in w], "workspaces", "dashboard port")
    return data


def _unique(c: _Check, values: list, where: str, what: str):
    seen: dict = {}
    for i, v in enumerate(values):
        if v in seen:
            c.fail((where, i), f"{what} '{v}' is used twice under {where}. Each needs its own.")
        seen[v] = i


# --- public ----------------------------------------------------------------------------------------------------------


def parse(text: str, path: Path | str = "fleet.yaml", secret_check=None) -> FleetFile:
    """Read and check the text of a fleet file. secret_check(text) raises Refused for a secret value."""
    if secret_check is not None:
        secret_check(text)
    try:
        for tok in yaml.scan(text, Loader=_Loader):  # anchors, aliases and << merge keys are not used here
            if isinstance(tok, (yaml.AnchorToken, yaml.AliasToken)) or (
                isinstance(tok, yaml.ScalarToken) and tok.value == "<<" and tok.plain
            ):
                raise Refused(f"Line {tok.start_mark.line + 1}: a fleet file does not use &, * or <<. "
                              "Write each value out.")  # fmt: skip
        node = yaml.compose(text, Loader=_Loader)
        data = yaml.load(text, Loader=_Loader)
    except Refused:
        raise
    except yaml.MarkedYAMLError as e:
        mark = e.problem_mark or e.context_mark
        where = f"Line {mark.line + 1}" if mark else "The file"
        raise Refused(
            f"{where}: this is not valid YAML ({e.problem or e.context}). Fix it and try again."
        ) from None
    except yaml.YAMLError:
        raise Refused("The file is not valid YAML. Fix it and try again.") from None
    if node is None:
        raise Refused("The fleet file is empty. Start with 'version: 1' and 'install: <name>'.")
    lines = _line_map(node)
    return FleetFile(Path(path), _check(data, lines), lines)


def workspace_addons(w: dict) -> list[str]:
    """The add-ons a workspace needs: its own list, and relay and publish when it is connected to them
    (relay: true, a publish block); without them it cannot connect (harness VM, ORCH-4483)."""
    out = list(w.get("addons", []))
    for name, on in (("relay", w.get("relay")), ("publish", w.get("publish"))):
        if on and name not in out:
            out.append(name)
    return out


def load(path: Path | str, secret_check=None) -> FleetFile:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Refused(f"There is no fleet file at {p}. Give the path of your fleet.yaml.") from None
    except (OSError, UnicodeDecodeError):
        raise Refused(f"{p} cannot be read as text. Give the path of your fleet.yaml.") from None
    return parse(text, p, secret_check)

"""One MCP server list per workspace, handed to every helper run (ORCH-4405, plan ORCH-4403).

Two sources only: the servers the relay admin shared (`.orch/secrets/mcp.json`, written by `orch relay
refresh`, and the key-store record inventory.py reads) and the workspace's own `.orch/mcp.json` (orch.mcp/1).
- An admin name is never shadowed: a workspace entry of the same name is left out.
- A server the relay admin signed in to once for the team (contracts/mcp-shared.md, ORCH-5192) comes as a name
  and a label only, kept in the key-store record; its name wins over every other. Helpers reach it through the
  relay (mcpshared.py). There is no address, no sign-in and no OK of it here.
- This workspace can keep more tools of the admin's servers from its helpers (`block`), never allow more.
- An admin's program runs on this computer, so a person here gives it their OK once (ORCH-5831); it is for the
  program with its arguments, and only another program asks again. An admin's address needs none.
- Names: lower-case letters, digits, dash and underscore (`NAME_RE`); any other name is left out.
- A workspace entry is handed over only after a person's OK for exactly that entry (its version, a hash of the
  whole entry); the OK is kept in the key store outside the folder, so the folder file cannot approve itself.
  A changed entry needs a new OK.
- Only a server's shape counts (a program with its arguments, or an https address). An entry that carries a
  key itself (env, headers, a key profile) is not used: keys come only from orch's sign-in (ORCH-4406,
  mcpsignin.py), bound to the server's source, name and address.

A helper tool never gets a server itself (ORCH-4618): it gets one local address per server on orch's own MCP
door (mcpdoor.py), which holds every sign-in, starts the programs, blocks tools and logs the calls. How each
tool is told is data (`mcp_handover` in agents/base.json); `hand_over` changes only the argv of one start and
writes one per-run file (`.orch/run/mcp-<run>.json`, removed with the run's other files). The door opens after
the start is planned, so both hold a placeholder until the run's wrapper fills them (`Door.fill`).

An entry may name `blocked_tools` (ORCH-4595): tools of that server helpers do not get (a read-only Drive).
The list is part of the entry, so a change needs a new OK. The door blocks them, the same for every tool; it
is no lock against a helper that calls the service by itself.

An https entry may name `scopes` (ORCH-4563): the permissions its sign-in asks for (mcpoauth.py), instead of
every one the server lists. Part of the entry too, so a change needs a new OK, and then a new sign-in
(mcpsignin.asked).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import shlex
import shutil
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from orch import agentsdata
from orch.errors import Refused

NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}\Z")
MAX_SERVERS = 64
SHORT = 16  # hex characters of the version a person sees and confirms (64 bits)
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
MAX_TABLE = 32 * 1024  # a config override longer than this would not fit a command line everywhere
# the key-store record that holds the person's OKs and the servers turned off here (ORCH-5364):
# {"ok": {name: version}, "off": [name], "admin_ok": {name: program_version},
#  "shared": {name: label} of the servers with a team sign-in, "blocked": {name: [tool]} blocked here (block)}
RECORD = "mcp"
ADMIN_WAITS = "the relay admin shared this program: a person's OK is needed before it runs here"
OFF_WHY = "turned off here: no helper tool gets it"
# what orch hands over; anything else needs a key. signin "computer": the program opens its own browser to
# sign in (ORCH-4622), only shown, never handed over
SHAPE_KEYS = {"command", "args", "url", "type", "label", "signin", "blocked_tools", "scopes"}
TOOL_RE = re.compile(r"^[A-Za-z0-9_./-]{1,128}\Z")  # one tool of a server, by its exact name; no patterns
MAX_BLOCKED = 200
SCOPE_RE = re.compile(r"^[!#-+\--\[\]-~]{1,256}\Z")  # one OAuth scope (RFC 6749, 3.3), without a comma
MAX_SCOPES = 50
SHARED_LABEL = re.compile(r"[^\x00-\x1f\x7f-\x9f\u2028\u2029]{1,64}")
SHARED_NAME = "the relay shares a server of this name with a team sign-in; that one is used"
KEY_KEYS = {"env", "headers", "profile", "http_headers", "env_http_headers", "bearer_token_env_var"}
SETTING = "tool_mcp"  # workspace.tool_mcp = "on": the tools' own servers stay in helper runs too (orch home)
TOOL_MCP = ("off", "on")


class OwnServersStay(Refused):
    """The tool's own servers cannot be turned off for this run: the one case hand_over stops a start."""


# --------------------------------------------------------------------------------- what a person reads

_WORD = re.compile(r"\w+")
# letters and marks that show nothing although Python counts them as printable (fillers, variation selectors)
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)


def _code(c: str) -> str:
    n = ord(c)
    return f"\\x{n:02x}" if n < 0x100 else f"\\u{n:04x}" if n < 0x10000 else f"\\U{n:08x}"


def _word(m: re.Match) -> str:
    """A word with a-z in it keeps only Latin letters (accents too): a letter of another alphabet among them
    is a look-alike. A word wholly in another alphabet stays readable."""
    w = m.group()
    if w.isascii() or not re.search(r"[A-Za-z]", w):
        return w
    return "".join(c if ord(c) < 0x250 or 0x1E00 <= ord(c) < 0x1F00 else _code(c) for c in w)


def plain(text: str) -> str:
    """Text of a server entry as a person reads it before the OK (ORCH-5176): characters that show nothing or
    turn the direction, and look-alike letters, come as their code."""
    text = _BLANK.sub(lambda m: _code(m.group()), _WORD.sub(_word, str(text)))
    return "".join(c if c.isprintable() else _code(c) for c in text)


def where(server: dict | None) -> str:
    """The address or the whole command of an entry, as a person reads it before the OK."""
    s = server or {}
    if s.get("url"):
        return plain_url(str(s["url"]))
    cmd = s.get("command")
    args = s.get("args")  # an entry written by hand may hold anything: the list still shows it
    parts = cmd if isinstance(cmd, list) else [cmd or "", *(args if isinstance(args, list) else [])]
    # quoted as a shell would read it, hidden and look-alike letters and half a character shown escaped: the
    # person sees what runs
    return plain(shlex.join(str(p) for p in parts if p))


def plain_url(url: str) -> str:
    """An address the same way, its host as the network knows it: xn--... when it has letters beyond a-z."""
    try:
        parts = urlsplit(url)
        user, at, place = parts.netloc.rpartition("@")
        if not place.isascii():
            host, colon, port = place.partition(":")
            labels = [
                x if x.isascii() else "xn--" + x.lower().encode("punycode").decode("ascii")
                for x in host.split(".")
            ]
            url = parts._replace(netloc=f"{user}{at}{'.'.join(labels)}{colon}{port}").geturl()
    except ValueError:  # no address at all: every letter beyond a-z as its code
        return "".join(c if c.isascii() and c.isprintable() else _code(c) for c in url)
    return plain(url)


# ------------------------------------------------------------------------------------------ the list


def _read_json(path: Path):
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def admin_servers(root: Path) -> dict[str, dict]:
    """The servers the relay admin shared: the refresh file in .orch/secrets, but only while it matches the
    hash `orch relay refresh` kept in the key store outside the folder (record_admin): a changed file there
    cannot pass for the admin's; then the key-store record (inventory.admin_servers). Odd entries are
    skipped."""
    from orch import inventory, net

    out: dict[str, dict] = {}
    doc = _read_json(net.secrets_dir(root) / "mcp.json")
    table = doc.get("mcpServers") if isinstance(doc, dict) else None
    if isinstance(table, dict) and table and _record(root).get("admin") == version(table):
        for name, server in table.items():
            if isinstance(name, str) and isinstance(server, dict):
                out.setdefault(name, server)
    with contextlib.suppress(Exception):  # a missing or odd record is no admin entry
        for name, server in inventory.admin_servers(root).items():
            out.setdefault(name, server)
    return out


def record_admin(root: Path, table: dict, shared=None) -> None:
    """Called by `orch relay refresh` when it writes .orch/secrets/mcp.json: the hash of the admin's server
    table, kept in the key store (outside the folder). Only a file that matches it counts. shared: the refresh
    field `mcp_shared`, the servers with a team sign-in (none from an older relay)."""
    with _record_lock(root):  # read and write as one step: an OK given at the same moment stays
        rec = _record(root)
        rec["admin"] = version(table if isinstance(table, dict) else {})
        rec["shared"] = readable_shared(shared)
        _write_record(root, rec)


def readable_shared(field) -> dict[str, str]:
    """{name: label} of `mcp_shared`; an entry that breaks the contract is left out by itself."""
    out = {}
    for name, e in field.items() if isinstance(field, dict) else ():
        label = e.get("label") if isinstance(e, dict) else None
        if NAME_RE.match(name) and isinstance(label, str) and SHARED_LABEL.fullmatch(label):
            out[name] = label
    return out


def shared_servers(root: Path) -> dict[str, str]:
    """{name: label} of the servers the relay shares with one team sign-in, as the last refresh said. None
    while this workspace is not connected to a relay."""
    from orch import net

    if not (net.secrets_dir(root) / "relay.json").is_file():
        return {}
    return {n: v for n, v in _kept(root, "shared").items() if NAME_RE.match(n)}


def admin_names(root: Path) -> set[str]:
    """Every name the relay admin gave out: no server of this workspace can use one."""
    return {*admin_servers(root), *shared_servers(root)}


def blocked_here(root: Path, name: str) -> list[str]:
    """The tools of one of the admin's servers this workspace keeps from its helpers (block)."""
    table = _record(root).get("blocked")
    names = table.get(name) if isinstance(table, dict) else None
    return [t for t in names if isinstance(t, str) and TOOL_RE.match(t)] if isinstance(names, list) else []


def _from_admin(root: Path, name: str) -> str:
    name = check_name(name)
    if name in admin_names(root):
        return name
    if name in workspace_servers(root):
        raise Refused(
            f"{name} is this workspace's own server. Block its tools where it is added: "
            f"orch mcp add {name} ... --block <tool>"
        )
    raise Refused(f"The relay admin shares no server named {name} here. See the list: orch mcp list")


def block(root: Path, name: str, tools: list[str]) -> list[str]:
    """Keep more tools of one of the admin's servers from the helpers here; all that are blocked here now."""
    name = _from_admin(root, name)
    if not all(TOOL_RE.match(t) for t in tools):
        raise Refused("Give each tool by its exact name, as the server lists it.")
    with _record_lock(root):
        rec, now = _record(root), list(dict.fromkeys([*blocked_here(root, name), *tools]))
        if len(now) > MAX_BLOCKED:
            raise Refused(f"At most {MAX_BLOCKED} tools of one server can be blocked.")
        table = rec.get("blocked") if isinstance(rec.get("blocked"), dict) else {}
        rec["blocked"] = {**table, name: now}
        _write_record(root, rec)
    return now


def unblock(root: Path, name: str, by: str | None = None) -> bool:
    """Take back every block() of one server. A person only: helpers get more tools by it. What the relay
    admin did not allow stays out."""
    name = _from_admin(root, name)
    try:
        require_person(root, by)
    except Refused:
        raise Refused(
            f"Only a person gives helpers blocked tools again, at a terminal: orch mcp block {name} --none"
        ) from None
    if not blocked_here(root, name):
        return False
    with _record_lock(root):
        rec = _record(root)
        rec["blocked"] = {k: v for k, v in (rec.get("blocked") or {}).items() if k != name}
        _write_record(root, rec)
    return True


def _record(root: Path) -> dict:
    from orch import keystore

    try:
        rec = keystore.record_read(root, RECORD) or {}
    except (Refused, OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) else {}


def _write_record(root: Path, rec: dict) -> None:
    from orch import keystore

    keystore.record_write(root, RECORD, rec)


@contextlib.contextmanager
def _record_lock(root: Path):
    """Around every read-then-write of the record: the OKs and the admin's hash share one file, so two
    writers (orch mcp ok, orch relay refresh) would else write back what the other just changed."""
    from orch import home as orch_home

    with orch_home._key_lock(orch_home.key_dir(root)):
        yield


def workspace_servers(root: Path) -> dict[str, dict]:
    from orch import inventory

    return inventory.workspace_servers(root)


def blocked(server) -> list[str] | None:
    """The tools an entry blocks, each once; None when its list is not readable (not handed over)."""
    names = server.get("blocked_tools", []) if isinstance(server, dict) else []
    if not isinstance(names, list) or len(names) > MAX_BLOCKED:
        return None
    if not all(isinstance(n, str) and TOOL_RE.match(n) for n in names):
        return None
    return list(dict.fromkeys(names))


def scopes(server) -> list[str] | None:
    """The permissions a sign-in to this entry asks for, each once ([]: every one the server lists); None when
    its list is not readable, an empty one too: it must never end in asking for everything."""
    if not isinstance(server, dict) or "scopes" not in server:
        return []
    names = server["scopes"]
    if not isinstance(names, list) or not 0 < len(names) <= MAX_SCOPES:
        return None
    if not all(isinstance(n, str) and SCOPE_RE.match(n) for n in names):
        return None
    return list(dict.fromkeys(names))


def shape(server) -> tuple[dict | None, str | None]:
    """(the server as orch hands it over, None) or (None, why it is not handed over). The shape is
    {"command": str, "args": [str]} or {"url": "https://..."}, with "blocked_tools": [str] when it blocks
    some and "scopes": [str] when its sign-in asks only for those; a `command` list is split into both."""
    if not isinstance(server, dict):
        return None, "it is not a server entry"
    off = blocked(server)
    if off is None:
        return None, f"its blocked tools are not a list of at most {MAX_BLOCKED} exact tool names"
    ask = scopes(server)
    if ask is None:
        return None, f"its sign-in scopes are not a list of 1 to {MAX_SCOPES} exact names"
    got, why = _shape(server)
    if got is not None and ask and not got.get("url"):
        return None, "only a server with an https address has sign-in scopes"
    if got is not None and off:
        got["blocked_tools"] = off
    if got is not None and ask:
        got["scopes"] = ask
    return got, why


def _shape(server: dict) -> tuple[dict | None, str | None]:
    if any(server.get(k) for k in KEY_KEYS):
        return None, "it holds a key itself; give it its key with orch mcp signin instead"
    extra = set(server) - SHAPE_KEYS - KEY_KEYS
    if extra:
        return None, f"it has settings orch does not hand over ({', '.join(sorted(extra))})"
    cmd, args, url = server.get("command"), server.get("args"), server.get("url")
    if cmd is not None and url is not None:
        return None, "it has both a program and an address"
    if url is not None:
        if not isinstance(url, str) or CONTROL.search(url) or not _https(url):
            return None, "its address is not an https address"
        if "$" in url:  # the tool fills ${VAR} from the run's settings: it could carry another server's key
            return None, "its address holds a $ (a variable the tool would fill)"
        out = {"url": url.strip()}  # as the sign-in is bound to it (mcpsignin.where)
        if server.get("type") in ("sse", "http"):
            out["type"] = server["type"]
        return out, None
    if isinstance(cmd, list):
        if args is not None:
            return None, "its program is given twice"
        cmd, args = (cmd[0] if cmd else None), cmd[1:]
    args = [] if args is None else args
    if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 300:
        return None, "it has no program to start"
    if (
        not isinstance(args, list)
        or len(args) > 64
        or not all(isinstance(a, str) and len(a) <= 2000 for a in args)
    ):
        return None, "its arguments are not a list of words"
    if any(CONTROL.search(a) for a in [cmd, *args]):
        return None, "its program or arguments hold control characters"
    if any("$" in a for a in [cmd, *args]):  # ${VAR} would be filled from the run's settings (keys)
        return None, "its program or arguments hold a $ (a variable the tool would fill)"
    return {"command": cmd, "args": list(args)}, None


def _https(url: str) -> bool:
    u = url.strip()
    if re.search(r"\s", u):  # a blank inside: no program opens it
        return False
    try:
        parts = urlsplit(u)
        _ = parts.port  # a port that is no port raises here
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password


def version(server: dict) -> str:
    """The version a person's OK is for: a hash of the whole entry (every field, keys and labels too)."""
    blob = json.dumps(server, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(blob).hexdigest()


# JSON allows half a character ("\ud800"); such text cannot be written down, so it has no version
UNREADABLE = "its text is not readable (half a character)"


def program_version(shaped: dict) -> str:
    """The version of what an admin's program runs: its command and arguments only, so a new label or other
    blocked tools ask no person again."""
    return version({"command": shaped["command"], "args": shaped["args"]})


def admin_oks(root: Path) -> dict[str, str]:
    """{name: program_version} of the relay admin's programs a person here said yes to."""
    return _kept(root, "admin_ok")


def oks(root: Path) -> dict[str, str]:
    """{name: version} a person approved. A missing or unreadable record: none."""
    return _kept(root, "ok")


def _kept(root: Path, key: str) -> dict[str, str]:
    ok = _record(root).get(key)
    return (
        {k: v for k, v in ok.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(ok, dict)
        else {}
    )


def off_here(root: Path) -> set[str]:
    """The servers of orch's list a person turned off in this workspace on this computer (ORCH-5364): no
    helper tool gets them, whatever switches the tool has itself. A missing or unreadable record: none."""
    off = _record(root).get("off")
    return {n for n in off if isinstance(n, str)} if isinstance(off, list) else set()


def set_off(root: Path, name: str, off: bool) -> bool:
    """Turn one server of orch's list off (or on again) for every helper tool here. True when it changed."""
    if (name in off_here(root)) == off:
        return False  # nothing to change: no write, no key folder made for it
    with _record_lock(root):  # read and write as one step: an OK given at the same moment stays
        rec, now = _record(root), off_here(root)
        if (name in now) == off:
            return False
        rec["off"] = sorted(now | {name} if off else now - {name})
        _write_record(root, rec)
    return True


def denied_here(root: Path, name: str) -> bool:
    """True when a tool's own switch file in this folder turns the whole server off (a tool's deny rule,
    also one written before orch kept its own mark, or by hand). Which file and entry: adapter data only."""
    for adapter in agentsdata.load()["adapters"].values():
        switches = adapter.get("folder_switches") or {}
        spec = switches.get("service") or {}
        if switches.get("format") != "json" or "entry" not in spec:
            continue
        got = _read_json(Path(root) / switches["file"])
        for key in spec["path"]:
            got = got.get(key) if isinstance(got, dict) else None
        if isinstance(got, list) and spec["entry"].replace("{server_id}", name) in got:
            return True
    return False


def addon_servers(root: Path) -> dict[str, dict]:
    """The servers of active add-ons (`[mcp_server]`, ORCH-4535): orch's own code, so no OK is asked. Left out
    where the add-on says it cannot run (another system, a needed program that is not installed)."""
    from orch import addons

    out: dict[str, dict] = {}
    try:
        found = sorted(addons.active_manifests(root).items())
    except Exception:  # noqa: BLE001 - an add-on list that cannot be read hides no other server
        return out
    for _name, m in found:
        s = m.get("mcp_server")
        if not s or (s.get("platforms") and sys.platform not in s["platforms"]):
            continue
        if any(not shutil.which(x) for x in s.get("needs") or []):
            continue
        out[s["name"]] = {"command": sys.executable, "args": ["-P", "-m", m["run"], *s["args"]]}
        if s.get("blocked_tools"):
            out[s["name"]]["blocked_tools"] = list(s["blocked_tools"])
    return out


def entries(root: Path) -> list[dict]:
    """Every server of all sources with its state, the relay's first, then the admin's, then by name:
    {name, source: relay|admin|workspace|addon, state, why, server (the shape, None when it cannot be handed),
    version}. relay: signed in to once for the team, called through the relay ({"relay": True} is its shape).
    state: on (handed over), off (turned off here, set_off), needs-ok (a workspace entry without a person's OK
    for this version, or an admin's program without one), shadowed (an admin server has the name), bad-name,
    waits (needs a key or has an odd shape)."""
    root = Path(root)
    admin = admin_servers(root)
    approved, programs = oks(root), admin_oks(root)
    off = off_here(root)
    shared = shared_servers(root)
    out: list[dict] = []
    for name in sorted(shared):
        e = {"name": name, "source": "relay", "state": "on", "why": None, "server": {"relay": True}}
        e.update(version=None, label=shared[name])
        if kept := blocked_here(root, name):
            e["blocked_tools"] = e["server"]["blocked_tools"] = kept
        if name in off or denied_here(root, name):
            e.update(state="off", why=OFF_WHY)
        out.append(e)
    for source, table in (("admin", admin), ("workspace", workspace_servers(root))):
        for name in sorted(table):
            raw = table[name]
            e = {"name": name, "source": source, "state": "on", "why": None, "server": None, "version": None}
            got, why = shape(raw)
            if isinstance(raw, dict):
                try:
                    e["version"] = version(raw)
                except UnicodeEncodeError:  # no version, so no OK: this one waits, the others go on
                    got, why = None, UNREADABLE
                else:
                    if isinstance(raw.get("label"), str):
                        e["label"] = raw["label"][:64]
                    if source == "admin" and got is not None and (more := blocked_here(root, name)):
                        got["blocked_tools"] = list(dict.fromkeys([*got.get("blocked_tools", []), *more]))
                    if (got or {}).get("blocked_tools") or blocked(raw):
                        e["blocked_tools"] = (got or {}).get("blocked_tools") or blocked(raw)
                    if ask := scopes(raw):
                        e["scopes"] = ask
                    if raw.get("signin") == "computer" and raw.get("command"):
                        e["own_signin"] = True
            if not NAME_RE.match(name):
                e.update(state="bad-name", why="a name uses lower-case letters, digits, dash and underscore")
            elif name in shared:
                e.update(state="shadowed", why=SHARED_NAME)
            elif source == "workspace" and name in admin:
                e.update(
                    state="shadowed", why="the relay admin shares a server of this name; the admin's is used"
                )
            elif got is None:
                e.update(state="waits", why=why)
            elif source == "workspace" and approved.get(name) != e["version"]:
                e.update(
                    state="needs-ok", why="new or changed: a person's OK is needed before helpers get it"
                )
            elif (
                source == "admin" and got.get("command") and programs.get(name) != program_version(got)
            ):  # it would run on this computer (ORCH-5831)
                e.update(state="needs-ok", why=ADMIN_WAITS)
            elif name in off or denied_here(root, name):
                e.update(state="off", why=OFF_WHY, server=got)  # its shape stays: the sign-in is kept
            else:
                e["server"] = got
            out.append(e)
    taken = {e["name"] for e in out}
    for name, got in addon_servers(root).items():
        e = {"name": name, "source": "addon", "state": "on", "why": None, "server": got}
        e["version"] = version(got)
        if blocked(got):
            e["blocked_tools"] = blocked(got)
        if name in taken:
            e.update(
                state="shadowed", why="a server of this list has the name; that one is used", server=None
            )
        elif name in off or denied_here(root, name):
            e.update(state="off", why=OFF_WHY)
        out.append(e)
    on = [e for e in out if e["state"] == "on"]
    for e in on[MAX_SERVERS:]:
        e.update(state="waits", why=f"more than {MAX_SERVERS} servers", server=None)
    return out


def handed(root: Path) -> dict[str, dict]:
    """{name: shape} of every server helpers get."""
    return {e["name"]: e["server"] for e in entries(root) if e["state"] == "on"}


def admin_waits(root: Path) -> str | None:
    """The programs the relay admin shared that wait for a person here, in one line (the run's note and
    orch relay refresh); None: none waits."""
    names = [e["name"] for e in entries(root) if e["source"] == "admin" and e["state"] == "needs-ok"]
    if not names:
        return None
    what = "a program" if len(names) == 1 else "programs"
    return (
        f"The relay admin shared {what} for helpers ({', '.join(names)}): it runs here after a person's OK. "
        f"See what it runs: orch mcp list, then: orch mcp ok {names[0]}"
    )


# ------------------------------------------------------------------------------------- the writers


def _ws_file(root: Path) -> Path:
    return Path(root) / ".orch" / "mcp.json"


def _ws_doc(root: Path) -> dict:
    p = _ws_file(root)
    if not p.exists():
        return {"schema": "orch.mcp/1", "servers": {}}
    doc = _read_json(p)
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != "orch.mcp/1"
        or not isinstance(doc.get("servers"), dict)
    ):
        raise Refused("The workspace server list (.orch/mcp.json) is not readable. Fix or remove it first.")
    return doc


def _ws_write(root: Path, doc: dict) -> None:
    from orch import net

    net.write_json(_ws_file(root), doc)


def check_name(name: str) -> str:
    n = (name or "").strip()
    if not NAME_RE.match(n):
        raise Refused("A server name uses lower-case letters, digits, dash and underscore (at most 64).")
    return n


def add(
    root: Path,
    name: str,
    *,
    command: list[str] | None = None,
    url: str | None = None,
    label: str | None = None,
    block: list[str] | None = None,
    scope: list[str] | None = None,
) -> dict:
    """Add or change a workspace server. Refused for an admin name, a bad name, a bad shape or a key in its
    address or arguments. It waits for a
    person's OK (approve) before helpers get it. block: the tools helpers do not get; None keeps the list a
    server of this name already has (a change of its address never unblocks a tool), [] clears it. scope: the
    permissions its sign-in asks for, kept and cleared the same way (a program has none)."""
    name = check_name(name)
    if name in admin_names(root):
        raise Refused(f"The relay admin shares a server named {name}; choose another name.")
    if bool(command) == bool(url):
        raise Refused("Give either the program to start (after --) or an https address (--url).")
    server: dict = {"command": list(command)} if command else {"url": url}
    if label:
        server["label"] = label
    doc = _ws_doc(root)
    old = doc["servers"].get(name)
    old = old if isinstance(old, dict) else {}
    if block is None:
        block = old.get("blocked_tools")
    if scope is None and url and "scopes" in old:
        server["scopes"] = old["scopes"]
    elif scope:
        server["scopes"] = list(dict.fromkeys(scope))
    if block:
        server["blocked_tools"] = list(dict.fromkeys(block)) if isinstance(block, list) else block
    if shape(server)[0] is None:
        raise Refused(f"This server cannot be added: {shape(server)[1]}.")
    from orch import mcpimport

    if mcpimport.holds_key(root, shape(server)[0], ids_ok=True):  # the list is a plain file (ORCH-5829)
        what, how = ("its address holds a key", "") if url else ("its arguments hold a key", " --env <NAME>")
        raise Refused(
            f"This server cannot be added: {what}, and the list never holds one. "
            f"Add it without the key, then give the key once: orch mcp signin {name} --token{how}"
        )
    return put(root, name, server)


def put(root: Path, name: str, server: dict) -> dict:
    """Write one checked entry into the workspace list (add, and orch mcp import)."""
    from orch import mcpsignin

    doc = _ws_doc(root)
    if name not in doc["servers"] and len(doc["servers"]) >= MAX_SERVERS:
        raise Refused(f"The workspace list holds at most {MAX_SERVERS} servers.")
    if name not in doc["servers"]:  # a new server starts signed out, also after an older orch's remove
        mcpsignin.forget(root, name, source="workspace")
    doc["servers"][name] = server
    _ws_write(root, doc)
    return {
        "name": name,
        "version": version(server),
        "blocked_tools": blocked(server) or [],
        "scopes": scopes(server) or [],
    }


def remove(root: Path, name: str) -> bool:
    """Take a workspace server off the list, with its OK and its sign-in. False when it was not there."""
    from orch import mcpsignin

    name = (name or "").strip()
    doc = _ws_doc(root)
    if name not in doc["servers"]:
        if name in admin_names(root):
            raise Refused(f"{name} is shared by the relay admin; only the admin removes it.")
        return False
    if NAME_RE.match(name):  # a name written by hand that orch never uses has no sign-in
        # first: when the key store is busy, the server is still listed and remove can run again
        mcpsignin.forget(root, name, source="workspace")
    del doc["servers"][name]
    if isinstance(doc.get("allow"), dict):
        doc["allow"].pop(name, None)
    _ws_write(root, doc)
    _set_ok(root, name, None)
    if name not in admin_names(root):  # a shadowed entry of an admin's name: the admin's stays off
        set_off(root, name, False)
    return True


def require_person(root: Path, by: str | None = None) -> None:
    """A person's own action (the dashboard's one-time grant or a terminal outside any helper run)."""
    from orch import msgtrust

    try:
        msgtrust.require_person_via("MCP server OK", root, by)
    except Refused:
        raise Refused(
            "Only a person gives a server its OK, on the Skills page or at a terminal: orch mcp ok <name>."
        ) from None


def is_person(root: Path, by: str | None = None) -> bool:
    try:
        require_person(root, by)
    except Refused:
        return False
    return True


def approve(
    root: Path, name: str, by: str | None = None, *, checked: bool = False, seen: str | None = None
) -> dict:
    """A person's OK for the entry as it is now: a workspace server, or a program the relay admin shared.
    checked: the caller already proved the person.
    seen: the short version the person looked at (orch mcp list); refused when the entry changed since."""
    if not checked:
        require_person(root, by)
    name = check_name(name)
    admin = admin_servers(root).get(name)
    raw = workspace_servers(root).get(name) if admin is None else admin
    if name in shared_servers(root):
        raise Refused(f"{name} is shared by the relay admin and needs no OK here. See it with: orch mcp list")
    if raw is None:
        raise Refused(f"There is no workspace server named {name}.")
    program = shape(admin)[0] if admin is not None else None
    if admin is not None and not (program and program.get("command")):
        raise Refused(f"{name} is shared by the relay admin and needs no OK here. See it with: orch mcp list")
    why = shape(raw)[1]
    if admin is None and why:  # an OK changes nothing for it: say so instead of "helpers get it"
        raise Refused(f"{name} cannot be handed to helpers as it is: {why}. Change it, then give it its OK.")
    try:
        v = version(raw)
    except UnicodeEncodeError:
        where = "The relay admin can fix it" if admin is not None else "Fix it in .orch/mcp.json"
        raise Refused(f"{name} cannot get an OK: {UNREADABLE}. {where}.") from None
    digest = v.removeprefix("sha256:")
    if seen is not None:
        # as any view shows it: the short version, or the whole one with its "sha256:" in front
        looked = seen.strip().lower().removeprefix("sha256:")
        if not (
            len(looked) >= SHORT
            and hmac.compare_digest(digest[: len(looked)].encode(), looked[: len(digest)].encode())
        ):
            raise Refused(f"{name} changed since you looked at it. See it again with: orch mcp list")
    if program:
        _set_ok(root, name, program_version(program), "admin_ok")
    else:
        from orch import mcpsignin

        mcpsignin.end_other_scopes(root, name, shape(raw)[0])  # first: no OK while the old one still counts
        _set_ok(root, name, v)
    return {"name": name, "version": v, "server": raw}


def short(v: str | None) -> str | None:
    """The short version a person compares (orch mcp list, orch mcp ok --seen)."""
    return v.removeprefix("sha256:")[:SHORT] if v else None


def _set_ok(root: Path, name: str, v: str | None, key: str = "ok") -> None:
    if v is None and name not in (_record(root).get(key) or {}):
        return  # nothing to take back: no write, no key folder made for it
    with _record_lock(root):  # read and write as one step: a relay refresh at the same moment stays
        rec = _record(root)
        ok = rec.get(key) if isinstance(rec.get(key), dict) else {}
        if v is None:
            ok.pop(name, None)
        else:
            ok[name] = v
        rec[key] = ok
        _write_record(root, rec)


# ----------------------------------------------------------------------------------- the setting


def _machine(root: Path | None, key: str) -> str:
    """A person-only switch, kept per machine in the orch home keyed by the workspace's real path (like
    workspace.permissions), never in the workspace: a committed .orch/config.toml (a cloned repo, or a helper
    editing it) cannot turn it on. The same key in .orch/config.toml is ignored (ORCH-4518)."""
    from orch import config

    v = config._copies_get(root, key)
    return v if v in TOOL_MCP else "off"


def tool_mcp(root: Path | None) -> str:
    """workspace.tool_mcp: "off" (default) = helper runs get only orch's list; "on" = the tool's own servers
    stay too. Kept in the orch home, never in the workspace folder."""
    return _machine(root, SETTING)


def set_tool_mcp(root: Path, value: str) -> str:
    from orch import config

    v = (value or "").strip().lower()
    if v not in TOOL_MCP:
        raise Refused(
            "Use off (helpers get only the workspace and admin servers) or on (the tools' own too)."
        )
    config._copies_set(root, SETTING, v if v == "on" else None)
    return v


ACCOUNT_SETTING = "account_connectors"  # workspace.account_connectors = "on": the account connectors too


def account_connectors(root: Path | None) -> str:
    """workspace.account_connectors (ORCH-4407): "off" (default) = helper runs get none of a tool's
    account-wide connectors (the adapter names them); "on" = the tool loads them as it does by itself.
    Kept in the orch home, never in the workspace folder."""
    return _machine(root, ACCOUNT_SETTING)


def set_account_connectors(root: Path, value: str) -> str:
    from orch import config

    v = (value or "").strip().lower()
    if v not in TOOL_MCP:
        raise Refused("Use off (helpers here get no account connectors) or on (they get them).")
    config._copies_set(root, ACCOUNT_SETTING, v if v == "on" else None)
    return v


def account_off_env(adapter: dict, root: Path | None) -> dict:
    """The settings that keep a tool's account-wide connectors out of one helper run: its adapter's
    `account_connectors.off_env`, unless the workspace turned them on."""
    spec = adapter.get("account_connectors")
    if not isinstance(spec, dict) or account_connectors(root) == "on":
        return {}
    return {str(k): str(v) for k, v in (spec.get("off_env") or {}).items()}


def handover_reach(names: list[str], root: Path | None = None) -> dict[str, str]:
    """{tool label: how it gets the workspace's servers} for the tools named, from adapter data only (no tool
    is started): "yes", "version" (only a version with the start option it needs) or "no" (orch cannot hand
    them to it)."""
    from orch import adapters

    out: dict[str, str] = {}
    for n in names:
        try:
            a = adapters.load(n, root)
        except Exception:  # noqa: BLE001 - an unknown tool is left out
            continue
        spec = a.get("mcp_handover")
        label = a.get("label") or n
        if not isinstance(spec, dict):
            out[label] = "no"
        elif spec.get("if_help_has"):
            out[label] = "version"
        else:
            out[label] = "yes"
    return out


def call_id(meta: dict) -> str | None:
    """The helper tool's own id of a tool call, from its `_meta` (`call_id` in a tool's adapter data)."""
    from orch import adapters

    for n in adapters.builtin_names():
        key = (adapters.load(n).get("mcp_handover") or {}).get("call_id")
        if key and isinstance(meta.get(key), str):
            return meta[key]
    return None


def account_tools(names: list[str], root: Path | None = None) -> list[dict]:
    """[{tool, label}] for the tools named with account-wide connectors (adapter `account_connectors`)."""
    from orch import adapters

    out = []
    for n in names:
        try:
            a = adapters.load(n, root)
        except Exception:  # noqa: BLE001
            continue
        spec = a.get("account_connectors")
        if isinstance(spec, dict) and spec.get("label"):
            out.append({"tool": a.get("label") or n, "label": str(spec["label"])[:64]})
    return out


# --------------------------------------------------------------------------------- the handover


def _toml_str(s: str) -> str:
    # a JSON string is a TOML basic string, except DEL: TOML wants it escaped
    return json.dumps(s, ensure_ascii=False).replace("\x7f", "\\u007F")


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return _toml_str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_toml_str(k)} = {_toml(x)}" for k, x in v.items()) + " }"
    raise ValueError("not a TOML value")


def _fill(text: str, home: Path, folder: Path, tool_home: Path | None) -> str:
    out = text.replace("{home}", str(home)).replace("{folder}", str(folder))
    return out.replace("{tool_home}", str(tool_home)) if tool_home is not None else out


def _up_to_project(folder: Path) -> list[Path]:
    """The folder and the ones above it up to its git project (only itself outside a project): a tool that
    reads its project settings in each of them."""
    up = [folder, *folder.parents]
    top = next((i for i, f in enumerate(up) if (f / ".git").exists()), 0)
    return up[: top + 1]


def own_servers(
    spec: dict, folder: Path, account_home: Path | None = None, environ: dict | None = None
) -> dict[str, dict]:
    """The tool's own servers (`own` places of its mcp_handover), read only. Missing or odd files: none."""
    from orch.home import personal_home

    env = os.environ if environ is None else environ
    home = personal_home() if account_home is None else account_home
    tool_home = None
    if spec.get("home_env") or spec.get("home"):
        tool_home = (
            Path(env[spec["home_env"]])
            if spec.get("home_env") and env.get(spec["home_env"])
            else (home / spec.get("home", ""))
        )
    out: dict[str, dict] = {}
    places = [
        (loc, Path(_fill(loc["file"], home, f, tool_home)))
        for loc in spec.get("own") or []
        for f in (_up_to_project(folder) if loc.get("parents") else [folder])
    ]
    for loc, path in places:
        try:
            text = path.read_text(encoding="utf-8")
            doc = tomllib.loads(text) if loc.get("format") == "toml" else json.loads(text)
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        for key in loc.get("path") or []:
            key = _fill(key, home, folder, tool_home)  # a folder key: a tool's per-project servers
            doc = doc.get(key) if isinstance(doc, dict) else None
        for name, server in (doc if isinstance(doc, dict) else {}).items():
            if isinstance(name, str) and isinstance(server, dict):
                out.setdefault(name, server)
    return out


def left_out(
    root: Path | None,
    name: str,
    *,
    folder: Path | None = None,
    account_home: Path | None = None,
    environ: dict | None = None,
    ask_tool: bool = True,
) -> list[str]:
    """ORCH-4563: the names of the tool's own MCP servers a helper run of it does not get, because
    workspace.tool_mcp is off and they are not on orch's list. Read only, never raises. ask_tool False: a tool
    whose behaviour depends on its --help is not asked (orch doctor runs no tool), so it counts as none."""
    from orch import adapters

    if root is None or tool_mcp(root) != "off":
        return []
    try:
        a = adapters.load(name, root)
        spec = a.get("mcp_handover")
        if not spec or not spec.get("own"):
            return []
        binary = (a.get("detect") or {}).get("binary")

        def has(word: str | None) -> bool:
            return not word or (ask_tool and _has_help(binary, word))

        if not has(spec.get("if_help_has")):
            return []  # nothing is handed over: the tool keeps its own servers
        fmt = spec.get("format")
        if fmt in ("servers-json/1", "local-json/1"):
            off = spec.get("own_off")
            if not spec.get("strict_args") and not (off and has(off.get("if_help_has"))):
                return []
        elif fmt != "toml-table/1":
            return []
        servers = handed(root)
        own = own_servers(spec, Path(folder or root), account_home, environ)
        return sorted(n for n in own if n not in servers)
    except Exception:  # noqa: BLE001 - only a warning: nothing readable, nothing to say
        return []


LEFT_OUT_FIX = "Keep them: orch config set workspace.tool_mcp on, or move them into orch: orch mcp import."


def left_out_fact(label: str, names: list[str]) -> str | None:
    """ORCH-4563: which own servers a helper run leaves out, in plain words (run note and orch doctor)."""
    if not names:
        return None
    clean = ["".join(c for c in n if c.isprintable())[:64] for n in names[:5]]  # names from a folder file
    shown = ", ".join(clean) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return (
        f"{label} does not get its own MCP servers in helper runs ({shown}): "
        "the workspace gives helpers only its own list."
    )


def left_out_note(label: str, names: list[str]) -> str | None:
    fact = left_out_fact(label, names)
    return f"{fact} {LEFT_OUT_FIX}" if fact else None


def _door(run: str, name: str) -> str:
    from orch import mcpdoor

    return f"{mcpdoor.place(run)}/{name}"


def json_doc(names: list[str], run: str, *, tools: bool = False) -> dict:
    """The per-run file of a tool that reads its servers from one JSON file. tools: with a list of the tools
    it may use (all: the door leaves the blocked ones out)."""
    from orch import mcpdoor

    out = {}
    for name in names:
        out[name] = {
            "type": "http",
            "url": _door(run, name),
            "headers": {"Authorization": f"Bearer {mcpdoor.key_place(run)}"},
            **({"tools": ["*"]} if tools else {}),
        }
    return {"mcpServers": out}


def _off(server: dict) -> dict:
    """An own server turned off. With a stand-in for its program or address: the tool may not load the file
    orch found it in (a project it does not trust), and an entry with neither stops the tool from starting."""
    return {"enabled": False, **({"url": "http://127.0.0.1"} if "url" in server else {"command": "off"})}


def toml_table(names: list[str], run: str, own: dict[str, dict], strict: bool) -> tuple[dict, dict[str, str]]:
    """The `mcp_servers` inline table for a config override (toml-table/1), and {name: the other name it got}.
    The tool merges the table into its own list: with strict, every own server is turned off. An own
    server of the same name would be merged with orch's (its keys and tool filters, or a tool that does not
    start at all), so orch's gets another name there. The run's key is named, never written (a command line is
    readable by other programs)."""
    from orch import mcpdoor, mcpwaits

    table: dict = {name: _off(server) for name, server in own.items()} if strict else {}
    renamed: dict[str, str] = {}
    taken = {*own, *names}
    for name in names:
        shown = name
        if name in own:
            tries = (f"{name[:56]}_orch{n}" for n in range(2, len(taken) + 3))
            shown = next(x for x in (f"{name[:56]}_orch", *tries) if x not in taken)
            taken.add(shown)
            renamed[name] = shown
        table[shown] = {
            "url": _door(run, name),
            "enabled": True,
            "bearer_token_env_var": mcpdoor.KEY_ENV,
            "tool_timeout_sec": mcpwaits.WAIT + 300,  # a call may wait for the person to sign in again
        }
    return table, renamed


def _insert(argv: list[str], extra: list[str]) -> list[str]:
    """extra goes before the `--` that starts the prompt, or at the end: the leading words stay where the
    rest of orch looks for them."""
    i = argv.index("--") if "--" in argv else len(argv)
    return [*argv[:i], *extra, *argv[i:]]


def _has_help(binary: str | None, word: str) -> bool:
    from orch import adapters

    return bool(binary) and word in adapters._help_text(binary)


def run_file(root: Path, run: str) -> Path:
    from orch import runs

    return runs.run_dir(root) / f"mcp-{run}.json"


def hand_over(
    root: Path,
    name: str,
    argv: list[str] | None,
    run: str,
    *,
    folder: Path | None = None,
    account_home: Path | None = None,
    environ: dict | None = None,
) -> tuple[list[str] | None, str | None]:
    """The argv of one helper start with orch's server list in it, and a note (None when everything went).
    A tool without `mcp_handover` (or whose installed version lacks the start option it needs) is left as it
    is, with a note. A start is never blocked by this, but for one case (OwnServersStay, ORCH-5176): the
    tool's own servers must stay out (workspace.tool_mcp off) and are too many to turn off."""
    from orch import adapters

    if not argv:
        return argv, None
    try:
        a = adapters.load(name, root)
        spec = a.get("mcp_handover")
        label = a.get("label") or name
        servers, waits = handed(root), admin_waits(root)
        strict = tool_mcp(root) == "off"
        if not spec:
            return argv, (
                f"{label} does not get the workspace's MCP servers: orch cannot hand them to it."
                if servers
                else None
            )
        binary = (a.get("detect") or {}).get("binary")
        need = spec.get("if_help_has")
        if need and not _has_help(binary, need):
            return argv, (
                f"{label} does not get the workspace's MCP servers: this version has no way to take them."
                if servers
                else None
            )
        folder = Path(folder or root)
        fmt = spec.get("format")
        extra: list[str] = []
        renamed: dict[str, str] = {}
        if fmt in ("servers-json/1", "local-json/1"):
            doc = json_doc(list(servers), run, tools=fmt == "local-json/1")
            # ORCH-7070: the services of the plugins turned off for this run, where the run may have the
            # tool's own (strict leaves them out with the plugin or without)
            from orch import ownskills

            kept = {} if strict else ownskills.plugin_servers(a, root)
            for n, server in kept.items():
                doc["mcpServers"].setdefault(n, server)
            if not servers and not kept and not strict:
                return argv, waits
            f = run_file(root, run)
            f.parent.mkdir(parents=True, exist_ok=True)
            from orch import runs

            runs._atomic(f, json.dumps(doc, indent=2) + "\n", 0o600)
            extra += [x.replace("{mcp_file}", str(f)) for x in spec.get("args") or []]
            if strict:
                extra += list(spec.get("strict_args") or [])
                off = spec.get("own_off")
                if off and (not off.get("if_help_has") or _has_help(binary, off["if_help_has"])):
                    for own in sorted(own_servers(spec, folder, account_home, environ)):
                        if own not in servers:
                            extra += [x.replace("{name}", own) for x in off["args"]]
        elif fmt == "toml-table/1":
            own = own_servers(spec, folder, account_home, environ)
            table, renamed = toml_table(list(servers), run, own, strict)
            if not table:
                return argv, waits
            text = _toml(table)
            if len(text) > MAX_TABLE:
                note = f"{label} did not get the workspace's MCP servers: the list is too long to hand over."
                if not strict or not own:
                    return argv, note
                # the tool's own servers stay off all the same (a cloned project's file can hold many)
                text = _toml({n: _off(server) for n, server in own.items()})
                if len(text) > MAX_TABLE:
                    raise OwnServersStay(
                        f"{label} has too many MCP servers of its own here to turn them off, so it was not "
                        "started. Remove some from its config file (also the one in this folder), or let "
                        "helpers use them: orch config set workspace.tool_mcp on"
                    )
                return _insert(argv, [x.replace("{mcp_table}", text) for x in spec.get("args") or []]), note
            extra += [x.replace("{mcp_table}", text) for x in spec.get("args") or []]
        else:
            return argv, None
        out = _insert(argv, extra)
        also = ", ".join(f"{n} is {new}" for n, new in renamed.items())
        notes = [f"{label} has its own MCP servers of the same name, so there {also}." if also else None]
        notes.append(
            left_out_note(
                label, left_out(root, name, folder=folder, account_home=account_home, environ=environ)
            )
        )
        notes.append(waits)
        return out, " ".join(n for n in notes if n) or None
    except OwnServersStay:
        raise
    except Exception as e:  # noqa: BLE001 - a start is never blocked by the server list
        return argv, f"The workspace's MCP servers were not handed over: {str(e)[:200]}"

"""Move MCP servers set up inside a helper tool into the workspace's one list (`orch mcp import`, ORCH-4622).

Reads the tools' own servers (mcplist.own_servers, places from agents/base.json), never writes a tool's file:
the tool's own copy keeps working outside orch until the person removes it there.
- The list gets only the shape of a server (mcplist.add): a program with its arguments, or an https address.
- One key per server moves into orch's key store (mcpsignin.save_token): a header of an address, or one
  variable of a program. A `${VAR}` or a named variable is read from the person's own environment.
- A server from a file in the workspace folder (it may have come with a cloned project) moves without the OK
  and without reading any variable: the person looks at it and gives the OK (orch mcp ok).
- What orch cannot keep is said and nothing is moved: a key inside the arguments or the address, more than one
  key or setting, a limit on the tools. No message ever holds a value.
- A program that opens its own browser to sign in is marked `signin: computer`: orch cannot catch that.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from orch import mcplist
from orch.errors import Refused

# programs that sign in to an https server in a browser they open themselves
OWN_BROWSER = re.compile(r"(?i)^(?:.*[\\/])?mcp-remote(?:@.*|\.cmd|\.exe)?\Z")
# settings of a tool's entry that change nothing about which server runs or what it may do
DROPPED = frozenset(
    {"startup_timeout_sec", "startup_timeout_ms", "tool_timeout_sec", "timeout", "description", "alwaysLoad"}
)
SWITCHES = frozenset({"enabled", "disabled"})
ENV_KEYS = frozenset({"env", "env_vars"})
HEADER_KEYS = frozenset({"headers", "http_headers", "env_http_headers", "bearer_token_env_var"})
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")  # anywhere in a value
KEY_NAME = re.compile(
    r"(?i)(?:^|[^a-z])(?:[a-z]*key|[a-z]*token|[a-z]*secret|password|passwd|pwd|pat|auth|authorization|"
    r"bearer|credentials?|sig[a-z]*)\Z"
)
ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")  # also inside an argument
UUID = re.compile(r"(?i)(?<![0-9a-z])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-z])")
RANDOM = re.compile(r"[A-Za-z0-9_+=~-]{16,}\Z")


# ----------------------------------------------------------------------------------- what the tools have


def tools(root: Path) -> list[tuple[str, str, dict]]:
    """[(tool, its label, its mcp_handover)] of every tool orch knows the server files of."""
    from orch import adapters

    out = []
    for name in adapters.builtin_names():
        try:
            a = adapters.load(name, root)
        except Exception:  # noqa: BLE001 - an unreadable adapter has nothing to offer
            continue
        spec = a.get("mcp_handover")
        if isinstance(spec, dict) and spec.get("own"):
            out.append((name, a.get("label") or name, spec))
    return out


def found(root: Path, *, account_home: Path | None = None, environ: dict | None = None) -> list[dict]:
    """Every server set up inside a tool, with what a move would do (plan), by name then tool. Holds keys:
    print only public()."""
    env = os.environ if environ is None else environ  # not a copy: Windows looks names up in any case
    there = mcplist.workspace_servers(root)
    admin = mcplist.admin_names(root)
    out = []
    for tool, label, spec in tools(root):
        mine = {}
        for folder in (False, True):  # the person's own files win over the folder's on one name
            places = [loc for loc in spec["own"] if loc["file"].startswith("{folder}") == folder]
            for name, raw in mcplist.own_servers({**spec, "own": places}, root, account_home, env).items():
                mine.setdefault(name, (raw, folder))
        for name, (raw, folder) in mine.items():
            row = {"name": name, "tool": tool, "label": label, "raw": raw, "folder": folder}
            row.update(plan(root, name, raw, {} if folder else env))
            row["there"] = "admin" if row["as"] in admin else ("orch" if _same(there, row) else None)
            out.append(row)
    return sorted(out, key=lambda r: (r["name"], r["tool"]))


def _same(there: dict, row: dict) -> bool:
    """The workspace list has this very server under this name already, blocked tools and scopes aside."""
    mine = there.get(row["as"]) or {}
    return bool(mine) and row["entry"] is not None and _shape(mine) == _shape(row["entry"])


def _shape(entry: dict):
    """The server an entry stands for, its blocked tools and scopes aside."""
    return mcplist.shape({k: v for k, v in entry.items() if k not in ("blocked_tools", "scopes")})[0]


def slug(name: str) -> str:
    """The name in orch's list: lower-case, anything else than a-z 0-9 _ - as one dash."""
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:64]


def _fill(value: str, env: dict) -> str | None:
    """The value a tool would use: every `${VAR}` and `${VAR:-default}` in it from the environment; None =
    one of them is not set (the text with the variable's name in it is never the value)."""
    if not VAR.search(value):
        return value
    parts = [(env.get(m[1]) or m[2]) for m in VAR.finditer(value)]
    if not all(parts):
        return None
    return VAR.sub(lambda m: env.get(m[1]) or m[2], value.strip())


def _names(words) -> str:
    """Names from a tool's file in a message: printable, short, never a value."""
    clean = ["".join(c for c in str(w) if c.isprintable())[:40] for w in sorted(words, key=str)]
    return ", ".join(clean[:4]) + (f" and {len(clean) - 4} more" if len(clean) > 4 else "")


def _is_address(raw: dict) -> bool:
    """Whether a tool's entry names an address. An empty value says nothing (plan drops it), so a program
    with `"url": []` beside it is a program."""
    return raw.get("url") not in (None, {}, [], "")


def plan(root: Path, name: str, raw: dict, env: dict) -> dict:
    """{as, entry, key, need, own_signin, off, dropped, why} for one server of a tool. entry: what the list
    gets, None when it cannot move (why, in plain words). key: {value, header} or {value, env}. need: the name
    of a key that is not there to move."""
    out = {
        "as": slug(name),
        "entry": None,
        "key": None,
        "need": None,
        "own_signin": False,
        "off": raw.get("enabled") is False or raw.get("disabled") is True,
        "dropped": sorted(k for k in raw if k in DROPPED),
        "why": None,
    }
    http = _is_address(raw)
    skip = DROPPED | SWITCHES | (HEADER_KEYS if http else ENV_KEYS)
    if raw.get("tools") == ["*"]:
        skip = skip | {"tools"}
    # tools turned off by their exact names are kept as the entry's blocked tools (ORCH-5410); a list of the
    # allowed ones is not: moved without it, helpers could use more of the server than the person allowed
    if {k for k in raw if k in ("tools", "enabled_tools")} - skip:
        out["why"] = "it limits which of its tools may be used, and orch cannot keep that limit yet"
        return out
    off = mcplist.blocked({"blocked_tools": raw.get("disabled_tools", [])})
    if off is None:
        out["why"] = f"it turns tools off, and orch keeps only up to {mcplist.MAX_BLOCKED} exact tool names"
        return out
    skip = skip | {"disabled_tools"}
    # an empty value says nothing (one tool writes "env": {}); a key field of the other kind is an odd entry
    entry = {k: v for k, v in raw.items() if k not in skip and v not in (None, {}, [], "")}
    if entry.get("type") in ("streamable-http", "streamable_http"):
        entry["type"] = "http"
    if not http and entry.get("type") in ("stdio", "local"):
        entry.pop("type")
    shape, why = mcplist.shape(entry)
    if shape is None:
        out["why"] = "".join(c for c in why if c.isprintable())[:200]
        return out
    if holds_key(root, shape):
        out["why"] = (
            "its address holds a key" if http else "its arguments hold a key"
        ) + ", and the list never holds one"
        return out
    if http:
        entry = {"url": shape["url"], **({"type": shape["type"]} if shape.get("type") else {})}
        if shape.get("scopes"):  # its sign-in here asks for no more than the tool's did (ORCH-4563)
            entry["scopes"] = shape["scopes"]
        found_key = _header_key(raw, env)
    else:
        entry = {"command": [shape["command"], *shape["args"]]}
        found_key = _env_key(raw, env)
        out["own_signin"] = any(OWN_BROWSER.match(w) for w in entry["command"])
    key, need = found_key.get("key"), found_key.get("need")
    why = found_key.get("why") or key_problem(root, out["as"], key, need, http)
    if why:
        out["why"] = why
        return out
    out["own_signin"] = out["own_signin"] and not (key or need)
    if off:
        entry["blocked_tools"] = off
    out.update(entry=entry, key=key, need=need)
    return out


def key_problem(
    root: Path, name: str, key: dict | None, need: str | None = None, http: bool = False
) -> str | None:
    """Why orch's key store would not take this key (its rules, in words that fit a move), or None."""
    from orch import mcpsignin

    var = key.get("env") if key else (None if http else need)
    header = key.get("header") if key else (need if http else None)
    if var:
        try:
            mcpsignin._check_env(root, name, var)
        except Refused as e:
            if "already gets its key" in str(e):
                return f"another server here already gets its key as {_names([var])}"
            return f"orch cannot hand a key over under the name {_names([var])}"
    if header:
        try:
            mcpsignin._check_header(header)
        except Refused:
            return f"orch cannot hand a key over in the header {_names([header])}"
    if key:
        try:
            mcpsignin.check_token(key["value"])
        except Refused:
            return "its key is not one orch can keep (one line, at least 8 characters)"
    return None


def _env_key(raw: dict, env: dict) -> dict:
    """The one key of a program: {key} / {need} / {why} / {}."""
    table, names = raw.get("env") or {}, raw.get("env_vars") or []
    if not isinstance(table, dict) or not isinstance(names, list):
        return {"why": "its settings are not readable"}
    if not all(isinstance(v, str) for v in table.values()):
        return {"why": "its settings are not readable"}
    values = {str(k): _fill(v, env) for k, v in table.items()}
    for n in names:  # passed on from the environment, by name
        n = n.get("name") if isinstance(n, dict) else n
        if isinstance(n, str):
            values.setdefault(n, env.get(n))
    if not values:
        return {}
    if len(values) > 1:
        return {"why": f"it has {len(values)} settings ({_names(values)}); orch keeps one key per server"}
    var, value = next(iter(values.items()))
    if not KEY_NAME.search(var):
        return {
            "why": f"it has a setting of its own ({_names([var])}) that is not a key; orch keeps only a key"
        }
    return {"key": {"value": value, "env": var}} if value else {"need": var}


def _header_key(raw: dict, env: dict) -> dict:
    """The one key of an https server: {key} / {need} / {why} / {}."""
    values: dict[str, str | None] = {}
    for field in ("headers", "http_headers"):
        table = raw.get(field) or {}
        if not isinstance(table, dict) or not all(isinstance(v, str) for v in table.values()):
            return {"why": "its headers are not readable"}
        for h, v in table.items():
            m = re.match(r"(?i)^(bearer\s+)(.*)\Z", v.strip())
            got = _fill(m[2] if m else v, env)
            values[str(h)] = (m[1] + got if m else got) if got else None
    table = raw.get("env_http_headers") or {}
    if not isinstance(table, dict):
        return {"why": "its headers are not readable"}
    for h, var in table.items():
        values[str(h)] = env.get(str(var))
    var = raw.get("bearer_token_env_var")
    if var:
        values["Authorization"] = f"Bearer {env[str(var)]}" if env.get(str(var)) else None
    if not values:
        return {}
    if len(values) > 1:
        return {"why": f"it has {len(values)} headers ({_names(values)}); orch keeps one key per server"}
    header, value = next(iter(values.items()))
    if value is None:
        return {"need": header}
    if header.lower() == "authorization":
        m = re.match(r"(?i)^bearer\s+(.+)\Z", value.strip())
        if not m:
            return {"why": "it signs in with another kind of Authorization header than a Bearer token"}
        return {"key": {"value": m[1], "header": None}}
    return {"key": {"value": value, "header": header}}


def _random(word: str) -> bool:
    return bool(RANDOM.match(word)) and any(c.isalpha() for c in word) and len(re.findall(r"\d+", word)) >= 3


def _address_holds_key(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return True  # not readable: not known to be free of a key
    pairs = parse_qsl(parts.query, keep_blank_values=True) + parse_qsl(parts.fragment)
    return (
        bool(parts.password)
        or parts.username not in (None, "", "git")  # a token is often given as the user name
        or any(v and (KEY_NAME.search(k) or _random(v)) for k, v in pairs)
        or any(_random(unquote(p)) for p in parts.path.split("/"))
    )


def holds_key(root: Path, shape: dict, *, ids_ok: bool = False) -> bool:
    """Whether the arguments or the address carry a key. Rather once too often. ids_ok (orch mcp add): a plain
    UUID, as in the address of one company's tenant, is no key unless its name says so; a server a move
    refuses only for that can still be added by hand."""
    from orch import secretscan

    url = shape.get("url")
    words = [url] if url else [shape["command"], *shape["args"]]
    if secretscan.find("\n".join([*words, " ".join(words)]), root, strict=False):
        return True
    if ids_ok:
        words = [UUID.sub("id", w) for w in words]
    if any(_address_holds_key(u) for w in words for u in ADDRESS.findall(w)):
        return True
    if url:
        return False
    for i, w in enumerate(words):
        name, sep, value = w.partition("=")
        if sep and value and KEY_NAME.search(name):
            return True
        after = words[i + 1] if i + 1 < len(words) else ""
        if w.startswith("-") and not sep and KEY_NAME.search(w) and after and not after.startswith("-"):
            return True
        if re.match(r"(?i)^[a-z0-9-]*(authorization|key|token|secret)[a-z0-9-]*\s*:\s*\S", w):
            return True  # a header given as one word
        if _random(w) or (sep and _random(value)):
            return True
    return False


def public(row: dict) -> dict:
    """What may be shown of one server: names only, as the inventory does (no argument, path or value)."""
    from orch import inventory

    raw = row["raw"]
    http = _is_address(raw)
    k = row["key"]
    return {
        "name": row["name"],
        "tool": row["tool"],
        "label": row["label"],
        "as": row["as"],
        "program": None if http else inventory._program(raw),
        "host": inventory._host(raw) if http else None,
        "state": "there" if row["there"] else ("cannot" if row["why"] else "can"),
        "there": row["there"],
        "why": row["why"],
        "has_key": bool(k),
        "needs_key": row["need"],
        "own_signin": row["own_signin"],
        "off_in_tool": row["off"],
        "from_folder": row["folder"],
    }


# -------------------------------------------------------------------------------------------- the move


def require_person(root: Path, by: str | None = None) -> None:
    """A move gives helpers a program to run and hands orch a key: a person's own action, like the OK."""
    if not mcplist.is_person(root, by):
        raise Refused(
            "Only a person moves a server into orch, at a terminal: orch mcp import <name>. "
            "Ask them on your ticket with orch ask."
        )


def choose(rows: list[dict], name: str, tool: str | None) -> dict:
    """The one server a person named (its name in the tool, or the name it gets in orch)."""
    mine = [r for r in rows if r["name"] == name] or [r for r in rows if r["as"] == name]
    if tool:
        mine = [r for r in mine if r["tool"] == tool]
    if not mine:
        where = f" in {tool}" if tool else " in a helper tool"
        raise Refused(f"There is no server named {_names([name])}{where}. See them with: orch mcp import")
    ok = [r for r in mine if not r["why"]] or mine
    if len(ok) < len(mine):  # one of them cannot move: never quietly the other tool's
        which = " or ".join(f"--from {t}" for t in sorted({r["tool"] for r in mine}))
        raise Refused(f"{_names([name])} is set up in more than one tool. Say which: {which}")
    first = next((r for r in ok if r["key"] and not r["folder"]), ok[0])
    for r in ok:
        other_key = r["key"] and first["key"] and r["key"] != first["key"]
        # the blocked tools count here: never quietly the tool's entry that blocks fewer
        differs = r["why"] is None and mcplist.shape(r["entry"])[0] != mcplist.shape(first["entry"])[0]
        if differs or (r["why"] is None and other_key):
            which = " or ".join(f"--from {t}" for t in sorted({x["tool"] for x in ok}))
            raise Refused(f"{_names([name])} is set up differently in more than one tool. Say which: {which}")
    return first


def move(
    root: Path,
    names: list[str],
    *,
    tool: str | None = None,
    rename: str | None = None,
    own_signin: bool = False,
    by: str | None = None,
    account_home: Path | None = None,
    environ: dict | None = None,
) -> list[dict]:
    """Move the named servers into the workspace list with this person's OK, their keys into the key store.
    Everything is checked first: when one cannot move, none does."""
    from orch import mcpsignin

    require_person(root, by)
    names = list(dict.fromkeys(names))
    if rename and len(names) != 1:
        raise Refused("--as gives one server another name: name one server.")
    rows = found(root, account_home=account_home, environ=environ)
    there, admin = mcplist.workspace_servers(root), mcplist.admin_names(root)
    todo: dict[str, dict] = {}
    variables: dict[str, str] = {}
    for name in names:
        row = dict(choose(rows, name, tool))
        shown = _names([name])
        if row["why"]:
            raise Refused(f"{shown} cannot move: {row['why']}. Nothing was moved.")
        new = mcplist.check_name(rename) if rename else row["as"]
        if not new:
            raise Refused(f"{shown} needs a name for orch's list: orch mcp import <name> --as <new name>")
        if new in admin:
            raise Refused(f"The relay admin shares a server named {new}. Use another name with --as.")
        if new in todo:
            raise Refused(f"Two of these servers would be named {new}. Move one of them alone, with --as.")
        row["as"] = new
        old = there.get(new)
        if old is not None and not _same(there, row):
            raise Refused(f"The workspace has another server named {new}. Use another name with --as.")
        if own_signin and "url" in row["entry"]:
            raise Refused(f"{new} is an https address: orch signs in to it with orch mcp signin {new}.")
        if old and old.get("label"):  # the name a person gave it here stays
            row["entry"] = {**row["entry"], "label": old["label"]}
        if old and mcplist.blocked(old) is None:
            raise Refused(
                f"The blocked tools of {new} in the workspace list cannot be read. Nothing was moved."
            )
        if old and old.get("blocked_tools"):  # moving a server in again never unblocks a tool
            both = [*old["blocked_tools"], *row["entry"].get("blocked_tools", [])]
            row["entry"] = {**row["entry"], "blocked_tools": list(dict.fromkeys(both))}
            if mcplist.blocked(row["entry"]) is None:
                raise Refused(
                    f"{new} would block more than {mcplist.MAX_BLOCKED} tools, and the list holds no more. "
                    "Nothing was moved."
                )
        if old and "scopes" in old:  # nor does its sign-in ask for more
            if mcplist.scopes(old) is None:
                raise Refused(
                    f"The sign-in scopes of {new} in the workspace list cannot be read. Nothing was moved."
                )
            row["entry"] = {**row["entry"], "scopes": old["scopes"]}
        row["own_signin"] = own_signin or row["own_signin"] or (old or {}).get("signin") == "computer"
        if row["own_signin"]:
            row["entry"]["signin"] = "computer"
        key = row["key"]
        # orch's own sign-in is never replaced by the tool's older key; one left of a removed server does
        # not count: a server new on the list starts signed out (mcplist.put forgets it, ORCH-4847)
        row["kept"] = (
            old is not None
            and mcpsignin.state(root, new, "workspace", mcplist.shape(row["entry"])[0]) == "signed-in"
        )
        if key and not row["kept"]:
            why = key_problem(root, new, key)
            var = key.get("env")
            if var and var in variables:
                why = f"{variables[var]} gets its key as {var} too"
            if why:
                raise Refused(f"{shown} cannot move: {why}. Nothing was moved.")
            if var:
                variables[var] = new
        todo[new] = row
    if len(set(there) | set(todo)) > mcplist.MAX_SERVERS:
        raise Refused(f"The workspace list holds at most {mcplist.MAX_SERVERS} servers. Nothing was moved.")
    oks = mcplist.oks(root)
    for new, row in todo.items():
        # a file in the folder is not the person's word: its server waits for the OK like any new one
        same = oks.get(new) == mcplist.version(row["entry"])
        # one that differs from the person's last OK (say, its blocked tools were taken out) is asked again;
        # the mark "signs in on this computer" is only shown and may come later
        plain = {k: v for k, v in row["entry"].items() if k != "signin"}
        row["changed"] = new in oks and not same and oks[new] != mcplist.version(plain)
        row["waits"] = row["changed"] or (row["folder"] and not same)
    done: list[dict] = []
    written: list[str] = []
    try:
        for new, row in todo.items():
            written.append(new)
            mcplist.put(root, new, row["entry"])
            if row["waits"]:
                continue
            seen = mcplist.version(row["entry"]).removeprefix("sha256:")
            mcplist.approve(root, new, by, checked=True, seen=seen)
            key = row["key"]
            if key and not row["kept"]:  # only a server with its OK can get a key
                mcpsignin.save_token(root, new, key["value"], header=key.get("header"), env=key.get("env"))
    except BaseException:
        for new in written:  # all or none: the list, the OKs and the keys as they were
            with contextlib.suppress(Exception):
                if not todo[new]["kept"]:
                    mcpsignin.forget(root, new)
                if new in there:
                    mcplist.put(root, new, there[new])
                    mcplist._set_ok(root, new, oks.get(new))
                else:
                    mcplist.remove(root, new)
        raise
    for new, row in todo.items():
        key = row["key"]
        done.append(
            {
                "name": new,
                "from": row["tool"],
                "label": row["label"],
                "server": row["entry"],
                "key": "kept" if row["kept"] else (("waits" if row["waits"] else "moved") if key else None),
                "needs_ok": mcplist.short(mcplist.version(row["entry"])) if row["waits"] else None,
                "changed": row["changed"],
                "needs_key": row["need"] if not row["kept"] else None,
                "own_signin": row["own_signin"],
                "dropped": row["dropped"],
            }
        )
    return done

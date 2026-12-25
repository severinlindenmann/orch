"""MCP Apps (ORCH-4614): the small app pages connected MCP servers offer with a tool answer, and their
calls.

`keep` stores one app as one file, `.orch/local/mcp-apps/<id>.json` = {"html", "server", "tools", "ui"};
the id is the sha256 of the file itself. So the page, its server, the outside addresses it declared and
the tools it may call are one thing: changed on disk it is no longer found, and two servers that offer
the same page never share an entry (one could otherwise give the other's page its own addresses). orch's MCP
door (mcpdoor.py, ORCH-4670) writes it; a page that shows it reads it with `load` and shows it locked in (the
dashboard's mcpapps.py).

`answer` puts one tool answer that has an app into the chat session it was given in: one file in
`.orch/local/mcp-answers/<ticket id>/`, read back with `answers`. Input and result go through the secret scan
first; an answer that cannot be shown is kept without them and says why (`problem`). `attach` puts each on the
helper's message it belongs to, with what the page shows for it.

An app runs only after a person said yes (ORCH-4673): for one answer (`choose`), or for its server
(`allow_server`). The yes for a server is kept in `.orch/local/mcp-app-servers.json` with the server it was
given to and the outside addresses the person saw; an app that names another address asks again. `shown` hands
out what an app gets, and only after the yes.

`call` is the only way an app reaches its server. It checks, in this order: the app is kept, its server
is still one helpers get here, the tool is one the server offers to apps and the workspace did not block, at
most RATE calls a minute, and the person's yes for a tool that is not marked read-only. Every call, also a
refused one, is one line in `.orch/local/mcp-calls.jsonl` (time, server, tool, outcome, sha256 of the
arguments, and who said yes when a yes was needed), never what was in it: a name the server does not offer is
text the app chose, so it is there only as its sha256.
"""

from __future__ import annotations

import base64
import bisect
import contextlib
import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from orch.statefile import Busy, locked, read_json

MIME = "text/html;profile=mcp-app"
MAX_PAGE = 512 * 1024  # bytes of one app page
MAX_FILE = 4 * MAX_PAGE  # the page as JSON text, with its server's facts
MAX_TOOLS = 100
MAX_ARGS = 64 * 1024  # characters of one call's arguments
MAX_ANSWER = 512 * 1024  # characters of one call's answer
RATE = 10  # calls a minute of one app
MAX_SHOWN = 64 * 1024  # characters of a tool answer's input, and of its result, kept for its app
KEEP_ANSWERS = 100  # answers with an app kept per chat, the newest
EXTENSION = "io.modelcontextprotocol/ui"
LOG_MAX = 1024 * 1024  # bytes; then the log starts over and the full one stays as mcp-calls.1.jsonl
APP_ID = re.compile(r"[0-9a-f]{64}")
TOOL = re.compile(r"[A-Za-z0-9_./-]{1,128}")
ANSWER_ID = re.compile(r"[0-9]{20}-[0-9a-f]{8}")
CHOICES = ("once", "always", "no", "ask")  # what a person says to one app; "ask": Show it, after Not now
MAX_DOMAINS = 16  # per list
MAX_ADDRESSES = 200  # kept for one server
# One label: letters, digits and inner dashes; punycode (xn--) is refused so a look-alike name cannot pass.
_LABEL = r"(?!xn--)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"(?:\*\.)?{_LABEL}(?:\.{_LABEL})+")
# 10.0.0.1 and other endings that are a number: an address, not a name. A browser reads 0x7f.0x1 as 127.0.0.1.
_TLD_NUM = re.compile(r".*\.(?:[0-9]+|0x[0-9a-f]*)")
_LOCAL_END = (".localhost", ".local", ".internal", ".home.arpa", ".lan")

# How a call reaches the server: (root, server, "tools/call" | "resources/read", params) -> the MCP result.
Via = Callable[[Path, str, str, dict], dict]


VIA: Via | None = None  # None: orch's MCP door (mcpdoor.app_call)

_LOCK = threading.Lock()
_RECENT: dict[tuple[str, str], list[float]] = {}


class Refused(ValueError):
    """An app call orch did not make; the text is for the app and the person."""


def _file(root: Path, app: str) -> Path:
    return Path(root) / ".orch" / "local" / "mcp-apps" / f"{app}.json"


def _ui(entry) -> dict:
    """The `_meta.ui` of a tool or a page, {} when there is none."""
    meta = entry.get("_meta") if isinstance(entry, dict) else None
    ui = meta.get("ui") if isinstance(meta, dict) else None
    return ui if isinstance(ui, dict) else {}


def visible_to(tool, who: str) -> bool:
    """May `who` ("model": the helper, "app") call this tool? Without `_meta.ui.visibility` both may."""
    seen = _ui(tool).get("visibility")
    if isinstance(seen, str):
        seen = [seen]
    return who in seen if isinstance(seen, list) else True


def page_of(tool) -> str | None:
    """The ui:// address of the app a tool's answer is shown with, or None."""
    uri = _ui(tool).get("resourceUri")
    if uri is None and isinstance(tool, dict) and isinstance(tool.get("_meta"), dict):
        uri = tool["_meta"].get("ui/resourceUri")  # the older way to write it
    good = isinstance(uri, str) and uri.startswith("ui://") and len(uri) <= 2048 and uri.isprintable()
    return uri if good else None


def page_in(result, uri: str) -> tuple[str, dict]:
    """(html, its `_meta.ui`) of a `resources/read` result. ValueError when it is not an app page."""
    items = result.get("contents") if isinstance(result, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("uri") != uri:
            continue
        kind = item.get("mimeType")
        if not isinstance(kind, str) or re.sub(r"\s", "", kind).lower() != MIME:
            continue
        html = item.get("text")
        if html is None and isinstance(item.get("blob"), str) and len(item["blob"]) <= 2 * MAX_PAGE:
            html = base64.b64decode(item["blob"], validate=True).decode("utf-8")
        if not isinstance(html, str) or len(html.encode()) > MAX_PAGE:
            raise ValueError("The app page is too large or cannot be read.")
        return html, _ui(item)
    raise ValueError("The server sent no app page.")


def domain(entry) -> str | None:
    """One declared domain as `https://host` (or `https://*.host`), or None when it is no plain https name.

    Taken: `https://maps.example.org`, `https://*.example.org`, `maps.example.org` (https is added). Refused:
    other schemes, ports, paths, queries, user@host, quotes, spaces, commas, semicolons, IP addresses,
    localhost and local names, punycode, `*` alone and `*.tld`."""
    if not isinstance(entry, str) or len(entry) > 253 + 10:
        return None
    s = entry.strip().lower()
    if s.startswith("https://"):
        s = s[len("https://") :]
    elif "://" in s:
        return None
    s = s.rstrip("/")
    if not _HOST.fullmatch(s) or _TLD_NUM.fullmatch(s):
        return None
    bare = s.removeprefix("*.")
    if bare == "localhost" or bare.endswith(_LOCAL_END):
        return None
    return "https://" + s


def domains(values) -> tuple[list[str], list]:
    """(the declared domains orch takes, the entries it dropped). At most MAX_DOMAINS, no doubles."""
    taken: list[str] = []
    dropped: list = []
    for v in values if isinstance(values, list) else ([] if values is None else [values]):
        d = domain(v)
        if d is None or len(taken) >= MAX_DOMAINS:
            dropped.append(v)
        elif d not in taken:
            taken.append(d)
    return taken, dropped


def addresses(ui) -> list[str]:
    """Every outside address an app with this `_meta.ui` can reach: what the person sees before the yes, and
    exactly what the frame's policy opens (the dashboard builds it from the same lists)."""
    csp = ui.get("csp") if isinstance(ui, dict) else None
    csp = csp if isinstance(csp, dict) else {}
    return sorted({d for k in ("resourceDomains", "connectDomains") for d in domains(csp.get(k))[0]})


_FILLERS = (
    "\u034f\u115f\u1160\u17b4\u17b5\u3164\uffa0"  # letters and marks nobody sees: they could push text away
)


def _title(tool: dict) -> str:
    """A tool's name for people: outside text, one plain line."""
    notes = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
    title = tool.get("title") or notes.get("title") or tool["name"]
    title = "".join(c for c in " ".join(str(title).split()) if c.isprintable() and c not in _FILLERS)[:80]
    return title or tool["name"]


def app_tools(tools) -> dict[str, dict]:
    """{name: {"title", "read_only"}} of the tools a server offers to apps, from its `tools/list` entries.

    `_meta.ui.visibility` says who may call a tool; without it both the helper and the app may."""
    out: dict[str, dict] = {}
    for t in tools if isinstance(tools, list) else []:
        if not isinstance(t, dict) or not isinstance(t.get("name"), str) or not TOOL.fullmatch(t["name"]):
            continue
        if not visible_to(t, "app"):
            continue
        notes = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
        out[t["name"]] = {"title": _title(t), "read_only": notes.get("readOnlyHint") is True}
        if len(out) >= MAX_TOOLS:
            break
    return out


def keep(
    root: Path,
    server: str,
    html: str,
    ui: dict | None = None,
    tools: list | None = None,
    at: dict | None = None,
) -> str:
    """Keep one app, return its id. `ui`: the page's `_meta.ui`, `tools`: the server's `tools/list`, `at`: the
    server's source and address (mcpsignin.target): another server that gets its name later gets no call."""
    from orch import net

    if not isinstance(html, str) or len(html.encode()) > MAX_PAGE:
        raise ValueError("The app page is too large.")
    doc = {
        "html": html,
        "server": str(server),
        "tools": app_tools(tools),
        "ui": ui if isinstance(ui, dict) else {},
        **({"at": {"source": at["source"], "where": at["where"]}} if at else {}),
    }
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode()
    if len(raw) > MAX_FILE:
        raise ValueError("The app page is too large.")
    app = hashlib.sha256(raw).hexdigest()
    p = _file(root, app)
    if not p.is_file() or load(root, app) is None:
        net.write_atomic(p, raw, private=True)
    with contextlib.suppress(OSError, Refused):  # only the Skills page's row: the app itself is kept
        _note_server(root, doc["server"], doc.get("at"), addresses(doc["ui"]))
    return app


def load(root: Path, app) -> dict | None:
    """One kept app, or None: unknown, too large, or changed since it was kept."""
    if not isinstance(app, str) or not APP_ID.fullmatch(app):
        return None
    try:
        with _file(root, app).open("rb") as f:
            raw = f.read(MAX_FILE + 1)
    except OSError:
        return None
    if len(raw) > MAX_FILE or hashlib.sha256(raw).hexdigest() != app:
        return None
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):  # no json, or nested too deep to read
        return None
    # only what `keep` writes is an app: a file of another shape with a fitting name is none
    shape = {"html": str, "server": str, "tools": dict, "ui": dict}
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), t) for k, t in shape.items()):
        return None
    if not all(
        isinstance(t, dict) and isinstance(t.get("title"), str) and isinstance(t.get("read_only"), bool)
        for t in doc["tools"].values()
    ):
        return None
    return doc


# --------------------------------------------------------------------- answers with an app, in their chat


def _answers_dir(root: Path, tid: str) -> Path:
    from orch import tickets

    tickets.ticket_path(root, tid)  # id shape check
    return Path(root) / ".orch" / "local" / "mcp-answers" / tid


def answer(
    root: Path,
    tid: str,
    run: str,
    server: str,
    tool: dict,
    *,
    app: str = "",
    args=None,
    result=None,
    call="",
    when: str | None = None,
) -> dict:
    """Put one tool answer with an app into the chat of `tid`; the kept line. `tool`: its `tools/list` entry,
    `app`: the kept page (none: it could not be read), `call`: the helper tool's own id of the call, when it
    sent one (it finds the answer's place among the steps of the talk), `when`: the time of the answer (its
    app page is read after it, and the helper may have replied by then)."""
    from orch import net, secretscan, tickets

    def clean(what: dict) -> bool:
        try:
            secretscan.refuse_if_secret_in(root, what, "answer", verb="saved", strict=True)
        except secretscan.Refused:
            return False
        return True

    name = tool["name"]
    title = _title(tool)  # the server's own text, kept in every case
    line = {"at": when or tickets.now(), "run": run, "server": server, "tool": name}
    line["title"] = title if clean({"title": title}) else name
    if isinstance(call, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", call):
        line["call"] = call
    shown = {"input": {} if args is None else args, "result": result}
    if not app:
        line["problem"] = "page"
    elif any(len(json.dumps(v, ensure_ascii=False)) > MAX_SHOWN for v in shown.values()):
        line["problem"] = "too-large"
    elif not clean(shown):
        line["problem"] = "secret"
    else:
        line.update(app=app, **shown)
    folder = _answers_dir(root, tid)
    name = f"{time.time_ns():020d}-{secrets.token_hex(4)}.json"  # sorts by time
    net.write_atomic(folder / name, json.dumps(line, ensure_ascii=False).encode(), private=True)
    for old in sorted(folder.glob("*.json"))[:-KEEP_ANSWERS]:
        with contextlib.suppress(OSError):
            old.unlink()
    return line


def answers(root: Path, tid: str) -> list[dict]:
    """The tool answers with an app of one chat, oldest first: {id, at, run, server, tool, title, call?} and
    either {app, input, result} or {problem: "page" | "too-large" | "secret"}."""
    out = []
    for p in sorted(_answers_dir(root, tid).glob("*.json")):
        with contextlib.suppress(OSError, ValueError):
            line = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(line, dict):
                out.append({**line, "id": p.stem})
    return out


# ---------------------------------------------------------- the person's yes, and what the page shows


def _servers_file(root: Path) -> Path:
    return Path(root) / ".orch" / "local" / "mcp-app-servers.json"


def _servers(root: Path) -> dict[str, dict]:
    """{server: {"at", "seen": [addresses its apps named], "ok": [addresses the person said yes to], "by",
    "time"}}. "ok" is there only while the person's yes counts. Not readable: nobody said yes."""
    got = read_json(_servers_file(root)).get("servers")
    return {k: v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}


NOT_SAVED = "orch could not save this. Try again in a moment."


def _change_servers(root: Path, fn) -> None:
    from orch import net

    p = _servers_file(root)
    try:
        with locked(p.with_suffix(".lock"), error=Busy):
            all_ = _servers(root)
            before = json.dumps(all_, sort_keys=True)
            fn(all_)
            if json.dumps(all_, sort_keys=True) != before:
                net.write_atomic(p, json.dumps({"servers": all_}, ensure_ascii=False).encode(), private=True)
    except (Busy, OSError):
        raise Refused(NOT_SAVED) from None


def _strings(v) -> list[str]:
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _entry(all_: dict, server: str, at: dict | None) -> dict:
    """The entry of the server at this very address; another server that got the name starts from nothing."""
    e = all_.get(server)
    if not isinstance(e, dict) or e.get("at") != at:
        e = all_[server] = {"at": at, "seen": []}
    return e


def _note_server(root: Path, server: str, at: dict | None, addrs: list[str]) -> None:
    e = _servers(root).get(server)
    if e and e.get("at") == at and set(addrs) <= set(_strings(e.get("seen"))):
        return

    def fn(all_: dict) -> None:
        e = _entry(all_, server, at)
        e["seen"] = sorted({*_strings(e.get("seen")), *addrs})[:MAX_ADDRESSES]

    _change_servers(root, fn)


def _ok_for(all_: dict, server: str, at: dict | None) -> list[str] | None:
    """The addresses the person said yes to for this server, or None: no yes, or it was for another server."""
    e = all_.get(server)
    return _strings(e["ok"]) if e and e.get("at") == at and isinstance(e.get("ok"), list) else None


def code(addrs: list[str], at: dict | None) -> str:
    """A short mark of one server and its addresses: a yes on the Skills page names what the person saw."""
    return hashlib.sha256(json.dumps([sorted(addrs), at], sort_keys=True).encode()).hexdigest()[:16]


def servers(root: Path) -> dict[str, dict]:
    """The servers that sent an app here: {name: {"on": a person's yes counts, "addresses": [...], "new":
    [those the yes does not cover: an app that names one still asks], "code"}}. One whose name belongs to
    another
    server is left out: the person has seen no app of that one."""
    out = {}
    for name, e in _servers(root).items():
        if not _same_server(root, name, e.get("at")):
            continue
        seen, ok = _strings(e.get("seen")), _ok_for({name: e}, name, e.get("at"))
        new = [] if ok is None else [a for a in seen if a not in ok]
        out[name] = {"on": ok is not None, "addresses": seen, "new": new, "code": code(seen, e.get("at"))}
    return out


def _require_person(by: str) -> None:
    if not isinstance(by, str) or not by.startswith("human:"):
        raise Refused("Only a person allows an app. Ask the person to do it on the Chat page.")


def allow_server(root: Path, server: str, on: bool, by: str, seen: str | None = None) -> bool:
    """The switch on the Skills page: this server's apps show without asking, or ask first. The caller has
    proved the person. `seen`: the `code` of what the person looked at. True when something changed."""
    _require_person(by)
    now = servers(root).get(server)
    if now is None:
        raise Refused("This service has not offered an app here yet.")
    if on and seen is not None and seen != now["code"]:
        raise Refused("Its app names another address now. Look at the list again, then turn it on.")
    if now["on"] == on:
        return False

    def fn(all_: dict) -> None:
        e = all_.get(server) or {}
        if on:
            if code(_strings(e.get("seen")), e.get("at")) != now["code"]:
                raise Refused("Its app names another address now. Look at the list again, then turn it on.")
            _say_yes(e, _strings(e.get("seen")), by)
        else:
            for k in ("ok", "by", "time"):
                e.pop(k, None)

    _change_servers(root, fn)
    return True


def _say_yes(e: dict, addrs: list[str], by: str) -> None:
    e["ok"] = sorted({*_strings(e.get("ok")), *addrs})
    e["by"], e["time"] = by, datetime.now(UTC).isoformat(timespec="seconds")


def _answer_file(root: Path, tid: str, aid) -> Path:
    if not isinstance(aid, str) or not ANSWER_ID.fullmatch(aid):
        raise Refused("This app is not kept here any more.")
    return _answers_dir(root, tid) / f"{aid}.json"


def _one(root: Path, tid: str, aid) -> tuple[dict, dict]:
    """(the kept answer, its app). Refused when either is gone."""
    line = read_json(_answer_file(root, tid, aid))
    doc = load(root, line.get("app"))
    if doc is None or doc["server"] != line.get("server"):
        raise Refused("This app is not kept here any more.")
    return line, doc


def choose(root: Path, tid: str, aid: str, what: str, by: str) -> None:
    """What the person said to one app in the chat: "once" (this answer), "always" (its server, for the
    addresses this app names), "no" (Not now) or "ask" (Show it, after Not now). The caller has
    proved the person."""
    from orch import net

    _require_person(by)
    if what not in CHOICES:
        raise Refused("Choose Show once, Always for this server or Not now.")
    line, doc = _one(root, tid, aid)
    if what == "always":
        at = doc.get("at")
        if not _same_server(root, doc["server"], at):
            raise Refused("Its server is not connected here any more.")
        _change_servers(
            root, lambda all_: _say_yes(_entry(all_, doc["server"], at), addresses(doc["ui"]), by)
        )
    line.pop("choice", None)
    if what in ("once", "no"):
        line["choice"] = what
    raw = json.dumps(line, ensure_ascii=False).encode()
    try:
        net.write_atomic(_answer_file(root, tid, aid), raw, private=True)
    except OSError:
        raise Refused(NOT_SAVED) from None


def _state(line: dict, ok: list[str] | None, addrs: list[str]) -> str:
    if line.get("choice") in ("no", "once"):
        return "no" if line["choice"] == "no" else "show"
    return "show" if ok is not None and set(addrs) <= set(ok) else "ask"


def shown(root: Path, tid: str, aid: str) -> dict:
    """What the app of one answer starts with: {id, app, server, tool, title, input, result}. Refused without
    the person's yes, checked against the app itself."""
    line, doc = _one(root, tid, aid)
    if _state(line, _ok_for(_servers(root), doc["server"], doc.get("at")), addresses(doc["ui"])) != "show":
        raise Refused("Say yes to this app first.")
    return {"id": aid, **{k: line.get(k) for k in ("app", "server", "tool", "title", "input", "result")}}


def _allowed(root: Path, of: tuple, app) -> bool:
    """Does the person's yes to this app, on this answer, still count?"""
    from orch.errors import Refused as NotATicket

    try:
        return shown(root, *of)["app"] == app
    except (Refused, NotATicket, TypeError, OSError, ValueError):
        return False


def _for_page(root: Path, line: dict, all_: dict, labels: dict) -> dict:
    server = str(line.get("server"))
    out = {"id": line["id"], "server": server, "label": labels.get(server) or server}
    out["title"] = str(line.get("title") or line.get("tool") or "")
    if line.get("problem"):
        return {**out, "state": str(line["problem"])}
    doc = load(root, line.get("app"))
    if doc is None:
        return {**out, "state": "page"}
    ok, addrs = _ok_for(all_, server, doc.get("at")), addresses(doc["ui"])
    state = _state(line, ok, addrs)
    out.update(state=state, app=line["app"], tools=bool(doc["tools"]))
    if state == "ask":
        out["again"] = ok is not None
        out["addresses"] = [{"name": a, "new": ok is not None and a not in ok} for a in addrs]
    return out


def attach(root: Path, msgs: list[dict]) -> list[dict]:
    """Each helper message with the apps of the tool answers it was written from: `apps`, oldest first. An
    answer belongs to the first message the helper wrote after it, in whichever chat (one at a time)."""
    from orch import chatlist, mcplist, tickets

    tid = tickets.general_id(root)
    lines = answers(root, tid) if tid and any(chatlist.is_helper(m) for m in msgs) else []
    if not lines:
        return msgs
    said = sorted(
        (str(m.get("at") or ""), m["id"])
        for m in chatlist._all(root)
        if m.get("id") and chatlist.is_helper(m)
    )
    times = [at for at, _ in said]
    of: dict[str, list[dict]] = {}
    for line in lines:
        i = bisect.bisect_left(times, str(line.get("at") or ""))
        if i < len(said):
            of.setdefault(said[i][1], []).append(line)
    if not any(m.get("id") in of for m in msgs):
        return msgs
    all_ = _servers(root)
    labels = {n: s.get("label") for n, s in mcplist.handed(root).items() if isinstance(s, dict)}
    return [
        {**m, "apps": [_for_page(root, x, all_, labels) for x in of[m["id"]]]} if m.get("id") in of else m
        for m in msgs
    ]


# -------------------------------------------------------------------------------- an app's own calls


def _log(
    root: Path, server: str, tool: dict, args: str, outcome: str, why: str = "", yes_by: str = ""
) -> None:
    """One line. A call that cannot be written down is not made (Refused)."""
    try:
        _write_line(root, server, tool, args, outcome, why, yes_by)
    except (OSError, ValueError):
        raise Refused("The call could not be written down, so it was not made.") from None


def _write_line(root: Path, server: str, tool: dict, args: str, outcome: str, why: str, yes_by: str) -> None:
    p = Path(root) / ".orch" / "local" / "mcp-calls.jsonl"
    line = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "from": "app",
        "server": server,
        **tool,
        "outcome": outcome,
        "arguments_sha256": hashlib.sha256(args.encode()).hexdigest(),
    }
    if why:
        line["why"] = why
    if yes_by:
        line["yes_by"] = yes_by
    with _LOCK:
        if not p.is_file():
            from orch import net

            net.write_atomic(p, b"", private=True)  # git is told to leave it alone before the first line
        elif p.stat().st_size > LOG_MAX:
            os.replace(p, p.with_name("mcp-calls.1.jsonl"))
            p.touch(mode=0o600)
        with p.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")


def _same_server(root: Path, server: str, at: dict | None) -> bool:
    """Is the server of this name still the one the app came from? (The door checks it again as it connects,
    and takes no app without `at`.)"""
    from orch import mcpsignin

    if at is None:
        return True
    try:
        now = mcpsignin.target(root, server)
    except Exception:  # noqa: BLE001 - not known: not the same (refused, and logged)
        return False
    return at == {"source": now["source"], "where": now["where"]}


def _in_rate(root: Path, app: str, now: float) -> bool:
    with _LOCK:
        for k in [k for k, v in _RECENT.items() if not v or now - v[-1] > 60]:
            del _RECENT[k]
        seen = _RECENT.setdefault((str(root), app), [])
        seen[:] = [t for t in seen if now - t <= 60]
        if len(seen) >= RATE:
            return False
        seen.append(now)
        return True


def call(
    root: Path,
    app,
    method,
    name,
    args=None,
    *,
    yes: bool = False,
    by: str = "",
    via: Via | None = None,
    now=None,
    of: tuple | None = None,
) -> dict:
    """One call of an app to its own server: {"result": <MCP result>}, or {"ask": {"tool", "title"}} when the
    person must say yes first (then again with `yes`, and `by`: who said it, for the log). Raises Refused.
    `name`: the tool, or ui:// address. `of`: (chat ticket, answer id) the app stands on; the page always
    names it, and a yes taken back meanwhile ends the calls of an app that still runs."""
    from orch import mcpdoor, mcplist

    via = via or VIA
    doc = load(root, app)
    if doc is None:
        raise Refused("This app is not kept here any more.")  # nothing to log it under: no server
    server = doc["server"]
    args = {} if args is None else args
    try:
        sent = json.dumps(args, ensure_ascii=False, sort_keys=True)
        sent.encode()
    except (TypeError, ValueError):
        sent = ""
    tool = doc["tools"].get(name) if method == "tools/call" and isinstance(name, str) else None
    # the log names a tool the server offers; anything else is text the app chose: only its sha256
    shown = {"tool": name if tool is not None else ""}
    if tool is None and isinstance(name, str):
        shown["name_sha256"] = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()

    def no(why: str) -> Refused:
        _log(root, server, shown, sent, "refused", why)
        return Refused(why)

    if of is not None and not _allowed(root, of, app):
        raise no("This app is not allowed any more.")
    if method not in ("tools/call", "resources/read") or not isinstance(name, str):
        raise no("An app cannot ask for this.")
    if not isinstance(args, dict) or not sent or len(sent) > MAX_ARGS:
        raise no("What the app sent is not usable.")
    handed = mcplist.handed(root)
    if server not in handed or not _same_server(root, server, doc.get("at")):
        raise no("Its server is not connected here any more.")
    if method == "tools/call" and tool is None:
        raise no("The server does not offer this tool to apps.")
    if tool is not None and name in (handed[server].get("blocked_tools") or []):  # ORCH-5082: maybe since
        raise no("This tool is blocked in this workspace.")
    if method == "resources/read" and not (
        name.startswith("ui://") and len(name) <= 200 and name.isprintable()
    ):
        raise no("An app reads only its own server's app pages.")
    if not _in_rate(root, app, time.monotonic() if now is None else now):
        raise no("Too many calls. Wait a minute.")
    if tool is not None and not tool["read_only"] and yes is not True:
        _log(root, server, shown, sent, "asked")
        return {"ask": {"tool": name, "title": tool["title"]}}
    said = by if tool is not None and not tool["read_only"] else ""  # only a call that needed a yes has one
    params = {"name": name, "arguments": args} if tool is not None else {"uri": name}
    # before the call: what ran is written down whatever comes after
    _log(root, server, shown, sent, "sent", yes_by=said)
    try:
        if via is None:
            result = mcpdoor.app_call(root, server, method, params, doc.get("at"))
        else:
            result = via(root, server, method, params)
        ok = isinstance(result, dict) and len(json.dumps(result)) <= MAX_ANSWER
    except Exception as e:  # noqa: BLE001 - whatever the server or the way there did: one logged line, a plain text
        with contextlib.suppress(Refused):
            _log(root, server, shown, sent, "failed", type(e).__name__, said)
        raise Refused("The server did not answer.") from None
    if not ok:
        with contextlib.suppress(Refused):
            _log(root, server, shown, sent, "failed", "answer not usable", said)
        raise Refused("The server's answer is not usable.")
    with contextlib.suppress(Refused):
        _log(root, server, shown, sent, "ok", yes_by=said)
    return {"result": result}

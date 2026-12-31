"""Sign in to an MCP server from a page (ORCH-4619): the Sign in window of the dashboard, over the one flow in
mcpoauth.py.

    orch mcp signin <name> --page start | status | paste | keep | cancel     (the dashboard's calls)

start   a small background worker opens the one-time address on 127.0.0.1, begins the sign-in and waits for
        the browser to come back. Its link is what the page opens.
status  what the window shows (polled): starting | link | checking | confirm | done | failed | stopped |
        none.
paste   the browser runs on another computer, so its last page did not load: the person pastes that address.
keep    the person said "use this account". Only now does the sign-in go to the key store and to helpers.
cancel  the worker ends; an answer that waited for the person is thrown away.

Between the answer and `keep` the sign-in is HELD: nobody can finish a sign-in of their own into this
workspace without a person here seeing whose account it is. Every call names the attempt (`id`), so an old
window can neither confirm nor cancel a newer sign-in.

A person only (renew.person_only: the grant of the dashboard's signed-in page), and only in the guarded orch
home:

    <key folder>/mcp-web/<name>/state.json  {schema, id, state, at, token?, link?, way?,
                                            answered?, session?, account?, error?}
    <key folder>/mcp-web/<name>/held.json   the sign-in that waits for `keep`; gone after 10 minutes
    <key folder>/mcp-web/<name>/answer.json the answer that came to the https name, until the worker reads it
    <key folder>/mcp-web/<name>/beat        touched while the worker lives
The pasted address and the code in it are never kept, shown or logged.

The browser comes back to 127.0.0.1, or from another device to an https address (`way`, mcpback.py). The page
that comes back there has no sign-in of its own, so `keep` is bound to the browser that pressed Sign in:
`session` is a hash of its dashboard session (SESSION_ENV), and only the same one can say "use this account".
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from orch.errors import Refused

SCHEMA = "orch.mcp-web/1"
FINAL = ("done", "failed", "stopped")
BEAT = 15  # seconds without a word from the worker: it is gone
TOKEN_ENV = "ORCH_MCP_WEB_TOKEN"  # the one-time token a person's start hands its worker
OPS = ("start", "status", "paste", "keep", "cancel")
PASTE_MAX = 8192
SESSION_ENV = "ORCH_MCP_PAGE_SESSION"  # a hash of the dashboard session of the page that asks
KEPT = ("link", "way", "session")  # of the attempt, while its state changes
GUARD_LOOK = 1  # seconds between two looks at a held sign-in
LINK_WAIT = 4  # seconds a start waits for its link before the page asks again


def _dir(root: Path, name: str) -> Path:
    from orch import home as orch_home
    from orch import mcplist

    d = orch_home.key_dir(Path(root)) / "mcp-web" / mcplist.check_name(name)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _write(p: Path, doc: dict) -> None:
    from orch import home as orch_home

    orch_home._write_private(p, json.dumps(doc) + "\n")


def _load(p: Path) -> dict | None:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None


@contextlib.contextmanager
def _lock(d: Path):
    from orch import home as orch_home

    with orch_home._file_lock(d, "web.lock"):
        yield


def _alive(d: Path) -> bool:
    try:
        return time.time() - (d / "beat").stat().st_mtime < BEAT
    except OSError:
        return False


def _beat(d: Path) -> None:
    with contextlib.suppress(OSError):
        (d / "beat").touch()


def _drop(d: Path, *names: str) -> None:
    for n in names:
        with contextlib.suppress(OSError):
            (d / n).unlink()


def _set(d: Path, sid: str, state: str, **more) -> bool:
    """The attempt `sid` moves to `state`. False when another attempt took its place or it has ended."""
    with _lock(d):
        doc = _load(d / "state.json")
        if not doc or doc.get("id") != sid or doc.get("state") in FINAL:
            return False
        keep = {k: doc[k] for k in KEPT if k in doc}
        _write(
            d / "state.json", {**keep, **more, "schema": SCHEMA, "id": sid, "state": state, "at": time.time()}
        )
        return True


def _mine(d: Path, sid: str | None) -> dict:
    doc = _load(d / "state.json")
    if not doc or not sid or not hmac.compare_digest(str(doc.get("id")).encode(), sid.encode()):
        raise Refused("This sign-in was replaced by a newer one. Press Sign in again.")
    return doc


# ------------------------------------------------------------------------------------------ the person's side


def start(root: Path, name: str, by: str | None = None, another: bool = False, at: str | None = None) -> dict:
    """Begin a sign-in (an earlier one of this server ends). another: ask the provider which account. at: the
    origin the person's page is open at, which decides the way back (mcpback.ways)."""
    from orch import mcpback, mcpsignin, procs, renew

    renew.person_only(root, by)
    t = mcpsignin.target(root, name)  # refused in plain words when it is not on the list or has no OK
    if not t["server"].get("url"):
        raise Refused(f"{name} runs as a program and needs a key: orch mcp signin {name} --token")
    d = _dir(root, name)
    session = os.environ.get(SESSION_ENV)
    if not session:  # no browser to bind it to: only the way back on this computer
        at = None
    sid, token = secrets.token_hex(8), secrets.token_urlsafe(24)
    with _lock(d):
        _drop(d, "held.json", mcpback.ANSWER)
        doc = {
            "schema": SCHEMA,
            "id": sid,
            "state": "starting",
            "at": time.time(),
            "token": renew._hash(token),
        }
        if session:
            doc["session"] = session
        _write(d / "state.json", doc)  # the worker of an earlier attempt sees another id and ends
        _beat(d)
    env = {**os.environ, "ORCH_ROOT": str(root)}
    env.pop(SESSION_ENV, None)
    fd = renew.hand_over(env, TOKEN_ENV, token)
    argv = ["mcp", "signin", name, "--page", "work", *(["--another"] if another else [])]
    argv += ["--at", at] if at else []
    try:
        started = procs.background_start(  # a person pressed Sign in: counted, never held back
            root,
            procs.orch_python_argv(*argv),
            person=True,
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **({"pass_fds": (fd,)} if fd is not None else {}),
            **procs.background_popen_kwargs(),
        )
    finally:
        if fd is not None:
            os.close(fd)
    if not started:
        raise Refused("The sign-in could not start from here. Press Sign in again in a moment.")
    end = time.time() + LINK_WAIT
    while time.time() < end:  # the link with this answer: the browser opens it only right after the click
        doc = _load(d / "state.json")
        if not doc or doc.get("id") != sid or doc.get("state") != "starting":
            break
        time.sleep(0.05)
    return _status(d, name)


def status(root: Path, name: str, by: str | None = None) -> dict:
    from orch import renew

    renew.person_only(root, by, reading=True)
    return _status(_dir(root, name), name)


def _status(d: Path, name: str) -> dict:
    from orch import mcpoauth

    doc = _load(d / "state.json")
    if not doc:
        return {"name": name, "state": "none"}
    state, old = doc.get("state"), time.time() - float(doc.get("at") or 0)
    out = {"name": name, "id": doc.get("id"), "state": state}
    if state == "confirm" and old > mcpoauth.PENDING_SECONDS:
        with _lock(d):
            _drop(d, "held.json")
        return {
            **out,
            "state": "failed",
            "error": "Nobody confirmed the account in 10 minutes. Sign in again.",
        }
    if state == "checking" and old > 60:
        return {**out, "state": "failed", "error": "The sign-in did not finish. Try again."}
    if state == "starting" and not _alive(d):
        return {**out, "state": "failed", "error": "The sign-in did not start. Try again."}
    if state == "link" and old > mcpoauth.PENDING_SECONDS:
        return {**out, "state": "failed", "error": "The sign-in took longer than 10 minutes. Try again."}
    if state == "link" and doc.get("way") and not _alive(d):  # nobody would take the answer
        return {**out, "state": "failed", "error": "The sign-in did not finish. Try again."}
    if state == "link" and doc.get("way"):
        out["direct"] = True  # the browser comes back by itself from any device: nothing to paste
    # a worker that died after the link: the person can still paste the address, so the link state stays
    for k in ("link", "account", "error"):
        if isinstance(doc.get(k), str) and state not in ("done", "stopped"):
            out[k] = doc[k]
    if state == "link" and out.get("link"):  # it can be another company's page (ORCH-5830)
        out["host"] = mcpoauth.host(out["link"])
    return out


def paste(root: Path, name: str, sid: str | None, address: str, by: str | None = None) -> dict:
    """The address of the page that did not load."""
    from orch import renew

    renew.person_only(root, by)
    d = _dir(root, name)
    doc = _mine(d, sid)
    if doc.get("state") == "link":  # else the worker had the answer already: the window shows what is next
        address = (address or "").strip()
        if len(address) > PASTE_MAX or "state=" not in address:
            raise Refused(
                "That is the address of another page. Copy the one from the page with the error, all of it."
            )
        _take(root, d, name, str(sid), address)
    return _status(d, name)


def keep(root: Path, name: str, sid: str | None, by: str | None = None) -> dict:
    """The person confirmed the account: the held sign-in becomes the server's sign-in."""
    from orch import mcpsignin, renew

    renew.person_only(root, by)
    d = _dir(root, name)
    with _lock(d):
        want = _mine(d, sid).get("session")
        if want and not hmac.compare_digest(want.encode(), os.environ.get(SESSION_ENV, "").encode()):
            raise Refused(
                "This sign-in was started in another browser. Confirm it there, or start again here."
            )
        held = _load(d / "held.json")
        if not held or held.get("id") != sid or _status_old(held):
            _drop(d, "held.json")
            raise Refused("This sign-in is no longer waiting. Press Sign in again.")
        t = mcpsignin.target(root, name)
        _drop(d, "held.json")
        if not mcpsignin.bound(held, t) or not mcpsignin.asked(held, t):
            raise Refused(f"{name} changed during the sign-in. Press Sign in again.")
        mcpsignin.save_oauth(root, t, held["tokens"], held["oauth"], account=held.get("account"))
        _write(d / "state.json", {"schema": SCHEMA, "id": sid, "state": "done", "at": time.time()})
    return _status(d, name)


def _status_old(held: dict) -> bool:
    from orch import mcpoauth

    return time.time() - float(held.get("at") or 0) > mcpoauth.PENDING_SECONDS


def cancel(root: Path, name: str, sid: str | None, by: str | None = None) -> dict:
    """The window was closed: nothing is kept. An older window never ends a newer sign-in."""
    from orch import mcpback, mcpsignin, renew

    renew.person_only(root, by)
    d = _dir(root, name)
    with _lock(d):
        doc = _load(d / "state.json")
        if doc and doc.get("id") == sid and doc.get("state") not in FINAL:
            _drop(d, "held.json", mcpback.ANSWER)
            mcpsignin.pending_drop(root, name)
            _write(d / "state.json", {"schema": SCHEMA, "id": sid, "state": "stopped", "at": time.time()})
    return _status(d, name)


# ------------------------------------------------------------------------------------------------ the answer


def _take(root: Path, d: Path, name: str, sid: str, address: str) -> None:
    """The browser's answer, from the worker or pasted: exchange the code and hold the sign-in for `keep`.
    One at a time (`checking`), never under the lock while the sign-in server is asked, so Cancel works."""
    from orch import mcpoauth, mcpsignin

    with _lock(d):
        doc = _load(d / "state.json")
        if not doc or doc.get("id") != sid or doc.get("state") != "link":
            return
        began = doc["at"]
        _write(d / "state.json", {**doc, "state": "checking", "at": time.time()})
    try:
        got = mcpoauth.finish(root, name, address, hold=True)
    except Exception as e:
        if not isinstance(e, Refused):  # the code is used up or the server is gone: nothing left to paste for
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)
            mcpsignin.pending_drop(root, name, q.get("state", [""])[0])
        why = str(e)[:300] if isinstance(e, Refused) else "The sign-in did not finish. Try again."
        with _lock(d):  # a wrong address only: the sign-in still waits for the right one
            now = _load(d / "state.json")
            if now and now.get("id") == sid and now.get("state") == "checking":
                waits = isinstance(e, Refused) and mcpsignin.pending_read(root, name) is not None
                more = {"state": "link", "at": began} if waits else {"state": "failed", "error": why}
                _write(d / "state.json", {**now, **more})
        raise
    with _lock(d):
        now = _load(d / "state.json")
        if not now or now.get("id") != sid or now.get("state") != "checking":
            return  # cancelled or replaced meanwhile: nothing is kept
        _write(d / "held.json", {**got, "schema": SCHEMA, "id": sid, "at": time.time()})
        out = {"schema": SCHEMA, "id": sid, "state": "confirm", "at": time.time()}
        out.update({k: now[k] for k in ("session",) if k in now})
        if got.get("account"):
            out["account"] = got["account"]
        _write(d / "state.json", out)


def _open(root: Path, name: str, another: bool, at: str | None, save) -> tuple[dict, str | None]:
    """(the begun sign-in, its way back): the first way this sign-in server takes; the last is 127.0.0.1."""
    from orch import mcpback, mcpoauth, mcpreturn

    mine: dict = {}

    def keep_mine(root: Path, name: str, doc: dict) -> None:
        save(root, name, doc)
        mine.update(doc)

    for way in mcpback.ways(root, at):
        if way is None:
            break
        try:
            got = mcpoauth.start(root, name, via=way, another=another, save=keep_mine)
            if way == mcpreturn.RELAY:
                mcpback.announce(root, mine)
            return got, way
        except mcpoauth.NoWay:
            continue
    return mcpoauth.start(root, name, port=None, bind=True, another=another, save=save), None


def work(root: Path, name: str, another: bool = False, at: str | None = None) -> int:
    """The background worker of one attempt. Runs only with the one-time token of a person's start."""
    from orch import mcpback, mcpoauth, mcpsignin, renew

    d = _dir(root, name)
    token = renew._take_secret(TOKEN_ENV)
    with _lock(d):
        doc = _load(d / "state.json")
        want = (doc or {}).get("token")
        if not (token and isinstance(want, str) and doc.get("state") == "starting"):
            raise Refused(renew.PERSON_ONLY)
        if not hmac.compare_digest(renew._hash(token), want):
            raise Refused(renew.PERSON_ONLY)
        sid = doc["id"]
        _write(d / "state.json", {k: v for k, v in doc.items() if k != "token"})  # used up

    def over() -> bool:
        _beat(d)
        now = _load(d / "state.json")
        return not now or now.get("id") != sid or now.get("state") not in ("link", "checking")

    def save(root: Path, name: str, doc: dict) -> None:
        with _lock(d):  # one pending sign-in per server: a slow old attempt never replaces a newer one's
            now = _load(d / "state.json")
            if not now or now.get("id") != sid or now.get("state") != "starting":
                raise Refused("This sign-in was replaced by a newer one.")
            mcpsignin.pending_write(root, name, doc)
        pend.clear()
        pend.update(doc)  # this attempt's own, also when a newer one replaces the file

    pend: dict = {}
    sock, linked = None, threading.Event()

    def beat() -> None:  # asking the sign-in server for its addresses can take longer than BEAT
        while not linked.wait(BEAT / 3):
            _beat(d)

    try:
        _beat(d)
        threading.Thread(target=beat, daemon=True).start()
        try:
            got, way = _open(root, name, another, at, save)
        finally:
            linked.set()
        sock = got["sock"]
        if not _set(d, sid, "link", link=got["url"], **({"way": way} if way else {})):
            return 0
        end = time.time() + mcpoauth.PENDING_SECONDS
        if way:
            address = mcpback.wait(root, d, sid, way, pend, end, over)
        else:
            address = mcpoauth.wait_callback(sock, end, got["state"], stop=over, page=mcpoauth.CONFIRM_PAGE)
        if address:
            _take(root, d, name, sid, address)
        elif not over():
            _set(d, sid, "failed", error="The sign-in took longer than 10 minutes. Try again.")
        _guard(d, sid)
    except Refused as e:
        _set(d, sid, "failed", error=str(e)[:300])
        return 1
    except Exception:  # noqa: BLE001 - the window says it, whatever broke; no detail that could hold a secret
        _set(d, sid, "failed", error="The sign-in did not finish. Try again.")
        return 1
    finally:
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()
        with _lock(d):  # one that came in the last moment and nobody reads
            if (_load(d / mcpback.ANSWER) or {}).get("id") == sid:
                _drop(d, mcpback.ANSWER)
    return 0


def _guard(d: Path, sid: str) -> None:
    """A held sign-in ends by itself: the worker stays until the person said yes or no, else drops it."""
    while True:
        with _lock(d):
            doc = _load(d / "state.json")
            if not doc or doc.get("id") != sid or doc.get("state") not in ("checking", "confirm"):
                return
            if _status_old(doc):
                _drop(d, "held.json")
                why = "Nobody confirmed the account in 10 minutes. Sign in again."
                out = {"schema": SCHEMA, "id": sid, "state": "failed", "error": why, "at": time.time()}
                return _write(d / "state.json", out)
        _beat(d)
        time.sleep(GUARD_LOOK)


def held(root: Path) -> list[dict]:
    """Every held sign-in of this workspace, to hide it in output (mcpsignin.needles). One whose worker
    was killed and that is too old is removed here."""
    from orch import home as orch_home

    out = []
    with contextlib.suppress(OSError, Refused):
        for p in sorted((orch_home.key_dir(Path(root), create=False) / "mcp-web").glob("*/held.json")):
            doc = _load(p)
            if doc and _status_old(doc):
                _drop(p.parent, p.name)
            elif doc:
                out.append(doc)
    return out


def forget(root: Path, name: str) -> None:
    """Signed out or removed: a sign-in that is still going on ends too, nothing of it stays."""
    from orch import mcpback

    d = _dir(root, name)
    with _lock(d):
        _drop(d, "held.json", mcpback.ANSWER, "state.json")


def dispatch(
    root: Path,
    name: str,
    op: str,
    sid: str | None,
    by: str | None,
    another: bool,
    read,
    at: str | None = None,
) -> dict | int:
    if op == "work":
        return work(root, name, another, at)
    if op == "start":
        return start(root, name, by, another, at)
    if op == "status":
        return status(root, name, by)
    if op == "paste":
        return paste(root, name, sid, read(), by)
    return {"keep": keep, "cancel": cancel}[op](root, name, sid, by)

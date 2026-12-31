"""Renew a tool login or replace a key from the warning (ORCH-46), so waiting helpers can go on.

A tool login: orch starts the tool's OWN sign-in step (adapter `login.renew`, agents/login.json) in a
small background worker and hands the person exactly one thing from what the tool prints: the sign-in
link, and only when it starts with one of the adapter's `login.links`. When the sign-in page shows a
code, the person pastes it; orch passes it straight to the tool's input and keeps nothing (the code file
lives under a second and is removed before it is used). When the tool ends, orch checks every login
again (health.check): the warning goes away by itself, and the tickets that wait only for this login go on.

A key: the person puts the new value in through the existing safe way (keystore.add, the same as
`orch secret add`, value on stdin). It is never printed, logged or shown again. Then the same re-check.

Security review of PR 1131 (17 Nov), two rules, each held in one place:
  - person only (`person_only`): every entry of the person's side (start, status, code, cancel, replace_key)
    refuses an agent actor and any process inside a helper run; the worker runs only with the one-time token
    that a person's start gave it (`work`).
  - nothing shown or deciding where a secret goes comes from a file a helper can write: the state lives in
    the guarded orch home (`_dir`), the link is checked against the adapter's allowed starts each time it is
    read (`status`), and the key name comes only from the guarded recipes (`replace_key`).

    <key folder>/renew/<name>/state.json  {schema, name, state, link?, started_at, beat_at, ends_at?,
                                           went_on?, token?}  token: the worker's start token (hash only)
    <key folder>/renew/<name>/code        0600, at most a second: the pasted code on its way to the tool
    <key folder>/renew/<name>/stop        the person pressed Close: the worker ends the tool
    <key folder>/renew/<name>/start.lock  one start at a time

States: starting | link (the link is ready; again=true when the tool did not take the last code and waits for
it once more) | checking (a code went in) | done | failed | stopped.
Nothing else the tool prints is kept, shown or logged (R5.2).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import re
import secrets
import signal
import stat
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import adapters, health, history, net, runs, tickets
from orch.errors import Refused

SCHEMA = "orch.renew/1"
FINAL = ("done", "failed", "stopped")
LIMIT = 15 * 60  # seconds a sign-in may take before the worker ends the tool
BEAT = 10  # seconds without a heartbeat: the worker is gone
ASKS_AGAIN = 2.0  # quiet seconds after the tool answered a code and still runs: it asks for the code again
_LINK = re.compile(r"https://[^\s\"'<>\x00-\x1f\x7f]{1,2000}")
_CODE = re.compile(r"[A-Za-z0-9#_.~+/=-]{4,512}")
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
_BUF = 16384  # bytes of the tool's output looked at for the link; the rest is dropped unread
BY = "orch"
TOKEN_ENV = "ORCH_RENEW_TOKEN"  # the one-time token a person's start hands its worker
GRANT_ENV = "ORCH_PERSON_GRANT"  # the one-time grant the dashboard's signed-in session hands one orch call
GRANT_LIFE = 120  # seconds a grant stays good
RUN_MARKS = ("ORCH_RUN", "ORCH_TICKET", "ORCH_JOB", "ORCH_AGENT")  # set inside a helper run
PERSON_ONLY = (
    "Only a person renews a login or replaces a key, with Renew or Replace on the dashboard warning. "
    "In a terminal, sign in with the tool's own login command, then run orch logins."
)
# ORCH-5203: the same refusal for a stored key says how a person goes on (the login words above did not)
KEY_PERSON_ONLY = (
    "Only a person saves, replaces or removes a key, and this terminal was started by a helper, so orch "
    "cannot tell that it is you. Open a new terminal window and run the same line there. Or, on the "
    "dashboard, write the key into the ticket's note and choose Keep it as a key."
)
STATUS_LIFE = 30  # seconds a read-only status grant stays good (a keyed stamp, no file per poll)
_GRANTED: set[str] = set()  # workspaces this process was granted for (one grant serves one orch call)


def hand_over(env: dict, key: str, secret: str) -> int | None:
    """Give a child a secret WITHOUT putting it in its environment (on Linux another process of the same user
    reads /proc/<pid>/environ): the secret goes through a pipe the child inherits, and `env[key + "_FD"]` only
    names the descriptor. Returns that descriptor (pass it in pass_fds, close it after the child started), or
    None where descriptors are not inherited (Windows has no /proc: the plain variable is used there)."""
    if os.name == "nt":
        env[key] = secret
        return None
    r, w = os.pipe()
    try:
        os.write(w, secret.encode("utf-8"))  # a few dozen bytes: never blocks
    finally:
        os.close(w)
    os.set_inheritable(r, True)
    env[key + "_FD"] = str(r)
    return r


def hand_on(addon: str, env: dict[str, str], acts: dict, verbs: list[str]) -> dict:
    """What subprocess.run needs so the add-on that runs a signed-in person's click gets their one-time proof
    (GRANT_ENV) too: a child inherits no descriptor by itself, so it only got its number (ORCH-6615).
    Every command of orch's own add-ons gets it (ORCH-5235), another add-on only a verb of `acts` that is a
    person's (who = "people")."""
    from orch import addons

    own = addon in addons.SHIPPED_ADDONS and not addons._outside(addon)
    if not own and not any(acts.get(v, {}).get("who") == "people" for v in verbs):
        return {}
    fd = env.get(GRANT_ENV + "_FD", "")
    try:
        return {"pass_fds": (int(fd),)} if fd.isdecimal() and stat.S_ISFIFO(os.fstat(int(fd)).st_mode) else {}
    except (OSError, OverflowError):  # closed already: the command that needs the proof refuses
        return {}


def _take_secret(key: str) -> str:
    """Read (and use up) a secret handed over by hand_over; the variable is removed so the tool the worker
    starts does not inherit it. Falls back to the plain variable (Windows)."""
    fd = os.environ.pop(key + "_FD", "")
    plain = os.environ.pop(key, "")
    if fd.isdigit():
        try:
            return os.read(int(fd), 256).decode("utf-8", "replace")
        except OSError:
            return ""
        finally:
            with contextlib.suppress(OSError):
                os.close(int(fd))
    return plain


def not_helper(by: str | None = None, why: str = PERSON_ONLY) -> None:
    """Refuse an agent actor, an agent tool's environment and a process inside a helper run. No grant needed:
    for steps a person may also do at a terminal (stored keys, a tool-check recipe). why: the refusal's
    words (KEY_PERSON_ONLY for a stored key)."""
    if (by or "").startswith("agent:") or tickets.agent_tool() or any(os.environ.get(k) for k in RUN_MARKS):
        raise Refused(why)


def person_only(root: Path, by: str | None = None, reading: bool = False) -> None:
    """THE person check for renewing a login, pasting a code and replacing a key, on every path. The one proof
    accepted: a one-time grant the dashboard's signed-in page session handed this call (kept as a hash in the
    guarded orch home, see grant). Refused for an agent actor, an agent tool's environment, a process inside
    a helper run, and every call without a grant, whatever its --by says. A terminal is no proof (a helper can
    fake one), so there is no terminal way in: a person at a terminal signs in with the tool itself."""
    not_helper(by)
    key = str(Path(root).resolve())
    if key in _GRANTED:
        return
    kind = _take_grant(root, reading)
    if kind == "once":
        _GRANTED.add(key)
        return
    if kind == "read":  # a status grant serves reading only, never another call of this process
        return
    raise Refused(PERSON_ONLY)


def _grants(root: Path) -> Path:
    from orch import home as orch_home

    d = orch_home.key_dir(Path(root)) / "renew" / "grants"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def grant(root: Path, reading: bool = False) -> str:
    """A grant for the dashboard's orch call, made after it checked the person's page session.
    Default: good for ONE call; only its hash is kept, in the guarded orch home; old ones are cleared.
    reading=True (the 1.5 s status poll, which only reads): a short keyed token, no file per poll."""
    if reading:
        stamp = str(int(time.time()))
        return f"s.{stamp}.{_mac(root, stamp)}"
    d = _grants(root)
    now = time.time()
    for f in d.iterdir():
        with contextlib.suppress(OSError):
            if now - f.stat().st_mtime > GRANT_LIFE:
                f.unlink()
    token = secrets.token_urlsafe(24)
    os.close(os.open(d / _hash(token), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    return token


def _mac(root: Path, stamp: str) -> str:
    """HMAC of a status grant's time with a key that lives in the guarded orch home (0600)."""
    kf = _grants(root).parent / "grant.key"
    if not kf.exists() or kf.stat().st_size != 32:
        tmp = kf.with_name(f".grant.key.{os.getpid()}.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, secrets.token_bytes(32))
        finally:
            os.close(fd)
        try:
            os.link(tmp, kf)  # whole or not there: a reader never sees a half-written key
        except FileExistsError:
            if kf.stat().st_size != 32:
                from orch import procs

                procs.replace(tmp, kf)  # waits out a reader holding it on Windows (ORCH-3981)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()
    return hmac.new(kf.read_bytes(), b"status." + stamp.encode(), hashlib.sha256).hexdigest()


def _take_grant(root: Path, reading: bool = False) -> str | None:
    """'once' for a good one-time grant (used up), 'read' for a good status grant, else None."""
    token = _take_secret(GRANT_ENV)
    if not token or len(token) > 100:
        return None
    try:
        if token.startswith("s."):
            _, stamp, mac = (token.split(".") + ["", ""])[:3]
            fresh = stamp.isdigit() and 0 <= time.time() - int(stamp) <= STATUS_LIFE
            if reading and fresh and hmac.compare_digest(mac, _mac(root, stamp)):
                return "read"
            return None
        f = _grants(root) / _hash(token)
        fresh = time.time() - f.stat().st_mtime <= GRANT_LIFE
        f.unlink()  # used up, fresh or not
    except (OSError, Refused):
        return None
    return "once" if fresh else None


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir(root: Path, name: str) -> Path:
    """In the guarded orch home (never .orch/run, which a helper can write)."""
    from orch import home as orch_home

    if not _NAME.fullmatch(name or ""):
        raise Refused("That is not the name of a login orch checks here.")
    return orch_home.key_dir(Path(root)) / "renew" / name


def _write(root: Path, name: str, doc: dict) -> dict:
    d = _dir(root, name)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(d.parent, 0o700)
        os.chmod(d, 0o700)
    doc = {"schema": SCHEMA, "name": name, **doc}
    net.write_json(d / "state.json", doc)
    with contextlib.suppress(OSError):
        os.chmod(d / "state.json", 0o600)
    return doc


def _read(root: Path, name: str) -> dict | None:
    doc = net.read_json(_dir(root, name) / "state.json", None)
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None


def _age(iso: str | None) -> float:
    try:
        return time.time() - datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return float("inf")


def _alive(doc: dict | None) -> bool:
    return bool(doc) and doc.get("state") not in FINAL and _age(doc.get("beat_at")) < BEAT


# ---------------------------------------------------------------------------------------- what can renew

TEST_INSTALL = (
    "This is a test install: orch never starts a real sign-in here, it would open the sign-in page on the "
    "person's screen."
)


def _real_tool_in_test(binary: str) -> bool:
    """A test install (ORCH_HOME_STRICT) never runs the real tool's sign-in (ORCH-1101): it opens the sign-in
    page in the browser of the person at the computer. Only a stand-in in the system temp folder or in the
    account's own ~/.orch-test (a test's own fake, as the dashboard click-throughs make) may run there; the
    real tool, also when linked into the test home, may not (the link is followed first)."""
    from orch import launchenv

    if not launchenv.strict():
        return False
    real = os.path.realpath(binary)
    roots = [os.path.realpath(tempfile.gettempdir())]
    home = launchenv.user_home()  # the account's home from the password database, never the test's HOME
    if home is not None:
        roots.append(os.path.realpath(home / ".orch-test"))
    return not any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def spec(root: Path, name: str) -> dict | None:
    """{binary, argv, links, helper, label} for a helper tool whose sign-in orch can start, else None."""
    if name not in adapters.builtin_names():
        return None
    a = adapters.load(name, root)
    login, binary = a.get("login") or {}, (a.get("detect") or {}).get("binary")
    renew, links = login.get("renew"), login.get("links")
    if not (binary and isinstance(renew, list) and renew and isinstance(links, list) and links):
        return None
    return {"binary": binary, "argv": [binary, *renew], "links": links, "helper": name, "label": a["label"]}


def link_in(text: str, links: list[str]) -> str | None:
    """The first https link in the tool's output that starts with an allowed prefix, else None."""
    for m in _LINK.finditer(text):
        url = m.group(0).rstrip(".,;)")
        if any(url.startswith(p) for p in links):
            return url
    return None


# ------------------------------------------------------------------------------------- the person's side


def status(root: Path, name: str, by: str | None = None) -> dict:
    """The renew state for the page: {name, state, link?, ends_at?, went_on?}. A worker that stopped beating
    before it finished reads as failed. The link is checked against the adapter's allowed starts again here,
    where it leaves for the page: one that does not pass is never shown."""
    person_only(root, by, reading=True)
    _reap(root, name)
    return _status(root, name)


def _status(root: Path, name: str) -> dict:
    doc = _read(root, name)
    if not doc:
        return {"name": name, "state": "none"}
    if doc.get("state") not in FINAL and not _alive(doc) and _age(doc.get("started_at")) > BEAT:
        doc = {**doc, "state": "failed"}
    out = {k: doc[k] for k in ("name", "state", "again", "ends_at", "went_on") if k in doc}
    s, link = spec(root, name), doc.get("link")
    if s and isinstance(link, str) and link_in(link, s["links"]) == link:
        out["link"] = link
    return out


def start(root: Path, name: str, by: str | None = None) -> dict:
    """Start the tool's own sign-in in a background worker (one per login). A sign-in still running from an
    earlier Renew is ended first."""
    person_only(root, by)
    s = spec(root, name)
    if not s:
        raise Refused("orch cannot start this sign-in. Sign in again with the tool itself, then check again.")
    found = adapters.find_binary(s["binary"])  # also outside the PATH, as the check that asks for it
    if not found:
        raise Refused(f"{s['label']} is not installed on this computer.")
    if _real_tool_in_test(found):
        raise Refused(TEST_INSTALL)
    with _start_lock(root, name):
        d = _dir(root, name)
        _reap(root, name, locked=True)
        if _alive(_read(root, name)):  # Renew again: a fresh sign-in (an old code fits only the old one)
            (d / "stop").touch()
            end = time.time() + 5
            while time.time() < end and _alive(_read(root, name)):
                time.sleep(0.2)
            if _alive(_read(root, name)):
                raise Refused("The earlier sign-in is still ending. Press Renew again in a moment.")
        for f in ("code", "stop"):
            with contextlib.suppress(OSError):
                (d / f).unlink()
        token = secrets.token_urlsafe(24)
        _write(
            root, name, {"state": "starting", "started_at": _now(), "beat_at": _now(), "token": _hash(token)}
        )
        from orch import procs

        env = {**os.environ, "ORCH_ROOT": str(root)}
        fd = hand_over(env, TOKEN_ENV, token)  # not in the environment: a pipe the worker inherits
        extra = {"pass_fds": (fd,)} if fd is not None else {}
        try:
            started = procs.background_start(  # a person pressed Renew: counted, never held back
                root,
                procs.orch_python_argv("logins", "renew", name, "--worker"),
                person=True,
                cwd=Path(os.path.realpath(tempfile.gettempdir())),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **extra,
                **procs.background_popen_kwargs(),
            )
        finally:
            if fd is not None:
                os.close(fd)
        if not started:  # only from inside orch's own background work, which never starts more (ORCH-2407)
            raise Refused("The sign-in could not start from here. Press Renew again in a moment.")
    return _status(root, name)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@contextlib.contextmanager
def _start_lock(root: Path, name: str, wait: float = 10):
    """One start at a time per login (two quick clicks start one worker). A lock older than a minute is from
    a start that died and is taken over."""
    d = _dir(root, name)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = d / "start.lock"
    end = time.time() + wait
    while True:
        try:
            os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > 60:
                    lock.unlink()
                    continue
            if time.time() > end:
                raise Refused("A sign-in is starting already. Wait a moment.") from None
            time.sleep(0.1)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock.unlink()


def code(root: Path, name: str, text: str, by: str | None = None) -> dict:
    """Pass the code the sign-in page shows to the waiting tool. Kept nowhere: the worker removes the file
    before it writes the code to the tool's input."""
    person_only(root, by)
    text = (text or "").strip()
    if not _CODE.fullmatch(text):
        raise Refused("That does not look like the code from the sign-in page. Copy it again and paste it.")
    doc = _read(root, name)
    if not _alive(doc):
        raise Refused("The sign-in is no longer waiting. Press Renew again.")
    d = _dir(root, name)
    tmp = d / f".code-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, d / "code")
    return _status(root, name)


def cancel(root: Path, name: str, by: str | None = None) -> dict:
    """The person closed the window: the worker ends the tool."""
    person_only(root, by)
    _reap(root, name)
    doc = _read(root, name)
    if _alive(doc):
        (_dir(root, name) / "stop").touch()
    return _status(root, name)


def replace_key(root: Path, name: str, value: str, by: str | None = None) -> dict:
    """Put a new value in for the key a check names (the existing safe way: keystore.add, as
    `orch secret add`), then check again. The value is never printed, logged or kept anywhere else. The key
    name comes ONLY from the person's own recipes in the guarded orch home, never from a saved result."""
    from orch import keystore

    person_only(root, by)
    value = (value or "").strip()  # a pasted key often brings a space or a line end along
    row = next((r for r in health.workspace_recipes(root) if r["name"] == name), None)
    key = (row or {}).get("key")
    if not key:
        raise Refused("This check names no key to replace.")
    old = next((k for k in keystore.list_keys(root) if k.get("name") == key), None)
    kind = (old or {}).get("type") or "token"
    if kind == "key-file":
        raise Refused(
            "This key is a file. Replace it in a terminal in the workspace folder with: "
            f"orch secret add {key} --type key-file --file <new file>"
        )
    keystore.add(root, key, kind, value)
    return after(root, name)


# ----------------------------------------------------------------------------------------- after a renew


def after(root: Path, name: str) -> dict:
    """Check every login again (the warning goes away by itself) and, when this one works now, let the
    tickets that wait only for it go on. {state, ends_at, went_on}."""
    doc = health.check(root, go_on=False)  # this one says which tickets went on
    row = next((r for r in doc["items"] if r.get("name") == name), None)
    st = (row or {}).get("state")
    went: list[str] = []
    if st in ("works", "soon"):
        went = go_on(root, (row or {}).get("helper"))
    return {"state": st or "unreachable", "ends_at": (row or {}).get("ends_at"), "went_on": went}


def _waits_for_login(t: dict) -> bool:
    w = t.get("waiting_on") or {}
    if t.get("status") != "waiting":
        return False
    return w.get("signin") is True or (w.get("start") is True and "login" in str(w.get("ref") or "").lower())


def waits_for_signin(t: dict) -> bool:
    """ORCH-3774: a ticket that waits only for the helper's sign-in (an answer or a Save while signed out)."""
    w = t.get("waiting_on") or {}
    return _prepare_waits_for_signin(t) or (t.get("status") == "waiting" and w.get("signin") is True)


def _prepare_waits_for_signin(t: dict) -> bool:
    """ORCH-3774: Save while the helper was signed out: the ticket is prepared once the sign-in works."""
    p = t.get("prepare") if isinstance(t.get("prepare"), dict) else {}
    return t.get("status") == "open" and p.get("state") == "waiting" and p.get("signin") is True


def _set_here(root: Path, t: dict) -> bool:
    """ORCH-5298: the wait for the sign-in (the ticket's wait, or its Prepare's) was set on this computer
    (history.wait_here; without sync always). One that arrived through sync is left for a person."""
    w = t.get("prepare") if _prepare_waits_for_signin(t) else t.get("waiting_on")
    return history.wait_here(root, t, w)


def go_on(root: Path, helper: str | None) -> list[str]:
    """Tickets that wait only because this tool's login stopped (a start that failed for no login, or a live
    session that shows the tool's login screen): end what is left of the run and start it again, continuing
    the conversation. Returns the ticket keys. Never raises; a ticket that cannot start says so itself."""
    if not helper:
        return []
    from orch import runs_live

    went = []
    for t in tickets.list_all(root):
        try:
            if not _set_here(root, t):
                continue  # ORCH-5298: a wait for the sign-in that came through sync starts nothing here
            if _prepare_waits_for_signin(t):
                if adapters.load(adapters.chosen(root), root)["adapter"] == helper:
                    runs.start(root, t["id"], runs_live.AUTOMATION_BY, prepare=True)
                continue
            if not _waits_for_login(t):
                continue
            tid = t["id"]
            rec = runs.read(root, tid)
            agent = (rec or {}).get("agent") or adapters.chosen(root)
            if adapters.load(str(agent), root)["adapter"] != helper:
                continue
            if rec:
                runs_live.stop(root, tid)  # the login screen in the old session does not go away by itself
            runs.start(root, tid, runs_live.AUTOMATION_BY)
            tickets.log(root, tid, "The login works again, so the helper goes on.", BY)
            went.append(t.get("key") or tid)
        except Exception:  # noqa: BLE001  one ticket never holds up the others
            continue
    return went


# -------------------------------------------------------------------------------------------- the worker


def _tool_started(pid: int) -> str:
    """The start time of a process as ps tells it ('' when unknown): with the pid it names ONE process."""
    try:
        r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return (r.stdout or "").strip() if isinstance(r.stdout, str) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _reap(root: Path, name: str, locked: bool = False) -> None:
    """The worker is gone (killed, no final state) but its tool may still run: end the tool's process group.
    Only the pid the worker wrote in the guarded state, only while it still is that process (same start time),
    or, when the tool itself is gone, the rest of its group. Under the start lock: never undoes a start."""
    doc = _read(root, name)
    pgid = (doc or {}).get("tool_pid")
    if not isinstance(pgid, int) or pgid <= 1 or os.name == "nt" or _alive(doc):
        return
    try:
        with contextlib.nullcontext() if locked else _start_lock(root, name, wait=0):
            doc = _read(root, name)  # again, under the lock: a start may have run meanwhile
            if not doc or _alive(doc) or doc.get("tool_pid") != pgid:
                return
            same = _tool_started(pgid)
            if same and same != doc.get("tool_started"):
                pass  # the pid was reused by another process: leave it alone
            else:
                with contextlib.suppress(OSError):
                    os.killpg(pgid, 0)  # raises when nothing is left in the group
                    runs.kill_tree(pgid, grace=1.0)
            _write(
                root,
                name,
                {k: v for k, v in doc.items() if k not in ("schema", "name", "tool_pid", "tool_started")},
            )
    except Refused:
        return  # a start is running right now: it reaps for itself


def _worker_allowed(root: Path, name: str) -> bool:
    """Only the worker a person's start launched: its one-time token matches the hash start kept in the
    guarded state, and is used up here (a second worker, or one a helper starts by hand, is refused)."""
    token = _take_secret(TOKEN_ENV)
    doc = _read(root, name)
    want = (doc or {}).get("token")
    if not (token and isinstance(want, str) and doc.get("state") == "starting"):
        return False
    if not hmac.compare_digest(_hash(token), want):
        return False
    _write(root, name, {k: v for k, v in doc.items() if k not in ("schema", "name", "token")})  # used up
    return True


def work(root: Path, name: str) -> int:
    """`orch logins renew <name> --worker`: run the tool's sign-in, pass on the link and the code, end with a
    re-check. Writes only the few facts above. Runs only with the one-time token of a person's start."""
    if not _worker_allowed(root, name):
        raise Refused(PERSON_ONLY)
    s = spec(root, name)
    binary = adapters.find_binary(s["binary"]) if s else None
    started = _now()
    if not binary or _real_tool_in_test(binary):
        _write(root, name, {"state": "failed", "started_at": started, "beat_at": _now()})
        return 1
    d = _dir(root, name)
    try:
        proc = subprocess.Popen(
            [binary, *s["argv"][1:]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env=adapters.with_binary_dir(dict(os.environ), [binary]),
            # the tool leads its OWN process group, its pid is kept in the state: a SIGTERM to the worker ends
            # the tool first (below), and when the worker was SIGKILLed the next start / status / close ends
            # the group (_reap), so no sign-in is left running
            start_new_session=os.name != "nt",
        )
    except OSError:
        _write(root, name, {"state": "failed", "started_at": started, "beat_at": _now()})
        return 1
    tool = {"tool_pid": proc.pid, "tool_started": _tool_started(proc.pid)}
    _write(root, name, {"state": "starting", "started_at": started, "beat_at": _now(), **tool})
    found: dict = {"n": 0, "at": 0.0}  # how many bytes the tool printed and when it last did (never the text)
    buf = bytearray()

    def read() -> None:
        # the tool's output is looked at for the link only, in memory, and never written anywhere
        while True:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
            if not chunk:
                return
            found["n"], found["at"] = found["n"] + len(chunk), time.time()
            if "link" not in found and len(buf) < _BUF:
                buf.extend(chunk[: _BUF - len(buf)])
                url = link_in(buf.decode("utf-8", "replace"), s["links"])
                if url:
                    found["link"] = url

    def end_tool(*_):
        with contextlib.suppress(Exception):
            runs.kill_tree(proc.pid, grace=1.0)
        raise SystemExit(1)

    if os.name != "nt" and threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, end_tool)  # a killed worker leaves no sign-in running without a parent
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    state, end, sent, again = "starting", time.time() + LIMIT, None, False
    while proc.poll() is None:
        if (d / "stop").exists() or time.time() > end:
            runs.kill_tree(proc.pid, grace=1.0)
            proc.wait()
            with contextlib.suppress(OSError):
                (d / "stop").unlink()
            _write(root, name, {"state": "stopped", "started_at": started, "beat_at": _now()})
            return 1
        if state == "starting" and "link" in found:
            state = "link"
        quiet = time.time() - found["at"] > ASKS_AGAIN
        if state == "checking" and sent is not None and found["n"] > sent and quiet:
            state, sent, again = "link", None, True  # the tool answered and still waits: it wants the code
        cf = d / "code"
        if cf.exists():
            try:
                text = cf.read_bytes()[:600]
            finally:
                with contextlib.suppress(OSError):
                    cf.unlink()
            with contextlib.suppress(OSError, ValueError):
                sent = found["n"]
                proc.stdin.write(text.strip() + b"\n")
                proc.stdin.flush()
                state, again = "checking", False
        doc = {"state": state, "started_at": started, "beat_at": _now(), **tool}
        if "link" in found:
            doc["link"] = found["link"]
        if again:
            doc["again"] = True  # the last code was not taken: the window asks for it once more
        _write(root, name, doc)
        time.sleep(0.4)
    reader.join(timeout=2)
    _write(root, name, {"state": "checking", "started_at": started, "beat_at": _now()})
    res = after(root, name) if proc.returncode == 0 else {"state": "renew"}
    ok = res["state"] in ("works", "soon")
    final = {"state": "done" if ok else "failed", "started_at": started, "beat_at": _now()}
    if ok:
        final["ends_at"] = res.get("ends_at")
        final["went_on"] = res.get("went_on") or []
    _write(root, name, final)
    return 0 if ok else 1

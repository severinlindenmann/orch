"""ORCH-4729: the setup check, `orch doctor workspace`: is this workspace ready for its helpers?

One row per part, each a plain fact and at most one next step: the helper tool, a first finished run, each
sign-in that ran out, the folder, the relay, publish, paired phones, and one row per add-on that brings its
own ([[setup_check]] in its manifest: core names no add-on). A part that is off has no row and no word
(R1.1).

It only informs. Work waits for one thing alone, the helper tool (toolhold.py); nothing here asks, sends,
publishes, starts a helper or costs a token. The relay and publish are asked who this workspace is,
nothing more.

A row: {"id", "label", "ok": true | false | null (not yet, nothing wrong), "fact", "next"}. The last result is
kept in the guarded home for the dashboard (facts for a person to read; nothing decides on it).
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from orch import addons, config, health, net, procs, tickets
from orch.errors import Refused

SCHEMA = "orch.setup-check/1"
FILE = "setup-check.json"
NET_SECONDS = 5  # one question to the relay or publish
ADDON_SECONDS = 8  # an add-on's own row
ALL_SECONDS = 12  # the whole list: what has not answered by then says so (or has no row)
STALE = 15 * 60  # the dashboard asks for a new look after this long
ASK_EVERY = 60


def _row(id_: str, label: str, ok: bool | None, fact: str, nxt: str | None = None) -> dict:
    fact = fact if len(fact) <= 200 else fact[:199].rstrip() + "…"
    return {"id": id_, "label": label, "ok": ok, "fact": fact, "next": None if ok else nxt}


def _helper(root: Path) -> dict | None:
    from orch import toolhold

    s = toolhold.state(root, ask=True)
    name = s["label"]
    if s["state"] == toolhold.GONE:
        return _row(
            "helper", "Helper tool", False, f"{name} is not found on this computer. Automatic work waits.",
            f"Install {name}, or pick another helper in Settings > Your helper.",
        )  # fmt: skip
    if s["state"] == toolhold.OUT:
        return _row(
            "helper", "Helper tool", False, f"{name} is not signed in. Automatic work waits.",
            "Sign in to it. The waiting work then goes on by itself.",
        )  # fmt: skip
    if s["state"] == toolhold.OK:
        return _row("helper", "Helper tool", True, f"{name} is found and signed in.")
    if name:
        return _row(
            "helper", "Helper tool", None, f"{name} is found. It did not say whether it is signed in."
        )
    from orch import adapters

    try:
        label = adapters.load(adapters.chosen(root), root)["label"]
    except Exception:  # noqa: BLE001
        return _row(
            "helper", "Helper tool", False, "No helper tool is found on this computer.",
            "Install one, then pick it in Settings > Your helper.",
        )  # fmt: skip
    return _row("helper", "Helper tool", None, f"{label} is chosen. orch cannot check its sign-in.")


def _first_run(root: Path) -> dict:
    done = any(
        isinstance(r, dict) and r.get("ended")
        for t in tickets.list_all(root)
        for r in (t.get("runs") if isinstance(t.get("runs"), list) else [])
    )
    if done:
        return _row("first-run", "First run", True, "A helper has finished a run here.")
    return _row("first-run", "First run", None, "No helper has finished a run here yet.")


def _sign_in(root: Path) -> dict | None:
    """Every sign-in, connection and key a helper needs here that ran out, in one row (the chosen helper tool
    has its own). A helper tool nobody chose here is left out, as orch doctor and Home do (ORCH-4891): nobody
    misses it. From the last saved check, so no tool runs here."""
    items = [
        x for x in (health.last(root) or {}).get("items") or []
        if isinstance(x, dict) and not (x.get("chosen") or x.get("helper")) and x.get("state") != "unchecked"
    ]  # fmt: skip
    if not items:
        return None
    out = [str(x.get("label") or x.get("name")) for x in items if x.get("state") == "renew"]
    if not out:
        return _row("sign-in", "Sign-in", True, "No sign-in that helpers use here has run out.")
    return _row(
        "sign-in", "Sign-in", False, f"Not signed in: {', '.join(out)}.",
        "Sign in again before work needs them (orch logins shows how).",
    )  # fmt: skip


def _folder(root: Path) -> dict | None:
    from orch import cli_leave

    bad = cli_leave.folder_row(root)
    if bad:
        return _row("folder", "Folder", bad["ok"], bad["fact"], bad["next"])
    if sys.platform == "darwin" and cli_leave.background_folder(root):
        return _row("folder", "Folder", True, "Background services can run from this folder.")
    return None


def _connected(root: Path, name: str) -> bool | None:
    """None: off here, so it has no row and no word."""
    if name not in addons.active(root):
        return None
    try:
        net.load_service(root, name)
    except Refused:
        return False
    return True


def _service(root: Path, name: str, ask: Callable[[], object]) -> dict | None:
    label = name.capitalize()
    on = _connected(root, name)
    if on is None:
        return None
    if not on:
        return _row(
            name, label, False, f"{label} is on, but this workspace is not connected to it yet.",
            f"Paste the text your admin gives you: orch {name} connect --paste",
        )  # fmt: skip
    try:
        ask()
    except Refused as e:
        status = getattr(e, "status", None)
        if status in (401, 403):
            return _row(
                name, label, False, f"{label} does not accept this workspace any more.",
                "Ask your admin for a new connection text.",
            )  # fmt: skip
        return _late(name, label)
    except (OSError, ValueError):
        return _late(name, label)
    return _row(name, label, True, f"{label} answers and knows this workspace.")


def _late(name: str, label: str) -> dict:
    return _row(name, label, False, f"{label} did not answer just now.", "Nothing to do: orch tries again.")


def _relay(root: Path) -> dict | None:
    from orch import relay

    return _service(root, "relay", lambda: relay.whoami_quick(root))


def _publish(root: Path) -> dict | None:
    from orch import publish

    return _service(
        root, "publish", lambda: publish._api(root, "GET", "/v1/whoami", timeout=NET_SECONDS, retry=False)
    )


def _phones(root: Path) -> dict | None:
    """From the saved list of who this workspace can reach; only while the relay is connected."""
    if not _connected(root, "relay"):
        return None
    from orch import relay

    n = len({p["id"] for p in relay._read_dir(root).get("phones", [])
             if isinstance(p, dict) and str(p.get("id", "")).startswith("ph_")})  # fmt: skip
    if n:
        return _row("phones", "Phones", True, f"{n} phone{'' if n == 1 else 's'} paired.")
    return _row("phones", "Phones", None, "No phone is paired.")


def _addon(root: Path, name: str, m: dict, entry: dict) -> dict | None:
    """An add-on's own row. No answer in time, a crash or a wrong shape: no row (never a false alarm)."""
    from orch import needs

    own: dict = {} if os.name == "nt" else {"start_new_session": True}
    try:
        p = subprocess.Popen(  # noqa: S603 - our own interpreter and the add-on's module
            addons.command(m, *entry["args"]), cwd=root, env=addons._child_env(root, name),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", **own,
        )  # fmt: skip
    except OSError:
        return None
    procs.die_with_me(p)
    try:
        out, _ = p.communicate(timeout=ADDON_SECONDS)
        doc = json.loads(out) if p.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError):
        needs._kill_tree(p)
        return None
    if not isinstance(doc, dict) or type(doc.get("ok")) is not bool or not _words(doc.get("fact")):
        return None
    nxt = doc.get("next")
    return _row(f"addon-{name}", entry["label"], doc["ok"], doc["fact"], nxt if _words(nxt) else None)


def _words(v: object) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 200 and v.isprintable()


def _parts(root: Path) -> list[tuple[str, Callable[[], dict | None]]]:
    parts: list[tuple[str, Callable[[], dict | None]]] = [
        (n, lambda f=f: f(root))
        for n, f in (
            ("helper", _helper), ("first-run", _first_run), ("sign-in", _sign_in), ("folder", _folder),
            ("relay", _relay), ("publish", _publish), ("phones", _phones),
        )
    ]  # fmt: skip
    found = addons.discover()
    for name in sorted(addons.active(root)):
        m = found.get(name) or {}
        for i, entry in enumerate(m.get("setup_check") or []):
            parts.append((f"{name}-{i}", lambda n=name, m=m, e=entry: _addon(root, n, m, e)))
    return parts


def rows(root: Path) -> list[dict]:
    """Every part side by side, in a fixed order; the whole list takes at most ALL_SECONDS."""
    parts = _parts(root)
    got: dict[str, dict | None] = {}

    def look(key: str, fn: Callable[[], dict | None]) -> None:
        with contextlib.suppress(Exception):  # one broken part never hides the others
            got[key] = fn()

    threads = [threading.Thread(target=look, args=p, daemon=True) for p in parts]
    for t in threads:
        t.start()
    end = time.monotonic() + ALL_SECONDS
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    out = []
    for key, _ in parts:
        r = dict(got).get(key)
        if key in ("relay", "publish") and key not in got:
            r = _late(key, key.capitalize())
        elif key == "helper" and key not in got:
            r = _row("helper", "Helper tool", None, "The helper tool did not answer in time.")
        if r:
            out.append(r)
    return out


def _path(root: Path) -> Path:
    """Beside the login checks' result, in the guarded home: a helper cannot write rows a person then reads.
    Raises Refused when there is no such place (then nothing is kept or shown)."""
    return health._path(root).with_name(FILE)


def check(root: Path) -> dict:
    """Look now and keep the result for the dashboard."""
    helper = config.agent_name(root)  # before the look: a change meanwhile makes this result an old one
    found = rows(root)
    doc = {
        "schema": SCHEMA,
        "helper": helper,
        "checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ok": all(r["ok"] is not False for r in found),
        "problems": sum(r["ok"] is False for r in found),
        "rows": found,
    }
    with contextlib.suppress(OSError, Refused):
        net.write_json(_path(root), doc)
        os.chmod(_path(root), 0o600)
    return doc


def _kept(root: Path) -> dict | None:
    try:
        doc = net.read_json(_path(root), None)
    except Refused:
        return None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("rows"), list):
        return None
    return doc


def _other_helper(root: Path, doc: dict) -> bool:
    """ORCH-5692: another helper was picked since this look (or it does not say for which one it was)."""
    return "helper" not in doc or doc["helper"] != config.agent_name(root)


def last(root: Path) -> dict | None:
    """The kept result. Its helper row is left out once another helper is picked: soon() looks again."""
    doc = _kept(root)
    if doc is None:
        return None
    other = _other_helper(root, doc)
    good = [
        r for r in doc["rows"]
        if isinstance(r, dict) and r.get("ok") in (True, False, None)
        and all(_words(r.get(k)) for k in ("id", "label", "fact"))
        and (r.get("next") is None or _words(r["next"]))
        and not (other and r["id"] == "helper")
    ]  # fmt: skip
    return {**doc, "rows": good}


def soon(root: Path) -> bool:
    """A new look in the background when the kept one is older than STALE or was for another helper,
    asked for at most once per ASK_EVERY. Never waits, never raises (the dashboard's Settings page calls
    it)."""
    try:
        if os.environ.get("ORCH_NO_HEALTH_CHECK") or procs.bg_depth() >= 1:
            return False
        now = time.time()

        def age(p: Path) -> float:
            try:
                d = now - p.stat().st_mtime
                return 0.0 if -2 < d < 0 else d  # Windows: a file's time runs a little ahead of the clock
            except OSError:
                return float("inf")

        mark = _path(root).with_name("setup-check-asked")
        kept = _kept(root)
        fresh = 0 <= age(_path(root)) < STALE and not (kept and _other_helper(root, kept))
        if fresh or 0 <= age(mark) < ASK_EVERY:
            return False
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.touch()
        return procs.background_start(
            root,
            procs.orch_python_argv("doctor", "workspace", "--json"),
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
    except Exception:  # noqa: BLE001
        return False


def _line(r: dict) -> str:
    return f"{r['label']}: {r['fact']}" + (f" {r['next']}" if r["next"] else "")


def text(doc: dict) -> str:
    words = {True: "ok      ", False: "to do   ", None: "        "}
    n = doc["problems"]
    end = "This workspace is ready." if not n else f"{n} thing{'' if n == 1 else 's'} to do."
    return "\n".join(["Setup check", *(f"  {words[r['ok']]}{_line(r)}" for r in doc["rows"]), end])


def init_lines(root: Path, helper_said: bool = False) -> list[str]:
    """The end of `orch init` in a new workspace: only what is still to do. helper_said: init named the
    missing sign-in already."""
    if os.environ.get("ORCH_NO_HEALTH_CHECK"):  # tests: never the real tools
        return []
    todo = [r for r in check(root)["rows"] if r["ok"] is False and not (helper_said and r["id"] == "helper")]
    return [f"To do       {_line(r)}" for r in todo] + ["Check again any time: orch doctor workspace"]

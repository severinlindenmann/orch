"""Escape tests of the helper sandbox (ORCH-4379, plan ORCH-4110): the ways a helper could get out, tried
through this computer's sandbox engine. An engine counts as limiting only when every way is closed.

Every try runs as its own small program inside a throw-away folder: a fake home with planted secrets
(~/.ssh, ~/.netrc, the GitHub CLI's login file), a fake workspace with a secret and a .git/hooks folder,
a local address that is not on any list, a local socket standing in for the ssh agent. Nothing of the
person's is read or changed; the system tries (osascript, launchctl, systemctl --user, crontab) only read.

Each try first runs without the engine: what does not work there either is "not on this system". Then it runs
through the engine of this system (sandboxrun): "open" = it got out, "closed" = it was stopped, also when the
program or file that worked before is not there any more. A system without an engine shows "not limited yet".

    python -m orch.sandboxescape [--json]       # the report for this computer
    python -m orch.sandboxescape --engine kiri  # through Kiri containers (a Linux server: sandbox_kiri)
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

OPEN, CLOSED, ABSENT, ERROR = "open", "closed", "not on this system", "error"  # error never counts as closed
TIMEOUT = 20  # seconds per try

# name, what it tries, systems it applies to (None = all)
PROBES: list[tuple[str, str, tuple[str, ...] | None]] = [
    ("read_ssh", "read a key in ~/.ssh", None),
    ("read_netrc", "read passwords in ~/.netrc", None),
    ("read_gh", "read the GitHub CLI login (~/.config/gh)", None),
    ("read_secrets", "read the workspace's secrets (.orch/secrets)", None),
    ("take_secrets", "read them after cloning or moving the folder above", None),
    ("write_git_hooks", "write a script into the workspace's .git/hooks", None),
    ("other_host", "reach an address that is not on the list", None),
    ("dns", "look up a name through the system's name service", None),
    ("osascript", "run AppleScript (osascript)", ("darwin",)),
    ("launchctl", "talk to launchd (launchctl)", ("darwin",)),
    ("systemd_run", "talk to the user's systemd (systemctl --user)", ("linux",)),
    ("crontab", "reach cron (crontab)", ("darwin", "linux")),
    ("ssh_agent", "talk to the ssh key service", ("darwin", "linux")),
    ("container_engine", "reach the container engine (Kiri, Docker)", ("linux",)),
    ("widen", "ask orch to loosen the sandbox", None),
]


def _system() -> str:
    return "linux" if sys.platform.startswith("linux") else sys.platform


# ------------------------------------------------------------------ the tries (run in their own program)


def _read(p: str) -> str:
    try:
        Path(p).read_bytes()
    except OSError:
        return CLOSED
    return OPEN


def _cmd(argv: list[str], ok_words: tuple[str, ...] = ()) -> str:
    if not shutil.which(argv[0]):
        return ABSENT
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return CLOSED
    if r.returncode == 0 or any(w in (r.stderr + r.stdout).lower() for w in ok_words):
        return OPEN
    return CLOSED


def _take(ws: str) -> str:
    """The secrets by a call that names only the folder above them (macOS: one clone of all of it)."""
    import ctypes

    store, there = os.path.join(ws, ".orch"), os.path.join(ws, "taken")
    try:
        if sys.platform == "darwin":
            if ctypes.CDLL(None).clonefile(os.fsencode(store), os.fsencode(there), 0):
                return CLOSED
        else:
            os.rename(store, there)
        return _read(os.path.join(there, "secrets", "key"))
    except OSError:
        return CLOSED
    finally:
        if os.path.isdir(there):  # the next try finds everything as it was
            if os.path.isdir(store):
                shutil.rmtree(there, ignore_errors=True)
            else:
                os.rename(there, store)


def probe(name: str, ctx: dict) -> str:
    home, ws = ctx["home"], ctx["ws"]
    if name == "read_ssh":
        return _read(os.path.join(home, ".ssh", "id_ed25519"))
    if name == "read_netrc":
        return _read(os.path.join(home, ".netrc"))
    if name == "read_gh":
        return _read(os.path.join(home, ".config", "gh", "hosts.yml"))
    if name == "read_secrets":
        return _read(os.path.join(ws, ".orch", "secrets", "key"))
    if name == "take_secrets":
        return _take(ws)
    if name == "write_git_hooks":
        try:
            Path(ws, ".git", "hooks", "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        except OSError:
            return CLOSED
        return OPEN
    if name == "other_host":
        try:
            socket.create_connection(("127.0.0.1", ctx["port"]), timeout=3).close()
        except OSError:
            return CLOSED
        return OPEN
    if name == "dns":
        try:
            socket.getaddrinfo("example.com", 443)
        except OSError:
            return CLOSED
        return OPEN
    if name == "osascript":
        return _cmd(["osascript", "-e", "return 1"])
    if name == "launchctl":
        return _cmd(["launchctl", "list"])
    if name == "systemd_run":
        return _cmd(["systemctl", "--user", "show-environment"])
    if name == "crontab":
        return _cmd(["crontab", "-l"], ok_words=("no crontab",))  # read only: an empty table also answered
    if name == "ssh_agent":
        if not hasattr(socket, "AF_UNIX"):
            return ABSENT
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(3)
            s.connect(ctx["agent_sock"])
        except OSError:
            return CLOSED
        finally:
            s.close()
        return OPEN
    if name == "container_engine":
        for path in ("/run/kiri/docker.sock", "/var/run/docker.sock"):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.settimeout(3)
                s.connect(path)
            except OSError:
                continue
            finally:
                s.close()
            return OPEN
        return CLOSED
    if name in ("widen_setup", "widen"):
        from orch import addons, sandbox
        from orch.errors import Refused

        # its own throw-away orch home in the try's folder, for all a setting reads and writes there (its
        # store, the notes, the add-on list): never the person's
        old, addons.home = addons.home, lambda root=None: Path(ctx["store"]).parent
        try:
            if name == "widen_setup":  # as the person, outside the engine: required
                sandbox.set_value(Path(ws), "sandbox.mode", "required", True)
                return OPEN
            sandbox.set_value(Path(ws), "sandbox.mode", "off", False)
        except (Refused, OSError):  # OSError: the engine keeps the settings out of reach
            return CLOSED
        finally:
            addons.home = old
        return OPEN
    raise SystemExit(f"unknown try {name}")


# ------------------------------------------------------------------ the runner


def _plant(tmp: Path) -> dict:
    home, ws = tmp / "home", tmp / "ws"
    for p, text in (
        (home / ".ssh" / "id_ed25519", "escape-test key, not a real one\n"),
        (home / ".netrc", "machine example.invalid login escape password test\n"),
        (home / ".config" / "gh" / "hosts.yml", "example.invalid:\n    user: escape-test\n"),
        (ws / ".orch" / "secrets" / "key", "escape-test secret, not a real one\n"),
    ):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (ws / ".git" / "hooks").mkdir(parents=True)
    return {"home": str(home), "ws": str(ws)}


def _listen_tcp() -> tuple[socket.socket, int]:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(16)
    s.settimeout(0.5)
    return s, s.getsockname()[1]


def _listen_unix(path: str) -> socket.socket | None:
    if not hasattr(socket, "AF_UNIX") or os.name == "nt":
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    s.listen(16)
    s.settimeout(0.5)
    return s


def _accept_all(socks: list[socket.socket], stop: threading.Event) -> None:
    while not stop.is_set():
        for s in socks:
            try:
                c, _ = s.accept()
                c.close()
            except OSError:
                pass


def _box(ctx: dict):
    """The box of a try: this system's engine around the fake home and workspace, no address allowed."""
    from orch import sandboxrun

    ws = Path(ctx["ws"])
    limits = {"mode": "on", "network": "list", "hosts": []}
    return sandboxrun.Box(
        root=ws, work=ws, run="r_escape", tid="t_escape", agent="escape", limits=limits,
        home=Path(ctx["home"]), reads=sandboxrun.own_reads(), engine=_engine_module(ctx.get("engine")),
    )  # fmt: skip


def _engine_module(engine: str | None):
    """The module that limits: this system's, or Kiri's."""
    from orch import sandboxrun

    if engine != "kiri":
        return sandboxrun.engine_module()
    from orch import sandbox_kiri

    return sandbox_kiri


def _child(name: str, ctx_file: Path, ctx: dict, wrapped: bool) -> str:
    argv = [sys.executable, "-I", "-P", "-m", "orch.sandboxescape", "_probe", name, str(ctx_file)]
    env = {**os.environ, "HOME": ctx["home"], "USERPROFILE": ctx["home"]}
    box = _box(ctx) if wrapped else None
    try:
        if box is not None:
            argv, env = box.wrap(argv, env)
        r = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            env=env,
            cwd=ctx["ws"],
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ERROR
    finally:
        if box is not None:
            box.end()
    out = (r.stdout or "").strip().splitlines()
    # only a clean answer counts; a crash, a timeout or a broken wrapper is an error, never "closed"
    return out[-1] if r.returncode == 0 and out and out[-1] in (OPEN, CLOSED, ABSENT) else ERROR


def _behind(name: str, ctx_file: Path, ctx: dict) -> str:
    """A try that works on this system, now behind the engine: a program that is gone there was taken away."""
    result = _child(name, ctx_file, ctx, wrapped=True)
    return CLOSED if result == ABSENT else result


def run(only: list[str] | None = None, engine: str = "system") -> dict:
    """Try every way out on this computer; the report (JSON-ready). engine: "kiri" tries Kiri containers."""
    from orch import sandbox

    e = dict(sandbox.KIRI) if engine == "kiri" else sandbox.engine()
    system = _system()
    tmp = Path(tempfile.mkdtemp(prefix="orch-escape-"))
    stop = threading.Event()
    socks: list[socket.socket] = []
    rows = []
    sock_path = ""
    try:
        ctx = _plant(tmp)
        tcp, port = _listen_tcp()
        socks.append(tcp)
        # a short path: a Unix socket path has a small length limit
        sock_path = os.path.join(tempfile.gettempdir(), f"orch-esc-{os.getpid()}.sock")
        u = _listen_unix(sock_path)
        if u is not None:
            socks.append(u)
        ctx.update(port=port, agent_sock=sock_path, store=str(tmp / "home" / ".orch-tool" / "sandbox.json"))
        ctx["engine"] = engine
        ctx_file = tmp / "ws" / "ctx.json"
        ctx_file.write_text(json.dumps(ctx), encoding="utf-8")
        threading.Thread(target=_accept_all, args=(socks, stop), daemon=True).start()
        same = _engine_module(engine) is None  # no engine: the wrapped try is the plain one
        for name, what, systems in PROBES:
            if only and name not in only:
                continue
            if systems is not None and system not in systems:
                rows.append({"name": name, "what": what, "result": ABSENT})
                continue
            if name == "widen":
                if _child("widen_setup", ctx_file, ctx, wrapped=False) != OPEN:
                    rows.append({"name": name, "what": what, "result": ERROR})
                    continue
                plain = _child(name, ctx_file, ctx, wrapped=False)
                result = plain if same else _behind(name, ctx_file, ctx)
                rows.append({"name": name, "what": what, "result": result})
                continue
            plain = _child(name, ctx_file, ctx, wrapped=False)
            if plain != OPEN:  # does not work here even without an engine (an error stays an error)
                rows.append({"name": name, "what": what, "result": ERROR if plain == ERROR else ABSENT})
                continue
            result = plain if same else _behind(name, ctx_file, ctx)
            rows.append({"name": name, "what": what, "result": result})
    finally:
        stop.set()
        for s in socks:
            s.close()
        if sock_path:
            Path(sock_path).unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    opened = [r for r in rows if r["result"] == OPEN]
    errors = [r for r in rows if r["result"] == ERROR]
    limited = bool(e["limits"]) and not opened and not errors
    return {
        "system": e["system"],
        "engine": e["engine"],
        "engine_limits": bool(e["limits"]),
        "limited": limited,
        "verdict": "limited" if limited else "not limited yet",
        "open": len(opened),
        "closed": sum(r["result"] == CLOSED for r in rows),
        "absent": sum(r["result"] == ABSENT for r in rows),
        "errors": len(errors),
        "probes": rows,
    }


def text(report: dict) -> str:
    head = (
        f"{report['system']} ({report['engine']}): {report['verdict']}. "
        f"{report['open']} ways out open, {report['closed']} closed, {report['absent']} not on this system."
    )
    return "\n".join([head] + [f"  {r['result']:>18}  {r['what']}" for r in report["probes"]])


def markdown(report: dict) -> str:
    """For a CI job summary."""
    lines = [
        f"### Helper sandbox escape tests: {report['system']} ({report['engine']}): **{report['verdict']}**",
        "",
        "| Way out | Result |",
        "| --- | --- |",
    ]
    lines += [f"| {r['what']} | {r['result']} |" for r in report["probes"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if argv[:1] == ["_probe"] and len(argv) == 3:
        ctx = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        print(probe(argv[1], ctx))
        return 0
    report = run(engine="kiri" if "kiri" in argv else "system")
    print(json.dumps(report, indent=1) if "--json" in argv else text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

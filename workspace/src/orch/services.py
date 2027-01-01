"""`orch start | stop | status`: background processes of active add-ons (contracts/addon-manifest.md).

The core knows no add-on by name. An active add-on with `background = true` implements `start --json`,
`stop --json` and `status --json`; `orch start` calls `start` on each, `orch stop` calls `stop`. What runs
where is kept in the user's orch folder (`running.json`: workspace, name, add-on, pid, url); dead pids are
dropped on read.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import adapters, addons, detach, diag, launchenv, procs, skills, startguard
from orch.errors import Refused

_local = threading.local()  # lock depth per thread: reentrant inside one thread only
WINDOWS = os.name == "nt"


@contextlib.contextmanager
def locked(timeout: float = 180.0):
    """One lock (ORCH_HOME/services.lock) around every start, stop and restart, so two orch processes never
    interleave their read-modify-write of running.json or stop what the other just started. Reentrant in this
    process. Gives up after `timeout` seconds with a clear message (the lock dies with its process)."""
    if getattr(_local, "depth", 0):
        _local.depth += 1
        try:
            yield
        finally:
            _local.depth -= 1
        return
    path = addons.home() / "services.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        end = time.monotonic() + timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > end:
                    raise Refused(
                        "Another orch start or stop is still running. Try again in a minute."
                    ) from None
                time.sleep(0.2)
        _local.depth = 1
        try:
            yield
        finally:
            _local.depth = 0
            if os.name == "nt":
                import msvcrt

                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass  # closing the file releases it; never mask the original exception
            # POSIX: closing the file releases the flock


def install_id() -> str:
    """Which orch install this process is: its Python environment folder (the uv tool folder's env). Kept on
    each running service, so an update from another install (a throwaway test one) never restarts it on its
    own build (ORCH-4116, addons._restart_updated)."""
    try:
        return str(Path(sys.prefix).resolve())
    except (OSError, RuntimeError):
        return str(sys.prefix)


def foreign_install(recorded: object) -> bool:
    """A service another orch install started that still exists (a recorded install folder that is gone is not
    in the way any more: this orch may take its services over). No record (an older orch): not foreign."""
    if not isinstance(recorded, str) or not recorded or recorded == install_id():
        return False
    try:
        return Path(recorded).is_dir()
    except OSError:
        return True


def running_path() -> Path:
    return addons.home() / "running.json"


def pid_alive(pid: int) -> bool:
    """True when pid > 1 names a running process. Never signals: 0, 1 and negatives are refused."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    if (
        os.name == "nt"
    ):  # os.kill(pid, 0) would end the process on Windows; exit code 259 is not proof of life
        import ctypes

        k = ctypes.windll.kernel32
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        k.WaitForSingleObject.restype = ctypes.c_ulong
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        h = k.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost):[0-9]{1,5}(/[!-~]*)?$")


def local_url(u: object) -> str | None:
    """Only a link to this computer (http://127.0.0.1:<port> or localhost) is printed or opened."""
    return u if isinstance(u, str) and len(u) <= 200 and URL_RE.match(u) else None


def _load(strict: bool = False) -> list[dict]:
    """The running list. A missing or broken file is empty; strict (a read that is written back): a file that
    is there but cannot be read right now raises its OSError, so a save never drops the other workspaces'
    services (ORCH-3981)."""
    try:
        data = json.loads(running_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except OSError:
        if strict:
            raise
        return []
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [
        e
        for e in data
        if isinstance(e, dict)
        and isinstance(e.get("workspace"), str)
        and isinstance(e.get("addon"), str)
        and isinstance(e.get("pid"), int)
        and (e.get("url") is None or local_url(e["url"]))
    ]


def _save(entries: list[dict]) -> None:
    p = running_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    procs.write_text_atomic(p, json.dumps(entries, indent=2) + "\n")


def running(strict: bool = False) -> list[dict]:
    """What runs now, by workspace: entries whose pid is gone are dropped (and the file is rewritten). A file
    that can't be read right now: empty and never rewritten; strict (a caller that saves it): Refused."""
    try:
        entries = _load(strict=True)
    except OSError as e:
        if strict:
            raise Refused(
                f"orch could not read its list of running services just now ({e.strerror or e}). "
                "Try again in a moment."
            ) from None
        return []
    alive = [e for e in entries if pid_alive(e["pid"])]
    if len(alive) != len(entries):
        up = {(e["workspace"], e["addon"]) for e in alive}
        for e in entries:
            if (e["workspace"], e["addon"]) not in up:
                _drop_heartbeat(Path(e["workspace"]), e["addon"])
        with contextlib.suppress(OSError):  # only tidying (a full disk): they drop on a later look
            _save(alive)
    return alive


def _ports_path() -> Path:
    return running_path().parent / "ports.json"


def _port_key(root: Path, name: str) -> str:
    return f"{root.resolve()}\t{name}"


def last_port(root: Path, name: str) -> int | None:
    """The port this workspace's add-on had when it last ran (kept across stop/start and updates), or None."""
    try:
        data = json.loads(_ports_path().read_text(encoding="utf-8"))
        v = data.get(_port_key(root, name)) if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
    return v if isinstance(v, int) and not isinstance(v, bool) and 1024 <= v < 65536 else None


def remember_port(root: Path, name: str, port: int) -> None:
    """For an add-on that was started or stopped by its own command, not by `orch start` (ORCH-6744)."""
    _remember_ports({name: port}, root)


def _remember_ports(found: dict[str, int], root: Path) -> None:
    """Best effort; a start never fails because this file cannot be written."""
    if not found:
        return
    try:
        try:
            data = json.loads(_ports_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        data.update({_port_key(root, n): p for n, p in found.items()})
        p = _ports_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        procs.write_text_atomic(p, json.dumps(data, indent=2) + "\n")
    except OSError:
        pass


def _url_port(u: object) -> int | None:
    m = re.search(r":(\d{1,5})(?:/|$)", u) if isinstance(u, str) else None
    return int(m.group(1)) if m else None


def _services(root: Path) -> dict[str, dict]:
    """Active add-ons of this workspace that have a background process."""
    return {n: m for n, m in sorted(addons.active_manifests(root).items()) if m["background"]}


def background(root: Path) -> list[str]:
    """The names of the add-ons that are on here and have a background process."""
    return list(_services(root))


def _command_line(pid: int) -> str | None:
    """The command line of a process of THIS user, or None (another user, gone, or it can't be read)."""
    try:
        if os.name == "nt":
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                capture_output=True, text=True, timeout=15, check=False, stdin=subprocess.DEVNULL,
            )  # fmt: skip
            return r.stdout.strip() or None  # the process list only shows this user's command lines
        r = subprocess.run(
            ["ps", "-ww", "-o", "uid=,command=", "-p", str(int(pid))],  # -ww: never cut short (Linux)
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    uid, _, cmd = r.stdout.strip().partition(" ")
    return cmd.strip() if uid == str(os.getuid()) and cmd.strip() else None


def _retire(root: Path, stopped: list[str] | None = None) -> list[str]:
    """A process the list of running services names for an add-on of this workspace that no longer runs in the
    background (an update made its page one the dashboard draws, ORCH-816: Focus) keeps the old code running
    and holds its port. The same for an add-on that is still on but whose package is gone (a reinstall that
    could not put it back, ORCH-1878): nothing else can stop it. It is stopped once its own command line shows
    it is that add-on's background process for this folder (`-m orch_<name> --dir <folder> serve|run|watch`),
    then dropped from the list. Lines for what was done; `stopped` gets the add-on names."""
    root = root.resolve()
    if addons.list_problem(root):  # "nothing is on" is not known: no process is stopped for it (ORCH-5552)
        return []
    keep, lines = _services(root), []
    on = set(addons.active(root))
    bad = addons.consent_problem(root)  # "off" may be only a lost entry: no process is stopped for it
    if bad and not bad["off"]:  # which ones went off is not known (ORCH-5696)
        return lines
    keep = {*keep, *(bad["off"] if bad else ())}
    entries = running()
    gone: set[int] = set()
    for e in entries:
        if e["workspace"] != str(root) or e["addon"] in keep or not addons.NAME_RE.match(e["addon"]):
            continue
        cmd = _command_line(e["pid"])
        wants = [
            f" -m orch_{e['addon']} --dir {d} {sub}"
            for d in (root, f'"{root}"')  # Windows quotes a path with spaces
            for sub in ("serve", "run", "watch")
        ]
        if not cmd or not any(cmd.endswith(w) or f"{w} " in cmd for w in wants):
            continue  # not verified: never signal a process orch can't name
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(e["pid"]), "/T", "/F"],
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
            else:
                import signal

                os.kill(e["pid"], signal.SIGTERM)
        except (OSError, subprocess.SubprocessError):
            continue
        for _ in range(30):
            if not pid_alive(e["pid"]):
                break
            time.sleep(0.1)
        else:
            continue  # still there: it stays listed, the next start, stop or update tries again
        gone.add(e["pid"])
        if stopped is not None:
            stopped.append(e["addon"])
        if e["addon"] in on:
            lines.append(
                f"Stopped {e['addon']} in {root.name}: its add-on is not installed. Put it back: orch update"
            )
        else:
            lines.append(
                f"Stopped the old {e['addon']} page of {root.name}: it is now part of the dashboard."
            )
    if gone:
        with contextlib.suppress(OSError):  # unreadable right now: never saved over; dead pids drop later
            _save([e for e in _load(strict=True) if e["pid"] not in gone])
    return lines


def _default_signals() -> None:
    """In the child before exec: the add-on and the daemon it starts get normal SIGHUP/SIGPIPE handling even
    when this process ignores them (an ignored signal is inherited through exec)."""
    import signal

    for sig in ("SIGHUP", "SIGPIPE"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), signal.SIG_DFL)


# s an add-on's `start` may take: longer than its own waits (dashboard: 30 s for its port, 60 s for the first
# answer), so a slow start works, or the add-on says itself why not (ORCH-6486: ended after 60 s before)
START_LIMIT = 120
RESTART_ENV = "ORCH_SERVICE_RESTART"  # set to "1" on the stop of a restart: the add-on comes straight back


def _call(
    root: Path, name: str, m: dict, sub: str, launch: dict[str, str] | None = None, restart: bool = False
) -> dict:
    """`launch`: overrides over the caller's environment (a restart: the system's HOME and ORCH_HOME, see
    launchenv). Nothing recorded is replayed. `restart`: this stop is half of a restart (an add-on was added,
    removed or updated); the add-on may keep what a real stop would end (Focus keeps the runs it started)."""
    base = launchenv.apply(dict(os.environ), launch) if launch else dict(os.environ)
    orch_bin = addons.orch_bin()
    # never the terminal's environment: a fixed set of variables and a PATH without its folders (ORCH-3317)
    base = launchenv.service_env(base, launchenv.own_dirs(orch_bin))
    env = {**base, "ORCH_ADDON": name, "ORCH_ROOT": str(root.resolve()), "ORCH_BIN": orch_bin}
    env["PYTHONIOENCODING"] = "utf-8"  # read as UTF-8 below, whatever the code page (ORCH-2968)
    env.pop(RESTART_ENV, None)
    if restart and sub == "stop":
        env[RESTART_ENV] = "1"
    env.pop("ORCH_PREFERRED_PORT", None)
    if sub == "start" and (pref := last_port(root, name)):
        env["ORCH_PREFERRED_PORT"] = str(pref)  # sticky ports: the add-on tries this one first
    if sub == "start":
        # ORCH-5363: an update run from a ticket left its names in the automation's environment, and orch took
        # its own background program for that helper. Only here: who may run `orch start`, `restart` and
        # `update` is checked before (service_guard.command); an add-on's own command still needs the names.
        env = adapters.human_environ(launchenv.without_handed(env))
        env = launchenv.with_tmux(env)  # a short PATH never hides an installed tmux (ORCH-2367)
    env = addons.addon_env(m, env)  # an add-on from a link: the cleaned environment (ORCH-4320)
    argv = addons.command(m, sub, "--json")
    if sub == "start":
        # under launchd / systemd, so what it starts never belongs to the terminal (ORCH-3317)
        try:
            r = detach.run(argv, root, env, START_LIMIT)
        except detach.TimedOut:
            return {"error": f"'{name} {sub}' did not answer within {START_LIMIT} seconds."}
        if r is not None:
            return _answer(r.returncode, r.stdout, r.stderr, sub)
    limit = START_LIMIT if sub == "start" else 60
    # Windows: subprocess.run's timeout ends only the venv launcher and then waits, without a limit, for the
    # real Python that still holds the output (ORCH-6675, as ORCH-3072)
    run = procs.run_within if WINDOWS else subprocess.run
    try:
        r = run(
            argv,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=limit,
            stdin=subprocess.DEVNULL,
            **({"preexec_fn": _default_signals} if os.name != "nt" else {}),
        )
    except subprocess.TimeoutExpired:
        return {"error": f"'{name} {sub}' did not answer within {limit} seconds."}
    return _answer(r.returncode, r.stdout, r.stderr, sub)


def _answer(returncode: int, stdout: str, stderr: str, sub: str) -> dict:
    """An add-on's answer: the JSON of its last output line, with its error line when it failed."""
    lines = [x for x in (stdout or "").splitlines() if x.strip()]
    try:
        data = json.loads(lines[-1]) if lines else {}
    except ValueError:
        # ORCH-4099: an answer printed over several lines (indented JSON) is read whole, never lost
        try:
            data = json.loads(stdout)
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    if returncode != 0 and "error" not in data and sub != "status":
        err = ((stderr or "").strip().splitlines() or [f"exit {returncode}"])[-1]
        data["error"] = err.removeprefix("Refused: ")
    return data


_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _printable(v: object, most: int = 200) -> str:
    """Add-on text for the terminal: no control characters (no escape sequences, also C1 ones) and no
    direction overrides, at most `most` characters."""
    return "".join(c for c in str(v) if c.isprintable() and not 0x80 <= ord(c) <= 0x9F and c not in _BIDI)[
        :most
    ]


def _workspace_root(root: Path) -> Path:
    if not (root / ".orch").is_dir():
        from orch import nextstep

        raise Refused(nextstep.NOT_SET_UP)
    return root


def start(
    root: Path,
    only: set[str] | None = None,
    envs: dict[str, dict[str, str]] | None = None,
    retire: bool = True,
) -> list[dict]:
    """envs: per add-on the (validated) recorded launch environment to start it with (a restart).
    retire=False: an additive start (orch Companion) never stops anything, not even a retired add-on's
    process."""
    with locked():
        startguard.step("getting ready")  # waiting for another start or stop had its own limit
        return _start(root, only, envs or {}, retire)


def _own_files(base: Path):
    """The add-on's own files under its folder, as (relative path, full path): compiled caches and hidden
    folders are not its files."""
    for folder, subs, files in os.walk(base):
        subs[:] = sorted(d for d in subs if d != "__pycache__" and not d.startswith("."))
        for f in sorted(files):
            if not f.endswith((".pyc", ".pyo")):
                full = os.path.join(folder, f)
                yield os.path.relpath(full, base), full


def _files_digest(m: dict) -> str | None:
    """One hash of the add-on's file names and contents, recorded when its service starts (ORCH-3744). None
    when the folder can not be read."""
    import hashlib

    base = m.get("dir")
    if not isinstance(base, Path):
        return None
    h = hashlib.sha256()
    try:
        for rel, full in _own_files(base):
            h.update(rel.replace(os.sep, "/").encode("utf-8", "surrogateescape") + b"\0")
            try:
                with open(full, "rb") as fh:
                    h.update(hashlib.file_digest(fh, "sha256").digest())
            except OSError:  # one file that can not be read (gone, a broken link) still counts by its name
                h.update(b"unreadable")
    except OSError:
        return None
    return h.hexdigest()


def _older_files(m: dict, pid: int, files: str | None = None) -> bool:
    """True when a file of the add-on changed after its running process started (a hand-made fix, a dev copy):
    `orch start` leaves a running add-on as it is, so it still runs the old code (#1391). Compiled caches are
    not its files. `files`: the hash of its files recorded when it started; when it is still the same, newer
    file times only mean the same code was installed again (each `orch addon add` reinstalls every add-on,
    and one whose code did not change is not restarted: ORCH-2744, ORCH-3744)."""
    base, started = m.get("dir"), procs.pid_started(pid)
    if not isinstance(base, Path) or not started:
        return False
    try:
        limit = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return False
    limit += procs.APPROX_SECONDS
    newer = False
    for _rel, full in _own_files(base):
        try:
            if os.stat(full).st_mtime > limit:
                newer = True
                break
        except OSError:
            continue
    if not newer:
        return False
    return not (isinstance(files, str) and files == _files_digest(m))


def _stop_low(root: Path, only: set[str] | None) -> None:
    """ORCH-3615: an add-on of this workspace still running in macOS's background band (priority 4, started
    by an orch before ORCH-3569) is stopped here, so the start right after brings it back at normal priority.
    Not when this command came from one of the running services (the dashboard answering a click: stopping it
    would end the request). The caller holds the lock."""
    from orch import normalprio

    if addons._called_by_a_service():
        return
    mods = None  # normalprio.low is False on every system without the band
    for e in running():
        if e["workspace"] != str(root) or (only is not None and e["addon"] not in only):
            continue
        if not pid_alive(e.get("pid")) or not normalprio.low(e["pid"]):
            continue
        mods = _services(root) if mods is None else mods
        if e["addon"] in mods:
            startguard.step(f"restarting {e['addon']}")
            with contextlib.suppress(Exception):  # it keeps running as it is; the start below reports it
                _call(root, e["addon"], mods[e["addon"]], "stop", restart=True)


def _entry(
    root: Path, row: dict, old: dict | None, files: str | None, launch: dict[str, str] | None = None
) -> dict:
    """The record of a running service. `old`: its record when it is still the same process. `launch`: the
    recorded launch environment it was started with (a restart)."""
    if old and old.get("env") and launch is None:
        env = launchenv.clean(old["env"])  # already running: its record stays (size-limited)
    else:
        used = launchenv.apply(dict(os.environ), launch or {})
        env = launchenv.capture(launchenv.service_env(used, launchenv.own_dirs(addons.orch_bin())))
    # still the same process: its record stays (unknown for a service an older orch started)
    inst = old.get("install") if old else install_id()
    return {
        "workspace": str(root),
        "name": root.name,
        "addon": row["addon"],
        "pid": row["pid"],
        **({"url": row["url"]} if row.get("url") else {}),
        "started_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "env": env,
        **({"install": inst} if isinstance(inst, str) else {}),
        **({"files": files} if isinstance(files, str) else {}),
    }


def note_started(root: Path, name: str) -> None:
    """`orch <add-on> start` or `restart` went well: its process joins the list of running services, as after
    `orch start` (#6761: status and the health check called it "not running" while it ran, and an update never
    restarted it). The add-on's own `status` says what runs; nothing is started here. Best effort: the add-on
    runs either way, so a busy or unreadable list never fails its start."""
    root = root.resolve()
    m = _services(root).get(name)
    if m is None:
        return
    with contextlib.suppress(Refused, OSError), locked(timeout=10):
        res = _call(root, name, m, "status")
        if res.get("running") is not True or not pid_alive(res.get("pid")):
            return
        row = {"addon": name, "pid": res["pid"], "url": local_url(res.get("url"))}
        listed = running(strict=True)
        others = [e for e in listed if e["workspace"] != str(root) or e["addon"] != name]
        if any(e not in others and e["pid"] == row["pid"] for e in listed):
            return  # it ran already and is listed
        _save([*others, _entry(root, row, None, _files_digest(m))])
        if port := _url_port(row["url"]):
            _remember_ports({name: port}, root)


def _start(
    root: Path, only: set[str] | None, envs: dict[str, dict[str, str]], retire: bool = True
) -> list[dict]:
    """Start the background process of every active add-on here. One row per add-on."""
    root = _workspace_root(root).resolve()
    addons.list_readable(root, "Nothing was started.")  # else "Nothing to start" and no more (ORCH-5552)
    skills.ensure_gitignore(root)  # .orch/run/ (runtime files of the add-ons) stays out of git
    running(strict=True)  # refuses before anything stops or starts when the list can't be read (ORCH-3981)
    if retire:
        _retire(root)
        _stop_low(root, only)
    rows = []
    before = running(strict=True)
    entries = [
        e for e in before if e["workspace"] != str(root) or (only is not None and e["addon"] not in only)
    ]
    handled: set[str] = set()
    for name, m in _services(root).items():
        if only is not None and name not in only:
            continue
        startguard.step(f"starting {name}")
        res = _call(root, name, m, "start", envs.get(name))
        row = {"addon": name, "running": bool(res.get("running")) and "error" not in res}
        if res.get("off") is True and not row["running"]:
            row["idle"] = True  # the add-on is off on purpose (its own setting): not a failure
        if pid_alive(res.get("pid")):
            row["pid"] = res["pid"]
        if local_url(res.get("url")):
            row["url"] = res["url"]
        if "error" in res:
            row["error"] = _printable(res["error"])
        if res.get("warning"):
            row["warning"] = _printable(res["warning"])
        if row["running"] and (not_working := problems(root, name, row.get("pid"))):
            row["problems"] = not_working
        rows.append(row)
        old = next((e for e in before if e["workspace"] == str(root) and e["addon"] == name), None)
        if "error" in res:
            # ORCH-6837: the start failed, but the program it had may still run: its record stays
            kept = old is not None and pid_alive(old["pid"])
            if kept:
                entries.append(old)
            said = str(res["error"])  # uncut: the log hides key values first, then cuts
            diag.log(
                "services.start_failed",
                "warn",
                root=root,
                addon=name,
                kept=kept,
                why=_printable(said, len(said)),
            )
        if row["running"] and isinstance(row.get("pid"), int):
            same = bool(old and old.get("pid") == row["pid"])
            files = old.get("files") if same and old else _files_digest(m)  # recorded when it started
            if same and _older_files(m, row["pid"], files):
                late = f"{name} runs older files than are installed; {addons.RESTART_BY_HAND} {root}"
                row["warning"] = f"{row['warning']} {late}" if row.get("warning") else late
            entries.append(_entry(root, row, old if same else None, files, envs.get(name)))
            handled.add(name)
            # at once, with the not yet handled ones as they were: a start that gives up later
            # (startguard) leaves what already runs on the list
            rest = [
                e
                for e in before
                if e["workspace"] == str(root) and e["addon"] not in handled and e not in entries
            ]
            _save(entries + rest)
    _save(entries)
    _remember_ports(
        {r["addon"]: p for r in rows if r.get("running") and (p := _url_port(r.get("url")))}, root
    )
    workspace_rows(root)  # notes when each was last seen running
    return rows


def stop(root: Path, only: set[str] | None = None, restart: bool = False) -> list[dict]:
    with locked():
        startguard.step("stopping")
        return _stop(root, only, restart)


def _stop(root: Path, only: set[str] | None = None, restart: bool = False) -> list[dict]:
    """Stop every background process of this workspace. An add-on that is no longer on here is not run:
    its process sees that and ends by itself. `restart`: they are started again right after (see _call)."""
    root = root.resolve()
    # which processes belong to an add-on that is on is not known: none would be stopped, and all of them
    # would leave the list of running ones (ORCH-5552)
    addons.list_readable(root, "Nothing was stopped.")
    workspace_rows(root)  # notes that they were running now
    orphans: list[str] = []
    _retire(root, orphans)
    rows = [{"addon": n, "stopped": True} for n in orphans if only is None or n in only]
    failed: set[str] = set()
    for name, m in _services(root).items():
        if only is not None and name not in only:
            continue
        startguard.step(f"stopping {name}")
        res = _call(root, name, m, "stop", restart=restart)
        row = {"addon": name, "stopped": bool(res.get("stopped"))}
        if "error" in res:
            row["error"] = _printable(res["error"])
            if not row["stopped"]:
                failed.add(
                    name
                )  # it may still run: its record stays for status and the next stop (ORCH-3361)
        if res.get("warning"):
            row["warning"] = _printable(res["warning"])
        rows.append(row)
    if only is None:  # the process that answered their commands (ORCH-4725); a start brings a fresh one
        from orch import resident

        with contextlib.suppress(Exception):  # it ends by itself once its callers are gone
            resident.stop(root)
    try:
        listed = running(strict=True)
    except Refused:  # unreadable right now: never saved over; the stopped ones' dead pids drop later
        return rows
    with contextlib.suppress(OSError):  # a full disk: they are stopped, their dead pids drop later
        _save(
            [
                e
                for e in listed
                if e["workspace"] != str(root)
                or (only is not None and e["addon"] not in only)
                or e["addon"] in failed
            ]
        )
    return rows


def status() -> list[dict]:
    """[{workspace, name, addons: [{addon, pid, url?}]}], one entry per workspace with something running."""
    out: dict[str, dict] = {}
    for e in running():
        w = out.setdefault(
            e["workspace"], {"workspace": e["workspace"], "name": e.get("name") or "", "addons": []}
        )
        w["addons"].append({k: e[k] for k in ("addon", "pid", "url") if k in e})
    return sorted(out.values(), key=lambda w: (w["name"].lower(), w["workspace"]))


def find(target: str) -> Path:
    """A workspace by folder path or by name (from what is running)."""
    p = Path(target).expanduser()
    if (p / ".orch").is_dir():
        return p.resolve()
    hits = sorted({w["workspace"] for w in status() if w["name"] == target or w["workspace"] == target})
    if len(hits) == 1:
        return Path(hits[0])
    if hits:
        raise Refused(
            f"More than one running workspace is called {target}. Give the folder: " + ", ".join(hits)
        )
    raise Refused(f"No running workspace is called {target}. See what runs: orch status")


# ---------------------------------------------------------------- per-workspace rows


def _seen_path(root: Path) -> Path:
    return root / ".orch" / "run" / "last-seen.json"


def _seen(root: Path) -> dict[str, str]:
    try:
        data = json.loads(_seen_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (
        {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
        if isinstance(data, dict)
        else {}
    )


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _idle(root: Path, name: str) -> bool:
    """The add-on says it is off on purpose (its own setting): `.orch/run/<name>/idle` is a file. Only a hint
    that silences a "not running" warning; it never starts, stops or trusts anything."""
    try:
        return (root / ".orch" / "run" / name / "idle").is_file()
    except OSError:
        return False


def problems(root: Path, name: str, pid: object) -> list[dict]:
    """What a running add-on says does not work since its start, [{"fact", "next"}] in plain words (ORCH-4446:
    a port it could not open): `.orch/run/<name>/problems.json` = {"pid", "problems"}. It counts only for the
    process that runs now. Text for the person, nothing is started or stopped because of it."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", name) or not isinstance(pid, int):
        return []
    try:
        d = json.loads((root / ".orch" / "run" / name / "problems.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(d, dict) or d.get("pid") != pid or not isinstance(d.get("problems"), list):
        return []
    return [
        {"fact": _printable(p["fact"], 400), "next": _printable(p.get("next") or "", 300)}
        | ({"address": p["address"]} if isinstance(p.get("address"), str) else {})
        for p in d["problems"][:5]
        if isinstance(p, dict) and isinstance(p.get("fact"), str)
    ]


def network_problems(root: Path, name: str, pid: object) -> list[str]:
    """The lines of `problems` that are about the address for other computers, for whoever is about to send a
    person there (ORCH-5419). [] when that is off. An older all-addresses setting also opens 127.0.0.1: the
    network address is open without it, so its failure does not count."""
    from orch import config

    try:
        table = config.read(root).get(name)
    except Refused:
        return []
    if not isinstance(table, dict) or not table.get("listen"):
        return []
    local = str(table["listen"]).startswith("127.")  # behind a gateway: 127.0.0.1 is the address
    found = [p for p in problems(root, name, pid) if local or p.get("address") != "127.0.0.1"]
    return problem_lines({"problems": found})


def problem_lines(row: dict) -> list[str]:
    return [f"{p['fact']} {p['next']}".strip() for p in row.get("problems") or []]


HEARTBEAT_MAX_S = 120  # an add-on loop that touched its heartbeat file this recently is alive
_HEARTBEAT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


def _drop_heartbeat(root: Path, name: str) -> None:
    """ORCH-5109: a listed process is gone, so the heartbeat it left behind counts no more (it read as running
    for two more minutes). A loop started by hand beside it touches the file again with its next round."""
    if _HEARTBEAT_NAME.fullmatch(name):
        with contextlib.suppress(OSError):
            root.joinpath(".orch", "run", name, "alive").unlink()


def _heartbeat(root: Path, name: str) -> bool:
    """ORCH-3906: a background loop started another way than `orch start` (by hand) is not in the list of
    running services. An add-on loop may touch `.orch/run/<add-on>/alive` while it works: younger than
    HEARTBEAT_MAX_S means alive. A few seconds "in the
    future" count as now (Windows: a file's time can be a little ahead of time.time())."""
    if not _HEARTBEAT_NAME.fullmatch(name):
        return False
    try:
        age = time.time() - root.joinpath(".orch", "run", name, "alive").stat().st_mtime
    except OSError:
        return False
    return -5 <= age <= HEARTBEAT_MAX_S


def up(root: Path, names: list[str]) -> set[str]:
    """Those of these background add-ons of this workspace that run now, as workspace_rows counts (listed, or
    a fresh heartbeat). Cheap: no add-on is asked and nothing is noted. For a caller with an older answer."""
    root = root.resolve()
    mine = {e["addon"] for e in running() if e["workspace"] == str(root)}
    return {n for n in names if n in mine or _heartbeat(root, n)}


def workspace_rows(root: Path) -> list[dict]:
    """One row per active background add-on here: {addon, name, running, since, last_seen, pid?, url?}.
    `last_seen` is the last time it was seen running (kept in .orch/run/last-seen.json)."""
    root = root.resolve()
    svc = _services(root)
    if not svc:
        return []
    mine = {e["addon"]: e for e in running() if e["workspace"] == str(root)}
    seen = _seen(root)
    rows, changed = [], False
    for name in svc:
        e = mine.get(name)
        alive = e is not None or _heartbeat(root, name)
        if alive:
            seen[name] = _now()
            changed = True
        row = {
            "addon": name,
            "name": name,
            "running": alive,
            "since": e.get("started_at") if e else None,
            "last_seen": seen.get(name),
        }
        if e is not None:
            row.update({k: e[k] for k in ("pid", "url") if k in e})
        elif _idle(root, name):
            row["idle"] = True  # not running because the person turned it off: nothing to warn about
        rows.append(row)
    if changed:
        p = _seen_path(root)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            procs.write_text_atomic(p, json.dumps(seen))
        except OSError:
            pass
    return rows


def ago(iso: str | None) -> str:
    """'3 h ago' style, for a time like 2026-11-05T09:00:00Z."""
    if not iso:
        return "never seen"
    try:
        secs = (
            datetime.now(UTC) - datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        ).total_seconds()
    except ValueError:
        return "a while ago"
    secs = max(0, int(secs))
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{round(secs / 60)} min ago"
    if secs < 129600:
        return f"{round(secs / 3600)} h ago"
    return f"{round(secs / 86400)} d ago"

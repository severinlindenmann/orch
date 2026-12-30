"""Linux servers: each helper process in its own Kiri container (ORCH-4385, step 8 of the plan ORCH-4110).
The workspace chooses it (`sandbox.engine kiri`, a person only). Never Docker: the program is `kiri` and the
engine is Kiri's own socket. Never a laptop: whoever reaches the engine has as much as root.

The container is built like a publish app: no capabilities, no new privileges, a read-only root and a network
of its own with no way anywhere (`--network none`). What the helper sees is the plan of the bubblewrap engine
(sandbox_linux._plan), mounted one by one; its only way out is the same socket to orch's proxy. The image is
an empty one that holds nothing but the links the folders need, made here and never downloaded.

`wrap` turns the helper's command into this file, run outside as a program (_host). It starts the container
and keeps one connection into it: over it go the helper's environment and keys (never on a command line or a
disk), and once it ends, with a stop or with a kill, everything in the container ends too. _host itself ends
with the process that waits for it."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

NAME = "kiri"  # the program; box.state is sandbox_linux's
SOCKET = "/run/kiri/docker.sock"
SYSTEM_BINS = "/usr/bin:/bin:/usr/local/bin:/run/current-system/sw/bin"
WRAPPER = "orch.helper.wrapper"
NEVER_TYPED = "ctrl-^,ctrl-_,ctrl-^,ctrl-_"  # else Ctrl-P, Ctrl-Q would leave a live session, and so end it
HOST = "/run/orch/host.sock"  # the connection to this file outside, as the container sees it
LAPTOPS = ("8", "9", "10", "11", "14", "30", "31", "32")  # DMI chassis types of portable computers
SYS = Path("/sys")


# ------------------------------------------------------------------ can this computer do it?


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _laptop() -> bool:
    if _read(SYS / "class/dmi/id/chassis_type") in LAPTOPS:
        return True
    if "microsoft" in _read(Path("/proc/sys/kernel/osrelease")).lower():
        return True  # Linux inside Windows: somebody's own computer
    supplies = SYS / "class/power_supply"
    return any(  # "Device": the battery of a mouse or keyboard, not the computer's
        _read(d / "type") == "Battery" and _read(d / "scope") != "Device"
        for d in (supplies.iterdir() if supplies.is_dir() else ())
    )


def not_a_server() -> str:
    """Why Kiri containers are not for this computer; empty on a Linux server."""
    if not sys.platform.startswith("linux"):
        return "Kiri containers are only for Linux servers, and this computer does not run Linux."
    if _laptop():
        return (
            "Kiri containers are only for Linux servers, and this is a laptop or desktop Linux inside "
            "Windows: whoever reaches the container engine has as much as root."
        )
    return ""


def _client(home: Path | str) -> dict:
    """The environment of the kiri program: nothing of the helper's, and only Kiri's own engine."""
    return {"PATH": SYSTEM_BINS, "HOME": str(home), "DOCKER_HOST": f"unix://{SOCKET}"}


def _kiri(exe: str, *args: str, home: str = "/", data: bytes | None = None) -> subprocess.CompletedProcess:
    said = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run([exe, *args], env=_client(home), capture_output=True, timeout=30, **said)


def program() -> str:
    """kiri's path once its engine answers here; OSError with the next step when not."""
    first = "No helper started: this workspace runs helpers in Kiri containers, but "
    back = " Or a person chooses again: orch config set sandbox.engine system"
    if no := not_a_server():
        raise OSError(f"No helper started: {no}{back.replace(' Or a', ' A')}")
    exe = shutil.which(NAME, path=SYSTEM_BINS)  # never from the helper's PATH, never docker
    if exe is None or not os.path.exists(SOCKET):
        raise OSError(f"{first}Kiri is not installed here. Someone with admin rights installs it.{back}")
    try:
        ok = _kiri(exe, "version", "--format", "{{.Server.Version}}").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    if not ok:
        raise OSError(
            f"{first}Kiri does not answer this account. Someone with admin rights adds it to the group kiri "
            f"(sudo usermod -aG kiri {os.environ.get('USER') or '<account>'}), then you sign in again.{back}"
        )
    return exe


# ------------------------------------------------------------------ the container


def _image_tar(links: dict[str, str]) -> bytes:
    """An image that holds nothing but these links and the folders they lie in; the same bytes every time."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as t:
        made = set()

        def add(path: str, to: str | None = None) -> None:
            info = tarfile.TarInfo(path.lstrip("/"))
            info.type, info.mode = (tarfile.SYMTYPE, 0o777) if to else (tarfile.DIRTYPE, 0o755)
            info.linkname = to or ""
            t.addfile(info)

        for p, to in sorted(links.items()):
            for d in reversed(Path(p).parents[:-1]):
                if str(d) not in made:
                    made.add(str(d))
                    add(str(d))
            add(p, to)
    return out.getvalue()


def _archive(layer: bytes, name: str) -> bytes:
    """The image as `kiri load` takes it (Kiri's `import` does not make one from a file tree)."""
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    rootfs = {"type": "layers", "diff_ids": [f"sha256:{hashlib.sha256(layer).hexdigest()}"]}
    config = json.dumps({"architecture": arch, "os": "linux", "config": {}, "rootfs": rootfs}).encode()
    named = f"{hashlib.sha256(config).hexdigest()}.json"
    listed = json.dumps([{"Config": named, "RepoTags": [name], "Layers": ["layer.tar"]}]).encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for file, data in (("layer.tar", layer), (named, config), ("manifest.json", listed)):
            info = tarfile.TarInfo(file)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return out.getvalue()


def _image(exe: str, links: dict[str, str], home: str) -> str:
    """The image for these links, made once. Nothing is downloaded."""
    layer = _image_tar(links)
    name = f"orch-helper:{hashlib.sha256(layer).hexdigest()[:16]}"
    if _kiri(exe, "image", "inspect", name, home=home).returncode:
        r = _kiri(exe, "load", "-q", home=home, data=_archive(layer, name))
        if r.returncode:
            said = " ".join(r.stderr.decode(errors="replace").split())[:160]
            raise OSError(f"No helper started: Kiri could not make the helper's image ({said}).")
    return name


def _lay(mounts: dict[str, tuple[str, bool]], links: dict[str, str]) -> dict[str, str]:
    """The engine makes missing mount points as root, which orch could not remove again: every one that lies
    in a private folder of this sandbox is made here first, and so is every link there. Returns the links that
    lie in no mounted folder: the image holds those."""

    def private(p: str) -> Path | None:
        """Where p really lies when a folder above it is one of the sandbox's own, else None."""
        for d in map(str, Path(p).parents):
            if d in mounts:
                source = mounts[d][0]
                return None if source == d else Path(source, os.path.relpath(p, d))
        return None

    for place, (source, _) in sorted(mounts.items(), key=lambda x: x[0].count("/")):
        at = private(place)
        if at is None:
            continue
        if os.path.isdir(source):
            at.mkdir(parents=True, exist_ok=True)
        else:
            at.parent.mkdir(parents=True, exist_ok=True)
            if not os.path.lexists(at):
                at.touch()
    image = {}
    for p, to in links.items():
        if not any(str(d) in mounts for d in Path(p).parents):
            image[p] = to
        elif (at := private(p)) is not None and not os.path.lexists(at):
            at.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(to, at)
    return image


def _mount(source: str, place: str, read_only: bool) -> str:
    """One --mount value; written as the line of a table, so a comma in a path stays part of the path."""
    fields = ["type=bind", f"source={source}", f"target={place}"] + (["readonly"] if read_only else [])
    out = io.StringIO()
    csv.writer(out, lineterminator="").writerow(fields)
    return out.getvalue()


def _mounts(plan) -> tuple[dict[str, tuple[str, bool]], dict[str, str]]:
    """(place -> (source, read only), link -> where it leads) from the plan of a sandbox."""
    from orch import sandbox_linux

    mounts = {"/tmp": (str(plan.tmp / "tmp"), False)}
    links = {"/var/tmp": "/tmp"}
    for p in sandbox_linux.SYSTEM:
        if os.path.islink(p):
            links[p] = os.readlink(p)
        elif os.path.isdir(p):
            mounts[p] = (p, True)
    args = plan.view.args()
    for kind, source, place in zip(args[::3], args[1::3], args[2::3], strict=True):
        mounts[place] = (source, kind == "--ro-bind")
    args = plan.view.link_args()
    for to, p in zip(args[1::3], args[2::3], strict=True):
        links[p] = to
    mounts[sandbox_linux.DOOR] = (str(plan.door), True)
    return mounts, links


def _mounted() -> list[str]:
    """Every place something is mounted on this computer."""
    text = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="surrogateescape")
    places = [line.split(" ")[4] for line in text.splitlines()]
    return [re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), p) for p in places]


def _below(mounts: dict[str, tuple[str, bool]], mounted: list[str]) -> dict[str, tuple[str, bool]]:
    """Disks mounted somewhere below a read-only folder, each read only by itself: Kiri makes only the top
    of a mount read only, and takes the option for all of it without a word. One that lies in a part of the
    folder the sandbox shows differently stays unseen."""
    out = {}
    for place, (source, read_only) in mounts.items():
        for m in mounted if read_only else ():
            if m == source or not Path(m).is_relative_to(source):
                continue
            inside = os.path.join(place, os.path.relpath(m, source))
            near = next((str(d) for d in (Path(inside), *Path(inside).parents) if str(d) in mounts), None)
            if near == place:
                out[inside] = (m, True)
    return out


def _wrapper() -> dict:
    """This process, which waits for the container: known again by its start time and its process space."""
    from orch import procs

    me = os.getpid()
    return {"pid": me, "started": procs.pid_started(me), "space": procs.own_space()}


def _clear(exe: str) -> None:
    """Containers of helpers whose wrapper is gone. They end with it by themselves (_host); this is for one
    that did not, before anything here takes its folders for free."""
    from orch import procs, runs

    show = '{{.Names}} {{.Label "' + WRAPPER + '"}}'
    r = _kiri(exe, "ps", "-a", "--filter", f"label={WRAPPER}", "--format", show)
    for line in r.stdout.decode(errors="replace").splitlines():
        name, _, said = line.partition(" ")
        try:
            by = json.loads(said)
            other = by["space"] != procs.own_space()  # its numbers mean nothing here
            alive = other or runs._running(by["pid"], by["started"])
        except (ValueError, KeyError, TypeError):
            continue
        if name.startswith("orch-helper-") and not alive:
            _kiri(exe, "rm", "-f", name)


def _container(box, exe: str, plan, argv: list[str], handed: list[str]) -> tuple[list[str], dict]:
    from orch import sandbox_linux

    mounts, links = _mounts(plan)
    (plan.tmp / "h").mkdir(mode=0o700)
    listen = plan.tmp / "h" / "s"
    listen.touch()  # something to mount until _host listens on it
    mounts[HOST] = (str(listen), True)
    mounts.update(_below(mounts, _mounted()))
    image = _image(exe, _lay(mounts, links), str(plan.tmp))
    name = f"orch-helper-{box.run}-{plan.tmp.name.rpartition('-')[2]}"
    run = [
        exe, "run", "--rm", "-i", "--name", name, "--pull", "never",
        "--label", f"orch.helper.run={box.run}", "--label", f"{WRAPPER}={json.dumps(_wrapper())}",
        # what the helper prints can hold its key: no second copy in the engine's log, none in a memory dump
        "--log-driver", "none", "--ulimit", "core=0:0", "--detach-keys", NEVER_TYPED,
        "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{os.getuid()}:{os.getgid()}", "--hostname", "orch-helper",
        "--workdir", str(plan.work),
    ]  # fmt: skip
    for place, (source, read_only) in sorted(mounts.items(), key=lambda x: (x[0].count("/"), x[0])):
        run += ["--mount", _mount(source, place, read_only)]
    tail = [image, *sandbox_linux.inside_argv({**plan.ways, "host": HOST}, argv)]
    spec = {"wrapper": os.getpid(), "run": run, "tail": tail, "name": name}
    spec.update(listen=str(listen), handed=handed)
    said = plan.tmp / "host.json"
    said.write_text(json.dumps(spec), encoding="utf-8")
    said.chmod(0o600)
    box.state[sandbox_linux.NAME]["container"] = (exe, name, str(plan.tmp))
    return [sys.executable, "-I", "-S", str(Path(__file__).resolve()), str(said)], plan.env


# ------------------------------------------------------------------ the engine (contract: sandboxrun)


def wrap(box, argv: list[str], env: dict) -> tuple[list[str], dict]:
    from orch import keystart, sandbox_linux

    exe = program()
    _clear(exe)
    key = (keystart.spec(box.agent, box.root) or {}).get("fd_env")
    handed = [key] if key and str(env.get(key, "")).isdecimal() else []
    return sandbox_linux.wrapped(
        box, argv, env, lambda plan: _container(box, exe, plan, argv, handed), first=1
    )


def end(box) -> None:
    from orch import sandbox_linux

    made = box.state.get(sandbox_linux.NAME, {}).get("container")
    if made:  # --rm already took it, unless the engine could not
        exe, name, _ = made
        try:
            _kiri(exe, "rm", "-f", name)
        except (OSError, subprocess.TimeoutExpired):
            pass  # nothing lives in it: it ended with the connection (_host)
    sandbox_linux.end(box)


# ------------------------------------------------------------------ outside (this file as a program, no orch)


def _end_with(wrapper: int) -> None:
    """This process ends when the wrapper does, also when that is killed (bubblewrap: --die-with-parent)."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, ctypes.c_ulong(signal.SIGKILL), 0, 0, 0):
        raise OSError(ctypes.get_errno(), "the helper could not be tied to orch")
    if os.getppid() != wrapper:  # gone before that
        raise SystemExit(137)


def _host(spec: dict) -> int:
    _end_with(spec["wrapper"])
    env = dict(os.environ)
    handed = {}
    for name in spec["handed"]:  # orch writes the value once this process runs, then closes its end
        with open(int(env.pop(name)), "rb") as f:
            handed[name] = f.read().decode("utf-8")
    exe, container = spec["run"][0], spec["name"]
    client = _client(Path(spec["listen"]).parent)
    if os.environ.get("TERM"):
        client["TERM"] = os.environ["TERM"]

    def stop(*_):
        subprocess.Popen(
            [exe, "stop", "-t", "2", container],
            env=client, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    if signal.getsignal(signal.SIGINT) != signal.SIG_IGN:
        signal.signal(signal.SIGINT, lambda *_: None)  # the kiri program passes it on
    # the socket takes the place of the empty file that was there to be mounted: the engine mounts it next
    os.unlink(spec["listen"])
    door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    door.bind(spec["listen"])
    door.listen(1)
    held = []

    def serve() -> None:
        try:
            c, _ = door.accept()
            door.close()  # one connection only: nobody else gets these
            held.append(c)  # open for as long as this process lives
            c.sendall(json.dumps({"env": env, "handed": handed}).encode() + b"\n")
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    terminal = ["-t"] if os.isatty(0) and os.isatty(1) else []
    try:
        code = subprocess.Popen([*spec["run"], *terminal, *spec["tail"]], env=client).wait()
    except OSError as e:
        print(f"The helper could not be started: {exe}: {e.strerror}", file=sys.stderr)
        return 127
    finally:
        for c in held:
            c.close()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    raise SystemExit(_host(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))))

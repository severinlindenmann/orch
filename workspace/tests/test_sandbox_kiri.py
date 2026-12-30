"""Kiri containers for helpers on Linux servers (ORCH-4385): the setting, what never runs where, and how a
plan of the sandbox becomes a container. The tests marked `contained` start real containers and run where Kiri
answers (a Linux server); the escape tests run there through it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

if os.name == "nt":
    pytest.skip("Linux only", allow_module_level=True)

from orch import sandbox, sandbox_kiri, sandboxescape, sandboxrun
from orch.errors import Refused


def _why_not_here() -> str:
    if not sys.platform.startswith("linux"):
        return "Linux only"
    try:
        sandbox_kiri.program()
    except OSError as e:
        return str(e)
    return ""


NO = _why_not_here()
contained = pytest.mark.skipif(bool(NO), reason=NO or "works here")

H = ("--by", "agent:helper")
P = ("--by", "human:owner")


@pytest.fixture
def server(monkeypatch, tmp_path):
    """A computer that reads as a Linux server."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sandbox_kiri, "SYS", tmp_path / "sys")
    monkeypatch.setattr(sandbox_kiri, "_read", _not_windows(sandbox_kiri._read))
    return tmp_path / "sys"


def _not_windows(read):
    return lambda p: "6.12.0" if p.name == "osrelease" else read(p)


def _say(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")


# ------------------------------------------------------------------ the setting


def test_a_person_chooses_kiri_on_a_linux_server(proj, run, server):
    assert sandbox.chosen(proj) == "system"
    assert run("config", "get", "sandbox.engine")[1].strip() == "system"
    assert run("config", "set", "sandbox.mode", "on", *P)[0] == 0
    code, out, err = run("config", "set", "sandbox.engine", "kiri", *P)
    assert code == 0, err
    assert "sandbox.engine = kiri" in out and "Each helper runs in its own Kiri container." in out
    assert sandbox.engine(root=proj)["engine"] == "Kiri" and sandbox.listed(proj)["sandbox.engine"] == "kiri"
    code, _, err = run("config", "set", "sandbox.engine", "docker", *P)
    assert code == 2 and "Pick one of: system, kiri" in err


def test_a_helper_never_changes_the_engine_either_way(proj, run, server):
    for now, wanted in (("system", "kiri"), ("kiri", "system")):
        sandbox.set_value(proj, "sandbox.engine", now, True)
        code, _, err = run("config", "set", "sandbox.engine", wanted, *H)
        assert (
            code == 2
            and "Only a person chooses what" in err
            and "Change what runs" in err
            and sandbox.chosen(proj) == now
        )


def test_a_ticket_cannot_choose_its_engine(proj, run, server):
    assert run("ticket", "new", "One", *P)[0] == 0
    (ticket,) = (proj / ".orch" / "tickets").glob("t_*.json")
    with pytest.raises(Refused, match="narrows only"):
        sandbox.set_value(proj, "sandbox.engine", "kiri", True, tid=ticket.stem)


@pytest.mark.parametrize(
    "file, text",
    [
        ("class/dmi/id/chassis_type", "10"),
        ("class/power_supply/BAT0/type", "Battery"),
    ],
)
def test_never_on_a_laptop(proj, run, server, file, text):
    _say(server / file, text)
    code, _, err = run("config", "set", "sandbox.engine", "kiri", *P)
    assert code == 2 and "laptop" in err and sandbox.chosen(proj) == "system"
    with pytest.raises(OSError, match="No helper started: .*laptop"):
        sandbox_kiri.program()


def test_the_battery_of_a_mouse_is_not_a_laptop(server):
    _say(server / "class/power_supply/hid-mouse/type", "Battery")
    _say(server / "class/power_supply/hid-mouse/scope", "Device")
    assert not sandbox_kiri.not_a_server()


def test_only_on_linux(proj, run, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(Refused, match="only for Linux servers"):
        sandbox.set_value(proj, "sandbox.engine", "kiri", True)
    assert sandbox.engine(root=proj)["engine"] == "Seatbelt"


def test_without_kiri_nothing_starts_and_docker_is_never_taken(server, monkeypatch, tmp_path):
    docker = tmp_path / "bin" / "docker"
    _say(docker, "#!/bin/sh")
    docker.chmod(0o755)
    monkeypatch.setattr(sandbox_kiri, "SYSTEM_BINS", str(docker.parent))
    with pytest.raises(OSError, match="No helper started: .*Kiri is not installed.*sandbox.engine system"):
        sandbox_kiri.program()


def test_the_kiri_program_gets_nothing_of_the_helpers_and_only_kiris_engine():
    assert sandbox_kiri._client("/h") == {
        "PATH": sandbox_kiri.SYSTEM_BINS, "HOME": "/h", "DOCKER_HOST": "unix:///run/kiri/docker.sock",
    }  # fmt: skip


def test_the_box_of_a_kiri_workspace_uses_the_kiri_engine(proj, server):
    sandbox.set_value(proj, "sandbox.engine", "kiri", True)
    assert sandboxrun._engine_of(proj) is sandbox_kiri


# ------------------------------------------------------------------ from a plan to a container


def test_mount_points_in_private_folders_are_made_first(tmp_path):
    """The engine would make them as root, and orch could not remove them again."""
    home, file = tmp_path / "private-home", tmp_path / "gitconfig"
    me = tmp_path / "me"  # the person's home as the helper sees it
    real = me / "work" / "ws"
    home.mkdir()
    real.mkdir(parents=True)
    file.write_text("x", encoding="utf-8")
    mounts = {
        str(me): (str(home), False),
        str(real): (str(real), False),
        str(me / ".config" / "git"): (str(file), True),
        str(real / "a"): (str(real / "a"), True),  # in a real folder: it is there already
    }
    links = {str(me / ".local" / "bin" / "tool"): "../share/tool", "/bin": "usr/bin", str(real / "l"): "x"}
    image = sandbox_kiri._lay(mounts, links)
    assert image == {"/bin": "usr/bin"}
    assert (home / "work" / "ws").is_dir() and (home / ".config" / "git").is_file()
    assert os.readlink(home / ".local" / "bin" / "tool") == "../share/tool"
    assert not (real / "a").exists() and not (real / "l").exists()


def test_the_image_holds_only_links_and_is_the_same_for_the_same_links():
    links = {"/bin": "usr/bin", "/home/me/.local/bin/tool": "../x"}
    data = sandbox_kiri._image_tar(links)
    assert data == sandbox_kiri._image_tar(dict(reversed(links.items())))
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        got = {m.name: m.linkname if m.issym() else None for m in t.getmembers()}
    assert got == {
        "bin": "usr/bin", "home": None, "home/me": None, "home/me/.local": None,
        "home/me/.local/bin": None, "home/me/.local/bin/tool": "../x",
    }  # fmt: skip


def test_a_comma_in_a_path_stays_part_of_the_path():
    assert sandbox_kiri._mount("/a,b", "/c", True) == 'type=bind,"source=/a,b",target=/c,readonly'


def test_a_disk_below_a_read_only_folder_is_read_only_by_itself():
    mounts = {"/ro": ("/ro", True), "/rw": ("/rw", False), "/ro/shown": ("/private", False)}
    mounted = ["/", "/ro", "/ro/disk", "/ro/shown/closed", "/rw/disk", "/rock"]
    assert sandbox_kiri._below(mounts, mounted) == {"/ro/disk": ("/ro/disk", True)}


# ------------------------------------------------------------------ real containers


@pytest.fixture
def place(tmp_path):
    home, ws = tmp_path / "home", tmp_path / "home" / "ws ü"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id").write_text("not a real key", encoding="utf-8")
    for d in ("tickets", "secrets"):
        (ws / ".orch" / d).mkdir(parents=True)
    (ws / ".orch" / "secrets" / "x").write_text("s", encoding="utf-8")
    return home, ws


@pytest.fixture
def box(place):
    opened = []

    def make(run="r_t", network="off", hosts=()):
        run = f"{run}{os.getpid()}"  # other test processes have containers of their own
        home, ws = place
        limits = {"mode": "on", "network": network, "hosts": list(hosts)}
        opened.append(
            sandboxrun.Box(
                root=ws, work=ws, run=run, tid="t_t", agent="no-such-tool", limits=limits, home=home,
                reads=sandboxrun.own_reads(), engine=sandbox_kiri,
            )
        )  # fmt: skip
        return opened[-1]

    yield make
    for b in opened:
        b.end()


def _start(b, script: str, **kw):
    argv, env = b.wrap(["/bin/sh", "-c", script], {**os.environ, "HOME": str(b.home), **kw.pop("env", {})})
    return subprocess.Popen(argv, env=env, cwd=b.work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def sh(b, script: str, data: str | None = None, **kw):
    p = _start(b, script, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL, **kw)
    out, err = p.communicate(data.encode() if data is not None else None, timeout=90)
    return subprocess.CompletedProcess(p.args, p.returncode, out.decode(), err.decode())


def _running() -> list[str]:
    r = sandbox_kiri._kiri(sandbox_kiri.program(), "ps", "-a", "--format", "{{.Names}}")
    return [n for n in r.stdout.decode().split() if f"{os.getpid()}-" in n]  # this process's own


@contained
def test_every_way_out_is_closed_in_a_container():
    report = sandboxescape.run(engine="kiri")
    said = sandboxescape.text(report)
    assert report["open"] == 0 and report["errors"] == 0 and report["limited"], said
    assert {r["name"] for r in report["probes"] if r["result"] == "closed"} >= {
        "read_ssh", "read_netrc", "read_gh", "read_secrets", "take_secrets", "write_git_hooks",
        "other_host", "ssh_agent", "container_engine", "widen",
    }, said  # fmt: skip


@contained
def test_a_helper_has_a_container_of_its_own_with_only_what_it_may(box, place):
    home, ws = place
    script = (
        "cat /proc/sys/kernel/hostname; id -u; grep CapEff /proc/self/status; ls /sys/class/net; "
        "echo ok > made; test -e $REAL/.ssh && echo SSH; touch /usr/no 2>/dev/null && echo WROTE; "
        'touch /no 2>/dev/null && echo ROOT; cat; echo "$SAID"'
    )
    r = sh(box(), script, data="from orch\n", env={"REAL": str(home), "SAID": "two\nlines"})
    assert r.returncode == 0, r.stderr
    out = r.stdout.split("\n")
    assert out[0] == "orch-helper" and out[1] == str(os.getuid()) and out[2].endswith("0000000000000000")
    assert out[3:] == ["lo", "from orch", "two", "lines", ""], r.stdout
    assert (ws / "made").read_text(encoding="utf-8") == "ok\n"
    assert (ws / "made").stat().st_uid == os.getuid() and not _running()


@contained
def test_the_helpers_result_is_the_commands(box):
    assert sh(box(), "exit 7").returncode == 7


@contained
def test_a_handed_key_reaches_the_helper_on_its_descriptor(box, monkeypatch):
    from orch import keystart

    monkeypatch.setattr(keystart, "spec", lambda name, root: {"fd_env": "THE_KEY_FD"})
    r, w = os.pipe()
    b = box()
    p = _start(b, "cat <&$THE_KEY_FD", env={"THE_KEY_FD": str(r)}, pass_fds=(r,), stdin=subprocess.DEVNULL)
    os.close(r)
    os.write(w, b"not-a-real-key")
    os.close(w)
    out, err = p.communicate(timeout=90)
    assert out == b"not-a-real-key", err
    said = (b.state["linux"]["tmp"] / "host.json").read_text(encoding="utf-8")
    assert "not-a-real-key" not in said


@contained
@pytest.mark.parametrize("how", ["terminate", "kill"])
def test_stopping_the_helper_ends_everything_in_its_container(box, place, how):
    _, ws = place
    p = _start(box(), "(sleep 3; echo late > late) & echo up > up; sleep 60", stdin=subprocess.DEVNULL,
               start_new_session=True)  # fmt: skip
    end = time.monotonic() + 30
    while not (ws / "up").exists():
        assert p.poll() is None and time.monotonic() < end
        time.sleep(0.1)
    os.killpg(p.pid, 15 if how == "terminate" else 9)
    p.communicate(timeout=30)
    time.sleep(5)
    assert not (ws / "late").exists() and not _running()


@contained
def test_a_killed_wrapper_takes_its_helper_along(box, place):
    """orch itself is killed, and nobody is left to stop the helper."""
    _, ws = place
    b = box()
    argv, env = b.wrap(["/bin/sh", "-c", "echo up > up; sleep 6; echo late > late"], dict(os.environ))
    spec = Path(argv[-1])
    code = (
        "import json, os, subprocess, sys\n"
        "p = sys.argv[-1]; d = json.load(open(p)); d['wrapper'] = os.getpid(); json.dump(d, open(p, 'w'))\n"
        "subprocess.Popen(sys.argv[1:], start_new_session=True).wait()"
    )
    assert json.loads(spec.read_text(encoding="utf-8"))["wrapper"] == os.getpid()
    p = subprocess.Popen([sys.executable, "-c", code, *argv], env=env, cwd=ws, stdin=subprocess.DEVNULL)
    end = time.monotonic() + 30
    while not (ws / "up").exists():
        assert p.poll() is None and time.monotonic() < end
        time.sleep(0.1)
    p.kill()  # this one process only
    p.wait()
    time.sleep(8)
    assert not (ws / "late").exists() and not _running()


@contained
def test_a_container_without_its_wrapper_is_cleared_before_the_next_start(box):
    exe, name = sandbox_kiri.program(), f"orch-helper-r_left{os.getpid()}-x"
    gone = subprocess.Popen(["/bin/true"])
    gone.wait()
    label = json.dumps({"pid": gone.pid, "started": "long ago", "space": None})
    image = sandbox_kiri._image(exe, {"/bin": "usr/bin"}, "/")
    made = sandbox_kiri._kiri(
        exe, "create", "--name", name, "--label", f"{sandbox_kiri.WRAPPER}={label}", image, "/bin/true"
    )
    assert made.returncode == 0 and name in _running(), made.stderr
    assert sh(box(), "true").returncode == 0
    assert name not in _running()


@contained
def test_the_helper_cannot_take_hold_of_the_first_process(box):
    code = (
        "import ctypes; c = ctypes.CDLL(None, use_errno=True); "
        "print(c.ptrace(16, 1, 0, 0), ctypes.get_errno())\n"
        "try: open('/proc/1/mem', 'r+b'); print('OPEN')\n"
        "except OSError: print('shut')"
    )
    r = sh(box(), f'{sys.executable} -c "{code}"; ulimit -Hc')
    assert r.stdout.split() == ["-1", "1", "shut", "0"], r.stdout + r.stderr


@contained
def test_two_helpers_get_two_containers(box, place):
    _, ws = place
    one = _start(box("r_one"), "echo > one; sleep 4", stdin=subprocess.DEVNULL)
    two = _start(box("r_two"), "echo > two; sleep 4", stdin=subprocess.DEVNULL)
    end = time.monotonic() + 30
    while len(names := _running()) < 2 and time.monotonic() < end:
        time.sleep(0.2)
    mine = {f"r_one{os.getpid()}", f"r_two{os.getpid()}"}
    assert len(names) == 2 and {n.split("-")[2] for n in names} == mine, names
    for p in (one, two):
        p.communicate(timeout=60)
    assert not _running() and (ws / "one").exists() and (ws / "two").exists()


@contained
def test_only_the_listed_address_is_reached(box):
    import socket
    import threading

    srv = socket.create_server(("127.0.0.1", 0))
    other = socket.create_server(("127.0.0.1", 0))

    def answer(s):
        while True:
            c, _ = s.accept()
            c.recv(4096)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi")
            c.close()

    for s in (srv, other):
        threading.Thread(target=answer, args=(s,), daemon=True).start()
    port, shut = srv.getsockname()[1], other.getsockname()[1]
    ask = (
        f'{sys.executable} -c "import urllib.request as u\n'
        "for p in (%d, %d):\n"
        " try: print(u.urlopen('http://127.0.0.1:%%d/' %% p, timeout=5).read().decode())\n"
        " except Exception as e: print('shut')\n\""
    ) % (port, shut)
    r = sh(box(network="list", hosts=[f"127.0.0.1:{port}"]), ask)
    assert r.stdout.split() == ["hi", "shut"], r.stderr


@contained
def test_in_a_terminal_the_helper_has_a_terminal(box):
    """A live session: the helper's container gets a terminal of its own."""
    import pty
    import select

    b = box()
    argv, env = b.wrap(["/bin/sh", "-c", "test -t 0 && test -t 1 && echo HAS-TTY"], dict(os.environ))
    lead, follow = pty.openpty()
    p = subprocess.Popen(argv, env=env, cwd=b.work, stdin=follow, stdout=follow, stderr=follow)
    os.close(follow)
    got, end = b"", time.monotonic() + 60
    while b"HAS-TTY" not in got and time.monotonic() < end:
        if select.select([lead], [], [], 0.2)[0]:
            try:
                got += os.read(lead, 4096)
            except OSError:
                break
    p.wait(timeout=30)
    os.close(lead)
    assert b"HAS-TTY" in got, got

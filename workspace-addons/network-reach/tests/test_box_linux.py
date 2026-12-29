"""The real sandbox on Linux: what is open, what is closed, and the limits (contracts/reach.md §5)."""

import http.server
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from orch.errors import Refused
from reachkit import Workspace, ask, log, ready

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the sandbox is for Linux")


@pytest.fixture(scope="session")
def system(tmp_path_factory):
    from orch_reach import box_linux, programs

    d = tmp_path_factory.mktemp("s") / "system"
    programs.build(d, [])
    if why := box_linux.why_not(d):
        if os.environ.get("ORCH_REACH_MUST"):
            pytest.fail(why)
        pytest.skip(why)
    return d


@pytest.fixture
def go(system):
    from orch_reach import box_linux

    n = iter(range(1000))

    def run(command, addresses=(), **how):
        name = f"orch-reach-test-{os.getpid()}-{next(n)}"
        return box_linux.run(system, command, list(addresses), name=name, **how)

    return run


@pytest.fixture
def page():
    """A web page of the stand-in customer network."""

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"stock: 42\n")

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_port
    s.shutdown()
    s.server_close()


def test_a_listed_address_answers_an_unlisted_one_does_not_and_both_are_logged(tmp_path, system, page):
    """Done when of ORCH-5233, from the workspace's message to the log file."""
    from orch_reach import box_linux

    here = f"localhost:{page}"
    c, ws, pub = ready(tmp_path / "r", box_linux, addresses=[here], system=system)
    command = f"curl -sS http://{here}/; curl -sS -m 5 http://10.9.8.7:81/; curl -sS -m 5 http://mail.intern/"
    r, (body, out, err, _) = ask(c, ws, pub, ws.request(pub["seal"], ws.body(command, [here])))
    assert r["status"] == "done" and out == b"stock: 42\n" and b"mail.intern" in err
    assert body["reached"] == [
        {"address": here, "allowed": True},
        {"address": "10.9.8.7:81", "allowed": False},
    ]
    assert f"reached: {here}" in log(c)[-1] and "blocked: 10.9.8.7:81, mail.intern (name)" in log(c)[-1]
    r, _ = ask(c, ws, pub, ws.request(pub["seal"], ws.body("curl http://10.9.8.7:81", ["10.9.8.7:81"])))
    assert r["reason"] == "not_listed" and "refused: not_listed" in log(c)[-1] and "10.9.8.7:81" in log(c)[-1]


def test_a_name_and_a_number_lead_out_and_only_on_their_port(go, page, monkeypatch):
    from orch_reach import door

    real = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", page))]
    monkeypatch.setattr(door, "_look_up", lambda host, port: real)
    monkeypatch.setattr(door, "_own", lambda ip: False)
    named = ["db.intern:80", "10.1.2.3:81", "[fd00::7]:82"]
    o = go(
        "curl -sS http://db.intern/; curl -sS http://10.1.2.3:81/; curl -sS 'http://[fd00::7]:82/'; "
        "curl -sS -m 3 http://db.intern:81/",
        named,
    )
    assert o.out == b"stock: 42\n" * 3, o
    got = {r["address"]: r["allowed"] for r in o.reached}
    assert got == {**dict.fromkeys(named, True), "db.intern:81": False}


def test_nothing_of_the_computer_is_inside(go, tmp_path):
    secret = tmp_path / "private.txt"
    secret.write_text("private")
    o = go(
        f"cat {secret}; ls -A /home /root /var /opt /usr/share {Path.home()}; ls /etc /proc | cat; id -u; "
        "grep Cap /proc/self/status"
    )
    assert b"private\n" not in o.out and o.err.count(b"No such file") >= 6
    text = o.out.decode()
    assert "1000" in text and "hosts" in text and "shadow" not in text
    caps = [line.split()[1] for line in text.splitlines() if line.startswith("Cap")]
    assert len(caps) == 5 and set(caps) == {"0" * 16}
    pids = [x for x in text.split() if x.isdigit() and x != "1000" and x not in caps]
    assert len(pids) < 8  # its own processes only


def test_its_programs_cannot_be_changed(go):
    o = go(
        "echo x > /usr/bin/cat; echo x > /etc/hosts; touch /new; rm /usr/bin/ls; ls /usr/bin/ls; mkdir /dev/shm/a && echo own"
    )
    assert o.err.count(b"ead-only") == 4 and b"/usr/bin/ls" in o.out


def test_the_limits_hold(go):
    o = go("head -c 400000000 /dev/zero > big; wc -c < big")
    assert int(o.out) == 256 * 1024**2
    o = go("i=0; while [ $i -lt 300 ]; do sleep 5 & i=$((i+1)); done; echo all", timeout_s=20)
    assert b"all" not in o.out and b"ork" in o.err  # cannot fork
    o = go("x=$(head -c 1500000000 /dev/zero | tr '\\0' x); echo lived", timeout_s=40)
    assert b"lived" not in o.out and o.exit != 0
    o = go("head -c 3000000 /dev/zero")
    assert len(o.out) == 1024**2 and o.cut


def test_a_time_limit_and_a_stop_end_everything_at_once(go):
    mark = f"9{os.getpid()}"
    for how, why in (({"timeout_s": 1}, "timeout"), ({"stop": _after(0.5)}, "off")):
        began = time.monotonic()
        o = go(f"echo begun; sleep {mark} & sleep {mark}", **how)
        assert (o.why, o.exit, o.out) == (why, None, b"begun\n") and time.monotonic() - began < 6
        left = subprocess.run(
            ["pgrep", "-f", f"sleep {mark}"], capture_output=True, text=True, check=False
        ).stdout
        assert left == ""


def _after(seconds):
    began = []

    def stop():
        began.append(time.monotonic())
        return "off" if time.monotonic() - began[0] > seconds else None

    return stop


def test_a_tickets_folder_lasts_until_it_ends_and_files_come_back(go, tmp_path):
    work = tmp_path / "t.tar"
    o = go(
        "echo one > a; mkdir -p d; echo two > d/b; ln -s /etc/passwd out; ln -s a in; mkfifo p 2>/dev/null; exit 7",
        work=work,
        files=["a", "d/b", "out", "in", "p", "d", "none"],
        files_most=1000,
    )
    assert o.exit == 7 and o.files == [("a", b"one\n"), ("d/b", b"two\n"), ("in", b"one\n")]
    assert go("cat a d/b in", work=work).out == b"one\ntwo\none\n"
    assert go("ls", work=tmp_path / "other.tar").out == b""
    assert go("head -c 5000 /dev/zero > big", files=["big"], files_most=1000).why == "too_big"


def test_there_is_no_way_out_beside_the_network(tmp_path, system):
    """Sockets to the machine below a virtual computer, the kernel's queue, the account's keys: all closed."""
    from orch_reach import box_linux, programs

    try:
        programs.build(tmp_path / "system", ["perl"])
    except Refused:
        pytest.skip("no perl here")
    code = (
        "for my $f (1,2,10,16,17,38,40){ print socket(my $s,$f,$f==17?3:$f==38?5:$f==16?3:1,0) ? "
        '"$f open\\n" : "$f no\\n" } '
        f"for (425,{ {'x86_64': '248,249,250,321', 'aarch64': '217,218,219,280'}[os.uname().machine] }) "
        '{ my $r=syscall($_,0,0,0,0); print $!+0, "\\n" }'
    )
    o = box_linux.run(
        tmp_path / "system", f"LC_ALL=C perl -e '{code}'", [], name=f"orch-reach-ways-{os.getpid()}"
    )
    words = o.out.decode().split()
    assert words[:14] == [
        "1",
        "open",
        "2",
        "open",
        "10",
        "open",
        "16",
        "open",
        "17",
        "no",
        "38",
        "no",
        "40",
        "no",
    ], o
    assert words[14:] == ["1"] * 5  # not permitted


def test_no_handle_of_the_computer_stays_open_inside(go):
    o = go("ls -l /proc/1/fd /proc/$$/fd /proc/self/fd")
    ends = {line.split(" -> ")[1] for line in o.out.decode().splitlines() if " -> " in line}
    known = ("/dev/null", "pipe:", "/proc/", "/run/orch/command", "anon_inode:[eventfd]")
    assert ends and all(e.startswith(known) for e in ends), ends


def test_a_login_is_in_the_command_only(go):
    seen = []

    def look():
        seen.append(b"\n".join(p.read_bytes() for p in _cmdlines()))

    def stop():
        look()

    o = go("echo $PGPASSWORD; sleep 0.5", env={"PGPASSWORD": "hunter2-long"}, stop=stop)
    assert o.out == b"hunter2-long\n" and seen and not any(b"hunter2" in s for s in seen)


def _cmdlines():
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            p.read_bytes()
        except OSError:
            continue
        yield p


def test_a_server_of_the_command_is_its_own(go, page):
    o = go(f"curl -sS -m 3 http://127.0.0.1:{page}/")
    assert o.out == b"" and o.exit == 7 and o.reached == []


def test_a_script_is_no_program(tmp_path):
    from orch_reach import programs

    with pytest.raises(Refused, match="has no program"):
        programs.build(tmp_path / "system", ["no-such-thing"])
    assert not list(tmp_path.glob("system*")) and not list(tmp_path.glob(".system*"))
    with pytest.raises(Refused, match="just the name"):
        programs.build(tmp_path / "system", ["../x"])


def test_without_limits_nothing_runs(go, monkeypatch):
    from orch_reach import box_linux

    monkeypatch.setattr(box_linux, "MEMORY", 1024**3 - 4096)
    real = box_linux._limits_hold
    monkeypatch.setattr(box_linux, "_limits_hold", lambda pid: real(1))
    o = go("echo ran")
    assert o.why == "no_sandbox" and o.out == b"" and "limit memory" in o.detail


def test_the_stand_in_is_the_same_workspace():
    assert Workspace().about()["checked"]

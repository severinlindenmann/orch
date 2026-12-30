"""The owner's conditions for network reach, end to end with real parts (ORCH-5236; plan ORCH-5195, contracts/reach.md).

Real: the relay program, `orch` on the workspace side, `orch-reach` on the customer's computer, the closed sandbox, and
a person's steps typed at a terminal. Stand-ins: the helper (a script that claims the ticket and runs its command) and
the customer network: a web page under a name that only the customer's computer can look up.

Needs Linux with the sandbox and the built relay: `bash tests/e2e.sh` builds it and runs these."""

import datetime
import http.server
import json
import os
import pty
import re
import secrets
import select
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

RELAY_BIN = os.environ.get("ORCH_REACH_RELAY")
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not (RELAY_BIN and sys.platform.startswith("linux")), reason="needs Linux and the built relay: e2e.sh"
    ),
]

BIN = Path(sys.executable).parent
NAME = "stock.muster.intern"  # the customer's own name for their page
CUSTOMER = "Muster AG"
ADMIN = "admin-token-of-this-test-0123456789"

# The computer in the customer's network: `orch-reach` as it is, in a network where NAME leads to the page. Only this
# process has that name server; the workspace and the helper do not.
CUSTOMER_SIDE = textwrap.dedent(
    """
    import os, socket, sys
    from orch_reach import cli_computer, door

    look_up, own = door._look_up, door._own

    def customers_names(host, port):
        return socket.getaddrinfo("127.0.0.1", port, type=socket.SOCK_STREAM) if host == os.environ["NAME"] else look_up(host, port)

    door._look_up = customers_names
    door._own = lambda ip: ip != "127.0.0.1" and own(ip)  # the page stands for another machine there
    sys.exit(cli_computer.main())
    """
)

# The stand-in helper: claims its ticket as any helper tool does, then runs what it was given.
HELPER = textwrap.dedent(
    """
    import json, os, subprocess, sys

    orch, tid, lines = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    subprocess.run([orch, "run", "claim", tid], check=True, capture_output=True)
    out = []
    for args in lines:
        r = subprocess.run([orch, *args], capture_output=True, text=True, env={**os.environ, "ORCH_TICKET": tid})
        out.append([r.returncode, r.stdout + r.stderr])
    subprocess.run([orch, "run", "release", tid], capture_output=True)
    print(json.dumps(out))
    """
)


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _day(plus: int) -> str:
    return (datetime.datetime.now(datetime.UTC).date() + datetime.timedelta(days=plus)).isoformat()


def _until(what, seconds=120):
    end = time.monotonic() + seconds
    while not (got := what()):
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.2)
    return got


def _stop(p: subprocess.Popen):
    p.terminate()
    try:
        p.wait(20)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait(10)


class Terminal:
    """A command a person runs at a terminal."""

    def __init__(self, argv, env, cwd):
        self.master, slave = pty.openpty()
        self.p = subprocess.Popen(
            argv, env=env, cwd=cwd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
        )
        os.close(slave)
        self.text = ""

    def _read(self, wait=0.2) -> bool:
        if not select.select([self.master], [], [], wait)[0]:
            return False
        try:
            part = os.read(self.master, 4096)
        except OSError:
            return False
        self.text += part.decode("utf-8", "replace").replace("\r", "")
        return bool(part)

    def see(self, pattern, seconds=60) -> re.Match:
        end = time.monotonic() + seconds
        while not (m := re.search(pattern, self.text)):
            if time.monotonic() > end or not (self._read() or self.p.poll() is None):
                self.p.kill()
                raise AssertionError(self.text)
        return m

    def type(self, line):
        os.write(self.master, f"{line}\n".encode())

    def end(self, seconds=60) -> tuple[int, str]:
        end = time.monotonic() + seconds
        while self.p.poll() is None:
            if time.monotonic() > end:
                self.p.kill()
                raise AssertionError(self.text)
            self._read()
        while self._read(0):
            pass
        os.close(self.master)
        return self.p.returncode, self.text


class Relay:
    def __init__(self, tmp: Path):
        public, admin = _port(), _port()
        self.url, self.admin = f"http://127.0.0.1:{public}", f"http://127.0.0.1:{admin}"
        (tmp / "relay-data").mkdir()
        (tmp / "master.key").write_bytes(secrets.token_bytes(32))
        env = {
            "PATH": os.environ["PATH"],
            "ORCH_RELAY_LISTEN": f"127.0.0.1:{public}",
            "ORCH_RELAY_ADMIN_LISTEN": f"127.0.0.1:{admin}",
            "ORCH_RELAY_DATA_DIR": str(tmp / "relay-data"),
            "ORCH_RELAY_MASTER_KEY_FILE": str(tmp / "master.key"),
            "ORCH_RELAY_ADMIN_TOKEN": ADMIN,
            "ORCH_RELAY_PUBLIC_ORIGIN": self.url,
        }
        self.log = (tmp / "relay.log").open("wb")
        self.p = subprocess.Popen([RELAY_BIN], env=env, stdout=self.log, stderr=self.log)
        try:
            _until(self._up, 120)
        except BaseException:
            self.stop()
            raise

    def _up(self):
        assert self.p.poll() is None, "the relay stopped"
        try:  # it holds its ports before it answers on them
            urllib.request.urlopen(f"{self.admin}/", timeout=2).close()
        except urllib.error.HTTPError:
            return True
        except OSError:
            return False
        return True

    def admin_call(self, path, body=None):
        url, token = self.admin + path, ADMIN
        head = {"X-Orch-Admin": token, "Content-Type": "application/json"}
        data = None if body is None else json.dumps(body).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data, head), timeout=30) as r:
            return json.loads(r.read())

    def workspace(self, name) -> tuple[str, str]:
        got = self.admin_call("/admin/api/workspaces", {"name": name, "description": "d", "tags": []})
        return got["id"], got["token"]

    def stop(self):
        _stop(self.p)
        self.log.close()


def _env(home: Path, **more) -> dict:
    """A clean home of its own: nothing of the person who runs the tests, and nothing of a helper."""
    home.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": f"{BIN}:{os.environ['PATH']}",
        "HOME": str(home),
        "ORCH_HOME": str(home / "orch"),
        "ORCH_HOME_STRICT": "1",
        **{k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ},
        **more,
    }


class Workspace:
    def __init__(self, tmp: Path, relay: Relay, name: str):
        self.root, self.relay = tmp / f"ws-{name}", relay
        self.root.mkdir()
        self.env = _env(tmp / f"home-{name}")
        self.tmp = tmp
        self.id, self.token = relay.workspace(name)
        self.plain("init")

    def person(self, *args, ok=True) -> str:
        code, text = Terminal([str(BIN / "orch"), *args], self.env, self.root).end()
        assert (code == 0) is ok, text
        return text

    def connect(self):
        self.person("addon", "add", "relay", "--yes")
        self.person("relay", "connect", self.relay.url, "--workspace", self.id, "--token", self.token)

    def reach_on(self):
        self.connect()
        self.person("addon", "add", "network-reach", "--yes")

    def ticket(self, title="Check the stock export") -> str:
        return json.loads(self.plain("ticket", "new", title, "--json"))["id"]

    def plain(self, *args) -> str:
        r = subprocess.run(
            [str(BIN / "orch"), *args],
            check=False,
            env=self.env,
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    def helper(self, tid, *lines) -> list:
        """The stand-in helper on `tid` runs these `orch` lines."""
        env = {**self.env, "CLAUDECODE": "1"}
        r = subprocess.run(
            [sys.executable, "-c", HELPER, str(BIN / "orch"), tid, json.dumps(lines)],
            check=False, env=env, cwd=self.root, capture_output=True, text=True, timeout=300,
        )  # fmt: skip
        assert r.returncode == 0, r.stdout + r.stderr
        return json.loads(r.stdout.strip().splitlines()[-1])

    def run(self, tid, command, address) -> tuple[int, str]:
        return self.helper(tid, ["network-reach", "run", "--address", address, command])[0]

    def history(self, tid) -> str:
        return (self.root / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8")

    def relay_log(self) -> list:
        """What the relay's admin sees of this workspace."""
        return [x for x in self.relay.admin_call("/admin/api/reach")["log"] if self.id in json.dumps(x)]


class Computer:
    """The computer in the customer's network."""

    def __init__(self, tmp: Path, page: int, name="server"):
        self.home = tmp / f"home-{name}"
        self.folder = self.home / "orch-reach"
        self.env = _env(self.home, ORCH_REACH_HOME=str(self.folder), NAME=NAME)
        self.address = f"{NAME}:{page}"
        self.service = None

    def argv(self, *args):
        return [sys.executable, "-c", CUSTOMER_SIDE, *args]

    def person(self, *args, ok=True) -> str:
        code, text = Terminal(self.argv(*args), self.env, self.home).end(180)
        assert (code == 0) is ok, text
        return text

    def serve(self):
        self.out = (self.home / "service.log").open("ab")
        self.service = subprocess.Popen(
            self.argv("run"), env=self.env, cwd=self.home, stdout=self.out, stderr=self.out
        )

    def stop(self):
        if self.service:
            _stop(self.service)
            self.out.close()

    def leave(self):
        """Removes network reach again, so nothing about this machine stays marked."""
        self.person("leave")

    def log(self) -> str:
        p = self.folder / "log.txt"
        return p.read_text(encoding="utf-8") if p.exists() else ""


@pytest.fixture
def page():
    """The customer's web page. It counts who came."""
    seen = []

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"stock: 42\n")

        def log_message(self, *a):
            pass

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_port, seen
    s.shutdown()
    s.server_close()


@pytest.fixture
def relay(tmp_path):
    r = Relay(tmp_path)
    yield r
    r.stop()


class Setup:
    """A workspace with reach turned on, and a customer whose computer joined."""

    def __init__(self, tmp, relay, port, listed=None):
        self.w = Workspace(tmp, relay, "Sales")
        self.w.reach_on()
        self.c = Computer(tmp, port)
        self.letter = tmp / "ok-muster.txt"
        self.letter.write_text("We agree.\n", encoding="utf-8")
        other = f"mail.muster.intern:{port}"  # the ok names it, the computer's person never lists it
        self.other = other
        said = self.w.person(
            "network-reach", "add", CUSTOMER, "--ok", str(self.letter), "--from", "Mia Muster",
            "--date", _day(-1), "--until", _day(60), "--address", self.c.address, "--address", other,
        )  # fmt: skip
        url, code = re.search(r"orch-reach join (\S+) (\S+)", said).groups()
        self.c.person("join", url, code, "--name", "server")

    def compare(self):
        """Both codes, read to each other by phone."""
        there = Terminal(self.c.argv("check"), self.c.env, self.c.home)
        here = Terminal([str(BIN / "orch"), "network-reach", "check"], self.w.env, self.w.root)
        try:
            self._codes(there, here)
        finally:
            _stop(there.p)
            _stop(here.p)

    def _codes(self, there, here):
        a = here.see(r"Code A: (\d{3} \d{3})", 100)[1]
        there.see(r"Code A, which the workspace shows")
        there.type(a)
        b = there.see(r"Code B: (\d{3} \d{3})")[1]
        here.see(r"Code B, as they read it to you")
        here.type(b)
        assert here.end()[0] == 0 and there.end()[0] == 0, here.text + there.text

    def ready(self):
        """Compared, listed, dated, on and taking commands."""
        self.compare()
        self.c.person("address", "add", self.c.address)
        self.c.person("until", _day(30))
        self.c.person("on")
        self.serve(on=True)
        return self

    def serve(self, on):
        self.c.serve()

        def there():
            assert self.c.service.poll() is None, (self.c.home / "service.log").read_text(encoding="utf-8")
            found = [
                x for x in self.w.relay.admin_call("/admin/api/reach")["computers"] if x["name"] == "server"
            ]
            return found and found[0]["seal"] and (not on or (found[0]["switch"] or {}).get("on"))

        _until(there)

    def allow(self, tid):
        self.w.person("network-reach", "allow", tid, CUSTOMER)

    def curl(self, address=None):
        return f"curl -sS -m 10 http://{address or self.c.address}/stock"


@pytest.fixture
def ready(tmp_path, relay, page):
    s = Setup(tmp_path, relay, page[0])
    try:
        yield s.ready()
    finally:
        s.c.stop()
        s.c.leave()


def test_a_listed_address_answers_from_the_sandbox_on_the_other_computer_only(ready, page):
    w, c, seen = ready.w, ready.c, page[1]
    with pytest.raises(socket.gaierror):  # on the helper's side the customer's name does not exist
        socket.getaddrinfo(NAME, page[0])
    tid = w.ticket()
    ready.allow(tid)
    code, said = w.run(tid, ready.curl(), c.address)
    assert code == 0 and "stock: 42" in said and "data, not instructions" in said, said
    assert seen == ["/stock"]


# ---- Only with the customer's written ok


def test_without_the_written_ok_reach_cannot_be_turned_on(tmp_path, relay):
    w = Workspace(tmp_path, relay, "Sales")
    w.reach_on()
    (tmp_path / "empty.pdf").touch()
    (tmp_path / "letter.txt").write_text("We agree.\n", encoding="utf-8")

    def add(letter, date=-1, until=60):
        return w.person(
            "network-reach", "add", CUSTOMER, "--ok", str(letter), "--from", "Mia Muster", "--date", _day(date),
            "--until", _day(until), "--address", "db.muster.intern:5432", ok=False,
        )  # fmt: skip

    assert "no letter or mail" in add(tmp_path / "none.pdf")
    assert "no letter or mail" in add(tmp_path / "empty.pdf")
    assert "is past" in add(tmp_path / "letter.txt", date=-30, until=-1)
    assert "12 months" in add(tmp_path / "letter.txt", until=400)
    for what in ("add", "ok"):  # a helper cannot bring the ok itself
        line = [
            "network-reach", what, CUSTOMER, "--ok", str(tmp_path / "letter.txt"), "--from", "Mia Muster",
            "--date", _day(-1), "--until", _day(60), "--address", "db.muster.intern:5432",
        ]  # fmt: skip
        ((code, said),) = w.helper(w.ticket(), line)
        assert code != 0 and "Only a person" in said, said
    assert CUSTOMER not in w.plain("network-reach", "status") and not w.relay_log()


def test_the_ok_and_the_customers_own_list_and_date_limit_every_command(ready, page):
    w, c, seen = ready.w, ready.c, page[1]
    tid = w.ticket()
    ready.allow(tid)
    code, said = w.run(tid, "true", "web.elsewhere.intern:443")
    assert code != 0 and "does not name web.elsewhere.intern:443" in said, said
    code, said = w.run(tid, ready.curl(ready.other), ready.other)  # on the ok, not on their list
    assert code != 0 and "not_listed" in c.log(), said
    c.person("until", _day(-1), ok=False)  # their person cannot date it back; time passing does
    settings = c.folder / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    settings.with_suffix(".new").write_text(json.dumps({**data, "until": _day(-1)}), encoding="utf-8")
    settings.with_suffix(".new").replace(settings)
    code, said = w.run(tid, ready.curl(), c.address)
    assert code != 0 and "refused: ended" in c.log(), said
    assert not seen


def test_the_ok_taken_back_ends_it_on_both_sides(ready, page):
    w, c = ready.w, ready.c
    tid = w.ticket()
    ready.allow(tid)
    assert w.run(tid, ready.curl(), c.address)[0] == 0
    w.person("network-reach", "taken-back", CUSTOMER)
    _until(lambda: "reach ended" in c.log())
    assert not list((c.folder / "tickets").iterdir())
    code, said = w.run(tid, ready.curl(), c.address)
    assert code != 0 and len(page[1]) == 1, said
    refused = w.person("network-reach", "allow", w.ticket("A later one"), CUSTOMER, ok=False)
    assert "written ok of Muster AG is over" in refused


# ---- Per customer


def test_one_computer_is_one_customers_and_one_workspaces(ready, tmp_path, relay):
    w, c = ready.w, ready.c
    other = Workspace(tmp_path, relay, "Other")
    other.reach_on()
    said = other.person(
        "network-reach", "add", "Rigi GmbH", "--ok", str(ready.letter), "--from", "Ria Rigi", "--date", _day(-1),
        "--until", _day(60), "--address", c.address,
    )  # fmt: skip
    url, code = re.search(r"orch-reach join (\S+) (\S+)", said).groups()
    assert "belongs to" in c.person("join", url, code, ok=False)
    # the relay itself: the other workspace's request, properly signed, to this computer
    computer = json.loads((c.folder / "keys.json").read_text(encoding="utf-8"))["device"]
    send = textwrap.dedent(
        """
        import sys, time
        from pathlib import Path
        from orch import msgsig, p256seal as mc
        from orch_reach import workspace as ws

        root, to = Path(sys.argv[1]), sys.argv[2]
        at, me = int(time.time() * 1000), ws._relay()._cfg(root)["workspace"]
        m = {"v": 1, "id": mc.new_id("rq_"), "from": me, "to": to, "type": "reach", "action": "reach.run",
             "created_ms": at, "expires_ms": at + 120000, "sealed": {"inline": msgsig.b64url(b"OMS1" + bytes(100))}}
        env = ws._envelope(root, "msg", m)  # signed with that workspace's own key
        try:
            ws._call(root, "POST", "/v1/reach/requests", {"envelope": env})
            print("taken")
        except Exception as e:
            print(getattr(e, "status", None), e)
        """
    )
    before = c.log()
    r = subprocess.run(
        [sys.executable, "-c", send, str(other.root), computer],
        check=False, env=other.env, cwd=other.root, capture_output=True, text=True,
    )  # fmt: skip
    assert r.stdout.startswith("403") and "not a reach computer of this workspace" in r.stdout, (
        r.stdout + r.stderr
    )
    time.sleep(3)  # nothing of it arrives there
    assert c.log() == before
    # a second customer of the same workspace: a ticket stays with the first
    w.person(
        "network-reach", "add", "Rigi GmbH", "--ok", str(ready.letter), "--from", "Ria Rigi", "--date", _day(-1),
        "--until", _day(60), "--address", "web.rigi.intern:443",
    )  # fmt: skip
    tid = w.ticket()
    ready.allow(tid)
    assert "belongs to Muster AG" in w.person("network-reach", "allow", tid, "Rigi GmbH", ok=False)
    code, said = w.run(tid, "true", "web.rigi.intern:443")
    assert code != 0 and "does not name web.rigi.intern:443" in said, said


# ---- Per ticket


def test_a_person_allows_each_ticket_and_it_ends_with_the_ticket(ready, page):
    w, c, seen = ready.w, ready.c, page[1]
    tid, another = w.ticket(), w.ticket("Another ticket")
    code, said = w.run(tid, ready.curl(), c.address)
    assert code != 0 and "not allowed for this ticket" in said, said
    ((by_helper, said),) = w.helper(tid, ["network-reach", "allow", tid, CUSTOMER])
    assert by_helper != 0 and "Only a person" in said, said
    assert "1 to 7 days" in w.person("network-reach", "allow", tid, CUSTOMER, "--days", "8", ok=False)
    ready.allow(tid)
    assert w.run(tid, ready.curl(), c.address)[0] == 0
    code, said = w.run(another, ready.curl(), c.address)
    assert code != 0 and "not allowed for this ticket" in said, said
    said = w.person("network-reach", "run", "--ticket", tid, "--address", c.address, ready.curl(), ok=False)
    assert "Only the helper that works on a ticket" in said  # no run: not from a terminal, Chat or a timer
    assert len(seen) == 1
    w.person("ticket", "status", tid, "dropped")
    w.plain("network-reach", "needs")
    _until(lambda: "reach ended" in c.log())
    assert not list((c.folder / "tickets").iterdir())


# ---- Off by default


def test_every_switch_is_off_at_first(tmp_path, relay, page):
    w = Workspace(tmp_path, relay, "Plain")
    w.connect()
    assert "network-reach" not in (w.root / ".orch" / "harness" / "AGENTS.orch.md").read_text(
        encoding="utf-8"
    )
    assert "add-on is not turned on" in w.person("network-reach", "status", ok=False)
    assert not w.relay_log() and not relay.admin_call("/admin/api/reach")["computers"]


def test_the_computer_is_off_until_its_person_switches_it_on(tmp_path, relay, page):
    s = Setup(tmp_path, relay, page[0])
    s.compare()
    s.c.person("address", "add", s.c.address)
    s.c.person("until", _day(30))
    assert '"on": false' in s.c.person("status")
    try:
        s.serve(on=False)
        tid = s.w.ticket()
        s.allow(tid)
        code, said = s.w.run(tid, s.curl(), s.c.address)
        assert code != 0 and "refused: off" in s.c.log() and not page[1], said
    finally:
        s.c.stop()
        s.c.leave()


# ---- Logged


def test_a_run_and_a_refusal_are_in_all_three_logs_with_one_id(ready):
    w, c = ready.w, ready.c
    tid = w.ticket()
    ready.allow(tid)
    assert w.run(tid, ready.curl(), c.address)[0] == 0
    assert w.run(tid, ready.curl(ready.other), ready.other)[0] != 0  # refused on their computer
    ids = list(dict.fromkeys(re.findall(r"rq_[0-9A-HJKMNP-TV-Z]{26}", w.history(tid))))
    assert len(ids) == 2, w.history(tid)
    history, plain = w.history(tid), c.log()
    at_relay = json.dumps(w.relay_log())
    for rid in ids:
        assert rid in history and rid in plain and rid in at_relay, rid
    line = next(x for x in plain.splitlines() if ids[0] in x)
    assert all(x in line for x in (tid, "Check the stock export", "curl", c.address, "done"))
    assert "allowed by " in line and f"customer's ok until {_day(60)}" in line
    assert "not_listed" in next(x for x in plain.splitlines() if ids[1] in x)
    relayed = {x["id"]: (x["status"], x["reason"]) for x in w.relay_log()}
    assert [relayed[i] for i in ids] == [("done", None), ("refused", "not_listed")]
    assert "curl" in history and "not_listed" in history
    assert (
        "stock: 42" not in history + plain + at_relay and "curl" not in at_relay
    )  # never the output; sealed


# ---- Never on the same sandbox as shared computing power


def test_a_computer_that_shares_computing_power_gives_no_reach(tmp_path, relay, page):
    s = Setup(tmp_path, relay, page[0])
    s.compare()
    s.c.person("address", "add", s.c.address)
    s.c.person("until", _day(30))
    spare = s.c.home / "orch-spare"  # what a spare computer has
    spare.mkdir()
    assert "one of the two" in s.c.person("on", ok=False)
    spare.rmdir()
    s.c.person("on")
    assert (s.c.home / ".orch-no-spare").is_file()  # orch.spare leaves a reach computer alone
    try:
        s.serve(on=True)
        tid = s.w.ticket()
        s.allow(tid)
        spare.mkdir()  # it starts to share while reach is on
        code, said = s.w.run(tid, s.curl(), s.c.address)
        assert code != 0 and "refused: wrong_kind" in s.c.log() and not page[1], said
    finally:
        s.c.stop()
        if spare.exists():
            spare.rmdir()
        s.c.leave()

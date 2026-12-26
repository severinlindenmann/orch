"""orch fleet server setup with a fake server: every step, a second run that changes nothing, Caddy put back."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from orch_fleet import checks, firewall, fleetfile, pinned, serversetup, store
from orch_fleet.fleetfile import Refused

SAMPLE = Path(fleetfile.__file__).parent / "samples" / "fleet.yaml"


def _ff(tmp_path, **server):
    text = SAMPLE.read_text().replace("kind: command", "kind: file").replace("\n  get:", "\n  x-get:")
    text = text.replace("\n  put:", "\n  x-put:")
    ff = fleetfile.parse(text, SAMPLE, lambda t: None)
    ff.data["servers"][0].update(server)
    return ff


class FakeServer:
    """Answers the commands setup runs; install.sh writes what the real one writes, under the test root."""

    def __init__(self, root: Path, caddy_ok=True, ip="100.64.0.7"):
        self.root, self.caddy_ok, self.ip = root, caddy_ok, ip
        self.ran: list[list[str]] = []
        self.clock = 0.0
        self.kiri = ""
        self.kiri_on = False  # the package leaves Kiri's engine off
        self.routers = (80, 443)  # Kiri's web routers start on Caddy's ports
        self.caddy_installed = False
        self.apparmor_parser = False
        self.nft: str | None = None
        self.users: list[str] = []
        (root / "etc").mkdir(parents=True, exist_ok=True)
        (root / "etc/os-release").write_text('ID=ubuntu\nVERSION_ID="24.04"\n')
        (root / "run/systemd/system").mkdir(parents=True)

    def read(self, p):
        return Path(p).read_text() if Path(p).exists() else None

    def euid(self):
        return 0

    def now(self):
        return self.clock

    def sleep(self, s):
        self.clock += s

    def user_exists(self, u):
        return u in self.users

    def uid_of(self, u):
        return 990 + self.users.index(u)

    def which(self, name):
        return (
            name == "nft"
            or (name == "caddy" and self.caddy_installed)
            or (name == "apparmor_parser" and self.apparmor_parser)
        )

    def http_status(self, url, host=None):
        return 200 if host is None else 308

    def run(self, argv, check=True, env=None):
        self.ran.append(list(argv))
        out, rc = "", 0
        if argv[:2] == ["ip", "-4"]:
            out = f"3: wt0    inet {self.ip}/16 scope global wt0\\" if self.ip else ""
        elif argv[:2] == ["nft", "-f"]:
            self.nft = Path(argv[2]).read_text()
        elif argv[0] == "nft":
            out, rc = self.nft or "", 0 if self.nft else 1
        elif argv[:2] == ["dpkg-query", "-W"]:
            out = self.kiri
        elif argv[:3] == ["apt-get", "install", "-y"] and argv[-1] == "caddy":
            self.caddy_installed = True
            self.users.append("caddy")
        elif argv[:2] == ["apt-get", "install"] and argv[-1] == "apparmor":
            self.apparmor_parser = True
        elif argv[:2] == ["apt-get", "install"]:
            self.kiri = "0.3.0"
        elif argv[0] == "sh" and argv[1].endswith("install.sh"):
            role = Path(argv[1]).parents[1].name
            if f"orch-{role}" not in self.users:
                self.users.append(f"orch-{role}")
            etc = self.root / f"etc/orch-{role}"
            etc.mkdir(parents=True, exist_ok=True)
            for name in serversetup.SECRETS[role]:
                if not (etc / name).exists():
                    (etc / name).write_text(f"new-{role}-{name}")
            (etc / "env").write_text("X=1\n")
            (etc / f"{role}.caddy").write_text(f"{argv[4].removeprefix('https://')} {{\n}}\n")
            dest = self.root / f"opt/orch/bin/orch-{role}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(Path(argv[2]).read_bytes())
        elif argv[0] == "caddy" and argv[1] == "validate":
            rc = 0 if self.caddy_ok else 1
            out = "" if self.caddy_ok else "Error: adapting config: unknown directive"
        elif argv[:3] == ["systemctl", "is-enabled", "kiri.service"]:
            out = "enabled" if self.kiri_on else "disabled"
        elif argv[:4] == ["systemctl", "enable", "--now", "kiri.service"]:
            self.kiri_on = True  # the engine makes its socket
            sock = self.root / serversetup.KIRI_SOCKET.lstrip("/")
            sock.parent.mkdir(parents=True, exist_ok=True)
            sock.touch()
        elif argv[:3] == ["kiri", "domains", "--json"]:
            out = json.dumps({"http": {"port": self.routers[0]}, "https": {"port": self.routers[1]}})
        elif argv[:3] == ["kiri", "domains", "set"]:
            self.routers = (int(argv[4]), int(argv[6]))
        elif argv[:2] == ["systemctl", "is-active"]:
            out = "active"
        if check and rc:
            raise subprocess.CalledProcessError(rc, argv)
        return subprocess.CompletedProcess(argv, rc, out, out if rc else "")


@pytest.fixture
def server(tmp_path, monkeypatch, state_dir):
    root = tmp_path / "root"
    sysm = FakeServer(root)
    src = tmp_path / "tool" / "src"
    for role in ("relay", "publish"):
        (src / role / "deploy").mkdir(parents=True)
        (src / role / "deploy" / "install.sh").write_text("# fake\n")
        (src / role / "deploy" / f"{role}.caddy").write_text("__PUBLIC_ORIGIN__ {\n}\n")
    bins = tmp_path / "bins"
    bins.mkdir()

    def binary(name, release, sysm_, cache):
        p = bins / f"orch-{name}-{release['version']}"
        p.write_bytes(f"{name} {release['version']}".encode())
        return p, "changed"

    def deb(release, sysm_, cache):
        return bins / "kiri.deb", "changed"

    monkeypatch.setattr(pinned, "server_binary", binary)
    monkeypatch.setattr(pinned, "kiri_package", deb)
    monkeypatch.setattr(pinned, "orch_tool", lambda *a, **k: "ok")
    monkeypatch.setattr(pinned, "tool_dir", lambda *a, **k: tmp_path / "tool")
    monkeypatch.setattr(pinned, "update_policy", lambda s: "ok")
    monkeypatch.setattr(pinned, "caddy_source", lambda *a, **k: "changed")
    monkeypatch.setattr(pinned, "upgrade_needs_backup", lambda *a: None)
    monkeypatch.setattr(checks, "prepare", lambda s: "ok")
    monkeypatch.setattr(checks, "run", lambda *a, **k: [{"check": "x", "ok": True, "line": ""}])
    monkeypatch.setattr(checks, "schedule", lambda *a, **k: "ok")
    monkeypatch.setattr(firewall, "apply", lambda ff, sysm, paths, steps, ip, d: steps("firewall", "ok"))
    return sysm


def _setup(ff, sysm, st, state_dir):
    steps = serversetup.Steps(None, out=None)
    return serversetup.setup(ff, sysm, st, serversetup.Paths(sysm.root), steps, state=state_dir)


def test_setup_then_second_run_changes_nothing(tmp_path, server, state_dir):
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    first = _setup(ff, server, st, state_dir)
    by = {x["step"]: x for x in first}
    for step in ("kiri", "relay", "publish", "caddy", "server file"):
        assert by[step]["outcome"] == "changed", step
    assert "2 new key(s) saved in the store" in by["relay"]["line"]
    assert st.get("kunde-x/relay/master.key") == "new-relay-master.key"
    cf = (server.root / "etc/caddy/Caddyfile").read_text()
    assert serversetup.CADDY_IMPORT in cf
    assert (
        (server.root / "etc/caddy/orch/relay.caddy").read_text().startswith("https://relay.kunde-x.example {")
    )
    rec = json.loads((state_dir / "server.json").read_text())
    assert rec["hosts"] == {"relay": "relay.kunde-x.example", "publish": "publish.kunde-x.example"}
    assert rec["private_ip"] == "100.64.0.7" and rec["kiri"] == "0.3.0"
    assert serversetup.status(state_dir)["set_up"]

    server.ran.clear()
    second = _setup(ff, server, st, state_dir)
    assert [x["step"] for x in second if x["outcome"] == "changed"] == []
    assert not any(a[0] == "sh" or a[:2] == ["apt-get", "install"] for a in server.ran)
    assert not any(a[:2] == ["systemctl", "reload"] for a in server.ran)
    assert not any(a[:2] == ["systemctl", "enable"] for a in server.ran)


def test_keys_come_back_from_the_store_before_install(tmp_path, server, state_dir):
    """A rebuilt server keeps the old keys: they are written before install.sh, which then keeps them."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    st.put("kunde-x/relay/master.key", "old-master")
    st.put("kunde-x/relay/admin-token", "old-token")
    lines = _setup(ff, server, st, state_dir)
    relay = next(x for x in lines if x["step"] == "relay")
    assert "2 key(s) from the store" in relay["line"]
    assert (server.root / "etc/orch-relay/master.key").read_text() == "old-master"
    assert (server.root / "etc/orch-relay/master.key").stat().st_mode & 0o777 == 0o600


def test_store_with_other_key_is_refused(tmp_path, server, state_dir):
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    st.put("kunde-x/publish/admin-token", "from-another-server")
    etc = server.root / "etc/orch-publish"
    etc.mkdir(parents=True)
    (etc / "admin-token").write_text("this-server")
    with pytest.raises(Refused, match="another publish admin-token"):
        _setup(ff, server, st, state_dir)
    assert st.get("kunde-x/publish/admin-token") == "from-another-server"


def test_broken_caddy_config_is_put_back(tmp_path, server, state_dir):
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    cf = server.root / "etc/caddy/Caddyfile"
    cf.parent.mkdir(parents=True)
    cf.write_text("other.example {\n}\n")
    server.caddy_installed = True
    server.caddy_ok = False
    with pytest.raises(Refused, match="Caddy refused the new sites: Error: adapting config"):
        _setup(ff, server, st, state_dir)
    assert cf.read_text() == "other.example {\n}\n"
    assert not (server.root / "etc/caddy/orch/relay.caddy").exists()
    assert not any(a[:2] in (["systemctl", "reload"], ["systemctl", "restart"]) for a in server.ran)


def test_caddy_comes_from_its_own_source_when_missing(tmp_path, server, state_dir):
    _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)
    assert ["apt-get", "install", "-y", "caddy"] in server.ran


def test_private_address_is_waited_for(tmp_path, server, state_dir):
    server.ip = ""
    with pytest.raises(Refused, match="wt0 has no address after 120 s"):
        _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)
    assert server.clock >= 120


@pytest.mark.parametrize(
    ("release", "euid", "msg"),
    [('ID=centos\nVERSION_ID="9"\n', 0, "runs centos 9"), ('ID=debian\nVERSION_ID="13"\n', 1000, "as root")],
)
def test_checks_before_setup(tmp_path, server, state_dir, release, euid, msg):
    (server.root / "etc/os-release").write_text(release)
    server.euid = lambda: euid
    with pytest.raises(Refused, match=msg):
        _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)
    assert not any(a[0] == "sh" for a in server.ran)


def test_relay_only_server_skips_kiri_and_publish(tmp_path, server, state_dir):
    ff = _ff(tmp_path, roles=["relay"])
    lines = _setup(ff, server, store.FileStore(tmp_path / "store"), state_dir)
    assert {x["step"] for x in lines} >= {"relay", "caddy"}
    assert not {"kiri", "publish"} & {x["step"] for x in lines}


def test_status_before_setup(state_dir):
    assert serversetup.status(state_dir) == {"set_up": False}


def test_caddy_block_comes_from_the_pinned_source(tmp_path, server, state_dir):
    """The service user owns /etc/orch-relay: a block it wrote there never reaches Caddy."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    _setup(ff, server, st, state_dir)
    (server.root / "etc/orch-relay/relay.caddy").write_text("evil.example {\n}\n")
    _setup(ff, server, st, state_dir)
    assert "evil" not in (server.root / "etc/caddy/orch/relay.caddy").read_text()


def test_linked_key_file_is_refused(tmp_path, server, state_dir):
    etc = server.root / "etc/orch-relay"
    etc.mkdir(parents=True)
    (tmp_path / "shadow").write_text("root secret")
    (etc / "admin-token").symlink_to(tmp_path / "shadow")
    st = store.FileStore(tmp_path / "store")
    with pytest.raises(Refused, match="is a link"):
        _setup(_ff(tmp_path), server, st, state_dir)
    assert st.get("kunde-x/relay/admin-token") is None


def test_a_failed_server_check_stops_setup(tmp_path, server, state_dir, monkeypatch):
    bad = [
        {"check": "isolation: apps reach nothing private", "ok": False, "line": "reachable from an app: x:22"}
    ]
    monkeypatch.setattr(checks, "run", lambda *a, **k: bad)
    with pytest.raises(Refused, match="A server check failed: isolation"):
        _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)


def test_kiri_engine_is_turned_on_after_install_and_when_off_again(tmp_path, server, state_dir):
    """The Kiri package leaves its engine off (Debian 13 VM, Kiri 0.3.3): setup turns it on and waits for it."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert ["systemctl", "enable", "--now", "kiri.service"] in server.ran
    assert "engine on" in by["kiri"]["line"]
    server.kiri_on = False  # someone turned it off
    (server.root / serversetup.KIRI_SOCKET.lstrip("/")).unlink()
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert by["kiri"]["outcome"] == "changed" and "engine turned on" in by["kiri"]["line"]


def test_apparmor_tools_come_with_kiri_where_the_kernel_has_apparmor_on(tmp_path, server, state_dir):
    """Found on the end-to-end walk: a small Ubuntu 24.04 image has AppArmor on but no apparmor_parser, and Kiri then
    starts no container."""
    ff, st = _ff(tmp_path), store.FileStore(tmp_path / "store")
    apt = ["apt-get", "install", "-y", "--no-install-recommends", "apparmor"]
    _setup(ff, server, st, state_dir)
    assert apt not in server.ran  # the kernel has it off: nothing to add
    on = server.root / serversetup.APPARMOR_ON.lstrip("/")
    on.parent.mkdir(parents=True)
    on.write_text("Y\n")
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert by["kiri"]["outcome"] == "changed" and "AppArmor's tools installed" in by["kiri"]["line"]
    assert server.ran.index(["systemctl", "try-restart", "kiri.service"]) > server.ran.index(apt)
    assert server.ran[server.ran.index(apt) - 1] == ["apt-get", "update", "-q"]  # lists first
    server.ran.clear()
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert by["kiri"]["outcome"] == "ok" and apt not in server.ran


def test_kiri_engine_that_never_starts_is_refused(tmp_path, server):
    paths = serversetup.Paths(server.root)
    server.run = lambda argv, check=True, env=None: subprocess.CompletedProcess(argv, 0, "", "")
    with pytest.raises(Refused, match="did not start within 60 s"):
        serversetup.kiri_engine(server, paths)


def test_binary_key_goes_into_the_store_as_hex_and_comes_back_as_the_same_bytes(tmp_path, server, state_dir):
    """publish's app-env.key is 32 raw bytes (found on a Debian 13 VM: saving it stopped setup)."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    raw = bytes(range(0xBB, 0xBB + 32))
    etc = server.root / "etc/orch-publish"
    etc.mkdir(parents=True)
    (etc / "app-env.key").write_bytes(raw)
    _setup(ff, server, st, state_dir)
    assert st.get("kunde-x/publish/app-env.key") == "hex:" + raw.hex()

    rebuilt = FakeServer(tmp_path / "root2")  # a new server: the key comes back from the store before install
    paths = serversetup.Paths(rebuilt.root)
    assert (
        serversetup.restore_keys(ff, "publish", st, paths) == 3
    )  # admin-token, app-env.key and app-backup.key
    assert (rebuilt.root / "etc/orch-publish/app-env.key").read_bytes() == raw


def test_publish_keys_are_made_raw_before_install_so_every_release_reads_them(tmp_path, server, state_dir):
    """A newer install.sh writes these keys as text, which publish 0.3.2 refused ("exactly 32 random bytes")."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    _setup(ff, server, st, state_dir)
    etc = server.root / "etc/orch-publish"
    made = {n: (etc / n).read_bytes() for n in ("app-env.key", "app-backup.key")}
    assert [len(v) for v in made.values()] == [32, 32] and len(set(made.values())) == 2
    for name, raw in made.items():
        assert serversetup.key_bytes(st.get(f"kunde-x/publish/{name}")) == raw
    serversetup.make_keys("publish", serversetup.Paths(server.root))  # never replaced
    assert {n: (etc / n).read_bytes() for n in made} == made


def test_every_key_of_relay_and_publish_comes_back_byte_for_byte(tmp_path, server, state_dir):
    """Setup with roles relay and publish: every key file, text or raw bytes, goes into the store and comes back."""
    ff = _ff(tmp_path, roles=["relay", "publish"])
    st = store.FileStore(tmp_path / "store")
    keys = {
        ("relay", "master.key"): bytes(range(256))[::-1][:48],  # raw bytes, starts with 0xff
        ("relay", "admin-token"): b"relay-token\n",
        ("publish", "admin-token"): b"publish-token",
        ("publish", "app-env.key"): bytes(range(0xBB, 0xBB + 32)),  # the Debian 13 VM's first byte
        ("publish", "app-backup.key"): b"0a" * 32,  # the text form of a newer install.sh
    }
    for (role, name), raw in keys.items():
        etc = server.root / f"etc/orch-{role}"
        etc.mkdir(parents=True, exist_ok=True)
        (etc / name).write_bytes(raw)
    _setup(ff, server, st, state_dir)

    rebuilt = FakeServer(tmp_path / "root2")
    paths = serversetup.Paths(rebuilt.root)
    for role in ("relay", "publish"):
        assert serversetup.restore_keys(ff, role, st, paths) == len(serversetup.SECRETS[role])
    for (role, name), raw in keys.items():
        assert (rebuilt.root / f"etc/orch-{role}" / name).read_bytes() == raw, (role, name)
    assert {k for k in keys} == {(r, n) for r, names in serversetup.SECRETS.items() for n in names}


def test_key_text_round_trip():
    for raw in (b"plain-token\n", b"\xbb\x00\xff" * 11, b"hex:looks-like-ours"):
        assert serversetup.key_bytes(serversetup.key_text(raw)) == raw
    assert serversetup.key_text(b"abc") == "abc"
    with pytest.raises(Refused, match="not hex"):
        serversetup.key_bytes("hex:zz")


def test_caddy_files_are_readable_by_caddy_under_a_strict_umask(tmp_path, server, state_dir):
    """First boot runs under umask 077; Caddy reads its files as its own user."""
    ff = _ff(tmp_path)
    old = os.umask(0o077)
    try:
        _setup(ff, server, store.FileStore(tmp_path / "store"), state_dir)
        assert os.umask(0o077) == 0o077  # setup put the caller's umask back
    finally:
        os.umask(old)
    for p in ("etc/caddy/Caddyfile", "etc/caddy/orch/relay.caddy", "etc/caddy/orch/publish.caddy"):
        assert (server.root / p).stat().st_mode & 0o777 == 0o644, p
    assert (server.root / "etc/caddy/orch").stat().st_mode & 0o777 == 0o755


def test_kiri_routers_move_off_caddys_ports_once(tmp_path, server, state_dir):
    """Kiri 0.3.3 starts web routers on 127.0.0.1:80 and :443 (Debian 13 VM: Caddy could not start)."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert server.routers == serversetup.KIRI_ROUTER_PORTS
    assert "moved off ports 80 and 443" in by["kiri"]["line"]
    server.ran.clear()
    by = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert by["kiri"]["outcome"] == "ok"
    assert not any(a[:3] == ["kiri", "domains", "set"] for a in server.ran)


def test_kiri_routers_that_cannot_be_read_are_refused(tmp_path, server):
    server.run = lambda argv, check=True, env=None: subprocess.CompletedProcess(argv, 1, "", "not running")
    with pytest.raises(Refused, match="Kiri's web routers"):
        serversetup.kiri_routers(server)


def test_caddy_gets_a_restart_rule_once(tmp_path, server, state_dir):
    """After a reboot of a slow walk VM Caddy's start timed out and it never came back (ORCH-4486)."""
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    _setup(ff, server, st, state_dir)
    dropin = server.root / serversetup.CADDY_DROPIN.lstrip("/")
    text = dropin.read_text()
    assert "Restart=on-failure" in text and "TimeoutStartSec=300" in text
    assert dropin.stat().st_mode & 0o777 == 0o644
    assert ["systemctl", "daemon-reload"] in server.ran
    server.ran.clear()
    again = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert again["caddy"]["outcome"] == "ok" and ["systemctl", "daemon-reload"] not in server.ran
    dropin.unlink()  # a server set up before this rule gets it on the next run
    again = {x["step"]: x for x in _setup(ff, server, st, state_dir)}
    assert (
        again["caddy"]["outcome"] == "changed" and "restarts after a failed start" in again["caddy"]["line"]
    )


def test_an_upgrade_restarts_the_running_service_a_first_install_does_not(tmp_path, server, state_dir):
    ff = _ff(tmp_path)
    st = store.FileStore(tmp_path / "store")
    _setup(ff, server, st, state_dir)
    restart = ["systemctl", "restart", "orch-relay"]
    assert restart not in server.ran
    ff.data["releases"]["relay"]["version"] = "9.9.9"
    _setup(ff, server, st, state_dir)
    install = next(i for i, a in enumerate(server.ran) if a[0] == "sh" and "orch-relay-9.9.9" in a[2])
    assert server.ran.index(restart) > install


def test_ports_are_protected_before_the_first_service_and_know_every_service_after(
    tmp_path, server, state_dir
):
    _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)
    first = next(i for i, a in enumerate(server.ran) if a[:2] == ["nft", "-f"])
    assert first < next(i for i, a in enumerate(server.ran) if a[0] == "sh")
    for port, user in ((8103, "orch-relay"), (8102, "orch-publish"), (2019, "caddy")):
        assert f"tcp sport {port} meta skuid {{ 0, {server.uid_of(user)} }} accept" in server.nft


def test_the_settings_folder_of_a_service_belongs_to_root(tmp_path, server, state_dir):
    """Its env file is the environment of the root steps before the service starts."""
    _setup(_ff(tmp_path), server, store.FileStore(tmp_path / "store"), state_dir)
    for role in ("relay", "publish"):
        own = ["chown", f"root:orch-{role}", str(server.root / f"etc/orch-{role}")]
        install = next(i for i, a in enumerate(server.ran) if a[0] == "sh" and f"/{role}/" in a[1])
        assert server.ran.index(own) == install + 1
        assert (server.root / f"etc/systemd/system/orch-{role}.service.d/orch-fleet-ports.conf").is_file()

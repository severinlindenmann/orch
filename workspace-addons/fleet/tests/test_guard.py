"""The protections that stand on their own (security review ORCH-4873): who may answer on the service ports, who may
reach the admin and metadata addresses, that a firewall rollback cannot take them away and that SSH is never cut.
What the kernel makes of the table is proven on real machines by scripts/fleet-vm/walk.sh (its "guard" lines)."""

import re
import subprocess
from pathlib import Path

import pytest
from test_apply import FakeServer, _ff

from orch_fleet import apply, checks, firewall, guard, serversetup, store
from orch_fleet.fleetfile import Refused

UIDS = {"orch-relay": 991, "orch-publish": 992, "caddy": 993}


def _table(**kw):
    return guard.table(
        **{"private_if": "wt0", "public_if": "eth0", "uids": UIDS, "dashboards": {8421: 1000}, **kw}
    )


def _chain(text: str, name: str) -> list[str]:
    return [ln.strip() for ln in text.split(f"  chain {name} {{\n")[1].split("\n  }")[0].splitlines()]


def test_only_a_ports_own_user_or_root_answers_there():
    listen = _chain(_table(), "listen")
    for port, uid in {8103: 991, 8412: 991, 8102: 992, 8411: 992, 8410: 992, 2019: 993, 8421: 1000}.items():
        assert f"tcp sport {port} meta skuid {{ 0, {uid} }} accept" in listen
    last = "tcp sport { 2019, 8102, 8103, 8410, 8411, 8412, 8421 } drop"
    assert max(i for i, ln in enumerate(listen) if ln.endswith("accept")) < listen.index(last)
    # every packet that opens a connection: a listener's first answer and a connect out of the port to a waiting client
    assert _chain(_table(), "output")[1] == "tcp flags & syn == syn jump listen"


def test_every_port_of_the_services_is_covered():
    """A new port in the setup or firewall code must get its owner here too."""
    from orch_fleet.fleetfile import RESERVED_PORTS

    used = {*serversetup.SERVICE_PORT.values(), *(p for ps in firewall.ADMIN_PORTS.values() for p in ps)}
    assert used <= set(guard.LISTENERS)
    assert set(guard.LISTENERS) <= RESERVED_PORTS  # no workspace gets one as its dashboard port


def test_a_user_that_is_not_there_yet_leaves_its_port_to_root():
    listen = _chain(_table(uids={**UIDS, "orch-publish": None}, dashboards={8421: None}), "listen")
    assert (
        "tcp sport 8102 meta skuid { 0 } accept" in listen
        and "tcp sport 8421 meta skuid { 0 } accept" in listen
    )


def test_workspace_users_reach_no_admin_port_metadata_or_app():
    out = _chain(_table(), "output")
    assert "tcp dport { 8410, 8411, 8412 } meta skuid != { 0, 991, 992 } reject with tcp reset" in out
    assert 'oifname "lo" tcp dport 2019 meta skuid != { 0, 993 } reject with tcp reset' in out
    assert "ip daddr { 169.254.169.254, 100.100.100.200, 169.254.42.42 } jump metadata" in out
    v6 = "fd00:ec2::254, fd20:ce::254, fd00:c1::a9fe:a9fe, fd00:42::42, fe80::a9fe:a9fe"
    assert f"ip6 daddr {{ {v6} }} jump metadata" in out
    assert "ip daddr 10.213.0.0/16 ct state new meta skuid != { 0, 992 } reject" in out
    meta = _chain(_table(), "metadata")
    assert meta[0] == "meta skuid 0 accept" and meta[-1] == "reject"  # root only: the first sign-in is there


def test_only_root_reaches_kiris_web_routers():
    """Kiri's routers have no sign-in and pass a request on to any running app by its Host name, as root: a workspace
    user there would open another workspace's private app (security review ORCH-5960)."""
    out = _chain(_table(), "output")
    assert 'oifname "lo" tcp dport { 8490, 8491 } meta skuid != 0 reject with tcp reset' in out
    assert serversetup.KIRI_ROUTER_PORTS == (8490, 8491)  # where server setup puts them
    assert not any("accept" in ln for ln in out[1:])  # nothing before it lets a user through


def test_no_rule_can_ever_cut_ssh():
    """This table has no rollback, so nothing in it may drop SSH from the private network or the public side."""
    kiri = 'iifname "kiri0" tcp dport != { 80, 443 } fib daddr . iif type != local drop'
    assert kiri in _chain(
        _table(), "input"
    )  # a build container reaches Kiri's mirror, nothing else of the server
    for public in ("eth0", None):
        text = _table(public_if=public)
        inp = _chain(text, "input")
        assert inp[1] == 'iifname { "lo", "wt0" } accept'
        for ln in inp[2 : inp.index("ct state established,related accept")]:
            assert " 22" not in ln and "policy" not in ln
        for ln in inp[inp.index("ct state established,related accept") :]:
            assert ln.endswith("accept") or ln.startswith(('iifname "kiri0" ', "ip saddr 10.213.0.0/16 ")), ln
        assert text.count("policy accept;") == 3 and "policy drop" not in text
        # sshd's answers go out as root's or a login's: no rule names port 22, and only named ports are dropped
        assert not any(re.search(r"\b22\b", ln) for c in ("output", "listen") for ln in _chain(text, c))


@pytest.fixture
def srv(tmp_path):
    return FakeServer(tmp_path / "root")


def test_loaded_once_and_put_back_when_someone_changes_it(srv):
    paths = serversetup.Paths(srv.root)
    assert guard.ensure(_ff(), srv, paths) == "changed" and guard.standing(srv, paths)
    unit = srv.p(f"/etc/systemd/system/{guard.UNIT}").read_text()
    assert f"nft -f {guard.RULES}" in unit and "Before=sysinit.target" in unit and "ExecStop" not in unit
    flush = srv.p(
        guard.FLUSH_DROPIN
    ).read_text()  # nftables.service empties every table: ours comes right back
    assert all(
        f"{x}=-/usr/sbin/nft -f {guard.RULES}" in flush
        for x in ("ExecStartPost", "ExecReload", "ExecStopPost")
    )
    assert ["systemctl", "enable", guard.UNIT] in srv.ran
    srv.ran.clear()
    assert guard.ensure(_ff(), srv, paths) == "ok" and not any(a[:2] == ["nft", "-f"] for a in srv.ran)
    srv.nft = srv.nft.replace("drop", "accept", 1)
    assert not guard.standing(srv, paths)
    assert guard.ensure(_ff(), srv, paths) == "changed" and guard.standing(srv, paths)
    srv.nft = None  # gone, as after nft flush ruleset
    assert not guard.standing(srv, paths) and guard.ensure(_ff(), srv, paths) == "changed"


def _apply(srv, tmp_path, state_dir, ff):
    ff.server["roles"] = ["workspaces"]
    st = store.FileStore(tmp_path / "store")
    st.put("model-key-kunde-a", "sk-test-a")
    st.put("model-key-kunde-b", "sk-test-b")
    steps = serversetup.Steps(None, out=None)
    for w in ff.data["workspaces"]:
        w.pop("dashboard", None)
    return apply.workspaces(
        ff, srv, st, serversetup.Paths(srv.root), steps, state_dir, Path("/opt/orch/bin/orch")
    )


@pytest.mark.parametrize("firewall_state", ["not confirmed", "rolled back", "off in the file"])
def test_apply_protects_before_it_makes_a_user_whatever_the_firewall_does(
    srv, tmp_path, state_dir, firewall_state
):
    ff = _ff()
    state_dir.mkdir(mode=0o700, exist_ok=True)
    if firewall_state == "rolled back":
        (state_dir / "firewall-rolled-back").write_text("2026-12-22T16:11:07Z\n")
    if firewall_state == "off in the file":
        ff.server["firewall"]["enabled"] = False
    assert _apply(srv, tmp_path, state_dir, ff) == []
    first = next(i for i, a in enumerate(srv.ran) if a[0] == "useradd")
    assert any(a[:2] == ["nft", "-f"] for a in srv.ran[:first])
    assert "ip daddr { 169.254.169.254, " in srv.nft


def test_apply_makes_no_user_when_the_protection_does_not_load(srv, tmp_path, state_dir):
    real = srv.run
    srv.run = lambda argv, **k: (
        subprocess.CompletedProcess(argv, 0, "", "") if argv[0] == "nft" else real(argv, **k)
    )
    with pytest.raises(Refused, match="port protection did not load"):
        _apply(srv, tmp_path, state_dir, _ff())
    assert not srv.users


def test_the_dashboard_port_belongs_to_its_user(srv):
    paths = serversetup.Paths(srv.root)
    ff = _ff()
    guard.ensure(ff, srv, paths)
    assert "tcp sport 8421 meta skuid { 0 } accept" in srv.nft
    srv.users.add("kunde-a")
    assert guard.ensure(ff, srv, paths) == "changed"
    assert "tcp sport 8421 meta skuid { 0, 1000 } accept" in srv.nft


class Owners:
    def user_exists(self, u):
        return True

    def uid_of(self, u):
        return UIDS[u]

    def sleep(self, s):
        pass


def _proc(tmp_path, held):
    """A /proc with one listener per port: port -> (pid, uid)."""
    rows = ["  sl  local_address rem_address   st tx rx tr tm retr uid timeout inode"]
    for port, (pid, uid) in held.items():
        rows.append(f"0: 0100007F:{port:04X} 00000000:0000 0A 0:0 0:0 0 {uid} 0 {pid * 10} 1")
        (tmp_path / str(pid) / "fd").mkdir(parents=True)
        (tmp_path / str(pid) / "fd" / "3").symlink_to(f"socket:[{pid * 10}]")
        (tmp_path / str(pid) / "status").write_text(f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        (tmp_path / str(pid) / "comm").write_text('x",pid=77,fd=1')  # a name can say anything
    rows.append(
        f"9: 0100007F:{8103:04X} 0100007F:9999 01 0:0 0:0 0 1000 0 999 1"
    )  # a connection, no listener
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "tcp").write_text("\n".join(rows) + "\n")
    return tmp_path


def test_a_service_gets_its_port_back_from_another_user(tmp_path):
    held = {
        8103: (50, 1000),
        8412: (51, 991),
        8102: (52, 1000),
        2019: (53, 0),
        checks.TARGET_HOST_PORT: (60, 1000),
    }
    proc, killed = _proc(tmp_path, held), []
    victim = proc / "70"  # another user's program that was handed the socket: root must not end it
    (victim / "fd").mkdir(parents=True)
    (victim / "fd" / "9").symlink_to("socket:[500]")
    (victim / "status").write_text("Name:\ty\nUid:\t1001\t1001\t1001\t1001\n")
    kill = lambda pid, sig: killed.append(pid)
    assert guard.free(Owners(), [8103, 8412, 2019], proc, kill) == [8103]
    assert killed == [50]  # not the service's own, not root's, not a port nobody asked about
    assert guard.free(Owners(), [checks.TARGET_HOST_PORT], proc, kill) == [checks.TARGET_HOST_PORT]


def test_relay_publish_and_caddy_free_their_ports_before_they_start(srv):
    paths = serversetup.Paths(srv.root)
    for role, ports in (("relay", "8103 8412"), ("publish", "8102 8410 8411")):
        assert (
            guard.service_dropin(srv, paths, role) == "changed"
            and guard.service_dropin(srv, paths, role) == "ok"
        )
        text = srv.p(f"/etc/systemd/system/orch-{role}.service.d/orch-fleet-ports.conf").read_text()
        assert (
            f"ExecStartPre=-+/opt/orch/fleet/current/venv/bin/python -P -m orch_fleet.guard {ports}\n" in text
        )
    assert serversetup.CADDY_DROPIN_TEXT.endswith("orch_fleet.guard 2019\n")

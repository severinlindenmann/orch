"""The firewall step with a fake ufw: rules, the SSH safety net, the rollback timer and confirm."""

import subprocess
from pathlib import Path

import pytest

from orch_fleet import firewall, fleetfile, serversetup
from orch_fleet.fleetfile import Refused

SAMPLE = Path(fleetfile.__file__).parent / "samples" / "fleet.yaml"
AFTER = "# after.rules\n*filter\n:ufw-after-input - [0:0]\n:ufw-after-output - [0:0]\nCOMMIT\n"
NOW = 1_800_000_000.0


def _ff(**fw):
    ff = fleetfile.parse(SAMPLE.read_text(), SAMPLE, lambda t: None)
    ff.data["servers"][0]["firewall"].update(fw)
    return ff


class FakeUfw:
    def __init__(self, root: Path, sshd="0.0.0.0:22", handshake=NOW - 10, fail_rule=None):
        self.root, self.sshd, self.handshake, self.fail_rule = root, sshd, handshake, fail_rule
        self.ran: list[list[str]] = []
        self.active = False
        self.added: list[list[str]] = []
        (root / "etc/ufw").mkdir(parents=True)
        (root / "etc/ufw/after.rules").write_text(AFTER)
        (root / "etc/ufw/user.rules").write_text("# before\n")

    def which(self, name):
        return True

    def sleep(self, s):
        pass

    def tcp_open(self, host, port):
        return self.sshd is not None

    def run(self, argv, check=True, env=None):
        self.ran.append(list(argv))
        out, rc = "", 0
        if argv[:3] == ["ip", "route", "show"]:
            out = "default via 10.0.0.1 dev eth0 proto dhcp"
        elif argv[:2] == ["ip", "-4"]:
            out = "9: kiri0 inet 10.213.0.1/16 scope global kiri0" if argv[-1] == "kiri0" else ""
        elif argv[:2] == ["wg", "show"]:
            out = (
                "51820"
                if argv[-1] == "listen-port"
                else (f"peerkey\t{int(self.handshake)}" if self.handshake else "")
            )
        elif argv[0] == "ss":
            out = f"LISTEN 0 128 {self.sshd} 0.0.0.0:*" if self.sshd else ""
        elif argv[:2] == ["ufw", "status"]:
            out = "Status: active" if self.active else "Status: inactive"
        elif argv[:3] == ["ufw", "show", "added"]:
            out = "\n".join(f"ufw {firewall._sh(r)} comment 'orch-fleet'" for r in self.added)
        elif argv[:2] == ["ufw", "--force"]:
            self.active = argv[2] == "enable"
        elif argv[:2] == ["ufw", "delete"]:
            self.added.remove(argv[2:])
        elif argv[0] == "ufw" and argv[-2:] == ["comment", "orch-fleet"]:
            r = argv[1:-2]
            if r == self.fail_rule:
                rc = 1
            elif r in self.added:
                out = "Skipping adding existing rule"
            else:
                self.added.append(r)
                out = "Rule added"
        if check and rc:
            raise subprocess.CalledProcessError(rc, argv)
        return subprocess.CompletedProcess(argv, rc, out, "")


@pytest.fixture
def fw(tmp_path):
    return FakeUfw(tmp_path / "root")


def _apply(ff, sysm, state_dir, ip="100.64.0.7"):
    steps = serversetup.Steps(None, out=None)
    firewall.apply(ff, sysm, serversetup.Paths(sysm.root), steps, ip, state_dir, clock=lambda: NOW)
    return steps.lines


def test_rules_ssh_first_private_port_and_kiri_denies_before_allow():
    rules = firewall.rules(_ff(), "eth0", "10.213.0.1", 51820)
    assert rules[0] == ["allow", "in", "on", "wt0", "to", "any", "port", "22", "proto", "tcp"]
    assert ["allow", "22/tcp"] not in rules  # keep_public_ssh false in the sample
    assert ["allow", "51820/udp"] in rules
    assert ["allow", "in", "on", "wt0", "to", "any", "port", "8412", "proto", "tcp"] in rules
    assert [
        "allow",
        "in",
        "on",
        "wt0",
        "to",
        "any",
        "port",
        "8421",
        "proto",
        "tcp",
    ] in rules  # kunde-a dashboard
    deny = rules.index(["route", "deny", "in", "on", "kiri0", "to", "100.64.0.0/10"])
    assert deny < rules.index(["route", "allow", "in", "on", "kiri0", "out", "on", "eth0"])
    assert ["allow", "22/tcp"] in firewall.rules(_ff(keep_public_ssh=True), "eth0", None, 51820)


def test_owner_block_goes_before_commit_and_is_replaced():
    block = firewall.owner_block(_ff(), "100.64.0.7")
    assert "--dports 8412,8411,8410" in block and "--uid-owner orch-publish -j RETURN" in block
    assert "-d 169.254.169.254 -j orch-fleet-owner" in block
    once = firewall.with_block(AFTER, block)
    assert once.index(firewall.BLOCK_BEGIN) < once.index("COMMIT")
    assert firewall.with_block(once, block) == once


def test_apply_confirms_when_the_private_network_works(fw, state_dir):
    lines = _apply(_ff(), fw, state_dir)
    assert fw.active and lines[-1]["outcome"] == "changed" and "so it stays" in lines[-1]["line"]
    assert not firewall.armed(serversetup.Paths(fw.root))  # confirmed: timer gone
    assert firewall.BLOCK_BEGIN in (fw.root / "etc/ufw/after.rules").read_text()
    assert (state_dir / "firewall-before" / "user.rules").read_text() == "# before\n"
    assert (state_dir / "firewall-before" / "was-active").read_text() == "no\n"
    fw.ran.clear()
    again = _apply(_ff(), fw, state_dir)
    assert again[-1]["outcome"] == "ok"
    assert not any(a[:2] == ["systemctl", "enable"] for a in fw.ran)


def test_no_handshake_leaves_the_rollback_armed(fw, state_dir):
    fw.handshake = NOW - 3600
    lines = _apply(_ff(), fw, state_dir)
    assert "orch fleet server confirm before" in lines[-1]["line"]
    paths = serversetup.Paths(fw.root)
    timer = (fw.root / f"etc/systemd/system/{firewall.UNIT}.timer").read_text()
    assert "Persistent=true" in timer and "OnBootSec=600" in timer
    assert "OnCalendar=2027-01-15 08:10:00 UTC" in timer  # NOW + 600 s
    script = (state_dir / "firewall-rollback.sh").read_text()
    assert "cp -p" in script and "ufw --force disable" in script  # ufw was off before
    assert ["systemctl", "enable", "--now", f"{firewall.UNIT}.timer"] in fw.ran
    assert firewall.confirm(fw, paths) == "changed" and not firewall.armed(paths)
    assert firewall.confirm(fw, paths) == "ok"


@pytest.mark.parametrize(
    ("ip", "sshd", "msg"),
    [(None, "0.0.0.0:22", "wt0 has no address"), ("100.64.0.7", "203.0.113.5:22", "does not listen")],
)
def test_a_rule_set_that_would_cut_ssh_is_refused(fw, state_dir, ip, sshd, msg):
    fw.sshd = sshd
    with pytest.raises(Refused, match=f"would cut SSH: .*{msg}"):
        _apply(_ff(), fw, state_dir, ip=ip)
    assert not fw.added and not fw.active and not firewall.armed(serversetup.Paths(fw.root))


def test_keep_public_ssh_allows_without_private_address(fw, state_dir):
    _apply(_ff(keep_public_ssh=True), fw, state_dir, ip=None)
    assert ["allow", "22/tcp"] in fw.added


def test_failed_rule_stops_with_rollback_armed(fw, state_dir):
    fw.fail_rule = ["allow", "80/tcp"]
    with pytest.raises(Refused, match=r"rule \d+ of \d+ failed: ufw allow 80/tcp"):
        _apply(_ff(), fw, state_dir)
    assert not fw.active and firewall.armed(serversetup.Paths(fw.root))
    assert ["allow", "443/tcp"] not in fw.added  # stopped at the first failure


def test_only_own_rules_that_left_the_file_are_removed(fw, state_dir):
    _apply(_ff(keep_public_ssh=True), fw, state_dir)
    _apply(_ff(keep_public_ssh=False), fw, state_dir)
    assert ["allow", "22/tcp"] not in fw.added
    assert ["ufw", "delete", "allow", "22/tcp"] in fw.ran


def test_firewall_off_in_the_file(fw, state_dir):
    assert _apply(_ff(enabled=False), fw, state_dir)[-1]["outcome"] == "skipped"
    assert not fw.ran

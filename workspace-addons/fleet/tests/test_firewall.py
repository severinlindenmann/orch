"""The firewall step with a fake ufw: rules, the owner block, the SSH safety net, the rollback timer and confirm."""

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orch_fleet import cli, firewall, fleetfile, serversetup
from orch_fleet.fleetfile import Refused

SAMPLE = Path(fleetfile.__file__).parent / "samples" / "fleet.yaml"
BEFORE4 = ("*filter\n:ufw-before-input - [0:0]\n:ufw-before-output - [0:0]\n-A ufw-before-input -i lo -j ACCEPT\n"
           "-A ufw-before-output -o lo -j ACCEPT\nCOMMIT\n")  # fmt: skip
BEFORE6 = BEFORE4.replace("ufw-", "ufw6-")
NOW = 1_800_000_000.0
UIDS = [0, 991, 992]


def _ff(**fw):
    ff = fleetfile.parse(SAMPLE.read_text(), SAMPLE, lambda t: None)
    ff.data["servers"][0]["firewall"].update(fw)
    return ff


class FakeUfw:
    """ufw, wg, ss and systemctl as far as the firewall step uses them; the clock moves on sleep."""

    def __init__(self, root: Path, sshd="0.0.0.0:22", handshake_after=5, fail_rule=None):
        self.root, self.sshd, self.fail_rule = root, sshd, fail_rule
        self.handshake_after = handshake_after  # seconds after a reload a peer shakes hands; None = never
        self.t = NOW
        self.reloaded_at = None
        self.ran: list[list[str]] = []
        self.active = False
        self.added: list[list[str]] = []
        self.foreign: list[list[str]] = []  # added by someone else, without our comment
        self.timer_starts = True
        (root / "etc/ufw").mkdir(parents=True)
        (root / "etc/default").mkdir(parents=True)
        (root / "etc/ufw/before.rules").write_text(BEFORE4)
        (root / "etc/ufw/before6.rules").write_text(BEFORE6)
        (root / "etc/ufw/user.rules").write_text("# before\n")
        (root / "etc/default/ufw").write_text('IPV6=no\nDEFAULT_INPUT_POLICY="DROP"\n')

    def clock(self):
        return self.t

    def which(self, name):
        return True

    def sleep(self, s):
        self.t += s

    def run(self, argv, check=True, env=None):
        self.ran.append(list(argv))
        out, rc = "", 0
        if argv[:3] == ["ip", "route", "show"]:
            out = "default via 10.0.0.1 dev eth0 proto dhcp"
        elif argv[:2] == ["ip", "-4"]:
            out = "9: kiri0 inet 10.213.0.1/16 scope global kiri0" if argv[-1] == "kiri0" else ""
        elif argv[:2] == ["wg", "show"] and argv[-1] == "listen-port":
            out = "51820"
        elif argv[:2] == ["wg", "show"]:
            seen = self.reloaded_at is not None and self.handshake_after is not None
            stamp = (
                self.reloaded_at + self.handshake_after if seen else NOW - 30
            )  # an old one before the change
            out = f"peerkey\t{int(stamp)}" if stamp <= self.t else f"peerkey\t{int(NOW - 30)}"
        elif argv[0] == "ss":
            out = f"LISTEN 0 128 {self.sshd} 0.0.0.0:*" if self.sshd else ""
        elif argv[:2] == ["systemctl", "is-active"]:
            out = "active" if self.timer_starts else "inactive"
        elif argv[:2] == ["ufw", "status"]:
            out = "Status: active" if self.active else "Status: inactive"
            if self.active and argv[2:] == ["verbose"]:
                out += "\n" + firewall.DEFAULTS
        elif argv[:3] == ["ufw", "show", "added"]:
            out = "ufw allow OpenSSH\n" + "\n".join(
                f"ufw {firewall._sh(r)}" + ("" if r in self.foreign else " comment 'orch-fleet'")
                for r in self.added
            )
        elif argv[:3] == ["ufw", "--force", "enable"] or argv[:2] == ["ufw", "reload"]:
            self.active, self.reloaded_at = True, self.t
        elif argv[:3] == ["ufw", "--force", "delete"]:
            if argv[3:] in self.added:
                self.added.remove(argv[3:])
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
    firewall.apply(ff, sysm, serversetup.Paths(sysm.root), steps, ip, state_dir, clock=sysm.clock, uids=UIDS)
    return steps.lines


def test_rules_ssh_first_private_port_and_kiri_denies_before_allow():
    rules = firewall.rules(_ff(), "eth0", "10.213.0.1", 51820)
    assert rules[0] == ["allow", "in", "on", "wt0", "to", "any", "port", "22", "proto", "tcp"]
    public_ssh = ["allow", "in", "on", "eth0", "to", "any", "port", "22", "proto", "tcp"]
    assert public_ssh not in rules and ["allow", "22/tcp"] not in rules  # keep_public_ssh false in the sample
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
    gw = rules.index(["allow", "in", "on", "kiri0", "to", "10.213.0.1", "proto", "tcp"])
    assert rules.index(["deny", "in", "on", "kiri0", "to", "any", "port", "8412", "proto", "tcp"]) < gw
    assert rules.index(["deny", "in", "on", "kiri0", "to", "any", "port", "22", "proto", "tcp"]) < gw
    deny = rules.index(["route", "deny", "in", "on", "kiri0", "to", "100.64.0.0/10"])
    assert deny < rules.index(
        ["route", "allow", "in", "on", "kiri0", "out", "on", "eth0", "from", "10.213.0.0/16"]
    )
    kept = firewall.rules(_ff(keep_public_ssh=True), "eth0", "10.213.0.1", 51820)
    assert (
        public_ssh in kept and ["allow", "22/tcp"] not in kept
    )  # public interface only: apps never reach SSH
    with pytest.raises(Refused, match="default network has no address"):
        firewall.rules(_ff(), "eth0", None, 51820)


def test_owner_block_stands_before_the_loopback_accept_and_is_replaced():
    decl, block = firewall.owner_lines(_ff(), "4", UIDS)
    assert "-A ufw-before-output -p tcp -m multiport --dports 8412,8411,8410 -j orch-fleet-owner" in block
    assert "-d 169.254.169.254 -j orch-fleet-owner" in block and "--uid-owner 992 -j RETURN" in block
    once = firewall.with_owner(BEFORE4, decl, block)
    assert once.index(":orch-fleet-owner") < once.index("-A orch-fleet-owner")
    assert once.index("-j orch-fleet-owner") < once.index(firewall.LO_ACCEPT)
    assert firewall.with_owner(once, decl, block) == once
    d6, b6 = firewall.owner_lines(_ff(), "6", UIDS)
    six = firewall.with_owner(BEFORE6, d6, b6)
    assert "-A ufw6-before-output -d fd00:ec2::254" in six
    assert six.index("orch-fleet-owner") < six.index(firewall.LO_ACCEPT6)


def test_apply_confirms_after_a_fresh_handshake(fw, state_dir):
    lines = _apply(_ff(), fw, state_dir)
    assert fw.active and lines[-1]["outcome"] == "changed" and "so it stays" in lines[-1]["line"]
    assert "another rule: ufw allow OpenSSH" in lines[-1]["line"]
    assert not firewall.armed(serversetup.Paths(fw.root))  # confirmed: timer gone
    assert "orch-fleet-owner" in (fw.root / "etc/ufw/before.rules").read_text()
    assert "IPV6=yes" in (fw.root / "etc/default/ufw").read_text()
    assert (state_dir / "firewall-before" / "user.rules").read_text() == "# before\n"
    assert (state_dir / "firewall-before" / "was-active").read_text() == "no\n"
    defaults = fw.ran.index(["ufw", "default", "deny", "incoming"])
    assert defaults > fw.ran.index(
        ["ufw", *firewall.rules(_ff(), "eth0", "10.213.0.1", 51820)[0], "comment", "orch-fleet"]
    )
    fw.ran.clear()
    again = _apply(_ff(), fw, state_dir)
    assert again[-1]["outcome"] == "ok"
    assert not any(a[:2] == ["systemctl", "enable"] or a[:2] == ["ufw", "reload"] for a in fw.ran)


def test_old_handshake_does_not_confirm(fw, state_dir):
    fw.handshake_after = None  # only the handshake from before the change
    lines = _apply(_ff(), fw, state_dir)
    assert "orch fleet server confirm before" in lines[-1]["line"]
    paths = serversetup.Paths(fw.root)
    timer = (fw.root / f"etc/systemd/system/{firewall.UNIT}.timer").read_text()
    assert "OnActiveSec=600" in timer and "OnBootSec" not in timer
    # a fixed end too: a daemon-reload starts OnActiveSec again (walk 22 Dec); it is the time the line promises
    end = next(ln for ln in timer.splitlines() if ln.startswith("OnCalendar="))
    assert end == time.strftime("OnCalendar=%Y-%m-%d %H:%M:%S UTC", time.gmtime(NOW + 600))
    assert f"confirm before {end.split()[1][:5]} UTC" in lines[-1]["line"]
    script = (state_dir / "firewall-rollback.sh").read_text()
    assert "cp -p" in script and "ufw --force disable" in script and "-X orch-fleet-owner" in script
    assert script.index("firewall-rolled-back") < script.index("cp -p")
    assert ["systemctl", "restart", f"{firewall.UNIT}.timer"] in fw.ran
    assert firewall.confirm(fw, paths) == "changed" and not firewall.armed(paths)
    assert firewall.confirm(fw, paths) == "ok"


@pytest.mark.parametrize("handshake_after", [100, None])
def test_a_timer_that_fired_during_the_wait_is_never_called_kept(fw, state_dir, handshake_after):
    """rollback_after may be shorter than the wait for a handshake: the old firewall is back by then (ORCH-4486)."""
    fw.handshake_after = handshake_after
    unit = fw.root / f"etc/systemd/system/{firewall.UNIT}.timer"

    def sleep(s):
        fw.t += s
        if fw.t >= NOW + 60 and unit.exists():  # what the rollback script does
            unit.unlink()
            (state_dir / "firewall-rolled-back").write_text("2026-12-21T08:27:00Z\n")

    fw.sleep = sleep
    with pytest.raises(Refused, match="old firewall came back"):
        _apply(_ff(rollback_after=60), fw, state_dir)


def test_a_second_run_keeps_the_first_save_while_unconfirmed(fw, state_dir):
    fw.handshake_after = None
    _apply(_ff(), fw, state_dir)
    _apply(_ff(keep_public_ssh=True), fw, state_dir)
    assert (
        state_dir / "firewall-before" / "was-active"
    ).read_text() == "no\n"  # still the firewall before run 1
    assert (state_dir / "firewall-before" / "user.rules").read_text() == "# before\n"


def test_timer_that_does_not_start_stops_before_the_firewall(fw, state_dir):
    fw.timer_starts = False
    with pytest.raises(Refused, match="safety timer did not start"):
        _apply(_ff(), fw, state_dir)
    assert not fw.added and not fw.active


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
    assert ["allow", "in", "on", "eth0", "to", "any", "port", "22", "proto", "tcp"] in fw.added


def test_failed_rule_stops_with_rollback_armed(fw, state_dir):
    fw.fail_rule = ["allow", "80/tcp"]
    with pytest.raises(Refused, match=r"rule \d+ of \d+ failed: ufw allow 80/tcp"):
        _apply(_ff(), fw, state_dir)
    assert not fw.active and firewall.armed(serversetup.Paths(fw.root))
    assert ["allow", "443/tcp"] not in fw.added  # stopped at the first failure
    assert ["ufw", "default", "deny", "incoming"] not in fw.ran


def test_only_own_rules_that_left_the_file_are_removed(fw, state_dir):
    fw.added.append(["allow", "51820/udp"])  # someone else's identical rule: never ours
    fw.foreign.append(["allow", "51820/udp"])
    _apply(_ff(keep_public_ssh=True), fw, state_dir)
    _apply(_ff(keep_public_ssh=False, private_udp_port=51821), fw, state_dir)
    assert [
        "ufw",
        "--force",
        "delete",
        *["allow", "in", "on", "eth0", "to", "any", "port", "22", "proto", "tcp"],
    ] in fw.ran
    assert ["allow", "51820/udp"] in fw.added


def test_udp_port_unknown_is_refused(fw, state_dir):
    fw.run_orig = fw.run
    fw.run = lambda argv, check=True, env=None: (
        subprocess.CompletedProcess(argv, 1, "", "")
        if argv[-1] == "listen-port"
        else fw.run_orig(argv, check, env)
    )
    with pytest.raises(Refused, match="firewall.private_udp_port"):
        _apply(_ff(), fw, state_dir)


def test_firewall_off_in_the_file(fw, state_dir):
    assert _apply(_ff(enabled=False), fw, state_dir)[-1]["outcome"] == "skipped"
    assert not fw.ran


def test_a_rule_removed_by_hand_is_put_back(fw, state_dir):
    _apply(_ff(), fw, state_dir)
    fw.added.remove(["allow", "80/tcp"])
    lines = _apply(_ff(), fw, state_dir)
    assert lines[-1]["outcome"] == "changed" and ["allow", "80/tcp"] in fw.added


def test_a_new_rule_lands_in_its_place_not_at_the_end(fw, state_dir):
    """A new dashboard port: its kiri0 deny must stand before the gateway allow, so the rules after it are re-added."""
    _apply(_ff(), fw, state_dir)
    ff = _ff()
    ff.data["workspaces"][1]["dashboard"] = {"port": 8422}
    _apply(ff, fw, state_dir)
    want = firewall.rules(ff, "eth0", "10.213.0.1", 51820)
    assert [r for r in fw.added if r in want] == want
    assert fw.added[0][:4] == ["allow", "in", "on", "wt0"]  # SSH never taken away
    assert [
        "ufw",
        "--force",
        "delete",
        "allow",
        "in",
        "on",
        "wt0",
        "to",
        "any",
        "port",
        "22",
        "proto",
        "tcp",
    ] not in fw.ran


def test_kiri_gateway_from_kiri_when_kiri0_is_not_made_yet(tmp_path):
    # Kiri 0.3.3 on a fresh harness VM (ORCH-4481): no kiri0 bridge until a container uses the default network
    sysm = FakeUfw(tmp_path)
    assert firewall.kiri_gateway(sysm) == "10.213.0.1"  # kiri0 has an address: that one

    class NoBridgeYet(FakeUfw):
        answer = SimpleNamespace(returncode=0, stdout="172.17.0.1\n", stderr="")

        def run(self, argv, check=True, env=None):
            if argv[:2] == ["ip", "-4"]:
                return SimpleNamespace(returncode=1, stdout="", stderr="Device does not exist")
            if argv[:3] == ["kiri", "network", "inspect"]:
                return self.answer
            return super().run(argv, check=check, env=env)

    (tmp_path / "b").mkdir()
    fresh = NoBridgeYet(tmp_path / "b")
    assert firewall.kiri_gateway(fresh) == "172.17.0.1"
    fresh.answer = SimpleNamespace(returncode=0, stdout="999.9.9.9\n", stderr="")
    assert firewall.kiri_gateway(fresh) is None  # not an address
    fresh.answer = SimpleNamespace(returncode=1, stdout="", stderr="no such network")
    assert firewall.kiri_gateway(fresh) is None  # rules() then refuses with its plain message


@pytest.mark.parametrize("confirmed", ["ok", "changed"])
def test_a_confirm_after_the_rollback_says_the_old_firewall_is_back(
    state_dir, monkeypatch, capsys, confirmed
):
    """The timer can be first, also in the seconds while its script still runs: never "The firewall change stays"."""
    monkeypatch.setattr(firewall, "confirm", lambda sysm, paths: confirmed)
    assert cli.main(["server", "confirm"]) == 0
    state_dir.mkdir(exist_ok=True)
    (state_dir / "firewall-rolled-back").write_text("2026-12-22T16:11:07Z\n")
    capsys.readouterr()
    assert cli.main(["server", "confirm"]) == 1
    assert "already back" in capsys.readouterr().out

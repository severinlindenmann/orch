"""The server checks with a fake Kiri, ss and runuser: what they try, and that a broken setup fails each one."""

import json
import subprocess
from pathlib import Path

import pytest

from orch_fleet import checks, fleetfile, guard, pinned, serversetup

SAMPLE = Path(fleetfile.__file__).parent / "samples" / "fleet.yaml"
PRIV = "100.64.0.7"


def _ff():
    return fleetfile.parse(SAMPLE.read_text(), SAMPLE, lambda t: None)


class FakeHost:
    def __init__(self):
        self.ran: list[list[str]] = []
        self.image = True
        self.nets: set[str] = set()
        self.open_from_app: set[str] = set()  # "host:port" an app reaches (a broken firewall)
        self.app_ipv6: list[str] = []
        self.listen = [f"{PRIV}:8412", f"{PRIV}:8411", f"{PRIV}:8410", "127.0.0.1:8103", "127.0.0.1:8102"]
        self.public_admin = 404
        self.users = {"kunde-a", "kunde-b"}
        self.user_reaches: set[str] = set()
        self.user_extra = ""
        self.target_answers = True
        self.target_ip = "10.213.255.242"

    def sleep(self, s):
        pass

    def user_exists(self, name):
        return name in self.users

    def http_status(self, url, host=None):
        if f":{checks.TARGET_HOST_PORT}/" in url:
            return 200 if self.target_answers else None
        return self.public_admin

    def _probe(self, want: dict, reach: set[str], ipv6: list[str]) -> str:
        opened = [f"{h}:{p}" for h, p in want.get("connect", []) if f"{h}:{p}" in reach]
        readable = [d for d in want.get("shut", []) if d in reach]
        return "some log line\n" + json.dumps({"open": opened, "ipv6": ipv6, "readable": readable})

    def run(self, argv, check=True, env=None, cwd=None):
        self.ran.append(list(argv))
        out, rc = "", 0
        if argv[:3] == ["kiri", "image", "inspect"]:
            rc = 0 if self.image else 1
        elif argv[:3] == ["kiri", "network", "inspect"] and "-f" in argv:
            out = "10.213.255.225" if argv[-1].endswith("-a") else "10.213.255.241"
        elif argv[:3] == ["kiri", "network", "inspect"]:
            rc = 0 if argv[-1] in self.nets else 1
        elif argv[:3] == ["kiri", "network", "create"]:
            self.nets.add(argv[-1])
        elif argv[:2] == ["kiri", "inspect"]:
            out = self.target_ip
        elif argv[:2] == ["kiri", "run"] and "-c" in argv:
            out = self._probe(json.loads(argv[-1]), self.open_from_app, self.app_ipv6)
        elif argv[0] == "ss":
            out = "\n".join(f"LISTEN 0 128 {a} 0.0.0.0:*" for a in self.listen)
        elif argv[0] == pinned.RUNUSER:
            assert argv[4:7] == ["/usr/bin/python3", "-I", "-S"] and env == {
                "PATH": "/usr/bin:/bin",
                "LANG": "C.UTF-8",
            }
            out = self._probe(json.loads(argv[-1]), self.user_reaches, []).split("\n", 1)[1] + self.user_extra
        if check and rc:
            raise subprocess.CalledProcessError(rc, argv)
        return subprocess.CompletedProcess(argv, rc, out, "")


@pytest.fixture(autouse=True)
def stands(monkeypatch):
    """The port protection stands (its own tests are in test_guard.py)."""
    state = {"ok": True}
    monkeypatch.setattr(guard, "standing", lambda sysm, paths: state["ok"])
    return state


@pytest.fixture
def host():
    return FakeHost()


def _all(host, state_dir):
    return checks.run(_ff(), host, PRIV, ["isolation", "admin", "users"], state_dir)


def test_good_setup_passes_every_check(host, state_dir):
    lines = _all(host, state_dir)
    assert all(x["ok"] for x in lines), lines
    assert {x["check"] for x in lines} >= {"isolation: apps reach nothing private", "admin: relay port 8412 private only",
                                          "users: kunde-a kept out"}  # fmt: skip
    probe = next(a for a in host.ran if a[:2] == ["kiri", "run"] and "-c" in a)
    tried = {f"{h}:{p}" for h, p in json.loads(probe[-1])["connect"]}
    assert {"10.213.255.242:8000", "169.254.169.254:80", f"{PRIV}:22", f"{PRIV}:8412", f"{PRIV}:8411",
            "10.213.255.225:8412"} <= tried  # fmt: skip
    assert "--pull" in probe and "never" in probe and checks.PROBE_IMAGE in probe
    assert ["kiri", "rm", "-f", checks.TARGET] == host.ran[-1][:4] or [
        "kiri",
        "rm",
        "-f",
        checks.TARGET,
    ] in host.ran
    rec = json.loads((state_dir / "check.json").read_text())
    assert rec["ok"] and rec["kinds"] == ["isolation", "admin", "users"]


@pytest.mark.parametrize(
    ("broken", "check"),
    [
        (lambda h: h.open_from_app.add("10.213.255.242:8000"), "isolation: apps reach nothing private"),
        (lambda h: h.open_from_app.add("169.254.169.254:80"), "isolation: apps reach nothing private"),
        (lambda h: h.open_from_app.add(f"{PRIV}:22"), "isolation: apps reach nothing private"),
        (lambda h: h.app_ipv6.append("2a01:4f8::1"), "isolation: no public IPv6 in apps"),
        (
            lambda h: setattr(h, "listen", ["0.0.0.0:8412", f"{PRIV}:8411", f"{PRIV}:8410"]),
            "admin: relay port 8412 private only",
        ),
        (lambda h: setattr(h, "public_admin", 200), "admin: relay public side has no admin page"),
        (lambda h: h.user_reaches.add(f"{PRIV}:8411"), "users: kunde-a kept out"),
        (lambda h: h.user_reaches.add("127.0.0.1:2019"), "users: kunde-a kept out"),
        (lambda h: h.user_reaches.add("127.0.0.1:8490"), "users: kunde-a kept out"),
        (lambda h: h.user_reaches.add("127.0.0.1:8491"), "users: kunde-a kept out"),
        (lambda h: h.user_reaches.add("::1:8490"), "users: kunde-a kept out"),
        (lambda h: h.user_reaches.add("::1:8491"), "users: kunde-a kept out"),
        (lambda h: setattr(h, "target_ip", ""), "isolation"),
        (lambda h: setattr(h, "target_answers", False), "isolation"),
        (lambda h: h.user_reaches.add("/home/kunde-a"), "users: kunde-b kept out"),
    ],
)
def test_each_check_fails_on_a_setup_broken_on_purpose(host, state_dir, broken, check):
    broken(host)
    lines = _all(host, state_dir)
    failed = [x["check"] for x in lines if not x["ok"]]
    assert check in failed and {f.split(":")[0] for f in failed} == {check.split(":")[0]}, lines
    assert not json.loads((state_dir / "check.json").read_text())["ok"]


def test_a_missing_port_protection_fails_the_user_check(host, state_dir, stands):
    stands["ok"] = False
    host.users = set()  # said also before the first workspace user is made
    lines = checks.run(_ff(), host, PRIV, ["users"], state_dir)
    assert [x["check"] for x in lines if not x["ok"]] == ["users: port protection"]


def test_missing_probe_image_fails_and_never_pulls(host, state_dir):
    host.image = False
    lines = checks.run(_ff(), host, PRIV, ["isolation"], state_dir)
    assert not lines[0]["ok"] and "probe image is missing" in lines[0]["line"]
    assert not any(a[:2] == ["kiri", "pull"] for a in host.ran)


def test_prepare_pulls_by_digest_once(host):
    assert checks.prepare(host) == "ok"
    host.image = False
    assert checks.prepare(host) == "changed"
    assert ["kiri", "pull", checks.PROBE_IMAGE] in host.ran
    assert "@sha256:" in checks.PROBE_IMAGE
    # publish deletes an app with a helper in this image: pulled now, not inside the first delete (ORCH-4486)
    assert ["kiri", "pull", checks.APP_IMAGE] in host.ran


def test_schedule_writes_the_publish_dropin_and_a_daily_timer(host, tmp_path):
    paths = serversetup.Paths(tmp_path)
    assert (
        checks.schedule(
            _ff(), host, paths, "/opt/orch/fleet/current/venv/bin/python", "/etc/orch-fleet/fleet.yaml"
        )
        == "changed"
    )
    dropin = (tmp_path / checks.DROPIN.lstrip("/")).read_text()
    assert "ExecStartPre=+/opt/orch/fleet/current/venv/bin/python -P -m orch_fleet server check" in dropin
    assert dropin.rstrip().endswith("isolation")
    assert "OnCalendar=daily" in (tmp_path / f"etc/systemd/system/{checks.TIMER}.timer").read_text()
    assert ["systemctl", "enable", "--now", f"{checks.TIMER}.timer"] in host.ran
    assert (
        checks.schedule(
            _ff(), host, paths, "/opt/orch/fleet/current/venv/bin/python", "/etc/orch-fleet/fleet.yaml"
        )
        == "ok"
    )


def test_the_probe_script_itself(tmp_path):
    """The probe runs as plain python: a refused connect stays shut, a folder it cannot list stays shut."""
    import socket
    import sys

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    shut = tmp_path / "shut"
    shut.mkdir(mode=0o000)
    try:
        want = {"connect": [["127.0.0.1", free]], "shut": [str(shut), str(tmp_path / "missing")]}
        out = subprocess.run(
            [sys.executable, "-c", checks.PROBE, json.dumps(want)], capture_output=True, text=True, check=True
        )
        got = json.loads(out.stdout)
        assert got["open"] == [] and got["readable"] == []
    finally:
        shut.chmod(0o700)


def test_extra_output_from_a_user_probe_counts_as_failed(host, state_dir):
    """A second line (something the user made print) never passes as a good answer."""
    host.user_extra = '\n{"open": [], "ipv6": [], "readable": []}'
    lines = checks.run(_ff(), host, PRIV, ["users"], state_dir)
    assert [x["check"] for x in lines if x["ok"]] == ["users: port protection"]


def test_the_app_image_is_the_one_publish_runs():
    """A new Python image in publish's runner must come here too, or the first app delete is slow again."""
    runner = Path(__file__).resolve().parents[3] / "publish" / "src" / "runner.rs"
    assert f'"{checks.APP_IMAGE}"' in runner.read_text(encoding="utf-8")

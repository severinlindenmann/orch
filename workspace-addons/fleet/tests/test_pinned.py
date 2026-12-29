import hashlib
import os
import signal
import stat
import subprocess
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from orch_fleet import pinned
from orch_fleet.fleetfile import Refused

COMMIT = "713bf75708af8d444568acc9259428605979e9df"
DATA = Path(__file__).parent / "data"


class FakeSystem(pinned.System):
    def __init__(self, files=None, arch="x86_64", head=COMMIT, enabled=()):
        self.files = dict(files or {})
        self._arch = arch
        self.head = head
        self.enabled = set(enabled)
        self.ran: list[list[str]] = []
        self.fetched: list[str] = []

    def arch(self):
        return self._arch

    def fetch(self, url, dest, max_bytes=pinned.MAX_DOWNLOAD):
        self.fetched.append(url)
        if url not in self.files:
            raise Refused(f"Could not download {url}")
        Path(dest).write_bytes(self.files[url])

    def run(self, argv, *, cwd=None, env=None, check=True):
        self.ran.append(list(argv))
        out = ""
        if argv[:2] == ["git", "init"]:
            Path(argv[-1]).mkdir(parents=True)
            (Path(argv[-1]) / "workspace-addons" / "usage").mkdir(parents=True)
        elif argv[-2:] == ["rev-parse", "HEAD"]:
            out = self.head + "\n"
        elif argv[:2] == ["uv", "sync"]:
            assert Path(env["UV_PYTHON_INSTALL_DIR"]).parent == Path(env["UV_PROJECT_ENVIRONMENT"]).parents[1]
            b = Path(env["UV_PROJECT_ENVIRONMENT"]) / "bin"
            b.mkdir(parents=True)
            (b / "orch").write_text("#!/bin/sh\n")
            os.chmod(b / "orch", 0o755)
        elif argv[:2] == ["systemctl", "is-enabled"]:
            out = "enabled\n" if argv[2] in self.enabled else "disabled\n"
        elif argv[:2] == ["systemctl", "disable"]:
            self.enabled.discard(argv[-1])
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


BIN = b"relay program bytes"
TAG = f"{pinned.RELEASES}/relay-v0.9.3/orch-relay-linux-x86_64"


def relay_files(listed=None, served=BIN):
    return {TAG: served, TAG + ".sha256": f"{listed or sha(BIN)}  orch-relay-linux-x86_64\n".encode()}


def test_binary_with_two_checksums(tmp_path):
    sysm = FakeSystem(relay_files())
    rel = {"version": "0.9.3", "sha256": {"x86_64": sha(BIN)}}
    dest, how = pinned.server_binary("relay", rel, sysm, tmp_path)
    assert how == "changed" and dest.read_bytes() == BIN and stat.S_IMODE(dest.stat().st_mode) == 0o600
    sysm.fetched.clear()
    assert pinned.server_binary("relay", rel, sysm, tmp_path)[1] == "ok" and sysm.fetched == []


def test_changed_asset_is_refused(tmp_path):
    sysm = FakeSystem(relay_files(served=b"something else"))
    with pytest.raises(Refused, match="was changed"):
        pinned.server_binary("relay", {"version": "0.9.3", "sha256": {"x86_64": sha(BIN)}}, sysm, tmp_path)
    assert not any(tmp_path.glob("relay-v*"))


def test_release_list_and_file_disagree(tmp_path):
    sysm = FakeSystem(relay_files(listed="a" * 64))
    with pytest.raises(Refused, match="differs from the release's own list"):
        pinned.server_binary("relay", {"version": "0.9.3", "sha256": {"x86_64": sha(BIN)}}, sysm, tmp_path)
    assert TAG not in sysm.fetched  # the program itself is not even downloaded


def test_no_pin_for_this_processor(tmp_path):
    with pytest.raises(Refused, match="aarch64"):
        pinned.server_binary(
            "relay",
            {"version": "0.9.3", "sha256": {"x86_64": sha(BIN)}},
            FakeSystem(arch="aarch64"),
            tmp_path,
        )


def test_kiri_from_its_sums_list(tmp_path):
    deb = b"kiri package"
    base = f"{pinned.KIRI_RELEASES}/v0.3.3"
    sums = f"{'b' * 64}  kiri_0.3.3_amd64.deb\n{sha(deb)}  kiri_0.3.3_arm64.deb\n".encode()
    sysm = FakeSystem({f"{base}/kiri_0.3.3_arm64.deb": deb, f"{base}/SHA256SUMS": sums}, arch="aarch64")
    dest, how = pinned.kiri_package({"version": "0.3.3", "sha256": {"aarch64": sha(deb)}}, sysm, tmp_path)
    assert how == "changed" and dest.name == "kiri_0.3.3_arm64.deb"
    with pytest.raises(Refused, match="lists no checksum"):
        pinned.kiri_package({"version": "0.3.3", "sha256": {"x86_64": "c" * 64}},
                            FakeSystem({f"{base}/SHA256SUMS": b"\n"}), tmp_path)  # fmt: skip


def test_orch_tool_from_checked_commit(tmp_path):
    sysm = FakeSystem()
    assert pinned.orch_tool(COMMIT, ["usage", "dashboard"], sysm, tmp_path) == "changed"
    dest = pinned.tool_dir(COMMIT, ["usage", "dashboard"], tmp_path)
    assert dest.name.startswith(COMMIT[:12] + "-")
    assert (dest / "venv" / "bin" / "orch").exists() and os.readlink(tmp_path / "current") == dest.name
    assert [
        "git",
        "-C",
        str(next(a for a in sysm.ran if a[:2] == ["git", "init"])[-1]),
        "rev-parse",
        "HEAD",
    ] in sysm.ran
    installs = [a for a in sysm.ran if a[:3] == ["uv", "pip", "install"]]
    assert (
        len(installs) == 2
    )  # dashboard has no folder in the fake source; usage: locked packages, then itself
    assert "--require-hashes" in installs[0] and installs[1][-2] == "--no-deps"
    assert installs[1][-1].endswith("workspace-addons/usage")
    assert any(a[:2] == ["uv", "export"] and "--frozen" in a for a in sysm.ran)
    assert stat.S_IMODE((dest / "venv" / "bin" / "orch").stat().st_mode) == 0o755
    assert stat.S_IMODE((dest / "installed").stat().st_mode) == 0o644
    sysm.ran.clear()
    assert pinned.orch_tool(COMMIT, ["dashboard", "usage"], sysm, tmp_path) == "ok" and sysm.ran == []
    assert pinned.orch_tool(COMMIT, ["usage"], sysm, tmp_path) == "changed"  # other add-ons: a new folder
    assert os.readlink(tmp_path / "current") == pinned.tool_dir(COMMIT, ["usage"], tmp_path).name
    assert dest.exists()  # the one in use is never changed


def test_orch_tool_wrong_head_installs_nothing(tmp_path):
    with pytest.raises(Refused, match="not at 713bf75708af"):
        pinned.orch_tool(COMMIT, [], FakeSystem(head="0" * 40), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_orch_tool_unknown_commit_says_what_to_check(tmp_path):
    class NoFetch(FakeSystem):
        def run(self, argv, **kw):
            if "fetch" in argv:
                return SimpleNamespace(returncode=128, stdout="", stderr="")
            return super().run(argv, **kw)

    with pytest.raises(Refused, match="could not be fetched .* Check releases.orch.commit"):
        pinned.orch_tool(COMMIT, [], NoFetch(), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_backup_before_upgrade(tmp_path, monkeypatch):
    etc = tmp_path / "etc-relay"
    etc.mkdir()
    (etc / "master.key").write_text("k")
    out = pinned.backup("relay", "0.9.2", tmp_path / "backups", (str(etc), str(tmp_path / "missing")))
    assert (
        stat.S_IMODE(out.stat().st_mode) == 0o600
        and stat.S_IMODE((tmp_path / "backups").stat().st_mode) == 0o700
    )
    with tarfile.open(out) as t:
        assert any(n.endswith("etc-relay/master.key") for n in t.getnames())
    monkeypatch.setattr(pinned, "installed_version", lambda s, sysm: "0.9.2")
    assert pinned.upgrade_needs_backup("relay", "0.9.3", FakeSystem()) == "0.9.2"
    assert pinned.upgrade_needs_backup("relay", "0.9.2", FakeSystem()) is None


def test_update_timers_off(tmp_path):
    sysm = FakeSystem(enabled={"orch-relay-update-check.timer"})
    assert pinned.update_policy(sysm) == "changed"
    assert ["systemctl", "disable", "--now", "orch-relay-update-check.timer"] in sysm.ran
    assert pinned.update_policy(sysm) == "ok"


def test_caddy_key_is_checked(tmp_path, monkeypatch):
    key = (DATA / "caddy-gpg.key").read_bytes()
    sysm = FakeSystem({pinned.CADDY_KEY_URL: key})
    keyring, sources = tmp_path / "caddy.gpg", tmp_path / "caddy.list"
    sysm.read = lambda p: Path(p).read_text() if Path(p).exists() else None
    assert pinned.caddy_source(sysm, keyring, sources) == "changed"
    assert pinned.key_fingerprint(keyring.read_bytes()) == pinned.CADDY_KEY_FINGERPRINT
    assert sources.read_text() == pinned.CADDY_REPO_LINE
    assert pinned.caddy_source(sysm, keyring, sources) == "ok"
    monkeypatch.setattr(pinned, "CADDY_KEY_FINGERPRINT", "0" * 40)
    keyring.unlink()
    with pytest.raises(Refused, match="not the one orch knows"):
        pinned.caddy_source(sysm, keyring, sources)
    assert not keyring.exists()


def test_userns(tmp_path):
    f = tmp_path / "userns"
    f.write_text("1\n")
    sysm = FakeSystem()
    sysm.read = lambda p: Path(p).read_text() if Path(p).exists() else None
    assert pinned.userns_restricted(sysm, f) is True
    f.write_text("0\n")
    assert pinned.userns_restricted(sysm, f) is False
    assert pinned.userns_restricted(sysm, tmp_path / "none") is False


def test_key_file_with_a_second_key_is_refused():
    key = pinned._armor_to_binary((DATA / "caddy-gpg.key").read_text())
    assert pinned.key_fingerprint(key) == pinned.CADDY_KEY_FINGERPRINT
    body = next(iter(pinned._packets(key)))[1]  # the primary key packet again, appended as a second key
    with pytest.raises(Refused, match="holds 2 keys"):
        pinned.key_fingerprint(key + bytes([0xC6, 255]) + len(body).to_bytes(4, "big") + body)
    with pytest.raises(Refused, match="cut off"):
        pinned.key_fingerprint(key + bytes([0xC6, 50, 1]))
    with pytest.raises(Refused, match="not a key file"):
        pinned.key_fingerprint(key + b"\x00")
    with pytest.raises(Refused, match="other than"):
        pinned.key_fingerprint(key + bytes([0xCB, 1, 0]))  # a literal data packet (tag 11)


def test_folders_made_for_the_shared_orch_are_0755_under_a_strict_umask(tmp_path):
    """A 0700 /opt/orch kept the relay service user from /opt/orch/bin/orch-relay (Debian 13 VM, first boot)."""
    old = os.umask(0o077)
    try:
        pinned._public_dirs(tmp_path / "opt" / "orch" / "fleet")
    finally:
        os.umask(old)
    for p in (tmp_path / "opt", tmp_path / "opt" / "orch", tmp_path / "opt" / "orch" / "fleet"):
        assert p.stat().st_mode & 0o777 == 0o755, p


def test_a_missing_program_is_an_answer_not_a_crash():
    # seen on a harness VM (ORCH-4481): no wireguard-tools, `wg show` crashed setup with FileNotFoundError
    sysm = pinned.System()
    r = sysm.run(["orch-fleet-no-such-program"], check=False)
    assert r.returncode == 127 and "orch-fleet-no-such-program" in r.stderr
    with pytest.raises(Refused, match="not installed"):
        sysm.run(["orch-fleet-no-such-program", "show"])


def test_a_workspace_users_command_always_starts_in_the_root_folder(tmp_path, monkeypatch):
    """ORCH-5003: whatever a caller passes, root does not change into a folder before runuser."""
    seen = {}

    real = subprocess.Popen

    def fake(argv, **kw):
        seen.update(kw)
        return real(["true"], **kw)

    monkeypatch.setattr(pinned.subprocess, "Popen", fake)
    pinned.System().run(pinned.as_user("kunde-a", str(tmp_path), ["true"]), cwd=tmp_path)
    assert seen["cwd"] == Path("/") and seen["start_new_session"] is True


def test_a_missing_folder_is_said_as_such(tmp_path):
    with pytest.raises(Refused, match="folder .* is missing"):
        pinned.System().run(["true"], cwd=tmp_path / "gone", check=False)


def test_a_command_past_its_time_limit_is_a_plain_refusal(monkeypatch):
    """apt-get install caddy hung for 30 minutes on a slow walk VM and setup ended in a traceback (ORCH-4486)."""

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1800)

    monkeypatch.setattr(pinned.subprocess, "run", slow)
    with pytest.raises(Refused, match="apt-get install caddy did not finish within 30 minutes"):
        pinned.System().run(["apt-get", "install", "-y", "caddy"])


def test_a_workspace_users_program_never_gets_roots_terminal(monkeypatch):
    """Its input is empty or what the caller gives, and its session is its own."""
    monkeypatch.setattr(pinned, "RUNUSER", "/bin/sh")
    show = "cat; ps -o pgid= -p $$ | tr -d ' ' | grep -qx $$ && echo own"
    assert pinned.System().run(["/bin/sh", "-c", show]).stdout == "own\n"
    assert pinned.System().run(["/bin/sh", "-c", show], stdin="x\n").stdout == "x\nown\n"


def test_a_child_left_behind_does_not_hold_up_the_run(monkeypatch):
    """#5887: a workspace program that ended counts as done, also while its child keeps the output open."""
    monkeypatch.setattr(pinned, "RUNUSER", "/bin/sh")
    t0 = time.monotonic()
    r = pinned.System().run(["/bin/sh", "-c", "sleep 30 & echo $!; echo no >&2; exit 3"], check=False)
    os.kill(int(r.stdout), signal.SIGKILL)
    assert time.monotonic() - t0 < 15
    assert (r.returncode, r.stderr) == (3, "no\n")


def test_a_workspace_users_program_past_its_time_limit_is_ended(monkeypatch):
    monkeypatch.setattr(pinned, "RUNUSER", "/bin/sh")
    monkeypatch.setattr(pinned, "RUN_LIMIT", 0)
    with pytest.raises(Refused, match="did not finish"):
        pinned.System().run(["/bin/sh", "-c", "exec sleep 30"])

"""The pinned helper tool for all users (ORCH-4567)."""

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest

from orch_fleet import helpertool
from orch_fleet.fleetfile import Refused

PROG = b"\x7fELF the helper tool"
NEW = b"\x7fELF the next helper tool"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def man(version: str, body: bytes, platform: str = "linux-x64") -> bytes:
    return json.dumps(
        {"version": version, "platforms": {platform: {"checksum": sha(body), "size": len(body)}}}
    ).encode()


class Sys:
    def __init__(self, arch="x86_64"):
        self._arch = arch
        self.files = {}
        self.fetched = []

    def arch(self):
        return self._arch

    def fetch(self, url, dest, max_bytes=0):
        self.fetched.append((url, max_bytes))
        if url not in self.files:
            raise Refused(f"Could not download {url}")
        Path(dest).write_bytes(self.files[url])

    def publish(self, version, body, platform="linux-x64"):
        base = f"{helpertool.DOWNLOADS}/{version}"
        self.files[f"{base}/manifest.json"] = man(version, body, platform)
        self.files[f"{base}/{platform}/claude"] = body


class Steps:
    def __init__(self):
        self.lines = []

    def __call__(self, name, outcome, detail=""):
        self.lines.append((name, outcome, detail))
        return outcome


@pytest.fixture
def where(tmp_path):
    return {"base": tmp_path / "opt" / "helper-tool", "link": tmp_path / "bin" / "claude",
            "managed": tmp_path / "etc" / "claude-code" / "managed-settings.json"}  # fmt: skip


def rel(version, body, arch="x86_64"):
    return {"version": version, "sha256": {arch: sha(body)}}


def test_installs_once_for_all_users_and_second_run_changes_nothing(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    st = Steps()
    assert helpertool.install(rel("2.1.352", PROG), s, st, **where) == "changed"
    prog = where["base"] / "2.1.352" / "claude"
    assert prog.read_bytes() == PROG
    assert stat.S_IMODE(prog.stat().st_mode) == 0o755
    assert stat.S_IMODE(where["base"].stat().st_mode) == 0o755
    assert stat.S_IMODE((where["base"] / "2.1.352").stat().st_mode) == 0o755
    assert os.readlink(where["link"]) == str(prog)
    assert json.loads(where["managed"].read_text())["env"]["DISABLE_AUTOUPDATER"] == "1"
    assert stat.S_IMODE(where["managed"].stat().st_mode) == 0o644
    # the big file gets its own size limit, the manifest a small one
    assert dict(s.fetched)[f"{helpertool.DOWNLOADS}/2.1.352/linux-x64/claude"] == helpertool.MAX_TOOL
    s.fetched.clear()
    assert helpertool.install(rel("2.1.352", PROG), s, st, **where) == "ok"
    assert s.fetched == []


def test_a_new_pinned_version_is_one_change_and_the_old_one_goes(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    s.publish("2.1.360", NEW)
    st = Steps()
    helpertool.install(rel("2.1.352", PROG), s, st, **where)
    assert helpertool.install(rel("2.1.360", NEW), s, st, **where) == "changed"
    assert os.readlink(where["link"]) == str(where["base"] / "2.1.360" / "claude")
    assert sorted(p.name for p in where["base"].iterdir()) == ["2.1.360"]
    assert "removed 2.1.352" in st.lines[-1][2]
    assert helpertool.install(rel("2.1.360", NEW), s, st, **where) == "ok"


def test_file_and_manifest_must_agree(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    with pytest.raises(Refused, match="differs from its release's own list"):
        helpertool.install(rel("2.1.352", NEW), s, Steps(), **where)
    assert not where["link"].exists() and not (where["base"] / "2.1.352" / "claude").exists()


def test_a_changed_download_is_refused(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    s.files[f"{helpertool.DOWNLOADS}/2.1.352/linux-x64/claude"] = b"something else"
    with pytest.raises(Refused, match="does not match its checksum"):
        helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    assert not where["link"].exists()


def test_arm_server_uses_the_arm_build(where):
    s = Sys(arch="aarch64")
    s.publish("2.1.352", PROG, "linux-arm64")
    assert helpertool.install(rel("2.1.352", PROG, "aarch64"), s, Steps(), **where) == "changed"


def test_no_checksum_for_this_processor_is_refused(where):
    with pytest.raises(Refused, match="no checksum for this server's processor"):
        helpertool.install(rel("2.1.352", PROG, "aarch64"), Sys(), Steps(), **where)


def test_a_program_someone_else_put_there_is_left_alone(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    where["link"].parent.mkdir(parents=True)
    where["link"].write_bytes(b"npm's claude")
    with pytest.raises(Refused, match="someone else installed"):
        helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    assert where["link"].read_bytes() == b"npm's claude"


def test_other_managed_settings_are_kept(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    where["managed"].parent.mkdir(parents=True)
    where["managed"].write_text(json.dumps({"permissions": {"deny": ["Bash(curl:*)"]}, "env": {"A": "1"}}))
    helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    got = json.loads(where["managed"].read_text())
    assert got["permissions"] == {"deny": ["Bash(curl:*)"]} and got["env"] == {
        "A": "1",
        "DISABLE_AUTOUPDATER": "1",
    }


def test_no_helper_tool_in_the_file_is_skipped(where):
    st = Steps()
    assert helpertool.install(None, Sys(), st, **where) == "skipped"
    assert not where["base"].exists()


def test_a_version_that_is_not_a_version_never_names_a_folder(where):
    with pytest.raises(Refused, match="is not a version"):
        helpertool.install({"version": "../x", "sha256": {"x86_64": sha(PROG)}}, Sys(), Steps(), **where)


def test_npms_link_is_someone_elses_program_too(where):
    """npm -g makes /usr/local/bin/claude a link into its node_modules: never replaced without a word."""
    s = Sys()
    s.publish("2.1.352", PROG)
    where["link"].parent.mkdir(parents=True)
    where["link"].symlink_to("../lib/node_modules/@anthropic-ai/claude-code/cli.js")
    with pytest.raises(Refused, match="someone else installed"):
        helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    assert "node_modules" in os.readlink(where["link"]) and s.fetched == []  # said before the big download


@pytest.mark.parametrize("text", ["{broken", "[]", '{"env": 3}'])
def test_a_broken_settings_file_stops_before_anything_changes(where, text):
    s = Sys()
    s.publish("2.1.352", PROG)
    where["managed"].parent.mkdir(parents=True)
    where["managed"].write_text(text)
    with pytest.raises(Refused, match="Fix or remove it"):
        helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    assert not where["link"].is_symlink() and s.fetched == [] and where["managed"].read_text() == text


def test_every_user_can_read_it_under_a_strict_umask(where):
    s = Sys()
    s.publish("2.1.352", PROG)
    old = os.umask(0o077)
    try:
        helpertool.install(rel("2.1.352", PROG), s, Steps(), **where)
    finally:
        os.umask(old)
    prog = where["base"] / "2.1.352" / "claude"
    for d in (where["base"], prog.parent, where["managed"].parent, prog):
        assert stat.S_IMODE(d.stat().st_mode) == 0o755, d
    assert stat.S_IMODE(where["managed"].stat().st_mode) == 0o644

"""The cloud-init template: only Terraform's own variables, a first-boot script that is valid sh, checksums used."""

import base64
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from orch_fleet import bootstrap, serversetup

TPL = Path(bootstrap.__file__).parent / "templates" / "cloud-init.yaml.tftpl"
VARS = {"uv_version": "0.14.0", "uv_sha256.x86_64": "a" * 64, "uv_sha256.aarch64": "b" * 64}


def render(fleet_yaml="install: x\n", bootstrap_env=""):
    """Terraform's templatefile, as far as this template uses it."""
    text = TPL.read_text()
    # %{~ ...} strips the white space before the directive (Terraform's rule); the text after it stays
    text = re.sub(r"\s*%\{~ if bootstrap_env != \"\" \}(.*?)\s*%\{~ endif \}",
                  lambda m: m.group(1) if bootstrap_env else "", text, flags=re.DOTALL)  # fmt: skip
    text = text.replace("${base64encode(fleet_yaml)}", base64.b64encode(fleet_yaml.encode()).decode())
    text = text.replace("${base64encode(bootstrap_env)}", base64.b64encode(bootstrap_env.encode()).decode())
    for k, v in VARS.items():
        text = text.replace("${" + k + "}", v)
    assert "${" not in text and "%{" not in text, "a template variable the test does not know"
    return text


@pytest.mark.parametrize("boot", ["", "FAKE_LOGIN=x\n"])
def test_renders_to_cloud_config_with_a_valid_first_boot_script(tmp_path, boot):
    text = render(bootstrap_env=boot)
    assert text.startswith("#cloud-config\n")
    doc = yaml.safe_load(text)
    files = {f["path"]: f for f in doc["write_files"]}
    assert files["/etc/orch-fleet/fleet.yaml"]["permissions"] == "0600"
    assert ("/etc/orch-fleet/bootstrap.env" in files) == bool(boot)
    script = files["/usr/local/lib/orch-fleet/first-boot.sh"]["content"]
    (tmp_path / "s.sh").write_text(script)
    assert subprocess.run(["sh", "-n", str(tmp_path / "s.sh")], check=False).returncode == 0
    assert "sha256sum -c -" in script and '"a' in script  # uv only by its checksum
    assert "rev-parse HEAD" in script and "-m orch_fleet.bootstrap" in script
    assert doc["runcmd"] == [["sh", "/usr/local/lib/orch-fleet/first-boot.sh"]]
    assert "python3-yaml" in doc["packages"]


def test_bootstrap_needs_root_and_a_file(capsys):
    assert bootstrap.main([]) == 2
    if __import__("os").geteuid() != 0:
        assert bootstrap.main(["/nonexistent.yaml"]) == 2 and "as root" in capsys.readouterr().err


def test_shared_orch_always_has_fleet():
    from test_apply import _ff

    assert serversetup.tool_addons(_ff()) == ["dashboard", "fleet", "publish", "relay", "services", "usage"]


@pytest.mark.parametrize("writes_own", [False, True])
def test_a_crashed_run_still_leaves_the_result_marker(state_dir, monkeypatch, tmp_path, writes_own):
    """Found on the end-to-end walk: server setup died on an exception and cloud-init had no result.json."""
    import json
    import os

    from test_apply import _ff

    from orch_fleet import pinned, runstate

    ff = _ff()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(bootstrap, "load", lambda path, check: ff)
    monkeypatch.setattr(pinned, "orch_tool", lambda *a: "ok")

    def run(mode, py, argv):
        if writes_own:
            runstate._write_private(
                runstate.ensure_dir() / "result.json", json.dumps({"run": "own", "ok": False})
            )
        return 1  # an uncaught exception in the shared orch

    monkeypatch.setattr(os, "spawnv", run)
    assert bootstrap.main([str(tmp_path / "fleet.yaml")]) == 1
    d = json.loads((runstate.state_dir() / "result.json").read_text())
    assert d["ok"] is False
    assert d["run"] == ("own" if writes_own else "bootstrap")
    if not writes_own:
        assert d["failed"] == ["server setup"] and "orch fleet server setup" in d["again"]


def test_a_refused_setup_says_not_ok_in_the_result_marker(state_dir, monkeypatch, tmp_path):
    """End-to-end walk: Docker Hub was out of reach, setup was refused, yet result.json said ok (ORCH-4486)."""
    import json

    from test_apply import _ff

    from orch_fleet import cli, runstate, serversetup, store
    from orch_fleet.fleetfile import Refused

    def refused(*a, **k):
        raise Refused("kiri pull failed")

    monkeypatch.setattr(cli, "load", lambda path, check: _ff())
    monkeypatch.setattr(store, "open_store", lambda spec: object())
    monkeypatch.setattr(serversetup, "setup", refused)
    monkeypatch.setattr(serversetup.RealSystem, "euid", lambda self: 0)
    assert cli.main(["server", "setup", str(tmp_path / "fleet.yaml")]) == 2
    d = json.loads((runstate.state_dir() / "result.json").read_text())
    assert d["ok"] is False and d["failed"] == ["server setup"]
    assert "orch fleet server setup" in d["again"]


@pytest.mark.parametrize(("breaks", "code", "tries"), [(2, 0, 3), (9, 1, 5)])
def test_a_download_that_breaks_off_is_tried_again(tmp_path, breaks, code, tries):
    """Found on the end-to-end walk: one broken git fetch left a rebuilt server with nothing installed."""
    files = {f["path"]: f for f in yaml.safe_load(render())["write_files"]}
    script = files["/usr/local/lib/orch-fleet/first-boot.sh"]["content"]
    again = script[script.index("again() {") : script.index("work=$(mktemp")]
    test = (
        f"set -eu\nsleep() {{ :; }}\n{again}\n"
        f"get() {{ echo x >> tries; [ $(wc -l < tries) -gt {breaks} ]; }}\nagain get\n"
    )
    r = subprocess.run(["sh", "-c", test], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert r.returncode == code
    assert (tmp_path / "tries").read_text().count("x") == tries
    assert ("gave up after 5 tries" in r.stderr) == bool(code)
    for download in ("curl -fsSL", 'git -C "$work/orch" fetch'):
        assert f"again {download}" in script

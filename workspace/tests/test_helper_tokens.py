"""ORCH-5165: a sign-in token reaches only the helper it was meant for. An MCP server's token is in no
helper's environment, whatever its tool (orch's MCP door keeps it, ORCH-4618), and a start made from inside a
helper leaves that helper's key, gateway address and token, and the key of its MCP door behind."""

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from orch import config, gateway, keystart, keystore, launchenv, mcpdoor, mcplist, mcpsignin, msgtrust, runs

TOKEN = "tok-abcdefghijklmnop-123"
GW_TOKEN = "gwtok-abcdefghijklmnop-456"

# ---- a start from inside a helper ------------------------------------------------------------------------


def _inside(monkeypatch, env):
    """This process is a shell of the helper that got `env`."""
    for k in list(os.environ):
        if k not in env:
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_a_helper_started_by_a_gateway_helper_gets_neither_its_address_nor_its_token(proj, monkeypatch):
    monkeypatch.setattr(keystart, "_record_use", lambda *a: None)
    cfg = {"kind": "anthropic", "url": "https://gw.example.test/a", "token": GW_TOKEN}
    cfg.update(models={"opus": "gw-opus"}, headers={"x-team": "one"})
    monkeypatch.setattr(gateway, "read", lambda root, key: dict(cfg))
    monkeypatch.setattr(gateway, "signed_in", lambda c: c)
    mine = {**os.environ, "MY_OWN_SETTING": "stays", mcpdoor.KEY_ENV: "door-key-of-a"}
    a = keystart.handoff(proj, "r_a", "t_aaaaaa", "claude", {"key": "gw", "via": "gateway"}, mine, "claude")
    assert a.env["ANTHROPIC_AUTH_TOKEN"] == GW_TOKEN  # helper A runs on the gateway
    assert GW_TOKEN not in a.env[launchenv.HANDED]  # names, never a value
    _inside(monkeypatch, a.env)
    b = runs._agent_environ(proj)  # what a start made in A's shell gives helper B
    for name in (
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_DEFAULT_OPUS_MODEL",
        "ANTHROPIC_CUSTOM_HEADERS",
        mcpdoor.KEY_ENV,
        launchenv.HANDED,
    ):
        assert name not in b, name
    assert GW_TOKEN not in json.dumps(b) and "door-key-of-a" not in json.dumps(b)
    assert b["MY_OWN_SETTING"] == "stays"


def test_a_helper_started_by_a_key_helper_does_not_get_its_key(proj, monkeypatch):
    monkeypatch.setattr(keystart, "_record_use", lambda *a: None)
    keystore.add(proj, "codex-credit", "token", "sk-test-abcdefghijklmnop-789")
    a = keystart.handoff(proj, "r_a", "t_aaaaaa", "codex", {"key": "codex-credit"}, dict(os.environ), "codex")
    assert a.env["CODEX_API_KEY"] == "sk-test-abcdefghijklmnop-789"
    _inside(monkeypatch, a.env)
    assert "CODEX_API_KEY" not in runs._agent_environ(proj)


def test_the_wrapper_of_a_start_from_inside_a_helper_starts_without_the_handed_values(proj, run, monkeypatch):
    seen = {}
    real = subprocess.Popen

    class P:
        pid = 4242

    def popen(cmd, *a, **kw):
        if "_wrap" not in cmd:
            return real(cmd, *a, **kw)
        seen.update(kw["env"])
        return P()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(runs, "set_process", lambda *a, **k: None)
    config.add_agent(proj, "fake", "true {prompt}", approve=True)
    config.set_key(proj, "workspace", "agent", "fake")
    tid = json.loads(run("ticket", "new", "A sub-ticket", "--json", "--by", "human:t")[1])["id"]
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", GW_TOKEN)
    monkeypatch.setenv(mcpdoor.KEY_ENV, "door-key-of-a")
    monkeypatch.setenv("MY_OWN_SETTING", "stays")
    monkeypatch.setenv(launchenv.HANDED, "ANTHROPIC_AUTH_TOKEN")
    runs.start(proj, tid, "agent:focus", mode="oneshot")
    assert seen["MY_OWN_SETTING"] == "stays" and seen["ORCH_ROOT"] == str(proj)
    assert "ANTHROPIC_AUTH_TOKEN" not in seen and mcpdoor.KEY_ENV not in seen
    assert launchenv.HANDED not in seen


def test_a_persons_own_sign_in_settings_stay(proj, monkeypatch):
    monkeypatch.delenv(launchenv.HANDED, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://my-own.example.test")  # set by the person, not by orch
    assert runs._agent_environ(proj)["ANTHROPIC_BASE_URL"] == "https://my-own.example.test"


# ---- a real start: the wrapper (a child process) and a fake tool -----------------------------------------

FAKE = r"""
import json, os, sys
if sys.argv[1:2] in (["--help"], ["--version"]):
    print("2.1.0 (Claude Code) choices: auto"); sys.exit(0)
with open(os.environ["FAKE_REPORT"], "a") as f:
    f.write(json.dumps(dict(os.environ)) + "\n")
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok"}))
"""


def _wrapping(tid):
    """Is the wrapper of this ticket's run still at work? One that ended and waits to be reaped is not."""
    ps = subprocess.run(["ps", "-axo", "stat=,command="], capture_output=True, text=True, check=True).stdout
    return any("_wrap" in x and tid in x and not x.lstrip().startswith("Z") for x in ps.splitlines())


@pytest.fixture
def started(proj, run, subprocess_home, tmp_path, monkeypatch):
    """start(agent) -> the environment a fake tool of that name got from a real `orch run start`, in a
    workspace with the signed-in server crm (under the test home, so the wrapper finds the sign-in)."""
    root = Path(tempfile.mkdtemp(prefix="pytest-helper-tokens-", dir=subprocess_home.parent))
    monkeypatch.chdir(root)
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    d = tmp_path / "fakebin"
    d.mkdir()
    for name in ("claude", "othertool"):
        f = d / name
        f.write_text(f"#!{sys.executable}\n" + FAKE)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    report = tmp_path / "fake-report.jsonl"
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_REPORT", str(report))
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    (root / ".orch").mkdir(parents=True, exist_ok=True)
    servers = {"crm": {"url": "https://crm.example/mcp"}}
    (root / ".orch" / "mcp.json").write_text(json.dumps({"schema": "orch.mcp/1", "servers": servers}))
    mcplist.approve(root, "crm")
    mcpsignin.save_token(root, "crm", TOKEN)
    config.add_agent(root, "othertool", f"{shlex.quote(str(d / 'othertool'))} {{prompt}}", approve=True)
    config.set_permissions(root, "ask")

    def start(agent):
        tid = json.loads(run("ticket", "new", "Look at the list", "--json", "--by", "human:t")[1])["id"]
        run("check", "add", tid, "Step one", "--by", "human:t")
        code, _, err = run("run", "start", tid, "--agent", agent, "--mode", "oneshot", "--json")
        assert code == 0, err
        end = time.monotonic() + 30
        while time.monotonic() < end and (runs.read(root, tid) is not None or not report.exists()):
            time.sleep(0.05)
        while _wrapping(tid):  # it writes its last things after the record is gone
            assert time.monotonic() < end, "the run's wrapper did not end"
            time.sleep(0.05)
        assert report.exists(), list((root / ".orch" / "run" / "logs").glob("*"))
        env = json.loads(report.read_text().splitlines()[-1])
        report.unlink()
        return env

    yield start
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.skipif(os.name == "nt", reason="the fake tool is a script with a #! line")
def test_a_real_start_gives_no_tool_the_token_of_a_server(started):
    env = started("claude")  # gets the server through the door
    assert TOKEN not in json.dumps(env) and env[mcpdoor.KEY_ENV]
    assert launchenv.HANDED not in env  # no key and no gateway in this start
    env = started("othertool")  # a tool orch cannot hand the list to
    assert TOKEN not in json.dumps(env)

"""Local only stays first class (ORCH-3950): a fresh workspace on one computer, with no relay and no model
gateway (gateway.py, ORCH-2795), runs its helpers with the tool signed in on this computer alone.

Guard for the gateway work: the gateway is never required, setup never asks for one, and nothing gives the
helper a gateway's address, token or model names until one is set up. Each test starts from `orch init`:
- one-step: `orch run start --mode oneshot` runs `claude -p` on its own sign-in; the helper works the ticket;
- Live: `orch run start` opens the tool in tmux, as the person's own session;
- Chat: a person's Chat text stays on this computer, a helper start on the Chat ticket answers it in Chat.
"""

import builtins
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

from orch import adapters, addons, chat, config, gateway, init, runs, runs_live, tickets

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake helper is a shell stub")


def _gateway_env() -> tuple[str, ...]:
    """Everything a gateway start hands the helper, read from the claude adapter's own `gateway` block
    (agents/base.json): a setting added there later is checked here too. None may reach a local helper."""
    s = gateway.spec(adapters.load("claude"))
    assert s, "the claude adapter has a gateway block"
    names = {s["url_env"], s["token_env"], *s["models_env"].values(), *(s.get("set") or {})}
    if s.get("headers_env"):
        names.add(s["headers_env"])
    assert {"ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_DEFAULT_SONNET_MODEL"} <= names
    return tuple(sorted(names))


GATEWAY_ENV = _gateway_env()

# A `claude` that writes one json line per call: its argv and which gateway settings it was given. In a
# one-step call (-p) it works the ticket like a helper: finishes the first open task, or answers in Chat.
# Otherwise (a live session) it draws its prompt box and reads what is typed.
FAKE = r"""
import json, os, shlex, subprocess, sys
args = sys.argv[1:]
if args[:1] == ["--help"]:
    print("choices: auto"); sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.0 (Claude Code)"); sys.exit(0)
GW = @GW@
rep = {"args": args, "gateway_env": sorted(k for k in GW if os.environ.get(k)),
       "ticket": os.environ.get("ORCH_TICKET", "")}
with open(os.environ["FAKE_REPORT"], "a") as f:
    f.write(json.dumps(rep) + "\n")
orch = shlex.split(os.environ.get("ORCH_CMD", "orch"))
tid = os.environ.get("ORCH_TICKET", "")
if "-p" in args:
    if tid and tid == os.environ.get("FAKE_CHAT_TICKET"):
        subprocess.run(orch + ["chat", "reply", "--ticket", tid, "Hello from this computer.",
                               "--summary", "Said hello"], check=True)
    elif tid:
        subprocess.run(orch + ["check", "done", tid, "c1", "--summary", "Worked on this computer alone",
                               "--note", "local helper"], check=True)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok",
                      "total_cost_usd": 0}))
    sys.exit(0)
print("\u2500" * 60); print("> "); print("\u2500" * 60); sys.stdout.flush()
for line in sys.stdin:
    pass
""".replace("@GW@", repr(GATEWAY_ENV))


CLAUDE_FOUND = {"name": "claude", "label": "Claude", "found": True, "version": None}


@pytest.fixture
def local(proj, subprocess_home, child_trust, tmp_path, monkeypatch):
    """A fresh workspace made by `orch init`, with a fake Claude Code as the only helper tool. No relay,
    no gateway, no API key: a person signed in to Claude Code on this computer and nothing else."""
    d = tmp_path / "fakebin"
    d.mkdir()
    f = d / "claude"
    f.write_text(f"#!{sys.executable}\n" + FAKE)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    report = tmp_path / "fake-report.jsonl"
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKE_REPORT", str(report))
    monkeypatch.setenv("ORCH_CMD", f"{shlex.quote(sys.executable)} -m orch")
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT", *GATEWAY_ENV):
        monkeypatch.delenv(k, raising=False)
    # Claude is found on this computer (CI has none on PATH before the fake; init asks which tool helpers use)
    monkeypatch.setattr(adapters, "detect", lambda **_: [CLAUDE_FOUND])
    init.init(proj)
    config.set_key(proj, "workspace", "agent", "claude")  # what a person picks at init's question
    return proj, report


def _calls(report):
    return [json.loads(ln) for ln in report.read_text().splitlines()] if report.exists() else []


def _wrappers(tid):
    """The detached `orch run _wrap ... --ticket <tid>` processes still alive (ps, POSIX only)."""
    out = subprocess.run(["ps", "-ax", "-o", "pid=,command="], capture_output=True, text=True).stdout
    return [ln for ln in out.splitlines() if " run _wrap " in ln and f" --ticket {tid} " in ln]


def _wait(root, tid, timeout=30):
    """Until the claim has ended AND the wrapper process has exited: the wrapper releases the claim and then
    still finishes (its output, its session), and a test may not leave it running (ORCH-4130)."""
    assert runs.read(root, tid) is not None, "the start holds the ticket"
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if runs.read(root, tid) is None and not _wrappers(tid):
            return
        time.sleep(0.05)
    raise AssertionError(f"run on {tid} did not end: {runs.read(root, tid)} {_wrappers(tid)}")


def _no_gateway_here(root):
    """The workspace has nothing of a gateway or a relay: no gateway key, no relay add-on, no setting."""
    import tomllib

    assert gateway.keys(root) == []
    assert "relay" not in addons.active(root)
    cfg = tomllib.loads((root / ".orch" / "config.toml").read_text(encoding="utf-8"))
    assert not any("gateway" in k.lower() for k in _keys(cfg))


def _keys(d, at=""):
    for k, v in d.items():
        yield f"{at}{k}"
        if isinstance(v, dict):
            yield from _keys(v, f"{at}{k}.")


def _ticket(run, title="Sum the report"):
    tid = json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]
    run("check", "add", tid, "Step one", "--by", "human:t")
    return tid


# ---------------------------------------------------------------- one-step


def test_a_one_step_helper_works_the_ticket_with_claude_code_alone(local, run):
    root, report = local
    _no_gateway_here(root)
    tid = _ticket(run)
    code, out, err = run("run", "start", tid, "--mode", "oneshot", "--json")
    assert code == 0, err
    r = json.loads(out)
    assert r["agent"] == "claude" and r["mode"] == "oneshot"
    assert "gateway" not in (out + err).lower()
    _wait(root, tid)
    [call] = _calls(report)
    assert call["args"][0] == "-p" and call["ticket"] == tid
    assert call["gateway_env"] == []  # its own sign-in: no gateway address, token or model names
    t = tickets.load(root, tid)
    assert t["checklist"][0]["done"] is True  # the helper worked the ticket
    assert not any("gateway" in (h.get("text") or "").lower() for h in t["history"])
    assert not any(h.get("text", "").startswith("Runs on ") for h in t["history"])  # no credit was picked
    rec = t["runs"][-1]
    assert rec["agent"] == "claude" and not rec.get("credit") and not rec.get("account")


# ---------------------------------------------------------------- Live


@pytest.mark.slow
@pytest.mark.skipif(not shutil.which("tmux"), reason="live runs need tmux")
def test_a_live_session_opens_claude_code_with_its_own_sign_in(local, run, monkeypatch):
    root, report = local
    from conftest import _REAL_HOME_FN

    # the wrapper in tmux only trusts an ORCH_HOME under the real account home (test_run_live.py `lab`)
    base = _REAL_HOME_FN() / ".orch-test"
    base.mkdir(parents=True, exist_ok=True)
    lab_home = Path(tempfile.mkdtemp(prefix="lab-", dir=base))
    monkeypatch.setattr(addons, "real_home", _REAL_HOME_FN)
    monkeypatch.setenv("ORCH_HOME", str(lab_home / ".orch-tool"))
    try:
        tid = _ticket(run)
        code, out, err = run("run", "start", tid, "--json")
        assert code == 0, err
        r = json.loads(out)
        assert r["mode"] == "live"  # no credit: Live stays Live (a credit start would be one step at a time)
        assert "gateway" not in (out + err).lower()
        end = time.monotonic() + 20
        while not _calls(report) and time.monotonic() < end:
            time.sleep(0.05)
        [call] = _calls(report)
        assert "-p" not in call["args"] and "--session-id" in call["args"]
        assert call["gateway_env"] == []
        assert runs.state(runs.read(root, tid)) == "alive" and runs_live.session_exists(root, tid)
        assert run("run", "stop", tid)[0] == 0
    finally:
        runs_live.tmux(root, "kill-server")
        if lab_home.name.startswith("lab-") and lab_home.parent == base:  # only our own temp folder
            shutil.rmtree(lab_home, ignore_errors=True)


# ---------------------------------------------------------------- Chat


def test_chat_stays_on_this_computer_and_a_local_helper_answers_it(local, run, monkeypatch):
    root, report = local
    code, out, err = run("chat", "say", "Hello, what is open right now?", "--by", "human:t", "--json")
    assert code == 0, err
    said = json.loads(out)
    assert not said["sent"]  # no relay: the text stays here, and that is not an error
    gid = said["ticket"]
    assert gid == tickets.general_id(root)
    # the person's text waits as their input: the background host starts the helper on it
    st = json.loads(run("run", "status", gid, "--json")[1])
    assert st["human_pending_ids"]
    monkeypatch.setenv("FAKE_CHAT_TICKET", gid)
    code, out, err = run("run", "start", gid, "--mode", "oneshot", "--json")  # as the host starts it
    assert code == 0, err
    _wait(root, gid)
    [call] = _calls(report)
    assert call["ticket"] == gid and call["gateway_env"] == []
    texts = [m.get("text") for d in chat.days(root) for m in chat._read_day(root, d["day"])["messages"]]
    assert "Hello, what is open right now?" in texts and "Hello from this computer." in texts


# ---------------------------------------------------------------- setup and start never ask for a gateway


def test_setup_never_asks_for_a_gateway(tmp_path, proj, monkeypatch, capsys):
    """`orch init` at a terminal: every question it asks, and every line it prints, without a gateway."""
    asked: list[str] = []

    def answer(prompt=""):
        asked.append(str(prompt))
        return ""  # the default answer

    monkeypatch.setattr(builtins, "input", answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(adapters, "detect", lambda **_: [CLAUDE_FOUND])
    from orch import cli

    assert cli.main(["init"]) == 0
    printed = capsys.readouterr()
    words = "\n".join([*asked, printed.out, printed.err]).lower()
    assert asked, "init asked the person at least one question (the helper tool or the name)"
    assert "gateway" not in words and "relay" not in words
    _no_gateway_here(proj)


def test_help_and_doctor_show_no_gateway_when_none_is_set_up(local, capsys):
    root, _ = local
    from orch import cli, cli_leave

    for argv in (["--help"], ["run", "--help"], ["run", "start", "--help"], ["init", "--help"]):
        with pytest.raises(SystemExit):
            cli.main(argv)
        shown = capsys.readouterr()
        assert shown.out.strip(), argv  # the help was really printed
        assert "gateway" not in (shown.out + shown.err).lower(), argv
    assert cli_leave.gateway_checks(root) == []  # the doctor lists a gateway only once one is set up

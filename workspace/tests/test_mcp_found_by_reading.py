"""Six bugs in the MCP server list and its sign-ins, found by reading the code (mcplist.py, mcpsignin.py,
cli_mcp.py). Each test failed on develop before its fix."""

import json
import threading

import pytest

from orch import keystore, mcplist, mcpsignin, msgtrust
from orch.errors import Refused

TOKEN = "tok-abcdefgh-1234"


def _ws(root, servers):
    (root / ".orch").mkdir(parents=True, exist_ok=True)
    (root / ".orch" / "mcp.json").write_text(json.dumps({"schema": "orch.mcp/1", "servers": servers}))


@pytest.fixture
def person(monkeypatch):
    """A person at a terminal (not inside a helper run)."""
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


# 1. cli_mcp._where: an entry written by hand with odd arguments stopped the whole list with a traceback


@pytest.mark.parametrize("args", [5, {"a": 1}, True])
def test_the_list_shows_an_entry_with_odd_arguments_instead_of_crashing(proj, person, run, args):
    _ws(proj, {"odd": {"command": "uvx", "args": args}, "fine": {"command": ["uvx", "fine-mcp"]}})
    code, out, err = run("mcp", "list")
    assert code == 0, err
    assert "odd  (workspace): not used yet - its arguments are not a list of words" in out
    assert "fine  (workspace): needs a person's OK" in out
    assert json.loads(run("mcp", "list", "--json")[1])["servers"][1]["state"] == "waits"


# 2. mcpsignin.state: a name orch never uses has no sign-in; it was shown as "sign in again"


def test_a_server_with_a_bad_name_is_not_told_to_sign_in_again(proj, person, run):
    _ws(proj, {"docs": {"url": "https://docs.example/mcp"}, "Bad Name": {"url": "https://x.example/mcp"}})
    mcplist.approve(proj, "docs")
    mcpsignin.save_token(proj, "docs", TOKEN)  # from now on the workspace has a sign-in folder
    assert mcpsignin.state(proj, "Bad Name", "workspace", None) is None
    code, out, err = run("mcp", "list")
    assert code == 0, err
    line = next(ln for ln in out.splitlines() if ln.startswith("Bad Name"))
    assert "sign in again" not in line, line
    assert "docs  (workspace): helpers get it, signed in" in out


# 3. mcplist.approve: --seen takes the version as every view shows it, and never ends in a traceback


def test_ok_seen_takes_the_version_as_the_list_shows_it(proj, person, run):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    shown = json.loads(run("mcp", "list", "--json")[1])["servers"][0]["version"]  # "sha256:<64 hex>"
    assert shown.startswith("sha256:")
    code, _out, err = run("mcp", "ok", "weather", "--seen", shown)
    assert code == 0, err
    assert "weather" in mcplist.handed(proj)


def test_ok_seen_with_spaces_around_it_or_in_capitals(proj, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    short = mcplist.short(mcplist.entries(proj)[0]["version"])
    mcplist.approve(proj, "weather", seen=f"  {short.upper()}\n")
    assert "weather" in mcplist.handed(proj)


def test_ok_seen_that_is_not_a_version_is_refused_in_plain_words(proj, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    for seen in ("ä" * 16, "sha256:", "sha256:abc", "0" * 16):
        with pytest.raises(Refused, match="changed since you looked"):
            mcplist.approve(proj, "weather", seen=seen)
    assert mcplist.handed(proj) == {}


# 4. mcplist.hand_over: the servers a tool did not get are said even when nothing else is handed over


def test_copilot_says_which_servers_it_did_not_get_when_none_is_left(proj, person, monkeypatch):
    _ws(proj, {"docs": {"url": "https://docs.example/mcp"}})
    mcplist.approve(proj, "docs")
    mcpsignin.save_token(proj, "docs", TOKEN)
    mcplist.set_tool_mcp(proj, "on")  # the tool keeps its own servers: nothing to switch off
    monkeypatch.setattr(mcplist, "_has_help", lambda b, w: True)
    argv, note = mcplist.hand_over(proj, "copilot", ["copilot", "-p", "x"], "r_1")
    assert argv == ["copilot", "-p", "x"]
    assert note and "docs (its sign-in cannot be handed to" in note


def test_codex_says_which_servers_it_did_not_get_when_none_is_left(proj, person, monkeypatch, tmp_path):
    _ws(proj, {"docs": {"url": "https://docs.example/mcp"}})
    mcplist.approve(proj, "docs")
    mcplist.set_tool_mcp(proj, "on")
    home = tmp_path / "codexhome"
    home.mkdir()
    (home / "config.toml").write_text('[mcp_servers.docs]\ncommand = "docs-mcp"\n')  # same name, a program
    monkeypatch.setenv("CODEX_HOME", str(home))
    argv, note = mcplist.hand_over(proj, "codex", ["codex", "exec", "--", "x"], "r_1")
    assert argv == ["codex", "exec", "--", "x"]
    assert note and "docs (the tool has its own server of that name" in note


# 5. mcplist._set_ok / record_admin: two writers of the one record no longer undo each other


def test_an_ok_and_a_relay_refresh_at_the_same_moment_both_stay(proj, person, monkeypatch):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    admin = {"crm": {"command": "npx", "args": ["crm-mcp"]}}
    main = threading.current_thread()
    other = threading.Thread(target=mcplist.record_admin, args=(proj, admin))
    real = keystore.record_read
    started = []

    def read_then_the_refresh_runs(root, record):
        got = real(root, record)
        if record == mcplist.RECORD and threading.current_thread() is main and not started:
            started.append(1)  # the OK has read the record; now the refresh writes (or waits its turn)
            other.start()
            other.join(0.5)
        return got

    monkeypatch.setattr(keystore, "record_read", read_then_the_refresh_runs)
    mcplist._set_ok(proj, "weather", "sha256:" + "a" * 64)
    other.join(15)
    assert started and not other.is_alive()
    rec = real(proj, mcplist.RECORD)
    assert rec["ok"] == {"weather": "sha256:" + "a" * 64}
    assert rec["admin"] == mcplist.version(admin)


# 6. mcplist.approve: an entry helpers cannot get is not told "helpers get it from their next start"


@pytest.mark.parametrize(
    ("server", "why"),
    [
        ({"command": "uvx", "env": {"API_KEY": "x"}}, "it holds a key itself"),
        ({"url": "http://plain.example/mcp"}, "its address is not an https address"),
    ],
)
def test_ok_for_an_entry_helpers_cannot_get_says_why(proj, person, run, server, why):
    _ws(proj, {"weather": server})
    code, out, err = run("mcp", "ok", "weather")
    assert code != 0
    assert "Helpers get it from their next start" not in out + err
    assert why in out + err
    assert mcplist.oks(proj) == {}

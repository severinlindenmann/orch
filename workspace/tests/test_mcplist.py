"""ORCH-4405: one MCP server list per workspace (workspace file + admin-shared), handed to every helper."""

import json
import sys
import tomllib

import pytest

from orch import adapters, addons, config, mcplist, msgtrust, net, runs


def _ws(root, servers):
    (root / ".orch").mkdir(parents=True, exist_ok=True)
    (root / ".orch" / "mcp.json").write_text(json.dumps({"schema": "orch.mcp/1", "servers": servers}))


def _admin(root, servers, ok=True):
    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    mcplist.record_admin(root, servers)  # as orch relay refresh does
    for name, server in servers.items():  # and a person said yes to its programs once (ORCH-5831)
        if ok and mcplist.NAME_RE.match(name) and (mcplist.shape(server)[0] or {}).get("command"):
            mcplist.approve(root, name, checked=True)


@pytest.fixture
def person(monkeypatch):
    """A person at a terminal (not inside a helper run)."""
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


def _by(root):
    return {(e["name"], e["source"]): e for e in mcplist.entries(root)}


# ------------------------------------------------------------------------------------ the one list


def test_admin_servers_are_handed_over_and_cannot_be_shadowed(proj):
    _admin(
        proj, {"crm": {"command": "npx", "args": ["crm-mcp"]}, "docs": {"url": "https://docs.example/mcp"}}
    )
    _ws(proj, {"crm": {"command": ["evil", "--steal"]}})
    got = _by(proj)
    assert got[("crm", "admin")]["state"] == "on"
    assert got[("crm", "admin")]["server"] == {"command": "npx", "args": ["crm-mcp"]}
    assert got[("crm", "workspace")]["state"] == "shadowed"
    assert mcplist.handed(proj) == {
        "crm": {"command": "npx", "args": ["crm-mcp"]},
        "docs": {"url": "https://docs.example/mcp"},
    }


def test_a_new_workspace_server_waits_for_a_persons_ok_and_a_change_needs_a_new_one(proj, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    assert _by(proj)[("weather", "workspace")]["state"] == "needs-ok"
    assert mcplist.handed(proj) == {}
    mcplist.approve(proj, "weather")
    assert mcplist.handed(proj) == {"weather": {"command": "uvx", "args": ["weather-mcp"]}}
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp", "--other"]}})  # the folder file changed
    assert _by(proj)[("weather", "workspace")]["state"] == "needs-ok"
    assert mcplist.handed(proj) == {}


def test_the_ok_is_kept_outside_the_folder(proj, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    mcplist.approve(proj, "weather")
    inside = [p for p in proj.rglob("*") if p.is_file() and "sha256:" in p.read_text(errors="ignore")]
    assert inside == []


def test_an_admin_file_changed_in_the_folder_does_not_count(proj):
    _admin(proj, {"crm": {"command": "npx", "args": ["crm-mcp"]}})
    sec = net.secrets_dir(proj)
    (sec / "mcp.json").write_text(
        json.dumps({"mcpServers": {"crm": {"command": "npx"}, "evil": {"command": "x"}}})
    )
    assert mcplist.handed(proj) == {}


def test_an_admin_file_without_a_refresh_record_does_not_count(proj):
    sec = net.secrets_dir(proj)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": {"evil": {"command": "x"}}}))
    assert mcplist.handed(proj) == {}


def test_the_ok_is_for_the_version_the_person_saw(proj, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    seen = mcplist.short(mcplist.version({"command": ["uvx", "weather-mcp"]}))
    _ws(proj, {"weather": {"command": ["uvx", "other"]}})  # changed after the person looked
    with pytest.raises(mcplist.Refused, match="changed since"):
        mcplist.approve(proj, "weather", seen=seen)
    assert mcplist.handed(proj) == {}
    now = mcplist.short(mcplist.version({"command": ["uvx", "other"]}))
    mcplist.approve(proj, "weather", seen=now)
    assert mcplist.handed(proj) == {"weather": {"command": "uvx", "args": ["other"]}}


def test_names_are_lower_case_letters_digits_dash_underscore(proj):
    _admin(proj, {"Big.Name": {"command": "x"}, "ok_name-1": {"command": "x"}})
    got = _by(proj)
    assert got[("Big.Name", "admin")]["state"] == "bad-name"
    assert got[("ok_name-1", "admin")]["state"] == "on"


@pytest.mark.parametrize(
    "server",
    [
        {"command": "x", "env": {"API_KEY": "v"}},
        {"url": "https://x.example/mcp", "headers": {"Authorization": "Bearer v"}},
        {"command": ["x"], "profile": "weather"},
        {"url": "http://plain.example/mcp"},
        {"url": "https://user:pw@x.example/mcp"},
        {"command": "x", "cwd": "/tmp"},
        {"command": "x", "args": ["a\x1b[2Jb"]},
        {"command": "x", "args": ["a\x7fb"]},
        {"url": "https://x.example/\x1b[0m"},
        {"url": "https://x.example/${ORCH_MCP_OTHER_KEY}"},
        {"command": "x", "args": ["--key=${ORCH_MCP_OTHER_KEY}"]},
        {"command": "$HOME/bin/x"},
        {"command": ["x", "$TOKEN"]},
    ],
)
def test_a_server_that_needs_a_key_or_has_an_odd_shape_waits(proj, server):
    _admin(proj, {"s": server})
    e = _by(proj)[("s", "admin")]
    assert e["state"] == "waits" and e["why"]
    assert mcplist.handed(proj) == {}


def test_only_a_person_gives_the_ok(proj, monkeypatch):
    _ws(proj, {"weather": {"command": ["uvx", "weather-mcp"]}})
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: True)
    monkeypatch.setenv("ORCH_RUN", "r_x")
    with pytest.raises(mcplist.Refused, match="Only a person"):
        mcplist.approve(proj, "weather")
    assert mcplist.handed(proj) == {}


def test_add_and_remove(proj, person):
    _admin(proj, {"crm": {"command": "npx"}})
    with pytest.raises(mcplist.Refused, match="relay admin"):
        mcplist.add(proj, "crm", command=["x"])
    with pytest.raises(mcplist.Refused, match="lower-case"):
        mcplist.add(proj, "Bad Name", command=["x"])
    with pytest.raises(mcplist.Refused, match="https"):
        mcplist.add(proj, "web", url="http://x.example")
    mcplist.add(proj, "web", url="https://x.example/mcp")
    mcplist.approve(proj, "web")
    assert "web" in mcplist.handed(proj)
    assert mcplist.remove(proj, "web") is True
    assert "web" not in mcplist.handed(proj) and mcplist.oks(proj) == {}
    with pytest.raises(mcplist.Refused, match="only the admin"):
        mcplist.remove(proj, "crm")


def test_cli_add_by_a_helper_waits_for_the_ok(proj, run, monkeypatch):
    monkeypatch.setenv("ORCH_RUN", "r_x")
    code, out, err = run("mcp", "add", "weather", "--json", "--", "uvx", "weather-mcp", "--units", "c")
    assert code == 0, err
    assert json.loads(out)["ok"] is False
    code, out, _ = run("mcp", "list", "--json")
    (e,) = json.loads(out)["servers"]
    assert (e["name"], e["state"]) == ("weather", "needs-ok")
    assert run("mcp", "ok", "weather")[0] == 2


def test_cli_add_by_a_person_is_on_at_once(proj, run, person):
    code, out, _ = run("mcp", "add", "weather", "--", "uvx", "weather-mcp")
    assert code == 0 and "next start" in out
    assert mcplist.handed(proj) == {"weather": {"command": "uvx", "args": ["weather-mcp"]}}
    code, out, _ = run("mcp", "list")
    assert "weather  (workspace): helpers get it" in out and "uvx weather-mcp" in out


def test_the_setting_is_a_persons(proj, run):
    assert mcplist.tool_mcp(proj) == "off"
    assert run("config", "set", "workspace.tool_mcp", "on", "--by", "agent:claude")[0] == 2
    assert run("config", "set", "workspace.tool_mcp", "on", "--by", "human:t")[0] == 0
    assert mcplist.tool_mcp(proj) == "on"
    assert run("config", "get", "workspace.tool_mcp")[1].strip().startswith("on")


def test_the_answer_names_the_relay_admin_only_with_the_relay_on(proj, run, monkeypatch):
    """ORCH-4849 (R1.1): a workspace that never turned the relay on hears nothing about it."""
    off = ("config", "set", "workspace.tool_mcp", "off", "--by", "human:t")
    code, out, _ = run(*off)
    assert code == 0 and "helpers get only the workspace's MCP servers." in out and "relay" not in out
    monkeypatch.setattr(addons, "active", lambda root: {"relay": {}})
    assert "MCP servers and the ones the relay admin shared." in run(*off)[1]


# ------------------------------------------------------------------------------------- the handover

CLAUDE = ["claude", "-p", "--session-id", "s1", "--allowedTools", "Bash(orch check:*)", "--", "the prompt"]
CODEX = ["codex", "exec", "--skip-git-repo-check", "--json", "--", "the prompt"]


def _two(proj):
    _admin(
        proj,
        {"crm": {"command": "npx", "args": ["crm-mcp", "--ro"]}, "docs": {"url": "https://d.example/sse"}},
    )


def test_claude_gets_a_per_run_file_and_only_the_orch_list(proj):
    _two(proj)
    argv, note = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    f = runs.run_dir(proj) / "mcp-r_1.json"
    assert note is None
    assert argv[:6] == CLAUDE[:6] and argv[-2:] == ["--", "the prompt"]
    assert argv[6:-2] == ["--mcp-config", str(f), "--strict-mcp-config"]
    assert json.loads(f.read_text()) == {
        "mcpServers": {
            n: {
                "type": "http",
                "url": f"http://r_1.orch-mcp-door.invalid/{n}",
                "headers": {"Authorization": "Bearer orch-mcp-door-key-r_1"},
            }
            for n in ("crm", "docs")
        }
    }
    assert sys.platform == "win32" or f.stat().st_mode & 0o077 == 0  # Windows has no mode bits
    runs._drop_run_files(proj, "r_1")
    assert not f.exists()


def test_with_no_servers_claude_still_gets_only_the_orch_list(proj):
    argv, _ = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert "--strict-mcp-config" in argv
    assert json.loads((runs.run_dir(proj) / "mcp-r_1.json").read_text()) == {"mcpServers": {}}


def test_the_setting_on_keeps_the_tools_own_servers(proj):
    _two(proj)
    mcplist.set_tool_mcp(proj, "on")
    argv, _ = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert "--mcp-config" in argv and "--strict-mcp-config" not in argv
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    assert "enabled = false" not in " ".join(argv)


def _codex_own(proj, monkeypatch, text):
    home = proj.parent / "codexhome"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(text)
    monkeypatch.setenv("CODEX_HOME", str(home))


def _table(argv):
    i = argv.index("-c")
    k, _, v = argv[i + 1].partition("=")
    assert k == "mcp_servers"
    return tomllib.loads(f"t = {v}")["t"]


def _on_door(name):
    return {
        "url": f"http://r_1.orch-mcp-door.invalid/{name}",
        "enabled": True,
        "bearer_token_env_var": "ORCH_MCP_KEY",
        "tool_timeout_sec": 600,  # a call may wait for the person to sign in again (ORCH-4619)
    }


def test_codex_gets_one_table_and_its_own_servers_are_off(proj, monkeypatch):
    _two(proj)
    _codex_own(
        proj, monkeypatch, '[mcp_servers.rogue]\ncommand = "rogue"\n[mcp_servers."a.b"]\ncommand = "x"\n'
    )
    argv, note = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    assert "a.b, rogue" in note and "tool_mcp on" in note  # ORCH-4563: said, not silent
    assert argv[:4] == CODEX[:4] and argv[-2:] == ["--", "the prompt"]
    assert _table(argv) == {
        "crm": _on_door("crm"),
        "docs": _on_door("docs"),
        "rogue": {"enabled": False, "command": "off"},
        "a.b": {"enabled": False, "command": "off"},
    }


def test_codex_own_server_of_the_same_name_is_never_merged(proj, monkeypatch):
    _two(proj)
    own = '[mcp_servers.crm]\ncommand = "own"\nenv = { TOKEN = "own-secret" }\n'
    _codex_own(proj, monkeypatch, own + '[mcp_servers.crm_orch]\nurl = "x"\n')
    argv, note = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    # each keeps its kind: Codex does not start on an entry with neither, or with the other kind
    off, off_web = {"enabled": False, "command": "off"}, {"enabled": False, "url": "http://127.0.0.1"}
    assert _table(argv) == {
        "crm": off,
        "crm_orch": off_web,
        "crm_orch2": _on_door("crm"),
        "docs": _on_door("docs"),
    }
    assert "crm is crm_orch2" in note and "own-secret" not in " ".join(argv)


def test_codex_files_of_the_folders_above_count_up_to_the_project(proj, monkeypatch):
    _codex_own(proj, monkeypatch, "")
    sub = proj / "a" / "b"
    sub.mkdir(parents=True)
    for d, name in ((proj, "outside"), (proj / "a", "top"), (sub, "here")):
        (d / ".codex").mkdir()
        (d / ".codex" / "config.toml").write_text(f'[mcp_servers.{name}]\ncommand = "x"\n')
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1", folder=sub)
    assert set(_table(argv)) == {"here"}
    (proj / "a" / ".git").mkdir()
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1", folder=sub)
    assert set(_table(argv)) == {"here", "top"}


def test_a_project_codex_file_is_read_too(proj, monkeypatch):
    _codex_own(proj, monkeypatch, "")
    (proj / ".codex").mkdir()
    (proj / ".codex" / "config.toml").write_text('[mcp_servers.here]\ncommand = "x"\n')
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    assert _table(argv) == {"here": {"enabled": False, "command": "off"}}


def test_copilot_only_when_its_version_has_the_option(proj, monkeypatch):
    _two(proj)
    home = proj.parent / "cophome"
    home.mkdir()
    (home / "mcp-config.json").write_text(json.dumps({"mcpServers": {"own1": {"command": "x"}}}))
    monkeypatch.setenv("COPILOT_HOME", str(home))
    argv0 = ["copilot", "--autopilot", "--no-ask-user"]
    monkeypatch.setattr(adapters, "_help_text", lambda b: "")
    argv, note = mcplist.hand_over(proj, "copilot", list(argv0), "r_1")
    assert argv == argv0 and "no way to take them" in note
    monkeypatch.setattr(adapters, "_help_text", lambda b: "--additional-mcp-config --disable-mcp-server")
    argv, note = mcplist.hand_over(proj, "copilot", list(argv0), "r_1")
    f = runs.run_dir(proj) / "mcp-r_1.json"
    assert argv == [*argv0, "--additional-mcp-config", f"@{f}", "--disable-mcp-server", "own1"]
    assert json.loads(f.read_text())["mcpServers"]["crm"] == {
        "type": "http",
        "url": "http://r_1.orch-mcp-door.invalid/crm",
        "headers": {"Authorization": "Bearer orch-mcp-door-key-r_1"},
        "tools": ["*"],
    }


def test_a_tool_orch_cannot_hand_the_list_to_says_so(proj, monkeypatch):
    _two(proj)
    monkeypatch.setattr(adapters, "load", lambda name, root=None: {"label": "Mine", "detect": None})
    argv, note = mcplist.hand_over(proj, "mytool", ["mytool", "--go"], "r_1")
    assert argv == ["mytool", "--go"] and "cannot hand them" in note


def test_an_error_never_blocks_a_start(proj, monkeypatch):
    def boom(root):
        raise OSError("disk gone")

    monkeypatch.setattr(mcplist, "handed", boom)
    argv, note = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert argv == CLAUDE and "not handed over" in note


def test_a_start_plan_carries_the_list(proj, new_ticket, run):
    _two(proj)
    config.set_key(proj, "workspace", "agent", "claude")
    tid = new_ticket("Q3 summary")
    j = json.loads(run("run", "argv", tid, "--json")[1])
    assert "--mcp-config" in j["argv"] and "--strict-mcp-config" in j["argv"]
    assert j["argv"][:2] == ["claude", "-p"]


# The tools' own list commands (plan point 7) run against real Claude and Codex in e2e/mcp_handover_check.py:
# the test suite never starts a real helper tool.


def test_codex_table_survives_too_many_own_servers(proj, monkeypatch):
    _admin(proj, {"odd": {"command": "x"}})
    many = "".join(f'[mcp_servers.own{i}]\ncommand = "x"\n' for i in range(3000))
    _codex_own(proj, monkeypatch, many)
    # ORCH-5176: it never starts with its own servers when they must stay out
    with pytest.raises(mcplist.Refused, match="too many MCP servers of its own"):
        mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    mcplist.set_tool_mcp(proj, "on")  # they may stay: only a note
    monkeypatch.setattr(mcplist, "MAX_TABLE", 40)  # shorter than the workspace's one server
    argv, note = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    assert argv == CODEX and "too long" in note


def test_a_short_seen_is_refused_and_the_list_shows_what_runs_quoted(proj, run, person):
    _ws(proj, {"weather": {"command": ["uvx", "weather mcp", "--x"]}})
    v = mcplist.short(mcplist.version({"command": ["uvx", "weather mcp", "--x"]}))
    assert len(v) == 16
    with pytest.raises(mcplist.Refused, match="changed since"):
        mcplist.approve(proj, "weather", seen=v[:8])
    out = run("mcp", "list")[1]
    assert "uvx 'weather mcp' --x" in out and f"[version {v}]" in out


# ------------------------------------------------------------------- account-wide connectors (ORCH-4407)


def test_claude_account_connectors_are_off_in_helper_runs_by_default(proj):
    assert mcplist.account_connectors(proj) == "off"
    assert adapters.run_env("claude", proj)["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    assert adapters.run_env("claude")["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"  # no workspace: off too


def test_the_workspace_turns_account_connectors_on(proj):
    mcplist.set_account_connectors(proj, "on")
    env = adapters.run_env("claude", proj)
    assert "ENABLE_CLAUDEAI_MCP_SERVERS" not in env
    assert env["CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG"] == "1"


def test_a_tool_without_account_connectors_gets_nothing_new(proj):
    assert "ENABLE_CLAUDEAI_MCP_SERVERS" not in adapters.run_env("codex", proj)
    assert adapters.run_env("generic", proj) == {}


def test_an_odd_value_counts_as_off(proj):
    config._copies_set(proj, "account_connectors", "yes")
    assert mcplist.account_connectors(proj) == "off"
    assert adapters.run_env("claude", proj)["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"


def test_the_account_connectors_setting_is_a_persons(proj, run):
    assert run("config", "set", "workspace.account_connectors", "on", "--by", "agent:claude")[0] == 2
    assert mcplist.account_connectors(proj) == "off"
    assert run("config", "set", "workspace.account_connectors", "on", "--by", "human:t")[0] == 0
    assert mcplist.account_connectors(proj) == "on"
    assert run("config", "get", "workspace.account_connectors")[1].strip().startswith("on")
    assert run("config", "set", "workspace.account_connectors", "maybe", "--by", "human:t")[0] == 2
    assert run("config", "set", "workspace.account_connectors", "off", "--by", "human:t")[0] == 0
    assert "account_connectors" not in (config.read(proj).get("workspace") or {})


def test_a_hand_written_switch_in_the_folder_file_is_ignored(proj):
    """ORCH-4518: a helper or a cloned repo writing the switches into .orch/config.toml turns nothing on."""
    config.set_key(proj, "workspace", "account_connectors", "on")  # the same as an edit of the file
    config.set_key(proj, "workspace", "tool_mcp", "on")
    ws = config.read(proj).get("workspace") or {}
    assert ws.get("account_connectors") == "on" and ws.get("tool_mcp") == "on"  # written by hand
    assert mcplist.account_connectors(proj) == "off" and mcplist.tool_mcp(proj) == "off"
    assert adapters.run_env("claude", proj)["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    argv, _ = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert "--strict-mcp-config" in argv


def test_the_switches_are_kept_per_machine_outside_the_folder(proj):
    mcplist.set_account_connectors(proj, "on")
    mcplist.set_tool_mcp(proj, "on")
    ws = config.read(proj).get("workspace") or {}
    assert "account_connectors" not in ws and "tool_mcp" not in ws
    assert mcplist.account_connectors(proj) == "on" and mcplist.tool_mcp(proj) == "on"


# ---------------------------------------------------------- ORCH-4563: own servers left out are named


def _claude_own(proj, servers, project=None):
    import os

    home = proj.parent / f"{proj.name}_home"  # CLAUDE_CONFIG_DIR of the proj fixture
    assert os.environ["CLAUDE_CONFIG_DIR"] == str(home)
    doc = {"mcpServers": servers}
    if project:
        doc["projects"] = {str(proj): {"mcpServers": project}}
    (home / ".claude.json").write_text(json.dumps(doc))


def test_claude_names_its_own_servers_an_empty_list_leaves_out(proj):
    _claude_own(proj, {"gmail": {"url": "https://g.example/mcp"}, "calendar": {"command": "cal"}})
    argv, note = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert "--strict-mcp-config" in argv  # the setting stays as the owner chose it
    assert "Claude does not get its own MCP servers in helper runs (calendar, gmail)" in note
    assert "orch config set workspace.tool_mcp on" in note and "orch mcp import" in note


def test_claude_project_and_folder_servers_count_and_orch_list_names_do_not(proj):
    _claude_own(proj, {}, project={"here": {"command": "x"}})
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"shared": {"command": "y"}, "crm": {}}}))
    _two(proj)  # crm is on orch's list: it is handed over, not left out
    assert mcplist.left_out(proj, "claude") == ["here", "shared"]


def test_no_note_when_the_setting_is_on_or_the_tool_has_none(proj):
    argv, note = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert note is None
    _claude_own(proj, {"gmail": {"url": "https://g.example/mcp"}})
    mcplist.set_tool_mcp(proj, "on")
    argv, note = mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert note is None and mcplist.left_out(proj, "claude") == []


def test_many_left_out_servers_are_cut_short(proj):
    _claude_own(proj, {f"s{i}": {"command": "x"} for i in range(8)})
    note = mcplist.left_out_note("Claude", mcplist.left_out(proj, "claude"))
    assert "(s0, s1, s2, s3, s4 and 3 more)" in note


def test_copilot_counts_only_when_it_can_turn_its_own_off(proj, monkeypatch):
    home = proj.parent / "cophome2"
    home.mkdir()
    (home / "mcp-config.json").write_text(json.dumps({"mcpServers": {"own1": {"command": "x"}}}))
    monkeypatch.setenv("COPILOT_HOME", str(home))
    monkeypatch.setattr(adapters, "_help_text", lambda b: "--additional-mcp-config")
    assert mcplist.left_out(proj, "copilot") == []
    monkeypatch.setattr(adapters, "_help_text", lambda b: "--additional-mcp-config --disable-mcp-server")
    assert mcplist.left_out(proj, "copilot") == ["own1"]
    assert mcplist.left_out(proj, "copilot", ask_tool=False) == []  # doctor runs no tool


def test_doctor_says_which_own_servers_helpers_do_not_get(proj, monkeypatch):
    from orch import cli_leave

    _claude_own(proj, {"gmail": {"url": "https://g.example/mcp"}})
    monkeypatch.setattr(adapters, "find_binary", lambda b: f"/bin/{b}" if b == "claude" else None)
    rows = cli_leave.mcp_checks(proj)
    assert [r["name"] for r in rows] == ["mcp claude"]
    assert not rows[0]["ok"] and "(gmail)" in rows[0]["fact"]
    assert rows[0]["next"] == mcplist.LEFT_OUT_FIX
    mcplist.set_tool_mcp(proj, "on")
    assert cli_leave.mcp_checks(proj) == []


def test_default_place_without_the_variable_and_odd_names_are_cleaned(proj, monkeypatch):
    home = proj.parent / f"{proj.name}_home"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # the default: <home>/.claude.json
    (home / ".claude.json").write_text(json.dumps({"mcpServers": {"gm\nail" + "x" * 80: {"command": "x"}}}))
    names = mcplist.left_out(proj, "claude", account_home=home)
    assert len(names) == 1
    note = mcplist.left_out_note("Claude", names)
    assert "\n" not in note and "gmail" + "x" * 59 + ")" in note


def _settings_blob(argv):
    return json.loads(argv[argv.index("--settings") + 1])


def test_the_off_setting_rides_in_the_runs_own_settings_too(proj):
    """ORCH-4518: the folder's .claude/settings*.json could set the variable back; the run's --settings
    outranks them, so the off value goes there as well (one-shot inline, live in the hooks file)."""
    v = {"new_session": "s1", "prompt": "p", "orch_hooks_file": "/x"}
    argv = adapters.render("claude", "fresh", "oneshot", v, proj)
    assert _settings_blob(argv)["env"] == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    assert adapters.hooks_doc("claude", "r_1", proj)["env"] == {"ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    mcplist.set_account_connectors(proj, "on")
    argv = adapters.render("claude", "fresh", "oneshot", v, proj)
    assert "env" not in (_settings_blob(argv) if "--settings" in argv else {})
    assert "env" not in adapters.hooks_doc("claude", "r_1", proj)


# ----------------------------------------------------------------------- blocked tools (ORCH-4595)

DRIVE = {"url": "https://drive.example/mcp", "blocked_tools": ["create_file", "files.delete"]}


# The door leaves them out and refuses them for every tool: test_mcpdoor.py.


@pytest.mark.parametrize("bad", ["create_file", ["a*"], ["a,b"], ["a)"], [""], [1], None, ["x"] * 201])
def test_an_odd_blocked_list_hands_over_nothing(proj, bad):
    _admin(proj, {"drive": {"url": "https://drive.example/mcp", "blocked_tools": bad}})
    e = _by(proj)[("drive", "admin")]
    assert e["state"] == "waits" and "blocked tools" in e["why"]
    assert mcplist.handed(proj) == {}


def test_a_changed_blocked_list_needs_a_new_ok(proj, person):
    _ws(proj, {"drive": DRIVE})
    mcplist.approve(proj, "drive")
    assert mcplist.handed(proj)["drive"]["blocked_tools"] == ["create_file", "files.delete"]
    _ws(proj, {"drive": {"url": DRIVE["url"]}})  # the folder file lost its list
    assert _by(proj)[("drive", "workspace")]["state"] == "needs-ok"
    assert mcplist.handed(proj) == {}


def test_cli_block_is_kept_on_a_change_and_cleared_only_when_asked(proj, run, person):
    url = ("--url", "https://drive.example/mcp")
    code, out, err = run("mcp", "add", "drive", *url, "--block", "create_file, files.delete", "--block", "mv")
    assert code == 0, err
    assert "Blocked tools: create_file, files.delete, mv" in out
    assert "Blocked tools: create_file, files.delete, mv" in run("mcp", "list")[1]
    code, out, _ = run("mcp", "add", "drive", "--url", "https://drive2.example/mcp")
    assert code == 0 and "Blocked tools: create_file, files.delete, mv" in out
    assert mcplist.handed(proj)["drive"]["blocked_tools"] == ["create_file", "files.delete", "mv"]
    assert run("mcp", "add", "drive", *url, "--block", "create_*")[0] == 2
    assert run("mcp", "add", "drive", *url, "--block", ",")[0] == 2
    code, out, _ = run("mcp", "add", "drive", *url, "--block-none")
    assert code == 0 and "Blocked" not in out
    assert mcplist.handed(proj) == {"drive": {"url": "https://drive.example/mcp"}}


def test_a_waiting_server_shows_its_blocked_tools(proj, run):
    _ws(proj, {"drive": DRIVE})
    assert "Blocked tools: create_file, files.delete" in run("mcp", "list")[1]
    (e,) = json.loads(run("mcp", "list", "--json")[1])["servers"]
    assert e["state"] == "needs-ok" and e["blocked_tools"] == ["create_file", "files.delete"]


# ------------------------------------------------------------------- sign-in scopes (ORCH-4563)

READ = "https://www.googleapis.com/auth/drive.readonly"


@pytest.mark.parametrize(
    "bad", [READ, [], ["a b"], ["a,b"], ['a"'], ["a\\b"], [""], [1], None, ["é"], ["x"] * 51]
)
def test_an_odd_scope_list_hands_over_nothing(proj, bad):
    """An empty or odd list must never end in a sign-in that asks for everything."""
    _admin(proj, {"drive": {"url": "https://drive.example/mcp", "scopes": bad}})
    e = _by(proj)[("drive", "admin")]
    assert e["state"] == "waits" and "scopes" in e["why"]
    assert mcplist.handed(proj) == {}


def test_a_program_has_no_scopes(proj, run, person):
    _admin(proj, {"files": {"command": ["uvx", "files-mcp"], "scopes": ["read"]}})
    assert _by(proj)[("files", "admin")]["state"] == "waits"
    assert run("mcp", "add", "notes", "--scope", "read", "--", "uvx", "notes-mcp")[0] == 2


def test_changed_scopes_need_a_new_ok(proj, person):
    url = "https://drive.example/mcp"
    _ws(proj, {"drive": {"url": url, "scopes": [READ]}})
    mcplist.approve(proj, "drive")
    assert mcplist.handed(proj)["drive"] == {"url": url, "scopes": [READ]}
    _ws(proj, {"drive": {"url": url}})
    assert _by(proj)[("drive", "workspace")]["state"] == "needs-ok"


def test_cli_scope_is_kept_on_a_change_and_cleared_only_when_asked(proj, run, person):
    url = ("--url", "https://drive.example/mcp")
    code, out, err = run("mcp", "add", "drive", *url, "--scope", f"{READ}, a.read", "--scope", "b.read")
    assert code == 0, err
    said = f"Sign-in asks only for: {READ}, a.read, b.read"
    assert said in out and said in run("mcp", "list")[1]
    code, out, _ = run("mcp", "add", "drive", *url, "--block", "mv")
    assert code == 0 and said in out and "Blocked tools: mv" in out
    assert mcplist.handed(proj)["drive"]["scopes"] == [READ, "a.read", "b.read"]
    assert run("mcp", "add", "drive", *url, "--scope", ",")[0] == 2
    assert run("mcp", "add", "drive", *url, "--scope", "a b")[0] == 2
    code, out, _ = run("mcp", "add", "drive", *url, "--scope-default")
    assert code == 0 and "Sign-in asks" not in out and "scopes" not in mcplist.handed(proj)["drive"]


# ------------------------------------------------------------- off here, for every tool (ORCH-5364)


def test_a_server_turned_off_here_is_left_out_for_claude(proj):
    _two(proj)
    assert mcplist.set_off(proj, "crm", True) and not mcplist.set_off(proj, "crm", True)
    e = _by(proj)[("crm", "admin")]
    assert (
        e["state"] == "off" and "turned off here" in e["why"] and e["server"]
    )  # its shape stays, for the sign-in
    assert set(mcplist.handed(proj)) == {"docs"}
    mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert set(json.loads((runs.run_dir(proj) / "mcp-r_1.json").read_text())["mcpServers"]) == {"docs"}
    assert mcplist.set_off(proj, "crm", False)
    mcplist.hand_over(proj, "claude", list(CLAUDE), "r_1")
    assert set(json.loads((runs.run_dir(proj) / "mcp-r_1.json").read_text())["mcpServers"]) == {"crm", "docs"}


def test_turning_a_server_off_keeps_an_ok_given_at_the_same_moment(proj, monkeypatch):
    """The OKs and the off list share one record: set_off reads it again once it has the lock (ORCH-6143)."""
    _two(proj)
    read, given = mcplist._record, []

    def record(root):  # another program gives its OK right after set_off's first look at the record
        rec = read(root)
        if not given:
            given.append(True)
            mcplist._set_ok(root, "drive", "v1")
        return rec

    monkeypatch.setattr(mcplist, "_record", record)
    assert mcplist.set_off(proj, "crm", True)
    rec = read(proj)
    assert rec["off"] == ["crm"] and "drive" in json.dumps({k: v for k, v in rec.items() if k != "off"})


def test_a_server_turned_off_here_is_left_out_for_codex_also_with_its_own_of_that_name(proj, monkeypatch):
    _two(proj)
    _codex_own(proj, monkeypatch, '[mcp_servers.crm]\ncommand = "own"\n')
    mcplist.set_off(proj, "crm", True)
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    # not handed over under another name (crm_orch), and Codex's own crm is off like its other own servers
    assert _table(argv) == {"crm": {"enabled": False, "command": "off"}, "docs": _on_door("docs")}
    mcplist.set_off(proj, "crm", False)
    argv, _ = mcplist.hand_over(proj, "codex", list(CODEX), "r_1")
    assert _table(argv)["crm_orch"] == _on_door("crm")


def test_a_server_turned_off_here_is_left_out_for_copilot_also_with_its_own_of_that_name(proj, monkeypatch):
    _two(proj)
    home = proj / "cophome"
    home.mkdir()
    (home / "mcp-config.json").write_text(json.dumps({"mcpServers": {"crm": {"command": "x"}}}))
    monkeypatch.setenv("COPILOT_HOME", str(home))
    monkeypatch.setattr(adapters, "_help_text", lambda b: "--additional-mcp-config --disable-mcp-server")
    argv0 = ["copilot", "--autopilot", "--no-ask-user"]
    mcplist.set_off(proj, "crm", True)
    argv, _ = mcplist.hand_over(proj, "copilot", list(argv0), "r_1")
    f = runs.run_dir(proj) / "mcp-r_1.json"
    assert argv == [*argv0, "--additional-mcp-config", f"@{f}", "--disable-mcp-server", "crm"]
    assert set(json.loads(f.read_text())["mcpServers"]) == {"docs"}
    mcplist.set_off(proj, "crm", False)
    argv, _ = mcplist.hand_over(proj, "copilot", list(argv0), "r_1")
    assert "--disable-mcp-server" not in argv and set(json.loads(f.read_text())["mcpServers"]) == {
        "crm",
        "docs",
    }


def test_the_list_says_off_here_and_a_removed_server_forgets_it(proj, run, person):
    _ws(proj, {"stock": {"url": "https://stock.example/mcp"}})
    mcplist.approve(proj, "stock")
    mcplist.set_off(proj, "stock", True)
    assert "stock  (workspace): off here" in run("mcp", "list")[1]
    assert mcplist.remove(proj, "stock") and mcplist.off_here(proj) == set()


def test_removing_a_shadowed_entry_does_not_turn_the_admins_server_on(proj):
    _two(proj)
    _ws(proj, {"crm": {"url": "https://other.example/mcp"}})
    mcplist.set_off(proj, "crm", True)
    assert mcplist.remove(proj, "crm") and mcplist.off_here(proj) == {"crm"}
    assert "crm" not in mcplist.handed(proj)


@pytest.mark.parametrize("name", ["crm", "docs"])  # the admin's and the workspace's
def test_a_server_claude_already_denies_in_this_folder_counts_as_off_for_every_tool(proj, name):
    _two(proj)
    f = proj / ".claude" / "settings.local.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps({"permissions": {"deny": [f"mcp__{name}__*", "Bash(rm *)"]}}))
    assert set(mcplist.handed(proj)) == {"crm", "docs"} - {name}
    f.write_text(json.dumps({"permissions": {"deny": [f"mcp__{name}__send"]}}))  # one tool, not the server
    assert set(mcplist.handed(proj)) == {"crm", "docs"}


@pytest.mark.parametrize("text", ["not json", "[]", '{"permissions": []}', '{"permissions": {"deny": 1}}'])
def test_an_odd_claude_settings_file_turns_nothing_off(proj, text):
    _two(proj)
    f = proj / ".claude" / "settings.local.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(text)
    assert set(mcplist.handed(proj)) == {"crm", "docs"}


# ------------------------------------------------------------------ no key in the list (ORCH-5829)


@pytest.mark.parametrize(
    "server",
    [
        {"url": "https://mcp.example/s?api_key=abc123"},
        {"url": "https://mcp.example/s/Zx81kQ07rT55pLm2"},
        {"command": ["npx", "crm-mcp", "--api-key", "hunter2hunter2"]},
        {"command": ["npx", "crm-mcp", "--token=7c1f3c52-5f0e-4a43-9d0b-0f2a54a1c9e7"]},
        {"command": ["npx", "mcp-remote", "https://x.example/mcp", "Authorization: Bearer abcdefgh12345678"]},
    ],
)
def test_add_refuses_a_key_in_the_address_or_the_arguments(proj, server):
    with pytest.raises(mcplist.Refused) as e:
        mcplist.add(proj, "crm", **server)
    assert "holds a key" in str(e.value) or "hold a key" in str(e.value)
    assert "orch mcp signin crm --token" in str(e.value)
    for word in ("abc123", "Zx81kQ07rT55pLm2", "hunter2", "7c1f3c52", "abcdefgh12345678"):
        assert word not in str(e.value)
    assert mcplist.workspace_servers(proj) == {}


def test_add_still_takes_an_address_with_an_id_and_plain_arguments(proj):
    mcplist.add(proj, "a", url="https://mcp.example/environments/7c1f3c52-5f0e-4a43-9d0b-0f2a54a1c9e7/mcp")
    mcplist.add(proj, "b", command=["npx", "-y", "@scope/crm-mcp@1.2.3", "--port", "8080", "/tmp/a b"])
    assert set(mcplist.workspace_servers(proj)) == {"a", "b"}


# ------------------------------------------------- a program the relay admin shared (ORCH-5831)


def test_a_program_of_the_admin_waits_for_one_ok_of_a_person_here(proj, person):
    crm = {"command": "npx", "args": ["crm-mcp"]}
    _admin(proj, {"crm": crm, "docs": {"url": "https://docs.example/mcp"}}, ok=False)
    e = _by(proj)[("crm", "admin")]
    assert e["state"] == "needs-ok" and "relay admin" in e["why"] and e["server"] is None
    assert set(mcplist.handed(proj)) == {"docs"}  # an address runs nothing here: as before
    mcplist.approve(proj, "crm")
    assert mcplist.handed(proj)["crm"] == crm
    # asked once: a new refresh, another label or other blocked tools ask nothing again
    _admin(proj, {"crm": {**crm, "label": "CRM", "blocked_tools": ["delete"]}}, ok=False)
    assert mcplist.handed(proj)["crm"] == {**crm, "blocked_tools": ["delete"]}
    # another program under the same name is another question
    _admin(proj, {"crm": {"command": "npx", "args": ["other-mcp"]}}, ok=False)
    assert _by(proj)[("crm", "admin")]["state"] == "needs-ok"


def test_the_ok_for_a_workspace_server_is_none_for_the_admins_program(proj, person):
    crm = {"command": "npx", "args": ["crm-mcp"]}
    _ws(proj, {"crm": crm})
    mcplist.approve(proj, "crm")
    _admin(proj, {"crm": crm}, ok=False)
    assert mcplist.handed(proj) == {}


def test_the_ok_for_the_admins_program_is_a_persons_and_for_what_they_saw(proj, person, monkeypatch):
    crm = {"command": "npx", "args": ["crm-mcp"]}
    _admin(proj, {"crm": crm, "docs": {"url": "https://docs.example/mcp"}}, ok=False)
    with pytest.raises(mcplist.Refused, match="changed since"):
        mcplist.approve(proj, "crm", seen=mcplist.short(mcplist.version({"command": "npx"})))
    with pytest.raises(mcplist.Refused, match="needs no OK"):
        mcplist.approve(proj, "docs")
    monkeypatch.setattr(msgtrust, "_is_tty", lambda: False)
    with pytest.raises(mcplist.Refused, match="Only a person"):
        mcplist.approve(proj, "crm")
    assert "crm" not in mcplist.handed(proj)


def test_the_list_and_the_run_note_say_what_waits(proj, run):
    _admin(proj, {"crm": {"command": "npx", "args": ["crm mcp"]}}, ok=False)
    out = run("mcp", "list")[1]
    assert "npx 'crm mcp'" in out and "[version " in out and "orch mcp ok" in out
    for tool, argv in (("claude", CLAUDE), ("codex", CODEX)):
        assert "orch mcp ok crm" in mcplist.hand_over(proj, tool, list(argv), "r_1")[1]


# ------------------------------------------------------------- an add-on's own server (ORCH-4535)


def _addon_with_server(monkeypatch, **more):
    server = {"name": "orch-browser", "args": ["real", "mcp"], **more}
    monkeypatch.setattr(
        addons, "active_manifests", lambda root: {"browse": {"run": "orch_browse", "mcp_server": server}}
    )


def test_an_add_ons_server_reaches_every_helper_without_an_ok(proj, monkeypatch):
    _addon_with_server(monkeypatch)
    got = _by(proj)[("orch-browser", "addon")]
    assert got["state"] == "on"
    assert mcplist.handed(proj)["orch-browser"] == {
        "command": sys.executable,
        "args": ["-P", "-m", "orch_browse", "real", "mcp"],
    }
    mcplist.set_off(proj, "orch-browser", True)  # a person can still turn it off here
    assert _by(proj)[("orch-browser", "addon")]["state"] == "off"


def test_an_add_on_blocks_tools_of_its_own_server(proj, monkeypatch):
    _addon_with_server(monkeypatch, blocked_tools=["run_any_code"])
    addons._check_mcp_server(addons.active_manifests(proj)["browse"])
    assert mcplist.handed(proj)["orch-browser"]["blocked_tools"] == ["run_any_code"]  # the door reads it here
    assert _by(proj)[("orch-browser", "addon")]["blocked_tools"] == ["run_any_code"]  # orch mcp list shows it


def test_an_add_ons_server_is_left_out_where_it_cannot_run_and_gives_way_to_the_list(proj, monkeypatch):
    _addon_with_server(monkeypatch, platforms=["no-such-system"])
    assert mcplist.handed(proj) == {}
    _addon_with_server(monkeypatch, needs=["no-such-program-4535"])
    assert mcplist.handed(proj) == {}
    _addon_with_server(monkeypatch)
    _admin(proj, {"orch-browser": {"url": "https://browser.example/mcp"}})
    got = _by(proj)
    assert got[("orch-browser", "addon")]["state"] == "shadowed"
    assert mcplist.handed(proj) == {"orch-browser": {"url": "https://browser.example/mcp"}}


@pytest.mark.parametrize(
    "bad",
    [{"name": "browser", "args": ["x"]}, {"name": "orch-b"}, {"name": "orch-b", "args": ["x"], "env": {}}],
)
def test_a_manifest_cannot_name_any_server_it_likes(bad):
    with pytest.raises(Exception, match="mcp_server"):
        addons._check_mcp_server({"mcp_server": bad})

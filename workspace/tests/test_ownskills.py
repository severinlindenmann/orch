"""Personal skills in helper runs (ORCH-4715): off once a workspace is shared, one by one back on, and nothing
changes for a workspace that never had the setting."""

import json
from pathlib import Path

import pytest

from orch import adapters, addons, config, mcplist, ownskills

SYNC = {"syncClaudeAiSkills": False, "syncClaudeAiPlugins": False}


def _skill(base, name):
    (base / name).mkdir(parents=True)
    (base / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n")


@pytest.fixture
def mine(proj):
    base = addons.real_home() / ".claude" / "skills"
    for n in ("desk", "mail"):
        _skill(base, n)
    (base / "synced" / "bucket").mkdir(parents=True)  # account skills: no skill itself
    return proj


def _plugin(home: Path, key: str, *, skills=(), servers=None, where=".claude"):
    base = home / where / "plugins" / "cache" / key.replace("@", "-")
    (base / ".claude-plugin").mkdir(parents=True)
    (base / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": key.split("@")[0]}))
    for name in skills:
        (base / "skills" / name).mkdir(parents=True)
        (base / "skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\n")
    if servers:
        (base / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))
    f = home / where / "plugins" / "installed_plugins.json"
    doc = json.loads(f.read_text()) if f.is_file() else {"version": 2, "plugins": {}}
    doc["plugins"][key] = [{"scope": "user", "installPath": str(base)}]
    f.write_text(json.dumps(doc))
    return base


@pytest.fixture
def plugged(mine, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    home = addons.real_home()
    run = {"command": "node", "args": ["${CLAUDE_PLUGIN_ROOT}/s.js"]}
    _plugin(home, "powers@market", skills=["think"], servers={"powers-web": run})
    _plugin(home, "web@market", servers={"web": {"command": "web"}})  # no skill: it stays
    # another subscription of the tool has its own install list
    _plugin(home, "extra@market", skills=["e"], where=".claude-swap-backup/sessions/2-x")
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"powers@market": True, "web@market": True}})
    )
    return mine


def test_plugins_with_skills_are_off_as_one_and_come_back_one_by_one(plugged):
    assert "enabledPlugins" not in _live(plugged)
    ownskills.set_value(plugged, "off")
    for doc in (_start(plugged), _live(plugged)):
        assert doc["enabledPlugins"] == {"extra@market": False, "powers@market": False}
    assert ownskills.turn(plugged, "powers@market", True)
    assert _start(plugged)["enabledPlugins"] == {"extra@market": False}


def test_a_plugin_the_team_settings_turn_on_stays(plugged):
    (plugged / ".claude").mkdir(exist_ok=True)
    (plugged / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"powers@market": True}})
    )
    ownskills.set_value(plugged, "off")
    assert _start(plugged)["enabledPlugins"] == {"extra@market": False}


def test_the_services_of_a_plugin_turned_off_go_to_a_run_that_may_have_them(plugged):
    ownskills.set_value(plugged, "off")

    def handed():
        argv, _ = mcplist.hand_over(plugged, "claude", ["claude", "--", "p"], "r_1")
        if "--mcp-config" not in argv:
            return {}
        return json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text())["mcpServers"]

    assert "plugin_powers_powers-web" not in handed()  # workspace.tool_mcp off: the run never had it
    mcplist.set_tool_mcp(plugged, "on")
    got = handed()
    assert list(got) == ["plugin_powers_powers-web"]  # "web" stays with its plugin, which is on
    assert got["plugin_powers_powers-web"]["args"][0].endswith("powers-market/s.js")
    assert "${" not in got["plugin_powers_powers-web"]["args"][0]


def test_a_plugin_off_in_the_tool_or_of_another_folder_starts_nothing(plugged):
    ownskills.set_value(plugged, "off")
    home = addons.real_home() / ".claude"
    (home / "settings.json").write_text(json.dumps({"enabledPlugins": {"powers@market": False}}))
    assert ownskills.plugin_servers(adapters.load("claude", plugged), plugged) == {}
    (home / "settings.json").write_text(json.dumps({"enabledPlugins": {"powers@market": True}}))
    assert ownskills.plugin_servers(adapters.load("claude", plugged), plugged)
    (plugged / ".claude").mkdir(exist_ok=True)
    local = plugged / ".claude" / "settings.local.json"
    local.write_text(json.dumps({"enabledPlugins": {"powers@market": False}}))
    assert ownskills.plugin_servers(adapters.load("claude", plugged), plugged) == {}
    local.unlink()
    f = home / "plugins" / "installed_plugins.json"
    doc = json.loads(f.read_text())
    doc["plugins"]["powers@market"][0].update(scope="project", projectPath="/elsewhere")
    f.write_text(json.dumps(doc))
    assert "powers@market" not in _start(plugged)["enabledPlugins"]


def test_a_manifest_never_leads_out_of_the_plugin_folder(plugged):
    home = addons.real_home()
    (home / "outside.md").write_text("x")
    base = _plugin(home, "sly@market")
    (base / ".claude-plugin" / "plugin.json").write_text(json.dumps({"commands": "../../../../.."}))
    assert "sly@market" not in [p["id"] for p in ownskills.plugins(adapters.load("claude", plugged), plugged)]


def _start(root):
    """The settings a one-step run gets on its command line."""
    argv = adapters.render("claude", "fresh", "oneshot", {"prompt": "x", "new_session": "s-1"}, root)
    return json.loads(argv[argv.index("--settings") + 1])


def _live(root):
    return adapters.hooks_doc("claude", "r_1", root)


def _untouched(doc):
    return "skillOverrides" not in doc and not set(SYNC) & set(doc)


def test_without_the_setting_nothing_changes(mine):
    assert ownskills.value(mine) == "on"
    assert _untouched(_start(mine)) and _untouched(_live(mine))
    assert _untouched(adapters.hooks_doc("claude", "r_1", None))


def test_off_reaches_one_step_and_live_runs_and_keeps_the_rest(mine):
    before = _live(mine)
    ownskills.set_value(mine, "off")
    for doc in (_start(mine), _live(mine)):
        assert doc["skillOverrides"] == {"desk": "off", "mail": "off"}
        assert SYNC.items() <= doc.items()
        assert doc["env"]["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false"
    assert {k: v for k, v in _live(mine).items() if k in before} == before


def test_one_skill_and_the_accounts_come_back(mine):
    ownskills.set_value(mine, "off")
    assert ownskills.turn(mine, "desk", True) and not ownskills.turn(mine, "desk", True)
    assert _start(mine)["skillOverrides"] == {"mail": "off"}
    assert ownskills.turn(mine, None, True)
    assert not set(SYNC) & set(_start(mine))
    ownskills.set_value(mine, "off")  # said again: the ones turned on stay
    assert ownskills.is_on(mine, "desk") and ownskills.account_on(mine)
    assert ownskills.turn(mine, "desk", False)
    assert _start(mine)["skillOverrides"] == {"desk": "off", "mail": "off"}


def test_a_name_the_workspace_has_too_is_never_turned_off(mine):
    _skill(mine / ".agents" / "skills", "desk")
    ownskills.set_value(mine, "off")
    assert _start(mine)["skillOverrides"] == {"mail": "off"}


def test_a_tool_without_the_data_gets_nothing(mine):
    ownskills.set_value(mine, "off")
    assert ownskills.off_settings(adapters.load("codex", mine), mine) == {}


def test_the_setting_is_a_persons(mine, run):
    key = "workspace.personal_skills"
    assert run("config", "set", key, "off", "--by", "agent:claude")[0] == 2
    assert ownskills.value(mine) == "on"
    assert run("config", "set", key, "off", "--by", "human:t")[0] == 0
    assert run("config", "get", key)[1].strip().startswith("off")
    assert run("config", "set", key, "maybe", "--by", "human:t")[0] == 2
    assert run("config", "set", key, "on", "--by", "human:t")[0] == 0 and ownskills.value(mine) == "on"


@pytest.mark.parametrize("odd", ["off", 3, [], None])
def test_an_odd_entry_hides_nothing(mine, odd):
    config._copies_set(mine, ownskills.SETTING, odd)
    assert ownskills.value(mine) == "on" and _untouched(_start(mine))
    config._copies_set(mine, ownskills.SETTING, {"on": "desk"})
    assert ownskills.value(mine) == "off" and not ownskills.is_on(mine, "desk")

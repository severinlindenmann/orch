"""Skills add-on, ORCH-4715: this computer's skills and the account's while the workspace has personal skills off."""

import json

from orch import adapters, ownskills

from orch_skills import cli, model

MINE = "skill:mine:status-page"
ACCOUNT = "skill:account:account-skills"


def _row(ws, item_id):
    return next((i for i in model.build(ws)["skills"] if i["id"] == item_id), None)


def _act(ws, verb, target):
    return cli.main(["--dir", str(ws), "act", verb, "--by", "human:Anna", "--json", "--", target])


def _settings(ws):
    f = ws / ".claude/settings.local.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _hidden(ws):
    return (adapters.hooks_doc("claude", "r_1", ws) or {}).get("skillOverrides", {})


def test_the_page_is_as_before_without_the_setting(ws):
    assert _row(ws, MINE)["on"] and _row(ws, ACCOUNT) is None
    assert _act(ws, "off", MINE) == 0
    assert _settings(ws)["skillOverrides"] == {"status-page": "off"}


def test_own_skills_show_off_and_a_person_turns_one_on_and_off(ws):
    ownskills.set_value(ws, "off")
    row = _row(ws, MINE)
    assert row["on"] is False and row["can_off"] and row["tools"] == {"Claude": "off"} and row["problems"] == []
    assert _hidden(ws) == {"status-page": "off"}
    before = _settings(ws)
    assert _act(ws, "on", MINE) == 0
    assert _row(ws, MINE)["on"] and _hidden(ws) == {}
    assert _act(ws, "off", MINE) == 0
    assert not _row(ws, MINE)["on"] and _hidden(ws) == {"status-page": "off"}
    assert _settings(ws) == before  # the folder's own settings are not used for this


def test_turn_on_also_takes_away_the_line_orch_wrote_before(ws):
    assert _act(ws, "off", MINE) == 0
    ownskills.set_value(ws, "off")
    assert _act(ws, "on", MINE) == 0
    assert _row(ws, MINE)["on"] and "skillOverrides" not in _settings(ws)


def test_the_accounts_skills_are_one_row(ws):
    ownskills.set_value(ws, "off")
    row = _row(ws, ACCOUNT)
    assert row["name"] == "Claude account skills" and row["on"] is False and row["can_off"] and not row["can_delete"]
    assert _act(ws, "on", ACCOUNT) == 0
    assert _row(ws, ACCOUNT)["on"] and ownskills.account_on(ws)
    assert _act(ws, "off", ACCOUNT) == 0 and not ownskills.account_on(ws)


def test_a_helper_cannot_turn_them_on(ws, monkeypatch):
    ownskills.set_value(ws, "off")
    monkeypatch.setenv("ORCH_RUN", "r_1")
    assert cli.main(["--dir", str(ws), "on", MINE, "--json"]) == 2
    assert not ownskills.is_on(ws, "status-page")


def test_the_workspaces_own_skills_stay_on(ws):
    ownskills.set_value(ws, "off")
    assert _row(ws, "skill:workspace:release-walk")["on"] and _row(ws, "skill:admin:github")["on"]


def test_a_tool_that_cannot_hide_them_is_shown_as_it_is(ws, monkeypatch):
    """A skill only Codex reads stays on; one both tools read says that Codex still sees it."""
    from orch import addons

    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": n, "label": n.title(), "found": True, "version": None} for n in ("claude", "codex")],
    )
    known = adapters.folder_switches()
    folder = next(d for d in known["codex"]["skill_dirs"] if d not in known["claude"]["skill_dirs"])
    only = adapters.Path(folder.replace("{home}", str(addons.real_home()))) / "codex-only"
    only.mkdir(parents=True)
    (only / "SKILL.md").write_text("---\nname: codex-only\ndescription: Only for the other tool here.\n---\n")
    ownskills.set_value(ws, "off")
    assert _row(ws, "skill:mine:codex-only")["on"] is True
    row = _row(ws, MINE)
    assert row["on"] is False and row["tools"]["Claude"] == "off"


def _plugin(home, key, skill):
    """A plugin installed in the tool (ORCH-7070): its folder and the tool's install list."""
    base = home / "plugins" / "cache" / key.replace("@", "-")
    (base / "skills" / skill).mkdir(parents=True)
    (base / "skills" / skill / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: x\n---\n")
    doc = {"version": 2, "plugins": {key: [{"scope": "user", "installPath": str(base)}]}}
    (home / "plugins" / "installed_plugins.json").write_text(json.dumps(doc))
    (home / "settings.json").write_text(json.dumps({"enabledPlugins": {key: True}}))


def test_a_plugins_skills_are_one_row_with_one_switch(ws, monkeypatch):
    from pathlib import Path

    from orch import addons

    home = addons.real_home()
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    _plugin(Path(home) / ".claude", "powers@market", "think")
    row_id = "skill:plugin:powers@market"
    row = _row(ws, row_id)
    assert row["on"] and not row["can_off"] and "turn the plugin off in Claude" in row["locked"]
    ownskills.set_value(ws, "off")
    row = _row(ws, row_id)
    assert row["on"] is False and row["can_off"] and not row["can_delete"] and "think" in row["description"]
    assert _act(ws, "on", row_id) == 0
    assert _row(ws, row_id)["on"] and ownskills.is_on(ws, "powers@market") and not ownskills.account_on(ws)
    assert "enabledPlugins" not in adapters.hooks_doc("claude", "r_1", ws)
    assert _act(ws, "off", row_id) == 0
    assert adapters.hooks_doc("claude", "r_1", ws)["enabledPlugins"] == {"powers@market": False}

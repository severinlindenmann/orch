"""Personal skills in helper runs (ORCH-4715): off once a workspace is shared, one by one back on, and nothing
changes for a workspace that never had the setting."""

import json

import pytest

from orch import adapters, addons, config, ownskills, people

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


def test_the_second_person_turns_them_off_and_says_so(mine, run):
    assert run("people", "on", "--name", "Sev", "--by", "human:Sev")[0] == 0
    assert ownskills.value(mine) == "on"  # the owner alone: not shared
    code, out, _ = run("people", "add", "Lea", "--by", "human:Sev")
    assert code == 0 and "orch config set workspace.personal_skills on" in out
    assert ownskills.value(mine) == "off"
    ownskills.turn(mine, "desk", True)
    code, out, _ = run("people", "add", "Tom", "--by", "human:Sev")
    assert code == 0 and "personal skills" not in out and ownskills.is_on(mine, "desk")


def test_a_workspace_already_shared_keeps_its_skills(mine):
    people.turn_on(mine, "Sev")
    people.add(mine, "Lea")
    config._copies_set(mine, ownskills.SETTING, None)  # as shared before this version
    people.add(mine, "Tom")
    assert ownskills.value(mine) == "on" and _untouched(_start(mine))
    for who in ("Lea", "Tom"):
        people.remove(mine, who)
    people.add(mine, "Kim")  # down to one person in between: still a workspace that was shared before
    assert ownskills.value(mine) == "on"


def test_a_persons_on_stays_when_someone_is_added(mine):
    people.turn_on(mine, "Sev")
    ownskills.set_value(mine, "on")
    assert "personal_skills_off" not in people.add(mine, "Lea")
    assert ownskills.value(mine) == "on"


def test_the_person_is_added_even_when_the_setting_cannot_be_kept(mine, monkeypatch):
    people.turn_on(mine, "Sev")

    def broken(*_):
        raise OSError("disk full")

    monkeypatch.setattr(config, "_copies_set", broken)
    assert people.add(mine, "Lea")["name"] == "Lea"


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

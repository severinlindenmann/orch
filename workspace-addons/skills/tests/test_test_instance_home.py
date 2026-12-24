"""ORCH-5290: a test instance (HOME and ORCH_HOME under ~/.orch-test, ORCH_HOME_STRICT=1) shows and changes its
own personal skills, never the ones of the real account."""

import json
import os
import shutil

import pytest

from orch_skills import bin as skill_bin
from orch_skills import cli, edit, model
from orch_skills.switches import Refused

SKILL = "---\nname: {0}\ndescription: A skill of this person for the test here.\n---\n# {0}\n"


def _files(folder):
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and ".orch-test" not in p.relative_to(folder).parts
    }


@pytest.fixture
def instance(ws, tmp_path, monkeypatch):
    """(workspace, the account's home, the test's home): one skill in each home, a server and rules in the real."""
    from orch import home as orch_home

    acct = tmp_path / "home"  # ws fakes this as the account's home; it holds the skill status-page
    own = acct / ".orch-test" / "job"
    for base, name in ((acct, "real-only"), (own, "test-only")):
        folder = base / ".claude" / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(SKILL.format(name), encoding="utf-8")
    (acct / ".claude.json").write_text(json.dumps({"mcpServers": {"real-server": {"command": "x"}}}))
    monkeypatch.setattr(orch_home, "install_kind", lambda: "test")
    for name in ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(name, str(own))
    monkeypatch.setenv("ORCH_HOME", str(own / "orch"))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    return ws, acct, own


def test_the_page_lists_nothing_of_the_real_account(instance):
    ws, _acct, _own = instance
    data = model.build(ws)
    assert [i["name"] for i in data["skills"] if i["where"] == "mine"] == ["test-only"]
    text = json.dumps(data)
    for real in ("real-only", "status-page", "real-server", "Your rules for every project"):
        assert real not in text


def test_turn_off_delete_and_restore_stay_in_the_test_home(instance):
    ws, acct, own = instance
    before = _files(acct)
    mine = own / ".claude" / "skills" / "test-only"
    for verb in ("off", "on"):
        argv = ["--dir", str(ws), "act", verb, "--by", "human:Anna", "--json", "--", "skill:mine:test-only"]
        assert cli.main(argv) == 0
        row = next(i for i in model.build(ws)["skills"] if i["name"] == "test-only")
        assert row["on"] is (verb == "on")
    row = model.delete(ws, "skill:mine:test-only", "human:Anna")["bin"]
    assert not mine.exists() and row["from"] == "~/.claude/skills/test-only"
    model.restore(ws, row["id"], "human:Anna")
    assert mine.is_dir()
    assert _files(acct) == before


def test_a_real_skill_cannot_be_named_there(instance):
    ws, acct, _own = instance
    before = _files(acct)
    for act in (
        lambda: model.delete(ws, "skill:mine:real-only", "human:Anna"),
        lambda: model.turn(ws, "skill:mine:real-only", False),
        lambda: skill_bin.source_folder(ws, "mine", "real-only"),
        lambda: skill_bin._place_of(ws, "mine", str(acct / ".claude/skills/real-only"), None),
    ):
        with pytest.raises(Refused):
            act()
    assert _files(acct) == before


def test_edit_reaches_no_personal_skill(instance):
    ws, acct, own = instance
    before_real, before_own = _files(acct), _files(own)
    assert {c["where"] for c in edit.candidates(ws)} <= {"workspace"}
    for name in ("real-only", "test-only"):
        target = edit.edit_id("skill", "mine", name, f".claude/skills/{name}/SKILL.md")
        with pytest.raises(Refused, match="cannot be edited here"):
            edit.save(ws, target, "0" * 64, {"text": "changed"}, "human:Anna", set())
    assert _files(acct) == before_real and _files(own) == before_own


@pytest.mark.skipif(os.name == "nt", reason="links need rights on Windows")
@pytest.mark.parametrize("linked", [".claude", ".claude/skills"])
def test_a_folder_linked_back_to_the_account_is_left_alone(instance, linked):
    ws, acct, own = instance
    before = _files(acct)
    shutil.rmtree(own / linked)
    (own / linked).symlink_to(acct / linked)
    assert "real-only" not in json.dumps(model.build(ws))
    with pytest.raises(Refused):
        model.delete(ws, "skill:mine:real-only", "human:Anna")
    assert _files(acct) == before

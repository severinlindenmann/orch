"""Skills add-on: every turn, remove, restore, delete and new is safe to repeat (a second click, a retry, a helper
that runs the command twice) and leaves the files as the first one did."""

import contextlib
import json
import os
import sys

import pytest

from orch_skills import bin as skill_bin
from orch_skills import cli, model, switches


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _offer(ws, **offered):
    d = ws / ".orch/secrets"
    d.mkdir(parents=True, exist_ok=True)
    (d / "shared.json").write_text(json.dumps({"version": 5, "skills": list(offered), "offered": offered}))


def test_turning_a_workspace_skill_off_and_on_twice_changes_once(ws):
    t = "skill:workspace:release-walk"
    assert model.turn(ws, t, on=True)["changed"] is False  # already on: nothing written
    assert not (ws / ".claude/settings.local.json").exists()
    assert model.turn(ws, t, on=False)["changed"] is True
    off = _tree(ws / ".claude")
    assert model.turn(ws, t, on=False)["changed"] is False
    assert _tree(ws / ".claude") == off
    assert model.turn(ws, t, on=True)["changed"] is True
    assert model.turn(ws, t, on=True)["changed"] is False
    assert json.loads((ws / ".claude/settings.local.json").read_text()) == {}


def test_turning_a_linked_skill_on_when_it_never_was_off_writes_no_list(ws):
    assert model.turn(ws, "skill:orch:orch-hello", on=True)["changed"] is False
    assert (ws / ".agents/skills/orch-hello").exists()


def test_removing_a_shared_skill_twice_is_refused_and_keeps_the_list(ws):
    from orch_skills import shared

    _offer(ws, github=2)
    model.act(ws, "remove", "skill:admin:github")
    listed = (ws / ".orch/skills-removed.json").read_bytes()
    assert shared.remove(ws, "github") is False
    with pytest.raises(switches.Refused, match="not possible here"):
        model.act(ws, "remove", "skill:admin:github")
    assert (ws / ".orch/skills-removed.json").read_bytes() == listed


def test_getting_a_removed_skill_back_twice_changes_nothing_the_second_time(ws):
    from orch_skills import shared

    _offer(ws, github=2)
    model.act(ws, "remove", "skill:admin:github")
    assert "comes back" in shared.restore(ws, "github")
    assert shared.restore(ws, "github") == "github was not removed here. Nothing changed."
    assert json.loads((ws / ".orch/skills-removed.json").read_text())["skills"] == {}


def test_the_bin_takes_a_skill_once_and_gives_it_back_once(ws):
    folder = ws / ".agents/skills/release-walk"
    before = _tree(folder)
    row = model.delete(ws, "skill:workspace:release-walk", "human:Anna")["bin"]
    with pytest.raises(switches.Refused):
        model.delete(ws, "skill:workspace:release-walk", "human:Anna")
    assert len(model.build(ws)["bin"]) == 1
    model.restore(ws, row["id"], "human:Anna")
    with pytest.raises(switches.Refused, match="not in the bin"):
        model.restore(ws, row["id"], "human:Anna")
    assert _tree(folder) == before and model.build(ws)["bin"] == []


def test_a_second_new_skill_of_the_same_name_is_refused_and_keeps_the_first(ws):
    first = model.new_skill(ws, "weekly-report", "human:Anna")
    path = ws / ".agents/skills/weekly-report/SKILL.md"
    text = path.read_text()
    assert first
    with pytest.raises(switches.Refused, match="already here"):
        model.new_skill(ws, "weekly-report", "human:Bo")
    assert path.read_text() == text


def test_a_deleted_skills_name_can_be_made_new_again_and_restore_never_replaces_it(ws):
    row = model.delete(ws, "skill:workspace:release-walk", "human:Anna")["bin"]
    model.new_skill(ws, "release-walk", "human:Anna")
    mine = (ws / ".agents/skills/release-walk/SKILL.md").read_text()
    with pytest.raises(switches.Refused):
        model.restore(ws, row["id"], "human:Anna")
    assert (ws / ".agents/skills/release-walk/SKILL.md").read_text() == mine
    assert [r["id"] for r in model.build(ws)["bin"]] == [row["id"]]
    assert skill_bin.rows(ws)


def test_the_cli_repeats_turn_off_and_on_with_the_same_exit_code(ws, capsys):
    for verb, changed in (("off", [True, False]), ("on", [True, False])):
        for want in changed:
            assert (
                cli.main(["--dir", str(ws), verb, "--by", "human:Anna", "--json", "--", "skill:workspace:release-walk"])
                == 0
            )
            assert json.loads(capsys.readouterr().out)["changed"] is want


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="a folder's mode holds its files here")
@pytest.mark.parametrize("mode", [0o500, 0o000])  # 000: rmtree fails at os.open, which takes more than a path
def test_a_remove_that_cannot_delete_every_file_says_why_and_the_next_remove_finishes_it(ws, capsys, monkeypatch, mode):
    from orch_skills import shared

    _offer(ws, github=2)
    stuck = ws / ".agents/skills/github/scripts"
    stuck.mkdir()
    (stuck / "run.sh").write_text("echo hi\n")
    stuck.chmod(mode)  # its file cannot be deleted, like a file another program holds open on Windows
    try:
        with monkeypatch.context() as m:
            m.setattr(os, "chmod", lambda *a, **k: None)  # and orch cannot open the folder up either
            assert cli.main(["--dir", str(ws), "act", "remove", "--by", "human:Anna", "--", "skill:admin:github"]) == 2
        err = capsys.readouterr().err
        assert "Traceback" not in err and "Close the program that uses them, then remove github again" in err
        assert (ws / ".agents/skills/github/.orch-shared").is_file()  # the mark stays, so a retry still knows it
        assert not os.path.lexists(ws / ".claude/skills/github")  # helpers no longer see it
        assert json.loads((ws / ".orch/skills-removed.json").read_text())["skills"] == {"github": 2}
        github = [i for i in model.build(ws)["skills"] if i["name"] == "github"]
        assert len(github) == 1 and github[0]["actions"] == ["remove", "restore"]  # shown once, Remove finishes it
    finally:
        stuck.chmod(0o700)
    assert model.act(ws, "remove", "skill:admin:github")["changed"] is True
    assert not (ws / ".agents/skills/github").exists()
    assert json.loads((ws / ".orch/skills-removed.json").read_text())["skills"] == {"github": 2}
    assert shared.remove(ws, "github") is False


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="a folder's mode holds its files here")
@pytest.mark.parametrize("mode", [0o500, 0o000])
def test_a_remove_opens_sub_folders_that_are_read_only_or_cannot_be_read(ws, mode):
    """ORCH-5495: for a folder that cannot be read rmtree hands its error handler os.open; calling that again with
    the path alone was a TypeError, after the name was already on the removed list."""
    _offer(ws, github=2)
    deep = ws / ".agents/skills/github/scripts/deep"
    deep.mkdir(parents=True)
    (deep / "run.sh").write_text("echo hi\n")
    deep.chmod(mode)
    deep.parent.chmod(mode)
    try:
        assert model.act(ws, "remove", "skill:admin:github")["changed"] is True
    finally:
        with contextlib.suppress(OSError):
            deep.parent.chmod(0o700)
            deep.chmod(0o700)
    assert not (ws / ".agents/skills/github").exists()
    assert not os.path.lexists(ws / ".claude/skills/github")

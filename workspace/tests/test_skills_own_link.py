"""ORCH-3309: the workspace's own skills in .agents/skills reach every agent kind. Codex and the others read
.agents/skills; Claude reads .claude/skills, so orch links each own skill there (a copy where links are not
allowed, as on Windows) at init, at helper start, after the Skills page's clicks and on orch update."""

import os
import subprocess
import sys

import pytest

from orch import adapters, cli_leave, harness, runs, skills, worktrees


@pytest.fixture(autouse=True)
def claude_found(monkeypatch):
    monkeypatch.setattr(
        adapters,
        "detect",
        lambda **_: [{"name": "claude", "label": "Claude", "found": True, "version": None}],
    )


def _harness_skill(proj, tmp_path, name):
    src = tmp_path / "src" / name
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text(f"---\nname: {name}\ndescription: The {name} skill for tests.\n---\n")
    skills.install_skill(proj, name, src)


def _own(root, name, text=None):
    d = root / ".agents" / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(text or f"---\nname: {name}\ndescription: The {name} skill.\n---\n")
    return d


def _seen(root, where, name):
    return (root / where / name / "SKILL.md").is_file()


@pytest.fixture
def ws(proj, tmp_path):
    _harness_skill(proj, tmp_path, "orch")
    return proj


def test_own_skills_reach_claude(ws):
    _own(ws, "picks")
    _own(ws, "travel-budget")
    skills.apply_agent_files(ws)
    for n in ("picks", "travel-budget"):
        assert _seen(ws, ".claude/skills", n)
        assert (ws / ".agents/skills" / n).is_dir() and not harness.is_link(ws / ".agents/skills" / n)
    assert skills.missing_links(ws) == []


def test_only_real_own_skills_are_linked(ws):
    _own(ws, "picks")
    (ws / ".agents/skills/notes").mkdir()  # no SKILL.md: not a skill
    shared = _own(ws, "from-admin")
    (shared / ".orch-shared").write_text("")
    assert [p.name for p in skills.own_skills(ws)] == ["picks"]


def test_a_skill_of_the_persons_in_claude_stays(ws):
    _own(ws, "picks")
    mine = ws / ".claude/skills/picks"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("my own Claude copy")
    skills.apply_agent_files(ws)  # no refusal: the person's folder stays as it is
    assert not harness.is_link(mine) and (mine / "SKILL.md").read_text() == "my own Claude copy"


def test_a_team_link_of_the_whole_folder_is_left(ws):
    _own(ws, "picks")
    (ws / ".claude").mkdir()
    if sys.platform == "win32":
        pytest.skip("symlink")
    (ws / ".claude/skills").symlink_to(ws / ".agents/skills", target_is_directory=True)
    skills.apply_agent_files(ws)
    assert (ws / ".claude/skills").is_symlink() and _seen(ws, ".claude/skills", "picks")
    assert skills.missing_links(ws) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symlink")
def test_a_deleted_own_skill_loses_its_link(ws):
    import shutil

    d = _own(ws, "picks")
    skills.apply_agent_files(ws)
    assert (ws / ".claude/skills/picks").is_symlink()
    shutil.rmtree(d)
    skills.apply_agent_files(ws)
    assert not os.path.lexists(ws / ".claude/skills/picks")


@pytest.fixture
def no_links(monkeypatch):
    """Windows rules everywhere: no links, so orch keeps copies (harness._link_dir)."""

    def refuse(*_a, **_k):
        raise OSError("no symlinks here")

    monkeypatch.setattr(harness.os, "symlink", refuse)


def test_without_links_an_own_skill_is_a_copy_that_follows_edits(ws, no_links):
    _own(ws, "reise-budget", "v1")
    skills.apply_agent_files(ws)
    dest = ws / ".claude/skills/reise-budget"
    assert not dest.is_symlink() and (dest / harness.COPY_MARK).is_file()
    assert (dest / "SKILL.md").read_text() == "v1"
    _own(ws, "reise-budget", "v2")  # the person edits the skill
    skills.apply_agent_files(ws)
    assert (dest / "SKILL.md").read_text() == "v2"
    assert (ws / ".agents/skills/reise-budget/SKILL.md").read_text() == "v2"  # the source is never touched


def test_without_links_a_deleted_own_skill_loses_its_copy(ws, no_links):
    import shutil

    d = _own(ws, "picks")
    mine = ws / ".claude/skills/kept"  # a folder of the person's with the copy mark but their own edits
    skills.apply_agent_files(ws)
    assert (ws / ".claude/skills/picks" / harness.COPY_MARK).is_file()
    mine.mkdir(parents=True)
    (mine / harness.COPY_MARK).write_text("x\n")
    (mine / "SKILL.md").write_text("mine")
    shutil.rmtree(d)
    skills.apply_agent_files(ws)
    assert not (ws / ".claude/skills/picks").exists()
    assert (mine / "SKILL.md").read_text() == "mine"


def test_a_workspace_path_with_spaces_and_umlauts(proj, tmp_path, no_links):
    root = tmp_path / "Mein Ordner ü"
    root.mkdir()
    _harness_skill(root, tmp_path, "orch")
    _own(root, "picks")
    skills.apply_agent_files(root)
    assert (root / ".claude/skills/picks/SKILL.md").is_file()
    assert skills.missing_links(root) == []


def test_own_skills_are_kept_out_of_git(ws):
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    _own(ws, "picks")
    skills.apply_agent_files(ws)
    out = subprocess.run(
        ["git", "-C", str(ws), "status", "--porcelain", "--untracked-files=all", ".claude"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out == ""
    assert ".claude/skills/picks" in skills._exclude_lines(ws)


def test_doctor_names_a_missing_link_and_init_fixes_it(ws):
    skills.apply_agent_files(ws)
    _own(ws, "picks")  # added after the last orch init
    rows = {r["name"]: r for r in cli_leave.install_checks(ws)}
    row = rows["skills for helpers"]
    assert not row["ok"] and ".claude/skills/picks" in row["fact"] and row["next"] == "Run: orch init"
    skills.apply_agent_files(ws)
    assert {r["name"]: r for r in cli_leave.install_checks(ws)}["skills for helpers"]["ok"]


def test_claude_folder_counts_even_when_claude_is_not_on_the_path(ws, monkeypatch):
    monkeypatch.setattr(adapters, "detect", lambda **_: [])
    monkeypatch.setattr(skills, "detected_agents", lambda root: [])
    _own(ws, "picks")
    skills.apply_agent_files(ws)
    assert not _seen(ws, ".claude/skills", "picks")  # no Claude here at all: nothing is made for it
    (ws / ".claude").mkdir(exist_ok=True)  # a workspace Claude works in (a service with a short PATH)
    skills.apply_agent_files(ws)
    assert _seen(ws, ".claude/skills", "picks")


def test_helper_start_in_the_workspace_links_new_skills(ws, monkeypatch):
    skills.apply_agent_files(ws)
    _own(ws, "picks")
    assert runs._relink_skills(ws) == []
    assert _seen(ws, ".claude/skills", "picks")


def test_helper_start_never_fails_on_a_refused_link(ws, monkeypatch):
    from orch.errors import Refused

    def boom(_root):
        raise Refused("no")

    monkeypatch.setattr(skills, "apply_agent_files", boom)
    assert runs._relink_skills(ws) == ["Some skills could not be linked for the helper: no"]


def test_a_ticket_copy_gets_the_own_skills(ws, tmp_path):
    _own(ws, "picks")
    skills.apply_agent_files(ws)
    copy = tmp_path / "copy"
    _own(copy, "committed", "branch text")  # an own skill the branch holds itself
    _own(ws, "committed", "workspace text")
    assert worktrees._prepare_files(ws, {"path": str(copy)}) == []
    assert _seen(copy, ".claude/skills", "picks")
    assert (copy / ".claude/skills/committed/SKILL.md").read_text() == "branch text"


@pytest.mark.skipif(sys.platform == "win32", reason="symlink")
def test_nothing_outside_the_workspace_is_touched_through_a_linked_folder(ws, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}_elsewhere"
    (outside / "skills").mkdir(parents=True)
    stale = outside / "skills" / "picks"
    stale.symlink_to("../../.agents/skills/picks", target_is_directory=True)  # dangling, looks like orch's
    (ws / ".claude").symlink_to(outside, target_is_directory=True)
    skills._drop_stale_own(ws, ".claude/skills", set())
    assert os.path.lexists(stale)

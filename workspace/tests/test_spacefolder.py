"""Issue 7511, step 2: a space's own folder (rules, skills, docs). Its helpers and lead get it at their start,
for every helper tool; helpers of another space or of none get nothing of it."""

import json

import pytest

from orch import adapters, chat, cli, runs, spacebrief, spacefolder, spacelead, spaces, tickets
from orch.errors import Refused

H = "human:tester"


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _skill(folder, name, desc):
    _write(folder / "skills" / name / "SKILL.md", f"---\nname: {name}\ndescription: {desc}\n---\nSteps.\n")


def _space(proj, name, mark):
    sp = spaces.create(proj, name, H)
    sp, folder = spacefolder.make(proj, sp["id"], H)
    _write(folder / "AGENTS.md", f"Always say RULE-{mark}.\n")
    _skill(folder, f"skill-{mark.lower()}", f"Use for {mark}.")
    return sp, folder


@pytest.fixture
def two(proj):
    return _space(proj, "World trip", "TRIP"), _space(proj, "Mini game", "GAME")


def _ticket(proj, sid=None):
    t = tickets.create(proj, "Do one thing", H, space=sid)
    return tickets.load(proj, t["id"])


def _assert_only_trip(text, folder):
    for part in ("RULE-TRIP", "skill-trip", "Use for TRIP.", str(folder / "docs"), "never give a permission"):
        assert part in text
    assert "RULE-GAME" not in text and "skill-game" not in text and "mini-game" not in text


def test_the_folder_is_made_once_and_kept(proj):
    sp = spaces.create(proj, "Zürich / Über 2026!", H)
    sp, folder = spacefolder.make(proj, sp["id"], H)
    assert sp["folder"] == "spaces/zuerich-ueber-2026"
    assert (folder / "skills").is_dir() and (folder / "docs").is_dir()
    spaces.edit(proj, sp["id"], H, name="Something else")
    assert spacefolder.make(proj, sp["id"], H)[1] == folder


def test_orch_never_adopts_a_folder_that_is_there(proj):
    _write(proj / "spaces" / "world-trip" / "AGENTS.md", "MINE")
    sp, folder = spacefolder.make(proj, spaces.create(proj, "World trip", H)["id"], H)
    assert folder.name == "world-trip-2"
    assert (proj / "spaces" / "world-trip" / "AGENTS.md").read_text(encoding="utf-8") == "MINE"


def test_a_linked_spaces_folder_is_refused(proj, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    try:
        (proj / "spaces").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(Refused):
        spacefolder.make(proj, spaces.create(proj, "World trip", H)["id"], H)
    assert list(other.iterdir()) == []


def test_the_folder_stays_out_of_git(proj):
    (proj / ".git" / "info").mkdir(parents=True, exist_ok=True)
    spacefolder.make(proj, spaces.create(proj, "World trip", H)["id"], H)
    from orch import skills

    assert "spaces/world-trip/" in skills._exclude_lines(proj)


@pytest.mark.parametrize("tool", adapters.builtin_names())
def test_each_helper_tool_gets_its_space_and_no_other(proj, two, tool):
    (sp, folder), _ = two
    _assert_only_trip(runs.fresh_prompt(_ticket(proj, sp["id"]), [], proj, tool), folder)
    none = runs.fresh_prompt(_ticket(proj), [], proj, tool)
    assert "RULE-" not in none and "skill-trip" not in none and "skill-game" not in none


def test_prepare_and_the_lead_get_it_too(proj, two):
    (sp, folder), _ = two
    _assert_only_trip(runs.prepare_prompt(_ticket(proj, sp["id"]), [], proj), folder)
    tid = spacelead.ensure(proj, sp["id"], H)
    _assert_only_trip(spacelead.prompt(proj, tickets.load(proj, tid)), folder)


def test_a_continued_helper_hears_of_changed_rules_once(proj, two):
    (sp, folder), _ = two
    tid = _ticket(proj, sp["id"])["id"]
    tickets.record_session(proj, tid, "claude", "s1", runs.host())
    spacebrief.remember(proj, tickets.load(proj, tid), "claude", "s1")

    def resume():
        return runs.resume_prompt(tickets.load(proj, tid), [], tickets.now(), "claude", proj)

    assert "RULE-TRIP" not in resume()
    _write(folder / "AGENTS.md", "Now say RULE-NEW.\n")
    assert "RULE-NEW" in resume()
    spacebrief.remember(proj, tickets.load(proj, tid), "claude", "s1")
    assert "RULE-NEW" not in resume()
    log = [x["text"] for x in spaces.load(proj, sp["id"])["log"]]
    assert any(x.startswith("Its rules or skills changed, seen at the helper on ") for x in log)


def test_a_workspace_skill_wins_and_a_switch_hides(proj, two):
    (sp, folder), _ = two
    _write(proj / ".agents" / "skills" / "visa" / "SKILL.md", "---\nname: visa\ndescription: All.\n---\n")
    _skill(folder, "visa", "Only here.")
    text = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert "Only here." not in text and "a skill of that name: visa" in text
    assert spacefolder.set_skill(proj, sp["id"], "skill-trip", False, H) is True
    assert "skill-trip" not in spacebrief.text(proj, _ticket(proj, sp["id"]))


def test_long_rules_stay_within_the_cap_and_point_at_the_file(proj, two):
    (sp, folder), _ = two
    _write(folder / "AGENTS.md", "rule line\n" * 2000)
    spaces.set_notes(proj, sp["id"], "n" * 10_000, H)
    part = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert len(part) <= spacebrief.CAP
    assert "read the whole file" in part and "skill-trip" in part
    assert f"orch space show {sp['id']}" in part


def test_too_many_skills_never_bring_back_a_switched_off_one(proj, two, monkeypatch, capsys):
    (sp, folder), _ = two
    for n in range(30):
        _skill(folder, f"one-of-many-{n}", "Use for many things. " * 8)
    spacefolder.set_skill(proj, sp["id"], "skill-trip", False, H)
    part = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert str(folder) in part and "skills/" not in part and "skill-trip" not in part
    assert f"Use only the skills that orch space show {sp['id']} lists" in part
    monkeypatch.chdir(proj)
    assert cli.main(["space", "show", sp["id"]]) == 0
    shown = capsys.readouterr().out
    assert "one-of-many-29" in shown and "skill-trip" not in shown


def test_rules_too_long_to_quote_are_named_not_dropped(proj, two):
    (sp, folder), _ = two
    _write(folder / "AGENTS.md", "x" * (spacefolder.FILE_MAX + 1))
    part = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert f"read {folder / 'AGENTS.md'}" in part


def test_linked_rules_are_not_quoted_and_not_named(proj, two):
    (sp, folder), _ = two
    outside = proj / "outside.md"
    outside.write_text("RULE-OUTSIDE\n" * 9000, encoding="utf-8")
    (folder / "AGENTS.md").unlink()
    try:
        (folder / "AGENTS.md").symlink_to(outside)
    except OSError:
        pytest.skip("no links here")
    part = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert "RULE-OUTSIDE" not in part and "AGENTS.md" not in part
    for n in range(30):  # also when only the shortest text fits
        _skill(folder, f"one-of-many-{n}", "Use for many things. " * 8)
    part = spacebrief.text(proj, _ticket(proj, sp["id"]))
    assert "Use only the skills" in part and "AGENTS.md" not in part


def test_a_workspace_skill_that_is_off_takes_no_name(proj, two):
    (sp, folder), _ = two
    _write(proj / ".agents" / "skills" / "visa" / "SKILL.md", "---\nname: visa\ndescription: All.\n---\n")
    _write(proj / ".orch" / "skills-off.json", '{"schema": "orch.skills-off/1", "skills": ["visa"]}')
    _skill(folder, "visa", "Only here.")
    assert "Only here." in spacebrief.text(proj, _ticket(proj, sp["id"]))


def test_a_change_is_seen_when_the_helper_ends(proj, two):
    (sp, folder), _ = two
    t = _ticket(proj, sp["id"])
    spacebrief.remember(proj, t, "claude", "s1")
    run = runs.claim(proj, t["id"], H, "claude")["run"]
    _write(folder / "AGENTS.md", "Now say RULE-NEW.\n")
    runs.release(proj, t["id"], run)
    log = [x["text"] for x in spaces.load(proj, sp["id"])["log"]]
    assert any("rules or skills changed, seen when the helper on" in x for x in log)


def test_the_tools_question_about_the_added_folder_is_orchs_to_answer(proj, two):
    from orch import runs_live

    (sp, folder), (_, other) = two
    tid = _ticket(proj, sp["id"])["id"]
    assert runs_live._names_own_folder(proj, str(folder), added_for=tid) is True
    assert runs_live._names_own_folder(proj, str(other), added_for=tid) is False


def test_a_finished_space_gives_nothing(proj, two):
    (sp, _), _ = two
    t = _ticket(proj, sp["id"])
    spaces.finish(proj, sp["id"], H)
    assert "RULE-TRIP" not in runs.fresh_prompt(tickets.load(proj, t["id"]), [], proj)


@pytest.mark.parametrize(
    ("tool", "argv", "at"),
    [
        ("claude", ["claude", "-p", "--session-id", "x", "--", "go"], 1),
        ("codex", ["codex", "exec", "--skip-git-repo-check", "--json", "--", "go"], 2),
        ("codex", ["codex", "exec", "resume", "--json", "x", "--", "go"], 2),
        ("copilot", ["copilot", "--autopilot", "--no-ask-user", "--session-id", "x"], 3),
    ],
)
def test_a_run_in_a_copy_may_read_only_its_spaces_folder(proj, two, tool, argv, at):
    from orch import runs_start

    (sp, folder), _ = two
    copy, tid = proj / "copy", _ticket(proj, sp["id"])["id"]
    want = [*argv[:at], "--add-dir", str(folder), *argv[at:]]
    assert runs_start.space_access(argv, tool, proj, copy, tid) == want
    assert runs_start.space_access(argv, tool, proj, proj, tid) == argv  # not a copy
    assert runs_start.space_access(argv, tool, proj, copy, _ticket(proj)["id"]) == argv  # no space


def test_chat_gets_one_sentence_only_with_spaces(proj):
    assert chat._space_lines(proj) == []
    spaces.create(proj, "World trip", H)
    assert "space" in chat._space_lines(proj)[0]


def test_the_command_makes_the_folder_and_show_names_it(proj, monkeypatch, capsys):
    monkeypatch.chdir(proj)
    spaces.create(proj, "World trip", H)
    assert cli.main(["space", "folder", "World trip"]) == 0
    capsys.readouterr()
    assert cli.main(["space", "show", "World trip", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["folder"] == "spaces/world-trip"

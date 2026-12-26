"""ORCH-5821: "Start tickets by themselves" and the Reviewer's switches start something only where a person
turned them on. A switch that came with the files says so once and starts nothing; what ran before the update
goes on."""

import json
import shutil

import pytest

from orch import addons, config, needs, ownpasses, procs

NOW = 1_800_000_000.0
ALL = ("dispatcher", "reviewer", "auto_reviewer", "away", "reviewer_answers")


@pytest.fixture
def began(monkeypatch):
    out = []
    monkeypatch.setattr(procs, "background_start", lambda root, argv, **kw: out.append(argv) or True)
    monkeypatch.setattr(ownpasses, "_startable", lambda root, now: [])
    monkeypatch.setattr(addons, "_running_here", lambda root: {"automation"})
    return out


def _file_says(proj, *keys):
    """The switches as they arrive with the files: only .orch/config.toml says on."""
    config._switch_state()  # this computer has had its changeover
    for key in keys:
        config.set_key(proj, "workflow", key, True)


def _ask(proj, at=0):
    return ownpasses.ask(proj, "automation", now=NOW + at)["started"]


@pytest.mark.parametrize("key", ALL)
def test_a_switch_that_came_with_the_files_starts_nothing_until_a_person_turns_it_on(proj, run, began, key):
    _file_says(proj, key)
    name = "watcher" if key == "dispatcher" else "reviewer"
    assert _ask(proj) == [] and not ownpasses.wanted(proj, name) and began == []
    assert ownpasses.run(proj, name) == {"pass": name, "ran": False}
    assert ownpasses.not_here(proj) == [f"workflow.{key}"]
    code, out, err = run("config", "set", f"workflow.{key}", "on", "--by", "human:owner")
    assert code == 0, err
    assert ownpasses.not_here(proj) == [] and _ask(proj, 60) == [name]


def test_an_agent_cannot_turn_it_on_for_this_computer(proj, run, began):
    _file_says(proj)
    assert run("config", "set", "workflow.reviewer", "on", "--by", "agent:claude")[0] == 2  # only a person
    config.set_reviewer(proj, True, "agent:claude")  # past the command: it is only the file's
    assert _ask(proj) == [] and ownpasses.not_here(proj) == ["workflow.reviewer"]


def test_one_that_came_holds_the_others_of_the_same_pass(proj, began):
    """Away also answers questions: it never comes along with a Reviewer a person turned on here."""
    config.set_reviewer(proj, True, "human:owner")
    assert _ask(proj) == ["reviewer"]
    config.set_key(proj, "workflow", "away", True)
    assert _ask(proj, 3600) == [] and ownpasses.not_here(proj) == ["workflow.away"]
    config.set_away(proj, False, "human:owner")
    assert _ask(proj, 7200) == ["reviewer"]


def test_turned_off_here_it_is_asked_again_when_the_files_bring_it_back(proj, began):
    config.set_dispatcher(proj, True, "human:owner")
    config.set_dispatcher(proj, False, "human:owner")
    config.set_key(proj, "workflow", "dispatcher", True)
    assert _ask(proj) == []


def test_a_copied_folder_does_not_count_as_this_one(proj, tmp_path, began):
    config.set_dispatcher(proj, True, "human:owner")
    other = tmp_path / "copy"
    shutil.copytree(proj, other)
    assert _ask(proj) == ["watcher"] and _ask(other) == []


def test_one_notice_and_only_where_it_would_start(proj, began, monkeypatch):
    _file_says(proj, "dispatcher", "away")
    rows = lambda: [r for r in needs.core_rows(proj) if r["kind"] == ownpasses.NEED]  # noqa: E731
    assert rows() == []  # nothing here starts by itself anyway: the page says that automation is off
    ownpasses.ask(proj, "automation")
    [row] = rows()
    assert "Start tickets by themselves" in row["text"] and "Away for the night" in row["text"]
    assert row["cli"] == "orch config set workflow.dispatcher on && orch config set workflow.away on"
    assert ownpasses.missing(proj).startswith("Nothing happens by itself yet")
    config.set_dispatcher(proj, True, "human:owner")
    config.set_away(proj, True, "human:owner")
    assert rows() == [] and ownpasses.missing(proj) is None


# ---- the update


def _before_the_update(proj, *keys, consent=True):
    """A workspace as an older orch left it: the switches in the file, the add-on's yes on this computer."""
    for key in keys:
        config.set_key(proj, "workflow", key, True)
    if consent:
        wid = addons.workspace_id(proj, create=True)
        addons._write_consents(
            [{"workspace": str(proj.resolve()), "workspace_id": wid, "name": "automation"}]
        )
    config._copies_file().unlink(missing_ok=True)


def test_what_ran_before_the_update_goes_on(proj, began):
    _before_the_update(proj, "dispatcher", "auto_reviewer")
    assert _ask(proj) == ["watcher", "reviewer"]
    assert ownpasses.not_here(proj) == []
    config.set_key(proj, "workflow", "away", True)  # and only what was on then
    assert ownpasses.not_here(proj) == ["workflow.away"]


def test_the_changeover_happens_once(proj, tmp_path, began):
    _before_the_update(proj, "dispatcher")
    assert _ask(proj) == ["watcher"]
    late = tmp_path / "late"
    shutil.copytree(proj, late)
    reg = [*addons._consents(), {**addons._consents()[0], "workspace": str(late.resolve())}]
    addons._write_consents(reg)
    assert _ask(late) == []


def test_a_fresh_computer_has_nothing_to_carry_over(proj, began):
    """The first yes to an add-on comes after the changeover, so a copy on a new computer waits."""
    _before_the_update(proj, "dispatcher", consent=False)
    config.switches_here(proj)  # what record_consent does first
    wid = addons.workspace_id(proj, create=True)
    addons._write_consents([{"workspace": str(proj.resolve()), "workspace_id": wid, "name": "automation"}])
    assert _ask(proj) == [] and ownpasses.not_here(proj) == ["workflow.dispatcher"]


def test_turning_an_add_on_on_does_the_changeover_first(proj, monkeypatch):
    _before_the_update(proj, "dispatcher", consent=False)
    seen = []
    monkeypatch.setattr(
        addons, "_record_for", lambda root, name, wid, reg=None: {"name": name, "workspace_id": wid}
    )
    monkeypatch.setattr(
        addons, "_write_consents", lambda items: seen.append(config.SWITCHES_SINCE in config._copies_doc())
    )
    addons.record_consent(proj, "automation")
    assert seen == [True] and ownpasses.not_here(proj) == ["workflow.dispatcher"]


def test_other_values_of_this_computer_stay(proj):
    config.set_copies_max(proj, "5")
    config.set_dispatcher(proj, True, "human:owner")
    assert config.copies_max(proj) == 5
    assert json.loads(config._copies_file().read_text())[config._perm_key(proj)]["on_here"] == ["dispatcher"]


def test_on_is_refused_whole_when_this_computer_cannot_keep_it_and_off_always_works(proj, monkeypatch):
    def broken(*a):
        raise config.Refused("no")

    monkeypatch.setattr(config, "_copies_set", broken)
    with pytest.raises(config.Refused):
        config.set_dispatcher(proj, True, "human:owner")
    assert not config.dispatcher_on(proj)
    config.set_key(proj, "workflow", "dispatcher", True)
    config.set_dispatcher(proj, False, "human:owner")
    assert not config.dispatcher_on(proj)

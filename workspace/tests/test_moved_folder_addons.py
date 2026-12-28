"""Add-ons in a workspace folder that was moved or duplicated: the words name the way out, and a duplicate
never turns an add-on off in the first folder (they share the workspace id)."""

import shutil

import pytest
from test_workspace_move import _yes, acct, moved, person, tws  # noqa: F401 - fixtures

from orch import addons, cli, workspace_move


@pytest.fixture
def on(tws):  # noqa: F811
    addons.record_consent(tws, "sync")
    addons._save_active(tws, {"sync": {}})
    assert "sync" in addons.active(tws)
    return tws


def test_a_moved_folder_names_move_here_and_it_turns_the_add_ons_on_again(on, acct, person):  # noqa: F811
    new = acct / ".orch-test" / "moved"
    on.rename(new)
    said = addons.not_on_message(new, "sync")
    assert "was moved here from" in said and "orch workspace move-here" in said and "addon add" not in said
    workspace_move.move_here(new, ask=_yes)
    assert "sync" in addons.active(new)


def test_orch_start_in_a_moved_folder_names_move_here(on, acct, monkeypatch, capsys):  # noqa: F811
    """#6608: it said "Nothing to start" and nothing about the move; only `orch doctor` named the way out."""
    new = acct / ".orch-test" / "moved"
    on.rename(new)
    monkeypatch.setenv("ORCH_ROOT", str(new))
    monkeypatch.chdir(new)
    assert cli.main(["start", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert "was moved here from" in out and "orch workspace move-here" in out
    assert "Nothing to start" not in out
    assert cli.main(["start", "sync"]) == 2
    assert "orch workspace move-here" in capsys.readouterr().err


def test_orch_start_in_a_moved_folder_without_add_ons_has_nothing_to_start(  # noqa: F811
    tws,  # noqa: F811
    acct,  # noqa: F811
    monkeypatch,
    capsys,
):
    new = acct / ".orch-test" / "moved"
    tws.rename(new)
    monkeypatch.setenv("ORCH_ROOT", str(new))
    monkeypatch.chdir(new)
    assert cli.main(["start", "--no-open"]) == 0
    assert "Nothing to start" in capsys.readouterr().out


def test_a_duplicate_says_whose_copy_it_is(on, acct):  # noqa: F811
    twin = acct / ".orch-test" / "twin"
    shutil.copytree(on, twin)
    assert f"is a copy of {on.resolve()}" in addons.not_on_message(twin, "sync")


def test_an_add_on_turned_on_in_a_duplicate_stays_on_in_the_first_folder(on, acct):  # noqa: F811
    twin = acct / ".orch-test" / "twin"
    shutil.copytree(on, twin)
    addons.record_consent(twin, "sync")
    assert "sync" in addons.active(twin) and "sync" in addons.active(on)
    addons.drop_consent(twin, "sync")
    assert "sync" not in addons.active(twin) and "sync" in addons.active(on)


def test_a_yes_is_kept_once_per_folder(on):
    addons.record_consent(on, "sync")
    assert len(addons._consents()) == 1


def test_a_no_counts_under_every_spelling_of_the_folder(on):
    items = addons._consents()
    other = on.with_name(on.name.upper())
    if not other.exists():
        other.symlink_to(on, target_is_directory=True)  # case-sensitive disk: a second name for it
    items[0]["workspace"] = str(other)
    addons._write_consents(items)
    addons.drop_consent(on, "sync")
    assert addons._consents() == []

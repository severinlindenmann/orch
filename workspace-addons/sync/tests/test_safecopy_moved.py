"""The encrypted copy when it cannot go on: after the workspace folder was duplicated, or moved without its keys (.orch/secrets)."""

import os
import shutil
import time

import pytest
from orch import home as orch_home
from test_safecopy import DAY, NOW, T, empty, made, work  # noqa: F401 - fixtures

from orch_sync import act, cli, needs, repo, safecopy


@pytest.fixture
def bound(work):  # noqa: F811
    """`work` with its key folder, as a workspace that runs orch has one."""
    orch_home.key_dir(work[0])
    assert orch_home.binding_check(work[0])[0] == "here"
    return work


def test_a_duplicate_of_the_folder_never_writes_into_the_first_ones_copy(bound, tmp_path):
    root = bound[0]
    target, _ = made(bound)
    twin = tmp_path / "Workspace copy"
    shutil.copytree(root, twin, symlinks=True)
    with pytest.raises(repo.Refused, match="is a copy of"):
        safecopy.run(twin, NOW + DAY)
    with pytest.raises(repo.Refused, match="is a copy of"):
        safecopy.turn_on(twin, bound[2])
    assert len(safecopy._days(target)) == 1
    card = act.copy_card(twin)
    assert card["shown"] == "problem" and "is a copy of" in card["problem"] and "orch " not in card["problem"]
    safecopy.run(root, NOW + DAY)  # the first one goes on
    assert len(safecopy._days(target)) == 2


def test_a_moved_folder_goes_on_with_its_own_copy(bound, tmp_path):
    target, _ = made(bound)
    moved = tmp_path / "Moved"
    bound[0].rename(moved)
    safecopy.run(moved, NOW + DAY)
    assert len(safecopy._days(target)) == 2


def test_a_folder_moved_without_its_keys_says_so_and_starts_a_new_copy(work, tmp_path):  # noqa: F811
    root, _, folder = work
    made(work)
    bare = tmp_path / "new computer folder"
    shutil.copytree(root, bare, symlinks=True)
    shutil.rmtree(bare / ".orch" / "secrets")
    card = act.copy_card(bare)
    assert card["shown"] == "problem" and "is not on this computer" in card["problem"]
    assert "copy is off" not in cli.copy_line(safecopy.status(bare))
    with pytest.raises(repo.Refused, match="is not on this computer"):
        safecopy.run(bare, NOW + DAY)
    with pytest.raises(repo.Refused, match="is not on this computer"):
        safecopy.recovery_code(bare)
    assert not [r for r in needs.rows(bare) if r["id"] == "sync:copy:code"]
    status = safecopy.turn_on(
        bare, folder, NOW + DAY
    )  # the same folder again: a new copy, nothing copied yet
    assert status["last_ok"] is None and status["problem"] is None
    assert len(list(folder.glob("orch-copy-*"))) == 2


def test_the_printed_command_keeps_a_folder_with_a_space_together(work):  # noqa: F811
    target, _ = made(work)
    shutil.rmtree(target)
    with pytest.raises(repo.Refused) as e:
        safecopy.run(work[0], NOW + DAY)
    command = str(e.value).rsplit("orch sync copy on ", 1)[1]
    assert command in (f"'{work[2]}'", f'"{work[2]}"')
    assert safecopy.turn_on(work[0], work[2], NOW + DAY)["last_ok"] is None  # a new copy: nothing in it yet


def test_a_late_copy_is_something_to_do_not_a_quiet_note(work):  # noqa: F811
    made(work, time.time() - 5 * DAY)  # Home folds rows of tone "warn" into "nothing to do"
    rows = {r["id"]: r for r in needs.rows(work[0])}
    assert rows["sync:copy:late"]["tone"] == "needs-you"
    assert "late" in rows["sync:copy:late"]["title"]  # Home shows the title only


@pytest.mark.parametrize(
    ("inside", "says"), [(True, "read a file of this workspace"), (False, "the copy's folder")]
)
def test_a_refused_file_is_said_in_plain_words(work, monkeypatch, inside, says):  # noqa: F811
    target, _ = made(work)
    path = work[0] / ".orch/tickets/t_abc123.json" if inside else target / "parts"

    def refused(*args):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(safecopy, "_files", refused)
    with pytest.raises(repo.Refused, match=says):
        safecopy.run(work[0], NOW + DAY)
    assert says in safecopy.status(work[0])["problem"]


def test_a_file_name_never_reaches_the_terminal_raw(work):  # noqa: F811
    path = work[0].resolve() / ".orch/tickets/a\x1b[2Jb\nc.json"
    said = safecopy._why(PermissionError(13, "Permission denied", str(path)), work[0])
    assert "read a file of this workspace" in said and said.isprintable()


@pytest.mark.parametrize("name", ["Preise.xlsx", "~$Preise.xlsx"])
def test_a_file_held_shut_waits_for_the_next_copy(work, monkeypatch, name):  # noqa: F811
    # ORCH-6783: one file another program holds shut stopped the whole copy
    root = work[0]
    target, code = made(work)
    artifacts = root / f".orch/tickets/{T}/artifacts"
    (artifacts / name).write_bytes(b"x")
    (artifacts / "new.txt").write_bytes(b"new work")
    (artifacts / "offer äöü & more.txt").write_bytes(b"the offer, changed")
    real = os.open
    shut = {name, "offer äöü & more.txt"}

    def held(path, *args, **kwargs):
        if os.path.basename(str(path)) in shut:
            raise PermissionError(13, "in use", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(safecopy.os, "open", held)
    s = safecopy.run(root, NOW + DAY)
    assert s["held"] == 2 and set(s["held_names"]) == shut and s["last_error"] is None
    line = cli.copy_line(s)
    assert name in line and "Close" in line
    doc = safecopy._open_day(safecopy.Box(code), safecopy._days(target)[-1])
    files = {rel.rpartition("/")[2]: size for rel, size, _ in doc["files"]}
    assert files["new.txt"] == 8 and name not in files
    assert files["offer äöü & more.txt"] == len(b"the offer")  # the copy of before stays
    monkeypatch.setattr(safecopy.os, "open", real)
    s = safecopy.run(root, NOW + 2 * DAY)
    assert s["held"] == 0
    doc = safecopy._open_day(safecopy.Box(code), safecopy._days(target)[-1])
    files = {rel.rpartition("/")[2]: size for rel, size, _ in doc["files"]}
    assert files[name] == 1 and files["offer äöü & more.txt"] == len(b"the offer, changed")


def test_orch_6912_the_card_has_the_whole_line_that_gets_the_copy_back(work):  # noqa: F811
    """On a new computer nothing is set up: the restore alone is refused there."""
    root, _, folder = work
    safecopy.turn_on(root, folder)
    line = act.copy_card(root)["back"]
    assert line.startswith("orch init --no-starter; orch addon add sync; orch sync copy restore ")
    assert line.endswith(f"restore '{folder.resolve()}'")  # it has a space
    safecopy.turn_off(root)
    assert act.copy_card(root)["back"] is None


def test_orch_6912_a_folder_name_never_becomes_a_command_of_that_line(monkeypatch):
    assert safecopy.back_line("/mnt/a; rm x").endswith("restore '/mnt/a; rm x'")
    assert safecopy.back_line("/mnt/a\nrm x") is None
    monkeypatch.setattr(safecopy.os, "name", "nt")
    assert safecopy.back_line("D:\\It's $(x)").endswith("restore 'D:\\It''s $(x)'")
    for quote in "\u2018\u2019\u201a\u201b":
        assert safecopy.back_line(f"D:\\a{quote}; x").endswith(f"restore 'D:\\a{quote}{quote}; x'")

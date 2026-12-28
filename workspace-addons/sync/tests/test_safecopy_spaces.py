"""ORCH-6583: the encrypted copy holds the Spaces (the space, its order and the files of its to-dos), a restore brings
them back, and a copy made before that still restores."""

# ruff: noqa: F401, F811 - pytest takes the fixtures imported from test_safecopy by their names

import pytest
from test_safecopy import NOW, empty, made, work

from orch_sync import safecopy


@pytest.fixture
def spaced(work):
    """The workspace of `work` with a real ticket in a real space, and a to-do with a file."""
    from orch import spaces, tickets

    root, _, folder = work
    (root / ".orch/tickets/t_abc123.json").unlink()
    sp = spaces.create(root, "Opening day", "human:tester", goal="Open on time")
    t = tickets.create(root, "Order the new menus", "human:tester", space=sp["id"])
    files = root / ".orch/spaces" / sp["id"] / "files"
    files.mkdir(parents=True)
    (files / "Menü für Zürich.pdf").write_bytes(b"the menu")
    (root / ".orch/spaces" / f".lock-{sp['id']}").touch()
    return work, sp["id"], t["id"]


def held(root):
    base = root / ".orch/spaces"
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in base.rglob("*") if p.is_file()}


def test_the_spaces_come_back_with_their_tickets(spaced, empty):
    from orch import spaces, tickets

    work, sid, tid = spaced
    root, _, folder = work
    _, code = made(work)
    before = {k: v for k, v in held(root).items() if not k.startswith(".lock-")}
    r = safecopy.restore(empty, folder, code)
    assert r["failed"] == [] and held(empty) == before
    assert f"{sid}/files/Menü für Zürich.pdf" in before
    assert spaces.resolve(empty, tickets.load(empty, tid)["space"])["name"] == "Opening day"


def test_a_copy_made_before_spaces_were_in_it_still_restores(spaced, empty, monkeypatch):
    from orch import tickets

    work, _, tid = spaced
    _, _, folder = work
    with monkeypatch.context() as older:
        older.setattr(safecopy, "TOPS", tuple(t for t in safecopy.TOPS if t != "spaces"))
        _, code = made(work)
    r = safecopy.restore(empty, folder, code)
    assert r["failed"] == [] and tickets.load(empty, tid)["title"] == "Order the new menus"
    assert not (empty / ".orch/spaces").exists()


def test_the_next_daily_copy_of_a_running_backup_takes_the_spaces_in(spaced, empty, monkeypatch):
    work, sid, _ = spaced
    root, _, folder = work
    with monkeypatch.context() as older:
        older.setattr(safecopy, "TOPS", tuple(t for t in safecopy.TOPS if t != "spaces"))
        _, code = made(work)
    safecopy.run(root, NOW + 25 * 3600)
    safecopy.restore(empty, folder, code)
    assert f"{sid}.json" in held(empty)


def test_a_space_already_here_is_never_written_over(spaced, empty):
    work, sid, _ = spaced
    _, _, folder = work
    _, code = made(work)
    mine = empty / f".orch/spaces/{sid}.json"
    mine.parent.mkdir()
    mine.write_text("mine", encoding="utf-8")
    r = safecopy.restore(empty, folder, code)
    assert mine.read_text(encoding="utf-8") == "mine" and r["kept"] == [f"spaces/{sid}.json"]

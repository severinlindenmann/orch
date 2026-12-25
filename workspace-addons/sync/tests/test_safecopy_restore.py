"""ORCH-5202: getting the encrypted copy back on a new computer: the starter task of `orch init`, and what restore says."""

# ruff: noqa: F401, F811 - pytest takes the fixtures imported from test_safecopy by their names

import io
import json

import pytest
from test_safecopy import content, empty, made, work

from orch_sync import cli, repo, safecopy


def test_a_new_computers_starter_task_makes_way(work, empty):
    """`orch init` on a new computer adds its own starter task: that workspace still counts as empty."""
    from orch import init, tickets

    _, files, folder = work
    _, code = made(work)
    starter = init.starter(empty, "human:tester")
    r = safecopy.restore(empty, folder, code)
    assert r["starter_removed"] and content(empty) == files
    assert not tickets.ticket_path(empty, starter["id"]).exists()
    assert not (empty / ".orch/tickets" / starter["id"]).exists()


@pytest.mark.parametrize("touch", ["a line", "a done task", "a file", "a second ticket"])
def test_a_starter_task_someone_used_stays(work, empty, touch):
    from orch import init, tickets

    _, _, folder = work
    _, code = made(work)
    tid = init.starter(empty, "human:tester")["id"]
    if touch == "a line":
        tickets.log(empty, tid, "my own words", "human:tester")
    elif touch == "a done task":
        tickets.check_done(empty, tid, "c1", ['{"type": "note", "ref": "done"}'], "agent:claude")
    elif touch == "a file":
        (empty / ".orch/tickets" / tid / "artifacts").mkdir(parents=True, exist_ok=True)
        (empty / ".orch/tickets" / tid / "artifacts/mine.txt").write_text("mine")
    else:
        tickets.create(empty, "Mine", "human:tester")
    before = content(empty)
    with pytest.raises(repo.Refused, match="--no-starter"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == before


def test_a_failed_restore_keeps_the_starter_task(work, empty):
    from orch import init, tickets

    _, _, folder = work
    made(work)
    tid = init.starter(empty, "human:tester")["id"]
    with pytest.raises(repo.Refused, match="does not fit"):
        safecopy.restore(empty, folder, "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    assert tickets.ticket_path(empty, tid).exists()


@pytest.mark.parametrize("synced", [False, True])
def test_restore_says_what_to_set_again(work, empty, capsys, monkeypatch, synced):
    root, _, folder = work
    if synced:
        (root / ".orch/.git").mkdir()
    _, code = made(work)
    (empty / ".orch/config.toml").write_text('[workspace]\ncode = "NEW"\n', encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    assert cli.main(["--dir", str(empty), "copy", "restore", str(folder)]) == 0
    text = capsys.readouterr().out
    assert "Set again on this computer" in text and "settings" in text and "logins and keys" in text
    assert "orch config set workspace.code ABC" in text
    assert "new recovery code" in text
    assert ("not verified here" in text) is synced


def test_only_a_real_ticket_code_reaches_the_printed_command(empty):
    folder = empty / ".orch/tickets"
    folder.mkdir()
    rels = []
    for n, key in enumerate(["ABC-1", "X; rm -rf ~-2", "X; rm -rf ~-3", "$(id)-4"]):
        (folder / f"t_aaaaa{n}.json").write_text(json.dumps({"key": key}), encoding="utf-8")
        rels.append(f"tickets/t_aaaaa{n}.json")
    (folder / "t_bbbbbb.json").write_text("[]", encoding="utf-8")
    assert safecopy._old_code(empty, [*rels, "tickets/t_bbbbbb.json"]) == "ABC"

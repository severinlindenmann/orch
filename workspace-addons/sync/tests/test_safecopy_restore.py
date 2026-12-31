"""ORCH-5202: getting the encrypted copy back on a new computer: the starter task of `orch init`, and what restore says."""

# ruff: noqa: F401, F811 - pytest takes the fixtures imported from test_safecopy by their names

import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest
from test_safecopy import DAY, NOW, T, content, empty, made, work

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
    assert "private notes are not in the copy" in text and "Spaces" not in text  # the copy holds the Spaces
    assert ("not verified here" in text) is synced


def test_a_restore_waits_until_the_sandbox_is_off_so_that_what_it_brings_counts(work, empty, monkeypatch):
    """With the sandbox on orch goes by its own notes, and a copy brings none: an answer given before counted
    never again and a card of orch took none, also after turning the sandbox off and on."""
    from orch import sandbox, startnote, tickets

    monkeypatch.setattr(tickets, "agent_tool", lambda *a: None)
    root, _, folder = work
    tid = tickets.create(root, "Newsletter", "human:tester")["id"]
    old = tickets.ask(root, tid, "Old?", ["Yes", "No"], None, "agent:orch")[1]["id"]
    tickets.answer(root, tid, old, "Yes", "human:tester", "dashboard")
    request = {"who": "Reports", "title": "For Reports", "to": "ws_host00001"}
    card = {"kind": "relay:answer", "request": request}
    new = tickets.ask(root, tid, "Send it?", ["Yes", "No"], None, "agent:orch", **card)[1]["id"]
    _, code = made(work)
    sandbox.set_value(empty, "sandbox.mode", "on", True)
    before = content(empty)
    with pytest.raises(repo.Refused, match="sandbox.mode off"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == before
    sandbox.set_value(empty, "sandbox.mode", "off", True)
    safecopy.restore(empty, folder, code)
    sandbox.set_value(empty, "sandbox.mode", "on", True)
    questions = {q["id"]: q for q in tickets.load(empty, tid)["questions"]}
    assert startnote.answer_here(empty, tid, questions[old])
    tickets.answer(empty, tid, new, "Yes", "human:tester", "dashboard")


def test_only_a_real_ticket_code_reaches_the_printed_command(empty):
    folder = empty / ".orch/tickets"
    folder.mkdir()
    rels = []
    for n, key in enumerate(["ABC-1", "X; rm -rf ~-2", "X; rm -rf ~-3", "$(id)-4"]):
        (folder / f"t_aaaaa{n}.json").write_text(json.dumps({"key": key}), encoding="utf-8")
        rels.append(f"tickets/t_aaaaa{n}.json")
    (folder / "t_bbbbbb.json").write_text("[]", encoding="utf-8")
    assert safecopy._old_code(empty, [*rels, "tickets/t_bbbbbb.json"]) == "ABC"


# ---------------------------------------------------------------- ORCH-5415: hidden tickets nobody used make way


def _open(root, what):
    """What opening it in the dashboard leaves behind: the hidden ticket; its id."""
    from orch import tickets

    by = "human:tester"
    if what == "chat":
        return tickets.ensure_general(root, by)
    if what == "manager":
        return tickets.ensure_manager(root, by)
    return tickets.ensure_session(root, what, by)


def _hidden(root):
    from orch import tickets

    return sorted(
        str(tickets.hidden_kind(t))
        for t in tickets.list_all(root, include_general=True)
        if tickets.is_hidden(t)
    )


@pytest.fixture
def lived_in(work):
    """The old computer had a Chat, a Manager and a plain terminal of its own: the copy brings them."""
    root, files, folder = work
    for what in ("chat", "manager", "terminal"):
        rel = f"tickets/{_open(root, what)}.json"
        files[rel] = (root / ".orch" / rel).read_bytes()
    return root, files, folder


@pytest.mark.parametrize("starter", [False, True])
@pytest.mark.parametrize(
    "opened", [("terminal",), ("chat",), ("manager",), ("terminal", "chat", "manager", "empty")]
)
def test_hidden_tickets_nobody_used_make_way(lived_in, empty, opened, starter):
    """A terminal to type the restore command in, a look at the Chat or the Manager: the workspace is still
    empty, with and without the untouched starter task, and there is one Chat and one Manager after it."""
    from orch import init, tickets

    _, files, folder = lived_in
    _, code = made(lived_in)
    mine = [_open(empty, what) for what in opened]
    if starter:
        mine.append(init.starter(empty, "human:tester")["id"])
    r = safecopy.restore(empty, folder, code)
    assert (r["failed"], r["kept"], r["starter_removed"]) == ([], [], starter)
    left = content(empty)
    if "empty" in opened:  # the copy has no empty helper: this computer's own stays
        helper = left.pop(f"tickets/{mine[opened.index('empty')]}.json")
        assert json.loads(helper)["session"] == "empty"
    assert left == files
    assert _hidden(empty) == sorted(
        ["general", "manager", "terminal", *(["empty"] if "empty" in opened else [])]
    )
    assert tickets.general_id(empty) == tickets.general_id(lived_in[0])


def test_a_hidden_ticket_stays_when_the_copy_brings_none_of_its_kind(work, empty):
    from orch import tickets

    _, files, folder = work
    _, code = made(work)
    tid = _open(empty, "terminal")
    safecopy.restore(empty, folder, code)
    assert tickets.session_id(empty, "terminal") == tid and files.items() <= content(empty).items()


@pytest.mark.parametrize("touch", ["words", "a chat line", "a file", "a question"])
def test_a_chat_with_words_in_it_is_the_persons(lived_in, empty, touch):
    from orch import tickets

    _, _, folder = lived_in
    _, code = made(lived_in)
    _open(empty, "terminal")
    gid = _open(empty, "chat")
    if touch == "words":
        (empty / ".orch/chat").mkdir()
        (empty / ".orch/chat/2026-12-24.json").write_text(json.dumps({"messages": [{"text": "hello"}]}))
    elif touch == "a chat line":
        tickets.apply_op(
            empty,
            gid,
            lambda t: tickets.add_history(t, "human:tester", "hello", chat=True),
            by="human:tester",
        )
    elif touch == "a file":
        tickets.artifacts_path(empty, gid).mkdir(parents=True)
        (tickets.artifacts_path(empty, gid) / "mine.txt").write_text("mine")
    else:
        tickets.apply_op(
            empty, gid, lambda t: t["questions"].append({"id": "q1", "text": "Which one?"}), by="human:tester"
        )
    before = content(empty)
    with pytest.raises(repo.Refused, match="already has tickets"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == before


def test_the_chat_list_of_the_copy_replaces_one_without_words(lived_in, empty):
    """Opening the Chat can leave its (empty) list file: the copy's list, with the chats' names, wins."""
    root, _, folder = lived_in
    (root / ".orch/chat/chats.json").write_text('{"chats": [{"id": "c_1", "title": "Pricing"}]}')
    _, code = made(lived_in)
    _open(empty, "chat")
    (empty / ".orch/chat").mkdir()
    (empty / ".orch/chat/chats.json").write_text('{"chats": []}')
    r = safecopy.restore(empty, folder, code)
    assert r["kept"] == [] and "Pricing" in (empty / ".orch/chat/chats.json").read_text()


# ------------------------------------------------------------------ ended in the middle (ORCH-6751)


class Killed(BaseException):
    """The program is gone: nothing after it runs."""


def killed_after(m, moves):
    """Restore like a program that is ended for good after `moves` files are in place: no clean-up runs."""
    real, count = safecopy.procs.replace, [0]

    def replace(src, dst):
        if ".tmp-restore-" in str(src):
            if count[0] == moves:
                raise Killed
            count[0] += 1
        real(src, dst)

    m.setattr(safecopy.procs, "replace", replace)
    m.setattr(safecopy.shutil, "rmtree", lambda *a, **k: None)


@pytest.fixture
def many(work):
    """The workspace with 9 more tickets, each with a file."""
    root, files, _ = work
    for n in range(9):
        for rel, data in {
            f"tickets/t_more0{n}.json": json.dumps(
                {"id": f"t_more0{n}", "key": f"ABC-{n + 20}", "title": "x"}
            ),
            f"tickets/t_more0{n}/artifacts/a.txt": f"text {n}",
        }.items():
            p = root / ".orch" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data, encoding="utf-8")
            files[rel] = data.encode()
    return work


def left_open(root):
    return list((root / ".orch").glob(".tmp-restore-*"))


@pytest.mark.parametrize("moves", [0, 5, 15, 19])
def test_a_restore_ended_in_the_middle_can_be_done_again(many, empty, monkeypatch, moves):
    _, files, folder = many
    _, code = made(many)
    with monkeypatch.context() as m, pytest.raises(Killed):
        killed_after(m, moves)
        safecopy.restore(empty, folder, code)
    assert left_open(empty)  # as a program that was ended leaves it
    r = safecopy.restore(empty, folder, code)
    assert content(empty) == files and not left_open(empty)
    assert (r["tickets"], r["failed"], r["kept"], r["renamed"]) == (10, [], [], [])
    with pytest.raises(repo.Refused, match="already has tickets"):  # done: now they are the person's
        safecopy.restore(empty, folder, code)


def test_work_done_between_the_two_tries_is_kept(many, empty, monkeypatch):
    _, files, folder = many
    _, code = made(many)
    with monkeypatch.context() as m, pytest.raises(Killed):
        killed_after(m, len(files) - 1)
        safecopy.restore(empty, folder, code)
    here = min((empty / ".orch/tickets").glob("t_more*.json"))
    here.write_text(json.dumps({"id": here.stem, "title": "my own words"}), encoding="utf-8")
    r = safecopy.restore(empty, folder, code)
    assert "my own words" in here.read_text(encoding="utf-8")
    assert set(r["kept"]) == {f"tickets/{here.name}", f"tickets/{here.stem}/artifacts/a.txt"}
    assert (
        content(empty)[f"tickets/{here.stem}/artifacts/a.txt"]
        == files[f"tickets/{here.stem}/artifacts/a.txt"]
    )
    assert {k: v for k, v in content(empty).items() if k not in r["kept"]} == {
        k: v for k, v in files.items() if k not in r["kept"]
    }


def ended(empty, folder, code, monkeypatch, moves):
    with monkeypatch.context() as m, pytest.raises(Killed):
        killed_after(m, moves)
        safecopy.restore(empty, folder, code)


def test_the_chat_opened_between_the_two_tries_does_not_stop_the_second(many, empty, monkeypatch):
    """The Chat's words came from the copy; the hidden ticket an open Chat makes is nobody's work."""
    from orch import tickets

    _, files, folder = many
    _, code = made(many)
    ended(empty, folder, code, monkeypatch, len(files) - 11)  # every file but the tickets and the counter
    assert (empty / ".orch/chat/2026-12-20.json").exists() and not list(
        (empty / ".orch/tickets").glob("t_*.json")
    )
    tickets.ensure_general(empty, "human:tester")
    r = safecopy.restore(empty, folder, code)
    assert r["tickets"] == 10 and files.items() <= content(empty).items()


def test_a_file_the_copy_cannot_give_again_stays(many, empty, monkeypatch):
    _, files, folder = many
    _, code = made(many)
    ended(empty, folder, code, monkeypatch, len(files) - 1)
    rel = f"tickets/{T}/evidence/proof.png"
    real = safecopy._fetch

    def damaged(box, target, size, ids, dest):
        return False if size == 3000 else real(box, target, size, ids, dest)

    monkeypatch.setattr(safecopy, "_fetch", damaged)
    r = safecopy.restore(empty, folder, code)
    assert r["failed"] == [rel] and content(empty) == files


def test_a_ticket_worked_on_since_keeps_its_files_when_an_older_copy_is_taken(many, empty, monkeypatch):
    root, files, folder = many
    later = root / f".orch/tickets/{T}/artifacts/later.txt"
    made(many)
    later.write_text("added a day later")
    safecopy.run(root, NOW + DAY)
    code = safecopy.recovery_code(root)
    ended(
        empty, folder, code, monkeypatch, len(files)
    )  # one file more than before: only the counter is missing
    mine = empty / f".orch/tickets/{T}.json"
    mine.write_text(json.dumps({"id": T, "title": "my own words"}), encoding="utf-8")
    first = time.strftime("%Y-%m-%d", time.gmtime(NOW))
    safecopy.restore(empty, folder, code, first)
    assert "my own words" in mine.read_text(encoding="utf-8")
    assert (empty / f".orch/tickets/{T}/artifacts/later.txt").read_text() == "added a day later"


def test_an_ignored_hangup_stays_ignored():
    """nohup orch sync copy restore: closing the terminal must not end it."""
    was = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        with cli._ends_cleanly():
            assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        with cli._ends_cleanly():
            assert signal.getsignal(signal.SIGTERM) != signal.SIG_DFL
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    finally:
        signal.signal(signal.SIGTERM, was)


def test_a_new_ticket_after_an_unfinished_restore_still_refuses(many, empty, monkeypatch):
    from orch import tickets

    _, files, folder = many
    _, code = made(many)
    with monkeypatch.context() as m, pytest.raises(Killed):
        killed_after(m, len(files) - 3)
        safecopy.restore(empty, folder, code)
    tickets.create(empty, "Mine", "human:tester")
    before = content(empty)
    with pytest.raises(repo.Refused, match="already has tickets"):
        safecopy.restore(empty, folder, code)
    assert content(empty) == before and not left_open(empty)


def test_the_next_copy_takes_an_open_folder_away(work):
    root, _, _ = work
    left = root / ".orch/.tmp-restore-old"
    left.mkdir()
    (left / "0").write_text("readable")
    made(work)
    assert not left_open(root)


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a program without asking it")
def test_a_closed_terminal_leaves_nothing_open(many, empty):
    _, _, folder = many
    _, code = made(many)
    script = (
        "import os, signal, sys\n"
        "from orch_sync import cli, safecopy\n"
        "safecopy._slots = lambda ready: os.kill(os.getpid(), signal.SIGHUP)\n"
        "cli.main(sys.argv[1:])\n"
    )
    args = ["--dir", str(empty), "copy", "restore", str(folder)]
    r = subprocess.run(
        [sys.executable, "-c", script, *args], check=False, input=code + "\n", text=True, capture_output=True
    )
    assert r.returncode == 1, r
    assert not left_open(empty)


def test_one_missing_file_is_one_file(work, empty):
    _, _, folder = work
    target, code = made(work)
    max(
        (p for p in (target).rglob("*") if p.is_file() and "days" not in p.parts),
        key=lambda p: p.stat().st_size,
    ).unlink()
    with pytest.raises(repo.Refused, match="1 file of this copy is missing"):
        safecopy.restore(empty, folder, code)


OFFER = f"tickets/{T}/artifacts/offer äöü & more.txt"


def take_away(target, code, data):
    """One file of the copy is gone from its folder: (where it was, what it held)."""
    p = safecopy._part(target, safecopy.Box(code).name(data))
    blob = p.read_bytes()
    p.unlink()
    return p, blob


def run_restore(empty, folder, monkeypatch, typed):
    monkeypatch.setattr("sys.stdin", io.StringIO(typed))
    return cli.main(["--dir", str(empty), "copy", "restore", str(folder)])


@pytest.mark.parametrize("answer", ["", "\n", "n\n"])
def test_orch_6912_a_missing_file_is_named_and_no_changes_nothing(work, empty, capsys, monkeypatch, answer):
    _, _, folder = work
    target, code = made(work)
    take_away(target, code, b"the offer")
    assert run_restore(empty, folder, monkeypatch, f"{code}\n{answer}") != 0
    err = capsys.readouterr().err
    assert (
        "1 file of this copy is missing: offer äöü & more.txt (ABC-7).\nRestore everything else now? [y/N]"
        in err
    )
    assert "Nothing was changed. If a cloud drive is still downloading, let it finish, then try again." in err
    assert content(empty) == {}


def test_orch_6912_everything_else_comes_back_and_the_file_later(work, empty, capsys, monkeypatch):
    _, files, folder = work
    target, code = made(work)
    part, blob = take_away(target, code, b"the offer")
    assert run_restore(empty, folder, monkeypatch, f"{code}\ny\n") == 0
    out = capsys.readouterr().out
    assert "Restored 1 ticket, 6 files in all" in out
    assert "Missing: offer äöü & more.txt (ABC-7). Run it again when the file is back." in out
    assert content(empty) == {k: v for k, v in files.items() if k != OFFER}
    # not back yet: said, and there is nothing else to ask about
    assert run_restore(empty, folder, monkeypatch, f"{code}\n") != 0
    err = capsys.readouterr().err
    assert "is missing: offer" in err and "[y/N]" not in err
    # back: only this file comes, and what was changed here since stays
    chat = empty / ".orch/chat/2026-12-20.json"
    chat.write_bytes(b'{"messages": ["mine"]}')
    part.write_bytes(blob)
    assert run_restore(empty, folder, monkeypatch, f"{code}\n") == 0
    assert "Restored 0 tickets, 1 file in all" in capsys.readouterr().out
    assert content(empty) == {**files, "chat/2026-12-20.json": chat.read_bytes()}
    # all of it is here now: a workspace with tickets is refused again
    with pytest.raises(repo.Refused, match="already has tickets"):
        safecopy.restore(empty, folder, code)


def test_orch_6912_a_missing_ticket_comes_back_on_the_second_run(work, empty):
    _, files, folder = work
    target, code = made(work)
    part, blob = take_away(target, code, files[f"tickets/{T}.json"])
    with pytest.raises(safecopy.Missing) as no:
        safecopy.restore(empty, folder, code)
    assert no.value.names == [f"a ticket ({T}.json)"]
    assert safecopy.restore(empty, folder, code, rest=True)["tickets"] == 0
    part.write_bytes(blob)
    assert safecopy.restore(empty, folder, code)["tickets"] == 1
    assert content(empty) == files


def test_orch_6912_the_file_of_a_ticket_deleted_since_stays_away(work, empty):
    _, _, folder = work
    target, code = made(work)
    part, blob = take_away(target, code, b"the offer")
    safecopy.restore(empty, folder, code, rest=True)
    (empty / f".orch/tickets/{T}.json").unlink()
    part.write_bytes(blob)
    r = safecopy.restore(empty, folder, code)
    assert (r["files"], r["kept"]) == (0, []) and OFFER not in content(empty)


def test_orch_6912_a_file_made_here_since_is_never_replaced(work, empty):
    _, _, folder = work
    target, code = made(work)
    part, blob = take_away(target, code, b"the offer")
    safecopy.restore(empty, folder, code, rest=True)
    (empty / ".orch" / OFFER).parent.mkdir(exist_ok=True)
    (empty / ".orch" / OFFER).write_bytes(b"my own")
    part.write_bytes(blob)
    assert safecopy.restore(empty, folder, code)["kept"] == [OFFER]
    assert content(empty)[OFFER] == b"my own"


def test_orch_6912_a_second_run_takes_the_same_code_only(work, empty):
    _, _, folder = work
    target, code = made(work)
    part, blob = take_away(target, code, b"the offer")
    safecopy.restore(empty, folder, code, rest=True)
    part.write_bytes(blob)
    with pytest.raises(repo.Refused, match="does not fit"):
        safecopy.restore(empty, folder, "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    assert OFFER not in content(empty)


def test_orch_6912_a_copy_without_any_of_its_files_does_not_ask(work, empty, capsys, monkeypatch):
    root, _, folder = work
    (root / f".orch/tickets/{T}/evidence/empty.txt").unlink()  # an empty file is never missing
    target, code = made(work)
    shutil.rmtree(target / "parts")
    assert run_restore(empty, folder, monkeypatch, f"{code}\ny\n") != 0
    err = capsys.readouterr().err
    assert "6 files of this copy are missing" in err and "[y/N]" not in err
    assert content(empty) == {}


def test_one_ticket_is_one_ticket(work, empty, capsys, monkeypatch):
    _, _, folder = work
    _, code = made(work)
    monkeypatch.setattr("sys.stdin", io.StringIO(code + "\n"))
    assert cli.main(["--dir", str(empty), "copy", "restore", str(folder)]) == 0
    assert "Restored 1 ticket, 7 files in all" in capsys.readouterr().out


def test_the_command_a_restore_names_also_turns_off_what_one_ticket_has_on(work, empty, monkeypatch):
    """A ticket can have the sandbox on by itself, also one whose folder is gone. The refusal names a command
    for it, and that command works."""
    from orch import sandbox, tickets

    _, _, folder = work
    _, code = made(work)
    tid = tickets.create(empty, "Lost", "human:tester")["id"]
    sandbox.set_value(empty, "sandbox.mode", "on", True, tid)
    for p in (empty / ".orch/tickets").glob(f"{tid}*"):
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    sandbox.set_value(empty, "sandbox.mode", "on", True)
    with pytest.raises(repo.Refused) as no:
        safecopy.restore(empty, folder, code)
    both = f"(orch config set sandbox.mode off, then orch config set sandbox.mode workspace --ticket {tid})"
    assert both in str(no.value)
    sandbox.set_value(empty, "sandbox.mode", "off", True)
    with pytest.raises(sandbox.Refused, match="Only a person"):  # a helper still loosens nothing
        sandbox.set_value(empty, "sandbox.mode", "workspace", False, tid)
    sandbox.set_value(empty, "sandbox.mode", "workspace", True, tid)
    safecopy.restore(empty, folder, code)

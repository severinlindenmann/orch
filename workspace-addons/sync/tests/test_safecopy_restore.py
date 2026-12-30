"""ORCH-5202: getting the encrypted copy back on a new computer: the starter task of `orch init`, and what restore says."""

# ruff: noqa: F401, F811 - pytest takes the fixtures imported from test_safecopy by their names

import io
import json
import shutil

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

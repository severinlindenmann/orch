"""ORCH-4774: chat and questions are saved with no password check (ORCH-4718); sync pushes a password in them only
as [hidden], this computer keeps its own words, and nothing pauses. Secret-looking values are built at run time."""

import json
import os
import subprocess

import pytest
from test_step import NOW, TICKET, at, configure, run, save, success, ticket
from test_two_machines import edit, load, machines  # noqa: F401 - a fixture

from orch_sync import hiding, pause, repo, step

PW = "hunter2" + "Kx9"
KEY = "plain-words-" + "stored-0815"  # no label, no known shape: only the key store knows it
TOKEN = "ghp_" + "A1b2C3d4E5" * 3
WORDS = {"label": f"password: {PW}", "stored": f"take {KEY} for it", "token": f"use {TOKEN}"}
VALUES = {"label": PW, "stored": KEY, "token": TOKEN}


@pytest.fixture(autouse=True)
def stored_key(monkeypatch):
    from orch import keystore

    monkeypatch.setattr(keystore, "all_needles", lambda root: {"shop": KEY})


@pytest.fixture(params=WORDS)
def kind(request):
    return request.param


def question(n=1, **extra):
    base = {"id": f"q{n}", "text": "Which one?", "options": [], "recommended": None}
    return {**base, "answer": None, "answered_by": None, "via": None, **extra}


def chat(text, n=1, hour=12, **extra):
    line = {"at": at(hour), "by": "human:sam", "text": text, "chat_message": True, "id": f"m_{n:016d}"}
    return {**line, **extra}


def answered(text, **extra):
    return question(answer=text, answered_by="human:sam", via="web", **extra)


def full(words):
    asked = question(2, text=f"Is it {words}?", options=[f"Yes, {words}", "No"], recommended=f"Yes, {words}")
    asked["action"] = {"previews": {f"Yes, {words}": "a.png"}, "command": words}
    return dict(ticket(), questions=[answered(f"Take {words}"), asked], history=[chat(words)])


def everything(bare):
    """Every object the remote holds, as one text: a pushed password would be in it, also in an old commit."""
    git = ["git", "--git-dir", str(bare)]
    names = subprocess.run([*git, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"],
                           capture_output=True, check=True).stdout  # fmt: skip
    return subprocess.run([*git, "cat-file", "--batch"], input=names, capture_output=True, check=True).stdout


def raw(root):
    return (root / ".orch" / TICKET).read_bytes()


def test_a_password_leaves_only_as_hidden_and_stays_here(machines, kind):  # noqa: F811
    a, b, bare = machines
    save(a, value=full(WORDS[kind]))
    before = raw(a)
    for _ in range(3):
        state = success(a)
        assert state["paused"] is None and state["skipped"] == [] and state["notices"] == []
    assert raw(a) == before
    sent = everything(bare)
    assert VALUES[kind].encode() not in sent and b"[hidden" in sent
    head = step.oid(a, "HEAD")
    success(b)
    assert VALUES[kind] not in raw(b).decode() and "[hidden" in raw(b).decode()
    success(a)
    assert step.oid(a, "HEAD") == head and raw(a) == before  # a hidden word is no change on every pass


def test_edits_from_both_sides_keep_the_words_here(machines, kind):  # noqa: F811
    a, b, bare = machines
    save(a, value=full(WORDS[kind]))
    for root in (a, b, a):
        success(root)
    mine = load(a)
    edit(b, title="From B", updated_at=at(13), history=[*load(b)["history"], chat("Hello from B", 2, 13)])
    success(b)
    edit(a, history=[*mine["history"], chat(f"again {WORDS[kind]}", 3, 14)], updated_at=at(14))
    for root in (a, b, a, b):
        success(root)
    here = load(a)
    assert here["title"] == "From B" and here["questions"] == mine["questions"]
    assert [h["text"] for h in here["history"]] == [WORDS[kind], "Hello from B", f"again {WORDS[kind]}"]
    assert len(load(b)["history"]) == 3
    assert VALUES[kind].encode() not in everything(bare)


def test_a_password_from_the_other_computer_comes_hidden(machines, kind):  # noqa: F811
    a, b, bare = machines
    save(a)
    for root in (a, b):
        success(root)
    edit(b, questions=[answered(WORDS[kind])], updated_at=at(13))
    for root in (b, a, b):
        success(root)
    assert load(b)["questions"][0]["answer"] == WORDS[kind]
    assert "[hidden" in load(a)["questions"][0]["answer"]
    assert VALUES[kind].encode() not in everything(bare)


def test_a_pick_of_a_hidden_option_is_the_real_option_here(machines):  # noqa: F811
    a, b, bare = machines
    option = f"Yes, {WORDS['label']}"
    save(a, value=dict(ticket(), questions=[question(options=[option, "No"], recommended="No")]))
    for root in (a, b):
        success(root)
    shown = load(b)["questions"][0]
    assert shown["options"][0] != option
    edit(b, questions=[{**shown, "answer": shown["options"][0], "answered_by": "human:sam", "via": "web"}],
         updated_at=at(13))  # fmt: skip
    for root in (b, a, b):
        success(root)
    assert load(a)["questions"][0]["answer"] == option
    assert PW.encode() not in everything(bare)


def test_a_change_a_person_asks_for_is_hidden_in_the_task_too(machines, kind):  # noqa: F811
    """A card's answer that asks for changes becomes a task with the same words (tickets.ask_for_changes)."""
    a, b, bare = machines
    task = {"id": "c1", "text": f"Log in with {WORDS[kind]}", "done": False, "evidence": []}
    save(a, value=dict(ticket(), checklist=[{**task, "origin": "change_request"}]))
    for root in (a, b):
        success(root)
    edit(b, title="From B", updated_at=at(13))
    for root in (b, a, b):
        success(root)
    assert load(a)["title"] == "From B" and load(a)["checklist"][0]["text"] == task["text"]
    assert "[hidden" in load(b)["checklist"][0]["text"]
    assert VALUES[kind].encode() not in everything(bare)


def test_a_bare_value_under_a_password_name_and_odd_forms_of_a_key_are_hidden(root):
    repo.ensure(root)
    wide = "".join(chr(ord(c) + 0xFEE0) for c in KEY)  # full width: the same key once normalized
    asked = question(action={"password": PW, "key": "c1", "note": f"{KEY[:9]}\u200b{KEY[9:]}"})
    doc = dict(ticket(), questions=[asked], history=[chat(f"take {wide}")])
    shown = json.loads(once := hiding.view(root, TICKET, step.encoded(doc)))
    assert shown["questions"][0]["action"]["key"] == "c1"
    assert shown["questions"][0]["action"]["password"].startswith("[hidden]")
    assert shown["questions"][0]["action"]["note"].startswith("[hidden]")
    assert shown["history"][0]["text"] == "[hidden]"
    assert hiding.view(root, TICKET, once) == once
    assert json.loads(hiding.restore(root, TICKET, once, step.encoded(doc))) == doc


def test_options_that_differ_only_in_the_password_stay_two(machines):  # noqa: F811
    a, b, bare = machines
    options = [f"password: {PW}", f"password: {PW}Two", "No"]
    asked = question(
        options=options, recommended=options[1], action={"previews": dict.fromkeys(options, "a.png")}
    )
    save(a, value=dict(ticket(), questions=[asked]))
    for root in (a, b, a):
        success(root)
    seen = load(b)["questions"][0]
    assert len(set(seen["options"])) == 3 and seen["recommended"] == seen["options"][1]
    assert set(seen["action"]["previews"]) == set(seen["options"])
    edit(b, questions=[{**seen, "answer": seen["options"][1], "answered_by": "human:sam", "via": "web"}],
         title="From B", updated_at=at(13))  # fmt: skip
    for root in (b, a, b, a):
        success(root)
    assert load(a)["questions"] == [{**asked, "answer": options[1], "answered_by": "human:sam", "via": "web"}]
    assert load(b)["questions"][0]["options"] == seen["options"]
    assert PW.encode() not in everything(bare)


def test_a_key_saved_after_an_unsent_commit_is_not_in_what_is_sent(machines, monkeypatch):  # noqa: F811
    from orch import keystore

    a, b, bare = machines
    monkeypatch.setattr(keystore, "all_needles", lambda root: {})
    save(a)
    success(a)
    edit(a, questions=[answered(WORDS["stored"])], updated_at=at(13))
    with monkeypatch.context() as m:
        m.setattr(repo, "push", lambda *args, **kw: (_ for _ in ()).throw(repo.Refused("offline")))
        assert run(a)["last_error"]
    assert KEY in repo.git(a, "show", f"HEAD:{TICKET}").stdout.decode()  # committed here, never sent
    monkeypatch.setattr(keystore, "all_needles", lambda root: {"shop": KEY})
    success(a)
    assert KEY.encode() not in everything(bare)
    assert load(a)["questions"][0]["answer"] == WORDS["stored"]
    for root in (b, a):
        success(root)
    assert load(a)["questions"][0]["answer"] == WORDS["stored"]


def test_local_backup_then_a_remote_sends_no_password(machines, kind):  # noqa: F811
    from test_step import set_remote

    a, _, bare = machines
    configure(a)
    save(a, value=full(WORDS[kind]))
    success(a)
    assert set_remote(a, bare) == 0
    success(a)
    assert VALUES[kind].encode() not in everything(bare)
    assert load(a) == full(WORDS[kind])


def test_a_text_the_remote_already_has_is_not_changed_for_ever(machines, monkeypatch):  # noqa: F811
    """Only computer A knows the key B wrote: A hides nothing that is already there, so both come to rest."""
    from orch import keystore

    a, b, _ = machines
    monkeypatch.setattr(keystore, "all_needles", lambda root: {"shop": KEY} if root == a else {})
    save(b, value=dict(ticket(), history=[chat(WORDS["stored"])]))
    for root in (b, a, b, a):
        success(root)
    assert step.oid(a, "HEAD") == step.oid(b, "HEAD")
    assert load(a) == load(b) and len(load(a)["history"]) == 1


@pytest.mark.parametrize("keep", ["mine", "theirs"])
def test_a_choice_never_refuses_and_sends_no_password(machines, kind, keep):  # noqa: F811
    a, b, bare = machines
    save(a, value=full(WORDS[kind]))
    for root in (a, b):
        success(root)
    # a far-future date from the other computer: sync asks a person which copy to keep
    edit(b, title="From B", updated_at=at(12 + 72))
    commit_as_b = run(b)
    assert commit_as_b["last_error"] is None
    assert run(a)["paused"]["files"] == [TICKET]
    state = pause.resolve(a, TICKET, keep, now=NOW if keep == "mine" else at(12 + 72))
    assert "secret" not in (state["last_error"] or "")
    assert load(a)["questions"] == full(WORDS[kind])["questions"]
    assert load(a)["history"][0]["text"] == WORDS[kind]
    assert VALUES[kind].encode() not in everything(bare)


def test_keys_that_cannot_be_read_hold_only_that_ticket_back(root, monkeypatch):
    from orch import keystore

    configure(root)
    save(root, value=full(WORDS["stored"]))
    save(root, "tickets/t_second.json", dict(ticket(), id="t_second"))
    monkeypatch.setattr(keystore, "all_needles", lambda root: 1 / 0)
    state = success(root)
    assert state["paused"] is None and hiding.UNREADABLE in " ".join(state["skipped"])
    assert KEY not in repo.git(root, "ls-tree", "-r", "HEAD").stdout.decode()
    assert step.entries(root, "HEAD").keys() == {"tickets/t_second.json"}


def test_a_short_field_and_a_link_stay_valid(root):
    link = {"label": "Preview", "url": f"https://example.org/?token={TOKEN}"}
    card = question(group="g" * 60 + f" pw: {PW}", links=[link], card={"kind": "choice", "title": "Pick"})
    line = chat("Done", summary=("x" * 175 + f" password: {PW}"))
    doc = dict(ticket(), questions=[card], history=[line])
    configure(root)
    save(root, value=doc)
    assert success(root)["skipped"] == []
    sent = json.loads(repo.git(root, "show", f"HEAD:{TICKET}").stdout)
    step.document(TICKET, step.encoded(sent))
    assert PW not in json.dumps(sent) and TOKEN not in json.dumps(sent)
    assert load(root) == doc


def test_what_is_hidden_is_hidden_once(root, kind):
    repo.ensure(root)
    once = hiding.view(root, TICKET, step.encoded(full(WORDS[kind])))
    assert VALUES[kind].encode() not in once
    assert hiding.view(root, TICKET, once) == once
    assert json.loads(hiding.restore(root, TICKET, once, step.encoded(full(WORDS[kind])))) == full(
        WORDS[kind]
    )


@pytest.mark.skipif(os.name == "nt", reason="the card's terminal")
@pytest.mark.parametrize("kind", ["label", "stored"])
def test_the_output_file_of_a_card_run_is_sent_without_the_password(machines, kind):  # noqa: F811
    """ORCH-4804: a card runs in the terminal with a password in its command; no object of the remote has it."""
    from orch import runcard, tickets

    a, _, bare = machines
    tool = a / "tool.sh"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    option = f"--password={PW}" if kind == "label" else KEY
    card = {"kind": "run", "title": "Run this", "run": runcard.parse(a, f"./tool.sh {option}")}
    save(a)
    success(a)  # the ticket is there already: its files go
    edit(a, status="active", questions=[question(text="Run this", card=card)])
    tid = TICKET.split("/")[1].removesuffix(".json")
    q = tickets.load(a, tid)["questions"][0]
    claim = {"ticket": tid, "question": "q1", "by": "human:sam", "kind": "cardrun", "terminal": "t_term01",
             "digest": tickets.question_digest(q), "at": at(12), "check": None,
             "exe": runcard.cardrun_exe(runcard.check_spec(a, card["run"]))}  # fmt: skip
    runcard._put_claim(a, "made-up-code-made-up-code", claim)
    assert runcard.termrun(a, tid, "q1", "made-up-code-made-up-code", say=lambda s: None, ask=lambda: "",
                           run_argv=lambda *args: (0, b"All done.\r\n")) == 0  # fmt: skip
    edit(a, questions=[])  # a ticket with a run card is left out of sync today; its file must be safe anyway
    success(a)
    sent = everything(bare)
    assert b"All done." in sent and b"card-run-q1.txt" in sent and VALUES[kind].encode() not in sent

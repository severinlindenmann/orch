"""ORCH-6567: a file Backup cannot check for passwords waits by itself. Everything else is saved, one Home
question covers the waiting files, and nothing unchecked goes into the copy before a person says so."""

import pytest
from test_step import NOW, TICKET, configure, run, save, success, tracked
from test_two_machines import both, machines

from orch_sync import act, cli, needs, pause, repo, step

__all__ = ["machines"]

ART = "tickets/t_abc123/artifacts/"
PDF = ART + "offer.pdf"
NOTE = ART + "notes.txt"
BYTES = b"%PDF-1.4\nbytes"


def _act(root, verb, target):
    args = type("Args", (), {"verb": verb, "target": target, "by": None})()
    return act.act(root, {}, args)


def waiting_rows(root):
    return [r for r in needs.rows(root) if r["kind"] == "sync:unchecked"]


def start(root, *pdfs):
    configure(root)
    save(root)
    for path in pdfs:
        save(root, path, BYTES)
    save(root, NOTE, b"hello")


def test_only_the_unchecked_file_waits(root, capsys):
    start(root, PDF)
    state = success(root)
    assert state["paused"] is None and state["waiting"] == [PDF]
    assert tracked(root) == {TICKET, NOTE}
    capsys.readouterr()
    assert cli.main(["--dir", str(root), "now"]) == 0
    assert (
        "offer.pdf (waits for you on Home: it could not be checked for passwords or keys. "
        "Everything else is saved)" in capsys.readouterr().out
    )


def test_later_changes_are_saved_while_it_waits(root):
    start(root, PDF)
    success(root)
    save(root, NOTE, b"changed")
    success(root)
    assert step.blob(root, step.entries(root, "HEAD")[NOTE]) == b"changed"
    assert PDF not in tracked(root)


def test_a_new_version_waits_and_the_copy_keeps_the_included_one(root):
    start(root, PDF)
    success(root)
    _act(root, "include", PDF)
    save(root, PDF, b"%PDF-1.4\nsecond")
    assert success(root)["waiting"] == [PDF]
    assert step.blob(root, step.entries(root, "HEAD")[PDF]) == BYTES


def test_one_question_names_every_waiting_file(root):
    other = ART + "plan.zip"
    start(root, PDF, other)
    success(root)
    (row,) = waiting_rows(root)
    assert row["answer"]["options"] == ["Include them", "Leave them out"]
    assert "offer.pdf" in row["text"] and "plan.zip" in row["text"]
    assert row["actions"][0]["target"].startswith("waiting:")
    assert act._paused_needs(root) == 0


@pytest.mark.parametrize("verb", ["include", "leave-out"])
def test_one_answer_settles_every_file_the_question_named(root, verb):
    other = ART + "plan.zip"
    start(root, PDF, other)
    success(root)
    target = waiting_rows(root)[0]["actions"][0]["target"]
    assert _act(root, verb, target)["paused"] is False
    assert waiting_rows(root) == []
    assert tracked(root) == {TICKET, NOTE} | ({PDF, other} if verb == "include" else set())
    assert success(root)["waiting"] == []


def test_an_answer_never_covers_a_file_the_question_did_not_name(root):
    other = ART + "plan.zip"
    start(root, PDF, other)
    success(root)
    target = waiting_rows(root)[0]["actions"][0]["target"]
    save(root, ART + "late.pdf", BYTES)
    success(root)
    with pytest.raises(repo.Refused):
        _act(root, "include", target)
    assert tracked(root) == {TICKET, NOTE}


def test_more_than_five_are_asked_in_turns(root):
    pdfs = [ART + f"{n}.pdf" for n in range(7)]
    start(root, *pdfs)
    success(root)
    (row,) = waiting_rows(root)
    assert "4.pdf" in row["text"] and "5.pdf" not in row["text"] and "2 more" in row["text"]
    _act(root, "include", row["actions"][0]["target"])
    assert set(pdfs[:5]) <= tracked(root) and not set(pdfs[5:]) & tracked(root)
    assert waiting_rows(root)[0]["answer"]["options"] == ["Include them", "Leave them out"]


def test_a_found_password_still_pauses_everything(root):
    start(root, PDF)
    save(root, ART + "key.txt", b"orp_" + b"x" * 30)
    assert run(root)["paused"]["files"] == [ART + "key.txt"]
    assert step.oid(root, "HEAD") is None
    assert waiting_rows(root) == []  # nothing is saved: the pause is the one question


def test_a_removed_waiting_file_takes_its_question_with_it(root):
    start(root, PDF)
    success(root)
    (root / ".orch" / PDF).unlink()
    assert waiting_rows(root) == []
    assert success(root)["waiting"] == []


def test_a_file_both_computers_have_differently_still_asks_which(machines):
    a, b, _ = both(machines)
    save(a, PDF, b"%PDF-1.4\nfrom a")
    run(a)
    pause.resolve(a, PDF, "mine", now=NOW)
    save(b, PDF, b"%PDF-1.4\nfrom b")
    assert run(b)["paused"]["files"] == [PDF]
    assert repo.safe(b, PDF).read_bytes() == b"%PDF-1.4\nfrom b"


def test_the_other_computer_keeps_syncing_while_a_file_waits(machines):
    a, b, _ = both(machines)
    save(a, PDF, BYTES)
    success(a)
    save(b, NOTE, b"from b")
    success(b)
    success(a)
    assert repo.safe(a, NOTE).read_bytes() == b"from b"
    assert PDF not in tracked(a) and repo.safe(a, PDF).read_bytes() == BYTES


def test_including_a_new_version_does_not_pause_two_computers(machines):
    a, _b, _ = both(machines)
    save(a, PDF, BYTES)
    success(a)
    _act(a, "include", PDF)
    save(a, PDF, b"%PDF-1.4\nsecond")
    assert success(a)["waiting"] == [PDF]
    assert _act(a, "include", PDF)["paused"] is False
    state = success(a)
    assert state["waiting"] == [] and state["paused"] is None
    assert step.blob(a, step.entries(a, "HEAD")[PDF]) == b"%PDF-1.4\nsecond"


@pytest.mark.parametrize("files", [(PDF,), (PDF, ART + "plan.zip")])
def test_a_button_never_includes_bytes_written_after_the_question(root, files):
    start(root, *files)
    success(root)
    target = waiting_rows(root)[0]["actions"][0]["target"]
    save(root, PDF, b"%PDF-1.4\nswapped")
    with pytest.raises(repo.Refused):
        _act(root, "include", target)
    assert tracked(root) == {TICKET, NOTE}

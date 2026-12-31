"""ORCH-5713: a file Backup cannot check for passwords (a PDF here) says so, in `orch sync now` and in its
Needs row, with Backup on this computer only; the person includes it or leaves it out."""

import pytest
from test_step import NOW, TICKET, configure, run, save, success, tracked
from test_two_machines import both, machines

from orch_sync import act, cli, needs, pause, repo

__all__ = ["machines"]

PDF = "tickets/t_abc123/artifacts/new part.pdf"
SECRET_NAME = "tickets/t_abc123/artifacts/secret.pdf"  # its name must not turn it into a password case


def attached(root, path=PDF):
    """A helper's attached file on a ticket that already has its first copy."""
    configure(root)
    save(root)
    success(root)
    save(root, path, b"%PDF-1.4\nbytes")


def row(root, path=PDF):
    return next(r for r in needs.rows(root) if r["title"] == path.rsplit("/", 1)[1])


@pytest.mark.parametrize("path", [PDF, SECRET_NAME])
def test_sync_now_and_the_needs_row_say_it_could_not_be_checked(root, path, capsys):
    attached(root, path)
    capsys.readouterr()
    name = path.rsplit("/", 1)[1]

    assert cli.main(["--dir", str(root), "now"]) == 0
    why = "waits for you on Home: it could not be checked for passwords or keys. Everything else is saved"
    assert f"Not synced, 1 file: {name} ({why})." in capsys.readouterr().out

    found = row(root, path)
    assert found["text"] == (
        f"Not backed up: {name} could not be checked for passwords or keys. Everything else is saved."
    )
    assert found["answer"]["options"] == ["Include it", "Leave it out"]
    assert [a["label"] for a in found["actions"]] == ["Include it", "Leave it out", "View file", "Look again"]
    assert "other computer" not in str(found)

    cli.main(["--dir", str(root), "status"])
    status = capsys.readouterr().out
    assert f"{name} ({why})" in status
    assert "Problem:" not in status
    assert "tickets/" not in status


def test_include_it_syncs_the_file(root):
    attached(root)
    cli.main(["--dir", str(root), "now"])
    args = type("Args", (), {"verb": "include", "target": PDF, "by": None})()
    assert act.act(root, {}, args) == {"paused": False, "text": "Included."}
    assert tracked(root) == {TICKET, PDF}
    assert success(root)["paused"] is None


def test_leave_it_out_keeps_the_file_here_and_says_why(root):
    attached(root)
    cli.main(["--dir", str(root), "now"])
    args = type("Args", (), {"verb": "leave-out", "target": PDF, "by": None})()
    assert act.act(root, {}, args)["paused"] is False
    assert tracked(root) == {TICKET}
    state = success(root)
    assert state["paused"] is None
    assert act._not_synced(root, state) == [
        {"name": "new part.pdf", "why": "could not be checked for passwords or keys"}
    ]


def _act(root, verb, path=PDF):
    args = type("Args", (), {"verb": verb, "target": path, "by": None})()
    return act.act(root, {}, args)


def test_the_first_copy_ever_says_it_too(root):
    configure(root)
    save(root)
    save(root, PDF, b"%PDF-1.4\nbytes")
    cli.main(["--dir", str(root), "now"])
    assert row(root)["answer"]["options"] == ["Include it", "Leave it out"]


def test_a_file_from_the_other_computer_can_be_included(machines):
    a, b, _ = both(machines)
    save(a, PDF, b"%PDF-1.4\nfrom a")
    run(a)
    pause.resolve(a, PDF, "mine", now=NOW)
    assert run(b)["paused"]["files"] == [PDF]
    assert row(b)["answer"]["options"] == ["Include it"]
    assert _act(b, "include")["paused"] is False
    assert repo.safe(b, PDF).read_bytes() == b"%PDF-1.4\nfrom a"


def test_a_pdf_changed_on_both_computers_keeps_its_two_choices(machines):
    a, b, _ = both(machines)
    save(a, PDF, b"%PDF-1.4\nbase")
    run(a)
    pause.resolve(a, PDF, "mine", now=NOW)
    run(b)
    pause.resolve(b, PDF, "mine", now=NOW)
    success(a)
    success(b)
    save(a, PDF, b"%PDF-1.4\nfrom a")
    run(a)
    pause.resolve(a, PDF, "mine", now=NOW)
    save(b, PDF, b"%PDF-1.4\nfrom b")
    assert run(b)["paused"]["files"] == [PDF]
    assert row(b)["answer"]["options"] == ["Keep mine", "Keep theirs"]
    with pytest.raises(repo.Refused):
        _act(b, "include")

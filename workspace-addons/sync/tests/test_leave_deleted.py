"""ORCH-6751: Leave deleted takes the ticket away that the backup had put back, and it stays away."""

import json
import os

import pytest
from test_step import ART, NOW, TICKET, configure, save, success, ticket, tracked

from orch_sync import cli, needs, repo

SECRET = "ghp_" + "A1b2C3d4E5" * 3
FOLDER = "tickets/t_abc123/artifacts/"


def missing(root, files=("a.txt",)):
    """A ticket with files is backed up, its file goes, and the next backup puts it back and asks."""
    configure(root)
    save(root)
    save(root, "tickets/t_def456.json", {**ticket(), "id": "t_def456", "title": "Another"})
    for name in files:
        save(root, FOLDER + name, f"text of {name}".encode())
    success(root)
    repo.safe(root, TICKET).unlink()
    success(root)
    assert repo.safe(root, TICKET).exists()
    return next(r for r in needs.rows(root) if r["kind"] == "sync:deleted")


def leave(root):
    return cli.main(["--dir", str(root), "act", "leave-deleted", "--json", "--", "t_abc123"])


def test_the_ticket_and_its_files_are_gone_and_stay_gone(root):
    assert missing(root)["actions"][0]["verb"] == "leave-deleted"
    assert leave(root) == 0
    assert not repo.safe(root, TICKET).exists() and not repo.safe(root, "tickets/t_abc123").exists()
    for _ in range(2):  # not only until the next backup
        success(root)
        assert not repo.safe(root, TICKET).exists()
        assert tracked(root) == {"tickets/t_def456.json"}
        assert not [r for r in needs.rows(root) if r["kind"] == "sync:deleted"]


def test_the_command_does_the_same(root, capsys):
    missing(root)
    assert cli.main(["--dir", str(root), "deleted", "t_abc123"]) == 0
    assert "stays deleted" in capsys.readouterr().out
    assert not repo.safe(root, TICKET).exists()


def test_a_ticket_with_many_files_asks_no_second_question(root):
    missing(root, [f"n{n}.txt" for n in range(30)])
    assert leave(root) == 0
    assert not success(root).get("paused")
    assert tracked(root) == {"tickets/t_def456.json"}


def test_a_ticket_changed_since_the_backup_stays(root, capsys):
    missing(root)
    save(root, TICKET, {**ticket(), "note": "written after it came back"})
    assert leave(root) == 2
    assert "changed" in capsys.readouterr().err
    assert json.loads(repo.safe(root, TICKET).read_text())["note"] == "written after it came back"
    assert cli.read(root, "allow-delete") == {}  # nothing is left that a later pass could use
    success(root)
    assert leave(root) == 0  # backed up now: the choice works
    success(root)
    assert TICKET not in tracked(root)


@pytest.mark.parametrize("path", [ART, FOLDER + "new.txt"])
def test_a_file_the_backup_does_not_have_is_never_lost(root, path):
    """Changed or added after the last backup: it stays on this computer, and the backup goes on without it."""
    missing(root)
    save(root, path, b"only here")
    assert leave(root) == 0
    state = success(root)
    assert repo.safe(root, path).read_bytes() == b"only here"
    assert tracked(root) == {"tickets/t_def456.json"}
    assert any(path.rpartition("/")[2] in s for s in state["skipped"])


def test_ok_keeps_it(root):
    missing(root)
    assert cli.main(["--dir", str(root), "act", "restored", "--json", "--", "t_abc123"]) == 0
    success(root)
    assert repo.safe(root, TICKET).exists() and {TICKET, ART} <= tracked(root)


@pytest.mark.skipif(os.name == "nt", reason="links need a right on Windows")
def test_a_link_in_the_tickets_folder_never_stops_the_backup(root, tmp_path):
    missing(root, ["a.txt", "b.txt"])
    (tmp_path / "elsewhere.txt").write_text("not here")
    os.symlink(tmp_path / "elsewhere.txt", root / ".orch" / FOLDER / "link.txt")
    backed_up = root / ".orch" / FOLDER / "b.txt"  # a file of the backup that is a link by now
    backed_up.unlink()
    os.symlink(tmp_path / "elsewhere.txt", backed_up)
    assert leave(root) == 0
    for _ in range(2):
        success(root)
        assert tracked(root) == {"tickets/t_def456.json"}
    assert (tmp_path / "elsewhere.txt").read_text() == "not here" and backed_up.is_symlink()


def test_words_the_backup_only_has_hidden_are_kept_on_this_computer(root):
    missing(root)
    live = {**ticket(), "history": [{"at": NOW, "by": "human:x", "text": f"the key is {SECRET}"}]}
    save(root, TICKET, live)
    assert not success(root).get("paused")
    assert SECRET.encode() not in repo.git(root, "show", f"HEAD:{TICKET}").stdout
    assert leave(root) == 0 and not repo.safe(root, TICKET).exists()
    (kept,) = (root / ".orch/run/sync/mine/tickets").glob("t_abc123.json-*")
    assert SECRET in kept.read_text()


def words(rows):
    """Everything a person reads of the rows on Home; not the commands."""
    for r in rows:
        yield from (r["title"], r["text"], *(r.get("answer") or {}).get("options", ()))
        for a in r.get("actions", ()):
            yield from (a["label"], *(a.get("review") or {}).values())


def test_home_says_backup_as_the_backup_page_does(root, monkeypatch):
    """One word for one thing: Home said Not synced and Sync paused."""
    import re

    from orch_sync import pause

    said = []
    missing(root)
    said += words(needs.rows(root))
    save(root, FOLDER + "offer.pdf", b"%PDF-1.4\nbytes")
    success(root)
    said += words(needs.rows(root))
    assert any(t.startswith("Not backed up: offer.pdf") for t in said)
    monkeypatch.setattr(cli, "address_change", lambda r: {"old": "a", "new": "b", "by": None, "at": NOW})
    monkeypatch.setattr(needs, "_unconfirmed", lambda r: True)
    monkeypatch.setattr(needs, "_needs_move", lambda r: True)
    for reason, files, more in (
        ("Conflicting result needs a person", [ART], {}),
        (f"Not synced: {ART}: secret", [ART], {}),
        (pause.MANY + " (9). Apply?", [ART, FOLDER + "b.txt"], {}),
        ("Incoming tree has a refused file", [], {}),
        (pause.EMPTY_REMOTE, [], {"kind": pause.HISTORY}),
        ("The two histories cannot be combined", [], {"kind": pause.HISTORY}),
    ):
        state = cli.read(root, "state")
        state["paused"] = {
            "reason": reason,
            "files": files,
            "since": "2026-01-01T00:00:00Z",
            "remote_sha": None,
            **more,
        }
        monkeypatch.setattr(
            cli, "read", lambda r, name, s=state, real=cli.read: s if name == "state" else real(r, name)
        )
        said += words(needs.rows(root))
    assert any(t.startswith("Backup paused: ") for t in said)
    assert not [t for t in said if re.search(r"\bsync", t, re.IGNORECASE)]


@pytest.mark.parametrize("status, shown", [("open", None), ("active", "t_abc123")])  # "open" is Backlog
def test_the_question_shows_for_a_ticket_in_backlog(root, status, shown):
    """ORCH-6972: a parked ticket gives no row, so the question about its missing file keeps no ticket."""
    configure(root)
    save(root, TICKET, {**ticket(), "status": status})
    save(root, "tickets/t_def456.json", {**ticket(), "id": "t_def456", "title": "Another"})
    success(root)
    repo.safe(root, TICKET).unlink()
    success(root)
    (r,) = [r for r in needs.rows(root) if r["kind"] == "sync:deleted"]
    assert r["ticket"] == shown and r["actions"][0]["target"] == "t_abc123"

"""ORCH-3547 (Pilatus report r-1209-0806): a helper in its ticket copy wrote its files to the relative path
`orch ticket artifacts-dir` printed, so they landed in the copy's own .orch folder and never reached the
ticket; a --draft card then showed only the path. artifacts-dir now always prints the real ticket's full
folder (ORCH-6862: also at the workspace root), and a card reads a file from the ticket's own copy (and
keeps it on the ticket). A --draft whose title is a file path shows that file (ORCH-3545,
test_ask_path_title.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orch import tickets


@pytest.fixture
def tid(proj, new_ticket):
    return new_ticket("Write the offer")


@pytest.fixture
def copy(proj, tid, tmp_path, monkeypatch):
    c = tmp_path.parent / f"{tmp_path.name}_copies" / ".orch-work" / "ab12cd34" / tid
    c.mkdir(parents=True)
    monkeypatch.setattr(tickets, "own_copy", lambda root, t: Path(os.path.realpath(c)) if t == tid else None)
    return c


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


def test_artifacts_dir_in_a_ticket_copy_is_the_real_tickets_full_folder(proj, run, tid, copy, monkeypatch):
    at_root = run("ticket", "artifacts-dir", tid)[1].strip()  # asked at the root, used from the copy later
    assert Path(at_root) == (proj / ".orch" / "tickets" / tid / "artifacts").resolve()
    monkeypatch.setenv("ORCH_ROOT", str(proj.resolve()))
    monkeypatch.chdir(copy)
    code, out, err = run("ticket", "artifacts-dir", tid)
    assert code == 0, err
    shown = Path(out.strip())
    assert str(shown) == at_root
    (shown / "offer.md").write_text("# Offer\n\nThree lines.\n", encoding="utf-8")  # as a helper would
    assert [r["name"] for r in json.loads(run("ticket", "artifacts", tid, "--json")[1])] == ["offer.md"]
    assert json.loads(run("ticket", "artifacts-dir", tid, "--json")[1])["path"] == str(shown)
    monkeypatch.chdir(proj / ".orch")  # a sub-folder of the workspace
    assert Path(run("ticket", "artifacts-dir", tid)[1].strip()).is_absolute()


@pytest.mark.parametrize("where", ["copy-artifacts", "copy-file"])
def test_a_card_shows_a_draft_from_the_tickets_own_copy(proj, run, tid, copy, monkeypatch, where):
    if where == "copy-artifacts":  # a short path written from the copy (what artifacts-dir once printed)
        rel = f".orch/tickets/{tid}/artifacts/offer.md"
    else:
        rel = "drafts/offer.md"
    (copy / rel).parent.mkdir(parents=True)
    (copy / rel).write_text("# Offer\n\nThe draft text itself.\n", encoding="utf-8")
    monkeypatch.setenv("ORCH_ROOT", str(proj.resolve()))
    monkeypatch.chdir(copy)
    code, out, err = run(
        "ask", tid, "Send this offer?", "--draft", "The offer", "--file", rel,
        "--then", "I send it", "--json",
    )  # fmt: skip
    assert code == 0, err
    card = json.loads(out)["card"]
    assert "The draft text itself." in json.dumps(card["preview"])  # the text, not only a path
    kept = proj / ".orch" / "tickets" / tid / "artifacts" / "offer.md"
    assert kept.read_text(encoding="utf-8").startswith("# Offer")  # and the ticket keeps the file
    assert ".orch-work" not in json.dumps(card)


def test_only_this_tickets_copy_and_the_file_rules_hold(proj, run, tid, copy, tmp_path, monkeypatch):
    other = copy.parent / "t_other"
    other.mkdir()
    (other / "x.md").write_text("other\n", encoding="utf-8")
    (copy / ".git").mkdir()
    (copy / ".git" / "x.md").write_text("git\n", encoding="utf-8")
    (copy / ".orch" / "secrets").mkdir(parents=True)
    (copy / ".orch" / "secrets" / "x.md").write_text("hunter2\n", encoding="utf-8")
    for bad in (other / "x.md", copy / ".git" / "x.md", copy / ".orch" / "secrets" / "x.md", copy / "no.md"):
        code, out, err = run(
            "ask", tid, "Q?", "--draft", "T", "--file", str(bad), "--then", "go",
        )  # fmt: skip
        assert code == 2, bad
        assert "hunter2" not in out + err
    if hasattr(os, "symlink") and os.name != "nt":
        os.symlink(other / "x.md", copy / "link.md")
        assert run("ask", tid, "Q?", "--draft", "T", "--file", str(copy / "link.md"), "--then", "go")[0] == 2
    assert not (proj / ".orch" / "tickets" / tid / "artifacts" / "x.md").exists()
    assert not read(proj, tid).get("questions")


def test_a_newer_draft_replaces_the_old_and_another_file_never_does(proj, run, tid, copy, monkeypatch):
    monkeypatch.setenv("ORCH_ROOT", str(proj.resolve()))
    monkeypatch.chdir(copy)
    kept = proj / ".orch" / "tickets" / tid / "artifacts" / "offer.md"

    def ask(path):
        return run("ask", tid, "Send it?", "--draft", "The offer", "--file", path, "--then", "go")

    mirror = copy / ".orch" / "tickets" / tid / "artifacts" / "offer.md"
    mirror.parent.mkdir(parents=True)
    for text in ("v1\n", "v2\n"):  # the helper improves its draft and asks again
        mirror.write_text(text, encoding="utf-8")
        assert ask(str(mirror))[0] == 0
        assert kept.read_text(encoding="utf-8") == text
    (copy / "other").mkdir()
    (copy / "other" / "offer.md").write_text("someone else\n", encoding="utf-8")
    code, _, err = ask("other/offer.md")
    assert code == 2 and "another name" in err
    assert kept.read_text(encoding="utf-8") == "v2\n"
    if os.name != "nt":
        outside = proj / "notes.md"
        outside.write_text("keep me\n", encoding="utf-8")
        kept.unlink()
        os.link(outside, kept)  # a hard link in the ticket's folder is replaced, never written through
        mirror.write_text("v3\n", encoding="utf-8")
        assert ask(str(mirror))[0] == 0
        assert (
            outside.read_text(encoding="utf-8") == "keep me\n" and kept.read_text(encoding="utf-8") == "v3\n"
        )


def test_a_helper_is_told_the_proof_file_rule_before_it_is_refused(proj, new_ticket):
    """ORCH-6147: helpers wrote proof files to a scratch folder and learned the rule from the refusal."""
    from orch import runs

    text = runs.fresh_prompt(tickets.load(proj, new_ticket("t")), [], proj)
    assert "temp or scratch folder" in text and "--file` refuses" in text


def test_a_refused_proof_file_in_a_hidden_folder_is_told_where_to_go(proj, run, tid, tmp_path):
    """ORCH-6532: a helper's temp test folder is hidden, and there the refusal gave no next step."""
    hidden = tmp_path.parent / f"{tmp_path.name}_out" / ".orch-test"
    hidden.mkdir(parents=True)
    (hidden / "run.txt").write_text("3 passed\n", encoding="utf-8")
    assert run("check", "add", tid, "Test it")[0] == 0
    code, _, err = run("check", "done", tid, "c1", "--file", str(hidden / "run.txt"))
    assert code == 2 and "must be inside this workspace" in err
    assert f"orch ticket artifacts-dir {tid}" in err  # the way on, with the real id
    assert "orch ticket attach" not in err  # no ready-made command reads out of a hidden folder

"""ORCH-4726: files a helper made in a working copy land in the ticket's one files folder."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from orch import copyfiles, tickets

ME = "agent:claude"


@pytest.fixture
def tid(proj, new_ticket):
    return new_ticket("Write the offer")


@pytest.fixture
def copy(proj, tid, tmp_path, monkeypatch):
    c = tmp_path.parent / f"{tmp_path.name}_copies" / ".orch-work" / "ab12cd34" / tid
    c.mkdir(parents=True)
    monkeypatch.setattr(tickets, "_own_copy", lambda root, t: Path(os.path.realpath(c)) if t == tid else None)
    return c


def _write(base: Path, tid: str, name: str, text: str) -> Path:
    p = base / ".orch" / "tickets" / tid / "artifacts" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _names(proj, tid):
    return [a["name"] for a in tickets.artifacts_list(proj, tid)]


def _text(proj, tid, name):
    return (proj / ".orch" / "tickets" / tid / "artifacts" / name).read_text(encoding="utf-8")


def test_a_finished_step_brings_the_files_of_the_copy(proj, tid, copy):
    src = _write(copy, tid, "report.html", "<h1>Report</h1>")
    _write(copy, tid, "pages/a.md", "a")
    tickets.check_add(proj, tid, "Write it", ME)
    tickets.check_done(proj, tid, "c1", [json.dumps({"type": "note", "ref": "done"})], ME)
    assert _names(proj, tid) == ["pages/a.md", "report.html"]
    assert src.is_file()  # the helper goes on with its own file
    history = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert "Added file report.html" in history


def test_the_summary_and_the_move_to_review_bring_them_too(proj, tid, copy):
    _write(copy, tid, "one.md", "1")
    tickets.set_summary(proj, tid, "Half done.", ME)
    assert _names(proj, tid) == ["one.md"]
    _write(copy, tid, "two.md", "2")
    tickets.set_status(proj, tid, "active", ME)
    assert _names(proj, tid) == ["one.md", "two.md"]


def test_a_newer_version_replaces_the_one_gathered_before(proj, tid, copy):
    _write(copy, tid, "plan.md", "first")
    assert copyfiles.gather(proj, tid) == ["plan.md"]
    assert copyfiles.gather(proj, tid) == []
    _write(copy, tid, "plan.md", "second version")
    assert copyfiles.gather(proj, tid) == ["plan.md"]
    assert _names(proj, tid) == ["plan.md"] and _text(proj, tid, "plan.md") == "second version"


def test_a_file_changed_on_the_ticket_is_never_overwritten(proj, tid, copy):
    tickets.attach(proj, tid, "plan.md", b"the person's words", "human:owner")
    _write(copy, tid, "plan.md", "the helper's words")
    assert copyfiles.gather(proj, tid) == ["plan-2.md"]
    assert _text(proj, tid, "plan.md") == "the person's words"
    _write(copy, tid, "plan.md", "the helper's newer words")
    assert copyfiles.gather(proj, tid) == ["plan-2.md"]
    assert _names(proj, tid) == ["plan-2.md", "plan.md"]


def test_a_file_deleted_on_the_ticket_stays_deleted(proj, tid, copy):
    _write(copy, tid, "old.md", "x")
    copyfiles.gather(proj, tid)
    (proj / ".orch" / "tickets" / tid / "artifacts" / "old.md").unlink()
    assert copyfiles.gather(proj, tid) == [] and _names(proj, tid) == []


def test_links_dot_files_and_another_ticket_are_left_alone(proj, tid, copy, tmp_path, new_ticket):
    other = new_ticket("Another")
    _write(copy, other, "theirs.md", "x")
    _write(copy, tid, ".hidden", "x")
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    try:
        os.symlink(outside, copy / ".orch" / "tickets" / tid / "artifacts" / "link.txt")
    except OSError:
        pass  # Windows without the right to make links
    assert copyfiles.gather(proj, tid) == []
    assert _names(proj, tid) == [] and _names(proj, other) == []


def test_the_workspace_itself_is_no_copy(proj, tid, monkeypatch):
    _write(proj, tid, "real.md", "x")
    monkeypatch.chdir(proj)
    assert copyfiles.gather(proj, tid) == []
    monkeypatch.chdir(proj / ".orch" / "tickets")
    assert copyfiles.gather(proj, tid) == []
    assert _names(proj, tid) == ["real.md"]


def test_a_worktree_the_helper_made_counts_but_not_what_git_tracks_there(proj, tid, tmp_path, monkeypatch):
    wt = tmp_path.parent / f"{tmp_path.name}_wt"
    wt.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=wt, check=True)
    _write(wt, tid, "tracked.md", "old")
    subprocess.run([*git, "add", "-f", "."], cwd=wt, check=True)
    subprocess.run([*git, "commit", "-qm", "x"], cwd=wt, check=True)
    _write(wt, tid, "new.md", "new")
    (wt / "src").mkdir()
    monkeypatch.chdir(wt / "src")
    assert copyfiles.gather(proj, tid) == ["new.md"]


@pytest.mark.parametrize("limit", ["MAX_FILES", "MAX_BYTES"])
def test_many_files_come_in_several_calls(proj, tid, copy, monkeypatch, limit):
    monkeypatch.setattr(copyfiles, limit, 1)
    _write(copy, tid, "a.md", "a")
    _write(copy, tid, "b.md", "b")
    assert copyfiles.gather(proj, tid) == ["a.md"]
    assert copyfiles.gather(proj, tid) == ["b.md"]
    assert copyfiles.gather(proj, tid) == []


def test_a_problem_never_stops_the_step(proj, tid, copy, monkeypatch):
    _write(copy, tid, "a.md", "x")

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(copyfiles, "_put", broken)
    assert copyfiles.gather(proj, tid) == []
    tickets.set_summary(proj, tid, "Still works.", ME)
    monkeypatch.undo()


def test_one_list_names_every_file_of_the_ticket(proj, run, tid, copy, monkeypatch):
    monkeypatch.setenv("ORCH_ROOT", str(proj.resolve()))
    _write(copy, tid, "report.md", "x")
    d = proj / ".orch" / "tickets" / tid
    (d / "evidence").mkdir(parents=True)
    (d / "evidence" / "shot.png").write_bytes(b"x")
    (d / "files").mkdir()
    (d / "files" / "voice.m4a").write_bytes(b"x")
    code, out, err = run("ticket", "artifacts", tid)
    assert code == 0, err
    assert "report.md" in out and "evidence of a task" in out and "shot.png" in out
    assert "from the phone" in out and "voice.m4a" in out
    rows = json.loads(run("ticket", "artifacts", tid, "--json")[1])
    assert [r["name"] for r in rows] == ["report.md"]  # the pages read this: unchanged

"""ORCH-2511 (Fernscout report 4): `orch ask --file` on a plain question dropped the file without a word (the
card said "with the attached 5 steps" and showed none): it is refused up front, with the card command that
shows it. `orch check record --output` takes a log from the ticket's own working copy, under the same file
rules as inside the workspace."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orch import tickets


@pytest.fixture
def tid(proj, run, new_ticket):
    t = new_ticket("Fern sign-in check")
    run("check", "add", t, "Run the e2e")
    return t


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("flags", "named", "hint"),
    [
        (("--file", "steps.md"), "--file would", "--file <file>"),
        (("--before", "steps.md", "--after", "steps.md"), "--before and --after would", "--before <file>"),
        (("--open", "https://example.org/x"), "--open would", "--open <address>"),
    ],
)
def test_a_plain_question_refuses_what_it_would_not_show(proj, run, tid, flags, named, hint):
    (proj / "steps.md").write_text("1. one\n2. two\n", encoding="utf-8")
    code, out, err = run(
        "ask", tid, "Go on with the attached 5 steps?", "--option", "Yes", "--option", "No",
        "--recommend", "Yes", *flags,
    )  # fmt: skip
    assert code == 2
    assert "A plain question shows only its text" in err and named in err
    assert f'orch ask {tid} "<question>" --draft "<title>" {hint} --then' in err  # the next step, one line
    assert not read(proj, tid).get("questions")  # nothing was asked


@pytest.mark.parametrize("eol", ["\n", "\r\n"])  # a file saved on Windows was refused: "control characters"
def test_the_same_file_is_shown_on_a_card(proj, run, tid, eol):
    (proj / "steps.md").write_bytes(f"1. one{eol}2. two{eol}".encode())
    code, out, err = run(
        "ask", tid, "Go on with these steps?", "--draft", "The 5 steps", "--file", "steps.md",
        "--then", "I start with step 1", "--json",
    )  # fmt: skip
    assert code == 0, err
    assert "one" in json.dumps(json.loads(out)["card"]["preview"])  # the file is on the card


def test_record_output_reads_a_log_in_the_tickets_own_copy(proj, run, tid, tmp_path, monkeypatch):
    copy = tmp_path.parent / f"{tmp_path.name}_copies" / ".orch-work" / "ab12cd34" / tid
    other = tmp_path.parent / f"{tmp_path.name}_copies" / ".orch-work" / "ab12cd34" / "T-other"
    for d in (copy, other):
        (d / "logs").mkdir(parents=True)
        (d / "logs" / "e2e.log").write_text("x" * 5000 + "\n3 passed\n", encoding="utf-8")
    (copy / ".env").write_text("A=b\n", encoding="utf-8")
    (copy / "logs" / "token.log").write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(
        tickets, "_own_copy", lambda root, t: Path(os.path.realpath(copy)) if t == tid else None
    )

    def record(output):
        return run(
            "check", "record", tid, "c1", "--cmd", "e2e/run.sh", "--exit", "0", "--output", str(output)
        )

    code, out, err = record(copy / "logs" / "e2e.log")  # the full path, as the report gave it
    assert code == 0 and "Recorded for c1" in out, err
    assert read(proj, tid)["checklist"][0]["evidence"][0]["output_tail"].endswith("3 passed\n")
    monkeypatch.chdir(copy)  # the helper works in the copy: a relative path
    assert tickets._output_tail(proj, "logs/e2e.log", tid).endswith("3 passed\n")
    monkeypatch.chdir(proj)
    for bad, why in (  # ORCH-3557: each refusal says why, and where the log may go
        (other / "logs" / "e2e.log", "was not found inside this workspace"),  # another ticket's copy
        (copy / ".." / "T-other" / "logs" / "e2e.log", "was not found inside this workspace"),
        (copy / ".env", "starts with a dot"),  # the file rules hold inside the copy
        (copy / "logs" / "token.log", "looks like a key, secret, token"),
        (copy / "logs", "is not a plain file"),
        (copy / "logs" / "none.log", "was not found inside this workspace"),
    ):
        code, out, err = record(bad)
        assert code == 2 and why in err and "Write the log to a plain file in the workspace" in err, (
            bad,
            err,
        )
    if hasattr(os, "symlink") and os.name != "nt":
        os.symlink(other / "logs" / "e2e.log", copy / "logs" / "link.log")  # a link out of the copy
        assert record(copy / "logs" / "link.log")[0] == 2
    assert len(read(proj, tid)["checklist"][0]["evidence"]) == 1


def test_record_output_secret_in_a_copy_log_is_refused(proj, run, tid, tmp_path, monkeypatch):
    copy = tmp_path.parent / f"{tmp_path.name}_copy"
    copy.mkdir()
    (copy / "run.log").write_text("ok\npassword: hunter2\n", encoding="utf-8")
    monkeypatch.setattr(tickets, "_own_copy", lambda root, t: Path(os.path.realpath(copy)))
    code, out, err = run("check", "record", tid, "c1", "--cmd", "x", "--output", str(copy / "run.log"))
    assert code == 2 and "hunter2" not in out + err
    assert not read(proj, tid)["checklist"][0].get("evidence")


def test_record_output_in_the_tickets_files_folder_says_why(proj, run, tid):
    # ORCH-3543: 19 refusals for a log in .orch/tickets/<id>/artifacts said only "must be a plain log file"
    files = proj / ".orch" / "tickets" / tid / "artifacts"
    files.mkdir(parents=True, exist_ok=True)
    (files / "test.log").write_text("3 passed\n", encoding="utf-8")
    code, out, err = run(
        "check", "record", tid, "c1", "--cmd", "pytest", "--exit", "0", "--output", str(files / "test.log")
    )
    assert code == 2 and "under .orch (also a ticket's files folder)" in err, err
    assert "Write the log to a plain file in the workspace, e.g. logs/test.log" in err

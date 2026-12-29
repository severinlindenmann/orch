"""Proof files (--file), proof chips and marks in ticket show, gitignore line."""

import json
import os
from pathlib import Path

import pytest

from orch import skills, tickets


def read(proj, tid):
    return json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))


@pytest.fixture
def tid(proj, run, new_ticket):
    t = new_ticket("Q3 invoice export")
    for text in ("Export CSV", "Send it"):
        run("check", "add", t, text)
    return t


def test_file_is_copied_with_metadata(proj, run, validate, tid):
    out = proj / "out"
    out.mkdir()
    (out / "q3 invoices.csv").write_text("a,b\n" * 100)
    code, text, _ = run(
        "check", "done", tid, "c1", "--file", "out/q3 invoices.csv", "--title", "Q3 invoices",
        "--role", "result", "--by", "agent:claude-code",
    )  # fmt: skip
    assert code == 0 and "Evidence copied: .orch/tickets/" in text
    t = read(proj, tid)
    validate(t)
    ev = t["checklist"][0]["evidence"][0]
    assert ev["type"] == "file" and ev["title"] == "Q3 invoices" and ev["role"] == "result"
    assert ev["by"] == "agent:claude-code" and ev["at"].endswith("Z") and "\\" not in ev["ref"]
    assert (proj / ev["ref"]).read_text() == "a,b\n" * 100
    assert (proj / ev["ref"]).parent == proj / ".orch" / "tickets" / tid / "evidence"


def test_copy_knows_when_the_file_changed_since(proj, run, validate, tid):
    """ORCH-1874: the copy remembers where it came from, so a rewrite of that file afterwards shows."""
    (proj / "docs").mkdir()
    (proj / "docs" / "welcome.md").write_text("Hi there!")
    run("check", "done", tid, "c1", "--file", "docs/welcome.md")
    t = read(proj, tid)
    validate(t)
    ev = t["checklist"][0]["evidence"][0]
    assert ev["source"] == "docs/welcome.md"
    assert not tickets.proof_changed(proj, tid, ev)
    (proj / "docs" / "welcome.md").write_text("Dear visitor.")
    assert tickets.proof_changed(proj, tid, ev)
    assert tickets.proof_source(proj, tid, ev) == b"Dear visitor."
    (proj / "docs" / "welcome.md").unlink()
    assert not tickets.proof_changed(proj, tid, ev)  # gone is not "changed": the copy is all there is
    assert not tickets.proof_changed(proj, tid, {**ev, "source": "../outside.md"})


def test_copy_sees_a_swapped_in_file_with_the_same_size_and_time(proj, run, tid):
    """ORCH-2010: a different file moved onto the source with equal size and mtime still shows as changed."""
    import shutil

    src = proj / "report.md"
    src.write_bytes(b"old\r\n")
    run("check", "done", tid, "c1", "--file", "report.md")
    ev = read(proj, tid)["checklist"][0]["evidence"][0]
    assert (proj / ev["ref"]).read_bytes() == b"old\r\n"
    assert not tickets.proof_changed(proj, tid, ev)
    assert not tickets.proof_changed(proj, tid, ev)  # unchanged stays unchanged

    def swap(data: bytes, n: int) -> None:
        new = proj / f"swap-{n}.md"
        new.write_bytes(data)
        shutil.copystat(src, new)
        src.replace(proj / f"kept-{n}.md")  # keep the old file so its id is not reused for the new one
        new.replace(src)
        assert src.read_bytes() == data

    swap(b"new\r\n", 1)
    assert tickets.proof_changed(proj, tid, ev)
    swap(b"old\r\n", 2)
    assert not tickets.proof_changed(proj, tid, ev)


def test_same_name_twice_keeps_both(proj, run, tid):
    (proj / "f.txt").write_text("1")
    run("check", "done", tid, "c1", "--file", "f.txt")
    (proj / "f.txt").write_text("2")
    run("check", "done", tid, "c2", "--file", "f.txt")
    t = read(proj, tid)
    refs = [c["evidence"][0]["ref"] for c in t["checklist"]]
    assert len(set(refs)) == 2 and [(proj / r).read_text() for r in refs] == ["1", "2"]


def test_same_file_on_two_steps_is_one_copy(proj, run, tid):
    # ORCH-3940: one page proved on two steps showed twice on the ticket (page.html and page-2.html)
    (proj / "page.html").write_text("<p>overview</p>")
    run("check", "done", tid, "c1", "--file", "page.html")
    run("check", "done", tid, "c2", "--file", "page.html")
    refs = [c["evidence"][0]["ref"] for c in read(proj, tid)["checklist"]]
    assert refs[0] == refs[1] == f".orch/tickets/{tid}/evidence/page.html"
    assert sorted(x.name for x in (proj / ".orch" / "tickets" / tid / "evidence").iterdir()) == ["page.html"]


def test_several_files_on_one_step_are_all_kept(proj, run, tid):
    # ORCH-448: pictures at 1280, 1920 and 390 on one step; before, only the last --file was kept
    for w in ("1280", "1920", "390"):
        (proj / f"shot-{w}.png").write_bytes(b"png" + w.encode())
    code, _, _ = run(
        "check", "done", tid, "c1", "--file", "shot-1280.png", "--file", "shot-1920.png",
        "--file", "shot-390.png", "--summary", "Looks right at three widths",
    )  # fmt: skip
    assert code == 0
    files = [e for e in read(proj, tid)["checklist"][0]["evidence"] if e["type"] == "file"]
    assert [Path(e["ref"]).name for e in files] == ["shot-1280.png", "shot-1920.png", "shot-390.png"]
    assert [(proj / e["ref"]).read_bytes() for e in files] == [b"png1280", b"png1920", b"png390"]


def test_done_line_names_every_kept_file(proj, run, tid):
    for n in ("a.txt", "b.txt"):
        (proj / n).write_text(n)
    code, text, _ = run("check", "done", tid, "c1", "--file", "a.txt", "--file", "b.txt")
    assert code == 0
    assert text.count("Evidence copied:") == 2
    done = text.splitlines()[0]
    assert "a.txt" in done and "b.txt" in done


def test_more_than_ten_files_refused(proj, run, tid):
    (proj / "a.png").write_bytes(b"x")
    code, _, err = run("check", "done", tid, "c1", *(["--file", "a.png"] * 11))
    assert code == 2 and "At most 10 files" in err
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_too_big_refused(proj, run, tid, monkeypatch):
    big = proj / "demo.mov"
    big.write_bytes(b"x")
    monkeypatch.setattr(tickets, "MAX_PROOF_BYTES", 0)
    code, _, err = run("check", "done", tid, "c1", "--file", "demo.mov")
    assert code == 2 and "at most 25 MB" in err and "Use --url or --note" in err
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_limit_is_25_mb():
    assert tickets.MAX_PROOF_BYTES == 25 * 1024 * 1024


def test_outside_workspace_refused(proj, run, tid, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}_outside.txt"
    outside.write_text("secret")
    for p in (str(outside), "../" + outside.name, "/etc/hosts"):
        code, _, err = run("check", "done", tid, "c1", "--file", p)
        assert code == 2 and "must be inside this workspace" in err, p
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_symlinks_refused(proj, run, tid, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}_key"
    outside.write_text("secret")
    try:
        os.symlink(outside, proj / "link.txt")
        (proj / "real").mkdir()
        os.symlink(proj / "real", proj / "linkdir")
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    (proj / "real" / "ok.txt").write_text("fine")
    assert run("check", "done", tid, "c1", "--file", "link.txt")[0] == 2
    assert run("check", "done", tid, "c1", "--file", "linkdir/ok.txt")[0] == 2
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_secrets_git_dirs_and_missing_refused(proj, run, tid):
    (proj / ".orch" / "secrets").mkdir(parents=True)
    (proj / ".orch" / "secrets" / "k").write_text("k")
    assert run("check", "done", tid, "c1", "--file", ".orch/secrets/k")[0] == 2
    assert run("check", "done", tid, "c1", "--file", "nope.txt")[0] == 2
    assert run("check", "done", tid, "c1", "--file", ".")[0] == 2


def test_windows_safe_name_and_bad_role(proj, run, tid):
    (proj / "x").write_text("1")
    assert run("check", "done", tid, "c1", "--file", "x", "--role", "huge")[0] == 2
    assert tickets._proof_name("con.txt") == "_con.txt"
    assert tickets._proof_name("a:b*c?.csv") == "a_b_c_.csv"


def test_gitignore_line():
    assert ".orch/tickets/*/evidence/" in skills.GITIGNORE_LINES


def test_show_chips_marks_and_finish_line(proj, run, tid):
    (proj / "q3.csv").write_text("x" * 2048)
    run("check", "done", tid, "c1", "--file", "q3.csv", "--title", "Q3 invoices", "--role", "result",
        "--by", "agent:claude-code")  # fmt: skip
    run("check", "done", tid, "c1", "--command", "pytest -q", "--by", "agent:claude-code")
    text = run("ticket", "show", tid)[1]
    assert "Q3 invoices (file, 2 KB)" in text and "○ Helper says" in text
    assert "All done" not in text
    run("check", "done", tid, "c2", "--note", "Looks right", "--by", "human:severin")
    text = run("ticket", "show", tid)[1]
    assert "✓ All done · 2 of 2" in text
    assert "Looks right   ● You" in text
    assert "result  Q3 invoices" in text


def test_chip_shapes(proj, run, tid):
    sha = "3f9a1c2e4b5d6a7f8091"
    run("check", "done", tid, "c1", "--commit", sha, "--pr", "PR #88", "--by", "agent:x")
    run("check", "done", tid, "c2", "--command", "uv run pytest", "--by", "agent:x")
    text = run("ticket", "show", tid)[1]
    assert "3f9a1c2" in text and sha not in text and "PR #88" in text


def test_missing_copy_says_another_computer(proj, run, tid):
    (proj / "q3.csv").write_text("x")
    run("check", "done", tid, "c1", "--file", "q3.csv", "--title", "Q3 invoices")
    ref = read(proj, tid)["checklist"][0]["evidence"][0]["ref"]
    (proj / ref).unlink()
    assert "Q3 invoices (file on another computer)" in run("ticket", "show", tid)[1]


def test_mark_falls_back_to_history_line(proj, run, tid):
    run("check", "done", tid, "c1", "--note", "old style", "--by", "human:severin")

    def strip(t):
        t["checklist"][0]["evidence"][0].pop("by")

    tickets.apply_op(proj, tid, strip, by=tickets.SYSTEM)
    assert "● You" in run("ticket", "show", tid)[1]


def test_symlinked_evidence_dir_refused(proj, run, tid, tmp_path):
    target = tmp_path.parent / f"{tmp_path.name}_elsewhere"
    target.mkdir()
    ticket_dir = proj / ".orch" / "tickets" / tid
    ticket_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, ticket_dir / "evidence")
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    (proj / "f.txt").write_text("x")
    code, _, err = run("check", "done", tid, "c1", "--file", "f.txt")
    assert code == 2 and "is a link" in err
    assert list(target.iterdir()) == []


def test_symlinked_tickets_dir_component_refused(proj, run, tid, tmp_path):
    target = tmp_path.parent / f"{tmp_path.name}_t2"
    target.mkdir()
    try:
        os.symlink(target, proj / ".orch" / "tickets" / tid)
    except (OSError, FileExistsError, NotImplementedError):
        pytest.skip("cannot link")
    (proj / "f.txt").write_text("x")
    assert run("check", "done", tid, "c1", "--file", "f.txt")[0] == 2
    assert list(target.iterdir()) == []


def test_case_variants_of_git_and_secrets_refused(proj, run, tid):
    (proj / ".Git").mkdir()
    (proj / ".Git" / "config").write_text("x")
    (proj / ".orch" / "Secrets").mkdir(parents=True, exist_ok=True)
    (proj / ".orch" / "Secrets" / "k").write_text("k")
    assert run("check", "done", tid, "c1", "--file", ".Git/config")[0] == 2
    assert run("check", "done", tid, "c1", "--file", ".orch/Secrets/k")[0] == 2
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_wrong_check_id_leaves_no_copy(proj, run, tid):
    (proj / "f.txt").write_text("x")
    code, _, err = run("check", "done", tid, "c9", "--file", "f.txt")
    assert code == 2 and "no check c9" in err
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()


def test_evidence_path_that_is_a_file_gets_plain_refusal(proj, run, tid):
    d = proj / ".orch" / "tickets" / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "evidence").write_text("in the way")
    (proj / "f.txt").write_text("x")
    code, _, err = run("check", "done", tid, "c1", "--file", "f.txt")
    assert code == 2 and "blocked by a file" in err


def test_summary_is_stored_on_the_proof(proj, run, validate, tid):
    (proj / "r.txt").write_text("ok")
    assert run("check", "done", tid, "c1", "--file", "r.txt", "--summary", "Connected  as Dev Team.")[0] == 0
    assert run("check", "done", tid, "c2", "--note", "seen", "--summary", "Sent.")[0] == 0
    t = read(proj, tid)
    validate(t)
    assert t["checklist"][0]["evidence"][0]["summary"] == "Connected as Dev Team."
    assert t["checklist"][1]["evidence"][0]["summary"] == "Sent."


def test_summary_too_long_is_refused(proj, run, tid):
    assert run("check", "done", tid, "c1", "--note", "seen", "--summary", "x" * 201)[0] == 2


def test_summary_is_printable_one_line_and_on_one_proof(proj, run, tid):
    (proj / "r.txt").write_text("ok")
    for bad in ("   ", "red \x1b[31mtext", "bell\x07"):
        assert run("check", "done", tid, "c1", "--note", "n", "--summary", bad)[0] == 2
        assert run("check", "done", tid, "c1", "--file", "r.txt", "--summary", bad)[0] == 2
    assert not (proj / ".orch" / "tickets" / tid / "evidence").exists()  # nothing was copied
    assert run("check", "done", tid, "c1", "--note", "n", "--pr", "PR #1", "--summary", "Done.")[0] == 0
    evs = read(proj, tid)["checklist"][0]["evidence"]
    assert [e.get("summary") for e in evs] == ["Done.", None]


def test_record_stores_cmd_exit_and_output_tail(proj, run, validate, tid):
    log = proj / "out.txt"
    log.write_text("x" * 5000 + "\x1b[31mred\x00\x07 ok\n", encoding="utf-8")
    code, out, err = run(
        "check", "record", tid, "c1", "--cmd", "uv run pytest -q", "--exit", "1", "--output", "out.txt"
    )
    assert code == 0 and "Recorded for c1" in out, err
    t = read(proj, tid)
    ev = t["checklist"][0]["evidence"][0]
    assert ev["type"] == "command" and ev["ref"] == "uv run pytest -q" and ev["exit"] == 1
    assert ev["ran_at"].endswith("Z") and "files_sig" not in ev  # not a git folder
    assert len(ev["output_tail"]) <= 2048 and ev["output_tail"].endswith("red ok\n")
    assert "\x1b" not in ev["output_tail"] and "\x00" not in ev["output_tail"]
    assert t["checklist"][0]["done"] is False  # recording is not finishing
    validate(t)


def test_record_refusals(proj, run, tid, tmp_path):
    def refused(*output):
        return run("check", "record", tid, "c1", "--cmd", "x", *output)[0] == 2

    assert run("check", "record", tid, "c9", "--cmd", "x")[0] == 2
    assert run("check", "record", tid, "c1", "--cmd", "  ")[0] == 2
    assert run("check", "record", tid, "c1", "--cmd", "x", "--exit", "99999")[0] == 2
    outside = tmp_path.parent / "elsewhere.txt"
    outside.write_text("secret", encoding="utf-8")
    assert refused("--output", str(outside))
    assert refused("--output", "-")  # standard input is gone: it is not a file inside the workspace
    for rel in (
        ".orch/run/k.txt",
        ".env",
        ".aws/log.txt",
        "sub/.git/config",
        "my-api-key.txt",
        "tok.pem",
        "a_secret.log",
    ):
        f = proj / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("k", encoding="utf-8")
        assert refused("--output", rel), rel
    (proj / "link.txt").symlink_to(outside)
    assert refused("--output", "link.txt")
    (proj / "ok.txt").write_text("fine", encoding="utf-8")
    (proj / "hard.txt").hardlink_to(proj / "ok.txt")
    assert refused("--output", "hard.txt")  # two names: refused
    if hasattr(os, "mkfifo"):  # no FIFOs on Windows
        os.mkfifo(proj / "pipe.txt")
        assert refused("--output", "pipe.txt")  # a FIFO never blocks us
    (proj / "dir.txt").mkdir()
    assert refused("--output", "dir.txt")
    assert read(proj, tid)["checklist"][0]["evidence"] == []
    (proj / "good.log").write_text("fine", encoding="utf-8")
    assert run("check", "record", tid, "c1", "--cmd", "x", "--output", "good.log")[0] == 0


def test_evidence_record_fields_are_typed():
    ok = {"type": "command", "ref": "x", "exit": 0, "ran_at": "2026-11-09T10:00:00Z", "files_sig": "ab" * 32}
    assert tickets.parse_evidence(json.dumps(ok))["exit"] == 0
    for bad in (
        {"exit": "0"},
        {"exit": True},
        {"exit": 1.5},
        {"ran_at": "yesterday"},
        {"files_sig": "XYZ"},
        {"files_sig": "a" * 200},
        {"output_tail": 5},
        {"output_tail": "x" * 2049},
        {"ran_at": "2026-99-99T99:00:00Z"},
        {"ran_at": "2026-11-09T10:00:00+00:00"},
        {"ran_at": "2026-11-09T10:00:00Z\n"},
        {"output_tail": "a\x1b[31mb"},
        {"output_tail": "a\x00b"},
        {"output_tail": "a\x85b"},
        {"output_tail": "a\u202eb"},
        {"ref": "pytest \u2066 x"},
        {"ref": "bell\x07"},
    ):
        with pytest.raises(tickets.Refused):
            tickets.parse_evidence(json.dumps({"type": "command", "ref": "x", **bad}))


def test_record_keeps_the_newest_five_runs_per_command(proj, run, tid):
    for n in range(8):
        tickets_run = run("check", "record", tid, "c1", "--cmd", "pytest -q", "--exit", str(n % 2))
        assert tickets_run[0] == 0
    run("check", "record", tid, "c1", "--cmd", "ruff check")
    evs = read(proj, tid)["checklist"][0]["evidence"]
    assert len([e for e in evs if e["ref"] == "pytest -q"]) == 5 and len(evs) == 6
    assert [e for e in evs if e["ref"] == "pytest -q"][-1]["exit"] == 1  # the newest stays


def test_trim_runs_leaves_other_proof_alone():
    note = {"type": "note", "ref": "n"}
    runs = [{"type": "command", "ref": "x", "ran_at": f"2026-11-09T10:00:0{i}Z"} for i in range(7)]
    out = tickets.trim_runs([note, *runs, {"type": "command", "ref": "no ran_at"}])
    assert note in out and len(out) == 1 + 5 + 1 and runs[0] not in out and runs[-1] in out


def test_record_cleans_c1_and_direction_characters_from_output(proj, run, tid):
    (proj / "o.log").write_text("ok\x85 line\u202e rtl\u2066 iso\x1b[0m end\n", encoding="utf-8")
    assert run("check", "record", tid, "c1", "--cmd", "x", "--output", "o.log")[0] == 0
    tail = read(proj, tid)["checklist"][0]["evidence"][0]["output_tail"]
    assert tail == "ok line rtl iso[0m end\n"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need POSIX")
def test_record_refuses_a_path_through_a_linked_folder(proj, run, tid, tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "_out")
    outside.mkdir()
    (outside / "log.txt").write_text("secret", encoding="utf-8")
    (proj / "lnk").symlink_to(outside)
    assert run("check", "record", tid, "c1", "--cmd", "x", "--output", "lnk/log.txt")[0] == 2


def test_own_copy_file_accepted_other_refused(proj, run, tid, tmp_path, monkeypatch):
    copy = tmp_path.parent / f"{tmp_path.name}_copy"
    other = tmp_path.parent / f"{tmp_path.name}_other"
    for d in (copy, other):
        d.mkdir()
        (d / "result.csv").write_text("a,b\n")
    (copy / ".git").mkdir()
    (copy / ".git" / "config").write_text("x")
    monkeypatch.setattr(tickets, "own_copy", lambda root, t: Path(os.path.realpath(copy)))
    code, text, _ = run("check", "done", tid, "c1", "--file", str(copy / "result.csv"))
    assert code == 0 and "Evidence copied" in text
    ev = read(proj, tid)["checklist"][0]["evidence"][0]
    assert (proj / ev["ref"]).read_text() == "a,b\n"
    for p in (other / "result.csv", copy / ".git" / "config", copy / ".." / other.name / "result.csv"):
        code, _, err = run("check", "done", tid, "c2", "--file", str(p))
        assert code == 2 and "must be inside this workspace" in err, p
    os.symlink(other / "result.csv", copy / "link.csv")
    code, _, err = run("check", "done", tid, "c2", "--file", str(copy / "link.csv"))
    assert code == 2 and "refs" in err


def test_own_copy_resolves_none_without_copy(proj, tid):
    assert tickets.own_copy(proj, tid) is None


def test_a_pipe_where_the_copy_would_go_is_never_opened(proj, run, tid):
    # ORCH-3940 review: the same-bytes check must not open a pipe (it would wait for ever)
    if not hasattr(os, "mkfifo"):
        pytest.skip("no pipes here")
    d = proj / ".orch" / "tickets" / tid / "evidence"
    d.mkdir(parents=True, exist_ok=True)
    os.mkfifo(d / "page.html")
    (proj / "page.html").write_text("<p>x</p>")
    code, _, _ = run("check", "done", tid, "c1", "--file", "page.html")
    assert code == 0
    assert read(proj, tid)["checklist"][0]["evidence"][0]["ref"].endswith("/evidence/page-2.html")


@pytest.mark.parametrize("spelling", ["artifacts/review.md", ".orch/tickets/{tid}/artifacts/review.md"])
def test_a_ticket_file_is_found_from_a_folder_below_the_workspace(proj, run, monkeypatch, spelling):
    # ORCH-6123: helpers name their ticket's file this way while standing in a repository folder
    tid = json.loads(run("ticket", "new", "T", "--json", "--by", "human:t")[1])["id"]
    run("check", "add", tid, "step")
    tickets.attach(proj, tid, "review.md", b"# ok\n", "human:t")
    (proj / "repo").mkdir()
    monkeypatch.chdir(proj / "repo")
    code, out, _ = run("check", "done", tid, "c1", "--file", spelling.format(tid=tid))
    assert code == 0, out
    assert tickets.load(proj, tid)["checklist"][0]["evidence"][0]["type"] == "file"


def test_a_summary_alone_is_refused_and_says_so(proj, run, tid):
    """ORCH-6368: helpers gave only --summary and were not told why that is no evidence."""
    code, out, err = run("check", "done", tid, "c1", "--summary", "exported 3 files")
    said = out + err
    assert code == 2 and "a summary alone is not evidence" in said
    assert "--summary" in said and "--note" in said and "exported 3 files" not in said
    assert not read(proj, tid)["checklist"][0].get("done")
    code, out, err = run("check", "done", tid, "c1", "--summary", "  ")
    assert code == 2 and "summary alone" not in out + err

"""Files kept with a ticket (orch ticket attach): the server picks the name, type and content are checked."""

import json
import os
import sys

import pytest

from orch import tickets
from orch.errors import Refused


def _new(run):
    return json.loads(run("ticket", "new", "Make a report", "--json", "--by", "human:t")[1])["id"]


def test_attach_keeps_text_as_a_file_with_a_history_line(proj, run):
    tid = _new(run)
    r = tickets.attach(proj, tid, "note.md", b"# Hello\n" * 5, "human:t")
    assert r["name"] == "note.md" and r["path"] == f".orch/tickets/{tid}/artifacts/note.md"
    assert (proj / r["path"]).read_bytes() == b"# Hello\n" * 5
    assert tickets.load(proj, tid)["history"][-1]["text"] == "Attached note.md"
    again = tickets.attach(proj, tid, "note.md", b"two", "human:t")
    assert again["name"] == "note (2).md"  # never overwritten
    assert [f["name"] for f in tickets.artifacts_list(proj, tid)] == ["note (2).md", "note.md"]


@pytest.mark.parametrize(
    "hint,final",
    [
        ("../../etc/passwd.txt", "passwd.txt"),
        ("..\\..\\secret.md", "secret.md"),
        ("/abs/path/plan.md", "plan.md"),
        ("we ird<>:name?.TXT", "we ird___name_.txt"),
        ("a..b.md", "a.b.md"),
    ],
)
def test_attach_name_is_a_safe_base_name(proj, run, hint, final):
    tid = _new(run)
    r = tickets.attach(proj, tid, hint, b"x", "human:t")
    assert r["name"] == final
    assert (proj / r["path"]).parent == proj / ".orch" / "tickets" / tid / "artifacts"


@pytest.mark.parametrize(
    "hint", ["run.sh", "page.html", "x.svg", "x.xml", "CON", "x.exe", "noext", ".md", "..", "a.py", ""]
)
def test_attach_refuses_other_types(proj, run, hint):
    tid = _new(run)
    with pytest.raises(Refused):
        tickets.attach(proj, tid, hint, b"x", "human:t")
    assert tickets.artifacts_list(proj, tid) == []


def test_attach_checks_content_and_size(proj, run):
    tid = _new(run)
    for hint, data in (
        ("a.txt", b""),
        ("a.txt", b"nul\x00byte"),
        ("a.txt", b"\xff\xfe\x00bad"),
        ("a.png", b"not a png"),
        ("a.webp", b"RIFF1234XXXX"),
        ("big.txt", b"x" * (tickets.ATTACH_MAX + 1)),
    ):
        with pytest.raises(Refused):
            tickets.attach(proj, tid, hint, data, "human:t")
    ok = tickets.attach(proj, tid, "p.png", b"\x89PNG\r\n\x1a\n....", "human:t")
    assert ok["name"] == "p.png"


def test_attach_takes_20_mb_and_refuses_26_mb_plainly(proj, run):
    tid = _new(run)
    r = tickets.attach(proj, tid, "big.txt", b"x" * (20 * 1024 * 1024), "human:t")
    assert r["size"] == 20 * 1024 * 1024
    with pytest.raises(Refused, match="at most 25 MB"):
        tickets.attach(proj, tid, "huge.txt", b"x" * (26 * 1024 * 1024), "human:t")


def test_attach_refuses_a_linked_artifacts_folder(proj, run, tmp_path):
    tid = _new(run)
    outside = tmp_path / "outside"
    outside.mkdir()
    (proj / ".orch" / "tickets" / tid).mkdir(exist_ok=True)
    (proj / ".orch" / "tickets" / tid / "artifacts").rmdir()  # made with the ticket (ORCH-3554)
    os.symlink(outside, proj / ".orch" / "tickets" / tid / "artifacts")
    with pytest.raises(Refused):
        tickets.attach(proj, tid, "n.md", b"x", "human:t")
    assert list(outside.iterdir()) == []


def test_attach_does_not_follow_a_planted_link_in_the_folder(proj, run, tmp_path):
    tid = _new(run)
    d = tickets.artifacts_dir(proj, tid)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    os.symlink(victim, d / "note.md")
    r = tickets.attach(proj, tid, "note.md", b"new", "human:t")
    assert victim.read_text() == "keep" and r["name"] == "note (2).md"


def test_feedback_files_go_in_their_folder_and_leave_the_check_card_as_it_was(proj, run):
    # ORCH-420 follow-up: a screenshot sent with Send back must not change the Check card being answered
    from orch import review

    tid = _new(run)
    tickets.attach(proj, tid, "result.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20, "agent:x")
    card = review.check_card(tickets.load(proj, tid), proj)
    r = tickets.attach(
        proj, tid, "Screenshot 09-30.png", b"\x89PNG\r\n\x1a\n" + b"1" * 20, "human:t", folder="feedback"
    )
    assert r["name"] == "feedback/Screenshot 09-30.png"
    assert r["path"] == f".orch/tickets/{tid}/artifacts/feedback/Screenshot 09-30.png"
    t = tickets.load(proj, tid)
    assert t["history"][-1]["text"] == "Attached feedback/Screenshot 09-30.png"
    assert review.check_card(t, proj) == card  # the card, and so its fingerprint, did not change
    assert "feedback/Screenshot 09-30.png" in [f["name"] for f in tickets.artifacts_list(proj, tid)]
    again = tickets.attach(
        proj, tid, "Screenshot 09-30.png", b"\x89PNG\r\n\x1a\n2", "human:t", folder="feedback"
    )
    assert again["name"] == "feedback/Screenshot 09-30 (2).png"
    with pytest.raises(Refused):
        tickets.attach(proj, tid, "x.png", b"\x89PNG\r\n\x1a\n", "human:t", folder="../evil")


def test_cli_attach_feedback_flag(proj, run, monkeypatch):
    import io

    tid = _new(run)

    class In:
        buffer = io.BytesIO(b"hello")

    monkeypatch.setattr(sys, "stdin", In())
    code, out, _ = run(
        "ticket", "attach", tid, "--name", "note.txt", "--feedback", "--by", "human:t", "--json"
    )
    assert code == 0 and json.loads(out)["name"] == "feedback/note.txt"


def test_cli_attach_reads_stdin(proj, run, monkeypatch):
    import io

    tid = _new(run)

    class In:
        buffer = io.BytesIO("Grüsse\n".encode())

    monkeypatch.setattr(sys, "stdin", In())
    code, out, _ = run("ticket", "attach", tid, "--name", "../x/list.txt", "--by", "human:t", "--json")
    assert code == 0 and json.loads(out)["name"] == "list.txt"


def test_attach_refuses_a_bad_id_and_a_link_above_artifacts(proj, run, tmp_path, monkeypatch):
    with pytest.raises(Refused):
        tickets.attach(proj, "../../x", "n.md", b"x", "human:t")
    import io

    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": io.BytesIO(b"x")})())
    code, _, err = run("ticket", "attach", "../../x", "--name", "n.md", "--by", "human:t")
    assert code != 0
    tid = _new(run)
    outside = tmp_path / "outside2"
    (outside / tid).mkdir(parents=True)
    import shutil

    shutil.rmtree(proj / ".orch" / "tickets" / tid, ignore_errors=True)
    os.symlink(outside / tid, proj / ".orch" / "tickets" / tid)  # the ticket folder is a link
    with pytest.raises(Refused):
        tickets.attach(proj, tid, "n.md", b"x", "human:t")
    assert list((outside / tid).iterdir()) == []


def test_attach_exact_name_is_written_once(proj, run):
    tid = _new(run)
    a = tickets.attach(proj, tid, "", b"one", "human:t", exact="note-abc12345.md")
    b = tickets.attach(proj, tid, "", b"two", "human:t", exact="note-abc12345.md")
    assert b["existed"] is True and a["path"] == b["path"]
    assert (proj / a["path"]).read_bytes() == b"one"
    with pytest.raises(Refused):
        tickets.attach(proj, tid, "", b"x", "human:t", exact="../evil.md")


@pytest.mark.parametrize(
    "hint,final",
    [
        ("Frühlingskatalog März 2027.pptx", "Frühlingskatalog März 2027.pptx"),
        ("Frühling.pptx", "Frühling.pptx"),  # macOS hands names out decomposed: kept as one ü (NFC)
        ("Crème brûlée Øre ß.pdf", "Crème brûlée Øre ß.pdf"),
        ("Отчёт 東京 हिन्दी.docx", "Отчёт 東京 हिन्दी.docx"),  # Devanagari vowel marks are combining marks
        ("Fr​üh<ling>.pdf", "Früh_ling_.pdf"),  # invisible characters still go, unsafe ones become _
        ("a／b∕c.pdf", "a_b_c.pdf"),  # slash look-alikes are no letters
        ("COM¹.pdf", "_COM¹.pdf"),  # Windows treats COM¹ as a device too
    ],
)
def test_attach_name_keeps_letters_with_accents_and_other_scripts(proj, run, hint, final):
    """ORCH-2455 / R1.6: Frühling stays Frühling, not Fr_hling, on disk and in the list."""
    assert tickets.attach_name(hint, originals=True) == final
    tid = _new(run)
    data = b"%PDF-1.4 x" if final.endswith(".pdf") else b"PK\x03\x04x"
    r = tickets.attach(proj, tid, hint, data, "human:t", originals=True)
    assert r["name"] == final and (proj / r["path"]).read_bytes() == data
    assert [f["name"] for f in tickets.artifacts_list(proj, tid)] == [final]


def test_attach_name_edges():
    assert tickets.attach_name("CON.txt") == "_CON.txt"
    assert tickets.attach_name(("a" * 79) + " .md").endswith("a.md")


def test_edit_and_fields_refuse_the_protected_ones(proj, run):
    tid = _new(run)
    for k in ("title_auto", "description", "description_by"):
        with pytest.raises(Refused):
            tickets.edit(proj, tid, None, "agent:x", {k: "x"})
        with pytest.raises(Refused):
            tickets.clean_field(k, "x")
        with pytest.raises(Refused):
            tickets.create(proj, "T", "agent:x", fields={k: "x"})
    assert "description" not in tickets.load(proj, tid)


def test_a_file_system_without_hard_links_still_keeps_the_file(proj, run, monkeypatch):
    tid = _new(run)

    def no_link(*a, **k):
        raise OSError(1, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_link)
    r = tickets.attach(proj, tid, "", b"text", "human:t", exact="note-aaaa1111.md")
    assert (proj / r["path"]).read_bytes() == b"text"
    again = tickets.attach(proj, tid, "", b"other", "human:t", exact="note-aaaa1111.md")
    assert again["existed"] is True and (proj / r["path"]).read_bytes() == b"text"
    two = tickets.attach(proj, tid, "x.md", b"1", "human:t")
    three = tickets.attach(proj, tid, "x.md", b"2", "human:t")
    assert (two["name"], three["name"]) == ("x.md", "x (2).md")
    assert [p.name for p in (proj / r["path"]).parent.iterdir() if p.name.startswith(".")] == []


def test_a_file_swapped_in_after_linking_is_refused(proj, run, monkeypatch):
    tid = _new(run)
    real = os.link

    def link_then_swap(src, dst, *a, **k):
        real(src, dst, *a, **k)
        d = proj / ".orch" / "tickets" / tid / "artifacts"
        (d / dst).unlink()
        (d / dst).write_bytes(b"someone else")  # a different file under the final name

    monkeypatch.setattr(os, "link", link_then_swap)
    with pytest.raises(Refused):
        tickets.attach(proj, tid, "n.md", b"mine", "human:t")
    assert not (proj / ".orch" / "tickets" / tid / "artifacts" / "n.md").exists()


def test_part_files_are_hidden_and_old_ones_swept(proj, run):
    tid = _new(run)
    d = tickets.artifacts_dir(proj, tid)
    old = d / ".abc.part"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    fresh = d / ".fresh.part"
    fresh.write_bytes(b"y")
    assert tickets.artifacts_list(proj, tid) == []  # dotfiles are not listed
    tickets.attach(proj, tid, "n.md", b"z", "human:t")
    assert not old.exists() and fresh.exists()
    assert [f["name"] for f in tickets.artifacts_list(proj, tid)] == ["n.md"]


def test_attach_works_where_links_cannot_be_followed_or_made(proj, run, monkeypatch):
    """Windows CPython: no follow_symlinks for os.link (NotImplementedError); some file systems: no links."""
    tid = _new(run)
    real = os.link

    def windows_link(src, dst, *a, follow_symlinks=True, **k):
        if not follow_symlinks:
            raise NotImplementedError("link: follow_symlinks unavailable on this platform")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "link", windows_link)
    monkeypatch.setattr(os, "supports_follow_symlinks", set())  # os.link is not in it
    r = tickets.attach(proj, tid, "a.md", b"one", "human:t")
    assert (proj / r["path"]).read_bytes() == b"one"

    def broken(*a, **k):
        raise NotImplementedError("no links at all")

    monkeypatch.setattr(os, "link", broken)
    r2 = tickets.attach(proj, tid, "b.md", b"two", "human:t")
    assert (proj / r2["path"]).read_bytes() == b"two"
    assert [p.name for p in (proj / r["path"]).parent.iterdir() if p.name.startswith(".")] == []


@pytest.mark.parametrize(
    "hint,data",
    [
        ("voice-note.webm", b"\x1a\x45\xdf\xa3\x9fB\x86\x81\x01"),
        ("voice-note.ogg", b"OggS\x00\x02rest"),
        ("voice-note.m4a", b"\x00\x00\x00\x1cftypM4A \x00\x00"),
        ("voice-note.mp3", b"ID3\x04\x00rest"),
        ("voice-note.wav", b"RIFF\x24\x00\x00\x00WAVEfmt "),
    ],
)
def test_attach_keeps_a_voice_recording(proj, run, hint, data):
    """ORCH-422: a voice note from the browser lands on the ticket like a picture, checked by first bytes."""
    tid = _new(run)
    r = tickets.attach(proj, tid, hint, data, "human:t")
    assert r["name"] == hint and (proj / r["path"]).read_bytes() == data


@pytest.mark.parametrize(
    "hint,data",
    [
        ("v.webm", b"<html>no</html>"),
        ("v.ogg", b"#!/bin/sh"),
        ("v.m4a", b"\x00\x00\x00\x1cmoov...."),
        ("v.mp3", b"plain text"),
        ("v.wav", b"RIFF1234WEBPVP8 "),
    ],
)
def test_attach_refuses_a_recording_that_is_not_one(proj, run, hint, data):
    tid = _new(run)
    with pytest.raises(Refused, match="recording"):
        tickets.attach(proj, tid, hint, data, "human:t")
    assert tickets.artifacts_list(proj, tid) == []


def test_the_request_keeps_its_first_note_and_its_files(proj, run, monkeypatch):
    """#1812: the note stays editable, the request keeps what was first asked and the files sent with it."""
    import io

    code, out, _ = run("ticket", "new", "Report", "--note", "Make it short", "--json", "--by", "human:t")
    tid = json.loads(out)["id"]

    class In:
        buffer = io.BytesIO(b"brief")

    monkeypatch.setattr(sys, "stdin", In())
    code, _, _ = run("ticket", "attach", tid, "--name", "brief.md", "--request", "--by", "human:t", "--json")
    assert code == 0
    tickets.attach(proj, tid, "later.md", b"later", "human:t")  # a file added afterwards is not the request
    tickets.edit(proj, tid, None, "human:t", {"note": "Make it long"})
    t = tickets.load(proj, tid)
    assert t["note"] == "Make it long"
    assert t["request"] == {"note": "Make it short", "files": ["brief.md"]}
    tickets.attach(proj, tid, "x", b"once", "human:t", exact="brief.md", request=True)  # a retry adds nothing
    assert tickets.load(proj, tid)["request"]["files"] == ["brief.md"]


def test_a_file_a_helper_wrote_gets_one_history_line_at_its_time(proj, run):
    """#1812: a result file written with plain file I/O gets an "Added file" line on the next write; a rewrite
    never adds a second one, and a person's attached file keeps only its Attached line."""
    tid = _new(run)
    tickets.attach(proj, tid, "mine.md", b"mine", "human:t")
    d = tickets.artifacts_dir(proj, tid)
    (d / "out.md").write_text("v1")
    os.utime(d / "out.md", (1_000_000_000, 1_000_000_000))  # before the ticket: the line gets its creation
    tickets.set_status(proj, tid, "active", "agent:claude")
    (d / "out.md").write_text("v2")
    tickets.set_summary(proj, tid, "Wrote the report.", "agent:claude")
    lines = [h for h in tickets.load(proj, tid)["history"] if h["text"].startswith("Added file ")]
    assert [(h["text"], h["by"]) for h in lines] == [("Added file out.md", "agent:claude")]
    assert lines[0]["at"] == tickets.load(proj, tid)["created_at"]


# ---- ORCH-2437 (O-09): the original a helper made is kept as it is, not only pictures of it


def _pptx() -> bytes:
    """A small real presentation container (a zip with the two parts PowerPoint looks for first)."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        z.writestr("ppt/presentation.xml", "<p:presentation/>")
    return buf.getvalue()


def test_cli_attach_keeps_a_presentation_byte_for_byte(proj, run, monkeypatch):
    import io

    tid = _new(run)
    deck = _pptx()

    class In:
        buffer = io.BytesIO(deck)

    monkeypatch.setattr(sys, "stdin", In())
    code, out, _ = run(
        "ticket", "attach", tid, "--name", "Quarter deck.pptx", "--by", "agent:claude", "--json"
    )
    assert code == 0, out
    got = json.loads(out)
    assert got["name"] == "Quarter deck.pptx"
    assert (proj / got["path"]).read_bytes() == deck  # unchanged: no conversion, no pictures instead
    listed = tickets.artifacts_list(proj, tid)
    assert [(f["name"], f["size"]) for f in listed] == [("Quarter deck.pptx", len(deck))]
    assert any(h["text"] == "Attached Quarter deck.pptx" for h in tickets.load(proj, tid)["history"])


@pytest.mark.parametrize(
    "hint,data",
    [
        ("a.pptx", b"PK\x03\x04rest"),
        ("a.docx", b"PK\x03\x04rest"),
        ("a.xlsx", b"PK\x03\x04rest"),
        ("a.pdf", b"%PDF-1.7\n"),
        ("a.odt", b"PK\x03\x04rest"),
        ("a.ods", b"PK\x03\x04rest"),
        ("a.odp", b"PK\x03\x04rest"),
        ("a.rtf", b"{\\rtf1\\ansi hello}"),
    ],
)
def test_attach_keeps_an_original_only_when_asked_and_only_what_it_says(proj, run, hint, data):
    tid = _new(run)
    with pytest.raises(Refused, match="Text files, pictures and voice recordings can"):
        tickets.attach(proj, tid, hint, data, "agent:x")  # a phone or another workspace: as before
    with pytest.raises(Refused, match="not what its name says"):
        tickets.attach(proj, tid, hint, b"<html>", "agent:x", originals=True)
    assert tickets.artifacts_list(proj, tid) == []
    r = tickets.attach(proj, tid, hint, data, "agent:x", originals=True)
    assert r["name"] == hint and (proj / r["path"]).read_bytes() == data


@pytest.mark.parametrize(
    "hint",
    [
        *("x.exe", "setup.msi", "run.bat", "a.pptm", "a.docm", "a.xlsm", "a.doc", "a.xls", "A.EXE"),
        *("a.webloc", "a.website", "a.RDP", "a.tool", "a.application", "a.pyzw", "a.mst", "a.accdb"),
    ],
)
def test_attach_originals_still_refuses_what_runs_when_opened(proj, run, hint):
    tid = _new(run)
    with pytest.raises(Refused, match="runs when someone opens it"):
        tickets.attach(proj, tid, hint, b"PK\x03\x04", "agent:x", originals=True, any_type=True)
    assert tickets.artifacts_list(proj, tid) == []


@pytest.mark.parametrize(
    "hint, data",
    [
        ("report.html", b"<!doctype html><p>Report</p><script>1</script>"),
        ("baseline-queries.sql", b"select 1;\n"),
        ("check.py", b"print('ok')\n"),
        ("run.sh", b"#!/bin/sh\necho ok\n"),
        ("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
        ("analysis.ipynb", b'{"cells": [], "nbformat": 4}'),
        ("export.zip", b"PK\x03\x04rest"),
        ("data.parquet", b"PAR1\x00\x01binary\xffPAR1"),
        ("conf.xml", b"<a/>"),
        ("disk.iso", b"\x00CD001\xff"),
    ],
)
def test_attach_originals_keeps_any_other_type_byte_for_byte(proj, run, hint, data):
    """ORCH-3941: a helper's or the person's file of any type goes on the ticket as it is; a phone or another
    workspace still sends only text, pictures and voice."""
    tid = _new(run)
    with pytest.raises(Refused, match="Text files, pictures and voice recordings can"):
        tickets.attach(proj, tid, hint, data, "agent:x")
    # the Inbox (outside senders) keeps the short list
    if hint.rsplit(".", 1)[-1] not in tickets.ATTACH_TEXT:
        with pytest.raises(Refused, match="PDF and Office documents"):
            tickets.attach(proj, tid, hint, data, "agent:x", originals=True)
    r = tickets.attach(proj, tid, hint, data, "agent:x", originals=True, any_type=True)
    assert r["name"] == hint and (proj / r["path"]).read_bytes() == data


@pytest.mark.parametrize("hint", ["noext", ".md", "..", "", "a.toolongextension12"])
def test_attach_originals_needs_a_name_with_a_type(proj, run, hint):
    tid = _new(run)
    with pytest.raises(Refused, match="type at the end"):
        tickets.attach(proj, tid, hint, b"x", "agent:x", originals=True, any_type=True)


def test_attach_originals_still_checks_text_pictures_and_documents(proj, run):
    tid = _new(run)
    bad = (("a.png", b"<html>"), ("a.pdf", b"<html>"), ("a.md", b"\x00\x01"), ("a.csv", b"\xff\xfe"))
    for hint, data in bad:
        with pytest.raises(Refused):
            tickets.attach(proj, tid, hint, data, "agent:x", originals=True, any_type=True)
    assert tickets.artifacts_list(proj, tid) == []


def test_cli_attach_feedback_and_request_keep_a_pdf_and_office_documents(proj, run, monkeypatch):
    """ORCH-2742: New ticket and a ticket's Add file (the dashboard runs this command with --request or
    --feedback) take a PDF or an Office document too, kept byte for byte; a file of a kind that can run is
    still refused, and a file that is not what its name says too."""
    import io

    tid = _new(run)
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    for flag, hint, data in (
        ("--request", "orch-sandbox-ueberblick.pdf", pdf),
        ("--feedback", "deck.pptx", _pptx()),
    ):

        class In:
            buffer = io.BytesIO(data)

        monkeypatch.setattr(sys, "stdin", In())
        code, out, err = run("ticket", "attach", tid, "--name", hint, flag, "--by", "human:t", "--json")
        assert code == 0, out + err
        got = json.loads(out)
        assert (proj / got["path"]).read_bytes() == data
    assert tickets.load(proj, tid)["request"]["files"] == ["orch-sandbox-ueberblick.pdf"]
    for hint, data in (("setup.exe", b"MZ"), ("fake.pdf", b"<html>")):

        class In2:
            buffer = io.BytesIO(data)

        monkeypatch.setattr(sys, "stdin", In2())
        code, out, err = run("ticket", "attach", tid, "--name", hint, "--request", "--by", "human:t")
        assert code != 0


@pytest.mark.parametrize("name", ["overview.html", "data.zip", "query.sql"])
def test_cli_attach_of_a_file_already_in_the_artifacts_folder_says_so(proj, run, monkeypatch, name):
    # ORCH-3940: a helper attached the HTML page it had written into artifacts/ and was refused; every file
    # there is on the ticket already, whatever its type
    import io

    tid = _new(run)
    d = proj / ".orch" / "tickets" / tid / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(b"<p>made by the helper</p>")

    class In:
        buffer = io.BytesIO(b"<p>made by the helper</p>")

    monkeypatch.setattr(sys, "stdin", In())
    code, out, _ = run(
        "ticket", "attach", tid, "--name", f".orch/tickets/{tid}/artifacts/{name}", "--by", "agent:x"
    )
    assert code == 0 and f"Already on the ticket under Files: {name}" in out
    assert [f["name"] for f in tickets.artifacts_list(proj, tid)] == [name]
    assert not any(h["text"].startswith("Attached ") for h in tickets.load(proj, tid)["history"])


def test_cli_attach_of_other_bytes_under_that_name_is_still_checked(proj, run, monkeypatch):
    import io

    tid = _new(run)
    d = proj / ".orch" / "tickets" / tid / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "page.html").write_bytes(b"<p>one</p>")

    class In:
        buffer = io.BytesIO(b"<p>two</p>")

    monkeypatch.setattr(sys, "stdin", In())
    code, out, err = run("ticket", "attach", tid, "--name", "page.html", "--by", "agent:x")
    # ORCH-3941: a web page may be attached now; other bytes under a taken name get a name of their own
    assert code == 0, out + err
    assert (d / "page.html").read_bytes() == b"<p>one</p>"
    assert (d / "page (2).html").read_bytes() == b"<p>two</p>"
